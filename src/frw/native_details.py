"""Native aircraft telemetry panel for the standalone Windows application."""
from __future__ import annotations

import math
import json
import base64
import html
import re
import time
from datetime import datetime, timezone
from typing import Any, TypedDict

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QPointF, QRectF, QSize, Qt, QTimer, Signal, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QImageReader, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QToolButton, QToolTip, QVBoxLayout, QWidget,
)
from .native_detail_layout import (
    AircraftDetailLayoutDialog, load_layout, normalize_layout, save_layout,
)


GROUPS = [
    ("Identity & status", [
        ("icao", "ICAO24 address", "text"), ("squawk", "Squawk", "text"),
        ("wake_vortex", "Emitter category", "text"), ("category", "Category code", "category"),
        ("on_ground", "Flight state", "ground"), ("emergency_state", "Emergency status", "emergency"),
    ]),
    ("Position", [
        ("latitude", "Latitude", "coordinate"), ("longitude", "Longitude", "coordinate"),
        ("distance_nm", "Distance from antenna", "distance"),
    ]),
    ("Flight measurements", [
        ("altitude_baro", "Barometric altitude", "feet"), ("altitude_gnss", "GNSS altitude", "feet"),
        ("altitude_unspecified", "Altitude (source unspecified)", "feet"),
        ("groundspeed", "Ground speed", "knots"), ("indicated_airspeed", "Indicated airspeed", "knots"),
        ("true_airspeed", "True airspeed", "knots"), ("mach", "Mach", "mach"),
        ("track", "Ground track", "degrees"), ("true_track", "True track", "degrees"),
        ("heading", "Heading", "heading"), ("magnetic_heading", "Magnetic heading", "degrees"),
        ("vertical_rate", "Vertical rate", "vertical"), ("baro_vertical_rate", "Barometric vertical rate", "vertical"),
        ("gnss_vertical_rate", "GNSS vertical rate", "vertical"), ("inertial_vertical_rate", "Inertial vertical rate", "vertical"),
        ("vertical_rate_unspecified", "Vertical rate (source unspecified)", "vertical"),
        ("geo_minus_baro", "GNSS minus barometric altitude", "feet"),
        ("roll", "Roll angle", "degrees"), ("track_rate", "Track rate", "turn"),
    ]),
    ("Reported targets & modes", [
        ("selected_altitude", "Selected altitude", "feet"), ("selected_altitude_source", "Selected altitude source", "text"),
        ("selected_altitude_mcp", "MCP selected altitude", "feet"), ("selected_altitude_fms", "FMS selected altitude", "feet"),
        ("target_altitude_source", "Target altitude source", "text"), ("selected_heading", "Selected heading", "degrees"),
        ("baro_pressure_setting", "Pressure setting", "pressure"), ("autopilot", "Autopilot", "boolean"),
        ("vnav_mode", "VNAV", "boolean"), ("lnav_mode", "LNAV", "boolean"),
        ("altitude_hold_mode", "Altitude hold", "boolean"), ("approach_mode", "Approach mode", "boolean"),
    ]),
    ("Signal integrity & capability", [
        ("signal_dbfs", "Received level (dBFS)", "text"), ("corrected_bits", "Bits corrected at receiver", "code"),
        ("gva", "Geometric vertical accuracy (GVA code)", "code"), ("sda", "System design assurance (SDA code)", "code"),
        ("ident_active", "IDENT active", "boolean"), ("single_antenna", "Single antenna", "boolean"),
        ("ra_active", "ACAS advisory active (reported)", "boolean"), ("atc_services", "ATC services status", "boolean"),
        ("adsb_1090_in", "1090ES receive capability", "boolean"), ("adsb_uat_in", "UAT receive capability", "boolean"),
        ("nic_c", "Surface NIC supplement C", "code"), ("surface_dimensions_code", "Surface dimensions code", "code"),
        ("antenna_offset_code", "GPS antenna offset code", "code"),
        ("version", "ADS-B version", "code"), ("nac_p", "Position accuracy (NACp)", "quality"),
        ("nac_v", "Velocity accuracy (NACv)", "quality"), ("nuc_p", "Legacy NUCp code (from typecode)", "quality"),
        ("sil", "Source integrity (SIL)", "quality"), ("sil_supplement", "SIL supplement", "code"),
        ("nic_b", "NIC B / SAF bit", "code"), ("nic_supplement_a", "NIC supplement A", "code"),
        ("nic_baro", "Barometric integrity bit", "code"), ("hrd", "Heading reference", "reference"),
        ("capability_class", "Capability bitfield", "hex"), ("operational_mode", "Operational bitfield", "hex"),
        ("tcas_operational", "TCAS operational", "boolean"), ("acas_operational", "ACAS operational", "boolean"),
        ("issued_ra", "Resolution advisory issued", "boolean"), ("ra_terminated", "Resolution advisory terminated", "boolean"),
        ("multiple_threat", "Multiple threats", "boolean"),
        ("supported_bds", "Supported BDS registers", "list"),
    ]),
    ("Weather · inferred Comm-B reports", [
        ("wind_speed","Wind speed (kt)","text"), ("wind_direction","Wind direction (°)","text"),
        ("static_air_temperature","Static air temperature (°C)","text"), ("static_pressure","Static pressure (hPa)","text"),
        ("humidity","Humidity (%)","text"), ("turbulence","Turbulence code","code"),
        ("wind_shear","Wind shear code","code"), ("microburst","Microburst code","code"),
        ("icing","Icing code","code"), ("radio_height","Radio height (ft)","text"),
        ("wake_vortex_hazard","Wake vortex hazard code","code"),
    ]),
]

IGNORED_EXTRA = {
    "icao", "messages", "first_seen", "last_seen", "seen", "trail", "history", "position_time",
    "field_times", "field_ages", "field_sources", "data_source", "callsign", "altitude_source",
    "vr_source", "category_typecode", "altitude",
    "source", "fr24_data", "fr24_status", "fr24_received_at", "fr24_identity",
    "airframes", "airframes_photo_registration", "radio_source", "radio_messages",
}

EXTRA_LABELS = {
    "df": "Downlink format (DF)",
    "typecode": "ADS-B typecode",
    "subtype": "Message subtype",
    "bds": "Decoded BDS register",
    "bds_candidates": "Ambiguous BDS candidates",
    "supported_bds": "Supported BDS registers",
    "receiver_clock_ticks": "Receiver 12 MHz clock ticks",
    "last_raw_frame": "Last raw Mode S frame",
    "sbs_msg_type": "SBS transmission type",
    "sbs_session_id": "SBS session ID",
    "sbs_aircraft_id": "SBS aircraft ID",
    "sbs_flight_id": "SBS flight ID",
    "sbs_generated": "SBS generated timestamp",
    "sbs_logged": "SBS logged timestamp",
    "sbs_alert": "SBS alert flag",
    "sbs_emergency": "SBS emergency flag",
    "sbs_ident": "SBS IDENT flag",
    "cpr_format": "CPR parity (0 even · 1 odd)",
    "cpr_lat": "CPR encoded latitude",
    "cpr_lon": "CPR encoded longitude",
    "threat_icao": "ACAS threat ICAO24",
    "threat_altitude": "ACAS threat altitude",
    "threat_range": "ACAS threat range",
    "threat_bearing": "ACAS threat bearing",
    "radio_protocol": "Local radio decoder · protocol",
    "radio_callsign": "Local radio decoder · callsign",
    "radio_registration": "Local radio decoder · registration",
    "radio_flight_number": "Local radio decoder · flight number",
    "radio_type": "Local radio decoder · aircraft type",
    "radio_route": "Local radio decoder · route",
    "radio_origin": "Local radio decoder · origin",
    "radio_destination": "Local radio decoder · destination",
}

API_PROVIDERS = ("opensky", "flightaware", "planefinder")
API_PROVIDER_LABELS = {
    "opensky": "OpenSky",
    "flightaware": "FlightAware",
    "planefinder": "Plane Finder",
}
API_POSITION_FIELDS = (
    ("icao", "ICAO address", "text"), ("callsign", "Callsign", "text"),
    ("latitude", "Latitude", "coordinate"), ("longitude", "Longitude", "coordinate"),
    ("altitude", "Altitude", "feet"), ("groundspeed", "Ground speed", "knots"),
    ("track", "Track", "degrees"), ("vertical_rate", "Vertical rate", "vertical"),
    ("timestamp", "Position time", "timestamp"), ("registration", "Registration", "text"),
    ("origin", "Origin", "text"), ("destination", "Destination", "text"),
    ("flight_number", "Flight number", "text"), ("data_source", "Data source", "text"),
    ("aircraft_type", "Aircraft type", "text"), ("ident_icao", "ICAO callsign", "text"),
    ("ident_iata", "IATA callsign", "text"), ("status", "Status", "text"),
)
API_FLIGHT_FIELDS = (
    ("callsign", "Callsign", "text"), ("ident_icao", "ICAO callsign", "text"),
    ("ident_iata", "IATA callsign", "text"), ("registration", "Registration", "text"),
    ("origin", "Origin", "text"), ("destination", "Destination", "text"),
    ("departure_time", "Departure", "timestamp"), ("arrival_time", "Arrival", "timestamp"),
    ("latitude", "Latitude", "coordinate"), ("longitude", "Longitude", "coordinate"),
    ("altitude", "Altitude", "feet"), ("groundspeed", "Ground speed", "knots"),
    ("track", "Track", "degrees"), ("vertical_rate", "Vertical rate", "vertical"),
    ("timestamp", "Position time", "timestamp"), ("status", "Status", "text"),
)


def _present(value):
    if isinstance(value, (list, tuple)):
        return bool(value)
    return value is not None and value != ""


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _fmt_number(value, unit="", digits=0):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        return "Unavailable"
    text = f"{value:,.{digits}f}"
    if digits:
        text = text.rstrip("0").rstrip(".")
    return f"{text} {unit}" if unit else text


def _age_text(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s ago"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60}s ago"
    return f"{seconds // 3600}h ago"


def _api_display_value(value):
    try:
        if isinstance(value, (dict, list, tuple)):
            text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        else:
            text = str(value)
    except (ValueError, OverflowError, TypeError):
        return "Value too large or malformed to display"
    return text if len(text) <= 4096 else text[:4093] + "…"


def _display(key, value, kind, detail):
    if not _present(value):
        return "Not received"
    if kind == "feet": return _fmt_number(value, "ft")
    if kind == "knots": return _fmt_number(value, "kt", 1)
    if kind == "degrees": return _fmt_number(value, "°", 1)
    if kind == "distance": return _fmt_number(value, "NM", 1)
    if kind == "coordinate":
        return f"{value:.6f}" if isinstance(value, (int, float)) and math.isfinite(value) else "Unavailable"
    if kind == "vertical": return _fmt_number(value, "ft/min")
    if kind == "pressure": return _fmt_number(value, "hPa", 1)
    if kind == "turn": return _fmt_number(value, "°/s", 2)
    if kind == "mach": return f"{value:.3f}" if isinstance(value, (int, float)) and math.isfinite(value) else "Unavailable"
    if kind == "boolean": return "On / yes" if value is True else "Off / no" if value is False else str(value)
    if kind == "ground": return "On ground" if value else "Airborne"
    if kind == "emergency":
        names = ("No emergency reported", "General emergency", "Medical / lifeguard", "Minimum fuel",
                 "No communications", "Unlawful interference", "Downed aircraft", "Reserved")
        return names[value] if isinstance(value, int) and 0 <= value < len(names) else f"Code {value}"
    if kind == "reference": return "True north" if value == 0 else "Magnetic north" if value == 1 else f"Code {value}"
    if kind == "quality": return "0 · unknown / unavailable" if value == 0 else f"Code {value}"
    if kind == "hex": return f"0x{value:X}" if isinstance(value, int) else "Unavailable"
    if kind == "category": return str(value) + (f" · typecode {detail['category_typecode']}" if _present(detail.get("category_typecode")) else "")
    if kind == "heading":
        suffix = " true" if detail.get("hrd") == 0 else " magnetic" if detail.get("hrd") == 1 else ""
        return _fmt_number(value, "°", 1) + suffix
    if kind == "list" or isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    if key == "last_raw_frame" and isinstance(value, str) and len(value) > 14:
        return " ".join(value[i:i + 8] for i in range(0, len(value), 8))
    return str(value)


def _label(text="", name="", *, selectable=False):
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class _MetricCard(QFrame):
    def __init__(self, title):
        super().__init__()
        self.setObjectName("flightMetric")
        self.setMinimumWidth(0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(3)
        self.caption = _label(title, "metricCaption")
        self.value = _label("—", "metricValue", selectable=True)
        self.source = _label("", "metricSource")
        self.note = _label("Not received", "fieldNote")
        for label in (self.caption, self.value, self.source, self.note):
            layout.addWidget(label)
        self.field_key = None

    def set_value(self, key, value, source, note):
        self.field_key = key
        self.value.setText(value)
        self.source.setText(source)
        self.note.setText(note)
        self.setAccessibleName(self.caption.text())
        self.setAccessibleDescription(" · ".join((value, source, note)))


class _DetailSection(QFrame):
    """A native, keyboard-operable disclosure with stable expansion state."""

    def __init__(self, title):
        super().__init__()
        self.setObjectName("broadcastSection")
        self.setMinimumWidth(0)
        self.title = title
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.toggle = QToolButton()
        self.toggle.setText(title.replace("&", "&&"))
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggle.setMinimumWidth(0)
        self.toggle.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toggle.setAccessibleName(title)
        self.body = QWidget()
        self.body.setMinimumWidth(0)
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(12, 4, 12, 12)
        self.body_layout.setSpacing(8)
        self.empty = _label("No fields received yet.", "fieldNote")
        self.body_layout.addWidget(self.empty)
        layout.addWidget(self.toggle)
        layout.addWidget(self.body)
        self.toggle.toggled.connect(self._set_expanded)
        self._set_expanded(False)

    def _set_expanded(self, expanded):
        self.body.setVisible(expanded)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.toggle.setAccessibleDescription("Expanded" if expanded else "Collapsed")


class _CustomGroup(TypedDict):
    section: _DetailSection
    grid: QGridLayout


class HistoryChart(QWidget):
    """Compact dark chart with gaps between sparse, timestamped reports."""

    def __init__(self, series, unit, parent=None):
        super().__init__(parent)
        self.series = series
        self.unit = unit
        self.samples = []
        self.inspection_points = []
        self.inspection_index = None
        self.plot_points = []
        self.setMinimumWidth(0)
        self.setFixedHeight(116)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Altitude history" if unit == "ft" else "Speed history")
        self.setAccessibleDescription("Report history. Hover to inspect a received sample. Focus and use Left and Right Arrow to inspect samples in time order.")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

    def sizeHint(self):
        return QSize(280, 116)

    def set_samples(self, samples):
        self.samples = list(samples or [])[-300:]
        previous = (self.inspection_points[self.inspection_index]
                    if self.inspection_index is not None and self.inspection_index < len(self.inspection_points) else None)
        self.inspection_points = sorted(
            ((stamp, value, label, color) for label, color, points in self.series_points()
             for stamp, value in points),
            key=lambda point: point[0],
        )
        if previous is not None:
            self.inspection_index = next(
                (index for index, point in enumerate(self.inspection_points)
                 if point == previous),
                None,
            )
        summaries = []
        for label, _color, points in self.series_points():
            stamp, value = points[-1]
            unit = "feet" if self.unit == "ft" else "knots"
            summaries.append(f"{label}: latest {_fmt_number(value)} {unit}, {_age_text(time.time() - stamp)}; "
                             f"{len(points)} received samples.")
        self.setAccessibleDescription(
            f"Last ten minutes of received reports, in {self.unit}. "
            "Gaps longer than thirty seconds are not connected. "
                             + (" ".join(summaries) if summaries else "No received samples in this period."))
        if self.inspection_index is not None:
            self.setAccessibleDescription(self.accessibleDescription() + " Selected sample: " +
                                          self._inspection_text(self.inspection_points[self.inspection_index]) + ".")
        self.update()

    def _inspection_text(self, point):
        stamp, value, label, _color = point
        moment = datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        return f"{label} {str(value)} {self.unit} at {moment}"

    def _select_inspection_point(self, index):
        if not self.inspection_points:
            return
        self.inspection_index = index % len(self.inspection_points)
        point = self.inspection_points[self.inspection_index]
        detail = f"Received sample: {self._inspection_text(point)}."
        self.setAccessibleDescription(self.accessibleDescription().split(" Selected sample:")[0] + " Selected sample: " +
                                      self._inspection_text(point) + ".")
        self.setToolTip(detail)
        self.update()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.inspection_points:
            step = -1 if event.key() == Qt.Key.Key_Left else 1
            current = self.inspection_index
            self._select_inspection_point((current + step) if current is not None else (0 if step > 0 else -1))
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event):
        if self.plot_points:
            pointer = event.position()
            _distance, index, point = min(
                ((math.hypot(pointer.x() - position.x(), pointer.y() - position.y()), index, point)
                 for index, (position, point) in enumerate(self.plot_points)),
                key=lambda item: item[0],
            )
            if _distance <= 12:
                self._select_inspection_point(self.inspection_points.index(point))
                QToolTip.showText(event.globalPosition().toPoint(), self.toolTip(), self)
                return
        QToolTip.hideText()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.plot_points:
            pointer = event.position()
            distance, _index, point = min(
                ((math.hypot(pointer.x() - position.x(), pointer.y() - position.y()), index, point)
                 for index, (position, point) in enumerate(self.plot_points)),
                key=lambda item: item[0],
            )
            if distance <= 14:
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                self._select_inspection_point(self.inspection_points.index(point))
                event.accept()
                return
        super().mousePressEvent(event)

    def series_points(self, now=None):
        """Use field report times, with sample time for legacy records lacking them."""
        now = time.time() if now is None else now
        result = []
        for key, label, color in self.series:
            points = []
            for sample in self.samples:
                value_key = key
                value = sample.get(key)
                if key == "altitude_unspecified" and not _present(value):
                    if not _present(sample.get("altitude_baro")) and not _present(sample.get("altitude_gnss")):
                        value_key = "altitude"
                        value = sample.get(value_key)
                if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                    continue
                stamp = (sample.get("field_times") or {}).get(value_key, sample.get("time"))
                if not isinstance(stamp, (int, float)) or not now - 600 <= stamp <= now + 2:
                    continue
                points.append((stamp, float(value)))
            if points:
                result.append((label, color, sorted(set(points))))
        return result

    @staticmethod
    def segments(points):
        result: list[list[tuple[float, float]]] = []
        for point in points:
            if not result or point[0] - result[-1][-1][0] > 30:
                result.append([])
            result[-1].append(point)
        return result

    @staticmethod
    def value_ticks(values, target_count=4):
        """Return rounded axis ticks that comfortably contain the received values."""
        low, high = min(values), max(values)
        if low == high:
            margin = 100 if abs(low) >= 100 else 10
            low -= margin
            high += margin
        raw_step = (high - low) / (target_count - 1)
        magnitude = 10 ** math.floor(math.log10(raw_step))
        fraction = raw_step / magnitude
        step = magnitude * (1 if fraction <= 1 else 2 if fraction <= 2 else 5 if fraction <= 5 else 10)
        first = math.floor(low / step) * step
        last = math.ceil(high / step) * step
        count = round((last - first) / step)
        return [round(first + index * step, 10) for index in range(count + 1)]

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#142635"))
        painter.setFont(QFont("Segoe UI", 8))
        now = time.time()
        series = self.series_points(now)
        self.plot_points = []
        values = [value for _label, _color, points in series for _stamp, value in points]
        if not values:
            painter.setPen(QColor("#a8becd"))
            painter.drawText(self.rect().adjusted(8, 4, -8, -4),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             "Waiting for received " + ("altitude" if self.unit == "ft" else "speed") + " samples")
            painter.end()
            return
        ticks = self.value_ticks(values)
        low, high = ticks[0], ticks[-1]
        axis_width = max(painter.fontMetrics().horizontalAdvance(f"{value:,.0f}") for value in (low, high)) + 9
        rect = QRectF(self.rect().adjusted(axis_width, 27, -6, -22))

        def screen_point(stamp, value):
            return QPointF(rect.left() + (stamp - (now - 600)) / 600 * rect.width(),
                           rect.bottom() - (value - low) / (high - low) * rect.height())

        for value in ticks:
            y = rect.bottom() - (value - low) / (high - low) * rect.height()
            painter.setPen(QPen(QColor("#2a4254"), 1))
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(QColor("#a8becd"))
            painter.drawText(QRectF(0, y - 8, axis_width - 7, 16),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{value:,.0f}")
        painter.drawText(QRectF(rect.left(), rect.bottom() + 5, 85, 17), Qt.AlignmentFlag.AlignLeft, "10 min ago")
        painter.drawText(QRectF(rect.center().x() - 20, rect.bottom() + 5, 40, 17),
                         Qt.AlignmentFlag.AlignHCenter, "5 min")
        painter.drawText(QRectF(rect.right() - 40, rect.bottom() + 5, 40, 17), Qt.AlignmentFlag.AlignRight, "Now")
        legend_width = self.width() / len(series)
        for index, (label, color_text, points) in enumerate(series):
            color = QColor(color_text)
            painter.save()
            painter.setClipRect(rect.adjusted(-3, -3, 3, 3))
            for segment in self.segments(points):
                path = QPainterPath()
                for i, (stamp, value) in enumerate(segment):
                    point = screen_point(stamp, value)
                    inspection = next((item for item in self.inspection_points
                                       if item[0] == stamp and item[1] == value and item[2] == label), None)
                    if inspection is not None:
                        self.plot_points.append((point, inspection))
                    if i == 0:
                        path.moveTo(point)
                    else:
                        path.lineTo(point)
                    painter.setPen(QPen(color, 1.5))
                    selected = inspection is not None and self.inspection_index is not None and self.inspection_points[self.inspection_index] == inspection
                    painter.setBrush(QColor("#ffffff") if selected else color)
                    painter.drawEllipse(point, 3.2 if selected else 1.8, 3.2 if selected else 1.8)
                painter.setPen(QPen(color, 1.6))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)
            painter.restore()
            x = index * legend_width + 3
            painter.fillRect(QRectF(x, 9, 8, 3), color)
            painter.setPen(QColor("#d4e2ec"))
            painter.drawText(QRectF(x + 12, 1, legend_width - 15, 18), Qt.AlignmentFlag.AlignLeft, label)
        painter.end()

    def focusInEvent(self, event):
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.update()
        super().focusOutEvent(event)


class NativeAircraftDetails(QWidget):
    """Source-labelled flight overview, sparse history and expandable reports."""

    content_layout: QVBoxLayout
    _applied_text_size: str

    closed = Signal()
    requestDetach = Signal()
    photoRequested = Signal(str, str, int)
    photoProviderRequested = Signal(str, str, str, int)
    airframesLookupRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.snapshot = {}
        self.pending_enrichment = {}
        self.input_type = "usb"
        self.connection_error = False
        self.lost = False
        self.updated_at = time.time()
        self.error_message = ""
        self.rows = {}
        self.extra_rows = {}
        self.extra_notes = {}
        self.row_widgets = {}
        self.sections = {}
        self.field_section_ids = {}
        self.layout_settings = None
        self.detail_layout = None
        self.custom_group_widgets: dict[str, _CustomGroup] = {}
        self.custom_group_rows: dict[str, dict[tuple[str, str], tuple[QLabel, QLabel]]] = {}
        self.layout_sections = {}
        self.layout_fields = {}
        self.layout_catalog = []
        self.layout_source_widgets = {}
        self.layout_value_sources = {}
        self.layout_field_labels = {}
        self.layout_field_data_visibility = {}
        self.layout_grid_specs = {}
        self.layout_data_visibility = {}
        self.overview_metric_grid = None
        self.overview_summary_grid = None
        self.history_chart_frame = None
        self.api_position_rows = {}
        self.api_flight_rows = {}
        self.api_position_section = None
        self.api_flight_section = None
        self.display_detached = False
        self.selected_api_detail_identity = None
        self.photo_request_sequence = 0
        self.photo_request_target = None
        self.photo_display_target = None
        self.photo_auto_target = None
        self.photo_auto_provider = None
        self.photo_request_provider = "planefinder"
        self.airframes_lookup_pending = False
        self.airframes_request_status = ""
        self.photo_display_provider = None
        self.setObjectName("aircraftDetails")
        self.setMinimumWidth(0)
        self._build()
        self._render()
        self.age_timer = QTimer(self)
        self.age_timer.timeout.connect(self._refresh_ages)
        self.age_timer.start(1000)

    def _register_section(self, section_id, title, widget):
        self.layout_sections[section_id] = {"title": title, "widget": widget}
        self.layout_data_visibility[section_id] = True

    def _register_field(self, section_id, field_id, label, widgets):
        if not isinstance(widgets, (tuple, list)):
            widgets = (widgets,)
        self.layout_fields.setdefault(section_id, {})[field_id] = tuple(widgets)
        self.layout_field_labels.setdefault(section_id, {})[field_id] = label
        self.layout_field_data_visibility.setdefault((section_id, field_id), True)
        self.layout_source_widgets[(section_id, field_id)] = tuple(widgets)
        value_widget = self._field_value_widget(widgets)
        def read_value() -> str:
            source = value_widget if isinstance(value_widget, QLabel) else getattr(value_widget, 'value', None)
            return source.text() if isinstance(source, QLabel) else ''

        self.layout_value_sources[(section_id, field_id)] = read_value

    @staticmethod
    def _field_value_widget(widgets):
        for widget in widgets:
            if isinstance(widget, QWidget) and widget.objectName() in ("summaryValue",):
                return widget
            if isinstance(widget, QWidget):
                summary_value = widget.findChild(QLabel, "summaryValue")
                if summary_value is not None:
                    return summary_value
            if isinstance(widget, QWidget) and hasattr(widget, "value"):
                value = widget.value
                if isinstance(value, QLabel):
                    return value
        return widgets[1] if len(widgets) > 1 else (widgets[0] if widgets else None)

    def _layout_catalog_data(self):
        return [
            {
                "id": section_id,
                "title": section["title"],
                "fields": [
                    {"id": field_id, "label": label}
                    for field_id, label in self.layout_field_labels.get(section_id, {}).items()
                ],
            }
            for section_id, section in self.layout_sections.items()
        ]

    def set_layout_settings(self, settings):
        """Use the desktop's existing persisted UI settings for layout choices."""
        self.layout_settings = settings
        self.detail_layout = load_layout(settings=self.layout_settings, catalog=self._layout_catalog_data())
        self._apply_layout()

    def set_detached(self, detached):
        self.display_detached = bool(detached)
        self.detach_button.setText("Dock" if self.display_detached else "Detach")
        self.detach_button.setAccessibleName(
            "Return aircraft details to the main window" if self.display_detached
            else "Detach aircraft details to a separate window"
        )
        self.detach_button.setToolTip(self.detach_button.accessibleName())
        self._apply_layout()

    @property
    def is_detached(self):
        return self.display_detached

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.layout_sections and event.oldSize().width() != event.size().width():
            self._apply_layout()

    def _open_layout_editor(self):
        catalog = self._layout_catalog_data()
        self.detail_layout = normalize_layout(self.detail_layout, catalog)
        dialog = AircraftDetailLayoutDialog(catalog, self.detail_layout, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self.detail_layout = normalize_layout(dialog.layout_config(), catalog)
        save_layout(self.detail_layout, settings=self.layout_settings)
        self._apply_layout()

    def _configured_title(self, section_id):
        section = (self.detail_layout or {}).get("sections", {}).get(section_id, {})
        return str(section.get("title") or self.layout_sections.get(section_id, {}).get("title") or section_id)

    def _apply_grid_layout(self, section_id, grid, field_ids, column_count, *, row_height=2):
        config = (self.detail_layout or {}).get("sections", {}).get(section_id, {}).get("fields", {})
        ordered = sorted(field_ids, key=lambda field_id: (config.get(field_id, {}).get("order", 0), field_id))
        while grid.count():
            grid.takeAt(0)
        visible_count = 0
        for field_id in ordered:
            widgets = self.layout_fields.get(section_id, {}).get(field_id, ())
            options = config.get(field_id, {})
            visible = options.get("visible", True) and self.layout_field_data_visibility.get((section_id, field_id), True)
            label = str(options.get("label") or self.layout_field_labels.get(section_id, {}).get(field_id, field_id))
            if section_id == "overview" and field_id.startswith("summary_") and widgets:
                box = widgets[0]
                caption = widgets[1] if len(widgets) > 1 else None
                box.setVisible(visible)
                if isinstance(caption, QLabel):
                    caption.setText(label.upper())
                if visible:
                    row = visible_count // column_count
                    column = visible_count % column_count
                    grid.addWidget(box, row, column)
                    visible_count += 1
                continue
            if len(widgets) < 2:
                if widgets:
                    widgets[0].setVisible(visible)
                continue
            for widget in widgets:
                widget.setVisible(visible)
            label_widget = widgets[0]
            if isinstance(label_widget, QLabel):
                label_widget.setText(label)
            if not visible:
                continue
            row = visible_count // column_count
            column = visible_count % column_count
            grid.addWidget(widgets[0], row * row_height, column * 2)
            grid.addWidget(widgets[1], row * row_height, column * 2 + 1)
            if len(widgets) > 2:
                grid.addWidget(widgets[2], row * row_height + 1, column * 2, 1, 2)
            visible_count += 1
        used_columns = column_count if section_id == "overview" else column_count * 2
        for column in range(max(grid.columnCount(), used_columns)):
            grid.setColumnStretch(column, int(column < used_columns))

    def _apply_layout(self):
        if not self.layout_sections:
            return
        catalog = self._layout_catalog_data()
        self.detail_layout = normalize_layout(self.detail_layout, catalog)
        sections = self.detail_layout["sections"]
        ordered = sorted(
            self.layout_sections,
            key=lambda section_id: (sections.get(section_id, {}).get("order", 0), section_id),
        )
        for section in self.layout_sections.values():
            self.content_layout.removeWidget(section["widget"])
        for section_id in ordered:
            section = self.layout_sections[section_id]
            config = sections.get(section_id, {})
            widget = section["widget"]
            visible = config.get("visible", True) and self.layout_data_visibility.get(section_id, True)
            widget.setVisible(visible)
            if isinstance(widget, _DetailSection):
                widget.toggle.setText(str(config.get("title") or section["title"]).replace("&", "&&"))
                widget.toggle.setAccessibleName(str(config.get("title") or section["title"]))
            self.content_layout.insertWidget(self.content_layout.count() - 1, widget)

        columns = self.detail_layout.get("columns", "auto")
        if columns == "auto":
            width = max(1, self.width())
            overview_columns = (max(2, min(4, width // 230))
                                if self.display_detached and width >= 900
                                else 2 if width >= 280 else 1)
            field_columns = (max(1, min(4, width // 270))
                             if self.display_detached else 2 if width >= 680 else 1)
        else:
            overview_columns = field_columns = columns
        if self.overview_metric_grid is not None:
            metric_fields = [field_id for field_id in self.layout_fields.get("overview", {}) if field_id.startswith("metric_")]
            # Metric cards occupy a separate grid from position summary fields.
            for field_id in metric_fields:
                card = self.layout_fields["overview"][field_id][0]
                options = sections["overview"].get("fields", {}).get(field_id, {})
                caption = options.get("label") or self.layout_field_labels["overview"][field_id]
                card.caption.setText(caption)
                card.setAccessibleName(caption)
                card.setVisible(options.get("visible", True))
            metric_order = sorted(metric_fields, key=lambda field_id: (
                sections["overview"].get("fields", {}).get(field_id, {}).get("order", 0), field_id))
            while self.overview_metric_grid.count():
                self.overview_metric_grid.takeAt(0)
            visible_metrics = [self.layout_fields["overview"][field_id][0] for field_id in metric_order
                               if not self.layout_fields["overview"][field_id][0].isHidden()]
            for index, widget in enumerate(visible_metrics):
                self.overview_metric_grid.addWidget(widget, index // overview_columns, index % overview_columns)
        if self.overview_summary_grid is not None:
            self._apply_grid_layout(
                "overview", self.overview_summary_grid,
                [field_id for field_id in self.layout_fields["overview"] if field_id.startswith("summary_")],
                min(overview_columns, 4), row_height=1,
            )
        for section_id, grid, field_ids, row_height in self.layout_grid_specs.values():
            self._apply_grid_layout(section_id, grid, field_ids(), field_columns, row_height=row_height)
        self._apply_airframes_flight_labels()
        layout_density = self.detail_layout.get("density", "comfortable")
        margins = {"compact": (8, 8, 8, 10), "comfortable": (12, 12, 12, 14), "spacious": (16, 16, 16, 18)}
        spacing = {"compact": 6, "comfortable": 10, "spacious": 14}
        self.content_layout.setContentsMargins(*margins[layout_density])
        self.content_layout.setSpacing(spacing[layout_density])
        section_margins = {"compact": (8, 2, 8, 8), "comfortable": (12, 4, 12, 12), "spacious": (16, 8, 16, 16)}
        for section in self.layout_sections.values():
            widget = section["widget"]
            if isinstance(widget, _DetailSection):
                widget.body_layout.setContentsMargins(*section_margins[layout_density])
                widget.body_layout.setSpacing(spacing[layout_density])
        self.content.updateGeometry()
        custom_groups = self.detail_layout.get("custom_groups", {})
        self._sync_custom_group_widgets(custom_groups)
        self._reorder_content_sections()
        self._apply_text_size()

    def _apply_airframes_flight_labels(self):
        flight = self.snapshot.get("flight")
        if not isinstance(flight, dict):
            return
        config = (self.detail_layout or {}).get("sections", {}).get("airframes", {}).get("fields", {})
        for key, title, kind_key in (
            ("departure_time", "Departure", "departure_time_kind"),
            ("arrival_time", "Arrival", "arrival_time_kind"),
        ):
            field_id = "flight_" + key
            if config.get(field_id, {}).get("label"):
                continue
            kind = flight.get(kind_key)
            suffix = f" ({kind})" if kind in ("scheduled", "estimated", "actual") else ""
            self.layout_fields["airframes"][field_id][0].setText(title + suffix)

    def _apply_text_size(self):
        size = (self.detail_layout or {}).get("text_size", "standard")
        if size == self._applied_text_size:
            return
        scale = {"large": 1.18, "extra_large": 1.35}.get(size, 1.0)
        stylesheet = re.sub(
            r"(font(?:-size)?\s*:\s*)(\d+)(px|pt)",
            lambda match: f"{match[1]}{round(int(match[2]) * scale)}{match[3]}",
            self._base_stylesheet,
        )
        self._applied_text_size = size
        self.setStyleSheet(stylesheet)

    def _sync_custom_group_widgets(self, groups):
        for group_id in list(self.custom_group_widgets):
            if group_id not in groups:
                section = self.custom_group_widgets.pop(group_id)["section"]
                self.content_layout.removeWidget(section)
                section.hide()
                section.deleteLater()
                self.custom_group_rows.pop(group_id, None)
        for group_id, config in groups.items():
            if group_id not in self.custom_group_widgets:
                section = _DetailSection(config.get("title") or "Custom group")
                section.empty.setText("Add fields to this group in Customise.")
                section.toggle.setChecked(True)
                grid = QGridLayout()
                grid.setHorizontalSpacing(10)
                grid.setVerticalSpacing(5)
                section.body_layout.addLayout(grid)
                self.custom_group_widgets[group_id] = {"section": section, "grid": grid}
                self.custom_group_rows[group_id] = {}
            group = self.custom_group_widgets[group_id]
            group["section"].toggle.setText(config.get("title") or "Custom group")
            group["section"].toggle.setAccessibleName(config.get("title") or "Custom group")
            references = {(item.get("section_id"), item.get("field_id")) for item in config.get("fields", [])}
            for removed in self.custom_group_rows[group_id].keys() - references:
                for widget in self.custom_group_rows[group_id].pop(removed):
                    group["grid"].removeWidget(widget)
                    widget.hide()
                    widget.deleteLater()
            for item in config.get("fields", []):
                reference = (item.get("section_id"), item.get("field_id"))
                row_key = (reference[0], reference[1])
                if row_key not in self.layout_value_sources:
                    continue
                if row_key not in self.custom_group_rows[group_id]:
                    label = _label("", "broadcastName")
                    value = _label("—", "broadcastValue", selectable=True)
                    value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    self.custom_group_rows[group_id][row_key] = (label, value)
                label, value = self.custom_group_rows[group_id][row_key]
                label.setText(item.get("label") or self.layout_field_labels.get(reference[0], {}).get(reference[1], reference[1]))
                available = (self.layout_data_visibility.get(reference[0], False)
                             and self.layout_field_data_visibility.get(row_key, False))
                value.setText((self.layout_value_sources[row_key]() or "—") if available else "—")
                label.setVisible(item.get("visible", True))
                value.setVisible(item.get("visible", True))
            while group["grid"].count():
                group["grid"].takeAt(0)
            items = sorted(config.get("fields", []), key=lambda item: (item.get("order", 0), item.get("field_id", "")))
            for index, item in enumerate(items):
                row_key = (item.get("section_id"), item.get("field_id"))
                if row_key in self.custom_group_rows[group_id] and item.get("visible", True):
                    label, value = self.custom_group_rows[group_id][row_key]
                    group["grid"].addWidget(label, index, 0)
                    group["grid"].addWidget(value, index, 1)
            group["section"].empty.setVisible(not items)
            group["section"].setVisible(bool(config.get("visible", True)))

    def _reorder_content_sections(self):
        if self.detail_layout is None:
            return
        groups = self.detail_layout.get("custom_groups", {})
        entries = []
        for section_id, section in self.layout_sections.items():
            config = self.detail_layout["sections"].get(section_id, {})
            entries.append((config.get("order", 0), section_id, section["widget"]))
        for group_id, group in self.custom_group_widgets.items():
            config = groups.get(group_id, {})
            entries.append((config.get("order", 0), "custom:" + group_id, group["section"]))
        entries.sort(key=lambda item: (item[0], item[1]))
        for _order, _section_id, widget in entries:
            self.content_layout.removeWidget(widget)
        for index, (_order, _section_id, widget) in enumerate(entries):
            self.content_layout.insertWidget(index, widget)

    def _build_api_data_sections(self):
        self.api_position_section, self.api_position_grid = self._build_api_data_section(
            "api_positions", "External aircraft positions", API_POSITION_FIELDS
        )
        self.api_flight_section, self.api_flight_grid = self._build_api_data_section(
            "api_flights", "External flight information", API_FLIGHT_FIELDS
        )

    def _build_api_data_section(self, section_id, title, fields):
        section = _DetailSection(title)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(5)
        section.body_layout.addLayout(grid)
        known_fields = [("provider", "Provider", "text"), ("received_at", "Result received", "timestamp"), *fields]
        field_ids = []
        row_index = 0
        for provider in API_PROVIDERS:
            for key, label, _kind in known_fields:
                field_id = f"{provider}:{key}"
                display_label = f"{API_PROVIDER_LABELS[provider]} · {label}"
                name = _label(display_label, "broadcastName")
                value = _label("Not returned", "broadcastValue", selectable=True)
                value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                name.hide()
                value.hide()
                grid.addWidget(name, row_index, 0)
                grid.addWidget(value, row_index, 1)
                self._register_field(section_id, field_id, display_label, (name, value))
                rows = self.api_position_rows if section_id == "api_positions" else self.api_flight_rows
                rows[(provider, key)] = (name, value)
                field_ids.append(field_id)
                row_index += 1
        self.content_layout.addWidget(section)
        self._register_section(section_id, title, section)
        self.layout_grid_specs[section_id] = (
            section_id, grid, lambda sid=section_id: list(self.layout_fields.get(sid, {})), 1
        )
        return section, grid

    @staticmethod
    def _format_api_data_field(key, value, kind):
        leaf = key.rsplit(".", 1)[-1].casefold()
        if (kind == "timestamp" or leaf in ("time_position", "last_contact", "last_movement", "last_seen")
                or re.fullmatch(r"(scheduled|estimated|actual|predicted)_(out|off|in|on)", leaf)):
            try:
                if isinstance(value, str):
                    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
                    if date.tzinfo is None:
                        return value
                else:
                    date = datetime.fromtimestamp(value, timezone.utc)
                return date.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            except (ValueError, TypeError, OverflowError, OSError):
                return _api_display_value(value)
        if isinstance(value, bool):
            return "Yes" if value else "No"
        units = {
            "filed_altitude": "ft", "filed_altitude_ft": "ft", "filed_airspeed": "kt",
            "filed_airspeed_knots": "kt", "route_distance": "statute mi", "route_distance_miles": "statute mi",
            "filed_ete": "s", "filed_ete_seconds": "s", "arrival_delay": "s", "arrival_delay_seconds": "s",
            "departure_delay": "s", "departure_delay_seconds": "s", "progress_percent": "%",
            "geo_altitude_ft": "ft", "baro_altitude_ft": "ft", "velocity_mps": "m/s",
            "vertical_rate_mps": "m/s", "true_track": "°",
        }
        if leaf in units and (number := _finite_number(value)) is not None:
            return _fmt_number(number * 100 if leaf == "filed_altitude" else number, units[leaf], 1)
        if kind == "feet":
            return _fmt_number(value, "ft") if isinstance(value, (int, float)) and math.isfinite(value) else _api_display_value(value)
        if kind == "knots":
            return _fmt_number(value, "kt", 1) if isinstance(value, (int, float)) and math.isfinite(value) else _api_display_value(value)
        if kind == "degrees":
            return _fmt_number(value, "°", 1) if isinstance(value, (int, float)) and math.isfinite(value) else _api_display_value(value)
        if kind == "vertical":
            return _fmt_number(value, "ft/min") if isinstance(value, (int, float)) and math.isfinite(value) else _api_display_value(value)
        if kind == "coordinate":
            return f"{value:.6f}" if isinstance(value, (int, float)) and math.isfinite(value) else _api_display_value(value)
        return _api_display_value(value)

    def _render_api_data(self, api_data):
        if not isinstance(api_data, dict):
            api_data = {}
        for section_id, property_name, fields, rows, section in (
            ("api_positions", "positions", API_POSITION_FIELDS, self.api_position_rows, self.api_position_section),
            ("api_flights", "flights", API_FLIGHT_FIELDS, self.api_flight_rows, self.api_flight_section),
        ):
            records = api_data.get(property_name)
            records = records if isinstance(records, list) else []
            accumulated: dict[tuple[str, str], list[str]] = {}
            for record in records:
                if not isinstance(record, dict):
                    continue
                provider = record.get("provider")
                if provider not in API_PROVIDERS:
                    continue
                value_map = {"provider": API_PROVIDER_LABELS[provider]}
                received_at = record.get("received_at")
                if _present(received_at):
                    value_map["received_at"] = self._format_api_data_field("received_at", received_at, "timestamp")
                data_row = record.get("row")
                if not isinstance(data_row, dict):
                    data_row = {}
                field_kinds = {key: kind for key, _label_text, kind in fields}
                for key, value in self._flatten_api_attributes(data_row):
                    self._ensure_api_data_field(section_id, provider, key)
                    kind = field_kinds.get(
                        key,
                        "timestamp" if key.rsplit(".", 1)[-1].casefold().endswith(("time", "timestamp")) else "text",
                    )
                    value_map[key] = self._format_api_data_field(key, value, kind)
                for key, value in value_map.items():
                    accumulated.setdefault((provider, key), []).append(value)
            for provider in API_PROVIDERS:
                provider_fields = [field_id.split(":", 1)[1]
                                   for field_id in self.layout_fields.get(section_id, {})
                                   if field_id.startswith(provider + ":")]
                for key in provider_fields:
                    label, value = rows[(provider, key)]
                    values = accumulated.get((provider, key), [])
                    if values:
                        value.setText(" · ".join(values))
                    field_id = f"{provider}:{key}"
                    self.layout_field_data_visibility[(section_id, field_id)] = bool(values)
                    configured_visible = self._is_field_layout_visible(section_id, field_id)
                    label.setVisible(bool(values) and configured_visible)
                    value.setVisible(bool(values) and configured_visible)
            has_rows = bool(records)
            if section is not None:
                section.empty.setVisible(not has_rows)
            self.layout_data_visibility[section_id] = has_rows
            self._set_section_caption(section_id, len(records))

    @staticmethod
    def _flatten_api_attributes(value, prefix="", *, max_depth=6):
        flattened: list[tuple[str, Any]] = []
        if not isinstance(value, dict):
            return flattened
        for raw_key, nested in sorted(value.items(), key=lambda item: str(item[0])):
            key = str(raw_key).strip()[:100]
            if not key or re.search(r"token|secret|password|credential|authorization|api[_-]?key", key, re.I):
                continue
            path = f"{prefix}.{key}" if prefix else key
            if isinstance(nested, dict) and len(path.split(".")) < max_depth:
                flattened.extend(NativeAircraftDetails._flatten_api_attributes(
                    nested, path, max_depth=max_depth
                ))
            elif isinstance(nested, list):
                if len(nested) <= 30 and all(not isinstance(item, (dict, list)) for item in nested):
                    flattened.append((path, nested))
            elif isinstance(nested, (str, int, float, bool)) or nested is None:
                if nested is not None:
                    flattened.append((path, nested))
        return flattened[:300]

    @staticmethod
    def _api_path_label(path):
        leaf = path.rsplit(".", 1)[-1].casefold()
        movement = {
            "out": "Gate departure", "off": "Runway departure",
            "in": "Gate arrival", "on": "Runway arrival",
        }
        for suffix, description in movement.items():
            for phase in ("scheduled", "estimated", "actual", "predicted"):
                if leaf == f"{phase}_{suffix}":
                    return f"{phase.capitalize()} {description.lower()} time"
        special = {
            "route_distance": "Planned route distance", "route_distance_miles": "Planned route distance",
            "filed_altitude": "Filed altitude", "filed_altitude_ft": "Filed altitude",
            "filed_airspeed": "Filed airspeed", "filed_airspeed_knots": "Filed airspeed",
            "filed_ete": "Filed runway-to-runway duration", "filed_ete_seconds": "Filed runway-to-runway duration",
            "arrival_delay_seconds": "Arrival delay", "departure_delay_seconds": "Departure delay",
            "gate_origin": "Departure gate", "gate_destination": "Arrival gate",
            "terminal_origin": "Departure terminal", "terminal_destination": "Arrival terminal",
            "origin_country": "Country of registration", "progress_percent": "Flight progress",
        }
        if leaf in special:
            return special[leaf]
        parts = re.split(r"[._-]+", path)
        label = " ".join(part.upper() if part.lower() in ("id", "icao", "iata", "utc", "lid", "atc", "spi")
                         else part for part in parts if part)
        return label[:1].upper() + label[1:]

    def _ensure_api_data_field(self, section_id, provider, path):
        field_id = f"{provider}:{path}"
        if field_id in self.layout_fields.get(section_id, {}):
            return
        display_label = f"{API_PROVIDER_LABELS[provider]} · {self._api_path_label(path)}"
        name = _label(display_label, "broadcastName")
        value = _label("Not returned", "broadcastValue", selectable=True)
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        rows = self.api_position_rows if section_id == "api_positions" else self.api_flight_rows
        rows[(provider, path)] = (name, value)
        self._register_field(section_id, field_id, display_label, (name, value))
        grid = self.api_position_grid if section_id == "api_positions" else self.api_flight_grid
        grid.addWidget(name, 0, 0)
        grid.addWidget(value, 0, 1)
        self.detail_layout = normalize_layout(self.detail_layout, self._layout_catalog_data())

    def _is_field_layout_visible(self, section_id, field_id):
        field = ((self.detail_layout or {}).get("sections", {}).get(section_id, {})
                 .get("fields", {}).get(field_id, {}))
        return field.get("visible", True)

    def _is_section_layout_visible(self, section_id):
        section = ((self.detail_layout or {}).get("sections", {}).get(section_id, {}))
        return section.get("visible", True)

    def _set_section_caption(self, section_id, count=None):
        section = self.layout_sections.get(section_id)
        if not section or not isinstance(section["widget"], _DetailSection):
            return
        title = self._configured_title(section_id).replace("&", "&&")
        section["widget"].toggle.setText(title + (f"  ·  {count}" if count is not None else ""))

    def _build(self):
        self._base_stylesheet = """
            QWidget#aircraftDetails, QWidget#detailsContent { background: #10202e; color: #e6eff5; }
            QWidget#aircraftDetails QLabel { background: transparent; border: none; padding: 0; color: #e6eff5; font: 10pt 'Segoe UI'; }
            QFrame#nativeDetailsHeader { background: #152b3b; border: none; border-bottom: 1px solid #315066; }
            QWidget#aircraftDetails QLabel#detailEyebrow { color: #91b2c7; font-size: 9px; font-weight: 600; }
            QWidget#aircraftDetails QLabel#detailsTitle { color: #ffffff; font-size: 25px; font-weight: 700; }
            QWidget#aircraftDetails QLabel#detailSubtitle { color: #b8ccda; font-size: 11px; }
            QWidget#aircraftDetails QLabel#detailSource { color: #8be1db; font-size: 11px; }
            QWidget#aircraftDetails QLabel#detailReception { color: #a7eee1; background: #20483f; border-radius: 4px; padding: 3px 6px; font-size: 11px; }
            QWidget#aircraftDetails QLabel#detailReception[state='quiet'] { color: #ffda9b; background: #4a3924; }
            QWidget#aircraftDetails QLabel#detailReception[state='error'] { color: #ffd0c8; background: #4e3033; }
            QWidget#aircraftDetails QLabel#detailReception[state='waiting'] { color: #c4d5e1; background: #2a4051; }
            QWidget#aircraftDetails QLabel#detailMessage { color: #b8ccda; font-size: 11px; }
            QPushButton#closeAircraft { background: #253f51; color: #dceaf3; border: 1px solid #446176; border-radius: 5px; padding: 0; font: 18px 'Segoe UI'; }
            QPushButton#closeAircraft:hover { background: #35596f; }
            QToolButton#copyAircraftSummary { background: #21394f; color: #dceaf3; border: 1px solid #446176; border-radius: 5px; padding: 4px 8px; font: 11px 'Segoe UI'; }
            QToolButton#copyAircraftSummary:hover { background: #2c506e; }
            QToolButton#customiseAircraftDetails, QToolButton#detachAircraftDetails { background: #21394f; color: #dceaf3; border: 1px solid #446176; border-radius: 5px; padding: 4px 8px; font: 11px 'Segoe UI'; }
            QToolButton#customiseAircraftDetails:hover, QToolButton#detachAircraftDetails:hover { background: #2c506e; }
            QToolButton#customiseAircraftDetails:focus, QToolButton#detachAircraftDetails:focus { border: 2px solid #8be1db; }
            QToolButton#copyAircraftSummary:disabled { background: #162635; color: #6c8093; border-color: #2f4558; }
            QFrame#flightMetric, QFrame#positionSummary, QFrame#historySection { background: #142635; border: 1px solid #2b465a; border-radius: 7px; }
            QWidget#aircraftDetails QLabel#metricCaption { color: #b1c8d7; font-size: 11px; }
            QWidget#aircraftDetails QLabel#metricValue { color: #ffffff; font-size: 24px; font-weight: 600; }
            QWidget#aircraftDetails QLabel#metricSource { color: #85ddd8; font-size: 11px; }
            QWidget#aircraftDetails QLabel#fieldNote { color: #a8becd; font-size: 10px; }
            QWidget#aircraftDetails QLabel#summaryCaption { color: #a8becd; font-size: 10px; }
            QWidget#aircraftDetails QLabel#summaryValue { color: #edf5fa; font-size: 12px; font-weight: 600; }
            QWidget#aircraftDetails QLabel#sectionCaption { color: #c3d6e4; font-size: 11px; font-weight: 600; }
            QFrame#broadcastSection { background: #142635; border: 1px solid #2b465a; border-radius: 5px; }
            QFrame#broadcastSection QToolButton { background: transparent; color: #d4e4ee; border: none; padding: 10px 8px; text-align: left; font: 11px 'Segoe UI'; }
            QFrame#broadcastSection QToolButton:hover { background: #213c50; }
            QFrame#broadcastSection QToolButton:focus, QPushButton#closeAircraft:focus, QToolButton#copyAircraftSummary:focus { border: 2px solid #8be1db; }
            QWidget#aircraftDetails QLabel#broadcastName { color: #afc7d7; font-size: 11px; }
            QWidget#aircraftDetails QLabel#broadcastValue { color: #eff5f9; font-size: 12px; }
            QWidget#aircraftDetails QScrollArea { background: #10202e; border: none; }
            QWidget#aircraftDetails QScrollBar:vertical { background: #10202e; width: 10px; margin: 0; }
            QWidget#aircraftDetails QScrollBar::handle:vertical { background: #496479; border-radius: 4px; min-height: 30px; }
            QWidget#aircraftDetails QScrollBar::add-line:vertical, QWidget#aircraftDetails QScrollBar::sub-line:vertical { height: 0; }
            QWidget#aircraftDetails QScrollBar::add-page:vertical, QWidget#aircraftDetails QScrollBar::sub-page:vertical { background: transparent; }
        """
        self._applied_text_size = "standard"
        self.setStyleSheet(self._base_stylesheet)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QFrame()
        header.setObjectName("nativeDetailsHeader")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(14, 12, 14, 12)
        header_layout.setSpacing(6)
        headline = QHBoxLayout()
        titlebox = QVBoxLayout()
        titlebox.setSpacing(1)
        titlebox.addWidget(_label("AIRCRAFT DETAILS", "detailEyebrow"))
        self.callsign = _label("Aircraft details", "detailsTitle", selectable=True)
        self.subtitle = _label("", "detailSubtitle", selectable=True)
        titlebox.addWidget(self.callsign)
        titlebox.addWidget(self.subtitle)
        headline.addLayout(titlebox, 1)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.copy_button = QToolButton()
        self.copy_button.setObjectName("copyAircraftSummary")
        self.copy_button.setText("Copy")
        self.copy_button.setAccessibleName("Copy local aircraft summary")
        self.copy_button.setToolTip("Copy local receiver summary to clipboard (excludes station coordinates and Flightradar24 API data)")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self.copy_summary)
        actions.addWidget(self.copy_button)
        self.customise_button = QToolButton()
        self.customise_button.setObjectName("customiseAircraftDetails")
        self.customise_button.setText("Customise…")
        self.customise_button.setAccessibleName("Customise aircraft details layout")
        self.customise_button.clicked.connect(self._open_layout_editor)
        actions.addWidget(self.customise_button)
        self.detach_button = QToolButton()
        self.detach_button.setObjectName("detachAircraftDetails")
        self.detach_button.setText("Detach")
        self.detach_button.setAccessibleName("Detach aircraft details to a separate window")
        self.detach_button.clicked.connect(self.requestDetach.emit)
        actions.addWidget(self.detach_button)
        actions.addStretch(1)
        close = QPushButton("×")
        close.setObjectName("closeAircraft")
        close.setFixedSize(30, 30)
        close.setAccessibleName("Close aircraft details")
        close.clicked.connect(self.closed.emit)
        headline.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        header_layout.addLayout(headline)
        header_layout.addLayout(actions)
        badges = QHBoxLayout()
        badges.setSpacing(8)
        self.status = _label("Waiting for a report", "detailReception")
        self.status.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.source = _label("Source not reported", "detailSource")
        badges.addWidget(self.status, 0)
        badges.addWidget(self.source, 1)
        header_layout.addLayout(badges)
        self.message = _label("", "detailMessage")
        header_layout.addWidget(self.message)
        outer.addWidget(header)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.content = QWidget()
        self.content.setObjectName("detailsContent")
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(12, 12, 12, 14)
        self.content_layout.setSpacing(10)
        self.overview_section = _DetailSection("Flight overview")
        self.overview_section.toggle.setChecked(True)
        self.overview_section.empty.hide()
        metric_grid = QGridLayout()
        self.overview_metric_grid = metric_grid
        metric_grid.setSpacing(8)
        self.metrics = {}
        for i, (key, title) in enumerate((("altitude", "Altitude"), ("speed", "Ground speed"),
                                          ("track", "Ground track"), ("vertical_rate", "Vertical rate"))):
            card = _MetricCard(title)
            self.metrics[key] = card
            self._register_field("overview", "metric_" + key, title, card)
            metric_grid.addWidget(card, i // 2, i % 2)
        self.overview_section.body_layout.addLayout(metric_grid)
        self.summary = QFrame()
        self.summary.setObjectName("positionSummary")
        summary_layout = QGridLayout(self.summary)
        self.overview_summary_grid = summary_layout
        summary_layout.setContentsMargins(12, 6, 12, 6)
        summary_layout.setHorizontalSpacing(12)
        summary_layout.setVerticalSpacing(8)
        summary_layout.setColumnStretch(0, 1)
        summary_layout.setColumnStretch(1, 1)
        self.summary_values = {}
        self.summary_notes = {}
        for i, (key, title) in enumerate((("latitude", "LATITUDE"), ("longitude", "LONGITUDE"),
                                         ("distance_nm", "FROM ANTENNA"), ("squawk", "SQUAWK"),
                                         ("on_ground", "FLIGHT STATE"), ("emergency_state", "EMERGENCY"))):
            box_widget = QWidget(self.summary)
            box_widget.setObjectName("overviewField_" + key)
            box = QVBoxLayout(box_widget)
            box.setContentsMargins(4, 3, 4, 3)
            box.setSpacing(2)
            value = _label("—", "summaryValue", selectable=True)
            note = _label("Not received", "fieldNote")
            self.summary_values[key] = value
            self.summary_notes[key] = note
            box.addWidget(_label(title, "summaryCaption"))
            box.addWidget(value)
            box.addWidget(note)
            summary_layout.addWidget(box_widget, i // 2, i % 2)
            self._register_field("overview", "summary_" + key, title.title(),
                                 (box_widget, box_widget.findChildren(QLabel)[0]))
        self.overview_section.body_layout.addWidget(self.summary)
        self.content_layout.addWidget(self.overview_section)
        self._register_section("overview", "Flight overview", self.overview_section)
        self.history_altitude = HistoryChart([
            ("altitude_baro", "Baro", "#6ce4d1"), ("altitude_gnss", "GNSS", "#c4a4fa"),
            ("altitude_unspecified", "Other", "#a4b9cb"),
        ], "ft")
        self.history_speed = HistoryChart([
            ("groundspeed", "Ground", "#6ce4d1"), ("indicated_airspeed", "IAS", "#edc381"),
            ("true_airspeed", "TAS", "#8fb9ff"),
        ], "kt")
        history_section = QFrame()
        history_section.setObjectName("historySection")
        history_layout = QVBoxLayout(history_section)
        history_layout.setContentsMargins(10, 10, 10, 8)
        history_layout.setSpacing(3)
        for title, chart in (("ALTITUDE · ft", self.history_altitude), ("SPEED · kt", self.history_speed)):
            history_layout.addWidget(_label(title, "sectionCaption"))
            history_layout.addWidget(chart)
        history_layout.addWidget(_label("Received samples · gaps show missing reports", "fieldNote"))
        self.history_chart_frame = history_section
        self.history_section = _DetailSection("Report history")
        self.history_section.empty.hide()
        self.history_section.body_layout.addWidget(history_section)
        self.content_layout.addWidget(self.history_section)
        self._register_section("history", "Report history", self.history_section)
        self.field_layouts = {}
        for title, fields in GROUPS:
            self._add_field_section(title, fields)
        self.planefinder_section = _DetailSection("Plane Finder aircraft details")
        self.planefinder_grid = QGridLayout()
        self.planefinder_grid.setColumnStretch(0, 1)
        self.planefinder_grid.setColumnStretch(1, 1)
        self.planefinder_grid.setHorizontalSpacing(8)
        self.planefinder_grid.setVerticalSpacing(4)
        self.planefinder_rows = {}
        for index, (key, label) in enumerate((
            ("registration", "Registration"),
            ("type", "Aircraft type"),
            ("flight_number", "Flight number"),
            ("route", "Route"),
        )):
            name = _label(label, "broadcastName")
            value = _label("Not reported", "broadcastValue", selectable=True)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.planefinder_grid.addWidget(name, index, 0)
            self.planefinder_grid.addWidget(value, index, 1)
            self.planefinder_rows[key] = value
            self._register_field("planefinder", key, label, (name, value))
        self.layout_grid_specs["planefinder"] = (
            "planefinder", self.planefinder_grid, lambda: list(self.planefinder_rows), 1
        )
        self.planefinder_note = _label("", "fieldNote")
        self.planefinder_note.setAccessibleName("Aircraft registration source and age")
        self.planefinder_grid.addWidget(self.planefinder_note, 4, 0, 1, 2)
        self.planefinder_section.body_layout.addLayout(self.planefinder_grid)
        self.photos_section = _DetailSection("Aircraft photos")
        self.photos_section.empty.hide()
        photo_help = _label("Aircraft photos load here automatically when a matching registration is available.", "fieldNote")
        photo_help.setAccessibleName("Public aircraft photo lookup privacy information")
        self.photos_section.body_layout.addWidget(photo_help)
        self.planefinder_photo_button = QPushButton("Retry photo lookup")
        self.planefinder_photo_button.setAccessibleName("Retry public aircraft photo lookup")
        self.planefinder_photo_button.clicked.connect(self._request_planefinder_photo)
        self.planefinder_photo_button.hide()
        self.photos_section.body_layout.addWidget(self.planefinder_photo_button)
        self.planefinder_photo_status = _label("", "fieldNote")
        self.planefinder_photo_status.setAccessibleName("Public aircraft photo status")
        self.planefinder_photo_status.setWordWrap(True)
        self.photos_section.body_layout.addWidget(self.planefinder_photo_status)
        self.planefinder_photo_layout = QVBoxLayout()
        self.planefinder_photo_layout.setSpacing(10)
        self.photos_section.body_layout.addLayout(self.planefinder_photo_layout)
        self.planefinder_page_button = QPushButton("Open Plane Finder aircraft page")
        self.planefinder_page_button.setAccessibleName("Open this aircraft on Plane Finder")
        self.planefinder_page_button.clicked.connect(self._open_planefinder_page)
        self.planefinder_page_button.hide()
        self.photos_section.body_layout.addWidget(self.planefinder_page_button)
        self.content_layout.addWidget(self.photos_section)
        self._register_section("photos", "Aircraft photos", self.photos_section)
        self.content_layout.addWidget(self.planefinder_section)
        self.content_layout.insertWidget(2, self.planefinder_section)
        self._register_section("planefinder", "Plane Finder aircraft details", self.planefinder_section)
        self.airframes_section = _DetailSection("Airframes aircraft information")
        self.airframes_grid = QGridLayout()
        self.airframes_grid.setColumnStretch(0, 1)
        self.airframes_grid.setColumnStretch(1, 1)
        self.airframes_rows = {}
        self.airframes_note = _label("", "fieldNote")
        self.airframes_note.setAccessibleName("Airframes aircraft data source and freshness")
        self.airframes_lookup_status = _label("", "fieldNote")
        self.airframes_lookup_status.setAccessibleName("Aircraft information lookup status")
        self.airframes_lookup_status.setWordWrap(True)
        self.airframes_lookup_button = QPushButton("Look up aircraft information")
        self.airframes_lookup_button.setAccessibleName("Look up public Airframes aircraft information")
        self.airframes_lookup_button.clicked.connect(self._request_airframes_lookup)
        self.airframes_section.body_layout.addWidget(self.airframes_lookup_button)
        self.airframes_section.body_layout.addWidget(self.airframes_lookup_status)
        self.airframes_flight_rows = {}
        self.airframes_flight_grid = QGridLayout()
        self.airframes_flight_grid.setColumnStretch(0, 1)
        self.airframes_flight_grid.setColumnStretch(1, 1)
        for index, (key, title) in enumerate((
            ("flight_number", "Flight number"), ("airline", "Airline"),
            ("airline_reference", "Airline reference"),
            ("origin", "Origin"), ("destination", "Destination"), ("flight_status", "Flight status"),
            ("flight_updated_at", "Flight data updated"),
            ("departure_time", "Departure"), ("arrival_time", "Arrival"),
        )):
            name = _label(title, "broadcastName")
            value = _label("Not returned", "broadcastValue", selectable=True)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.airframes_flight_grid.addWidget(name, index, 0)
            self.airframes_flight_grid.addWidget(value, index, 1)
            self.airframes_flight_rows[key] = value
            self._register_field("airframes", "flight_" + key, title, (name, value))
        self.layout_grid_specs["airframes_flight"] = (
            "airframes", self.airframes_flight_grid,
            lambda: ["flight_" + key for key in self.airframes_flight_rows], 1,
        )
        self.airframes_section.body_layout.addLayout(self.airframes_flight_grid)
        for index, (key, title) in enumerate((
            ("tail", "Registration"), ("iata", "IATA aircraft code"),
            ("icao_type", "ICAO aircraft type"), ("manufacturer", "Manufacturer"),
            ("manufacturer_model", "Model"), ("description", "Description"),
            ("owner", "Owner / operator"), ("military", "Military"),
        )):
            name = _label(title, "broadcastName")
            value = _label("Not reported", "broadcastValue", selectable=True)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.airframes_grid.addWidget(name, index, 0)
            self.airframes_grid.addWidget(value, index, 1)
            self.airframes_rows[key] = value
            self._register_field("airframes", "aircraft_" + key, title, (name, value))
        self.layout_grid_specs["airframes_aircraft"] = (
            "airframes", self.airframes_grid,
            lambda: ["aircraft_" + key for key in self.airframes_rows], 1,
        )
        self.airframes_grid.addWidget(self.airframes_note, len(self.airframes_rows), 0, 1, 2)
        self.airframes_section.body_layout.addLayout(self.airframes_grid)
        self.content_layout.addWidget(self.airframes_section)
        self.content_layout.insertWidget(3, self.airframes_section)
        self._register_section("airframes", "Airframes aircraft information", self.airframes_section)
        self.radio_reports_section = _DetailSection("Local radio decoder reports")
        self.radio_reports_layout = QVBoxLayout()
        self.radio_reports_layout.setContentsMargins(0, 0, 0, 0)
        self.radio_reports_layout.setSpacing(6)
        self.radio_reports_section.body_layout.addLayout(self.radio_reports_layout)
        self.content_layout.addWidget(self.radio_reports_section)
        self.content_layout.insertWidget(4, self.radio_reports_section)
        self._register_section("radio_reports", "Local radio decoder reports", self.radio_reports_section)
        self.extra_section = _DetailSection("Additional received data")
        self.extra_grid = QGridLayout()
        self.extra_grid.setColumnStretch(0, 1)
        self.extra_grid.setColumnStretch(1, 1)
        self.extra_section.body_layout.addLayout(self.extra_grid)
        self.content_layout.addWidget(self.extra_section)
        self._register_section("additional", "Additional received data", self.extra_section)
        self.layout_grid_specs["additional"] = (
            "additional", self.extra_grid, lambda: list(self.extra_rows), 2
        )
        footnote = _label("Aircraft registration and route can appear as separate provider data. They are not part of the received broadcast.", "fieldNote")
        self.notes_section = _DetailSection("Data notes")
        self.notes_section.empty.hide()
        self.notes_section.body_layout.addWidget(footnote)
        self.content_layout.addWidget(self.notes_section)
        self._register_section("notes", "Data notes", self.notes_section)
        self.content_layout.addStretch(1)
        self.scroll_area.setWidget(self.content)
        outer.addWidget(self.scroll_area, 1)
        self._build_api_data_sections()
        self._apply_layout()

    def _add_field_section(self, title, fields):
        section_id = "broadcast_" + re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
        section = _DetailSection(title)
        section.setProperty("detailSectionId", section_id)
        self.sections[title] = section
        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        self.field_layouts[title] = grid
        field_ids = []
        section.body_layout.addLayout(grid)
        for i, (key, label, kind) in enumerate(fields):
            name = _label(label, "broadcastName")
            value = _label("Not received", "broadcastValue", selectable=True)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            note = _label("", "fieldNote")
            note.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(name, i * 2, 0)
            grid.addWidget(value, i * 2, 1)
            grid.addWidget(note, i * 2 + 1, 0, 1, 2)
            self.rows[key] = (value, note, kind, label)
            self.row_widgets[key] = (name, value, note)
            field_ids.append(key)
            self.field_section_ids[key] = section_id
            self._register_field(section_id, key, label, (name, value, note))
        if title == "Signal integrity & capability":
            section.body_layout.addWidget(_label("Received level is relative to receiver full scale. Accuracy and integrity codes describe the aircraft’s broadcast.", "fieldNote"))
        self.content_layout.addWidget(section)
        self._register_section(section_id, title, section)
        self.layout_grid_specs[section_id] = (section_id, grid, lambda values=field_ids: values, 2)

    def set_detail(self, detail, input_type="usb", connection_error=False):
        """Apply a detail endpoint response without rebuilding or scrolling the pane."""
        if not isinstance(detail, dict):
            detail = {}
        detail = dict(detail)
        next_icao = str(detail.get("icao") or "").upper()
        pending = self.pending_enrichment.pop(next_icao, None) if next_icao else None
        if isinstance(pending, dict):
            response_callsign = str(pending.get("callsign") or "").strip().casefold()
            detail_callsign = str(detail.get("callsign") or "").strip().casefold()
            response_first = pending.get("first_seen")
            detail_first = detail.get("first_seen")
            mismatch = (
                response_callsign and detail_callsign and response_callsign != detail_callsign
                or isinstance(response_first, (int, float)) and isinstance(detail_first, (int, float))
                and response_first != detail_first
            )
            if not mismatch:
                detail = self._merge_enrichment(detail, pending)
        previous_icao = self.snapshot.get("icao")
        encounter_changed = False
        if next_icao and str(previous_icao or "").upper() == next_icao:
            context = self.snapshot.get("airframes_enrichment_context")
            if isinstance(context, dict):
                previous_callsign = str(context.get("callsign") or "").strip().casefold()
                next_callsign = str(detail.get("callsign") or "").strip().casefold()
                previous_first = context.get("first_seen")
                next_first = detail.get("first_seen")
                encounter_changed = (
                    previous_callsign and next_callsign and previous_callsign != next_callsign
                    or isinstance(previous_first, (int, float)) and isinstance(next_first, (int, float))
                    and previous_first != next_first
                )
                if encounter_changed:
                    self._clear_airframes_enrichment(detail)
                    context = None
                elif "_airframes_enrichment_context" not in detail:
                    detail["_airframes_enrichment_context"] = context
            for key in ("airframes", "flight", "radio_source", "radio_messages", "airframes_photo_registration", "api_data"):
                if key not in detail and key in self.snapshot:
                    if not encounter_changed:
                        detail[key] = self.snapshot[key]
        next_icao = detail.get("icao")
        previous_registration = self._planefinder_registration(self.snapshot)
        next_registration = self._planefinder_registration(detail)
        selection_changed = next_icao != previous_icao or next_registration != previous_registration
        if selection_changed or encounter_changed:
            self._clear_planefinder_photo()
            self.photo_auto_target = None
            self.airframes_lookup_pending = False
            self.airframes_request_status = ""
        if next_icao and next_icao != previous_icao:
            self.scroll_area.verticalScrollBar().setValue(0)
        self.snapshot = dict(detail)
        self.input_type = input_type
        self.connection_error = bool(connection_error)
        self.lost = False
        self.error_message = ""
        if self.photo_request_target and self._photo_lookup_eligible() is None:
            self._clear_planefinder_photo()
            self.photo_auto_target = None
        self.updated_at = time.time()
        self._render()
        if encounter_changed:
            # Mark this encounter's photo target as already considered. A receiver
            # refresh must not silently start new remote requests for a replacement
            # encounter that happens to have the same ICAO and registration.
            provider = self._photo_lookup_provider()
            self.photo_auto_provider = provider
            self.photo_auto_target = self._photo_lookup_eligible(provider) if provider else None
        else:
            self._load_photos_for_selected_aircraft()

    def set_enrichment(self, response):
        """Apply one selected-aircraft enrichment only to the same ICAO row."""
        if not isinstance(response, dict):
            return False
        icao = str(self.snapshot.get("icao") or "").upper()
        response_icao = str(response.get("icao") or "").upper()
        if not re.fullmatch(r"[0-9A-F]{6}", response_icao):
            return False
        if not icao:
            self.pending_enrichment[response_icao] = dict(response)
            return True
        if response_icao != icao:
            return False
        response_callsign = str(response.get("callsign") or "").strip().casefold()
        current_callsign = str(self.snapshot.get("callsign") or "").strip().casefold()
        response_first_seen = response.get("first_seen")
        current_first_seen = self.snapshot.get("first_seen")
        if response_callsign and current_callsign and response_callsign != current_callsign:
            return False
        if (isinstance(response_first_seen, (int, float))
                and isinstance(current_first_seen, (int, float))
                and response_first_seen != current_first_seen):
            return False
        self.airframes_lookup_pending = False
        self.airframes_request_status = ""
        detail = dict(self.snapshot)
        detail = self._merge_enrichment(detail, response)
        self.set_detail(detail, self.input_type, self.connection_error)
        return True

    @staticmethod
    def _merge_enrichment(detail, response):
        detail = dict(detail)
        detail["airframes_enrichment_context"] = {
            "callsign": response.get("callsign"),
            "first_seen": response.get("first_seen"),
        }
        airframes = response.get("airframes")
        detail["airframes"] = airframes if isinstance(airframes, dict) else {}
        flight = response.get("flight")
        detail["flight"] = flight if isinstance(flight, dict) else {}
        local = response.get("local") if isinstance(response.get("local"), dict) else {}
        detail["radio_source"] = local.get("radio_source")
        detail["radio_messages"] = local.get("messages") if isinstance(local.get("messages"), list) else []
        if isinstance(response.get("api_data"), dict):
            detail["api_data"] = response["api_data"]
        photo_registration = response.get("photo_registration")
        if isinstance(photo_registration, str):
            detail["airframes_photo_registration"] = photo_registration
        else:
            detail.pop("airframes_photo_registration", None)
        return detail

    @staticmethod
    def _clear_airframes_enrichment(detail):
        for key in ("airframes", "flight", "radio_source", "radio_messages",
                    "airframes_photo_registration", "airframes_enrichment_context"):
            detail.pop(key, None)

    def set_flarm_track(self, track):
        """Show one privacy-permitted local FLARM observation in this pane."""
        track = track if isinstance(track, dict) else {}
        detail = {
            'icao': '',
            'callsign': track.get('callsign') or track.get('registration') or 'Nearby aircraft',
            'source': 'flarm',
            'data_source': 'FLARM secondary receiver',
            'last_seen': track.get('observed_at'),
            'seen': max(0, time.time() - track.get('observed_at', time.time()))
                    if isinstance(track.get('observed_at'), (int, float)) else 0,
        }
        if isinstance(track.get('altitude_m'), (int, float)):
            detail['altitude'] = track['altitude_m'] * 3.280839895
        if isinstance(track.get('ground_speed_kts'), (int, float)):
            detail['groundspeed'] = track['ground_speed_kts']
        if isinstance(track.get('heading_deg'), (int, float)):
            detail['track'] = track['heading_deg']
        self._clear_planefinder_photo()
        self.set_detail(detail, 'flarm')

    def set_error(self, message="Details temporarily unavailable"):
        """Show a transient details-fetch failure while retaining the latest report."""
        self._clear_planefinder_photo()
        self.photo_auto_target = None
        self.error_message = str(message)
        self._render()

    def mark_lost(self):
        """Retain the last snapshot and mark its source aircraft as expired."""
        self._clear_planefinder_photo()
        self.photo_auto_target = None
        self.lost = True
        self.connection_error = False
        self.error_message = ""
        self._render()

    def clear(self):
        self._clear_planefinder_photo()
        self.snapshot = {}
        self.pending_enrichment.clear()
        self.lost = False
        self.connection_error = False
        self.error_message = ""
        self._render()

    def copy_summary(self):
        row = self.snapshot
        if not row or row.get("source") in ("fr24-api", "flarm", "radarcape-http", "api-data"):
            return ""
        icao = str(row.get("icao") or "Unknown")
        callsign = str(row.get("callsign") or "").strip() or "—"
        alt_key = self._choose_field(("altitude_baro", "altitude_gnss", "altitude_unspecified", "altitude"))
        alt_text = _fmt_number(row.get(alt_key), "ft") if _present(row.get(alt_key)) else "Not received"
        spd_text = _fmt_number(row.get("groundspeed"), "kt", 1) if _present(row.get("groundspeed")) else "Not received"
        trk_key = self._choose_field(("track", "true_track"))
        trk_text = _fmt_number(row.get(trk_key), "°", 1) if _present(row.get(trk_key)) else "Not received"
        vr_key = self._choose_field(("vertical_rate", "baro_vertical_rate", "gnss_vertical_rate", "inertial_vertical_rate", "vertical_rate_unspecified"))
        vr_text = _fmt_number(row.get(vr_key), "ft/min") if _present(row.get(vr_key)) else "Not received"
        squawk = str(row.get("squawk") or "Not received")
        state = _display("on_ground", row.get("on_ground"), "ground", row) if _present(row.get("on_ground")) else "Not received"
        lines = [
            f"Aircraft: {callsign} (ICAO24 {icao})",
            f"Source: {row.get('data_source') or 'Local receiver'}",
            f"Flight state: {state}",
            f"Altitude: {alt_text}",
            f"Ground speed: {spd_text}",
            f"Track: {trk_text}",
            f"Vertical rate: {vr_text}",
            f"Squawk: {squawk}",
        ]
        summary = "\n".join(lines)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.clipboard().setText(summary)
        self.message.setText("Copied local receiver summary to clipboard.")
        return summary

    def _field_age(self, key):
        stamp = (self.snapshot.get("field_times") or {}).get(key)
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) and math.isfinite(stamp):
            return max(0, time.time() - stamp)
        age = (self.snapshot.get("field_ages") or {}).get(key)
        if isinstance(age, (int, float)) and not isinstance(age, bool) and math.isfinite(age):
            return max(0, age + time.time() - self.updated_at)
        return None

    def _field_note(self, key, *, provenance=True):
        row = self.snapshot
        age = self._field_age(key)
        if not _present(row.get(key)):
            if age is None:
                return "Not received"
            note = "Stale · unavailable · " + _age_text(age)
        else:
            note = _age_text(age) if age is not None else "Age not reported"
        if (self.lost or self.connection_error or self.error_message) and key != "icao":
            note = "Last known · " + note
        source = (row.get("field_sources") or {}).get(key)
        if source is None and key.startswith("api_"):
            source = "Flightradar24 API"
        if provenance and source:
            note += " · via " + str(source)
        return note

    def _choose_field(self, keys):
        return next((key for key in keys if _present(self.snapshot.get(key))),
                    next((key for key in keys if self._field_age(key) is not None), keys[0]))

    def _render_overview(self):
        row = self.snapshot
        altitude_key = self._choose_field(("altitude_baro", "altitude_gnss", "altitude_unspecified", "altitude"))
        altitude_source = {"altitude_baro": "Barometric", "altitude_gnss": "GNSS",
                           "altitude_unspecified": "Source unspecified"}.get(altitude_key, str(row.get("altitude_source") or "Source unspecified"))
        track_key = self._choose_field(("track", "true_track"))
        rate_key = self._choose_field(("vertical_rate", "baro_vertical_rate", "gnss_vertical_rate",
                                       "inertial_vertical_rate", "vertical_rate_unspecified"))
        rate_source = {"baro_vertical_rate": "Barometric", "gnss_vertical_rate": "GNSS",
                       "inertial_vertical_rate": "Inertial", "vertical_rate_unspecified": "Source unspecified"}.get(rate_key, str(row.get("vr_source") or "Source unspecified"))
        for name, key, source, digits in (
            ("altitude", altitude_key, "ft · " + altitude_source, 0),
            ("speed", "groundspeed", "kt · Ground speed", 1),
            ("track", track_key, "° · " + ("True track" if track_key == "true_track" else "Ground track"), 1),
            ("vertical_rate", rate_key, "ft/min · " + rate_source, 0),
        ):
            value = _fmt_number(row.get(key), digits=digits) if _present(row.get(key)) else "—"
            self.metrics[name].set_value(key, value, source, self._field_note(key, provenance=False))
        for key, value_label in self.summary_values.items():
            kind = self.rows[key][2]
            value = _display(key, row.get(key), kind, row) if _present(row.get(key)) else "—"
            value_label.setText(value)
            self.summary_notes[key].setText(self._field_note(key, provenance=False))

    def _render(self):
        row = self.snapshot
        local_available = bool(row) and row.get("source") not in ("fr24-api", "flarm", "radarcape-http", "api-data")
        self.copy_button.setEnabled(local_available)
        self.copy_button.setToolTip(
            "Copy local receiver summary to clipboard"
            if local_available else
            "Summary copy is available for local receiver aircraft only"
        )
        icao = str(row.get("icao", ""))
        callsign = row.get("callsign")
        self.callsign.setText(str(callsign).strip() if _present(callsign) else icao or "Aircraft details")
        if row.get("source") == "flarm":
            self.subtitle.setText("FLARM local track · not an ICAO24 identity")
        elif row.get("source") == "radarcape-http":
            self.subtitle.setText("ICAO24  " + icao + " · Radarcape snapshot")
        elif row.get("source") == "api-data":
            identity = icao or str(callsign or "Provider result")
            self.subtitle.setText(("ICAO24  " + identity if icao else identity) + " · External API result")
        elif row.get("source") == "fr24-api" and str(icao).startswith("FR24:"):
            self.subtitle.setText("Flightradar24 record ID  " + str(icao)[5:])
        else:
            self.subtitle.setText("ICAO24  " + icao if icao else "Callsign not received")
        source = row.get("data_source") or "Source not reported"
        if row.get("source") == "flarm":
            source = "FLARM · secondary receiver"
        elif row.get("source") == "radarcape-http":
            source = row.get("data_source") or "Radarcape · display data"
        elif row.get("source") == "fr24-api":
            source = "Flightradar24 API · display data"
        elif row.get("source") == "api-data":
            source = str(row.get("data_source") or "External API provider") + " · display data"
        elif row.get("fr24_data") is not None:
            source = "Flightradar24 API · supplemental data; local receiver report shown"
        elif self.input_type == "iq-file":
            source = "Recorded " + source
        elif self.input_type == "usb" and row.get("data_source"):
            source = "Terrestrial " + source
        else:
            transport = {"beast-tcp": "Beast TCP", "beast-serial": "Beast serial", "avr-tcp": "AVR TCP",
                         "avr-serial": "AVR serial", "sbs-tcp": "SBS TCP"}.get(self.input_type)
            if transport:
                source += " via " + transport
        self.source.setText(source)
        seen = None
        if isinstance(row.get("last_seen"), (int, float)) and math.isfinite(row["last_seen"]):
            seen = max(0, time.time() - row["last_seen"])
        elif isinstance(row.get("seen"), (int, float)) and math.isfinite(row["seen"]):
            seen = max(0, row["seen"] + time.time() - self.updated_at)
        state = "receiving"
        if row.get("source") == "flarm":
            state = "quiet" if seen is not None and seen > 15 else "receiving"
            self.status.setText("FLARM local track")
            self.message.setText("Last received " + _age_text(seen) if seen is not None else "Reception time not reported")
        elif row.get("source") == "fr24-api":
            if self.error_message:
                state = "error"
                self.status.setText("API details unavailable")
                self.message.setText(self.error_message)
            else:
                state = "quiet" if seen is not None and seen > 60 else "receiving"
                self.status.setText("Flightradar24 API data")
                self.message.setText("API position reported " + _age_text(seen)
                                     if seen is not None else "API position time not reported")
        elif row.get("source") == "radarcape-http":
            state = "quiet" if seen is not None and seen > 60 else "receiving"
            self.status.setText("Radarcape aircraft-list data")
            self.message.setText("Aircraft-list report " + _age_text(seen)
                                 if seen is not None else "Report time not available")
        elif row.get("source") == "api-data":
            state = "quiet" if seen is not None and seen > 900 else "receiving"
            self.status.setText("External API data")
            self.message.setText("Provider position reported " + _age_text(seen)
                                 if seen is not None else "Provider flight information")
        elif self.connection_error:
            state = "error"
            self.status.setText("Connection interrupted")
            self.message.setText("Receiver connection interrupted. Showing last known reports.")
        elif self.lost:
            state = "quiet"
            self.status.setText("Signal lost")
            self.message.setText("Reception stopped. Showing this aircraft’s last known reports.")
        elif not row:
            state = "waiting"
            self.status.setText("Waiting for a report")
            self.message.setText("Select an aircraft on the map or in the list.")
        else:
            quiet = seen is not None and seen > 15
            state = "quiet" if quiet or self.error_message else "receiving"
            self.status.setText("Details unavailable" if self.error_message else "Recorded reception" if self.input_type == "iq-file" else "Reception quiet" if quiet else "Receiving")
            self.message.setText(self.error_message or ("Last received " + _age_text(seen) if seen is not None else "Reception time not reported"))
        if self.status.property("state") != state:
            self.status.setProperty("state", state)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
        for key, (value_label, note_label, kind, _label_text) in self.rows.items():
            value = row.get(key)
            age = self._field_age(key)
            value_label.setText("Stale · unavailable" if not _present(value) and age is not None else _display(key, value, kind, row))
            note = self._field_note(key)
            if key == "vertical_rate" and row.get("vr_source"):
                note += " · " + str(row["vr_source"])
            note_label.setText(note.replace("Stale · unavailable · ", "") if age is not None or _present(value) else "")
            provenance = (row.get("field_sources") or {}).get(key)
            value_label.setToolTip("Received via " + str(provenance) if provenance else "")
            field_visible = _present(value) or age is not None
            section_id = self.field_section_ids.get(key)
            if section_id:
                self.layout_field_data_visibility[(section_id, key)] = field_visible
            for widget in self.row_widgets[key]:
                widget.setVisible(field_visible)
        for title, fields in GROUPS:
            count = sum(_present(row.get(key)) or self._field_age(key) is not None for key, _label_text, _kind in fields)
            section = self.sections[title]
            section.empty.setVisible(count == 0)
            section_id = self.field_section_ids[fields[0][0]]
            self._set_section_caption(section_id, count if count else 0)
            section.toggle.setAccessibleDescription(("Expanded" if section.toggle.isChecked() else "Collapsed") + f"; {count} received fields")
        self._render_overview()
        self._render_planefinder(row)
        self._update_extra(row)
        self._render_api_data(row.get("api_data"))
        history = row.get("history") if isinstance(row.get("history"), list) else []
        self.history_altitude.set_samples(history)
        self.history_speed.set_samples(history)
        api_only = row.get("source") == "api-data" or self.input_type == "api-data"
        persistent_local_sections = {
            "overview", "history", "notes",
            *(section_id for section_id in self.layout_sections if section_id.startswith("broadcast_")),
        }
        if api_only:
            for section_id in self.layout_sections:
                if section_id not in ("api_positions", "api_flights"):
                    self.layout_data_visibility[section_id] = False
        else:
            for section_id in persistent_local_sections:
                self.layout_data_visibility[section_id] = True
        if api_only:
            api_identity = (row.get("icao"), row.get("callsign"), row.get("data_source"))
            new_api_selection = api_identity != self.selected_api_detail_identity
            self.selected_api_detail_identity = api_identity
            if new_api_selection:
                data = row["api_data"] if isinstance(row.get("api_data"), dict) else {}
                for section_id, property_name in (("api_positions", "positions"), ("api_flights", "flights")):
                    records = data.get(property_name) if isinstance(data.get(property_name), list) else []
                    if records and self._is_section_layout_visible(section_id):
                        self.layout_sections[section_id]["widget"].toggle.setChecked(True)
        else:
            self.selected_api_detail_identity = None
        self._apply_layout()
        if api_only and new_api_selection:
            self.scroll_area.verticalScrollBar().setValue(0)

    def _update_extra(self, row):
        known = set(self.rows) | IGNORED_EXTRA
        reported_keys = set(row) | set(row.get("field_times") or {}) | set(row.get("field_ages") or {})
        scalars = [(key, row.get(key)) for key in reported_keys
                   if key not in known and not isinstance(row.get(key), dict)
                   and (_present(row.get(key)) or self._field_age(key) is not None)]
        api_data = row.get("fr24_data")
        if isinstance(api_data, dict):
            for key, value in api_data.items():
                display_key = "api_" + str(key)
                value = None if value is None else _api_display_value(value)
                scalars.append((display_key, value))
        radio_source = row.get("radio_source")
        if isinstance(radio_source, dict):
            for key in ("protocol", "callsign", "registration", "flight", "route", "origin", "destination"):
                value = radio_source.get(key)
                if _present(value) and isinstance(value, (str, int, float)):
                    scalars.append(("radio_" + ("flight_number" if key == "flight" else key), value))
        keys = {key for key, _ in scalars}
        for key in self.extra_rows:
            self.layout_field_data_visibility[("additional", key)] = key in keys
        ordered = sorted(scalars)
        for key, val in ordered:
            value_text = (_display(key, val, "boolean" if isinstance(val, bool) else "text", row)
                          if _present(val) else "Not reported" if key.startswith("api_") else "Stale · unavailable")
            if key in self.extra_rows:
                self.extra_rows[key][1].setText(value_text)
            else:
                label_text = ("Flightradar24 · " + key[4:].replace("_", " ").capitalize()
                              if key.startswith("api_") else EXTRA_LABELS.get(key, key.replace("_", " ").capitalize()))
                label = _label(label_text, "broadcastName")
                value = _label(value_text, "broadcastValue", selectable=True)
                value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.extra_rows[key] = (label, value)
                self.extra_notes[key] = _label("", "fieldNote")
                self.extra_notes[key].setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                label_text = ("Flightradar24 · " + key[4:].replace("_", " ").capitalize()
                              if key.startswith("api_") else EXTRA_LABELS.get(key, key.replace("_", " ").capitalize()))
                self._register_field("additional", key, label_text,
                                     (label, value, self.extra_notes[key]))
                self.layout_field_data_visibility[("additional", key)] = True
            self.extra_notes[key].setText(self._field_note(key).replace("Stale · unavailable · ", ""))
        while self.extra_grid.count():
            self.extra_grid.takeAt(0)
        for index, (key, _val) in enumerate(ordered):
            label, value = self.extra_rows[key]
            self.extra_grid.addWidget(label, index * 2, 0)
            self.extra_grid.addWidget(value, index * 2, 1)
            self.extra_grid.addWidget(self.extra_notes[key], index * 2 + 1, 0, 1, 2)
        self.layout_data_visibility["additional"] = bool(ordered)
        self.extra_section.empty.setVisible(not ordered)
        self._set_section_caption("additional", len(ordered))
        self._render_airframes(row.get("airframes"), row.get("flight"), row)
        self._render_radio_reports(row.get("radio_source"), row.get("radio_messages"))

    def _render_radio_reports(self, identity, messages):
        if not isinstance(identity, dict):
            identity = {}
        rows = [item for item in messages if isinstance(item, dict)] if isinstance(messages, list) else []
        rows = rows[-20:]
        while self.radio_reports_layout.count():
            item = self.radio_reports_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        if identity:
            received = identity.get("received_at")
            freshness = self._format_stamp(received)
            summary = " · ".join(str(value) for value in (
                identity.get("registration"), identity.get("flight"), identity.get("type"),
                ("heard " + freshness) if freshness else None,
            ) if value)
            self.radio_reports_layout.addWidget(_label(
                "Matched local decoder identity" + (" · " + summary if summary else ""), "fieldNote"))
        for report in rows:
            protocol = str(report.get("protocol") or "Radio").upper()[:24]
            stamp = self._format_stamp(report.get("received_at") or report.get("timestamp")) or "time unavailable"
            title = _label(f"{protocol} · {stamp}", "broadcastName")
            payload = report.get("text")
            if not isinstance(payload, str) or not payload.strip():
                native = report.get("decoder_payload")
                payload = native.get("message") or native.get("text") if isinstance(native, dict) else ""
            body_text = " ".join(payload.split())[:4096] if isinstance(payload, str) else ""
            identity_text = " · ".join(str(value) for value in (
                report.get("registration"), report.get("callsign"), report.get("icao"),
                report.get("message_type"),
            ) if value)
            body = _label(" · ".join(value for value in (identity_text, body_text) if value)
                          or "Decoded report contains no displayable text.", "broadcastValue", selectable=True)
            self.radio_reports_layout.addWidget(title)
            self.radio_reports_layout.addWidget(body)
        visible = bool(identity or rows)
        self.layout_data_visibility["radio_reports"] = visible
        self.radio_reports_section.empty.setVisible(not visible)
        self._set_section_caption("radio_reports", len(rows))

    @staticmethod
    def _format_stamp(value):
        stamp = value
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    return ""
                stamp = parsed.timestamp()
            except (ValueError, OverflowError):
                return ""
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) and math.isfinite(stamp) and stamp > 0:
            return _age_text(max(0, time.time() - stamp))
        return ""

    def _airframes_lookup_eligible(self, row=None):
        row = row if isinstance(row, dict) else self.snapshot
        icao = str(row.get("icao") or "").upper()
        return bool(
            not self.lost and not self.connection_error
            and self.input_type not in ("iq-file", "practice")
            and row.get("source") not in ("fr24-api", "flarm", "practice", "radarcape-http", "api-data")
            and re.fullmatch(r"[0-9A-F]{6}", icao)
        )

    def _request_airframes_lookup(self):
        if self._airframes_lookup_eligible():
            icao = str(self.snapshot.get("icao") or "").upper()
            self.set_airframes_lookup_status("Looking up aircraft identity and flight information…",
                                              pending=True, icao=icao)
            self.airframesLookupRequested.emit(icao)

    def set_airframes_lookup_status(self, message="", *, pending=False, icao=None):
        current = str(self.snapshot.get("icao") or "").upper()
        if icao and str(icao).upper() != current:
            return
        self.airframes_lookup_pending = bool(pending)
        self.airframes_request_status = self._safe_text(message, 240)
        self.airframes_lookup_status.setText(self.airframes_request_status)
        self.airframes_lookup_button.setEnabled(
            self._airframes_lookup_eligible() and not self.airframes_lookup_pending
        )

    def _render_airframes(self, response, flight=None, row=None):
        if not isinstance(response, dict):
            response = {}
        row = row if isinstance(row, dict) else self.snapshot
        lookup_eligible = self._airframes_lookup_eligible(row)
        self.airframes_lookup_button.setVisible(lookup_eligible)
        self.airframes_lookup_button.setEnabled(lookup_eligible and not self.airframes_lookup_pending)
        if response.get("state") == "ready":
            self.airframes_lookup_button.setText("Refresh aircraft information")
        elif response.get("state") in ("empty", "error"):
            self.airframes_lookup_button.setText("Retry aircraft information lookup")
        else:
            self.airframes_lookup_button.setText("Look up aircraft information")
        flight = flight if isinstance(flight, dict) else {}
        flight_labels = {
            "flight_number": "Flight number", "airline": "Airline",
            "airline_reference": "Airline reference",
            "origin": "Origin", "destination": "Destination", "flight_status": "Flight status",
            "flight_updated_at": "Flight data updated",
            "departure_time": "Departure", "arrival_time": "Arrival",
        }
        for key in self.airframes_flight_rows:
            value = flight.get(key)
            text = " ".join(str(value).split())[:180] if isinstance(value, str) else ""
            if key in ("origin", "destination") and text:
                name = flight.get(key + "_name")
                if isinstance(name, str):
                    name = " ".join(name.split())[:140]
                    if name and name.casefold() != text.casefold():
                        text = f"{text} — {name}"
            elif key in ("origin", "destination"):
                name = flight.get(key + "_name")
                text = " ".join(name.split())[:140] if isinstance(name, str) else ""
            self.airframes_flight_rows[key].setText(text or "Not returned")
            self.airframes_flight_rows[key].setAccessibleName(flight_labels[key] + ", from flight lookup")
        flight_source = flight.get("source") if isinstance(flight.get("source"), str) else ""
        flight_message = flight.get("message") if isinstance(flight.get("message"), str) else ""
        self.airframes_lookup_status.setText(
            self.airframes_request_status or self._safe_text(flight_message or flight_source, 240)
        )
        state = response.get("state")
        if state != "ready":
            for value in self.airframes_rows.values():
                value.setText("Not reported")
            self.airframes_note.setText(
                str(response.get("message") or "Select an aircraft and enable Airframes information lookups.")
                if state == "error" else ""
            )
            self.layout_data_visibility["airframes"] = (
                lookup_eligible or state in ("error", "empty")
                or any(value.text() != "Not returned" for value in self.airframes_flight_rows.values())
            )
            return
        airframe = response.get("airframe")
        if not isinstance(airframe, dict):
            self.layout_data_visibility["airframes"] = False
            return
        labels = {
            "tail": ("Registration", "tail"),
            "iata": ("IATA aircraft code", "iata"),
            "icao_type": ("ICAO aircraft type", "icao_type"),
            "manufacturer": ("Manufacturer", "manufacturer"),
            "manufacturer_model": ("Model", "manufacturer_model"),
            "description": ("Description", "description"),
            "owner": ("Owner / operator", "owner"),
            "military": ("Military", "military"),
        }
        populated = False
        for key, value in self.airframes_rows.items():
            raw = airframe.get(key)
            if key == "military" and isinstance(raw, bool):
                text = "Yes" if raw else "No"
                populated = True
            elif isinstance(raw, (str, int, float)) and not isinstance(raw, bool):
                text = " ".join(str(raw).split())[:180] or "Not reported"
                populated = populated or text != "Not reported"
            else:
                text = "Not reported"
            value.setText(text)
            value.setAccessibleName(labels[key][0] + ", from Airframes")
        updated = airframe.get("updated_at")
        age_text = self._format_stamp(updated)
        age = " · updated " + age_text if age_text else ""
        self.airframes_note.setText("Data provided by Airframes.io and its community of feeders · " +
                                    str(airframe.get("source") or "Airframes") + age)
        has_flight = any(value.text() != "Not returned" for value in self.airframes_flight_rows.values())
        self.layout_data_visibility["airframes"] = populated or has_flight or lookup_eligible

    def _render_planefinder(self, row):
        metadata = row.get("planefinder")
        planefinder_available = (isinstance(metadata, dict)
                                 and row.get("source") not in ("fr24-api", "flarm", "radarcape-http") and not self.lost
                                 and self._planefinder_metadata_is_fresh(metadata))
        if not planefinder_available:
            for value in self.planefinder_rows.values():
                value.setText("Not reported")
            registration = ""
            self.planefinder_note.clear()
            self.planefinder_page_button.setVisible(bool(self._airframes_photo_registration(row)))
        else:
            labels = {
                "registration": "Registration",
                "type": "Aircraft type",
                "flight_number": "Flight number",
                "route": "Route",
            }
            for key in labels:
                value = metadata.get(key)
                text = " ".join(str(value).split()) if isinstance(value, str) else ""
                if len(text) > 160:
                    text = text[:157] + "…"
                self.planefinder_rows[key].setText(text or "Not reported")
            provider = metadata.get("provider")
            provider_text = " ".join(provider.split()) if isinstance(provider, str) else "Plane Finder"
            stamp = metadata.get("received_at")
            age = _age_text(time.time() - stamp) if isinstance(stamp, (int, float)) and math.isfinite(stamp) else "age unavailable"
            self.planefinder_note.setText(f"{provider_text} metadata · received {age}")
            registration = self._planefinder_registration(row)
            self.planefinder_page_button.setVisible(bool(registration))
        provider = self._photo_lookup_provider()
        eligible = self._photo_lookup_eligible(provider) if provider else None
        target_registration = eligible[1] if eligible else ""
        icao = str(row.get("icao") or "")
        target = (icao, target_registration) if target_registration else None
        if self.photo_display_target != target or self.photo_display_provider != provider:
            self._clear_planefinder_photo()
        photo_lookup_in_progress = self.photo_request_target is not None
        photo_gallery_empty = self.planefinder_photo_layout.count() == 0
        self.planefinder_photo_button.setVisible(
            bool(eligible) and (photo_lookup_in_progress or photo_gallery_empty)
        )
        self.planefinder_photo_button.setText(
            "Retry credited public photo lookup" if self.photo_request_target is None else "Photo lookup in progress"
        )
        self.planefinder_photo_button.setEnabled(self.photo_request_target is None)
        if not planefinder_available and eligible and provider == "airframes":
            self.planefinder_note.setText(
                "Registration matched from the exact Airframes aircraft record · credited public photos are sourced separately."
            )
        self.planefinder_section.toggle.setText("Aircraft identity and public photos")
        self.layout_data_visibility["planefinder"] = planefinder_available
        self.layout_data_visibility["photos"] = (
            bool(self._airframes_photo_registration(row)) or bool(self._planefinder_registration(row))
            or bool(self.photo_request_target) or self.planefinder_photo_layout.count() > 0
        )

    @staticmethod
    def _planefinder_registration(row):
        metadata = row.get("planefinder") if isinstance(row, dict) else None
        if not isinstance(metadata, dict):
            return ""
        registration = metadata.get("registration")
        if not isinstance(registration, str):
            return ""
        registration = "".join(registration.split()).upper()
        return registration if re.fullmatch(r"[A-Z0-9-]{1,16}", registration) else ""

    @staticmethod
    def _planefinder_metadata_is_fresh(metadata):
        now = time.time()
        expires_at = metadata.get("expires_at")
        if isinstance(expires_at, (int, float)) and not isinstance(expires_at, bool):
            return math.isfinite(expires_at) and now < expires_at
        received_at = metadata.get("received_at")
        return (isinstance(received_at, (int, float)) and not isinstance(received_at, bool)
                and math.isfinite(received_at) and 0 <= now - received_at <= 6 * 60 * 60)

    def _photo_lookup_provider(self):
        metadata = self.snapshot.get("planefinder")
        if (isinstance(metadata, dict) and self._planefinder_metadata_is_fresh(metadata)
                and self._planefinder_registration(self.snapshot)):
            return "planefinder"
        return "airframes" if self._airframes_photo_registration(self.snapshot) else None

    @staticmethod
    def _airframes_photo_registration(row):
        response = row.get("airframes") if isinstance(row, dict) else None
        if not isinstance(response, dict) or response.get("state") != "ready":
            return ""
        airframe = response.get("airframe")
        registration = row.get("airframes_photo_registration") if isinstance(row, dict) else None
        tail = airframe.get("tail") if isinstance(airframe, dict) else None
        if (not isinstance(registration, str) or not isinstance(tail, str)
                or registration.strip().upper() != tail.strip().upper()):
            return ""
        registration = registration.strip().upper()
        return registration if re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,15}", registration) else ""

    def _photo_lookup_eligible(self, provider=None):
        if (self.lost or self.connection_error or self.input_type in ("iq-file", "practice")
                or self.snapshot.get("source") in ("fr24-api", "flarm", "practice", "radarcape-http", "api-data")):
            return None
        provider = provider or self._photo_lookup_provider()
        registration = (self._planefinder_registration(self.snapshot)
                        if provider == "planefinder" else self._airframes_photo_registration(self.snapshot)
                        if provider == "airframes" else "")
        icao = str(self.snapshot.get("icao") or "")
        if not registration or not re.fullmatch(r"[0-9A-F]{6}", icao):
            return None
        if provider == "planefinder":
            metadata = self.snapshot.get("planefinder")
            if not isinstance(metadata, dict) or not self._planefinder_metadata_is_fresh(metadata):
                return None
        return icao, registration

    def _load_photos_for_selected_aircraft(self):
        provider = self._photo_lookup_provider()
        target = self._photo_lookup_eligible(provider) if provider else None
        if target is None or (target == self.photo_auto_target and provider == self.photo_auto_provider):
            return
        self.photo_auto_target = target
        self.photo_auto_provider = provider
        self._request_planefinder_photo()

    def _request_planefinder_photo(self):
        provider = self.photo_request_provider if self.photo_request_target else self._photo_lookup_provider()
        target = self._photo_lookup_eligible(provider) if provider else None
        if target is None:
            return
        icao, registration = target
        self.photo_request_sequence += 1
        self.photo_request_target = (icao, registration)
        self.photo_request_provider = provider
        self.photo_display_target = (icao, registration)
        self.photo_display_provider = provider
        self.planefinder_photo_button.setEnabled(False)
        self.planefinder_photo_button.setText("Photo lookup in progress")
        self.planefinder_photo_button.setVisible(True)
        self.planefinder_photo_status.setText("Loading aircraft photos and credits…")
        self._clear_planefinder_gallery()
        if provider == "planefinder":
            self.photoRequested.emit(icao, registration, self.photo_request_sequence)
        else:
            self.photoProviderRequested.emit(icao, registration, provider, self.photo_request_sequence)

    def setPlaneFinderPhotoResult(self, icao, registration, request_sequence, result=None, error=""):
        """Apply an explicitly requested photo lookup to its original selection only."""
        self.setPhotoResult(icao, registration, request_sequence, result, error, "planefinder")

    def setPhotoResult(self, icao, registration, request_sequence, result=None, error="", provider="planefinder"):
        target = (str(icao or ""), str(registration or "").strip().upper())
        if (request_sequence != self.photo_request_sequence or target != self.photo_request_target
                or provider != self.photo_request_provider
                or target != self._photo_lookup_eligible(provider)
                or self.lost):
            return
        self.photo_display_target = target
        self.photo_display_provider = provider
        self.photo_request_target = None
        self.planefinder_photo_button.setEnabled(True)
        self.planefinder_photo_button.setText("Retry photo lookup")
        if not error and isinstance(result, dict) and result.get("state") == "error":
            error = result.get("message") or "Photo lookup failed."
        if error:
            self.planefinder_photo_button.setVisible(True)
            self.planefinder_photo_status.setText(self._safe_text(error, 240))
            return
        photos = result.get("photos", []) if isinstance(result, dict) else []
        if not isinstance(photos, list) or not photos:
            self.planefinder_photo_button.setVisible(True)
            self.planefinder_photo_status.setText("No public photos were found for this registration.")
            return
        added = 0
        for photo in photos[:4]:
            added += int(self._add_planefinder_photo(photo))
        self.planefinder_photo_status.setText(
            f"{added} public photo(s). Credits and source links are shown below each image."
            if added else "No displayable credited public photos were found."
        )
        self.planefinder_photo_button.setVisible(added == 0)

    def _add_planefinder_photo(self, photo):
        if not isinstance(photo, dict):
            return False
        data_url = photo.get("image_data_url")
        match = re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,([A-Za-z0-9+/=]+)", data_url or "")
        if not match or len(match.group(1)) > 3_500_000:
            return False
        try:
            image_data = base64.b64decode(match.group(1), validate=True)
            if len(image_data) > 2_500_000:
                return False
            buffer = QBuffer()
            buffer.setData(QByteArray(image_data))
            if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                return False
            reader = QImageReader(buffer)
            size = reader.size()
            if not size.isValid() or size.width() > 12000 or size.height() > 8000:
                return False
            reader.setScaledSize(size.scaled(960, 540, Qt.AspectRatioMode.KeepAspectRatio))
            decoded_image = reader.read()
            buffer.close()
            if decoded_image.isNull():
                return False
            pixmap = QPixmap.fromImage(decoded_image)
        except (ValueError, TypeError):
            return False
        page_url = self._https_url(photo.get("photo_url") or photo.get("file_page_url"))
        if not page_url:
            return False
        image = QToolButton()
        image.setIcon(QIcon(pixmap))
        image.setIconSize(pixmap.size())
        image.setAutoRaise(True)
        image.setAccessibleName('Open photo source: ' + self._safe_text(photo.get("title") or "Aircraft photograph", 120))
        image.setToolTip("Aircraft photo · open the source page")
        image.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(page_url)))
        self.planefinder_photo_layout.addWidget(image)
        attribution = QLabel()
        attribution.setWordWrap(True)
        attribution.setTextFormat(Qt.TextFormat.RichText)
        attribution.setOpenExternalLinks(True)
        author = self._https_url(photo.get("author_url"))
        license_url = self._https_url(photo.get("license_url"))
        source = self._safe_text(photo.get("source") or "Aircraft photo source", 80)
        name = self._safe_text(photo.get("author") or "Photographer", 100)
        license_name = self._safe_text(photo.get("license_name") or "Licence", 80)
        text = html.escape(self._safe_text(photo.get("attribution") or f"Photo by {name} · {license_name}", 280))
        details = f'<a href="{html.escape(page_url, quote=True)}">{html.escape(source)} photo</a>'
        if author:
            details += f' · <a href="{html.escape(author, quote=True)}">{html.escape(name)}</a>'
        if license_url:
            details += f' · <a href="{html.escape(license_url, quote=True)}">{html.escape(license_name)}</a>'
        attribution.setText(text + "<br>" + details)
        self.planefinder_photo_layout.addWidget(attribution)
        return True

    @staticmethod
    def _safe_text(value, limit):
        return " ".join(str(value).split())[:limit]

    @staticmethod
    def _https_url(value):
        return value if isinstance(value, str) and value.startswith("https://") and len(value) <= 2048 else ""

    def _clear_planefinder_gallery(self):
        while self.planefinder_photo_layout.count():
            item = self.planefinder_photo_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget:
                widget.deleteLater()

    def _open_planefinder_page(self):
        if self.lost or self.snapshot.get("source") in ("fr24-api", "flarm", "radarcape-http"):
            return
        registration = (self._planefinder_registration(self.snapshot)
                        or self._airframes_photo_registration(self.snapshot))
        if registration:
            QDesktopServices.openUrl(QUrl(f"https://planefinder.net/data/aircraft/{registration}"))

    def _clear_planefinder_photo(self):
        self.photo_request_sequence += 1
        self.photo_request_target = None
        self.photo_display_target = None
        self.photo_display_provider = None
        self.photo_request_provider = "planefinder"
        if hasattr(self, "planefinder_photo_button"):
            self.planefinder_photo_button.setEnabled(True)
        if hasattr(self, "planefinder_photo_status"):
            self.planefinder_photo_status.clear()
        if hasattr(self, "planefinder_photo_layout"):
            self._clear_planefinder_gallery()

    def _refresh_ages(self):
        if self.snapshot:
            # Text updates preserve selection, disclosure state, focus and scroll.
            self._render()
