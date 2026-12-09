[CmdletBinding()]
param(
    [switch]$Stage,
    [string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
$repository = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$rtlRoot = Join-Path $repository 'work/decoder-source/gvanem-Dump1090-6a8abff/src/externals/RTLSDR'
$rtlArchive = Join-Path $repository 'work/dump1090-source.zip'
$soapyArchive = Join-Path $repository 'work/airframes-decoders/sources/airframes-soapy-rtl/SoapyRTLSDR-0.3.4.tar.gz'
$soapyRoot = Join-Path $repository 'work/airframes-decoders/staging/conda-forge-soapy-rtlsdr/soapysdr/payload/Library'
$xng = Join-Path $repository 'work/airframes-decoders/runtime/decoder/xng/xng.exe'
$expectedRtlArchive = 'b5d0b606965eaeada24a8c67aa4ec3b2227f6857954b1500b61f2412987eccb5'
$expectedSoapyArchive = '1602035b849bca2e9c189712a08d22dc0c7c3a936f9063ac9851bf3229d4460e'
$rtlSources = @('librtlsdr.c','trace.c','tuner_e4k.c','tuner_fc001x.c','tuner_fc2580.c','tuner_r82xx.c')
$rtlHashes = @{
    'librtlsdr.c' = '625f5a16a11ab2362ad00420c35cbec1e676260ac23a8df3619099dc8e551f3c'
    'trace.c' = 'a1914cded4bf57310e8ab948e2d00161a17a9f7a3aeb51f29b5634cd7a3fee6e'
    'tuner_e4k.c' = 'fbc168967ed6c82ef9055cb44b24999e39649ba86c9bda69c3d19be33bfa3f23'
    'tuner_fc001x.c' = '6125d6c5de158f917dffb6cef53e92279c2a69bfa89f0e681775a0cc205f2346'
    'tuner_fc2580.c' = '1e81a7924278084d9ffec58fce3cd86c0635eac61d64b068d42f52c290cfcbd4'
    'tuner_r82xx.c' = '3a8395959c3c3375bbab5fdd56f38ae4e2f15ff2f3d442d8a4d0703cec5a7cc3'
    'rtl-sdr_export.h' = 'dad8d49c7b46ba05bb3b6bb2a5cec6022df98a53b9d69df139db055845bd1241'
    'rtl-sdr.h' = '9e14cf110791b9ed4810c63291c1521d6fb8213c599e1a369b9adce378759c81'
    'rtlsdr_i2c.h' = '8d9a2451acd19f474bec3c58b094528ea8410523767f227750c07fb84c039b4c'
    'trace.h' = 'f063ae0a303151741435ba4f6f3ea937b1cf5e7d6e3b87f881aeb42211c38062'
    'tuner_e4k.h' = '72432cf9e27e05c5b55768fb8f1c05b7bfe3dc4e0ee2912d675615cd637acd1f'
    'tuner_fc001x.h' = '88e7da7235b0134c22721e940217e95a31f5759bced0793ac8068a27cf8de2b0'
    'tuner_fc2580.h' = 'a0148cffb4627df61eed8a7d2da0c14c5537106ea25bacb8dbe423b46732b095'
    'tuner_r82xx.h' = '200465ab7374a8fa5f960911add5dc4b981e6909693f3bf6ad2622fd8462efc5'
    'version.h' = '76302565773aa57a7dad8d5eed6884424d3f85dcbad1a3f6b998c12ee9622cc6'
}
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$install = (& $vswhere -latest -products '*' -property installationPath).Trim()
if (-not $install) { throw 'Visual Studio Build Tools were not found.' }
$vsdev = Join-Path $install 'Common7/Tools/VsDevCmd.bat'
$cmake = Get-ChildItem (Join-Path $install 'Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe') -ErrorAction Stop
$ninja = Get-ChildItem (Join-Path $install 'Common7/IDE/CommonExtensions/Microsoft/CMake/Ninja/ninja.exe') -ErrorAction Stop
$tar = (Get-Command tar.exe -ErrorAction Stop).Source

function Get-Sha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Assert-Count([string]$Text, [string]$Needle, [int]$Expected, [string]$What) {
    $actual = ([regex]::Matches($Text, [regex]::Escape($Needle))).Count
    if ($actual -ne $Expected) { throw "Expected $Expected occurrence(s) of $What, found $actual." }
}

if ((Get-Sha256 $rtlArchive) -ne $expectedRtlArchive) { throw 'Pinned WinUSB RTL source archive hash mismatch.' }
if ((Get-Sha256 $soapyArchive) -ne $expectedSoapyArchive) { throw 'Pinned SoapyRTLSDR 0.3.4 source hash mismatch.' }
foreach ($name in $rtlHashes.Keys) {
    $path = Join-Path $rtlRoot $name
    if ((Get-Sha256 $path) -ne $rtlHashes[$name]) { throw "Pinned WinUSB source mismatch: $name" }
}

$tempRoot = Join-Path $env:TEMP ('frw-soapy-stable-' + [guid]::NewGuid().ToString('N'))
$sourceRoot = Join-Path $tempRoot 'source'
$buildRoot = Join-Path $tempRoot 'build'
New-Item -ItemType Directory -Path $sourceRoot, $buildRoot -Force | Out-Null
try {
    & $tar -xzf $soapyArchive -C $sourceRoot
    if ($LASTEXITCODE -ne 0) { throw 'Could not extract pinned SoapyRTLSDR source.' }
    $upstream = Join-Path $sourceRoot 'SoapyRTLSDR-soapy-rtlsdr-0.3.4'
    if (-not (Test-Path (Join-Path $upstream 'Settings.cpp'))) { throw 'Pinned SoapyRTLSDR source is incomplete.' }

    $identityHeader = Join-Path $repository 'work/source-delivery/soapy-stable-identity.h'
    $identityC = Join-Path $repository 'work/source-delivery/soapy-stable-identity.c'
    $identityInc = Join-Path $repository 'work/source-delivery/soapy-stable-identity.inc'
    foreach ($path in @($identityHeader,$identityC,$identityInc)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing stable identity source: $path" }
    }
    Copy-Item -LiteralPath $identityHeader -Destination (Join-Path $upstream 'soapy-stable-identity.h')
    Copy-Item -LiteralPath $identityC -Destination (Join-Path $upstream 'soapy-stable-identity.c')
    Copy-Item -LiteralPath (Join-Path $repository 'work/source-delivery/soapy-stable-registration.cpp') `
        -Destination (Join-Path $upstream 'Registration.cpp')

    $settingsPath = Join-Path $upstream 'Settings.cpp'
    $settings = [IO.File]::ReadAllText($settingsPath).Replace("`r`n", "`n")
    $settings = $settings.Replace('#include "SoapyRTLSDR.hpp"', "#include `"SoapyRTLSDR.hpp`"`n#include `"soapy-stable-identity.h`"")
    $oldOpen = @'
    //if a serial is not present, then findRTLSDR had zero devices enumerated
    if (args.count("serial") == 0) throw std::runtime_error("No RTL-SDR devices found!");

    const auto serial = args.at("serial");
    deviceId = rtlsdr_get_index_by_serial(serial.c_str());
    if (deviceId < 0) throw std::runtime_error("rtlsdr_get_index_by_serial("+serial+") - " + std::to_string(deviceId));

    if (args.count("tuner") != 0) tunerType = rtlStringToTuner(args.at("tuner"));
    SoapySDR_logf(SOAPY_SDR_DEBUG, "RTL-SDR Tuner type: %s", rtlTunerToString(tunerType).c_str());

    SoapySDR_logf(SOAPY_SDR_DEBUG, "RTL-SDR opening device %d", deviceId);
    if (rtlsdr_open(&dev, deviceId) != 0) {
        throw std::runtime_error("Unable to open RTL-SDR device");
    }
'@ -replace "`r`n", "`n"
    $newOpen = @'
    if (args.count("device_key") == 0)
        throw std::runtime_error("A stable RTL-SDR device_key is required.");
    const auto deviceKey = args.at("device_key");
    SoapySDR_logf(SOAPY_SDR_DEBUG, "RTL-SDR opening stable device key %s", deviceKey.c_str());
    deviceId = frw_rtlsdr_open_by_key(&dev, deviceKey.c_str());
    if (deviceId < 0 || dev == nullptr)
        throw std::runtime_error("The selected RTL-SDR stable key is missing, ambiguous, or changed during open.");
    tunerType = rtlsdr_get_tuner_type(dev);
    SoapySDR_logf(SOAPY_SDR_DEBUG, "RTL-SDR Tuner type: %s", rtlTunerToString(tunerType).c_str());
'@ -replace "`r`n", "`n"
    Assert-Count $settings $oldOpen 1 'serial-only constructor block'
    $settings = $settings.Replace($oldOpen, $newOpen)
    [IO.File]::WriteAllText($settingsPath, $settings, [Text.UTF8Encoding]::new($false))

    $rtlSource = [IO.File]::ReadAllText((Join-Path $rtlRoot 'librtlsdr.c')).Replace("`r`n", "`n")
    $rtlSource = $rtlSource.Replace('#include "rtl-sdr.h"', "#include `"rtl-sdr.h`"`n#include `"soapy-stable-identity.h`"")
    $openSignature = 'int rtlsdr_open (rtlsdr_dev_t **out_dev, uint32_t index)'
    Assert-Count $rtlSource $openSignature 1 'upstream RTL open signature'
    $rtlSource = $rtlSource.Replace($openSignature, 'static int rtlsdr_open_expected (rtlsdr_dev_t **out_dev, uint32_t index, const char *expected_key)')
    $deviceCheck = "  if (List_Devices(index, &found) < 0 || !found.DevicePath[0])`n     goto err;"
    Assert-Count $rtlSource $deviceCheck 1 'upstream open-time device-path selection'
    $boundCheck = $deviceCheck + @'

  if (expected_key)
  {
    char actual_key[69];
    if (frw_rtlsdr_key_from_path(found.DevicePath, actual_key) != 0 ||
        strcmp(actual_key, expected_key) != 0)
    {
      last_error = ERROR_DEVICE_NOT_CONNECTED;
      goto err;
    }
  }
'@ -replace "`r`n", "`n"
    $rtlSource = $rtlSource.Replace($deviceCheck, $boundCheck)
    $mergedSource = '#line 1 "librtlsdr.c"' + "`n" + $rtlSource + "`n" + [IO.File]::ReadAllText($identityInc)
    $mergedPath = Join-Path $upstream 'librtlsdr-stable.c'
    [IO.File]::WriteAllText($mergedPath, $mergedSource, [Text.UTF8Encoding]::new($false))

    $cmakeText = @'
cmake_minimum_required(VERSION 3.15)
project(SoapyRTLSDRStable VERSION 1.0.0 LANGUAGES C CXX)
find_package(SoapySDR 0.8 CONFIG REQUIRED)
if(NOT RTLSDR_SOURCE_DIR)
  message(FATAL_ERROR "RTLSDR_SOURCE_DIR is required")
endif()
if(NOT FRW_SOURCE_DIR)
  message(FATAL_ERROR "FRW_SOURCE_DIR is required")
endif()
add_library(rtlsdrStableSupport MODULE
  SoapyRTLSDR.hpp Registration.cpp Settings.cpp Streaming.cpp
  soapy-stable-identity.c
  librtlsdr-stable.c
  "${RTLSDR_SOURCE_DIR}/trace.c"
  "${RTLSDR_SOURCE_DIR}/tuner_e4k.c"
  "${RTLSDR_SOURCE_DIR}/tuner_fc001x.c"
  "${RTLSDR_SOURCE_DIR}/tuner_fc2580.c"
  "${RTLSDR_SOURCE_DIR}/tuner_r82xx.c")
target_include_directories(rtlsdrStableSupport PRIVATE
  "${RTLSDR_SOURCE_DIR}" "${FRW_SOURCE_DIR}")
target_compile_definitions(rtlsdrStableSupport PRIVATE
  rtlsdr_STATIC HAS_RTLSDR_SET_BIAS_TEE HAS_RTLSDR_SET_DITHERING)
target_compile_options(rtlsdrStableSupport PRIVATE /W3 /wd4244 /wd4267)
target_link_options(rtlsdrStableSupport PRIVATE /Brepro)
target_link_libraries(rtlsdrStableSupport PRIVATE SoapySDR
  advapi32 ole32 setupapi shlwapi winmm winusb cfgmgr32 user32)
set_target_properties(rtlsdrStableSupport PROPERTIES
  PREFIX "" OUTPUT_NAME "rtlsdrStableSupport")
'@
    [IO.File]::WriteAllText((Join-Path $upstream 'CMakeLists.txt'), $cmakeText, [Text.UTF8Encoding]::new($false))

    $vsdev = $vsdev.Replace('\','/')
    $cmakeCommand = '"' + $cmake.FullName + '" -S "' + $upstream + '" -B "' + $buildRoot + '" -G Ninja' +
        ' -DSoapySDR_DIR="' + (Join-Path $soapyRoot 'cmake').Replace('\','/') + '"' +
        ' -DRTLSDR_SOURCE_DIR="' + $rtlRoot.Replace('\','/') + '"' +
        ' -DFRW_SOURCE_DIR="' + (Join-Path $repository 'work/source-delivery').Replace('\','/') + '"' +
        ' -DCMAKE_C_FLAGS="/experimental:deterministic /pathmap:' + $tempRoot.Replace('\','/') + '=."' +
        ' -DCMAKE_CXX_FLAGS="/experimental:deterministic /pathmap:' + $tempRoot.Replace('\','/') + '=."' +
        ' -DCMAKE_BUILD_TYPE=Release' +
        ' -DCMAKE_MAKE_PROGRAM="' + $ninja.FullName + '"'
    $buildCmd = Join-Path $tempRoot 'build.cmd'
    $lines = @('@echo off', ('call "' + $vsdev + '" -arch=x64 -host_arch=x64'),
        'if errorlevel 1 exit /b %errorlevel%', $cmakeCommand,
        'if errorlevel 1 exit /b %errorlevel%', ('"' + $cmake.FullName + '" --build "' + $buildRoot + '" --config Release'),
        'exit /b %errorlevel%')
    [IO.File]::WriteAllText($buildCmd, ($lines -join "`r`n") + "`r`n", [Text.UTF8Encoding]::new($false))
    & cmd.exe /d /c $buildCmd
    if ($LASTEXITCODE -ne 0) { throw "Stable Soapy RTL-SDR module build failed with exit code $LASTEXITCODE." }
    $builtModule = Join-Path $buildRoot 'rtlsdrStableSupport.dll'
    if (-not (Test-Path -LiteralPath $builtModule -PathType Leaf)) { throw 'CMake did not produce rtlsdrStableSupport.dll.' }

    $testExe = Join-Path $tempRoot 'test-soapy-stable-identity.exe'
    $testCmd = Join-Path $tempRoot 'test.cmd'
    $testSource = Join-Path $repository 'work/source-delivery/test_soapy_stable_identity.c'
    $testCompile = 'cl.exe /nologo /W3 /MT /Drtlsdr_STATIC /I"' + $rtlRoot + '" /I"' +
        (Join-Path $repository 'work/source-delivery') + '" "' + $identityC + '" "' + $testSource +
        '" /link /OUT:"' + $testExe + '" advapi32.lib'
    $testLines = @('@echo off', ('call "' + $install.Replace('\','/') + '/Common7/Tools/VsDevCmd.bat" -arch=x64 -host_arch=x64'),
        'if errorlevel 1 exit /b %errorlevel%', $testCompile,
        'if errorlevel 1 exit /b %errorlevel%', ('"' + $testExe + '"'), 'exit /b %errorlevel%')
    [IO.File]::WriteAllText($testCmd, ($testLines -join "`r`n") + "`r`n", [Text.UTF8Encoding]::new($false))
    & cmd.exe /d /c $testCmd
    if ($LASTEXITCODE -ne 0) { throw "Native stable-key tests failed with exit code $LASTEXITCODE." }

    $verifyExe = Join-Path $tempRoot 'verify-stable-soapy-module.exe'
    $verifySource = Join-Path $repository 'work/source-delivery/verify_stable_soapy_module.cpp'
    $soapyInclude = Join-Path $soapyRoot 'include'
    $soapyImport = Join-Path $soapyRoot 'lib/SoapySDR.lib'
    $verifyCompile = 'cl.exe /nologo /EHsc /std:c++17 /MD /I"' + $soapyInclude + '" "' +
        $verifySource + '" /link /OUT:"' + $verifyExe + '" "' + $soapyImport + '"'
    $verifyCmd = Join-Path $tempRoot 'verify-module.cmd'
    $verifyLines = @('@echo off', ('call "' + $install.Replace('\','/') + '/Common7/Tools/VsDevCmd.bat" -arch=x64 -host_arch=x64'),
        'if errorlevel 1 exit /b %errorlevel%', $verifyCompile,
        'if errorlevel 1 exit /b %errorlevel%', ('"' + $verifyExe + '" "' + $builtModule + '"'), 'exit /b %errorlevel%')
    [IO.File]::WriteAllText($verifyCmd, ($verifyLines -join "`r`n") + "`r`n", [Text.UTF8Encoding]::new($false))
    $priorPath = $env:PATH
    try {
        $env:PATH = (Join-Path $soapyRoot 'bin') + ';' + $priorPath
        & cmd.exe /d /c $verifyCmd
        if ($LASTEXITCODE -ne 0) { throw "Stable Soapy registration verification failed with exit code $LASTEXITCODE." }
    }
    finally { $env:PATH = $priorPath }

    $probeRoot = if ($Stage) { Join-Path $repository 'work/airframes-decoders/runtime/decoder/xng/soapy/Library' } else { $soapyRoot }
    $probeModulePath = if ($Stage) { Join-Path $probeRoot 'lib/SoapySDR/modules0.8' } else { $buildRoot }
    $previousRoot = $env:SOAPY_SDR_ROOT
    $previousPluginPath = $env:SOAPY_SDR_PLUGIN_PATH
    $previousPath = $env:PATH
    try {
        $env:SOAPY_SDR_ROOT = $probeRoot
        $env:SOAPY_SDR_PLUGIN_PATH = $probeModulePath
        $env:PATH = (Join-Path $probeRoot 'bin') + ';' + $previousPath
        $probeOutput = @(& $xng devices 'driver=rtlsdr-stable' -vv 2>&1 | ForEach-Object { $_.ToString() })
        $probeExit = $LASTEXITCODE
    }
    finally {
        $env:SOAPY_SDR_ROOT = $previousRoot
        $env:SOAPY_SDR_PLUGIN_PATH = $previousPluginPath
        $env:PATH = $previousPath
    }
    $probeText = $probeOutput -join "`n"
    if ($probeExit -ne 0 -or $probeText -match 'SoapySDR::loadModule.*failed|\[ERROR\]') {
        throw "xng did not load the stable module cleanly: $probeText"
    }

    $moduleHash = Get-Sha256 $builtModule
    $deliverySources = @('soapy-stable-registration.cpp','soapy-stable-identity.h',
        'soapy-stable-identity.c','soapy-stable-identity.inc','build_stable_soapy_rtlsdr.ps1',
        'test_soapy_stable_identity.c','verify_stable_soapy_module.cpp')
    $deliverySourceHashes = @{}
    foreach ($name in $deliverySources) {
        $sourcePath = Join-Path $repository "work/source-delivery/$name"
        $deliverySourceHashes[$name] = Get-Sha256 $sourcePath
    }
    $manifest = [ordered]@{
        schema_version = 1
        component_id = 'frw-soapy-rtlsdr-stable-win-x64'
        version = '1.0.0'
        architecture = 'win-x64'
        upstream = [ordered]@{
            soapyrtlsdr_version = '0.3.4'
            soapyrtlsdr_archive_sha256 = $expectedSoapyArchive
            rtl_sdr_source_archive_sha256 = $expectedRtlArchive
            rtl_sdr_backend = 'gvanem-Dump1090-6a8abff WinUSB/SetupAPI librtlsdr'
            source_hashes = $rtlHashes
        delivery_source_hashes = $deliverySourceHashes
        }
        selector_contract = 'driver=rtlsdr-stable,device_key=rtl:<SHA-256 of raw SetupAPI DevicePath>'
        open_binding = 'key is rechecked against found.DevicePath inside rtlsdr_open_expected immediately before Open_Device uses that same DevicePath'
        module_sha256 = $moduleHash
        runtime_file_sha256 = @{ 'rtlsdrStableSupport.dll' = $moduleHash }
        licences = @('runtime/licences/decoder-components/airframes-soapyrtlsdr-MIT.txt',
            'runtime/licences/decoder-components/flarm-helper-notices.txt',
            'runtime/licences/decoder-components/COPYING-GPL-2.0.txt')
        source_files = @('work/source-delivery/soapy-stable-registration.cpp','work/source-delivery/soapy-stable-identity.h',
            'work/source-delivery/soapy-stable-identity.c','work/source-delivery/soapy-stable-identity.inc',
            'work/source-delivery/build_stable_soapy_rtlsdr.ps1','work/source-delivery/test_soapy_stable_identity.c',
            'work/source-delivery/verify_stable_soapy_module.cpp')
        verification = 'Built with MSVC/CMake/Ninja; native key/reorder tests passed; Soapy loader found the rtlsdr-stable registration; xng devices loaded it with no errors. No finder or physical tuner open was invoked by the registration check.'
        xng_probe = $probeText
    }

    if ($Stage) {
        if (-not $OutputDirectory) {
            $OutputDirectory = Join-Path $repository 'work/airframes-decoders/runtime/decoder/xng/soapy/Library/lib/SoapySDR/modules0.8'
        }
        $OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
        $moduleRoot = [IO.Path]::GetFullPath((Join-Path $repository 'work/airframes-decoders/runtime/decoder/xng/soapy/Library'))
        if (-not $OutputDirectory.StartsWith($moduleRoot, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Staging output must remain inside the app-scoped Soapy runtime root.'
        }
        New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
        $dest = Join-Path $OutputDirectory 'rtlsdrStableSupport.dll'
        Copy-Item -LiteralPath $builtModule -Destination $dest -Force
        $manifest.module_sha256 = Get-Sha256 $dest
        $manifest.runtime_relative_path = 'decoder/xng/soapy/Library/lib/SoapySDR/modules0.8/rtlsdrStableSupport.dll'
        $manifest.verification = 'Built with MSVC/CMake/Ninja; native key/reorder tests passed; xng devices loaded the stable module with no Soapy load errors. This probe did not open a physical tuner.'
        $manifestRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $OutputDirectory)))
        $manifestPath = Join-Path $manifestRoot 'rtlsdr-stable-provenance.json'
        $manifest | ConvertTo-Json -Depth 7 | Set-Content -LiteralPath $manifestPath -Encoding utf8
        Write-Output "STAGED_MODULE=$dest"
        Write-Output "STAGED_SHA256=$($manifest.module_sha256)"
        Write-Output "MANIFEST=$manifestPath"
    }
    else {
        Write-Output "BUILT_MODULE=$builtModule"
        Write-Output "BUILT_SHA256=$moduleHash"
        Write-Output 'Native identity and reordered-inventory tests passed.'
    }
}
finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
}
