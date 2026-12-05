# Experiment 3: disk competitors

**Status:** done on 2026-12-05. No other app reads much from the SSD itself; the competitor is memory pressure (the pagefile, followed up in experiment 4). Pausing Windows Search gave no gain. Under load the drive runs at 77–80 °C, at its 81 °C limit.

**Question:** while the hard model is generating, what else reads or writes the SSD and takes a share of its ~720 MB/s small-read limit?

## Suspects
- **The pagefile, on the same SSD as the models:** `D:\pagefile.sys`, 3.3 GB in use, 8 GB peak (from [experiment 2](../02-disk-health/README.md)). Pagefile reads and writes compete directly with expert reads.
- Windows Search indexing (the service is running).
- Microsoft Defender scanning files as they're opened.
- OneDrive or Google Drive sync, and browser caches.

## Plan
1. Run [`../profile-run.ps1`](../profile-run.ps1) on the hard model while also sampling each process's disk reads and writes, and the pagefile's reads and writes. This is the same idea as Resource Monitor's Disk tab.
2. Work out what share of the SSD's traffic is llama-server's model reads and what share is everything else.
3. If something else takes a meaningful share, test the fix A/B under the [rules](../README.md#rules-for-every-experiment-from-kimi-k3-in-c): pause the indexer, pause sync, and so on.

Any change to a security setting, such as a Defender exclusion for `Pipopiler\models`, is yours to make.

## Results (run 1, 2026-12-05)
`disk-competitors.ps1`, hard model, 96 tokens at 2.71 tok/s (34 one-second samples):

| Drive, average during generation | MB/s |
|---|---|
| Disk reads | 623.9 |
| Page-in reads (model pages + pagefile reads, all processes) | 623.3 |
| Disk writes | 47.2 |
| Pages written out (pagefile / mapped files) | 43.1 |

| Memory | Value |
|---|---|
| Pagefile in use | 2,821 MB before, **4,711 MB after** one 35 s generation |
| Lowest free RAM | **27 MB** |
| llama-server working set / private bytes | 2,342 / 7,055 MB |

| Process (own file I/O, excludes page faults) | Read MB/s | Write MB/s |
|---|---|---|
| SearchIndexer | **53.8** | 3.6 |
| CrossDeviceService | 0.65 | 0.02 |
| PhoneExperienceHost | 0.59 | 0 |
| everything else | < 0.1 each | < 0.1 each |

Background: Windows Search running; Defender service stopped (McAfee's firewall host is present); SysMain running; OneDrive not running.

**What it means:**
- **Almost every byte read from the SSD is a page fault** (623.9 vs 623.3 MB/s). No other app's direct reads reach the drive in any real amount. SearchIndexer's 54 MB/s must be mostly served from RAM, or disk reads would be higher than page-ins.
- **The real competitor is memory pressure.** Free RAM hit 27 MB, Windows wrote ~43 MB/s to the pagefile on the same SSD, and the pagefile grew by 1.9 GB in 35 seconds. Some of the 623 MB/s of page-ins are probably pagefile reads (memory being paged back in), not model reads. Counters can't split the two without admin rights.
- **SearchIndexer is still a suspect.** Its reads are cheap on the SSD but it keeps file data in RAM, which pushes experts out. Only an A/B test will tell.
- Even with only the fast model loaded (on the GPU), free RAM was 391 MB and the pagefile held 3.2 GB. The laptop is short of RAM all the time, not just during hard-model runs. That leads straight into [experiment 4](../04-ram-headroom/README.md).

## Results: Windows Search A/B (2026-12-05)
`search-ab.ps1`, hard model on the new 48k + q4_0 setting, your apps closed. Each run reloads the model cold, then does a 2.7k-token prompt pass and 96 generated tokens. Search was paused with `Stop-Service WSearch` in an admin shell between the two sets.

| Condition | Run 1 | Run 2 | Run 3 | Mean gen tok/s | SSD MB per token | Lowest free RAM |
|---|---|---|---|---|---|---|
| Search on | 3.27 | 3.35 | 3.25 | **3.29** | 157–176 | 67–87 MB |
| Search off | 3.24 | 3.03 | 3.10 | **3.12** | 163–186 | 183–218 MB |

**Verdict: no gain from pausing Windows Search.**
- Search off was no faster; it was slightly slower, close to the noise.
- The indexer was idle in both sets (0 MB/s), unlike run 1, where it read 54 MB/s. When idle, it costs nothing measurable.
- Stopping it freed ~100–130 MB of RAM, yet speed didn't improve. That much RAM is too little to matter next to the gains in [experiment 4](../04-ram-headroom/README.md).
- Search can stay on. If it's ever seen indexing heavily during a hard-model run, the lasting fix is Indexing Options → Modify → untick `D:\PipoAI`.

## Drive temperature under load
Read in an admin shell: **77–80 °C during the Search-on runs (14 readings) and 76–79 °C during the Search-off runs (12 readings), against a TemperatureMax of 81 °C.** The drive was about equally hot in both sets, so heat didn't tilt the A/B.
- The drive works right at its thermal limit while streaming experts, so it's very likely slowing itself down.
- That probably explains why large reads come in at about half the rated speed ([experiment 2](../02-disk-health/README.md)), and why speeds drift between runs.
- You decided not to pursue cooling as an experiment.

## Files
| File | Purpose |
|---|---|
| `search-ab.ps1` | Hard-model runs (cold reload each time) for one condition, labelled with `-Label`; rows go to `Pipopiler/logs/search-ab.csv`. |
| `disk-competitors.ps1` | Generates 96 tokens on a model while sampling every process's file I/O, drive reads and writes, page-ins, pagefile writes and llama-server's memory. |
