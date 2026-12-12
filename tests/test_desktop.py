"""Native main-window integration: in-process workers, selection and shutdown."""
from __future__ import annotations

import copy
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs'), str(ROOT / 'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from importlib.util import find_spec

if find_spec('PySide6') is None:
    QT_AVAILABLE = False
else:
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt, QSettings
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from frw.config import DEFAULT
    from frw.planefinder import PlaneFinderService
    from frw.desktop import FlightRadarWindow
    from frw.native_map import _MapCanvas
    QT_AVAILABLE = True


class FakeReceiver:
    def __init__(self, directory):
        self.directory = Path(directory)
        config = copy.deepcopy(DEFAULT)
        config['autostart_receiver'] = False
        self.settings = SimpleNamespace(value=config, directory=self.directory,
                                        public=lambda: {**copy.deepcopy(config), 'has_key': False})
        self.log = SimpleNamespace(snapshot=lambda: [], add=Mock(), close=Mock(), configure=Mock())
        self.feeder = SimpleNamespace(signup_process=None, signup_stop=Mock(),
                                      signup_snapshot=lambda: {'running': False, 'text': ''})
        self.aircraft = SimpleNamespace(detail=self.detail)
        self.planefinder = PlaneFinderService(self.directory)
        self.planefinder_status = self.planefinder.snapshot
        self.thread = None
        self.status_error = False
        self.shutdown_failures = 0
        self.start_entered, self.start_release = threading.Event(), threading.Event()
        self.stop_entered, self.stop_release = threading.Event(), threading.Event()
        self.start_release.set()
        self.stop_release.set()
        self.detail_gates = {}
        self.work_threads = []
        self.status = {'state': 'stopped', 'input': 'usb', 'aircraft': [], 'messages': 0,
                       'messages_per_second': 0, 'feeder': {'state': 'stopped', 'monitor': {}}}
        now = time.time()
        self.details = {icao: {'icao': icao, 'callsign': call, 'altitude_baro': altitude,
                               'latitude': 0, 'longitude': .1, 'last_seen': now,
                               'field_times': {}, 'history': [], 'data_source': 'ADS-B'}
                        for icao, call, altitude in [('A00001', 'FIRST', 10000), ('A00002', 'SECOND', 12000)]}

    def snapshot(self):
        self.work_threads.append(threading.get_ident())
        if self.status_error:
            raise RuntimeError('Synthetic status failure')
        return copy.deepcopy(self.status)

    def detail(self, icao):
        self.work_threads.append(threading.get_ident())
        if icao in self.detail_gates:
            entered, release = self.detail_gates[icao]
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Test detail gate timed out')
        return copy.deepcopy(self.details.get(icao))

    def start(self):
        self.work_threads.append(threading.get_ident())
        self.start_entered.set()
        if not self.start_release.wait(5):
            raise RuntimeError('Test start gate timed out')
        self.status['state'] = 'receiving'

    def stop(self):
        self.work_threads.append(threading.get_ident())
        self.stop_entered.set()
        if not self.stop_release.wait(5):
            raise RuntimeError('Test stop gate timed out')
        if self.shutdown_failures:
            self.shutdown_failures -= 1
            raise RuntimeError('Synthetic stop failure')
        self.status['state'] = 'stopped'


@unittest.skipUnless(QT_AVAILABLE, 'Install PySide6 Essentials to test the native desktop')
class DesktopIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        self.fail('Timed out waiting for native operation')

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='frw-desktop-test-')
        self.receiver = FakeReceiver(self.directory.name)
        self.map_network = patch.object(_MapCanvas, '_pump_tiles')
        self.map_network.start()
        self.no_http = patch.object(socket.socket, 'bind', side_effect=AssertionError('Desktop opened a listening socket'))
        self.no_http.start()
        self.ui_settings = QSettings(str(Path(self.directory.name) / 'ui.ini'), QSettings.Format.IniFormat)
        self.settings_patch = patch('frw.desktop.QSettings', return_value=self.ui_settings)
        self.settings_patch.start()
        self.window = FlightRadarWindow(self.receiver)
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.window.show()
        self.window.timer.stop()
        self.window.activation_timer.stop()
        self.wait_for(lambda: bool(self.window.last_status) and not self.window._poll_pending)

    def tearDown(self):
        self.receiver.shutdown_failures = 0
        self.receiver.start_release.set()
        self.receiver.stop_release.set()
        for entered, release in self.receiver.detail_gates.values():
            release.set()
        self.window.close()
        self.wait_for(lambda: self.window._can_close, timeout=5)
        self.window.deleteLater()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.map_network.stop()
        self.no_http.stop()
        self.settings_patch.stop()
        self.directory.cleanup()

    def refresh(self):
        self.wait_for(lambda: not self.window._poll_pending)
        self.window.poll()
        self.wait_for(lambda: not self.window._poll_pending)

    def test_airframes_lookup_is_explicit_and_retries_from_the_details_panel(self):
        view = next(action.menu() for action in self.window.menuBar().actions()
                    if action.menu() and action.text().replace("&", "") == "View")
        settings = next(action.menu() for action in self.window.menuBar().actions()
                        if action.menu() and action.text().replace('&', '') == 'Settings')
        self.assertIn('Airframes and radio sources…', [action.text() for action in settings.actions()])
        self.assertIn('Data sharing…', [action.text() for action in settings.actions()])
        for action in view.actions():
            self.assertNotRegex(action.text().lower(), 'api|sharing|settings|sources|satellite|journal|connections')
        now = time.time()
        self.window.rows = [
            {"icao": "A00001", "callsign": "FIRST", "seen": 0, "last_seen": now, "first_seen": now - 10},
            {"icao": "A00002", "callsign": "SECOND", "seen": 0, "last_seen": now, "first_seen": now - 20},
        ]
        self.window._merged_rows = None
        self.window.last_status = {
            "state": "receiving", "input": "usb",
            "airframes": {"lookup_enabled": True, "lookup_revision": 4},
        }
        requests, details = [], []

        def invoke(path, data, callback):
            if path.startswith("/api/aircraft/") and path.endswith("/enrichment"):
                requests.append((path, data, callback))
            else:
                details.append(path)
                icao = path.rsplit("/", 1)[-1]
                callback({"icao": icao, "callsign": next(row["callsign"] for row in self.window.rows
                                                            if row["icao"] == icao),
                          "first_seen": next(row["first_seen"] for row in self.window.rows
                                             if row["icao"] == icao),
                          "last_seen": now, "seen": 0}, None)

        with patch.object(self.window.dispatcher, "invoke", side_effect=invoke):
            self.window.select_aircraft("A00001")
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0][:2], ("/api/aircraft/A00001/enrichment", {}))

            # Ordinary detail/status refreshes do not call Airframes again.
            self.window._poll_detail()
            self.window._poll_detail()
            self.assertEqual(len(requests), 1)

            requests[0][2]({
                "icao": "A00001", "callsign": "FIRST", "first_seen": now - 10,
                "local": {"radio_source": {"registration": "VH-ONE"}, "messages": []},
                "airframes": {"state": "empty", "message": "No matching aircraft."},
                "flight": {"state": "empty", "source": "Airframes.io",
                           "message": "No flight information returned."},
            }, None)
            self.assertIn("No flight information", self.window.details.airframes_lookup_status.text())
            self.window.details.airframes_lookup_button.click()
            self.assertEqual(len(requests), 2)

            stale = requests[-1][2]
            self.window.select_aircraft("A00002")
            self.assertEqual(len(requests), 3)
            stale({"icao": "A00001", "callsign": "FIRST", "first_seen": now - 10,
                   "local": {}, "airframes": {"state": "ready", "airframe": {"tail": "STALE"}}}, None)
            self.assertNotEqual(self.window.details.snapshot.get("icao"), "A00001")

    def test_airframes_lookup_does_not_run_for_playback_expired_or_api_only_rows(self):
        self.window.rows = [
            {"icao": "A00001", "callsign": "FIRST", "seen": 9999, "last_seen": time.time()},
        ]
        self.window._merged_rows = None
        calls = []
        with patch.object(self.window.dispatcher, "invoke", side_effect=lambda *args: calls.append(args)):
            self.window.config["receiver"] = "iq-file"
            self.window.last_status = {"state": "receiving", "input": "iq-file"}
            self.window.select_aircraft("A00001")
            self.assertFalse(any(path.endswith("/enrichment") for path, *_ in calls))
            self.window.config["receiver"] = "usb"
            self.window.last_status = {"state": "receiving", "input": "usb"}
            self.window.rows[0]["seen"] = 0
            self.window.select_aircraft("A00001")
            self.assertTrue(any(path.endswith("/A00001") and not path.endswith("/enrichment")
                                for path, *_ in calls))
            self.window._request_aircraft_enrichment("A00001")
            self.assertTrue(any(path.endswith("/enrichment") for path, *_ in calls))
            self.window.rows[0]["seen"] = 0
            self.window._merged_rows = [{"icao": "A00001", "source": "fr24-api"}]
            self.window._request_aircraft_enrichment("A00001")
            self.assertEqual(sum(path.endswith("/enrichment") for path, *_ in calls), 1)

    def test_keyboard_aircraft_selection_requests_enrichment_once(self):
        now = time.time()
        self.window.rows = [
            {"icao": "A00001", "callsign": "FIRST", "seen": 0, "last_seen": now, "first_seen": now - 10},
            {"icao": "A00002", "callsign": "SECOND", "seen": 0, "last_seen": now, "first_seen": now - 20},
        ]
        self.window._merged_rows = None
        self.window.last_status = {"state": "receiving", "input": "usb",
                                   "airframes": {"lookup_enabled": True, "lookup_revision": 4}}
        requests = []

        def invoke(path, data, callback):
            if path.endswith("/enrichment"):
                requests.append(path)
                callback({"icao": path.split("/")[-2], "local": {},
                          "airframes": {"state": "empty"}, "flight": {}}, None)
            else:
                icao = path.rsplit("/", 1)[-1]
                row = next(row for row in self.window.rows if row["icao"] == icao)
                callback({**row, "data_source": "ADS-B"}, None)

        with patch.object(self.window.dispatcher, "invoke", side_effect=invoke):
            self.window._update_table()
            self.window.select_aircraft("A00001")
            requests.clear()
            self.window.table.setFocus()
            self.window.table.setCurrentCell(0, 0)
            QTest.keyClick(self.window.table, Qt.Key.Key_Down)
            self.assertEqual(self.window.selected, "A00002")
            self.window._poll_detail()
            self.window._poll_detail()
        self.assertEqual(requests, ["/api/aircraft/A00002/enrichment"])

    def test_conflicts_include_hidden_partners_and_expire_during_poll_failure(self):
        now = time.time()
        rows = []
        for icao, callsign, longitude, track in [('A00001', 'FIRST', 0, 90), ('A00002', 'SECOND', .06, 270)]:
            row = dict(icao=icao, callsign=callsign, latitude=0, longitude=longitude,
                       altitude_baro=12000, altitude=12000, baro_vertical_rate=0,
                       vertical_rate=0, groundspeed=360, track=track, on_ground=False,
                       last_seen=now, seen=0)
            row['field_times'] = {key: now for key in ('latitude', 'longitude', 'altitude_baro',
                                  'baro_vertical_rate', 'groundspeed', 'track', 'on_ground')}
            rows.append(row)
        self.window.rows = rows
        self.window._search_text = 'FIRST'
        self.window._update_positions()
        self.window._update_table()
        self.assertEqual(set(self.window.conflicts['alerts']), {'A00001', 'A00002'})
        self.assertEqual(len(self.window.map.canvas.rows), 1)
        self.assertIn('red', self.window.table.item(0, 12).text())
        self.window.selected = 'A00001'
        self.window._update_positions()
        self.assertFalse(self.window.conflict_detail.isHidden())
        self.window.features['display'] = {'conflict_enabled': False}
        self.window._update_positions()
        self.assertFalse(self.window.conflicts['alerts'])
        self.window.features['display'] = {'conflict_enabled': True}
        self.window._poll_pending = True
        with patch('frw.conflicts.time.time', return_value=now + 6):
            self.window.poll()
        self.assertFalse(self.window.conflicts['alerts'])
        self.assertEqual(self.window.conflicts['unassessed'], 2)
        self.assertTrue(self.window.conflict_detail.isHidden())
        self.assertNotIn('conflict', self.window.table.item(0, 12).text())
        self.window._poll_pending = False

    def test_native_positions_reuse_controller_conflicts_only_for_matching_status_rows_and_preference(self):
        from frw.conflicts import evaluate_conflicts

        now = time.time()
        rows = []
        for icao, longitude, track in [('A00001', 0, 90), ('A00002', .06, 270)]:
            row = dict(icao=icao, callsign=icao, latitude=0, longitude=longitude,
                       altitude_baro=12000, altitude=12000, baro_vertical_rate=0,
                       vertical_rate=0, groundspeed=360, track=track, on_ground=False,
                       last_seen=now, seen=0)
            row['field_times'] = {key: now for key in ('latitude', 'longitude', 'altitude_baro',
                                  'baro_vertical_rate', 'groundspeed', 'track', 'on_ground')}
            rows.append(row)
        self.receiver.status['aircraft'] = rows
        response = self.window.controller.execute('/api/status')
        self.assertEqual(response.status, 200)
        status = response.data
        assessment = status['conflict_assessment']
        self.window.last_status = status
        self.window.rows = status['aircraft']
        with patch('frw.desktop.evaluate_conflicts', side_effect=AssertionError('recomputed matching Controller status')):
            self.window._update_positions()
        self.assertIs(self.window.conflicts, assessment)

        self.window.features['display'] = {'conflict_enabled': False}
        with patch('frw.desktop.evaluate_conflicts', wraps=evaluate_conflicts) as calculate:
            self.window._update_positions()
        self.assertEqual(calculate.call_count, 1)
        self.assertFalse(self.window.conflicts['alerts'])

        self.window.features['display'] = {'conflict_enabled': True}
        self.window.rows = list(status['aircraft'])
        fallback = {'alerts': {}, 'assessed': 0, 'unassessed': 2, 'pairs': 0}
        with patch('frw.desktop.evaluate_conflicts', return_value=fallback) as calculate:
            self.window._update_positions()
        self.assertEqual(calculate.call_count, 1)
        self.assertIs(self.window.conflicts, fallback)

    def test_selecting_aircraft_loads_its_photo_without_blocking_receiver_details(self):
        self.receiver.status.update(state='receiving', aircraft=list(self.receiver.details.values()))
        first_lookup = threading.Event()
        release_first = threading.Event()
        send_first = threading.Event()
        registrations = []

        def metadata(icao, callsign):
            registration = {'A00001': 'VH-OLD', 'A00002': 'VH-NEW'}[icao]
            return {'registration': registration, 'received_at': time.time(), 'type': 'A320'}

        def lookup(registration):
            registrations.append(registration)
            if registration == 'VH-OLD':
                first_lookup.set()
                release_first.wait(4)
                send_first.set()
            return {'state': 'empty', 'photos': []}

        with patch.object(self.receiver.planefinder, 'metadata_for', side_effect=metadata), \
             patch('frw.control.lookup_aircraft_photos', side_effect=lookup):
            try:
                self.refresh()
                self.assertEqual(registrations, [])
                self.window.table.selectRow(0)
                self.wait_for(first_lookup.is_set)
                self.window.map.aircraftSelected.emit('A00002')
                self.wait_for(lambda: self.window.details.snapshot.get('icao') == 'A00002'
                              and 'VH-NEW' in registrations)
                self.assertEqual(self.window.details.planefinder_rows['registration'].text(), 'VH-NEW')
                self.refresh()
                self.wait_for(lambda: not self.window._detail_pending)
                self.assertEqual(registrations, ['VH-OLD', 'VH-NEW'])
            finally:
                release_first.set()
                if first_lookup.is_set():
                    self.wait_for(send_first.is_set)

    def test_slow_mutation_does_not_block_gui_or_status(self):
        self.receiver.start_release.clear()
        self.window.operation('start')
        self.wait_for(self.receiver.start_entered.is_set)
        self.assertTrue(self.window.message.isHidden())
        self.assertEqual(self.window.health.text(), 'Receiver: starting…')
        gui_ticks = []
        QTimer.singleShot(0, lambda: gui_ticks.append(threading.get_ident()))
        self.receiver.status['messages'] = 55
        self.refresh()
        self.wait_for(lambda: bool(gui_ticks))
        self.assertTrue(self.window._action_pending)
        self.assertEqual(self.window.last_status['messages'], 55)
        self.assertEqual(gui_ticks, [threading.get_ident()])
        self.assertTrue(all(t != threading.get_ident() for t in self.receiver.work_threads))
        self.receiver.start_release.set()
        self.wait_for(lambda: not self.window._action_pending)
        self.assertTrue(self.window.message.isHidden())
        self.window.operation('stop')
        self.wait_for(lambda: not self.window._action_pending and not self.window._poll_pending)
        self.assertTrue(self.window.message.isHidden())
        self.assertIn('stopped', self.window.health.text())

    def test_secondary_flarm_track_selects_from_table_and_expires(self):
        now = time.time()
        track = {'id': 'flarm-001', 'latitude': -34.6, 'longitude': 138.7,
                 'observed_at': now, 'expires_at': now + 30, 'altitude_m': 500}
        self.receiver.status['flarm'] = {'tracks': [track]}
        with patch.object(self.receiver.aircraft, 'detail') as adsb_detail:
            self.refresh()
            self.assertEqual(self.window.table.rowCount(), 1)
            self.assertEqual(self.window.rows, [])
            self.window.table.selectRow(0)
            self.assertEqual(self.window.selected, 'FLARM:flarm-001')
            self.assertEqual(self.window.details.snapshot['source'], 'flarm')
            self.assertAlmostEqual(self.window.details.snapshot['altitude'], 1640.42, places=2)
            track['expires_at'] = now - 1
            self.refresh()
            self.assertEqual(self.window.table.rowCount(), 0)
            self.assertEqual(self.window.selected, '')
            adsb_detail.assert_not_called()

    def test_mixed_api_airspace_keeps_local_stats_details_and_export_separate(self):
        self.receiver.status['aircraft'] = [{'icao': 'A00001', 'callsign': 'LOCAL', 'latitude': 1, 'longitude': 2}]
        api = {'records': [{'hex': 'a00001', 'callsign': 'API-DUP', 'lat': 3, 'lon': 4, 'reg': 'REG-ONE'},
                           {'hex': 'B00001', 'callsign': 'API-ONLY', 'lat': 5, 'lon': 6, 'alt': 14000}],
               'received_at': time.time(), 'enabled': True, 'status': 'API updated'}
        with patch.object(self.window.fr24_overlay, 'snapshot', return_value=api):
            self.refresh()
            self.assertEqual(len(self.window.map.canvas.rows), 2)
            self.assertEqual(self.window.table.rowCount(), 2)
            self.assertIn('1 aircraft', self.window.metrics.text())
            local, remote = self.window.visible_rows()
            self.assertEqual((local['callsign'], local['latitude'], local['fr24_data']['reg']), ('LOCAL', 1, 'REG-ONE'))
            self.assertEqual(remote['source'], 'fr24-api')
            self.assertNotIn('fr24_data', self.window.last_status['aircraft'][0])
            self.window.select_aircraft(local['icao'])
            self.wait_for(lambda: not self.window._detail_pending)
            self.assertEqual(self.window.details.snapshot['fr24_data']['reg'], 'REG-ONE')
            self.assertIn('altitude_baro', self.window.details.snapshot)
            with patch.object(self.receiver.aircraft, 'detail', side_effect=AssertionError('API selection reached receiver')):
                self.window.select_aircraft(remote['icao'])
                self.assertEqual(self.window.details.snapshot['fr24_data']['alt'], 14000)
            path = Path(self.directory.name) / 'aircraft.csv'
            with patch('frw.desktop.QFileDialog.getSaveFileName', return_value=(str(path), 'CSV')):
                self.window.export_aircraft()
            exported = path.read_text(encoding='utf-8-sig')
            self.assertIn('LOCAL', exported)
            self.assertNotIn('API-', exported)
            self.assertNotIn('REG-ONE', exported)
            api.update(records=[], enabled=False, received_at=None)
            self.refresh()
            self.assertEqual(self.window.table.rowCount(), 1)
            self.assertFalse(self.window.selected)
            self.assertFalse(self.window.details.snapshot)

    def test_api_only_map_without_receiver_and_playback_isolation(self):
        api = {'records': [{'fr24_id': '30000001', 'callsign': 'API-ONLY', 'lat': 0, 'lon': 0}],
               'received_at': time.time(), 'enabled': True, 'status': 'API updated'}
        with patch.object(self.window.fr24_overlay, 'snapshot', return_value=api), patch.object(self.window.fr24_overlay, 'tick') as tick:
            self.refresh()
            self.assertEqual(self.window.table.rowCount(), 1)
            self.assertEqual(len(self.window.map.canvas.rows), 1)
            self.assertIn('stopped', self.window.health.text())
            self.assertIn('0 aircraft', self.window.metrics.text())
            self.assertFalse(self.window.api_badge.isHidden())
            self.assertTrue(tick.called)
            tick.reset_mock()
            self.window.config['receiver'] = 'iq-file'
            self.refresh()
            self.assertEqual(self.window.table.rowCount(), 0)
            self.assertIn('paused', self.window.api_badge.text())
            tick.assert_not_called()

    def test_async_shutdown_finishes_cleanup_before_close(self):
        self.window._set_list_detached(True)
        aircraft_window = self.window.aircraft_window
        self.receiver.stop_release.clear()
        self.window.close()
        self.wait_for(self.receiver.stop_entered.is_set)
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window._closing)
        self.assertFalse(self.window._can_close)
        self.assertFalse(self.window.tabs.isEnabled())
        self.assertFalse(aircraft_window.isEnabled())
        self.assertFalse(self.receiver.log.close.called)
        gui_ticks = []
        QTimer.singleShot(0, lambda: gui_ticks.append(True))
        self.wait_for(lambda: bool(gui_ticks))
        self.receiver.stop_release.set()
        self.wait_for(lambda: self.window._can_close)
        self.assertTrue(self.window.dispatcher.closed)
        self.assertFalse(self.window.isVisible())
        self.assertFalse(aircraft_window.isVisible())
        self.receiver.feeder.signup_stop.assert_called_once()
        self.receiver.log.close.assert_called_once()

    def test_failed_shutdown_resumes_pages_and_allows_retry(self):
        self.window._set_list_detached(True)
        self.receiver.shutdown_failures = 1
        self.window.close()
        self.wait_for(lambda: not self.window._closing)
        self.assertTrue(self.window.tabs.isEnabled())
        self.assertTrue(self.window.aircraft_window.isEnabled())
        self.assertFalse(self.window.pages._closed)
        self.assertTrue(self.window.pages._timer.isActive())
        self.assertFalse(self.window.dispatcher.closed)
        self.window.pages.refresh_settings()
        self.wait_for(lambda: self.window.pages._settings_requests == 0)
        self.window.close()
        self.wait_for(lambda: self.window._can_close)
        self.assertTrue(self.window.pages._closed)

    def test_station_pulse_keyboard_copy_and_contact_recovery(self):
        self.receiver.status.update(state='receiving', started=time.time() - 90, last_message_age=31,
                                    message_intervals=[1, 2, 3] + [0] * 9)
        self.refresh()
        self.window.pulse_button.setFocus()
        QTest.keyClick(self.window.pulse_button, Qt.Key.Key_Space)
        self.wait_for(lambda: self.window.pulse_dialog is not None and self.window.pulse_dialog.isVisible())
        panel = self.window.pulse_dialog
        self.assertEqual(panel.headline.text(), 'Quiet input')
        self.assertIn('6 reports', panel.total.text())
        self.assertIn('1, 2, 3', panel.chart.accessibleDescription())
        with patch('frw.native_reception.QApplication.clipboard') as clipboard:
            panel.copy_button.click()
            clipboard.return_value.setText.assert_called_once_with(self.window.last_status['reception']['summary'])
        self.receiver.status_error = True
        self.refresh()
        self.assertFalse(panel.copy_button.isEnabled())
        self.assertIn('unavailable', self.window.feed_status.text())
        self.assertFalse(panel.chart.counts)
        self.receiver.status_error = False
        self.receiver.status['last_message_age'] = 0
        self.refresh()
        self.assertEqual(panel.headline.text(), 'Receiving')
        self.assertTrue(panel.copy_button.isEnabled())
        QTest.keyClick(panel, Qt.Key.Key_Escape)
        self.assertFalse(panel.isVisible())

    def test_delayed_status_is_not_shown_as_current_or_polled_twice(self):
        previous = self.window.last_status
        with patch.object(self.window.dispatcher, 'invoke') as invoke:
            self.window.poll()
            self.window._poll_started -= 9
            self.window.poll()
            self.assertIn('unavailable', self.window.health.text())
            self.assertIsNone(self.window._current_pulse)
            callbacks = [call.args[2] for call in invoke.call_args_list if call.args[0] == '/api/status']
            self.assertEqual(len(callbacks), 1)
            self.assertFalse(self.window.map.canvas.rows)
            callbacks[0](previous)
        self.assertIsNotNone(self.window._current_pulse)

    def test_receiver_failure_removes_stale_returns_until_recovery(self):
        self.receiver.status.update(aircraft=[self.receiver.details['A00001']])
        self.refresh()
        self.assertEqual(self.window.table.rowCount(), 1)
        self.assertTrue(self.window.map.canvas.rows)
        self.receiver.status_error = True
        self.refresh()
        self.assertFalse(self.window.map.canvas.rows)
        self.assertFalse(self.window.map.canvas.flarm_tracks)
        self.assertFalse(self.window.conflicts['alerts'])
        self.assertEqual(self.window.table.rowCount(), 0)
        self.assertIn('unavailable', self.window.map.summary.text())
        self.receiver.status_error = False
        self.refresh()
        self.assertEqual(self.window.table.rowCount(), 1)
        self.assertTrue(self.window.map.canvas.rows)
        self.assertNotIn('unavailable', self.window.map.summary.text())

    def test_status_recovery_clears_only_its_notice_and_reads_actual_upload(self):
        self.receiver.status_error = True
        self.refresh()
        self.assertIn('Synthetic status failure', self.window.message.text())
        self.receiver.status_error = False
        self.refresh()
        self.assertTrue(self.window.message.isHidden())
        self.receiver.status_error = True
        self.refresh()
        self.window.notice('Unrelated settings error', True)
        self.receiver.status_error = False
        self.receiver.status['feeder']['monitor'] = {'feed-status': 'connected', 'mlat-ok': 'NOT-PERMITTED',
            'feed_last_ac_sent_num': '3', 'feed_last_ac_sent_time': str(int(time.time()) - 5), 'feed_num_ac_tracked': '42'}
        self.refresh()
        self.assertEqual(self.window.message.text(), 'Unrelated settings error')
        self.assertFalse(self.window.message.isHidden())
        self.assertIn('3 aircraft in last report', self.window.feed_status.text())
        self.assertIn('Not permitted by service', self.window.feed_status.text())
        self.assertNotIn('42', self.window.feed_status.text())

    def test_firefighting_role_is_visible_and_type_sort_still_uses_aircraft_type(self):
        self.window.rows = [
            {'icao': 'A00001', 'callsign': 'HTK01', 'firefighting_role': 'helitak',
             'planefinder': {'type': 'B738'}},
            {'icao': 'A00002', 'callsign': 'FIREBIRD 2', 'firefighting_role': 'firebird',
             'planefinder': {'type': 'A320'}},
        ]
        self.window._merged_rows = None
        self.window.last_status['flarm'] = {
            'tracks': [{'id': 'LOCAL01', 'callsign': 'LOCAL', 'latitude': -34.9,
                        'longitude': 138.6, 'observed_at': time.time(),
                        'expires_at': time.time() + 60}],
        }
        self.window._update_table()
        displayed = [self.window.table.item(index, 3).text()
                     for index in range(self.window.table.rowCount())]
        self.assertIn('B738 · HELITAK', displayed)
        self.assertIn('A320 · FIREBIRD', displayed)
        helitak_row = next(index for index in range(self.window.table.rowCount())
                           if self.window.table.item(index, 0).text() == 'HTK01')
        self.assertIn('water or retardant', self.window.table.item(helitak_row, 3).toolTip())
        self.assertEqual(self.window.table.item(helitak_row, 12).text(), 'Not received')
        self.assertTrue(any(self.window.table.item(index, 12).text() == 'FLARM · Nearby traffic'
                            for index in range(self.window.table.rowCount())))

        self.window._sort_by_column(3)
        sorted_type_cells = [self.window.table.item(index, 3).text()
                             for index in range(self.window.table.rowCount())
                             if self.window.table.item(index, 0).text() != 'LOCAL']
        self.assertLess(sorted_type_cells.index('A320 · FIREBIRD'),
                        sorted_type_cells.index('B738 · HELITAK'))

    def test_shipping_docks_and_map_keep_aircraft_selection_separate(self):
        window = self.window
        self.assertIn('OmniRadar', window.windowTitle())
        self.assertEqual(window.traffic.currentData(), 'air')
        self.assertTrue(window.ships_dock.isHidden())
        vessel = dict(mmsi='123456789', latitude=-34.7, longitude=138.5, position_current=True,
                      data_source='AIS', name='Synthetic vessel', heading_deg=33)
        message = dict(mmsi=vessel['mmsi'], category='Weather', title='Wind', channel='B',
                       weather={'wind_knots': 9}, utc='2026-01-01T05:06:07Z')
        feed = dict(tracks=[vessel], messages=[message], profiles=[], active=1)
        service = Mock()
        service.marine_status.return_value = feed
        self.receiver.airframes_service = lambda: service
        window.traffic.setCurrentIndex(window.traffic.findData('both'))
        self.wait_for(lambda: bool(window.map.canvas.ships))
        self.assertTrue(window.ships_dock.isVisible())
        window.ships.messagesRequested.emit()
        self.assertTrue(window.messages_dock.isVisible())
        self.assertIn('9 kt', window.messages.model.data(window.messages.model.index(0, 3)))
        window.messages_dock.setFloating(True)
        self.assertTrue(window.messages_dock.isFloating())
        window.ships.table.selectRow(0)
        self.assertTrue(window.ships.show_on_map.isEnabled())
        self.assertTrue(window.ships.watch.isEnabled())
        for imported in (dict(vessel, data_source='AISHub'), dict(vessel, own_vessel=True)):
            window.ships.set_feed(dict(feed, tracks=[imported]))
            self.assertFalse(window.ships.watch.isEnabled())
            self.assertTrue(window.ships.show_on_map.isEnabled())
        window.ships.set_feed(feed)
        aircraft = window.selected
        window.ships.show_on_map.click()
        window.map.canvas.grab()
        self.assertEqual(window.map.canvas._ship_markers[0][0], vessel['mmsi'])
        self.assertEqual(window.map.canvas.selected_ship, vessel['mmsi'])
        self.assertEqual(window.selected, aircraft)
        window.ships.search.setText('absent')
        self.assertEqual(window.ships.model.rowCount(), 0)
        window.map.canvas.vesselSelected.emit(vessel['mmsi'])
        self.assertEqual(window.ships._current()['name'], vessel['name'])
        window.ships.pause.setChecked(True)
        self.wait_for(lambda: window._marine_started is None)
        service.marine_status.side_effect = OSError('offline')
        window._refresh_marine()
        self.wait_for(lambda: not window.map.canvas.ships)
        self.assertEqual(window.ships.model.rowCount(), 1)
        self.assertFalse(window.ships.show_on_map.isEnabled())
        window.ships.pause.setChecked(False)
        self.assertEqual(window.ships.model.rowCount(), 0)

    def test_tool_finder_and_static_station_reading(self):
        from frw.native_console import ToolFinder, JournalDialog
        finder = ToolFinder(self.window._station_tools(), self.window)
        finder.show()
        finder.query.setText('3D MAP')
        self.assertEqual(len(finder.matches), 1)
        finder.activate_tool()
        self.assertFalse(self.window.map.canvas.atc_radar)
        self.window._open_journal()
        journal = self.window.findChild(JournalDialog)
        self.assertTrue(journal.report.isReadOnly())
        original = journal.report.toPlainText()
        self.window._status_unavailable('Synthetic failure')
        self.assertEqual(journal.report.toPlainText(), original)
        journal.reject()

    def test_legacy_flat_map_opens_in_atc_radar(self):
        self.ui_settings.setValue('airspace/view', 'map')
        self.window.map.map_button.click()
        self.window._restore_ui_state()
        self.assertTrue(self.window.map.canvas.atc_radar)
        self.assertTrue(self.window.map.radar_button.isChecked())
        self.assertFalse(self.window.map.map_button.isChecked())

    def test_atc_radar_choice_is_local_to_the_workspace(self):
        window = self.window
        self.assertTrue(window._atc_action.isChecked())
        window._map3d_action.trigger()
        self.assertTrue(window.map.map_button.isChecked())
        window.map.radar_button.click()
        self.assertTrue(window._atc_action.isChecked())
        self.refresh()
        window._save_ui_state()
        self.assertEqual(self.ui_settings.value('airspace/view'), 'atc')
        window._atc_action.trigger()
        self.assertTrue(window.map.radar_button.isChecked())
        window._map3d_action.trigger()
        self.assertTrue(window.map.map_button.isChecked())
        window._restore_ui_state()
        self.assertTrue(window.map.canvas.atc_radar)
        self.assertTrue(window._atc_action.isChecked())
        window.map.map_button.click()
        window._save_ui_state()
        self.assertEqual(self.ui_settings.value('airspace/view'), 'map3d')
        window.map.radar_button.click()
        window._restore_ui_state()
        self.assertTrue(window._map3d_action.isChecked())

    def test_marine_radar_view_menu_and_sea_filter_restore_separately(self):
        window = self.window
        window._map3d_action.trigger()
        window.traffic.setCurrentIndex(window.traffic.findData('sea'))
        self.assertTrue(window._marine_action.isChecked())
        self.assertFalse(window._map3d_action.isChecked())
        window.map.radar_button.click()
        self.assertTrue(window._atc_action.isChecked())
        window._save_ui_state()
        self.assertEqual(self.ui_settings.value('airspace/view'), 'map3d')
        self.assertEqual(self.ui_settings.value('airspace/sea-view'), 'atc')
        window._marine_action.trigger()
        self.assertTrue(window.map.marine_button.isChecked())
        window._restore_ui_state()
        self.assertTrue(window.map.radar_button.isChecked())
        self.assertEqual(window.traffic.currentData(), 'sea')
        window.traffic.setCurrentIndex(window.traffic.findData('both'))
        self.assertTrue(window._map3d_action.isChecked())

    def test_aircraft_key_control_opens_guide_from_docked_or_detached_map(self):
        with patch('frw.desktop.AircraftSymbolGuide.open') as show_guide:
            self.window.map.key_button.click()
            self.assertEqual(show_guide.call_count, 1)

    def test_planefinder_warning_shows_delivery_reason_and_clears_on_recovery(self):
        self.receiver.status['planefinder'] = {
            'enabled': True,
            'state': 'checking_station',
            'error_cause': 'checking_station',
            'message': 'Plane Finder denied the upload (HTTP 403). Uploads paused. The saved station code will be checked in 300 seconds.',
        }
        self.refresh()
        self.assertFalse(self.window.planefinder_warning.isHidden())
        self.assertIn('HTTP 403', self.window.planefinder_warning.toolTip())
        self.assertIn('saved station code will be checked',
                      self.window.planefinder_warning.accessibleDescription())

        self.receiver.status['planefinder'].update(
            state='rejected', error_cause='credentials_rejected',
            message='Plane Finder denied the upload (HTTP 403). The saved station code could not be confirmed. Save Plane Finder settings to retry.',
        )
        self.refresh()
        self.assertFalse(self.window.planefinder_warning.isHidden())
        self.assertIn('could not be confirmed', self.window.planefinder_warning.toolTip())

        self.receiver.status['planefinder'].update(
            state='connected', error_cause=None,
            message='Sent 1 receiver observation; received 0 aircraft details.',
        )
        self.refresh()
        self.assertTrue(self.window.planefinder_warning.isHidden())

    def test_playback_and_disabled_upload_are_labelled(self):
        self.window.config.update(receiver='iq-file', feed_enabled=True)
        self.receiver.status.update(input='iq-file', aircraft=[self.receiver.details['A00001']])
        self.receiver.status['feeder']['monitor'] = {'feed-status': 'connected'}
        self.refresh()
        self.assertIn('Recorded playback', self.window.health.text())
        self.assertIn('Recorded playback', self.window.map.summary.text())
        self.assertEqual(self.window.table.item(0, 12).text(), 'Recorded')
        self.assertIn('Upload: Disabled (recorded playback)', self.window.feed_status.text())
        self.window.config.update(receiver='usb', feed_enabled=False)
        self.receiver.status['input'] = 'usb'
        self.refresh()
        self.assertIn('Live positions', self.window.map.summary.text())
        self.assertEqual(self.window.table.item(0, 12).text(), 'Live')
        self.assertIn('Upload: Disabled', self.window.feed_status.text())
        self.assertNotIn('Upload: connected', self.window.feed_status.text())

    def test_selection_rejects_stale_detail_and_clears_dock_snapshot(self):
        self.receiver.status['aircraft'] = [self.receiver.details['A00001'], self.receiver.details['A00002']]
        self.refresh()
        entered, release = threading.Event(), threading.Event()
        self.receiver.detail_gates['A00001'] = (entered, release)
        self.window.select_aircraft('A00001')
        self.wait_for(entered.is_set)
        self.window.select_aircraft('A00002')
        self.assertEqual(self.window.details.snapshot, {})
        release.set()
        self.wait_for(lambda: self.window.details.snapshot.get('icao') == 'A00002')
        self.assertEqual(self.window.details.callsign.text(), 'SECOND')
        self.window.clear_selection()
        self.app.processEvents()
        self.assertEqual(self.window.selected, '')
        self.assertEqual(self.window.details.snapshot, {})
        self.assertEqual(self.window.table.selectedItems(), [])
        self.window.select_aircraft('A00001')
        self.wait_for(lambda: self.window.details.snapshot.get('icao') == 'A00001')
        self.receiver.details.pop('A00001')
        self.refresh()
        self.wait_for(lambda: self.window.details.lost)
        self.assertEqual(self.window.details.snapshot['icao'], 'A00001')
        self.assertEqual(self.window.details.status.text(), 'Signal lost')

    def test_detached_table_remains_live_and_can_be_docked_again(self):
        self.receiver.status['aircraft'] = list(self.receiver.details.values())
        self.refresh()
        table = self.window.table
        self.window._detach_button.click()
        detached = self.window.aircraft_window
        self.app.processEvents()
        self.assertTrue(detached.isWindow())
        self.assertIs(detached.widget(), self.window.list_panel)
        self.assertEqual(self.window.map.canvas.bottom_reserved, 0)
        self.assertNotIn(self.window.list_panel, [w for w, a in self.window.map._overlays])
        detached.resize(1100, 500)
        self.window.resize(1000, 700)
        self.app.processEvents()
        self.assertGreater(self.window.list_panel.height(), 280)
        self.assertEqual(self.window.table.rowCount(), 2)
        self.receiver.status['aircraft'][0]['callsign'] = 'UPDATED'
        self.refresh()
        self.assertEqual(table.item(0, 0).text(), 'UPDATED')
        self.window.search_box.setText('SECOND')
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual([r['icao'] for r in self.window.map.canvas.rows], ['A00002'])
        table.selectRow(0)
        self.wait_for(lambda: self.window.details.snapshot.get('icao') == 'A00002')
        self.assertFalse(self.window.details_panel.isHidden())
        detached.close()
        self.app.processEvents()
        self.assertIsNone(self.window.aircraft_window)
        self.assertIs(self.window.table, table)
        self.assertEqual(table.rowCount(), 1)
        self.assertIs(self.window.list_panel.parent(), self.window.aircraft_dock)
        self.assertFalse(self.window.aircraft_dock.isFloating())
        self.assertFalse(self.window._closing)
        self.assertEqual(self.window.selected, 'A00002')

    def test_find_and_sort_plane_finder_identity_and_clear_stale_match(self):
        self.window.rows = [
            {'icao': 'A00001', 'callsign': 'QFA123', 'squawk': '1200',
             'planefinder': {'registration': 'VH-ZZZ', 'type': 'B738'}},
            {'icao': 'A00002', 'callsign': 'VOZ456', 'squawk': '7700',
             'planefinder': {'registration': 'VH-AAA', 'type': 'A320'}},
            {'icao': 'A00003', 'callsign': 'TEST', 'squawk': '7000'},
        ]
        self.window._update_table()
        self.window.search_box.setText('vh-aaa')
        self.assertEqual(self.window.table.rowCount(), 1)
        self.assertEqual(self.window.table.item(0, 0).text(), 'VOZ456')
        self.assertEqual(self.window.table.item(0, 2).text(), 'VH-AAA')

        # A provider column sorts by its underlying metadata, while missing
        # values stay at the end in either direction.
        self.window.search_box.clear()
        self.window._sort_by_column(2)
        self.assertEqual([self.window.table.item(i, 2).text() for i in range(3)],
                         ['VH-AAA', 'VH-ZZZ', '—'])
        self.window._sort_by_column(2)
        self.assertEqual([self.window.table.item(i, 2).text() for i in range(3)],
                         ['VH-ZZZ', 'VH-AAA', '—'])

        # A fresh receiver snapshot without the provider field must remove its
        # old search match instead of leaving an obsolete table row visible.
        self.window.search_box.setText('vh-aaa')
        self.window.rows = [dict(self.window.rows[1])]
        self.window.rows[0].pop('planefinder')
        self.window._update_table()
        self.assertEqual(self.window.table.rowCount(), 0)
        self.assertEqual(self.window.visible_rows(), [])

    def test_both_windows_support_independent_fullscreen_and_screen_movement(self):
        self.window._detach_action.trigger()
        detached = self.window.aircraft_window
        self.window._fullscreen_action.trigger()
        self.window._list_fullscreen_button.click()
        self.app.processEvents()
        self.assertTrue(self.window.isFullScreen())
        self.assertTrue(detached.isFullScreen())
        self.window._populate_screen_menu()
        self.assertEqual(len(self.window._screen_menu.actions()), len(self.app.screens()))
        self.window._screen_menu.actions()[0].trigger()
        self.app.processEvents()
        self.assertTrue(detached.isFullScreen())
        self.assertIs(detached.screen(), self.app.screens()[0])
        detached.activateWindow()
        self.app.processEvents()
        QTest.keyClick(detached, Qt.Key.Key_Escape)
        self.assertFalse(detached.isFullScreen())
        self.assertTrue(self.window.isFullScreen())
        QTest.keyClick(detached, Qt.Key.Key_F11)
        self.assertTrue(detached.isFullScreen())
        self.app.setActiveWindow(self.window)
        self.app.processEvents()
        self.assertIs(self.app.activeWindow(), self.window)
        self.assertTrue(self.window._fullscreen_action.isChecked())
        QTest.keyClick(self.window, Qt.Key.Key_F11)
        self.assertFalse(self.window.isFullScreen())
        self.assertTrue(detached.isFullScreen())

    def test_detached_layout_restores_and_missing_monitor_docks_safely(self):
        self.window._set_list_detached(True)
        saved_width = min(1050, self.app.primaryScreen().availableGeometry().width() - 40)
        self.window.aircraft_window.resize(saved_width, 520)
        self.app.processEvents()
        self.window._save_ui_state()
        self.assertIsNotNone(self.ui_settings.value('airspace/detachedGeometry'))
        self.window._set_list_detached(False)
        self.window._restore_ui_state()
        self.app.processEvents()
        self.assertIsNotNone(self.window.aircraft_window)
        self.assertGreaterEqual(self.window.aircraft_window.width(), saved_width)
        self.assertGreaterEqual(self.window.aircraft_window.height(), 520)
        self.window._screen_removed(self.app.primaryScreen())
        self.assertIsNone(self.window.aircraft_window)
        self.ui_settings.setValue('airspace/detachedScreen', 'disconnected-test-monitor')
        self.window._restore_ui_state()
        self.assertIsNone(self.window.aircraft_window)
        self.assertIs(self.window.list_panel.parent(), self.window.aircraft_dock)


if __name__ == '__main__':
    unittest.main()
