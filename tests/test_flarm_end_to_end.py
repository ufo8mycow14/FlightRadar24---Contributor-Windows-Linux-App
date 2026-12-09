"""Offline FLARM waveform-to-track integration acceptance.

The packet fields and V6 key/encryption layout follow pinned SoftRF sources at
e25313547f49654e4c23336ac08a6865e78d784b.  This test synthesizes RF receive
samples only. It never uses a USB radio or transmits a signal.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from frw.flarm import FlarmService
from frw.flarm_legacy import decode_legacy
from frw.flarm_radio import AU_CAPTURE_SAMPLES, AU_SAMPLE_RATE_HZ, au_channel


ROOT = Path(__file__).resolve().parents[1]
HELPER = Path(os.environ.get(
    'FRW_FLARM_HELPER', ROOT / 'work' / 'runtime' / 'decoder' / 'flarm-iq.exe'))
PROVENANCE = HELPER.with_name('flarm-iq-provenance.json')

REFERENCE_COMMIT = 'e25313547f49654e4c23336ac08a6865e78d784b'
REFERENCE_EPOCH = 1_800_000_000
REFERENCE_CHANNEL = 17
REFERENCE_CENTER_HZ = 923_800_000
CAPTURE_START_US = REFERENCE_EPOCH * 1_000_000 + 405_000
STATION_LATITUDE = -34.9
STATION_LONGITUDE = 138.6
AIRCRAFT_LATITUDE = -34.856
AIRCRAFT_LONGITUDE = 138.6499968
AIRCRAFT_ALTITUDE_M = 965.0
AIRCRAFT_ADDRESS = 0xAAAAAB
SAMPLE_OFFSET = 320
PREAMBLE = bytes.fromhex('55')
SYNC = bytes.fromhex('55 99 A5 A9 55 66 65 96')
CRC_PREFIX = bytes.fromhex('31 FA B6')
SAMPLE_COUNT = AU_CAPTURE_SAMPLES
SAMPLE_RATE = AU_SAMPLE_RATE_HZ
CHIP_RATE = 100_000
FREQUENCY_DEVIATION_HZ = 50_000
REFERENCE_PAYLOAD = bytes.fromhex(
    'ab aa aa 20 3c 8f a2 ac 16 57 75 a5 b7 77 45 0d '
    '00 f0 2e e1 19 fc 66 73'
)
NO_TRACK_PAYLOAD = bytes.fromhex(
    'aa aa aa 20 ba d8 03 57 26 c4 f5 33 66 df 87 55 '
    'f5 bf fb f0 28 9b dd cc'
)


def _crc16_ccitt_false(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _bits_msb_first(data: bytes):
    for byte in data:
        for shift in range(7, -1, -1):
            yield (byte >> shift) & 1


def _manchester_chips(data: bytes) -> list[int]:
    chips = []
    for bit in _bits_msb_first(data):
        chips.extend((1, 0) if bit == 0 else (0, 1))
    return chips


def _synthesise_iq(payload: bytes, *, corrupt_crc: bool = False) -> bytes:
    """Make a clean 1 Msps, 100 kchip/s 2-FSK FLARM receive fixture."""
    crc = _crc16_ccitt_false(CRC_PREFIX + payload)
    crc_bytes = bytearray((crc >> 8, crc & 0xFF))
    if corrupt_crc:
        crc_bytes[-1] ^= 1

    prefix_chips = list(_bits_msb_first(PREAMBLE + SYNC))
    data_chips = _manchester_chips(payload + crc_bytes)
    chips = prefix_chips + data_chips
    samples_per_chip = SAMPLE_RATE // CHIP_RATE
    if SAMPLE_RATE % CHIP_RATE:
        raise AssertionError('Reference sample rate must be an integer number of samples per chip.')

    iq = bytearray(b'\x80\x80' * SAMPLE_COUNT)
    phase = 0.0
    samples_written = SAMPLE_OFFSET
    for chip in chips:
        frequency = FREQUENCY_DEVIATION_HZ if chip else -FREQUENCY_DEVIATION_HZ
        phase_step = 2.0 * math.pi * frequency / SAMPLE_RATE
        for _ in range(samples_per_chip):
            if samples_written >= SAMPLE_COUNT:
                raise AssertionError('Synthetic FLARM frame exceeds its capture window.')
            index = samples_written * 2
            iq[index] = max(0, min(255, round(127.5 + 90 * math.cos(phase))))
            iq[index + 1] = max(0, min(255, round(127.5 + 90 * math.sin(phase))))
            phase = (phase + phase_step) % (2.0 * math.pi)
            samples_written += 1
    return bytes(iq)


def _decode_replay_output(output: bytes):
    frame_size = struct.calcsize('<4sQIBBhB24s')
    captures = []
    offset = 0
    while offset < len(output):
        marker = output[offset:offset + 4]
        if marker == b'END1':
            if len(output) - offset != 12:
                raise AssertionError('Replay helper emitted a malformed END1 record.')
            return captures, struct.unpack_from('<Q', output, offset + 4)[0]
        if marker != b'FLR1' or len(output) - offset < frame_size:
            raise AssertionError('Replay helper emitted an invalid or truncated FLR1 record.')
        captures.append(struct.unpack_from('<4sQIBBhB24s', output, offset))
        offset += frame_size
    raise AssertionError('Replay helper did not emit its capture completion record.')


class FlarmWaveformAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HELPER.is_file() or not PROVENANCE.is_file():
            raise unittest.SkipTest('Build the Windows FLARM DSP helper to run offline IQ acceptance.')
        provenance = json.loads(PROVENANCE.read_text(encoding='utf-8'))
        if provenance.get('capture_mode') != 'demod-binary':
            raise unittest.SkipTest('The installed FLARM helper is the raw IQ capture build without DSP.')

    def replay(self, payload: bytes, *, corrupt_crc: bool = False):
        iq = _synthesise_iq(payload, corrupt_crc=corrupt_crc)
        with tempfile.TemporaryDirectory(prefix='frw-flarm-waveform-') as directory:
            iq_path = Path(directory) / 'reference-flarm.iq'
            iq_path.write_bytes(iq)
            command = [
                str(HELPER), '--replay-iq', str(iq_path), '--demod-binary',
                '--center-hz', str(REFERENCE_CENTER_HZ), '--sample-rate', str(SAMPLE_RATE),
                '--start-utc-us', str(CAPTURE_START_US),
            ]
            result = subprocess.run(command, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
        records, capture_start_us = _decode_replay_output(result.stdout)
        self.assertEqual(capture_start_us, CAPTURE_START_US)
        return records

    def test_reference_waveform_decodes_and_reaches_private_flarm_track_store(self):
        self.assertEqual(au_channel(REFERENCE_EPOCH, 0), REFERENCE_CHANNEL)
        payload = REFERENCE_PAYLOAD
        records = self.replay(payload)
        self.assertEqual(len(records), 1)

        magic, rx_us, center_hz, channel, slot, quality_x10, crc_status, raw_payload = records[0]
        self.assertEqual(magic, b'FLR1')
        self.assertTrue(rx_us // 1_000_000 == REFERENCE_EPOCH)
        self.assertEqual(center_hz, REFERENCE_CENTER_HZ)
        self.assertEqual(channel, REFERENCE_CHANNEL)
        self.assertEqual(slot, 0)
        self.assertEqual(crc_status, 1)
        self.assertEqual(raw_payload, payload)

        from datetime import datetime, timezone
        rx_utc = datetime.fromtimestamp(rx_us / 1_000_000, tz=timezone.utc)
        report = decode_legacy(
            raw_payload, rx_utc, STATION_LATITUDE, STATION_LONGITUDE,
            now=REFERENCE_EPOCH + 1,
        )
        self.assertIsNotNone(report)
        self.assertTrue(report['privacy_allowed'])
        self.assertEqual(report['identity'], f'{AIRCRAFT_ADDRESS:06X}')
        self.assertAlmostEqual(report['latitude'], AIRCRAFT_LATITUDE, delta=0.001)
        self.assertAlmostEqual(report['longitude'], AIRCRAFT_LONGITUDE, delta=0.001)
        self.assertAlmostEqual(report['gps_altitude_m'], AIRCRAFT_ALTITUDE_M, delta=1)
        self.assertEqual(report['ground_speed_kts'], 0)

        with tempfile.TemporaryDirectory(prefix='frw-flarm-service-') as directory:
            service = FlarmService(directory, clock=lambda: REFERENCE_EPOCH + 1, supported=True)
            service.configure({'enabled': True}, device_serial='reference-secondary', device_index=1)
            service.set_status('running', 'Synthetic reference receive.')
            self.assertTrue(service.ingest(report))
            snapshot = service.snapshot()
            self.assertEqual(snapshot['tracks_count'], 1)
            self.assertAlmostEqual(snapshot['tracks'][0]['latitude'], AIRCRAFT_LATITUDE, delta=0.001)
            self.assertAlmostEqual(snapshot['tracks'][0]['longitude'], AIRCRAFT_LONGITUDE, delta=0.001)

    def test_corrupt_crc_is_rejected_before_any_flarm_track_is_created(self):
        records = self.replay(REFERENCE_PAYLOAD, corrupt_crc=True)
        self.assertEqual(records, [])

    def test_no_track_reference_packet_is_received_but_never_shown(self):
        records = self.replay(NO_TRACK_PAYLOAD)
        self.assertEqual(len(records), 1)
        raw_payload = records[0][-1]
        from datetime import datetime, timezone
        report = decode_legacy(
            raw_payload, datetime.fromtimestamp(REFERENCE_EPOCH, tz=timezone.utc),
            STATION_LATITUDE, STATION_LONGITUDE, now=REFERENCE_EPOCH,
        )
        self.assertEqual(report['privacy_allowed'], False)
        with tempfile.TemporaryDirectory(prefix='frw-flarm-private-') as directory:
            service = FlarmService(directory, clock=lambda: REFERENCE_EPOCH, supported=True)
            service.configure({'enabled': True}, device_serial='reference-secondary', device_index=1)
            service.set_status('running', 'Synthetic privacy receive.')
            self.assertFalse(service.ingest(report))
            self.assertEqual(service.snapshot()['tracks_count'], 0)
            self.assertEqual(service.snapshot()['dropped_private'], 1)


if __name__ == '__main__':
    unittest.main()
