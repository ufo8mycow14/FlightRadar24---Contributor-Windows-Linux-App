"""Native Qt map and range radar. Only background tiles use the network."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence
import html
import math
from pathlib import Path
import time
from typing import Any, TypeGuard

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QUrl, Signal, QTimer
from PySide6.QtGui import (QColor, QFont, QHelpEvent, QIcon, QImage, QKeyEvent, QMouseEvent, QPainter,
                           QPainterPath, QPaintEvent, QPen, QPixmap, QPolygonF, QResizeEvent, QWheelEvent)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QButtonGroup, QComboBox, QHBoxLayout, QLabel, QPushButton, QToolTip, QVBoxLayout, QWidget

from . import __version__
from .airport_paths import WIND_DEGREES, classify_live_flow, runways_for_wind, track_matches_filter
from .spatial import Bounds, CollisionIndex
from .aircraft_symbols import FIREFIGHTING_ROLES, aircraft_symbol, firefighting_role, symbol_radius
from .native_symbols import draw_aircraft_symbol
from .native_sea_radar import draw_ais_symbol, draw_scope
from .waypoints import Waypoint, WaypointCatalog, directional_waypoint
from .display import (DISPLAY_DEFAULT, aircraft_hover_html, destination_point, is_emergency,
                      map_label_lines, north_offset_deg, radar_label_lines)

TileKey = tuple[int, int, int]
Coordinates = tuple[float, float]
MapRow = dict[str, Any]
TILE_SIZE = 256
MAX_LATITUDE = 85.05112878
RADAR_PALETTE = [QColor(8 + shade // 4, 16 + shade // 3, 30 + shade * 2 // 5).rgb()
                 for shade in range(256)]
SEA_PALETTE = [QColor(3 + shade // 6, 25 + shade * 2 // 5, 28 + shade // 3).rgb()
               for shade in range(256)]
AIR_DESCRIPTION = 'Air Traffic Control style: show received tracks on a dark map. For monitoring only, not air traffic control or navigation.'
SEA_DESCRIPTION = ('North up · approximate nautical-mile rings from map centre. Triangles show heading or course, '
                   'short lines show reported course. AIS only, not radar echoes or navigation guidance.')


def _number(value: object) -> TypeGuard[float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _position(latitude: object, longitude: object) -> bool:
    return (_number(latitude) and _number(longitude) and -90 <= latitude <= 90
            and -180 <= longitude <= 180)


def _project(latitude: float, longitude: float) -> Coordinates:
    """Return normalized Web Mercator coordinates, allowing unwrapped longitude."""
    latitude = max(-MAX_LATITUDE, min(MAX_LATITUDE, latitude))
    rad = math.radians(latitude)
    return (longitude + 180) / 360, (1 - math.asinh(math.tan(rad)) / math.pi) / 2


def _nearby(value: float, reference: float) -> float:
    return value + round(reference - value)


def _obstacle(widget: QWidget, margin: int) -> Bounds:
    area = widget.geometry().adjusted(-margin, -margin, margin, margin)
    return area.left(), area.top(), area.right(), area.bottom()


def _map_button_icon(kind: str) -> QIcon:
    pixmap = QPixmap(20, 20)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor('#e8edf4'), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    if kind == 'home':
        painter.drawEllipse(QPointF(10, 10), 5.5, 5.5)
        painter.drawLine(QPointF(10, 2.2), QPointF(10, 5.0))
        painter.drawLine(QPointF(10, 15.0), QPointF(10, 17.8))
        painter.drawLine(QPointF(2.2, 10), QPointF(5.0, 10))
        painter.drawLine(QPointF(15.0, 10), QPointF(17.8, 10))
        painter.setBrush(QColor('#79dbc8'))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(10, 10), 2.1, 2.1)
    else:
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            cx, cy = 10 + sx * 6.5, 10 + sy * 6.5
            painter.drawLine(QPointF(cx, cy), QPointF(cx - sx * 3.6, cy))
            painter.drawLine(QPointF(cx, cy), QPointF(cx, cy - sy * 3.6))
    painter.end()
    return QIcon(pixmap)


def _plane(painter: QPainter, point: QPointF, heading: object, selected: bool = False,
           emergency: bool = False, flash_on: bool = False, conflict: str = '', symbol: str = 'unknown',
           flow: str = '', firefighting_role: str | None = None) -> None:
    draw_aircraft_symbol(painter, point, float(heading) if _number(heading) else 0,
                         symbol, selected, emergency, flash_on, conflict, flow=flow,
                         firefighting_role=firefighting_role)


def _distance_bearing(origin: Coordinates, destination: Coordinates) -> tuple[float, float]:
    a, b = map(math.radians, (origin[0], destination[0]))
    dlat = b - a
    dlon = math.radians(destination[1] - origin[1])
    hav = math.sin(dlat / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(dlon / 2) ** 2
    distance = 3440.065 * 2 * math.asin(math.sqrt(max(0, min(1, hav))))
    bearing = math.atan2(math.sin(dlon) * math.cos(b),
                         math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(dlon))
    return distance, bearing


class _MapCanvas(QWidget):
    aircraftSelected = Signal(str)
    vesselSelected = Signal(str)

    def __init__(self, parent: QWidget | None = None, cache_dir: str | Path | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(300, 260)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName('Map of received aircraft. Arrow keys pan; plus and minus zoom; Home centres antenna; 0 fits aircraft.')
        self.setMouseTracking(True)
        self.zoom = 2
        self.center = QPointF(.5, .5)
        self.rows: list[MapRow] = []
        self.flarm_tracks: list[MapRow] = []
        self.traffic_mode = 'air'
        self.ships: list[MapRow] = []
        self.selected_ship = ''
        self._ship_markers: list[tuple[str, QPointF]] = []
        self.conflicts: dict[str, dict[str, Any]] = {}
        self._ring_cache_key: tuple[Coordinates, bool] | None = None
        self._ring_cache: tuple[tuple[int, float, tuple[tuple[float, float], ...]], ...] = ()
        self._hover_icao = ''
        self._guide_hover_icao = ''
        self._hover_point: QPointF | None = None
        self._hover_waypoint: Waypoint | None = None
        self.waypoint_catalog: WaypointCatalog | None = None
        self._waypoint_markers: list[tuple[Waypoint, QPointF, QRectF]] = []
        self._waypoint_count = 0
        self.airports: list[MapRow] = []
        self.airport_path_layers: dict[str, MapRow] = {}
        self.station: tuple[float, float] | None = None
        self.selected = ''
        self.banner_left = 10
        self.banner_top = 52
        self.radar_obstacles: list[Bounds] = []
        self.bottom_reserved = 0
        self.display = dict(DISPLAY_DEFAULT)
        self.view_mode = 'atc'
        self._radar_tiles: OrderedDict[tuple[int, bool], QPixmap] = OrderedDict()
        self._flash_on = False
        self._flash_timer = QTimer(self)
        self._flash_timer.setInterval(600)
        self._flash_timer.timeout.connect(self._tick_flash)
        self._flash_timer.start()
        self._guide_expiry_timer = QTimer(self)
        self._guide_expiry_timer.setSingleShot(True)
        self._guide_expiry_timer.timeout.connect(self.update)
        self._tiles: OrderedDict[TileKey, QPixmap] = OrderedDict()
        self._failed: dict[TileKey, float] = {}
        self._inflight: dict[TileKey, QNetworkReply] = {}
        self._needed: list[TileKey] = []
        self._markers: list[tuple[str, QPointF, QRectF]] = []
        self._marker_radii: dict[str, float] = {}
        self._press: QPointF | None = None
        self._last_drag: QPointF | None = None
        self._dragged = False
        self._network = QNetworkAccessManager(self)
        if cache_dir is not None:
            cache = QNetworkDiskCache(self._network)
            cache.setCacheDirectory(str(cache_dir))
            cache.setMaximumCacheSize(64 * 1024 * 1024)
            self._network.setCache(cache)
        self._tile_problem = False

    @property
    def world_size(self) -> int:
        return TILE_SIZE << self.zoom

    @property
    def ground_scale(self) -> float:
        return 1.0 if self.radar_view else 0.8

    @property
    def radar_view(self) -> bool:
        return self.view_mode != 'map3d'

    @property
    def atc_radar(self) -> bool:
        return self.view_mode == 'atc'

    @property
    def sea_radar(self) -> bool:
        return self.view_mode == 'marine'

    def _centre_latitude(self) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * self.center.y()))))

    def _elevated(self, painter: QPainter, point: QPointF, row: MapRow) -> QPointF:
        altitude = row.get('altitude')
        if self.radar_view or row.get('on_ground') or not _number(altitude) or altitude <= 0:
            return point
        rise = min(108.0, altitude / 400.0)
        target = point - QPointF(0, rise)
        painter.save()
        painter.setPen(QPen(QColor('#ffffff'), 4))
        painter.drawLine(point, target)
        painter.setPen(QPen(QColor('#10475e'), 2))
        painter.drawLine(point, target)
        painter.setBrush(QColor('#d2faf6'))
        painter.drawEllipse(point, 3, 3)
        painter.restore()
        return target

    def _screen(self, latitude: float, longitude: float) -> QPointF:
        x, y = _project(latitude, longitude)
        x = _nearby(x, self.center.x())
        return QPointF(self.width() / 2 + (x - self.center.x()) * self.world_size,
                       self.height() / 2 + (y - self.center.y()) * self.world_size * self.ground_scale)

    def set_center(self, latitude: float, longitude: float, zoom: int | None = None) -> None:
        if zoom is not None:
            self.zoom = max(0, min(18, int(zoom)))
        x, y = _project(latitude, longitude)
        self.center = QPointF(x % 1, max(0, min(1, y)))
        self.update()

    def zoom_at(self, delta: int, point: QPointF | None = None) -> None:
        self._hide_hover()
        zoom = max(0, min(18, self.zoom + delta))
        if zoom == self.zoom:
            return
        anchor = point if point is not None else QPointF(self.width() / 2, self.height() / 2)
        offset = anchor - QPointF(self.width() / 2, self.height() / 2)
        offset.setY(offset.y() / self.ground_scale)
        world_anchor = self.center + offset / self.world_size
        self.zoom = zoom
        center = world_anchor - offset / self.world_size
        self.center = QPointF(center.x() % 1, max(0, min(1, center.y())))
        self.update()

    def _tile_key(self, z: int, x: int, y: int) -> TileKey:
        return (z, x, y)

    @staticmethod
    def _tile_url(key: TileKey) -> tuple[str, bytes]:
        z, x, y = key
        return f'https://tile.openstreetmap.org/{z}/{x}/{y}.png', b'image/png'

    def _pump_tiles(self) -> None:
        now = time.monotonic()
        for key in self._needed:
            if len(self._inflight) >= 6:
                break
            if key in self._tiles or key in self._inflight or self._failed.get(key, 0) > now:
                continue
            url, accept = self._tile_url(key)
            request = QNetworkRequest(QUrl(url))
            request.setRawHeader(b'User-Agent', f'OmniRadar-Windows/{__version__} (native ADS-B receiver; QtNetwork)'.encode('ascii'))
            request.setRawHeader(b'Accept', accept)
            request.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute,
                                 QNetworkRequest.CacheLoadControl.PreferCache)
            request.setAttribute(QNetworkRequest.Attribute.CacheSaveControlAttribute, True)
            request.setTransferTimeout(12000)
            reply = self._network.get(request)
            self._inflight[key] = reply
            reply.finished.connect(lambda key=key, reply=reply: self._tile_finished(key, reply))

    def _tile_finished(self, key: TileKey, reply: QNetworkReply) -> None:
        self._inflight.pop(key, None)
        pixmap = QPixmap()
        ok = reply.error() == QNetworkReply.NetworkError.NoError and pixmap.loadFromData(reply.readAll())
        if ok:
            self._tiles[key] = pixmap
            self._tiles.move_to_end(key)
            while len(self._tiles) > 256:
                self._tiles.popitem(last=False)
            self._failed.pop(key, None)
        else:
            self._failed[key] = time.monotonic() + 30
            # Keep failure tracking bounded as the user pans around the world.
            if len(self._failed) > 512:
                self._failed = dict(list(self._failed.items())[-256:])
        reply.deleteLater()
        self._tile_problem = any(self._failed.get(key, 0) > time.monotonic() for key in self._needed)
        self.update()
        self._pump_tiles()

    def _tick_flash(self) -> None:
        flashing = self.display.get('emergency_flash', True)
        active = any((flashing and is_emergency(row)) or
                     (self.display.get('conflict_flash', True) and
                      self.display.get('conflict_enabled', True) and
                      row.get('icao') in self.conflicts) for row in self.rows)
        if active:
            self._flash_on = not self._flash_on
            self.update()
        elif self._flash_on:
            self._flash_on = False
            self.update()

    def _emergency_flash_on(self) -> bool:
        # Steady red when flashing is switched off in Display preferences.
        return self._flash_on if self.display.get('emergency_flash', True) else True

    def _warning_style(self, row: MapRow) -> tuple[str, bool]:
        if is_emergency(row):
            return 'red', self._emergency_flash_on()
        alert = self.conflicts.get(row.get('icao', ''), {}) if self.display.get('conflict_enabled', True) else {}
        level = alert.get('level', '')
        return level, (self._flash_on if self.display.get('conflict_flash', True) else True)

    def _label_box(self, point: QPointF, width: float, height: float, occupied: CollisionIndex,
                   marker_bounds: CollisionIndex) -> tuple[QRectF, Bounds]:
        """Prefer a nearby label position that leaves other planes and labels visible."""
        px, py = point.x(), point.y()
        max_left = self.width() - width - 4.0
        usable_bottom = max(height + 8.0, self.height() - self.bottom_reserved - 8.0)
        max_top = usable_bottom - height
        best_overlap = math.inf
        best_tuple = None
        offsets = ((18.0, -10.0), (-width - 18.0, -10.0), (18.0, -height - 26.0),
                   (-width - 18.0, -height - 26.0), (18.0, 26.0), (-width - 18.0, 26.0))
        if self.radar_view:
            offsets = ((28, -height - 18), (-width - 28, -height - 18), (28, 18), (-width - 28, 18), *offsets[:2])
        for dx, dy in offsets:
            bl = max(4.0, min(px + dx, max_left))
            bt = max(4.0, min(py + dy, max_top))
            br = bl + width
            bb = bt + height
            overlap = 0.0
            for ol, ot, or_, ob in occupied.nearby(bl, bt, br, bb):
                if bl < or_ and br > ol and bt < ob and bb > ot:
                    overlap += (min(br, or_) - max(bl, ol)) * (min(bb, ob) - max(bt, ot))
                    if overlap >= best_overlap:
                        break
            if overlap < best_overlap:
                for ol, ot, or_, ob in marker_bounds.nearby(bl, bt, br, bb):
                    if bl < or_ and br > ol and bt < ob and bb > ot:
                        overlap += (min(br, or_) - max(bl, ol)) * (min(bb, ob) - max(bt, ot))
                        if overlap >= best_overlap:
                            break
            if overlap == 0.0:
                return QRectF(bl, bt, width, height), (bl, bt, br, bb)
            if overlap < best_overlap:
                best_overlap = overlap
                best_tuple = (bl, bt, br, bb)
        assert best_tuple is not None
        bl, bt, _, _ = best_tuple
        return QRectF(bl, bt, width, height), best_tuple

    def _radar_tile(self, tile: QPixmap) -> QPixmap:
        key = (tile.cacheKey(), self.sea_radar)
        if key not in self._radar_tiles:
            image = tile.toImage().convertToFormat(QImage.Format.Format_Grayscale8)
            image = image.convertToFormat(QImage.Format.Format_Indexed8)
            image.setColorTable((SEA_PALETTE if self.sea_radar else RADAR_PALETTE)[::-1])
            self._radar_tiles[key] = QPixmap.fromImage(image)
            if len(self._radar_tiles) > 96:
                self._radar_tiles.popitem(last=False)
        self._radar_tiles.move_to_end(key)
        return self._radar_tiles[key]

    @staticmethod
    def _radar_target(painter: QPainter, point: QPointF, track: object, colour: str, chosen: bool) -> None:
        painter.save()
        painter.translate(point)
        painter.setBrush(QColor('#091320'))
        painter.setPen(QPen(QColor(colour), 2))
        painter.drawRect(QRectF(-5, -5, 10, 10))
        if chosen:
            painter.setPen(QPen(QColor('#66e8ff'), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(), 11, 11)
        if _number(track):
            painter.rotate(track % 360)
            painter.setPen(QPen(QColor(colour), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(0, -8), QPointF(0, -25))
        painter.restore()

    @staticmethod
    def _radar_label(painter: QPainter, point: QPointF, box: QRectF, lines: list[str], colour: str,
                     line_height: float, emphasized: bool) -> None:
        painter.save()
        anchor = QPointF(max(box.left(), min(point.x(), box.right())),
                         max(box.top(), min(point.y(), box.bottom())))
        direction = anchor - point
        distance = math.hypot(direction.x(), direction.y())
        if distance > 8:
            painter.setPen(QPen(QColor(colour), 1))
            painter.drawLine(point + direction * (8 / distance), anchor)
        painter.setPen(QPen(QColor(colour), 1) if emphasized else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(5, 14, 26, 225))
        painter.drawRoundedRect(box, 3, 3)
        for index, line in enumerate(lines):
            painter.setPen(QColor(colour if emphasized or index == 0 else '#ffda78'))
            painter.drawText(QRectF(box.left() + 5, box.top() + 3 + index * line_height,
                                    box.width() - 8, line_height),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
        painter.restore()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor('#03191c' if self.sea_radar else '#091220' if self.radar_view else '#dbe8ed'))
        world = self.world_size
        left = self.center.x() * world - self.width() / 2
        ground_height = self.height() / self.ground_scale
        top = self.center.y() * world - ground_height / 2
        count = 2 ** self.zoom
        needed = []
        for tile_y in range(max(0, math.floor(top / TILE_SIZE)),
                            min(count - 1, math.floor((top + ground_height) / TILE_SIZE)) + 1):
            for tile_x in range(math.floor(left / TILE_SIZE), math.floor((left + self.width()) / TILE_SIZE) + 1):
                key = self._tile_key(self.zoom, tile_x % count, tile_y)
                if key not in needed:
                    needed.append(key)
                box = QRectF(tile_x * TILE_SIZE - left, (tile_y * TILE_SIZE - top) * self.ground_scale,
                             TILE_SIZE, TILE_SIZE * self.ground_scale)
                tile = self._tiles.get(key)
                if tile is not None:
                    self._tiles.move_to_end(key)
                    if self.radar_view:
                        tile = self._radar_tile(tile)
                    painter.drawPixmap(box, tile, QRectF(tile.rect()))
                else:
                    painter.setPen(QPen(QColor('#103334' if self.sea_radar else '#1e293b' if self.radar_view else '#bdcfd6'), 1))
                    painter.drawRect(box)
        self._needed = needed
        painter.setClipRect(self.rect())
        if self.traffic_mode != 'sea':
            self._draw_waypoints(painter)
            self._draw_airport_paths(painter)
            self._draw_waypoint_guide(painter)
        else:
            self._waypoint_markers = []
        if self.sea_radar:
            draw_scope(painter, self._centre_latitude(), world, bool(self.display.get('range_rings', True)),
                       bool(self.display.get('cardinals', True)))
        selected_icao = self.selected
        ordered = [] if self.traffic_mode == 'sea' else sorted(self.rows, key=lambda row: row.get('icao') == selected_icao)
        half_w = self.width() / 2.0
        half_h = self.height() / 2.0
        cx, cy = self.center.x(), self.center.y()
        flows = {str(row.get('icao', '')): classify_live_flow(row, self.airports) for row in ordered}
        for row in ordered:
            icao_str = str(row.get('icao', ''))
            chosen = icao_str == selected_icao
            flow = flows.get(icao_str, '')
            role = firefighting_role(row)
            level, flash_on = self._warning_style(row)
            trail = [point for point in row.get('trail', [])
                     if isinstance(point, (list, tuple)) and len(point) >= 2 and _position(point[0], point[1])]
            if trail:
                trail.append((row['latitude'], row['longitude']))
                points = []
                reference = _nearby(_project(row['latitude'], row['longitude'])[0], cx)
                for latitude, longitude, *_ in reversed(trail):
                    x, y = _project(latitude, longitude)
                    x = _nearby(x, reference)
                    points.append(QPointF((x - cx) * world + half_w,
                                          (y - cy) * world * self.ground_scale + half_h))
                    reference = x
                role_spec = FIREFIGHTING_ROLES.get(role or '')
                trail_color = QColor(
                    '#ff2d3f' if level == 'red' and flash_on else '#fff0f1' if level == 'red' else
                    '#ffdf00' if level == 'yellow' and flash_on else '#fffde2' if level == 'yellow' else
                    '#ba7a04' if chosen else
                    role_spec['fill'] if role_spec else
                    '#16a34a' if flow == 'arrival' else
                    '#1d4ed8' if flow == 'departure' else
                    '#64748b' if flow == 'ground' else
                    '#0f766e'
                )
                if self.radar_view and not level:
                    trail_color = QColor('#66e8ff' if chosen else '#e4b958')
                trail_pen = QPen(trail_color, 3 if level else 2.5 if chosen else 2.0, Qt.PenStyle.CustomDashLine,
                                 Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                trail_pen.setDashPattern([0.5, 3.0] if self.radar_view else [1.2, 2.4])
                painter.setPen(trail_pen)
                painter.drawPolyline(QPolygonF(points))
        if not self.sea_radar and self.station is not None and self.display.get('range_rings', True):
            self._draw_range_rings(painter)
        if self.station is not None:
            center = self._screen(*self.station)
            painter.setPen(QPen(QColor('white'), 2))
            painter.setBrush(QColor('#087768'))
            painter.drawEllipse(center, 6, 6)
        self._draw_ships(painter)
        self._markers = []
        self._marker_radii = {}
        occupied = CollisionIndex(self.radar_obstacles if self.radar_view else ())
        marker_bounds = CollisionIndex()
        if self.radar_view:
            for widget in self.children():
                if isinstance(widget, QWidget) and widget.isVisible():
                    marker_bounds.append((widget.x(), widget.y(), widget.x() + widget.width(), widget.y() + widget.height()))
        prepared = []
        for row in ordered:
            p = self._screen(row['latitude'], row['longitude'])
            p = self._elevated(painter, p, row)
            category_symbol = aircraft_symbol(row)
            role = firefighting_role(row)
            role_spec = FIREFIGHTING_ROLES.get(role or '')
            symbol = (role_spec['symbol'] if category_symbol == 'unknown' and role_spec
                      else category_symbol)
            radius = 14 if self.radar_view else symbol_radius(symbol)
            marker_bounds.append((p.x() - radius, p.y() - radius, p.x() + radius, p.y() + radius))
            prepared.append((row, p, symbol, radius, role if role_spec else None))
        painter.setFont(QFont('Consolas', 10, QFont.Weight.DemiBold) if self.radar_view else QFont('Segoe UI', 9))
        fm = painter.fontMetrics()
        line_height = fm.height()
        view_rect = QRectF(self.rect())
        if not self.radar_view:
            view_rect = view_rect.adjusted(-40, -40, 40, 40)
        for row, point, symbol, radius, role in prepared:
            if not view_rect.contains(point):
                continue
            chosen = row.get('icao') == selected_icao
            emergency = is_emergency(row)
            level, flash_on = self._warning_style(row)
            icao_str = str(row.get('icao', ''))
            flow = flows.get(icao_str, '')
            self._marker_radii[icao_str] = radius
            if self.radar_view:
                radar_colour = ('#ff7885' if level == 'red' else '#ffea59' if level == 'yellow' else
                                '#66e8ff' if chosen else '#81f4bd')
                self._radar_target(painter, point, row.get('track'),
                                   radar_colour if level or chosen else '#ffd46c', chosen)
            else:
                _plane(painter, point, row.get('track'), chosen, emergency, flash_on, level,
                       symbol, flow=flow, firefighting_role=role)
            if level:
                painter.setPen(QPen(QColor('#ff2d3f' if level == 'red' else '#d6ae00'), 3 if flash_on else 1.6))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                ring = radius + (5 if flash_on else 2)
                painter.drawEllipse(point, ring, ring)
            formatter = radar_label_lines if self.radar_view else map_label_lines
            lines = formatter(row, self.display, self.station)
            if lines and row.get('source') == 'radarcape-http':
                lines[0] += ' · Radarcape'
            elif lines and (row.get('source') == 'fr24-api' or row.get('fr24_position')):
                lines[0] += ' · FR24'
            if role:
                if not lines:
                    lines = [str(row.get('callsign') or row.get('icao') or '')[:32]]
                lines.append(FIREFIGHTING_ROLES[role]['tag'])
            # Warning identity remains visible even with ordinary labels hidden.
            if level:
                if not lines:
                    lines = [str(row.get('callsign') or row.get('icao') or '')[:32]]
                lines.append('EMERGENCY' if emergency else 'Estimated conflict · ' + level)
            box = QRectF(point.x() + 15, point.y() - 10, 0, 0)
            if lines:
                width = max(fm.horizontalAdvance(line) for line in lines) + 10
                box, box_tuple = self._label_box(point, width, 6 + line_height * len(lines),
                                                 occupied, marker_bounds)
                occupied.append(box_tuple)
                if self.radar_view:
                    self._radar_label(painter, point, box, lines, radar_colour, line_height, chosen or bool(level))
                    self._markers.append((icao_str, point, box))
                    continue
                edge = ('#c62f3b' if level == 'red' else '#a58300' if level == 'yellow' else
                        '#bd933e' if chosen else '#16a34a' if flow == 'arrival' else
                        '#2563eb' if flow == 'departure' else '#8bbcaf')
                background = ('#c62f3b' if flash_on else '#ffe9ea') if level == 'red' else (
                    '#ffdf00' if flash_on else '#fffde2') if level == 'yellow' else (
                    '#fff1ce' if chosen else '#ecfdf5' if flow == 'arrival' else
                    '#eff6ff' if flow == 'departure' else '#f2fffb')
                painter.setPen(QPen(QColor(edge), 1.5 if level else 1))
                painter.setBrush(QColor(background))
                painter.drawRoundedRect(box, 3, 3)
                painter.setPen(QColor('#ffffff' if level == 'red' and flash_on else '#172e3d'))
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, '\n'.join(lines))
            self._markers.append((icao_str, point, box))
        # FLARM has a separate namespace and visual treatment. Never turn its
        # opaque local IDs into ADS-B aircraft rows or provider identities.
        for track in self.flarm_tracks if self.traffic_mode != 'sea' else ():
            if not _position(track.get('latitude'), track.get('longitude')):
                continue
            track_id = str(track.get('id') or '')
            marker_id = 'FLARM:' + track_id
            point = self._elevated(painter, self._screen(track['latitude'], track['longitude']), track)
            if not view_rect.contains(point):
                continue
            chosen = marker_id == selected_icao
            painter.setPen(QPen(QColor('#063b4a'), 1.5))
            painter.setBrush(QColor('#74e4e8' if chosen else '#34b6c2'))
            diamond = QPolygonF([QPointF(point.x(), point.y()-8), QPointF(point.x()+8, point.y()),
                                 QPointF(point.x(), point.y()+8), QPointF(point.x()-8, point.y())])
            painter.drawPolygon(diamond)
            label = str(track.get('callsign') or track.get('registration') or ('FLARM ' + track_id[:8]))
            label = 'FLARM · ' + label[:24]
            box = QRectF(point.x()+12, point.y()-9, fm.horizontalAdvance(label)+10, line_height+6)
            painter.setPen(QPen(QColor('#167681' if chosen else '#246571'), 1))
            painter.setBrush(QColor('#d8fbfc'))
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(QColor('#123b43'))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
            self._markers.append((marker_id, point, box))
            self._marker_radii[marker_id] = 11
        painter.setClipping(False)
        painter.setPen(QColor('#163645'))
        if self.traffic_mode == 'sea' and not self.ships:
            self._banner(painter, 'No recent AIS positions. Check Settings → USB receivers and decoders.', self.banner_top)
        elif not self.rows and self.traffic_mode == 'air':
            self._banner(painter, 'Waiting for aircraft with a position. Aircraft without coordinates remain in the list.', self.banner_top)
        if self._tile_problem:
            self._banner(painter, 'Map tiles unavailable. Received positions still update.', self.height() - self.bottom_reserved - 52)
        self._draw_scale(painter)
        if not self.sea_radar and self.width() >= 480:
            self._draw_compass(painter)
        painter.end()
        if self._hover_icao or self._hover_waypoint:
            self._refresh_hover()
        self._pump_tiles()

    def _draw_ships(self, painter: QPainter) -> None:
        self._ship_markers = []
        if self.traffic_mode == 'air':
            return
        bounds = self.rect().adjusted(-22, -22, 22, 22)
        painter.save()
        for ship in self.ships:
            point = self._screen(ship['latitude'], ship['longitude'])
            if not bounds.contains(point.toPoint()):
                continue
            selected = ship['mmsi'] == self.selected_ship
            beacon = ship.get('emergency')
            local_colour = '#72ffb4' if self.sea_radar else '#49d6ff'
            colour = '#ff667b' if beacon else '#ffd168' if selected else '#cbafff' if ship.get('data_source') == 'AISHub' else local_colour
            painter.save()
            painter.translate(point)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if selected or beacon:
                painter.setPen(QPen(QColor('#172635'), 4))
                painter.drawEllipse(QPointF(), 14, 14)
                painter.setPen(QPen(QColor(colour), 2))
                painter.drawEllipse(QPointF(), 14, 14)
            painter.setPen(QPen(QColor('#071c35'), 1.7))
            painter.setBrush(QColor(colour))
            course = ship.get('course_over_ground_deg')
            if not _number(course) or not 0 <= course < 360:
                course = None
            heading = ship.get('heading_deg')
            if not _number(heading) or not 0 <= heading < 360:
                heading = course
            if self.sea_radar:
                draw_ais_symbol(painter, colour, heading, course)
            elif heading is None:
                painter.drawRect(QRectF(-5, -5, 10, 10))
            else:
                painter.rotate(heading)
                painter.drawPolygon(QPolygonF([QPointF(0, -12), QPointF(6, -3), QPointF(5, 9),
                                               QPointF(-5, 9), QPointF(-6, -3)]))
            painter.restore()
            self._ship_markers.append((ship['mmsi'], point))
            if selected or beacon:
                text = f"{beacon or ship.get('data_source') or 'AIS'} · {ship.get('name') or ship['mmsi']}"
                speed = ship.get('speed_over_ground_knots')
                if self.sea_radar and _number(speed):
                    text += f' · {speed:.1f} kt'
                metrics = painter.fontMetrics()
                text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(80, self.width() // 2 - 30))
                width = metrics.horizontalAdvance(text) + 14
                left = point.x() + 19 if point.x() + width + 19 <= self.width() else point.x() - width - 19
                label = QRectF(left, point.y() - 13, width, 26)
                painter.fillRect(label, QColor('#071c35'))
                painter.setPen(QColor('#ffffff'))
                painter.drawText(label, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def _draw_airport_paths(self, painter: QPainter) -> None:
        if not self.display.get('airport_paths', False) or not self.airport_path_layers:
            return
        world = self.world_size
        half_w, half_h = self.width() / 2.0, self.height() / 2.0
        cx, cy = self.center.x(), self.center.y()
        painter.save()
        view_rect = QRectF(self.rect()).adjusted(-80, -80, 80, 80)

        def to_poly(coords: Sequence[Coordinates]) -> list[QPointF]:
            pts: list[QPointF] = []
            if not coords:
                return pts
            ref = _nearby(_project(coords[0][0], coords[0][1])[0], cx)
            for lat, lon in coords:
                x, y = _project(lat, lon)
                x = _nearby(x, ref)
                pts.append(QPointF((x - cx) * world + half_w, (y - cy) * world * self.ground_scale + half_h))
                ref = x
            return pts

        pens = {
            'overflight': QPen(QColor(100, 116, 139, 76), 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin),
            'arrival': QPen(QColor(22, 163, 74, 135), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin),
            'departure': QPen(QColor(37, 99, 235, 135), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin),
        }
        badge_font = QFont('Segoe UI', 8)
        badge_font.setBold(True)
        rwy_font = QFont('Segoe UI', 7)
        rwy_font.setBold(True)

        for code, layer in self.airport_path_layers.items():
            state = layer.get('state') or {}
            if not state.get('enabled', True):
                continue
            data = layer.get('data') or {}
            airport = data.get('airport') or {}
            if not _position(airport.get('latitude'), airport.get('longitude')):
                continue
            ends = data.get('runway_ends') or []
            filter_mode = state.get('filter_mode', 'all')
            rwy_filter = state.get('runway', 'ALL')
            wind_filter = state.get('wind', 'ALL')
            buckets: dict[str, list[list[tuple[float, float]]]] = {'overflight': [], 'arrival': [], 'departure': []}
            for tr in data.get('tracks') or ():
                if not track_matches_filter(
                    tr,
                    filter_mode=filter_mode,
                    runway=rwy_filter,
                    wind=wind_filter,
                    runway_ends=ends,
                    show_arrivals=state.get('show_arrivals', True),
                    show_departures=state.get('show_departures', True),
                    show_overflights=state.get('show_overflights', True),
                ):
                    continue
                pts = tr.get('points') or []
                if len(pts) >= 2:
                    buckets.setdefault(tr.get('kind', 'overflight'), []).append(pts)

            for kind in ('overflight', 'arrival', 'departure'):
                tracks = buckets[kind]
                if not tracks:
                    continue
                painter.setPen(pens[kind])
                for path_points in tracks:
                    poly = to_poly(path_points)
                    if len(poly) >= 2:
                        painter.drawPolyline(QPolygonF(poly))

            # Active runways highlighted in gold when filtering by runway or wind.
            active_ends = set()
            if filter_mode == 'runway' and rwy_filter != 'ALL':
                active_ends.add(str(rwy_filter).upper())
            elif filter_mode == 'wind' and wind_filter != 'ALL':
                active_ends.update(runways_for_wind(ends, wind_filter))

            for pair in data.get('runways') or ():
                coords = pair.get('coords')
                if not (isinstance(coords, list) and len(coords) == 4 and
                        _position(coords[0], coords[1]) and _position(coords[2], coords[3])):
                    continue
                p1 = self._screen(coords[0], coords[1])
                p2 = self._screen(coords[2], coords[3])
                if not (view_rect.contains(p1) or view_rect.contains(p2)):
                    continue
                is_active = bool(active_ends and (
                    str(pair.get('le', '')).upper() in active_ends or str(pair.get('he', '')).upper() in active_ends
                ))
                painter.setPen(QPen(QColor('#0f172a'), 5.5 if is_active else 4.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
                painter.drawLine(p1, p2)
                painter.setPen(QPen(QColor('#fbbf24' if is_active else '#e2e8f0'), 3.2 if is_active else 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
                painter.drawLine(p1, p2)
                if self.zoom >= 10:
                    painter.setFont(rwy_font)
                    for ident, pt in ((pair.get('le', ''), p1), (pair.get('he', ''), p2)):
                        if not ident:
                            continue
                        lit = ident.upper() in active_ends
                        box = QRectF(pt.x() - 14, pt.y() - 8, 28, 15)
                        painter.setPen(QPen(QColor('#b45309' if lit else '#334155'), 1))
                        painter.setBrush(QColor('#fef3c7' if lit else '#f8fafc'))
                        painter.drawRoundedRect(box, 3, 3)
                        painter.setPen(QColor('#78350f' if lit else '#0f172a'))
                        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, ident)

            apt_pt = self._screen(airport['latitude'], airport['longitude'])
            if view_rect.contains(apt_pt):
                painter.setPen(QPen(QColor('#ffffff'), 2))
                painter.setBrush(QColor('#1d4ed8'))
                painter.drawEllipse(apt_pt, 6, 6)
                tag = code
                if filter_mode == 'runway' and rwy_filter != 'ALL':
                    tag += f' · RWY {rwy_filter}'
                elif filter_mode == 'wind' and wind_filter != 'ALL':
                    matched = runways_for_wind(ends, wind_filter)
                    tag += f' · {wind_filter} wind' + (f' (RWY {"/".join(matched[:2])})' if matched else '')
                painter.setFont(badge_font)
                tw = painter.fontMetrics().horizontalAdvance(tag) + 12
                tbox = QRectF(apt_pt.x() + 9, apt_pt.y() - 10, tw, 20)
                painter.setPen(QPen(QColor('#1e3a8a'), 1))
                painter.setBrush(QColor(255, 255, 255, 232))
                painter.drawRoundedRect(tbox, 4, 4)
                painter.setPen(QColor('#0f172a'))
                painter.drawText(tbox, Qt.AlignmentFlag.AlignCenter, tag)
                if filter_mode == 'wind' and wind_filter in WIND_DEGREES:
                    # Wind arrow shows wind blowing FROM wind_deg across the airfield.
                    from_rad = math.radians(WIND_DEGREES[wind_filter])
                    ux, uy = math.sin(from_rad), -math.cos(from_rad)
                    start = apt_pt + QPointF(ux * 34, uy * 34)
                    tip = apt_pt + QPointF(ux * 10, uy * 10)
                    painter.setPen(QPen(QColor('#b45309'), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    painter.drawLine(start, tip)
                    dx, dy = -ux, -uy
                    left_wing = tip + QPointF((-dx * 0.7 - dy * 0.5) * 8, (-dy * 0.7 + dx * 0.5) * 8)
                    right_wing = tip + QPointF((-dx * 0.7 + dy * 0.5) * 8, (-dy * 0.7 - dx * 0.5) * 8)
                    painter.drawLine(tip, left_wing)
                    painter.drawLine(tip, right_wing)
        painter.restore()

    def _draw_waypoints(self, painter: QPainter) -> None:
        self._waypoint_markers = []
        self._waypoint_count = 0
        catalog = self.waypoint_catalog
        if not self.display.get('aviation_waypoints', False) or catalog is None or self.zoom < 7:
            return
        half_x = (self.width()/2+40)/self.world_size
        half_y = (self.height()/2+40)/(self.world_size * self.ground_scale)
        west, east = (self.center.x()-half_x)*360-180, (self.center.x()+half_x)*360-180
        def latitude(offset: float) -> float:
            return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * max(0, min(1, offset))))))
        south, north = latitude(self.center.y()+half_y), latitude(self.center.y()-half_y)
        painter.save()
        painter.setFont(QFont('Segoe UI', 8))
        fm = painter.fontMetrics()
        label_h = fm.height() + 2
        occupied: list[tuple[float, float, float, float]] = []
        cells: set[tuple[int, int]] = set()
        aircraft_bounds = [(p.x()-30, p.y()-30, p.x()+30, p.y()+30) for p in
                           (self._screen(r['latitude'],r['longitude']) for r in self.rows)]
        visible = list(catalog.visible(west,south,east,north))
        visible.sort(key=lambda p:(p.ident,p.latitude,p.longitude))
        view_rect = QRectF(self.rect())
        max_y = self.height() - self.bottom_reserved - 10
        max_r = self.width() - 50
        max_b = self.height() - self.bottom_reserved - 12
        for waypoint in visible:
            point = self._screen(waypoint.latitude,waypoint.longitude)
            if not view_rect.contains(point) or point.y() > max_y:
                continue
            self._waypoint_count += 1
            cell = (int(point.x()//14),int(point.y()//14))
            if cell in cells or len(self._waypoint_markers) >= 1500:
                continue
            cells.add(cell)
            painter.setPen(QPen(QColor('#72508f'),1.3))
            painter.setBrush(QColor('#fbf6ff'))
            painter.drawPolygon(QPolygonF([point+QPointF(0,-5),point+QPointF(-4.5,3.5),point+QPointF(4.5,3.5)]))
            box = QRectF()
            if self.zoom >= 8 and len(occupied) < 220:
                width = fm.horizontalAdvance(waypoint.ident)+6
                cl, ct = point.x() + 7, point.y() - 8
                cr, cb = cl + width, ct + label_h
                if (cr < max_r and ct > 72 and cb < max_b and
                        not any(cl < or_ and cr > ol and ct < ob and cb > ot for ol, ot, or_, ob in occupied) and
                        not any(cl < or_ and cr > ol and ct < ob and cb > ot for ol, ot, or_, ob in aircraft_bounds)):
                    box = QRectF(cl, ct, width, label_h)
                    painter.fillRect(box,QColor(255,250,255,215))
                    painter.setPen(QColor('#613582'))
                    painter.drawText(box,Qt.AlignmentFlag.AlignCenter,waypoint.ident)
                    occupied.append((cl - 4, ct - 3, cr + 4, cb + 3))
            self._waypoint_markers.append((waypoint,point,box))
        painter.restore()

    def _hit_waypoint(self, position: QPointF) -> Waypoint | None:
        if not self.display.get('aviation_waypoints',False):
            return None
        for waypoint, point, box in reversed(self._waypoint_markers):
            delta = position-point
            if delta.x()**2+delta.y()**2 <= 64 or box.contains(position):
                return waypoint
        return None

    def _draw_waypoint_guide(self, painter: QPainter) -> None:
        if not self.display.get('aviation_waypoints', False) or self.waypoint_catalog is None:
            self._guide_expiry_timer.stop()
            return
        icao = self._guide_hover_icao or self.selected
        row = next((row for row in self.rows if row.get('icao') == icao), None)
        if row is None or row.get('on_ground') is True:
            self._guide_expiry_timer.stop()
            return
        field_times = row.get('field_times') or {}
        try:
            now = time.time()
            position_ages = (now - float(field_times['latitude']), now - float(field_times['longitude']))
            track_age = now - float(field_times['track'])
        except (KeyError, TypeError, ValueError, OverflowError):
            self._guide_expiry_timer.stop()
            return
        if (not all(math.isfinite(age) and 0 <= age <= 30 for age in position_ages) or
                not math.isfinite(track_age) or not 0 <= track_age <= 15):
            self._guide_expiry_timer.stop()
            return
        target = directional_waypoint(self.waypoint_catalog, row['latitude'], row['longitude'], row.get('track'))
        if target is None:
            self._guide_expiry_timer.stop()
            return
        expiry = min(float(field_times['latitude']) + 30,
                     float(field_times['longitude']) + 30,
                     float(field_times['track']) + 15)
        self._guide_expiry_timer.start(max(1, math.ceil((expiry - now) * 1000)))
        origin = self._screen(row['latitude'], row['longitude'])
        origin_x, _ = _project(row['latitude'], row['longitude'])
        origin_x = _nearby(origin_x, self.center.x())
        target_x, target_y = _project(target.latitude, target.longitude)
        target_x = _nearby(target_x, origin_x)
        destination = QPointF((target_x - self.center.x()) * self.world_size + self.width() / 2,
                              (target_y - self.center.y()) * self.world_size * self.ground_scale + self.height() / 2)
        painter.save()
        painter.setPen(QPen(QColor('#5b4300'), 4, Qt.PenStyle.DotLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(origin, destination)
        painter.setPen(QPen(QColor('#ffd229'), 2, Qt.PenStyle.DotLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(origin, destination)
        if QRectF(origin, destination).normalized().intersects(QRectF(self.rect())):
            label = f'Directional suggestion · not filed route · {target.ident}'
            font = QFont('Segoe UI', 8)
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(label) + 12
            label_box = QRectF((origin.x() + destination.x()) / 2 - width / 2,
                               (origin.y() + destination.y()) / 2 - 20, width, 20)
            label_box.translate(max(0, -label_box.left()) + min(0, self.width() - label_box.right()),
                                max(0, -label_box.top()) + min(0, self.height() - label_box.bottom()))
            painter.setPen(QPen(QColor('#8b6900'), 1))
            painter.setBrush(QColor(255, 248, 210, 235))
            painter.drawRoundedRect(label_box, 3, 3)
            painter.setPen(QColor('#392b00'))
            painter.drawText(label_box, Qt.AlignmentFlag.AlignCenter, label)
        painter.restore()

    def _draw_range_rings(self, painter: QPainter) -> None:
        """Dotted 50-unit range rings around the antenna, replacing the old radar box."""
        metric = self.display.get('units') == 'metric'
        steps = range(50, 501, 50) if metric else range(50, 301, 50)
        station = self.station
        if station is None:
            return
        origin = self._screen(*station)
        offset = north_offset_deg(self.display)
        painter.save()
        ring_font = QFont('Segoe UI', 8)
        painter.setFont(ring_font)
        cache_key = (station, metric)
        if self._ring_cache_key != cache_key:
            self._ring_cache_key = cache_key
            cached = []
            for step in steps:
                distance_nm = step / 1.852 if metric else float(step)
                coords = tuple(destination_point(station[0], station[1], bearing, distance_nm)
                               for bearing in range(0, 361, 6))
                cached.append((step, distance_nm, coords))
            self._ring_cache = tuple(cached)
        drawn: list[float] = []
        for step, distance_nm, coords in self._ring_cache:
            points = [self._screen(lat, lon) for lat, lon in coords]
            radius = max(abs(points[0].y() - origin.y()), abs(points[15].x() - origin.x()))
            if radius < 24 or radius > max(self.width(), self.height()) * 1.6:
                continue
            ring_colour = QColor(98, 185, 191, 150) if self.radar_view else QColor(8, 119, 104, 130)
            painter.setPen(QPen(ring_colour, 1.2, Qt.PenStyle.DotLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline(QPolygonF(points))
            label = f'{step} km' if metric else f'{step} NM'
            top = points[3]
            painter.setPen(QColor('#89d0d5' if self.radar_view else '#087768'))
            painter.drawText(QRectF(top.x() + 4, top.y() - 9, 64, 16), label)
            drawn.append(distance_nm)
        if drawn and self.display.get('cardinals', True):
            bold = QFont('Segoe UI', 9); bold.setBold(True)
            painter.setFont(bold)
            view = QRectF(self.rect()).adjusted(-4, -4, 4, 4)
            for label, bearing in (('N', 0), ('E', 90), ('S', 180), ('W', 270)):
                point = None
                for distance_nm in reversed(drawn):
                    lat, lon = destination_point(station[0], station[1], (bearing + offset) % 360, distance_nm)
                    candidate = self._screen(lat, lon)
                    if view.contains(candidate):
                        point = candidate
                        break
                if point is None:
                    continue
                painter.setPen(QPen(QColor('#087768'), 1))
                painter.setBrush(QColor(255, 255, 255, 215))
                painter.drawEllipse(point, 10, 10)
                painter.setPen(QColor('#c62f3b' if label == 'N' else '#163645'))
                painter.drawText(QRectF(point.x() - 10, point.y() - 10, 20, 20), Qt.AlignmentFlag.AlignCenter, label)
        painter.restore()

    def _draw_compass(self, painter: QPainter) -> None:
        """Compass rose whose N follows the chosen true/magnetic reference."""
        if not self.display.get('cardinals', True):
            return
        offset = north_offset_deg(self.display)
        centre = QPointF(self.width() - 78, 46)
        radius = 30
        painter.save()
        painter.setPen(QPen(QColor(22, 54, 69, 190), 1))
        painter.setBrush(QColor(255, 255, 255, 215))
        painter.drawEllipse(centre, radius, radius)
        bold = QFont('Segoe UI', 8); bold.setBold(True)
        painter.setFont(bold)
        for label, bearing in (('N', 0), ('E', 90), ('S', 180), ('W', 270)):
            angle = math.radians(bearing + offset - 90)
            point = centre + QPointF(math.cos(angle) * (radius - 9), math.sin(angle) * (radius - 9))
            painter.setPen(QColor('#c62f3b' if label == 'N' else '#163645'))
            painter.drawText(QRectF(point.x() - 7, point.y() - 7, 14, 14), Qt.AlignmentFlag.AlignCenter, label)
        needle = math.radians(offset - 90)
        tip = centre + QPointF(math.cos(needle) * (radius - 16), math.sin(needle) * (radius - 16))
        painter.setPen(QPen(QColor('#c62f3b'), 2))
        painter.drawLine(centre, tip)
        painter.setFont(QFont('Segoe UI', 7))
        painter.setPen(QColor('#163645'))
        painter.drawText(QRectF(centre.x() - radius, centre.y() + radius + 1, radius * 2, 12),
                         Qt.AlignmentFlag.AlignCenter, 'MAG' if self.display.get('north_reference') == 'magnetic' else 'TRUE')
        painter.restore()

    def _banner(self, painter: QPainter, text: str, y: float) -> None:
        width = self.width() - self.banner_left - 10
        if width < 300:
            return
        box = QRectF(self.banner_left, y, width, 44 if width < 700 else 30)
        painter.fillRect(box, QColor(255, 255, 255, 225))
        painter.drawText(box.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)

    def _scale_bar_spec(self) -> tuple[float, str] | None:
        latitude = self._centre_latitude()
        metres_per_pixel = 40075016.686 * math.cos(math.radians(latitude)) / self.world_size
        desired_m = 110 * metres_per_pixel
        if desired_m <= 0:
            return None
        if self.display.get('units') == 'metric':
            magnitude = 10 ** math.floor(math.log10(desired_m))
            distance = next((n * magnitude for n in (5, 2, 1) if n * magnitude <= desired_m), magnitude / 2)
            width = distance / metres_per_pixel
            label = f'{distance / 1000:g} km' if distance >= 1000 else f'{distance:g} m'
            return width, label
        desired_nm = desired_m / 1852.0
        magnitude = 10 ** math.floor(math.log10(desired_nm))
        distance_nm = next((n * magnitude for n in (5, 2, 1) if n * magnitude <= desired_nm), magnitude / 2)
        width = (distance_nm * 1852.0) / metres_per_pixel
        label = f'{distance_nm:g} NM'
        return width, label

    def _draw_scale(self, painter: QPainter) -> None:
        spec = self._scale_bar_spec()
        if spec is None:
            return
        width, label = spec
        attribution = getattr(self.parent(), 'attribution', None)
        credit_height = attribution.height() if attribution is not None and attribution.parent() is self else 0
        y = self.height() - self.bottom_reserved - credit_height - 13
        x = self.width() - width - 22
        painter.fillRect(QRectF(x - 6, y - 24, max(90, width + 12), 30), QColor(255, 255, 255, 220))
        painter.setPen(QPen(QColor('#203f4b'), 2))
        painter.drawLine(QPointF(x, y), QPointF(x + width, y))
        painter.drawLine(QPointF(x, y - 5), QPointF(x, y))
        painter.drawLine(QPointF(x + width, y - 5), QPointF(x + width, y))
        painter.drawText(QRectF(x, y - 23, width + 10, 18), label)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        parent = self.parent()
        if parent is not None and hasattr(parent, '_position_overlays'):
            parent._position_overlays()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._hide_hover()
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            self._press = event.position()
            self._last_drag = event.position()
            self._dragged = False
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._press is not None and self._last_drag is not None:
            if (event.position() - self._press).manhattanLength() > 4:
                self._dragged = True
            if self._dragged:
                delta = event.position() - self._last_drag
                center = self.center - QPointF(delta.x(), delta.y() / self.ground_scale) / self.world_size
                self.center = QPointF(center.x() % 1, max(0, min(1, center.y())))
                self.update()
            self._last_drag = event.position()
            event.accept()
        else:
            hit = self._hit_aircraft(event.position())
            waypoint = self._hit_waypoint(event.position())
            previous_guide_hover = self._guide_hover_icao
            if ((self._hover_icao and hit != self._hover_icao) or
                    (self._hover_waypoint and waypoint != self._hover_waypoint)):
                self._hide_hover(update=False)
            self._hover_point = event.position()
            self._guide_hover_icao = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit or waypoint else Qt.CursorShape.OpenHandCursor)
            if (previous_guide_hover != hit and self.display.get('aviation_waypoints', False)
                    and self.waypoint_catalog is not None):
                self.update()
            super().mouseMoveEvent(event)

    def _hit_aircraft(self, position: QPointF) -> str:
        for icao, point, box in reversed(self._markers):
            delta = position - point
            if delta.x() ** 2 + delta.y() ** 2 <= self._marker_radii.get(icao, 20) ** 2 or box.contains(position):
                return icao
        return ''

    def _hide_tooltip(self) -> None:
        if self._hover_icao or self._hover_waypoint:
            QToolTip.hideText()
        self._hover_icao = ''
        self._hover_waypoint = None

    def _hide_hover(self, update: bool = True) -> None:
        guide_changed = bool(self._guide_hover_icao)
        self._hide_tooltip()
        self._hover_point = None
        self._guide_hover_icao = ''
        if update and guide_changed:
            self.update()

    def _refresh_hover(self) -> None:
        if self._press is not None or self._hover_point is None:
            self._hide_tooltip()
            return
        icao = self._hit_aircraft(self._hover_point)
        row = next((r for r in self.rows if r.get('icao') == icao), None) if self.display.get('aircraft_hover',True) else None
        if row is None and icao.startswith('FLARM:'):
            track = next((r for r in self.flarm_tracks if 'FLARM:' + str(r.get('id') or '') == icao), None)
            if track:
                self._hover_icao = icao
                self._hover_waypoint = None
                label = html.escape(str(track.get('callsign') or track.get('registration') or 'Nearby aircraft'))
                QToolTip.showText(self.mapToGlobal(self._hover_point.toPoint()),
                                  f'<b>FLARM · {label}</b><br>Local receiver · {track["latitude"]:.5f}, {track["longitude"]:.5f}', self)
                return
        waypoint = self._hit_waypoint(self._hover_point) if not icao else None
        if row is None and waypoint and self.waypoint_catalog:
            self._hover_icao = ''
            self._hover_waypoint = waypoint
            catalog = self.waypoint_catalog
            text = (f'<b>{html.escape(waypoint.ident)}</b> · Aviation waypoint<br>'
                    f'{waypoint.latitude:.6f}, {waypoint.longitude:.6f}<br>'
                    f'{html.escape(catalog.caption)}<br>Source: {html.escape(catalog.source)}<br>'
                    'Reference only · not for navigation')
            QToolTip.showText(self.mapToGlobal(self._hover_point.toPoint()),text,self)
            return
        if row is None or (self._hover_icao and self._hover_icao != icao):
            self._hide_tooltip()
            return
        self._hover_icao = icao
        self._hover_waypoint = None
        alert = self.conflicts.get(icao) if self.display.get('conflict_enabled', True) else None
        flow = classify_live_flow(row, self.airports)
        hover_row = {**row, '_flow': flow} if flow else row
        QToolTip.showText(self.mapToGlobal(self._hover_point.toPoint()),
                         aircraft_hover_html(hover_row, self.display, self.station, alert), self)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            self._hover_point = QPointF(event.pos())
            self._refresh_hover()
            event.accept()
            return True
        return super().event(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hide_hover()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._press is not None:
            if not self._dragged:
                icao = self._hit_aircraft(event.position())
                if icao:
                    self.aircraftSelected.emit(icao)
                else:
                    for identity, point in reversed(self._ship_markers):
                        if (event.position() - point).manhattanLength() <= 18:
                            self.vesselSelected.emit(identity)
                            break
            self._press = self._last_drag = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            # The first click already selected any aircraft. Do not reuse its
            # drag or marker coordinates for the release after the zoom.
            self._press = self._last_drag = None
            self._dragged = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.zoom_at(1, event.position())
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        self.zoom_at(1 if event.angleDelta().y() > 0 else -1, event.position())
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_at(1)
        elif key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
            self.zoom_at(-1)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            x = 80 if key == Qt.Key.Key_Right else -80 if key == Qt.Key.Key_Left else 0
            y = 80 if key == Qt.Key.Key_Down else -80 if key == Qt.Key.Key_Up else 0
            center = self.center + QPointF(x, y / self.ground_scale) / self.world_size
            self.center = QPointF(center.x() % 1, max(0, min(1, center.y())))
            self.update()
        elif key == Qt.Key.Key_Home and callable(home := getattr(self.parent(), 'center_home', None)):
            home()
        elif key == Qt.Key.Key_0 and callable(fit := getattr(self.parent(), 'fit_aircraft', None)):
            fit()
        else:
            return super().keyPressEvent(event)
        event.accept()


class NativeMap(QWidget):
    """Worldwide native tile map; received positions are independent of tile access."""
    aircraftSelected = Signal(str)
    waypointsToggled = Signal(bool)
    airportPathsToggled = Signal(bool)
    weatherToggled = Signal(bool)
    aircraftListToggled = Signal(bool)
    aircraftKeyRequested = Signal()

    def __init__(self, parent: QWidget | None = None, cache_dir: str | Path | None = None) -> None:
        super().__init__(parent)
        self._centered = False
        self.air_view = 'atc'
        self._station: tuple[float, float] | None = None
        self._overlays: list[tuple[QWidget, str]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.canvas = _MapCanvas(self, cache_dir)
        layout.addWidget(self.canvas, 1)
        # Overlays drawn over the map, Flightradar24-style: the map keeps the space.
        self.summary = QLabel('Local airspace · waiting for aircraft positions', self.canvas)
        self.summary.setObjectName('mapChip')
        self.summary.setWordWrap(False)
        self._air_tooltip = 'Drag to pan · double-click or wheel to zoom · select an aircraft for details'
        self.summary.setToolTip(self._air_tooltip)
        self.view_switch = QWidget(self.canvas)
        self.view_switch.setObjectName('airspaceView')
        self.view_switch.setAccessibleName('Map display')
        self.view_switch.setStyleSheet('''
            QWidget#airspaceView { background: #0d1826; border: 1px solid #45647a; border-radius: 8px; }
            QPushButton { background: transparent; color: #e8edf4; border: 2px solid transparent;
                          border-radius: 5px; padding: 3px 5px; font-size: 10pt; font-weight: 600; }
            QPushButton:hover { background: #243e53; }
            QPushButton:checked { background: #79dbc8; color: #072023; }
            QPushButton:focus { border-color: #ffda78; }
            QPushButton:checked:focus { border-color: #13474d; }
        ''')
        switch_layout = QHBoxLayout(self.view_switch)
        switch_layout.setContentsMargins(4, 4, 4, 4)
        switch_layout.setSpacing(2)
        group = QButtonGroup(self.view_switch)
        self.map_button = QPushButton('Map 3D')
        self.radar_button = QPushButton('ATC Radar')
        self.marine_button = QPushButton('Marine Radar')
        self.view_buttons = {'atc': self.radar_button, 'marine': self.marine_button, 'map3d': self.map_button}
        for button, description in ((self.radar_button, AIR_DESCRIPTION),
                                    (self.marine_button, SEA_DESCRIPTION),
                                    (self.map_button, 'Tilted map with aircraft raised above their positions. '
                                                     'Height is illustrative, not terrain clearance.')):
            button.setCheckable(True)
            button.setMinimumHeight(44)
            button.setAccessibleName(button.text())
            button.setAccessibleDescription(description)
            button.setToolTip(description)
            group.addButton(button)
            switch_layout.addWidget(button)
        self.radar_button.setChecked(True)
        group.buttonToggled.connect(self._switch_view)
        controls = QWidget(self.canvas)
        controls.setObjectName('mapControls')
        self.zoom_in = QPushButton('+')
        self.zoom_out = QPushButton('−')
        self.home_button = QPushButton()
        self.home_button.setIcon(_map_button_icon('home'))
        self.fit_button = QPushButton()
        self.fit_button.setIcon(_map_button_icon('fit'))
        self.waypoint_button = QPushButton('WPT')
        self.waypoint_button.setCheckable(True)
        self.paths_button = QPushButton('PTH')
        self.paths_button.setCheckable(True)
        self.weather_button = QPushButton('WX')
        self.weather_button.setCheckable(True)
        self.list_button = QPushButton('LIST')
        self.list_button.setCheckable(True)
        self.ship_button = QPushButton('SHIPS')
        self.ship_button.setCheckable(True)
        self.key_button = QPushButton('KEY')
        self._control_buttons: list[QPushButton] = []
        for button, label in ((self.zoom_in, 'Zoom in (+)'), (self.zoom_out, 'Zoom out (−)'),
                              (self.home_button, 'Centre on antenna (Home)'), (self.fit_button, 'Fit visible traffic (0)'),
                              (self.waypoint_button, 'Show or hide aviation waypoints'),
                              (self.paths_button, 'Show or hide airport flight paths'),
                              (self.weather_button, 'Show or hide airport weather card'),
                              (self.list_button, 'Show or hide aircraft list'),
                              (self.ship_button, 'Show or hide ship list'),
                              (self.key_button, 'Open the aircraft and firefighting role key')):
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setParent(controls)
            if button in (self.waypoint_button, self.paths_button,
                          self.weather_button, self.list_button, self.ship_button, self.key_button):
                button.setStyleSheet('QPushButton { font-size: 9pt; font-weight: 700; } QPushButton:checked { background: #1d6f5f; border-color: #79dbc8; color: #ffffff; }')
            self._control_buttons.append(button)
        self._controls = controls
        self.attribution = QLabel('© <a style="color: #9fd1ff" href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>', self.canvas)
        self.attribution.setObjectName('mapChip')
        self.attribution.setTextFormat(Qt.TextFormat.RichText)
        self.attribution.setWordWrap(True)
        self.attribution.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.attribution.setOpenExternalLinks(True)
        self.zoom_out.clicked.connect(lambda: self.canvas.zoom_at(-1))
        self.zoom_in.clicked.connect(lambda: self.canvas.zoom_at(1))
        self.home_button.clicked.connect(self.center_home)
        self.fit_button.clicked.connect(self.fit_aircraft)
        self.waypoint_button.clicked.connect(lambda checked: self.waypointsToggled.emit(checked))
        self.paths_button.clicked.connect(lambda checked: self.airportPathsToggled.emit(checked))
        self.weather_button.clicked.connect(lambda checked: self.weatherToggled.emit(checked))
        self.list_button.clicked.connect(lambda checked: self.aircraftListToggled.emit(checked))
        self.key_button.clicked.connect(self.aircraftKeyRequested.emit)
        self.waypoint_info = QLabel(self.canvas)
        self.waypoint_info.setObjectName('mapChip')
        self.waypoint_info.setTextFormat(Qt.TextFormat.PlainText)
        self.waypoint_info.hide()
        self.canvas.aircraftSelected.connect(self.aircraftSelected.emit)
        self.home_button.setEnabled(False)
        self.fit_button.setEnabled(False)
        for widget in (self.summary, self._controls, self.attribution, self.view_switch):
            widget.show(); widget.raise_()

    def set_atc_radar(self, enabled: bool) -> None:
        self.set_view('atc' if enabled else 'map3d')

    def set_view(self, mode: str) -> None:
        self.view_buttons.get(mode, self.radar_button).setChecked(True)

    def _switch_view(self, button: QPushButton, checked: bool) -> None:
        if not checked:
            return
        self.canvas.view_mode = next(key for key, item in self.view_buttons.items() if item is button)
        if self.canvas.traffic_mode != 'sea':
            self.air_view = self.canvas.view_mode
        self._traffic_summary()
        self.canvas._markers.clear()
        self.canvas._ship_markers.clear()
        self.canvas._waypoint_markers.clear()
        self.canvas._hide_hover()
        if not self.canvas.radar_view:
            self.canvas._radar_tiles.clear()
        self.canvas.update()

    def add_overlay(self, widget: QWidget, anchor: str = 'left') -> None:
        """Attach a window-owned panel over the map ('left' list or 'bottom' status strip)."""
        widget.setParent(self.canvas)
        self._overlays.append((widget, anchor))
        if anchor == 'weather-bottom-right':
            widget.installEventFilter(self)
        widget.show(); widget.raise_()
        self._position_overlays()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest and isinstance(watched, QWidget) and not watched.isHidden():
            self._position_overlays()
        return super().eventFilter(watched, event)

    def refresh_overlays(self) -> None:
        self._position_overlays()

    def remove_overlay(self, widget: QWidget) -> None:
        """Release layout ownership before a panel moves to another window."""
        self._overlays = [(panel, anchor) for panel, anchor in self._overlays if panel is not widget]
        self._position_overlays()

    def _position_overlays(self) -> None:
        width, height = self.canvas.width(), self.canvas.height()
        if width <= 0 or height <= 0:
            return
        # Bottom drawer first: it reserves vertical space at the map bottom.
        bottom_reserved = 0
        for widget, anchor in self._overlays:
            if anchor == 'bottom-full':
                wanted = getattr(widget, '_overlay_height', 280)
                actual = max(40, min(wanted, max(40, height - 70)))
                widget.setFixedWidth(max(200, width - 20))
                widget.setFixedHeight(actual)
                widget.move(10, height - actual - 10)
                if not widget.isHidden():
                    bottom_reserved = actual + 10
            elif anchor == 'bottom' and not widget.isHidden():
                widget.setFixedWidth(max(200, width - 20))
                widget.adjustSize()
                widget.move(10, height - widget.height() - 8)
                bottom_reserved = max(bottom_reserved, widget.height() + 8)
            elif anchor == 'bottom-left':
                wanted = getattr(widget, '_overlay_height', 280)
                actual = max(40, min(wanted, max(40, height - 70)))
                widget.setFixedHeight(actual)
                widget.move(10, height - actual - 10)
                if not widget.isHidden():
                    bottom_reserved = max(bottom_reserved, actual + 10)
        self.canvas.bottom_reserved = bottom_reserved
        # Left panels next: a compact details popup, capped in height and
        # kept above the bottom drawer rather than running full-length.
        occupied_left = 0
        for widget, anchor in self._overlays:
            if anchor == 'left':
                widget.move(10, 10)
                widget.setFixedHeight(max(160, height - bottom_reserved - 20))
                if not widget.isHidden():
                    occupied_left = max(occupied_left, 10 + widget.width())
        for widget, anchor in self._overlays:
            if anchor == 'details-left':
                wanted = getattr(widget, '_overlay_height', 540)
                available = max(180, height - bottom_reserved - 24)
                widget.setFixedHeight(min(wanted, available))
                widget.move(10, 10)
                if not widget.isHidden():
                    occupied_left = max(occupied_left, 10 + widget.width())
        free_x = occupied_left + 10 if occupied_left else 10
        self.canvas.banner_left = free_x
        free_width = max(0, width - free_x - 120)  # leave room for the compass
        compact = width < 430
        if self.view_switch.property('layoutWidth') != width:
            self.view_switch.setProperty('layoutWidth', width)
            for button in self.view_buttons.values():
                button.setText(button.accessibleName())
                button.setStyleSheet('QPushButton { padding: 3px 2px; font-size: 9pt; min-width: 0; }' if compact else '')
            if sum(button.sizeHint().width() for button in self.view_buttons.values()) + 28 > width:
                for button in self.view_buttons.values():
                    button.setText(button.accessibleName().replace(' ', '\n'))
            layout = self.view_switch.layout()
            if layout:
                layout.activate()
        self.view_switch.adjustSize()
        self.view_switch.move(min(free_x, max(6, width - self.view_switch.width() - 92)), 8)
        chip_x = self.view_switch.x() + self.view_switch.width() + 8
        chip_width = width - chip_x - 120
        self.summary.setVisible(chip_width >= 320)
        if chip_width >= 320:
            self.summary.move(chip_x, 8 + (self.view_switch.height() - 28) // 2)
            self.summary.setFixedWidth(min(560, chip_width))
            self.summary.setFixedHeight(28)
        self.waypoint_info.setVisible(self.canvas.traffic_mode != 'sea' and free_width >= 240 and bool(self.canvas.display.get('aviation_waypoints', False)))
        top_cursor = self.view_switch.geometry().bottom() + 6
        self.waypoint_info.move(free_x, top_cursor)
        self.waypoint_info.setFixedWidth(min(560,max(240,free_width)))
        self.waypoint_info.setFixedHeight(26)
        self.waypoint_info.raise_()
        if not self.waypoint_info.isHidden():
            top_cursor += 32
        for widget, anchor in self._overlays:
            if anchor == 'paths-top' and not widget.isHidden():
                widget.setFixedWidth(max(240, min(780, free_width)))
                widget.adjustSize()
                widget.move(free_x, top_cursor)
                top_cursor += widget.height() + 6
        for widget, anchor in self._overlays:
            if anchor == 'top-message':
                widget.setFixedWidth(max(120, min(760, width - free_x - 20)))
                widget.adjustSize()
                widget.move(free_x + max(0, (free_width - widget.width()) // 2), top_cursor)
        self.canvas.banner_top = top_cursor
        usable_height = height - bottom_reserved
        footer = 42
        if self.attribution.parent() is self.canvas:
            self.attribution.setMaximumWidth(width - 16)
            self.attribution.adjustSize()
            footer = max(78, self.attribution.height() + 42)
        available = max(84, usable_height - 92 - footer)
        button_width, button_height, gap = (44, 44, 4) if available >= 186 else (36, 26, 2)
        controls = [button for button in self._control_buttons if self.canvas.traffic_mode != 'sea' or
                    button not in (self.waypoint_button, self.paths_button, self.list_button, self.key_button)]
        count = len(controls)
        columns = math.ceil(count / ((available + gap) // (button_height + gap)))
        rows = math.ceil(count / columns)
        self._controls.resize(columns * (button_width + gap) - gap, rows * (button_height + gap) - gap)
        for index, button in enumerate(controls):
            row, column = divmod(index, columns)
            button.setGeometry(column * (button_width + gap), row * (button_height + gap), button_width, button_height)
        controls_y = 92 + (available - self._controls.height()) // 2
        self._controls.move(width - self._controls.width() - 10, controls_y)
        controls_bottom = controls_y + self._controls.height()
        self.canvas.radar_obstacles = [(width - 114, 10, width - 42, 90),
                                       (width - 135, usable_height - footer, width, usable_height)]
        for widget in (self.view_switch, self.summary, self._controls, self.waypoint_info):
            if not widget.isHidden():
                self.canvas.radar_obstacles.append(_obstacle(widget, 3))
        for widget, anchor in self._overlays:
            if anchor == 'weather-bottom-right' and not widget.isHidden():
                widget.adjustSize()
                wy = max(4, usable_height - widget.height() - 10)
                if wy < controls_bottom + 8:
                    wx = max(10, width - self._controls.width() - widget.width() - 18)
                else:
                    wx = max(10, width - widget.width() - 12)
                widget.move(wx, wy)
                self.canvas.radar_obstacles.append(_obstacle(widget, 4))
        if self.attribution.parent() is self.canvas:
            self.attribution.move(width - self.attribution.width() - 8,
                                  height - bottom_reserved - self.attribution.height() - 6)
            self.canvas.radar_obstacles.append(_obstacle(self.attribution, 3))
            self.attribution.raise_()
        self.summary.raise_(); self._controls.raise_(); self.view_switch.raise_()
        for widget, _anchor in self._overlays:
            widget.raise_()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._position_overlays()

    def update_aircraft(self, rows: Sequence[MapRow] | None, config: MapRow | None, selected: str = '',
                        conflicts: MapRow | None = None) -> None:
        rows = list(rows or [])
        self.canvas.rows = [row for row in rows if _position(row.get('latitude'), row.get('longitude'))]
        self.canvas.selected = selected or ''
        self.canvas.conflicts = (conflicts or {}).get('alerts', {})
        config = config or {}
        station = ((config['latitude'], config['longitude'])
                   if _position(config.get('latitude'), config.get('longitude')) else None)
        if station != self._station:
            self._station = station
            if station is not None:
                self.canvas.set_center(*station, zoom=9)
                self._centered = True
        self.canvas.station = station
        if not self._centered and self.canvas.rows and self.canvas.traffic_mode != 'sea':
            first = self.canvas.rows[0]
            self.canvas.set_center(first['latitude'], first['longitude'], 9)
            self._centered = True
        count = len(self.canvas.rows)
        source = 'Recorded playback' if config.get('receiver') == 'iq-file' else 'Live positions'
        api_count = sum(1 for row in self.canvas.rows if row.get('source') == 'fr24-api' or row.get('fr24_position'))
        self.summary.setText(f'{source} · {count} positioned'
                             + (f' ({api_count} from Flightradar24)' if api_count else '')
                             + (f' · {len(rows) - count} without coordinates' if len(rows) != count else ''))
        if conflicts is not None:
            if not self.canvas.display.get('conflict_enabled', True):
                self.summary.setText(self.summary.text() + ' · Conflict estimates off')
            else:
                pairs = conflicts.get('pairs', 0)
                self.summary.setText(self.summary.text() + (f' · {pairs} estimated conflict pairs' if pairs else '')
                                     + f" · {conflicts.get('unassessed', 0)} unassessed")
        self._air_tooltip = ('Estimated conflicts compare all received aircraft, including traffic hidden by filters. '
                             'Fresh position, pressure altitude, speed, track, vertical rate and airborne status are required. '
                             'Unassessed includes ground, missing and stale data. This display is not TCAS or navigation guidance.')
        self.home_button.setEnabled(station is not None)
        self._air_summary = self.summary.text()
        self._traffic_summary()
        self.canvas.update()

    def set_flarm_tracks(self, tracks: Sequence[MapRow] | None, selected: str = '') -> None:
        now = time.time()
        self.canvas.flarm_tracks = [dict(track) for track in (tracks or [])
                                    if isinstance(track, dict)
                                    and _position(track.get('latitude'), track.get('longitude'))
                                    and isinstance(track.get('expires_at'), (int, float))
                                    and track['expires_at'] > now]
        if selected:
            self.canvas.selected = selected
        self._traffic_summary()
        self.canvas.update()

    def _traffic_summary(self) -> None:
        mode = self.canvas.traffic_mode
        parts = [] if mode == 'sea' else [getattr(self, '_air_summary', 'Waiting for aircraft')]
        if mode != 'air':
            parts.append(f'{len(self.canvas.ships)} AIS positions')
        if self.canvas.sea_radar:
            parts.insert(0, 'N UP · Map centre')
            self.summary.setToolTip(SEA_DESCRIPTION)
        elif mode == 'sea':
            self.summary.setToolTip('Select an AIS position for vessel details. For monitoring only, not navigation.')
        else:
            self.summary.setToolTip(self._air_tooltip)
        self.summary.setText(' · '.join(parts))
        self.fit_button.setEnabled(bool((mode != 'sea' and (self.canvas.rows or self.canvas.flarm_tracks)) or
                                        (mode != 'air' and self.canvas.ships)))

    def set_shipping(self, mode: str, tracks: list[MapRow]) -> None:
        if self.canvas.traffic_mode != mode:
            was_sea = self.canvas.traffic_mode == 'sea'
            self.canvas.traffic_mode = mode
            self.canvas._hide_hover()
            self.canvas._markers.clear()
            self.canvas._waypoint_markers.clear()
            sea = mode == 'sea'
            if was_sea != sea:
                self.canvas.setAccessibleName(('Map of AIS positions.' if sea else 'Map of received aircraft and vessels.')
                                              + ' Arrow keys pan; plus and minus zoom; Home centres antenna; 0 fits traffic.')
                for button in (self.waypoint_button, self.paths_button, self.list_button, self.key_button):
                    button.setVisible(not sea)
                self.set_view('marine' if sea else self.air_view)
                self._position_overlays()
        self.canvas.ships = [row for row in tracks if mode != 'air' and row.get('position_current')
                             and _position(row.get('latitude'), row.get('longitude'))]
        self.canvas._ship_markers.clear()
        if not any(row['mmsi'] == self.canvas.selected_ship for row in self.canvas.ships):
            self.canvas.selected_ship = ''
        if self.canvas.ships and not self._centered:
            first = self.canvas.ships[0]
            self.canvas.set_center(first['latitude'], first['longitude'], 9)
            self._centered = True
        self._traffic_summary()
        self._update_attribution()
        self.canvas.update()

    def _update_attribution(self) -> None:
        base = '© <a style="color: #9fd1ff" href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>'
        if any(row.get('data_source') == 'AISHub' for row in self.canvas.ships):
            base += '<br><a style="color: #9fd1ff" href="https://www.aishub.net/">Data: AISHub contributors</a>'
        if base != self.attribution.text():
            self.attribution.setText(base)
            if self.attribution.parent() is self.canvas:
                self._position_overlays()

    def set_display(self, display: MapRow | None) -> None:
        before = self.canvas.display.get('aviation_waypoints',False)
        self.canvas.display = {**DISPLAY_DEFAULT, **(display or {}), 'map_style': 'road'}
        enabled = bool(self.canvas.display.get('aviation_waypoints', False))
        self._update_attribution()
        self.waypoint_button.setChecked(enabled)
        self.paths_button.setChecked(bool(self.canvas.display.get('airport_paths', False)))
        self.weather_button.setChecked(bool(self.canvas.display['weather_card']))
        if before and not enabled:
            self.canvas._waypoint_markers = []
            self.canvas._hide_hover()
        self._position_overlays()
        self.canvas.update()

    def set_airports(self, airports: Sequence[MapRow] | None) -> None:
        self.canvas.airports = list(airports or [])
        self.canvas.update()

    def set_airport_path_layers(self, layers: dict[str, MapRow] | None) -> None:
        self.canvas.airport_path_layers = dict(layers or {})
        self.canvas.update()

    def set_waypoint_catalog(self, catalog: WaypointCatalog) -> None:
        self.canvas._hide_hover()
        self.canvas.waypoint_catalog = catalog
        self.canvas._waypoint_markers = []
        self.waypoint_info.setText('WPT · '+catalog.caption+' · zoom in for labels')
        self.waypoint_info.setToolTip(f'{catalog.title} · {len(catalog.points):,} points\nSource: {catalog.source}\nReference only; not for navigation.')
        self.waypoint_button.setToolTip('Show or hide aviation waypoints\n'+catalog.caption+'\nSettings → Aviation waypoint data to change source')
        self.canvas.update()

    def center_home(self) -> None:
        if self._station is not None:
            self.canvas.set_center(*self._station, zoom=9)

    def visible_bounds(self) -> tuple[float, float, float, float]:
        """Return (north, south, west, east) decimal degrees for the uncovered map viewport."""
        canvas = self.canvas
        world = max(256.0, float(canvas.world_size))
        width = max(120.0, float(canvas.width()))
        height = max(120.0, float(canvas.height()))
        usable_bottom = max(60.0, height - float(canvas.bottom_reserved))
        vertical_world = world * canvas.ground_scale
        y_top = max(0.0, min(1.0, canvas.center.y() - (height / 2.0) / vertical_world))
        y_bot = max(0.0, min(1.0, canvas.center.y() + (usable_bottom - height / 2.0) / vertical_world))
        north = round(math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y_top)))), 3)
        south = round(math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y_bot)))), 3)
        north = max(-89.9, min(90.0, north))
        south = max(-90.0, min(north - 0.01, south))
        dx = (width / 2.0) / world
        if 2.0 * dx >= 0.995:
            west, east = -180.0, 180.0
        else:
            center_lon = ((canvas.center.x() % 1.0) * 360.0) - 180.0
            half_lon = dx * 360.0
            west = max(-180.0, round(center_lon - half_lon, 3))
            east = min(180.0, round(center_lon + half_lon, 3))
            if east <= west:
                west = max(-180.0, min(179.9, west))
                east = min(180.0, round(west + 0.01, 3))
        return north, south, west, east

    def focus_aircraft(self, icao: str) -> None:
        if self.canvas.traffic_mode == 'sea':
            return
        for row in self.canvas.rows:
            if row.get('icao') == icao:
                self.canvas.set_center(row['latitude'], row['longitude'])
                break
        else:
            track = next((item for item in self.canvas.flarm_tracks
                          if 'FLARM:' + str(item.get('id') or '') == icao), None)
            if track:
                self.canvas.set_center(track['latitude'], track['longitude'])

    def fit_aircraft(self) -> None:
        rows = [] if self.canvas.traffic_mode == 'sea' else self.canvas.rows + self.canvas.flarm_tracks
        rows = rows + self.canvas.ships
        if not rows:
            return
        xs = sorted(_project(row['latitude'], row['longitude'])[0] % 1 for row in rows)
        gaps = [(xs[(i + 1) % len(xs)] + (1 if i == len(xs) - 1 else 0) - x, i)
                for i, x in enumerate(xs)]
        _, index = max(gaps)
        start = xs[(index + 1) % len(xs)]
        points = []
        for row in rows:
            x, y = _project(row['latitude'], row['longitude'])
            x %= 1
            if x < start:
                x += 1
            points.append((x, y))
        left, right = min(x for x, _ in points), max(x for x, _ in points)
        top, bottom = min(y for _, y in points), max(y for _, y in points)
        width, height = max(40, self.canvas.width() - 110), float(max(40, self.canvas.height() - 110))
        if not self.canvas.radar_view:
            height = max(40, height - 130) / self.canvas.ground_scale
        scale = min(width / max(right - left, 1e-9), height / max(bottom - top, 1e-9))
        max_zoom = 9 if len(rows) == 1 else 11
        self.canvas.zoom = max(0, min(max_zoom, math.floor(math.log2(scale / TILE_SIZE))))
        self.canvas.center = QPointF(((left + right) / 2) % 1, (top + bottom) / 2)
        self.canvas.update()


class _RadarCanvas(QWidget):
    aircraftSelected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(240, 240)
        self.setAccessibleName('Offline range radar showing received aircraft positions')
        self.rows: list[MapRow] = []
        self.station: Coordinates | None = None
        self.selected, self.range_nm = '', 200.0
        self._markers: list[tuple[str, QPointF]] = []
        self._marker_radii: dict[str, float] = {}

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor('#102b3b'))
        center = QPointF(self.width() / 2, self.height() / 2)
        radius = max(10, min(self.width(), self.height()) / 2 - 30)
        painter.setFont(QFont('Segoe UI', 9))
        for ring in range(1, 5):
            r = radius * ring / 4
            painter.setPen(QPen(QColor('#315466'), 1))
            painter.drawEllipse(center, r, r)
            painter.setPen(QColor('#92b4c7'))
            painter.drawText(QPointF(center.x() + 5, center.y() - r + 14), f'{self.range_nm * ring / 4:g}')
        painter.setPen(QPen(QColor('#315466'), 1))
        for index in range(8):
            angle = index * math.pi / 4
            painter.drawLine(center, center + QPointF(math.sin(angle) * radius, -math.cos(angle) * radius))
        painter.setPen(QColor('#92b4c7'))
        for text, x, y in (('N', 0, -radius - 10), ('E', radius + 12, 4), ('S', 0, radius + 20), ('W', -radius - 20, 4)):
            painter.drawText(center + QPointF(x - 3, y), text)
        self._markers = []
        self._marker_radii = {}
        station = self.station
        if station is not None:
            def point(latitude: float, longitude: float) -> tuple[QPointF, float]:
                distance, bearing = _distance_bearing(station, (latitude, longitude))
                return center + QPointF(math.sin(bearing), -math.cos(bearing)) * (distance / self.range_nm * radius), distance
            clip = QPainterPath()
            clip.addEllipse(center, radius, radius)
            painter.setClipPath(clip)
            for row in sorted(self.rows, key=lambda row: row.get('icao') == self.selected):
                position, distance = point(row['latitude'], row['longitude'])
                if distance > self.range_nm:
                    continue
                chosen = row.get('icao') == self.selected
                flow = classify_live_flow(row)
                role = firefighting_role(row)
                role_spec = FIREFIGHTING_ROLES.get(role or '')
                trail = [point(item[0], item[1])[0] for item in row.get('trail', [])
                         if isinstance(item, (list, tuple)) and len(item) >= 2 and _position(item[0], item[1])]
                if len(trail) > 1:
                    alert = row.get('conflict', '')
                    tc = QColor('#ff2d3f' if is_emergency(row) or alert == 'red' else
                                '#ffdf00' if alert == 'yellow' else
                                '#f3ba51' if chosen else
                                role_spec['fill'] if role_spec else
                                '#22c55e' if flow == 'arrival' else
                                '#3b82f6' if flow == 'departure' else '#317967')
                    tpen = QPen(tc, 3 if is_emergency(row) or alert else 2.2 if chosen else 1.5,
                                Qt.PenStyle.CustomDashLine, Qt.PenCapStyle.RoundCap)
                    tpen.setDashPattern([1.2, 2.4])
                    painter.setPen(tpen)
                    painter.drawPolyline(QPolygonF(trail))
                category_symbol = aircraft_symbol(row)
                symbol = (role_spec['symbol'] if category_symbol == 'unknown' and role_spec
                          else category_symbol)
                self._marker_radii[str(row.get('icao', ''))] = symbol_radius(symbol)
                _plane(painter, position, row.get('track'), chosen, is_emergency(row),
                       conflict=row.get('conflict', ''), symbol=symbol, flow=flow,
                       firefighting_role=role if role_spec else None)
                painter.setPen(QColor('#ffe0a1' if chosen else '#c8e3df'))
                label = str(row.get('callsign') or row.get('icao') or '')
                if role_spec:
                    label += ' · ' + role_spec['tag']
                painter.drawText(position + QPointF(15, 4), label)
                self._markers.append((str(row.get('icao', '')), position))
            painter.setClipping(False)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#bfdae4'))
            painter.drawEllipse(center, 3, 3)
        else:
            painter.setPen(QColor('#bfdae4'))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Set your antenna location\nor wait for an aircraft position')
        painter.end()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            for icao, point in reversed(self._markers):
                delta = event.position() - point
                if delta.x() ** 2 + delta.y() ** 2 <= self._marker_radii.get(icao, 20) ** 2:
                    self.aircraftSelected.emit(icao)
                    return
        super().mouseReleaseEvent(event)


class RangeRadar(QWidget):
    aircraftSelected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self.caption = QLabel('Range radar · offline')
        self.caption.setWordWrap(True)
        header.addWidget(self.caption, 1)
        self.range_control = QComboBox()
        self.range_control.setAccessibleName('Radar range in nautical miles')
        for value in (50, 100, 200, 300):
            self.range_control.addItem(f'{value} NM', value)
        self.range_control.setCurrentIndex(2)
        header.addWidget(self.range_control)
        layout.addLayout(header)
        self.canvas = _RadarCanvas(self)
        layout.addWidget(self.canvas, 1)
        self.range_control.currentIndexChanged.connect(lambda: self.set_range(self.range_control.currentData()))
        self.canvas.aircraftSelected.connect(self.aircraftSelected.emit)

    def set_range(self, nm: float) -> None:
        if _number(nm) and nm > 0:
            self.canvas.range_nm = float(nm)
            index = next((i for i in range(self.range_control.count())
                          if self.range_control.itemData(i) == nm), -1)
            was_blocked = self.range_control.blockSignals(True)
            if index < 0:
                self.range_control.addItem(f'{nm:g} NM', nm)
                index = self.range_control.count() - 1
            self.range_control.setCurrentIndex(index)
            self.range_control.blockSignals(was_blocked)
            self.canvas.update()

    def update_aircraft(self, rows: Sequence[MapRow] | None, config: MapRow | None, selected: str = '') -> None:
        self.canvas.rows = [row for row in rows or [] if _position(row.get('latitude'), row.get('longitude'))]
        config = config or {}
        antenna = _position(config.get('latitude'), config.get('longitude'))
        self.canvas.station = ((config['latitude'], config['longitude']) if antenna else
                               (self.canvas.rows[0]['latitude'], self.canvas.rows[0]['longitude']) if self.canvas.rows else None)
        self.canvas.selected = selected or ''
        if self.canvas.station is not None:
            lat, lon = self.canvas.station
            self.caption.setText(f'Range radar · {lat:.4f}°, {lon:.4f}° · {"antenna" if antenna else "first aircraft"}')
        else:
            self.caption.setText('Range radar · offline')
        self.canvas.update()
