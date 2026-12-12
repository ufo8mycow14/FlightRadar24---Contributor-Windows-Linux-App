"""The live table keeps its saved visual order, widths and hidden fields."""
from pathlib import Path
import os
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import (
        QApplication, QDialogButtonBox, QListWidget, QPushButton, QTableWidget,
    )
except ImportError as exc:
    raise unittest.SkipTest('Native columns require PySide6') from exc
from frw.native_aircraft_columns import install_aircraft_columns


class AircraftColumnsTest(unittest.TestCase):
    def test_missing_header_uses_column_key(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            settings = QSettings(str(Path(temp) / 'ui.ini'), QSettings.Format.IniFormat)
            table = QTableWidget(0, 1)
            chooser = install_aircraft_columns(table, ['aircraft_type'], settings)
            chooser.click()
            dialog = app.activeModalWidget()
            self.assertEqual(dialog.findChild(QListWidget).item(0).text(), 'Aircraft Type')
            dialog.reject()
            table.close()

    def test_new_defaults_fit_sortable_headings_and_saved_widths_are_kept(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            settings = QSettings(str(Path(temp) / 'ui.ini'), QSettings.Format.IniFormat)
            keys = ['type', 'bearing']

            def make_table():
                table = QTableWidget(0, 2)
                table.setHorizontalHeaderLabels(['Aircraft type', 'Bearing °T'])
                table.horizontalHeader().setSortIndicatorShown(True)
                install_aircraft_columns(table, keys, settings)
                return table

            table = make_table()
            header = table.horizontalHeader()
            for logical in range(header.count()):
                self.assertGreaterEqual(
                    table.columnWidth(logical),
                    header.sectionSizeFromContents(logical).width(),
                )
            table.setColumnWidth(0, 137)
            app.processEvents()
            restored = make_table()
            self.assertEqual(restored.columnWidth(0), 137)
            table.close()
            restored.close()

    def test_choose_move_resize_and_reopen(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            settings = QSettings(str(Path(temp) / 'ui.ini'), QSettings.Format.IniFormat)
            def make_table():
                keys = ['icao', 'callsign', 'altitude']
                table = QTableWidget(1, len(keys))
                table.setHorizontalHeaderLabels(keys)
                chooser = install_aircraft_columns(table, keys, settings)
                return table, chooser

            table, chooser = make_table()
            chooser.click()
            dialog = app.activeModalWidget()
            dialog.findChild(QListWidget).item(0).setCheckState(Qt.CheckState.Unchecked)
            dialog.reject()
            self.assertFalse(table.isColumnHidden(0))
            chooser.click()
            dialog = app.activeModalWidget()
            columns = dialog.findChild(QListWidget)
            columns.item(0).setCheckState(Qt.CheckState.Unchecked)
            columns.setCurrentRow(2)
            up = next(button for button in dialog.findChildren(QPushButton) if button.text() == 'Move up')
            up.click()
            up.click()
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
            table.setColumnWidth(2, 170)
            app.processEvents()
            self.assertEqual(table.horizontalHeader().logicalIndex(0), 2)
            self.assertTrue(table.isColumnHidden(0))
            restored, _ = make_table()
            self.assertTrue(restored.isColumnHidden(0))
            self.assertEqual(restored.horizontalHeader().logicalIndex(0), 2)
            self.assertEqual(restored.columnWidth(2), 170)
            table.close()
            restored.close()
