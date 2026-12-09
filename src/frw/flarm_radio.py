"""Australian FLARM frequency-hop scheduler and local helper transport.

The receiver is a passive, secondary RTL-SDR. It never opens a vendor network
connection; this module only schedules local captures and decodes local helper
records. FLARM observations must still pass the protocol privacy gate before
they are made visible.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import re
import struct
import subprocess
import threading
import time
from typing import Callable


AU_CHANNELS = 24
AU_FIRST_CHANNEL_HZ = 917_000_000
AU_CHANNEL_SPACING_HZ = 400_000
AU_SAMPLE_RATE_HZ = 1_000_000
AU_SLOT_STARTS = ((0, 0.405), (1, 0.805))
AU_CAPTURE_SAMPLES = 389_120  # exact 256-sample multiple (389.12 ms)
AU_CAPTURE_SECONDS = AU_CAPTURE_SAMPLES / AU_SAMPLE_RATE_HZ
AU_SLOT_LATE_TOLERANCE_SECONDS = 0.020

_REQUEST = struct.Struct('<II')
_FRAME = struct.Struct('<4sQIBBhB24s')
_CAPTURE_END = struct.Struct('<4sQ')
_FRAME_MAGIC = b'FLR1'
_CLOCK_STEP_TOLERANCE_US = 100_000
_DEVICE_KEY = re.compile(r'^rtl:[0-9a-f]{64}$')


def _u32(value: int) -> int:
    return value & 0xFFFFFFFF


def freq_hop_hash(value: int) -> int:
    """Return the OGN/FLARM public frequency-hop hash (uint32 arithmetic)."""
    value = _u32((_u32(value << 15)) + _u32(~value))
    value ^= value >> 12
    value = _u32(value + _u32(value << 2))
    value ^= value >> 4
    value = _u32(value * 2057)
    return _u32(value ^ (value >> 16))


def au_channel(unix_second: int, slot: int) -> int:
    """Get the Australian FLARM channel for a UTC second and slot (0 or 1)."""
    if isinstance(unix_second, bool) or not isinstance(unix_second, int) or unix_second < 0:
        raise ValueError('UTC second must be a non-negative integer.')
    if isinstance(slot, bool) or slot not in (0, 1):
        raise ValueError('FLARM slot must be 0 or 1.')
    return freq_hop_hash(_u32((unix_second << 1) + slot)) % AU_CHANNELS


def au_frequency_hz(unix_second: int, slot: int) -> int:
    return AU_FIRST_CHANNEL_HZ + AU_CHANNEL_SPACING_HZ * au_channel(unix_second, slot)


@dataclass(frozen=True)
class FlarmCapture:
    """One self-contained decoded local packet from the native receiver."""

    rx_utc: datetime
    center_hz: int
    channel: int
    slot: int
    quality_db: float | None
    crc_valid: bool
    raw_frame: bytes


@dataclass(frozen=True)
class CaptureRequest:
    unix_second: int
    slot: int
    start_utc: datetime
    center_hz: int
    complex_samples: int = AU_CAPTURE_SAMPLES

    @property
    def wire_bytes(self) -> bytes:
        return _REQUEST.pack(self.center_hz, self.complex_samples)


def parse_frame_record(record: bytes) -> FlarmCapture:
    """Parse exactly one FLR1 record; reject malformed helper output."""
    if len(record) != _FRAME.size:
        raise ValueError(f'FLARM helper record must be {_FRAME.size} bytes.')
    magic, rx_us, center_hz, channel, slot, quality_x10, crc_status, payload = _FRAME.unpack(record)
    if magic != _FRAME_MAGIC:
        raise ValueError('FLARM helper record has an invalid magic value.')
    if crc_status != 1:
        raise ValueError('FLARM helper emitted a frame without a valid CRC.')
    if not (0 <= channel < AU_CHANNELS) or slot not in (0, 1):
        raise ValueError('FLARM helper record has an invalid channel or slot.')
    if center_hz != AU_FIRST_CHANNEL_HZ + channel * AU_CHANNEL_SPACING_HZ:
        raise ValueError('FLARM helper record channel does not match its tuned frequency.')
    if rx_us <= 0:
        raise ValueError('FLARM helper record is missing its UTC timestamp.')
    quality = None if quality_x10 == 0x7FFF else quality_x10 / 10.0
    return FlarmCapture(
        rx_utc=datetime.fromtimestamp(rx_us / 1_000_000, tz=timezone.utc),
        center_hz=center_hz,
        channel=channel,
        slot=slot,
        quality_db=quality,
        crc_valid=True,
        raw_frame=payload,
    )


class UtcMonotonicGuard:
    """Detect system-clock jumps that would desynchronise frequency hopping."""

    def __init__(self, tolerance_us: int = _CLOCK_STEP_TOLERANCE_US):
        self._tolerance = tolerance_us
        self._previous: tuple[int, float] | None = None

    def observe(self, utc_us: int, monotonic_time: float | None = None) -> bool:
        """Return True when this sample follows a clock discontinuity."""
        monotonic_time = time.monotonic() if monotonic_time is None else monotonic_time
        prior = self._previous
        self._previous = (utc_us, monotonic_time)
        if prior is None:
            return False
        utc_delta = utc_us - prior[0]
        monotonic_delta_us = round((monotonic_time - prior[1]) * 1_000_000)
        return abs(utc_delta - monotonic_delta_us) > self._tolerance

    def reset(self) -> None:
        self._previous = None


class AustraliaFlarmScheduler:
    """Build the next receive window from UTC, without accumulating drift.

    OGN's public regional frequency-plan source uses 24 Australian channels,
    beginning at 917 MHz at 400 kHz spacing. FLARM slot 0 starts at UTC+405 ms
    and slot 1 at UTC+805 ms; each capture ends before the next slot.
    """

    def __init__(self, *, sample_rate_hz: int = AU_SAMPLE_RATE_HZ,
                 capture_seconds: float = AU_CAPTURE_SECONDS,
                 late_tolerance_seconds: float = AU_SLOT_LATE_TOLERANCE_SECONDS):
        if sample_rate_hz != AU_SAMPLE_RATE_HZ:
            raise ValueError('Australian FLARM RTL capture currently requires 1 Msps.')
        if not math.isfinite(capture_seconds) or not 0 < capture_seconds <= 0.5:
            raise ValueError('Capture duration must be greater than 0 and at most 0.5 seconds.')
        if not math.isfinite(late_tolerance_seconds) or late_tolerance_seconds < 0:
            raise ValueError('Late tolerance must be finite and non-negative.')
        samples = round(sample_rate_hz * capture_seconds)
        if samples <= 0 or samples > 524_288 or samples % 256:
            raise ValueError('Capture sample count must be a positive multiple of 256 up to 524288.')
        self.sample_rate_hz = sample_rate_hz
        self.capture_seconds = capture_seconds
        self.late_tolerance_seconds = late_tolerance_seconds
        self.complex_samples = samples

    def next_capture(self, now: datetime | float | None = None) -> CaptureRequest:
        """Return the next not-yet-missed slot request in UTC."""
        if now is None:
            now_seconds = time.time()
        elif isinstance(now, datetime):
            if now.tzinfo is None:
                raise ValueError('Scheduler datetime must include a timezone.')
            now_seconds = now.astimezone(timezone.utc).timestamp()
        else:
            now_seconds = float(now)
        if not math.isfinite(now_seconds) or now_seconds < 0:
            raise ValueError('Scheduler time must be a finite non-negative UTC timestamp.')

        base_second = math.floor(now_seconds)
        candidates = []
        for second in range(base_second, base_second + 3):
            for slot, offset in AU_SLOT_STARTS:
                start = second + offset
                delta = start - now_seconds
                if delta >= -self.late_tolerance_seconds:
                    candidates.append((start, second, slot))
        if not candidates:
            raise RuntimeError('Could not find the next Australian FLARM slot.')
        start, second, slot = min(candidates)
        if start < now_seconds:
            # A slightly late wake-up is safe only if enough of the active slot
            # remains for a complete packet and the configured capture window.
            if now_seconds + self.capture_seconds > second + (0.8 if slot == 0 else 1.2):
                return self.next_capture(now_seconds + self.late_tolerance_seconds + 1e-6)
            start = now_seconds
        return CaptureRequest(
            unix_second=second,
            slot=slot,
            start_utc=datetime.fromtimestamp(start, tz=timezone.utc),
            center_hz=au_frequency_hz(second, slot),
            complex_samples=self.complex_samples,
        )

    def request_at(self, unix_second: int, slot: int, start_utc: float | None = None) -> CaptureRequest:
        """Construct a deterministic request for a known UTC hop slot."""
        if (isinstance(slot, bool) or slot not in (0, 1) or isinstance(unix_second, bool)
                or not isinstance(unix_second, int) or unix_second < 0):
            raise ValueError('UTC second or Australian FLARM slot is invalid.')
        offset = AU_SLOT_STARTS[slot][1]
        scheduled = unix_second + offset if start_utc is None else float(start_utc)
        if not math.isfinite(scheduled) or scheduled < 0:
            raise ValueError('Capture start must be a finite UTC timestamp.')
        return CaptureRequest(
            unix_second=unix_second,
            slot=slot,
            start_utc=datetime.fromtimestamp(scheduled, tz=timezone.utc),
            center_hz=au_frequency_hz(unix_second, slot),
            complex_samples=self.complex_samples,
        )

    def wait_until(self, request: CaptureRequest, stop_event: threading.Event) -> bool:
        """Wait on a monotonic deadline; return False when stopped."""
        remaining = request.start_utc.timestamp() - time.time()
        if remaining <= 0:
            return not stop_event.is_set()
        return not stop_event.wait(remaining)


def read_exact(stream, length: int) -> bytes:
    """Read a bounded fixed-size helper record, tolerating short pipe reads."""
    if length < 0 or length > 4096:
        raise ValueError('Requested FLARM record size is outside the bounded range.')
    chunks = bytearray()
    while len(chunks) < length:
        piece = stream.read(length - len(chunks))
        if not piece:
            if not chunks:
                return b''
            raise EOFError('FLARM helper ended inside a packet record.')
        chunks.extend(piece)
    return bytes(chunks)


class FlarmIqSession:
    """Drive the native passive receiver and forward only validated FLR1 frames."""

    def __init__(self, executable: str, *, device_index: int, serial: str = '',
                 device_key: str, primary_index: int = -1,
                 primary_serial: str = '', primary_key: str = '',
                 scheduler: AustraliaFlarmScheduler | None = None,
                 on_frame: Callable[[FlarmCapture], None], on_status: Callable[[str, str], None] | None = None,
                 popen: Callable = subprocess.Popen):
        if device_index < 0 or primary_index == device_index:
            raise ValueError('Select a valid secondary RTL-SDR that differs from the primary receiver.')
        if not isinstance(device_key, str) or not _DEVICE_KEY.fullmatch(device_key):
            raise ValueError('Select a receiver with a valid stable USB device key.')
        if not isinstance(serial, str) or len(serial) > 255:
            raise ValueError('The selected USB serial number is invalid.')
        if not isinstance(primary_serial, str) or len(primary_serial) > 255:
            raise ValueError('The primary USB serial number is invalid.')
        if primary_key and not _DEVICE_KEY.fullmatch(primary_key):
            raise ValueError('The primary USB device key is invalid.')
        if primary_index >= 0 and primary_key == device_key:
            raise ValueError('The selected FLARM tuner matches the primary USB device.')
        if serial and primary_serial and serial == primary_serial:
            raise ValueError('The selected FLARM tuner serial matches the primary receiver.')
        self.executable = executable
        self.device_index = device_index
        self.serial = serial
        self.device_key = device_key
        self.primary_index = primary_index
        self.primary_serial = primary_serial
        self.primary_key = primary_key
        self.scheduler = scheduler or AustraliaFlarmScheduler()
        self.on_frame = on_frame
        self.on_status = on_status or (lambda _state, _message: None)
        self._popen = popen
        self._stop = threading.Event()
        self._process = None
        self._clock_guard = UtcMonotonicGuard()
        self._stderr_lock = threading.Lock()
        self._stderr_tail: list[str] = []
        self._first_capture_valid = False

    def _drain_stderr(self, stream):
        if stream is None:
            return
        while True:
            line = stream.readline()
            if not line:
                return
            if isinstance(line, bytes):
                line = line.decode('utf-8', errors='replace')
            with self._stderr_lock:
                self._stderr_tail.append(line.rstrip()[:500])
                del self._stderr_tail[:-32]

    def _helper_error(self, base):
        with self._stderr_lock:
            detail = '\n'.join(self._stderr_tail[-8:])
        return f'{base}\n{detail}' if detail else base

    def stop(self):
        self._stop.set()
        process = self._process
        if process and process.stdin:
            try:
                process.stdin.close()
            except OSError:
                pass
        # A native synchronous USB read can block on stdout until the current
        # dwell ends. Terminating the dedicated helper unblocks shutdown safely.
        if process and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def run(self):
        """Run until stopped or a framing/tuner error occurs; errors are explicit."""
        argv = [
            self.executable, '--device-index', str(self.device_index),
            '--device-key', self.device_key, '--primary-index', str(self.primary_index),
            '--sample-rate', str(self.scheduler.sample_rate_hz), '--demod-binary',
        ]
        if self.serial:
            argv.extend(['--serial', self.serial])
        if self.primary_serial:
            argv.extend(['--primary-serial', self.primary_serial])
        if self.primary_key:
            argv.extend(['--primary-key', self.primary_key])
        process = self._popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, bufsize=0,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self._process = process
        stderr_thread = threading.Thread(target=self._drain_stderr, args=(process.stderr,), daemon=True)
        stderr_thread.start()
        self.on_status('starting', 'Starting the secondary FLARM receiver.')
        try:
            while not self._stop.is_set():
                if process.poll() is not None:
                    raise RuntimeError(f'FLARM receiver helper exited with status {process.returncode}.')
                request = self.scheduler.next_capture()
                if not self.scheduler.wait_until(request, self._stop):
                    break
                frames: list[FlarmCapture] = []
                request_wall_us = time.time_ns() // 1_000
                request_mono = time.monotonic()
                if process.stdin.write(request.wire_bytes) != len(request.wire_bytes):
                    raise BrokenPipeError('FLARM receiver helper did not accept a capture request.')
                process.stdin.flush()

                # One window produces zero or more fixed-size FLR1 records. The
                # C helper marks each capture boundary with a zero-length status
                # record so the Python loop can return to scheduling.
                while not self._stop.is_set():
                    header = read_exact(process.stdout, 4)
                    if not header:
                        raise EOFError('FLARM receiver helper closed its output stream.')
                    if header == b'END1':
                        end_record = header + read_exact(process.stdout, _CAPTURE_END.size - 4)
                        _, capture_start_us = _CAPTURE_END.unpack(end_record)
                        response_mono = time.monotonic()
                        expected_start_us = round(request.start_utc.timestamp() * 1_000_000)
                        late_by_us = abs(capture_start_us - expected_start_us)
                        # The helper captures after retuning. A time step or an
                        # unexpectedly late response means the selected hop may
                        # no longer match the transmitter's current slot.
                        if (late_by_us > max(100_000, round(self.scheduler.late_tolerance_seconds * 1_000_000))
                                or response_mono - request_mono < self.scheduler.capture_seconds * 0.75):
                            self._first_capture_valid = False
                            self.on_status('waiting', 'FLARM slot timing changed; resynchronising before the next capture.')
                            self._clock_guard.reset()
                            break
                        capture_mono = request_mono + (capture_start_us - request_wall_us) / 1_000_000
                        if self._clock_guard.observe(capture_start_us, capture_mono):
                            self._first_capture_valid = False
                            self.on_status('waiting', 'System clock changed; resynchronising FLARM channel hopping.')
                            self._clock_guard.reset()
                            break
                        if not self._first_capture_valid:
                            self._first_capture_valid = True
                            self.on_status('running', 'Secondary FLARM receiver is listening locally.')
                        for capture in frames:
                            self.on_frame(capture)
                        break
                    record = header + read_exact(process.stdout, _FRAME.size - 4)
                    capture = parse_frame_record(record)
                    if capture.center_hz != request.center_hz or capture.channel != au_channel(request.unix_second, request.slot):
                        raise ValueError('FLARM helper reported a frame on a different hop channel than requested.')
                    if capture.slot != request.slot:
                        raise ValueError('FLARM helper reported a frame outside the requested time slot.')
                    frames.append(capture)
                if self._stop.is_set():
                    break
        except Exception as exc:
            if not self._stop.is_set():
                self.on_status('error', self._helper_error(str(exc)))
            raise
        finally:
            self.stop()
            if process.poll() is None:
                try:
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2.0)
            stderr_thread.join(timeout=1.0)
            self._process = None
