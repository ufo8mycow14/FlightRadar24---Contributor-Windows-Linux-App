"""Bottom-right airport Weather card using public METAR observations or local QNH."""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import threading
import urllib.error
import urllib.request

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from . import __version__

_ICAO_RE = re.compile(r'^[A-Z0-9]{4}$')

_COMPASS_8 = (
    ('N', 'North'),
    ('NE', 'North-east'),
    ('E', 'East'),
    ('SE', 'South-east'),
    ('S', 'South'),
    ('SW', 'South-west'),
    ('W', 'West'),
    ('NW', 'North-west'),
)


def wind_to_compass(degrees: float | int | None) -> tuple[str, str]:
    """Convert meteorological wind-from degrees into (8-point code, spoken name)."""
    if degrees is None or isinstance(degrees, bool):
        return '', ''
    try:
        deg = float(degrees)
    except (TypeError, ValueError):
        return '', ''
    if not math.isfinite(deg):
        return '', ''
    idx = int(((deg % 360.0) + 22.5) // 45.0) % 8
    return _COMPASS_8[idx]


def parse_metar_record(raw: dict, units: str = 'aviation') -> dict:
    """Parse one AviationWeather.gov JSON METAR record into display-ready weather fields."""
    if not isinstance(raw, dict):
        return {}
    icao = str(raw.get('icaoId') or '').strip().upper()
    wx = str(raw.get('wxString') or '').upper()
    cover = str(raw.get('cover') or '').upper()

    if any(tok in wx for tok in ('TS', 'SQ', 'FC')):
        condition, icon = 'Thunderstorm', 'storm'
    elif any(tok in wx for tok in ('SN', 'SG', 'PL', 'GR', 'GS')):
        condition, icon = 'Snow / hail', 'rain'
    elif any(tok in wx for tok in ('RA', 'DZ', 'SH')):
        condition, icon = 'Rain / showers', 'rain'
    elif any(tok in wx for tok in ('FG', 'BR', 'HZ', 'FU', 'DU', 'SA')):
        condition, icon = 'Fog / haze', 'fog'
    elif cover in ('OVC',):
        condition, icon = 'Overcast', 'cloudy'
    elif cover in ('BKN',):
        condition, icon = 'Mostly cloudy', 'cloudy'
    elif cover in ('SCT', 'FEW'):
        condition, icon = 'Partly cloudy', 'partly'
    elif cover in ('CLR', 'SKC', 'CAVOK', 'NCD', 'NSC') or not cover:
        condition, icon = 'Clear', 'sun'
    else:
        condition, icon = cover.title(), 'partly'

    wdir = raw.get('wdir')
    wspd = raw.get('wspd')
    wgst = raw.get('wgst')
    wind_code = ''
    if wspd in (0, 0.0) and wdir in (0, 0.0, None, ''):
        wind_text = 'Calm winds'
    elif str(wdir).upper() == 'VRB':
        wind_text = f'Variable winds @ {int(round(float(wspd)))} kt' if wspd is not None else 'Variable winds'
    else:
        wind_code, wind_name = wind_to_compass(wdir)
        if wind_name and wspd is not None:
            wind_text = f'{wind_name} winds @ {int(round(float(wspd)))} kt'
        elif wspd is not None:
            wind_text = f'Winds @ {int(round(float(wspd)))} kt'
        elif wind_name:
            wind_text = f'{wind_name} winds'
        else:
            wind_text = 'Wind unavailable'
    if wgst is not None and not isinstance(wgst, bool):
        try:
            g = int(round(float(wgst)))
            if g > 0:
                wind_text += f' (gust {g} kt)'
        except (TypeError, ValueError):
            pass

    obs_time = raw.get('obsTime')
    obs_text = '—'
    if isinstance(obs_time, (int, float)) and not isinstance(obs_time, bool) and math.isfinite(obs_time):
        local_dt = dt.datetime.fromtimestamp(obs_time).astimezone()
        obs_text = local_dt.strftime('%I:%M %p').lstrip('0')

    temp = raw.get('temp')
    temp_text = f'{temp:g} °C' if isinstance(temp, (int, float)) and not isinstance(temp, bool) and math.isfinite(temp) else '—'

    altim = raw.get('altim')
    pressure_text = f'{round(float(altim))} hPa' if isinstance(altim, (int, float)) and not isinstance(altim, bool) and math.isfinite(altim) else '—'

    vis_raw = raw.get('visib')
    vis_text = '—'
    if vis_raw is not None and str(vis_raw).strip():
        s = str(vis_raw).strip()
        plus = s.endswith('+')
        num_str = s.rstrip('+')
        try:
            miles = float(num_str)
            if units == 'metric':
                km = round(miles * 1.60934)
                vis_text = f'{km}+ km' if plus else f'{km} km'
            else:
                v_fmt = f'{miles:g}'
                vis_text = f'{v_fmt}+ mi' if plus else f'{v_fmt} mi'
        except ValueError:
            vis_text = s

    return {
        'icao': icao,
        'name': str(raw.get('name') or icao)[:64],
        'condition': condition,
        'icon': icon,
        'wind_text': wind_text,
        'wind_code': wind_code,
        'obs_text': obs_text,
        'temp_text': temp_text,
        'pressure_text': pressure_text,
        'vis_text': vis_text,
        'raw_ob': str(raw.get('rawOb') or '')[:160],
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def fetch_metar_json(icao: str) -> dict | None:
    """Fetch latest public METAR for one 4-letter ICAO airport code (no coords sent)."""
    code = str(icao or '').strip().upper()
    if not _ICAO_RE.fullmatch(code):
        return None
    url = f'https://aviationweather.gov/api/data/metar?ids={code}&format=json'
    req = urllib.request.Request(
        url,
        headers={
            'Accept': 'application/json',
            'User-Agent': f'OmniRadar-Windows/{__version__} (airport METAR weather)',
        },
    )
    opener = urllib.request.build_opener(_NoRedirect())
    with opener.open(req, timeout=10) as resp:
        body = resp.read(262144)
    rows = json.loads(body.decode('utf-8', errors='replace'))
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0]
    return None


class _WeatherIcon(QWidget):
    """Crisp custom-painted sky condition tile (no external image downloads)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._kind = 'sun'
        self.setFixedSize(56, 56)

    def set_kind(self, kind: str):
        self._kind = kind or 'sun'
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1, 1, self.width() - 2, self.height() - 2)
        grad = QLinearGradient(0, 0, 0, self.height())
        if self._kind == 'storm':
            grad.setColorAt(0.0, QColor('#1e293b'))
            grad.setColorAt(1.0, QColor('#475569'))
        elif self._kind in ('cloudy', 'rain', 'fog'):
            grad.setColorAt(0.0, QColor('#334155'))
            grad.setColorAt(1.0, QColor('#64748b'))
        else:
            grad.setColorAt(0.0, QColor('#0284c7'))
            grad.setColorAt(1.0, QColor('#38bdf8'))
        path = QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        painter.fillPath(path, grad)
        painter.setClipPath(path)

        if self._kind in ('sun', 'partly'):
            cx, cy = (34, 21) if self._kind == 'sun' else (36, 19)
            painter.setPen(QPen(QColor(255, 247, 179, 210), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for i in range(8):
                ang = i * math.pi / 4.0
                painter.drawLine(
                    QPointF(cx + math.cos(ang) * 11, cy + math.sin(ang) * 11),
                    QPointF(cx + math.cos(ang) * 16, cy + math.sin(ang) * 16),
                )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#fef08a'))
            painter.drawEllipse(QPointF(cx, cy), 9, 9)
            painter.setBrush(QColor('#ffffff'))
            painter.drawEllipse(QPointF(cx, cy), 5, 5)

        if self._kind in ('partly', 'cloudy', 'rain', 'storm'):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#e2e8f0' if self._kind != 'storm' else '#94a3b8'))
            painter.drawEllipse(QRectF(10, 23, 20, 16))
            painter.drawEllipse(QRectF(21, 18, 22, 20))
            painter.drawRoundedRect(QRectF(12, 29, 32, 11), 5, 5)

        if self._kind == 'rain':
            painter.setPen(QPen(QColor('#7dd3fc'), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for x in (17, 25, 33, 40):
                painter.drawLine(QPointF(x, 42), QPointF(x - 2, 49))
        elif self._kind == 'storm':
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#facc15'))
            bolt = QPainterPath()
            bolt.moveTo(29, 38)
            bolt.lineTo(23, 47)
            bolt.lineTo(28, 47)
            bolt.lineTo(25, 54)
            bolt.lineTo(35, 44)
            bolt.lineTo(30, 44)
            bolt.closeSubpath()
            painter.drawPath(bolt)
        elif self._kind == 'fog':
            painter.setPen(QPen(QColor('#e2e8f0'), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for y in (19, 28, 37, 45):
                painter.drawLine(QPointF(10, y), QPointF(46, y))
        painter.end()


class _FetchBridge(QObject):
    finished = Signal(str, object, str)


class WeatherCard(QFrame):
    """Compact bottom-right airport Weather overlay card with one-click wind-flow link."""

    closeRequested = Signal()
    windFlowRequested = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('overlayPanel')
        self.setFixedWidth(284)
        self._units = 'aviation'
        self._airports: list[dict] = []
        self._current_icao = ''
        self._raw_cache: dict[str, dict] = {}
        self._current_wind_code = ''
        self._inflight = False
        self._closed = False
        self._playback = False
        self._bridge = _FetchBridge(self)
        self._bridge.finished.connect(self._on_fetch_done)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(4)
        title = QLabel('Weather')
        title.setObjectName('panelTitle')
        header.addWidget(title)
        self.airport_combo = QComboBox()
        self.airport_combo.setAccessibleName('Weather airport')
        self.airport_combo.setMinimumWidth(82)
        self.airport_combo.setMaximumWidth(120)
        self.airport_combo.currentIndexChanged.connect(self._airport_changed)
        header.addWidget(self.airport_combo, 1)
        self.refresh_button = QPushButton('↻')
        self.refresh_button.setAccessibleName('Refresh airport weather')
        self.refresh_button.setToolTip('Refresh METAR observation')
        self.refresh_button.setFixedSize(26, 26)
        self.refresh_button.clicked.connect(lambda: self.refresh(force=True))
        header.addWidget(self.refresh_button)
        self.close_button = QPushButton('×')
        self.close_button.setAccessibleName('Hide weather card')
        self.close_button.setToolTip('Hide weather card (re-open via WX button)')
        self.close_button.setFixedSize(26, 26)
        self.close_button.clicked.connect(self.closeRequested.emit)
        header.addWidget(self.close_button)
        layout.addLayout(header)

        top = QHBoxLayout()
        top.setSpacing(8)
        summary_col = QVBoxLayout()
        summary_col.setSpacing(2)
        self.condition_label = QLabel('Waiting for weather…')
        self.condition_label.setTextFormat(Qt.TextFormat.PlainText)
        font = QFont(self.condition_label.font())
        font.setBold(True)
        self.condition_label.setFont(font)
        self.wind_label = QLabel('—')
        self.wind_label.setTextFormat(Qt.TextFormat.PlainText)
        self.wind_label.setWordWrap(True)
        summary_col.addWidget(self.condition_label)
        summary_col.addWidget(self.wind_label)
        summary_col.addStretch(1)
        top.addLayout(summary_col, 1)
        self.icon_widget = _WeatherIcon(self)
        top.addWidget(self.icon_widget, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setStyleSheet('border-top: 1px dotted #45647a; max-height: 1px;')
        layout.addWidget(divider)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(3)
        grid.setColumnStretch(0, 1)
        self.value_labels: dict[str, QLabel] = {}
        for row_idx, (key, caption) in enumerate((
            ('obs_text', 'Observation Time'),
            ('temp_text', 'Temperature'),
            ('pressure_text', 'Pressure'),
            ('vis_text', 'Visibility'),
        )):
            name_lbl = QLabel(caption)
            name_lbl.setStyleSheet('color: #a8b9cb;')
            val_lbl = QLabel('—')
            val_lbl.setTextFormat(Qt.TextFormat.PlainText)
            val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(name_lbl, row_idx, 0)
            grid.addWidget(val_lbl, row_idx, 1)
            self.value_labels[key] = val_lbl
        layout.addLayout(grid)

        self.wind_action_button = QPushButton('Show wind flight paths')
        self.wind_action_button.setAccessibleName('Show airport flight paths for current wind')
        self.wind_action_button.setToolTip('Switch Airport Flight Paths to this airport and current wind direction')
        self.wind_action_button.clicked.connect(self._emit_wind_flow)
        self.wind_action_button.hide()
        layout.addWidget(self.wind_action_button)

        self.note_label = QLabel('')
        self.note_label.setObjectName('helpText')
        self.note_label.setTextFormat(Qt.TextFormat.PlainText)
        self.note_label.setWordWrap(True)
        self.note_label.setStyleSheet('font-size: 8pt; color: #9ab0c4;')
        self.note_label.hide()
        layout.addWidget(self.note_label)

        self._timer = QTimer(self)
        self._timer.setInterval(600_000)  # 10 minutes
        self._timer.timeout.connect(lambda: self.isVisible() and self.refresh(force=False))
        self._timer.start()

    def set_units(self, units: str):
        self._units = 'metric' if units == 'metric' else 'aviation'
        if self._current_icao in self._raw_cache:
            self._render_parsed(parse_metar_record(self._raw_cache[self._current_icao], self._units))

    def set_playback(self, playback: bool):
        self._playback = bool(playback)

    def set_airports(self, airports: list[dict]):
        """Update selectable ICAO airports for METAR weather."""
        candidates = []
        seen = set()
        for apt in airports or ():
            code = str(apt.get('code') or '').strip().upper()
            if _ICAO_RE.fullmatch(code) and code not in seen:
                seen.add(code)
                candidates.append({'code': code, 'name': str(apt.get('name') or code)})
        if candidates == self._airports:
            return
        previous = self._current_icao
        self._airports = candidates
        self.airport_combo.blockSignals(True)
        self.airport_combo.clear()
        for apt in candidates:
            self.airport_combo.addItem(apt['code'], apt['code'])
        if previous and previous in seen:
            self.airport_combo.setCurrentIndex(self.airport_combo.findData(previous))
            self._current_icao = previous
        elif candidates:
            # Prefer YPAD / major civil airport if present, else first entry
            self.airport_combo.setCurrentIndex(0)
            self._current_icao = candidates[0]['code']
        else:
            self._current_icao = ''
        self.airport_combo.blockSignals(False)
        self.airport_combo.setVisible(bool(candidates))
        if not candidates:
            self._render_empty('Add an airport to view METAR weather')
        elif self.isVisible():
            self.refresh(force=False)

    def select_airport(self, code: str):
        code = str(code or '').strip().upper()
        idx = self.airport_combo.findData(code)
        if idx >= 0 and idx != self.airport_combo.currentIndex():
            self.airport_combo.setCurrentIndex(idx)

    def _airport_changed(self):
        code = self.airport_combo.currentData() or ''
        self._current_icao = str(code).upper()
        if self._current_icao in self._raw_cache:
            self._render_parsed(parse_metar_record(self._raw_cache[self._current_icao], self._units))
        if self._current_icao and self.isVisible():
            self.refresh(force=False)

    def showEvent(self, event):
        super().showEvent(event)
        if self._current_icao and self._current_icao not in self._raw_cache:
            self.refresh(force=False)

    def refresh(self, *, force: bool = False):
        if self._closed or self._inflight or not self._current_icao:
            return
        if self._playback and not force:
            return
        # Never perform unsolicited external HTTP calls in offscreen unit tests.
        app = QApplication.instance()
        if not force and isinstance(app, QApplication) and app.platformName() == 'offscreen':
            return
        code = self._current_icao
        self._inflight = True
        self.refresh_button.setEnabled(False)
        if code not in self._raw_cache:
            self.condition_label.setText(f'Loading {code}…')
            self.wind_label.setText('Fetching public METAR')

        def worker():
            try:
                raw = self._fetch_metar(code)
                err = '' if raw is not None else f'No METAR reported for {code}'
            except (urllib.error.URLError, OSError, ValueError, TimeoutError):
                raw = None
                err = 'Weather offline or unavailable'
            if not self._closed:
                self._bridge.finished.emit(code, raw, err)

        threading.Thread(target=worker, daemon=True, name='airport-weather').start()

    def _fetch_metar(self, code: str) -> dict | None:
        return fetch_metar_json(code)

    def _on_fetch_done(self, code: str, raw, error: str):
        self._inflight = False
        self.refresh_button.setEnabled(True)
        if self._closed or code != self._current_icao:
            return
        if isinstance(raw, dict):
            self._raw_cache[code] = raw
            self._render_parsed(parse_metar_record(raw, self._units))
            self.note_label.hide()
        else:
            if code not in self._raw_cache:
                self._render_empty(error or 'Weather unavailable')
            else:
                self.note_label.setText(error or 'Refresh failed · showing cached METAR')
                self.note_label.show()

    def _render_empty(self, message: str):
        self.condition_label.setText(message)
        self.wind_label.setText('—')
        self._current_wind_code = ''
        self.wind_action_button.hide()
        for lbl in self.value_labels.values():
            lbl.setText('—')
        self.setToolTip(message)

    def _render_parsed(self, parsed: dict):
        self.condition_label.setText(parsed.get('condition') or '—')
        self.wind_label.setText(parsed.get('wind_text') or '—')
        self.icon_widget.set_kind(parsed.get('icon') or 'sun')
        for key, lbl in self.value_labels.items():
            lbl.setText(parsed.get(key) or '—')
        self._current_wind_code = parsed.get('wind_code') or ''
        if self._current_wind_code and self._current_icao:
            self.wind_action_button.setText(f'Show {self._current_wind_code} wind paths ({self._current_icao})')
            self.wind_action_button.show()
        else:
            self.wind_action_button.hide()
        raw_ob = parsed.get('raw_ob') or ''
        self.setToolTip(f"{parsed.get('name', self._current_icao)}\n{raw_ob}\nSource: NOAA AviationWeather.gov METAR".strip())

    def _emit_wind_flow(self):
        if self._current_icao and self._current_wind_code:
            self.windFlowRequested.emit(self._current_icao, self._current_wind_code)

    def finish(self):
        self._closed = True
        self._timer.stop()
