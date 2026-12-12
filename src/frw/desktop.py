"""Native Qt desktop. No web engine, browser process, or HTTP transport."""
from __future__ import annotations
import csv
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any
from PySide6.QtCore import Qt, QTimer, QObject, Signal, QSettings, QRect
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPixmap, QPainter, QColor, QBrush, QShortcut, QKeySequence, QPolygonF
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
    QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QLineEdit, QFrame, QSizePolicy,
    QAbstractItemView, QHeaderView, QDockWidget, QTabWidget, QFileDialog, QToolBar, QComboBox, QCheckBox, QDialog, QSystemTrayIcon, QMenu)
from . import PRODUCT, TAGLINE
from .control import Controller
from .native_map import NativeMap
from .native_details import NativeAircraftDetails
from .native_workspace import add_workspace_dock
from .native_workspace_pages import NativeWorkspacePages
from .native_panel_menu import install_panel_arrangement
from .native_acars import AcarsFeedPanel
from .native_marine import MarinePanel
from .marine_exchange import PARTNERS
from .native_aircraft_columns import install_aircraft_columns
from .native_pages import NativePages
from .native_settings import SettingsWindow, ShipAlertPage, fit_dialog
from .native_receiver_tools import ReceiverViewsDialog
from .native_reception import PulseChart, PulseDialog, ToolbarLabel, pulse_colour
from .native_console import JournalDialog, Tool, ToolFinder
from .features import FEATURE_DEFAULT, matches
from .conflicts import evaluate_conflicts
from .aircraft_symbols import FIREFIGHTING_ROLES, firefighting_role
from .display import (DISPLAY_DEFAULT, bearing_suffix, display_bearing, distance_bearing, emergency_text, format_altitude,
    format_distance, format_seen, format_speed, format_track, format_vertical_rate,
    is_emergency, quick_match, sort_rows)
from .native_symbols import AircraftSymbolGuide
from .native_updates import UpdateManager, UpdateDialog
from .fr24_api import Fr24Overlay
from .fr24_display import merge_display_rows
from .radarcape_display import merge_radarcape_display_rows
from .native_fr24 import Fr24Dialog
from .native_fr24_catalog import Fr24CatalogDialog
from .native_airframes import AirframesDialog
from .native_api_data import ApiDataDialog
from .waypoints import WaypointStore
from .native_waypoints import WaypointDialog
from .airport_paths import (WIND_DIRECTIONS, airport_runways, nearest_bundled_airports,
    runways_for_wind, track_matches_filter)
from .native_weather import WeatherCard
from .app_icon import create_app_icon
from .native_features import (FeatureModel, FilterDialog, StatisticsPage, AlertsPage, FeaturePreferences,
    AirportDialog, describe)
from .native_support import HelpDialog, PracticeDialog, AboutDialog
from .support import support_summary
from . import PROJECT_URL, __version__


class OperationError(Exception):
    def __init__(self, message, status=500):
        super().__init__(message)
        self.status = status


class Dispatcher(QObject):
    completed = Signal(object, object, object)

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='desktop')
        self.mutations = ThreadPoolExecutor(max_workers=1, thread_name_prefix='operations')
        self.lookups = ThreadPoolExecutor(max_workers=2, thread_name_prefix='aircraft-enrichment')
        self.photos = ThreadPoolExecutor(max_workers=2, thread_name_prefix='aircraft-photo')
        self.pending_photo = None
        self.pending_enrichment = None
        self.closed = False
        self.completed.connect(self._deliver)

    def invoke(self, path, data=None, callback=None):
        if self.closed:
            return
        def run():
            try:
                result = self.controller.execute(path, 'GET' if data is None else 'POST', data)
                if result.status >= 400:
                    raise OperationError(str(result.data.get('error', 'Operation failed.')), result.status)
                value, error = result.data, None
            except Exception as exc:
                value, error = None, exc
            self.completed.emit(callback, value, error)
        if data is not None and path.startswith('/api/aircraft/') and path.endswith('/photo'):
            # Rapid selection changes must leave receiver status and flight details responsive.
            self.cancel_queued_photo()
            self.pending_photo = self.photos.submit(run)
        elif data is not None and path.startswith('/api/aircraft/') and path.endswith('/enrichment'):
            self.cancel_queued_enrichment()
            self.pending_enrichment = self.lookups.submit(run)
        elif data is not None and path == '/api/airframes/query':
            self.lookups.submit(run)
        elif data is not None and path == '/api/api-data/refresh':
            self.lookups.submit(run)
        else:
            (self.pool if data is None else self.mutations).submit(run)

    def cancel_queued_photo(self):
        if self.pending_photo is not None:
            self.pending_photo.cancel()
            self.pending_photo = None

    def cancel_queued_enrichment(self):
        if self.pending_enrichment is not None:
            self.pending_enrichment.cancel()
            self.pending_enrichment = None

    def _deliver(self, callback, value, error):
        if callback is not None:
            callback(value, error)

    def finish(self):
        self.closed = True
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.mutations.shutdown(wait=False, cancel_futures=True)
        self.lookups.shutdown(wait=False, cancel_futures=True)
        self.photos.shutdown(wait=False, cancel_futures=True)


def _control_icon(kind):
    pixmap = QPixmap(18, 18)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if kind == 'start':
        painter.setBrush(QColor('#2ee6a8')); painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(QPolygonF([QPointF(4, 2), QPointF(16, 9), QPointF(4, 16)]))
    else:
        painter.setBrush(QColor('#ff7a6e')); painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(3, 3, 12, 12, 2, 2)
    painter.end()
    return QIcon(pixmap)


class AircraftWindow(QMainWindow):
    """A second window for the same live table; closing it docks the table."""
    dockRequested = Signal()
    fullscreenChanged = Signal(bool)

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle('Aircraft — OmniRadar')
        icon = parent.windowIcon() if parent is not None and not parent.windowIcon().isNull() else create_app_icon()
        self.setWindowIcon(icon)
        self.setMinimumSize(720, 320)
        self.resize(1200, 700)
        for key, callback in [('F11', self.toggle_fullscreen), ('Escape', self.exit_fullscreen)]:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(callback)

    def toggle_fullscreen(self):
        self.exit_fullscreen() if self.isFullScreen() else self.showFullScreen()

    def exit_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()

    def changeEvent(self, event):
        super().changeEvent(event)
        self.fullscreenChanged.emit(self.isFullScreen())

    def closeEvent(self, event):
        event.ignore()
        self.dockRequested.emit()


class AircraftDetailsWindow(QMainWindow):
    """Host the selected-aircraft panel on another screen without copying it."""
    dockRequested = Signal()

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle('Aircraft details — OmniRadar')
        self.setWindowIcon(parent.windowIcon())
        self.setMinimumSize(600, 440)
        self.resize(760, 760)
        self.setAccessibleName('Detached aircraft details')

    def closeEvent(self, event):
        event.ignore()
        self.dockRequested.emit()


class OmniRadarWindow(QMainWindow):
    def __init__(self, receiver, instance=None):
        super().__init__()
        self.receiver, self.instance = receiver, instance
        self.config = receiver.settings.public()
        self.selected = ''
        self.rows: list[dict[str, Any]] = []
        self.last_status: dict[str, Any] = {}
        self.fr24_overlay = Fr24Overlay(receiver.settings.directory)
        self._browsing_api = False
        self._merged_rows = None
        self._radarcape_rows = []
        self.conflicts: dict[str, Any] = {'alerts': {}, 'assessed': 0, 'unassessed': 0, 'pairs': 0}
        self._poll_pending = self._detail_pending = self._action_pending = False
        self._poll_started = 0.0
        self._status_missing = False
        self._enrichment_pending = False
        self._api_details_active = False
        self._enrichment_generation = 0
        self._enrichment_icao = ''
        self._enrichment_revision = None
        self._enrichment_requested_icao = ''
        self._refresh_after_action = False
        self._details_width_set = False
        self._closing = self._can_close = False
        self._poll_notice = None
        self.features = dict(FEATURE_DEFAULT)
        self._search_text = ''
        self._sort_key = None
        self._sort_reverse = False
        self.aircraft_window = None
        self.aircraft_details_window = None
        self._details_detached_preference = False
        self.receiver_views = None
        self.airframes_dialog = None
        self.api_data_dialog = None
        self._ui_settings = self._open_ui_settings(receiver.settings.directory)
        self._airport_paths_file = Path(receiver.settings.directory) / 'airport-paths-ui.json'
        self._airport_path_states: dict[str, dict] = {}
        self._airport_path_data: dict[str, dict] = {}
        self._airport_path_inflight: set[str] = set()
        self._selected_path_airport = ''
        self._paths_hours = 168
        self._load_airport_path_state()
        self._seen_alerts = set()
        self._notification_events = {}
        self.tray = None
        self.controller = Controller(receiver, lambda: None)
        self.dispatcher = Dispatcher(self.controller, self)
        self.feature_model = FeatureModel(self.dispatcher.invoke,self) if hasattr(receiver,'activity') else None
        self.setWindowTitle(f'{PRODUCT} — {TAGLINE}')
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            raise RuntimeError('The desktop requires a running Qt application.')
        app_icon = app.windowIcon() if not app.windowIcon().isNull() else create_app_icon()
        self.setWindowIcon(app_icon)
        self.resize(1440, 960)
        self.setMinimumSize(920, 650)
        self._build()
        app.screenRemoved.connect(self._screen_removed)
        self._sync_airports_context()
        self._sync_display_controls()
        self._build_notifications()
        self.waypoint_store = WaypointStore(receiver.settings.directory)
        self.map.set_waypoint_catalog(self.waypoint_store.catalog())
        if self.feature_model:
            self.feature_model.changed.connect(self._features_changed)
            self.feature_model.notice.connect(self.notice)
            self.feature_model.localTest.connect(self._test_notification)
            self.feature_model.load()
        self.updater = UpdateManager(receiver.settings.directory, self)
        self.updater.can_install = lambda: self._update_safe() and self.map_dock.isVisible() and QApplication.activeModalWidget() is None
        self.updater.resume_receiver = lambda: self.last_status.get('state', '') in ('starting','receiving','reconnecting')
        self.updater.installReady.connect(self._apply_update)
        self.updater.changed.connect(self._update_status)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        self.acars_timer = QTimer(self)
        self.acars_timer.setInterval(3000)
        self.acars_timer.timeout.connect(self._refresh_acars_feed)
        self.acars_timer.start()
        self.activation_timer = QTimer(self)
        self.activation_timer.setInterval(350)
        self.activation_timer.timeout.connect(self._activation)
        self.activation_timer.start()
        QTimer.singleShot(0, self.poll)
        if self.config.get('autostart_receiver'):
            QTimer.singleShot(100, lambda: self.operation('start'))

    def _build(self):
        self.setDockNestingEnabled(True)
        self.tabs = QTabWidget()
        self.workspace_center = QWidget()
        self.workspace_center.setMinimumSize(0, 0)
        self.workspace_center.setMaximumSize(0, 0)
        self.workspace_center.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setCentralWidget(self.workspace_center)
        # Receiver controls stay available even when information pages are hidden.
        self.start_button = QPushButton(_control_icon('start'), 'Start receiver')
        self.start_button.setObjectName('primaryButton')
        self.stop_button = QPushButton(_control_icon('stop'), 'Stop receiver')
        self.start_button.clicked.connect(lambda: self.operation('start'))
        self.stop_button.clicked.connect(lambda: self.operation('stop'))
        self.receiver_toolbar = QToolBar('Receiver controls', self)
        self.receiver_toolbar.setObjectName('receiverControlsToolbar')
        self.receiver_toolbar.setMovable(True)
        self.tools_button = QPushButton('Find a tool')
        self.tools_button.setObjectName('findTool')
        self.tools_button.setToolTip('Search tools and settings (Ctrl+K)')
        self.tools_button.clicked.connect(self._find_tool)
        self.traffic = QComboBox()
        self.traffic.setObjectName('trafficMode')
        self.traffic.setAccessibleName('Traffic on the map')
        self.traffic.setToolTip('Sea opens Marine Radar. Change the map view without changing receiver settings.')
        for title, mode in (('Air', 'air'), ('Air + sea', 'both'), ('Sea', 'sea')):
            self.traffic.addItem(title, mode)
        self.receiver_toolbar.addWidget(self.traffic)
        self.receiver_toolbar.addWidget(self.tools_button)
        self.receiver_toolbar.addWidget(self.start_button)
        self.receiver_toolbar.addWidget(self.stop_button)
        self.pulse_dialog = None
        self._current_pulse = None
        self.pulse_button = QPushButton('Station pulse')
        self.pulse_button.setToolTip('Inspect reception and copy a summary (Ctrl+Shift+H)')
        self.pulse_button.clicked.connect(self._open_pulse)
        self.receiver_toolbar.addWidget(self.pulse_button)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.receiver_toolbar)
        # Reception metrics, sharing status and receiver status live at the
        # very top, in the menu/tool bar at the right — immediately before
        # the window minimise/maximise/close buttons in the title bar above.
        self.top_status = QWidget()
        self.top_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.top_status.setObjectName('topStatus')
        top_row = QHBoxLayout(self.top_status)
        top_row.setContentsMargins(10, 1, 10, 1)
        top_row.setSpacing(14)
        self.pulse_chart = PulseChart()
        self.pulse_chart.setFixedSize(116, 34)
        top_row.addWidget(self.pulse_chart)
        self.metrics = ToolbarLabel('No aircraft received yet')
        self.metrics.setObjectName('metrics')
        self.metrics.setTextFormat(Qt.TextFormat.PlainText)
        self.metrics.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.metrics.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.metrics.setMinimumWidth(0)
        top_row.addWidget(self.metrics, 4)
        self.feed_status = ToolbarLabel('Flightradar24 upload: stopped')
        self.feed_status.setObjectName('feedStatus')
        self.feed_status.setTextFormat(Qt.TextFormat.PlainText)
        self.feed_status.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.feed_status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.feed_status.setMinimumWidth(0)
        top_row.addWidget(self.feed_status, 5)
        self.health = QLabel('Waiting for receiver status…')
        self.health.setTextFormat(Qt.TextFormat.PlainText)
        self.health.setObjectName('receiverStatus')
        self.health.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.health.setMinimumWidth(150)
        top_row.addWidget(self.health, 0)
        self.receiver_toolbar.addWidget(self.top_status)
        # The live map has its own workspace dock.
        self.map = NativeMap(cache_dir=self.receiver.directory / 'map-cache')
        self.map.aircraftSelected.connect(self.select_aircraft)
        self.map.aircraftKeyRequested.connect(self._open_symbol_guide)
        self.map_dock = add_workspace_dock(
            self, 'Airspace map', 'workspace.map', self.map,
            Qt.DockWidgetArea.LeftDockWidgetArea, minimum_width=480)
        # Floating aircraft drawer along the bottom of the map, spanning its
        # length; two compact control rows leave the rest for the table.
        self.list_panel = QFrame()
        self.list_panel.setObjectName('overlayPanel')
        panel_layout = QVBoxLayout(self.list_panel)
        panel_layout.setContentsMargins(8, 6, 8, 8)
        panel_layout.setSpacing(6)
        header = QHBoxLayout()
        self._list_title = QLabel('Aircraft')
        self._list_title.setObjectName('panelTitle')
        self._list_title.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        header.addWidget(self._list_title)
        find_label = QLabel('Find:')
        find_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        header.addWidget(find_label)
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText('Callsign, ICAO, registration, type or squawk…  (Ctrl+F)')
        self.search_box.setAccessibleName('Find aircraft by callsign, ICAO address, registration, type or squawk')
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setMaximumWidth(520)
        self.search_box.textChanged.connect(self._search_changed)
        header.addWidget(self.search_box, 1)
        header.addStretch(1)
        self._screen_button = QPushButton('Move to monitor')
        self._screen_menu = QMenu(self._screen_button)
        self._screen_menu.aboutToShow.connect(self._populate_screen_menu)
        self._screen_button.setMenu(self._screen_menu)
        self._screen_button.hide()
        header.addWidget(self._screen_button)
        self._list_fullscreen_button = QPushButton('Full screen (F11)')
        self._list_fullscreen_button.clicked.connect(self._toggle_aircraft_fullscreen)
        self._list_fullscreen_button.hide()
        header.addWidget(self._list_fullscreen_button)
        self._detach_button = QPushButton('↗ Detach')
        self._detach_button.setToolTip('Open the live Aircraft table in a separate window for another monitor')
        self._detach_button.clicked.connect(self._toggle_detached_list)
        header.addWidget(self._detach_button)
        self._collapse_button = QPushButton('×')
        self._collapse_button.setAccessibleName('Hide aircraft list')
        self._collapse_button.setToolTip('Hide the aircraft list (enable again with the LIST button on the right)')
        self._collapse_button.setFixedWidth(30)
        self._collapse_button.clicked.connect(lambda: self._set_list_collapsed(True))
        header.addWidget(self._collapse_button)
        panel_layout.addLayout(header)
        find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        find_shortcut.activated.connect(self._find_aircraft)
        if self.feature_model:
            filter_shortcut = QShortcut(QKeySequence('Ctrl+Shift+F'), self)
            filter_shortcut.activated.connect(self.edit_filters)
        refresh_shortcut = QShortcut(QKeySequence('F5'), self)
        refresh_shortcut.activated.connect(self._refresh_active_view)
        self._list_body = QWidget()
        body = QVBoxLayout(self._list_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(6)
        if self.feature_model:
            controls = QHBoxLayout()
            controls.addWidget(self._feature_button('Filters…', self.edit_filters))
            self.preset_combo = QComboBox()
            self.preset_combo.setAccessibleName('Airspace filter preset')
            self.preset_combo.setMinimumContentsLength(14)
            self.preset_combo.setMaximumWidth(340)
            self.preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.preset_combo.addItem('All aircraft', None)
            self.preset_combo.activated.connect(self.choose_preset)
            controls.addWidget(self.preset_combo, 1)
            controls.addWidget(self._feature_button('Clear', lambda: self.feature_model.save({'filter_enabled': False})))
            controls.addWidget(self._feature_button('Alert for selected aircraft…', self._alert_for_selection))
            self.filter_status = QLabel('All received aircraft')
            self.filter_status.setTextFormat(Qt.TextFormat.PlainText)
            self.filter_status.setWordWrap(True)
            controls.addWidget(self.filter_status, 2)
            body.addLayout(controls)
        self.table = QTableWidget(0, 13)
        self.table.setAccessibleName('Visible aircraft table')
        self._table_columns = ['callsign', 'icao', 'registration', 'type', 'altitude',
                               'groundspeed', 'track', 'vertical_rate', 'squawk',
                               'distance', 'bearing', 'seen', 'position']
        self._update_table_headers()
        self.table.horizontalHeader().setSortIndicatorShown(True)
        self.table.horizontalHeader().sectionClicked.connect(self._sort_by_column)
        self.table.setToolTip('Select a row for aircraft details. FR24 marks API positions or supplementary information. Double-click centres the map.')
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header_view.setStretchLastSection(True)
        for column, width in enumerate((96, 72, 110, 76, 132, 80, 58, 112, 68, 96, 70, 58, 92)):
            self.table.setColumnWidth(column, width)
        self.columns_button = install_aircraft_columns(self.table, self._table_columns, self._ui_settings)
        header.addWidget(self.columns_button)
        self.table.itemSelectionChanged.connect(self._table_selected)
        self.table.itemDoubleClicked.connect(lambda item: self.map.focus_aircraft(self.selected))
        self.table.itemActivated.connect(lambda item: self.map.focus_aircraft(self.selected))
        body.addWidget(self.table, 1)
        panel_layout.addWidget(self._list_body, 1)
        self._list_collapsed = True
        self.aircraft_dock = add_workspace_dock(
            self, 'Aircraft', 'workspace.aircraft', self.list_panel,
            Qt.DockWidgetArea.BottomDockWidgetArea, minimum_width=480)
        self.aircraft_dock.visibilityChanged.connect(self._aircraft_dock_visibility_changed)
        self.aircraft_dock.fullscreenChanged.connect(lambda full: self._list_fullscreen_button.setText(
            'Exit full screen (F11)' if full else 'Full screen (F11)'))
        self._build_airport_paths_panel()
        self.weather_card = WeatherCard()
        self.weather_card.closeRequested.connect(lambda: self._toggle_weather_card(False))
        self.weather_card.windFlowRequested.connect(self._apply_weather_wind_flow)
        self.map.add_overlay(self.weather_card, 'weather-bottom-right')
        self.weather_card.hide()
        # Transient notices appear as a small chip over the top of the map;
        # persistent reception/sharing status is in the top bar (above).
        self.message = QLabel('')
        self.message.setObjectName('mapMessage')
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.map.add_overlay(self.message, 'top-message')
        self.message.hide()
        self.pages = NativePages(self.dispatcher.invoke, bounds=self.map.visible_bounds)
        self.pages.apiSettingsRequested.connect(self.open_api_settings)
        self.pages.apiDataRequested.connect(self.open_api_data)
        self.pages.airframesRequested.connect(self.open_airframes_settings)
        self.pages.receiversRequested.connect(self.open_receivers)
        self.pages.update_settings(self.config)
        self.pages.notice.connect(self.notice)
        self.pages.settingsChanged.connect(self._settings_changed)
        self.log_page = self.pages.pages.pop('logs')
        self.pages.tabs.removeTab(self.pages.tabs.indexOf(self.log_page))
        self.tabs.addTab(self.log_page, 'Logs && diagnostics')
        self._ship_notification = False
        if self.feature_model:
            self.statistics_page=StatisticsPage(self.feature_model)
            self.alerts_page=AlertsPage(self.feature_model,lambda:self.show_page('features'))
            self.tabs.insertTab(0,self.statistics_page,'Statistics')
            self.alert_tabs = QTabWidget()
            self.alert_tabs.addTab(self.alerts_page, 'Aircraft')
            self.ship_alerts = ShipAlertPage(self.dispatcher.invoke)
            self.ship_alerts.testRequested.connect(self._notify)
            self.alert_tabs.addTab(self.ship_alerts, 'Ships')
            self.pages.pages['Alerts'] = self.alert_tabs
            self.pages.tabs.addTab(self.alert_tabs, 'Alerts')
            self.feature_preferences=FeaturePreferences(self.feature_model)
            self.pages.pages['features']=self.feature_preferences
            self.pages.tabs.addTab(self.feature_preferences,'Display && storage')
        self.settings_window = SettingsWindow(self.pages, self)
        self.pages.notice.connect(lambda text, error: self.settings_window.feedback.setText(text))
        if self.feature_model:
            self.feature_model.notice.connect(lambda text, error: self.settings_window.feedback.setText(text))
        self.workspace_pages = NativeWorkspacePages(
            self, self.tabs, self._ui_settings, key='workspace/main-tabs')
        self.information_dock = add_workspace_dock(
            self, 'Information', 'workspace.information', self.tabs,
            Qt.DockWidgetArea.RightDockWidgetArea, minimum_width=300)
        self.information_dock.hide()
        self.tabs.currentChanged.connect(lambda _index: self.information_dock.show())
        self.tabs.currentChanged.connect(lambda _index: self._refresh_active_view() if not self._closing else None)
        self.pages._timer.timeout.connect(self._refresh_visible_logs)
        self.acars_panel = AcarsFeedPanel(parent=self, settings=self._ui_settings)
        self.acars_panel.feedRequested.connect(self._refresh_acars_feed)
        self.acars_panel.aircraftSelected.connect(self._select_aircraft_from_acars)
        self.acars_dock = add_workspace_dock(
            self, 'ACARS messages', 'workspace.acars', self.acars_panel,
            Qt.DockWidgetArea.RightDockWidgetArea, minimum_width=340)
        self.acars_dock.visibilityChanged.connect(self._acars_dock_visibility_changed)
        self._marine_feed = {}
        self._marine_started = None
        self.ships = MarinePanel(self._ui_settings)
        self.messages = MarinePanel(self._ui_settings, messages=True)
        self.ships_dock = add_workspace_dock(self, 'Shipping', 'workspace.ships', self.ships,
                                             Qt.DockWidgetArea.RightDockWidgetArea, minimum_width=340)
        self.messages_dock = add_workspace_dock(self, 'Shipping messages & weather', 'workspace.marineMessages',
                                                self.messages, Qt.DockWidgetArea.RightDockWidgetArea, minimum_width=340)
        for panel in (self.ships_dock, self.messages_dock):
            panel.hide()
            panel.visibilityChanged.connect(self._marine_visibility)
        self.ships.sourcesRequested.connect(self.open_receivers)
        self.ships.settingsRequested.connect(self._marine_settings)
        self.ships.messagesRequested.connect(lambda: self._show_marine(self.messages_dock))
        self.ships.locate.connect(self._locate_ship)
        if self.feature_model:
            self.ships.watchRequested.connect(self._watch_ship)
        else:
            self.ships.watch.hide()
        self.map.ship_button.clicked.connect(self.ships_dock.setVisible)
        self.ships_dock.visibilityChanged.connect(self.map.ship_button.setChecked)
        self.map.canvas.vesselSelected.connect(self._select_ship)
        self.traffic.currentIndexChanged.connect(self._change_traffic)
        self.details = NativeAircraftDetails()
        self.details.set_layout_settings(self._ui_settings)
        self.details.airframesLookupRequested.connect(self._request_aircraft_enrichment)
        self.details_panel = QFrame()
        self.details_panel.setObjectName('overlayPanel')
        self.details_panel.setMinimumWidth(0)
        details_layout = QVBoxLayout(self.details_panel)
        details_layout.setContentsMargins(4, 4, 4, 4)
        self.conflict_detail = QLabel()
        self.conflict_detail.setTextFormat(Qt.TextFormat.PlainText)
        self.conflict_detail.setWordWrap(True)
        self.conflict_detail.setMaximumHeight(108)
        self.conflict_detail.hide()
        details_layout.addWidget(self.conflict_detail)
        details_layout.addWidget(self.details)
        self.details_dock = add_workspace_dock(
            self, 'Aircraft details', 'workspace.details', self.details_panel,
            Qt.DockWidgetArea.RightDockWidgetArea, minimum_width=320)
        self.details_dock.hide()
        self.details_dock.visibilityChanged.connect(self._details_dock_visibility_changed)
        file_menu = self.menuBar().addMenu('&File')
        view_menu = self.menuBar().addMenu('&View')
        self._workspace_menu = self.menuBar().addMenu('&Panels')
        self._workspace_menu.addSeparator()
        for dock in (self.map_dock, self.aircraft_dock, self.details_dock,
                     self.acars_dock, self.information_dock, self.paths_dock,
                     self.ships_dock, self.messages_dock):
            self._workspace_menu.addAction(dock.toggleViewAction())
        for dock in self.workspace_pages.docks():
            self._workspace_menu.addAction(dock.toggleViewAction())
        self.acars_dock.raise_()
        install_panel_arrangement(self._workspace_menu, self)
        self.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)
        self.splitDockWidget(self.map_dock, self.aircraft_dock, Qt.Orientation.Vertical)
        self.resizeDocks([self.map_dock, self.acars_dock], [1250, 380], Qt.Orientation.Horizontal)
        self.details.requestDetach.connect(self._toggle_detached_details)
        self.details.closed.connect(self.clear_selection)
        self.details.photoRequested.connect(self._load_aircraft_photo)
        self.details.photoProviderRequested.connect(self._load_aircraft_photo_provider)
        menu = file_menu
        for title, callback, shortcut in [
            ('Export aircraft CSV…', self.export_aircraft, 'Ctrl+E'),
            ('Exit', self.close, ''),
        ]:
            action = QAction(title, self)
            if shortcut:
                action.setShortcut(shortcut)
            action.triggered.connect(callback)
            menu.addAction(action)
            if title.startswith('Export'):
                self._export_action = action
        menu = self.menuBar().addMenu('&Tools')
        menu.addAction('Find a tool…', self._find_tool).setShortcut(QKeySequence('Ctrl+K'))
        menu.addSeparator()
        menu.addAction('Station journal…', self._open_journal).setShortcut(QKeySequence('Ctrl+Shift+J'))
        pulse_action = menu.addAction('Station pulse…', self._open_pulse)
        pulse_action.setShortcut(QKeySequence('Ctrl+Shift+H'))
        if self.feature_model:
            menu.addAction('Reception statistics', lambda: self.show_page('Statistics'))
        menu.addSeparator()
        menu.addAction('Browse Flightradar24 API data…', self.open_api_catalog)
        menu.addAction('Aircraft symbol guide…', self._open_symbol_guide)
        menu = self.menuBar().addMenu('&Settings')
        menu.addAction('Open settings…', self.settings_window.present).setShortcut(QKeySequence('Ctrl+,'))
        menu.addSeparator()
        menu.addAction('Receiver and antenna…', lambda: self.show_page('receiver'))
        menu.addAction('USB receivers and decoders…', self.open_receivers)
        menu.addAction('Airframes and radio sources…', self.open_airframes_settings)
        menu.addAction('Data streams and operation…', lambda: self.show_page('settings'))
        menu.addSeparator()
        menu.addAction('Data sharing…', lambda: self.show_page('providers'))
        menu.addAction('API Data…', self.open_api_data)
        menu.addAction('Flightradar24 API settings…', self.open_api_settings)
        menu.addAction('Aviation waypoint data…', self.open_waypoint_data)
        if self.feature_model:
            menu.addSeparator()
            menu.addAction('Display, storage and delivery…', lambda: self.show_page('features'))
            menu.addAction('Aircraft alerts…', lambda: self._show_alerts(False))
            menu.addAction('Ship alerts…', lambda: self._show_alerts(True))
        menu = view_menu
        view_actions = QActionGroup(self)
        for button in self.map.view_buttons.values():
            action = QAction(button.text(), view_actions, checkable=True, checked=button.isChecked())
            action.triggered.connect(button.click)
            button.toggled.connect(action.setChecked)
            menu.addAction(action)
        self._atc_action, self._marine_action, self._map3d_action = view_actions.actions()
        traffic_menu = menu.addMenu('Map traffic')
        for index in range(self.traffic.count()):
            traffic_menu.addAction(self.traffic.itemText(index), partial(self.traffic.setCurrentIndex, index))
        menu.addSeparator()
        self._paths_action = QAction('Airport flight paths', self, checkable=True)
        self._paths_action.triggered.connect(self._toggle_airport_paths)
        menu.addAction(self._paths_action)
        self.map.airportPathsToggled.connect(self._toggle_airport_paths)
        self._weather_action = QAction('Weather card', self, checkable=True)
        self._weather_action.triggered.connect(self._toggle_weather_card)
        menu.addAction(self._weather_action)
        self.map.weatherToggled.connect(self._toggle_weather_card)
        self._waypoints_action = QAction('Aviation waypoints', self, checkable=True)
        self._waypoints_action.triggered.connect(self._toggle_waypoints)
        menu.addAction(self._waypoints_action)
        self.map.waypointsToggled.connect(self._toggle_waypoints)
        menu.addSeparator()
        for index, title in enumerate(ReceiverViewsDialog.TITLES):
            menu.addAction(title, partial(self._open_receiver_view, index))
        menu.addSeparator()
        self._table_action = QAction('Aircraft list', self, checkable=True, checked=False)
        self._table_action.triggered.connect(lambda checked: self._set_list_collapsed(not checked))
        menu.addAction(self._table_action)
        menu.addAction(self.ships_dock.toggleViewAction())
        menu.addAction(self.messages_dock.toggleViewAction())
        self.map.aircraftListToggled.connect(lambda checked: self._set_list_collapsed(not checked))
        self._detach_action = QAction('Detach Aircraft table', self, checkable=True)
        self._detach_action.triggered.connect(self._set_list_detached)
        menu.addAction(self._detach_action)
        self._fullscreen_action = QAction('Full screen', self, checkable=True)
        self._fullscreen_action.triggered.connect(self._set_fullscreen)
        menu.addAction(self._fullscreen_action)
        self._fullscreen_shortcut = QShortcut(QKeySequence('F11'), self)
        self._fullscreen_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._fullscreen_shortcut.activated.connect(self._toggle_active_fullscreen)
        escape = QShortcut(QKeySequence('Escape'), self)
        escape.activated.connect(self._handle_escape)
        self._follow_action = QAction('Follow selected aircraft on map', self, checkable=True)
        self._follow_action.setChecked(self._display()['follow_selected'])
        self._follow_action.triggered.connect(self._toggle_follow_selected)
        self._follow_action.setToolTip('Keep the map centred on the currently selected aircraft')
        menu.addAction(self._follow_action)
        self.map.attribution.setObjectName('bottomAttribution')
        self.api_badge = QPushButton()
        self.api_badge.setAccessibleName('Flightradar24 API display status and settings')
        self.api_badge.clicked.connect(self.open_api_settings)
        self.statusBar().addPermanentWidget(self.api_badge)
        self.api_badge.hide()
        self.planefinder_warning = QPushButton('Plane Finder uploads paused')
        self.planefinder_warning.clicked.connect(lambda: self.show_page('planefinder'))
        self.statusBar().addPermanentWidget(self.planefinder_warning)
        self.planefinder_warning.hide()
        self.statusBar().addPermanentWidget(self.map.attribution)
        self.map.refresh_overlays()
        self._layout_top_status()
        self.statusBar().showMessage('Native desktop · received ADS-B / Mode S data')
        self.update_button = QPushButton('Updates')
        self.update_button.setToolTip('Check for software updates or change automatic-update preferences')
        self.update_button.clicked.connect(self.open_updates)
        self.statusBar().addPermanentWidget(self.update_button)
        support_menu = self.menuBar().addMenu('&Support')
        for title, callback, shortcut in [
            ('Software updates…', self.open_updates, ''),
            ('Search help…', self.open_help, 'F1'),
            ('Practice with dummy data…', lambda: PracticeDialog(self).exec(), ''),
            ('Logs and diagnostics', lambda: self.show_page('logs'), ''),
            ('Copy support report template', lambda: self.copy_support(support_summary()), ''),
            ('Copy GitHub project address', lambda: self.copy_support(PROJECT_URL), ''),
            ('Copy issue tracker address', lambda: self.copy_support(PROJECT_URL + '/issues'), ''),
            ('About OmniRadar…', lambda: AboutDialog(self).exec(), '')]:
            action = QAction(title, self)
            if shortcut:
                action.setShortcut(shortcut)
            action.triggered.connect(callback)
            support_menu.addAction(action)
        self._restore_ui_state()
        for screen in QApplication.screens():
            screen.availableGeometryChanged.connect(self._details_screen_geometry_changed)

    @staticmethod
    def _open_ui_settings(directory):
        import os
        ui_path = Path(directory) / 'ui-state.ini'
        migrate_legacy = os.name == 'nt' and not ui_path.exists()
        if migrate_legacy:
            try:
                from .platform_support import data_directory
                migrate_legacy = Path(directory).resolve() == data_directory('FlightRadarWindows').resolve()
            except OSError:
                migrate_legacy = False
        settings = QSettings(str(ui_path), QSettings.Format.IniFormat)
        if migrate_legacy:
            try:
                legacy = QSettings('FlightRadar24 Community', 'FlightRadar24')
                for key in ('window/geometry', 'window/state', 'airspace/listCollapsed',
                            'airspace/listDetached', 'airspace/detachedGeometry', 'airspace/detachedScreen'):
                    value = legacy.value(key)
                    if value is not None:
                        settings.setValue(key, value)
                settings.sync()
            except Exception:
                pass
        return settings

    def _handle_escape(self):
        for dock in (self.map_dock, self.aircraft_dock, self.acars_dock, self.details_dock,
                     self.information_dock, self.paths_dock, self.ships_dock, self.messages_dock):
            if dock.isFloating() and dock.isFullScreen():
                dock.showNormal()
                dock.fullscreenChanged.emit(False)
                return
        if self.isFullScreen():
            self._set_fullscreen(False)
        elif self.selected:
            self.clear_selection()

    def _set_fullscreen(self, fullscreen):
        if fullscreen:
            self.showFullScreen()
        elif self.isFullScreen():
            self.showNormal()
        self._fullscreen_action.setChecked(self.isFullScreen())

    def _toggle_active_fullscreen(self):
        active = QApplication.activeWindow()
        if isinstance(active, QDockWidget) and active.isFloating():
            if active.isFullScreen():
                active.showNormal()
            else:
                active.showFullScreen()
            return
        self._set_fullscreen(not self.isFullScreen())

    def _toggle_detached_list(self):
        self._set_list_detached(not self.aircraft_dock.isFloating())

    def _toggle_aircraft_fullscreen(self):
        self.aircraft_dock.toggle_fullscreen()

    def _set_list_detached(self, detached, *, restore_saved_geometry=False):
        if self._closing or bool(detached) == self.aircraft_dock.isFloating():
            return
        self.aircraft_dock.setFloating(bool(detached))
        self.aircraft_dock.show()
        self.aircraft_window = self.aircraft_dock if detached else None
        saved_geometry = self._ui_settings.value('airspace/detachedGeometry')
        if detached and restore_saved_geometry and saved_geometry:
            self.aircraft_dock.restoreGeometry(saved_geometry)
            self._fit_details_window(self.aircraft_dock, self._saved_details_screen_for('airspace'))
        self._set_list_collapsed(False)
        self._screen_button.setVisible(bool(detached))
        self._list_fullscreen_button.setVisible(bool(detached))
        self._collapse_button.setVisible(not detached)
        self._detach_button.setText('↙ Dock back' if detached else '↗ Detach')
        self._detach_button.setToolTip('Dock the Aircraft panel in the main workspace' if detached
                                      else 'Float the Aircraft panel in a separate window')
        self._detach_action.setChecked(bool(detached))

    def _save_aircraft_geometry(self):
        if self.aircraft_dock is not None and self.aircraft_dock.isFloating():
            self._ui_settings.setValue('airspace/detachedGeometry', self.aircraft_dock.saveGeometry())
            self._ui_settings.setValue('airspace/detachedScreen', self.aircraft_dock.screen().name())

    def _populate_screen_menu(self):
        self._screen_menu.clear()
        for number, screen in enumerate(QApplication.screens(), 1):
            area = screen.geometry()
            action = self._screen_menu.addAction(f'Monitor {number}: {screen.name()} ({area.width()} × {area.height()})')
            action.setCheckable(True)
            action.setChecked(self.aircraft_dock.isFloating() and self.aircraft_dock.screen() is screen)
            action.triggered.connect(lambda checked=False, target=screen: self._move_aircraft_to_screen(target))

    def _move_aircraft_to_screen(self, screen):
        window = self.aircraft_dock
        if window is None or not window.isFloating() or screen not in QApplication.screens():
            return
        fullscreen, maximised = window.isFullScreen(), window.isMaximized()
        frame = window.normalGeometry() if fullscreen or maximised else window.frameGeometry()
        window.showNormal()
        area = screen.availableGeometry()
        width = min(frame.width(), area.width())
        height = min(frame.height(), area.height())
        target = QRect(area.center().x() - width // 2, area.center().y() - height // 2,
                       width, height)
        self._set_dock_screen(window, screen)
        self._set_dock_frame_geometry(window, target)
        if fullscreen:
            window.showFullScreen()
        elif maximised:
            window.showMaximized()
        window.raise_()
        window.activateWindow()

    def _screen_removed(self, screen):
        remaining = [item for item in QApplication.screens() if item is not screen]
        if not remaining:
            if self.aircraft_dock.isFloating():
                self._set_list_detached(False)
            if self.details_dock.isFloating():
                self._set_details_detached(False)
            for dock in self._workspace_docks():
                if dock.isFloating():
                    dock.setFloating(False)
                    dock.show()
            return
        for dock in self._workspace_docks():
            if dock.isFloating():
                self._fit_details_window(dock, None, screens=remaining)
        if not self.aircraft_dock.isFloating():
            self.aircraft_window = None
        if not self.details_dock.isFloating():
            self.aircraft_details_window = None
            self.details.set_detached(False)

    def _toggle_detached_details(self):
        self._set_details_detached(not self.details_dock.isFloating())

    def _set_details_detached(self, detached, *, restore_saved_geometry=False):
        if self._closing or bool(detached) == self.details_dock.isFloating():
            return
        self.details_dock.setFloating(bool(detached))
        self.details_dock.show()
        self.aircraft_details_window = self.details_dock if detached else None
        saved_geometry = self._ui_settings.value('details/detachedGeometry')
        if detached and restore_saved_geometry and saved_geometry:
            self.details_dock.restoreGeometry(saved_geometry)
            self._fit_details_window(self.details_dock, self._saved_details_screen())
        self.details.set_detached(bool(detached))
        self._details_detached_preference = bool(detached)
        self._ui_settings.setValue('details/detached', self._details_detached_preference)
        self._ui_settings.sync()

    def _saved_details_screen(self):
        name = self._ui_settings.value('details/detachedScreen', '')
        return next((screen for screen in QApplication.screens() if screen.name() == name),
                    QApplication.primaryScreen())

    def _saved_details_screen_for(self, key):
        name = self._ui_settings.value(f'{key}/detachedScreen', '')
        return next((screen for screen in QApplication.screens() if screen.name() == name),
                    QApplication.primaryScreen())

    @staticmethod
    def _normalise_dock_frame(frame: QRect, screens, preferred_name=''):
        screens = list(screens or [])
        if not screens:
            return frame, None
        containing = next((item for item in screens if item.availableGeometry().contains(frame.center())), None)
        if containing is not None:
            return frame, containing
        intersecting = next((item for item in screens if item.availableGeometry().intersects(frame)), None)
        if intersecting is not None:
            return frame, intersecting
        preferred = next((item for item in screens if item.name() == preferred_name), None)
        primary = QApplication.primaryScreen()
        target = preferred or (primary if primary in screens else screens[0])
        area = target.availableGeometry()
        width = min(max(1, frame.width()), area.width())
        height = min(max(1, frame.height()), area.height())
        left = max(area.left(), min(frame.left(), area.right() - width + 1))
        top = max(area.top(), min(frame.top(), area.bottom() - height + 1))
        return QRect(left, top, width, height), target

    @staticmethod
    def _set_dock_screen(window, screen):
        handle = window.windowHandle()
        if screen is not None and handle is not None and handle.screen() is not screen:
            handle.setScreen(screen)

    @staticmethod
    def _set_dock_frame_geometry(window, frame):
        handle = window.windowHandle()
        margins = handle.frameMargins() if handle is not None else None
        if margins is None:
            left = top = right = bottom = 0
        else:
            left, top = margins.left(), margins.top()
            right, bottom = margins.right(), margins.bottom()
        width = max(1, frame.width() - left - right)
        height = max(1, frame.height() - top - bottom)
        window.setGeometry(QRect(frame.left() + left, frame.top() + top, width, height))

    @staticmethod
    def _fit_details_window(window, screen, *, screens=None):
        connected = list(screens if screens is not None else QApplication.screens())
        preferred_name = screen.name() if screen is not None else ''
        frame, target = OmniRadarWindow._normalise_dock_frame(
            window.frameGeometry(), connected, preferred_name)
        OmniRadarWindow._set_dock_screen(window, target)
        OmniRadarWindow._set_dock_frame_geometry(window, frame)

    def _workspace_docks(self):
        docks = (self.map_dock, self.aircraft_dock, self.details_dock,
                 self.acars_dock, self.information_dock, self.paths_dock,
                 self.ships_dock, self.messages_dock, *self.workspace_pages.docks())
        return list(dict.fromkeys(dock for dock in docks if dock is not None))

    @staticmethod
    def _dock_placement_key(dock):
        return f'workspace/docks/{dock.objectName()}'

    def _save_dock_placements(self):
        for dock in self._workspace_docks():
            if not dock.isFloating():
                continue
            key = self._dock_placement_key(dock)
            self._ui_settings.setValue(key + '/screen', dock.screen().name())
            self._ui_settings.setValue(key + '/frame', dock.frameGeometry())
            self._ui_settings.setValue(key + '/geometry', dock.saveGeometry())

    def _restore_dock_placements(self):
        for dock in self._workspace_docks():
            if not dock.isFloating():
                continue
            key = self._dock_placement_key(dock)
            saved_frame = self._ui_settings.value(key + '/frame')
            saved_screen = str(self._ui_settings.value(key + '/screen', '') or '')
            if isinstance(saved_frame, QRect):
                frame, target = self._normalise_dock_frame(
                    saved_frame, QApplication.screens(), saved_screen)
                self._set_dock_screen(dock, target)
                self._set_dock_frame_geometry(dock, frame)
            else:
                self._fit_details_window(dock, dock.screen())

    def _save_details_geometry(self):
        if self.details_dock is not None and self.details_dock.isFloating():
            self._ui_settings.setValue('details/detachedGeometry', self.details_dock.saveGeometry())
            self._ui_settings.setValue('details/detachedScreen', self.details_dock.screen().name())

    def _move_details_to_screen(self, screen):
        window = self.aircraft_details_window
        if window is None or screen not in QApplication.screens():
            return
        fullscreen, maximised = window.isFullScreen(), window.isMaximized()
        frame = window.normalGeometry() if fullscreen or maximised else window.frameGeometry()
        window.showNormal()
        area = screen.availableGeometry()
        width = min(frame.width(), area.width())
        height = min(frame.height(), area.height())
        target = QRect(area.center().x() - width // 2, area.center().y() - height // 2,
                       width, height)
        self._set_dock_screen(window, screen)
        self._set_dock_frame_geometry(window, target)
        if fullscreen:
            window.showFullScreen()
        elif maximised:
            window.showMaximized()
        else:
            window.show()

    def _details_screen_geometry_changed(self, _geometry):
        for dock in self._workspace_docks():
            if dock is not None and dock.isFloating():
                self._fit_details_window(dock, None)

    def _aircraft_dock_visibility_changed(self, visible):
        if not visible and self.aircraft_dock.isFloating():
            self.aircraft_dock.setFloating(False)
            self.aircraft_window = None
        self._list_collapsed = not visible
        if hasattr(self, '_table_action'):
            self._table_action.setChecked(visible)
        if hasattr(self, 'map'):
            self.map.list_button.setChecked(visible)

    def _acars_dock_visibility_changed(self, visible):
        if visible:
            self._refresh_acars_feed()

    def _show_marine(self, panel: QDockWidget) -> None:
        panel.show()
        panel.raise_()
        panel.widget().setFocus()

    def _marine_visibility(self, visible: bool) -> None:
        if visible:
            self._refresh_marine()

    def _change_traffic(self) -> None:
        mode = self.traffic.currentData()
        self.map.set_shipping(mode, self._marine_feed.get('tracks', []))
        if mode != 'air' and self.isVisible():
            self._show_marine(self.ships_dock)
        self._refresh_marine()

    def _select_ship(self, identity: str) -> None:
        self.map.canvas.selected_ship = identity
        self.map.canvas.update()
        self._show_marine(self.ships_dock)
        self.ships.highlight(identity)

    def _locate_ship(self, identity: str) -> None:
        if self.traffic.currentData() == 'air':
            self.traffic.setCurrentIndex(self.traffic.findData('both'))
        for row in self.map.canvas.ships:
            if row['mmsi'] == identity:
                self._show_airspace()
                self.map.canvas.selected_ship = identity
                self.map.canvas.set_center(row['latitude'], row['longitude'])
                return

    def _marine_settings(self) -> None:
        self.show_page('marine')

    def _refresh_marine(self) -> None:
        if self._closing:
            return
        if self.traffic.currentData() == 'air' and not (self.ships_dock.isVisible() or self.messages_dock.isVisible()):
            if self._marine_feed:
                self._render_marine({})
            return
        if self._marine_started is not None:
            if time.monotonic() - self._marine_started >= 8 and 'error' not in self._marine_feed:
                self._render_marine({'error': 'Shipping unavailable. Waiting for a new report.'})
            return
        started = time.monotonic()
        self._marine_started = started

        def received(feed, error):
            if self._marine_started != started:
                return
            self._marine_started = None
            if self._closing:
                return
            if error or time.monotonic() - started >= 8:
                self._render_marine({'error': 'Shipping unavailable. Waiting for a new report.'})
            else:
                self._render_marine(feed)

        selected = self.ships._current().get('mmsi', '')
        self.dispatcher.invoke('/api/marine' + ('?mmsi=' + selected if selected else ''), callback=received)

    def _render_marine(self, feed: dict) -> None:
        self._marine_feed = feed
        self.map.set_shipping(self.traffic.currentData(), feed.get('tracks', []))
        self.ships.set_feed(feed)
        self.messages.set_feed(feed)

    def _details_dock_visibility_changed(self, visible):
        if not visible and self.details_dock.isFloating():
            self.details_dock.setFloating(False)
            self.aircraft_details_window = None
            self._details_detached_preference = False
            self.details.set_detached(False)

    def _refresh_acars_feed(self):
        if self._closing or not self.acars_dock.isVisible() or getattr(self, '_acars_pending', False):
            return
        self._acars_pending = True
        self.dispatcher.invoke('/api/acars/feed', callback=self._acars_feed_received)

    def _acars_feed_received(self, feed, error):
        self._acars_pending = False
        if error is not None:
            self.acars_panel.set_error(str(error))
        elif feed is not None:
            self.acars_panel.set_feed(feed)

    def _select_aircraft_from_acars(self, icao):
        key = str(icao or '').strip().upper()
        if not key or not any(str(row.get('icao') or '').strip().upper() == key for row in self.rows):
            self.statusBar().showMessage('This message has no aircraft in the current received-aircraft list.', 7000)
            return
        self.map_dock.show()
        self.select_aircraft(key)
        self.details_dock.show()
        self.details_dock.raise_()

    def _find_aircraft(self):
        self.map_dock.show()
        self.aircraft_dock.show()
        if self.aircraft_dock.isFloating():
            self.aircraft_dock.raise_()
            self.aircraft_dock.activateWindow()
        self.search_box.setFocus()
        self.search_box.selectAll()

    def open_help(self):
        dialog = HelpDialog(self)
        dialog.exec()

    def copy_support(self, text):
        QApplication.clipboard().setText(text)
        self.statusBar().showMessage('Copied to clipboard. Nothing submitted.', 7000)

    @staticmethod
    def _feature_button(title,callback):
        result=QPushButton(title)
        result.clicked.connect(lambda checked=False:callback())
        return result

    def _layout_top_status(self):
        if not hasattr(self, 'top_status'):
            return
        controls = sum(button.sizeHint().width() for button in (self.traffic, self.tools_button, self.start_button, self.stop_button, self.pulse_button))
        available = max(120, self.width() - controls - 76)
        self.top_status.setMaximumWidth(available)
        self.pulse_chart.setVisible(available >= 390)
        if available >= 390:
            available -= 130
        self.top_status.setMinimumWidth(0)
        show_feed = available >= 940
        show_metrics = available >= 535
        self.feed_status.setVisible(show_feed)
        self.metrics.setVisible(show_metrics)
        self.health.setMinimumWidth(150)
        self.health.setMaximumWidth(230)
        if show_feed:
            self.metrics.setMaximumWidth(max(220, int(available * 0.33)))
            self.feed_status.setMaximumWidth(max(260, available - self.metrics.maximumWidth() - 285))
        elif show_metrics:
            self.metrics.setMaximumWidth(max(180, available - 255))
        self.top_status.updateGeometry()
        self.receiver_toolbar.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_top_status()

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, '_workspace_first_layout', False):
            QTimer.singleShot(120, self._size_first_workspace)

    def _set_list_collapsed(self, collapsed):
        self._list_collapsed = bool(collapsed)
        self.aircraft_dock.setVisible(not collapsed)
        if hasattr(self, '_table_action'):
            self._table_action.setChecked(not collapsed)
        if hasattr(self, 'map'):
            self.map.list_button.setChecked(not collapsed)

    def _toggle_list_panel(self):
        self._set_list_collapsed(not self._list_collapsed)

    def _display(self):
        return {**DISPLAY_DEFAULT, **(self.features.get('display') or {})}

    def _station(self):
        lat, lon = self.config.get('latitude'), self.config.get('longitude')
        return (lat, lon) if lat is not None and lon is not None else None

    def _search_changed(self, text):
        self._search_text = text or ''
        self._update_positions()
        self._update_table()

    def _sort_by_column(self, column):
        key = self._table_columns[column]
        if key == 'position':
            return
        if self._sort_key == key:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_key, self._sort_reverse = key, False
        self.table.horizontalHeader().setSortIndicator(
            column, Qt.SortOrder.DescendingOrder if self._sort_reverse else Qt.SortOrder.AscendingOrder)
        self._update_table()

    def _update_table_headers(self):
        metric = self._display()['units'] == 'metric'
        self.table.setHorizontalHeaderLabels([
            'Callsign', 'ICAO', 'Registration', 'Aircraft type',
            'Altitude (m)' if metric else 'Altitude (ft · FL)',
            'Speed (km/h)' if metric else 'Speed (kt)', 'Track',
            'V/S (m/s)' if metric else 'V/S (ft/min)', 'Squawk',
            'Distance (km)' if metric else 'Distance (NM)',
            'Bearing ' + bearing_suffix(self._display()), 'Seen', 'Position'])

    def _restore_ui_state(self):
        try:
            saved_view = self._ui_settings.value('airspace/view', 'atc')
            self.map.air_view = saved_view if saved_view in self.map.view_buttons else 'atc'
            self.traffic.setCurrentIndex(max(0, self.traffic.findData(self._ui_settings.value('airspace/traffic', 'air'))))
            self.map.set_view(self._ui_settings.value('airspace/sea-view', 'marine')
                              if self.traffic.currentData() == 'sea' else self.map.air_view)
            geometry = self._ui_settings.value('window/geometry')
            if geometry:
                self.restoreGeometry(geometry)
            state = self._ui_settings.value('window/state')
            workspace_saved = int(self._ui_settings.value('workspace/version', 0) or 0) >= 1
            self._legacy_workspace_state = not workspace_saved
            if state and workspace_saved:
                self.restoreState(state)
            if not workspace_saved:
                self._workspace_first_layout = True
                self.map_dock.show()
                self.aircraft_dock.show()
                self.acars_dock.show()
                self.information_dock.hide()
                self.details_dock.hide()
                self.paths_dock.hide()
                self.acars_dock.raise_()
                QTimer.singleShot(0, self._size_first_workspace)
            self.aircraft_window = self.aircraft_dock if self.aircraft_dock.isFloating() else None
            self.aircraft_details_window = self.details_dock if self.details_dock.isFloating() else None
            saved_collapsed = self._ui_settings.value('airspace/listCollapsed')
            if saved_collapsed is not None:
                self._set_list_collapsed(str(saved_collapsed).lower() in ('true', '1', 'yes'))
            else:
                self._list_collapsed = self.aircraft_dock.isHidden()
            saved_screen = self._ui_settings.value('airspace/detachedScreen', '')
            screen_available = not saved_screen or saved_screen in {s.name() for s in QApplication.screens()}
            if self.aircraft_dock.isFloating() and not screen_available:
                self.aircraft_dock.setFloating(False)
                self.aircraft_window = None
            if screen_available and str(self._ui_settings.value('airspace/listDetached', 'false')).lower() == 'true':
                self._set_list_detached(True, restore_saved_geometry=not workspace_saved)
            self._details_detached_preference = str(
                self._ui_settings.value('details/detached', 'false')).lower() == 'true'
            self.map.list_button.setChecked(not self._list_collapsed)
            self._table_action.setChecked(not self._list_collapsed)
            self._restore_dock_placements()
            self._fullscreen_action.setChecked(self.isFullScreen())
        except Exception:
            pass  # a corrupt UI preference must never block startup

    def _size_first_workspace(self):
        if self._closing or not self.isVisible() or not getattr(self, '_workspace_first_layout', False):
            return
        if self.map_dock.isFloating() or self.aircraft_dock.isFloating():
            self._workspace_first_layout = False
            return
        available_height = max(480, self.height() - self.receiver_toolbar.height() - 100)
        self.resizeDocks(
            [self.map_dock, self.aircraft_dock],
            [round(available_height * 0.66), round(available_height * 0.34)],
            Qt.Orientation.Vertical,
        )
        available_width = max(760, self.width() - 360)
        self.resizeDocks(
            [self.map_dock, self.acars_dock],
            [available_width, 360],
            Qt.Orientation.Horizontal,
        )
        self._workspace_first_layout = False

    def _save_ui_state(self):
        try:
            self._ui_settings.setValue('window/geometry', self.saveGeometry())
            self._ui_settings.setValue('window/state', self.saveState())
            self._ui_settings.setValue('workspace/version', 1)
            self._ui_settings.setValue('airspace/view', self.map.air_view)
            if self.traffic.currentData() == 'sea':
                self._ui_settings.setValue('airspace/sea-view', self.map.canvas.view_mode)
            self._ui_settings.setValue('airspace/traffic', self.traffic.currentData())
            self._save_dock_placements()
            self._ui_settings.setValue('airspace/listCollapsed', bool(self._list_collapsed))
            self._ui_settings.setValue('airspace/listDetached', self.aircraft_dock.isFloating())
            self._save_aircraft_geometry()
            self._ui_settings.setValue('details/detached', self._details_detached_preference)
            self._save_details_geometry()
            self._ui_settings.sync()
        except Exception:
            pass

    def _features_changed(self,config):
        self.features=config
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear();self.preset_combo.addItem('All aircraft',None)
        if config['filter_enabled']:
            self.preset_combo.addItem('Current custom filter',config['filter'])
            self.preset_combo.setCurrentIndex(1)
        for preset in config['presets']:
            self.preset_combo.addItem(preset['name'],preset['filter'])
        self.preset_combo.blockSignals(False)
        self._sync_airports_context()
        self._sync_display_controls()
        self._update_table_headers()
        if self.selected and self.selected not in {r['icao'] for r in self.visible_rows()}:
            self.clear_selection()
        self._update_positions();self._update_table()

    def _sync_display_controls(self):
        display = self._display()
        self.map.set_display(display)
        paths_on = bool(display.get('airport_paths', False))
        self._paths_action.setChecked(paths_on)
        self.paths_dock.setVisible(paths_on)
        self.weather_card.set_units(display.get('units', 'aviation'))
        self.weather_card.set_playback(self.config.get('receiver') == 'iq-file')
        self._weather_action.setChecked(bool(display.get('weather_card', False)))
        self.weather_card.setVisible(self._weather_action.isChecked())
        self._waypoints_action.setChecked(bool(display.get('aviation_waypoints', False)))
        self._follow_action.setChecked(bool(display.get('follow_selected', False)))
        if paths_on:
            self._ensure_default_airport_enabled()
            self._fetch_enabled_airport_paths(force=False)
        self._push_airport_paths_to_map()
        self.map.refresh_overlays()

    def _save_display_change(self, updates: dict, *, pending_message: str, on_saved=None):
        if not self.feature_model:
            self.features['display'] = {**self._display(), **updates}
            self._sync_display_controls()
            if on_saved is not None:
                on_saved()
            return
        if (not self.feature_model.loaded or self.feature_model.pending or
                self.feature_preferences.has_unsaved_changes()):
            self._sync_display_controls()
            self.statusBar().showMessage(pending_message, 10000)
            return
        display = {**self._display(), **updates}
        self.feature_model.save({'display': display}, on_saved=on_saved)
        self._sync_display_controls()

    def _toggle_airport_paths(self, enabled: bool):
        flag = bool(enabled)
        def saved():
            if self.feature_model:
                self.feature_preferences.display_airport_paths.setChecked(flag)
        self._save_display_change(
            {'airport_paths': flag},
            pending_message='Save pending display/settings changes before toggling airport flight paths.',
            on_saved=saved,
        )

    def _toggle_weather_card(self, enabled: bool):
        flag = bool(enabled)
        def saved():
            if self.feature_model:
                self.feature_preferences.display_weather_card.setChecked(flag)
        self._save_display_change(
            {'weather_card': flag},
            pending_message='Save pending display/settings changes before toggling the weather card.',
            on_saved=saved,
        )

    def _apply_weather_wind_flow(self, code: str, wind_code: str):
        code = str(code or '').strip().upper()
        wind_code = str(wind_code or '').strip().upper()
        if not code or not wind_code:
            return
        state = self._airport_path_state(code)
        state['enabled'] = True
        state['filter_mode'] = 'wind'
        state['wind'] = wind_code
        self._selected_path_airport = code
        self._save_airport_path_state()
        self._refresh_paths_airport_combo()
        self._sync_paths_panel_controls()
        if not self._display().get('airport_paths', False):
            self._toggle_airport_paths(True)
        else:
            self._fetch_airport_paths(code, force=False)
            self._push_airport_paths_to_map()
            self._update_paths_status()

    def _build_airport_paths_panel(self):
        self.paths_panel = QFrame()
        self.paths_panel.setObjectName('overlayPanel')
        outer = QVBoxLayout(self.paths_panel)
        outer.setContentsMargins(10, 7, 10, 7)
        outer.setSpacing(5)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        title = QLabel('Airport paths')
        title.setObjectName('panelTitle')
        row1.addWidget(title)
        self.paths_airport_combo = QComboBox()
        self.paths_airport_combo.setAccessibleName('Airport for flight paths')
        self.paths_airport_combo.setMinimumContentsLength(18)
        self.paths_airport_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.paths_airport_combo.currentIndexChanged.connect(self._on_paths_airport_changed)
        row1.addWidget(self.paths_airport_combo, 2)
        self.paths_airport_enabled = QCheckBox('Show on map')
        self.paths_airport_enabled.setAccessibleName('Show flight paths for selected airport')
        self.paths_airport_enabled.setToolTip('Toggle observed flight paths on or off for this airport independently')
        self.paths_airport_enabled.toggled.connect(self._on_paths_airport_enabled_toggled)
        row1.addWidget(self.paths_airport_enabled)
        self.paths_center_button = QPushButton('Centre')
        self.paths_center_button.setAccessibleName('Centre map on selected airport')
        self.paths_center_button.setToolTip('Centre the map on this airport')
        self.paths_center_button.clicked.connect(self._center_selected_path_airport)
        row1.addWidget(self.paths_center_button)
        self.paths_hours_combo = QComboBox()
        self.paths_hours_combo.setAccessibleName('Flight path history period')
        for label_text, hours_val in (('24 h', 24), ('7 days', 168), ('30 days', 720), ('All history', 87600)):
            self.paths_hours_combo.addItem(label_text, hours_val)
        self.paths_hours_combo.setCurrentIndex(max(0, self.paths_hours_combo.findData(self._paths_hours)))
        self.paths_hours_combo.currentIndexChanged.connect(self._on_paths_hours_changed)
        row1.addWidget(self.paths_hours_combo)
        self.paths_refresh_button = QPushButton('↻')
        self.paths_refresh_button.setAccessibleName('Refresh airport flight paths')
        self.paths_refresh_button.setToolTip('Reload observed flight paths from local history')
        self.paths_refresh_button.setFixedWidth(30)
        self.paths_refresh_button.clicked.connect(lambda: self._fetch_enabled_airport_paths(force=True))
        row1.addWidget(self.paths_refresh_button)
        self.paths_add_airport_button = QPushButton('+ Airport…')
        self.paths_add_airport_button.setAccessibleName('Add monitored airport for flight paths')
        self.paths_add_airport_button.setToolTip('Add an airport from the worldwide OurAirports catalogue')
        self.paths_add_airport_button.clicked.connect(self._add_airport_from_paths)
        if not self.feature_model:
            self.paths_add_airport_button.hide()
        row1.addWidget(self.paths_add_airport_button)
        self.paths_close_button = QPushButton('×')
        self.paths_close_button.setAccessibleName('Close airport flight paths panel')
        self.paths_close_button.setToolTip('Hide airport flight paths (re-open via PTH on the right)')
        self.paths_close_button.setFixedWidth(28)
        self.paths_close_button.clicked.connect(lambda: self._toggle_airport_paths(False))
        row1.addWidget(self.paths_close_button)
        outer.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.paths_mode_combo = QComboBox()
        self.paths_mode_combo.setAccessibleName('Airport flight paths filter mode')
        for label_text, mode_key in (('All flows', 'all'), ('By runway', 'runway'), ('By wind', 'wind')):
            self.paths_mode_combo.addItem(label_text, mode_key)
        self.paths_mode_combo.currentIndexChanged.connect(self._on_paths_mode_changed)
        row2.addWidget(self.paths_mode_combo)
        self.paths_value_combo = QComboBox()
        self.paths_value_combo.setAccessibleName('Runway or wind direction selector')
        self.paths_value_combo.setMinimumWidth(190)
        self.paths_value_combo.currentIndexChanged.connect(self._on_paths_value_changed)
        self.paths_value_combo.hide()
        row2.addWidget(self.paths_value_combo, 1)
        self.paths_show_arrivals = QCheckBox('● Arrivals')
        self.paths_show_arrivals.setAccessibleName('Show arrival flight paths')
        self.paths_show_arrivals.setStyleSheet('color: #4ade80; font-weight: 600;')
        self.paths_show_arrivals.setChecked(True)
        self.paths_show_arrivals.toggled.connect(self._on_paths_kinds_changed)
        row2.addWidget(self.paths_show_arrivals)
        self.paths_show_departures = QCheckBox('● Departures')
        self.paths_show_departures.setAccessibleName('Show departure flight paths')
        self.paths_show_departures.setStyleSheet('color: #60a5fa; font-weight: 600;')
        self.paths_show_departures.setChecked(True)
        self.paths_show_departures.toggled.connect(self._on_paths_kinds_changed)
        row2.addWidget(self.paths_show_departures)
        self.paths_show_overflights = QCheckBox('● Overflights')
        self.paths_show_overflights.setAccessibleName('Show overflight tracks')
        self.paths_show_overflights.setStyleSheet('color: #cbd5e1;')
        self.paths_show_overflights.setChecked(True)
        self.paths_show_overflights.toggled.connect(self._on_paths_kinds_changed)
        row2.addWidget(self.paths_show_overflights)
        row2.addStretch(1)
        outer.addLayout(row2)

        self.paths_status = QLabel('Select an airport to show observed runway or wind flight paths.')
        self.paths_status.setObjectName('helpText')
        self.paths_status.setTextFormat(Qt.TextFormat.PlainText)
        self.paths_status.setWordWrap(True)
        outer.addWidget(self.paths_status)

        self.paths_dock = add_workspace_dock(
            self, 'Airport flight paths', 'workspace.paths', self.paths_panel,
            Qt.DockWidgetArea.RightDockWidgetArea, minimum_width=420)
        self.paths_dock.hide()

    def _load_airport_path_state(self):
        try:
            if self._airport_paths_file.is_file():
                payload = json.loads(self._airport_paths_file.read_text(encoding='utf-8'))
                if isinstance(payload, dict):
                    raw_states = payload.get('airports') or {}
                    if isinstance(raw_states, dict):
                        for code, st in raw_states.items():
                            key = str(code).strip().upper()
                            if key and isinstance(st, dict):
                                self._airport_path_states[key] = {
                                    'enabled': bool(st.get('enabled', False)),
                                    'filter_mode': st.get('filter_mode') if st.get('filter_mode') in ('all', 'runway', 'wind') else 'all',
                                    'runway': str(st.get('runway') or 'ALL').upper(),
                                    'wind': str(st.get('wind') or 'ALL').upper(),
                                    'show_arrivals': bool(st.get('show_arrivals', True)),
                                    'show_departures': bool(st.get('show_departures', True)),
                                    'show_overflights': bool(st.get('show_overflights', True)),
                                }
                    if payload.get('selected'):
                        self._selected_path_airport = str(payload['selected']).strip().upper()
                    if payload.get('hours') in (24, 168, 720, 87600):
                        self._paths_hours = int(payload['hours'])
        except (OSError, ValueError, TypeError):
            pass

    def _save_airport_path_state(self):
        try:
            payload = {
                'selected': self._selected_path_airport,
                'hours': self._paths_hours,
                'airports': self._airport_path_states,
            }
            self._airport_paths_file.write_text(json.dumps(payload, indent=2), encoding='utf-8')
        except OSError:
            pass

    def _airport_path_state(self, code: str) -> dict:
        key = str(code or '').strip().upper()
        if key not in self._airport_path_states:
            self._airport_path_states[key] = {
                'enabled': False,
                'filter_mode': 'all',
                'runway': 'ALL',
                'wind': 'ALL',
                'show_arrivals': True,
                'show_departures': True,
                'show_overflights': True,
            }
        return self._airport_path_states[key]

    def _path_airports(self) -> list[dict]:
        combined: list[dict] = []
        seen: set[str] = set()
        for apt in (self.features.get('airports') or ()):
            code = str(apt.get('code') or '').strip().upper()
            if code and code not in seen:
                seen.add(code)
                combined.append({**apt, 'code': code, 'monitored': True})
        station = self._station()
        if station is not None:
            for apt in nearest_bundled_airports(station[0], station[1], limit=8):
                code = str(apt.get('code') or '').strip().upper()
                if code and code not in seen:
                    seen.add(code)
                    combined.append({**apt, 'code': code, 'monitored': False})
        return combined

    def _sync_airports_context(self):
        airports = self._path_airports()
        self.map.set_airports(airports)
        if hasattr(self, 'weather_card'):
            self.weather_card.set_airports(airports)
        if hasattr(self, 'paths_airport_combo'):
            self._refresh_paths_airport_combo(airports)
            self._sync_paths_panel_controls()

    def _refresh_paths_airport_combo(self, airports: list[dict] | None = None):
        airports = self._path_airports() if airports is None else airports
        current = self._selected_path_airport
        self.paths_airport_combo.blockSignals(True)
        self.paths_airport_combo.clear()
        for apt in airports:
            code = apt['code']
            enabled = self._airport_path_states.get(code, {}).get('enabled', False)
            prefix = '✓ ' if enabled else '○ '
            suffix = '' if apt.get('monitored') else ' · nearby'
            self.paths_airport_combo.addItem(f"{prefix}{code} — {apt.get('name', code)}{suffix}", code)
        if airports:
            idx = self.paths_airport_combo.findData(current) if current else -1
            if idx < 0:
                idx = 0
                self._selected_path_airport = airports[0]['code']
            self.paths_airport_combo.setCurrentIndex(idx)
        else:
            self._selected_path_airport = ''
        self.paths_airport_combo.blockSignals(False)

    def _ensure_default_airport_enabled(self):
        airports = self._path_airports()
        if not airports:
            return
        if any(self._airport_path_states.get(a['code'], {}).get('enabled') for a in airports):
            return
        code = self._selected_path_airport or airports[0]['code']
        self._selected_path_airport = code
        self._airport_path_state(code)['enabled'] = True
        self._save_airport_path_state()
        self._refresh_paths_airport_combo(airports)
        self._sync_paths_panel_controls()

    def _sync_paths_panel_controls(self):
        code = self._selected_path_airport
        has_apt = bool(code)
        for widget in (self.paths_airport_enabled, self.paths_center_button, self.paths_mode_combo,
                       self.paths_show_arrivals, self.paths_show_departures, self.paths_show_overflights):
            widget.setEnabled(has_apt)
        if not has_apt:
            self.paths_value_combo.hide()
            self.paths_status.setText('Add an airport or set your antenna location to view observed airport flight paths.')
            return
        state = self._airport_path_state(code)
        for widget in (self.paths_airport_enabled, self.paths_mode_combo, self.paths_show_arrivals,
                       self.paths_show_departures, self.paths_show_overflights):
            widget.blockSignals(True)
        self.paths_airport_enabled.setChecked(state['enabled'])
        self.paths_mode_combo.setCurrentIndex(max(0, self.paths_mode_combo.findData(state['filter_mode'])))
        self.paths_show_arrivals.setChecked(state['show_arrivals'])
        self.paths_show_departures.setChecked(state['show_departures'])
        self.paths_show_overflights.setChecked(state['show_overflights'])
        for widget in (self.paths_airport_enabled, self.paths_mode_combo, self.paths_show_arrivals,
                       self.paths_show_departures, self.paths_show_overflights):
            widget.blockSignals(False)
        self._populate_paths_value_combo()
        self._update_paths_status()

    def _populate_paths_value_combo(self):
        code = self._selected_path_airport
        if not code:
            self.paths_value_combo.hide()
            return
        state = self._airport_path_state(code)
        mode = state['filter_mode']
        if mode == 'all':
            self.paths_value_combo.hide()
            return
        data = self._airport_path_data.get(code)
        ends = data.get('runway_ends') if data else airport_runways(code)[1]
        self.paths_value_combo.blockSignals(True)
        self.paths_value_combo.clear()
        if mode == 'runway':
            self.paths_value_combo.addItem('All runways', 'ALL')
            for end in ends or ():
                ident = end['ident']
                tracks = end.get('tracks')
                if tracks is not None:
                    label = f"RWY {ident} ({tracks} · {end.get('arrivals', 0)} arr, {end.get('departures', 0)} dep)"
                else:
                    label = f"RWY {ident} · {round(end['heading']):03d}°"
                self.paths_value_combo.addItem(label, ident)
            idx = self.paths_value_combo.findData(state['runway'])
            self.paths_value_combo.setCurrentIndex(max(0, idx))
        elif mode == 'wind':
            wind_counts = (data or {}).get('wind_counts') or {}
            for w_code, w_label, _deg in WIND_DIRECTIONS:
                if w_code == 'ALL':
                    self.paths_value_combo.addItem('All winds', 'ALL')
                else:
                    matched = runways_for_wind(ends or [], w_code)
                    rwy_note = f" → RWY {'/'.join(matched[:2])}" if matched else ''
                    cnt_note = f" ({wind_counts[w_code]})" if w_code in wind_counts else ''
                    self.paths_value_combo.addItem(f'{w_label}{rwy_note}{cnt_note}', w_code)
            idx = self.paths_value_combo.findData(state['wind'])
            self.paths_value_combo.setCurrentIndex(max(0, idx))
        self.paths_value_combo.blockSignals(False)
        self.paths_value_combo.show()
        self.map.refresh_overlays()

    def _on_paths_airport_changed(self):
        code = self.paths_airport_combo.currentData() or ''
        self._selected_path_airport = str(code).upper()
        self._save_airport_path_state()
        self._sync_paths_panel_controls()
        if self._selected_path_airport and self._airport_path_state(self._selected_path_airport)['enabled']:
            self._fetch_airport_paths(self._selected_path_airport, force=False)
        if hasattr(self, 'weather_card') and self._selected_path_airport:
            self.weather_card.select_airport(self._selected_path_airport)

    def _on_paths_airport_enabled_toggled(self, checked: bool):
        code = self._selected_path_airport
        if not code:
            return
        self._airport_path_state(code)['enabled'] = bool(checked)
        self._save_airport_path_state()
        self._refresh_paths_airport_combo()
        if checked and self._display().get('airport_paths', False):
            self._fetch_airport_paths(code, force=False)
        self._push_airport_paths_to_map()
        self._update_paths_status()

    def _on_paths_mode_changed(self):
        code = self._selected_path_airport
        if not code:
            return
        mode = self.paths_mode_combo.currentData() or 'all'
        self._airport_path_state(code)['filter_mode'] = mode
        self._save_airport_path_state()
        self._populate_paths_value_combo()
        self._push_airport_paths_to_map()
        self._update_paths_status()

    def _on_paths_value_changed(self):
        code = self._selected_path_airport
        if not code:
            return
        state = self._airport_path_state(code)
        val = self.paths_value_combo.currentData() or 'ALL'
        if state['filter_mode'] == 'runway':
            state['runway'] = str(val).upper()
        elif state['filter_mode'] == 'wind':
            state['wind'] = str(val).upper()
        self._save_airport_path_state()
        self._push_airport_paths_to_map()
        self._update_paths_status()

    def _on_paths_hours_changed(self):
        hours = self.paths_hours_combo.currentData()
        if hours in (24, 168, 720, 87600) and hours != self._paths_hours:
            self._paths_hours = int(hours)
            self._airport_path_data.clear()
            self._save_airport_path_state()
            self._fetch_enabled_airport_paths(force=True)

    def _on_paths_kinds_changed(self):
        code = self._selected_path_airport
        if not code:
            return
        state = self._airport_path_state(code)
        state['show_arrivals'] = self.paths_show_arrivals.isChecked()
        state['show_departures'] = self.paths_show_departures.isChecked()
        state['show_overflights'] = self.paths_show_overflights.isChecked()
        self._save_airport_path_state()
        self._push_airport_paths_to_map()
        self._update_paths_status()

    def _center_selected_path_airport(self):
        code = self._selected_path_airport
        apt = next((a for a in self._path_airports() if a['code'] == code), None)
        if apt is not None:
            self.map.canvas.set_center(apt['latitude'], apt['longitude'], zoom=11)

    def _add_airport_from_paths(self):
        if not self.feature_model:
            return
        dialog = AirportDialog(parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.airport:
            added = dialog.airport
            code = added['code'].upper()
            self._selected_path_airport = code
            self._airport_path_state(code)['enabled'] = True
            self._save_airport_path_state()
            updated = [a for a in self.feature_model.value['airports'] if a['code'].upper() != code] + [added]
            self.feature_model.save({'airports': updated}, on_saved=lambda: self._fetch_airport_paths(code, force=True))

    def _fetch_enabled_airport_paths(self, *, force: bool = False):
        if not self._display().get('airport_paths', False) or not self.feature_model:
            return
        for code, state in list(self._airport_path_states.items()):
            if state.get('enabled'):
                self._fetch_airport_paths(code, force=force)

    def _fetch_airport_paths(self, code: str, *, force: bool = False):
        code = str(code or '').strip().upper()
        if not code or not self.feature_model or self._closing:
            return
        mode = 'playback' if self.config.get('receiver') == 'iq-file' else 'live'
        existing = self._airport_path_data.get(code)
        if not force and existing and existing.get('hours') == self._paths_hours and existing.get('mode') == mode:
            self._push_airport_paths_to_map()
            self._update_paths_status()
            return
        if code in self._airport_path_inflight:
            return
        self._airport_path_inflight.add(code)
        if code == self._selected_path_airport:
            self.paths_status.setText(f'Loading observed flight paths for {code}…')
        url = f'/api/airport-paths?code={code}&hours={self._paths_hours}&mode={mode}'

        def done(value, error=None):
            self._airport_path_inflight.discard(code)
            if self._closing:
                return
            if error or not isinstance(value, dict):
                if code == self._selected_path_airport:
                    self.paths_status.setText(f'Could not load paths for {code}: {error}')
                return
            self._airport_path_data[code] = value
            self._push_airport_paths_to_map()
            if code == self._selected_path_airport:
                self._populate_paths_value_combo()
                self._update_paths_status()

        self.dispatcher.invoke(url, None, done)

    def _push_airport_paths_to_map(self):
        layers = {}
        if self._display().get('airport_paths', False):
            for code, state in self._airport_path_states.items():
                if state.get('enabled') and code in self._airport_path_data:
                    layers[code] = {'state': dict(state), 'data': self._airport_path_data[code]}
        self.map.set_airport_path_layers(layers)

    def _update_paths_status(self):
        code = self._selected_path_airport
        if not code:
            return
        state = self._airport_path_state(code)
        if not state['enabled']:
            self.paths_status.setText(f'{code} paths are toggled off. Tick "Show on map" to display observed tracks for {code}.')
            return
        if code in self._airport_path_inflight:
            self.paths_status.setText(f'Loading observed flight paths for {code}…')
            return
        data = self._airport_path_data.get(code)
        if not data:
            self.paths_status.setText(f'No loaded flight path history yet for {code}.')
            return
        ends = data.get('runway_ends') or []
        shown = [
            tr for tr in (data.get('tracks') or ())
            if track_matches_filter(
                tr,
                filter_mode=state['filter_mode'],
                runway=state['runway'],
                wind=state['wind'],
                runway_ends=ends,
                show_arrivals=state['show_arrivals'],
                show_departures=state['show_departures'],
                show_overflights=state['show_overflights'],
            )
        ]
        arr = sum(1 for t in shown if t.get('kind') == 'arrival')
        dep = sum(1 for t in shown if t.get('kind') == 'departure')
        ovf = sum(1 for t in shown if t.get('kind') == 'overflight')
        scope = 'All flows'
        if state['filter_mode'] == 'runway' and state['runway'] != 'ALL':
            scope = f"RWY {state['runway']}"
        elif state['filter_mode'] == 'wind' and state['wind'] != 'ALL':
            matched = runways_for_wind(ends, state['wind'])
            scope = f"{state['wind']} wind" + (f" (RWY {'/'.join(matched[:2])})" if matched else '')
        if not shown:
            self.paths_status.setText(f'{code} · {scope} · 0 matching tracks in selected period. Try a longer period or "All flows".')
        else:
            self.paths_status.setText(
                f'{code} · {scope} · {len(shown)} observed tracks ({arr} arr, {dep} dep, {ovf} over) · Local history only; not ATC procedures.'
            )

    def edit_filters(self):
        FilterDialog(self.feature_model,self).exec()

    def _alert_for_selection(self):
        if any(row['icao'] == self.selected for row in self.rows):
            self.alerts_page.add(self.selected)
        else:
            self.notice('Select a receiver aircraft. API-only traffic does not trigger alerts.', False)

    def _toggle_follow_selected(self, enabled):
        if not self.feature_model:
            self.features['display'] = {**self._display(), 'follow_selected': bool(enabled)}
            self._follow_action.setChecked(bool(enabled))
            if enabled and self.selected:
                self.map.focus_aircraft(self.selected)
            return
        if (not self.feature_model.loaded or self.feature_model.pending or
                self.feature_preferences.has_unsaved_changes()):
            self._follow_action.setChecked(self._display()['follow_selected'])
            self.statusBar().showMessage('Save pending display/settings changes before toggling follow mode.', 10000)
            return
        display = {**self._display(), 'follow_selected': bool(enabled)}
        def saved():
            self.feature_preferences.display_follow.setChecked(bool(enabled))
            if enabled and self.selected:
                self.map.focus_aircraft(self.selected)
        self.feature_model.save({'display': display}, on_saved=saved)
        self._follow_action.setChecked(self._display()['follow_selected'])

    def _toggle_waypoints(self, enabled):
        if (not self.feature_model or not self.feature_model.loaded or self.feature_model.pending or
                self.feature_preferences.has_unsaved_changes()):
            self.map.set_display(self._display())
            self._waypoints_action.setChecked(self._display()['aviation_waypoints'])
            self.statusBar().showMessage('Save pending display/settings changes before toggling waypoints.',10000)
            return
        display = {**self._display(), 'aviation_waypoints':bool(enabled)}
        def saved():
            self.feature_preferences.display_waypoints.setChecked(bool(enabled))
        self.feature_model.save({'display':display},on_saved=saved)
        # The controls follow the saved value when the operation completes.
        self.map.set_display(self._display())
        self._waypoints_action.setChecked(self._display()['aviation_waypoints'])

    def _open_journal(self) -> None:
        journal = self.last_status.get('station_journal')
        dialog = JournalDialog(self._current_pulse, journal, self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        destination = journal['destination'] if journal else 'logs'
        dialog.accepted.connect(partial(self._journal_destination, destination))
        dialog.open()

    def _journal_destination(self, destination: str) -> None:
        if destination == 'performance':
            self._open_receiver_view(2)
        else:
            self.show_page('receiver' if destination == 'receiver' else 'logs')

    def _show_map_mode(self, mode: str) -> None:
        self._show_airspace()
        self.map.set_view(mode)
        self.map.canvas.setFocus()

    def _open_symbol_guide(self) -> None:
        dialog = AircraftSymbolGuide(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def _station_tools(self) -> list[Tool]:
        tools = [
            Tool('Station journal', 'history changes pause reading diagnostics', self._open_journal),
            Tool('Station pulse', 'signal reception health summary', self._open_pulse),
            Tool('ATC Radar', 'air traffic control overlay default', partial(self._show_map_mode, 'atc')),
            Tool('Marine Radar', 'sea shipping AIS range rings north up', partial(self._show_map_mode, 'marine')),
            Tool('Map 3D', 'airspace altitude perspective tilt', partial(self._show_map_mode, 'map3d')),
            Tool('Find aircraft', 'callsign registration squawk icao table', self._find_aircraft),
            Tool('Aircraft symbol guide', 'key legend colour', self._open_symbol_guide),
            Tool('Aviation waypoints', 'reference navigation', self.open_waypoint_data),
            Tool('Airframes and radio sources', 'acars decoder', self.open_airframes_settings),
            Tool('USB receivers and decoders', 'multiple radios sources adsb ais rtl sdr serial air sea', self.open_receivers),
            Tool('Shipping', 'vessels ais mmsi boats sea', partial(self._show_marine, self.ships_dock)),
            Tool('Shipping messages and weather', 'safety notices ais', partial(self._show_marine, self.messages_dock)),
            Tool('Shipping connections', 'aishub udp sharing feeds api', self._marine_settings),
            Tool('Flightradar24 API settings', 'fr24 token', self.open_api_settings),
            Tool('Browse Flightradar24 API', 'fr24 catalog', self.open_api_catalog),
            Tool('API Data', 'provider feeds', self.open_api_data),
            Tool('Search help', 'support guide', self.open_help),
            Tool('Software updates', 'version release', self.open_updates),
        ]
        for index, title in enumerate(ReceiverViewsDialog.TITLES):
            tools.append(Tool(title, 'receiver', partial(self._open_receiver_view, index)))
        for key, title, terms in (
            ('receiver', 'Receiver settings', 'input usb antenna tuner'),
            ('settings', 'Data settings', 'network ports files'),
            ('providers', 'Data sharing', 'settings websites feeds partners'),
            ('sharing', 'Flightradar24 sharing', 'fr24 upload'),
            ('planefinder', 'Plane Finder sharing', 'upload'),
            ('flightaware', 'FlightAware sharing', 'piaware beast upload'),
            ('opensky', 'OpenSky Network sharing', 'beast upload'),
            ('airframes', 'Airframes sharing', 'upload account'),
            ('logs', 'Logs and diagnostics', 'troubleshoot errors'),
        ):
            tools.append(Tool(title, terms, partial(self.show_page, key)))
        for partner in PARTNERS:
            tools.append(Tool(partner + ' sharing', 'marine ais partner', partial(self.show_page, partner)))
        if self.feature_model:
            tools.extend((Tool('Aircraft filters', 'search presets', self.edit_filters),
                          Tool('Ship alerts', 'ais mmsi safety notifications', partial(self._show_alerts, True)),
                          Tool('Reception statistics', 'history', partial(self.show_page, 'Statistics')),
                          Tool('Alerts', 'notifications watches', partial(self.show_page, 'Alerts')),
                          Tool('Display, storage and alerts', 'settings flash units labels', partial(self.show_page, 'features'))))
        return tools

    def _find_tool(self) -> None:
        dialog = ToolFinder(self._station_tools(), self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()
        dialog.query.setFocus()

    def _open_pulse(self):
        if self.pulse_dialog is None:
            self.pulse_dialog = PulseDialog(self)
            self.pulse_dialog.performanceRequested.connect(lambda: self._open_receiver_view(2))
            self.pulse_dialog.journalRequested.connect(self._open_journal)
        self.pulse_dialog.update_pulse(self._current_pulse)
        self.pulse_dialog.show()
        self.pulse_dialog.raise_()
        self.pulse_dialog.activateWindow()

    def _update_pulse(self, pulse):
        self._current_pulse = pulse
        self.pulse_chart.set_counts(pulse['counts'] if pulse else [])
        self.pulse_button.setAccessibleDescription(pulse['summary'] if pulse else 'Status unavailable')
        self.health.setToolTip(pulse['guidance'] if pulse else 'The last map view may be out of date.')
        colour = pulse_colour(pulse['state'] if pulse else 'unknown')
        if self.health.property('colour') != colour:
            self.health.setProperty('colour', colour)
            self.health.setStyleSheet(f'color: {colour}; background: transparent;')
        if self.pulse_dialog is not None and self.pulse_dialog.isVisible():
            self.pulse_dialog.update_pulse(pulse)

    def _open_receiver_view(self, index):
        if self.receiver_views is None:
            self.receiver_views = ReceiverViewsDialog(self.dispatcher.invoke, self)
            self.receiver_views.aircraftSelected.connect(self.select_aircraft)
        view = self.receiver_views
        view.tabs.setCurrentIndex(index)
        view.show()
        view.raise_()
        view.activateWindow()
        view.update_receiver(self.last_status, self.config, self.selected)

    def _load_aircraft_photo(self, icao, registration, sequence):
        self._load_aircraft_photo_provider(icao, registration, 'planefinder', sequence)

    def _load_aircraft_photo_provider(self, icao, registration, provider, sequence):
        def received(result, error=None):
            if not self._closing:
                self.details.setPhotoResult(icao, registration, sequence, result, str(error or ''), provider)
        self.dispatcher.invoke(f'/api/aircraft/{icao}/photo',
                               {'registration': registration, 'provider': provider}, received)

    def open_waypoint_data(self):
        dialog = WaypointDialog(self.waypoint_store,self)
        dialog.catalogChanged.connect(self.map.set_waypoint_catalog)
        dialog.exec()

    def _settings_parent(self):
        if self.api_data_dialog is not None and self.api_data_dialog.isVisible():
            return self.api_data_dialog
        return self.settings_window if self.settings_window.isVisible() else self

    def _make_fr24_dialog(self):
        return Fr24Dialog(self.fr24_overlay, self._settings_parent(), bounds_provider=self.map.visible_bounds)

    def open_api_settings(self):
        if not self._closing:
            dialog = self._make_fr24_dialog()
            dialog.finished.connect(dialog.deleteLater)
            dialog.finished.connect(lambda: self.poll() if not self._closing else None)
            dialog.open()

    def open_api_data(self):
        if self._closing:
            return
        if self.api_data_dialog is not None:
            self.api_data_dialog.open()
            self.api_data_dialog.raise_()
            self.api_data_dialog.activateWindow()
            return
        dialog = ApiDataDialog(self.dispatcher.invoke, self._settings_parent(),
                               bounds_provider=self.map.visible_bounds)
        dialog.openAirframesRequested.connect(self.open_airframes_settings)
        dialog.openFr24Requested.connect(self.open_api_settings)
        dialog.inspectResultRequested.connect(self._show_api_data_inspection)
        dialog.finished.connect(lambda _result: setattr(self, 'api_data_dialog', None))
        dialog.finished.connect(dialog.deleteLater)
        self.api_data_dialog = dialog
        dialog.open()

    def _show_api_data_inspection(self, detail):
        if self._closing or not isinstance(detail, dict):
            return
        if self.settings_window.isVisible():
            self.settings_window.close()
        self.dispatcher.cancel_queued_photo()
        self.dispatcher.cancel_queued_enrichment()
        self._enrichment_generation += 1
        self._enrichment_pending = False
        self._enrichment_icao = ''
        self._enrichment_revision = None
        self._enrichment_requested_icao = ''
        self._api_details_active = True
        self.details.set_detail(detail, 'api-data')
        self.details_panel.show()
        self.details_dock.show()
        self.details_dock.raise_()
        self.map.refresh_overlays()
        if self._details_detached_preference and self.aircraft_details_window is None:
            self._set_details_detached(
                True, restore_saved_geometry=getattr(self, '_legacy_workspace_state', False))
        elif self.aircraft_details_window is not None:
            self.aircraft_details_window.show()

    def _make_fr24_catalog_dialog(self):
        return Fr24CatalogDialog(self.fr24_overlay, self, bounds_provider=self.map.visible_bounds)

    def open_api_catalog(self):
        if not self._closing and not self._browsing_api:
            dialog = self._make_fr24_catalog_dialog()
            self._browsing_api = True
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()
                self._browsing_api = False

    def open_receivers(self):
        self.open_airframes_settings(sources=True)

    def open_airframes_settings(self, *, sources=False):
        """Open Airframes lookup, feed sharing and radio-source controls."""
        if self._closing:
            return
        if self.airframes_dialog is not None and self.airframes_dialog.isVisible():
            self.airframes_dialog.tabs.setCurrentIndex(1 if sources else 0)
            self.airframes_dialog.raise_()
            self.airframes_dialog.activateWindow()
            return
        dialog = AirframesDialog(self.dispatcher.invoke, self._settings_parent())
        if sources:
            dialog.tabs.setCurrentIndex(1)
        fit_dialog(dialog, 1040, 750)
        dialog.aircraftSelected.connect(self.select_aircraft)
        self.airframes_dialog = dialog

        def finished():
            if self.airframes_dialog is dialog:
                self.airframes_dialog = None
            dialog.deleteLater()
            if not self._closing:
                self.poll()

        dialog.finished.connect(finished)
        dialog.open()

    def _refresh_visible_logs(self):
        if self.log_page.isVisible() and not self._closing:
            self.pages.refresh_logs()

    def _refresh_active_view(self):
        if self._closing:
            return
        current = self.workspace_pages.current_page()
        if current is self.log_page:
            self.pages.refresh_logs()
        elif self.feature_model and current is self.statistics_page:
            self.statistics_page.refresh()
        else:
            self.poll()

    def choose_preset(self,index):
        if not self.feature_model:
            return
        criteria=self.preset_combo.itemData(index)
        self.feature_model.save({'filter_enabled':criteria is not None,**({'filter':criteria} if criteria is not None else {})})

    def visible_rows(self):
        return self._filter_rows(self.rows if self._merged_rows is None else self._merged_rows)

    def _filter_rows(self, rows):
        if self.features.get('filter_enabled'):
            station=(self.config.get('latitude'),self.config.get('longitude'))
            rows = [r for r in rows if matches(r,self.features['filter'],station)]
        if self._search_text.strip():
            rows = [r for r in rows if quick_match(r, self._search_text)]
        return sort_rows(rows, self._sort_key, self._sort_reverse, self._station())

    def _restore_window(self):
        if self._closing:
            return
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def _build_notifications(self):
        icon = self.windowIcon()
        if icon.isNull():
            icon = create_app_icon()
            self.setWindowIcon(icon)
        menu = QMenu(self)
        menu.addAction('Show OmniRadar', self._restore_window)
        menu.addAction('Airspace', self._show_airspace)
        if self.feature_model:
            menu.addAction('Aircraft alerts', lambda: self._show_alerts(False))
            menu.addAction('Ship alerts', lambda: self._show_alerts(True))
        menu.addSeparator()
        self._tray_start_action = menu.addAction('Start receiver', lambda: self.operation('start'))
        self._tray_stop_action = menu.addAction('Stop receiver', lambda: self.operation('stop'))
        self._tray_stop_action.setEnabled(False)
        menu.addSeparator()
        menu.addAction('Quit OmniRadar', self.close)
        self._tray_menu = menu
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(icon, self)
            self.tray.setToolTip('OmniRadar')
            self.tray.setContextMenu(menu)
            self.tray.messageClicked.connect(self._open_alerts)
            self.tray.activated.connect(
                lambda reason: self._restore_window()
                if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick)
                else None
            )
            self.tray.show()

    def _show_airspace(self) -> None:
        self._restore_window()
        self.map_dock.show()
        self.map_dock.raise_()

    def _open_alerts(self):
        self._show_alerts(self._ship_notification)

    def _watch_ship(self, identity):
        self._show_alerts(True)
        self.ship_alerts.watch(identity)

    def _show_alerts(self, ships):
        if not self._closing:
            self._restore_window()
            if self.feature_model:
                self.alert_tabs.setCurrentIndex(1 if ships else 0)
                self.show_page('Alerts')

    def _test_notification(self):
        self._notify({'id':'local-test','title':'OmniRadar · TEST notification',
            'body':'Local test only. Aircraft alerts can include received identity, position, altitude, speed, squawk and time.',
            'channels':['sound','desktop'],'quiet':False})
        self.notice('Local test requested. Sound uses the system chime; desktop visibility depends on OS notification settings.',False)

    def _notify(self,event):
        if event.get('quiet'):
            return
        if 'sound' in event['channels']:
            QApplication.beep()
        if 'desktop' in event['channels']:
            self._ship_notification = 'mmsi' in event
            if self.tray and QSystemTrayIcon.supportsMessages():
                self.tray.showMessage(event['title'],event['body'],QSystemTrayIcon.MessageIcon.Information,10000)
            else:
                self.statusBar().showMessage(event['title']+' · '+event['body'].replace('\n',' · '),15000)

    def _process_alerts(self,status):
        if not self.feature_model:
            return
        self.alerts_page.update_status(status)
        ships = status.get('ship_alerts') or {}
        self.ship_alerts.update_status(ships)
        events = [*(status.get('activity') or {}).get('events', []), *ships.get('events', [])]
        for event in events:
            if event['id'] not in self._seen_alerts:
                self._seen_alerts.add(event['id'])
                if not event.get('acknowledged'):
                    self._notify(event)
        if len(self._seen_alerts)>1000:
            self._seen_alerts={event['id'] for event in events}

    def show_page(self, name):
        if name in PARTNERS or name in ('sharing', 'planefinder', 'flightaware', 'opensky', 'airframes', 'marine'):
            self.show_page('providers')
            self.pages.set_page('marine' if name in PARTNERS else name)
            if name in PARTNERS:
                self.pages.marine.select_partner(name)
            return
        if self.workspace_pages.show_page(name, self.log_page if name == 'logs' else None):
            self.information_dock.show()
            if name == 'logs':
                self.pages.refresh_logs()
            return
        self.pages.set_page(name)
        self.settings_window.present()

    def _activation(self):
        if self.instance and self.instance.activation_requested():
            if self.isMinimized():
                self.showNormal()
            self.show()
            self.raise_()
            self.activateWindow()

    def notice(self, text, error=False):
        self._poll_notice = None
        self.statusBar().showMessage(str(text), 15000)
        self.message.setText(str(text))
        self.message.setStyleSheet('color: #ffb2a8;' if error else 'color: #96d8b3;')
        self.message.setVisible(bool(text))
        if hasattr(self, 'map'):
            self.map.refresh_overlays()

    def _status_notice(self, text):
        self.notice(text, True)
        self._poll_notice = str(text)

    def _clear_status_notice(self):
        if self._poll_notice is not None and self.message.text() == self._poll_notice:
            self.message.hide()
            self.message.clear()
            if self.statusBar().currentMessage() == self._poll_notice:
                self.statusBar().clearMessage()
            if hasattr(self, 'map'):
                self.map.refresh_overlays()
        self._poll_notice = None

    def _settings_changed(self, config):
        self.config = config
        self._sync_airports_context()
        self._sync_display_controls()
        self._update_positions()

    def operation(self, name):
        if self._action_pending or self._closing:
            return
        self._action_pending = True
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        self.health.setText('Receiver: starting…' if name == 'start' else 'Receiver: stopping…')
        def done(value, error=None):
            self._action_pending = False
            if self._closing:
                return
            if error:
                self.notice(str(error), True)
            if self._poll_pending:
                self._refresh_after_action = True
            else:
                self.poll()
        self.dispatcher.invoke('/api/' + name, {}, done)

    def _status_unavailable(self, reason):
        self._status_missing = True
        self.last_status = {}
        self.rows = []
        self.planefinder_warning.hide()
        self._status_notice('Receiver status unavailable: ' + str(reason))
        self._update_pulse(None)
        self.metrics.setText('Receiver status unavailable')
        self.metrics.setToolTip(self.metrics.text())
        self.feed_status.setText('Upload status unavailable')
        self.feed_status.setToolTip(self.feed_status.text())
        if self.tray:
            self.tray.setToolTip('OmniRadar · Status unavailable')
        self.health.setText('Receiver status unavailable')
        if self.receiver_views is not None and self.receiver_views.isVisible():
            self.receiver_views.update_receiver({}, self.config, self.selected)
        if self.details.snapshot.get('source') != 'fr24-api':
            self.details.set_error(str(reason))

    def poll(self):
        if self._closing:
            return
        self._refresh_marine()
        if self.config.get('receiver') != 'iq-file' and not self._browsing_api:
            self.fr24_overlay.tick()
            tick_api_data = getattr(self.receiver, 'tick_api_data', None)
            if callable(tick_api_data):
                tick_api_data()
        if self._poll_pending:
            if self._current_pulse is not None and time.monotonic() - self._poll_started >= 8:
                self._status_unavailable('No update in eight seconds. Waiting for a fresh report.')
            self._refresh_airspace()
            return
        self._poll_pending = True
        self._poll_started = time.monotonic()
        def done(status, error=None):
            self._poll_pending = False
            if self._closing:
                return
            if self._refresh_after_action:
                self._refresh_after_action = False
                self.poll()
                return
            if error:
                self._status_unavailable(error)
                self._refresh_airspace()
                return
            self._clear_status_notice()
            self._status_missing = False
            self.last_status = status
            sharing = status.get('planefinder') or {}
            self.planefinder_warning.setVisible(bool(sharing.get('enabled') and
                (sharing.get('state') == 'rejected' or sharing.get('error_cause') == 'checking_station')))
            self.planefinder_warning.setToolTip(sharing.get('message', ''))
            self.planefinder_warning.setAccessibleDescription(sharing.get('message', ''))
            self.rows = status.get('aircraft', [])
            state = status.get('state', 'stopped')
            playback = status.get('input', self.config.get('receiver')) == 'iq-file'
            pulse = status.get('reception')
            self._update_pulse(pulse)
            if pulse and state == 'receiving' and not playback:
                age = pulse['age_seconds']
                self.health.setText(pulse['label'] + (f' · {age:g} s ago' if age is not None else ''))
            else:
                self.health.setText('Receiver: ' + state + (' · Recorded playback' if playback else ''))
            running = state in ('starting', 'receiving', 'reconnecting')
            self.start_button.setEnabled(not running and not self._action_pending)
            self.stop_button.setEnabled(running and not self._action_pending)
            if hasattr(self, '_tray_start_action'):
                self._tray_start_action.setEnabled(not running and not self._action_pending)
                self._tray_stop_action.setEnabled(running and not self._action_pending)
            if self.tray:
                self.tray.setToolTip('OmniRadar · ' + (pulse['summary'] if pulse else state.capitalize()))
            positioned = sum(r.get('latitude') is not None and r.get('longitude') is not None for r in self.rows)
            station = self._station()
            ranges = [result[0] for row in self.rows if (result := distance_bearing(station, row))] if station else []
            emergencies = sum(1 for r in self.rows if is_emergency(r))
            extra = (f"  ·  Max range {format_distance(max(ranges), self._display()['units'])}" if ranges else '') + (f"  ·  ⚠ {emergencies} emergency squawk" if emergencies else '')
            rate = status.get('messages_per_second', 0)
            self.metrics.setText(f'{len(self.rows)} aircraft  ·  {positioned} located  ·  {rate:g}/s')
            self.metrics.setToolTip(self.metrics.text() + f" · {status.get('messages', 0):,} messages" + extra + ' · Receiver only; excludes Flightradar24 API data.')
            if pulse and pulse['mode'] == 'snapshot':
                self.metrics.setText(f"{pulse['tracked']} aircraft · {pulse['positioned']} located · Snapshot")
                self.metrics.setToolTip(pulse['summary'])
            feeder = status.get('feeder') or {}
            monitor = feeder.get('monitor') or {}
            mlat = (monitor.get('mlat_status') or monitor.get('mlat-status') or
                    {'YES': 'Active', 'NO': 'Not active', 'NOT-PERMITTED': 'Not permitted by service'}.get(monitor.get('mlat-ok', '')) or
                    monitor.get('mlat_problem') or ('Awaiting service status' if self.config.get('mlat') else 'Off'))
            upload = ('Disabled (recorded playback)' if playback else 'Disabled' if not self.config.get('feed_enabled') else
                      monitor.get('feed_status') or monitor.get('feed-status') or 'Not confirmed')
            transmission = 'No transmission reported'
            try:
                sent_at = float(monitor.get('feed_last_ac_sent_time', 0))
                sent = float(monitor.get('feed_last_ac_sent_num', -1))
                if math.isfinite(sent_at) and sent_at > 0 and math.isfinite(sent) and sent >= 0:
                    age = max(0, int(time.time() - sent_at))
                    transmission = f'{int(sent)} aircraft in last report · {age // 60}m {age % 60}s ago'
            except (TypeError, ValueError, OverflowError):
                pass
            self.feed_status.setText(f'Upload: {upload}  ·  {transmission}  ·  MLAT: {mlat}')
            self.feed_status.setToolTip(f"Flightradar24: {feeder.get('state', 'stopped')} · " + self.feed_status.text())
            self._layout_top_status()
            if status.get('error') or feeder.get('error'):
                self._status_notice(status.get('error') or feeder.get('error'))
            self.pages.update_status(status)
            if self.receiver_views is not None and self.receiver_views.isVisible():
                self.receiver_views.update_receiver(status, self.config, self.selected)
            self._process_alerts(status)
            self._refresh_airspace()
        self.dispatcher.invoke('/api/status', None, done)

    def _refresh_airspace(self):
        snapshot = self.fr24_overlay.snapshot()
        playback = self.config.get('receiver') == 'iq-file'
        radarcape = (self.last_status or {}).get('radarcape') or {}
        self._radarcape_rows = merge_radarcape_display_rows(
            self.rows, radarcape, ttl=self.config.get('aircraft_ttl', 60))
        self._merged_rows = (merge_display_rows(self._radarcape_rows, snapshot)
                             if snapshot['records'] and not playback else
                             self._radarcape_rows if radarcape.get('aircraft') else None)
        status = 'API paused for recorded playback' if playback else snapshot['status']
        self.api_badge.setText('Flightradar24 · ' + status)
        self.api_badge.setToolTip('Display only · ' + status + '\nClick to change API settings.')
        self.api_badge.setVisible(snapshot['enabled'])
        self._update_positions()
        self._update_table()
        self._poll_detail()

    def _selected_display_row(self):
        return next((row for row in (self._merged_rows or self.rows)
                     if row['icao'] == self.selected), {})

    def _update_positions(self):
        conflict_enabled = self._display()['conflict_enabled']
        status = self.last_status or {}
        supplied = status.get('conflict_assessment')
        status_rows = status.get('aircraft')
        if (status_rows is self.rows
                and status.get('conflict_assessment_enabled') is conflict_enabled
                and isinstance(supplied, dict)
                and isinstance(supplied.get('alerts'), dict)):
            self.conflicts = supplied
        else:
            self.conflicts = evaluate_conflicts(self.rows, enabled=conflict_enabled)
        rows=self.visible_rows()
        self.map.update_aircraft(rows, self.config, self.selected, self.conflicts)
        if self._status_missing:
            self.map._air_summary = 'Receiver unavailable · ' + ('API positions only' if rows else 'Waiting for an update')
        flarm = (self.last_status or {}).get('flarm') or {}
        self.map.set_flarm_tracks(flarm.get('tracks', []), self.selected)
        alert = self.conflicts['alerts'].get(self.selected)
        if alert:
            self.conflict_detail.setText(alert['summary'] + '\nEstimate only · not TCAS or navigation guidance')
            self.conflict_detail.setToolTip(alert['summary'])
            self.conflict_detail.setStyleSheet('QLabel { padding: 6px; border-radius: 4px; background: '
                + ('#5a1620; color: #ffd7db' if alert['level'] == 'red' else '#514500; color: #fff2a0') + '; }')
        self.conflict_detail.setVisible(bool(alert))
        if self._display()['follow_selected'] and self.selected and not self.map.canvas.selected_ship:
            self.map.focus_aircraft(self.selected)
        if self.feature_model:
            total_rows = self.rows if self._merged_rows is None else self._merged_rows
            api_shown = sum(1 for r in rows if r.get('source') == 'fr24-api')
            api_note = f' ({api_shown} FR24 API)' if api_shown else ''
            radarcape_shown = sum(1 for r in rows if r.get('source') == 'radarcape-http')
            radarcape_note = f' ({radarcape_shown} Radarcape)' if radarcape_shown else ''
            self.filter_status.setText(f'{len(rows)} / {len(total_rows)} aircraft shown{api_note}{radarcape_note}'+(' · '+describe(self.features['filter']) if self.features['filter_enabled'] else ' · All aircraft')+(' · Find: '+self._search_text.strip() if self._search_text.strip() else ''))

    _STYLE_ROLE = int(Qt.ItemDataRole.UserRole) + 1
    _BRUSH_NONE = QBrush()
    _BRUSH_RED_BG = QBrush(QColor('#5a1620'))
    _BRUSH_RED_FG = QBrush(QColor('#ffd7db'))
    _BRUSH_YELLOW_BG = QBrush(QColor('#514500'))
    _BRUSH_YELLOW_FG = QBrush(QColor('#fff2a0'))

    def _update_table(self):
        rows = self.visible_rows()
        flarm = (self.last_status or {}).get('flarm') or {}
        now = time.time()
        rows = list(rows) + [
            {'icao': 'FLARM:' + str(track.get('id') or ''), 'source': 'flarm', '_flarm': True,
             'callsign': track.get('callsign') or track.get('registration') or 'Nearby aircraft',
             'latitude': track.get('latitude'), 'longitude': track.get('longitude'),
             'altitude': track['altitude_m'] * 3.280839895 if isinstance(track.get('altitude_m'), (int, float)) else None,
             'groundspeed': track.get('ground_speed_kts'), 'track': track.get('heading_deg'),
             'seen': max(0, now - track.get('observed_at', now)) if isinstance(track.get('observed_at'), (int, float)) else None}
            for track in flarm.get('tracks', []) if isinstance(track, dict)
            and isinstance(track.get('expires_at'), (int, float)) and track['expires_at'] > now
        ]
        display = self._display()
        units = display['units']
        station = self._station()
        playback = self.last_status.get('input', self.config.get('receiver')) == 'iq-file'
        style_role = self._STYLE_ROLE
        user_role = Qt.ItemDataRole.UserRole
        brush_none = self._BRUSH_NONE
        brush_red_bg = self._BRUSH_RED_BG
        brush_red_fg = self._BRUSH_RED_FG
        brush_yel_bg = self._BRUSH_YELLOW_BG
        brush_yel_fg = self._BRUSH_YELLOW_FG
        was_enabled = self.table.updatesEnabled()
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        try:
            if self.table.rowCount() != len(rows):
                self.table.setRowCount(len(rows))
            selected_row = None
            for index, row in enumerate(rows):
                icao = row['icao']
                result = distance_bearing(station, row)
                emergency = is_emergency(row)
                conflict = self.conflicts['alerts'].get(icao)
                if row.get('_flarm'):
                    position = 'FLARM · Nearby traffic'
                elif row.get('on_ground') is True:
                    position = 'On ground'
                elif row.get('latitude') is not None and row.get('longitude') is not None:
                    position = 'Recorded' if playback else 'Live'
                else:
                    position = 'Not received'
                if conflict:
                    position = 'Estimated conflict · ' + conflict['level']
                if row.get('source') == 'radarcape-http':
                    position = 'Radarcape · read-only data'
                elif row.get('source') == 'fr24-api':
                    position = 'On ground · FR24 API' if row.get('on_ground') is True else 'FR24 API'
                elif row.get('fr24_position'):
                    position = 'Receiver · FR24 position'
                elif 'fr24_data' in row:
                    position += ' + FR24 info'
                metadata = row.get('planefinder')
                metadata = metadata if isinstance(metadata, dict) else {}
                role = firefighting_role(row) or ''
                role_spec = FIREFIGHTING_ROLES.get(role)
                aircraft_type = str(metadata.get('type') or '—')
                if role_spec:
                    aircraft_type += ' · ' + role_spec['tag']
                values = (
                    str(row.get('callsign') or '').strip() or '—',
                    '—' if row.get('_flarm') or str(icao).startswith('FR24:') else str(icao or ''),
                    str(metadata.get('registration') or '—'),
                    aircraft_type,
                    format_altitude(row.get('altitude'), units),
                    format_speed(row.get('groundspeed'), units),
                    format_track(row.get('track')),
                    format_vertical_rate(row.get('vertical_rate'), units),
                    str(row.get('squawk') or '—'),
                    format_distance(result[0], units) if result else '—',
                    f'{display_bearing(result[1], display):03d}°' if result else '—',
                    format_seen(row.get('seen')),
                    position,
                )
                if emergency:
                    style_tag = 'emg'
                    bg_brush, fg_brush = brush_red_bg, brush_red_fg
                    base_tip = (emergency_text(row) + '. Shown as broadcast; not independently verified.'
                                + ('\n' + conflict['summary'] if conflict else ''))
                elif conflict:
                    is_red = conflict['level'] == 'red'
                    style_tag = 'red' if is_red else 'yel'
                    bg_brush = brush_red_bg if is_red else brush_yel_bg
                    fg_brush = brush_red_fg if is_red else brush_yel_fg
                    base_tip = conflict['summary'] + '\nEstimated from received data; not TCAS.'
                elif role_spec:
                    style_tag = 'role:' + role
                    bg_brush = QBrush(QColor(role_spec['fill']))
                    fg_brush = QBrush(QColor(role_spec['stroke']))
                    base_tip = f"{role_spec['label']} · {role_spec['tag']}. {role_spec['description']}"
                else:
                    style_tag = ''
                    bg_brush = fg_brush = brush_none
                    base_tip = ''
                for column, text in enumerate(values):
                    item = self.table.item(index, column)
                    if item is None:
                        item = QTableWidgetItem(text)
                        item.setData(user_role, icao)
                        item.setData(style_role, style_tag)
                        if style_tag and (not style_tag.startswith('role:') or column == 3):
                            item.setBackground(bg_brush)
                            item.setForeground(fg_brush)
                        tip = ('Great-circle distance from your antenna position.' if result and column == 9 else
                               'Initial bearing from your antenna, in your chosen north reference (Display & units).' if result and column == 10 else
                               base_tip)
                        if role_spec and column == 3:
                            tip = (tip + '\n' if tip else '') + (
                                f"{role_spec['label']} · {role_spec['tag']}. {role_spec['description']}")
                        if tip:
                            item.setToolTip(tip)
                        self.table.setItem(index, column, item)
                        continue
                    if item.text() != text:
                        item.setText(text)
                    if item.data(user_role) != icao:
                        item.setData(user_role, icao)
                    if item.data(style_role) != style_tag:
                        item.setData(style_role, style_tag)
                        if style_tag and (not style_tag.startswith('role:') or column == 3):
                            item.setBackground(bg_brush)
                            item.setForeground(fg_brush)
                        else:
                            item.setBackground(brush_none)
                            item.setForeground(brush_none)
                    tip = ('Great-circle distance from your antenna position.' if result and column == 7 else
                           'Initial bearing from your antenna, in your chosen north reference (Display & units).' if result and column == 8 else
                           base_tip)
                    if role_spec and column == 3:
                        tip = (tip + '\n' if tip else '') + (
                            f"{role_spec['label']} · {role_spec['tag']}. {role_spec['description']}")
                    if item.toolTip() != tip:
                        item.setToolTip(tip)
                if icao == self.selected:
                    selected_row = index
            if selected_row is not None:
                if self.table.currentRow() != selected_row or not self.table.selectedItems():
                    self.table.selectRow(selected_row)
            elif self.table.selectedItems():
                self.table.clearSelection()
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(was_enabled)

    def _table_selected(self):
        items = self.table.selectedItems()
        if items:
            self.select_aircraft(items[0].data(Qt.ItemDataRole.UserRole))

    def select_aircraft(self, icao):
        self.map.canvas.selected_ship = ''
        if self._closing:
            return
        if self._api_details_active:
            self._api_details_active = False
            self.details.clear()
        selection_changed = icao != self.selected
        if selection_changed:
            self.dispatcher.cancel_queued_photo()
            self.dispatcher.cancel_queued_enrichment()
            self._enrichment_generation += 1
            self._enrichment_pending = False
            self._enrichment_icao = ''
            self._enrichment_revision = None
            self._enrichment_requested_icao = (
                str(icao or "") if self._airframes_local_row(str(icao or "")) is not None else ""
            )
            self.details.clear()
        self.selected = icao
        self.details_panel.show()
        self.details_dock.show()
        self.details_dock.raise_()
        if self._details_detached_preference and self.aircraft_details_window is None:
            self._set_details_detached(
                True, restore_saved_geometry=getattr(self, '_legacy_workspace_state', False))
        elif self.aircraft_details_window is not None:
            self.aircraft_details_window.show()
        self.map.refresh_overlays()
        self._update_positions()
        self._update_table()
        self._poll_detail()

    def _poll_detail(self):
        if not self.selected or self._closing or self._api_details_active:
            return
        if self._status_missing and self._selected_display_row().get('source') != 'fr24-api':
            return
        if self.selected.startswith('FLARM:'):
            flarm = (self.last_status or {}).get('flarm') or {}
            now = time.time()
            track = next((item for item in flarm.get('tracks', []) if isinstance(item, dict)
                          and 'FLARM:' + str(item.get('id') or '') == self.selected
                          and isinstance(item.get('expires_at'), (int, float)) and item['expires_at'] > now), None)
            if track:
                self.details.set_flarm_track(track)
            else:
                self.clear_selection()
            return
        selected = self.selected
        row = self._selected_display_row()
        if row.get('source') in ('fr24-api', 'radarcape-http'):
            if self._enrichment_requested_icao == selected:
                self._enrichment_requested_icao = ''
            self.details.set_detail(row, row['source'])
            return
        if not row.get('fr24_data') and 'fr24_data' in self.details.snapshot:
            if not any(local['icao'] == selected for local in self.rows):
                self.clear_selection()
                return
            self.details.clear()
        if self._detail_pending:
            return
        self._detail_pending = True
        def done(detail, error=None):
            self._detail_pending = False
            if self._closing or self._status_missing:
                return
            if selected != self.selected:
                if self._enrichment_requested_icao == selected:
                    self._enrichment_requested_icao = ''
                self._poll_detail()
                return
            row = self._selected_display_row()
            if row.get('source') in ('fr24-api', 'radarcape-http'):
                self.details.set_detail(row, row['source'])
                return
            if error:
                if self._enrichment_requested_icao == selected:
                    self._enrichment_requested_icao = ''
                if getattr(error, 'status', None) == 404:
                    self.details.mark_lost()
                else:
                    self.details.set_error(str(error))
            else:
                if 'fr24_data' in row:
                    detail = {**detail, 'fr24_data': row['fr24_data'], 'fr24_received_at': row.get('fr24_received_at')}
                self.details.set_detail(detail, self.config.get('receiver', 'usb'))
                requested = self._enrichment_requested_icao == selected
                if requested:
                    self._enrichment_requested_icao = ''
                    if self._airframes_local_row(selected) is not None:
                        self._request_aircraft_enrichment(selected)
        self.dispatcher.invoke('/api/aircraft/' + selected, None, done)

    def _airframes_local_row(self, icao):
        """Return a fresh locally received aircraft row eligible for enrichment."""
        if not isinstance(icao, str) or not re.fullmatch(r'[0-9A-Fa-f]{6}', icao):
            return None
        if self.config.get('receiver') in ('iq-file', 'practice'):
            return None
        if self.last_status.get('input') in ('iq-file', 'practice'):
            return None
        if self.last_status.get('state') in ('stopped', 'error'):
            return None
        row = next((item for item in self.rows
                    if isinstance(item, dict) and str(item.get('icao') or '').upper() == icao.upper()), None)
        if not row or row.get('source') in ('fr24-api', 'flarm', 'practice'):
            return None
        seen = row.get('seen')
        ttl = self.config.get('aircraft_ttl', 60)
        if isinstance(seen, (int, float)) and (seen < 0 or seen > ttl):
            return None
        return row

    def _request_aircraft_enrichment(self, icao):
        """Look up Airframes data only after an explicit aircraft selection or button press."""
        if self._closing or self._airframes_local_row(icao) is None:
            return
        selected_icao = str(icao).upper()
        if self._enrichment_pending and self._enrichment_icao == selected_icao:
            return
        self._enrichment_generation += 1
        generation = self._enrichment_generation
        self._enrichment_pending = True
        self._enrichment_icao = selected_icao
        status = self.last_status.get('airframes')
        self._enrichment_revision = status.get('lookup_revision') if isinstance(status, dict) else None
        self.details.set_airframes_lookup_status(
            "Looking up aircraft identity and flight information…", pending=True, icao=selected_icao
        )

        def done(result, error=None):
            if generation != self._enrichment_generation:
                return
            self._enrichment_pending = False
            if self._closing or selected_icao != self.selected or self._airframes_local_row(selected_icao) is None:
                return
            current = self.last_status.get('airframes')
            current_revision = current.get('lookup_revision') if isinstance(current, dict) else None
            if current_revision != self._enrichment_revision:
                self.details.set_airframes_lookup_status(
                    "Airframes settings changed during this lookup. Select the aircraft to look up again.",
                    pending=False, icao=selected_icao
                )
                return
            if error:
                result = {
                    'icao': selected_icao,
                    'local': {},
                    'airframes': {'state': 'error', 'message': 'Aircraft information is temporarily unavailable.'},
                    'flight': {'state': 'error', 'message': 'Flight information is temporarily unavailable.'},
                }
            result_icao = result.get('icao') if isinstance(result, dict) else None
            if isinstance(result_icao, str) and result_icao.upper() == selected_icao:
                self.details.set_enrichment(result)
            else:
                self.details.set_airframes_lookup_status(
                    "No aircraft information was returned for this selection.", pending=False, icao=selected_icao
                )

        self.dispatcher.invoke(f'/api/aircraft/{selected_icao}/enrichment', {}, done)

    def clear_selection(self):
        self._api_details_active = False
        self.selected = ''
        self.dispatcher.cancel_queued_photo()
        self.dispatcher.cancel_queued_enrichment()
        self._enrichment_generation += 1
        self._enrichment_pending = False
        self._enrichment_icao = ''
        self._enrichment_revision = None
        self._enrichment_requested_icao = ''
        self.details.clear()
        self.details_panel.hide()
        self.details_dock.hide()
        if self.aircraft_details_window is not None:
            self.aircraft_details_window.hide()
        self.map.refresh_overlays()
        self._update_positions()
        self._update_table()

    def export_aircraft(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Export current aircraft', 'aircraft.csv', 'CSV files (*.csv)')
        if not path:
            return
        fields = [
            'icao', 'callsign', 'latitude', 'longitude', 'distance_nm', 'bearing_deg',
            'altitude', 'altitude_source', 'altitude_baro', 'altitude_gnss', 'geo_minus_baro',
            'groundspeed', 'indicated_airspeed', 'true_airspeed', 'mach',
            'track', 'true_track', 'heading', 'magnetic_heading',
            'vertical_rate', 'vr_source', 'baro_vertical_rate', 'gnss_vertical_rate', 'inertial_vertical_rate',
            'roll', 'track_rate', 'squawk', 'on_ground', 'wake_vortex', 'category', 'emergency_state',
            'flight_status_text',
            'selected_altitude', 'selected_altitude_source', 'selected_altitude_mcp', 'selected_altitude_fms',
            'selected_heading', 'baro_pressure_setting',
            'autopilot', 'vnav_mode', 'lnav_mode', 'altitude_hold_mode', 'approach_mode',
            'signal_dbfs', 'corrected_bits', 'version', 'nac_p', 'nac_v', 'sil', 'gva', 'sda', 'nic_baro',
            'tcas_operational', 'acas_operational', 'issued_ra', 'ra_active', 'ident_active', 'supported_bds',
            'wind_speed', 'wind_direction', 'static_air_temperature', 'static_pressure', 'humidity',
            'turbulence', 'wind_shear', 'microburst', 'icing', 'radio_height', 'wake_vortex_hazard',
            'data_source', 'df', 'typecode', 'subtype', 'bds', 'bds_candidates',
            'receiver_clock_ticks', 'last_raw_frame', 'messages', 'seen',
        ]
        station = self._station()
        try:
            with Path(path).open('w', encoding='utf-8-sig', newline='') as handle:
                writer = csv.DictWriter(handle, fields, extrasaction='ignore')
                writer.writeheader()
                for row in self._filter_rows(self.rows):
                    record = {}
                    for key in fields:
                        if key in row:
                            value = row[key]
                            if isinstance(value, (list, tuple)):
                                value = ', '.join(str(item) for item in value)
                            if isinstance(value, str) and value.startswith(('=', '+', '-', '@')):
                                value = "'" + value
                            record[key] = value
                    if station and ('distance_nm' not in record or 'bearing_deg' not in record):
                        result = distance_bearing(station, row)
                        if result:
                            record.setdefault('distance_nm', round(result[0], 1))
                            record.setdefault('bearing_deg', result[1])
                    writer.writerow(record)
            self.notice('Receiver aircraft exported. Flightradar24 API data is not exported.')
        except OSError as error:
            self.notice(str(error), True)

    def open_updates(self):
        if self.updater and not self._closing:
            UpdateDialog(self.updater, self).exec()

    def _update_status(self):
        updater = self.updater
        self.update_button.setText('Update available' if updater.release else 'Updates')
        self.update_button.setToolTip(updater.status)
        if updater.countdown is not None:
            self.statusBar().showMessage(updater.status)
        elif updater.release:
            self.statusBar().showMessage(updater.status, 15000)

    def _update_safe(self):
        return not (self._closing or self._action_pending or self.settings_window.isVisible() or self.pages._dirty or
                    self.pages._busy_buttons or self.pages._signup_running or
                    self.pages.key_edit.text() or self.pages.signup_answer.text() or
                    (self.feature_model and (self.feature_model.pending or
                     self.feature_preferences.has_unsaved_changes())))

    def _apply_update(self, plan):
        if not self._update_safe():
            self.updater.status = 'Save your pending settings and finish receiver operations before installing.'
            self.updater.changed.emit()
            return
        self.receiver.pending_update = plan
        self.close()

    def closeEvent(self, event):
        if self._can_close:
            if self.aircraft_window is not None:
                self.aircraft_window.hide()
            if self.aircraft_details_window is not None:
                self.aircraft_details_window.hide()
            event.accept()
            return
        event.ignore()
        if self._closing:
            return
        self._save_ui_state()
        if hasattr(self, 'weather_card'):
            self.weather_card._timer.stop()
        if self.updater:
            self.updater.timer.stop()
        self._closing = True
        if self.pulse_dialog is not None:
            self.pulse_dialog.close()
        self.timer.stop()
        self.activation_timer.stop()
        self.pages.pause_polling()
        if self.feature_model:
            self.statistics_page.closed=True
            self.statistics_page.timer.stop()
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        self.tabs.setEnabled(False)
        self.settings_window.setEnabled(False)
        if self.aircraft_window is not None:
            self.aircraft_window.setEnabled(False)
        self.health.setText('Closing · stopping receiver and sharing…')
        def done(value, error=None):
            if error:
                self._closing = False
                self.receiver.pending_update = None
                if self.updater:
                    self.updater.status = "Update cancelled because receiver shutdown failed."
                    self.updater.timer.start()
                    self.updater.changed.emit()
                self.tabs.setEnabled(True)
                self.settings_window.setEnabled(True)
                if self.aircraft_window is not None:
                    self.aircraft_window.setEnabled(True)
                self.pages.resume_polling()
                if self.feature_model:
                    self.statistics_page.closed=False
                    self.statistics_page.timer.start()
                self.notice('Could not stop all receiver components: ' + str(error) + '. Close again to retry.', True)
                self.timer.start()
                self.activation_timer.start()
                if hasattr(self, 'weather_card'):
                    self.weather_card._timer.start()
                return
            self.pages.stop_polling()
            self.settings_window.close()
            self.fr24_overlay.close()
            if hasattr(self, 'weather_card'):
                self.weather_card.finish()
            if self.updater:
                self.updater.finish()
            self.dispatcher.finish()
            self.receiver.log.close()
            if self.tray:
                self.tray.hide()
            self._can_close = True
            self.close()
        self.dispatcher.invoke('/api/shutdown', {}, done)


FlightRadarWindow = OmniRadarWindow


def apply_desktop_style(app):
    app.setApplicationName('OmniRadar')
    app.setWindowIcon(create_app_icon())
    app.setApplicationVersion(__version__)
    app.setOrganizationName('OmniRadar Community')
    app.setStyle('Fusion')
    app.setStyleSheet('''
        QMainWindow, QWidget { background: #101e2d; color: #f1f7ff; font-size: 10pt; selection-background-color: #1f4562; selection-color: white; }
        QToolBar, QMenuBar, QStatusBar { background: #081421; padding: 5px; border: none; spacing: 6px; }
        QMainWindow::separator { background: #385068; width: 5px; height: 5px; }
        QMainWindow::separator:hover { background: #70efd1; }
        QMenuBar::item:selected, QMenu::item:selected { background: #205066; }
        QToolBar#receiverControlsToolbar QPushButton, QComboBox#trafficMode { min-height: 30px; padding: 6px 10px; font-weight: 600; }
        QComboBox#trafficMode { border: 2px solid #74dfd0; color: #8af3dd; background: #102f3b; min-width: 88px; }
        QLabel#consoleTitle { font-weight: 700; font-size: 16pt; color: #8af3dd; }
        QListWidget#toolResults::item { min-height: 44px; padding-left: 12px; }
        QListWidget#toolResults::item:selected { background: #8af3dd; color: #081421; }
        QMenu { background: #162635; border: 1px solid #45647a; padding: 4px; }
        QPushButton { background: #1c374d; border: 1px solid #809cb3; border-radius: 7px; padding: 7px 12px; }
        QPushButton:hover { background: #26475e; } QPushButton:pressed { background: #122e45; }
        QPushButton:disabled { color: #718293; background: #162635; }
        QPushButton#primaryButton { background: #70efd1; color: #092822; border-color: #70efd1; font-weight: 600; }
        QPushButton#primaryButton:hover { background: #a1f7e2; color: #092822; }
        QPushButton#primaryButton:disabled { background: #233d48; color: #b6cdda; border-color: #527688; }
        QPushButton#primaryButton:focus { border: 3px solid #ffffff; background: #153f4d; color: #ffffff; }
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit { background: #081421; border: 1px solid #7895ab; border-radius: 6px; padding: 6px; }
        QPushButton:focus, QLineEdit:focus, QComboBox:focus, QComboBox#trafficMode:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus, QAbstractItemView:focus { border: 3px solid #ffda78; }
        QTabWidget::pane { border: 1px solid #30485d; border-radius: 6px; }
        QTabBar::tab { background: #162635; padding: 9px 18px; border-top-left-radius: 6px; border-top-right-radius: 6px; }
        QTabBar::tab:selected { background: #1c394f; color: #ffffff; border-bottom: 3px solid #70efd1; } QTabBar::tab:hover { background: #21394f; }
        QHeaderView::section { background: #21394f; padding: 6px; border: none; font-weight: 600; }
        QHeaderView::section:hover { background: #2c506e; }
        QTableView, QListWidget { background: #0b1826; alternate-background-color: #152b3d; gridline-color: #324b62; selection-background-color: #1c435b; selection-color: #ffffff; border-radius: 6px; }
        QGroupBox { border: 1px solid #3b5367; border-radius: 8px; margin-top: 14px; padding-top: 12px; font-weight: 600; }
        QGroupBox::title { subcontrol-origin: margin; left: 10px; } QLabel#helpText { color: #a8b9cb; }
        QLabel#metrics { font-size: 10pt; font-weight: 600; padding: 1px 2px; background: transparent; }
        QWidget#topStatus { background: transparent; }
        QLabel#feedStatus { color: #cfe0ee; padding: 1px 2px; background: transparent; }
        QLabel#mapMessage { background: rgba(13, 24, 38, 232); border: 1px solid #45647a; border-radius: 8px; padding: 6px 12px; font-weight: 600; }
        QLabel#bottomAttribution { background: transparent; padding: 2px 6px; }
        QFrame#overlayPanel { background: rgba(13, 24, 38, 232); border: 1px solid #45647a; border-radius: 10px; }
        QFrame#overlayPanel QWidget { background: transparent; }
        QFrame#overlayPanel QTableWidget { background: rgba(13, 24, 38, 235); }
        QFrame#overlayPanel QLineEdit, QFrame#overlayPanel QComboBox { background: #0b141f; }
        QLabel#panelTitle { font-size: 11pt; font-weight: 700; background: transparent; }
        QLabel#receiverStatus { font-weight: 600; color: #bfe3d8; padding: 3px 4px; }
        QLabel#mapChip { background: rgba(13, 24, 38, 215); color: #e8edf4; border: 1px solid #45647a; border-radius: 8px; padding: 4px 10px; font-weight: 600; }
        QWidget#mapControls { background: transparent; }
        QWidget#mapControls QPushButton { background: rgba(22, 38, 53, 235); font-size: 14pt; border-radius: 8px; padding: 0px; }
        QSplitter::handle { background: #30485d; } QSplitter::handle:horizontal { width: 5px; } QSplitter::handle:vertical { height: 5px; }
        QDockWidget::title { padding: 9px 12px; color: #cffbf1; background: #142c40; border-bottom: 1px solid #48637a; }
        QScrollBar:vertical, QScrollBar:horizontal { background: #0b141f; border: none; width: 12px; height: 12px; }
        QScrollBar::handle { background: #7895ab; border-radius: 6px; min-height: 32px; min-width: 32px; }
        QScrollBar::handle:hover { background: #45647a; } QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
        QCheckBox::indicator, QRadioButton::indicator { width: 16px; height: 16px; background: #0b141f; border: 1.5px solid #86a2bd; border-radius: 4px; }
        QRadioButton::indicator { border-radius: 9px; }
        QCheckBox::indicator:hover, QRadioButton::indicator:hover, QCheckBox::indicator:focus, QRadioButton::indicator:focus { border: 2px solid #79dbc8; }
        QCheckBox::indicator:checked, QRadioButton::indicator:checked { background: #2f7de1; border: 1.5px solid #9ad0ff; }
        QCheckBox::indicator:disabled, QRadioButton::indicator:disabled { background: #14202d; border: 1px solid #485d70; }
        QToolTip { background: #e8edf4; color: #14202e; border-radius: 4px; padding: 4px; }
    ''')
def run_desktop(receiver, instance=None, on_ready=None, *, start_receiver=False):
    app = QApplication.instance() or QApplication([])
    apply_desktop_style(app)
    window = OmniRadarWindow(receiver, instance)
    window.show()
    if start_receiver and not receiver.settings.value.get('autostart_receiver'):
        QTimer.singleShot(100, lambda: window.operation('start'))
    if on_ready:
        QTimer.singleShot(0, on_ready)
    return app.exec()
