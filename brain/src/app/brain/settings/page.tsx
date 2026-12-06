import type { Metadata } from "next";
import { NotAllowed } from "@/components/NotAllowed";
import { checkOwner } from "@/lib/owner";
import Settings from "./Settings";

export const metadata: Metadata = { title: "Settings · PipoAI Brain" };

export default async function SettingsPage() {
  const owner = await checkOwner();
  if (!owner.ok) return <NotAllowed reason={owner.reason} />;
  return <Settings pusherKey={process.env.PUSHER_KEY} cluster={process.env.PUSHER_CLUSTER} />;
}
