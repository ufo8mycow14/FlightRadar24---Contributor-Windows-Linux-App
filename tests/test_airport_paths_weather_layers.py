"""Regression tests for Airport Flight Paths, Road/Aerial map layers, Weather card,
dotted trails with arrival/departure colour-coding, and hidden-by-default Aircraft list.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs'), str(ROOT / 'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from frw.activity import ActivityService, HistoryStore
from frw.features import FEATURE_DEFAULT
from frw.airport_paths import (
    airport_runways,
    classify_live_flow,
    extract_airport_paths,
    load_runways,
    nearest_bundled_airports,
    runways_for_wind,
    track_matches_filter,
)
from frw.config import DEFAULT
from frw.control import Controller
from frw.display import DISPLAY_DEFAULT, aircraft_hover_html, validate_display

from importlib.util import find_spec

if find_spec('PySide6') is None:
    QT_AVAILABLE = False
else:
    from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QApplication
    from frw.desktop import FlightRadarWindow
    from frw.native_map import NativeMap, _MapCanvas
    from frw.native_symbols import draw_aircraft_symbol
    from frw.native_weather import WeatherCard, parse_metar_record, wind_to_compass
    QT_AVAILABLE = True


def _seed_airport_samples(directory: Path):
    """Create a HistoryStore DB with realistic YPAD RWY 23 arrival, RWY 05 departure, and high overflight."""
    store = HistoryStore(directory)
    conn = store.connect(FEATURE_DEFAULT, prune=False)
    now = time.time()
    ypad_lat, ypad_lon = -34.9450, 138.5306
    rows = []
    # 1) Arrival to RWY 23 (coming from NE on heading ~226°, descending to 300 ft near airport)
    for i in range(10):
        frac = (9 - i) / 9.0  # 1.0 -> 0.0 (far -> airport)
        lat = ypad_lat + frac * 0.14
        lon = ypad_lon + frac * 0.16
        alt = 4500.0 * frac + 350.0
        rows.append((now - 600 + i * 20, 'live', '7C0101', 'QFA731', lat, lon, alt, 180.0, 226.0, -750.0, '1234', 0))
    # 2) Departure from RWY 05 (heading NE ~046°, climbing out from 400 ft)
    for i in range(10):
        frac = i / 9.0  # 0.0 -> 1.0 (airport -> far)
        lat = ypad_lat + frac * 0.15
        lon = ypad_lon + frac * 0.17
        alt = 400.0 + frac * 6000.0
        rows.append((now - 500 + i * 20, 'live', '7C0102', 'VOZ204', lat, lon, alt, 210.0, 46.0, 1800.0, '2345', 0))
    # 3) High-altitude overflight (35,000 ft cruising across corridor)
    for i in range(8):
        frac = (i - 3.5) / 3.5
        lat = ypad_lat + frac * 0.25
        lon = ypad_lon - frac * 0.22
        rows.append((now - 400 + i * 25, 'live', '7C0103', 'JST100', lat, lon, 35000.0, 460.0, 145.0, 0.0, '3456', 0))

    try:
        conn.executemany(
            'INSERT INTO samples (t, mode, icao, callsign, lat, lon, alt, speed, track, vr, squawk, on_ground) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return store


class AirportPathsEngineTests(unittest.TestCase):
    def test_bundled_runway_catalog_contains_major_and_ga_airports(self):
        runways = load_runways()
        self.assertGreater(len(runways), 10000)
        for code in ('YPAD', 'YPPF', 'YPED', 'YSSY', 'EGLL', 'KJFK'):
            pairs, ends = airport_runways(code)
            self.assertTrue(pairs, f'Missing runway pairs for {code}')
            self.assertTrue(ends, f'Missing runway ends for {code}')
        _pairs, ypad_ends = airport_runways('YPAD')
        idents = {e['ident'] for e in ypad_ends}
        self.assertTrue({'05', '23', '12', '30'}.issubset(idents))

    def test_runways_for_wind_selects_headwind_runways(self):
        _pairs, ypad_ends = airport_runways('YPAD')
        # SW wind (~225°) aligns with RWY 23 (~226° true)
        sw = runways_for_wind(ypad_ends, 'SW')
        self.assertIn('23', sw)
        self.assertNotIn('05', sw)
        # NE wind (~045°) aligns with RWY 05 (~046° true)
        ne = runways_for_wind(ypad_ends, 'NE')
        self.assertIn('05', ne)
        self.assertNotIn('23', ne)
        # NW wind (~315°) aligns with RWY 30 (~306° true)
        nw = runways_for_wind(ypad_ends, 'NW')
        self.assertIn('30', nw)

    def test_nearest_bundled_airports_returns_local_airfields(self):
        near = nearest_bundled_airports(-34.92, 138.60, limit=5)
        codes = [a['code'] for a in near]
        self.assertIn('YPAD', codes)

    def test_extract_airport_paths_classifies_arrivals_departures_overflights_and_filters(self):
        with tempfile.TemporaryDirectory(prefix='frw-paths-test-') as tmp:
            store = _seed_airport_samples(Path(tmp))
            db_path = store.path
            ypad = {'code': 'YPAD', 'name': 'Adelaide International Airport', 'latitude': -34.9450, 'longitude': 138.5306, 'radius_nm': 10.0}
            result = extract_airport_paths(db_path, ypad, hours=24, mode='live')
            self.assertEqual(result['counts']['arrival'], 1)
            self.assertEqual(result['counts']['departure'], 1)
            self.assertEqual(result['counts']['overflight'], 1)
            tracks_by_icao = {t['icao']: t for t in result['tracks']}
            self.assertEqual(tracks_by_icao['7C0101']['kind'], 'arrival')
            self.assertEqual(tracks_by_icao['7C0101']['runway'], '23')
            self.assertEqual(tracks_by_icao['7C0102']['kind'], 'departure')
            self.assertEqual(tracks_by_icao['7C0102']['runway'], '05')
            self.assertEqual(tracks_by_icao['7C0103']['kind'], 'overflight')
            # Filter by runway 23 keeps only the RWY 23 arrival
            ends = result['runway_ends']
            r23 = [t for t in result['tracks'] if track_matches_filter(t, filter_mode='runway', runway='23', runway_ends=ends)]
            self.assertEqual([t['icao'] for t in r23], ['7C0101'])
            # Filter by SW wind matches RWY 23 arrival; NE wind matches RWY 05 departure
            sw = [t for t in result['tracks'] if track_matches_filter(t, filter_mode='wind', wind='SW', runway_ends=ends)]
            self.assertEqual([t['icao'] for t in sw], ['7C0101'])
            ne = [t for t in result['tracks'] if track_matches_filter(t, filter_mode='wind', wind='NE', runway_ends=ends)]
            self.assertEqual([t['icao'] for t in ne], ['7C0102'])
            # Wind counts agree
            self.assertGreaterEqual(result['wind_counts']['SW'], 1)
            self.assertGreaterEqual(result['wind_counts']['NE'], 1)

    def test_classify_live_flow_and_hover_label(self):
        airports = [{'code': 'YPAD', 'latitude': -34.945, 'longitude': 138.531, 'radius_nm': 10.0}]
        arr_row = {'icao': '7C1111', 'callsign': 'QFA1', 'latitude': -34.85, 'longitude': 138.62, 'altitude': 4200, 'vertical_rate': -800, 'on_ground': False}
        dep_row = {'icao': '7C1112', 'callsign': 'VOZ2', 'latitude': -34.88, 'longitude': 138.58, 'altitude': 3100, 'vertical_rate': 1900, 'on_ground': False}
        gnd_row = {'icao': '7C1113', 'callsign': 'JST3', 'latitude': -34.94, 'longitude': 138.53, 'altitude': 50, 'vertical_rate': 0, 'on_ground': True}
        cruise_row = {'icao': '7C1114', 'callsign': 'QFA4', 'latitude': -34.90, 'longitude': 138.55, 'altitude': 35000, 'vertical_rate': -1000, 'on_ground': False}
        self.assertEqual(classify_live_flow(arr_row, airports), 'arrival')
        self.assertEqual(classify_live_flow(dep_row, airports), 'departure')
        self.assertEqual(classify_live_flow(gnd_row, airports), 'ground')
        self.assertEqual(classify_live_flow(cruise_row, airports), '')
        hover = aircraft_hover_html({**arr_row, '_flow': 'arrival'}, DISPLAY_DEFAULT)
        self.assertIn('Arrival (descending · estimate)', hover)

    def test_display_validation_supports_map_style_paths_and_weather(self):
        d = validate_display({'map_style': 'aerial', 'airport_paths': True, 'weather_card': False})
        self.assertEqual(d['map_style'], 'aerial')
        self.assertTrue(d['airport_paths'])
        self.assertFalse(d['weather_card'])
        with self.assertRaises(ValueError):
            validate_display({'map_style': 'terrain'})

    def test_controller_airport_paths_endpoint(self):
        with tempfile.TemporaryDirectory(prefix='frw-ctrl-paths-') as tmp:
            directory = Path(tmp)
            activity = ActivityService(directory)
            _seed_airport_samples(directory)
            receiver = SimpleNamespace(
                directory=directory,
                settings=SimpleNamespace(directory=directory, value=dict(DEFAULT), public=lambda: dict(DEFAULT)),
                activity=activity,
                aircraft=SimpleNamespace(detail=lambda _icao: None),
                log=SimpleNamespace(snapshot=lambda: [], configure=lambda *_a: None),
                feeder=SimpleNamespace(signup_process=None, signup_snapshot=lambda: {}),
                thread=None,
                snapshot=lambda: {'state': 'stopped', 'aircraft': []},
            )
            ctrl = Controller(receiver, lambda: None)
            # Bundled catalog lookup works even before adding to monitored airports
            res = ctrl.execute('/api/airport-paths?code=YPAD&hours=24&mode=live', 'GET')
            self.assertEqual(res.status, 200)
            self.assertEqual(res.data['counts']['arrival'], 1)
            self.assertEqual(res.data['counts']['departure'], 1)
            # Invalid query rejected cleanly
            bad_code = ctrl.execute('/api/airport-paths?code=!!!&hours=24&mode=live', 'GET')
            self.assertEqual(bad_code.status, 400)
            bad_hours = ctrl.execute('/api/airport-paths?code=YPAD&hours=999&mode=live', 'GET')
            self.assertEqual(bad_hours.status, 400)
            missing = ctrl.execute('/api/airport-paths?code=ZZZZ&hours=24&mode=live', 'GET')
            self.assertEqual(missing.status, 404)


@unittest.skipUnless(QT_AVAILABLE, 'Install PySide6 Essentials to test native UI features')
class NativeMapWeatherAndPathsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_weather_metar_parsing_and_card_signals(self):
        self.assertEqual(wind_to_compass(225), ('SW', 'South-west'))
        self.assertEqual(wind_to_compass(0), ('N', 'North'))
        raw = {
            'icaoId': 'YPAD', 'name': 'Adelaide Intl', 'temp': 21, 'altim': 1017.2,
            'wdir': 225, 'wspd': 10, 'visib': 6, 'clouds': [{'cover': 'CLR'}],
            'obsTime': int(time.time()), 'rawOb': 'METAR YPAD 22510KT 6SM CLR 21/10 Q1017',
        }
        parsed_av = parse_metar_record(raw, 'aviation')
        self.assertEqual(parsed_av['condition'], 'Clear')
        self.assertEqual(parsed_av['wind_code'], 'SW')
        self.assertIn('South-west winds @ 10 kt', parsed_av['wind_text'])
        self.assertEqual(parsed_av['temp_text'], '21 °C')
        self.assertEqual(parsed_av['pressure_text'], '1017 hPa')
        self.assertEqual(parsed_av['vis_text'], '6 mi')

        parsed_metric = parse_metar_record(raw, 'metric')
        self.assertIn('kt', parsed_metric['wind_text'])
        self.assertIn('km', parsed_metric['vis_text'])

        card = WeatherCard()
        card.set_airports([{'code': 'YPAD', 'name': 'Adelaide Intl'}])
        emitted = []
        closed = []
        card.windFlowRequested.connect(lambda c, w: emitted.append((c, w)))
        card.closeRequested.connect(lambda: closed.append(True))
        with patch.object(card, '_fetch_metar', return_value=raw):
            card.refresh(force=True)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and 'South-west' not in card.wind_label.text():
                self.app.processEvents()
                time.sleep(0.01)
        self.assertIn('South-west', card.wind_label.text())
        self.assertFalse(card.wind_action_button.isHidden())
        card.wind_action_button.click()
        self.assertEqual(emitted, [('YPAD', 'SW')])
        # Paint every weather icon kind to guarantee zero QPainter crashes
        for kind in ('sun', 'partly', 'cloudy', 'rain', 'storm', 'fog'):
            card.icon_widget.set_kind(kind)
            img = QImage(64, 64, QImage.Format.Format_ARGB32)
            card.icon_widget.render(img)
        card.close_button.click()
        self.assertEqual(closed, [True])
        card.finish()
        card.deleteLater()

    def test_map_road_vs_aerial_dotted_trails_flow_colors_and_paths_render(self):
        with tempfile.TemporaryDirectory(prefix='frw-map-test-') as tmp:
            with patch.object(_MapCanvas, '_pump_tiles'):
                widget = NativeMap(cache_dir=Path(tmp) / 'cache')
                widget.resize(900, 640)
                road_key = widget.canvas._tile_key(8, 100, 120)
                self.assertEqual(road_key, (8, 100, 120))
                self.assertIn('openstreetmap.org', widget.canvas._tile_url(road_key)[0])
                widget.set_display({**DISPLAY_DEFAULT, 'map_style': 'aerial', 'airport_paths': True})
                aerial_key = widget.canvas._tile_key(8, 100, 120)
                self.assertEqual(aerial_key, ('aerial', 8, 100, 120))
                self.assertIn('World_Imagery/MapServer/tile/8/120/100', widget.canvas._tile_url(aerial_key)[0])
                self.assertIn('Esri', widget.attribution.text())
                self.assertTrue(widget.map_style_button.isChecked())
                # Feed arrival + departure rows with trails and airport path layer, paint cleanly
                rows = [
                    {'icao': '7C0101', 'callsign': 'QFA731', 'latitude': -34.86, 'longitude': 138.61, 'altitude': 3200,
                     'vertical_rate': -850, 'track': 226, 'on_ground': False, 'trail': [[-34.80, 138.68], [-34.83, 138.64], [-34.86, 138.61]]},
                    {'icao': '7C0102', 'callsign': 'VOZ204', 'latitude': -34.89, 'longitude': 138.58, 'altitude': 2100,
                     'vertical_rate': 1800, 'track': 46, 'on_ground': False, 'trail': [[-34.94, 138.53], [-34.91, 138.56], [-34.89, 138.58]]},
                ]
                ypad = {'code': 'YPAD', 'name': 'Adelaide Intl', 'latitude': -34.945, 'longitude': 138.531, 'radius_nm': 10.0}
                widget.set_airports([ypad])
                pairs, ends = airport_runways('YPAD')
                widget.set_airport_path_layers({
                    'YPAD': {
                        'state': {'enabled': True, 'filter_mode': 'wind', 'runway': 'ALL', 'wind': 'SW',
                                  'show_arrivals': True, 'show_departures': True, 'show_overflights': True},
                        'data': {
                            'airport': ypad, 'runways': pairs, 'runway_ends': ends,
                            'tracks': [{'kind': 'arrival', 'runway': '23', 'flow_heading': 226.0,
                                        'points': [[-34.80, 138.68], [-34.945, 138.531]]}],
                        },
                    }
                })
                widget.update_aircraft(rows, {'latitude': -34.92, 'longitude': 138.60})
                widget.canvas.set_center(-34.945, 138.531, zoom=11)
                img = QImage(900, 640, QImage.Format.Format_ARGB32)
                widget.render(img)
                self.assertFalse(img.isNull())
                # Draw flow-coded aircraft symbols directly to verify no errors across all flows
                painter = QPainter(img)
                for flow in ('', 'arrival', 'departure', 'ground'):
                    draw_aircraft_symbol(painter, QPointF(50, 50), heading=90, symbol='airliner', flow=flow)
                painter.end()
                widget.deleteLater()

    def test_desktop_per_airport_paths_persistence_and_hidden_list_startup(self):
        with tempfile.TemporaryDirectory(prefix='frw-win-paths-') as tmp:
            directory = Path(tmp)
            activity = ActivityService(directory)
            _seed_airport_samples(directory)
            config = {**DEFAULT, 'autostart_receiver': False, 'latitude': -34.92, 'longitude': 138.60}
            receiver = SimpleNamespace(
                directory=directory,
                settings=SimpleNamespace(directory=directory, value=config, public=lambda: {**config, 'has_key': False}),
                activity=activity,
                aircraft=SimpleNamespace(detail=lambda _icao: None),
                log=SimpleNamespace(snapshot=lambda: [], add=Mock(), close=Mock(), configure=Mock(), set_limits=Mock()),
                feeder=SimpleNamespace(signup_process=None, signup_stop=Mock(), signup_snapshot=lambda: {'running': False, 'text': ''}),
                thread=None,
                snapshot=lambda: {'state': 'stopped', 'input': 'usb', 'aircraft': [], 'messages': 0,
                                  'messages_per_second': 0, 'feeder': {'state': 'stopped', 'monitor': {}}},
                stop=Mock(),
            )
            with patch.object(_MapCanvas, '_pump_tiles'):
                win = FlightRadarWindow(receiver)
                win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
                win.show()
                win.timer.stop()
                win.activation_timer.stop()
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and not win.feature_model.loaded:
                    self.app.processEvents()
                    time.sleep(0.01)
                # The main workspace opens with the live aircraft table beside the map.
                self.assertFalse(win._list_collapsed)
                self.assertFalse(win.aircraft_dock.isHidden())
                self.assertTrue(win.map.list_button.isChecked())
                win.map.list_button.click()
                self.app.processEvents()
                self.assertTrue(win.aircraft_dock.isHidden())
                self.assertFalse(win.map.list_button.isChecked())
                win.map.list_button.click()
                self.app.processEvents()
                self.assertFalse(win.aircraft_dock.isHidden())
                win._collapse_button.click()
                self.app.processEvents()
                self.assertTrue(win.aircraft_dock.isHidden())
                # Turn on Airport Flight Paths via PTH button
                win.map.paths_button.click()
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline and (not win.paths_panel.isVisible() or win._airport_path_inflight):
                    self.app.processEvents()
                    time.sleep(0.01)
                self.assertTrue(win.paths_panel.isVisible())
                self.assertTrue((directory / 'airport-paths-ui.json').is_file())
                saved = json.loads((directory / 'airport-paths-ui.json').read_text(encoding='utf-8'))
                self.assertTrue(any(v.get('enabled') for v in saved['airports'].values()))
                # Clean shutdown
                win.close()
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline and not win._can_close:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.assertTrue(win._can_close)
                win.deleteLater()
                self.app.processEvents()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == '__main__':
    unittest.main()
