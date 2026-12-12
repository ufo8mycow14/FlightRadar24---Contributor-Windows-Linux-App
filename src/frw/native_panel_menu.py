"""Keyboard alternative to dragging workspace docks and their title bars."""
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFormLayout, QLabel, QMainWindow, QMenu,
)


def install_panel_arrangement(menu: QMenu, window: QMainWindow) -> QAction:
    action = menu.addAction('Arrange panel…')

    def choose() -> None:
        docks = sorted(window.findChildren(QDockWidget, options=Qt.FindChildOption.FindDirectChildrenOnly),
                       key=lambda dock: dock.windowTitle().casefold())
        if not docks:
            return
        dialog = QDialog(window)
        dialog.setWindowTitle('Arrange panel')
        form = QFormLayout(dialog)
        panels, placement, target = QComboBox(), QComboBox(), QComboBox()
        for dock in docks:
            panels.addItem(dock.windowTitle().replace('&&', '&'), dock)
        placements = [
            ('Show in workspace', 'show'), ('Hide panel', 'hide'),
            ('Detach to monitor', 'float'), ('Group as tabs with', 'group'),
            ('Dock on left', Qt.DockWidgetArea.LeftDockWidgetArea),
            ('Dock on right', Qt.DockWidgetArea.RightDockWidgetArea),
            ('Dock at top', Qt.DockWidgetArea.TopDockWidgetArea),
            ('Dock at bottom', Qt.DockWidgetArea.BottomDockWidgetArea),
        ]
        for label, value in placements:
            placement.addItem(label, value)
        target_label = QLabel()
        target_label.setBuddy(target)
        form.addRow('&Panel', panels)
        form.addRow('&Placement', placement)
        form.addRow(target_label, target)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)

        def update_target() -> None:
            mode = placement.currentData()
            target.clear()
            if mode == 'float':
                target_label.setText('&Monitor')
                for index, screen in enumerate(QGuiApplication.screens(), 1):
                    target.addItem(f'{index} · {screen.name()}', screen)
                target.setCurrentIndex(max(0, target.findData(panels.currentData().screen())))
            elif mode == 'group':
                target_label.setText('&Group with')
                for other in docks:
                    if other is not panels.currentData():
                        target.addItem(other.windowTitle().replace('&&', '&'), other)
            needs_target = mode in ('float', 'group')
            target.setVisible(needs_target)
            target_label.setVisible(needs_target)
            buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not needs_target or target.count() > 0)

        panels.currentIndexChanged.connect(update_target)
        placement.currentIndexChanged.connect(update_target)
        update_target()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            dock, mode = panels.currentData(), placement.currentData()
            if mode == 'hide':
                dock.hide()
            else:
                if mode == 'float':
                    screen = target.currentData()
                    dock.setFloating(True)
                    dock.show()
                    dock.setScreen(screen)
                    area = screen.availableGeometry()
                    rect = QRect(dock.geometry())
                    rect.setSize(rect.size().boundedTo(area.size()))
                    rect.moveCenter(area.center())
                    dock.setGeometry(rect)
                elif mode == 'group':
                    other = target.currentData()
                    other.setFloating(False)
                    other.show()
                    dock.setFloating(False)
                    window.tabifyDockWidget(other, dock)
                elif mode != 'show':
                    dock.setFloating(False)
                    window.addDockWidget(Qt.DockWidgetArea(mode), dock)
                dock.show()
                dock.raise_()
        dialog.deleteLater()

    action.triggered.connect(choose)
    return action
