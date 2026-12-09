"""Airframes API lookup tests use local response doubles only."""
from __future__ import annotations

import json
import sys
import threading
import unittest
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.airframes_lookup import API_ROOT, AIRFRAME_CACHE_SECONDS, AirframesLookup


class Response:
    def __init__(self, value, *, content_type="application/json", content_length=None,
                 url=None):
        self.body = value if isinstance(value, bytes) else json.dumps(value).encode("utf-8")
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self, limit=-1):
        return self.body[:limit]

    def geturl(self):
        return self.url


class AirframesLookupTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.utc_now = 1_800_000_000.0
        self.requests = []

        def open_request(request, timeout):
            self.requests.append((request, timeout))
            return Response(self.record(), url=request.full_url)

        self.lookup = AirframesLookup("test-api-key", enabled=True, opener=open_request,
                                      clock=lambda: self.now, wall_clock=lambda: self.utc_now)

    @staticmethod
    def record():
        return {
            "id": 123,
            "tail": "N123AB",
            "icao": "A12B34",
            "iata": "320",
            "icaoType": "A320",
            "description": "Airbus A320-214",
            "manufacturer": "Airbus",
            "manufacturerModel": "A320-214",
            "owner": "Example Air",
            "military": False,
            "faaPia": True,
            "faaLadd": False,
            "updatedAt": "2026-01-02T03:04:05Z",
            "flights": [{"flight": "IGNORED"}],
            "messages": [{"text": "IGNORED"}],
        }

    def test_lookup_uses_documented_icao_endpoint_and_returns_allowlisted_identity(self):
        result = self.lookup.lookup_icao("a12b34")
        request, timeout = self.requests[0]
        self.assertEqual(request.full_url, f"{API_ROOT}/airframes/icao/A12B34")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-api-key")
        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertNotIn("test-api-key", request.full_url)
        self.assertEqual(timeout, 8.0)
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["airframe"]["icao"], "A12B34")
        self.assertEqual(result["airframe"]["tail"], "N123AB")
        self.assertEqual(result["airframe"]["manufacturer_model"], "A320-214")
        self.assertNotIn("flights", result["airframe"])
        self.assertNotIn("messages", result["airframe"])
        self.assertNotIn("test-api-key", json.dumps(result))

    def test_anonymous_lookup_omits_authorization_and_can_be_disabled_or_rotated(self):
        anonymous_requests = []

        def anonymous(request, timeout):
            anonymous_requests.append(request)
            return Response(self.record(), url=request.full_url)

        missing = AirframesLookup(enabled=True, opener=anonymous)
        self.assertEqual(missing.lookup_icao("A12B34")["state"], "ready")
        self.assertIsNone(anonymous_requests[0].get_header("Authorization"))
        self.lookup.configure("test-api-key", enabled=False)
        self.assertEqual(self.lookup.lookup_icao("A12B34")["error_code"], "disabled")
        self.assertEqual(self.requests, [])
        self.lookup.configure("replacement-key", enabled=True)
        self.assertEqual(self.lookup.lookup_icao("A12B34")["state"], "ready")
        self.assertEqual(self.requests[-1][0].get_header("Authorization"), "Bearer replacement-key")
        self.assertEqual(self.lookup.preferences(), {
            "enabled": True, "has_api_key": True, "cache_seconds": AIRFRAME_CACHE_SECONDS,
        })

    def test_anonymous_401_and_429_report_the_actual_access_status(self):
        def fail(code, headers=None):
            return lambda request, timeout: (_ for _ in ()).throw(
                HTTPError(request.full_url, code, "private", headers or {}, None))

        self.lookup.configure("", enabled=True)
        self.lookup._opener = fail(401)
        self.assertEqual(self.lookup.lookup_icao("A12B34")["error_code"], "api_key_required")
        self.lookup.clear_cache()
        self.lookup._opener = fail(429, {"Retry-After": "42"})
        limited = self.lookup.lookup_icao("A12B34")
        self.assertEqual(limited["error_code"], "rate_limited")
        self.assertEqual(limited["retry_after"], 42)

    def test_invalid_icao_is_rejected_without_a_request(self):
        for value in ("", "A12B3", "A12B3G", "A12B34/../other", 123456):
            with self.subTest(value=value):
                self.assertEqual(self.lookup.lookup_icao(value)["error_code"], "invalid_icao")
        self.assertEqual(self.requests, [])

    def test_mismatched_identity_is_not_displayed_or_cached(self):
        self.lookup._opener = lambda request, timeout: Response(
            {**self.record(), "icao": "FFFFFF"}, url=request.full_url)
        result = self.lookup.lookup_icao("A12B34")
        self.assertEqual(result["error_code"], "identity_mismatch")
        self.assertIsNone(result["airframe"])
        self.assertEqual(len(self.lookup._cache), 0)

    def test_not_found_is_cached_and_key_change_clears_it(self):
        count = []

        def not_found(request, timeout):
            count.append(request)
            return Response(None, url=request.full_url)

        self.lookup._opener = not_found
        self.assertEqual(self.lookup.lookup_icao("A12B34")["state"], "not_found")
        self.assertEqual(self.lookup.lookup_icao("A12B34")["state"], "not_found")
        self.assertEqual(len(count), 1)
        self.lookup.configure("new-key", enabled=True)
        self.assertEqual(len(self.lookup._cache), 0)

    def test_result_cache_expires_after_one_hour(self):
        self.lookup.lookup_icao("A12B34")
        self.lookup.lookup_icao("A12B34")
        self.assertEqual(len(self.requests), 1)
        self.now += AIRFRAME_CACHE_SECONDS
        self.lookup.lookup_icao("A12B34")
        self.assertEqual(len(self.requests), 2)

    def test_cached_icao_returns_a_copy_without_network_and_expires(self):
        self.assertIsNone(self.lookup.cached_icao("A12B34"))
        result = self.lookup.lookup_icao("A12B34")
        cached = self.lookup.cached_icao("a12b34")
        self.assertEqual(cached, result)
        cached["airframe"]["tail"] = "MUTATED"
        self.assertEqual(self.lookup.cached_icao("A12B34")["airframe"]["tail"], "N123AB")
        self.assertEqual(len(self.requests), 1)

    def flight_record(self, **changes):
        stamp = datetime.fromtimestamp(self.utc_now, timezone.utc).isoformat().replace("+00:00", "Z")
        flight = {
            "id": 456,
            "flightIcao": "TEST123",
            "flightIata": "TS123",
            "status": "in-flight",
            "departingAirport": "YSSY",
            "destinationAirport": "NZAA",
            "departureTimeActual": stamp,
            "departureTimeEstimated": None,
            "departureTimeScheduled": None,
            "arrivalTimeActual": None,
            "arrivalTimeEstimated": stamp,
            "arrivalTimeScheduled": None,
            "updatedAt": stamp,
            "airline": None,
        }
        row = {
            "id": 789,
            "airframe": {"id": 123, "icao": "A12B34", "tail": "N123AB"},
            "flight": flight,
            "createdAt": stamp,
            "text": "sensitive raw message body",
            "details": {"private": "discard"},
            "latitude": 1.25,
            "station": {"owner": "discard"},
        }
        row.update(changes)
        return row

    def _prime_airframe(self):
        self.assertEqual(self.lookup.lookup_icao("A12B34")["state"], "ready")

    def test_current_flight_is_exactly_joined_sanitized_and_uses_local_observation_time(self):
        self.lookup.configure("", enabled=True)
        self._prime_airframe()
        requests = []

        def open_flight(request, timeout):
            requests.append((request, timeout))
            return Response([self.flight_record()], url=request.full_url)

        self.lookup._opener = open_flight
        result = self.lookup.lookup_current_flight(
            "A12B34", "TEST123 ", observed_at=self.utc_now, tail="N-123AB")
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["source"], "Airframes flight record")
        self.assertEqual(result["flight_number"], "TS123")
        self.assertEqual(result["origin"], "YSSY")
        self.assertEqual(result["destination"], "NZAA")
        self.assertEqual(result["departure_time_kind"], "actual")
        self.assertEqual(result["arrival_time_kind"], "estimated")
        self.assertEqual(result["observed_at"], self.utc_now)
        self.assertEqual(result["airframes_message_time_kind"], "database_created")
        request = requests[0][0]
        self.assertIn("airframe_ids=123", request.full_url)
        self.assertIn("limit=1", request.full_url)
        self.assertIn("since=", request.full_url)
        self.assertIsNone(request.get_header("Authorization"))
        self.assertNotIn("text", result)
        self.assertNotIn("details", result)
        self.assertNotIn("latitude", result)
        self.assertNotIn("station", result)
        self.assertNotIn("sensitive", json.dumps(result))
        cached_flights = json.dumps(list(self.lookup._flight_cache.values()))
        self.assertNotIn("sensitive", cached_flights)
        self.assertNotIn("details", cached_flights)

    def test_current_flight_requires_fresh_observation_cache_and_matching_identity(self):
        no_cache = AirframesLookup(enabled=True, opener=lambda *_: self.fail("must not request without cached identity"),
                                  wall_clock=lambda: self.utc_now)
        result = no_cache.lookup_current_flight("A12B34", "TEST123", observed_at=self.utc_now)
        self.assertEqual(result["error_code"], "airframe_required")
        self.assertEqual(self.lookup.lookup_current_flight(
            "A12B34", "TEST123", observed_at=self.utc_now - 301)["error_code"], "stale_observation")
        self._prime_airframe()
        calls = []
        self.lookup._opener = lambda request, timeout: (calls.append(request) or
            Response([self.flight_record()], url=request.full_url))
        mismatch = self.lookup.lookup_current_flight(
            "A12B34", "TEST123", observed_at=self.utc_now, tail="N999XX")
        self.assertEqual(mismatch["error_code"], "identity_mismatch")
        response = self.flight_record(airframe={"id": 999, "icao": "FFFFFF", "tail": "N123AB"})
        self.lookup._opener = lambda request, timeout: Response([response], url=request.full_url)
        mismatch = self.lookup.lookup_current_flight("A12B34", "TEST123", observed_at=self.utc_now)
        self.assertEqual(mismatch["error_code"], "identity_mismatch")
        self.assertEqual(len(calls), 0)

    def test_current_flight_requires_exact_callsign_and_fresh_provider_times(self):
        self._prime_airframe()
        calls = []

        def respond(row):
            def opener(request, timeout):
                calls.append(request)
                return Response([row], url=request.full_url)
            return opener

        mismatched = self.flight_record(flight={**self.flight_record()["flight"], "flightIcao": "OTHER1"})
        self.lookup._opener = respond(mismatched)
        result = self.lookup.lookup_current_flight("A12B34", "TEST123", observed_at=self.utc_now)
        self.assertEqual(result["error_code"], "identity_mismatch")
        self.lookup.clear_cache()
        self.lookup._opener = lambda request, timeout: Response(self.record(), url=request.full_url)
        self._prime_airframe()
        stale = self.flight_record()
        stale["timestamp"] = "2020-01-01T00:00:00Z"
        self.lookup._opener = respond(stale)
        result = self.lookup.lookup_current_flight("A12B34", "TEST123", observed_at=self.utc_now)
        self.assertEqual(result["error_code"], "stale_provider_data")

    def test_current_flight_not_found_is_cached_and_duplicate_requests_coalesce(self):
        self._prime_airframe()
        calls, results = [], []
        self.lookup._opener = lambda request, timeout: (calls.append(request) or
            Response([], url=request.full_url))
        self.assertEqual(self.lookup.lookup_current_flight(
            "A12B34", "TEST123", observed_at=self.utc_now)["state"], "not_found")
        self.assertEqual(self.lookup.lookup_current_flight(
            "A12B34", "TEST123", observed_at=self.utc_now)["state"], "not_found")
        self.assertEqual(len(calls), 1)
        self.lookup = AirframesLookup(
            "test-api-key", enabled=True,
            opener=lambda request, timeout: Response(self.record(), url=request.full_url),
            clock=lambda: self.now, wall_clock=lambda: self.utc_now)
        self._prime_airframe()
        entered, release = threading.Event(), threading.Event()

        def delayed(request, timeout):
            calls.append(request)
            entered.set()
            release.wait(2)
            return Response([self.flight_record()], url=request.full_url)

        self.lookup._opener = delayed
        args = ("A12B34", "TEST123")
        first = threading.Thread(target=lambda: results.append(
            self.lookup.lookup_current_flight(*args, observed_at=self.utc_now)))
        second = threading.Thread(target=lambda: results.append(
            self.lookup.lookup_current_flight(*args, observed_at=self.utc_now)))
        first.start()
        self.assertTrue(entered.wait(1))
        second.start()
        release.set()
        first.join(2)
        second.join(2)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(len(calls), 2)
        self.assertEqual([row["state"] for row in results], ["ready", "ready"])

    def test_current_flight_uses_bearer_key_when_configured_and_backs_off_on_401(self):
        self._prime_airframe()
        request_seen = []

        def unauthorized(request, timeout):
            request_seen.append(request)
            raise HTTPError(request.full_url, 401, "private", {}, None)

        self.lookup._opener = unauthorized
        first = self.lookup.lookup_current_flight("A12B34", "TEST123", observed_at=self.utc_now)
        self.assertEqual(first["error_code"], "unauthorized")
        self.assertEqual(request_seen[0].get_header("Authorization"), "Bearer test-api-key")
        self.lookup._opener = lambda *_: self.fail("cooldown should suppress repeated request")
        second = self.lookup.lookup_current_flight("A12B34", "TEST123", observed_at=self.utc_now)
        self.assertEqual(second["error_code"], "cooldown")

    def test_current_flight_429_honours_bounded_retry_after_and_suppresses_repeats(self):
        self.lookup.configure("", enabled=True)
        self._prime_airframe()
        seen = []

        def limited(request, timeout):
            seen.append(request)
            raise HTTPError(request.full_url, 429, "private", {"Retry-After": "999999"}, None)

        self.lookup._opener = limited
        first = self.lookup.lookup_current_flight("A12B34", "TEST123", observed_at=self.utc_now)
        self.assertEqual(first["error_code"], "rate_limited")
        self.assertEqual(first["retry_after"], 3600)
        self.assertIsNone(seen[0].get_header("Authorization"))
        self.lookup._opener = lambda *_: self.fail("429 cooldown should suppress a repeated query")
        second = self.lookup.lookup_current_flight("A12B34", "TEST123", observed_at=self.utc_now)
        self.assertEqual(second["error_code"], "cooldown")
        self.now += AIRFRAME_CACHE_SECONDS
        self.assertIsNone(self.lookup.cached_icao("A12B34"))
        self.assertEqual(len(self.requests), 1)

    def test_key_change_discards_in_flight_result(self):
        entered, release = threading.Event(), threading.Event()

        def delayed(request, timeout):
            entered.set()
            release.wait(2)
            return Response(self.record(), url=request.full_url)

        self.lookup._opener = delayed
        results = []
        worker = threading.Thread(target=lambda: results.append(self.lookup.lookup_icao("A12B34")))
        worker.start()
        self.assertTrue(entered.wait(1))
        self.lookup.configure("new-key", enabled=True)
        release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0]["error_code"], "stale")
        self.assertEqual(len(self.lookup._cache), 0)

    def test_http_errors_are_sanitized_and_rate_limit_is_respected(self):
        def fail(code, headers=None):
            return lambda request, timeout: (_ for _ in ()).throw(
                HTTPError("https://api.airframes.io/private", code, "private", headers or {}, None))

        self.lookup._opener = fail(401)
        unauthorized = self.lookup.lookup_icao("A12B34")
        self.assertEqual(unauthorized["error_code"], "unauthorized")
        self.assertNotIn("api.airframes.io", json.dumps(unauthorized))
        self.assertEqual(self.lookup.lookup_icao("FFFFFF")["error_code"], "cooldown")
        self.now += 301
        self.lookup._opener = fail(429, {"Retry-After": "60"})
        limited = self.lookup.lookup_icao("A12B34")
        self.assertEqual(limited["error_code"], "rate_limited")
        self.assertEqual(limited["retry_after"], 60)
        self.assertEqual(self.lookup.lookup_icao("FFFFFF")["error_code"], "cooldown")
        self.assertEqual(len(self.lookup._cache), 0)

    def test_rate_limit_retry_after_is_bounded_and_has_fallback(self):
        def fail(headers):
            return lambda request, timeout: (_ for _ in ()).throw(
                HTTPError(request.full_url, 429, "limited", headers, None))

        self.lookup._opener = fail({"Retry-After": "999999"})
        self.assertEqual(self.lookup.lookup_icao("A12B34")["retry_after"], 3600)
        self.lookup.clear_cache()
        self.lookup._opener = fail({})
        self.assertEqual(self.lookup.lookup_icao("A12B34")["retry_after"], 60)

    def test_transient_failure_suppresses_requests_and_expires(self):
        calls = []

        def unavailable(request, timeout):
            calls.append(request)
            raise OSError("offline")

        self.lookup._opener = unavailable
        self.assertEqual(self.lookup.lookup_icao("A12B34")["error_code"], "unavailable")
        self.assertEqual(self.lookup.lookup_icao("FFFFFF")["error_code"], "cooldown")
        self.assertEqual(len(calls), 1)
        self.now += 31
        def recovered(request, timeout):
            calls.append(request)
            return Response({**self.record(), "icao": "FFFFFF"}, url=request.full_url)

        self.lookup._opener = recovered
        self.assertEqual(self.lookup.lookup_icao("FFFFFF")["state"], "ready")
        self.assertEqual(len(calls), 2)

    def test_same_icao_concurrent_lookups_share_one_request(self):
        entered, release = threading.Event(), threading.Event()
        calls, results = [], []

        def delayed(request, timeout):
            calls.append(request)
            entered.set()
            release.wait(2)
            return Response(self.record(), url=request.full_url)

        self.lookup._opener = delayed
        first = threading.Thread(target=lambda: results.append(self.lookup.lookup_icao("A12B34")))
        second = threading.Thread(target=lambda: results.append(self.lookup.lookup_icao("A12B34")))
        first.start()
        self.assertTrue(entered.wait(1))
        second.start()
        release.set()
        first.join(2)
        second.join(2)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(len(calls), 1)
        self.assertEqual([result["state"] for result in results], ["ready", "ready"])

    def test_unexpected_response_and_redirect_are_rejected(self):
        self.lookup._opener = lambda request, timeout: Response(
            self.record(), content_type="text/html", url=request.full_url)
        self.assertEqual(self.lookup.lookup_icao("A12B34")["error_code"], "invalid_response")
        self.lookup.clear_cache()
        self.lookup._opener = lambda request, timeout: Response(
            self.record(), url="https://redirect.invalid/airframes")
        self.assertEqual(self.lookup.lookup_icao("A12B34")["error_code"], "redirect_refused")


if __name__ == "__main__":
    unittest.main()
