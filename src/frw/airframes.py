"""Airframes account settings and lifecycle of the station's additional radios."""
import base64
import json
import os
import threading
from pathlib import Path

from .airframes_lookup import AirframesLookup
from .config import ConfigError, protect
from .marine_exchange import MarineExchange
from .ship_panel import describe_tracks


class AirframesService:
    def __init__(self, directory, bundle, *, reserved_devices, device_inventory, receiver_lock, live_allowed=lambda: True,
                 ship_alert=None, station=lambda: (None, None)):
        from .airframes_catalog import AirframesCatalogClient
        from .airframes_upload import AirframesUpload
        from .radio_decoders import decoder_catalog, resolve_decoder, stable_backend_available
        from .radio_sources import RadioSources

        self._lock = threading.RLock()
        self._receiver_lock = receiver_lock
        self._path = Path(directory) / 'airframes-settings.json'
        self._key = ''
        self._sealed_key = ''
        self._revision = 0
        self.share_enabled = False
        self.lookup_enabled = True
        self.settings_error = ''
        try:
            if self._path.is_file():
                saved = json.loads(self._path.read_text(encoding='utf-8'))
                if not isinstance(saved, dict):
                    raise ValueError('Invalid Airframes settings.')
                share_enabled = saved.get('share_enabled', False)
                lookup_enabled = saved.get('lookup_enabled', True)
                self._sealed_key = saved.get('protected_key', '')
                if (type(share_enabled) is not bool or type(lookup_enabled) is not bool
                        or not isinstance(self._sealed_key, str)):
                    raise ValueError('Invalid Airframes settings.')
                self.share_enabled = share_enabled
                self.lookup_enabled = lookup_enabled
                if self._sealed_key:
                    self._key = protect(base64.b64decode(self._sealed_key, validate=True), True).decode('ascii')
        except (OSError, ValueError, TypeError, AttributeError):
            self.settings_error = 'Airframes settings could not be read. Review the sharing settings and replace the API key.'
            self.share_enabled = self.lookup_enabled = False
            self._key = self._sealed_key = ''
        self.lookup = AirframesLookup(self._key, enabled=self.lookup_enabled)
        self.catalog_client = AirframesCatalogClient()
        self.uploader = AirframesUpload()
        self.marine = MarineExchange(Path(directory))
        self.live_allowed = live_allowed
        self.station = station
        self.sources = RadioSources(directory, bundle=bundle, reserved_devices=reserved_devices,
                                    device_inventory=device_inventory,
                                    device_key_supported=lambda: stable_backend_available(bundle),
                                    decoder_catalog=decoder_catalog, decoder_resolver=resolve_decoder,
                                    marine_output=self._marine_output,
                                    ship_alert=lambda report: ship_alert(report) if ship_alert and self.live_allowed() else None,
                                    share=self.uploader.submit, sharing_enabled=lambda: self.share_enabled)

    def _marine_output(self, source, lines):
        if self.live_allowed():
            self.marine.submit(source, lines)

    def marine_status(self, selected=''):
        if not self.live_allowed():
            return {'tracks': [], 'messages': [], 'fixes': [], 'profiles': [], 'active': 0,
                    'provider': 'Shipping is paused during playback and practice.', 'remote': 0}
        feed = self.marine.overlay(self.sources.shipping(selected))
        describe_tracks(feed, self.station(), selected)
        return feed

    def configure_marine(self, changes):
        with self._lock:
            if self.sources.running:
                raise ConfigError('Stop radio sources before changing partner feeds.')
            profiles = self.sources.settings()['profiles']
            allowed = {row['id'] for row in profiles if row['enabled'] and row['protocol'] == 'ais'
                       and row['source'] == 'serial'}
            return self.marine.configure(changes, allowed)

    def _check_shared_sources(self, previous, proposed) -> None:
        assigned = {target['source'] for target in self.marine.settings()['destinations'].values()
                    if target['enabled']}
        if not assigned:
            return

        def ports(profiles):
            if not isinstance(profiles, list):
                raise ConfigError('Provide a list of radio sources.')
            return {item['id']: item.get('serial_port') for item in profiles
                    if isinstance(item, dict) and item.get('id') in assigned and item.get('enabled')
                    and item.get('protocol') == 'ais' and item.get('source') == 'serial'}

        before = ports(previous)
        if before.keys() != assigned or before != ports(proposed):
            raise ConfigError('Disable partner sharing in Shipping before changing or removing an assigned AIS source.')

    def preferences(self):
        with self._lock:
            return {'share_enabled': self.share_enabled, 'lookup_enabled': self.lookup_enabled,
                    'has_api_key': bool(self._key), 'settings_error': self.settings_error,
                    'lookup_revision': self._revision}

    def selection_status(self):
        with self._lock:
            return {'lookup_enabled': self.lookup_enabled,
                    'lookup_revision': self._revision, 'sources_running': self.sources.running,
                    'source_revision': self.sources.selection_revision}

    def snapshot(self):
        from .radio_sources import MAX_MESSAGES
        status = self.sources.snapshot()
        reports = status['messages']
        for report in self.sources.marine_snapshot():
            if report.get('mmsi'):
                report.update(protocol='ais', profile_id=report.get('source_id', ''))
            reports.append(report)
        reports.sort(key=lambda report: report.get('received_at', 0))
        status['messages'] = reports[-MAX_MESSAGES:]
        return {'status': status, 'sharing': self.uploader.snapshot()}

    def settings(self):
        return {**self.sources.settings(), 'settings': self.preferences(), **self.snapshot()}

    def configure(self, changes):
        if set(changes) - {'profiles', 'share_enabled', 'lookup_enabled', 'api_key'}:
            raise ConfigError('Unknown Airframes setting.')
        with self._lock:
            sharing = changes.get('share_enabled', self.share_enabled)
            lookup = changes.get('lookup_enabled', self.lookup_enabled)
            if type(sharing) is not bool or type(lookup) is not bool:
                raise ConfigError('Select a valid sharing and aircraft lookup setting.')
            key = changes.get('api_key', self._key)
            if not isinstance(key, str) or len(key) > 4096 or not all(33 <= ord(c) <= 126 for c in key):
                raise ConfigError('Enter a valid Airframes API key.')
            if self.sources.running and (sharing != self.share_enabled or
                                         'profiles' in changes and changes['profiles'] != self.sources.settings()['profiles']):
                raise ConfigError('Stop the radio sources before changing receiver profiles or station sharing.')
            sealed = self._sealed_key
            if 'api_key' in changes:
                sealed = base64.b64encode(protect(key.encode('ascii'))).decode('ascii') if key else ''
            settings_changed = (sharing, lookup, sealed) != (self.share_enabled, self.lookup_enabled, self._sealed_key)
            previous_profiles = self.sources.settings()['profiles'] if 'profiles' in changes else None
            if previous_profiles is not None and previous_profiles != changes['profiles']:
                self._check_shared_sources(previous_profiles, changes['profiles'])
                self.sources.configure(changes['profiles'])
            if settings_changed or self.settings_error:
                saved = {'share_enabled': sharing, 'lookup_enabled': lookup, 'protected_key': sealed}
                temp = self._path.with_suffix('.tmp')
                try:
                    temp.write_text(json.dumps(saved), encoding='utf-8')
                    os.replace(temp, self._path)
                except OSError:
                    if previous_profiles is not None and previous_profiles != changes['profiles']:
                        self.sources.configure(previous_profiles)
                    raise
                finally:
                    temp.unlink(missing_ok=True)
                if (lookup, key) != (self.lookup_enabled, self._key):
                    self._revision += 1
                self._sealed_key, self._key = sealed, key
                self.lookup_enabled, self.share_enabled = lookup, sharing
                self.settings_error = ''
                self.lookup.configure(key, enabled=lookup)
        return self.settings()

    def query(self, operation, params):
        with self._lock:
            key, revision = self._key, self._revision
        result = self.catalog_client.query(operation, params, key)
        with self._lock:
            if revision != self._revision:
                return {'state': 'error', 'message': 'The Airframes account settings changed.'}
        return result

    def start(self):
        with self._receiver_lock, self._lock:
            if self.share_enabled:
                self.uploader.start()
            try:
                if self.live_allowed():
                    self.marine.start()
                self.sources.start()
            except Exception:
                if not self.sources.running:
                    self.marine.stop()
                    self.uploader.stop()
                raise
        return self.snapshot()

    def stop(self):
        with self._receiver_lock, self._lock:
            try:
                self.sources.stop()
            finally:
                try:
                    self.marine.stop()
                finally:
                    self.uploader.stop()
        return self.snapshot()
