"""Offline checks for vessel watches, decoding and bounded local notifications."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from frw.config import ConfigError, Settings
from frw.control import Controller
from frw.radio_sources import _ProfileWorker, validate_profile
from frw.runtime import Receiver
from frw.ship_alerts import ShipAlerts
from test_ais_reports import _class_a, _frame, _sixbit, _type5, _weather_frame


class ShipAlertTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.receiver = Receiver(Settings(self.directory), self.directory / 'runtime')
        self.addCleanup(self.receiver.log.close)
        self.addCleanup(self.receiver.stop_radio_sources)
        self.controller = Controller(self.receiver, lambda: None)
        self.alerts = self.receiver.ship_alerts
        self.service = self.receiver.airframes_service()
        self.profile = validate_profile(dict(protocol='ais', source='serial', serial_port='COM5'))
        self.worker = _ProfileWorker(self.service.sources, self.profile)

    def send(self, text):
        self.worker._consume_line(text.encode('ascii'))

    def configure(self, **changes):
        return self.alerts.configure(dict(revision=self.alerts.settings()['revision'], **changes))

    def events(self):
        return self.controller.execute('/api/status').data['ship_alerts']['events']

    def test_live_only_and_optimistic_save(self):
        path = '/api/marine/alerts'
        initial = self.controller.execute(path).data
        self.assertFalse(initial['enabled'])
        self.send(_class_a())
        self.assertEqual(self.events(), [])
        payload = dict(enabled=True, revision=initial['revision'], mmsi='366967102, 366967102')
        saved = self.controller.execute(path, 'POST', payload)
        self.assertEqual(saved.status, 200)
        self.assertEqual(saved.data['mmsi'], '366967102')
        self.assertEqual(self.controller.execute(path, 'POST', payload).status, 400)
        self.send(_class_a()[:-2] + 'ZZ')
        self.send(_frame(1, '0' * 130, identity=366967102, kind='VDO'))
        self.send(json.dumps({'class':'AIS','device':'AIS-catcher','nmea':[_class_a()],'rxuxtime':10}))
        self.send(json.dumps({'class':'AIS','device':'AIS-catcher','nmea':[_class_a()],'playback':True}))
        self.receiver.settings.value['receiver'] = 'iq-file'
        self.send(_class_a())
        self.assertEqual(self.events(), [])
        self.receiver.settings.value['receiver'] = 'usb'
        self.send(_class_a())
        self.send(_type5())
        self.assertEqual([event['rule'] for event in self.events()], ['Watchlist'])
        self.assertNotIn('raw_nmea', str(self.events()))
        self.assertFalse(self.receiver.activity.snapshot()['events'])
        restored = ShipAlerts(self.directory, lambda: (None, None), lambda stamp: False)
        self.assertEqual(restored.settings()['mmsi'], '366967102')
        self.assertEqual(restored.snapshot()['events'], [])

    def test_range_reentry_no_reuse_of_old_position(self):
        with self.assertRaises(ConfigError):
            self.configure(enabled=True, radius_nm=5)
        self.receiver.settings.value.update(latitude=0, longitude=0)
        self.configure(enabled=True, radius_nm=5, speed_knots=12, cooldown=30, sound=True)
        with patch('time.time', return_value=1000) as clock, patch('frw.ship_alerts.time', time=clock, monotonic=clock):
            self.send(_class_a(latitude_raw=1, longitude_raw=1))
            self.send(_class_a(latitude_raw=1, longitude_raw=1))
            self.assertEqual([event['rule'] for event in self.alerts.snapshot()['events']], ['Range', 'Speed'])
            self.send(_class_a())
            clock.return_value = 1040
            self.send(_type5())
            self.send(_class_a(latitude_raw=1, longitude_raw=1))
            self.assertEqual([event['rule'] for event in self.alerts.snapshot()['events']], ['Range', 'Speed', 'Range'])

    def test_message_cooldown_and_acknowledgement_preserve_later_events(self):
        self.configure(enabled=True, cooldown=60, notices=True, weather=True)
        message = _frame(14, '00' + _sixbit('TEST', 4))
        with patch('time.time', return_value=1000) as clock, patch('frw.ship_alerts.time', time=clock, monotonic=clock):
            self.send(message)
            self.send(message)
            clock.return_value = 1061
            self.send(message)
            self.send(_class_a(970123456))
        events = self.events()
        self.assertEqual([event['rule'] for event in events], ['Safety', 'Safety', 'Beacon'])
        self.assertEqual(events[0]['body'], 'TEST')
        path = '/api/marine/alerts/acknowledge'
        self.assertEqual(self.controller.execute(path, 'POST', {'through':'unknown'}).status, 400)
        value = self.controller.execute(path, 'POST', {'through':events[1]['id']}).data
        self.assertEqual([item['acknowledged'] for item in value['events']], [True, True, False])

    def test_weather_notification_includes_observed_wind_wave_and_current(self):
        self.configure(enabled=True, weather=True)
        self.send(_weather_frame())
        alert, = self.events()
        self.assertEqual(alert['rule'], 'Weather')
        self.assertIn('Wind 18 kt', alert['body'])
        self.assertIn('Waves 1.6 m', alert['body'])
        self.assertIn('Current 2.4 kt', alert['body'])

    def test_validation_bounds_quiet_and_rate_limit(self):
        for change in (dict(radius_nm=True), dict(cooldown=1), dict(mmsi='123'), dict(speed_knots=-1),
                       dict(enabled='yes'), dict(webhook=True), dict(enabled=True, beacons=False, safety=False)):
            with self.assertRaises(ConfigError):
                self.configure(**change)
        self.configure(enabled=True, weather=True, notices=True)
        with patch('frw.runtime.quiet_now', return_value=True):
            for index in range(23):
                self.alerts.observe(dict(received_at=time.time(), data_source='AIS', mmsi=str(123456789+index),
                                         category='Weather' if index % 2 else 'Notices', message_type=8, title='Test'))
        result = self.alerts.snapshot()
        self.assertEqual(len(result['events']), 20)
        self.assertEqual(result['suppressed'], 3)
        self.assertTrue(all(event['quiet'] for event in result['events']))

    def test_suppressed_beacon_retries_on_new_report_after_capacity_recovers(self):
        self.configure(enabled=True, cooldown=30, weather=True)
        with patch('time.time', return_value=1000) as clock, patch('frw.ship_alerts.time', time=clock, monotonic=clock):
            for index in range(20):
                self.alerts.observe(dict(received_at=1000, data_source='AIS', mmsi=str(123456789+index),
                                         category='Weather', message_type=8, title='Observation'))
            self.send(_class_a(970123456))
            self.assertEqual(self.alerts.snapshot()['suppressed'], 1)
            clock.return_value += 61
            self.assertEqual(len(self.alerts.snapshot()['events']), 20)
            self.send(_class_a(970123456))
            self.send(_class_a(970123456))
            events = self.alerts.snapshot()['events']
            self.assertEqual(len(events), 21)
            self.assertEqual(events[-1]['rule'], 'Beacon')

    def test_clock_correction_cannot_freeze_full_ship_alert_window(self):
        self.configure(enabled=True, weather=True)
        with patch('frw.ship_alerts.time') as clock:
            clock.time.return_value = 5000
            clock.monotonic.return_value = 50
            for index in range(20):
                self.alerts.observe(dict(received_at=5000, data_source='AIS', mmsi=str(123456789 + index),
                                         category='Weather', message_type=8, title='Test'))
            clock.time.return_value = 1400
            beacon = dict(received_at=1400, data_source='AIS', mmsi='970123456', emergency='AIS-SART',
                          category='Position', message_type=1)
            clock.monotonic.return_value = 109
            self.alerts.observe(beacon)
            self.assertEqual(self.alerts.snapshot()['suppressed'], 1)
            clock.monotonic.return_value = 110
            self.alerts.observe(beacon)
            event = self.alerts.snapshot()['events'][-1]
            self.assertEqual((event['rule'], event['received_at']), ('Beacon', 1400))

    def test_forward_clock_adjustment_cannot_bypass_safety_cooldown(self):
        self.configure(enabled=True, cooldown=60)
        with patch('frw.ship_alerts.time') as clock:
            for elapsed, utc in ((20, 1000), (21, 4600), (80, 4659)):
                clock.monotonic.return_value = elapsed
                clock.time.return_value = utc
                self.alerts.observe(dict(received_at=utc, data_source='AIS', mmsi='123456789',
                                         category='Safety', message_type=14, title='Test'))
        self.assertEqual([event['received_at'] for event in self.alerts.snapshot()['events']], [1000, 4659])

    def test_selected_details_are_local_and_labeled(self):
        self.send(_class_a())
        self.send(_type5())
        self.assertEqual(self.controller.execute('/api/marine?mmsi=1').status, 400)
        summary = self.controller.execute('/api/marine').data
        self.assertNotIn('latest_report', summary['tracks'][0])
        selected = self.controller.execute('/api/marine?mmsi=366967102').data
        self.assertEqual(len(selected['columns']), 28)
        self.assertIn('PACIFIC STAR', selected['selected_details'])
        self.assertIn('raw_nmea', selected['selected_details'])
        self.assertEqual(selected['tracks'][0]['reports'], 2)
        self.assertFalse(selected['tracks'][0]['position_current'])

    def test_corrupt_preferences_fail_closed(self):
        path = self.directory / 'marine.private-alerts.json'
        path.write_text('not json')
        invalid = ShipAlerts(self.directory, lambda: (None, None), lambda stamp: False)
        self.assertTrue(invalid.settings()['blocked'])
        with self.assertRaises(ConfigError):
            invalid.configure({'enabled':True})
        self.assertEqual(path.read_text(), 'not json')
