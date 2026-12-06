import type { ReactNode } from "react";
import { FadeIn } from "./motion";
import { Mark } from "./Mark";

// Auth pages may carry more of the world (DESIGN.md 9.31): a larger signal field, labelled as
// illustration, and a big tight headline. The bars are a fixed decorative pattern, not data.
const ILLUSTRATION = Array.from({ length: 96 }, (_, i) => {
  const v = (Math.sin(i * 0.37) + Math.sin(i * 0.11 + 1.3) + 2) / 4;
  return { x: i, h: 20 + Math.round(v * 80), w: i % 3 === 0 ? 0.5 : 0.25, full: i % 7 === 0 };
});

export function AuthFrame({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center px-3 py-10">
      <figure aria-label="Illustration: a decorative signal field" className="w-full max-w-[400px]">
        <div className="relative h-16 overflow-hidden border-y border-rule">
          <div aria-hidden className="scanlines absolute inset-0 opacity-40" />
          <svg aria-hidden viewBox="0 0 96 100" preserveAspectRatio="none" className="absolute inset-0 size-full text-foreground">
            {ILLUSTRATION.map((b) => (
              <rect key={b.x} x={b.x} y={100 - b.h} width={b.w} height={b.h} fill="currentColor" opacity={b.full ? 1 : 0.55} />
            ))}
          </svg>
        </div>
      </figure>
      <FadeIn className="w-full max-w-[400px]">
        <div className="mt-8 flex items-center gap-2.5">
          <Mark />
          <span className="text-[17px] leading-none font-semibold tracking-[-0.03em]">PipoAI Brain</span>
        </div>
        <h1 className="mt-6 text-[44px] leading-[0.95] font-semibold tracking-[-0.04em]">Sign in to your brain.</h1>
        <p className="mt-3 text-[14px] leading-6 text-muted-foreground">One owner. Everything else stays on the laptop.</p>
        <div className="mt-8">{children}</div>
      </FadeIn>
    </div>
  );
}
