"""Offscreen coverage for native Airframes profiles and decoded-report views."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "work" / "desktoplibs")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6  # noqa: F401
except ImportError as exc:
    QApplication = None
    QT_IMPORT_ERROR = str(exc)
else:
    from PySide6.QtWidgets import QApplication, QLabel
    from PySide6.QtCore import Qt
    from frw.native_airframes import AirframesDialog, RadioProfileDialog
    from frw.native_airframes_catalog import AirframesCatalogDialog
    from frw.radio_decoders import decoder_catalog
    QT_IMPORT_ERROR = ""


@unittest.skipIf(QApplication is None, "PySide6 unavailable: " + QT_IMPORT_ERROR)
class NativeAirframesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, AirframesDialog):
                widget.close()
        self.app.processEvents()
    def test_public_aircraft_lookup_can_be_enabled_without_an_api_key(self):
        requests = []
        dialog = AirframesDialog(lambda path, data, callback: requests.append((path, data, callback)))
        try:
            dialog.show()
            self.app.processEvents()
            dialog._loaded({"settings": {"has_api_key": False}})
            dialog.api_key.clear()
            dialog.lookup_enabled.setChecked(True)
            dialog._save_airframes()
            saved = next(data for path, data, _callback in reversed(requests)
                         if path == "/api/airframes" and isinstance(data, dict))
            self.assertTrue(saved["lookup_enabled"])
            self.assertNotIn("api_key", saved)
            self.assertIn("optional", dialog.lookup_enabled.text().lower())
            self.assertIn("without a key", dialog.api_key.placeholderText().lower())
        finally:
            dialog.close()

    def test_protocol_presets_prefill_and_manual_editing_is_preserved(self):
        dialog = RadioProfileDialog(catalog=decoder_catalog())
        try:
            self.assertEqual(dialog.frequency.value(), 1_090_000_000)
            dialog.protocol.setCurrentIndex(dialog.protocol.findData("acars"))
            self.assertEqual(dialog.frequency.value(), 131_650_000)
            self.assertEqual(dialog.sample_rate.value(), 2_400_000)
            self.assertIn("131550000", dialog.channels.text())
            dialog.frequency.setValue(132_000_000)
            dialog.protocol.setCurrentIndex(dialog.protocol.findData("hfdl"))
            self.assertEqual(dialog.frequency.value(), 132_000_000)
        finally:
            dialog.close()

    def test_external_network_template_uses_user_supplied_local_port(self):
        catalog = [
            {"id": "xng", "decoder_id": "xng", "protocol": "iridium", "source": "decoder",
             "label": "Airframes xng · Iridium aviation", "preset": None},
            {"id": "external-iridium-acars-tcp", "decoder_id": None, "protocol": "iridium",
             "source": "tcp", "host": "127.0.0.1", "port": None, "port_required": True,
             "label": "External aviation-only Iridium ACARS (TCP)"},
        ]
        dialog = RadioProfileDialog({"name": "External", "protocol": "iridium", "source": "tcp",
                                     "host": "127.0.0.1", "port": 5595}, catalog=catalog)
        try:
            self.assertEqual(dialog.source.currentData(), "tcp")
            self.assertEqual(dialog.port.value(), 5595)
            profile = dialog.profile()
            self.assertIsNone(profile["decoder_id"])
            self.assertEqual(profile["port"], 5595)
            dialog.port.setValue(0)
            self.assertEqual(dialog.profile()["port"], 0)
        finally:
            dialog.close()

    def test_serial_and_tcp_listener_profiles_keep_their_distinct_endpoints(self):
        catalog = [{"id": "xng", "decoder_id": "xng", "protocol": "acars",
                    "source": "decoder", "label": "Airframes xng · ACARS"}]
        serial = RadioProfileDialog({"name": "Standalone receiver", "protocol": "acars",
                                     "source": "serial", "serial_port": "COM12", "baud_rate": 9600},
                                    catalog=catalog,
                                    serial_ports=[{"device": "COM12", "description": "USB Serial Device"}])
        try:
            profile = serial.profile()
            self.assertEqual(serial.serial_port.currentText(), "COM12 · USB Serial Device")
            self.assertEqual(profile["serial_port"], "COM12")
            self.assertEqual(profile["baud_rate"], 9600)
            self.assertIsNone(profile["port"])
            self.assertFalse(serial.host.isEnabled())
        finally:
            serial.close()
        listener = RadioProfileDialog({"name": "Network receiver", "protocol": "adsb",
                                       "source": "tcp-listen", "host": "0.0.0.0", "port": 49010},
                                      catalog=[])
        try:
            profile = listener.profile()
            self.assertEqual(profile["source"], "tcp-listen")
            self.assertEqual((profile["host"], profile["port"]), ("0.0.0.0", 49010))
            self.assertTrue(listener.host.isEnabled())
            self.assertTrue(listener.port.isEnabled())
        finally:
            listener.close()

    def test_tcp_listener_uses_non_conflicting_default_port(self):
        dialog = RadioProfileDialog({"name": "Push receiver", "protocol": "adsb",
                                     "source": "tcp-listen"}, catalog=[])
        try:
            self.assertEqual(dialog.port.value(), 49010)
        finally:
            dialog.close()

    def test_stable_usb_key_is_preserved_separately_from_fallback_index(self):
        key = "rtl:" + "a" * 64
        devices = [{"index": "2", "serial": "", "device_key": key,
                    "FriendlyName": "RTL-SDR receiver"}]
        dialog = RadioProfileDialog(catalog=decoder_catalog(), devices=devices,
                                    stable_key_supported=True)
        try:
            profile = dialog.profile()
            self.assertEqual(profile["device_key"], key)
            self.assertEqual(profile["device_index"], 2)
            self.assertIn("stable USB identity", dialog.device.currentText())
        finally:
            dialog.close()

    def test_visible_dialog_refreshes_local_reports_and_shows_upload_and_decoder_counts(self):
        requests = []
        dialog = AirframesDialog(lambda path, data, callback: requests.append((path, data, callback)))
        dialog.show()
        self.app.processEvents()
        self.assertTrue(any(path == "/api/airframes/status" for path, _data, _callback in requests))
        dialog._profiles = [{"id": "p1", "name": "AIS receiver", "enabled": True}]
        dialog._status_loaded({
            "status": {"running": True,
                       "profiles": [{"id": "p1", "name": "AIS receiver", "enabled": True,
                                     "received": 8, "accepted": 7, "rejected": 1, "state": "receiving"}],
                       "messages": [{"id": "m1", "protocol": "ais", "mmsi": "503123456",
                                     "name": "TEST VESSEL", "message_type": "position",
                                     "latitude": -34.9, "longitude": 138.5,
                                     "received_at": 1_800_000_000, "text": "AIS report"},
                                    {"id": "m2", "protocol": "acars", "icao": "A00010",
                                     "message_type": "A6", "text": "LOCAL ACARS TEXT"}]},
            "sharing": {"state": "running", "sent": 6, "queued": 2, "errors": 1,
                        "dropped": 3, "last_error": "Upload timeout"},
        })
        try:
            self.assertEqual(dialog.report_table.rowCount(), 2)
            table_text = " ".join(dialog.report_table.item(row, 5).text()
                                  for row in range(dialog.report_table.rowCount()))
            self.assertIn("LOCAL ACARS TEXT", table_text)
            identities = " ".join(dialog.report_table.item(row, 2).text()
                                  for row in range(dialog.report_table.rowCount()))
            self.assertIn("TEST VESSEL", identities)
            self.assertIn("6 sent", dialog.status.text())
            self.assertIn("1 errors", dialog.status.text())
            self.assertIn("Upload timeout", dialog.status.text())
            dialog.tabs.setCurrentWidget(dialog.tabs.widget(1))
            self.assertIn("7 accepted", dialog.source_table.item(0, 5).text())
            selected = []
            dialog.aircraftSelected.connect(selected.append)
            dialog.report_table.cellDoubleClicked.emit(0, 0)
            self.assertEqual(selected, ["A00010"])
        finally:
            dialog.close()

    def test_catalog_results_credit_airframes_and_community_feeders(self):
        dialog = AirframesCatalogDialog(lambda _path, _data, _callback: None)
        try:
            attribution = next(label.text() for label in dialog.findChildren(QLabel)
                              if "Data provided by Airframes.io" in label.text())
            self.assertIn("and its community of feeders", attribution)
        finally:
            dialog.close()
    def test_catalog_explains_anonymous_and_account_specific_access(self):
        dialog = AirframesCatalogDialog(lambda _path, _data, _callback: None)
        try:
            text = " ".join(label.text() for label in dialog.findChildren(QLabel))
            self.assertIn("without an API key", text)
            self.assertIn("Account-specific data or entitlements may require an API key", text)
        finally:
            dialog.close()


if __name__ == "__main__":
    unittest.main()
