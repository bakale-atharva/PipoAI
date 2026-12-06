import type { Metadata } from "next";
import { NotAllowed } from "@/components/NotAllowed";
import { checkOwner } from "@/lib/owner";
import ModelMap from "./ModelMap";

export const metadata: Metadata = { title: "The model · PipoAI Brain" };

export default async function ModelPage() {
  const owner = await checkOwner();
  if (!owner.ok) return <NotAllowed reason={owner.reason} />;
  const key = process.env.PUSHER_KEY;
  const cluster = process.env.PUSHER_CLUSTER;
  if (!key || !cluster) {
    return (
      <div className="m-auto card p-8 max-w-md text-ink-2">
        Pusher isn&apos;t configured on the server yet (PUSHER_KEY, PUSHER_CLUSTER), so the live map can&apos;t connect.
      </div>
    );
  }
  return <ModelMap pusherKey={key} cluster={cluster} />;
}
