# Raw SSD read speed on a model file, bypassing the Windows file cache (FILE_FLAG_NO_BUFFERING).
# Compares small random reads (what page faults look like) with large reads (what the drive is rated for).
# Usage: pwsh -File read-probe.ps1 [-File <gguf>] [-Seconds 5]
# Run it while no model is generating, or the numbers mix with llama-server's own reads.
param([string]$File = '', [int]$Seconds = 5)
$ErrorActionPreference = 'Stop'
if (-not $File) {
    $File = (Get-ChildItem (Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'Pipopiler\models') -Filter *.gguf |
             Sort-Object Length -Descending | Select -First 1).FullName
}
Add-Type -CompilerOptions '/unsafe' -TypeDefinition @'
using System; using System.IO; using System.Threading; using System.Threading.Tasks;
using System.Runtime.InteropServices; using Microsoft.Win32.SafeHandles;
public static unsafe class ReadProbe {
    public static double Run(string path, int block, int threads, int seconds, bool random) {
        const FileOptions NoBuffering = (FileOptions)0x20000000;
        // one handle per thread: synchronous reads on a shared handle are serialized by Windows
        long len = new FileInfo(path).Length / block * block;
        long total = 0; var stop = DateTime.UtcNow.AddSeconds(seconds);
        var tasks = new Task[threads];
        for (int t = 0; t < threads; t++) {
            int seed = t;
            tasks[t] = Task.Run(() => {
                using var h = File.OpenHandle(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite, NoBuffering);
                void* buf = NativeMemory.AlignedAlloc((nuint)block, 4096);
                var rng = new Random(seed * 7919 + 1);
                long pos = len / threads * seed / block * block, mine = 0;
                try {
                    while (DateTime.UtcNow < stop) {
                        long off = random ? rng.NextInt64(len / block) * block : pos;
                        mine += RandomAccess.Read(h, new Span<byte>(buf, block), off);
                        if (!random) { pos += block; if (pos >= len) pos = 0; }
                    }
                } finally { NativeMemory.AlignedFree(buf); }
                Interlocked.Add(ref total, mine);
            });
        }
        Task.WaitAll(tasks);
        return total / 1048576.0 / seconds;
    }
}
'@
"file: $(Split-Path $File -Leaf) ($([math]::Round((Get-Item $File).Length/1GB,1)) GB)"
$cases = @(
    @{ Name = 'random 32 KB, 1 at a time';   Block = 32KB; Threads = 1;  Random = $true },
    @{ Name = 'random 32 KB, 8 at a time';   Block = 32KB; Threads = 8;  Random = $true },
    @{ Name = 'random 32 KB, 32 at a time';  Block = 32KB; Threads = 32; Random = $true },
    @{ Name = 'random 1 MB, 8 at a time';    Block = 1MB;  Threads = 8;  Random = $true },
    @{ Name = 'random 4 MB, 8 at a time';    Block = 4MB;  Threads = 8;  Random = $true },
    @{ Name = 'sequential 4 MB, 4 streams';  Block = 4MB;  Threads = 4;  Random = $false }
)
foreach ($c in $cases) {
    $mbs = [ReadProbe]::Run($File, $c.Block, $c.Threads, $Seconds, $c.Random)
    '{0,-30} {1,6:N0} MB/s' -f $c.Name, $mbs
}
