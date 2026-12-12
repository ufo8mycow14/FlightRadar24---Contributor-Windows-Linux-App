"""Move existing information tabs into the native desktop workspace."""
from __future__ import annotations

import json
import re
from typing import Any

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDockWidget, QLabel, QPushButton, QTabWidget, QVBoxLayout,
    QWidget,
)


def _page_id(tabs: QTabWidget, index: int) -> str:
    page = tabs.widget(index)
    declared = page.objectName().strip() if page is not None else ""
    if declared:
        return declared
    title = re.sub(r"[^a-z0-9]+", "-", tabs.tabText(index).casefold()).strip("-")
    owner = tabs.objectName().strip() or "tabs"
    return f"{owner}.{title or index}"


class NativeWorkspacePages:
    """Let users move a tab into a saved QMainWindow dock and return it later."""

    def __init__(self, window, tabs: QTabWidget, settings, *, key="workspace/tab-pages"):
        self.window = window
        self.tabs = tabs
        self.settings = settings
        self.key = key
        self._entries: dict[str, dict[str, Any]] = {}
        self._by_page: dict[QWidget | None, dict[str, Any]] = {}
        self._syncing = False

        self.toggle_button = QPushButton("Detach panel")
        self.toggle_button.setAccessibleName("Detach this information panel into the workspace")
        self.toggle_button.setToolTip(
            "Move the selected information panel into the detachable workspace. "
            "Return it here from the panel's title bar."
        )
        self.toggle_button.clicked.connect(self.toggle_current)
        tabs.setCornerWidget(self.toggle_button, Qt.Corner.TopRightCorner)
        tabs.tabBar().setMovable(True)
        tabs.tabBar().tabMoved.connect(lambda *_: self._save_tab_order())
        tabs.currentChanged.connect(self._update_button)

        for index in range(tabs.count()):
            self._register(index)
        self._restore_tab_order()
        self._restore_detached()
        self._update_button()

    def _register(self, index: int):
        page = self.tabs.widget(index)
        page_id = _page_id(self.tabs, index)
        title = self.tabs.tabText(index)
        entry = {
            "id": page_id,
            "title": title,
            "page": page,
            "index": index,
            "dock": None,
            "placeholder": None,
        }
        self._entries[page_id] = entry
        self._by_page[page] = entry
        return entry

    def _restore_ids(self):
        raw = self.settings.value(self.key, "[]")
        try:
            ids = json.loads(raw) if isinstance(raw, str) else []
        except (TypeError, ValueError):
            return []
        return [item for item in ids if isinstance(item, str) and item in self._entries]

    def _restore_detached(self):
        for page_id in self._restore_ids():
            self.detach(page_id, persist=False)
        QTimer.singleShot(0, self._recover_missing_monitor_docks)

    def _restore_tab_order(self):
        key = self.key + "/order"
        raw = self.settings.value(key, "[]")
        try:
            ids = json.loads(raw) if isinstance(raw, str) else []
        except (TypeError, ValueError):
            return
        if not isinstance(ids, list):
            return
        order = [item for item in ids if item in self._entries]
        if len(order) != len(self._entries):
            return
        for target, page_id in enumerate(order):
            index = self.tabs.indexOf(self._entries[page_id]["page"])
            if index >= 0 and index != target:
                self.tabs.tabBar().moveTab(index, target)

    def _save_tab_order(self):
        ids = [
            self._by_page[self.tabs.widget(index)]["id"]
            for index in range(self.tabs.count())
            if self.tabs.widget(index) in self._by_page
        ]
        self.settings.setValue(self.key + "/order", json.dumps(ids))

    def _save_detached(self):
        ids = [page_id for page_id, entry in self._entries.items() if entry["dock"] is not None]
        self.settings.setValue(self.key, json.dumps(ids))

    def docks(self):
        """Return the page docks for the main window's existing Panels menu."""
        return [entry["dock"] for entry in self._entries.values()
                if entry["dock"] is not None]

    def dock_for(self, page_or_name):
        """Find a page dock by the original content widget or its tab title."""
        for entry in self._entries.values():
            if page_or_name is entry["page"] or page_or_name in (
                entry["id"], entry["title"], entry["page"].objectName()
            ):
                return entry["dock"]
        return None

    def current_page(self):
        """Return the active tab's original content, including a dock placeholder."""
        entry = self._by_page.get(self.tabs.currentWidget())
        return entry["page"] if entry is not None else self.tabs.currentWidget()

    def show_page(self, name: str, page: QWidget | None = None):
        """Select a named page, raising its dock when that page is detached."""
        for entry in self._entries.values():
            candidate = entry["page"]
            if candidate is page or candidate.objectName() == name or entry["title"] == name:
                if entry["dock"] is not None:
                    entry["dock"].show()
                    entry["dock"].raise_()
                    entry["dock"].activateWindow()
                else:
                    self.tabs.setCurrentWidget(candidate)
                return True
        return False

    @staticmethod
    def _restore_button(entry):
        placeholder = QWidget()
        layout = QVBoxLayout(placeholder)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint = QLabel(f"{entry['title']} is in your workspace.")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)
        button = QPushButton(f"Show {entry['title']} panel")
        button.setAccessibleName(f"Show {entry['title']} panel in the workspace")
        layout.addWidget(button, 0, Qt.AlignmentFlag.AlignCenter)
        button.clicked.connect(lambda _checked=False: (
            entry["dock"].show(), entry["dock"].raise_(), entry["dock"].activateWindow()
        ) if entry["dock"] is not None else None)
        entry["placeholder"] = placeholder
        return placeholder

    def toggle_current(self):
        page = self.tabs.currentWidget()
        entry = self._by_page.get(page)
        if entry is None:
            return
        if entry["dock"] is None:
            self.detach(entry["id"])
        else:
            self.dock_back(entry["id"])

    def detach(self, page_id: str, *, persist=True):
        entry = self._entries.get(page_id)
        if entry is None or entry["dock"] is not None:
            return False
        index = self.tabs.indexOf(entry["page"])
        if index < 0:
            return False
        entry["index"] = index
        title = self.tabs.tabText(index)
        placeholder = self._restore_button(entry)
        self.tabs.removeTab(index)
        self.tabs.insertTab(index, placeholder, title)
        self.tabs.setCurrentWidget(placeholder)
        dock = QDockWidget(title, self.window)
        dock.setObjectName("workspace.page." + re.sub(r"[^a-zA-Z0-9_-]+", "-", page_id))
        dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetClosable
            | QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
        )
        dock.setWidget(entry["page"])
        self.window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        entry["dock"] = dock
        dock.visibilityChanged.connect(lambda visible, item=entry: self._dock_changed(item, visible))
        self._by_page[placeholder] = entry
        dock.show()
        self._update_button()
        if persist:
            self._save_detached()
        return True

    def dock_back(self, page_id: str, *, persist=True):
        entry = self._entries.get(page_id)
        if entry is None or entry["dock"] is None:
            return False
        dock = entry["dock"]
        dock.blockSignals(True)
        page = dock.widget()
        index = min(entry["index"], self.tabs.count())
        self._by_page.pop(entry["placeholder"], None)
        self.tabs.removeTab(self.tabs.indexOf(entry["placeholder"]))
        self.tabs.insertTab(index, page, entry["title"])
        self.tabs.setCurrentWidget(page)
        entry["dock"] = None
        entry["placeholder"] = None
        dock.deleteLater()
        self._save_tab_order()
        self._update_button()
        if persist:
            self._save_detached()
        return True

    def _dock_changed(self, entry, visible):
        if visible and entry["dock"] is not None and entry["dock"].isFloating():
            self._move_to_primary_if_offscreen(entry["dock"])

    @staticmethod
    def _move_to_primary_if_offscreen(dock):
        screens = QGuiApplication.screens()
        if not screens:
            return
        geometry = dock.frameGeometry()
        if any(screen.availableGeometry().intersects(geometry) for screen in screens):
            return
        available = (QGuiApplication.primaryScreen() or screens[0]).availableGeometry()
        size = geometry.size().boundedTo(available.size())
        dock.resize(size)
        dock.move(available.center() - dock.rect().center())

    def _recover_missing_monitor_docks(self):
        for entry in self._entries.values():
            dock = entry["dock"]
            if dock is not None and dock.isFloating():
                self._move_to_primary_if_offscreen(dock)

    def _update_button(self, *_args):
        entry = self._by_page.get(self.tabs.currentWidget())
        docked = entry is not None and entry["dock"] is not None
        title = entry["title"] if entry else "this panel"
        self.toggle_button.setText("Return to tabs" if docked else "Detach panel")
        self.toggle_button.setAccessibleName(
            f"Return {title} to its tab" if docked else f"Detach {title} into the workspace"
        )
        self.toggle_button.setEnabled(entry is not None)

