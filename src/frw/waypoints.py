"""Offline waypoint reference data and bounded, local-only imports."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator
import csv
from dataclasses import dataclass
import gzip
import io
import json
import math
from pathlib import Path
import re
from typing import Any

MAX_BYTES = 12 * 1024 * 1024
MAX_POINTS = 150000
BUNDLED = Path(__file__).parent / 'data/waypoints-worldwide.json'
_IDENT_RE = re.compile(r'[A-Z0-9_-]{1,16}')
_BUNDLED_CACHE: tuple[tuple[str, int, int, int, int], WaypointCatalog] | None = None


@dataclass(frozen=True)
class Waypoint:
    ident: str
    latitude: float
    longitude: float


def validate_points(rows: Iterable[Iterable[str | float]]) -> tuple[Waypoint, ...]:
    points: list[Waypoint] = []
    seen: set[Waypoint] = set()
    max_points = MAX_POINTS
    ident_match = _IDENT_RE.fullmatch
    isfinite = math.isfinite
    make_wp = Waypoint
    add_seen = seen.add
    append_point = points.append
    for number, row in enumerate(rows, 1):
        if number > max_points:
            raise ValueError(f'Waypoint files are limited to {max_points:,} records.')
        try:
            ident, latitude, longitude = row
            if not isinstance(ident, str):
                raise ValueError()
            ident = ident.strip().upper()
            if isinstance(latitude, bool) or isinstance(longitude, bool):
                raise ValueError()
            latitude, longitude = float(latitude), float(longitude)
            if (not ident_match(ident) or
                    not isfinite(latitude) or not -90 <= latitude <= 90 or
                    not isfinite(longitude) or not -180 <= longitude <= 180):
                raise ValueError()
        except (TypeError, ValueError):
            raise ValueError(f'Invalid waypoint at record {number}; use an identifier and decimal latitude/longitude.') from None
        point = make_wp(ident, latitude, longitude)
        if point not in seen:
            add_seen(point)
            append_point(point)
    if not points:
        raise ValueError('The file contains no waypoints.')
    points.sort(key=lambda p: (p.ident, p.latitude, p.longitude))
    return tuple(points)


def read_bounded(path: Path | str) -> str:
    path = Path(path)
    opener = gzip.open if path.suffix.lower() == '.gz' else open
    with opener(path, 'rb') as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('Waypoint files are limited to 12 MB after decompression.')
    return raw.decode('utf-8-sig')


def import_points(path: Path | str) -> tuple[Waypoint, ...]:
    """CSV: ident,latitude,longitude; or X-Plane/FlightGear fix.dat (600/1101/1200)."""
    text = read_bounded(path)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and lines[0] in ('I', 'A'):
        if len(lines) < 3 or not re.match(r'^(600|1100|1101|1200)\s+Version\b', lines[1]):
            raise ValueError('Unsupported X-Plane fix-file version.')
        rows = []
        for line in lines[2:]:
            if line == '99':
                break
            parts = line.split()
            if len(parts) < 3:
                raise ValueError('Incomplete waypoint record in fix file.')
            rows.append((parts[2], parts[0], parts[1]))
        return validate_points(rows)
    reader = csv.DictReader(io.StringIO(text))
    fields = {str(f).strip().lower(): f for f in reader.fieldnames or []}
    if not all(key in fields for key in ('ident', 'latitude', 'longitude')):
        raise ValueError('CSV needs ident,latitude,longitude columns, with decimal degrees.')
    try:
        return validate_points((row[fields['ident']], row[fields['latitude']], row[fields['longitude']]) for row in reader)
    except csv.Error as error:
        raise ValueError('Invalid CSV waypoint data: ' + str(error)) from None


class WaypointCatalog:
    def __init__(self, document: dict[str, Any]) -> None:
        self.points = validate_points(document['points'])
        self.title = str(document.get('title', 'Imported waypoints'))[:120]
        self.cycle = str(document.get('cycle', 'Unspecified / unverified'))[:80]
        self.source = str(document.get('source', 'Local file'))[:256]
        self.historical = document.get('historical') is True
        grouped: defaultdict[tuple[int, int], list[Waypoint]] = defaultdict(list)
        floor = math.floor
        for point in self.points:
            grouped[(floor(point.latitude / 5), floor(((point.longitude + 180) % 360 - 180) / 5))].append(point)
        self.bins = {key: tuple(items) for key, items in grouped.items()}

    def visible(self, west: float, south: float, east: float, north: float) -> Iterator[Waypoint]:
        """Bounds may be unwrapped across the dateline; each waypoint is returned once."""
        longitudes = {((x + 36) % 72) - 36 for x in range(math.floor(west / 5), math.floor(east / 5) + 1)}
        for y in range(max(-18, math.floor(south / 5)), min(18, math.floor(north / 5)) + 1):
            for x in sorted(longitudes):
                for point in self.bins.get((y, x), ()):
                    lon = point.longitude + round(((west + east) / 2 - point.longitude) / 360) * 360
                    if south <= point.latitude <= north and west <= lon <= east:
                        yield point

    @property
    def caption(self) -> str:
        prefix = 'Historical reference' if self.historical else 'Imported reference'
        return f'{prefix} · {self.cycle}'

    def nearby(self, latitude: float, longitude: float, radius_nm: float) -> Iterator[Waypoint]:
        lat_radius = radius_nm / 60
        lat_reach = lat_radius + 0.25
        if abs(latitude) + lat_radius >= 90:
            lon_reach = 180.0
        else:
            farthest_latitude = math.copysign(abs(latitude) + lat_radius, latitude)
            lon_reach = min(180, radius_nm / (60 * math.cos(math.radians(farthest_latitude))) + 0.25)
        south, north = max(-90, latitude - lat_reach), min(90, latitude + lat_reach)
        yield from self.visible(longitude - lon_reach, south, longitude + lon_reach, north)


def directional_waypoint(catalog: WaypointCatalog, latitude: float, longitude: float, track_degrees: float | None, *,
                         max_distance_nm: float = 100, approach_switch_nm: float = 6,
                         minimum_ahead_nm: float = 1.5) -> Waypoint | None:
    """Return a forward corridor fix; this is a direction hint, never a filed route."""
    if (track_degrees is None or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in (latitude, longitude, track_degrees)) or
            not -90 <= latitude <= 90 or not -180 <= longitude <= 180 or
            not 0 <= track_degrees < 360):
        return None
    candidates = []
    lat1 = math.radians(latitude)
    track = math.radians(track_degrees)
    for point in catalog.nearby(latitude, longitude, max_distance_nm):
        lat2 = math.radians(point.latitude)
        dlat = lat2 - lat1
        dlon = math.radians(point.longitude - longitude)
        hav = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        distance = 3440.065 * 2 * math.asin(math.sqrt(max(0, min(1, hav))))
        if distance < minimum_ahead_nm or distance > max_distance_nm:
            continue
        bearing = math.atan2(math.sin(dlon) * math.cos(lat2),
                             math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon))
        difference = (bearing - track + math.pi) % (2 * math.pi) - math.pi
        angle = abs(math.degrees(difference))
        along = distance * math.cos(difference)
        cross_track = distance * abs(math.sin(difference))
        if (angle > 30 or along < minimum_ahead_nm or
                cross_track > min(12, max(3, along * 0.18))):
            continue
        candidates.append((along, point))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    if candidates[0][0] <= approach_switch_nm and len(candidates) > 1:
        first = candidates[0][1]
        following = next((point for _, point in candidates[1:]
                          if (point.latitude, point.longitude) != (first.latitude, first.longitude)), None)
        if following is not None:
            return following
    return candidates[0][1]


def _bundled_catalog() -> WaypointCatalog:
    global _BUNDLED_CACHE
    stat = BUNDLED.stat()
    key = (str(BUNDLED), stat.st_mtime_ns, stat.st_size, MAX_BYTES, MAX_POINTS)
    if _BUNDLED_CACHE is not None and _BUNDLED_CACHE[0] == key:
        return _BUNDLED_CACHE[1]
    catalog = WaypointCatalog(json.loads(read_bounded(BUNDLED)))
    _BUNDLED_CACHE = (key, catalog)
    return catalog


class WaypointStore:
    def __init__(self, directory: str | Path) -> None:
        self.path = Path(directory) / 'waypoints.json'
        self.document: dict[str, Any] = {'selected': 'bundled'}
        self._imported_catalog: WaypointCatalog | None = None
        self.error = ''
        try:
            if self.path.exists():
                candidate = json.loads(read_bounded(self.path))
                if candidate.get('selected') not in ('bundled', 'imported'):
                    raise ValueError('Invalid waypoint selection.')
                imported_cat = None
                if 'imported' in candidate:
                    imported_cat = WaypointCatalog(candidate['imported'])
                if candidate['selected'] == 'imported' and imported_cat is None:
                    raise ValueError('Imported waypoint data is missing.')
                self.document = candidate
                self._imported_catalog = imported_cat
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            self.error = 'Saved waypoint data could not be read; using the historical reference. ' + str(error)

    def catalog(self) -> WaypointCatalog:
        if self.document['selected'] == 'imported':
            if self._imported_catalog is None:
                self._imported_catalog = WaypointCatalog(self.document['imported'])
            return self._imported_catalog
        return _bundled_catalog()

    def save(self, document: dict[str, Any]) -> None:
        raw = json.dumps(document, ensure_ascii=True)
        if len(raw.encode('utf-8')) > MAX_BYTES:
            raise ValueError('Imported waypoint data exceeds the storage limit.')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(raw, encoding='utf-8')
        temporary.replace(self.path)
        if document.get('imported') is not self.document.get('imported'):
            self._imported_catalog = None
        self.document, self.error = document, ''

    def import_file(self, path: str | Path, cycle: str = '') -> WaypointCatalog:
        points = import_points(path)
        document = {'title': 'Imported waypoints', 'cycle': cycle.strip()[:80] or 'Unspecified / unverified',
                    'source': Path(path).name[:256], 'historical': False,
                    'points': [[p.ident, p.latitude, p.longitude] for p in points]}
        self.save({'selected': 'imported', 'imported': document})
        return self.catalog()

    def use_bundled(self) -> WaypointCatalog:
        self.save({**self.document, 'selected': 'bundled'})
        return self.catalog()

    def use_imported(self) -> WaypointCatalog:
        if 'imported' not in self.document:
            raise ValueError('Import a waypoint file first.')
        self.save({**self.document, 'selected': 'imported'})
        return self.catalog()
