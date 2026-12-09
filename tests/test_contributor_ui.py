"""Focused UI checks for the optional FlightAware and OpenSky feeder output."""
from pathlib import Path
import os
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs'), str(ROOT / 'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

try:
    from PySide6.QtWidgets import QApplication, QPushButton
except ImportError as error:
    raise unittest.SkipTest('Native Qt dependencies are not installed.') from error

from frw.native_pages import NativePages


class ContributorUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.invoke = Mock()
        self.pages = NativePages(self.invoke)
        self.pages.pause_polling()

    def tearDown(self):
        self.pages.stop_polling()
        self.pages.close()
        self.pages.deleteLater()
        self.app.processEvents()

    def test_contributor_controls_save_with_data_settings(self):
        self.assertFalse(self.pages._value('contributor_enabled'))
        self.assertEqual(self.pages._value('contributor_port'), 31005)
        self.assertEqual(self.pages._value('contributor_bind'), '127.0.0.1')
        self.pages.fields['contributor_enabled'].setChecked(True)
        access = self.pages.fields['contributor_bind']
        access.setCurrentIndex(access.findData('0.0.0.0'))
        self.pages.fields['contributor_port'].setValue(31006)
        save = next(b for b in self.pages.findChildren(QPushButton)
                    if b.text() == 'Save data and operation settings')
        save.click()
        path, data, _callback = self.invoke.call_args.args
        self.assertEqual(path, '/api/settings')
        self.assertTrue(data['settings']['contributor_enabled'])
        self.assertEqual(data['settings']['contributor_bind'], '0.0.0.0')
        self.assertEqual(data['settings']['contributor_port'], 31006)
        self.assertFalse(data['settings']['feed_enabled'])

    def test_status_separates_tcp_connections_from_provider_acceptance(self):
        self.pages.update_status({'state': 'receiving', 'contributor_stream': {
            'state': 'listening', 'bind': '0.0.0.0', 'port': 31005, 'clients': 2,
            'message': 'Listening.'
        }})
        self.assertIn('this PC’s LAN address:31005', self.pages.contributor_status.text())
        self.assertIn('2 TCP connections', self.pages.contributor_status.text())
        self.assertIn('Check each provider account for recent uploads', self.pages.contributor_status.text())
        self.assertNotIn('0.0.0.0:31005', self.pages.contributor_status.text())


if __name__ == '__main__':
    unittest.main(verbosity=2)
