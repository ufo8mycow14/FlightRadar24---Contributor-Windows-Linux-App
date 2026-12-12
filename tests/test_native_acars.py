"""Native local message feed preserves decoder text and safe aircraft identity."""
from pathlib import Path
import os
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs'), str(ROOT / 'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

try:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton
except ImportError as error:
    raise unittest.SkipTest('PySide6 Essentials are needed for native message feed tests.') from error

from frw.native_acars import AcarsFeedPanel
from frw.acars_feed import build_acars_feed


class NativeAcarsFeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.panel = AcarsFeedPanel()
        self.panel.show()
        self.addCleanup(self.panel.close)

    def test_message_snapshot_shows_exact_text_and_metadata_in_utc(self):
        self.panel.set_feed({
            'available': True,
            'total': 1,
            'sources': [{'name': 'North receiver', 'connected': True, 'state': 'receiving'}],
            'messages': [{
                'id': 'message-1', 'timestamp': 0, 'protocol': 'acars',
                'protocol_name': 'ACARS', 'source_id': 'rx-1',
                'source_name': 'North receiver', 'icao': 'ABC123',
                'registration': 'VH-ABC', 'callsign': 'QFA12',
                'flight_number': 'QF12', 'direction': 'downlink',
                'label': 'H1', 'text': '  Exact  decoder\ntext  ', 'link_test': False,
            }],
        })
        self.app.processEvents()

        labels = [label.text() for label in self.panel.cards_widget.findChildren(QLabel)]
        card = self.panel._cards['message-1']
        self.assertEqual(card._text.toPlainText(), '  Exact  decoder\ntext  ')
        self.assertTrue(any('Received 00:00:00 UTC' == text for text in labels))
        self.assertTrue(any('QFA12' in text for text in labels))
        self.assertTrue(any('H1' in text for text in labels))
        self.assertIn('1 source receiving', self.panel.summary.text())
        self.assertTrue(self.panel.cards_widget.findChildren(QPushButton))

    def test_link_tests_are_hidden_by_default_and_search_filters_visible_rows(self):
        rows = [
            {'id': 'test', 'timestamp': 10, 'protocol': 'acars', 'text': 'test link', 'link_test': True},
            {'id': 'real', 'timestamp': 11, 'protocol': 'vdl2', 'text': 'Arrival gate 24', 'link_test': False},
        ]
        self.panel.set_feed({'available': True, 'total': 2, 'sources': [], 'messages': rows})
        self.app.processEvents()
        texts = [label.text() for label in self.panel.cards_widget.findChildren(QLabel) if label.isVisible()]
        texts += [card._text.toPlainText() for card in self.panel._cards.values() if card.isVisible()]
        self.assertFalse(any('test link' in text for text in texts))
        self.assertTrue(any('Arrival gate 24' in text for text in texts))

        self.panel.hide_link_tests.setChecked(False)
        self.panel.search.setText('test link')
        self.app.processEvents()
        texts = [label.text() for label in self.panel.cards_widget.findChildren(QLabel) if label.isVisible()]
        texts += [card._text.toPlainText() for card in self.panel._cards.values() if card.isVisible()]
        self.assertTrue(any('test link' in text for text in texts))
        self.assertFalse(any('Arrival gate 24' in text for text in texts))

    def test_empty_unavailable_error_and_clear_states_are_explicit(self):
        self.panel.set_feed({'available': False, 'total': 0, 'sources': [], 'messages': []})
        self.assertIn('No message sources', self.panel.status.text())
        self.panel.set_feed({'available': True, 'total': 0, 'sources': [], 'messages': []})
        self.assertIn('Waiting for received messages', self.panel.status.text())
        self.panel.set_error('Local request failed')
        self.assertIn('Local request failed', self.panel.status.text())
        self.panel.set_feed({'available': True, 'total': 1, 'sources': [], 'messages': [
            {'id': 'message', 'protocol': 'acars', 'text': 'Clearable'}]})
        self.panel.clear_feed()
        self.assertFalse(self.panel._messages)

    def test_only_valid_icao_addresses_offer_aircraft_inspection(self):
        self.panel.set_feed({'available': True, 'total': 2, 'sources': [], 'messages': [
            {'id': 'valid', 'protocol': 'acars', 'icao': 'abc123', 'text': 'Valid'},
            {'id': 'bad', 'protocol': 'acars', 'icao': 'AB12XZ', 'text': 'Bad'},
        ]})
        self.app.processEvents()
        buttons = [button for button in self.panel.cards_widget.findChildren(
            QPushButton, 'acarsInspectAircraft') if button.isVisible()]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].text(), 'Inspect aircraft ABC123')
        selected = []
        self.panel.aircraftSelected.connect(selected.append)
        buttons[0].click()
        self.assertEqual(selected, ['ABC123'])

    def test_newest_first_order_is_preserved(self):
        self.panel.set_feed({'available': True, 'total': 2, 'sources': [], 'messages': [
            {'id': 'new', 'timestamp': 20, 'protocol': 'acars', 'text': 'Newest'},
            {'id': 'old', 'timestamp': 10, 'protocol': 'acars', 'text': 'Older'},
        ]})
        self.app.processEvents()
        cards = self.panel.cards_widget.findChildren(QFrame, 'acarsMessageCard')
        self.assertEqual([card._row['id'] for card in cards], ['new', 'old'])

    def test_clear_hides_old_ids_across_polls_and_shows_new_arrivals(self):
        initial = {'available': True, 'total': 1, 'sources': [], 'messages': [
            {'id': 'old', 'timestamp': 10, 'received_at': 100,
             'protocol': 'acars', 'text': 'Old report'},
        ]}
        self.panel.set_feed(initial)
        self.panel.clear_feed()
        self.panel.set_feed(initial)
        self.assertEqual(self.panel._messages, [])

        self.panel.set_feed({'available': True, 'total': 2, 'sources': [], 'messages': [
            {'id': 'new', 'timestamp': 11, 'received_at': 101,
             'protocol': 'acars', 'text': 'New report'},
            {'id': 'old', 'timestamp': 10, 'received_at': 100,
             'protocol': 'acars', 'text': 'Old report'},
        ]})
        self.app.processEvents()
        self.assertEqual([row['id'] for row in self.panel._messages], ['new'])
        self.assertNotIn('old', self.panel._cards)

    def test_clear_cursor_and_filter_preferences_persist_in_profile_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'ui-state.ini'), QSettings.Format.IniFormat)
            panel = AcarsFeedPanel(settings=settings)
            panel.set_feed({'available': True, 'total': 1, 'sources': [], 'messages': [
                {'id': 'dismissed', 'timestamp': 5, 'received_at': 55,
                 'protocol': 'acars', 'text': 'Old'},
            ]})
            panel.clear_feed()
            panel.hide_link_tests.setChecked(False)
            panel.search.setText('QF12')
            settings.sync()
            panel.close()

            reopened = AcarsFeedPanel(settings=settings)
            self.addCleanup(reopened.close)
            reopened.set_feed({'available': True, 'total': 1, 'sources': [], 'messages': [
                {'id': 'dismissed', 'timestamp': 5, 'received_at': 55,
                 'protocol': 'acars', 'text': 'Old'},
            ]})
            self.assertEqual(reopened._messages, [])
            self.assertEqual(reopened.search.text(), 'QF12')
            self.assertFalse(reopened.hide_link_tests.isChecked())

    def test_poll_reuses_unchanged_cards_and_untrusted_content_is_plain_text(self):
        feed = {'available': True, 'total': 1, 'sources': [], 'messages': [
            {'id': 'stable', 'timestamp': 20, 'received_at': 30,
             'protocol': 'acars', 'text': '<b>literal payload</b>',
             'summary': '<img src=x onerror=bad>', 'icao': 'ABC123'},
        ]}
        self.panel.set_feed(feed)
        self.app.processEvents()
        card = self.panel._cards['stable']
        card._inspect.setFocus()
        self.panel.set_feed(feed)
        self.app.processEvents()
        self.assertIs(self.panel._cards['stable'], card)
        self.assertEqual(QApplication.focusWidget(), card._inspect)
        self.assertEqual(card._text.toPlainText(), '<b>literal payload</b>')
        self.assertEqual(card._summary.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(card._summary.text(), '<img src=x onerror=bad>')
        self.assertEqual(card._time.text(), 'Received 00:00:30 UTC')
        self.assertIn('Decoder 00:00:20 UTC', card._protocol.text())

    def test_panel_renders_backend_summary_raw_text_and_both_timestamps(self):
        feed = build_acars_feed({
            'profiles': [{'id': 'rx-1', 'name': 'Local VHF', 'protocol': 'acars',
                          'state': 'receiving', 'connected': True}],
            'messages': [{
                'id': 'event-1', 'profile_id': 'rx-1', 'protocol': 'acars',
                'timestamp': 1_700_000_000, 'received_at': 1_700_000_010,
                'message_type': 'QF', 'text': 'EWR2210ATL',
                'decoder_payload': {'label': 'QF', 'text': 'EWR2210ATL'},
            }],
        })
        self.panel.set_feed(feed)
        self.app.processEvents()
        card = self.panel._cards['rx-1:event-1']
        self.assertEqual(card._text.toPlainText(), 'EWR2210ATL')
        self.assertEqual(card._summary.text(), 'Airborne from EWR at 22:10 UTC, destination ATL.')
        self.assertIn('Decoder 22:13:20 UTC', card._protocol.text())
        self.assertEqual(card._time.text(), 'Received 22:13:30 UTC')
        self.assertEqual(card._time.toolTip(), 'Received 2023-11-14 22:13:30 UTC')

    def test_narrow_rail_wraps_unbroken_message_text_without_horizontal_scroll(self):
        self.panel.resize(340, 700)
        self.panel.set_feed({'available': True, 'total': 1, 'sources': [], 'messages': [{
            'id': 'long', 'received_at': 100, 'protocol': 'acars',
            'source_name': 'North regional aviation operations receiver',
            'flight_number': 'LONGCALLSIGN12345678901234567890',
            'summary': 'A long but factual message summary for the narrow side panel.',
            'text': 'X' * 240,
        }]})
        self.panel.show()
        self.app.processEvents()
        card = self.panel._cards['long']
        self.assertEqual(self.panel.scroll_area.horizontalScrollBar().maximum(), 0)
        self.assertGreater(self.panel.scroll_area.viewport().width(), 0)
        self.assertEqual(card._text.horizontalScrollBar().maximum(), 0)
        self.assertGreater(card._text.document().firstBlock().layout().lineCount(), 1)
        card._text.setFocus()
        QTest.keyClick(card._text, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(card._text.textCursor().selectedText(), 'X' * 240)
        for control in (self.panel.hide_link_tests, self.panel.refresh, self.panel.clear):
            self.assertGreater(control.visibleRegion().boundingRect().width(), 0)
            self.assertGreaterEqual(control.width(), control.minimumSizeHint().width())


if __name__ == '__main__':
    unittest.main()
