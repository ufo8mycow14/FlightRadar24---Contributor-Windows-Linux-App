"""On-demand, read-only browser for documented Airframes API data."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from .airframes_catalog import BY_KEY


class AirframesCatalogDialog(QDialog):
    """Issue bounded queries through the local controller; the UI never handles credentials."""

    def __init__(self, invoke, parent=None):
        super().__init__(parent)
        self.invoke = invoke
        self.fields = {}
        self.busy = False
        self._closed = False
        self._catalog = None
        self.setWindowTitle('Airframes data browser')
        self.resize(900, 700)
        self.setMinimumSize(620, 480)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Browse public Airframes data; some queries may be available without an API key.'))
        layout.addWidget(QLabel('Account-specific data or entitlements may require an API key. Queries run only when selected and may count toward your account quota.'))
        self.endpoint = QComboBox()
        self.endpoint.setAccessibleName('Airframes API query')
        self.endpoint.setEnabled(False)
        self.endpoint.currentIndexChanged.connect(self._fields_changed)
        layout.addWidget(self.endpoint)
        self.description = QLabel('Loading the local query catalogue…')
        self.description.setWordWrap(True)
        layout.addWidget(self.description)

        self.form_widget = QWidget()
        self.form = QFormLayout(self.form_widget)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.form_scroll.setWidget(self.form_widget)
        layout.addWidget(self.form_scroll, 1)

        row = QHBoxLayout()
        self.run_button = QPushButton('Run query')
        self.run_button.setToolTip('Run selected query (Ctrl+Return)')
        self.run_button.setEnabled(False)
        self.run_button.clicked.connect(self.run_query)
        row.addWidget(self.run_button)
        self.status = QLabel('Loading catalogue…')
        self.status.setWordWrap(True)
        row.addWidget(self.status, 1)
        self.find_edit = QLineEdit()
        self.find_edit.setAccessibleName('Find text in Airframes response')
        self.find_edit.setPlaceholderText('Find in response… (Ctrl+F)')
        self.find_edit.setClearButtonEnabled(True)
        self.find_edit.returnPressed.connect(self.find_next)
        self.find_edit.textChanged.connect(self._find_from_start)
        row.addWidget(self.find_edit)
        self.find_button = QPushButton('Next')
        self.find_button.setAccessibleName('Find next match in Airframes response')
        self.find_button.clicked.connect(self.find_next)
        row.addWidget(self.find_button)
        layout.addLayout(row)

        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.output.setPlaceholderText('Query results will appear here.')
        self.output.setAccessibleName('Airframes API response')
        layout.addWidget(self.output, 2)
        attribution = QLabel('Data provided by Airframes.io and its community of feeders. API access and returned data depend on your account plan. The upstream API schema licence is not identified.')
        attribution.setTextFormat(Qt.TextFormat.PlainText)
        attribution.setWordWrap(True)
        layout.addWidget(attribution)
        for sequence in ('Ctrl+Return', 'Ctrl+Enter'):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(self.run_query)
        QShortcut(QKeySequence.StandardKey.Find, self).activated.connect(self._focus_find)
        self._load_catalog()

    def _load_catalog(self):
        try:
            self.invoke('/api/airframes/catalog', None, self._catalog_loaded)
        except Exception as error:
            self._catalog_loaded(None, error)

    def _catalog_loaded(self, value, error=None):
        if self._closed:
            return
        if error:
            self.status.setText('Catalogue unavailable')
            self.description.setText(str(error))
            return
        if isinstance(value, dict) and 'result' in value and not value.get('operations'):
            value = value['result']
        if not isinstance(value, dict) or not isinstance(value.get('operations'), list):
            self.status.setText('Catalogue unavailable')
            self.description.setText('The local Airframes query catalogue returned an unexpected response.')
            return
        self._catalog = value
        for item in value['operations']:
            if isinstance(item, dict) and item.get('key') in BY_KEY:
                self.endpoint.addItem(str(item.get('title') or item['key']), item['key'])
        self.endpoint.setEnabled(self.endpoint.count() > 0)
        self.run_button.setEnabled(self.endpoint.count() > 0)
        if self.endpoint.count():
            self._fields_changed()
            self.status.setText('Ready · local catalogue; no network request made')
        else:
            self.status.setText('No supported queries')
        note = str(value.get('rate_limit_note') or '')
        if note:
            self.description.setText(note)

    def _fields_changed(self, *_):
        self.output.clear()
        if self.busy:
            return
        while self.form.rowCount():
            self.form.removeRow(0)
        self.fields.clear()
        key = self.endpoint.currentData()
        spec = BY_KEY.get(key)
        if not spec:
            self.description.setText('Choose a documented Airframes API query.')
            return
        self.description.setText(spec['summary'] + (('\n' + spec['note']) if spec.get('note') else ''))
        for parameter in spec['parameters']:
            name = parameter['name']
            field: QComboBox | QCheckBox | QPlainTextEdit | QLineEdit
            if parameter.get('choices'):
                field = QComboBox()
                field.addItems([str(choice) for choice in parameter['choices']])
                if parameter.get('default') is not None:
                    index = field.findText(str(parameter['default']))
                    if index >= 0:
                        field.setCurrentIndex(index)
            elif parameter['type'] == 'boolean':
                field = QCheckBox('Yes')
                field.setChecked(parameter.get('default') is True or parameter.get('default') == 'true')
            elif parameter['type'] == 'textarea':
                field = QPlainTextEdit()
                field.setMaximumHeight(140)
                field.setPlaceholderText('Required' if parameter.get('required') else 'Optional')
                if parameter.get('max_length'):
                    field.setToolTip(f"At most {parameter['max_length']} characters")
            else:
                field = QLineEdit()
                field.setMaxLength(min(512, int(parameter.get('max_length', 512))))
                if parameter.get('default') is not None:
                    field.setText(str(parameter['default']))
                else:
                    field.setPlaceholderText('Required' if parameter.get('required') else 'Optional')
                if parameter.get('minimum') is not None and parameter.get('maximum') is not None:
                    field.setToolTip(f"Range: {parameter['minimum']} to {parameter['maximum']}")
            field.setAccessibleName(parameter['label'])
            help_text = parameter.get('help', '')
            if help_text:
                field.setToolTip(help_text)
            self.fields[name] = field
            self.form.addRow(parameter['label'] + (' *' if parameter.get('required') else ''), field)

    def _read_params(self):
        params: dict[str, str | bool] = {}
        for parameter in BY_KEY[self.endpoint.currentData()]['parameters']:
            field = self.fields[parameter['name']]
            if isinstance(field, QCheckBox):
                params[parameter['name']] = field.isChecked()
            elif isinstance(field, QComboBox):
                value = field.currentText()
                if value:
                    params[parameter['name']] = value
            elif isinstance(field, QPlainTextEdit):
                value = field.toPlainText()
                if value:
                    params[parameter['name']] = value
            else:
                value = field.text().strip()
                if value:
                    params[parameter['name']] = value
        return params

    def run_query(self):
        if self.busy or not self.endpoint.currentData():
            return
        operation = self.endpoint.currentData()
        try:
            params = self._read_params()
        except Exception as error:
            self.status.setText(str(error))
            return
        self.busy = True
        self.endpoint.setEnabled(False)
        self.form_widget.setEnabled(False)
        self.run_button.setEnabled(False)
        self.status.setText('Querying Airframes…')
        self.output.clear()
        try:
            self.invoke('/api/airframes/query', {
                'operation': operation, 'params': params,
            }, self._finished)
        except Exception as error:
            self._finished(None, error)

    def _finished(self, value, error):
        self.busy = False
        if self._closed:
            return
        self.endpoint.setEnabled(bool(self.endpoint.count()))
        self.form_widget.setEnabled(bool(self.endpoint.count()))
        self.run_button.setEnabled(bool(self.endpoint.count()))
        if error:
            self.status.setText('Query failed')
            self.output.setPlainText(str(error))
            return
        if not isinstance(value, dict):
            self.status.setText('Invalid response')
            self.output.setPlainText('The local controller returned an unexpected response.')
            return
        if value.get('state') == 'error':
            self.status.setText('Query failed · ' + str(value.get('error_code') or 'error'))
            self.output.setPlainText(str(value.get('message') or 'Airframes query failed.'))
            return
        result = value.get('result', value)
        try:
            rendered = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
        except (TypeError, ValueError):
            rendered = str(result)
        self.output.setPlainText(rendered)
        self.output.moveCursor(QTextCursor.MoveOperation.Start)
        self.status.setText(str(value.get('title') or 'Query complete'))

    def _focus_find(self):
        self.find_edit.setFocus()
        self.find_edit.selectAll()

    def _find_from_start(self, *_):
        self.output.moveCursor(QTextCursor.MoveOperation.Start)
        self.find_next()

    def find_next(self):
        text = self.find_edit.text()
        if text and not self.output.find(text):
            self.output.moveCursor(self.output.textCursor().MoveOperation.Start)
            self.output.find(text)

    def closeEvent(self, event):
        self._closed = True
        super().closeEvent(event)
