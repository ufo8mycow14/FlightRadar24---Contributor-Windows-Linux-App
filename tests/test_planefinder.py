from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from frw.config import ConfigError
from frw.planefinder import MAX_QUEUE, PlaneFinderService, validate_settings


def _seal(value):
    return b'test-sealed:' + value


def _unseal(value):
    if not value.startswith(b'test-sealed:'):
        raise ValueError('invalid test secret')
    return value[len(b'test-sealed:'):]


class PlaneFinderServiceTests(unittest.TestCase):
    def service(self, directory, transport_factory=None, clock=None):
        return PlaneFinderService(directory, transport_factory=transport_factory,
                                  clock=clock or time.time, secret_protect=_seal,
                                  secret_unprotect=_unseal)

    def enabled(self, service, **settings):
        service.configure({'enabled': True, **settings}, share_code='ABCDEF123456')

    def test_defaults_are_inert_and_disconnected(self):
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory)
            self.assertEqual(service.preferences(), {
                'enabled': False, 'receive_metadata': True, 'interval_seconds': 15,
                'has_share_code': False,
            })
            self.assertEqual(service.status()['state'], 'disabled')
            self.assertFalse(list(Path(directory).glob('planefinder-*')))

    def test_settings_validation_and_metadata_alias(self):
        self.assertEqual(validate_settings({'use_metadata': False})['receive_metadata'], False)
        for bad in ({'enabled': 1}, {'receive_metadata': 'yes'}, {'interval_seconds': 4},
                    {'unknown': True}, {'receive_metadata': True, 'use_metadata': False}):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                validate_settings(bad)

    def test_live_receiver_requires_real_location_and_code(self):
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory)
            self.enabled(service)
            self.assertFalse(service.receiver_started((None, None), 'avr-tcp'))
            self.assertEqual(service.status()['state'], 'needs_location')
            self.assertTrue(service.receiver_started((0, 0), 'avr-tcp'))
            self.assertFalse(service.receiver_started((-91, 20), 'avr-tcp'))
            self.assertFalse(service.receiver_started((-34.9, 138.6), 'iq-file'))
            self.assertTrue(service.receiver_started((-34.9, 138.6), 'avr-tcp'))
            service.receiver_stopped()
            service.receiver_stopped()
            self.assertEqual(service.status()['state'], 'paused')

    def test_local_sources_only_and_explicit_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory)
            self.enabled(service)
            service.receiver_started((-34.9, 138.6), 'beast-tcp')
            now = time.time()
            row = {'icao': '40621d', 'callsign': 'QFA1', 'latitude': -34.9, 'longitude': 138.6}
            for blocked in ('fr24-api', 'planefinder', 'playback', 'practice', 'synthetic', 'iq-file', 'sbs-tcp'):
                self.assertFalse(service.submit_observation(row, source=blocked, timestamp=now))
            self.assertFalse(service.submit_observation(row, source='beast-tcp', timestamp=None))
            self.assertFalse(service.submit_observation(row, source='beast-tcp', timestamp=None))
            self.assertTrue(service.submit_observation(row, source='beast-tcp', timestamp=now))
            self.assertEqual(service._queue.popitem()[1], {
                'icao': '40621D', 'timestamp': now, 'callsign': 'QFA1',
                'latitude': -34.9, 'longitude': 138.6,
            })
            service.stop()

    def test_rebroadcast_address_and_carried_over_measurements_are_excluded(self):
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory)
            self.enabled(service)
            service.receiver_started((1, 2), 'beast-tcp')
            now = time.time()
            row = {'icao': '40621D', 'df': 18, 'latitude': 12, 'longitude': 34,
                   'field_sources': {'latitude': 'Extended squitter (DF18) TC9',
                                     'longitude': 'Extended squitter (DF18) TC9'}}
            self.assertFalse(service.submit_observation(row, source='beast-tcp', timestamp=now))
            row.update(df=17, callsign='TEST')
            self.assertTrue(service.submit_observation(row, source='beast-tcp', timestamp=now))
            queued = service._queue['40621D']
            self.assertNotIn('latitude', queued)
            self.assertNotIn('longitude', queued)
            self.assertEqual(queued['callsign'], 'TEST')
            service.stop()

    def test_settings_persist_separate_encrypted_code_without_location(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self.service(directory)
            self.enabled(first, receive_metadata=False, interval_seconds=30)
            import os
            suffix = '.dpapi' if os.name == 'nt' else ''
            stored = Path(directory, 'planefinder-sharecode' + suffix).read_bytes()
            settings = Path(directory, 'planefinder-settings.json').read_text()
            self.assertNotEqual(stored, b'ABCDEF123456')
            self.assertNotIn('ABCDEF123456', settings)
            self.assertNotIn('latitude', settings)
            self.assertNotIn('longitude', settings)
            second = self.service(directory)
            self.assertTrue(second.preferences()['has_share_code'])
            self.assertFalse(second.preferences()['receive_metadata'])
            self.assertEqual(second.preferences()['interval_seconds'], 30)

    def test_unreadable_code_is_reported_and_can_be_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            self.service(directory)._code_path.write_bytes(b'unreadable')
            service = self.service(directory)
            self.assertTrue(service.snapshot()['code_unreadable'])
            self.assertFalse(service.preferences()['has_share_code'])
            service.configure({}, share_code='replacement')
            self.assertFalse(service.snapshot()['code_unreadable'])
            restarted = self.service(directory)
            self.assertEqual(restarted.copy_share_code(), 'replacement')
            self.assertFalse(restarted.preferences()['enabled'])

    def test_settings_write_failure_restores_the_previous_code(self):
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory)
            service.configure({}, share_code='original')
            write_private = service._write_private

            def write(path, payload):
                if path == service._settings_path:
                    raise PermissionError('Settings unavailable')
                write_private(path, payload)

            with patch.object(service, '_write_private', side_effect=write):
                with self.assertRaises(PermissionError):
                    service.configure({'enabled': True}, share_code='replacement')
            restarted = self.service(directory)
            self.assertEqual(restarted.copy_share_code(), 'original')
            self.assertFalse(restarted.preferences()['enabled'])

    def test_metadata_is_bounded_attributed_encounter_scoped_and_expiring(self):
        now = [1_800_000_000.0]
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, clock=lambda: now[0])
            self.enabled(service)
            sent = [{'icao': '40621D', 'callsign': 'QFA1', 'timestamp': 100}]
            count = service._accept_metadata([
                {'decimal_adshex': 0x40621D, 'reg': 'VH-OQA', 'type': 'A388',
                 'flight_number': 'QF1', 'route': 'SYD-MEL'},
                {'decimal_adshex': 0x123456, 'reg': 'SHOULD-DROP'},
                {'decimal_adshex': True, 'reg': 'INVALID'},
            ], sent)
            self.assertEqual(count, 1)
            record = service.metadata_for('40621d', callsign='QFA1')
            self.assertEqual(record['registration'], 'VH-OQA')
            self.assertEqual(record['provider'], 'Plane Finder')
            self.assertIsNone(service.metadata_for('40621D', callsign='QFA2'))
            self.assertEqual(service.metadata_for('40621D', callsign='QFA1')['registration'], 'VH-OQA')
            now[0] += 6 * 60 * 60 + 1
            self.assertIsNone(service.metadata_for('40621D'))
            self.assertEqual(service.status()['metadata_count'], 0)

    def test_response_metadata_cannot_inject_unseen_aircraft(self):
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory)
            self.enabled(service)
            accepted = service._accept_metadata(
                [{'decimal_adshex': 0x123456, 'reg': 'UNKNOWN'}],
                [{'icao': '40621D', 'timestamp': 100}],
            )
            self.assertEqual(accepted, 0)
            self.assertIsNone(service.metadata_for('123456'))

    def test_bounded_queue_reports_backpressure_without_unbounded_memory(self):
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory)
            self.enabled(service)
            service.receiver_started((-34.9, 138.6), 'avr-tcp')
            row = {'icao': '40621D'}
            now = time.time()
            for index in range(MAX_QUEUE):
                row = {'icao': f'{index:06X}'}
                self.assertTrue(service.submit_observation(row, source='avr-tcp', timestamp=now))
            self.assertFalse(service.submit_observation({'icao': 'FFFFFF'}, source='avr-tcp', timestamp=now))
            self.assertEqual(service.status()['queued'], MAX_QUEUE)
            self.assertEqual(service.status()['state'], 'backpressure')
            service.stop()

    def test_queue_keeps_latest_observation_per_aircraft_and_accepts_repeated_start(self):
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory)
            self.enabled(service)
            location = (-34.9, 138.6)
            self.assertTrue(service.receiver_started(location, 'avr-tcp'))
            first_generation = service._generation
            self.assertTrue(service.receiver_started(location, 'avr-tcp'))
            self.assertEqual(service._generation, first_generation)
            now = time.time()
            self.assertTrue(service.submit_observation({'icao': '40621D', 'callsign': 'OLD'}, source='avr-tcp', timestamp=now - 1))
            self.assertTrue(service.submit_observation({'icao': 'ABCDEF', 'callsign': 'OTHER'}, source='avr-tcp', timestamp=now))
            self.assertTrue(service.submit_observation({'icao': '40621D', 'callsign': 'NEW'}, source='avr-tcp', timestamp=now))
            rows = list(service._queue.values())
            self.assertEqual([row['icao'] for row in rows], ['ABCDEF', '40621D'])
            self.assertEqual(rows[1]['callsign'], 'NEW')
            service.stop()

    def test_credentials_rejection_is_visible_and_not_retried_quickly(self):
        called = threading.Event()

        class RejectedTransport:
            def __init__(self, code):
                pass

            def submit_observations(self, *args, **kwargs):
                called.set()
                return types.SimpleNamespace(accepted=False, status_code=401, sent_count=0)

        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, transport_factory=RejectedTransport)
            self.enabled(service)
            service.receiver_started((-34.9, 138.6), 'avr-tcp')
            service.submit_observation({'icao': '40621D'}, source='avr-tcp', timestamp=time.time())
            self.assertTrue(called.wait(2))
            deadline = time.monotonic() + 2
            while service.status()['state'] != 'rejected' and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(service.status()['state'], 'rejected')
            self.assertEqual(service.status()['error_cause'], 'credentials_rejected')
            self.assertGreater(service._next_retry, time.monotonic() + 3000)
            service.stop()

    def test_upload_rejection_retries_fresh_data_with_the_same_saved_code(self):
        for status in (408, 400, 200):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                responses = iter([
                    types.SimpleNamespace(accepted=False, status_code=status, sent_count=0,
                                          retry_after=90),
                    types.SimpleNamespace(accepted=True, status_code=200, sent_count=1),
                ])
                batches = []

                class Transport:
                    def submit_observations(self, batch, **context):
                        batches.append([row['icao'] for row in batch])
                        return next(responses)

                service = self.service(directory, transport_factory=lambda code: Transport())
                self.addCleanup(service.stop)
                self.enabled(service)
                service.receiver_started((-34.9, 138.6), 'avr-tcp')
                service.submit_observation({'icao': '40621D'}, source='avr-tcp', timestamp=time.time())
                deadline = time.monotonic() + 2
                while not service.status()['error_cause'] and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertEqual(service.status()['state'], 'retrying')
                self.assertEqual(service.status()['sent'], 0)
                self.assertGreater(service._next_retry, time.monotonic() + 85)
                with service._lock:
                    service._next_retry = 0
                self.assertTrue(service.submit_observation({'icao': '40621E'}, source='avr-tcp',
                                                           timestamp=time.time()))
                deadline = time.monotonic() + 2
                while not service.status()['sent'] and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertEqual(service.status()['sent'], 1)
                self.assertEqual(batches, [['40621D'], ['40621E']])
                service.stop()

    def test_credentials_rejection_blocks_submission_until_explicit_settings_save(self):
        class RejectedTransport:
            def __init__(self, code):
                pass

            def submit_observations(self, *args, **kwargs):
                return types.SimpleNamespace(accepted=False, status_code=403, sent_count=0)

        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, transport_factory=RejectedTransport)
            self.enabled(service)
            service.receiver_started((-34.9, 138.6), 'avr-tcp')
            service.submit_observation({'icao': '40621D'}, source='avr-tcp', timestamp=time.time())
            deadline = time.monotonic() + 2
            while service.status()['state'] != 'rejected' and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(service.submit_observation({'icao': '40621D'}, source='avr-tcp', timestamp=time.time()))
            service.receiver_stopped()
            self.assertEqual(service.status()['state'], 'rejected')
            service.configure({'enabled': True})
            self.assertNotEqual(service.status()['state'], 'rejected')
            service.disconnect()

    def test_denial_after_success_checks_station_once_before_resuming_with_fresh_data(self):
        def wait_until(predicate):
            deadline = time.monotonic() + 2
            while not predicate() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(predicate())

        for confirmed, final_http in ((True, 200), (True, 403), (False, None)):
            with self.subTest(confirmed=confirmed, final_http=final_http), tempfile.TemporaryDirectory() as directory:
                batches, checks = [], []
                replies = iter((200, 403, final_http))
                class Transport:
                    def submit_observations(self, batch, **context):
                        batches.append([row['icao'] for row in batch])
                        status = next(replies)
                        return types.SimpleNamespace(status_code=status, accepted=status == 200,
                                                     sent_count=int(status == 200), retry_after=600 if status == 403 else None)

                    def confirm_station(self, location):
                        checks.append(location)
                        return confirmed

                service = self.service(directory, transport_factory=lambda code: Transport())
                try:
                    self.enabled(service)
                    service.receiver_started((-34.9, 138.6), 'avr-tcp')
                    def send(icao):
                        service.submit_observation({'icao': icao}, source='avr-tcp', timestamp=time.time())
                    send('406210')
                    wait_until(lambda: service.status()['sent'] == 1)
                    with service._lock:
                        service._next_retry = 0
                    send('406211')
                    wait_until(lambda: service.status()['error_cause'] == 'checking_station')
                    self.assertIn('HTTP 403', service.status()['message'])
                    self.assertGreater(service._next_retry, time.monotonic() + 590)
                    self.assertEqual(checks, [])
                    send('406212')
                    with service._lock:
                        service._next_retry = 0
                    service._wake.set()
                    wait_until(lambda: service.status()['state'] == ('connecting' if confirmed else 'rejected'))
                    self.assertEqual(checks, [(-34.9, 138.6)])
                    self.assertEqual(batches, [['406210'], ['406211']])
                    if confirmed:
                        send('406213')
                        wait_until(lambda: service.status()['state'] == ('connected' if final_http == 200 else 'rejected'))
                        self.assertEqual(batches[-1], ['406213'])
                        self.assertEqual(len(checks), 1)
                    if final_http != 200:
                        self.assertFalse(service.submit_observation({'icao':'406214'}, source='avr-tcp', timestamp=time.time()))
                finally:
                    service.stop()

    def test_fake_secret_store_is_supported_and_decrypted_only_at_initial_load(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self.service(directory)
            self.enabled(first)
            reads = []
            second = PlaneFinderService(directory, secret_protect=_seal,
                                        secret_unprotect=lambda payload: (reads.append(1), _unseal(payload))[1])
            self.assertEqual(len(reads), 1)
            for _ in range(5):
                second.snapshot()
            self.assertEqual(len(reads), 1)
            self.assertTrue(second.preferences()['has_share_code'])
            self.assertEqual(len(reads), 1)

    def test_reconfiguration_discards_inflight_metadata_response(self):
        entered, release = threading.Event(), threading.Event()

        class BlockingTransport:
            def __init__(self, code):
                pass

            def submit_observations(self, observations, **kwargs):
                entered.set()
                release.wait(2)
                return types.SimpleNamespace(metadata=[{'icao': '40621D', 'reg': 'STALE'}], sent_count=1)

        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, transport_factory=BlockingTransport)
            self.enabled(service)
            service.receiver_started((-34.9, 138.6), 'avr-tcp')
            service.submit_observation({'icao': '40621D', 'callsign': 'QFA1'}, source='avr-tcp', timestamp=time.time())
            self.assertTrue(entered.wait(2))
            service.configure({'receive_metadata': False})
            release.set()
            time.sleep(.05)
            self.assertIsNone(service.metadata_for('40621D'))
            self.assertEqual(service.status()['sent'], 0)
            service.stop()

    def test_provider_retry_delay_never_shortens_local_interval_or_provider_hint(self):
        self.assertEqual(PlaneFinderService._retry_delay(2, 15, 15), 15)
        self.assertEqual(PlaneFinderService._retry_delay(120, 15, 15), 120)
        self.assertEqual(PlaneFinderService._retry_delay(None, 5, 30), 30)
        self.assertEqual(PlaneFinderService._retry_delay(10000, 15, 15), 10000)

    def test_no_wire_request_returns_to_waiting_without_success_credit(self):
        called = threading.Event()

        class NoRequestTransport:
            def __init__(self, code):
                pass

            def submit_observations(self, *args, **kwargs):
                called.set()
                return types.SimpleNamespace(status_code=0, sent_count=0,
                                             metadata=[{'icao': '40621D', 'reg': 'MUST-NOT-ACCEPT'}])

        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, transport_factory=NoRequestTransport)
            self.enabled(service)
            service.receiver_started((-34.9, 138.6), 'avr-tcp')
            service.submit_observation({'icao': '40621D', 'callsign': 'QFA1'}, source='avr-tcp', timestamp=time.time())
            self.assertTrue(called.wait(2))
            deadline = time.monotonic() + 2
            while service.status()['state'] != 'waiting' and time.monotonic() < deadline:
                time.sleep(.01)
            status = service.status()
            self.assertEqual(status['state'], 'waiting')
            self.assertEqual(status['sent'], 0)
            self.assertIsNone(status['last_sent_at'])
            self.assertIsNone(status['last_metadata_at'])
            self.assertIsNone(service.metadata_for('40621D'))
            self.assertEqual(status['queued'], 0)
            service.stop()

    def test_share_code_only_empty_string_clears_and_disconnect_resets_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory)
            self.enabled(service)
            for invalid in (False, 0, []):
                with self.subTest(invalid=invalid), self.assertRaises(ConfigError):
                    service.configure({'enabled': False}, share_code=invalid)
            service._sent = 7
            service._last_sent_at = time.time()
            service._last_metadata_at = time.time()
            service.disconnect()
            status = service.status()
            self.assertEqual(status['sent'], 0)
            self.assertIsNone(status['last_sent_at'])
            self.assertIsNone(status['last_metadata_at'])

    def test_stop_does_not_wait_for_network_and_disconnect_keeps_receiver_context(self):
        entered, release = threading.Event(), threading.Event()

        class BlockingTransport:
            def __init__(self, code):
                pass

            def submit_observations(self, observations, **kwargs):
                entered.set()
                release.wait(2)
                return types.SimpleNamespace(sent_count=len(observations))

        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, transport_factory=BlockingTransport)
            self.enabled(service)
            service.receiver_started((-34.9, 138.6), 'avr-tcp')
            service.submit_observation({'icao': '40621D'}, source='avr-tcp', timestamp=time.time())
            self.assertTrue(entered.wait(2))
            before = time.monotonic()
            service.stop()
            self.assertLess(time.monotonic() - before, .2)
            release.set()
            time.sleep(.05)
            self.assertEqual(service.status()['sent'], 0)
            self.assertTrue(service._receiver_active)
            service.disconnect()
            self.assertTrue(service._receiver_active)

    def test_transport_worker_sends_only_observations_and_stops_cleanly(self):
        called = threading.Event()
        captured = []

        class FakeTransport:
            def __init__(self, code):
                captured.append(('code', code))

            def submit_observations(self, observations, *, receiver_location, receiver_format):
                captured.append((observations, receiver_location, receiver_format))
                called.set()
                return types.SimpleNamespace(metadata=[{
                    'decimal_adshex': 0x40621D, 'reg': 'VH-OQA', 'flight_number': 'QF1',
                    'route': 'SYD-MEL', 'type': 'A388',
                }], sent_count=len(observations))

        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, transport_factory=FakeTransport)
            self.enabled(service)
            self.assertTrue(service.receiver_started((-34.9, 138.6), 'avr-tcp'))
            now = time.time()
            self.assertTrue(service.submit_observation(
                {'icao': '40621D', 'callsign': 'QFA1', 'latitude': -34.9, 'longitude': 138.6},
                source='avr-tcp', timestamp=now,
            ))
            self.assertTrue(called.wait(2))
            deadline = time.monotonic() + 2
            while service.status()['sent'] != 1 and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(captured[0], ('code', 'ABCDEF123456'))
            self.assertEqual(captured[1][1:], ((-34.9, 138.6), 'avr-tcp'))
            self.assertEqual(service.metadata_for('40621D', callsign='QFA1')['registration'], 'VH-OQA')
            self.assertEqual(service.metadata_for('40621D', callsign='QFA2'), None)
            service.receiver_stopped()
            self.assertEqual(service.status()['state'], 'paused')
            service.disconnect()
            self.assertFalse(service.preferences()['has_share_code'])
            self.assertFalse(service.preferences()['enabled'])

    def test_network_failure_is_redacted_and_retries_with_backoff(self):
        class BrokenTransport:
            def __init__(self, code):
                pass

            def submit_observations(self, *args, **kwargs):
                raise RuntimeError('secret ABCDEF123456 at server')

        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, transport_factory=BrokenTransport)
            self.enabled(service)
            service.receiver_started((-34.9, 138.6), 'avr-tcp')
            service.submit_observation({'icao': '40621D'}, source='avr-tcp', timestamp=time.time())
            deadline = time.monotonic() + 2
            while service.status()['state'] != 'retrying' and time.monotonic() < deadline:
                time.sleep(.01)
            status = service.status()
            self.assertEqual(status['state'], 'retrying')
            self.assertNotIn('ABCDEF123456', status['message'])
            self.assertEqual(status['queued'], 0)
            service.stop()

    def test_disabled_platform_rejects_secret_unless_secure_backend_injected(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch('frw.planefinder.os') as system:
                system.name = 'posix'
                service = PlaneFinderService(directory)
            with self.assertRaises(ConfigError):
                service.configure({'enabled': True}, share_code='ABCDEF123456')
            self.assertFalse(list(Path(directory).glob('planefinder-sharecode*')))


if __name__ == '__main__':
    unittest.main()
