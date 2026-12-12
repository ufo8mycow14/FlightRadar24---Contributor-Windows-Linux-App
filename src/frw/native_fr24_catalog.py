"""On-demand, read-only browser for documented Flightradar24 API endpoints."""
from __future__ import annotations

import json

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .fr24_catalog import BY_KEY, ENDPOINTS, MAX_RESPONSE_CHARS, make_query


class _ResultSignals(QObject):
    done = Signal(object, object)


class _QueryTask(QRunnable):
    def __init__(self, overlay, path, params, signals):
        super().__init__()
        self.overlay, self.path, self.params, self.signals = overlay, path, params, signals

    def run(self):
        try:
            value = self.overlay.request_json(self.path, self.params)
            self.signals.done.emit(value, None)
        except Exception as error:
            self.signals.done.emit(None, error)


class Fr24CatalogDialog(QDialog):
    """Issue one bounded API query at a time; render the complete response locally."""

    def __init__(self, overlay, parent=None, *, bounds_provider=None):
        super().__init__(parent)
        self.overlay = overlay
        self._bounds_provider = bounds_provider
        self.fields = {}
        self.map_bounds_button = None
        self.busy = False
        self._closed = False
        self.pool = QThreadPool.globalInstance()
        self.signals = _ResultSignals()
        self.signals.done.connect(self._finished)
        self.setWindowTitle("Flightradar24 API data")
        self.resize(900, 700)
        self.setMinimumSize(650, 500)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Browse data available through your Flightradar24 API subscription."))
        layout.addWidget(QLabel("Queries use API credits. Automatic map requests pause while this window is open."))
        self.endpoint = QComboBox()
        self.endpoint.setAccessibleName("Flightradar24 API endpoint")
        for spec in ENDPOINTS:
            self.endpoint.addItem(spec.title, spec.key)
        self.endpoint.currentIndexChanged.connect(self._fields_changed)
        layout.addWidget(self.endpoint)
        self.description = QLabel()
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.form_widget = QWidget()
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form_widget.setLayout(self.form)
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.form_scroll.setWidget(self.form_widget)
        layout.addWidget(self.form_scroll, 1)
        row = QHBoxLayout()
        self.run_button = QPushButton("Run query")
        self.run_button.setToolTip("Run the selected API query (Ctrl+Return)")
        self.run_button.clicked.connect(self.run_query)
        self.status = QLabel("Ready")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        row.addWidget(self.run_button)
        row.addWidget(self.status, 1)
        self.find_edit = QLineEdit()
        self.find_edit.setAccessibleName("Find text in API response")
        self.find_edit.setPlaceholderText("Find in response… (Ctrl+F)")
        self.find_edit.setClearButtonEnabled(True)
        self.find_edit.setMinimumWidth(220)
        self.find_edit.setMaximumWidth(280)
        self.find_edit.returnPressed.connect(self.find_next)
        self.find_edit.textChanged.connect(self._find_from_start)
        self.find_button = QPushButton("Next")
        self.find_button.setAccessibleName("Find next match in API response")
        self.find_button.clicked.connect(self.find_next)
        row.addWidget(self.find_edit)
        row.addWidget(self.find_button)
        layout.addLayout(row)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.output.setPlaceholderText("Query results will appear here.")
        self.output.setAccessibleName("Flightradar24 API response")
        layout.addWidget(self.output, 2)
        attribution = QLabel("Data provided by Flightradar24 API · API access requires a separate subscription and token.")
        attribution.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(attribution)
        for seq in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(seq), self)
            shortcut.activated.connect(self.run_query)
        find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        find_shortcut.activated.connect(self._focus_find)
        self._fields_changed()

    def _fields_changed(self, *_):
        self.output.clear()
        self.status.setText("Ready")
        while self.form.rowCount():
            self.form.removeRow(0)
        self.fields.clear()
        self.map_bounds_button = None
        spec = BY_KEY[self.endpoint.currentData()]
        self.description.setText(f"{spec.description}\nCost: {spec.credits}")
        for key, label, required in spec.fields:
            edit: QComboBox | QLineEdit
            if key == "period":
                edit = QComboBox()
                edit.addItems(("24h", "7d", "30d", "1y"))
            else:
                edit = QLineEdit()
                edit.setMaxLength(200)
                edit.setPlaceholderText("Required" if required else "Optional")
            edit.setAccessibleName(label)
            self.fields[key] = edit
            if key == "bounds":
                container = QWidget()
                box = QHBoxLayout(container)
                box.setContentsMargins(0, 0, 0, 0)
                box.setSpacing(6)
                box.addWidget(edit, 1)
                btn = QPushButton("Use map view")
                btn.setAccessibleName("Use current map view bounds")
                btn.setToolTip("Fill North,South,West,East from the current Airspace map viewport")
                btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
                btn.setEnabled(callable(self._bounds_provider))
                btn.clicked.connect(self.use_current_map_bounds)
                box.addWidget(btn)
                self.map_bounds_button = btn
                self.form.addRow(label + (" *" if required else ""), container)
            else:
                self.form.addRow(label + (" *" if required else ""), edit)
        try:
            settings = self.overlay.preferences()
        except Exception:
            settings = {}
        if not isinstance(settings, dict):
            settings = {}
        for key, edit in self.fields.items():
            if key == "limit" and isinstance(edit, QLineEdit):
                value = settings.get("limit", 20)
                edit.setText(str(value if type(value) is int and 1 <= value <= 5000 else 20))
                edit.setPlaceholderText("Uses API settings result cap")
            elif key == "bounds" and isinstance(edit, QLineEdit) and settings.get("bounds"):
                edit.setText(str(settings["bounds"]))
            elif key == "period" and isinstance(edit, QComboBox):
                edit.setCurrentText("24h")

    def run_query(self):
        if self.busy:
            return
        if 'limit' in self.fields and not self.fields['limit'].text().strip():
            self.status.setText('Enter a result cap before running this query.')
            return
        try:
            path, params = make_query(self.endpoint.currentData(),
                                      {key: (widget.currentText() if isinstance(widget, QComboBox) else widget.text())
                                       for key, widget in self.fields.items()})
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.busy = True
        self.endpoint.setEnabled(False)
        self.form_widget.setEnabled(False)
        self.run_button.setEnabled(False)
        self.status.setText("Requesting Flightradar24 data…")
        self.output.clear()
        self.pool.start(_QueryTask(self.overlay, path, params, self.signals))

    def use_current_map_bounds(self):
        if "bounds" not in self.fields or not callable(self._bounds_provider):
            return
        north, south, west, east = self._bounds_provider()
        self.fields["bounds"].setText(",".join(format(v, ".7g") for v in (north, south, west, east)))

    def _focus_find(self):
        self.find_edit.setFocus()
        self.find_edit.selectAll()

    def _find_from_start(self, query):
        cursor = self.output.textCursor()
        cursor.movePosition(cursor.MoveOperation.Start)
        self.output.setTextCursor(cursor)
        if query.strip():
            self.find_next()

    def find_next(self):
        needle = self.find_edit.text().strip()
        if not needle or not self.output.toPlainText():
            return False
        if self.output.find(needle):
            return True
        cursor = self.output.textCursor()
        cursor.movePosition(cursor.MoveOperation.Start)
        self.output.setTextCursor(cursor)
        found = self.output.find(needle)
        if not found:
            self.status.setText(f"No match for '{needle}' in current response.")
        return found

    def closeEvent(self, event):
        self._closed = True
        try:
            self.signals.done.disconnect(self._finished)
        except (RuntimeError, TypeError):
            pass
        self.output.clear()
        super().closeEvent(event)

    def _finished(self, value, error):
        if self._closed:
            return
        self.busy = False
        self.endpoint.setEnabled(True)
        self.form_widget.setEnabled(True)
        self.run_button.setEnabled(True)
        if error is not None:
            self.status.setText(str(error))
            return
        text = json.dumps(value, ensure_ascii=False, indent=2, default=str)
        if len(text) > MAX_RESPONSE_CHARS:
            self.status.setText(f"Response exceeded the {MAX_RESPONSE_CHARS:,}-character display limit.")
            return
        self.output.setPlainText(text)
        self.status.setText("Response received. Check the endpoint's credit and retention terms.")
