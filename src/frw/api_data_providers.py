"""Small, bounded HTTP clients for public aircraft-data APIs."""
from __future__ import annotations
from collections.abc import Callable, Iterable, Mapping
from email.message import Message
from http.client import HTTPException, HTTPMessage
from pathlib import Path
from typing import Any, IO, TypeGuard

import datetime as dt
import hashlib
import json
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


_FLIGHTAWARE_AIRPORT_PATH = re.compile(
    r"^/(?:aeroapi/)?airports/[A-Za-z0-9-]{2,16}/?$|^/(?:live|resources)/airport/[A-Za-z0-9-]{2,16}/?$"
)


Headers = Message | Mapping[str, str]
Query = Mapping[str, str | float]
RequestJson = Callable[[str, Query, dict[str, str]], tuple[dict[str, Any], Headers]]
AircraftRows = tuple[list[dict[str, Any]], int | None]


def _flightaware_airport_info_url(value: object) -> str | None:
    """Keep a documented airport reference as inert text, never as a link."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > 512 or any(ord(char) < 32 or char.isspace() for char in value):
        return None
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.query or parsed.fragment or not _FLIGHTAWARE_AIRPORT_PATH.fullmatch(parsed.path):
            return None
        if not parsed.scheme and not parsed.netloc:
            return value if value.startswith("/") else None
        if (parsed.scheme.casefold() != "https" or not parsed.hostname
                or parsed.username or parsed.password or parsed.port not in (None, 443)):
            return None
        host = parsed.hostname.casefold()
        if host != "flightaware.com" and not host.endswith(".flightaware.com"):
            return None
        return value
    except ValueError:
        return None


MAX_RETRY_SECONDS = 366 * 86400


class ProviderError(Exception):
    """Sanitised provider failure with retry metadata for the quota scheduler."""

    def __init__(self, message: str, *, retry_after: int | None = None, status: int = 0) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.status = status


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str,
                         headers: HTTPMessage, newurl: str) -> None:
        return None


class ApiDataProviders:
    OPEN_SKY_ROOT = 'https://opensky-network.org/api'
    OPEN_SKY_TOKEN = ('https://auth.opensky-network.org/auth/realms/opensky-network/'
                      'protocol/openid-connect/token')
    FLIGHTAWARE_ROOT = 'https://aeroapi.flightaware.com/aeroapi'
    TIMEOUT_SECONDS = 12
    MAX_RESPONSE_BYTES = 4 * 1024 * 1024
    ALLOWED_HOSTS = frozenset({
        'opensky-network.org', 'auth.opensky-network.org',
        'aeroapi.flightaware.com', 'api.planefinder.net',
    })

    def __init__(self, directory: str | Path | None = None, *, opener: urllib.request.OpenerDirector | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self._opener = opener or urllib.request.build_opener(_NoRedirectHandler())
        self._clock = clock
        self._token_lock = threading.Lock()
        self._token_credentials: tuple[str, bytes] | None = None
        self._token: str | None = None
        self._token_expires_at = 0.0
        self._credential_revision = 0
        self._token_epoch = 0
        from .api_data_allowance import FlightAwareAllowance
        self._flightaware_allowance = FlightAwareAllowance(directory, clock=clock)

    def fetch(self, provider: str, kind: str, *, bounds: str, ident: str,
              credentials: dict[str, Any] | None) -> AircraftRows:
        if provider not in ('opensky', 'flightaware'):
            if provider == 'planefinder':
                from .api_data_planefinder import fetch_planefinder
                return fetch_planefinder(kind=kind, bounds=bounds, ident=ident,
                                         credentials=credentials or {}, request=self._request_json)
            raise ProviderError('Choose a supported aircraft data provider.', status=400)
        if kind not in ('positions', 'flights'):
            raise ProviderError('Choose aircraft positions or flight details.', status=400)
        if provider == 'opensky':
            return self._opensky(kind, bounds, ident, credentials or {})
        return self._flightaware(kind, bounds, ident, credentials or {})

    def forget_credentials(self, provider: str, *, revision: int | None = None) -> None:
        """Discard cached access tokens when a saved credential is replaced or removed."""
        if provider != 'opensky':
            return
        with self._token_lock:
            self._token_epoch += 1
            if revision is not None:
                self._credential_revision = revision
            self._token_credentials = None
            self._token = None
            self._token_expires_at = 0.0

    def _opensky(self, kind: str, bounds: str, ident: str, credentials: dict[str, Any]) -> AircraftRows:
        if kind == 'flights':
            raise ProviderError('OpenSky does not provide this flight-detail lookup.', status=400)
        params: dict[str, str | float] = {}
        if bounds:
            north, south, west, east = _bounds(bounds)
            params.update(lamin=south, lomin=west, lamax=north, lomax=east)
        if ident:
            address = ident.strip().lower()
            if not _is_icao(address):
                raise ProviderError('OpenSky aircraft lookup needs a six-character ICAO address.', status=400)
            params['icao24'] = address
        elif not bounds:
            raise ProviderError('Choose an aircraft or enter a map area for OpenSky.', status=400)
        headers = {'Accept': 'application/json', 'User-Agent': 'OmniRadar/aircraft-data'}
        client_id = credentials.get('client_id', '')
        client_secret = credentials.get('client_secret', '')
        if client_id or client_secret:
            if not client_id or not client_secret:
                raise ProviderError('OpenSky needs both API client ID and client secret.', status=400)
            revision = credentials.get('_credential_revision', 0)
            headers['Authorization'] = 'Bearer ' + self._opensky_token(client_id, client_secret, revision)
        payload, response_headers = self._request_json(self.OPEN_SKY_ROOT + '/states/all', params, headers)
        remaining = _integer_header(response_headers, 'X-Rate-Limit-Remaining')
        if (not isinstance(payload, dict) or 'states' not in payload
                or payload['states'] is not None and not isinstance(payload['states'], list)):
            raise ProviderError('OpenSky returned an unexpected positions response.')
        states = payload['states'] or []
        rows = [_opensky_row(state) for state in states
                if isinstance(state, list)]
        return [row for row in rows if row], remaining

    def _opensky_token(self, client_id: str, client_secret: str, revision: int = 0) -> str:
        key = (client_id, hashlib.sha256(client_secret.encode('utf-8')).digest())
        with self._token_lock:
            if revision != self._credential_revision:
                raise ProviderError('OpenSky credentials changed. Save settings and retry.', status=401)
            if self._token_credentials != key:
                self._token_credentials = key
                self._token = None
                self._token_expires_at = 0.0
            if self._token and self._token_expires_at > self._clock():
                return self._token
            epoch = self._token_epoch
        body = urllib.parse.urlencode({
            'grant_type': 'client_credentials', 'client_id': client_id,
            'client_secret': client_secret,
        }).encode('ascii')
        payload, _ = self._request_json(
            self.OPEN_SKY_TOKEN, {},
            {'Content-Type': 'application/x-www-form-urlencoded',
             'Accept': 'application/json'}, method='POST', body=body)
        token = payload.get('access_token') if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token:
            raise ProviderError('OpenSky did not return an API access token.')
        try:
            lifetime = int(payload.get('expires_in', 1800))
        except (TypeError, ValueError, OverflowError):
            lifetime = 1800
        with self._token_lock:
            if (self._token_epoch != epoch or revision != self._credential_revision
                    or self._token_credentials != key):
                raise ProviderError('OpenSky credentials changed during authentication. Retry with current settings.',
                                    status=401)
            if self._token and self._token_expires_at > self._clock():
                return self._token
            self._token = token
            self._token_expires_at = self._clock() + max(1, min(lifetime - 30, 1800))
            return self._token

    def _flightaware(self, kind: str, bounds: str, ident: str, credentials: dict[str, Any]) -> AircraftRows:
        api_key = credentials.get('api_key', '')
        if not api_key:
            raise ProviderError('FlightAware AeroAPI needs an API key.', status=400)
        if kind == 'flights':
            if not isinstance(ident, str) or not ident.strip():
                raise ProviderError('Enter a callsign or aircraft registration for flight lookup.', status=400)
            ident = ident.strip()
            if not _valid_ident(ident):
                raise ProviderError('Enter a valid callsign or aircraft registration.', status=400)
            path = '/flights/' + urllib.parse.quote(ident, safe='')
            ident_type = 'registration' if _is_registration(ident) else 'designator'
            params = urllib.parse.urlencode({'max_pages': '1', 'ident_type': ident_type})
            url = self.FLIGHTAWARE_ROOT + path + '?' + params
            self._flightaware_allowance.reserve(
                api_key=api_key, named_lookup=True, request=self._request_json)
            payload, response_headers = self._request_json(
                url, {}, {'Accept': 'application/json', 'x-apikey': api_key})
            flights = payload.get('flights') if isinstance(payload, dict) else None
            if not isinstance(flights, list):
                raise ProviderError('FlightAware returned an unexpected flight response.')
            wanted = ident.casefold()
            rows = [row for row in _flightaware_rows(flights) if wanted in (
                str(row.get('callsign', '')).casefold(),
                str(row.get('ident_icao', '')).casefold(),
                str(row.get('ident_iata', '')).casefold(),
                str(row.get('flight_number', '')).casefold(),
                str(row.get('registration', '')).casefold())]
            return rows, None
        if not bounds:
            raise ProviderError('Enter a map area before requesting FlightAware data.', status=400)
        north, south, west, east = _bounds(bounds)
        # AeroAPI search accepts a bounding-box query, with south/west first.
        query = f'-latlong "{south:g} {west:g} {north:g} {east:g}"'
        params = urllib.parse.urlencode({'query': query, 'max_pages': '1'})
        self._flightaware_allowance.reserve(
            api_key=api_key, named_lookup=False, request=self._request_json)
        payload, _response_headers = self._request_json(
            self.FLIGHTAWARE_ROOT + '/flights/search?' + params, {},
            {'Accept': 'application/json', 'x-apikey': api_key})
        flights = payload.get('flights') if isinstance(payload, dict) else None
        if not isinstance(flights, list):
            raise ProviderError('FlightAware returned an unexpected positions response.')
        return _flightaware_rows(flights), None

    def _request_json(self, url: str, params: Query, headers: dict[str, str], *, method: str = 'GET',
                      body: bytes | None = None) -> tuple[dict[str, Any], Headers]:
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != 'https' or parsed.hostname not in self.ALLOWED_HOSTS
                or parsed.username or parsed.password or parsed.port not in (None, 443)):
            raise ProviderError('The provider request URL is not allowed.', status=400)
        if params:
            url += '?' + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self.TIMEOUT_SECONDS) as response:
                status = getattr(response, 'status', 200)
                if status < 200 or status >= 300:
                    raise ProviderError('The provider returned an unexpected response.', status=status)
                data = response.read(self.MAX_RESPONSE_BYTES + 1)
                if len(data) > self.MAX_RESPONSE_BYTES:
                    raise ProviderError('The provider response exceeded the size limit.')
                try:
                    payload = json.loads(data.decode('utf-8'))
                except (UnicodeError, ValueError, RecursionError):
                    raise ProviderError('The provider returned invalid JSON.') from None
                if not isinstance(payload, dict):
                    raise ProviderError('The provider returned an unexpected response.')
                return payload, response.headers
        except urllib.error.HTTPError as error:
            retry = _retry_after(error.headers.get('Retry-After')) if error.headers else None
            if error.code == 429 and retry is None and error.headers:
                retry = _retry_after(error.headers.get('X-Rate-Limit-Retry-After-Seconds'))
            raise ProviderError(_safe_http_message(error.code, error.headers),
                                retry_after=retry, status=error.code) from None
        except ProviderError:
            raise
        except (HTTPException, OSError):
            raise ProviderError('The provider could not be reached. Please try again later.') from None


def _bounds(value: str) -> tuple[float, float, float, float]:
    try:
        parts = [float(part.strip()) for part in value.split(',')]
        north, south, west, east = parts
    except (AttributeError, ValueError, TypeError, OverflowError):
        raise ProviderError('Enter map bounds as north,south,west,east.', status=400) from None
    if (not all(math.isfinite(part) for part in parts) or not -90 <= south < north <= 90
            or not -180 <= west < east <= 180):
        raise ProviderError('Enter valid map bounds.', status=400)
    return north, south, west, east


def _opensky_row(state: list[Any]) -> dict[str, Any] | None:
    if len(state) < 11:
        return None
    address = state[0] if _is_icao(state[0]) else None
    callsign = state[1].strip()[:16] if isinstance(state[1], str) and state[1].strip() else None
    row: dict[str, Any] = {'icao': address, 'callsign': callsign}
    country = state[2].strip()[:80] if isinstance(state[2], str) and state[2].strip() else None
    if country:
        row['origin_country'] = country
    latitude, longitude = state[6], state[5]
    if _finite(latitude, -90, 90) and _finite(longitude, -180, 180):
        row['latitude'], row['longitude'] = latitude, longitude
    altitude = state[7]
    if _finite(altitude, -1000, 100000):
        row['altitude'] = round(altitude * 3.280839895)
        row['baro_altitude_ft'] = row['altitude']
    geometric_altitude = state[13] if len(state) > 13 else None
    if _finite(geometric_altitude, -1000, 100000):
        row['geo_altitude_ft'] = round(geometric_altitude * 3.280839895)
    speed = state[9]
    if _finite(speed, 0, 1500):
        row['groundspeed'] = round(speed * 1.943844492)
        row['velocity_mps'] = speed
    track = state[10]
    if _finite(track, 0, 360):
        row['track'] = track
        row['true_track'] = track
    vertical_rate = state[11] if len(state) > 11 else None
    if _finite(vertical_rate, -100, 100):
        row['vertical_rate_mps'] = vertical_rate
        row['vertical_rate'] = round(vertical_rate * 196.850394)
    if len(state) > 8 and isinstance(state[8], bool):
        row['on_ground'] = state[8]
    squawk = state[14] if len(state) > 14 else None
    if isinstance(squawk, str) and re.fullmatch(r'[0-7]{4}', squawk):
        row['squawk'] = squawk
    if len(state) > 15 and isinstance(state[15], bool):
        row['spi'] = state[15]
    position_source = state[16] if len(state) > 16 else None
    if isinstance(position_source, int) and not isinstance(position_source, bool) and 0 <= position_source <= 10:
        row['position_source'] = position_source
        source_labels = {0: 'ADS-B', 1: 'ASTERIX', 2: 'MLAT', 3: 'FLARM'}
        if position_source in source_labels:
            row['position_source_name'] = source_labels[position_source]
    category = state[17] if len(state) > 17 else None
    if isinstance(category, int) and not isinstance(category, bool) and 0 <= category <= 20:
        row['category'] = category
        category_labels = {
            0: 'No information', 1: 'No ADS-B information', 2: 'Light', 3: 'Small',
            4: 'Large', 5: 'High vortex large', 6: 'Heavy', 7: 'High performance',
            8: 'Rotorcraft', 9: 'Glider or sailplane', 10: 'Lighter than air',
            11: 'Parachutist', 12: 'Ultralight or hang glider', 14: 'Unmanned aircraft',
            15: 'Space or transatmospheric vehicle', 16: 'Surface emergency vehicle',
            17: 'Surface service vehicle', 18: 'Point obstacle', 19: 'Cluster obstacle',
            20: 'Line obstacle',
        }
        if category in category_labels:
            row['category_name'] = category_labels[category]
    sensors = state[12] if len(state) > 12 else None
    if isinstance(sensors, list):
        ids = [sensor for sensor in sensors if isinstance(sensor, int)
               and not isinstance(sensor, bool) and 0 <= sensor <= 2_147_483_647][:32]
        if ids:
            row['sensors'] = ids
    # OpenSky defines time_position as the timestamp of the position report.
    # last_contact and the response timestamp do not identify when the
    # latitude/longitude observation itself was made.
    stamp = state[3]
    if _finite(stamp, 0, 4_102_444_800):
        row['timestamp'] = stamp
        row['time_position'] = stamp
    last_contact = state[4]
    if _finite(last_contact, 0, 4_102_444_800):
        row['last_contact'] = last_contact
    return row if address or row.get('latitude') is not None or callsign else None


def _flightaware_rows(flights: list[object]) -> list[dict[str, Any]]:
    return [row for flight in flights if isinstance(flight, dict) and (row := _flightaware_row(flight))]


def _flightaware_row(flight: dict[str, Any]) -> dict[str, Any] | None:
    row: dict[str, Any] = {}
    ident = flight.get('ident')
    # Callsigns are flight idents. The FAA flight id is provider metadata, not
    # an ICAO aircraft address.
    if isinstance(ident, str) and ident.strip():
        row['callsign'] = ident.strip()[:32]
    for key in ('ident_icao', 'ident_iata'):
        value = flight.get(key)
        if isinstance(value, str) and value.strip():
            row[key] = value.strip()[:32]
    for key, limit in (('fa_flight_id', 80), ('ident_prefix', 16), ('flight_number', 24),
                       ('atc_ident', 32), ('inbound_fa_flight_id', 80),
                       ('operator', 80), ('operator_icao', 8), ('operator_iata', 8),
                       ('aircraft_type', 16), ('type', 32), ('status', 64), ('route', 400),
                       ('baggage_claim', 32), ('gate_origin', 32), ('gate_destination', 32),
                       ('terminal_origin', 32), ('terminal_destination', 32),
                       ('actual_runway_off', 16), ('actual_runway_on', 16),
                       ('altitude_change', 16),
                       ('predicted_out_source', 32), ('predicted_off_source', 32),
                       ('predicted_on_source', 32), ('predicted_in_source', 32)):
        value = flight.get(key)
        if isinstance(value, str) and value.strip():
            row[key] = value.strip()[:limit]
    for key in ('codeshares', 'codeshares_iata'):
        values = flight.get(key)
        if isinstance(values, list):
            clean_values = [value.strip()[:32] for value in values
                            if isinstance(value, str) and value.strip()][:20]
            if clean_values:
                row[key] = clean_values
    for key in ('blocked', 'diverted', 'cancelled', 'position_only',
                'foresight_predictions_available'):
        value = flight.get(key)
        if isinstance(value, bool):
            row[key] = value
    for key, lower, upper in (('departure_delay', -86400, 604800),
                              ('arrival_delay', -86400, 604800),
                              ('progress_percent', 0, 100), ('filed_airspeed', 0, 2000),
                              ('route_distance', 0, 50000), ('filed_altitude', 0, 1000),
                              ('filed_ete', 0, 172800), ('seats_cabin_business', 0, 2000),
                              ('seats_cabin_coach', 0, 2000), ('seats_cabin_first', 0, 2000)):
        value = flight.get(key)
        if _finite(value, lower, upper):
            normalized_key = {
                'departure_delay': 'departure_delay_seconds',
                'arrival_delay': 'arrival_delay_seconds',
                'filed_airspeed': 'filed_airspeed_knots',
                'route_distance': 'route_distance_miles',
                'filed_altitude': 'filed_altitude_ft',
                'filed_ete': 'filed_ete_seconds',
            }.get(key, key)
            row[normalized_key] = value * 100 if key == 'filed_altitude' else value
    registration = flight.get('registration')
    if isinstance(registration, str) and registration.strip():
        row['registration'] = registration.strip()[:16]
    for key in ('origin', 'destination'):
        airport = flight.get(key)
        if isinstance(airport, dict):
            for field in ('code', 'code_icao', 'code_iata', 'code_lid', 'name', 'city', 'timezone'):
                value = airport.get(field)
                if isinstance(value, str) and value.strip():
                    row[f'{key}_{field}'] = value.strip()[:80]
            airport_info_url = _flightaware_airport_info_url(airport.get('airport_info_url'))
            if airport_info_url:
                row[f'{key}_airport_info_url'] = airport_info_url
            value = airport.get('code') or airport.get('code_icao') or airport.get('code_iata')
            if isinstance(value, str) and value.strip():
                row[key] = value.strip()[:16]
    # Preserve the airport gate and runway events independently.
    for source in ('first_position_time', 'predicted_out', 'predicted_off', 'predicted_on',
                   'predicted_in', 'scheduled_out', 'estimated_out', 'actual_out', 'scheduled_off',
                   'estimated_off', 'actual_off', 'scheduled_on', 'estimated_on',
                   'actual_on', 'scheduled_in', 'estimated_in', 'actual_in'):
        value = flight.get(source)
        if isinstance(value, str) and _parse_time(value) is not None:
            row[source] = value[:40]
    prediction_sources = ('predicted_out_source', 'predicted_off_source',
                          'predicted_on_source', 'predicted_in_source')
    for source in prediction_sources:
        value = flight.get(source)
        if isinstance(value, str) and value.strip():
            row[source] = value.strip()[:32]
    for source, target in (('scheduled_out', 'departure_time'), ('scheduled_in', 'arrival_time')):
        if source in row:
            row[target] = row[source]
    for source in ('waypoints',):
        points = flight.get(source)
        if isinstance(points, list):
            clean_points = []
            pairs: Iterable[tuple[object, object]]
            if points and all(isinstance(point, (int, float)) and not isinstance(point, bool)
                              for point in points):
                pairs = zip(points[0:200:2], points[1:200:2], strict=False)
            else:
                pairs = ((point[0], point[1]) for point in points[:100]
                         if isinstance(point, (list, tuple)) and len(point) >= 2)
            for latitude, longitude in pairs:
                if (_finite(latitude, -90, 90) and _finite(longitude, -180, 180)):
                    clean_points.append(f'{latitude:.5f},{longitude:.5f}')
            if clean_points:
                row[source] = '; '.join(clean_points)
                flat_coordinates = points and all(
                    isinstance(point, (int, float)) and not isinstance(point, bool) for point in points)
                row['waypoints_count'] = (len(points) + 1) // 2 if flat_coordinates else len(points)
    bounds = flight.get('bounding_box')
    if (isinstance(bounds, list) and len(bounds) == 4
            and all(_finite(value, -180, 180) for value in bounds)):
        row['bounding_box'] = ', '.join(f'{value:.5f}' for value in bounds)
    position = flight.get('last_position')
    if isinstance(position, dict):
        latitude, longitude = position.get('latitude'), position.get('longitude')
        if _finite(latitude, -90, 90) and _finite(longitude, -180, 180):
            row['latitude'], row['longitude'] = latitude, longitude
        altitude = position.get('altitude')
        if _finite(altitude, -1000, 1000):
            row['altitude'] = round(altitude * 100)
        speed = position.get('groundspeed')
        if _finite(speed, 0, 2000):
            row['groundspeed'] = speed
        track = position.get('heading')
        if _finite(track, 0, 360):
            row['track'] = track
        stamp = _parse_time(position.get('timestamp'))
        if stamp is not None:
            row['timestamp'] = stamp
        update_type = position.get('update_type')
        if isinstance(update_type, str) and update_type.strip():
            row['position_source'] = update_type.strip()[:32]
        altitude_change = position.get('altitude_change')
        if isinstance(altitude_change, str) and altitude_change.strip():
            row['altitude_change'] = altitude_change.strip()[:16]
    # AeroAPI search does not identify an ICAO address. Never infer one from
    # ident, registration or fa_flight_id.
    return row or None


def _is_icao(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and len(value) == 6 and all(char in '0123456789abcdefABCDEF' for char in value)


def _valid_ident(value: str) -> bool:
    return len(value) <= 16 and all(char.isalnum() or char in '-*' for char in value)


def _is_registration(value: str) -> bool:
    return ('-' in value and len(value) >= 5
            or (value.startswith('N') and len(value) >= 4
                and value[1:2].isdigit() and value[1:].isalnum()))


def _finite(value: object, lower: float, upper: float) -> TypeGuard[int | float]:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and lower <= value <= upper and math.isfinite(value))


def _parse_time(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _integer_header(headers: Headers, name: str) -> int | None:
    try:
        value = headers.get(name)
        return max(0, int(value)) if value is not None else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def _retry_after(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return max(0, min(MAX_RETRY_SECONDS, int(value)))
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = dt.datetime.strptime(value, '%a, %d %b %Y %H:%M:%S GMT')
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
            return max(0, min(MAX_RETRY_SECONDS, int((parsed - dt.datetime.now(dt.timezone.utc)).total_seconds())))
        except (TypeError, ValueError, OverflowError):
            return None


def _safe_http_message(status: int, headers: Headers | None) -> str:
    if status == 429:
        retry = _retry_after(headers.get('Retry-After')) if headers else None
        if retry is not None:
            return f'The provider rate limit was reached. Try again in {retry} seconds.'
        return 'The provider rate limit was reached.'
    if status in (401, 403):
        return 'The provider rejected the API credentials or account access.'
    if status == 400:
        return 'The provider rejected the aircraft data query.'
    return f'The provider returned an error ({status}).'
