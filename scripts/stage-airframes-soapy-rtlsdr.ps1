[CmdletBinding()]
param(
    [string]$RepositoryRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
$repository = (Resolve-Path -LiteralPath $RepositoryRoot).Path
$workspace = Join-Path $repository 'work/airframes-decoders'
$downloadRoot = Join-Path $workspace 'downloads/conda-forge'
$extractRoot = Join-Path $workspace 'staging/conda-forge-soapy-rtlsdr'
$decoderRoot = Join-Path $workspace 'runtime/decoder/xng/soapy/Library'
$binRoot = Join-Path $decoderRoot 'bin'
$moduleRoot = Join-Path $decoderRoot 'lib/SoapySDR/modules0.8'
$noticeRoot = Join-Path $workspace 'runtime/licences/decoder-components'
$sourceRoot = Join-Path $workspace 'runtime/source/airframes-soapy-rtl'
$tool = Get-Command tar.exe -ErrorAction Stop

New-Item -ItemType Directory -Path $downloadRoot, $extractRoot, $binRoot, $moduleRoot,
    $noticeRoot, $sourceRoot -Force | Out-Null

function Get-VerifiedDownload {
    param(
        [Parameter(Mandatory)][string]$Url,
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Sha256
    )

    Invoke-WebRequest -Uri $Url -OutFile $Path -TimeoutSec 120
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $Sha256) {
        throw "SHA-256 mismatch for $Url. Expected $Sha256, received $actual."
    }
    return $actual
}

function Invoke-ArchiveTool {
    param([Parameter(Mandatory)][string[]]$Arguments)
    & $tool.Source @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "tar.exe exited with code $LASTEXITCODE while staging the SDR runtime."
    }
}

$packages = @(
    [ordered]@{
        id = 'soapysdr'; version = '0.8.1'; file = 'soapysdr-0.8.1-py312hd5eb7cc_5.conda'
        sha256 = '4e8cadd0d2a5f5a161ad43fcff9435813cfcb4bf8f5cd0652adcc7cca0623a35'
        license = 'BSL-1.0'; feedstock = 'https://github.com/conda-forge/soapysdr-feedstock'
        feedstock_commit = '22a021b643a2ec3aa328139f0791fcbc082defa1'
        source_url = 'https://github.com/pothosware/SoapySDR/archive/soapy-sdr-0.8.1.tar.gz'
        source_file = 'SoapySDR-0.8.1.tar.gz'
        source_sha256 = 'a508083875ed75d1090c24f88abef9895ad65f0f1b54e96d74094478f0c400e6'
        source_license = 'SoapySDR-soapy-sdr-0.8.1/LICENSE_1_0.txt'
    },
    [ordered]@{
        id = 'soapysdr-module-rtlsdr'; version = '0.3.4'; file = 'soapysdr-module-rtlsdr-0.3.4-hea25aac_0.conda'
        sha256 = '1078d5a818ec21cdd17a2cb928a8ae4ab326fa9f0b40a5d19c327dbf29c0fb9d'
        license = 'MIT'; feedstock = 'https://github.com/conda-forge/soapysdr-module-rtlsdr-feedstock'
        feedstock_commit = '0d3c71838b8ccc4c567a9971c93426f30e8ea001'
        source_url = 'https://github.com/pothosware/SoapyRTLSDR/archive/refs/tags/soapy-rtlsdr-0.3.4.tar.gz'
        source_file = 'SoapyRTLSDR-0.3.4.tar.gz'
        source_sha256 = '1602035b849bca2e9c189712a08d22dc0c7c3a936f9063ac9851bf3229d4460e'
        source_license = 'SoapyRTLSDR-soapy-rtlsdr-0.3.4/LICENSE.txt'
    },
    [ordered]@{
        id = 'rtl-sdr'; version = '2.0.3'; file = 'rtl-sdr-2.0.3-hfd05255_0.conda'
        sha256 = '02621172bf601934d0f52062394641a340793cf2f117d580271aa8f40c49b98f'
        license = 'GPL-2.0-or-later AND LGPL-2.1-or-later'; feedstock = 'https://github.com/conda-forge/rtl-sdr-feedstock'
        feedstock_commit = '51c37704dc811ee821f8d4a5a36e1aad5dfbb987'
        source_url = 'https://github.com/osmocom/rtl-sdr/archive/refs/tags/v2.0.3.tar.gz'
        source_file = 'rtl-sdr-2.0.3.tar.gz'
        source_sha256 = '23dec530f40456a8396e7c897f313859877e18b4c6432c6d323645871e351f6f'
        source_license = 'rtl-sdr-2.0.3/COPYING'
    },
    [ordered]@{
        id = 'libusb'; version = '1.0.29'; file = 'libusb-1.0.29-h1839187_0.conda'
        sha256 = '9837f8e8de20b6c9c033561cd33b4554cd551b217e3b8d2862b353ed2c23d8b8'
        license = 'LGPL-2.1-or-later'; feedstock = 'https://github.com/conda-forge/libusb-feedstock'
        feedstock_commit = '261c03536f9ea1e4947a7d674e1da15bfb470b9c'
        source_url = 'https://github.com/libusb/libusb/releases/download/v1.0.29/libusb-1.0.29.tar.bz2'
        source_file = 'libusb-1.0.29.tar.bz2'
        source_sha256 = '5977fc950f8d1395ccea9bd48c06b3f808fd3c2c961b44b0c2e6e29fc3a70a85'
        source_license = 'libusb-1.0.29/COPYING'
    }
)

$runtimeFiles = [ordered]@{}
$stagedPackages = [System.Collections.Generic.List[object]]::new()
foreach ($package in $packages) {
    $artifactUrl = "https://conda.anaconda.org/conda-forge/win-64/$($package.file)"
    $artifactPath = Join-Path $downloadRoot $package.file
    $artifactHash = Get-VerifiedDownload -Url $artifactUrl -Path $artifactPath -Sha256 $package.sha256
    $packageDir = Join-Path $extractRoot $package.id
    $outerDir = Join-Path $packageDir 'outer'
    $payloadDir = Join-Path $packageDir 'payload'
    $packageInfoDir = Join-Path $packageDir 'package-info'
    New-Item -ItemType Directory -Path $outerDir, $payloadDir, $packageInfoDir -Force | Out-Null
    Invoke-ArchiveTool -Arguments @('-xf', $artifactPath, '-C', $outerDir)
    $payloadArchive = Get-ChildItem -LiteralPath $outerDir -Filter 'pkg-*.tar.zst' |
        Select-Object -First 1
    if (-not $payloadArchive) {
        throw "The verified Conda artifact $($package.file) has no pkg-*.tar.zst payload."
    }
    Invoke-ArchiveTool -Arguments @('--zstd', '-xf', $payloadArchive.FullName, '-C', $payloadDir)
    $metadataArchive = Get-ChildItem -LiteralPath $outerDir -Filter 'info-*.tar.zst' |
        Select-Object -First 1
    if (-not $metadataArchive) {
        throw "The verified Conda artifact $($package.file) has no info-*.tar.zst metadata."
    }
    Invoke-ArchiveTool -Arguments @('--zstd', '-xf', $metadataArchive.FullName, '-C', $packageInfoDir)

    $packageRecipe = Join-Path $packageInfoDir 'info/recipe'
    if (Test-Path -LiteralPath $packageRecipe) {
        $recipeDestination = Join-Path $sourceRoot "$($package.id)/conda-recipe"
        New-Item -ItemType Directory -Path $recipeDestination -Force | Out-Null
        Copy-Item -Path (Join-Path $packageRecipe '*') -Destination $recipeDestination -Recurse -Force
    }
    $about = Join-Path $packageInfoDir 'info/about.json'
    $index = Join-Path $packageInfoDir 'info/index.json'
    if ((Test-Path $about) -and (Test-Path $index)) {
        Copy-Item $about (Join-Path $sourceRoot "$($package.id)/about.json") -Force
        Copy-Item $index (Join-Path $sourceRoot "$($package.id)/index.json") -Force
    }
    $sourcePath = Join-Path $sourceRoot $package.source_file
    $sourceHash = Get-VerifiedDownload -Url $package.source_url -Path $sourcePath -Sha256 $package.source_sha256
    $sourceTree = Join-Path $sourceRoot "$($package.id)/upstream-source"
    New-Item -ItemType Directory -Path $sourceTree -Force | Out-Null
    if ($package.source_file.EndsWith('.tar.gz', [StringComparison]::OrdinalIgnoreCase)) {
        Invoke-ArchiveTool -Arguments @('-xzf', $sourcePath, '-C', $sourceTree)
    }
    elseif ($package.source_file.EndsWith('.tar.bz2', [StringComparison]::OrdinalIgnoreCase)) {
        Invoke-ArchiveTool -Arguments @('-xjf', $sourcePath, '-C', $sourceTree)
    }
    else {
        throw "Unsupported upstream source archive type: $($package.source_file)."
    }
    $sourceLicensePath = Join-Path $sourceTree $package.source_license
    if (-not (Test-Path -LiteralPath $sourceLicensePath -PathType Leaf)) {
        throw "Verified upstream source archive is missing its declared licence file $($package.source_license)."
    }
    $package['source_license_path'] = "runtime/source/airframes-soapy-rtl/$($package.id)/upstream-source/$($package.source_license)"
    $package['artifact_url'] = $artifactUrl
    $package['artifact_sha256'] = $artifactHash
    $package['source_sha256_verified'] = $sourceHash
    $package['source_archive'] = "runtime/source/airframes-soapy-rtl/$($package.source_file)"
    $stagedPackages.Add($package)
}

$copyMap = @(
    @{ Source = 'soapysdr/Library/bin/SoapySDR.dll'; Destination = 'bin/SoapySDR.dll' },
    @{ Source = 'soapysdr-module-rtlsdr/Library/lib/SoapySDR/modules0.8/rtlsdrSupport.dll'; Destination = 'lib/SoapySDR/modules0.8/rtlsdrSupport.dll' },
    @{ Source = 'rtl-sdr/Library/bin/rtlsdr.dll'; Destination = 'bin/rtlsdr.dll' },
    @{ Source = 'libusb/Library/bin/libusb-1.0.dll'; Destination = 'bin/libusb-1.0.dll' }
)
foreach ($item in $copyMap) {
    $sourcePath = Join-Path $extractRoot "$($item.Source.Split('/')[0])/payload/$($item.Source.Substring($item.Source.IndexOf('/') + 1))"
    if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
        throw "A required RTL-SDR runtime file is missing from the verified packages: $($item.Source)."
    }
    $destination = Join-Path $decoderRoot $item.Destination
    New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
    Copy-Item -LiteralPath $sourcePath -Destination $destination -Force
    $runtimeFiles[$item.Destination.Replace('\', '/')] = (Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant()
}

$licenseMap = @(
    @{ Package = 'soapysdr'; SourceLicense = 'SoapySDR-soapy-sdr-0.8.1/LICENSE_1_0.txt'; Name = 'airframes-soapysdr-BSL-1.0.txt' },
    @{ Package = 'soapysdr-module-rtlsdr'; SourceLicense = 'SoapyRTLSDR-soapy-rtlsdr-0.3.4/LICENSE.txt'; Name = 'airframes-soapyrtlsdr-MIT.txt' },
    @{ Package = 'rtl-sdr'; SourceLicense = 'rtl-sdr-2.0.3/COPYING'; Name = 'airframes-rtl-sdr-GPL-2.0-LGPL-2.1.txt' },
    @{ Package = 'libusb'; SourceLicense = 'libusb-1.0.29/COPYING'; Name = 'airframes-libusb-LGPL-2.1.txt' }
)
$licenseHashes = [ordered]@{}
foreach ($item in $licenseMap) {
    $package = $stagedPackages | Where-Object id -eq $item.Package | Select-Object -First 1
    $sourcePath = Join-Path $sourceRoot "$($item.Package)/upstream-source/$($item.SourceLicense)"
    if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
        throw "The verified $($item.Package) artifact is missing licence text $($item.File)."
    }
    $destination = Join-Path $noticeRoot $item.Name
    Copy-Item -LiteralPath $sourcePath -Destination $destination -Force
    $licenseHashes[$item.Name] = (Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant()
}

$provenance = [ordered]@{
    product = 'Relocatable SoapySDR RTL-SDR runtime for Airframes xng'
    architecture = 'win-64'
    runtime_root = 'runtime/decoder/xng/soapy/Library'
    required_environment = [ordered]@{
        SOAPY_SDR_ROOT = 'runtime/decoder/xng/soapy/Library'
        PATH = 'prepend runtime/decoder/xng/soapy/Library/bin'
        plugin_directory = 'runtime/decoder/xng/soapy/Library/lib/SoapySDR/modules0.8'
    }
    hardware_prerequisites = @(
        'An RTL-SDR compatible USB device with a working WinUSB driver; no driver is installed or changed by this staging script.',
        'Microsoft Visual C++ 2015-2022 x64 runtime version 14.44.35208 or newer, or an equivalent runtime supplied by the packaged application.'
    )
    verification = 'Validated with xng v0.35.1 `devices` on Windows with no SDR attached: it loaded SoapySDR and the RTL module, reported no SDR devices, and exited 0. No radio driver or system-wide SDR install was changed.'
    packages = @($stagedPackages)
    runtime_file_sha256 = $runtimeFiles
    licence_file_sha256 = $licenseHashes
    licence_files = @($licenseMap | ForEach-Object { "runtime/licences/decoder-components/$($_.Name)" })
    source_material = 'runtime/source/airframes-soapy-rtl/'
}
$provenancePath = Join-Path $workspace 'runtime/decoder/xng/soapy/provenance.json'
$provenance | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $provenancePath -Encoding utf8

$buildGuide = @'
# Airframes SoapySDR and RTL-SDR source bundle

This directory contains the upstream source archives and the exact Conda package recipe metadata and patch files used to stage the Windows x64 DLL subset. `../../decoder/xng/soapy/provenance.json` records each Conda artifact SHA-256, each selected DLL SHA-256, the source archive SHA-256 values, the source feedstock commit and the required licence notices.

## Rebuild inputs

- SoapySDR 0.8.1, BSL-1.0: upstream archive `SoapySDR-0.8.1.tar.gz`; conda-forge feedstock commit `22a021b643a2ec3aa328139f0791fcbc082defa1`.
- SoapyRTLSDR 0.3.4, MIT: upstream archive `SoapyRTLSDR-0.3.4.tar.gz`; conda-forge feedstock commit `0d3c71838b8ccc4c567a9971c93426f30e8ea001`; source and Windows x64 recipe metadata are retained under `soapysdr-module-rtlsdr/`.
- rtl-sdr 2.0.3, GPL-2.0-or-later AND LGPL-2.1-or-later: upstream archive `rtl-sdr-2.0.3.tar.gz`; conda-forge feedstock commit `51c37704dc811ee821f8d4a5a36e1aad5dfbb987`. The feedstock patch files are under `rtl-sdr/conda-recipe/`.
- libusb 1.0.29, LGPL-2.1-or-later: upstream archive `libusb-1.0.29.tar.bz2`; conda-forge feedstock commit `261c03536f9ea1e4947a7d674e1da15bfb470b9c`.

The package recipe and Windows build requirements are retained under each component's `conda-recipe/` directory. Rebuild with a Windows x64 Conda build environment using those recipes and the matching feedstock revisions; the RTL-SDR and SoapySDR recipes include source patches that must be applied. Preserve the resulting package versions and hashes in the provenance manifest, and compare each selected output DLL against the recorded runtime hashes before replacing a staged runtime.

The current staging validation ran `xng devices` with `SOAPY_SDR_ROOT` pointing at the relocated `Library` folder and its `bin` directory prepended to `PATH`. It loaded SoapySDR and the RTL-SDR module, reported that no device was attached, and exited 0. No source rebuild or physical USB radio check was performed.

## Runtime requirements

Set `SOAPY_SDR_ROOT` to `runtime/decoder/xng/soapy/Library` and prepend `runtime/decoder/xng/soapy/Library/bin` to the child decoder's `PATH`. The RTL-SDR module is under `Library/lib/SoapySDR/modules0.8`. A compatible WinUSB driver and Microsoft Visual C++ 2015-2022 x64 runtime 14.44.35208 or newer are required. This source/runtime bundle does not install or change a USB driver or system-wide software.
'@
$buildGuidePath = Join-Path $sourceRoot 'BUILDING.md'
Set-Content -LiteralPath $buildGuidePath -Value $buildGuide -Encoding utf8

[pscustomobject]@{
    runtime_root = $decoderRoot
    runtime_files = $runtimeFiles
    provenance = $provenancePath
    package_count = $stagedPackages.Count
    source_material = $sourceRoot
} | Format-List
