"""Build the bundled public-domain runway reference from OurAirports runways.csv."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import math
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMIT = '845fd124acca9a13d076f3ab957d3eecf46721fc'
SOURCE_URL = f'https://raw.githubusercontent.com/davidmegginson/ourairports-data/{COMMIT}/runways.csv'
AIRPORTS_PATH = ROOT / 'src' / 'frw' / 'data' / 'airports.json'
LICENCE_PATH = ROOT / 'src' / 'frw' / 'data' / 'ourairports-LICENSE.txt'
OUT_PATH = ROOT / 'src' / 'frw' / 'data' / 'runways.json'
PROVENANCE_PATH = ROOT / 'src' / 'frw' / 'data' / 'runways-provenance.json'
_RWY_NUM = re.compile(r'^0?([1-9]|[12][0-9]|3[0-6])[LRC]?$')
_ICAO_4 = re.compile(r'^[A-Z]{4}$')


def _float(value: str) -> float | None:
    try:
        v = float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a, b = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    x = math.sin(dlon) * math.cos(b)
    y = math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(dlon)
    return round(math.degrees(math.atan2(x, y)) % 360.0, 1)


def _heading_from_ident(ident: str) -> float | None:
    m = _RWY_NUM.match(ident.upper())
    if not m:
        return None
    val = int(m.group(1)) * 10
    return float(val % 360)


def main() -> int:
    airports = {entry['code'].upper() for entry in json.loads(AIRPORTS_PATH.read_text('utf-8'))}
    req = urllib.request.Request(SOURCE_URL, headers={'User-Agent': 'FlightRadar24-RunwayPrep'})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
    source_sha = hashlib.sha256(raw).hexdigest()
    licence_sha = hashlib.sha256(LICENCE_PATH.read_bytes()).hexdigest()

    grouped: dict[str, list[dict]] = {}
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig', errors='replace')))
    kept_runways = 0
    for row in reader:
        if (row.get('closed') or '').strip() == '1':
            continue
        code = (row.get('airport_ident') or '').strip().upper()
        if not code:
            continue
        surface = (row.get('surface') or '').strip().upper()
        length_ft = _float(row.get('length_ft') or '')
        le_ident = (row.get('le_ident') or '').strip().upper()
        he_ident = (row.get('he_ident') or '').strip().upper()
        if not le_ident and not he_ident:
            continue
        # Keep every open runway for all bundled large/medium airports, plus open
        # paved/lighted or >=2000ft ICAO-coded general aviation aerodromes (e.g. YPPF).
        in_catalog = code in airports
        if not in_catalog:
            if not _ICAO_4.fullmatch(code):
                continue
            lighted = (row.get('lighted') or '').strip() == '1'
            paved = any(tok in surface for tok in ('ASP', 'CON', 'BIT', 'PEM', 'TAR', 'MAC', 'ASPH', 'CONC'))
            if not (lighted or paved or (length_ft is not None and length_ft >= 2500)):
                continue

        le_lat, le_lon = _float(row.get('le_latitude_deg') or ''), _float(row.get('le_longitude_deg') or '')
        he_lat, he_lon = _float(row.get('he_latitude_deg') or ''), _float(row.get('he_longitude_deg') or '')
        le_hdg = _float(row.get('le_heading_degT') or '')
        he_hdg = _float(row.get('he_heading_degT') or '')
        if le_lat is not None and le_lon is not None and he_lat is not None and he_lon is not None:
            if not (-90 <= le_lat <= 90 and -180 <= le_lon <= 180 and -90 <= he_lat <= 90 and -180 <= he_lon <= 180):
                le_lat = le_lon = he_lat = he_lon = None
            else:
                if le_hdg is None:
                    le_hdg = _bearing(le_lat, le_lon, he_lat, he_lon)
                if he_hdg is None:
                    he_hdg = _bearing(he_lat, he_lon, le_lat, le_lon)
        if le_hdg is None and le_ident:
            le_hdg = _heading_from_ident(le_ident)
        if he_hdg is None and he_ident:
            he_hdg = _heading_from_ident(he_ident)
        if le_hdg is None and he_hdg is not None:
            le_hdg = round((he_hdg + 180.0) % 360.0, 1)
        if he_hdg is None and le_hdg is not None:
            he_hdg = round((le_hdg + 180.0) % 360.0, 1)
        if le_hdg is None and he_hdg is None:
            continue

        entry: dict[str, object] = {}
        if le_ident:
            entry['le'] = le_ident
        if he_ident:
            entry['he'] = he_ident
        if le_hdg is not None:
            entry['lh'] = round(le_hdg % 360.0, 1)
        if he_hdg is not None:
            entry['hh'] = round(he_hdg % 360.0, 1)
        if le_lat is not None and le_lon is not None and he_lat is not None and he_lon is not None:
            entry['c'] = [round(le_lat, 5), round(le_lon, 5), round(he_lat, 5), round(he_lon, 5)]
        if length_ft is not None and length_ft > 0:
            entry['ft'] = int(round(length_ft))
        grouped.setdefault(code, []).append(entry)
        kept_runways += 1

    ordered = {code: grouped[code] for code in sorted(grouped)}
    encoded = json.dumps(ordered, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    OUT_PATH.write_bytes(encoded)

    provenance = {
        'source': SOURCE_URL,
        'repository': 'https://github.com/davidmegginson/ourairports-data',
        'commit': COMMIT,
        'captured_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
        'source_sha256': source_sha,
        'airports_with_runways': len(ordered),
        'runways': kept_runways,
        'output_bytes': len(encoded),
        'licence_sha256': licence_sha,
        'licence': 'OurAirports data is public domain; no accuracy or fitness guarantee. Reference only, not a navigation database.',
        'purpose': 'Offline runway geometry and headings for matching locally observed receiver tracks to runways and headwind quadrants.',
    }
    PROVENANCE_PATH.write_text(json.dumps(provenance, indent=2), encoding='utf-8')
    print(json.dumps(provenance, indent=2))
    for sample in ('YPAD', 'YPPF', 'YPED', 'YSSY', 'EGLL', 'KJFK'):
        print(sample, '->', ordered.get(sample))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
