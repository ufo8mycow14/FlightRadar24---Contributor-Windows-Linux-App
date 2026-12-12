"""North-up AIS display over the Mercator map, referenced to the viewport centre."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF


def ring_scale(width: int, height: int, latitude: float, world_size: float) -> tuple[int, float, float]:
    limit = max(1.0, min(width * .5 - 44, height * .5 - 78))
    count = 4 if limit >= 170 else 3
    nm_per_pixel = 40075016.686 * math.cos(math.radians(latitude)) / (1852 * world_size)
    target = limit * nm_per_pixel / count
    decade = 10.0 ** math.floor(math.log10(target))
    step = max(value for value in (1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 8) if value <= target / decade) * decade
    return count, step, step / nm_per_pixel


def polar(bearing: float, radius: float) -> QPointF:
    angle = math.radians(bearing)
    return QPointF(radius * math.sin(angle), -radius * math.cos(angle))


def draw_scope(painter: QPainter, latitude: float, world_size: float, rings: bool, cardinals: bool) -> None:
    viewport = painter.viewport()
    count, step, pitch = ring_scale(viewport.width(), viewport.height(), latitude, world_size)
    radius = count * pitch
    painter.save()
    painter.translate(viewport.width() / 2, viewport.height() / 2)
    painter.setPen(QPen(QColor(85, 238, 180, 175), 1.4))
    painter.setBrush(QColor(8, 93, 72, 36))
    painter.drawEllipse(QPointF(), radius, radius)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setFont(QFont('Consolas', 9, QFont.Weight.DemiBold))
    for bearing in range(0, 360, 5):
        major = bearing % 30 == 0
        if major:
            painter.setPen(QPen(QColor(104, 231, 191, 76), 1, Qt.PenStyle.DashLine))
            painter.drawLine(polar(bearing, 10), polar(bearing, radius - 9))
        painter.setPen(QPen(QColor('#b8ffe1' if major else '#55ae91'), 1.6 if major else 1))
        painter.drawLine(polar(bearing, radius), polar(bearing, radius - (9 if major else 5 if bearing % 10 == 0 else 3)))
        if major and (radius >= 120 or bearing % 90 == 0):
            cardinal = {0: 'N', 90: 'E', 180: 'S', 270: 'W'}.get(bearing) if cardinals else None
            label = cardinal or f'{bearing:03d}'
            point = polar(bearing, radius + 14)
            painter.drawText(QRectF(point.x() - 16, point.y() - 10, 32, 20), Qt.AlignmentFlag.AlignCenter, label)
    if rings:
        for index in range(1, count + 1):
            distance = pitch * index
            if index < count:
                painter.setPen(QPen(QColor(101, 237, 183, 115), 1))
                painter.drawEllipse(QPointF(), distance, distance)
            if index != count and (pitch < 42 or index == 1):
                continue
            label = f'{step * index:g} NM'
            width = painter.fontMetrics().horizontalAdvance(label) + 8
            point = polar(45, distance)
            box = QRectF(point.x() - width / 2, point.y() - 9, width, 18)
            painter.fillRect(box, QColor('#062421'))
            painter.setPen(QColor('#b8ffe1'))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
    painter.setPen(QPen(QColor('#b8ffe1'), 1.5))
    for bearing in range(0, 360, 90):
        painter.drawLine(polar(bearing, 3), polar(bearing, 10))
    painter.restore()


def draw_ais_symbol(painter: QPainter, colour: str, heading: float | None, course: float | None) -> None:
    painter.setPen(QPen(QColor(colour), 2))
    painter.setBrush(QColor('#062421'))
    if course is not None:
        painter.drawLine(polar(course, 11), polar(course, 29))
    if heading is None:
        painter.drawRect(QRectF(-6, -6, 12, 12))
    else:
        painter.rotate(heading)
        painter.drawPolygon(QPolygonF([QPointF(0, -12), QPointF(8, 9), QPointF(-8, 9)]))
    painter.setBrush(QColor(colour))
    painter.drawEllipse(QPointF(), 1.4, 1.4)
