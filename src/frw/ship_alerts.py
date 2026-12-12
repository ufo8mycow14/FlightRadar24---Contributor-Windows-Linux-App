"""Station-local watches for newly received AIS reports, independent of map visibility."""
from __future__ import annotations

from collections import OrderedDict, deque
from collections.abc import Callable
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any
from uuid import uuid4

from .config import ConfigError
from .display import distance_bearing


DEFAULTS: dict[str, Any] = dict(enabled=False, mmsi='', radius_nm=0, speed_knots=0,
                               beacons=True, safety=True, weather=False, notices=False,
                               desktop=True, sound=False, cooldown=300)


def validate(settings: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(settings, dict) or settings.keys() != DEFAULTS.keys():
        raise ConfigError('Invalid ship alert settings.')
    for key, default in DEFAULTS.items():
        if type(settings[key]) is not type(default):
            raise ConfigError('Invalid ship alert value: ' + key)
    if not 0 <= settings['radius_nm'] <= 1000 or not 0 <= settings['speed_knots'] <= 102:
        raise ConfigError('Choose a radius up to 1,000 NM and a speed up to 102 knots.')
    if not 30 <= settings['cooldown'] <= 86400:
        raise ConfigError('Choose a cooldown between 30 and 86,400 seconds.')
    identities = settings['mmsi'].strip()
    if identities and not re.fullmatch(r'[0-9]{9}(?:\s*,\s*[0-9]{9}){0,99}', identities):
        raise ConfigError('Enter up to 100 nine-digit MMSIs, separated by commas.')
    settings = {**settings, 'mmsi': ','.join(dict.fromkeys(item.strip() for item in identities.split(',')))}
    if settings['enabled'] and not any(settings[key] for key in ('mmsi', 'radius_nm', 'speed_knots', 'beacons', 'safety', 'weather', 'notices')):
        raise ConfigError('Choose at least one ship watch or message category.')
    return settings


class ShipAlerts:
    def __init__(self, directory: Path, station: Callable[[], tuple[float | None, float | None]],
                 quiet: Callable[[float], bool]) -> None:
        self._lock = threading.RLock()
        self._path = directory / 'marine.private-alerts.json'
        self._station = station
        self._quiet = quiet
        self._settings = DEFAULTS.copy()
        self._revision = uuid4().hex
        self._events: deque[dict[str, Any]] = deque(maxlen=50)
        self._recent: deque[float] = deque()
        self._last: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._active: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._suppressed = 0
        self._blocked = False
        try:
            if self._path.exists():
                self._settings = validate(json.loads(self._path.read_text(encoding='utf-8')))
        except (OSError, ValueError, TypeError):
            self._blocked = True
        self._watch = set(self._settings['mmsi'].split(','))

    def settings(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._settings, revision=self._revision, blocked=self._blocked,
                        has_station=None not in self._station())

    def configure(self, changes: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._blocked:
                raise ConfigError('Ship alert preferences could not be read. The saved file was not changed.')
            if not isinstance(changes, dict) or changes.get('revision') != self._revision:
                raise ConfigError('Ship alerts changed. Reload before saving.')
            settings = validate({**self._settings, **{key: value for key, value in changes.items() if key != 'revision'}})
            if settings['enabled'] and settings['radius_nm'] and None in self._station():
                raise ConfigError('Set the receiver latitude and longitude before enabling range alerts.')
            self._path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, name = tempfile.mkstemp(dir=self._path.parent, prefix='marine.private-alerts-')
            try:
                with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                    json.dump(settings, stream)
                os.replace(name, self._path)
            finally:
                Path(name).unlink(missing_ok=True)
            self._settings = settings
            self._watch = set(settings['mmsi'].split(','))
            self._revision = uuid4().hex
            self._active.clear()
            return self.settings()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(events=deepcopy(list(self._events)), enabled=self._settings['enabled'],
                        suppressed=self._suppressed, blocked=self._blocked)

    def acknowledge(self, identity: str) -> dict[str, Any]:
        with self._lock:
            if not any(event['id'] == identity for event in self._events):
                raise ConfigError('That ship alert is no longer in the session list.')
            for event in self._events:
                event['acknowledged'] = True
                if event['id'] == identity:
                    break
            return self.snapshot()

    def observe(self, row: dict[str, Any]) -> None:
        with self._lock:
            settings = self._settings
            if not settings['enabled'] or row.get('own_vessel') or row.get('data_source') != 'AIS':
                return
            now = time.time()
            if not 0 <= now - row['received_at'] <= 30:
                return
            identity = row['mmsi']
            if settings['beacons'] and row.get('emergency'):
                self._match(identity, 'Beacon', str(row['emergency']) + ' identity received', now)
            if identity in self._watch:
                self._match(identity, 'Watchlist', 'Watched MMSI received', now)
            category = row['category']
            if category in ('Safety', 'Notices', 'Weather') and settings[category.lower()]:
                self._match(identity, category, str(row.get('summary') or row.get('text') or row['title']), now, repeat=True)
            if row['message_type'] not in (1, 2, 3, 18, 19, 27) or row.get('position_received_at') != row['received_at']:
                return
            if settings['radius_nm']:
                vector = distance_bearing(self._station(), row)
                if vector:
                    self._match(identity, 'Range', f'{vector[0]:.1f} NM from receiver' if vector[0] <= settings['radius_nm'] else '', now)
            speed = row.get('speed_over_ground_knots')
            if settings['speed_knots'] and speed is not None:
                self._match(identity, 'Speed', f'{speed:g} kt over ground' if speed >= settings['speed_knots'] else '', now)

    def _match(self, identity: str, rule: str, detail: str, now: float, *, repeat: bool = False) -> None:
        key = (identity, rule)
        if not detail:
            self._active.pop(key, None)
            return
        tick = time.monotonic()
        if not repeat:
            previous = self._active.get(key)
            if previous is not None and tick - previous < 600:
                self._active[key] = tick
                self._active.move_to_end(key)
                return
        if key in self._last and tick - self._last[key] < self._settings['cooldown']:
            return
        while self._recent and tick - self._recent[0] >= 60:
            self._recent.popleft()
        if len(self._recent) >= 20:
            self._suppressed += 1
            return
        if not repeat:
            self._active[key] = tick
            self._active.move_to_end(key)
            if len(self._active) > 20000:
                self._active.popitem(last=False)
        self._recent.append(tick)
        self._last[key] = tick
        self._last.move_to_end(key)
        if len(self._last) > 20000:
            self._last.popitem(last=False)
        channels = [channel for channel in ('desktop', 'sound') if self._settings[channel]]
        self._events.append(dict(id=uuid4().hex, rule=rule, mmsi=identity, received_at=now,
                                 time=datetime.fromtimestamp(now, timezone.utc).strftime('%H:%M:%S UTC'),
                                 title=f'Ship alert · {rule} · {identity}', body=' '.join(detail.split())[:180],
                                 channels=channels, quiet=self._quiet(now), acknowledged=False))
