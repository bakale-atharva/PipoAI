"use client";

import { useEffect, useRef, type RefObject } from "react";
import type { ProbeFrame } from "@/lib/types";
import type { HudState } from "./DataSphere";

/**
 * The holographic readouts around the sphere (DOM, so text stays crisp). Values that follow the
 * frame (phase, tok/s) render with React once a second; values that follow the animation (layer,
 * helpers working, the last token's strip) are written straight into the DOM by `sinkRef` at ~8 Hz,
 * so nothing re-renders per animation frame. Responsive by container query: one compact line
 * below 28rem, full corners above; the strip from 24rem. aria-hidden: the figure label and the
 * table view are the accessible source.
 */

export type HudSink = (s: HudState) => void;

const PHASE = { gen: "Generating", reading: "Reading", idle: "Idle" } as const;

export function Hud({
  frame,
  dense,
  topk,
  paused,
  onTogglePause,
  sinkRef,
}: {
  frame: ProbeFrame;
  /** dense model: whole layers work, so the HUD counts layers and the strip has one cell per layer */
  dense: boolean;
  topk: number;
  paused: boolean;
  onTogglePause: () => void;
  sinkRef: RefObject<HudSink | null>;
}) {
  const layer = useRef<HTMLSpanElement>(null);
  const layerShort = useRef<HTMLSpanElement>(null);
  const firing = useRef<HTMLSpanElement>(null);
  const strip = useRef<HTMLCanvasElement>(null);

  const phase = frame.act?.phase ?? (frame.llm.slots.some((x) => x.phase === "prompt") ? "reading" : frame.llm.gen_tps > 0 ? "gen" : "idle");
  const tps = frame.act?.tps ?? frame.llm.gen_tps;
  const name = frame.model?.id ?? "model";

  useEffect(() => {
    const cv = strip.current;
    const ctx = cv?.getContext("2d") ?? null;
    let fire = "#ff2a2a", dim = "#5a3a12";
    const readColors = () => {
      const cs = getComputedStyle(document.documentElement);
      fire = cs.getPropertyValue("--holo-fire").trim() || fire;
      dim = cs.getPropertyValue("--holo-dim").trim() || dim;
    };
    readColors();
    let n = 0;
    sinkRef.current = (s) => {
      const text = s.front >= 0 ? `${String(s.front + 1).padStart(2, "0")} / ${s.L}` : `-- / ${s.L}`;
      if (layer.current) layer.current.textContent = text;
      if (layerShort.current) layerShort.current.textContent = s.front >= 0 ? `L${s.front + 1}` : "L--";
      if (firing.current) firing.current.textContent = String(s.firing);
      if (!cv || !ctx) return;
      if (n++ % 40 === 0) readColors(); // theme may have changed
      // the last token: one column per layer, one cell per pick, lit up to the wave front
      const cell = 3, gap = 1;
      const w = s.L * (cell + gap), h = topk * (cell + gap);
      if (cv.width !== w || cv.height !== h) {
        cv.width = w;
        cv.height = h;
      }
      ctx.clearRect(0, 0, w, h);
      for (let l = 0; l < s.L; l++) {
        const picks = s.strip?.[l]?.length ?? 0;
        const lit = s.strip && l <= s.front;
        for (let k = 0; k < topk; k++) {
          ctx.fillStyle = lit && k < picks ? fire : dim;
          ctx.globalAlpha = lit && k < picks ? 1 : 0.55;
          ctx.fillRect(l * (cell + gap), k * (cell + gap), cell, cell);
        }
      }
      ctx.globalAlpha = 1;
    };
    return () => {
      sinkRef.current = null;
    };
  }, [sinkRef, topk]);

  const corner = "pointer-events-none absolute z-10 data uppercase tracking-[0.14em] text-[10px] text-muted-foreground";
  const bracket = "border-[var(--holo-line)]/50";

  return (
    <>
      {/* narrow: one compact line */}
      <div className={`${corner} left-3 top-3 right-24 @md/brain:hidden`} aria-hidden>
        <span className={phase === "gen" ? "text-[var(--holo-fire)]" : ""}>{PHASE[phase]}</span>
        {" · "}
        <span className="text-foreground">{tps.toFixed(1)}</span> tok/s · <span ref={layerShort}>L--</span>
      </div>

      {/* wide: top-left identity, phase and rate */}
      <div className={`${corner} left-3 top-3 hidden border-l border-t ${bracket} py-1.5 pl-2 pr-3 @md/brain:block`} aria-hidden>
        <div className="max-w-[16rem] truncate">{name}</div>
        <div className="mt-1 flex items-center gap-1.5">
          <span
            className={`size-[6px] rounded-full ${phase === "gen" ? "animate-pulse bg-[var(--holo-fire)]" : phase === "reading" ? "bg-[var(--holo-1)]" : "bg-[var(--holo-dim)]"}`}
          />
          {PHASE[phase]}
        </div>
        <div className="mt-1 text-[22px] leading-none tracking-normal text-foreground tabular-nums">
          {tps.toFixed(1)}
          <span className="ml-1 text-[10px] tracking-[0.14em] text-muted-foreground">tok/s</span>
        </div>
      </div>

      {/* wide: top-right live layer and helpers working */}
      <div className={`${corner} right-3 top-12 hidden border-r border-t ${bracket} py-1.5 pl-3 pr-2 text-right @md/brain:block`} aria-hidden>
        <div>
          Layer <span ref={layer} className="text-foreground tabular-nums">--</span>
        </div>
        <div className="mt-1">
          {dense ? "Layers working" : "Helpers working"} <span ref={firing} className="text-[var(--holo-fire)] tabular-nums">0</span>
        </div>
        <div className="mt-1">{dense ? "Dense · every weight per token" : `Top-${topk} per layer`}</div>
      </div>

      {/* the last token's picks, layer by layer */}
      <div className={`${corner} bottom-9 left-3 hidden @sm/brain:block`} aria-hidden>
        <div className="mb-1">{dense ? "Last sweep · layers →" : "Last token · layers →"}</div>
        <canvas ref={strip} className="block h-auto w-[min(12rem,40cqw)] [image-rendering:pixelated]" />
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
