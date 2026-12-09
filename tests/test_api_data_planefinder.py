import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from frw.api_data_planefinder import fetch_planefinder
from frw.api_data_providers import ProviderError


class PlaneFinderApiTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def request(self, payload, headers=None):
        def send(url, params, request_headers):
            self.calls.append((url, params, request_headers))
            return payload, headers or {}
        return send

    def test_position_query_uses_fixed_endpoint_bounding_box_and_provider_units(self):
        payload = {"data": [{
            "adshex": "4005c1", "reg": "G-RAES", "callsign": "BAW183", "type": "B772",
            "lat": 51.5, "lon": -0.1, "altitude": 37975, "heading": 291,
            "speed": 457, "vertRate": 256, "departureAirport": "LHR",
            "arrivalAirport": "JFK", "flightNumber": "BA183", "dataSource": "ADSB",
            "squawk": "1417", "category": "A5", "class": "COMMERCIAL",
            "operatorICAO": "BAW", "blocked": False,
            "lastMovement": 1773088473, "lastSeen": 1773088479,
        }]}
        rows, remaining = fetch_planefinder(
            kind="positions", bounds="51.7,51.2,-0.5,0.3", ident="",
            credentials={"api_key": "test-key"}, request=self.request(payload, {"Pf-Credits-Remaining": "240"}))

        self.assertEqual(self.calls[0][0], "https://api.planefinder.net/api/v1/live/aircraft")
        self.assertEqual(self.calls[0][1], {
            "min_lat": 51.2, "max_lat": 51.7, "min_lon": -0.5, "max_lon": 0.3, "per_page": 100,
        })
        self.assertEqual(self.calls[0][2]["Authorization"], "Bearer test-key")
        self.assertEqual(remaining, 240)
        self.assertEqual(rows, [{
            "icao": "4005C1", "callsign": "BAW183", "latitude": 51.5, "longitude": -0.1,
            "altitude": 37975, "track": 291, "groundspeed": 457, "vertical_rate": 256,
            "timestamp": 1773088473, "last_movement": 1773088473, "last_seen": 1773088479,
            "registration": "G-RAES", "origin": "LHR", "destination": "JFK",
            "flight_number": "BA183", "data_source": "ADSB", "aircraft_type": "B772",
            "squawk": "1417", "aircraft_category": "A5", "aircraft_class": "COMMERCIAL",
            "operator_icao": "BAW", "blocked": False,
        }])

    def test_last_seen_is_preserved_and_supplies_legacy_timestamp_when_movement_is_absent(self):
        rows, _ = fetch_planefinder(
            kind="positions", bounds="51.7,51.2,-0.5,0.3", ident="",
            credentials={"api_key": "test-key"}, request=self.request({"data": [{
                "adshex": "4005C1", "lastMovement": "invalid", "lastSeen": 1773088479,
            }]}))

        self.assertEqual(rows, [{"icao": "4005C1", "last_seen": 1773088479,
                                 "timestamp": 1773088479}])

    def test_live_callsign_lookup_is_exact_case_insensitive_and_keeps_route(self):
        payload = {"data": [
            {"adshex": "4005C1", "callsign": "baw183", "lat": 51.5, "lon": -0.1,
             "departureAirport": "LHR", "arrivalAirport": "JFK", "flightNumber": "BA183"},
            {"adshex": "4005C2", "callsign": "BAW183A", "lat": 52.0, "lon": -0.2},
        ]}
        rows, _ = fetch_planefinder(
            kind="flights", bounds="", ident="BAW183", credentials={"api_key": "test-key"},
            request=self.request(payload))

        self.assertEqual(self.calls[0][0], "https://api.planefinder.net/api/v1/live/aircraft")
        self.assertEqual(self.calls[0][1], {"callsign": "BAW183", "per_page": 100})
        self.assertEqual([row["callsign"] for row in rows], ["baw183"])
        self.assertEqual((rows[0]["origin"], rows[0]["destination"]), ("LHR", "JFK"))
        self.assertNotIn("timestamp", rows[0])

    def test_flight_number_and_registration_use_their_own_exact_search_fields(self):
        cases = (("QF12", "flight_number", "flightNumber", "QF12"),
                 ("3K123", "flight_number", "flightNumber", "3K123"),
                 ("VH-OQA", "reg", "reg", "VH-OQA"),
                 ("N123AB", "reg", "reg", "N123AB"),
                 ("QFA12", "callsign", "callsign", "QFA12"))
        for ident, query_field, source_field, returned_value in cases:
            with self.subTest(ident=ident):
                self.calls.clear()
                rows, _ = fetch_planefinder(
                    kind="flights", bounds="", ident=ident, credentials={"api_key": "test-key"},
                    request=self.request({"data": [
                        {"adshex": "4005C1", source_field: returned_value},
                        {"adshex": "4005C2", source_field: returned_value + "X"},
                    ]}))
                self.assertEqual(self.calls[0][1], {query_field: ident, "per_page": 100})
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["registration" if query_field == "reg"
                                          else "flight_number" if query_field == "flight_number"
                                          else "callsign"].casefold(), ident.casefold())

    def test_invalid_coordinates_and_non_finite_values_are_omitted(self):
        rows, _ = fetch_planefinder(
            kind="positions", bounds="90,80,-10,10", ident="", credentials={"api_key": "key"},
            request=self.request({"data": [
                {"adshex": "ABC123", "lat": float("nan"), "lon": 20, "altitude": 1e99,
                 "speed": -1, "heading": 361, "lastMovement": -1},
                {"adshex": "ABCDEF123", "callsign": "", "lat": 0, "lon": 181},
                None,
            ]}))

        self.assertEqual(rows, [{"icao": "ABC123"}])

    def test_invalid_bounds_missing_key_and_callsign_fail_without_request(self):
        fake = self.request({"data": []})
        for bounds in ("90,90,-10,10", "nan,0,-10,10", "1,2,3"):
            with self.subTest(bounds=bounds), self.assertRaises(ProviderError):
                fetch_planefinder(kind="positions", bounds=bounds, ident="",
                                  credentials={"api_key": "key"}, request=fake)
        for ident in ("", " " * 3, "X" * 65):
            with self.subTest(ident=ident), self.assertRaises(ProviderError):
                fetch_planefinder(kind="flights", bounds="", ident=ident,
                                  credentials={"api_key": "key"}, request=fake)
        with self.assertRaises(ProviderError):
            fetch_planefinder(kind="positions", bounds="1,0,0,1", ident="",
                              credentials={"api_key": ""}, request=fake)
        self.assertEqual(self.calls, [])

    def test_credit_header_is_case_insensitive_and_malformed_header_is_ignored(self):
        for header_value, expected in (("10", 10), ("0", 0), ("missing", None), ("-1", None)):
            with self.subTest(header_value=header_value):
                self.calls.clear()
                rows, remaining = fetch_planefinder(
                    kind="positions", bounds="1,0,0,1", ident="", credentials={"api_key": "key"},
                    request=self.request({"data": []}, {"pf-credits-remaining": header_value}))
                self.assertEqual(rows, [])
                self.assertEqual(remaining, expected)

    def test_provider_status_error_is_preserved(self):
        for status in (401, 402, 429):
            def request(url, params, headers, status=status):
                raise ProviderError("The provider request failed.", status=status,
                                    retry_after=30 if status == 429 else None)
            with self.subTest(status=status), self.assertRaises(ProviderError) as caught:
                fetch_planefinder(kind="positions", bounds="1,0,0,1", ident="",
                                  credentials={"api_key": "key"}, request=request)
            self.assertEqual(caught.exception.status, status)
            self.assertEqual(caught.exception.retry_after, 30 if status == 429 else None)


if __name__ == "__main__":
    unittest.main()
