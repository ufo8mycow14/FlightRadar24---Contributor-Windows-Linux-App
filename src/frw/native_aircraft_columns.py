"""Column order, widths and visibility for the live aircraft table."""
from __future__ import annotations

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QTableWidget, QVBoxLayout,
)


def install_aircraft_columns(table: QTableWidget, keys: list[str], settings: QSettings) -> QPushButton:
    header = table.horizontalHeader()
    header.setSectionsMovable(True)
    header.setFirstSectionMovable(True)
    # QHeaderView stores widths, visual indices and hidden sections by logical index.
    storage_key = 'airspace/table-columns/' + '-'.join(keys)
    for logical in range(header.count()):
        required_width = header.sectionSizeFromContents(logical).width()
        if required_width > table.columnWidth(logical):
            table.setColumnWidth(logical, required_width)
    default = header.saveState()
    saved = settings.value(storage_key)
    if saved:
        try:
            header.restoreState(saved)
        except (ValueError, TypeError):
            header.restoreState(default)
        if header.hiddenSectionCount() == header.count():
            header.restoreState(default)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)

    def save() -> None:
        settings.setValue(storage_key, header.saveState())

    # Resizing a column emits several signals for one drag.
    timer = QTimer(table)
    timer.setSingleShot(True)
    timer.setInterval(0)
    timer.timeout.connect(save)
    header.sectionMoved.connect(lambda *_: timer.start())
    header.sectionResized.connect(lambda *_: timer.start())

    button = QPushButton('Columns', table)
    button.setAccessibleName('Choose aircraft table columns')
    button.setToolTip('Show, hide or reorder aircraft columns')

    def choose() -> None:
        dialog = QDialog(button.window())
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle('Aircraft table columns')
        layout = QVBoxLayout(dialog)
        columns = QListWidget()
        columns.setAccessibleName('Columns in display order. Tick a column to show it.')
        layout.addWidget(columns)
        for visual in range(header.count()):
            logical = header.logicalIndex(visual)
            heading = table.horizontalHeaderItem(logical)
            title = heading.text() if heading is not None else keys[logical].replace('_', ' ').title()
            item = QListWidgetItem(title, columns)
            item.setData(Qt.ItemDataRole.UserRole, logical)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked if header.isSectionHidden(logical)
                               else Qt.CheckState.Checked)
        columns.setCurrentRow(0)
        controls = QHBoxLayout()
        earlier, later = QPushButton('Move up'), QPushButton('Move down')
        controls.addWidget(earlier)
        controls.addWidget(later)
        layout.addLayout(controls)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel |
                                   QDialogButtonBox.StandardButton.RestoreDefaults)
        layout.addWidget(actions)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        restore_widths = False

        def sync() -> None:
            row = columns.currentRow()
            earlier.setEnabled(row > 0)
            later.setEnabled(0 <= row < columns.count() - 1)
            actions.button(QDialogButtonBox.StandardButton.Ok).setEnabled(any(
                columns.item(i).checkState() == Qt.CheckState.Checked for i in range(columns.count())))

        def move(step: int) -> None:
            row = columns.currentRow()
            if 0 <= row + step < columns.count():
                item = columns.takeItem(row)
                columns.insertItem(row + step, item)
                columns.setCurrentItem(item)

        def reset() -> None:
            nonlocal restore_widths
            restore_widths = True
            items = [columns.takeItem(0) for _ in range(columns.count())]
            for item in sorted(items, key=lambda it: it.data(Qt.ItemDataRole.UserRole)):
                item.setCheckState(Qt.CheckState.Checked)
                columns.addItem(item)
            columns.setCurrentRow(0)
            sync()

        actions.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(reset)
        earlier.clicked.connect(lambda: move(-1))
        later.clicked.connect(lambda: move(1))
        columns.currentRowChanged.connect(sync)
        columns.itemChanged.connect(sync)
        sync()

        def apply_columns() -> None:
            if restore_widths:
                sort_col, sort_order = header.sortIndicatorSection(), header.sortIndicatorOrder()
                header.restoreState(default)
                header.setSortIndicator(sort_col, sort_order)
            for visual in range(columns.count()):
                item = columns.item(visual)
                logical = item.data(Qt.ItemDataRole.UserRole)
                header.moveSection(header.visualIndex(logical), visual)
                header.setSectionHidden(logical, item.checkState() != Qt.CheckState.Checked)
            save()

        dialog.accepted.connect(apply_columns)
        dialog.open()

    button.clicked.connect(choose)
    return button
