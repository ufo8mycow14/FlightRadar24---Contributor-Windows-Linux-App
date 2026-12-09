"""Native controls against an in-memory controller; no device/profile access."""
from pathlib import Path
import copy
import os
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs'), str(ROOT / 'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QApplication, QLineEdit
except ImportError as error:
    raise unittest.SkipTest('Native Qt dependencies are not installed.') from error
from frw.config import DEFAULT
from frw.native_pages import GROUPS, NativePages


class MockController:
    def __init__(self):
        self.settings = dict(copy.deepcopy(DEFAULT), has_key=False)
        self.signup = {'running': False, 'text': ''}
        self.pending = []
        self.defer = False
        self.flarm = {'enabled': False, 'supported': True, 'scan_allowed': True,
                      'device_key': '', 'device_serial': '', 'device_index': None, 'frequency_band_mhz': [917.0, 926.2],
                      'frames': 0, 'tracks_count': 0}
        self.flarm_failure = None
        self.flarm_devices = [
            {'FriendlyName': 'Primary', 'Status': 'ready', 'device_key': 'rtl:primary',
             'serial': 'SERIAL-PRIMARY', 'index': '0'},
            {'FriendlyName': 'Second tuner · 0bda:2838', 'Status': 'ready', 'device_key': 'rtl:second',
             'serial': '', 'index': '1'},
            {'FriendlyName': 'Duplicate identity', 'Status': 'ready', 'device_key': 'rtl:second',
             'serial': '', 'index': '2'},
        ]

    def invoke(self, path, data, callback):
        if path == '/api/settings':
            if data is None:
                value = copy.deepcopy(self.settings)
            else:
                self.settings.update(copy.deepcopy(data['settings']))
                value = {'ok': True}
        elif path == '/api/devices':
            value = {'devices': [{'FriendlyName': 'Test receiver', 'Status': 'ready',
                                  'InstanceId': 'synthetic', 'index': '2'}]}
        elif path == '/api/flarm/devices':
            value = {'supported': True, 'scan_allowed': True, 'devices': copy.deepcopy(self.flarm_devices)}
        elif path == '/api/flarm':
            if data is None:
                value = copy.deepcopy(self.flarm)
            elif self.flarm_failure:
                QTimer.singleShot(0, lambda: callback(None, self.flarm_failure))
                return
            else:
                self.flarm.update(copy.deepcopy(data))
                value = copy.deepcopy(self.flarm)
        elif path == '/api/import':
            value = {'settings': dict(self.settings, receiver='beast-tcp'),
                     'has_imported_key': False, 'warnings': ['Synthetic warning']}
        elif path == '/api/import/apply':
            self.settings['receiver'] = 'beast-tcp'
            value = {'ok': True, 'warnings': []}
        elif path == '/api/key':
            self.settings['has_key'] = bool(data['key'])
            value = {'ok': True}
        elif path == '/api/signup/start':
            self.signup.update(running=True, text='Email:')
            value = {'ok': True}
        elif path == '/api/signup/answer':
            self.signup['text'] = 'Location:'
            value = {'ok': True}
        elif path == '/api/signup/stop':
            self.signup['running'] = False
            value = {'ok': True}
        elif path == '/api/signup':
            value = dict(self.signup)
        elif path == '/api/logs':
            value = [{'time': 'now', 'source': 'test', 'message': 'Synthetic log'}]
        else:
            value = {'ok': True}
        if self.defer:
            self.pending.append((callback, value))
        else:
            QTimer.singleShot(0, lambda: callback(value, None))

    def complete(self, index=0, error=None):
        callback, value = self.pending.pop(index)
        callback(value if error is None else None, error)


class NativePagesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.controller = MockController()
        self.pages = NativePages(self.controller.invoke)
        self.pages.pause_polling()

    def drain(self):
        for _ in range(8):
            self.app.processEvents()

    def tearDown(self):
        self.pages.stop_polling()
        self.pages.close()
        self.pages.deleteLater()
        self.drain()

    def edit(self, key, text):
        self.pages.fields[key].setText(text)
        self.pages._edited(key)

    def test_quality_baseline_requires_active_full_minute_and_survives_stop(self):
        quality = dict(seconds=59,mode_s=10,accepted=9,mode_ac=1,accepted_rate=.2)
        status = dict(state='receiving',input='usb',quality=quality)
        self.pages.update_status(status)
        self.assertFalse(self.pages.baseline_button.isEnabled())
        quality['seconds'] = 60
        self.pages.update_status(status)
        self.pages.baseline_button.click()
        self.assertIn('1 rejected', self.pages.baseline_summary.text())
        self.assertIn('unavailable', self.pages.baseline_summary.text())
        self.pages.update_status(dict(state='stopped'))
        self.assertFalse(self.pages.baseline_button.isEnabled())
        self.assertIn('0.2/s', self.pages.baseline_summary.text())
        self.pages.update_status(dict(state='receiving',input='sbs-tcp'))
        self.assertIn('decoded text', self.pages.quality_summary.text())

    def test_fields_defaults_password_and_input_visibility(self):
        self.assertEqual(set(self.pages.fields), {key for keys in GROUPS.values() for key in keys})
        self.assertTrue(all(self.pages._value(key) == DEFAULT[key] for key in self.pages.fields))
        self.assertEqual(self.pages.key_edit.echoMode(), QLineEdit.EchoMode.Password)
        combo = self.pages.fields['receiver']
        combo.setCurrentIndex(combo.findData('beast-tcp'))
        self.assertTrue(self.pages._rows['host'][0].isRowVisible(self.pages._rows['host'][1]))
        self.assertFalse(self.pages._rows['device'][0].isRowVisible(self.pages._rows['device'][1]))

    def test_radarcape_selection_defaults_port_and_preserves_saved_share_options(self):
        receiver = self.pages.fields['receiver']
        for key in ('feed_enabled', 'raw', 'bs', 'beast', 'contributor_enabled'):
            self.pages.fields[key].setChecked(True)
        receiver.setCurrentIndex(receiver.findData('radarcape-http'))
        self.assertEqual(self.pages._value('input_port'), 80)
        for key in ('feed_enabled', 'raw', 'bs', 'beast', 'contributor_enabled'):
            self.assertTrue(self.pages.fields[key].isChecked())
            self.assertFalse(self.pages.fields[key].isEnabled())
        self.assertIn('display-only', self.pages.input_mode_note.text())
        self.pages.update_settings(dict(DEFAULT, receiver='radarcape-http', input_port=8081,
                                        feed_enabled=True, raw=True, bs=True, beast=True,
                                        contributor_enabled=True), force=True)
        self.assertEqual(self.pages._value('input_port'), 8081)
        self.assertTrue(all(self.pages.fields[key].isChecked() for key in
                            ('feed_enabled', 'raw', 'bs', 'beast', 'contributor_enabled')))
        receiver.setCurrentIndex(receiver.findData('beast-tcp'))
        self.assertTrue(self.pages.fields['feed_enabled'].isEnabled())
        self.assertTrue(self.pages.fields['raw'].isEnabled())

    def test_sbs_serial_selector_uses_serial_controls(self):
        receiver = self.pages.fields['receiver']
        receiver.setCurrentIndex(receiver.findData('sbs-serial'))
        self.assertTrue(self.pages._rows['serial_port'][0].isRowVisible(self.pages._rows['serial_port'][1]))
        self.assertTrue(self.pages._rows['baudrate'][0].isRowVisible(self.pages._rows['baudrate'][1]))
        self.assertFalse(self.pages._rows['input_port'][0].isRowVisible(self.pages._rows['input_port'][1]))

    def test_radarcape_status_does_not_reuse_feeder_or_mlat_status(self):
        self.pages.update_status({
            'state': 'receiving', 'input': 'radarcape-http',
            'contributor_stream': {'state': 'listening', 'port': 31005, 'clients': 1},
            'feeder': {'state': 'running', 'monitor': {'feed_status': 'connected', 'mlat-ok': 'YES'}},
        })
        self.assertIn('paused', self.pages.contributor_status.text())
        self.assertIn('paused', self.pages.feeder_summary.text())
        self.assertIn('unavailable', self.pages.feeder_summary.text())
        self.assertNotIn('connected', self.pages.feeder_summary.text())
        self.assertIn('not sent', self.pages.mlat_diagnostics.text())
        self.assertIn('unavailable', self.pages.mlat_diagnostics.text())
        self.assertIn('No feeder status applies', self.pages.monitor_text.toPlainText())

    def test_unsaved_edit_survives_settings_refresh(self):
        self.edit('host', 'draft.example')
        self.pages.update_settings(dict(DEFAULT, host='saved.example'))
        self.assertEqual(self.pages.fields['host'].text(), 'draft.example')
        self.assertEqual(self.pages.config['host'], 'saved.example')

    def test_save_reload_and_running_state_controls(self):
        self.edit('host', '127.0.0.2')
        button = self.pages._protected_buttons[0]
        self.pages._save(('receiver', 'tuning', 'location'), button)
        self.drain()
        self.assertEqual(self.controller.settings['host'], '127.0.0.2')
        self.assertNotIn('host', self.pages._dirty)
        self.pages.update_status({'state': 'receiving', 'feeder': {'state': 'running',
            'monitor': {'feed_status': 'connected', 'mlat-ok': 'NOT-PERMITTED'}}})
        self.assertFalse(button.isEnabled())
        self.assertFalse(self.pages.start_button.isEnabled())
        self.assertTrue(self.pages.stop_button.isEnabled())
        self.assertIn('Not permitted by service', self.pages.feeder_summary.text())

    def test_fr24_mlat_diagnostics_separates_request_input_and_service_status(self):
        diagnostic = self.pages._format_mlat_diagnostics(
            {'state': 'running'}, {'mlat-ok': 'NOT-PERMITTED'}, 'sbs-tcp')
        self.assertIn('Request: Requested in settings, but Flightradar24 uploads are disabled.', diagnostic)
        self.assertIn('Input: sbs-tcp. SBS reports do not include', diagnostic)
        self.assertIn('Service: Flightradar24 reports that MLAT is not permitted', diagnostic)

        usb = self.pages._format_mlat_diagnostics({'state': 'connected to Flightradar24'},
            {'mlat-ok': 'NOT-PERMITTED', 'mlat_problem': 'mlat-disabled', 'timing_is_valid': '1'}, 'usb')
        for value in ('private, timestamped Beast stream', 'NOT-PERMITTED', 'timing_is_valid=1', 'mlat_problem=mlat-disabled'):
            self.assertIn(value, usb)

        unknown = self.pages._format_mlat_diagnostics({'state': 'running'}, {}, 'beast-tcp')
        self.assertIn('Waiting for the live Flightradar24 MLAT status', unknown)
        self.assertIn('Beast must retain valid receiver timestamps', unknown)

        self.pages.config['mlat'] = False
        disabled = self.pages._format_mlat_diagnostics({'state': 'stopped'}, {}, 'beast-tcp')
        self.assertIn('Request: Off in Flightradar24 settings.', disabled)
        self.assertIn('No live MLAT decision is available', disabled)

    def test_usb_selection(self):
        self.pages._scan(self.pages.scan_button)
        self.drain()
        self.pages.device_list.setCurrentRow(0)
        self.pages._use_device()
        self.assertEqual(self.pages._value('device'), '2')
        self.assertEqual(self.pages._value('receiver'), 'usb')

    def test_flarm_scan_excludes_primary_deduplicates_serial_and_saves_stable_identity(self):
        receiver = self.pages.fields['receiver']
        receiver.setCurrentIndex(receiver.findData('usb'))
        self.pages.fields['device'].setText('0')
        self.pages._flarm_settings = copy.deepcopy(self.controller.flarm)
        self.pages._scan_flarm_devices(self.pages.flarm_scan_button)
        self.drain()
        identities = [self.pages.flarm_device.itemData(i) for i in range(self.pages.flarm_device.count())]
        self.assertEqual(identities, ['rtl:second'])
        self.assertEqual(self.pages.flarm_device.currentData(Qt.ItemDataRole.UserRole + 1), '1')
        self.pages.flarm_enabled.setChecked(True)
        self.pages._save_flarm_settings(self.pages.flarm_save_button)
        self.drain()
        self.assertEqual(self.controller.flarm['device_key'], 'rtl:second')
        self.assertEqual(self.controller.flarm['device_serial'], '')
        self.assertEqual(self.controller.flarm['device_index'], '1')
        self.controller.flarm_devices[1]['index'] = '4'
        self.pages._scan_flarm_devices(self.pages.flarm_scan_button)
        self.drain()
        self.assertEqual(self.pages.flarm_device.currentData(), 'rtl:second')
        self.assertEqual(self.pages.flarm_device.currentData(Qt.ItemDataRole.UserRole + 1), '4')

    def test_flarm_save_failure_clears_pending_and_allows_retry(self):
        self.pages._flarm_settings = copy.deepcopy(self.controller.flarm)
        self.pages.flarm_device.addItem('Second tuner', 'SERIAL-SECOND')
        self.pages.flarm_device.setItemData(0, '1', Qt.ItemDataRole.UserRole + 1)
        self.pages.flarm_device.setItemData(0, 'SERIAL-SECOND', Qt.ItemDataRole.UserRole + 2)
        self.pages.flarm_enabled.setChecked(True)
        self.controller.flarm_failure = RuntimeError('synthetic FLARM service failure')
        self.pages._save_flarm_settings(self.pages.flarm_save_button)
        self.drain()
        self.assertFalse(self.pages._flarm_pending)
        self.controller.flarm_failure = None
        self.pages._save_flarm_settings(self.pages.flarm_save_button)
        self.drain()
        self.assertEqual(self.controller.flarm['device_serial'], 'SERIAL-SECOND')
        self.assertFalse(self.pages._flarm_pending)

    def test_flarm_legacy_saved_serial_migrates_to_reenumerated_key(self):
        self.controller.flarm_devices = [
            {'FriendlyName': 'Primary', 'Status': 'ready', 'device_key': 'rtl:primary',
             'serial': 'SERIAL-PRIMARY', 'index': '0'},
            {'FriendlyName': 'Second tuner · 0bda:2838', 'Status': 'ready', 'device_key': 'rtl:second',
             'serial': 'LEGACY-SERIAL', 'index': '5'},
        ]
        self.pages._flarm_settings = {'enabled': False, 'supported': True, 'scan_allowed': True,
            'device_key': '', 'device_serial': 'LEGACY-SERIAL', 'device_index': '1'}
        self.pages._scan_flarm_devices(self.pages.flarm_scan_button)
        self.drain()
        self.assertEqual(self.pages.flarm_device.currentData(), 'rtl:second')
        self.assertEqual(self.pages.flarm_device.currentData(Qt.ItemDataRole.UserRole + 1), '5')
        self.pages.flarm_enabled.setChecked(True)
        self.pages._save_flarm_settings(self.pages.flarm_save_button)
        self.drain()
        self.assertEqual(self.controller.flarm['device_key'], 'rtl:second')
        self.assertEqual(self.controller.flarm['device_serial'], 'LEGACY-SERIAL')

    def test_flarm_status_handles_untrusted_counter_values(self):
        self.pages._update_flarm_settings({'supported': True, 'enabled': False,
            'frames': 'unknown', 'tracks_count': None, 'frequency_band_mhz': [917.0, 926.2]})
        self.assertIn('0 messages received · 0 nearby aircraft', self.pages.flarm_status.text())

    def test_flarm_scan_is_gated_when_platform_cannot_scan_safely(self):
        self.pages._flarm_settings = {'supported': True, 'scan_allowed': False,
                                      'support_message': 'Stop the primary receiver before scanning.'}
        self.pages._scan_flarm_devices(self.pages.flarm_scan_button)
        self.drain()
        self.assertEqual(self.controller.pending, [])
        self.assertIn('Stop the primary receiver', self.pages.banner.text())

    def test_import_requires_current_preview_and_clears_text(self):
        self.pages.ini_text.setPlainText('receiver=beast-tcp')
        self.pages._preview_import(self.pages.preview_button)
        self.drain()
        self.assertTrue(self.pages.apply_button.isEnabled())
        self.pages.ini_text.appendPlainText('host=localhost:30005')
        self.assertFalse(self.pages.apply_button.isEnabled())
        self.pages._preview_import(self.pages.preview_button)
        self.drain()
        self.pages._apply_import(self.pages.apply_button)
        self.drain()
        self.assertFalse(self.pages.ini_text.toPlainText())
        self.assertEqual(self.pages._value('receiver'), 'beast-tcp')
        self.assertFalse(self.pages._dirty)

    def test_key_and_official_wizard(self):
        self.pages.key_edit.setText('synthetic-test-key')
        self.pages._save_key(self.pages.key_save_button)
        self.drain()
        self.assertFalse(self.pages.key_edit.text())
        self.assertTrue(self.pages.has_key)
        self.pages._start_signup(self.pages.register_button)
        self.drain()
        self.assertTrue(self.pages.signup_answer.isEnabled())
        self.assertEqual(self.pages.signup_text.toPlainText(), 'Email:')
        self.pages.signup_answer.setText('synthetic answer')
        self.pages._answer_signup()
        self.drain()
        self.assertFalse(self.pages.signup_answer.text())
        self.assertEqual(self.pages.signup_text.toPlainText(), 'Location:')
        self.pages._stop_signup(self.pages.cancel_signup_button)
        self.drain()
        self.assertFalse(self.pages.signup_answer.isEnabled())
        self.assertFalse(self.pages._signup_open)

    def test_save_preserves_new_invalid_draft_and_blocks_competing_saves(self):
        self.controller.defer = True
        self.edit('latitude', '1.25')
        self.edit('longitude', '2.5')
        button = self.pages._protected_buttons[0]
        self.pages._save(('receiver', 'tuning', 'location'), button)
        self.assertTrue(all(not item.isEnabled() for item in self.pages._protected_buttons))
        self.edit('latitude', '-')
        self.controller.complete()
        self.controller.complete()
        self.assertEqual(self.pages.fields['latitude'].text(), '-')
        self.assertEqual(self.pages.config['latitude'], 1.25)
        self.assertIn('latitude', self.pages._dirty)
        self.assertTrue(button.isEnabled())

    def test_stale_settings_and_preview_responses_are_ignored(self):
        self.controller.defer = True
        self.controller.settings['host'] = 'old.example'
        self.pages.refresh_settings()
        self.pages._request('/api/key', {'key': 'synthetic'}, button=self.pages.key_save_button)
        self.controller.complete()
        self.assertNotEqual(self.pages.config['host'], 'old.example')
        self.controller.complete()
        self.pages.ini_text.setPlainText('receiver=usb')
        self.pages._preview_import(self.pages.preview_button)
        self.pages.ini_text.setPlainText('receiver=beast-tcp')
        self.controller.complete()
        self.assertFalse(self.pages.apply_button.isEnabled())
        self.assertIsNone(self.pages._import_preview)

    def test_error_and_shutdown_pause_keep_controls_usable(self):
        self.controller.defer = True
        self.pages._request('/api/key', {'key': 'synthetic'}, button=self.pages.key_save_button)
        self.pages.pause_polling()
        self.controller.complete(error=ValueError('Synthetic failure'))
        self.assertTrue(self.pages.key_save_button.isEnabled())
        self.assertEqual(self.pages.banner.text(), 'Synthetic failure')
        self.assertFalse(self.pages._closed)
        self.pages.resume_polling()
        self.assertTrue(self.pages._timer.isActive())
        self.pages.refresh_logs()
        self.pages.pause_polling()
        self.controller.complete()
        self.assertIn('Synthetic log', self.pages.log_output.toPlainText())
        self.pages.stop_polling()
        self.pages.resume_polling()
        self.assertFalse(self.pages._timer.isActive())


if __name__ == '__main__':
    unittest.main()
