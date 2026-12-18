// Scheduled tasks (Velo CORE-123/129): shapes shared by api/schedules*, the /brain/scheduled page and the
// laptop's apps/brain/agent/sched_sync.py. Keep the two in step.

export const WIN_TASKS = ["PipoAI brain-update", "PipoAI Hermes learn-nightly"] as const;
export const AUTO_MODEL = "gateway/sched";
export const SCHED_CHANNEL = "private-pipo-sched";

export type SchedSchedule =
  | { kind: "cron"; expr: string; tz: string | null } // the 5 fields the user typed (no priority seconds)
  | { kind: "every"; everyMs: number }
  | { kind: "daily"; times: string[] } // Windows tasks
  | { kind: "other"; text: string };

export type SchedJob = {
  key: string; // "oc:<uuid>" | "win:<task name>"
  source: "openclaw" | "windows";
  name: string;
  enabled: boolean;
  managed: boolean; // OpenClaw's own memory-core job: run / enable / disable only
  schedule: SchedSchedule;
  model: string | null; // null = agent default; always null for Windows tasks
  deliveryTo: string | null;
  status: "ok" | "error" | "running" | "skipped" | "idle" | "disabled" | "unknown";
  nextRunAt: number | null;
  lastRunAt: number | null;
  lastDurationMs: number | null;
  lastResult: string | null;
};

export type SchedModel = { ref: string; label: string; local: boolean };

export type SchedSnapshot = {
  v: 1;
  t: number; // laptop clock, ms
  jobs: SchedJob[]; // OpenClaw jobs in priority order, then Windows tasks
  models: SchedModel[];
  deliveries: string[];
  local: { loaded: string | null; slotBusy: boolean | null };
};

export type SchedOpBody =
  | { kind: "enable" | "disable" | "run" | "delete"; key: string }
  | { kind: "setModel"; key: string; model: string } // "" = agent default
  | { kind: "setCron"; key: string; expr: string; tz: string }
  | { kind: "setTimes"; key: string; times: string[] }
  | { kind: "reorder"; order: string[] }
  | { kind: "create"; name: string; message: string; expr: string; tz: string; model: string; deliverTo: string | null };
export type SchedOp = SchedOpBody & { id: string; at: number };

export type SchedResult = { id: string; kind: SchedOp["kind"]; ok: boolean; at: number; tail: string[] };

export const CRON5 = /^[0-9*,/-]+( [0-9*,/-]+){4}$/;
export const TZ = /^[A-Za-z]+(\/[A-Za-z0-9_+-]+){0,2}$/;
export const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;
const OC_KEY = /^oc:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const MODEL_REF = /^[A-Za-z0-9_-]+\/[A-Za-z0-9._:-]+$/;
const isWinKey = (k: string) => WIN_TASKS.some((t) => k === `win:${t}`);
const isKey = (k: unknown): k is string => typeof k === "string" && (OC_KEY.test(k) || isWinKey(k));
const str = (v: unknown, max: number) => (typeof v === "string" && v.length <= max ? v : null);

/** A page request turned into an op body, or an error message. The laptop checks everything again. */
export function parseOp(b: unknown): SchedOpBody | string {
  if (!b || typeof b !== "object") return "bad body";
  const o = b as Record<string, unknown>;
  switch (o.kind) {
    case "enable":
    case "disable":
    case "run":
    case "delete":
      if (!isKey(o.key)) return "unknown task";
      if (o.kind === "delete" && !OC_KEY.test(o.key)) return "only OpenClaw jobs can be deleted";
      return { kind: o.kind, key: o.key };
    case "setModel": {
      const model = str(o.model, 120);
      if (!isKey(o.key) || !OC_KEY.test(o.key)) return "only OpenClaw jobs have a model";
      if (model === null || (model !== "" && !MODEL_REF.test(model))) return "bad model";
      return { kind: "setModel", key: o.key, model };
    }
    case "setCron": {
      const expr = str(o.expr, 100)?.trim().replace(/\s+/g, " ");
      const tz = str(o.tz, 64)?.trim() ?? "";
      if (!isKey(o.key) || !OC_KEY.test(o.key)) return "only OpenClaw jobs have a cron schedule";
      if (!expr || !CRON5.test(expr)) return "schedule must be 5 cron fields: minute hour day month weekday";
      if (tz && !TZ.test(tz)) return "bad timezone";
      return { kind: "setCron", key: o.key, expr, tz };
    }
    case "setTimes": {
      if (!isKey(o.key) || !isWinKey(o.key)) return "only Windows tasks have times";
      const times = Array.isArray(o.times) ? o.times.filter((t): t is string => typeof t === "string" && HHMM.test(t)) : [];
      if (times.length < 1 || times.length > 8 || times.length !== (o.times as unknown[]).length) return "times must be 1-8 HH:MM values";
      return { kind: "setTimes", key: o.key, times };
    }
    case "reorder": {
      const order = Array.isArray(o.order) ? o.order.filter((k): k is string => typeof k === "string" && OC_KEY.test(k)) : [];
      if (!order.length || order.length > 100) return "bad order";
      return { kind: "reorder", order };
    }
    case "create": {
      const name = str(o.name, 80)?.trim();
      const message = str(o.message, 4000)?.trim();
      const expr = str(o.expr, 100)?.trim().replace(/\s+/g, " ");
      const tz = str(o.tz, 64)?.trim() ?? "";
      const model = str(o.model, 120) ?? AUTO_MODEL;
      const deliverTo = o.deliverTo === null ? null : str(o.deliverTo, 200);
      if (!name || !message) return "name and prompt are required";
      if (!expr || !CRON5.test(expr)) return "schedule must be 5 cron fields";
      if (tz && !TZ.test(tz)) return "bad timezone";
      if (!MODEL_REF.test(model)) return "bad model";
      if (deliverTo === undefined) return "bad deliver-to";
      return { kind: "create", name, message, expr, tz, model, deliverTo };
    }
    default:
      return "unknown op";
  }
}

/** Ops replaced by a newer one: the newest edit of the same kind on the same task wins. */
export function supersedes(newer: SchedOpBody, older: SchedOp): boolean {
  if (newer.kind === "reorder") return older.kind === "reorder";
  if (newer.kind === "setModel" || newer.kind === "setCron" || newer.kind === "setTimes")
    return older.kind === newer.kind && "key" in older && older.key === newer.key;
  if (newer.kind === "enable" || newer.kind === "disable")
    return (older.kind === "enable" || older.kind === "disable") && older.key === newer.key;
  return false;
}
