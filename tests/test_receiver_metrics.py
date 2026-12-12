"""Receiver metrics remain measured-only and survive bounded history storage."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work' / 'applibs'), str(ROOT / 'work' / 'desktoplibs')]

from frw.activity import ActivityService, HistoryStore
from frw.aircraft import Aircraft, MessageWindow
from frw.features import validate_features
from frw.reception import StationJournal, station_pulse
from frw.runtime import ReceptionQuality
from frw.streams import Frame


class ReceiverMetricTests(unittest.TestCase):
    def test_station_changes_are_bounded_private_ordered_and_isolated(self):
        journal = StationJournal()
        base = dict(input='usb', state='receiving', last_message_age=0,
                    aircraft=[{'icao': 'SECRET'}], error='PRIVATE')
        recent = station_pulse(base, 100)
        quiet = station_pulse(dict(base, last_message_age=31), 131)
        journal.observe(recent, 1, 100)
        self.assertEqual(len(journal.observe(recent, 2, 110)['changes']), 1)
        reading = journal.observe(quiet, 4, 131)
        self.assertEqual(reading['destination'], 'performance')
        self.assertEqual(reading['utc'], '1970-01-01 00:02:11')
        reading['changes'][0]['label'] = 'tampering'
        late = journal.observe(recent, 3, 130)
        self.assertEqual([item['label'] for item in late['changes']], ['Quiet input', 'Receiving'])
        for sequence in range(5, 100):
            reading = journal.observe(recent if sequence % 2 else quiet, sequence, 200 + sequence)
        self.assertEqual(len(reading['changes']), 24)
        self.assertNotRegex(json.dumps(reading), 'SECRET|PRIVATE|tampering')
        for source, state, target in [('usb', 'error', 'logs'), ('usb', 'reconnecting', 'logs'),
                                      ('iq-file', 'receiving', 'receiver'), ('radarcape-http', 'receiving', 'receiver')]:
            sample = station_pulse(dict(input=source, state=state), 200)
            self.assertEqual(StationJournal().observe(sample, 1, 200)['destination'], target)

    def test_intervals_bound_memory_and_preserve_time_gaps(self):
        window = MessageWindow()
        for tick in range(15000):
            window.record(tick / 10)
        self.assertLessEqual(len(window.counts), 650)
        self.assertEqual(window.intervals(1499.9), [50] * 12)
        self.assertEqual(window.intervals(1509.9), [50] * 10 + [0, 0])
        self.assertEqual(window.intervals(1559.9), [0] * 12)
        window.record(1560)
        window.record(1555)
        self.assertEqual(window.intervals(1560), [0] * 10 + [1, 1])

    def test_delayed_report_at_capacity_keeps_newer_intervals(self):
        for delayed in (0, 50, 51, 420, 620, 649):
            with self.subTest(delayed=delayed):
                window = MessageWindow()
                for tick in range(651):
                    if tick != delayed:
                        window.record(tick / 10)
                window.record(delayed / 10)
                self.assertEqual(window.intervals(65), [50] * 12)
                self.assertLessEqual(len(window.counts), 650)
                window.record(65.1)
                self.assertEqual(window.intervals(65.1), [50] * 12)

    def test_pulse_distinguishes_transport_from_last_accepted_report(self):
        status = dict(input='usb', state='receiving', started=1000, message_intervals=[0] * 12)
        early = station_pulse(status, 1002)
        self.assertEqual(early['state'], 'waiting')
        self.assertEqual(early['counts'], [None] * 11 + [0])
        self.assertEqual(station_pulse(status, 1030)['state'], 'quiet')
        for age, expected in ((0, 'recent'), (29.9, 'recent'), (30, 'quiet'), (float('nan'), 'quiet')):
            with self.subTest(age=age):
                self.assertEqual(station_pulse(dict(status, last_message_age=age), 1100)['state'], expected)
        for state in ('stopped', 'starting', 'reconnecting', 'error'):
            report = station_pulse(dict(status, state=state, last_message_age=0), 1100)
            self.assertEqual((report['state'], report['counts'], report['age_seconds']), (state, [], None))

    def test_pulse_separates_playback_snapshots_and_safe_copy(self):
        row = dict(icao='DEAD01', callsign='PRIVATE', latitude=0, longitude=0)
        status = dict(state='receiving', started=10, input='iq-file', aircraft=[row, {}],
                      last_message_age=1, message_intervals=[1] * 12, error='private error')
        playback = station_pulse(status, 100)
        self.assertEqual((playback['state'], playback['tracked'], playback['positioned']), ('playback', 2, 1))
        self.assertIn('12 reports', playback['summary'])
        status.update(input='radarcape-http', radarcape=dict(updated_at=95, display_aircraft=[row]))
        snapshot = station_pulse(status, 100)
        self.assertEqual((snapshot['state'], snapshot['tracked'], snapshot['age_seconds']), ('snapshot', 1, 5))
        self.assertEqual(snapshot['counts'], [])
        self.assertEqual(station_pulse(status, 125)['state'], 'delayed')
        for item in (snapshot, playback):
            for value in ('PRIVATE', 'DEAD01', 'private error', 'latitude', 'longitude'):
                self.assertNotIn(value, json.dumps(item))

    def test_burst_rate_counts_all_reports_then_expires(self):
        aircraft = Aircraft({'latitude': None, 'aircraft_ttl': 60})
        for index in range(25000):
            aircraft._update('ABC123', {}, 1000 + index // 2500)
        with patch('frw.aircraft.time.time', return_value=1009.5):
            report = aircraft.snapshot()
            self.assertEqual(report['messages'], 25000)
            self.assertEqual(report['messages_per_second'], 2500.0)
        with patch('frw.aircraft.time.time', return_value=1010):
            self.assertEqual(aircraft.snapshot()['messages_per_second'], 2250.0)
        with patch('frw.aircraft.time.time', return_value=1019):
            self.assertEqual(aircraft.snapshot()['messages_per_second'], 0)

    def test_late_reports_do_not_rewind_last_contact(self):
        aircraft = Aircraft({'latitude': None, 'aircraft_ttl': 60})
        aircraft._update('ABC123', {}, 1020)
        aircraft._update('ABC124', {}, 1015)
        with patch('frw.aircraft.time.time', return_value=1021):
            self.assertEqual(aircraft.snapshot()['last_message_age'], 1)
        with patch('frw.aircraft.time.time', return_value=1019):
            self.assertGreaterEqual(aircraft.snapshot()['last_message_age'], 0)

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
        detached = quality.totals()
        detached['df_counts'].clear()
        self.assertEqual(quality.totals()['df_counts'], {'DF17': 1})

    def test_full_table_accepts_existing_tracks_without_repeated_pruning(self):
        aircraft = Aircraft({'latitude': None, 'aircraft_ttl': 60})
        for index in range(10000):
            aircraft._update(f'{index:06X}', {}, 1000)
        with patch.object(aircraft, 'prune', wraps=aircraft.prune) as prune:
            for index in range(100):
                aircraft._update('FFFFFE', {}, 1001)
                aircraft._update('000001', {}, 1001)
            self.assertEqual(prune.call_count, 1)
            self.assertEqual(len(aircraft.rows), 10000)
            self.assertEqual(aircraft.rows['000001']['messages'], 101)
            aircraft._update('FFFFFE', {}, 1061)
            self.assertEqual(list(aircraft.rows), ['FFFFFE'])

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
