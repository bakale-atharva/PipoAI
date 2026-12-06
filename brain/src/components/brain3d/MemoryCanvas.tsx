"use client";

import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type RefObject } from "react";
import * as THREE from "three";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { OrbitControls, PerformanceMonitor } from "@react-three/drei";
import { Bloom, EffectComposer } from "@react-three/postprocessing";
import { getDark, getPaused, hasWebGL, no, readColors, setPaused, subPause, subTheme } from "./holo";
import { MemorySphere, type MemNode } from "./MemorySphere";

/**
 * The memory core's canvas: MemorySphere in an R3F scene (same frame as the model page: flat
 * linear, bloom in dark mode only, effects shed on slow devices, off-screen pause, Pause button,
 * vertical swipes scroll the page on phones), DOM HUD readouts, hover and tap to pick a note, and
 * camera flights to a region or a note. Load with next/dynamic (ssr: false).
 */

export type Fly = { kind: "region"; r: number; seq: number } | { kind: "note"; i: number; seq: number } | null;
export type RecallSink = (indices: number[]) => void;
export type HudInfo = {
  notes: number;
  links: number;
  regions: number;
  built: string; // e.g. "06 DEC 17:20 · FAST"
  recallsToday: number | null;
  lastRecall: { at: number; hits: number; ms: number } | null;
  live: "connecting" | "live" | "off";
};

type Api = { pick: (x: number, y: number) => number };

export default function MemoryCanvas({
  nodes,
  links,
  nRegions,
  vis,
  selected,
  fly,
  hud,
  recallRef,
  onPick,
  describe,
}: {
  nodes: MemNode[];
  links: [number, number][];
  nRegions: number;
  vis: Uint8Array;
  selected: number;
  fly: Fly;
  hud: HudInfo;
  recallRef: RefObject<RecallSink | null>;
  onPick: (i: number) => void;
  describe: (i: number) => string;
}) {
  const [webgl] = useState(hasWebGL);
  const [visible, setVisible] = useState(true);
  const [shed, setShed] = useState(0);
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const api = useRef<Api | null>(null);
  const down = useRef<{ x: number; y: number } | null>(null);
  const dark = useSyncExternalStore(subTheme, getDark, no);
  const paused = useSyncExternalStore(subPause, getPaused, no);
  const bloom = dark && shed < 1;

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    let onScreen = true;
    const update = () => setVisible(onScreen && !document.hidden);
    const io = new IntersectionObserver(([en]) => {
      onScreen = en.isIntersecting;
      update();
    });
    io.observe(el);
    document.addEventListener("visibilitychange", update);
    return () => {
      io.disconnect();
      document.removeEventListener("visibilitychange", update);
    };
  }, []);

  const local = (e: React.PointerEvent) => {
    const r = box.current!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };

  return (
    <figure className="@container/brain relative" aria-label="max's memory as a holographic core: one cluster per region, one shape per note. Use the table view for every note.">
      <div
        ref={box}
        className="relative aspect-square max-h-[78svh] w-full overflow-hidden [&_canvas]:!touch-pan-y @2xl/brain:aspect-[16/10]"
        onPointerDown={(e) => (down.current = local(e))}
        onPointerMove={(e) => {
          if (e.pointerType !== "mouse") return;
          const p = local(e);
          const i = api.current?.pick(p.x, p.y) ?? -1;
          setHover(i >= 0 ? { i, ...p } : null);
        }}
        onPointerLeave={() => setHover(null)}
        onPointerUp={(e) => {
          const p = local(e);
          const d = down.current;
          down.current = null;
          if (!d || Math.hypot(p.x - d.x, p.y - d.y) > 6) return; // a drag, not a tap
          const i = api.current?.pick(p.x, p.y) ?? -1;
          onPick(i);
          // touch: show what was tapped; mouse: the camera flies, so drop the hover label
          setHover(i >= 0 && e.pointerType !== "mouse" ? { i, ...p } : null);
        }}
      >
        {webgl && (
          <Canvas
            className="!absolute inset-0"
            aria-hidden
            dpr={shed >= 3 ? 1 : [1, 1.5]}
            flat
            linear
            gl={{ antialias: true, alpha: true, powerPreference: "high-performance" }}
            camera={{ fov: 35, near: 0.1, far: 60, position: [0, 0.9, 5.2] }}
            frameloop={!visible ? "never" : paused ? "demand" : "always"}
          >
            <PerformanceMonitor onDecline={() => setShed((n) => Math.min(3, n + 1))} />
            <Scene {...{ nodes, links, nRegions, vis, selected, fly, dark, paused, bloom, sparks: shed < 2, recallRef, apiRef: api }} />
            {bloom && (
              <EffectComposer multisampling={0}>
                <Bloom mipmapBlur luminanceThreshold={1} luminanceSmoothing={0.2} intensity={0.5} radius={0.55} />
              </EffectComposer>
            )}
          </Canvas>
        )}
        {webgl ? (
          <MemoryHud hud={hud} paused={paused} onTogglePause={() => setPaused(!paused)} />
        ) : (
          <div className="absolute inset-0 grid place-items-center p-6 text-center text-[13px] text-muted-foreground">
            This browser has no WebGL, so the memory core can&apos;t be drawn. The table view has every note.
          </div>
        )}
        {webgl && (
          <span className="data pointer-events-none absolute bottom-3 left-3 z-10 text-[10px] tracking-[0.14em] text-muted-foreground uppercase">
            <span className="hidden @md/brain:inline">Drag to rotate · scroll to zoom · </span>
            <span className="@md/brain:hidden">Swipe sideways to rotate · </span>
            tap a note
          </span>
        )}
        {hover && (
          <div
            role="tooltip"
            className="inverted data pointer-events-none absolute z-20 max-w-[calc(100%-1.5rem)] px-2 py-1 text-[12px]"
            style={{ left: `clamp(0.75rem, ${hover.x + 12}px, calc(100% - 17rem))`, top: hover.y + 14 }}
          >
            {describe(hover.i)}
          </div>
        )}
      </div>
    </figure>
  );
}

type SceneProps = {
  nodes: MemNode[];
  links: [number, number][];
  nRegions: number;
  vis: Uint8Array;
  selected: number;
  fly: Fly;
  dark: boolean;
  paused: boolean;
  bloom: boolean;
  sparks: boolean;
  recallRef: RefObject<RecallSink | null>;
  apiRef: RefObject<Api | null>;
};

function Scene({ nodes, links, nRegions, vis, selected, fly, dark, paused, bloom, sparks, recallRef, apiRef }: SceneProps) {
  const host = useRef<THREE.Group>(null);
  const sphere = useRef<MemorySphere | null>(null);
  const [spinning, setSpinning] = useState(true);
  const resume = useRef<ReturnType<typeof setTimeout>>(undefined);
  const flight = useRef<{ fly: NonNullable<Fly>; arrived: boolean } | null>(null);
  const tgt = useRef(new THREE.Vector3());
  const want = useRef(new THREE.Vector3());
  const { gl, camera, size, invalidate } = useThree();
  const colors = useMemo(() => readColors(dark), [dark]);

  useEffect(() => {
    const s = new MemorySphere(nodes, links, nRegions);
    host.current!.add(s.group);
    sphere.current = s;
    return () => {
      s.group.removeFromParent();
      s.dispose();
      sphere.current = null;
    };
  }, [nodes, links, nRegions]);

  useEffect(() => {
    const s = sphere.current;
    if (!s) return;
    s.setColors(colors, bloom);
    s.setPixelRatio(gl.getPixelRatio());
    s.setEffects({ sparks });
    invalidate();
  }, [colors, bloom, sparks, gl, invalidate, nodes, links, nRegions]);

  useEffect(() => {
    sphere.current?.setVis(vis);
    invalidate();
  }, [vis, invalidate, nodes, links, nRegions]);

  useEffect(() => {
    sphere.current?.select(selected);
    invalidate();
  }, [selected, invalidate, nodes, links, nRegions]);

  // live recall, from the page's Pusher subscription
  useEffect(() => {
    recallRef.current = (ix) => {
      sphere.current?.recall(ix, performance.now());
      invalidate();
    };    return () => {
      recallRef.current = null;
    };
  }, [recallRef, invalidate]);

  // picking, for the page's pointer handlers (CSS px in the canvas box)
  useEffect(() => {
    apiRef.current = { pick: (x, y) => sphere.current?.pick(x, y, size.width, size.height, camera) ?? -1 };
    return () => {
      apiRef.current = null;
    };
  }, [apiRef, size.width, size.height, camera]);

  // a new flight: stop the drift and turn the target to face the viewer
  useEffect(() => {
    flight.current = fly ? { fly, arrived: false } : null;
    sphere.current?.lock(!!fly);
    invalidate();
  }, [fly, invalidate]);

  // fit: the whole core on any box shape
  useEffect(() => {
    const aspect = size.width / Math.max(1, size.height);
    camera.position.setLength(Math.max(4.2, 5.0 / Math.min(1, aspect)));
    camera.updateProjectionMatrix();
    invalidate();
  }, [size.width, size.height, camera, invalidate]);

  useEffect(() => () => clearTimeout(resume.current), []);

  useFrame((state, dt) => {
    const s = sphere.current;
    if (!s) return;
    const moving = s.tick(performance.now(), Math.min(dt, 0.1), paused, state.camera);
    const f = flight.current;
    let flying = false;
    if (f && !f.arrived) {
      const t = f.fly.kind === "region" ? s.regionWorld(f.fly.r, tgt.current) : s.noteWorld(f.fly.i, tgt.current);
      const narrow = Math.min(1, state.size.width / Math.max(1, state.size.height));
      const dist = s.frameDistance(f.fly.kind, f.fly.kind === "region" ? f.fly.r : 0) / narrow;
      if (t.lengthSq() < 1e-6) t.copy(state.camera.position);
      want.current.copy(t).normalize().multiplyScalar(dist);
      state.camera.position.lerp(want.current, 1 - Math.exp(-Math.min(dt, 0.1) * 3.5));
      state.camera.lookAt(0, 0, 0);
      if (state.camera.position.distanceTo(want.current) < 0.01) f.arrived = true;
      flying = true;
    }
    if (paused && (moving || flying)) state.invalidate();
  });

  return (
    <>
      <OrbitControls
        makeDefault
        enablePan={false}
        enableDamping
        dampingFactor={0.08}
        minDistance={1.8}
        maxDistance={10}
        autoRotate={!paused && spinning && !fly}
        autoRotateSpeed={0.4}
        onStart={() => {
          clearTimeout(resume.current);
          setSpinning(false);
          if (flight.current) flight.current.arrived = true; // the user takes over
        }}
        onEnd={() => {
          clearTimeout(resume.current);
          resume.current = setTimeout(() => setSpinning(true), 4000);
        }}
      />
      <group ref={host} />
    </>
  );
}

function ago(ms: number) {
  const s = Math.max(0, Math.round(ms / 1000));
  return s < 60 ? `${s}s ago` : s < 3600 ? `${Math.round(s / 60)}m ago` : `${Math.round(s / 3600)}h ago`;
}

function MemoryHud({ hud, paused, onTogglePause }: { hud: HudInfo; paused: boolean; onTogglePause: () => void }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const corner = "pointer-events-none absolute z-10 data uppercase tracking-[0.14em] text-[10px] text-muted-foreground";
  const bracket = "border-[var(--holo-line)]/50";
  const fresh = hud.lastRecall && now - hud.lastRecall.at < 4000;
  const last = hud.lastRecall ? `${ago(now - hud.lastRecall.at)} · ${hud.lastRecall.hits} notes · ${Math.round(hud.lastRecall.ms)} ms` : "none yet";
  return (
    <>
      <div className={`${corner} left-3 top-3 right-24 @md/brain:hidden`} aria-hidden>
        <span className="text-foreground">{hud.notes}</span> notes · <span className="text-foreground">{hud.regions}</span> regions ·{" "}
        <span className={fresh ? "text-[var(--holo-fire)]" : ""}>recall {hud.lastRecall ? ago(now - hud.lastRecall.at) : "--"}</span>
      </div>

      <div className={`${corner} left-3 top-3 hidden border-l border-t ${bracket} py-1.5 pl-2 pr-3 @md/brain:block`} aria-hidden>
        <div>max&apos;s memory</div>
        <div className="mt-1 text-[22px] leading-none tracking-normal text-foreground tabular-nums">
          {hud.notes}
          <span className="ml-1 text-[10px] tracking-[0.14em] text-muted-foreground">notes</span>
        </div>
        <div className="mt-1">
          <span className="text-foreground tabular-nums">{hud.links}</span> links · <span className="text-foreground tabular-nums">{hud.regions}</span> regions
        </div>
      </div>

      <div className={`${corner} right-3 top-12 hidden border-r border-t ${bracket} py-1.5 pl-3 pr-2 text-right @md/brain:block`} aria-hidden>
        <div>Built {hud.built}</div>
        <div className="mt-1 flex items-center justify-end gap-1.5">
          <span
            className={`size-[6px] rounded-full ${fresh ? "animate-pulse bg-[var(--holo-fire)]" : hud.live === "live" ? "bg-[var(--holo-1)]" : "bg-[var(--holo-dim)]"}`}
          />
          {hud.live === "live" ? "Live" : hud.live === "connecting" ? "Connecting" : "Live recall off"}
          {hud.recallsToday != null && (
            <>
              {" · "}
              <span className="text-foreground tabular-nums">{hud.recallsToday}</span> recalls today
            </>
          )}
        </div>
        <div className="mt-1">
          Last recall <span className={fresh ? "text-[var(--holo-fire)]" : "text-foreground"}>{last}</span>
        </div>
      </div>

      <button
        type="button"
        onClick={onTogglePause}
        className="data absolute right-3 top-3 z-20 border border-[var(--holo-line)]/60 bg-background/40 px-2 py-1 text-[10px] tracking-[0.14em] text-muted-foreground uppercase backdrop-blur-sm hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2"
        aria-pressed={paused}
      >
        {paused ? "Play" : "Pause"}
      </button>
    </>
  );
}
