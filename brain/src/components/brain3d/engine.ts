/**
 * The live-data side of the brain view, independent of what it is drawn as: it turns probe frames
 * into per-neuron values (residency, heat, firing) and the arcs of each token's path, once a frame.
 * A neuron is one helper (MoE expert) or one weight group (dense), at layout.positions.
 *
 * Firing: traced tokens are replayed BUFFER_MS behind live (tokens arrive in frames up to ~1.3 s
 * after they happened; ids dedupe tokens that are in two frames). Each token's picks flare layer by
 * layer from the core outwards, and each pick links to the nearest pick of the next layer.
 * Without the trace: one sweep per generated token, replayed BUFFER_MS behind live from each
 * frame's count of the work done since the last frame (`genN`), so a reply shorter than a frame
 * still shows; reading a prompt sweeps steadily. Dense: the whole layer fires, which is true for a
 * dense model; MoE: only resident neurons glow, as "this layer is computing".
 */

export type Layout = {
  L: number;
  counts: number[]; // neurons per layer
  start: number[]; // first neuron index of each layer
  positions: Float32Array; // xyz per neuron
};

export type EngineData = {
  moe: boolean;
  resident: Uint8Array | null; // MoE: residency 0..15 per (layer, expert)
  layerMb: number[] | null; // dense: weight per layer
  heat: Uint8Array | null; // MoE + trace: 0..3 per (layer, expert)
  demotedShare: number; // dense: share drawn as demoted (shared RAM)
  traced: boolean;
  genTps: number;
  phase: "gen" | "reading" | "idle";
  genN: number; // tokens generated since the previous frame (probe act.gen_n)
  promptN: number; // prompt tokens read since the previous frame
};

export type TokenIn = { id: number; startMs: number; crossMs: number; picks: Uint8Array | Uint16Array };
type Live = { at: number; vis: number; layerPicks: number[][]; arcs: [number, number, number][]; lastLayer: number }; // arc: [layer, from, to]

/** Extra per-frame output for effects and the HUD. Arrays are reused; read them before the next step. */
export type StepOut = {
  events: number[]; // helpers that started firing this frame
  heads: Float32Array; // xyz of the travelling head on each growing path segment
  nHeads: number;
  fronts: number[]; // layer front (0..L) of every token in flight
  front: number; // newest token's current layer, -1 when none
  strip: number[][] | null; // newest token's picks per layer
};

export const FIRE_MS = 360;
const ARC_MS = 520;
const MAX_LIVE = 14;
const BUFFER_MS = 1400;
const ATTACK_MS = 60;
const SWEEP_MS = 700; // untraced sweep: core to outer layer
const MAX_SWEEPS_PER_FRAME = 24;

function hashUnit(i: number) {
  let h = Math.imul(i + 0x9e3779b9, 0x85ebca6b);
  h ^= h >>> 13;
  h = Math.imul(h, 0xc2b2ae35);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

export class Engine {
  readonly n: number;
  readonly resShown: Float32Array;
  readonly heatShown: Float32Array;
  readonly fire: Float32Array;
  readonly demoted: Float32Array;
  private resTarget: Float32Array;
  private heatTarget: Float32Array;
  private live: Live[] = [];
  private lastId = -1;
  private waves: number[] = []; // start times of untraced sweeps (performance.now ms), in order
  private spawn = 0;
  private readFrom = 0; // untraced: sweep steadily for prompt reading in [readFrom, readUntil)
  private readUntil = 0;
  private data: EngineData | null = null;
  private strip: number[][] = []; // untraced HUD strip, reused
  private readonly one = [0];
  private readonly none: number[] = [];

  constructor(readonly layout: Layout) {
    this.n = layout.positions.length / 3;
    this.resShown = new Float32Array(this.n);
    this.heatShown = new Float32Array(this.n);
    this.fire = new Float32Array(this.n);
    this.demoted = new Float32Array(this.n);
    this.resTarget = new Float32Array(this.n);
    this.heatTarget = new Float32Array(this.n);
  }

  layerOf(i: number) {
    const s = this.layout.start;
    let lo = 0, hi = this.layout.L - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (s[mid] <= i) lo = mid;
      else hi = mid - 1;
    }
    return lo;
  }

  setData(d: EngineData, reduced: boolean) {
    this.data = d;
    const { L, start, counts } = this.layout;
    const t = this.resTarget;
    if (d.moe && d.resident) for (let i = 0; i < this.n; i++) t[i] = (d.resident[i] ?? 0) / 15;
    else {
      const max = Math.max(1, ...(d.layerMb ?? [1]));
      for (let l = 0; l < L; l++) t.fill(0.45 + 0.55 * ((d.layerMb?.[l] ?? max) / max), start[l], start[l] + counts[l]);
    }
    for (let i = 0; i < this.n; i++) {
      this.heatTarget[i] = d.heat ? (d.heat[i] ?? 0) / 3 : 0;
      this.demoted[i] = !d.moe && hashUnit(i) < d.demotedShare ? 1 : 0;
    }
    if (reduced) {
      this.resShown.set(t);
      this.heatShown.set(this.heatTarget);
    }
    // untraced: replay this frame's work, spread over the next second, BUFFER_MS behind live
    if (!d.traced && !reduced) {
      const at = performance.now() + BUFFER_MS;
      const n = Math.min(MAX_SWEEPS_PER_FRAME, d.genN);
      for (let k = 0; k < n; k++) this.waves.push(at + (k * 1000) / n);
      if (d.promptN > 0 || d.phase === "reading") {
        if (this.readUntil < at) this.readFrom = at; // a new stretch of reading; otherwise extend it
        this.readUntil = at + 1000;
      }
    }
  }

  /** Queue traced tokens; `arrival` = performance.now() when their frame came. */
  addTokens(tokens: TokenIn[], topk: number, arrival: number) {
    const { L, start, counts, positions: P } = this.layout;
    for (const t of tokens) {
      if (t.id <= this.lastId) continue;
      this.lastId = t.id;
      const layerPicks: number[][] = [];
      for (let l = 0; l < L; l++) {
        const row: number[] = [];
        for (let k = 0; k < topk; k++) {
          const e = t.picks[l * topk + k];
          if (e !== undefined && e !== 0xff && e !== 0xffff && e < counts[l]) row.push(start[l] + e);
        }
        layerPicks.push(row);
      }
      const arcs: [number, number, number][] = [];
      for (let l = 0; l < L - 1; l++) {
        const nx = layerPicks[l + 1];
        if (!nx.length) continue;
        for (const a of layerPicks[l]) {
          let best = nx[0], bd = Infinity;
          for (const b of nx) {
            const d = (P[3 * a] - P[3 * b]) ** 2 + (P[3 * a + 1] - P[3 * b + 1]) ** 2 + (P[3 * a + 2] - P[3 * b + 2]) ** 2;
            if (d < bd) {
              bd = d;
              best = b;
            }
          }
          arcs.push([l, a, best]);
        }
      }
      this.live.push({ at: arrival + t.startMs + BUFFER_MS, vis: Math.min(900, Math.max(380, t.crossMs * 2.5)), layerPicks, arcs, lastLayer: -1 });
    }
    if (this.live.length > MAX_LIVE) this.live.splice(0, this.live.length - MAX_LIVE);
  }

  /** Picks of the tokens on screen that include neuron i. */
  firedCount(i: number) {
    const l = this.layerOf(i);
    let c = 0;
    for (const t of this.live) if (t.layerPicks[l]?.includes(i)) c++;
    return c;
  }

  /**
   * Advance to `now`. Writes arc segments (2 points each, xyz) and per-point alpha into the given
   * buffers. Returns whether anything is still moving, and the number of segments written.
   */
  step(now: number, dt: number, reduced: boolean, arcPos: Float32Array, arcA: Float32Array, out?: StepOut): { active: boolean; arcs: number } {
    const d = this.data;
    const lay = this.layout;
    const P = lay.positions;
    let active = false;
    let seg = 0;
    if (out) {
      out.events.length = 0;
      out.fronts.length = 0;
      out.nHeads = 0;
      out.front = -1;
      out.strip = null;
    }
    if (!d) return { active, arcs: 0 };

    const k = reduced ? 1 : 1 - Math.exp(-dt / 0.07); // ~200 ms ease
    for (let i = 0; i < this.n; i++) {
      const dr = this.resTarget[i] - this.resShown[i];
      const dh = this.heatTarget[i] - this.heatShown[i];
      if (dr * dr + dh * dh > 1e-6) {
        this.resShown[i] += dr * k;
        this.heatShown[i] += dh * k;
        active = true;
      }
    }

    this.fire.fill(0);
    const maxArcs = arcA.length >> 1;
    if (d.traced || this.live.length) {
      if (reduced) {
        const t = this.live[this.live.length - 1]; // still: the latest token's picks, no arcs
        if (t) for (const row of t.layerPicks) for (const i of row) this.fire[i] = 0.8;
        if (t && out) {
          out.front = lay.L - 1;
          out.strip = t.layerPicks;
        }
      } else {
        this.live = this.live.filter((t) => now < t.at + t.vis + Math.max(FIRE_MS, ARC_MS) + 50);
        const maxHeads = out ? out.heads.length / 3 : 0;
        for (const t of this.live) {
          active = true;
          if (now < t.at) continue;
          const front = ((now - t.at) / t.vis) * lay.L;
          if (out) {
            if (front < lay.L + 0.5) out.fronts.push(front);
            out.front = Math.min(lay.L - 1, Math.floor(front)); // the newest started token wins (live is in order)
            out.strip = t.layerPicks;
          }
          for (let l = 0; l < lay.L; l++) {
            const since = now - (t.at + (l / lay.L) * t.vis);
            if (since < 0) break;
            if (l > t.lastLayer) {
              t.lastLayer = l;
              if (out) for (const i of t.layerPicks[l]) out.events.push(i);
            }
            // quick attack, then decay: a flash, not a fade-in
            const f = since < ATTACK_MS ? since / ATTACK_MS : Math.exp(-(since - ATTACK_MS) / (FIRE_MS / 3));
            if (f < 0.01) continue;
            for (const i of t.layerPicks[l]) if (f > this.fire[i]) this.fire[i] = f;
          }
          for (const [l, a, b] of t.arcs) {
            if (seg >= maxArcs) break;
            const p = Math.min(1, front - l);
            if (p <= 0) continue;
            const since = now - (t.at + ((l + 1) / lay.L) * t.vis);
            const alpha = 0.4 * (since > 0 ? Math.exp(-since / (ARC_MS / 3)) : 1);
            if (alpha < 0.02) continue;
            const o = seg * 6;
            arcPos[o] = P[3 * a];
            arcPos[o + 1] = P[3 * a + 1];
            arcPos[o + 2] = P[3 * a + 2];
            arcPos[o + 3] = P[3 * a] + (P[3 * b] - P[3 * a]) * p;
            arcPos[o + 4] = P[3 * a + 1] + (P[3 * b + 1] - P[3 * a + 1]) * p;
            arcPos[o + 5] = P[3 * a + 2] + (P[3 * b + 2] - P[3 * a + 2]) * p;
            arcA[2 * seg] = alpha * 0.5;
            arcA[2 * seg + 1] = alpha;
            seg++;
            if (out && p < 1 && out.nHeads < maxHeads) {
              out.heads.set([arcPos[o + 3], arcPos[o + 4], arcPos[o + 5]], 3 * out.nHeads);
              out.nHeads++;
            }
          }
        }
      }
    } else if (!reduced) {
      // prompt reading: a steady 10 sweeps a second while a replayed reading window is open
      if (now >= this.readFrom && now < this.readUntil) {
        this.spawn += dt * 10;
        while (this.spawn >= 1) {
          this.waves.push(now);
          this.spawn -= 1;
        }
      } else this.spawn = 0;
      this.waves = this.waves.filter((w) => now - w < SWEEP_MS + FIRE_MS);
      if (this.waves.length > 60) this.waves.splice(0, this.waves.length - 60);
      let newest = -1;
      for (const w of this.waves) {
        if (now < w) continue; // queued: replayed later
        const front = ((now - w) / SWEEP_MS) * lay.L;
        if (out && front < lay.L + 0.5) out.fronts.push(front);
        if (newest < 0 || front < newest) newest = front; // the latest-started sweep is the least far out
        for (let l = 0; l < lay.L; l++) {
          const since = now - (w + (l / lay.L) * SWEEP_MS);
          if (since < 0) break;
          const f = (since < ATTACK_MS ? since / ATTACK_MS : Math.exp(-(since - ATTACK_MS) / (FIRE_MS / 3))) * (d.moe ? 0.35 : 0.6);
          if (f < 0.01) continue;
          for (let i = lay.start[l]; i < lay.start[l] + lay.counts[l]; i++) {
            if (d.moe && this.resShown[i] < 0.5) continue;
            if (f > this.fire[i]) this.fire[i] = f;
          }
        }
      }
      if (out && newest >= 0 && newest < lay.L + 0.5) {
        // the HUD: the newest sweep's layer, and a strip with one lit cell per layer it has reached
        out.front = Math.min(lay.L - 1, Math.floor(newest));
        out.strip = this.strip;
        for (let l = 0; l < lay.L; l++) this.strip[l] = l <= newest ? this.one : this.none;
      }
      if (this.waves.length || now < this.readUntil) active = true;
    }
    return { active, arcs: seg };
  }
}
