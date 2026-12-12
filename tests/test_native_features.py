"""Native feature integration, reflow and persisted receiver-independent controls."""
from __future__ import annotations
import copy
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'work/applibs'),str(ROOT/'work/desktoplibs')]
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import QCoreApplication,QEvent,Qt,QSettings
from PySide6.QtWidgets import QApplication,QDialog,QStyledItemDelegate
from frw.config import Settings
from frw.desktop import FlightRadarWindow
from frw.features import FILTER_DEFAULT
from frw.native_features import AirportDialog,RuleDialog,table,fill_table
from frw.native_map import _MapCanvas
from frw.runtime import Receiver

class NativeFeatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def wait(self,predicate,timeout=5):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            self.app.processEvents()
            if predicate():return
            time.sleep(.005)
        self.fail('Native feature operation timed out')

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='frw-native-features-')
        self.receiver=Receiver(Settings(Path(self.temp.name)),ROOT/'work/runtime')
        self.network=patch.object(_MapCanvas,'_pump_tiles');self.network.start()
        self.ui_settings=patch('frw.desktop.QSettings',return_value=QSettings(str(Path(self.temp.name)/'ui.ini'),QSettings.Format.IniFormat))
        self.ui_settings.start()
        self.window=FlightRadarWindow(self.receiver)
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.window.show()
        self.wait(lambda:self.window.feature_model.loaded and bool(self.window.last_status))
        self.window.timer.stop();self.window.activation_timer.stop()

    def tearDown(self):
        self.window.close();self.wait(lambda:self.window._can_close)
        # Await background read workers before removing the temporary database.
        self.window.dispatcher.pool.shutdown(wait=True)
        self.window.dispatcher.mutations.shutdown(wait=True)
        self.window.deleteLater();self.app.processEvents();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
        self.network.stop();self.ui_settings.stop();self.temp.cleanup()

    def test_updates_defer_for_unsaved_display_receiver_and_secret_fields(self):
        page=self.window.feature_preferences
        self.assertFalse(page.has_unsaved_changes())
        page.display_hover.setChecked(not page.display_hover.isChecked())
        self.assertTrue(page.has_unsaved_changes())
        self.assertFalse(self.window._update_safe())
        page.save_display()
        self.wait(lambda:not self.window.feature_model.pending)
        self.assertFalse(page.has_unsaved_changes())
        self.window.pages.key_edit.setText('unsaved')
        self.assertFalse(self.window._update_safe())
        self.window.pages.key_edit.clear()
        page.secrets['smtp_password'].setText('unsaved')
        self.assertFalse(self.window._update_safe())
        page.secrets['smtp_password'].clear()
        self.window.pages._dirty.add('device')
        self.assertFalse(self.window._update_safe())

    def test_filter_updates_all_airspace_views_and_persists_without_radio_mutation(self):
        self.window._set_list_detached(True)
        self.window.rows=[{'icao':'ABC123','callsign':'ONE','altitude':1000,'latitude':0,'longitude':0},
                          {'icao':'ABC124','callsign':'TWO','altitude':2000,'latitude':1,'longitude':1}]
        before=copy.deepcopy(self.receiver.settings.value)
        self.window.feature_model.save({'filter_enabled':True,'filter':{**FILTER_DEFAULT,'altitude_max':1500}})
        self.wait(lambda:not self.window.feature_model.pending)
        self.assertEqual(self.window.table.rowCount(),1)
        self.assertEqual([r['icao'] for r in self.window.map.canvas.rows],['ABC123'])
        self.assertEqual([r['icao'] for r in self.window.map.canvas.rows],['ABC123'])
        self.assertEqual(self.receiver.settings.value,before)
        self.assertTrue((Path(self.temp.name)/'features.json').exists())
        self.window.feature_model.save({'filter_enabled':False})
        self.wait(lambda:not self.window.feature_model.pending)
        self.assertEqual(self.window.table.rowCount(),2)
        self.window._set_list_detached(False)

    def test_statistics_received_counts_airport_reference_and_empty_recovery(self):
        now=time.time()
        config=self.receiver.activity.settings.value
        airport={'code':'TEST','name':'Test reference','latitude':0,'longitude':0,'radius_nm':5}
        config={**config,'airports':[airport]}
        self.receiver.activity.save(config)
        self.receiver.activity.store.write([(now,'live',{'icao':'ABC123','callsign':'TEST','altitude':0,'groundspeed':0,'latitude':0,'longitude':0,'data_source':'ADS-B'})],[],config,(0,0))
        page=self.window.statistics_page
        self.window.tabs.setCurrentWidget(page)
        self.wait(lambda:bool(page.report) and not page.pending)
        self.assertEqual(page.report['summary']['messages'],1)
        self.assertEqual(page.encounters.rowCount(),1)
        self.assertEqual(page.airports.rowCount(),1)
        self.assertTrue(page.traffic.points)
        page.mode.setCurrentIndex(1)
        self.wait(lambda:not page.pending and page.report.get('mode')=='playback')
        self.assertEqual(page.report['summary']['messages'],0)
        self.assertEqual(page.encounters.rowCount(),0)

    def test_statistics_and_logs_navigate_and_refresh_when_detached(self):
        stats = self.window.statistics_page
        self.window.information_dock.hide()
        self.window.show_page('Statistics')
        self.app.processEvents()
        self.assertFalse(self.window.information_dock.isHidden())
        self.assertIs(self.window.workspace_pages.current_page(), stats)

        stats_id = self.window.workspace_pages._by_page[stats]['id']
        self.assertTrue(self.window.workspace_pages.detach(stats_id))
        self.assertIsNotNone(self.window.workspace_pages.dock_for(stats))
        with patch.object(stats, 'refresh') as refresh:
            self.window._refresh_active_view()
            refresh.assert_called_once_with()

        logs = self.window.log_page
        self.window.show_page('logs')
        self.app.processEvents()
        self.assertFalse(self.window.information_dock.isHidden())
        self.assertIs(self.window.workspace_pages.current_page(), logs)
        log_id = self.window.workspace_pages._by_page[logs]['id']
        self.assertTrue(self.window.workspace_pages.detach(log_id))
        self.assertIsNotNone(self.window.workspace_pages.dock_for(logs))
        self.assertIs(self.window.workspace_pages.current_page(), logs)
        with patch.object(self.window.pages, 'refresh_logs') as refresh_logs:
            self.window._refresh_active_view()
            refresh_logs.assert_called_once_with()

    def test_rule_dialog_preserves_zero_limits_and_requires_a_condition(self):
        dialog=RuleDialog(parent=self.window)
        dialog.save()
        self.assertNotEqual(dialog.result(),QDialog.DialogCode.Accepted)
        dialog.editor.controls['altitude_max'].setText('0')
        dialog.save()
        self.assertEqual(dialog.result(),QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.rule['filter']['altitude_max'],0)
        dialog.deleteLater()

    def test_local_notifications_deduplicate_and_quiet_hours_suppress_sound(self):
        event={'id':'example-event','title':'TEST','body':'Fixture','channels':['sound','desktop'],'quiet':False,'time':time.time(),'rule':'TEST','callsign':'','icao':'ABC123','mode':'playback','delivery':'Saved in app'}
        with patch.object(self.window,'_notify') as notify:
            self.window._process_alerts({'activity':{'events':[event]}})
            self.window._process_alerts({'activity':{'events':[event]}})
            notify.assert_called_once_with(event)
        self.assertEqual(self.window.alerts_page.recent.item(0,2).text(),'ABC123')
        self.assertEqual(self.window.alerts_page.recent.item(0,3).text(),'Recorded playback')
        with patch('frw.desktop.QApplication.beep') as beep:
            self.window._notify({**event,'quiet':True})
            beep.assert_not_called()

    def test_airport_catalog_worldwide_search_and_manual_coordinate_validation(self):
        dialog=AirportDialog(parent=self.window)
        self.assertGreater(len(dialog.catalog),5000)
        for code in ('YPAD','KJFK','EGLL','RJTT'):
            dialog.search.setText(code)
            self.assertTrue(any(a['code']==code for a in dialog.found),code)
        for key,value in {'code':'NULL','name':'Zero coordinate reference','latitude':'0','longitude':'0','radius_nm':'10'}.items():
            dialog.fields[key].setText(value)
        dialog.save()
        self.assertEqual(dialog.airport['latitude'],0)
        dialog.deleteLater()

    def test_new_screens_fit_minimum_window_and_secrets_remain_password_fields(self):
        self.window.resize(920,650)
        self.window.show_page('Alerts');self.app.processEvents()
        settings = self.window.settings_window
        self.assertTrue(settings.isWindow())
        self.assertTrue(settings.isVisible())
        self.assertEqual(settings.windowModality(), Qt.WindowModality.WindowModal)
        self.assertIs(self.window.pages.parentWidget(), settings)
        self.assertIs(self.window.pages.window(), settings)
        self.assertIsNone(self.window.pages.tabs.cornerWidget())
        self.assertFalse(self.window.information_dock.isVisible())
        self.assertLessEqual(settings.width(), settings.screen().availableGeometry().width())
        self.assertLessEqual(settings.height(), settings.screen().availableGeometry().height())
        prefs=self.window.feature_preferences
        self.window.show_page('features');self.app.processEvents()
        self.assertGreater(prefs.verticalScrollBar().maximum(),0)
        for control in prefs.secrets.values():
            self.assertEqual(control.echoMode(),control.EchoMode.Password)

    def test_settings_keep_tabs_and_close_inside_short_window(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QPushButton
        window = self.window
        window.show_page('AISHub')
        self.wait(lambda: window.pages.marine.current == 'AISHub')
        settings = window.settings_window
        close = next(button for button in settings.findChildren(QPushButton)
                     if button.text() == 'Close' and button.parentWidget() is settings)
        settings.resize(730, 525)
        self.app.processEvents()
        fitted_size = settings.size()
        self.assertLessEqual(settings.height(), 525)
        for control in (window.pages.tabs.tabBar(), window.pages.marine.save, close):
            self.assertTrue(control.isVisible())
            self.assertTrue(settings.rect().contains(control.mapTo(settings, control.rect().bottomRight())))
        window.pages.marine.host.setText('example.test')
        QTest.keyClick(settings, Qt.Key.Key_Escape)
        self.assertFalse(settings.isVisible())
        settings.present()
        self.app.processEvents()
        self.assertEqual(settings.size(), fitted_size)
        self.assertEqual(window.pages.marine.host.text(), 'example.test')
        self.assertFalse(window.information_dock.isVisible())

    def test_receiver_and_api_dialogs_belong_to_settings_when_opened_there(self):
        window = self.window
        window.show_page('receiver')
        window.open_receivers()
        self.assertIs(window.airframes_dialog.parentWidget(), window.settings_window)
        self.assertEqual(window.airframes_dialog.tabs.currentIndex(), 1)
        window.airframes_dialog.reject()
        self.assertIsNone(window.airframes_dialog)
        window.open_api_data()
        self.assertIs(window.api_data_dialog.parentWidget(), window.settings_window)
        window.open_airframes_settings()
        self.assertIs(window.airframes_dialog.parentWidget(), window.api_data_dialog)
        window.airframes_dialog.reject()
        window.api_data_dialog.reject()
        self.assertIsNone(window.api_data_dialog)
        self.assertTrue(window.settings_window.isVisible())

    def test_provider_tabs_and_ship_alerts_are_in_settings_not_the_workspace(self):
        window = self.window
        pages = window.pages
        window.show_page('planefinder')
        self.assertIs(pages.tabs.currentWidget(), pages.providers)
        self.assertIs(pages.aviation.currentWidget(), pages.pages['planefinder'])
        self.assertEqual(pages.aviation.count(), 5)
        window.show_page('flightaware')
        self.assertTrue(pages.feeder_controls.isVisible())
        window.show_page('opensky')
        self.assertTrue(pages.feeder_controls.isVisible())
        window.show_page('VesselFinder')
        self.wait(lambda: pages.marine.current == 'VesselFinder')
        self.assertEqual(pages.marine.sites.count(), 13)
        self.assertFalse(pages.marine.key.isVisible())
        pages.marine.host.setText('example.test')
        window.show_page('AISHub')
        self.assertTrue(pages.marine.hub.isVisible())
        window.show_page('VesselFinder')
        self.assertEqual(pages.marine.host.text(), 'example.test')
        window.settings_window.close()
        window._watch_ship('123456789')
        panel = window.ship_alerts
        self.wait(lambda: panel.mmsi.text() == '123456789')
        panel.enabled.setChecked(True)
        panel.save.click()
        self.wait(lambda: not panel.pending)
        self.assertEqual(self.receiver.ship_alerts.settings()['mmsi'], '123456789')
        self.assertFalse(self.window.information_dock.isVisible())

    def test_wx_uses_bottom_overlay_without_resizing_radar(self):
        panel = self.window.map
        card = self.window.weather_card
        self.assertTrue(card.isHidden())
        size = panel.canvas.size()
        panel.weather_button.click()
        self.wait(lambda: not self.window.feature_model.pending and card.isVisible())
        self.assertEqual(size, panel.canvas.size())
        self.assertIs(card.parent(), panel.canvas)
        self.assertLessEqual(abs(card.geometry().bottom() - panel.canvas.height()), 14)
        self.assertFalse(card.geometry().intersects(panel._controls.geometry()))
        card.close_button.click()
        self.wait(lambda: not self.window.feature_model.pending and card.isHidden())
        self.assertFalse(panel.weather_button.isChecked())

    def test_display_controls_persist_independently(self):
        prefs=self.window.feature_preferences
        prefs.display_labels.setCurrentIndex(prefs.display_labels.findData('custom'))
        for control in prefs.label_fields.values():control.setChecked(False)
        prefs.label_fields['icao'].setChecked(True)
        prefs.label_fields['track'].setChecked(True)
        prefs.display_hover.setChecked(False)
        prefs.display_conflict.setChecked(False)
        before=copy.deepcopy(self.window.feature_model.value)
        prefs.save_display()
        self.wait(lambda:not self.window.feature_model.pending)
        saved=self.window.feature_model.value['display']
        self.assertEqual(saved['map_labels'],'custom')
        self.assertEqual(saved['map_label_fields'],['icao','track'])
        self.assertFalse(saved['aircraft_hover']);self.assertFalse(saved['conflict_enabled'])
        self.assertEqual(self.window.feature_model.value['delivery'],before['delivery'])

    def test_waypoint_quick_toggle_persists_and_respects_pending_edits(self):
        window=self.window
        self.assertFalse(window._display()['aviation_waypoints'])
        window.map.waypoint_button.click()
        self.wait(lambda:not window.feature_model.pending)
        self.assertTrue(window._display()['aviation_waypoints'])
        self.assertTrue(window.map.waypoint_button.isChecked())
        self.assertTrue(window._waypoints_action.isChecked())
        self.assertTrue(window.feature_preferences.display_waypoints.isChecked())
        self.assertFalse(window.feature_preferences.has_unsaved_changes())
        window.feature_preferences.display_hover.setChecked(False)
        window._waypoints_action.trigger()
        self.assertTrue(window._display()['aviation_waypoints'])
        window.feature_preferences.display_hover.setChecked(True)
        window.map.waypoint_button.click()
        self.wait(lambda:not window.feature_model.pending)
        self.assertFalse(window.map.waypoint_button.isChecked())

    def test_external_feature_updates_sync_clean_preferences_without_blocking_updates(self):
        window=self.window
        prefs=window.feature_preferences
        self.assertFalse(prefs.has_unsaved_changes())
        window.feature_model.save({'retention_days':120,'display':{**window._display(),'units':'metric'}})
        self.wait(lambda:not window.feature_model.pending and window._display()['units']=='metric')
        self.assertEqual(prefs.fields['retention_days'].value(),120)
        self.assertEqual(prefs.display_units.currentData(),'metric')
        self.assertFalse(prefs.has_unsaved_changes())
        self.assertTrue(window._update_safe())
        # In-progress user edits in FeaturePreferences must still be preserved across background refreshes
        prefs.fields['retention_days'].setValue(45)
        self.assertTrue(prefs.has_unsaved_changes())
        window.feature_model.load()
        self.wait(lambda:not window.feature_model.pending)
        self.assertEqual(prefs.fields['retention_days'].value(),45)
        self.assertTrue(prefs.has_unsaved_changes())
        prefs.fields['retention_days'].setValue(120)
        self.assertFalse(prefs.has_unsaved_changes())

    def test_follow_selected_menu_toggle_centers_map_and_syncs_preferences(self):
        window=self.window
        window.rows=[{'icao':'7C0101','callsign':'QFA101','latitude':-33.86,'longitude':151.21,
                      'altitude':15000,'groundspeed':360,'track':45,'vertical_rate':0,'seen':1.0,'last_seen':1.0}]
        window._update_positions()
        window.select_aircraft('7C0101')
        window.map.canvas.set_center(0.0,0.0,zoom=6)
        center_before=(window.map.canvas.center.x(),window.map.canvas.center.y())
        self.assertFalse(window._follow_action.isChecked())
        window._follow_action.trigger()
        self.wait(lambda:not window.feature_model.pending and window._display()['follow_selected'])
        self.assertTrue(window._follow_action.isChecked())
        self.assertTrue(window.feature_preferences.display_follow.isChecked())
        self.assertFalse(window.feature_preferences.has_unsaved_changes())
        center_after=(window.map.canvas.center.x(),window.map.canvas.center.y())
        self.assertNotEqual(center_before,center_after)

    def test_airport_dialog_double_click_populates_and_accepts(self):
        from PySide6.QtWidgets import QDialog
        from frw.native_features import AirportDialog
        dialog=AirportDialog(parent=self.window)
        try:
            dialog.search.setText('YPAD')
            self.app.processEvents()
            self.assertGreaterEqual(dialog.results.count(),1)
            dialog.results.itemDoubleClicked.emit(dialog.results.item(0))
            self.assertEqual(dialog.result(),QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.airport['code'],'YPAD')
        finally:
            dialog.close()

    def test_statistics_refresh_measures_columns_once_and_preserves_cells(self):
        class CountingDelegate(QStyledItemDelegate):
            calls = 0
            def sizeHint(self, option, index):
                self.calls += 1
                return super().sizeHint(option, index)
        view = table(['Aircraft', 'Messages', 'Source', 'Date'])
        delegate = CountingDelegate(view)
        view.setItemDelegate(delegate)
        view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        view.resize(1000, 700);view.show();self.app.processEvents()
        fields = ['name', 'messages', 'source', 'stamp']
        rows = [dict(name=f'TEST{i}', messages=i, source='ADS-B', stamp='Fixture date') for i in range(100)]
        try:
            fill_table(view, rows, fields);self.app.processEvents()
            original = view.item(0, 0)
            view.selectRow(10)
            delegate.calls = 0
            fill_table(view, [{**row, 'messages':row['messages']+1} for row in rows], fields)
            self.app.processEvents()
            self.assertLess(delegate.calls, len(rows)*len(fields)*4)
            self.assertIs(view.item(0, 0), original)
            self.assertEqual(view.item(99, 1).text(), '100')
            self.assertEqual(view.currentRow(), 10)
            self.assertTrue(view.updatesEnabled())
        finally:
            view.close();view.deleteLater();self.app.processEvents()

if __name__=='__main__':unittest.main()
