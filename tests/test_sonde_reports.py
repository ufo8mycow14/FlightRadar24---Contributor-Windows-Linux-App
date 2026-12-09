"""Radiosonde telemetry validation and Airframes payload-summary formatting."""
from pathlib import Path
import tempfile
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.sonde_reports import normalize_sonde
from frw.radio_decoders import resolve_decoder


def _message(**overrides):
    value = {
        "mode": "sonde",
        "timestamp": "2026-12-07T04:05:06.789Z",
        "frequency_hz": 403_500_000,
        "raw": "aabbccdd",
        "source": {"app": {"name": "xng", "version": "0.35.1"}},
        "body": {
            "type": "sonde",
            "kind": "RS41",
            "details": {
                "serial": "R1234567",
                "frame_num": 1234,
                "gps_pos": {
                    "lat": -34.9285,
                    "lon": 138.6007,
                    "alt_m": 10_500.0,
                    "speed_ms": 5.5,
                    "course_deg": 91.0,
                    "climb_ms": 4.2,
                    "num_sv": 9,
                },
                "gps_time": {"week": 2430, "tow_ms": 123_456},
                "battery_v": 3.1,
                "temp_c": -45.2,
                "humidity_pct": 12.5,
                "pressure_hpa": 5.7,
                "pressure_source": "sensor",
                "burst": True,
                "burst_timer_s": 30,
                "dewpoint_c": -47.0,
                "subtype": "SGP",
                "firmware": "1.2",
                "mainboard": "MB1",
                "xdata": [{"instrument_id": 1, "chain": 2, "fields": "abc"}],
                "private": "must not be forwarded",
            },
        },
    }
    value.update(overrides)
    return value


class SondeReportsTests(unittest.TestCase):
    def test_xng_message_becomes_separate_map_telemetry_and_airframes_summary(self):
        result = normalize_sonde(_message(), source_id="sonde-profile-1")
        self.assertIsNotNone(result)
        self.assertEqual(result["callsign"], "R1234567")
        self.assertEqual(result["flight"], "R1234567")
        self.assertEqual(result["type"], "RS41")
        self.assertEqual(result["latitude"], -34.9285)
        self.assertEqual(result["longitude"], 138.6007)
        self.assertAlmostEqual(result["altitude_ft"], 34448.8, places=1)
        self.assertAlmostEqual(result["speed"], 19.8)
        self.assertEqual(result["track"], 91.0)
        self.assertEqual(result["frequency"], 403_500)

        summary = result["decoder_payload"]
        self.assertEqual(summary["type"], "PAYLOAD_SUMMARY")
        self.assertEqual(summary["callsign"], "R1234567")
        self.assertEqual(summary["model"], "RS41")
        self.assertEqual(summary["f_centre"], 403_500_000)
        self.assertEqual(summary["freq"], "403.500 MHz")
        self.assertEqual(summary["speed"], 19.8)
        self.assertEqual(summary["vel_h"], 5.5)
        self.assertEqual(summary["vel_v"], 4.2)
        self.assertEqual(summary["sats"], 9)
        self.assertEqual(summary["pressure"], 5.7)
        self.assertEqual(summary["software_version"], "0.35.1")
        self.assertEqual(summary["xdata"], "0102abc")
        self.assertNotIn("raw", result)
        self.assertNotIn("private", summary)

    def test_uses_gps_timestamp_and_falls_back_to_message_time_without_gps_time(self):
        result = normalize_sonde(_message())
        self.assertEqual(result["decoder_payload"]["datetime"], "2026-08-02T00:01:45.456Z")
        message = _message()
        message["body"]["details"].pop("gps_time")
        result = normalize_sonde(message)
        self.assertEqual(result["decoder_payload"]["datetime"], "2026-12-07T04:05:06.789Z")

    def test_flat_documented_gps_fields_are_supported(self):
        message = _message()
        message["body"]["details"].pop("gps_pos")
        message["body"]["details"].update({"lat": 45.0, "lon": 170.0, "alt_m": 1_000})
        result = normalize_sonde(message)
        self.assertIsNotNone(result)
        self.assertEqual(result["latitude"], 45.0)
        self.assertEqual(result["longitude"], 170.0)
        self.assertEqual(result["decoder_payload"]["altitude"], 1_000.0)

    def test_only_a_sonde_message_with_a_valid_gps_fix_is_accepted(self):
        message = _message()
        message["body"]["type"] = "ais"
        self.assertIsNone(normalize_sonde(message))
        message = _message()
        message["body"]["details"].pop("serial")
        self.assertIsNone(normalize_sonde(message))
        message = _message()
        message["body"]["details"]["gps_pos"].update({"lat": 0, "lon": 0})
        self.assertIsNone(normalize_sonde(message))
        message = _message()
        message["body"]["details"]["gps_pos"]["num_sv"] = 0
        self.assertIsNone(normalize_sonde(message))
        message = _message()
        message["body"]["details"]["gps_pos"]["lon"] = 181
        self.assertIsNone(normalize_sonde(message))

    def test_rejects_malformed_envelopes_and_required_metadata(self):
        for value in (None, [], {"body": []}, {"body": {"type": "sonde"}},
                      {"body": {"type": "sonde", "details": {}}}):
            with self.subTest(value=value):
                self.assertIsNone(normalize_sonde(value))
        message = _message()
        message["timestamp"] = "not a date"
        self.assertIsNone(normalize_sonde(message))
        message = _message()
        message["frequency_hz"] = True
        self.assertIsNone(normalize_sonde(message))
        message = _message()
        message["frequency_hz"] = 2_000_000_001
        self.assertIsNone(normalize_sonde(message))

    def test_rejects_control_characters_and_unbounded_identifiers(self):
        message = _message()
        message["body"]["details"]["serial"] = "R123\n4567"
        self.assertIsNone(normalize_sonde(message))
        message = _message()
        message["body"]["kind"] = "S" * 33
        self.assertIsNone(normalize_sonde(message))

    def test_missing_or_invalid_optional_sensors_use_documented_sentinels(self):
        message = _message()
        details = message["body"]["details"]
        details["temp_c"] = float("nan")
        details["humidity_pct"] = True
        details["pressure_source"] = "computed"
        details["pressure_hpa"] = 1013.0
        details["gps_pos"]["speed_ms"] = -1.0
        details["gps_pos"]["course_deg"] = 360.0
        result = normalize_sonde(message)
        self.assertIsNotNone(result)
        summary = result["decoder_payload"]
        self.assertEqual(summary["temp"], -273.0)
        self.assertEqual(summary["humidity"], -1.0)
        self.assertEqual(summary["pressure"], -1.0)
        self.assertEqual(summary["speed"], -1.0)
        self.assertEqual(summary["heading"], 0.0)
        self.assertNotIn("speed", result)

    def test_xng_sonde_profile_uses_native_json_and_airframes_feed(self):
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / "decoder" / "xng" / "xng.exe"
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b"test executable marker")
            argv = resolve_decoder({
                "decoder_id": "xng",
                "protocol": "sonde",
                "device_index": "serial:RTL123",
                "frequency_hz": 403_500_000,
                "sample_rate": 2_400_000,
                "channels": [403_500_000],
                "airframes_share_enabled": True,
                "station_id": "XX-ADL-SONDE1",
            }, temporary)
        self.assertEqual(argv[argv.index("--mode") + 1], "sonde")
        self.assertIn("--json", argv)
        self.assertIn("--feed-airframes", argv)
        self.assertEqual(argv[-2:], ["--station-id", "XX-ADL-SONDE1"])


if __name__ == "__main__":
    unittest.main()
