from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from frw.config import ConfigError, Settings
from frw.control import Controller
from frw.marine_exchange import MarineExchange, _position, fetch_aishub
from frw.runtime import Receiver
from test_ais_reports import _class_a


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.source = '12345678'
        self.target = {'host': 'assigned.example.org', 'port': 10110, 'enabled': True, 'source': self.source}
        self.now = datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp()
        self.position = dict(MMSI=987654321, NAME='TEST', TIME='2026-11-01 00:00:00 GMT', LATITUDE=-34,
                             LONGITUDE=138, SOG=7.2, COG=360, HEADING=511, DEST='TEST PORT')

    def test_defaults_isolation_and_restart(self):
        done = threading.Event()
        sent = []

        def send(host, port, lines):
            sent.append((host, port, lines))
            done.set()

        exchange = MarineExchange(self.directory, sender=send)
        self.addCleanup(exchange.stop)
        self.assertFalse(exchange.settings()['destinations'])
        self.assertFalse(exchange.settings()['automatic'])
        exchange.configure({'destinations': {'AISHub': self.target}}, {self.source})
        for _run in range(2):
            done.clear()
            exchange.start()
            exchange.submit('87654321', (_class_a(),))
            exchange.submit(self.source, ('!AIVDO,',))
            exchange.submit(self.source, ('$GPRMC,',))
            exchange.submit(self.source, (_class_a(),))
            self.assertTrue(done.wait(2))
            exchange.stop()
        self.assertEqual(sent, [('assigned.example.org', 10110, (_class_a(),))] * 2)
        self.assertEqual(exchange.settings()['counts']['AISHub']['sent'], 2)

    def test_settings_conflict_and_background_reservation(self):
        exchange = MarineExchange(self.directory, fetch=lambda settings, now: [])
        first = exchange.settings()
        exchange.configure({'revision': first['revision'], 'api_key':'synthetic', 'mmsi':'123456789'}, set())
        with self.assertRaises(ConfigError):
            exchange.configure({'revision':first['revision'], 'automatic':True}, set())
        gate = threading.Event()
        entered = threading.Event()
        def delayed(settings):
            entered.set()
            gate.wait(2)
        exchange._save = delayed
        exchange.request()
        self.assertTrue(entered.wait(1))
        self.assertTrue(exchange._reader.is_alive())
        gate.set()
        exchange.close()
        self.assertFalse(exchange._reader.is_alive())

    def test_invalid_destinations_and_profiles_fail_without_changes(self):
        exchange = MarineExchange(self.directory)
        edits = [dict(host=value) for value in ('127.0.0.1', 'localhost', '10.0.0.1', '::1', 'bad:pass@host', '224.0.0.1')]
        edits += [dict(port=0), dict(port=53), dict(port=True), dict(enabled='yes'), dict(source='00000000')]
        for change in edits:
            with self.subTest(change=change), self.assertRaises(ConfigError):
                exchange.configure({'destinations': {'VesselFinder': {**self.target, **change}}}, {self.source})
        self.assertFalse(exchange.settings()['destinations'])
        with self.assertRaises(ConfigError):
            exchange.configure({'interval_seconds': 59}, set())

    def test_cooldown_credentials_source_precedence_and_expiry(self):
        calls = []

        def read(settings, now):
            calls.append(now)
            return [_position(self.position, now, True)]

        exchange = MarineExchange(self.directory, clock=lambda: self.now, fetch=read)
        result = exchange.configure({'api_key': 'synthetic-test-key', 'bounds': '-33,-35,137,139', 'automatic': True}, set())
        self.assertTrue(result['has_key'])
        self.assertNotIn('synthetic-test-key', json.dumps(result))
        exchange.request(automatic=True)
        exchange._reader.join(3)
        row, = exchange.overlay({'tracks': []})['tracks']
        self.assertEqual(row['destination'], 'TEST PORT')
        self.assertNotIn('course_over_ground_deg', row)
        self.assertNotIn('heading_deg', row)
        local = dict(row, data_source='AIS', name='Local')
        self.assertEqual(exchange.overlay({'tracks': [local]})['tracks'], [local])
        restored = MarineExchange(self.directory, clock=lambda: self.now, fetch=read)
        with self.assertRaises(ConfigError):
            restored.request()
        self.assertEqual(calls, [self.now])
        self.now += 601
        self.assertFalse(exchange.overlay({'tracks': []})['tracks'])

    def test_aishub_bounded_request_and_no_private_row_fields(self):
        response = MagicMock()
        response.read.return_value = json.dumps([{'ERROR': False}, [self.position, {}, dict(self.position, LATITUDE=99)]]).encode()
        with patch('frw.marine_exchange.build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value = response
            rows = fetch_aishub(dict(api_key='test', bounds='12,10,20,24', mmsi='', voyage=False), self.now)
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.host, 'data.aishub.net')
            self.assertIn('latmax=12', request.selector)
            self.assertIn('lonmin=20', request.selector)
        self.assertEqual(len(rows), 1)
        self.assertNotIn('destination', rows[0])

    def test_controller_has_separate_feed_and_playback_gate(self):
        receiver = Receiver(Settings(self.directory), self.directory / 'runtime')
        self.addCleanup(receiver.log.close)
        self.addCleanup(receiver.stop_radio_sources)
        controller = Controller(receiver, lambda: None)
        settings = controller.execute('/api/marine/settings').data
        self.assertIn('ShipXplorer', settings['partners'])
        self.assertEqual(controller.execute('/api/marine/refresh', 'POST').status, 400)
        self.assertEqual(controller.execute('/api/marine/settings', 'POST', {'automatic': False}).status, 200)
        self.assertFalse(controller.execute('/api/marine').data['tracks'])
        receiver.settings.value['receiver'] = 'iq-file'
        self.assertEqual(controller.execute('/api/marine/refresh', 'POST').status, 409)
        self.assertFalse(controller.execute('/api/marine').data['messages'])

    def test_assigned_source_cannot_be_silently_replaced(self):
        receiver = Receiver(Settings(self.directory), self.directory / 'runtime')
        self.addCleanup(receiver.log.close)
        self.addCleanup(receiver.stop_radio_sources)
        service = receiver.airframes_service()
        profile = dict(id=self.source, name='Test AIS', enabled=True, protocol='ais', source='serial', serial_port='COM7')
        service.configure({'profiles': [profile]})
        service.configure_marine({'destinations': {'AISHub': self.target}})
        service.configure({'profiles': [dict(profile, name='Renamed')]})
        for replacement in ([], [dict(profile, enabled=False)], [dict(profile, serial_port='COM8')]):
            with self.assertRaisesRegex(ConfigError, 'Disable partner sharing'):
                service.configure({'profiles': replacement})
            self.assertEqual(service.sources.settings()['profiles'][0]['serial_port'], 'COM7')
        service.configure_marine({'destinations': {}})
        service.configure({'profiles': []})
        self.assertEqual(service.sources.settings()['profiles'], [])

    def test_error_message_does_not_include_request_key(self):
        def broken(settings, now):
            raise OSError('https://example.invalid/?username=' + settings['api_key'])

        service = MarineExchange(self.directory, fetch=broken)
        service.configure({'api_key': 'test-value', 'mmsi': '987654321'}, set())
        service.request()
        service._reader.join(2)
        self.assertGreater(service.settings()['retry_seconds'], 60)
        self.assertNotIn('test-value', json.dumps(service.settings()))
