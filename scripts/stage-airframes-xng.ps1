[CmdletBinding()]
param(
    [string]$RepositoryRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
$version = '0.35.1'
$releaseTag = "v$version"
$assetName = "xng-$releaseTag-x86_64-pc-windows-msvc.zip"
$releaseBase = "https://github.com/airframesio/xng/releases/download/$releaseTag"
$assetUrl = "$releaseBase/$assetName"
$checksumUrl = "$releaseBase/SHA256SUMS"
$publishedSha256 = 'f1fe72a75e13fe606bb387d4c033ecb73a09e27784763dd674251f25c3fff35c'

$repository = (Resolve-Path -LiteralPath $RepositoryRoot).Path
$workspace = Join-Path $repository 'work/airframes-decoders'
$downloads = Join-Path $workspace 'downloads'
$archivePath = Join-Path $downloads $assetName
$checksumPath = Join-Path $downloads "xng-$releaseTag-SHA256SUMS"
$decoderPath = Join-Path $workspace 'runtime/decoder/xng'
$noticesPath = Join-Path $workspace 'runtime/licences/decoder-components'
$readmePath = Join-Path $workspace 'runtime/docs/xng'

New-Item -ItemType Directory -Path $downloads, $decoderPath, $noticesPath, $readmePath -Force | Out-Null
Invoke-WebRequest -Uri $checksumUrl -OutFile $checksumPath
Invoke-WebRequest -Uri $assetUrl -OutFile $archivePath

$checksumPattern = "^([0-9a-fA-F]{64})\s+$([regex]::Escape($assetName))$"
$checksumLine = Get-Content -LiteralPath $checksumPath |
    Where-Object { $_ -match $checksumPattern } |
    Select-Object -First 1
if (-not $checksumLine) {
    throw "The official checksum file did not include $assetName."
}

$publishedEntryHash = [regex]::Match($checksumLine, '^([0-9a-fA-F]{64})').Groups[1].Value.ToLowerInvariant()
if ($publishedEntryHash -ne $publishedSha256) {
    throw "The official checksum entry changed. Expected $publishedSha256, received $publishedEntryHash."
}

$actualArchiveHash = (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actualArchiveHash -ne $publishedSha256) {
    throw "The downloaded xng archive failed SHA-256 verification. Expected $publishedSha256, received $actualArchiveHash."
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [System.IO.Compression.ZipFile]::OpenRead($archivePath)
try {
    $rootPrefix = "xng-$releaseTag-x86_64-pc-windows-msvc/"
    $requiredEntries = @{
        'xng.exe' = "${rootPrefix}xng.exe"
        'README.md' = "${rootPrefix}README.md"
        'LICENSE-APACHE' = "${rootPrefix}LICENSE-APACHE"
        'LICENSE-MIT' = "${rootPrefix}LICENSE-MIT"
    }

    foreach ($name in $requiredEntries.Keys) {
        $entry = $archive.Entries | Where-Object { $_.FullName -ceq $requiredEntries[$name] } |
            Select-Object -First 1
        if (-not $entry) {
            throw "The verified upstream archive is missing $($requiredEntries[$name])."
        }

        switch ($name) {
            'xng.exe' {
                $destination = Join-Path $decoderPath 'xng.exe'
            }
            'README.md' {
                $destination = Join-Path $readmePath 'README.md'
            }
            'LICENSE-APACHE' {
                $destination = Join-Path $noticesPath 'xng-LICENSE-APACHE.txt'
            }
            'LICENSE-MIT' {
                $destination = Join-Path $noticesPath 'xng-LICENSE-MIT.txt'
            }
        }

        $inputStream = $entry.Open()
        try {
            $outputStream = [System.IO.File]::Create($destination)
            try {
                $inputStream.CopyTo($outputStream)
            }
            finally {
                $outputStream.Dispose()
            }
        }
        finally {
            $inputStream.Dispose()
        }
    }
}
finally {
    $archive.Dispose()
}

$executablePath = Join-Path $decoderPath 'xng.exe'
$executableHash = (Get-FileHash -LiteralPath $executablePath -Algorithm SHA256).Hash.ToLowerInvariant()
$provenance = [ordered]@{
    product = 'Airframes xng'
    version = $version
    architecture = 'x86_64-pc-windows-msvc'
    source_repository = 'https://github.com/airframesio/xng'
    release = "https://github.com/airframesio/xng/releases/tag/$releaseTag"
    archive_url = $assetUrl
    published_checksum_url = $checksumUrl
    archive_sha256 = $actualArchiveHash
    executable_path = 'runtime/decoder/xng/xng.exe'
    executable_sha256 = $executableHash
    package_license = 'MIT OR Apache-2.0'
    signing = 'The upstream release is unsigned.'
    radio_prerequisite = 'The upstream README requires PothosSDR and its bin directory on PATH for Windows attached-SDR use.'
}
$provenancePath = Join-Path $decoderPath 'provenance.json'
$provenance | ConvertTo-Json | Set-Content -LiteralPath $provenancePath -Encoding utf8

[pscustomobject]@{
    version = $version
    verified_archive_sha256 = $actualArchiveHash
    executable = $executablePath
    executable_sha256 = $executableHash
    provenance = $provenancePath
} | Format-List
