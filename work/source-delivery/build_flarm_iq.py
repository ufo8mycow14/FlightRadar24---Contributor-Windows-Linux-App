"""Build the Windows-only FLARM RTL-SDR capture helper from pinned project sources."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
SOURCE_ARCHIVE = ROOT / 'work/dump1090-source.zip'
SOURCE_ARCHIVE_SHA256 = 'b5d0b606965eaeada24a8c67aa4ec3b2227f6857954b1500b61f2412987eccb5'
DECODER_SOURCE = ROOT / 'work/decoder-source/gvanem-Dump1090-6a8abff/src'
RTL_DIR = DECODER_SOURCE / 'externals/RTLSDR'
HELPER_SOURCE = ROOT / 'work/source-delivery/flarm-iq.c'
DSP_SOURCE = ROOT / 'work/source-delivery/flarm_dsp.c'
DSP_HEADER = ROOT / 'work/source-delivery/flarm_dsp.h'
IDENTITY_SOURCE = ROOT / 'work/source-delivery/flarm-iq-identity.inc'
IDENTITY_HEADER = ROOT / 'work/source-delivery/flarm-iq-identity.h'
RTL_ARCHIVE_ROOT = 'gvanem-Dump1090-6a8abff/src/externals/RTLSDR/'
OUTPUT = ROOT / 'work/runtime/decoder/flarm-iq.exe'
PROVENANCE = ROOT / 'work/runtime/decoder/flarm-iq-provenance.json'


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def visual_studio_tools() -> tuple[Path, Path]:
    vswhere = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / (
        'Microsoft Visual Studio/Installer/vswhere.exe')
    result = subprocess.run(
        [str(vswhere), '-latest', '-products', '*', '-property', 'installationPath'],
        check=True, capture_output=True, text=True,
    )
    install = Path(result.stdout.strip())
    if not install:
        raise RuntimeError('Visual Studio C++ Build Tools were not found.')
    environment = install / 'Common7/Tools/VsDevCmd.bat'
    compiler = install / 'VC/Tools/MSVC'
    if not environment.is_file() or not compiler.is_dir():
        raise RuntimeError('The Visual Studio C++ x64 compiler is incomplete.')
    return environment, compiler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    parser.add_argument('--raw-only', action='store_true',
                        help='build a development capture probe without the decoder; never used for a release')
    args = parser.parse_args()

    if sha256(SOURCE_ARCHIVE) != SOURCE_ARCHIVE_SHA256:
        raise RuntimeError('The pinned Dump1090 source archive hash does not match.')
    required = [HELPER_SOURCE, IDENTITY_SOURCE, IDENTITY_HEADER,
                RTL_DIR / 'librtlsdr.c', RTL_DIR / 'trace.c',
                RTL_DIR / 'tuner_e4k.c', RTL_DIR / 'tuner_fc001x.c',
                RTL_DIR / 'tuner_fc2580.c', RTL_DIR / 'tuner_r82xx.c',
                *RTL_DIR.glob('*.h')]
    use_dsp = DSP_SOURCE.is_file() and DSP_HEADER.is_file()
    if not use_dsp and not args.raw_only:
        raise RuntimeError('The FLARM DSP module is required for the release helper; use --raw-only only for local capture smoke tests.')
    if DSP_SOURCE.exists() != DSP_HEADER.exists():
        raise RuntimeError('The FLARM DSP source and header must be supplied together.')
    if use_dsp:
        required.extend([DSP_SOURCE, DSP_HEADER])
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise RuntimeError('Missing pinned helper build inputs: ' + ', '.join(missing))

    rtl_sources = [path for path in required if path.parent == RTL_DIR]
    with ZipFile(SOURCE_ARCHIVE) as archive:
        members = set(archive.namelist())
        for source in rtl_sources:
            member = RTL_ARCHIVE_ROOT + source.name
            if member not in members or hashlib.sha256(archive.read(member)).hexdigest() != sha256(source):
                raise RuntimeError(f'Extracted RTL-SDR source does not match the pinned archive: {member}')

    environment, _ = visual_studio_tools()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    sources = [HELPER_SOURCE, RTL_DIR / 'trace.c',
               RTL_DIR / 'tuner_e4k.c', RTL_DIR / 'tuner_fc001x.c',
               RTL_DIR / 'tuner_fc2580.c', RTL_DIR / 'tuner_r82xx.c']
    if use_dsp:
        sources.append(DSP_SOURCE)

    libraries = ('advapi32.lib ole32.lib setupapi.lib shlwapi.lib winmm.lib '
                 'winusb.lib cfgmgr32.lib user32.lib')
    output = args.output.resolve()
    provenance_path = PROVENANCE if output == OUTPUT.resolve() else output.with_name(
        output.stem + '-provenance.json')
    flags = [
        'cl.exe', '/nologo', '/O2', '/W3', '/MT', '/Brepro',
        '/D_CRT_SECURE_NO_WARNINGS', '/D_CRT_NONSTDC_NO_WARNINGS',
        '/Drtlsdr_STATIC', f'/I"{RTL_DIR}"',
    ]
    if use_dsp:
        flags.extend([f'/I"{DSP_SOURCE.parent}"', '/DFRW_FLARM_DSP=1'])
    with tempfile.TemporaryDirectory(prefix='frw-flarm-build-') as temporary:
        temporary_dir = Path(temporary)
        object_dir = temporary_dir / 'obj'
        object_dir.mkdir()
        librtlsdr_source = temporary_dir / 'librtlsdr-flarm-iq.c'
        librtlsdr_source.write_bytes(
            b'#line 1 "librtlsdr.c"\n' +
            (RTL_DIR / 'librtlsdr.c').read_bytes() + b'\n' + IDENTITY_SOURCE.read_bytes())
        sources.insert(1, librtlsdr_source)
        flags.extend([f'/I"{IDENTITY_HEADER.parent}"', f'/I"{DSP_SOURCE.parent}"'])
        flags.extend(f'"{source}"' for source in sources)
        flags.extend([f'/Fo{object_dir}\\'])
        flags.extend(['/link', '/SUBSYSTEM:CONSOLE', '/Brepro',
                      f'/OUT:"{output}"', *libraries.split()])
        command = ' '.join(flags)
        command_file = temporary_dir / 'build.cmd'
        command_file.write_text(
            '@echo off\r\n'
            f'call "{environment}" -arch=x64 -host_arch=x64\r\n'
            'if errorlevel 1 exit /b %errorlevel%\r\n'
            f'cd /d "{object_dir}"\r\n'
            f'{command}\r\n'
            'exit /b %errorlevel%\r\n',
            encoding='ascii',
        )
        subprocess.run(['cmd.exe', '/d', '/c', str(command_file)], check=True)

    try:
        output_record = output.relative_to(ROOT).as_posix()
    except ValueError:
        output_record = str(output)
    provenance = {
        'schema_version': 1,
        'platform': 'Windows x64',
        'source_archive': 'work/dump1090-source.zip',
        'source_archive_sha256': SOURCE_ARCHIVE_SHA256,
        'helper_source': 'work/source-delivery/flarm-iq.c',
        'helper_source_sha256': sha256(HELPER_SOURCE),
        'identity_accessor': 'work/source-delivery/flarm-iq-identity.inc',
        'identity_accessor_sha256': sha256(IDENTITY_SOURCE),
        'identity_header': 'work/source-delivery/flarm-iq-identity.h',
        'identity_header_sha256': sha256(IDENTITY_HEADER),
        'rtl_sdr_sources': {
            source.name: sha256(source)
            for source in rtl_sources if source.suffix.lower() == '.c'
        },
        'rtl_sdr_headers': {
            source.name: sha256(source)
            for source in rtl_sources if source.suffix.lower() == '.h'
        },
        'dsp_source': ('work/source-delivery/flarm_dsp.c' if use_dsp else None),
        'dsp_source_sha256': sha256(DSP_SOURCE) if use_dsp else None,
        'dsp_header': 'work/source-delivery/flarm_dsp.h' if use_dsp else None,
        'dsp_header_sha256': sha256(DSP_HEADER) if use_dsp else None,
        'compiler': 'Microsoft Visual C++ x64 from installed Visual Studio Build Tools',
        'compiler_version': sorted((Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) /
                                   'Microsoft Visual Studio/2022/BuildTools/VC/Tools/MSVC').iterdir())[-1].name,
        'build_script': 'work/source-delivery/build_flarm_iq.py',
        'build_script_sha256': sha256(Path(__file__).resolve()),
        'license_notices': 'work/runtime/licences/decoder-components/flarm-helper-notices.txt',
        'license_notices_sha256': sha256(ROOT / 'work/runtime/licences/decoder-components/flarm-helper-notices.txt'),
        'build_command': 'cl /O2 /W3 /MT /Brepro /Drtlsdr_STATIC [helper + pinned RTL-SDR sources] /link /Brepro [Windows USB libraries]',
        'output': output_record,
        'output_sha256': sha256(output),
        'bundled_external_dlls': [],
        'capture_mode': 'demod-binary' if use_dsp else 'FIQ1 IQ capture only',
    }
    provenance_path.write_text(json.dumps(provenance, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(provenance, indent=2))


if __name__ == '__main__':
    main()
