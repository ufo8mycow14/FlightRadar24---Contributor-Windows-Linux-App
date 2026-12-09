"""Plane Finder enrichment stays provider-labelled in aircraft details."""
from __future__ import annotations

import os
import sys
import time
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
    from PySide6.QtWidgets import QApplication
    from frw.native_details import NativeAircraftDetails
    QT_IMPORT_ERROR = ""


@unittest.skipIf(QApplication is None, "PySide6 unavailable: " + QT_IMPORT_ERROR)
class PlaneFinderAircraftDetailsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widget = NativeAircraftDetails()
        self.widget.resize(420, 820)
        self.widget.show()
        self.app.processEvents()

    def tearDown(self):
        self.widget.close()
        self.app.processEvents()

    def test_metadata_is_separate_labelled_and_plain_text(self):
        now = time.time()
        self.widget.set_detail({
            "icao": "A00010",
            "callsign": "TEST10",
            "altitude_baro": 12000,
            "field_sources": {"altitude_baro": "ADS-B TC 9"},
            "planefinder": {
                "provider": "Plane Finder",
                "registration": "VH-ABC <b>text</b>",
                "type": "B738",
                "flight_number": "PF 123",
                "route": "YPAD- YMML",
                "received_at": now - 12,
            },
        })

        self.assertTrue(self.widget.planefinder_section.isVisible())
        self.assertEqual(self.widget.planefinder_rows["registration"].text(), "VH-ABC <b>text</b>")
        self.assertEqual(self.widget.planefinder_rows["type"].text(), "B738")
        self.assertEqual(self.widget.planefinder_rows["flight_number"].text(), "PF 123")
        self.assertEqual(self.widget.planefinder_rows["route"].text(), "YPAD- YMML")
        self.assertIn("Plane Finder metadata · received 12s ago", self.widget.planefinder_note.text())
        self.assertEqual(self.widget.metrics["altitude"].value.text(), "12,000")

    def test_section_disappears_when_provider_data_is_removed(self):
        self.widget.set_detail({"icao": "A00010", "planefinder": {"registration": "VH-ABC", "received_at": time.time()}})
        self.assertTrue(self.widget.planefinder_section.isVisible())

        self.widget.set_detail({"icao": "A00010"})
        self.assertFalse(self.widget.planefinder_section.isVisible())
        self.assertEqual(self.widget.planefinder_rows["registration"].text(), "Not reported")

    def test_provider_metadata_is_hidden_for_api_only_records(self):
        self.widget.set_detail({
            "icao": "FR24:123",
            "source": "fr24-api",
            "planefinder": {"registration": "VH-ABC"},
        })
        self.assertFalse(self.widget.planefinder_section.isVisible())

    def test_metadata_must_have_a_fresh_timestamp(self):
        self.widget.set_detail({"icao": "A00010", "planefinder": {"registration": "VH-ABC"}})
        self.assertFalse(self.widget.planefinder_section.isVisible())
        self.widget.set_detail({"icao": "A00010", "planefinder": {
            "registration": "VH-ABC", "received_at": time.time() - 6 * 60 * 60 - 1,
        }})
        self.assertFalse(self.widget.planefinder_section.isVisible())
        self.widget.set_detail({"icao": "A00010", "planefinder": {
            "registration": "VH-ABC", "expires_at": time.time() + 60,
        }})
        self.assertTrue(self.widget.planefinder_section.isVisible())

    def test_registration_change_clears_an_in_flight_photo_request(self):
        requests = []
        self.widget.photoRequested.connect(lambda *args: requests.append(args))
        self.widget.set_detail({"icao": "A00010", "planefinder": {
            "registration": "VH-ABC", "received_at": time.time(),
        }})
        self.assertEqual(len(requests), 1)
        self.assertIsNotNone(self.widget.photo_request_target)
        self.widget.set_detail({"icao": "A00010", "planefinder": {
            "registration": "VH-XYZ", "received_at": time.time(),
        }})
        self.assertEqual(len(requests), 2)
        self.assertEqual(self.widget.photo_request_target, ("A00010", "VH-XYZ"))
        self.assertFalse(self.widget.planefinder_photo_button.isEnabled())
        self.widget.setPlaneFinderPhotoResult(*requests[0], {"state": "ready", "photos": []})
        self.assertIn("Loading aircraft photos", self.widget.planefinder_photo_status.text())


if __name__ == "__main__":
    unittest.main()
