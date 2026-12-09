"""Perspective and coverage plots use local, live receiver positions only."""
from pathlib import Path
import math
import os
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/desktoplibs'), str(ROOT / 'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError as error:
    raise unittest.SkipTest('PySide6 Essentials are needed for receiver view tests.') from error

from frw.native_receiver_views import (
    COVERAGE_HISTORY_SECONDS,
    _CoverageCanvas,
    _PerspectiveCanvas,
    _coverage_samples,
    _fresh_positions,
    _scene_point,
)


class NativeReceiverViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.config = {'latitude': -34.9, 'longitude': 138.6}
        self.rows = [{
            'icao': 'ABC123', 'callsign': 'TEST123', 'latitude': -34.7,
            'longitude': 138.8, 'position_time': 1000,
            'altitude_baro': 12000, 'track': 75,
            'trail': [
                [-35.0, 138.5, 950],
                [-34.9, 138.6, 970],
                [-34.7, 138.8, 1000],
            ],
        }]

    def test_fresh_aircraft_require_configured_station_and_recent_position(self):
        positions, message = _fresh_positions(self.rows, self.config, now=1000)
        self.assertEqual(message, '')
        self.assertEqual(len(positions), 1)
        self.assertGreater(positions[0]['distance_nm'], 0)
        self.assertGreaterEqual(positions[0]['bearing_deg'], 0)

        stale, _ = _fresh_positions(self.rows, self.config, now=1100)
        self.assertEqual(stale, [])
        missing, message = _fresh_positions(self.rows, {}, now=1000)
        self.assertEqual(missing, [])
        self.assertIn('antenna coordinates', message)

    def test_coverage_samples_include_current_and_recent_observed_trail(self):
        samples = _coverage_samples(self.rows, self.config, now=1000)
        self.assertEqual(len(samples), 3)
        current = next(sample for sample in samples if sample['position_time'] == 1000)
        self.assertEqual(current['altitude_ft'], 12000)
        self.assertTrue(all(sample['altitude_ft'] is None
                            for sample in samples if sample['position_time'] < 1000))

        self.assertEqual(_coverage_samples(self.rows, self.config, now=1000 + COVERAGE_HISTORY_SECONDS + 1), [])

    def test_perspective_projection_responds_to_rotation_and_height(self):
        level = _scene_point(10, 0, None, 0, 45)
        rotated = _scene_point(10, 0, None, 90, 45)
        raised = _scene_point(10, 0, 10000, 0, 45)
        self.assertNotEqual(level, rotated)
        self.assertGreater(raised[1], level[1])

    def test_perspective_canvas_excludes_stale_and_selects_live_aircraft(self):
        canvas = _PerspectiveCanvas()
        canvas.resize(800, 520)
        canvas.show()
        self.addCleanup(canvas.close)
        canvas.set_data(self.rows, self.config, now=1000)
        self.app.processEvents()
        self.assertEqual(len(canvas.positions), 1)
        selected = []
        canvas.aircraftSelected.connect(selected.append)
        marker = canvas._markers[0][1]
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         marker.toPoint())
        self.assertEqual(selected, ['ABC123'])

        canvas.set_data(self.rows, self.config, now=1100)
        self.assertEqual(canvas.positions, [])
        image = QImage(canvas.size(), QImage.Format.Format_ARGB32)
        canvas.render(image)
        self.assertFalse(image.isNull())

    def test_perspective_keyboard_rotates_and_resets(self):
        canvas = _PerspectiveCanvas()
        canvas.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        canvas.show()
        self.addCleanup(canvas.close)
        initial = canvas.yaw_deg
        QTest.keyClick(canvas, Qt.Key.Key_Right)
        self.assertEqual(canvas.yaw_deg, (initial + 5) % 360)
        QTest.keyClick(canvas, Qt.Key.Key_Home)
        self.assertEqual(canvas.zoom, 1)
        self.assertEqual(canvas.pitch_deg, 48)

    def test_coverage_canvas_keeps_observed_bearing_range_bins(self):
        canvas = _CoverageCanvas()
        canvas.resize(800, 520)
        canvas.show()
        self.addCleanup(canvas.close)
        canvas.set_data(self.rows, self.config, now=1000)
        self.assertEqual(len(canvas.samples), 3)
        self.assertEqual(sum(item is not None for item in canvas._envelope()), 3)
        self.assertTrue(any(item is not None for item in canvas._envelope()))
        self.app.processEvents()

    def test_coverage_history_expires_after_one_day(self):
        canvas = _CoverageCanvas()
        canvas.set_data(self.rows, self.config, now=1000)
        self.assertTrue(canvas.samples)
        canvas.set_data([], self.config, now=1000 + COVERAGE_HISTORY_SECONDS + 1)
        self.assertEqual(canvas.samples, {})

    def test_coverage_accepts_persistent_sector_and_altitude_bins(self):
        canvas = _CoverageCanvas()
        canvas.resize(800, 520)
        canvas.show()
        self.addCleanup(canvas.close)
        canvas.set_coverage({
            'mode': 'live',
            'hours': 24,
            'bucket_seconds': 60,
            'station': self.config,
            'points': [
                {'bearing_sector': 0, 'altitude_min_ft': 10000, 'altitude_max_ft': 14999,
                 'range_nm': 53.2, 'aircraft': 4, 'samples': 30},
                {'bearing_sector': 0, 'altitude_min_ft': 15000, 'altitude_max_ft': 19999,
                 'range_nm': 62.1, 'aircraft': 2, 'samples': 8},
                {'bearing_sector': 8, 'altitude_min_ft': 0, 'altitude_max_ft': 4999,
                 'range_nm': 12.8, 'aircraft': 1, 'samples': 7},
            ],
        })
        self.assertEqual(canvas.history_hours, 24)
        self.assertIsNone(canvas.history_points[0].get('icao'))
        envelope = canvas._envelope()
        self.assertEqual(envelope[0]['distance_nm'], 62.1)
        self.assertEqual(envelope[0]['altitude_ft'], 19999)
        self.assertEqual(envelope[8]['samples'], 7)
        # Historical altitudes are absolute MSL values. The plotted height is
        # relative to the antenna altitude supplied with the station record.
        canvas.set_coverage({
            'station': {**self.config, 'altitude_ft': 1000},
            'hours': 24,
            'points': [],
        })
        self.assertEqual(canvas.station_altitude_ft, 1000)
        plotted = canvas._polar_point(20, 30, 11000)
        expected = canvas._screen(20 * math.sin(math.radians(30)),
                                  20 * math.cos(math.radians(30)),
                                  10000)
        self.assertEqual(plotted, expected)
        image = QImage(canvas.size(), QImage.Format.Format_ARGB32)
        canvas.render(image)
        self.assertFalse(image.isNull())

    def test_invalid_coordinates_and_future_timestamps_are_ignored(self):
        invalid = [
            {'icao': 'BAD001', 'latitude': 91, 'longitude': 10, 'position_time': 1000},
            {'icao': 'BAD002', 'latitude': -34.8, 'longitude': 138.7, 'position_time': 1001},
        ]
        positions, _ = _fresh_positions(invalid, self.config, now=1000)
        self.assertEqual(positions, [])


if __name__ == '__main__':
    unittest.main()
