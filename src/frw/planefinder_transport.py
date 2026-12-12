"""Write-only HTTPS transport for current local Plane Finder observations.

This deliberately identifies FlightRadar24 as the sender. It does not implement
Plane Finder's streaming protocol, registration flow, API reads, redirects or
client-control messages.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import gzip
import json
import math
import platform
import re
import ssl
import sys
import time
from .planefinder_registration import check_existing_code
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener

from . import __version__


ENDPOINT = 'https://pfclient-upload.planefinder.net/ng-client/share.php'
TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 1_048_576
MAX_REQUEST_BYTES = 512_000
MAX_ROWS = 100
MAX_OBSERVATION_AGE = 30
MAX_RETRY_AFTER_SECONDS = float(sys.maxsize)
_ICAO = re.compile(r'^[0-9A-F]{6}$')
_DATA_FORMAT = {'beast-tcp': 1, 'beast-serial': 1, 'avr-tcp': 4}

# Conservative, direct field mappings only. In particular, ground track is not
# relabelled as heading and derived values are not manufactured.
_FIELDS = (
    ('callsign', 'callsign', 'text'),
    ('latitude', 'lat', 'latitude'),
    ('longitude', 'lon', 'longitude'),
    ('altitude_baro', 'altitude', 'altitude'),
    ('groundspeed', 'speed', 'speed'),
    ('heading', 'heading', 'heading'),
    ('baro_vertical_rate', 'vert_rate', 'vertical_rate'),
    ('squawk', 'squawk', 'text'),
    ('category', 'category', 'text'),
    ('on_ground', 'is_on_ground', 'boolean'),
    ('altitude_gnss', 'geometric_altitude', 'altitude'),
    ('nac_p', 'nac_p', 'integer'),
    ('nac_v', 'nac_v', 'integer'),
    ('sil', 'sil', 'integer'),
    ('sda', 'sda', 'integer'),
    ('gva', 'gva', 'integer'),
)


@dataclass(frozen=True)
class UploadResult:
    status_code: int
    accepted: bool
    sent_count: int
    metadata: list[dict] | None = None
    retry_after: float | None = None


class PlaneFinderTransportError(RuntimeError):
    """An HTTP or response error, without including private response contents."""

    def __init__(self, message: str, *, status_code: int | None = None,
                 retry_after: float | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class _RejectRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _default_opener():
    return build_opener(
        HTTPSHandler(context=ssl.create_default_context()),
        _RejectRedirectHandler(),
    )


def _finite_number(value, *, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    if low is not None and value < low or high is not None and value > high:
        return None
    return value


def _wire_value(value, kind):
    if kind == 'boolean':
        return value if type(value) is bool else None
    if kind == 'text':
        if not isinstance(value, str):
            return None
        clean = ''.join(ch for ch in value.strip() if ch.isprintable())[:64]
        return clean or None
    ranges = {
        'latitude': (-90, 90),
        'longitude': (-180, 180),
        'altitude': (-2000, 100000),
        'speed': (0, 2000),
        'heading': (0, 360),
        'vertical_rate': (-20000, 20000),
    }
    low, high = ranges.get(kind, (None, None))
    number = _finite_number(value, low=low, high=high)
    if number is None:
        return None
    if kind == 'integer':
        if int(number) != number or not 0 <= number <= 255:
            return None
        return int(number)
    return number


def _row_fields(observation, now):
    ages = observation.get('field_ages')
    result = {}
    for source, target, kind in _FIELDS:
        if source not in observation or not isinstance(ages, dict) or source not in ages:
            continue
        age = _finite_number(ages[source], low=0)
        timestamp = _finite_number(observation.get('timestamp'))
        if age is None or timestamp is None or age + max(0.0, now - timestamp) > MAX_OBSERVATION_AGE:
            continue
        value = _wire_value(observation[source], kind)
        if value is not None:
            result[target] = value
    if ('lat' in result) != ('lon' in result):
        result.pop('lat', None)
        result.pop('lon', None)
    if 'speed' in result:
        result['speed_type'] = 1  # PFC.SpeedType.GROUND_SPEED
    if 'vert_rate' in result:
        result['vert_rate_geometric'] = False
    timestamp = _finite_number(observation.get('timestamp'))
    if timestamp is not None and result:
        result['last_seen_time'] = int(timestamp)
        if 'lat' in result and 'lon' in result:
            position_age = max(float(ages['latitude']), float(ages['longitude']))
            result['pos_update_time'] = int(timestamp - position_age)
    return result


def _metadata_records(value, allowed_icao):
    """Decode only the response fields the native client maps to aircraft."""
    if not isinstance(value, dict):
        return None
    records = []
    for icao, values in list(value.items())[:MAX_ROWS]:
        if not isinstance(icao, str):
            continue
        icao = icao.upper()
        if not _ICAO.fullmatch(icao) or icao not in allowed_icao or not isinstance(values, list):
            continue
        fields = ['', '', '', '']
        valid = True
        for index, item in enumerate(values[:4]):
            if item is None:
                continue
            if not isinstance(item, str):
                valid = False
                break
            clean = ''.join(ch for ch in item.strip() if ch.isprintable())[:128]
            fields[index] = clean
        if not valid or not any(fields):
            continue
        records.append({
            'icao': icao,
            'reg': fields[0],
            'flight_number': fields[1],
            'route': fields[2],
            'type': fields[3],
        })
    return records


def _retry_after(headers, now=None):
    if headers is None:
        return None
    raw = headers.get('Retry-After')
    if raw is None:
        return None
    if isinstance(raw, str) and raw.isascii() and raw.isdigit():
        seconds = float(min(int(raw), int(MAX_RETRY_AFTER_SECONDS)))
    else:
        try:
            when = parsedate_to_datetime(raw)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            seconds = when.timestamp() - (time.time() if now is None else now)
        except (TypeError, ValueError, OverflowError):
            return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return min(seconds, MAX_RETRY_AFTER_SECONDS)


class PlaneFinderTransport:
    """Send bounded batches of current local observations over verified HTTPS."""

    def __init__(self, share_code, *, opener=None, clock=time.time):
        if not isinstance(share_code, str) or not share_code.strip():
            raise ValueError('A receiver share code is required.')
        self._share_code = share_code.strip()
        self._opener = opener or _default_opener()
        self._clock = clock
        self._started_at = int(clock())

    def confirm_station(self, location):
        return check_existing_code(self._share_code, *location, opener=self._opener)

    def submit_observations(self, observations, *, receiver_location, receiver_format):
        if not isinstance(observations, list):
            raise ValueError('Observations must be a list.')
        if (not isinstance(receiver_location, (tuple, list)) or len(receiver_location) < 2):
            raise ValueError('A valid receiver location is required.')
        lat = _finite_number(receiver_location[0], low=-90, high=90)
        lon = _finite_number(receiver_location[1], low=-180, high=180)
        if lat is None or lon is None:
            raise ValueError('A valid receiver location is required.')
        if not isinstance(receiver_format, str) or not receiver_format or len(receiver_format) > 32:
            raise ValueError('A valid receiver format is required.')

        now = self._clock()
        aircraft = {}
        for observation in observations[:MAX_ROWS]:
            if not isinstance(observation, dict):
                continue
            address = observation.get('icao')
            if not isinstance(address, str):
                continue
            address = address.strip().upper()
            if not _ICAO.fullmatch(address):
                continue
            timestamp = _finite_number(observation.get('timestamp'))
            if timestamp is None or not now - MAX_OBSERVATION_AGE <= timestamp <= now + 5:
                continue
            row = _row_fields(observation, now)
            if row:
                aircraft[address] = row
        if not aircraft:
            return UploadResult(status_code=0, accepted=True, sent_count=0, metadata=[])

        metadata = {
            'sharecode': self._share_code,
            'client_version': f'FlightRadar24 Windows {__version__}',
            'client_architecture': platform.machine().lower()[:32] or 'unknown',
            'start_time': self._started_at,
            'lat': lat,
            'lon': lon,
            'utc_ts': int(now),
        }
        data_format = _DATA_FORMAT.get(receiver_format)
        if data_format is not None:
            metadata['data_format'] = data_format
        body = json.dumps(
            {'aircraft_list': aircraft, 'metadata': metadata},
            ensure_ascii=False, separators=(',', ':'), allow_nan=False,
        ).encode('utf-8')
        if len(body) > MAX_REQUEST_BYTES:
            raise ValueError('Plane Finder upload batch exceeds the size limit.')
        wire_body = gzip.compress(body, mtime=0)
        request = Request(
            ENDPOINT, data=wire_body, method='POST',
            headers={
                'Accept': 'application/json',
                'Content-Type': 'text/json',
                'Content-Encoding': 'gzip',
                'User-Agent': f'FlightRadar24-Windows/{__version__} (independent ADS-B data sharer)',
            },
        )
        try:
            with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                status = response.getcode()
                headers = response.headers
                payload = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as error:
            status = error.code
            headers = error.headers
            error.close()
            if status == 429:
                return UploadResult(status, False, 0, retry_after=_retry_after(headers, now))
            if 300 <= status < 500:
                return UploadResult(status, False, 0, retry_after=_retry_after(headers, now))
            raise PlaneFinderTransportError(
                'Plane Finder upload returned an unsuccessful HTTP status.',
                status_code=status, retry_after=_retry_after(headers, now),
            ) from None
        if status == 429:
            return UploadResult(status, False, 0, retry_after=_retry_after(headers, now))
        if 300 <= status < 500:
            return UploadResult(status, False, 0, retry_after=_retry_after(headers, now))
        if not 200 <= status < 300:
            raise PlaneFinderTransportError(
                'Plane Finder upload returned an unsuccessful HTTP status.',
                status_code=status, retry_after=_retry_after(headers, now),
            )
        if len(payload) > MAX_RESPONSE_BYTES:
            raise PlaneFinderTransportError('Plane Finder upload response exceeded the size limit.', status_code=status)
        try:
            decoded = json.loads(payload.decode('utf-8'))
        except (UnicodeError, ValueError, RecursionError):
            raise PlaneFinderTransportError('Plane Finder upload returned an invalid response.', status_code=status) from None
        if not isinstance(decoded, dict) or decoded.get('success') is not True:
            return UploadResult(status, False, 0, retry_after=_retry_after(headers, now))
        payload_object = decoded.get('payload')
        received = payload_object.get('aircraft_metadata') if isinstance(payload_object, dict) else None
        return UploadResult(
            status_code=status,
            accepted=True,
            sent_count=len(aircraft),
            metadata=_metadata_records(received, set(aircraft)) or [],
        )
