"""Partner-specific AIS output and AISHub input controls."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)
from shiboken6 import isValid


def _label(text: str = '') -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class MarineSettings(QDialog):
    def __init__(self, invoke, bounds, profiles, parent: QWidget) -> None:
        super().__init__(parent)
        self.invoke = invoke
        self.setWindowTitle('Shipping · connections')
        self.resize(580, 690)
        self.saved: dict[str, Any] = {}
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.body = QWidget()
        scroll.setWidget(self.body)
        layout.addWidget(scroll)
        form = QFormLayout(self.body)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addRow(_label('Send local AIS to a partner'))
        form.addRow(_label('Use only a UDP destination assigned to you. Enabling sends received AIVDM reports, including safety text, without encryption when radio sources run. GPS and own-vessel reports stay local. Save each partner separately.'))
        self.partner = QComboBox()
        self.note = _label()
        self.source = QComboBox()
        for profile in profiles:
            if profile['source'] == 'serial' and profile['enabled']:
                self.source.addItem(profile['name'], profile['id'])
        self.host = QLineEdit()
        self.port = QSpinBox()
        self.port.setRange(0, 65535)
        self.port.setSpecialValueText('Not assigned')
        self.enable = QCheckBox('Send to this assigned destination')
        form.addRow('Partner', self.partner)
        form.addRow(self.note)
        form.addRow('Serial AIS source', self.source)
        form.addRow('Host', self.host)
        form.addRow('UDP port', self.port)
        form.addRow(self.enable)
        form.addRow(_label('AISHub · display only'))
        form.addRow(_label('Requires an eligible contributor key. Use a small area or enter up to 20 MMSIs. A request sends your chosen filters to AISHub.'))
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.clear_key = QCheckBox('Remove the saved key')
        self.bounds = QLineEdit()
        self.bounds.setPlaceholderText('north,south,west,east')
        use_map = QPushButton('Use map bounds')
        use_map.clicked.connect(lambda: self.bounds.setText(','.join(map(str, bounds()))))
        self.identities = QLineEdit()
        self.interval = QSpinBox()
        self.interval.setRange(60, 86400)
        self.voyage = QCheckBox('Include voyage and identity details')
        self.auto = QCheckBox('Request automatically while the app runs')
        form.addRow('AISHub API key', self.key)
        form.addRow(self.clear_key)
        form.addRow('Bounds', self.bounds)
        form.addRow(use_map)
        form.addRow('MMSIs', self.identities)
        form.addRow('Interval (seconds)', self.interval)
        form.addRow(self.voyage)
        form.addRow(self.auto)
        self.status = _label('Reading settings…')
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        self.save = QPushButton('Save')
        self.save.setObjectName('primaryButton')
        self.request = QPushButton('Request saved area')
        close = QPushButton('Close')
        for button in (self.save, self.request, close):
            button.setAutoDefault(False)
            controls.addWidget(button)
        layout.addLayout(controls)
        self.partner.currentIndexChanged.connect(self._selected)
        self.save.clicked.connect(self._save)
        self.request.clicked.connect(lambda: self._call('/api/marine/refresh', {}))
        close.clicked.connect(self.reject)
        self._call('/api/marine/settings', None)

    def _selected(self) -> None:
        name = self.partner.currentText()
        target = self.saved['destinations'].get(name, {})
        counts = self.saved['counts'].get(name, {})
        self.note.setText(self.saved['partners'][name] + f" Sent: {counts.get('sent', 0)} · Failed: {counts.get('failed', 0)} · Dropped: {counts.get('dropped', 0)}. UDP delivery is not confirmed.")
        self.host.setText(target.get('host', ''))
        self.port.setValue(target.get('port', 0))
        self.source.setCurrentIndex(self.source.findData(target['source']) if target else 0)
        self.enable.setChecked(target.get('enabled', False))

    def _save(self) -> None:
        targets = self.saved['destinations'].copy()
        name = self.partner.currentText()
        if self.host.text().strip() or self.enable.isChecked():
            targets[name] = dict(host=self.host.text().strip(), port=self.port.value(),
                                 source=self.source.currentData(), enabled=self.enable.isChecked())
        else:
            targets.pop(name, None)
        patch = dict(destinations=targets, revision=self.saved['revision'], bounds=self.bounds.text().strip(), mmsi=self.identities.text().strip(),
                     interval_seconds=self.interval.value(), automatic=self.auto.isChecked(), voyage=self.voyage.isChecked())
        if self.clear_key.isChecked() or self.key.text():
            patch['api_key'] = '' if self.clear_key.isChecked() else self.key.text()
        self._call('/api/marine/settings', patch)

    def _call(self, path, data):
        self.body.setEnabled(False)
        self.save.setEnabled(False)
        self.request.setEnabled(False)
        self.invoke(path, data, self._result)

    def _result(self, value, error):
        if not isValid(self):
            return
        if error:
            self.status.setText(str(error))
            editable = bool(self.saved) and not self.saved['blocked']
            self.body.setEnabled(editable)
            self.save.setEnabled(editable)
            self.request.setEnabled(editable and self.saved['has_key'])
            return
        self.saved = value
        self.body.setEnabled(not value['blocked'])
        self.status.setText(value['message'])
        if not self.partner.count():
            self.partner.addItems(list(value['partners']))
        self._selected()
        self.key.clear()
        self.key.setPlaceholderText('Saved · leave blank to keep' if value['has_key'] else 'No key saved')
        self.clear_key.setChecked(False)
        self.bounds.setText(value['bounds'])
        self.identities.setText(value['mmsi'])
        self.interval.setValue(value['interval_seconds'])
        self.auto.setChecked(value['automatic'])
        self.voyage.setChecked(value['voyage'])
        self.save.setEnabled(not value['blocked'])
        self.request.setEnabled(value['has_key'] and not value['blocked'])
