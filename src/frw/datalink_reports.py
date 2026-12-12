"""Normalise documented ACARS and VDL decoder JSON without guessing identities.

ACARS and VDL payloads can contain private operational text. Callers should keep
that text in the local message view and only forward messages to a provider
when the operator has enabled that specific live feed.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json
import math
import re
from typing import Any


PROTOCOLS = frozenset({
    "acars", "vdl2", "hfdl", "jaero", "inmarsat_acars",
    "inmarsat_adsc", "aero", "aero_l", "aero_c", "std_c", "iridium",
    "ais", "aprs", "time", "eot", "sarsat", "dsc", "navtex", "adsl", "ads_l",
    "vdes", "dme", "vor", "ils", "navaid", "satdump",
})
MAX_LINE_BYTES = 64 * 1024
MAX_TEXT_LENGTH = 8192

_ICAO_HEX = re.compile(r"^[0-9A-Fa-f]{6}$")
_REGISTRATION = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,11}$")
_ACARS_PAYLOAD_KEYS = (
    "timestamp", "channel", "freq", "level", "error", "mode", "label",
    "block_id", "ack", "tail", "flight", "msgno", "text", "end",
)
_VDL2_PAYLOAD_KEYS = _ACARS_PAYLOAD_KEYS + (
    "icao", "toaddr", "depa", "dsta", "eta", "gtout", "wloff", "wlon", "gtin",
)
_XNG_PAYLOAD_KEYS = (
    "carrier_mode", "type", "kind", "details", "frequency_hz", "msg_num",
    "more_to_come", "reassembled", "assstat", "sublabel", "mfi", "crc_ok",
    "fec_corrected", "errors", "signal_rssi_db", "signal_snr_db",
    "signal_noise_db", "signal_freq_skew_hz", "link_test", "is_link_test",
    "frame_kind", "event_kind",
)


def _valid_timestamp(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) and value >= 0 else None
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    stamp = parsed.astimezone(timezone.utc).timestamp()
    return stamp if math.isfinite(stamp) and stamp >= 0 else None


def _clean_text(value: Any, limit: int = 500) -> str | None:
    if not isinstance(value, str):
        return None
    text = "".join(char if char in "\t\n\r" or ord(char) >= 32 else " " for char in value)
    text = " ".join(text.split())
    return text[:limit] or None


def _clean_message(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = "".join(char if char in "\t\n\r" or ord(char) >= 32 else " " for char in value)
    return text[:MAX_TEXT_LENGTH].strip() or None


def _clean_raw_message(value: Any) -> str | None:
    """Retain decoder message whitespace while removing invalid controls."""
    if not isinstance(value, str):
        return None
    text = "".join(char if char in "\t\n\r" or ord(char) >= 32 else " " for char in value)
    return text[:MAX_TEXT_LENGTH] or None


def _aircraft_icao(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and 0 <= value <= 0xFFFFFF:
        return f"{value:06X}"
    if isinstance(value, str):
        compact = value.strip().upper()
        if compact.startswith("0X"):
            compact = compact[2:]
        if _ICAO_HEX.fullmatch(compact):
            return compact
    return None


def _registration(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip().upper()
    # acarsdec commonly prefixes an aircraft registration with a period.
    if value.startswith("."):
        value = value[1:]
    if _REGISTRATION.fullmatch(value):
        return value
    return None


def _direction(record: Mapping[str, Any]) -> str | None:
    value = record.get("direction")
    if value is None:
        value = record.get("message_direction")
    details = record.get("details")
    if value is None and isinstance(details, Mapping):
        who = details.get("who")
        value = who.get("dir") if isinstance(who, Mapping) else None
    if not isinstance(value, str):
        return None
    normalized = value.strip().casefold().replace("_", "-")
    if normalized in {"uplink", "ground-to-air", "ground-air", "aircraft-directed"}:
        return "uplink"
    if normalized in {"downlink", "air-to-ground", "air-ground", "aircraft-originated"}:
        return "downlink"
    return None


def _position(record: Mapping[str, Any]) -> dict[str, float] | None:
    position = record.get("position")
    if not isinstance(position, Mapping) and isinstance(record.get("details"), Mapping):
        details = record["details"]
        position = details.get("position")
        if not isinstance(position, Mapping):
            position = details
    if isinstance(position, Mapping):
        latitude = position.get("latitude", position.get("lat", position.get("latitude_deg")))
        longitude = position.get("longitude", position.get("lon", position.get("longitude_deg")))
    else:
        latitude = record.get("latitude", record.get("lat", record.get("latitude_deg")))
        longitude = record.get("longitude", record.get("lon", record.get("longitude_deg")))
    if (not isinstance(latitude, (int, float)) or isinstance(latitude, bool)
            or not isinstance(longitude, (int, float)) or isinstance(longitude, bool)
            or not math.isfinite(latitude) or not math.isfinite(longitude)
            or not -90 <= latitude <= 90 or not -180 <= longitude <= 180):
        return None
    return {"latitude": float(latitude), "longitude": float(longitude)}


_XNG_LOCAL_TITLES = {
    "std_c": "Inmarsat STD-C / EGC",
    "sarsat": "406 MHz distress beacon",
    "dsc": "Digital selective calling",
    "navtex": "NAVTEX",
    "adsl": "ADS-L electronic conspicuity",
    "ads_l": "ADS-L electronic conspicuity",
    "vdes": "VDES application message",
    "dme": "DME station report",
    "vor": "VOR station report",
    "ils": "ILS station report",
    "navaid": "Radio navigation aid report",
    "aprs": "APRS packet",
    "eot": "End-of-train telemetry",
    "time": "Radio time signal",
}
_XNG_LOCAL_PROTOCOLS = frozenset(_XNG_LOCAL_TITLES)
_SUMMARY_OMIT_KEYS = frozenset({
    "raw", "raw_bits", "symbols", "payload", "wire_bytes", "details",
    "station_id", "hex", "hex_data", "data_hex", "crc",
    "bch1", "bch2", "symbols", "fec_corrected", "errors",
})


def _summary_label(key: str) -> str:
    aliases = {
        "latitude_deg": "latitude", "longitude_deg": "longitude",
        "ground_speed_mps": "ground speed", "vertical_rate_mps": "vertical rate",
        "altitude_hae_m": "altitude", "ground_track_deg": "ground track",
        "brake_pipe_pressure_psig": "brake pipe pressure",
        "hex_id": "beacon ID", "aircraft_24bit_address_hex": "aircraft ICAO address",
        "country_code": "country code",
        "battery_condition_text": "battery condition",
        "battery_charge_pct": "battery charge",
        "subject_category": "message subject",
        "source": "sender", "dest": "destination", "unit_addr": "unit address",
        "pressure_psi": "brake-pipe pressure",
        "ddm": "DDM", "ddm_ua": "DDM needle current", "sdm_pct": "SDM",
        "radial_deg": "radial",
    }
    label = aliases.get(key, key.replace("_", " ").strip())
    units = (
        ("_hae_m", "m HAE"), ("_mps", "m/s"), ("_psig", "psig"),
        ("_dbhz", "dB-Hz"), ("_dbfs", "dBFS"), ("_db", "dB"),
        ("_hz", "Hz"), ("_khz", "kHz"), ("_mhz", "MHz"),
        ("_deg", "degrees"), ("_ft", "ft"), ("_nm", "NM"),
        ("_pct", "%"), ("_ppt", "parts per thousand"), ("_s", "s"),
        ("_psi", "psig"), ("_ua", "µA"), ("_us", "µs"),
    )
    for suffix, unit in units:
        if key.endswith(suffix):
            return f"{label}: {unit}"
    return label + ":"


def _local_xng_summary(protocol: str, record: Mapping[str, Any]) -> str | None:
    """Build a short local display summary from typed xng decoder fields."""
    if protocol not in _XNG_LOCAL_PROTOCOLS:
        return None
    details = record.get("details")
    if not isinstance(details, Mapping):
        details = {}
    kind = record.get("kind") or record.get("name")
    title = _XNG_LOCAL_TITLES[protocol]
    if isinstance(kind, str) and kind.strip():
        title += " - " + kind.strip().replace("-", " ")[:80]
    parts = [title]

    position = _position(record)
    if position is not None:
        parts.append(
            f"Position {position['latitude']:.6f}°, {position['longitude']:.6f}°"
        )

    # Preserve decoder terms and their declared units. This intentionally
    # favours scalar fields; raw frames, symbol arrays and opaque structures
    # remain available in decoder_data without flooding the aircraft view.
    preferred = (
        "station", "message_type", "protocol_type", "hex_id", "country_code",
        "from", "to", "source", "dest", "category", "nature", "nature_description", "format",
        "subject_category", "message_number", "time", "utc", "flight",
        "ident", "status", "battery_condition_text", "battery_charge_pct",
        "brake_pipe_pressure_psig", "pressure_psi", "unit_addr", "unit_address", "position", "aircraft_category_name",
        "emergency_name", "ground_speed_mps", "altitude_hae_m",
        "vertical_rate_mps", "ground_track_deg", "radial_deg", "ddm",
        "sdm_pct", "cn0_dbhz", "level_dbfs", "frequency", "frequency_hz",
        "sync_confidence", "valid", "confirmed", "dut1_s",
    )
    rendered: set[str] = set()

    def append_scalar(key: str, value: Any) -> None:
        if key in _SUMMARY_OMIT_KEYS or value is None or len(parts) >= 9:
            return
        if position is not None and key in {
            "lat", "lon", "latitude", "longitude", "latitude_deg", "longitude_deg",
        }:
            return
        if isinstance(value, bool):
            shown = "yes" if value else "no"
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if not math.isfinite(value):
                return
            shown = f"{value:.6g}"
        elif isinstance(value, str):
            cleaned = _clean_text(value, 160)
            if cleaned is None:
                return
            shown = cleaned
        else:
            return
        label = _summary_label(key)
        if key == "frequency_hz" and isinstance(value, (int, float)):
            shown = f"{value / 1_000_000:.6g}"
            label = "frequency: MHz"
        if label.endswith(":"):
            parts.append(f"{label[:-1]} {shown}")
        else:
            name, unit = label.rsplit(": ", 1)
            parts.append(f"{name} {shown} {unit}")
        rendered.add(key)

    for key in preferred:
        if key in details:
            append_scalar(key, details[key])
        elif key in record and key not in {"kind", "name"}:
            append_scalar(key, record[key])
    for key, value in details.items():
        if key not in rendered and key not in preferred:
            append_scalar(str(key), value)
    for nested_key in ("vor", "ils"):
        nested = details.get(nested_key)
        records = nested if isinstance(nested, list) else [nested]
        for item in records:
            if isinstance(item, Mapping):
                for key, value in item.items():
                    append_scalar(str(key), value)
    summary = "; ".join(parts)
    return summary[:1000]


def _known_record(protocol: str, value: Mapping[str, Any]) -> Mapping[str, Any]:
    """Unwrap documented decoder envelopes while retaining envelope metadata."""
    if isinstance(value.get("body"), Mapping):
        # xng 0.35.1 emits a common envelope with mode/time/frequency and a
        # protocol-specific body. Body values take precedence over envelope
        # values, but transport-only `raw` and `source` are never forwarded.
        body = value["body"]
        value = {
            **value,
            "carrier_mode": value.get("mode"),
            "xng_body_type": body.get("type"),
            **body,
        }
    if protocol == "hfdl" and isinstance(value.get("hfdl"), Mapping):
        value = {**value, **value["hfdl"]}
    # xng exposes CRC validity in its decode metadata, separately from body.
    if isinstance(value.get("decode"), Mapping):
        decode = value["decode"]
        value = {
            **value,
            **{key: decode[key] for key in ("crc_ok", "fec_corrected", "errors")
               if key in decode and key not in value},
        }
    # Keep just the useful numeric signal measurements from xng's envelope.
    if isinstance(value.get("signal"), Mapping):
        signal = value["signal"]
        value = {
            **value,
            "signal_rssi_db": signal.get("rssi_db"),
            "signal_snr_db": signal.get("snr_db"),
            "signal_noise_db": signal.get("noise_db"),
            "signal_freq_skew_hz": signal.get("freq_skew_hz"),
        }
    return value


def _filtered_native_value(value: Any, *, _depth: int = 0) -> Any:
    """Copy bounded JSON fields for a supported provider-native wire object."""
    if _depth > 5:
        return None
    if isinstance(value, Mapping):
        if len(value) > 64:
            return None
        result = {}
        for key, item in value.items():
            if (not isinstance(key, str) or len(key) > 64
                    or key.casefold() in {"raw", "source", "provenance", "station", "station_id"}):
                continue
            filtered = _filtered_native_value(item, _depth=_depth + 1)
            if filtered is not None or item is None:
                result[key] = filtered
        return result
    if isinstance(value, list):
        if len(value) > 128:
            return None
        return [_filtered_native_value(item, _depth=_depth + 1) for item in value]
    if isinstance(value, str):
        return value[:MAX_TEXT_LENGTH]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int) and -0x80000000 <= value <= 0xFFFFFFFF:
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return None


def _native_payload(protocol: str, value: Mapping[str, Any]) -> dict[str, Any] | None:
    """Preserve only the documented native formats accepted by Airframes."""
    # xng JSONL has a different public contract. It is decoded for local use,
    # but must not be mistaken for acarsdec/dumpvdl2/dumphfdl/JAERO feed JSON.
    if isinstance(value.get("body"), Mapping):
        return None
    if protocol == "acars":
        allowed = set(_ACARS_PAYLOAD_KEYS) | {"timestamp", "channel", "station_id"}
        native = {key: value[key] for key in allowed if key in value}
        return _filtered_native_value(native)
    if protocol == "vdl2" and isinstance(value.get("vdl2"), Mapping):
        native = {key: value[key] for key in ("timestamp", "vdl2") if key in value}
        return _filtered_native_value(native)
    if protocol == "hfdl" and isinstance(value.get("hfdl"), Mapping):
        native = {key: value[key] for key in ("timestamp", "hfdl") if key in value}
        return _filtered_native_value(native)
    if protocol in {"jaero", "aero", "aero_l", "aero_c"} and isinstance(value.get("isu"), Mapping):
        native = {key: value[key] for key in ("t", "isu", "app") if key in value}
        return _filtered_native_value(native)
    return None


def _native_display_fields(protocol: str, value: Mapping[str, Any]) -> dict[str, Any]:
    """Extract display fields from verified dumpvdl2/dumphfdl/JAERO records."""
    result: dict[str, Any] = {}

    def timestamp_from(container: Any) -> float | None:
        timing = container.get("t") if isinstance(container, Mapping) else None
        if not isinstance(timing, Mapping):
            return None
        seconds, micros = timing.get("sec"), timing.get("usec", 0)
        if (isinstance(seconds, int) and not isinstance(seconds, bool)
                and isinstance(micros, int) and not isinstance(micros, bool)
                and seconds >= 0 and 0 <= micros < 1_000_000):
            return seconds + micros / 1_000_000
        return None

    if protocol == "vdl2":
        envelope = value.get("vdl2")
        stamp = timestamp_from(envelope)
        if stamp is not None:
            result["timestamp"] = stamp
        avlc = envelope.get("avlc") if isinstance(envelope, Mapping) else None
        acars = avlc.get("acars") if isinstance(avlc, Mapping) else None
        source = avlc.get("src") if isinstance(avlc, Mapping) else None
        destination = avlc.get("dst") if isinstance(avlc, Mapping) else None
        if isinstance(acars, Mapping):
            result.update({
                "tail": acars.get("reg"), "flight": acars.get("flight"),
                "msgno": acars.get("msg_num"), "text": acars.get("msg_text"),
                "label": acars.get("label"), "block_id": acars.get("blk_id"),
                "ack": acars.get("ack"),
            })
        if isinstance(source, Mapping) and isinstance(destination, Mapping):
            if source.get("type") == "Aircraft" and destination.get("type") == "Ground station":
                result["direction"] = "downlink"
            elif source.get("type") == "Ground station" and destination.get("type") == "Aircraft":
                result["direction"] = "uplink"
    elif protocol == "hfdl":
        envelope = value.get("hfdl")
        stamp = timestamp_from(envelope)
        if stamp is not None:
            result["timestamp"] = stamp
        lpdu = envelope.get("lpdu") if isinstance(envelope, Mapping) else None
        if isinstance(lpdu, Mapping):
            ac_info = lpdu.get("ac_info")
            if isinstance(ac_info, Mapping):
                result["icao"] = ac_info.get("icao")
            source, destination = lpdu.get("src"), lpdu.get("dst")
            if isinstance(source, Mapping) and isinstance(destination, Mapping):
                if source.get("type") == "Aircraft" and destination.get("type") == "Ground station":
                    result["direction"] = "downlink"
                elif source.get("type") == "Ground station" and destination.get("type") == "Aircraft":
                    result["direction"] = "uplink"
            hfnpdu = lpdu.get("hfnpdu")
            if isinstance(hfnpdu, Mapping):
                acars = hfnpdu.get("acars")
                if isinstance(acars, Mapping):
                    result.update({
                        "tail": acars.get("reg"), "flight": acars.get("flight"),
                        "msgno": acars.get("msg_num"), "text": acars.get("msg_text"),
                        "label": acars.get("label"), "block_id": acars.get("blk_id"),
                        "ack": acars.get("ack"),
                    })
                if hfnpdu.get("flight_id") is not None and "flight" not in result:
                    result["flight"] = hfnpdu.get("flight_id")
                position = hfnpdu.get("pos")
                if isinstance(position, Mapping):
                    result["position"] = position
    elif protocol in {"jaero", "aero", "aero_l", "aero_c"}:
        stamp = timestamp_from(value)
        if stamp is not None:
            result["timestamp"] = stamp
        isu = value.get("isu")
        acars = isu.get("acars") if isinstance(isu, Mapping) else None
        source = isu.get("src") if isinstance(isu, Mapping) else None
        destination = isu.get("dst") if isinstance(isu, Mapping) else None
        if isinstance(acars, Mapping):
            result.update({
                "tail": acars.get("reg"), "flight": acars.get("flight"),
                "text": acars.get("msg_text"), "label": acars.get("label"),
                "block_id": acars.get("blk_id"), "ack": acars.get("ack"),
            })
        if isinstance(source, Mapping) and isinstance(destination, Mapping):
            if source.get("type") == "Aircraft Earth Station" and destination.get("type") == "Ground Earth Station":
                result["direction"] = "downlink"
            elif source.get("type") == "Ground Earth Station" and destination.get("type") == "Aircraft Earth Station":
                result["direction"] = "uplink"
    return {key: item for key, item in result.items() if item is not None}


def normalize_decoder_message(
    protocol: str,
    value: Any,
    *,
    source_id: str = "",
) -> dict[str, Any] | None:
    """Normalise one decoder JSON object or one JSONL line.

    Records with no trustworthy aircraft identifier remain useful messages.
    Uplink messages remain visible as received messages, but destination
    addresses are never promoted to aircraft identity.
    """
    protocol = protocol.strip().casefold() if isinstance(protocol, str) else ""
    if protocol not in PROTOCOLS or not isinstance(value, (str, bytes, bytearray, Mapping)):
        return None
    if isinstance(value, (str, bytes, bytearray)):
        try:
            encoded = value.encode("utf-8") if isinstance(value, str) else bytes(value)
            if len(encoded) > MAX_LINE_BYTES:
                return None
            value = json.loads(encoded.decode("utf-8"))
        except (UnicodeError, ValueError, TypeError):
            return None
    if not isinstance(value, Mapping):
        return None

    native_payload = _native_payload(protocol, value)
    record = _known_record(protocol, value)
    record = {**record, **_native_display_fields(protocol, value)}
    timestamp = _valid_timestamp(record.get("timestamp"))
    direction = _direction(record)
    # VDL2's icao is the aircraft address. toaddr is a destination and may
    # name a ground station. Never use it to populate aircraft identity.
    raw_icao = record.get("icao")
    details = record.get("details")
    if raw_icao is None and protocol == "hfdl" and isinstance(details, Mapping):
        raw_icao = details.get("icao")
        who = details.get("who")
        if raw_icao is None and isinstance(who, Mapping):
            raw_icao = who.get("icao")
    icao = None if direction == "uplink" else _aircraft_icao(raw_icao)
    registration = None if direction == "uplink" else _registration(
        record.get("registration") if record.get("registration") is not None
        else record.get("tail")
    )
    callsign = None if direction == "uplink" else _clean_text(record.get("callsign"), 32)
    flight_number = _clean_text(
        record.get("flight_number") if record.get("flight_number") is not None
        else record.get("flight") if record.get("flight") is not None
        else details.get("flight") if isinstance(details, Mapping) else None, 32
    )
    text = record.get("text")
    if text is None:
        text = record.get("message")
    if text is None and isinstance(details, Mapping):
        text = details.get("text")
    raw_message_text = _clean_raw_message(text)
    message_type = record.get("message_type")
    if protocol in _XNG_LOCAL_PROTOCOLS and isinstance(details, Mapping):
        if protocol == "navtex":
            message_type = details.get("subject_category") or message_type
        elif protocol == "sarsat":
            message_type = details.get("message_type") or message_type
    if message_type is None:
        message_type = record.get("label")
    if message_type is None:
        message_type = record.get("kind")
    if message_type is None:
        message_type = record.get("name") or record.get("ident") or record.get("station")
    if message_type is None:
        message_type = record.get("type") or record.get("xng_body_type")
    if text is None:
        text = _local_xng_summary(protocol, record)
    payload_keys = set(_ACARS_PAYLOAD_KEYS) | set(_XNG_PAYLOAD_KEYS)
    if protocol == "vdl2":
        payload_keys.update(_VDL2_PAYLOAD_KEYS)
    elif protocol == "hfdl":
        payload_keys.update(("icao", "latitude", "longitude", "position"))
    decoder_payload = {
        key: record[key] for key in payload_keys
        if key in record and _safe_payload_value(record[key])
    }
    # xng 0.35.1 uses msg_num and more_to_come in ACARS bodies, and reports
    # tuned frequency in Hz rather than acarsdec's MHz `freq` field. Preserve
    # source units and names explicitly; do not silently convert units.
    for key in ("frequency_hz", "msg_num", "more_to_come", "crc_ok",
                "signal_rssi_db", "signal_snr_db"):
        if key in record and _safe_payload_value(record[key]):
            decoder_payload[key] = record[key]
    result = {
        "protocol": protocol,
        "source_id": _clean_text(source_id, 128) or "",
        "timestamp": timestamp,
        "aircraft_id": icao or registration,
        "icao": icao,
        "registration": registration,
        "callsign": callsign,
        "flight_number": flight_number,
        "message_type": _clean_text(message_type, 80 if protocol in _XNG_LOCAL_PROTOCOLS else 24),
        "direction": direction,
        "text": _clean_message(text),
        "raw_message_text": raw_message_text,
        "position": _position(record),
        "decoder_payload": decoder_payload,
    }
    if isinstance(native_payload, dict):
        result["native_payload"] = native_payload
    return result


def _safe_payload_value(value: Any, *, _depth: int = 0) -> bool:
    if _depth > 5:
        return False
    if isinstance(value, bool) or value is None:
        return True
    if isinstance(value, str):
        return len(value) <= MAX_TEXT_LENGTH and not any(
            ord(char) < 32 and char not in "\t\n\r" for char in value
        )
    if isinstance(value, int):
        return -0x80000000 <= value <= 0xFFFFFFFF
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, Mapping):
        return len(value) <= 64 and all(
            isinstance(key, str) and len(key) <= 64
            and _safe_payload_value(item, _depth=_depth + 1)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return len(value) <= 128 and all(
            _safe_payload_value(item, _depth=_depth + 1) for item in value
        )
    return False


def parse_decoder_line(protocol: str, line: str | bytes, *, source_id: str = "") -> dict[str, Any] | None:
    """Parse exactly one newline-delimited JSON record from a decoder."""
    return normalize_decoder_message(protocol, line, source_id=source_id)


__all__ = ("PROTOCOLS", "normalize_decoder_message", "parse_decoder_line")
