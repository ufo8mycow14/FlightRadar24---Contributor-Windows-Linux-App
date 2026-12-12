"""Plane Finder live aircraft queries for the API Data service."""
from __future__ import annotations

import re
from typing import Any

from .api_data_providers import AircraftRows, Headers, ProviderError, RequestJson, _bounds, _finite

API_ROOT = "https://api.planefinder.net/api/v1"
MAX_IDENT_LENGTH = 64
_ICAO = re.compile(r"^[0-9A-F]{6}$")
_FLIGHT_NUMBER = re.compile(r"^(?:[A-Z]{2}|[A-Z][0-9]|[0-9][A-Z])[0-9]{1,4}[A-Z]?$", re.IGNORECASE)
_N_NUMBER = re.compile(r"^N[0-9]{1,5}[A-Z]{0,2}$", re.IGNORECASE)


def fetch_planefinder(*, kind: str, bounds: str, ident: str, credentials: dict[str, Any],
                      request: RequestJson) -> AircraftRows:
    """Fetch one bounded live page and return normalised display rows and credits.

    The shared request callable owns timeouts, response-size limits, redirect
    handling and HTTP error conversion. This adapter fixes the provider host
    and path and only puts the API key in the Authorization header.
    """
    if kind not in ("positions", "flights"):
        raise ProviderError("Choose aircraft positions or flight details.", status=400)
    if not isinstance(credentials, dict) or not isinstance(credentials.get("api_key"), str):
        raise ProviderError("Plane Finder needs an API key.", status=400)
    api_key = credentials["api_key"].strip()
    if not api_key or len(api_key) > 4096 or any(ord(char) < 33 or ord(char) > 126 for char in api_key):
        raise ProviderError("Enter a valid Plane Finder API key.", status=400)

    params: dict[str, str | float]
    result_field: str | None
    if kind == "flights":
        if not isinstance(ident, str) or not ident.strip() or len(ident.strip()) > MAX_IDENT_LENGTH:
            raise ProviderError("Enter a valid flight number, registration or callsign.", status=400)
        lookup = ident.strip()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,63}", lookup, re.IGNORECASE):
            raise ProviderError("Enter a valid flight number, registration or callsign.", status=400)
        if "-" in lookup or _N_NUMBER.fullmatch(lookup):
            query_field, result_field = "reg", "registration"
        elif _FLIGHT_NUMBER.fullmatch(lookup):
            query_field, result_field = "flight_number", "flight_number"
        else:
            query_field, result_field = "callsign", "callsign"
        params = {query_field: lookup, "per_page": 100}
    else:
        north, south, west, east = _bounds(bounds)
        params = {"min_lat": south, "max_lat": north, "min_lon": west, "max_lon": east,
                  "per_page": 100}
        result_field = None

    headers = {"Accept": "application/json", "Authorization": "Bearer " + api_key,
               "User-Agent": "OmniRadar/aircraft-data"}
    payload, response_headers = request(API_ROOT + "/live/aircraft", params, headers)
    remaining = _credit_header(response_headers)
    records = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(records, list):
        raise ProviderError("Plane Finder returned an unexpected response.")
    rows = [row for record in records if isinstance(record, dict) and (row := _row(record))]
    if result_field is not None:
        wanted = lookup.casefold()
        rows = [row for row in rows if row.get(result_field, "").strip().casefold() == wanted]
    return rows, remaining


def _credit_header(headers: Headers) -> int | None:
    if not hasattr(headers, "items"):
        return None
    for key, value in headers.items():
        if str(key).casefold() != "pf-credits-remaining":
            continue
        try:
            remaining = int(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return remaining if remaining >= 0 else None
    return None


def _text(value: object, maximum: int = 64) -> str | None:
    if not isinstance(value, str):
        return None
    result = value.strip()[:maximum]
    return result or None


def _row(record: dict[str, Any]) -> dict[str, Any] | None:
    address = _text(record.get("adshex"), 64)
    if address:
        address = address.upper()
        if not _ICAO.fullmatch(address):
            address = None
    row: dict[str, Any] = {"icao": address}
    callsign = _text(record.get("callsign"), 64)
    if callsign:
        row["callsign"] = callsign
    for source, target, lower, upper in (
        ("lat", "latitude", -90, 90), ("lon", "longitude", -180, 180),
        ("altitude", "altitude", -2000, 100000), ("speed", "groundspeed", 0, 2000),
        ("heading", "track", 0, 360), ("vertRate", "vertical_rate", -20000, 20000),
    ):
        value = record.get(source)
        if _finite(value, lower, upper):
            row[target] = value
    latitude, longitude = row.get("latitude"), row.get("longitude")
    if latitude is None or longitude is None:
        row.pop("latitude", None)
        row.pop("longitude", None)
    movement = record.get("lastMovement")
    seen = record.get("lastSeen")
    if _finite(movement, 946684800, 4102444800):
        row["last_movement"] = movement
    if _finite(seen, 946684800, 4102444800):
        row["last_seen"] = seen
    stamp = movement if _finite(movement, 946684800, 4102444800) else seen
    if _finite(stamp, 946684800, 4102444800):
        row["timestamp"] = stamp
    for source, target in (("reg", "registration"), ("departureAirport", "origin"),
                           ("arrivalAirport", "destination"), ("flightNumber", "flight_number"),
                           ("dataSource", "data_source"), ("type", "aircraft_type"),
                           ("category", "aircraft_category"), ("class", "aircraft_class"),
                           ("operatorICAO", "operator_icao")):
        value = _text(record.get(source))
        if value:
            row[target] = value
    squawk = _text(record.get("squawk"), 8)
    if squawk and re.fullmatch(r"[0-7]{4}", squawk):
        row["squawk"] = squawk
    blocked = record.get("blocked")
    if isinstance(blocked, bool):
        row["blocked"] = blocked
    if not any(row.get(key) is not None for key in ("icao", "latitude", "callsign")):
        return None
    return row
