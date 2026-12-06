// The PipoAI mark: a "P" drawn as hairline bars (DESIGN.md section 4): a full-height stem,
// then the bowl as shorter top-aligned bars closing back in. currentColor, so it inverts
// with its container.
const BARS = [
  { x: 0, h: 20, w: 2 },
  { x: 3.5, h: 20, w: 1 },
  { x: 6, h: 11, w: 2 },
  { x: 9, h: 11, w: 2 },
  { x: 12, h: 11, w: 2 },
  { x: 15.5, h: 9.5, w: 1 },
  { x: 18, h: 7, w: 2 },
];

export function Mark({ size = 18 }: { size?: number }) {
  return (
    <svg aria-hidden viewBox="0 0 20 20" width={size} height={size} className="shrink-0" fill="currentColor">
      {BARS.map((b) => (
        <rect key={b.x} x={b.x} y={0} width={b.w} height={b.h} />
      ))}
    </svg>
  );
}
