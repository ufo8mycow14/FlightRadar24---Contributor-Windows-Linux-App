"""Partner-specific AIS output and AISHub input controls."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QSpinBox, QTabBar, QVBoxLayout, QWidget)
from shiboken6 import isValid


ResultHandler = Callable[[dict[str, Any] | None, str | None], None]
Dispatcher = Callable[[str, dict[str, Any] | None, ResultHandler], None]


def _label(text: str = '') -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class MarineSettings(QWidget):
    def __init__(self, invoke: Dispatcher, bounds: Callable[[], Iterable[float]] | None,
                 profiles: list[dict[str, Any]] | None, parent: QWidget) -> None:
        super().__init__(parent)
        self.invoke = invoke
        self.setWindowTitle('Shipping · connections')
        self.saved: dict[str, Any] = {}
        self.drafts: dict[str, dict[str, Any]] = {}
        self.current = ''
        self.pending_partner = ''
        self.started = profiles is not None
        self.poll = QTimer(self)
        self.poll.setSingleShot(True)
        self.poll.timeout.connect(self._check_request)
        self.polls_remaining = 0
        layout = QVBoxLayout(self)
        self.sites = QTabBar()
        self.sites.setAccessibleName('Marine sharing partners')
        self.sites.setUsesScrollButtons(True)
        self.sites.setExpanding(False)
        self.sites.setElideMode(Qt.TextElideMode.ElideNone)
        layout.addWidget(self.sites)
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
        self._sources(profiles or [])
        self.host = QLineEdit()
        self.port = QSpinBox()
        self.port.setRange(0, 65535)
        self.port.setSpecialValueText('Not assigned')
        self.enable = QCheckBox('Send to this assigned destination')
        form.addRow('Jump to partner', self.partner)
        form.addRow(self.note)
        form.addRow('Serial AIS source', self.source)
        form.addRow('Host', self.host)
        form.addRow('UDP port', self.port)
        form.addRow(self.enable)
        self.hub = QWidget()
        form.addRow(self.hub)
        form = QFormLayout(self.hub)
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addRow(_label('AISHub · display only'))
        form.addRow(_label('Save a contributor key and choose an area or vessel list. Position requests send these filters to AISHub. Enter up to 20 comma-separated numbers in each list.'))
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.clear_key = QCheckBox('Remove the saved key')
        self.bounds = QLineEdit()
        self.bounds.setPlaceholderText('north,south,west,east')
        use_map = QPushButton('Use map bounds')
        use_map.setEnabled(bounds is not None)
        if bounds is not None:
            use_map.clicked.connect(lambda: self.bounds.setText(','.join(map(str, bounds()))))
        self.identities = QLineEdit()
        self.identities.setMaxLength(199)
        self.identities.setPlaceholderText('Nine-digit MMSIs')
        self.imo = QLineEdit()
        self.imo.setMaxLength(159)
        self.imo.setPlaceholderText('Seven-digit IMO numbers')
        self.max_age = QSpinBox()
        self.max_age.setRange(1, 10)
        self.interval = QSpinBox()
        self.interval.setRange(60, 86400)
        self.voyage = QCheckBox('Include voyage and identity details')
        self.auto = QCheckBox('Request automatically while the app runs')
        form.addRow('AISHub API key', self.key)
        form.addRow(self.clear_key)
        form.addRow('Bounds', self.bounds)
        form.addRow(use_map)
        form.addRow('MMSIs', self.identities)
        form.addRow('IMO numbers', self.imo)
        form.addRow('Maximum age (minutes)', self.max_age)
        form.addRow('Refresh interval (seconds)', self.interval)
        form.addRow(self.voyage)
        form.addRow(self.auto)
        self.station_id = QLineEdit()
        self.station_id.setPlaceholderText('Numeric AISHub station ID')
        self.check_station = QPushButton('Check station')
        self.check_station.clicked.connect(self._station)
        form.addRow(_label('Check station sends only the ID and saved key, not the position filters. The ID is not saved. Both requests share the one-minute limit.'))
        form.addRow('Station ID', self.station_id)
        form.addRow(self.check_station)
        self.status = _label('Reading settings…')
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        self.save = QPushButton('Save')
        self.save.setObjectName('primaryButton')
        self.request = QPushButton('Get positions')
        self.request.setToolTip('Request positions using the saved AISHub filters')
        self.reload = QPushButton('Discard edits')
        self.reload.setToolTip('Discard draft changes and reload all saved shipping settings')
        for button in (self.save, self.request, self.reload):
            button.setAutoDefault(False)
            controls.addWidget(button)
        layout.addLayout(controls)
        self.partner.currentIndexChanged.connect(self.sites.setCurrentIndex)
        self.sites.currentChanged.connect(self._switch)
        self.save.clicked.connect(self._save)
        self.request.clicked.connect(lambda: self._call('/api/marine/refresh', {}))
        self.reload.clicked.connect(self._load)
        self._enable(False)
        if self.started:
            self._call('/api/marine/settings', None)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self.started:
            self._load()

    def _sources(self, profiles: list[dict[str, Any]]) -> None:
        self.source.clear()
        for profile in profiles:
            if profile['source'] == 'serial' and profile['enabled']:
                self.source.addItem(profile['name'], profile['id'])

    def _load(self) -> None:
        self.started = True
        self._enable(False)
        self.reload.setEnabled(False)
        self.status.setText('Reading AIS sources…')

        def received(feed: dict[str, Any] | None, error: str | None) -> None:
            if not isValid(self):
                return
            if error or feed is None:
                self.status.setText(error or 'AIS sources unavailable.')
                self.reload.setEnabled(True)
                return
            self._sources(feed['profiles'])
            self.saved = {}
            self.drafts.clear()
            self.key.clear()
            self.station_id.clear()
            self._call('/api/marine/settings', None)

        self.invoke('/api/marine', None, received)

    def _target(self) -> dict[str, Any]:
        return dict(host=self.host.text().strip(), port=self.port.value(),
                    source=self.source.currentData(), enabled=self.enable.isChecked())

    def _switch(self, index: int) -> None:
        if self.current:
            self.drafts[self.current] = self._target()
        self.partner.setCurrentIndex(index)
        self._selected()

    def select_partner(self, name: str) -> None:
        if self.sites.isEnabled():
            self.partner.setCurrentText(name)
        else:
            self.pending_partner = name

    def _selected(self) -> None:
        name = self.partner.currentText()
        self.current = name
        self.hub.setVisible(name == 'AISHub')
        self.request.setVisible(name == 'AISHub')
        self.save.setText('Save partner')
        self.save.setAccessibleName('Save ' + name)
        target = self.drafts.get(name, self.saved['destinations'].get(name, {}))
        counts = self.saved['counts'].get(name, {})
        self.note.setText(self.saved['partners'][name] + f" Sent: {counts.get('sent', 0)} · Failed: {counts.get('failed', 0)} · Dropped: {counts.get('dropped', 0)}. UDP delivery is not confirmed.")
        self.host.setText(target.get('host', ''))
        self.port.setValue(target.get('port', 0))
        self.source.setCurrentIndex(self.source.findData(target['source']) if target else 0)
        self.enable.setChecked(target.get('enabled', False))

    def _save(self) -> None:
        targets = self.saved['destinations'].copy()
        name = self.current
        if self.host.text().strip() or self.enable.isChecked():
            targets[name] = self._target()
        else:
            targets.pop(name, None)
        patch = dict(destinations=targets, revision=self.saved['revision'])
        if name == 'AISHub':
            patch.update(bounds=self.bounds.text().strip(), mmsi=self.identities.text().strip(),
                         imo=self.imo.text().strip(), max_age_minutes=self.max_age.value(),
                         interval_seconds=self.interval.value(), automatic=self.auto.isChecked(), voyage=self.voyage.isChecked())
            if self.clear_key.isChecked() or self.key.text():
                patch['api_key'] = '' if self.clear_key.isChecked() else self.key.text()
        self._call('/api/marine/settings', patch)

    def _enable(self, enabled: bool) -> None:
        self.sites.setEnabled(enabled)
        self.body.setEnabled(enabled)
        self.save.setEnabled(enabled)
        has_key = enabled and self.saved['has_key']
        self.request.setEnabled(has_key and any(self.saved.get(key) for key in ('bounds', 'mmsi', 'imo')))
        self.check_station.setEnabled(has_key)

    def _station(self) -> None:
        identity = self.station_id.text().strip()
        if not identity:
            self.status.setText('Enter your AISHub station ID first.')
            self.station_id.setFocus()
            return
        self._call('/api/marine/refresh', {'station_id': identity})

    def _call(self, path: str, data: dict[str, Any] | None) -> None:
        self._enable(False)
        self.reload.setEnabled(False)
        self.refreshing = path == '/api/marine/refresh'
        self.polls_remaining = 30
        self.invoke(path, data, self._result)

    def _check_request(self) -> None:
        self.invoke('/api/marine/settings', None, self._result)

    def _result(self, value: dict[str, Any] | None, error: str | None) -> None:
        if not isValid(self):
            return
        if self.refreshing and value and value.get('request_pending') and not error and self.polls_remaining:
            self.status.setText(value['message'])
            self.polls_remaining -= 1
            self.poll.start(500)
            return
        self.reload.setEnabled(True)
        if error or value is None:
            self.status.setText(error or 'Shipping settings unavailable.')
            self._enable(bool(self.saved) and not self.saved['blocked'])
            return
        self.status.setText(value['message'])
        if self.refreshing:
            if value.get('request_pending'):
                self.status.setText('AISHub is still working. Check the Ships panel for the result.')
            if value['blocked']:
                self.saved['blocked'] = True
            self._enable(not value['blocked'])
            return
        initial = not self.saved
        self.saved = value
        self._enable(not value['blocked'])
        if not self.partner.count():
            self.partner.addItems(list(value['partners']))
            for name in value['partners']:
                self.sites.addTab(name)
        self.drafts.pop(self.current, None)
        self._selected()
        if self.pending_partner and not value['blocked']:
            self.select_partner(self.pending_partner)
            self.pending_partner = ''
        if not initial and self.current != 'AISHub':
            return
        self.key.clear()
        self.key.setPlaceholderText('Saved · leave blank to keep' if value['has_key'] else 'No key saved')
        self.clear_key.setChecked(False)
        self.bounds.setText(value['bounds'])
        self.identities.setText(value['mmsi'])
        self.imo.setText(value['imo'])
        self.max_age.setValue(value['max_age_minutes'])
        self.interval.setValue(value['interval_seconds'])
        self.auto.setChecked(value['automatic'])
        self.voyage.setChecked(value['voyage'])
