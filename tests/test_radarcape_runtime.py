"""Read-only Radarcape snapshots never enter RF reception callbacks or outputs."""
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "work/applibs")]

from frw.config import Settings, validate
from frw.runtime import Receiver


class RadarcapeRuntimeTests(unittest.TestCase):
    def test_usb_gadget_basestation_stream_reaches_primary_aircraft_display(self):
        import serial

        # Exercise pyserial reads and SBS framing without requiring a device driver.
        with tempfile.TemporaryDirectory() as directory, serial.serial_for_url(
                "loop://", timeout=0.05) as stream:
            settings = Settings(Path(directory))
            settings.save(validate({**settings.value, "receiver": "sbs-serial",
                                    "serial_port": "COM6", "baudrate": 115200}))
            receiver = Receiver(settings, ROOT / "work/runtime")
            try:
                with patch("serial.Serial", return_value=stream) as open_port:
                    receiver.start()
                    stream.write(b"MSG,3,1,1,ABC123,1,,,,,,14000,,,51.50,")
                    stream.write(b"-0.12,,,,,,0\r\n")
                    deadline = time.monotonic() + 4
                    while time.monotonic() < deadline:
                        rows = receiver.snapshot()["aircraft"]
                        if rows:
                            break
                        time.sleep(0.02)
                    open_port.assert_called_once_with("COM6", 115200, timeout=1)
                    self.assertEqual(len(rows), 1)
                    self.assertEqual((rows[0]["icao"], rows[0]["altitude"],
                                      rows[0]["latitude"], rows[0]["longitude"]),
                                     ("ABC123", 14000, 51.5, -0.12))
                    self.assertIsNone(receiver.feed_stream)
            finally:
                receiver.stop()
                receiver.log.close()

    def test_display_snapshot_ages_without_refreshing_aircraft(self):
        receiver = object.__new__(Receiver)
        receiver.settings = SimpleNamespace(value={
            "receiver": "radarcape-http", "host": "radarcape.local", "input_port": 80,
        })
        receiver.state = "receiving"
        receiver.radarcape_error = ""
        receiver.radarcape_report_first_seen = {}
        receiver.radarcape_updated_at = time.time() - 20
        receiver.radarcape_aircraft = [{
            "icao": "ABC123", "latitude": 1.0, "longitude": 2.0,
            "position_age_seconds": 8.0, "age_seconds": 4.0,
            "source": "Radarcape ADS-B",
        }]
        rows = receiver._radarcape_snapshot()["aircraft"]
        self.assertEqual(rows[0]["icao"], "ABC123")
        self.assertEqual(rows[0]["seen"], 24.0)

        receiver.radarcape_updated_at = time.time() - 24
        stale_position, = receiver._radarcape_snapshot()["aircraft"]
        self.assertEqual(stale_position["icao"], "ABC123")
        self.assertNotIn("latitude", stale_position)
        self.assertNotIn("longitude", stale_position)

    def test_repeated_untimed_snapshot_ages_from_first_observation(self):
        receiver = object.__new__(Receiver)
        receiver.radarcape_report_first_seen = {}
        report = {"icao": "ABC123", "callsign": "TEST1", "source": "Radarcape ADS-B"}
        first = receiver._age_radarcape_reports([report], 100.0)
        repeated = receiver._age_radarcape_reports([report], 150.0)
        self.assertEqual(first[0]["age_seconds"], 0)
        self.assertEqual(repeated[0]["age_seconds"], 50.0)
        changed = receiver._age_radarcape_reports(
            [{**report, "callsign": "TEST2"}], 151.0)
        self.assertEqual(changed[0]["age_seconds"], 0)

    def test_receiver_reads_radarcape_without_opening_feeder_outputs(self):
        report = {"icao": "ABC123", "latitude": 1.0, "longitude": 2.0,
                  "position_age_seconds": 1.0, "source": "Radarcape ADS-B"}
        with tempfile.TemporaryDirectory() as directory:
            settings = Settings(Path(directory))
            settings.save(validate({
                **settings.value, "receiver": "radarcape-http", "host": "127.0.0.1",
                "input_port": 80, "raw": True, "bs": True, "beast": True,
                "feed_enabled": True, "contributor_enabled": True,
            }))
            receiver = Receiver(settings, ROOT / "work/runtime")
            try:
                with patch("frw.radarcape.fetch_aircraft", return_value=[report]):
                    receiver.start()
                    deadline = time.time() + 2
                    while time.time() < deadline and not receiver.radarcape_aircraft:
                        time.sleep(0.01)
                    status = receiver.snapshot()
                    self.assertEqual(status["radarcape"]["aircraft"][0]["icao"], "ABC123")
                    self.assertEqual(status["aircraft"], [])
                    self.assertEqual(receiver.outputs, {})
                    self.assertIsNone(receiver.feed_stream)
                    self.assertIsNone(receiver.contributor_stream)
                    self.assertEqual(receiver.frames, 0)
            finally:
                receiver.stop()
                receiver.log.close()


if __name__ == "__main__":
    unittest.main()
