import type { Metadata } from "next";
import { NotAllowed } from "@/components/NotAllowed";
import { checkOwner } from "@/lib/owner";
import Scheduled from "./Scheduled";

export const metadata: Metadata = { title: "Scheduled · PipoAI Brain" };

export default async function ScheduledPage() {
  const owner = await checkOwner();
  if (!owner.ok) return <NotAllowed reason={owner.reason} />;
  return <Scheduled pusherKey={process.env.PUSHER_KEY} cluster={process.env.PUSHER_CLUSTER} />;
}
