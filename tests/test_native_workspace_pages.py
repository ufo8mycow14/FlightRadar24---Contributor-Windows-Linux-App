"""Information tabs can move between their page tabs and the saved dock workspace."""
from pathlib import Path
import os
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "work/desktoplibs")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QTabWidget
except ImportError as exc:
    raise unittest.SkipTest("Workspace page docks require PySide6") from exc

from frw.native_workspace_pages import NativeWorkspacePages


class NativeWorkspacePagesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_workspace(self, settings):
        window = QMainWindow()
        window.setObjectName("test-workspace")
        tabs = QTabWidget(window)
        tabs.setObjectName("settings-pages")
        for name in ("Receiver", "Radio sources", "Logs"):
            page = QLabel(f"{name} content")
            page.setObjectName(name.casefold().replace(" ", "-"))
            tabs.addTab(page, name)
        window.setCentralWidget(tabs)
        manager = NativeWorkspacePages(window, tabs, settings, key="test/pages")
        return window, tabs, manager

    def test_detach_return_and_restart_preserve_page_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings = QSettings(
                str(Path(temporary) / "ui.ini"), QSettings.Format.IniFormat
            )
            window, tabs, manager = self.make_workspace(settings)
            page = tabs.widget(1)
            page_id = manager._by_page[page]["id"]

            self.assertTrue(manager.detach(page_id))
            self.assertIs(manager._entries[page_id]["dock"].widget(), page)
            self.assertEqual(tabs.tabText(1), "Radio sources")
            self.assertIn(
                "Radio sources is in your workspace",
                tabs.currentWidget().findChild(QLabel).text(),
            )
            self.assertIn(page_id, settings.value("test/pages"))
            window.close()

            window, tabs, manager = self.make_workspace(settings)
            self.assertIsNotNone(manager._entries[page_id]["dock"])
            restored_page = manager._entries[page_id]["dock"].widget()
            self.assertIs(restored_page, manager._entries[page_id]["page"])
            self.assertTrue(manager.dock_back(page_id))
            self.assertIs(tabs.widget(1), restored_page)
            window.close()

    def test_tab_order_survives_reopening_the_manager(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings = QSettings(
                str(Path(temporary) / "ui.ini"), QSettings.Format.IniFormat
            )
            window, tabs, _manager = self.make_workspace(settings)
            tabs.tabBar().moveTab(2, 0)
            self.app.processEvents()
            self.assertEqual(tabs.tabText(0), "Logs")
            window.close()

            window, tabs, _manager = self.make_workspace(settings)
            self.assertEqual(
                [tabs.tabText(i) for i in range(tabs.count())],
                ["Logs", "Receiver", "Radio sources"],
            )
            window.close()

    def test_toggle_uses_accessible_selected_panel_actions(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings = QSettings(
                str(Path(temporary) / "ui.ini"), QSettings.Format.IniFormat
            )
            window, tabs, manager = self.make_workspace(settings)
            tabs.setCurrentIndex(2)
            self.app.processEvents()
            self.assertEqual(manager.toggle_button.accessibleName(), "Detach Logs into the workspace")
            manager.toggle_button.click()
            self.assertEqual(manager.toggle_button.text(), "Return to tabs")
            self.assertEqual(manager.toggle_button.accessibleName(), "Return Logs to its tab")
            self.assertTrue(manager.show_page("logs"))
            self.assertIs(manager.current_page(), manager._entries[
                manager._by_page[tabs.currentWidget()]["id"]
            ]["page"])
            self.assertIsNotNone(manager.dock_for("Logs"))
            self.assertFalse(manager._entries[
                manager._by_page[tabs.currentWidget()]["id"]
            ]["dock"].isHidden())
            manager.toggle_button.click()
            self.assertIsInstance(tabs.currentWidget(), QLabel)
            self.assertEqual(tabs.currentWidget().text(), "Logs content")
            window.close()

    def test_navigation_can_raise_a_detached_page_by_application_name(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings = QSettings(
                str(Path(temporary) / "ui.ini"), QSettings.Format.IniFormat
            )
            window, tabs, manager = self.make_workspace(settings)
            page = tabs.widget(0)
            page_id = manager._by_page[page]["id"]
            manager.detach(page_id)
            self.assertTrue(manager.show_page("features", page))
            self.assertIs(manager.current_page(), page)
            self.assertIs(manager.dock_for(page), manager._entries[page_id]["dock"])
            window.close()


if __name__ == "__main__":
    unittest.main()
