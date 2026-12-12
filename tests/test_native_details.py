"""Offscreen coverage for the optional native PySide aircraft details pane."""
from __future__ import annotations

import os
import base64
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "work" / "desktoplibs")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6  # noqa: F401
except ImportError as exc:  # Qt itself is optional in protocol-only test environments.
    QApplication = None
    QT_IMPORT_ERROR = str(exc)
else:
    from PySide6.QtGui import QFontDatabase, QImage
    from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QToolButton
    from frw.native_details import NativeAircraftDetails
    QT_IMPORT_ERROR = ""


@unittest.skipIf(QApplication is None, "PySide6 unavailable: " + QT_IMPORT_ERROR)
class NativeAircraftDetailsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        font = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "segoeui.ttf"
        if font.is_file():
            QFontDatabase.addApplicationFont(str(font))

    def setUp(self):
        self.widget = NativeAircraftDetails()
        self.widget.resize(420, 820)
        self.widget.show()
        self.app.processEvents()

    def tearDown(self):
        self.widget.close()
        self.app.processEvents()

    @staticmethod
    def detail(icao="A00010"):
        now = time.time()
        history = [
            {"time": now - 55, "field_times": {"altitude_baro": now - 55, "groundspeed": now - 55},
             "altitude_baro": 9000, "groundspeed": 100},
            {"time": now - 10, "field_times": {"altitude_gnss": now - 10, "groundspeed": now - 10},
             "altitude_gnss": 9300, "groundspeed": 0},
            {"time": now, "field_times": {"altitude_unspecified": now, "groundspeed": now},
             "altitude_unspecified": 0, "altitude": 0, "groundspeed": 0},
        ]
        return {
            "icao": icao, "callsign": "TEST10", "data_source": "ADS-B", "messages": 42,
            "last_seen": now, "seen": 0, "altitude_baro": 12000, "altitude_gnss": 12500,
            "groundspeed": 0, "autopilot": False, "emergency_state": 0, "on_ground": False,
            "field_times": {"altitude_baro": now - 3, "altitude_gnss": now - 4, "groundspeed": now - 2,
                            "autopilot": now - 1, "on_ground": now - 1},
            "field_sources": {"altitude_baro": "ADS-B TC 9", "altitude_gnss": "ADS-B TC 20",
                              "groundspeed": "ADS-B TC 19"},
            "history": history, "df": 17, "typecode": 19,
        }

    def test_custom_group_follows_aircraft_and_does_not_keep_removed_or_stale_fields(self):
        panel = self.widget
        local = self.detail()
        local['api_data'] = {'flights': [{'provider': 'flightaware', 'received_at': time.time(),
                                          'row': {'gate_origin': 'A17'}}]}
        panel.set_detail(local)
        key = ('api_flights', 'flightaware:gate_origin')
        panel.detail_layout['custom_groups'] = {'board': {'title': 'My board', 'order': 0, 'fields': [
            {'section_id': key[0], 'field_id': key[1], 'label': 'Gate'},
        ]}}
        panel._apply_layout()
        fields = panel.custom_group_rows['board']
        gate_label, gate_value = fields[key]
        self.assertEqual(gate_label.text(), 'Gate')
        self.assertEqual(gate_value.text(), 'A17')
        self.assertTrue(panel.custom_group_widgets['board']['section'].toggle.isChecked())
        panel.set_detail(self.detail('A00022'))
        self.assertEqual(gate_value.text(), '—')

        old_size = panel.callsign.font().pixelSize()
        panel.detail_layout['text_size'] = 'extra_large'
        panel._apply_layout()
        self.app.processEvents()
        self.assertGreater(panel.callsign.font().pixelSize(), old_size)
        panel.detail_layout['custom_groups']['board']['fields'] = []
        panel._apply_layout()
        self.assertFalse(panel.custom_group_rows['board'])
        self.assertTrue(gate_value.isHidden())

    def test_incoming_flight_times_are_absolute_utc_and_format_provider_units(self):
        display = self.widget._format_api_data_field
        for key in ('last_movement', 'last_seen'):
            self.assertEqual(display(key, 1700000000, 'text'), '2023-11-14 22:13:20 UTC')
        self.assertEqual(display('estimated_in', '2030-03-01T11:00:00+10:30', 'text'), '2030-03-01 00:30:00 UTC')
        self.assertIn('ft', display('filed_altitude_ft', 35000, 'text'))
        self.assertIn('statute mi', display('route_distance_miles', 192, 'text'))
        self.assertIn('-120', display('arrival_delay_seconds', -120, 'text'))

    def test_received_zero_false_sources_and_sparse_history(self):
        detail = self.detail()
        self.widget.set_detail(detail)
        self.app.processEvents()

        self.assertEqual(self.widget.status.text(), "Receiving")
        self.assertEqual(self.widget.source.text(), "Terrestrial ADS-B")
        for key, expected in (
            ("groundspeed", "0 kt"), ("autopilot", "Off / no"),
            ("emergency_state", "No emergency reported"), ("on_ground", "Airborne"),
            ("altitude_baro", "12,000 ft"), ("altitude_gnss", "12,500 ft"),
        ):
            self.assertEqual(self.widget.rows[key][0].text(), expected)
        self.assertIn("via ADS-B TC 9", self.widget.rows["altitude_baro"][1].text())
        self.assertEqual(len(self.widget.history_altitude.samples), 3)
        self.assertEqual(self.widget.history_altitude.samples[-1]["field_times"]["altitude_unspecified"],
                         detail["history"][-1]["field_times"]["altitude_unspecified"])
        self.assertEqual(self.widget.extra_rows["df"][1].text(), "17")
        self.assertFalse(self.widget.grab().toImage().isNull())

    def test_errors_lost_snapshot_and_recovery(self):
        detail = self.detail()
        self.widget.set_detail(detail)
        self.widget.set_error("Details temporarily unavailable")
        self.assertEqual(self.widget.message.text(), "Details temporarily unavailable")
        self.assertEqual(self.widget.status.text(), "Details unavailable")

        self.widget.set_detail(detail, connection_error=True)
        self.assertEqual(self.widget.status.text(), "Connection interrupted")
        self.widget.mark_lost()
        self.assertEqual(self.widget.status.text(), "Signal lost")
        self.assertEqual(self.widget.rows["altitude_baro"][0].text(), "12,000 ft")

        self.widget.set_detail(detail)
        self.assertEqual(self.widget.status.text(), "Receiving")
        self.assertTrue(self.widget.message.text().startswith("Last received"))

    def test_api_only_detail_shows_api_identity_source_time_and_all_fields(self):
        now = time.time()
        self.widget.set_detail({
            "icao": "FR24:opaque-7", "source": "fr24-api", "data_source": "Flightradar24 API",
            "last_seen": now - 20, "seen": 20, "callsign": "TEST7",
            "fr24_data": {"fr24_id": "opaque-7", "flight": "FLIGHT7", "registration": "VH-ABC",
                          "optional": None, "nested": {"value": 4}},
        })
        self.app.processEvents()
        self.assertEqual(self.widget.status.text(), "Flightradar24 API data")
        self.assertIn("record ID", self.widget.subtitle.text())
        self.assertNotIn("ICAO24", self.widget.subtitle.text())
        self.assertEqual(self.widget.source.text(), "Flightradar24 API · display data")
        self.assertIn("API position reported", self.widget.message.text())
        self.assertEqual(self.widget.extra_rows["api_registration"][0].text(), "Flightradar24 · Registration")
        self.assertEqual(self.widget.extra_rows["api_optional"][1].text(), "Not reported")
        self.assertEqual(self.widget.extra_rows["api_nested"][1].text(), '{"value": 4}')

    def test_radarcape_snapshot_details_do_not_request_receiver_or_photo_enrichment(self):
        now = time.time()
        photos, providers, lookups = [], [], []
        self.widget.photoRequested.connect(lambda *args: photos.append(args))
        self.widget.photoProviderRequested.connect(lambda *args: providers.append(args))
        self.widget.airframesLookupRequested.connect(lookups.append)
        self.widget.set_detail({
            "icao": "ABC123", "source": "radarcape-http",
            "data_source": "Jetvision MLAT · Radarcape display data",
            "last_seen": now - 30, "seen": 30, "callsign": "RADAR1",
            "latitude": 51.5, "longitude": -0.12,
            "planefinder": {"registration": "VH-ABC", "received_at": now},
            "airframes_enrichment_context": {"first_seen": now - 60},
        })
        self.app.processEvents()

        self.assertEqual(self.widget.status.text(), "Radarcape aircraft-list data")
        self.assertEqual(self.widget.source.text(), "Jetvision MLAT · Radarcape display data")
        self.assertIn("Radarcape snapshot", self.widget.subtitle.text())
        self.assertFalse(self.widget.planefinder_photo_button.isVisible())
        self.assertEqual((photos, providers, lookups), ([], [], []))

    def test_scroll_identity_extra_rows_and_close_signal(self):
        detail = self.detail()
        self.widget.set_detail(detail)
        self.widget.set_detail({**detail, "df": 17, "typecode": 19, "subtype": 1})
        self.widget.set_detail({**detail, "subtype": 1})
        self.widget.set_detail({**detail, "bds": "5,0", "subtype": 1})
        positions = [self.widget.extra_grid.getItemPosition(i) for i in range(self.widget.extra_grid.count())]
        self.assertEqual(len(positions), len(set(positions)))

        self.widget.scroll_area.verticalScrollBar().setValue(300)
        self.app.processEvents()
        old_scroll = self.widget.scroll_area.verticalScrollBar().value()
        self.widget.set_detail({**detail, "altitude_baro": 12100})
        self.app.processEvents()
        self.assertEqual(self.widget.scroll_area.verticalScrollBar().value(), old_scroll)
        self.widget.set_detail({**detail, "icao": "A00011"})
        self.app.processEvents()
        self.assertEqual(self.widget.scroll_area.verticalScrollBar().value(), 0)

        closed = []
        self.widget.closed.connect(lambda: closed.append(True))
        self.widget.findChild(QPushButton).click()
        self.assertEqual(closed, [True])

    def test_empty_state_and_chart_gaps_use_only_received_samples(self):
        self.assertEqual(self.widget.status.text(), "Waiting for a report")
        detail = self.detail()
        samples = detail["history"]
        self.widget.set_detail(detail)
        chart = self.widget.history_altitude
        self.assertEqual(chart.samples, samples)
        # The 45-second separation remains sparse; there is no forward-filled report.
        self.assertNotIn("altitude_baro", chart.samples[1])
        self.assertNotIn("altitude_gnss", chart.samples[0])
        self.assertFalse(chart.grab().toImage().isNull())
        self.widget.resize(360, 820)
        self.app.processEvents()
        self.assertEqual(self.widget.scroll_area.horizontalScrollBar().maximum(), 0)

    def test_received_markup_like_text_stays_literal_plain_text(self):
        detail = self.detail()
        detail["callsign"] = "<b>TEST10</b>"
        detail["wake_vortex"] = "<img src=x>"
        detail["flight_status_text"] = "<script>literal</script>"
        self.widget.set_detail(detail)
        self.assertEqual(self.widget.callsign.text(), "<b>TEST10</b>")
        self.assertEqual(self.widget.callsign.textFormat().name, "PlainText")
        self.assertEqual(self.widget.rows["wake_vortex"][0].text(), "<img src=x>")
        self.assertEqual(self.widget.rows["wake_vortex"][0].textFormat().name, "PlainText")
        self.assertEqual(self.widget.extra_rows["flight_status_text"][1].text(), "<script>literal</script>")
        self.assertEqual(self.widget.extra_rows["flight_status_text"][1].textFormat().name, "PlainText")

    def test_primary_metrics_select_real_sources_and_distinguish_missing_from_stale(self):
        detail = self.detail()
        detail.update(altitude=12000, altitude_source="barometric", heading=90)
        self.widget.set_detail(detail)
        altitude = self.widget.metrics["altitude"]
        self.assertEqual(altitude.field_key, "altitude_baro")
        self.assertEqual(altitude.value.text(), "12,000")
        self.assertIn("Barometric", altitude.source.text())
        self.assertEqual(self.widget.metrics["speed"].value.text(), "0")
        self.assertEqual(self.widget.metrics["track"].value.text(), "—")
        self.assertEqual(self.widget.metrics["track"].note.text(), "Not received")
        self.assertNotIn("altitude", self.widget.extra_rows)  # Alias is not another measurement.

        detail.update(altitude_baro=None, altitude_gnss=0, altitude=0, altitude_source="GNSS")
        self.widget.set_detail(detail)
        self.assertEqual(altitude.field_key, "altitude_gnss")
        self.assertEqual(altitude.value.text(), "0")
        self.assertIn("GNSS", altitude.source.text())
        detail.update(altitude_gnss=None, altitude=None)
        self.widget.set_detail(detail)
        self.assertEqual(altitude.value.text(), "—")
        self.assertIn("Stale · unavailable", altitude.note.text())
        self.assertIn("ago", altitude.note.text())
        self.assertEqual(self.widget.rows["altitude_baro"][0].text(), "Stale · unavailable")

        self.widget.set_detail({"icao": "A00010", "altitude": 0, "altitude_source": "Unspecified",
                                "true_track": 0, "gnss_vertical_rate": 0})
        self.assertEqual(altitude.field_key, "altitude")
        self.assertEqual(altitude.value.text(), "0")
        self.assertEqual(self.widget.metrics["track"].value.text(), "0")
        self.assertIn("GNSS", self.widget.metrics["vertical_rate"].source.text())

    def test_disclosures_work_by_keyboard_preserve_state_and_expose_received_fields(self):
        detail = self.detail()
        self.widget.set_detail(detail)
        section = self.widget.sections["Reported targets & modes"]
        self.assertFalse(section.toggle.isChecked())
        self.assertTrue(section.body.isHidden())
        self.assertTrue(self.widget.metrics["altitude"].isVisible())
        section.toggle.setFocus()
        QTest.keyClick(section.toggle, Qt.Key.Key_Space)
        self.app.processEvents()
        self.assertTrue(section.toggle.isChecked())
        self.assertFalse(section.body.isHidden())
        self.assertFalse(self.widget.rows["autopilot"][0].isHidden())
        self.assertEqual(self.widget.rows["autopilot"][0].text(), "Off / no")
        self.assertTrue(self.widget.rows["vnav_mode"][0].isHidden())
        self.widget.set_detail({**detail, "autopilot": True})
        self.app.processEvents()
        self.assertTrue(section.toggle.isChecked())
        self.assertTrue(section.toggle.hasFocus())
        self.assertEqual(self.widget.rows["autopilot"][0].text(), "On / yes")
        QTest.keyClick(section.toggle, Qt.Key.Key_Space)
        self.assertTrue(section.body.isHidden())

    def test_narrow_layout_contains_visible_controls_and_long_received_text(self):
        detail = self.detail()
        detail.update(callsign="TEST-LONG-CALLSIGN", latitude=-12.345678, longitude=123.456789,
                      distance_nm=123.4, squawk="1200", wake_vortex="A long received emitter category",
                      vr_source="Barometric", vertical_rate=-1200,
                      flight_status_text="Synthetic received status for layout verification")
        self.widget.set_detail(detail, input_type="beast-serial")
        for width in (420, 360, 330):
            self.widget.resize(width, 900)
            self.app.processEvents()
            self.assertEqual(self.widget.width(), width)
            self.assertEqual(self.widget.content.width(), self.widget.scroll_area.viewport().width())
            self.assertEqual(self.widget.scroll_area.horizontalScrollBar().maximum(), 0)
            self.assertLess(self.widget.summary.mapTo(self.widget, QPoint()).y() + self.widget.summary.height(), 700)
            for section in (*self.widget.sections.values(), self.widget.extra_section):
                section.toggle.setChecked(True)
            self.app.processEvents()
            children = self.widget.content.findChildren(QLabel) + self.widget.content.findChildren(QToolButton)
            for child in children:
                if child.isVisibleTo(self.widget.content):
                    origin = child.mapTo(self.widget.content, QPoint())
                    self.assertGreaterEqual(origin.x(), 0)
                    self.assertLessEqual(origin.x() + child.width(), self.widget.content.width(), child.objectName())
            for section in (*self.widget.sections.values(), self.widget.extra_section):
                section.toggle.setChecked(False)

    def test_ages_transport_and_lost_state_remain_honest(self):
        now = time.time()
        with patch("frw.native_details.time.time", return_value=now):
            self.widget.set_detail({"icao": "A00010", "data_source": "ADS-B", "groundspeed": 0,
                                    "field_ages": {"groundspeed": 4}}, input_type="sbs-tcp")
        self.assertEqual(self.widget.source.text(), "ADS-B via SBS TCP")
        with patch("frw.native_details.time.time", return_value=now + 10):
            self.widget._refresh_ages()
            self.assertEqual(self.widget.metrics["speed"].note.text(), "14s ago")
            self.widget.mark_lost()
        self.assertIn("Last known", self.widget.metrics["speed"].note.text())
        self.widget.set_detail(self.detail(), input_type="iq-file")
        self.assertEqual(self.widget.status.text(), "Recorded reception")
        self.assertEqual(self.widget.source.text(), "Recorded ADS-B")

    def test_chart_uses_field_timestamps_and_breaks_long_gaps_without_filling(self):
        now = time.time()
        chart = self.widget.history_altitude
        self.widget.history_section.toggle.setChecked(True)
        chart.set_samples([
            {"time": now - 1, "field_times": {"altitude_baro": now - 90}, "altitude_baro": 0, "altitude": 0},
            {"time": now - 1, "field_times": {"altitude_baro": now - 70}, "altitude_baro": 100},
            {"time": now - 1, "field_times": {"altitude_baro": now - 20}, "altitude_baro": 200},
            {"time": now - 2, "field_times": {"altitude": now - 60}, "altitude": 50},
            {"time": now - 700, "altitude_gnss": 800},
        ])
        series = {label: points for label, _color, points in chart.series_points(now)}
        self.assertEqual(series["Baro"], [(now - 90, 0.0), (now - 70, 100.0), (now - 20, 200.0)])
        self.assertEqual([len(segment) for segment in chart.segments(series["Baro"])], [2, 1])
        self.assertEqual(series["Other"], [(now - 60, 50.0)])
        self.assertNotIn("GNSS", series)
        self.assertIn("latest 200 feet", chart.accessibleDescription())

    def test_history_axis_uses_readable_rounded_ticks_for_ranges_and_single_values(self):
        chart = self.widget.history_altitude
        ticks = chart.value_ticks([10213, 10277, 10290])
        self.assertTrue(all(tick % 50 == 0 for tick in ticks))
        self.assertLessEqual(ticks[0], 10213)
        self.assertGreaterEqual(ticks[-1], 10290)
        self.assertEqual(chart.value_ticks([0]), [-10, 0, 10])
        self.assertEqual(chart.value_ticks([-121, -87]), [-140, -120, -100, -80])

    def test_history_chart_keyboard_inspection_reports_real_sample_utc_value_and_unit(self):
        now = time.time()
        first = now - 12
        chart = self.widget.history_altitude
        self.widget.history_section.toggle.setChecked(True)
        chart.set_samples([
            {"time": now, "field_times": {"altitude_baro": first}, "altitude_baro": 10123.25},
            {"time": now, "field_times": {"altitude_baro": now - 1}, "altitude_baro": 10450},
        ])
        chart.setFocus()
        QTest.keyClick(chart, Qt.Key.Key_Left)
        QTest.keyClick(chart, Qt.Key.Key_Left)
        inspected = chart.accessibleDescription()
        self.assertIn("Selected sample: Baro 10123.25 ft at ", inspected)
        moment = datetime.fromtimestamp(first, timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        self.assertIn(moment, inspected)
        self.assertIn("Received sample: Baro 10123.25 ft at ", chart.toolTip())
        chart.repaint()
        self.app.processEvents()
        position = chart.plot_points[-1][0]
        QTest.mouseMove(chart, QPoint(round(position.x()), round(position.y())))
        self.assertIn("Selected sample: Baro 10450.0 ft at ", chart.accessibleDescription())

    def test_expired_extra_fields_retain_age_provenance_and_last_known_context(self):
        now = time.time()
        detail = {"icao": "A00010", "custom_report": 0, "field_times": {"custom_report": now - 80},
                  "field_sources": {"custom_report": "Synthetic source"}}
        self.widget.set_detail(detail)
        self.assertEqual(self.widget.extra_rows["custom_report"][1].text(), "0")
        self.assertIn("via Synthetic source", self.widget.extra_notes["custom_report"].text())
        detail.pop("custom_report")
        self.widget.set_detail(detail)
        self.widget.mark_lost()
        self.assertEqual(self.widget.extra_rows["custom_report"][1].text(), "Stale · unavailable")
        self.assertIn("Last known", self.widget.extra_notes["custom_report"].text())
        self.assertIn("via Synthetic source", self.widget.extra_notes["custom_report"].text())

    def test_planefinder_photo_lookup_starts_on_selection_and_is_credited_and_scoped(self):
        detail = self.detail()
        detail["planefinder"] = {"registration": "VH-OQA", "received_at": time.time(), "provider": "Plane Finder"}
        requested = []
        self.widget.photoRequested.connect(lambda *args: requested.append(args))
        self.widget.set_detail(detail)
        self.app.processEvents()
        self.assertEqual(len(requested), 1)
        icao, registration, sequence = requested[0]
        self.assertEqual((icao, registration), ("A00010", "VH-OQA"))
        self.assertFalse(self.widget.planefinder_photo_button.isEnabled())

        missing = {"state": "empty", "photos": [], "message": "No public photos"}
        self.widget.setPlaneFinderPhotoResult(icao, registration, sequence, missing)
        self.assertIn("No public photos", self.widget.planefinder_photo_status.text())
        self.widget.set_detail(detail)
        self.widget._refresh_ages()
        self.assertIn("No public photos", self.widget.planefinder_photo_status.text())
        for _ in range(3):
            self.widget.set_detail(detail)
        self.assertEqual(len(requested), 1, "status refreshes must not repeat the same lookup")
        self.widget.planefinder_photo_button.click()
        self.widget.setPlaneFinderPhotoResult(*requested[-1], {"state": "error", "photos": [],
                                                              "message": "Wikimedia Commons is unavailable."})
        self.assertEqual(self.widget.planefinder_photo_status.text(), "Wikimedia Commons is unavailable.")
        self.widget.set_detail(detail)
        self.widget._refresh_ages()
        self.assertEqual(self.widget.planefinder_photo_status.text(), "Wikimedia Commons is unavailable.")

        # A response from a request for the old aircraft cannot populate the new selection.
        self.widget.planefinder_photo_button.click()
        stale_sequence = requested[-1][2]
        other = self.detail("A00011")
        other["planefinder"] = {"registration": "VH-NEW", "received_at": time.time()}
        self.widget.set_detail(other)
        self.assertEqual(requested[-1][:2], ("A00011", "VH-NEW"))
        self.widget.setPlaneFinderPhotoResult("A00010", "VH-OQA", stale_sequence,
                                              {"state": "ready", "photos": []})
        self.assertIn("Loading aircraft photos", self.widget.planefinder_photo_status.text())
        self.assertEqual(self.widget.photo_request_target, ("A00011", "VH-NEW"))

        new_icao, new_registration, new_sequence = requested[-1]
        image = QImage(2, 2, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.red)
        buffer = QBuffer()
        buffer.setData(QByteArray())
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        image_data = base64.b64encode(bytes(buffer.data())).decode("ascii")
        self.widget.setPlaneFinderPhotoResult(new_icao, new_registration, new_sequence, {"state": "ready", "photos": [{
            "title": "Aircraft photo", "image_data_url": "data:image/png;base64," + image_data,
            "photo_url": "https://commons.wikimedia.org/wiki/File:aircraft.png", "author": "Photo author",
            "author_url": "https://commons.wikimedia.org/wiki/User:Photo_author", "license_name": "CC BY-SA",
            "license_url": "https://creativecommons.org/licenses/by-sa/4.0/", "source": "Wikimedia Commons",
            "attribution": "Photo by Photo author under CC BY-SA",
        }]})
        self.assertIn("Photo author", self.widget.planefinder_photo_layout.itemAt(1).widget().text())
        self.assertIn("CC BY-SA", self.widget.planefinder_photo_layout.itemAt(1).widget().text())
        self.assertFalse(self.widget.planefinder_photo_button.isVisible())
        self.widget.set_detail(other)
        self.widget.set_detail(other)
        self.widget._refresh_ages()
        self.assertEqual(self.widget.planefinder_photo_layout.count(), 2)
        self.assertIn("Photo author", self.widget.planefinder_photo_layout.itemAt(1).widget().text())

        # Opted-out/API-only rows do not expose a Plane Finder photo action.
        self.widget.set_detail({"icao": "FR24:test", "source": "fr24-api",
                                "planefinder": detail["planefinder"]})
        self.assertFalse(self.widget.planefinder_photo_button.isVisible())

    def test_aircraft_photos_load_when_registration_arrives_after_selection(self):
        requested = []
        self.widget.photoRequested.connect(lambda *args: requested.append(args))
        detail = self.detail()
        self.widget.set_detail(detail)
        self.assertEqual(requested, [])
        detail["planefinder"] = {"registration": "VH-OQA", "received_at": time.time()}
        self.widget.set_detail(detail)
        self.assertEqual(len(requested), 1)
        self.widget.set_detail(detail)
        self.assertEqual(len(requested), 1)

    def test_airframes_enrichment_shows_local_decoder_reports_and_uses_exact_tail_for_photos(self):
        requested = []
        self.widget.photoProviderRequested.connect(lambda *args: requested.append(args))
        enrichment = {
            "icao": "A00010",
            "local": {
                "radio_source": {"registration": "VH-ABC", "flight": "TEST10", "type": "A320",
                                  "received_at": time.time()},
                "messages": [{"protocol": "acars", "icao": "A00010", "registration": "VH-ABC",
                              "timestamp": time.time(), "text": "LOCAL ACARS REPORT"}],
            },
            "airframes": {"state": "ready", "airframe": {"icao": "A00010", "tail": "VH-ABC",
                          "manufacturer": "Example", "updated_at": "2026-12-07T00:00:00Z",
                          "source": "Airframes"}},
            "photo_registration": "VH-ABC",
        }
        self.assertTrue(self.widget.set_enrichment(enrichment))
        self.widget.set_detail(self.detail())  # enrichment may arrive before the receiver detail response
        self.assertEqual(self.widget.airframes_rows["tail"].text(), "VH-ABC")
        self.assertIn("Data provided by Airframes.io and its community of feeders",
                      self.widget.airframes_note.text())
        self.assertTrue(any("LOCAL ACARS REPORT" in item.widget().text()
                            for item in (self.widget.radio_reports_layout.itemAt(i)
                                         for i in range(self.widget.radio_reports_layout.count()))
                            if item and item.widget()))
        self.assertEqual(requested[0][:3], ("A00010", "VH-ABC", "airframes"))
        sequence = requested[0][3]
        self.widget.setPhotoResult("A00010", "VH-ABC", sequence,
                                   {"state": "empty", "photos": []}, provider="airframes")
        self.assertIn("No public photos", self.widget.planefinder_photo_status.text())

    def test_airframes_photo_registration_must_equal_returned_airframe_tail(self):
        requested = []
        self.widget.photoProviderRequested.connect(lambda *args: requested.append(args))
        self.widget.set_detail(self.detail())
        self.widget.set_enrichment({
            "icao": "A00010", "local": {},
            "airframes": {"state": "ready", "airframe": {"icao": "A00010", "tail": "VH-REAL"}},
            "photo_registration": "VH-OTHER",
        })
        self.assertEqual(requested, [])

    def test_airframes_lookup_requires_explicit_button_and_can_be_retried(self):
        requests = []
        self.widget.airframesLookupRequested.connect(requests.append)
        detail = self.detail()
        detail["first_seen"] = 1000.0
        self.widget.set_detail(detail)
        for _ in range(3):
            self.widget.set_detail(detail)
            self.widget._refresh_ages()
        self.assertEqual(requests, [])
        self.assertFalse(self.widget.airframes_lookup_button.isHidden())
        self.widget._request_airframes_lookup()
        self.assertEqual(requests, ["A00010"])
        self.assertIn("Looking up", self.widget.airframes_lookup_status.text())

        self.widget.set_enrichment({
            "icao": "A00010", "callsign": detail["callsign"], "first_seen": 1000.0,
            "local": {}, "airframes": {"state": "empty", "message": "No matching aircraft."},
            "flight": {"state": "empty", "source": "Airframes.io", "message": "No flight information returned."},
        })
        self.assertIn("No flight information", self.widget.airframes_lookup_status.text())
        self.assertTrue(self.widget.airframes_lookup_button.isEnabled())
        self.widget._request_airframes_lookup()
        self.assertEqual(requests, ["A00010", "A00010"])

    def test_airframes_results_are_bound_to_callsign_and_encounter(self):
        detail = self.detail()
        detail["callsign"] = "QFA123"
        detail["first_seen"] = 1000.0
        self.widget.set_detail(detail)
        stale = {
            "icao": "A00010", "callsign": "OTHER123", "first_seen": 1000.0,
            "local": {}, "airframes": {"state": "ready", "airframe": {"tail": "STALE"}},
        }
        self.assertFalse(self.widget.set_enrichment(stale))
        current = {
            "icao": "A00010", "callsign": "QFA123", "first_seen": 1000.0,
            "local": {}, "airframes": {"state": "ready", "airframe": {"tail": "VH-ONE"}},
            "flight": {"state": "ready", "flight_number": "QF123"},
        }
        self.assertTrue(self.widget.set_enrichment(current))
        self.assertEqual(self.widget.airframes_rows["tail"].text(), "VH-ONE")
        self.assertEqual(self.widget.airframes_flight_rows["flight_number"].text(), "QF123")
        changed = {**detail, "callsign": "QFA999", "first_seen": 2000.0}
        self.widget.set_detail(changed)
        self.assertEqual(self.widget.airframes_rows["tail"].text(), "Not reported")
        self.assertEqual(self.widget.airframes_flight_rows["flight_number"].text(), "Not returned")

    def test_airframes_flight_status_and_estimated_time_are_shown_when_returned(self):
        self.widget.set_detail(self.detail())
        self.widget.set_enrichment({
            "icao": "A00010", "local": {},
            "airframes": {"state": "empty"},
            "flight": {
                "state": "ready", "origin": "LHR", "origin_name": "London Heathrow",
                "destination": "SYD", "destination_name": "Sydney",
                "flight_status": "En route", "arrival_time": "2026-12-08T08:00:00Z",
                "arrival_time_kind": "estimated", "flight_updated_at": "2026-12-07T08:00:00Z",
            },
        })
        self.assertEqual(self.widget.airframes_flight_rows["origin"].text(), "LHR — London Heathrow")
        self.assertEqual(self.widget.airframes_flight_rows["destination"].text(), "SYD — Sydney")
        self.assertEqual(self.widget.airframes_flight_rows["flight_status"].text(), "En route")
        self.assertEqual(self.widget.airframes_flight_rows["flight_updated_at"].text(), "2026-12-07T08:00:00Z")
        labels = [self.widget.airframes_flight_grid.itemAtPosition(i, 0).widget().text()
                  for i in range(self.widget.airframes_flight_grid.rowCount())]
        self.assertIn("Arrival (estimated)", labels)

    def test_replacement_encounter_does_not_retrigger_photos_or_keep_enrichment(self):
        requested = []
        self.widget.photoRequested.connect(lambda *args: requested.append(args))
        first = self.detail()
        first["first_seen"] = 1000.0
        first["callsign"] = "QFA123"
        first["planefinder"] = {"registration": "VH-OQA", "received_at": time.time()}
        self.widget.set_detail(first)
        self.assertEqual(len(requested), 1)
        replacement = dict(first, callsign="QFA999", first_seen=2000.0)
        self.widget.set_detail(replacement)
        self.assertEqual(len(requested), 1)
        self.assertEqual(self.widget.airframes_rows["tail"].text(), "Not reported")

    def test_aircraft_photos_do_not_load_for_playback_expired_or_non_adsb_rows(self):
        requested = []
        self.widget.photoRequested.connect(lambda *args: requested.append(args))
        fresh = {"registration": "VH-OQA", "received_at": time.time()}
        for input_type, row in (
            ("iq-file", {"icao": "A00010", "planefinder": fresh}),
            ("practice", {"icao": "A00010", "planefinder": fresh}),
            ("usb", {"icao": "A00010", "source": "fr24-api", "planefinder": fresh}),
            ("usb", {"icao": "A00010", "source": "flarm", "planefinder": fresh}),
            ("usb", {"icao": "A00010", "source": "practice", "planefinder": fresh}),
            ("usb", {"icao": "A00010", "planefinder": {
                "registration": "VH-OQA", "received_at": time.time() - 7 * 60 * 60,
            }}),
        ):
            self.widget.set_detail(row, input_type)
        self.assertEqual(requested, [])

    def test_photo_completion_is_discarded_if_input_switches_to_playback(self):
        requested = []
        self.widget.photoRequested.connect(lambda *args: requested.append(args))
        detail = self.detail()
        detail["planefinder"] = {"registration": "VH-OQA", "received_at": time.time()}
        self.widget.set_detail(detail, "usb")
        self.assertEqual(len(requested), 1)
        self.widget.set_detail(detail, "iq-file")
        self.assertIsNone(self.widget.photo_request_target)
        self.widget.setPlaneFinderPhotoResult(*requested[0], {"state": "ready", "photos": [{
            "title": "Should not appear", "image_data_url": "data:image/png;base64,",
            "photo_url": "https://commons.wikimedia.org/wiki/File:old.png",
        }]})
        self.assertEqual(self.widget.planefinder_photo_layout.count(), 0)
        self.widget.set_detail(detail, "usb")
        self.assertEqual(len(requested), 2)


if __name__ == "__main__":
    unittest.main()
