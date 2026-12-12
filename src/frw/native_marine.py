"""Read-only model for the two independent shipping panels."""
from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, QSettings, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
                               QMenu, QPlainTextEdit, QPushButton, QSplitter, QTableView, QVBoxLayout, QWidget)

from .ship_panel import COLUMNS, detail_text, vessel_name


class ShippingTable(QAbstractTableModel):
    def __init__(self, messages: bool) -> None:
        super().__init__()
        self.messages = messages
        self.columns = (('UTC', 'MMSI', 'Type', 'Message', 'Channel') if messages else
                        tuple(title for key, title in COLUMNS))
        self.rows: list[dict[str, Any]] = []

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        return len(self.columns)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = 0) -> str | None:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.columns[section]
        return None

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = 0) -> str | None:
        if not index.isValid() or role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return None
        row = self.rows[index.row()]
        if self.messages:
            summary = row.get('summary') or row.get('text') or row['title']
            weather = row.get('weather')
            if weather and not row.get('summary'):
                summary = f"Wind {weather.get('wind_knots', '—')} kt · Waves {weather.get('wave_metres', '—')} m"
            return str((row['utc'][11:19], row['mmsi'], row['category'], summary, row['channel'] or '—')[index.column()])
        key = COLUMNS[index.column()][0]
        value = vessel_name(row) if key == 'vessel' else row.get(key)
        if isinstance(value, float):
            return str(round(value, 6 if key in ('latitude', 'longitude') else 2))
        return str(value) if value is not None else '—'

    def replace(self, rows: list[dict[str, Any]]) -> None:
        if self.rows != rows:
            self.beginResetModel()
            self.rows = rows
            self.endResetModel()


class MarinePanel(QWidget):
    locate = Signal(str)
    sourcesRequested = Signal()
    settingsRequested = Signal()
    messagesRequested = Signal()
    watchRequested = Signal(str)

    def __init__(self, settings: QSettings, messages: bool = False) -> None:
        super().__init__()
        self.model = ShippingTable(messages)
        self._feed: dict[str, Any] = {}
        self._records: list[dict[str, Any]] = []
        self._sort_column = 'last_utc'
        self._descending = True
        group = 'shipping/messages' if messages else 'shipping/vessels'
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        self.status = QLabel('Waiting for AIS data.')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.credit = QLabel('<a style="color:#9fd1ff" href="https://www.aishub.net/">Data: AISHub contributors</a>')
        self.credit.setOpenExternalLinks(True)
        self.credit.hide()
        layout.addWidget(self.credit)
        if not messages:
            links = QHBoxLayout()
            for title, signal in (('AIS sources', self.sourcesRequested), ('Sharing', self.settingsRequested),
                                  ('Messages', self.messagesRequested)):
                button = QPushButton(title)
                button.clicked.connect(signal)
                links.addWidget(button)
            layout.addLayout(links)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName('Search shipping messages' if messages else 'Find vessel')
        self.search.setPlaceholderText('MMSI, message or channel' if messages else 'Name, MMSI, call sign or destination')
        layout.addWidget(self.search)
        controls = QHBoxLayout()
        self.category = QComboBox()
        self.category.setAccessibleName('Shipping message type' if messages else 'Vessel filter')
        self.category.addItems(['All messages', 'Safety', 'Weather', 'Notices', 'Binary', 'Network', 'Positions', 'Identity']
                               if messages else ['All targets', 'With position', 'No current fix', 'Local AIS', 'AISHub', 'Beacons'])
        self.category.setCurrentText(str(settings.value(group + '/filter', '')))
        controls.addWidget(self.category, 1)
        self.pause = QCheckBox('Pause list')
        self.pause.setToolTip('Keep this list still without stopping reception or the map.')
        controls.addWidget(self.pause)
        layout.addLayout(controls)
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAccessibleName('Shipping messages' if messages else 'Vessels and marine aids')
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setColumnWidth(0, 100 if messages else 160)
        self.table.setColumnWidth(3, 300 if messages else 110)
        header = self.table.horizontalHeader()
        header.setSectionsMovable(True)
        columns_key = group + ('/columns' if messages else '/vessel-columns')
        if not messages:
            for index, (key, title) in enumerate(COLUMNS):
                self.table.setColumnWidth(index, 190 if key in ('first_utc', 'last_utc', 'navigation_status_name', 'title', 'vessel') else 125)
            columns = QPushButton('Columns')
            menu = QMenu(columns)
            for index, (key, title) in enumerate(COLUMNS[1:], 1):
                action = menu.addAction(title)
                action.setCheckable(True)
                action.toggled.connect(lambda checked, section=index: self.table.setColumnHidden(section, not checked))
            columns.setMenu(menu)
            controls.addWidget(columns)
            header.setSectionsClickable(True)
            header.setSortIndicatorShown(True)
            header.setSortIndicator(next(index for index, (key, title) in enumerate(COLUMNS) if key == 'last_utc'), Qt.SortOrder.DescendingOrder)
        stored = settings.value(columns_key)
        if stored:
            header.restoreState(stored)
        if not messages:
            for index, action in enumerate(menu.actions(), 1):
                action.setChecked(not self.table.isColumnHidden(index))
            self._sort(header.sortIndicatorSection(), header.sortIndicatorOrder(), render=False)
            header.sortIndicatorChanged.connect(self._sort)
            header.sortIndicatorChanged.connect(lambda: settings.setValue(columns_key, header.saveState()))
        for change in (header.sectionMoved, header.sectionResized):
            change.connect(lambda: settings.setValue(columns_key, header.saveState()))
        splitter.addWidget(self.table)
        self.details = QPlainTextEdit()
        self.details.setAccessibleName('Shipping report' if messages else 'Selected vessel details')
        self.details.setReadOnly(True)
        self.details.setTabChangesFocus(True)
        self.details.setPlaceholderText('Select a row to inspect its details.')
        splitter.addWidget(self.details)
        splitter.setSizes([340, 190])
        layout.addWidget(splitter, 1)
        self.summary = QLabel()
        layout.addWidget(self.summary)
        self.search.textChanged.connect(self._render)
        self.category.currentTextChanged.connect(lambda value: settings.setValue(group + '/filter', value))
        self.category.currentTextChanged.connect(self._render)
        self.pause.toggled.connect(lambda: self.set_feed(self._feed))
        self.table.selectionModel().currentRowChanged.connect(self._inspect)
        self.show_on_map = QPushButton('Show vessel on map')
        self.show_on_map.clicked.connect(self._locate)
        self.show_on_map.setEnabled(False)
        self.show_on_map.setVisible(not messages)
        actions = QHBoxLayout()
        actions.addWidget(self.show_on_map)
        self.watch = QPushButton('Watch ship…')
        self.watch.setToolTip('Watch incoming local AIS reports, not own-vessel or provider positions.')
        self.watch.setEnabled(False)
        self.watch.setVisible(not messages)
        self.watch.clicked.connect(lambda: self.watchRequested.emit(self._current()['mmsi']))
        actions.addWidget(self.watch)
        layout.addLayout(actions)
        if not messages:
            self.table.activated.connect(self._locate)

    def set_feed(self, feed: dict[str, Any]) -> None:
        self._feed = feed
        if self.pause.isChecked():
            self.status.setText('Paused list · not current. The map still updates.')
            self.show_on_map.setEnabled(False)
            return
        self._records = feed.get('messages' if self.model.messages else 'tracks', [])
        self.credit.setVisible(not self.model.messages and bool(feed.get('remote')))
        state = f"{feed.get('active', 0)} AIS inputs · {len(self._records)} entries"
        if feed.get('fixes'):
            state += ' · GPS fix'
        if not feed.get('profiles') and not self._records:
            state = 'Add a serial AIS profile in AIS sources, then start radio sources.'
        if not self.model.messages and feed.get('provider') and feed['provider'] != 'No API request yet.':
            state += '\n' + feed['provider']
        self.status.setText(feed.get('error') or state)
        self._render()

    def _sort(self, column: int, order: Qt.SortOrder, *, render: bool = True) -> None:
        if 0 <= column < len(COLUMNS):
            self._sort_column = COLUMNS[column][0]
            self._descending = order == Qt.SortOrder.DescendingOrder
            if render:
                self._render()

    def _match(self, row: dict[str, Any], query: str, category: str) -> bool:
        keys = ('mmsi', 'name', 'callsign', 'destination', 'channel', 'text', 'title', 'target', 'emergency', 'imo',
                'ship_type', 'navigation_status_name', 'receiver', 'data_source', 'summary')
        if query and query not in ' '.join(str(row.get(key, '')) for key in keys).casefold():
            return False
        if self.model.messages:
            return category == 'All messages' or row.get('category') == category
        return {'All targets': True, 'With position': bool(row.get('position_current')),
                'No current fix': not row.get('position_current'),
                'Beacons': bool(row.get('emergency')), 'Local AIS': row.get('data_source') == 'AIS',
                'AISHub': row.get('data_source') == 'AISHub'}.get(category, False)

    def _current(self) -> dict[str, Any]:
        index = self.table.currentIndex().row()
        return self.model.rows[index] if 0 <= index < len(self.model.rows) else {}

    def _render(self) -> None:
        query, category = self.search.text().strip().casefold(), self.category.currentText()
        selected = self._current()
        rows = [row for row in self._records if self._match(row, query, category)]
        if not self.model.messages:
            field = self._sort_column
            def order(row: dict[str, Any]) -> tuple[int, float | str]:
                value = vessel_name(row) if field == 'vessel' else row.get(field)
                return (0, value) if isinstance(value, (int, float)) else (1, str(value).casefold())
            rows.sort(key=order, reverse=self._descending)
            if field != 'vessel':
                rows.sort(key=lambda row: row.get(field) is None)
        if rows != self.model.rows:
            scroll = self.table.verticalScrollBar().value()
            self.model.replace(rows)
            for index, row in enumerate(rows):
                if (row == selected if self.model.messages else row['mmsi'] == selected.get('mmsi')):
                    self.table.selectRow(index)
                    break
            self.table.verticalScrollBar().setValue(scroll)
        self.summary.setText(f'{len(rows)} shown' if rows else 'No matching reports.')
        self._inspect()

    def _inspect(self) -> None:
        row = self._current()
        if self.model.messages:
            content = '\n'.join(f"{key.replace('_', ' ').capitalize()}: {json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value}"
                                for key, value in row.items() if key not in ('source_id', 'last_seen', 'received_at'))
        elif row and not self.pause.isChecked() and self._feed.get('selected_mmsi') == row['mmsi']:
            content = self._feed['selected_details']
        else:
            content = detail_text(row, [])
        self.watch.setEnabled(not self.model.messages and row.get('data_source') == 'AIS' and not row.get('own_vessel'))
        if self.details.toPlainText() != content.replace('\r\n', '\n'):
            offset = self.details.verticalScrollBar().value() if self.details.property('mmsi') == row.get('mmsi') else 0
            self.details.setPlainText(content)
            self.details.setProperty('mmsi', row.get('mmsi'))
            self.details.verticalScrollBar().setValue(offset)
        self.show_on_map.setEnabled(bool(row.get('position_current') and not self.pause.isChecked()))

    def _locate(self) -> None:
        row = self._current()
        if row.get('position_current') and not self.pause.isChecked():
            self.locate.emit(row['mmsi'])

    def highlight(self, identity: str) -> None:
        self.pause.setChecked(False)
        self.search.clear()
        self.category.setCurrentIndex(0)
        for index, row in enumerate(self.model.rows):
            if row['mmsi'] == identity:
                self.table.selectRow(index)
                self.table.setFocus()
                break
