param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$Clean
)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath($ProjectRoot)
$clang = Join-Path $root 'tools\bin\llvm-mingw\llvm-mingw-20260616-msvcrt-x86_64\bin\clang.exe'
$edge = Join-Path $root 'tools\src\edge264-mvc-src\edge264-mvc-2026.06.27'
$mvc = Join-Path $root 'tools\src\mvc-source-src\mvc-source-main'
$src = Join-Path $root 'tools\src'
$build = Join-Path $root 'tools\work\edge264-build'
$out = Join-Path $root 'tools\bin\mgvc_mvc_extract.exe'
$convertOut = Join-Path $root 'tools\bin\mgvc_mvc_convert.exe'

foreach ($path in @($clang, (Join-Path $edge 'src\edge264.c'), (Join-Path $mvc 'src\mvcsource.c'), (Join-Path $src 'mgvc_mvc_extract.c'), (Join-Path $src 'mgvc_mvc_convert.c'))) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Required build input is missing: $path"
    }
}

New-Item -ItemType Directory -Force -Path $build, (Join-Path $root 'manifest') | Out-Null
if ($Clean) {
    Get-ChildItem -LiteralPath $build -Filter '*.o' -File -ErrorAction SilentlyContinue | Remove-Item -Force
    Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $convertOut -Force -ErrorAction SilentlyContinue
}

$common = @('-O3', '-std=gnu11', '-flax-vector-conversions', '-Wno-override-init', '-Wno-incompatible-pointer-types', '-I', $edge, '-include', 'windows.h')
& $clang @common '-c' (Join-Path $edge 'src\edge264.c') '-o' (Join-Path $build 'edge264.o')
if ($LASTEXITCODE -ne 0) { throw "edge264 compilation failed ($LASTEXITCODE)" }

$mvcFlags = @('-O2', '-std=gnu11', '-Wno-incompatible-pointer-types', '-I', (Join-Path $mvc 'src'), '-I', $edge, '-include', 'windows.h')
& $clang @mvcFlags '-c' (Join-Path $mvc 'src\mvcsource.c') '-o' (Join-Path $build 'mvcsource.o')
if ($LASTEXITCODE -ne 0) { throw "mvc-source compilation failed ($LASTEXITCODE)" }
& $clang @mvcFlags '-c' (Join-Path $src 'mgvc_mvc_extract.c') '-o' (Join-Path $build 'mgvc_mvc_extract.o')
if ($LASTEXITCODE -ne 0) { throw "extractor compilation failed ($LASTEXITCODE)" }
& $clang @mvcFlags '-c' (Join-Path $src 'mgvc_mvc_convert.c') '-o' (Join-Path $build 'mgvc_mvc_convert.o')
if ($LASTEXITCODE -ne 0) { throw "converter compilation failed ($LASTEXITCODE)" }

$linkFlags = @('-O2', '-Wno-incompatible-pointer-types', '-static', '-static-libgcc', '-pthread', '-o', $out,
    (Join-Path $build 'mgvc_mvc_extract.o'), (Join-Path $build 'mvcsource.o'), (Join-Path $build 'edge264.o'))
& $clang @linkFlags
if ($LASTEXITCODE -ne 0) { throw "MVC extractor link failed ($LASTEXITCODE)" }

$convertLinkFlags = @('-O2', '-Wno-incompatible-pointer-types', '-static', '-static-libgcc', '-pthread', '-o', $convertOut,
    (Join-Path $build 'mgvc_mvc_convert.o'), (Join-Path $build 'mvcsource.o'), (Join-Path $build 'edge264.o'))
& $clang @convertLinkFlags
if ($LASTEXITCODE -ne 0) { throw "MGVC converter link failed ($LASTEXITCODE)" }

$version = (& $clang '--version' | Select-Object -First 1)
$record = [ordered]@{
    built_utc = (Get-Date).ToUniversalTime().ToString('o')
    compiler = $version
    edge264_source = 'tools\\src\\edge264-mvc-src\\edge264-mvc-2026.06.27'
    mvc_source = 'tools\\src\\mvc-source-src\\mvc-source-main'
    executable = 'tools\\bin\\mgvc_mvc_extract.exe'
    converter_executable = 'tools\\bin\\mgvc_mvc_convert.exe'
    command = 'mgvc_mvc_extract.exe base.264 dependent.mvc base.yuv dependent.yuv info.json frames'
    converter_command = 'mgvc_mvc_convert.exe base.264 dependent.mvc shifts.tsv output.yuv12le|- report.json frames [--start-frame N] [--threads N] [--allow-unverified]'
}
$record | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $root 'manifest\mvc_build.json') -Encoding UTF8
Write-Host "Built $out"
Get-Item -LiteralPath $out, $convertOut | Select-Object FullName, Length, LastWriteTime
