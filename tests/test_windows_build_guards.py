"""Keep complete Windows package versions within the full xng contract."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WindowsBuildGuardTests(unittest.TestCase):
    def test_0200_uses_full_xng_runtime_guards(self):
        build = (ROOT / 'build.py').read_text(encoding='utf-8')
        prepare = (ROOT / 'work/prepare_runtime.py').read_text(encoding='utf-8')
        setup = (ROOT / 'installer/build_setup.py').read_text(encoding='utf-8')
        inno = (ROOT / 'installer/FlightRadar24.iss').read_text(encoding='utf-8')

        versions = next(line for line in setup.splitlines() if line.startswith('FULL_XNG_WINDOWS_VERSIONS ='))
        for version in ('0.20.0', '0.20.1', '0.21.0', '0.21.1', '0.22.0'):
            self.assertIn(repr(version), build)
            self.assertIn(repr(version), prepare)
            self.assertIn(repr(version), versions)
            self.assertIn(f'AppVersion == "{version}"', inno)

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
