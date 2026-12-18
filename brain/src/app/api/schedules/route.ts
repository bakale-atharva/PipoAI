import { randomUUID } from "node:crypto";
import { checkOwner } from "@/lib/owner";
import { parseOp, supersedes, type SchedOp, type SchedResult, type SchedSnapshot } from "@/lib/sched";
import { getJson, putJson } from "@/lib/store";

// The Scheduled page (owner):
//   GET:  the laptop's last snapshot, ops still waiting for it, and recent results.
//   POST: queue one edit (validated by parseOp). The laptop fetches it through /api/schedules/sync,
//         at once while the page is open, within 5 minutes otherwise, or when it comes back online.
const MAX_PENDING = 100;

export async function GET() {
  const owner = await checkOwner();
  if (!owner.ok) return Response.json({ error: "forbidden" }, { status: 403 });
  const [snapshot, ops, results] = await Promise.all([
    getJson<SchedSnapshot>("sched-snapshot.json"),
    getJson<SchedOp[]>("sched-ops.json"),
    getJson<SchedResult[]>("sched-results.json"),
  ]);
  return Response.json({ snapshot, ops: ops ?? [], results: results ?? [] }, { headers: { "Cache-Control": "no-store" } });
}

export async function POST(req: Request) {
  const owner = await checkOwner();
  if (!owner.ok) return Response.json({ error: "forbidden" }, { status: 403 });
  let raw: unknown;
  try {
    raw = await req.json();
  } catch {
    return Response.json({ error: "bad json" }, { status: 400 });
  }
  const body = parseOp(raw);
  if (typeof body === "string") return Response.json({ error: body }, { status: 400 });
  const op = { ...body, id: randomUUID(), at: Date.now() } as SchedOp;
  const ops = ((await getJson<SchedOp[]>("sched-ops.json")) ?? []).filter((o) => !supersedes(body, o));
  if (ops.length >= MAX_PENDING) return Response.json({ error: "too many edits waiting for the laptop" }, { status: 429 });
  ops.push(op);
  await putJson("sched-ops.json", ops);
  return Response.json({ ok: true, op });
}
