"""Local-only integration coverage for the Plane Finder settings and data path."""
from pathlib import Path
import io
import gzip
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/applibs')]

from frw.config import Settings, validate
from frw.control import Controller
from frw.planefinder import PlaneFinderService
from frw.planefinder_transport import ENDPOINT, PlaneFinderTransport
from frw.runtime import Receiver
from frw.streams import Broadcast, Frame


def _seal(value):
    return b'test-sealed:' + value


def _unseal(value):
    if not value.startswith(b'test-sealed:'):
        raise ValueError('invalid test secret')
    return value[len(b'test-sealed:'):]


class PlaneFinderIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(Path(self.temp.name))
        self.settings.save(validate({**self.settings.value, 'latitude': -34.9, 'longitude': 138.6}))
        self.receiver = Receiver(self.settings, ROOT / 'work/runtime')
        self.controller = Controller(self.receiver, lambda: None)
        self.sent = []
        self.uploaded = threading.Event()

        sent = self.sent
        uploaded = self.uploaded

        class LocalPeer:
            def __init__(self, code):
                sent.append(('share_code', code))

            def submit_observations(self, observations, *, receiver_location, receiver_format):
                sent.append((observations, receiver_location, receiver_format))
                uploaded.set()
                return types.SimpleNamespace(metadata=[{
                    'decimal_adshex': int(observations[0]['icao'], 16),
                    'reg': 'VH-OQA',
                    'flight_number': observations[0].get('callsign', ''),
                    'route': 'SYD-MEL',
                    'type': 'A388',
                }], sent_count=len(observations))

        self.receiver.planefinder = PlaneFinderService(
            self.settings.directory,
            transport_factory=LocalPeer,
            secret_protect=_seal,
            secret_unprotect=_unseal,
        )

    def tearDown(self):
        self.receiver.stop()
        self.receiver.log.close()
        self.temp.cleanup()

    def test_combined_save_without_coordinates_keeps_code_until_sharing_can_start(self):
        self.settings.save({**self.settings.value, 'latitude': None, 'longitude': None})
        saved = self.controller.execute('/api/planefinder', 'POST', {
            'enabled': True, 'receive_metadata': False, 'share_code': 'manual-test-code',
        })
        self.assertEqual(saved.status, 200, saved.data)
        self.assertTrue(saved.data['has_share_code'])
        self.assertFalse(saved.data['enabled'])
        self.assertIn('latitude and longitude', saved.data['save_notice'])
        self.assertNotIn('manual-test-code', json.dumps(saved.data))

        self.receiver.planefinder = PlaneFinderService(
            self.settings.directory, secret_protect=_seal, secret_unprotect=_unseal)
        status = self.controller.execute('/api/planefinder').data
        self.assertTrue(status['has_share_code'])
        self.assertFalse(status['enabled'])
        self.assertFalse(status['receive_metadata'])
        self.assertEqual(self.controller.execute('/api/planefinder', 'POST', {'enabled': True}).status, 400)
        self.settings.save({**self.settings.value, 'latitude': 0.0, 'longitude': 0.0})
        enabled = self.controller.execute('/api/planefinder', 'POST', {'enabled': True})
        self.assertEqual(enabled.status, 200, enabled.data)
        self.assertTrue(enabled.data['enabled'])
        self.assertEqual(self.sent, [])

    def test_settings_upload_metadata_privacy_and_disconnect(self):
        settings_before = self.settings.path.read_bytes()
        code_path = self.settings.directory / 'planefinder-sharecode'
        code_before = code_path.read_bytes() if code_path.exists() else None
        draft = self.controller.execute('/api/planefinder/register', 'POST', {})
        self.assertEqual(draft.status, 200, draft.data)
        self.assertTrue(draft.data['mailto'].startswith('mailto:support@planefinder.net?'))
        self.assertEqual(self.settings.path.read_bytes(), settings_before)
        self.assertEqual(code_path.read_bytes() if code_path.exists() else None, code_before)

        configured = self.controller.execute('/api/planefinder', 'POST', {
            'enabled': True,
            'receive_metadata': True,
            'share_code': 'LOCALTEST1234',
        })
        self.assertEqual(configured.status, 200, configured.data)
        self.assertTrue(configured.data['has_share_code'])
        self.assertNotIn('LOCALTEST1234', json.dumps(configured.data))

        self.assertTrue(self.receiver.planefinder.receiver_started(
            (-34.9, 138.6), 'beast-tcp'))
        self.assertTrue(self.receiver.planefinder.submit_observation({
            'icao': '40621D', 'callsign': 'QFA1', 'latitude': -34.9,
            'longitude': 138.6, 'altitude': 12000,
        }, source='beast-tcp', timestamp=time.time()))
        self.assertTrue(self.uploaded.wait(2), 'fake local peer did not receive an upload')

        deadline = time.monotonic() + 2
        while self.receiver.planefinder.status()['sent'] != 1 and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(self.receiver.planefinder.status()['sent'], 1)
        self.assertEqual(self.sent[0], ('share_code', 'LOCALTEST1234'))
        uploaded_observations, location, receiver_format = self.sent[1]
        self.assertEqual(location, (-34.9, 138.6))
        self.assertEqual(receiver_format, 'beast-tcp')
        self.assertEqual(uploaded_observations[0]['icao'], '40621D')
        self.assertNotIn('planefinder_data', uploaded_observations[0])

        with patch.object(self.receiver.aircraft, 'detail', return_value={
                'icao': '40621D', 'callsign': 'QFA1', 'latitude': -34.9, 'longitude': 138.6}):
            detail = self.controller.execute('/api/aircraft/40621D')
            path = '/api/aircraft/40621D/photo'
            with patch('frw.control.lookup_aircraft_photos', return_value={'state': 'empty', 'photos': []}) as photos:
                self.assertEqual(self.controller.execute(path, 'POST', {'registration': 'VH-OTHER'}).status, 409)
                photos.assert_not_called()
                result = self.controller.execute(path, 'POST', {'registration': 'VH-OQA'})
                self.assertEqual((result.status, result.data['state']), (200, 'empty'))
                photos.assert_called_once_with('VH-OQA')
                self.assertEqual(self.controller.execute('/api/aircraft/40621D').data, detail.data)
        self.assertEqual(detail.status, 200)
        self.assertEqual(detail.data['planefinder']['registration'], 'VH-OQA')
        self.assertEqual(detail.data['planefinder']['provider'], 'Plane Finder')

        archive_result = self.controller.execute('/api/diagnostics')
        self.assertEqual(archive_result.status, 200)
        with zipfile.ZipFile(io.BytesIO(archive_result.data)) as archive:
            contents = b''.join(archive.read(name) for name in archive.namelist())
        for private in (b'LOCALTEST1234', b'-34.9', b'138.6'):
            self.assertNotIn(private, contents)

        disconnected = self.controller.execute('/api/planefinder/disconnect', 'POST', {})
        self.assertEqual(disconnected.status, 200, disconnected.data)
        self.assertFalse(disconnected.data['enabled'])
        self.assertFalse(disconnected.data['has_share_code'])
        self.assertEqual(disconnected.data['metadata_count'], 0)
        self.assertEqual(self.receiver.planefinder.status()['state'], 'disabled')

    def test_photo_lookup_discards_a_result_if_the_encounter_changes(self):
        path = '/api/aircraft/40621D/photo'
        with patch.object(self.receiver.aircraft, 'detail', side_effect=[{'callsign': 'QFA1'}, None]), \
             patch.object(self.receiver.planefinder, 'metadata_for', return_value={'registration': 'VH-OQA'}), \
             patch('frw.control.lookup_aircraft_photos', return_value={'state': 'ready', 'photos': ['old']}) as photos:
            result = self.controller.execute(path, 'POST', {'registration': 'VH-OQA'})
            self.assertEqual(result.status, 409)
            self.assertNotIn('photos', result.data)
            photos.assert_called_once_with('VH-OQA')

    def test_history_endpoints_accept_only_live_24_hour_reports(self):
        for path in ('/api/receiver-performance', '/api/receiver-coverage'):
            result = self.controller.execute(path + '?hours=24&mode=live')
            self.assertEqual(result.status, 200, result.data)
            self.assertEqual(result.data['points'], [])
            self.assertEqual(result.data['mode'], 'live')
            for query in ('?mode=playback', '?hours=48', '?hours=24&hours=24'):
                self.assertEqual(self.controller.execute(path + query).status, 400)

    def test_mlat_status_distinguishes_disabled_from_unsupported_sender(self):
        off = self.controller.execute('/api/planefinder')
        self.assertEqual(off.status, 200)
        self.assertEqual(off.data['mlat_status'], 'disabled')
        self.assertNotIn('share_code', off.data)

        self.receiver.planefinder.configure(
            {'enabled': True, 'receive_metadata': True}, share_code='LOCALTEST1234')
        on = self.controller.execute('/api/planefinder')
        self.assertEqual(on.data['mlat_status'], 'unsupported_receiver')
        self.assertIn('not a Plane Finder MLAT-qualified receiver', on.data['mlat_message'])
        self.assertNotIn('share_code', on.data)
        full_status = self.controller.execute('/api/status')
        self.assertEqual(full_status.data['planefinder']['mlat_status'], 'unsupported_receiver')

    @unittest.skipUnless(
        os.name == 'nt'
        and (ROOT / 'work/runtime/decoder/dump1090.exe').is_file()
        and (ROOT / 'work/decoder-test/synthetic.uc8').is_file(),
        'Windows decoder and synthetic I/Q fixture are required',
    )
    def test_decoded_playback_never_reaches_plane_finder_transport(self):
        configured = self.controller.execute('/api/planefinder', 'POST', {
            'enabled': True,
            'receive_metadata': True,
            'share_code': 'LOCALTEST1234',
        })
        self.assertEqual(configured.status, 200, configured.data)
        self.settings.save(validate({
            **self.settings.value,
            'receiver': 'iq-file',
            'iq_file': str(ROOT / 'work/decoder-test/synthetic.uc8'),
            'sample_rate': 2000000,
            'error_correction': 0,
        }))

        started = self.controller.execute('/api/start', 'POST', {})
        self.assertEqual(started.status, 200, started.data)
        self.receiver.thread.join(15)
        self.assertFalse(self.receiver.thread.is_alive(), 'synthetic playback did not finish')
        self.assertEqual(self.receiver.state, 'playback complete')
        self.assertEqual(self.receiver.frames, 48)
        self.assertEqual(self.sent, [], 'playback must not construct or call the upload transport')
        self.assertEqual(self.receiver.planefinder.status()['sent'], 0)
        self.assertEqual(self.receiver.planefinder.status()['metadata_count'], 0)

    def test_controller_live_beast_input_decodes_and_reaches_local_transport(self):
        source = Broadcast('127.0.0.1', 0)
        request_seen = threading.Event()
        captured_requests = []

        class MemoryResponse:
            status = 200
            headers = {}

            def __init__(self):
                self.payload = json.dumps({
                    'success': True,
                    'payload': {'aircraft_metadata': {
                        '4840D6': ['VH-OQA', 'KLM1023', 'SYD-MEL', 'A388'],
                    }},
                }).encode('utf-8')

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def getcode(self):
                return self.status

            def read(self, limit=-1):
                return self.payload if limit < 0 else self.payload[:limit]

        class MemoryOpener:
            def open(self, request, *, timeout):
                captured_requests.append((request, timeout))
                request_seen.set()
                return MemoryResponse()

        try:
            self.receiver.planefinder = PlaneFinderService(
                self.settings.directory,
                transport_factory=lambda code: PlaneFinderTransport(code, opener=MemoryOpener()),
                secret_protect=_seal,
                secret_unprotect=_unseal,
            )
            self.settings.save(validate({
                **self.settings.value,
                'receiver': 'beast-tcp',
                'host': '127.0.0.1',
                'input_port': source.port,
            }))
            configured = self.controller.execute('/api/planefinder', 'POST', {
                'enabled': True,
                'receive_metadata': True,
                'share_code': 'LOCALTEST1234',
            })
            self.assertEqual(configured.status, 200, configured.data)

            started = self.controller.execute('/api/start', 'POST', {})
            self.assertEqual(started.status, 200, started.data)
            deadline = time.monotonic() + 3
            while not source.clients and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(source.clients, 'receiver did not connect to the loopback Beast source')

            payload = bytes.fromhex('8D4840D6202CC371C32CE0576098')
            source.publish(Frame(payload, 0x123456, 90).beast())
            self.assertTrue(request_seen.wait(3), 'isolated HTTP opener did not receive decoded traffic')
            deadline = time.monotonic() + 3
            detail = None
            while detail is None and time.monotonic() < deadline:
                detail = self.controller.execute('/api/aircraft/4840D6')
                if detail.status != 200:
                    time.sleep(.01)
                    detail = None
            self.assertIsNotNone(detail, 'actual Aircraft decoder did not produce an ICAO detail record')
            self.assertEqual(detail.status, 200)
            self.assertEqual(detail.data['callsign'].strip(), 'KLM1023')
            self.assertEqual(detail.data['planefinder']['registration'], 'VH-OQA')
            self.assertEqual(detail.data['planefinder']['flight_number'], 'KLM1023')
            self.assertTrue(request_seen.wait(2), 'isolated upload opener was not called')

            request, timeout = captured_requests[0]
            self.assertEqual(request.full_url, ENDPOINT)
            self.assertEqual(request.get_method(), 'POST')
            self.assertEqual(timeout, 10)
            self.assertEqual(request.get_header('Content-encoding'), 'gzip')
            wire_payload = json.loads(gzip.decompress(request.data).decode('utf-8'))
            aircraft = wire_payload['aircraft_list']
            self.assertEqual(aircraft['4840D6']['callsign'], 'KLM1023')
            self.assertNotIn('icao', aircraft['4840D6'])
            self.assertEqual(wire_payload['metadata']['sharecode'], 'LOCALTEST1234')
            self.assertEqual((wire_payload['metadata']['lat'], wire_payload['metadata']['lon']),
                             (-34.9, 138.6))
        finally:
            self.controller.execute('/api/stop', 'POST', {})
            source.close()

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI profile storage')
    def test_share_code_survives_isolated_windows_profile_restart(self):
        first = PlaneFinderService(self.settings.directory)
        first.configure({'enabled': True}, share_code='TEMP-PROFILE-TEST-CODE')
        stored = (self.settings.directory / 'planefinder-sharecode.dpapi').read_bytes()
        self.assertNotIn(b'TEMP-PROFILE-TEST-CODE', stored)

        restarted = PlaneFinderService(self.settings.directory)
        self.assertTrue(restarted.preferences()['has_share_code'])
        self.assertTrue(restarted.snapshot()['enabled'])
        restarted.disconnect()


if __name__ == '__main__':
    unittest.main(verbosity=2)
