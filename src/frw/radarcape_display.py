"""Prepare Radarcape aircraft snapshots for the display only."""
from __future__ import annotations
from typing import Any

import copy
import math
import re
import time


_ICAO = re.compile(r"^[0-9A-F]{6}$")


def merge_radarcape_display_rows(local_rows: list[dict[str, Any]], snapshot: object, now: float | None = None,
                                  ttl: float = 60) -> list[dict[str, Any]]:
    """Copy local rows and append fresh, unmatched Radarcape aircraft."""
    now = time.time() if now is None else now
    if not isinstance(now, (int, float)) or not math.isfinite(now):
        return [copy.deepcopy(row) for row in local_rows]

    rows = [copy.deepcopy(row) for row in local_rows]
    if not isinstance(snapshot, dict):
        return rows
    prepared = snapshot.get("display_aircraft")
    if isinstance(prepared, list):
        local_by_icao = {
            str(row.get("icao") or "").strip().upper(): row
            for row in rows if isinstance(row, dict)
            and _ICAO.fullmatch(str(row.get("icao") or "").strip().upper())
        }
        displayed = set(local_by_icao)
        for record in prepared:
            if not isinstance(record, dict):
                continue
            address = str(record.get("icao") or "").strip().upper()
            if not _ICAO.fullmatch(address):
                continue
            local = local_by_icao.get(address)
            if local is not None:
                if isinstance(record.get("radarcape_data"), dict):
                    local["radarcape_data"] = copy.deepcopy(record["radarcape_data"])
                displayed.add(address)
                continue
            if address not in displayed:
                rows.append(copy.deepcopy(record))
                displayed.add(address)
        return rows

    local_by_icao = {
        str(row.get("icao") or "").strip().upper(): row
        for row in rows if isinstance(row, dict)
        and _ICAO.fullmatch(str(row.get("icao") or "").strip().upper())
    }
    records = snapshot.get("aircraft")
    if not isinstance(records, list):
        return rows

    displayed = set(local_by_icao)
    for record in records:
        if not isinstance(record, dict):
            continue
        address = str(record.get("hex") or record.get("icao") or "").strip().upper()
        if not _ICAO.fullmatch(address):
            continue
        age = record.get("age_seconds", record.get("seen"))
        last_seen = record.get("observed_at_epoch", record.get("last_seen"))
        if (last_seen is None and isinstance(age, (int, float))
                and not isinstance(age, bool) and math.isfinite(age)):
            last_seen = now - age
        elif last_seen is not None and age is None:
            age = max(0, now - last_seen) if isinstance(last_seen, (int, float)) else None
        if age is not None and (
                not isinstance(age, (int, float)) or isinstance(age, bool)
                or not math.isfinite(age) or age < 0 or age > ttl):
            continue
        if last_seen is not None and (
                not isinstance(last_seen, (int, float)) or isinstance(last_seen, bool)
                or not math.isfinite(last_seen) or last_seen > now + 5):
            continue

        local = local_by_icao.get(address)
        if local is not None:
            local["radarcape_data"] = copy.deepcopy(record)
            displayed.add(address)
            continue
        if address in displayed:
            continue

        position_age = record.get("position_age_seconds", age)
        snapshot_time = snapshot.get("updated_at")
        if (not isinstance(snapshot_time, (int, float)) or isinstance(snapshot_time, bool)
                or not math.isfinite(snapshot_time)):
            snapshot_time = None
        report_time_valid = (
            isinstance(last_seen, (int, float)) and not isinstance(last_seen, bool)
            and math.isfinite(last_seen)
        )
        position_fresh = (isinstance(position_age, (int, float))
                          and not isinstance(position_age, bool)
                          and math.isfinite(position_age)
                          and 0 <= position_age <= ttl
                          and (snapshot_time is not None or report_time_valid))
        source_code = record.get("position_source", record.get("source", record.get("src")))
        provenance = {
            "A": "ADS-B broadcast",
            "M": "Jetvision MLAT",
            "F": "FlightAware MLAT",
            "O": "Open Glider Network",
            "L": "FLARM",
            "Radarcape ADS-B": "ADS-B broadcast",
            "Radarcape MLAT": "Jetvision MLAT",
            "Jetvision MLAT": "Jetvision MLAT",
            "FlightAware MLAT": "FlightAware MLAT",
            "Radarcape aircraft list": "Radarcape",
        }.get(str(source_code), "Radarcape")

        row: dict[str, Any] = {
            "icao": address,
            "source": "radarcape-http",
            "data_source": f"{provenance} · Radarcape display data",
            "radarcape_data": copy.deepcopy(record),
            "last_seen": float(last_seen) if last_seen is not None else None,
            "seen": float(age) if age is not None else None,
            "snapshot_received_at": (
                float(snapshot["updated_at"])
                if isinstance(snapshot.get("updated_at"), (int, float))
                and not isinstance(snapshot.get("updated_at"), bool)
                and math.isfinite(snapshot["updated_at"]) else None
            ),
            "messages": 0,
            "field_sources": {},
            "field_times": {},
            "field_ages": {},
        }
        fields = {
            "callsign": "callsign",
            "registration": "registration",
            "aircraft_type": "type",
            "type": "type",
            "latitude": "latitude",
            "longitude": "longitude",
            "altitude_ft": "altitude",
            "ground_speed_knots": "groundspeed",
            "track_deg": "track",
            "vertical_rate_fpm": "vertical_rate",
            "squawk": "squawk",
            "on_ground": "on_ground",
        }
        for source, target in fields.items():
            aliases = {
                "callsign": ("callsign", "flight"),
                "registration": ("registration",),
                "aircraft_type": ("aircraft_type", "type"),
                "type": ("aircraft_type", "type"),
                "latitude": ("latitude", "lat"),
                "longitude": ("longitude", "lon"),
                "altitude_ft": ("altitude_ft", "altitude", "alt"),
                "ground_speed_knots": ("ground_speed_knots", "speed_knots", "spd"),
                "track_deg": ("track_deg", "track_degrees", "trk"),
                "vertical_rate_fpm": ("vertical_rate_fpm", "vertical_rate"),
                "squawk": ("squawk",),
                "on_ground": ("on_ground", "ground"),
            }
            value = next((record[key] for key in aliases[source]
                          if record.get(key) is not None and record.get(key) != ""), None)
            if value is None or value == "":
                continue
            if target in {"latitude", "longitude"}:
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not math.isfinite(value)
                        or not (-90 <= value <= 90 if target == "latitude"
                                else -180 <= value <= 180)):
                    continue
                value = float(value)
                if not position_fresh:
                    continue
            elif target == "on_ground" and isinstance(value, str):
                if value not in {"G", "A", "g", "a"}:
                    continue
                value = value.upper() == "G"
            elif target == "on_ground" and type(value) is not bool:
                continue
            row[target] = value
            row["field_sources"][target] = provenance if target in {
                "latitude", "longitude", "altitude", "altitude_baro", "groundspeed",
                "track", "vertical_rate",
            } else "Radarcape"
            if isinstance(last_seen, (int, float)):
                # Jetvision's lla is measured from this aircraft-list snapshot,
                # while uti/last_seen measures age since the aircraft report.
                # They are independent clocks and must not be combined.
                field_stamp = (snapshot_time - position_age
                               if target in {"latitude", "longitude"}
                               and snapshot_time is not None
                               and isinstance(position_age, (int, float))
                               and not isinstance(position_age, bool)
                               and math.isfinite(position_age)
                               else last_seen)
                row["field_times"][target] = float(field_stamp)
                row["field_ages"][target] = round(max(0, now - field_stamp), 1)

        for source, target in (("flight_origin", "origin"),
                               ("flight_destination", "destination")):
            value = record.get(source)
            if isinstance(value, str) and value.strip() and len(value) <= 16:
                row[target] = value.strip()

        if position_fresh and "latitude" in row and "longitude" in row:
            if snapshot_time is not None and isinstance(position_age, (int, float)):
                row["position_time"] = float(snapshot_time - position_age)
            elif last_seen is not None:
                row["position_time"] = float(last_seen)
        rows.append(row)
        displayed.add(address)
    return rows


__all__ = ("merge_radarcape_display_rows",)
