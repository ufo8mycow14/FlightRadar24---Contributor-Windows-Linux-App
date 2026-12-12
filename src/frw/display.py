"""Display preferences and aviation formatting derived only from received data.

Pure helpers: no Qt, no network, no invented aircraft metadata. Every value
shown by these formatters comes from a field the receiver actually decoded;
missing or non-finite values render as an explicit placeholder.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any, TypeGuard

from .aircraft_symbols import FIREFIGHTING_ROLES, firefighting_role, symbol_label
import math
import html
import time
from .aircraft import distance_nm
from .config import ConfigError

Station = tuple[float | None, float | None] | None

DISPLAY_DEFAULT: dict[str, Any] = {
    'units': 'aviation',          # 'aviation' (ft / kt / NM) or 'metric' (m / km/h / km)
    'map_style': 'road',
    'map_labels': 'callsign',     # legacy presets or custom
    'map_label_fields': ['callsign', 'altitude', 'groundspeed'],
    'aircraft_hover': True,
    'aviation_waypoints': False,
    'airport_paths': False,
    'weather_card': False,
    'conflict_enabled': True,
    'conflict_flash': True,
    'range_rings': True,          # station-centred range rings on the map
    'follow_selected': False,     # keep the selected aircraft centred on the map
    'cardinals': True,            # N/E/S/W compass and range-ring cardinal labels
    'emergency_flash': True,      # flash emergency aircraft red on the map (off = steady red)
    'north_reference': 'true',    # 'true' or 'magnetic' for bearings/compass
    'magnetic_variation': 0.0,    # degrees, east positive, user-entered from a chart
}
NORTH_REFERENCES = ('true', 'magnetic')
UNITS = ('aviation', 'metric')
MAP_LABELS = ('callsign', 'detailed', 'none', 'custom')
MAP_LABEL_FIELDS = ('callsign', 'icao', 'altitude', 'groundspeed', 'track', 'vertical_rate', 'squawk', 'distance', 'seen')
EMERGENCY_SQUAWKS = {
    '7500': 'Unlawful interference (squawk 7500)',
    '7600': 'Radio failure (squawk 7600)',
    '7700': 'General emergency (squawk 7700)',
}
PLACEHOLDER = '—'
FT_PER_M = 3.280839895
KM_PER_NM = 1.852
KMH_PER_KT = 1.852


def validate_display(value: object) -> dict[str, Any]:
    if value is None:
        value = {}
    if not isinstance(value, dict) or set(value) - set(DISPLAY_DEFAULT):
        raise ConfigError('Invalid display preferences.')
    c = {**DISPLAY_DEFAULT, **value}
    if c['units'] not in UNITS:
        raise ConfigError('Choose aviation or metric display units.')
    if c['map_style'] not in ('road', 'aerial'):
        raise ConfigError('Unknown map layer.')
    c['map_style'] = 'road'
    if c['map_labels'] not in MAP_LABELS:
        raise ConfigError('Choose a map label style.')
    for key in ('range_rings', 'follow_selected', 'cardinals', 'emergency_flash', 'aircraft_hover', 'conflict_enabled', 'conflict_flash', 'aviation_waypoints', 'airport_paths', 'weather_card'):
        if type(c[key]) is not bool:
            raise ConfigError(key + ' must be true or false.')
    fields = c['map_label_fields']
    if not isinstance(fields, (list, tuple)) or any(not isinstance(v, str) or v not in MAP_LABEL_FIELDS for v in fields):
        raise ConfigError('Choose supported map label fields.')
    c['map_label_fields'] = list(dict.fromkeys(fields))
    if c['north_reference'] not in NORTH_REFERENCES:
        raise ConfigError('Choose true or magnetic north for bearings and the compass.')
    variation = c['magnetic_variation']
    if isinstance(variation, bool) or not isinstance(variation, (int, float)) or not math.isfinite(variation) or not -30 <= variation <= 30:
        raise ConfigError('Magnetic variation: enter degrees from -30 to 30 (east positive).')
    c['magnetic_variation'] = float(variation)
    return c


def _number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def flight_level(altitude_ft: object) -> int | None:
    """Approximate flight level (altitude in hundreds of feet), or None.

    Broadcast barometric altitude is pressure-based; at and above 10,000 ft the
    FL form is the customary shorthand. Below that, plain feet are clearer and
    avoid implying a standard-pressure reference the receiver cannot confirm.
    """
    if not _number(altitude_ft) or altitude_ft < 10000:
        return None
    return int(round(altitude_ft / 100.0))


def format_altitude(altitude_ft: object, units: str = 'aviation') -> str:
    if not _number(altitude_ft):
        return PLACEHOLDER
    if units == 'metric':
        return f'{round(altitude_ft / FT_PER_M):,} m'
    text = f'{round(altitude_ft):,} ft'
    level = flight_level(altitude_ft)
    return f'{text} · FL{level}' if level is not None else text


def format_speed(knots: object, units: str = 'aviation') -> str:
    if not _number(knots):
        return PLACEHOLDER
    if units == 'metric':
        return f'{round(knots * KMH_PER_KT)} km/h'
    return f'{round(knots)} kt'


def format_distance(nm: object, units: str = 'aviation') -> str:
    if not _number(nm):
        return PLACEHOLDER
    if units == 'metric':
        return f'{nm * KM_PER_NM:.0f} km' if nm >= 10 else f'{nm * KM_PER_NM:.1f} km'
    return f'{nm:.0f} NM' if nm >= 10 else f'{nm:.1f} NM'


def trend_arrow(vertical_rate_fpm: object) -> str:
    """Climb/descent glyph. Level band avoids flicker from ±small noise."""
    if not _number(vertical_rate_fpm):
        return ''
    if vertical_rate_fpm >= 100:
        return '▲'
    if vertical_rate_fpm <= -100:
        return '▼'
    return '→'


def format_vertical_rate(fpm: object, units: str = 'aviation') -> str:
    if not _number(fpm):
        return PLACEHOLDER
    arrow = trend_arrow(fpm)
    if units == 'metric':
        return f'{arrow} {fpm / FT_PER_M / 60:+.1f} m/s'.strip()
    return f'{arrow} {round(fpm):+} ft/min'.strip()


def format_track(degrees: object) -> str:
    if not _number(degrees):
        return PLACEHOLDER
    return f'{round(degrees) % 360:03d}°'


def format_seen(seconds: object) -> str:
    if not _number(seconds) or seconds < 0:
        return PLACEHOLDER
    if seconds < 60:
        return f'{seconds:.0f} s'
    return f'{int(seconds) // 60} m {int(seconds) % 60} s'


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    """Initial great-circle bearing from point 1 to point 2, 0–359."""
    a, b = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    x = math.sin(dlon) * math.cos(b)
    y = math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(dlon)
    return round(math.degrees(math.atan2(x, y))) % 360


def distance_bearing(station: Station,
                     row: dict[str, Any]) -> tuple[float, int] | None:
    """(distance NM, bearing deg) from the station to a positioned row, else None."""
    if not station or station[0] is None or station[1] is None:
        return None
    lat, lon = row.get('latitude'), row.get('longitude')
    if not _number(lat) or not _number(lon):
        return None
    return distance_nm(station[0], station[1], lat, lon), bearing_deg(station[0], station[1], lat, lon)


def north_offset_deg(display: dict[str, Any] | None) -> float:
    """True bearing at which the chosen reference north lies (0 for true north)."""
    display = display or {}
    if display.get('north_reference') == 'magnetic':
        variation = display.get('magnetic_variation', 0.0)
        return float(variation) if _number(variation) else 0.0
    return 0.0


def display_bearing(true_degrees: object, display: dict[str, Any] | None) -> int | None:
    """Convert a true bearing to the user's chosen reference, rounded 000-359."""
    if not _number(true_degrees):
        return None
    return round(true_degrees - north_offset_deg(display)) % 360


def bearing_suffix(display: dict[str, Any] | None) -> str:
    return '°M' if (display or {}).get('north_reference') == 'magnetic' else '°T'


def emergency_text(row: dict[str, object]) -> str:
    """Human-readable emergency description for a row, or '' when none is broadcast."""
    squawk = str(row.get('squawk') or '').strip()
    if squawk in EMERGENCY_SQUAWKS:
        return EMERGENCY_SQUAWKS[squawk]
    if row.get('emergency_state') in (1, 2, 3, 4, 5, 6):
        return 'Emergency state broadcast by transponder'
    return ''


def is_emergency(row: dict[str, object]) -> bool:
    return bool(emergency_text(row))


def destination_point(latitude: float, longitude: float, bearing: float, distance: float) -> tuple[float, float]:
    """Spherical destination point; distance in NM. Used for range rings."""
    delta = distance / 3440.065
    a, theta = math.radians(latitude), math.radians(bearing)
    lat2 = math.asin(max(-1.0, min(1.0, math.sin(a) * math.cos(delta) +
                                   math.cos(a) * math.sin(delta) * math.cos(theta))))
    lon2 = math.radians(longitude) + math.atan2(math.sin(theta) * math.sin(delta) * math.cos(a),
                                                math.cos(delta) - math.sin(a) * math.sin(lat2))
    return math.degrees(lat2), (math.degrees(lon2) + 540) % 360 - 180


def sort_rows(rows: Iterable[dict[str, Any]], key: str | None, reverse: bool = False,
              station: Station = None) -> list[dict[str, Any]]:
    """Stable sort with missing values always last, in either direction."""
    if not key:
        return list(rows)

    def value(row: dict[str, Any]) -> float | str | None:
        if key in ('distance', 'bearing'):
            result = distance_bearing(station, row)
            return result[0 if key == 'distance' else 1] if result else None
        if key in ('registration', 'type'):
            metadata = row.get('planefinder')
            v = metadata.get(key) if isinstance(metadata, dict) else None
        else:
            v = row.get(key)
        if isinstance(v, str):
            return v.strip().upper() or None
        return v if _number(v) else None

    present: list[tuple[float | str, dict[str, Any]]] = []
    missing = []
    for row in rows:
        field = value(row)
        if field is None:
            missing.append(row)
        else:
            present.append((field, row))
    present.sort(key=lambda pair: (isinstance(pair[0], str), pair[0]), reverse=reverse)
    return [row for _, row in present] + missing


def quick_match(row: dict[str, Any], query: str | None) -> bool:
    """Case-insensitive substring match on received and fresh provider identity."""
    q = (query or '').strip().upper()
    if not q:
        return True
    metadata = row.get('planefinder')
    fields = [row.get('callsign'), row.get('icao'), row.get('squawk')]
    if isinstance(metadata, dict):
        fields.extend((metadata.get('registration'), metadata.get('type')))
    return any(q in str(value or '').upper() for value in fields)


def radar_label_lines(row: dict[str, Any], display: dict[str, Any], station: Station = None) -> list[str]:
    if display.get('map_labels') in ('none', 'custom'):
        return map_label_lines(row, display, station)
    identity = str(row.get('callsign') or '').strip() or str(row.get('icao') or '')
    units = display.get('units', 'aviation')
    values = []
    if row.get('on_ground') is True:
        values.append('GND')
    elif _number(row.get('altitude')):
        altitude = row['altitude']
        values.append(f'{round(altitude / FT_PER_M)} m' if units == 'metric' else f'{round(altitude)} ft')
    if _number(row.get('groundspeed')):
        values.append(format_speed(row['groundspeed'], units))
    return [identity[:32]] + (['  '.join(values)] if values else [])


def map_label_lines(row: dict[str, Any], display: dict[str, Any], station: Station = None) -> list[str]:
    """Return compact map-label text using only selected, received fields."""
    display = {**DISPLAY_DEFAULT, **(display or {})}
    mode = display.get('map_labels', 'callsign')
    fields = list(display['map_label_fields']) if mode == 'custom' else (['callsign'] if mode == 'callsign' else ['callsign', 'altitude', 'groundspeed'] if mode == 'detailed' else [])
    if mode in ('callsign', 'detailed') and not str(row.get('callsign') or '').strip():
        fields[0] = 'icao'
    identity = []
    values = []
    for field in fields:
        value = ''
        raw = row.get(field)
        if field in ('callsign', 'icao', 'squawk'): value = str(raw or '').strip()[:32]
        elif field == 'altitude': value = '' if raw is None else format_altitude(raw, display['units'])
        elif field == 'groundspeed': value = '' if raw is None else format_speed(raw, display['units'])
        elif field == 'track': value = '' if not _number(raw) else 'Trk ' + format_track(raw) + 'T'
        elif field == 'vertical_rate': value = '' if raw is None else format_vertical_rate(raw, display['units'])
        elif field == 'seen': value = '' if not _number(raw) or raw < 0 else 'Seen ' + format_seen(raw)
        elif field == 'distance':
            result = distance_bearing(station, row); value = 'Dist ' + format_distance(result[0], display['units']) if result else ''
        if field == 'squawk' and value: value = 'Sq ' + value
        if field in ('callsign','icao') and value: identity.append(value)
        elif field != 'callsign':
            if value and value != PLACEHOLDER: values.append(value[:48])
    lines = [' · '.join(identity[:2])] if identity else []
    lines.extend(' · '.join(values[i:i+3]) for i in range(0, len(values), 3))
    return lines


def aircraft_hover_html(row: dict[str, Any], display: dict[str, Any], station: Station = None,
                        conflict: dict[str, Any] | None = None) -> str:
    """Escaped bounded HTML tooltip for received aircraft and estimate context."""
    if not row or not (display or {}).get('aircraft_hover', True): return ''
    display = {**DISPLAY_DEFAULT, **(display or {})}
    identity = str(row.get('icao') or '')
    identity_label = 'FR24 flight ID' if identity.startswith('FR24:') else 'ICAO'
    labels = [('Map symbol', symbol_label(row)), ('Callsign', str(row.get('callsign') or '').strip()[:32]), (identity_label, identity.removeprefix('FR24:')[:32]),
              ('Altitude', format_altitude(row.get('altitude'), display['units']) if row.get('altitude') is not None else ''),
              ('Ground speed', format_speed(row.get('groundspeed'), display['units']) if row.get('groundspeed') is not None else ''),
              ('Track', format_track(row.get('track')) if row.get('track') is not None else ''),
              ('Vertical rate', format_vertical_rate(row.get('vertical_rate'), display['units']) if row.get('vertical_rate') is not None else ''),
              ('Squawk', str(row.get('squawk') or '').strip()[:8]), ('Received via', str(row.get('data_source') or '').strip()[:40]),
              ('Last message age', format_seen(row.get('seen')) if row.get('seen') is not None else '')]
    role = firefighting_role(row)
    if role:
        labels.insert(1, ('Firefighting role', FIREFIGHTING_ROLES[role]['tag']))
    ages = row['field_ages'] if isinstance(row.get('field_ages'), dict) else {}
    if row.get('fr24_position'):
        labels.append(('Position source', 'Flightradar24 API (no receiver position)'))
    times = row['field_times'] if isinstance(row.get('field_times'), dict) else {}
    pos_ages=[ages[k] for k in ('latitude','longitude') if _number(ages.get(k))]
    if len(pos_ages)==2: labels.append(('Position age',format_seen(max(pos_ages))))
    elif all(_number(times.get(k)) for k in ('latitude','longitude')):
        labels.append(('Position age',format_seen(max(0,time.time()-min(times['latitude'],times['longitude'])))))
    lat,lon=row.get('latitude'),row.get('longitude')
    if _number(lat) and _number(lon):labels.append(('Position',f'{lat:.5f}, {lon:.5f}'))
    if isinstance(row.get('on_ground'),bool):labels.append(('Flight state','On ground' if row['on_ground'] else 'Airborne'))
    flow = row.get('_flow')
    if flow == 'arrival':
        labels.append(('Observed flow', 'Arrival (descending · estimate)'))
    elif flow == 'departure':
        labels.append(('Observed flow', 'Departure (climbing · estimate)'))
    for key,title in (('category','Category'),('wake_vortex','Emitter category')):
        if row.get(key) is not None:labels.append((title,str(row[key])[:48]))
    if row.get('altitude_source'):labels.append(('Altitude source',str(row['altitude_source'])[:32]))
    elif row.get('altitude_baro') is not None:labels.append(('Altitude source','Barometric'))
    elif row.get('altitude_gnss') is not None:labels.append(('Altitude source','GNSS'))
    if row.get('vr_source'):labels.append(('Vertical rate source',str(row['vr_source'])[:32]))
    result = distance_bearing(station, row)
    if result: labels.append(('Distance', format_distance(result[0], display['units'])))
    items = [f'<b>{html.escape(k)}</b>: {html.escape(v[:100])}' for k,v in labels if v][:24]
    emergency = emergency_text(row)
    if emergency: items.append(f'<b>Emergency</b>: {html.escape(emergency)}')
    if isinstance(conflict, dict) and conflict.get('summary'):
        items.append(f'<b>Conflict estimate</b>: {html.escape(str(conflict["summary"])[:160])}')
        for p in conflict.get('partners', [])[:3]:
            desc = ' '.join(str(p.get(k) or '')[:24] for k in ('icao','callsign','level') if p.get(k))
            metrics=[]
            for key,label,unit in (('seconds','in','s'),('horizontal_nm','horizontal','NM'),('vertical_ft','vertical','ft')):
                value=p.get(key)
                if _number(value):metrics.append(f'{label} {value:g} {unit}')
            if desc: items.append(html.escape((desc+' · '+' · '.join(metrics))[:150]))
    bounded: list[str] = []
    size = 0
    for item in items:
        cost=len(item)+(4 if bounded else 0)
        if size+cost>1400:break
        bounded.append(item);size+=cost
    return '<br>'.join(bounded)
