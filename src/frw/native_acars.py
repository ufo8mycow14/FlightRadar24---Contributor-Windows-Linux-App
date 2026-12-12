"""Local, recent ACARS and aircraft datalink message feed."""
from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


MAX_VISIBLE_MESSAGES = 250
_CLEAR_THROUGH_KEY = 'workspace/acars/clearThrough'
_CLEAR_AT_IDS_KEY = 'workspace/acars/clearAtIds'
_SEARCH_KEY = 'workspace/acars/search'
_HIDE_TESTS_KEY = 'workspace/acars/hideLinkTests'


def _utc_time(value):
    try:
        if isinstance(value, bool):
            return ''
        stamp = float(value)
        if stamp < 0:
            return ''
        return datetime.fromtimestamp(stamp, timezone.utc).strftime('%H:%M:%S UTC')
    except (TypeError, ValueError, OverflowError, OSError):
        return ''


def _utc_date_time(value):
    try:
        if isinstance(value, bool):
            return ''
        stamp = float(value)
        if stamp < 0:
            return ''
        return datetime.fromtimestamp(stamp, timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    except (TypeError, ValueError, OverflowError, OSError):
        return ''


def _receive_timestamp(row):
    return row.get('received_at') if row.get('received_at') is not None else row.get('timestamp')


def _valid_icao(value):
    if not isinstance(value, str):
        return ''
    value = value.strip().upper()
    return value if len(value) == 6 and all(char in '0123456789ABCDEF' for char in value) else ''


def _identity(row):
    identity = []
    for key in ('flight_number', 'callsign', 'registration', 'icao'):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            value = value.strip().upper() if key in ('registration', 'icao') else value.strip()
            if value not in identity:
                identity.append(value)
    return ' · '.join(identity) or 'Unidentified message'


class _MessageCard(QFrame):
    """A reusable message card whose labels always render untrusted text plainly."""

    def __init__(self, panel):
        super().__init__(panel.cards_widget)
        self.setObjectName('acarsMessageCard')
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._panel = panel
        self._row = None
        self._identity = QLabel()
        self._identity.setObjectName('acarsMessageIdentity')
        self._identity.setWordWrap(True)
        self._identity.setMinimumWidth(0)
        self._identity.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._identity.setStyleSheet('QLabel#acarsMessageIdentity { color: #f2f6fc; font-weight: 600; }')
        self._time = QLabel()
        self._time.setObjectName('acarsMessageTime')
        self._time.setMinimumWidth(0)
        self._time.setStyleSheet('QLabel#acarsMessageTime { color: #a9bbcd; }')

        self._protocol = QLabel()
        self._protocol.setObjectName('acarsMessageProtocol')
        self._protocol.setWordWrap(True)
        self._protocol.setMinimumWidth(0)
        self._protocol.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._protocol.setStyleSheet('QLabel#acarsMessageProtocol { color: #a9bbcd; }')
        self._summary = QLabel()
        self._summary.setObjectName('acarsMessageSummary')
        self._summary.setWordWrap(True)
        self._summary.setMinimumWidth(0)
        self._summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._text = QPlainTextEdit()
        self._text.setObjectName('acarsMessageText')
        self._text.setReadOnly(True)
        self._text.setMinimumWidth(0)
        self._text.setMinimumHeight(34)
        self._text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._text.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._text.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        option = self._text.document().defaultTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self._text.document().setDefaultTextOption(option)
        self._text.document().documentLayout().documentSizeChanged.connect(self._update_text_height)
        self._text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._text.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._text.setAccessibleName('Received message text')
        self._text.setAccessibleDescription('Read-only decoder text. Use the keyboard to select and copy the exact received message.')
        self._text.setFrameShape(QFrame.Shape.NoFrame)
        self._text.setStyleSheet(
            'QPlainTextEdit#acarsMessageText { background: #101a26; color: #edf4fc; '
            'border: none; border-left: 2px solid #65bff0; padding: 7px; '
            'font-family: Consolas, monospace; }')
        self._inspect = QPushButton()
        self._inspect.setObjectName('acarsInspectAircraft')
        self._inspect.setMinimumWidth(0)
        self._inspect.clicked.connect(self._inspect_aircraft)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 7, 8, 7)
        layout.setSpacing(4)
        layout.addWidget(self._identity)
        layout.addWidget(self._time)
        layout.addWidget(self._protocol)
        layout.addWidget(self._summary)
        layout.addWidget(self._text)
        layout.addWidget(self._inspect, 0, Qt.AlignmentFlag.AlignLeft)

    def update_message(self, row):
        if self._row == row:
            return
        self._row = row
        self._icao = _valid_icao(row.get('icao'))
        identity = _identity(row)
        self._set_plain(self._identity, identity)
        received_at = row.get('received_at')
        if received_at is None:
            received_at = row.get('timestamp')
        decoded_at = row.get('timestamp') if row.get('received_at') is not None else None
        received_time = _utc_time(received_at)
        received_full = _utc_date_time(received_at)
        decoded_time = _utc_time(decoded_at)
        if received_time:
            self._set_plain(self._time, f'Received {received_time}')
            self._time.setToolTip(f'Received {received_full}')
            self._time.setAccessibleName(f'Received {received_full}')
        else:
            self._set_plain(self._time, 'Time unavailable')
            self._time.setToolTip('Receive time unavailable')
            self._time.setAccessibleName('Receive time unavailable')
        protocol = str(row.get('protocol_name') or row.get('protocol') or 'Datalink').strip()
        source = str(row.get('source_name') or row.get('source_id') or '').strip()
        direction = str(row.get('direction') or '').strip()
        label = str(row.get('label') or '').strip()
        decoded_label = f'Decoder {decoded_time}' if decoded_time and decoded_time != received_time else ''
        metadata = ' · '.join(item for item in (protocol, source, direction, label, decoded_label) if item)
        self._set_plain(self._protocol, metadata)
        decoded_full = _utc_date_time(decoded_at)
        self._protocol.setToolTip(f'Decoder timestamp {decoded_full}' if decoded_full else '')
        summary = row.get('summary')
        self._summary.setVisible(isinstance(summary, str) and bool(summary.strip()))
        if isinstance(summary, str):
            self._set_plain(self._summary, summary)
        text = row.get('text')
        self._text.setPlainText(text if isinstance(text, str) and text else 'No message text was supplied by the decoder.')
        self._update_text_height()
        self._inspect.setVisible(bool(self._icao))
        if self._icao:
            self._inspect.setText(f'Inspect aircraft {self._icao}')
            self._inspect.setAccessibleName(f'Inspect aircraft {self._icao} from this message')

    @staticmethod
    def _set_plain(label, text):
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(str(text))

    def _update_text_height(self, *_args):
        block = self._text.document().begin()
        lines = 0
        while block.isValid():
            lines += max(1, block.layout().lineCount())
            block = block.next()
        line_height = self._text.fontMetrics().lineSpacing()
        height = lines * line_height + self._text.frameWidth() * 2 + 12
        self._text.setFixedHeight(max(34, height))

    def _inspect_aircraft(self):
        if self._icao:
            self._panel.aircraftSelected.emit(self._icao)


class AcarsFeedPanel(QWidget):
    """Present a bounded local decoder feed without changing decoder history."""

    feedRequested = Signal()
    aircraftSelected = Signal(str)

    def __init__(self, parent=None, *, settings=None):
        super().__init__(parent)
        self._settings = settings
        self._messages = []
        self._available = False
        self._source_status = []
        self._error = ''
        self._reported_total = 0
        self._cards = {}
        clear_through = self._setting_value(_CLEAR_THROUGH_KEY, 0.0, (int, float))
        self._clear_through = 0.0 if isinstance(clear_through, bool) else clear_through
        self._clear_at_ids = set(self._setting_value(_CLEAR_AT_IDS_KEY, [], list))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        self.summary = QLabel('Waiting for message sources')
        self.summary.setObjectName('acarsFeedSummary')
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setMinimumWidth(0)
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header = QHBoxLayout()
        header.addWidget(self.summary, 1)
        self.refresh = QPushButton('Refresh')
        self.refresh.setAccessibleName('Refresh received messages')
        header.addWidget(self.refresh)
        self.clear = QPushButton('Clear view')
        self.clear.setToolTip('Hide currently received messages from this panel')
        header.addWidget(self.clear)
        layout.addLayout(header)

        controls = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('Filter messages')
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName('Filter ACARS and datalink messages')
        self.search.setMinimumWidth(0)
        self.search.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        controls.addWidget(self.search, 1)
        self.hide_link_tests = QCheckBox('Hide link tests')
        self.hide_link_tests.setAccessibleName('Hide link test messages')
        self.hide_link_tests.setChecked(self._setting_value(_HIDE_TESTS_KEY, True, bool))
        self.hide_link_tests.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        controls.addWidget(self.hide_link_tests)
        layout.addLayout(controls)

        self.status = QLabel('')
        self.status.setObjectName('acarsFeedStatus')
        self.status.setWordWrap(True)
        self.status.setMinimumWidth(0)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setAccessibleName('Recently received messages')
        self.cards_widget = QWidget()
        self.cards_widget.setMinimumWidth(0)
        self.cards_widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.card_layout = QVBoxLayout(self.cards_widget)
        self.card_layout.setContentsMargins(2, 2, 8, 2)
        self.card_layout.setSpacing(7)
        self.card_layout.addStretch(1)
        self.scroll_area.setWidget(self.cards_widget)
        layout.addWidget(self.scroll_area, 1)

        self.search.setText(self._setting_value(_SEARCH_KEY, '', str))
        self.search.textChanged.connect(self._search_changed)
        self.hide_link_tests.toggled.connect(self._hide_tests_changed)
        self.refresh.clicked.connect(self.feedRequested)
        self.clear.clicked.connect(self.clear_feed)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._render()

    def _setting_value(self, key, default, expected_type):
        if self._settings is None:
            return default
        value = self._settings.value(key, default)
        if expected_type is bool and isinstance(value, str):
            return value.strip().casefold() in {'1', 'true', 'yes', 'on'}
        return value if isinstance(value, expected_type) else default

    def _save_setting(self, key, value):
        if self._settings is not None:
            self._settings.setValue(key, value)

    def set_feed(self, feed: dict):
        """Replace the bounded, newest-first snapshot returned by the local API."""
        if not isinstance(feed, dict):
            self.set_error('The message response has an invalid format.')
            return
        rows = feed.get('messages', [])
        if not isinstance(rows, list):
            rows = []
        self._messages = [row for row in rows[:MAX_VISIBLE_MESSAGES] if isinstance(row, dict)
                          and not self._is_dismissed(row)]
        sources = feed.get('sources', [])
        self._source_status = [row for row in sources if isinstance(row, dict)] if isinstance(sources, list) else []
        self._available = bool(feed.get('available'))
        self._error = ''
        total = feed.get('total', len(rows))
        self._reported_total = max(0, total) if isinstance(total, int) and not isinstance(total, bool) else len(rows)
        self._render()

    def set_error(self, message: str):
        """Show a safe request failure while retaining the last displayed snapshot."""
        self._error = str(message or 'Message status is unavailable.')[:300]
        self._render()

    def clear_feed(self):
        """Advance the local feed cursor without altering decoder history."""
        stamped = [(float(_receive_timestamp(row)), self._message_id(row))
                   for row in self._messages
                   if isinstance(_receive_timestamp(row), (int, float))
                   and not isinstance(_receive_timestamp(row), bool)]
        if stamped:
            newest = max(timestamp for timestamp, _message_id in stamped)
            if newest > self._clear_through:
                self._clear_through = newest
                self._clear_at_ids = {message_id for timestamp, message_id in stamped
                                      if timestamp == newest and message_id}
            elif newest == self._clear_through:
                self._clear_at_ids.update(message_id for timestamp, message_id in stamped
                                          if timestamp == newest and message_id)
            self._save_setting(_CLEAR_THROUGH_KEY, self._clear_through)
            self._save_setting(_CLEAR_AT_IDS_KEY, sorted(self._clear_at_ids))
        self._messages = []
        self._reported_total = 0
        self._render()

    @staticmethod
    def _message_id(row):
        value = row.get('id')
        return value.strip() if isinstance(value, str) else ''

    def _is_dismissed(self, row):
        message_id = self._message_id(row)
        timestamp = _receive_timestamp(row)
        if not isinstance(timestamp, (int, float)) or isinstance(timestamp, bool):
            return False
        return timestamp < self._clear_through or (
            timestamp == self._clear_through and message_id in self._clear_at_ids)

    def _search_changed(self, text):
        self._save_setting(_SEARCH_KEY, text)
        self._render()

    def _hide_tests_changed(self, checked):
        self._save_setting(_HIDE_TESTS_KEY, checked)
        self._render()

    def _render(self, *_args):
        scrollbar = self.scroll_area.verticalScrollBar()
        scroll_value = scrollbar.value() if hasattr(self, 'scroll') else 0
        focused = self.focusWidget()
        query = self.search.text().strip().casefold() if hasattr(self, 'search') else ''
        shown = []
        for row in self._messages:
            if self.hide_link_tests.isChecked() and row.get('link_test'):
                continue
            searchable = ' '.join(str(row.get(key) or '') for key in (
                'protocol_name', 'protocol', 'source_name', 'source_id', 'icao',
                'registration', 'callsign', 'flight_number', 'direction', 'label', 'summary', 'text'))
            if query and query not in searchable.casefold():
                continue
            shown.append(row)

        visible_ids = set()
        for index, row in enumerate(shown):
            message_id = self._message_id(row) or f'row-{index}'
            visible_ids.add(message_id)
            card = self._cards.get(message_id)
            if card is None:
                card = _MessageCard(self)
                self._cards[message_id] = card
            card.update_message(row)
            card.show()
            current_index = self.card_layout.indexOf(card)
            if current_index != index:
                self.card_layout.insertWidget(index, card)

        for message_id, card in list(self._cards.items()):
            if message_id not in visible_ids:
                card.hide()
        active_ids = {self._message_id(row) or f'row-{index}'
                      for index, row in enumerate(self._messages)}
        for message_id in list(self._cards):
            if message_id not in active_ids:
                card = self._cards.pop(message_id)
                self.card_layout.removeWidget(card)
                card.deleteLater()

        if self._error:
            self.status.setText(f'Message status unavailable. {self._error}')
        elif not self._available:
            self.status.setText('No message sources are currently available. Configure an ACARS or datalink source in Airframes and radio sources.')
        elif not self._messages:
            self.status.setText('Message sources are ready. Waiting for received messages.')
        else:
            self.status.setText(f'{len(shown)} shown · {self._reported_total:,} recent messages in the local feed')
        if self._source_status and not self._error:
            active = sum(bool(row.get('connected')) for row in self._source_status)
            if active:
                self.summary.setText(f'{active} source{ "s" if active != 1 else ""} receiving')
            else:
                states = sorted({str(row.get('state') or 'stopped') for row in self._source_status})
                self.summary.setText('Sources · ' + ', '.join(states))
        else:
            self.summary.setText('Messages · local decoder feed')
        if focused is not None and focused.isVisible():
            focused.setFocus(Qt.FocusReason.OtherFocusReason)
        scrollbar.setValue(min(scroll_value, scrollbar.maximum()))
