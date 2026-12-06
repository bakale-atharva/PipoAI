"use client";

import { UserButton } from "@clerk/nextjs";
import { Command, Menu, X } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { CommandPalette } from "./CommandPalette";
import { Mark } from "./Mark";
import { NAV } from "./nav";
import { ThemeToggle } from "./Theme";

const isTyping = (t: EventTarget | null) =>
  t instanceof HTMLElement && (t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName));

/** The flush shell (DESIGN.md 8.2): 240px sidebar behind a rule, 48px top strip, work field. */
export function Shell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [palette, setPalette] = useState(false);
  const [menu, setMenu] = useState(false);
  const gPending = useRef(0);

  // the phone menu covers the page: keep the page behind it from scrolling
  useEffect(() => {
    if (!menu) return;
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, [menu]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenu(false);
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPalette((p) => !p);
        return;
      }
      if (isTyping(e.target) || e.metaKey || e.ctrlKey || e.altKey) return;
      const k = e.key.toLowerCase();
      if (k === "g") {
        gPending.current = Date.now();
        return;
      }
      if (Date.now() - gPending.current < 1000) {
        const hit = NAV.find((n) => n.keys === `G ${k.toUpperCase()}`);
        gPending.current = 0;
        if (hit) router.push(hit.href);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [router]);

  const active = (href: string) => (href === "/" ? pathname === "/" : pathname.startsWith(href));

  return (
    <div className="flex min-h-dvh">
      <aside className="hidden md:flex w-60 shrink-0 flex-col border-r border-rule sticky top-0 h-dvh">
        <div className="flex h-12 items-center gap-2.5 px-4 border-b border-rule">
          <Mark />
          <span className="text-[17px] leading-none font-semibold tracking-[-0.03em]">Brain</span>
        </div>
        <div className="p-3">
          <button
            onClick={() => setPalette(true)}
            className="flex h-8 w-full items-center gap-2 border border-rule px-2.5 text-[13px] text-muted-foreground hover:border-input transition-colors duration-[120ms]"
          >
            Search
            <kbd className="data ml-auto text-[11px] opacity-60 pointer-coarse:hidden">⌘K</kbd>
          </button>
        </div>
        <nav className="flex flex-col gap-px px-3">
          {NAV.map(({ href, label, keys, icon: Icon }) => (
            <Link
              key={href}
              href={href}
              aria-current={active(href) ? "page" : undefined}
              className={`flex h-8 items-center gap-2.5 px-2.5 text-[13.5px] transition-colors duration-[120ms] ${
                active(href) ? "inverted font-medium" : "hover:bg-tile"
              }`}
            >
              <Icon aria-hidden className={`size-4 ${active(href) ? "" : "text-muted-foreground"}`} />
              {label}
              <kbd className="data ml-auto text-[11px] opacity-60 pointer-coarse:hidden">{keys}</kbd>
            </Link>
          ))}
        </nav>
        <div className="mt-auto border-t border-rule p-3 flex items-center gap-3">
          <UserButton />
          <span className="signal-label">PipoAI</span>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <div className="@container/top flex h-12 shrink-0 items-center gap-3 border-b border-rule px-3 @3xl/top:px-6">
          <span className="md:hidden flex items-center gap-2">
            <Mark size={16} />
          </span>
          <span className="signal-label hidden sm:inline">Workspace</span>
          <span className="data text-faint hidden sm:inline">/</span>
          <span className="text-[13.5px] font-medium">PipoAI</span>
          <div className="ml-auto flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMenu((m) => !m)}
              aria-expanded={menu}
              aria-controls="phone-menu"
              aria-label={menu ? "Close menu" : "Open menu"}
              className="md:hidden order-last -mr-1 flex size-9 items-center justify-center border border-rule hover:border-foreground transition-colors duration-[120ms]"
            >
              {menu ? <X aria-hidden className="size-4" /> : <Menu aria-hidden className="size-4" />}
            </button>
            <ThemeToggle />
            <button
              onClick={() => setPalette(true)}
              className="hidden @xl/top:flex h-8 items-center gap-2 border border-rule px-3 text-[13px] hover:border-foreground transition-colors duration-[120ms]"
            >
              <Command aria-hidden className="size-3.5" />
              Commands
              <kbd className="data text-[11px] opacity-60 pointer-coarse:hidden">⌘K</kbd>
            </button>
          </div>
        </div>
        <main className="@container/main flex min-w-0 flex-1 flex-col">{children}</main>
      </div>

      {menu && (
        <div id="phone-menu" className="md:hidden fixed inset-x-0 top-12 bottom-0 z-40 flex flex-col bg-background">
          <nav aria-label="Pages" className="flex flex-col border-b border-rule">
            {NAV.map(({ href, label, icon: Icon }) => (
              <Link
                key={href}
                href={href}
                onClick={() => setMenu(false)}
                aria-current={active(href) ? "page" : undefined}
                className={`flex h-12 items-center gap-3 border-t border-rule px-4 text-[15px] first:border-t-0 ${
                  active(href) ? "inverted font-medium" : "active:bg-tile"
                }`}
              >
                <Icon aria-hidden className={`size-4 ${active(href) ? "" : "text-muted-foreground"}`} />
                {label}
              </Link>
            ))}
          </nav>
          <div className="p-4">
            <button
              type="button"
              onClick={() => {
                setMenu(false);
                setPalette(true);
              }}
              className="flex h-10 w-full items-center gap-2 border border-rule px-3 text-[14px] text-muted-foreground"
            >
              <Command aria-hidden className="size-3.5" />
              Search and commands
            </button>
          </div>
          <div className="mt-auto flex items-center gap-3 border-t border-rule p-4 pb-[max(1rem,env(safe-area-inset-bottom))]">
            <UserButton />
            <span className="signal-label">PipoAI</span>
          </div>
        </div>
      )}

      <CommandPalette open={palette} onClose={() => setPalette(false)} />
    </div>
  );
}
