"""Airframes catalogue exposes only bounded documented read operations."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.airframes_catalog import (API_ROOT, MAX_RESPONSE_BYTES, BY_KEY, AirframesCatalogClient,
    AirframesCatalogError, catalog, make_request)


class AirframesCatalogTests(unittest.TestCase):
    def test_catalog_is_allowlisted_read_only_and_covers_airframes_products(self):
        result = catalog()
        self.assertTrue(result["read_only"])
        self.assertIn("airframesio/docs", result["source"])
        categories = {operation["category"] for operation in result["operations"]}
        self.assertTrue({"Aircraft", "Flights", "Messages", "Airports", "Stations",
                         "Marine", "Navigation", "HFDL", "ACARS", "ATC", "D-ATIS",
                         "Weather Observations", "Sonde", "Space", "Stats", "VDL"} <= categories)
        self.assertTrue(all(operation["method"] in ("GET", "POST") for operation in result["operations"]))
        self.assertEqual([(item["method"], item["path"]) for item in result["operations"]
                          if item["method"] == "POST"], [("POST", "/v1/acars/decode")])
        paths = {item["path"] for item in result["operations"]}
        self.assertFalse(any(path.startswith(("/v1/atc/transcripts", "/v1/atc/clearances",
                                              "/v1/space/objects", "/v1/space/positions",
                                              "/v1/military", "/v1/device-backups")) for path in paths))
        self.assertNotIn("/v1/messages/search", paths)
        self.assertEqual(set(operation["key"] for operation in result["operations"]), set(BY_KEY))

    def test_stateless_acars_decode_is_a_bounded_json_post(self):
        operation = "api.post.v1.acars.decode"
        request = make_request(operation, {"label": "H1", "text": "#DFB/sample"})
        self.assertEqual(request["method"], "POST")
        self.assertEqual(request["url"], API_ROOT + "/v1/acars/decode")
        self.assertEqual(request["body"], {"label": "H1", "text": "#DFB/sample"})
        with self.assertRaises(AirframesCatalogError):
            make_request(operation, {"label": "H1", "text": "x" * 8193})
        with self.assertRaises(AirframesCatalogError):
            make_request(operation, {"label": "H1", "text": "x", "admin": True})

    def test_exact_aircraft_and_flight_paths_and_params(self):
        airframe = make_request("airframe.icao", {"icao": "a12b34"})
        self.assertEqual(airframe["url"], API_ROOT + "/v1/airframes/icao/A12B34")
        flight = make_request("flight.live", {"lat": "-34.9", "lon": "138.6",
                                               "radiusNm": "80", "limit": "100"})
        self.assertEqual(flight["url"], API_ROOT + "/v1/flights/live?withPosition=true&limit=100&lat=-34.9&lon=138.6&radiusNm=80.0")

    def test_path_values_are_escaped_and_read_only_message_queries_are_encoded(self):
        result = make_request("airframe.tail", {"tail": "VH-ABC"})
        self.assertEqual(result["url"], API_ROOT + "/v1/airframes/tail/VH-ABC")
        result = make_request("message.list", {"icao": "A12B34", "timeframe": "last-day",
                                               "limit": "50", "loadsheets": "false"})
        self.assertIn("icao=A12B34", result["url"])
        self.assertIn("timeframe=last-day", result["url"])
        self.assertIn("loadsheets=false", result["url"])

    def test_coordinates_and_joint_live_area_parameters_are_validated(self):
        with self.assertRaises(AirframesCatalogError):
            make_request("airport.box", {"xmin": 10, "ymin": -10, "xmax": -10, "ymax": 10})
        with self.assertRaises(AirframesCatalogError):
            make_request("flight.live", {"lat": "-34.9", "lon": "138.6"})
        with self.assertRaises(AirframesCatalogError):
            make_request("flight.live", {"lat": "99", "lon": "138.6", "radiusNm": "20"})
        result = make_request("marine.voyage-box", {"xmin": "-10", "ymin": "40",
                                                     "xmax": "10", "ymax": "55"})
        self.assertEqual(result["url"], API_ROOT + "/v1/marine/voyages/bbox/-10.0,40.0,10.0,55.0")

    def test_unknown_operations_parameters_and_mutations_are_rejected(self):
        for operation, params in (
            ("airframes.delete", {}),
            ("flight.id", {"id": "1", "admin": "true"}),
            ("airframes.upload", {"messages": []}),
            ("station.id", {"id": "-1"}),
            ("message.list", {"missions": True}),
            ("message.list", {"loadsheets": "true"}),
            ("message.list", {"aircraft": "military"}),
        ):
            with self.subTest(operation=operation), self.assertRaises(AirframesCatalogError):
                make_request(operation, params)

    def test_anonymous_public_query_omits_authorization(self):
        response = Mock()
        response.headers.get.return_value = None
        response.headers.get_content_type.return_value = "application/json"
        response.geturl.return_value = API_ROOT + "/v1/airframes/icao/A12B34"
        response.read.return_value = b'{"id":123}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        result = AirframesCatalogClient(opener=opener).query("airframe.icao", {"icao": "A12B34"})
        self.assertEqual(result["state"], "ready")
        self.assertIsNone(opener.open.call_args.args[0].get_header("Authorization"))

    def test_documented_route_sends_bearer_key_and_returns_decoded_json(self):
        response = Mock()
        response.headers.get.return_value = str(len(b'{"id":123}'))
        response.headers.get_content_type.return_value = "application/json"
        response.geturl.return_value = API_ROOT + "/v1/airframes/icao/A12B34"
        response.read.return_value = b'{"id":123}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        result = AirframesCatalogClient(opener=opener).query(
            "airframe.icao", {"icao": "a12b34"}, "TEST-API-KEY-0123456789")
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["result"], {"id": 123})
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, API_ROOT + "/v1/airframes/icao/A12B34")
        self.assertEqual(request.get_header("Authorization"), "Bearer TEST-API-KEY-0123456789")
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 8.0)

    def test_decode_client_posts_json_without_changing_allowlisted_route(self):
        response = Mock()
        response.headers.get.return_value = None
        response.headers.get_content_type.return_value = "application/json"
        response.geturl.return_value = API_ROOT + "/v1/acars/decode"
        response.read.return_value = b'{"decoded":true}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        result = AirframesCatalogClient(opener=opener).query(
            "api.post.v1.acars.decode", {"label": "H1", "text": "#DFB/sample"},
            "TEST-API-KEY-0123456789")
        self.assertEqual(result["state"], "ready")
        request = opener.open.call_args.args[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(request.data), {"label": "H1", "text": "#DFB/sample"})

    def test_http_errors_are_sanitized_and_rate_limit_retry_after_is_reported(self):
        for code, expected in ((401, "unauthorized"), (403, "forbidden"), (404, "not_found")):
            headers = Mock()
            opener = Mock()
            opener.open.side_effect = HTTPError("https://api.airframes.io/v1/airframes/icao/A12B34",
                                                code, "provider body may contain secrets",
                                                headers, None)
            result = AirframesCatalogClient(opener=opener).query(
                "airframe.icao", {"icao": "A12B34"}, "TEST-API-KEY-0123456789")
            self.assertEqual(result["error_code"], expected)
            self.assertNotIn("provider body", result["message"])
        headers = {"Retry-After": "30"}
        opener = Mock()
        opener.open.side_effect = HTTPError("https://api.airframes.io/v1/messages", 429,
                                            "too many", headers, None)
        result = AirframesCatalogClient(opener=opener).query(
            "message.list", {}, "TEST-API-KEY-0123456789")
        self.assertIn("30 seconds", result["message"])
        self.assertEqual(result["retry_after"], 30)

    def test_anonymous_authentication_and_access_denials_are_explicit(self):
        for code, expected in ((401, "api_key_required"), (403, "forbidden"), (429, "rate_limited")):
            opener = Mock()
            opener.open.side_effect = HTTPError("https://api.airframes.io/v1/airframes/icao/A12B34",
                                                code, "private", {"Retry-After": "20"}, None)
            result = AirframesCatalogClient(opener=opener).query(
                "airframe.icao", {"icao": "A12B34"})
            self.assertEqual(result["error_code"], expected)
            self.assertIsNone(opener.open.call_args.args[0].get_header("Authorization"))

    def test_response_size_json_type_and_connection_errors_are_bounded(self):
        response = Mock()
        response.headers.get.return_value = str(MAX_RESPONSE_BYTES + 1)
        response.geturl.return_value = API_ROOT + "/v1/airframes/icao/A12B34"
        opener = Mock()
        opener.open.return_value.__enter__ = Mock(return_value=response)
        opener.open.return_value.__exit__ = Mock(return_value=False)
        result = AirframesCatalogClient(opener=opener).query(
            "airframe.icao", {"icao": "A12B34"}, "TEST-API-KEY-0123456789")
        self.assertEqual(result["error_code"], "invalid_response")

        opener.open.side_effect = URLError("secret-bearing transport diagnostic")
        result = AirframesCatalogClient(opener=opener).query(
            "airframe.icao", {"icao": "A12B34"}, "TEST-API-KEY-0123456789")
        self.assertEqual(result["error_code"], "unavailable")
        self.assertNotIn("secret-bearing", result["message"])


if __name__ == "__main__":
    unittest.main()
