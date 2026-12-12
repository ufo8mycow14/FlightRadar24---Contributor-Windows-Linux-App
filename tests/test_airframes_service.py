"""Station settings persistence and coordination between simultaneous radio users."""
import json
import os
import socket
import sys
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from frw.config import ConfigError, Settings
from frw import airframes_upload
from frw.control import Controller
from frw.runtime import Receiver


class AirframesServiceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.receiver = Receiver(Settings(self.directory), self.directory / 'runtime')
        self.addCleanup(self.receiver.log.close)
        self.service = self.receiver.airframes_service()
        self.addCleanup(self.service.stop)
    def test_new_lookup_preference_defaults_on_without_enabling_sharing(self):
        self.assertTrue(self.service.preferences()['lookup_enabled'])
        self.assertFalse(self.service.preferences()['share_enabled'])
    def test_profile_free_selection_status_is_defaulted_without_service_or_database_init(self):
        with TemporaryDirectory() as path:
            directory = Path(path)
            receiver = Receiver(Settings(directory), directory / 'runtime')
            try:
                with patch('frw.airframes.AirframesService') as service_factory:
                    status = receiver.airframes_selection_status()
                service_factory.assert_not_called()
                self.assertTrue(status['lookup_enabled'])
                self.assertIsNone(receiver._airframes_service)
                self.assertFalse((directory / 'airframes-settings.json').exists())
                self.assertFalse((directory / 'radio-sources.sqlite3').exists())
            finally:
                receiver.log.close()
    def test_existing_explicit_false_lookup_preference_is_preserved_in_selection_status(self):
        self.service.configure({'lookup_enabled': False})
        self.receiver._airframes_service = None
        self.receiver._airframes_profile_checked = False
        status = self.receiver.airframes_selection_status()
        self.assertFalse(status['lookup_enabled'])
        self.assertFalse(self.receiver.airframes_service().preferences()['share_enabled'])

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI')
    def test_key_survives_restart_and_is_never_in_settings_or_status(self):
        key = 'airframes-local-test-key'
        self.service.configure({'lookup_enabled': True, 'api_key': key})
        self.assertTrue(self.receiver.snapshot()['airframes']['lookup_enabled'])
        self.assertNotIn(key, json.dumps(self.service.settings()))
        self.assertNotIn(key, (self.directory / 'airframes-settings.json').read_text())
        self.receiver._airframes_service = None
        self.assertTrue(self.receiver.airframes_selection_status()['lookup_enabled'])
        restored = self.receiver.airframes_service()
        with patch.object(restored.catalog_client, 'query', return_value={'state': 'ready'}) as query:
            restored.query('airframe.icao', {'icao': 'A12345'})
        query.assert_called_once_with('airframe.icao', {'icao': 'A12345'}, key)
        restored.configure({'api_key': ''})
        self.assertFalse(restored.preferences()['has_api_key'])
        self.assertTrue(restored.selection_status()['lookup_enabled'])

    def test_public_aircraft_lookup_preference_survives_restart_without_key(self):
        self.assertTrue(self.service.selection_status()['lookup_enabled'])
        result = Controller(self.receiver, lambda: None).execute(
            '/api/airframes', 'POST', {'lookup_enabled': True})
        self.assertEqual(result.status, 200)
        self.assertFalse(result.data['settings']['has_api_key'])
        self.assertFalse(result.data['settings']['share_enabled'])
        self.receiver._airframes_service = None
        restored = self.receiver.airframes_service()
        self.assertTrue(restored.selection_status()['lookup_enabled'])
        self.assertFalse(restored.preferences()['has_api_key'])
        restored.configure({'lookup_enabled': False})
        self.assertFalse(restored.selection_status()['lookup_enabled'])

    def test_failed_station_settings_save_rolls_back_profile_edit(self):
        profile = {'name': 'Local ACARS decoder', 'protocol': 'acars', 'source': 'udp'}
        with patch('frw.airframes.os.replace', side_effect=OSError('Disk full')):
            with self.assertRaises(OSError):
                self.service.configure({'share_enabled': True, 'profiles': [profile]})
        self.assertFalse(self.service.preferences()['share_enabled'])
        self.assertEqual([], self.service.settings()['profiles'])
        self.receiver._airframes_service = None
        self.assertEqual([], self.receiver.airframes_service().settings()['profiles'])

    def test_disk_error_does_not_break_primary_receiver_settings(self):
        self.service._path.write_text('{"protected_key":"not base64"}')
        self.receiver._airframes_service = None
        status = self.receiver.snapshot()
        self.assertFalse(status['airframes']['lookup_enabled'])
        recovered = self.receiver.airframes_service()
        self.assertTrue(recovered.preferences()['settings_error'])
        recovered.configure({'share_enabled': False})
        self.assertFalse(recovered.preferences()['settings_error'])

    def test_unreadable_optional_source_database_keeps_primary_status_available(self):
        self.service._path.write_text('{}')
        (self.directory / 'radio-sources.sqlite3').write_bytes(b'not a database')
        self.receiver._airframes_service = None
        self.receiver._airframes_profile_checked = False
        self.assertFalse(self.receiver.snapshot()['airframes']['lookup_enabled'])
        self.assertFalse(self.receiver.airframes_selection_status()['lookup_enabled'])
        self.assertEqual(self.receiver.snapshot()['state'], 'stopped')

    def test_control_panel_lists_vessel_and_sonde_reports_separately_from_aircraft_matching(self):
        reports = [{'mmsi': '503000123', 'source_id': 'marine', 'received_at': 100},
                   {'protocol': 'sonde', 'callsign': 'SND1', 'received_at': 101}]
        with patch.object(self.service.sources, 'marine_snapshot', return_value=reports):
            result = Controller(self.receiver, lambda: None).execute('/api/airframes/status')
        self.assertEqual([row['protocol'] for row in result.data['status']['messages']], ['ais', 'sonde'])
        self.assertEqual(self.service.sources.messages_for('ABC123'), [])

    def test_scan_skips_running_primary_and_flarm_and_never_scans_claimed_radios(self):
        self.receiver.thread = Mock()
        self.receiver.thread.is_alive.return_value = True
        self.receiver._primary_device_index = 1
        self.receiver._flarm_thread = Mock()
        self.receiver._flarm_thread.is_alive.return_value = True
        devices = [{'index': str(i), 'serial': f'SDR{i}'} for i in range(3)]
        with patch.object(self.receiver.flarm, 'snapshot', return_value={'device_index': 0}), \
             patch('frw.runtime.inventory_devices', return_value=devices) as scan:
            self.assertEqual(self.receiver.radio_devices()['devices'], devices[2:])
            scan.assert_called_once_with(self.receiver._flarm_executable, 1, skip_indexes=[0])
            with patch.object(self.service.sources, 'reserved_device_aliases', return_value={'2', 'sdr2'}):
                self.assertFalse(self.receiver.radio_devices()['scan_allowed'])
                with self.assertRaises(ConfigError):
                    self.receiver._check_radio_claim('serial:SDR2')
            self.assertEqual(scan.call_count, 1)

    def test_primary_serial_port_is_reserved_from_additional_radio_sources(self):
        self.receiver.settings.value['receiver'] = 'beast-serial'
        self.receiver.settings.value['serial_port'] = 'COM8'
        self.receiver.thread = Mock()
        self.receiver.thread.is_alive.return_value = True
        self.assertIn('COM8', self.receiver._reserved_radios())
        self.service.sources.configure([{
            'id': 'abcdef01-0001', 'name': 'USB serial feed', 'protocol': 'acars',
            'source': 'serial', 'serial_port': 'com8', 'enabled': True,
        }])
        with self.assertRaisesRegex(ValueError, 'already assigned to the primary receiver'):
            self.service.start()

    def test_primary_receiver_start_rejects_serial_port_claimed_by_running_radio_source(self):
        class SerialStream:
            def read(self, _size):
                time.sleep(0.01)
                return b''

            def close(self):
                pass

        self.service.sources.serial_factory = lambda *_args: SerialStream()
        self.service.sources.configure([{
            'id': 'abcdef01-0001', 'name': 'USB serial feed', 'protocol': 'acars',
            'source': 'serial', 'serial_port': 'COM3', 'enabled': True,
        }])
        self.service.start()
        self.receiver.settings.value['receiver'] = 'beast-serial'
        self.receiver.settings.value['serial_port'] = 'com3'
        with self.assertRaisesRegex(ConfigError, 'already assigned to a running radio source'):
            self.receiver.start()

    def test_tcp_decoder_to_airframes_udp_with_real_loopback_sockets(self):
        controller = Controller(self.receiver, lambda: None)
        with socket.socket() as decoder, socket.socket(type=socket.SOCK_DGRAM) as ingest:
            decoder.bind(('127.0.0.1', 0))
            decoder.listen(1)
            decoder.settimeout(3)
            ingest.bind(('127.0.0.1', 0))
            ingest.settimeout(3)
            self.service.uploader.host = '127.0.0.1'
            route = replace(airframes_upload.route_for('acars'), port=ingest.getsockname()[1])
            with patch.dict(airframes_upload._ROUTES, acars=route):
                result = controller.execute('/api/airframes', 'POST', {
                    'share_enabled': True, 'profiles': [{
                        'name': 'ACARS test', 'protocol': 'acars', 'source': 'tcp',
                        'host': '127.0.0.1', 'port': decoder.getsockname()[1],
                        'enabled': True, 'share': True, 'station_id': 'TEST-1'}]})
                self.assertEqual(result.status, 200, result.data)
                result = controller.execute('/api/airframes/start', 'POST', {})
                self.assertEqual(result.status, 200, result.data)
                try:
                    connection, _ = decoder.accept()
                    with connection:
                        connection.sendall(b'{"flight":"TEST123","label":"H1","text":"Test record"}\n')
                        record = json.loads(ingest.recv(8192))
                        self.assertEqual(record['station_id'], 'TEST-1')
                        self.assertEqual(record['flight'], 'TEST123')
                        status = controller.execute('/api/airframes/status').data
                        self.assertEqual(status['status']['messages'][-1]['text'], 'Test record')
                finally:
                    self.service.stop()

    def test_simultaneous_air_and_sea_decoders_on_distinct_usb_radios(self):
        from test_ais_reports import _class_a
        sources = self.service.sources
        sources.device_inventory = lambda: [{'index': '1', 'serial': 'AIR'}, {'index': '2', 'serial': 'SEA'}]
        def decoder(profile, bundle):
            payload = _class_a() if profile['protocol'] == 'ais' else json.dumps({'mode':'adsb', 'body':{'type':'mode_s','icao':'4840D6','callsign':'TEST'}})
            return [sys.executable, '-u', '-c', 'import sys,time; print(sys.argv[1],flush=True);time.sleep(20)', payload]
        sources.decoder_resolver = decoder
        self.service.configure({'profiles': [dict(name=mode, source='decoder', decoder_id='xng', device_index=index,
            frequency_hz=frequency, protocol=mode, enabled=True) for mode,index,frequency in [('adsb',1,1090000000),('ais',2,162000000)]]})
        self.service.start()
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not all(item['accepted'] for item in sources.snapshot()['profiles']):
                time.sleep(.02)
            self.assertEqual({row['protocol'] for row in self.service.snapshot()['status']['messages']}, {'adsb','ais'})
            self.assertTrue(self.service.marine_status()['tracks'][0]['position_current'])
            self.assertEqual(set(sources.claimed_indices()), {1, 2})
            self.assertFalse(self.service.share_enabled)
        finally:
            self.service.stop()
        self.assertFalse(sources.reserved_device_aliases())

    def test_two_managed_decoder_processes_run_concurrently_and_release_devices(self):
        sources = self.service.sources
        sources.device_inventory = lambda: [{'index': '1', 'serial': 'TEST-A'},
                                            {'index': '2', 'serial': 'TEST-B'}]
        def test_decoder(profile, _bundle):
            data = json.dumps({'label': 'H1', 'text': profile['device_serial']})
            return [sys.executable, '-u', '-c',
                    'import sys, time\nprint(sys.argv[1], flush=True)\ntime.sleep(30)', data]
        sources.decoder_resolver = test_decoder
        self.service.configure({'profiles': [
            {'name': name, 'source': 'decoder', 'decoder_id': 'xng', 'device_index': selector,
             'frequency_hz': 131550000, 'protocol': 'acars', 'enabled': True}
            for name, selector in [('First tuner', 1), ('Second tuner', 'serial:TEST-B')]]})
        self.service.start()
        try:
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                status = sources.snapshot()
                if all(p['accepted'] for p in status['profiles']):
                    break
                time.sleep(.02)
            self.assertEqual({row['text'] for row in status['messages']}, {'TEST-A', 'TEST-B'})
            self.assertEqual(set(sources.claimed_indices()), {1, 2})
            with self.assertRaises(ConfigError):
                self.receiver._check_radio_claim(2)
        finally:
            self.service.stop()
        self.assertFalse(sources.reserved_device_aliases())
