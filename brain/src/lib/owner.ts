import "server-only";
import { auth, currentUser } from "@clerk/nextjs/server";

// The Brain is single-user. Clerk's allowlist keeps anyone else from signing up; this is the
// second lock: every page and API route also checks that the signed-in user owns one of the
// verified emails in BRAIN_OWNER_EMAIL (comma-separated).
function ownerEmails(): string[] {
  return (process.env.BRAIN_OWNER_EMAIL ?? "")
    .split(",")
    .map((e) => e.trim().toLowerCase())
    .filter(Boolean);
}

export type OwnerCheck =
  | { ok: true; userId: string }
  | { ok: false; reason: "signed-out" | "not-owner" | "not-configured" };

export async function checkOwner(): Promise<OwnerCheck> {
  const { userId } = await auth();
  if (!userId) return { ok: false, reason: "signed-out" };
  const allowed = ownerEmails();
  if (!allowed.length) return { ok: false, reason: "not-configured" };
  const user = await currentUser();
  const verified = (user?.emailAddresses ?? [])
    .filter((e) => e.verification?.status === "verified")
    .map((e) => e.emailAddress.toLowerCase());
  return verified.some((e) => allowed.includes(e)) ? { ok: true, userId } : { ok: false, reason: "not-owner" };
}
