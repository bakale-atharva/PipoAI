import "server-only";
import { createHmac, timingSafeEqual } from "node:crypto";

// The laptop authenticates with one shared secret (BRAIN_INGEST_SECRET, 32+ chars):
//   X-Brain-Timestamp: unix seconds (within 5 minutes)
//   X-Brain-Signature: sha256=<hex HMAC-SHA256(secret, "<domain><timestamp>.<body>")>
// The domain keeps signatures for one route from working on another: ingest uses "" (the
// original format), control uses "control.", sched uses "sched.".
const MAX_SKEW_S = 300;

export function verifySigned(domain: "" | "control." | "sched.", body: string, ts: string | null, sig: string | null): boolean {
  const secret = process.env.BRAIN_INGEST_SECRET;
  if (!secret || secret.length < 32 || !ts || !sig?.startsWith("sha256=")) return false;
  const t = Number(ts);
  if (!Number.isFinite(t) || Math.abs(Date.now() / 1000 - t) > MAX_SKEW_S) return false;
  const want = createHmac("sha256", secret).update(`${domain}${ts}.${body}`).digest();
  const got = Buffer.from(sig.slice(7), "hex");
  return got.length === want.length && timingSafeEqual(got, want);
}
