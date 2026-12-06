"""Benchmark the brain's MCP server the way max uses it: start it over stdio, list its tools
(and their prompt cost), then time typical lookups.

Usage (with the graphify tool's Python, which has the mcp package):
    <uv tool dir>/graphifyy/Scripts/python.exe mcp_bench.py [--graph PATH] [--budget 1200] [--cmd EXE ...]
"""
import argparse
import asyncio
import json
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

QUESTIONS = [
    "what does Atharva use max for",
    "which models run on the laptop",
    "how should max do a web search",
    "what is the product roadmap",
    "Discord channel",
    "PowerShell HTTP requests",
    "what did max dream about",
    "max identity and persona",
    "Pipopiler",
    "what rules does max follow in the workspace",
]


async def main(a):
    params = StdioServerParameters(command=a.cmd[0], args=a.cmd[1:])
    t0 = time.perf_counter()
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            t_init = time.perf_counter() - t0
            tools = (await s.list_tools()).tools
            print(f"server ready in {t_init:.2f}s, {len(tools)} tools")
            for t in tools:
                spec = json.dumps({"name": t.name, "description": t.description, "parameters": getattr(t, "input_schema", None) or getattr(t, "inputSchema", None)})
                print(f"  {t.name:16} ~{len(spec) // 4:4} tokens")
            tool = a.tool
            times = []
            for q in QUESTIONS:
                t1 = time.perf_counter()
                res = await s.call_tool(tool, {"question": q, "token_budget": a.budget})
                dt = time.perf_counter() - t1
                times.append(dt)
                text = "".join(getattr(c, "text", "") for c in res.content)
                first = text.splitlines()[0][:110] if text else "(empty)"
                print(f"  {dt * 1000:6.0f} ms  ~{len(text) // 4:5} tok  {q!r}: {first}")
            times.sort()
            print(f"lookups: median {times[len(times) // 2] * 1000:.0f} ms, max {times[-1] * 1000:.0f} ms")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", default=str(Path.home() / ".pipoai-brain" / "graphify-out" / "graph.json"))
    ap.add_argument("--budget", type=int, default=1200)
    ap.add_argument("--tool", default="query_graph")
    ap.add_argument("--cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    if not a.cmd:
        a.cmd = [str(Path.home() / ".local" / "bin" / "graphify-mcp.exe"), a.graph]
    asyncio.run(main(a))
