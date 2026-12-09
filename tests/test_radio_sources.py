"""Bounded multi-source profile lifecycle and protocol isolation tests."""
from pathlib import Path
import socket
import struct
import sys
import tempfile
import time
import unittest
from io import BytesIO

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.radio_sources import MAX_LINE_BYTES, MAX_PROFILES, RadioSourceError, RadioSources, validate_profile


def _catalog():
    return [
        {"id": "xng", "decoder_id": "xng", "protocol": mode, "enabled": True,
         "source": "decoder", "airframes_feed": mode in {"acars", "vdl2", "hfdl", "aero", "aero_c", "iridium"}}
        for mode in ("acars", "vdl2", "hfdl", "aero", "aero_c", "std_c", "iridium", "ais", "sonde")
    ]


def _profile(**overrides):
    value = {"id": "abcdef01-0001", "name": "ACARS", "protocol": "acars",
             "source": "udp", "host": "127.0.0.1", "port": 30005,
             "station_id": "station-1", "enabled": True, "share": False}
    value.update(overrides)
    return value


class _Ais:
    def feed_json(self, payload, source_id="default", received_at=None):
        return [{"mmsi": "123456789", "name": "VESSEL", "received_at": received_at}]

    def feed_nmea(self, sentence, source_id="default", received_at=None):
        return [{"mmsi": "123456789", "name": "VESSEL", "received_at": received_at}]


class _Process:
    def __init__(self):
        self.stdout = BytesIO(b"")
        self.returncode = 0

    def poll(self):
        return 0

    def terminate(self):
        pass

    def wait(self, timeout=None):
        return 0

class RadioSourceTests(unittest.TestCase):
    def make_sources(self, directory, **kwargs):
        return RadioSources(directory, decoder_catalog=_catalog, **kwargs)

    def test_profile_validation_is_bounded_and_credential_free(self):
        self.assertEqual(validate_profile(_profile())["protocol"], "acars")
        with self.assertRaises(RadioSourceError):
            validate_profile({**_profile(), "api_key": "never store credentials"})
        with self.assertRaises(RadioSourceError):
            validate_profile({**_profile(), "channels": [100_000] * 33})
        serial = validate_profile(_profile(source="serial", serial_port="COM12",
                                            baud_rate=57600, host="127.0.0.1"))
        self.assertEqual((serial["serial_port"], serial["baud_rate"]), ("COM12", 57600))
        listener = validate_profile(_profile(source="tcp-listen", host="127.0.0.1"))
        self.assertEqual(listener["source"], "tcp-listen")
        with self.assertRaises(RadioSourceError):
            validate_profile(_profile(source="serial", serial_port="../../profile"))
        for path in ("/dev/serial/by-id/usb-FTDI_FT232R-if00-port0",
                     "/dev/serial/by-path/pci-0000:00:14.0-usb-0:1:1.0-port0",
                     "/dev/ttyACM0"):
            self.assertEqual(validate_profile(_profile(source="serial", serial_port=path))["serial_port"], path)
        for path in ("/dev/random", "/dev/serial/private/device"):
            with self.assertRaises(RadioSourceError):
                validate_profile(_profile(source="serial", serial_port=path))

    def test_configuration_persists_and_caps_profiles(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            manager.configure([_profile()])
            self.assertEqual(manager.settings()["profiles"][0]["id"], "abcdef01-0001")
            self.assertEqual(self.make_sources(directory).settings()["profiles"][0]["name"], "ACARS")
            profiles = [_profile(id=f"{index:08x}") for index in range(MAX_PROFILES + 1)]
            with self.assertRaises(RadioSourceError):
                manager.configure(profiles)

    def test_configuration_rejects_equivalent_device_claims_and_udp_ports(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            numeric = _profile(id="abcdef01-0001", source="decoder", device_index=0,
                               decoder_id="xng", frequency_hz=131_550_000)
            # Configure catches exact selector duplicates; start catches aliases resolved from inventory.
            with self.assertRaises(RadioSourceError):
                manager.configure([numeric, _profile(id="abcdef01-0002", source="decoder",
                    device_index=0, decoder_id="xng", frequency_hz=131_550_000)])
            with self.assertRaises(RadioSourceError):
                manager.configure([_profile(), _profile(id="abcdef01-0002", protocol="ais")])

    def test_configuration_rejects_reused_serial_and_tcp_listener_endpoints(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            with self.assertRaisesRegex(RadioSourceError, "serial port"):
                manager.configure([
                    _profile(source="serial", serial_port="COM4"),
                    _profile(id="abcdef01-0002", source="serial", serial_port="com4"),
                ])
            with self.assertRaisesRegex(RadioSourceError, "TCP listener"):
                manager.configure([
                    _profile(source="tcp-listen", port=45001),
                    _profile(id="abcdef01-0002", source="tcp-listen", port=45001),
                ])

    def test_start_resolves_serial_and_rejects_reserved_or_ambiguous_usb(self):
        inventory = [{"index": 0, "serial": "RTL001", "device_key": "usb-port-a"}]
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory, device_inventory=lambda: inventory,
                                        reserved_devices=lambda: [{"index": 1, "serial": "RTL001"}])
            manager.configure([_profile(source="decoder", decoder_id="xng", device_index=0,
                                         frequency_hz=131_550_000)])
            with self.assertRaisesRegex(RadioSourceError, "already assigned"):
                manager.start()
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory, device_inventory=lambda: [
                {"index": 0, "serial": "RTL001"}, {"index": 1, "serial": "RTL001"}])
            manager.configure([_profile(source="decoder", decoder_id="xng", device_index=0,
                                         frequency_hz=131_550_000)])
            with self.assertRaisesRegex(RadioSourceError, "ambiguous"):
                manager.start()

    def test_serial_input_cannot_claim_the_active_primary_serial_port(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory, reserved_devices=lambda: ["COM8"])
            manager.configure([_profile(source="serial", serial_port="com8")])
            with self.assertRaisesRegex(RadioSourceError, "already assigned to the primary receiver"):
                manager.start()

    def test_start_validates_catalog_and_requires_frequency(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = RadioSources(directory, decoder_catalog=lambda: [],
                                   device_inventory=lambda: [{"index": 0, "serial": "RTL001"}])
            manager.configure([_profile(source="decoder", decoder_id="xng", device_index=0,
                                         frequency_hz=131_550_000)])
            with self.assertRaisesRegex(RadioSourceError, "catalogue"):
                manager.start()

    def test_managed_decoder_gates_native_airframes_feed_and_does_not_double_upload(self):
        seen = []
        uploads = []
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(
                directory, bundle=directory, device_inventory=lambda: [
                    {"index": 0, "serial": "RTL001", "device_key": "usb-a"}],
                share=uploads.append, sharing_enabled=lambda: True,
                decoder_resolver=lambda profile, _bundle: seen.append(profile) or ["xng", "listen"],
                popen_factory=lambda *_args, **_kwargs: _Process())
            manager.configure([_profile(source="decoder", decoder_id="xng", device_index=0,
                                         frequency_hz=131_550_000, share=True)])
            manager.start()
            deadline = time.time() + 2
            while manager.running and time.time() < deadline:
                time.sleep(0.01)
            self.assertTrue(seen[0]["airframes_share_enabled"])
            self.assertEqual(seen[0]["device_serial"], "RTL001")
            self.assertEqual(uploads, [])
            self.assertNotIn("_device_aliases", manager.snapshot()["profiles"][0])

    def test_stable_device_keys_support_duplicate_serials_and_share_one_inventory_scan(self):
        key_a = "rtl:" + "a" * 64
        key_b = "rtl:" + "b" * 64
        scans = []
        launched = []
        inventory = [
            {"index": 0, "serial": "DUPLICATE", "device_key": key_a},
            {"index": 1, "serial": "DUPLICATE", "device_key": key_b},
        ]
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(
                directory, device_inventory=lambda: scans.append(1) or inventory,
                device_key_supported=lambda: True,
                decoder_resolver=lambda profile, _bundle: launched.append(profile) or ["xng"],
                popen_factory=lambda *_args, **_kwargs: _Process())
            manager.configure([
                _profile(id="abcdef01-0001", name="Radio A", source="decoder", decoder_id="xng",
                         device_index=0, device_key=key_a, frequency_hz=131_550_000),
                _profile(id="abcdef01-0002", name="Radio B", source="decoder", decoder_id="xng",
                         device_index=1, device_key=key_b, frequency_hz=136_800_000),
            ])
            manager.start()
            deadline = time.time() + 2
            while manager.running and time.time() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(scans), 1)
            self.assertEqual({item["device_key"] for item in launched}, {key_a, key_b})
            self.assertNotIn("DUPLICATE", manager.claimed_devices())

    def test_stable_key_reselects_moved_device_without_reusing_stale_index(self):
        key_a = "rtl:" + "a" * 64
        key_b = "rtl:" + "b" * 64
        launched = []
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(
                directory,
                device_inventory=lambda: [
                    {"index": 1, "serial": "OTHER", "device_key": key_b},
                    {"index": 2, "serial": "MOVED", "device_key": key_a}],
                device_key_supported=lambda: True,
                reserved_devices=lambda: [{"index": 1, "serial": "OTHER", "device_key": key_b}],
                decoder_resolver=lambda profile, _bundle: launched.append(profile) or ["xng"],
                popen_factory=lambda *_args, **_kwargs: _Process())
            manager.configure([_profile(source="decoder", decoder_id="xng", device_index=1,
                                        device_key=key_a, frequency_hz=131_550_000)])
            manager.start()
            deadline = time.time() + 2
            while manager.running and time.time() < deadline:
                time.sleep(0.01)
            self.assertEqual(launched[0]["device_index"], 2)
            self.assertEqual(launched[0]["device_key"], key_a)

    def test_live_network_share_uses_bounded_native_decoder_payload_only(self):
        sent = []
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory, share=sent.append, sharing_enabled=lambda: True)
            profile = validate_profile(_profile(share=True, source="tcp"))
            payload = {"tail": ".N471XG", "flight": "UA123", "text": "position report",
                       "label": "H1", "debug": "not for display or upload"}
            self.assertFalse(manager._accept(profile, payload))
            self.assertEqual(sent, [])
            payload.pop("debug")
            self.assertTrue(manager._accept(profile, payload))
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["origin"], "local_live_decoder")
            self.assertNotIn("transport", sent[0])
            self.assertEqual(sent[0]["input_transport"], "tcp")
            self.assertEqual(sent[0]["payload"], {"tail": ".N471XG", "flight": "UA123",
                                                    "text": "position report", "label": "H1"})
            self.assertNotIn("provider", sent[0])

    def test_sharing_requires_both_switches_and_excludes_adsb(self):
        sent = []
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory, share=sent.append, sharing_enabled=lambda: False)
            profile = validate_profile(_profile(share=True))
            self.assertTrue(manager._accept(profile, {"tail": "N123AB", "text": "hello"}))
            self.assertEqual(sent, [])
            manager.sharing_enabled = lambda: True
            adsb = validate_profile(_profile(protocol="adsb", share=True))
            self.assertTrue(manager._accept(adsb, {"icao": "ABCDEF", "callsign": "TEST"}))
            self.assertEqual(sent, [])

    def test_matching_requires_unambiguous_aircraft_identity_and_exposes_datalink(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            profile = validate_profile(_profile(source="tcp", share=False))
            manager._accept(profile, {"icao": "ABCDEF", "callsign": "TEST123",
                                      "registration": "N123AB", "text": "position report"})
            self.assertEqual(manager.matches("ABCDEF")["registration"], "N123AB")
            self.assertEqual(len(manager.messages_for("ABCDEF")), 1)
            manager._accept(profile, {"icao": "123456", "callsign": "TEST123",
                                      "registration": "N999ZZ"})
            self.assertIsNone(manager.matches("", "TEST123"))
            self.assertIsNone(manager.matches("ABCDEF", "TEST123"))

    def test_call_match_conflicts_are_detected_across_missing_identity_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            profile = validate_profile(_profile(source="tcp"))
            manager._accept(profile, {"callsign": "SAME123", "text": "no ICAO"})
            manager._accept(profile, {"icao": "ABCDEF", "callsign": "SAME123",
                                      "registration": "N123AB", "text": "first"})
            manager._accept(profile, {"icao": "123456", "callsign": "SAME123",
                                      "registration": "N123AB", "text": "second"})
            self.assertIsNone(manager.matches("ABCDEF", "SAME123"))
            messages = manager.messages_for("ABCDEF", "SAME123")
            self.assertEqual(len(messages), 1)
            self.assertEqual(messages[0]["icao"], "ABCDEF")

    def test_registration_can_match_unique_acars_evidence_but_not_conflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            profile = validate_profile(_profile(source="tcp"))
            manager._accept(profile, {"tail": ".N471XG", "flight": "XG0042",
                                      "text": "ACARS report"})
            match = manager.matches("", "", "N471XG")
            self.assertEqual(match["registration"], "N471XG")
            self.assertEqual(match["flight_number"], "XG0042")
            self.assertEqual(len(manager.messages_for("", "", "N471XG")), 1)
            manager._accept(profile, {"icao": "ABCDEF", "registration": "N471XG",
                                      "text": "conflicting address"})
            manager._accept(profile, {"icao": "123456", "registration": "N471XG",
                                      "text": "second conflicting address"})
            self.assertIsNone(manager.matches("", "", "N471XG"))

    def test_registration_only_decoder_message_can_enrich_exact_icao(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            profile = validate_profile(_profile(source="tcp"))
            manager._accept(profile, {"tail": ".N471XG", "flight": "XG0042",
                                      "text": "ACARS report"})
            match = manager.matches("ABCDEF", registration="N471XG")
            self.assertEqual(match["registration"], "N471XG")
            self.assertEqual(manager.messages_for("ABCDEF", registration="N471XG")[0]["registration"], "N471XG")

    def test_xng_adsb_and_uat_are_decoded_but_never_aircraft_joined_or_replay_shared(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            adsb = validate_profile(_profile(protocol="adsb", source="tcp"))
            uat = validate_profile(_profile(protocol="uat", source="tcp"))
            self.assertTrue(manager._accept(adsb, {
                "mode": "adsb", "frequency_hz": 1_090_000_000,
                "body": {"type": "mode_s", "df": 17, "icao": "4840D6", "callsign": "KLM1023"},
            }))
            self.assertEqual(manager.snapshot()["messages"][-1]["icao"], "4840D6")
            self.assertIsNone(manager.matches("4840D6"))
            self.assertTrue(manager._accept(uat, {
                "mode": "uat", "frequency_hz": 978_000_000,
                "body": {"type": "uat", "address": "ABCDEF", "address_type": "anonymous"},
            }))
            row = manager.snapshot()["messages"][-1]
            self.assertNotIn("icao", row)
            self.assertEqual(row["uat_address_type"], "anonymous")
            replay = {"mode": "adsb", "body": {"type": "mode_s", "icao": "4840D6"},
                      "source": {"sdr": {"driver": "file"}}}
            self.assertFalse(manager._accept(adsb, replay))

    def test_ais_stays_in_marine_snapshot_and_can_share_raw_json(self):
        sent = []
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory, ais_receiver=_Ais(), share=sent.append,
                                        sharing_enabled=lambda: True)
            profile = validate_profile(_profile(protocol="ais", share=True, source="udp"))
            self.assertTrue(manager._accept(profile, {"nmea": "!AIVDM"}))
            self.assertEqual(manager.snapshot()["messages"], [])
            self.assertEqual(manager.marine_snapshot()[0]["mmsi"], "123456789")
            self.assertEqual(sent[0]["protocol"], "ais")

    def test_sonde_stays_out_of_aircraft_identity_matching(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            profile = validate_profile(_profile(protocol="sonde", source="tcp"))
            self.assertTrue(manager._accept(profile, {
                "mode": "sonde", "timestamp": "2026-12-07T00:00:00Z", "frequency_hz": 403000000,
                "body": {"type": "sonde", "kind": "RS41", "details": {
                    "serial": "S123", "gps_pos": {"lat": 35.0, "lon": -97.0}}},
            }))
            self.assertEqual(manager.snapshot()["messages"], [])
            self.assertEqual(manager.marine_snapshot()[0]["protocol"], "sonde")
            self.assertIsNone(manager.matches("ABCDEF"))

    def test_local_udp_listener_ingests_json_and_stops_cleanly(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            manager.configure([_profile(port=port, source="udp")])
            manager.start()
            deadline = time.time() + 2
            while time.time() < deadline and not manager.snapshot()["profiles"][0]["connected"]:
                time.sleep(0.01)
            sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sender.sendto((b'{"icao":"ABCDEF","callsign":"TEST"}\r\n'
                               b'{"icao":"123456","callsign":"TEST2"}\r\n'),
                              ("127.0.0.1", port))
                deadline = time.time() + 2
                while time.time() < deadline and len(manager.snapshot()["messages"]) < 2:
                    time.sleep(0.02)
                self.assertEqual(len(manager.snapshot()["messages"]), 2)
                # Datagram boundaries are record boundaries. Partial JSON is not carried forward.
                sender.sendto(b'{"icao":"ABCDEF",', ("127.0.0.1", port))
                sender.sendto(b'"callsign":"CROSS"}\n', ("127.0.0.1", port))
                time.sleep(0.05)
                self.assertEqual(len(manager.snapshot()["messages"]), 2)
                self.assertTrue(manager.running)
            finally:
                sender.close()
                manager.stop()
            self.assertFalse(manager.running)
            self.assertEqual(manager.snapshot()["profiles"][0]["state"], "stopped")

    def test_tcp_push_listener_accepts_jsonl_and_stops_cleanly(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            manager.configure([_profile(port=port, source="tcp-listen")])
            manager.start()
            deadline = time.time() + 2
            while time.time() < deadline and manager.snapshot()["profiles"][0]["state"] != "listening":
                time.sleep(0.01)
            self.assertFalse(manager.snapshot()["profiles"][0]["connected"])
            self.assertEqual(manager.snapshot()["profiles"][0]["state"], "listening")
            sender = socket.create_connection(("127.0.0.1", port), timeout=2)
            try:
                sender.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                sender.sendall(b'{')
                deadline = time.time() + 2
                while time.time() < deadline and manager.snapshot()["profiles"][0]["state"] != "receiving":
                    time.sleep(0.01)
                self.assertEqual(manager.snapshot()["profiles"][0]["state"], "receiving")
            finally:
                sender.close()
            deadline = time.time() + 2
            while time.time() < deadline and manager.snapshot()["profiles"][0]["state"] != "listening":
                time.sleep(0.01)
            sender = socket.create_connection(("127.0.0.1", port), timeout=2)
            try:
                sender.sendall(b'x' * (MAX_LINE_BYTES + 100) + b'\n'
                               b'{"icao":"ABCDEF","callsign":"PUSH1"}\n')
                deadline = time.time() + 2
                while time.time() < deadline and not manager.snapshot()["messages"]:
                    time.sleep(0.02)
                self.assertEqual(manager.snapshot()["messages"][0]["callsign"], "PUSH1")
                self.assertEqual(manager.snapshot()["profiles"][0]["rejected"], 1)
            finally:
                sender.close()
                manager.stop()
            self.assertFalse(manager.running)

    def test_serial_stream_ingests_jsonl_and_stops_cleanly(self):
        class SerialStream:
            def __init__(self):
                self.chunks = [b'x' * (MAX_LINE_BYTES + 100) + b'\n'
                               + b'{"icao":"ABCDEF","callsign":"USB1"}\n']
                self.closed = False

            def read(self, _size):
                if self.chunks:
                    return self.chunks.pop(0)
                time.sleep(0.01)
                return b""

            def close(self):
                self.closed = True

        streams = []
        def open_serial(port, baudrate):
            self.assertEqual((port, baudrate), ("COM7", 38400))
            stream = SerialStream()
            streams.append(stream)
            return stream

        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory, serial_factory=open_serial)
            manager.configure([_profile(source="serial", serial_port="COM7", baud_rate=38400)])
            manager.start()
            deadline = time.time() + 2
            while time.time() < deadline and not manager.snapshot()["messages"]:
                time.sleep(0.01)
            self.assertEqual(manager.snapshot()["messages"][0]["callsign"], "USB1")
            self.assertEqual(manager.snapshot()["profiles"][0]["rejected"], 1)
            manager.stop()
            self.assertTrue(streams[0].closed)

    def test_oversized_and_recursive_sensitive_payloads_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = self.make_sources(directory)
            profile = validate_profile(_profile(source="tcp"))
            self.assertFalse(manager._accept(profile, {"icao": "ABCDEF", "nested": {"voice": "..."}}))
            self.assertFalse(manager._accept(profile, {"icao": "ABCDEF", "origin": "playback"}))


if __name__ == "__main__":
    unittest.main()
