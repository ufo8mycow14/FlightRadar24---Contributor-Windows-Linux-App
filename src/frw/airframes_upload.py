"""Bounded output for Airframes.io's documented per-mode ingest protocols."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import http.client
import json
import math
import queue
import socket
import threading
import time
from typing import Any


DEFAULT_HOST = "feed.airframes.io"
DEFAULT_QUEUE_CAPACITY = 512
SEND_TIMEOUT_SECONDS = 3.0
MAX_MESSAGE_BYTES = 65536
MAX_ACTIVE_ROUTES = 8


@dataclass(frozen=True)
class IngestRoute:
    protocol: str
    transport: str
    port: int
    station_field: str = ""


_ROUTES = {
    "acars": IngestRoute("acars", "udp-json", 5550, "station_id"),
    "vdl2_dump": IngestRoute("vdl2_dump", "udp-json", 5552, "vdl2.station"),
    "vdl2_dump_tcp": IngestRoute("vdl2_dump", "tcp-json-lines", 5553, "vdl2.station"),
    "vdl2_vdlm2": IngestRoute("vdl2_vdlm2", "udp-json", 5555, "station_id"),
    "hfdl": IngestRoute("hfdl", "tcp-json-lines", 5556, "hfdl.station"),
    "hfdl_udp": IngestRoute("hfdl", "udp-json", 5556, "hfdl.station"),
    "aero_l": IngestRoute("aero_l", "udp-json", 5571, "station"),
    "aero_c": IngestRoute("aero_c", "udp-json", 5561, "station"),
    "iridium": IngestRoute("iridium", "tcp-json-lines", 5590, "source.station_id"),
    "ais_json": IngestRoute("ais_json", "http-json", 5599, "stationid"),
    "ais_nmea": IngestRoute("ais_nmea", "udp-nmea", 5597),
    "radiosonde": IngestRoute("radiosonde", "udp-json", 5573, "station"),
}


def route_for(protocol: str, *, decoder: str = "", transport: str = "") -> IngestRoute:
    """Resolve a protocol to an official Airframes endpoint."""
    key = protocol.strip().casefold() if isinstance(protocol, str) else ""
    selected_decoder = decoder.strip().casefold() if isinstance(decoder, str) else ""
    transport = transport.casefold()
    if key == "vdl2":
        key = "vdl2_vdlm2" if selected_decoder == "vdlm2dec" else (
            "vdl2_dump_tcp" if transport in ("tcp", "tcp-json-lines") else "vdl2_dump"
        )
    elif key == "aero":
        key = "aero_c" if selected_decoder in ("c", "c-band", "aero_c") else "aero_l"
    elif key in ("aero-c", "aero_c"):
        key = "aero_c"
    elif key in ("sonde", "radiosondes", "radiosonde_auto_rx"):
        key = "radiosonde"
    elif key == "ais":
        key = "ais_nmea" if transport in ("udp", "udp-nmea", "nmea") else "ais_json"
    elif key == "hfdl" and transport in ("udp", "udp-json"):
        key = "hfdl_udp"
    elif key == "vdl2_dump" and transport in ("tcp", "tcp-json-lines"):
        key = "vdl2_dump_tcp"
    try:
        route = _ROUTES[key]
    except KeyError as error:
        raise ValueError(f"Airframes does not document a direct ingest for {protocol!r}.") from error
    if transport:
        aliases = {
            "udp": "udp-nmea" if key == "ais_nmea" else "udp-json",
            "tcp": "tcp-json-lines",
            "http": "http-json",
            "nmea": "udp-nmea",
        }
        requested = aliases.get(transport, transport)
        if requested != route.transport:
            raise ValueError(
                f"Airframes {route.protocol} accepts {route.transport} on port {route.port}."
            )
    return route


def _validate_host(host: str) -> str:
    if (not isinstance(host, str) or not host or host.strip() != host
            or any(character in host for character in "/?#@")):
        raise ValueError("Enter an Airframes hostname without a URL scheme or path.")
    return host


def _validate_station_id(station_id: str) -> str:
    if (not isinstance(station_id, str) or not station_id.strip()
            or len(station_id) > 128 or any(ord(character) < 32 for character in station_id)):
        raise ValueError("Enter a station ident with 1 to 128 printable characters.")
    return station_id.strip()


def _json_message(payload: object, route: IngestRoute, station_id: str) -> bytes:
    if isinstance(payload, bytes):
        if len(payload) > MAX_MESSAGE_BYTES:
            raise ValueError("Airframes message exceeds the 64 KB limit.")
        try:
            payload = payload.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("Airframes JSON messages must use UTF-8.") from error
    if isinstance(payload, str):
        if len(payload.encode("utf-8")) > MAX_MESSAGE_BYTES:
            raise ValueError("Airframes message exceeds the 64 KB limit.")
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as error:
            raise ValueError("Airframes JSON message is malformed.") from error
    if not isinstance(payload, (Mapping, list)):
        raise ValueError("Airframes decoder output must be a JSON object or batch.")
    forbidden = ("credential", "password", "passwd", "secret", "token", "authorization",
                 "api_key", "apikey", "voice", "audio", "pcm", "debug", "playback",
                 "recorded", "synthetic", "practice", "provider_data")

    def contains_forbidden(value: object, depth: int = 0) -> bool:
        if depth > 12:
            return True
        if isinstance(value, Mapping):
            for field, item in value.items():
                normalized = "".join(character for character in str(field).casefold()
                                     if character.isalnum())
                if any(marker.replace("_", "") in normalized for marker in forbidden):
                    return True
                if contains_forbidden(item, depth + 1):
                    return True
        elif isinstance(value, list):
            return any(contains_forbidden(item, depth + 1) for item in value)
        elif isinstance(value, str) and value.strip().casefold() in {
                "playback", "recorded", "iq-file", "practice", "synthetic",
                "fr24-api", "remote-api", "provider"}:
            return True
        return False

    if contains_forbidden(payload) or (isinstance(payload, Mapping) and any(
            key in payload for key in ("is_test", "is_synthetic", "is_playback"))):
        raise ValueError("Sensitive, synthetic, playback and provider-derived data cannot be shared.")
    if route.protocol == 'ais_json':
        if (not isinstance(payload, Mapping) or payload.get('protocol') != 'jsonaiscatcher'
                or not isinstance(payload.get('msgs'), list) or not payload['msgs']
                or not isinstance(payload.get('receiver'), Mapping)):
            raise ValueError('Airframes AIS HTTP ingest requires the AIS-catcher batch envelope.')
        for message in payload['msgs']:
            if not isinstance(message, Mapping) or message.get('own_vessel'):
                raise ValueError('Only received AIS reports can be shared.')
            if 'nmea' in message:
                sentences = message['nmea']
                if not isinstance(sentences, list) or not 1 <= len(sentences) <= 9:
                    raise ValueError('Invalid AIS sentence list.')
                for sentence in sentences:
                    _nmea_message(sentence)
    if isinstance(payload, Mapping):
        payload = dict(payload)
        station_field = route.station_field
        if route.protocol == "radiosonde" and payload.get("type") != "PAYLOAD_SUMMARY":
            station_field = "uploader_callsign"
        if station_field:
            parts = station_field.split(".")
            target = payload
            for part in parts[:-1]:
                nested = target.get(part)
                if not isinstance(nested, Mapping):
                    raise ValueError(f"Airframes payload is missing wrapper {part!r} for station attribution.")
                nested = dict(nested)
                target[part] = nested
                target = nested
            field = parts[-1]
            existing = target.get(field)
            if existing is not None and not isinstance(existing, str):
                raise ValueError(f"Airframes field {station_field} must be text.")
            target[field] = station_id
    try:
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ValueError("Airframes payload must contain finite JSON values.") from error
    if not encoded or len(encoded) > MAX_MESSAGE_BYTES:
        raise ValueError("Airframes message exceeds the 64 KB limit.")
    return encoded


def _nmea_message(payload: object) -> bytes:
    if isinstance(payload, Mapping):
        payload = payload.get("sentence")
    if isinstance(payload, str):
        try:
            payload = payload.encode("ascii")
        except UnicodeEncodeError as error:
            raise ValueError("AIS NMEA sentences must be ASCII.") from error
    if not isinstance(payload, bytes) or not 1 <= len(payload) <= 1024:
        raise ValueError("AIS NMEA sentence must be between 1 and 1024 bytes.")
    line = payload.strip(b"\r\n")
    if not line.startswith(b"!AIVDM,"):
        raise ValueError("Only received !AIVDM sentences can be shared.")
    if b"\r" in line or b"\n" in line or any(byte < 32 or byte > 126 for byte in line):
        raise ValueError("AIS NMEA sentence contains invalid characters.")
    try:
        body, checksum_text = line.rsplit(b"*", 1)
        if len(checksum_text) != 2:
            raise ValueError
        checksum = 0
        for character in body[1:]:
            checksum ^= character
        if checksum != int(checksum_text, 16):
            raise ValueError
    except (ValueError, TypeError) as error:
        raise ValueError("AIS NMEA sentence has an invalid checksum.") from error
    return line + b"\r\n"


def encode_payload(protocol: str, payload: object, *, station_id: str,
                   decoder: str = "", transport: str = "") -> tuple[IngestRoute, bytes]:
    """Validate one native decoder output and return its official route and wire bytes."""
    route = route_for(protocol, decoder=decoder, transport=transport)
    normalized_station = (
        "" if route.transport == "udp-nmea" and station_id == ""
        else _validate_station_id(station_id)
    )
    if route.transport == "udp-nmea":
        return route, _nmea_message(payload)
    return route, _json_message(payload, route, normalized_station)


class AirframesUploader:
    """One bounded, asynchronous sender for a documented Airframes ingest mode.

    The sender does not infer protocol data. It forwards the live decoder's
    native JSON record or validated AIS NMEA sentence using that mode's
    documented host, port and transport.
    """

    def __init__(
        self,
        protocol: str,
        *,
        station_id: str,
        host: str = DEFAULT_HOST,
        port: int | None = None,
        decoder: str = "",
        transport: str = "",
        queue_capacity: int = DEFAULT_QUEUE_CAPACITY,
        send_timeout: float = SEND_TIMEOUT_SECONDS,
    ):
        self.route = route_for(protocol, decoder=decoder, transport=transport)
        self.decoder = decoder
        self.transport = transport
        self.host = _validate_host(host)
        self.port = self.route.port if port is None else port
        if not isinstance(self.port, int) or isinstance(self.port, bool) or not 1 <= self.port <= 65535:
            raise ValueError("Airframes port must be between 1 and 65535.")
        self.station_id = (
            "" if self.route.transport == "udp-nmea" and station_id == ""
            else _validate_station_id(station_id)
        )
        if (not isinstance(queue_capacity, int) or isinstance(queue_capacity, bool)
                or not 1 <= queue_capacity <= 65536):
            raise ValueError("Airframes queue capacity must be between 1 and 65536.")
        if (not isinstance(send_timeout, (int, float)) or isinstance(send_timeout, bool)
                or not math.isfinite(send_timeout) or send_timeout <= 0):
            raise ValueError("Airframes timeout must be a positive finite number.")
        self.send_timeout = float(send_timeout)
        self._queue: queue.Queue[bytes] = queue.Queue(maxsize=queue_capacity)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._connection: socket.socket | http.client.HTTPConnection | None = None
        self._sent = 0
        self._errors = 0
        self._dropped = 0
        self._last_error = ""

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, name=f"airframes-{self.route.protocol}", daemon=True
            )
            self._thread.start()

    def submit(self, payload: object, *, origin: str) -> bool:
        if origin != "local_live_decoder":
            self._record_error("Airframes output accepts only live local decoder records.")
            return False
        try:
            _route, encoded = encode_payload(
                self.route.protocol, payload, station_id=self.station_id,
                decoder=self.decoder, transport=self.transport,
            )
        except (TypeError, ValueError) as error:
            self._record_error(str(error))
            return False
        if self._stop.is_set() or not self._thread or not self._thread.is_alive():
            self._record_error("Airframes uploader is not running.")
            return False
        try:
            self._queue.put_nowait(encoded)
        except queue.Full:
            with self._lock:
                self._dropped += 1
                self._last_error = "Airframes output queue is full."
            return False
        return True

    def status(self) -> dict[str, Any]:
        with self._lock:
            thread = self._thread
            return {
                "state": "running" if thread and thread.is_alive() and not self._stop.is_set() else "stopped",
                "protocol": self.route.protocol,
                "transport": self.route.transport,
                "host": self.host,
                "port": self.port,
                "station_id": self.station_id,
                "station_attribution": (
                    "public_ip" if self.route.transport == "udp-nmea" else
                    self.route.station_field or "decoder_payload"
                ),
                "queued": self._queue.qsize(),
                "sent": self._sent,
                "errors": self._errors,
                "dropped": self._dropped,
                "last_error": self._last_error,
            }

    def stop(self, timeout: float = SEND_TIMEOUT_SECONDS) -> None:
        self._stop.set()
        discarded = 0
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
            else:
                self._queue.task_done()
                discarded += 1
        if discarded:
            with self._lock:
                self._dropped += discarded
                self._last_error = "Queued Airframes records were discarded when sharing stopped."
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(max(0.0, timeout))
        if thread and not thread.is_alive():
            self._close_connection()

    def _record_error(self, message: str) -> None:
        with self._lock:
            self._errors += 1
            self._last_error = message[:300]

    def _close_connection(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass

    def _send(self, payload: bytes) -> None:
        if self.route.transport in ("udp-json", "udp-nmea"):
            addresses = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_DGRAM)
            family, socktype, proto, _canonical, address = addresses[0]
            with socket.socket(family, socktype, proto) as sender:
                sender.settimeout(self.send_timeout)
                sent = sender.sendto(payload, address)
            if sent != len(payload):
                raise OSError("Incomplete UDP datagram.")
            return
        if self.route.transport == "tcp-json-lines":
            connection = self._connection
            if connection is None:
                connection = socket.create_connection((self.host, self.port), timeout=self.send_timeout)
                connection.settimeout(self.send_timeout)
                self._connection = connection
            if isinstance(connection, http.client.HTTPConnection):
                raise OSError('Expected a TCP radio feed connection.')
            connection.sendall(payload + b"\n")
            return
        if self.route.transport == "http-json":
            connection = self._connection
            if connection is None:
                connection = http.client.HTTPConnection(self.host, self.port, timeout=self.send_timeout)
                self._connection = connection
            if isinstance(connection, socket.socket):
                raise OSError('Expected an HTTP radio feed connection.')
            connection.request("POST", "/", body=payload, headers={
                "Content-Type": "application/json",
                "Content-Length": str(len(payload)),
                "Connection": "keep-alive",
            })
            response = connection.getresponse()
            response.read(4096)
            if response.status not in (200, 201, 202, 204):
                raise OSError(f"Airframes HTTP ingest returned status {response.status}.")
            return
        raise OSError("Unsupported Airframes transport.")

    def _run(self) -> None:
        while not self._stop.is_set() or not self._queue.empty():
            try:
                payload = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self._send(payload)
                with self._lock:
                    self._sent += 1
                    self._last_error = ""
            except (OSError, TimeoutError, socket.timeout, http.client.HTTPException) as error:
                self._record_error(f"Airframes send failed: {error}")
                self._close_connection()
            finally:
                self._queue.task_done()
        self._close_connection()


class AirframesUpload:
    """Coordinate outbound sharing for multiple live radio source profiles."""

    def __init__(self, *, host: str = DEFAULT_HOST):
        self.host = _validate_host(host)
        self._lock = threading.RLock()
        self._uploaders: dict[tuple[str, str, str, str], AirframesUploader] = {}
        self._started = False
        self._errors = 0
        self._last_error = ""
        self._sent_total = 0
        self._errors_total = 0
        self._dropped_total = 0

    def start(self) -> None:
        with self._lock:
            self._started = True

    def stop(self) -> None:
        with self._lock:
            if not self._started and not self._uploaders:
                return
            self._started = False
            uploaders = tuple(self._uploaders.values())
            deadline = time.monotonic() + SEND_TIMEOUT_SECONDS + 0.25
            rows = []
            for uploader in uploaders:
                uploader.stop(timeout=max(0.0, deadline - time.monotonic()))
                rows.append(uploader.status())
            self._sent_total += sum(row["sent"] for row in rows)
            self._errors_total += sum(row["errors"] for row in rows)
            self._dropped_total += sum(row["dropped"] for row in rows)
            self._uploaders.clear()

    def submit(self, envelope: object) -> bool:
        if not isinstance(envelope, Mapping):
            return self._fail("Airframes share envelope must be an object.")
        protocol = envelope.get("protocol")
        payload = envelope.get("payload")
        station_id = envelope.get("station_id")
        origin = envelope.get("origin")
        decoder = envelope.get("decoder", "")
        transport = envelope.get("transport", "")
        if not isinstance(protocol, str) or not isinstance(station_id, str):
            return self._fail("Airframes share envelope needs protocol and station_id text fields.")
        if not isinstance(decoder, str) or not isinstance(transport, str):
            return self._fail("Airframes decoder and transport fields must be text.")
        if origin != "local_live_decoder":
            return self._fail("Airframes output accepts only live local decoder records.")
        if (not transport and protocol.strip().casefold() == "ais"
                and isinstance(payload, Mapping) and isinstance(payload.get("sentence"), str)):
            transport = "nmea"
        try:
            route = route_for(protocol, decoder=decoder, transport=transport)
            # Validate before creating a long-lived worker or adding to its queue.
            _wire_route, _encoded = encode_payload(
                protocol, payload, station_id=station_id, decoder=decoder, transport=transport,
            )
        except (TypeError, ValueError) as error:
            return self._fail(str(error))
        normalized_station = (
            "" if route.transport == "udp-nmea" and station_id == ""
            else _validate_station_id(station_id)
        )
        key = (route.protocol, normalized_station, decoder, route.transport)
        with self._lock:
            if not self._started:
                return self._fail("Airframes sharing is not running.")
            uploader = self._uploaders.get(key)
            if uploader is None:
                if len(self._uploaders) >= MAX_ACTIVE_ROUTES:
                    return self._fail("Airframes sharing supports at most eight active routes.")
                uploader = AirframesUploader(
                    route.protocol, station_id=key[1], host=self.host,
                    decoder=decoder, transport=transport,
                )
                self._uploaders[key] = uploader
                uploader.start()
            return uploader.submit(payload, origin=origin)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            uploaders = tuple(self._uploaders.values())
            started = self._started
            errors = self._errors
            last_error = self._last_error
        rows = [uploader.status() for uploader in uploaders]
        return {
            "state": "running" if started else "stopped",
            "host": self.host,
            "routes": rows,
            "queued": sum(row["queued"] for row in rows),
            "sent": self._sent_total + sum(row["sent"] for row in rows),
            "errors": errors + self._errors_total + sum(row["errors"] for row in rows),
            "dropped": self._dropped_total + sum(row["dropped"] for row in rows),
            "last_error": last_error or next(
                (row["last_error"] for row in reversed(rows) if row["last_error"]), ""
            ),
        }

    def _fail(self, message: str) -> bool:
        with self._lock:
            self._errors += 1
            self._last_error = message[:300]
        return False

