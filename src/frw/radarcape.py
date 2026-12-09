"""Read-only adapter for the documented Radarcape aircraft-list HTTP service."""
from __future__ import annotations

from datetime import datetime, timezone
import http.client
import ipaddress
import json
import math
import re


AIRCRAFT_LIST_PATH = "/aircraftlist.json"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_AIRCRAFT = 20_000
DEFAULT_MAX_AGE_SECONDS = 30.0


class RadarcapeError(ValueError):
    """A Radarcape address or aircraft-list response was invalid."""


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        result = float(value)
    except OverflowError:
        return None
    return result if math.isfinite(result) else None


def _text(value, limit):
    if not isinstance(value, str) or not value or len(value) > limit:
        return None
    value = "".join(char if ord(char) >= 32 else " " for char in value).strip()
    return value or None


def _records(payload):
    if isinstance(payload, list):
        if len(payload) > MAX_AIRCRAFT:
            raise RadarcapeError("Radarcape aircraft-list response exceeds 20,000 rows.")
        return payload
    if isinstance(payload, dict) and "hex" in payload:
        return (payload,)
    raise RadarcapeError("Radarcape returned an unsupported aircraft-list JSON schema.")


def _report(record, now, max_age):
    address = record.get("hex")
    if not isinstance(address, str):
        return None
    icao = address.strip().upper()
    if not re.fullmatch(r"[0-9A-F]{6}", icao):
        return None

    report_time = _number(record.get("uti"))
    nanoseconds = _number(record.get("ns"))
    if report_time is not None and nanoseconds is not None and 0 <= nanoseconds < 1_000_000_000:
        report_time += nanoseconds / 1_000_000_000
    position_age = _number(record.get("lla"))
    if report_time is not None and (report_time > now + 5 or now - report_time > max_age + 5):
        return None

    available = record.get("ava")
    source = _text(record.get("src"), 1)
    has_mode_s_position = source in ("A", "M", "F")
    mops = record.get("mop")
    mode_s_evidence = (has_mode_s_position
                       or isinstance(available, str) and any(code in available for code in "AMF")
                       or type(mops) is int and mops in (0, 1, 2))
    # hex can identify Mode-S or FLARM. Do not promote a FLARM/OGN-only ID
    # into the ICAO-keyed aircraft overlay.
    if (not mode_s_evidence
            or isinstance(available, str) and available and not any(code in available for code in "AMF")):
        return None

    report = {
        "icao": icao,
        "source": {"A": "Radarcape ADS-B", "M": "Radarcape MLAT",
                   "F": "FlightAware MLAT"}.get(source, "Radarcape aircraft list"),
        "position_age_seconds": position_age if position_age is not None
        and 0 <= position_age <= max_age else None,
        "age_seconds": max(0.0, now - report_time) if report_time is not None else None,
    }
    if report_time is not None:
        report["observed_at"] = datetime.fromtimestamp(
            report_time, tz=timezone.utc).isoformat().replace("+00:00", "Z")
        report["observed_at_epoch"] = report_time
    position_is_fresh = report["position_age_seconds"] is not None
    latitude, longitude = _number(record.get("lat")), _number(record.get("lon"))
    if (position_is_fresh and has_mode_s_position
            and latitude is not None and longitude is not None
            and -90 <= latitude <= 90 and -180 <= longitude <= 180):
        report.update(latitude=latitude, longitude=longitude)
    for key, field, low, high in (
            ("altitude_ft", "alt", -2000, 100000),
            ("speed_knots", "spd", 0, 2000),
            ("track_degrees", "trk", 0, 360),
            ("vertical_rate_fpm", "vrt", -20000, 20000)):
        number = _number(record.get(field))
        if position_is_fresh and has_mode_s_position and number is not None and low <= number <= high:
            report[key] = number
    for target, source, limit in (
            ("callsign", "fli", 16), ("registration", "reg", 16),
            ("aircraft_type", "typ", 16), ("flight_origin", "org", 16),
            ("flight_destination", "dst", 16)):
        text = _text(record.get(source), limit)
        if text and text not in ("?", "null"):
            report[target] = text
    squawk = record.get("squ")
    if type(squawk) is int and 0 <= squawk <= 7777:
        squawk = f"{squawk:04d}"
    if isinstance(squawk, str) and re.fullmatch(r"[0-7]{4}", squawk):
        report["squawk"] = squawk
    ground_air = record.get("gda")
    if ground_air in ("A", "a", "G", "g"):
        report["ground"] = ground_air.upper() == "G"
    return report


def parse_aircraftlist(payload, *, now=None, max_age=DEFAULT_MAX_AGE_SECONDS):
    """Parse the published aircraft list, preserving the receiver's source attribution."""
    current_time = _number(now) if now is not None else datetime.now(timezone.utc).timestamp()
    freshness = _number(max_age)
    if current_time is None or freshness is None or not 0 <= freshness <= 600:
        raise RadarcapeError("Use a valid clock time and a maximum position age up to 600 seconds.")
    records = _records(payload)
    reports = []
    for value in records:
        if not isinstance(value, dict):
            continue
        report = _report(value, current_time, freshness)
        if report is not None:
            reports.append(report)
    return reports


def _validated_host(host):
    if (not isinstance(host, str) or not host or host.strip() != host
            or len(host) > 253 or any(char in host for char in "/?#@")):
        raise RadarcapeError("Enter a Radarcape hostname or IP address.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if any(not re.fullmatch(r"(?i)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
               for label in host.split(".")):
            raise RadarcapeError("Enter a valid Radarcape hostname or IP address.")
    return host


def fetch_aircraft(host, port=80, *, timeout=2.0, connection_factory=None,
                   now=None, max_age=DEFAULT_MAX_AGE_SECONDS):
    """Fetch a single bounded, read-only HTTP snapshot from a Radarcape LAN host."""
    host = _validated_host(host)
    if type(port) is not int or not 1 <= port <= 65535:
        raise RadarcapeError("Enter a Radarcape HTTP port from 1 to 65535.")
    timeout_value = _number(timeout)
    if timeout_value is None or not 0.1 <= timeout_value <= 10:
        raise RadarcapeError("Set the HTTP request timeout between 0.1 and 10 seconds.")
    connection_type = connection_factory or http.client.HTTPConnection
    connection = connection_type(host, port, timeout=timeout_value)
    try:
        connection.request("GET", AIRCRAFT_LIST_PATH, headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise RadarcapeError(f"Radarcape aircraft-list request returned HTTP {response.status}.")
        declared_length = response.getheader("Content-Length")
        if declared_length is not None:
            try:
                length = int(declared_length)
            except ValueError as error:
                raise RadarcapeError("Radarcape sent an invalid response length.") from error
            if length < 0:
                raise RadarcapeError("Radarcape sent an invalid response length.")
            if length > MAX_RESPONSE_BYTES:
                raise RadarcapeError("Radarcape aircraft-list response exceeds 2 MB.")
        payload_bytes = response.read(MAX_RESPONSE_BYTES + 1)
        if len(payload_bytes) > MAX_RESPONSE_BYTES:
            raise RadarcapeError("Radarcape aircraft-list response exceeds 2 MB.")
        try:
            payload = json.loads(payload_bytes.decode("utf-8"))
        except (ValueError, RecursionError) as error:
            raise RadarcapeError("Radarcape returned an invalid aircraft-list JSON response.") from error
        return parse_aircraftlist(payload, now=now, max_age=max_age)
    except (OSError, http.client.HTTPException, TimeoutError) as error:
        raise RadarcapeError(f"Could not read the Radarcape aircraft list: {error}") from error
    finally:
        connection.close()


__all__ = ("AIRCRAFT_LIST_PATH", "DEFAULT_MAX_AGE_SECONDS", "MAX_RESPONSE_BYTES",
           "RadarcapeError", "fetch_aircraft", "parse_aircraftlist")
