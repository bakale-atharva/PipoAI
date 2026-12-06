"use client";

import { Moon, Sun } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { useTheme } from "next-themes";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { DURATION, EASE_OUT_EXPO } from "./motion";
import { NAV } from "./nav";

type Item = { id: string; group: string; label: string; keys?: string; icon: typeof Sun; run: () => void };

/** DESIGN.md 9.22: centred, popover fill, rule ring, no shadow, highlighted item inverts. */
export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const router = useRouter();
  const { resolvedTheme, setTheme } = useTheme();
  const reduce = useReducedMotion();
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  const items: Item[] = useMemo(
    () => [
      ...NAV.map((n) => ({
        id: n.href,
        group: "Go to",
        label: n.label,
        keys: n.keys,
        icon: n.icon,
        run: () => router.push(n.href),
      })),
      {
        id: "theme",
        group: "Settings",
        label: resolvedTheme === "dark" ? "Switch to light" : "Switch to dark",
        icon: resolvedTheme === "dark" ? Sun : Moon,
        run: () => setTheme(resolvedTheme === "dark" ? "light" : "dark"),
      },
    ],
    [router, resolvedTheme, setTheme],
  );
  const shown = items.filter((i) => i.label.toLowerCase().includes(q.trim().toLowerCase()));

  // Reset the query each time the palette opens (adjusting state during render, not in an effect).
  const [wasOpen, setWasOpen] = useState(open);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      setQ("");
      setSel(0);
    }
  }
  useEffect(() => {
    if (open) setTimeout(() => input.current?.focus(), 0);
  }, [open]);

  const choose = (i: Item | undefined) => {
    if (!i) return;
    onClose();
    i.run();
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 pt-[15vh] px-3"
          initial={reduce ? false : { opacity: 0.6 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: DURATION.fast, ease: EASE_OUT_EXPO }}
          onMouseDown={(e) => e.target === e.currentTarget && onClose()}
        >
          <motion.div
            role="dialog"
            aria-label="Commands"
            className="w-full max-w-[640px] bg-popover border border-rule"
            initial={reduce ? false : { opacity: 0.6, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: DURATION.base, ease: EASE_OUT_EXPO }}
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
              else if (e.key === "ArrowDown") {
                e.preventDefault();
                setSel((s) => Math.min(shown.length - 1, s + 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setSel((s) => Math.max(0, s - 1));
              } else if (e.key === "Enter") choose(shown[sel]);
            }}
          >
            <input
              ref={input}
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                setSel(0);
              }}
              placeholder="Type a command"
              className="w-full h-12 px-4 bg-transparent border-b border-rule text-[15px] outline-none placeholder:text-muted-foreground"
            />
            <div className="py-2 max-h-80 overflow-auto" role="listbox">
              {shown.length === 0 && <p className="px-4 py-2 text-[14px] text-muted-foreground">No matches for &ldquo;{q}&rdquo;</p>}
              {["Go to", "Settings"].map((g) => {
                const inGroup = shown.filter((i) => i.group === g);
                if (!inGroup.length) return null;
                return (
                  <div key={g} className="pb-1">
                    <div className="signal-label px-4 pt-3 pb-2">{g}</div>
                    {inGroup.map((i) => {
                      const idx = shown.indexOf(i);
                      const Icon = i.icon;
                      return (
                        <button
                          key={i.id}
                          role="option"
                          aria-selected={idx === sel}
                          onMouseEnter={() => setSel(idx)}
                          onClick={() => choose(i)}
                          className={`flex h-9 w-full items-center gap-3 px-4 text-[14px] text-left ${idx === sel ? "inverted" : ""}`}
                        >
                          <Icon aria-hidden className={`size-4 ${idx === sel ? "" : "text-muted-foreground"}`} />
                          {i.label}
                          {i.keys && <kbd className="data ml-auto text-[11px] opacity-60">{i.keys}</kbd>}
                        </button>
                      );
                    })}
                  </div>
                );
              })}
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
