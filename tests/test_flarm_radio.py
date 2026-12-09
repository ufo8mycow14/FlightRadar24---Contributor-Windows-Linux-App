from datetime import datetime, timezone
import io
import struct
import unittest

from frw.flarm_radio import (
    AU_CAPTURE_SAMPLES,
    AU_FIRST_CHANNEL_HZ,
    AU_CHANNEL_SPACING_HZ,
    AU_CHANNELS,
    AU_SAMPLE_RATE_HZ,
    AustraliaFlarmScheduler,
    FlarmIqSession,
    UtcMonotonicGuard,
    au_channel,
    au_frequency_hz,
    freq_hop_hash,
    parse_frame_record,
    read_exact,
)


class FlarmHopTests(unittest.TestCase):
    def test_australian_band_and_channels_match_public_plan(self):
        self.assertEqual(au_frequency_hz(1_700_000_000, 0),
                         AU_FIRST_CHANNEL_HZ + AU_CHANNEL_SPACING_HZ * au_channel(1_700_000_000, 0))
        self.assertEqual(AU_CHANNELS, 24)
        self.assertEqual(AU_FIRST_CHANNEL_HZ, 917_000_000)
        self.assertEqual(AU_FIRST_CHANNEL_HZ + (AU_CHANNELS - 1) * AU_CHANNEL_SPACING_HZ,
                         926_200_000)

    def test_hash_uses_unsigned_32_bit_overflow(self):
        self.assertEqual(freq_hop_hash(0), 0xCAA3CAA3)
        self.assertEqual(freq_hop_hash(0xFFFFFFFF), 0xBD55FC18)
        channels = {au_channel(1_700_000_000, slot) for slot in (0, 1)}
        self.assertTrue(all(0 <= channel < AU_CHANNELS for channel in channels))

    def test_invalid_slot_is_rejected(self):
        for slot in (-1, 2, True):
            with self.subTest(slot=slot), self.assertRaises(ValueError):
                au_channel(1_700_000_000, slot)

    def test_next_capture_selects_slot_boundaries_and_valid_sample_count(self):
        scheduler = AustraliaFlarmScheduler()
        slot0 = scheduler.next_capture(1_700_000_000.100)
        self.assertEqual(slot0.unix_second, 1_700_000_000)
        self.assertEqual(slot0.slot, 0)
        self.assertAlmostEqual(slot0.start_utc.timestamp(), 1_700_000_000.405)
        self.assertEqual(slot0.center_hz, au_frequency_hz(slot0.unix_second, 0))
        self.assertEqual(slot0.complex_samples % 256, 0)
        self.assertLessEqual(slot0.complex_samples, 524_288)
        self.assertEqual(AU_SAMPLE_RATE_HZ, 1_000_000)

        slot1 = scheduler.next_capture(1_700_000_000.500)
        self.assertEqual(slot1.slot, 1)
        self.assertAlmostEqual(slot1.start_utc.timestamp(), 1_700_000_000.805)
        self.assertEqual(slot1.center_hz, au_frequency_hz(slot1.unix_second, 1))
        self.assertEqual(AU_CAPTURE_SAMPLES, slot1.complex_samples)

    def test_late_slot_skips_to_next_valid_hop(self):
        scheduler = AustraliaFlarmScheduler()
        request = scheduler.next_capture(1_700_000_000.430)
        self.assertEqual(request.slot, 1)
        self.assertEqual(request.unix_second, 1_700_000_000)
        self.assertGreaterEqual(request.start_utc.timestamp(), 1_700_000_000.805)

    def test_naive_datetime_is_rejected(self):
        with self.assertRaises(ValueError):
            AustraliaFlarmScheduler().next_capture(datetime(2026, 1, 1))


class FlarmTransportTests(unittest.TestCase):
    def test_request_wire_order(self):
        request = AustraliaFlarmScheduler().request_at(1_700_000_000, 0)
        self.assertEqual(request.wire_bytes, struct.pack('<II', request.center_hz, AU_CAPTURE_SAMPLES))

    def test_flr1_valid_frame_record(self):
        payload = bytes(range(24))
        channel = 7
        center = AU_FIRST_CHANNEL_HZ + channel * AU_CHANNEL_SPACING_HZ
        timestamp = 1_700_000_000_410_000
        record = struct.pack('<4sQIBBhB24s', b'FLR1', timestamp, center,
                             channel, 0, -123, 1, payload)
        capture = parse_frame_record(record)
        self.assertEqual(capture.raw_frame, payload)
        self.assertEqual(capture.center_hz, center)
        self.assertEqual(capture.channel, channel)
        self.assertEqual(capture.slot, 0)
        self.assertAlmostEqual(capture.quality_db, -12.3)
        self.assertEqual(capture.rx_utc, datetime.fromtimestamp(timestamp / 1e6, timezone.utc))

    def test_unknown_quality_is_none(self):
        payload = bytes(24)
        record = struct.pack('<4sQIBBhB24s', b'FLR1', 1_700_000_000_000_000,
                             AU_FIRST_CHANNEL_HZ, 0, 1, 0x7FFF, 1, payload)
        self.assertIsNone(parse_frame_record(record).quality_db)

    def test_frame_rejects_bad_crc_marker_frequency_and_size(self):
        payload = bytes(24)
        valid = struct.pack('<4sQIBBhB24s', b'FLR1', 1_700_000_000_000_000,
                            AU_FIRST_CHANNEL_HZ, 0, 0, 0x7FFF, 1, payload)
        with self.assertRaises(ValueError):
            parse_frame_record(valid[:-1])
        with self.assertRaises(ValueError):
            parse_frame_record(valid[:20] + b'\x00' + valid[21:])
        wrong_crc = bytearray(valid)
        wrong_crc[20] = 0
        with self.assertRaises(ValueError):
            parse_frame_record(wrong_crc)
        wrong_freq = bytearray(valid)
        wrong_freq[12] ^= 1
        with self.assertRaises(ValueError):
            parse_frame_record(wrong_freq)

    def test_read_exact_handles_short_reads_and_eof(self):
        stream = io.BytesIO(b'abcdef')
        self.assertEqual(read_exact(stream, 3), b'abc')
        self.assertEqual(read_exact(stream, 3), b'def')
        self.assertEqual(read_exact(stream, 2), b'')
        with self.assertRaises(ValueError):
            read_exact(io.BytesIO(b''), 4097)

    def test_utc_monotonic_guard_detects_time_step(self):
        guard = UtcMonotonicGuard()
        self.assertFalse(guard.observe(1_700_000_000_000_000, 10.0))
        self.assertFalse(guard.observe(1_700_000_000_500_000, 10.5))
        self.assertTrue(guard.observe(1_700_000_001_000_000, 10.8))
        guard.reset()
        self.assertFalse(guard.observe(1_700_000_002_000_000, 11.0))


class FlarmSessionIdentityTests(unittest.TestCase):
    def test_stable_usb_keys_allow_serialless_secondary_and_primary(self):
        secondary = 'rtl:' + 'b' * 64
        primary = 'rtl:' + 'a' * 64
        session = FlarmIqSession(
            'flarm-iq.exe', device_index=1, serial='', device_key=secondary,
            primary_index=0, primary_serial='', primary_key=primary,
            on_frame=lambda _capture: None,
        )
        self.assertEqual(session.serial, '')
        self.assertEqual(session.device_key, secondary)
        self.assertEqual(session.primary_serial, '')
        self.assertEqual(session.primary_key, primary)

    def test_missing_or_ambiguous_device_key_is_rejected(self):
        options = {'device_index': 1, 'serial': 'radio', 'on_frame': lambda _capture: None}
        with self.assertRaises(ValueError):
            FlarmIqSession('flarm-iq.exe', device_key='', **options)
        key = 'rtl:' + 'c' * 64
        with self.assertRaises(ValueError):
            FlarmIqSession('flarm-iq.exe', device_key=key, primary_index=0,
                           primary_key=key, **options)


if __name__ == '__main__':
    unittest.main()
