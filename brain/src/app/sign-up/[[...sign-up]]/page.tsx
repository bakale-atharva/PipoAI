import { SignUp } from "@clerk/nextjs";
import { Suspense } from "react";
import { AuthFrame } from "@/components/AuthFrame";

// Sign-up only works for the two allowlisted emails (Clerk allowlist); it's how the owner
// creates their account in this Clerk app the first time.
export default function SignUpPage() {
  return (
    <AuthFrame>
      <Suspense>
        <SignUp />
      </Suspense>
    </AuthFrame>
  );
}
