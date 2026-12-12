"""Detached native aircraft details retains live data and API inspections."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs'),
               str(ROOT / 'work/applibs'), str(ROOT / 'tests')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from importlib.util import find_spec

if find_spec('PySide6') is None:
    QT_AVAILABLE = False
else:
    from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt, QRect
    from PySide6.QtWidgets import QApplication
    from frw.desktop import FlightRadarWindow
    from frw.native_map import _MapCanvas
    from test_desktop import FakeReceiver
    QT_AVAILABLE = True


@unittest.skipUnless(QT_AVAILABLE, 'PySide6 is required for the native desktop')
class DetachedDetailsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        self.fail('Timed out waiting for detached details update')

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='frw-detached-details-')
        self.receiver = FakeReceiver(self.directory.name)
        self.tile_patch = patch.object(_MapCanvas, '_pump_tiles')
        self.tile_patch.start()
        self.socket_patch = patch.object(socket.socket, 'bind',
                                         side_effect=AssertionError('Unexpected listening socket'))
        self.socket_patch.start()
        self.settings = QSettings(str(Path(self.directory.name) / 'ui.ini'),
                                  QSettings.Format.IniFormat)
        self.settings_patch = patch('frw.desktop.QSettings', return_value=self.settings)
        self.settings_patch.start()
        self.window = FlightRadarWindow(self.receiver)
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.window.show()
        self.window.timer.stop()
        self.window.activation_timer.stop()
        self.wait_for(lambda: bool(self.window.last_status) and not self.window._poll_pending)

    def tearDown(self):
        self.receiver.shutdown_failures = 0
        self.window.close()
        self.wait_for(lambda: self.window._can_close, timeout=6)
        self.window.deleteLater()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.socket_patch.stop()
        self.tile_patch.stop()
        self.settings_patch.stop()
        self.directory.cleanup()

    def test_floating_details_reuses_widget_and_docks_on_window_close(self):
        self.window.select_aircraft('A00001')
        self.wait_for(lambda: self.window.details.snapshot.get('icao') == 'A00001')
        details_panel = self.window.details_panel
        details = self.window.details

        self.window._set_details_detached(True)
        floating = self.window.aircraft_details_window
        self.assertIs(floating.widget(), details_panel)
        self.assertIs(details_panel.findChild(type(details)), details)
        self.assertTrue(details.is_detached)

        floating.close()
        self.app.processEvents()
        self.assertIsNone(self.window.aircraft_details_window)
        self.assertIs(details_panel.parentWidget(), self.window.details_dock)
        self.assertFalse(self.window.details_dock.isFloating())
        self.assertFalse(details.is_detached)
        self.assertEqual(details.snapshot.get('icao'), 'A00001')
        self.assertFalse(self.window._details_detached_preference)

    def test_api_inspection_uses_live_panel_and_real_selection_replaces_it(self):
        detail_calls = len(self.receiver.work_threads)
        inspection = {
            'source': 'api-data',
            'data_source': 'OpenSky',
            'callsign': 'API123',
            'latitude': 47.4,
            'longitude': -122.3,
            'api_data': {'positions': [{'provider': 'OpenSky', 'received_at': 1700000000,
                                        'row': {'callsign': 'API123'}}]},
        }
        self.window._show_api_data_inspection(inspection)
        self.app.processEvents()
        self.assertEqual(self.window.details.snapshot.get('source'), 'api-data')
        self.assertEqual(len(self.receiver.work_threads), detail_calls)

        self.window._set_details_detached(True)
        self.assertIs(self.window.aircraft_details_window.widget(), self.window.details_panel)
        self.assertTrue(self.window.details_panel.isVisible())

        self.window.select_aircraft('A00001')
        self.wait_for(lambda: self.window.details.snapshot.get('icao') == 'A00001')
        self.assertFalse(self.window._api_details_active)
        self.assertIs(self.window.aircraft_details_window.widget(), self.window.details_panel)

    def test_saved_detach_preference_reopens_on_primary_screen_if_saved_monitor_is_missing(self):
        self.window._details_detached_preference = True
        self.settings.setValue('details/detachedScreen', 'monitor-that-is-not-connected')
        self.settings.setValue('details/detachedGeometry', b'invalid geometry')
        self.window.select_aircraft('A00001')

        floating = self.window.aircraft_details_window
        self.assertIsNotNone(floating)
        self.assertIs(floating.widget(), self.window.details_panel)
        self.assertIs(floating.screen(), QApplication.primaryScreen())
        self.assertTrue(floating.frameGeometry().intersects(floating.screen().availableGeometry()))

    def test_floating_acars_size_and_frame_restore_without_expansion(self):
        dock = self.window.acars_dock
        dock.setFloating(True)
        dock.setGeometry(80, 70, 340, 310)
        dock.show()
        self.app.processEvents()
        saved = dock.frameGeometry()
        self.window._save_ui_state()

        dock.setGeometry(190, 160, 510, 460)
        self.app.processEvents()
        self.window._restore_dock_placements()
        restored = dock.frameGeometry()

        self.assertEqual(restored.size(), saved.size())
        self.assertEqual(restored.topLeft(), saved.topLeft())
        self.assertLessEqual(abs(restored.width() - 340), 8)

    def test_secondary_monitor_frame_is_preserved_when_still_connected(self):
        class Screen:
            def __init__(self, name, area):
                self._name = name
                self._area = area

            def name(self):
                return self._name

            def availableGeometry(self):
                return self._area

        primary = Screen('primary', QRect(0, 0, 1280, 800))
        secondary = Screen('left-monitor', QRect(-800, 0, 800, 800))
        saved = QRect(-780, 50, 340, 710)
        restored, target = self.window._normalise_dock_frame(saved, [primary, secondary], 'left-monitor')

        self.assertEqual(restored, saved)
        self.assertIs(target, secondary)

    def test_offscreen_fallback_keeps_narrow_size_and_clamps_to_primary(self):
        class Screen:
            def name(self):
                return 'primary'

            def availableGeometry(self):
                return QRect(0, 0, 1280, 800)

        screen = Screen()
        saved = QRect(-1200, 100, 340, 710)
        restored, target = self.window._normalise_dock_frame(saved, [screen], 'missing-monitor')

        self.assertIs(target, screen)
        self.assertEqual(restored.size(), saved.size())
        self.assertTrue(screen.availableGeometry().contains(restored))


if __name__ == '__main__':
    unittest.main()
