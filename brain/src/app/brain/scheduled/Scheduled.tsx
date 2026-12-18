"use client";

import { DragDropProvider } from "@dnd-kit/react";
import { isSortable, useSortable } from "@dnd-kit/react/sortable";
import { ArrowDown, ArrowUp, GripVertical } from "lucide-react";
import Pusher from "pusher-js";
import { useCallback, useEffect, useId, useState } from "react";
import { FadeIn } from "@/components/motion";
import { Frame, PageHeader } from "@/components/PageHeader";
import {
  AUTO_MODEL,
  CRON5,
  HHMM,
  SCHED_CHANNEL,
  TZ,
  type SchedJob,
  type SchedModel,
  type SchedOp,
  type SchedOpBody,
  type SchedResult,
  type SchedSnapshot,
} from "@/lib/sched";

const ONLINE_MS = 30_000;
const DEFAULT_TZ = "Asia/Kolkata";
const RUN_TTL_MS = 300_000;

const BTN = "data h-8 border border-rule px-3 text-[12px] uppercase transition-colors duration-[120ms] hover:bg-tile disabled:cursor-not-allowed disabled:opacity-40";
const ICON_BTN = "inline-flex size-8 items-center justify-center border border-rule hover:bg-tile disabled:cursor-not-allowed disabled:opacity-30";
const FIELD = "data h-8 w-full border border-rule bg-transparent px-2 text-[12px] focus:outline-none focus-visible:ring-1 focus-visible:ring-foreground";
const BADGE = "data border border-rule px-1.5 py-0.5 text-[10px] tracking-[0.1em] uppercase text-muted-foreground";

function ago(ms: number) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 90) return `${s}s`;
  if (s < 5400) return `${Math.round(s / 60)}m`;
  if (s < 172800) return `${Math.round(s / 3600)}h`;
  return `${Math.round(s / 86400)}d`;
}

function inFuture(at: number | null, now: number) {
  if (!at) return "NEXT —";
  return at <= now ? "NEXT DUE" : `NEXT IN ${ago(at - now).toUpperCase()}`;
}

function dur(ms: number) {
  const s = Math.round(ms / 1000);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

function scheduleText(j: SchedJob) {
  const s = j.schedule;
  if (s.kind === "cron") return `${s.expr}${s.tz ? ` · ${s.tz}` : ""}`;
  if (s.kind === "every") return `every ${ago(s.everyMs)}`;
  if (s.kind === "daily") return s.times.join(" · ") || "—";
  return s.text;
}

// Everything the page can say about one task: its pending edits shown as if they were already applied.
function pendingFor(ops: SchedOp[], key: string) {
  const mine = ops.filter((o) => "key" in o && o.key === key);
  const last = <K extends SchedOp["kind"]>(kind: K) => mine.filter((o) => o.kind === kind).at(-1) as Extract<SchedOp, { kind: K }> | undefined;
  const toggle = mine.filter((o) => o.kind === "enable" || o.kind === "disable").at(-1);
  return {
    count: mine.length,
    enabled: toggle ? toggle.kind === "enable" : undefined,
    model: last("setModel")?.model,
    cron: last("setCron"),
    times: last("setTimes")?.times,
    run: !!last("run"),
    del: !!last("delete"),
  };
}

export default function Scheduled({ pusherKey, cluster }: { pusherKey?: string; cluster?: string }) {
  const [snapshot, setSnapshot] = useState<SchedSnapshot | null>(null);
  const [ops, setOps] = useState<SchedOp[]>([]);
  const [results, setResults] = useState<SchedResult[]>([]);
  const [opKey, setOpKey] = useState<Record<string, string>>({}); // op id -> task key, to show each task's last result
  const [opName, setOpName] = useState<Record<string, string>>({}); // create op id -> new task's name
  const [now, setNow] = useState(() => Date.now());
  const [conn, setConn] = useState<"connecting" | "subscribed" | "denied" | "error">("connecting");
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await fetch("/api/schedules", { cache: "no-store" });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error ?? `HTTP ${r.status}`);
      setSnapshot(j.snapshot ?? null);
      setOps(j.ops ?? []);
      setResults(j.results ?? []);
      setOpKey((m) => ({ ...m, ...Object.fromEntries((j.ops as SchedOp[]).flatMap((o) => ("key" in o ? [[o.id, o.key]] : []))) }));
      setOpName((m) => ({ ...m, ...Object.fromEntries((j.ops as SchedOp[]).flatMap((o) => (o.kind === "create" ? [[o.id, o.name]] : []))) }));
      setLoaded(true);
    } catch (e) {
      setError(`Couldn't load the schedules: ${(e as Error).message}`);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch; state is set after the await
    void load();
    const poll = setInterval(() => void load(), 30_000);
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      clearInterval(poll);
      clearInterval(tick);
    };
  }, [load]);

  useEffect(() => {
    if (!pusherKey || !cluster) return;
    const pusher = new Pusher(pusherKey, { cluster, channelAuthorization: { endpoint: "/api/pusher/auth", transport: "ajax" } });
    const ch = pusher.subscribe(SCHED_CHANNEL);
    ch.bind("pusher:subscription_succeeded", () => setConn("subscribed"));
    ch.bind("pusher:subscription_error", (e: { status?: number }) => setConn(e?.status === 403 ? "denied" : "error"));
    ch.bind("snapshot", (data: unknown) => {
      const s = (typeof data === "string" ? JSON.parse(data) : data) as SchedSnapshot & { big?: boolean };
      if (s.big) void load(); // too big for Pusher: the laptop only says "changed"
      else setSnapshot(s);
    });
    ch.bind("result", (data: unknown) => {
      const r = (typeof data === "string" ? JSON.parse(data) : data) as SchedResult;
      setResults((m) => [r, ...m.filter((x) => x.id !== r.id)].slice(0, 50));
      setOps((m) => m.filter((o) => o.id !== r.id));
    });
    return () => {
      pusher.unsubscribe(SCHED_CHANNEL);
      pusher.disconnect();
    };
  }, [pusherKey, cluster, load]);

  const online = !!snapshot && now - snapshot.t < ONLINE_MS;

  const send = async (body: SchedOpBody) => {
    setError(null);
    try {
      const r = await fetch("/api/schedules", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error ?? `HTTP ${r.status}`);
      const op = j.op as SchedOp;
      // the server drops older ops this one replaces; mirror that so badges don't pile up
      setOps((m) => [...m.filter((o) => !(o.kind === op.kind && (op.kind === "reorder" || ("key" in o && "key" in op && o.key === op.key && (op.kind === "setModel" || op.kind === "setCron" || op.kind === "setTimes"))))), op]);
      if ("key" in op) setOpKey((m) => ({ ...m, [op.id]: op.key }));
      if (op.kind === "create") setOpName((m) => ({ ...m, [op.id]: op.name }));
      return true;
    } catch (e) {
      setError(`Couldn't send that: ${(e as Error).message}`);
      return false;
    }
  };

  const header = !pusherKey || !cluster
    ? "PUSHER NOT CONFIGURED"
    : conn === "denied"
      ? "NOT ALLOWED"
      : !snapshot
        ? loaded
          ? "WAITING FOR THE LAPTOP"
          : "LOADING"
        : online
          ? `LAPTOP ONLINE · LOCAL MODEL ${(snapshot.local.loaded ?? "NONE").toUpperCase()} · SLOT ${snapshot.local.slotBusy ? "BUSY" : "FREE"}`
          : `LAPTOP OFFLINE · LAST SEEN ${ago(now - snapshot.t).toUpperCase()} AGO · EDITS WAIT FOR IT`;

  // OpenClaw rows in snapshot order; a pending reorder shows its order
  const allOc = (snapshot?.jobs ?? []).filter((j) => j.source === "openclaw");
  const reorder = ops.filter((o) => o.kind === "reorder").at(-1);
  const orderKeys = reorder && reorder.kind === "reorder" ? reorder.order : null;
  const ocJobs = orderKeys
    ? [...allOc].sort((a, b) => {
        const ia = orderKeys.indexOf(a.key);
        const ib = orderKeys.indexOf(b.key);
        return (ia < 0 ? 1e9 : ia) - (ib < 0 ? 1e9 : ib);
      })
    : allOc;
  const winJobs = (snapshot?.jobs ?? []).filter((j) => j.source === "windows");
  const models = snapshot?.models ?? [];

  const move = (from: number, to: number) => {
    if (from === to || to < 0 || to >= ocJobs.length) return;
    const keys = ocJobs.map((j) => j.key);
    keys.splice(to, 0, keys.splice(from, 1)[0]);
    void send({ kind: "reorder", order: keys });
  };

  const resultFor = (key: string) => results.find((r) => opKey[r.id] === key);
  // New tasks, from Create until their row arrives: queued/applying, then created-but-not-in-the-snapshot-yet.
  // Ok create results show as placeholder rows and a "Just created" badge, not as loose result lines.
  const ocNames = new Set(allOc.map((j) => j.name));
  const madeOk = results.filter((r) => r.kind === "create" && r.ok && opName[r.id]);
  const placeholders = [
    ...ops.flatMap((o) => (o.kind === "create" ? [{ id: o.id, name: o.name, created: false }] : [])),
    ...madeOk.filter((r) => !ocNames.has(opName[r.id]) && now - r.at < 60_000).map((r) => ({ id: r.id, name: opName[r.id], created: true })),
  ];
  const fresh = new Set(madeOk.filter((r) => now - r.at < 120_000).map((r) => opName[r.id]));
  const loose = results.filter((r) => !opKey[r.id] && !(r.kind === "create" && r.ok)).slice(0, 3);

  return (
    <FadeIn>
      <PageHeader
        title="Scheduled"
        keyBlock={online ? "Online" : "Off"}
        meta={
          <>
            {header}
            <br />
            JOBS, PRIORITY AND MODELS FOR THE LAPTOP&apos;S SCHEDULED TASKS
          </>
        }
      />
      <div className="mt-6 px-3 @3xl/main:px-6">
        {error && <p className="mb-4 text-[13px] text-destructive">{error}</p>}

        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-[15px] font-semibold tracking-[-0.01em]">OpenClaw jobs</h2>
          <button type="button" onClick={() => setCreating((c) => !c)} aria-expanded={creating} className={BTN}>
            {creating ? "Close" : "+ New task"}
          </button>
        </div>

        {creating && (
          <div className="mb-6">
            <NewTask
              models={models}
              deliveries={snapshot?.deliveries ?? []}
              onCreate={async (body) => {
                if (await send(body)) setCreating(false);
              }}
            />
          </div>
        )}

        {loose.map((r) => (
          <ResultLine key={r.id} r={r} now={now} />
        ))}

        {!snapshot ? (
          <p className="border-t border-rule py-6 text-[13px] text-muted-foreground">
            {loaded ? "The laptop hasn't reported any jobs yet." : "Loading…"}
          </p>
        ) : (
          <DragDropProvider
            onDragEnd={(event) => {
              if (event.canceled) return;
              const src = event.operation.source;
              if (!isSortable(src)) return;
              move(src.initialIndex, src.index);
            }}
          >
            <div role="table" aria-label="OpenClaw jobs" className="border-t border-rule">
              {ocJobs.map((job, i) => (
                <OcRow
                  key={job.key}
                  job={job}
                  index={i}
                  last={ocJobs.length - 1}
                  now={now}
                  online={online}
                  models={models}
                  pend={pendingFor(ops, job.key)}
                  reorderPending={!!orderKeys}
                  result={resultFor(job.key)}
                  fresh={fresh.has(job.name)}
                  send={send}
                  move={move}
                />
              ))}
              {placeholders.map((p) => (
                <div key={p.id} role="row" className="border-b border-rule bg-tile py-4">
                  <div role="cell" className="flex flex-wrap items-center gap-3 px-2">
                    <span aria-hidden className="size-[7px] animate-pulse rounded-full bg-[var(--holo-2)]" />
                    <span className="text-[15px] font-semibold tracking-[-0.01em]">{p.name}</span>
                    <span role="status" className="data text-[10px] tracking-[0.1em] text-[var(--holo-2)] uppercase">
                      {p.created
                        ? "Created · loading its row…"
                        : online
                          ? "Creating on the laptop…"
                          : "Queued · created when the laptop is back"}
                    </span>
                  </div>
                </div>
              ))}
              {!ocJobs.length && !placeholders.length && <p className="border-b border-rule py-4 text-[13px] text-muted-foreground">No OpenClaw jobs.</p>}
            </div>
          </DragDropProvider>
        )}

        <h2 className="mt-10 mb-1 text-[15px] font-semibold tracking-[-0.01em]">Windows tasks</h2>
        <p className="mb-3 max-w-2xl text-[13px] leading-5 text-muted-foreground">
          Run by Windows Task Scheduler on the laptop. They use the laptop&apos;s model directly, so priority and the model picker don&apos;t apply.
        </p>
        <div role="table" aria-label="Windows tasks" className="border-t border-rule">
          {winJobs.map((job) => (
            <WinRow key={job.key} job={job} now={now} online={online} pend={pendingFor(ops, job.key)} result={resultFor(job.key)} send={send} />
          ))}
          {snapshot && !winJobs.length && <p className="border-b border-rule py-4 text-[13px] text-muted-foreground">No Windows tasks reported.</p>}
        </div>

        <div className="mt-6 max-w-2xl space-y-2 text-[13px] leading-6 text-muted-foreground">
          <p>
            Jobs on Auto use the laptop&apos;s Qwen when it&apos;s free and a cloud model when it&apos;s busy, so they run at the same time instead of
            waiting.
          </p>
          <p>
            When jobs fire in the same minute, the higher one starts first and gets the laptop; the others start 10 seconds apart and go to the cloud.
          </p>
          <p>Edits made while the laptop is off are kept and applied when it&apos;s back.</p>
        </div>
      </div>
    </FadeIn>
  );
}

type Send = (body: SchedOpBody) => Promise<boolean>;
type Pend = ReturnType<typeof pendingFor>;

function PendBadge({ pend, online, extra }: { pend: Pend; online: boolean; extra?: boolean }) {
  if (!pend.count && !extra) return null;
  return (
    <span className="data text-[10px] tracking-[0.1em] text-[var(--holo-2)] uppercase">
      {online ? "APPLYING…" : "QUEUED · APPLIES WHEN THE LAPTOP IS BACK"}
    </span>
  );
}

function ResultLine({ r, now }: { r: SchedResult; now: number }) {
  return (
    <div className={`data mt-2 text-[11px] leading-5 ${r.ok ? "text-muted-foreground" : "text-destructive"}`}>
      <span className="uppercase">
        {r.kind} {r.ok ? "done" : "failed"} · {ago(now - r.at)} ago
      </span>
      {r.tail.map((l, i) => (
        <div key={i} className="truncate">
          {l}
        </div>
      ))}
    </div>
  );
}

function RunInfo({ job, now, running }: { job: SchedJob; now: number; running: boolean }) {
  const isRunning = job.status === "running";
  const failed = job.status === "error";
  return (
    <div role="cell" className="data flex min-w-44 flex-col gap-1 text-[11px] tracking-[0.1em] text-muted-foreground uppercase">
      <span className="inline-flex items-center gap-2 text-foreground">
        <span
          aria-hidden
          className={`size-[7px] rounded-full ${
            isRunning ? "animate-pulse bg-[var(--holo-1)]" : failed ? "bg-destructive" : !job.enabled ? "bg-[var(--holo-dim)]" : "bg-[var(--holo-1)]"
          }`}
        />
        {isRunning ? "RUNNING" : inFuture(job.enabled ? job.nextRunAt : null, now)}
      </span>
      {job.lastRunAt ? (
        failed ? (
          <span className="text-destructive normal-case">
            LAST FAILED · {ago(now - job.lastRunAt).toUpperCase()} AGO{job.lastResult ? ` · ${job.lastResult}` : ""}
          </span>
        ) : (
          <span>
            LAST {(job.lastResult ?? job.status).split(":")[0].toUpperCase()}
            {job.lastDurationMs ? ` ${dur(job.lastDurationMs).toUpperCase()}` : ""} · {ago(now - job.lastRunAt).toUpperCase()} AGO
          </span>
        )
      ) : (
        <span>NEVER RUN</span>
      )}
      {running && <span className="text-[var(--holo-2)]">RUN REQUESTED</span>}
    </div>
  );
}

function Toggle({ on, label, onClick }: { on: boolean; label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      aria-label={`${label}: ${on ? "on" : "off"}`}
      onClick={onClick}
      className={`data h-8 w-14 text-[12px] uppercase transition-colors duration-[120ms] ${on ? "inverted" : "border border-rule text-muted-foreground hover:bg-tile"}`}
    >
      {on ? "On" : "Off"}
    </button>
  );
}

function RunNow({ online, onRun, label }: { online: boolean; onRun: () => void; label: string }) {
  const [ask, setAsk] = useState(false);
  return (
    <>
      <button type="button" aria-label={label} onClick={() => (online ? onRun() : setAsk(true))} className={BTN}>
        Run now
      </button>
      {ask && (
        <div role="alertdialog" aria-label="Run now while offline" className="mt-3 flex w-full flex-wrap items-center gap-3 border border-rule bg-tile px-3 py-2">
          <span className="flex-1 text-[13px]">
            The laptop is offline. A Run now older than {RUN_TTL_MS / 60_000} minutes is dropped, so this will probably not run.
          </span>
          <button
            type="button"
            autoFocus
            onClick={() => {
              setAsk(false);
              onRun();
            }}
            className="data inverted h-8 px-3 text-[12px] uppercase"
          >
            Send anyway
          </button>
          <button type="button" onClick={() => setAsk(false)} className="data h-8 border border-rule px-3 text-[12px] uppercase">
            Cancel
          </button>
        </div>
      )}
    </>
  );
}

function ModelSelect({ value, models, onChange, disabled, allowDefault, label }: {
  value: string;
  models: SchedModel[];
  onChange: (v: string) => void;
  disabled?: boolean;
  allowDefault: boolean;
  label: string;
}) {
  const id = useId();
  const auto = models.filter((m) => m.ref === AUTO_MODEL);
  const cloud = models.filter((m) => m.ref !== AUTO_MODEL && !m.local);
  const local = models.filter((m) => m.local);
  const known = !value || models.some((m) => m.ref === value);
  const opt = (m: SchedModel) => (
    <option key={m.ref} value={m.ref}>
      {m.label}
    </option>
  );
  return (
    <div className="w-60 max-w-full">
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <select id={id} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)} className={FIELD}>
        {allowDefault && <option value="">Agent default</option>}
        {!known && <option value={value}>{value}</option>}
        {!!auto.length && <optgroup label="Auto">{auto.map(opt)}</optgroup>}
        {!!cloud.length && <optgroup label="Cloud (gateway)">{cloud.map(opt)}</optgroup>}
        {!!local.length && <optgroup label="Local (waits for the laptop's model)">{local.map(opt)}</optgroup>}
      </select>
      {value.startsWith("llamacpp/") && (
        <p className="mt-1 text-[11px] leading-4 text-muted-foreground">
          Runs only on the laptop&apos;s model and waits its turn; pick Auto to run in parallel.
        </p>
      )}
    </div>
  );
}

function OcRow({ job, index, last, now, online, models, pend, reorderPending, result, fresh, send, move }: {
  job: SchedJob;
  index: number;
  last: number;
  now: number;
  online: boolean;
  models: SchedModel[];
  pend: Pend;
  reorderPending: boolean;
  result?: SchedResult;
  fresh: boolean;
  send: Send;
  move: (from: number, to: number) => void;
}) {
  const { ref, handleRef, isDragging } = useSortable({ id: job.key, index });
  const [editing, setEditing] = useState(false);
  const [expr, setExpr] = useState("");
  const [tz, setTz] = useState(DEFAULT_TZ);
  const [formError, setFormError] = useState<string | null>(null);
  const [confirmDel, setConfirmDel] = useState(false);

  const enabled = pend.enabled ?? job.enabled;
  const model = pend.model ?? job.model ?? "";
  const sched = pend.cron ? `${pend.cron.expr}${pend.cron.tz ? ` · ${pend.cron.tz}` : ""}` : scheduleText(job);
  const isCron = job.schedule.kind === "cron";

  const openEdit = () => {
    setExpr(pend.cron?.expr ?? (job.schedule.kind === "cron" ? job.schedule.expr : ""));
    setTz(pend.cron?.tz ?? (job.schedule.kind === "cron" ? job.schedule.tz : null) ?? DEFAULT_TZ);
    setFormError(null);
    setEditing(true);
  };
  const saveEdit = async () => {
    const e = expr.trim().replace(/\s+/g, " ");
    const z = tz.trim();
    if (!CRON5.test(e)) return setFormError("Use 5 cron fields: minute hour day month weekday, e.g. 0 7 * * *");
    if (z && !TZ.test(z)) return setFormError("Timezone looks like Asia/Kolkata");
    if (await send({ kind: "setCron", key: job.key, expr: e, tz: z })) setEditing(false);
  };

  return (
    <div
      role="row"
      ref={ref}
      className={`border-b border-rule bg-background py-4 ${isDragging ? "opacity-60 shadow-lg" : ""} ${pend.del ? "opacity-50" : ""}`}
    >
      <div className="flex flex-wrap items-start gap-x-4 gap-y-3">
        <div role="cell" className="flex items-center gap-1">
          <button type="button" ref={handleRef} aria-label="Drag to change priority" className={`${ICON_BTN} cursor-grab touch-none active:cursor-grabbing`}>
            <GripVertical aria-hidden className="size-4" />
          </button>
          <div className="flex flex-col">
            <button type="button" aria-label="Move up" disabled={index === 0} onClick={() => move(index, index - 1)} className="inline-flex size-4 items-center justify-center hover:bg-tile disabled:opacity-30">
              <ArrowUp aria-hidden className="size-3" />
            </button>
            <button type="button" aria-label="Move down" disabled={index === last} onClick={() => move(index, index + 1)} className="inline-flex size-4 items-center justify-center hover:bg-tile disabled:opacity-30">
              <ArrowDown aria-hidden className="size-3" />
            </button>
          </div>
          <span className="data w-6 text-center text-[12px] text-muted-foreground">{index + 1}</span>
        </div>

        <div role="cell" className="min-w-0 flex-1 basis-56">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[15px] font-semibold tracking-[-0.01em]">{job.name}</span>
            {fresh && <span className={`${BADGE} border-[var(--holo-2)] text-[var(--holo-2)]`}>Just created</span>}
            {index === 0 && <span className={BADGE}>First claim on local</span>}
            {job.managed && <span className={BADGE}>Managed</span>}
            {job.schedule.kind === "every" && (
              <span className={BADGE} title="Interval jobs aren't re-timed by order">
                Every {ago(job.schedule.everyMs).toUpperCase()}
              </span>
            )}
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-[13px] text-muted-foreground">
            <span className="data text-[12px]">{sched}</span>
            {isCron && !job.managed && !editing && (
              <button type="button" onClick={openEdit} className="data h-6 border border-rule px-2 text-[11px] uppercase hover:bg-tile">
                Edit
              </button>
            )}
          </div>
          <div className="mt-1 flex flex-wrap gap-3">
            <PendBadge pend={pend} online={online} extra={reorderPending} />
          </div>
        </div>

        <RunInfo job={job} now={now} running={pend.run} />

        <div role="cell">
          <ModelSelect
            value={model}
            models={models}
            disabled={job.managed || pend.del}
            allowDefault
            label={`Model for ${job.name}`}
            onChange={(m) => void send({ kind: "setModel", key: job.key, model: m })}
          />
        </div>

        <div role="cell" className="flex flex-wrap items-start gap-2">
          <Toggle on={enabled} label={`${job.name} enabled`} onClick={() => void send({ kind: enabled ? "disable" : "enable", key: job.key })} />
          <RunNow online={online} label={`Run ${job.name} now`} onRun={() => void send({ kind: "run", key: job.key })} />
          {!job.managed && (
            <button
              type="button"
              aria-label={`Delete ${job.name}`}
              onClick={() => setConfirmDel(true)}
              className="data h-8 border border-destructive/60 px-3 text-[12px] text-destructive uppercase hover:bg-destructive/10"
            >
              Delete
            </button>
          )}
        </div>
      </div>

      {editing && (
        <div className="mt-3 flex flex-wrap items-end gap-3 border border-rule bg-tile px-3 py-2">
          <label className="block text-[11px] text-muted-foreground">
            Schedule (minute hour day month weekday)
            <input value={expr} onChange={(e) => setExpr(e.target.value)} placeholder="0 7 * * *" autoFocus className={`${FIELD} mt-1 w-48`} />
          </label>
          <label className="block text-[11px] text-muted-foreground">
            Timezone
            <input value={tz} onChange={(e) => setTz(e.target.value)} placeholder={DEFAULT_TZ} className={`${FIELD} mt-1 w-44`} />
          </label>
          <button type="button" onClick={() => void saveEdit()} className="data inverted h-8 px-3 text-[12px] uppercase">
            Save
          </button>
          <button type="button" onClick={() => setEditing(false)} className="data h-8 border border-rule px-3 text-[12px] uppercase">
            Cancel
          </button>
          {formError && <p className="w-full text-[12px] text-destructive">{formError}</p>}
        </div>
      )}

      {confirmDel && (
        <div role="alertdialog" aria-label="Confirm delete" className="mt-3 flex flex-wrap items-center gap-3 border border-rule bg-tile px-3 py-2">
          <span className="flex-1 text-[13px]">Deletes this job from OpenClaw. Its run history is kept.</span>
          <button
            type="button"
            autoFocus
            onClick={() => {
              setConfirmDel(false);
              void send({ kind: "delete", key: job.key });
            }}
            className="data h-8 bg-destructive px-3 text-[12px] text-background uppercase"
          >
            Yes, delete
          </button>
          <button type="button" onClick={() => setConfirmDel(false)} className="data h-8 border border-rule px-3 text-[12px] uppercase">
            Cancel
          </button>
        </div>
      )}

      {result && <ResultLine r={result} now={now} />}
    </div>
  );
}

function WinRow({ job, now, online, pend, result, send }: {
  job: SchedJob;
  now: number;
  online: boolean;
  pend: Pend;
  result?: SchedResult;
  send: Send;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const enabled = pend.enabled ?? job.enabled;
  const times = pend.times ?? (job.schedule.kind === "daily" ? job.schedule.times : []);

  const save = async () => {
    const list = text.split(",").map((t) => t.trim()).filter(Boolean);
    if (list.length < 1 || list.length > 8 || !list.every((t) => HHMM.test(t))) return setFormError("Use 1 to 8 times as HH:MM, comma separated, e.g. 07:00, 11:00");
    if (await send({ kind: "setTimes", key: job.key, times: list })) setEditing(false);
  };

  return (
    <div role="row" className="border-b border-rule py-4">
      <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
        <div role="cell" className="min-w-0 flex-1 basis-56">
          <div className="text-[15px] font-semibold tracking-[-0.01em]">{job.name}</div>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-[13px] text-muted-foreground">
            <span className="data text-[12px]">{times.join(" · ") || "—"}</span>
            {!editing && (
              <button
                type="button"
                onClick={() => {
                  setText(times.join(", "));
                  setFormError(null);
                  setEditing(true);
                }}
                className="data h-6 border border-rule px-2 text-[11px] uppercase hover:bg-tile"
              >
                Edit
              </button>
            )}
          </div>
          <div className="mt-1">
            <PendBadge pend={pend} online={online} />
          </div>
        </div>
        <RunInfo job={job} now={now} running={pend.run} />
        <div role="cell" className="flex flex-wrap items-start gap-2">
          <Toggle on={enabled} label={`${job.name} enabled`} onClick={() => void send({ kind: enabled ? "disable" : "enable", key: job.key })} />
          <RunNow online={online} label={`Run ${job.name} now`} onRun={() => void send({ kind: "run", key: job.key })} />
        </div>
      </div>

      {editing && (
        <div className="mt-3 flex flex-wrap items-end gap-3 border border-rule bg-tile px-3 py-2">
          <label className="block text-[11px] text-muted-foreground">
            Times (HH:MM, comma separated)
            <input value={text} onChange={(e) => setText(e.target.value)} placeholder="07:00, 11:00" autoFocus className={`${FIELD} mt-1 w-64`} />
          </label>
          <button type="button" onClick={() => void save()} className="data inverted h-8 px-3 text-[12px] uppercase">
            Save
          </button>
          <button type="button" onClick={() => setEditing(false)} className="data h-8 border border-rule px-3 text-[12px] uppercase">
            Cancel
          </button>
          {formError && <p className="w-full text-[12px] text-destructive">{formError}</p>}
        </div>
      )}

      {result && <ResultLine r={result} now={now} />}
    </div>
  );
}

function NewTask({ models, deliveries, onCreate }: { models: SchedModel[]; deliveries: string[]; onCreate: (b: SchedOpBody) => Promise<void> }) {
  const [name, setName] = useState("");
  const [message, setMessage] = useState("");
  const [expr, setExpr] = useState("");
  const [tz, setTz] = useState(DEFAULT_TZ);
  const [model, setModel] = useState(AUTO_MODEL);
  const [deliverTo, setDeliverTo] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const ids = { name: useId(), msg: useId(), expr: useId(), tz: useId(), to: useId() };

  const submit = async () => {
    const e = expr.trim().replace(/\s+/g, " ");
    if (!name.trim() || name.trim().length > 80) return setErr("Give it a name (80 characters at most).");
    if (!message.trim()) return setErr("Write the prompt the job should run.");
    if (!CRON5.test(e)) return setErr("Use 5 cron fields: minute hour day month weekday, e.g. 0 7 * * *");
    if (tz.trim() && !TZ.test(tz.trim())) return setErr("Timezone looks like Asia/Kolkata");
    setErr(null);
    setBusy(true);
    try {
      await onCreate({ kind: "create", name: name.trim(), message: message.trim(), expr: e, tz: tz.trim(), model, deliverTo: deliverTo || null });
    } finally {
      setBusy(false);
    }
    setName("");
    setMessage("");
    setExpr("");
    setDeliverTo("");
  };

  return (
    <Frame title="New scheduled task">
      <div className="grid gap-3 @3xl/main:grid-cols-2">
        <label htmlFor={ids.name} className="block text-[11px] text-muted-foreground">
          Name
          <input id={ids.name} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} className={`${FIELD} mt-1`} />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <label htmlFor={ids.expr} className="block text-[11px] text-muted-foreground">
            Schedule (cron)
            <input id={ids.expr} value={expr} onChange={(e) => setExpr(e.target.value)} placeholder="0 7 * * *" className={`${FIELD} mt-1`} />
          </label>
          <label htmlFor={ids.tz} className="block text-[11px] text-muted-foreground">
            Timezone
            <input id={ids.tz} value={tz} onChange={(e) => setTz(e.target.value)} className={`${FIELD} mt-1`} />
          </label>
        </div>
        <label htmlFor={ids.msg} className="block text-[11px] text-muted-foreground @3xl/main:col-span-2">
          Prompt
          <textarea
            id={ids.msg}
            value={message}
            maxLength={4000}
            rows={4}
            onChange={(e) => setMessage(e.target.value)}
            className="data mt-1 w-full border border-rule bg-transparent p-2 text-[12px] focus:outline-none focus-visible:ring-1 focus-visible:ring-foreground"
          />
          <span className="data text-[10px]">{message.length} / 4000</span>
        </label>
        <div className="text-[11px] text-muted-foreground">
          Model
          <div className="mt-1">
            <ModelSelect value={model} models={models} allowDefault={false} label="Model for the new task" onChange={setModel} />
          </div>
        </div>
        <label htmlFor={ids.to} className="block text-[11px] text-muted-foreground">
          Post result to
          <select id={ids.to} value={deliverTo} onChange={(e) => setDeliverTo(e.target.value)} className={`${FIELD} mt-1 w-60 max-w-full`}>
            <option value="">Don&apos;t post</option>
            {deliveries.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        </label>
      </div>
      {err && <p className="mt-3 text-[13px] text-destructive">{err}</p>}
      <div className="mt-4">
        <button type="button" disabled={busy} onClick={() => void submit()} className="data inverted h-8 px-3 text-[12px] uppercase disabled:opacity-60">
          {busy ? "Creating…" : "Create task"}
        </button>
      </div>
    </Frame>
  );
}
