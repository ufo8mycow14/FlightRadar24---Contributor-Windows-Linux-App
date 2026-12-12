"""Offline perspective and polar views of locally received aircraft."""
from __future__ import annotations

import math
import time
from typing import Any, TypeGuard

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


POSITION_MAX_AGE = 45.0
COVERAGE_HISTORY_SECONDS = 24 * 60 * 60
BEARING_BINS = 36
HISTORY_BEARING_SECTORS = 16
MAX_HISTORY_POINTS = 4096
VERTICAL_EXAGGERATION = 20


def _valid_position(latitude, longitude):
    return (_number(latitude) and _number(longitude)
            and -90 <= latitude <= 90 and -180 <= longitude <= 180)


def _number(value: object) -> TypeGuard[float | int]:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _aircraft_altitude(row):
    for key in ('altitude_baro', 'altitude_gnss', 'altitude_unspecified', 'altitude'):
        value = row.get(key)
        if _number(value) and -2000 <= value <= 100000:
            return float(value)
    return None


def _height_above_station(altitude_ft, station_altitude_ft):
    if altitude_ft is None:
        return None
    if _number(station_altitude_ft):
        return altitude_ft - station_altitude_ft
    return altitude_ft


def _distance_bearing(origin, destination):
    lat1, lon1 = map(math.radians, origin)
    lat2, lon2 = map(math.radians, destination)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    haversine = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    distance = 3440.065 * 2 * math.asin(math.sqrt(max(0, min(1, haversine))))
    bearing = math.atan2(math.sin(dlon) * math.cos(lat2),
                         math.cos(lat1) * math.sin(lat2)
                         - math.sin(lat1) * math.cos(lat2) * math.cos(dlon))
    return distance, math.degrees(bearing) % 360


def _fresh_positions(rows, config, now=None):
    now = time.time() if now is None else float(now)
    station = config or {}
    if not _valid_position(station.get('latitude'), station.get('longitude')):
        return [], 'Set the antenna coordinates to show range and bearing.'
    positions = []
    for row in rows or []:
        lat, lon = row.get('latitude'), row.get('longitude')
        if not _valid_position(lat, lon):
            continue
        stamp = row.get('position_time')
        if not _number(stamp) or not 0 <= now - stamp <= POSITION_MAX_AGE:
            continue
        distance, bearing = _distance_bearing((station['latitude'], station['longitude']), (lat, lon))
        trail = []
        for vertex in row.get('trail', []) if isinstance(row.get('trail'), (tuple, list)) else []:
            if not isinstance(vertex, (tuple, list)) or len(vertex) < 3:
                continue
            trail_lat, trail_lon, trail_time = vertex[:3]
            if (not _valid_position(trail_lat, trail_lon) or not _number(trail_time)
                    or not 0 <= now - trail_time <= 10 * 60):
                continue
            trail_distance, trail_bearing = _distance_bearing(
                (station['latitude'], station['longitude']), (trail_lat, trail_lon))
            trail.append({'distance_nm': trail_distance, 'bearing_deg': trail_bearing})
        positions.append({
            'icao': str(row.get('icao', '')).upper(),
            'label': str(row.get('callsign') or row.get('icao') or 'Aircraft')[:64],
            'latitude': float(lat),
            'longitude': float(lon),
            'distance_nm': distance,
            'bearing_deg': bearing,
            'altitude_ft': _aircraft_altitude(row),
            'position_time': float(stamp),
            'track': row.get('track'),
            'trail': trail,
        })
    return positions, ''


def _scene_point(east_nm, north_nm, altitude_ft, yaw_deg, pitch_deg):
    yaw = math.radians(yaw_deg)
    pitch = math.radians(pitch_deg)
    screen_right = east_nm * math.cos(yaw) - north_nm * math.sin(yaw)
    depth = east_nm * math.sin(yaw) + north_nm * math.cos(yaw)
    height_nm = (0 if altitude_ft is None else altitude_ft / 6076.12
                 * VERTICAL_EXAGGERATION)
    screen_up = height_nm * math.cos(pitch) + depth * math.sin(pitch)
    return screen_right, screen_up


def _coverage_samples(rows, config, now=None):
    """Collect actual position fixes and their sample times from live rows."""
    now = time.time() if now is None else float(now)
    positions, message = _fresh_positions(rows, config, now)
    if message:
        return []
    station = (config['latitude'], config['longitude'])
    samples = []
    seen = set()
    for row in rows or []:
        address = str(row.get('icao', '')).upper()
        current = next((position for position in positions
                        if position['icao'] == address
                        and position['position_time'] == row.get('position_time')), None)
        if current:
            identity = (current['icao'], current['position_time'],
                        current['latitude'], current['longitude'])
            seen.add(identity)
            samples.append(current)
        trail = row.get('trail')
        if isinstance(trail, (tuple, list)):
            for item in trail:
                if not isinstance(item, (tuple, list)) or len(item) < 3:
                    continue
                lat, lon, stamp = item[:3]
                if (not _valid_position(lat, lon) or not _number(stamp)
                        or not now - COVERAGE_HISTORY_SECONDS <= stamp <= now):
                    continue
                identity = (address, float(stamp), float(lat), float(lon))
                if identity in seen:
                    continue
                seen.add(identity)
                distance, bearing = _distance_bearing(station, (lat, lon))
                samples.append({
                    'icao': address, 'latitude': float(lat), 'longitude': float(lon),
                    'position_time': float(stamp), 'distance_nm': distance,
                    'bearing_deg': bearing, 'altitude_ft': None,
                })
    return samples


class _PerspectiveCanvas(QWidget):
    aircraftSelected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(480, 340)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(
            'Perspective view of live received aircraft. Arrow keys rotate the view, '
            'plus and minus zoom, Home resets the view. Select an aircraft with the mouse.')
        self.station = None
        self.station_altitude_ft = None
        self.positions = []
        self.selected = ''
        self.range_nm = 120.0
        self.yaw_deg = 24.0
        self.pitch_deg = 48.0
        self.zoom = 1.0
        self._markers = []
        self.empty_message = 'Waiting for a fresh aircraft position.'

    def set_data(self, rows, config, selected='', now=None):
        self.positions, message = _fresh_positions(rows, config, now)
        if message:
            self.station = None
            self.station_altitude_ft = None
            self.positions = []
            self.empty_message = message
        else:
            self.station = (float(config['latitude']), float(config['longitude']))
            station_altitude = config.get('altitude_ft')
            self.station_altitude_ft = (float(station_altitude)
                                        if _number(station_altitude) else None)
            self.empty_message = 'No fresh aircraft positions are available.'
        self.selected = str(selected or '').upper()
        self.update()

    def _screen(self, east, north, altitude):
        right, up = _scene_point(east, north, altitude, self.yaw_deg, self.pitch_deg)
        extent = max(self.range_nm, 1) * 1.35
        scale = min((self.width() - 100) / (2 * extent),
                    (self.height() - 105) / (2 * extent)) * self.zoom
        center = QPointF(self.width() / 2, self.height() / 2 + 34)
        return center + QPointF(right * scale, -up * scale)

    def _screen_for(self, item):
        angle = math.radians(item['bearing_deg'])
        east = item['distance_nm'] * math.sin(angle)
        north = item['distance_nm'] * math.cos(angle)
        return self._screen(east, north,
                            _height_above_station(item['altitude_ft'], self.station_altitude_ft))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor('#102b3b'))
        painter.setFont(QFont('Segoe UI', 9))
        self._markers = []

        extent = max(self.range_nm, 1)
        divisions = 4
        painter.setPen(QPen(QColor('#315466'), 1))
        for step in range(-divisions, divisions + 1):
            coordinate = extent * step / divisions
            edge = self._screen(coordinate, -extent, None), self._screen(coordinate, extent, None)
            painter.drawLine(edge[0], edge[1])
            edge = self._screen(-extent, coordinate, None), self._screen(extent, coordinate, None)
            painter.drawLine(edge[0], edge[1])
        painter.setPen(QColor('#91b5c7'))
        for label, east, north in (
            ('N', 0, extent + 4), ('S', 0, -extent - 4),
            ('E', extent + 4, 0), ('W', -extent - 4, 0),
        ):
            painter.drawText(self._screen(east, north, None), label)
        painter.setPen(QColor('#b9cbd5'))
        painter.drawText(12, 22, 'Geographic grid · east/west and north/south in NM')
        altitude_label = ('Height above antenna, ft' if self.station_altitude_ft is not None
                          else 'Altitude above 0 ft AMSL, ft · site altitude unknown')
        painter.drawText(12, 41, f'{altitude_label} · vertical scale ×{VERTICAL_EXAGGERATION} · trail lines at ground level')
        painter.drawText(self.width() - 120, 22, f'{extent:g} NM range')

        if self.station is None:
            painter.setPen(QColor('#d5e7ef'))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_message)
            painter.end()
            return

        origin = self._screen(0, 0, None)
        painter.setPen(QPen(QColor('#e8f3f8'), 2))
        painter.setBrush(QColor('#48d8c7'))
        painter.drawEllipse(origin, 5, 5)
        painter.drawText(origin + QPointF(8, -7), 'Antenna')
        reference_altitude = self.station_altitude_ft or 0
        axis_top = self._screen(
            0, 0, _height_above_station(reference_altitude + 60000, self.station_altitude_ft))
        painter.setPen(QPen(QColor('#b8ccd6'), 1.1))
        painter.drawLine(origin, axis_top)
        for height_ft in (10000, 20000, 30000, 40000, 50000, 60000):
            tick = self._screen(
                0, 0, _height_above_station(reference_altitude + height_ft, self.station_altitude_ft))
            painter.drawLine(tick + QPointF(-4, 0), tick + QPointF(4, 0))
            painter.drawText(tick + QPointF(7, 4), f'{reference_altitude + height_ft:,}')

        for item in self.positions:
            if item['distance_nm'] > extent:
                continue
            trail = [self._screen(
                point['distance_nm'] * math.sin(math.radians(point['bearing_deg'])),
                point['distance_nm'] * math.cos(math.radians(point['bearing_deg'])),
                None,
            ) for point in item.get('trail', []) if point['distance_nm'] <= extent]
            if len(trail) > 1:
                painter.setPen(QPen(QColor('#468c98'), 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPolyline(QPolygonF(trail))
            point = self._screen_for(item)
            selected = item['icao'] == self.selected
            altitude = item['altitude_ft'] or 0
            altitude_hue = round(210 - 170 * min(1, max(0, altitude / 60000)))
            color = QColor('#ffc857' if selected else QColor.fromHsv(altitude_hue, 85, 245))
            painter.setPen(QPen(color, 2))
            painter.setBrush(color)
            painter.drawEllipse(point, 6 if selected else 4.5, 6 if selected else 4.5)
            painter.setPen(QColor('#f1f7fa'))
            painter.drawText(point + QPointF(9, 4), item['label'])
            if item['altitude_ft'] is not None:
                painter.setPen(QColor('#a8c8d6'))
                painter.drawText(point + QPointF(9, 18), f"{item['altitude_ft']:,.0f} ft")
            self._markers.append((item['icao'], point))
        if not self.positions:
            painter.setPen(QColor('#b9cbd5'))
            painter.drawText(14, self.height() - 16, self.empty_message)
        painter.end()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            point = event.position()
            nearest = min(self._markers, key=lambda marker: (marker[1] - point).manhattanLength(),
                          default=None)
            if nearest and (nearest[1] - point).manhattanLength() <= 22:
                self.aircraftSelected.emit(nearest[0])
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Left:
            self.yaw_deg = (self.yaw_deg - 5) % 360
        elif key == Qt.Key.Key_Right:
            self.yaw_deg = (self.yaw_deg + 5) % 360
        elif key == Qt.Key.Key_Up:
            self.pitch_deg = min(80, self.pitch_deg + 3)
        elif key == Qt.Key.Key_Down:
            self.pitch_deg = max(15, self.pitch_deg - 3)
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom = min(4.0, self.zoom * 1.2)
        elif key == Qt.Key.Key_Minus:
            self.zoom = max(0.4, self.zoom / 1.2)
        elif key == Qt.Key.Key_Home:
            self.yaw_deg, self.pitch_deg, self.zoom = 24.0, 48.0, 1.0
        else:
            super().keyPressEvent(event)
            return
        self.update()
        event.accept()


class NativeAircraftPerspective(QWidget):
    """Interactive perspective display of currently received, fresh aircraft."""

    aircraftSelected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Aircraft perspective')
        self.setAccessibleName('Aircraft perspective view')
        layout = QVBoxLayout(self)
        self.help = QLabel(
            'Live aircraft positions with a local geographic grid. Arrow keys rotate, '
            '+ / − zoom and Home resets the view. The vertical scale is enlarged to make altitude visible.'
        )
        self.help.setWordWrap(True)
        layout.addWidget(self.help)
        self.canvas = _PerspectiveCanvas(self)
        self.canvas.aircraftSelected.connect(self.aircraftSelected.emit)
        layout.addWidget(self.canvas, 1)

    def set_aircraft(self, rows, config, selected=''):
        self.canvas.set_data(rows, config, selected)

    def set_range(self, range_nm):
        if _number(range_nm) and range_nm > 0:
            self.canvas.range_nm = float(range_nm)
            self.canvas.update()


class _CoverageCanvas(QWidget):
    aircraftSelected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 340)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(
            'Three dimensional polar receiver coverage from observed aircraft positions. '
            'North is up; rings show nautical miles. Arrow keys rotate, plus and minus zoom.')
        self.station = None
        self.station_altitude_ft = None
        self.samples = {}
        self.selected = ''
        self.range_nm = 120.0
        self.yaw_deg = 0.0
        self.pitch_deg = 42.0
        self.zoom = 1.0
        self.empty_message = 'Waiting for observed aircraft positions.'
        self._markers = []
        self.history_points = None
        self.history_by_sector: list[list[dict[str, Any]]] = [[] for _ in range(HISTORY_BEARING_SECTORS)]
        self.history_hours = 24

    def set_data(self, rows, config, selected='', now=None):
        now = time.time() if now is None else float(now)
        self.history_points = None
        self.history_by_sector = [[] for _ in range(HISTORY_BEARING_SECTORS)]
        station_altitude = config.get('altitude_ft') if isinstance(config, dict) else None
        self.station_altitude_ft = (float(station_altitude)
                                    if _number(station_altitude) else None)
        positions, message = _fresh_positions(rows, config, now)
        if message:
            self.station = None
            self.empty_message = message
        else:
            self.station = (float(config['latitude']), float(config['longitude']))
            for item in _coverage_samples(rows, config, now):
                key = (item.get('icao', ''), item['position_time'],
                       item['latitude'], item['longitude'])
                self.samples[key] = item
            self.samples = {
                key: sample for key, sample in self.samples.items()
                if 0 <= now - sample['position_time'] <= COVERAGE_HISTORY_SECONDS
            }
            self.empty_message = 'No fresh aircraft positions are available.'
        self.selected = str(selected or '').upper()
        self.update()

    def set_coverage(self, snapshot):
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        station = snapshot.get('station')
        points = snapshot.get('points')
        station_altitude = station.get('altitude_ft') if isinstance(station, dict) else None
        self.station_altitude_ft = (float(station_altitude)
                                    if _number(station_altitude) else None)
        if not isinstance(station, dict) or not _valid_position(
                station.get('latitude'), station.get('longitude')):
            self.station = None
            self.history_points = []
            self.empty_message = snapshot.get('error') or 'Set antenna coordinates to view the coverage history.'
        elif not isinstance(points, list):
            self.station = (float(station['latitude']), float(station['longitude']))
            self.history_points = []
            self.empty_message = snapshot.get('error') or 'No recent position history is available.'
        else:
            self.station = (float(station['latitude']), float(station['longitude']))
            self.station_altitude_ft = (float(station_altitude)
                                        if _number(station_altitude) else None)
            self.history_hours = int(snapshot.get('hours') or 24)
            self.history_points = [
                {
                    'bearing_sector': point.get('bearing_sector'),
                    'range_nm': point.get('range_nm'),
                    'altitude_min_ft': point.get('altitude_min_ft'),
                    'altitude_max_ft': point.get('altitude_max_ft'),
                    'aircraft': point.get('aircraft', 0),
                    'samples': point.get('samples', 0),
                }
                for point in points[:MAX_HISTORY_POINTS]
                if isinstance(point, dict)
                and isinstance(point.get('bearing_sector'), int)
                and _number(point.get('range_nm'))
                and 0 <= point['range_nm'] <= 5000
            ]
            for point in self.history_points:
                self.history_by_sector[point['bearing_sector'] % HISTORY_BEARING_SECTORS].append(point)
            self.empty_message = ('No observed receiver positions are available in this period.'
                                  if not self.history_points else '')
        self.samples.clear()
        self.update()

    def _screen(self, east, north, altitude):
        right, up = _scene_point(east, north, altitude, self.yaw_deg, self.pitch_deg)
        extent = max(self.range_nm, 1)
        scale = min((self.width() - 100) / (2 * extent * 1.2),
                    (self.height() - 100) / (2 * extent * 1.2)) * self.zoom
        center = QPointF(self.width() / 2, self.height() / 2 + 25)
        return center + QPointF(right * scale, -up * scale)

    def _polar_point(self, radius, bearing_deg, altitude_ft=None):
        angle = math.radians(bearing_deg)
        height = _height_above_station(altitude_ft, self.station_altitude_ft)
        return self._screen(radius * math.sin(angle), radius * math.cos(angle), height)

    def _envelope(self):
        if self.history_points is not None:
            sector_count = HISTORY_BEARING_SECTORS
            bins: list[dict[str, Any] | None] = [None] * sector_count
            for point in self.history_points:
                index = point['bearing_sector'] % sector_count
                current = bins[index]
                altitude = point.get('altitude_max_ft')
                if current is None:
                    bins[index] = {
                        'distance_nm': point['range_nm'],
                        'altitude_ft': altitude,
                        'samples': point.get('samples', 0),
                        'aircraft': point.get('aircraft', 0),
                    }
                else:
                    if point['range_nm'] > current['distance_nm']:
                        current['distance_nm'] = point['range_nm']
                        current['altitude_ft'] = altitude
                    current['samples'] += point.get('samples', 0)
                    current['aircraft'] = max(current['aircraft'], point.get('aircraft', 0))
            return bins
        bins = [None] * BEARING_BINS
        for item in self.samples.values():
            index = int(item['bearing_deg'] // (360 / BEARING_BINS)) % BEARING_BINS
            current = bins[index]
            altitude = item.get('altitude_ft')
            if current is None or item['distance_nm'] > current['distance_nm']:
                bins[index] = {
                    'distance_nm': item['distance_nm'],
                    'altitude_ft': altitude,
                    'icao': item.get('icao', ''),
                }
            elif altitude is not None and (current['altitude_ft'] is None
                                           or altitude > current['altitude_ft']):
                current['altitude_ft'] = altitude
        return bins

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor('#102b3b'))
        painter.setFont(QFont('Segoe UI', 9))
        self._markers = []
        extent = max(self.range_nm, 1)
        painter.setPen(QPen(QColor('#315466'), 1))
        for ring in range(1, 5):
            distance = extent * ring / 4
            path = QPolygonF([self._polar_point(distance, degree) for degree in range(361)])
            painter.drawPolyline(path)
            painter.setPen(QColor('#91b5c7'))
            painter.drawText(self._polar_point(distance, 45) + QPointF(3, -2), f'{distance:g} NM')
            painter.setPen(QPen(QColor('#315466'), 1))
        for degree in range(0, 360, 30):
            painter.drawLine(self._polar_point(0, degree), self._polar_point(extent, degree))
            label = {0: 'N', 90: 'E', 180: 'S', 270: 'W'}.get(degree, f'{degree}°')
            painter.setPen(QColor('#b7ceda'))
            painter.drawText(self._polar_point(extent + 5, degree), label)
            painter.setPen(QPen(QColor('#315466'), 1))

        bins = self._envelope()
        envelope_points: list[QPointF | None] = []
        for index, item in enumerate(bins):
            if item is None:
                envelope_points.append(None)
                continue
            bin_count = len(bins)
            bearing = (index * 360 / bin_count if self.history_points is not None
                       else (index + 0.5) * 360 / bin_count)
            envelope_points.append(self._polar_point(
                min(extent, item['distance_nm']), bearing, item['altitude_ft']))
        painter.setPen(QPen(QColor('#62d8bc'), 2))
        for index, point in enumerate(envelope_points):
            following = envelope_points[(index + 1) % len(envelope_points)] if envelope_points else None
            if point is not None and following is not None:
                painter.drawLine(point, following)
        painter.setPen(QColor('#b9cbd5'))
        painter.drawText(12, 22, f'Maximum observed distance by bearing · {self.history_hours} h window')
        altitude_label = ('Height above antenna in ft' if self.station_altitude_ft is not None
                          else 'Reported altitude in ft')
        painter.drawText(12, 41,
                         f'{altitude_label} · vertical scale ×{VERTICAL_EXAGGERATION}')
        painter.drawText(self.width() - 120, 22, f'{extent:g} NM range')

        if self.station is None:
            painter.setPen(QColor('#d5e7ef'))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_message)
            painter.end()
            return
        origin = self._polar_point(0, 0)
        painter.setPen(QPen(QColor('#e8f3f8'), 2))
        painter.setBrush(QColor('#48d8c7'))
        painter.drawEllipse(origin, 5, 5)
        painter.drawText(origin + QPointF(8, -6), 'Antenna')
        if self.history_points is None:
            for sample in self.samples.values():
                if sample['distance_nm'] > extent:
                    continue
                point = self._polar_point(sample['distance_nm'], sample['bearing_deg'],
                                          sample.get('altitude_ft'))
                chosen = sample.get('icao') == self.selected
                color = QColor('#ffc857' if chosen else '#72c6fa')
                painter.setPen(QPen(color, 1))
                painter.setBrush(color)
                painter.drawEllipse(point, 4 if chosen else 2.7, 4 if chosen else 2.7)
                self._markers.append((sample.get('icao', ''), point))
        else:
            for index, item in enumerate(bins):
                if item is None or item['distance_nm'] > extent:
                    continue
                bearing = index * 360 / len(bins)
                for observed in self.history_by_sector[index]:
                    if observed['range_nm'] > extent:
                        continue
                    low = observed.get('altitude_min_ft')
                    high = observed.get('altitude_max_ft')
                    altitude = ((low + high) / 2 if _number(low) and _number(high) else
                                high if _number(high) else None)
                    point = self._polar_point(observed['range_nm'], bearing, altitude)
                    colour_altitude = min(1.0, max(0.0, (altitude or 0) / 60000))
                    color = QColor.fromHsv(round(210 - 170 * colour_altitude), 85, 245)
                    painter.setPen(QPen(color, 1))
                    painter.setBrush(color)
                    painter.drawEllipse(point, 3.2, 3.2)
        painter.setPen(QColor('#b9cbd5'))
        sample_count = (sum(item.get('samples', 0) for item in self.history_points)
                        if self.history_points is not None else len(self.samples))
        painter.drawText(14, self.height() - 14,
                         f'{sample_count} observed fixes · not a signal-strength or guaranteed coverage map')
        painter.end()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            point = event.position()
            nearest = min(self._markers, key=lambda marker: (marker[1] - point).manhattanLength(),
                          default=None)
            if nearest and (nearest[1] - point).manhattanLength() <= 20:
                self.aircraftSelected.emit(nearest[0])
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Left:
            self.yaw_deg = (self.yaw_deg - 5) % 360
        elif key == Qt.Key.Key_Right:
            self.yaw_deg = (self.yaw_deg + 5) % 360
        elif key == Qt.Key.Key_Up:
            self.pitch_deg = min(80, self.pitch_deg + 3)
        elif key == Qt.Key.Key_Down:
            self.pitch_deg = max(15, self.pitch_deg - 3)
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom = min(4.0, self.zoom * 1.2)
        elif key == Qt.Key.Key_Minus:
            self.zoom = max(0.4, self.zoom / 1.2)
        elif key == Qt.Key.Key_Home:
            self.yaw_deg, self.pitch_deg, self.zoom = 0.0, 42.0, 1.0
        else:
            super().keyPressEvent(event)
            return
        self.update()
        event.accept()


class NativeCoveragePlot(QWidget):
    """Three dimensional polar diagram of observed ranges and altitude."""

    aircraftSelected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('3D receiver coverage')
        self.setAccessibleName('Observed receiver range and bearing coverage')
        layout = QVBoxLayout(self)
        self.help = QLabel(
            'Observed aircraft fixes over the last 24 hours, with distance by bearing and reported altitude. '
            'The envelope shows reception observations, not guaranteed radio coverage.'
        )
        self.help.setWordWrap(True)
        layout.addWidget(self.help)
        self.canvas = _CoverageCanvas(self)
        self.canvas.aircraftSelected.connect(self.aircraftSelected.emit)
        layout.addWidget(self.canvas, 1)

    def set_aircraft(self, rows, config, selected=''):
        self.canvas.set_data(rows, config, selected)

    def set_coverage(self, snapshot):
        self.canvas.set_coverage(snapshot)

    def set_range(self, range_nm):
        if _number(range_nm) and range_nm > 0:
            self.canvas.range_nm = float(range_nm)
            self.canvas.update()
