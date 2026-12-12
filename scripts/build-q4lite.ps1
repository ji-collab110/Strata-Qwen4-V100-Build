# build-q4lite.ps1 —— Strata q4_lite 引擎一键构建（Windows / V100 / sm_70）
#
# 用法：
#   1. 修改下面的路径变量（指向你的 Strata-V100 源码、llama.cpp、CMake、VS）
#   2. 在 "x64 Native Tools" 或普通 PowerShell 里跑：powershell -ExecutionPolicy Bypass -File build-q4lite.ps1
#
# 详细说明与踩坑记录见仓库 docs/BUILD.md

$ErrorActionPreference = "Stop"

# ====== 按需修改 ======
$StrataSrc   = "E:\Strata-data\Strata-V100-git"          # jmnargi/Strata-V100 源码
$LlamaCppDir = "E:\Strata-data\llamacpp-git"             # llama.cpp @ 3cf03257（ggml 子树）
$BuildDir    = "E:\Strata-data\Strata-V100-build-q4lite"
$CMakeExe    = "E:\Strata-data\cmake-dist\cmake-3.31.6-windows-x86_64\bin\cmake.exe"
$NinjaExe    = "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja\ninja.exe"
$VcVars      = "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
$CudaBin     = "C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.8\bin"
$ForceCmp0125 = "E:\Strata-data\force-cmp0125.cmake"     # 见 patches/force-cmp0125.cmake
$RcExe       = "E:\Strata-data\msvc-tools\rc.exe"        # 可选：rc/mt 复制到无空格路径时填
$MtExe       = "E:\Strata-data\msvc-tools\mt.exe"
# =====================

Write-Host "=== 1. import MSVC environment ==="
$envDump = cmd /c "`"$VcVars`" && set"
foreach ($line in $envDump) {
    if ($line -match '^([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        [Environment]::SetEnvironmentVariable($matches[1], $matches[2], 'Process')
    }
}
$env:PATH = "$env:PATH;$CudaBin"
where.exe cl | Write-Host
where.exe nvcc | Write-Host

Write-Host "=== 2. configure ==="
& $CMakeExe -S $StrataSrc -B $BuildDir -G Ninja `
    -DCMAKE_MAKE_PROGRAM="$NinjaExe" `
    -DCMAKE_BUILD_TYPE=Release `
    -DCMAKE_C_COMPILER=cl `
    -DCMAKE_CXX_COMPILER=cl `
    -DCMAKE_CUDA_COMPILER="$CudaBin\nvcc.exe" `
    -DCMAKE_CUDA_HOST_COMPILER=cl `
    -DCMAKE_CUDA_ARCHITECTURES=70 `
    -DCMAKE_PROJECT_INCLUDE_BEFORE="$ForceCmp0125" `
    -DCMAKE_PROJECT_INCLUDE="$ForceCmp0125" `
    -DCMAKE_RC_COMPILER="$RcExe" `
    -DCMAKE_MT_COMPILER="$MtExe" `
    -DCMAKE_MT="$MtExe" `
    -DSTRATA_GGML_DIR="$LlamaCppDir" `
    -DSTRATA_GEOMETRY=q4_lite `
    -DSTRATA_ENABLE_CUDA=ON `
    -DSTRATA_NATIVE_EXPERTS=ON `
    -DSTRATA_BUILD_TESTS=OFF `
    -DSTRATA_EXPERIMENTAL_SM60=ON

if ($LASTEXITCODE -ne 0) {
    Write-Error "configure failed (exit $LASTEXITCODE). If it crashed with 0xC0000409, check docs/BUILD.md (CMP0125) — also apply patches/CMakeFindBinUtils-guard.md and patches/ggml-cmakelists-policy.md first."
    exit 1
}

Write-Host "=== 3. build strata ==="
& $CMakeExe --build $BuildDir --target strata -j 8
if ($LASTEXITCODE -ne 0) {
    Write-Error "build failed (exit $LASTEXITCODE)"
    exit 1
}

Write-Host "=== done ==="
Get-Item "$BuildDir\strata.exe" | Format-List Name, Length, LastWriteTime
& "$BuildDir\strata.exe" --help | Select-Object -First 5
