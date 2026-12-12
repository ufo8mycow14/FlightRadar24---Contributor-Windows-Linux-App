"""Check the Shipping connections dialog without any radio or network access."""
from pathlib import Path
import os
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs'), str(ROOT / 'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication, QLineEdit, QWidget
except ImportError as error:
    raise unittest.SkipTest('PySide6 is required for native shipping settings.') from error

from frw.marine_exchange import MarineExchange
from frw.native_marine_settings import MarineSettings


class MarineSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.exchange = MarineExchange(Path(folder.name))
        self.addCleanup(self.exchange.close)
        self.owner = QWidget()
        self.addCleanup(self.owner.deleteLater)
        self.pending = []
        sources = [dict(source='serial', name='Test AIS', id='12345678', enabled=True),
                   dict(source='udp', name='Remote', id='abcdef01', enabled=True),
                   dict(source='serial', name='Disabled', id='87654321', enabled=False)]
        self.dialog = MarineSettings(lambda *args: self.pending.append(args), lambda: (2, 1, 3, 4), sources, self.owner)
        self.addCleanup(self.dialog.close)

    def test_no_requests_or_edits_after_failed_or_blocked_load(self):
        path, data, loaded = self.pending.pop()
        self.assertEqual(path, '/api/marine/settings')
        self.assertIsNone(data)
        loaded(None, 'Unavailable')
        self.assertFalse(self.dialog.body.isEnabled())
        loaded(dict(self.exchange.settings(), blocked=True, has_key=True), None)
        self.dialog.save.click()
        self.dialog.request.click()
        self.assertEqual(self.pending, [])

    def test_only_enabled_serial_sources_and_explicit_secret_changes(self):
        self.pending.pop()[2](self.exchange.settings(), None)
        dialog = self.dialog
        self.assertEqual(dialog.source.count(), 1)
        self.assertEqual(dialog.key.echoMode(), QLineEdit.EchoMode.Password)
        self.assertFalse(dialog.enable.isChecked())
        self.assertFalse(dialog.request.isEnabled())
        dialog.key.setText('synthetic')
        dialog.identities.setText('123456789')
        dialog.save.click()
        path, changes, saved = self.pending.pop()
        self.assertEqual(path, '/api/marine/settings')
        self.assertEqual(changes['destinations'], {})
        saved(None, 'Storage unavailable')
        self.assertFalse(dialog.request.isEnabled())
        saved(self.exchange.configure(changes, set()), None)
        self.assertFalse(dialog.key.text())
        dialog.save.click()
        _, updates, done = self.pending.pop()
        self.assertNotIn('api_key', updates)
        done(self.exchange.configure(updates, set()), None)
        dialog.request.click()
        path, data, _ = self.pending.pop()
        self.assertEqual((path, data), ('/api/marine/refresh', {}))

    def test_imo_filters_and_station_poll_keep_unsaved_changes(self):
        dialog = self.dialog
        self.pending.pop()[2](self.exchange.settings(), None)
        self.assertEqual(dialog.max_age.value(), 10)
        self.assertFalse(dialog.check_station.isEnabled())
        dialog.key.setText('synthetic')
        dialog.imo.setText('9876543')
        dialog.max_age.setValue(3)
        dialog.station_id.setText('42')
        dialog.save.click()
        _, patch, done = self.pending.pop()
        self.assertEqual((patch['imo'], patch['max_age_minutes']), ('9876543', 3))
        self.assertNotIn('station_id', patch)
        settings = self.exchange.configure(patch, set())
        done(settings, None)
        dialog.imo.setText('1234567')
        dialog.check_station.click()
        path, request, respond = self.pending.pop()
        self.assertEqual((path, request), ('/api/marine/refresh', {'station_id': '42'}))
        respond(dict(settings, request_pending=True), None)
        self.assertTrue(dialog.poll.isActive())
        self.assertFalse(dialog.reload.isEnabled())
        dialog.poll.stop()
        dialog.poll.timeout.emit()
        path, request, respond = self.pending.pop()
        self.assertEqual((path, request), ('/api/marine/settings', None))
        respond(dict(settings, message='Checked'), None)
        self.assertEqual(dialog.status.text(), 'Checked')
        self.assertEqual(dialog.imo.text(), '1234567')
        self.assertTrue(dialog.save.isEnabled())

    def test_station_only_key_needs_no_position_filter_and_polling_stops(self):
        dialog = self.dialog
        settings = self.exchange.configure({'api_key': 'synthetic'}, set())
        self.pending.pop()[2](settings, None)
        self.assertFalse(dialog.request.isEnabled())
        self.assertTrue(dialog.check_station.isEnabled())
        dialog.station_id.setText('42')
        dialog.check_station.click()
        dialog.polls_remaining = 0
        self.pending.pop()[2](dict(settings, request_pending=True), None)
        self.assertFalse(dialog.poll.isActive())
        self.assertIn('Ships panel', dialog.status.text())
        self.assertTrue(dialog.reload.isEnabled())
        self.assertFalse(dialog.request.isEnabled())
