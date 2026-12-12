"""Native map tests with no network calls or receiver/profile changes."""
from pathlib import Path
import os
import random
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs')]
os.environ.setdefault('QT_QPA_PLATFORM', os.environ.get('FRW_TEST_QT_PLATFORM', 'offscreen'))
try:
    from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QPointF, Qt
    from PySide6.QtGui import QColor, QHelpEvent, QMouseEvent, QPixmap
    from PySide6.QtNetwork import QNetworkReply
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel
except ImportError:
    QT_AVAILABLE = False
else:
    from frw.native_map import NativeMap, RangeRadar, _MapCanvas, _nearby, _project
    from frw.spatial import CollisionIndex
    QT_AVAILABLE = True


@unittest.skipUnless(QT_AVAILABLE, 'Install PySide6 Essentials to test native widgets')
class NativeMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.original_pump = _MapCanvas._pump_tiles
        self.no_network = patch.object(_MapCanvas, '_pump_tiles')
        self.no_network.start()
        self.addCleanup(self.no_network.stop)
        self.map = NativeMap()
        self.map.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.map.resize(900, 600)
        self.map.show()
        self.app.processEvents()

    def tearDown(self):
        self.map.close()
        self.map.deleteLater()
        self.app.processEvents()

    def test_collision_index_agrees_with_full_layout_at_edges_and_dense_clusters(self):
        class FullScan(list):
            def nearby(self, *bounds):
                return self

        randomizer = random.Random(73)
        points = [QPointF(randomizer.randrange(-40, 940), randomizer.randrange(-40, 640)) for index in range(200)]
        points.extend([QPointF(96, 64)] * 12)
        markers = FullScan((point.x()-10, point.y()-10, point.x()+10, point.y()+10) for point in points)
        indexed_markers = CollisionIndex(markers)
        for radar in (False, True):
            self.map.set_atc_radar(radar)
            original = FullScan([(-20, 0, 400, 42)])
            indexed = CollisionIndex(original)
            for point in points:
                args = point, randomizer.randint(36, 240), randomizer.randint(15, 76)
                expected = self.map.canvas._label_box(*args, original, markers)[1]
                actual = self.map.canvas._label_box(*args, indexed, indexed_markers)[1]
                self.assertEqual(actual, expected)
                original.append(expected)
                indexed.append(actual)

    def test_atc_switch_keeps_map_state_and_selectable_tracks(self):
        canvas = self.map.canvas
        self.assertTrue(canvas.atc_radar)
        self.map.map_button.click()
        self.map.update_aircraft([dict(icao='ABC001', callsign='TEST01', latitude=0, longitude=0,
                                       track=70, altitude=12800, groundspeed=213, trail=[[0, -.08]])],
                                 dict(latitude=0, longitude=0), 'ABC001')
        self.app.processEvents()
        tile = QPixmap(256, 256)
        tile.fill(QColor('#eeeeee'))
        for key in canvas._needed:
            canvas._tiles[key] = tile
        original = canvas.grab().toImage()
        before = (canvas.center, canvas.zoom, canvas.selected)
        self.assertAlmostEqual(canvas._markers[0][1].y(), canvas._screen(0, 0).y() - 32)
        self.assertEqual(canvas._hit_aircraft(canvas._markers[0][1]), 'ABC001')
        bounds = self.map.visible_bounds()
        self.assertTrue(self.map.map_button.isChecked())
        self.map.radar_button.setFocus()
        QTest.keyClick(self.map.radar_button, Qt.Key.Key_Space)
        self.assertTrue(canvas.atc_radar)
        self.assertFalse(self.map.map_button.isChecked())
        with patch('frw.native_map._plane') as plane:
            radar = canvas.grab().toImage()
            plane.assert_not_called()
        self.assertLess(radar.pixelColor(200, 200).lightness(), original.pixelColor(200, 200).lightness())
        self.assertEqual(before, (canvas.center, canvas.zoom, canvas.selected))
        self.assertGreater(bounds[0], self.map.visible_bounds()[0])
        self.assertTrue(canvas._radar_tiles)
        self.assertEqual(canvas._hit_aircraft(canvas._markers[0][2].center()), 'ABC001')
        self.assertEqual(canvas._hit_aircraft(canvas._screen(0, 0)), 'ABC001')
        self.map.set_display({'map_style':'aerial', 'map_labels':'none'})
        self.assertTrue(canvas.atc_radar)
        canvas.grab()
        self.assertTrue(canvas._markers[0][2].isEmpty())
        canvas.conflicts = {'ABC001': {'level':'red'}}
        canvas.grab()
        self.assertFalse(canvas._markers[0][2].isEmpty())
        self.map.map_button.click()
        self.assertFalse(canvas.atc_radar)
        self.assertFalse(canvas._radar_tiles)
        self.assertEqual(canvas.display['map_style'], 'road')
        self.assertEqual(canvas.selected, 'ABC001')

    def test_marine_scope_follows_sea_without_resetting_manual_choices(self):
        canvas = self.map.canvas
        self.map.update_aircraft([dict(icao='ABC001', latitude=0, longitude=179.99)],
                                 {'latitude': 0, 'longitude': 179.99}, 'ABC001')
        self.map.map_button.click()
        vessel = dict(mmsi='123456789', latitude=0, longitude=-179.99, position_current=True,
                      course_over_ground_deg=0, speed_over_ground_knots=0, heading_deg=None)
        before = canvas.center, canvas.zoom
        self.map.set_shipping('sea', [vessel])
        self.assertEqual([button.text() for button in self.map.view_buttons.values()],
                         ['ATC Radar', 'Marine Radar', 'Map 3D'])
        self.assertTrue(self.map.marine_button.isChecked())
        self.assertFalse(canvas.atc_radar)
        self.assertTrue(canvas.sea_radar)
        with patch.object(canvas, '_draw_range_rings') as aviation, patch('frw.native_map.draw_scope') as scope:
            canvas.grab()
            aviation.assert_not_called()
            self.assertTrue(scope.called)
        self.assertFalse(canvas._markers)
        self.assertEqual(canvas._ship_markers[0][0], vessel['mmsi'])
        hits = []
        canvas.vesselSelected.connect(hits.append)
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas._ship_markers[0][1].toPoint())
        self.assertEqual(hits, [vessel['mmsi']])
        self.assertIn('nautical-mile rings', self.map.summary.toolTip())
        self.map.radar_button.click()
        self.assertIn('AIS position', self.map.summary.toolTip())
        self.assertNotIn('nautical-mile rings', self.map.summary.toolTip())
        self.map.set_shipping('sea', [vessel])
        self.assertTrue(canvas.atc_radar)
        self.map.set_shipping('both', [vessel])
        self.assertIn('Estimated conflicts', self.map.summary.toolTip())
        self.assertTrue(self.map.map_button.isChecked())
        self.map.marine_button.setFocus()
        QTest.keyClick(self.map.marine_button, Qt.Key.Key_Space)
        self.assertTrue(canvas.sea_radar)
        self.assertEqual(canvas.traffic_mode, 'both')
        self.assertEqual((canvas.center, canvas.zoom), before)
        canvas.grab()
        self.assertTrue(canvas._markers)
        self.assertEqual(canvas.selected, 'ABC001')
        self.map.set_shipping('sea', [dict(vessel, position_current=False)])
        canvas.grab()
        self.assertFalse(canvas._ship_markers)

    def test_marine_ring_pitch_tracks_zoom_and_latitude(self):
        from frw.native_sea_radar import ring_scale
        for width, height, latitude, zoom in ((300, 260, 85, 18), (1140, 800, 0, 2), (740, 470, -35, 9)):
            world = 256 * 2 ** zoom
            count, step, pitch = ring_scale(width, height, latitude, world)
            self.assertGreater(step, 0)
            self.assertLessEqual(count * pitch, min(width, height) / 2 - 43)
            self.assertLess(ring_scale(width, height, latitude, world * 2)[1], step)
        self.assertLess(ring_scale(900, 600, 60, 131072)[1], ring_scale(900, 600, 0, 131072)[1])

    def test_provider_credit_follows_visible_positions_and_can_be_focused(self):
        ship = dict(mmsi='123456789', latitude=0, longitude=0, position_current=True, data_source='AISHub')
        self.map.resize(300, 260)
        self.map.set_shipping('sea', [ship])
        self.app.processEvents()
        credit = self.map.attribution
        self.assertIn('Data: AISHub contributors', credit.text())
        self.assertTrue(credit.textInteractionFlags() & Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.assertTrue(self.map.canvas.rect().contains(credit.geometry()))
        self.assertFalse(self.map._controls.geometry().intersects(credit.geometry()))
        self.map.set_shipping('sea', [dict(ship, position_current=False)])
        self.assertNotIn('AISHub', credit.text())
        self.assertIn('OpenStreetMap contributors', credit.text())

    def test_view_switch_and_controls_fit_short_maps(self):
        self.map.set_atc_radar(True)
        for width, height in ((480, 420), (300, 260), (1050, 620)):
            with self.subTest(width=width, height=height):
                self.map.resize(width, height)
                self.app.processEvents()
                canvas = self.map.canvas.rect()
                switch = self.map.view_switch.geometry()
                controls = self.map._controls.geometry()
                self.assertTrue(canvas.contains(switch))
                self.assertTrue(canvas.contains(controls))
                self.assertFalse(controls.intersects(switch))
                self.assertFalse(controls.intersects(self.map.attribution.geometry()))
                self.assertTrue(self.map._controls.rect().contains(self.map.key_button.geometry()))
                self.assertTrue(self.map.key_button.isVisible())
                self.assertEqual(self.map.summary.isVisible(), width == 1050)

    def test_radar_labels_use_reported_values_and_keep_preferences(self):
        from frw.display import radar_label_lines
        row = dict(icao='ABC002', callsign=' ', altitude=0, groundspeed=0)
        self.assertEqual(radar_label_lines(row, {}), ['ABC002', '0 ft  0 kt'])
        row.update(callsign='TEST02', altitude=10000, groundspeed=100)
        self.assertEqual(radar_label_lines(row, {'units':'metric'}), ['TEST02', '3048 m  185 km/h'])
        self.assertEqual(radar_label_lines(row, {'map_labels':'custom', 'map_label_fields':['icao']}), ['ABC002'])
        row.update(altitude=None, groundspeed=float('nan'))
        self.assertEqual(radar_label_lines(row, {}), ['TEST02'])
        row['on_ground'] = True
        self.assertEqual(radar_label_lines(row, {}), ['TEST02', 'GND'])

    def test_waypoints_toggle_zoom_hover_and_aircraft_priority(self):
        from frw.waypoints import WaypointCatalog
        canvas=self.map.canvas
        self.map.set_waypoint_catalog(WaypointCatalog({'cycle':'Fixture date','source':'<source>',
            'points':[['TESTA',0,0],['TESTB',0,.2]]}))
        canvas.set_center(0,0,9)
        self.map.set_display({'aviation_waypoints':False})
        self.map.grab()
        self.assertEqual(canvas._waypoint_markers,[])
        self.map.set_display({'aviation_waypoints':True,'aircraft_hover':False})
        self.map.grab()
        self.assertEqual(len(canvas._waypoint_markers),2)
        self.assertTrue(self.map.waypoint_button.isChecked())
        self.assertIn('Fixture date',self.map.waypoint_info.text())
        canvas._hover_point=canvas._screen(0,0)
        with patch('frw.native_map.QToolTip.showText') as tooltip:
            canvas._refresh_hover()
            self.assertIn('TESTA',tooltip.call_args.args[1])
            self.assertIn('&lt;source&gt;',tooltip.call_args.args[1])
        canvas.rows=[{'icao':'ABC001','latitude':0,'longitude':0,'track':90}]
        self.map.set_display({'aviation_waypoints':True,'aircraft_hover':True})
        self.map.grab()
        canvas._hover_point=canvas._screen(0,0)
        with patch('frw.native_map.QToolTip.showText') as tooltip:
            canvas._refresh_hover()
            self.assertIn('ABC001',tooltip.call_args.args[1])
            self.assertNotIn('Aviation waypoint',tooltip.call_args.args[1])
        canvas.set_center(0,0,6)
        self.map.grab()
        self.assertEqual(canvas._waypoint_markers,[])
        self.map.set_display({'aviation_waypoints':False})
        self.assertIsNone(canvas._hit_waypoint(canvas._screen(0,0)))

    def test_full_world_catalog_render_stays_spatially_bounded(self):
        import json
        from frw.waypoints import BUNDLED, WaypointCatalog
        canvas=self.map.canvas
        catalog=WaypointCatalog(json.loads(BUNDLED.read_text(encoding='utf-8')))
        canvas.waypoint_catalog=catalog
        canvas.set_center(-35,139,9)
        self.map.set_display({'aviation_waypoints':True})
        self.map.grab()
        self.assertGreater(canvas._waypoint_count,0)
        self.assertLess(canvas._waypoint_count,len(catalog.points))
        self.assertLessEqual(len(canvas._waypoint_markers),1500)

    def test_waypoint_guide_obeys_overlay_track_freshness_and_hover_selection(self):
        from frw.waypoints import WaypointCatalog
        import time
        canvas=self.map.canvas
        canvas.waypoint_catalog=WaypointCatalog({'points':[['FORWARD',0,.2]]})
        canvas.display['aviation_waypoints']=True
        canvas.rows=[
            {'icao':'SELECTED','latitude':0,'longitude':0,'track':90,'on_ground':False,
             'field_times':{'latitude':time.time(),'longitude':time.time(),'track':time.time()}},
            {'icao':'HOVERED','latitude':0,'longitude':0,'track':90,'on_ground':False,
             'field_times':{'latitude':time.time(),'longitude':time.time(),'track':time.time()}},
        ]
        canvas.selected='SELECTED'
        canvas._hover_point=None
        painter=Mock()
        painter.fontMetrics.return_value.horizontalAdvance.return_value=100
        canvas._draw_waypoint_guide(painter)
        self.assertEqual(painter.drawLine.call_count,2)
        canvas.set_center(0,0,9)
        image=canvas.grab().toImage()
        self.assertTrue(any(image.pixelColor(x,y).red()>240 and image.pixelColor(x,y).green()>170 and
                            image.pixelColor(x,y).blue()<80
                            for x in range(430,min(550,image.width()))
                            for y in range(280,min(320,image.height()))))
        painter.reset_mock()
        canvas._guide_hover_icao='HOVERED'
        canvas.display['aircraft_hover']=False
        canvas._hover_point=QPointF(10,10)
        with patch.object(canvas,'_hit_aircraft',return_value='HOVERED'):
            canvas._refresh_hover()
        self.assertEqual(canvas._guide_hover_icao,'HOVERED')
        canvas.display['aircraft_hover']=True
        canvas._draw_waypoint_guide(painter)
        self.assertEqual(painter.drawLine.call_count,2)
        painter.reset_mock()
        canvas._guide_hover_icao=''
        canvas._draw_waypoint_guide(painter)
        self.assertEqual(painter.drawLine.call_count,2)
        painter.reset_mock()
        canvas._guide_hover_icao='HOVERED'
        canvas.rows[1]['field_times']['track']=time.time()-16
        with patch('frw.native_map.time.time',return_value=time.time()):
            canvas._draw_waypoint_guide(painter)
        painter.drawLine.assert_not_called()
        self.assertFalse(canvas._guide_expiry_timer.isActive())
        canvas._guide_hover_icao=''
        canvas.display['aviation_waypoints']=False
        canvas._draw_waypoint_guide(painter)
        painter.drawLine.assert_not_called()

    def test_waypoint_guide_ages_out_without_a_new_receiver_snapshot(self):
        from frw.waypoints import WaypointCatalog
        canvas=self.map.canvas
        canvas.waypoint_catalog=WaypointCatalog({'points':[['FORWARD',0,.2]]})
        canvas.display['aviation_waypoints']=True
        canvas.selected='STALE'
        canvas.rows=[{'icao':'STALE','latitude':0,'longitude':0,'track':90,'on_ground':False,
                      'field_times':{'latitude':98,'longitude':99,'track':90}}]
        painter=Mock()
        painter.fontMetrics.return_value.horizontalAdvance.return_value=100
        with patch('frw.native_map.time.time',return_value=100):
            canvas._draw_waypoint_guide(painter)
            self.assertEqual(painter.drawLine.call_count,2)
            self.assertTrue(canvas._guide_expiry_timer.isActive())
        painter.reset_mock()
        with patch('frw.native_map.time.time',return_value=106):
            canvas._draw_waypoint_guide(painter)
        painter.drawLine.assert_not_called()
        self.assertFalse(canvas._guide_expiry_timer.isActive())
        canvas.rows[0]['field_times']['track']=106
        canvas.rows[0]['field_times']['longitude']=75
        painter.reset_mock()
        with patch('frw.native_map.time.time',return_value=106):
            canvas._draw_waypoint_guide(painter)
        painter.drawLine.assert_not_called()

    def test_empty_mouse_moves_do_not_repaint_and_hover_changes_do(self):
        from frw.waypoints import WaypointCatalog
        canvas=self.map.canvas
        canvas.display['aviation_waypoints']=True
        canvas.waypoint_catalog=WaypointCatalog({'points':[['FIX',0,.1]]})
        positions=[QPointF(100,100),QPointF(110,110),QPointF(120,120),QPointF(121,120)]
        hits=['','','A00001','A00001']
        with patch.object(canvas,'_hit_aircraft',side_effect=hits), patch.object(canvas,'_hit_waypoint',return_value=None), \
             patch.object(canvas,'update') as repaint:
            for point in positions:
                global_point=QPointF(canvas.mapToGlobal(point.toPoint()))
                event=QMouseEvent(QEvent.Type.MouseMove,point,global_point,Qt.MouseButton.NoButton,
                                  Qt.MouseButton.NoButton,Qt.KeyboardModifier.NoModifier)
                canvas.mouseMoveEvent(event)
            self.assertEqual(repaint.call_count,1)
        canvas._guide_hover_icao=''

    def test_offscreen_waypoint_guide_does_not_clamp_a_label_onto_map(self):
        from frw.waypoints import WaypointCatalog
        import time
        canvas=self.map.canvas
        canvas.display['aviation_waypoints']=True
        canvas.waypoint_catalog=WaypointCatalog({'points':[['OFFSCREEN',0,-149]]})
        canvas.selected='OFFSCREEN-PLANE'
        canvas.rows=[{'icao':'OFFSCREEN-PLANE','latitude':0,'longitude':-150,'track':90,'on_ground':False,
                      'field_times':{'latitude':time.time(),'longitude':time.time(),'track':time.time()}}]
        canvas.set_center(0,0,9)
        painter=Mock()
        painter.fontMetrics.return_value.horizontalAdvance.return_value=100
        canvas._draw_waypoint_guide(painter)
        painter.drawText.assert_not_called()

    def test_waypoint_guide_dateline_legs_use_short_wrapped_world_copy(self):
        from frw.waypoints import WaypointCatalog
        canvas=self.map.canvas
        canvas.display['aviation_waypoints']=True
        canvas._hover_point=None
        canvas.selected='DATE'
        painter=Mock()
        painter.fontMetrics.return_value.horizontalAdvance.return_value=100
        cases=[(179.8,-179.9,90,-179.8),(-179.8,179.9,270,179.8)]
        import time
        for origin_lon,target_lon,track,center_lon in cases:
            canvas.waypoint_catalog=WaypointCatalog({'points':[['NEXT',0,target_lon]]})
            canvas.rows=[{'icao':'DATE','latitude':0,'longitude':origin_lon,'track':track,'on_ground':False,
                          'field_ages':{'latitude':0,'longitude':0,'track':0}}]
            canvas.set_center(0,center_lon,9)
            canvas.rows[0]['field_times']={'latitude':time.time(),'longitude':time.time(),'track':time.time()}
            painter.reset_mock()
            canvas._draw_waypoint_guide(painter)
            self.assertEqual(painter.drawLine.call_count,2)
            origin,destination=painter.drawLine.call_args_list[0].args
            self.assertLess((destination-origin).manhattanLength(),200)

    def test_emergency_aircraft_flashes_and_steady_red_option(self):
        canvas = self.map.canvas
        canvas.rows = [dict(icao='E00001', latitude=0, longitude=.1, track=90, squawk='7700', trail=[]),
                       dict(icao='E00002', latitude=0, longitude=.2, track=90, squawk='1200', trail=[])]
        canvas._flash_on = False
        self.assertFalse(canvas._emergency_flash_on())
        canvas._tick_flash()
        self.assertTrue(canvas._emergency_flash_on())
        canvas._tick_flash()
        self.assertFalse(canvas._emergency_flash_on())
        # No emergencies: flashing settles off and stops repainting.
        canvas.rows = [canvas.rows[1]]
        canvas._flash_on = True
        canvas._tick_flash()
        self.assertFalse(canvas._flash_on)
        # Preference off: steady red (flash_on reported true, timer never toggles).
        self.map.set_display({'emergency_flash': False})
        canvas.rows = [dict(icao='E00001', latitude=0, longitude=.1, squawk='7600', trail=[])]
        canvas._flash_on = False
        canvas._tick_flash()
        self.assertFalse(canvas._flash_on)
        self.assertTrue(canvas._emergency_flash_on())
        self.assertEqual(self.map.canvas.display['emergency_flash'], False)

    def test_varied_silhouettes_render_and_heavy_tip_is_selectable(self):
        from frw.aircraft_symbols import SYMBOLS
        from frw.native_symbols import draw_aircraft_symbol, symbol_path
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtCore import QRectF
        pixels = set()
        for symbol in SYMBOLS:
            image = QImage(64,64,QImage.Format.Format_ARGB32)
            image.fill(QColor('white'))
            painter = QPainter(image)
            draw_aircraft_symbol(painter,QPointF(32,32),symbol=symbol,emergency=True,flash_on=True)
            painter.end()
            self.assertTrue(any(image.pixelColor(x,y).name() == '#ff2d3f'
                                for x in range(64) for y in range(64)), symbol)
            pixels.add(bytes(image.constBits()))
            self.assertTrue(QRectF(-16,-16,32,32).contains(symbol_path(symbol).boundingRect()),symbol)
        self.assertEqual(len(pixels),len(SYMBOLS))
        self.map.map_button.click()
        self.map.set_display({'map_labels':'none'})
        self.map.update_aircraft([dict(icao='A00001',latitude=0,longitude=.1,
                                      category_typecode=4,category=5,track=0)],{})
        self.map.fit_aircraft()
        self.app.processEvents()
        canvas = self.map.canvas
        point = canvas._markers[0][1]
        self.assertEqual(canvas._hit_aircraft(point+QPointF(0,-22)),'A00001')
        self.assertEqual(canvas._hit_aircraft(point+QPointF(0,-30)),'')

    def test_date_line_fit_and_track_unwrap(self):
        rows = [dict(icao='EAST', latitude=-17, longitude=179.8),
                dict(icao='WEST', latitude=-17.1, longitude=-179.8)]
        self.map.update_aircraft(rows, {})
        self.map.fit_aircraft()
        for row in rows:
            point = self.map.canvas._screen(row['latitude'], row['longitude'])
            self.assertGreater(point.x(), 45)
            self.assertLess(point.x(), self.map.canvas.width() - 45)
            self.assertGreater(point.y(), 45)
            self.assertLess(point.y(), self.map.canvas.height() - 45)
        self.assertGreaterEqual(self.map.canvas.zoom, 9)
        east = _project(-17, 179.8)[0]
        west = _nearby(_project(-17, -179.8)[0], east)
        self.assertLess(abs(west - east), .002)

    def test_conflict_flashing_steady_colour_and_emergency_priority(self):
        canvas = self.map.canvas
        row = dict(icao='A00001', latitude=0, longitude=.1, squawk='1200')
        self.map.update_aircraft([row], {}, conflicts={'alerts': {'A00001': {'level': 'yellow'}}})
        canvas._flash_on = False
        self.assertEqual(canvas._warning_style(row), ('yellow', False))
        canvas._tick_flash()
        self.assertEqual(canvas._warning_style(row), ('yellow', True))
        self.map.set_display({'conflict_flash': False})
        canvas._flash_on = False
        self.assertEqual(canvas._warning_style(row), ('yellow', True))
        self.assertEqual(canvas._warning_style({**row, 'squawk': '7700'}), ('red', False))
        self.map.set_display({'conflict_enabled': False})
        self.assertEqual(canvas._warning_style(row)[0], '')

    def test_custom_labels_respect_selection_and_hover_still_selects(self):
        row = dict(icao='A00001', callsign='TEST101', latitude=0, longitude=.1,
                   altitude=12000, groundspeed=210, track=90, squawk='1200')
        self.map.update_aircraft([row], dict(latitude=0, longitude=0), 'A00001')
        self.map.set_display({'map_labels': 'none'})
        self.app.processEvents()
        canvas = self.map.canvas
        icao, point, box = canvas._markers[0]
        self.assertEqual(icao, 'A00001')
        self.assertTrue(box.isEmpty())  # Selection does not override hidden labels.
        with patch('frw.native_map.QToolTip.showText') as show, patch('frw.native_map.QToolTip.hideText') as hide:
            event = QHelpEvent(QEvent.Type.ToolTip, point.toPoint(), canvas.mapToGlobal(point.toPoint()))
            self.app.sendEvent(canvas, event)
            self.assertEqual(canvas._hover_icao, 'A00001')
            self.assertIn('TEST101', show.call_args.args[1])
            selected = []
            self.map.aircraftSelected.connect(selected.append)
            QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point.toPoint())
            self.assertEqual(selected, ['A00001'])
            self.assertEqual(canvas._hover_icao, '')
            hide.assert_called()

    def test_label_hit_test_hover_refresh_and_disable(self):
        row = dict(icao='A00001', callsign='TEST101', latitude=0, longitude=.1, groundspeed=200)
        self.map.set_display({'map_labels': 'custom', 'map_label_fields': ['icao', 'groundspeed']})
        self.map.update_aircraft([row], dict(latitude=0, longitude=0))
        self.app.processEvents()
        canvas = self.map.canvas
        point = canvas._markers[0][2].center()
        self.assertEqual(canvas._hit_aircraft(point), 'A00001')
        with patch('frw.native_map.QToolTip.showText') as show, patch('frw.native_map.QToolTip.hideText'):
            canvas._hover_point = point
            canvas._refresh_hover()
            self.assertIn('200', show.call_args.args[1])
            canvas.rows[0] = {**row, 'groundspeed': 220}
            canvas._refresh_hover()
            self.assertIn('220', show.call_args.args[1])
            self.map.set_display({'aircraft_hover': False})
            canvas._refresh_hover()
            self.assertEqual(canvas._hover_icao, '')

    def test_worldwide_fit_can_zoom_out(self):
        self.map.canvas.setFixedSize(300, 260)
        self.app.processEvents()
        rows = [dict(icao=str(i), latitude=lat, longitude=lon)
                for i, (lat, lon) in enumerate(((50, -100), (-30, 30), (40, 130), (-60, -40)))]
        self.map.update_aircraft(rows, {})
        self.map.fit_aircraft()
        for row in rows:
            point = self.map.canvas._screen(row['latitude'], row['longitude'])
            self.assertTrue(self.map.canvas.rect().contains(point.toPoint()))
        self.assertLessEqual(self.map.canvas.zoom, 1)

    def test_zero_coordinates_invalid_positions_and_stable_camera(self):
        rows = [dict(icao='ZERO', latitude=0, longitude=.1, track=0, trail=[]),
                dict(icao='BAD', latitude=91, longitude=0),
                dict(icao='MISSING', latitude=None, longitude=0)]
        config = dict(latitude=0, longitude=0)
        self.map.update_aircraft(rows, config)
        self.assertEqual(len(self.map.canvas.rows), 1)
        self.assertTrue(self.map.home_button.isEnabled())
        self.map.canvas.zoom_at(-1, QPointF(0, 0))
        center, zoom = QPointF(self.map.canvas.center), self.map.canvas.zoom
        self.map.update_aircraft(rows, config, 'ZERO')
        self.assertEqual(self.map.canvas.center, center)
        self.assertEqual(self.map.canvas.zoom, zoom)
        self.map.center_home()
        self.assertEqual(self.map.canvas.center, QPointF(.5, .5))

    def test_map_selection_uses_marker_position(self):
        self.map.update_aircraft([dict(icao='A00001', latitude=0, longitude=.1, track=0, trail=[])],
                                 dict(latitude=0, longitude=0))
        self.app.processEvents()
        selected = []
        self.map.aircraftSelected.connect(selected.append)
        point = self.map.canvas._screen(0, .1)
        QTest.mouseClick(self.map.canvas, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier, point.toPoint())
        self.assertEqual(selected, ['A00001'])

    def test_double_click_zooms_once_at_pointer_across_date_line_and_stops_at_maximum(self):
        canvas = self.map.canvas
        canvas.set_center(-17, 179.8, 6)
        anchor = QPointF(int(canvas.width() * .7), int(canvas.height() * .35))
        offset = anchor - QPointF(canvas.width() / 2, canvas.height() / 2)
        before = canvas.center + offset / canvas.world_size
        QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.NoModifier, anchor.toPoint())
        after = canvas.center + offset / canvas.world_size
        self.assertEqual(canvas.zoom, 7)
        self.assertAlmostEqual((after.x() - before.x() + .5) % 1 - .5, 0, places=12)
        self.assertAlmostEqual(after.y(), before.y(), places=12)
        self.assertIsNone(canvas._press)
        canvas.set_center(-17, 179.8, 18)
        center = QPointF(canvas.center)
        QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.NoModifier, anchor.toPoint())
        self.assertEqual(canvas.zoom, 18)
        self.assertEqual(canvas.center, center)

    def test_double_click_preserves_first_click_aircraft_selection(self):
        self.map.update_aircraft([dict(icao='A00001', latitude=0, longitude=.1, track=0, trail=[])],
                                 dict(latitude=0, longitude=0))
        self.app.processEvents()
        canvas = self.map.canvas
        selected = []
        self.map.aircraftSelected.connect(selected.append)
        point = canvas._screen(0, .1).toPoint()
        # Qt delivers the first press/release before the second double-click event.
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        zoom = canvas.zoom
        QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        self.assertEqual(canvas.zoom, zoom + 1)
        self.assertEqual(selected, ['A00001'])
        QTest.mouseDClick(canvas, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, point)
        self.assertEqual(canvas.zoom, zoom + 1)
        self.assertEqual(selected, ['A00001'])

    def test_async_tile_queue_and_memory_cache_are_bounded(self):
        canvas = self.map.canvas
        canvas._needed = [(8, i, 1) for i in range(20)]
        network = Mock()
        canvas._network = network
        self.original_pump(canvas)
        self.original_pump(canvas)
        self.assertEqual(network.get.call_count, 6)
        self.assertEqual(len(canvas._inflight), 6)
        self.assertTrue(all(call.args[0].url().host() == 'tile.openstreetmap.org'
                            for call in network.get.call_args_list))
        pixmap = QPixmap(2, 2)
        pixmap.fill(QColor('white'))
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        pixmap.save(buffer, 'PNG')
        buffer.close()
        canvas._tiles.update({(7, i, 0): pixmap for i in range(256)})
        reply = Mock()
        reply.error.return_value = QNetworkReply.NetworkError.NoError
        reply.readAll.return_value = data
        canvas._tile_finished((9, 0, 0), reply)
        self.assertEqual(len(canvas._tiles), 256)
        self.assertIn((9, 0, 0), canvas._tiles)
        self.assertNotIn((7, 0, 0), canvas._tiles)

    def test_tile_failure_keeps_aircraft_overlay(self):
        canvas = self.map.canvas
        row = dict(icao='OFFLINE', latitude=0, longitude=.1, track=0, trail=[])
        self.map.update_aircraft([row], dict(latitude=0, longitude=0))
        canvas._needed = [(9, 256, 256)]
        reply = Mock()
        reply.error.return_value = QNetworkReply.NetworkError.HostNotFoundError
        canvas._tile_finished((9, 256, 256), reply)
        self.assertTrue(canvas._tile_problem)
        canvas._network = Mock()
        self.original_pump(canvas)
        self.assertEqual(canvas._network.get.call_count, 0)
        self.app.processEvents()
        self.assertEqual([entry[0] for entry in canvas._markers], ['OFFLINE'])

    def test_radar_range_and_selection(self):
        radar = RangeRadar()
        radar.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        radar.resize(500, 400)
        radar.show()
        radar.update_aircraft([dict(icao='ZERO', latitude=0, longitude=.1, track=0,
                                    trail=[[0, .05], [0, .1]])], dict(latitude=0, longitude=0), 'ZERO')
        radar.set_range(50)
        self.app.processEvents()
        self.assertEqual(radar.canvas.range_nm, 50)
        self.assertEqual(radar.range_control.currentData(), 50)
        self.assertEqual(radar.canvas.station, (0, 0))
        selected = []
        radar.aircraftSelected.connect(selected.append)
        QTest.mouseClick(radar.canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         radar.canvas._markers[0][1].toPoint())
        self.assertEqual(selected, ['ZERO'])
        radar.close()
        radar.deleteLater()

    def test_firefighting_key_is_clickable_and_guide_explains_roles(self):
        from frw.aircraft_symbols import FIREFIGHTING_ROLES, SYMBOLS
        from frw.native_symbols import AircraftSymbolGuide

        requested = []
        self.map.aircraftKeyRequested.connect(lambda: requested.append(True))
        self.map.key_button.click()
        self.assertEqual(requested, [True])
        self.assertEqual(self.map.key_button.accessibleName(),
                         'Open the aircraft and firefighting role key')

        guide = AircraftSymbolGuide()
        labels = [label.text() for label in guide.findChildren(QLabel)]
        for role, spec in FIREFIGHTING_ROLES.items():
            self.assertTrue(any(spec['tag'] in text and spec['description'] in text for text in labels), role)
        for label, _size in SYMBOLS.values():
            self.assertTrue(any(text == label for text in labels), label)
        guide.close()
        guide.deleteLater()
        self.app.processEvents()

    def test_range_radar_uses_firefighting_role_when_broadcast_category_is_unknown(self):
        from frw.aircraft_symbols import symbol_radius

        radar = RangeRadar()
        radar.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        radar.resize(500, 400)
        radar.show()
        radar.update_aircraft([dict(icao='HTK01', callsign='HTK01', latitude=0, longitude=.1,
                                    track=0, firefighting_role='helitak')],
                              dict(latitude=0, longitude=0))
        self.app.processEvents()
        self.assertEqual(radar.canvas._marker_radii['HTK01'], symbol_radius('helicopter'))
        radar.close()
        radar.deleteLater()
        self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
