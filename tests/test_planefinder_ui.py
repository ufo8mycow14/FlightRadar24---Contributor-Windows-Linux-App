"""Plane Finder settings controls use only the local application controller."""
from pathlib import Path
import copy
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs'), str(ROOT / 'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QLineEdit
    from PySide6.QtGui import QDesktopServices
except ImportError as error:
    raise unittest.SkipTest('Native Qt dependencies are not installed.') from error

from frw.native_pages import NativePages
from frw.planefinder import PlaneFinderService
from frw.control import Controller as ApplicationController
from frw.planefinder_registration import registration_draft
from urllib.parse import parse_qs, urlsplit


class Controller:
    def __init__(self):
        self.snapshot = {
            'enabled': False,
            'receive_metadata': False,
            'has_share_code': False,
            'state': 'stopped',
            'message': '',
            'latitude': -34.9,
            'longitude': 138.6,
            'sent': 0,
            'queued': 0,
            'metadata_count': 0,
        }
        self.calls = []
        self.registration_error = None
        self.created_code = False
        self.registration_recovery = False

    def invoke(self, path, data, callback):
        self.calls.append((path, copy.deepcopy(data)))
        if path == '/api/planefinder':
            if data is None:
                result = copy.deepcopy(self.snapshot)
            else:
                self.snapshot.update({key: value for key, value in data.items() if key != 'share_code'})
                self.snapshot['has_share_code'] = bool(data.get('share_code')) or self.snapshot['has_share_code']
                if data.get('share_code'):
                    self.snapshot['has_recovery_code'] = False
                    self.snapshot.pop('registration_warning', None)
                result = copy.deepcopy(self.snapshot)
        elif path == '/api/planefinder/disconnect':
            self.snapshot.update(enabled=False, receive_metadata=False, has_share_code=False,
                                 has_recovery_code=False, state='stopped')
            self.snapshot.pop('registration_warning', None)
            result = {'ok': True}
        elif path == '/api/planefinder/register':
            if self.registration_error is not None:
                QTimer.singleShot(0, lambda: callback(None, self.registration_error))
                return
            result = {'mailto': registration_draft(self.snapshot['latitude'], self.snapshot['longitude'])}
        elif path == '/api/planefinder/register-code':
            if self.registration_error is not None:
                QTimer.singleShot(0, lambda: callback(None, self.registration_error))
                return
            self.created_code = True
            if self.registration_recovery:
                self.snapshot.update(has_share_code=False, has_recovery_code=True,
                                     registration_warning='Windows could not save the issued code securely.')
            else:
                self.snapshot.update(has_share_code=True, has_recovery_code=False)
            result = copy.deepcopy(self.snapshot)
        elif path == '/api/planefinder/copy-code':
            result = {'share_code': 'test-receiver-code'}
        else:
            result = {'ok': True}
        QTimer.singleShot(0, lambda: callback(result, None))


class PlaneFinderSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.controller = Controller()
        self.pages = NativePages(self.controller.invoke)
        self.pages.pause_polling()

    def tearDown(self):
        self.pages.stop_polling()
        self.pages.close()
        self.pages.deleteLater()
        self.app.processEvents()

    def drain(self):
        for _ in range(8):
            self.app.processEvents()

    def test_share_code_is_masked_and_saved_without_echoing_secret(self):
        self.assertEqual(self.pages.planefinder_code.echoMode(), QLineEdit.EchoMode.Password)
        self.pages.planefinder_code.setText('example-share-code')
        self.pages.planefinder_enabled.setChecked(True)
        self.pages.planefinder_metadata.setChecked(True)
        self.pages._save_planefinder(self.pages.planefinder_save)
        self.drain()
        saved = [data for path, data in self.controller.calls if path == '/api/planefinder' and data]
        self.assertEqual(saved[-1], {
            'enabled': True,
            'receive_metadata': True,
            'share_code': 'example-share-code',
        })
        self.assertEqual(self.pages.planefinder_code.text(), '')
        self.assertNotIn('example-share-code', self.pages.planefinder_status.text())

    def test_live_sharing_requires_a_receiver_share_code(self):
        self.pages.planefinder_enabled.setChecked(True)
        self.pages._save_planefinder(self.pages.planefinder_save)
        self.drain()
        self.assertFalse(any(path == '/api/planefinder' and data for path, data in self.controller.calls))
        self.assertIn('Enter a receiver share code', self.pages.banner.text())

    def test_dedicated_save_keeps_unsaved_sharing_choice_and_uses_confirmed_state(self):
        self.drain()
        self.pages.planefinder_code.setText('dummy-manual-code')
        self.pages._planefinder_code_edited('dummy-manual-code')
        self.pages.planefinder_enabled.setChecked(True)
        self.pages.planefinder_save_code.click()
        self.drain()
        saved = [data for path, data in self.controller.calls if path == '/api/planefinder' and data]
        self.assertEqual(saved[-1], {'share_code': 'dummy-manual-code'})
        self.assertTrue(self.pages.planefinder_enabled.isChecked())
        self.assertFalse(self.controller.snapshot['enabled'])
        self.assertFalse(self.pages.planefinder_code.text())
        self.assertIn('saved securely', self.pages.planefinder_code_status.text())

    def test_location_and_transmission_status_are_displayed(self):
        self.pages._planefinder_dirty = False
        self.pages.update_planefinder({
            'enabled': True,
            'receive_metadata': True,
            'has_share_code': True,
            'state': 'sending',
            'message': 'Connected',
            'latitude': -34.9,
            'longitude': 138.6,
            'sent': 12,
            'queued': 0,
            'metadata_count': 3,
            'mlat_status': 'unsupported_receiver',
            'mlat_message': 'This sender cannot provide Plane Finder MLAT timing.',
        })
        self.assertIn('-34.9, 138.6', self.pages.planefinder_location.text())
        self.assertIn('12 observations sent', self.pages.planefinder_status.text())
        self.assertIn('3 aircraft details cached', self.pages.planefinder_status.text())
        self.assertIn('Plane Finder MLAT (unsupported_receiver)', self.pages.planefinder_status.text())
        self.assertIn('cannot provide Plane Finder MLAT timing', self.pages.planefinder_status.text())
        self.assertFalse(self.pages._planefinder_dirty)

    def test_settings_and_disconnect_remain_available_while_receiver_runs(self):
        self.pages._running = True
        self.pages.update_planefinder({
            'has_share_code': True,
            'enabled': True,
            'receive_metadata': True,
            'state': 'sending',
        })
        self.assertTrue(self.pages.planefinder_save.isEnabled())
        self.assertTrue(self.pages.planefinder_disconnect.isEnabled())

    def test_disconnect_uses_dedicated_controller_operation(self):
        self.pages.planefinder_email.setText('pilot@example.com')
        self.pages.planefinder_registration_status.setText('Old creation result')
        self.pages._disconnect_planefinder(self.pages.planefinder_disconnect)
        self.drain()
        self.assertIn(('/api/planefinder/disconnect', {}), self.controller.calls)
        self.assertFalse(self.pages.planefinder_enabled.isChecked())
        self.assertEqual(self.pages.planefinder_email.text(), '')
        self.assertEqual(self.pages.planefinder_registration_status.text(), '')

    def test_registration_opens_reviewable_email_draft_without_account_mutation(self):
        with patch.object(QDesktopServices, 'openUrl', return_value=True) as open_url:
            self.pages._register_planefinder_support(self.pages.planefinder_request_support)
            self.drain()
        self.assertIn(('/api/planefinder/register', {}), self.controller.calls)
        open_url.assert_called_once()
        self.assertTrue(open_url.call_args.args[0].toString().startswith('mailto:support@planefinder.net?'))
        self.assertFalse(self.controller.snapshot['has_share_code'])
        self.assertFalse(self.pages.planefinder_enabled.isChecked())
        self.assertIn('Review the draft', self.pages.banner.text())

    def test_registration_requests_code_with_email_and_keeps_sharing_off(self):
        self.assertIs(self.pages.planefinder_email_label.buddy(), self.pages.planefinder_email)
        self.pages.planefinder_email.setText('pilot@example.com')
        self.pages.update_planefinder({'has_share_code': False, 'latitude': -34.9, 'longitude': 138.6})
        self.assertEqual(self.pages.planefinder_email.text(), 'pilot@example.com')
        self.pages._register_planefinder(self.pages.planefinder_register)
        self.drain()
        self.assertIn(('/api/planefinder/register-code', {'email': 'pilot@example.com'}), self.controller.calls)
        self.assertTrue(self.controller.snapshot['has_share_code'])
        self.assertFalse(self.controller.snapshot['enabled'])
        self.assertFalse(self.pages.planefinder_enabled.isChecked())
        self.assertIn('stored securely', self.pages.planefinder_registration_status.text())
        self.assertFalse(self.pages.planefinder_copy_code.isHidden())
        self.assertNotIn('test-receiver-code', self.pages.planefinder_status.text())

    def test_persistence_failure_offers_recovery_copy_and_instructions_until_saved(self):
        self.controller.registration_recovery = True
        self.pages.planefinder_email.setText('pilot@example.com')
        self.pages._register_planefinder(self.pages.planefinder_register)
        self.drain()
        warning = self.pages.planefinder_registration_status.text()
        self.assertIn('could not save', warning)
        self.assertIn('Copy share code', warning)
        self.assertIn('paste it into the receiver share code field', warning)
        self.assertIn('Disconnect to discard', warning)
        self.assertNotIn('stored securely', warning)
        self.assertFalse(self.pages.planefinder_enabled.isEnabled())
        self.assertFalse(self.pages.planefinder_register.isEnabled())
        self.assertFalse(self.pages.planefinder_request_support.isEnabled())
        self.assertFalse(self.pages.planefinder_copy_code.isHidden())

        self.pages.update_planefinder(copy.deepcopy(self.controller.snapshot))
        self.assertEqual(self.pages.planefinder_registration_status.text(), warning)
        self.assertFalse(self.pages.planefinder_enabled.isEnabled())

        self.pages._copy_planefinder_code(self.pages.planefinder_copy_code)
        self.drain()
        self.assertEqual(self.app.clipboard().text(), 'test-receiver-code')
        self.pages.planefinder_code.setText(self.app.clipboard().text())
        self.pages._sync_buttons()
        self.assertTrue(self.pages.planefinder_enabled.isEnabled())
        self.pages.planefinder_enabled.setChecked(True)
        self.pages._save_planefinder(self.pages.planefinder_save)
        self.drain()
        self.assertTrue(self.controller.snapshot['has_share_code'])
        self.assertFalse(self.controller.snapshot['has_recovery_code'])

    def test_disconnect_discards_recovery_code_warning(self):
        self.controller.snapshot.update(has_recovery_code=True,
            registration_warning='Windows could not save the issued code securely.')
        self.pages.update_planefinder(copy.deepcopy(self.controller.snapshot))
        self.pages._disconnect_planefinder(self.pages.planefinder_disconnect)
        self.drain()
        self.assertFalse(self.controller.snapshot['has_recovery_code'])
        self.assertEqual(self.pages.planefinder_registration_status.text(), '')

    def test_registration_requires_email_before_request(self):
        self.pages._register_planefinder(self.pages.planefinder_register)
        self.assertFalse(any(path == '/api/planefinder/register-code' for path, _ in self.controller.calls))
        self.assertIn('email address', self.pages.banner.text())

    def test_code_copy_is_explicit_and_uses_secure_controller_operation(self):
        self.pages._planefinder_config['has_recovery_code'] = True
        self.pages._copy_planefinder_code(self.pages.planefinder_copy_code)
        self.drain()
        self.assertIn(('/api/planefinder/copy-code', {}), self.controller.calls)
        self.assertEqual(self.app.clipboard().text(), 'test-receiver-code')
        self.assertNotIn('test-receiver-code', self.pages.planefinder_status.text())

    def test_missing_mail_handler_shows_prepared_email_without_copying_until_requested(self):
        self.app.clipboard().setText('preserve existing clipboard')
        with patch.object(QDesktopServices, 'openUrl', return_value=False):
            self.pages._register_planefinder_support(self.pages.planefinder_request_support)
            self.drain()
        self.assertFalse(self.pages.planefinder_registration_fallback.isHidden())
        draft = self.pages.planefinder_registration_fallback.toPlainText()
        self.assertIn('support@planefinder.net', draft)
        self.assertIn('Receiver latitude: -34.900000', draft)
        self.assertIn('Receiver longitude: 138.600000', draft)
        self.assertEqual(self.app.clipboard().text(), 'preserve existing clipboard')

        self.pages._copy_planefinder_request(self.pages.planefinder_copy_request)
        self.assertEqual(self.app.clipboard().text(), draft)

    def test_registration_error_is_reported_without_retry_or_mail_launch(self):
        self.controller.registration_error = RuntimeError('No saved receiver location.')
        with patch.object(QDesktopServices, 'openUrl') as open_url:
            self.pages.planefinder_email.setText('pilot@example.com')
            self.pages._register_planefinder(self.pages.planefinder_register)
            self.drain()
        registrations = [call for call in self.controller.calls if call[0] == '/api/planefinder/register-code']
        self.assertEqual(len(registrations), 1)
        self.assertTrue(self.pages.planefinder_register.isEnabled())
        self.assertIn('No saved receiver location', self.pages.banner.text())
        open_url.assert_not_called()


class PlaneFinderWindowsPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @unittest.skipUnless(os.name == 'nt', 'Plane Finder credential restart check requires Windows DPAPI.')
    def test_native_code_save_restart_and_no_location_error_keep_sharing_off(self):
        class Log:
            def add(self, *_args):
                pass

        class Receiver:
            def __init__(self, profile):
                self.settings = SimpleNamespace(
                    directory=Path(profile),
                    value={'latitude': None, 'longitude': None},
                )
                self.planefinder = PlaneFinderService(profile)
                self.log = Log()

            def planefinder_status(self):
                return {**self.planefinder.snapshot(), 'latitude': None, 'longitude': None}

        def make_pages(profile):
            receiver = Receiver(profile)
            controller = ApplicationController(receiver, lambda: None)

            def invoke(path, data=None, callback=None):
                result = controller.execute(path, 'GET' if data is None else 'POST', data)
                if result.status >= 400:
                    callback(None, RuntimeError(result.data['error']))
                elif callback is not None:
                    callback(result.data, None)

            pages = NativePages(invoke)
            pages.pause_polling()
            return receiver, pages

        with tempfile.TemporaryDirectory(prefix='planefinder-native-dpapi-') as profile:
            receiver, pages = make_pages(profile)
            self.assertFalse(pages.planefinder_enabled.isChecked())
            self.assertFalse(receiver.planefinder.preferences()['has_share_code'])
            self.assertIsNone(receiver.settings.value['latitude'])
            self.assertIsNone(receiver.settings.value['longitude'])

            code = 'synthetic-native-share-code'
            pages.planefinder_code.setText(code)
            pages._planefinder_code_edited(code)
            pages.planefinder_save_code.click()
            self.app.processEvents()
            saved = receiver.planefinder.snapshot()
            self.assertTrue(saved['has_share_code'], pages.banner.text())
            self.assertFalse(saved['enabled'])
            self.assertEqual(pages.planefinder_code.text(), '')
            self.assertIn('saved securely', pages.planefinder_code_status.text())
            self.assertNotIn(code, pages.planefinder_status.text())
            self.assertNotIn(code.encode('ascii'), receiver.planefinder._code_path.read_bytes())
            self.assertIsNone(receiver.planefinder._transport)
            self.assertFalse(receiver.planefinder._receiver_active)
            pages.stop_polling()
            pages.close()
            pages.deleteLater()
            self.app.processEvents()

            restarted, restarted_pages = make_pages(profile)
            self.assertTrue(restarted.planefinder.preferences()['has_share_code'])
            self.assertEqual(restarted.planefinder.copy_share_code(), code)
            self.assertFalse(restarted.planefinder.preferences()['enabled'])
            self.assertFalse(restarted_pages.planefinder_enabled.isChecked())
            self.assertIn('saved securely', restarted_pages.planefinder_code_status.text())

            restarted_pages.planefinder_enabled.setChecked(True)
            restarted_pages.planefinder_save.click()
            self.app.processEvents()
            self.assertIn('Save the receiver latitude and longitude', restarted_pages.banner.text())
            self.assertTrue(restarted_pages.planefinder_enabled.isChecked())
            self.assertFalse(restarted.planefinder.preferences()['enabled'])
            self.assertTrue(restarted.planefinder.preferences()['has_share_code'])
            self.assertIsNone(restarted.planefinder._transport)
            restarted_pages.stop_polling()
            restarted_pages.close()
            restarted_pages.deleteLater()
            self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
