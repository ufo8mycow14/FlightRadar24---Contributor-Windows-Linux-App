"""Optional Plane Finder sharing and provider-attributed aircraft metadata."""
from __future__ import annotations

import copy
import json
import math
import os
from collections import OrderedDict
import re
import tempfile
import threading
import time
from pathlib import Path

from .config import ConfigError, protect
from .planefinder_transport import PlaneFinderTransportError


DEFAULT_SETTINGS = {
    'enabled': False,
    'receive_metadata': True,
    'interval_seconds': 15,
}
MAX_QUEUE = 1000
MAX_BATCH = 100
MAX_METADATA = 5000
MAX_METADATA_AGE = 6 * 60 * 60
MAX_OBSERVATION_AGE = 30
_ICAO = re.compile(r'^[0-9A-F]{6}$')
_LIVE_SOURCES = frozenset(('usb', 'beast-tcp', 'beast-serial', 'avr-tcp', 'avr-serial'))
_FORBIDDEN_SOURCES = frozenset(('fr24-api', 'planefinder', 'playback', 'practice', 'synthetic', 'iq-file', 'sbs-tcp', 'sbs-serial', 'radarcape-http'))
_TEXT_FIELDS = ('registration', 'flight_number', 'route', 'type')


class RegistrationPersistenceError(Exception):
    """A code was issued remotely but could not be protected locally."""


def _validate_share_code(value):
    if not isinstance(value, str):
        raise ConfigError('Enter a valid Plane Finder share code.')
    value = value.strip()
    if not value or len(value) > 256 or any(not char.isascii() or ord(char) < 33 or ord(char) > 126 for char in value):
        raise ConfigError('Enter a valid Plane Finder share code.')
    return value


def validate_settings(settings):
    if not isinstance(settings, dict) or set(settings) - set(DEFAULT_SETTINGS) - {'use_metadata'}:
        raise ConfigError('Invalid Plane Finder settings.')
    value = dict(DEFAULT_SETTINGS)
    value.update(settings)
    if 'use_metadata' in settings:
        if 'receive_metadata' in settings:
            raise ConfigError('Choose one Plane Finder metadata setting.')
        value['receive_metadata'] = settings['use_metadata']
    if type(value['enabled']) is not bool or type(value['receive_metadata']) is not bool:
        raise ConfigError('Plane Finder options must be true or false.')
    if type(value['interval_seconds']) is not int or not 5 <= value['interval_seconds'] <= 3600:
        raise ConfigError('Plane Finder upload interval must be 5–3600 seconds.')
    return value


def _normalise_icao(value):
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 0xFFFFFF:
        value = f'{value:06X}'
    if not isinstance(value, str):
        return None
    value = value.strip().upper()
    return value if _ICAO.fullmatch(value) else None


def _metadata_record(value, received_at):
    if not isinstance(value, dict):
        return None
    icao = _normalise_icao(value.get('icao', value.get('decimal_adshex')))
    if icao is None:
        return None
    result = {'icao': icao, 'provider': 'Plane Finder',
              'received_at': received_at, 'expires_at': received_at + MAX_METADATA_AGE}
    traffic_source = value.get('traffic_source')
    if type(traffic_source) is int and 0 <= traffic_source <= 255:
        result['traffic_source'] = traffic_source
    for field in _TEXT_FIELDS:
        text = value.get(field, value.get({'registration': 'reg'}.get(field, field)))
        if isinstance(text, str):
            text = ''.join(ch for ch in text.strip() if ch.isprintable())[:128]
            if text:
                result[field] = text
    if not any(field in result for field in _TEXT_FIELDS):
        return None
    return result


class PlaneFinderService:
    """Own a single receiver share code, bounded sender and expiring metadata cache.

    The object is inert on construction. The receiver lifecycle must call
    ``receiver_started`` with the actual selected input, then explicitly submit
    observations with their source and timestamp. Transport is injected so local
    tests never contact Plane Finder.
    """

    def __init__(self, profile_dir, *, transport_factory=None, clock=time.time,
                 secret_protect=None, secret_unprotect=None, log_event=None):
        self.profile_dir = Path(profile_dir)
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._settings_path = self.profile_dir / 'planefinder-settings.json'
        self._code_path = self.profile_dir / ('planefinder-sharecode.dpapi' if os.name == 'nt'
                                               else 'planefinder-sharecode')
        self._transport_factory = transport_factory
        self._clock = clock
        self._log_event = log_event
        self._last_delivery_event = None
        self._secret_protect = secret_protect or protect
        self._secret_unprotect = secret_unprotect or (lambda payload: protect(payload, True))
        self._secure_store_available = os.name == 'nt' or (secret_protect is not None and secret_unprotect is not None)
        self._lock = threading.RLock()
        self._queue = OrderedDict()
        self._metadata = {}
        self._worker = None
        self._worker_cancel = None
        self._wake = threading.Event()
        self._receiver_active = False
        self._receiver_location = None
        self._receiver_format = None
        self._settings = self._read_settings()
        self._code_unreadable = False
        self._cached_code = self._load_share_code()
        self._state = 'disabled' if not self._settings['enabled'] else 'waiting'
        self._message = 'Plane Finder sharing is disabled.' if not self._settings['enabled'] else 'Waiting for a live receiver.'
        self._sent = 0
        self._last_sent_at = None
        self._last_metadata_at = None
        self._failures = 0
        self._next_retry = 0.0
        self._error_cause = None
        self._credentials_rejected = False
        self._can_confirm_station = False
        self._pending_denial = None
        self._transport = None
        self._generation = 0
        self._registration_in_progress = False
        self._recovery_code = ''

    @staticmethod
    def _write_private(path, payload):
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.')
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(payload)
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def _read_settings(self):
        try:
            value = json.loads(self._settings_path.read_text(encoding='utf-8'))
            return validate_settings(value)
        except FileNotFoundError:
            return dict(DEFAULT_SETTINGS)
        except (OSError, UnicodeError, ValueError, ConfigError, RecursionError):
            return dict(DEFAULT_SETTINGS)

    def _load_share_code(self):
        if not self._secure_store_available:
            return ''
        try:
            value = self._secret_unprotect(self._code_path.read_bytes()).decode('ascii')
            return _validate_share_code(value)
        except FileNotFoundError:
            return ''
        except (OSError, UnicodeError, ValueError):
            self._code_unreadable = True
            return ''

    def _share_code(self):
        return self._cached_code

    def begin_code_registration(self):
        """Reserve one explicit code request and validate secure storage first."""
        with self._lock:
            if not self._secure_store_available:
                raise ConfigError('Secure receiver-code storage requires Windows DPAPI.')
            if self._registration_in_progress:
                raise ConfigError('A Plane Finder receiver-code request is already in progress.')
            if self._cached_code or self._recovery_code or self._code_path.exists():
                raise ConfigError('A receiver share code is already stored. Remove it before requesting another.')
            try:
                self._secret_protect(b'OmniRadar Plane Finder storage check')
            except Exception:
                raise ConfigError('Secure receiver-code storage is unavailable.') from None
            if self._settings['enabled']:
                disabled = {**self._settings, 'enabled': False}
                self._write_private(self._settings_path, json.dumps(disabled, indent=2).encode('utf-8'))
                self._settings = disabled
                self._settings_changed_locked()
            self._registration_in_progress = True

    def store_issued_share_code(self, value):
        """Persist the issued code without enabling sharing or replacing a code."""
        value = _validate_share_code(value)
        with self._lock:
            if not self._registration_in_progress:
                raise ConfigError('No receiver-code request is in progress.')
            if self._cached_code or self._code_path.exists():
                raise ConfigError('A receiver share code is already stored.')
            try:
                protected = self._secret_protect(value.encode('ascii'))
                self._write_private(self._code_path, protected)
            except Exception:
                self._recovery_code = value
                raise RegistrationPersistenceError(
                    'Plane Finder returned a code, but Windows could not save it securely. '
                    'Copy the recovery code, then enter and save it in Plane Finder settings.'
                ) from None
            self._cached_code = value
            self._recovery_code = ''

    def copy_share_code(self):
        with self._lock:
            return self._cached_code or self._recovery_code

    def end_code_registration(self):
        with self._lock:
            self._registration_in_progress = False

    def preferences(self):
        with self._lock:
            return {**copy.deepcopy(self._settings), 'has_share_code': bool(self._share_code())}

    def status(self):
        with self._lock:
            self._purge_metadata_locked()
            return {
                'state': self._state,
                'message': self._message,
                'queued': len(self._queue),
                'sent': self._sent,
                'last_sent_at': self._last_sent_at,
                'last_metadata_at': self._last_metadata_at,
                'metadata_count': len(self._metadata),
                'error_cause': self._error_cause,
                'has_recovery_code': bool(self._recovery_code),
                'code_unreadable': self._code_unreadable,
            }

    def snapshot(self):
        with self._lock:
            return {**self.preferences(), **self.status()}

    def configure(self, settings, share_code=None):
        if not isinstance(settings, dict):
            raise ConfigError('Invalid Plane Finder settings.')
        if share_code is not None:
            share_code = '' if share_code == '' else _validate_share_code(share_code)
        with self._lock:
            if self._registration_in_progress:
                raise ConfigError('Wait for the Plane Finder receiver-code request to finish before changing settings.')
            value = validate_settings({**self._settings, **settings})
            current_code = self._cached_code if share_code is None else share_code
            if value['enabled'] and not current_code:
                raise ConfigError('Enter a Plane Finder receiver share code before enabling sharing.')
            if (share_code or value['enabled']) and not self._secure_store_available:
                raise ConfigError('Plane Finder share-code storage requires Windows DPAPI.')

            settings_changed = value != self._settings
            if share_code is not None:
                old_code = None
                if settings_changed and self._code_path.exists():
                    old_code = self._code_path.read_bytes()
                if share_code:
                    self._write_private(self._code_path, self._secret_protect(share_code.encode('ascii')))
                else:
                    self._code_path.unlink(missing_ok=True)
            if settings_changed:
                try:
                    self._write_private(self._settings_path, json.dumps(value, indent=2).encode('utf-8'))
                except OSError:
                    if share_code is not None:
                        if old_code is None:
                            self._code_path.unlink(missing_ok=True)
                        else:
                            self._write_private(self._code_path, old_code)
                    raise
            self._settings = value
            self._cached_code = current_code
            if share_code is not None:
                self._recovery_code = ''
                self._code_unreadable = False
            self._settings_changed_locked()

    def _settings_changed_locked(self):
        self._generation += 1
        self._metadata.clear()
        self._transport = None
        self._failures = 0
        self._next_retry = 0.0
        self._credentials_rejected = False
        self._can_confirm_station = False
        self._pending_denial = None
        self._error_cause = None
        self._drain_queue()
        if not self._settings['enabled']:
            self._cancel_worker_locked()
            self._state, self._message = 'disabled', 'Plane Finder sharing is disabled.'
        elif self._receiver_active:
            location_ok = self._receiver_location is not None
            code_ok = bool(self._share_code())
            if location_ok and code_ok:
                self._state, self._message = 'connecting', 'Connecting to Plane Finder.'
                self._ensure_worker_locked()
                self._wake.set()
            else:
                self._receiver_active = False
                self._state = 'needs_location' if not location_ok else 'needs_share_code'
                self._message = ('Enter the actual receiver latitude and longitude before sharing.'
                                 if not location_ok else 'Enter a Plane Finder receiver share code.')
        elif self._settings['enabled']:
            self._cancel_worker_locked()
            self._state, self._message = 'waiting', 'Waiting for a live receiver.'

    def disconnect(self):
        self.stop()
        self.configure({**DEFAULT_SETTINGS, 'enabled': False}, share_code='')
        with self._lock:
            self._reset_session_metrics_locked()

    def receiver_started(self, receiver_location, receiver_format):
        if receiver_format not in _LIVE_SOURCES:
            with self._lock:
                self._receiver_active = False
                self._cancel_worker_locked()
                self._state, self._message = 'paused', 'Plane Finder sharing requires a live local receiver.'
            return False
        location = self._valid_location(receiver_location)
        with self._lock:
            already_active = (self._receiver_active and self._receiver_location == location and
                              self._receiver_format == receiver_format)
            self._receiver_location = location
            self._receiver_format = receiver_format[:32]
            if self._settings['enabled'] and not self._share_code():
                self._receiver_active = False
                self._cancel_worker_locked()
                self._state, self._message = 'needs_share_code', 'Enter a Plane Finder receiver share code.'
                return False
            if self._settings['enabled'] and location is None:
                self._receiver_active = False
                self._cancel_worker_locked()
                self._state, self._message = 'needs_location', 'Enter the actual receiver latitude and longitude before sharing.'
                return False
            self._receiver_active = True
            if not already_active:
                self._generation += 1
                self._transport = None
                self._metadata.clear()
                self._reset_session_metrics_locked()
            if self._settings['enabled']:
                if self._credentials_rejected:
                    self._state = 'rejected'
                else:
                    self._ensure_worker_locked()
                    self._state, self._message = 'connecting', 'Connecting to Plane Finder.'
                    self._wake.set()
            else:
                self._state, self._message = 'disabled', 'Plane Finder sharing is disabled.'
        return True

    def receiver_stopped(self):
        with self._lock:
            self._receiver_active = False
            self._receiver_location = None
            self._receiver_format = None
            self._drain_queue()
            self._generation += 1
            self._transport = None
            self._metadata.clear()
            if self._settings['enabled'] and self._credentials_rejected:
                self._state = 'rejected'
            elif self._settings['enabled']:
                self._state, self._message = 'paused', 'Receiver stopped.'
            else:
                self._state, self._message = 'disabled', 'Plane Finder sharing is disabled.'
            self._wake.set()
            self._cancel_worker_locked()

    def _reset_session_metrics_locked(self):
        self._can_confirm_station = False
        self._sent = 0
        self._last_sent_at = None
        self._last_metadata_at = None

    @staticmethod
    def _valid_location(location):
        if not isinstance(location, (tuple, list)) or len(location) < 2:
            return None
        lat, lon = location[:2]
        if (isinstance(lat, bool) or isinstance(lon, bool) or
                not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or
                not math.isfinite(lat) or not math.isfinite(lon) or
                not -90 <= lat <= 90 or not -180 <= lon <= 180):
            return None
        return float(lat), float(lon)

    def submit_observation(self, row, *, source, timestamp):
        if source in _FORBIDDEN_SOURCES or source not in _LIVE_SOURCES:
            return False
        if not isinstance(row, dict):
            return False
        with self._lock:
            if (not self._settings['enabled'] or not self._receiver_active or
                    self._credentials_rejected or source != self._receiver_format):
                return False
        # DF18 can use a non-ICAO address or carry rebroadcast traffic. Sharing
        # it requires source flags that the independent uploader doesn't send.
        if row.get('df') == 18 or _normalise_icao(row.get('icao')) is None:
            return False
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
            return False
        now = self._clock()
        if timestamp < now - MAX_OBSERVATION_AGE or timestamp > now + 5:
            return False
        selected = {'icao': _normalise_icao(row['icao']), 'timestamp': float(timestamp)}
        allowed = ('callsign', 'latitude', 'longitude', 'altitude', 'altitude_baro',
                   'altitude_gnss', 'altitude_unspecified', 'groundspeed', 'track', 'heading',
                   'magnetic_heading', 'true_track', 'vertical_rate', 'baro_vertical_rate',
                   'gnss_vertical_rate', 'inertial_vertical_rate', 'vertical_rate_unspecified',
                   'squawk', 'category', 'wake_vortex', 'on_ground', 'selected_altitude',
                   'baro_pressure_setting', 'roll', 'indicated_airspeed', 'true_airspeed',
                   'mach', 'wind_speed', 'wind_direction', 'oat', 'nic', 'nac_p', 'nac_v',
                   'sil', 'sda', 'gva', 'altitude_source', 'vr_source', 'callsign_received',
                   'field_ages', 'field_sources', 'field_times', 'data_source')
        origins = row.get('field_sources')
        if not isinstance(origins, dict):
            origins = {}
        for key in allowed:
            if str(origins.get(key, '')).startswith('Extended squitter (DF18)'):
                continue
            value = row.get(key)
            if key in ('field_ages', 'field_sources', 'field_times') and isinstance(value, dict):
                clean = {}
                for subkey, subvalue in list(value.items())[:64]:
                    if (isinstance(subkey, str) and len(subkey) <= 64 and
                            type(subvalue) in (str, int, float) and
                            (not isinstance(subvalue, float) or math.isfinite(subvalue))):
                        clean[subkey] = subvalue[:128] if isinstance(subvalue, str) else subvalue
                if clean:
                    selected[key] = clean
            elif type(value) in (str, int, float, bool) and (not isinstance(value, float) or math.isfinite(value)):
                selected[key] = value[:32] if isinstance(value, str) else value
        with self._lock:
            if (not self._settings['enabled'] or not self._receiver_active or
                    self._credentials_rejected or source != self._receiver_format):
                return False
            existing_for_icao = self._queue.get(selected['icao'])
            if existing_for_icao is not None and existing_for_icao['timestamp'] >= selected['timestamp']:
                return True
            if existing_for_icao is None and len(self._queue) >= MAX_QUEUE:
                self._state, self._message = 'backpressure', 'Plane Finder upload queue is full; newest observations were skipped.'
                return False
            self._queue[selected['icao']] = selected
            self._queue.move_to_end(selected['icao'])
            self._wake.set()
            return True

    def metadata_for(self, icao, callsign=None):
        key = _normalise_icao(icao)
        if key is None:
            return None
        with self._lock:
            self._purge_metadata_locked()
            value = self._metadata.get(key)
            if value and callsign is not None:
                current_callsign = callsign.strip() if isinstance(callsign, str) else ''
                if value.get('encounter_callsign', '').casefold() != current_callsign.casefold():
                    return None
            return copy.deepcopy(value) if value else None

    def attach_display_metadata(self, aircraft):
        """Join one receiver snapshot without putting provider data into the receiver store."""
        with self._lock:
            if not self._metadata or not self._receiver_active or not self._settings['receive_metadata']:
                return aircraft
            self._purge_metadata_locked()
            result = []
            for row in aircraft:
                metadata = self._metadata.get(row.get('icao'))
                callsign = (row.get('callsign') or '').strip().casefold()
                if metadata and metadata.get('encounter_callsign', '').casefold() == callsign:
                    row = {**row, 'planefinder': dict(metadata)}
                result.append(row)
            return result

    def _purge_metadata_locked(self):
        now = self._clock()
        expired = [key for key, value in self._metadata.items() if value['expires_at'] <= now]
        for key in expired:
            del self._metadata[key]

    def _prepare_metadata(self, rows, sent_batch, received_at):
        valid = []
        encounters: dict[str, tuple[float, str]] = {}
        for observation in sent_batch:
            address = observation['icao']
            if address not in encounters or observation['timestamp'] > encounters[address][0]:
                callsign = observation.get('callsign')
                encounters[address] = (observation['timestamp'], callsign.strip() if isinstance(callsign, str) else '')
        if isinstance(rows, list):
            for row in rows[:MAX_BATCH]:
                item = _metadata_record(row, received_at)
                if item and item['icao'] in encounters:
                    item['encounter_callsign'] = encounters[item['icao']][1]
                    valid.append(item)
        return valid

    def _apply_metadata_locked(self, valid, received_at):
        if not self._settings['receive_metadata']:
            return 0
        for item in valid:
            self._metadata[item['icao']] = item
        while len(self._metadata) > MAX_METADATA:
            oldest = min(self._metadata, key=lambda key: self._metadata[key]['received_at'])
            del self._metadata[oldest]
        if valid:
            self._last_metadata_at = received_at
        return len(valid)

    def _accept_metadata(self, rows, sent_batch):
        received_at = self._clock()
        valid = self._prepare_metadata(rows, sent_batch, received_at)
        with self._lock:
            return self._apply_metadata_locked(valid, received_at)

    def _ensure_worker_locked(self):
        if (self._worker is not None and self._worker.is_alive() and
                self._worker_cancel is not None and not self._worker_cancel.is_set()):
            return
        cancel = threading.Event()
        self._worker_cancel = cancel
        self._worker = threading.Thread(target=self._run, args=(cancel,), name='PlaneFinderSender', daemon=True)
        self._worker.start()

    def _cancel_worker_locked(self):
        if self._worker_cancel is not None:
            self._worker_cancel.set()
        self._wake.set()

    def _drain_queue(self):
        self._queue.clear()

    def _log_delivery_change(self):
        # Only log changes in delivery outcome. Never log the request or response body.
        outcome = (self._state, self._error_cause)
        if self._log_event and outcome != self._last_delivery_event:
            self._last_delivery_event = outcome
            try:
                self._log_event(self._message)
            except OSError:
                pass  # A local log failure must not interrupt uploads.

    def _run(self, cancel):
        while not cancel.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            if cancel.is_set():
                break
            with self._lock:
                if not self._settings['enabled'] or not self._receiver_active or self._credentials_rejected:
                    continue
                if self._transport_factory is None:
                    self._state, self._message = 'unavailable', 'Plane Finder transport is not available.'
                    self._cancel_worker_locked()
                    continue
                if time.monotonic() < self._next_retry:
                    continue
                batch: list[dict[str, object]] = []
                now = self._clock()
                while self._queue and len(batch) < MAX_BATCH:
                    _, observation = self._queue.popitem(last=False)
                    if now - MAX_OBSERVATION_AGE <= observation['timestamp'] <= now + 5:
                        batch.append(observation)
                denial = self._pending_denial
                if not batch and denial is None:
                    continue
                code = self._share_code()
                context = self._receiver_location, self._receiver_format
                settings = copy.deepcopy(self._settings)
                if denial is None:
                    self._state, self._message = 'sending', 'Sending live receiver observations.'
                generation = self._generation
                transport = self._transport
            if not code:
                with self._lock:
                    self._state, self._message = 'error', 'Plane Finder share code is unavailable.'
                continue
            try:
                if transport is None:
                    transport = self._transport_factory(code)
                    with self._lock:
                        if generation != self._generation or cancel.is_set():
                            continue
                        self._transport = transport
                if denial is not None:
                    confirmed = transport.confirm_station(context[0])
                    with self._lock:
                        if generation != self._generation or cancel.is_set():
                            continue
                        self._pending_denial = None
                        if confirmed is not True:
                            self._pause_denied(denial, 'The saved station code could not be confirmed.')
                        else:
                            self._state = 'connecting'
                            self._error_cause = None
                            self._message = 'Plane Finder confirmed the saved station code. Waiting for fresh observations.'
                            self._log_delivery_change()
                    continue
                result = transport.submit_observations(
                    batch, receiver_location=context[0], receiver_format=context[1])
                metadata = getattr(result, 'metadata', None)
                sent = getattr(result, 'sent_count', len(batch))
                status_code = getattr(result, 'status_code', None)
                accepted = getattr(result, 'accepted', True)
                retry_after = getattr(result, 'retry_after', None)
                received_at = self._clock()
                valid_metadata = self._prepare_metadata(metadata, batch, received_at) if settings['receive_metadata'] else []
                with self._lock:
                    if (generation != self._generation or cancel.is_set() or
                            not self._settings['enabled'] or not self._receiver_active):
                        continue
                    if status_code == 429:
                        delay = self._retry_delay(retry_after, 60, settings['interval_seconds'])
                        self._next_retry = time.monotonic() + delay
                        self._state, self._message = 'retrying', f'Plane Finder rate limited uploads; retrying in {delay} seconds.'
                        self._error_cause = 'rate_limited'
                        self._log_delivery_change()
                        self._drain_queue()
                        continue
                    if status_code == 0 and sent == 0:
                        self._next_retry = time.monotonic() + settings['interval_seconds']
                        self._state, self._message = 'waiting', 'No uploadable observations were available.'
                        self._drain_queue()
                        continue
                    if accepted is False or not 200 <= (status_code or 200) < 300:
                        raise PlaneFinderTransportError('Plane Finder did not accept the batch.',
                                                       status_code=status_code, retry_after=retry_after)
                    accepted_metadata = self._apply_metadata_locked(valid_metadata, received_at)
                    self._sent += max(0, min(len(batch), int(sent)))
                    self._last_sent_at = self._clock()
                    self._can_confirm_station = True
                    self._failures = 0
                    delay = self._retry_delay(retry_after, settings['interval_seconds'], settings['interval_seconds'])
                    self._next_retry = time.monotonic() + delay
                    self._error_cause = None
                    self._credentials_rejected = False
                    self._state = 'connected'
                    self._message = f'Sent {min(len(batch), int(sent))} receiver observations; received {accepted_metadata} aircraft details.'
                    self._log_delivery_change()
            except Exception as error:
                with self._lock:
                    if generation != self._generation or cancel.is_set():
                        continue
                    self._transport = None
                    status_code = getattr(error, 'status_code', getattr(error, 'http_status', None))
                    if denial is not None:
                        self._pending_denial = None
                        self._pause_denied(denial, 'The station code check did not complete.')
                        continue
                    if status_code in (401, 403) or getattr(error, 'credentials_rejected', False):
                        if self._can_confirm_station and status_code in (401, 403):
                            self._can_confirm_station = False
                            self._pending_denial = status_code
                            delay = self._retry_delay(getattr(error, 'retry_after', None), 300, settings['interval_seconds'])
                            self._next_retry = time.monotonic() + delay
                            self._state, self._error_cause = 'retrying', 'checking_station'
                            self._message = (f'Plane Finder denied the upload (HTTP {status_code}). Uploads paused. '
                                             f'The saved station code will be checked in {delay} seconds.')
                            self._drain_queue()
                            self._log_delivery_change()
                        else:
                            self._pause_denied(status_code, 'Check the station in your Plane Finder account.')
                        continue
                    self._failures += 1
                    delay = min(300, 15 * (2 ** min(self._failures - 1, 4)))
                    retry_after = getattr(error, 'retry_after', None)
                    delay = self._retry_delay(retry_after, delay, settings['interval_seconds'])
                    self._next_retry = time.monotonic() + delay
                    self._state = 'retrying'
                    self._message = (f'Plane Finder rate limited uploads; retrying in {delay} seconds.'
                                     if status_code == 429 else
                                     f'Plane Finder connection failed; retrying in {delay} seconds.')
                    cause = 'rate_limited' if status_code == 429 else type(error).__name__
                    if type(status_code) is int and 100 <= status_code <= 599 and status_code != 429:
                        self._message = f'Plane Finder did not accept the upload (HTTP {status_code}). Retrying fresh observations in {delay} seconds.'
                        cause = f'upload_http_{status_code}'
                    self._error_cause = cause[:64] if cause.isascii() and cause.replace('_', '').isalnum() else 'transport_error'
                    self._drain_queue()
                    self._log_delivery_change()

    def _pause_denied(self, status_code, detail):
        self._credentials_rejected = True
        self._next_retry = float('inf')
        self._state, self._error_cause = 'rejected', 'credentials_rejected'
        status = f' (HTTP {status_code})' if status_code in (401, 403) else ''
        self._message = f'Plane Finder denied the upload{status}. {detail} Save Plane Finder settings to retry.'
        self._drain_queue()
        self._log_delivery_change()

    @staticmethod
    def _retry_delay(provider_delay, local_delay, minimum_interval):
        delay = max(float(local_delay), float(minimum_interval))
        if isinstance(provider_delay, (int, float)) and not isinstance(provider_delay, bool) and math.isfinite(provider_delay):
            delay = max(delay, float(provider_delay))
        return max(0, int(math.ceil(delay)))

    def stop(self):
        with self._lock:
            self._generation += 1
            self._cancel_worker_locked()
            self._transport = None
            self._drain_queue()
            if self._settings['enabled']:
                self._state, self._message = 'paused', 'Plane Finder sender stopped.'

