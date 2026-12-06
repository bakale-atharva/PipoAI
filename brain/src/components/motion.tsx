"use client";

import { motion, useReducedMotion } from "motion/react";
import { useState, type ReactNode } from "react";

// Motion grammar (DESIGN.md section 11): short, exponential ease-out, always starting from a
// readable state (60% opacity, 4px down), never from invisible.
export const EASE_OUT_EXPO = [0.16, 1, 0.3, 1] as const;
export const DURATION = { fast: 0.12, base: 0.2 } as const;

export function FadeIn({ children, delay = 0, className }: { children: ReactNode; delay?: number; className?: string }) {
  const reduce = useReducedMotion();
  return (
    <motion.div
      className={className}
      initial={reduce ? false : { opacity: 0.6, y: 4 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: DURATION.base, ease: EASE_OUT_EXPO, delay }}
    >
      {children}
    </motion.div>
  );
}

/** Inverts its relative parent for ~2 frames whenever `signature` changes after first render. */
export function SignalFlash({ signature }: { signature: string }) {
  const [initial] = useState(signature);
  if (signature === initial) return null;
  return (
    <span
      key={signature}
      aria-hidden
      className="pointer-events-none absolute inset-0 animate-signal bg-white opacity-0 mix-blend-difference"
    />
  );
}
