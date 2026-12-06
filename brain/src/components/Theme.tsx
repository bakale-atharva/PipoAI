"use client";

import { ThemeProvider as NextThemes, useTheme } from "next-themes";
import { useSyncExternalStore, type ReactNode } from "react";

const noop = () => () => {};

export function ThemeProvider({ children }: { children: ReactNode }) {
  return (
    <NextThemes attribute="class" defaultTheme="dark" enableSystem={false} disableTransitionOnChange>
      {children}
    </NextThemes>
  );
}

/** Two-cell segmented toggle (DESIGN.md 9.7): the chosen cell inverts. */
export function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme();
  // false on the server and during hydration, true after: the toggle renders identically on both sides.
  const mounted = useSyncExternalStore(
    noop,
    () => true,
    () => false,
  );
  const value = mounted ? resolvedTheme : "dark";
  return (
    <div role="radiogroup" aria-label="Theme" className="flex border border-rule">
      {(["dark", "light"] as const).map((o) => (
        <button
          key={o}
          role="radio"
          aria-checked={value === o}
          onClick={() => setTheme(o)}
          className={`data h-8 px-3 text-[12px] uppercase transition-colors duration-[120ms] ${
            value === o ? "inverted" : "text-muted-foreground hover:text-foreground"
          }`}
        >
          {o}
        </button>
      ))}
    </div>
  );
}
