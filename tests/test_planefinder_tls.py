"""Loopback TLS checks for the real Plane Finder urllib transport."""
from __future__ import annotations

import gzip
import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urljoin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from frw import planefinder_registration as registration, planefinder_transport as transport_module
from frw.planefinder_transport import PlaneFinderTransport


def _openssl():
    candidates = [shutil.which('openssl')]
    if os.name == 'nt':
        candidates.extend((
            r'C:\Program Files\Git\usr\bin\openssl.exe',
            r'C:\Program Files\OpenSSL-Win64\bin\openssl.exe',
        ))
    return next((item for item in candidates if item and Path(item).is_file()), None)


def _create_certificate(openssl: str, directory: Path, name: str, common_name: str):
    key = directory / f'{name}.key'
    certificate = directory / f'{name}.crt'
    config = directory / f'{name}.cnf'
    config.write_text(
        '[req]\n'
        'distinguished_name = subject\n'
        'x509_extensions = extensions\n'
        'prompt = no\n'
        '[subject]\n'
        f'CN = {common_name}\n'
        '[extensions]\n'
        'subjectAltName = @names\n'
        'basicConstraints = critical,CA:TRUE\n'
        'keyUsage = critical,keyCertSign,digitalSignature,keyEncipherment\n'
        '[names]\n'
        f'DNS.1 = {common_name}\n',
        encoding='ascii',
    )
    subprocess.run(
        [openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
         '-keyout', str(key), '-out', str(certificate), '-config', str(config)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return certificate, key


class _Handler(http.server.BaseHTTPRequestHandler):
    requests = []
    redirect = False

    def log_message(self, *args):
        pass

    def do_GET(self):
        type(self).requests.append(self.path)
        self.send_error(405)

    def do_POST(self):
        type(self).requests.append(self.path)
        if type(self).redirect:
            self.send_response(302)
            self.send_header('Location', '/redirect-target')
            self.end_headers()
            return
        encoded = self.rfile.read(int(self.headers.get('Content-Length', '0')))
        if self.path == '/ng-client/auth.php':
            self.server.received = parse_qs(encoded.decode('ascii'))
            self.server.user_agent = self.headers['User-Agent']
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"success":true,"payload":{"sharecode":"LOCAL-TLS-CODE"}}')
            return
        body = json.loads(gzip.decompress(encoded).decode('utf-8'))
        self.server.received = body
        response = json.dumps({
            'success': True,
            'payload': {'aircraft_metadata': {
                '40621D': ['VH-OQA', 'QF1', 'SYD-MEL', 'A388'],
            }},
        }).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(response)))
        self.end_headers()
        self.wfile.write(response)


@unittest.skipUnless(_openssl(), 'OpenSSL is required to create temporary test certificates')
class PlaneFinderDefaultTlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.directory = Path(cls.temp.name)
        cls.valid_certificate, cls.valid_key = _create_certificate(
            _openssl(), cls.directory, 'valid', 'localhost')
        cls.invalid_certificate, cls.invalid_key = _create_certificate(
            _openssl(), cls.directory, 'invalid', 'localhost')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        _Handler.requests = []
        _Handler.redirect = False
        self.server = http.server.HTTPServer(('127.0.0.1', 0), _Handler)
        self.server.received = None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        if hasattr(self, 'thread'):
            self.thread.join(timeout=2)

    def _serve(self, certificate, key):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(certificate), str(key))
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return f'https://localhost:{self.server.server_port}/ng-client/share.php'

    def _submit(self, endpoint):
        now = time.time()
        with patch.object(transport_module, 'ENDPOINT', endpoint):
            return PlaneFinderTransport('LOCAL-TEST-CODE').submit_observations(
                [{
                    'icao': '40621D', 'timestamp': now, 'callsign': 'QFA1',
                    'field_ages': {'callsign': 0},
                }],
                receiver_location=(-34.9, 138.6), receiver_format='beast-tcp',
            )

    def test_default_opener_posts_compressed_body_and_reads_metadata_over_trusted_tls(self):
        endpoint = self._serve(self.valid_certificate, self.valid_key)
        trusted = ssl.create_default_context(cafile=str(self.valid_certificate))
        with patch.object(transport_module.ssl, 'create_default_context', return_value=trusted):
            result = self._submit(endpoint)

        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.metadata[0]['reg'], 'VH-OQA')
        self.assertEqual(self.server.received['aircraft_list']['40621D']['callsign'], 'QFA1')
        self.assertEqual(self.server.received['metadata']['sharecode'], 'LOCAL-TEST-CODE')
        self.assertEqual(_Handler.requests, ['/ng-client/share.php'])

    def test_default_opener_rejects_untrusted_certificate_before_post(self):
        endpoint = self._serve(self.invalid_certificate, self.invalid_key)
        trusted = ssl.create_default_context(cafile=str(self.valid_certificate))
        with patch.object(transport_module.ssl, 'create_default_context', return_value=trusted):
            with self.assertRaises(Exception):
                self._submit(endpoint)

        self.assertEqual(_Handler.requests, [])

    def test_default_opener_does_not_follow_redirect(self):
        _Handler.redirect = True
        endpoint = self._serve(self.valid_certificate, self.valid_key)
        trusted = ssl.create_default_context(cafile=str(self.valid_certificate))
        with patch.object(transport_module.ssl, 'create_default_context', return_value=trusted):
            result = self._submit(endpoint)

        self.assertEqual(result.status_code, 302)
        self.assertFalse(result.accepted)
        self.assertEqual(_Handler.requests, ['/ng-client/share.php'])

    def _register(self, certificate, key):
        url = urljoin(self._serve(certificate, key), 'auth.php')
        with patch.object(registration, 'REGISTRATION_URL', url), patch.dict(
                os.environ, SSL_CERT_FILE=str(self.valid_certificate)):
            return registration.create_share_code('receiver+test@example.invalid', 0, -1.5)

    def test_registration_posts_the_operator_fields_once_using_verified_tls(self):
        self.assertEqual(self._register(self.valid_certificate, self.valid_key), 'LOCAL-TLS-CODE')
        self.assertEqual(_Handler.requests, ['/ng-client/auth.php'])
        form = self.server.received
        self.assertEqual(set(form), {'r', 'email', 'lat', 'lon'})
        self.assertEqual(form['r'], ['register'])
        self.assertEqual(form['email'], ['receiver+test@example.invalid'])
        self.assertEqual((float(form['lat'][0]), float(form['lon'][0])), (0.0, -1.5))
        self.assertIn('FlightRadar24', self.server.user_agent)

    def test_registration_rejects_untrusted_certificate_before_sending(self):
        with self.assertRaises(registration.RegistrationError):
            self._register(self.invalid_certificate, self.invalid_key)
        self.assertEqual(_Handler.requests, [])

    def test_registration_does_not_follow_redirect_to_another_handler(self):
        _Handler.redirect = True
        with self.assertRaises(registration.RegistrationError):
            self._register(self.valid_certificate, self.valid_key)
        self.assertEqual(_Handler.requests, ['/ng-client/auth.php'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
