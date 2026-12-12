import json
import os
import threading
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'work' / 'applibs'))

from frw.config import ConfigError
from frw.control import Controller
from frw.planefinder import PlaneFinderService
from frw.planefinder_registration import (
    REGISTRATION_URL,
    RegistrationError,
    check_existing_code,
    create_share_code,
)
from frw.config import protect


class FakeResponse:
    def __init__(self, payload, status):
        self.payload = payload
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        return self.payload[:size]


class FakeOpener:
    def __init__(self, payload):
        self.payload = payload
        self.status = 200
        self.request = None
        self.timeout = None

    def open(self, request, timeout):
        self.request = request
        self.timeout = timeout
        return FakeResponse(self.payload, self.status)


class FakeSettings:
    value = {'latitude': -34.9285, 'longitude': 138.6007}


class FakeReceiver:
    def __init__(self, service):
        self.planefinder = service
        self.settings = FakeSettings()

    def planefinder_status(self):
        return self.planefinder.snapshot()


class PlaneFinderCodeCreationTests(unittest.TestCase):
    def test_check_requires_the_original_code_and_never_registers_a_station(self):
        for code, expected in [('station-123', True), ('another-station', False)]:
            opener = FakeOpener(json.dumps({'success': True, 'payload': {'sharecode': code}}).encode())
            self.assertEqual(check_existing_code('station-123', -34, 138, opener=opener), expected)
            self.assertEqual(parse_qs(opener.request.data.decode()), {
                'r': ['check'], 'sharecode': ['station-123'], 'lat': ['-34.000000'], 'lon': ['138.000000']})
            self.assertEqual(opener.request.full_url, REGISTRATION_URL)
        self.assertFalse(check_existing_code('station-123', -34, 138, opener=FakeOpener(b'{}')))

    def test_registration_posts_observed_form_to_fixed_https_endpoint(self):
        opener = FakeOpener(json.dumps({'success': True, 'payload': {'sharecode': 'station-123'}}).encode())

        code = create_share_code('pilot@example.com', -34.9285, 138.6007, opener=opener)

        self.assertEqual(code, 'station-123')
        self.assertEqual(opener.request.full_url, REGISTRATION_URL)
        self.assertEqual(urlsplit(opener.request.full_url).scheme, 'https')
        self.assertEqual(opener.request.get_method(), 'POST')
        form = parse_qs(opener.request.data.decode())
        self.assertEqual(form, {
            'r': ['register'], 'email': ['pilot@example.com'],
            'lat': ['-34.928500'], 'lon': ['138.600700'],
        })
        self.assertLessEqual(opener.timeout, 12)

    def test_rejects_invalid_email_or_coordinates_before_request(self):
        for email, latitude, longitude in (
            ('bad email', 0, 0), ('pilot@example.com', 91, 0),
            ('pilot@example.com', 0, 181),
        ):
            with self.subTest(email=email, latitude=latitude, longitude=longitude):
                with self.assertRaises(ConfigError):
                    create_share_code(email, latitude, longitude, opener=FakeOpener(b''))

    def test_refusal_and_malformed_reply_are_not_treated_as_success(self):
        refused = FakeOpener(b'{"success":false,"payload":"Missing parameters"}')
        with self.assertRaises(RegistrationError) as context:
            create_share_code('pilot@example.com', 0, 0, opener=refused)
        self.assertFalse(context.exception.uncertain)

        malformed = FakeOpener(b'{')
        with self.assertRaises(RegistrationError) as context:
            create_share_code('pilot@example.com', 0, 0, opener=malformed)
        self.assertTrue(context.exception.uncertain)

        for payload in (b'[]', b'{}', b'{"success":"true","payload":{"sharecode":"bad"}}',
                        b'{"success":true,"payload":"bare-code"}'):
            with self.subTest(payload=payload):
                with self.assertRaises(RegistrationError) as context:
                    create_share_code('pilot@example.com', 0, 0, opener=FakeOpener(payload))
                self.assertTrue(context.exception.uncertain)

        redirected = FakeOpener(b'{"success":false,"payload":"redirect"}')
        redirected.status = 302
        with self.assertRaises(RegistrationError) as context:
            create_share_code('pilot@example.com', 0, 0, opener=redirected)
        self.assertTrue(context.exception.uncertain)

    def test_timeout_is_reported_as_uncertain(self):
        class TimeoutOpener:
            def open(self, request, timeout):
                raise TimeoutError('internal network detail')

        with self.assertRaises(RegistrationError) as context:
            create_share_code('pilot@example.com', 0, 0, opener=TimeoutOpener())
        self.assertTrue(context.exception.uncertain)
        self.assertNotIn('internal network detail', str(context.exception))

    def test_simultaneous_submission_is_rejected_and_later_retry_is_allowed(self):
        with tempfile.TemporaryDirectory() as directory:
            service = PlaneFinderService(directory, secret_protect=lambda value: b'enc:' + value,
                                         secret_unprotect=lambda value: value.removeprefix(b'enc:'))
            controller = Controller(FakeReceiver(service), lambda: None)
            entered = threading.Event()
            release = threading.Event()
            first_results = []

            def uncertain_request(*args):
                entered.set()
                release.wait(5)
                raise RegistrationError('Check the dashboard.', uncertain=True)

            with patch('frw.control.create_share_code', side_effect=uncertain_request) as create:
                thread = threading.Thread(target=lambda: first_results.append(controller.execute(
                    '/api/planefinder/register-code', 'POST', {'email': 'pilot@example.com'})))
                thread.start()
                self.assertTrue(entered.wait(5))
                second = controller.execute('/api/planefinder/register-code', 'POST',
                                            {'email': 'pilot@example.com'})
                self.assertEqual(second.status, 409)
                release.set()
                thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertEqual(first_results[0].status, 502)
                retry = controller.execute('/api/planefinder/register-code', 'POST',
                                           {'email': 'pilot@example.com'})
                self.assertEqual(retry.status, 502)
            self.assertEqual(create.call_count, 2)

    def test_controller_stores_issued_code_without_enabling_sharing_and_supports_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            service = PlaneFinderService(directory, secret_protect=lambda value: b'enc:' + value,
                                         secret_unprotect=lambda value: value.removeprefix(b'enc:'))
            controller = Controller(FakeReceiver(service), lambda: None)
            with patch('frw.control.create_share_code', return_value='station-123') as create:
                result = controller.execute('/api/planefinder/register-code', 'POST',
                                            {'email': 'pilot@example.com'})
            self.assertEqual(result.status, 200)
            self.assertTrue(result.data['has_share_code'])
            self.assertFalse(result.data['enabled'])
            create.assert_called_once_with('pilot@example.com', -34.9285, 138.6007)
            self.assertEqual(service._code_path.read_bytes(), b'enc:station-123')

            copied = controller.execute('/api/planefinder/copy-code', 'POST', {})
            self.assertEqual(copied.data, {'share_code': 'station-123'})
            status = controller.execute('/api/planefinder', 'GET')
            self.assertNotIn('"share_code":', json.dumps(status.data))

    def test_existing_code_prevents_registration_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            service = PlaneFinderService(directory, secret_protect=lambda value: b'enc:' + value,
                                         secret_unprotect=lambda value: value.removeprefix(b'enc:'))
            service.begin_code_registration()
            service.store_issued_share_code('first-code')
            service.end_code_registration()
            controller = Controller(FakeReceiver(service), lambda: None)
            with patch('frw.control.create_share_code') as create:
                result = controller.execute('/api/planefinder/register-code', 'POST',
                                            {'email': 'pilot@example.com'})
            self.assertEqual(result.status, 400)
            create.assert_not_called()
            self.assertEqual(service._share_code(), 'first-code')

    def test_protected_code_survives_service_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            secret_protect = lambda value: b'enc:' + value
            secret_unprotect = lambda value: value.removeprefix(b'enc:')
            service = PlaneFinderService(directory, secret_protect=secret_protect,
                                         secret_unprotect=secret_unprotect)
            service.begin_code_registration()
            service.store_issued_share_code('station-123')
            service.end_code_registration()

            restarted = PlaneFinderService(directory, secret_protect=secret_protect,
                                          secret_unprotect=secret_unprotect)
            self.assertEqual(restarted._share_code(), 'station-123')

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI is available only on Windows.')
    def test_issued_code_survives_restart_with_windows_dpapi(self):
        with tempfile.TemporaryDirectory() as directory:
            service = PlaneFinderService(directory)
            service.begin_code_registration()
            service.store_issued_share_code('station-123')
            service.end_code_registration()

            restarted = PlaneFinderService(directory)
            self.assertEqual(restarted._share_code(), 'station-123')
            self.assertEqual(protect((service.profile_dir / 'planefinder-sharecode.dpapi').read_bytes(), True),
                             b'station-123')

    def test_concurrent_registration_reservation_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            service = PlaneFinderService(directory, secret_protect=lambda value: b'enc:' + value,
                                         secret_unprotect=lambda value: value.removeprefix(b'enc:'))
            service.begin_code_registration()
            with self.assertRaises(ConfigError):
                service.begin_code_registration()
            service.end_code_registration()

    def test_existing_unreadable_code_file_blocks_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            service = PlaneFinderService(directory, secret_protect=lambda value: b'enc:' + value,
                                         secret_unprotect=lambda value: (_ for _ in ()).throw(ValueError()))
            service._code_path.write_bytes(b'corrupt protected record')
            with self.assertRaises(ConfigError):
                service.begin_code_registration()

    def test_persistence_failure_keeps_a_copyable_memory_recovery_code(self):
        with tempfile.TemporaryDirectory() as directory:
            fail_code_save = True

            def protect_value(value):
                if b'storage check' in value:
                    return b'check'
                if fail_code_save:
                    raise OSError('private storage failure')
                return b'enc:' + value

            service = PlaneFinderService(directory, secret_protect=protect_value,
                                         secret_unprotect=lambda value: value.removeprefix(b'enc:'))
            controller = Controller(FakeReceiver(service), lambda: None)
            with patch('frw.control.create_share_code', return_value='station-123'):
                result = controller.execute('/api/planefinder/register-code', 'POST',
                                            {'email': 'pilot@example.com'})
            self.assertEqual(result.status, 200)
            self.assertFalse(result.data['has_share_code'])
            self.assertTrue(result.data['has_recovery_code'])
            self.assertIn('registration_warning', result.data)
            self.assertEqual(controller.execute('/api/planefinder/copy-code', 'POST', {}).data,
                             {'share_code': 'station-123'})
            with self.assertRaises(ConfigError):
                service.begin_code_registration()

            fail_code_save = False
            saved = controller.execute('/api/planefinder', 'POST',
                                       {'enabled': False, 'share_code': service.copy_share_code()})
            self.assertEqual(saved.status, 200)
            self.assertTrue(saved.data['has_share_code'])
            self.assertFalse(saved.data['has_recovery_code'])

    def test_registration_persists_disabled_state_before_remote_request(self):
        with tempfile.TemporaryDirectory() as directory:
            settings_path = Path(directory) / 'planefinder-settings.json'
            settings_path.write_text('{"enabled": true}', encoding='utf-8')
            service = PlaneFinderService(directory, secret_protect=lambda value: b'enc:' + value,
                                         secret_unprotect=lambda value: value.removeprefix(b'enc:'))
            service.begin_code_registration()
            self.assertFalse(service.preferences()['enabled'])
            self.assertFalse(json.loads(settings_path.read_text(encoding='utf-8'))['enabled'])
            service.end_code_registration()


if __name__ == '__main__':
    unittest.main()
