"""South Australia-locked ResponseWatch SA feed projection and opt-in publisher."""
from __future__ import annotations

import datetime as dt
import json
import math
import threading
import time
import urllib.error
import urllib.request

from .aircraft_symbols import aircraft_symbol
from .display import is_emergency

SA_BOUNDS = {
    'min_lat': -38.2,
    'max_lat': -25.9,
    'min_lon': 128.9,
    'max_lon': 141.1,
}

_EMERGENCY_SQUAWKS = {'7500', '7600', '7700'}


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def in_sa_bounds(latitude, longitude) -> bool:
    """Return True only when coordinates are finite and inside South Australia."""
    if not (_finite(latitude) and _finite(longitude)):
        return False
    return (SA_BOUNDS['min_lat'] <= float(latitude) <= SA_BOUNDS['max_lat']
            and SA_BOUNDS['min_lon'] <= float(longitude) <= SA_BOUNDS['max_lon'])


def _infer_flow(row: dict) -> str:
    if row.get('on_ground') is True:
        return 'ground'
    vrate = row.get('vertical_rate_fpm')
    alt = row.get('altitude_ft')
    if _finite(vrate) and _finite(alt) and float(alt) <= 18000:
        if float(vrate) <= -300:
            return 'arrival'
        if float(vrate) >= 300:
            return 'departure'
    return 'enroute'


def _sanitize_trail(raw_trail) -> list[list[float]]:
    if not isinstance(raw_trail, (list, tuple)):
        return []
    out: list[list[float]] = []
    for pt in raw_trail[-80:]:
        if isinstance(pt, (list, tuple)) and len(pt) >= 2 and in_sa_bounds(pt[0], pt[1]):
            out.append([round(float(pt[0]), 5), round(float(pt[1]), 5)])
    return out


def _sanitize_history(raw_history, max_items: int = 120) -> list[list[float]]:
    if not isinstance(raw_history, (list, tuple)):
        return []
    out: list[list[float]] = []
    for item in raw_history[-max_items:]:
        if isinstance(item, (list, tuple)) and len(item) >= 2 and _finite(item[0]) and _finite(item[1]):
            out.append([float(item[0]), float(item[1])])
    return out


def _sanitize_aircraft(row: dict) -> dict | None:
    if not isinstance(row, dict):
        return None
    lat = row.get('latitude')
    lon = row.get('longitude')
    if not in_sa_bounds(lat, lon):
        return None

    icao = str(row.get('icao') or '').strip().upper()[:12]
    if not icao:
        return None
    squawk = str(row.get('squawk') or '').strip()[:8]
    pf = row.get('planefinder') if isinstance(row.get('planefinder'), dict) else {}
    af = row.get('airframes') if isinstance(row.get('airframes'), dict) else {}

    symbol = str(row.get('symbol') or aircraft_symbol(row) or 'unknown')
    emergency = bool(row.get('emergency') or is_emergency(row) or squawk in _EMERGENCY_SQUAWKS)
    flow = str(row.get('flow') or _infer_flow(row))

    return {
        'icao': icao,
        'callsign': str(row.get('callsign') or '').strip()[:16],
        'latitude': round(float(lat), 5),
        'longitude': round(float(lon), 5),
        'altitude_ft': round(float(row['altitude_ft']), 1) if _finite(row.get('altitude_ft')) else None,
        'groundspeed_kt': round(float(row['groundspeed_kt']), 1) if _finite(row.get('groundspeed_kt')) else None,
        'track': round(float(row['track']) % 360.0, 1) if _finite(row.get('track')) else None,
        'vertical_rate_fpm': round(float(row['vertical_rate_fpm']), 1) if _finite(row.get('vertical_rate_fpm')) else None,
        'squawk': squawk,
        'on_ground': bool(row.get('on_ground', False)),
        'symbol': symbol,
        'flow': flow,
        'emergency': emergency,
        'conflict': str(row.get('conflict') or ''),
        'trail': _sanitize_trail(row.get('trail')),
        'messages': int(row['messages']) if isinstance(row.get('messages'), int) else 0,
        'seen_s': round(float(row['seen_s']), 1) if _finite(row.get('seen_s')) else 0.0,
        'source': str(row.get('source') or 'local_receiver')[:40],
        'registration': str(row.get('registration') or pf.get('registration') or af.get('registration') or '').strip()[:16],
        'aircraft_type': str(row.get('aircraft_type') or pf.get('type') or af.get('type') or '').strip()[:24],
        'flight_number': str(row.get('flight_number') or pf.get('flight_number') or af.get('flight_number') or '').strip()[:16],
        'origin': str(row.get('origin') or pf.get('origin') or af.get('origin') or '').strip()[:12],
        'destination': str(row.get('destination') or pf.get('destination') or af.get('destination') or '').strip()[:12],
        'altitude_history': _sanitize_history(row.get('altitude_history')),
        'speed_history': _sanitize_history(row.get('speed_history')),
    }


def _sanitize_flarm(track: dict, now_ts: float) -> dict | None:
    if not isinstance(track, dict):
        return None
    lat = track.get('latitude')
    lon = track.get('longitude')
    if not in_sa_bounds(lat, lon):
        return None
    expires_at = track.get('expires_at')
    if _finite(expires_at) and float(expires_at) <= now_ts:
        return None
    return {
        'id': str(track.get('id') or '')[:24],
        'callsign': str(track.get('callsign') or '').strip()[:16],
        'registration': str(track.get('registration') or '').strip()[:16],
        'latitude': round(float(lat), 5),
        'longitude': round(float(lon), 5),
        'altitude_ft': round(float(track['altitude_ft']), 1) if _finite(track.get('altitude_ft')) else None,
        'track': round(float(track['track']) % 360.0, 1) if _finite(track.get('track')) else None,
        'expires_at': float(expires_at) if _finite(expires_at) else None,
    }


def build_sa_feed_snapshot(
    status: dict | None,
    config: dict | None = None,
    *,
    weather: dict | None = None,
    now_ts: float | None = None,
) -> dict:
    """Build a South Australia-locked, public-safe Flight Radar snapshot."""
    ts = float(now_ts) if _finite(now_ts) else time.time()
    raw_status = status if isinstance(status, dict) else {}
    raw_aircraft = raw_status.get('aircraft') if isinstance(raw_status.get('aircraft'), list) else []

    sa_aircraft: list[dict] = []
    without_coords = 0
    for row in raw_aircraft:
        if isinstance(row, dict) and not (_finite(row.get('latitude')) and _finite(row.get('longitude'))):
            without_coords += 1
            continue
        cleaned = _sanitize_aircraft(row)
        if cleaned is not None:
            sa_aircraft.append(cleaned)

    raw_flarm = (raw_status.get('flarm') or {}).get('tracks') if isinstance(raw_status.get('flarm'), dict) else []
    sa_flarm: list[dict] = []
    if isinstance(raw_flarm, list):
        for track in raw_flarm:
            cleaned_flarm = _sanitize_flarm(track, ts)
            if cleaned_flarm is not None:
                sa_flarm.append(cleaned_flarm)

    station = None
    if isinstance(config, dict) and in_sa_bounds(config.get('latitude'), config.get('longitude')):
        station = {
            'latitude': round(float(config['latitude']), 4),
            'longitude': round(float(config['longitude']), 4),
        }

    unassessed = sum(1 for item in sa_aircraft if not item['conflict'])

    return {
        'schemaVersion': 1,
        'region': 'SA',
        'bounds': dict(SA_BOUNDS),
        'publishedAt': dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).isoformat().replace('+00:00', 'Z'),
        'station': station,
        'stats': {
            'positioned': len(sa_aircraft),
            'withoutCoordinates': without_coords,
            'unassessed': unassessed,
            'flarmTracks': len(sa_flarm),
            'messagesPerSecond': round(float(raw_status.get('messages_per_second') or 0.0), 1),
            'receiverState': str(raw_status.get('state') or 'stopped')[:32],
        },
        'aircraft': sa_aircraft,
        'flarmTracks': sa_flarm,
        'weather': weather if isinstance(weather, dict) else None,
    }


class ResponseWatchFeedPublisher:
    """Opt-in background HTTPS publisher for ResponseWatch SA."""

    def __init__(self, endpoint: str = '', token: str = '', interval_s: float = 5.0, enabled: bool = False):
        self.endpoint = str(endpoint or '').strip()
        self.token = str(token or '').strip()
        self.interval_s = max(2.0, min(60.0, float(interval_s or 5.0)))
        self.enabled = bool(enabled and self.endpoint.startswith('https://'))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_push_at: float | None = None
        self.last_error: str = ''

    def push_once(self, snapshot: dict, *, opener=urllib.request.urlopen) -> bool:
        if not self.enabled or not self.endpoint.startswith('https://'):
            return False
        body = json.dumps(snapshot, separators=(',', ':')).encode('utf-8')
        headers = {'Content-Type': 'application/json'}
        if self.token:
            headers['Authorization'] = f'Bearer {self.token}'
        req = urllib.request.Request(self.endpoint, data=body, headers=headers, method='POST')
        try:
            with opener(req, timeout=8.0) as resp:
                if 200 <= getattr(resp, 'status', 200) < 300:
                    self.last_push_at = time.time()
                    self.last_error = ''
                    return True
                self.last_error = f'HTTP {getattr(resp, "status", "error")}'
                return False
        except (urllib.error.URLError, OSError, ValueError) as exc:
            self.last_error = str(exc)[:180]
            return False

    def start(self, snapshot_provider) -> None:
        if not self.enabled or self._thread is not None:
            return

        def _loop():
            while not self._stop.is_set():
                try:
                    snap = snapshot_provider()
                    if snap is not None:
                        self.push_once(snap)
                except Exception as exc:  # pragma: no cover
                    self.last_error = str(exc)[:180]
                self._stop.wait(self.interval_s)

        self._thread = threading.Thread(target=_loop, name='rw-sa-feed-publisher', daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
