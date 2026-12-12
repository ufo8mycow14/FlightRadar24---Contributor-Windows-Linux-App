"""Keep complete Windows package versions within the full xng contract."""
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WindowsBuildGuardTests(unittest.TestCase):
    def test_full_xng_runtime_guards_match_installer(self):
        contract = runpy.run_path(str(ROOT / 'work/xng_package.py'))
        version = runpy.run_path(str(ROOT / 'src/frw/__init__.py'))['__version__']
        inno = (ROOT / 'installer/FlightRadar24.iss').read_text(encoding='utf-8')
        self.assertIn(f'#define AppVersion "{version}"', inno)
        self.assertIn(version, contract['FULL_XNG_WINDOWS_VERSIONS'])
        for supported in contract['FULL_XNG_WINDOWS_VERSIONS']:
            self.assertIn(supported, contract['FLARM_WINDOWS_VERSIONS'])
            self.assertIn(f'AppVersion == "{supported}"', inno)

    def test_builders_use_shared_windows_version_contract(self):
        builders = ['build.py', 'installer/build_setup.py']
        if (ROOT / 'work/prepare_runtime.py').exists():
            builders.append('work/prepare_runtime.py')
        for name in builders:
            with self.subTest(name=name):
                source = (ROOT / name).read_text(encoding='utf-8')
                self.assertIn('in FULL_XNG_WINDOWS_VERSIONS', source)
                self.assertIn('validate_xng_runtime(', source)

    def test_0200_requires_stable_selector_binary_provenance_and_sources(self):
        setup = (ROOT / 'installer/build_setup.py').read_text(encoding='utf-8')
        inno = (ROOT / 'installer/FlightRadar24.iss').read_text(encoding='utf-8')

        for path in (
            'runtime/decoder/xng/soapy/Library/lib/SoapySDR/modules0.8/rtlsdrStableSupport.dll',
            'runtime/decoder/xng/soapy/rtlsdr-stable-provenance.json',
            'runtime/source/airframes-stable-rtlsdr/dump1090-source.zip',
            'runtime/licences/decoder-components/COPYING-GPL-2.0.txt',
        ):
            with self.subTest(path=path):
                self.assertIn(path, setup)
                self.assertIn(path.replace('/', '\\'), inno)


if __name__ == '__main__':
    unittest.main()
