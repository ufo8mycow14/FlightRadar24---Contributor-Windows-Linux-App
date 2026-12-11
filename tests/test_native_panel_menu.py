from pathlib import Path
import os
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication, QComboBox, QDockWidget, QMainWindow, QLabel
except ImportError as exc:
    raise unittest.SkipTest('Panel arrangement requires PySide6') from exc
from frw.native_panel_menu import install_panel_arrangement


class PanelMenuTest(unittest.TestCase):
    def test_arrange_without_dragging(self):
        app = QApplication.instance() or QApplication([])
        window = QMainWindow()
        a, b = QDockWidget('A', window), QDockWidget('B', window)
        for dock in (a, b):
            dock.setWidget(QLabel('Panel content'))
            window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        action = install_panel_arrangement(window.menuBar().addMenu('Panels'), window)
        window.show()
        def arrange(label):
            def select():
                dialog = app.activeModalWidget()
                panels, mode, target = dialog.findChildren(QComboBox)
                panels.setCurrentText('B')
                mode.setCurrentText(label)
                dialog.accept()
            QTimer.singleShot(0, select)
            action.trigger()
        arrange('Detach to monitor')
        self.assertTrue(b.isFloating())
        arrange('Dock at bottom')
        self.assertFalse(b.isFloating())
        self.assertEqual(window.dockWidgetArea(b), Qt.DockWidgetArea.BottomDockWidgetArea)
        arrange('Group as tabs with')
        self.assertIn(b, window.tabifiedDockWidgets(a))
        arrange('Hide panel')
        self.assertTrue(b.isHidden())
        arrange('Show in workspace')
        self.assertFalse(b.isHidden())
        window.close()
