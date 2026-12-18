import Pusher from "pusher";
import { checkOwner } from "@/lib/owner";

// pusher-js calls this (form POST: socket_id, channel_name) before joining the private channel
// the laptop's probe publishes to. Only the owner, and only these channels: the live model map,
// the memory page's live recalls, the Settings page's service status, and the Scheduled page's jobs.
const CHANNELS = new Set(["private-pipo-model", "private-pipo-memory", "private-pipo-control", "private-pipo-sched"]);

export async function POST(req: Request) {
  const owner = await checkOwner();
  if (!owner.ok) return new Response("forbidden", { status: 403 });

  const { PUSHER_APP_ID, PUSHER_KEY, PUSHER_SECRET, PUSHER_CLUSTER } = process.env;
  if (!PUSHER_APP_ID || !PUSHER_KEY || !PUSHER_SECRET || !PUSHER_CLUSTER) {
    return new Response("pusher not configured", { status: 503 });
  }
  const form = await req.formData();
  const socketId = String(form.get("socket_id") ?? "");
  const channel = String(form.get("channel_name") ?? "");
  if (!CHANNELS.has(channel) || !/^\d+\.\d+$/.test(socketId)) return new Response("forbidden", { status: 403 });

  const pusher = new Pusher({
    appId: PUSHER_APP_ID,
    key: PUSHER_KEY,
    secret: PUSHER_SECRET,
    cluster: PUSHER_CLUSTER,
    useTLS: true,
  });
  return Response.json(pusher.authorizeChannel(socketId, channel));
}
