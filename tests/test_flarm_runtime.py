from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from frw.config import Settings
from frw.runtime import Receiver


ROOT = Path(__file__).resolve().parents[1]


class FlarmRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(Path(self.temp.name))
        self.settings.value.update(latitude=-34.9, longitude=138.6)
        self.receiver = Receiver(self.settings, ROOT/'work/runtime')
        self.receiver.flarm.supported = True
        self.receiver.flarm.configure({'enabled': True}, device_serial='stable-radio-02',
                                      device_key='rtl:'+'c'*64, device_index=1)

    def tearDown(self):
        self.receiver.stop()
        self.receiver.log.close()
        self.temp.cleanup()

    def test_saved_serial_resolves_new_index_on_restart(self):
        observed = {}

        class FakeSession:
            def __init__(self, executable, **kwargs):
                observed.update(kwargs)

            def run(self):
                self.receiver._flarm_stop_event.set()

            def stop(self):
                pass

        FakeSession.receiver = self.receiver
        devices = [{'index': '4', 'serial': 'stable-radio-02', 'device_key': 'rtl:'+'c'*64}]
        with patch('frw.runtime.list_flarm_devices', return_value=devices), \
             patch('frw.runtime.FlarmIqSession', FakeSession):
            self.receiver._run_flarm()
        self.assertEqual(observed['device_index'], 4)
        self.assertEqual(observed['serial'], 'stable-radio-02')
        self.assertEqual(observed['device_key'], 'rtl:'+'c'*64)
        self.assertEqual(observed['primary_index'], 0)

    def test_named_existing_primary_selector_resolves_to_current_index_and_key(self):
        self.settings.value['device'] = 'RTL2832U'
        inventory = [
            {'index': '0', 'serial': '', 'device_key': 'rtl:'+'a'*64,
             'ProductName': 'Unknown device'},
            {'index': '1', 'serial': '', 'device_key': 'rtl:'+'b'*64,
             'ProductName': 'RTL2832U 0BDA:2832'},
        ]
        with patch('frw.runtime.inventory_devices', return_value=inventory):
            self.assertTrue(self.receiver.cache_primary_device_identity(force=True))
        self.assertEqual(self.receiver.primary_device_index(), 1)
        self.assertEqual(self.receiver._primary_device_key, 'rtl:'+'b'*64)

    def test_distinct_serialless_primary_and_secondary_are_allowed_by_key_and_index(self):
        self.receiver._primary_device_index = 0
        self.receiver._primary_device_serial = ''
        self.receiver._primary_device_key = 'rtl:'+'a'*64
        with patch.object(self.receiver, 'start_flarm'):
            value = self.receiver.configure_flarm(
                {'enabled': True}, device_serial='', device_key='rtl:'+'b'*64,
                device_index=1)
        self.assertTrue(value['enabled'])
        self.assertEqual(value['device_key'], 'rtl:'+'b'*64)

    def test_session_construction_error_is_actionable_and_does_not_expose_raw_output(self):
        devices = [{'index': '4', 'serial': 'stable-radio-02', 'device_key': 'rtl:'+'c'*64}]

        class BrokenSession:
            def __init__(self, *args, **kwargs):
                raise RuntimeError('raw_capture_token sensitive-private-output')

        def stop_on_wait(_delay):
            self.receiver._flarm_stop_event.set()
            return True

        with patch('frw.runtime.list_flarm_devices', return_value=devices), \
             patch('frw.runtime.FlarmIqSession', BrokenSession), \
             patch.object(self.receiver._flarm_stop_event, 'wait', side_effect=stop_on_wait):
            self.receiver._run_flarm()
        status = self.receiver.flarm.snapshot()
        self.assertEqual(status['state'], 'error')
        self.assertIn('secondary FLARM receiver stopped', status['message'])
        self.assertNotIn('raw_capture_token', status['message'])
        self.assertNotIn('sensitive-private-output', status['error'])

    def test_mismatched_saved_serial_is_rejected_before_session_creation(self):
        devices = [{'index': '4', 'serial': 'different-radio', 'device_key': 'rtl:'+'c'*64}]

        class MustNotOpen:
            def __init__(self, *args, **kwargs):
                raise AssertionError('hardware must not open for a serial mismatch')

        def stop_on_wait(_delay):
            self.receiver._flarm_stop_event.set()
            return True

        with patch('frw.runtime.list_flarm_devices', return_value=devices), \
             patch('frw.runtime.FlarmIqSession', MustNotOpen), \
             patch.object(self.receiver._flarm_stop_event, 'wait', side_effect=stop_on_wait):
            self.receiver._run_flarm()
        status = self.receiver.flarm.snapshot()
        self.assertEqual(status['state'], 'error')
        self.assertIn('serial no longer matches', status['message'])


if __name__ == '__main__':
    unittest.main()
