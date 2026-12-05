# Experiment 1: SSD expert prefetcher

**Status:** done; **no speed-up**, not enabled. It's kept for its tools and as the baseline for [`../05-expert-preread/`](../05-expert-preread/README.md).

**Question:** can reading the next layer's experts from the SSD ahead of time make Pipopiler's SSD-streamed models faster?

## What it does

- Finds where llama-server has the GGUF mapped and polls its working set with `QueryWorkingSetEx` to see which expert layer it's on. During a prompt pass this "frontier" is clearly visible, moving ~1 layer every 1.5–2 s.
- Calls `PrefetchVirtualMemory` on the next layer(s) through its own mapping of the same file, so the pages are shared with llama-server.

## What it found

It tracks the frontier and issues the prefetches correctly (`--debug` logs each one). But A/B runs (`ab_test.ps1`) showed **no speed-up**: ~35–39 prompt tok/s with depth 0, 1 or 2.

**Why it can't help:**
- **Prompt pass:** one 432 MiB layer per ~1.7 s is ~250 MB/s, a fraction of the SSD's measured 1.2–1.4 GB/s. The pass is CPU-compute-bound, so hiding read latency gains nothing.
- **Generation:** each token touches only 8 of 256 experts per layer, chosen by the router at run time. An outside process can't see those choices, so whole-layer prefetching would only waste RAM. That's the gap the [expert pre-read](../05-expert-preread/README.md) idea targets from inside llama.cpp.

## Files

| File | Purpose |
|---|---|
| `gguf_layout.py` | GGUF tensor map (offsets and sizes per expert tensor) |
| `winmem.py` | Windows memory APIs via ctypes (`QueryWorkingSetEx`, `PrefetchVirtualMemory`) |
| `probe_speed.py` | page-fault vs prefetch read throughput |
| `probe_position.py` | live layer-residency bar for a running server |
| `naive_reader.py` | plain sequential-read baseline |
| `prefetcher.py` | the prefetcher (`--model <gguf> --pid-file <server.pid> [--depth 1]`) |
| `ab_test.ps1` | A/B prompt-pass benchmark with and without the prefetcher (uses `Pipopiler/scripts`) |

Run Python with `-I` (isolated mode).
