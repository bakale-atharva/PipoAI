# Experiment 3: disk competitors

**Status:** next.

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

## Results
Not run yet.
