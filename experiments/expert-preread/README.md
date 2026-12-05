# Experiment: router-aware expert pre-read (planned)

**Status:** not started. Being designed (brainstorm in progress). Plan: [`docs/plans/ROUTER.md`](../../docs/plans/ROUTER.md), step 7.

**Idea (from kimi-k3-in-c):** once llama.cpp's MoE router has picked the top-k experts for a layer, read exactly those experts' slices from the SSD in parallel (`PrefetchVirtualMemory`, high queue depth), instead of letting Windows page them in on demand in small chunks. The [outside prefetcher](../prefetcher/README.md) couldn't see the router's choices, which is probably why it gave no gain.

**Before building anything:**
- Measure how much of reply time is spent waiting on page faults. If generation isn't I/O-bound, stop.
- A fair A/B: repeated runs, a reported noise floor, and identical output tokens.
- Cost: it needs a custom llama.cpp build (Visual Studio Build Tools + CUDA toolkit on D:) and a patch maintained on top of upstream.
