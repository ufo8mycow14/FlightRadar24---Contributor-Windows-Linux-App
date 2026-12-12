"""Local AIS NMEA and AIS-catcher JSON decoding.

Vessel reports use a separate store and field names from aircraft observations.
The JSON adapter follows AIS-catcher's documented JSON_NMEA / JSON_FULL form
and decodes its original NMEA sentences.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable
from copy import deepcopy
from dataclasses import dataclass
import math
import re
import time
from typing import Any

from .ais_messages import POSITION_TYPES, decode_message, turn_rate


_MAX_SENTENCE_LENGTH = 1024
_MAX_ASSEMBLIES = 256
_MAX_VESSELS = 20_000
_FRAGMENT_TTL = 30.0
_VESSEL_TTL = 6 * 60 * 60
_AssemblyKey = tuple[str, Hashable | None, str, str, str, str, int]
_Report = dict[str, Any]
_SENTENCE = re.compile(
    r"^!(?P<talker>[A-Z0-9]{2})(?P<kind>VDM|VDO),"
    r"(?P<total>[1-9]),(?P<number>[1-9]),(?P<sequence>[0-9]?),"
    r"(?P<channel>[A-Z0-9]?),(?P<payload>[0-W`-w]{1,168}),"
    r"(?P<fill>[0-5])\*(?P<checksum>[0-9A-Fa-f]{2})$"
)


@dataclass
class _Assembly:
    created: float
    fragments: dict[int, tuple[str, str]]
    fill_bits: int


def _xor_checksum(sentence: str) -> int:
    checksum = 0
    for character in sentence[1:sentence.rfind("*")]:
        checksum ^= ord(character)
    return checksum


def gps_fix(sentence: str) -> dict[str, float | str] | None:
    if not re.fullmatch(r'\$GP(?:GGA|RMC),[ -~]{1,240}\*[0-9a-fA-F]{2}', sentence):
        return None
    if _xor_checksum(sentence) != int(sentence[-2:], 16):
        return None
    fields = sentence[:-3].split(',')
    gga = fields[0] == '$GPGGA'
    if len(fields) < 7 or (fields[6] not in tuple('12345678') if gga else fields[2] != 'A'):
        return None
    start = 2 if gga else 3
    latitude, north, longitude, east = fields[start:start + 4]
    if (not re.fullmatch(r'[0-9]{4}(?:\.[0-9]+)?', latitude) or north not in ('N', 'S') or
            not re.fullmatch(r'[0-9]{5}(?:\.[0-9]+)?', longitude) or east not in ('E', 'W')):
        return None
    minutes_lat, minutes_lon = float(latitude[2:]), float(longitude[3:])
    lat, lon = int(latitude[:2]) + minutes_lat / 60, int(longitude[:3]) + minutes_lon / 60
    if minutes_lat >= 60 or minutes_lon >= 60 or lat > 90 or lon > 180:
        return None
    return {'kind': fields[0][1:], 'latitude': lat if north == 'N' else -lat,
            'longitude': lon if east == 'E' else -lon}


def _ais_bits(payload: str, fill_bits: int) -> str:
    values = []
    for character in payload:
        code = ord(character)
        if code < 48 or code > 119:
            raise ValueError("AIS payload contains a character outside the six-bit armouring.")
        value = code - 48
        if value > 40:
            value -= 8
        if value > 63:
            raise ValueError("AIS payload contains an invalid six-bit armoured character.")
        values.append(f"{value:06b}")
    bits = "".join(values)
    if fill_bits > len(bits):
        raise ValueError("AIS fill-bit count exceeds the payload.")
    return bits[:-fill_bits] if fill_bits else bits


def _unsigned(bits: str, start: int, width: int) -> int:
    end = start + width
    if start < 0 or end > len(bits):
        raise ValueError("AIS message is shorter than its declared message type.")
    return int(bits[start:end], 2)


def _signed(bits: str, start: int, width: int) -> int:
    value = _unsigned(bits, start, width)
    return value - (1 << width) if value & (1 << (width - 1)) else value


def _position(bits: str, report: _Report, *, lon_at: int, lat_at: int,
              sog_at: int | None, cog_at: int | None, heading_at: int | None,
              accuracy_at: int | None, coordinate_widths: tuple[int, int] = (28, 27), scale: int = 600_000,
              sog_width: int = 10, sog_scale: float = 0.1, sog_unavailable: int = 1023,
              cog_width: int = 12, cog_scale: float = 0.1, cog_unavailable: int = 3600,
              heading_width: int = 9) -> None:
    if accuracy_at is not None:
        report["position_accuracy"] = bool(_unsigned(bits, accuracy_at, 1))
    lon_width, lat_width = coordinate_widths
    lon = _signed(bits, lon_at, lon_width)
    lat = _signed(bits, lat_at, lat_width)
    if abs(lon) <= 180 * scale and abs(lat) <= 90 * scale:
        report["longitude"] = lon / scale
        report["latitude"] = lat / scale
    if sog_at is not None:
        speed = _unsigned(bits, sog_at, sog_width)
        if speed < sog_unavailable:
            report["speed_over_ground_knots"] = speed * sog_scale
    if cog_at is not None:
        course = _unsigned(bits, cog_at, cog_width)
        if course < cog_unavailable:
            report["course_over_ground_deg"] = course * cog_scale
    if heading_at is not None:
        heading = _unsigned(bits, heading_at, heading_width)
        if heading < 360:
            report["heading_deg"] = heading


def _decode_payload(bits: str, originals: tuple[str, ...], received_at: float, source_id: str) -> _Report:
    report = decode_message(bits, originals, received_at, source_id)
    kind, fields = report['message_type'], report['fields']
    if kind in (1, 2, 3):
        turn = turn_rate(_signed(bits, 42, 8))
        if turn is not None:
            report['rate_of_turn_deg_per_min'] = turn
        _position(bits, report, lon_at=61, lat_at=89, sog_at=50, cog_at=116, heading_at=128, accuracy_at=60)
    elif kind in (18, 19):
        _position(bits, report, lon_at=57, lat_at=85, sog_at=46, cog_at=112, heading_at=124, accuracy_at=56)
    elif kind == 27:
        _position(bits, report, lon_at=44, lat_at=62, sog_at=79, cog_at=85, heading_at=None, accuracy_at=38,
                  coordinate_widths=(18, 17), scale=600, sog_width=6, sog_scale=1.0, sog_unavailable=63,
                  cog_width=9, cog_scale=1.0, cog_unavailable=360)
    if kind in (1, 2, 3, 27):
        report['navigation_status'] = fields['status']
    if kind in (5, 19, 24):
        for source, target in (('shipname', 'name'), ('callsign', 'callsign'), ('ship_type', 'ship_type'),
                               ('destination', 'destination'), ('draught', 'draught_metres'), ('vendorid', 'vendor')):
            if fields.get(source):
                report[target] = fields[source]
        if fields.get('imo'):
            report['imo'] = str(fields['imo'])
    return report


class AISReceiver:
    """Decode AIS NMEA and documented AIS-catcher JSON into a vessel store."""

    def __init__(self, *, fragment_ttl: float = _FRAGMENT_TTL,
                 vessel_ttl: float = _VESSEL_TTL, max_assemblies: int = _MAX_ASSEMBLIES,
                 max_vessels: int = _MAX_VESSELS) -> None:
        self.fragment_ttl = fragment_ttl
        self.vessel_ttl = vessel_ttl
        self.max_assemblies = max_assemblies
        self.max_vessels = max_vessels
        self._assemblies: OrderedDict[_AssemblyKey, _Assembly] = OrderedDict()
        self._vessels: OrderedDict[str, _Report] = OrderedDict()
        self._next_sweep = 0.0

    def reset_source(self, source_id: str) -> None:
        for key in list(self._assemblies):
            if key[0] == source_id:
                self._assemblies.pop(key)
        for row in self._vessels.values():
            if row.get('position_source', row['source_id']) == source_id:
                for field in ('latitude', 'longitude', 'position_received_at', 'position_source',
                              'speed_over_ground_knots', 'course_over_ground_deg', 'heading_deg'):
                    row.pop(field, None)

    def feed_nmea(self, sentence: str, source_id: str = "default",
                  received_at: float | None = None) -> list[_Report]:
        """Accept one checksum-valid !AIVDM/!AIVDO line and return decoded vessels."""
        result = self.ingest_sentence(sentence, source_id, received_at)
        return [result[0]] if result and result[0] is not None else []

    def ingest_sentence(self, sentence: str, source_id: str, received_at: float | None, *,
                        stream: Hashable | None = None, expected: tuple[str, int] | None = None
                        ) -> tuple[_Report | None, tuple[str, ...]] | None:
        """Return (vessel, original sentences), (None, ()) while pending, or None if invalid."""
        if not isinstance(sentence, str) or len(sentence) > _MAX_SENTENCE_LENGTH:
            return None
        sentence = sentence.rstrip('\r\n')
        match = _SENTENCE.fullmatch(sentence)
        if not match or _xor_checksum(sentence) != int(match["checksum"], 16):
            return None
        total, number = int(match["total"]), int(match["number"])
        if number > total:
            return None
        payload, fill = match["payload"], int(match["fill"])
        if number != total and fill != 0:
            return None
        now = time.time() if received_at is None else received_at
        if isinstance(now, bool) or not isinstance(now, (int, float)) or not 0 <= now < 253402300799:
            return None
        self._purge(now)
        source_id = str(source_id)[:80]
        originals: tuple[str, ...] = (sentence,)
        if total > 1:
            key = (source_id, stream, match["talker"], match["kind"], match["channel"],
                   match["sequence"], total)
            if number == 1:
                self._assemblies[key] = _Assembly(now, {}, 0)
            assembly = self._assemblies.get(key)
            if assembly is None:
                return None
            if number in assembly.fragments and assembly.fragments[number][1] != sentence:
                self._assemblies.pop(key, None)
                return None
            assembly.fragments[number] = (payload, sentence)
            if number == total:
                assembly.fill_bits = fill
            self._assemblies.move_to_end(key)
            while len(self._assemblies) > self.max_assemblies:
                self._assemblies.popitem(last=False)
            if len(assembly.fragments) != total:
                return None, ()
            self._assemblies.pop(key, None)
            parts = [assembly.fragments[i] for i in range(1, total + 1)]
            payload = "".join(part[0] for part in parts)
            originals = tuple(part[1] for part in parts)
            fill = assembly.fill_bits
        try:
            bits = _ais_bits(payload, fill)
            report = _decode_payload(bits, originals, now, source_id)
        except (ValueError, OverflowError, OSError):
            return None
        if expected is not None and expected != (report['mmsi'], report['message_type']):
            return None
        if report['message_type'] not in (*POSITION_TYPES, 5, 24):
            return report, originals
        return self._merge(report, now), originals

    def feed_json(self, payload: object, source_id: str = "default", received_at: float | None = None,
                  *, stream: Hashable | None = None) -> list[_Report]:
        """Decode AIS-catcher and xng JSON using their original NMEA.

        AIS-catcher JSON has class ``AIS``, device ``AIS-catcher``, and an
        ``nmea`` array. xng's ``--json`` output is its canonical message
        envelope: ``mode=ais``, ``body.type=ais`` with ``nmea``, ``msg_type``,
        ``mmsi`` and optional decoded ``details``. NMEA is checksum-validated
        in either case; xng's additional detail fields are merged afterwards.
        """
        if not isinstance(payload, dict):
            return []
        xng_body = None
        if payload.get("mode") == "ais":
            body = payload.get("body")
            if not isinstance(body, dict) or body.get("type") != "ais":
                return []
            xng_body = body
            sentences = body.get("nmea")
        elif payload.get("class") == "AIS" and payload.get("device") == "AIS-catcher":
            sentences = payload.get("nmea")
        else:
            return []
        if isinstance(sentences, str):
            sentences = [sentences]
        if not isinstance(sentences, list) or not 1 <= len(sentences) <= 9:
            return []
        stamp = received_at if received_at is not None else payload.get("rxuxtime")
        if not isinstance(stamp, (int, float)) or not math.isfinite(stamp):
            stamp = time.time()
        expected = None
        if xng_body is not None:
            mmsi = xng_body.get('mmsi')
            kind = xng_body.get('msg_type')
            if type(mmsi) is not int or not 1 <= mmsi <= 999_999_999 or type(kind) is not int or not 1 <= kind <= 27:
                return []
            expected = (f'{mmsi:09d}', kind)
        results = []
        for sentence in sentences:
            if not isinstance(sentence, str):
                return []
            result = self.ingest_sentence(sentence, source_id, float(stamp), stream=stream, expected=expected)
            if result and result[0] is not None:
                results.append(result[0])
        if xng_body is not None:
            details = xng_body.get("details")
            if isinstance(details, dict):
                aliases = {
                    "lat": "latitude", "lon": "longitude", "sog_kt": "speed_over_ground_knots",
                    "cog_deg": "course_over_ground_deg", "heading_deg": "heading_deg",
                    "nav_status": "navigation_status_name", "name": "name", "callsign": "callsign",
                    "ship_type": "ship_type", "destination": "destination", "imo": "imo",
                    "draught_m": "draught_metres", "to_bow": "to_bow", "to_stern": "to_stern",
                    "to_port": "to_port", "to_starboard": "to_starboard", "aid_type": "aid_type",
                }
                for row in results:
                    safe_details: dict[str, str | int | float | bool] = {}
                    # Keep only scalar, bounded decoder details; these include
                    # xng's additional AIS application/static fields without
                    # allowing nested arbitrary objects into the vessel view.
                    for key, value in details.items():
                        if not isinstance(key, str) or len(safe_details) >= 64:
                            continue
                        if isinstance(value, str) and len(value) <= 256:
                            safe_details[key] = value
                        elif isinstance(value, bool) or isinstance(value, int):
                            safe_details[key] = value
                        elif isinstance(value, float) and math.isfinite(value):
                            safe_details[key] = value
                    if safe_details:
                        row["xng_details"] = safe_details
                    for key, output_key in aliases.items():
                        value = details.get(key)
                        if output_key in ("latitude", "longitude", "speed_over_ground_knots",
                                          "course_over_ground_deg", "draught_metres"):
                            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                                row[output_key] = float(value)
                        elif output_key == 'heading_deg':
                            if type(value) is int and 0 <= value < 360:
                                row[output_key] = value
                        elif output_key == "imo":
                            if isinstance(value, (int, str)) and not isinstance(value, bool):
                                text_value = str(value)
                                if text_value.isdigit() and len(text_value) <= 10 and int(text_value) > 0:
                                    row[output_key] = text_value
                        elif isinstance(value, str) and value:
                            row[output_key] = value[:256]
                        elif isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 999_999:
                            row[output_key] = value
                    lat, lon = row.get("latitude"), row.get("longitude")
                    if (not isinstance(lat, (int, float)) or not -90 <= lat <= 90
                            or not isinstance(lon, (int, float)) or not -180 <= lon <= 180):
                        row.pop("latitude", None)
                        row.pop("longitude", None)
                    stored = self._vessels.get(row["mmsi"])
                    if stored is not None and row['message_type'] in (*POSITION_TYPES, 5, 24):
                        stored.update(row)
        return results

    def snapshot(self, now: float | None = None) -> list[_Report]:
        self._next_sweep = 0
        self._purge(time.time() if now is None else now)
        return [deepcopy(row) for row in self._vessels.values()]

    def tracks(self, now: float, limit: int = _MAX_VESSELS, *, selected: str = '') -> list[_Report]:
        self._purge(now)
        tracks = []
        for row in reversed(self._vessels.values()):
            if not 0 <= now - row['last_seen'] <= self.vessel_ttl:
                continue
            track = {key: value for key, value in row.items() if key not in ('fields', 'raw_nmea', 'xng_details')}
            if selected == row['mmsi']:
                track['latest_report'] = {key: deepcopy(row[key]) for key in ('fields', 'raw_nmea', 'xng_details') if key in row}
            track['position_current'] = ('latitude' in track and 'longitude' in track and
                                         0 <= now - track.get('position_received_at', -1000) <= 600)
            if not track['position_current']:
                for key in ('latitude', 'longitude', 'course_over_ground_deg', 'speed_over_ground_knots', 'heading_deg'):
                    track.pop(key, None)
            tracks.append(track)
            if len(tracks) >= limit:
                break
        return tracks

    def _merge(self, report: _Report, now: float) -> _Report:
        mmsi = report["mmsi"]
        previous = self._vessels.get(mmsi, {}).copy()
        previous.pop('xng_details', None)
        if report['message_type'] in POSITION_TYPES:
            for key in ('speed_over_ground_knots', 'course_over_ground_deg', 'heading_deg',
                        'rate_of_turn_deg_per_min', 'navigation_status', 'navigation_status_name',
                        'latitude', 'longitude', 'position_received_at', 'position_source', 'altitude_metres'):
                previous.pop(key, None)
        merged = {**previous, **report, 'last_seen': now, 'first_seen': previous.get('first_seen', now),
                  'reports': previous.get('reports', 0) + 1}
        if "latitude" in report and "longitude" in report:
            merged["position_received_at"] = now
            merged['position_source'] = report['source_id']
        elif "position_received_at" in previous:
            merged["position_received_at"] = previous["position_received_at"]
        if any(key in report for key in ("name", "callsign", "ship_type", "destination")):
            merged["identity_received_at"] = now
        elif "identity_received_at" in previous:
            merged["identity_received_at"] = previous["identity_received_at"]
        self._vessels[mmsi] = merged
        self._vessels.move_to_end(mmsi)
        while len(self._vessels) > self.max_vessels:
            self._vessels.popitem(last=False)
        return deepcopy(merged)

    def _purge(self, now: float) -> None:
        for key, assembly in list(self._assemblies.items()):
            if not 0 <= now - assembly.created <= self.fragment_ttl:
                self._assemblies.pop(key, None)
        if now >= self._next_sweep:
            for identity in [identity for identity, row in self._vessels.items() if now - row['last_seen'] > self.vessel_ttl]:
                self._vessels.pop(identity)
            self._next_sweep = now + min(30.0, self.vessel_ttl)
        while self._vessels:
            oldest = next(iter(self._vessels.values()))
            if now - oldest['last_seen'] <= self.vessel_ttl:
                break
            self._vessels.popitem(last=False)
