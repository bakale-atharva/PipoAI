"use client";

import Pusher from "pusher-js";
import { useEffect, useState } from "react";
import { FadeIn } from "@/components/motion";
import { Frame, PageHeader } from "@/components/PageHeader";
import type { Action, ControlResult, ControlStatus, Service } from "@/lib/types";

const CHANNEL = "private-pipo-control";
const OFFLINE_MS = 15_000;

const ROWS: { id: Service; name: string; what: string; warn: Record<Action, string> }[] = [
  {
    id: "openclaw",
    name: "OpenClaw gateway",
    what: "max on Telegram and Discord.",
    warn: {
      start: "Starts max's gateway.",
      stop: "max won't answer Telegram or Discord until it's started again.",
      restart: "max goes quiet for about half a minute while it restarts.",
    },
  },
  {
    id: "hermes",
    name: "Hermes gateway",
    what: "The learning engine's Discord bot and cron.",
    warn: {
      start: "Starts Hermes's gateway.",
      stop: "Hermes's bot stops answering and its cron jobs pause until it's started again.",
      restart: "Hermes's bot goes quiet briefly while it restarts.",
    },
  },
  {
    id: "pipopiler",
    name: "Pipopiler",
    what: "The local model router and embeddings: every answer max and Hermes give runs here.",
    warn: {
      start: "Starts the router; the fast model takes about a minute to load.",
      stop: "max and Hermes can't answer anything until Pipopiler is started again.",
      restart: "Every agent is unanswered for about a minute while the model reloads.",
    },
  },
  {
    id: "stack",
    name: "Whole stack",
    what: "Pipopiler, then the OpenClaw and Hermes gateways (start-all / stop-all). The probe that runs these buttons stays on.",
    warn: {
      start: "Starts everything that isn't running.",
      stop: "Stops every agent and the models. This page keeps working, so you can start them again.",
      restart: "Stops and starts everything: a minute or two with no answers.",
    },
  },
];
const ACTIONS: Action[] = ["start", "stop", "restart"];

function ago(ms: number) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 90) return `${s}s`;
  if (s < 5400) return `${Math.round(s / 60)}m`;
  if (s < 172800) return `${Math.round(s / 3600)}h`;
  return `${Math.round(s / 86400)}d`;
}

export default function Settings({ pusherKey, cluster }: { pusherKey?: string; cluster?: string }) {
  const [status, setStatus] = useState<ControlStatus | null>(null);
  const [lastAt, setLastAt] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const [conn, setConn] = useState<"connecting" | "subscribed" | "denied" | "error">("connecting");
  const [confirm, setConfirm] = useState<{ service: Service; action: Action } | null>(null);
  const [sent, setSent] = useState<{ id: string; service: Service; action: Action; at: number } | null>(null);
  const [results, setResults] = useState<Partial<Record<Service, ControlResult & { at: number }>>>({});
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!pusherKey || !cluster) return;
    const pusher = new Pusher(pusherKey, { cluster, channelAuthorization: { endpoint: "/api/pusher/auth", transport: "ajax" } });
    const ch = pusher.subscribe(CHANNEL);
    ch.bind("pusher:subscription_succeeded", () => setConn("subscribed"));
    ch.bind("pusher:subscription_error", (e: { status?: number }) => setConn(e?.status === 403 ? "denied" : "error"));
    ch.bind("status", (data: unknown) => {
      setStatus((typeof data === "string" ? JSON.parse(data) : data) as ControlStatus);
      setLastAt(Date.now());
    });
    ch.bind("result", (data: unknown) => {
      const r = (typeof data === "string" ? JSON.parse(data) : data) as ControlResult;
      setResults((m) => ({ ...m, [r.service]: { ...r, at: Date.now() } }));
      setSent((s) => (s?.id === r.id ? null : s));
    });
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      clearInterval(tick);
      pusher.unsubscribe(CHANNEL);
      pusher.disconnect();
    };
  }, [pusherKey, cluster]);

  const online = lastAt > 0 && now - lastAt < OFFLINE_MS;
  // a press waits for the laptop: until its result, or 3 minutes at most
  const pending = sent && now - sent.at < 180_000 ? sent : null;
  const busy = pending || (online && status?.busy) ? true : false;
  const canPress = online && !!status?.ready && !busy;

  const send = async (service: Service, action: Action) => {
    setConfirm(null);
    setError(null);
    try {
      const r = await fetch("/api/control", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ service, action }) });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error ?? `HTTP ${r.status}`);
      setSent({ id: j.id, service, action, at: now }); // the page clock (1 s) is enough for a 3-minute wait
    } catch (e) {
      setError(`Couldn't send that: ${(e as Error).message}`);
    }
  };

  const laptop = !pusherKey || !cluster
    ? "PUSHER NOT CONFIGURED"
    : conn === "denied"
      ? "NOT ALLOWED"
      : !lastAt
        ? "WAITING FOR THE LAPTOP"
        : !online
          ? `LAPTOP OFFLINE · LAST SEEN ${ago(now - lastAt).toUpperCase()} AGO`
          : !status?.ready
            ? "LAPTOP ONLINE · CONTROLS NOT SET UP"
            : "LAPTOP ONLINE";

  return (
    <FadeIn>
      <PageHeader
        title="Settings"
        keyBlock={online ? "Online" : "Off"}
        meta={
          <>
            {laptop}
            <br />
            START, STOP AND RESTART THE LAPTOP&apos;S SERVICES
          </>
        }
      />
      <div className="mt-6 px-3 @3xl/main:px-6">
        {online && status && !status.ready && (
          <div className="mb-6">
            <Frame title="Controls aren't set up on the laptop">
              The laptop is sending status, but it has no <code className="data">BRAIN_URL</code> or{" "}
              <code className="data">BRAIN_INGEST_SECRET</code> in <code className="data">.env.local</code>, so it can&apos;t fetch button
              presses. Add both, then restart the probe (<code className="data">pipo-probe.ps1 -Stop</code>, then{" "}
              <code className="data">pipo-probe.ps1</code>).
            </Frame>
          </div>
        )}
        {error && <p className="mb-4 text-[13px] text-destructive">{error}</p>}

        <div role="table" aria-label="Laptop services" className="border-t border-rule">
          {ROWS.map((row) => {
            const s = row.id === "stack" ? null : status?.services[row.id];
            const running = row.id === "stack" ? !!status && Object.values(status.services).every((x) => x.running) : !!s?.running;
            const some = row.id === "stack" && !!status && Object.values(status.services).some((x) => x.running);
            const working =
              (pending?.service === row.id && pending) || (online && status?.busy?.service === row.id ? status.busy : null);
            const res = results[row.id];
            const state = !online
              ? "Unknown"
              : working
                ? `${working.action === "stop" ? "Stopping" : working.action === "start" ? "Starting" : "Restarting"}…`
                : row.id === "stack"
                  ? running
                    ? "All running"
                    : some
                      ? "Partly running"
                      : "Stopped"
                  : running
                    ? s?.healthy
                      ? "Running"
                      : "Running · not answering yet"
                    : "Stopped";
            const dot = !online
              ? "bg-[var(--holo-dim)]"
              : working
                ? "animate-pulse bg-[var(--holo-1)]"
                : running && (row.id === "stack" || s?.healthy)
                  ? "bg-[var(--holo-1)]"
                  : running || some
                    ? "bg-[var(--holo-2)]"
                    : "bg-destructive";
            return (
              <div role="row" key={row.id} className="border-b border-rule py-4">
                <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
                  <div className="min-w-0 flex-1 basis-64">
                    <div className="text-[15px] font-semibold tracking-[-0.01em]">{row.name}</div>
                    <p className="mt-1 text-[13px] leading-5 text-muted-foreground">{row.what}</p>
                  </div>
                  <div role="cell" className="data flex min-w-44 flex-col gap-1 text-[11px] tracking-[0.1em] text-muted-foreground uppercase">
                    <span className="inline-flex items-center gap-2 text-foreground">
                      <span aria-hidden className={`size-[7px] rounded-full ${dot}`} />
                      {state}
                    </span>
                    {online && s?.running && (
                      <span>
                        PID {s.pid ?? "—"}
                        {s.since ? ` · UP ${ago(now - s.since * 1000)}` : ""}
                      </span>
                    )}
                  </div>
                  <div role="cell" className="flex gap-2">
                    {ACTIONS.map((a) => (
                      <button
                        key={a}
                        type="button"
                        disabled={!canPress}
                        onClick={() => setConfirm({ service: row.id, action: a })}
                        className={`data h-8 border px-3 text-[12px] uppercase transition-colors duration-[120ms] disabled:cursor-not-allowed disabled:opacity-40 ${
                          a === "stop" ? "border-destructive/60 text-destructive hover:bg-destructive/10" : "border-rule hover:bg-tile"
                        }`}
                      >
                        {a === "start" ? (row.id === "stack" ? "Start all" : "Start") : a === "stop" ? (row.id === "stack" ? "Stop all" : "Stop") : "Restart"}
                      </button>
                    ))}
                  </div>
                </div>

                {confirm?.service === row.id && (
                  <div role="alertdialog" aria-label={`Confirm ${confirm.action}`} className="mt-3 flex flex-wrap items-center gap-3 border border-rule bg-tile px-3 py-2">
                    <span className="flex-1 text-[13px]">{row.warn[confirm.action]}</span>
                    <button
                      type="button"
                      autoFocus
                      onClick={() => send(row.id, confirm.action)}
                      className={`data h-8 px-3 text-[12px] uppercase ${confirm.action === "stop" ? "bg-destructive text-background" : "inverted"}`}
                    >
                      Yes, {confirm.action}
                    </button>
                    <button type="button" onClick={() => setConfirm(null)} className="data h-8 border border-rule px-3 text-[12px] uppercase">
                      Cancel
                    </button>
                  </div>
                )}

                {res && (
                  <div className={`data mt-3 text-[11px] leading-5 ${res.ok ? "text-muted-foreground" : "text-destructive"}`}>
                    <span className="uppercase">
                      {res.action} {res.ok ? "done" : "failed"} in {(res.ms / 1000).toFixed(1)} s · {ago(now - res.at)} ago
                    </span>
                    {res.tail.map((l, i) => (
                      <div key={i} className="truncate">
                        {l}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>

        <p className="mt-6 max-w-2xl text-[13px] leading-6 text-muted-foreground">
          The laptop opens no port. While this page is open, it checks here every 2 seconds for a button press, signed with your secret, and
          runs only these twelve commands. With the page closed it checks nothing. The probe that runs them is never stopped from here, so you
          can always start things again.
        </p>
      </div>
    </FadeIn>
  );
}
