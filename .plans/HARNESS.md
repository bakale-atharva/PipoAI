# Plan: CORE-138: The PipoAI harness (on the brain site, wired into OpenClaw)

Part D of the CORE-122 plan set (`.plans/REMOTEACCESS.md`, `PIPBRAIN.md`, `DECISION.md`, `HARNESS.md`, `FREEGPUS.md`). Order: A → B → C → D; E any time.

## Ground rules (every part)

1. Work on one branch per part: `feat/remote-access`, `feat/pip-brain`, `feat/decision`,
   `feat/harness`, `research/free-gpus`. Create each from an up-to-date `main`.
2. Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Every PR
   body ends with `🤖 Generated with [Claude Code](https://claude.com/claude-code)`. **Merge only when the
   user says so.**
3. **Never print, log or commit a secret.** That covers `.env.local`, `GATEWAY_MASTER_KEY`,
   `BRAIN_INGEST_SECRET`, `NVIDIA_API_KEY`, `PUSHER_*`, device keys and tokens. Never paste one into
   chat.
4. **Never change any of these** without asking the user:
   - `Pipopiler/scripts/config.ps1`
   - max's `id_slot: 0`
   - `agents.defaults.model`
   - the Discord mention gate
   - Tailscale's port-443 handler
5. **Do not commit** `out/gigs/RESEARCH.md` (the user's).
6. **Website text never reaches a shell.** Run OpenClaw as `[node.exe, openclaw.mjs, ...argv]`; see
   `apps/brain/agent/sched_sync.py`, the function that reads pnpm's shim. Never go through
   `openclaw.ps1` or `cmd`.
7. For `brain/` (Next.js 16.5):
   - Read `brain/AGENTS.md` and the matching guide in `brain/node_modules/next/dist/docs/` before
     writing pages or routes.
   - Run `pnpm typecheck`, `pnpm lint` and `pnpm build` inside `brain/` (pnpm 12: no `-s` flag).
8. From the Bash tool, start the gateway only with `pwsh -File gateway\gateway.ps1`.
9. If a **Pass** check fails, stop. Write what you saw in `PROGRESS.md` (gitignored) and tell the user.
   Never switch to a different design on your own.

---

## Context: the user's brief (2026-12-18)

- **A harness page on the brain site.** Changes made there **propagate straight into OpenClaw.** It's a
  complete harness: MCP servers can be added there and are written into OpenClaw's config, not a
  separate store.
- **Each MCP server gets a Markdown preview file.**
- **A chat with max** in a **separate "harness" session**, so max's Discord and Telegram history stays
  apart. While max works, it shows a **live "thinking" view** like Claude Code's: an animated status,
  the current step, tool calls as cards, and elapsed time.
- **A coding side** like Claude Code: max works inside a project folder and shows file edits and
  command output.
- **Scheduled tasks** live in the harness too, and must stay **fast**.
- **A `files` folder,** where the workspace files live, with a preview of every workspace file.
- **A file explorer** for a path the user types. It looks at that folder only, and only when the user
  presses **Index**; it never indexes the whole device. Search runs inside that index.
- **Opening a file is read-only by default.** A separate **Edit** button makes that one file editable,
  and **Save** writes it.

## Approach

```
browser (brain site, /brain/harness) ──HTTPS + short-lived token──► Tailscale Funnel :10000
        │                                                               │
        │ token from /api/harness/token (Clerk owner check,             ▼
        │ HMAC-signed with BRAIN_INGEST_SECRET, 10 min)       harness_server.mjs  127.0.0.1:4200  (Node, no deps)
        │                                                     ├─ chat/code: OpenClaw gateway WebSocket (127.0.0.1:18789)
        │ offline? MCP edits queue in the site store          │   own session keys; streams text + tool + lifecycle events
        └─ (like the Scheduled page) and apply on reconnect   ├─ MCP: [node, openclaw.mjs, config ...] + files/mcp/<name>.md
                                                              ├─ files: ~/.openclaw/workspace (files/ lives there)
                                                              └─ explorer: index only the path given, on demand
```

**Why this approach is fast:** the browser talks **directly to the laptop** over the Funnel, with
streaming, so there's no 3-second polling hop through Vercel. Vercel only issues the token and holds
queued edits for when the laptop is off. The Scheduled tab reuses the existing CORE-123 page and its
sync unchanged; it's already live every 3 s while open.

**Why Node:** OpenClaw is Node, and Node 26 (installed) has a built-in `WebSocket` client and `node:http`.
So the server needs no npm packages.

## Steps (branch `feat/harness`; Part A must be merged first, for Tailscale and Funnel)

### D0. Spike: how to talk to max with live events (write the answers down before building)

Read these in OpenClaw's package `docs/` folder:
- `gateway/protocol/transport.md`
- `handshake.md`
- `auth.md`
- `rpc-methods.md`
- `rpc-session-control.md`
- `rpc-bootstrap-and-events.md` ("Session message subscriptions" and "Common event families")
- `gateway/openresponses-http-api.md`
- `docs/cli` (for `config set` and the MCP commands)

Then write `.plans/HARNESS-SPIKE.md` answering:
1. How a local client connects to the gateway WebSocket on `127.0.0.1:18789` and authenticates. Which
   token or password it uses, and where it lives in `openclaw.json` (name the key path only; don't copy
   the value).
2. How to **send a message to agent max in a named session** (e.g. `harness:chat`) and **receive the
   stream**: assistant text deltas, tool start/end events with tool name and arguments, lifecycle
   start/end and errors. Give the exact method and event names.
3. How to **stop** a running turn.
4. How to set or override the **model for one session**: Nemotron by default, local fast or code on
   request.
5. Which CLI commands **add, update and remove an MCP server** in `mcp.servers` and whether the gateway
   hot-reloads them (`gateway/configuration/hot-reload.md`). Also how to **list an MCP server's tools**.
6. **Fallback,** if the WebSocket is too hard: `/v1/responses` with `stream: true` and
   `x-openclaw-session-key` gives text only. Tool events would then come from tailing the session
   transcript file. Say where that file lives.

Write a 30-line Node script `apps/harness/spike.mjs` that proves items 1–3: it sends "Reply with just:
pong" in session `harness:spike` and prints the event types it receives. **Pass:** it prints the text
deltas and at least one lifecycle event.

**If item 2 can't be done, stop and ask the user.** Don't invent a protocol.

### D1. Laptop server skeleton: `apps/harness/harness_server.mjs`

- `node:http` server on **127.0.0.1:4200 only**.
- **Every request** needs `Authorization: Bearer <token>`.
  - Token format: `base64url(JSON {exp, nonce}) + "." + hex(HMAC-SHA256(BRAIN_INGEST_SECRET, "harness." + payload))`.
  - Check `exp > now` and compare with `crypto.timingSafeEqual`.
  - `BRAIN_INGEST_SECRET` comes from the environment; the start script loads `.env.local` the same way
    `pipo-probe.ps1` does.
- **CORS:**
  - allow only the brain site's origin (`BRAIN_URL` from `.env.local`) and `http://localhost:3000` for
    dev;
  - answer the `OPTIONS` preflight;
  - allow the `Authorization` and `Content-Type` headers.
- **Body limit** 8 MB. Every JSON error looks like `{error}`.
- **Endpoints** (each phase below adds its own):
  - `GET /health` → `{ok, version, openclaw: up/down}`.
- **Log** one line per request to `apps/harness/logs/harness.log`: time, method, path, status, ms. Never
  bodies or tokens.
- **Start script** `apps/harness/harness.ps1 [-Stop]`: copy `gateway/gateway.ps1`'s hidden-start
  pattern. Add a line to `scripts/start-all.ps1` and `scripts/stop-all.ps1` to start and stop it.
- **Funnel:** extend `gateway/remote.ps1` from Part A with `-HarnessOn` / `-HarnessOff`, which run
  `tailscale funnel --bg --https=10000 http://127.0.0.1:4200` and `tailscale funnel --https=10000 off`.
  Port 443 is never touched.
- **Site:** add the route `brain/src/app/api/harness/token/route.ts`:
  - `GET`, owner only, using `checkOwner()` from `@/lib/owner`;
  - returns `{url: process.env.HARNESS_URL, token}`, with `exp = now + 10 min`;
  - signed with the same HMAC; reuse `@/lib/hmac`, adding a `sign` helper if only `verifySigned`
    exists.
  - `HARNESS_URL` = `https://ideapadgaming3.taila2f5f8.ts.net:10000`, set in Vercel env (Production and
    Preview) by the user or with the Vercel CLI after asking.
- **Pass:**
  - `curl` to the Funnel URL `/health` without a token → 401;
  - with a token from the site → 200;
  - an `Origin` other than the site gets no CORS headers.

### D2. Files tab (workspace) and the Explorer

**Workspace** is `~/.openclaw/workspace`, read from `agents.defaults.workspace` in `openclaw.json`.
Create `files/` inside it if it's missing.

**Server endpoints:**

| Endpoint | Does |
|---|---|
| `GET /fs/tree?root=workspace` | the whole workspace tree (it's small): name, path, size, mtime, dir |
| `POST /fs/index {path}` | Explorer **Index** button: walks **only** that folder (see the limits below), keeps the index in memory and in `~/.pipoai-brain/harness/index/<sha1(path)>.json`, returns `{count, truncated}` |
| `GET /fs/search?path=&q=` | case-insensitive name search inside that index, max 200 results |
| `GET /fs/read?path=` | text up to 1 MB as UTF-8 `{kind:"text", text, mtime}`; images as `{kind:"image", dataUrl}` up to 5 MB; anything else `{kind:"binary", size}` |
| `POST /fs/write {path, text, mtime}` | only when the page sent it from Edit mode. Refuse with 409 if the file's mtime changed since it was read. Before writing, copy the old file to `~/.pipoai-brain/harness/backups/<timestamp>-<name>` |

**Index limits:**
- depth ≤ 8 and ≤ 50,000 entries;
- skip `node_modules`, `.git`, `.venv`, `__pycache__`, `AppData`, `$Recycle.Bin`;
- don't follow links.

**Path safety:** one function `safePath(p)` used by every endpoint.
- Resolve to an absolute real path.
- Refuse **anything** under:
  - `C:\Windows` and `C:\Program Files*`;
  - `~\.ssh` and `~\.pipoai-brain`;
  - any `.env*` file;
  - `~\.openclaw\openclaw.json` (the MCP tab owns that file);
  - `~\AppData`.
- Read and write work only inside the workspace or inside a folder the user has indexed in this
  server's lifetime.

**Site** (`/brain/harness`, Files and Explorer tabs):
- a tree view;
- a preview pane, read-only by default, with a monospace preview for text and an `<img>` for images;
- the **Edit** button turns the preview into a textarea; then **Save** / **Cancel**;
- Explorer: a path input, an **Index** button that shows the count, a search box, then the same
  preview/Edit pane.

**Pass:**
- indexing `D:\PipoAI\docs` finds its files;
- searching `PLAN` lists `docs/plans/*`;
- opening a file is read-only;
- Edit → Save writes the file and creates a backup;
- `/fs/read?path=C:\Windows\win.ini` → 403.

### D3. Chat tab and the thinking view

**Server:**
- `POST /chat/send {session: "chat", text, model?}` → `{runId}`.
- `GET /chat/stream?session=chat` streams Server-Sent Events, translated from the gateway events
  found in D0:
  - `{type:"text", delta}`
  - `{type:"tool", phase:"start"|"end", name, summary}`
  - `{type:"status", phase:"start"|"end"|"error", ms}`
- `POST /chat/stop`.
- `GET /chat/history?session=chat` returns the last 50 messages.
- Session key: `harness:chat`.
- Keep **one** WebSocket to the gateway, with reconnect and backoff.

**Site:**
- Chat UI: messages, an input, a model picker (Nemotron default, local fast, local code; mark code as
  `slow, swaps the local model`) and a Stop button.
- Read the stream with `fetch` plus a `ReadableStream` reader. `EventSource` can't send the
  `Authorization` header.

**The thinking view** (while a turn runs), built with the existing `@/components/motion` and
`SignalFlash`:
- a pulsing core dot;
- a status line that rotates verbs every ~2 s ("Thinking", "Reading", "Searching", "Writing"). It picks
  the verb from the current tool's name (`web__*` → Searching, `fs`/`read` → Reading, …);
- elapsed seconds;
- tool cards that appear as they start, each with a spinner that turns into ✓ or ✗;
- the answer text streams in under the cards.

**Pass:**
- "What's on my schedule today?" shows the status animation, at least one tool card, and a streamed
  answer.
- Stop ends it.
- max's Discord session doesn't show this conversation.

### D4. Code tab (the "like Claude Code" side)

- **Same server endpoints,** with `session: "code:<sha1(folder) first 8 chars>"`.
- **Folder picker:** pick a project folder from the Explorer's indexed folders.
- **First message** of a code session: prefix it with this, so max knows where it works:

  ```
  You are working in the folder <path>. Use your file and shell tools inside it only. Show changes
  as edits.
  ```
- **Tool cards:**
  - file edit/write tool events render as a **diff** (old and new lines, red and green), when the event
    carries both;
  - otherwise they show the file name and a "view file" link to the Files preview;
  - shell tool events show the command and the first 40 lines of output.
- **Default model:** Nemotron. Local code is on request.
- **Pass:** in a scratch folder (`D:\PipoAI\out\harness-test\`, created for the test and gitignored),
  "Create hello.py that prints hello and run it" shows a write card and a shell card with `hello`.

### D5. MCP tab (written straight into OpenClaw) and the Markdown previews

**Server:**
- `GET /mcp`:
  - Lists `mcp.servers` from `openclaw.json`: name, `transport`, `url` or `command`/`args`, and
    `toolFilter`.
  - Never sends `env` values or headers that contain a key, token or secret. Show those as `***`.
- `PUT /mcp/:name {config}`:
  - Validates the name against `^[a-z0-9-]{1,40}$`.
  - Validates the config shape: either `url` with `transport`, or `command` with `args`.
  - Writes it with the OpenClaw CLI command found in D0, run as `[node, openclaw.mjs, ...]`. No
    hand-editing the JSON, and no shell.
  - Then waits for hot reload, or asks the gateway to reload as D0 found.
  - Then writes or refreshes the preview file (below).
- `DELETE /mcp/:name`: removes the server and moves its preview file to `files/mcp/.removed/`.
- `GET /mcp/:name/preview`: returns the Markdown.

**Preview file:** `<workspace>/files/mcp/<name>.md`, created from a template:
- title;
- what it connects to (URL or command);
- transport;
- a **Tools** table (name, one-line description), filled from the tool list D0 found;
- a free-text **Notes** section that the user can edit like any workspace file (D2).

**Site:**
- a list of servers with an **Add server** form (name, URL or command plus args, transport) and an
  Edit/Delete per row;
- clicking a server renders its `.md` preview, using the existing Markdown renderer if the site has
  one, else a small safe renderer with **no raw HTML**.

**Offline queue:** if the laptop doesn't answer (`/health` fails), MCP edits go to a new site route
`brain/src/app/api/harness/ops/route.ts`.
- **POST** (owner only) appends a pending op to the store (`@/lib/store`, file `harness-ops.json`).
- **GET** (HMAC-signed, domain `harness.`, like `api/control`) hands out the pending ops.
- **DELETE** with ids, signed, acknowledges them.
- `harness_server.mjs` pulls them at start and every 60 s, applies them in order, then acknowledges.
- The page shows a "Queued: applies when the laptop is back" badge, like the Scheduled page.

**Pass:**
- Adding a test server (e.g. Context7's public URL under the name `context7-test`) appears in
  `openclaw.json` → `mcp.servers` and in `files/mcp/context7-test.md`, with its tools listed.
- max can use it in the harness chat.
- Deleting it removes it.
- With the harness server stopped, an add is queued and applies within 60 s of starting it again.

### D6. The Scheduled tab and page assembly

1. **`/brain/harness` page:** `brain/src/app/brain/harness/page.tsx` with the same owner gate as the
   other brain pages. Tabs: **Chat · Code · Files · Explorer · MCP · Scheduled**. Put the tab state in
   the URL (`?tab=`).
2. **Scheduled tab:** render the existing `Scheduled` component from
   `brain/src/app/brain/scheduled/Scheduled.tsx`, with the same props as its page. **Don't change its
   sync path;** it's already the fast path. Keep `/brain/scheduled` working too.
3. **Navigation:** add "Harness" to the site navigation in `Shell.tsx` and the `CommandPalette`.
4. **Laptop-offline banner:** the page fetches the token, then `/health`. If that fails, show
   `Laptop offline: chat and files need it; MCP edits will queue.`
5. **Pass:**
   - typecheck, lint and build;
   - every tab works on the Vercel preview, from the laptop **and from the phone**, since it goes over
     the public Funnel;
   - the Scheduled tab shows the same jobs as `/brain/scheduled`, and a reorder there takes effect as
     fast as on the old page.

### D7. Docs and ship

- `apps/harness/README.md`: what runs where, the Funnel port, the token, and the safety rules.
- Update PROGRESS.md.
- One PR. The user tests it, then merges.

**Critical files:**
- **New:**
  - `apps/harness/{harness_server.mjs, harness.ps1, spike.mjs, README.md}`
  - `brain/src/app/brain/harness/*`
  - `brain/src/app/api/harness/{token,ops}/route.ts`
  - `.plans/HARNESS-SPIKE.md`
- **Edit:**
  - `gateway/remote.ps1`
  - `scripts/start-all.ps1`, `scripts/stop-all.ps1`
  - `brain/src/components/Shell.tsx`, `CommandPalette.tsx`
  - `brain/src/lib/hmac.ts`
- **Reuse:**
  - `checkOwner` (`@/lib/owner`), `getJson`/`putJson` (`@/lib/store`), `verifySigned` (`@/lib/hmac`)
  - the `api/control` route's signed-GET pattern
  - `Scheduled.tsx`
  - `@/components/motion`, `PageHeader`, `Frame`
  - `sched_sync.py`'s `[node, openclaw.mjs]` shim reader, ported to Node

**Known limits:**
- the laptop must be on for chat, files and the explorer;
- the token lasts 10 minutes, and the page refreshes it on its own;
- the Explorer only knows folders you've pressed Index on since the server started.
