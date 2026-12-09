"""Tests for native aircraft detail layout settings and editor behavior."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "work" / "desktoplibs")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication
    from frw.native_detail_layout import (
        AircraftDetailLayoutDialog,
        default_layout,
        load_layout,
        normalize_layout,
        save_layout,
    )
except ImportError as exc:
    QApplication = None
    QT_IMPORT_ERROR = str(exc)
else:
    QT_IMPORT_ERROR = ""


CATALOG = [
    {"id": "identity", "title": "Identity", "fields": [
        {"id": "icao", "label": "ICAO24"},
        {"id": "callsign", "label": "Callsign"},
    ]},
    {"id": "api", "title": "API data", "fields": [
        {"id": "flight_origin", "label": "Origin"},
        {"id": "flight_destination", "label": "Destination"},
    ]},
]


@unittest.skipIf(QApplication is None, "PySide6 unavailable: " + QT_IMPORT_ERROR)
class NativeAircraftDetailLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_new_api_fields_are_visible_and_do_not_reset_existing_customization(self):
        layout = default_layout(CATALOG)
        layout["sections"]["api"]["fields"]["flight_origin"].update(
            visible=False, order=4, label="Departing from",
        )
        later_catalog = [CATALOG[0], {"id": "api", "title": "API data", "fields": [
            *CATALOG[1]["fields"], {"id": "flight_status", "label": "Flight status"},
        ]}]
        normalized = normalize_layout(layout, later_catalog)
        api = normalized["sections"]["api"]["fields"]
        self.assertFalse(api["flight_origin"]["visible"])
        self.assertEqual(api["flight_origin"]["label"], "Departing from")
        self.assertTrue(api["flight_status"]["visible"])
        self.assertGreater(api["flight_status"]["order"], api["flight_origin"]["order"])

    def test_unknown_fields_are_preserved_when_not_in_current_aircraft_catalog(self):
        layout = default_layout(CATALOG)
        layout["sections"]["api"]["fields"]["provider_specific"] = {
            "visible": True, "order": 9, "label": "Provider field",
        }
        normalized = normalize_layout(layout, CATALOG)
        self.assertEqual(normalized["sections"]["api"]["fields"]["provider_specific"]["label"], "Provider field")

    def test_custom_group_keeps_original_source_field_references(self):
        layout = default_layout(CATALOG)
        layout["custom_groups"] = {
            "custom-arrivals": {
                "title": "Flight board",
                "visible": True,
                "order": 4,
                "fields": [
                    {"section_id": "identity", "field_id": "callsign", "visible": True, "order": 0, "label": "Flight"},
                    {"section_id": "api", "field_id": "flight_origin", "visible": True, "order": 1, "label": "From"},
                ],
            },
        }
        normalized = normalize_layout(layout, CATALOG)
        self.assertEqual(normalized["custom_groups"]["custom-arrivals"]["fields"][1]["section_id"], "api")
        self.assertEqual(normalized["custom_groups"]["custom-arrivals"]["fields"][1]["field_id"], "flight_origin")
        dialog = AircraftDetailLayoutDialog(CATALOG, normalized)
        custom_group = next(
            dialog.tree.topLevelItem(index)
            for index in range(dialog.tree.topLevelItemCount())
            if dialog.tree.topLevelItem(index).data(0, Qt.ItemDataRole.UserRole) == ("custom_group", "custom-arrivals")
        )
        self.assertEqual(custom_group.child(0).data(0, Qt.ItemDataRole.UserRole),
                         ("custom_field", "custom-arrivals", "identity", "callsign"))
        self.assertEqual(custom_group.child(1).text(2), "From")
        self.assertEqual(dialog.layout_config()["custom_groups"]["custom-arrivals"]["fields"][1]["label"], "From")

    def test_layout_persists_with_isolated_settings(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings = QSettings(str(Path(temporary) / "ui.ini"), QSettings.Format.IniFormat)
            layout = default_layout(CATALOG)
            layout["columns"] = 2
            layout["density"] = "compact"
            layout["text_size"] = "extra_large"
            layout["sections"]["api"]["visible"] = False
            save_layout(layout, settings)
            restored = load_layout(settings, CATALOG)
        self.assertEqual(restored["columns"], 2)
        self.assertEqual(restored["density"], "compact")
        self.assertEqual(restored["text_size"], "extra_large")
        self.assertFalse(restored["sections"]["api"]["visible"])

    def test_invalid_text_size_falls_back_to_standard(self):
        layout = default_layout(CATALOG)
        layout["text_size"] = "machine-font-install"
        normalized = normalize_layout(layout, CATALOG)
        self.assertEqual(normalized["text_size"], "standard")

    def test_adaptive_columns_are_default_and_saved_numeric_choice_is_preserved(self):
        self.assertEqual(default_layout(CATALOG)["columns"], "auto")
        for count in (1, 2, 3):
            layout = default_layout(CATALOG)
            layout["columns"] = count
            self.assertEqual(normalize_layout(layout, CATALOG)["columns"], count)
        invalid = default_layout(CATALOG)
        invalid["columns"] = 4
        self.assertEqual(normalize_layout(invalid, CATALOG)["columns"], "auto")

    def test_editor_updates_visibility_custom_label_and_field_order(self):
        dialog = AircraftDetailLayoutDialog(CATALOG, default_layout(CATALOG))
        identity = dialog.tree.topLevelItem(0)
        self.assertEqual(identity.data(0, Qt.ItemDataRole.UserRole), ("section", "identity"))
        first = identity.child(0)
        first.setCheckState(0, Qt.CheckState.Unchecked)
        identity.child(1).setText(2, "Aircraft ident")
        dialog.tree.setCurrentItem(identity.child(1))
        dialog._move(-1)
        result = dialog.layout_config()["sections"]["identity"]
        self.assertEqual(result["fields"]["icao"]["order"], 1)
        self.assertFalse(result["fields"]["icao"]["visible"])
        self.assertEqual(result["fields"]["callsign"]["label"], "Aircraft ident")

    def test_reset_restores_defaults_and_cancel_never_persists(self):
        layout = default_layout(CATALOG)
        layout["sections"]["identity"]["visible"] = False
        dialog = AircraftDetailLayoutDialog(CATALOG, layout)
        dialog._reset()
        self.assertTrue(dialog.layout_config()["sections"]["identity"]["visible"])
        self.assertEqual(dialog.layout_config()["columns"], "auto")
        self.assertEqual(dialog.layout_config()["text_size"], "standard")
        dialog.reject()
        self.assertEqual(dialog.result(), QDialogRejected)


QDialogRejected = 0

if __name__ == "__main__":
    unittest.main()
