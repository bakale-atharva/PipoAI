# Experiment 5: build the patched CPU backend (ggml-cpu-icelake.dll) for llama.cpp b12973 and
# make a side-by-side server folder Pipopiler\bin\llama-b12973-preread with it dropped in.
# The official folder is never touched.
# Needs VS 2026 Build Tools with the C++ workload and clang (see docs/plans/EXPERTPRE-READ.md).
# Usage: pwsh -File build.ps1 [-Tag b12973] [-Variant icelake] [-Clean]
param([string]$Tag = 'b12973', [string]$Variant = 'icelake', [switch]$Clean)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$src = Join-Path $here 'work\llama.cpp'
$bld = Join-Path $here 'work\build'
$root = Split-Path (Split-Path $here)
$official = Join-Path $root "Pipopiler\bin\llama-$Tag"
$preread = Join-Path $root "Pipopiler\bin\llama-$Tag-preread"
$dll = "ggml-cpu-$Variant.dll"

# --- toolchain: load vcvars into this process, then put VS's clang on PATH ---
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'Visual Studio Build Tools with the C++ workload not found' }
$vcvars = Join-Path $vs 'VC\Auxiliary\Build\vcvarsall.bat'
cmd /c "`"$vcvars`" x64 >nul && set" | % { if ($_ -match '^([^=]+)=(.*)$') { [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2]) } }
$llvm = Join-Path $vs 'VC\Tools\Llvm\x64\bin'
if (-not (Test-Path "$llvm\clang.exe")) { throw "clang not found in $llvm (add the VC.Llvm.Clang component)" }
$env:PATH = "$llvm;$env:PATH"
foreach ($t in 'clang', 'cmake', 'ninja') { if (-not (Get-Command $t -EA 0)) { throw "$t not on PATH after vcvars" } }
"clang: $((clang --version | Select -First 1))"
"cmake: $((cmake --version | Select -First 1))"
"ninja: $(ninja --version)"

# --- source at the tag, with the patch applied exactly once ---
if (-not (Test-Path $src)) { git clone --depth 1 --branch $Tag https://github.com/ggml-org/llama.cpp $src; if ($LASTEXITCODE) { throw 'clone failed' } }
$patch = Join-Path $here 'preread.patch'
git -C $src apply --reverse --check $patch 2>$null
if ($LASTEXITCODE) {
    git -C $src apply --check $patch; if ($LASTEXITCODE) { throw 'preread.patch does not apply to this source' }
    git -C $src apply $patch; "patch applied"
} else { "patch already applied" }

# --- configure + build only the one CPU variant (same switches as the official windows-cpu release) ---
if ($Clean -and (Test-Path $bld)) { Remove-Item $bld -Recurse -Force }
# GGML_OPENMP_FETCH would download the whole LLVM installer (and need 7-Zip) just to extract libomp.
# VS's clang (22.x, the same major version the release pins) ships libomp, so pre-seed the folder
# the fetch step checks; it then skips the download. Only OpenMP's LICENSE.TXT is fetched (hash-pinned).
$ompVer = ((Select-String "$src\ggml\src\CMakeLists.txt" -Pattern 'set\(GGML_OPENMP_LLVM_VERSION "([0-9.]+)"\)').Matches[0].Groups[1].Value)
$ompRoot = Join-Path $bld "_deps\llvm-openmp-$ompVer-x64"
$llvmRoot = Split-Path $llvm
foreach ($p in @(@('lib\libomp.lib', 'lib'), @('bin\libomp.dll', 'bin'), (@((Get-ChildItem "$llvmRoot\lib\clang" -Directory | Select -First 1 | % { "lib\clang\$($_.Name)\include\omp.h" }), 'include')))) {
    New-Item -ItemType Directory -Force (Join-Path $ompRoot $p[1]) | Out-Null
    Copy-Item (Join-Path $llvmRoot $p[0]) (Join-Path $ompRoot $p[1]) -Force
}
"seeded libomp from VS LLVM into $ompRoot"
cmake -S $src -B $bld -G 'Ninja Multi-Config' `
    -D CMAKE_TOOLCHAIN_FILE="$src\cmake\x64-windows-llvm.cmake" `
    -DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON `
    -DGGML_OPENMP=ON -DGGML_OPENMP_FETCH=ON `
    -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_SERVER=OFF -DLLAMA_BUILD_TOOLS=OFF
if ($LASTEXITCODE) { throw 'cmake configure failed' }
cmake --build $bld --config Release --target "ggml-cpu-$Variant"
if ($LASTEXITCODE) { throw 'build failed' }
$built = Get-ChildItem $bld -Recurse -Filter $dll | ? FullName -match '\\Release\\' | Select -First 1
if (-not $built) { throw "$dll not found under $bld" }
"built: $($built.FullName) ($([math]::Round($built.Length/1KB)) KB)"
$omp = Get-ChildItem $bld -Recurse -Filter 'libomp*.dll' | Select -First 1
if ($omp) { "our libomp: $($omp.FullName)" }

# --- side-by-side server folder; the official one stays untouched ---
if (-not (Test-Path $preread)) {
    "copying $official -> $preread"
    Copy-Item $official $preread -Recurse
}
try { Copy-Item $built.FullName (Join-Path $preread $dll) -Force -ErrorAction Stop }
catch { throw "built, but $dll is in use by a running server: run Pipopiler\scripts\stop.ps1, re-run build.ps1 (no rebuild needed), then start.ps1" }
"installed $dll into $preread"
