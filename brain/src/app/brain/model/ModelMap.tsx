"use client";

import { AnimatePresence, motion } from "motion/react";
import dynamic from "next/dynamic";
import Pusher from "pusher-js";
import { useEffect, useState } from "react";
import { PipView, usePip } from "@/components/brain3d/PipBrain";
import { DURATION, EASE_OUT_EXPO, FadeIn, SignalFlash } from "@/components/motion";
import { FigureStrip, Frame, PageHeader } from "@/components/PageHeader";
import { SignalBand } from "@/components/SignalBand";
import { decodeGrid, decodeHeat, SLOT_NAMES } from "@/lib/frame";
import { ago, mb, pad2 } from "@/lib/format";
import type { CloudCall, CloudLive, ProbeFrame } from "@/lib/types";

// WebGL exists only in the browser: never rendered on the server (no hydration to mismatch).
const Brain3D = dynamic(() => import("@/components/brain3d/Brain3D"), {
  ssr: false,
  loading: () => (
    <div className="mt-4 grid aspect-square max-h-[78svh] w-full place-items-center @2xl/main:aspect-[16/10]">
      <span className="signal-label">Drawing the brain</span>
    </div>
  ),
});

const CHANNEL = "private-pipo-model";
const OFFLINE_MS = 15_000;
const HISTORY = 120; // seconds of speed history in the signal band

type Conn = "connecting" | "subscribed" | "denied" | "error";

export default function ModelMap({ pusherKey, cluster }: { pusherKey: string; cluster: string }) {
  const [frame, setFrame] = useState<ProbeFrame | null>(null);
  const [cells, setCells] = useState<Uint8Array | null>(null);
  const [heat, setHeat] = useState<Uint8Array | null>(null);
  const [lastAt, setLastAt] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const [conn, setConn] = useState<Conn>("connecting");
  const [hist, setHist] = useState<{ gen: number[]; prompt: number[] }>({
    gen: new Array(HISTORY).fill(0),
    prompt: new Array(HISTORY).fill(0),
  });
  const [view, setView] = useState<"brain" | "table">("brain");
  const pip = usePip();

  useEffect(() => {
    const pusher = new Pusher(pusherKey, {
      cluster,
      channelAuthorization: { endpoint: "/api/pusher/auth", transport: "ajax" },
    });
    const ch = pusher.subscribe(CHANNEL);
    ch.bind("pusher:subscription_succeeded", () => setConn("subscribed"));
    ch.bind("pusher:subscription_error", (e: { status?: number }) => setConn(e?.status === 403 ? "denied" : "error"));
    ch.bind("frame", async (data: unknown) => {
      const f = (typeof data === "string" ? JSON.parse(data) : data) as ProbeFrame;
      setFrame(f);
      setLastAt(Date.now());
      setHist((h) => ({
        gen: [...h.gen.slice(1), f.llm.gen_tps],
        prompt: [...h.prompt.slice(1), f.llm.slots.some((s) => s.phase === "prompt") ? 1 : 0],
      }));
      if (f.grid) {
        try {
          setCells(await decodeGrid(f.grid));
        } catch {
          setCells(null);
        }
      } else setCells(null);
      if (f.heat) {
        try {
          setHeat(await decodeHeat(f.heat));
        } catch {
          setHeat(null);
        }
      } else setHeat(null);
    });
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      clearInterval(tick);
      pusher.unsubscribe(CHANNEL);
      pusher.disconnect();
    };
  }, [pusherKey, cluster]);

  const offline = lastAt > 0 && now - lastAt > OFFLINE_MS;
  const m = frame?.model;
  const cloudLive = frame?.cloud?.live.length ?? 0;
  // max's own model (OpenClaw config). A gateway model leads the header; the loaded local model goes second.
  const agentRef = frame?.cloud?.agent ?? null;
  const agentCloud = !!agentRef && agentRef.startsWith("gateway/");
  const agentName = agentRef ? prettyModel(agentRef) : null;
  const maxCall = frame?.cloud ? [...frame.cloud.live, ...frame.cloud.recent].find((c) => c.who === "max") : undefined;
  const localLine = m
    ? `LOCAL · ${m.id} · ${m.tier ?? m.kind} · ${m.kind === "moe" ? `${m.n_layers} LAYERS × ${m.n_expert} EXPERTS` : `${m.n_layers} LAYERS · ON GPU`}`
    : "LOCAL · NO MODEL LOADED";
  const peak = Math.max(1, ...hist.gen);
  const sinceLabels = ["−120 S", "−90 S", "−60 S", "−30 S", "Now"];
  const modelLabel = agentCloud && agentName ? agentName : m ? (m.tier ?? m.kind) : cloudLive ? "Cloud" : "Off";
  const pipButton = (
    <button
      type="button"
      onClick={pip.win ? pip.close : pip.open}
      aria-label={pip.win ? "Bring the brain back to this page" : "Float the brain in a picture-in-picture window"}
      className="data h-8 border border-rule px-3 text-[12px] uppercase transition-colors duration-[120ms] hover:bg-tile"
    >
      {pip.win ? "Bring back" : "Float"}
    </button>
  );

  return (
    <FadeIn>
      <PageHeader
        title="Model"
        keyBlock={modelLabel}
        meta={
          agentCloud && agentName ? (
            <>
              {`MAX · ${agentName} · CLOUD`}
              {maxCall ? ` · LAST ANSWER ${maxCall.provider} ${maxCall.model}` : ""}
              <br />
              {localLine}
            </>
          ) : m ? (
            <>
              {m.file}
              <br />
              {m.kind === "moe"
                ? `${m.n_layers} LAYERS × ${m.n_expert} EXPERTS · ${m.n_expert_used} PER TOKEN`
                : `${m.n_layers} LAYERS · DENSE · ON GPU`}
            </>
          ) : lastAt ? (
            cloudLive ? (
              "NO LOCAL MODEL · CLOUD ANSWERING"
            ) : (
              "NO MODEL LOADED"
            )
          ) : (
            "WAITING FOR THE LAPTOP"
          )
        }
        signal={
          <SignalBand
            output={hist.gen.map((v) => (v / peak) * 2.8)}
            input={hist.prompt}
            labels={sinceLabels}
            ariaLabel={`Generation speed over the last ${HISTORY} seconds; peak ${peak.toFixed(1)} tokens per second`}
          />
        }
      />

      <div className="mt-6 px-3 @3xl/main:px-6">
        <AnimatePresence initial={false}>
          {(offline || conn === "denied" || conn === "error") && (
            <motion.div
              key="banner"
              initial={{ opacity: 0.6, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              transition={{ duration: DURATION.base, ease: EASE_OUT_EXPO }}
              className="mb-6"
            >
              <Frame title={conn === "denied" ? "Not allowed to watch" : conn === "error" ? "Couldn't connect" : "Laptop offline"} tone="error">
                {conn === "denied"
                  ? "The server refused this account for the live channel."
                  : conn === "error"
                    ? "Pusher refused the subscription. Check the PUSHER_* settings on the server, then reload."
                    : `No frame for ${Math.round((now - lastAt) / 1000)} s. The laptop is asleep, off, or the probe stopped (start-all.ps1 starts it).`}
              </Frame>
            </motion.div>
          )}
        </AnimatePresence>
        {!lastAt && conn !== "denied" && conn !== "error" && (
          <Frame title="Waiting for the laptop">
            {conn === "connecting" ? "Connecting to the live channel." : "Subscribed."} The probe checks for viewers every 10 s, so the first frame can
            take that long. Nothing arrives if the laptop is off or the probe isn&apos;t running.
          </Frame>
        )}
      </div>

      {frame && (
        <div className={offline ? "opacity-60 transition-opacity duration-200" : "transition-opacity duration-200"}>
          <Figures f={frame} />
          <Cloud f={frame} now={now} />
          <Slots f={frame} />
          {/* outside the brain section, so the window keeps its strip (and says so) while no model is loaded */}
          {pip.win && (
            <PipView
              frame={frame}
              cells={cells}
              heat={heat}
              win={pip.win}
              label={modelLabel}
              drawable={!!m && (m.kind === "dense" || (!!cells && !!frame.grid))}
            />
          )}
          {m && (m.kind === "dense" || (cells && frame.grid)) && (
            <section className="mt-8 px-3 pb-12 @3xl/main:px-6">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rule pb-3">
                <h2 className="signal-label">
                  <span className="text-foreground">The brain</span> /{" "}
                  {m.kind === "moe" && frame.grid
                    ? `${pad2(frame.grid.rows)} layers × ${frame.grid.cols} experts`
                    : `${pad2(frame.layers?.length ?? m.n_layers)} layers`}
                </h2>
                <div className="flex items-center gap-2">
                  {pip.supported && pipButton}
                  <Segmented value={view} onChange={setView} options={["brain", "table"]} label="View" />
                </div>
              </div>
              {m.kind === "dense" && <Demotion f={frame} />}
              {view === "brain" ? (
                pip.win ? (
                  <div className="mt-4 grid aspect-square max-h-[78svh] w-full place-items-center border border-rule @2xl/main:aspect-[16/10]">
                    <div className="flex flex-col items-center gap-3 p-6 text-center">
                      <span className="signal-label">Floating in its own window</span>
                      {pipButton}
                    </div>
                  </div>
                ) : (
                  <Brain3D frame={frame} cells={cells} heat={heat} />
                )
              ) : m.kind === "moe" && cells && frame.grid ? (
                <LayerTable cells={cells} rows={frame.grid.rows} cols={frame.grid.cols} />
              ) : (
                <DenseTable f={frame} />
              )}
              <p className="mt-4 max-w-[72ch] text-[13px] leading-6 text-muted-foreground">
                {m.kind === "moe"
                  ? `Each turning band of circuit traces is one layer, L00 innermost, and the bands spin faster while tokens flow; each short piece of trace on a band is one helper (expert): dashed when its weights are only on the SSD, solid orange with pads when they are in RAM. ${
                      frame.act && frame.topk != null
                        ? `For every generated token the ${frame.topk ?? m.n_expert_used} helpers the router picked in each layer light up red, band by band, joined by the token's path; yellow shows who was picked in the last few seconds. Replayed about 1.4 s behind live.`
                        : "Which helpers each token picks shows when the expert trace is on (PIPO_TRACE=1); until then a ring glows as a token passes through it."
                    } The three wide rings outside are the memory pool: VRAM, RAM (and standby cache), and the SSD the experts stream from.`
                  : "Each turning band is one layer, L00 innermost; brighter means a heavier layer. A dense model uses every weight for every token, so a whole layer fires as each token passes. Windows reports how much of the process sits in shared RAM, not which layers, so the demoted share is spread across the rings."}{" "}
                {frame.note}
              </p>
            </section>
          )}
        </div>
      )}
    </FadeIn>
  );
}

/** "gateway/nemotron" -> "Nemotron", "gateway/nvidia-lightning" -> "Nvidia Lightning". */
function prettyModel(ref: string) {
  const name = ref.split("/").pop() ?? ref;
  return name
    .split(/[-_]/)
    .filter(Boolean)
    .map((w) => w[0].toUpperCase() + w.slice(1))
    .join(" ");
}

function Figures({ f }: { f: ProbeFrame }) {
  const p = f.proc;
  const cells = [
    { label: "Generating", value: f.llm.gen_tps ? f.llm.gen_tps.toFixed(1) : "0", sub: "TOK/S NOW" },
    f.model?.kind === "moe" && f.resident
      ? { label: "Experts in RAM", value: mb(f.resident.expert_mb), sub: `OF ${mb(f.resident.expert_total_mb)}` }
      : {
          label: p?.demoted ? "GPU · demoted" : "GPU",
          value: mb(p?.gpu_dedicated_mb),
          sub: `+ ${mb(p?.gpu_shared_mb)} SHARED RAM`,
          urgent: p?.demoted,
        },
    { label: "RAM", value: mb(f.sys.ram_used_mb), sub: `OF ${mb(f.sys.ram_total_mb)} · ${mb(f.sys.standby_mb)} STANDBY` },
    { label: "VRAM", value: mb(f.sys.vram_used_mb), sub: `OF ${mb(f.sys.vram_total_mb)}` },
    { label: "SSD read", value: f.sys.disk_read_mbs.toFixed(0), sub: "MB/S" },
  ];
  if (f.cloud) {
    const okN = f.cloud.recent.filter((c) => c.ok).length;
    cells.push({
      label: "Cloud",
      value: f.cloud.up ? String(f.cloud.live.length) : "—",
      sub: f.cloud.up ? `${okN}/${f.cloud.recent.length} OK RECENTLY` : "GATEWAY NOT RUNNING",
      urgent: !f.cloud.up,
    });
  }
  return (
    <div className="mt-6">
      <FigureStrip cells={cells} />
    </div>
  );
}

const BADGE = "data border border-rule px-1.5 py-0.5 text-[10px] tracking-[0.1em] uppercase text-muted-foreground";
const CLOUD_HEAD =
  "data grid h-9 items-center gap-4 border-y border-rule px-3 text-[11px] tracking-[0.14em] text-muted-foreground uppercase @3xl/main:px-6";

/** Whole seconds up to a minute and a half, then minutes/hours: "12 S", "3 M". */
function elapsed(ms: number) {
  const s = Math.max(0, Math.round(ms / 1000));
  return s < 90 ? `${s} S` : ago(ms).replace(/^(\d+)/, "$1 ").toUpperCase();
}

function Provider({ name, local }: { name: string; local: boolean }) {
  return <span className={BADGE}>{local ? "Local" : name}</span>;
}

function Cloud({ f, now }: { f: ProbeFrame; now: number }) {
  const c = f.cloud;
  if (!c) return null;
  if (!c.up) {
    return (
      <section className="mt-8">
        <h2 className="signal-label px-3 pb-2 @3xl/main:px-6">
          <span className="text-destructive">Gateway not running</span>
        </h2>
        <p className="border-y border-rule px-3 py-3 text-[13px] text-muted-foreground @3xl/main:px-6">gateway.ps1 starts it.</p>
      </section>
    );
  }
  const sig = `${c.live.length}:${c.recent[0]?.t ?? 0}`;
  const cols = "grid-cols-[12px_minmax(0,1fr)_auto_64px]";
  const recentCols = "grid-cols-[64px_minmax(0,1fr)_56px_72px_64px]";
  return (
    <section className="mt-8">
      <h2 className="signal-label relative px-3 pb-2 @3xl/main:px-6">
        <span className="text-foreground">Cloud</span> / gateway
        <SignalFlash signature={sig} />
      </h2>
      <div role="table" aria-label="Running on the cloud now">
        <div role="row" className={`${CLOUD_HEAD} ${cols}`}>
          {/* the cell stays in the grid (sr-only is absolutely positioned, which took it out and slid
              "Running now" into the 12px dot column); only its text is hidden */}
          <span role="columnheader">
            <span className="sr-only">Live</span>
          </span>
          <span role="columnheader">Running now</span>
          <span role="columnheader">Group</span>
          <span role="columnheader">Elapsed</span>
        </div>
        {c.live.length === 0 && (
          <div role="row" className="border-b border-border px-3 py-3 text-[13px] text-muted-foreground @3xl/main:px-6">
            <span role="cell">Nothing running on the cloud right now.</span>
          </div>
        )}
        {c.live.map((l: CloudLive, i) => (
          <div
            role="row"
            key={`${l.since}-${l.group}-${i}`}
            className={`relative grid min-h-10 ${cols} items-center gap-4 border-b border-border px-3 hover:bg-tile @3xl/main:px-6`}
          >
            <span role="cell" aria-label="Running" className="size-2 animate-pulse rounded-full" style={{ background: "var(--holo-1)" }} />
            <span role="cell" className="flex min-w-0 items-center gap-3 text-[14px]">
              <span className="truncate">{l.model}</span>
              <Provider name={l.provider} local={l.local} />
              <span className="truncate text-muted-foreground">{l.who}</span>
            </span>
            <span role="cell" className="data text-[12px] text-muted-foreground">
              {l.group}
            </span>
            <span role="cell" className="data text-right text-[12px]">
              {elapsed(now - l.since)}
            </span>
          </div>
        ))}
      </div>
      {c.recent.length > 0 && (
        <div role="table" aria-label="Recent cloud calls" className="mt-6">
          <div role="row" className={`${CLOUD_HEAD} ${recentCols}`}>
            <span role="columnheader">Recent</span>
            <span role="columnheader">Model</span>
            <span role="columnheader" className="text-right">
              Time
            </span>
            <span role="columnheader" className="text-right">
              Tokens
            </span>
            <span role="columnheader" className="text-right">
              Ended
            </span>
          </div>
          {c.recent.map((r: CloudCall, i) => (
            <div
              role="row"
              key={`${r.t}-${r.group}-${i}`}
              className={`grid min-h-10 ${recentCols} items-center gap-4 border-b border-border px-3 py-1 hover:bg-tile @3xl/main:px-6 ${
                r.ok ? "" : "text-destructive"
              }`}
            >
              <span role="cell" className="data text-[12px] tracking-[0.1em]">
                {r.ok ? "OK" : "FAILED"}
              </span>
              <span role="cell" className="min-w-0 text-[14px]">
                <span className="flex min-w-0 items-center gap-3">
                  <span className="truncate">{r.model}</span>
                  <Provider name={r.provider} local={r.local} />
                  <span className={`truncate ${r.ok ? "text-muted-foreground" : ""}`}>{r.who}</span>
                </span>
                {!r.ok && r.err && <span className="data block truncate text-[11px]">{r.err}</span>}
              </span>
              <span role="cell" className="data text-right text-[12px]">
                {r.ms == null ? "—" : `${(r.ms / 1000).toFixed(1)} S`}
              </span>
              <span role="cell" className="data text-right text-[12px]">
                {r.out == null ? "—" : `${r.out} TOK`}
              </span>
              <span role="cell" className="data text-right text-[12px]">
                {ago(now - r.t).toUpperCase()} AGO
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

const PHASE: Record<string, { label: string; tint: string; fill: number }> = {
  idle: { label: "Idle", tint: "var(--state-backlog)", fill: 1 },
  prompt: { label: "Reading prompt", tint: "var(--state-unstarted)", fill: 2 },
  gen: { label: "Generating", tint: "var(--state-started)", fill: 3 },
};

function Slots({ f }: { f: ProbeFrame }) {
  const names = SLOT_NAMES[f.model?.tier ?? ""] ?? SLOT_NAMES.default;
  if (!f.llm.slots.length) return null;
  return (
    <section className="mt-8">
      <h2 className="signal-label px-3 pb-2 @3xl/main:px-6">
        <span className="text-foreground">Slots</span> / {pad2(f.llm.slots.length)}
      </h2>
      <div className="data grid h-9 grid-cols-[48px_56px_minmax(0,1fr)_auto] items-center gap-4 border-y border-rule px-3 text-[11px] tracking-[0.14em] text-muted-foreground uppercase @3xl/main:px-6">
        <span>Slot</span>
        <span>State</span>
        <span>Who</span>
        <span>Tokens</span>
      </div>
      {f.llm.slots.map((s) => {
        const ph = PHASE[s.phase ?? (s.busy ? "gen" : "idle")] ?? PHASE.idle;
        return (
          <div
            key={s.id}
            className="relative grid h-10 grid-cols-[48px_56px_minmax(0,1fr)_auto] items-center gap-4 border-b border-border px-3 hover:bg-tile @3xl/main:px-6"
          >
            <span className="data text-[12px] text-muted-foreground">{pad2(s.id)}</span>
            <span role="img" aria-label={ph.label} className="inline-flex gap-[2px]">
              {[0, 1, 2, 3, 4].map((c) => (
                <span
                  key={c}
                  className="h-[7px] w-[9px]"
                  style={{ background: c < ph.fill ? ph.tint : "color-mix(in srgb, currentColor 16%, transparent)" }}
                />
              ))}
            </span>
            <span className="min-w-0 truncate text-[14px]">
              {names[s.id] ?? `Slot ${s.id}`}
              <span className="ml-3 text-muted-foreground">{ph.label}</span>
            </span>
            <span className="data text-[12px] text-muted-foreground">{s.busy ? s.n_decoded ?? 0 : "—"}</span>
            <SignalFlash signature={`${s.phase}`} />
          </div>
        );
      })}
    </section>
  );
}

function Segmented<T extends string>({ value, onChange, options, label }: { value: T; onChange: (v: T) => void; options: T[]; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="flex border border-rule">
      {options.map((o) => (
        <button
          key={o}
          role="radio"
          aria-checked={value === o}
          onClick={() => onChange(o)}
          className={`data h-8 px-3 text-[12px] uppercase transition-colors duration-[120ms] ${
            value === o ? "inverted" : "text-muted-foreground hover:text-foreground"
          }`}
        >
          {o}
        </button>
      ))}
    </div>
  );
}

function LayerTable({ cells, rows, cols }: { cells: Uint8Array; rows: number; cols: number }) {
  return (
    <div className="mt-2 flex flex-col" role="table" aria-label="Experts in RAM per layer">
      <div role="row" className="data grid h-9 grid-cols-[64px_minmax(0,1fr)_96px] items-center gap-4 border-b border-rule text-[11px] tracking-[0.14em] text-muted-foreground uppercase">
        <span role="columnheader">Layer</span>
        <span role="columnheader">Resident</span>
        <span role="columnheader">Experts</span>
      </div>
      {Array.from({ length: rows }, (_, r) => {
        let sum = 0;
        let any = 0;
        for (let c = 0; c < cols; c++) {
          const v = cells[r * cols + c];
          sum += v;
          if (v) any++;
        }
        const pct = Math.round((sum / (15 * cols)) * 100);
        const filled = Math.round((pct / 100) * 40);
        return (
          <div role="row" key={r} className="grid h-8 grid-cols-[64px_minmax(0,1fr)_96px] items-center gap-4 border-b border-border hover:bg-tile">
            <span role="cell" className="data text-[12px] text-muted-foreground">
              L{pad2(r)}
            </span>
            <span role="cell" className="flex items-center gap-3">
              <span role="meter" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} className="flex h-3 min-w-16 flex-1 items-stretch justify-between">
                {Array.from({ length: 40 }, (_, i) => (
                  <span key={i} className={`w-px ${i < filled ? "bg-current" : "bg-rule"}`} />
                ))}
              </span>
              <span className="data w-12 text-[11px] opacity-70">{pct}%</span>
            </span>
            <span role="cell" className="data text-[12px] text-muted-foreground">
              {any}/{cols}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function Demotion({ f }: { f: ProbeFrame }) {
  const p = f.proc;
  const ded = p?.gpu_dedicated_mb ?? 0;
  const sh = p?.gpu_shared_mb ?? 0;
  const total = Math.max(1, ded + sh);
  const ticks = 40;
  const dedTicks = Math.round((ded / total) * ticks);
  return (
    <div className="mt-5">
      <div className="flex items-center gap-4">
        {p?.demoted ? (
          <span role="img" aria-label="Demoted" className="data grid size-3.5 place-items-center bg-urgent text-[9px] leading-none font-bold text-background">
            !
          </span>
        ) : null}
        <span className="text-[14px]">
          {p?.demoted
            ? "Demoted: Windows moved part of the model into shared system RAM, which makes it slow. The service reloads it."
            : "Healthy: the model is in the GPU's own memory."}
        </span>
      </div>
      <div className="mt-4 flex items-center gap-3">
        <span
          role="meter"
          aria-label="GPU memory: dedicated versus shared"
          aria-valuenow={Math.round((ded / total) * 100)}
          aria-valuemin={0}
          aria-valuemax={100}
          className="flex h-3 min-w-16 flex-1 items-stretch justify-between"
        >
          {Array.from({ length: ticks }, (_, i) => (
            <span key={i} className={`w-px ${i < dedTicks ? "bg-current" : p?.demoted ? "bg-destructive" : "bg-faint"}`} />
          ))}
        </span>
        <span className="data w-56 text-[11px] opacity-70">
          {mb(ded)} GPU · {mb(sh)} SHARED
        </span>
      </div>
    </div>
  );
}

function DenseTable({ f }: { f: ProbeFrame }) {
  const layers = f.layers ?? [];
  const max = Math.max(1, ...layers);
  return (
    <div className="mt-4 flex flex-col" role="table" aria-label="Layer weights">
      <div role="row" className="data grid h-9 grid-cols-[64px_minmax(0,1fr)_96px] items-center gap-4 border-b border-rule text-[11px] tracking-[0.14em] text-muted-foreground uppercase">
        <span role="columnheader">Layer</span>
        <span role="columnheader">Weight</span>
        <span role="columnheader">Size</span>
      </div>
      {layers.map((v, i) => {
        const filled = Math.round((v / max) * 40);
        return (
          <div role="row" key={i} className="grid h-8 grid-cols-[64px_minmax(0,1fr)_96px] items-center gap-4 border-b border-border hover:bg-tile">
            <span role="cell" className="data text-[12px] text-muted-foreground">L{pad2(i)}</span>
            <span role="cell" className="flex h-3 items-stretch justify-between">
              {Array.from({ length: 40 }, (_, k) => (
                <span key={k} className={`w-px ${k < filled ? "bg-current" : "bg-rule"}`} />
              ))}
            </span>
            <span role="cell" className="data text-[12px] text-muted-foreground">{mb(v)}</span>
          </div>
        );
      })}
    </div>
  );
}
