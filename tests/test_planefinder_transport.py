"""Offline transport tests; every response is supplied by an in-memory opener."""
from email.message import Message
import json
import gzip
from pathlib import Path
import sys
import unittest
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from frw.planefinder_transport import (
    ENDPOINT,
    MAX_RETRY_AFTER_SECONDS,
    PlaneFinderTransport,
    PlaneFinderTransportError,
)


class FakeResponse:
    def __init__(self, status=200, body=b'{"success":true,"payload":{}}', headers=None):
        self.status = status
        self.body = body
        self.headers = headers or Message()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def getcode(self):
        return self.status

    def read(self, size=-1):
        return self.body[:size]


class FakeOpener:
    def __init__(self, response):
        self.response = response
        self.request = None
        self.timeout = None

    def open(self, request, timeout):
        self.request = request
        self.timeout = timeout
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class PlaneFinderTransportTests(unittest.TestCase):
    NOW = 1_700_000_000

    def test_posts_only_current_local_observations_with_honest_identity(self):
        reply = {
            'success': True,
            'payload': {
                'aircraft_metadata': {
                    '40621D': ['VH-OQA', 'QF1', 'SYD-MEL', 'A388'],
                    'not-an-icao': ['bad', '', '', ''],
                },
            },
        }
        opener = FakeOpener(FakeResponse(body=json.dumps(reply).encode()))
        transport = PlaneFinderTransport('LOCAL-CODE', opener=opener, clock=lambda: self.NOW)
        result = transport.submit_observations([
            {
                'icao': '40621d', 'timestamp': self.NOW - 2, 'callsign': 'QFA1',
                'latitude': -34.9, 'longitude': 138.6, 'altitude': 12000,
                'groundspeed': 420, 'heading': 91, 'track': 92,
                'vertical_rate': 640, 'squawk': '1200', 'category': 'A3',
                'on_ground': False, 'altitude_baro': 12000, 'altitude_gnss': 12200,
                'baro_vertical_rate': 620, 'nac_p': 8,
                'field_ages': {key: 2 for key in (
                    'callsign', 'latitude', 'longitude', 'heading', 'squawk',
                    'category', 'on_ground', 'altitude_baro', 'groundspeed',
                    'altitude_gnss', 'baro_vertical_rate', 'nac_p',
                )},
                'private_extra': 'must not be sent',
            },
            {'icao': '40621E', 'timestamp': self.NOW - 60, 'latitude': -34.8},
            {'icao': 'not-an-icao', 'timestamp': self.NOW, 'latitude': -34.8},
        ], receiver_location=(-34.9, 138.6), receiver_format='beast-tcp')

        request = opener.request
        self.assertEqual(request.full_url, ENDPOINT)
        self.assertEqual(request.get_method(), 'POST')
        self.assertEqual(request.get_header('Content-type'), 'text/json')
        self.assertEqual(request.get_header('Content-encoding'), 'gzip')
        user_agent = request.get_header('User-agent')
        self.assertIn('FlightRadar24-Windows/', user_agent)
        self.assertIn('independent ADS-B data sharer', user_agent)
        self.assertNotIn('pfclient', user_agent.lower())
        self.assertEqual(int.from_bytes(request.data[4:8], 'little'), 0)
        payload = json.loads(gzip.decompress(request.data).decode('utf-8'))
        self.assertEqual(set(payload), {'aircraft_list', 'metadata'})
        self.assertEqual(set(payload['aircraft_list']), {'40621D'})
        row = payload['aircraft_list']['40621D']
        self.assertEqual(row, {
            'callsign': 'QFA1', 'lat': -34.9, 'lon': 138.6,
            'altitude': 12000, 'speed': 420, 'speed_type': 1, 'heading': 91,
            'squawk': '1200', 'category': 'A3', 'is_on_ground': False,
            'geometric_altitude': 12200, 'vert_rate': 620,
            'vert_rate_geometric': False, 'nac_p': 8,
            'last_seen_time': self.NOW - 2,
            'pos_update_time': self.NOW - 4,
        })
        self.assertEqual(payload['metadata']['sharecode'], 'LOCAL-CODE')
        self.assertEqual(payload['metadata']['lat'], -34.9)
        self.assertEqual(payload['metadata']['lon'], 138.6)
        self.assertEqual(payload['metadata']['data_format'], 1)
        self.assertIn('FlightRadar24 Windows', payload['metadata']['client_version'])
        self.assertNotIn('pfclient', payload['metadata']['client_version'].lower())
        self.assertNotIn('local_ip', payload['metadata'])
        self.assertNotIn('is_pf_radar', payload['metadata'])
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.accepted)
        self.assertEqual(result.sent_count, 1)
        self.assertEqual(result.metadata, [{
            'icao': '40621D', 'reg': 'VH-OQA', 'flight_number': 'QF1',
            'route': 'SYD-MEL', 'type': 'A388',
        }])

    def test_empty_or_stale_batch_makes_no_request_and_is_not_counted(self):
        opener = FakeOpener(FakeResponse())
        transport = PlaneFinderTransport('CODE', opener=opener, clock=lambda: self.NOW)
        result = transport.submit_observations([
            {'icao': '40621D', 'timestamp': self.NOW - 31, 'latitude': -34.9},
            {'icao': '40621E', 'timestamp': self.NOW},
        ], receiver_location=(0, 0), receiver_format='avr-tcp')
        self.assertEqual((result.status_code, result.sent_count), (0, 0))
        self.assertIsNone(opener.request)

    def test_success_metadata_is_bound_to_icao_key_and_exact_value_shape(self):
        response = {
            'success': True,
            'payload': {
                'aircraft_metadata': {
                    '40621D': ['VH-OQA', 'QF1', 'SYD-MEL', 'A388'],
                    '40621E': ['VH-OQB'],
                    'FFFFFFF': ['not-six-hex', '', '', ''],
                    '40621F': ['bad', 7, 'route', 'type'],
                    '40621A': [None, None, 'MEL-ADL', 'B738'],
                    '40621B': ['unrelated', '', '', ''],
                },
            },
        }
        opener = FakeOpener(FakeResponse(body=json.dumps(response).encode()))
        transport = PlaneFinderTransport('CODE', opener=opener, clock=lambda: self.NOW)
        result = transport.submit_observations([
            {'icao': '40621D', 'timestamp': self.NOW, 'latitude': -34.9,
             'longitude': 138.6, 'field_ages': {'latitude': 0, 'longitude': 0}},
            {'icao': '40621E', 'timestamp': self.NOW, 'latitude': -34.9,
             'longitude': 138.6, 'field_ages': {'latitude': 0, 'longitude': 0}},
            {'icao': '40621A', 'timestamp': self.NOW, 'latitude': -34.9,
             'longitude': 138.6, 'field_ages': {'latitude': 0, 'longitude': 0}},
        ], receiver_location=(0, 0), receiver_format='avr-tcp')
        self.assertEqual([item['icao'] for item in result.metadata], ['40621D', '40621E', '40621A'])
        self.assertEqual(result.metadata[1]['reg'], 'VH-OQB')
        self.assertEqual(result.metadata[1]['flight_number'], '')
        self.assertEqual(result.metadata[2]['reg'], '')
        self.assertEqual(result.metadata[2]['route'], 'MEL-ADL')

    def test_http_credential_rejection_is_returned_without_redirect_or_retry(self):
        for status in (401, 403):
            error = HTTPError(ENDPOINT, status, 'rejected', Message(), None)
            opener = FakeOpener(error)
            transport = PlaneFinderTransport('CODE', opener=opener, clock=lambda: self.NOW)
            result = transport.submit_observations([
                {'icao': '40621D', 'timestamp': self.NOW, 'latitude': -34.9,
                 'longitude': 138.6, 'field_ages': {'latitude': 0, 'longitude': 0}},
            ], receiver_location=(0, 0), receiver_format='avr-tcp')
            self.assertFalse(result.accepted)
            self.assertEqual(result.status_code, status)
            self.assertEqual(result.sent_count, 0)

    def test_unaccepted_upload_preserves_provider_retry_after(self):
        headers = Message()
        headers['Retry-After'] = '7200'
        for status in (408, 429):
            with self.subTest(status=status):
                opener = FakeOpener(HTTPError(ENDPOINT, status, 'not accepted', headers, None))
                transport = PlaneFinderTransport('CODE', opener=opener, clock=lambda: self.NOW)
                result = transport.submit_observations([
                    {'icao': '40621D', 'timestamp': self.NOW, 'latitude': -34.9,
                     'longitude': 138.6, 'field_ages': {'latitude': 0, 'longitude': 0}},
                ], receiver_location=(0, 0), receiver_format='avr-tcp')
                self.assertFalse(result.accepted)
                self.assertEqual(result.status_code, status)
                self.assertEqual(result.retry_after, 7200)

    def test_extreme_retry_after_stays_finite_and_malformed_value_is_ignored(self):
        headers = Message()
        headers['Retry-After'] = '999999999999999999999999999999999999999999'
        opener = FakeOpener(HTTPError(ENDPOINT, 429, 'limited', headers, None))
        transport = PlaneFinderTransport('CODE', opener=opener, clock=lambda: self.NOW)
        result = transport.submit_observations([
            {'icao': '40621D', 'timestamp': self.NOW, 'latitude': -34.9,
             'longitude': 138.6, 'field_ages': {'latitude': 0, 'longitude': 0}},
        ], receiver_location=(0, 0), receiver_format='avr-tcp')
        self.assertEqual(result.retry_after, MAX_RETRY_AFTER_SECONDS)

        headers = Message()
        headers['Retry-After'] = '1e99'
        opener = FakeOpener(HTTPError(ENDPOINT, 429, 'limited', headers, None))
        transport = PlaneFinderTransport('CODE', opener=opener, clock=lambda: self.NOW)
        result = transport.submit_observations([
            {'icao': '40621D', 'timestamp': self.NOW, 'latitude': -34.9,
             'longitude': 138.6, 'field_ages': {'latitude': 0, 'longitude': 0}},
        ], receiver_location=(0, 0), receiver_format='avr-tcp')
        self.assertIsNone(result.retry_after)

    def test_other_http_errors_are_typed_and_do_not_expose_response_body(self):
        opener = FakeOpener(HTTPError(ENDPOINT, 503, 'unavailable', Message(), None))
        transport = PlaneFinderTransport('CODE', opener=opener, clock=lambda: self.NOW)
        with self.assertRaises(PlaneFinderTransportError) as caught:
            transport.submit_observations([
                {'icao': '40621D', 'timestamp': self.NOW, 'latitude': -34.9,
                 'longitude': 138.6, 'field_ages': {'latitude': 0, 'longitude': 0}},
            ], receiver_location=(0, 0), receiver_format='avr-tcp')
        self.assertEqual(caught.exception.status_code, 503)
        self.assertNotIn('unavailable', str(caught.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
