"""Private, short-lived FLARM tracks from a selected local decoder."""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

from .config import ConfigError


TRACK_TTL_SECONDS = 30
MAX_TRACKS = 256
FLARM_BAND_MHZ = (917.0, 926.2)
DEFAULT_SETTINGS = {'enabled': False, 'device_serial': '', 'device_key': ''}
_SERIAL = re.compile(r'^[A-Za-z0-9_.:-]{1,128}$')
_DEVICE_KEY = re.compile(r'^rtl:[0-9a-f]{64}$')


def inventory_devices(executable, primary_index=-1, *, skip_indexes=(), run=subprocess.run):
    """Read bounded device metadata; helper omits serial queries for active indices."""
    if os.name != 'nt':
        return []
    try:
        argv = [str(executable), '--list', '--primary-index', str(primary_index)]
        for index in sorted({int(value) for value in skip_indexes}):
            if index >= 0:
                argv.extend(['--skip-index', str(index)])
        result = run(argv,
                     capture_output=True, timeout=8,
                     creationflags=0x08000000 if os.name == 'nt' else 0)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode:
        return []
    candidates = []
    for line in result.stdout.decode('utf-8', errors='replace').splitlines():
        parts = line.split('\t')
        if len(parts) not in (4, 5, 6) or not parts[0].isdigit():
            continue
        if len(parts) == 6:
            index, manufacturer, product, vidpid, serial, device_key = parts
            product_name = product
            display_product = f'{product} {vidpid}'.strip()
        elif len(parts) == 5:
            index, label, vidpid, serial, device_key = parts
            manufacturer, product = '', f'{label} {vidpid}'.strip()
            product_name = label
            display_product = product
        else:
            index, manufacturer, product, serial = parts
            device_key = ''
            product_name = product
            display_product = product
        serial = serial.strip()
        device_key = device_key.strip()
        candidates.append({'FriendlyName': f'Index {index}: {manufacturer} {display_product}'.strip(),
                           'Status': 'Available', 'InstanceId': 'Serial: '+serial if serial else '',
                           'Manufacturer': manufacturer, 'ProductName': product_name,
                           'index': index, 'serial': serial if _SERIAL.fullmatch(serial) else '',
                           'device_key': device_key if _DEVICE_KEY.fullmatch(device_key) else ''})
    return candidates


def list_devices(executable, primary_index=-1, *, skip_indexes=(), run=subprocess.run):
    """Safely enumerate unique stable RTL-SDR serials, excluding the primary."""
    candidates = [device for device in inventory_devices(executable, primary_index,
                                                          skip_indexes=skip_indexes, run=run)
                  if device['device_key'] and int(device['index']) != primary_index
                  and int(device['index']) not in {int(value) for value in skip_indexes}]
    key_counts = Counter(device['device_key'] for device in candidates)
    serial_counts = Counter(device['serial'] for device in candidates if device['serial'])
    index_counts = Counter(device['index'] for device in candidates)
    return [device for device in candidates
            if key_counts[device['device_key']] == 1 and index_counts[device['index']] == 1
            and (not device['serial'] or serial_counts[device['serial']] == 1)]


def resolve_primary_device(selector, inventory):
    """Resolve a saved numeric index, USB serial or product-name selector."""
    if not isinstance(selector, str) or not isinstance(inventory, list):
        return None
    selector = selector.strip()
    if not selector:
        return None
    if selector.isdecimal():
        matches = [device for device in inventory if device.get('index') == str(int(selector))]
    else:
        exact_identity = [device for device in inventory
                          if device.get('serial') == selector or device.get('device_key') == selector]
        if exact_identity:
            matches = exact_identity
        else:
            folded = selector.casefold()
            matches = [device for device in inventory
                       if (folded in (str(device.get('ProductName', '')).casefold(),
                                      str(device.get('FriendlyName', '')).casefold())
                           or re.search(r'(?<![A-Za-z0-9])'+re.escape(selector)+r'(?![A-Za-z0-9])',
                                        str(device.get('ProductName', '')), re.I))]
    return matches[0] if len(matches) == 1 else None


def _number(value, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or (low is not None and number < low) or (
            high is not None and number > high):
        return None
    return number


def _text(value, limit):
    if not isinstance(value, str):
        return ''
    return ''.join(character for character in value.strip() if character.isprintable())[:limit]


class FlarmService:
    """Persist tuner selection, filter no-track reports and expire live tracks.

    A radio adapter supplies normalized, locally decoded reports to ``ingest``.
    Track data stays in memory and is never forwarded to ADS-B providers.
    """

    def __init__(self, profile_dir, *, clock=time.time, track_ttl=TRACK_TTL_SECONDS,
                 supported=True, support_message=''):
        self.profile_dir = Path(profile_dir)
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._settings_path = self.profile_dir / 'flarm-settings.json'
        self._clock = clock
        self._track_ttl = float(track_ttl)
        self.supported = bool(supported)
        self.support_message = str(support_message)[:300]
        self._device_index = None
        self._lock = threading.RLock()
        self._salt = secrets.token_bytes(32)
        self._tracks = {}
        self._state = 'disabled'
        self._message = 'FLARM reception is disabled.'
        self._error = ''
        self._frames = 0
        self._dropped_private = 0
        self._settings = self._load_settings()
        if self._settings['enabled']:
            self._state = 'waiting'
            self._message = 'Waiting for the selected FLARM receiver.'

    def _load_settings(self):
        try:
            raw = json.loads(self._settings_path.read_text(encoding='utf-8'))
            if not isinstance(raw, dict) or set(raw) - set(DEFAULT_SETTINGS):
                return dict(DEFAULT_SETTINGS)
            raw.setdefault('device_key', '')
            return self._validate_settings(raw, partial=False)
        except (OSError, UnicodeError, ValueError, KeyError, RecursionError, ConfigError):
            return dict(DEFAULT_SETTINGS)

    @staticmethod
    def _validate_settings(value, *, partial):
        if not isinstance(value, dict):
            raise ConfigError('FLARM settings must be an object.')
        if set(value) - set(DEFAULT_SETTINGS):
            raise ConfigError('Unknown FLARM setting.')
        if partial:
            merged = dict(DEFAULT_SETTINGS)
            merged.update(value)
            value = merged
        if type(value['enabled']) is not bool:
            raise ConfigError('FLARM enabled must be true or false.')
        serial = value['device_serial']
        if not isinstance(serial, str) or len(serial) > 128 or (
                serial and not _SERIAL.fullmatch(serial)):
            raise ConfigError('Choose a valid secondary RTL-SDR serial number.')
        device_key = value['device_key']
        if not isinstance(device_key, str) or (device_key and not _DEVICE_KEY.fullmatch(device_key)):
            raise ConfigError('Choose a valid secondary RTL-SDR device identity.')
        if value['enabled'] and not (device_key or serial):
            raise ConfigError('Select a secondary RTL-SDR before enabling FLARM.')
        return {'enabled': value['enabled'], 'device_serial': serial, 'device_key': device_key}

    @staticmethod
    def _write_private(path, payload):
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.')
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(payload)
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def configure(self, settings, *, primary_device_serial='', device_serial='',
                  device_key='', device_index=None):
        if not isinstance(settings, dict):
            raise ConfigError('FLARM settings must be an object.')
        settings = dict(settings)
        if device_serial and 'device_serial' not in settings:
            settings['device_serial'] = device_serial
        if device_key and 'device_key' not in settings:
            settings['device_key'] = device_key
        value = self._validate_settings(settings, partial=True)
        if value['enabled'] and not self.supported:
            raise ConfigError(self.support_message or 'FLARM reception is not supported on this platform.')
        if device_index is not None:
            try:
                device_index = int(device_index)
            except (ValueError, TypeError, OverflowError):
                raise ConfigError('Choose a valid secondary tuner index.') from None
            if not 0 <= device_index <= 255:
                raise ConfigError('Choose a valid secondary tuner index.')
        selected_serial = device_serial or value['device_serial']
        selected_key = device_key or value['device_key']
        if selected_serial and (not isinstance(selected_serial, str) or not _SERIAL.fullmatch(selected_serial)):
            raise ConfigError('Choose a valid secondary RTL-SDR serial number.')
        if selected_key and not _DEVICE_KEY.fullmatch(selected_key):
            raise ConfigError('Choose a valid secondary RTL-SDR device identity.')
        if value['enabled'] and not (selected_key or selected_serial):
            raise ConfigError('Select a secondary RTL-SDR with a stable device identity.')
        value['device_serial'] = selected_serial
        value['device_key'] = selected_key
        if (value['enabled'] and primary_device_serial and
                value['device_serial'] == primary_device_serial):
            raise ConfigError('Choose a different USB tuner for FLARM than the main ADS-B receiver.')
        payload = json.dumps(value, indent=2).encode('utf-8')
        with self._lock:
            self._write_private(self._settings_path, payload)
            self._settings = value
            self._device_index = device_index if value['enabled'] else None
            self._tracks.clear()
            self._frames = 0
            self._dropped_private = 0
            self._error = ''
            if value['enabled']:
                self._state = 'waiting'
                self._message = 'Waiting for the selected FLARM receiver.'
            else:
                self._state = 'disabled'
                self._message = 'FLARM reception is disabled.'
        return self.snapshot()

    def adopt_device_identity(self, *, device_key, device_serial='', device_index=None):
        """Migrate an old serial-only preference after one unique helper match."""
        if not _DEVICE_KEY.fullmatch(device_key):
            return False
        if device_serial and not _SERIAL.fullmatch(device_serial):
            return False
        with self._lock:
            current = dict(self._settings)
            if current.get('device_key') and current['device_key'] != device_key:
                return False
            if current.get('device_serial') and current['device_serial'] != device_serial:
                return False
            current.update(device_key=device_key, device_serial=device_serial)
            payload = json.dumps(current, indent=2).encode('utf-8')
            self._write_private(self._settings_path, payload)
            self._settings = current
            self._device_index = int(device_index) if device_index is not None else None
            return True

    def set_device_index(self, index):
        with self._lock:
            self._device_index = int(index) if index is not None else None

    @property
    def preferences(self):
        with self._lock:
            return copy.deepcopy(self._settings)

    def set_status(self, state, message, error=''):
        allowed = {'starting', 'running', 'waiting', 'error', 'disabled'}
        if state not in allowed:
            raise ValueError('Unknown FLARM service state.')
        with self._lock:
            self._state = state
            self._message = str(message)[:300]
            self._error = str(error)[:300] if error else ''

    def ingest(self, report):
        """Accept a report only when its decoder explicitly permits tracking."""
        if not isinstance(report, dict):
            return False
        with self._lock:
            if not self._settings['enabled'] or self._state != 'running':
                return False
            self._frames += 1
            if report.get('source') != 'flarm-local':
                return False
            identity = report.get('identity')
            if report.get('privacy_allowed') is not True or report.get('no_track') is True:
                if isinstance(identity, str) and identity.strip() and len(identity) <= 128:
                    digest = hmac.new(self._salt, identity.encode('utf-8'), hashlib.sha256).hexdigest()
                    self._tracks.pop(digest, None)
                self._dropped_private += 1
                return False
            if not isinstance(identity, str) or not identity.strip() or len(identity) > 128:
                return False
            latitude = _number(report.get('latitude'), -90, 90)
            longitude = _number(report.get('longitude'), -180, 180)
            if latitude is None or longitude is None:
                return False
            observed_at = _number(report.get('timestamp'))
            now = self._clock()
            if observed_at is None or not now - self._track_ttl <= observed_at <= now + 3:
                return False

            digest = hmac.new(self._salt, identity.encode('utf-8'), hashlib.sha256).hexdigest()
            previous = self._tracks.get(digest)
            if previous and observed_at <= previous['observed_at']:
                return False
            track = {
                'id': 'flarm-' + digest[:16],
                'latitude': latitude,
                'longitude': longitude,
                'observed_at': observed_at,
                'expires_at': observed_at + self._track_ttl,
            }
            for source, target, low, high in (
                    ('gps_altitude_m', 'altitude_m', -1000, 30000),
                    ('ground_speed_kts', 'ground_speed_kts', 0, 800),
                    ('track_deg', 'heading_deg', 0, 360),
                    ('vertical_speed_mps', 'vertical_speed_mps', -100, 100)):
                value = _number(report.get(source), low, high)
                if value is not None:
                    track[target] = value
            for source, target in (('callsign', 'callsign'), ('registration', 'registration'),
                                   ('aircraft_type', 'aircraft_type')):
                value = _text(report.get(source), 32)
                if value:
                    track[target] = value
            self._tracks[digest] = track
            self._purge_locked(now)
            while len(self._tracks) > MAX_TRACKS:
                oldest = min(self._tracks, key=lambda key: self._tracks[key]['observed_at'])
                self._tracks.pop(oldest, None)
            return True

    def _purge_locked(self, now):
        expired = [key for key, track in self._tracks.items() if track['expires_at'] <= now]
        for key in expired:
            self._tracks.pop(key, None)

    def snapshot(self, *, scan_allowed=True):
        with self._lock:
            self._purge_locked(self._clock())
            tracks = sorted((copy.deepcopy(track) for track in self._tracks.values()),
                            key=lambda track: (-track['observed_at'], track['id']))
            return {
                **copy.deepcopy(self._settings),
                'device_index': self._device_index,
                'frequency_band_mhz': list(FLARM_BAND_MHZ),
                'region': 'Australia',
                'supported': self.supported,
                'support_message': self.support_message,
                'scan_allowed': bool(scan_allowed),
                'state': self._state if self._settings['enabled'] else 'disabled',
                'message': self._message,
                'error': self._error,
                'frames': self._frames,
                'dropped_private': self._dropped_private,
                'tracks_count': len(tracks),
                'tracks': tracks,
            }
