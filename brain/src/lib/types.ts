// Shapes shared by the ingest route, the pages and the laptop's upload.py / pipo_probe.py.

export type GraphNode = {
  id: string;
  label: string;
  source_file?: string;
  community?: number;
  community_name?: string;
  file_type?: string;
};

export type GraphLink = {
  source: string;
  target: string;
  relation?: string;
  confidence?: string;
  confidence_score?: number;
};

/** What upload.py sends and the store keeps (graph.json from Graphify, trimmed). */
export type BrainGraph = {
  nodes: GraphNode[];
  links: GraphLink[];
  /** vault file -> date from its frontmatter (YYYY-MM-DD), for the date filter */
  file_dates: Record<string, string>;
};

export type BrainSummary = {
  uploaded_at: string; // ISO
  built_at: string; // the build's stamp
  tier: string; // fast | hard
  nodes: number;
  links: number;
  communities: number;
  report: string; // the build report (markdown), capped
};

/** One frame from pipo_probe.py (see apps/brain/agent/pipo_probe.py). */
export type ProbeFrame = {
  v: number;
  t: number;
  seq: number;
  note: string;
  router: boolean;
  sys: {
    ram_total_mb: number;
    ram_used_mb: number;
    standby_mb: number;
    vram_total_mb: number | null;
    vram_used_mb: number;
    disk_read_mbs: number;
  };
  llm: {
    slots: { id: number; busy: boolean; phase?: string; n_decoded?: number }[];
    gen_tps: number;
    totals: { gen?: number; prompt?: number; avg_gen_tps?: number | null; avg_prompt_tps?: number | null };
  };
  model: null | {
    id: string;
    tier: string | null;
    arch: string;
    file: string;
    n_layers: number;
    n_expert: number;
    n_expert_used: number;
    kind: "moe" | "dense";
  };
  proc?: { pid: number; ws_mb: number; gpu_dedicated_mb: number; gpu_shared_mb: number; demoted: boolean };
  grid?: { enc: "nib4-zlib-b64"; rows: number; cols: number; data: string };
  resident?: { expert_mb: number; expert_total_mb: number };
  layers?: number[];
  // Expert trace (Phase C2): only for MoE models while the trace is fresh. See .plans/BRAINVIEW.md Part 2.
  topk?: number;
  /** 2 bits per cell, levels 0-3 = how often each (layer, expert) was picked lately. */
  heat?: { enc: "bit2-zlib-b64"; rows: number; cols: number; levels: number[]; half_life_s: number; data: string };
  /** Exact picks of the last single-token steps: [id, start ms rel. to t, ms across all layers, base64 rows x topk ids]. */
  recent?: { id_bytes: 1 | 2; tokens: [number, number, number, string][] };
  /**
   * Activity. From the MoE trace when it's fresh (with topk/heat/recent); otherwise from the probe's
   * router: the work done since the previous frame (gen_n tokens generated, prompt_n prompt tokens
   * read), so a reply shorter than a frame still shows. last_ms is null before any work was seen.
   */
  act?: { tps: number; phase: "gen" | "reading" | "idle"; last_ms: number | null; gen_n?: number; prompt_n?: number; busy_ms?: number };
  /** The LiteLLM gateway's calls (CORE-137): what runs now and the last few finished. Missing from an older probe. */
  cloud?: CloudInfo;
};

/** A cloud (gateway) call still running. `since` is epoch ms. */
export type CloudLive = { group: string; model: string; provider: string; local: boolean; who: string; since: number };

/** A finished gateway call. `t` is epoch ms when it ended; ms, ttft_ms and out may be null; err is a class + status, never a message. */
export type CloudCall = {
  group: string;
  model: string;
  provider: string;
  local: boolean;
  who: string;
  t: number;
  ok: boolean;
  ms: number | null;
  ttft_ms: number | null;
  out: number | null;
  err: string | null;
};

/** agent: max's configured model ref from OpenClaw (e.g. "gateway/nemotron"); absent from older probes. */
export type CloudInfo = { up: boolean; agent?: string | null; live: CloudLive[]; recent: CloudCall[] };

/**
 * One memory lookup by max, from pipo_probe.py on channel private-pipo-memory, event "recall".
 * File and section of each note returned; never the question. today = lookups since midnight.
 */
export type RecallEvent = { t: number; ms: number; hits: { file: string; section: string }[]; today?: number };

// ---- Settings: laptop service controls (see api/control and pipo_probe.py class Control)
export const SERVICES = ["openclaw", "hermes", "pipopiler", "stack"] as const;
export const ACTIONS = ["start", "stop", "restart"] as const;
export type Service = (typeof SERVICES)[number];
export type Action = (typeof ACTIONS)[number];
/** A button press, waiting in the store for the laptop to fetch. Expires after 60 s. */
export type ControlCommand = { id: string; service: Service; action: Action; at: number };
/** From the laptop every 3 s while Settings is open (channel private-pipo-control, event "status"). */
export type ControlStatus = {
  t: number;
  ready: boolean; // false: the laptop has no BRAIN_URL / secret, so buttons can't reach it
  busy: { id: string; service: Service; action: Action; since: number } | null;
  services: Record<Exclude<Service, "stack">, { running: boolean; healthy: boolean; pid: number | null; since: number | null }>;
};
/** From the laptop when a command finishes (event "result"). */
export type ControlResult = { id: string; service: Service; action: Action; ok: boolean; ms: number; tail: string[] };

/** One generated token's path through the helpers, decoded from ProbeFrame.recent. */
export type TracedToken = {
  id: number;
  startMs: number; // relative to the frame's t (negative)
  crossMs: number;
  picks: Uint8Array | Uint16Array; // rows x topk expert ids, layer-major; 0xFF / 0xFFFF = none
};
