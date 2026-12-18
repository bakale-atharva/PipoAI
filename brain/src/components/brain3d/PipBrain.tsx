"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import type { ProbeFrame } from "@/lib/types";

declare global {
  interface Window {
    documentPictureInPicture?: {
      requestWindow(options?: { width?: number; height?: number }): Promise<Window>;
    };
  }
}

const Brain3D = dynamic(() => import("./Brain3D"), { ssr: false });

const noop = () => () => {};
const getSupported = () => typeof window !== "undefined" && "documentPictureInPicture" in window;
const getUnsupported = () => false;

/** Manages a Document Picture-in-Picture window for the 3D brain (desktop Chrome/Edge only). */
export function usePip() {
  const supported = useSyncExternalStore(noop, getSupported, getUnsupported);
  const [win, setWin] = useState<Window | null>(null);
  const winRef = useRef<Window | null>(null);

  const open = useCallback(async () => {
    const api = window.documentPictureInPicture;
    if (!api) return;
    if (winRef.current && !winRef.current.closed) {
      winRef.current.focus();
      return;
    }

    const pip = await api.requestWindow({ width: 340, height: 400 });
    for (const sheet of Array.from(document.styleSheets)) {
      try {
        const cssRules = Array.from(sheet.cssRules)
          .map((rule) => rule.cssText)
          .join("");
        const style = pip.document.createElement("style");
        style.textContent = cssRules;
        pip.document.head.appendChild(style);
      } catch {
        if (!sheet.href) continue;
        const link = pip.document.createElement("link");
        link.rel = "stylesheet";
        link.href = sheet.href;
        if (sheet.media.mediaText) link.media = sheet.media.mediaText;
        if (sheet.ownerNode instanceof HTMLLinkElement && sheet.ownerNode.crossOrigin) {
          link.crossOrigin = sheet.ownerNode.crossOrigin;
        }
        pip.document.head.appendChild(link);
      }
    }

    pip.document.documentElement.className = document.documentElement.className;
    pip.document.title = "PipoAI · Brain";
    pip.document.body.style.margin = "0";
    pip.addEventListener("pagehide", () => {
      winRef.current = null;
      setWin(null);
    });
    winRef.current = pip;
    setWin(pip);
  }, []);

  const close = useCallback(() => {
    win?.close();
  }, [win]);

  useEffect(() => {
    if (!win) return;
    const syncTheme = () => {
      win.document.documentElement.className = document.documentElement.className;
    };
    const mo = new MutationObserver(syncTheme);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    const onPageHide = () => win.close();
    window.addEventListener("pagehide", onPageHide);
    return () => {
      mo.disconnect();
      window.removeEventListener("pagehide", onPageHide);
    };
  }, [win]);

  useEffect(() => () => winRef.current?.close(), []);

  return { supported, win, open, close };
}

/** Portals the live 3D brain and a compact 3-line telemetry strip into the PiP window. */
export function PipView({
  frame,
  cells,
  heat,
  win,
  label,
  drawable,
}: {
  frame: ProbeFrame;
  cells: Uint8Array | null;
  heat: Uint8Array | null;
  win: Window;
  label: string;
  /** false while no model is loaded (e.g. during a reload): show a note instead of the brain */
  drawable: boolean;
}) {
  const tps = frame.llm.gen_tps ? frame.llm.gen_tps.toFixed(1) : "0";
  const cloudLive = frame.cloud?.live.length ?? 0;

  return createPortal(
    <div className="flex h-screen w-screen flex-col bg-background text-foreground">
      {drawable ? (
        <Brain3D frame={frame} cells={cells} heat={heat} hostWindow={win} />
      ) : (
        <div className="signal-label grid min-h-0 flex-1 place-items-center p-6 text-center">No local model loaded</div>
      )}
      <div className="data shrink-0 border-t border-rule px-3 py-2 text-[11px] leading-5 tracking-[0.1em] uppercase">
        <div className="truncate text-foreground">{label}</div>
        <div className="text-muted-foreground">{tps} TOK/S</div>
        <div className="text-muted-foreground">{cloudLive} CLOUD LIVE</div>
      </div>
    </div>,
    win.document.body,
  );
}
