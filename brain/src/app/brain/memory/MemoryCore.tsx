"use client";

import { AnimatePresence, motion } from "motion/react";
import dynamic from "next/dynamic";
import Pusher from "pusher-js";
import { useEffect, useMemo, useRef, useState } from "react";
import { DURATION, EASE_OUT_EXPO, FadeIn } from "@/components/motion";
import type { Fly, HudInfo, RecallSink } from "@/components/brain3d/MemoryCanvas";
import type { MemNode } from "@/components/brain3d/MemorySphere";
import { kindOf, pad2, shortDate } from "@/lib/format";
import type { BrainGraph, BrainSummary, GraphNode, RecallEvent } from "@/lib/types";

// WebGL exists only in the browser: never rendered on the server.
const MemoryCanvas = dynamic(() => import("@/components/brain3d/MemoryCanvas"), {
  ssr: false,
  loading: () => (
    <div className="grid aspect-square max-h-[78svh] w-full place-items-center @2xl/main:aspect-[16/10]">
      <span className="signal-label">Drawing the memory core</span>
    </div>
  ),
});

type Kind = "max" | "conversations" | "skills";
const KINDS: { id: Kind; label: string; shape: "pad" | "ring" | "diamond" }[] = [
  { id: "max", label: "max's notes", shape: "pad" },
  { id: "conversations", label: "Conversations", shape: "ring" },
  { id: "skills", label: "Skills", shape: "diamond" },
];
const KIND_NUM: Record<Kind, 0 | 1 | 2> = { max: 0, conversations: 1, skills: 2 };
const WINDOWS = ["all", "30d", "7d"] as const;
type Win = (typeof WINDOWS)[number];
const CHANNEL = "private-pipo-memory";

const norm = (p?: string) => (p ?? "").replace(/\\/g, "/");
type Link = { other: string; relation: string };

/** "20261206-1720" -> "06 DEC 17:20" */
function stampLabel(s: BrainSummary | null) {
  if (!s) return "--";
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})$/.exec(s.built_at);
  const when = m ? `${shortDate(`${m[1]}-${m[2]}-${m[3]}T00:00:00`)} ${m[4]}:${m[5]}` : shortDate(s.uploaded_at);
  return `${when}${s.tier ? ` · ${s.tier}` : ""}`.toUpperCase();
}

export default function MemoryCore({
  graph,
  summary,
  pusherKey,
  cluster,
}: {
  graph: BrainGraph;
  summary: BrainSummary | null;
  pusherKey?: string;
  cluster?: string;
}) {
  const [kinds, setKinds] = useState<Set<Kind>>(new Set(["max", "conversations", "skills"]));
  const [win, setWin] = useState<Win>("all");
  const [region, setRegion] = useState<string>("");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [view, setView] = useState<"core" | "table">("core");
  const [fly, setFly] = useState<Fly>(null);
  const [live, setLive] = useState<HudInfo["live"]>(pusherKey && cluster ? "connecting" : "off");
  const [lastRecall, setLastRecall] = useState<HudInfo["lastRecall"]>(null);
  const [recallsToday, setRecallsToday] = useState<number | null>(null);
  const recallRef = useRef<RecallSink | null>(null);
  const flySeq = useRef(0);

  // ---- the graph, indexed once per upload
  const index = useMemo(() => {
    const ids = graph.nodes.map((n) => n.id);
    const at = new Map(ids.map((id, i) => [id, i]));
    const adj = new Map<string, Link[]>();
    const pairs: [number, number][] = [];
    for (const l of graph.links) {
      const a = at.get(l.source), b = at.get(l.target);
      if (a == null || b == null || a === b) continue;
      pairs.push([a, b]);
      const rel = l.relation ?? "related";
      (adj.get(l.source) ?? adj.set(l.source, []).get(l.source)!).push({ other: l.target, relation: rel });
      (adj.get(l.target) ?? adj.set(l.target, []).get(l.target)!).push({ other: l.source, relation: rel });
    }
    // regions, biggest first; notes without one share a last region
    const counts = new Map<string, number>();
    for (const n of graph.nodes) counts.set(n.community_name ?? "Unsorted", (counts.get(n.community_name ?? "Unsorted") ?? 0) + 1);
    const regions = [...counts.entries()].sort((a, b) => b[1] - a[1]);
    const regionAt = new Map(regions.map(([name], i) => [name, i]));
    const nodes: MemNode[] = graph.nodes.map((n) => ({
      id: n.id,
      kind: KIND_NUM[kindOf(n.source_file)],
      region: regionAt.get(n.community_name ?? "Unsorted") ?? 0,
      degree: adj.get(n.id)?.length ?? 0,
    }));
    const byFile = new Map<string, number[]>();
    graph.nodes.forEach((n, i) => {
      const f = norm(n.source_file);
      if (f) (byFile.get(f) ?? byFile.set(f, []).get(f)!).push(i);
    });
    return { at, adj, pairs, regions, regionAt, nodes, byFile, byId: new Map(graph.nodes.map((n) => [n.id, n])) };
  }, [graph]);

  const dates = useMemo(() => {
    const m = new Map<string, string>();
    for (const [f, d] of Object.entries(graph.file_dates)) m.set(norm(f), d);
    return m;
  }, [graph]);

  // ---- filters (hide) and focus (dim the rest)
  const anchor = useMemo(() => Math.max(0, ...Object.values(graph.file_dates).map((d) => Date.parse(d) || 0)), [graph]);
  const visible = useMemo(() => {
    const cutoff = win === "all" ? null : anchor - (win === "30d" ? 30 : 7) * 86400000;
    const out = new Set<string>();
    for (const n of graph.nodes) {
      if (!kinds.has(kindOf(n.source_file))) continue;
      if (cutoff) {
        const d = dates.get(norm(n.source_file));
        if (!d || Date.parse(d) < cutoff) continue;
      }
      out.add(n.id);
    }
    return out;
  }, [graph, kinds, win, dates, anchor]);

  const focus = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (selected) return new Set([selected, ...(index.adj.get(selected) ?? []).map((l) => l.other)]);
    if (region) return new Set(graph.nodes.filter((n) => (n.community_name ?? "Unsorted") === region).map((n) => n.id));
    if (q) return new Set(graph.nodes.filter((n) => n.label.toLowerCase().includes(q)).map((n) => n.id));
    return null;
  }, [selected, region, query, index, graph]);

  const vis = useMemo(() => {
    const v = new Uint8Array(graph.nodes.length);
    graph.nodes.forEach((n, i) => (v[i] = !visible.has(n.id) ? 0 : focus && !focus.has(n.id) ? 1 : 2));
    return v;
  }, [graph, visible, focus]);

  const flyTo = (f: { kind: "region"; r: number } | { kind: "note"; i: number } | null) =>
    setFly(f ? { ...f, seq: ++flySeq.current } : null);

  // searching flies to the first match
  useEffect(() => {
    const q = query.trim().toLowerCase();
    if (!q) return;
    const i = graph.nodes.findIndex((n) => visible.has(n.id) && n.label.toLowerCase().includes(q));
    if (i >= 0) setFly({ kind: "note", i, seq: ++flySeq.current });
  }, [query, graph, visible]);

  // ---- live recall: file and section of each note max looked up (never the question)
  useEffect(() => {
    if (!pusherKey || !cluster) return;
    const pusher = new Pusher(pusherKey, { cluster, channelAuthorization: { endpoint: "/api/pusher/auth", transport: "ajax" } });
    const ch = pusher.subscribe(CHANNEL);
    ch.bind("pusher:subscription_succeeded", () => setLive("live"));
    ch.bind("pusher:subscription_error", () => setLive("off"));
    ch.bind("recall", (data: unknown) => {
      const ev = (typeof data === "string" ? JSON.parse(data) : data) as RecallEvent;
      const ix = new Set<number>();
      for (const h of ev.hits ?? []) for (const i of index.byFile.get(norm(h.file)) ?? []) ix.add(i);
      recallRef.current?.([...ix]);
      setLastRecall({ at: Date.now(), hits: ev.hits?.length ?? 0, ms: ev.ms ?? 0 });
      if (typeof ev.today === "number") setRecallsToday(ev.today);
    });
    return () => {
      pusher.unsubscribe(CHANNEL);
      pusher.disconnect();
    };
  }, [pusherKey, cluster, index]);

  const pick = (id: string | null) => {
    setSelected(id);
    if (id && index.at.has(id)) flyTo({ kind: "note", i: index.at.get(id)! });
  };

  const sel = selected ? index.byId.get(selected) : null;
  const shown = graph.nodes.filter((n) => visible.has(n.id) && (!focus || focus.has(n.id)));
  const describe = (i: number) => {
    const n = graph.nodes[i];
    return `${n.label} · ${(n.community_name ?? "Unsorted").toUpperCase()} · ${pad2(index.nodes[i].degree)} LINKS`;
  };
  const hud: HudInfo = {
    notes: graph.nodes.length,
    links: index.pairs.length,
    regions: index.regions.length,
    built: stampLabel(summary),
    recallsToday,
    lastRecall,
    live,
  };

  return (
    <div className="mt-6 flex flex-col">
      {/* One filter row above everything it scopes */}
      <div className="flex flex-wrap items-center gap-3 border-y border-rule px-3 py-3 @3xl/main:px-6">
        {KINDS.map((k) => {
          const on = kinds.has(k.id);
          return (
            <button
              key={k.id}
              aria-pressed={on}
              onClick={() =>
                setKinds((s) => {
                  const n = new Set(s);
                  if (n.has(k.id)) n.delete(k.id);
                  else n.add(k.id);
                  return n;
                })
              }
              className={`flex h-8 items-center gap-2 border px-3 text-[13px] transition-colors duration-[120ms] ${
                on ? "border-foreground text-foreground" : "border-rule text-muted-foreground line-through"
              }`}
            >
              <Shape shape={k.shape} />
              {k.label}
            </button>
          );
        })}
        <Segmented value={win} onChange={setWin} options={[...WINDOWS]} label="Time window" />
        <label className="flex items-center gap-2">
          <span className="signal-label">Region</span>
          <select
            value={region}
            onChange={(e) => {
              setRegion(e.target.value);
              setSelected(null);
              const r = index.regionAt.get(e.target.value);
              flyTo(e.target.value && r != null ? { kind: "region", r } : null);
            }}
            className="h-8 max-w-56 border border-input bg-popover px-2 text-[13px] outline-none focus:border-ring"
          >
            <option value="">All regions</option>
            {index.regions.map(([name, n]) => (
              <option key={name} value={name}>
                {name} ({n})
              </option>
            ))}
          </select>
        </label>
        <input
          type="search"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setSelected(null);
            if (!e.target.value.trim()) flyTo(null);
          }}
          placeholder="Find a note"
          className="h-8 w-48 border border-input bg-popover px-3 text-[13px] outline-none placeholder:text-muted-foreground focus:border-ring"
        />
        <span className="data ml-auto text-[11px] tracking-[0.14em] text-muted-foreground uppercase">
          {pad2(shown.length)} / {pad2(graph.nodes.length)} shown
        </span>
        <Segmented value={view} onChange={setView} options={["core", "table"]} label="View" />
      </div>

      <div className="flex min-h-[60vh] flex-col @3xl/main:flex-row">
        <div className="relative min-w-0 flex-1">
          {view === "core" ? (
            <MemoryCanvas
              nodes={index.nodes}
              links={index.pairs}
              nRegions={index.regions.length}
              vis={vis}
              selected={selected ? (index.at.get(selected) ?? -1) : -1}
              fly={fly}
              hud={hud}
              recallRef={recallRef}
              onPick={(i) => pick(i >= 0 ? graph.nodes[i].id : null)}
              describe={describe}
            />
          ) : (
            <div className="relative min-h-[60vh]">
              <NodeTable nodes={shown} degree={(id) => index.adj.get(id)?.length ?? 0} onPick={pick} selected={selected} />
            </div>
          )}
          {view === "core" && (
            <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 px-3 @3xl/main:px-6">
              {KINDS.map((k) => (
                <Key key={k.id} label={k.label}>
                  <Shape shape={k.shape} />
                </Key>
              ))}
              <Key label="Recalled just now">
                <span className="size-[7px] rounded-full bg-[var(--holo-fire)]" />
              </Key>
              <Key label="One cluster = one region · bigger = more links">
                <span className="h-px w-3 bg-[var(--holo-line)] opacity-60" />
              </Key>
            </div>
          )}
        </div>
        <aside className="w-full border-t border-rule @3xl/main:w-80 @3xl/main:border-t-0 @3xl/main:border-l">
          <AnimatePresence mode="wait" initial={false}>
            <motion.div
              key={sel?.id ?? "none"}
              initial={{ opacity: 0.6, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0.6 }}
              transition={{ duration: DURATION.base, ease: EASE_OUT_EXPO }}
              className="p-5"
            >
              {sel ? (
                <Details node={sel} links={index.adj.get(sel.id) ?? []} byId={index.byId} date={dates.get(norm(sel.source_file))} onPick={pick} />
              ) : (
                <div>
                  <div className="signal-label">Nothing selected</div>
                  <p className="mt-3 text-[14px] leading-6 text-muted-foreground">
                    Tap a note to see where max learned it and what it connects to. Each cluster is one region of memory; bigger notes have more
                    links. When max looks something up, the notes it read flash red.
                  </p>
                  <div className="mt-6 flex flex-col gap-2">
                    {KINDS.map((k) => (
                      <span key={k.id} className="data inline-flex items-center gap-1.5 text-[11px] text-muted-foreground">
                        <Shape shape={k.shape} />
                        {k.label.toUpperCase()} / {pad2(graph.nodes.filter((n) => kindOf(n.source_file) === k.id).length)}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </motion.div>
          </AnimatePresence>
        </aside>
      </div>
    </div>
  );
}

/** A note's source as a shape, matching the 3D core: solid pad, ring, diamond. */
function Shape({ shape }: { shape: "pad" | "ring" | "diamond" }) {
  return (
    <svg aria-hidden viewBox="0 0 10 10" className="size-[10px] shrink-0">
      {shape === "pad" && <circle cx="5" cy="5" r="3.4" fill="var(--holo-1)" />}
      {shape === "ring" && <circle cx="5" cy="5" r="3" fill="none" stroke="var(--holo-2)" strokeWidth="1.5" />}
      {shape === "diamond" && <path d="M5 1.3 8.7 5 5 8.7 1.3 5Z" fill="none" stroke="var(--holo-line)" strokeWidth="1.4" />}
    </svg>
  );
}

function Key({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <span className="data inline-flex items-center gap-1.5 text-[11px] tracking-[0.06em] text-muted-foreground uppercase">
      {children}
      {label}
    </span>
  );
}

function Details({ node, links, byId, date, onPick }: { node: GraphNode; links: Link[]; byId: Map<string, GraphNode>; date?: string; onPick: (id: string) => void }) {
  return (
    <FadeIn>
      <div className="signal-label">{kindOf(node.source_file) === "max" ? "max's notes" : kindOf(node.source_file)}</div>
      <h2 className="mt-3 text-[20px] leading-7 font-semibold tracking-[-0.02em] break-words">{node.label}</h2>
      <dl className="mt-5 grid grid-cols-[72px_minmax(0,1fr)] gap-x-3 gap-y-2">
        <dt className="signal-label leading-5">Region</dt>
        <dd className="text-[13px] leading-5">{node.community_name ?? "—"}</dd>
        <dt className="signal-label leading-5">File</dt>
        <dd className="data text-[12px] leading-5 break-all text-muted-foreground">{norm(node.source_file) || "—"}</dd>
        <dt className="signal-label leading-5">Date</dt>
        <dd className="data text-[12px] leading-5">{date ? shortDate(date) : "—"}</dd>
      </dl>
      <h3 className="signal-label mt-6 border-b border-rule pb-2">
        <span className="text-foreground">Links</span> / {pad2(links.length)}
      </h3>
      <div className="flex flex-col">
        {links.map((l, i) => (
          <button
            key={i}
            onClick={() => onPick(l.other)}
            className="group grid min-h-9 grid-cols-[minmax(0,88px)_minmax(0,1fr)] items-center gap-3 border-b border-border py-1.5 text-left hover:bg-tile focus-visible:bg-foreground focus-visible:text-background focus-visible:outline-none"
          >
            <span className="data truncate text-[11px] text-muted-foreground uppercase group-focus-visible:text-background">{l.relation}</span>
            <span className="truncate text-[13px]">{byId.get(l.other)?.label ?? l.other}</span>
          </button>
        ))}
      </div>
    </FadeIn>
  );
}

function NodeTable({ nodes, degree, onPick, selected }: { nodes: GraphNode[]; degree: (id: string) => number; onPick: (id: string) => void; selected: string | null }) {
  const rows = [...nodes].sort((a, b) => degree(b.id) - degree(a.id));
  return (
    <div className="absolute inset-0 overflow-auto" role="table" aria-label="Every note in max's memory">
      <div role="row" className="data sticky top-0 grid h-9 grid-cols-[14px_minmax(0,1fr)_minmax(0,200px)_56px] items-center gap-4 border-b border-rule bg-background px-3 text-[11px] tracking-[0.14em] text-muted-foreground uppercase @3xl/main:px-6">
        <span />
        <span role="columnheader">Note</span>
        <span role="columnheader">Region</span>
        <span role="columnheader">Links</span>
      </div>
      {rows.map((n) => {
        const k = KINDS.find((x) => x.id === kindOf(n.source_file))!;
        return (
          <button
            role="row"
            key={n.id}
            onClick={() => onPick(n.id)}
            className={`group grid h-10 w-full grid-cols-[14px_minmax(0,1fr)_minmax(0,200px)_56px] items-center gap-4 border-b border-border px-3 text-left @3xl/main:px-6 focus-visible:bg-foreground focus-visible:text-background focus-visible:outline-none ${
              n.id === selected ? "inverted" : "hover:bg-tile"
            }`}
          >
            <span role="img" aria-label={k.label}>
              <Shape shape={k.shape} />
            </span>
            <span role="cell" className="truncate text-[14px]">{n.label}</span>
            <span role="cell" className="truncate text-[13px] text-muted-foreground group-focus-visible:text-background">
              {n.community_name ?? "—"}
            </span>
            <span role="cell" className="data text-[12px] text-muted-foreground group-focus-visible:text-background">
              {pad2(degree(n.id))}
            </span>
          </button>
        );
      })}
    </div>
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
          className={`data h-8 px-3 text-[12px] uppercase transition-colors duration-[120ms] ${value === o ? "inverted" : "text-muted-foreground hover:text-foreground"}`}
        >
          {o}
        </button>
      ))}
    </div>
  );
}
