import { verifySigned } from "@/lib/hmac";
import { putJson } from "@/lib/store";
import type { BrainGraph, BrainSummary } from "@/lib/types";

// The laptop's upload.py posts the memory graph here after each brain build. There is no Clerk
// session on that side, so this route is public in proxy.ts and authenticates with an HMAC:
//   X-Brain-Timestamp: unix seconds (must be within 5 minutes)
//   X-Brain-Signature: sha256=<hex HMAC-SHA256(BRAIN_INGEST_SECRET, "<timestamp>.<raw body>")>
const MAX_BYTES = 4 * 1024 * 1024; // Vercel functions accept ~4.5 MB bodies
const verify = (raw: string, ts: string | null, sig: string | null) => verifySigned("", raw, ts, sig);

export async function POST(req: Request) {
  const len = Number(req.headers.get("content-length") ?? 0);
  if (len > MAX_BYTES) return Response.json({ error: "too large" }, { status: 413 });
  const raw = await req.text();
  if (raw.length > MAX_BYTES) return Response.json({ error: "too large" }, { status: 413 });
  if (!verify(raw, req.headers.get("x-brain-timestamp"), req.headers.get("x-brain-signature"))) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }

  let body: { graph?: BrainGraph; summary?: Omit<BrainSummary, "uploaded_at"> };
  try {
    body = JSON.parse(raw);
  } catch {
    return Response.json({ error: "bad json" }, { status: 400 });
  }
  const g = body.graph;
  if (!g || !Array.isArray(g.nodes) || !Array.isArray(g.links)) {
    return Response.json({ error: "graph.nodes and graph.links are required" }, { status: 400 });
  }
  const graph: BrainGraph = { nodes: g.nodes, links: g.links, file_dates: g.file_dates ?? {} };
  const s = body.summary;
  const summary: BrainSummary = {
    uploaded_at: new Date().toISOString(),
    built_at: String(s?.built_at ?? ""),
    tier: String(s?.tier ?? ""),
    nodes: graph.nodes.length,
    links: graph.links.length,
    communities: new Set(graph.nodes.map((n) => n.community).filter((c) => c != null)).size,
    report: String(s?.report ?? "").slice(0, 20000),
  };
  try {
    await putJson("graph.json", graph);
    await putJson("summary.json", summary);
  } catch (e) {
    // the caller is already authenticated; Blob's messages name the problem, never the token
    return Response.json({ error: `store: ${(e as Error).message}`.slice(0, 300) }, { status: 500 });
  }
  return Response.json({ ok: true, nodes: summary.nodes, links: summary.links });
}
