import json
import tempfile
import unittest
from pathlib import Path

from frw.config import ConfigError
from frw.flarm import FlarmService, list_devices, resolve_primary_device


class FlarmServiceTests(unittest.TestCase):
    SECONDARY_KEY = 'rtl:' + 'b' * 64

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.now = 1_800_000_000.0
        self.service = FlarmService(self.temp.name, clock=lambda: self.now)
        self.service.configure({'enabled': True}, device_serial='flarm-secondary-01',
                               device_key=self.SECONDARY_KEY, device_index=1)
        self.service.set_status('running', 'Receiving FLARM.')

    def tearDown(self):
        self.temp.cleanup()

    def report(self, **updates):
        result = {'source': 'flarm-local', 'identity': 'private-address-123',
                  'privacy_allowed': True, 'no_track': False,
                  'timestamp': self.now, 'latitude': -34.9, 'longitude': 138.6,
                  'gps_altitude_m': 1250, 'ground_speed_kts': 82,
                  'track_deg': 270, 'vertical_speed_mps': 1.5,
                  'aircraft_type': 'glider'}
        result.update(updates)
        return result

    def test_tracks_are_ephemeral_and_identity_is_not_exposed_or_persisted(self):
        self.assertTrue(self.service.ingest(self.report()))
        snapshot = self.service.snapshot()
        self.assertEqual(snapshot['tracks_count'], 1)
        track = snapshot['tracks'][0]
        self.assertEqual(track['latitude'], -34.9)
        self.assertEqual(track['altitude_m'], 1250)
        self.assertEqual(track['vertical_speed_mps'], 1.5)
        self.assertNotIn('identity', track)
        saved = Path(self.temp.name, 'flarm-settings.json').read_text(encoding='utf-8')
        self.assertNotIn('private-address-123', saved)
        self.assertNotIn('private-address-123', json.dumps(snapshot))

    def test_stale_reports_cannot_replace_fresh_track(self):
        self.assertTrue(self.service.ingest(self.report(latitude=-35.0)))
        self.now += 1
        self.assertFalse(self.service.ingest(self.report(timestamp=self.now - 1, latitude=-36.0)))
        self.assertEqual(self.service.snapshot()['tracks'][0]['latitude'], -35.0)

    def test_privacy_suppression_revokes_existing_track(self):
        self.assertTrue(self.service.ingest(self.report()))
        self.assertFalse(self.service.ingest(self.report(privacy_allowed=False, no_track=True,
                                                         latitude=None, longitude=None)))
        self.assertEqual(self.service.snapshot()['tracks_count'], 0)

    def test_tracks_expire(self):
        self.assertTrue(self.service.ingest(self.report()))
        self.now += 30
        self.assertEqual(self.service.snapshot()['tracks_count'], 0)

    def test_same_primary_tuner_is_rejected(self):
        with self.assertRaises(ConfigError):
            self.service.configure({'enabled': True}, primary_device_serial='flarm-secondary-01',
                                   device_serial='flarm-secondary-01', device_key=self.SECONDARY_KEY,
                                   device_index=0)

    def test_invalid_persisted_settings_fail_closed(self):
        Path(self.temp.name, 'flarm-settings.json').write_text('{"enabled":true}', encoding='utf-8')
        service = FlarmService(self.temp.name, clock=lambda: self.now)
        self.assertEqual(service.preferences, {'enabled': False, 'device_serial': '', 'device_key': ''})
        self.assertEqual(service.snapshot()['state'], 'disabled')

    def test_only_serial_is_persisted_and_device_index_is_resolved_again(self):
        service = FlarmService(self.temp.name, clock=lambda: self.now)
        self.assertEqual(service.preferences['device_serial'], 'flarm-secondary-01')
        self.assertEqual(service.preferences['device_key'], self.SECONDARY_KEY)
        self.assertIsNone(service.snapshot()['device_index'])

    def test_device_inventory_uses_safe_primary_exclusion_and_skips_ambiguous_serials(self):
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            output = ('0\tADS-B\t0BDA:2832\tprimary\trtl:' + 'a' * 64 + '\n'
                      '1\tFLARM\t0BDA:2838\tsecondary\trtl:' + 'b' * 64 + '\n'
                      '2\tduplicate\t0BDA:2838\tsecondary\trtl:' + 'c' * 64 + '\n'
                      '3\tFLARM 2\t0BDA:2838\tsecondary-02\trtl:' + 'd' * 64 + '\n'
                      '4\tno-serial\t0BDA:2838\t\trtl:' + 'e' * 64 + '\n').encode()
            return type('Result', (), {'returncode': 0, 'stdout': output})()

        devices = list_devices('flarm-iq.exe', 0, run=run)
        self.assertEqual([device['serial'] for device in devices], ['secondary-02', ''])
        self.assertEqual([device['device_key'] for device in devices], ['rtl:'+'d'*64, 'rtl:'+'e'*64])
        self.assertEqual(calls[0][0], ['flarm-iq.exe', '--list', '--primary-index', '0'])
        self.assertEqual(calls[0][1]['timeout'], 8)

    def test_named_primary_selector_resolves_a_serialless_rtl_device(self):
        inventory = [{'index': '0', 'serial': '', 'device_key': 'rtl:'+'a'*64,
                      'ProductName': 'Other device'},
                     {'index': '1', 'serial': '', 'device_key': 'rtl:'+'b'*64,
                      'ProductName': 'RTL2832U 0BDA:2832'}]
        self.assertEqual(resolve_primary_device('RTL2832U', inventory)['index'], '1')

    def test_legacy_serial_only_preferences_load_for_safe_key_migration(self):
        path = Path(self.temp.name, 'flarm-settings.json')
        path.write_text(json.dumps({'enabled': True, 'device_serial': 'legacy-radio'}), encoding='utf-8')
        service = FlarmService(self.temp.name, clock=lambda: self.now)
        self.assertTrue(service.preferences['enabled'])
        self.assertEqual(service.preferences['device_serial'], 'legacy-radio')
        self.assertEqual(service.preferences['device_key'], '')


if __name__ == '__main__':
    unittest.main()
