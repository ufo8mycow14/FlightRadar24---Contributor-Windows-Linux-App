"""Local checks for the live, timestamped Beast contributor output."""
from pathlib import Path
import json
import socket
import sys
import threading
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'work/applibs')]

from frw.config import ConfigError, Settings, validate
from frw.runtime import Receiver
from frw.streams import Frame


def _free_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


class ContributorStreamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(Path(self.temp.name))
        self.receiver = Receiver(self.settings, ROOT / 'work/runtime')

    def tearDown(self):
        self.receiver.stop()
        self.receiver.log.close()
        self.temp.cleanup()

    def test_legacy_settings_gain_disabled_contributor_defaults(self):
        legacy = {key: value for key, value in self.settings.value.items()
                  if not key.startswith('contributor_')}
        self.settings.path.write_text(json.dumps(legacy), encoding='utf-8')
        settings = Settings(Path(self.temp.name))
        self.assertFalse(settings.value['contributor_enabled'])
        self.assertEqual(settings.value['contributor_port'], 31005)
        self.assertEqual(settings.value['contributor_bind'], '127.0.0.1')
        self.assertEqual(self.receiver.snapshot()['contributor_stream']['state'], 'off')

    def test_output_port_conflicts_are_rejected(self):
        with self.assertRaisesRegex(ConfigError, 'ports must be different'):
            validate({'contributor_enabled': True, 'contributor_port': 30005, 'beast': True})

    def test_same_input_and_contributor_port_is_checked_at_runtime(self):
        settings = validate({'receiver': 'beast-tcp', 'host': 'localhost', 'input_port': 31005,
                             'contributor_enabled': True, 'contributor_port': 31005})
        self.assertEqual(settings['input_port'], settings['contributor_port'])

    def test_unsupported_input_reports_paused_without_opening_listener(self):
        self.settings.save(validate({'receiver': 'iq-file', 'contributor_enabled': True}))
        self.assertEqual(self.receiver.snapshot()['contributor_stream']['state'], 'paused')
        self.assertIsNone(self.receiver.contributor_stream)

    def test_live_beast_frames_reach_two_clients_and_stop_closes_listener(self):
        with socket.socket() as source:
            source.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            source.bind(('127.0.0.1', 0))
            source.listen(1)
            source_port = source.getsockname()[1]
            contributor_port = _free_port()
            self.settings.save(validate({'receiver': 'beast-tcp', 'host': '127.0.0.1',
                                         'input_port': source_port, 'contributor_enabled': True,
                                         'contributor_port': contributor_port, 'feed_enabled': True}))
            with patch.object(self.settings, 'key', return_value='0123456789abcdef'), \
                 patch.object(self.receiver.feeder, 'start'):
                self.receiver.start()
            source_connection, _ = source.accept()
            clients = []
            fr24_client = None
            try:
                for _ in range(2):
                    client = socket.create_connection(('127.0.0.1', contributor_port), timeout=2)
                    client.settimeout(2)
                    clients.append(client)
                fr24_client = socket.create_connection(('127.0.0.1', self.receiver.feed_stream.port), timeout=2)
                fr24_client.settimeout(2)
                deadline = time.monotonic() + 2
                while (self.receiver.contributor_stream.client_count != 2
                       or self.receiver.feed_stream.client_count != 1) and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(self.receiver.snapshot()['contributor_stream']['clients'], 2)

                frame = Frame(bytes.fromhex('8D40621D58C382D690C8AC2863A7'),
                              timestamp=0x1A1234561A12, signal=0x1A)
                expected = frame.beast()
                # Split both escaped timestamp and signal markers across TCP reads.
                escaped_marker = expected.index(b'\x1a\x1a')
                source_connection.sendall(expected[:escaped_marker + 1])
                time.sleep(0.02)
                source_connection.sendall(expected[escaped_marker + 1:escaped_marker + 2])
                time.sleep(0.02)
                source_connection.sendall(expected[escaped_marker + 2:-1])
                source_connection.sendall(expected[-1:])
                deadline = time.monotonic() + 2
                while self.receiver.frames < 1 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(self.receiver.frames, 1)
                self.assertEqual([client.recv(len(expected)) for client in clients], [expected, expected])
                self.assertEqual(fr24_client.recv(len(expected)), expected)

                clients[0].sendall(b'\x1a\x01')
                clients[0].close()
                deadline = time.monotonic() + 2
                while self.receiver.contributor_stream.client_count != 1 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(self.receiver.snapshot()['contributor_stream']['clients'], 1)
            finally:
                source_connection.close()
                for client in clients:
                    client.close()
                if fr24_client:
                    fr24_client.close()
        self.receiver.stop()
        self.assertIsNone(self.receiver.contributor_stream)
        self.assertEqual(self.receiver.snapshot()['contributor_stream']['state'], 'stopped')

    def test_occupied_contributor_port_does_not_stop_receiver(self):
        with socket.socket() as source, socket.socket() as occupied:
            port = _free_port()
            source.bind(('127.0.0.2', port))
            source.listen(1)
            occupied.bind(('127.0.0.1', port))
            occupied.listen(1)
            self.settings.save(validate({'receiver':'beast-tcp', 'host':'127.0.0.2',
                                         'input_port':source.getsockname()[1],
                                         'contributor_enabled':True,
                                         'contributor_port':occupied.getsockname()[1]}))
            self.receiver.start()
            source_connection, _ = source.accept()
            try:
                self.assertNotEqual(self.receiver.state, 'stopped')
                status = self.receiver.snapshot()['contributor_stream']
                self.assertEqual(status['state'], 'error')
                self.assertIn('choose a free port', status['message'].lower())
            finally:
                source_connection.close()

    def test_playback_does_not_open_a_listener_while_source_is_running(self):
        recording = Path(self.temp.name) / 'test.uc8'
        recording.write_bytes(b'\0')
        self.settings.save(validate({'receiver':'iq-file', 'iq_file':str(recording),
                                     'contributor_enabled':True,
                                     'contributor_port':_free_port()}))
        running = threading.Event()
        release = threading.Event()

        def play(_config):
            self.receiver.state = 'receiving'
            running.set()
            release.wait(3)
            self.receiver.state = 'playback complete'

        self.receiver._native = play
        with patch('frw.runtime.decoder_executable', return_value=Path('synthetic-decoder')):
            self.receiver.start()
            try:
                self.assertTrue(running.wait(2))
                self.assertIsNone(self.receiver.contributor_stream)
                self.assertEqual(self.receiver.snapshot()['contributor_stream']['state'], 'paused')
            finally:
                release.set()

    def test_runtime_rejects_local_address_feedback_connection(self):
        connection = Mock()
        connection.getsockname.return_value = ('192.168.1.20', 31005)
        connection.getpeername.return_value = ('192.168.1.20', 31005)
        self.receiver.contributor_stream = Mock()
        self.receiver.contributor_stream.socket.getsockname.return_value = ('0.0.0.0', 31005)
        config = {'receiver':'beast-tcp', 'contributor_enabled':True,
                  'input_port':31005, 'contributor_port':31005}
        with self.assertRaisesRegex(ConfigError, 'feedback loop'):
            self.receiver._reject_contributor_self_connection(connection, config)
        connection.close.assert_called_once()

    def test_missing_listener_does_not_reject_same_port_upstream(self):
        connection = Mock()
        connection.getsockname.return_value = ('192.168.1.20', 31005)
        connection.getpeername.return_value = ('192.168.1.20', 31005)
        self.receiver.contributor_stream = None
        config = {'receiver':'beast-tcp', 'contributor_enabled':True,
                  'input_port':31005, 'contributor_port':31005}
        self.receiver._reject_contributor_self_connection(connection, config)
        connection.close.assert_not_called()

    def test_loopback_listener_does_not_reject_an_upstream_on_another_local_address(self):
        connection = Mock()
        connection.getsockname.return_value = ('192.168.1.20', 31005)
        connection.getpeername.return_value = ('192.168.1.20', 31005)
        self.receiver.contributor_stream = Mock()
        self.receiver.contributor_stream.socket.getsockname.return_value = ('127.0.0.1', 31005)
        config = {'receiver':'beast-tcp', 'contributor_enabled':True,
                  'input_port':31005, 'contributor_port':31005}
        self.receiver._reject_contributor_self_connection(connection, config)
        connection.close.assert_not_called()

    def test_avr_tcp_forwards_timestamped_frames_only(self):
        with socket.socket() as source:
            source.bind(('127.0.0.1', 0))
            source.listen(1)
            contributor_port = _free_port()
            self.settings.save(validate({'receiver':'avr-tcp', 'host':'127.0.0.1',
                                         'input_port':source.getsockname()[1],
                                         'contributor_enabled':True,
                                         'contributor_port':contributor_port}))
            self.receiver.start()
            source_connection, _ = source.accept()
            try:
                with socket.create_connection(('127.0.0.1', contributor_port), timeout=2) as client:
                    client.settimeout(2)
                    deadline = time.monotonic() + 2
                    while self.receiver.contributor_stream.client_count != 1 and time.monotonic() < deadline:
                        time.sleep(0.01)
                    timestamped = Frame(bytes.fromhex('8D40621D58C382D690C8AC2863A7'),
                                        timestamp=0x123456789ABC)
                    source_connection.sendall(timestamped.avr() + b'*8D40621D58C382D690C8AC2863A7;')
                    self.assertEqual(client.recv(len(timestamped.beast())), timestamped.beast())
                    client.settimeout(0.1)
                    with self.assertRaises(socket.timeout):
                        client.recv(1)
                    status = self.receiver.snapshot()['contributor_stream']
                    self.assertEqual(status['state'], 'listening')
                    self.assertIn('@ timestamps', status['message'])
            finally:
                source_connection.close()

    def test_timestamp_free_and_mode_a_c_frames_are_not_sent(self):
        port = _free_port()
        self.settings.save(validate({'receiver': 'beast-tcp', 'host': '127.0.0.1',
                                     'input_port': _free_port(), 'contributor_enabled': True,
                                     'contributor_port': port}))
        self.receiver.start()
        with socket.create_connection(('127.0.0.1', port), timeout=2) as client:
            client.settimeout(0.1)
            deadline = time.monotonic() + 2
            while self.receiver.contributor_stream.client_count != 1 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.receiver._frame(Frame(bytes.fromhex('8D40621D58C382D690C8AC2863A7')))
            self.receiver._frame(Frame(bytes.fromhex('0020'), timestamp=0x123456789ABC))
            with self.assertRaises(socket.timeout):
                client.recv(1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
