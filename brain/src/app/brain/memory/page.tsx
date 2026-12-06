import type { Metadata } from "next";
import { NotAllowed } from "@/components/NotAllowed";
import { Frame, PageHeader } from "@/components/PageHeader";
import { SignalBand } from "@/components/SignalBand";
import { pad2, perDay, shortDate } from "@/lib/format";
import { checkOwner } from "@/lib/owner";
import { getJson } from "@/lib/store";
import type { BrainGraph, BrainSummary } from "@/lib/types";
import MemoryCore from "./MemoryCore";

export const metadata: Metadata = { title: "Memory · PipoAI Brain" };
const DAYS = 28;

export default async function MemoryPage() {
  const owner = await checkOwner();
  if (!owner.ok) return <NotAllowed reason={owner.reason} />;
  const [graph, summary] = await Promise.all([getJson<BrainGraph>("graph.json"), getJson<BrainSummary>("summary.json")]);

  const counts = graph ? perDay(graph.file_dates, DAYS) : new Array(DAYS).fill(0);
  const now = new Date();
  const labels = [0, 7, 14, 21].map((ago) => shortDate(new Date(now.getTime() - (DAYS - 1 - ago) * 86400000))).concat("Now");

  return (
    <>
      <PageHeader
        title="Memory"
        keyBlock="max"
        meta={
          summary ? (
            <>
              {summary.nodes} NODES · {summary.links} LINKS · {pad2(summary.communities)} REGIONS
              <br />
              BUILT {shortDate(summary.uploaded_at)} · {summary.tier.toUpperCase()}
            </>
          ) : (
            "NOT UPLOADED YET"
          )
        }
        signal={
          <SignalBand
            output={counts}
            labels={labels}
            ariaLabel={`${counts.reduce((a, b) => a + b, 0)} memory notes written in the last ${DAYS} days`}
            scale={0.25}
          />
        }
      />
      {graph ? (
        <MemoryCore graph={graph} summary={summary} pusherKey={process.env.PUSHER_KEY} cluster={process.env.PUSHER_CLUSTER} />
      ) : (
        <div className="mt-8 px-3 @3xl/main:px-6">
          <Frame title="No memory graph yet">
            It appears after the laptop&apos;s next brain build uploads it (03:00, and every 4 hours in the day). Run{" "}
            <code className="data">brain-build.ps1</code> to send one now.
          </Frame>
        </div>
      )}
    </>
  );
}
