# Experiment 4: RAM headroom

**Status:** planned (after experiment 3).

**Question:** how much faster does the hard model generate when Windows has more free RAM to keep experts cached?

## Why
- The 19 GB model doesn't fit in 7.8 GB of RAM, so Windows keeps only some experts in memory and reads the rest from the SSD for every token (about 216 MB per token).
- During the profile, free RAM fell to 152 MB. Every MB taken by other apps means more expert reads from the SSD. Too little RAM shows up as disk load.
- From kimi-k3-in-c, "allocation beats capacity": what you keep in RAM matters more than how much RAM you have. The always-used parts (attention, shared expert, router) should stay resident; the rarely used experts can stream.

## Plan
1. Baseline: [`../profile-run.ps1`](../profile-run.ps1) on the hard model, 3 runs, with your usual apps open.
2. Close the browser and other big apps, then run it 3 more times.
3. Compare tokens/s, SSD MB per token and the pagefile's activity.
4. Check what's actually resident during generation, and whether the always-used parts get evicted.

## Results
Not run yet.
