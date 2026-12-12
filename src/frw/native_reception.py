"""Station Pulse: an in-memory view of the existing status stream."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .reception import Reception


class ToolbarLabel(QLabel):
    def paintEvent(self, event: QPaintEvent) -> None:
        bounds = self.contentsRect()
        if self.fontMetrics().horizontalAdvance(self.text()) <= bounds.width():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(bounds, self.alignment(), self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, bounds.width()))
        painter.end()


def pulse_colour(state: str) -> str:
    if state == 'recent':
        return '#70efd1'
    if state in ('quiet', 'delayed', 'reconnecting', 'error', 'unknown'):
        return '#ffd288'
    return '#b5dfff'


class PulseChart(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.counts: list[int | None] = []
        self.setAccessibleName('Accepted reports per five seconds, oldest to newest')
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumHeight(34)

    def set_counts(self, counts: list[int | None]) -> None:
        if self.counts == counts:
            return
        self.counts = counts
        values = ', '.join('not observed' if count is None else str(count) for count in counts)
        self.setAccessibleDescription(values or 'No report history available')
        self.setToolTip(f'Five-second counts, oldest first: {values}' if values else 'No report history available')
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        peak = max((count or 0 for count in self.counts), default=0) or 1
        step = self.width() / 12
        height = self.height() - 2
        for index, count in enumerate(self.counts or [None] * 12):
            left = index * step + 1
            width = max(1, step - 3)
            painter.setBrush(QColor('#304659'))
            painter.drawRoundedRect(QRectF(left, 1, width, height), 2, 2)
            if count is not None:
                size = max(2, height * count / peak)
                painter.setBrush(QColor('#70efd1' if count else '#b5c5d6'))
                painter.drawRoundedRect(QRectF(left, height - size + 1, width, size), 2, 2)
        painter.end()


def _text(value: str = '', name: str = '') -> QLabel:
    label = QLabel(value)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


class PulseDialog(QDialog):
    performanceRequested = Signal()
    journalRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Station pulse')
        self.resize(570, 455)
        self.setMinimumSize(310, 280)
        self.setStyleSheet('''
            QDialog, QScrollArea, QWidget#pulseBody { background: #0e1926; border: none; }
            QLabel { background: transparent; color: #e9f2fa; }
            QLabel#pulseSource { color: #b5dfff; font-weight: 600; }
            QLabel#pulseCaption { color: #c2d3e4; }
            QLabel#pulseNumber { font-size: 18pt; font-weight: 600; }
            QFrame#pulseCard { background: #182b3c; border-radius: 9px; }
            QPushButton { min-height: 30px; padding: 6px 10px; }
        ''')
        self.pulse: Reception | None = None
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName('pulseBody')
        scroll.setWidget(body)
        layout.addWidget(scroll)
        content = QVBoxLayout(body)
        content.setContentsMargins(14, 12, 14, 12)
        content.setSpacing(10)
        self.source = _text(name='pulseSource')
        self.headline = _text()
        self.guidance = _text()
        for label in (self.source, self.headline, self.guidance):
            content.addWidget(label)
        card = QFrame()
        card.setObjectName('pulseCard')
        grid = QGridLayout(card)
        grid.setContentsMargins(14, 14, 14, 14)
        self.values = []
        for column, caption in enumerate(('Aircraft', 'Located', 'Last input')):
            value = _text('—', 'pulseNumber')
            grid.addWidget(_text(caption, 'pulseCaption'), 0, column)
            grid.addWidget(value, 1, column)
            grid.setColumnStretch(column, 1)
            self.values.append(value)
        self.total = _text()
        self.chart = PulseChart()
        self.chart.setMinimumHeight(74)
        self.legend = _text('5 s per bar, oldest first. A dash means zero; an empty bar predates this session.', 'pulseCaption')
        grid.addWidget(self.total, 2, 0, 1, 3)
        grid.addWidget(self.chart, 3, 0, 1, 3)
        grid.addWidget(self.legend, 4, 0, 1, 3)
        content.addWidget(card)
        self.note = _text('Copy includes only the source type, status, counts and age.', 'pulseCaption')
        content.addWidget(self.note)
        content.addStretch()
        actions = QHBoxLayout()
        self.copy_button = QPushButton('Copy summary')
        self.copy_button.setObjectName('primaryButton')
        self.copy_button.clicked.connect(self._copy)
        self.performance = QPushButton('Performance')
        self.performance.clicked.connect(self.performanceRequested)
        self.journal = QPushButton('Journal')
        self.journal.setToolTip('Pause a station reading and review changes (Ctrl+Shift+J)')
        self.journal.clicked.connect(self.journalRequested)
        self.close_button = QPushButton('Close')
        self.close_button.clicked.connect(self.close)
        self.action_buttons = (self.copy_button, self.performance, self.journal, self.close_button)
        for button in self.action_buttons:
            button.setAutoDefault(False)
            actions.addWidget(button)
        content.addLayout(actions)
        self.action_row = actions
        self.update_pulse(None)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        vertical = self.width() < sum(button.sizeHint().width() for button in self.action_buttons) + 95
        self.action_row.setDirection(QHBoxLayout.Direction.TopToBottom if vertical else QHBoxLayout.Direction.LeftToRight)

    def _copy(self) -> None:
        if self.pulse:
            QApplication.clipboard().setText(self.pulse['summary'])
            self.note.setText('Summary copied. No station or aircraft identifiers included.')

    def update_pulse(self, pulse: Reception | None) -> None:
        self.pulse = pulse
        self.copy_button.setEnabled(pulse is not None)
        self.performance.setEnabled(pulse is not None)
        self.source.setText(pulse['source'] if pulse else 'Station pulse')
        self.headline.setText(pulse['label'] if pulse else 'Status unavailable')
        colour = pulse_colour(pulse['state'] if pulse else 'unknown')
        if self.headline.property('colour') != colour:
            self.headline.setProperty('colour', colour)
            self.headline.setStyleSheet(f'font-size: 21pt; font-weight: 600; color: {colour};')
        self.guidance.setText(pulse['guidance'] if pulse else 'Waiting for an update. The last map view may be out of date.')
        age = pulse['age_seconds'] if pulse else None
        self.values[0].setText(str(pulse['tracked']) if pulse else '—')
        self.values[1].setText(str(pulse['positioned']) if pulse else '—')
        self.values[2].setText(f'{age:g} s' if age is not None else '—')
        counts = pulse['counts'] if pulse else []
        self.chart.set_counts(counts)
        self.chart.setVisible(bool(counts))
        self.legend.setVisible(bool(counts))
        self.total.setText(f'{sum(count or 0 for count in counts):,} reports in the last 60 s' if counts
                           else 'No message trend for this input state.')
