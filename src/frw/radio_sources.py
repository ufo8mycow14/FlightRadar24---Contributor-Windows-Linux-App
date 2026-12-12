"""Bounded, isolated ingestion for optional non-ADS-B radio sources.

The module deliberately stores each profile separately from the ADS-B aircraft
table. Decoder output is newline-delimited JSON with a protocol-specific
catalogue adapter. Source records can enrich a local aircraft only by an exact
ICAO address or a unique, exact callsign match.
"""
from __future__ import annotations

from collections import OrderedDict, deque
from collections.abc import Callable, Hashable, Iterable
from datetime import datetime, timezone
from functools import partial
from typing import TYPE_CHECKING, Any, IO, Protocol, TypeGuard
import copy
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import threading
import time
import uuid

if TYPE_CHECKING:
    from .ais_reports import AISReceiver as _AISReceiver

Record = dict[str, Any]
DeviceInventory = list[Record] | tuple[Record, ...] | Record


class SerialStream(Protocol):
    def read(self, size: int, /) -> bytes: ...
    def close(self) -> None: ...


class MessageNormalizer(Protocol):
    def __call__(self, protocol: str, value: Record, *, source_id: str) -> Record | None: ...


MAX_PROFILES = 8
MAX_LINE_BYTES = 64 * 1024
MAX_DATAGRAM_BYTES = 65_535
MAX_MESSAGES = 100
MAX_IDENTITIES = 5000
IDENTITY_TTL = 30 * 60
PROTOCOLS = frozenset((
    "acars", "vdl2", "hfdl", "aero", "aero_c", "std_c", "iridium", "ais",
    "adsb", "uat", "sarsat", "dsc", "navtex", "sonde", "ads_l", "atcs",
    "aprs", "pocsag", "eot", "flex", "vdes", "time", "dme", "meshtastic",
    "meshcore", "vor", "ils", "inmarsat_acars", "inmarsat_adsc", "satdump",
))
TRANSPORTS = frozenset(("decoder", "tcp", "udp", "serial", "tcp-listen"))
_SHARE_FIELDS = ("protocol", "station_id", "received_at", "icao", "mmsi",
                 "callsign", "registration", "name", "latitude", "longitude",
                 "altitude_ft", "speed", "track", "message_type", "frequency")
_PUBLIC_FIELDS = _SHARE_FIELDS + ("id", "profile_id", "flight", "source",
                                  "flight_number", "registration", "type", "route",
                                  "origin", "destination", "text", "direction",
                                  "aircraft_id", "position", "timestamp",
                                  "raw_message_text")
_SHARE_PROTOCOLS = frozenset(("acars", "vdl2", "hfdl", "aero", "aero_c",
                              "iridium", "ais"))
_FORBIDDEN_MARKERS = frozenset(("credential", "password", "passwd", "secret", "token",
                                "authorization", "api_key", "apikey", "voice", "audio",
                                "pcm", "debug", "playback", "recorded", "synthetic", "practice"))
_DEVICE_KEY = re.compile(r"rtl:[0-9a-f]{64}\Z")
_STATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")


class RadioSourceError(ValueError):
    """A profile could not be accepted or started safely."""


def _device_keys(value: object) -> set[str]:
    values: Iterable[object]
    if isinstance(value, dict):
        values = (value.get("index"), value.get("serial"), value.get("key"))
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = value
    else:
        values = (value,)
    return {str(item).strip().casefold() for item in values
            if item is not None and str(item).strip()}


def _reserved_device_keys(values: Iterable[object]) -> set[str]:
    result: set[str] = set()
    for value in values:
        result.update(_device_keys(value))
    return result


def _non_live_payload(payload: object) -> bool:
    """Reject sensitive or non-live material before display or sharing."""
    source = payload.get("source") if isinstance(payload, dict) else None
    if isinstance(source, dict):
        sdr = source.get("sdr")
        if isinstance(sdr, dict) and str(sdr.get("driver", "")).casefold() in {
                "file", "iq-file", "playback", "recording"}:
            return True
    def inspect(value: object, depth: int = 0) -> bool:
        if depth > 12:
            return True
        if isinstance(value, dict):
            for key, item in value.items():
                normalized = re.sub(r"[^a-z0-9]+", "_", str(key).casefold()).strip("_")
                if any(marker in normalized for marker in _FORBIDDEN_MARKERS):
                    return True
                if inspect(item, depth + 1):
                    return True
        elif isinstance(value, (list, tuple)):
            return any(inspect(item, depth + 1) for item in value)
        elif isinstance(value, str) and value.strip().casefold() in {
                "playback", "recorded", "iq-file", "practice", "synthetic",
                "fr24-api", "remote-api", "provider"}:
            return True
        return False
    return inspect(payload)


def _number(value: object, low: float, high: float) -> TypeGuard[int | float]:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and low <= value <= high and math.isfinite(value))


def _host(value: object) -> str:
    if not isinstance(value, str) or not value or value.strip() != value or len(value) > 253:
        raise RadioSourceError("Enter a valid source host.")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        if any(not re.fullmatch(r"(?i)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", part)
               for part in value.split(".")):
            raise RadioSourceError("Enter a valid source host.")
    return value


class _LineFramer:
    """Bounded newline framing that drops an oversized record through its delimiter."""

    def __init__(self, consume: Callable[[bytes], None], reject: Callable[[], None]) -> None:
        self.consume = consume
        self.reject = reject
        self.buffer = bytearray()
        self.discarding = False

    def feed(self, data: bytes) -> None:
        remaining = data
        while remaining:
            part, delimiter, remaining = remaining.partition(b"\n")
            if self.discarding:
                if delimiter:
                    self.discarding = False
                continue
            if len(self.buffer) + len(part) > MAX_LINE_BYTES:
                self.buffer.clear()
                self.reject()
                self.discarding = not bool(delimiter)
                continue
            self.buffer.extend(part)
            if delimiter:
                self.consume(bytes(self.buffer).rstrip(b"\r"))
                self.buffer.clear()

    def finish_datagram(self) -> None:
        if self.discarding:
            return
        if len(self.buffer) > MAX_LINE_BYTES:
            self.reject()
        elif self.buffer:
            self.consume(bytes(self.buffer).rstrip(b"\r"))
        self.buffer.clear()
        self.discarding = False


def validate_profile(value: object) -> Record:
    """Validate and normalize one portable, credential-free source profile."""
    if not isinstance(value, dict):
        raise RadioSourceError("A radio source profile must be an object.")
    allowed = {"id", "name", "protocol", "source", "decoder_id", "device_index", "device_key",
               "host", "port", "station_id", "enabled", "share", "frequency_hz",
               "sample_rate", "gain", "channels", "serial_port", "baud_rate", "ais_gps"}
    if set(value) - allowed:
        raise RadioSourceError("A radio source profile contains an unknown setting.")
    profile_id = value.get("id") or uuid.uuid4().hex
    if not isinstance(profile_id, str) or not re.fullmatch(r"[A-Fa-f0-9-]{8,64}", profile_id):
        raise RadioSourceError("Use a valid radio source profile identifier.")
    name = value.get("name", "Radio source")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 64:
        raise RadioSourceError("Enter a radio source name up to 64 characters.")
    protocol = value.get("protocol")
    if protocol not in PROTOCOLS:
        raise RadioSourceError("Choose a supported radio source protocol.")
    source = value.get("source", "decoder")
    if source not in TRANSPORTS:
        raise RadioSourceError("Choose a supported radio source input.")
    decoder_id = value.get("decoder_id")
    if source == "decoder":
        if not isinstance(decoder_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", decoder_id):
            raise RadioSourceError("Choose a decoder from the installed decoder catalogue.")
    elif decoder_id is not None:
        raise RadioSourceError("Network input profiles do not accept a decoder identifier.")
    device_index = value.get("device_index")
    device_key = value.get("device_key")
    if source == "decoder" and device_index is not None:
        if ((type(device_index) is not int or not 0 <= device_index <= 255)
                and (not isinstance(device_index, str)
                     or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", device_index))):
            raise RadioSourceError("Choose a valid USB device index.")
    elif device_index is not None:
        raise RadioSourceError("Only a managed local decoder can claim a USB device.")
    if device_key is not None and (source != "decoder" or not isinstance(device_key, str)
                                   or not _DEVICE_KEY.fullmatch(device_key)):
        raise RadioSourceError("Choose a stable RTL device key from the current USB inventory.")
    serial_port = value.get("serial_port", "")
    ais_serial = source == 'serial' and protocol == 'ais'
    if type(value.get('ais_gps', False)) is not bool or (value.get('ais_gps') and not ais_serial):
        raise RadioSourceError('Optional GPS fixes require a serial AIS input.')
    baud_rate = value.get("baud_rate", 38400 if ais_serial else 115200)
    if source == "serial":
        if (not isinstance(serial_port, str) or not serial_port.strip()
                or len(serial_port) > 240 or "\0" in serial_port
                or any(ord(char) < 32 for char in serial_port)):
            raise RadioSourceError("Enter a valid serial port such as COM3 or /dev/ttyUSB0.")
        linux_device = re.fullmatch(r"/dev/(?:tty|cu\.)[A-Za-z0-9_.-]{1,80}", serial_port)
        linux_stable_link = re.fullmatch(
            r"/dev/serial/by-(?:id|path)/[A-Za-z0-9_.:+-]{1,200}", serial_port)
        if not (re.fullmatch(r"(?i)COM[1-9][0-9]{0,2}", serial_port.strip())
                or linux_device or linux_stable_link):
            raise RadioSourceError("Use a Windows COM port or local /dev serial path.")
        if type(baud_rate) is not int or baud_rate not in {
                1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200,
                230400, 460800, 921600}:
            raise RadioSourceError("Choose a supported serial baud rate.")
    elif serial_port or baud_rate != 115200:
        raise RadioSourceError("Serial settings are only valid for serial input profiles.")
    if source == "decoder" and device_index is None and device_key is None:
        raise RadioSourceError("Choose a USB device index, stable key or serial selector.")
    frequency_hz = value.get("frequency_hz")
    if frequency_hz is not None and (type(frequency_hz) is not int
                                     or frequency_hz != 0 and not 100_000 <= frequency_hz <= 2_000_000_000):
        raise RadioSourceError("Enter zero for the decoder default or a frequency from 100 kHz to 2 GHz.")
    sample_rate = value.get("sample_rate", 2_400_000)
    if type(sample_rate) is not int or not 48_000 <= sample_rate <= 100_000_000:
        raise RadioSourceError("Enter a sample rate from 48 kHz to 100 MHz.")
    gain = value.get("gain")
    if gain is not None and (isinstance(gain, bool) or not isinstance(gain, (int, float))
                             or not math.isfinite(gain) or not -10 <= gain <= 100):
        raise RadioSourceError("Enter receiver gain from -10 dB (automatic) to 100 dB.")
    channels = value.get("channels", [])
    if (not isinstance(channels, list) or len(channels) > 32
            or any(type(channel) is not int or not 100_000 <= channel <= 2_000_000_000
                   for channel in channels)):
        raise RadioSourceError("Choose up to 32 decoder channels from 100 kHz to 2 GHz.")
    host = value.get("host", "127.0.0.1")
    if source in ("tcp", "udp", "tcp-listen"):
        host = _host(host)
    elif host != "127.0.0.1":
        raise RadioSourceError("Managed decoder profiles do not accept a network host.")
    if source == "tcp" and protocol == "iridium" and "port" not in value:
        raise RadioSourceError("Enter the local TCP port used by the approved Iridium decoder feed.")
    port = value.get("port", 30005)
    if source == "serial" and port is None:
        port = 30005
    if type(port) is not int or not 1 <= port <= 65535:
        raise RadioSourceError("Enter a port from 1 to 65535.")
    station_id = value.get("station_id", "")
    if not isinstance(station_id, str) or len(station_id) > 64 or any(ord(c) < 32 for c in station_id):
        raise RadioSourceError("Enter a station identifier up to 64 characters.")
    for key in ("enabled", "share"):
        if type(value.get(key, False)) is not bool:
            raise RadioSourceError(f"{key.capitalize()} must be true or false.")
    return {"id": profile_id, "name": name.strip(), "protocol": protocol,
            "source": source, "decoder_id": decoder_id, "device_index": device_index,
            "device_key": device_key,
            "host": host, "port": port, "station_id": station_id.strip(),
            "serial_port": serial_port.strip() if source == "serial" else "",
            "baud_rate": baud_rate if source == "serial" else 115200,
            **({'ais_gps': True} if value.get('ais_gps') else {}),
            "enabled": value.get("enabled", False), "share": value.get("share", False),
            "frequency_hz": frequency_hz, "sample_rate": sample_rate,
            "gain": gain, "channels": list(channels)}


def normalize_record(protocol: str, payload: object, *, profile_id: str, station_id: str,
                     now: float | None = None) -> Record | None:
    """Return a bounded normalized display event or None for malformed input."""
    if protocol not in PROTOCOLS or not isinstance(payload, dict):
        return None
    outer = payload
    body = payload.get("body")
    if (isinstance(body, dict) and payload.get("mode") == "adsb"
            and body.get("type") == "mode_s" and protocol == "adsb"):
        payload = body
    elif (isinstance(body, dict) and payload.get("mode") == "uat"
          and body.get("type") == "uat" and protocol == "uat"):
        payload = body
    stamp = time.time() if now is None else now
    aliases = {
        "icao": ("icao", "icao24", "hex"),
        "mmsi": ("mmsi", "user_id", "userid"),
        "callsign": ("callsign", "flight", "flight_id"),
        "registration": ("registration", "reg", "tail"),
        "name": ("name", "vessel_name", "ship_name"),
        "latitude": ("latitude", "lat"),
        "longitude": ("longitude", "lon", "lng"),
        "altitude_ft": ("altitude_ft", "altitude", "alt_ft"),
        "speed": ("speed", "groundspeed", "sog"),
        "track": ("track", "heading", "cog"),
        "message_type": ("message_type", "type", "msg_type"),
        "flight": ("flight", "flight_id", "callsign"),
        "frequency": ("frequency", "freq", "frequency_khz"),
    }
    event: Record = {"id": uuid.uuid4().hex, "profile_id": profile_id,
             "protocol": protocol, "station_id": station_id, "received_at": stamp}
    if protocol in ("adsb", "uat") and outer is not payload:
        frequency = outer.get("frequency_hz")
        if type(frequency) is int and 100_000 <= frequency <= 2_000_000_000:
            event["frequency_hz"] = frequency
        if protocol == "uat":
            address = next((payload.get(name) for name in ("address", "address24", "uat_address")
                            if payload.get(name) not in (None, "")), None)
            if isinstance(address, (str, int)) and re.fullmatch(r"[0-9A-Fa-f]{6}", str(address)):
                event["uat_address"] = str(address).upper()
            address_type = payload.get("address_type", payload.get("address_qualifier"))
            if isinstance(address_type, (str, int)) and len(str(address_type)) <= 32:
                event["uat_address_type"] = str(address_type)
            # A 978 MHz UAT address is not automatically an ICAO 24-bit identity.
            event.pop("icao", None)
    if protocol == "ais" and isinstance(payload.get("vessels"), list):
        return None
    for target, names in aliases.items():
        value = next((payload[name] for name in names if payload.get(name) not in (None, "")), None)
        if target in ("icao", "mmsi"):
            if value is None:
                continue
            text = str(value).strip().upper()
            if target == "icao" and not re.fullmatch(r"[0-9A-F]{6}", text):
                continue
            if target == "mmsi" and not re.fullmatch(r"[0-9]{9}", text):
                continue
            event[target] = text
        elif target in ("latitude", "longitude", "altitude_ft", "speed", "track", "frequency"):
            limits = {"latitude": (-90, 90), "longitude": (-180, 180),
                      "altitude_ft": (-2000, 100000), "speed": (0, 10000),
                      "track": (0, 360), "frequency": (0, 1_000_000)}
            if value is None or isinstance(value, bool):
                continue
            try:
                numeric = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            low, high = limits[target]
            if _number(numeric, low, high):
                event[target] = numeric
        elif value is not None and isinstance(value, (str, int)):
            text = str(value).strip()
            if text and len(text) <= (48 if target == "message_type" else 64) and not any(ord(c) < 32 for c in text):
                event[target] = text
    if protocol == "uat":
        event.pop("icao", None)
    # Coordinates are meaningful only as a pair. Never present an invalid half-fix.
    if ("latitude" in event) != ("longitude" in event):
        event.pop("latitude", None)
        event.pop("longitude", None)
    # Keep a bounded native decoder record in the local event stream. This
    # allows protocol-specific detail views without turning it into aircraft
    # telemetry. Never include credentials or arbitrary nested objects.
    allowed_native = {}
    for key in ("message", "text", "raw", "body", "sentence", "nmea",
                "direction", "channel", "source", "station"):
        value = payload.get(key)
        if isinstance(value, str) and len(value) <= 4096 and not any(ord(c) == 0 for c in value):
            allowed_native[key] = value
    if allowed_native:
        event["decoder_data"] = allowed_native
    if protocol in ("adsb", "uat") and outer is not payload:
        decoded = {}
        for key in ("type", "df", "icao", "callsign", "address", "address24",
                    "address_type", "address_qualifier", "altitude", "altitude_ft",
                    "latitude", "longitude", "lat", "lon", "speed", "track", "heading"):
            value = payload.get(key)
            if isinstance(value, (str, int, float, bool)) and not (
                    isinstance(value, float) and not math.isfinite(value)):
                decoded[key] = value
        if decoded:
            event["decoder_data"] = decoded
        signal = outer.get("signal")
        if isinstance(signal, dict):
            metrics = {key: float(value) for key, value in signal.items()
                       if key in {"rssi_db", "snr_db", "noise_db"}
                       and _number(value, -200, 200)}
            if metrics:
                event["signal"] = metrics
    return event if len(event) > 5 or allowed_native else None


def _ais_batch(rows: list[dict[str, Any]], observed: float, timestamp: float) -> dict[str, Any] | None:
    messages = []
    for row in rows:
        sentences = row.get('raw_nmea', '').splitlines()
        if row.get('own_vessel') or not sentences or not all(line.startswith('!AIVDM,') for line in sentences):
            return None
        messages.append({'class': 'AIS', 'type': row['message_type'], 'mmsi': int(row['mmsi']),
                         'channel': row['channel'], 'rxuxtime': int(observed), 'nmea': sentences})
    return {'protocol': 'jsonaiscatcher', 'encodetime': datetime.fromtimestamp(timestamp, timezone.utc).strftime('%Y%m%d%H%M%S'),
            'receiver': {'description': 'OmniRadar'}, 'msgs': messages}


class RadioSources:
    """Persisted source profiles and bounded concurrent JSONL/network readers.

    decoder_resolver(profile) must return an argv list from a trusted installed
    decoder catalogue. No shell or command text from a profile is executed.
    """

    def __init__(self, directory: str | Path, *, bundle: str | Path | None = None,
                 share: Callable[[Record], object] | None = None,
                 sharing_enabled: Callable[[], bool] | None = None,
                 reserved_devices: Callable[[], Iterable[object]] | None = None,
                 device_inventory: Callable[[], DeviceInventory] | None = None,
                 device_key_supported: Callable[[], bool] | None = None,
                 decoder_catalog: Callable[[], list[Record]] | None = None,
                 decoder_resolver: Callable[[Record, Path | None], list[str]] | None = None,
                 socket_factory: Callable[[int, int], socket.socket] | None = None,
                 popen_factory: Callable[..., subprocess.Popen[bytes]] | None = None,
                 message_normalizer: MessageNormalizer | None = None,
                 ais_receiver: _AISReceiver | None = None,
                 serial_factory: Callable[[str, int], SerialStream] | None = None,
                 marine_output: Callable[[str, tuple[str, ...]], None] | None = None,
                 ship_alert: Callable[[Record], None] | None = None) -> None:
        self.path = Path(directory) / "radio-sources.sqlite3"
        self.share = share
        self.sharing_enabled = sharing_enabled or (lambda: False)
        self.bundle = Path(bundle) if bundle else None
        self.reserved_devices = reserved_devices or (lambda: ())
        self.device_inventory = device_inventory or (lambda: ())
        self.device_key_supported = device_key_supported or self._default_device_key_support
        self.decoder_catalog: Callable[[], list[dict[str, Any]]] = decoder_catalog or (lambda: [])
        self.decoder_resolver = decoder_resolver
        if message_normalizer is None:
            try:
                from .datalink_reports import normalize_decoder_message
                message_normalizer = normalize_decoder_message
            except ImportError:
                pass
        self.message_normalizer = message_normalizer
        if ais_receiver is None:
            try:
                from .ais_reports import AISReceiver
                ais_receiver = AISReceiver()
            except ImportError:
                pass
        self.ais_receiver = ais_receiver
        self.marine_output = marine_output
        self.ship_alert = ship_alert
        self.gps_fixes: dict[str, dict[str, Any]] = {}
        self.socket_factory = socket_factory or socket.socket
        self.serial_factory = serial_factory or self._open_serial
        self.popen_factory = popen_factory or subprocess.Popen
        self._lock = threading.RLock()
        self._lifecycle_lock = threading.RLock()
        self._profiles: dict[str, Record] = {}
        self._workers: dict[str, _ProfileWorker] = {}
        self._events: deque[dict[str, Any]] = deque(maxlen=MAX_MESSAGES)
        self._marine_events: deque[dict[str, Any]] = deque(maxlen=MAX_MESSAGES)
        self._identities: OrderedDict[str, Record] = OrderedDict()
        self._selection_revision = 0
        self._initialize()
        self._load()
    @staticmethod
    def _open_serial(port: str, baudrate: int) -> SerialStream:
        try:
            import serial
        except ImportError as error:
            raise RadioSourceError("Serial input requires the installed pyserial package.") from error
        stream: SerialStream = serial.Serial(port=port, baudrate=baudrate, timeout=0.5)
        return stream

    def _default_device_key_support(self) -> bool:
        try:
            from .radio_decoders import stable_backend_available
            return bool(stable_backend_available(self.bundle))
        except (ImportError, OSError, ValueError):
            return False

    def _initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("""CREATE TABLE IF NOT EXISTS radio_source_profiles(
                id TEXT PRIMARY KEY, body TEXT NOT NULL, updated REAL NOT NULL)""")
            connection.commit()
        finally:
            connection.close()

    def _load(self) -> None:
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            rows = connection.execute("SELECT body FROM radio_source_profiles ORDER BY updated,id").fetchall()
        finally:
            connection.close()
        profiles = [validate_profile(json.loads(row[0])) for row in rows]
        if len(profiles) > MAX_PROFILES:
            raise RadioSourceError("The saved radio source profile count exceeds the supported limit.")
        self._profiles = {item["id"]: item for item in profiles}

    def settings(self) -> Record:
        with self._lock:
            profiles = [copy.deepcopy(value) for value in self._profiles.values()]
        return {"profiles": profiles, "catalog": copy.deepcopy(self.decoder_catalog())}

    def configure(self, profiles: object) -> Record:
        with self._lifecycle_lock:
            return self._configure(profiles)
    def _configure(self, profiles: object) -> Record:
        if not isinstance(profiles, list) or len(profiles) > MAX_PROFILES:
            raise RadioSourceError(f"Configure no more than {MAX_PROFILES} radio source profiles.")
        normalized = [validate_profile(item) for item in profiles]
        ids = [item["id"] for item in normalized]
        if len(set(ids)) != len(ids):
            raise RadioSourceError("Radio source profile identifiers must be unique.")
        devices = [{"index": item["device_index"], "key": item["device_key"]}
                   for item in normalized
                   if item["enabled"] and item["source"] == "decoder"]
        device_keys = [_device_keys(device) for device in devices]
        if any(left.intersection(right) for index, left in enumerate(device_keys)
               for right in device_keys[index + 1:]):
            raise RadioSourceError("Each USB receiver can be assigned to only one active radio source.")
        udp_endpoints = [(item["host"], item["port"]) for item in normalized
                         if item["enabled"] and item["source"] == "udp"]
        if len({port for _host_name, port in udp_endpoints}) != len(udp_endpoints):
            raise RadioSourceError("Each UDP listener must use a unique port to avoid bind collisions.")
        tcp_listeners = [(item["host"], item["port"]) for item in normalized
                         if item["enabled"] and item["source"] == "tcp-listen"]
        if len(set(tcp_listeners)) != len(tcp_listeners):
            raise RadioSourceError("Each TCP listener must use a unique address and port to avoid bind collisions.")
        serial_ports = [item["serial_port"].casefold() for item in normalized
                        if item["enabled"] and item["source"] == "serial"]
        if len(set(serial_ports)) != len(serial_ports):
            raise RadioSourceError("Each serial port can be assigned to only one active radio source.")
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            with connection:
                connection.execute("DELETE FROM radio_source_profiles")
                connection.executemany(
                    "INSERT INTO radio_source_profiles(id,body,updated) VALUES(?,?,?)",
                    [(item["id"], json.dumps(item, separators=(",", ":"), allow_nan=False), time.time())
                     for item in normalized])
        finally:
            connection.close()
        with self._lock:
            self._profiles = {item["id"]: item for item in normalized}
        # Saving configuration does not change active radio processes.
        return self.settings()

    def claimed_devices(self) -> set[str | int]:
        with self._lock:
            workers = list(self._workers.values())
        return {value for worker in workers for value in worker.device_aliases
                if worker.claims_device}
    def claimed_indices(self) -> set[int]:
        with self._lock:
            workers = list(self._workers.values())
        return {int(index) for worker in workers if worker.device_reservation_active
                for index in [((worker.profile.get("_device_aliases") or {}).get("index"))]
                if isinstance(index, (int, str)) and str(index).isdigit()}
    @property
    def device_reservation_lock(self) -> threading.RLock:
        """Lock shared with receiver starts/scans while hardware claims change."""
        return self._lifecycle_lock
    def reserved_device_aliases(self) -> set[str | int]:
        """Return receiver aliases held from worker creation until stop/exit."""
        with self._lock:
            workers = list(self._workers.values())
        return {value for worker in workers for value in worker.device_aliases
                if worker.device_reservation_active}
    @property
    def running(self) -> bool:
        with self._lock:
            return any(worker.thread.is_alive() for worker in self._workers.values())
    @property
    def selection_revision(self) -> int:
        with self._lock:
            return self._selection_revision
    def _resolve_device(self, profile: Record, inventory: DeviceInventory | None = None,
                        stable_supported: bool | None = None) -> Record:
        rows = self.device_inventory() if inventory is None else inventory
        rows = rows or []
        selector = profile.get("device_index")
        selected_key = profile.get("device_key")
        if isinstance(rows, dict):
            rows = rows.get("devices", [])
        if selected_key and not (self.device_key_supported() if stable_supported is None else stable_supported):
            raise RadioSourceError(f"{profile['name']} stable USB selection is unavailable in this installed decoder package.")
        matches = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            index = row.get("index")
            serial = row.get("serial")
            key = row.get("device_key", row.get("key"))
            selector_match = ((type(selector) is int and str(index) == str(selector))
                    or (isinstance(selector, str) and selector.isdigit()
                        and str(index) == selector)
                    or (isinstance(selector, str) and selector.startswith("serial:")
                        and isinstance(serial, str)
                        and serial.casefold() == selector[7:].casefold()))
            if ((selected_key and key == selected_key)
                    or (not selected_key and selector_match)):
                matches.append((row, index, serial, key))
        if len(matches) != 1:
            raise RadioSourceError(f"{profile['name']} needs one unambiguous USB receiver from the current device inventory.")
        row, index, serial, key = matches[0]
        if selected_key and sum(
                1 for item in rows
                if isinstance(item, dict) and item.get("device_key") == selected_key) != 1:
            raise RadioSourceError(f"{profile['name']} stable USB device key is duplicated in the current inventory.")
        serial_key = serial.casefold() if isinstance(serial, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", serial) else ''
        serial_unique = bool(serial_key and sum(
            1 for item in rows if isinstance(item, dict)
            and isinstance(item.get("serial"), str)
            and item["serial"].casefold() == serial_key) == 1)
        if not selected_key and not serial_key:
            raise RadioSourceError(f"{profile['name']} needs a receiver with a stable USB serial number or device key.")
        if not selected_key and not serial_unique:
            raise RadioSourceError(f"{profile['name']} USB serial is ambiguous in the current device inventory.")
        resolved = copy.deepcopy(profile)
        resolved["device_index"] = index
        if serial_unique and not selected_key:
            resolved["device_serial"] = serial
        resolved["device_key"] = key if selected_key else None
        resolved["_device_aliases"] = {"index": index, "serial": serial if serial_unique else None,
                                        "key": key}
        return resolved

    def start(self) -> Record:
        with self._lifecycle_lock:
            return self._start()
    def _start(self) -> Record:
        with self._lock:
            if self._workers:
                return self.snapshot()
            profiles = [copy.deepcopy(item) for item in self._profiles.values() if item["enabled"]]
            if not profiles:
                raise RadioSourceError("Enable at least one radio source profile before starting.")
            reserved_keys = _reserved_device_keys(self.reserved_devices() or ())
            catalog = self.decoder_catalog() or []
            catalog_by_id = {(row.get("decoder_id", row.get("id")), row.get("protocol")): row
                             for row in catalog if isinstance(row, dict)}
            claimed_profile_keys: set[str] = set()
            managed = [profile for profile in profiles if profile["source"] == "decoder"]
            inventory = self.device_inventory() or [] if managed else []
            stable_supported = self.device_key_supported() if any(
                profile.get("device_key") for profile in managed) else False
            for profile_index, profile in enumerate(profiles):
                if profile["source"] == "decoder":
                    decoder = catalog_by_id.get((profile["decoder_id"], profile["protocol"]))
                    if (not decoder or decoder.get("enabled") is not True
                            or decoder.get("protocol") != profile["protocol"]):
                        raise RadioSourceError(f"{profile['name']} no longer matches an enabled decoder in the installed catalogue.")
                    profile = self._resolve_device(profile, inventory, stable_supported)
                    if profile["frequency_hz"] in (None, 0):
                        raise RadioSourceError(f"{profile['name']} needs a centre frequency before it can start.")
                    try:
                        global_sharing = bool(self.sharing_enabled())
                    except Exception:
                        global_sharing = False
                    if (profile["share"] and global_sharing
                            and decoder.get("airframes_feed") is True
                            and not _STATION_ID.fullmatch(profile["station_id"])):
                        raise RadioSourceError(f"{profile['name']} needs a valid station ID before sharing to Airframes.")
                elif profile["source"] == "serial":
                    serial_key = profile["serial_port"].casefold()
                    if serial_key in reserved_keys:
                        raise RadioSourceError(
                            f"{profile['name']} uses serial port {profile['serial_port']}, already assigned to the primary receiver.")
                index = profile["device_index"]
                if index is not None or profile.get("device_key") is not None:
                    device_keys = _device_keys(profile.get("_device_aliases", index))
                    if device_keys.intersection(reserved_keys):
                        raise RadioSourceError(f"{profile['name']} uses receiver {index}, already assigned to ADS-B or FLARM.")
                    if device_keys.intersection(claimed_profile_keys):
                        raise RadioSourceError(f"{profile['name']} selects a USB receiver already assigned to another radio profile.")
                    claimed_profile_keys.update(device_keys)
                    profile["_device_alias_keys"] = device_keys
                profiles[profile_index] = profile
            self._workers = {item["id"]: _ProfileWorker(self, item) for item in profiles}
            workers = list(self._workers.values())
        for worker in workers:
            worker.start()
        return self.snapshot()

    def stop(self) -> Record:
        with self._lifecycle_lock:
            return self._stop()
    def _stop(self) -> Record:
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            worker.stop()
        with self._lock:
            remaining = {key: worker for key, worker in self._workers.items()
                         if worker.thread.is_alive() or worker.claims_device}
            self._workers = remaining
            if workers and not remaining:
                self._identities.clear()
                self.gps_fixes.clear()
                self._selection_revision += 1
        if remaining:
            raise RadioSourceError("One or more radio source workers are still shutting down; receiver claims remain reserved.")
        return self.snapshot()
    def refresh(self) -> Record:
        with self._lifecycle_lock:
            self._stop()
            return self._start()

    def snapshot(self, *, include_messages: bool = True) -> Record:
        with self._lock:
            workers = dict(self._workers)
            profiles = [worker.snapshot() if worker else self._profile_status(value)
                        for key, value in self._profiles.items()
                        for worker in (workers.get(key),)]
            result = {"running": bool(workers), "profiles": profiles}
            if include_messages:
                result["messages"] = [copy.deepcopy(value) for value in self._events]
            return result
    def marine_snapshot(self) -> list[Record]:
        with self._lock:
            return [copy.deepcopy(value) for value in self._marine_events]

    def shipping(self, selected: str = '') -> Record:
        now = time.time()
        with self._lock:
            profiles = [row for row in self.snapshot(include_messages=False)['profiles'] if row['protocol'] == 'ais']
            active = {row['id'] for row in profiles if row['connected']}
            rows = self.ais_receiver.tracks(now, selected=selected) if self.ais_receiver else []
            for row in rows:
                if row.get('position_source', row['source_id']) not in active:
                    row['position_current'] = False
                    for key in ('latitude', 'longitude', 'speed_over_ground_knots', 'course_over_ground_deg', 'heading_deg'):
                        row.pop(key, None)
            messages = [event for event in reversed(self._marine_events) if event.get('data_source') == 'AIS']
            fixes = [dict(fix) for key, fix in self.gps_fixes.items()
                     if key in active and 0 <= now - fix['received_at'] < 60]
            return {'profiles': profiles, 'tracks': rows, 'messages': copy.deepcopy(messages),
                    'fixes': fixes, 'received_at': now, 'active': len(active)}

    @staticmethod
    def _profile_status(profile: Record) -> Record:
        return {**copy.deepcopy(profile), "state": "stopped", "connected": False,
                "received": 0, "accepted": 0, "rejected": 0,
                "last_message_at": None, "error": ""}

    def matches(self, icao: str, callsign: str = "", registration: str = "") -> Record | None:
        """Return metadata only when one live source record matches unambiguously."""
        now = time.time()
        key = str(icao or "").strip().upper()
        call = str(callsign or "").strip().upper()
        reg = str(registration or "").strip().upper()
        with self._lock:
            self._purge_locked(now)
            call_candidates = [value for value in self._identities.values()
                               if call and (value.get("callsign") or "").upper() == call]
            reg_candidates = [value for value in self._identities.values()
                              if reg and (value.get("registration") or "").upper() == reg]
            call_addresses = {value.get("icao") for value in call_candidates if value.get("icao")}
            reg_addresses = {value.get("icao") for value in reg_candidates if value.get("icao")}
            if (key and (any(address != key for address in call_addresses | reg_addresses))) or (
                    not key and (len(call_addresses) > 1 or len(reg_addresses) > 1)):
                return None
            if key:
                candidates = [value for value in self._identities.values()
                              if value.get("icao") == key or (not value.get("icao") and (
                                  (call and (value.get("callsign") or "").upper() == call)
                                  or (reg and (value.get("registration") or "").upper() == reg)))]
            else:
                candidates = list({value["id"]: value
                                   for value in call_candidates + reg_candidates}.values())
            if not candidates:
                return None
            # If distinct registrations/types disagree across decoders, suppress the join.
            stable = ("icao", "registration", "type")
            for field in stable:
                values = {item.get(field) for item in candidates if item.get(field)}
                if len(values) > 1:
                    return None
            ordered = sorted(candidates, key=lambda item: item.get("received_at", 0), reverse=True)
            result = {}
            for field in (*stable, "flight", "flight_number", "route", "origin", "destination"):
                value = next((item.get(field) for item in ordered if item.get(field)), None)
                if value is not None:
                    result[field] = value
            if "flight" in result:
                result.setdefault("flight_number", result["flight"])
            result.update({"provider": "Radio source", "received_at": ordered[0]["received_at"]})
            return result or None
    def messages_for(self, icao: str, callsign: str = "", registration: str = "") -> list[Record]:
        """Return bounded, local decoder evidence attributable to one identity."""
        key = str(icao or "").strip().upper()
        call = str(callsign or "").strip().upper()
        reg = str(registration or "").strip().upper()
        now = time.time()
        with self._lock:
            self._purge_locked(now)
            cutoff = now - IDENTITY_TTL
            rows_for_call = [event for event in self._identities.values()
                             if call and (event.get("callsign") or "").upper() == call]
            addresses = {event.get("icao") for event in rows_for_call if event.get("icao")}
            call_conflict = ((key and any(address != key for address in addresses))
                             or (not key and len(addresses) > 1))
            if call_conflict:
                call = ""
            rows_for_reg = [event for event in self._identities.values()
                            if reg and (event.get("registration") or "").upper() == reg]
            reg_addresses = {event.get("icao") for event in rows_for_reg if event.get("icao")}
            reg_conflict = ((key and any(address != key for address in reg_addresses))
                            or (not key and len(reg_addresses) > 1))
            if reg_conflict:
                reg = ""
            rows = [event for event in self._events
                    if event.get("received_at", 0) >= cutoff
                    if (((event.get("icao") == key) if key else
                         (call and (event.get("callsign") or "").upper() == call))
                        or (key and not event.get("icao") and call
                            and (event.get("callsign") or "").upper() == call)
                        or (reg and (event.get("registration") or "").upper() == reg)
                        or (key and not event.get("icao") and reg
                            and (event.get("registration") or "").upper() == reg))
                    and (event.get("text") or event.get("decoder_data"))]
            return [copy.deepcopy(event) for event in rows[-20:]]

    def _accept(self, profile: Record, payload: object, *, stream: Hashable | None = None) -> bool:
        if not isinstance(payload, dict) or _non_live_payload(payload):
            return False
        timestamp = time.time()
        protocol = profile["protocol"]
        if protocol == "ais":
            if not self.ais_receiver:
                return False
            with self._lock:
                try:
                    options = {"stream": stream} if stream is not None else {}
                    rows = self.ais_receiver.feed_json(payload, source_id=profile["id"],
                                                       received_at=timestamp, **options)
                except (ValueError, TypeError):
                    return False
                if not rows:
                    return False
                self._marine_events.extend(copy.deepcopy(rows))
                self._selection_revision += 1
            observed = payload.get('rxuxtime', timestamp)
            if type(observed) not in (int, float) or not timestamp - 30 <= observed <= timestamp + 5:
                return True
            if self.ship_alert:
                for row in rows:
                    self.ship_alert(row)
            if profile['share'] and profile['station_id'] and profile['source'] != 'decoder':
                batch = _ais_batch(rows, observed, timestamp)
                if batch:
                    self._share_event(profile, None, timestamp, payload_override=batch)
            return True
        if protocol == "sonde":
            try:
                from .sonde_reports import normalize_sonde
                normalized = normalize_sonde(payload, source_id=profile["id"])
            except (ImportError, ValueError, TypeError):
                return False
            if not isinstance(normalized, dict):
                return False
            sonde = self._normalized_event(profile, normalized, timestamp)
            if not sonde:
                return False
            with self._lock:
                self._marine_events.append(sonde)
                self._selection_revision += 1
            self._share_event(profile, sonde, timestamp,
                              payload_override=sonde.get("decoder_data"))
            return True
        normalized = None
        if self.message_normalizer and protocol not in ("adsb", "ais"):
            try:
                normalized = self.message_normalizer(protocol, payload, source_id=profile["id"])
            except (ValueError, TypeError):
                return False
        event = (self._normalized_event(profile, normalized, timestamp)
                 if isinstance(normalized, dict) else
                 normalize_record(protocol, payload, profile_id=profile["id"],
                                  station_id=profile["station_id"], now=timestamp))
        if event is None:
            return False
        share_payload = None
        if isinstance(normalized, dict):
            candidate = normalized.get("native_payload", normalized.get("decoder_payload"))
            if isinstance(candidate, dict):
                share_payload = copy.deepcopy(candidate)
        with self._lock:
            self._events.append(event)
            if protocol not in ("adsb", "uat", "ais", "sonde"):
                self._identities[event["id"]] = event
            self._selection_revision += 1
            self._purge_locked(event["received_at"])
        self._share_event(profile, event, timestamp, payload_override=share_payload)
        return True
    @staticmethod
    def _normalized_event(profile: Record, normalized: Record, timestamp: float) -> Record:
        event = {"id": uuid.uuid4().hex, "profile_id": profile["id"],
                 "protocol": profile["protocol"], "station_id": profile["station_id"],
                 "received_at": timestamp}
        for key in _PUBLIC_FIELDS:
            if key in normalized and key not in ("id", "profile_id", "station_id"):
                event[key] = normalized[key]
        decoder_payload = normalized.get("native_payload", normalized.get("decoder_payload"))
        if isinstance(decoder_payload, dict):
            event["decoder_data"] = copy.deepcopy(decoder_payload)
        return event
    def _share_event(self, profile: Record, event: Record | None, timestamp: float, *,
                     payload_override: Record | None = None) -> None:
        protocol = profile["protocol"]
        is_nmea = protocol == "ais" and isinstance(payload_override, dict) \
            and isinstance(payload_override.get("sentence"), str)
        if (profile["source"] == "decoder" or not profile["share"]
                or protocol not in _SHARE_PROTOCOLS | {"sonde"}
                or (not profile["station_id"] and not is_nmea) or not self.share):
            return
        try:
            if not self.sharing_enabled():
                return
        except Exception:
            return
        payload = payload_override
        if not isinstance(payload, dict) or not payload or _non_live_payload(payload):
            return
        try:
            envelope = {"protocol": protocol, "payload": copy.deepcopy(payload),
                        "station_id": profile["station_id"], "received_at": timestamp,
                        "origin": "local_live_decoder", "input_transport": profile["source"]}
            if protocol == "ais":
                envelope["transport"] = "nmea" if payload_override and "sentence" in payload_override else "http"
            self.share(envelope)
        except Exception:
            pass

    def _purge_locked(self, now: float) -> None:
        cutoff = now - IDENTITY_TTL
        changed = False
        for key, value in list(self._identities.items()):
            if value["received_at"] < cutoff:
                self._identities.pop(key, None)
                changed = True
        while len(self._identities) > MAX_IDENTITIES:
            self._identities.popitem(last=False)
            changed = True
        if changed:
            self._selection_revision += 1


class _ProfileWorker:
    def __init__(self, owner: RadioSources, profile: Record) -> None:
        self.owner, self.profile = owner, profile
        self._stream_id = object()
        self.device_keys = set(profile.get("_device_alias_keys", _device_keys(profile.get("device_index"))))
        aliases = profile.get("_device_aliases")
        self.device_aliases = tuple(value for value in aliases.values() if value is not None) if isinstance(aliases, dict) else ()
        if profile.get("source") == "serial":
            self.device_aliases += (profile["serial_port"],)
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name=f"radio-source-{profile['id'][:8]}", daemon=True)
        self.process: subprocess.Popen[bytes] | None = None
        self.connections: list[socket.socket | SerialStream] = []
        self.lock = threading.RLock()
        self.state = "starting"
        self.error = ""
        self.received = self.accepted = self.rejected = 0
        self.last_message_at: float | None = None
    @property
    def claims_device(self) -> bool:
        with self.lock:
            process = self.process
        if process is None:
            return False
        try:
            return process.poll() is None
        except Exception:
            return False
    @property
    def device_reservation_active(self) -> bool:
        with self.lock:
            state_active = self.state in {"starting", "receiving", "reconnecting", "stopping"}
        return state_active or self.claims_device

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        with self.lock:
            process = self.process
            connections = list(self.connections)
        for connection in connections:
            shutdown = getattr(connection, "shutdown", None)
            if shutdown is not None:
                try:
                    shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            try:
                connection.close()
            except OSError:
                pass
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if process and process.stdout:
            try:
                process.stdout.close()
            except OSError:
                pass
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout=6)
        with self.lock:
            process = self.process
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout=2)
        with self.lock:
            self.state = "stopped" if not self.thread.is_alive() else "stopping"
            self.connections.clear()

    def snapshot(self) -> Record:
        with self.lock:
            profile = {key: copy.deepcopy(value) for key, value in self.profile.items()
                       if not key.startswith("_") and key != "device_serial"}
            return {**profile, "state": self.state,
                    "connected": self.state == "receiving", "received": self.received,
                    "accepted": self.accepted, "rejected": self.rejected,
                    "last_message_at": self.last_message_at, "error": self.error[:240]}

    def _run(self) -> None:
        try:
            if self.profile["source"] == "decoder":
                self._run_decoder()
            elif self.profile["source"] == "tcp":
                self._run_tcp_client()
            elif self.profile["source"] == "tcp-listen":
                self._run_tcp_listener()
            elif self.profile["source"] == "serial":
                self._run_serial()
            else:
                self._run_udp_listener()
        except Exception as error:
            with self.lock:
                self.error = str(error)[:240]
                self.state = "error"
        finally:
            with self.lock:
                if self.state != "error":
                    self.state = "stopped"

    def _run_decoder(self) -> None:
        resolver = self.owner.decoder_resolver
        if resolver is None:
            raise RadioSourceError("No installed decoder launcher is available for this source.")
        launch_profile = copy.deepcopy(self.profile)
        feed_allowed = bool(launch_profile["share"] and launch_profile["station_id"]
                            and self.owner.sharing_enabled()
                            and any(row.get("protocol") == launch_profile["protocol"]
                                    and row.get("airframes_feed") is True
                                    for row in self.owner.decoder_catalog() or []
                                    if isinstance(row, dict)))
        launch_profile["airframes_share_enabled"] = feed_allowed
        argv = resolver(launch_profile, self.owner.bundle)
        if (not isinstance(argv, (list, tuple)) or not argv
                or not all(isinstance(part, str) and part and "\\0" not in part for part in argv)):
            raise RadioSourceError("The decoder catalogue returned an invalid launch command.")
        options: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE,
                   "stderr": subprocess.DEVNULL, "shell": False}
        try:
            from .radio_decoders import decoder_environment, resolve_decoder
            if resolver is resolve_decoder:
                options["env"] = decoder_environment(launch_profile, self.owner.bundle)
        except ImportError:
            pass
        if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            options["creationflags"] = subprocess.CREATE_NO_WINDOW
        process = self.owner.popen_factory(list(argv), **options)
        with self.lock:
            self.process = process
            self.state = "receiving"
        try:
            if self.stop_event.is_set():
                return
            if process.stdout is None:
                raise RadioSourceError("The decoder did not provide a message stream.")
            self._read_lines(process.stdout)
            if not self.stop_event.is_set():
                code = process.poll()
                if code is None:
                    raise RadioSourceError("The decoder closed its message stream before exiting.")
                if code != 0:
                    raise RadioSourceError(f"The decoder exited with status {process.returncode}.")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            if process.stdout is not None:
                try:
                    process.stdout.close()
                except OSError:
                    pass

    def _run_tcp_client(self) -> None:
        while not self.stop_event.is_set():
            connection = None
            try:
                addresses = socket.getaddrinfo(self.profile["host"], self.profile["port"],
                                               type=socket.SOCK_STREAM)
                last_error = None
                for family, socktype, _proto, _canonname, address in addresses:
                    if self.stop_event.is_set():
                        break
                    candidate = self.owner.socket_factory(family, socktype)
                    candidate.settimeout(1)
                    try:
                        candidate.connect(address)
                        connection = candidate
                        break
                    except OSError as error:
                        last_error = error
                        candidate.close()
                if connection is None:
                    raise last_error or OSError("No usable address was found for the TCP source.")
                self._set_connection(connection)
                self._reset_stream_framing()
                self._read_socket(connection)
            except OSError as error:
                if not self.stop_event.is_set():
                    with self.lock:
                        self.error = str(error)[:240]
                        self.state = "reconnecting"
            finally:
                if connection is not None:
                    self._remove_connection(connection)
                    try:
                        connection.close()
                    except OSError:
                        pass
            self.stop_event.wait(2)

    def _run_tcp_listener(self) -> None:
        family = socket.AF_INET6 if ":" in self.profile["host"] else socket.AF_INET
        listener = self.owner.socket_factory(family, socket.SOCK_STREAM)
        try:
            listener.bind((self.profile["host"], self.profile["port"]))
            listener.listen(4)
            listener.settimeout(0.5)
            self._set_connection(listener, state="listening")
            while not self.stop_event.is_set():
                try:
                    connection, _address = listener.accept()
                except socket.timeout:
                    continue
                connection.settimeout(1)
                self._set_connection(connection)
                try:
                    self._reset_stream_framing()
                    try:
                        self._read_socket(connection)
                    except OSError as error:
                        with self.lock:
                            self.error = str(error)[:240]
                finally:
                    self._remove_connection(connection)
                    try:
                        connection.close()
                    except OSError:
                        pass
                with self.lock:
                    if not self.stop_event.is_set():
                        self.state = "listening"
        finally:
            self._remove_connection(listener)
            listener.close()

    def _run_serial(self) -> None:
        while not self.stop_event.is_set():
            stream = None
            try:
                stream = self.owner.serial_factory(
                    self.profile["serial_port"], self.profile["baud_rate"])
                self._set_connection(stream)
                self._reset_stream_framing()
                self._read_serial(stream)
            except Exception as error:
                if not self.stop_event.is_set():
                    with self.lock:
                        self.error = str(error)[:240]
                        self.state = "reconnecting"
            finally:
                if stream is not None:
                    self._remove_connection(stream)
                    try:
                        stream.close()
                    except Exception:
                        pass
            self.stop_event.wait(2)

    def _read_serial(self, stream: SerialStream) -> None:
        framer = _LineFramer(self._consume_line, self._rejected)
        while not self.stop_event.is_set():
            chunk = stream.read(4096)
            if not chunk:
                continue
            framer.feed(chunk)

    def _run_udp_listener(self) -> None:
        family = socket.AF_INET6 if ":" in self.profile["host"] else socket.AF_INET
        listener = self.owner.socket_factory(family, socket.SOCK_DGRAM)
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((self.profile["host"], self.profile["port"]))
            listener.settimeout(0.5)
            self._set_connection(listener)
            while not self.stop_event.is_set():
                try:
                    data, address = listener.recvfrom(MAX_DATAGRAM_BYTES + 1)
                except socket.timeout:
                    continue
                if len(data) > MAX_DATAGRAM_BYTES:
                    self._rejected()
                    continue
                framer = _LineFramer(partial(self._consume_line, sender=address), self._rejected)
                framer.feed(data)
                framer.finish_datagram()
        finally:
            self._remove_connection(listener)
            listener.close()

    def _set_connection(self, connection: socket.socket | SerialStream, *, state: str = "receiving") -> None:
        if state == 'receiving' and self.profile['protocol'] == 'ais':
            self._reset_ais()
        with self.lock:
            self.connections.append(connection)
            self.state = state
            self.error = ""

    def _remove_connection(self, connection: socket.socket | SerialStream) -> None:
        with self.lock:
            if connection in self.connections:
                self.connections.remove(connection)
            if not self.stop_event.is_set():
                self.state = "reconnecting"

    def _read_socket(self, connection: socket.socket) -> None:
        framer = _LineFramer(self._consume_line, self._rejected)
        while not self.stop_event.is_set():
            try:
                chunk = connection.recv(8192)
            except socket.timeout:
                continue
            if not chunk:
                return
            framer.feed(chunk)

    def _read_lines(self, stream: IO[bytes]) -> None:
        while not self.stop_event.is_set():
            line = stream.readline(MAX_LINE_BYTES + 3)
            if not line:
                return
            if len(line) >= MAX_LINE_BYTES + 3 and not line.endswith(b"\n"):
                while line and not line.endswith(b"\n"):
                    line = stream.readline(MAX_LINE_BYTES + 3)
                self._rejected()
                continue
            content = line.rstrip(b"\r\n")
            if len(content) > MAX_LINE_BYTES:
                self._rejected()
                continue
            self._consume_line(content)

    def _reset_ais(self) -> None:
        with self.owner._lock:
            self.owner.gps_fixes.pop(self.profile['id'], None)
            if self.owner.ais_receiver and hasattr(self.owner.ais_receiver, 'reset_source'):
                self.owner.ais_receiver.reset_source(self.profile['id'])

    def _reset_stream_framing(self) -> None:
        # Reopening the same port may connect a different receiver.
        self._stream_id = object()

    def _accept_nmea(self, text: str, sender: Hashable | None) -> bool:
        stamp = time.time()
        with self.owner._lock:
            receiver = self.owner.ais_receiver
            if receiver is None:
                return False
            result = receiver.ingest_sentence(
                text, self.profile["id"], stamp, stream=(self._stream_id, sender))
            if result is None:
                return False
            vessel, sentences = result
            if vessel is not None:
                self.owner._marine_events.append(copy.deepcopy(vessel))
                self.owner._selection_revision += 1
        if (self.owner.marine_output and vessel and not vessel.get('own_vessel') and
                self.profile['source'] == 'serial' and all(item.startswith('!AIVDM,') for item in sentences)):
            self.owner.marine_output(self.profile['id'], sentences)
        if vessel and not vessel.get('own_vessel'):
            if self.owner.ship_alert:
                self.owner.ship_alert(vessel)
            for sentence in sentences:
                if sentence.startswith('!AIVDM,'):
                    self.owner._share_event(self.profile, None, stamp,
                                            payload_override={"sentence": sentence})
        return True

    def _consume_line(self, line: bytes, *, sender: Hashable | None = None) -> None:
        if not line:
            return
        with self.lock:
            self.received += 1
            self.last_message_at = time.time()
            self.state = "receiving"
        if len(line) > MAX_LINE_BYTES:
            self._rejected()
            return
        try:
            text = line.decode("utf-8")
            if self.profile.get('ais_gps') and text.startswith('$GP'):
                from .ais_reports import gps_fix
                fix = gps_fix(text)
                accepted = fix is not None
                if fix:
                    with self.owner._lock:
                        self.owner.gps_fixes[self.profile['id']] = {**fix, 'received_at': time.time()}
            elif self.profile["protocol"] == "ais" and self.owner.ais_receiver and text.startswith("!"):
                accepted = self._accept_nmea(text, sender)
            else:
                payload = json.loads(text)
                accepted = self.owner._accept(self.profile, payload,
                                              stream=(self._stream_id, sender, "json"))
        except (UnicodeError, json.JSONDecodeError, ValueError, TypeError, RecursionError):
            self._rejected()
            return
        if accepted:
            with self.lock:
                self.accepted += 1
                self.error = ""
        else:
            self._rejected()

    def _rejected(self) -> None:
        with self.lock:
            self.rejected += 1

