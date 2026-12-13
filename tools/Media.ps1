$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path $PSScriptRoot -Parent)
$sha = 'b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd'
$base = 'ffmpeg-9.1-essentials_build'
$zip = 'build/ffmpeg.zip'
New-Item -ItemType Directory -Force -Path build | Out-Null
if (!(Test-Path -LiteralPath $zip)) {
    Invoke-WebRequest "https://www.gyan.dev/ffmpeg/builds/packages/$base.zip" -OutFile $zip
}
if ((Get-FileHash -LiteralPath $zip).Hash -ne $sha) { throw 'FFmpeg SHA-256 mismatch.' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [IO.Compression.ZipFile]::OpenRead((Resolve-Path $zip))
try {
    foreach ($pair in @{'bin/ffmpeg.exe'='ffmpeg.exe'; 'bin/ffprobe.exe'='ffprobe.exe'; 'LICENSE'='FFmpeg-LICENSE'; 'README.txt'='FFmpeg-README.txt'}.GetEnumerator()) {
        $entry = $archive.GetEntry("$base/$($pair.Key)")
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $PSScriptRoot $pair.Value), $true)
    }
} finally {
    $archive.Dispose()
}
