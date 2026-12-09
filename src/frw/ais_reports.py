"""Local AIS NMEA and AIS-catcher JSON decoding.

Vessel reports use a separate store and field names from aircraft observations.
The JSON adapter follows AIS-catcher's documented JSON_NMEA / JSON_FULL form
and decodes its original NMEA sentences.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import math
import re
import time


_MAX_SENTENCE_LENGTH = 1024
_MAX_ASSEMBLIES = 256
_MAX_VESSELS = 20_000
_FRAGMENT_TTL = 30.0
_VESSEL_TTL = 6 * 60 * 60
_MMSI = re.compile(r"^[0-9]{9}$")
_SENTENCE = re.compile(
    r"^!(?P<talker>[A-Z0-9]{2})(?P<kind>VDM|VDO),"
    r"(?P<total>[1-9]),(?P<number>[1-9]),(?P<sequence>[0-9]?),"
    r"(?P<channel>[A-Z0-9]?),(?P<payload>[0-W`-w]{1,168}),"
    r"(?P<fill>[0-5])\*(?P<checksum>[0-9A-Fa-f]{2})$"
)
_ASCII6 = "@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^- !\"#$%&'()*+,-./0123456789:;<=>?"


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


def _text(bits: str, start: int, characters: int) -> str:
    end = start + characters * 6
    if start < 0 or end > len(bits):
        raise ValueError("AIS text field is incomplete.")
    value = "".join(_ASCII6[_unsigned(bits, offset, 6)] for offset in range(start, end, 6))
    return value.replace("@", "").strip()


def _put_text(target: dict, key: str, value: str) -> None:
    if value:
        target[key] = value


def _position(bits: str, report: dict, *, lon_at: int, lat_at: int,
              sog_at: int | None, cog_at: int | None, heading_at: int | None,
              accuracy_at: int | None, coordinate_widths=(28, 27), scale=600_000,
              sog_width=10, sog_scale=0.1, sog_unavailable=1023,
              cog_width=12, cog_scale=0.1, cog_unavailable=3600,
              heading_width=9, heading_unavailable=511,
              lon_unavailable=None, lat_unavailable=None) -> None:
    if accuracy_at is not None:
        report["position_accuracy"] = bool(_unsigned(bits, accuracy_at, 1))
    lon_width, lat_width = coordinate_widths
    lon = _signed(bits, lon_at, lon_width)
    lat = _signed(bits, lat_at, lat_width)
    if abs(lon) < (lon_unavailable or 181 * scale) and abs(lat) < (lat_unavailable or 91 * scale):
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
        if heading < heading_unavailable:
            report["heading_deg"] = heading


def _decode_payload(bits: str, *, received_at: float, source_id: str) -> dict:
    if len(bits) < 38:
        raise ValueError("AIS message is too short to contain an identity.")
    message_type = _unsigned(bits, 0, 6)
    mmsi = str(_unsigned(bits, 8, 30)).zfill(9)
    if not _MMSI.fullmatch(mmsi):
        raise ValueError("AIS message contains an invalid MMSI.")
    report = {
        "mmsi": mmsi,
        "message_type": message_type,
        "received_at": received_at,
        "source_id": source_id,
        "data_source": "AIS",
    }
    if message_type in (1, 2, 3):
        report["navigation_status"] = _unsigned(bits, 38, 4)
        rot = _signed(bits, 42, 8)
        if rot != -128:
            report["rate_of_turn_deg_per_min"] = math.copysign((abs(rot) / 4.733) ** 2, rot) if rot else 0.0
        _position(bits, report, lon_at=61, lat_at=89, sog_at=50, cog_at=116,
                  heading_at=128, accuracy_at=60)
    elif message_type in (18, 19):
        _position(bits, report, lon_at=57, lat_at=85, sog_at=46, cog_at=112,
                  heading_at=124, accuracy_at=56)
        if message_type == 19:
            _put_text(report, "name", _text(bits, 143, 20))
            ship_type = _unsigned(bits, 263, 8)
            if ship_type:
                report["ship_type"] = ship_type
    elif message_type == 27:
        if len(bits) < 96:
            raise ValueError("AIS long-range position message is incomplete.")
        report["position_accuracy"] = bool(_unsigned(bits, 38, 1))
        report["navigation_status"] = _unsigned(bits, 40, 4)
        lon, lat = _signed(bits, 44, 18), _signed(bits, 62, 17)
        if abs(lon) <= 180 * 600 and abs(lat) <= 90 * 600:
            report["longitude"], report["latitude"] = lon / 600, lat / 600
        speed, course = _unsigned(bits, 79, 6), _unsigned(bits, 85, 9)
        if speed < 63:
            report["speed_over_ground_knots"] = float(speed)
        if course < 360:
            report["course_over_ground_deg"] = float(course)
    elif message_type == 5:
        _put_text(report, "callsign", _text(bits, 70, 7))
        _put_text(report, "name", _text(bits, 112, 20))
        ship_type = _unsigned(bits, 232, 8)
        if ship_type:
            report["ship_type"] = ship_type
        imo = _unsigned(bits, 40, 30)
        if imo:
            report["imo"] = str(imo)
        _put_text(report, "destination", _text(bits, 302, 20))
        draught = _unsigned(bits, 294, 8)
        if draught:
            report["draught_metres"] = draught / 10
    elif message_type == 24:
        part = _unsigned(bits, 38, 2)
        if part == 0:
            _put_text(report, "name", _text(bits, 40, 20))
        elif part == 1:
            ship_type = _unsigned(bits, 40, 8)
            if ship_type:
                report["ship_type"] = ship_type
            _put_text(report, "vendor", _text(bits, 48, 3))
            _put_text(report, "callsign", _text(bits, 90, 7))
    elif message_type == 21:
        ship_type = _unsigned(bits, 38, 5)
        if ship_type:
            report["aid_type"] = ship_type
        _put_text(report, "name", _text(bits, 43, 20))
        _position(bits, report, lon_at=164, lat_at=192, sog_at=None,
                  cog_at=None, heading_at=None, accuracy_at=162)
    return report


class AISReceiver:
    """Decode AIS NMEA and documented AIS-catcher JSON into a vessel store."""

    def __init__(self, *, fragment_ttl: float = _FRAGMENT_TTL,
                 vessel_ttl: float = _VESSEL_TTL, max_assemblies: int = _MAX_ASSEMBLIES,
                 max_vessels: int = _MAX_VESSELS):
        self.fragment_ttl = fragment_ttl
        self.vessel_ttl = vessel_ttl
        self.max_assemblies = max_assemblies
        self.max_vessels = max_vessels
        self._assemblies: OrderedDict[tuple, _Assembly] = OrderedDict()
        self._vessels: OrderedDict[str, dict] = OrderedDict()

    def feed_nmea(self, sentence: str, source_id: str = "default",
                  received_at: float | None = None) -> list[dict]:
        """Accept one checksum-valid !AIVDM/!AIVDO line and return decoded vessels."""
        result = self.ingest_sentence(sentence, source_id, received_at)
        return [result[0]] if result and result[0] is not None else []

    def ingest_sentence(self, sentence, source_id, received_at, *, stream=None):
        """Return (vessel, original sentences), (None, ()) while pending, or None if invalid."""
        if not isinstance(sentence, str) or len(sentence) > _MAX_SENTENCE_LENGTH:
            return None
        sentence = sentence.strip()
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
        if not isinstance(now, (int, float)) or not math.isfinite(now):
            return None
        self._purge(now)
        source_id = str(source_id)[:80]
        originals = (sentence,)
        if total > 1:
            key = (source_id, stream, match["talker"], match["kind"], match["channel"],
                   match["sequence"], total)
            if number == 1:
                self._assemblies[key] = _Assembly(now, {}, 0)
            assembly = self._assemblies.get(key)
            if assembly is None:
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
            report = _decode_payload(bits, received_at=now, source_id=source_id)
        except ValueError:
            return None
        return self._merge(report, now), originals

    def feed_json(self, payload, source_id: str = "default",
                  received_at: float | None = None, *, stream=None) -> list[dict]:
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
        results = []
        for sentence in sentences:
            if not isinstance(sentence, str):
                return []
            result = self.ingest_sentence(sentence, source_id, float(stamp), stream=stream)
            if result and result[0] is not None:
                results.append(result[0])
        if xng_body is not None:
            mmsi = xng_body.get("mmsi")
            msg_type = xng_body.get("msg_type")
            if (isinstance(mmsi, bool) or not isinstance(mmsi, int) or not 1 <= mmsi <= 999_999_999
                    or isinstance(msg_type, bool) or not isinstance(msg_type, int) or not 1 <= msg_type <= 27):
                return []
            matching = [row for row in results if row["mmsi"] == str(mmsi).zfill(9)]
            if not matching:
                return []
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
                for row in matching:
                    safe_details = {}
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
                    if stored is not None:
                        stored.update(row)
        return results

    def snapshot(self, now: float | None = None) -> list[dict]:
        self._purge(time.time() if now is None else now)
        return [dict(row) for row in self._vessels.values()]

    def _merge(self, report: dict, now: float) -> dict:
        mmsi = report["mmsi"]
        previous = self._vessels.get(mmsi, {})
        merged = {**previous, **report, "last_seen": now}
        if "latitude" in report and "longitude" in report:
            merged["position_received_at"] = now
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
        return dict(merged)

    def _purge(self, now: float) -> None:
        for key, assembly in list(self._assemblies.items()):
            if now - assembly.created > self.fragment_ttl:
                self._assemblies.pop(key, None)
        for key, vessel in list(self._vessels.items()):
            if now - vessel.get("last_seen", 0) > self.vessel_ttl:
                self._vessels.pop(key, None)
