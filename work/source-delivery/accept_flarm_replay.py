"""Generate an independent SoftRF-shaped synthetic IQ frame and replay it."""
from __future__ import annotations

import argparse
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import time


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for value in data:
        crc ^= value << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def logical_chips(data: bytes) -> list[int]:
    result = []
    for value in data:
        for bit in range(7, -1, -1):
            # SoftRF OGN Manchester map: 0 -> 10, 1 -> 01.
            result.extend((1, 0) if ((value >> bit) & 1) == 0 else (0, 1))
    return result


def make_iq() -> tuple[bytes, bytes]:
    # A valid local legacy payload, little-endian words as consumed by FLARM.
    payload = struct.pack('<6I', 0x22123456, 1 << 23, 0, 0, 0, 0)
    crc = crc16(b'\x31\xfa\xb6' + payload)
    # RF RadioLib transmits a standard alternating preamble and the supplied
    # Manchester-encoded 8-byte sync literally, then Manchester payload + CRC.
    chips = [int(c) for c in '01010101']
    chips.extend(logical_chips(bytes.fromhex('f531fab6')))
    sync_chips = logical_chips(bytes.fromhex('f531fab6'))
    assert bytes(sum((sync_chips[i + j] << (7 - j)) for j in range(8))
                 for i in range(0, len(sync_chips), 8)) == bytes.fromhex('5599a5a955666596')
    chips.extend(logical_chips(payload + crc.to_bytes(2, 'big')))

    # At 1 Msps and 100 kchip/s: 10 IQ samples/chip, +/-50 kHz GFSK tones.
    # Constant-envelope NR-FSK is a strong, deterministic ideal channel model.
    rate = 1_000_000
    step = 2 * math.pi * 50_000 / rate
    phase = 0.0
    iq = bytearray()
    for chip in chips:
        sign = 1 if chip else -1
        for _ in range(10):
            iq.append(max(0, min(255, round(127.5 + 60 * math.cos(phase)))))
            iq.append(max(0, min(255, round(127.5 + 60 * math.sin(phase)))))
            phase = (phase + sign * step) % (2 * math.pi)
    return bytes(iq), payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('helper', type=Path)
    parser.add_argument('--start-utc-us', type=int, default=1_800_000_000_405_000)
    args = parser.parse_args()
    iq, expected = make_iq()
    with tempfile.TemporaryDirectory(prefix='flarm-replay-') as temporary:
        path = Path(temporary) / 'softrf-legacy-iq.bin'
        path.write_bytes(iq)
        command = [str(args.helper), '--replay-iq', str(path), '--demod-binary',
                   '--center-hz', '917000000', '--sample-rate', '1000000',
                   '--start-utc-us', str(args.start_utc_us)]
        started = time.perf_counter()
        result = subprocess.run(command, capture_output=True, check=False)
        elapsed = time.perf_counter() - started
    if result.returncode != 0:
        raise SystemExit(result.stderr.decode('utf-8', 'replace'))
    output = result.stdout
    if len(output) != 57 or output[:4] != b'FLR1' or output[45:49] != b'END1':
        raise SystemExit(f'expected one FLR1 record plus END1; got {len(output)} output bytes')
    rx_us, center = struct.unpack_from('<QI', output, 4)
    channel, slot, quality, crc_ok = struct.unpack_from('<BBhB', output, 16)
    received = output[21:45]
    if received != expected or crc_ok != 1 or center != 917_000_000 or channel != 0:
        raise SystemExit('decoded record did not match the synthetic payload/CRC/channel')
    end_us = struct.unpack_from('<Q', output, 49)[0]
    if end_us != args.start_utc_us:
        raise SystemExit('END1 capture-start timestamp mismatch')
    print(f'PASS one decoded frame; payload={received.hex()} rx_utc_us={rx_us} '
          f'center_hz={center} channel={channel} slot={slot} quality_x10={quality} '
          f'elapsed_seconds={elapsed:.6f} iq_bytes={len(iq)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
