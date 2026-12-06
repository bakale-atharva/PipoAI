import { clerkMiddleware } from "@clerk/nextjs/server";

// Clerk's proxy only attaches the session here. Access is checked where the data is (Clerk's
// "resource-based" guidance; createRouteMatcher is deprecated): every page and API route calls
// checkOwner() (src/lib/owner.ts), and /api/ingest checks its own HMAC.
export default clerkMiddleware();

export const config = {
  matcher: [
    "/((?!_next|[^?]*\\.(?:html?|css|js(?!on)|jpe?g|webp|png|gif|svg|ttf|woff2?|ico|csv|docx?|xlsx?|zip|webmanifest)).*)",
    "/(api|trpc)(.*)",
  ],
};
