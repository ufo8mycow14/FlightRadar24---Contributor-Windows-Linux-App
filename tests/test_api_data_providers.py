"""Fixture tests for bounded OpenSky and AeroAPI requests."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from email.message import Message
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from frw.api_data_providers import ApiDataProviders, ProviderError, _flightaware_row


class Response:
    def __init__(self, value, headers=None, status=200):
        self.body = json.dumps(value).encode()
        self.headers = Message()
        self.headers['Content-Type'] = 'application/json'
        for name, item in (headers or {}).items():
            self.headers[name] = str(item)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size=-1):
        return self.body[:size]


class Opener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class ProviderTests(unittest.TestCase):
    @staticmethod
    def usage(cost=0):
        return Response({'total_cost': cost, 'total_discount_cost': cost,
                         'total_calls': 0, 'resource_details': []})

    def test_opensky_bbox_units_header_and_timestamp(self):
        opener = Opener([Response({'time': 100, 'states': [[
            'abc123', ' FLT123 ', 'Australia', 98, 99, 138.6, -34.9,
            1000, False, 100, 270, 0, None, 1100, '1234', False, 0,
        ]]}, {'X-Rate-Limit-Remaining': '399'})])
        api = ApiDataProviders(opener=opener)
        rows, remaining = api.fetch('opensky', 'positions', bounds='-30,-35,130,140',
                                    ident='', credentials={})
        request, timeout = opener.requests[0]
        query = parse_qs(urlsplit(request.full_url).query)
        self.assertEqual(query, {'lamin': ['-35.0'], 'lomin': ['130.0'],
                                 'lamax': ['-30.0'], 'lomax': ['140.0']})
        self.assertEqual(timeout, 12)
        self.assertEqual(remaining, 399)
        self.assertEqual(rows[0]['icao'], 'abc123')
        self.assertEqual(rows[0]['callsign'], 'FLT123')
        self.assertEqual(rows[0]['altitude'], 3281)
        self.assertEqual(rows[0]['groundspeed'], 194)
        self.assertEqual(rows[0]['timestamp'], 98)

    def test_opensky_does_not_invent_a_position_timestamp(self):
        opener = Opener([Response({'time': 100, 'states': [[
            'abc123', 'FLT123', 'Australia', None, 99, 138.6, -34.9,
            None, False, None, None,
        ]]})])
        api = ApiDataProviders(opener=opener)
        rows, _ = api.fetch('opensky', 'positions', bounds='', ident='abc123', credentials={})
        self.assertNotIn('timestamp', rows[0])

    def test_opensky_retains_aviation_state_and_receiver_provenance_fields(self):
        opener = Opener([Response({'time': 100, 'states': [[
            'abc123', ' QF1 ', 'Australia', 98, 99, 138.6, -34.9,
            1000, False, 100, 270, -2, [12, 24], 1100, '1234', False, 2, 4,
        ]]})])
        api = ApiDataProviders(opener=opener)
        rows, _ = api.fetch('opensky', 'positions', bounds='-30,-35,130,140',
                            ident='', credentials={})
        row = rows[0]
        self.assertEqual(row['origin_country'], 'Australia')
        self.assertIs(row['on_ground'], False)
        self.assertEqual(row['vertical_rate_mps'], -2)
        self.assertEqual(row['vertical_rate'], -394)
        self.assertEqual(row['position_source_name'], 'MLAT')
        self.assertEqual(row['category_name'], 'Large')
        self.assertEqual(row['sensors'], [12, 24])
        self.assertEqual(row['time_position'], 98)
        self.assertEqual(row['last_contact'], 99)

    def test_opensky_explicit_null_states_is_a_successful_empty_result(self):
        opener = Opener([Response({'time': 100, 'states': None},
                                  {'X-Rate-Limit-Remaining': '399'})])
        api = ApiDataProviders(opener=opener)
        rows, remaining = api.fetch('opensky', 'positions', bounds='-30,-35,130,140',
                                    ident='', credentials={})
        self.assertEqual(rows, [])
        self.assertEqual(remaining, 399)
        self.assertEqual(len(opener.requests), 1)

    def test_opensky_missing_states_field_is_still_rejected(self):
        api = ApiDataProviders(opener=Opener([Response({'time': 100})]))
        with self.assertRaisesRegex(ProviderError, 'unexpected positions response'):
            api.fetch('opensky', 'positions', bounds='-30,-35,130,140',
                      ident='', credentials={})

    def test_open_sky_forget_is_nonblocking_and_rejects_pending_old_token(self):
        import threading
        entered, release = threading.Event(), threading.Event()

        class DelayedOpener(Opener):
            def open(self, request, timeout):
                self.requests.append((request, timeout))
                if request.full_url == ApiDataProviders.OPEN_SKY_TOKEN:
                    entered.set()
                    if not release.wait(2):
                        raise TimeoutError('fixture timeout')
                    return Response({'access_token': 'old-token', 'expires_in': 1800})
                return Response({'time': 100, 'states': []})

        opener = DelayedOpener([])
        api = ApiDataProviders(opener=opener, clock=lambda: 50)
        failures = []

        def request():
            try:
                api.fetch('opensky', 'positions', bounds='', ident='abc123',
                          credentials={'client_id': 'old-id', 'client_secret': 'old-secret',
                                       '_credential_revision': 0})
            except ProviderError as error:
                failures.append(error)

        worker = threading.Thread(target=request)
        worker.start()
        self.assertTrue(entered.wait(1))
        api.forget_credentials('opensky', revision=1)
        release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].status, 401)
        self.assertEqual(len(opener.requests), 1)

    def test_opensky_oauth_is_cached_and_sent_only_as_bearer_header(self):
        opener = Opener([
            Response({'access_token': 'fixture-bearer', 'expires_in': 1800}),
            Response({'time': 100, 'states': []}, {'X-Rate-Limit-Remaining': '4000'}),
            Response({'time': 101, 'states': []}),
        ])
        api = ApiDataProviders(opener=opener, clock=lambda: 50)
        credentials = {'client_id': 'client-id', 'client_secret': 'client-secret'}
        api.fetch('opensky', 'positions', bounds='', ident='abc123', credentials=credentials)
        api.fetch('opensky', 'positions', bounds='', ident='abc123', credentials=credentials)
        token_request, _ = opener.requests[0]
        first_states, _ = opener.requests[1]
        self.assertEqual(token_request.full_url, ApiDataProviders.OPEN_SKY_TOKEN)
        self.assertIn('client_secret=client-secret', token_request.data.decode())
        self.assertEqual(first_states.get_header('Authorization'), 'Bearer fixture-bearer')
        self.assertNotIn('client-secret', first_states.full_url)
        self.assertEqual(len(opener.requests), 3)

    def test_opensky_drops_old_oauth_credential_cache_when_key_changes(self):
        opener = Opener([
            Response({'access_token': 'first-token', 'expires_in': 1800}),
            Response({'time': 100, 'states': []}),
            Response({'access_token': 'second-token', 'expires_in': 1800}),
            Response({'time': 101, 'states': []}),
        ])
        api = ApiDataProviders(opener=opener, clock=lambda: 50)
        first = {'client_id': 'first-id', 'client_secret': 'first-secret'}
        second = {'client_id': 'second-id', 'client_secret': 'second-secret'}
        api.fetch('opensky', 'positions', bounds='', ident='abc123', credentials=first)
        api.fetch('opensky', 'positions', bounds='', ident='abc123', credentials=second)
        self.assertEqual(len(opener.requests), 4)
        self.assertEqual(opener.requests[1][0].get_header('Authorization'), 'Bearer first-token')
        self.assertEqual(opener.requests[3][0].get_header('Authorization'), 'Bearer second-token')

    def test_flightaware_search_uses_exact_bbox_and_single_page(self):
        opener = Opener([self.usage(4.9), Response({'flights': [{
            'ident': 'QFA123', 'fa_flight_id': 'FAA-PRIVATE-ID',
            'ident_icao': 'QFA123', 'ident_iata': 'QF123',
            'registration': 'VHABC', 'scheduled_out': '2026-12-07T01:02:03Z',
            'scheduled_in': '2026-12-07T02:02:03Z', 'origin': {'code': 'YSSY'},
            'destination': {'code': 'YMML'}, 'last_position': {
                'latitude': -34.9, 'longitude': 138.6, 'altitude': 35,
                'groundspeed': 240, 'heading': 180,
                'timestamp': '2026-12-07T01:02:03Z',
            },
        }]}, {'X-Rate-Limit-Remaining': '40'})])
        api = ApiDataProviders(opener=opener)
        rows, remaining = api.fetch('flightaware', 'positions', bounds='-30,-35,130,140',
                                    ident='', credentials={'api_key': 'test-key'})
        usage_request, _ = opener.requests[0]
        request, timeout = opener.requests[1]
        usage_query = parse_qs(urlsplit(usage_request.full_url).query)
        self.assertEqual(usage_query, {'start': ['2026-12-01'], 'all_keys': ['true']})
        query = parse_qs(urlsplit(request.full_url).query)
        self.assertEqual(query['max_pages'], ['1'])
        self.assertEqual(query['query'], ['-latlong "-35 130 -30 140"'])
        self.assertEqual(request.get_header('X-apikey'), 'test-key')
        self.assertEqual(timeout, 12)
        self.assertIsNone(remaining)
        self.assertNotIn('icao', rows[0])
        self.assertEqual(rows[0]['fa_flight_id'], 'FAA-PRIVATE-ID')
        self.assertEqual(rows[0]['altitude'], 3500)
        self.assertEqual(rows[0]['groundspeed'], 240)
        self.assertEqual(rows[0]['origin'], 'YSSY')
        self.assertEqual(rows[0]['departure_time'], '2026-12-07T01:02:03Z')
        self.assertEqual(rows[0]['arrival_time'], '2026-12-07T02:02:03Z')
        self.assertEqual(rows[0]['ident_iata'], 'QF123')
        self.assertEqual(rows[0]['fa_flight_id'], 'FAA-PRIVATE-ID')
        self.assertNotIn('icao', rows[0])

    def test_flightaware_preserves_all_reported_timing_airport_and_unit_fields(self):
        row = _flightaware_row({
            'ident': 'QFA123', 'fa_flight_id': 'fa-1', 'operator': 'QFA',
            'flight_number': '123', 'registration': 'VHABC', 'aircraft_type': 'B738',
            'origin': {'code_icao': 'YSSY', 'code_iata': 'SYD', 'name': 'Sydney Airport',
                       'city': 'Sydney', 'timezone': 'Australia/Sydney'},
            'destination': {'code': 'YPAD', 'name': 'Adelaide Airport'},
            'actual_runway_off': '16R', 'actual_runway_on': '23',
            'scheduled_out': '2026-12-07T01:00:00Z', 'estimated_out': '2026-12-07T01:05:00Z',
            'actual_off': '2026-12-07T01:12:00Z', 'scheduled_in': '2026-12-07T02:30:00Z',
            'departure_delay': 300, 'arrival_delay': -30, 'filed_airspeed': 440,
            'route_distance': 650, 'filed_altitude': 350, 'filed_ete': 5100,
            'codeshares': ['QF123', 'AA123'], 'blocked': False, 'cancelled': False,
            'last_position': {'latitude': -34.9, 'longitude': 138.6, 'timestamp': '2026-12-07T01:20:00Z',
                              'altitude': 35, 'groundspeed': 240, 'update_type': 'ADS-B',
                              'altitude_change': 'climbing'},
        })
        self.assertEqual(row['origin_name'], 'Sydney Airport')
        self.assertEqual(row['origin_city'], 'Sydney')
        self.assertEqual(row['origin_timezone'], 'Australia/Sydney')
        self.assertEqual(row['actual_runway_off'], '16R')
        self.assertEqual(row['estimated_out'], '2026-12-07T01:05:00Z')
        self.assertEqual(row['departure_delay_seconds'], 300)
        self.assertEqual(row['arrival_delay_seconds'], -30)
        self.assertEqual(row['filed_airspeed_knots'], 440)
        self.assertEqual(row['route_distance_miles'], 650)
        self.assertEqual(row['filed_altitude_ft'], 35000)
        self.assertEqual(row['filed_ete_seconds'], 5100)
        self.assertEqual(row['codeshares'], ['QF123', 'AA123'])
        self.assertIs(row['blocked'], False)
        self.assertEqual(row['position_source'], 'ADS-B')
        self.assertEqual(row['altitude_change'], 'climbing')

    def test_flightaware_allowance_uses_monthly_actual_cost_and_pending_reservations(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc).timestamp()
        opener = Opener([
            self.usage('4.90'), Response({'flights': []}),
            self.usage('4.90'), Response({'flights': []}),
            self.usage('4.90'),
        ])
        with tempfile.TemporaryDirectory() as directory:
            api = ApiDataProviders(directory, opener=opener, clock=lambda: now)
            for _ in range(2):
                api.fetch('flightaware', 'positions', bounds='-30,-35,130,140', ident='',
                          credentials={'api_key': 'test-key'})
            api = ApiDataProviders(directory, opener=opener, clock=lambda: now)
            with self.assertRaisesRegex(ProviderError, 'waiting for recent usage') as caught:
                api.fetch('flightaware', 'positions', bounds='-30,-35,130,140', ident='',
                          credentials={'api_key': 'test-key'})
            self.assertEqual(caught.exception.status, 429)
            self.assertGreater(caught.exception.retry_after, 0)
            ledger = Path(directory) / 'api-data-flightaware-reservations.json'
            self.assertTrue(ledger.exists())
            self.assertNotIn('test-key', ledger.read_text(encoding='utf-8'))
        self.assertEqual(len(opener.requests), 5)
        self.assertTrue(all('account/usage' in opener.requests[index][0].full_url
                            for index in (0, 2, 4)))

    def test_flightaware_named_lookup_uses_lower_cost_reservation(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc).timestamp()
        opener = Opener([
            self.usage('4.995'), Response({'flights': [{'ident': 'QFA123'}]}),
            self.usage('4.995'),
        ])
        with tempfile.TemporaryDirectory() as directory:
            api = ApiDataProviders(directory, opener=opener, clock=lambda: now)
            rows, _ = api.fetch('flightaware', 'flights', bounds='', ident='QFA123',
                                credentials={'api_key': 'test-key'})
            self.assertEqual(rows[0]['callsign'], 'QFA123')
            with self.assertRaisesRegex(ProviderError, 'allowance is exhausted'):
                api.fetch('flightaware', 'positions', bounds='-30,-35,130,140', ident='',
                          credentials={'api_key': 'test-key'})
        self.assertEqual(len(opener.requests), 3)

    def test_flightaware_over_limit_waits_for_monthly_reset(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc).timestamp()
        api = ApiDataProviders(opener=Opener([self.usage('5.00')]), clock=lambda: now)
        with self.assertRaisesRegex(ProviderError, 'allowance is exhausted') as caught:
            api.fetch('flightaware', 'positions', bounds='-30,-35,130,140', ident='',
                      credentials={'api_key': 'test-key'})
        self.assertEqual(caught.exception.status, 402)
        self.assertGreater(caught.exception.retry_after, 0)
        self.assertLessEqual(caught.exception.retry_after, 86400)

    def test_flightaware_usage_check_failure_stops_before_data_request(self):
        failure = HTTPError('https://private.invalid/account/usage', 401,
                            'private body', {}, None)
        opener = Opener([failure])
        api = ApiDataProviders(opener=opener)
        with self.assertRaisesRegex(ProviderError, 'allowance could not be verified') as caught:
            api.fetch('flightaware', 'positions', bounds='-30,-35,130,140', ident='',
                      credentials={'api_key': 'test-key'})
        self.assertEqual(caught.exception.status, 401)
        self.assertEqual(len(opener.requests), 1)

    def test_flightaware_usage_rate_limit_keeps_retry_after(self):
        failure = HTTPError('https://private.invalid/account/usage', 429,
                            'private body', {'Retry-After': '90'}, None)
        api = ApiDataProviders(opener=Opener([failure]))
        with self.assertRaises(ProviderError) as caught:
            api.fetch('flightaware', 'positions', bounds='-30,-35,130,140', ident='',
                      credentials={'api_key': 'test-key'})
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(caught.exception.retry_after, 90)

    def test_invalid_reservation_values_stop_before_usage_request(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc).timestamp()
        for created_at, cost in ((now, True), (10 ** 380, 50), (10 ** 21, 50), (now, 1)):
            with self.subTest(created_at=created_at, cost=cost), tempfile.TemporaryDirectory() as directory:
                ledger = Path(directory) / 'api-data-flightaware-reservations.json'
                entry = {'created_at': created_at, 'month': '2026-12-01', 'cost_mills': cost}
                content = json.dumps({'reservations': [entry]})
                ledger.write_text(content, encoding='utf-8')
                opener = Opener([self.usage(), Response({'flights': []})])
                api = ApiDataProviders(directory, opener=opener, clock=lambda: now)
                with self.assertRaisesRegex(ProviderError, 'allowance state is invalid'):
                    api.fetch('flightaware', 'positions', bounds='-30,-35,130,140', ident='',
                              credentials={'api_key': 'test-key'})
                self.assertFalse(opener.requests)
                self.assertEqual(ledger.read_text(encoding='utf-8'), content)

    def test_flightaware_usage_rejects_excessive_exponent(self):
        opener = Opener([self.usage('1e999999')])
        with self.assertRaisesRegex(ProviderError, 'invalid usage'):
            ApiDataProviders(opener=opener).fetch('flightaware', 'positions', bounds='-30,-35,130,140',
                                                 ident='', credentials={'api_key': 'test-key'})
        self.assertEqual(len(opener.requests), 1)

    def test_incomplete_response_is_a_sanitised_provider_failure(self):
        opener = Opener([IncompleteRead(b'partial-test-body', 100)])
        with self.assertRaisesRegex(ProviderError, 'could not be reached') as caught:
            ApiDataProviders(opener=opener).fetch('opensky', 'positions', bounds='-30,-35,130,140',
                                                 ident='', credentials={})
        self.assertNotIn('partial', str(caught.exception))

    def test_oversized_measurement_does_not_lose_other_positions(self):
        opener = Opener([Response({'states': [
            ['abc123', 'FLT123', '', 98, 99, 138.6, -34.9, 10 ** 380, False, 100, 270],
            ['def123', 'FLT456', '', 88, 89, 138.5, -34.8, 1000, False, 120, 215],
        ]})])
        rows, _ = ApiDataProviders(opener=opener).fetch('opensky', 'positions', bounds='-30,-35,130,140',
                                                      ident='', credentials={})
        self.assertEqual([row['icao'] for row in rows], ['abc123', 'def123'])
        self.assertNotIn('altitude', rows[0])
        self.assertEqual(rows[1]['altitude'], 3281)

    def test_flightaware_corrupt_reservation_ledger_fails_closed(self):
        now = datetime(2026, 12, 7, tzinfo=timezone.utc).timestamp()
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'api-data-flightaware-reservations.json').write_text('{broken', encoding='utf-8')
            opener = Opener([])
            api = ApiDataProviders(directory, opener=opener, clock=lambda: now)
            with self.assertRaisesRegex(ProviderError, 'allowance state is invalid'):
                api.fetch('flightaware', 'positions', bounds='-30,-35,130,140', ident='',
                          credentials={'api_key': 'test-key'})
            self.assertEqual(opener.requests, [])

    def test_flightaware_ident_lookup_filters_exact_alias(self):
        opener = Opener([self.usage(), Response({'flights': [
            {'ident': 'QFA123', 'last_position': {'latitude': -30, 'longitude': 130}},
            {'ident': 'QFA1234', 'last_position': {'latitude': -31, 'longitude': 131}},
        ]})])
        api = ApiDataProviders(opener=opener)
        rows, remaining = api.fetch('flightaware', 'flights', bounds='', ident='QFA123',
                            credentials={'api_key': 'test-key'})
        request, _ = opener.requests[1]
        self.assertEqual(urlsplit(request.full_url).path, '/aeroapi/flights/QFA123')
        self.assertEqual(parse_qs(urlsplit(request.full_url).query),
                         {'max_pages': ['1'], 'ident_type': ['designator']})
        self.assertEqual([row['callsign'] for row in rows], ['QFA123'])
        self.assertIsNone(remaining)

    def test_flightaware_flight_lookup_requires_identifier_without_network(self):
        opener = Opener([])
        api = ApiDataProviders(opener=opener)
        with self.assertRaisesRegex(ProviderError, 'Enter a callsign'):
            api.fetch('flightaware', 'flights', bounds='-30,-35,130,140', ident='',
                      credentials={'api_key': 'test-key'})
        self.assertEqual(opener.requests, [])

    def test_malformed_provider_arrays_fail_cleanly(self):
        api = ApiDataProviders(opener=Opener([ProviderTests.usage(), Response({'flights': {}})]))
        with self.assertRaisesRegex(ProviderError, 'unexpected positions response'):
            api.fetch('flightaware', 'positions', bounds='-30,-35,130,140', ident='',
                      credentials={'api_key': 'test-key'})

    def test_errors_are_sanitised_and_keep_retry_metadata(self):
        failure = HTTPError('https://private.invalid/path?key=secret', 429,
                            'private body', {'Retry-After': '120'}, None)
        api = ApiDataProviders(opener=Opener([ProviderTests.usage(), failure]))
        with self.assertRaises(ProviderError) as caught:
            api.fetch('flightaware', 'positions', bounds='-30,-35,130,140', ident='',
                      credentials={'api_key': 'secret'})
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(caught.exception.retry_after, 120)
        self.assertNotIn('private.invalid', str(caught.exception))
        self.assertNotIn('secret', str(caught.exception))

    def test_unsupported_opensky_flight_query_fails_locally(self):
        api = ApiDataProviders(opener=Opener([]))
        with self.assertRaises(ProviderError):
            api.fetch('opensky', 'flights', bounds='', ident='QFA123', credentials={})


if __name__ == '__main__':
    unittest.main()
