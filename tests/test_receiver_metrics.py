"""Receiver metrics remain measured-only and survive bounded history storage."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work' / 'applibs'), str(ROOT / 'work' / 'desktoplibs')]

from frw.activity import ActivityService, HistoryStore
from frw.features import validate_features
from frw.runtime import ReceptionQuality
from frw.streams import Frame


class ReceiverMetricTests(unittest.TestCase):
    def test_quality_counts_df_and_input_bytes_with_observed_only_rates(self):
        quality = ReceptionQuality()
        quality.observe_input_bytes(120)
        quality.observe(Frame(bytes.fromhex('8D40621D58C382D690C8AC2863A7'), signal=180), True)
        report = quality.snapshot()
        self.assertEqual(report['input_bytes'], 120)
        self.assertTrue(report['measurement_observed'])
        self.assertEqual(report['df_counts'], {'DF17': 1})
        self.assertEqual(report['df_counts_60s'], {'DF17': 1})
        self.assertIsNotNone(report['message_rates']['bytes'])
        self.assertEqual(report['input_byte_source'], '')

    def test_sbs_quality_exposes_bytes_but_not_raw_frame_rates(self):
        quality = ReceptionQuality({'receiver': 'sbs-tcp'})
        quality.input_byte_source = 'TCP input bytes'
        quality.observe_input_bytes(80)
        report = quality.snapshot()
        self.assertEqual(report['metrics_mode'], 'sbs_reports')
        self.assertIsNone(report['mode_s'])
        self.assertIsNone(report['mode_ac'])
        self.assertIsNone(report['message_rates']['mode_s'])
        self.assertIsNone(report['message_rates']['mode_ac'])
        self.assertIsNone(report['df_counts'])
        self.assertIsNotNone(report['message_rates']['bytes'])

    def test_history_migrates_v3_and_merges_measured_metrics(self):
        with tempfile.TemporaryDirectory(prefix='frw-metrics-migration-') as tmp:
            store = HistoryStore(tmp)
            config = validate_features({'storage_mb': 16})
            conn = store.connect(config, prune=False)
            conn.execute('PRAGMA user_version=3')
            conn.close()
            now = 1796400000.0
            store.write([], [], config, None, quality=(now, 'live', {
                'mode_s': 5, 'mode_ac': 1, 'input_bytes': 100, 'byte_source': 'TCP input bytes',
                'df_counts': {'DF17': 4, 'DF11': 1}, 'seconds': 5,
            }))
            store.write([], [], config, None, quality=(now + 20, 'live', {
                'mode_s': 2, 'input_bytes': 50, 'byte_source': 'TCP input bytes',
                'df_counts': {'DF17': 2}, 'seconds': 5,
            }))
            conn = store.connect(config, prune=False)
            row = conn.execute('SELECT * FROM quality_history').fetchone()
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 6)
            self.assertEqual(row['input_bytes'], 150)
            self.assertEqual(row['byte_source'], 'TCP input bytes')
            self.assertEqual(json.loads(row['df_counts_json']), {'DF17': 6, 'DF11': 1})
            conn.close()

    def test_v5_coverage_migration_marks_old_site_as_unattributed(self):
        with tempfile.TemporaryDirectory(prefix='frw-metrics-v5-') as tmp:
            store = HistoryStore(tmp)
            config = validate_features({'storage_mb': 16})
            conn = store.connect(config, prune=False)
            conn.execute('DROP TABLE coverage_volume')
            conn.execute('''CREATE TABLE coverage_volume(
                bucket INTEGER,mode TEXT,bearing INTEGER,altitude_bin INTEGER,icao TEXT,range_nm REAL,
                PRIMARY KEY(bucket,mode,bearing,altitude_bin,icao))''')
            conn.execute('INSERT INTO coverage_volume VALUES(1,"live",0,2,"7C1234",20)')
            conn.execute('PRAGMA user_version=5')
            conn.commit()
            conn.close()
            conn = store.connect(config, prune=False)
            try:
                row = conn.execute('SELECT station_key FROM coverage_volume').fetchone()
                self.assertEqual(row['station_key'], 'legacy')
                self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 6)
            finally:
                conn.close()

    def test_history_omits_unobserved_minutes_and_coverage_uses_reported_altitude(self):
        with tempfile.TemporaryDirectory(prefix='frw-metrics-history-') as tmp:
            service = ActivityService(Path(tmp))
            now = __import__('time').time()
            config = service.settings.value
            service.store.write([], [], config, (-34.9, 138.6), quality=(now, 'live', {
                'mode_s': 7, 'mode_ac': 1, 'input_bytes': None, 'byte_source': None,
                'df_counts': {'DF17': 7}, 'seconds': 4,
            }))
            obs = [(now, 'live', {'icao': '7C1234', 'latitude': -34.8, 'longitude': 138.6,
                                  'altitude': 12000, 'groundspeed': 300, 'data_source': 'ADS-B'})]
            service.store.write(obs, [], config, (-34.9, 138.6), station_altitude_ft=100)
            # A moved station must not inherit range measurements relative to the old site.
            service.store.write(obs, [], config, (-34.95, 138.6), station_altitude_ft=100)
            service.station = (-34.9, 138.6)
            service.station_altitude_ft = 100
            # Persist one SBS-only minute: aircraft count is available, raw metrics are not.
            sbs_time = int(now // 60) * 60 + 65
            service.store.write([(sbs_time, 'live', {'icao': '7C5678', 'latitude': -34.8,
                'longitude': 138.6, 'altitude': 12000, 'groundspeed': 300,
                'data_source': 'SBS/BaseStation input'})], [], config, (-34.9, 138.6), station_altitude_ft=100)
            performance = service.performance_history()
            observed = {point['t']: point for point in performance['points']}
            first_minute = int(now // 60) * 60
            self.assertEqual(observed[first_minute]['mode_s'], 7)
            self.assertIsNone(observed[first_minute]['input_bytes'])
            self.assertEqual(observed[first_minute]['aircraft'], 1)
            self.assertIsNone(observed[sbs_time // 60 * 60]['mode_s'])
            self.assertEqual(observed[sbs_time // 60 * 60]['aircraft'], 1)
            self.assertEqual(observed[sbs_time // 60 * 60]['metrics_mode'], 'reports_only')
            self.assertIsNone(observed[sbs_time // 60 * 60]['df_counts'])
            coverage = service.coverage_volume()
            self.assertEqual(coverage['station']['altitude_ft'], 100)
            self.assertEqual(len(coverage['points']), 1)
            point = coverage['points'][0]
            self.assertEqual(point['altitude_min_ft'], 10000)
            self.assertEqual(point['altitude_max_ft'], 15000)
            self.assertEqual(point['aircraft'], 2)
            with closing(service.store.connect(config, prune=False)) as conn:
                self.assertEqual(conn.execute('SELECT COUNT(DISTINCT station_key) FROM coverage_volume').fetchone()[0], 2)

    def test_disabled_history_returns_empty_explicit_state(self):
        with tempfile.TemporaryDirectory(prefix='frw-metrics-off-') as tmp:
            service = ActivityService(Path(tmp))
            service.settings.value['history_enabled'] = False
            self.assertFalse(service.performance_history()['history_enabled'])
            self.assertEqual(service.performance_history()['points'], [])
            self.assertEqual(service.coverage_volume()['points'], [])


if __name__ == '__main__':
    unittest.main()
