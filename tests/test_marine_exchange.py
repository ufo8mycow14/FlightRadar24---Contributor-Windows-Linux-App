from datetime import datetime, timezone
from http.client import IncompleteRead
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from frw.config import ConfigError, Settings, protect
from frw.control import Controller
from frw.marine_exchange import MarineExchange, _position, _send, fetch_aishub
from frw.runtime import Receiver
from frw.ship_panel import describe_tracks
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

    def test_damaged_cooldown_does_not_break_settings_or_restore_partner_state(self):
        exchange = MarineExchange(self.directory, clock=lambda: self.now)
        for field, value in (('retry', 'nan'), ('retry', 'inf'), ('retry', -1), ('retry', True),
                             ('last_positions', 'nan'), ('last_positions', -1), ('last_positions', False)):
            with self.subTest(field=field, value=value):
                data = dict(settings={**exchange._settings, 'api_key': 'private',
                                      'destinations': {'AISHub': self.target}}, retry=self.now + 60)
                data[field] = value
                raw = json.dumps(data).encode()
                stored = protect(raw) if os.name == 'nt' else raw
                exchange._path.write_bytes(stored)
                restored = MarineExchange(self.directory, clock=lambda: self.now)
                settings = restored.settings()
                self.assertTrue(settings['blocked'])
                self.assertFalse(settings['has_key'])
                self.assertFalse(settings['destinations'])
                self.assertEqual(settings['retry_seconds'], 0)
                self.assertNotIn('private', json.dumps(settings))
                restored.start()
                self.assertIsNone(restored._worker)
                restored.request(automatic=True)
                with self.assertRaises(ConfigError):
                    restored.configure({}, set())
                self.assertEqual(exchange._path.read_bytes(), stored)

    def test_interrupted_body_resets_status_and_persists_backoff(self):
        service = MarineExchange(self.directory, clock=lambda: self.now)
        service.configure({'api_key': 'private', 'mmsi': '987654321'}, set())
        with patch('frw.marine_exchange.build_opener') as opener, patch('threading.excepthook') as escaped:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.side_effect = IncompleteRead(b'private')
            for station in (None, '42'):
                service.request(station_id=station)
                service._reader.join(2)
                escaped.assert_not_called()
                settings = service.settings()
                self.assertFalse(settings['request_pending'])
                self.assertNotIn('private', json.dumps(settings))
                self.assertNotIn('…', settings['message'])
                self.assertEqual(settings['retry_seconds'], 300)
                service = MarineExchange(self.directory, clock=lambda: self.now)
                self.assertEqual(service.settings()['retry_seconds'], 300)
                self.now += 300

    def test_http_backoff_never_shortens_the_local_reservation_or_echoes_keys(self):
        service = MarineExchange(self.directory, clock=lambda: self.now)
        service.configure({'api_key': 'private', 'mmsi': '987654321'}, set())
        with patch('frw.marine_exchange.build_opener') as opener:
            for code, header, wait in ((429, '2', 60), (429, '120', 120), (503, 'unknown', 300),
                                       (429, '9999999', 86400), (403, '1', 86400), (401, None, 86400)):
                with self.subTest(code=code, header=header):
                    headers = {'Retry-After': header} if header else {}
                    error = HTTPError('https://example.invalid/?key=private', code, 'private', headers, None)
                    opener.return_value.open.side_effect = error
                    service.request()
                    service._reader.join(2)
                    self.assertTrue(error.closed)
                    self.assertNotIn('private', json.dumps(service.settings()))
                    self.assertEqual(service.settings()['retry_seconds'], wait)
                    self.now += wait

    def test_assigned_udp_output_checks_all_addresses_before_sending_complete_sentences(self):
        import socket
        address = (socket.AF_INET, socket.SOCK_DGRAM, 17, '', ('8.8.8.8', 10110))
        local = (*address[:4], ('127.0.0.1', 10110))
        with patch('frw.marine_exchange.socket.getaddrinfo') as resolve, patch('frw.marine_exchange.socket.socket') as factory:
            for addresses in ([], [address, local], [local, address]):
                resolve.return_value = addresses
                with self.assertRaises((ConfigError, OSError)):
                    _send('assigned.example.org', 10110, (_class_a(),))
                factory.assert_not_called()
            resolve.return_value = [address]
            sentences = (_class_a(), _class_a(123456789))
            _send('assigned.example.org', 10110, sentences)
            transport = factory.return_value.__enter__.return_value
            self.assertEqual([item.args for item in transport.sendto.call_args_list],
                             [((line + '\r\n').encode('ascii'), address[4]) for line in sentences])
            factory.return_value.__exit__.assert_called_once()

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

    def test_aishub_dimensions_status_and_voyage_reach_the_ship_panel(self):
        record = dict(self.position, A=67, B=44, C=10, D=8, NAVSTAT=5, TYPE=80,
                      IMO=9876543, DRAUGHT=5.6, ETA='12-17 05:21', CALLSIGN='TEST@@',
                      ROT=0, SOURCE='private station', USERNAME='private')
        row = _position(record, self.now, True)
        feed = {'tracks': [row], 'profiles': [], 'messages': []}
        describe_tracks(feed, (None, None), row['mmsi'])
        self.assertEqual((row['length_m'], row['beam_m'], row['draught_metres']), (111, 18, 5.6))
        self.assertEqual((row['callsign'], row['ship_type'], row['navigation_status_name']), ('TEST', 80, 'Moored'))
        self.assertEqual((row['imo'], row['eta']), ('9876543', '12-17 05:21'))
        self.assertIn('Length (m): 111', feed['selected_details'])
        self.assertNotIn('private', json.dumps(feed))
        self.assertNotIn('to_bow', _position(record, self.now, False))
        self.assertNotIn('imo', _position(record, self.now, False))

    def test_aishub_ignores_bad_metadata_without_losing_a_valid_position(self):
        record = dict(self.position, A=512, B=-2, C=64, D=True, NAVSTAT=0.5, IMO='invalid',
                      DRAUGHT=float('nan'), HEADING=358.2, TYPE=300, ETA='00-00 24:60', NAME='@@@',
                      CALLSIGN='TEST\nFORGED', SOG=0, COG=0, DEST='   ')
        row = _position(record, self.now, True)
        self.assertEqual((row['speed_over_ground_knots'], row['course_over_ground_deg']), (0, 0))
        for field in ('name', 'imo', 'to_bow', 'to_stern', 'to_port', 'to_starboard', 'eta_utc',
                      'draught_metres', 'ship_type', 'navigation_status', 'heading_deg', 'callsign', 'destination'):
            self.assertNotIn(field, row)
        json.dumps(row, allow_nan=False)

    def test_latest_position_wins_and_age_filter_removes_even_cached_rows(self):
        fresh = _position(self.position, self.now, True)
        older = dict(fresh, position_received_at=self.now-50, name='Old')
        exchange = MarineExchange(self.directory, clock=lambda: self.now, fetch=lambda settings, now: [fresh, older])
        exchange.configure({'api_key': 'test', 'imo': '9876543', 'max_age_minutes': 1}, set())
        exchange.request()
        exchange._reader.join(3)
        self.assertEqual(exchange.overlay({'tracks': []})['tracks'], [fresh])
        current = dict(fresh, name='Local', data_source='AIS')
        self.assertEqual(exchange.overlay({'tracks': [current]})['tracks'], [current])
        self.now += 60
        self.assertEqual(exchange.overlay({'tracks': []})['remote'], 1)
        self.now += 1
        self.assertEqual(exchange.overlay({'tracks': []})['remote'], 0)

    def test_imo_request_and_configurable_data_age(self):
        service = MarineExchange(self.directory)
        for update in ({'max_age_minutes': True}, {'max_age_minutes': 0}, {'max_age_minutes': 11},
                       {'imo': '0101010'}, {'imo': '1234567,'}, {'imo': '123456789'},
                       {'imo': ','.join(['1234567'] * 21)}, {'imo': 1234567}):
            with self.subTest(update=update), self.assertRaises(ConfigError):
                service.configure(update, set())
        service.configure({'api_key': 'test', 'imo': '1234567,9876543', 'max_age_minutes': 2,
                           'automatic': True, 'interval_seconds': 400}, set())
        response = MagicMock()
        old = dict(self.position, TIME='2026-10-31 23:57:59 GMT')
        response.read.return_value = json.dumps([{'ERROR': False}, [self.position,old]]).encode()
        with patch('frw.marine_exchange.build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value = response
            reloaded = MarineExchange(self.directory, clock=lambda: self.now)
            reloaded.request(automatic=True)
            reloaded._reader.join(3)
            request = opener.return_value.open.call_args.args[0]
            self.assertIn('imo=1234567%2C9876543', request.selector)
            self.assertIn('interval=2', request.selector)
            self.assertEqual(len(reloaded._rows), 1)
            self.now += 61
            restarted = MarineExchange(self.directory, clock=lambda: self.now)
            restarted.request(automatic=True)
            self.assertIsNone(restarted._reader)

    def test_station_status_is_explicit_bounded_and_shares_the_request_limit(self):
        service = MarineExchange(self.directory, clock=lambda: self.now)
        service.configure({'api_key': 'test', 'bounds': '12,10,20,24'}, set())
        sample = _position(self.position, self.now, True)
        service._rows = [sample]
        response = MagicMock()
        station = dict(ID=42, LASTUPDATE='2026-10-31 23:56:30 GMT', SHIPS=55, DISTINCT=7,
                       CONTRIBUTOR='private', COUNTRY='private', LOCATION='private')
        response.read.return_value = json.dumps([{'ERROR': False}, [station]]).encode()
        with patch('frw.marine_exchange.build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value = response
            service.request(station_id='42')
            service._reader.join(3)
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.host, 'data.aishub.net')
            self.assertTrue(request.selector.startswith('/stations.php?'))
            self.assertIn('id=42', request.selector)
            self.assertNotIn('format=', request.selector)
            self.assertNotIn('latmax=', request.selector)
            self.assertNotIn('private', json.dumps(service.settings()))
            self.assertIn('55', service.settings()['message'])
            self.assertIn('7 heard only by this station', service.settings()['message'])
            self.assertIn('23:56:30', service.settings()['message'])
            self.assertFalse(service.settings()['request_pending'])
            self.assertEqual(service.overlay({'tracks': []})['tracks'], [sample])
            with self.assertRaises(ConfigError):
                service.request()
            self.now += 60
            service.request(station_id='43')
            service._reader.join(3)
            self.assertNotIn('55', service.settings()['message'])
            self.assertEqual(service.overlay({'tracks': []})['tracks'], [sample])

    def test_station_lookup_via_controller_reserves_cooldown_and_redacts_errors(self):
        receiver = Receiver(Settings(self.directory), self.directory / 'runtime')
        self.addCleanup(receiver.log.close)
        self.addCleanup(receiver.stop_radio_sources)
        controller = Controller(receiver, lambda: None)
        service = receiver.airframes_service().marine
        self.addCleanup(service.close)
        self.assertEqual(controller.execute('/api/marine/settings', 'POST', {'api_key': 'fixture'}).status, 200)
        with patch('frw.marine_exchange.build_opener') as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = json.dumps([{'ERROR': True, 'ERROR_MESSAGE': 'private fixture'}]).encode()
            result = controller.execute('/api/marine/refresh', 'POST', {'station_id': '42'})
            self.assertEqual(result.status, 200)
            service._reader.join(3)
            status = controller.execute('/api/marine/settings').data
            self.assertNotIn('fixture', json.dumps(status))
            self.assertNotIn('station_id', status)
            self.assertGreater(status['retry_seconds'], 60)
            self.assertEqual(controller.execute('/api/marine/refresh', 'POST', {'station_id': '42'}).status, 400)
            opener.return_value.open.assert_called_once()

    def test_legacy_settings_migrate_without_losing_credentials_or_retry_time(self):
        service = MarineExchange(self.directory, clock=lambda: self.now)
        before = dict(service._settings, api_key='fixture', mmsi='123456789', automatic=True, interval_seconds=900)
        del before['imo'], before['max_age_minutes']
        encoded = json.dumps({'settings': before, 'retry': self.now + 54}).encode()
        service._path.write_bytes(protect(encoded) if os.name == 'nt' else encoded)
        restored = MarineExchange(self.directory, clock=lambda: self.now)
        status = restored.settings()
        self.assertFalse(status['blocked'])
        self.assertTrue(status['has_key'])
        self.assertEqual((status['imo'], status['max_age_minutes'], status['interval_seconds']), ('', 10, 900))
        self.assertEqual(status['retry_seconds'], 54)
        restored.request(automatic=True)
        self.assertIsNone(restored._reader)

    def test_provider_numbers_unavailable_codes_and_position_accuracy(self):
        source = dict(self.position, ROT='-28', PAC=1, NAVSTAT='0', SOG='0.3', COG='39.8', DRAUGHT='2.6', HEADING='142')
        row = _position(source, self.now, True)
        self.assertTrue(row['position_accuracy'])
        self.assertAlmostEqual(row['rate_of_turn_deg_per_min'], -(28 / 4.733) ** 2)
        self.assertEqual((row['heading_deg'], row['course_over_ground_deg'], row['speed_over_ground_knots']), (142, 39.8, 0.3))
        self.assertEqual(row['draught_metres'], 2.6)
        for bad in (dict(ROT=128, PAC=2, SOG=102.3, COG=360, DRAUGHT=0, ETA='00-00 00:00'),
                    dict(ROT=-127, PAC=True, SOG=True, COG='NaN', DRAUGHT='inf', ETA='02-30 23:01')):
            row = _position(dict(source, **bad), self.now, True)
            for field in ('rate_of_turn_deg_per_min', 'position_accuracy', 'speed_over_ground_knots',
                          'course_over_ground_deg', 'draught_metres', 'eta_utc'):
                self.assertNotIn(field, row)

    def test_overlay_retains_local_identity_not_expired_movement_or_channel(self):
        service = MarineExchange(self.directory, clock=lambda: self.now)
        fix = _position(self.position, self.now, False)
        service._rows = [fix]
        local = dict(mmsi=fix['mmsi'], data_source='AIS', name='LOCAL', callsign='DEMO', channel='B',
                     identity_received_at=self.now - 750, position_current=False, latitude=12.0, heading_deg=355,
                     position_received_at=self.now - 700, to_bow=22, to_stern=36, source_id='local')
        feed = service.overlay({'tracks': [local], 'messages': [], 'profiles': []})
        describe_tracks(feed, (None, None), local['mmsi'])
        row, = feed['tracks']
        self.assertEqual((row['data_source'], row['vessel'], row['length_m'], row['latitude']), ('AISHub', 'LOCAL', 58, -34))
        self.assertIn('Local AIS', feed['selected_details'])
        self.assertNotIn('heading_deg', row)
        self.assertNotIn('channel', row)
        self.assertNotIn('source_id', row)
        self.assertNotIn('name', fix)
        self.assertEqual(local['latitude'], 12.0)
        self.now += 601
        self.assertEqual(service.overlay({'tracks': [local]})['tracks'], [local])

    def test_failed_refresh_keeps_last_successful_positions_until_expiry(self):
        service = MarineExchange(self.directory, clock=lambda: self.now, fetch=MagicMock(side_effect=OSError('fixture')))
        service.configure({'api_key': 'test', 'mmsi': '987654321'}, set())
        sample = _position(self.position, self.now, True)
        service._rows = [sample]
        service.request()
        service._reader.join(3)
        self.assertEqual(service.overlay({'tracks': []})['tracks'], [sample])
        self.assertNotIn('fixture', service.settings()['message'])
        self.now += 601
        self.assertFalse(service.overlay({'tracks': []})['tracks'])

    def test_station_lookup_rejects_invalid_payloads_and_replay(self):
        receiver = Receiver(Settings(self.directory), self.directory / 'runtime')
        self.addCleanup(receiver.log.close)
        self.addCleanup(receiver.stop_radio_sources)
        controller = Controller(receiver, lambda: None)
        path = '/api/marine/refresh'
        with patch('frw.marine_exchange.build_opener') as opener:
            for value in ('', '0', '01', '1,2', '1&key=bad', '12345678901', True, None, 1, '42'):
                self.assertEqual(controller.execute(path, 'POST', {'station_id':value}).status, 400)
            self.assertEqual(controller.execute('/api/marine/settings', 'POST', {'api_key':'test'}).status, 200)
            self.assertEqual(controller.execute(path, 'POST', {'station_id':'42', 'automatic': True}).status, 400)
            self.assertEqual(controller.execute(path, 'POST', {'station_id':None}).status, 400)
            receiver.settings.value['receiver'] = 'practice'
            self.assertEqual(controller.execute(path, 'POST', {'station_id':'42'}).status, 409)
            opener.assert_not_called()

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
