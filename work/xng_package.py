"""Pinned xng, SoapySDR/RTL-SDR and licence/source checks for full Windows packages."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

FULL_XNG_WINDOWS_VERSIONS = ('0.19.0', '0.19.1', '0.20.0', '0.20.1', '0.21.0', '0.21.1', '0.22.0', '0.22.1', '0.22.2', '1.0.0', '1.1.0', '2.0.0', '2.1.0', '2.2.0', '2.2.1', '2.3.0', '2.3.1', '2.3.2')
FLARM_WINDOWS_VERSIONS = ('0.16.0', '0.17.0', '0.18.0', '0.18.1', *FULL_XNG_WINDOWS_VERSIONS)
XNG_VERSION = '0.35.1'
XNG_ARCHIVE_SHA256 = 'f1fe72a75e13fe606bb387d4c033ecb73a09e27784763dd674251f25c3fff35c'
XNG_EXECUTABLE_SHA256 = '7130a1323435293fedae2f857d65d9c9705628b2fbd4bef4dafc737ad8d13730'
XNG_LICENSE_HASHES = {
    'xng-LICENSE-APACHE.txt': '3ddf9be5c28fe27dad143a5dc76eea25222ad1dd68934a047064e56ed2fa40c5',
    'xng-LICENSE-MIT.txt': '8036343d5405fc398e099c96a31e12be6c5efa8b65dbfb0b9325978372f2140a',
}
XNG_SOAPY_PACKAGES = {
    'soapysdr': ('0.8.1', '4e8cadd0d2a5f5a161ad43fcff9435813cfcb4bf8f5cd0652adcc7cca0623a35',
                 'a508083875ed75d1090c24f88abef9895ad65f0f1b54e96d74094478f0c400e6', 'SoapySDR-0.8.1.tar.gz'),
    'soapysdr-module-rtlsdr': ('0.3.4', '1078d5a818ec21cdd17a2cb928a8ae4ab326fa9f0b40a5d19c327dbf29c0fb9d',
                               '1602035b849bca2e9c189712a08d22dc0c7c3a936f9063ac9851bf3229d4460e', 'SoapyRTLSDR-0.3.4.tar.gz'),
    'rtl-sdr': ('2.0.3', '02621172bf601934d0f52062394641a340793cf2f117d580271aa8f40c49b98f',
                '23dec530f40456a8396e7c897f313859877e18b4c6432c6d323645871e351f6f', 'rtl-sdr-2.0.3.tar.gz'),
    'libusb': ('1.0.29', '9837f8e8de20b6c9c033561cd33b4554cd551b217e3b8d2862b353ed2c23d8b8',
               '5977fc950f8d1395ccea9bd48c06b3f808fd3c2c961b44b0c2e6e29fc3a70a85', 'libusb-1.0.29.tar.bz2'),
}
XNG_SOAPY_DLL_HASHES = {
    'bin/SoapySDR.dll': '4de99c02d83c465350906481d3558cbae17ee1d73922a6b3c503566c103a7fae',
    'bin/rtlsdr.dll': '20c6c6d5cad339e42d80322b813433b42b17f8963aeab6dbbc72f082860d3ba2',
    'bin/libusb-1.0.dll': '662123a3c5be757040b14b8919959b91944e0c6226781b48c8e7427911c31078',
    'lib/SoapySDR/modules0.8/rtlsdrSupport.dll': '83a29e221323b36116dd6f472487d1d85be7227a12fbd395cca8c85bfba01374',
}
XNG_SOAPY_LICENSES = {
    'airframes-soapysdr-BSL-1.0.txt': 'c9bff75738922193e67fa726fa225535870d2aa1059f91452c411736284ad566',
    'airframes-soapyrtlsdr-MIT.txt': '04fdaeddf37568243786b68b07bd670f83ba3d1a9a1bf9e688c3ed34481086d7',
    'airframes-rtl-sdr-GPL-2.0-LGPL-2.1.txt': 'ab15fd526bd8dd18a9e77ebc139656bf4d33e97fc7238cd11bf60e2b9b8666c6',
    'airframes-libusb-LGPL-2.1.txt': '5df07007198989c622f5d41de8d703e7bef3d0e79d62e24332ee739a452af62a',
}
XNG_SOAPY_LICENSE_ROOT = 'licences/decoder-components'
XNG_SOAPY_SOURCE_ROOT = 'source/airframes-soapy-rtl'
XNG_SOAPY_SOURCE_SHA256 = {details[3]: details[2] for details in XNG_SOAPY_PACKAGES.values()}
XNG_SOAPY_PACKAGE_DIRS = {
    'soapysdr': 'soapysdr',
    'soapysdr-module-rtlsdr': 'soapysdr-module-rtlsdr',
    'rtl-sdr': 'rtl-sdr',
    'libusb': 'libusb',
}
STABLE_MODULE_VERSION = '1.0.0'
STABLE_MODULE_COMPONENT = 'frw-soapy-rtlsdr-stable-win-x64'
STABLE_MODULE_RELATIVE = 'decoder/xng/soapy/Library/lib/SoapySDR/modules0.8/rtlsdrStableSupport.dll'
STABLE_MODULE_SHA256 = '6209ddb75a37851602b7b80866bd5d0e51f4f6175bf0d408936cc39889c17645'
STABLE_SOURCE_ROOT = 'source/airframes-stable-rtlsdr'
STABLE_PROJECT_SOURCE_FILES = {
    'build_stable_soapy_rtlsdr.ps1': '059c2c179b830fde89b8f802f82eb2928fe40a75a37bb4b9da696890b2d685a2',
    'soapy-stable-registration.cpp': '4273879b7d70f10cb19753c547dbcee2e630bfd0c8b398d3df538795f25892cc',
    'soapy-stable-identity.h': '2e6b4e22f3d159bfd489e67b6aaf4414b36f4cd20bea598dbca1a6b7635e4fa8',
    'soapy-stable-identity.c': '5e0e6af6b210323a2d8802e8e8f64759f3cd2afd99d893e7230d9fd0d6fbc18a',
    'soapy-stable-identity.inc': '0a9bcfa4dd74666d92ab88502d35b78e15cf2b3f26d5a788bd2c090fc49c1f2d',
    'test_soapy_stable_identity.c': 'a83e314d0634b74b0f60ad5cd5dac46f1127b1d655ac63b4e86b1448a9be0d7e',
    'verify_stable_soapy_module.cpp': '7251c8779f443f1cc637ef78cc74db147b771e857460cbf10818756be6dcb8be',
}
STABLE_DUMP1090_ARCHIVE_SHA256 = 'b5d0b606965eaeada24a8c67aa4ec3b2227f6857954b1500b61f2412987eccb5'
STABLE_LICENSE_HASHES = {
    'COPYING-GPL-2.0.txt': '231f7edcc7352d7734a96eef0b8030f77982678c516876fcb81e25b32d68564c',
    'flarm-helper-notices.txt': '941a1fbca41ba02cfaa6e56d3d41933834f913ee737baa6da7d1ccc64fa31e60',
}
MSVC_APPLOCAL_VERSION = (14, 44, 35208, 0)
MSVC_APPLOCAL_FILES = ('VCRUNTIME140.dll', 'VCRUNTIME140_1.dll', 'MSVCP140.dll', 'MSVCP140_1.dll', 'MSVCP140_2.dll')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _file_version(path: Path) -> tuple[int, int, int, int]:
    """Read VS_FIXEDFILEINFO without requiring an external PE utility."""
    if os.name != 'nt':
        raise RuntimeError('App-local MSVC runtime version verification requires Windows.')
    import ctypes
    from ctypes import wintypes

    class FixedFileInfo(ctypes.Structure):
        _fields_ = [
            ('dwSignature', wintypes.DWORD), ('dwStrucVersion', wintypes.DWORD),
            ('dwFileVersionMS', wintypes.DWORD), ('dwFileVersionLS', wintypes.DWORD),
            ('dwProductVersionMS', wintypes.DWORD), ('dwProductVersionLS', wintypes.DWORD),
            ('dwFileFlagsMask', wintypes.DWORD), ('dwFileFlags', wintypes.DWORD),
            ('dwFileOS', wintypes.DWORD), ('dwFileType', wintypes.DWORD),
            ('dwFileSubtype', wintypes.DWORD), ('dwFileDateMS', wintypes.DWORD),
            ('dwFileDateLS', wintypes.DWORD),
        ]

    api = ctypes.WinDLL('version', use_last_error=True)
    size_fn = api.GetFileVersionInfoSizeW
    size_fn.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    size_fn.restype = wintypes.DWORD
    get_fn = api.GetFileVersionInfoW
    get_fn.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    get_fn.restype = wintypes.BOOL
    query_fn = api.VerQueryValueW
    query_fn.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]
    query_fn.restype = wintypes.BOOL
    path_text = str(path)
    ignored = wintypes.DWORD()
    size = size_fn(path_text, ctypes.byref(ignored))
    if not size:
        raise RuntimeError(f'The app-local MSVC runtime has no version resource: {path.name}')
    buffer = ctypes.create_string_buffer(size)
    if not get_fn(path_text, 0, size, ctypes.byref(buffer)):
        raise RuntimeError(f'Could not read the app-local MSVC runtime version: {path.name}')
    pointer = ctypes.c_void_p()
    length = wintypes.UINT()
    if not query_fn(ctypes.byref(buffer), '\\', ctypes.byref(pointer), ctypes.byref(length)) or not pointer:
        raise RuntimeError(f'The app-local MSVC runtime version is malformed: {path.name}')
    info = ctypes.cast(pointer, ctypes.POINTER(FixedFileInfo)).contents
    if info.dwSignature != 0xFEEF04BD:
        raise RuntimeError(f'The app-local MSVC runtime version signature is invalid: {path.name}')
    return (info.dwFileVersionMS >> 16, info.dwFileVersionMS & 0xffff,
            info.dwFileVersionLS >> 16, info.dwFileVersionLS & 0xffff)


def validate_app_local_msvc(package: Path) -> dict:
    """Require a sufficiently recent app-local VC runtime for xng/Soapy DLLs."""
    internal = Path(package).resolve() / '_internal'
    versions = {}
    for name in MSVC_APPLOCAL_FILES:
        path = _require_file(internal, name)
        version = _file_version(path)
        if version < MSVC_APPLOCAL_VERSION:
            rendered = '.'.join(map(str, version))
            raise RuntimeError(f'{name} {rendered} is older than required 14.44.35208.0.')
        versions[name] = '.'.join(map(str, version))
    return {'minimum': '.'.join(map(str, MSVC_APPLOCAL_VERSION)), 'files': versions}


def _inside(root: Path, relative: str) -> Path:
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()):
        raise RuntimeError(f'Package path escapes its runtime root: {relative}')
    return path


def _require_file(root: Path, relative: str) -> Path:
    path = _inside(root, relative)
    if not path.is_file():
        raise RuntimeError(f'The verified xng runtime is incomplete: {relative}')
    return path


def validate_xng_runtime(runtime: Path) -> dict:
    """Verify pinned xng, Soapy/RTL DLLs, licences and redistributable sources."""
    runtime = Path(runtime).resolve()
    if not runtime.is_dir():
        raise RuntimeError(f'The xng runtime directory is missing: {runtime}')

    xng = _require_file(runtime, 'decoder/xng/xng.exe')
    xng_provenance = json.loads(_require_file(runtime, 'decoder/xng/provenance.json').read_text(encoding='utf-8'))
    if (xng_provenance.get('product') not in ('xng', 'Airframes xng') or
            xng_provenance.get('version') != XNG_VERSION or
            xng_provenance.get('architecture') != 'x86_64-pc-windows-msvc' or
            xng_provenance.get('archive_sha256') != XNG_ARCHIVE_SHA256 or
            xng_provenance.get('executable_sha256', '').lower() != XNG_EXECUTABLE_SHA256 or
            sha256(xng) != XNG_EXECUTABLE_SHA256):
        raise RuntimeError('The xng executable or provenance does not match the pinned Windows release.')
    _require_file(runtime, 'docs/xng/README.md')
    xng_licenses = {}
    for name, expected in XNG_LICENSE_HASHES.items():
        relative = f'{XNG_SOAPY_LICENSE_ROOT}/{name}'
        path = _require_file(runtime, relative)
        if sha256(path) != expected:
            raise RuntimeError(f'The xng licence notice does not match the pinned SHA-256: {name}')
        xng_licenses[name] = expected

    soapy_provenance_path = _require_file(runtime, 'decoder/xng/soapy/provenance.json')
    soapy = json.loads(soapy_provenance_path.read_text(encoding='utf-8'))
    if (soapy.get('product') != 'Relocatable SoapySDR RTL-SDR runtime for Airframes xng' or
            soapy.get('architecture') != 'win-64' or
            soapy.get('runtime_root') != 'runtime/decoder/xng/soapy/Library' or
            soapy.get('required_environment', {}).get('SOAPY_SDR_ROOT') != 'runtime/decoder/xng/soapy/Library' or
            soapy.get('required_environment', {}).get('PATH') != 'prepend runtime/decoder/xng/soapy/Library/bin' or
            soapy.get('required_environment', {}).get('plugin_directory') !=
            'runtime/decoder/xng/soapy/Library/lib/SoapySDR/modules0.8' or
            soapy.get('source_material') != f'runtime/{XNG_SOAPY_SOURCE_ROOT}/'):
        raise RuntimeError('The Soapy/RTL runtime provenance or loader paths are not supported.')
    packages = soapy.get('packages')
    if not isinstance(packages, list) or len(packages) != len(XNG_SOAPY_PACKAGES):
        raise RuntimeError('The Soapy/RTL provenance does not list the exact pinned packages.')
    package_by_id = {item.get('id'): item for item in packages if isinstance(item, dict)}
    if set(package_by_id) != set(XNG_SOAPY_PACKAGES):
        raise RuntimeError('The Soapy/RTL provenance contains unexpected packages.')
    source_paths = {}
    for package_id, (version, artifact_hash, source_hash, source_file) in XNG_SOAPY_PACKAGES.items():
        item = package_by_id[package_id]
        if (item.get('version') != version or item.get('artifact_sha256') != artifact_hash or
                item.get('sha256') != artifact_hash or item.get('source_sha256') != source_hash or
                item.get('source_sha256_verified') != source_hash):
            raise RuntimeError(f'The Soapy/RTL artifact provenance is not pinned: {package_id}')
        source_archive = item.get('source_archive')
        expected_source_path = f'runtime/{XNG_SOAPY_SOURCE_ROOT}/{source_file}'
        if source_archive != expected_source_path:
            raise RuntimeError(f'The corresponding source archive path is not pinned: {package_id}')
        source_paths[source_file] = source_hash

    file_map = soapy.get('runtime_file_sha256')
    if not isinstance(file_map, dict) or file_map != XNG_SOAPY_DLL_HASHES:
        raise RuntimeError('The Soapy/RTL DLL manifest does not match the pinned files.')
    library = runtime / 'decoder/xng/soapy/Library'
    actual_dll_paths = {
        path.relative_to(library).as_posix()
        for path in library.rglob('*') if path.is_file()
    }
    stable_module_relative = STABLE_MODULE_RELATIVE.removeprefix('decoder/xng/soapy/Library/')
    if actual_dll_paths != set(XNG_SOAPY_DLL_HASHES) | {stable_module_relative}:
        raise RuntimeError('The Soapy/RTL runtime contains unexpected or missing DLLs.')
    for relative, expected in XNG_SOAPY_DLL_HASHES.items():
        if sha256(_require_file(library, relative)) != expected:
            raise RuntimeError(f'The Soapy/RTL DLL does not match the pinned SHA-256: {relative}')
    if sha256(_require_file(library, stable_module_relative)) != STABLE_MODULE_SHA256:
        raise RuntimeError('The stable-key Soapy module DLL does not match its pinned SHA-256.')

    stable_provenance = json.loads(_require_file(runtime, 'decoder/xng/soapy/rtlsdr-stable-provenance.json').read_text(encoding='utf-8'))
    if (stable_provenance.get('schema_version') != 1 or
            stable_provenance.get('component_id') != STABLE_MODULE_COMPONENT or
            stable_provenance.get('version') != STABLE_MODULE_VERSION or
            stable_provenance.get('architecture') != 'win-x64' or
            stable_provenance.get('module_sha256') != STABLE_MODULE_SHA256 or
            stable_provenance.get('runtime_relative_path') != STABLE_MODULE_RELATIVE or
            stable_provenance.get('runtime_file_sha256') != {'rtlsdrStableSupport.dll': STABLE_MODULE_SHA256} or
            stable_provenance.get('selector_contract') != 'driver=rtlsdr-stable,device_key=rtl:<SHA-256 of raw SetupAPI DevicePath>'):
        raise RuntimeError('The stable-key Soapy module provenance does not match its pinned selector contract.')
    expected_stable_licences = {
        f'runtime/{XNG_SOAPY_LICENSE_ROOT}/{name}' for name in
        ('airframes-soapyrtlsdr-MIT.txt', 'flarm-helper-notices.txt', 'COPYING-GPL-2.0.txt')
    }
    if set(stable_provenance.get('licences', [])) != expected_stable_licences:
        raise RuntimeError('The stable-key Soapy module provenance does not list the required licence notices.')
    stable_source_files = stable_provenance.get('source_files')
    if not isinstance(stable_source_files, list) or set(stable_source_files) != {
            f'work/source-delivery/{name}' for name in STABLE_PROJECT_SOURCE_FILES}:
        raise RuntimeError('The stable-key Soapy module source manifest is unexpected.')

    project_root = Path(__file__).resolve().parents[1]
    packaged_source_root = runtime / STABLE_SOURCE_ROOT
    project_source_root = project_root / 'work/source-delivery'
    stable_source_root = packaged_source_root if packaged_source_root.is_dir() else project_source_root
    for name, expected in STABLE_PROJECT_SOURCE_FILES.items():
        path = _require_file(stable_source_root, name)
        if sha256(path) != expected:
            raise RuntimeError(f'The stable-key Soapy module source hash is not pinned: {name}')
    archive_path = (packaged_source_root / 'dump1090-source.zip'
                    if (packaged_source_root / 'dump1090-source.zip').is_file()
                    else project_root / 'work/dump1090-source.zip')
    if not archive_path.is_file() or sha256(archive_path) != STABLE_DUMP1090_ARCHIVE_SHA256:
        raise RuntimeError('The stable-key Soapy module WinUSB source archive does not match its pinned hash.')
    for name, expected in STABLE_LICENSE_HASHES.items():
        relative_notice = f'{XNG_SOAPY_LICENSE_ROOT}/{name}'
        notice_path = runtime / relative_notice
        if not notice_path.is_file():
            notice_path = project_root / 'work/runtime' / relative_notice
        if not notice_path.is_file():
            raise RuntimeError(f'The stable-key Soapy module licence notice is missing: {name}')
        if sha256(notice_path) != expected:
            raise RuntimeError(f'The stable-key Soapy module licence notice does not match the pinned SHA-256: {name}')

    licence_hashes = soapy.get('licence_file_sha256')
    licence_paths = soapy.get('licence_files')
    if not isinstance(licence_hashes, dict) or licence_hashes != XNG_SOAPY_LICENSES:
        raise RuntimeError('The Soapy/RTL licence manifest does not match the pinned notices.')
    expected_licence_paths = sorted(f'runtime/{XNG_SOAPY_LICENSE_ROOT}/{name}' for name in XNG_SOAPY_LICENSES)
    if not isinstance(licence_paths, list) or sorted(licence_paths) != expected_licence_paths:
        raise RuntimeError('The Soapy/RTL provenance does not list the exact required licence notices.')
    soapy_licenses = {}
    for name, expected in XNG_SOAPY_LICENSES.items():
        path = _require_file(runtime, f'{XNG_SOAPY_LICENSE_ROOT}/{name}')
        if sha256(path) != expected:
            raise RuntimeError(f'The Soapy/RTL licence notice does not match the pinned SHA-256: {name}')
        soapy_licenses[name] = expected

    source_root = runtime / XNG_SOAPY_SOURCE_ROOT
    building = _require_file(runtime, f'{XNG_SOAPY_SOURCE_ROOT}/BUILDING.md')
    if not building.stat().st_size:
        raise RuntimeError('The Soapy/RTL source build instructions are empty.')
    for filename, expected in source_paths.items():
        path = _require_file(runtime, f'{XNG_SOAPY_SOURCE_ROOT}/{filename}')
        if sha256(path) != expected:
            raise RuntimeError(f'The Soapy/RTL source archive does not match its pinned SHA-256: {filename}')
    for package_id, directory in XNG_SOAPY_PACKAGE_DIRS.items():
        base = source_root / directory
        if not base.is_dir():
            raise RuntimeError(f'The Soapy/RTL source bundle is missing package sources: {package_id}')
        for required in ('about.json', 'index.json', 'conda-recipe'):
            if not (base / required).exists():
                raise RuntimeError(f'The Soapy/RTL source/recipe is incomplete: {package_id}/{required}')
        recipe = base / 'conda-recipe'
        if not any((recipe / name).is_file() for name in ('meta.yaml', 'recipe.yaml')):
            raise RuntimeError(f'The Soapy/RTL conda recipe is missing: {package_id}')
        if not any((recipe / name).is_file() for name in ('build.sh', 'build.bat', 'bld.bat')):
            raise RuntimeError(f'The Soapy/RTL build instructions are missing: {package_id}')
    source_files = sorted(path.relative_to(source_root).as_posix() for path in source_root.rglob('*') if path.is_file())
    if not source_files:
        raise RuntimeError('The Soapy/RTL matching source bundle is empty.')
    if any(path.is_symlink() or not path.resolve().is_relative_to(source_root.resolve())
           for path in source_root.rglob('*')):
        raise RuntimeError('The Soapy/RTL source bundle contains an unsafe link.')

    return {
        'version': XNG_VERSION,
        'archive_sha256': XNG_ARCHIVE_SHA256,
        'executable_sha256': XNG_EXECUTABLE_SHA256,
        'xng_license_files': xng_licenses,
        'soapysdr_packages': {key: value[0] for key, value in XNG_SOAPY_PACKAGES.items()},
        'soapysdr_dlls': dict(XNG_SOAPY_DLL_HASHES),
        'soapysdr_stable_module': {'path': STABLE_MODULE_RELATIVE, 'sha256': STABLE_MODULE_SHA256},
        'stable_selector_module_sha256': STABLE_MODULE_SHA256,
        'stable_selector_source_sha256': dict(STABLE_PROJECT_SOURCE_FILES),
        'soapysdr_license_files': soapy_licenses,
        'soapysdr_source_files': len(source_files),
        'soapysdr_source_archives': source_paths,
        'app_local_msvc_runtime_minimum': '14.44.35208',
    }


def copy_xng_runtime(source: Path, destination: Path) -> dict:
    """Validate and recursively copy xng, Soapy sidecars, notices and sources."""
    source = Path(source).resolve()
    validate_xng_runtime(source)
    destination = Path(destination).resolve()
    shutil.copytree(source / 'decoder/xng', destination / 'decoder/xng', dirs_exist_ok=True)
    for relative in (
        'docs/xng/README.md',
        *(f'{XNG_SOAPY_LICENSE_ROOT}/{name}' for name in XNG_LICENSE_HASHES),
        *(f'{XNG_SOAPY_LICENSE_ROOT}/{name}' for name in XNG_SOAPY_LICENSES),
    ):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / relative, target)
    # The pinned source archives are the rebuild inputs. Extracted upstream
    # trees duplicate those archives and can exceed Inno Setup's path limits.
    def omit_extracted_upstream(_directory: str, names: list[str]) -> set[str]:
        return {'upstream-source'} if 'upstream-source' in names else set()

    shutil.copytree(source / XNG_SOAPY_SOURCE_ROOT, destination / XNG_SOAPY_SOURCE_ROOT,
                    dirs_exist_ok=True, ignore=omit_extracted_upstream)
    project_root = Path(__file__).resolve().parents[1]
    stable_source = destination / STABLE_SOURCE_ROOT
    stable_source.mkdir(parents=True, exist_ok=True)
    for name in STABLE_PROJECT_SOURCE_FILES:
        shutil.copyfile(project_root / 'work/source-delivery' / name, stable_source / name)
    shutil.copyfile(project_root / 'work/dump1090-source.zip', stable_source / 'dump1090-source.zip')
    (stable_source / 'BUILDING.md').write_text(
        '# Stable RTL-SDR selector module source\n\n'
        'This source bundle accompanies `decoder/xng/soapy/Library/lib/SoapySDR/modules0.8/rtlsdrStableSupport.dll`. '
        'The module embeds the pinned gvanem/Dump1090 WinUSB RTL-SDR backend and adds a stable SetupAPI DevicePath '
        'key. `build_stable_soapy_rtlsdr.ps1` is the overlay and build recipe; the exact WinUSB source archive, '
        'overlay inputs, native identity tests, and loader verification source are included here. '
        'The script expects the matching SoapySDR 0.8.1 app runtime and a Visual Studio x64 C/C++ toolchain. '
        'Hashes, selector contract, and licence references are recorded in the adjacent runtime provenance file.\n',
        encoding='utf-8', newline='\n')
    for name in STABLE_LICENSE_HASHES:
        target = destination / XNG_SOAPY_LICENSE_ROOT / name
        target.parent.mkdir(parents=True, exist_ok=True)
        origin = project_root / 'work/runtime/licences/decoder-components' / name
        if origin.resolve() != target.resolve():
            shutil.copyfile(origin, target)
    return validate_xng_runtime(destination)
