"""Shared OmniRadar application identity for Qt and Windows packaging."""
from __future__ import annotations

import struct
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QImageWriter, QPainter, QPainterPath, QPen, QPixmap


def _render(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    scale = size / 64
    painter.scale(scale, scale)
    painter.setBrush(QColor('#081928'))
    painter.drawRoundedRect(0, 0, 64, 64, 14, 14)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor('#70efd1'), 4))
    painter.drawEllipse(QPointF(32, 32), 25, 25)
    if size >= 32:
        painter.setPen(QPen(QColor('#337691'), 2))
        painter.drawEllipse(QPointF(32, 32), 15, 15)
    painter.setPen(QPen(QColor('#70efd1'), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(32, 32, 49, 15)
    wave = QPainterPath(QPointF(11, 43))
    wave.cubicTo(26, 31, 37, 54, 53, 41)
    painter.setPen(QPen(QColor('#72caff'), 4))
    painter.drawPath(wave)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor('#ffda78'))
    painter.drawEllipse(QPointF(32, 32), 5, 5)
    painter.setBrush(QColor('#ffffff'))
    painter.drawEllipse(QPointF(18, 22), 3, 3)
    painter.end()
    return image


def create_app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(QPixmap.fromImage(_render(size)))
    return icon


def write_windows_icon(path: str | Path) -> None:
    images = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        image = _render(size)
        payload = QByteArray()
        buffer = QBuffer(payload)
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        if not QImageWriter(buffer, b'png').write(image):
            raise RuntimeError('Could not encode the OmniRadar application icon.')
        images.append((size, payload.data()))
    offset = 6 + 16 * len(images)
    entries = []
    payloads = []
    for size, data in images:
        entries.append(struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(data), offset))
        payloads.append(data)
        offset += len(data)
    with open(path, 'wb') as stream:
        stream.write(struct.pack('<HHH', 0, 1, len(images)))
        stream.writelines(entries)
        stream.writelines(payloads)
