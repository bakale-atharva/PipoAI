// The signal band (DESIGN.md 9.17): a 64px field between two rule hairlines, drawn from real
// values only. `output` bars draw full height in ink, `input` bars three quarters at 55%.
// Bar width grows with the count, capped at one slot. With no data it shows the scan lines only.
export function SignalBand({
  output,
  input,
  labels,
  ariaLabel,
  scale = 0.35,
}: {
  output: number[];
  input?: number[];
  labels: string[];
  ariaLabel: string;
  scale?: number;
}) {
  const n = output.length;
  return (
    <figure aria-label={ariaLabel} className="px-3 @3xl/main:px-6">
      <div className="relative h-16 overflow-hidden border-y border-rule">
        <div aria-hidden className="scanlines absolute inset-0 opacity-40" />
        <svg aria-hidden viewBox={`0 0 ${n} 100`} preserveAspectRatio="none" className="absolute inset-0 size-full text-foreground">
          {input?.map(
            (v, i) =>
              v > 0 && <rect key={`i${i}`} x={i} y={25} width={Math.min(1, scale * v)} height={75} fill="currentColor" opacity={0.55} />,
          )}
          {output.map(
            (v, i) =>
              v > 0 && <rect key={`o${i}`} x={i + 0.5} y={0} width={Math.min(0.5, scale * v)} height={100} fill="currentColor" />,
          )}
        </svg>
      </div>
      <figcaption className="signal-label flex justify-between pt-2 !text-[10px]">
        {labels.map((d, i) => (
          <span key={i} className={i === labels.length - 1 ? "text-foreground" : ""}>
            {d}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}
