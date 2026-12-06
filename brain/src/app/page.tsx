import Link from "next/link";
import { FadeIn } from "@/components/motion";
import { NotAllowed } from "@/components/NotAllowed";
import { Frame, PageHeader } from "@/components/PageHeader";
import { SignalBand } from "@/components/SignalBand";
import { pad2, perDay, shortDate } from "@/lib/format";
import { checkOwner } from "@/lib/owner";
import { getJson } from "@/lib/store";
import type { BrainGraph, BrainSummary } from "@/lib/types";

const DAYS = 28;

export default async function Home() {
  const owner = await checkOwner();
  if (!owner.ok) return <NotAllowed reason={owner.reason} />;
  const [summary, graph] = await Promise.all([getJson<BrainSummary>("summary.json"), getJson<BrainGraph>("graph.json")]);

  const counts = graph ? perDay(graph.file_dates, DAYS) : new Array(DAYS).fill(0);
  const notes = counts.reduce((a, b) => a + b, 0);
  const now = new Date();
  const labels = [0, 7, 14, 21].map((ago) => shortDate(new Date(now.getTime() - (DAYS - 1 - ago) * 86400000))).concat("Now");

  const rows = [
    {
      href: "/brain/model",
      id: "LIVE",
      title: "The model",
      text: "Which experts are in RAM, GPU use and speed, every second while the laptop is on.",
      meta: "1 HZ",
    },
    {
      href: "/brain/memory",
      id: "GRAPH",
      title: "max's memory",
      text: summary ? `${summary.nodes} things max knows, linked ${summary.links} ways.` : "Appears after the next brain build uploads it.",
      meta: summary ? `${pad2(summary.communities)} REGIONS` : "—",
    },
  ];

  return (
    <FadeIn>
      <PageHeader
        title="Brain"
        keyBlock="PipoAI"
        meta={
          summary ? (
            <>
              {summary.nodes} NODES · {summary.links} LINKS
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
            ariaLabel={`${notes} memory notes written in the last ${DAYS} days`}
            scale={0.25}
          />
        }
      />

      <div className="mt-8 flex flex-col">
        <div className="data grid h-9 grid-cols-[72px_minmax(0,1fr)_auto] items-center gap-4 border-b border-rule px-3 text-[11px] tracking-[0.14em] text-muted-foreground uppercase @3xl/main:px-6">
          <span>View</span>
          <span>What it shows</span>
          <span />
        </div>
        {rows.map((r) => (
          <Link
            key={r.href}
            href={r.href}
            className="group grid h-11 grid-cols-[72px_minmax(0,1fr)_auto] items-center gap-4 border-b border-border px-3 transition-colors duration-[120ms] hover:bg-tile focus-visible:bg-foreground focus-visible:text-background focus-visible:outline-none @xl/main:h-10 @3xl/main:px-6"
          >
            <span className="data text-[12px] text-muted-foreground group-focus-visible:text-background">{r.id}</span>
            <span className="min-w-0 truncate text-[14px]">
              <span className="font-medium">{r.title}</span>
              <span className="ml-3 text-muted-foreground group-focus-visible:text-background hidden @xl/main:inline">{r.text}</span>
            </span>
            <span className="data text-[12px] text-muted-foreground group-focus-visible:text-background">{r.meta}</span>
          </Link>
        ))}
      </div>

      <section className="mt-8 px-3 pb-12 @3xl/main:px-6">
        <h2 className="text-[17px] leading-6 font-semibold tracking-[-0.02em]">Last brain build</h2>
        {summary ? (
          <>
            <p className="data mt-1 text-[12px] text-muted-foreground uppercase">
              {summary.built_at} · {summary.tier === "hard" ? "full rebuild, hard model" : "update, fast model"}
            </p>
            <pre className="data mt-4 max-h-[28rem] max-w-[100ch] overflow-auto whitespace-pre-wrap border-l border-rule pl-3.5 text-[12px] leading-5 text-muted-foreground">
              {summary.report || "No report."}
            </pre>
          </>
        ) : (
          <div className="mt-4">
            <Frame title="No memory graph yet">
              Builds run at 03:00 (full) and every 4 hours in the day, then upload here. Run{" "}
              <code className="data">brain-build.ps1</code> on the laptop to send one now.
            </Frame>
          </div>
        )}
      </section>
    </FadeIn>
  );
}
