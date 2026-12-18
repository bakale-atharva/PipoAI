// Data-voice formatting (DESIGN.md 7): short uppercase mono dates, zero-padded counts.
const DAY = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short" });

export const shortDate = (d: Date | string) => DAY.format(typeof d === "string" ? new Date(d) : d).toUpperCase();
export const pad2 = (n: number) => String(n).padStart(2, "0");
export const mb = (n: number | null | undefined) =>
  n == null ? "—" : n >= 1024 ? `${(n / 1024).toFixed(1)} GB` : `${Math.round(n)} MB`;

/** Short elapsed time for a duration in ms: 12s, 3m, 2h, 4d. */
export function ago(ms: number) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 90) return `${s}s`;
  if (s < 5400) return `${Math.round(s / 60)}m`;
  if (s < 172800) return `${Math.round(s / 3600)}h`;
  return `${Math.round(s / 86400)}d`;
}

/** Files per day for the last `days` days, oldest first, from vault-file -> YYYY-MM-DD. */
export function perDay(fileDates: Record<string, string>, days: number, now = new Date()) {
  const counts = new Array(days).fill(0);
  const end = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  for (const d of Object.values(fileDates)) {
    const t = Date.parse(`${d.slice(0, 10)}T00:00:00Z`);
    if (Number.isNaN(t)) continue;
    const ago = Math.round((end - t) / 86400000);
    if (ago >= 0 && ago < days) counts[days - 1 - ago]++;
  }
  return counts;
}

/** Vault top folder -> node kind. */
export function kindOf(sourceFile?: string): "max" | "conversations" | "skills" {
  const top = (sourceFile ?? "").replace(/\\/g, "/").split("/")[0];
  if (top === "conversations") return "conversations";
  if (top === "skills" || top === "hermes") return "skills";
  return "max";
}
