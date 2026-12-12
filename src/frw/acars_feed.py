"""Local, bounded ACARS message feed shared by the desktop and web views."""
from __future__ import annotations

import math
import re
from typing import Any, TypeGuard

Record = dict[str, Any]

FEED_PROTOCOLS = frozenset({
    "acars", "vdl2", "hfdl", "jaero", "inmarsat_acars", "aero", "aero_l",
    "aero_c", "iridium",
})
FEED_LIMIT = 250
_LINK_TEST_KINDS = frozenset({"link-test", "link_test", "link test", "link-management-test"})
# Label meanings and documented Q2/QF examples:
# https://github.com/airframesio/acars-message-documentation/blob/main/research/Q0.md
# https://github.com/airframesio/acars-message-documentation/blob/main/research/Q2.md
# https://github.com/airframesio/acars-message-documentation/blob/main/research/QF.md
_Q2_ETA = re.compile(r"^ {3}(\d{4})\s+(\d{2,3})/DS ([A-Z]{4})$")
_QF_OFF_DESTINATION = re.compile(r"^([A-Z]{3})(\d{4})([A-Z]{3})$")
_PROTOCOL_NAMES = {
    "acars": "ACARS", "vdl2": "VDL Mode 2", "hfdl": "HFDL",
    "jaero": "Inmarsat ACARS", "inmarsat_acars": "Inmarsat ACARS",
    "aero": "Inmarsat ACARS", "aero_l": "Inmarsat Aero L",
    "aero_c": "Inmarsat Aero C", "iridium": "Iridium ACARS",
}


def _message_summary(row: Record, label: object) -> str:
    raw_text = row.get("_raw_text")
    if isinstance(label, str) and isinstance(raw_text, str):
        if label == "Q2":
            match = _Q2_ETA.fullmatch(raw_text)
            if match and _valid_hhmm(match[1]):
                return f"Estimated arrival at {match[3]} at {match[1][:2]}:{match[1][2:]} UTC."
        if label == "QF":
            match = _QF_OFF_DESTINATION.fullmatch(raw_text)
            if match and _valid_hhmm(match[2]):
                return (f"Airborne from {match[1]} at {match[2][:2]}:{match[2][2:]} UTC, "
                        f"destination {match[3]}.")
    if label == "Q0" and not raw_text:
        return "ACARS link test."
    fallback = row.get("text")
    if not raw_text and isinstance(fallback, str) and fallback:
        return fallback
    return "ACARS message." if not raw_text else ""


def _valid_hhmm(value: str) -> bool:
    return int(value[:2]) < 24 and int(value[2:]) < 60


def _native_acars_body(protocol: str, decoder: Record) -> Record | None:
    if protocol == "vdl2":
        carrier = decoder.get("vdl2")
        avlc = carrier.get("avlc") if isinstance(carrier, dict) else None
        body = avlc.get("acars") if isinstance(avlc, dict) else None
    elif protocol == "hfdl":
        carrier = decoder.get("hfdl")
        lpdu = carrier.get("lpdu") if isinstance(carrier, dict) else None
        hfnpdu = lpdu.get("hfnpdu") if isinstance(lpdu, dict) else None
        body = hfnpdu.get("acars") if isinstance(hfnpdu, dict) else None
    elif protocol in {"aero", "aero_l", "aero_c", "jaero"}:
        isu = decoder.get("isu")
        body = isu.get("acars") if isinstance(isu, dict) else None
    else:
        body = None
    return body if isinstance(body, dict) else None


def _decoder_fields(row: Record, decoder: Record) -> Record:
    payload = row.get("decoder_payload")
    if isinstance(payload, dict):
        return payload
    if any(protocol in decoder for protocol in FEED_PROTOCOLS):
        return {}
    return decoder


def _is_acars_message(protocol: str, row: Record, decoder: Record, payload: Record) -> bool:
    if protocol == "acars":
        return True
    if payload.get("type") == "acars" or payload.get("xng_body_type") == "acars":
        return True
    if protocol in {"iridium", "inmarsat_acars"}:
        return bool(payload or row.get("message_type") or row.get("text"))
    if _native_acars_body(protocol, decoder):
        return True
    return bool(payload.get("label") and (payload.get("text") or payload.get("message")))


def _is_link_test(row: Record, payload: Record) -> bool:
    for key in ("link_test", "is_link_test"):
        if payload.get(key) is True:
            return True
    for key in ("kind", "frame_kind", "event_kind"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip().casefold() in _LINK_TEST_KINDS:
            return True
    message_type = row.get("message_type")
    return isinstance(message_type, str) and message_type.strip().casefold() in _LINK_TEST_KINDS


def _raw_message_text(row: Record, protocol: str, payload: Record, decoder: Record) -> str:
    source_text = row.get("raw_message_text")
    if isinstance(source_text, str):
        return source_text
    for key in ("text", "message"):
        value = payload.get(key)
        if isinstance(value, str):
            return value
    acars = _native_acars_body(protocol, decoder)
    if isinstance(acars, dict):
        for key in ("msg_text", "text"):
            value = acars.get(key)
            if isinstance(value, str):
                return value
    details = payload.get("details")
    text = details.get("text") if isinstance(details, dict) else None
    return text if isinstance(text, str) else ""


def _supported(row: object) -> TypeGuard[Record]:
    return isinstance(row, dict) and isinstance(row.get("protocol"), str) and row["protocol"] in FEED_PROTOCOLS


def _valid_time(value: object) -> TypeGuard[int | float]:
    return type(value) is int or isinstance(value, float) and math.isfinite(value)


def build_acars_feed(snapshot: Record, *, limit: int = FEED_LIMIT) -> Record:
    """Select recent ACARS-carrier records and expose display-safe source status."""
    rows = snapshot.get("messages", []) if isinstance(snapshot, dict) else []
    profiles = snapshot.get("profiles", []) if isinstance(snapshot, dict) else []
    if not isinstance(rows, list):
        rows = []
    if not isinstance(profiles, list):
        profiles = []
    sources = []
    source_names = {}
    for profile in profiles:
        if not _supported(profile):
            continue
        source_id = profile.get("id")
        if not isinstance(source_id, str):
            continue
        name = profile.get("name") if isinstance(profile.get("name"), str) else "Radio source"
        source_names[source_id] = name
        source = {key: profile.get(key) for key in (
            "id", "name", "protocol", "source", "state", "connected", "received", "accepted", "rejected",
        )}
        source["error"] = profile.get("error") if isinstance(profile.get("error"), str) else ""
        sources.append(source)

    messages = []
    for row in rows:
        if not _supported(row):
            continue
        source_id = row.get("profile_id")
        if not isinstance(source_id, str):
            continue
        event_id = row.get("id")
        timestamp = row.get("received_at")
        if not isinstance(event_id, str) or not _valid_time(timestamp):
            continue
        decoder = row.get("decoder_data")
        decoder = decoder if isinstance(decoder, dict) else {}
        payload = _decoder_fields(row, decoder)
        if not _is_acars_message(row["protocol"], row, decoder, payload):
            continue
        raw_text = _raw_message_text(row, row["protocol"], payload, decoder)
        label = row.get("message_type") or payload.get("label")
        summary = _message_summary({**row, "_raw_text": raw_text}, label)
        decoder_timestamp = row.get("timestamp")
        if not _valid_time(decoder_timestamp):
            decoder_timestamp = None
        messages.append({
            "id": f"{source_id}:{event_id}",
            "timestamp": decoder_timestamp,
            "received_at": timestamp,
            "protocol": row["protocol"],
            "protocol_name": row.get("protocol_name") or _PROTOCOL_NAMES[row["protocol"]],
            "source_id": source_id,
            "source_name": source_names.get(source_id, "Radio source"),
            "icao": row.get("icao"),
            "registration": row.get("registration"),
            "callsign": row.get("callsign"),
            "flight_number": row.get("flight_number"),
            "direction": row.get("direction"),
            "label": label if label is not None else decoder.get("label"),
            "text": raw_text,
            "summary": summary,
            "link_test": _is_link_test(row, {**decoder, **payload}) or (
                label == "Q0" and not raw_text.strip()),
        })
    messages.sort(key=lambda message: message["received_at"], reverse=True)
    bounded_limit = min(FEED_LIMIT, max(1, int(limit)))
    return {
        "available": bool(sources),
        "total": len(messages),
        "limit": bounded_limit,
        "sources": sources,
        "messages": messages[:bounded_limit],
    }
