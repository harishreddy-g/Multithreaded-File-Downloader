# Windows x64. Pin the official Python release digest, PyPI wheels and Deno release.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Force -Path build | Out-Null
function Get-VerifiedAsset([string]$url, [string]$file, [string]$digest) {
    if ((Test-Path -LiteralPath $file) -and (Get-FileHash -LiteralPath $file).Hash -eq $digest) { return }
    $temp = "$file.partial"
    curl.exe -fsSL --retry 2 --connect-timeout 20 --max-time 300 $url -o $temp
    if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $temp).Hash -ne $digest) {
        throw "Download or SHA-256 check failed for $file"
    }
    Move-Item -Force -LiteralPath $temp -Destination $file
}
Get-VerifiedAsset 'https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip' 'build/python314.zip' '52B9775FE08EB7344068FB2EA161482CD78FDCCBBE921603271CD60AAAEC5964'
Get-VerifiedAsset 'https://files.pythonhosted.org/packages/c8/b0/648ddb4e9c0a03af66f85e363f8034def1ca281c48e73118238e00676299/yt_dlp-2026.12.12-py3-none-any.whl' 'build/yt-dlp.zip' '76b13e5485f34841bf10807be1103bb9d8e0551c0aef9aedbfd0e8eb69d9d974'
Get-VerifiedAsset 'https://files.pythonhosted.org/packages/96/5b/283da7401a1450e3da44781dc95c6877ffb66769094e4cccf2a3f5443a66/yt_dlp_ejs-0.9.0-py3-none-any.whl' 'build/yt-dlp-ejs.zip' '26645e3c6ef8cf9fe1ecd99fbbc56c4e2571ee00d0e405bf042b8ceeed55659b'
Get-VerifiedAsset 'https://github.com/denoland/deno/releases/download/v2.9.9/deno-x86_64-pc-windows-msvc.zip' 'build/deno.zip' 'efdeb5d780faba02b4af2dddaaae6b360c188f97f0e43774df56e0240b7aeade'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$runtime = Join-Path $PSScriptRoot 'python'
New-Item -ItemType Directory -Path $runtime -Force | Out-Null
foreach ($zip in @('python314','yt-dlp','yt-dlp-ejs')) {
    $file = [IO.Compression.ZipFile]::OpenRead((Resolve-Path "build/$zip.zip"))
    try {
        foreach ($entry in $file.Entries) {
            if (!$entry.Name) { continue }
            $destination = [IO.Path]::GetFullPath((Join-Path $runtime $entry.FullName))
            if (!$destination.StartsWith("$runtime\",[StringComparison]::OrdinalIgnoreCase)) { throw 'Unexpected archive path' }
            [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination)) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $destination, $true)
        }
    } finally { $file.Dispose() }
}
$archive = [IO.Compression.ZipFile]::OpenRead((Resolve-Path 'build/deno.zip'))
try {
    [IO.Compression.ZipFileExtensions]::ExtractToFile($archive.GetEntry('deno.exe'), (Join-Path $PSScriptRoot 'deno.exe'), $true)
} finally {
    $archive.Dispose()
}
