"""Offscreen checks for the native receiver performance panel."""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "work" / "desktoplibs")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError as error:
    QApplication = None
    QT_IMPORT_ERROR = str(error)
else:
    from frw.native_receiver_performance import NativeReceiverPerformance
    QT_IMPORT_ERROR = ""


@unittest.skipIf(QApplication is None, "PySide6 unavailable: " + QT_IMPORT_ERROR)
class NativeReceiverPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widget = NativeReceiverPerformance()
        self.widget.resize(740, 850)
        self.widget.show()
        self.app.processEvents()

    def tearDown(self):
        self.widget.close()
        self.app.processEvents()

    def test_empty_status_explains_missing_history_and_unreported_health(self):
        self.widget.update_status(None)
        self.app.processEvents()
        self.assertIn("Waiting for receiver status", self.widget.state_label.text())
        self.assertIn("No receiver traffic history", self.widget.traffic_text.text())
        self.assertEqual(self.widget.health_fields["gps"].text(), "Not reported by this receiver")
        self.widget.update_status({
            "state": "receiving",
            "input": "usb",
            "quality": {"seconds": 1, "mode_s": 3, "mode_ac": 0},
            "receiver_health": {},
        })
        self.assertEqual(self.widget.mode_s_card.value.text(), "3.0/s")
        self.assertEqual(self.widget.mode_ac_card.value.text(), "0.0/s")
        self.assertIn("Unavailable", self.widget.bandwidth_card.value.text())
        self.assertIn("unavailable for this input", self.widget.df_note.text().lower())
        self.assertIn("does not report receiver supply status", self.widget.health_fields["power"].text())

    def test_status_displays_real_rates_format_breakdown_and_24_hour_history(self):
        now = time.time()
        self.widget.update_status({
            "state": "receiving",
            "input": "beast-tcp",
            "quality": {
                "mode_s": 48, "mode_ac": 6, "seconds": 60,
                "message_rates": {"mode_s": 0.8, "mode_ac": 0.1, "bytes": 2750},
                "input_byte_source": "TCP input bytes",
                "accepted_rate": 0.7,
                "df_counts_60s": {"DF17": 37, "DF4": 8, "DF5": 3},
                "metrics_mode": "live",
            },
            "performance_history": {
                "history_enabled": True,
                "points": [
                {"t": now - 3600, "mode_s": 180, "mode_ac": 8, "aircraft": 17,
                 "input_bytes": 6300, "df_counts": {"DF17": 150}},
                {"t": now - 60, "mode_s": 48, "mode_ac": 6, "aircraft": 11,
                 "input_bytes": 2750, "df_counts": {"DF17": 37}},
                {"t": now - 86410, "mode_s": 99999, "mode_ac": 99999,
                 "aircraft": 99, "input_bytes": 99999},
                ],
            },
            "receiver_health": {
                "message": "Receiver health from source status.",
                "gps": {"value": "3D fix · 8 satellites", "source": "receiver"},
                "power": {"value": "4.91 V", "source": "USB telemetry"},
                "survey": {"value": "Surveyed · 12 dB horizon mask", "source": "receiver"},
            },
        })
        self.app.processEvents()
        self.widget.set_history(self.widget.status["performance_history"])
        self.assertEqual(self.widget.mode_s_card.value.text(), "0.8/s")
        self.assertEqual(self.widget.mode_ac_card.value.text(), "0.1/s")
        self.assertEqual(self.widget.bandwidth_card.value.text(), "2.8 kB/s · TCP input bytes")
        self.assertEqual(self.widget.df_table.rowCount(), 3)
        self.assertEqual(self.widget.df_table.item(0, 0).text(), "DF 17")
        self.assertEqual(self.widget.df_table.item(0, 1).text(), "37")
        self.assertEqual(len(self.widget.traffic_chart.samples), 2)
        self.assertIn("Mode S: 228 frames", self.widget.traffic_text.text())
        self.assertIn("Mode A/C: 14 frames", self.widget.traffic_text.text())
        self.assertEqual(self.widget.health_fields["gps"].text(), "3D fix · 8 satellites · receiver")
        self.assertEqual(self.widget.health_fields["power"].text(), "4.91 V · USB telemetry")
        self.assertEqual(self.widget.health_fields["survey"].text(), "Surveyed · 12 dB horizon mask · receiver")
        self.assertIn("last 24 hours", self.widget.traffic_chart.accessibleDescription())
        self.widget.grab()

    def test_playback_is_labelled_and_bad_history_and_df_values_are_ignored(self):
        self.widget.update_status({
            "state": "receiving",
            "input": "iq-file",
            "quality": {
                "metrics_mode": "playback",
                "mode_s": 10,
                "mode_ac": 2,
                "seconds": 10,
                "df_counts_60s": {"DF17": float("nan"), "other": -1},
            },
            "performance_history": [
                {"t": "recent", "mode_s": 5},
                {"t": time.time() - 90000, "mode_s": 50},
            ],
            "receiver_health": {"gps": {"value": None}},
        })
        self.assertIn("playback data", self.widget.state_label.text())
        self.assertEqual(self.widget.df_table.rowCount(), 0)
        self.assertEqual(len(self.widget.traffic_chart.samples), 0)
        self.assertEqual(self.widget.health_fields["gps"].text(), "Not reported by this input")

    def test_history_error_and_disabled_states_are_explained(self):
        self.widget.set_history({"history_enabled": False, "points": []})
        self.assertIn("history is disabled", self.widget.traffic_text.text())
        self.widget.set_history({"error": "Local database is unavailable."})
        self.assertIn("Unable to load", self.widget.traffic_text.text())
        self.assertIn("Local database", self.widget.traffic_text.text())

    def test_aircraft_only_minute_keeps_unknown_raw_counts(self):
        now = time.time()
        self.widget.set_history({"history_enabled": True, "points": [
            {"t": now - 240, "aircraft": 1, "mode_s": None, "mode_ac": None},
            {"t": now - 60, "aircraft": 2, "mode_s": None, "mode_ac": None},
        ]})
        self.assertEqual(len(self.widget.traffic_chart.samples), 2)
        self.assertIn("1 gaps", self.widget.traffic_chart.accessibleDescription())
        self.assertIn("Mode S: unavailable", self.widget.traffic_text.text())
        self.assertIn("newest sampled bucket: 2", self.widget.traffic_text.text())

    def test_plane_finder_dashboard_uses_only_the_entered_valid_host(self):
        with patch("frw.native_receiver_performance.QDesktopServices.openUrl", return_value=True) as open_url:
            self.widget.dashboard_host.setText("receiver.local")
            self.widget.dashboard_button.click()
        self.assertEqual(open_url.call_args.args[0].toString(), "http://receiver.local:30053")
        self.assertIn("Opened http://receiver.local:30053", self.widget.dashboard_status.text())

        with patch("frw.native_receiver_performance.QDesktopServices.openUrl", return_value=True) as open_url:
            self.widget.dashboard_host.setText("https://receiver.local/path")
            self.widget.dashboard_button.click()
        open_url.assert_not_called()
        self.assertIn("valid hostname or IP address", self.widget.dashboard_status.text())


if __name__ == "__main__":
    unittest.main()
