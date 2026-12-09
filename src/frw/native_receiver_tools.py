"""Modeless receiver views, with historical queries only while a chart is visible."""
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QLabel, QScrollArea, QTabWidget, QVBoxLayout

from .native_receiver_performance import NativeReceiverPerformance
from .native_receiver_views import NativeAircraftPerspective, NativeCoveragePlot


class ReceiverViewsDialog(QDialog):
    aircraftSelected = Signal(str)
    TITLES = ('3D receiver view', '3D coverage', 'Receiver performance')

    def __init__(self, invoke, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Receiver views')
        self.resize(960, 720)
        self.invoke = invoke
        self.tabs = QTabWidget()
        self.perspective = NativeAircraftPerspective()
        self.coverage = NativeCoveragePlot()
        self.performance = NativeReceiverPerformance()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.performance)
        for widget, title in zip((self.perspective, self.coverage, scroll), self.TITLES):
            self.tabs.addTab(widget, title)
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        layout.addWidget(self.note)
        self.perspective.aircraftSelected.connect(self.aircraftSelected)
        self._status, self._config, self._selected = {}, {}, ''
        self._query_key = None
        self._request_id = 0
        self._next_query = 0.0
        self.tabs.currentChanged.connect(self.refresh)

    def update_receiver(self, status, config, selected):
        self._status, self._config, self._selected = status, config, selected
        if self.isVisible():
            self.refresh()

    def refresh(self, *_args):
        if not self.isVisible():
            return
        index = self.tabs.currentIndex()
        key = (index, self._config.get('latitude'), self._config.get('longitude'),
               self._config.get('altitude_ft'), self._status.get('input'))
        if key != self._query_key:
            self._request_id += 1
            self._next_query = 0
            self._query_key = key
            self.note.clear()
            if index == 1:
                self.coverage.set_coverage({})
            elif index == 2:
                self.performance.set_history(None)
        if index == 0:
            live = self._status.get('state') == 'receiving' and self._status.get('input') != 'iq-file'
            self.perspective.set_aircraft(self._status.get('aircraft', []) if live else [], self._config, self._selected)
            self.note.setText('' if live else 'Start live reception to see aircraft in this view.')
            return
        if index == 2:
            self.performance.update_status(self._status)
        now = time.monotonic()
        if now < self._next_query:
            return
        self._next_query = float('inf')
        request_id = self._request_id
        self.note.setText('Loading the last 24 hours of live receiver history…')

        def loaded(result, error=None):
            if self._request_id != request_id:
                return
            self._next_query = time.monotonic() + (10 if error else 60)
            self.note.setText('Receiver history unavailable. ' + str(error) if error else '')
            if index == 1:
                self.coverage.set_coverage({} if error else result)
            else:
                self.performance.set_history(None if error else result)

        path = '/api/receiver-coverage' if index == 1 else '/api/receiver-performance'
        self.invoke(path, None, loaded)

    def hideEvent(self, event):
        self._request_id += 1
        self._query_key = None
        self._status = {}
        super().hideEvent(event)
