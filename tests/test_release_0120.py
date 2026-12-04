"""Regression and acceptance tests for FlightRadar24 0.12.0."""
from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / 'src'),
    str(ROOT / 'work' / 'desktoplibs'),
    str(ROOT / 'work' / 'applibs'),
    str(ROOT / 'work' / 'pythonlibs'),
]

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QListWidgetItem

from frw.activity import HistoryStore
from frw.aircraft import Aircraft
from frw.config import DEFAULT, Settings
from frw.conflicts import evaluate_conflicts
from frw.desktop import AircraftWindow, FlightRadarWindow, apply_desktop_style
from frw.features import FEATURE_DEFAULT
from frw.native_map import NativeMap
from frw.native_pages import NativePages
from frw.native_updates import UpdateDialog, UpdateManager
from frw.runtime import Receiver
from frw.updates import parse_release
from test_updates import release_fixture


class InstallerAndTaskbarIconRegressionTests(unittest.TestCase):
    def test_iss_guards_icons_from_isolated_installs_refreshes_cache_and_sets_setup_icon(self):
        iss = (ROOT / 'installer' / 'FlightRadar24.iss').read_text(encoding='utf-8')
        icon_section = iss.split('[Icons]', 1)[1].split('\n[', 1)[0]
        icon_lines = [line.strip() for line in icon_section.splitlines() if line.strip().startswith('Name:')]
        self.assertEqual(len(icon_lines), 2)
        for line in icon_lines:
            self.assertIn('Check:', line, f'Missing Check guard on [Icons] entry: {line}')
        self.assertIn('not IsIsolatedInstall', icon_lines[0])
        self.assertIn('ShouldCreateDesktopIcon', icon_lines[1])
        self.assertIn('SHChangeNotify', iss)
        self.assertIn('SetupIconFile=', iss)

    def test_top_level_windows_and_practice_set_explicit_window_icon(self):
        app = QApplication.instance() or QApplication([])
        apply_desktop_style(app)
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(Path(tmp))
            receiver = Receiver(settings, ROOT / 'work' / 'runtime')
            window = FlightRadarWindow(receiver)
            try:
                self.assertFalse(window.windowIcon().isNull())
                # Window must carry its own icon (not only fallback) and expose tray menu
                self.assertTrue(hasattr(window, '_tray_menu'))
                self.assertIsNotNone(window._tray_menu)
                action_texts = [a.text() for a in window._tray_menu.actions() if a.text()]
                self.assertTrue(any('Show FlightRadar24' in t for t in action_texts), action_texts)
                self.assertTrue(any('Start receiver' in t for t in action_texts), action_texts)
                self.assertTrue(any('Stop receiver' in t for t in action_texts), action_texts)
                self.assertTrue(any('Quit' in t for t in action_texts), action_texts)
                detached = AircraftWindow(window)
                try:
                    self.assertFalse(detached.windowIcon().isNull())
                finally:
                    detached.close()
            finally:
                window._can_close = True
                window.pages.stop_polling()
                window.fr24_overlay.close()
                if window.updater:
                    window.updater.finish()
                window.dispatcher.finish()
                receiver.log.close()
                window.close()
        launcher_text = (ROOT / 'src' / 'launcher.py').read_text(encoding='utf-8')
        self.assertIn('setWindowIcon', launcher_text)


class MapPagesAndWebUiRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_desktop_style(cls.app)

    def test_map_scale_respects_aviation_and_metric_units_and_vector_controls_and_keys(self):
        widget = NativeMap()
        widget.resize(900, 600)
        widget.update_aircraft(
            [{'icao': '7C0001', 'callsign': 'QFA1', 'latitude': -34.8, 'longitude': 138.7}],
            {**DEFAULT, 'latitude': -34.92, 'longitude': 138.60},
        )
        widget.canvas.zoom = 8
        try:
            # Aviation mode (default) must report NM scale bar, metric mode must report km/m
            self.assertIn('NM', widget.canvas._scale_bar_spec()[1])
            widget.set_display({'units': 'metric'})
            metric_label = widget.canvas._scale_bar_spec()[1]
            self.assertTrue(metric_label.endswith('km') or metric_label.endswith('m'), metric_label)
            # Home & Fit buttons must use crisp vector icons (not tofu Unicode symbols)
            self.assertFalse(widget.home_button.icon().isNull())
            self.assertFalse(widget.fit_button.icon().isNull())
            # Keyboard Home centres antenna; Key_0 fits aircraft
            widget.canvas.set_center(0.0, 0.0, zoom=4)
            widget.canvas.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Home, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(widget.canvas.zoom, 9)
            widget.canvas.set_center(0.0, 0.0, zoom=2)
            widget.canvas.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_0, Qt.KeyboardModifier.NoModifier))
            self.assertEqual(widget.canvas.zoom, 9)
        finally:
            widget.close()

    def test_native_pages_high_contrast_banner_log_filtering_and_usb_double_click(self):
        logs = [
            {'time': '2026-12-04T01:00:00', 'source': 'app', 'message': 'Receiver started'},
            {'time': '2026-12-04T01:00:01', 'source': 'decoder', 'message': 'dump1090 locked RTL2832U'},
            {'time': '2026-12-04T01:00:02', 'source': 'fr24feed', 'message': 'ping 1'},
        ]
        pages = NativePages(lambda path, data, cb: cb(logs if path == '/api/logs' else DEFAULT, None))
        try:
            pages._notify('Error message', True)
            err_style = pages.banner.styleSheet().lower()
            self.assertNotIn('#b42318', err_style)
            self.assertIn('#ffb2a8', err_style)
            pages._notify('Success message', False)
            ok_style = pages.banner.styleSheet().lower()
            self.assertNotIn('#08776a', ok_style)
            self.assertIn('#96d8b3', ok_style)

            # Log source filter, search box, and copy button
            pages.refresh_logs()
            self.assertIn('dump1090 locked', pages.log_output.toPlainText())
            self.assertIn('ping 1', pages.log_output.toPlainText())
            dec_idx = pages.log_source_filter.findData('decoder')
            self.assertGreaterEqual(dec_idx, 0)
            pages.log_source_filter.setCurrentIndex(dec_idx)
            self.assertIn('dump1090 locked', pages.log_output.toPlainText())
            self.assertNotIn('ping 1', pages.log_output.toPlainText())
            pages.log_source_filter.setCurrentIndex(0)
            pages.log_search.setText('ping')
            self.assertIn('ping 1', pages.log_output.toPlainText())
            self.assertNotIn('dump1090 locked', pages.log_output.toPlainText())
            pages.copy_logs_button.click()
            self.assertIn('ping 1', QApplication.clipboard().text())

            # Double-clicking a scanned USB device selects its index
            item = QListWidgetItem('RTL2832U · OK')
            item.setData(Qt.ItemDataRole.UserRole, 1)
            pages.device_list.addItem(item)
            pages.device_list.setCurrentItem(item)
            pages.device_list.itemDoubleClicked.emit(item)
            self.assertEqual(pages.fields['device'].text(), '1')
        finally:
            pages.stop_polling()
            pages.close()

    def test_update_dialog_exposes_release_notes_button_and_web_ui_fixes(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = UpdateManager(Path(tmp), enabled=True)
            manager.timer.stop()
            manager._next_due_poll = float('inf')
            dialog = UpdateDialog(manager)
            try:
                self.assertTrue(hasattr(dialog, 'notes_button'))
                self.assertFalse(dialog.notes_button.isEnabled())
                manager.release = parse_release(release_fixture('0.12.0'), '0.11.0')
                dialog.refresh()
                self.assertTrue(dialog.notes_button.isEnabled())
            finally:
                dialog.reject()
                manager.finish()
                manager.pool.shutdown(wait=True)

        app_js = (ROOT / 'src' / 'frw' / 'web' / 'app.js').read_text(encoding='utf-8')
        index_html = (ROOT / 'src' / 'frw' / 'web' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('filteredAircraft', app_js)
        self.assertIn('\\uFEFF', app_js)
        self.assertIn('lastLogsText', app_js)
        self.assertIn('0BDA:2832', index_html)


class OptimisationEquivalenceTests(unittest.TestCase):
    def test_history_store_batched_aggregation_and_out_of_order_aircraft_history(self):
        config = {
            **FEATURE_DEFAULT,
            'history_enabled': True,
            'storage_mb': 16,
            'retention_days': 7,
            'sample_seconds': 5,
            'airports': [{'code': 'YPAD', 'name': 'Adelaide', 'latitude': -34.945, 'longitude': 138.53, 'radius_nm': 15.0}],
        }
        now = 1796100000.0
        obs = [
            (now + i, 'live', {
                'icao': '7C0100', 'callsign': 'QFA10', 'latitude': -34.94, 'longitude': 138.53,
                'altitude': 4000 + i * 100, 'groundspeed': 220 + i, 'track': 90, 'data_source': 'ADS-B',
                'callsign_received': now + i,
            })
            for i in range(6)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryStore(Path(tmp))
            store.write(obs, [], config, (-34.92, 138.60))
            rep = store.report(config, hours=24, mode='live', now=now + 20)
            self.assertEqual(rep['summary']['messages'], 6)
            self.assertEqual(rep['summary']['max_alt'], 4500)
            self.assertEqual(rep['airports'][0]['encounters'], 1)

        tracker = Aircraft({**DEFAULT, 'latitude': -34.92, 'longitude': 138.60, 'aircraft_ttl': 300})
        t0 = 1796200000.0
        tracker._update('7C0101', {'altitude': 10000, 'df': 17, 'typecode': 11}, t0 + 10)
        tracker._update('7C0101', {'altitude': 9500, 'df': 17, 'typecode': 11}, t0 + 4)  # out-of-order
        times = [p['time'] for p in tracker.rows['7C0101']['_history']]
        self.assertEqual(times, sorted(times))

    def test_conflicts_yellow_short_circuit_matches_red_and_yellow_pairs(self):
        now = 1796300000.0
        base_ft = {k: now - 0.5 for k in ('latitude', 'longitude', 'altitude_baro', 'groundspeed', 'track', 'baro_vertical_rate', 'on_ground')}
        rows = [
            {'icao': '7C1111', 'callsign': 'A1', 'latitude': -35.0, 'longitude': 138.0, 'altitude_baro': 20000.0, 'groundspeed': 400.0, 'track': 90.0, 'baro_vertical_rate': 0.0, 'on_ground': False, 'field_times': dict(base_ft)},
            {'icao': '7C2222', 'callsign': 'A2', 'latitude': -35.0, 'longitude': 138.02, 'altitude_baro': 20000.0, 'groundspeed': 400.0, 'track': 270.0, 'baro_vertical_rate': 0.0, 'on_ground': False, 'field_times': dict(base_ft)},
        ]
        res = evaluate_conflicts(rows, now=now, enabled=True)
        self.assertEqual(res['pairs'], 1)
        self.assertEqual(res['alerts']['7C1111']['level'], 'red')


if __name__ == '__main__':
    unittest.main()
