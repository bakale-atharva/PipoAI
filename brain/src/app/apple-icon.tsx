import { ImageResponse } from "next/og";

// The PipoAI mark (components/Mark.tsx) as a 180x180 PNG for iOS home screens and Safari.
export const size = { width: 180, height: 180 };
export const contentType = "image/png";

const BARS = [
  { x: 0, h: 20, w: 2 },
  { x: 3.5, h: 20, w: 1 },
  { x: 6, h: 11, w: 2 },
  { x: 9, h: 11, w: 2 },
  { x: 12, h: 11, w: 2 },
  { x: 15.5, h: 9.5, w: 1 },
  { x: 18, h: 7, w: 2 },
];
const S = 5.4; // 20 units -> 108 px, centred

export default function AppleIcon() {
  return new ImageResponse(
    (
      <div style={{ width: 180, height: 180, background: "#0a0a0a", display: "flex", position: "relative" }}>
        {BARS.map((b) => (
          <div key={b.x} style={{ position: "absolute", left: 36 + b.x * S, top: 36, width: b.w * S, height: b.h * S, background: "#f5f2ea" }} />
        ))}
      </div>
    ),
    size,
  );
}
