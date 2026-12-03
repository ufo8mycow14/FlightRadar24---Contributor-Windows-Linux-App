"""Regression and feature tests for FlightRadar24 0.11.0."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs'), str(ROOT / 'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from frw import __version__
from frw.config import ConfigError, DEFAULT, Settings
from frw.features import FILTER_DEFAULT, matches, validate_features, validate_filter
from frw.fr24_display import merge_display_rows
from frw.support import topics

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt
    from PySide6.QtWidgets import (
        QAbstractSpinBox,
        QApplication,
        QComboBox,
        QDialog,
        QFileDialog,
        QLabel,
        QLineEdit,
        QPlainTextEdit,
        QTableWidget,
        QTextEdit,
        QWidget,
    )
    from frw.desktop import FlightRadarWindow, apply_desktop_style
    from frw.native_features import FilterDialog, RuleDialog
    from frw.native_fr24 import Fr24Dialog
    from frw.native_fr24_catalog import Fr24CatalogDialog
    from frw.native_map import NativeMap, _MapCanvas
    from frw.native_updates import UpdateDialog, UpdateManager
    from frw.runtime import Receiver
    QT_AVAILABLE = True
except ImportError:
    QT_AVAILABLE = False


class Fr24DisplayAndFilterRegressionTests(unittest.TestCase):
    def test_fr24_display_normalizes_onground_and_matches_state_filters(self):
        now = 1800000020.0
        records = [
            {
                'fr24_id': 'gnd-1',
                'hex': '7C7799',
                'callsign': 'JST520',
                'lat': -33.946,
                'lon': 151.177,
                'alt': 0,
                'gspeed': 14,
                'onground': 1,
                'squawk': 4215,
                'timestamp': int(now - 2),
            },
            {
                'fr24_id': 'air-1',
                'hex': '8861A2',
                'callsign': 'SIA221',
                'lat': -33.76,
                'lon': 150.92,
                'alt': 31000,
                'gspeed': 458,
                'onground': 0,
                'timestamp': int(now - 3),
            },
            {
                'fr24_id': 'unk-1',
                'hex': 'ABCDEF',
                'callsign': 'UNK1',
                'onground': 2,
                'timestamp': int(now - 4),
            },
        ]
        merged = merge_display_rows([], {'records': records, 'received_at': now - 1}, now=now)
        by_icao = {row['icao']: row for row in merged}
        self.assertIs(by_icao['7C7799'].get('on_ground'), True)
        self.assertIn('on_ground', by_icao['7C7799']['field_times'])
        self.assertEqual(by_icao['7C7799']['field_sources']['on_ground'], 'Flightradar24 API')
        self.assertIs(by_icao['8861A2'].get('on_ground'), False)
        self.assertNotIn('on_ground', by_icao['ABCDEF'])

        ground_filter = validate_filter({'state': 'ground'})
        airborne_filter = validate_filter({'state': 'airborne'})
        self.assertTrue(matches(by_icao['7C7799'], ground_filter))
        self.assertFalse(matches(by_icao['8861A2'], ground_filter))
        self.assertTrue(matches(by_icao['8861A2'], airborne_filter))
        self.assertFalse(matches(by_icao['7C7799'], airborne_filter))
        self.assertFalse(matches(by_icao['ABCDEF'], ground_filter))

    def test_display_source_filters_support_local_only_and_fr24_api_without_alert_leakage(self):
        local_adsb = {'icao': '7C0001', 'callsign': 'QFA1', 'data_source': 'ADS-B'}
        local_modes = {'icao': '7C0002', 'callsign': 'VOZ2', 'data_source': 'Mode S'}
        api_row = {'icao': '8861A2', 'callsign': 'SIA221', 'source': 'fr24-api', 'data_source': 'Flightradar24 API'}

        only_local = validate_filter({'source': 'Local receiver only'})
        only_api = validate_filter({'source': 'Flightradar24 API'})
        self.assertEqual([r['icao'] for r in (local_adsb, local_modes, api_row) if matches(r, only_local)],
                         ['7C0001', '7C0002'])
        self.assertEqual([r['icao'] for r in (local_adsb, local_modes, api_row) if matches(r, only_api)],
                         ['8861A2'])

        # Alert rules evaluate local receiver observations only, so Flightradar24 API source in an alert rule must be rejected.
        bad_rule = {
            'id': 'api-rule',
            'name': 'Invalid API alert',
            'enabled': True,
            'filter': {**FILTER_DEFAULT, 'source': 'Flightradar24 API'},
            'channels': ['in_app'],
            'cooldown_seconds': 300,
            'include_playback': False,
        }
        with self.assertRaises(ConfigError):
            validate_features({'rules': [bad_rule]})

    def test_setup_info_help_hardware_and_version_headers_stay_synchronized(self):
        setup_info = (ROOT / 'installer' / 'Setup-Info.txt').read_text(encoding='utf-8')
        self.assertIn('0BDA:2832', setup_info)

        hw_topic = next(t for t in topics() if t['id'] == 'hardware')
        self.assertIn('0BDA:2832', json.dumps(hw_topic))

        check_source = (ROOT / 'scripts' / 'check-source.py').read_text(encoding='utf-8')
        self.assertIn('test_reception_quality', check_source)
        self.assertIn('test_release_0110', check_source)

        for rel_path, stale in (
            ('src/frw/native_map.py', 'FlightRadar24-Windows/0.1'),
            ('src/frw/activity.py', 'FlightRadar24-Community/0.3.0'),
            ('src/frw/server.py', "server_version = 'FlightRadar24/0.1'"),
        ):
            text = (ROOT / rel_path).read_text(encoding='utf-8')
            self.assertNotIn(stale, text, rel_path)


@unittest.skipUnless(QT_AVAILABLE, 'PySide6 required for desktop regression tests')
class DesktopUiAndAccessibilityRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_desktop_style(cls.app)

    def _wait(self, predicate, timeout=4.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail('Timed out waiting for desktop condition')

    def test_fr24_dialog_bounds_editable_with_overlay_off_and_map_bounds_fill(self):
        class OverlayStub:
            def __init__(self):
                self.value = {
                    'enabled': False,
                    'endpoint': 'full',
                    'interval_seconds': 60,
                    'bounds': '-35,-30,138,140',  # invalid north <= south saved or left in UI
                    'limit': 20,
                    'has_token': True,
                }

            def preferences(self):
                return dict(self.value)

            def configure(self, settings, token=None):
                from frw.fr24_api import validate_api_settings
                validated = validate_api_settings(settings)
                self.value = {**validated, 'has_token': self.value['has_token'] if token is None else bool(token)}

        overlay = OverlayStub()
        dialog = Fr24Dialog(
            overlay,
            bounds_provider=lambda: (-33.65, -34.25, 150.75, 151.55),
        )
        try:
            # Even with live overlay unchecked, use_bounds and bounds spinboxes are editable so users are never trapped.
            self.assertFalse(dialog.endpoint.isEnabled())
            self.assertTrue(dialog.use_bounds.isEnabled())
            self.assertTrue(all(ctrl.isEnabled() for ctrl in dialog.bounds.values()))
            self.assertTrue(hasattr(dialog, 'map_bounds_button'))
            dialog.map_bounds_button.click()
            self.assertTrue(dialog.use_bounds.isChecked())
            self.assertAlmostEqual(dialog.bounds['north'].value(), -33.65, places=2)
            self.assertAlmostEqual(dialog.bounds['south'].value(), -34.25, places=2)
            self.assertAlmostEqual(dialog.bounds['west'].value(), 150.75, places=2)
            self.assertAlmostEqual(dialog.bounds['east'].value(), 151.55, places=2)
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
            self.assertEqual(overlay.value['bounds'], '-33.65,-34.25,150.75,151.55')
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_window_mixed_counts_ampersand_tabs_contrast_and_zero_unlabelled_controls(self):
        with tempfile.TemporaryDirectory(prefix='frw-reg0110-', ignore_cleanup_errors=True) as tmp:
            ui_ini = QSettings(str(Path(tmp) / 'ui.ini'), QSettings.Format.IniFormat)
            settings_obj = Settings(Path(tmp))
            settings_obj.save({**DEFAULT, 'autostart_receiver': False, 'latitude': -33.9461, 'longitude': 151.1772})
            receiver = Receiver(settings_obj, ROOT / 'work' / 'runtime')
            try:
                with patch.object(_MapCanvas, '_pump_tiles'), patch('frw.desktop.QSettings', return_value=ui_ini):
                    win = FlightRadarWindow(receiver)
                    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
                    win.resize(1380, 860)
                    win.show()
                    win.timer.stop()
                    win.activation_timer.stop()
                    self._wait(lambda: win.feature_model.loaded and bool(win.last_status) and not win._poll_pending)

                    # 1. Tab titles escape literal ampersands ('&&') so Qt never eats '& ' as a space accelerator
                    main_tabs = [win.tabs.tabText(i) for i in range(win.tabs.count())]
                    self.assertIn('Receiver && settings', main_tabs)
                    sub_tabs = [win.pages.tabs.tabText(i) for i in range(win.pages.tabs.count())]
                    self.assertIn('Data && settings', sub_tabs)
                    self.assertIn('Logs && diagnostics', sub_tabs)
                    self.assertIn('Storage && alerts', sub_tabs)

                    # 2. Stylesheet defines visible QCheckBox::indicator border
                    sheet = self.app.styleSheet()
                    self.assertIn('QCheckBox::indicator', sheet)
                    self.assertIn('border:', sheet.split('QCheckBox::indicator', 1)[1])

                    # 3. Airspace filter_status denominator includes merged FR24 API aircraft and ground state shows in table
                    now = time.time()
                    fake_snap = {
                        'state': 'receiving',
                        'input': 'usb',
                        'aircraft': [
                            {'icao': '7C6B2A', 'callsign': 'QFA431', 'latitude': -33.98, 'longitude': 151.12, 'altitude': 18500, 'seen': 1.0, 'last_seen': now - 1, 'data_source': 'ADS-B'},
                            {'icao': '7C48E1', 'callsign': 'VOZ812', 'latitude': -33.89, 'longitude': 151.28, 'altitude': 9400, 'seen': 1.0, 'last_seen': now - 1, 'data_source': 'ADS-B'},
                        ],
                        'messages': 500,
                        'messages_per_second': 12.0,
                        'feeder': {'state': 'stopped', 'monitor': {}},
                    }
                    api_snap = {
                        'records': [
                            {'fr24_id': 'f1', 'hex': '7C7799', 'callsign': 'JST520', 'lat': -33.946, 'lon': 151.177, 'alt': 0, 'gspeed': 14, 'onground': 1, 'timestamp': int(now - 2)},
                            {'fr24_id': 'f2', 'hex': '8861A2', 'callsign': 'SIA221', 'lat': -33.76, 'lon': 150.92, 'alt': 31000, 'gspeed': 458, 'onground': 0, 'timestamp': int(now - 2)},
                        ],
                        'received_at': now - 1,
                        'enabled': True,
                        'status': 'API updated',
                    }
                    with patch.object(receiver, 'snapshot', return_value=fake_snap), patch.object(
                        win.fr24_overlay, 'snapshot', return_value=api_snap
                    ):
                        win.poll()
                        self._wait(lambda: not win._poll_pending)
                        self.assertTrue(win.filter_status.text().startswith('4 / 4 aircraft shown'), win.filter_status.text())
                        self.assertIn('2 FR24 API', win.filter_status.text())
                        # Check JST520 Position column reflects On ground · FR24 API
                        positions = {
                            win.table.item(r, 0).text(): win.table.item(r, 10).text()
                            for r in range(win.table.rowCount())
                        }
                        self.assertEqual(positions['JST520'], 'On ground · FR24 API')
                        self.assertEqual(positions['SIA221'], 'FR24 API')

                    # 4. Accessibility audit: zero unlabelled interactive controls across main window & dialogs
                    def unlabelled_in(root: QWidget, scope: str) -> list[str]:
                        target_types = (QLineEdit, QComboBox, QAbstractSpinBox, QPlainTextEdit, QTextEdit, QTableWidget)
                        buddies = {lbl.buddy(): lbl.text().strip() for lbl in root.findChildren(QLabel) if lbl.buddy() is not None}
                        missing = []
                        for ctrl in root.findChildren(QWidget):
                            if not isinstance(ctrl, target_types):
                                continue
                            if isinstance(ctrl, QLineEdit) and ctrl.parent() and isinstance(ctrl.parent(), QAbstractSpinBox):
                                continue
                            acc = ctrl.accessibleName().strip()
                            ph = ctrl.placeholderText().strip() if hasattr(ctrl, 'placeholderText') else ''
                            tip = ctrl.toolTip().strip()
                            bud = buddies.get(ctrl, '')
                            if not (acc or bud or ph or tip):
                                missing.append(f'{scope}:{type(ctrl).__name__}:{ctrl.objectName()}')
                        return missing

                    missing = unlabelled_in(win, 'FlightRadarWindow')
                    for dlg_name, dlg in (
                        ('Fr24Dialog', Fr24Dialog(win.fr24_overlay, win)),
                        ('Fr24CatalogDialog', Fr24CatalogDialog(win.fr24_overlay, win)),
                        ('FilterDialog', FilterDialog(win.feature_model, win)),
                        ('RuleDialog', RuleDialog(parent=win)),
                        ('UpdateDialog', UpdateDialog(win.updater, win)),
                    ):
                        missing.extend(unlabelled_in(dlg, dlg_name))
                        dlg.close()
                        dlg.deleteLater()
                    self.assertEqual(missing, [])

                    win.close()
                    self._wait(lambda: win._can_close, timeout=5.0)
                    win.dispatcher.pool.shutdown(wait=True)
                    win.dispatcher.mutations.shutdown(wait=True)
                    win.deleteLater()
                    self.app.processEvents()
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            finally:
                receiver.stop()
                receiver.log.close()

    def test_catalog_browser_map_bounds_and_in_memory_find(self):
        overlay = Mock()
        overlay.preferences.return_value = {'limit': 25, 'bounds': ''}
        overlay.request_json.return_value = {
            'data': [
                {'fr24_id': '39f10001', 'callsign': 'QFA431', 'orig_iata': 'SYD', 'dest_iata': 'MEL'},
                {'fr24_id': '39f10002', 'callsign': 'VOZ812', 'orig_iata': 'BNE', 'dest_iata': 'SYD'},
            ]
        }
        dlg = Fr24CatalogDialog(overlay, bounds_provider=lambda: (-33.5, -34.4, 150.6, 151.8))
        try:
            dlg.endpoint.setCurrentIndex(dlg.endpoint.findData('live_full'))
            self.assertIsNotNone(dlg.map_bounds_button)
            self.assertTrue(dlg.map_bounds_button.isEnabled())
            dlg.map_bounds_button.click()
            self.assertEqual(dlg.fields['bounds'].text(), '-33.5,-34.4,150.6,151.8')
            dlg.run_query()
            self._wait(lambda: not dlg.busy)
            overlay.request_json.assert_called_once_with(
                '/live/flight-positions/full',
                {'bounds': '-33.5,-34.4,150.6,151.8', 'limit': '25'},
            )
            dlg.find_edit.setText('VOZ812')
            self.assertEqual(dlg.output.textCursor().selectedText(), 'VOZ812')
            dlg.find_edit.setText('SYD')
            self.assertEqual(dlg.output.textCursor().selectedText(), 'SYD')
            self.assertTrue(dlg.find_next())
            dlg.find_edit.setText('NONEXISTENT_TOKEN')
            self.assertFalse(dlg.find_next())
            self.assertIn('No match', dlg.status.text())
        finally:
            dlg.close()
            self.assertEqual(dlg.output.toPlainText(), '')
            dlg.deleteLater()

    def test_aircraft_details_copy_summary_local_only_and_redacts_api_and_coordinates(self):
        from frw.native_details import NativeAircraftDetails
        details = NativeAircraftDetails()
        details.resize(400, 820)
        details.show()
        try:
            self.assertFalse(details.copy_button.isEnabled())
            self.app.clipboard().setText('untouched')
            # API-only aircraft must never enable clipboard export
            details.set_detail({
                'icao': '8861A2',
                'callsign': 'SIA221',
                'source': 'fr24-api',
                'data_source': 'Flightradar24 API',
                'fr24_data': {'reg': '9V-SKP'},
            }, 'fr24-api')
            self.assertFalse(details.copy_button.isEnabled())
            self.assertEqual(details.copy_summary(), '')
            self.assertEqual(self.app.clipboard().text(), 'untouched')

            # Local receiver aircraft with supplemental FR24 data copies only local telemetry (no coordinates, no FR24 fields)
            details.set_detail({
                'icao': '7C6B2A',
                'callsign': 'QFA431',
                'data_source': 'ADS-B',
                'latitude': -33.981234,
                'longitude': 151.123456,
                'distance_nm': 4.2,
                'altitude_baro': 18500,
                'groundspeed': 342.0,
                'track': 212.0,
                'vertical_rate': 1250,
                'squawk': '1200',
                'on_ground': False,
                'fr24_data': {'reg': 'VH-VXP', 'orig_iata': 'SYD'},
            }, 'usb')
            self.assertTrue(details.copy_button.isEnabled())
            details.copy_button.click()
            copied = self.app.clipboard().text()
            self.assertIn('QFA431 (ICAO24 7C6B2A)', copied)
            self.assertIn('18,500 ft', copied)
            self.assertIn('342 kt', copied)
            self.assertNotIn('VH-VXP', copied)
            self.assertNotIn('-33.981234', copied)
            self.assertNotIn('151.123456', copied)
        finally:
            details.close()
            details.deleteLater()

    def test_native_map_visible_bounds_accounts_for_overlays_and_zoom(self):
        with patch.object(_MapCanvas, '_pump_tiles'):
            m = NativeMap()
            m.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            m.resize(1200, 800)
            m.show()
            try:
                m.canvas.set_center(-33.9461, 151.1772, zoom=9)
                m.canvas.bottom_reserved = 0
                n_full, s_full, w_full, e_full = m.visible_bounds()
                m.canvas.bottom_reserved = 280
                n_res, s_res, w_res, e_res = m.visible_bounds()
                self.assertEqual(n_full, n_res)
                self.assertGreater(s_res, s_full)  # Bottom drawer raises visible southern edge
                self.assertLess(w_res, 151.1772)
                self.assertGreater(e_res, 151.1772)
                m.canvas.set_center(0.0, 0.0, zoom=1)
                n_world, s_world, w_world, e_world = m.visible_bounds()
                self.assertEqual((w_world, e_world), (-180.0, 180.0))
                self.assertGreater(n_world, s_world)
            finally:
                m.close()
                m.deleteLater()


if __name__ == '__main__':
    unittest.main()
