# Experiment 2: disk health and raw speed

**Status:** measured on 2026-12-05. The drive looks healthy, and the hard model is generating at the drive's limit for small random reads. Under load it runs at 77–80 °C, at its 81 °C limit. The firmware check is still yours (below).

**Question:** is the SSD itself the problem (unhealthy, too full, hot or misconfigured), or is it healthy but being read in a way it's slow at?

## Drive
Samsung MZALQ512HBLU (OEM PM991a), 512 GB NVMe, firmware 7L2QFXM7, in a Lenovo 82K1. C: and D: are partitions of this one drive.

## Checks

| Check | Result | OK? |
|---|---|---|
| Windows health status | Healthy / OK | yes |
| TRIM (`fsutil behavior query DisableDeleteNotify`) | 0: TRIM on (NTFS and ReFS) | yes |
| Free space | D: 117 of 330 GB (35%); C: 23 of 146 GB (16%); drive overall ~29% free | yes, C: is close to the 15% guideline |
| Pagefile | `D:\pagefile.sys`, same drive as the models: 3.3 GB in use, 8 GB peak | see experiment 3 |
| Temperature under load | **77–80 °C**, TemperatureMax 81 °C (read in an admin shell during hard-model runs, see [experiment 3](../03-disk-competitors/README.md#drive-temperature-under-load)) | **hot: at its limit** |
| Firmware | Samsung Magician doesn't support OEM drives; updates come from Lenovo | **your check** |

## Raw read speed
`read-probe.ps1` reads the 19 GB hard-model file directly, bypassing the Windows file cache, for 5 s per test:

| Test | MB/s |
|---|---|
| random 32 KB, 1 at a time | 218 |
| random 32 KB, 8 at a time | 703 |
| random 32 KB, 32 at a time | 726 |
| random 1 MB, 8 at a time | 1,625 |
| random 4 MB, 8 at a time | 1,795 |
| sequential 4 MB, 4 streams | 1,538 |

**What it means:**
- Small random reads top out at **~720 MB/s**, however many are queued. During generation the hard model read **627 MB/s in ~38 KB pieces with ~20 queued**, so it's at the drive's small-read limit. CrystalDiskMark would show the same pattern.
- Reads of 1 MB or more get **1.6–1.8 GB/s, ~2.5x more**. That's the gap [experiment 5](../05-expert-preread/README.md) targets.
- Large reads come in at about half the PM991a's rated ~3.1 GB/s. The drive runs at 77–80 °C under load, right at its 81 °C limit, so heat is the most likely cause.

## Your checks
1. ~~Temperature under load~~: done, 77–80 °C. Task Manager doesn't show it for this drive; an admin shell does: `Get-PhysicalDisk | Get-StorageReliabilityCounter | Select-Object Temperature, TemperatureMax`.
2. **Firmware:** in Lenovo Vantage (or Lenovo's support site for the 82K1), check for an SSD firmware update. The current version is 7L2QFXM7.

## Files
| File | Purpose |
|---|---|
| `read-probe.ps1` | Raw read speed on a model file: small vs large, random vs sequential, unbuffered. Run it while no model is generating. |
