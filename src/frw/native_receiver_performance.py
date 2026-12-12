"""Native receiver performance and health views for the desktop application."""
from __future__ import annotations

import math
import time
from typing import TypeGuard

from PySide6.QtCore import QPointF, QRectF, Qt, QSize, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QLabel, QLineEdit, QPushButton, QSizePolicy,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from .receiver_hardware import planefinder_client_dashboard_url, status_for_input


_TEXT = "#dce8ef"
_MUTED = "#9cb2c1"
_PANEL = "#142635"
_GRID = "#2a4254"
_ACCENT = "#79dbc8"
_BLUE = "#73b5f5"


def _safe_number(value: object) -> TypeGuard[float | int]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _format_rate(value):
    if not _safe_number(value):
        return "Unavailable"
    return f"{value:,.1f}/s"


class _MetricCard(QFrame):
    def __init__(self, title, value="Waiting for receiver data", parent=None):
        super().__init__(parent)
        self.setObjectName("receiverMetricCard")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)
        self.title = QLabel(title)
        self.title.setObjectName("receiverMetricTitle")
        self.value = QLabel(value)
        self.value.setObjectName("receiverMetricValue")
        self.value.setWordWrap(True)
        self.value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.value.setAccessibleName(title + " value")
        layout.addWidget(self.title)
        layout.addWidget(self.value)
        self.setMinimumWidth(145)


class TrafficHistoryChart(QWidget):
    """Two readable 24-hour traffic traces backed by sampled receiver history."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.samples = []
        self.setMinimumHeight(326)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("24-hour receiver traffic chart")
        self.setAccessibleDescription("Waiting for measured 24-hour aircraft, Mode S, Mode A/C and message-volume history.")

    def sizeHint(self):
        return QSize(540, 326)

    def set_samples(self, samples):
        now = time.time()
        valid = []
        for sample in samples or []:
            if not isinstance(sample, dict):
                continue
            stamp = sample.get("t", sample.get("time"))
            if not _safe_number(stamp) or not now - 86400 <= stamp <= now + 120:
                continue
            valid.append(dict(sample, t=stamp))
        self.samples = sorted(valid, key=lambda item: item['t'])[-1440:]
        if self.samples:
            most_recent = now - self.samples[-1]['t']
            stamps = [item['t'] for item in self.samples]
            gaps = sum(1 for left, right in zip(stamps, stamps[1:]) if right - left > 90)
            message = (f"{len(self.samples)} measured time buckets in the last 24 hours. "
                       f"Newest bucket is {max(0, most_recent):.0f} seconds old. "
                       f"{gaps} gaps between observed buckets. Missing buckets are not filled.")
        else:
            message = "No receiver traffic history is available for the last 24 hours."
        self.setAccessibleDescription(message + " Each series has its own vertical scale.")
        self.update()

    @staticmethod
    def _value(sample, key):
        value = sample.get(key)
        return float(value) if _safe_number(value) and value >= 0 else None

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(_PANEL))
        painter.setFont(QFont("Segoe UI", 9))
        now = time.time()
        left, right = 76.0, max(110.0, float(self.width() - 18))
        top, bottom = 27.0, float(self.height() - 27)
        message_points: dict[str, list[tuple[float, float, float]]] = {
            key: [] for key in ("mode_s", "mode_ac", "aircraft", "input_bytes")}
        for sample in self.samples:
            stamp = sample['t']
            x = right - max(0, min(86400, now - stamp)) / 86400 * (right - left)
            for key in message_points:
                value = self._value(sample, key)
                if value is not None:
                    message_points[key].append((stamp, x, value))
        band_height = (bottom - top) / 4
        for index, (key, label, color) in enumerate((
            ("mode_s", "Mode S", _ACCENT),
            ("mode_ac", "Mode A/C", "#e7b36d"),
            ("aircraft", "Aircraft", _BLUE),
            ("input_bytes", "Data bytes", "#d1a8ee"),
        )):
            rect = QRectF(left, top + band_height * index, right-left, band_height-4)
            self._draw_series(painter, rect, message_points[key], label, color)
        painter.setPen(QColor(_MUTED))
        painter.drawText(QRectF(left, bottom+6, right-left, 18),
                         Qt.AlignmentFlag.AlignLeft, "24 hours ago")
        painter.drawText(QRectF(right-40, bottom+6, 40, 18),
                         Qt.AlignmentFlag.AlignRight, "Now")
        painter.end()

    @staticmethod
    def _draw_series(painter, rect, points, label, color):
        painter.setPen(QPen(QColor(_GRID), 1))
        painter.drawLine(QPointF(rect.left(), rect.bottom()), QPointF(rect.right(), rect.bottom()))
        painter.drawLine(QPointF(rect.left(), rect.top()), QPointF(rect.left(), rect.bottom()))
        painter.setPen(QColor(_TEXT))
        painter.drawText(QRectF(5, rect.center().y()-12, 66, 24),
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)
        if not points:
            painter.setPen(QColor(_MUTED))
            painter.drawText(rect.adjusted(8, 0, -8, 0),
                             Qt.AlignmentFlag.AlignCenter, "Waiting for samples")
            return
        maximum = max(value for _stamp, _x, value in points)
        upper = max(1.0, maximum * 1.12)
        painter.setPen(QColor(_MUTED))
        painter.drawText(QRectF(5, rect.top()-2, 66, 18),
                         Qt.AlignmentFlag.AlignRight, f"{maximum:,.0f}")
        painter.setPen(QPen(QColor(color), 2))
        previous = None
        for stamp, x, value in points:
            point = QPointF(x, rect.bottom() - value / upper * rect.height())
            if previous is not None and stamp - previous[0] <= 90:
                painter.drawLine(previous[1], point)
            else:
                painter.drawPoint(point)
            previous = (stamp, point)


class NativeReceiverPerformance(QWidget):
    """A status-driven, hardware-honest receiver performance panel.

    Call update_status with the same receiver snapshot used by the native pages.
    Missing health metrics remain explicitly unavailable until the runtime has
    a measured value for that receiver.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.status = None
        self.setObjectName("nativeReceiverPerformance")
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 18)
        root.setSpacing(14)

        heading = QLabel("Receiver performance")
        heading.setObjectName("pageTitle")
        root.addWidget(heading)
        self.state_label = QLabel("Waiting for receiver status…")
        self.state_label.setWordWrap(True)
        self.state_label.setAccessibleName("Receiver performance status")
        root.addWidget(self.state_label)

        metrics = QGridLayout()
        metrics.setHorizontalSpacing(10)
        metrics.setVerticalSpacing(10)
        self.mode_s_card = _MetricCard("Mode S messages")
        self.mode_ac_card = _MetricCard("Mode A/C messages")
        self.bandwidth_card = _MetricCard("Input stream rate")
        self.bandwidth_card.value.setToolTip(
            "Measured input bytes per second at the selected receiver boundary. This is not RF bandwidth."
        )
        self.bandwidth_card.setAccessibleDescription(
            "Measured input stream bytes per second at this input's receiver boundary. This is not RF bandwidth."
        )
        self.accepted_card = _MetricCard("Accepted Mode S messages")
        self.metrics = (self.mode_s_card, self.mode_ac_card, self.bandwidth_card, self.accepted_card)
        for index, card in enumerate(self.metrics):
            metrics.addWidget(card, index // 2, index % 2)
        root.addLayout(metrics)

        self.df_group = QFrame()
        self.df_group.setObjectName("receiverPerformanceSection")
        df_layout = QVBoxLayout(self.df_group)
        df_layout.setContentsMargins(14, 12, 14, 12)
        df_layout.setSpacing(8)
        self.df_title = QLabel("Message types")
        self.df_title.setObjectName("sectionTitle")
        self.df_title.setAccessibleName("Downlink format message breakdown")
        df_layout.addWidget(self.df_title)
        self.df_table = QTableWidget(0, 3)
        self.df_table.setHorizontalHeaderLabels(["Type", "Messages", "Share"])
        self.df_table.setAccessibleName("Downlink format message counts")
        self.df_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.df_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.df_table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.df_table.verticalHeader().setVisible(False)
        self.df_table.horizontalHeader().setStretchLastSection(True)
        self.df_table.setMaximumHeight(188)
        df_layout.addWidget(self.df_table)
        self.df_note = QLabel("Waiting for per-message type counts.")
        self.df_note.setWordWrap(True)
        self.df_note.setAccessibleName("Message type breakdown availability")
        df_layout.addWidget(self.df_note)
        root.addWidget(self.df_group)

        self.traffic_section = QFrame()
        self.traffic_section.setObjectName("receiverPerformanceSection")
        traffic_layout = QVBoxLayout(self.traffic_section)
        traffic_layout.setContentsMargins(14, 12, 14, 12)
        traffic_layout.setSpacing(8)
        self.traffic_title = QLabel("Traffic over the last 24 hours")
        self.traffic_title.setObjectName("sectionTitle")
        traffic_layout.addWidget(self.traffic_title)
        self.traffic_chart = TrafficHistoryChart()
        traffic_layout.addWidget(self.traffic_chart)
        self.traffic_text = QLabel("No receiver traffic history is available.")
        self.traffic_text.setWordWrap(True)
        self.traffic_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.traffic_text.setAccessibleName("24-hour traffic history summary")
        traffic_layout.addWidget(self.traffic_text)
        root.addWidget(self.traffic_section)

        self.health_section = QFrame()
        self.health_section.setObjectName("receiverPerformanceSection")
        health_layout = QVBoxLayout(self.health_section)
        health_layout.setContentsMargins(14, 12, 14, 12)
        health_layout.setSpacing(8)
        self.health_title = QLabel("Receiver health")
        self.health_title.setObjectName("sectionTitle")
        health_layout.addWidget(self.health_title)
        self.health_status = QLabel("Waiting for receiver health data.")
        self.health_status.setWordWrap(True)
        self.health_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.health_status.setAccessibleName("Receiver health status")
        health_layout.addWidget(self.health_status)
        self.health_grid = QGridLayout()
        self.health_grid.setHorizontalSpacing(20)
        self.health_grid.setVerticalSpacing(8)
        self.health_fields = {}
        for row, (key, label) in enumerate((
            ("gps", "GPS / timing"),
            ("power", "Power"),
            ("survey", "Antenna survey"),
        )):
            title = QLabel(label)
            value = QLabel("Not reported by this receiver")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setAccessibleName(label + " information")
            self.health_fields[key] = value
            self.health_grid.addWidget(title, row, 0, Qt.AlignmentFlag.AlignTop)
            self.health_grid.addWidget(value, row, 1)
        health_layout.addLayout(self.health_grid)
        self.client_dashboard_heading = QLabel("Plane Finder client dashboard")
        self.client_dashboard_heading.setObjectName("sectionSubtitle")
        health_layout.addWidget(self.client_dashboard_heading)
        dashboard_note = QLabel(
            "Open the local client dashboard on this computer or enter the host running the Plane Finder client. "
            "GPS survey controls are available only for supported Plane Finder Radar hardware."
        )
        dashboard_note.setWordWrap(True)
        health_layout.addWidget(dashboard_note)
        self.dashboard_host = QLineEdit("127.0.0.1")
        self.dashboard_host.setAccessibleName("Plane Finder client dashboard host")
        self.dashboard_host.setClearButtonEnabled(True)
        self.dashboard_button = QPushButton("Open Plane Finder client dashboard")
        self.dashboard_button.clicked.connect(self.open_client_dashboard)
        self.dashboard_button.setAccessibleDescription(
            "Open the operator-provided Plane Finder client dashboard using its documented local web port."
        )
        dashboard_row = QGridLayout()
        dashboard_row.addWidget(self.dashboard_host, 0, 0)
        dashboard_row.addWidget(self.dashboard_button, 0, 1)
        health_layout.addLayout(dashboard_row)
        self.dashboard_status = QLabel("")
        self.dashboard_status.setWordWrap(True)
        self.dashboard_status.setAccessibleName("Plane Finder dashboard opening status")
        health_layout.addWidget(self.dashboard_status)
        root.addWidget(self.health_section)
        root.addStretch(1)
        self._set_unavailable()

    def _set_unavailable(self):
        for card in self.metrics:
            card.value.setText("Waiting for receiver data")
        self.df_table.setRowCount(0)
        self.df_note.setText("Waiting for per-message type counts.")
        self.traffic_chart.set_samples([])
        self.traffic_text.setText("No receiver traffic history is available.")
        self.health_status.setText("Waiting for receiver health data.")
        for field in self.health_fields.values():
            field.setText("Not reported by this receiver")

    @staticmethod
    def _rate(quality, count_key, rate_key):
        rates = quality.get("message_rates")
        if isinstance(rates, dict):
            rate = rates.get(count_key)
            if _safe_number(rate):
                return _format_rate(rate)
            if quality.get("measurement_observed") is False:
                return "No input measured in the last 60 s"
            return "Unavailable"
        rate = quality.get(rate_key)
        if _safe_number(rate):
            return _format_rate(rate)
        count = quality.get(count_key)
        seconds = quality.get("seconds")
        if _safe_number(count) and _safe_number(seconds) and seconds > 0:
            return _format_rate(count / min(seconds, 60))
        return "Unavailable"

    def _set_df_counts(self, quality):
        counts = quality.get("df_counts_60s") or quality.get("df_counts")
        if not isinstance(counts, dict) or not counts:
            self.df_table.setRowCount(0)
            self.df_note.setText("Per-message downlink format counts are unavailable for this input.")
            return
        rows = []
        for key, count in counts.items():
            if not _safe_number(count) or count < 0:
                continue
            label = str(key).strip()
            if label.isdigit():
                label = "DF " + label
            elif label.upper().startswith("DF") and label[2:].isdigit():
                label = "DF " + label[2:]
            rows.append((label[:32], int(count)))
        rows.sort(key=lambda item: (-item[1], item[0]))
        total = sum(count for _label, count in rows)
        self.df_table.setRowCount(len(rows))
        for index, (label, count) in enumerate(rows):
            share = 100 * count / total if total else 0
            for column, text in enumerate((label, f"{count:,}", f"{share:.1f}%")):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.df_table.setItem(index, column, item)
        self.df_note.setText(f"{total:,} classified messages in the current sample.")

    def _set_history(self, history):
        history_status = history if isinstance(history, dict) else {}
        if isinstance(history, dict):
            history = history.get("points")
        history = history if isinstance(history, list) else []
        self.traffic_chart.set_samples(history)
        if not history:
            if history_status.get("history_enabled") is False:
                self.traffic_text.setText(
                    "24-hour traffic history is unavailable because receiver history is disabled."
                )
            else:
                self.traffic_text.setText("No receiver traffic history is available for the last 24 hours.")
            return
        valid = [sample for sample in self.traffic_chart.samples
                 if any(_safe_number(sample.get(key))
                        for key in ("mode_s", "mode_ac", "input_bytes", "aircraft"))]
        if not valid:
            self.traffic_text.setText("No traffic measurements are available in this period.")
            return
        def volume_summary(key, label, unit):
            values = [sample[key] for sample in valid if _safe_number(sample.get(key))]
            if not values:
                return f"{label}: unavailable"
            return f"{label}: {sum(values):,.0f} {unit} across {len(values)} measurements"

        newest_aircraft = valid[-1].get("aircraft")
        latest_aircraft = newest_aircraft if _safe_number(newest_aircraft) else None
        aircraft_text = ("Aircraft in the newest sampled bucket: unavailable."
                         if latest_aircraft is None else
                         f"Aircraft in the newest sampled bucket: {latest_aircraft:,.0f}.")
        self.traffic_text.setText(
            f"{volume_summary('mode_s', 'Mode S', 'frames')}. "
            f"{volume_summary('mode_ac', 'Mode A/C', 'frames')}. "
            f"{volume_summary('input_bytes', 'Input data', 'bytes')}. "
            f"{aircraft_text} {len(valid)} observed buckets."
        )

    @staticmethod
    def _health_value(data, key):
        value = data.get(key)
        if isinstance(value, dict):
            text = value.get("value")
            detail = value.get("message") or value.get("source")
            if text is None:
                return str(detail or "Not reported by this input")
            return f"{text}" + (f" · {detail}" if detail else "")
        if value is None:
            return "Not reported by this input"
        if isinstance(value, (str, int, float, bool)):
            return str(value)
        return "Not reported by this receiver"

    def open_client_dashboard(self):
        try:
            url = planefinder_client_dashboard_url(self.dashboard_host.text())
        except ValueError as error:
            self.dashboard_status.setText(str(error))
            self.dashboard_host.setFocus()
            return
        if QDesktopServices.openUrl(QUrl(url)):
            self.dashboard_status.setText(f"Opened {url}")
        else:
            self.dashboard_status.setText(f"Could not open {url}. Check that a browser is available.")

    def set_history(self, result):
        """Apply the 24-hour response only when the history request completes."""
        if not isinstance(result, dict):
            self._set_history({"error": "Invalid receiver history response."})
            return
        if result.get("error"):
            message = str(result.get("error"))[:240]
            self.traffic_chart.set_samples([])
            self.traffic_text.setText(f"Unable to load receiver traffic history. {message}")
            return
        if result.get("history_enabled") is False:
            self.traffic_chart.set_samples([])
            self.traffic_text.setText(
                "24-hour traffic history is unavailable because receiver history is disabled."
            )
            return
        self._set_history(result)

    def update_status(self, status):
        if not isinstance(status, dict):
            self.status = None
            self.state_label.setText("Waiting for receiver status…")
            self._set_unavailable()
            return
        self.status = status
        state = str(status.get("state") or "stopped")
        source = str(status.get("input") or "receiver")
        self.state_label.setText(f"Receiver is {state} · input: {source}")
        quality = status.get("quality")
        quality = quality if isinstance(quality, dict) else {}
        self.mode_s_card.value.setText(self._rate(quality, "mode_s", "mode_s_rate"))
        self.mode_ac_card.value.setText(self._rate(quality, "mode_ac", "mode_ac_rate"))
        rates = quality.get("message_rates")
        input_rate = rates.get("bytes") if isinstance(rates, dict) else quality.get("input_bytes_per_second")
        byte_source = quality.get("input_byte_source")
        if _safe_number(input_rate) and input_rate >= 0:
            value = f"{input_rate / 1000:,.1f} kB/s"
            self.bandwidth_card.value.setText(value + (f" · {byte_source}" if byte_source else ""))
        elif quality.get("measurement_observed") is False:
            self.bandwidth_card.value.setText("No input bytes measured in the last 60 s")
        else:
            self.bandwidth_card.value.setText("Unavailable for this input")
        accepted = quality.get("accepted_rate")
        self.accepted_card.value.setText(_format_rate(accepted))
        if quality.get("metrics_mode") == "playback" or source == "iq-file":
            self.state_label.setText(f"Receiver is {state} · input: {source} · playback data")
        self._set_df_counts(quality)
        health = status.get("receiver_health")
        defaults = status_for_input(source)
        if isinstance(health, dict):
            defaults.update(health)
            if "survey" in health and "gps_survey" not in health:
                defaults["gps_survey"] = health["survey"]
        health = defaults
        self.health_status.setText(str(health.get("message") or
                                      "Health information is shown only when reported by the receiver."))
        for key, field in self.health_fields.items():
            field.setText(self._health_value(health, "gps_survey" if key == "survey" else key))

