"""Bounded structured history and rule alerts, independent of the diagnostic log.

Decoder callbacks only enqueue small, validated observations. SQLite, retention,
aggregation and delivery run outside both the decoder and GUI threads.
"""
from __future__ import annotations
import collections
import copy
import datetime as dt
import email.message
import hashlib
import json
import math
import queue
import smtplib
import sqlite3
import ssl
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any
from . import __version__
from .aircraft import distance_nm
from .features import FeatureSettings, matches, validate_endpoint

OBSERVATION_KEYS = (
    'icao', 'callsign', 'latitude', 'longitude', 'altitude', 'altitude_source',
    'altitude_baro', 'altitude_gnss', 'geo_minus_baro',
    'groundspeed', 'indicated_airspeed', 'true_airspeed', 'mach',
    'track', 'true_track', 'heading', 'magnetic_heading',
    'vertical_rate', 'vr_source', 'baro_vertical_rate', 'gnss_vertical_rate', 'inertial_vertical_rate',
    'roll', 'track_rate', 'squawk', 'on_ground',
    'wake_vortex', 'category', 'category_typecode', 'emergency_state',
    'selected_altitude', 'selected_altitude_source', 'selected_altitude_mcp', 'selected_altitude_fms',
    'selected_heading', 'baro_pressure_setting',
    'autopilot', 'vnav_mode', 'lnav_mode', 'altitude_hold_mode', 'approach_mode',
    'signal_dbfs', 'corrected_bits', 'version', 'nac_p', 'nac_v', 'sil', 'gva', 'sda', 'nic_baro',
    'tcas_operational', 'acas_operational', 'issued_ra', 'ra_active', 'ident_active', 'supported_bds',
    'df', 'typecode', 'subtype', 'bds',
    'wind_speed', 'wind_direction', 'static_air_temperature', 'static_pressure', 'humidity',
    'turbulence', 'wind_shear', 'microburst', 'icing', 'radio_height', 'wake_vortex_hazard',
    'data_source', 'field_ages', 'callsign_received',
)

SAMPLE_EXTRA_KEYS = (
    'altitude_baro', 'geo_minus_baro', 'true_track', 'magnetic_heading', 'track_rate',
    'selected_altitude_source', 'selected_altitude_mcp', 'selected_altitude_fms', 'selected_heading',
    'autopilot', 'vnav_mode', 'lnav_mode', 'altitude_hold_mode', 'approach_mode',
    'version', 'nac_p', 'nac_v', 'sil', 'gva', 'sda', 'nic_baro',
    'tcas_operational', 'acas_operational', 'issued_ra', 'ra_active', 'ident_active', 'supported_bds',
    'df', 'typecode', 'bds',
    'wind_speed', 'wind_direction', 'static_air_temperature', 'static_pressure', 'humidity',
    'turbulence', 'wind_shear', 'microburst', 'icing', 'radio_height', 'wake_vortex_hazard',
)

def plain(value, maximum=160):
    return ''.join(c for c in str(value) if ord(c) >= 32)[:maximum]

def station_key(station, altitude_ft=None):
    if not station or station[0] is None or station[1] is None:
        return None
    site = f'{float(station[0]):.6f},{float(station[1]):.6f},{altitude_ft if altitude_ft is not None else "unknown"}'
    return hashlib.sha256(site.encode('ascii')).hexdigest()[:24]

def quiet_now(config, timestamp):
    start, end = config['quiet_start'], config['quiet_end']
    if not start or start == end:
        return False
    clock = dt.datetime.fromtimestamp(timestamp).strftime('%H:%M')
    return start <= clock < end if start < end else clock >= start or clock < end

def alert_content(rule, row, timestamp, mode):
    identity = plain(row.get('callsign') or row['icao'])
    title = f"{'[PLAYBACK] ' if mode == 'playback' else ''}{plain(rule['name'], 80)} · {identity}"
    stamp = dt.datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec='seconds')
    parts = [f"{identity} · ICAO {row['icao']}", f"Rule: {plain(rule['name'])}", f"Received: {stamp}"]
    for key, label, unit in [('altitude', 'Altitude', 'ft'), ('groundspeed', 'Ground speed', 'kt'),
                            ('track', 'Ground track', '°'), ('vertical_rate', 'Vertical rate', 'ft/min'),
                            ('squawk', 'Squawk', '')]:
        value = row.get(key)
        if value is not None:
            source = row.get('altitude_source') if key == 'altitude' else row.get('vr_source') if key == 'vertical_rate' else None
            parts.append(f"{label}: {value} {unit}".strip() + (f' ({source})' if source else ''))
            if key in row.get('field_ages',{}):
                parts[-1]+=f" · {row['field_ages'][key]:g}s old"
    if row.get('latitude') is not None and row.get('longitude') is not None:
        parts.append(f"Position: {row['latitude']:.6f}, {row['longitude']:.6f}")
        if 'latitude' in row.get('field_ages',{}):
            parts[-1]+=f" · {row['field_ages']['latitude']:g}s old"
    if row.get('emergency_state') is not None:
        parts.append(f"Broadcast emergency state: {row['emergency_state']}")
    parts.append('Source: ' + plain(row.get('data_source', 'Unknown')))
    parts.append('Received observations; route and airport movements are not confirmed.')
    return title, '\n'.join(parts)

class AlertEngine:
    def __init__(self):
        self.states = collections.OrderedDict()
        self.last_global: collections.deque[float] = collections.deque()
        self.suppressed = 0

    def restore(self,events,now):
        for event in events:
            if event.get('rule_id') and now-event['time']<=86400:
                self.states[(event['rule_id'],event['icao'],event['mode'])]={'active':False,'seen':event['time'],'fired':event['time']}
                if now-event['time']<60:
                    self.last_global.append(event['time'])

    def process(self, row, timestamp, mode, config, station):
        if not config['alerts_enabled']:
            return []
        result = []
        for rule in config['rules']:
            if not rule['enabled'] or (mode == 'playback' and not rule['include_playback']):
                continue
            key = (rule['id'], row['icao'], mode)
            previous = self.states.pop(key, {'active': False, 'seen': 0, 'fired': -math.inf})
            matched = matches(row, rule['filter'], station)
            entering = matched and (not previous['active'] or timestamp - previous['seen'] > 120)
            previous.update(active=matched, seen=timestamp)
            if entering and timestamp - previous['fired'] >= rule['cooldown_seconds']:
                while self.last_global and timestamp - self.last_global[0] >= 60:
                    self.last_global.popleft()
                # Rate limiting is explicit; a busy rule cannot swamp the desktop or SMTP.
                previous['fired'] = timestamp
                if len(self.last_global) >= 20:
                    self.suppressed += 1
                else:
                    self.last_global.append(timestamp)
                    title, body = alert_content(rule, row, timestamp, mode)
                    result.append({'id': uuid.uuid4().hex, 'time': timestamp, 'rule': rule['name'],
                        'rule_id':rule['id'],
                        'icao': row['icao'], 'callsign': row.get('callsign', ''), 'mode': mode,
                        'title': title, 'body': body, 'channels': list(rule['channels']),
                        'quiet': quiet_now(config, timestamp), 'delivery': 'Quiet hours: saved in app' if quiet_now(config, timestamp) else 'Saved in app'})
            self.states[key] = previous
        while len(self.states) > 20000:
            self.states.popitem(last=False)
        return result

SCHEMA = '''
CREATE TABLE IF NOT EXISTS sightings (
 bucket INTEGER, mode TEXT, icao TEXT, messages INTEGER NOT NULL, positioned INTEGER NOT NULL,
 max_alt REAL, max_speed REAL, min_distance REAL, min_alt REAL, max_distance REAL,
 PRIMARY KEY(bucket,mode,icao));
CREATE TABLE IF NOT EXISTS sources(bucket INTEGER,mode TEXT,source TEXT,messages INTEGER,
 PRIMARY KEY(bucket,mode,source));
CREATE TABLE IF NOT EXISTS encounters(
 id TEXT PRIMARY KEY,icao TEXT,mode TEXT,first REAL,last REAL,callsign TEXT,messages INTEGER,
 max_alt REAL,max_speed REAL,min_distance REAL,source TEXT,
 min_alt REAL,max_distance REAL,squawk TEXT,category TEXT,emergency_state INTEGER,
 signal_sum REAL,signal_count INTEGER,corrected_count INTEGER,max_vr REAL,min_vr REAL);
CREATE INDEX IF NOT EXISTS encounter_lookup ON encounters(icao,mode,last);
CREATE INDEX IF NOT EXISTS encounter_time ON encounters(last);
CREATE TABLE IF NOT EXISTS callsign_history(mode TEXT, callsign TEXT, last REAL NOT NULL,
 estimated INTEGER NOT NULL, PRIMARY KEY(mode,callsign));
CREATE INDEX IF NOT EXISTS callsign_history_time ON callsign_history(last);
CREATE TABLE IF NOT EXISTS samples(
 t REAL,mode TEXT,icao TEXT,lat REAL,lon REAL,alt REAL,speed REAL,track REAL,
 callsign TEXT,alt_source TEXT,alt_gnss REAL,vr REAL,vr_source TEXT,squawk TEXT,
 on_ground INTEGER,category TEXT,emergency_state INTEGER,signal_dbfs REAL,corrected_bits INTEGER,
 ias REAL,tas REAL,mach REAL,heading REAL,roll REAL,selected_alt REAL,pressure_hpa REAL,
 data_source TEXT,extra_json TEXT);
CREATE INDEX IF NOT EXISTS sample_time ON samples(t,mode);
CREATE INDEX IF NOT EXISTS sample_aircraft ON samples(icao,mode,t);
CREATE TABLE IF NOT EXISTS coverage(bucket INTEGER,mode TEXT,sector INTEGER,distance REAL,
 PRIMARY KEY(bucket,mode,sector));
CREATE TABLE IF NOT EXISTS airport_hits(encounter TEXT,code TEXT,name TEXT,radius REAL,first REAL,last REAL,distance REAL,
 PRIMARY KEY(encounter,code));
CREATE INDEX IF NOT EXISTS airport_time ON airport_hits(last);
CREATE TABLE IF NOT EXISTS alerts(id TEXT PRIMARY KEY,t REAL,icao TEXT,mode TEXT,event TEXT);
CREATE INDEX IF NOT EXISTS alert_time ON alerts(t);
CREATE TABLE IF NOT EXISTS runtime(bucket INTEGER,mode TEXT,frames INTEGER,rejected INTEGER,seconds REAL,
 PRIMARY KEY(bucket,mode));
CREATE TABLE IF NOT EXISTS quality_history(
 bucket INTEGER,mode TEXT,mode_s INTEGER NOT NULL DEFAULT 0,accepted INTEGER NOT NULL DEFAULT 0,
 rejected INTEGER NOT NULL DEFAULT 0,mode_ac INTEGER NOT NULL DEFAULT 0,
 signal_levels INTEGER NOT NULL DEFAULT 0,signal_power REAL NOT NULL DEFAULT 0,
 strong_frames INTEGER NOT NULL DEFAULT 0,measured_corrections INTEGER NOT NULL DEFAULT 0,
 corrected_frames INTEGER NOT NULL DEFAULT 0,clean_accepted INTEGER NOT NULL DEFAULT 0,
 crc_fail INTEGER NOT NULL DEFAULT 0,untrusted_icao INTEGER NOT NULL DEFAULT 0,
 position_rejected INTEGER NOT NULL DEFAULT 0,seconds REAL NOT NULL DEFAULT 0,
 input_bytes INTEGER,byte_source TEXT,df_counts_json TEXT,metrics_mode TEXT,
 PRIMARY KEY(bucket,mode));
CREATE TABLE IF NOT EXISTS coverage_volume(
 bucket INTEGER,mode TEXT,station_key TEXT,bearing INTEGER,altitude_bin INTEGER,icao TEXT,range_nm REAL,
 PRIMARY KEY(bucket,mode,station_key,bearing,altitude_bin,icao));
CREATE INDEX IF NOT EXISTS coverage_volume_time ON coverage_volume(bucket,mode);
CREATE TABLE IF NOT EXISTS uploads(t INTEGER PRIMARY KEY,aircraft INTEGER);
'''

_MIGRATION_COLUMNS = {
    'sightings': (('min_alt', 'REAL'), ('max_distance', 'REAL')),
    'encounters': (
        ('min_alt', 'REAL'), ('max_distance', 'REAL'), ('squawk', 'TEXT'),
        ('category', 'TEXT'), ('emergency_state', 'INTEGER'),
        ('signal_sum', 'REAL'), ('signal_count', 'INTEGER'), ('corrected_count', 'INTEGER'),
        ('max_vr', 'REAL'), ('min_vr', 'REAL'),
    ),
    'samples': (
        ('callsign', 'TEXT'), ('alt_source', 'TEXT'), ('alt_gnss', 'REAL'),
        ('vr', 'REAL'), ('vr_source', 'TEXT'), ('squawk', 'TEXT'),
        ('on_ground', 'INTEGER'), ('category', 'TEXT'), ('emergency_state', 'INTEGER'),
        ('signal_dbfs', 'REAL'), ('corrected_bits', 'INTEGER'),
        ('ias', 'REAL'), ('tas', 'REAL'), ('mach', 'REAL'),
        ('heading', 'REAL'), ('roll', 'REAL'), ('selected_alt', 'REAL'),
        ('pressure_hpa', 'REAL'), ('data_source', 'TEXT'), ('extra_json', 'TEXT'),
    ),
}

class HistoryStore:
    def __init__(self, directory):
        self.path = Path(directory) / 'airspace.sqlite3'
        self.lock = threading.RLock()
        self._last_prune = 0.0
        self._last_pages = None
        self._report_cache: tuple[tuple[object, ...], float, dict[str, Any]] | None = None

    @staticmethod
    def _ensure_columns(connection):
        for table_name, columns in _MIGRATION_COLUMNS.items():
            existing = {row[1] for row in connection.execute(f'PRAGMA table_info({table_name})')}
            for col_name, col_type in columns:
                if col_name not in existing:
                    connection.execute(f'ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}')

    def connect(self, config, *, prune=True):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=3)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA temp_store=MEMORY')
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        if version < 6:
            if version < 2:
                connection.execute('PRAGMA auto_vacuum=FULL')
                connection.execute('PRAGMA journal_mode=DELETE')
            connection.executescript(SCHEMA)
            with connection:
                if version < 2:
                    connection.execute('''INSERT OR IGNORE INTO callsign_history
                        SELECT mode,UPPER(TRIM(callsign)),MAX(last),1 FROM encounters
                        WHERE TRIM(callsign)!='' GROUP BY mode,UPPER(TRIM(callsign))''')
                self._ensure_columns(connection)
                existing = {row[1] for row in connection.execute('PRAGMA table_info(quality_history)')}
                for name, kind in (('input_bytes', 'INTEGER'), ('byte_source', 'TEXT'), ('df_counts_json', 'TEXT'), ('metrics_mode', 'TEXT')):
                    if name not in existing:
                        connection.execute(f'ALTER TABLE quality_history ADD COLUMN {name} {kind}')
                volume_columns = {row[1] for row in connection.execute('PRAGMA table_info(coverage_volume)')}
                if volume_columns and 'station_key' not in volume_columns:
                    connection.execute('''CREATE TABLE coverage_volume_migrated(
                        bucket INTEGER,mode TEXT,station_key TEXT,bearing INTEGER,altitude_bin INTEGER,icao TEXT,range_nm REAL,
                        PRIMARY KEY(bucket,mode,station_key,bearing,altitude_bin,icao))''')
                    connection.execute('''INSERT INTO coverage_volume_migrated
                        SELECT bucket,mode,'legacy',bearing,altitude_bin,icao,range_nm FROM coverage_volume''')
                    connection.execute('DROP TABLE coverage_volume')
                    connection.execute('ALTER TABLE coverage_volume_migrated RENAME TO coverage_volume')
                    connection.execute('CREATE INDEX coverage_volume_time ON coverage_volume(bucket,mode)')
                connection.execute('PRAGMA user_version=6')
        # Reserve half of the selected history budget for the rollback journal.
        # Each transaction is bounded and no disk-based VACUUM copy is created.
        pages = max(256, (config['storage_mb'] * 1024 * 1024 // 2 - 524288) // 4096)
        if prune:
            self._report_cache = None
            now = time.time()
            self.prune(connection, config, now, target_pages=pages)
            self._last_prune = now
            self._last_pages = pages
        connection.execute(f'PRAGMA max_page_count={pages}')
        return connection

    @staticmethod
    def prune(connection, config, timestamp, target_pages=None):
        cutoff = timestamp - config['retention_days'] * 86400
        def remove_before(stamp):
            for table, field in [('sightings', 'bucket'), ('sources', 'bucket'), ('encounters', 'last'),
                                 ('samples', 't'), ('coverage', 'bucket'), ('airport_hits', 'last'),
                                 ('alerts', 't'), ('runtime', 'bucket'), ('quality_history', 'bucket'),
                                 ('coverage_volume', 'bucket'), ('uploads', 't'), ('callsign_history','last')]:
                connection.execute(f'DELETE FROM {table} WHERE {field} < ?', (stamp,))
            connection.commit()
        remove_before(cutoff)
        if target_pages is None:
            return
        # Prune oldest slices until the database fits, preserving the newest data.
        for _ in range(1000):
            used = connection.execute('PRAGMA page_count').fetchone()[0] - connection.execute('PRAGMA freelist_count').fetchone()[0]
            if used < target_pages * .90:
                break
            times = [r[0] for r in connection.execute('''SELECT MIN(bucket) FROM sightings UNION ALL
                SELECT MIN(t) FROM samples UNION ALL SELECT MIN(t) FROM alerts UNION ALL
                SELECT MIN(last) FROM encounters UNION ALL SELECT MIN(bucket) FROM runtime
                UNION ALL SELECT MIN(bucket) FROM quality_history
                UNION ALL SELECT MIN(bucket) FROM coverage_volume
                UNION ALL SELECT MIN(bucket) FROM coverage UNION ALL SELECT MIN(bucket) FROM sources
                UNION ALL SELECT MIN(last) FROM airport_hits UNION ALL SELECT MIN(t) FROM uploads
                UNION ALL SELECT MIN(last) FROM callsign_history''') if r[0] is not None]
            if not times:
                break
            remove_before(min(times) + 3600)

    def write(self, observations, events, config, station, runtime=None, upload=None, quality=None, station_altitude_ft=None):
        if not config['history_enabled'] and not events:
            return
        with self.lock:
            self._report_cache = None
            pages = max(256, (config['storage_mb'] * 1024 * 1024 // 2 - 524288) // 4096)
            need_prune = (
                self._last_pages is None
                or pages < self._last_pages
                or time.time() - self._last_prune >= 60.0
            )
            connection = self.connect(config, prune=need_prune)
            try:
                if config['history_enabled']:
                    if observations:
                        try:
                            self._observations(connection, observations, config, station, station_altitude_ft)
                        except sqlite3.OperationalError as error:
                            connection.rollback()
                            if getattr(error, 'sqlite_errorcode', None) != sqlite3.SQLITE_FULL:
                                raise
                            used = connection.execute('PRAGMA page_count').fetchone()[0]
                            self.prune(connection, config, time.time(), target_pages=max(256, used // 2))
                            self._last_prune = time.time()
                            for offset in range(0, len(observations), 50):
                                chunk = observations[offset:offset + 50]
                                for attempt in range(2):
                                    try:
                                        self._observations(connection, chunk, config, station, station_altitude_ft)
                                        connection.commit()
                                        break
                                    except sqlite3.OperationalError as inner:
                                        connection.rollback()
                                        if getattr(inner, 'sqlite_errorcode', None) != sqlite3.SQLITE_FULL or attempt:
                                            raise
                                        used = connection.execute('PRAGMA page_count').fetchone()[0]
                                        self.prune(connection, config, time.time(), target_pages=max(256, used // 2))
                                        self._last_prune = time.time()
                    if runtime:
                        timestamp, mode, frames, rejected, seconds = runtime
                        connection.execute('''INSERT INTO runtime VALUES(?,?,?,?,?) ON CONFLICT(bucket,mode) DO UPDATE SET
                            frames=frames+excluded.frames,rejected=rejected+excluded.rejected,seconds=seconds+excluded.seconds''',
                            (int(timestamp//60)*60, mode, frames, rejected, seconds))
                    if quality:
                        q_ts, q_mode, q = quality
                        bucket = int(q_ts//60)*60
                        old = connection.execute('SELECT input_bytes,byte_source,df_counts_json FROM quality_history WHERE bucket=? AND mode=?', (bucket, q_mode)).fetchone()
                        old_mode = connection.execute('SELECT metrics_mode FROM quality_history WHERE bucket=? AND mode=?', (bucket, q_mode)).fetchone()
                        old_df = json.loads(old['df_counts_json'] or '{}') if old else {}
                        for name, value in (q.get('df_counts') or {}).items():
                            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                                old_df[name] = int(old_df.get(name, 0)) + value
                        sources = {s for s in ((old['byte_source'] if old else None), q.get('byte_source')) if s}
                        byte_source = next(iter(sources)) if len(sources) == 1 else ('mixed' if sources else None)
                        modes = {m for m in ((old_mode['metrics_mode'] if old_mode else None), q.get('metrics_mode', 'raw_frames')) if m}
                        metrics_mode = next(iter(modes)) if len(modes) == 1 else 'mixed'
                        incoming_bytes = q.get('input_bytes')
                        connection.execute('''INSERT INTO quality_history(
                            bucket,mode,mode_s,accepted,rejected,mode_ac,signal_levels,signal_power,
                            strong_frames,measured_corrections,corrected_frames,clean_accepted,
                            crc_fail,untrusted_icao,position_rejected,seconds,input_bytes,byte_source,df_counts_json,metrics_mode)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                            ON CONFLICT(bucket,mode) DO UPDATE SET
                            mode_s=mode_s+excluded.mode_s,accepted=accepted+excluded.accepted,
                            rejected=rejected+excluded.rejected,mode_ac=mode_ac+excluded.mode_ac,
                            signal_levels=signal_levels+excluded.signal_levels,signal_power=signal_power+excluded.signal_power,
                            strong_frames=strong_frames+excluded.strong_frames,
                            measured_corrections=measured_corrections+excluded.measured_corrections,
                            corrected_frames=corrected_frames+excluded.corrected_frames,
                            clean_accepted=clean_accepted+excluded.clean_accepted,
                            crc_fail=crc_fail+excluded.crc_fail,untrusted_icao=untrusted_icao+excluded.untrusted_icao,
                            position_rejected=position_rejected+excluded.position_rejected,
                            seconds=seconds+excluded.seconds,
                            input_bytes=CASE WHEN excluded.input_bytes IS NULL THEN input_bytes ELSE COALESCE(input_bytes,0)+excluded.input_bytes END,
                            byte_source=excluded.byte_source,df_counts_json=excluded.df_counts_json,
                            metrics_mode=excluded.metrics_mode''',
                            (bucket, q_mode,
                             q.get('mode_s', 0), q.get('accepted', 0), q.get('rejected', 0), q.get('mode_ac', 0),
                             q.get('levels', 0), q.get('power', 0.0), q.get('strong', 0),
                             q.get('measured_corrections', 0), q.get('corrected', 0), q.get('clean_accepted', 0),
                             q.get('crc_fail', 0), q.get('untrusted_icao', 0), q.get('position_rejected', 0),
                             q.get('seconds', 0.0), incoming_bytes, byte_source,
                             json.dumps(old_df, separators=(',', ':')) if old_df else None, metrics_mode))
                    if upload:
                        connection.execute('INSERT OR IGNORE INTO uploads VALUES(?,?)', upload)
                for event in events:
                    connection.execute('INSERT OR REPLACE INTO alerts VALUES(?,?,?,?,?)',
                        (event['id'], event['time'], event['icao'], event['mode'], json.dumps(event)))
                connection.commit()
            finally:
                connection.close()

    @staticmethod
    def _observations(connection, observations, config, station, station_altitude_ft=None):
        grouped: dict[tuple[str, str], list[tuple[float, dict[str, Any]]]] = {}
        for timestamp, mode, row in observations:
            grouped.setdefault((mode, row['icao']), []).append((timestamp, row))
        segments=[]
        for key, entries in grouped.items():
            current: list[tuple[float, dict[str, Any]]] = []
            for entry in sorted(entries,key=lambda pair:pair[0]):
                if current and entry[0]-current[-1][0]>=1200:
                    segments.append((key,current));current=[]
                current.append(entry)
            if current:
                segments.append((key,current))
        sightings_agg: dict[tuple[int, str, str], list[Any]] = {}
        sources_agg: dict[tuple[int, str, str], int] = {}
        coverage_agg: dict[tuple[int, str, int], float] = {}
        volume_agg: dict[tuple[int, str, str, int, int, str], float] = {}
        airport_agg: dict[tuple[str, str], list[Any]] = {}
        sample_rows = []
        airports = config['airports']
        sample_seconds = config['sample_seconds']
        has_station = bool(station and station[0] is not None)
        site_key = None
        if has_station:
            st_lat, st_lon = station[0], station[1]
            site_key = station_key(station, station_altitude_ft)
            lat1 = math.radians(st_lat)
            sin_lat1, cos_lat1 = math.sin(lat1), math.cos(lat1)
        for (mode, icao), entries in segments:
            latest = entries[-1][1]
            callsign = next((row['callsign'].strip().upper() for _, row in reversed(entries)
                             if (row.get('callsign') or '').strip()), '')
            receptions: dict[str, float] = {}
            for _, row in entries:
                name = (row.get('callsign') or '').strip().upper()
                if name and row.get('callsign_received') is not None:
                    receptions[name] = max(row['callsign_received'], receptions.get(name, -math.inf))
            if receptions:
                connection.executemany('''INSERT INTO callsign_history VALUES(?,?,?,0)
                    ON CONFLICT(mode,callsign) DO UPDATE SET last=excluded.last,estimated=0
                    WHERE callsign_history.estimated=1 OR excluded.last>callsign_history.last''',
                    [(mode, name, stamp) for name, stamp in receptions.items()])
            first, last = entries[0][0], entries[-1][0]
            encounter = connection.execute('SELECT id,first,last FROM encounters WHERE icao=? AND mode=? ORDER BY last DESC LIMIT 1', (icao, mode)).fetchone()
            encounter_id = encounter['id'] if encounter and first - encounter['last'] < 1200 else uuid.uuid4().hex
            max_alt = min_alt = max_speed = min_dist = max_dist = None
            max_vr = min_vr = emergency_max = None
            enc_squawk = enc_category = ''
            sig_sum = 0.0
            sig_count = corr_count = 0
            last_sample = connection.execute('SELECT MAX(t) FROM samples WHERE icao=? AND mode=?', (icao, mode)).fetchone()[0] or -math.inf
            for timestamp, row in entries:
                bucket = int(timestamp//60)*60
                alt = row.get('altitude')
                spd = row.get('groundspeed')
                vr = row.get('vertical_rate')
                if alt is not None:
                    if max_alt is None or alt > max_alt:
                        max_alt = alt
                    if min_alt is None or alt < min_alt:
                        min_alt = alt
                if spd is not None and (max_speed is None or spd > max_speed):
                    max_speed = spd
                if vr is not None:
                    if max_vr is None or vr > max_vr:
                        max_vr = vr
                    if min_vr is None or vr < min_vr:
                        min_vr = vr
                sq = str(row.get('squawk') or '').strip()
                if sq:
                    enc_squawk = sq
                cat = str(row.get('wake_vortex') or '').strip() or (str(row['category']) if row.get('category') is not None else '')
                if cat:
                    enc_category = cat
                emg = row.get('emergency_state')
                if isinstance(emg, int) and not isinstance(emg, bool):
                    if emergency_max is None or emg > emergency_max:
                        emergency_max = emg
                sig = row.get('signal_dbfs')
                if isinstance(sig, (int, float)) and not isinstance(sig, bool) and math.isfinite(sig):
                    sig_sum += float(sig)
                    sig_count += 1
                cb = row.get('corrected_bits')
                if isinstance(cb, int) and not isinstance(cb, bool) and cb > 0:
                    corr_count += 1
                rlat, rlon = row.get('latitude'), row.get('longitude')
                position = (rlat, rlon) if rlat is not None and rlon is not None else None
                distance = distance_nm(st_lat, st_lon, *position) if position is not None and has_station else None
                if distance is not None:
                    if min_dist is None or distance < min_dist:
                        min_dist = distance
                    if max_dist is None or distance > max_dist:
                        max_dist = distance
                skey = (bucket, mode, icao)
                prev_s = sightings_agg.get(skey)
                if prev_s is None:
                    sightings_agg[skey] = [1, int(position is not None), alt, spd, distance, alt, distance]
                else:
                    prev_s[0] += 1
                    prev_s[1] += int(position is not None)
                    if alt is not None:
                        if prev_s[2] is None or alt > prev_s[2]:
                            prev_s[2] = alt
                        if prev_s[5] is None or alt < prev_s[5]:
                            prev_s[5] = alt
                    if spd is not None and (prev_s[3] is None or spd > prev_s[3]):
                        prev_s[3] = spd
                    if distance is not None:
                        if prev_s[4] is None or distance < prev_s[4]:
                            prev_s[4] = distance
                        if prev_s[6] is None or distance > prev_s[6]:
                            prev_s[6] = distance
                srckey = (bucket, mode, row.get('data_source', 'Unknown'))
                sources_agg[srckey] = sources_agg.get(srckey, 0) + 1
                if timestamp - last_sample >= sample_seconds:
                    extra = {k: row[k] for k in SAMPLE_EXTRA_KEYS if k in row and row[k] is not None and row[k] != ''}
                    extra_text = json.dumps(extra, separators=(',', ':')) if extra else None
                    on_g = row.get('on_ground')
                    sample_rows.append((
                        timestamp, mode, icao, rlat, rlon, alt, spd, row.get('track'),
                        (row.get('callsign') or '').strip().upper() or None,
                        row.get('altitude_source'), row.get('altitude_gnss'),
                        vr, row.get('vr_source'), sq or None,
                        int(on_g) if isinstance(on_g, bool) else None,
                        cat or None, emg if isinstance(emg, int) and not isinstance(emg, bool) else None,
                        sig if isinstance(sig, (int, float)) and not isinstance(sig, bool) and math.isfinite(sig) else None,
                        cb if isinstance(cb, int) and not isinstance(cb, bool) else None,
                        row.get('indicated_airspeed'), row.get('true_airspeed'), row.get('mach'),
                        row.get('heading') if row.get('heading') is not None else row.get('magnetic_heading'),
                        row.get('roll'),
                        row.get('selected_altitude') if row.get('selected_altitude') is not None else row.get('selected_altitude_mcp'),
                        row.get('baro_pressure_setting'),
                        row.get('data_source'), extra_text,
                    ))
                    last_sample = timestamp
                if distance is not None and position is not None and site_key is not None:
                    lat2 = math.radians(position[0])
                    delta = math.radians(position[1] - st_lon)
                    cos_lat2 = math.cos(lat2)
                    bearing = math.degrees(math.atan2(math.sin(delta) * cos_lat2, cos_lat1 * math.sin(lat2) - sin_lat1 * cos_lat2 * math.cos(delta))) % 360
                    sector = int((bearing + 22.5) // 45) % 8
                    ckey = (bucket, mode, sector)
                    prev_c = coverage_agg.get(ckey)
                    if prev_c is None or distance > prev_c:
                        coverage_agg[ckey] = distance
                    if alt is not None and math.isfinite(float(alt)):
                        fine_bearing = int((bearing + 11.25) // 22.5) % 16
                        alt_bin = math.floor(float(alt) / 5000)
                        vkey = (bucket, mode, site_key, fine_bearing, alt_bin, icao)
                        volume_agg[vkey] = max(distance, volume_agg.get(vkey, 0.0))
                if position is not None and airports:
                    for airport in airports:
                        away = distance_nm(airport['latitude'], airport['longitude'], *position)
                        if away <= airport['radius_nm']:
                            akey = (encounter_id, airport['code'])
                            prev_a = airport_agg.get(akey)
                            if prev_a is None:
                                airport_agg[akey] = [airport['name'], airport['radius_nm'], timestamp, timestamp, away]
                            else:
                                if timestamp < prev_a[2]:
                                    prev_a[2] = timestamp
                                if timestamp > prev_a[3]:
                                    prev_a[3] = timestamp
                                if away < prev_a[4]:
                                    prev_a[4] = away
            connection.execute('''INSERT INTO encounters(
                id,icao,mode,first,last,callsign,messages,max_alt,max_speed,min_distance,source,
                min_alt,max_distance,squawk,category,emergency_state,signal_sum,signal_count,
                corrected_count,max_vr,min_vr)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                last=MAX(last,excluded.last),callsign=COALESCE(NULLIF(excluded.callsign,''),callsign),messages=messages+excluded.messages,
                max_alt=MAX(COALESCE(max_alt,excluded.max_alt),COALESCE(excluded.max_alt,max_alt)),
                max_speed=MAX(COALESCE(max_speed,excluded.max_speed),COALESCE(excluded.max_speed,max_speed)),
                min_distance=MIN(COALESCE(min_distance,excluded.min_distance),COALESCE(excluded.min_distance,min_distance)),
                source=excluded.source,
                min_alt=MIN(COALESCE(min_alt,excluded.min_alt),COALESCE(excluded.min_alt,min_alt)),
                max_distance=MAX(COALESCE(max_distance,excluded.max_distance),COALESCE(excluded.max_distance,max_distance)),
                squawk=COALESCE(NULLIF(excluded.squawk,''),squawk),
                category=COALESCE(NULLIF(excluded.category,''),category),
                emergency_state=MAX(COALESCE(emergency_state,excluded.emergency_state),COALESCE(excluded.emergency_state,emergency_state)),
                signal_sum=CASE WHEN COALESCE(signal_count,0)+COALESCE(excluded.signal_count,0)>0
                    THEN COALESCE(signal_sum,0)+COALESCE(excluded.signal_sum,0) ELSE NULL END,
                signal_count=COALESCE(signal_count,0)+COALESCE(excluded.signal_count,0),
                corrected_count=COALESCE(corrected_count,0)+COALESCE(excluded.corrected_count,0),
                max_vr=MAX(COALESCE(max_vr,excluded.max_vr),COALESCE(excluded.max_vr,max_vr)),
                min_vr=MIN(COALESCE(min_vr,excluded.min_vr),COALESCE(excluded.min_vr,min_vr))''',
                (encounter_id, icao, mode, first, last, callsign, len(entries), max_alt, max_speed, min_dist,
                 latest.get('data_source', 'Unknown'), min_alt, max_dist, enc_squawk, enc_category,
                 emergency_max, sig_sum if sig_count else None, sig_count, corr_count, max_vr, min_vr))
        if sightings_agg:
            connection.executemany('''INSERT INTO sightings(
                bucket,mode,icao,messages,positioned,max_alt,max_speed,min_distance,min_alt,max_distance)
                VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(bucket,mode,icao) DO UPDATE SET
                messages=messages+excluded.messages,positioned=positioned+excluded.positioned,
                max_alt=MAX(COALESCE(max_alt,excluded.max_alt),COALESCE(excluded.max_alt,max_alt)),
                max_speed=MAX(COALESCE(max_speed,excluded.max_speed),COALESCE(excluded.max_speed,max_speed)),
                min_distance=MIN(COALESCE(min_distance,excluded.min_distance),COALESCE(excluded.min_distance,min_distance)),
                min_alt=MIN(COALESCE(min_alt,excluded.min_alt),COALESCE(excluded.min_alt,min_alt)),
                max_distance=MAX(COALESCE(max_distance,excluded.max_distance),COALESCE(excluded.max_distance,max_distance))''',
                [(b, m, ic, v[0], v[1], v[2], v[3], v[4], v[5], v[6]) for (b, m, ic), v in sightings_agg.items()])
        if sources_agg:
            connection.executemany('''INSERT INTO sources VALUES(?,?,?,?) ON CONFLICT(bucket,mode,source) DO UPDATE SET messages=messages+excluded.messages''',
                [(b, m, s, c) for (b, m, s), c in sources_agg.items()])
        if sample_rows:
            connection.executemany('''INSERT INTO samples(
                t,mode,icao,lat,lon,alt,speed,track,callsign,alt_source,alt_gnss,vr,vr_source,
                squawk,on_ground,category,emergency_state,signal_dbfs,corrected_bits,
                ias,tas,mach,heading,roll,selected_alt,pressure_hpa,data_source,extra_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', sample_rows)
        if coverage_agg:
            connection.executemany('''INSERT INTO coverage VALUES(?,?,?,?) ON CONFLICT(bucket,mode,sector) DO UPDATE SET distance=MAX(distance,excluded.distance)''',
                [(b, m, sec, d) for (b, m, sec), d in coverage_agg.items()])
        if volume_agg:
            connection.executemany('''INSERT INTO coverage_volume VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(bucket,mode,station_key,bearing,altitude_bin,icao) DO UPDATE SET
                range_nm=MAX(range_nm,excluded.range_nm)''',
                [(b, m, site, bearing, alt_bin, icao, distance) for (b, m, site, bearing, alt_bin, icao), distance in volume_agg.items()])
        if airport_agg:
            connection.executemany('''INSERT INTO airport_hits VALUES(?,?,?,?,?,?,?) ON CONFLICT(encounter,code) DO UPDATE SET
                first=MIN(first,excluded.first),last=MAX(last,excluded.last),distance=MIN(distance,excluded.distance)''',
                [(enc, code, v[0], v[1], v[2], v[3], v[4]) for (enc, code), v in airport_agg.items()])

    def delivery(self, event, config):
        if not self.path.exists():
            return
        with self.lock:
            self._report_cache = None
            connection = self.connect(config, prune=False)
            try:
                connection.execute('UPDATE alerts SET event=? WHERE id=?', (json.dumps(event), event['id']))
                connection.commit()
            finally:
                connection.close()

    def report(self, config: dict[str, Any], hours: int = 24, mode: str = 'live',
               now: float | None = None) -> dict[str, Any]:
        """Coalesce overlapping reads only; explicit historical queries always read SQLite."""
        with self.lock:
            if now is not None:
                return self._read_report(config, hours, mode, now)
            key = (hours, mode, config['history_enabled'], config['retention_days'], config['storage_mb'],
                   self.path.stat().st_mtime_ns if self.path.exists() else None)
            cached = self._report_cache
            if cached and cached[0] == key and time.monotonic() < cached[1]:
                return copy.deepcopy(cached[2])
            report = self._read_report(config, hours, mode, time.time())
            self._report_cache = (key, time.monotonic() + 1, copy.deepcopy(report))
            return report

    def _read_report(self, config: dict[str, Any], hours: int, mode: str, now: float) -> dict[str, Any]:
        cutoff = now-hours*3600
        with self.lock:
            connection = self.connect(config, prune=False)
            try:
                def rows(sql, args=()):
                    return [dict(r) for r in connection.execute(sql, args)]
                args = (int(cutoff//60)*60, mode)
                summary = dict(connection.execute('''SELECT COALESCE(SUM(messages),0) messages,COUNT(DISTINCT icao) aircraft,
                    COALESCE(SUM(positioned),0) positioned_reports,MAX(max_alt) max_alt,MIN(min_alt) min_alt,
                    MAX(max_speed) max_speed,MIN(min_distance) closest_nm,MAX(max_distance) max_range_nm
                    FROM sightings WHERE bucket>=? AND mode=?''', args).fetchone())
                summary.update(dict(connection.execute('''SELECT COALESCE(SUM(frames),0) frames,COALESCE(SUM(rejected),0) rejected,
                    COALESCE(SUM(seconds),0) receiving_seconds FROM runtime WHERE bucket>=? AND mode=?''', args).fetchone()))
                q_totals = dict(connection.execute('''SELECT COALESCE(SUM(mode_s),0) mode_s,COALESCE(SUM(accepted),0) accepted,
                    COALESCE(SUM(mode_ac),0) mode_ac,COALESCE(SUM(signal_levels),0) signal_levels,
                    COALESCE(SUM(signal_power),0.0) signal_power,COALESCE(SUM(strong_frames),0) strong_frames,
                    COALESCE(SUM(measured_corrections),0) measured_corrections,COALESCE(SUM(corrected_frames),0) corrected_frames,
                    COALESCE(SUM(clean_accepted),0) clean_accepted,COALESCE(SUM(crc_fail),0) crc_fail,
                    COALESCE(SUM(untrusted_icao),0) untrusted_icao,COALESCE(SUM(position_rejected),0) position_rejected
                    FROM quality_history WHERE bucket>=? AND mode=?''', args).fetchone())
                summary['mode_ac'] = q_totals['mode_ac']
                summary['crc_fail'] = q_totals['crc_fail']
                summary['untrusted_icao'] = q_totals['untrusted_icao']
                summary['position_rejected'] = q_totals['position_rejected']
                summary['mean_dbfs'] = (round(10 * math.log10(q_totals['signal_power'] / q_totals['signal_levels']), 1)
                                        if q_totals['signal_levels'] > 0 and q_totals['signal_power'] > 0 else None)
                summary['strong_pct'] = (round(100 * q_totals['strong_frames'] / q_totals['signal_levels'], 1)
                                         if q_totals['signal_levels'] > 0 else None)
                summary['corrected_pct'] = (round(100 * q_totals['corrected_frames'] / q_totals['measured_corrections'], 1)
                                            if q_totals['measured_corrections'] > 0 else None)
                encounters = rows('''WITH page AS (
                    SELECT * FROM encounters WHERE last>=? AND mode=? ORDER BY last DESC,id LIMIT 500
                ), totals AS (
                    SELECT aircraft.icao,COUNT(*) times_seen FROM (SELECT DISTINCT icao FROM page) aircraft
                    JOIN encounters history ON history.icao=aircraft.icao AND history.mode=? GROUP BY aircraft.icao
                )
                SELECT page.*,calls.last callsign_last_seen,calls.estimated callsign_last_seen_estimated,totals.times_seen
                FROM page JOIN totals USING(icao) LEFT JOIN callsign_history calls
                    ON calls.mode=page.mode AND calls.callsign=UPPER(TRIM(page.callsign))
                ORDER BY page.last DESC,page.id''', (cutoff, mode, mode))
                today = dt.date.fromtimestamp(now)
                for encounter in encounters:
                    stamp = encounter['callsign_last_seen']
                    encounter['days_ago'] = (today - dt.date.fromtimestamp(stamp)).days if stamp is not None else None
                    if stamp is not None:
                        encounter['callsign_last_seen'] = dt.datetime.fromtimestamp(stamp).astimezone().isoformat(timespec='seconds')
                    sc = encounter.get('signal_count') or 0
                    ss = encounter.get('signal_sum')
                    encounter['mean_dbfs'] = round(ss / sc, 1) if sc and ss is not None else None
                summary['encounters'] = connection.execute('SELECT COUNT(*) FROM encounters WHERE last>=? AND mode=?', (cutoff, mode)).fetchone()[0]
                summary['samples'] = connection.execute('SELECT COUNT(*) FROM samples WHERE t>=? AND mode=?', (cutoff, mode)).fetchone()[0]
                summary['upload_aircraft_reports'] = connection.execute('SELECT COALESCE(SUM(aircraft),0) FROM uploads WHERE t>=?', (cutoff,)).fetchone()[0] if mode == 'live' else 0
                chart_width = 60 if hours <= 1 else 3600 if hours <= 48 else 86400
                oldest = connection.execute('SELECT MIN(bucket) FROM sightings WHERE mode=?', (mode,)).fetchone()[0]
                chart_start = max(cutoff, oldest) if hours == 87600 and oldest is not None else cutoff
                if hours == 87600 and now - chart_start > 120 * 86400:
                    chart_width = math.ceil((now - chart_start) / (120 * 86400)) * 86400
                traffic = rows('''SELECT CAST(bucket / ? AS INTEGER)*? t,SUM(messages) messages,COUNT(DISTINCT icao) aircraft
                    FROM sightings WHERE bucket>=? AND mode=? GROUP BY t ORDER BY t''', (chart_width, chart_width, *args))
                quality_rows = rows('''SELECT CAST(bucket / ? AS INTEGER)*? t,
                    SUM(mode_s) mode_s,SUM(accepted) accepted,SUM(rejected) rejected,SUM(mode_ac) mode_ac,
                    SUM(signal_levels) signal_levels,SUM(signal_power) signal_power,SUM(strong_frames) strong_frames,
                    SUM(measured_corrections) measured_corrections,SUM(corrected_frames) corrected_frames,
                    SUM(clean_accepted) clean_accepted,SUM(crc_fail) crc_fail,SUM(untrusted_icao) untrusted_icao,
                    SUM(position_rejected) position_rejected,SUM(seconds) seconds
                    FROM quality_history WHERE bucket>=? AND mode=? GROUP BY t ORDER BY t DESC LIMIT 500''',
                    (chart_width, chart_width, *args))
                quality = []
                for qr in quality_rows:
                    dur = max(1.0, qr['seconds'] or 0.0)
                    lv = qr['signal_levels'] or 0
                    mc = qr['measured_corrections'] or 0
                    quality.append({
                        't': qr['t'],
                        'mode_s': qr['mode_s'],
                        'accepted': qr['accepted'],
                        'rejected': qr['rejected'],
                        'mode_ac': qr['mode_ac'],
                        'accepted_rate': round(qr['accepted'] / dur, 2) if qr['seconds'] else None,
                        'clean_rate': round(qr['clean_accepted'] / dur, 2) if qr['seconds'] and mc else None,
                        'mean_dbfs': round(10 * math.log10(qr['signal_power'] / lv), 1) if lv and qr['signal_power'] > 0 else None,
                        'strong_pct': round(100 * qr['strong_frames'] / lv, 1) if lv else None,
                        'corrected_pct': round(100 * qr['corrected_frames'] / mc, 1) if mc else None,
                        'crc_fail': qr['crc_fail'],
                        'untrusted_icao': qr['untrusted_icao'],
                        'position_rejected': qr['position_rejected'],
                    })
                samples = rows('''SELECT t,icao,callsign,lat,lon,alt,alt_source,alt_gnss,speed,track,vr,vr_source,
                    squawk,on_ground,category,emergency_state,signal_dbfs,corrected_bits,
                    ias,tas,mach,heading,roll,selected_alt,pressure_hpa,data_source,extra_json
                    FROM samples WHERE t>=? AND mode=? ORDER BY t DESC LIMIT 500''', (cutoff, mode))
                sources = rows('SELECT source,SUM(messages) messages FROM sources WHERE bucket>=? AND mode=? GROUP BY source ORDER BY messages DESC', args)
                coverage = rows('SELECT sector,MAX(distance) distance FROM coverage WHERE bucket>=? AND mode=? GROUP BY sector ORDER BY sector', args)
                airports = rows('''SELECT code,name,radius,COUNT(*) encounters,MIN(distance) closest_nm FROM airport_hits
                    WHERE last>=? AND encounter IN (SELECT id FROM encounters WHERE mode=?) GROUP BY code,name,radius ORDER BY encounters DESC LIMIT 100''', (cutoff, mode))
                alerts = [json.loads(r[0]) for r in connection.execute("SELECT event FROM alerts WHERE t>=? AND (mode=? OR mode='test') ORDER BY t DESC LIMIT 200", (cutoff, mode))]
                if traffic:
                    start=int(chart_start//chart_width)*chart_width
                    end=int(now//chart_width)*chart_width
                    indexed={point['t']:point for point in traffic}
                    traffic=[indexed.get(stamp,{'t':stamp,'messages':0,'aircraft':0}) for stamp in range(start,end+1,chart_width)]
                return dict(summary=summary, traffic=traffic, sources=sources, coverage=coverage,
                    encounters=encounters, samples=samples, quality=quality, airports=airports, alerts=alerts,
                    oldest=oldest, hours=hours, mode=mode, bucket_seconds=chart_width,
                    storage_bytes=self.size(), storage_limit_bytes=config['storage_mb']*1024*1024,
                    retention_days=config['retention_days'], history_enabled=config['history_enabled'], generated=now)
            finally:
                connection.close()

    def size(self):
        return sum(p.stat().st_size for p in (self.path, Path(str(self.path)+'-journal'), Path(str(self.path)+'-wal'), Path(str(self.path)+'-shm')) if p.exists())

    def recent_alerts(self,config):
        if not self.path.exists():
            return []
        with self.lock:
            connection=self.connect(config, prune=False)
            try:
                return [json.loads(r[0]) for r in reversed(connection.execute('SELECT event FROM alerts WHERE t>=? ORDER BY t DESC LIMIT 20000',(time.time()-86400,)).fetchall())]
            finally:
                connection.close()

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None

def deliver_event(event, config, secrets):
    """Explicit opt-in channels. Verified TLS, timeouts, no redirects or retries."""
    results = []
    delivery = config['delivery']
    if 'email' in event['channels']:
        if not delivery['email_enabled']:
            results.append('Email off')
        else:
            try:
                message = email.message.EmailMessage()
                message['Subject'] = event['title']
                message['From'], message['To'] = delivery['smtp_from'], delivery['email_to']
                message.set_content(event['body'])
                context = ssl.create_default_context()
                client: smtplib.SMTP
                if delivery['smtp_tls'] == 'ssl':
                    client = smtplib.SMTP_SSL(delivery['smtp_host'], delivery['smtp_port'], timeout=8, context=context)
                else:
                    client = smtplib.SMTP(delivery['smtp_host'], delivery['smtp_port'], timeout=8)
                with client:
                    if delivery['smtp_tls'] == 'starttls':
                        client.ehlo(); client.starttls(context=context); client.ehlo()
                    if delivery['smtp_user']:
                        client.login(delivery['smtp_user'], secrets.get('smtp_password', ''))
                    client.send_message(message)
                results.append('Email accepted by SMTP server')
            except Exception:
                # Exceptions can contain password-bearing URLs and server replies.
                results.append('Email failed: check credentials, TLS and server settings')
    if 'webhook' in event['channels']:
        if not delivery['webhook_enabled']:
            results.append('Webhook off')
        else:
            try:
                url = validate_endpoint(secrets.get('webhook_url', ''))
                headers = {'User-Agent': f'OmniRadar-Community/{__version__}'}
                if secrets.get('webhook_token'):
                    headers['Authorization'] = 'Bearer ' + secrets['webhook_token']
                kind = delivery['webhook_kind']
                if kind == 'ntfy':
                    body = (event['title']+'\n\n'+event['body']).encode('utf-8')
                    headers['Content-Type'] = 'text/plain; charset=utf-8'
                else:
                    payload = {'content': (event['title']+'\n'+event['body'])[:1900], 'allowed_mentions': {'parse': []}} if kind == 'discord' else {
                        'title': event['title'], 'message': event['body'], 'icao': event['icao'], 'time': event['time']}
                    body = json.dumps(payload).encode('utf-8')
                    headers['Content-Type'] = 'application/json'
                request = urllib.request.Request(url, data=body, headers=headers, method='POST')
                with urllib.request.build_opener(_NoRedirect()).open(request, timeout=8) as response:
                    if not 200 <= response.status < 300:
                        raise OSError('Delivery rejected')
                results.append('Webhook accepted by server')
            except Exception:
                results.append('Webhook failed: check URL, token and service limits')
    return '; '.join(results)

class ActivityService:
    def __init__(self, directory, runtime_status=None, quality_status=None):
        self.settings = FeatureSettings(directory)
        self.store = HistoryStore(directory)
        self.engine = AlertEngine()
        self.queue: queue.Queue[tuple[float, str, dict[str, Any]]] = queue.Queue(maxsize=10000)
        self.deliveries: queue.Queue[tuple[dict[str, Any], dict[str, Any]]] = queue.Queue(maxsize=50)
        self.lock = threading.RLock()
        self.events: collections.deque[dict[str, Any]] = collections.deque(maxlen=200)
        self.dropped = self.delivery_dropped = 0
        self.error = ''
        self.stop_event = threading.Event()
        self.thread = self.delivery_thread = None
        self.station = None
        self.station_altitude_ft = None
        self.mode = 'live'
        self.runtime_status = runtime_status
        self.quality_status = quality_status
        self._runtime_previous = (0, 0)
        self._quality_previous = None
        self._last_tick = time.monotonic()
        self._config_snapshot = copy.deepcopy(self.settings.value)

    def start(self, receiver_config):
        self.stop()
        self.mode = 'playback' if receiver_config['receiver'] == 'iq-file' else 'live'
        self.station = (receiver_config['latitude'], receiver_config['longitude'])
        self.station_altitude_ft = receiver_config.get('altitude_ft')
        self._runtime_previous = (0, 0)
        self._quality_previous = None
        self._last_tick = time.monotonic()
        self._config_snapshot = copy.deepcopy(self.settings.value)
        self.stop_event.clear()
        self.engine=AlertEngine()
        try:
            self.engine.restore(self.store.recent_alerts(self.settings.value),time.time())
        except (OSError,sqlite3.Error,ValueError):
            self.error='Could not restore retained alert cooldowns.'
        self.thread = threading.Thread(target=self._run, name='airspace-history', daemon=True)
        self.delivery_thread = threading.Thread(target=self._deliver, name='airspace-alert-delivery', daemon=True)
        self.thread.start(); self.delivery_thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(8)
            if self.thread.is_alive():
                raise RuntimeError('History worker is still finishing; try stopping again.')
        while True:
            try:
                event,config=self.deliveries.get_nowait()
            except queue.Empty:
                break
            with self.lock:
                event['delivery']='External delivery cancelled when the receiver stopped'
            try:
                self.store.delivery(event,config)
            except (OSError,sqlite3.Error):
                pass
        if self.delivery_thread and self.delivery_thread is not threading.current_thread():
            self.delivery_thread.join(20)
            if self.delivery_thread.is_alive():
                raise RuntimeError('Alert delivery is still finishing; try stopping again.')

    def submit(self, row, timestamp):
        observation = {key: row[key] for key in OBSERVATION_KEYS if key in row}
        try:
            self.queue.put_nowait((timestamp, self.mode, observation))
        except queue.Full:
            self.dropped += 1

    def _run(self):
        while not self.stop_event.is_set() or not self.queue.empty():
            batch: list[tuple[float, str, dict[str, Any]]] = []
            deadline = time.monotonic()+.5
            while len(batch) < 500 and time.monotonic()<deadline:
                try:
                    batch.append(self.queue.get(timeout=max(.001,deadline-time.monotonic())))
                except queue.Empty:
                    break
            events = []
            with self.lock:
                config = self._config_snapshot
                for stamp, mode, row in batch:
                    events.extend(self.engine.process(row, stamp, mode, config, self.station))
            runtime, upload, quality = None, None, None
            tick = time.monotonic()
            elapsed = min(5, max(0.0, tick - self._last_tick))
            if self.runtime_status:
                frames, rejected, sent_time, sent_count = self.runtime_status()
                runtime = (time.time(), self.mode, max(0, frames-self._runtime_previous[0]), max(0, rejected-self._runtime_previous[1]), elapsed)
                self._runtime_previous = (frames, rejected)
                if self.mode == 'live' and sent_time > 0 and sent_count >= 0:
                    upload = (sent_time, sent_count)
            if self.quality_status:
                cur = self.quality_status()
                prev = self._quality_previous
                q_keys = ('mode_s', 'accepted', 'mode_ac', 'levels', 'power', 'strong', 'input_bytes',
                          'measured_corrections', 'corrected', 'clean_accepted')
                a_keys = ('rejected', 'crc_fail', 'untrusted_icao', 'position_rejected')
                same_q = prev is not None and prev.get('quality_id') == cur.get('quality_id')
                same_a = prev is not None and prev.get('aircraft_id') == cur.get('aircraft_id')
                delta = {}
                for k in q_keys:
                    cval = cur.get(k, 0)
                    pval = prev.get(k, 0) if same_q and prev is not None else 0
                    delta[k] = max(0, cval - pval) if cval >= pval else max(0, cval)
                for k in a_keys:
                    cval = cur.get(k, 0)
                    pval = prev.get(k, 0) if same_a and prev is not None else 0
                    delta[k] = max(0, cval - pval) if cval >= pval else max(0, cval)
                delta['input_bytes'] = delta['input_bytes'] if cur.get('input_byte_source') else None
                delta['byte_source'] = cur.get('input_byte_source') or None
                delta['metrics_mode'] = cur.get('metrics_mode', 'raw_frames')
                current_df = cur.get('df_counts') or {}
                previous_df = (prev.get('df_counts') or {}) if same_q and prev else {}
                delta['df_counts'] = {name: max(0, int(count)-int(previous_df.get(name, 0)))
                                      for name, count in current_df.items()
                                      if int(count) > int(previous_df.get(name, 0))}
                self._quality_previous = dict(cur)
                if any((delta.get(k) or 0) > 0 for k in ('mode_s', 'mode_ac', 'input_bytes', 'rejected', 'crc_fail', 'untrusted_icao', 'position_rejected')):
                    delta['seconds'] = elapsed
                    quality = (time.time(), self.mode, delta)
            self._last_tick = tick
            try:
                self.store.write(batch, events, config, self.station, runtime, upload, quality,
                                 station_altitude_ft=self.station_altitude_ft)
                self.error = ''
            except (OSError, sqlite3.Error):
                self.dropped += len(batch)
                self.error = 'History storage unavailable or full. Reception continues; check disk space and retention settings.'
            with self.lock:
                self.events.extend(events)
            for event in events:
                if event['quiet'] or self.stop_event.is_set() or not any(c in event['channels'] for c in ('email', 'webhook')):
                    continue
                try:
                    self.deliveries.put_nowait((event, config))
                except queue.Full:
                    self.delivery_dropped += 1
                    event['delivery'] = 'Delivery queue full; saved in app'

    def _deliver(self):
        while not self.stop_event.is_set():
            try:
                event, config = self.deliveries.get(timeout=.3)
            except queue.Empty:
                continue
            try:
                with self.lock:
                    config=copy.deepcopy(self.settings.value)
                    secrets=self.settings.secrets()
                    rule=next((r for r in config['rules'] if r['id']==event.get('rule_id')),None)
                if not config['alerts_enabled'] or not rule or not rule['enabled']:
                    result='External delivery cancelled: alert rule is off'
                else:
                    outgoing={**event,'channels':[c for c in event['channels'] if c in rule['channels']]}
                    result = deliver_event(outgoing, config, secrets)
                with self.lock:
                    event['delivery'] += '; ' + result
                self.store.delivery(event, config)
            except (OSError, ValueError, sqlite3.Error):
                with self.lock:
                    event['delivery'] = 'Delivery failed; check notification settings'

    def snapshot(self):
        with self.lock:
            return {'events': copy.deepcopy(list(self.events)), 'dropped_reports': self.dropped,
                    'suppressed_alerts': self.engine.suppressed, 'delivery_dropped': self.delivery_dropped, 'error': self.error}

    def performance_history(self, mode='live', hours=24):
        """Return only observed minute buckets; absent minutes remain gaps."""
        config = self.settings.value
        hours = max(1, min(87600, int(hours)))
        now = time.time()
        cutoff = now - hours * 3600
        points = []
        if config['history_enabled']:
            with self.store.lock:
                connection = self.store.connect(config, prune=False)
                try:
                    rows = connection.execute('''WITH observed AS (
                        SELECT bucket,mode FROM quality_history WHERE bucket>=? AND mode=?
                        UNION SELECT bucket,mode FROM sightings WHERE bucket>=? AND mode=?
                    ), aircraft AS (
                        SELECT bucket,mode,COUNT(DISTINCT icao) count FROM sightings
                        WHERE bucket>=? AND mode=? GROUP BY bucket,mode
                    )
                    SELECT observed.bucket,q.mode_s,q.mode_ac,q.input_bytes,q.byte_source,q.df_counts_json,q.metrics_mode,
                        COALESCE(aircraft.count,0) aircraft FROM observed
                    LEFT JOIN quality_history q USING(bucket,mode)
                    LEFT JOIN aircraft USING(bucket,mode)
                    ORDER BY observed.bucket LIMIT 1500''',
                        (int(cutoff // 60) * 60, mode, int(cutoff // 60) * 60, mode,
                         int(cutoff // 60) * 60, mode))
                    for row in rows:
                        counts = json.loads(row['df_counts_json'] or '{}')
                        metrics_mode = row['metrics_mode'] or 'reports_only'
                        points.append({'t': row['bucket'], 'observed': True,
                            'mode_s': row['mode_s'] if metrics_mode == 'raw_frames' else None,
                            'mode_ac': row['mode_ac'] if metrics_mode == 'raw_frames' else None,
                            'metrics_mode': metrics_mode, 'aircraft': row['aircraft'], 'input_bytes': row['input_bytes'],
                            'df_counts': counts if metrics_mode == 'raw_frames' else None,
                            'byte_source': row['byte_source']})
                finally:
                    connection.close()
        return {'mode': mode, 'hours': hours, 'bucket_seconds': 60,
                'history_enabled': bool(config['history_enabled']), 'points': points}

    def coverage_volume(self, mode='live', hours=24):
        """Summarise received, persisted positions by bearing and reported altitude."""
        config = self.settings.value
        hours = max(1, min(87600, int(hours)))
        now = time.time()
        cutoff = int((now - hours * 3600) // 60) * 60
        points = []
        site_key = station_key(self.station, self.station_altitude_ft)
        if config['history_enabled'] and site_key:
            with self.store.lock:
                connection = self.store.connect(config, prune=False)
                try:
                    rows = connection.execute('''SELECT bearing,altitude_bin,MAX(range_nm) range_nm,
                        COUNT(DISTINCT icao) aircraft FROM coverage_volume
                        WHERE bucket>=? AND mode=? AND station_key=? GROUP BY bearing,altitude_bin
                        ORDER BY bearing,altitude_bin LIMIT 4096''', (cutoff, mode, site_key))
                    for row in rows:
                        points.append({'bearing_sector': row['bearing'], 'altitude_bin': row['altitude_bin'],
                            'altitude_min_ft': row['altitude_bin'] * 5000,
                            'altitude_max_ft': (row['altitude_bin'] + 1) * 5000,
                            'range_nm': row['range_nm'], 'aircraft': row['aircraft']})
                finally:
                    connection.close()
        return {'mode': mode, 'hours': hours, 'bucket_seconds': 60,
                'station': {'latitude': self.station[0], 'longitude': self.station[1],
                            'altitude_ft': self.station_altitude_ft}
                    if self.station and self.station[0] is not None else None,
                'history_enabled': bool(config['history_enabled']), 'points': points}

    def save(self, config, secrets=None):
        with self.lock:
            old_rules={r['id']:r for r in self.settings.value['rules']}
            self.settings.save(config, secrets)
            self._config_snapshot = copy.deepcopy(self.settings.value)
            new_rules={r['id']:r for r in self.settings.value['rules']}
            for key in list(self.engine.states):
                if key[0] not in new_rules:
                    self.engine.states.pop(key,None)
                elif old_rules.get(key[0])!=new_rules[key[0]]:
                    self.engine.states[key]['active']=False
        # Apply reduced size/retention immediately, even while reception is stopped.
        with self.store.lock:
            connection = self.store.connect(self.settings.value, prune=True)
            connection.close()

    def test_external(self):
        config=copy.deepcopy(self.settings.value)
        channels=[key for key,enabled in [('email',config['delivery']['email_enabled']),('webhook',config['delivery']['webhook_enabled'])] if enabled]
        if not channels:
            return {'delivery':'No external delivery channel is enabled. Configure and save email or webhook settings first.'}
        event={'id':uuid.uuid4().hex,'time':time.time(),'rule':'TEST','icao':'000000','callsign':'TEST',
            'mode':'test','title':'OmniRadar · TEST notification',
            'body':'TEST ONLY. Synthetic aircraft TEST (ICAO 000000). This checks your configured alert delivery; it is not live aircraft data.',
            'channels':channels,'quiet':False,'delivery':'Test requested'}
        result=deliver_event(event,config,self.settings.secrets())
        event['delivery']=result
        self.store.write([], [event],config,self.station)
        with self.lock:
            self.events.append(event)
        return {'delivery':result}
