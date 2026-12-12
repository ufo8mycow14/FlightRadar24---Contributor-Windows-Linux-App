"""Screen-bounded settings window and maritime alert controls."""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)
from shiboken6 import isValid


def fit_dialog(dialog: QDialog, width: int, height: int) -> None:
    parent = dialog.parentWidget()
    screen = (parent or dialog).screen().availableGeometry().adjusted(16, 36, -16, -24)
    dialog.ensurePolished()
    size = dialog.minimumSizeHint().expandedTo(dialog.minimumSize())
    dialog.resize(min(screen.width(), max(width, size.width())), min(screen.height(), max(height, size.height())))
    center = parent.window().frameGeometry().center() if parent else screen.center()
    dialog.move(max(screen.left(), min(center.x() - dialog.width() // 2, screen.right() - dialog.width())),
                max(screen.top(), min(center.y() - dialog.height() // 2, screen.bottom() - dialog.height())))


def note(text: str) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class SettingsWindow(QDialog):
    def __init__(self, contents: QWidget, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle('OmniRadar · Settings')
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        layout = QVBoxLayout(self)
        layout.addWidget(contents, 1)
        footer = QHBoxLayout()
        self.feedback = note('Save changes on each page. Closing Settings keeps unsaved edits in this session.')
        footer.addWidget(self.feedback, 1)
        close = QPushButton('Close')
        close.clicked.connect(self.close)
        footer.addWidget(close)
        layout.addLayout(footer)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self._opened = False

    def present(self) -> None:
        if not self.isVisible():
            preferred = self.size() if self._opened else self.sizeHint()
            width = preferred.width() if self._opened else max(1040, min(1200, preferred.width()))
            height = preferred.height() if self._opened else max(800, min(940, preferred.height()))
            fit_dialog(self, width, height)
            self._opened = True
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()


class ShipAlertPage(QScrollArea):
    testRequested = Signal(dict)

    def __init__(self, invoke: Callable[..., Any]) -> None:
        super().__init__()
        self.invoke = invoke
        self.saved: dict[str, Any] = {}
        self.events: list[dict[str, Any]] = []
        self.pending = False
        self.queued = ''
        self.setWidgetResizable(True)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)
        self.form = QGroupBox('Ship alerts · local AIS')
        fields = QFormLayout(self.form)
        fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.enabled = QCheckBox('Enable ship alerts')
        fields.addRow(self.enabled)
        fields.addRow(note('Watch live AIS even when ships are hidden. Each condition is independent. Zero disables a threshold. Beacon identities and received messages do not confirm distress. Not for navigation.'))
        self.mmsi = QLineEdit()
        self.mmsi.setPlaceholderText('Up to 100 nine-digit MMSIs, separated by commas')
        fields.addRow('Vessel watchlist', self.mmsi)
        self.numbers: dict[str, QSpinBox] = {}
        for key, title, minimum, maximum in (('radius_nm', 'Within receiver range (NM)', 0, 1000),
                                              ('speed_knots', 'Speed at or above (kt)', 0, 102),
                                              ('cooldown', 'Cooldown per MMSI and condition (s)', 30, 86400)):
            number = QSpinBox()
            number.setRange(minimum, maximum)
            if not minimum:
                number.setSpecialValueText('Off')
            fields.addRow(title, number)
            self.numbers[key] = number
        self.checks = {'enabled': self.enabled}
        for key, title in (('beacons', 'Beacon identities · AIS-SART, MOB, EPIRB-AIS'),
                           ('safety', 'Safety messages'), ('notices', 'Waterway notices'),
                           ('weather', 'Weather and tide messages'), ('desktop', 'Desktop notifications'),
                           ('sound', 'System chime')):
            control = QCheckBox(title)
            self.checks[key] = control
            fields.addRow(control)
        fields.addRow(note('Quiet hours silence desktop notifications and chimes. Alerts remain in this session. No email, webhook or partner upload.'))
        self.form.setEnabled(False)
        layout.addWidget(self.form)
        actions = QHBoxLayout()
        self.save = QPushButton('Save ship alerts')
        self.save.setObjectName('primaryButton')
        self.save.setEnabled(False)
        self.save.clicked.connect(self._save)
        self.reload = QPushButton('Reload saved settings')
        self.reload.clicked.connect(self._load)
        test = QPushButton('Test locally')
        test.clicked.connect(self._test)
        for button in (self.save, self.reload, test):
            actions.addWidget(button)
        layout.addLayout(actions)
        self.feedback = note('')
        layout.addWidget(self.feedback)
        self.summary = note('Recent ship alerts')
        layout.addWidget(self.summary)
        self.recent = QPlainTextEdit()
        self.recent.setAccessibleName('Recent ship alerts')
        self.recent.setReadOnly(True)
        self.recent.setTabChangesFocus(True)
        self.recent.setMinimumHeight(120)
        self.recent.setPlaceholderText('No ship alerts this session.')
        layout.addWidget(self.recent)
        self.acknowledge = QPushButton('Acknowledge displayed alerts')
        self.acknowledge.setEnabled(False)
        self.acknowledge.clicked.connect(self._acknowledge)
        layout.addWidget(self.acknowledge)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self.saved and not self.pending:
            self._load()

    def watch(self, identity: str) -> None:
        if not self.saved or self.pending:
            self.queued = identity
            return
        identities = [item.strip() for item in self.mmsi.text().split(',') if item.strip()]
        if identity not in identities:
            identities.append(identity)
        self.mmsi.setText(', '.join(identities))
        self.mmsi.setFocus()
        self.feedback.setText('Watchlist edited. Enable ship alerts and save to apply.')

    def _test(self) -> None:
        channels = [key for key in ('desktop', 'sound') if self.checks[key].isChecked()]
        self.testRequested.emit(dict(title='OmniRadar · Ship alert test', body='Local test only · no AIS report.',
                                     channels=channels, quiet=False, mmsi='test'))
        self.feedback.setText('Local test only · no AIS report. Desktop delivery depends on system settings.')

    def _load(self) -> None:
        self._request(None)

    def _save(self) -> None:
        changes = {key: control.isChecked() for key, control in self.checks.items()}
        numbers = {key: number.value() for key, number in self.numbers.items()}
        self._request(dict(**changes, **numbers, mmsi=self.mmsi.text(), revision=self.saved['revision']))

    def _request(self, data: dict[str, Any] | None) -> None:
        self.pending = True
        self.form.setEnabled(False)
        self.save.setEnabled(False)
        self.reload.setEnabled(False)

        def received(value: dict[str, Any], error: Any = None) -> None:
            if not isValid(self):
                return
            self.pending = False
            self.reload.setEnabled(True)
            if not error:
                self.saved = value
                self.mmsi.setText(value['mmsi'])
                for key, control in self.checks.items():
                    control.setChecked(value[key])
                for key, number in self.numbers.items():
                    number.setValue(value[key])
            editable = bool(self.saved) and not self.saved['blocked']
            self.form.setEnabled(editable)
            self.save.setEnabled(editable)
            self.feedback.setText(str(error) if error else 'Ship alerts saved.' if data else 'Saved settings loaded.')
            if not editable and not error:
                self.feedback.setText('Unreadable preferences. Ship alerts are off; the saved file has not been changed.')
            elif editable and self.queued:
                self.watch(self.queued)
                self.queued = ''

        self.invoke('/api/marine/alerts', data, received)

    def _acknowledge(self) -> None:
        def received(value: dict[str, Any], error: Any = None) -> None:
            if not isValid(self):
                return
            if error:
                self.feedback.setText(str(error))
            else:
                self.update_status(value)
        if self.events:
            self.invoke('/api/marine/alerts/acknowledge', {'through': self.events[-1]['id']}, received)

    def update_status(self, status: dict[str, Any]) -> None:
        events = status.get('events', [])
        unread = sum(not item['acknowledged'] for item in events)
        self.acknowledge.setEnabled(bool(unread))
        self.summary.setText(f"Recent ship alerts · {unread} unread · {status.get('suppressed', 0)} rate-limited")
        if events != self.events:
            self.events = events
            self.recent.setPlainText('\n\n'.join(
                f"{item['time']} · {item['rule']} · MMSI {item['mmsi']} · {'Read' if item['acknowledged'] else 'New'}\n{item['body']}"
                for item in reversed(events)))
