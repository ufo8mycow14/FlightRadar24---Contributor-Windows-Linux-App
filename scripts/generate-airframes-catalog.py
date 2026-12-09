"""Regenerate the compact, safe Airframes catalogue from a pinned OpenAPI source.

The upstream OpenAPI repository has no identified redistribution licence. This
script fetches the exact pinned document for local generation only and emits a
small allowlisted operation/parameter catalogue; it does not vendor the source.
The application imports only the generated Python module and works offline.

Run with: uv run --with PyYAML==6.0.3 --python 3.12 python scripts/generate-airframes-catalog.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from pprint import pformat
import re
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = ROOT / "docs" / "airframes-catalog-allowlist.json"
OUTPUT = ROOT / "src" / "frw" / "airframes_catalog_generated.py"
MAX_SCHEMA_BYTES = 1_000_000


def _schema_source(allowlist, override):
    if override:
        payload = Path(override).read_bytes()
    else:
        request = urllib.request.Request(
            allowlist["source"],
            headers={"Accept": "application/yaml, text/yaml, */*",
                     "User-Agent": "FlightRadar24-Airframes-catalog-generator"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.geturl() != allowlist["source"]:
                raise SystemExit("Pinned Airframes OpenAPI URL redirected; refusing source substitution.")
            payload = response.read(MAX_SCHEMA_BYTES + 1)
    if len(payload) > MAX_SCHEMA_BYTES:
        raise SystemExit("Pinned Airframes OpenAPI document is larger than the generator limit.")
    actual = hashlib.sha256(payload).hexdigest()
    if actual != allowlist["source_sha256"]:
        raise SystemExit(f"Pinned OpenAPI SHA-256 mismatch: expected {allowlist['source_sha256']}, got {actual}.")
    return payload, actual


def _resolve_schema(schema, components):
    if not isinstance(schema, dict):
        return {}
    ref = schema.get("$ref")
    if not ref:
        return schema
    prefix = "#/components/schemas/"
    if not ref.startswith(prefix):
        raise SystemExit(f"Unsupported request/schema reference: {ref}")
    value = components
    for name in ref[len(prefix):].split("/"):
        value = value.get(name) if isinstance(value, dict) else None
    if not isinstance(value, dict):
        raise SystemExit(f"Missing schema reference: {ref}")
    return value


def _label(name):
    known = {
        "icao": "ICAO address", "iata": "IATA code", "mmsi": "MMSI",
        "icao24": "ICAO 24-bit address", "bbox": "Bounding box",
        "xmin": "Western longitude", "xmax": "Eastern longitude",
        "ymin": "Southern latitude", "ymax": "Northern latitude",
        "lon": "Longitude", "lat": "Latitude", "hz": "Frequency (Hz)",
        "mhz": "Frequency (MHz)", "id": "Record ID", "cacheId": "Live cache ID",
        "norad": "NORAD catalogue number", "uuid": "Station UUID",
        "icao_direction": "ICAO endpoint", "before_id": "Older than record ID",
        "since": "Created after (ISO 8601)", "until": "Created on or before (ISO 8601)",
    }
    return known.get(name, re.sub(r"[_-]+", " ", name).strip().capitalize())


def _param(name, location, required, schema, description="", *, body=False):
    schema = schema if isinstance(schema, dict) else {}
    example = schema.get("example")
    kind = schema.get("type")
    if kind == "array":
        kind = "text"
    if kind not in ("text", "string", "integer", "number", "boolean"):
        if isinstance(example, bool):
            kind = "boolean"
        elif isinstance(example, int):
            kind = "integer"
        elif isinstance(example, float):
            kind = "number"
        else:
            kind = "text"
    if kind == "string":
        kind = "text"
    # The current OpenAPI has a few numeric query values documented by example
    # but emitted as strings. Preserve their intended numeric form for validation.
    numeric_names = {"id", "limit", "page", "offset", "hours", "days", "radius_nm",
                     "radius_km", "sinceHours", "min_altitude", "max_altitude",
                     "flight_id", "airframe_id", "before_id", "points", "norad", "hz"}
    if kind == "text" and name in numeric_names and example is not None:
        kind = "number" if isinstance(example, float) else "integer"
    if kind == "text" and name in {"lat", "lon", "xmin", "xmax", "ymin", "ymax"}:
        kind = "number"
    item = {"name": name, "label": _label(name), "type": kind,
            "required": bool(required), "location": location}
    help_text = description or schema.get("description")
    if help_text:
        item["help"] = str(help_text).strip()[:420]
    choices = schema.get("enum")
    if isinstance(choices, list) and choices:
        item["choices"] = choices
    if "default" in schema:
        item["default"] = schema["default"]
    for key in ("minimum", "maximum", "minLength", "maxLength", "pattern", "format"):
        if key in schema:
            item[{"minLength": "min_length", "maxLength": "max_length"}.get(key, key)] = schema[key]
    if location in ("query", "path"):
        item["max_length"] = min(item.get("max_length", 512), 512)
    elif body:
        item["max_length"] = min(item.get("max_length", 8192 if name == "text" else 512),
                                  8192 if name == "text" else 512)
        if kind == "text" and (item["max_length"] > 512 or name in {"text", "message"}):
            item["type"] = "textarea"
    if name == "limit":
        item["minimum"] = max(1, int(item.get("minimum", 1)))
        item["maximum"] = min(int(item.get("maximum", 500)), 500)
    elif name == "page":
        item["minimum"] = max(1, int(item.get("minimum", 1)))
        item["maximum"] = min(int(item.get("maximum", 500)), 500)
    if name in {"lat", "ymin", "ymax"}:
        item["minimum"], item["maximum"] = max(-90, item.get("minimum", -90)), min(90, item.get("maximum", 90))
    elif name in {"lon", "xmin", "xmax"}:
        item["minimum"], item["maximum"] = max(-180, item.get("minimum", -180)), min(180, item.get("maximum", 180))
    return item


def _operation(path, method, operation, components):
    tags = operation.get("tags") or ["Other"]
    category = str(tags[0])
    parameters = []
    # Path-level parameters are inherited by an operation in OpenAPI.
    path_params = operation.pop("_path_parameters", [])
    for parameter in [*path_params, *operation.get("parameters", [])]:
        if not isinstance(parameter, dict) or "$ref" in parameter:
            raise SystemExit(f"Unexpected parameter reference for {method} {path}.")
        parameters.append(_param(parameter["name"], parameter.get("in", "query"),
                                 parameter.get("required", False), parameter.get("schema", {}),
                                 parameter.get("description", "")))
    body_kind = None
    request_body = operation.get("requestBody")
    if request_body:
        body_schema = request_body.get("content", {}).get("application/json", {}).get("schema", {})
        body_schema = _resolve_schema(body_schema, components)
        properties = body_schema.get("properties")
        if body_schema.get("type") != "object" or not isinstance(properties, dict):
            raise SystemExit(f"Unsupported request body for {method} {path}.")
        body_kind = "json"
        required = set(body_schema.get("required") or [])
        for name, schema in properties.items():
            schema = _resolve_schema(schema, components)
            if schema.get("type") not in ("string", "integer", "number", "boolean"):
                raise SystemExit(f"Unsupported body field {name} for {method} {path}.")
            parameters.append(_param(name, "body", name in required, schema, body=True))
    slug = re.sub(r"[^a-z0-9]+", ".", path.casefold()).strip(".")
    slug = re.sub(r"\.+", ".", slug)
    key = f"api.{method.casefold()}.{slug}"
    summary = str(operation.get("summary") or operation.get("operationId") or path)
    description = str(operation.get("description") or summary)
    notes = {
        "Fixes and navaids": "Reference data only; Airframes says fixes and airways are not for navigation.",
        "Routes": "Great-circle routes are idealised reference lines, not filed or operational clearances.",
        "ATC": "Public facility and frequency directory only. Live feeds, transcripts, clearances and listening tokens are not included.",
        "ACARS": "The message text you enter is sent to Airframes for decoding. Avoid sending private or sensitive material.",
    }
    if path.endswith("/charts") or path == "/v1/airport-charts/sources":
        note = "Chart availability and licence terms depend on the listed source. This viewer does not download or republish chart assets."
    else:
        note = notes.get(category, "")
    return {"key": key, "category": category, "title": summary,
            "summary": description[:1200], "method": method.upper(), "path": path,
            "parameters": parameters, "body_kind": body_kind, "note": note,
            "operation_id": operation.get("operationId", "")}


def generate(schema_bytes, allowlist):
    try:
        import yaml
    except ImportError as error:
        raise SystemExit("PyYAML is needed only when regenerating the catalog. Use the command in the script header.") from error
    try:
        document = yaml.safe_load(schema_bytes)
    except Exception as error:
        raise SystemExit(f"Pinned OpenAPI schema could not be parsed: {error}") from error
    paths = document.get("paths", {})
    components = document.get("components", {}).get("schemas", {})
    output = []
    for entry in allowlist["routes"]:
        path, method = entry["path"], entry["method"].casefold()
        path_item = paths.get(path)
        operation = path_item.get(method) if isinstance(path_item, dict) else None
        if not isinstance(operation, dict):
            raise SystemExit(f"Allowlisted operation is missing from pinned schema: {method.upper()} {path}")
        operation = dict(operation)
        operation["_path_parameters"] = path_item.get("parameters", [])
        output.append(_operation(path, method, operation, components))
    output.sort(key=lambda item: (item["category"].casefold(), item["title"].casefold(), item["key"]))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", help="Use a local copy of the exact pinned schema; SHA-256 is still verified.")
    args = parser.parse_args()
    allowlist = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    source, source_hash = _schema_source(allowlist, args.schema)
    operations = generate(source, allowlist)
    lines = [
        '"""Generated by scripts/generate-airframes-catalog.py; do not hand-edit."""',
        f'SOURCE_URL = {allowlist["source"]!r}',
        f'SOURCE_COMMIT = {allowlist["source_commit"]!r}',
        f'SOURCE_SHA256 = {source_hash!r}',
        "GENERATED_OPERATIONS = " + pformat(operations, width=110, sort_dicts=True),
        "",
    ]
    OUTPUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"Generated {len(operations)} allowlisted read operations from {allowlist['source_commit']}.")
    print(f"SHA-256: {source_hash}")
    print(f"Output: {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
