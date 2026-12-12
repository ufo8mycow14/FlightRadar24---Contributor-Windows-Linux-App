"""Allowlisted read-only queries for the documented Airframes v1 API."""
from __future__ import annotations

from collections.abc import Mapping
import json
import math
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


API_ROOT = "https://api.airframes.io"
API_VERSION = "v1"
OPENAPI_URL = "https://raw.githubusercontent.com/airframesio/docs/956a2519feb69485d4df05384902c65b17fb7c8a/api/openapi.yaml"
MAX_RESPONSE_BYTES = 2_000_000
MAX_TIMEOUT = 15
DEFAULT_TIMEOUT = 8
_MAX_UI_LIMIT = 200
_NUMERIC = re.compile(r"^-?(?:\d+(?:\.\d*)?|\.\d+)$")
_INTEGER = re.compile(r"^\d+$")


def _param(name, label, kind="text", *, required=False, help_text="", choices=None,
           default=None, minimum=None, maximum=None, pattern=None):
    item = {"name": name, "label": label, "type": kind, "required": required}
    if help_text:
        item["help"] = help_text
    if choices:
        item["choices"] = list(choices)
    if default is not None:
        item["default"] = default
    if minimum is not None:
        item["minimum"] = minimum
    if maximum is not None:
        item["maximum"] = maximum
    if pattern:
        item["pattern"] = pattern
    return item


def _operation(key, category, title, summary, path, params=(), *, method="GET",
               body_kind=None, note=""):
    return {
        "key": key, "category": category, "title": title, "summary": summary,
        "method": method, "path": path, "parameters": list(params),
        "body_kind": body_kind, "note": note,
    }


_ID = lambda name="id", label="Numeric ID": _param(
    name, label, "integer", required=True, minimum=1, maximum=2_147_483_647)
_LIMIT = lambda default=100, maximum=100: _param(
    "limit", "Maximum rows", "integer", minimum=1, maximum=maximum, default=default)
_PAGE = _param("page", "Page number", "integer", minimum=1, maximum=500, default=1)
_ICAO_AIRCRAFT = lambda name="icao": _param(
    name, "Aircraft ICAO address", required=True, pattern=r"(?i)[0-9a-f]{6}",
    help_text="Six hexadecimal characters.")
_AIRPORT = lambda name="icao", label="Airport ICAO": _param(
    name, label, required=True, pattern=r"(?i)[A-Z0-9]{3,4}")
_COORD_BOUNDS = (
    _param("xmin", "Western longitude", "number", required=True, minimum=-180, maximum=180),
    _param("ymin", "Southern latitude", "number", required=True, minimum=-90, maximum=90),
    _param("xmax", "Eastern longitude", "number", required=True, minimum=-180, maximum=180),
    _param("ymax", "Northern latitude", "number", required=True, minimum=-90, maximum=90),
)

LEGACY_OPERATIONS = (
    _operation("airframe.icao", "Aircraft", "Aircraft by ICAO address",
        "Look up one Airframes database airframe by its ICAO 24-bit address.",
        "/v1/airframes/icao/{icao}", (_ICAO_AIRCRAFT(),)),
    _operation("airframe.tail", "Aircraft", "Aircraft by registration",
        "Look up one Airframes database airframe by registration (tail number).",
        "/v1/airframes/tail/{tail}", (
            _param("tail", "Registration", required=True, pattern=r"[A-Za-z0-9-]{2,16}"),)),
    _operation("airframe.iata", "Aircraft", "Aircraft by IATA type code",
        "Look up one airframe by its IATA aircraft code.",
        "/v1/airframes/iata/{iata}", (
            _param("iata", "IATA aircraft code", required=True, pattern=r"[A-Za-z0-9]{2,4}"),)),
    _operation("airframe.list", "Aircraft", "Search aircraft records",
        "Browse the Airframes aircraft database. A registration filter uses prefix matching.",
        "/v1/airframes", (
            _param("tail", "Registration prefix"),
            _param("airlineId", "Airline database ID", "integer", minimum=1, maximum=2_147_483_647),
            _param("sort", "Sort field", choices=("icao", "-icao", "tail", "-tail", "type", "-type"),
                   default="icao"), _LIMIT(), _PAGE)),
    _operation("flight.recent", "Flights", "Recent flights",
        "Browse the most recent flight records.",
        "/v1/flights", (_LIMIT(100, _MAX_UI_LIMIT),)),
    _operation("flight.active", "Flights", "Active flights",
        "List current flights, optionally filtered by departure or arrival airport.",
        "/v1/flights/active", (
            _param("dep_airport", "Departure airport ICAO", pattern=r"(?i)[A-Z0-9]{4}"),
            _param("arr_airport", "Arrival airport ICAO", pattern=r"(?i)[A-Z0-9]{4}"),)),
    _operation("flight.live", "Flights", "Live aircraft flights",
        "Query the current live flight cache. Add latitude, longitude and radius together for a local area query.",
        "/v1/flights/live", (
            _param("withPosition", "Require a position", "boolean", default="true"),
            _param("limit", "Maximum rows", "integer", minimum=1, maximum=500, default=100),
            _param("lat", "Centre latitude", "number", minimum=-90, maximum=90),
            _param("lon", "Centre longitude", "number", minimum=-180, maximum=180),
            _param("radiusNm", "Radius in nautical miles", "number", minimum=1, maximum=500),
            _param("airport", "Keep flights for airports (up to 4)", help_text="Comma-separated ICAO/IATA codes."),),
        note="Live cache access is subject to the Airframes plan and API quota."),
    _operation("flight.id", "Flights", "Flight by database ID",
        "Look up one flight record by its Airframes database ID.",
        "/v1/flights/{id}", (_ID(),)),
    _operation("flight.messages", "Flights", "Messages for a flight",
        "Browse decoded messages associated with one flight.",
        "/v1/flights/{id}/messages", (
            _ID(), _param("page", "Page number", "integer", minimum=1, maximum=500, default=1),
            _LIMIT(50), _param("sinceHours", "Recent time window (hours)", "integer", minimum=1, maximum=720))),
    _operation("flight.stations", "Flights", "Stations that heard a flight",
        "List stations that contributed observations for a flight.",
        "/v1/flights/{id}/stations", (_ID(),)),
    _operation("flight.events", "Flights", "Events for a flight",
        "Browse detected events for a flight.",
        "/v1/flights/{id}/events", (_ID(),)),
    _operation("flight.positions", "Flights", "Positions for a flight",
        "Browse recent positions for a flight.",
        "/v1/flights/{id}/positions", (
            _ID(), _param("hours", "Recent time window (hours)", "integer", minimum=1, maximum=168, default=24))),
    _operation("flight.box", "Flights", "Flights in a map area",
        "List flights currently inside a geographic bounding box.",
        "/v1/flights/bbox/{xmin},{ymin},{xmax},{ymax}", _COORD_BOUNDS),
    _operation("airframes.flight.active", "Flights", "Active flights with arrival and departure",
        "List active flights enriched with available arrival and departure data.",
        "/v1/airframes/flights/active/arrdep", (),
        note="Availability and response fields depend on the Airframes account plan."),
    _operation("message.list", "Messages", "Search decoded messages",
        "Browse stored civil ACARS and related decoded messages using documented filters.",
        "/v1/messages", (
            _param("since", "Created after (ISO 8601)"),
            _param("until", "Created on or before (ISO 8601)"),
            _param("timeframe", "Relative time window", choices=(
                "last-hour", "last-6-hours", "last-12-hours", "last-day", "last-3-days",
                "last-week", "last-month", "last-3-months")),
            _param("icao", "ICAO address or documented filter pattern"),
            _param("icao_direction", "ICAO endpoint", choices=("either", "from", "to"), default="either"),
            _param("text", "Message text contains"),
            _param("aircraft", "Aircraft filter", choices=("civil",), default="civil"),
            _param("loadsheets", "Loadsheet messages only", "boolean"),
            _param("missions", "Military mission messages only", "boolean"),
            _param("labels", "Message labels (comma-separated)"),
            _param("exclude_labels", "Labels to exclude (comma-separated)"),
            _param("station_ids", "Station IDs (comma-separated)"),
            _param("airframe_ids", "Airframe IDs (comma-separated)"),
            _param("flight_id", "Flight database ID", "integer", minimum=1, maximum=2_147_483_647),
            _param("before_id", "Older than message ID", "integer", minimum=1, maximum=2_147_483_647),
            _param("offset", "Offset", "integer", minimum=0, maximum=100_000),
            _LIMIT(50)), note="Civil aircraft only. Military, mission and load-sheet message filters are not available in this app."),
    _operation("airport.list", "Airports", "Airports",
        "Browse Airframes airport records.",
        "/v1/airports", (_LIMIT(), _PAGE)),
    _operation("airport.icao", "Airports", "Airport by ICAO",
        "Look up one airport by ICAO.",
        "/v1/airports/icao/{icao}", (_AIRPORT(),)),
    _operation("airport.iata", "Airports", "Airport by IATA",
        "Look up one airport by IATA.",
        "/v1/airports/iata/{iata}", (
            _param("iata", "Airport IATA", required=True, pattern=r"(?i)[A-Z0-9]{3}"),)),
    _operation("airport.ident", "Airports", "Airport by ident",
        "Look up one airport by its published ident.",
        "/v1/airports/ident/{ident}", (
            _param("ident", "Airport ident", required=True, pattern=r"[A-Za-z0-9-]{1,16}"),)),
    _operation("airport.type", "Airports", "Airports by type",
        "Browse airports with one published type, such as large_airport.",
        "/v1/airports/type/{type}", (
            _param("type", "Airport type", required=True,
                   pattern=r"[a-z_]{3,40}"),)),
    _operation("airport.box", "Airports", "Airports in a map area",
        "Browse airports inside a geographic bounding box.",
        "/v1/airports/bbox/{xmin},{ymin},{xmax},{ymax}", _COORD_BOUNDS),
    _operation("airport.flights", "Airports", "Flights for an airport",
        "Look up flights associated with an airport ICAO code.",
        "/v1/airports/{icao}/flights", (_AIRPORT(),)),
    _operation("station.list", "Stations", "Visible stations",
        "Browse stations visible through the Airframes API.",
        "/v1/stations", ()),
    _operation("station.id", "Stations", "Station by ID",
        "Look up a station and available coverage data by numeric ID.",
        "/v1/stations/{id}", (_ID(),)),
    _operation("station.ident", "Stations", "Station by ident",
        "Look up a station by its station ident.",
        "/v1/stations/ident/{ident}", (
            _param("ident", "Station ident", required=True, pattern=r"[A-Za-z0-9-]{1,32}"),)),
    _operation("station.counts", "Stations", "Station message counts",
        "Query Airframes station ingestion counts for the last 24 hours.",
        "/v1/stations/counts_24_hours", ()),
    _operation("station.feeds", "Stations", "Per-feed status for a station",
        "Inspect feed modes and recent activity for a station using the Airframes feed gateway.",
        "/v1/stations/{id}/feeds", (_ID(),)),
    _operation("station.coverage", "Stations", "Station reception coverage",
        "View a station's GeoJSON coverage from observed messages.",
        "/v1/stations/{id}/coverage", (
            _ID(), _param("timeFilter", "Coverage window", choices=("1hour", "24hours"), default="24hours"))),
    _operation("airline.list", "Airlines", "Airlines",
        "Browse airline records.",
        "/v1/airlines", (
            _param("sort", "Sort field", choices=("icao", "-icao", "iata", "-iata"), default="icao"),
            _LIMIT(), _PAGE)),
    _operation("airline.icao", "Airlines", "Airline by ICAO",
        "Look up an airline by ICAO designator.",
        "/v1/airlines/icao/{icao}", (
            _param("icao", "Airline ICAO", required=True, pattern=r"(?i)[A-Z0-9]{3}"),)),
    _operation("airline.iata", "Airlines", "Airline by IATA",
        "Look up airlines by IATA designator.",
        "/v1/airlines/iata/{iata}", (
            _param("iata", "Airline IATA", required=True, pattern=r"(?i)[A-Z0-9]{2}"),)),
    _operation("nav.fix-search", "Navigation", "Search fixes and navaids",
        "Search published fixes and navaids. Airframes says this data is not for navigation.",
        "/v1/fixes/search", (
            _param("q", "Ident or name prefix", required=True), _LIMIT(20, 100))),
    _operation("nav.fix-sources", "Navigation", "Fix data sources",
        "Inspect published navigation data source names, licences and counts.",
        "/v1/fixes/sources", ()),
    _operation("nav.fix", "Navigation", "Fix by ident",
        "Look up a published fix or navaid by ident.",
        "/v1/fixes/{ident}", (
            _param("ident", "Fix ident", required=True, pattern=r"[A-Za-z0-9-]{1,32}"),)),
    _operation("nav.airways-area", "Navigation", "Airways in a map area",
        "Browse published airways that cross a map bounding box. Airframes says this data is not for navigation.",
        "/v1/airways", (
            _param("bbox", "xmin,ymin,xmax,ymax", required=True,
                   help_text="Decimal degrees. Use longitude, latitude, longitude, latitude."),
            _LIMIT(100, 500))),
    _operation("nav.airway", "Navigation", "Airway by designation",
        "Look up airway details and published points.",
        "/v1/airways/{designation}", (
            _param("designation", "Airway designation", required=True, pattern=r"[A-Za-z0-9-]{1,32}"),)),
    _operation("route.airport", "Routes", "Great-circle route between airports",
        "Calculate an idealised great-circle route between two airport identifiers.",
        "/v1/airframes/routes", (
            _param("from", "Departure airport ident", required=True, pattern=r"[A-Za-z0-9]{3,4}"),
            _param("to", "Destination airport ident", required=True, pattern=r"[A-Za-z0-9]{3,4}"),
            _param("points", "Interpolation segments", "integer", minimum=1, maximum=256, default=64))),
    _operation("hfdl.ground-stations", "HFDL", "HFDL ground stations",
        "List HFDL ground stations and reported active frequencies.",
        "/v1/hfdl/ground-stations", ()),
    _operation("marine.voyages", "Marine", "Recent AIS voyages",
        "Browse recently observed vessel voyages from Airframes AIS feeds.",
        "/v1/marine/voyages", (_LIMIT(100, 200),)),
    _operation("marine.voyages-active", "Marine", "Active AIS voyages",
        "Browse recently active vessel voyages.",
        "/v1/marine/voyages/active", ()),
    _operation("marine.voyage", "Marine", "AIS voyage by ID",
        "Look up one vessel voyage and its available recent observations.",
        "/v1/marine/voyages/{id}", (_ID(),)),
    _operation("marine.positions", "Marine", "Positions for an AIS voyage",
        "Browse recent vessel position reports.",
        "/v1/marine/voyages/{id}/positions", (
            _ID(), _LIMIT(200, 500))),
    _operation("marine.messages", "Marine", "AIS messages for a voyage",
        "Browse the AIS messages associated with one voyage.",
        "/v1/marine/voyages/{id}/messages", (
            _ID(), _LIMIT(100, 200))),
    _operation("marine.voyage-box", "Marine", "AIS voyages in a map area",
        "Browse vessel voyages whose last position falls inside the bounding box.",
        "/v1/marine/voyages/bbox/{xmin},{ymin},{xmax},{ymax}", _COORD_BOUNDS),
    _operation("marine.vessel", "Marine", "Vessel by MMSI",
        "Look up one Airframes vessel record by its nine-digit MMSI.",
        "/v1/marine/vessels/{mmsi}", (
            _param("mmsi", "MMSI", "integer", required=True,
                   minimum=100_000_000, maximum=999_999_999),)),
    _operation("marine.station-messages", "Marine", "AIS messages for a station",
        "Browse recent AIS messages received by a station UUID.",
        "/v1/marine/stations/{uuid}/messages", (
            _param("uuid", "Station UUID", required=True,
                   pattern=r"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
            _LIMIT(50, 100), _param("days", "Recent days", "integer", minimum=1, maximum=7, default=2))),
)

from .airframes_catalog_generated import (GENERATED_OPERATIONS, SOURCE_COMMIT,
                                         SOURCE_SHA256, SOURCE_URL)

_legacy_routes = {(item["method"].upper(), item["path"]) for item in LEGACY_OPERATIONS}
OPERATIONS = LEGACY_OPERATIONS + tuple(
    item for item in GENERATED_OPERATIONS
    if isinstance(item, dict) and (item["method"].upper(), item["path"]) not in _legacy_routes
)
BY_KEY = {item["key"]: item for item in OPERATIONS}
MAX_PARAM_CHARS = 512
MAX_QUERY_PARAMS = 32


class AirframesCatalogError(ValueError):
    """An invalid or unsafe Airframes catalog request."""


def catalog():
    """Return the UI-safe static operation catalogue; no request is made here."""
    return {
        "source": SOURCE_URL,
        "source_commit": SOURCE_COMMIT,
        "source_sha256": SOURCE_SHA256,
        "upstream_license": "Not identified by the Airframes docs repository license endpoint.",
        "terms_of_service": "https://docs.airframes.io/api/terms",
        "api_version": API_VERSION,
        "read_only": True,
        "response_limit_bytes": MAX_RESPONSE_BYTES,
        "rate_limit_note": "Airframes enforces API plan quotas and per-endpoint limits. Check HTTP 429 Retry-After before trying again.",
        "operations": [dict(item, parameters=[dict(param) for param in item["parameters"]])
                       for item in OPERATIONS],
    }


def _text(value, spec):
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    max_length = min(MAX_PARAM_CHARS * 16 if spec.get("location") == "body" else MAX_PARAM_CHARS,
                     int(spec.get("max_length", MAX_PARAM_CHARS)))
    allowed_controls = "\t\r\n" if spec.get("location") == "body" else ""
    if (not value or len(value) > max_length
            or any(ord(ch) < 32 and ch not in allowed_controls for ch in value)):
        raise AirframesCatalogError(f"Enter a value for {spec['label']} using at most {max_length} characters.")
    pattern = spec.get("pattern")
    if pattern and not re.fullmatch(pattern, value):
        raise AirframesCatalogError(f"Check {spec['label']}.")
    # ICAO addresses are hexadecimal and case-insensitive; normalise path and
    # query values so the documented canonical URLs use uppercase identifiers.
    if spec.get("name") in ("icao", "icao24") and re.fullmatch(r"[0-9A-Fa-f]{6}", value):
        value = value.upper()
    choices = spec.get("choices")
    if choices and value not in choices:
        raise AirframesCatalogError(f"Choose a listed {spec['label']} value.")
    format_name = spec.get("format")
    if format_name == "uuid" and not re.fullmatch(
            r"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value):
        raise AirframesCatalogError(f"Check {spec['label']}.")
    if format_name == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise AirframesCatalogError(f"Enter {spec['label']} as YYYY-MM-DD.")
    if format_name == "date-time" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}T[^\s]{1,32}", value):
        raise AirframesCatalogError(f"Enter {spec['label']} as an ISO 8601 date and time.")
    return value


def _value(value, spec):
    kind = spec["type"]
    if kind in ("text", "textarea"):
        return _text(value, spec)
    if kind == "boolean":
        if isinstance(value, bool):
            normalized = "true" if value else "false"
        elif isinstance(value, str) and value.casefold() in ("true", "false"):
            normalized = value.casefold()
        else:
            raise AirframesCatalogError(f"Choose true or false for {spec['label']}.")
        if spec.get("name") in {"missions", "loadsheets"} and normalized == "true":
            raise AirframesCatalogError(f"{spec['label']} filters are not available in this app.")
        return normalized
    if kind in ("integer", "number"):
        if isinstance(value, bool):
            raise AirframesCatalogError(f"Enter a number for {spec['label']}.")
        raw = str(value).strip()
        if len(raw) > 32 or not (_INTEGER.fullmatch(raw) if kind == "integer" else _NUMERIC.fullmatch(raw)):
            raise AirframesCatalogError(f"Enter a valid {kind} for {spec['label']}.")
        result = int(raw) if kind == "integer" else float(raw)
        if kind == "number" and not math.isfinite(result):
            raise AirframesCatalogError(f"Enter a finite number for {spec['label']}.")
        if "minimum" in spec and result < spec["minimum"] or "maximum" in spec and result > spec["maximum"]:
            raise AirframesCatalogError(f"{spec['label']} must be between {spec.get('minimum')} and {spec.get('maximum')}.")
        return str(result)
    raise AirframesCatalogError("This catalogue parameter has an unsupported type.")


def make_request(operation, params):
    """Validate and build an allowlisted API request from UI values."""
    if not isinstance(operation, str) or operation not in BY_KEY:
        raise AirframesCatalogError("Choose a documented Airframes data query.")
    if not isinstance(params, Mapping) or len(params) > MAX_QUERY_PARAMS:
        raise AirframesCatalogError("Airframes query parameters must be an object with at most 32 fields.")
    spec = BY_KEY[operation]
    allowed = {param["name"]: param for param in spec["parameters"]}
    if set(params) - set(allowed):
        raise AirframesCatalogError("This Airframes query contains an unsupported parameter.")
    values = {}
    for name, parameter in allowed.items():
        raw = params.get(name)
        if raw is None or raw == "":
            if parameter.get("required"):
                raise AirframesCatalogError(f"Enter {parameter['label']}.")
            raw = parameter.get("default")
            if raw is None:
                continue
        values[name] = _value(raw, parameter)
    for name in ("xmin", "ymin", "xmax", "ymax"):
        if name in values:
            values[name] = float(values[name])
    if all(name in values for name in ("xmin", "ymin", "xmax", "ymax")):
        if values["xmin"] >= values["xmax"] or values["ymin"] >= values["ymax"]:
            raise AirframesCatalogError("The eastern and northern bounds must be greater than the western and southern bounds.")
    if operation == "flight.live":
        coordinates = ("lat", "lon", "radiusNm")
        supplied = [key in values for key in coordinates]
        if any(supplied) and not all(supplied):
            raise AirframesCatalogError("For an area search, enter latitude, longitude and radius together.")
        if "airport" in values and len(values["airport"].split(",")) > 4:
            raise AirframesCatalogError("Use at most four airport identifiers.")
    path = spec["path"]
    query = {}
    body = {}
    for param in spec["parameters"]:
        name = param["name"]
        if name not in values:
            continue
        location = param.get("location")
        if location == "body":
            body[name] = values[name]
        elif location == "path" or "{" + name + "}" in path:
            path = path.replace("{" + name + "}", quote(str(values[name]), safe=""))
        else:
            query[name] = values[name]
    if "{" in path or "}" in path:
        raise AirframesCatalogError("Enter all required path fields.")
    url = API_ROOT + path
    if query:
        url += "?" + urlencode(query)
    return {"key": operation, "title": spec["title"], "method": spec["method"],
            "url": url, "params": query, "body": body or None, "note": spec["note"]}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def _read_limited(response):
    length = response.headers.get("Content-Length")
    if length and (not length.isdigit() or int(length) > MAX_RESPONSE_BYTES):
        raise AirframesCatalogError("Airframes returned a response larger than this viewer allows.")
    payload = response.read(MAX_RESPONSE_BYTES + 1)
    if len(payload) > MAX_RESPONSE_BYTES:
        raise AirframesCatalogError("Airframes returned a response larger than this viewer allows.")
    return payload


class AirframesCatalogClient:
    """Query declared read endpoints anonymously or with an optional bearer key."""

    def __init__(self, *, opener=None, timeout=DEFAULT_TIMEOUT):
        self._opener = opener
        self._timeout = max(1, min(MAX_TIMEOUT, float(timeout)))

    def query(self, operation, params, api_key=""):
        if not isinstance(api_key, str) or (api_key.strip() and not 16 <= len(api_key.strip()) <= 4096):
            return {"state": "error", "error_code": "invalid_api_key",
                    "message": "Enter a valid Airframes API key or leave it blank for public access."}
        try:
            request_spec = make_request(operation, params)
        except (AirframesCatalogError, ValueError, TypeError) as error:
            return {"state": "error", "error_code": "invalid_query", "message": str(error)}
        request_body = (json.dumps(request_spec["body"], allow_nan=False).encode("utf-8")
                        if request_spec["body"] is not None else None)
        headers = {
            "Accept": "application/json",
            "User-Agent": "OmniRadar Airframes read-only catalogue",
        }
        if api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"
        if request_body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(request_spec["url"], data=request_body, headers=headers,
                          method=request_spec["method"])
        opener = self._opener or build_opener(_NoRedirect())
        try:
            with opener.open(request, timeout=self._timeout) as response:
                if response.geturl() != request.full_url:
                    return {"state": "error", "error_code": "redirect_refused",
                            "message": "Airframes redirected the data query."}
                if response.headers.get_content_type().casefold() != "application/json":
                    return {"state": "error", "error_code": "invalid_response",
                            "message": "Airframes returned an unexpected response format."}
                payload = json.loads(_read_limited(response).decode("utf-8"))
        except HTTPError as error:
            if error.code == 401:
                return {"state": "error", "error_code": "api_key_required" if not api_key.strip() else "unauthorized",
                        "message": "Airframes requires an API key for this query." if not api_key.strip()
                        else "Airframes did not accept this API key. Check the key and account access."}
            if error.code == 403:
                return {"state": "error", "error_code": "forbidden",
                        "message": "Airframes denied this query for the current account or API key permissions."}
            if error.code == 404:
                return {"state": "error", "error_code": "not_found",
                        "message": "Airframes did not find a record for this query."}
            if error.code == 429:
                retry = error.headers.get("Retry-After", "") if error.headers else ""
                retry_after = (min(3600, max(1, int(retry[:10])))
                               if retry.isdigit() else None)
                retry_text = f" Try again after {retry_after} seconds." if retry_after else " Check the provider's rate limit before retrying."
                result: dict[str, str | int] = {"state": "error", "error_code": "rate_limited",
                          "message": "Airframes rate limit reached." + retry_text}
                if retry_after is not None:
                    result["retry_after"] = retry_after
                return result
            return {"state": "error", "error_code": "http_error",
                    "message": f"Airframes query failed (HTTP {error.code})."}
        except (URLError, TimeoutError, OSError):
            return {"state": "error", "error_code": "unavailable",
                    "message": "Airframes could not be reached. Check the connection and retry."}
        except (UnicodeError, json.JSONDecodeError, AirframesCatalogError, ValueError, TypeError):
            return {"state": "error", "error_code": "invalid_response",
                    "message": "Airframes returned an unreadable response."}
        return {"state": "ready", "operation": request_spec["key"],
                "title": request_spec["title"], "result": payload,
                "note": request_spec["note"]}
