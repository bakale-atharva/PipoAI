import { randomUUID } from "node:crypto";
import { verifySigned } from "@/lib/hmac";
import { checkOwner } from "@/lib/owner";
import { getJson, putJson } from "@/lib/store";
import { ACTIONS, SERVICES, type ControlCommand } from "@/lib/types";

// Settings buttons -> the laptop. The laptop opens no port, so it fetches commands from here:
//   POST (owner, signed in): queue one command from the fixed list; it replaces any older one.
//   GET  (the laptop's probe, HMAC with domain "control."): the pending command, or null.
// The probe polls only while the Settings page is open, runs only commands in its own table, and
// reports back over Pusher. A command older than 60 s is never handed out.
const TTL_MS = 60_000;
const FILE = "control.json";

export async function POST(req: Request) {
  const owner = await checkOwner();
  if (!owner.ok) return Response.json({ error: "forbidden" }, { status: 403 });
  let body: { service?: unknown; action?: unknown };
  try {
    body = await req.json();
  } catch {
    return Response.json({ error: "bad json" }, { status: 400 });
  }
  const service = SERVICES.find((s) => s === body.service);
  const action = ACTIONS.find((a) => a === body.action);
  if (!service || !action) return Response.json({ error: "unknown service or action" }, { status: 400 });
  const cmd: ControlCommand = { id: randomUUID(), service, action, at: Date.now() };
  await putJson(FILE, cmd);
  return Response.json({ ok: true, id: cmd.id });
}

export async function GET(req: Request) {
  // signed over the path, so the body is empty
  if (!verifySigned("control.", "", req.headers.get("x-brain-timestamp"), req.headers.get("x-brain-signature"))) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }
  const cmd = await getJson<ControlCommand>(FILE);
  const fresh = cmd && Date.now() - cmd.at < TTL_MS ? cmd : null;
  return Response.json({ command: fresh }, { headers: { "Cache-Control": "no-store" } });
}
