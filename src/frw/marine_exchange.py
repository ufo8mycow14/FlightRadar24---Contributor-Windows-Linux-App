"""Opt-in marine data adapters. No receiver data is sent on discovery or login."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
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
from .ais_messages import BEACONS
from .config import ConfigError, protect
from .fr24_api import validate_api_settings


PARTNERS = {
    'AISHub': 'Contributor station required. API access is a separate eligibility decision.',
    'VesselFinder': 'Request an AIS partnership. Premium website access is not an API key.',
    'MyShipTracking': 'Confirm a station agreement and assigned feed destination first.',
    'MarineTraffic': 'Use the station details assigned by MarineTraffic / Kpler.',
    'ShipXplorer': 'Choose NMEA over UDP during coverage registration.',
    'PocketMariner / Boat Beacon': 'Ask for current receiver instructions. Do not send to an old directory address.',
    'FleetMon': 'Legacy service. Confirm current arrangements with Kpler.',
    'aprs.fi': 'Confirm acceptance of your local feed with the operator.',
    'Shiptracker.live': 'No verified self-service receiver contract.',
    'CruiseMapper': 'No verified self-service receiver contract.',
    'VesselsValue': 'Commercial data service. No verified self-service receiver contract.',
    'Spire Maritime': 'Confirm current arrangements with Kpler.',
    'Kpler': 'Contact the partner network for station provisioning.',
}
DEFAULTS: dict[str, Any] = {'destinations': {}, 'bounds': '', 'mmsi': '', 'interval_seconds': 300,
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
    if settings['automatic'] and not (key and (settings['bounds'] or settings['mmsi'])):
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


def _position(record: dict[str, Any], now: float, voyage: bool) -> dict[str, Any] | None:
    try:
        if any(isinstance(record[key], bool) for key in ('MMSI', 'LATITUDE', 'LONGITUDE')):
            return None
        identity = str(record['MMSI']).zfill(9)
        latitude, longitude = float(record['LATITUDE']), float(record['LONGITUDE'])
        observed = datetime.strptime(record['TIME'], '%Y-%m-%d %H:%M:%S GMT').replace(tzinfo=timezone.utc).timestamp()
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return None
    if (not re.fullmatch(r'[0-9]{9}', identity) or not int(identity) or not -90 <= latitude <= 90
            or not -180 <= longitude <= 180 or not 0 <= now - observed <= 600):
        return None
    result: dict[str, Any] = {'mmsi': identity, 'data_source': 'AISHub', 'latitude': latitude,
                              'longitude': longitude, 'position_received_at': observed,
                              'last_seen': observed, 'position_current': True}
    if identity[:3] in BEACONS:
        result['emergency'] = BEACONS[identity[:3]]
    for name, field, upper in (('SOG', 'speed_over_ground_knots', 102.3), ('COG', 'course_over_ground_deg', 360),
                               ('HEADING', 'heading_deg', 360), ('NAVSTAT', 'navigation_status', 16)):
        value = record.get(name)
        if isinstance(value, (float, int)) and not isinstance(value, bool) and 0 <= value < upper:
            result[field] = value
    if voyage:
        for name, field in (('NAME', 'name'), ('CALLSIGN', 'callsign'), ('IMO', 'imo'), ('TYPE', 'ship_type'),
                            ('DEST', 'destination'), ('ETA', 'eta_utc'), ('DRAUGHT', 'draught_metres'),
                            ('A', 'to_bow'), ('B', 'to_stern'), ('C', 'to_port'), ('D', 'to_starboard')):
            value = record.get(name)
            if type(value) in (str, int, float) and value and (type(value) is not float or math.isfinite(value)):
                result[field] = str(value)[:80]
    return result


def fetch_aishub(settings: dict[str, Any], now: float) -> list[dict[str, Any]]:
    params = {'username': settings['api_key'], 'format': '1', 'output': 'json', 'interval': '10'}
    if settings['bounds']:
        params.update(zip(('latmax', 'latmin', 'lonmin', 'lonmax'), settings['bounds'].split(',')))
    if settings['mmsi']:
        params['mmsi'] = settings['mmsi']
    request = Request('https://data.aishub.net/ws.php?' + urlencode(params), headers={'Accept': 'application/json'})
    with build_opener(_NoRedirectHandler()).open(request, timeout=12) as response:
        body = response.read(MAX_RESPONSE + 1)
    if len(body) > MAX_RESPONSE:
        raise ValueError('Choose a smaller area.')
    value = json.loads(body)
    if (not isinstance(value, list) or len(value) != 2 or not isinstance(value[0], dict)
            or value[0].get('ERROR') is not False or not isinstance(value[1], list)):
        raise ValueError('AISHub did not return vessel positions.')
    return [row for item in value[1][:MAX_TRACKS] if isinstance(item, dict)
            and (row := _position(item, now, settings['voyage']))]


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
        self._due = self._retry = 0.0
        self._message = 'No API request yet.'
        self._blocked = False
        self._closed = False
        self._revision = 0
        if self._path.exists():
            try:
                raw = self._path.read_bytes()
                data = json.loads(protect(raw, True) if os.name == 'nt' else raw)
                self._retry = float(data['retry'])
                if not math.isfinite(self._retry):
                    raise ValueError
                self._settings = _validated(data['settings'])
            except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
                self._blocked = True
                self._message = 'Marine settings could not be unlocked. Nothing will be sent.'

    def _save(self, settings: dict[str, Any]) -> None:
        raw = json.dumps({'settings': settings, 'retry': self._retry}, allow_nan=False).encode()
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
            self._due = 0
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

    def request(self, automatic: bool = False) -> None:
        with self._lock:
            now = self._clock()
            settings = self._settings
            if self._closed or self._blocked or automatic and (not settings['automatic'] or now < self._due):
                return
            if not settings['api_key'] or not (settings['bounds'] or settings['mmsi']):
                raise ConfigError('Save an AISHub key and bounds or MMSIs before requesting data.')
            if now < self._retry or self._reader and self._reader.is_alive():
                if not automatic:
                    raise ConfigError('AISHub is busy or cooling down. Wait before requesting again.')
                return
            self._retry = now + 60
            self._due = now + settings['interval_seconds']
            self._message = 'Requesting AISHub data…'
            self._reader = threading.Thread(target=self._read, daemon=True, name='marine-api')
            self._reader.start()

    def _read(self) -> None:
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
        try:
            rows = self._fetch(self._settings, self._clock())
            message = f'AISHub · {len(rows)} recent positions. Data: AISHub contributors.'
        except HTTPError as error:
            with closing(error):
                header = str(error.headers.get('Retry-After', '')) if error.headers else ''
                delay = min(int(header), 86400) if re.fullmatch(r'[0-9]{1,8}', header) else 300
                if error.code in (401, 403):
                    delay = 86400
                message = f'AISHub HTTP {error.code}. Check access and request limits.'
            rows = []
        except (ValueError, OSError, TypeError, RecursionError, OverflowError):
            rows, message = [], 'No usable AISHub response. Check the connection, key and area.'
            delay = 300
        with self._lock:
            self._rows, self._message = ([] if self._closed else rows), message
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
            tracks = local['tracks']
            current = {row['mmsi'] for row in tracks if row['position_current']}
            available = {row['mmsi']: row for row in self._rows if row['mmsi'] not in current and
                         0 <= self._clock() - row['position_received_at'] <= 600}
            local['tracks'] = [row for row in tracks if row['mmsi'] not in available] + deepcopy(list(available.values()))
            local.update(provider=self._message, remote=len(available), counts=deepcopy(self._counters))
            return local
