"""Native Airframes account, feed and auxiliary-radio controls."""
from __future__ import annotations

import copy
from collections import Counter
import re
import uuid
from datetime import datetime
from PySide6.QtCore import Qt, QUrl, Signal, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
    QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from .native_settings import fit_dialog


_AIRFRAMES_HOME = "https://app.airframes.io/user/dashboard"
_AIRFRAMES_CLAIM = "https://app.airframes.io/myip"
_AIRFRAMES_API_KEYS = "https://app.airframes.io/user/settings/api-keys"
_AIRFRAMES_DOCS = "https://github.com/airframesio/docs"


def _label(text: str) -> QLabel:
    item = QLabel(text)
    item.setWordWrap(True)
    item.setTextFormat(Qt.TextFormat.PlainText)
    return item


class RadioProfileDialog(QDialog):
    """Edit one independent live decoded-data profile."""

    def __init__(self, profile=None, catalog=(), devices=(), parent=None, *,
                 stable_key_supported=False, serial_ports=()):
        super().__init__(parent)
        self.setWindowTitle("Radio source profile")
        self.setMinimumWidth(500)
        original = copy.deepcopy(profile or {})
        self._original = original
        self._loading_catalog = True
        self._preferred_template_id = original.get("decoder_id")
        outer = QVBoxLayout(self)
        area = QScrollArea()
        area.setWidgetResizable(True)
        body = QWidget()
        area.setWidget(body)
        outer.addWidget(area)
        contents = QVBoxLayout(body)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.name = QLineEdit(str(original.get("name") or ""))
        self.name.setAccessibleName("Profile name")
        form.addRow("Name", self.name)
        self.protocol = QComboBox()
        for item in catalog:
            protocol = item.get("protocol") if isinstance(item, dict) else None
            if protocol and self.protocol.findData(str(protocol)) < 0:
                self.protocol.addItem(str(item.get("label") or protocol).replace("Airframes xng · ", ""),
                                      str(protocol))
        current_protocol = str(original.get("protocol") or "")
        if current_protocol and self.protocol.findData(current_protocol) < 0:
            self.protocol.addItem(current_protocol.upper(), current_protocol)
        selected = self.protocol.findData(current_protocol)
        if selected >= 0:
            self.protocol.setCurrentIndex(selected)
        self.protocol.setAccessibleName("Radio protocol")
        form.addRow("Protocol", self.protocol)
        self.source = QComboBox()
        for value, label in (("decoder", "Managed USB / SDR decoder"),
                             ("tcp", "Connect to TCP output"),
                             ("tcp-listen", "Accept TCP receiver output"),
                             ("udp", "Listen for UDP output"),
                             ("serial", "Connect to USB serial output")):
            self.source.addItem(label, value)
        source_index = self.source.findData(original.get("source", "decoder"))
        self.source.setCurrentIndex(max(0, source_index))
        self.source.setAccessibleName("Input source type")
        form.addRow("Input", self.source)
        self.decoder = QComboBox()
        self.device = QComboBox()
        self.device.setEditable(True)
        self.device.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._devices = list(devices)
        self._stable_key_supported = bool(stable_key_supported)
        self._decoder_rows = []
        self._device_rows = []
        self.decoder.setAccessibleName("Decoder or input template")
        self.device.setAccessibleName("USB device")
        form.addRow("Decoder or input template", self.decoder)
        form.addRow("USB device", self.device)
        self.frequency = QSpinBox()
        self.frequency.setRange(0, 2_000_000_000)
        self.frequency.setSpecialValueText("Use decoder default")
        self.frequency.setValue(int(original.get("frequency_hz") or 0))
        self.frequency.setAccessibleName("Centre frequency in hertz")
        form.addRow("Frequency", self.frequency)
        self.preset_note = _label("Choose a protocol to load its published tuning guidance.")
        form.addRow("Tuning guidance", self.preset_note)
        self.sample_rate = QSpinBox()
        self.sample_rate.setRange(48_000, 100_000_000)
        self.sample_rate.setSingleStep(24_000)
        self.sample_rate.setValue(int(original.get("sample_rate") or 2_400_000))
        self.sample_rate.setAccessibleName("Radio sample rate in samples per second")
        form.addRow("Sample rate", self.sample_rate)
        gain_row = QWidget()
        gain_layout = QHBoxLayout(gain_row)
        gain_layout.setContentsMargins(0, 0, 0, 0)
        self.use_gain = QCheckBox("Set tuner gain")
        self.gain = QDoubleSpinBox()
        self.gain.setRange(-10, 60)
        self.gain.setDecimals(1)
        self.gain.setSuffix(" dB")
        gain = original.get("gain")
        self.gain.setValue(float(gain) if gain is not None else 0.0)
        self.gain.setEnabled(original.get("gain") is not None)
        self.use_gain.setChecked(original.get("gain") is not None)
        self.use_gain.toggled.connect(self.gain.setEnabled)
        gain_layout.addWidget(self.use_gain)
        gain_layout.addWidget(self.gain)
        gain_layout.addStretch(1)
        form.addRow("Gain", gain_row)
        self.channels = QLineEdit(", ".join(str(int(value)) for value in original.get("channels", [])
                                              if isinstance(value, (int, float)) and value > 0))
        self.channels.setAccessibleName("Additional channel frequencies in hertz")
        self.channels.setPlaceholderText("Optional, comma-separated channel frequencies in Hz")
        form.addRow("Channels", self.channels)
        self.host = QLineEdit(str(original.get("host") or "127.0.0.1"))
        self.host.setAccessibleName("Input host")
        form.addRow("Host", self.host)
        self.port = QSpinBox()
        self.port.setRange(0, 65535)
        self.port.setSpecialValueText("Choose a port")
        self.port.setValue(int(original.get("port") or (49010 if original.get("source") == "tcp-listen" else 6000)))
        self.port.setAccessibleName("Input port")
        form.addRow("Port", self.port)
        self.serial_port = QComboBox()
        self.serial_port.setEditable(True)
        self.serial_port.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._serial_ports = [item for item in serial_ports if isinstance(item, dict)]
        for item in self._serial_ports:
            device_path = str(item.get("device") or "").strip()
            if device_path:
                self.serial_port.addItem(
                    f"{device_path} · {str(item.get('description') or device_path)}", device_path)
        saved_serial_port = str(original.get("serial_port") or "COM3")
        saved_index = self.serial_port.findData(saved_serial_port)
        if saved_index >= 0:
            self.serial_port.setCurrentIndex(saved_index)
        else:
            self.serial_port.setCurrentText(saved_serial_port)
        self.serial_port.setAccessibleName("USB serial device path")
        self.serial_port.setToolTip("Select a detected port or enter its path, such as COM3 or /dev/ttyUSB0.")
        form.addRow("USB serial port", self.serial_port)
        self.baud_rate = QComboBox()
        for rate in (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200,
                     230400, 460800, 921600):
            self.baud_rate.addItem(str(rate), rate)
        default_speed = 38400 if current_protocol == 'ais' else 115200
        baud_index = self.baud_rate.findData(int(original.get("baud_rate") or default_speed))
        self.baud_rate.setCurrentIndex(max(0, baud_index))
        self.baud_rate.setAccessibleName("USB serial baud rate")
        form.addRow("Serial speed", self.baud_rate)
        self.ais_gps = QCheckBox('Read local GPS fixes (GGA / RMC)')
        self.ais_gps.setChecked(bool(original.get('ais_gps')))
        form.addRow(self.ais_gps)
        self.station = QLineEdit(str(original.get("station_id") or ""))
        self.station.setMaxLength(128)
        self.station.setAccessibleName("Airframes station identifier")
        form.addRow("Station ID", self.station)
        self.enabled = QCheckBox("Enable this source while the radio service runs")
        self.enabled.setChecked(bool(original.get("enabled", True)))
        form.addRow("", self.enabled)
        self.share = QCheckBox("Share this source's live decoded data with Airframes")
        self.share.setChecked(bool(original.get("share", False)))
        form.addRow("", self.share)
        contents.addLayout(form)
        contents.addWidget(_label(
            "A decoder profile controls a USB radio. Serial and TCP inputs read decoded reports from an independent receiver connected to this computer or network. Serial and TCP report lines use JSON, with NMEA sentences also accepted for AIS. A TCP listener accepts a receiver's outgoing connection. Each USB SDR can belong to only one running profile."
        ))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self._catalog = list(catalog)
        self._custom_tuning = bool(original.get("frequency_hz") or original.get("channels"))
        self._applying_preset = False
        self.frequency.valueChanged.connect(self._mark_custom_tuning)
        self.sample_rate.valueChanged.connect(self._mark_custom_tuning)
        self.channels.textEdited.connect(self._mark_custom_tuning)
        self.protocol.currentIndexChanged.connect(self._protocol_changed)
        self._fill_decoders()
        self._apply_mode_preset()
        self._loading_catalog = False
        self.decoder.currentIndexChanged.connect(self._apply_selected_template)
        self.source.currentIndexChanged.connect(self._source_changed)
        self._set_devices(original.get("device_key") or original.get("device_index"))
        self._sync_source_controls()
        fit_dialog(self, 740, 820)

    def _mark_custom_tuning(self, *_):
        if not self._applying_preset:
            self._custom_tuning = True

    def _source_changed(self, *_):
        if self.source.currentData() == "tcp-listen" and self.port.value() in (0, 6000):
            self.port.setValue(49010)
        self._sync_source_controls()

    def _serial_port_path(self):
        index = self.serial_port.currentIndex()
        if index >= 0 and self.serial_port.currentText() == self.serial_port.itemText(index):
            return str(self.serial_port.itemData(index) or "").strip()
        return self.serial_port.currentText().strip()

    def _protocol_changed(self, *_):
        self.baud_rate.setCurrentIndex(self.baud_rate.findData(38400 if self.protocol.currentData() == 'ais' else 115200))
        self._preferred_template_id = None
        self._fill_decoders()
        self._apply_selected_template()
        if not self._custom_tuning:
            self._apply_mode_preset()

    def _apply_mode_preset(self):
        protocol = self.protocol.currentData()
        item = next((row for row in self._catalog if isinstance(row, dict)
                     and row.get("protocol") == protocol), {})
        preset = item.get("preset") if isinstance(item, dict) else None
        self._applying_preset = True
        try:
            self.frequency.setValue(int(preset.get("frequency_hz") or 0) if isinstance(preset, dict) else 0)
            self.sample_rate.setValue(int(preset.get("sample_rate") or 2_400_000)
                                      if isinstance(preset, dict) else 2_400_000)
            channels = preset.get("channels_hz") if isinstance(preset, dict) else []
            self.channels.setText(", ".join(str(int(value)) for value in channels or []
                                             if isinstance(value, (int, float)) and value > 0))
        finally:
            self._applying_preset = False
        if not isinstance(preset, dict):
            self.preset_note.setText("No preset is available for this mode. Choose a centre frequency and local channel plan.")
        else:
            label = str(preset.get("label") or "Mode preset")
            region = str(preset.get("region") or "").strip()
            guidance = str(preset.get("guidance") or "").strip()
            self.preset_note.setText(" · ".join(value for value in (label, region, guidance) if value))

    def set_catalog(self, catalog):
        selected = self.decoder.currentData()
        self.decoder.blockSignals(True)
        self.decoder.clear()
        self._decoder_rows = []
        protocol = self.protocol.currentData()
        for profile in catalog:
            if not isinstance(profile, dict) or profile.get("protocol") != protocol:
                continue
            self._decoder_rows.append(profile)
            identifier = profile.get("id") or profile.get("decoder_id") or ""
            self.decoder.addItem(str(profile.get("label") or identifier), str(identifier))
        index = self.decoder.findData(selected)
        if index >= 0:
            self.decoder.setCurrentIndex(index)
        self.decoder.blockSignals(False)

    def _fill_decoders(self, *_):
        protocol = self.protocol.currentData()
        previous = self.decoder.currentData()
        self.decoder.clear()
        self._decoder_rows = []
        for profile in getattr(self, "_catalog", []):
            if isinstance(profile, dict) and profile.get("protocol") == protocol:
                self._decoder_rows.append(profile)
                identifier = profile.get("id") or profile.get("decoder_id") or ""
                self.decoder.addItem(str(profile.get("label") or identifier), str(identifier))
        desired = self._preferred_template_id or previous
        selected = self.decoder.findData(str(desired)) if desired else -1
        if selected < 0 and self._original.get("source") in ("tcp", "udp"):
            selected = next((index for index, row in enumerate(self._decoder_rows)
                             if row.get("source") == self._original.get("source")), -1)
        if selected >= 0:
            self.decoder.setCurrentIndex(selected)
        self._preferred_template_id = self.decoder.currentData()
        self.decoder.setEnabled(self.decoder.count() > 0)

    def _apply_selected_template(self, *_):
        index = self.decoder.currentIndex()
        if not 0 <= index < len(self._decoder_rows):
            return
        template = self._decoder_rows[index]
        source = template.get("source")
        source_index = self.source.findData(source)
        if source_index >= 0:
            self.source.setCurrentIndex(source_index)
        if source in ("tcp", "udp"):
            self.host.setText(str(template.get("host") or "127.0.0.1"))
            self.port.setValue(int(template.get("port") or 0))
        elif source == "decoder":
            self.port.setValue(int(self._original.get("port") or 6000))

    def _set_devices(self, selected=None):
        self.device.clear()
        self._device_rows = []
        serial_counts = Counter(str(item.get("serial") or "").strip().casefold()
                                for item in self._devices if isinstance(item, dict)
                                and str(item.get("serial") or "").strip())
        for item in self._devices:
            if not isinstance(item, dict):
                continue
            index = item.get("index")
            serial = str(item.get("serial") or "").strip()
            stable_key = str(item.get("device_key") or "")
            key_is_valid = bool(self._stable_key_supported and
                                re.fullmatch(r"rtl:[0-9a-f]{64}", stable_key))
            if key_is_valid:
                selector = stable_key
                label = str(item.get("FriendlyName") or "RTL-SDR device")
                label += f" · stable USB identity {stable_key[-8:]}"
                if serial and serial_counts[serial.casefold()] != 1:
                    label += " · duplicate serial, stable identity selected"
            elif serial and re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", serial):
                selector = f"serial:{serial}"
                label = str(item.get("FriendlyName") or "RTL-SDR device") + f" · serial {serial}"
                if serial_counts[serial.casefold()] != 1:
                    label += " · duplicate serial; xng cannot start"
            elif type(index) is int and 0 <= index <= 255:
                selector = str(index)
                label = str(item.get("FriendlyName") or f"RTL-SDR device {index}") + " · no unique serial; xng cannot start"
            elif isinstance(index, str) and index.isdigit():
                selector = index
                label = str(item.get("FriendlyName") or f"RTL-SDR device {index}") + " · no unique serial; xng cannot start"
            else:
                continue
            self._device_rows.append(item)
            self.device.addItem(label, selector)
        if selected is not None:
            current = self.device.findData(str(selected))
            if current >= 0:
                self.device.setCurrentIndex(current)
            else:
                self.device.setEditText(str(selected))

    def set_editor_data(self, catalog):
        self._catalog = copy.deepcopy(catalog)
        self._fill_decoders()

    def _sync_source_controls(self, *_):
        managed = self.source.currentData() == "decoder"
        index = self.decoder.currentIndex()
        selected_row = self._decoder_rows[index] if 0 <= index < len(self._decoder_rows) else {}
        selected_is_managed = selected_row.get("source") == "decoder"
        if managed and not selected_is_managed:
            managed_index = next((position for position, row in enumerate(self._decoder_rows)
                                  if row.get("source") == "decoder"), -1)
            if managed_index >= 0:
                self.decoder.setCurrentIndex(managed_index)
                index = self.decoder.currentIndex()
                selected_row = self._decoder_rows[index] if 0 <= index < len(self._decoder_rows) else {}
        self.decoder.setEnabled(managed and self.decoder.count() > 0)
        self.device.setEnabled(managed and self.device.count() > 0)
        for control in (self.frequency, self.sample_rate, self.use_gain, self.gain, self.channels):
            control.setEnabled(managed)
        source = self.source.currentData()
        self.host.setEnabled(source in ("tcp", "tcp-listen", "udp"))
        self.port.setEnabled(source in ("tcp", "tcp-listen", "udp"))
        self.serial_port.setEnabled(source == "serial")
        self.baud_rate.setEnabled(source == "serial")
        self.ais_gps.setVisible(source == 'serial' and self.protocol.currentData() == 'ais')
        if source == "tcp-listen":
            self.host.setToolTip("Local address to accept the receiver connection on. Use 0.0.0.0 only when other devices must reach this computer.")
        elif source == "serial":
            self.host.setToolTip("")
        feed_allowed = selected_row.get("airframes_feed") is True
        if not feed_allowed:
            self.share.setChecked(False)
        self.share.setEnabled(feed_allowed)
        self.station.setEnabled(feed_allowed)
        self.share.setToolTip(
            "Airframes accepts this decoder's feed. Enable the source sharing and provide its station ID."
            if feed_allowed else "Airframes does not accept direct feeds from this decoder mode."
        )

    def _validate(self):
        if not self.name.text().strip():
            QMessageBox.warning(self, "Profile name required", "Enter a name for this radio source.")
            self.name.setFocus()
            return
        if (self.share.isEnabled() and self.share.isChecked()
                and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.station.text().strip())):
            QMessageBox.warning(self, "Station ID required",
                                "Enter a unique station ident for this feed (for example XX-YPPF-ACARS1).")
            self.station.setFocus()
            return
        if self.source.currentData() == "decoder" and self.decoder.count() == 0:
            QMessageBox.warning(self, "Decoder unavailable",
                                "No supported decoder is available for this radio protocol.")
            return
        if self.source.currentData() in ("tcp", "tcp-listen", "udp") and self.port.value() == 0:
            QMessageBox.warning(self, "Port required", "Enter the local TCP or UDP port used by the external decoder.")
            self.port.setFocus()
            return
        if self.source.currentData() == "decoder" and self.device.count() == 0:
            if not self.device.currentText().strip():
                QMessageBox.warning(self, "USB device unavailable",
                                    "Scan USB devices or enter a stable device key for this managed decoder.")
                return
        if self.source.currentData() == "serial" and not self._serial_port_path():
            QMessageBox.warning(self, "Serial device required", "Enter the USB serial port exposed by the receiver, such as COM3 or /dev/ttyUSB0.")
            self.serial_port.setFocus()
            return
        if self.source.currentData() == "serial":
            serial_port = self._serial_port_path()
            if not (re.fullmatch(r"(?i)COM[1-9][0-9]{0,2}", serial_port)
                    or re.fullmatch(r"/dev/(?:tty|cu\.)[A-Za-z0-9_.-]{1,80}", serial_port)
                    or re.fullmatch(r"/dev/serial/by-(?:id|path)/[A-Za-z0-9_.:+-]{1,200}", serial_port)):
                QMessageBox.warning(self, "Invalid serial port", "Use a port such as COM3 or /dev/ttyUSB0.")
                self.serial_port.setFocus()
                return
        if self.source.currentData() == "decoder":
            if self.frequency.value() <= 0:
                QMessageBox.warning(self, "Centre frequency required",
                                    "This decoder needs a centre frequency in hertz. Check the mode guidance and local band plan.")
                self.frequency.setFocus()
                return
            if self.sample_rate.value() % 24_000:
                QMessageBox.warning(self, "Unsupported sample rate",
                                    "Choose a sample rate that is a multiple of 24,000 samples per second.")
                self.sample_rate.setFocus()
                return
        try:
            self.profile()
        except ValueError as error:
            QMessageBox.warning(self, "Check radio settings", str(error))
            self.channels.setFocus()
            return
        self.accept()

    def profile(self):
        frequencies = []
        for item in self.channels.text().split(","):
            value = item.strip()
            if not value:
                continue
            if not value.isdigit() or not 100_000 <= int(value) <= 2_000_000_000:
                raise ValueError("Enter channel frequencies in Hz from 100000 to 2000000000.")
            frequencies.append(int(value))
        if len(frequencies) > 32:
            raise ValueError("Enter no more than 32 channel frequencies.")
        result = {
            "name": self.name.text().strip(),
            "protocol": str(self.protocol.currentData() or ""),
            "source": str(self.source.currentData() or "decoder"),
            "host": self.host.text().strip(),
            "port": self.port.value() if self.source.currentData() != "serial" else None,
            "frequency_hz": self.frequency.value() or None,
            "sample_rate": self.sample_rate.value(),
            "gain": self.gain.value() if self.use_gain.isChecked() else None,
            "channels": frequencies or ([self.frequency.value()] if self.frequency.value() > 0 else []),
            "station_id": self.station.text().strip(),
            "enabled": self.enabled.isChecked(),
            "share": self.share.isChecked(),
        }
        if result["source"] == "decoder":
            result["decoder_id"] = (self._decoder_rows[self.decoder.currentIndex()].get("decoder_id")
                                    if 0 <= self.decoder.currentIndex() < len(self._decoder_rows)
                                    else self.decoder.currentData())
            selected_index = self.device.currentIndex()
            device = (self._device_rows[selected_index]
                      if 0 <= selected_index < len(self._device_rows) else {})
            stable_key = str(device.get("device_key") or "")
            if (self._stable_key_supported and re.fullmatch(r"rtl:[0-9a-f]{64}", stable_key)):
                result["device_key"] = stable_key
                serial = str(device.get("serial") or "").strip()
                if serial and re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", serial):
                    result["device_index"] = f"serial:{serial}"
                else:
                    index = device.get("index")
                    result["device_index"] = int(str(index)) if str(index).isdecimal() else None
            else:
                value = self.device.currentData()
                if value is None:
                    value = self.device.currentText().strip()
                value = str(value).strip() if value is not None else ""
                if self._stable_key_supported and re.fullmatch(r"rtl:[0-9a-f]{64}", value):
                    result["device_key"] = value
                    result["device_index"] = None
                else:
                    result["device_key"] = None
                    result["device_index"] = int(value) if value.isdigit() else value or None
        elif result["source"] == "serial":
            result["serial_port"] = self._serial_port_path()
            result["baud_rate"] = int(self.baud_rate.currentData())
            if result['protocol'] == 'ais' and self.ais_gps.isChecked():
                result['ais_gps'] = True
            result["decoder_id"] = None
            result["device_key"] = None
            result["device_index"] = None
        else:
            result["decoder_id"] = None
            result["device_key"] = None
            result["device_index"] = None
        return result


class AirframesDialog(QDialog):
    """Configure Airframes lookup/sharing and multiple auxiliary radio sources."""

    stateChanged = Signal(object)
    aircraftSelected = Signal(str)

    def __init__(self, invoke, parent=None):
        super().__init__(parent)
        self.invoke = invoke
        self._state = {}
        self._profiles = []
        self._catalog = []
        self._devices = []
        self._serial_ports = []
        self._visible = False
        self.setWindowTitle("OmniRadar · Receivers and decoders")
        self.setMinimumSize(640, 440)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.setAccessibleName("Airframes and radio source settings")
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(self.tabs)
        layout.addWidget(area)
        self._make_airframes_tab()
        self._make_sources_tab()
        self._make_reports_tab()
        controls = QHBoxLayout()
        controls.addWidget(self.start_button)
        controls.addWidget(self.stop_button)
        layout.addLayout(controls)
        self.status = _label("")
        self.status.setAccessibleName("Airframes connection and source status")
        layout.addWidget(self.status)
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(3000)
        self._status_timer.timeout.connect(self.refresh_status)

    def _make_airframes_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(_label("Share supported live radio feeds with Airframes and look up matching aircraft information. Public lookups may work without an API key; account-specific access may require one."))
        self.share_enabled = QCheckBox("Share enabled live radio sources with Airframes")
        self.share_enabled.setAccessibleName("Enable Airframes data sharing")
        layout.addWidget(self.share_enabled)
        self.lookup_enabled = QCheckBox("Look up matching Airframes aircraft information (API key optional)")
        self.lookup_enabled.setAccessibleName("Enable Airframes aircraft information lookup")
        layout.addWidget(self.lookup_enabled)
        form = QFormLayout()
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setMaxLength(4096)
        self.api_key.setPlaceholderText("Optional · blank keeps the securely saved key")
        self.api_key.setAccessibleName("Airframes API key")
        form.addRow("Optional read-only API key", self.api_key)
        layout.addLayout(form)
        self.key_state = _label("No API key saved. Public lookups may work anonymously; account-specific data or entitlements may require a key.")
        layout.addWidget(self.key_state)
        self.remove_key = QPushButton("Remove saved API key")
        self.remove_key.clicked.connect(self._remove_api_key)
        layout.addWidget(self.remove_key)
        self.browse_catalog = QPushButton("Browse Airframes API data…")
        self.browse_catalog.clicked.connect(self._browse_catalog)
        layout.addWidget(self.browse_catalog)
        links = QHBoxLayout()
        for title, url in (("Airframes dashboard", _AIRFRAMES_HOME),
                           ("Claim this station", _AIRFRAMES_CLAIM),
                           ("Airframes API keys", _AIRFRAMES_API_KEYS),
                           ("Feed documentation", _AIRFRAMES_DOCS)):
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, target=url: QDesktopServices.openUrl(QUrl(target)))
            links.addWidget(button)
        layout.addLayout(links)
        self.settings_note = _label(
            "The API key is stored through Windows' protected credential storage. "
            "Aircraft lookups use ICAO address and remain labelled Airframes details. "
            "A station appears after its first real transmission; claim it from the same public IP used by the feeder."
        )
        layout.addWidget(self.settings_note)
        buttons = QHBoxLayout()
        self.save_airframes = QPushButton("Save Airframes settings")
        self.save_airframes.clicked.connect(self._save_airframes)
        self.start_button = QPushButton("Start radio sources")
        self.start_button.clicked.connect(lambda: self._action("/api/airframes/start", {}))
        self.stop_button = QPushButton("Stop radio sources")
        self.stop_button.clicked.connect(lambda: self._action("/api/airframes/stop", {}))
        buttons.addWidget(self.save_airframes)
        layout.addLayout(buttons)
        self.tabs.addTab(page, "Airframes")

    def _make_sources_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(_label('Additional receivers · Add up to eight sources. Air and sea can run together on separate devices. Local reception does not require an account.'))
        presets = QHBoxLayout()
        for title, protocol, source in (('Add air · ADS-B', 'adsb', 'decoder'), ('Add sea · AIS', 'ais', 'decoder'),
                                        ('Add AIS serial', 'ais', 'serial')):
            add = QPushButton(title)
            add.clicked.connect(lambda checked=False, mode=protocol, transport=source: self._add_profile(mode, transport))
            presets.addWidget(add)
        layout.addLayout(presets)
        self.source_table = QTableWidget(0, 6)
        self.source_table.setHorizontalHeaderLabels(
            ["Profile", "Protocol", "Device / input", "Airframes station", "Sharing", "State"]
        )
        self.source_table.setAccessibleName("Radio sources and Airframes feed status")
        self.source_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.source_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.source_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.source_table.horizontalHeader().setStretchLastSection(True)
        self.source_table.setColumnWidth(2, 128)
        self.source_table.setColumnWidth(3, 142)
        layout.addWidget(self.source_table, 1)
        buttons = QHBoxLayout()
        self.add_profile = QPushButton("Add any source…")
        self.edit_profile = QPushButton("Edit source")
        self.remove_profile = QPushButton("Remove source")
        self.scan_devices = QPushButton("Scan USB radios")
        self.scan_serial_ports = QPushButton("Scan USB serial ports")
        for button in (self.add_profile, self.edit_profile, self.remove_profile,
                       self.scan_devices, self.scan_serial_ports):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        layout.addWidget(_label(
            "Use Add any source to assign a supported SDR decoder, select a detected USB serial receiver, or connect an existing TCP or UDP output. "
            "Each USB device can run one decoder profile at a time. xng requires a unique USB serial; devices "
            "with blank or duplicate serials cannot start an xng profile."
        ))
        self.add_profile.clicked.connect(lambda: self._add_profile())
        self.edit_profile.clicked.connect(self._edit_profile)
        self.remove_profile.clicked.connect(self._remove_profile)
        self.scan_devices.clicked.connect(lambda: self._action("/api/airframes/devices", None, devices=True))
        self.scan_serial_ports.clicked.connect(
            lambda: self._action("/api/airframes/serial-ports", None, serial_ports=True))
        self.source_table.currentCellChanged.connect(self._select_profile)
        self.tabs.addTab(page, "Radio sources")

    def _make_reports_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(_label(
            "Recent decoded reports received by your local radio sources. ACARS text, AIS vessel reports, "
            "radiosonde reports and other decoder output stay in this program unless you enable sharing."
        ))
        self.report_table = QTableWidget(0, 6)
        self.report_table.setHorizontalHeaderLabels(
            ["Received", "Protocol", "Aircraft / vessel", "Type", "Position", "Decoded data"]
        )
        self.report_table.setAccessibleName("Locally decoded radio reports")
        self.report_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.report_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.report_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.report_table.setWordWrap(True)
        self.report_table.horizontalHeader().setStretchLastSection(True)
        self.report_table.cellDoubleClicked.connect(self._open_report_aircraft)
        layout.addWidget(self.report_table, 1)
        self.refresh_reports = QPushButton("Refresh decoded reports")
        self.refresh_reports.clicked.connect(self.refresh_status)
        layout.addWidget(self.refresh_reports)
        self.tabs.addTab(page, "Decoded reports")

    def refresh(self):
        self.invoke("/api/airframes", None, self._loaded)

    def refresh_status(self):
        if self.isVisible():
            self.invoke("/api/airframes/status", None, self._status_loaded)

    def _status_loaded(self, result, error=None):
        if not self._visible or error or not isinstance(result, dict):
            return
        status = result["status"] if isinstance(result.get("status"), dict) else {}
        sharing = result["sharing"] if isinstance(result.get("sharing"), dict) else {}
        self._render_profiles(status.get("profiles") or [])
        self._render_reports(status.get("messages"))
        self.status.setText(self._status_text(status, sharing))

    def _loaded(self, result, error=None):
        if not self._visible:
            return
        if error:
            self.status.setText("Airframes status unavailable. " + str(error))
            return
        if not isinstance(result, dict):
            self.status.setText("Airframes returned unreadable settings.")
            return
        self._state = result
        settings = result["settings"] if isinstance(result.get("settings"), dict) else {}
        self._profiles = copy.deepcopy(result.get("profiles") or [])
        self._catalog = copy.deepcopy(result.get("catalog") or [])
        self.share_enabled.setChecked(bool(settings.get("share_enabled")))
        self.lookup_enabled.setChecked(bool(settings.get("lookup_enabled")))
        self.api_key.clear()
        self.api_key.setPlaceholderText(
            "Optional · blank keeps the securely saved key" if settings.get("has_api_key")
            else "Optional · public lookups may work without a key"
        )
        self.key_state.setText("An Airframes API key is saved securely." if settings.get("has_api_key")
                               else "No API key saved. Public lookups may work anonymously; account-specific data or entitlements may require a key.")
        self.remove_key.setEnabled(bool(settings.get("has_api_key")))
        status = result["status"] if isinstance(result.get("status"), dict) else {}
        profiles = status.get("profiles") if isinstance(status.get("profiles"), list) else []
        self._render_profiles(profiles)
        self._render_reports(status.get("messages"))
        sharing = result["sharing"] if isinstance(result.get("sharing"), dict) else {}
        self.status.setText(self._status_text(status, sharing))
        self.stateChanged.emit(copy.deepcopy(result))

    @staticmethod
    def _status_text(status, sharing):
        parts = [f"Radio sources {'running' if status.get('running') else 'stopped'}."]
        if sharing:
            state = str(sharing.get("state") or "unavailable")
            parts.append(f"Airframes upload {state}: {sharing.get('sent', 0)} sent, "
                         f"{sharing.get('queued', 0)} queued, {sharing.get('errors', 0)} errors, "
                         f"{sharing.get('dropped', 0)} dropped.")
            if sharing.get("last_error"):
                parts.append(str(sharing["last_error"])[:200])
        if status.get("error"):
            parts.append(str(status["error"])[:240])
        return " ".join(parts)

    @staticmethod
    def _report_text(value, limit=4000):
        if isinstance(value, (dict, list)):
            value = str(value)
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            return ""
        return " ".join(str(value).replace("\x00", " ").split())[:limit]

    def _render_reports(self, messages):
        rows = [item for item in messages if isinstance(item, dict)][-100:] if isinstance(messages, list) else []
        self.report_table.setRowCount(0)
        for message in reversed(rows):
            stamp = message.get("received_at") or message.get("timestamp")
            if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
                received = datetime.fromtimestamp(stamp).astimezone().strftime("%Y-%m-%d %H:%M:%S")
            elif isinstance(stamp, str):
                received = stamp[:40]
            else:
                received = "Time unavailable"
            protocol = self._report_text(message.get("protocol") or "unknown", 24).upper()
            identity = " · ".join(text for text in (
                self._report_text(message.get("name") or message.get("vessel_name"), 80),
                self._report_text(message.get("registration") or message.get("callsign"), 40),
                self._report_text(message.get("icao") or message.get("mmsi"), 16),
            ) if text)
            kind = self._report_text(message.get("message_type") or message.get("type") or "", 80)
            latitude, longitude = message.get("latitude"), message.get("longitude")
            position = (f"{latitude:.5f}, {longitude:.5f}"
                        if isinstance(latitude, (int, float)) and not isinstance(latitude, bool)
                        and isinstance(longitude, (int, float)) and not isinstance(longitude, bool)
                        else "")
            decoder_data = message.get("decoder_data")
            decoded = message.get("text") or message.get("sentence") or message.get("raw") or ""
            if not decoded and isinstance(decoder_data, dict):
                decoded = (decoder_data.get("text") or decoder_data.get("message")
                           or decoder_data.get("sentence") or decoder_data.get("nmea")
                           or decoder_data.get("raw") or "")
            if not decoded:
                decoded = " · ".join(self._report_text(message.get(key), 100) for key in
                                     ("flight", "altitude_ft", "speed", "track", "frequency")
                                     if message.get(key) is not None)
            values = (received, protocol, identity or "No identity decoded", kind or "Report", position,
                      self._report_text(decoded) or "No text payload")
            row = self.report_table.rowCount()
            self.report_table.insertRow(row)
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, str(message.get("icao") or "").upper())
                self.report_table.setItem(row, column, cell)
        self.report_table.resizeRowsToContents()

    def _open_report_aircraft(self, row, _column):
        item = self.report_table.item(row, 0)
        icao = item.data(Qt.ItemDataRole.UserRole) if item else ""
        if isinstance(icao, str) and re.fullmatch(r"[0-9A-F]{6}", icao):
            self.aircraftSelected.emit(icao)

    def _render_profiles(self, statuses):
        by_id = {str(item.get("id")): item for item in statuses if isinstance(item, dict)}
        previous_index = self._selected_profile_index()
        previous_id = (self._profiles[previous_index].get("id")
                       if 0 <= previous_index < len(self._profiles)
                       and isinstance(self._profiles[previous_index], dict) else None)
        self.source_table.setRowCount(0)
        selected_row = -1
        for profile in self._profiles:
            if not isinstance(profile, dict):
                continue
            status = by_id.get(str(profile.get("id")), {})
            title = str(profile.get("name") or profile.get("id") or "Radio source")
            protocol = str(profile.get("protocol") or "unknown").upper()
            source = str(profile.get("source") or "decoder")
            device = profile.get("device_index")
            stable_key = profile.get("device_key")
            input_text = (f"USB stable identity · {str(stable_key)[-8:]}" if stable_key else
                          f"USB {device}" if device is not None else (
                f"{source.upper()} {profile.get('host', '')}:{profile.get('port', '')}" if source != "decoder"
                else str(profile.get("decoder_id") or "managed decoder")))
            station_id = str(profile.get("station_id") or "Not set")
            shared = "Enabled" if profile.get("share") else "Off"
            run_state = "Disabled" if not profile.get("enabled") else str(status.get("state") or "Stopped")
            if status and profile.get("enabled"):
                run_state += (f" · {status.get('received', 0)} received / "
                              f"{status.get('accepted', 0)} accepted / "
                              f"{status.get('rejected', 0)} rejected")
            if status.get("error"):
                run_state = str(status["error"])[:160]
            row = self.source_table.rowCount()
            self.source_table.insertRow(row)
            values = (title, protocol, input_text, station_id, shared, run_state)
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.source_table.setItem(row, column, cell)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, str(profile.get("id") or ""))
            if profile.get("selected"):
                selected_row = row
            elif selected_row < 0 and profile.get("id") == previous_id:
                selected_row = row
        if selected_row >= 0:
            self.source_table.selectRow(selected_row)
        self._select_profile()

    def _selected_profile_index(self):
        row = self.source_table.currentRow()
        item = self.source_table.item(row, 0) if row >= 0 else None
        selected_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        return next((i for i, p in enumerate(self._profiles)
                     if isinstance(p, dict) and p.get("id") == selected_id), -1)

    def _devices_loaded(self, result, error=None):
        if not self._visible:
            return
        if error:
            self.status.setText("USB device scan failed. " + str(error))
            return
        if not isinstance(result, dict):
            self.status.setText("USB device scan returned unreadable data.")
            return
        self._devices = list(result.get("devices") or [])
        self._stable_key_supported = result.get("stable_key_supported") is True
        if result.get("error"):
            self.status.setText(str(result["error"]))
        else:
            self.status.setText(f"Found {len(self._devices)} RTL-SDR device(s).")

    def _serial_ports_loaded(self, result, error=None):
        if not self._visible:
            return
        if error:
            self.status.setText("Serial port scan failed. " + str(error))
            return
        if not isinstance(result, dict):
            self.status.setText("Serial port scan returned unreadable data.")
            return
        self._serial_ports = [item for item in result.get("serial_ports", [])
                              if isinstance(item, dict)]
        self.status.setText(f"Found {len(self._serial_ports)} USB serial port(s).")

    def _select_profile(self, *_):
        enabled = self._selected_profile_index() >= 0
        self.edit_profile.setEnabled(enabled)
        self.remove_profile.setEnabled(enabled)

    def _add_profile(self, protocol=None, source='decoder'):
        if len(self._profiles) >= 8:
            self.status.setText('All eight source slots are in use. Edit or remove a source first.')
            return
        preset = {'protocol': protocol, 'source': source, 'name': f'{protocol.upper()} {len(self._profiles) + 1}',
                  'enabled': True, 'share': False} if protocol else None
        editor = RadioProfileDialog(profile=preset, catalog=self._catalog, devices=self._devices, parent=self,
                                    stable_key_supported=self._stable_key_supported,
                                    serial_ports=self._serial_ports)
        if editor.exec() != QDialog.DialogCode.Accepted:
            return
        profile = editor.profile()
        profile["id"] = str(uuid.uuid4())
        self._profiles.append(profile)
        self._save_profiles()

    def _edit_profile(self):
        index = self._selected_profile_index()
        if index < 0:
            return
        editor = RadioProfileDialog(self._profiles[index], self._catalog, self._devices, self,
                                    stable_key_supported=self._stable_key_supported,
                                    serial_ports=self._serial_ports)
        if editor.exec() != QDialog.DialogCode.Accepted:
            return
        profile = editor.profile()
        profile["id"] = self._profiles[index].get("id")
        self._profiles[index] = profile
        self._save_profiles()

    def _remove_profile(self):
        index = self._selected_profile_index()
        if index < 0:
            return
        self._profiles.pop(index)
        self._save_profiles()

    def _save_profiles(self):
        self._action("/api/airframes", {"profiles": self._profiles})

    def _remove_api_key(self):
        self.api_key.clear()
        self._action("/api/airframes", {"lookup_enabled": False, "api_key": ""})

    def _browse_catalog(self):
        from .native_airframes_catalog import AirframesCatalogDialog
        dialog = AirframesCatalogDialog(self.invoke, self)
        dialog.exec()
        dialog.deleteLater()

    def _save_airframes(self):
        data: dict[str, bool | str] = {"share_enabled": self.share_enabled.isChecked(),
                                      "lookup_enabled": self.lookup_enabled.isChecked()}
        if self.api_key.text():
            data["api_key"] = self.api_key.text()
        self._action("/api/airframes", data, clear_key=bool(data.get("api_key")))

    def _action(self, path, data, *, devices=False, serial_ports=False, clear_key=False):
        self.invoke(path, data, self._action_done(devices=devices, serial_ports=serial_ports,
                                                  clear_key=clear_key))

    def _action_done(self, *, devices=False, serial_ports=False, clear_key=False):
        def done(result, error=None):
            if not self._visible:
                return
            if devices:
                self._devices_loaded(result, error)
                return
            if serial_ports:
                self._serial_ports_loaded(result, error)
                return
            if error:
                self.status.setText("Airframes settings were not saved. " + str(error))
                return
            if clear_key:
                self.api_key.clear()
            self.status.setText("Airframes settings saved.")
            self.refresh()
        return done

    def showEvent(self, event):
        super().showEvent(event)
        self._visible = True
        self.refresh()
        self.refresh_status()
        self._status_timer.start()

    def hideEvent(self, event):
        self._visible = False
        self._status_timer.stop()
        super().hideEvent(event)
