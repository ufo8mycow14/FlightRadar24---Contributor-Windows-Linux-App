"""Validate xng radiosonde JSON and format Airframes payload summaries.

Only openly decoded sonde telemetry is accepted. The decoder's full envelope,
RF provenance and raw frame are deliberately not forwarded to Airframes.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import math
import re
from typing import Any


_GPS_EPOCH = datetime(1980, 1, 6, tzinfo=timezone.utc)
_GPS_UTC_LEAP_SECONDS = 18
_GPS_WEEK_MS = 604_800_000
_TEXT_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _text(value: Any, limit: int = 64) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > limit or _TEXT_CONTROL.search(value):
        return None
    return value


def _number(value: Any, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    if not math.isfinite(result) or result < low or result > high:
        return None
    return result


def _integer(value: Any, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return None
    return value


def _first_number(source: Mapping[str, Any], names: tuple[str, ...], low: float,
                  high: float) -> float | None:
    for name in names:
        if name in source:
            result = _number(source[name], low, high)
            if result is not None:
                return result
    return None


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if result.tzinfo is None:
        return None
    return result.astimezone(timezone.utc)


def _gps_timestamp(details: Mapping[str, Any]) -> datetime | None:
    gps_time = details.get("gps_time")
    if not isinstance(gps_time, Mapping):
        return None
    week = _integer(gps_time.get("week"), 1, 10_000)
    tow_ms = _integer(gps_time.get("tow_ms"), 0, _GPS_WEEK_MS - 1)
    if week is None or tow_ms is None:
        return None
    return (_GPS_EPOCH + timedelta(milliseconds=week * _GPS_WEEK_MS + tow_ms)
            - timedelta(seconds=_GPS_UTC_LEAP_SECONDS))


def _xdata(details: Mapping[str, Any]) -> str | None:
    packets = details.get("xdata")
    if not isinstance(packets, list):
        return None
    items = []
    for packet in packets[:32]:
        if not isinstance(packet, Mapping):
            continue
        instrument = _integer(packet.get("instrument_id"), 0, 255)
        chain = _integer(packet.get("chain"), 0, 255)
        fields = _text(packet.get("fields"), 128)
        if instrument is not None and chain is not None and fields is not None:
            items.append(f"{instrument:02X}{chain:02X}{fields}")
    return "#".join(items)[:2048] or None


def normalize_sonde(payload: Any, *, source_id: str = "") -> dict[str, Any] | None:
    """Return validated display fields and the documented Airframes JSON body.

    ``payload`` is the JSON emitted by `xng listen --mode sonde --json`:
    ``body.type`` must be ``sonde`` and ``body.details`` contains the decoder's
    telemetry. No aircraft address is inferred from a sonde serial.
    """
    if not isinstance(payload, Mapping):
        return None
    body = payload.get("body")
    if not isinstance(body, Mapping) or body.get("type") != "sonde":
        return None
    details = body.get("details")
    if not isinstance(details, Mapping):
        return None
    serial = _text(details.get("serial"), 64)
    model = _text(body.get("kind"), 32)
    if serial is None or model is None:
        return None

    position = details.get("gps_pos")
    if not isinstance(position, Mapping):
        position = details
    latitude = _first_number(position, ("lat", "latitude"), -90, 90)
    longitude = _first_number(position, ("lon", "longitude"), -180, 180)
    if latitude is None or longitude is None or (latitude == 0 and longitude == 0):
        return None
    satellites_value = position.get("num_sv", position.get("sats"))
    satellites = None
    if satellites_value is not None:
        satellites = _integer(satellites_value, 1, 100)
        if satellites is None:
            return None

    frequency_hz = _integer(payload.get("frequency_hz"), 300_000_000, 2_000_000_000)
    if frequency_hz is None:
        return None
    received_time = _timestamp(payload.get("timestamp"))
    if received_time is None:
        return None
    observation_time = _gps_timestamp(details) or received_time

    altitude_m = _first_number(position, ("alt_m", "altitude_m", "altitude", "alt"), 0, 60_000)
    speed_ms = _first_number(position, ("speed_ms",), 0, 500)
    course = _first_number(position, ("course_deg", "heading"), 0, 360)
    if course == 360:
        course = 0.0
    climb_ms = _first_number(position, ("climb_ms", "vel_v"), -100, 100)
    frame_number = _integer(details.get("frame_num"), 0, 2**63 - 1)
    battery_v = _first_number(details, ("battery_v",), 0, 50)
    temperature_c = _first_number(details, ("temp_c",), -120, 80)
    humidity_pct = _first_number(details, ("humidity_pct",), 0, 100)
    pressure_source = _text(details.get("pressure_source"), 32)
    pressure_hpa = (_first_number(details, ("pressure_hpa",), 0, 1200)
                    if pressure_source == "sensor" else None)
    subtype = _text(details.get("subtype"), 48)
    burst_timer_s = _integer(details.get("burst_timer_s"), 0, 10_000_000)
    dewpoint_c = _first_number(details, ("dewpoint_c",), -120, 80)

    frequency_mhz = frequency_hz / 1_000_000
    summary: dict[str, Any] = {
        "type": "PAYLOAD_SUMMARY",
        "callsign": serial,
        "latitude": latitude,
        "longitude": longitude,
        "altitude": altitude_m,
        "speed": round(speed_ms * 3.6, 3) if speed_ms is not None else -1.0,
        "heading": course if course is not None else -1.0,
        "time": observation_time.strftime("%H:%M:%S"),
        "datetime": observation_time.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "comment": "Radiosonde",
        "model": model.upper(),
        "freq": f"{frequency_mhz:.3f} MHz",
        "f_centre": frequency_hz,
        "frame": frame_number,
        "vel_h": speed_ms,
        "vel_v": climb_ms,
        "sats": satellites,
        "batt": battery_v,
        "temp": temperature_c if temperature_c is not None else -273.0,
        "humidity": humidity_pct if humidity_pct is not None else -1.0,
        "pressure": pressure_hpa if pressure_hpa is not None else -1.0,
        "software_name": "xng",
    }
    if subtype:
        summary["subtype"] = subtype
    if burst_timer_s is not None:
        summary["bt"] = burst_timer_s
    if dewpoint_c is not None:
        summary["dewpoint"] = dewpoint_c
    if details.get("burst") is True:
        summary["burst"] = True
    for key in ("firmware", "mainboard"):
        value = _text(details.get(key), 64)
        if value:
            summary[key] = value
    if pressure_source:
        summary["pressure_source"] = pressure_source
    xdata = _xdata(details)
    if xdata:
        summary["xdata"] = xdata

    app = payload.get("source")
    if isinstance(app, Mapping):
        app_info = app.get("app")
        if isinstance(app_info, Mapping):
            version = _text(app_info.get("version"), 32)
            if version:
                summary["software_version"] = version

    result: dict[str, Any] = {
        "callsign": serial,
        "flight": serial,
        "type": model.upper(),
        "latitude": latitude,
        "longitude": longitude,
        "frequency": frequency_hz / 1000,
        "message_type": "PAYLOAD_SUMMARY",
        "decoder_payload": summary,
    }
    if altitude_m is not None:
        result["altitude_ft"] = round(altitude_m * 3.280839895, 1)
    if speed_ms is not None:
        result["speed"] = round(speed_ms * 3.6, 3)
    if course is not None:
        result["track"] = course
    return result


__all__ = ["normalize_sonde"]
