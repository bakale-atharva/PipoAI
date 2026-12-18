import { verifySigned } from "@/lib/hmac";
import type { SchedOp, SchedResult, SchedSnapshot } from "@/lib/sched";
import { getJson, putJson } from "@/lib/store";

// The laptop's sched_sync.py, signed with BRAIN_INGEST_SECRET over "sched.<ts>.<raw body>":
//   body  { snapshot: SchedSnapshot | null, done: SchedResult[] }
//   reply { ops: SchedOp[] }: every edit still waiting (done ones removed).
const MAX_BYTES = 256 * 1024;

export async function POST(req: Request) {
  const raw = await req.text();
  if (raw.length > MAX_BYTES) return Response.json({ error: "too large" }, { status: 413 });
  if (!verifySigned("sched.", raw, req.headers.get("x-brain-timestamp"), req.headers.get("x-brain-signature"))) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }
  let body: { snapshot?: SchedSnapshot | null; done?: SchedResult[] };
  try {
    body = JSON.parse(raw);
  } catch {
    return Response.json({ error: "bad json" }, { status: 400 });
  }
  const snap = body.snapshot;
  if (snap && snap.v === 1 && Array.isArray(snap.jobs) && Array.isArray(snap.models)) {
    await putJson("sched-snapshot.json", snap);
  }
  const done = Array.isArray(body.done) ? body.done.filter((r) => r && typeof r.id === "string").slice(0, 100) : [];
  let ops = (await getJson<SchedOp[]>("sched-ops.json")) ?? [];
  if (done.length) {
    const ids = new Set(done.map((r) => r.id));
    // read again just before writing: an edit queued during this request must not be lost
    ops = ((await getJson<SchedOp[]>("sched-ops.json")) ?? []).filter((o) => !ids.has(o.id));
    await putJson("sched-ops.json", ops);
    const results = (await getJson<SchedResult[]>("sched-results.json")) ?? [];
    await putJson("sched-results.json", [...done, ...results].slice(0, 50));
  }
  return Response.json({ ops }, { headers: { "Cache-Control": "no-store" } });
}
