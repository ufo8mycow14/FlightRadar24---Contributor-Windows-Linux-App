"""In-process application operations shared by the desktop and optional HTTP API.

Calls may block while starting/stopping processes or scanning devices. Desktop
adapters run execute() on a worker; this module has no GUI or HTTP dependency.
"""
from __future__ import annotations
from dataclasses import dataclass
import hashlib, io, json, math, os, platform, re, subprocess, threading, time, zipfile
from typing import Any, Callable, TypeGuard
from urllib.parse import urlsplit, parse_qs
from .airport_paths import classify_live_flow, extract_airport_paths, load_airport_catalog
from .aircraft_photos import lookup_aircraft_photos
from .aircraft_symbols import aircraft_key, aircraft_symbol, firefighting_role
from .config import ConfigError, validate
from .conflicts import evaluate_conflicts
from .display import is_emergency
from .flarm import list_devices as list_flarm_devices
from .migration import import_ini, export_ini, export_pi24_profile
from .planefinder_registration import RegistrationError, create_share_code, registration_draft
from .planefinder import RegistrationPersistenceError
from .runtime import HIDDEN, Receiver, check_feeder_input, decoder_executable
from .receiver_hardware import status_for_input
from .reception import StationJournal, station_pulse
from .responsewatch_feed import build_sa_feed_snapshot


@dataclass(frozen=True)
class ControlResult:
    status: int
    data: Any
    mime: str = 'application/json; charset=utf-8'
    filename: str | None = None


def _map_row(row, airports, alerts):
    return {
        **row,
        'symbol': aircraft_symbol(row),
        'firefighting_role': firefighting_role(row),
        'flow': classify_live_flow(row, airports) or 'enroute',
        'map_emergency': is_emergency(row),
        'conflict': alerts.get(row.get('icao'), {}).get('level', ''),
    }


def _flarm_active(receiver: Receiver) -> bool:
    worker = getattr(receiver, '_flarm_thread', None)
    return bool(worker and worker.is_alive())


def _valid_registration(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(re.fullmatch(r'[A-Z0-9][A-Z0-9-]{0,15}', value.strip().upper()))


class Controller:
    def __init__(self, receiver: Receiver, shutdown: Callable[[], None]) -> None:
        self.receiver = receiver
        self.settings = receiver.settings
        self.shutdown = shutdown
        self.operation_lock = threading.Lock()
        self.journal = StationJournal()
        self.planefinder_registration_lock = threading.Lock()

    def execute(self, path: str, method: str = 'GET', data: dict[str, Any] | None = None) -> ControlResult:
        """Return the same result for native callers and authenticated HTTP callers."""
        try:
            if method == 'GET':
                return self._get(path)
            if method != 'POST':
                return ControlResult(405, {'error': 'Use GET or POST requests.'})
            if data is None:
                data = {}
            if not isinstance(data, dict):
                raise ConfigError('Request must be an object.')
            photo = re.fullmatch(r'/api/aircraft/([0-9A-Fa-f]{6})/photo', path)
            if photo:
                return self._aircraft_photo(photo[1].upper(), data)
            enrichment = re.fullmatch(r'/api/aircraft/([0-9A-Fa-f]{6})/enrichment', path)
            if enrichment:
                return self._aircraft_enrichment(enrichment[1].upper(), data)
            if path == '/api/airframes/query':
                # Provider calls are deliberately outside operation_lock so a slow
                # read-only query cannot block receiver controls or local status.
                return self._airframes_query(data)
            if path == '/api/api-data/inspect':
                return self._inspect_api_data_row(data)
            if path == '/api/api-data/refresh':
                if set(data) - {'kind', 'ident', 'provider'}:
                    raise ConfigError('Choose regional positions or enter a flight identifier.')
                if self.settings.value.get('receiver') in ('iq-file', 'practice'):
                    return ControlResult(409, {'error': 'Online API Data requests are paused during playback or practice.'})
                result = self.receiver.api_data_service().refresh(
                    kind=data.get('kind', 'positions'), ident=data.get('ident', ''), provider=data.get('provider', ''))
                return ControlResult(200, self._api_result_with_row_ids(result))
            if path == '/api/planefinder/register-code':
                if not self.planefinder_registration_lock.acquire(blocking=False):
                    return ControlResult(409, {'error': 'A Plane Finder receiver-code request is already in progress.'})
                try:
                    with self.operation_lock:
                        return self._post(path, data)
                finally:
                    self.planefinder_registration_lock.release()
            with self.operation_lock:
                return self._post(path, data)
        except (ConfigError, ValueError, KeyError, TypeError) as error:
            return ControlResult(400 if method == 'POST' else 500, {'error': str(error)})
        except RegistrationPersistenceError as error:
            return ControlResult(500, {'error': str(error)})
        except Exception as error:
            if method == 'POST':
                self.receiver.log.add('app', str(error))
            return ControlResult(500, {'error': str(error)})

    def _get(self, path):
        receiver = self.receiver
        parsed=urlsplit(path)
        path=parsed.path
        if path == '/api/features':
            return ControlResult(200, receiver.activity.settings.public())
        if path == '/api/statistics':
            query = parse_qs(parsed.query)
            hours_text=query.get('hours',['24'])[0]
            hours=int(hours_text) if hours_text.isdigit() and len(hours_text)<8 else -1
            mode = query.get('mode', ['live'])[0]
            if hours not in (1,24,168,720,87600) or mode not in ('live','playback'):
                return ControlResult(400, {'error':'Choose a supported history period and data source.'})
            report = receiver.activity.store.report(receiver.activity.settings.value,hours,mode)
            report['health'] = receiver.activity.snapshot()
            return ControlResult(200, report)
        if path == '/api/airport-paths':
            query = parse_qs(parsed.query)
            code = (query.get('code', [''])[0] or '').strip().upper()
            hours_text = query.get('hours', ['168'])[0]
            hours = int(hours_text) if hours_text.isdigit() and len(hours_text) < 8 else -1
            mode = query.get('mode', ['live'])[0]
            if not re.fullmatch(r'[A-Z0-9-]{2,12}', code):
                return ControlResult(400, {'error': 'Choose a valid airport code.'})
            if hours not in (24, 168, 720, 87600) or mode not in ('live', 'playback'):
                return ControlResult(400, {'error': 'Choose a supported history period and data source.'})
            airports = receiver.activity.settings.value.get('airports') or []
            airport = next((a for a in airports if str(a.get('code', '')).upper() == code), None)
            if airport is None:
                catalog_hit = next((a for a in load_airport_catalog() if str(a.get('code', '')).upper() == code), None)
                if catalog_hit is not None:
                    airport = {
                        'code': catalog_hit['code'], 'name': catalog_hit['name'],
                        'latitude': catalog_hit['latitude'], 'longitude': catalog_hit['longitude'],
                        'radius_nm': 10.0,
                    }
            if airport is None:
                return ControlResult(404, {'error': f'Airport {code} was not found.'})
            data = extract_airport_paths(receiver.activity.store.path, airport, hours=hours, mode=mode)
            return ControlResult(200, data)
        if path == '/api/aircraft-key':
            return ControlResult(200, aircraft_key())
        if path == '/api/status':
            sample = time.monotonic_ns()
            status = receiver.snapshot()
            health = {**(status.get('receiver_health') or {}), **status_for_input(status.get('input', ''))}
            now = time.time()
            pulse = station_pulse(status, now)
            status = {**status, 'receiver_health': health, 'reception': pulse,
                      'station_journal': self.journal.observe(pulse, sample, now)}
            status.pop('message_intervals', None)
            rows = status.get('aircraft', [])
            radarcape = status.get('radarcape') or {}
            if rows or radarcape.get('display_aircraft'):
                activity = getattr(receiver, 'activity', None)
                features = activity.settings.value if activity is not None else {}
                airports = features.get('airports', [])
                enabled = features.get('display', {}).get('conflict_enabled', True)
                assessment = evaluate_conflicts(rows, enabled=enabled)
                status['conflict_assessment'] = assessment
                status['conflict_assessment_enabled'] = enabled
                if rows and hasattr(receiver, 'planefinder'):
                    rows = receiver.planefinder.attach_display_metadata(rows)
                status['aircraft'] = [_map_row(row, airports, assessment['alerts']) for row in rows]
                if radarcape.get('display_aircraft'):
                    status['radarcape'] = {**radarcape, 'display_aircraft': [
                        _map_row(row, airports, {}) for row in radarcape['display_aircraft']
                    ]}
            return ControlResult(200, status)
        if path == '/api/responsewatch/sa-feed':
            status = receiver.snapshot()
            if status.get('aircraft') and hasattr(receiver, 'planefinder'):
                status = {**status, 'aircraft': receiver.planefinder.attach_display_metadata(status['aircraft'])}
            return ControlResult(200, build_sa_feed_snapshot(status, self.settings.value))
        if path in ('/api/receiver-performance', '/api/receiver-coverage'):
            params = parse_qs(parsed.query, keep_blank_values=True)
            if (set(params) - {'hours', 'mode'} or params.get('hours', ['24']) != ['24']
                    or params.get('mode', ['live']) != ['live']):
                return ControlResult(400, {'error': 'Choose the 24-hour live receiver history.'})
            read_report = (receiver.activity.performance_history if path.endswith('performance')
                           else receiver.activity.coverage_volume)
            return ControlResult(200, read_report(mode='live', hours=24))
        if path == '/api/planefinder':
            return ControlResult(200, receiver.planefinder_status())
        if path == '/api/api-data':
            return ControlResult(200, receiver.api_data_service().settings())
        if path == '/api/api-data/results':
            service = receiver.api_data_service()
            snapshot = service.snapshot()
            providers = service.provider_snapshot()
            return ControlResult(200, {
                **{kind: self._api_result_with_row_ids(result) for kind, result in snapshot.items()},
                'by_provider': {
                    kind: {provider: self._api_result_with_row_ids(result)
                           for provider, result in results.items()}
                    for kind, results in providers.items()
                },
            })
        if path == '/api/airframes':
            return ControlResult(200, receiver.airframes_service().settings())
        if path == '/api/airframes/status':
            return ControlResult(200, receiver.airframes_service().snapshot())
        if path == '/api/marine':
            if parsed.query and not re.fullmatch(r'mmsi=[0-9]{9}', parsed.query):
                return ControlResult(400, {'error': 'Choose one nine-digit MMSI.'})
            return ControlResult(200, receiver.airframes_service().marine_status(parsed.query[5:]))
        if path == '/api/marine/settings':
            return ControlResult(200, receiver.airframes_service().marine.settings())
        if path == '/api/marine/alerts':
            return ControlResult(200, receiver.ship_alerts.settings())
        if path == '/api/acars/feed':
            from .acars_feed import build_acars_feed
            return ControlResult(200, build_acars_feed(receiver.airframes_service().sources.snapshot()))
        if path == '/api/airframes/catalog':
            from .airframes_catalog import catalog
            return ControlResult(200, catalog())
        if path == '/api/airframes/devices':
            return ControlResult(200, receiver.radio_devices())
        if path == '/api/airframes/serial-ports':
            return ControlResult(200, receiver.radio_serial_ports())
        if path == '/api/flarm':
            service = getattr(receiver, 'flarm', None)
            if service is None:
                return ControlResult(200, {'enabled': False, 'state': 'disabled',
                                           'supported': False, 'scan_allowed': False,
                                           'support_message': 'FLARM reception is unavailable in this runtime.',
                                           'frequency_band_mhz': [917.0, 926.2], 'tracks': [],
                                           'tracks_count': 0, 'frames': 0})
            primary_usb = (self.settings.value.get('receiver') == 'usb')
            scan_allowed = not (primary_usb and receiver.thread and receiver.thread.is_alive()
                                and receiver.primary_device_index() is None)
            return ControlResult(200, service.snapshot(scan_allowed=scan_allowed))
        if path == '/api/flarm/devices':
            return ControlResult(200, self.flarm_devices())
        if path.startswith('/api/aircraft/'):
            icao = path.removeprefix('/api/aircraft/').upper()
            if not re.fullmatch(r'[0-9A-F]{6}', icao):
                return ControlResult(400, {'error': 'Use a six-digit hexadecimal aircraft address.'})
            detail = receiver.aircraft.detail(icao)
            if detail is None:
                return ControlResult(404, {'error': 'Aircraft is no longer being received.'})
            metadata = receiver.planefinder.metadata_for(icao, callsign=detail.get('callsign') or '')
            if metadata:
                detail = {**detail, 'planefinder': metadata}
            api_registration = metadata.get('registration') if isinstance(metadata, dict) else ''
            service = getattr(receiver, '_airframes_service', None)
            match_detail = detail
            if service and self.settings.value['receiver'] != 'iq-file' and detail.get('seen', 0) <= 60:
                selection = service.selection_status()
                airframes = service.lookup.cached_icao(icao) if selection.get('lookup_enabled') else None
                local, _ = self._local_aircraft_information(
                    service, icao, detail.get('callsign') or '', metadata, airframes)
                airframe = airframes.get('airframe') if isinstance(airframes, dict) else None
                cached_registration = airframe.get('tail') if isinstance(airframe, dict) else ''
                match_detail = {**detail, 'radio_source': local['radio_source'],
                                'airframes_registration': cached_registration,
                                'registration_conflict': local['registration_conflict']}
                detail = {**detail, 'radio_source': local['radio_source'],
                          'radio_messages': local['messages']}
            api_details = self._matched_api_data(icao, match_detail, api_registration)
            if api_details:
                detail = {**detail, 'api_data': api_details}
            return ControlResult(200, detail)
        if path == '/api/settings':
            return ControlResult(200, self.settings.public())
        if path == '/api/logs':
            return ControlResult(200, receiver.log.snapshot())
        if path == '/api/signup':
            return ControlResult(200, receiver.feeder.signup_snapshot())
        if path == '/api/export':
            return ControlResult(200, export_ini(self.settings.value), 'text/plain; charset=utf-8', 'fr24feed.ini')
        if path == '/api/export/pi24':
            return ControlResult(200, export_pi24_profile(self.settings.value), 'text/plain; charset=utf-8', 'fr24feed-pi24.ini')
        if path == '/api/diagnostics':
            return ControlResult(200, self.diagnostics(), 'application/zip', 'omniradar-diagnostics.zip')
        if path == '/api/devices':
            return ControlResult(200, self.devices())
        return ControlResult(404, {'error': 'Not found.'})

    def _aircraft_photo(self, icao, data):
        if set(data) - {'registration', 'provider'} or 'registration' not in data or not isinstance(data['registration'], str):
            return ControlResult(400, {'error': 'Select a registration supplied for this aircraft.'})
        registration = data['registration'].strip().upper()
        if not re.fullmatch(r'[A-Z0-9][A-Z0-9-]{0,15}', registration):
            return ControlResult(400, {'error': 'Invalid aircraft registration.'})
        provider = data.get('provider', 'planefinder')
        if provider not in ('planefinder', 'airframes'):
            return ControlResult(400, {'error': 'Choose a supported aircraft registration source.'})
        aircraft = self.receiver.aircraft

        def still_matches():
            if self.receiver.aircraft is not aircraft or self.settings.value['receiver'] == 'iq-file':
                return False
            detail = aircraft.detail(icao)
            if not detail or detail.get('seen', 0) > 60:
                return False
            if provider == 'planefinder':
                metadata = self.receiver.planefinder.metadata_for(icao, callsign=detail.get('callsign') or '')
                return bool(metadata and metadata.get('registration', '').strip().upper() == registration)
            service = getattr(self.receiver, '_airframes_service', None)
            if service is None or not service.selection_status().get('lookup_enabled'):
                return False
            result = service.lookup.cached_icao(icao)
            record = result and result.get('airframe')
            if not record or str(record.get('tail') or '').strip().upper() != registration:
                return False
            callsign = detail.get('callsign') or ''
            pf_metadata = self.receiver.planefinder.metadata_for(icao, callsign=callsign)
            radio = service.sources.matches(icao, callsign=callsign, registration=registration)
            return all(str(row.get('registration') or registration).strip().upper() == registration
                       for row in (pf_metadata, radio) if row)

        if not still_matches():
            return ControlResult(409, {'error': 'The registration no longer matches the selected aircraft.'})
        result = lookup_aircraft_photos(registration)
        if not still_matches():
            return ControlResult(409, {'error': 'The received aircraft changed during the photo lookup.'})
        return ControlResult(200, result)

    def _aircraft_enrichment(self, icao, data):
        if data:
            return ControlResult(400, {'error': 'Aircraft enrichment takes no request fields.'})
        if self.settings.value['receiver'] == 'iq-file':
            return ControlResult(409, {'error': 'Airframes aircraft enrichment is available for live receiver aircraft only.'})
        aircraft = self.receiver.aircraft
        detail = aircraft.detail(icao)
        if not detail or detail.get('seen', 0) > 60:
            return ControlResult(404, {'error': 'Aircraft is no longer being received.'})
        identity = (detail.get('first_seen'), (detail.get('callsign') or '').strip().upper())
        def current_encounter():
            latest = aircraft.detail(icao)
            if (self.receiver.aircraft is aircraft and self.settings.value['receiver'] != 'iq-file'
                    and latest and latest.get('seen', 0) <= 60
                    and (latest.get('first_seen'), (latest.get('callsign') or '').strip().upper()) == identity):
                return latest
            return None

        service = getattr(self.receiver, '_airframes_service', None)
        disabled = {'state': 'disabled', 'airframe': None,
                    'message': 'Airframes aircraft lookup is turned off.'}
        airframes = disabled
        selection_reader = getattr(self.receiver, 'airframes_selection_status', None)
        selection = selection_reader() if callable(selection_reader) else (
            service.selection_status() if service else {'lookup_enabled': False})
        if selection.get('lookup_enabled'):
            if service is None:
                service = self.receiver.airframes_service()
            airframes = service.lookup.lookup_icao(icao)
        pf_metadata = self.receiver.planefinder.metadata_for(
            icao, callsign=detail.get('callsign') or '')
        latest = current_encounter()
        if latest is None:
            return ControlResult(409, {'error': 'The selected aircraft changed during Airframes lookup.'})

        local, photo_registration = self._local_aircraft_information(
            service, icao, latest.get('callsign') or '', pf_metadata, airframes)
        flight = None
        if service is not None and selection.get('lookup_enabled') and airframes.get('state') == 'ready':
            if local['registration_conflict']:
                flight = {'state': 'unmatched', 'source': 'Airframes',
                          'message': 'The available registrations disagree.'}
            else:
                flight = self._missing_flight_information(service.lookup, icao, latest, pf_metadata, local)
            if current_encounter() is None or service.selection_status().get('lookup_revision') != selection.get('lookup_revision'):
                return ControlResult(409, {'error': 'The selected aircraft or lookup settings changed.'})
        airframe = airframes.get('airframe') if isinstance(airframes, dict) else None
        cached_registration = airframe.get('tail') if isinstance(airframe, dict) else ''
        api_match_detail = {
            **latest,
            'planefinder': pf_metadata,
            'radio_source': local.get('radio_source'),
            'airframes_registration': cached_registration,
            'registration_conflict': local.get('registration_conflict', False),
        }
        return ControlResult(200, {'icao': icao, 'callsign': identity[1], 'first_seen': identity[0],
                                   'local': local, 'airframes': airframes, 'flight': flight,
                                   'photo_registration': photo_registration,
                                   'photo_provider': 'airframes' if photo_registration else None,
                                   'api_data': self._matched_api_data(icao, api_match_detail)})

    _API_ROW_FIELDS = {
        'positions': frozenset(('icao', 'callsign', 'latitude', 'longitude', 'altitude',
                                'groundspeed', 'track', 'vertical_rate', 'timestamp',
                                'registration', 'origin', 'destination', 'flight_number',
                                'data_source', 'aircraft_type', 'ident_icao', 'ident_iata', 'status',
                                'origin_country', 'baro_altitude_ft', 'geo_altitude_ft', 'velocity_mps',
                                'true_track', 'vertical_rate_mps', 'on_ground', 'squawk', 'spi',
                                'position_source', 'position_source_name', 'category', 'category_name',
                                'time_position', 'last_contact', 'sensors', 'altitude', 'groundspeed',
                                'fa_flight_id', 'ident_prefix', 'operator', 'operator_icao',
                                'operator_iata', 'type', 'route', 'origin_code', 'origin_code_icao',
                                'origin_code_iata', 'origin_code_lid', 'origin_name', 'origin_city',
                                'origin_timezone', 'destination_code', 'destination_code_icao',
                                'destination_code_iata', 'destination_code_lid', 'destination_name',
                                'destination_city', 'destination_timezone', 'origin_airport_info_url',
                                'destination_airport_info_url', 'departure_time', 'arrival_time',
                                'scheduled_out', 'estimated_out', 'actual_out', 'scheduled_off',
                                'estimated_off', 'actual_off', 'scheduled_on', 'estimated_on', 'actual_on',
                                'scheduled_in', 'estimated_in', 'actual_in', 'actual_runway_off',
                                'actual_runway_on', 'first_position_time', 'predicted_out', 'predicted_off',
                                'predicted_on', 'predicted_in', 'predicted_out_source',
                                'predicted_off_source', 'predicted_on_source', 'predicted_in_source',
                                'codeshares', 'codeshares_iata', 'departure_delay_seconds',
                                'arrival_delay_seconds', 'progress_percent', 'route_distance_miles',
                                'filed_airspeed_knots', 'filed_altitude_ft', 'filed_ete_seconds',
                                'blocked', 'position_only', 'foresight_predictions_available', 'cancelled',
                                'diverted', 'altitude_change', 'baggage_claim', 'gate_origin', 'gate_destination',
                                'terminal_origin', 'terminal_destination', 'seats_cabin_business',
                                'seats_cabin_coach', 'seats_cabin_first', 'atc_ident',
                                 'inbound_fa_flight_id', 'waypoints', 'waypoints_count', 'bounding_box',
                                 'aircraft_category', 'aircraft_class', 'last_movement', 'last_seen')),
        'flights': frozenset(('icao', 'callsign', 'ident_icao', 'ident_iata', 'registration', 'fa_flight_id',
                              'ident_prefix', 'flight_number', 'operator', 'operator_icao',
                              'operator_iata', 'aircraft_type', 'type', 'origin', 'destination',
                              'origin_code', 'origin_code_icao', 'origin_code_iata', 'origin_code_lid',
                              'origin_name', 'origin_city', 'origin_timezone', 'destination_code',
                              'destination_code_icao', 'destination_code_iata', 'destination_code_lid',
                              'destination_name', 'destination_city', 'destination_timezone',
                              'origin_airport_info_url', 'destination_airport_info_url',
                              'departure_time', 'arrival_time', 'scheduled_out', 'estimated_out',
                              'actual_out', 'scheduled_off', 'estimated_off', 'actual_off',
                              'scheduled_on', 'estimated_on', 'actual_on', 'scheduled_in',
                              'estimated_in', 'actual_in', 'codeshares', 'codeshares_iata',
                              'actual_runway_off', 'actual_runway_on', 'first_position_time',
                              'predicted_out', 'predicted_off', 'predicted_on', 'predicted_in',
                              'predicted_out_source', 'predicted_off_source',
                              'predicted_on_source', 'predicted_in_source',
                              'departure_delay_seconds', 'arrival_delay_seconds', 'progress_percent',
                              'route_distance_miles', 'filed_airspeed_knots', 'filed_altitude_ft',
                              'filed_ete_seconds', 'blocked', 'position_only',
                              'foresight_predictions_available', 'cancelled', 'diverted',
                              'altitude_change', 'route',
                              'baggage_claim', 'gate_origin', 'gate_destination',
                              'terminal_origin', 'terminal_destination', 'seats_cabin_business',
                              'seats_cabin_coach', 'seats_cabin_first', 'atc_ident',
                              'inbound_fa_flight_id', 'waypoints', 'waypoints_count', 'bounding_box',
                              'latitude', 'longitude', 'altitude', 'groundspeed', 'track',
                              'vertical_rate', 'timestamp', 'data_source', 'position_source',
                              'status', 'squawk', 'aircraft_category', 'aircraft_class',
                              'last_movement', 'last_seen')),
    }
    _API_PROVIDER_TITLES = {
        'opensky': 'OpenSky', 'flightaware': 'FlightAware', 'planefinder': 'Plane Finder',
    }

    @classmethod
    def _safe_api_row(cls, kind, row):
        if kind not in cls._API_ROW_FIELDS or not isinstance(row, dict):
            return {}
        safe: dict[str, Any] = {}
        text_fields = {'callsign': 32, 'registration': 16, 'origin': 16, 'destination': 16,
                       'flight_number': 32, 'data_source': 80, 'aircraft_type': 32,
                       'ident_icao': 32, 'ident_iata': 32, 'status': 64,
                       'origin_country': 80, 'position_source_name': 32, 'category_name': 64,
                        'squawk': 8, 'aircraft_category': 16, 'aircraft_class': 32,
                        'origin_airport_info_url': 512, 'destination_airport_info_url': 512,
                       'fa_flight_id': 80, 'ident_prefix': 16, 'operator': 80,
                       'operator_icao': 8, 'operator_iata': 8, 'type': 32, 'route': 400,
                       'origin_code': 16, 'origin_code_icao': 16, 'origin_code_iata': 16,
                       'origin_code_lid': 16, 'origin_name': 80, 'origin_city': 80,
                       'origin_timezone': 80, 'destination_code': 16,
                       'destination_code_icao': 16, 'destination_code_iata': 16,
                       'destination_code_lid': 16, 'destination_name': 80,
                       'destination_city': 80, 'destination_timezone': 80,
                       'scheduled_out': 40, 'estimated_out': 40, 'actual_out': 40,
                       'scheduled_off': 40, 'estimated_off': 40, 'actual_off': 40,
                       'scheduled_on': 40, 'estimated_on': 40, 'actual_on': 40,
                       'scheduled_in': 40, 'estimated_in': 40, 'actual_in': 40,
                       'position_source': 32, 'actual_runway_off': 40, 'actual_runway_on': 40,
                       'altitude_change': 16,
                       'first_position_time': 40, 'predicted_out': 40, 'predicted_off': 40,
                       'predicted_on': 40, 'predicted_in': 40, 'predicted_out_source': 32,
                       'predicted_off_source': 32, 'predicted_on_source': 32, 'predicted_in_source': 32,
                       'baggage_claim': 32, 'gate_origin': 32, 'gate_destination': 32,
                       'terminal_origin': 32, 'terminal_destination': 32, 'atc_ident': 32,
                       'inbound_fa_flight_id': 80, 'waypoints': 4000, 'bounding_box': 80}
        numeric_ranges = {
            'latitude': (-90, 90), 'longitude': (-180, 180), 'altitude': (-2000, 100000),
            'groundspeed': (0, 2000), 'track': (0, 360), 'vertical_rate': (-20000, 20000),
            'timestamp': (0, 4102444800),
            'last_movement': (946684800, 4102444800), 'last_seen': (946684800, 4102444800),
            'time_position': (0, 4102444800), 'last_contact': (0, 4102444800),
            'baro_altitude_ft': (-2000, 100000), 'geo_altitude_ft': (-2000, 100000),
            'velocity_mps': (0, 1500), 'true_track': (0, 360), 'vertical_rate_mps': (-100, 100),
            'position_source': (0, 10), 'category': (0, 20),
            'departure_delay': (-86400, 604800), 'arrival_delay': (-86400, 604800),
            'progress_percent': (0, 100), 'route_distance': (0, 50000),
            'filed_altitude': (0, 100000), 'filed_ete': (0, 172800),
            'departure_delay_seconds': (-86400, 604800),
            'arrival_delay_seconds': (-86400, 604800), 'filed_airspeed_knots': (0, 2000),
            'route_distance_miles': (0, 50000), 'filed_altitude_ft': (0, 100000),
            'filed_ete_seconds': (0, 172800), 'waypoints_count': (0, 100000),
            'seats_cabin_business': (0, 2000), 'seats_cabin_coach': (0, 2000),
            'seats_cabin_first': (0, 2000),
        }
        boolean_fields = {'on_ground', 'spi', 'blocked', 'position_only',
                          'foresight_predictions_available', 'cancelled', 'diverted'}
        list_fields = {'codeshares', 'codeshares_iata', 'sensors'}
        for key in cls._API_ROW_FIELDS[kind]:
            value = row.get(key)
            if key == 'icao':
                if isinstance(value, str) and re.fullmatch(r'[0-9A-Fa-f]{6}', value):
                    safe[key] = value.upper()
            elif key in text_fields:
                if isinstance(value, str):
                    clean = ''.join(character for character in value if ord(character) >= 32).strip()
                    if clean:
                        safe[key] = clean[:text_fields[key]]
            elif key in boolean_fields:
                if isinstance(value, bool):
                    safe[key] = value
            elif key in list_fields:
                if isinstance(value, list):
                    items = [item.strip()[:32] for item in value
                             if isinstance(item, str) and item.strip()][:20]
                    if key == 'sensors' and isinstance(value, list):
                        items = [str(item) for item in value
                                 if isinstance(item, int) and not isinstance(item, bool)
                                 and 0 <= item <= 2_147_483_647][:32]
                    if items:
                        safe[key] = ', '.join(items)
            elif key in numeric_ranges:
                lower, upper = numeric_ranges[key]
                if (isinstance(value, (int, float)) and not isinstance(value, bool)
                        and math.isfinite(value) and lower <= value <= upper):
                    safe[key] = value
            elif key in ('departure_time', 'arrival_time') and isinstance(value, str):
                clean = ''.join(character for character in value if ord(character) >= 32).strip()
                if clean and len(clean) <= 40:
                    safe[key] = clean
        return safe

    @classmethod
    def _api_result_with_row_ids(cls, result):
        if not isinstance(result, dict):
            return result
        kind = result.get('kind')
        provider = result.get('provider')
        provider = provider if provider in cls._API_PROVIDER_TITLES else ''
        received_at = result.get('received_at')
        if (not isinstance(received_at, (int, float)) or isinstance(received_at, bool)
                or not math.isfinite(received_at) or received_at <= 0):
            received_at = None
        rows = []
        raw_rows = result.get('rows')
        ident = result.get('ident') if kind == 'flights' else None
        if (ident is not None and (not isinstance(ident, str) or not re.fullmatch(r'[A-Z0-9*-]{1,16}', ident))):
            ident = None
        if kind in cls._API_ROW_FIELDS and isinstance(raw_rows, list):
            for index, raw_row in enumerate(raw_rows):
                row = cls._safe_api_row(kind, raw_row)
                row_id = cls._api_result_token(kind, provider, received_at, ident, index, row)
                rows.append({**row, 'row_id': row_id})
        safe_result = {**result, 'provider': provider, 'received_at': received_at, 'rows': rows}
        if kind == 'flights':
            safe_result['ident'] = ident or ''
        return safe_result

    def _inspect_api_data_row(self, data):
        if set(data) != {'kind', 'provider', 'received_at', 'index', 'row_id'}:
            raise ConfigError('Select a current API Data result row to inspect.')
        kind, provider = data.get('kind'), data.get('provider')
        if kind not in self._API_ROW_FIELDS or provider not in self._API_PROVIDER_TITLES:
            raise ConfigError('Select a supported API Data result row.')
        if (not isinstance(data.get('index'), int) or isinstance(data.get('index'), bool)
                or data['index'] < 0 or not isinstance(data.get('row_id'), str)
                or not re.fullmatch(r'[0-9a-f]{32}', data['row_id'])
                or not isinstance(data.get('received_at'), (int, float))
                or isinstance(data['received_at'], bool) or not math.isfinite(data['received_at'])):
            raise ConfigError('Select a valid API Data result row.')
        if self.settings.value.get('receiver') in ('iq-file', 'practice'):
            return ControlResult(409, {'error': 'API Data inspection is paused during playback or practice.'})
        service = getattr(self.receiver, '_api_data', None)
        if service is None:
            return ControlResult(409, {'error': 'This API Data result is no longer available.'})
        current = service.provider_result(kind, provider)
        if current is None:
            latest = service.snapshot().get(kind, {})
            current = latest if latest.get('provider') == provider else None
        if current is None:
            return ControlResult(409, {'error': 'This API Data result is no longer available.'})
        if (current.get('provider') != provider or current.get('received_at') != data['received_at']
                or not isinstance(current.get('rows'), list) or data['index'] >= len(current['rows'])):
            return ControlResult(409, {'error': 'API Data changed. Refresh the results and select a current row.'})
        result = self._api_result_with_row_ids(current)
        row = result['rows'][data['index']]
        if row.get('row_id') != data['row_id']:
            return ControlResult(409, {'error': 'API Data changed. Refresh the results and select a current row.'})
        row = {key: value for key, value in row.items() if key != 'row_id'}
        row_record = {'provider': provider, 'received_at': current['received_at'], 'row': row}
        details = {
            **row,
            'source': 'api-data',
            'data_source': self._API_PROVIDER_TITLES[provider],
            'api_data': {kind: [row_record]},
        }
        return ControlResult(200, details)

    @staticmethod
    def _api_result_token(kind, provider, received_at, ident, index, row):
        material = json.dumps([kind, provider, received_at, ident, index, row],
                              sort_keys=True, separators=(',', ':'), ensure_ascii=True)
        return hashlib.sha256(material.encode('ascii')).hexdigest()[:32]

    def _matched_api_data(self, icao, detail, registration=''):
        empty: dict[str, list[dict[str, Any]]] = {'positions': [], 'flights': []}
        if self.settings.value.get('receiver') in ('iq-file', 'practice'):
            return empty
        service = getattr(self.receiver, '_api_data', None)
        if service is None:
            return empty
        detail = detail if isinstance(detail, dict) else {}
        callsign = detail.get('callsign') if isinstance(detail, dict) else ''
        callsign = callsign.strip().upper() if isinstance(callsign, str) else ''
        local_registrations = set()
        for value in (detail.get('registration'), detail.get('airframes_registration'),
                      (detail.get('radio_source') or {}).get('registration')
                      if isinstance(detail.get('radio_source'), dict) else ''):
            if _valid_registration(value):
                local_registrations.add(value.strip().upper())
        local_registration = (next(iter(local_registrations))
                              if len(local_registrations) == 1 else '')
        local_registration_conflict = len(local_registrations) > 1 or bool(detail.get('registration_conflict'))
        provider_registration = registration
        metadata = detail.get('planefinder')
        metadata_registration = metadata.get('registration') if isinstance(metadata, dict) else ''
        if _valid_registration(metadata_registration):
            metadata_registration = metadata_registration.strip().upper()
            if _valid_registration(provider_registration):
                provider_registration = provider_registration.strip().upper()
                if provider_registration != metadata_registration:
                    local_registration_conflict = True
            provider_registration = metadata_registration
        provider_registration = (provider_registration.strip().upper()
                                 if _valid_registration(provider_registration) else '')
        registration_conflict = bool(
            local_registration_conflict or local_registration and provider_registration
            and local_registration != provider_registration
        )
        known_registration = ('' if registration_conflict else
                              local_registration or provider_registration)
        matches: dict[str, list[dict[str, Any]]] = {}
        now = service._clock() if callable(getattr(service, '_clock', None)) else time.time()
        field_times = detail['field_times'] if isinstance(detail.get('field_times'), dict) else {}
        callsign_observed = field_times.get('callsign')
        fresh_callsign = (isinstance(callsign_observed, (int, float))
                          and not isinstance(callsign_observed, bool)
                          and math.isfinite(callsign_observed)
                          and now - 600 <= callsign_observed <= now + 30)
        live_aircraft = detail.get('seen', 999) <= 60

        def fresh_row(kind, raw_row):
            row = self._safe_api_row(kind, raw_row)
            stamp = row.get('timestamp')
            max_age = 900 if kind == 'positions' else 7200
            if stamp is not None and (now - stamp > max_age or stamp > now + 30):
                return None
            return row

        def address(raw_row):
            value = raw_row.get('icao') or ''
            return str(value).strip().upper()

        for kind in ('positions', 'flights'):
            provider_results = service.provider_results(kind)
            if not provider_results:
                latest = service.snapshot().get(kind, {})
                if latest.get('provider'):
                    provider_results = ((latest['provider'], latest),)
            for provider, result in provider_results:
                received_at = result.get('received_at')
                rows = result.get('rows')
                if (provider not in self._API_PROVIDER_TITLES
                        or not isinstance(received_at, (int, float)) or isinstance(received_at, bool)
                        or not math.isfinite(received_at) or not now - 900 <= received_at <= now + 30
                        or not isinstance(rows, list)):
                    continue
                if kind == 'positions':
                    selected = []
                    if not live_aircraft:
                        continue
                    for raw_row in rows:
                        if not isinstance(raw_row, dict):
                            continue
                        row_address = address(raw_row)
                        if row_address and row_address != icao:
                            continue
                        row = fresh_row(kind, raw_row)
                        if row is None:
                            continue
                        row_registration = str(row.get('registration') or '').strip().upper()
                        if registration_conflict and row_registration:
                            continue
                        if (known_registration and row_registration
                                and row_registration != known_registration):
                            continue
                        if not row_address:
                            if (not callsign or not fresh_callsign or callsign_observed is None or not known_registration
                                    or received_at < callsign_observed - 30
                                    or str(row.get('callsign') or '').strip().upper() != callsign
                                    or str(row.get('registration') or '').strip().upper() != known_registration):
                                continue
                        selected.append(row)
                    direct_address_rows = [row for row in selected
                                           if address(row) == icao]
                    if len(direct_address_rows) == 1:
                        selected = direct_address_rows
                    elif direct_address_rows:
                        selected = []
                    elif len(selected) != 1:
                        selected = []
                else:
                    requested_ident = result.get('ident')
                    requested_ident = requested_ident.strip().upper() if isinstance(requested_ident, str) else ''
                    exact_identity = callsign and requested_ident == callsign
                    exact_tail = known_registration and requested_ident == known_registration
                    selected = []
                    if ((exact_identity or exact_tail) and callsign
                            and live_aircraft and fresh_callsign and callsign_observed is not None
                            and received_at >= callsign_observed - 30):
                        for raw_row in rows:
                            if (not isinstance(raw_row, dict)
                                    or str(raw_row.get('callsign') or '').strip().upper() != callsign):
                                continue
                            row_address = address(raw_row)
                            if row_address and row_address != icao:
                                continue
                            row = fresh_row(kind, raw_row)
                            if row is None:
                                continue
                            row_registration = str(row.get('registration') or '').strip().upper()
                            if registration_conflict and row_registration:
                                continue
                            if (known_registration and row_registration
                                    and row_registration != known_registration):
                                continue
                            if not row_address and (not known_registration
                                                    or row_registration != known_registration):
                                continue
                            selected.append(row)
                    if len(selected) != 1:
                        selected = []
                if selected:
                    matches.setdefault(kind, []).extend(
                        {'provider': provider, 'received_at': received_at, 'row': row} for row in selected)
        return {**empty, **matches}

    @staticmethod
    def _missing_flight_information(lookup, icao, detail, pf_metadata, local):
        callsign = detail.get('callsign')
        if not callsign:
            return {'state': 'unmatched', 'source': 'Airframes',
                    'message': 'The receiver has no current callsign for a flight match.'}
        sources = (detail, local['radio_source'] or {}, pf_metadata or {})
        fields = ('flight_number', 'airline', 'origin', 'destination', 'departure_time', 'arrival_time')
        known = {field for field in fields if any(row.get(field) for row in sources)}
        if any(row.get('route') for row in sources):
            known.update(('origin', 'destination'))
        if len(known) == len(fields):
            return {'state': 'local', 'source': '', 'message': 'The flight details are already available.'}
        observed_at = (detail.get('field_times') or {}).get('callsign')
        tail = (local['radio_source'] or {}).get('registration') or (pf_metadata or {}).get('registration')
        result = dict(lookup.lookup_current_flight(icao, callsign, observed_at=observed_at, tail=tail))
        for field in known:
            result.pop(field, None)
            result.pop(field + '_kind', None)
        if 'airline' in known:
            result.pop('airline_reference', None)
        codes = {field: result[field].upper() for field in ('origin', 'destination') if result.get(field)}
        if codes:
            try:
                catalogue = load_airport_catalog()
            except (OSError, ValueError):
                catalogue = []
            for field, code in codes.items():
                airport = next((row for row in catalogue if code in (row.get('code'), row.get('iata'))), None)
                if airport:
                    name, city = airport['name'], airport.get('city', '')
                    result[field + '_name'] = f'{name}, {city}' if city and city.casefold() not in name.casefold() else name
        return result

    @staticmethod
    def _local_aircraft_information(service, icao, callsign, pf_metadata, airframes):
        airframe = airframes and airframes.get('airframe')
        airframes_registration = (str(airframe.get('tail') or '').strip().upper()
                                  if isinstance(airframe, dict) else '')
        pf_registration = (str(pf_metadata.get('registration') or '').strip().upper()
                           if isinstance(pf_metadata, dict) else '')
        registrations = {value for value in (airframes_registration, pf_registration)
                         if _valid_registration(value)}
        registration_conflict = len(registrations) > 1
        local_registration = next(iter(registrations)) if len(registrations) == 1 else ''
        radio_match = service.sources.matches(
            icao, callsign=callsign, registration=local_registration) if service else None
        radio_registration = (radio_match or {}).get('registration')
        if _valid_registration(radio_registration):
            registrations.add(radio_registration.strip().upper())
            registration_conflict = len(registrations) > 1
        radio_messages = service.sources.messages_for(
            icao, callsign=callsign, registration=local_registration) if service else []
        photo_registration = None
        if not registration_conflict and _valid_registration(airframes_registration):
            photo_registration = airframes_registration
        local = {'radio_source': radio_match, 'messages': radio_messages[:20],
                 'registration_conflict': registration_conflict}
        return local, photo_registration

    def _airframes_query(self, data):
        if set(data) != {'operation', 'params'}:
            return ControlResult(400, {'error': 'Submit an Airframes query name and parameters.'})
        if not isinstance(data.get('operation'), str) or not isinstance(data.get('params'), dict):
            return ControlResult(400, {'error': 'Airframes operation and parameters have invalid formats.'})
        result = self.receiver.airframes_service().query(data['operation'], data['params'])
        return ControlResult(200, result)

    def _post(self, path, data):
        receiver, settings = self.receiver, self.settings
        if path == '/api/api-data':
            return ControlResult(200, receiver.api_data_service().configure(data))
        if path == '/api/airframes':
            return ControlResult(200, receiver.airframes_service().configure(data))
        if path == '/api/marine/alerts':
            return ControlResult(200, receiver.ship_alerts.configure(data))
        if path == '/api/marine/alerts/acknowledge':
            if set(data) != {'through'} or not isinstance(data['through'], str):
                raise ConfigError('Specify the last ship alert to acknowledge.')
            return ControlResult(200, receiver.ship_alerts.acknowledge(data['through']))
        if path in ('/api/marine/settings', '/api/marine/refresh'):
            if settings.value.get('receiver') in ('iq-file', 'practice'):
                return ControlResult(409, {'error': 'Marine services are paused during playback and practice.'})
            service = receiver.airframes_service()
            if path == '/api/marine/settings':
                return ControlResult(200, service.configure_marine(data))
            if not data:
                service.marine.request()
            elif set(data) == {'station_id'} and isinstance(data['station_id'], str):
                service.marine.request(station_id=data['station_id'])
            else:
                raise ConfigError('Request saved marine filters or supply one AISHub station ID.')
            return ControlResult(200, service.marine.settings())
        if path == '/api/airframes/start':
            if data:
                raise ConfigError('Starting Airframes sources takes no settings.')
            return ControlResult(200, receiver.airframes_service().start())
        if path == '/api/airframes/stop':
            if data:
                raise ConfigError('Stopping Airframes sources takes no settings.')
            return ControlResult(200, receiver.airframes_service().stop())
        if path == '/api/flarm':
            allowed = {'enabled', 'device_index', 'device_serial', 'device_key'}
            if set(data) - allowed:
                raise ConfigError('Unknown FLARM setting.')
            service = getattr(receiver, 'flarm', None)
            if service is None:
                raise ConfigError('FLARM reception is unavailable in this runtime.')
            enabled = data.get('enabled')
            if type(enabled) is not bool:
                raise ConfigError('FLARM enabled must be true or false.')
            selected_index = data.get('device_index')
            selected_serial = data.get('device_serial', '')
            selected_key = data.get('device_key', '')
            if enabled:
                if (selected_index is None or not isinstance(selected_serial, str)
                        or not isinstance(selected_key, str)):
                    raise ConfigError('Select a secondary tuner with a stable device identity.')
                try:
                    selected_index = str(int(selected_index))
                except (ValueError, TypeError, OverflowError):
                    raise ConfigError('Choose a valid secondary tuner index.') from None
                inventory = self.flarm_devices()
                matches = [device for device in inventory.get('devices', [])
                           if str(device.get('index')) == selected_index
                           and ((selected_key and device.get('device_key') == selected_key)
                                or (not selected_key and selected_serial
                                    and device.get('serial') == selected_serial))
                           and (not device.get('serial') or device.get('serial', '') == selected_serial)]
                if len(matches) == 1 and not selected_key:
                    # Legacy web clients may submit serial-only inventory rows.
                    # Resolve and persist the real helper device key here.
                    selected_key = matches[0].get('device_key', '')
                current = service.snapshot()
                if (not matches and selected_key == service.preferences.get('device_key')
                        and selected_serial == service.preferences.get('device_serial', '')
                        and str(current.get('device_index')) == selected_index):
                    matches = [{'device_key': selected_key, 'serial': selected_serial,
                                'index': selected_index}]
                if len(matches) != 1:
                    raise ConfigError('The selected tuner is no longer available. Scan again and reselect it.')
                if len([device for device in inventory.get('devices', [])
                        if device.get('device_key') == selected_key]) != 1:
                    raise ConfigError('This tuner does not have a unique stable device identity.')
                primary_index = receiver.primary_device_index()
                primary_serial = ''
                if primary_index is not None and primary_index >= 0:
                    primary_index = str(primary_index)
                if primary_index == selected_index:
                    raise ConfigError('Choose a different USB tuner for FLARM than the main ADS-B receiver.')
                primary_serial = getattr(receiver, '_primary_device_serial', '')
                if primary_serial and primary_serial == selected_serial:
                    raise ConfigError('Choose a different USB tuner for FLARM than the main ADS-B receiver.')
                primary_key = getattr(receiver, '_primary_device_key', '')
                if primary_key and primary_key == selected_key:
                    raise ConfigError('Choose a different USB tuner for FLARM than the main ADS-B receiver.')
            else:
                selected_serial = service.preferences.get('device_serial', '')
                selected_key = service.preferences.get('device_key', '')
                selected_index = None
            configure = getattr(receiver, 'configure_flarm', None)
            if configure:
                result = configure({'enabled': enabled}, device_serial=selected_serial,
                                   device_key=selected_key, device_index=selected_index)
            else:
                result = service.configure(
                    {'enabled': enabled, 'device_serial': service.preferences.get('device_serial', ''),
                     'device_key': service.preferences.get('device_key', '')},
                    primary_device_serial=primary_serial if enabled else '',
                    device_serial=selected_serial, device_key=selected_key,
                    device_index=selected_index)
            return ControlResult(200, result)
        if path == '/api/planefinder':
            allowed = {'enabled', 'receive_metadata', 'interval_seconds', 'share_code'}
            if set(data) - allowed:
                raise ConfigError('Unknown Plane Finder setting.')
            prefs = {k: v for k, v in data.items() if k != 'share_code'}
            needs_location = (prefs.get('enabled') is True and
                              (settings.value['latitude'] is None or settings.value['longitude'] is None))
            if needs_location:
                if not data.get('share_code'):
                    raise ConfigError('Save the receiver latitude and longitude before enabling Plane Finder.')
                prefs['enabled'] = False
            receiver.planefinder.configure(prefs, share_code=data.get('share_code'))
            result = receiver.planefinder_status()
            if needs_location:
                result['save_notice'] = ('Receiver code saved securely. Sharing is off. Save your antenna latitude '
                                         'and longitude in Receiver, then enable Plane Finder sharing.')
            return ControlResult(200, result)
        if path == '/api/planefinder/disconnect':
            if data:
                raise ConfigError('Disconnect takes no settings.')
            receiver.planefinder.disconnect()
            return ControlResult(200, receiver.planefinder_status())
        if path == '/api/planefinder/register':
            if data:
                raise ConfigError('The request uses the saved antenna location.')
            draft = registration_draft(settings.value['latitude'], settings.value['longitude'])
            return ControlResult(200, {'mailto': draft})
        if path == '/api/planefinder/register-code':
            if set(data) != {'email'}:
                raise ConfigError('Enter the Plane Finder account email address.')
            latitude = settings.value.get('latitude')
            longitude = settings.value.get('longitude')
            if latitude is None or longitude is None:
                raise ConfigError('Save the receiver latitude and longitude before requesting a code.')
            service = receiver.planefinder
            service.begin_code_registration()
            try:
                share_code = create_share_code(data['email'], latitude, longitude)
                service.store_issued_share_code(share_code)
            except RegistrationPersistenceError as error:
                return ControlResult(200, {
                    **receiver.planefinder_status(),
                    'registration_warning': str(error),
                    'has_recovery_code': True,
                })
            except RegistrationError as error:
                return ControlResult(502 if error.uncertain else 400, {'error': str(error)})
            finally:
                service.end_code_registration()
            return ControlResult(200, receiver.planefinder_status())
        if path == '/api/planefinder/copy-code':
            if data:
                raise ConfigError('Copy code takes no settings.')
            code = receiver.planefinder.copy_share_code()
            if not code:
                raise ConfigError('No receiver share code is stored.')
            return ControlResult(200, {'share_code': code})
        if path == '/api/alerts/test':
            return ControlResult(200,receiver.activity.test_external())
        if path == '/api/features':
            receiver.activity.save(data['settings'], data.get('secrets'))
            config=receiver.activity.settings.value
            receiver.log.set_limits(config['log_max_mb'],config['log_days'])
            return ControlResult(200, receiver.activity.settings.public())
        if path == '/api/start':
            receiver.start()
        elif path == '/api/stop':
            receiver.stop()
        elif path == '/api/restart':
            check_feeder_input(settings.value)
            receiver.stop()
            receiver.start()
        elif path == '/api/settings':
            config = validate(data['settings'])
            check_feeder_input(config)
            if receiver.thread and receiver.thread.is_alive():
                raise ConfigError('Stop the receiver before changing settings.')
            if receiver.feeder.signup_process and receiver.feeder.signup_process.poll() is None:
                raise ConfigError('Finish or cancel registration first.')
            restart_flarm = _flarm_active(receiver)
            if restart_flarm:
                receiver.stop_flarm()
            try:
                settings.save(config)
                receiver.log.configure(config['logmode'])
                receiver._primary_device_serial = ''
                receiver._primary_device_key = ''
                receiver._primary_device_index = None
                receiver._primary_identity_error = ''
                if receiver.flarm.preferences.get('enabled'):
                    receiver.cache_primary_device_identity()
            finally:
                if restart_flarm and receiver.flarm.preferences.get('enabled'):
                    receiver.start_flarm()
        elif path == '/api/key':
            if receiver.thread and receiver.thread.is_alive():
                raise ConfigError('Stop the receiver before changing its sharing key.')
            settings.save_key(data.get('key', ''))
        elif path == '/api/import':
            config, key, warnings = import_ini(data.get('text', ''), settings.value)
            # Preview never writes settings or the key.
            return ControlResult(200, {'settings': config, 'has_imported_key': bool(key), 'warnings': warnings})
        elif path == '/api/import/apply':
            if receiver.thread and receiver.thread.is_alive():
                raise ConfigError('Stop the receiver before importing settings.')
            config, key, warnings = import_ini(data.get('text', ''), settings.value)
            restart_flarm = _flarm_active(receiver)
            if restart_flarm:
                receiver.stop_flarm()
            try:
                if key:
                    settings.save_key(key)
                settings.save(config)
                receiver.log.configure(config['logmode'])
                receiver._primary_device_serial = ''
                receiver._primary_device_key = ''
                receiver._primary_device_index = None
                receiver._primary_identity_error = ''
                if receiver.flarm.preferences.get('enabled'):
                    receiver.cache_primary_device_identity()
            finally:
                if restart_flarm and receiver.flarm.preferences.get('enabled'):
                    receiver.start_flarm()
            return ControlResult(200, {'ok': True, 'warnings': warnings})
        elif path == '/api/signup/start':
            receiver.feeder.signup_start()
        elif path == '/api/signup/answer':
            receiver.feeder.signup_answer(data.get('answer', ''))
        elif path == '/api/signup/stop':
            receiver.feeder.signup_stop()
        elif path == '/api/shutdown':
            receiver.feeder.signup_stop()
            stop_sources = getattr(receiver, 'stop_radio_sources', None)
            if callable(stop_sources):
                stop_sources()
            receiver.stop()
            close_api_data = getattr(receiver, 'close_api_data', None)
            if close_api_data is not None:
                close_api_data()
            # The adapter schedules its own exit only after backend cleanup.
            self.shutdown()
        else:
            return ControlResult(404, {'error': 'Not found.'})
        return ControlResult(200, {'ok': True})

    def devices(self):
        if self._additional_radios_active():
            return {'devices': [], 'error': 'Stop Airframes radio sources before scanning USB devices; their tuners are in use.',
                    'scan_allowed': False}
        if platform.system() == 'Linux':
            if self.receiver.thread and self.receiver.thread.is_alive():
                return {'devices': [], 'error': 'Stop the receiver before scanning USB devices; the tuner can be opened by one program at a time.'}
            utility = self.receiver.bundle/'tools/rtl_test'
            if not utility.is_file():
                return {'devices': [], 'error': 'The bundled RTL-SDR device scanner is missing.'}
            env = dict(os.environ)
            private_lib = self.receiver.bundle/'lib'
            if private_lib.is_dir():
                env['LD_LIBRARY_PATH'] = str(private_lib) + (':' + env['LD_LIBRARY_PATH'] if env.get('LD_LIBRARY_PATH') else '')
            devices = []
            last_error = ''
            for index in range(8):
                try:
                    result = subprocess.run([str(utility), '-t', '-d', str(index)], capture_output=True,
                                             timeout=1.5, env=env, creationflags=HIDDEN)
                    return_code = result.returncode
                    output = (result.stdout + result.stderr).decode('utf-8', errors='replace')
                except subprocess.TimeoutExpired as error:
                    return_code = None
                    stdout = error.stdout or b''; stderr = error.stderr or b''
                    output = (stdout + stderr).decode('utf-8', errors='replace')
                except OSError:
                    return {'devices': [], 'error': 'Could not start the bundled RTL-SDR device scanner.'}
                last_error = output[-500:]
                match = re.search(rf'Using device\s+{index}:\s*([^\r\n]+)', output, re.I)
                # rtl_test prints the selected index before rtlsdr_open(). The
                # gain-table line only occurs after a successful device open;
                # timeouts before that point are inconclusive, not detection.
                opened = 'Supported gain values (' in output
                if match and opened:
                    name = match.group(1).strip()
                    devices.append({'FriendlyName': f'Index {index}: {name}', 'Status': 'Available',
                                    'InstanceId': 'RTL-SDR ' + name, 'index': str(index)})
                    continue
                lower = output.lower()
                if any(marker in lower for marker in ('failed to open rtlsdr device', 'usb_claim_interface',
                                                       'usb_open error', 'permission denied', 'access denied')):
                    if not devices:
                        return {'devices': [], 'error': 'Linux found the RTL-SDR USB device but could not open it. Install the bundled udev rule, reconnect the receiver, and scan again.'}
                    break
                if return_code is None and index == 0:
                    return {'devices': [], 'error': 'RTL-SDR detection timed out before confirming that Linux could open the device. Check the USB connection and udev permissions.'}
                if devices:
                    break
                if index == 0:
                    break
            if devices:
                return {'devices': devices, 'error': None}
            if 'claim' in last_error.lower() or 'permission' in last_error.lower() or 'access' in last_error.lower():
                return {'devices': [], 'error': 'Linux could not access the RTL-SDR USB device. Install the bundled udev rule, reconnect the receiver, and scan again.'}
            return {'devices': [], 'error': 'No compatible RTL-SDR device was found. Check the USB connection and udev permissions.'}
        try:
            decoder = decoder_executable(self.receiver.bundle)
        except ConfigError as error:
            return {'devices': [], 'error': str(error)}
        try:
            native = subprocess.run([str(decoder), '--list-devices'], capture_output=True, timeout=8, creationflags=HIDDEN)
            devices = []
            for line in native.stdout.decode('utf-8', errors='replace').splitlines():
                parts = line.split('\t')
                if len(parts) == 4 and parts[0].isdigit():
                    devices.append({'FriendlyName': f'Index {parts[0]}: {parts[1]} {parts[2]}',
                                    'Status': 'Listed by RTL-SDR library', 'InstanceId': 'Serial: '+parts[3],
                                    'index': parts[0]})
            if devices:
                return {'devices': devices, 'error': None}
        except (OSError, subprocess.TimeoutExpired):
            pass
        if platform.system() != 'Windows':
            return {'devices': [], 'error': 'Receiver enumeration failed. Check native libusb and the scoped RTL-SDR udev permissions.'}
        script = "Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match '^USB\\\\VID_(0BDA|0CCD|1D19|1F4D|1B80|15F4)' -or $_.FriendlyName -match 'RTL283|RTL-SDR|R820|DVB-T' } | Select-Object FriendlyName,Status,InstanceId | ConvertTo-Json -Compress"
        try:
            process = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                                     capture_output=True, timeout=12, creationflags=HIDDEN)
            if process.returncode:
                return {'devices': [], 'error': 'Windows device enumeration failed.'}
            value = json.loads(process.stdout.decode('utf-8', errors='replace') or '[]')
            return {'devices': value if isinstance(value, list) else [value], 'error': None}
        except Exception as error:
            return {'devices': [], 'error': str(error)}

    def flarm_devices(self):
        """Non-invasive stable-serial inventory for the secondary tuner UI."""
        if platform.system() != 'Windows':
            return {'devices': [], 'error': 'The secondary FLARM tuner is currently supported on Windows only.',
                    'supported': False, 'scan_allowed': False}
        service = getattr(self.receiver, 'flarm', None)
        if service is None or not service.supported:
            message = getattr(service, 'support_message', '') if service else ''
            return {'devices': [], 'error': message or 'The FLARM capture runtime is unavailable.',
                    'supported': False, 'scan_allowed': False}
        if self._additional_radios_active():
            return {'devices': [], 'error': 'Stop Airframes radio sources before scanning USB devices; their tuners are in use.',
                    'supported': True, 'scan_allowed': False}
        flarm_live = _flarm_active(self.receiver)
        primary_index = -1
        if self.settings.value.get('receiver') == 'usb':
            if not (self.receiver.thread and self.receiver.thread.is_alive()) and not flarm_live:
                self.receiver.cache_primary_device_identity(force=True)
            primary_index = self.receiver.primary_device_index()
            if primary_index is None:
                return {'devices': [], 'error': 'The saved primary tuner name has not resolved to a unique RTL-SDR index yet.',
                        'supported': True, 'scan_allowed': False}
        helper = self.receiver.bundle/'decoder'/'flarm-iq.exe'
        if not helper.is_file():
            return {'devices': [], 'error': 'The FLARM tuner inventory helper is missing.',
                    'supported': True, 'scan_allowed': True}
        skip_indexes: tuple[int, ...] = ()
        if flarm_live:
            current_index = service.snapshot().get('device_index')
            if current_index is not None:
                skip_indexes = (current_index,)
        devices = list_flarm_devices(helper, primary_index, skip_indexes=skip_indexes)
        if flarm_live and service.preferences.get('device_key'):
            current = service.snapshot()
            current_index = current.get('device_index')
            current_key = service.preferences.get('device_key', '')
            if (current_index is not None and not any(
                    str(device.get('index')) == str(current_index) for device in devices)):
                devices.append({
                    'index': str(current_index), 'serial': service.preferences.get('device_serial', ''),
                    'device_key': current_key,
                    'FriendlyName': 'Saved secondary FLARM tuner (currently selected)',
                    'Status': current.get('state', 'waiting'),
                    'InstanceId': 'Serial: '+service.preferences.get('device_serial', '')
                    if service.preferences.get('device_serial') else '',
                })
        return {'devices': devices,
                'error': None if devices else 'No second RTL-SDR with a unique stable device identity was found, or the inventory helper could not enumerate it.',
                'supported': True, 'scan_allowed': True}

    def _additional_radios_active(self):
        service = getattr(self.receiver, '_airframes_service', None)
        if service is None:
            return False
        try:
            reserved = getattr(service.sources, 'reserved_device_aliases', None)
            aliases = reserved() if callable(reserved) else service.sources.claimed_devices()
            return bool(service.sources.running or aliases)
        except Exception:
            # If source state cannot be inspected, do not probe USB devices.
            return True

    def diagnostics(self):
        data = io.BytesIO()
        # Never export keys, registration transcripts, station coordinates or logs.
        config = dict(self.settings.value)
        config.pop('original', None)
        for key in ('latitude', 'longitude', 'altitude_ft', 'host', 'iq_file', 'serial_port', 'device'):
            config[key] = '[redacted]'
        status = self.receiver.snapshot()
        status.pop('aircraft', None)
        status.pop('activity', None)
        status.pop('ship_alerts', None)
        status.pop('planefinder', None)  # Contains the antenna coordinates shown in local settings.
        status.pop('flarm', None)  # Contains precise tracks and tuner identity.
        status['feeder']['monitor'] = '[excluded: may contain station location]'
        with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('status.json', json.dumps(status, indent=2))
            archive.writestr('settings-redacted.json', json.dumps(config, indent=2))
            archive.writestr('system.json', json.dumps({'system': platform.system(), 'version': platform.version(),
                                                       'architecture': platform.machine()}, indent=2))
            archive.writestr('README.txt', 'This diagnostic archive omits sharing keys, receiver location and registration answers. Logs are viewable locally but excluded because they may contain locations or identifiers.\n')
        return data.getvalue()
