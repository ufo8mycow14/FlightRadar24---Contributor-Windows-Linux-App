"""Small helpers for the native desktop's persistent dock workspace."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDockWidget, QMainWindow, QWidget


class WorkspaceDock(QDockWidget):
    """Floatable dock with predictable keyboard controls in its own window."""
    fullscreenChanged = Signal(bool)
    dockRequested = Signal()

    def __init__(self, title: str, parent: QMainWindow):
        super().__init__(title, parent)

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        elif self.isFloating():
            self.showFullScreen()
        self.fullscreenChanged.emit(self.isFullScreen())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.showNormal()
            self.fullscreenChanged.emit(False)
            event.accept()
            return
        if event.key() == Qt.Key.Key_F11:
            self.toggle_fullscreen()
            event.accept()
            return
        super().keyPressEvent(event)


def add_workspace_dock(
    window: QMainWindow,
    title: str,
    name: str,
    content: QWidget,
    area: Qt.DockWidgetArea,
    *,
    minimum_width: int = 240,
) -> WorkspaceDock:
    """Put a named, movable, closable panel in a Qt workspace."""
    dock = WorkspaceDock(title, window)
    dock.setObjectName(name)
    dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
    dock.setFeatures(
        QDockWidget.DockWidgetFeature.DockWidgetClosable
        | QDockWidget.DockWidgetFeature.DockWidgetMovable
        | QDockWidget.DockWidgetFeature.DockWidgetFloatable
    )
    dock.setMinimumWidth(minimum_width)
    dock.setWidget(content)
    window.addDockWidget(area, dock)
    return dock
