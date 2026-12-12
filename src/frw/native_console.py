"""Local navigation and a stable, non-live station reading."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from .reception import Reading, Reception


@dataclass(frozen=True)
class Tool:
    title: str
    terms: str
    open: Callable[[], None]

    def matches(self, query: str) -> bool:
        keywords = f'{self.title} {self.terms}'.casefold()
        return all(term in keywords for term in query.casefold().split())


class ToolFinder(QDialog):
    def __init__(self, tools: Sequence[Tool], parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle('Find a tool')
        self.resize(520, 480)
        self.tools = tools
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        title = QLabel('Find a tool')
        title.setObjectName('consoleTitle')
        self.query = QLineEdit()
        self.query.setAccessibleName('Find a tool')
        self.query.setPlaceholderText('Try radar, input, sharing or logs')
        title.setBuddy(self.query)
        self.results = QListWidget()
        self.results.setAccessibleName('Matching tools')
        self.results.setWordWrap(True)
        self.results.setObjectName('toolResults')
        self.message = QLabel()
        self.message.setWordWrap(True)
        for widget in (title, self.query, self.results, self.message):
            layout.addWidget(widget)
        actions = QHBoxLayout()
        self.choose = QPushButton('Open')
        self.choose.setObjectName('primaryButton')
        self.choose.setDefault(True)
        cancel = QPushButton('Cancel')
        cancel.setAutoDefault(False)
        actions.addWidget(cancel)
        actions.addWidget(self.choose)
        layout.addLayout(actions)
        cancel.clicked.connect(self.reject)
        self.choose.clicked.connect(self.activate_tool)
        self.results.itemActivated.connect(self.activate_tool)
        self.query.textChanged.connect(self.filter_tools)
        self.filter_tools('')

    def filter_tools(self, query: str) -> None:
        self.matches = [tool for tool in self.tools if tool.matches(query)]
        self.results.clear()
        self.results.addItems([item.title for item in self.matches])
        self.results.setCurrentRow(0 if self.matches else -1)
        self.choose.setEnabled(bool(self.matches))
        self.message.setText(f'{len(self.matches)} found. Use ↑ or ↓ and Enter to open.' if self.matches
                             else 'No matching tools. Try a shorter search.')

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.matches:
            step = 1 if event.key() == Qt.Key.Key_Down else -1
            self.results.setCurrentRow((self.results.currentRow() + step) % len(self.matches))
            return
        super().keyPressEvent(event)

    def activate_tool(self) -> None:
        index = self.results.currentRow()
        if self.isVisible() and 0 <= index < len(self.matches):
            tool = self.matches[index]
            self.accept()
            tool.open()


class JournalDialog(QDialog):
    def __init__(self, pulse: Reception | None, journal: Reading | None, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle('Station journal')
        self.resize(600, 480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        heading = QLabel('Station journal · paused view')
        heading.setWordWrap(True)
        heading.setObjectName('consoleTitle')
        layout.addWidget(heading)
        note = QLabel('This reading does not update. Reception continues independently. Close and reopen for a new reading.')
        note.setWordWrap(True)
        layout.addWidget(note)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setTabChangesFocus(True)
        self.report.setAccessibleName('Station reading and observed changes, newest first')
        if pulse and journal:
            lines = [f"{journal['utc']} UTC", pulse['summary'], pulse['guidance'], '',
                     'Observed changes · newest first · UTC']
            lines.extend(f"{item['utc']}   {item['label']} · {item['source']}" for item in journal['changes'])
            lines.extend(['', 'Up to 24 changes in this session. Gaps between checks are not measured.'])
        else:
            lines = ['Status unavailable. No current station reading.']
        self.report.setPlainText('\n'.join(lines))
        layout.addWidget(self.report)
        self.next_step = QPushButton(journal['action'] if journal else 'Review diagnostics')
        self.next_step.clicked.connect(self.accept)
        close = QPushButton('Return to dashboard')
        close.setObjectName('primaryButton')
        close.clicked.connect(self.reject)
        close.setDefault(True)
        layout.addWidget(self.next_step)
        layout.addWidget(close)
