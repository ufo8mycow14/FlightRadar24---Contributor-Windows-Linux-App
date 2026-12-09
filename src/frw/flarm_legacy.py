"""Receive-only FLARM Legacy Air V6/V7 decode and privacy filtering.

Adapted from the receive path in SoftRF Protocol_Legacy (see
``docs/FLARM-INTEGRATION.md`` for the pinned source and attribution). This
module intentionally contains no packet encoder or radio transmitter.

SoftRF copyrights: Stanislaw Pusep, 2014-2015; Linar Yusupov, 2016-2026.
This adaptation is distributed under GPL-3.0-or-later.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
import struct
import time


SOFTRF_COMMIT = 'e25313547f49654e4c23336ac08a6865e78d784b'
PAYLOAD_SIZE = 24
_DELTA = 0x9E3779B9
_MASK32 = 0xFFFFFFFF
_V7_KEY4 = 0x956F6C77
_V7_KEY5 = (0xA5F9B21C, 0xAB3F9D12, 0xC6F34E34, 0xD72FA378)
_V6_TABLE = (0xE43276DF, 0xDCA83759, 0x9802B8AC, 0x4675A56B,
             0xFC78EA65, 0x804B90EA, 0xB76542CD, 0x329DFA32)
_V6_KEY2 = 0x045D9F3B
_V6_KEY3 = 0x87B562F4
_LON_DIV = (53, 53, 54, 54, 55, 55, 56, 56, 57, 57, 58, 58, 59, 59,
            60, 60, 61, 61, 62, 62, 63, 63, 64, 64, 65, 65, 67, 68,
            70, 71, 73, 74, 76, 77, 79, 80, 82, 83, 85, 86, 88, 89,
            91, 94, 98, 101, 105, 108, 112, 115, 119, 122, 126, 129,
            137, 144, 152, 159, 167, 174, 190, 205, 221, 236, 252,
            267, 299, 330, 362, 425, 489, 552, 616, 679, 743, 806, 806)


def _bits(payload: bytes, offset: int, width: int) -> int:
    return (int.from_bytes(payload, 'little') >> offset) & ((1 << width) - 1)


def _signed(value: int, width: int) -> int:
    sign = 1 << (width - 1)
    return value - (1 << width) if value & sign else value


def _trunc_div(numerator: int, denominator: int) -> int:
    quotient = abs(numerator) // denominator
    return -quotient if numerator < 0 else quotient


def _descale(value: int, mantissa_bits: int, exponent_bits: int) -> int:
    offset = 1 << mantissa_bits
    signbit = offset << exponent_bits
    negative = bool(value & signbit)
    value &= signbit - 1
    if value >= offset:
        exponent = value >> mantissa_bits
        value &= offset - 1
        value = ((value + offset) << exponent) - offset
    return -value if negative else value


def _btea_decrypt(words: list[int], key: tuple[int, ...]) -> None:
    """SoftRF's six-round XXTEA variant, mutating words in place."""
    count = len(words)
    if count <= 1:
        return
    rounds = 6
    total = (rounds * _DELTA) & _MASK32
    y = words[0]
    while rounds:
        e = (total >> 2) & 3
        for p in range(count - 1, 0, -1):
            z = words[p - 1]
            mix = ((((z >> 5) ^ (y << 2)) + ((y >> 3) ^ (z << 4))) ^
                   ((total ^ y) + (key[(p & 3) ^ e] ^ z))) & _MASK32
            words[p] = y = (words[p] - mix) & _MASK32
        z = words[count - 1]
        mix = ((((z >> 5) ^ (y << 2)) + ((y >> 3) ^ (z << 4))) ^
               ((total ^ y) + (key[e] ^ z))) & _MASK32
        words[0] = y = (words[0] - mix) & _MASK32
        total = (total - _DELTA) & _MASK32
        rounds -= 1


def _make_v7_key(words: list[int]) -> list[int]:
    raw = bytearray(struct.pack('<4I', *(word & _MASK32 for word in words)))
    x = raw[15]
    total = 0
    for _ in range(2):
        total = (total + _DELTA) & _MASK32
        for p in range(16):
            z = x & 0xFF
            y = raw[(p + 1) % 16]
            x = raw[p]
            x = (x + ((((z >> 5) ^ (y << 2)) + ((y >> 3) ^ (z << 4))) ^
                      (total ^ y))) & _MASK32
            raw[p] = x & 0xFF
    return list(struct.unpack('<4I', raw))


def _obscure(key: int, seed: int) -> int:
    m1 = (seed * (key ^ (key >> 16))) & _MASK32
    m2 = (seed * (m1 ^ (m1 >> 16))) & _MASK32
    return (m2 ^ (m2 >> 16)) & _MASK32


def _v6_key(timestamp: int, address: int) -> tuple[int, ...]:
    table_offset = 4 if ((timestamp >> 23) & 1) else 0
    intermediate = ((timestamp >> 6) ^ address) & _MASK32
    return tuple(_obscure(_V6_TABLE[table_offset + i] ^ intermediate,
                          _V6_KEY2) ^ _V6_KEY3 for i in range(4))


def _coordinates_v7(payload: bytes, reference_lat: float,
                    reference_lon: float) -> tuple[float, float]:
    # C++ truncates signed division toward zero (rather than Python floor).
    round_lat = _trunc_div(math.trunc(reference_lat * 1e7), 52)
    delta_lat = (_bits(payload, 88, 20) - round_lat) % 0x100000
    if delta_lat >= 0x080000:
        delta_lat -= 0x100000
    latitude = ((delta_lat + round_lat) * 52) / 1e7
    ilat = min(89, int(abs(latitude)))
    lon_div = 52 if ilat < 14 else _LON_DIV[ilat - 14]
    round_lon = _trunc_div(math.trunc(reference_lon * 1e7), lon_div)
    delta_lon = (_bits(payload, 108, 20) - round_lon) % 0x100000
    if delta_lon >= 0x080000:
        delta_lon -= 0x100000
    longitude = ((delta_lon + round_lon) * lon_div) / 1e7
    return latitude, longitude


def _coordinates_v6(payload: bytes, reference_lat: float,
                    reference_lon: float) -> tuple[float, float]:
    round_lat = math.trunc(reference_lat * 1e7) >> 7
    delta_lat = (_bits(payload, 64, 19) - round_lat) % 0x080000
    if delta_lat >= 0x040000:
        delta_lat -= 0x080000
    latitude = ((delta_lat + round_lat) << 7) / 1e7
    round_lon = math.trunc(reference_lon * 1e7) >> 7
    delta_lon = (_bits(payload, 96, 20) - round_lon) % 0x100000
    if delta_lon >= 0x080000:
        delta_lon -= 0x100000
    longitude = ((delta_lon + round_lon) << 7) / 1e7
    return latitude, longitude


def _rx_epoch(value) -> int | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return None
        return int(value.astimezone(timezone.utc).timestamp())
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    return int(value)


def _privacy_event(address: int, rx_epoch: int) -> dict:
    # The caller may use this only to purge an in-memory short-lived track.
    return {
        'source': 'flarm-local', 'identity': f'{address:06X}',
        'privacy_allowed': False, 'no_track': True, 'timestamp': rx_epoch,
    }


def _decode_v7(payload: bytes, rx_epoch: int, latitude: float, longitude: float,
               geoid_separation_m: float) -> dict | None:
    address = _bits(payload, 0, 24)
    address_type = _bits(payload, 28, 2)
    if address_type == 3:  # anonymous address type
        return _privacy_event(address, rx_epoch)
    if _bits(payload, 54, 1) or _bits(payload, 55, 1):  # stealth/no-track
        return _privacy_event(address, rx_epoch)

    decoded = None
    timestamp = None
    # The timestamp nibble is encrypted, so use the receiver UTC to select its
    # 16-second key bucket, then validate the decrypted nibble within ±1 second.
    for candidate in (rx_epoch, rx_epoch - 1, rx_epoch + 1):
        words = list(struct.unpack('<6I', payload))
        encrypted = words[2:]
        _btea_decrypt(encrypted, _V7_KEY5)
        words[2:] = encrypted
        key = _make_v7_key([words[0], words[1], candidate >> 4, _V7_KEY4])
        for index in range(4):
            words[index + 2] ^= key[index]
        candidate_payload = struct.pack('<6I', *words)
        if _bits(candidate_payload, 66, 4) == (candidate & 0xF):
            decoded = candidate_payload
            timestamp = candidate
            break
    if decoded is None or timestamp is None:
        return None

    # The received coordinate uses a 20-bit local grid around the receiver.
    lat, lon = _coordinates_v7(decoded, latitude, longitude)
    altitude = _descale(_bits(decoded, 75, 13), 12, 1) - 1000 - geoid_separation_m
    speed_mps = _descale(_bits(decoded, 137, 10), 8, 2) / 10.0
    vertical_mps = _descale(_bits(decoded, 147, 9), 6, 2) / 10.0
    course = _bits(decoded, 156, 10) / 2.0
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    if not (-1000 <= altitude <= 30000 and 0 <= speed_mps <= 400 and
            -150 <= vertical_mps <= 150 and 0 <= course < 360):
        return None
    return {
        'source': 'flarm-local', 'identity': f'{address:06X}',
        'privacy_allowed': True, 'no_track': False, 'timestamp': timestamp,
        'latitude': lat, 'longitude': lon, 'gps_altitude_m': altitude,
        'ground_speed_kts': speed_mps / 0.514444, 'track_deg': course,
        'vertical_speed_mps': vertical_mps,
        'aircraft_type': _bits(decoded, 70, 5),
    }


def _decode_v6(payload: bytes, rx_epoch: int, latitude: float, longitude: float,
               geoid_separation_m: float) -> dict | None:
    address = _bits(payload, 0, 24)
    address_type = _bits(payload, 28, 3)
    words = list(struct.unpack('<6I', payload))
    encrypted = words[1:]
    _btea_decrypt(encrypted, _v6_key(rx_epoch, (address << 8) & 0xFFFFFF))
    words[1:] = encrypted
    decoded = struct.pack('<6I', *words)
    if sum(byte.bit_count() for byte in decoded) & 1:
        return None
    stealth = bool(_bits(decoded, 45, 1))
    no_track = bool(_bits(decoded, 46, 1))
    if stealth or no_track or address_type == 3:
        return _privacy_event(address, rx_epoch)

    lat, lon = _coordinates_v6(decoded, latitude, longitude)
    altitude = _bits(decoded, 83, 13) - geoid_separation_m
    multiplier = _bits(decoded, 126, 2)
    north = [int.from_bytes(decoded[i:i + 1], 'little', signed=True)
             for i in range(16, 20)]
    east = [int.from_bytes(decoded[i:i + 1], 'little', signed=True)
            for i in range(20, 24)]
    north_avg = math.trunc(sum(north) / 4)
    east_avg = math.trunc(sum(east) / 4)
    speed4 = math.hypot(east_avg, north_avg) * (1 << multiplier)
    course = 0.0
    if speed4 > 0:
        angle = math.degrees(math.atan2(north_avg, east_avg))
        course = (90.0 - angle) if angle <= 90 else (450.0 - angle)
    vs10 = _signed(_bits(decoded, 32, 10), 10) << multiplier
    vertical_mps = vs10 / 10.0
    speed_mps = speed4 / 4.0
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    if not (-1000 <= altitude <= 30000 and 0 <= speed_mps <= 400 and
            -150 <= vertical_mps <= 150 and 0 <= course <= 360):
        return None
    return {
        'source': 'flarm-local', 'identity': f'{address:06X}',
        'privacy_allowed': True, 'no_track': False, 'timestamp': rx_epoch,
        'latitude': lat, 'longitude': lon, 'gps_altitude_m': altitude,
        'ground_speed_kts': speed_mps / 0.514444, 'track_deg': course,
        'vertical_speed_mps': vertical_mps,
        'aircraft_type': _bits(decoded, 60, 4),
    }


def decode_legacy(payload: bytes, rx_utc, station_lat: float, station_lon: float,
                  geoid_separation_m: float = 0, *, now: float | None = None) -> dict | None:
    """Decode one CRC-checked 24-byte legacy frame from the local RF receiver.

    ``payload`` must already have passed the published radio demodulation,
    whitening/Manchester and CRC stage. ``rx_utc`` is the actual receive time;
    V7 has a four-bit timestamp and is accepted only if it matches a nearby
    second. Receiver coordinates are required to unwrap the local position.

    Allowed reports are volatile local observations. For stealth/no-track (and
    anonymous-address) reports, a privacy event carries only the ephemeral
    protocol address and receive time so the caller can immediately purge an
    existing in-memory track. It must not be persisted, logged or displayed.
    Malformed, stale, unsupported or implausible reports return ``None``.
    """
    if not isinstance(payload, (bytes, bytearray, memoryview)) or len(payload) != PAYLOAD_SIZE:
        return None
    payload = bytes(payload)
    rx_epoch = _rx_epoch(rx_utc)
    if rx_epoch is None:
        return None
    current = time.time() if now is None else float(now)
    if not math.isfinite(current) or not current - 30 <= rx_epoch <= current + 3:
        return None
    try:
        station_lat = float(station_lat)
        station_lon = float(station_lon)
        geoid_separation_m = float(geoid_separation_m)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(station_lat) and -90 <= station_lat <= 90 and
            math.isfinite(station_lon) and -180 <= station_lon <= 180 and
            math.isfinite(geoid_separation_m) and -200 <= geoid_separation_m <= 200):
        return None
    packet_type = _bits(payload, 24, 4)
    try:
        if packet_type == 2:
            return _decode_v7(payload, rx_epoch, station_lat, station_lon,
                              geoid_separation_m)
        if packet_type == 0:
            return _decode_v6(payload, rx_epoch, station_lat, station_lon,
                              geoid_separation_m)
    except (OverflowError, ValueError, IndexError, struct.error):
        return None
    return None
