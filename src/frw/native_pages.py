"""Native receiver, settings, registration and diagnostics controls.

The supplied invoke function runs controller work outside the GUI thread and
delivers callback(value, error=None) on the GUI thread. These pages neither open
a browser nor start a local HTTP server.
"""
from __future__ import annotations

import copy
import datetime as dt
import math
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import Qt, QSignalBlocker, QTimer, Signal
from PySide6.QtGui import QDesktopServices, QFontDatabase, QStandardItemModel
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from .config import DEFAULT, SERIAL_BAUD_RATES, validate
from .native_marine_settings import MarineSettings
from .platform_support import key_storage_description


INPUT_CHOICES = (
    ('usb', 'USB RTL-SDR · 1090 MHz'), ('beast-tcp', 'Beast TCP'),
    ('avr-tcp', 'AVR TCP'), ('sbs-tcp', 'SBS TCP · decoded reports'),
    ('sbs-serial', 'SBS serial · USB virtual COM'),
    ('beast-serial', 'Beast serial / COM'), ('avr-serial', 'AVR serial / COM'),
    ('radarcape-http', 'Radarcape HTTP snapshot · display only'),
    ('iq-file', 'Recorded I/Q file · local playback'),
)
GROUPS = {
    'receiver': ('receiver', 'device', 'host', 'input_port', 'serial_port',
                 'baudrate', 'iq_file', 'sample_rate'),
    'tuning': ('gain', 'bandwidth_khz', 'ppm', 'error_correction', 'agc', 'bias_tee',
               'dc_filter', 'phase_enhance', 'mode_ac', 'meteo', 'capture_mb'),
    'location': ('latitude', 'longitude', 'altitude_ft', 'range_nm'),
    'sharing': ('feed_enabled', 'mlat', 'mlat_without_gps'),
    'outputs': ('raw', 'raw_port', 'bs', 'bs_port', 'beast', 'beast_port', 'bind_interface'),
    'contributor': ('contributor_enabled', 'contributor_bind', 'contributor_port'),
    'operation': ('global_timeout', 'aircraft_ttl', 'logmode', 'autostart_receiver'),
}
LABELS = {
    'receiver': 'Input type', 'device': 'USB decoder index', 'host': 'Input host',
    'input_port': 'Input network port', 'serial_port': 'Windows COM port' if os.name == 'nt' else 'Serial device path',
    'baudrate': 'Serial baud rate', 'iq_file': 'Recorded .uc8 file',
    'sample_rate': 'Sample rate', 'gain': 'Tuner gain (dB)',
    'ppm': 'Frequency correction (PPM)', 'error_correction': 'Bit error correction',
    'agc': 'Digital automatic gain', 'bias_tee': 'Bias tee power',
    'bandwidth_khz': 'Tuner bandwidth (kHz)', 'mode_ac': 'Decode anonymous Mode A/C replies',
    'meteo': 'Try identifying Comm-B weather reports', 'capture_mb': 'Local message archive (MiB)',
    'dc_filter': 'DC filter', 'phase_enhance': 'Phase enhancement',
    'latitude': 'Latitude (decimal degrees)', 'longitude': 'Longitude (decimal degrees)',
    'altitude_ft': 'Antenna altitude AMSL (feet)', 'range_nm': 'Maximum position range (NM)',
    'feed_enabled': 'Upload live reception to Flightradar24',
    'mlat': 'Request MLAT with timestamped input',
    'mlat_without_gps': 'Allow MLAT without a GPS receiver',
    'raw': 'Enable RAW / AVR output', 'raw_port': 'RAW port',
    'bs': 'Enable BaseStation / SBS output', 'bs_port': 'SBS port',
    'beast': 'Enable Beast output', 'beast_port': 'Beast port',
    'bind_interface': 'Data stream access',
    'contributor_enabled': 'Share live Beast data with a feeder',
    'contributor_bind': 'Feeder connection access',
    'contributor_port': 'Feeder Beast port',
    'global_timeout': 'Reconnect after no frames (seconds)',
    'aircraft_ttl': 'Remove stale aircraft after (seconds)',
    'logmode': 'Diagnostic file logging', 'autostart_receiver': 'Start receiver when this app opens',
}
CHOICES = {
    'receiver': INPUT_CHOICES,
    'baudrate': tuple((value, str(value)) for value in SERIAL_BAUD_RATES),
    'sample_rate': ((2400000, '2.4 MHz'),) if os.name != 'nt' else ((2400000, '2.4 MHz'), (2000000, '2.0 MHz')),
    'error_correction': ((0, 'Off'), (1, '1 bit'), (2, 'Up to 2 bits')),
    'bind_interface': (('127.0.0.1', 'This PC only'), ('0.0.0.0', 'Local network · all interfaces')),
    'contributor_bind': (('127.0.0.1', 'This PC only'), ('0.0.0.0', 'Local network · all interfaces')),
    'logmode': ((0, 'No file log'), (1, 'On'), (2, 'On · default')),
}
INTEGER_LIMITS = {
    'input_port': (1, 65535), 'raw_port': (1024, 65535),
    'bs_port': (1024, 65535), 'beast_port': (1024, 65535), 'contributor_port': (1024, 65535),
    'ppm': (-1000, 1000), 'global_timeout': (0, 86400), 'aircraft_ttl': (10, 3600),
    'bandwidth_khz': (0, 3200), 'capture_mb': (0, 4096),
}
OPTIONAL_NUMBERS = frozenset(('latitude', 'longitude', 'altitude_ft'))
HINTS = {
    'device': '0 is the first compatible receiver; 1 is the second. Scanned native devices can be selected below.',
    'host': 'For Radarcape HTTP, enter the unit’s LAN address or its USB network gadget address.',
    'input_port': 'Radarcape HTTP uses port 80 by default. Its aircraft snapshot is display-only; sharing and raw output settings are preserved but paused for this input.',
    'gain': '−10 selects automatic gain. Manual gain is 0–60 dB.',
    'bandwidth_khz': '0 uses the driver default; otherwise choose 300–3200 kHz. Supported widths depend on the tuner.',
    'bias_tee': 'Supplies DC power to the antenna socket. Enable only for compatible powered equipment.',
    'capture_mb': '0 disables recording. Otherwise the oldest private message segments rotate out at this limit.',
    'meteo': 'Weather formats are inferred, not labelled by the aircraft. Ambiguous payloads stay unidentified.',
    'latitude': 'South is negative. Leave both coordinates blank for local reception without a reference position.',
    'longitude': 'West is negative.',
    'altitude_ft': 'Use the same antenna altitude during official registration.',
    'iq_file': 'Recorded playback stays local; uploading is disabled.',
    'global_timeout': '0 disables the inactivity timeout.',
}


class NativePages(QWidget):
    """Settings pages driven by the shared, asynchronous application controller."""

    notice = Signal(str, bool)
    settingsChanged = Signal(dict)
    apiSettingsRequested = Signal()
    airframesRequested = Signal()
    receiversRequested = Signal()
    apiDataRequested = Signal()

    def __init__(self, invoke, parent=None, *, bounds=None):
        super().__init__(parent)
        self.invoke = invoke
        self.config = copy.deepcopy(DEFAULT)
        self.key_storage = key_storage_description()
        self.has_key = False
        self.fields = {}
        self.pages: dict[str, QWidget] = {}
        self._rows = {}
        self._dirty = set()
        self._populating = False
        self._running = False
        self._signup_running = False
        self._signup_open = False
        self._signup_pending = False
        self._logs_pending = False
        self._busy_buttons = set()
        self._settings_requests = 0
        self._settings_generation = 0
        self._protected_buttons = []
        self._import_preview = None
        self._last_logs = None
        self._log_entries = []
        self._last_signup_text = None
        self._last_monitor = None
        self._current_sample = None
        self._baseline_rate = None
        self._planefinder_pending = False
        self._planefinder_dirty = False
        self._planefinder_config = {}
        self._planefinder_registering = False
        self._flarm_pending = False
        self._flarm_settings = {}
        self._flarm_dirty = False
        self._sample_rate = None
        self._gain_options = None
        self._closed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setTextFormat(Qt.TextFormat.PlainText)
        self.banner.setObjectName('settingsNotice')
        self.banner.hide()
        layout.addWidget(self.banner)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self._build_receiver()
        self._build_settings()
        self.providers = QTabWidget()
        self.providers.setAccessibleName('Data sharing by network')
        self.pages['providers'] = self.providers
        self.tabs.addTab(self.providers, 'Data sharing')
        self.aviation = QTabWidget()
        self.aviation.setAccessibleName('Aviation providers')
        self.providers.addTab(self.aviation, 'Aviation')
        self.marine = MarineSettings(invoke, bounds, None, self.providers)
        self.providers.addTab(self.marine, 'Marine')
        self._build_sharing()
        self._build_planefinder()
        self._build_networks()
        self._build_logs()
        self.tabs.currentChanged.connect(self._page_changed)
        self.aviation.currentChanged.connect(self._page_changed)
        self.providers.currentChanged.connect(self._page_changed)
        self.update_settings(DEFAULT)
        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self._poll_auxiliary)
        self._timer.start()

    def _page(self, name, title, *, provider=False):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(14)
        scroll.setWidget(body)
        self.pages[name] = scroll
        (self.aviation if provider else self.tabs).addTab(scroll, title)
        return layout

    def _build_networks(self):
        self.network_layouts = {}
        for name, title, setup in (
                ('flightaware', 'FlightAware', 'Install PiAware separately. Choose receiver type “other” and connect it to the host and port below.'),
                ('opensky', 'OpenSky Network', 'Install the OpenSky feeder separately and point its Beast input at the host and port below.')):
            page = self._page(name, title, provider=True)
            self.network_layouts[self.pages[name]] = page
            page.addWidget(self._help(title + ' · ' + setup + ' This is one shared output, not a separate account login.'))
            page.addWidget(self._button('Incoming API data…', lambda button: self.apiDataRequested.emit()))
        page = self._page('airframes', 'Airframes', provider=True)
        page.addWidget(self._help('Airframes · Manage your account key, lookups and sharing permissions together. Select which radio profiles may contribute in Radio sources.'))
        self.airframes_status = self._help('Open your account to check sharing permissions.')
        page.addWidget(self.airframes_status)
        page.addWidget(self._button('Airframes account and radio sources…', lambda button: self.airframesRequested.emit()))
        page.addStretch(1)

    @staticmethod
    def _help(text):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setObjectName('helpText')
        return label

    def _button(self, text, callback, *, protected=False):
        button = QPushButton(text)
        button.clicked.connect(lambda checked=False: callback(button))
        if protected:
            self._protected_buttons.append(button)
        return button

    @staticmethod
    def _buttons(*widgets):
        row = QHBoxLayout()
        has_editor = False
        for widget in widgets:
            expands = isinstance(widget, QLineEdit)
            has_editor = has_editor or expands
            row.addWidget(widget, 1 if expands else 0)
        if not has_editor:
            row.addStretch(1)
        return row

    def _field_group(self, title, group):
        box = QGroupBox(title)
        form = QFormLayout(box)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setVerticalSpacing(10)
        for key in GROUPS[group]:
            default = DEFAULT[key]
            control: QComboBox | QCheckBox | QSpinBox | QDoubleSpinBox | QLineEdit
            if key in CHOICES:
                control = QComboBox()
                for value, label in CHOICES[key]:
                    control.addItem(label, value)
                control.currentIndexChanged.connect(lambda index, field=key: self._edited(field))
            elif isinstance(default, bool):
                control = QCheckBox(LABELS[key])
                control.toggled.connect(lambda checked, field=key: self._edited(field))
            elif key in INTEGER_LIMITS:
                control = QSpinBox()
                control.setRange(*INTEGER_LIMITS[key])
                control.setGroupSeparatorShown(False)
                control.valueChanged.connect(lambda value, field=key: self._edited(field))
            elif key in ('gain', 'range_nm'):
                control = QDoubleSpinBox()
                control.setRange(*((-10, 60) if key == 'gain' else (1, 21600)))
                control.setDecimals(1)
                control.setSingleStep(0.1 if key == 'gain' else 1)
                control.valueChanged.connect(lambda value, field=key: self._edited(field))
            else:
                control = QLineEdit()
                control.setMaxLength(1024)
                if key in OPTIONAL_NUMBERS:
                    control.setPlaceholderText('Optional')
                control.textEdited.connect(lambda value, field=key: self._edited(field))
            control.setObjectName('setting_' + key)
            control.setAccessibleName(LABELS[key])
            self.fields[key] = control
            wrapper = QWidget()
            column = QVBoxLayout(wrapper)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(4)
            if key == 'iq_file':
                browse = self._button('Browse…', lambda button: self._choose_recording())
                column.addLayout(self._buttons(control, browse))
            else:
                column.addWidget(control)
            if key == 'gain':
                self.gain_steps = QComboBox()
                self.gain_steps.setAccessibleName('Reported tuner gain steps')
                self.gain_steps.setToolTip('Reported by the last receiver at this USB index. Selecting a step edits the form; it does not retune a running radio.')
                self.gain_steps.activated.connect(self._select_gain_step)
                column.addWidget(self.gain_steps)
                self.gain_steps.hide()
            if key in HINTS:
                column.addWidget(self._help(HINTS[key]))
            if isinstance(default, bool):
                form.addRow(wrapper)
            else:
                form.addRow(LABELS[key], wrapper)
            self._rows[key] = (form, wrapper)
        return box

    def _build_receiver(self):
        page = self._page('receiver', 'Receiver')
        self.receiver_state = self._help('Receiver stopped')
        page.addWidget(self.receiver_state)
        self.start_button = self._button('Start receiver', lambda b: self._request('/api/start', {}, button=b))
        self.stop_button = self._button('Stop receiver', lambda b: self._request('/api/stop', {}, button=b))
        page.addLayout(self._buttons(self.start_button, self.stop_button))
        comparison = QGroupBox('Reception quality · last 60 seconds')
        layout = QVBoxLayout(comparison)
        self.quality_summary = self._help('No receiver sample yet.')
        self.baseline_button = self._button('Keep this minute as baseline', lambda _: self._keep_sample())
        self.baseline_button.setEnabled(False)
        self.baseline_summary = self._help('Keep a baseline, change one setting, then compare another full minute under similar traffic.')
        self.diagnostics_summary = self._help('')
        self.diagnostics_summary.hide()
        self.capture_summary = self._help('')
        self.mode_ac_note = self._help('Anonymous Mode A/C replies (last 60 s · no ICAO24 address; squawk and Gillham pressure altitude are alternative interpretations, not tracked aircraft):')
        self.mode_ac_note.hide()
        self.mode_ac_table = QTableWidget(0, 6)
        self.mode_ac_table.setHorizontalHeaderLabels(['Time', 'Raw hex', 'Possible Mode A', 'SPI', 'Possible Mode C ft', 'Level dBFS'])
        self.mode_ac_table.setAccessibleName('Anonymous Mode A/C replies')
        self.mode_ac_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.mode_ac_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.mode_ac_table.verticalHeader().setVisible(False)
        self.mode_ac_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.mode_ac_table.horizontalHeader().setStretchLastSection(True)
        self.mode_ac_table.setMaximumHeight(160)
        self.mode_ac_table.hide()
        for widget in (self.quality_summary, self.diagnostics_summary, self.baseline_button,
                       self.baseline_summary, self.capture_summary, self.mode_ac_note, self.mode_ac_table):
            layout.addWidget(widget)
        page.addWidget(comparison)
        page.addWidget(self._field_group('Input', 'receiver'))
        self.input_mode_note = self._help('')
        page.addWidget(self.input_mode_note)
        devices = QGroupBox('USB receivers')
        layout = QVBoxLayout(devices)
        self.scan_button = self._button('Scan USB receivers', self._scan)
        self.use_device_button = self._button('Use selected decoder index', lambda b: self._use_device())
        self.use_device_button.setEnabled(False)
        layout.addLayout(self._buttons(self.scan_button, self.use_device_button))
        self.device_list = QListWidget()
        self.device_list.setAccessibleName('Scanned USB receivers')
        self.device_list.setMinimumHeight(90)
        self.device_list.setMaximumHeight(180)
        self.device_list.itemSelectionChanged.connect(self._device_selection)
        self.device_list.itemDoubleClicked.connect(lambda _item: self._use_device())
        layout.addWidget(self.device_list)
        self.device_note = self._help('Connect the receiver and scan to list available USB devices.')
        layout.addWidget(self.device_note)
        page.addWidget(devices)
        additional = QGroupBox('Additional USB receivers · air, land and sea')
        controls = QVBoxLayout(additional)
        controls.addWidget(self._help('Assign up to eight additional sources independently. Choose a free USB radio for each decoder, or connect a USB serial or network receiver. No Airframes account or sharing is required.'))
        controls.addWidget(self._button('Manage receivers and decoders…', lambda button: self.receiversRequested.emit()))
        controls.addWidget(self._button('Optional FLARM settings…', lambda button: self.set_page('flarm')))
        page.addWidget(additional)
        page.addWidget(self._field_group('Tuning', 'tuning'))
        page.addWidget(self._field_group('Antenna location', 'location'))
        page.addWidget(self._button('Save receiver settings',
            lambda b: self._save(('receiver', 'tuning', 'location'), b), protected=True))
        page.addWidget(self._help('Stop the receiver before saving changes. Start it again to apply the saved settings.'))
        page.addStretch(1)
        self._build_flarm_receiver(self._page('flarm', 'FLARM'))

    def _build_flarm_receiver(self, page):
        receiver = QGroupBox('Optional FLARM decoder')
        layout = QVBoxLayout(receiver)
        layout.addWidget(self._help(
            'Use an available tuner for FLARM only if needed. For other protocols, choose Manage receivers and decoders on the Receiver tab. '
            'Australia plan: frequency hopping across FLARM channel centres from 917.0 to 926.2 MHz. '
            'Only supported FLARM frame versions are decoded; aircraft visibility depends on local reception and coverage.'
        ))
        form = QFormLayout()
        self.flarm_device = QComboBox()
        self.flarm_device.setAccessibleName('FLARM USB tuner')
        self.flarm_device.setObjectName('flarm_device_serial')
        self.flarm_device.currentIndexChanged.connect(self._flarm_selection_changed)
        form.addRow('Available USB tuner', self.flarm_device)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.flarm_scan_button = self._button('Find USB tuners', self._scan_flarm_devices)
        self.flarm_save_button = self._button('Save FLARM settings', self._save_flarm_settings)
        actions.addWidget(self.flarm_scan_button)
        actions.addWidget(self.flarm_save_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.flarm_enabled = QCheckBox('Receive and show nearby FLARM aircraft')
        self.flarm_enabled.setAccessibleName('Enable secondary FLARM reception')
        self.flarm_enabled.setObjectName('flarm_enabled')
        self.flarm_enabled.toggled.connect(self._flarm_selection_changed)
        layout.addWidget(self.flarm_enabled)
        self.flarm_device_note = self._help('Find USB tuners to choose a free radio. The saved selection uses its stable USB device key, not its position in the list.')
        self.flarm_device_note.setAccessibleName('Secondary FLARM tuner selection status')
        layout.addWidget(self.flarm_device_note)
        self.flarm_status = self._help('Checking secondary FLARM receiver…')
        self.flarm_status.setAccessibleName('Secondary FLARM receiver status')
        layout.addWidget(self.flarm_status)
        page.addWidget(receiver)

    def _flarm_selection_changed(self, *_):
        self._flarm_dirty = True
        self._sync_flarm_buttons()

    def _sync_flarm_buttons(self):
        if not hasattr(self, 'flarm_save_button'):
            return
        serial = self.flarm_device.currentData()
        supported = self._flarm_settings.get('supported') is True
        scan_allowed = self._flarm_settings.get('scan_allowed') is not False
        self.flarm_save_button.setEnabled(
            not self._flarm_pending and serial is not None
            and (supported or self.flarm_enabled.isChecked())
            and self.flarm_save_button not in self._busy_buttons
        )
        self.flarm_enabled.setEnabled(supported or self.flarm_enabled.isChecked())
        self.flarm_scan_button.setEnabled(
            not self._flarm_pending and supported and scan_allowed
            and self.flarm_scan_button not in self._busy_buttons
        )

    def _primary_usb_index(self):
        if self.fields['receiver'].currentData() != 'usb':
            return None
        try:
            return str(int(self.fields['device'].text().strip()))
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _flarm_device_serial(device):
        serial = str(device.get('serial') or '').strip()
        if serial:
            return serial
        match = re.search(r'(?:^|\b)Serial:\s*(.+)$', str(device.get('InstanceId') or ''), re.I)
        return (match.group(1).strip() if match else '') or None

    @staticmethod
    def _flarm_device_key(device):
        return str(device.get('device_key') or '').strip()

    def _scan_flarm_devices(self, button):
        if self._flarm_settings.get('supported') is not True:
            self._notify(self._flarm_settings.get('support_message') or 'Secondary FLARM reception is unavailable on this platform.', True)
            return
        if self._flarm_settings.get('scan_allowed') is False:
            self._notify(self._flarm_settings.get('support_message') or 'Scanning is unavailable while the primary USB receiver is running.', True)
            return
        self.flarm_device_note.setText('Scanning for a second USB tuner…')

        def received(value):
            current_key = str(self._flarm_settings.get('device_key') or '')
            current_serial = str(self._flarm_settings.get('device_serial') or '')
            current = current_key or current_serial
            primary = self._primary_usb_index()
            selected_before = self.flarm_device.currentData()
            if selected_before is None:
                selected_before = current
            with QSignalBlocker(self.flarm_device):
                self.flarm_device.clear()
                available = 0
                seen_identities = set()
                resolved_current = None
                for device in value.get('devices') or []:
                    index = device.get('index')
                    serial = self._flarm_device_serial(device)
                    device_key = self._flarm_device_key(device)
                    identity = device_key or serial or ''
                    if not identity or (index is not None and str(index) == primary) or identity in seen_identities:
                        continue
                    seen_identities.add(identity)
                    label = device.get('FriendlyName') or device.get('Status') or 'USB receiver'
                    detail = f'serial {serial}' if serial else 'serial unavailable · stable USB key'
                    self.flarm_device.addItem(f'{label} · {detail}', identity)
                    item = self.flarm_device.count() - 1
                    self.flarm_device.setItemData(item, str(index or ''), Qt.ItemDataRole.UserRole + 1)
                    self.flarm_device.setItemData(item, serial or '', Qt.ItemDataRole.UserRole + 2)
                    self.flarm_device.setItemData(item, device_key, Qt.ItemDataRole.UserRole + 3)
                    if identity == current or (not current_key and serial == current_serial and serial):
                        resolved_current = identity
                    available += 1
                if current and resolved_current is None and self.flarm_device.findData(current) < 0:
                    self.flarm_device.addItem(f'Saved tuner {current} (scan to verify)', current)
                    item = self.flarm_device.count() - 1
                    self.flarm_device.setItemData(item, str(self._flarm_settings.get('device_index') or ''), Qt.ItemDataRole.UserRole + 1)
                    self.flarm_device.setItemData(item, current_serial, Qt.ItemDataRole.UserRole + 2)
                    self.flarm_device.setItemData(item, current_key, Qt.ItemDataRole.UserRole + 3)
                selected = self.flarm_device.findData(str(resolved_current or selected_before))
                if selected >= 0:
                    self.flarm_device.setCurrentIndex(selected)
            if value.get('supported') is False or value.get('scan_allowed') is False:
                note = value.get('support_message') or value.get('error') or 'Secondary tuner scanning is unavailable right now.'
            elif value.get('error'):
                note = value['error']
            elif available:
                note = 'Choose a tuner different from the main USB receiver, then save.'
            else:
                note = 'No second tuner with a stable device identity was found. Connect a supported USB receiver and scan again.'
            self.flarm_device_note.setText(str(note))
            self._sync_flarm_buttons()

        self._request('/api/flarm/devices', callback=received, button=button)

    def _save_flarm_settings(self, button):
        identity = self.flarm_device.currentData()
        if identity is None:
            self._notify('Scan for a second USB tuner before saving FLARM settings.', True)
            return
        identity = str(identity)
        serial = self.flarm_device.currentData(Qt.ItemDataRole.UserRole + 2)
        device_key = self.flarm_device.currentData(Qt.ItemDataRole.UserRole + 3)
        if serial is None:
            serial = identity if not self._flarm_settings.get('device_key') else ''
        if device_key is None:
            device_key = identity if identity.startswith('rtl:') else self._flarm_settings.get('device_key', '')
        index = self.flarm_device.currentData(Qt.ItemDataRole.UserRole + 1)
        if index is None or str(index) == '':
            index = self._flarm_settings.get('device_index')
        if self.flarm_enabled.isChecked() and (index is None or str(index) == '' or (not device_key and not serial)):
            self._notify('Scan and select a currently detected second tuner before enabling FLARM reception.', True)
            return
        self._flarm_pending = True
        self._sync_flarm_buttons()

        def saved(value):
            self._flarm_pending = False
            self._flarm_dirty = False
            self._flarm_settings = copy.deepcopy(value or {})
            self._update_flarm_settings(self._flarm_settings)
            self._notify('Secondary FLARM receiver settings saved.')
            self._sync_flarm_buttons()

        try:
            self._request('/api/flarm', {
                'enabled': self.flarm_enabled.isChecked(),
                'device_key': str(device_key or ''),
                'device_serial': str(serial or ''),
                'device_index': index,
            }, saved, button)
        except Exception as error:
            self._flarm_pending = False
            self._sync_flarm_buttons()
            self._notify(str(error), True)

    def _refresh_flarm(self):
        if self._flarm_pending:
            return

        def received(value):
            self._flarm_settings = copy.deepcopy(value or {})
            self._update_flarm_settings(self._flarm_settings)

        self._request('/api/flarm', callback=received)

    def _update_flarm_settings(self, value):
        if not isinstance(value, dict):
            return
        if not self._flarm_dirty:
            with QSignalBlocker(self.flarm_enabled), QSignalBlocker(self.flarm_device):
                self.flarm_enabled.setChecked(bool(value.get('enabled')))
                identity = str(value.get('device_key') or value.get('device_serial') or '')
                if identity:
                    found = self.flarm_device.findData(identity)
                    if found < 0:
                        label = f'Saved tuner {identity} (scan to verify)'
                        self.flarm_device.addItem(label, identity)
                        found = self.flarm_device.findData(identity)
                        if value.get('device_index') is not None:
                            self.flarm_device.setItemData(found, str(value.get('device_index')), Qt.ItemDataRole.UserRole + 1)
                        self.flarm_device.setItemData(found, str(value.get('device_serial') or ''), Qt.ItemDataRole.UserRole + 2)
                        self.flarm_device.setItemData(found, str(value.get('device_key') or ''), Qt.ItemDataRole.UserRole + 3)
                    self.flarm_device.setCurrentIndex(found)
        region = value.get('region') or 'Australia'
        band = value.get('frequency_band_mhz')
        self.flarm_device_note.setText(
            f'{region} FLARM channel centres · {band[0]:g}–{band[1]:g} MHz. Select a second USB tuner.'
            if isinstance(band, (list, tuple)) and len(band) == 2
            else f'{region} FLARM band. Select a second USB tuner.'
        )
        state = value.get('support_message') or value.get('message') or value.get('state') or 'FLARM reception is off.'
        try:
            frames = max(0, int(value.get('frames', 0)))
        except (TypeError, ValueError):
            frames = 0
        try:
            count = max(0, int(value.get('tracks_count', 0)))
        except (TypeError, ValueError):
            count = 0
        self.flarm_status.setText(
            f'{state}\n{frames} messages received · {count} nearby aircraft'
        )
        self._sync_flarm_buttons()

    def _build_planefinder(self):
        page = self._page('planefinder', 'Plane Finder', provider=True)
        page.addWidget(self._button('Incoming API data…', lambda button: self.apiDataRequested.emit()))
        page.addWidget(self._help(
            'Share observations from your receiver with Plane Finder and show aircraft details returned for traffic you receive.'
        ))

        receiver = QGroupBox('Receiver connection')
        layout = QVBoxLayout(receiver)
        layout.addWidget(self._help(
            'Plane Finder uses a receiver share code. Create one through Plane Finder, or enter a code you already have. The app does not ask for your website password.'
        ))
        self.planefinder_signup_button = self._button(
            'Open Plane Finder feeder guide', lambda _: QDesktopServices.openUrl(
                QUrl('https://planefinder.net/coverage/client'))
        )
        layout.addWidget(self.planefinder_signup_button)
        self.planefinder_account_button = self._button(
            'Open Plane Finder receiver dashboard', lambda _: QDesktopServices.openUrl(
                QUrl('https://planefinder.net/account/receivers'))
        )
        layout.addWidget(self.planefinder_account_button)
        self.planefinder_location = self._help('Receiver location has not been loaded.')
        layout.addWidget(self.planefinder_location)
        self.planefinder_email_label = QLabel('Plane Finder account email')
        self.planefinder_email = QLineEdit()
        self.planefinder_email.setAccessibleName('Plane Finder account email for receiver share code')
        self.planefinder_email.setPlaceholderText('Email address')
        self.planefinder_email.setMaxLength(254)
        self.planefinder_email.setObjectName('planefinder_registration_email')
        self.planefinder_email_label.setBuddy(self.planefinder_email)
        layout.addWidget(self.planefinder_email_label)
        layout.addWidget(self.planefinder_email)
        self.planefinder_register = self._button(
            'Create receiver share code', self._register_planefinder, protected=True)
        layout.addWidget(self.planefinder_register)
        layout.addWidget(self._help(
            'Your email and saved receiver coordinates are sent to Plane Finder over HTTPS to create a code. The code is stored securely. Sharing stays off until you enable it below. Open your receiver dashboard to link the code to your account.'
        ))
        self.planefinder_copy_code = self._button(
            'Copy share code', self._copy_planefinder_code)
        self.planefinder_copy_code.hide()
        layout.addWidget(self.planefinder_copy_code)
        self.planefinder_registration_status = self._help('')
        self.planefinder_registration_status.setAccessibleName('Plane Finder share code creation status')
        layout.addWidget(self.planefinder_registration_status)
        self.planefinder_request_support = self._button(
            'Prepare a support email instead…', self._register_planefinder_support, protected=True)
        layout.addWidget(self.planefinder_request_support)
        layout.addWidget(self._help(
            'Use this if code creation is unavailable. Review the support email before sending it.'
        ))
        self.planefinder_registration_fallback = QPlainTextEdit()
        self.planefinder_registration_fallback.setAccessibleName('Plane Finder share code request email text')
        self.planefinder_registration_fallback.setReadOnly(True)
        self.planefinder_registration_fallback.setMaximumHeight(180)
        self.planefinder_registration_fallback.hide()
        layout.addWidget(self.planefinder_registration_fallback)
        self.planefinder_copy_request = self._button(
            'Copy email draft', self._copy_planefinder_request)
        self.planefinder_copy_request.hide()
        layout.addWidget(self.planefinder_copy_request)
        self.planefinder_code = QLineEdit()
        self.planefinder_code.setEchoMode(QLineEdit.EchoMode.Password)
        self.planefinder_code.setMaxLength(256)
        self.planefinder_code.setAccessibleName('Plane Finder receiver share code')
        self.planefinder_code.setPlaceholderText('Paste a receiver share code')
        self.planefinder_code.setObjectName('planefinder_share_code')
        code_label = QLabel('Receiver share code')
        code_label.setBuddy(self.planefinder_code)
        layout.addWidget(code_label)
        self.planefinder_code.textEdited.connect(self._planefinder_code_edited)
        layout.addWidget(self.planefinder_code)
        self.planefinder_code_status = self._help('Checking for a saved receiver code…')
        self.planefinder_code_status.setAccessibleName('Saved Plane Finder receiver code status')
        layout.addWidget(self.planefinder_code_status)
        self.planefinder_save_code = self._button('Save receiver code',
            lambda button: self._save_planefinder(button, code_only=True))
        self.planefinder_code.returnPressed.connect(self.planefinder_save_code.click)
        layout.addWidget(self.planefinder_save_code)
        page.addWidget(receiver)

        sharing = QGroupBox('Sharing options')
        layout = QVBoxLayout(sharing)
        self.planefinder_enabled = QCheckBox('Share live receiver observations with Plane Finder')
        self.planefinder_enabled.setObjectName('planefinder_enabled')
        self.planefinder_enabled.toggled.connect(lambda _: self._mark_planefinder_dirty())
        layout.addWidget(self.planefinder_enabled)
        self.planefinder_metadata = QCheckBox('Show Plane Finder aircraft details for received aircraft')
        self.planefinder_metadata.setObjectName('planefinder_receive_metadata')
        self.planefinder_metadata.toggled.connect(lambda _: self._mark_planefinder_dirty())
        layout.addWidget(self.planefinder_metadata)
        layout.addWidget(self._help(
            'Sharing sends your antenna location and live receiver observations to Plane Finder. '
            'When you select an aircraft with a matching registration, the app uses that registration '
            'to find and display credited photos from Wikimedia Commons. Check your Plane Finder '
            'receiver dashboard to confirm station credit.'
        ))
        self.planefinder_save = self._button('Save Plane Finder settings', self._save_planefinder, protected=True)
        self.planefinder_disconnect = self._button(
            'Disconnect and remove share code', self._disconnect_planefinder, protected=True)
        layout.addLayout(self._buttons(self.planefinder_save, self.planefinder_disconnect))
        page.addWidget(sharing)

        status = QGroupBox('Connection status')
        layout = QVBoxLayout(status)
        self.planefinder_status = self._help('Checking Plane Finder status…')
        layout.addWidget(self.planefinder_status)
        page.addWidget(status)
        page.addStretch(1)
        self._refresh_planefinder()

    def _build_settings(self):
        page = self._page('settings', 'Data && settings')
        page.addWidget(self._field_group('Data outputs', 'outputs'))
        page.addWidget(self._button('FlightAware and OpenSky feeder output…', lambda button: self.set_page('flightaware')))
        settings_page = page
        self.feeder_controls = QWidget(self)
        self.feeder_controls.hide()
        page = QVBoxLayout(self.feeder_controls)
        page.setContentsMargins(0, 0, 0, 0)
        page.addWidget(self._field_group('FlightAware and OpenSky Network feeders', 'contributor'))
        self.contributor_help = self._help(
            'FlightAware PiAware and the OpenSky Network feeder can both read this live Beast output. '
            'Use 127.0.0.1 for a client sharing this PC’s network environment. For another computer, choose LAN access and use this PC’s LAN IP address. '
            'In PiAware, set receiver type to “other” and enter the receiver host and port. Configure the OpenSky Network feeder with the same address and port. '
            'Check the provider accounts to confirm that each station is receiving credit. '
            'Flightradar24 asks T-feed operators sharing with another network to turn off both Flightradar24 MLAT options. '
            'Live USB, Beast and timestamped AVR input can be shared. Recorded playback, decoded SBS and plain AVR messages are excluded.'
        )
        page.addWidget(self.contributor_help)
        self.contributor_links = QHBoxLayout()
        for title, url in (
            ('PiAware receiver configuration', 'https://www.flightaware.com/adsb/piaware/advanced_configuration'),
            ('OpenSky Network feeder setup', 'https://opensky-network.org/feed/debian'),
        ):
            button = QPushButton(title)
            button.clicked.connect(lambda _checked=False, target=url: QDesktopServices.openUrl(QUrl(target)))
            self.contributor_links.addWidget(button)
        self.contributor_links.addStretch(1)
        page.addLayout(self.contributor_links)
        self.contributor_status = self._help('Feeder output is off.')
        self.contributor_status.setAccessibleName('FlightAware and OpenSky feeder output status')
        page.addWidget(self.contributor_status)
        page.addWidget(self._button('Save shared feeder output', lambda button: self._save(('contributor',), button), protected=True))
        page.addStretch(1)
        page = settings_page
        page.addWidget(self._field_group('Operation', 'operation'))
        page.addWidget(self._button('Save data and operation settings',
            lambda b: self._save(('outputs', 'operation'), b), protected=True))
        box = QGroupBox('Import an existing fr24feed.ini')
        layout = QVBoxLayout(box)
        layout.addWidget(self._help('Choose or paste an INI file, review the preview, then apply it. An imported sharing key is stored using Windows encryption.'))
        layout.addWidget(self._button('Choose INI file…', lambda b: self._choose_ini()))
        self.ini_text = QPlainTextEdit()
        self.ini_text.setAccessibleName('INI configuration input')
        self.ini_text.setPlaceholderText('Paste fr24feed.ini contents here')
        self.ini_text.setMinimumHeight(130)
        self.ini_text.setMaximumHeight(230)
        self.ini_text.textChanged.connect(self._invalidate_import)
        layout.addWidget(self.ini_text)
        self.preview_button = self._button('Preview import', self._preview_import)
        self.apply_button = self._button('Apply imported settings', self._apply_import, protected=True)
        layout.addLayout(self._buttons(self.preview_button, self.apply_button))
        self.import_result = QPlainTextEdit()
        self.import_result.setAccessibleName('INI import preview summary')
        self.import_result.setReadOnly(True)
        self.import_result.setMaximumHeight(140)
        self.import_result.hide()
        layout.addWidget(self.import_result)
        page.addWidget(box)
        page.addWidget(self._button('Export settings to INI…', lambda b: self._export('/api/export',
            'Export settings', 'fr24feed.ini', 'INI files (*.ini);;All files (*)', b)))
        page.addWidget(self._help('Exported settings omit the stored sharing key.'))
        page.addStretch(1)

    def _build_sharing(self):
        page = self._page('sharing', 'Flightradar24', provider=True)
        page.addWidget(self._help('Incoming API data and outgoing receiver sharing are independent. An API token is not a sharing key.'))
        page.addWidget(self._button('Flightradar24 API settings…', lambda button: self.apiSettingsRequested.emit()))
        pi24 = QGroupBox('FR24 feeder and USB input')
        pi24_layout = QVBoxLayout(pi24)
        pi24_layout.addWidget(self._help(
            'With a USB input the Windows decoder controls the physical RTL-SDR. The official uploader reads its timestamped stream. A Pi24 profile is separate from that active connection.'
        ))
        self.feed_mode = QComboBox()
        self.feed_mode.setObjectName('feed_mode')
        self.feed_mode.setAccessibleName('Feeder input mode')
        self.feed_mode.addItem('Use the app’s receiver stream (relay)', 'relay')
        self.feed_mode.addItem('Direct DVB-T USB (unavailable in this Windows runtime)', 'direct-usb')
        feed_choices = self.feed_mode.model()
        if isinstance(feed_choices, QStandardItemModel) and (direct := feed_choices.item(1)) is not None:
            direct.setEnabled(False)
        self.feed_mode.currentIndexChanged.connect(self._feed_mode_changed)
        pi24_layout.addWidget(self.feed_mode)
        self.pi24_state = self._help('Configuration applies when you next start the receiver.')
        self.pi24_state.setWordWrap(True)
        pi24_layout.addWidget(self.pi24_state)
        pi24_form_box = QWidget()
        self.pi24_form = QFormLayout(pi24_form_box)
        self.pi24_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.pi24_form.setVerticalSpacing(8)
        self.pi24_fields: dict[str, QCheckBox | QComboBox | QLineEdit] = {}
        self.pi24_outputs: dict[str, QCheckBox] = {}
        for key, label in (('bs', 'BaseStation / SBS output'), ('raw', 'RAW output'), ('mpx', 'MPX output')):
            control = QCheckBox(label)
            control.setObjectName('pi24_' + key)
            control.toggled.connect(lambda checked: self._edited('pi24'))
            self.pi24_fields[key] = control
            self.pi24_outputs[key] = control
            self.pi24_form.addRow(control)
        self.pi24_logmode = QComboBox()
        self.pi24_logmode.setObjectName('pi24_logmode')
        self.pi24_logmode.setAccessibleName('Pi24 feeder log retention')
        for value, label in ((0, 'Off'), (1, '48 hours'), (2, '72 hours')):
            self.pi24_logmode.addItem(label, value)
        self.pi24_logmode.currentIndexChanged.connect(lambda _: self._edited('pi24'))
        self.pi24_fields['logmode'] = self.pi24_logmode
        self.pi24_form.addRow('Feeder log retention', self.pi24_logmode)
        self.pi24_path = QLineEdit()
        self.pi24_path.setObjectName('pi24_path')
        self.pi24_path.setAccessibleName('Pi24 decoder path')
        self.pi24_path.setMaxLength(512)
        self.pi24_path.setToolTip('Saved as a Pi24 profile value. It is not applied by the Windows relay.')
        self.pi24_path.textEdited.connect(lambda _: self._edited('pi24'))
        self.pi24_fields['path'] = self.pi24_path
        self.pi24_form.addRow('FR24 decoder path', self.pi24_path)
        self.pi24_procargs = QLineEdit()
        self.pi24_procargs.setObjectName('pi24_procargs')
        self.pi24_procargs.setAccessibleName('Pi24 decoder options')
        self.pi24_procargs.setMaxLength(128)
        self.pi24_procargs.setPlaceholderText('--gain -10 --net')
        self.pi24_procargs.setToolTip('Saved as a Pi24 profile value. It is not applied by the Windows relay.')
        self.pi24_procargs.textEdited.connect(lambda _: self._edited('pi24'))
        self.pi24_fields['procargs'] = self.pi24_procargs
        self.pi24_form.addRow('Decoder options', self.pi24_procargs)
        self.pi24_gain_button = self._button(
            'Use Pi24 gain in Receiver settings', lambda _: self._apply_pi24_gain())
        self.pi24_gain_button.setObjectName('pi24_use_gain')
        self.pi24_form.addRow(self.pi24_gain_button)
        self.pi24_apply_windows_button = self._button(
            'Apply supported Pi24 settings to Windows receiver',
            lambda _: self._apply_pi24_windows_settings())
        self.pi24_apply_windows_button.setObjectName('pi24_apply_windows_settings')
        self.pi24_form.addRow(self.pi24_apply_windows_button)
        pi24_layout.addWidget(self._help(
            'Copying changes the Windows controls, not the running receiver. Save gain on the Receiver page; save RAW/SBS and local logging under Data & settings. The app does not run the Pi command line or apply its MPX, window mode or log retention.'
        ))
        self.pi24_windowmode = QComboBox()
        self.pi24_windowmode.setObjectName('pi24_windowmode')
        self.pi24_windowmode.setAccessibleName('Pi24 feeder window mode')
        for mode in (0, 1, 2):
            self.pi24_windowmode.addItem(str(mode), mode)
        self.pi24_windowmode.currentIndexChanged.connect(lambda _: self._edited('pi24'))
        self.pi24_fields['windowmode'] = self.pi24_windowmode
        self.pi24_form.addRow('Feeder window mode', self.pi24_windowmode)
        pi24_layout.addWidget(pi24_form_box)
        self.pi24_save_button = self._button('Save Pi24 profile and MLAT settings', self._save_pi24, protected=True)
        pi24_layout.addWidget(self.pi24_save_button)
        self.pi24_export_button = self._button('Export saved Pi24 profile…', lambda b: self._export(
            '/api/export/pi24', 'Export saved Pi24 profile', 'fr24feed.ini', 'INI files (*.ini);;All files (*)', b))
        pi24_layout.addWidget(self.pi24_export_button)
        pi24_layout.addWidget(self._help('Exports saved Pi24 template values without your sharing key. Add the key securely on the target feeder before using the file.'))
        page.addWidget(pi24)
        page.addWidget(self._field_group('Sharing', 'sharing'))
        page.addWidget(self._button('Save sharing settings', lambda b: self._save(('sharing',), b), protected=True))
        key_box = QGroupBox('Sharing key')
        layout = QVBoxLayout(key_box)
        self.key_status = self._help('No sharing key is stored yet.')
        layout.addWidget(self.key_status)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setMaxLength(256)
        self.key_edit.setPlaceholderText('Paste a sharing key to store it securely')
        self.key_edit.setAccessibleName('Flightradar24 sharing key')
        self.key_edit.setObjectName('sharing_key')
        layout.addWidget(self.key_edit)
        self.key_save_button = self._button('Store sharing key', self._save_key, protected=True)
        self.key_clear_button = self._button('Remove stored key', self._clear_key, protected=True)
        layout.addLayout(self._buttons(self.key_save_button, self.key_clear_button))
        page.addWidget(key_box)
        signup = QGroupBox('Official receiver registration')
        layout = QVBoxLayout(signup)
        layout.addWidget(self._help('The official feeder wizard runs inside this window. Answer its prompts below. Stop the receiver before starting registration.'))
        self.register_button = self._button('Start official registration', self._start_signup, protected=True)
        self.cancel_signup_button = self._button('Cancel registration', self._stop_signup)
        self.cancel_signup_button.setEnabled(False)
        layout.addLayout(self._buttons(self.register_button, self.cancel_signup_button))
        self.signup_text = QPlainTextEdit()
        self.signup_text.setAccessibleName('Official registration wizard output')
        self.signup_text.setReadOnly(True)
        self.signup_text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.signup_text.setMinimumHeight(180)
        self.signup_text.setPlaceholderText('Official registration prompts appear here.')
        layout.addWidget(self.signup_text)
        self.signup_answer = QLineEdit()
        self.signup_answer.setAccessibleName('Official registration prompt answer')
        self.signup_answer.setMaxLength(1024)
        self.signup_answer.setPlaceholderText('Answer the current prompt')
        self.signup_answer.returnPressed.connect(self._answer_signup)
        self.answer_button = self._button('Send answer', lambda b: self._answer_signup())
        self.signup_answer.setEnabled(False)
        self.answer_button.setEnabled(False)
        layout.addLayout(self._buttons(self.signup_answer, self.answer_button))
        page.addWidget(signup)
        mlat_diagnostics = QGroupBox('MLAT status')
        mlat_layout = QVBoxLayout(mlat_diagnostics)
        self.mlat_diagnostics = self._help('Waiting for the live feeder status.')
        self.mlat_diagnostics.setAccessibleName('Flightradar24 multilateration status')
        mlat_layout.addWidget(self.mlat_diagnostics)
        mlat_layout.addWidget(self._help(
            'The saved checkbox requests MLAT. The separate live feeder report shows whether Flightradar24 permits it. A request setting by itself does not confirm participation.'
        ))
        page.addWidget(mlat_diagnostics)
        monitor = QGroupBox('Feeder status')
        layout = QVBoxLayout(monitor)
        self.feeder_summary = self._help('Feeder stopped')
        layout.addWidget(self.feeder_summary)
        self.monitor_text = QPlainTextEdit()
        self.monitor_text.setAccessibleName('Feeder monitor output')
        self.monitor_text.setReadOnly(True)
        self.monitor_text.setMinimumHeight(140)
        self.monitor_text.setMaximumHeight(280)
        layout.addWidget(self.monitor_text)
        page.addWidget(monitor)
        page.addStretch(1)

    def _build_logs(self):
        page = self._page('logs', 'Logs && diagnostics')
        self.follow_logs = QCheckBox('Follow new log entries')
        self.follow_logs.setChecked(True)
        self.log_source_filter = QComboBox()
        self.log_source_filter.setAccessibleName('Filter logs by source')
        for value, label in (('', 'All sources'), ('app', 'App'), ('decoder', 'Decoder'), ('feeder', 'Feeder'), ('fr24feed', 'fr24feed')):
            self.log_source_filter.addItem(label, value)
        self.log_source_filter.currentIndexChanged.connect(self._render_logs)
        self.log_search = QLineEdit()
        self.log_search.setAccessibleName('Search log messages')
        self.log_search.setPlaceholderText('Filter logs…')
        self.log_search.setClearButtonEnabled(True)
        self.log_search.textChanged.connect(self._render_logs)
        self.log_refresh_button = self._button('Refresh logs', lambda b: self.refresh_logs(b))
        self.copy_logs_button = self._button('Copy visible logs', lambda _b: self._copy_logs())
        page.addLayout(self._buttons(self.follow_logs, self.log_source_filter, self.log_search, self.log_refresh_button, self.copy_logs_button))
        self.log_output = QPlainTextEdit()
        self.log_output.setAccessibleName('Diagnostic log entries')
        self.log_output.setReadOnly(True)
        self.log_output.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.log_output.setMinimumHeight(360)
        page.addWidget(self.log_output, 1)
        page.addWidget(self._button('Save diagnostic archive…', lambda b: self._export('/api/diagnostics',
            'Save diagnostic archive', 'omniradar-diagnostics.zip', 'ZIP archives (*.zip)', b)))
        page.addWidget(self._help('The diagnostic archive excludes sharing keys, antenna coordinates and registration answers. Logs remain available here.'))

    def _edited(self, key):
        if not self._populating:
            self._dirty.add(key)
        if key == 'receiver' and not self._populating:
            if (self._value('receiver') == 'radarcape-http'
                    and self.fields['input_port'].value() == DEFAULT['input_port']):
                self.fields['input_port'].setValue(80)
        if key in ('receiver', 'sample_rate') and not self._populating:
            self._input_visibility()

    def _feed_mode_changed(self, _index):
        self._edited('feed_mode')
        self._update_feed_mode_note()

    def _update_feed_mode_note(self, receiver=None):
        direct = self.feed_mode.currentData() == 'direct-usb'
        if direct:
            text = 'Direct USB is unavailable in this Windows runtime. The saved Pi24 values are a configuration template; the working Windows receiver remains in relay mode.'
            if receiver:
                text += f' Feeder currently reports receiver: {receiver}.'
        else:
            text = 'For USB input the Windows decoder controls the stick; the FR24 uploader reads a stream. Pi24-specific fields are saved as a template, not applied to the uploader. MLAT settings request participation; the service reports permission.'
            if receiver:
                text += f' Feeder currently reports receiver: {receiver}.'
        self.pi24_state.setText(text)

    def _input_visibility(self):
        receiver = self.fields['receiver'].currentData()
        native = receiver in ('usb', 'iq-file')
        sbs = receiver in ('sbs-tcp', 'sbs-serial')
        windows = os.name == 'nt'
        rules = {'device': receiver == 'usb', 'host': receiver.endswith('tcp') or receiver == 'radarcape-http',
                 'input_port': receiver.endswith('tcp') or receiver == 'radarcape-http', 'serial_port': receiver.endswith('serial'),
                 'baudrate': receiver.endswith('serial'), 'iq_file': receiver == 'iq-file',
                 'sample_rate': native, 'gain': receiver == 'usb', 'agc': receiver == 'usb',
                 'ppm': receiver == 'usb', 'bias_tee': windows and receiver == 'usb',
                 'bandwidth_khz': windows and receiver == 'usb', 'mode_ac': native,
                 'error_correction': native, 'dc_filter': windows and native,
                 'phase_enhance': windows and native and self._value('sample_rate') == 2000000,
                 'meteo': not sbs and receiver != 'radarcape-http'}
        for key, visible in rules.items():
            form, wrapper = self._rows[key]
            form.setRowVisible(wrapper, visible)
        radarcape = receiver == 'radarcape-http'
        for key in ('feed_enabled', 'raw', 'bs', 'beast', 'contributor_enabled'):
            control = self.fields[key]
            control.setEnabled(not radarcape)
            if radarcape:
                control.setToolTip('Unavailable for Radarcape display-only snapshots. The saved setting is preserved.')
            else:
                control.setToolTip('')
        if radarcape:
            self.input_mode_note.setText(
                'Radarcape HTTP reads the aircraft snapshot from the unit over its LAN address or USB network connection. '
                'This display-only snapshot does not provide raw receiver data. Flightradar24 upload and receiver output '
                'controls are paused while selected. Their saved choices remain unchanged and resume with a compatible input.'
            )
            self.input_mode_note.show()
        else:
            self.input_mode_note.clear()
            self.input_mode_note.hide()

    def _value(self, key):
        widget = self.fields[key]
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        if isinstance(widget, QComboBox):
            return widget.currentData()
        if isinstance(widget, (QSpinBox, QDoubleSpinBox)):
            return widget.value()
        text = widget.text().strip()
        if key in OPTIONAL_NUMBERS:
            if not text:
                return None
            try:
                value = float(text)
            except ValueError:
                raise ValueError(LABELS[key] + ': enter a number or leave it empty.') from None
            if not math.isfinite(value):
                raise ValueError(LABELS[key] + ': enter a finite number.')
            return value
        return text

    def update_settings(self, settings, *, force=False):
        """Refresh saved values without overwriting any in-progress field edits."""
        if not isinstance(settings, dict):
            return
        self.config = copy.deepcopy(DEFAULT)
        self.config.update({key: copy.deepcopy(value) for key, value in settings.items() if key in DEFAULT})
        self.has_key = bool(settings.get('has_key', self.has_key))
        self.key_storage = str(settings.get('key_storage') or self.key_storage)
        if force:
            self._dirty.clear()
        self._populating = True
        try:
            for key, widget in self.fields.items():
                if key in self._dirty:
                    continue
                value = self.config[key]
                if isinstance(widget, QCheckBox):
                    widget.setChecked(value)
                elif isinstance(widget, QComboBox):
                    index = widget.findData(value)
                    if index >= 0:
                        widget.setCurrentIndex(index)
                elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                    widget.setValue(value)
                else:
                    widget.setText('' if value is None else str(value))
            if 'feed_mode' not in self._dirty:
                index = self.feed_mode.findData(self.config['feed_mode'])
                if index >= 0:
                    self.feed_mode.setCurrentIndex(index)
            if 'pi24' not in self._dirty:
                for key, control in self.pi24_fields.items():
                    value = self.config['pi24'][key]
                    if isinstance(control, QCheckBox):
                        control.setChecked(value)
                    elif isinstance(control, QComboBox):
                        control.setCurrentIndex(control.findData(value))
                    else:
                        control.setText(str(value))
        finally:
            self._populating = False
        self._update_feed_mode_note()
        self.key_status.setText(self.key_storage if self.has_key else 'No sharing key is stored yet.')
        self._input_visibility()
        self._sync_buttons()

    def refresh_settings(self, *, force=False, callback=None):
        generation = self._settings_generation
        def received(value):
            if generation != self._settings_generation:
                return
            self.update_settings(value, force=force)
            self.settingsChanged.emit(copy.deepcopy(value))
            if callback:
                callback(value)
        self._request('/api/settings', callback=received)

    def _save(self, groups, button):
        keys = {key for group in groups for key in GROUPS[group]}
        try:
            proposed = copy.deepcopy(self.config)
            proposed.update({key: self._value(key) for key in keys})
            proposed = validate(proposed)
        except (ValueError, TypeError) as error:
            self._notify(str(error), True)
            return
        submitted = {key: self._value(key) for key in keys}
        def saved(value):
            for key, submitted_value in submitted.items():
                try:
                    unchanged = self._value(key) == submitted_value
                except (ValueError, TypeError):
                    unchanged = False
                if unchanged:
                    self._dirty.discard(key)
            self.config = proposed
            self.refresh_settings()
            self._notify('Settings saved. Start the receiver to use them.')
        self._request('/api/settings', {'settings': proposed}, saved, button)

    def _save_pi24(self, button):
        try:
            submitted = {
                'feed_mode': 'relay',
                'pi24': {
                    **{key: control.isChecked() for key, control in self.pi24_outputs.items()},
                    'logmode': self.pi24_logmode.currentData(),
                    'windowmode': self.pi24_windowmode.currentData(),
                    'path': self.pi24_path.text().strip(),
                    'procargs': self.pi24_procargs.text().strip(),
                },
                'mlat': self._value('mlat'),
                'mlat_without_gps': self._value('mlat_without_gps'),
            }
            proposed = copy.deepcopy(self.config)
            proposed.update(copy.deepcopy(submitted))
            proposed = validate(proposed)
        except (ValueError, TypeError) as error:
            self._notify(str(error), True)
            return

        def saved(_value):
            if self.feed_mode.currentData() != submitted['feed_mode']:
                index = self.feed_mode.findData(submitted['feed_mode'])
                if index >= 0:
                    self.feed_mode.setCurrentIndex(index)
            self._dirty.discard('feed_mode')
            current_pi24 = {key: control.currentData() if isinstance(control, QComboBox)
                            else control.isChecked() if isinstance(control, QCheckBox)
                            else control.text().strip()
                            for key, control in self.pi24_fields.items()}
            if current_pi24 == submitted['pi24']:
                self._dirty.discard('pi24')
            self.config = proposed
            self.refresh_settings()
            for key in ('mlat','mlat_without_gps'):
                if self._value(key) == submitted[key]:
                    self._dirty.discard(key)
            self._notify('Pi24 profile saved. Only the MLAT settings apply to the Windows uploader on its next start.')

        self._request('/api/settings', {'settings': proposed}, saved, button)

    def _apply_pi24_gain(self):
        if self._value('receiver') != 'usb':
            self._notify('Select USB RTL-SDR under Receiver settings before copying a Pi24 gain value.', True)
            return
        try:
            options = self.pi24_procargs.text().strip()
            validate({**self.config, 'pi24': {**self.config['pi24'], 'procargs': options}})
        except (KeyError, TypeError, ValueError) as error:
            self._notify(str(error), True)
            return
        gain = float(options.split()[1])
        self.fields['gain'].setValue(gain)
        self._notify(f'Copied {gain:g} dB into the unsaved Windows receiver gain. Save Receiver settings to use it.')

    def _apply_pi24_windows_settings(self):
        if self._value('receiver') != 'usb':
            self._notify('Select USB RTL-SDR under Receiver settings before applying Pi24 values.', True)
            return
        pi24_values = {key: control.currentData() if isinstance(control, QComboBox)
                       else control.isChecked() if isinstance(control, QCheckBox)
                       else control.text().strip()
                       for key, control in self.pi24_fields.items()}
        try:
            validate({**self.config, 'pi24': pi24_values})
        except (TypeError, ValueError) as error:
            self._notify(str(error), True)
            return
        enable_raw = pi24_values['raw']
        enable_sbs = pi24_values['bs']
        if (enable_raw or enable_sbs) and self._value('bind_interface') == '0.0.0.0':
            self._notify('Set Data stream access to This PC only before enabling RAW or SBS listeners.', True)
            return
        gain = float(self.pi24_procargs.text().strip().split()[1])
        local_logmode = 0 if pi24_values['logmode'] == 0 else 1
        try:
            validate({**self.config, 'pi24': pi24_values, 'gain': gain,
                      'raw': enable_raw, 'bs': enable_sbs, 'logmode': local_logmode,
                      'receiver': self._value('receiver'), 'raw_port': self._value('raw_port'),
                      'bs_port': self._value('bs_port'), 'beast': self._value('beast'),
                      'beast_port': self._value('beast_port'),
                      'bind_interface': self._value('bind_interface')})
        except (TypeError, ValueError) as error:
            self._notify(str(error), True)
            return
        self.fields['gain'].setValue(gain)
        self.fields['raw'].setChecked(enable_raw)
        self.fields['bs'].setChecked(enable_sbs)
        self.fields['logmode'].setCurrentIndex(self.fields['logmode'].findData(local_logmode))
        changed = ('gain', 'raw', 'bs', 'logmode')
        self._dirty.update(changed)
        self._notify('Copied to unsaved controls. Save gain on Receiver and save the output/log switches under Data & settings before restarting.')

    def _keep_sample(self):
        if self._current_sample:
            self.baseline_summary.setText('Baseline: ' + self._current_sample)
            self._baseline_rate = self._sample_rate

    def _select_gain_step(self, index):
        value = self.gain_steps.itemData(index)
        if value is not None and self._gain_options and self._gain_options[0] == self._value('device'):
            self.fields['gain'].setValue(value)
        self.gain_steps.setCurrentIndex(0)

    def _update_quality(self, status, state):
        quality = status.get('quality') or {}
        source = status.get('input', '')
        options = (quality.get('device_index'), tuple(quality.get('gain_steps', ())))
        if self._gain_options != options:
            self._gain_options = options
            self.gain_steps.clear()
            self.gain_steps.addItem('Use a reported tuner gain step…')
            for value in options[1]:
                self.gain_steps.addItem(f'{value:g} dB', value)
        self.gain_steps.setVisible(bool(options[1]) and options[0] == self._value('device'))
        def metric(key, suffix):
            value = quality.get(key)
            return 'unavailable' if value is None else f'{value}{suffix}'
        sample = None
        self._sample_rate = None
        if state == 'receiving' and quality and source not in ('sbs-tcp', 'sbs-serial', 'radarcape-http'):
            seconds = quality['seconds']
            settings = quality.get('settings', '')
            if quality.get('reported_gain'):
                settings += f", device reports {quality['reported_gain']}"
            sample = (f"{source} {settings} · {seconds}s: {quality['accepted_rate']}/s accepted, "
                      f"{quality['mode_s']-quality['accepted']} rejected by app, {quality['mode_ac']} Mode A/C. "
                      f"Mean level {metric('mean_dbfs',' dBFS')}; strong (≥ −3 dBFS) {metric('strong_pct','%')}; "
                      f"reported corrections {metric('corrected_pct','%')}; "
                      f"accepted without correction {metric('clean_rate','/s')}.")
            current = (source, quality['accepted_rate'])
            comparison = ''
            if seconds >= 60 and self._baseline_rate and source == self._baseline_rate[0]:
                change = current[1] - self._baseline_rate[1]
                comparison = f' Change from baseline: {change:+.2f} accepted/s.'
            if source == 'iq-file':
                comparison += ' Playback wall-clock rate, not a live RF rate.'
            self.quality_summary.setText(sample + comparison)
            if seconds < 60:
                sample = None
            else:
                self._sample_rate = current
        else:
            self.quality_summary.setText('SBS contains decoded text, not RF quality measurements.'
                if source in ('sbs-tcp', 'sbs-serial', 'radarcape-http') else 'No active receiver sample.')
        self._current_sample = sample
        self.baseline_button.setEnabled(sample is not None)
        diag = status.get('diagnostics') or {}
        if diag and source not in ('sbs-tcp', 'sbs-serial', 'radarcape-http') and any(diag.get(k, 0) for k in (
            'crc_fail', 'crc_invalid', 'untrusted_icao', 'decode_error',
            'altitude_mismatch', 'velocity_mismatch', 'position_rejected',
            'position_out_of_range', 'bootstrap_held', 'bootstrap_reset',
            'ambiguous_commb', 'reserved_adsb',
        )):
            parts = []
            crc_total = diag.get('crc_fail', 0) + diag.get('crc_invalid', 0)
            if crc_total:
                parts.append(f'CRC fail {crc_total:,}')
            if diag.get('untrusted_icao'):
                parts.append(f"untrusted ICAO {diag['untrusted_icao']:,}")
            if diag.get('decode_error'):
                parts.append(f"decode error {diag['decode_error']:,}")
            pos_rej = diag.get('position_rejected', 0) + diag.get('position_out_of_range', 0)
            if pos_rej:
                parts.append(f'position rejected/out-of-range {pos_rej:,}')
            if diag.get('altitude_mismatch'):
                parts.append(f"altitude mismatch {diag['altitude_mismatch']:,}")
            if diag.get('velocity_mismatch'):
                parts.append(f"velocity mismatch {diag['velocity_mismatch']:,}")
            if diag.get('bootstrap_held') or diag.get('bootstrap_reset'):
                parts.append(f"CPR bootstrap held {diag.get('bootstrap_held', 0):,} / reset {diag.get('bootstrap_reset', 0):,}")
            if diag.get('ambiguous_commb'):
                parts.append(f"ambiguous Comm-B {diag['ambiguous_commb']:,}")
            if diag.get('reserved_adsb'):
                parts.append(f"reserved ADS-B {diag['reserved_adsb']:,}")
            self.diagnostics_summary.setText('Decoder breakdown (session): ' + ' · '.join(parts))
            self.diagnostics_summary.show()
        else:
            self.diagnostics_summary.hide()
        recent_ac = quality.get('recent_mode_ac') or []
        if recent_ac and source not in ('sbs-tcp', 'sbs-serial', 'radarcape-http'):
            self.mode_ac_note.show()
            self.mode_ac_table.show()
            self.mode_ac_table.setUpdatesEnabled(False)
            try:
                self.mode_ac_table.setRowCount(len(recent_ac))
                for r_idx, entry in enumerate(recent_ac):
                    stamp = entry.get('time')
                    t_text = dt.datetime.fromtimestamp(stamp).strftime('%H:%M:%S') if stamp is not None else '—'
                    vals = (
                        t_text,
                        str(entry.get('hex') or '—'),
                        str(entry.get('possible_mode_a') or '—'),
                        'Yes' if entry.get('spi') is True else 'No' if entry.get('spi') is False else '—',
                        f"{entry['possible_mode_c_ft']:,}" if entry.get('possible_mode_c_ft') is not None else '—',
                        f"{entry['signal_dbfs']:.1f}" if entry.get('signal_dbfs') is not None else '—',
                    )
                    for c_idx, text in enumerate(vals):
                        item = self.mode_ac_table.item(r_idx, c_idx)
                        if item is None:
                            self.mode_ac_table.setItem(r_idx, c_idx, QTableWidgetItem(text))
                        elif item.text() != text:
                            item.setText(text)
            finally:
                self.mode_ac_table.setUpdatesEnabled(True)
        else:
            self.mode_ac_note.hide()
            self.mode_ac_table.hide()
        capture = status.get('capture') or {}
        archive = (f"Archive: {capture.get('written',0)} written · {capture.get('pending',0)} queued · "
                   f"{capture.get('dropped',0)} dropped. {capture.get('error','')}"
                   if capture.get('enabled') else 'Local archive off.')
        self.capture_summary.setText(archive + (' Local profile: message-capture/' if capture.get('enabled') else ''))

    def update_status(self, status):
        if not isinstance(status, dict):
            return
        state = status.get('state', 'stopped')
        display_only = status.get('input') == 'radarcape-http'
        self._running = state in ('starting', 'receiving', 'reconnecting')
        contributor = status.get('contributor_stream') or {}
        contributor_message = ('Feeder output is paused for Radarcape display-only snapshots.'
                               if display_only else contributor.get('message') or 'Feeder output is off.')
        if not display_only and contributor.get('state') == 'listening':
            endpoint = self._contributor_endpoint(contributor)
            clients = contributor.get('clients', 0)
            unit = 'connection' if clients == 1 else 'connections'
            contributor_message = (f'Listening on {endpoint}. {clients} TCP {unit}. '
                                   'Check each provider account for recent uploads.')
        self.contributor_status.setText(str(contributor_message))
        account = status.get('airframes') or {}
        if 'lookup_enabled' in account:
            self.airframes_status.setText('Aircraft lookup: ' + ('on' if account['lookup_enabled'] else 'off') + '. Upload permission is separate.')
        text = 'Receiver: ' + str(state)
        if status.get('error'):
            text += ' · ' + str(status['error'])
        self.receiver_state.setText(text)
        self._update_quality(status, state)
        if isinstance(status.get('planefinder'), dict):
            self.update_planefinder(status['planefinder'])
        feeder = status.get('feeder') or {}
        monitor = feeder.get('monitor') or {}
        self.mlat_diagnostics.setText(self._format_mlat_diagnostics(feeder, monitor, status.get('input'),
            other_network_enabled=bool((status.get('planefinder') or {}).get('enabled'))))
        reported_receiver = monitor.get('cfg_receiver') or monitor.get('cfg-receiver')
        self._update_feed_mode_note(reported_receiver)
        if display_only:
            summary = 'Feeder paused for Radarcape display-only input · Upload unavailable · MLAT unavailable'
            monitor_text = 'No feeder status applies to this input.'
        else:
            feed = monitor.get('feed_status') or monitor.get('feed-status') or 'Not confirmed'
            mlat = monitor.get('mlat_status') or monitor.get('mlat-status') or {
                'YES': 'Active', 'NO': 'Not active', 'NOT-PERMITTED': 'Not permitted by service',
            }.get(monitor.get('mlat-ok', '')) or monitor.get('mlat_problem') or 'Not confirmed'
            summary = f"Feeder: {feeder.get('state', 'stopped')}   ·   Upload: {feed}   ·   MLAT: {mlat}"
            if feeder.get('error'):
                summary += '\n' + str(feeder['error'])
            monitor_text = '\n'.join(f'{key} = {value}' for key, value in sorted(monitor.items())) or 'No monitor values available.'
        self.feeder_summary.setText(summary)
        if monitor_text != self._last_monitor:
            self.monitor_text.setPlainText(monitor_text)
            self._last_monitor = monitor_text
        self._sync_buttons()

    @staticmethod
    def _contributor_endpoint(stream):
        try:
            port = int(stream.get('port'))
        except (TypeError, ValueError):
            return ''
        if stream.get('bind') == '127.0.0.1':
            return f'127.0.0.1:{port}'
        return f'this PC’s LAN address:{port}'

    def _format_mlat_diagnostics(self, feeder, monitor, receiver_input, *, other_network_enabled=False):
        if receiver_input == 'radarcape-http':
            return ('Request: not sent. Input: Radarcape HTTP snapshot. Flightradar24 upload and MLAT are '
                    'unavailable for this display-only input. Saved sharing settings are preserved.')
        if not self.config.get('mlat'):
            requested = 'Off in Flightradar24 settings.'
        elif not self.config.get('feed_enabled'):
            requested = 'Requested in settings, but Flightradar24 uploads are disabled.'
        else:
            requested = 'Requested in settings.'

        input_label = str(receiver_input or 'Unknown input')
        state = str(feeder.get('state') or 'stopped')
        reported = monitor.get('mlat_status') or monitor.get('mlat-status')
        allowed = str(monitor.get('mlat-ok') or '').upper()
        if allowed == 'NOT-PERMITTED':
            service_report = 'Flightradar24 reports that MLAT is not permitted for this station (NOT-PERMITTED).'
        elif reported:
            service_report = str(reported)
        elif allowed == 'YES':
            service_report = 'Flightradar24 reports MLAT active.'
        elif allowed == 'NO':
            service_report = 'Flightradar24 reports MLAT inactive.'
        elif state not in ('running', 'connected to Flightradar24'):
            service_report = f'Feeder is {state}. No live MLAT decision is available.'
        else:
            service_report = 'Waiting for the live Flightradar24 MLAT status.'

        note = ''
        if receiver_input == 'usb':
            note = ' The official feeder receives a private, timestamped Beast stream from the USB decoder. The public Beast output switch controls a separate port.'
        elif receiver_input in ('sbs-tcp', 'sbs-serial'):
            note = ' SBS reports do not include the receiver timestamps MLAT needs.'
        elif receiver_input in ('avr-tcp', 'avr-serial'):
            note = ' The uploader uses AVR for this input and sends its MLAT request only on Beast input.'
        elif receiver_input in ('beast-tcp', 'beast-serial'):
            note = ' Beast must retain valid receiver timestamps for MLAT.'
        details = [f'{key}={monitor[key]}' for key in ('timing_is_valid', 'mlat_problem') if monitor.get(key) not in (None, '')]
        monitor_line = '\nFeeder monitor: ' + ', '.join(details) if details else ''
        sharing_note = ''
        if other_network_enabled and (self.config.get('mlat') or self.config.get('mlat_without_gps')):
            sharing_note = '\nPlane Finder sharing is enabled. Flightradar24 asks T-feed operators sharing with another network to turn off both FR24 MLAT options.'
        return f'Request: {requested}\nInput: {input_label}.{note}\nService: {service_report}{monitor_line}{sharing_note}'

    def _sync_buttons(self):
        if not hasattr(self, 'answer_button'):
            return
        editable = not self._running and not self._signup_running and not self._settings_requests
        for button in self._protected_buttons:
            button.setEnabled(editable and button not in self._busy_buttons)
        self.apply_button.setEnabled(self._import_preview is not None and editable and self.apply_button not in self._busy_buttons)
        self.start_button.setEnabled(not self._running and not self._signup_running and self.start_button not in self._busy_buttons)
        self.stop_button.setEnabled(self._running and self.stop_button not in self._busy_buttons)
        self.key_clear_button.setEnabled(self.has_key and editable and self.key_clear_button not in self._busy_buttons)
        if hasattr(self, 'planefinder_save'):
            planefinder_editable = not self._signup_running and not self._settings_requests
            self.planefinder_save.setEnabled(
                planefinder_editable and self.planefinder_save not in self._busy_buttons
            )
            connected = bool(self._planefinder_config.get('has_share_code'))
            recovery = bool(self._planefinder_config.get('has_recovery_code'))
            code_available = connected or recovery
            stored = code_available or self._planefinder_config.get('code_unreadable', False)
            self.planefinder_save_code.setEnabled(planefinder_editable and not self._planefinder_registering
                                                 and bool(self.planefinder_code.text().strip()))
            self.planefinder_enabled.setEnabled(connected or bool(self.planefinder_code.text().strip()))
            self.planefinder_disconnect.setEnabled(stored and planefinder_editable and
                                                  self.planefinder_disconnect not in self._busy_buttons)
            self.planefinder_register.setEnabled(
                not stored and not self._planefinder_registering and not self._planefinder_pending and
                planefinder_editable and
                self.planefinder_register not in self._busy_buttons
            )
            self.planefinder_email.setEnabled(not code_available and not self._planefinder_registering)
            self.planefinder_copy_code.setVisible(code_available)
            self.planefinder_copy_code.setEnabled(code_available and planefinder_editable and
                                                  self.planefinder_copy_code not in self._busy_buttons)
            self.planefinder_request_support.setEnabled(not code_available and planefinder_editable and
                self.planefinder_request_support not in self._busy_buttons)
        self.cancel_signup_button.setEnabled(self._signup_running and self.cancel_signup_button not in self._busy_buttons)
        self.signup_answer.setEnabled(self._signup_running and self.answer_button not in self._busy_buttons)
        self.answer_button.setEnabled(self._signup_running and self.answer_button not in self._busy_buttons)

    def _notify(self, text, error=False):
        self.banner.setText(str(text))
        self.banner.setProperty('error', error)
        self.banner.setStyleSheet(
            'color: #ffb2a8; background: #2c161c; border: 1px solid #8a3540; border-radius: 6px; padding: 8px 10px;'
            if error else
            'color: #96d8b3; background: #122b29; border: 1px solid #2a6f62; border-radius: 6px; padding: 8px 10px;'
        )
        self.banner.show()
        self.notice.emit(str(text), error)

    def _request(self, path, data=None, callback=None, button=None):
        if self._closed:
            return
        mutation = data is not None and path in (
            '/api/settings', '/api/key', '/api/import/apply',
            '/api/planefinder', '/api/planefinder/disconnect', '/api/flarm',
        )
        if mutation:
            self._settings_requests += 1
            self._settings_generation += 1
        if button is not None:
            self._busy_buttons.add(button)
            button.setEnabled(False)
        self._sync_buttons()
        def done(value, error=None):
            if self._closed:
                return
            if mutation:
                self._settings_requests -= 1
            if button is not None:
                self._busy_buttons.discard(button)
                button.setEnabled(True)
            self._sync_buttons()
            if error is not None:
                if path == '/api/flarm':
                    self._flarm_pending = False
                    self._sync_flarm_buttons()
                self._notify(str(error), True)
                return
            if callback is not None:
                try:
                    callback(value)
                except (ValueError, TypeError, KeyError, OSError) as exc:
                    self._notify(str(exc), True)
        try:
            self.invoke(path, data, done)
        except Exception as error:
            done(None, error)

    def _scan(self, button):
        self.device_note.setText('Scanning USB devices…')
        def received(value):
            self.device_list.clear()
            devices = value.get('devices') or []
            for device in devices:
                text = f"{device.get('FriendlyName', 'USB receiver')} · {device.get('Status', '')}\n{device.get('InstanceId', '')}"
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, device.get('index'))
                self.device_list.addItem(item)
            self.device_note.setText(value.get('error') or ('Select a device with a decoder index to use it.' if devices else
                'No matching USB radio found. Check its connection and USB permissions, then scan again.'))
            self._device_selection()
        self._request('/api/devices', callback=received, button=button)

    def _device_selection(self):
        item = self.device_list.currentItem()
        self.use_device_button.setEnabled(item is not None and item.data(Qt.ItemDataRole.UserRole) is not None)

    def _use_device(self):
        item = self.device_list.currentItem()
        if item is None or item.data(Qt.ItemDataRole.UserRole) is None:
            return
        self.fields['device'].setText(str(item.data(Qt.ItemDataRole.UserRole)))
        self._edited('device')
        self.fields['receiver'].setCurrentIndex(self.fields['receiver'].findData('usb'))
        self._notify('USB decoder index selected. Save receiver settings to use it.')

    def _choose_recording(self):
        filename, _ = QFileDialog.getOpenFileName(self, 'Choose recorded I/Q file', '', 'Unsigned 8-bit I/Q (*.uc8);;All files (*)')
        if filename:
            self.fields['iq_file'].setText(filename)
            self._edited('iq_file')

    def _choose_ini(self):
        filename, _ = QFileDialog.getOpenFileName(self, 'Choose fr24feed.ini', '', 'INI files (*.ini);;All files (*)')
        if not filename:
            return
        try:
            path = Path(filename)
            if path.stat().st_size > 65536:
                raise ValueError('Choose an INI file smaller than 64 KB.')
            text = path.read_bytes()
            if len(text) > 65536:
                raise ValueError('Choose an INI file smaller than 64 KB.')
            self.ini_text.setPlainText(text.decode('utf-8-sig'))
        except (OSError, UnicodeError, ValueError) as error:
            self._notify(str(error), True)

    def _invalidate_import(self):
        self._import_preview = None
        self.import_result.hide()
        self._sync_buttons()

    def _preview_import(self, button):
        text = self.ini_text.toPlainText()
        if len(text.encode('utf-8')) > 65536:
            self._notify('Choose an INI file smaller than 64 KB.', True)
            return
        def previewed(value):
            if self.ini_text.toPlainText() != text:
                self._notify('The INI changed while previewing. Preview it again.', True)
                return
            self._import_preview = text
            warnings = value.get('warnings') or []
            key_status = 'yes · will be stored securely' if value.get('has_imported_key') else 'no'
            self.import_result.setPlainText(f"Input: {value['settings']['receiver']}\nSharing key in file: {key_status}\n\n" +
                                           ('\n'.join(warnings) if warnings else 'All imported options mapped.'))
            self.import_result.show()
            self._sync_buttons()
        self._request('/api/import', {'text': text}, previewed, button)

    def _apply_import(self, button):
        text = self.ini_text.toPlainText()
        if self._import_preview is None or text != self._import_preview:
            self._notify('Preview the changed INI before applying it.', True)
            return
        def applied(value):
            self.ini_text.clear()
            self._dirty.clear()
            self.refresh_settings(force=True)
            self._notify('Imported settings saved. ' + ' '.join(value.get('warnings') or []))
        self._request('/api/import/apply', {'text': text}, applied, button)

    def _save_key(self, button):
        key = self.key_edit.text().strip()
        if not key:
            self._notify('Paste a sharing key first, or use Remove stored key.', True)
            return
        def saved(value):
            self.key_edit.clear()
            self.refresh_settings()
            self._notify(self.key_storage)
        self._request('/api/key', {'key': key}, saved, button)

    def _clear_key(self, button):
        def cleared(value):
            self.key_edit.clear()
            self.refresh_settings()
            self._notify('Stored sharing key removed.')
        self._request('/api/key', {'key': ''}, cleared, button)

    def _mark_planefinder_dirty(self):
        self._planefinder_dirty = True

    def _planefinder_code_edited(self, text):
        self._mark_planefinder_dirty()
        self._sync_buttons()

    def _refresh_planefinder(self):
        if self._closed or self._planefinder_pending:
            return
        self._planefinder_pending = True
        generation = self._settings_generation

        def received(value, error=None):
            self._planefinder_pending = False
            if self._closed or generation != self._settings_generation:
                return
            if error is not None:
                self.planefinder_status.setText('Status unavailable. ' + str(error))
                return
            self.update_planefinder(value)

        try:
            self.invoke('/api/planefinder', None, received)
        except Exception as error:
            received(None, error)

    def update_planefinder(self, value):
        if not isinstance(value, dict):
            return
        self._planefinder_config = copy.deepcopy(value)
        if not self._planefinder_dirty:
            with QSignalBlocker(self.planefinder_enabled), QSignalBlocker(self.planefinder_metadata):
                self.planefinder_enabled.setChecked(bool(value.get('enabled')))
                self.planefinder_metadata.setChecked(bool(value.get('receive_metadata')))
        latitude = value.get('latitude')
        longitude = value.get('longitude')
        if latitude is not None and longitude is not None:
            location = f'Receiver location sent to Plane Finder: {latitude}, {longitude}.'
        else:
            location = 'Set the receiver latitude and longitude on the Receiver tab before sharing.'
        self.planefinder_location.setText(location)
        if value.get('has_share_code'):
            code_status = 'Receiver code saved securely for this Windows user. Enter a new code to replace it.'
        elif value.get('code_unreadable'):
            code_status = 'The stored receiver code could not be opened for this Windows user. Enter the code again and save it.'
        elif value.get('has_recovery_code'):
            code_status = 'Copy the recovery code, paste it here and choose Save receiver code.'
        else:
            code_status = 'No receiver code saved. You can save a code while sharing is off.'
        self.planefinder_code_status.setText(code_status)
        if value.get('has_recovery_code'):
            self.planefinder_registration_status.setText(self._planefinder_recovery_warning(value))
        elif value.get('registration_warning'):
            self.planefinder_registration_status.setText(str(value['registration_warning']))
        else:
            self.planefinder_registration_status.clear()
        parts = [str(value.get('state') or 'Not connected')]
        if value.get('message'):
            parts.append(str(value['message']))
        if value.get('sent') is not None:
            parts.append(f"{value['sent']} observations sent")
        if value.get('queued'):
            parts.append(f"{value['queued']} queued")
        if value.get('last_sent_at'):
            parts.append(f"Last sent {self._format_planefinder_time(value['last_sent_at'])}")
        if value.get('metadata_count') is not None:
            parts.append(f"{value['metadata_count']} aircraft details cached")
        if value.get('last_metadata_at'):
            parts.append(f"Last detail received {self._format_planefinder_time(value['last_metadata_at'])}")
        mlat_status = str(value.get('mlat_status') or 'unknown')
        mlat_message = value.get('mlat_message')
        if not mlat_message:
            mlat_message = {
                'disabled': 'Plane Finder sharing is disabled.',
                'unsupported_receiver': (
                    'This sender cannot provide the timing data required for Plane Finder MLAT.'
                ),
            }.get(mlat_status, 'Plane Finder MLAT status is not available.')
        parts.append(f'Plane Finder MLAT ({mlat_status}): {mlat_message}')
        self.planefinder_status.setText('\n'.join(parts))
        if not self._planefinder_dirty:
            self.planefinder_code.setPlaceholderText(
                'Paste the copied recovery code, then save' if value.get('has_recovery_code') else
                'Share code stored securely' if value.get('has_share_code') else
                'Paste a receiver share code'
            )
        self._sync_buttons()

    @staticmethod
    def _planefinder_recovery_warning(value):
        warning = str(value.get('registration_warning') or
                      'Plane Finder returned a receiver code, but Windows could not save it securely.')
        return (warning + ' Use Copy share code, paste it into the receiver share code field above, then save '
                'Plane Finder settings. Disconnect to discard the recovery code. Sharing stays off until the '
                'code is saved securely.')

    @staticmethod
    def _format_planefinder_time(value):
        if isinstance(value, (int, float)):
            try:
                value = dt.datetime.fromtimestamp(value).astimezone()
            except (OverflowError, OSError, ValueError):
                return str(value)
        elif isinstance(value, str):
            try:
                value = dt.datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone()
            except ValueError:
                return value
        if isinstance(value, dt.datetime):
            return value.strftime('%d %b %Y %H:%M:%S %Z').strip()
        return str(value)

    def _save_planefinder(self, button, *, code_only=False):
        code = self.planefinder_code.text().strip()
        enabled = self.planefinder_enabled.isChecked()
        metadata = self.planefinder_metadata.isChecked()
        if code_only and not code:
            return
        if not code_only and enabled and not (self._planefinder_config.get('has_share_code') or code):
            self._notify('Enter a receiver share code before enabling uploads.', True)
            return
        data: dict[str, bool | str] = {} if code_only else {'enabled': enabled, 'receive_metadata': metadata}
        if code:
            data['share_code'] = code

        def saved(value):
            if code and not value.get('has_share_code'):
                self._notify('The receiver code was not confirmed as saved. Your entry is still in the field.', True)
                return
            if self.planefinder_code.text().strip() == code:
                self.planefinder_code.clear()
            options = (self.planefinder_enabled.isChecked(), self.planefinder_metadata.isChecked())
            saved_options = (value['enabled'], value['receive_metadata'])
            self._planefinder_dirty = (bool(self.planefinder_code.text()) or options != (enabled, metadata)
                                       or (code_only and options != saved_options))
            self.update_planefinder(value)
            self._notify(value.get('save_notice') or
                         ('Receiver code saved securely.' if code_only else 'Plane Finder settings saved.'))

        self._request('/api/planefinder', data, saved, button)

    def _register_planefinder(self, button):
        if (self._planefinder_config.get('has_share_code') or
                self._planefinder_config.get('has_recovery_code') or self._planefinder_registering):
            return
        email = self.planefinder_email.text().strip()
        if not email or '@' not in email or email.startswith('@') or email.endswith('@'):
            self._notify('Enter the email address Plane Finder should use for this receiver.', True)
            self.planefinder_email.setFocus()
            return
        self._planefinder_registering = True
        self._sync_buttons()

        def registered(value, error=None):
            self._planefinder_registering = False
            self._busy_buttons.discard(button)
            button.setEnabled(True)
            self._sync_buttons()
            if error is not None:
                self.planefinder_registration_status.setText('')
                self._notify(str(error), True)
                return
            if isinstance(value, dict) and value.get('has_recovery_code'):
                self._planefinder_config = copy.deepcopy(value)
                warning = self._planefinder_recovery_warning(value)
                self.planefinder_registration_status.setText(warning)
                self._sync_buttons()
                self._notify(warning, True)
                return
            if not isinstance(value, dict) or not value.get('has_share_code'):
                self._notify('Plane Finder did not confirm that a receiver share code was created.', True)
                return
            self._planefinder_config = copy.deepcopy(value)
            self.planefinder_code.clear()
            self.planefinder_registration_status.setText(
                'Receiver share code created and stored securely. Sharing remains off until you enable it below.'
            )
            self._sync_buttons()
            self._notify('Receiver share code created. Open your receiver dashboard to link this station.')

        self._busy_buttons.add(button)
        button.setEnabled(False)
        self._sync_buttons()
        try:
            self.invoke('/api/planefinder/register-code', {'email': email}, registered)
        except Exception as error:
            registered(None, error)

    def _copy_planefinder_code(self, button):
        if not (self._planefinder_config.get('has_share_code') or
                self._planefinder_config.get('has_recovery_code')):
            self._notify('No stored receiver share code is available to copy.', True)
            return

        def copied(value, error=None):
            if error is not None:
                self._notify(str(error), True)
                return
            code = value.get('share_code') if isinstance(value, dict) else None
            if not isinstance(code, str) or not code.strip():
                self._notify('The stored receiver share code could not be copied.', True)
                return
            code = code.strip()
            clipboard = QApplication.clipboard()
            clipboard.setText(code)
            QTimer.singleShot(60000, lambda: clipboard.clear()
                              if clipboard.text() == code else None)
            self._notify('Receiver share code copied. It will be cleared from the clipboard after one minute.')

        self._request('/api/planefinder/copy-code', {}, copied, button)

    def _register_planefinder_support(self, button):
        if (self._planefinder_config.get('has_share_code') or
                self._planefinder_config.get('has_recovery_code') or self._planefinder_registering):
            return
        self._planefinder_registering = True
        self._sync_buttons()

        def registered(value, error=None):
            self._planefinder_registering = False
            self._sync_buttons()
            if error is not None:
                self._notify(str(error), True)
                return
            mailto = value.get('mailto') if isinstance(value, dict) else None
            if not isinstance(mailto, str):
                self._notify('Plane Finder did not return a valid support email draft.', True)
                return
            parsed = urlsplit(mailto)
            fields = parse_qs(parsed.query)
            if parsed.scheme != 'mailto' or parsed.path != 'support@planefinder.net' or not fields.get('subject') or not fields.get('body'):
                self._notify('Plane Finder did not return a valid support email draft.', True)
                return
            self._planefinder_registration_text_value = (
                f'To: {parsed.path}\nSubject: {fields["subject"][0]}\n\n{fields["body"][0]}'
            )
            if QDesktopServices.openUrl(QUrl(mailto)):
                self._notify('Review the draft in your mail app, then send it to request a receiver share code.')
                return
            self._show_planefinder_registration_fallback()

        self._request('/api/planefinder/register', {}, registered, button)

    def _show_planefinder_registration_fallback(self):
        text = getattr(self, '_planefinder_registration_text_value', '')
        self.planefinder_registration_fallback.setPlainText(text)
        self.planefinder_registration_fallback.show()
        self.planefinder_copy_request.show()
        self._notify('No mail app is available. The prepared email is shown below; select and copy it or use Copy email draft.')

    def _copy_planefinder_request(self, button):
        text = getattr(self, '_planefinder_registration_text_value', '')
        if not text:
            self._notify('No prepared Plane Finder email draft is available.', True)
            return
        QApplication.clipboard().setText(text)
        self._notify('Plane Finder email draft copied.')

    def _disconnect_planefinder(self, button):
        def disconnected(value):
            self.planefinder_code.clear()
            self.planefinder_email.clear()
            self.planefinder_registration_status.clear()
            self.planefinder_enabled.setChecked(False)
            self.planefinder_metadata.setChecked(False)
            self._planefinder_dirty = False
            self._refresh_planefinder()
            self._notify('Plane Finder disconnected and share code removed.')

        self._request('/api/planefinder/disconnect', {}, disconnected, button)

    def _start_signup(self, button):
        def started(value):
            self._signup_open = True
            self._signup_running = True
            self._sync_buttons()
            self._poll_signup()
            self._notify('Official registration started. Answer the prompts below.')
        self._request('/api/signup/start', {}, started, button)

    def _stop_signup(self, button):
        def stopped(value):
            self._signup_running = False
            self._signup_open = False
            self.signup_answer.clear()
            self._sync_buttons()
            self._poll_signup()
            self.refresh_settings()
            self._notify('Registration closed.')
        self._request('/api/signup/stop', {}, stopped, button)

    def _answer_signup(self):
        if not self._signup_running or self.answer_button in self._busy_buttons:
            return
        answer = self.signup_answer.text()
        def answered(value):
            self.signup_answer.clear()
            self.signup_answer.setFocus()
            self._poll_signup()
        self._request('/api/signup/answer', {'answer': answer}, answered, self.answer_button)

    def update_signup(self, value):
        text = value.get('text') or ('Waiting for the official wizard…' if value.get('running') else 'Registration is not running.')
        if text != self._last_signup_text:
            self.signup_text.setPlainText(text)
            self.signup_text.verticalScrollBar().setValue(self.signup_text.verticalScrollBar().maximum())
            self._last_signup_text = text
        was_running = self._signup_running
        self._signup_running = bool(value.get('running'))
        if was_running and not self._signup_running:
            self.signup_answer.clear()
            self._signup_open = False
            self.refresh_settings()
        self._sync_buttons()

    def _poll_signup(self):
        if self._signup_pending or self._closed:
            return
        self._signup_pending = True
        def done(value, error=None):
            self._signup_pending = False
            if self._closed:
                return
            if error is not None:
                self._notify(str(error), True)
            else:
                self.update_signup(value)
        try:
            self.invoke('/api/signup', None, done)
        except Exception as error:
            done(None, error)

    def _render_logs(self):
        source = self.log_source_filter.currentData() or ''
        query = self.log_search.text().strip().casefold()
        lines = []
        for entry in self._log_entries:
            src = str(entry.get('source', ''))
            if source and src.lower() != source:
                continue
            formatted = f"{entry.get('time', '')} [{src}] {entry.get('message', '')}"
            if query and query not in formatted.casefold():
                continue
            lines.append(formatted)
        if not self._log_entries:
            text = 'No log events yet.'
        elif not lines:
            text = 'No log entries match the current filter.'
        else:
            text = '\n'.join(lines)
        if text == self._last_logs:
            return
        scroll = self.log_output.verticalScrollBar()
        previous = scroll.value()
        self.log_output.setPlainText(text)
        scroll.setValue(scroll.maximum() if self.follow_logs.isChecked() else previous)
        self._last_logs = text

    def _copy_logs(self):
        text = self.log_output.toPlainText()
        QApplication.clipboard().setText(text)
        self._notify('Copied visible log entries to clipboard.')

    def refresh_logs(self, button=None):
        if self._logs_pending or self._closed:
            return
        self._logs_pending = True
        if button is not None:
            button.setEnabled(False)
        def done(value, error=None):
            self._logs_pending = False
            if self._closed:
                return
            if button is not None:
                button.setEnabled(True)
            if error is not None:
                self._notify(str(error), True)
                return
            self._log_entries = list(value or [])
            self._render_logs()
        try:
            self.invoke('/api/logs', None, done)
        except Exception as error:
            done(None, error)

    def _export(self, path, title, filename, filters, button):
        target, _ = QFileDialog.getSaveFileName(self, title, filename, filters)
        if not target:
            return
        def received(value):
            content = value.encode('utf-8') if isinstance(value, str) else value
            if not isinstance(content, bytes):
                raise ValueError('The export did not contain a file.')
            Path(target).write_bytes(content)
            self._notify('Saved ' + str(Path(target)))
        self._request(path, callback=received, button=button)

    def set_page(self, name):
        name = {'advanced': 'settings', 'data': 'settings', 'flightradar24': 'sharing'}.get(name, name)
        widget = self.pages.get(name)
        if name == 'marine' or widget is not None and self.aviation.indexOf(widget) >= 0:
            if self.tabs.indexOf(self.providers) >= 0:
                self.tabs.setCurrentWidget(self.providers)
            self.providers.setCurrentWidget(self.marine if name == 'marine' else self.aviation)
            if widget is not None:
                self.aviation.setCurrentWidget(widget)
        elif widget is not None:
            self.tabs.setCurrentWidget(widget)

    def _page_changed(self, index):
        current = self.aviation.currentWidget()
        if current in self.network_layouts:
            self.network_layouts[current].addWidget(self.feeder_controls)
            self.feeder_controls.show()
        if self.tabs.currentWidget() is self.pages.get('logs'):
            self.refresh_logs()
        elif self.providers.currentWidget() is not self.aviation or self.tabs.currentWidget() is not self.providers:
            return
        elif current is self.pages['sharing'] and self._signup_open:
            self._poll_signup()
        elif current is self.pages['planefinder']:
            self._refresh_planefinder()

    def _poll_auxiliary(self):
        if self._signup_open:
            self._poll_signup()
        if self.isVisible() and self.tabs.currentWidget() is self.pages.get('logs'):
            self.refresh_logs()
        elif self.isVisible() and self.tabs.currentWidget() is self.pages.get('flarm'):
            self._refresh_flarm()

    def stop_polling(self):
        self._closed = True
        self._timer.stop()

    def pause_polling(self):
        """Pause new auxiliary polls while pending callbacks remain usable."""
        self._timer.stop()

    def resume_polling(self):
        """Resume after a cancelled or failed application shutdown."""
        if not self._closed:
            self._timer.start()

    def closeEvent(self, event):
        self.stop_polling()
        super().closeEvent(event)


SettingsPages = NativePages
