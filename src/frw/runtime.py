"""Receiver lifecycle and the unchanged official Flightradar24 feeder."""
from __future__ import annotations
import collections, datetime, ipaddress, json, logging, logging.handlers, os, platform, re
import math, shutil, socket, ssl, subprocess, threading, time
import signal
import sqlite3
import sys
from pathlib import Path
from typing import Any, TypedDict
from .aircraft import Aircraft
from .capture import MessageCapture
from .activity import ActivityService, quiet_now
from .ship_alerts import ShipAlerts
from .config import ConfigError, format_ini, parse_ini
from .flarm import (FlarmService, inventory_devices,
                    list_devices as list_flarm_devices,
                    resolve_primary_device)
from .flarm_legacy import decode_legacy
from .flarm_radio import FlarmIqSession
from .planefinder import PlaneFinderService
from .planefinder_transport import PlaneFinderTransport
from .platform_support import key_storage_description
from .streams import AVRParser, BeastParser, Broadcast, legacy_interpretations

HIDDEN = 0x08000000 if os.name == 'nt' else 0

def check_feeder_input(config):
    if config.get('receiver') != 'radarcape-http' and config.get('feed_mode') == 'direct-usb':
        raise ConfigError('FR24-owned DVB-T is not available in this build. The app can read the physical USB receiver, but its FR24 uploader takes a network stream. Use the relay or export the Pi24 profile.')

def hidden_startupinfo():
    """Give Windows helper startup an explicit hidden-window hint as well."""
    if sys.platform != 'win32': return None
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = subprocess.SW_HIDE
    return info

def cygpath(path):
    path = Path(path).resolve()
    if path.drive.startswith('\\\\'):
        return path.as_posix()
    return '/cygdrive/' + path.drive[0].lower() + path.as_posix()[2:]

def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]

def terminate_process_tree(process, timeout=4):
    """Stop the Linux process group, or the Windows child process."""
    if not process: return
    if sys.platform == 'linux':
        try: os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError: pass
    elif process.poll() is None:
        process.terminate()
    try: process.wait(timeout)
    except subprocess.TimeoutExpired:
        if sys.platform == 'linux':
            try: os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError: pass
        else:
            process.kill()
        process.wait(2)

def prepare_trust_store(root):
    # The Linux feeder cannot read Windows' certificate store itself.
    certificates = ssl.create_default_context().get_ca_certs(binary_form=True)
    if not certificates:
        raise ConfigError('Windows has no trusted certificates available for secure feeder connections.')
    pem = ''.join(ssl.DER_cert_to_PEM_cert(certificate) for certificate in sorted(set(certificates)))
    for name in ('etc/ssl/certs/ca-certificates.crt','etc/ssl/certs/ca-bundle.crt','usr/lib/ssl/cert.pem'):
        path = root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(pem,encoding='ascii')
    # OpenSSL 3.5's default hybrid group fails under this emulator. Standard
    # TLS 1.3 groups complete verified handshakes with the vendor service.
    (root/'etc/ssl/openssl.cnf').write_text(
        'openssl_conf = openssl_init\nconfig_diagnostics = 1\n\n'
        '[openssl_init]\nssl_conf = ssl_configuration\n\n'
        '[ssl_configuration]\nsystem_default = tls_system_default\n\n'
        '[tls_system_default]\nGroups = X25519:P-256\n',encoding='ascii')

def decoder_executable(bundle: Path) -> Path:
    """Resolve a native decoder and reject Windows binaries on Linux."""
    windows = platform.system() == 'Windows'
    if platform.system() not in ('Windows', 'Linux'):
        raise ConfigError('Native receiver decoding is not available for this operating system yet.')
    name = 'dump1090.exe' if windows else 'dump1090'
    path = Path(bundle) / 'decoder' / name
    if not path.is_file():
        if not windows and (Path(bundle)/'decoder'/'dump1090.exe').is_file():
            raise ConfigError('This package contains a Windows decoder. Install a Linux x86_64 package with a native dump1090 binary.')
        raise ConfigError(f'The native decoder is missing from the package: {name}.')
    if not windows and not os.access(path, os.X_OK):
        raise ConfigError('The Linux decoder is not marked executable. Extract the package with file permissions preserved.')
    return path

def linux_decoder_argv(decoder: Path, c: dict, beast_port: int) -> list[str]:
    """Build the command line for the pinned FlightAware Linux decoder."""
    if c['receiver'] == 'iq-file':
        argv = [str(decoder), '--ifile', c['iq_file'], '--throttle', '--net',
                '--net-bind-address', '127.0.0.1', '--net-ri-port', '0', '--net-ro-port', '0',
                '--net-sbs-port', '0', '--net-bi-port', '0', '--net-bo-port', str(beast_port)]
    else:
        argv = [str(decoder), '--device-index', c['device'], '--gain', str(c['gain']),
                '--freq', '1090000000', '--ppm', str(c['ppm']), '--net',
                '--net-bind-address', '127.0.0.1', '--net-ri-port', '0', '--net-ro-port', '0',
                '--net-sbs-port', '0', '--net-bi-port', '0', '--net-bo-port', str(beast_port)]
    if c.get('mode_ac', True): argv.append('--modeac')
    if c['receiver'] == 'usb' and c['agc']: argv.append('--enable-agc')
    if c['error_correction'] == 0:
        argv.append('--no-fix')
    else:
        argv.append('--fix')
        if c['error_correction'] >= 2: argv.append('--fix-2bit')
    if c['latitude'] is not None:
        argv += ['--lat', str(c['latitude']), '--lon', str(c['longitude'])]
    return argv

class EventLog:
    def __init__(self, directory, mode):
        self.lines: collections.deque[dict[str, str]] = collections.deque(maxlen=1200)
        self.lock = threading.RLock()
        self.handler = None
        self.directory = directory
        self.max_mb, self.days = 20, 3
        self._pruned = 0.0
        self.configure(mode)
    def set_limits(self, max_mb, days):
        with self.lock:
            self.max_mb, self.days = max_mb, days
            if self.handler:
                self.handler.maxBytes = max_mb * 1024 * 1024 // 4
                path=self.directory/'receiver.log'
                if path.exists() and path.stat().st_size>=self.handler.maxBytes:
                    self.handler.doRollover()
            self._prune()
    def _prune(self):
        now = time.time()
        candidates = []
        for path in self.directory.glob('receiver.log*'):
            if path.is_symlink() or not re.fullmatch(r'receiver\.log(?:\.\d+|\.\d{4}-\d{2}-\d{2})?', path.name):
                continue
            if path.name != 'receiver.log' and now-path.stat().st_mtime > self.days*86400:
                path.unlink(missing_ok=True)
            else:
                candidates.append(path)
        total = sum(p.stat().st_size for p in candidates)
        for path in sorted(candidates, key=lambda p:p.stat().st_mtime):
            if total <= self.max_mb*1024*1024:
                break
            if path.name != 'receiver.log':
                total -= path.stat().st_size
                path.unlink(missing_ok=True)
        self._pruned = now
    def configure(self, mode):
        with self.lock:
            if self.handler: self.handler.close()
            self.handler = None
            if mode:
                self.directory.mkdir(parents=True, exist_ok=True)
                self.handler = logging.handlers.RotatingFileHandler(
                    self.directory/'receiver.log', maxBytes=self.max_mb*1024*1024//4, backupCount=3, encoding='utf-8')
                self._prune()
    def add(self, source, message):
        # The vendor sometimes prints keys in diagnostic messages.
        message = re.sub(r'(?i)\b[0-9a-f]{16}\b', '[sharing key redacted]', str(message))
        message = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', message).strip()[:3000]
        if not message: return
        stamp = datetime.datetime.now().isoformat(timespec='seconds')
        with self.lock:
            self.lines.append({'time':stamp, 'source':source, 'message':message})
            if self.handler:
                record = logging.LogRecord('frw', logging.INFO, '', 0, f'{stamp} [{source}] {message}', (), None)
                self.handler.handle(record)
                if time.time()-self._pruned>60:
                    self._prune()
    def snapshot(self):
        with self.lock: return list(self.lines)
    def close(self):
        with self.lock:
            if self.handler: self.handler.close(); self.handler = None

def decoder_config(c):
    values = {
        'homepos':f"{c['latitude'] or 0},{c['longitude'] or 0}", 'location':'false',
        'aircrafts':'NUL', 'airports':'NUL', 'prefer-adsb-lol':'false', 'logfile':'NUL',
        'raw-timestamps':'true', 'raw-quality':'true', 'mode-ac':str(c.get('mode_ac',True)).lower(), 'loops':0, 'freq':'1090M',
        'samplerate':c['sample_rate'], 'gain':'auto' if c['gain'] == -10 else c['gain'],
        'rtlsdr-ppm':c['ppm'], 'max-distance':round(c['range_nm']*1852),
        'agc':str(c['agc']).lower(), 'bias-t':str(c['bias_tee']).lower(),
        'DC-filter':str(c['dc_filter']).lower(), 'phase-enhance':str(c['phase_enhance']).lower(),
        'error-correct1':str(c['error_correction']>=1).lower(),
        'error-correct2':str(c['error_correction']>=2).lower(), 'cpr-trace':'false',
        'interactive-ttl':c['aircraft_ttl'], 'speech-enable':'false',
    }
    if c['latitude'] is None: values.pop('homepos')
    if c['receiver']=='usb' and c.get('bandwidth_khz'): values['rtlsdr-bandwidth']=c['bandwidth_khz']*1000
    return ''.join(f'{k}={v}\n' for k,v in values.items())

class ReceptionTotals(TypedDict):
    mode_s: int
    accepted: int
    mode_ac: int
    levels: int
    power: float
    strong: int
    measured_corrections: int
    corrected: int
    clean_accepted: int
    input_bytes: int
    df_counts: collections.Counter[str]


class ReceptionQuality:
    def __init__(self, config=None):
        self.lock = threading.Lock()
        self.started = time.monotonic()
        self.next_summary = self.started + 60
        self.buckets: collections.deque[tuple[int, collections.Counter[str]]] = collections.deque(maxlen=60)
        self.recent_mode_ac: collections.deque[dict[str, Any]] = collections.deque(maxlen=40)
        self._totals: ReceptionTotals = {
            'mode_s': 0, 'accepted': 0, 'mode_ac': 0, 'levels': 0, 'power': 0.0,
            'strong': 0, 'measured_corrections': 0, 'corrected': 0, 'clean_accepted': 0,
            'input_bytes': 0, 'df_counts': collections.Counter(),
        }
        self.settings = ''
        self.metrics_mode = 'sbs_reports' if config and config.get('receiver') in ('sbs-tcp', 'sbs-serial') else 'raw_frames'
        self.reported_gain = None
        self.gain_steps: tuple[float, ...] = ()
        self.input_byte_source = ''
        self.device_index = config['device'] if config and config['receiver'] == 'usb' else None
        if config and config['receiver'] in ('iq-file', 'usb'):
            parts = [f"{config['sample_rate']/1e6:g} MHz", f"CRC fix {config['error_correction']}",
                     f"A/C {'on' if config['mode_ac'] else 'off'}"]
            if config['receiver'] == 'usb':
                parts.extend(['requested gain auto' if config['gain']==-10 else f"requested {config['gain']:g} dB",
                              f"{config['ppm']} ppm", f"AGC {'on' if config['agc'] else 'off'}"])
                if os.name == 'nt':
                    parts.extend([f"BW {config['bandwidth_khz']} kHz" if config['bandwidth_khz'] else 'BW default',
                                  f"bias tee {'on' if config['bias_tee'] else 'off'}"])
            if os.name == 'nt':
                parts.append(f"DC filter {'on' if config['dc_filter'] else 'off'}")
                if config['sample_rate'] == 2000000:
                    parts.append(f"phase {'on' if config['phase_enhance'] else 'off'}")
            self.settings = ', '.join(parts)

    def observe(self, frame, accepted):
        now_mono = time.monotonic()
        second = int(now_mono)
        legacy = len(frame.data) == 2
        interp = legacy_interpretations(frame.data) if legacy else {}
        with self.lock:
            if not self.buckets or self.buckets[-1][0]!=second:
                self.buckets.append((second,collections.Counter()))
            counts = self.buckets[-1][1]
            if legacy:
                counts['mode_ac'] += 1
                self._totals['mode_ac'] += 1
                self.recent_mode_ac.append({
                    'time': time.time(),
                    'monotonic': now_mono,
                    'hex': frame.data.hex().upper(),
                    'ticks': frame.timestamp,
                    'signal_dbfs': round(20 * math.log10(frame.signal / 255), 1) if frame.signal else None,
                    'corrected_bits': frame.corrected,
                    'possible_mode_a': interp.get('possible_mode_a'),
                    'spi': interp.get('spi'),
                    'possible_mode_c_ft': interp.get('possible_mode_c_ft'),
                })
                return
            counts['mode_s'] += 1
            df = frame.data[0] >> 3
            type_name = f'DF{df:02d}'
            counts[f'df_{type_name}'] += 1
            self._totals['df_counts'][type_name] += 1
            counts['accepted'] += int(accepted)
            self._totals['mode_s'] += 1
            self._totals['accepted'] += int(accepted)
            if frame.corrected is not None:
                counts['measured_corrections'] += 1
                self._totals['measured_corrections'] += 1
                if frame.corrected:
                    counts['corrected'] += 1
                    self._totals['corrected'] += 1
                elif accepted:
                    counts['accepted_without_correction'] += 1
                    self._totals['clean_accepted'] += 1
            if frame.signal:
                power = (frame.signal/255)**2
                strong = int(frame.signal>=181)
                counts['levels'] += 1
                counts['power'] += power
                counts['strong'] += strong
                self._totals['levels'] += 1
                self._totals['power'] += power
                self._totals['strong'] += strong

    def observe_input_bytes(self, count):
        """Record bytes read from the configured input or decoded-frame output."""
        if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
            return
        second = int(time.monotonic())
        with self.lock:
            if not self.buckets or self.buckets[-1][0] != second:
                self.buckets.append((second, collections.Counter()))
            self.buckets[-1][1]['input_bytes'] += count
            self._totals['input_bytes'] += count

    def totals(self):
        with self.lock:
            return {**self._totals, 'df_counts': dict(self._totals['df_counts'])}

    def snapshot(self):
        now = time.monotonic()
        with self.lock:
            totals: collections.Counter[str] = collections.Counter()
            for second, bucket in self.buckets:
                if second>int(now)-60: totals.update(bucket)
            recent_ac = [
                {k: v for k, v in item.items() if k != 'monotonic'}
                for item in reversed(self.recent_mode_ac)
                if now - item['monotonic'] < 60
            ][:25]
            duration = min(60,max(.001,now-self.started))
            df_counts_60s = {key[3:]: value for key, value in totals.items() if key.startswith('df_DF')}
            df_counts = dict(self._totals['df_counts'])
            mode_s_rate = round(totals['mode_s'] / duration, 2)
            mode_ac_rate = round(totals['mode_ac'] / duration, 2)
            measured = totals['input_bytes'] > 0
            raw_frames = self.metrics_mode == 'raw_frames'
            byte_rate = round(totals['input_bytes'] / duration, 1) if measured else None
            return {'seconds':int(duration),'settings':self.settings,'reported_gain':self.reported_gain,
                    'gain_steps':self.gain_steps,'device_index':self.device_index,
                    'metrics_mode':self.metrics_mode,
                    'mode_s':totals['mode_s'] if raw_frames else None,
                    'accepted':totals['accepted'] if raw_frames else None,
                    'mode_ac':totals['mode_ac'] if raw_frames else None,
                    'accepted_rate':round(totals['accepted']/duration,2) if raw_frames else None,
                    'clean_rate':round(totals['accepted_without_correction']/duration,2)
                        if totals['mode_s'] and totals['measured_corrections']==totals['mode_s'] else None,
                    'mean_dbfs':round(10*math.log10(totals['power']/totals['levels']),1) if totals['levels'] else None,
                    'strong_pct':round(100*totals['strong']/totals['levels'],1) if totals['levels'] else None,
                    'corrected_pct':round(100*totals['corrected']/totals['measured_corrections'],1) if totals['measured_corrections'] else None,
                    'recent_mode_ac': recent_ac,
                    'input_bytes':self._totals['input_bytes'],
                    'input_bytes_per_second':byte_rate,
                    'input_byte_source':getattr(self,'input_byte_source',''),
                    'measurement_observed':measured,
                    'df_counts':df_counts if raw_frames else None,
                    'df_counts_60s':df_counts_60s if raw_frames else None,
                    'message_rates':{'mode_s':mode_s_rate if measured and raw_frames else None,
                                     'mode_ac':mode_ac_rate if measured and raw_frames else None,
                                     'bytes':byte_rate}}

class Receiver:
    def __init__(self, settings, bundle):
        self.settings = settings; self.bundle = Path(bundle)
        self.directory = settings.directory
        self.log = EventLog(self.directory/'logs', settings.value['logmode'])
        self.activity = ActivityService(self.directory, self._activity_runtime, self._activity_quality)
        self.ship_alerts = ShipAlerts(self.directory, self._ship_station,
                                      lambda stamp: quiet_now(self.activity.settings.value, stamp))
        self.log.set_limits(self.activity.settings.value['log_max_mb'], self.activity.settings.value['log_days'])
        self.lock = threading.RLock(); self.stop_event = threading.Event()
        self.thread = None; self.process = None; self.connection = None
        self.state = 'stopped'; self.error = ''; self.started = None
        self.aircraft = Aircraft(settings.value); self.outputs = {}; self.feed_stream = None
        self.radarcape_aircraft = []
        self.radarcape_updated_at = None
        self.radarcape_error = ''
        self.radarcape_report_first_seen = {}
        self.contributor_stream = None; self.contributor_error = ''
        self.last_frame = None; self.frames = 0
        self.capture = None
        self.quality = ReceptionQuality()
        self.feeder = Feeder(self)
        self.planefinder = PlaneFinderService(self.directory, transport_factory=PlaneFinderTransport,
                                              log_event=lambda message: self.log.add('planefinder', message))
        self._planefinder_failure = ''
        flarm_executable = self.bundle/'decoder'/'flarm-iq.exe'
        self.flarm = FlarmService(
            self.directory,
            supported=(platform.system() == 'Windows' and flarm_executable.is_file()),
            support_message=('Secondary FLARM reception is currently supported on Windows with a packaged FLARM tuner runtime.'
                             if platform.system() != 'Windows' else
                             'The packaged secondary FLARM tuner runtime is missing.' if not flarm_executable.is_file() else ''),
        )
        self._flarm_executable = flarm_executable
        self._flarm_thread = None
        self._flarm_stop_event = threading.Event()
        self._flarm_session = None
        self._flarm_lock = threading.RLock()
        self._primary_device_serial = ''
        self._primary_device_key = ''
        self._primary_device_index = None
        self._primary_identity_error = ''
        self._airframes_service = None
        self._airframes_profile_checked = False
        self._airframes_selection_error = False
        self._api_data = None
        self._api_data_lock = threading.Lock()
        self._api_data_closed = False
        if (self.directory / 'api-data-settings.json').is_file():
            self.api_data_service()
        if (self.directory / ('marine.dpapi' if os.name == 'nt' else 'marine.private')).is_file():
            self.airframes_service()

    def api_data_service(self):
        from .api_data import ApiDataService
        with self._api_data_lock:
            if self._api_data_closed:
                raise ConfigError('API Data is closed.')
            if self._api_data is None:
                self._api_data = ApiDataService(self.directory)
            return self._api_data

    def tick_api_data(self):
        if self.settings.value.get('receiver') in ('iq-file', 'practice'):
            return
        if self._airframes_service is not None:
            self._airframes_service.marine.request(automatic=True)
        with self._api_data_lock:
            service = self._api_data
        if service is not None:
            service.tick()

    def close_api_data(self):
        if self._airframes_service is not None:
            self._airframes_service.marine.close()
        with self._api_data_lock:
            self._api_data_closed = True
            if self._api_data is not None:
                self._api_data.close()

    def _ship_station(self):
        config = self.settings.value
        return config.get('latitude'), config.get('longitude')

    def airframes_service(self):
        from .airframes import AirframesService
        with self.lock:
            if self._airframes_service is None:
                self._airframes_service = AirframesService(self.directory, self.bundle,
                                                          ship_alert=self.ship_alerts.observe, station=self._ship_station,
                                                          reserved_devices=self._reserved_radios,
                                                          device_inventory=self._available_radio_devices,
                                                          live_allowed=lambda: self.settings.value.get('receiver') not in ('iq-file', 'practice'),
                                                          receiver_lock=self.lock)
            return self._airframes_service

    def airframes_selection_status(self):
        service = getattr(self, '_airframes_service', None)
        lookup_enabled = not getattr(self, '_airframes_selection_error', False)
        if service is None and not getattr(self, '_airframes_profile_checked', True):
            with self.lock:
                if not self._airframes_profile_checked:
                    self._airframes_profile_checked = True
                    try:
                        if (self.directory/'airframes-settings.json').is_file():
                            service = self.airframes_service()
                    except (OSError, ValueError, sqlite3.DatabaseError):
                        self._airframes_selection_error = True
                        lookup_enabled = False
                        self.log.add('app', 'Airframes settings are unavailable. Open Airframes and radio sources to check the station profile.')
        return service.selection_status() if service else {
            'lookup_enabled': lookup_enabled, 'lookup_revision': 0, 'sources_running': False, 'source_revision': 0}

    def radio_devices(self):
        """Read tuner identities without opening an index used by a receiver."""
        from .radio_decoders import stable_backend_available
        capability = {'stable_key_supported': stable_backend_available(self.bundle)}
        with self.lock:
            service = self._airframes_service
            if service and service.sources.reserved_device_aliases():
                return {**capability, 'scan_allowed': False, 'devices': [],
                        'error': 'Stop the additional USB radio sources before rescanning their serial numbers.'}
            primary = -1
            if self.settings.value['receiver'] == 'usb' and self.thread and self.thread.is_alive():
                primary = self.primary_device_index()
                if primary is None:
                    return {**capability, 'scan_allowed': False, 'devices': [],
                            'error': 'Wait for the primary tuner index before scanning other USB receivers.'}
            skip = []
            if self._flarm_thread and self._flarm_thread.is_alive():
                index = self.flarm.snapshot().get('device_index')
                if index is None:
                    return {**capability, 'scan_allowed': False, 'devices': [],
                            'error': 'Wait for the secondary FLARM tuner to finish starting before scanning.'}
                skip.append(int(index))
            devices = inventory_devices(self._flarm_executable, primary, skip_indexes=skip)
            reserved = {str(value) for value in [primary, *skip]}
            devices = [row for row in devices if str(row['index']) not in reserved]
            return {**capability, 'devices': devices, 'scan_allowed': True,
                    'error': None if devices else 'No available RTL-SDR tuner was found.'}

    def _available_radio_devices(self):
        inventory = self.radio_devices()
        if not inventory['devices'] and inventory['error']:
            raise ConfigError(inventory['error'])
        return inventory['devices']

    @staticmethod
    def _serial_port_inventory():
        """Return visible serial ports without opening or claiming a device."""
        try:
            from serial.tools import list_ports
            ports = list_ports.comports()
        except (ImportError, OSError, RuntimeError):
            return []
        return [{"device": str(port.device), "description": str(port.description or port.device)}
                for port in ports if isinstance(getattr(port, "device", None), str)
                and port.device and len(port.device) <= 253]

    def radio_serial_ports(self):
        """List selectable serial ports without probing RTL-SDR hardware."""
        return {"serial_ports": self._serial_port_inventory()}

    def _reserved_radios(self):
        devices: list[str | int | None] = []
        if self.thread and self.thread.is_alive():
            if self.settings.value['receiver'] == 'usb':
                devices.extend((self.primary_device_index(), self.settings.value['device'],
                                self._primary_device_serial, self._primary_device_key))
            elif self.settings.value['receiver'].endswith('serial'):
                devices.append(self.settings.value['serial_port'])
        if self._flarm_thread and self._flarm_thread.is_alive():
            flarm = self.flarm.snapshot()
            devices.extend((flarm.get('device_index'), self.flarm.preferences.get('device_serial'),
                            self.flarm.preferences.get('device_key')))
        return [value for value in devices if value is not None and str(value).strip()]

    def _check_radio_claim(self, *identities):
        service = getattr(self, '_airframes_service', None)
        if service is None:
            return
        def selector(value):
            return str(value).strip().casefold().removeprefix('serial:')
        claimed = {selector(item) for item in service.sources.reserved_device_aliases()}
        known = {selector(item) for item in identities if item is not None and str(item).strip()}
        if claimed and (not known or known & claimed):
            raise ConfigError('This receiver or serial port is already assigned to a running radio source. Choose a separate input.')

    def _additional_tuner_indices(self):
        service = getattr(self, '_airframes_service', None)
        if service is None:
            return ()
        return service.sources.claimed_indices()

    def stop_radio_sources(self):
        if self._airframes_service:
            self._airframes_service.stop()

    def start(self):
        with self.lock:
            if self.thread and self.thread.is_alive(): raise ConfigError('The receiver is already running.')
            if self.feeder.signup_process and self.feeder.signup_process.poll() is None: raise ConfigError('Finish or cancel registration before starting reception.')
            c = dict(self.settings.value)
            display_only = c['receiver'] == 'radarcape-http'
            if not display_only:
                check_feeder_input(c)
            else:
                self.stop_flarm()
            if c['receiver'] == 'usb':
                if self._additional_tuner_indices() and not str(c['device']).isdecimal():
                    if not self.cache_primary_device_identity(force=True):
                        raise ConfigError('Choose a primary USB index or a unique tuner identity before starting alongside the additional radios.')
                self._check_radio_claim(c['device'], self.primary_device_index(), self._primary_device_serial)
            elif c['receiver'].endswith('serial'):
                self._check_radio_claim(c['serial_port'])
            if c['receiver'] in ('usb','iq-file'):
                decoder_executable(self.bundle)
            if c['receiver'] == 'iq-file' and not Path(c['iq_file']).is_file():
                raise ConfigError('Choose an existing unsigned 8-bit I/Q recording (.uc8).')
            if c['feed_enabled'] and not self.settings.key() and not display_only:
                raise ConfigError('Enter your Flightradar24 sharing key, or turn off uploading for local reception.')
            self.stop_event.clear(); self.error = ''; self.frames = 0; self.last_frame = time.time()
            self.radarcape_aircraft = []
            self.radarcape_updated_at = None
            self.radarcape_error = ''
            self.radarcape_report_first_seen = {}
            source = c['receiver']
            def observed(row, timestamp):
                self.activity.submit(row, timestamp)
                if not self._planefinder_failure:
                    try:
                        self.planefinder.submit_observation(row, source=source, timestamp=timestamp)
                    except Exception:
                        self._pause_planefinder()
            self.aircraft = Aircraft(c, observed); self.outputs = {}
            self.thread = None
            self.capture = None
            try:
                if not display_only:
                    self.activity.start(c)
                    self.capture = MessageCapture(self.directory,c['capture_mb'],c['receiver'])
                    for name in ('raw','bs','beast'):
                        if c[name]: self.outputs[name] = Broadcast(c['bind_interface'], c[name+'_port'])
                    self.feed_stream = Broadcast('127.0.0.1', 0) if c['feed_enabled'] else None
                self.contributor_error = ''
                if not display_only and c['contributor_enabled'] and c['receiver'] in (
                        'usb', 'beast-tcp', 'beast-serial', 'avr-tcp', 'avr-serial'):
                    try:
                        self.contributor_stream = Broadcast(c['contributor_bind'], c['contributor_port'],
                                                            monitor_disconnects=True)
                    except OSError as error:
                        self.contributor_error = (
                            f'Could not listen on port {c["contributor_port"]}: {error}. '
                            'Choose a free port or stop the other listener, then restart reception.'
                        )
                self.feed_format = 'beast' if c['receiver'] in ('usb','iq-file','beast-tcp','beast-serial') else 'avr'
                self.state = 'starting'; self.started = time.time()
                if c['receiver'] == 'usb' and self.flarm.preferences.get('enabled'):
                    # Release the secondary before the bounded full serial scan;
                    # refresh the primary identity before either radio opens.
                    self.stop_flarm()
                    self._primary_device_serial = ''
                    self._primary_device_key = ''
                    self._primary_identity_error = ''
                    self.cache_primary_device_identity(force=True)
                self.thread = threading.Thread(target=self._run, args=(c,), daemon=True, name='receiver')
                self.thread.start()
                if not display_only:
                    if c['feed_enabled']: self.feeder.start(c)
                    self.start_flarm()
            except Exception:
                self.stop(); raise
            self.log.add('app', 'Receiver started: '+c['receiver'])
    def stop(self):
        self.stop_event.set()
        flarm_error = None
        try:
            self.stop_flarm()
        except ConfigError as error:
            flarm_error = error
        self.planefinder.receiver_stopped()
        self.feeder.stop()
        connection = self.connection
        if connection:
            try: connection.close()
            except OSError: pass
        process = self.process
        if process and process.poll() is None:
            process.terminate()
            try: process.wait(4)
            except subprocess.TimeoutExpired: process.kill(); process.wait(2)
        thread = self.thread
        if thread and thread.ident is not None and thread is not threading.current_thread(): thread.join(10)
        if thread and thread.is_alive():
            raise ConfigError('The receiver is still stopping. Wait before changing settings.')
        for output in self.outputs.values(): output.close()
        self.outputs = {}
        if self.feed_stream: self.feed_stream.close(); self.feed_stream = None
        self._close_contributor_stream()
        self.state = 'stopped'; self.log.add('app', 'Receiver stopped.')
        self.activity.stop()
        if self.capture and (thread is None or thread.ident is None): self.capture.close()
        if flarm_error:
            raise flarm_error

    def configure_flarm(self, settings, *, device_serial='', device_key='', device_index=None):
        if settings.get('enabled'):
            self._check_radio_claim(device_index, device_serial, device_key)
        primary_index = self.primary_device_index()
        primary_serial = ''
        if isinstance(settings, dict) and settings.get('enabled') and primary_index is not None and primary_index >= 0:
            primary_serial = self._primary_device_serial
            if primary_serial and device_serial and primary_serial == device_serial:
                raise ConfigError('Choose a different USB tuner for FLARM than the main ADS-B receiver.')
            if self._primary_device_key and self._primary_device_key == device_key:
                raise ConfigError('Choose a different USB tuner for FLARM than the main ADS-B receiver.')
        if isinstance(settings, dict) and settings.get('enabled') and primary_index is not None:
            try:
                if int(device_index) == primary_index:
                    raise ConfigError('Choose a different USB tuner for FLARM than the main ADS-B receiver.')
            except (TypeError, ValueError, OverflowError):
                raise ConfigError('Choose a valid secondary tuner index.') from None
        self.stop_flarm()
        result = self.flarm.configure(
            settings, primary_device_serial=primary_serial,
            device_serial=device_serial, device_key=device_key, device_index=device_index,
        )
        if result.get('enabled'):
            self.start_flarm()
        return self.flarm.snapshot()

    def cache_primary_device_identity(self, *, force=False):
        """Resolve the configured USB primary serial only while it is idle."""
        if self.settings.value.get('receiver') != 'usb':
            self._primary_device_serial = ''
            self._primary_device_key = ''
            self._primary_device_index = None
            self._primary_identity_error = ''
            return True
        if self.thread and self.thread.is_alive():
            return self._primary_device_index is not None
        if self._primary_device_serial and not force:
            return True
        inventory = inventory_devices(self._flarm_executable, -1, skip_indexes=self._additional_tuner_indices())
        selected = resolve_primary_device(self.settings.value.get('device', ''), inventory)
        if selected is None:
            self._primary_device_serial = ''
            self._primary_device_key = ''
            self._primary_device_index = None
            self._primary_identity_error = 'The saved primary tuner selection could not be matched to a unique USB device.'
            return False
        self._primary_device_index = int(selected['index'])
        key = selected.get('device_key', '')
        self._primary_device_key = (key if key and
                                    sum(device.get('device_key') == key for device in inventory) == 1
                                    else '')
        serial = selected.get('serial', '')
        self._primary_device_serial = (serial if serial and
                                       sum(device.get('serial') == serial for device in inventory) == 1
                                       else '')
        self._primary_identity_error = ''
        return self._primary_device_index is not None

    def primary_device_index(self):
        if self.settings.value.get('receiver') != 'usb':
            return -1
        if self._primary_device_index is not None:
            return self._primary_device_index
        selector = self.settings.value.get('device', '')
        try:
            index = int(selector)
        except (ValueError, TypeError, OverflowError):
            return None
        return index if index >= 0 else None

    def start_flarm(self):
        if not self.flarm.preferences.get('enabled'):
            return
        try:
            self._check_radio_claim(self.flarm.snapshot().get('device_index'),
                                    self.flarm.preferences.get('device_serial'),
                                    self.flarm.preferences.get('device_key'))
        except ConfigError as error:
            self.flarm.set_status('error', str(error))
            return
        if not self.flarm.supported:
            self.flarm.set_status('error', self.flarm.support_message or 'FLARM reception is not supported.')
            return
        if self.settings.value.get('receiver') == 'usb':
            if (self._primary_device_serial and
                    self._primary_device_serial == self.flarm.preferences.get('device_serial')):
                self.flarm.set_status('error', 'The selected FLARM tuner is the primary ADS-B tuner.')
                return
            if (self._primary_device_key and
                    self._primary_device_key == self.flarm.preferences.get('device_key')):
                self.flarm.set_status('error', 'The selected FLARM tuner is the primary ADS-B tuner.')
                return
        with self._flarm_lock:
            if self._flarm_thread and self._flarm_thread.is_alive():
                return
            self._flarm_stop_event.clear()
            self.flarm.set_status('starting', 'Starting the secondary FLARM receiver.')
            self._flarm_thread = threading.Thread(target=self._run_flarm, daemon=True,
                                                  name='secondary-flarm')
            self._flarm_thread.start()

    def stop_flarm(self):
        self._flarm_stop_event.set()
        session = self._flarm_session
        if session:
            session.stop()
        thread = self._flarm_thread
        if thread and thread.ident is not None and thread is not threading.current_thread():
            thread.join(6)
        if thread and thread.is_alive():
            raise ConfigError('The secondary FLARM tuner is still stopping. Wait before changing its settings.')
        self._flarm_thread = None
        self._flarm_session = None
        if not self.flarm.preferences.get('enabled'):
            self.flarm.set_status('disabled', 'FLARM reception is disabled.')
        elif self.flarm.supported:
            self.flarm.set_status('waiting', 'FLARM reception is enabled and waiting for the primary receiver to start.')

    def _run_flarm(self):
        retry = 1
        primary_index = self.primary_device_index()
        if primary_index is None:
            self.flarm.set_status('error', self._primary_identity_error or
                                  'The primary tuner selection is not resolved yet.')
            return
        serial = self.flarm.preferences.get('device_serial', '')
        device_key = self.flarm.preferences.get('device_key', '')
        coordinates = (self.settings.value.get('latitude'), self.settings.value.get('longitude'))
        if coordinates[0] is None or coordinates[1] is None:
            self.flarm.set_status('error', 'Save the receiver latitude and longitude to decode FLARM positions.')
            return

        def on_frame(frame):
            report = decode_legacy(frame.raw_frame, frame.rx_utc,
                                   coordinates[0], coordinates[1], geoid_separation_m=0)
            if report is not None:
                self.flarm.ingest(report)

        def on_status(state, message):
            if state == 'error':
                reason = self._flarm_error_reason(message)
                self.flarm.set_status('error', reason, reason)
            else:
                self.flarm.set_status(state, message)

        while not self._flarm_stop_event.is_set():
            session = None
            try:
                devices = list_flarm_devices(self._flarm_executable, primary_index,
                                             skip_indexes=self._additional_tuner_indices())
                matches = [device for device in devices
                           if ((device_key and device.get('device_key') == device_key)
                               or (not device_key and serial and device.get('serial') == serial))]
                if len(matches) != 1:
                    raise RuntimeError('saved secondary tuner is unavailable or ambiguous')
                device = matches[0]
                if not device_key and serial:
                    if not self.flarm.adopt_device_identity(
                            device_key=device.get('device_key', ''),
                            device_serial=device.get('serial', ''), device_index=device.get('index')):
                        raise RuntimeError('saved serial-only tuner could not be upgraded to a stable device identity')
                    device_key = device.get('device_key', '')
                if not device_key:
                    raise RuntimeError('saved tuner is missing its stable USB device identity')
                if serial and device.get('serial') and device.get('serial') != serial:
                    raise RuntimeError('saved tuner serial does not match the selected device identity')
                index = int(device['index'])
                self.flarm.set_device_index(index)
                session = FlarmIqSession(
                    str(self._flarm_executable), device_index=index, serial=serial,
                    device_key=device_key,
                    primary_index=primary_index,
                    primary_serial=self._primary_device_serial if primary_index >= 0 else '',
                    primary_key=self._primary_device_key if primary_index >= 0 else '',
                    on_frame=on_frame, on_status=on_status,
                )
                self._flarm_session = session
                session.run()
                retry = 1
            except Exception as error:
                if not self._flarm_stop_event.is_set():
                    reason = self._flarm_error_reason(error)
                    self.flarm.set_status('error', reason, reason)
            finally:
                self._flarm_session = None
            if self._flarm_stop_event.wait(min(retry, 30)):
                break
            retry = min(retry * 2, 30)
    @staticmethod
    def _flarm_error_reason(error):
        """Map helper diagnostics to concise Settings text without raw output."""
        detail = str(error).casefold()
        if 'serial' in detail and ('match' in detail or 'assigned to the primary' in detail):
            return 'The saved tuner serial no longer matches this USB device. Rescan and save the secondary tuner again.'
        if 'primary' in detail or 'different from the primary' in detail:
            return 'The selected tuner conflicts with the primary ADS-B receiver. Choose a different secondary tuner.'
        if 'ambiguous' in detail or 'uniquely identify' in detail:
            return 'The USB tuner identity is ambiguous. Choose a radio with a unique device identity.'
        if 'device key' in detail or 'device identity' in detail or 'device path' in detail:
            return 'The saved USB tuner identity changed or is invalid. Rescan and save the secondary tuner again.'
        if any(term in detail for term in ('open', 'usb', 'driver', 'configure', 'access', 'permission')):
            return 'Could not open the secondary RTL-SDR. Check its Windows driver and close other software using it.'
        if 'frequency' in detail or 'tune' in detail or 'sample' in detail:
            return 'The secondary RTL-SDR could not tune the Australian FLARM band. Check tuner support and connection.'
        return 'The secondary FLARM receiver stopped. Check the tuner connection and Windows driver; it will retry.'
    def _activity_runtime(self):
        monitor = self.feeder.snapshot().get('monitor') or {}
        try:
            sent_time=int(float(monitor.get('feed_last_ac_sent_time',0)))
            sent_count=int(float(monitor.get('feed_last_ac_sent_num',-1)))
        except (ValueError,TypeError,OverflowError):
            sent_time,sent_count=0,-1
        return self.frames,self.aircraft.rejected,sent_time,sent_count
    def _activity_quality(self):
        quality = self.quality
        aircraft = self.aircraft
        totals = quality.totals() if hasattr(quality, 'totals') else {}
        diag = aircraft.diagnostics() if hasattr(aircraft, 'diagnostics') else {}
        return {
            'quality_id': id(quality),
            'aircraft_id': id(aircraft),
            'input_byte_source': getattr(quality, 'input_byte_source', ''),
            'metrics_mode': getattr(quality, 'metrics_mode', 'raw_frames'),
            'mode_s': totals.get('mode_s', 0),
            'accepted': totals.get('accepted', 0),
            'rejected': aircraft.rejected,
            'mode_ac': totals.get('mode_ac', 0),
            'input_bytes': totals.get('input_bytes', 0),
            'df_counts': totals.get('df_counts', {}),
            'levels': totals.get('levels', 0),
            'power': totals.get('power', 0.0),
            'strong': totals.get('strong', 0),
            'measured_corrections': totals.get('measured_corrections', 0),
            'corrected': totals.get('corrected', 0),
            'clean_accepted': totals.get('clean_accepted', 0),
            'crc_fail': diag.get('crc_fail', 0) + diag.get('crc_invalid', 0),
            'untrusted_icao': diag.get('untrusted_icao', 0),
            'position_rejected': diag.get('position_rejected', 0) + diag.get('position_out_of_range', 0),
        }
    def _frame(self, frame):
        self.last_frame = time.time(); self.frames += 1
        legacy = len(frame.data)==2
        if self.capture:
            self.capture.submit(self.last_frame,'mode-ac' if legacy else 'mode-s',frame.data,
                                frame.timestamp,frame.signal,frame.corrected)
        sbs = None if legacy else self.aircraft.frame(frame)
        self.quality.observe(frame, sbs is not None)
        now = time.monotonic()
        if now >= self.quality.next_summary:
            self.quality.next_summary = now + 60
            report = self.quality.snapshot()
            totals = self.capture.status() if self.capture else {}
            diag = self.aircraft.diagnostics() if hasattr(self.aircraft, 'diagnostics') else {}
            self.log.add('reception-quality', json.dumps({
                'seconds':report['seconds'],'mode_s':report['mode_s'],'accepted':report['accepted'],
                'mode_ac':report['mode_ac'],'accepted_rate':report['accepted_rate'],'clean_rate':report['clean_rate'],
                'mean_dbfs':report['mean_dbfs'],'strong_pct':report['strong_pct'],'corrected_pct':report['corrected_pct'],
                'crc_fail':diag.get('crc_fail',0)+diag.get('crc_invalid',0),
                'untrusted_icao':diag.get('untrusted_icao',0),
                'position_rejected':diag.get('position_rejected',0)+diag.get('position_out_of_range',0),
                'ambiguous_commb':diag.get('ambiguous_commb',0),
                'archived':totals.get('written',0),'archive_dropped':totals.get('dropped',0)
            },separators=(',',':')))
        # Forward valid and undecoded Mode-S frames; the official feeder validates its own data.
        if 'raw' in self.outputs: self.outputs['raw'].publish(frame.avr())
        if 'beast' in self.outputs: self.outputs['beast'].publish(frame.beast())
        if 'bs' in self.outputs: self.outputs['bs'].publish(sbs)
        feed_stream = self.feed_stream
        if feed_stream and not legacy:
            feed_stream.publish(frame.beast() if self.feed_format == 'beast' else frame.avr())
        contributor_stream = getattr(self, 'contributor_stream', None)
        if contributor_stream and not legacy and frame.timestamp is not None:
            contributor_stream.publish(frame.beast())
    def _run(self, c):
        if c['receiver'] == 'radarcape-http':
            self._run_radarcape(c)
            return
        retry = 1
        while not self.stop_event.is_set():
            try:
                self.quality = ReceptionQuality(c)
                if c['receiver'].endswith('serial'):
                    self.quality.input_byte_source = 'Serial input bytes'
                elif c['receiver'].endswith('tcp'):
                    self.quality.input_byte_source = 'TCP input bytes'
                elif platform.system() == 'Linux':
                    self.quality.input_byte_source = 'Local decoder Beast stream bytes'
                else:
                    self.quality.input_byte_source = 'Native decoder frame output bytes'
                self._planefinder_failure = ''
                try:
                    self.planefinder.receiver_started((c['latitude'], c['longitude']), c['receiver'])
                except Exception:
                    self._pause_planefinder()
                if c['receiver'] in ('usb','iq-file'): self._native(c)
                else: self._stream(c)
                if c['receiver'] == 'iq-file':
                    self.state = 'playback complete'; break
                if not self.stop_event.is_set(): raise OSError('Receiver disconnected.')
            except Exception as e:
                self.planefinder.receiver_stopped()
                if self.stop_event.is_set(): break
                self.error = str(e); self.state = 'reconnecting'; self.log.add('receiver', self.error)
                if c['receiver'] == 'iq-file': self.state = 'error'; break
                self.stop_event.wait(min(retry, 30)); retry = min(retry*2, 30)
            finally:
                if self.connection:
                    try: self.connection.close()
                    except OSError: pass
                    self.connection = None
                process = self.process
                if process and process.poll() is None:
                    process.terminate()
                    try: process.wait(3)
                    except subprocess.TimeoutExpired: process.kill(); process.wait(2)
                self.process = None
        # Recorded playback and terminal errors must release listeners too.
        self.planefinder.receiver_stopped()
        self.feeder.stop()
        outputs,self.outputs = self.outputs,{}
        for output in outputs.values(): output.close()
        stream,self.feed_stream = self.feed_stream,None
        if stream: stream.close()
        self._close_contributor_stream()
        if self.capture: self.capture.close()

    def _run_radarcape(self, config):
        from .radarcape import fetch_aircraft

        self.state = 'starting'
        while not self.stop_event.is_set():
            try:
                aircraft = fetch_aircraft(config['host'], config['input_port'])
            except Exception as error:
                self.radarcape_aircraft = []
                self.radarcape_updated_at = None
                self.radarcape_error = str(error)[:240]
                self.error = self.radarcape_error
                self.state = 'reconnecting'
                self.stop_event.wait(2)
                continue
            self.radarcape_aircraft = self._age_radarcape_reports(aircraft, time.time())
            self.radarcape_updated_at = time.time()
            self.radarcape_error = ''
            self.error = ''
            self.state = 'receiving'
            self.stop_event.wait(1)

    def _close_contributor_stream(self):
        stream, self.contributor_stream = self.contributor_stream, None
        if stream: stream.close()
    def _native(self, c):
        if platform.system() == 'Linux':
            return self._native_linux(c)
        self.last_frame = time.time()
        path = self.directory/'receiver.cfg'; path.write_text(decoder_config(c), encoding='utf-8')
        argv = [str(decoder_executable(self.bundle)), '--config', str(path), '--raw']
        argv += ['--infile', c['iq_file']] if c['receiver']=='iq-file' else ['--device', c['device']]
        p = subprocess.Popen(argv, cwd=self.directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             creationflags=HIDDEN)
        self.process = p; self.state = 'receiving'; self.error = ''; parser = AVRParser()
        def watchdog():
            while p.poll() is None and not self.stop_event.wait(1):
                last_frame = self.last_frame
                if c['global_timeout'] and last_frame is not None and time.time() - last_frame > c['global_timeout']:
                    self.log.add('receiver', 'No frames within the configured timeout; reconnecting.')
                    p.terminate(); return
        threading.Thread(target=watchdog, daemon=True).start()
        try:
            if p.stdout is None:
                raise OSError('No decoder output stream.')
            while not self.stop_event.is_set():
                line = p.stdout.readline(16384)
                if not line: break
                selected_device = re.search(rb'Using device\s+(\d+):', line, re.I)
                if selected_device and c['receiver'] == 'usb':
                    self._primary_device_index = int(selected_device[1])
                frames = parser.feed(line)
                if frames:
                    self.quality.observe_input_bytes(sum(len(frame.avr()) for frame in frames))
                    for frame in frames: self._frame(frame)
                elif line.strip():
                    gain = re.search(rb'Gain reported by device: (AUTO|\d+\.\d+ dB)\.', line)
                    if gain: self.quality.reported_gain = gain[1].decode()
                    steps = re.search(rb'Supported gains: ([0-9., -]+)', line)
                    if steps:
                        self.quality.gain_steps = tuple(sorted({float(value) for value in
                            re.findall(rb'-?\d+\.\d+', steps[1]) if 0 <= float(value) <= 60}))
                    self.log.add('decoder', line.decode(errors='replace'))
            rc = p.wait(4)
            if rc and not self.stop_event.is_set(): raise OSError(f'Decoder exited ({rc}). Check the receiver log and USB device permissions.')
        finally:
            if p.stdout is not None:
                p.stdout.close()

    def _native_linux(self, c):
        """Run FlightAware's pinned Linux decoder and ingest Beast on loopback."""
        self.last_frame = time.time()
        decoder = decoder_executable(self.bundle)
        beast_port = free_port()
        argv_config = dict(c)
        if c['receiver'] == 'iq-file': argv_config['iq_file'] = '-'
        argv = linux_decoder_argv(decoder, argv_config, beast_port)
        env = dict(os.environ)
        private_lib = self.bundle/'lib'
        if private_lib.is_dir():
            env['LD_LIBRARY_PATH'] = str(private_lib) + (':' + env['LD_LIBRARY_PATH'] if env.get('LD_LIBRARY_PATH') else '')
        p = subprocess.Popen(argv, cwd=self.directory, env=env, stdin=subprocess.PIPE if c['receiver']=='iq-file' else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=HIDDEN)
        self.process = p
        self.state = 'starting'
        def collect_output():
            if p.stdout is None:
                return
            for line in iter(p.stdout.readline, b''):
                if line.strip(): self.log.add('decoder', line.decode(errors='replace'))
        threading.Thread(target=collect_output, daemon=True, name='decoder-log').start()
        connection = None
        input_writer = None
        input_errors = []
        deadline = time.monotonic() + 15
        try:
            while not self.stop_event.is_set() and time.monotonic() < deadline:
                if p.poll() is not None:
                    raise OSError(f'Linux decoder exited ({p.returncode}). Check the RTL-SDR USB permissions and device index.')
                try:
                    connection = socket.create_connection(('127.0.0.1', beast_port), timeout=0.5)
                    break
                except OSError:
                    self.stop_event.wait(0.15)
            if self.stop_event.is_set(): return
            if connection is None:
                raise OSError('Linux decoder did not open its loopback Beast output within 15 seconds.')
            self.connection = connection
            connection.settimeout(1)
            self.state = 'receiving'; self.error = ''
            parser = BeastParser()
            if c['receiver'] == 'iq-file':
                input_stream = p.stdin
                if input_stream is None:
                    raise OSError('No decoder input stream for recorded playback.')
                def write_recording():
                    try:
                        with open(c['iq_file'], 'rb') as recording:
                            shutil.copyfileobj(recording, input_stream, length=65536)
                    except (BrokenPipeError, OSError) as error:
                        if not self.stop_event.is_set(): input_errors.append(error)
                    finally:
                        try: input_stream.close()
                        except (BrokenPipeError, OSError, ValueError): pass
                input_writer = threading.Thread(target=write_recording, daemon=True, name='iq-file-input')
                input_writer.start()
            while not self.stop_event.is_set():
                try: data = connection.recv(16384)
                except (socket.timeout, TimeoutError): data = None
                if data == b'':
                    if input_writer is not None:
                        input_writer.join(2)
                        if input_writer.is_alive():
                            raise OSError('Recorded I/Q input writer did not finish after decoder EOF.')
                        if input_errors:
                            raise OSError('Could not finish writing the recorded I/Q input.') from input_errors[0]
                        try: exit_code = p.wait(timeout=3)
                        except subprocess.TimeoutExpired: exit_code = None
                        if exit_code == 1:
                            self.state = 'playback complete'
                            return
                    raise OSError('Linux decoder Beast connection closed.')
                if data:
                    self.quality.observe_input_bytes(len(data))
                    for frame in parser.feed(data): self._frame(frame)
                if input_errors:
                    raise OSError('Could not finish writing the recorded I/Q input.') from input_errors[0]
                if c['global_timeout'] and time.time()-self.last_frame > c['global_timeout']:
                    raise OSError('No frames within the configured global timeout.')
        finally:
            if connection:
                try: connection.close()
                except OSError: pass
            self.connection = None
            if p.poll() is None:
                p.terminate()
                try: p.wait(4)
                except subprocess.TimeoutExpired: p.kill(); p.wait(2)
            if p.stdout: p.stdout.close()
            if input_writer is not None: input_writer.join(2)
    def _stream(self, c):
        serial_mode = c['receiver'].endswith('serial')
        if serial_mode:
            import serial
            connection = serial.Serial(c['serial_port'], c['baudrate'], timeout=1)
        else:
            connection = socket.create_connection((c['host'],c['input_port']), timeout=5)
            self._reject_contributor_self_connection(connection, c)
            connection.settimeout(1)
        self.connection = connection; self.state = 'receiving'; self.error = ''; self.last_frame = time.time()
        parser = BeastParser() if c['receiver'].startswith('beast') else AVRParser()
        buffer = bytearray()
        discard_line = False
        while not self.stop_event.is_set():
            try: data = connection.read(4096) if serial_mode else connection.recv(16384)
            except (socket.timeout, TimeoutError): data = None
            if data == b'' and not serial_mode: raise OSError('Remote receiver closed the connection.')
            if data:
                quality = getattr(self, 'quality', None)
                if quality is not None:
                    quality.observe_input_bytes(len(data))
                if c['receiver'] in ('sbs-tcp', 'sbs-serial'):
                    if discard_line:
                        _, end, data = data.partition(b'\n')
                        discard_line = not end
                    buffer.extend(data)
                    while b'\n' in buffer:
                        line, _, remainder = buffer.partition(b'\n'); buffer = bytearray(remainder)
                        if len(line) > 65536:
                            if self.capture: self.capture.discard()
                            continue
                        if self.capture: self.capture.submit(time.time(),'sbs',bytes(line)+b'\n')
                        self.aircraft.ingest_sbs(line.decode('ascii',errors='replace'))
                        self.last_frame = time.time(); self.frames += 1
                        if 'bs' in self.outputs: self.outputs['bs'].publish(line+b'\n')
                    if len(buffer)>65536:
                        if self.capture: self.capture.discard()
                        buffer.clear()
                        discard_line = True
                else:
                    for frame in parser.feed(data): self._frame(frame)
            if c['global_timeout'] and time.time()-self.last_frame > c['global_timeout']:
                raise OSError('No frames within the configured global timeout.')

    def _reject_contributor_self_connection(self, connection, config):
        if (config['receiver'] not in ('beast-tcp', 'avr-tcp') or not config['contributor_enabled']
                or config['input_port'] != config['contributor_port']):
            return
        stream = getattr(self, 'contributor_stream', None)
        if stream is None:
            return
        try:
            local_address = ipaddress.ip_address(connection.getsockname()[0])
            peer_address = ipaddress.ip_address(connection.getpeername()[0])
            bind_address = ipaddress.ip_address(stream.socket.getsockname()[0])
        except (OSError, ValueError, IndexError):
            return
        listener_covers_peer = bind_address.is_unspecified or bind_address == peer_address
        if local_address == peer_address and listener_covers_peer:
            connection.close()
            raise ConfigError('The TCP input connects to this contributor stream and would create a feedback loop.')
    def _pause_planefinder(self):
        self._planefinder_failure = 'Plane Finder sharing paused after a local error. Restart the receiver to try again.'
        self.log.add('app', self._planefinder_failure)
        self.planefinder.receiver_stopped()

    def planefinder_status(self):
        status = self.planefinder.snapshot()
        if self._planefinder_failure and status['enabled']:
            status.update(state='error', message=self._planefinder_failure)
        # This application sends decoded observations, not hardware-timestamped
        # RF arrivals. Plane Finder receiver MLAT eligibility is therefore not
        # implied by sharing being enabled or by seeing network MLAT aircraft.
        if status['enabled']:
            status.update(
                mlat_status='unsupported_receiver',
                mlat_message=(
                    'This sender shares aircraft observations but is not a '
                    'Plane Finder MLAT-qualified receiver. Aircraft shown with '
                    'MLAT may have been positioned by other receivers.'
                ),
            )
        else:
            status.update(
                mlat_status='disabled',
                mlat_message='Plane Finder sharing is disabled; this station is not contributing MLAT observations.',
            )
        return {**status, 'latitude': self.settings.value['latitude'], 'longitude': self.settings.value['longitude']}

    def snapshot(self):
        c = self.settings.value
        radarcape = self._radarcape_snapshot()
        eligible = c['receiver'] in ('usb', 'beast-tcp', 'beast-serial', 'avr-tcp', 'avr-serial')
        if not c['contributor_enabled']:
            contributor = {'state':'off', 'port':c['contributor_port'], 'bind':c['contributor_bind'],
                           'clients':0, 'message':'The contributor stream is disabled.'}
        elif not eligible:
            contributor = {'state':'paused', 'port':c['contributor_port'], 'bind':c['contributor_bind'],
                           'clients':0, 'message':'Choose USB, AVR with @ timestamps, or a timestamped Beast input to share live messages.'}
        elif getattr(self, 'contributor_error', ''):
            contributor = {'state':'error', 'port':c['contributor_port'], 'bind':c['contributor_bind'],
                           'clients':0, 'message':self.contributor_error}
        elif (contributor_stream := getattr(self, 'contributor_stream', None)):
            contributor = {'state':'listening', 'port':contributor_stream.port,
                           'bind':c['contributor_bind'], 'clients':contributor_stream.client_count,
                           'message':('Live Beast messages are available to connected feeder software. '
                                      'AVR inputs must include @ timestamps.')}
        else:
            contributor = {'state':'stopped', 'port':c['contributor_port'], 'bind':c['contributor_bind'],
                           'clients':0, 'message':'Start the receiver to open the live contributor stream.'}
        quality = self.quality.snapshot()
        return {'state':self.state, 'error':self.error, 'started':self.started, 'frames':self.frames,
                'input':self.settings.value['receiver'], 'streams':{k:v.port for k,v in self.outputs.items()},
                'radarcape':radarcape,
                'contributor_stream':contributor,
                'airframes':self.airframes_selection_status(),
                'planefinder': self.planefinder_status(),
                'flarm': self.flarm.snapshot(),
                'activity':self.activity.snapshot(),
                'ship_alerts':self.ship_alerts.snapshot(),
                'quality':{**quality, 'activity_mode':self.activity.mode},
                'receiver_health':self._receiver_health(quality),
                'capture':self.capture.status() if self.capture else {},
                'feeder':self.feeder.snapshot(), **self.aircraft.snapshot()}

    def _radarcape_snapshot(self):
        config = self.settings.value
        if config['receiver'] != 'radarcape-http':
            return {'state': 'off', 'aircraft': [], 'display_aircraft': []}
        now = time.time()
        updated_at = self.radarcape_updated_at
        rows = []
        if updated_at is not None:
            elapsed = max(0.0, now - updated_at)
            for report in self.radarcape_aircraft:
                report_age = report.get('age_seconds')
                identity_age = report_age + elapsed if isinstance(report_age, (int, float)) else None
                if identity_age is None or identity_age <= 120:
                    row = {**report, 'age_seconds': identity_age,
                           'seen': round(identity_age, 1) if identity_age is not None else None}
                    position_age = report.get('position_age_seconds')
                    if (not isinstance(position_age, (int, float))
                            or position_age < 0 or position_age + elapsed > 30):
                        for key in ('latitude', 'longitude', 'altitude_ft', 'speed_knots',
                                    'track_degrees', 'vertical_rate_fpm', 'ground'):
                            row.pop(key, None)
                    rows.append(row)
        from .radarcape_display import merge_radarcape_display_rows
        display_aircraft = merge_radarcape_display_rows(
            [], {'aircraft': rows, 'updated_at': updated_at},
            now=now, ttl=120,
        )
        return {'state': 'error' if self.radarcape_error else self.state,
                'error': self.radarcape_error, 'host': config['host'],
                'port': config['input_port'], 'updated_at': updated_at,
                'aircraft': rows, 'display_aircraft': display_aircraft}

    def _age_radarcape_reports(self, reports, now):
        first_seen = self.radarcape_report_first_seen
        current = {}
        rows = []
        for report in reports:
            icao = report.get('icao')
            if not isinstance(icao, str):
                continue
            signature = json.dumps(report, sort_keys=True, separators=(',', ':'),
                                   ensure_ascii=True, allow_nan=False)
            previous = first_seen.get(icao)
            observed = report.get('observed_at_epoch')
            if isinstance(observed, (int, float)):
                age = max(0.0, now - observed)
            elif previous and previous['signature'] == signature:
                age = now - previous['first_seen']
            else:
                age = 0.0
            current[icao] = {'signature': signature,
                             'first_seen': previous['first_seen']
                             if previous and previous['signature'] == signature else now}
            row = dict(report)
            row['age_seconds'] = age
            rows.append(row)
        self.radarcape_report_first_seen = current
        return rows

    @staticmethod
    def _receiver_health(quality: dict) -> dict:
        health = {}
        if quality.get('mean_dbfs') is not None:
            health['signal_dbfs'] = quality['mean_dbfs']
        if quality.get('reported_gain') is not None:
            health['reported_gain'] = quality['reported_gain']
        if quality.get('device_index') is not None:
            health['device_index'] = quality['device_index']
        if quality.get('input_byte_source'):
            health['input_byte_source'] = quality['input_byte_source']
        return health

class Feeder:
    def __init__(self, receiver):
        self.receiver = receiver; self.process = None; self.thread = None; self.stop_event = threading.Event()
        self.state = 'stopped'; self.error = ''; self.root = receiver.directory/'feeder'
        self.http_port = None; self.signup_process = None; self.signup_text = ''; self.signup_lock = threading.RLock()
        self.signup_thread = None; self.signup_master_fd = None; self.signup_config_path = None
        stale = self.root/'etc/fr24feed.ini'
        if stale.exists(): stale.unlink()
    def prepare(self, c, signup=False):
        check_feeder_input(c)
        if platform.system() == 'Linux':
            return self._prepare_linux(c, signup)
        if platform.system() != 'Windows':
            raise ConfigError('Flightradar24 feeder setup is currently available on Windows and Linux only.')
        for d in ('etc','dev/shm','var/log/fr24feed','tmp','run','bin'): (self.root/d).mkdir(parents=True,exist_ok=True)
        (self.root/'dev/shm/decoder.txt').unlink(missing_ok=True)
        prepare_trust_store(self.root)
        # The official binary is unchanged. Only its small runtime filesystem is supplied.
        origin = self.receiver.bundle/'feeder/fr24feed'
        if not origin.is_file(): raise ConfigError('Official feeder is missing from the package.')
        dest = self.root/'bin/fr24feed'
        if not dest.exists() or dest.stat().st_size != origin.stat().st_size: shutil.copyfile(origin,dest)
        probes = self.receiver.bundle/'feeder/guest-probes'
        if not probes.is_file():
            raise ConfigError('The guest service-probe helper is missing. Extract the complete package again.')
        # This exact-command dispatcher is not a general Linux shell. The guest
        # has neither a Linux cron updater nor a fa-mlat-client installation.
        shutil.copyfile(probes,self.root/'bin/bash')
        (self.root/'etc/hosts').write_text('127.0.0.1 localhost\n::1 localhost\n',encoding='ascii')
        (self.root/'etc/nsswitch.conf').write_text('hosts: files dns\n',encoding='ascii')
        # Reuse the current Windows DNS servers, with no OS configuration changes.
        try:
            result = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',
                'Get-DnsClientServerAddress -AddressFamily IPv4 | ForEach-Object ServerAddresses | Select-Object -Unique'],
                capture_output=True,timeout=8,creationflags=HIDDEN)
            addresses = [str(ipaddress.IPv4Address(x.strip())) for x in result.stdout.decode(errors='replace').splitlines() if x.strip()]
        except (ValueError,OSError,subprocess.TimeoutExpired): addresses = []
        if addresses: (self.root/'etc/resolv.conf').write_text(''.join('nameserver '+a+'\n' for a in addresses),encoding='ascii')
        self.http_port = free_port()
        config = {'receiver':'beast-tcp' if self.receiver.feed_format=='beast' else 'avr-tcp',
                  'host':f'127.0.0.1:{self.receiver.feed_stream.port}' if self.receiver.feed_stream else '127.0.0.1:30005',
                  'bs':'no','raw':'no','mpx':'no','bind-interface':'127.0.0.1',
                  'httpd':'no','http-listen-port':self.http_port,'logmode':'0','gt':c['global_timeout'],
                  'mlat':'yes' if c['mlat'] and self.receiver.feed_format=='beast' else 'no',
                  'mlat-without-gps':'yes' if c['mlat_without_gps'] else 'no'}
        if signup:
            # In signup mode the vendor also interprets host as its service hostname.
            # Let it use its own service default; supply the receiver address only when feeding.
            config.pop('host')
            discovery = self.receiver.bundle/'feeder/pgrep'
            if not discovery.is_file():
                raise ConfigError('The registration discovery helper is missing. Extract the complete package again.')
            (self.root/'usr/bin').mkdir(parents=True,exist_ok=True)
            shutil.copyfile(discovery,self.root/'usr/bin/pgrep')
        else: config['fr24key'] = self.receiver.settings.key()
        (self.root/'etc/fr24feed.ini').write_text(format_ini(config),encoding='utf-8')
        env = dict(os.environ)
        env['SSL_CERT_FILE'] = '/etc/ssl/certs/ca-certificates.crt'
        env['OPENSSL_CONF'] = '/etc/ssl/openssl.cnf'
        # Emulator debug logging is separate from the official feeder's captured output.
        env['BLINK_LOG_FILENAME'] = '/dev/null'
        env['PATH'] = str(self.receiver.bundle/'feeder')+';'+env.get('PATH','')
        # SystemRoot is necessary for Cygwin networking; the parent environment retains it.
        argv = [str(self.receiver.bundle/'feeder/blink.exe'),'-m','-C',cygpath(self.root)]
        if signup: argv += ['/bin/fr24feed','--signup']
        else: argv += ['/bin/fr24feed']
        return argv,env

    def _prepare_linux(self, c, signup=False):
        """Prepare the vendor's bundled native Linux ELF without the Blink layer."""
        for d in ('etc', 'dev/shm', 'var/log/fr24feed', 'tmp', 'run', 'bin'):
            (self.root/d).mkdir(parents=True, exist_ok=True)
        monitor = self.root/'dev/shm/decoder.txt'
        monitor.unlink(missing_ok=True)
        origin = self.receiver.bundle/'feeder/fr24feed'
        if not origin.is_file(): raise ConfigError('Official Linux feeder is missing from the package.')
        if not os.access(origin, os.X_OK):
            raise ConfigError('Official Linux feeder is not executable. Extract the Linux package with file permissions preserved.')
        self.http_port = free_port()
        config = {'receiver':'beast-tcp' if self.receiver.feed_format=='beast' else 'avr-tcp',
                  'host':f'127.0.0.1:{self.receiver.feed_stream.port}' if self.receiver.feed_stream else '127.0.0.1:30005',
                  'bs':'no','raw':'no','mpx':'no','bind-interface':'127.0.0.1',
                  'httpd':'no','http-listen-port':self.http_port,'logmode':'0','gt':c['global_timeout'],
                  'mlat':'yes' if c['mlat'] and self.receiver.feed_format=='beast' else 'no',
                  'mlat-without-gps':'yes' if c['mlat_without_gps'] else 'no'}
        if signup:
            config.pop('host')
        else:
            config['fr24key'] = self.receiver.settings.key()
        config_path = self.root/'etc/fr24feed.ini'
        config_path.write_text(format_ini(config), encoding='utf-8')
        os.chmod(config_path, 0o600)
        self.signup_config_path = config_path
        env = dict(os.environ)
        cert = next((p for p in ('/etc/ssl/certs/ca-certificates.crt', '/etc/pki/tls/certs/ca-bundle.crt') if Path(p).is_file()), None)
        if cert: env['SSL_CERT_FILE'] = cert
        env['OPENSSL_CONF'] = '/etc/ssl/openssl.cnf'
        argv = [str(origin), f'--config-file={config_path}', f'--monitor-file={monitor}']
        if signup: argv.append('--signup')
        return argv, env
    def start(self, c):
        self.stop_event.clear(); self.error = ''
        argv,env = self.prepare(c)
        if platform.system() == 'Windows':
            terminal = self.receiver.bundle/'feeder/frw-pty.exe'
            if not terminal.is_file():
                raise ConfigError('The feeder process supervisor is missing. Extract the complete package again.')
            argv = [str(terminal),'--no-input',cygpath(Path(argv[0]))]+argv[1:]
        self.thread = threading.Thread(target=self._run,args=(argv,env),daemon=True,name='feeder')
        self.thread.start()
    def _run(self, argv, env):
        attempt = 0
        while not self.stop_event.is_set():
            p = None
            try:
                self.state = 'starting'
                # Every attempt must produce its own vendor status, including retries.
                (self.root/'dev/shm/decoder.txt').unlink(missing_ok=True)
                p = subprocess.Popen(argv,cwd=self.root,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL,creationflags=HIDDEN,startupinfo=hidden_startupinfo(),
                                     start_new_session=platform.system() == 'Linux')
                self.process = p; self.state = 'running — upload unconfirmed'; self.error = ''; process_started = time.monotonic()
                if p.stdout is None:
                    raise OSError('No feeder output stream.')
                while not self.stop_event.is_set():
                    line = p.stdout.readline(16384)
                    if not line: break
                    self.receiver.log.add('fr24feed',line.decode(errors='replace'))
                rc = p.wait(4)
                if self.stop_event.is_set(): break
                if time.monotonic() - process_started >= 300:
                    # Treat a long healthy session followed by a disconnect as a
                    # fresh outage; short crash loops still stop after three tries.
                    attempt = 0
                self.error = f'Official feeder exited ({rc}); see its log.'; self.state = 'error'
                self.receiver.log.add('fr24feed', self.error)
            except Exception as e:
                self.error = str(e); self.state = 'error'; self.receiver.log.add('fr24feed',self.error)
            finally:
                if p:
                    if platform.system() == 'Linux' or p.poll() is None:
                        terminate_process_tree(p)
                    if p.stdout is not None:
                        p.stdout.close()
            attempt += 1
            if attempt >= 3: break
            if self.stop_event.wait(10*attempt): break
        if not self.stop_event.is_set(): self.state = 'error'
    def stop(self):
        self.stop_event.set()
        p = self.process
        if p and (platform.system() == 'Linux' or p.poll() is None):
            terminate_process_tree(p)
        if self.thread and self.thread is not threading.current_thread(): self.thread.join(5)
        self.process = None; self.state = 'stopped'
        path = self.root/'etc/fr24feed.ini'
        path.unlink(missing_ok=True)
    def snapshot(self):
        # Monitor data comes from the official feeder. A running process is not evidence of accepted uploads.
        fields = {}
        path = self.root/'dev/shm/decoder.txt'
        if self.process and self.process.poll() is None and path.exists():
            try:
                for line in path.read_text(errors='replace')[:100000].splitlines():
                    if '=' in line:
                        k,v = line.split('=',1)
                        if re.fullmatch(r'[a-zA-Z0-9_-]+',k) and not any(x in k.lower() for x in ('key','email','token')):
                            fields[k] = v[:500]
            except OSError: pass
        state = 'connected to Flightradar24' if fields.get('feed_status') == 'connected' else self.state
        return {'state':state,'error':self.error,'monitor':fields,
                'version':'1.0.57-1', 'compatibility':'Experimental Windows runtime; verify each station using vendor monitor status and account activity.'}
    def signup_start(self):
        if self.receiver.thread and self.receiver.thread.is_alive(): raise ConfigError('Stop the receiver before registration.')
        if self.signup_process and self.signup_process.poll() is None: raise ConfigError('Registration is already open.')
        self.receiver.feed_format = 'beast'
        argv,env = self.prepare(self.receiver.settings.value,True)
        self.signup_text = ''
        if sys.platform == 'linux':
            import pty
            master, slave = pty.openpty()
            try:
                p = subprocess.Popen(argv, cwd=self.root, env=env, stdin=slave, stdout=slave,
                                     stderr=slave, start_new_session=True)
            finally:
                os.close(slave)
            self.signup_master_fd = master
        else:
            terminal = self.receiver.bundle/'feeder/frw-pty.exe'
            if not terminal.is_file():
                raise ConfigError('The registration terminal helper is missing. Extract the complete package again.')
            argv = [str(terminal),cygpath(Path(argv[0]))]+argv[1:]
            p = subprocess.Popen(argv,cwd=self.root,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT,creationflags=HIDDEN,startupinfo=hidden_startupinfo())
        self.signup_process = p
        def reader():
            saved = False
            while True:
                if self.signup_master_fd is not None:
                    try: chunk = os.read(self.signup_master_fd, 1)
                    except OSError: chunk = b''
                    b = chunk
                elif p.stdout is not None:
                    b = p.stdout.read(1)
                else:
                    break
                if not b: break
                with self.signup_lock: self.signup_text = (self.signup_text+b.decode('utf-8',errors='replace'))[-30000:]
                # The vendor may wait indefinitely after saving a completed signup.
                # Closing its terminal input allows the supervisor to reap the tree.
                if not saved and re.search(r'Saving settings to /etc/fr24feed\.ini\.\.\.\s*OK', self.signup_text):
                    saved = True
                    if self.signup_master_fd is None and p.stdin is not None:
                        try: p.stdin.close()
                        except (BrokenPipeError,OSError,ValueError): pass
            p.wait()
            if self.signup_master_fd is None:
                if p.stdout is not None:
                    p.stdout.close()
                if p.stdin is not None:
                    p.stdin.close()
            path = self.signup_config_path or (self.root/'etc/fr24feed.ini')
            try:
                result = parse_ini(path.read_text(encoding='utf-8'))
                if result.get('fr24key'):
                    self.receiver.settings.save_key(result['fr24key'])
                    with self.signup_lock: self.signup_text += '\n'+key_storage_description()+'\n'
            except (OSError,ValueError): pass
            finally:
                path.unlink(missing_ok=True)
                if self.signup_master_fd is not None:
                    try: os.close(self.signup_master_fd)
                    except OSError: pass
                    self.signup_master_fd = None
        self.signup_thread = threading.Thread(target=reader,daemon=True)
        self.signup_thread.start()
    def signup_answer(self, answer):
        p = self.signup_process
        if not p or p.poll() is not None: raise ConfigError('Registration is not running.')
        if not isinstance(answer,str) or len(answer)>512 or any(c in answer for c in '\r\n\0'):
            raise ConfigError('Enter one answer, up to 512 characters.')
        if self.signup_master_fd is not None:
            os.write(self.signup_master_fd, (answer+'\n').encode('utf-8'))
        else:
            p.stdin.write((answer+'\n').encode('utf-8')); p.stdin.flush()
    def signup_snapshot(self):
        with self.signup_lock:
            text = re.sub(r'(?i)\b[0-9a-f]{16}\b','[sharing key stored securely]',self.signup_text)
        return {'running':bool(self.signup_process and self.signup_process.poll() is None),'text':text}
    def signup_stop(self):
        if self.signup_process and self.signup_process.poll() is None:
            if self.signup_master_fd is not None:
                try: os.close(self.signup_master_fd)
                except OSError: pass
                self.signup_master_fd = None
            else:
                try: self.signup_process.stdin.close()
                except (BrokenPipeError,OSError,ValueError): pass
            try: self.signup_process.wait(4)
            except subprocess.TimeoutExpired:
                terminate_process_tree(self.signup_process)
        if self.signup_thread: self.signup_thread.join(4)
        self.signup_process = None
