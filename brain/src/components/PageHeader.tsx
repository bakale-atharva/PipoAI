import type { ReactNode } from "react";

/** DESIGN.md 9.5: huge tight title + one inverted key block, mono meta on the right, signal band. */
export function PageHeader({
  title,
  keyBlock,
  meta,
  signal,
}: {
  title: string;
  keyBlock?: string;
  meta?: ReactNode;
  signal?: ReactNode;
}) {
  return (
    <header className="pt-6 @3xl/main:pt-8">
      <div className="px-3 @3xl/main:px-6">
        <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-4">
          <div className="flex min-w-0 items-end gap-4">
            <h1 className="min-w-0 truncate text-[36px] leading-[0.95] font-semibold tracking-[-0.04em] @md/main:text-[44px] @3xl/main:text-[64px]">
              {title}
            </h1>
            {keyBlock && (
              <span className="inverted data mb-1.5 inline-flex h-6 shrink-0 items-center px-2 text-[12px] font-medium uppercase">
                {keyBlock}
              </span>
            )}
          </div>
          {meta && (
            <div className="data text-[11px] leading-5 tracking-[0.14em] text-muted-foreground uppercase @3xl/main:text-right">
              {meta}
            </div>
          )}
        </div>
      </div>
      {signal && <div className="mt-6">{signal}</div>}
    </header>
  );
}

/** DESIGN.md 9.24 / 9.25: a ruled frame topped by an empty band; destructive border for errors. */
export function Frame({
  title,
  children,
  tone = "empty",
}: {
  title: string;
  children: ReactNode;
  tone?: "empty" | "error";
}) {
  return (
    <div className={`max-w-xl border ${tone === "error" ? "border-destructive" : "border-rule"}`}>
      <div aria-hidden className="scanlines h-8 border-b border-rule opacity-60" />
      <div className="p-6">
        <h2 className="text-[20px] leading-7 font-semibold tracking-[-0.02em]">{title}</h2>
        <div className="mt-2 max-w-[60ch] text-[14px] leading-6 text-muted-foreground">{children}</div>
      </div>
    </div>
  );
}

/** DESIGN.md 9.16: equal cells divided by vertical hairlines, signal label over a large mono value. */
export function FigureStrip({ cells }: { cells: { label: string; value: ReactNode; sub?: ReactNode; urgent?: boolean }[] }) {
  return (
    <div className="grid grid-cols-2 @3xl/main:grid-cols-[repeat(var(--n),minmax(0,1fr))] border-y border-rule" style={{ ["--n" as string]: cells.length }}>
      {cells.map((c) => (
        <div key={c.label} className="relative px-3 py-4 @3xl/main:px-6 border-r border-b @3xl/main:border-b-0 border-rule last:border-r-0">
          <div className={`signal-label ${c.urgent ? "!text-destructive" : ""}`}>{c.label}</div>
          <div className="data mt-3 text-[28px] leading-none tracking-[-0.02em]">{c.value}</div>
          {c.sub && <div className="data mt-2 text-[11px] text-muted-foreground">{c.sub}</div>}
        </div>
      ))}
    </div>
  );
}
