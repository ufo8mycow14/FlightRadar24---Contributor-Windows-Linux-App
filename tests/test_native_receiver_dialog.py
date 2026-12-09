"""Check the native receiver tabs with asynchronous history replies."""
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

try:
    from PySide6.QtWidgets import QApplication
except ImportError as error:
    raise unittest.SkipTest('Qt is required for the receiver dialog') from error

from frw.native_receiver_tools import ReceiverViewsDialog


class ReceiverDialogTests(unittest.TestCase):
    def test_only_visible_history_is_requested_and_late_replies_are_ignored(self):
        app = QApplication.instance() or QApplication([])
        calls = []
        dialog = ReceiverViewsDialog(lambda path, data, callback: calls.append((path, callback)))
        self.addCleanup(dialog.close)
        config = {'latitude': -34.9, 'longitude': 138.6}
        status = {'state': 'receiving', 'input': 'iq-file', 'aircraft': []}
        dialog.update_receiver(status, config, '')
        dialog.show()
        app.processEvents()
        dialog.update_receiver(status, config, '')
        self.assertIn('Start live reception', dialog.note.text())
        self.assertEqual(calls, [])

        dialog.tabs.setCurrentIndex(1)
        dialog.update_receiver(status, config, '')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], '/api/receiver-coverage')
        dialog.tabs.setCurrentIndex(2)
        self.assertEqual(calls[1][0], '/api/receiver-performance')
        calls[0][1](None, 'old coverage request')
        self.assertNotIn('old coverage request', dialog.note.text())
        calls[1][1]({'points': [], 'history_enabled': True})
        dialog.update_receiver(status, config, '')
        self.assertEqual(len(calls), 2)
        dialog.hide()
        dialog.update_receiver(status, config, '')
        self.assertEqual(len(calls), 2)
