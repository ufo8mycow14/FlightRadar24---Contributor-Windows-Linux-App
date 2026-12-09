"""Check the packaged Windows FLARM helper's safe command-line behaviour."""
import platform
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'work/runtime/decoder/flarm-iq.exe'


@unittest.skipUnless(platform.system() == 'Windows' and HELPER.is_file(),
                     'the private Windows FLARM helper is not in this checkout')
class FlarmHelperCommandLineTests(unittest.TestCase):
    def run_helper(self, *arguments):
        return subprocess.run([str(HELPER), *arguments], capture_output=True, timeout=8)

    def test_invalid_device_index_is_rejected_before_open(self):
        result = self.run_helper('--device-index', 'invalid', '--serial', 'S',
                                 '--primary-index', '0', '--sample-rate', '1000000')
        self.assertEqual(result.returncode, 2)
        self.assertIn(b'invalid device index', result.stderr)
        self.assertEqual(result.stdout, b'')

    def test_same_primary_and_secondary_index_is_rejected(self):
        result = self.run_helper('--device-index', '2', '--device-key', 'rtl:' + 'a' * 64,
                                 '--serial', 'S',
                                 '--primary-index', '2', '--sample-rate', '1000000')
        self.assertEqual(result.returncode, 2)
        self.assertIn(b'different from the primary', result.stderr)

    def test_malformed_device_key_is_rejected_before_open(self):
        result = self.run_helper('--device-index', '1', '--device-key', 'bad',
                                 '--primary-index', '0', '--sample-rate', '1000000')
        self.assertEqual(result.returncode, 2)
        self.assertIn(b'usage: flarm-iq.exe', result.stderr)

    def test_network_input_sentinel_is_accepted_by_inventory_mode(self):
        result = self.run_helper('--list', '--primary-index', '-1')
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        for line in result.stdout.decode('utf-8', errors='replace').splitlines():
            fields = line.split('\t')
            self.assertEqual(len(fields), 6)
            self.assertRegex(fields[5], r'^rtl:[0-9a-f]{64}$')

    def test_enumeration_can_skip_an_active_primary_index(self):
        result = self.run_helper('--list', '--primary-index', '0', '--skip-index', '1')
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        for line in result.stdout.decode('utf-8', errors='replace').splitlines():
            self.assertEqual(len(line.split('\t')), 6)
