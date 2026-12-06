import type { ProbeFrame, TracedToken } from "./types";

const b64bytes = (s: string) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));

async function inflate(data: string): Promise<Uint8Array> {
  const stream = new Blob([b64bytes(data)]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

/** Decode the trace's heat grid: base64 -> zlib -> 2 bits per cell (first cell in the high bits), values 0..3. */
export async function decodeHeat(heat: NonNullable<ProbeFrame["heat"]>): Promise<Uint8Array> {
  const packed = await inflate(heat.data);
  const n = heat.rows * heat.cols;
  const cells = new Uint8Array(n);
  for (let i = 0; i < n; i++) cells[i] = ((packed[i >> 2] ?? 0) >> (6 - 2 * (i & 3))) & 3;
  return cells;
}

/** Decode the trace's recent token paths (synchronous: no compression). */
export function decodeRecent(recent: NonNullable<ProbeFrame["recent"]>): TracedToken[] {
  return recent.tokens.map(([id, startMs, crossMs, b64]) => {
    const raw = b64bytes(b64);
    const picks = recent.id_bytes === 2 ? new Uint16Array(raw.buffer, raw.byteOffset, raw.byteLength >> 1) : raw;
    return { id, startMs, crossMs, picks };
  });
}

/** Decode the probe's grid: base64 -> zlib -> 4 bits per cell (high nibble first), values 0..15. */
export async function decodeGrid(grid: NonNullable<ProbeFrame["grid"]>): Promise<Uint8Array> {
  const packed = await inflate(grid.data);
  const n = grid.rows * grid.cols;
  const cells = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    const b = packed[i >> 1] ?? 0;
    cells[i] = i & 1 ? b & 0x0f : b >> 4;
  }
  return cells;
}

export const SLOT_NAMES: Record<string, string[]> = {
  fast: ["max", "Hermes"],
  default: ["max"],
};
