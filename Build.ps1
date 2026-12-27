param([switch]$Portable)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$bin = if ($env:JAVA_HOME) { Join-Path $env:JAVA_HOME 'bin' } else { Split-Path (Get-Command jar.exe).Source }
$classes = Join-Path 'build' ('classes-' + [Guid]::NewGuid())
New-Item -ItemType Directory -Path $classes -Force | Out-Null
$files = (Get-ChildItem -Path src -Recurse -File -Filter '*.java').FullName
& (Join-Path $bin 'javac.exe') --release 17 -encoding UTF-8 -Xlint:all -d $classes $files
if ($LASTEXITCODE) { throw 'Java compilation failed.' }
& (Join-Path $bin 'jar.exe') --create --file build/UniFetch.jar --main-class src.Main -C $classes . -C . web
if ($LASTEXITCODE) { throw 'Packaging failed.' }
Write-Output 'Built build/UniFetch.jar'
if (!$Portable) { return }
& "$PSScriptRoot/tools/Media.ps1"
& "$PSScriptRoot/tools/YouTube.ps1"
$out = Join-Path $PSScriptRoot 'dist/UniFetch'
New-Item -ItemType Directory -Path "$out/tools" -Force | Out-Null
if (!(Test-Path -LiteralPath "$out/runtime/bin/java.exe")) {
    & (Join-Path $bin 'jlink.exe') --add-modules java.base,java.desktop,jdk.httpserver,jdk.crypto.ec,jdk.charsets,jdk.crypto.mscapi --strip-debug --no-header-files --no-man-pages --output "$out/runtime"
    if ($LASTEXITCODE) { throw 'Failed to create the Java runtime.' }
}
Copy-Item -LiteralPath 'build/UniFetch.jar','Start UniFetch.cmd','Share on Wi-Fi.cmd','README.md' -Destination $out
Copy-Item -LiteralPath 'tools/ffmpeg.exe','tools/ffprobe.exe','tools/FFmpeg-LICENSE','tools/FFmpeg-README.txt' -Destination "$out/tools"
Copy-Item -LiteralPath 'tools/deno.exe','tools/Deno-LICENSE.md','tools/youtube.py','tools/unifetch_transfer.py','tools/unifetch_pool.py','tools/unifetch_resume.py','tools/unifetch_mux.py' -Destination "$out/tools"
Copy-Item -LiteralPath 'tools/python' -Destination "$out/tools" -Recurse -Force
Write-Output "Ready at $out"
# Package only application files, even if an existing build has a private library.
$items = @('runtime','tools','Start UniFetch.cmd','Share on Wi-Fi.cmd','README.md','UniFetch.jar')
$paths = foreach ($item in $items) { Join-Path $out $item }
Compress-Archive -LiteralPath $paths -DestinationPath 'dist/UniFetch-Windows-x64.zip' -CompressionLevel Fastest -Force
Write-Output 'Packaged dist/UniFetch-Windows-x64.zip'
