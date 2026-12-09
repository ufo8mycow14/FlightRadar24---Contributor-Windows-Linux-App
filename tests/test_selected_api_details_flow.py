import tempfile
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/applibs'), str(ROOT / 'work/desktoplibs')]

from frw.config import Settings
from frw.control import Controller
from frw.runtime import Receiver


class SelectedAircraftApiFlowTests(unittest.TestCase):
    def test_opening_an_aircraft_preserves_radio_values_and_reuses_exact_provider_record(self):
        with tempfile.TemporaryDirectory() as profile:
            receiver = Receiver(Settings(Path(profile)), Path(profile) / 'runtime')
            try:
                controller = Controller(receiver, lambda: None)
                configured = controller.execute('/api/api-data', 'POST', {'bounds': '-34,-36,137,139', 'providers': {
                    'opensky': {'enabled': True, 'positions': True},
                }})
                self.assertEqual(configured.status, 200, configured.data)
                feed = Mock()
                now = int(time.time())
                feed.fetch.return_value = ([
                    {'icao': 'A00001', 'callsign': 'DEMO1', 'altitude': 11500,
                     'on_ground': False, 'origin_country': 'Australia', 'timestamp': now},
                    {'icao': 'A00002', 'callsign': 'DEMO1', 'origin_country': 'Canada',
                     'timestamp': now},
                ], None)
                receiver.api_data_service()._providers = feed
                refreshed = controller.execute('/api/api-data/refresh', 'POST',
                                               {'kind': 'positions', 'ident': ''})
                self.assertEqual(refreshed.status, 200, refreshed.data)

                # Select a real receiver-store row with a distinct locally observed altitude.
                fields = ['MSG', '3', '', '', 'A00001', '', '', '', '', '',
                          'DEMO1', '11000', '', '', '', '', '', '', '', '', '', '0']
                receiver.aircraft.ingest_sbs(','.join(fields))
                for _ in range(2):
                    selection = controller.execute('/api/aircraft/A00001')
                    self.assertEqual(selection.status, 200, selection.data)
                    self.assertEqual(selection.data['altitude'], 11000)
                    records = selection.data['api_data']['positions']
                    self.assertEqual(len(records), 1)
                    self.assertEqual(records[0]['provider'], 'opensky')
                    self.assertEqual(records[0]['row']['altitude'], 11500)
                    self.assertEqual(records[0]['row']['origin_country'], 'Australia')
                    self.assertIs(records[0]['row']['on_ground'], False)
                self.assertEqual(feed.fetch.call_count, 1)
                self.assertNotIn('api_data', receiver.aircraft.detail('A00001'))
            finally:
                receiver.close_api_data()
                receiver.stop()
                receiver.log.close()

    def test_flightaware_position_without_icao_matches_fresh_unique_callsign_and_local_registration(self):
        with tempfile.TemporaryDirectory() as profile:
            receiver = Receiver(Settings(Path(profile)), Path(profile) / 'runtime')
            try:
                controller = Controller(receiver, lambda: None)
                now = time.time()
                fields = ['MSG', '3', '', '', 'A00001', '', '', '', '', '',
                          'QFA12', '11000', '', '', '', '', '', '', '', '', '', '0']
                receiver.aircraft.ingest_sbs(','.join(fields), now=now)
                real_detail = receiver.aircraft.detail

                def detail_with_local_registration(icao):
                    detail = real_detail(icao)
                    if detail:
                        detail['registration'] = 'VHABC'
                    return detail

                service = receiver.api_data_service()
                service._clock = lambda: now
                service._providers = Mock()
                receiver.airframes_service().configure({'lookup_enabled': False})
                service._by_provider['positions']['flightaware'] = {
                    'kind': 'positions', 'provider': 'flightaware', 'message': 'Request completed.',
                    'received_at': now,
                    'rows': [
                        {'callsign': 'QFA12', 'ident_icao': 'QFA12', 'registration': 'VHABC',
                         'latitude': -35.0, 'longitude': 138.0, 'timestamp': now},
                        {'icao': 'B00002', 'callsign': 'QFA12', 'registration': 'VHABC',
                         'latitude': -34.0, 'longitude': 137.0, 'timestamp': now},
                    ],
                }
                service._by_provider['flights']['flightaware'] = {
                    'kind': 'flights', 'provider': 'flightaware', 'ident': 'QFA12',
                    'message': 'Request completed.', 'received_at': now,
                    'rows': [{'callsign': 'QFA12', 'registration': 'VHABC',
                              'origin': 'ADL', 'destination': 'SYD'}],
                }
                with patch.object(receiver.aircraft, 'detail', side_effect=detail_with_local_registration):
                    selected = controller.execute('/api/aircraft/A00001')
                    self.assertEqual(selected.status, 200, selected.data)
                    positions = selected.data['api_data']['positions']
                    self.assertEqual(len(positions), 1)
                    self.assertEqual(positions[0]['row']['latitude'], -35.0)
                    self.assertNotIn('icao', positions[0]['row'])
                    flights = selected.data['api_data']['flights']
                    self.assertEqual(len(flights), 1)
                    self.assertEqual(flights[0]['row']['destination'], 'SYD')

                    enriched = controller.execute('/api/aircraft/A00001/enrichment', 'POST', {})
                    self.assertEqual(enriched.status, 200, enriched.data)
                    self.assertEqual(len(enriched.data['api_data']['positions']), 1, enriched.data)
                    self.assertEqual(enriched.data['api_data']['positions'][0]['provider'], 'flightaware')

                service._by_provider['positions']['flightaware']['rows'].append({
                    'callsign': 'QFA12', 'registration': 'VHABC',
                    'latitude': -36.0, 'longitude': 139.0, 'timestamp': now,
                })
                with patch.object(receiver.aircraft, 'detail', side_effect=detail_with_local_registration):
                    ambiguous = controller.execute('/api/aircraft/A00001')
                self.assertEqual(ambiguous.data.get('api_data', {}).get('positions', []), [])

                service._by_provider['positions']['flightaware']['rows'] = [{
                    'callsign': 'QFA12', 'registration': 'VHOTHER',
                    'latitude': -35.0, 'longitude': 138.0, 'timestamp': now,
                }]
                with patch.object(receiver.aircraft, 'detail', side_effect=detail_with_local_registration):
                    conflicting_registration = controller.execute('/api/aircraft/A00001')
                self.assertEqual(conflicting_registration.data.get('api_data', {}).get('positions', []), [])

                service._by_provider['positions']['flightaware']['received_at'] = now - 901
                with patch.object(receiver.aircraft, 'detail', side_effect=detail_with_local_registration):
                    stale = controller.execute('/api/aircraft/A00001')
                self.assertEqual(stale.data.get('api_data', {}).get('positions', []), [])

                service._by_provider['positions']['flightaware']['received_at'] = now
                service._by_provider['positions']['flightaware']['rows'] = [{
                    'callsign': 'QFA12', 'registration': 'VHABC',
                    'latitude': -35.0, 'longitude': 138.0, 'timestamp': now - 901,
                }]
                with patch.object(receiver.aircraft, 'detail', side_effect=detail_with_local_registration):
                    stale_position = controller.execute('/api/aircraft/A00001')
                self.assertEqual(stale_position.data.get('api_data', {}).get('positions', []), [])

                def detail_without_registration(icao):
                    return real_detail(icao)

                with patch.object(receiver.aircraft, 'detail', side_effect=detail_without_registration):
                    unverified = controller.execute('/api/aircraft/A00001')
                self.assertEqual(unverified.data.get('api_data', {}).get('positions', []), [])

                service._by_provider['positions']['flightaware']['rows'] = [{
                    'callsign': 'QFA12', 'registration': 'VHABC',
                    'latitude': -35.0, 'longitude': 138.0, 'timestamp': now,
                }]
                with (patch.object(receiver.aircraft, 'detail', side_effect=detail_without_registration),
                      patch.object(receiver.planefinder, 'metadata_for',
                                   return_value={'registration': 'VHABC', 'received_at': now})):
                    address_verified_tail = controller.execute('/api/aircraft/A00001')
                self.assertEqual(len(address_verified_tail.data['api_data']['positions']), 1)

                with (patch.object(receiver.aircraft, 'detail', side_effect=detail_with_local_registration),
                      patch.object(receiver.planefinder, 'metadata_for',
                                   return_value={'registration': 'VHOTHER', 'received_at': now})):
                    provider_conflict = controller.execute('/api/aircraft/A00001')
                self.assertEqual(provider_conflict.data.get('api_data', {}).get('positions', []), [])
                service._providers.fetch.assert_not_called()
            finally:
                receiver.close_api_data()
                receiver.stop()
                receiver.log.close()

    def test_planefinder_named_flight_with_matching_address_and_callsign_needs_no_tail(self):
        with tempfile.TemporaryDirectory() as profile:
            receiver = Receiver(Settings(Path(profile)), Path(profile) / 'runtime')
            try:
                controller = Controller(receiver, lambda: None)
                now = time.time()
                fields = ['MSG', '3', '', '', 'A00001', '', '', '', '', '',
                          'QFA12', '11000', '', '', '', '', '', '', '', '', '', '0']
                receiver.aircraft.ingest_sbs(','.join(fields), now=now)
                service = receiver.api_data_service()
                service._clock = lambda: now
                service._by_provider['flights']['planefinder'] = {
                    'kind': 'flights', 'provider': 'planefinder', 'ident': 'QFA12',
                    'message': 'Request completed.', 'received_at': now,
                    'rows': [{'callsign': 'QFA12', 'icao': 'A00001',
                              'ident_icao': 'QFA12', 'origin': 'YSSY'}],
                }
                selected = controller.execute('/api/aircraft/A00001')
                self.assertEqual(selected.status, 200, selected.data)
                flights = selected.data['api_data']['flights']
                self.assertEqual(len(flights), 1)
                self.assertEqual(flights[0]['row']['origin'], 'YSSY')

                service._by_provider['flights']['planefinder']['rows'][0]['icao'] = 'B00002'
                wrong_address = controller.execute('/api/aircraft/A00001')
                self.assertEqual(wrong_address.data.get('api_data', {}).get('flights', []), [])
            finally:
                receiver.close_api_data()
                receiver.stop()
                receiver.log.close()
