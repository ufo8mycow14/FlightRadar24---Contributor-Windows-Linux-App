"""Observed airport flight paths matched to bundled OurAirports runway geometry.

Pure Python (no Qt, no network). Reconstructs locally recorded aircraft tracks
from SQLite ``samples`` and groups them by arrival/departure/overflight flow,
runway end, and headwind quadrant. Observations reflect local receiver coverage
only and are never official ATC procedures or filed routes.
"""
from __future__ import annotations

from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import time

from .aircraft import distance_nm

WIND_DIRECTIONS = (
    ('ALL', 'All winds', None),
    ('N', 'N · 000°', 0.0),
    ('NE', 'NE · 045°', 45.0),
    ('E', 'E · 090°', 90.0),
    ('SE', 'SE · 135°', 135.0),
    ('S', 'S · 180°', 180.0),
    ('SW', 'SW · 225°', 225.0),
    ('W', 'W · 270°', 270.0),
    ('NW', 'NW · 315°', 315.0),
)
WIND_DEGREES = {code: deg for code, _label, deg in WIND_DIRECTIONS if deg is not None}

_RUNWAY_CACHE: tuple[tuple[int, int], dict[str, list[dict]]] | None = None
_AIRPORT_CATALOG_CACHE: tuple[tuple[int, int], list[dict]] | None = None


def angle_diff(a: float, b: float) -> float:
    """Smallest unsigned angular difference in degrees [0, 180]."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a, b = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    x = math.sin(dlon) * math.cos(b)
    y = math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(dlon)
    return math.degrees(math.atan2(x, y)) % 360.0


def load_runways() -> dict[str, list[dict]]:
    """Load the bundled OurAirports runway geometry catalog (mtime-cached)."""
    global _RUNWAY_CACHE
    path = Path(__file__).parent / 'data' / 'runways.json'
    if not path.is_file():
        return {}
    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_size)
    if _RUNWAY_CACHE is not None and _RUNWAY_CACHE[0] == key:
        return _RUNWAY_CACHE[1]
    data = json.loads(path.read_text(encoding='utf-8'))
    _RUNWAY_CACHE = (key, data)
    return data


def load_airport_catalog() -> list[dict]:
    """Load bundled OurAirports airports list (mtime-cached)."""
    global _AIRPORT_CATALOG_CACHE
    path = Path(__file__).parent / 'data' / 'airports.json'
    if not path.is_file():
        return []
    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_size)
    if _AIRPORT_CATALOG_CACHE is not None and _AIRPORT_CATALOG_CACHE[0] == key:
        return _AIRPORT_CATALOG_CACHE[1]
    data = json.loads(path.read_text(encoding='utf-8'))
    _AIRPORT_CATALOG_CACHE = (key, data)
    return data


def nearest_bundled_airports(latitude: float, longitude: float, limit: int = 8) -> list[dict]:
    """Return nearest bundled airports to a coordinate (for quick defaults)."""
    catalog = load_airport_catalog()
    if not catalog:
        return []
    ranked = []
    for entry in catalog:
        d = distance_nm(latitude, longitude, entry['latitude'], entry['longitude'])
        if d <= 150.0:
            ranked.append((d, entry))
    ranked.sort(key=lambda item: item[0])
    return [
        {
            'code': item['code'],
            'name': item['name'],
            'latitude': item['latitude'],
            'longitude': item['longitude'],
            'radius_nm': 10.0,
            'distance_nm': round(dist, 1),
        }
        for dist, item in ranked[:limit]
    ]


def airport_runways(code: str) -> tuple[list[dict], list[dict]]:
    """Return ``(pairs, ends)`` for an airport ICAO/ident code."""
    entries = load_runways().get(str(code or '').strip().upper(), ())
    pairs: list[dict] = []
    ends: list[dict] = []
    for raw in entries:
        le = raw.get('le', '')
        he = raw.get('he', '')
        lh = raw.get('lh')
        hh = raw.get('hh')
        coords = raw.get('c')
        ft = raw.get('ft')
        pair_name = f'{le}/{he}' if le and he else (le or he)
        pair_item = {'pair': pair_name, 'le': le, 'he': he, 'lh': lh, 'hh': hh, 'ft': ft}
        if isinstance(coords, list) and len(coords) == 4:
            pair_item['coords'] = [float(v) for v in coords]
        pairs.append(pair_item)
        if le and lh is not None:
            end = {'ident': le, 'pair': pair_name, 'heading': float(lh), 'ft': ft}
            if 'coords' in pair_item:
                end.update(lat=pair_item['coords'][0], lon=pair_item['coords'][1],
                           other_lat=pair_item['coords'][2], other_lon=pair_item['coords'][3])
            ends.append(end)
        if he and hh is not None:
            end = {'ident': he, 'pair': pair_name, 'heading': float(hh), 'ft': ft}
            if 'coords' in pair_item:
                end.update(lat=pair_item['coords'][2], lon=pair_item['coords'][3],
                           other_lat=pair_item['coords'][0], other_lon=pair_item['coords'][1])
            ends.append(end)
    return pairs, ends


def runways_for_wind(ends: list[dict], wind_code: str) -> list[str]:
    """Return runway end idents aligned into ``wind_code`` (headwind preference)."""
    wind_code = str(wind_code or 'ALL').upper()
    if wind_code == 'ALL' or wind_code not in WIND_DEGREES:
        return [e['ident'] for e in ends]
    wind_deg = WIND_DEGREES[wind_code]
    primary = [e['ident'] for e in ends if angle_diff(e['heading'], wind_deg) <= 60.0]
    if primary:
        return primary
    # Crosswind fallback for single-runway airfields perpendicular to chosen wind.
    return [e['ident'] for e in ends if angle_diff(e['heading'], wind_deg) <= 90.0]


def track_matches_filter(track: dict, *, filter_mode: str = 'all', runway: str = 'ALL',
                         wind: str = 'ALL', runway_ends: list[dict] | None = None,
                         show_arrivals: bool = True, show_departures: bool = True,
                         show_overflights: bool = True) -> bool:
    """Evaluate whether a reconstructed track passes flow, runway, or wind filters."""
    kind = track.get('kind', 'overflight')
    if kind == 'arrival' and not show_arrivals:
        return False
    if kind == 'departure' and not show_departures:
        return False
    if kind == 'overflight' and not show_overflights:
        return False
    mode = (filter_mode or 'all').lower()
    if mode == 'all':
        return True
    if mode == 'runway':
        rwy = str(runway or 'ALL').upper()
        if rwy == 'ALL':
            return True
        if kind == 'overflight':
            return False
        return str(track.get('runway') or '').upper() == rwy
    if mode == 'wind':
        w = str(wind or 'ALL').upper()
        if w == 'ALL' or w not in WIND_DEGREES:
            return True
        if kind == 'overflight':
            return False
        ends = runway_ends or []
        tr_rwy = str(track.get('runway') or '').upper()
        if tr_rwy and ends:
            return tr_rwy in set(runways_for_wind(ends, w))
        flow_hdg = track.get('flow_heading')
        if flow_hdg is not None:
            return angle_diff(float(flow_hdg), WIND_DEGREES[w]) <= 60.0
        return False
    return True


def _cross_track_nm(lat: float, lon: float, rwy_lat: float, rwy_lon: float, rwy_hdg: float) -> float:
    """Approximate perpendicular distance (NM) from a point to a runway extended centreline."""
    dist = distance_nm(rwy_lat, rwy_lon, lat, lon)
    if dist < 1e-4:
        return 0.0
    brg = _bearing_deg(rwy_lat, rwy_lon, lat, lon)
    return abs(dist * math.sin(math.radians(brg - rwy_hdg)))


def _rdp(points: list[tuple[float, float]], epsilon: float = 0.0007) -> list[list[float]]:
    """Iterative Ramer-Douglas-Peucker polyline simplification (in decimal degrees)."""
    n = len(points)
    if n <= 2:
        return [[round(lat, 5), round(lon, 5)] for lat, lon in points]
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    eps_sq = epsilon * epsilon
    while stack:
        start, end = stack.pop()
        lat1, lon1 = points[start]
        lat2, lon2 = points[end]
        dx = lon2 - lon1
        dy = lat2 - lat1
        denom = dx * dx + dy * dy
        max_d2 = -1.0
        split = -1
        for i in range(start + 1, end):
            plat, plon = points[i]
            if denom <= 1e-18:
                d2 = (plat - lat1) ** 2 + (plon - lon1) ** 2
            else:
                t = max(0.0, min(1.0, ((plon - lon1) * dx + (plat - lat1) * dy) / denom))
                proj_lon = lon1 + t * dx
                proj_lat = lat1 + t * dy
                d2 = (plat - proj_lat) ** 2 + (plon - proj_lon) ** 2
            if d2 > max_d2:
                max_d2 = d2
                split = i
        if max_d2 > eps_sq and split > 0:
            keep[split] = True
            stack.append((start, split))
            stack.append((split, end))
    return [[round(points[i][0], 5), round(points[i][1], 5)] for i in range(n) if keep[i]]


def _terminal_heading(pts: list[dict], kind: str) -> tuple[float | None, tuple[float, float] | None]:
    """Compute representative final-approach or initial-climb true heading and reference point."""
    if len(pts) < 2:
        return None, None
    # Arrivals end near the airport; departures begin near the airport.
    segment = pts[-5:] if kind == 'arrival' else pts[:5]
    # Prefer consecutive points within 8 NM of the airport end of the segment.
    near = [p for p in segment if p['dist'] <= 8.5]
    if len(near) < 2:
        near = segment[-3:] if kind == 'arrival' else segment[:3]
    sin_sum = cos_sum = 0.0
    for idx in range(len(near) - 1):
        p1, p2 = near[idx], near[idx + 1]
        leg = distance_nm(p1['lat'], p1['lon'], p2['lat'], p2['lon'])
        if leg >= 0.08:
            brg = _bearing_deg(p1['lat'], p1['lon'], p2['lat'], p2['lon'])
            weight = 1.0 / (0.5 + min(p1['dist'], p2['dist']))
            sin_sum += math.sin(math.radians(brg)) * weight
            cos_sum += math.cos(math.radians(brg)) * weight
    if abs(sin_sum) + abs(cos_sum) > 1e-6:
        hdg = math.degrees(math.atan2(sin_sum, cos_sum)) % 360.0
    else:
        tracks = [p['track'] for p in near if p.get('track') is not None]
        if not tracks:
            return None, None
        s = sum(math.sin(math.radians(t)) for t in tracks)
        c = sum(math.cos(math.radians(t)) for t in tracks)
        hdg = math.degrees(math.atan2(s, c)) % 360.0
    ref = min(near, key=lambda p: p['dist'])
    return round(hdg, 1), (ref['lat'], ref['lon'])


def _match_runway(pts: list[dict], kind: str, ends: list[dict]) -> tuple[str, float | None]:
    hdg, ref = _terminal_heading(pts, kind)
    if hdg is None or not ends:
        return '', hdg
    best_ident = ''
    best_score = math.inf
    for end in ends:
        dh = angle_diff(hdg, end['heading'])
        if dh > 38.0:
            continue
        score = dh
        if ref is not None and 'lat' in end and 'lon' in end:
            xt = _cross_track_nm(ref[0], ref[1], end['lat'], end['lon'], end['heading'])
            if xt > 2.4:
                continue
            score += xt * 14.0
        if score < best_score:
            best_score = score
            best_ident = end['ident']
    return best_ident, hdg


def _classify_segment(pts: list[dict], radius_nm: float, ends: list[dict]) -> list[dict]:
    """Classify one continuous aircraft track relative to an airport.

    Returns 0, 1, or 2 classified flow records (splitting clean touch-and-go /
    turnaround circuits into arrival + departure halves).
    """
    if len(pts) < 3:
        return []
    cpa_idx = min(range(len(pts)), key=lambda i: pts[i]['dist'])
    min_dist = pts[cpa_idx]['dist']
    capture_nm = max(radius_nm, 8.0)
    if min_dist > capture_nm:
        return []

    near = [p for p in pts if p['dist'] <= 6.0]
    near_alts = [p['alt'] for p in near if p['alt'] is not None]
    min_near_alt = min(near_alts) if near_alts else None
    near_ground = any(p.get('on_ground') == 1 for p in near)

    def make_record(seg: list[dict], kind: str) -> dict:
        rwy, flow_hdg = ('', None) if kind == 'overflight' else _match_runway(seg, kind, ends)
        alts = [p['alt'] for p in seg if p['alt'] is not None]
        callsign = next((p['callsign'] for p in reversed(seg) if p.get('callsign')), '')
        return {
            'icao': seg[0]['icao'],
            'callsign': callsign,
            'kind': kind,
            'runway': rwy,
            'flow_heading': flow_hdg,
            'last_t': seg[-1]['t'],
            'min_alt': round(min(alts)) if alts else None,
            'points': _rdp([(p['lat'], p['lon']) for p in seg]),
        }

    is_terminal = min_dist <= 5.5 and (near_ground or (min_near_alt is not None and min_near_alt <= 5500.0))
    if not is_terminal:
        return [make_record(pts, 'overflight')] if min_dist <= radius_nm else []

    cpa_alt = pts[cpa_idx]['alt']
    pre = pts[:cpa_idx + 1]
    post = pts[cpa_idx:]
    pre_alts = [p['alt'] for p in pre if p['alt'] is not None]
    post_alts = [p['alt'] for p in post if p['alt'] is not None]
    base_alt = cpa_alt if cpa_alt is not None else min_near_alt
    pre_drop = (max(pre_alts) - base_alt) if (pre_alts and base_alt is not None) else 0.0
    post_gain = (max(post_alts) - base_alt) if (post_alts and base_alt is not None) else 0.0
    pre_span = pre[0]['dist'] if pre else 0.0
    post_span = post[-1]['dist'] if post else 0.0
    # Pass-through check: an aircraft still descending well past this airport
    # (headed to a neighbouring airport) or already climbing well before it
    # (departed a neighbouring airport) is an overflight here, not terminal.
    post_end_alt = next((p['alt'] for p in reversed(post) if p['alt'] is not None), None)
    pre_start_alt = next((p['alt'] for p in pre if p['alt'] is not None), None)
    if (not near_ground and base_alt is not None and base_alt > 1200.0):
        if post_span >= 5.5 and post_end_alt is not None and post_end_alt <= base_alt - 400.0:
            return [make_record(pts, 'overflight')] if min_dist <= radius_nm else []
        if pre_span >= 5.5 and pre_start_alt is not None and pre_start_alt <= base_alt - 400.0:
            return [make_record(pts, 'overflight')] if min_dist <= radius_nm else []

    # Split clean approach + climb-out (circuit / touch-and-go / turnaround).
    if (len(pre) >= 3 and len(post) >= 3 and pre_span >= 4.0 and post_span >= 4.0
            and pre_drop >= 800.0 and post_gain >= 800.0):
        return [make_record(pre, 'arrival'), make_record(post, 'departure')]

    if post_span <= 3.5 and pre_span >= 2.5:
        return [make_record(pts, 'arrival')]
    if pre_span <= 3.5 and post_span >= 2.5:
        return [make_record(pts, 'departure')]
    if pre_drop >= 500.0 and pre_drop > post_gain + 300.0:
        return [make_record(pts, 'arrival')]
    if post_gain >= 500.0 and post_gain > pre_drop + 300.0:
        return [make_record(pts, 'departure')]

    # Vertical rate tiebreaker when low near the airport.
    vrs = [p['vr'] for p in near if p.get('vr') is not None]
    if vrs:
        avg_vr = sum(vrs) / len(vrs)
        if avg_vr <= -200.0:
            return [make_record(pts, 'arrival')]
        if avg_vr >= 200.0:
            return [make_record(pts, 'departure')]
    if near_ground or (min_near_alt is not None and min_near_alt <= 2500.0):
        return [make_record(pts, 'arrival' if pre_span >= post_span else 'departure')]
    return [make_record(pts, 'overflight')] if min_dist <= radius_nm else []


def extract_airport_paths(db_path: Path, airport: dict, *, hours: int = 168,
                          mode: str = 'live', now: float | None = None,
                          max_tracks: int = 360) -> dict:
    """Reconstruct observed arrival, departure and overflight tracks for one airport."""
    now = time.time() if now is None else float(now)
    cutoff = now - hours * 3600.0
    code = str(airport.get('code') or '').strip().upper()
    alat = float(airport['latitude'])
    alon = float(airport['longitude'])
    radius_nm = float(airport.get('radius_nm', 10.0))
    corridor_nm = max(35.0, min(60.0, radius_nm * 3.5))
    pairs, ends = airport_runways(code)

    empty = {
        'airport': {'code': code, 'name': airport.get('name', code),
                    'latitude': alat, 'longitude': alon, 'radius_nm': radius_nm},
        'mode': mode, 'hours': hours, 'generated': now,
        'runways': pairs,
        'runway_ends': [{**e, 'tracks': 0, 'arrivals': 0, 'departures': 0} for e in ends],
        'wind_counts': {w: 0 for w in WIND_DEGREES},
        'counts': {'total': 0, 'arrival': 0, 'departure': 0, 'overflight': 0},
        'tracks': [],
    }
    if not db_path.is_file():
        return empty

    dlat = corridor_nm / 60.0
    cos_lat = max(0.15, math.cos(math.radians(alat)))
    dlon = corridor_nm / (60.0 * cos_lat)
    lat_lo, lat_hi = max(-90.0, alat - dlat), min(90.0, alat + dlat)
    lon_lo, lon_hi = alon - dlon, alon + dlon

    by_icao: dict[str, list[dict]] = {}
    with closing(sqlite3.connect(f'file:{db_path}?mode=ro', uri=True, timeout=3)) as conn:
        cols = {row[1] for row in conn.execute('PRAGMA table_info(samples)')}
        if 'lat' not in cols:
            return empty
        sel_vr = 'vr' if 'vr' in cols else 'NULL'
        sel_og = 'on_ground' if 'on_ground' in cols else 'NULL'
        sel_cs = 'callsign' if 'callsign' in cols else 'NULL'
        params: tuple[object, ...]
        if lon_lo < -180.0 or lon_hi > 180.0:
            sql = (f'SELECT t,icao,lat,lon,alt,track,{sel_vr},{sel_og},{sel_cs} FROM samples '
                   f'WHERE mode=? AND t>=? AND lat BETWEEN ? AND ? AND lat IS NOT NULL AND lon IS NOT NULL '
                   f'ORDER BY icao,t')
            params = (mode, cutoff, lat_lo, lat_hi)
        else:
            sql = (f'SELECT t,icao,lat,lon,alt,track,{sel_vr},{sel_og},{sel_cs} FROM samples '
                   f'WHERE mode=? AND t>=? AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? '
                   f'AND lat IS NOT NULL AND lon IS NOT NULL ORDER BY icao,t')
            params = (mode, cutoff, lat_lo, lat_hi, lon_lo, lon_hi)
        corr_sq = corridor_nm * corridor_nm
        for t_val, icao, lat, lon, alt, track, vr, on_ground, callsign in conn.execute(sql, params):
            dy_nm = (lat - alat) * 60.0
            dx_nm = (lon - alon) * 60.0 * cos_lat
            if dx_nm * dx_nm + dy_nm * dy_nm > corr_sq * 1.04:
                continue
            dist = math.hypot(dx_nm, dy_nm)
            if dist > corridor_nm:
                continue
            by_icao.setdefault(icao, []).append({
                't': float(t_val), 'icao': icao, 'lat': float(lat), 'lon': float(lon),
                'alt': float(alt) if alt is not None else None,
                'track': float(track) if track is not None else None,
                'vr': float(vr) if vr is not None else None,
                'on_ground': on_ground, 'callsign': callsign or '', 'dist': dist,
            })

    classified: list[dict] = []
    for points in by_icao.values():
        segment: list[dict] = []
        for pt in points:
            if segment:
                dt_s = pt['t'] - segment[-1]['t']
                dy_s = (pt['lat'] - segment[-1]['lat']) * 60.0
                dx_s = (pt['lon'] - segment[-1]['lon']) * 60.0 * cos_lat
                step_nm = math.hypot(dx_s, dy_s)
                if dt_s > 600.0 or dt_s < 0 or (dt_s < 60.0 and step_nm > 25.0) or (dt_s > 0 and step_nm / (dt_s / 3600.0) > 950.0):
                    classified.extend(_classify_segment(segment, radius_nm, ends))
                    segment = []
            segment.append(pt)
        if segment:
            classified.extend(_classify_segment(segment, radius_nm, ends))

    # Prioritise terminal arrivals/departures first, then overflights, newest first.
    classified.sort(key=lambda tr: (tr['kind'] == 'overflight', -tr['last_t']))
    if len(classified) > max_tracks:
        # Preserve balanced representation across runways before trimming to cap.
        selected: list[dict] = []
        seen_ids: set[int] = set()
        by_rwy: dict[str, list[int]] = {}
        for idx, tr in enumerate(classified):
            if tr['kind'] != 'overflight':
                by_rwy.setdefault(tr['runway'], []).append(idx)
        per_rwy_quota = max(12, max_tracks // max(1, len(by_rwy) + 1))
        for idxs in by_rwy.values():
            for idx in idxs[:per_rwy_quota]:
                if len(selected) < max_tracks:
                    selected.append(classified[idx])
                    seen_ids.add(idx)
        for idx, tr in enumerate(classified):
            if idx not in seen_ids and len(selected) < max_tracks:
                selected.append(tr)
        classified = selected

    counts = {'total': len(classified), 'arrival': 0, 'departure': 0, 'overflight': 0}
    end_stats = {e['ident']: {'tracks': 0, 'arrivals': 0, 'departures': 0} for e in ends}
    wind_counts = {w: 0 for w in WIND_DEGREES}
    wind_rwy_sets = {w: set(runways_for_wind(ends, w)) for w in WIND_DEGREES}

    for tr in classified:
        kind = tr['kind']
        counts[kind] = counts.get(kind, 0) + 1
        rwy = tr['runway']
        if rwy in end_stats:
            end_stats[rwy]['tracks'] += 1
            if kind == 'arrival':
                end_stats[rwy]['arrivals'] += 1
            elif kind == 'departure':
                end_stats[rwy]['departures'] += 1
        if kind != 'overflight':
            for w, deg in WIND_DEGREES.items():
                if (rwy and ends and rwy in wind_rwy_sets[w]) or (
                    not (rwy and ends) and tr['flow_heading'] is not None
                    and angle_diff(tr['flow_heading'], deg) <= 60.0
                ):
                    wind_counts[w] += 1

    enriched_ends = [{**e, **end_stats[e['ident']]} for e in ends]
    return {
        'airport': empty['airport'],
        'mode': mode,
        'hours': hours,
        'generated': now,
        'runways': pairs,
        'runway_ends': enriched_ends,
        'wind_counts': wind_counts,
        'counts': counts,
        'tracks': classified,
    }


def classify_live_flow(row: dict, airports: list[dict] | None = None) -> str:
    """Estimate live flight phase ('arrival', 'departure', 'ground', or '') from observed data.

    Uses received on_ground, altitude, vertical_rate, track, and proximity to
    monitored airports. Never fabricates confirmed ATC clearances or routes.
    """
    if not isinstance(row, dict):
        return ''
    if row.get('on_ground') is True:
        return 'ground'
    vr = row.get('vertical_rate')
    alt = row.get('altitude')
    if alt is None:
        alt = row.get('altitude_baro')
    if alt is None:
        alt = row.get('altitude_gnss')
    if not isinstance(vr, (int, float)) or isinstance(vr, bool) or not math.isfinite(vr):
        return ''
    if not isinstance(alt, (int, float)) or isinstance(alt, bool) or not math.isfinite(alt):
        alt = None
    if alt is not None and alt > 18000.0:
        return ''

    lat, lon = row.get('latitude'), row.get('longitude')
    has_pos = (isinstance(lat, (int, float)) and isinstance(lon, (int, float))
               and not isinstance(lat, bool) and not isinstance(lon, bool)
               and math.isfinite(lat) and math.isfinite(lon))

    near_airport = False
    if has_pos and airports:
        for apt in airports:
            try:
                d = distance_nm(lat, lon, float(apt['latitude']), float(apt['longitude']))
            except (KeyError, TypeError, ValueError):
                continue
            if d <= max(35.0, float(apt.get('radius_nm', 10.0)) * 2.5):
                near_airport = True
                break

    vr_threshold = 250.0 if near_airport else 300.0
    alt_ceiling = 18000.0 if near_airport else 15000.0
    if alt is not None and alt > alt_ceiling:
        return ''
    if vr <= -vr_threshold:
        return 'arrival'
    if vr >= vr_threshold:
        return 'departure'
    return ''

