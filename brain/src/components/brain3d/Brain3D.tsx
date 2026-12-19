"use client";

import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import * as THREE from "three";
import { Canvas, useFrame, useThree, type ThreeEvent } from "@react-three/fiber";
import { OrbitControls, PerformanceMonitor } from "@react-three/drei";
import { Bloom, EffectComposer } from "@react-three/postprocessing";
import { decodeRecent } from "@/lib/frame";
import { mb, pad2 } from "@/lib/format";
import type { ProbeFrame } from "@/lib/types";
import { DataSphere } from "./DataSphere";
import { getDark, getPaused, hasWebGL, no, readColors, setPaused, subPause, subTheme } from "./holo";
import { StoragePool } from "./StoragePool";
import { Hud, type HudSink } from "./Hud";

/**
 * The compute brain: a living circuit gyroscope of the loaded model, one band of traces per layer and one trace tile per helper (react-three-fiber), with HUD readouts.
 * Load it with next/dynamic (ssr: false): WebGL only exists in the browser. Responsive by container
 * query (@container/brain): square on narrow containers, wide (16:10) from 42rem; ring labels and
 * the hint shorten below 36rem / 28rem.
 */

type Hover = { x: number; y: number; layer: number; e: number; fired: number } | null;

export default function Brain3D({
  frame,
  cells,
  heat,
  hostWindow,
}: {
  frame: ProbeFrame;
  cells: Uint8Array | null;
  heat: Uint8Array | null;
  hostWindow?: Window;
}) {
  const [webgl] = useState(hasWebGL);
  const [overlay, setOverlay] = useState<HTMLDivElement | null>(null);
  const [hover, setHover] = useState<Hover>(null);
  const [visible, setVisible] = useState(true);
  // slow device: shed effects in steps (1: bloom, 2: sparks, 3: pixel ratio 1)
  const [shed, setShed] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const dark = useSyncExternalStore(subTheme, getDark, no);
  const paused = useSyncExternalStore(subPause, getPaused, no);
  const hudSinkRef = useRef<HudSink | null>(null);

  // pause rendering while the sphere is off screen or the tab is hidden
  useEffect(() => {
    const doc = hostWindow?.document ?? document;
    const el = box.current;
    if (!hostWindow && !el) return;
    let onScreen = true;
    const update = () => setVisible(onScreen && !doc.hidden);
    if (doc.hidden) queueMicrotask(update);
    let io: IntersectionObserver | null = null;
    if (!hostWindow && el) {
      io = new IntersectionObserver(([en]) => {
        onScreen = en.isIntersecting;
        update();
      });
      io.observe(el);
    }
    doc.addEventListener("visibilitychange", update);
    return () => {
      io?.disconnect();
      doc.removeEventListener("visibilitychange", update);
    };
  }, [hostWindow]);

  const m = frame.model!;
  const moe = m.kind === "moe" && !!frame.grid && !!cells;
  const L = moe ? frame.grid!.rows : Math.max(1, frame.layers?.length ?? m.n_layers ?? 1);
  const E = moe ? frame.grid!.cols : 0;
  const resident = moe && cells ? Math.round((cells.reduce((a, b) => a + b, 0) / (15 * cells.length)) * 100) : null;
  // the MoE trace sends topk with its act; every frame now carries the probe's own act too
  const traced = moe && frame.topk != null && !!frame.act;
  const bloom = dark && shed < 1;

  return (
    <figure
      className={hostWindow ? "@container/brain relative min-h-0 flex-1" : "@container/brain relative mt-4"}
      aria-label={
        moe
          ? `The model as a holographic sphere: ${L} layers of ${E} helpers, ${resident}% of sampled helper pages in RAM${traced ? `; the helpers each token picks turn red band by band, ${frame.act!.tps} tokens a second` : ""}. Drag to rotate. Use the table view for exact values.`
          : `The model as a holographic sphere: ${L} layers, all on the GPU${frame.proc?.demoted ? ", part of it demoted to shared RAM" : ""}. Drag to rotate.`
      }
    >
      {/* [&_canvas]:!touch-pan-y beats OrbitControls' inline touch-action: none, so on phones vertical swipes scroll the page */}
      <div
        ref={box}
        className={
          hostWindow
            ? "relative h-full w-full overflow-hidden [&_canvas]:!touch-pan-y"
            : "relative aspect-square [&_canvas]:!touch-pan-y max-h-[78svh] w-full overflow-hidden @2xl/brain:aspect-[16/10]"
        }
      >
        {webgl && overlay && (
          <Canvas
            className="!absolute inset-0"
            aria-hidden
            dpr={shed >= 3 ? 1 : [1, 1.5]}
            flat
            linear
            gl={{ antialias: true, alpha: true, powerPreference: "high-performance" }}
            camera={{ fov: 35, near: 0.1, far: 60, position: [0, 1.1, 6.4] }}
            // in PiP, measure with that window's own ResizeObserver: the main tab's never sees the PiP
            // window resize or its styles load, so the canvas kept a stale size and the sphere sat off-centre
            resize={hostWindow ? { polyfill: (hostWindow as Window & typeof globalThis).ResizeObserver } : undefined}
            frameloop={hostWindow ? "never" : !visible ? "never" : paused ? "demand" : "always"}
            onPointerMissed={() => setHover(null)}
          >
            {hostWindow && <HostLoop win={hostWindow} active={visible} />}
            <PerformanceMonitor onDecline={() => setShed((n) => Math.min(3, n + 1))} />
            <Scene key={`${m.id}:${L}:${E}:${moe}`} {...{ frame, cells, heat, moe, L, E, dark, paused, bloom, sparks: shed < 2, overlay, setHover, hudSinkRef }} />
            {bloom && (
              <EffectComposer multisampling={0}>
                <Bloom mipmapBlur luminanceThreshold={1} luminanceSmoothing={0.2} intensity={0.5} radius={0.55} />
              </EffectComposer>
            )}
          </Canvas>
        )}
        <div ref={setOverlay} className="pointer-events-none absolute inset-0 z-10" aria-hidden />
        {webgl && <Hud frame={frame} dense={!moe} topk={moe ? (frame.topk ?? m.n_expert_used ?? 8) : 1} paused={paused} onTogglePause={() => setPaused(!paused)} sinkRef={hudSinkRef} />}
        {!webgl && (
          <div className="absolute inset-0 grid place-items-center p-6 text-center text-[13px] text-muted-foreground">
            This browser has no WebGL, so the brain can&apos;t be drawn. The table view has the same data.
          </div>
        )}
        {webgl && (
          <span className="data pointer-events-none absolute bottom-3 left-3 z-10 text-[10px] tracking-[0.14em] text-muted-foreground uppercase">
            <span className="hidden @md/brain:inline">Drag to rotate · scroll to zoom · </span>
            <span className="@md/brain:hidden">Swipe sideways to rotate · </span>
            tap a helper
          </span>
        )}
        {hover && (
          <div
            role="tooltip"
            className="inverted data pointer-events-none absolute z-20 max-w-[calc(100%-1.5rem)] px-2 py-1 text-[12px]"
            style={{ left: `clamp(0.75rem, ${hover.x + 12}px, calc(100% - 17rem))`, top: hover.y + 14 }}
          >
            {describe(hover, frame, cells, heat, E, moe)}
          </div>
        )}
      </div>
      {!hostWindow && (
        <figcaption className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2">
          <Key hollow label={moe ? "Dashed trace: on SSD only" : "Weights"} />
          {moe && <Key swatch="var(--holo-1)" label="Solid trace with pads: in RAM" />}
          {traced && <Key swatch="var(--holo-2)" label="Picked lately (heat)" />}
          <Key swatch="var(--holo-fire)" label={traced ? "Working now" : moe ? "Layer computing" : "Layer firing"} />
          {traced && <Key line fire label="One trail = one token's path" />}
          {!moe && <Key swatch="var(--destructive)" label="Shared RAM (demoted)" />}
          <Key swatch="var(--holo-hot)" label="Faint orange glints: idle life, not tokens" />
          <Key line dim label="One band = one layer · outer rings: VRAM · RAM · SSD" />
        </figcaption>
      )}
    </figure>
  );
}

/** Drives R3F manually from the PiP window's own rAF so backgrounding the main tab doesn't freeze animation. */
function HostLoop({ win, active }: { win: Window; active: boolean }) {
  const advance = useThree((s) => s.advance);
  const get = useThree((s) => s.get);
  useEffect(() => {
    if (!active) return;
    let id = 0;
    let t0: number | null = null;
    const base = get().clock.elapsedTime;
    function tick(t: number) {
      if (t0 === null) t0 = t;
      // R3F frameloop="never" derives delta from timestamp - clock.elapsedTime (seconds).
      // the store's advance is bound to this canvas's root only
      advance(base + (t - t0) / 1000);
      id = win.requestAnimationFrame(tick);
    }
    id = win.requestAnimationFrame(tick);
    return () => win.cancelAnimationFrame(id);
  }, [win, active, advance, get]);
  return null;
}

type SceneProps = {
  frame: ProbeFrame;
  cells: Uint8Array | null;
  heat: Uint8Array | null;
  moe: boolean;
  L: number;
  E: number;
  dark: boolean;
  paused: boolean;
  bloom: boolean;
  sparks: boolean;
  overlay: HTMLDivElement;
  setHover: (h: Hover) => void;
  hudSinkRef: React.RefObject<HudSink | null>;
};

/** Everything inside the canvas. Remounted (key) when the model's shape changes. */
function Scene({ frame, cells, heat, moe, L, E, dark, paused, bloom, sparks, overlay, setHover, hudSinkRef }: SceneProps) {
  const sphereHost = useRef<THREE.Group>(null);
  const poolHost = useRef<THREE.Group>(null);
  const sphere = useRef<DataSphere | null>(null);
  const pool = useRef<StoragePool | null>(null);
  const locked = useRef(-1);
  const [spinning, setSpinning] = useState(true);
  const resume = useRef<ReturnType<typeof setTimeout>>(undefined);
  const hudAt = useRef(0);
  const lastSeq = useRef(-1); // the frame whose work was last handed to the engine
  const { gl, camera, size, invalidate } = useThree();
  const colors = useMemo(() => readColors(dark), [dark]);

  // build the sphere and the rings imperatively (plain three.js classes), mount them in the groups
  useEffect(() => {
    const s = new DataSphere(L, E, moe);
    const p = new StoragePool(overlay);
    sphereHost.current!.add(s.group);
    poolHost.current!.add(p.group);
    sphere.current = s;
    pool.current = p;
    return () => {
      s.group.removeFromParent();
      p.group.removeFromParent();
      s.dispose();
      p.dispose();
      sphere.current = null;
      pool.current = null;
    };
  }, [L, E, moe, overlay]);

  useEffect(() => {
    sphere.current?.setColors(colors, bloom);
    pool.current?.setColors({ line: colors.line, urgent: colors.urgent, stream: colors.warm }, dark ? THREE.AdditiveBlending : THREE.NormalBlending);
    pool.current?.setPixelRatio(gl.getPixelRatio());
    sphere.current?.setPixelRatio(gl.getPixelRatio());
    sphere.current?.setEffects({ sparks });
    invalidate();
  }, [colors, bloom, sparks, dark, gl, invalidate, L, E, moe, overlay]);

  // live data
  useEffect(() => {
    const s = sphere.current;
    const p = pool.current;
    if (!s || !p) return;
    const pr = frame.proc;
    const ded = pr?.gpu_dedicated_mb ?? 0;
    const sh = pr?.gpu_shared_mb ?? 0;
    const sharedShare = !moe && (pr?.demoted || sh > 0) ? sh / Math.max(1, ded + sh) : 0;
    const fresh = lastSeq.current !== frame.seq;
    lastSeq.current = frame.seq;
    s.setData(
      {
        moe,
        resident: moe ? cells : null,
        layerMb: moe ? null : (frame.layers ?? null),
        heat: moe && heat && heat.length === L * E ? heat : null,
        demotedShare: pr?.demoted ? sharedShare : 0,
        traced: moe && frame.topk != null && !!frame.act && (frame.act.last_ms ?? Infinity) < 5000,
        genTps: frame.act?.tps ?? frame.llm.gen_tps,
        phase: frame.act?.phase ?? (frame.llm.slots.some((x) => x.phase === "prompt") ? "reading" : frame.llm.gen_tps > 0 ? "gen" : "idle"),
        // a frame's work is replayed once: this effect also re-runs on pause and theme changes
        genN: fresh ? (frame.act?.gen_n ?? 0) : 0,
        promptN: fresh ? (frame.act?.prompt_n ?? 0) : 0,
      },
      paused,
    );
    p.set({
      vramUsed: frame.sys.vram_used_mb,
      vramTotal: frame.sys.vram_total_mb ?? 4096,
      ramUsed: frame.sys.ram_used_mb,
      ramTotal: frame.sys.ram_total_mb,
      standby: frame.sys.standby_mb,
      expert: moe && frame.resident ? { mb: frame.resident.expert_mb, total: frame.resident.expert_total_mb } : null,
      diskMbs: frame.sys.disk_read_mbs,
      sharedShare,
      genTps: frame.llm.gen_tps,
    });
    if (moe && frame.recent?.tokens.length && frame.topk) s.addTokens(decodeRecent(frame.recent), frame.topk, performance.now());
    invalidate();
  }, [frame, cells, heat, moe, L, E, paused, invalidate, overlay]);

  // fit the camera to the box: wide boxes show the memory rings too; narrow (phone) boxes fit the
  // model itself to the width and let the outer memory rings run off the edges
  useEffect(() => {
    const aspect = size.width / Math.max(1, size.height);
    const narrow = size.width < 448; // @md/brain (28rem): the compact HUD and no ring labels
    camera.position.setLength(narrow ? Math.max(4.4, 4.9 / aspect) : Math.max(4.4, 6.2 / aspect));
    camera.updateProjectionMatrix();
    invalidate();
  }, [size.width, size.height, camera, invalidate]);

  useEffect(() => () => clearTimeout(resume.current), []);

  useFrame((state, dt) => {
    const s = sphere.current;
    const p = pool.current;
    if (!s || !p) return;
    const rate = frame.act?.tps ?? frame.llm.gen_tps;
    const now = performance.now();
    const moving = s.tick(now, Math.min(dt, 0.1), paused, rate, state.camera);
    if (now - hudAt.current > 125) {
      hudAt.current = now;
      hudSinkRef.current?.(s.hud);
    }
    const streaming = p.tick(Math.min(dt, 0.1), paused);
    p.placeLabels(state.camera, state.size.width, state.size.height, poolHost.current!);
    if (paused && (moving || streaming)) state.invalidate();
  });

  const at = (e: ThreeEvent<PointerEvent | MouseEvent>, i: number): Hover => {
    const s = sphere.current!;
    const layer = s.engine.layerOf(i);
    return { x: e.nativeEvent.offsetX, y: e.nativeEvent.offsetY, layer, e: i - s.engine.layout.start[layer], fired: s.engine.firedCount(i) };
  };

  return (
    <>
      <OrbitControls
        makeDefault
        enablePan={false}
        enableDamping
        dampingFactor={0.08}
        minDistance={2.6}
        maxDistance={11}
        autoRotate={!paused && spinning}
        autoRotateSpeed={0.45}
        onStart={() => {
          clearTimeout(resume.current);
          setSpinning(false);
        }}
        onEnd={() => {
          clearTimeout(resume.current);
          resume.current = setTimeout(() => setSpinning(true), 4000);
        }}
      />
      <group
        ref={sphereHost}
        onPointerMove={(e) => {
          const i = sphere.current?.hit(e.object, e.instanceId) ?? -1;
          if (i < 0 || locked.current >= 0) return;
          e.stopPropagation();
          setHover(at(e, i));
        }}
        onPointerOut={() => {
          if (locked.current < 0) setHover(null);
        }}
        onClick={(e) => {
          const i = sphere.current?.hit(e.object, e.instanceId) ?? -1;
          if (i < 0 || e.delta > 5) return;
          e.stopPropagation();
          const again = locked.current === i;
          locked.current = again ? -1 : i;
          sphere.current?.select(again ? -1 : i);
          setHover(again ? null : at(e, i));
          invalidate();
        }}
        onPointerMissed={() => {
          // a tap on empty space releases a locked helper
          if (locked.current < 0) return;
          locked.current = -1;
          sphere.current?.select(-1);
          setHover(null);
          invalidate();
        }}
      />
      <group ref={poolHost} />
    </>
  );
}

function Key({ swatch, label, line, hollow, dim, fire }: { swatch?: string; label: string; line?: boolean; hollow?: boolean; dim?: boolean; fire?: boolean }) {
  return (
    <span className="data inline-flex items-center gap-1.5 text-[11px] tracking-[0.06em] text-muted-foreground uppercase">
      {line ? (
        <span className="h-px w-3" style={{ background: fire ? "var(--holo-fire)" : "var(--holo-line)", opacity: dim ? 0.45 : 1 }} />
      ) : hollow ? (
        <span className="h-px w-3 border-t border-dashed border-[var(--holo-dim)]" />
      ) : (
        <span className="h-[6px] w-[9px]" style={{ background: swatch }} />
      )}
      {label}
    </span>
  );
}

function describe(h: NonNullable<Hover>, f: ProbeFrame, cells: Uint8Array | null, heat: Uint8Array | null, E: number, moe: boolean) {
  if (moe && cells) {
    const i = h.layer * E + h.e;
    const v = cells[i] ?? 0;
    const lv = heat?.[i] ?? 0;
    return `L${pad2(h.layer)} · HELPER ${String(h.e).padStart(3, "0")} · ${Math.round((v / 15) * 100)}% IN RAM${
      heat ? ` · ${["NOT PICKED LATELY", "PICKED", "PICKED OFTEN", "HOT"][lv]}` : ""
    }${h.fired ? ` · IN ${h.fired} RECENT TOKEN${h.fired > 1 ? "S" : ""}` : ""}`;
  }
  const size = f.layers?.[h.layer];
  return `L${pad2(h.layer)} · ${size ? mb(size) : "—"} · ON GPU`;
}
