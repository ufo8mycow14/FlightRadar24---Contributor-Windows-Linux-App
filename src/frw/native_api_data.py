"""Native settings and display for metered third-party aircraft APIs."""
from __future__ import annotations

import datetime
import math
from typing import Any
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from shiboken6 import isValid
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog,
                              QDoubleSpinBox, QFormLayout, QGridLayout, QHBoxLayout,
                              QLabel, QLineEdit, QPushButton, QSpinBox, QTableWidget,
                              QTableWidgetItem, QVBoxLayout, QWidget, QScrollArea)
from .native_settings import fit_dialog


PROVIDERS = ('opensky', 'planefinder', 'flightaware')
PROVIDER_TITLES = {
    'opensky': 'OpenSky Network', 'planefinder': 'Plane Finder',
    'flightaware': 'FlightAware',
}
FIELDS = ('icao', 'callsign', 'latitude', 'longitude', 'altitude', 'groundspeed',
          'track', 'origin', 'destination', 'registration', 'status',
          'departure_time', 'arrival_time', 'timestamp')
HEADERS = ('ICAO', 'Callsign', 'Latitude', 'Longitude', 'Altitude (ft)',
           'Speed (kt)', 'Track', 'Origin', 'Destination', 'Registration',
           'Status', 'Scheduled departure (UTC)', 'Scheduled arrival (UTC)',
           'Updated')


def _link_button(title, url):
    button = QPushButton(title)
    button.clicked.connect(lambda _checked=False: QDesktopServices.openUrl(QUrl(url)))
    return button


class ApiDataDialog(QDialog):
    """Manage API budgets and inspect manually requested aircraft data."""

    openAirframesRequested = Signal()
    openFr24Requested = Signal()
    inspectResultRequested = Signal(object)

    def __init__(self, invoke, parent=None, *, bounds_provider=None):
        super().__init__(parent)
        self._invoke = invoke
        self.bounds_provider = bounds_provider
        self._settings = {}
        self._results = {}
        self._inspect_sequence = 0
        self.setWindowTitle('API Data')
        self.setMinimumSize(620, 440)
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        layout = QVBoxLayout(content)
        intro = QLabel(
            'Choose which providers may supply aircraft data and set the maximum requests '
            'this app may spend. Provider quotas and account access apply. Automatic requests '
            'use the regional aircraft positions setting.'
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.automatic = QCheckBox('Refresh regional aircraft positions automatically')
        form.addRow(self.automatic)
        self.interval = QSpinBox()
        self.interval.setRange(15, 3600)
        self.interval.setSuffix(' seconds')
        form.addRow('Automatic refresh interval', self.interval)
        bounds_row = QHBoxLayout()
        self.use_bounds = QCheckBox('Use a bounded map area for position requests')
        self.use_bounds.setAccessibleName('Use a bounded map area for positions')
        self.use_bounds.toggled.connect(self._set_bounds_enabled)
        form.addRow(self.use_bounds)
        self.bounds = {}
        for key, label, lower, upper in (
                ('north', 'N', -90, 90), ('south', 'S', -90, 90),
                ('west', 'W', -180, 180), ('east', 'E', -180, 180)):
            cell = QWidget()
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            cell_layout.addWidget(QLabel(label))
            spin = QDoubleSpinBox()
            spin.setRange(lower, upper)
            spin.setDecimals(4)
            spin.setAccessibleName({'north': 'North latitude', 'south': 'South latitude',
                                    'west': 'West longitude', 'east': 'East longitude'}[key])
            self.bounds[key] = spin
            cell_layout.addWidget(spin)
            bounds_row.addWidget(cell)
        self.current_bounds = QPushButton('Use current map view')
        self.current_bounds.setEnabled(callable(bounds_provider))
        self.current_bounds.setAccessibleName('Use current map view bounds')
        self.current_bounds.clicked.connect(self._use_map_bounds)
        form.addRow('Map bounds', bounds_row)
        form.addRow(self.current_bounds)
        layout.addLayout(form)

        self.provider_checks = {}
        self.dataset_checks = {}
        self.daily_limits = {}
        self.monthly_limits = {}
        self.spacing = {}
        self.credential_fields = {}
        self.provider_status = {}
        providers = QGridLayout()
        providers.addWidget(QLabel('Provider'), 0, 0)
        providers.addWidget(QLabel('Enabled'), 0, 1)
        providers.addWidget(QLabel('Positions'), 0, 2)
        providers.addWidget(QLabel('Flights'), 0, 3)
        providers.addWidget(QLabel('Daily cap'), 0, 4)
        providers.addWidget(QLabel('Monthly cap'), 0, 5)
        providers.addWidget(QLabel('Min. gap'), 0, 6)
        for row, provider in enumerate(PROVIDERS, 1):
            providers.addWidget(QLabel(PROVIDER_TITLES[provider]), row, 0)
            self.provider_checks[provider] = QCheckBox('Allow')
            self.provider_checks[provider].setAccessibleName(f'Enable {PROVIDER_TITLES[provider]}')
            providers.addWidget(self.provider_checks[provider], row, 1)
            positions = QCheckBox('Allow')
            positions.setAccessibleName(f'Allow {PROVIDER_TITLES[provider]} regional positions')
            providers.addWidget(positions, row, 2)
            flights = QCheckBox('Allow')
            flights.setAccessibleName(f'Allow {PROVIDER_TITLES[provider]} flight lookup')
            if provider == 'opensky':
                flights.setEnabled(False)
                flights.setToolTip('OpenSky provides regional aircraft states. Choose FlightAware or Plane Finder for named flight lookups.')
            if provider == 'planefinder':
                flights.setToolTip('Flight lookup uses Plane Finder live positions filtered by callsign.')
            providers.addWidget(flights, row, 3)
            self.dataset_checks[provider] = {'positions': positions, 'flights': flights}
            daily = QSpinBox()
            daily.setRange(1, 1000000)
            daily.setAccessibleName(f'{PROVIDER_TITLES[provider]} daily request cap')
            daily.setSuffix(' calls')
            self.daily_limits[provider] = daily
            providers.addWidget(daily, row, 4)
            monthly = QSpinBox()
            monthly.setRange(1, 1000000)
            monthly.setAccessibleName(f'{PROVIDER_TITLES[provider]} monthly request cap')
            monthly.setSuffix(' calls')
            self.monthly_limits[provider] = monthly
            providers.addWidget(monthly, row, 5)
            gap = QSpinBox()
            gap.setRange(0, 86400)
            gap.setSpecialValueText('Standard')
            gap.setSuffix(' s')
            gap.setAccessibleName(f'{PROVIDER_TITLES[provider]} minimum request gap in seconds')
            gap.setToolTip('Applies to all requests. Standard adds no delay to provider limits.')
            self.spacing[provider] = gap
            providers.addWidget(gap, row, 6)
            status = QLabel('Loading…')
            status.setWordWrap(True)
            status.setTextFormat(Qt.TextFormat.PlainText)
            self.provider_status[provider] = status
            providers.addWidget(status, len(PROVIDERS) + row, 0, 1, 7)
        layout.addLayout(providers)
        self.settings_status = QLabel('')
        self.settings_status.setWordWrap(True)
        self.settings_status.setTextFormat(Qt.TextFormat.PlainText)
        self.settings_status.setAccessibleName('API Data settings status')
        layout.addWidget(self.settings_status)

        credentials = QFormLayout()
        self.credential_fields['opensky_client_id'] = QLineEdit()
        self.credential_fields['opensky_client_secret'] = QLineEdit()
        self.credential_fields['opensky_client_secret'].setEchoMode(QLineEdit.EchoMode.Password)
        self.credential_fields['planefinder_api_key'] = QLineEdit()
        self.credential_fields['planefinder_api_key'].setEchoMode(QLineEdit.EchoMode.Password)
        self.credential_fields['flightaware_api_key'] = QLineEdit()
        self.credential_fields['flightaware_api_key'].setEchoMode(QLineEdit.EchoMode.Password)
        for key, title, hint in (
            ('opensky_client_id', 'OpenSky client ID', 'Create API client credentials in your OpenSky account. Both fields are required.'),
            ('opensky_client_secret', 'OpenSky client secret', 'Leave both blank to keep the saved credentials.'),
            ('planefinder_api_key', 'Plane Finder API key', 'Requires an active Plane Finder API subscription. Standard live position pages use 10 credits when non-empty.'),
            ('flightaware_api_key', 'FlightAware AeroAPI key', 'AeroAPI usage may be chargeable. Check your plan and remaining allowance.'),
        ):
            edit = self.credential_fields[key]
            edit.setAccessibleName(title)
            edit.setPlaceholderText('Blank keeps saved credential')
            edit.setToolTip(hint)
            credentials.addRow(title, edit)
        self.remove_credentials = {}
        for provider, field in (('opensky', 'opensky_client_secret'),
                                ('planefinder', 'planefinder_api_key'),
                                ('flightaware', 'flightaware_api_key')):
            remove = QCheckBox(f'Remove saved {PROVIDER_TITLES[provider]} credentials')
            remove.setAccessibleName(f'Remove saved {PROVIDER_TITLES[provider]} API credentials')
            self.remove_credentials[provider] = remove
            credentials.addRow('', remove)
        layout.addLayout(credentials)
        note = QLabel(
            'OpenSky offers anonymous regional positions. Add OAuth client credentials to use your account allowance. '
            'Plane Finder requires an active API subscription. FlightAware requires an AeroAPI key. '
            'Before each FlightAware lookup, the app checks estimated monthly spend against US$5. '
            'FlightAware updates account usage every ten minutes.'
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        links = (
                ('OpenSky API account', 'https://opensky-network.org/account'),
                ('OpenSky API guide', 'https://openskynetwork.github.io/opensky-api/rest.html'),
                ('Plane Finder API docs', 'https://api.planefinder.net/docs/getting-started'),
                ('FlightAware AeroAPI', 'https://www.flightaware.com/aeroapi/portal/documentation'),
                ('FlightAware pricing', 'https://www.flightaware.com/commercial/aeroapi/'),
        )
        links_grid = QGridLayout()
        for index, (title, url) in enumerate(links):
            links_grid.addWidget(_link_button(title, url), index // 3, index % 3)
        self.airframes_link = QPushButton('Airframes settings…')
        self.airframes_link.clicked.connect(lambda _checked=False: self.openAirframesRequested.emit())
        self.fr24_link = QPushButton('Flightradar24 API settings…')
        self.fr24_link.clicked.connect(lambda _checked=False: self.openFr24Requested.emit())
        links_grid.addWidget(self.airframes_link, 1, 2)
        links_grid.addWidget(self.fr24_link, 2, 0)
        layout.addLayout(links_grid)

        request_row = QGridLayout()
        self.kind = QComboBox()
        self.kind.addItem('Regional aircraft positions', 'positions')
        self.kind.addItem('Flight details by callsign or ident', 'flights')
        request_row.addWidget(self.kind, 0, 0)
        self.ident = QLineEdit()
        self.ident.setMaxLength(16)
        self.ident.setPlaceholderText('Flight callsign or ident')
        self.ident.setAccessibleName('Flight callsign or ident')
        request_row.addWidget(self.ident, 0, 1)
        self.request_source = QComboBox()
        self.request_source.setAccessibleName('Provider for this request')
        self.request_source.addItem('Balance eligible providers', '')
        for provider in PROVIDERS:
            self.request_source.addItem(PROVIDER_TITLES[provider] + ' only', provider)
        request_row.addWidget(self.request_source, 1, 0)
        self.refresh = QPushButton('Request data')
        self.refresh.clicked.connect(self._request_data)
        request_row.addWidget(self.refresh, 1, 1)
        layout.addLayout(request_row)
        self.kind.currentIndexChanged.connect(self._kind_changed)

        self.results_status = QLabel('No provider data requested yet.')
        self.results_status.setWordWrap(True)
        self.results_status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.results_status)
        self.result_source = QComboBox()
        self.result_source.setAccessibleName('Which cached provider result to display')
        self.result_source.addItem('Latest request', '')
        self.result_source.setVisible(False)
        self.result_source.currentIndexChanged.connect(lambda _index: self._show_results(self.kind.currentData()))
        layout.addWidget(self.result_source)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setAccessibleName('API aircraft data results')
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table, 1)
        self.inspect = QPushButton('Open aircraft details')
        self.inspect.setEnabled(False)
        self.inspect.clicked.connect(self._inspect_selected)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.itemActivated.connect(lambda _item: self._inspect_selected())
        self.save = QPushButton('Save API Data settings')
        self.save.clicked.connect(self._save)
        self.close_button = QPushButton('Close')
        self.close_button.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addWidget(self.save)
        buttons.addStretch(1)
        buttons.addWidget(self.inspect)
        buttons.addWidget(self.close_button)
        outer.addLayout(buttons)
        self.ident.setEnabled(False)
        self._set_bounds_enabled(self.use_bounds.isChecked())
        self.invoke('/api/api-data', None, self._loaded_settings)
        self.invoke('/api/api-data/results', None, self._loaded_results)
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(3000)
        self._status_timer.timeout.connect(self._refresh_live_status)
        self._status_timer.start()
        self.finished.connect(self._status_timer.stop)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        fit_dialog(self, 1080, 820)

    def invoke(self, path, data, callback):
        def received(value, error=None):
            if isValid(self):
                callback(value, error)

        self._invoke(path, data, received)

    def hideEvent(self, event):
        self._selection_changed()
        self._status_timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self._status_timer.start()

    def _set_bounds_enabled(self, enabled):
        for control in self.bounds.values():
            control.setEnabled(bool(enabled))
        self.current_bounds.setEnabled(bool(enabled) and callable(self.bounds_provider))

    def _refresh_live_status(self):
        self.invoke('/api/api-data', None, self._refresh_provider_status)
        self.invoke('/api/api-data/results', None, self._loaded_results)

    def _refresh_provider_status(self, value, error):
        if error or not isinstance(value, dict):
            return
        providers = value.get('providers') or {}
        self.settings_status.setText(str(value.get('message') or ''))
        for provider in PROVIDERS:
            self.provider_status[provider].setText(
                self._provider_summary(provider, providers.get(provider) or {}))

    def _use_map_bounds(self):
        if not callable(self.bounds_provider):
            return
        try:
            north, south, west, east = (float(value) for value in self.bounds_provider())
        except (TypeError, ValueError, OverflowError):
            self.results_status.setText('The current map view does not have valid geographic bounds.')
            return
        if (not all(math.isfinite(value) for value in (north, south, west, east))
                or not -90 <= south < north <= 90
                or not -180 <= west < east <= 180):
            self.results_status.setText('The current map view crosses the date line or has invalid bounds. Set its west and east limits manually.')
            return
        self.use_bounds.setChecked(True)
        for key, value in zip(('north', 'south', 'west', 'east'),
                              (north, south, west, east)):
            self.bounds[key].setValue(float(value))

    def _loaded_settings(self, value, error):
        if error:
            self.results_status.setText(f'Could not load API settings: {error}')
            return
        self._settings = value or {}
        general_message = self._settings.get('message')
        self.settings_status.setText(str(general_message or ''))
        self.automatic.setChecked(bool(self._settings.get('automatic')))
        self.interval.setValue(int(self._settings.get('interval_seconds', 60)))
        bounds = self._settings.get('bounds') or ''
        numbers = []
        if bounds:
            try:
                numbers = [float(part) for part in bounds.split(',')]
                if len(numbers) != 4 or not all(math.isfinite(number) for number in numbers):
                    numbers = []
            except (ValueError, TypeError):
                numbers = []
        self.use_bounds.setChecked(bool(numbers))
        for key, number in zip(('north', 'south', 'west', 'east'), numbers or (0, 0, 0, 0)):
            self.bounds[key].setValue(number)
        states = self._settings.get('providers') or {}
        for provider in PROVIDERS:
            settings = states.get(provider) or {}
            self.provider_checks[provider].setChecked(bool(settings.get('enabled')))
            for kind in ('positions', 'flights'):
                self.dataset_checks[provider][kind].setChecked(bool(settings.get(kind)))
            if provider == 'opensky':
                self.dataset_checks[provider]['flights'].setChecked(False)
            self.daily_limits[provider].setValue(int(settings.get('daily_limit', 0)))
            self.monthly_limits[provider].setValue(int(settings.get('monthly_limit', 0)))
            self.spacing[provider].setValue(int(settings.get('min_interval_seconds', 0)))
            self.provider_status[provider].setText(self._provider_summary(provider, settings))

    def _provider_summary(self, provider, settings):
        state = 'Credentials saved' if settings.get('has_credentials') else 'Credentials not saved'
        if provider == 'opensky' and not settings.get('has_credentials'):
            state += ' · anonymous access may be available'
        if provider == 'planefinder' and not settings.get('has_credentials'):
            state += ' · active API key required'
        used_today = settings.get('used_today', 0)
        used_month = settings.get('used_month', 0)
        message = settings.get('message') or 'No recent provider status.'
        retry_at = settings.get('retry_at')
        if retry_at:
            try:
                message += ' · Retry after ' + datetime.datetime.fromtimestamp(
                    float(retry_at)).astimezone().strftime('%H:%M:%S %Z')
            except (ValueError, TypeError, OSError, OverflowError):
                pass
        return (f'{state} · {used_today} calls today · {used_month} this month · {message}')

    def _loaded_results(self, value, error):
        if error:
            self.results_status.setText(f'Could not load latest API results: {error}')
            return
        kind = self.kind.currentData()
        previous = self._results
        self._results = value or {}
        if (previous.get(kind) != self._results.get(kind)
                or previous.get('by_provider', {}).get(kind) != self._results.get('by_provider', {}).get(kind)):
            self._show_results(kind)

    def _selected_reference(self):
        item = self.table.item(self.table.currentRow(), 0)
        if item is not None and item.isSelected():
            return item.data(Qt.ItemDataRole.UserRole)
        return None

    def _selection_changed(self):
        self._inspect_sequence += 1
        self.inspect.setEnabled(bool(self._selected_reference()))

    def _inspect_selected(self):
        reference = self._selected_reference()
        if not reference or not self.inspect.isEnabled():
            return
        self.inspect.setEnabled(False)
        self._inspect_sequence += 1
        sequence = self._inspect_sequence

        def loaded(detail, error):
            if sequence != self._inspect_sequence or not self.isVisible():
                return
            self.inspect.setEnabled(bool(self._selected_reference()))
            if error or not isinstance(detail, dict) or detail.get('source') != 'api-data':
                self.results_status.setText(str(error or 'The selected result is no longer available.'))
                return
            self.hide()
            self.inspectResultRequested.emit(detail)

        self.invoke('/api/api-data/inspect', reference, loaded)

    def _kind_changed(self):
        flights = self.kind.currentData() == 'flights'
        self.ident.setEnabled(flights)
        self.ident.setPlaceholderText('Required for a flight lookup' if flights else 'Not used for regional positions')
        self._show_results(self.kind.currentData())

    def _show_results(self, kind):
        result = self._results.get(kind) or {}
        retained = (self._results.get('by_provider') or {}).get(kind, {})
        providers = [key for key in PROVIDERS if key in retained]
        if providers != [self.result_source.itemData(i) for i in range(1, self.result_source.count())]:
            selection = self.result_source.currentData()
            self.result_source.blockSignals(True)
            self.result_source.clear()
            self.result_source.addItem('Latest request', '')
            for key in providers:
                self.result_source.addItem(PROVIDER_TITLES[key], key)
            self.result_source.setCurrentIndex(max(0, self.result_source.findData(selection)))
            self.result_source.blockSignals(False)
        self.result_source.setVisible(bool(providers))
        result = retained.get(self.result_source.currentData(), result)
        rows = result.get('rows') or []
        self.table.setSortingEnabled(False)
        self.table.clearSelection()
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for column, field in enumerate(FIELDS):
                value = row.get(field)
                if field == 'timestamp' and value is not None:
                    try:
                        value = datetime.datetime.fromtimestamp(float(value), datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
                    except (ValueError, TypeError, OSError, OverflowError):
                        value = ''
                if value is None:
                    value = ''
                item = QTableWidgetItem(str(value))
                if column == 0 and row.get('row_id'):
                    item.setData(Qt.ItemDataRole.UserRole, {
                        'kind': kind, 'provider': result.get('provider'),
                        'received_at': result.get('received_at'),
                        'index': row_index, 'row_id': row['row_id'],
                    })
                if field in ('latitude', 'longitude', 'altitude', 'groundspeed', 'track', 'timestamp'):
                    try:
                        item.setData(Qt.ItemDataRole.EditRole, float(value))
                    except (ValueError, TypeError):
                        pass
                self.table.setItem(row_index, column, item)
        self.table.resizeColumnsToContents()
        self.table.setSortingEnabled(True)
        provider = PROVIDER_TITLES.get(result.get('provider'), 'No provider')
        received_at = result.get('received_at')
        stamp = ''
        if received_at:
            try:
                stamp = ' · received ' + datetime.datetime.fromtimestamp(
                    float(received_at), datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
            except (ValueError, TypeError, OSError, OverflowError):
                pass
        message = result.get('message') or 'No provider request has been made for this data type.'
        self.results_status.setText(f'{provider} · {len(rows)} results{stamp} · {message}')

    def _request_data(self):
        kind = self.kind.currentData()
        ident = self.ident.text().strip() if kind == 'flights' else ''
        if kind == 'flights' and not ident:
            self.results_status.setText('Enter a callsign or flight ident.')
            self.ident.setFocus()
            return
        self.refresh.setEnabled(False)
        self.results_status.setText('Requesting provider data…')
        request = {'kind': kind, 'ident': ident}
        if self.request_source.currentData():
            request['provider'] = self.request_source.currentData()
        self.invoke('/api/api-data/refresh', request, self._requested)

    def _requested(self, value, error):
        self.refresh.setEnabled(True)
        if error:
            self.results_status.setText(f'API data request failed: {error}')
            return
        if value:
            self._results[value.get('kind', self.kind.currentData())] = value
        self._show_results(self.kind.currentData())
        self.invoke('/api/api-data/results', None, self._loaded_results)
        self.invoke('/api/api-data', None, self._refresh_provider_status)

    def _save(self):
        bounds = ','.join(format(self.bounds[key].value(), '.7g')
                          for key in ('north', 'south', 'west', 'east'))
        providers: dict[str, dict[str, Any]] = {}
        patch = {
            'automatic': self.automatic.isChecked(),
            'interval_seconds': self.interval.value(),
            'bounds': bounds if self.use_bounds.isChecked() else '',
            'providers': providers,
        }
        for provider in PROVIDERS:
            providers[provider] = {
                'enabled': self.provider_checks[provider].isChecked(),
                'positions': self.dataset_checks[provider]['positions'].isChecked(),
                'flights': self.dataset_checks[provider]['flights'].isChecked(),
                'daily_limit': self.daily_limits[provider].value(),
                'monthly_limit': self.monthly_limits[provider].value(),
                'min_interval_seconds': self.spacing[provider].value(),
            }
        credentials: dict[str, dict[str, str]] = {}
        client_id = self.credential_fields['opensky_client_id'].text().strip()
        client_secret = self.credential_fields['opensky_client_secret'].text().strip()
        api_key = self.credential_fields['flightaware_api_key'].text().strip()
        if self.remove_credentials['opensky'].isChecked():
            credentials['opensky'] = {}
        elif client_id or client_secret:
            credentials['opensky'] = {'client_id': client_id, 'client_secret': client_secret}
        planefinder_key = self.credential_fields['planefinder_api_key'].text().strip()
        if self.remove_credentials['planefinder'].isChecked():
            credentials['planefinder'] = {}
        elif planefinder_key:
            credentials['planefinder'] = {'api_key': planefinder_key}
        if self.remove_credentials['flightaware'].isChecked():
            credentials['flightaware'] = {}
        elif api_key:
            credentials['flightaware'] = {'api_key': api_key}
        for provider, value in credentials.items():
            providers[provider]['credentials'] = value
            if not value:
                providers[provider]['enabled'] = False
        self.save.setEnabled(False)
        self.invoke('/api/api-data', patch, self._saved)

    def _saved(self, value, error):
        self.save.setEnabled(True)
        if error:
            self.results_status.setText(f'Could not save API Data settings: {error}')
            return
        self._settings = value or {}
        for remove in self.remove_credentials.values():
            remove.setChecked(False)
        for edit in self.credential_fields.values():
            edit.clear()
        self._loaded_settings(self._settings, None)
        self.results_status.setText('API Data settings saved.')
