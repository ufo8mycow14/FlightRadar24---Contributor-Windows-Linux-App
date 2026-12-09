"""Display-only lookup of aircraft records from the documented Airframes API."""
from __future__ import annotations

import json
import math
import re
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from collections import OrderedDict
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


API_ROOT = "https://api.airframes.io/v1"
AIRFRAME_CACHE_SECONDS = 3600
AIRFRAME_CACHE_LIMIT = 256
RESPONSE_LIMIT = 1_000_000
DEFAULT_TIMEOUT = 8.0
AUTH_COOLDOWN_SECONDS = 300
RATE_LIMIT_FALLBACK_SECONDS = 60
RATE_LIMIT_MAX_SECONDS = 3600
TRANSIENT_COOLDOWN_SECONDS = 30
FAILURE_CACHE_SECONDS = 15
FLIGHT_RESULT_CACHE_SECONDS = 120
FLIGHT_NOT_FOUND_CACHE_SECONDS = 30
MAX_LOCAL_CALLSIGN_AGE_SECONDS = 300
MAX_PROVIDER_FLIGHT_AGE_SECONDS = 900
FLIGHT_QUERY_LOOKBACK_SECONDS = 1800
FLIGHT_RESPONSE_LIMIT = 1_000_000
USER_AGENT = "FlightRadar24 Airframes API client"
_ICAO_RE = re.compile(r"^[0-9A-F]{6}$")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def _safe_text(value, limit=200):
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.replace(chr(0), " ").split())
    return cleaned[:limit] if cleaned else None


def _clean_airframe(value, requested_icao):
    if value is None or value == {}:
        return {"state": "not_found", "airframe": None,
                "message": "Airframes has no record for this aircraft."}
    if not isinstance(value, dict):
        return {"state": "error", "airframe": None, "error_code": "invalid_response",
                "message": "Airframes returned an unexpected aircraft record."}
    observed_icao = value.get("icao")
    if not isinstance(observed_icao, str) or observed_icao.strip().upper() != requested_icao:
        return {"state": "error", "airframe": None, "error_code": "identity_mismatch",
                "message": "Airframes returned a record that does not match this aircraft address."}

    raw_id = value.get("id")
    airframe_id = raw_id if (isinstance(raw_id, (int, float)) and not isinstance(raw_id, bool)
                             and math.isfinite(raw_id) and raw_id > 0) else None
    airframe = {
        "id": airframe_id,
        "icao": requested_icao,
        "tail": _safe_text(value.get("tail"), 32),
        "iata": _safe_text(value.get("iata"), 8),
        "icao_type": _safe_text(value.get("icaoType"), 16),
        "description": _safe_text(value.get("description"), 180),
        "manufacturer": _safe_text(value.get("manufacturer"), 80),
        "manufacturer_model": _safe_text(value.get("manufacturerModel"), 100),
        "owner": _safe_text(value.get("owner"), 120),
        "military": value.get("military") if type(value.get("military")) is bool else None,
        "faa_pia": value.get("faaPia") if type(value.get("faaPia")) is bool else None,
        "faa_ladd": value.get("faaLadd") if type(value.get("faaLadd")) is bool else None,
        "updated_at": _safe_text(value.get("updatedAt"), 40),
        "source": "Airframes",
    }
    return {"state": "ready", "airframe": airframe, "message": ""}


class AirframesLookup:
    """Look up an exact ICAO24 record, anonymously or with a caller-supplied key.

    The key is held in memory only. The owning app must persist it through its
    protected credential store and call configure after key or setting changes.
    Flight matching is not inferred from an airframe record.
    """

    def __init__(self, api_key="", *, enabled=False, opener=None, timeout=DEFAULT_TIMEOUT,
                 clock=None, wall_clock=None):
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._api_key = ""
        self._enabled = False
        self._generation = 0
        self._opener = opener or self._open
        self._timeout = max(1.0, min(20.0, float(timeout)))
        self._clock = clock or time.monotonic
        self._wall_clock = wall_clock or time.time
        self._cache: OrderedDict[str, tuple[float, dict]] = OrderedDict()
        self._flight_cache: OrderedDict[tuple[str, str], tuple[float, dict]] = OrderedDict()
        self._flight_in_flight: dict[tuple[str, str], int] = {}
        self._failures: dict[str, tuple[float, dict]] = {}
        self._in_flight: dict[str, int] = {}
        self._cooldown_until = 0.0
        self._cooldown_reason = ""
        self.configure(api_key, enabled=enabled)

    @staticmethod
    def _open(request, timeout):
        return build_opener(_NoRedirect()).open(request, timeout=timeout)

    @staticmethod
    def _valid_key(api_key):
        return (isinstance(api_key, str) and len(api_key) <= 4096
                and all(33 <= ord(char) <= 126 for char in api_key))

    def configure(self, api_key="", *, enabled=True):
        if not self._valid_key(api_key):
            raise ValueError("Enter a valid Airframes API key.")
        if type(enabled) is not bool:
            raise ValueError("Airframes API enabled must be true or false.")
        with self._lock:
            next_key = api_key.strip()
            if next_key != self._api_key or enabled != self._enabled:
                self._api_key = next_key
                self._enabled = enabled
                self._generation += 1
                self._cache.clear()
                self._flight_cache.clear()
                self._failures.clear()
                self._cooldown_until = 0.0
                self._cooldown_reason = ""
                self._condition.notify_all()

    def preferences(self):
        with self._lock:
            return {
                "enabled": self._enabled,
                "has_api_key": bool(self._api_key),
                "cache_seconds": AIRFRAME_CACHE_SECONDS,
            }

    def cached_icao(self, icao):
        """Return a fresh cached lookup result for an ICAO24, without networking."""
        if not isinstance(icao, str) or not _ICAO_RE.fullmatch(icao.strip().upper()):
            return None
        requested = icao.strip().upper()
        with self._lock:
            cached = self._cache.get(requested)
            if not cached:
                return None
            fetched_at, result = cached
            if self._clock() - fetched_at >= AIRFRAME_CACHE_SECONDS:
                self._cache.pop(requested, None)
                return None
            return json.loads(json.dumps(result))

    def lookup_current_flight(self, icao, callsign, *, observed_at, tail=None):
        """Enrich a recently received callsign from one exact aircraft-filtered API row.

        The cache-only airframe identity must already be ready. The API response includes
        a message envelope, but only the bounded joined flight scalars are retained.
        """
        if not isinstance(icao, str) or not _ICAO_RE.fullmatch(icao.strip().upper()):
            return self._flight_error("invalid_icao", "Select an aircraft with a six-digit ICAO address.")
        requested_icao = icao.strip().upper()
        requested_callsign = self._normalize_callsign(callsign)
        if not requested_callsign:
            return self._flight_error("callsign_required", "A received callsign is needed to match flight details.")
        now_utc = self._wall_clock()
        if (isinstance(observed_at, bool) or not isinstance(observed_at, (int, float))
                or not math.isfinite(observed_at)
                or now_utc - observed_at > MAX_LOCAL_CALLSIGN_AGE_SECONDS
                or observed_at - now_utc > 60):
            return self._flight_error("stale_observation", "The selected aircraft's callsign reception is missing or stale.")

        airframe_result = self.cached_icao(requested_icao)
        if not airframe_result or airframe_result.get("state") != "ready":
            return self._flight_error("airframe_required", "Look up this aircraft before requesting flight details.")
        airframe = airframe_result.get("airframe") or {}
        airframe_id = airframe.get("id")
        if not isinstance(airframe_id, int) or isinstance(airframe_id, bool) or airframe_id <= 0:
            return self._flight_error("airframe_required", "Airframes did not provide a verified aircraft ID.")
        known_tail = self._normalize_tail(airframe.get("tail"))
        supplied_tail = self._normalize_tail(tail)
        if supplied_tail and known_tail and supplied_tail != known_tail:
            return self._flight_error("identity_mismatch", "The received registration does not match the selected aircraft record.")
        if airframe.get("military") is True:
            return self._flight_error("not_civil", "Flight enrichment is limited to civil aircraft.")

        key = (requested_icao, requested_callsign)
        with self._condition:
            while True:
                generation = self._generation
                if not self._enabled:
                    return self._flight_error("disabled", "Airframes lookups are turned off.")
                now = self._clock()
                cached = self._flight_cache.get(key)
                if cached and now - cached[0] < cached[1]["_cache_ttl"]:
                    self._flight_cache.move_to_end(key)
                    return self._public_flight_result(cached[1])
                if cached:
                    self._flight_cache.pop(key, None)
                if now < self._cooldown_until:
                    return self._flight_cooldown_result(now)
                if self._flight_in_flight.get(key) == generation:
                    self._condition.wait()
                    continue
                self._flight_in_flight[key] = generation
                api_key = self._api_key
                break

        since = datetime.fromtimestamp(
            max(0, now_utc - FLIGHT_QUERY_LOOKBACK_SECONDS), timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        query = urlencode({"airframe_ids": str(airframe_id), "limit": "1", "since": since})
        url = f"{API_ROOT}/messages?{query}"
        headers = self._request_headers(api_key)
        request = Request(url, headers=headers, method="GET")
        cooldown = 0
        try:
            with self._opener(request, self._timeout) as response:
                if response.geturl() != request.full_url:
                    result = self._flight_error("redirect_refused", "Airframes redirected the selected flight lookup.")
                elif response.headers.get_content_type().casefold() != "application/json":
                    result = self._flight_error("invalid_response", "Airframes returned an unexpected flight response.")
                else:
                    content_length = response.headers.get("Content-Length")
                    if (content_length is not None
                            and (not content_length.isdigit() or int(content_length) > FLIGHT_RESPONSE_LIMIT)):
                        result = self._flight_error("invalid_response", "Airframes returned an oversized flight response.")
                    else:
                        raw_body = response.read(FLIGHT_RESPONSE_LIMIT + 1)
                        if len(raw_body) > FLIGHT_RESPONSE_LIMIT:
                            result = self._flight_error("invalid_response", "Airframes returned an oversized flight response.")
                        else:
                            payload = json.loads(raw_body.decode("utf-8"))
                            rows = payload if isinstance(payload, list) else []
                            result = self._clean_current_flight(
                                rows, requested_icao, airframe_id, known_tail,
                                requested_callsign, observed_at, now_utc)
                            del rows, payload, raw_body
        except HTTPError as error:
            if error.code == 401:
                code = "api_key_required" if not api_key else "unauthorized"
                message = "Airframes requires an API key for selected flight data." if not api_key else "Airframes did not accept the saved API key."
                result = self._flight_error(code, message)
                cooldown = AUTH_COOLDOWN_SECONDS
            elif error.code == 403:
                result = self._flight_error("forbidden", "Airframes denied access to selected flight data.")
                cooldown = AUTH_COOLDOWN_SECONDS
            elif error.code == 429:
                retry_after = self._retry_after(error.headers)
                result = self._flight_error("rate_limited", "Airframes rate limit reached for flight data.", retry_after)
                cooldown = retry_after
            elif error.code == 404:
                result = self._flight_error("not_found", "Airframes has no recent matching flight data.", state="not_found")
            elif error.code >= 500:
                result = self._flight_error("unavailable", "Airframes could not complete the flight lookup.")
                cooldown = TRANSIENT_COOLDOWN_SECONDS
            else:
                result = self._flight_error("http_error", f"Airframes flight lookup failed (HTTP {error.code}).")
        except (URLError, TimeoutError, OSError):
            result = self._flight_error("unavailable", "Airframes could not be reached for flight details.")
            cooldown = TRANSIENT_COOLDOWN_SECONDS
        except (UnicodeError, json.JSONDecodeError, ValueError, TypeError):
            result = self._flight_error("invalid_response", "Airframes returned an unreadable flight response.")

        with self._condition:
            if self._flight_in_flight.get(key) == generation:
                self._flight_in_flight.pop(key, None)
            self._condition.notify_all()
            if generation != self._generation or not self._enabled:
                return self._flight_error("stale", "Airframes settings changed while the flight lookup was running.")
            now = self._clock()
            if cooldown:
                self._cooldown_until = max(self._cooldown_until, now + cooldown)
                self._cooldown_reason = result.get("error_code", "unavailable")
            if (result.get("state") in {"ready", "not_found"}
                    or result.get("error_code") in {"identity_mismatch", "invalid_response", "stale_provider_data"}):
                ttl = (FLIGHT_RESULT_CACHE_SECONDS if result["state"] == "ready" else
                       FLIGHT_NOT_FOUND_CACHE_SECONDS if result["state"] == "not_found" else
                       FAILURE_CACHE_SECONDS)
                self._flight_cache[key] = (now, dict(result, _cache_ttl=ttl))
                self._flight_cache.move_to_end(key)
                while len(self._flight_cache) > AIRFRAME_CACHE_LIMIT:
                    self._flight_cache.popitem(last=False)
        return self._public_flight_result(result)

    def _clean_current_flight(self, rows, requested_icao, airframe_id, known_tail,
                              requested_callsign, observed_at, now_utc):
        if not rows:
            return self._flight_error("not_found", "Airframes has no recent flight matching this aircraft.", state="not_found")
        row = rows[0]
        if not isinstance(row, dict):
            return self._flight_error("invalid_response", "Airframes returned an unexpected flight record.")
        identity = row.get("airframe")
        if (not isinstance(identity, dict) or not isinstance(identity.get("icao"), str)
                or identity["icao"].strip().upper() != requested_icao
                or identity.get("id") != airframe_id):
            return self._flight_error("identity_mismatch", "Airframes returned a flight for a different aircraft.")
        returned_tail = self._normalize_tail(identity.get("tail") or row.get("tail"))
        if known_tail and returned_tail and returned_tail != known_tail:
            return self._flight_error("identity_mismatch", "Airframes returned a different aircraft registration.")
        flight = row.get("flight")
        if not isinstance(flight, dict):
            return self._flight_error("invalid_response", "Airframes returned a message without joined flight details.")
        aliases = {self._normalize_callsign(flight.get(name))
                   for name in ("flightIcao", "flightIata", "flight", "callsign")
                   if isinstance(flight.get(name), str) and flight.get(name).strip()}
        if requested_callsign not in aliases:
            return self._flight_error("identity_mismatch", "The received callsign does not match Airframes flight data.")
        reported_at = self._parse_timestamp(row.get("timestamp"))
        created_at = self._parse_timestamp(row.get("createdAt"))
        message_at = reported_at if reported_at is not None else created_at
        flight_at = self._parse_timestamp(flight.get("updatedAt"))
        if (message_at is None or flight_at is None
                or created_at is not None and (now_utc - created_at > MAX_PROVIDER_FLIGHT_AGE_SECONDS or created_at - now_utc > 60)
                or now_utc - message_at > MAX_PROVIDER_FLIGHT_AGE_SECONDS
                or now_utc - flight_at > MAX_PROVIDER_FLIGHT_AGE_SECONDS
                or message_at - now_utc > 60 or flight_at - now_utc > 60
                or abs(message_at - observed_at) > MAX_PROVIDER_FLIGHT_AGE_SECONDS
                or abs(flight_at - observed_at) > MAX_PROVIDER_FLIGHT_AGE_SECONDS):
            return self._flight_error("stale_provider_data", "Airframes flight data is stale or does not match the recent reception.")
        supplied_iata = flight.get("flightIata")
        if (isinstance(supplied_iata, str)
                and re.fullmatch(r"[A-Z0-9]{2}\d{1,4}[A-Z]?", supplied_iata.strip().upper())):
            flight_number = supplied_iata.strip().upper()
        else:
            flight_number = next((flight[name].strip() for name in ("flightIcao", "flight", "callsign")
                                  if isinstance(flight.get(name), str) and flight[name].strip()), requested_callsign)
        airline = flight.get("airline")
        airline_name = airline.get("name") if isinstance(airline, dict) else airline
        result = {
            "state": "ready",
            "source": "Airframes flight record",
            "message": ("Matched by ICAO address and callsign; Airframes receiver-reported message time is recent."
                        if reported_at is not None else
                        "Matched by ICAO address and callsign; the Airframes database record is recent, but RF reception time is unavailable."),
            "icao": requested_icao,
            "flight_number": _safe_text(flight_number, 32),
            "airline": _safe_text(airline_name, 100),
            "origin": _safe_text(flight.get("departingAirport"), 12),
            "destination": _safe_text(flight.get("destinationAirport"), 12),
            "departure_time": None,
            "departure_time_kind": None,
            "arrival_time": None,
            "arrival_time_kind": None,
            "observed_at": observed_at,
            "airframes_message_at": _safe_text(row.get("timestamp"), 40) if reported_at is not None else
            _safe_text(row.get("createdAt"), 40),
            "airframes_message_time_kind": "receiver_reported" if reported_at is not None else "database_created",
            "flight_updated_at": _safe_text(flight.get("updatedAt"), 40),
            "flight_status": _safe_text(flight.get("status"), 32),
        }
        result["departure_time"], result["departure_time_kind"] = self._choose_time(
            flight, "departureTimeActual", "actual", "departureTimeEstimated", "estimated",
            "departureTimeScheduled", "scheduled")
        result["arrival_time"], result["arrival_time_kind"] = self._choose_time(
            flight, "arrivalTimeActual", "actual", "arrivalTimeEstimated", "estimated",
            "arrivalTimeScheduled", "scheduled")
        return result

    @staticmethod
    def _normalize_callsign(value):
        return value.strip().upper() if isinstance(value, str) else ""

    @staticmethod
    def _normalize_tail(value):
        return re.sub(r"[^A-Z0-9]", "", value.upper()) if isinstance(value, str) else ""

    @staticmethod
    def _parse_timestamp(value):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            return value / 1000 if value > 100_000_000_000 else value
        if not isinstance(value, str) or not value.strip():
            return None
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except (ValueError, OverflowError):
            return None

    @staticmethod
    def _choose_time(record, *fields):
        for field, kind in zip(fields[::2], fields[1::2]):
            value = _safe_text(record.get(field), 40)
            if value and AirframesLookup._parse_timestamp(value) is not None:
                return value, kind
        return None, None

    @staticmethod
    def _request_headers(api_key=""):
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    @staticmethod
    def _flight_error(code, message, retry_after=None, *, state="error"):
        result = {"state": state, "source": "Airframes", "error_code": code, "message": message}
        if retry_after is not None:
            result["retry_after"] = retry_after
        return result

    @staticmethod
    def _public_flight_result(result):
        return {key: value for key, value in result.items() if key != "_cache_ttl"}

    def _flight_cooldown_result(self, now):
        result = self._flight_error(
            "cooldown", "Airframes flight lookups are paused briefly after a service response.",
            max(1, math.ceil(self._cooldown_until - now)))
        result["cooldown_reason"] = self._cooldown_reason
        return result

    def clear_cache(self):
        with self._lock:
            self._generation += 1
            self._cache.clear()
            self._flight_cache.clear()
            self._failures.clear()
            self._cooldown_until = 0.0
            self._cooldown_reason = ""
            self._condition.notify_all()

    def lookup_icao(self, icao):
        """Return an exact, allow-listed airframe record or an explicit status."""
        if not isinstance(icao, str) or not _ICAO_RE.fullmatch(icao.strip().upper()):
            return self._error("invalid_icao", "Select an aircraft with a six-digit ICAO address.")
        requested = icao.strip().upper()
        with self._condition:
            while True:
                if not self._enabled:
                    return self._error("disabled", "Airframes lookups are turned off.")
                api_key = self._api_key
                generation = self._generation
                now = self._clock()
                cached = self._cache.get(requested)
                if cached and now - cached[0] < AIRFRAME_CACHE_SECONDS:
                    self._cache.move_to_end(requested)
                    return json.loads(json.dumps(cached[1]))
                if cached:
                    self._cache.pop(requested, None)
                failure = self._failures.get(requested)
                if failure and now < failure[0]:
                    return json.loads(json.dumps(failure[1]))
                if failure:
                    self._failures.pop(requested, None)
                if now < self._cooldown_until:
                    return self._cooldown_result(now)
                if self._in_flight.get(requested) == generation:
                    self._condition.wait()
                    continue
                self._in_flight[requested] = generation
                break

        headers = {
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        request = Request(
            f"{API_ROOT}/airframes/icao/{quote(requested, safe='')}",
            headers=headers,
            method="GET",
        )
        cooldown = 0
        try:
            with self._opener(request, self._timeout) as response:
                if response.geturl() != request.full_url:
                    result = self._error("redirect_refused", "Airframes redirected the aircraft lookup.")
                elif response.headers.get_content_type().casefold() != "application/json":
                    result = self._error("invalid_response", "Airframes returned an unexpected response.")
                else:
                    content_length = response.headers.get("Content-Length")
                    if (content_length is not None
                            and (not content_length.isdigit() or int(content_length) > RESPONSE_LIMIT)):
                        result = self._error("invalid_response", "Airframes returned an oversized response.")
                    else:
                        body = response.read(RESPONSE_LIMIT + 1)
                        if len(body) > RESPONSE_LIMIT:
                            result = self._error("invalid_response", "Airframes returned an oversized response.")
                        else:
                            data = json.loads(body.decode("utf-8"))
                            result = _clean_airframe(data, requested)
        except HTTPError as error:
            if error.code == 404:
                result = {"state": "not_found", "airframe": None,
                          "message": "Airframes has no record for this aircraft."}
            elif error.code == 401:
                result = self._error(
                    "api_key_required" if not api_key else "unauthorized",
                    "Airframes requires an API key for this aircraft lookup." if not api_key
                    else "Airframes did not accept the saved API key.")
                cooldown = AUTH_COOLDOWN_SECONDS
            elif error.code == 403:
                result = self._error("forbidden", "Airframes denied access to this aircraft record. Check account permissions.")
                cooldown = AUTH_COOLDOWN_SECONDS
            elif error.code == 429:
                retry_after = self._retry_after(error.headers)
                cooldown = retry_after
                result = self._error("rate_limited", "The Airframes API rate limit was reached.", retry_after)
            elif error.code >= 500:
                result = self._error("unavailable", "Airframes could not complete the lookup.")
                cooldown = TRANSIENT_COOLDOWN_SECONDS
            else:
                result = self._error("unavailable", f"Airframes could not complete the lookup (HTTP {error.code}).")
        except (URLError, TimeoutError, OSError):
            result = self._error("unavailable", "Airframes could not be reached. Try again later.")
            cooldown = TRANSIENT_COOLDOWN_SECONDS
        except (UnicodeError, json.JSONDecodeError, ValueError, TypeError):
            result = self._error("invalid_response", "Airframes returned an unreadable aircraft record.")

        with self._lock:
            if self._in_flight.get(requested) == generation:
                self._in_flight.pop(requested, None)
            self._condition.notify_all()
            if generation != self._generation or not self._enabled or api_key != self._api_key:
                return self._error("stale", "Airframes settings changed while the lookup was running.")
            now = self._clock()
            if result["state"] in {"ready", "not_found"}:
                self._cache[requested] = (now, result)
                self._cache.move_to_end(requested)
                while len(self._cache) > AIRFRAME_CACHE_LIMIT:
                    self._cache.popitem(last=False)
            elif cooldown:
                self._cooldown_until = max(self._cooldown_until, now + cooldown)
                self._cooldown_reason = result.get("error_code", "unavailable")
            elif result.get("error_code") not in {"redirect_refused"}:
                self._failures[requested] = (now + FAILURE_CACHE_SECONDS, result)
        return json.loads(json.dumps(result))

    @staticmethod
    def _retry_after(headers):
        """Parse Retry-After and clamp it so server values cannot stall the UI indefinitely."""
        retry = headers.get("Retry-After", "") if headers else ""
        if retry.isdigit():
            seconds = min(RATE_LIMIT_MAX_SECONDS, int(retry[:10]))
        else:
            try:
                target = parsedate_to_datetime(retry)
                if target.tzinfo is None:
                    target = target.replace(tzinfo=timezone.utc)
                seconds = max(0, int((target - datetime.now(timezone.utc)).total_seconds()))
            except (TypeError, ValueError, OverflowError):
                seconds = RATE_LIMIT_FALLBACK_SECONDS
        return max(1, min(RATE_LIMIT_MAX_SECONDS, seconds))

    def _cooldown_result(self, now):
        remaining = max(1, math.ceil(self._cooldown_until - now))
        result = self._error("cooldown", "Airframes lookups are paused briefly after a service response.", remaining)
        result["cooldown_reason"] = self._cooldown_reason
        return result

    @staticmethod
    def _error(code, message, retry_after=None):
        result = {"state": "error", "airframe": None, "error_code": code, "message": message}
        if retry_after is not None:
            result["retry_after"] = retry_after
        return result
