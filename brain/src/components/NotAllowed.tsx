import { SignOutButton } from "@clerk/nextjs";
import { auth } from "@clerk/nextjs/server";
import type { OwnerCheck } from "@/lib/owner";
import { Frame } from "./PageHeader";

export async function NotAllowed({ reason }: { reason: Exclude<OwnerCheck, { ok: true }>["reason"] }) {
  // Not signed in: there's nothing to sign out of, so go to sign-in and come back here after.
  if (reason === "signed-out") {
    const { redirectToSignIn } = await auth();
    return redirectToSignIn();
  }
  return (
    <div className="p-6">
      <Frame title="Not allowed" tone="error">
        <p>
          {reason === "not-configured"
            ? "BRAIN_OWNER_EMAIL isn't set on the server, so nobody is let in. Set it and redeploy."
            : "This Brain belongs to one person, and this account isn't on its list. Sign out and use the right account."}
        </p>
        <div className="mt-5">
          <SignOutButton>
            <button className="h-9 px-3.5 border border-rule text-[14px] text-foreground hover:border-foreground transition-colors duration-[120ms]">
              Sign out
            </button>
          </SignOutButton>
        </div>
      </Frame>
    </div>
  );
}
