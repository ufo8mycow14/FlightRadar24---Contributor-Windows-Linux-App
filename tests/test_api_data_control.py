"""Incoming provider data stays behind the authenticated aircraft display."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/applibs'), str(ROOT / 'work/desktoplibs')]

from frw.config import Settings, validate
from frw.control import Controller
from frw.runtime import Receiver
from frw.server import ControlServer
from frw.api_data_providers import ProviderError, _flightaware_row


class ProviderFixture:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def fetch(self, provider, kind, *, bounds, ident, credentials):
        self.calls.append((provider, kind, bounds, ident, dict(credentials)))
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class ApiDataControlTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.settings = Settings(Path(self.temporary.name))
        self.receiver = Receiver(self.settings, ROOT / 'work/runtime')
        self.controller = Controller(self.receiver, lambda: None)

    def tearDown(self):
        self.receiver.close_api_data()
        self.receiver.stop()
        self.receiver.log.close()
        self.temporary.cleanup()

    def configure_flightaware(self):
        result = self.controller.execute('/api/api-data', 'POST', {
            'bounds': '-34,-36,137,139',
            'providers': {
                'opensky': {
                    'enabled': True, 'positions': True,
                    'daily_limit': 10, 'monthly_limit': 10,
                },
                'flightaware': {
                    'enabled': True, 'positions': True, 'flights': True,
                    'daily_limit': 10, 'monthly_limit': 10,
                    'credentials': {'api_key': 'fixture-aeroapi-key'},
                },
            },
        })
        self.assertEqual(result.status, 200, result.data)
        return self.receiver.api_data_service()

    def test_inspection_returns_sanitized_detail_dto_for_exact_result_row(self):
        service = self.receiver.api_data_service()
        fixture = ProviderFixture()
        service._providers = fixture
        service._last['positions'] = {
            'kind': 'positions', 'provider': 'opensky', 'message': 'Request completed.',
            'received_at': 1700000100.0,
            'rows': [{'icao': 'ABCDEF', 'callsign': 'QF1', 'latitude': -34.9,
                      'longitude': 138.6, 'timestamp': 1700000090,
                      'client_secret': 'must not escape'}],
        }
        result = self.controller.execute('/api/api-data/results')
        row = result.data['positions']['rows'][0]
        self.assertEqual(len(row['row_id']), 32)
        request = {'kind': 'positions', 'provider': 'opensky', 'received_at': 1700000100.0,
                   'index': 0, 'row_id': row['row_id']}
        inspected = self.controller.execute('/api/api-data/inspect', 'POST', request)

        self.assertEqual(inspected.status, 200, inspected.data)
        self.assertEqual(inspected.data['source'], 'api-data')
        self.assertEqual(inspected.data['data_source'], 'OpenSky')
        self.assertEqual(inspected.data['icao'], 'ABCDEF')  # This is the provider's real address.
        self.assertEqual(inspected.data['callsign'], 'QF1')
        self.assertEqual(inspected.data['api_data']['positions'][0]['row']['latitude'], -34.9)
        self.assertNotIn('client_secret', str(inspected.data))
        self.assertEqual(fixture.calls, [])  # Selecting a cached row does not spend an API request.

    def test_inspection_rejects_a_replaced_result_snapshot(self):
        service = self.receiver.api_data_service()
        service._last['flights'] = {
            'kind': 'flights', 'provider': 'flightaware', 'message': 'Request completed.',
            'received_at': 1700000100.0, 'rows': [{'callsign': 'QF1', 'registration': 'VHABC'}],
        }
        row = self.controller.execute('/api/api-data/results').data['flights']['rows'][0]
        service._last['flights'] = {
            'kind': 'flights', 'provider': 'flightaware', 'message': 'Request completed.',
            'received_at': 1700000101.0, 'rows': [{'callsign': 'QF1', 'registration': 'VHABC'}],
        }
        inspected = self.controller.execute('/api/api-data/inspect', 'POST', {
            'kind': 'flights', 'provider': 'flightaware', 'received_at': 1700000100.0,
            'index': 0, 'row_id': row['row_id'],
        })
        self.assertEqual(inspected.status, 409)

    def test_inspection_keeps_flight_details_without_inventing_an_aircraft_address(self):
        service = self.receiver.api_data_service()
        service._last['flights'] = {
            'kind': 'flights', 'provider': 'flightaware', 'message': 'Request completed.',
            'ident': 'QF1', 'received_at': time.time(),
            'rows': [{'callsign': 'QF1', 'registration': 'VHABC', 'origin': 'YSSY',
                      'destination': 'YPAD', 'status': 'En Route', 'arrival_delay_seconds': 120,
                      'filed_altitude_ft': 35000, 'route_distance_miles': 650}],
        }
        row = self.controller.execute('/api/api-data/results').data['flights']['rows'][0]
        inspected = self.controller.execute('/api/api-data/inspect', 'POST', {
            'kind': 'flights', 'provider': 'flightaware',
            'received_at': service.snapshot()['flights']['received_at'],
            'index': 0, 'row_id': row['row_id'],
        })
        self.assertEqual(inspected.status, 200, inspected.data)
        self.assertNotIn('icao', inspected.data)
        self.assertEqual(inspected.data['registration'], 'VHABC')
        self.assertEqual(inspected.data['arrival_delay_seconds'], 120)
        self.assertEqual(inspected.data['filed_altitude_ft'], 35000)
        self.assertEqual(inspected.data['route_distance_miles'], 650)
        self.assertEqual(inspected.data['api_data']['flights'][0]['row']['origin'], 'YSSY')

    def test_inspection_preserves_plane_finder_standard_live_aircraft_fields(self):
        service = self.receiver.api_data_service()
        received_at = 1700000100.0
        service._last['positions'] = {
            'kind': 'positions', 'provider': 'planefinder', 'message': 'Request completed.',
            'received_at': received_at,
            'rows': [{
                'icao': '4005C1', 'callsign': 'BAW183', 'squawk': '1417',
                'aircraft_category': 'A5', 'aircraft_class': 'COMMERCIAL',
                'operator_icao': 'BAW', 'blocked': False,
                'last_movement': 1773088473, 'last_seen': 1773088479,
                'timestamp': 1773088473,
            }],
        }
        row = self.controller.execute('/api/api-data/results').data['positions']['rows'][0]
        inspected = self.controller.execute('/api/api-data/inspect', 'POST', {
            'kind': 'positions', 'provider': 'planefinder', 'received_at': received_at,
            'index': 0, 'row_id': row['row_id'],
        })

        self.assertEqual(inspected.status, 200, inspected.data)
        details = inspected.data['api_data']['positions'][0]['row']
        for key, value in {
            'squawk': '1417', 'aircraft_category': 'A5',
            'aircraft_class': 'COMMERCIAL', 'operator_icao': 'BAW',
            'blocked': False, 'last_movement': 1773088473,
            'last_seen': 1773088479,
        }.items():
            self.assertEqual(details[key], value, key)

        service._last['flights'] = {
            'kind': 'flights', 'provider': 'planefinder', 'message': 'Request completed.',
            'ident': 'BAW183', 'received_at': received_at,
            'rows': [{'icao': '4005C1', 'callsign': 'BAW183', 'vertical_rate': 256,
                      'data_source': 'ADSB', 'squawk': '1417',
                      'aircraft_category': 'A5', 'aircraft_class': 'COMMERCIAL',
                      'operator_icao': 'BAW', 'blocked': False,
                      'last_movement': 1773088473, 'last_seen': 1773088479}],
        }
        row = self.controller.execute('/api/api-data/results').data['flights']['rows'][0]
        inspected = self.controller.execute('/api/api-data/inspect', 'POST', {
            'kind': 'flights', 'provider': 'planefinder', 'received_at': received_at,
            'index': 0, 'row_id': row['row_id'],
        })
        self.assertEqual(inspected.status, 200, inspected.data)
        flight_details = inspected.data['api_data']['flights'][0]['row']
        self.assertEqual(flight_details['last_movement'], 1773088473)
        self.assertEqual(flight_details['last_seen'], 1773088479)
        self.assertEqual(flight_details['aircraft_category'], 'A5')
        self.assertEqual(flight_details['icao'], '4005C1')
        self.assertEqual(flight_details['vertical_rate'], 256)
        self.assertEqual(flight_details['data_source'], 'ADSB')

    def test_flightaware_airport_info_references_remain_plain_text_in_inspection(self):
        normalized = _flightaware_row({
            'ident': 'QF1',
            'origin': {'code': 'YSSY', 'airport_info_url': '/airports/YSSY'},
            'destination': {
                'code': 'YPAD',
                'airport_info_url': 'https://aeroapi.flightaware.com/aeroapi/airports/YPAD',
            },
        })
        self.assertEqual(normalized['origin_airport_info_url'], '/airports/YSSY')
        self.assertEqual(normalized['destination_airport_info_url'],
                         'https://aeroapi.flightaware.com/aeroapi/airports/YPAD')
        invalid = _flightaware_row({
            'ident': 'QF1',
            'origin': {'code': 'YSSY', 'airport_info_url': 'https://attacker.test/airports/YSSY'},
        })
        self.assertNotIn('origin_airport_info_url', invalid)

        service = self.receiver.api_data_service()
        received_at = 1700000100.0
        service._last['flights'] = {
            'kind': 'flights', 'provider': 'flightaware', 'message': 'Request completed.',
            'ident': 'QF1', 'received_at': received_at, 'rows': [normalized],
        }
        row = self.controller.execute('/api/api-data/results').data['flights']['rows'][0]
        inspected = self.controller.execute('/api/api-data/inspect', 'POST', {
            'kind': 'flights', 'provider': 'flightaware', 'received_at': received_at,
            'index': 0, 'row_id': row['row_id'],
        })
        self.assertEqual(inspected.status, 200, inspected.data)
        details = inspected.data['api_data']['flights'][0]['row']
        self.assertEqual(details['origin_airport_info_url'], '/airports/YSSY')
        self.assertEqual(details['destination_airport_info_url'],
                         'https://aeroapi.flightaware.com/aeroapi/airports/YPAD')

    def test_flightaware_position_altitude_change_passes_safe_inspection(self):
        service = self.receiver.api_data_service()
        received_at = 1700000100.0
        service._last['positions'] = {
            'kind': 'positions', 'provider': 'flightaware', 'message': 'Request completed.',
            'received_at': received_at,
            'rows': [{'icao': 'ABCDEF', 'callsign': 'QF1', 'altitude_change': 'climbing'}],
        }
        row = self.controller.execute('/api/api-data/results').data['positions']['rows'][0]
        inspected = self.controller.execute('/api/api-data/inspect', 'POST', {
            'kind': 'positions', 'provider': 'flightaware', 'received_at': received_at,
            'index': 0, 'row_id': row['row_id'],
        })
        self.assertEqual(inspected.status, 200, inspected.data)
        self.assertEqual(inspected.data['api_data']['positions'][0]['row']['altitude_change'], 'climbing')

    def test_selected_aircraft_joins_only_unambiguous_cached_api_rows(self):
        service = self.receiver.api_data_service()
        fixture = ProviderFixture()
        service._providers = fixture
        now = time.time()
        service._clock = lambda: now
        service._by_provider = {
            'positions': {
                'planefinder': {
                    'kind': 'positions', 'provider': 'planefinder', 'message': 'Request completed.',
                    'received_at': now,
                    'rows': [
                        {'icao': 'ABCDEF', 'callsign': 'QF1', 'latitude': -34.9, 'longitude': 138.6},
                        {'callsign': 'QF1', 'latitude': -30.0, 'longitude': 140.0},
                    ],
                },
                'opensky': {
                    'kind': 'positions', 'provider': 'opensky', 'message': 'Request completed.',
                    'received_at': now,
                    'rows': [{'icao': 'ABCDEF', 'callsign': 'QF1', 'origin_country': 'Australia'}],
                },
            },
            'flights': {
                'flightaware': {
                    'kind': 'flights', 'provider': 'flightaware', 'message': 'Request completed.',
                    'ident': 'QF1', 'received_at': now,
                    'rows': [
                        {'callsign': 'QF1', 'registration': 'VHABC', 'origin': 'ADL', 'destination': 'SYD'},
                        {'callsign': 'QF1', 'registration': 'VHOTHER', 'origin': 'MEL', 'destination': 'PER'},
                    ],
                },
            },
        }
        detail = self.controller._matched_api_data(
            'ABCDEF', {'callsign': 'QF1', 'registration': 'VHABC', 'seen': 2,
                       'field_times': {'callsign': now - 30}}, 'VHABC')

        self.assertEqual(len(detail['positions']), 2)
        self.assertEqual({item['provider'] for item in detail['positions']}, {'opensky', 'planefinder'})
        self.assertTrue(all(item['row']['icao'] == 'ABCDEF' for item in detail['positions']))
        self.assertEqual(len(detail['flights']), 1)
        self.assertEqual(detail['flights'][0]['row']['registration'], 'VHABC')
        self.assertEqual(fixture.calls, [])

    def test_selected_aircraft_does_not_join_ambiguous_callsign_only_positions(self):
        service = self.receiver.api_data_service()
        now = time.time()
        service._clock = lambda: now
        service._last['positions'] = {
            'kind': 'positions', 'provider': 'opensky', 'message': 'Request completed.',
            'received_at': now,
            'rows': [{'callsign': 'QF1', 'latitude': -34.9, 'longitude': 138.6},
                     {'callsign': 'QF1', 'latitude': -33.9, 'longitude': 151.2}],
        }
        detail = self.controller._matched_api_data('ABCDEF', {'callsign': 'QF1'}, '')
        self.assertEqual(detail['positions'], [])

    def test_selected_aircraft_does_not_join_stale_api_position_or_flight_observations(self):
        service = self.receiver.api_data_service()
        now = time.time()
        service._clock = lambda: now
        service._last = {
            'positions': {
                'kind': 'positions', 'provider': 'opensky', 'message': 'Request completed.',
                'received_at': now,
                'rows': [{'icao': 'ABCDEF', 'callsign': 'QF1', 'latitude': -34.9,
                          'longitude': 138.6, 'timestamp': now - 901}],
            },
            'flights': {
                'kind': 'flights', 'provider': 'flightaware', 'message': 'Request completed.',
                'ident': 'QF1', 'received_at': now,
                'rows': [{'callsign': 'QF1', 'registration': 'VHABC', 'origin': 'ADL',
                          'destination': 'SYD', 'timestamp': now - 7201}],
            },
        }
        detail = self.controller._matched_api_data(
            'ABCDEF', {'callsign': 'QF1', 'registration': 'VHABC', 'seen': 5,
                       'field_times': {'callsign': now - 30}}, 'VHABC')
        self.assertEqual(detail, {'positions': [], 'flights': []})

    def test_get_does_not_spend_requests_or_mix_results_into_receiver(self):
        service = self.receiver.api_data_service()
        fixture = ProviderFixture()
        service._providers = fixture

        settings = self.controller.execute('/api/api-data')
        results = self.controller.execute('/api/api-data/results')
        status = self.controller.execute('/api/status')

        self.assertEqual(settings.status, 200)
        self.assertEqual(results.status, 200)
        self.assertEqual(set(results.data), {'positions', 'flights', 'by_provider'})
        self.assertEqual(set(results.data['by_provider']), {'positions', 'flights'})
        self.assertNotIn('api_data', status.data)
        self.assertFalse(settings.data['providers']['flightaware']['enabled'])
        self.assertEqual(fixture.calls, [])
        self.assertEqual(self.receiver.feeder.state, 'stopped')
        self.assertIsNone(self.receiver.contributor_stream)
        self.assertEqual(self.receiver.outputs, {})

    def test_results_keep_the_latest_success_per_provider_for_detail_use(self):
        service = self.receiver.api_data_service()
        service._by_provider['positions'] = {
            'opensky': {'kind': 'positions', 'provider': 'opensky', 'message': 'Request completed.',
                        'received_at': time.time(), 'rows': [{'icao': 'ABCDEF', 'latitude': -34.9}]},
            'planefinder': {'kind': 'positions', 'provider': 'planefinder', 'message': 'Request completed.',
                            'received_at': time.time(), 'rows': [{'icao': 'ABCDEF', 'registration': 'VHABC'}]},
        }
        result = self.controller.execute('/api/api-data/results')
        self.assertEqual(set(result.data['by_provider']['positions']), {'opensky', 'planefinder'})
        self.assertEqual(result.data['by_provider']['positions']['opensky']['rows'][0]['icao'], 'ABCDEF')
        self.assertEqual(len(result.data['by_provider']['positions']['planefinder']['rows'][0]['row_id']), 32)

    @unittest.skipUnless(os.name == 'nt', 'Saving the fixture AeroAPI key uses Windows DPAPI')
    def test_authenticated_routes_fall_back_and_keep_provider_data_out_of_receiver_outputs(self):
        fixture = ProviderFixture(
            ProviderError('fixture rate limit', retry_after=30, status=429),
            ([{
                'icao': None, 'callsign': 'QFA12', 'latitude': -35.2, 'longitude': 138.5,
                'origin': 'YPPH', 'destination': 'YPAD',
                'departure_time': '2026-12-07T12:00:00Z',
            }], None),
        )
        with patch.object(self.receiver.feeder, 'start', side_effect=AssertionError('API requests never start a feeder')):
            service = self.configure_flightaware()
            service._providers = fixture
            server = ControlServer(('127.0.0.1', 0), self.receiver, ROOT / 'src/frw/web')
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True)
            thread.start()
            base = server.url
            authorization = 'Bearer ' + server.token
            try:
                request = urllib.request.Request(base + 'api/api-data')
                with self.assertRaises(urllib.error.HTTPError) as denied:
                    urllib.request.urlopen(request, timeout=2)
                self.assertEqual(denied.exception.code, 401)

                def send(method, path, body=None):
                    headers = {'Authorization': authorization}
                    payload = None
                    if body is not None:
                        headers['Content-Type'] = 'application/json'
                        payload = json.dumps(body).encode()
                    request = urllib.request.Request(base + path, data=payload,
                                                     headers=headers, method=method)
                    with urllib.request.urlopen(request, timeout=3) as response:
                        payload = response.read()
                        if response.headers.get_content_type() == 'application/zip':
                            return payload
                        return json.loads(payload)

                safe_settings = send('GET', 'api/api-data')
                self.assertTrue(safe_settings['providers']['flightaware']['has_credentials'])
                self.assertNotIn('fixture-aeroapi-key', json.dumps(safe_settings))
                before = fixture.calls.copy()
                self.assertEqual(set(send('GET', 'api/api-data/results')),
                                 {'positions', 'flights', 'by_provider'})
                self.assertEqual(fixture.calls, before)

                result = send('POST', 'api/api-data/refresh',
                              {'kind': 'positions', 'ident': ''})
                self.assertEqual(result['provider'], 'flightaware')
                self.assertEqual(result['rows'][0]['callsign'], 'QFA12')
                self.assertEqual([call[0] for call in fixture.calls], ['opensky', 'flightaware'])
                self.assertEqual(fixture.calls[1][3], '')
                self.assertEqual(fixture.calls[1][4], {'api_key': 'fixture-aeroapi-key'})

                status = send('GET', 'api/status')
                self.assertNotIn('api_data', status)
                self.assertNotIn('QFA12', json.dumps(status))
                self.assertEqual(self.receiver.outputs, {})
                self.assertIsNone(self.receiver.contributor_stream)
                self.assertEqual(self.receiver.feeder.state, 'stopped')

                with zipfile.ZipFile(io.BytesIO(send('GET', 'api/diagnostics'))) as archive:
                    diagnostic = b''.join(archive.read(name) for name in archive.namelist())
                self.assertNotIn(b'fixture-aeroapi-key', diagnostic)
                self.assertNotIn(b'QFA12', diagnostic)
                self.assertNotIn('fixture-aeroapi-key', self.controller.execute('/api/export').data)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(3)

    def test_playback_and_practice_never_start_api_requests(self):
        service = self.receiver.api_data_service()
        fixture = ProviderFixture()
        service._providers = fixture
        self.assertEqual(self.controller.execute('/api/api-data', 'POST', {
            'bounds': '-34,-36,137,139',
            'automatic': True,
            'providers': {'opensky': {'enabled': True, 'positions': True}},
        }).status, 200)

        self.settings.value['receiver'] = 'iq-file'
        rejected = self.controller.execute('/api/api-data/refresh', 'POST', {'kind': 'positions'})
        self.assertEqual(rejected.status, 409)
        self.receiver.tick_api_data()
        time.sleep(0.03)
        self.assertEqual(fixture.calls, [])

        self.settings.value['receiver'] = 'practice'
        rejected = self.controller.execute('/api/api-data/refresh', 'POST', {'kind': 'positions'})
        self.assertEqual(rejected.status, 409)
        self.receiver.tick_api_data()
        time.sleep(0.03)
        self.assertEqual(fixture.calls, [])

    def test_headless_server_ticks_incoming_refresh_without_get_route_side_effects(self):
        fixture = ProviderFixture(([{'icao': '406A9F', 'callsign': 'TEST123'}], 399))
        service = self.receiver.api_data_service()
        service._providers = fixture
        self.controller.execute('/api/api-data', 'POST', {
            'bounds': '-34,-36,137,139', 'automatic': True, 'interval_seconds': 15,
            'providers': {'opensky': {'enabled': True, 'positions': True}},
        })
        service._next_due = time.time() - 1
        server = ControlServer(('127.0.0.1', 0), self.receiver, ROOT / 'src/frw/web')
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 2
            while not fixture.calls and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(fixture.calls), 1)
            self.assertEqual(fixture.calls[0][0:2], ('opensky', 'positions'))
            self.assertEqual(server.controller.execute('/api/api-data/results').data['positions']['provider'], 'opensky')
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)


if __name__ == '__main__':
    unittest.main()
