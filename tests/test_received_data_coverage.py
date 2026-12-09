"""Regression coverage for complete received-data display, recording and export."""
from __future__ import annotations

import csv
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work' / 'applibs'), str(ROOT / 'work' / 'desktoplibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from frw.activity import ActivityService, HistoryStore
from frw.aircraft import Aircraft
from frw.config import DEFAULT, Settings, validate
from frw.features import FEATURE_DEFAULT, validate_features
from frw.runtime import Receiver, ReceptionQuality
from frw.streams import Frame

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt
    from PySide6.QtWidgets import QApplication
    from frw.desktop import FlightRadarWindow
    from frw.native_details import NativeAircraftDetails
    from frw.native_map import _MapCanvas
    HAS_QT = True
except ImportError:
    HAS_QT = False

EPOCH = 1796400000.0
ICAO = '7C1234'


def _bits(*fields):
    value = 0
    for start, width, field in fields:
        value |= field << (56 - start - width)
    return value


def _wire(payload, df=17, altitude_code=0, icao=ICAO, timestamp=None, signal=None, corrected=None):
    header = ((df << 27) | (5 << 24) | int(icao, 16)) if df in (17, 18) else ((df << 27) | altitude_code)
    value = (header << 80) | (payload << 24)
    remainder = value
    for index in range(88):
        if remainder & (1 << (111 - index)):
            remainder ^= 0x1FFF409 << (87 - index)
    parity = (remainder & 0xFFFFFF) ^ (int(icao, 16) if df in (20, 21) else 0)
    return Frame((value | parity).to_bytes(14, 'big'), timestamp, signal, corrected)


class ReceivedDataBackendTests(unittest.TestCase):
    def test_receiver_clock_ticks_raw_frame_sbs_columns_and_diagnostics(self):
        cfg = validate({'latitude': -34.9, 'longitude': 138.6, 'range_nm': 50, 'aircraft_ttl': 300})
        tracker = Aircraft(cfg)

        # Valid ADS-B identity frame with 12 MHz ticks, signal and correction count
        ident = _wire(int('202CC371C32CE0', 16), timestamp=0x123456789ABC, signal=190, corrected=1)
        tracker.frame(ident, EPOCH)
        with patch('frw.aircraft.time.time', return_value=EPOCH):
            detail = tracker.detail(ICAO)
        self.assertEqual(detail['receiver_clock_ticks'], 0x123456789ABC)
        self.assertEqual(detail['last_raw_frame'], ident.data.hex().upper())
        self.assertEqual(detail['corrected_bits'], 1)
        self.assertAlmostEqual(detail['signal_dbfs'], -2.6, places=1)

        # Corrupt CRC frame, untrusted DF20 frame, reserved TC19 subtype 0, ambiguous Comm-B, out-of-range CPR
        bad_crc = Frame(ident.data[:-1] + bytes([ident.data[-1] ^ 0xFF]))
        tracker.frame(bad_crc, EPOCH + 1)
        untrusted = _wire(1 << 55, df=20, icao='AABBCC')
        tracker.frame(untrusted, EPOCH + 2)
        reserved = _wire(_bits((0, 5, 19), (5, 3, 0)))
        tracker.frame(reserved, EPOCH + 3)
        ambiguous = _wire(1 << 55, df=20, timestamp=0x222222222222)
        tracker.frame(ambiguous, EPOCH + 4)
        # Two CPR halves enter PipeDecoder's bootstrap cluster check; out-of-range resolved coordinate triggers range filter
        tracker.frame(Frame(bytes.fromhex('8D40621D58C382D690C8AC2863A7')), EPOCH + 5)
        tracker.frame(Frame(bytes.fromhex('8D40621D58C386435CC412692AD6')), EPOCH + 6)
        with tracker.lock:
            tracker._update('40621D', {'df': 17, 'typecode': 11, 'latitude': 52.2572, 'longitude': 3.9194}, EPOCH + 6.5)

        with patch('frw.aircraft.time.time', return_value=EPOCH + 6.5):
            snap = tracker.snapshot()
        diag = snap['diagnostics']
        self.assertGreaterEqual(diag['crc_fail'] + diag['crc_invalid'], 1)
        self.assertEqual(diag['untrusted_icao'], 1)
        self.assertEqual(diag['reserved_adsb'], 1)
        self.assertEqual(diag['ambiguous_commb'], 1)
        self.assertGreaterEqual(diag['bootstrap_held'], 1)
        self.assertGreaterEqual(diag['position_out_of_range'], 1)

        # Ambiguous Comm-B preserves header clock ticks and raw frame
        with patch('frw.aircraft.time.time', return_value=EPOCH + 4):
            after_amb = tracker.detail(ICAO)
        self.assertEqual(after_amb['receiver_clock_ticks'], 0x222222222222)
        self.assertGreater(len(after_amb['bds_candidates']), 1)

        # SBS input retains previously ignored metadata columns
        sbs_line = 'MSG,3,11,22,7C9999,33,2026/12/04,17:30:00.123,2026/12/04,17:30:00.456,QFA400,25000,420,180,-34.9,138.6,-512,1200,0,0,1,0'
        tracker.ingest_sbs(sbs_line, EPOCH + 7)
        with patch('frw.aircraft.time.time', return_value=EPOCH + 7):
            sbs_detail = tracker.detail('7C9999')
        self.assertEqual(sbs_detail['sbs_msg_type'], 3)
        self.assertEqual(sbs_detail['sbs_session_id'], '11')
        self.assertEqual(sbs_detail['sbs_aircraft_id'], '22')
        self.assertEqual(sbs_detail['sbs_flight_id'], '33')
        self.assertEqual(sbs_detail['sbs_generated'], '2026/12/04 17:30:00.123')
        self.assertEqual(sbs_detail['sbs_logged'], '2026/12/04 17:30:00.456')
        self.assertTrue(sbs_detail['sbs_ident'])

    def test_reception_quality_mode_ac_buffer_and_totals(self):
        with patch('frw.runtime.time.monotonic', return_value=100.0) as mono:
            quality = ReceptionQuality()
            quality.observe(Frame(bytes.fromhex('0020'), 500, 181, 0), False)
            quality.observe(Frame(bytes.fromhex('00A0'), 600, 128, 1), False)
            quality.observe(Frame(bytes(14), 700, 200, 0), True)
            snap = quality.snapshot()
            self.assertEqual(snap['mode_ac'], 2)
            self.assertEqual(len(snap['recent_mode_ac']), 2)
            newest = snap['recent_mode_ac'][0]
            oldest = snap['recent_mode_ac'][1]
            self.assertEqual(newest['hex'], '00A0')
            self.assertEqual(newest['possible_mode_a'], '0020')
            self.assertTrue(newest['spi'])
            self.assertIsNone(newest['possible_mode_c_ft'])
            self.assertEqual(oldest['possible_mode_a'], '0020')
            self.assertEqual(oldest['possible_mode_c_ft'], -1000)
            self.assertAlmostEqual(oldest['signal_dbfs'], -3.0, places=1)
            totals = quality.totals()
            self.assertEqual((totals['mode_s'], totals['accepted'], totals['mode_ac'], totals['clean_accepted']), (1, 1, 2, 1))
            mono.return_value = 165.0
            expired = quality.snapshot()
            self.assertEqual(expired['recent_mode_ac'], [])

    def test_sqlite_v2_to_v6_migration_rich_encounters_samples_and_quality_history(self):
        with tempfile.TemporaryDirectory(prefix='frw-v3-migrate-') as tmp:
            root = Path(tmp)
            db_path = root / 'airspace.sqlite3'
            now = EPOCH
            # Build a realistic pre-v3 (user_version=2) database
            with closing(sqlite3.connect(db_path)) as conn, conn:
                conn.executescript('''
                    CREATE TABLE sightings (
                     bucket INTEGER, mode TEXT, icao TEXT, messages INTEGER NOT NULL, positioned INTEGER NOT NULL,
                     max_alt REAL, max_speed REAL, min_distance REAL, PRIMARY KEY(bucket,mode,icao));
                    CREATE TABLE sources(bucket INTEGER,mode TEXT,source TEXT,messages INTEGER,PRIMARY KEY(bucket,mode,source));
                    CREATE TABLE encounters(
                     id TEXT PRIMARY KEY,icao TEXT,mode TEXT,first REAL,last REAL,callsign TEXT,messages INTEGER,
                     max_alt REAL,max_speed REAL,min_distance REAL,source TEXT);
                    CREATE TABLE callsign_history(mode TEXT, callsign TEXT, last REAL NOT NULL,
                     estimated INTEGER NOT NULL, PRIMARY KEY(mode,callsign));
                    CREATE TABLE samples(t REAL,mode TEXT,icao TEXT,lat REAL,lon REAL,alt REAL,speed REAL,track REAL);
                    CREATE TABLE coverage(bucket INTEGER,mode TEXT,sector INTEGER,distance REAL,PRIMARY KEY(bucket,mode,sector));
                    CREATE TABLE airport_hits(encounter TEXT,code TEXT,name TEXT,radius REAL,first REAL,last REAL,distance REAL,PRIMARY KEY(encounter,code));
                    CREATE TABLE alerts(id TEXT PRIMARY KEY,t REAL,icao TEXT,mode TEXT,event TEXT);
                    CREATE TABLE runtime(bucket INTEGER,mode TEXT,frames INTEGER,rejected INTEGER,seconds REAL,PRIMARY KEY(bucket,mode));
                    CREATE TABLE uploads(t INTEGER PRIMARY KEY,aircraft INTEGER);
                    PRAGMA user_version=2;
                ''')
                conn.execute(
                    'INSERT INTO encounters VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    ('legacy-enc-1', '7C0001', 'live', now - 1800, now - 1700, 'OLD1', 5, 18000, 320, 12.5, 'ADS-B'),
                )
                conn.execute('INSERT INTO callsign_history VALUES(?,?,?,?)', ('live', 'OLD1', now - 1700, 0))

            config = validate_features({'storage_mb': 16, 'sample_seconds': 5, 'retention_days': 30})
            store = HistoryStore(root)
            obs = [
                (now, 'live', {
                    'icao': '7C1234', 'callsign': 'QFA100', 'callsign_received': now,
                    'latitude': -34.95, 'longitude': 138.55, 'altitude': 12000, 'altitude_source': 'BARO',
                    'altitude_baro': 12000, 'altitude_gnss': 12450, 'groundspeed': 310, 'track': 185,
                    'vertical_rate': -1200, 'vr_source': 'BARO', 'squawk': '1234', 'on_ground': False,
                    'wake_vortex': 'Large', 'category': 3, 'emergency_state': 0,
                    'signal_dbfs': -4.2, 'corrected_bits': 1, 'indicated_airspeed': 260, 'true_airspeed': 305,
                    'mach': 0.512, 'heading': 182.5, 'roll': -4.5, 'selected_altitude': 9000,
                    'baro_pressure_setting': 1013.2, 'autopilot': True, 'supported_bds': ['0,5', '4,0', '5,0'],
                    'wind_speed': 35, 'static_air_temperature': -12.5, 'data_source': 'ADS-B',
                }),
                (now + 10, 'live', {
                    'icao': '7C1234', 'callsign': 'QFA100',
                    'latitude': -35.10, 'longitude': 138.60, 'altitude': 10000, 'altitude_source': 'BARO',
                    'groundspeed': 290, 'track': 185, 'vertical_rate': -1500, 'vr_source': 'BARO',
                    'squawk': '7700', 'on_ground': False, 'wake_vortex': 'Large', 'emergency_state': 1,
                    'signal_dbfs': -6.2, 'corrected_bits': 0, 'data_source': 'ADS-B',
                }),
            ]
            quality_delta = {
                'mode_s': 40, 'accepted': 35, 'rejected': 5, 'mode_ac': 8,
                'levels': 40, 'power': 20.0, 'strong': 10,
                'measured_corrections': 40, 'corrected': 4, 'clean_accepted': 31,
                'crc_fail': 3, 'untrusted_icao': 1, 'position_rejected': 1, 'seconds': 10.0,
            }
            store.write(obs, [], config, (-34.92, 138.60), runtime=(now, 'live', 48, 5, 10.0), quality=(now, 'live', quality_delta))

            with closing(sqlite3.connect(db_path)) as conn:
                self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 6)
                self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

            report = store.report(config, hours=24, mode='live', now=now + 30)
            by_icao = {row['icao']: row for row in report['encounters']}
            self.assertIn('7C0001', by_icao)  # Legacy v2 row preserved
            enc = by_icao['7C1234']
            self.assertEqual((enc['min_alt'], enc['max_alt']), (10000, 12000))
            self.assertEqual(enc['squawk'], '7700')
            self.assertEqual(enc['category'], 'Large')
            self.assertEqual(enc['emergency_state'], 1)
            self.assertAlmostEqual(enc['mean_dbfs'], -5.2, places=1)
            self.assertEqual(enc['corrected_count'], 1)
            self.assertEqual((enc['min_vr'], enc['max_vr']), (-1500, -1200))
            self.assertGreater(enc['max_distance'], enc['min_distance'])

            self.assertEqual(report['summary']['samples'], 2)
            self.assertEqual(len(report['samples']), 2)
            first_sample = report['samples'][-1]  # chronological first (report ordered DESC)
            self.assertEqual(first_sample['callsign'], 'QFA100')
            self.assertEqual(first_sample['alt_gnss'], 12450)
            self.assertEqual(first_sample['vr'], -1200)
            self.assertEqual(first_sample['ias'], 260)
            self.assertEqual(first_sample['tas'], 305)
            self.assertAlmostEqual(first_sample['mach'], 0.512, places=3)
            self.assertEqual(first_sample['selected_alt'], 9000)
            self.assertAlmostEqual(first_sample['pressure_hpa'], 1013.2, places=1)
            extra = json.loads(first_sample['extra_json'])
            self.assertEqual(extra['supported_bds'], ['0,5', '4,0', '5,0'])
            self.assertTrue(extra['autopilot'])
            self.assertEqual(extra['wind_speed'], 35)
            self.assertEqual(extra['static_air_temperature'], -12.5)

            self.assertEqual(report['summary']['mode_ac'], 8)
            self.assertEqual(report['summary']['crc_fail'], 3)
            self.assertEqual(report['summary']['untrusted_icao'], 1)
            self.assertEqual(report['summary']['position_rejected'], 1)
            self.assertAlmostEqual(report['summary']['mean_dbfs'], -3.0, places=1)
            self.assertAlmostEqual(report['summary']['strong_pct'], 25.0, places=1)
            self.assertAlmostEqual(report['summary']['corrected_pct'], 10.0, places=1)
            self.assertEqual(len(report['quality']), 1)
            self.assertEqual(report['quality'][0]['mode_ac'], 8)

            # Retention pruning also cleans old quality_history rows
            store.write([], [], config, None, quality=(now - 45 * 86400, 'live', quality_delta))
            with closing(sqlite3.connect(db_path)) as conn:
                store.prune(conn, config, now)
                count = conn.execute('SELECT COUNT(*) FROM quality_history').fetchone()[0]
                self.assertEqual(count, 1)

    def test_activity_service_records_quality_deltas_across_reconnect(self):
        with tempfile.TemporaryDirectory(prefix='frw-svc-quality-') as tmp:
            state = {
                'quality_id': 1, 'aircraft_id': 1,
                'mode_s': 10, 'accepted': 9, 'rejected': 1, 'mode_ac': 3,
                'levels': 10, 'power': 5.0, 'strong': 2,
                'measured_corrections': 10, 'corrected': 1, 'clean_accepted': 8,
                'crc_fail': 1, 'untrusted_icao': 0, 'position_rejected': 0,
            }
            service = ActivityService(Path(tmp), quality_status=lambda: dict(state))
            service.start(validate({}))
            time.sleep(0.7)
            # Simulate receiver reconnect creating a fresh ReceptionQuality object
            state.update(quality_id=2, mode_s=5, accepted=5, mode_ac=2, levels=5, power=2.5, strong=1,
                         measured_corrections=5, corrected=0, clean_accepted=5)
            time.sleep(0.7)
            service.stop()
            report = service.store.report(service.settings.value, hours=1, mode='live')
            self.assertEqual(report['summary']['mode_ac'], 5)
            self.assertEqual(report['summary']['crc_fail'], 1)
            self.assertTrue(report['quality'])
            self.assertEqual(sum(row['mode_s'] for row in report['quality']), 15)


@unittest.skipUnless(HAS_QT, 'PySide6 unavailable')
class ReceivedDataUiAndExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.01)
        self.fail('Timed out waiting for Qt UI update')

    def test_native_details_displays_lists_clock_ticks_raw_frame_and_sbs(self):
        widget = NativeAircraftDetails()
        widget.resize(400, 800)
        widget.show()
        self.app.processEvents()
        try:
            now = time.time()
            widget.set_detail({
                'icao': '7C1234', 'callsign': 'QFA100', 'data_source': 'Mode S / Comm-B',
                'last_seen': now, 'seen': 0, 'messages': 15,
                'supported_bds': ['0,5', '4,0', '5,0', '6,0'],
                'bds_candidates': ['5,0', '6,0'],
                'receiver_clock_ticks': 987654321,
                'last_raw_frame': '8D40621D58C382D690C8AC2863A7',
                'sbs_generated': '2026/12/04 17:30:00.123',
                'field_times': {
                    'supported_bds': now, 'bds_candidates': now,
                    'receiver_clock_ticks': now, 'last_raw_frame': now, 'sbs_generated': now,
                },
                'field_sources': {'supported_bds': 'Mode S / Comm-B DF20 BDS 1,7'},
            })
            self.app.processEvents()
            self.assertEqual(widget.rows['supported_bds'][0].text(), '0,5, 4,0, 5,0, 6,0')
            self.assertEqual(widget.extra_rows['bds_candidates'][0].text(), 'Ambiguous BDS candidates')
            self.assertEqual(widget.extra_rows['bds_candidates'][1].text(), '5,0, 6,0')
            self.assertEqual(widget.extra_rows['receiver_clock_ticks'][0].text(), 'Receiver 12 MHz clock ticks')
            self.assertEqual(widget.extra_rows['receiver_clock_ticks'][1].text(), '987654321')
            self.assertEqual(widget.extra_rows['last_raw_frame'][1].text(), '8D40621D 58C382D6 90C8AC28 63A7')
            self.assertEqual(widget.extra_rows['sbs_generated'][0].text(), 'SBS generated timestamp')
            self.assertEqual(widget.extra_rows['sbs_generated'][1].text(), '2026/12/04 17:30:00.123')
        finally:
            widget.close()
            widget.deleteLater()
            self.app.processEvents()

    def test_statistics_samples_quality_mode_ac_and_expanded_csv_exports(self):
        with tempfile.TemporaryDirectory(prefix='frw-ui-coverage-') as tmp:
            root = Path(tmp)
            settings = Settings(root)
            settings.save({**DEFAULT, 'latitude': -34.92, 'longitude': 138.60})
            receiver = Receiver(settings, ROOT / 'work' / 'runtime')
            with (
                patch.object(_MapCanvas, '_pump_tiles'),
                patch('frw.desktop.QSettings', return_value=QSettings(str(root / 'ui.ini'), QSettings.Format.IniFormat)),
            ):
                window = FlightRadarWindow(receiver)
                window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
                window.show()
                try:
                    self.wait(lambda: window.feature_model.loaded and bool(window.last_status))
                    window.timer.stop()
                    window.activation_timer.stop()

                    # 1. NativePages shows Mode A/C table and decoder diagnostics breakdown
                    window.pages.update_status({
                        'state': 'receiving', 'input': 'usb', 'error': '',
                        'quality': {
                            'seconds': 60, 'settings': '2.4 MHz', 'mode_s': 100, 'accepted': 90,
                            'mode_ac': 2, 'accepted_rate': 1.5, 'clean_rate': 1.2,
                            'mean_dbfs': -4.0, 'strong_pct': 40.0, 'corrected_pct': 10.0,
                            'recent_mode_ac': [
                                {'time': time.time(), 'hex': '0020', 'possible_mode_a': '0020',
                                 'spi': False, 'possible_mode_c_ft': -1000, 'signal_dbfs': -3.0},
                            ],
                        },
                        'diagnostics': {'crc_fail': 4, 'untrusted_icao': 2, 'ambiguous_commb': 3},
                        'capture': {'enabled': False},
                        'feeder': {'state': 'stopped', 'monitor': {}},
                    })
                    self.assertFalse(window.pages.diagnostics_summary.isHidden())
                    self.assertIn('CRC fail 4', window.pages.diagnostics_summary.text())
                    self.assertIn('untrusted ICAO 2', window.pages.diagnostics_summary.text())
                    self.assertFalse(window.pages.mode_ac_table.isHidden())
                    self.assertEqual(window.pages.mode_ac_table.rowCount(), 1)
                    self.assertEqual(window.pages.mode_ac_table.item(0, 2).text(), '0020')
                    self.assertEqual(window.pages.mode_ac_table.item(0, 4).text(), '-1,000')

                    # 2. StatisticsPage shows all 6 tabs, filters samples, and exports samples + quality CSVs
                    now = time.time()
                    cfg = receiver.activity.settings.value
                    receiver.activity.store.write(
                        [(now, 'live', {
                            'icao': '7C1234', 'callsign': 'QFA100', 'callsign_received': now,
                            'latitude': -34.95, 'longitude': 138.55, 'altitude': 15000, 'altitude_source': 'BARO',
                            'groundspeed': 350, 'track': 90, 'vertical_rate': 500, 'squawk': '4321',
                            'on_ground': False, 'wake_vortex': 'Large', 'signal_dbfs': -5.0,
                            'supported_bds': ['0,5', '4,0'], 'data_source': 'ADS-B',
                        })],
                        [], cfg, (-34.92, 138.60),
                        runtime=(now, 'live', 20, 2, 5.0),
                        quality=(now, 'live', {
                            'mode_s': 18, 'accepted': 16, 'rejected': 2, 'mode_ac': 4,
                            'levels': 18, 'power': 9.0, 'strong': 6,
                            'measured_corrections': 18, 'corrected': 2, 'clean_accepted': 14,
                            'crc_fail': 2, 'untrusted_icao': 0, 'position_rejected': 0, 'seconds': 5.0,
                        }),
                    )
                    page = window.statistics_page
                    self.assertEqual(page.tabs.count(), 6)
                    window.tabs.setCurrentWidget(page)
                    page.refresh()
                    self.wait(lambda: not page.pending and len(page.report.get('samples') or []) == 1)
                    self.assertEqual(page.samples.rowCount(), 1)
                    self.assertEqual(page.quality_table.rowCount(), 1)
                    page.sample_filter.setText('NO-MATCH')
                    self.assertEqual(page.samples.rowCount(), 0)
                    page.sample_filter.setText('QFA100')
                    self.assertEqual(page.samples.rowCount(), 1)

                    sample_csv = root / 'samples.csv'
                    page.tabs.setCurrentIndex(4)
                    with patch('frw.native_features.QFileDialog.getSaveFileName', return_value=(str(sample_csv), 'CSV')):
                        page.export()
                    self.assertIn('QFA100', sample_csv.read_text('utf-8-sig'))

                    quality_csv = root / 'quality.csv'
                    page.tabs.setCurrentIndex(5)
                    with patch('frw.native_features.QFileDialog.getSaveFileName', return_value=(str(quality_csv), 'CSV')):
                        page.export()
                    self.assertIn('mode_ac', quality_csv.read_text('utf-8-sig'))

                    # 3. Expanded desktop CSV export includes rich local telemetry and excludes FR24 API data
                    window.rows = [{
                        'icao': '7C1234', 'callsign': '=QFA100', 'latitude': -34.95, 'longitude': 138.55,
                        'altitude': 15000, 'altitude_source': 'BARO', 'groundspeed': 350, 'track': 90,
                        'vertical_rate': 500, 'squawk': '4321', 'on_ground': False,
                        'signal_dbfs': -5.1, 'corrected_bits': 1, 'selected_altitude': 20000,
                        'supported_bds': ['0,5', '4,0'], 'wind_speed': 42,
                        'receiver_clock_ticks': 123456, 'last_raw_frame': '8D7C123458C382D690C8AC2863A7',
                        'data_source': 'ADS-B', 'messages': 25, 'seen': 1.2,
                    }]
                    window._merged_rows = window.rows + [{
                        'icao': 'FR24:999', 'source': 'fr24-api', 'callsign': 'API-SECRET',
                        'latitude': -34.9, 'longitude': 138.6,
                    }]
                    csv_path = root / 'aircraft-expanded.csv'
                    with patch('frw.desktop.QFileDialog.getSaveFileName', return_value=(str(csv_path), 'CSV')):
                        window.export_aircraft()
                    with csv_path.open('r', encoding='utf-8-sig', newline='') as fh:
                        rows = list(csv.DictReader(fh))
                    self.assertEqual(len(rows), 1)
                    rec = rows[0]
                    self.assertEqual(rec['callsign'], "'=QFA100")
                    self.assertEqual(rec['signal_dbfs'], '-5.1')
                    self.assertEqual(rec['corrected_bits'], '1')
                    self.assertEqual(rec['supported_bds'], '0,5, 4,0')
                    self.assertEqual(rec['selected_altitude'], '20000')
                    self.assertEqual(rec['wind_speed'], '42')
                    self.assertEqual(rec['receiver_clock_ticks'], '123456')
                    self.assertEqual(rec['last_raw_frame'], '8D7C123458C382D690C8AC2863A7')
                    self.assertTrue(rec['distance_nm'])
                    self.assertTrue(rec['bearing_deg'])
                    self.assertNotIn('API-SECRET', csv_path.read_text('utf-8-sig'))
                finally:
                    window.close()
                    self.wait(lambda: window._can_close)
                    window.dispatcher.pool.shutdown(wait=True)
                    window.dispatcher.mutations.shutdown(wait=True)
                    window.deleteLater()
                    self.app.processEvents()
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    receiver.log.close()

    def test_web_ui_expanded_csv_and_detail_labels(self):
        app_js = (ROOT / 'src' / 'frw' / 'web' / 'app.js').read_text(encoding='utf-8')
        details_js = (ROOT / 'src' / 'frw' / 'web' / 'details.js').read_text(encoding='utf-8')
        for key in ('signal_dbfs', 'corrected_bits', 'supported_bds', 'receiver_clock_ticks', 'last_raw_frame', 'vertical_rate', 'squawk'):
            self.assertIn(f"'{key}'", app_js)
        for label in ('receiver_clock_ticks', 'last_raw_frame', 'sbs_generated'):
            self.assertIn(label, details_js)


if __name__ == '__main__':
    unittest.main()
