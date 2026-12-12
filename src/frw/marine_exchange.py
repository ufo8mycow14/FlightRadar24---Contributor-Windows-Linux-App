"""Opt-in marine data adapters. No receiver data is sent on discovery or login."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
from http.client import HTTPException
import ipaddress
import json
import math
import os
from pathlib import Path
import queue
import re
import socket
import tempfile
import threading
import time
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .api_data_providers import _NoRedirectHandler
from .ais_messages import BEACONS, NAVIGATION, turn_rate
from .config import ConfigError, protect
from .fr24_api import validate_api_settings


PARTNERS = {
    'AISHub': 'Request a station assignment. API access depends on qualifying coverage, not simply registering.',
    'VesselFinder': 'Request an AIS partnership. Premium website access is not an API key.',
    'MyShipTracking': 'Confirm a station agreement and assigned feed destination first.',
    'MarineTraffic': 'Use the assigned station destination. A contributor return stream is not a REST API key.',
    'ShipXplorer': 'Choose NMEA over UDP during coverage registration.',
    'PocketMariner / Boat Beacon': 'Confirm the UDP destination or request a dedicated station port. A web view is not API access.',
    'FleetMon': 'Legacy service. Confirm current arrangements with Kpler.',
    'aprs.fi': 'The published AIS upload requires an account, not raw UDP. Leave disabled unless assigned a compatible UDP relay.',
    'Shiptracker.live': 'No verified self-service receiver contract.',
    'CruiseMapper': 'No verified self-service receiver contract.',
    'VesselsValue': 'Commercial data service. No verified self-service receiver contract.',
    'Spire Maritime': 'Confirm current arrangements with Kpler.',
    'Kpler': 'Contact the partner network for station provisioning.',
}
DEFAULTS: dict[str, Any] = {'destinations': {}, 'bounds': '', 'mmsi': '', 'imo': '', 'max_age_minutes': 10,
                            'interval_seconds': 300,
                            'automatic': False, 'voyage': True, 'api_key': ''}
MAX_RESPONSE = 4 * 1024 * 1024
MAX_TRACKS = 2000


def _address(host: str) -> str:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if (not re.fullmatch(r'(?=.{4,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', host)
                or host.endswith(('.local', '.localhost', '.internal', '.invalid'))):
            raise ConfigError('Enter only the assigned public receiver host or IP address.') from None
        return host
    if not address.is_global or address.is_multicast or address.is_reserved or '%' in host:
        raise ConfigError('Marine partners must use a public unicast address.')
    return str(address)


def _validated(settings: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(settings, dict) or set(settings) != set(DEFAULTS):
        raise ConfigError('Unknown marine setting.')
    if any(type(settings[key]) is not bool for key in ('automatic', 'voyage')):
        raise ConfigError('Select a valid marine request mode.')
    interval = settings['interval_seconds']
    if type(interval) is not int or not 60 <= interval <= 86400:
        raise ConfigError('Use an AISHub interval between 60 and 86,400 seconds.')
    key = settings['api_key']
    if not isinstance(key, str) or not re.fullmatch(r'[!-~]{0,512}', key):
        raise ConfigError('Enter a valid AISHub API key without spaces.')
    settings['bounds'] = validate_api_settings({'bounds': settings['bounds']})['bounds']
    if not isinstance(settings['mmsi'], str) or not re.fullmatch(r'(?:[0-9]{9}(?:,[0-9]{9}){0,19})?', settings['mmsi']):
        raise ConfigError('Use up to 20 comma-separated nine-digit MMSIs.')
    if not isinstance(settings['imo'], str) or not re.fullmatch(r'(?:[1-9][0-9]{6}(?:,[1-9][0-9]{6}){0,19})?', settings['imo']):
        raise ConfigError('Use up to 20 comma-separated seven-digit IMO numbers.')
    age = settings['max_age_minutes']
    if type(age) is not int or not 1 <= age <= 10:
        raise ConfigError('Choose a maximum position age of 1 to 10 minutes.')
    if settings['automatic'] and not (key and (settings['bounds'] or settings['mmsi'] or settings['imo'])):
        raise ConfigError('AISHub requires a key and geographical bounds or a vessel list.')
    targets = settings['destinations']
    if not isinstance(targets, dict) or set(targets) - PARTNERS.keys():
        raise ConfigError('Choose a supported partner label.')
    endpoints: set[tuple[str, int]] = set()
    for target in targets.values():
        if (not isinstance(target, dict) or set(target) != {'host', 'port', 'source', 'enabled'}
                or type(target['enabled']) is not bool or not isinstance(target['host'], str)
                or type(target['port']) is not int or not 1024 <= target['port'] <= 65535
                or not isinstance(target['source'], str) or not re.fullmatch(r'[a-fA-F0-9-]{8,64}', target['source'])):
            raise ConfigError('Select a serial AIS source, assigned host and UDP port (1024–65535).')
        target['host'] = _address(target['host'].strip().lower())
        endpoint = target['host'], target['port']
        if endpoint in endpoints:
            raise ConfigError('Use a partner destination only once.')
        endpoints.add(endpoint)
    return settings


def _send(host: str, port: int, lines: tuple[str, ...]) -> None:
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)
    if not addresses:
        raise OSError('Partner did not resolve.')
    for address in addresses:
        _address(str(address[4][0]))
    family, _, _, _, endpoint = addresses[0]
    with socket.socket(family, socket.SOCK_DGRAM) as transport:
        transport.settimeout(1)
        for line in lines:
            transport.sendto((line + '\r\n').encode('ascii'), endpoint)


def _utc(value: str) -> datetime:
    return datetime.strptime(value, '%Y-%m-%d %H:%M:%S GMT').replace(tzinfo=timezone.utc)


def _saved_time(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not 0 <= value < 253402300800:
        raise ValueError('Invalid marine request timestamp.')
    return float(value)


def _whole(value: object, lower: int, upper: int) -> int | None:
    if isinstance(value, str) and re.fullmatch(r'-?[0-9]{1,10}', value):
        value = int(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return value if type(value) is int and lower <= value <= upper else None


def _measurement(value: object) -> float | None:
    if isinstance(value, str) and re.fullmatch(r'-?[0-9]{1,5}(?:\.[0-9]{1,12})?', value):
        return float(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and -100000 < value < 100000:
        return float(value)
    return None


def _position(record: dict[str, Any], now: float, voyage: bool, max_age_minutes: int = 10) -> dict[str, Any] | None:
    try:
        identity = str(record['MMSI']).zfill(9)
        latitude = _measurement(record['LATITUDE'])
        longitude = _measurement(record['LONGITUDE'])
        observed = _utc(record['TIME']).timestamp()
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return None
    if (latitude is None or longitude is None or not re.fullmatch(r'[0-9]{9}', identity)
            or not int(identity) or not -90 <= latitude <= 90
            or not -180 <= longitude <= 180 or not 0 <= now - observed <= max_age_minutes * 60):
        return None
    result: dict[str, Any] = {'mmsi': identity, 'data_source': 'AISHub', 'latitude': latitude,
                              'longitude': longitude, 'position_received_at': observed,
                              'last_seen': observed, 'position_current': True}
    if identity[:3] in BEACONS:
        result['emergency'] = BEACONS[identity[:3]]
    for name, field, upper in (('SOG', 'speed_over_ground_knots', 102.3), ('COG', 'course_over_ground_deg', 360)):
        reading = _measurement(record.get(name))
        if reading is not None and 0 <= reading < upper:
            result[field] = reading
    accuracy = _whole(record.get('PAC'), 0, 1)
    if accuracy is not None:
        result['position_accuracy'] = bool(accuracy)
    turn = _whole(record.get('ROT'), -126, 126)
    if turn is not None:
        result['rate_of_turn_deg_per_min'] = turn_rate(turn)
    heading = _whole(record.get('HEADING'), 0, 359)
    if heading is not None:
        result['heading_deg'] = heading
    status = _whole(record.get('NAVSTAT'), 0, 15)
    if status is not None:
        result.update(navigation_status=status, navigation_status_name=NAVIGATION[status])
    if voyage:
        for name, field in (('NAME', 'name'), ('CALLSIGN', 'callsign'), ('DEST', 'destination')):
            value = record.get(name)
            if isinstance(value, str) and value.isprintable() and value.strip(' @'):
                result[field] = value.strip(' @')[:80]
        for name, field, limit in (('A', 'to_bow', 511), ('B', 'to_stern', 511), ('C', 'to_port', 63),
                                   ('D', 'to_starboard', 63), ('TYPE', 'ship_type', 255)):
            number = _whole(record.get(name), 1, limit)
            if number is not None:
                result[field] = number
        imo = _whole(record.get('IMO'), 1000000, 9999999)
        if imo is not None:
            result['imo'] = str(imo)
        draught = _measurement(record.get('DRAUGHT'))
        if draught is not None and 0 < draught <= 25.5:
            result['draught_metres'] = draught
        eta = record.get('ETA')
        if isinstance(eta, str) and re.fullmatch(r'[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}', eta):
            try:
                datetime.strptime('2000-' + eta, '%Y-%m-%d %H:%M')
            except ValueError:
                pass
            else:
                result['eta_utc'] = eta
    return result


def _aishub_rows(endpoint: str, key: str, filters: dict[str, str]) -> list[Any]:
    params = {'username': key, 'output': 'json', 'compress': '0', **filters}
    request = Request('https://data.aishub.net/' + endpoint + '?' + urlencode(params), headers={'Accept': 'application/json'})
    with build_opener(_NoRedirectHandler()).open(request, timeout=12) as response:
        body = response.read(MAX_RESPONSE + 1)
    if len(body) > MAX_RESPONSE:
        raise ValueError('Choose a smaller area.')
    value = json.loads(body)
    if (not isinstance(value, list) or len(value) != 2 or not isinstance(value[0], dict)
            or value[0].get('ERROR') is not False or not isinstance(value[1], list)):
        raise ValueError('AISHub did not return a valid response.')
    return value[1]


def fetch_aishub(settings: dict[str, Any], now: float) -> list[dict[str, Any]]:
    age = settings.get('max_age_minutes', 10)
    params = {'format': '1', 'interval': str(age)}
    if settings['bounds']:
        params.update(zip(('latmax', 'latmin', 'lonmin', 'lonmax'), settings['bounds'].split(',')))
    for field in ('mmsi', 'imo'):
        if settings.get(field):
            params[field] = settings[field]
    records = _aishub_rows('ws.php', settings['api_key'], params)
    return [row for item in records[:MAX_TRACKS] if isinstance(item, dict)
            and (row := _position(item, now, settings['voyage'], age))]


def _station_summary(key: str, station_id: str) -> str:
    records = _aishub_rows('stations.php', key, {'id': station_id})
    if len(records) != 1 or not isinstance(records[0], dict) or str(records[0].get('ID')) != station_id:
        raise ValueError('AISHub did not return the requested station.')
    record = records[0]
    latest = _utc(record.get('LASTUPDATE', ''))
    ships = _whole(record.get('SHIPS'), 0, 999999999)
    distinct = _whole(record.get('DISTINCT'), 0, ships if ships is not None else 999999999)
    parts = [f'AISHub station · last update {latest:%Y-%m-%d %H:%M:%S} UTC']
    if ships is not None:
        parts.append(f'{ships} ships')
    if distinct is not None:
        parts.append(f'{distinct} heard only by this station')
    return ' · '.join(parts) + '. This does not confirm delivery from this device.'


def _with_local_identity(position: dict[str, Any], local: dict[str, Any]) -> dict[str, Any]:
    combined = position.copy()
    inherited = []
    for fields in (('name',), ('callsign',), ('imo',), ('ship_type',), ('to_bow', 'to_stern'),
                   ('to_port', 'to_starboard'), ('destination',), ('eta_utc',), ('draught_metres',)):
        if not any(field in position for field in fields):
            for field in fields:
                if field in local:
                    combined[field] = deepcopy(local[field])
                    inherited.append(field.replace('_', ' '))
    if inherited:
        combined['identity_source'] = 'Local AIS: ' + ', '.join(inherited)
        if 'identity_received_at' in local:
            combined['identity_received_at'] = local['identity_received_at']
    return combined


class MarineExchange:
    def __init__(self, directory: Path, *, clock: Callable[[], float] = time.time,
                 sender: Callable[[str, int, tuple[str, ...]], None] = _send,
                 fetch: Callable[[dict[str, Any], float], list[dict[str, Any]]] = fetch_aishub) -> None:
        self._clock, self._sender, self._fetch = clock, sender, fetch
        self._lock = threading.RLock()
        self._path = directory / ('marine.dpapi' if os.name == 'nt' else 'marine.private')
        self._settings = deepcopy(DEFAULTS)
        self._counters: dict[str, dict[str, int]] = {}
        self._queue: queue.Queue[tuple[str, tuple[str, ...]]] = queue.Queue(maxsize=256)
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._reader: threading.Thread | None = None
        self._rows: list[dict[str, Any]] = []
        self._retry = 0.0
        self._last_positions: float | None = None
        self._message = 'No API request yet.'
        self._blocked = False
        self._closed = False
        self._revision = 0
        if self._path.exists():
            try:
                raw = self._path.read_bytes()
                data = json.loads(protect(raw, True) if os.name == 'nt' else raw)
                retry = _saved_time(data['retry'])
                last_positions = data.get('last_positions')
                if last_positions is not None:
                    last_positions = _saved_time(last_positions)
                saved = data['settings']
                if not isinstance(saved, dict):
                    raise ValueError
                self._settings = _validated({'imo': '', 'max_age_minutes': 10, **saved})
                self._retry = retry
                self._last_positions = last_positions
            except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
                self._blocked = True
                self._message = 'Marine settings could not be unlocked. Nothing will be sent.'

    def _save(self, settings: dict[str, Any]) -> None:
        raw = json.dumps({'settings': settings, 'retry': self._retry, 'last_positions': self._last_positions},
                         allow_nan=False).encode()
        if os.name == 'nt':
            raw = protect(raw)
        descriptor, name = tempfile.mkstemp(dir=self._path.parent)
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self._path)
        finally:
            Path(name).unlink(missing_ok=True)

    def settings(self) -> dict[str, Any]:
        with self._lock:
            result = deepcopy(self._settings)
            result['has_key'] = bool(result.pop('api_key'))
            result.update(partners=dict(PARTNERS), blocked=self._blocked, message=self._message, revision=self._revision,
                          request_pending=bool(self._reader and self._reader.is_alive()),
                          counts=deepcopy(self._counters), retry_seconds=max(0, math.ceil(self._retry - self._clock())))
            return result

    def configure(self, patch: dict[str, Any], sources: set[str]) -> dict[str, Any]:
        with self._lock:
            if self._closed or self._blocked:
                raise ConfigError(self._message)
            if not isinstance(patch, dict):
                raise ConfigError('Marine settings must be an object.')
            patch = patch.copy()
            revision = patch.pop('revision', self._revision)
            if type(revision) is not int or revision != self._revision:
                raise ConfigError('Shipping settings changed. Reopen connections and try again.')
            if self._worker or self._reader and self._reader.is_alive():
                raise ConfigError('Stop marine sharing and wait for any API request to finish before saving.')
            settings = _validated(deepcopy({**self._settings, **patch}))
            if any(entry['enabled'] and entry['source'] not in sources for entry in settings['destinations'].values()):
                raise ConfigError('Enable a local serial AIS profile before enabling a partner feed.')
            self._save(settings)
            self._settings = settings
            self._revision += 1
            self._rows.clear()
            self._counters.clear()
            self._message = 'Saved. No provider response yet.'
            return self.settings()

    def start(self) -> None:
        with self._lock:
            if self._closed or self._worker or not any(item['enabled'] for item in self._settings['destinations'].values()):
                return
            self._stop.clear()
            self._worker = threading.Thread(target=self._run, daemon=True, name='marine-upload')
            self._worker.start()

    def stop(self) -> None:
        with self._lock:
            worker = self._worker
            self._stop.set()
        if worker:
            worker.join(3)
            if worker.is_alive():
                raise ConfigError('Waiting for the marine sender to stop. Try again shortly.')
            with self._lock:
                self._worker = None
                self._queue = queue.Queue(maxsize=256)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._rows.clear()
            reader = self._reader
        if reader and reader.is_alive():
            reader.join(13)
            if reader.is_alive():
                raise ConfigError('Waiting for the AISHub request to finish.')

    def _count(self, name: str, key: str) -> None:
        with self._lock:
            counts = self._counters.setdefault(name, {'sent': 0, 'failed': 0, 'dropped': 0})
            counts[key] += 1

    def submit(self, source: str, sentences: tuple[str, ...]) -> None:
        if not sentences or not all(item.startswith('!AIVDM,') for item in sentences):
            return
        with self._lock:
            if not self._worker or self._stop.is_set():
                return
            for name, target in self._settings['destinations'].items():
                if target['enabled'] and target['source'] == source:
                    try:
                        self._queue.put_nowait((name, sentences))
                    except queue.Full:
                        self._count(name, 'dropped')

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                name, sentences = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            target = self._settings['destinations'][name]
            if self._stop.is_set():
                break
            try:
                self._sender(target['host'], target['port'], sentences)
            except (OSError, ValueError, IndexError):
                self._count(name, 'failed')
            else:
                self._count(name, 'sent')

    def request(self, automatic: bool = False, *, station_id: str | None = None) -> None:
        with self._lock:
            now = self._clock()
            settings = self._settings
            if self._closed or self._blocked:
                if not automatic:
                    raise ConfigError('Marine requests are unavailable.')
                return
            if station_id is not None:
                if automatic or not isinstance(station_id, str) or not re.fullmatch(r'[1-9][0-9]{0,9}', station_id):
                    raise ConfigError('Enter one numeric AISHub station ID.')
            elif automatic and (not settings['automatic'] or self._last_positions is not None and
                                now < self._last_positions + settings['interval_seconds']):
                return
            if not settings['api_key']:
                raise ConfigError('Save an AISHub contributor key before requesting data.')
            if station_id is None and not (settings['bounds'] or settings['mmsi'] or settings['imo']):
                raise ConfigError('Save an area, MMSIs or IMO numbers before requesting positions.')
            if now < self._retry or self._reader and self._reader.is_alive():
                if not automatic:
                    raise ConfigError('AISHub is busy or cooling down. Wait before requesting again.')
                return
            self._retry = now + 60
            if station_id is None:
                self._last_positions = now
            self._message = 'Checking AISHub station…' if station_id else 'Requesting AISHub data…'
            self._reader = threading.Thread(target=self._read, args=(station_id,), daemon=True, name='marine-api')
            self._reader.start()

    def _read(self, station_id: str | None) -> None:
        delay = 0
        try:
            self._save(self._settings)
        except (OSError, ValueError):
            with self._lock:
                self._message = 'Could not reserve a request. AISHub paused.'
                self._blocked = True
            return
        with self._lock:
            if self._closed:
                return
        rows: list[dict[str, Any]] | None = None
        try:
            if station_id is not None:
                message = _station_summary(self._settings['api_key'], station_id)
            else:
                latest: dict[str, dict[str, Any]] = {}
                for row in self._fetch(self._settings, self._clock()):
                    previous = latest.get(row['mmsi'])
                    if previous is None or row['position_received_at'] > previous['position_received_at']:
                        latest[row['mmsi']] = row
                rows = list(latest.values())
                message = f'AISHub · {len(rows)} recent positions. Data: AISHub contributors.'
        except HTTPError as error:
            with closing(error):
                header = str(error.headers.get('Retry-After', '')) if error.headers else ''
                delay = min(int(header), 86400) if re.fullmatch(r'[0-9]{1,8}', header) else 300
                if error.code in (401, 403):
                    delay = 86400
                message = f'AISHub HTTP {error.code}. Check access and request limits.'
        except (ValueError, OSError, HTTPException, TypeError, RecursionError, OverflowError):
            message = ('No matching station update from AISHub. Check the ID and access.' if station_id else
                       'No usable AISHub response. Check the connection, key and vessel filters.')
            delay = 300
        with self._lock:
            self._message = message
            if rows is not None and not self._closed:
                self._rows = rows
            if delay:
                self._retry = max(self._retry, self._clock() + delay)
        if delay:
            try:
                self._save(self._settings)
            except (OSError, ValueError):
                with self._lock:
                    self._blocked = True
                    self._message = 'Could not save the provider cooldown. Requests paused.'

    def overlay(self, local: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            max_age = self._settings['max_age_minutes'] * 60
            tracks = local['tracks']
            available = {row['mmsi']: row for row in self._rows if 0 <= now - row['position_received_at'] <= max_age}
            remote = len(available)
            for index, row in enumerate(tracks):
                position = available.pop(row['mmsi'], None)
                if position is None:
                    continue
                if row['position_current'] or row.get('own_vessel'):
                    remote -= 1
                else:
                    tracks[index] = _with_local_identity(position, row)
            tracks.extend(row.copy() for row in available.values())
            local.update(provider=self._message, remote=remote, counts=deepcopy(self._counters))
            return local
