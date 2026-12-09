"""Radarcape manufacturer-documented, read-only aircraft-list adapter tests."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.radarcape import (
    AIRCRAFT_LIST_PATH,
    MAX_RESPONSE_BYTES,
    RadarcapeError,
    fetch_aircraft,
    parse_aircraftlist,
)


def _record(**values):
    return {
        "uti": 1_800_000_000,
        "ns": 250_000_000,
        "hex": "ABCDEF",
        "fli": "TEST123 ",
        "src": "A",
        "ava": "A",
        "lat": -33.86,
        "lon": 151.21,
        "alt": 12_000,
        "spd": 210,
        "trk": 270,
        "vrt": -640,
        "gda": "A",
        "lla": 2.5,
        "reg": "VH-ABC",
        "typ": "B738",
        **values,
    }


class _Response:
    def __init__(self, body, status=200, headers=None):
        self.body = body
        self.status = status
        self.headers = headers or {}

    def getheader(self, name):
        return self.headers.get(name)

    def read(self, size):
        return self.body[:size]


class _Connection:
    def __init__(self, host, port, timeout, *, response):
        self.host, self.port, self.timeout = host, port, timeout
        self.response = response
        self.requested = None
        self.closed = False

    def request(self, method, path, headers):
        self.requested = (method, path, headers)

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class RadarcapeTests(unittest.TestCase):
    def test_parses_documented_fields_and_preserves_units(self):
        report, = parse_aircraftlist([_record()], now=1_800_000_003)
        self.assertEqual(report["icao"], "ABCDEF")
        self.assertEqual(report["callsign"], "TEST123")
        self.assertEqual((report["latitude"], report["longitude"]), (-33.86, 151.21))
        self.assertEqual(report["altitude_ft"], 12_000)
        self.assertEqual(report["speed_knots"], 210)
        self.assertEqual(report["track_degrees"], 270)
        self.assertEqual(report["vertical_rate_fpm"], -640)
        self.assertEqual(report["position_age_seconds"], 2.5)
        self.assertEqual(report["age_seconds"], 2.75)
        self.assertEqual(report["observed_at_epoch"], 1_800_000_000.25)
        self.assertEqual(report["ground"], False)

    def test_keeps_adsb_and_mlat_but_omits_stale_and_invalid_rows(self):
        reports = parse_aircraftlist([
            _record(),
            _record(hex="123456", src="M", ava="AM"),
            _record(hex="123457", src="F", ava="AF"),
            _record(hex="123458", lla=31),
            _record(hex="123459", lat=None),
            _record(hex="123460", src="L", ava="L"),
            _record(hex="123461", src="A", ava="L"),
            _record(hex="not-icao"),
            None,
        ], now=1_800_000_003)
        self.assertEqual([row["icao"] for row in reports], [
            "ABCDEF", "123456", "123457", "123458", "123459"])
        self.assertEqual([row["source"] for row in reports], [
            "Radarcape ADS-B", "Radarcape MLAT", "FlightAware MLAT",
            "Radarcape ADS-B", "Radarcape ADS-B"])
        self.assertNotIn("latitude", reports[3])
        self.assertNotIn("latitude", reports[4])

    def test_accepts_single_documented_row_and_absent_optional_data(self):
        report, = parse_aircraftlist({
            "uti": 1_800_000_001,
            "hex": "ABCDEF",
            "src": "A",
            "ava": "A",
            "lat": 1.25,
            "lon": -2.5,
            "lla": 0,
            "alt": None,
        }, now=1_800_000_002)
        self.assertEqual(report["icao"], "ABCDEF")
        self.assertNotIn("altitude_ft", report)
        self.assertNotIn("callsign", report)

    def test_rejects_unsupported_object_envelopes_and_flarm_only_ids(self):
        with self.assertRaisesRegex(RadarcapeError, "unsupported.*schema"):
            parse_aircraftlist({"aircraft": [_record()]}, now=1_800_000_003)
        with self.assertRaisesRegex(RadarcapeError, "unsupported.*schema"):
            parse_aircraftlist({}, now=1_800_000_003)
        self.assertEqual(parse_aircraftlist([_record(ava="L", src="L")],
                                            now=1_800_000_003), [])

    def test_keeps_fresh_identity_without_position_and_missing_timestamp_for_runtime_aging(self):
        report, = parse_aircraftlist([_record(lat=None, lon=None, lla=None, uti=None,
                                              ns=250_000_000, src="A")], now=1_800_000_003)
        self.assertEqual(report["icao"], "ABCDEF")
        self.assertIsNone(report["position_age_seconds"])
        self.assertIsNone(report["age_seconds"])
        self.assertNotIn("latitude", report)
        self.assertNotIn("longitude", report)
        self.assertEqual(parse_aircraftlist([], now=1_800_000_003), [])

    def test_invalid_value_ranges_and_nan_are_not_exposed(self):
        report, = parse_aircraftlist([_record(spd=-1, trk=361, vrt=float("nan"))],
                                     now=1_800_000_003)
        self.assertNotIn("speed_knots", report)
        self.assertNotIn("track_degrees", report)
        self.assertNotIn("vertical_rate_fpm", report)

    def test_http_request_uses_one_read_only_documented_endpoint(self):
        body = json.dumps([_record()]).encode()
        connection = _Connection(
            "radarcape.local", 80, 2.0,
            response=_Response(body, headers={"Content-Length": str(len(body))}))
        report, = fetch_aircraft("radarcape.local", connection_factory=lambda *a, **k: connection,
                                 now=1_800_000_003)
        self.assertEqual(report["icao"], "ABCDEF")
        self.assertEqual(connection.requested, (
            "GET", AIRCRAFT_LIST_PATH, {"Accept": "application/json"}))
        self.assertTrue(connection.closed)

    def test_http_request_rejects_redirects_and_oversized_response(self):
        redirect = _Connection(
            "radarcape.local", 80, 2.0,
            response=_Response(b'{}', status=302, headers={"Location": "/login"}))
        with self.assertRaisesRegex(RadarcapeError, "HTTP 302"):
            fetch_aircraft("radarcape.local", connection_factory=lambda *a, **k: redirect)
        self.assertTrue(redirect.closed)

        oversized = _Connection(
            "radarcape.local", 80, 2.0,
            response=_Response(b" " * (MAX_RESPONSE_BYTES + 1)))
        with self.assertRaisesRegex(RadarcapeError, "2 MB"):
            fetch_aircraft("radarcape.local", connection_factory=lambda *a, **k: oversized)
        self.assertTrue(oversized.closed)
        declared = _Connection("radarcape.local", 80, 2.0, response=_Response(
            b"", headers={"Content-Length": str(MAX_RESPONSE_BYTES + 1)}))
        with self.assertRaisesRegex(RadarcapeError, "2 MB"):
            fetch_aircraft("radarcape.local", connection_factory=lambda *a, **k: declared)

    def test_rejects_bad_hosts_ports_timeouts_and_json(self):
        for host in ("", "http://radarcape", "radarcape/path", "user@radarcape"):
            with self.subTest(host=host), self.assertRaises(RadarcapeError):
                fetch_aircraft(host)
        for port in (0, 65536, True, "80"):
            with self.subTest(port=port), self.assertRaises(RadarcapeError):
                fetch_aircraft("radarcape.local", port)
        bad = _Connection("radarcape.local", 80, 2.0,
                          response=_Response(b"<html>login</html>"))
        with self.assertRaisesRegex(RadarcapeError, "invalid.*JSON"):
            fetch_aircraft("radarcape.local", connection_factory=lambda *a, **k: bad)


if __name__ == "__main__":
    unittest.main()
