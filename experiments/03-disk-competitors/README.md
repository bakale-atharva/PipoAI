# Experiment 3: disk competitors

**Status:** first run done on 2026-12-05. No other app reads much from the SSD itself; the competitor is memory pressure (the pagefile), plus the Search indexer as a suspect. One A/B test is waiting on you (below).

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

## Next: the A/B test that needs you
Pausing Windows Search needs admin rights, so it's yours to do:
1. Open an **admin** PowerShell and run `Stop-Service WSearch`. It restarts at the next boot, or run `Start-Service WSearch` afterwards.
2. Tell me, and I'll run the hard model 3 times with it paused and 3 times with it running, then compare.

A lasting alternative: Indexing Options → Modify → untick `D:\PipoAI`, so the models and caches are never indexed.

## Files
| File | Purpose |
|---|---|
| `disk-competitors.ps1` | Generates 96 tokens on a model while sampling every process's file I/O, drive reads and writes, page-ins, pagefile writes and llama-server's memory. |
