"""Loopback-only checks for current Airframes per-mode ingest contracts."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.airframes_upload import AirframesUpload, AirframesUploader, encode_payload, route_for


def _free_port(socktype=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, socktype) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _nmea_sentence():
    body = b"!AIVDM,1,1,,A,15MuqP0000G?t@E>4@>4?wP00000,0"
    checksum = 0
    for byte in body[1:]:
        checksum ^= byte
    return body + b"*" + f"{checksum:02X}".encode("ascii")


class AirframesRouteTests(unittest.TestCase):
    def test_official_default_routes_and_vdl_alternatives(self):
        expected = {
            "acars": ("udp-json", 5550),
            "vdl2_dump": ("udp-json", 5552),
            "vdl2_dump_tcp": ("tcp-json-lines", 5553),
            "vdl2_vdlm2": ("udp-json", 5555),
            "hfdl": ("tcp-json-lines", 5556),
            "hfdl_udp": ("udp-json", 5556),
            "aero_l": ("udp-json", 5571),
            "aero_c": ("udp-json", 5561),
            "iridium": ("tcp-json-lines", 5590),
            "ais_json": ("http-json", 5599),
            "ais_nmea": ("udp-nmea", 5597),
            "radiosonde": ("udp-json", 5573),
        }
        for protocol, actual in expected.items():
            with self.subTest(protocol=protocol):
                route = route_for(protocol)
                self.assertEqual((route.transport, route.port), actual)
        self.assertEqual(route_for("vdl2", decoder="vdlm2dec").port, 5555)
        self.assertEqual(route_for("vdl2", decoder="dumpvdl2", transport="tcp").port, 5553)
        self.assertEqual(route_for("aero").port, 5571)
        self.assertEqual(route_for("aero_c").port, 5561)
        self.assertEqual(route_for("ais", transport="http").port, 5599)
        self.assertEqual(route_for("ais", transport="nmea").port, 5597)
        self.assertEqual(route_for("ais", transport="udp"), route_for("ais_nmea"))
        self.assertEqual(route_for("ais_nmea", transport="UDP").port, 5597)
        self.assertEqual(route_for("sonde").port, 5573)

    def test_adsb_and_undocumented_routes_are_not_advertised(self):
        for protocol in ("adsb", "uat", "dsc", "vdes", "atc_audio"):
            with self.subTest(protocol=protocol):
                with self.assertRaisesRegex(ValueError, "does not document"):
                    route_for(protocol)

    def test_resolves_documented_vdl2_tcp_alias_and_rejects_wrong_transport(self):
        route = route_for("vdl2_dump", transport="tcp")
        self.assertEqual((route.transport, route.port), ("tcp-json-lines", 5553))
        with self.assertRaisesRegex(ValueError, "accepts tcp-json-lines"):
            route_for("vdl2_dump_tcp", transport="udp")

    def test_json_passthrough_adds_official_station_field(self):
        payload = {"timestamp": 1_700_000_000.25, "freq": 131.55, "text": "Hello"}
        route, encoded = encode_payload("acars", payload, station_id="XX-KSEA-ACARS")
        self.assertEqual((route.transport, route.port), ("udp-json", 5550))
        self.assertEqual(json.loads(encoded), {
            "timestamp": 1_700_000_000.25, "freq": 131.55, "text": "Hello",
            "station_id": "XX-KSEA-ACARS",
        })
        self.assertNotIn("airframes", json.loads(encoded))

    def test_xng_native_wrappers_receive_station_at_the_provider_expected_path(self):
        cases = (
            ("vdl2", {"vdl2": {"app": {"name": "dumpvdl2"}}}, "XX-VDL2",
             lambda value: value["vdl2"]["station"]),
            ("hfdl", {"hfdl": {"app": {"name": "xng"}}}, "XX-HFDL",
             lambda value: value["hfdl"]["station"]),
            ("aero", {"app": {"name": "xng"}, "isu": {}}, "XX-AERO",
             lambda value: value["station"]),
            ("iridium", {"app": {"name": "xng"}, "source": {"protocol": "acars"}, "acars": {}},
             "XX-IRIDIUM", lambda value: value["source"]["station_id"]),
            ("sonde", {"type": "PAYLOAD_SUMMARY", "callsign": "RS41"}, "XX-SONDE",
             lambda value: value["station"]),
        )
        for protocol, payload, station, extract in cases:
            with self.subTest(protocol=protocol):
                _route, encoded = encode_payload(protocol, payload, station_id=station)
                self.assertEqual(extract(json.loads(encoded)), station)

    def test_auto_rx_sonde_uses_its_documented_callsign_field(self):
        _route, encoded = encode_payload(
            "radiosonde_auto_rx", {"callsign": "RS41", "latitude": 47.0},
            station_id="XX-SONDE",
        )
        self.assertEqual(json.loads(encoded)["uploader_callsign"], "XX-SONDE")

    def test_dumpvdl2_dumphfdl_and_iridium_require_their_native_wrappers(self):
        for protocol, payload in (("vdl2", {"timestamp": 1}), ("hfdl", {"timestamp": 1}),
                                  ("iridium", {"acars": {}})):
            with self.subTest(protocol=protocol):
                with self.assertRaisesRegex(ValueError, "missing wrapper"):
                    encode_payload(protocol, payload, station_id="XX-TEST")

    def test_ais_json_uses_documented_stationid_field(self):
        route, encoded = encode_payload(
            "ais_json", {"protocol": "jsonaiscatcher", "encodetime": "20261207123456",
                          "receiver": {"description": "local"},
                          "msgs": [{"class": "AIS", "type": 1, "mmsi": 123456789}]},
            station_id="XX-KSEA-AIS",
        )
        self.assertEqual((route.transport, route.port), ("http-json", 5599))
        self.assertEqual(json.loads(encoded)["stationid"], "XX-KSEA-AIS")

    def test_ais_http_rejects_unwrapped_json_records(self):
        with self.assertRaisesRegex(ValueError, "AIS-catcher batch envelope"):
            encode_payload("ais_json", {"class": "AIS", "type": 1}, station_id="XX-KSEA-AIS")

    def test_ais_http_rejects_non_received_sentences_and_incomplete_batches(self):
        for messages in ([], [None], [{'own_vessel': True}], [{'nmea': []}], [{'nmea': ['!AIVDO,1']}],
                         [{'nmea': ['$GPRMC,1']}], [{'nmea': ['!AIVDM,broken*00']}]):
            with self.subTest(messages=messages), self.assertRaises(ValueError):
                encode_payload('ais_json', {'protocol': 'jsonaiscatcher', 'receiver': {}, 'msgs': messages},
                               station_id='TEST')
        with self.assertRaises(ValueError):
            encode_payload('ais_json', [{'class': 'AIS'}], station_id='TEST')

    def test_ais_raw_nmea_requires_complete_valid_sentence(self):
        sentence = _nmea_sentence()
        route, encoded = encode_payload("ais_nmea", sentence, station_id="XX-KSEA-AIS")
        self.assertEqual((route.transport, route.port), ("udp-nmea", 5597))
        self.assertEqual(encoded, sentence + b"\r\n")
        for bad in (b"!AIVDM,not-a-checksum", b"@AIVDM,1,1,,A,data,0*00",
                    b"!AIVDM,1,1,,A,data,0*00"):
            with self.subTest(sentence=bad):
                with self.assertRaises(ValueError):
                    encode_payload("ais_nmea", bad, station_id="XX-KSEA-AIS")

    def test_payload_origin_bounds_and_provider_data_are_checked(self):
        route, _encoded = encode_payload("hfdl", {"hfdl": {"timestamp": 1}}, station_id="XX-KSEA-HFDL")
        uploader = AirframesUploader("hfdl", station_id="XX-KSEA-HFDL", host="127.0.0.1")
        self.assertEqual((route.transport, route.port), ("tcp-json-lines", 5556))
        self.assertFalse(uploader.submit({"timestamp": 1}, origin="playback"))
        self.assertFalse(uploader.submit({"provider_data": {"origin": "provider"}}, origin="local_live_decoder"))
        self.assertFalse(uploader.submit({"nested": [{"debug_audio": "x"}]}, origin="local_live_decoder"))
        self.assertFalse(uploader.submit({"body": "x" * 70000}, origin="local_live_decoder"))
        self.assertEqual(uploader.status()["errors"], 4)
        self.assertEqual(uploader.status()["queued"], 0)

    def test_multi_route_service_accepts_native_live_envelopes_only(self):
        service = AirframesUpload(host="127.0.0.1")
        self.assertFalse(service.submit({
            "protocol": "acars", "payload": {"text": "x"},
            "station_id": "XX-KSEA", "origin": "local_live_decoder",
        }))
        self.assertIn("not running", service.snapshot()["last_error"])
        service.start()
        self.assertTrue(service.submit({
            "protocol": "acars", "payload": {"text": "x"},
            "station_id": "XX-KSEA", "received_at": 1,
            "origin": "local_live_decoder",
        }))
        self.assertFalse(service.submit({
            "protocol": "adsb", "payload": {"hex": "abc"},
            "station_id": "XX-KSEA", "origin": "local_live_decoder",
        }))
        self.assertEqual(service.snapshot()["routes"][0]["protocol"], "acars")
        service.stop()

    def test_multi_route_service_routes_raw_ais_sentence_to_nmea_ingest(self):
        service = AirframesUpload(host="127.0.0.1")
        service.start()
        try:
            self.assertTrue(service.submit({
                "protocol": "ais", "payload": {"sentence": _nmea_sentence().decode("ascii")},
                "station_id": "", "origin": "local_live_decoder",
            }))
            routes = service.snapshot()["routes"]
            self.assertEqual((routes[0]["transport"], routes[0]["port"]), ("udp-nmea", 5597))
            self.assertEqual(routes[0]["station_attribution"], "public_ip")
        finally:
            service.stop()


class AirframesLoopbackTests(unittest.TestCase):
    def test_stopped_service_discards_queued_data_and_restarts_same_route(self):
        entered = threading.Event()
        release = threading.Event()
        sent = []

        class BlockedSocket:
            def __init__(self):
                self.first = not sent

            def settimeout(self, _timeout):
                pass

            def sendto(self, data, _address):
                if self.first:
                    entered.set()
                    release.wait(2)
                sent.append(data)
                return len(data)

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        service = AirframesUpload(host="127.0.0.1")
        with patch("frw.airframes_upload.socket.socket", side_effect=lambda *_args: BlockedSocket()):
            service.start()
            self.assertTrue(service.submit({
                "protocol": "acars", "payload": {"text": "in-flight"},
                "station_id": "XX-KSEA", "origin": "local_live_decoder",
            }))
            self.assertTrue(entered.wait(1))
            self.assertTrue(service.submit({
                "protocol": "acars", "payload": {"text": "queued-old"},
                "station_id": "XX-KSEA", "origin": "local_live_decoder",
            }))
            threading.Timer(0.05, release.set).start()
            service.stop()
            service.start()
            self.assertTrue(service.submit({
                "protocol": "acars", "payload": {"text": "new"},
                "station_id": "XX-KSEA-NEW", "origin": "local_live_decoder",
            }))
            deadline = time.monotonic() + 1
            while len(sent) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual([json.loads(item)["text"] for item in sent], ["in-flight", "new"])
            self.assertEqual(json.loads(sent[-1])["station_id"], "XX-KSEA-NEW")
            service.stop()
            self.assertEqual(service.snapshot()["queued"], 0)
            sent_total = service.snapshot()["sent"]
            service.stop()
            self.assertEqual(service.snapshot()["sent"], sent_total)
        stopped = service.snapshot()
        self.assertGreaterEqual(stopped["dropped"], 1)
        self.assertEqual(stopped["routes"], [])

    def test_udp_json_uses_the_real_local_datagram_transport(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sink:
            sink.bind(("127.0.0.1", 0))
            sink.settimeout(2)
            port = sink.getsockname()[1]
            uploader = AirframesUploader(
                "acars", station_id="XX-KSEA-ACARS", host="127.0.0.1", port=port,
            )
            uploader.start()
            try:
                self.assertTrue(uploader.submit(
                    {"timestamp": 1_700_000_000, "text": "local"},
                    origin="local_live_decoder",
                ))
                data, sender = sink.recvfrom(8192)
                self.assertEqual(sender[0], "127.0.0.1")
                self.assertEqual(json.loads(data)["station_id"], "XX-KSEA-ACARS")
                self.assertEqual(json.loads(data)["text"], "local")
            finally:
                uploader.stop()
            self.assertEqual(uploader.status()["sent"], 1)

    def test_tcp_json_lines_sends_multiple_live_records_on_one_connection(self):
        port = _free_port()
        received = []
        ready = threading.Event()
        stop = threading.Event()

        def serve():
            with socket.socket() as listener:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(("127.0.0.1", port))
                listener.listen(1)
                ready.set()
                connection, _address = listener.accept()
                with connection:
                    connection.settimeout(2)
                    buffer = bytearray()
                    while buffer.count(b"\n") < 2:
                        part = connection.recv(8192)
                        if not part:
                            break
                        buffer.extend(part)
                    received.extend(line for line in bytes(buffer).splitlines(keepends=True))
                stop.set()

        server = threading.Thread(target=serve, daemon=True)
        server.start()
        self.assertTrue(ready.wait(1))
        uploader = AirframesUploader(
            "iridium", station_id="XX-KSEA-IRIDIUM", host="127.0.0.1", port=port,
        )
        uploader.start()
        try:
            self.assertTrue(uploader.submit({
                "app": {"name": "xng"}, "source": {"protocol": "acars"},
                "acars": {"timestamp": 1, "text": "one"},
            }, origin="local_live_decoder"))
            self.assertTrue(uploader.submit({
                "app": {"name": "xng"}, "source": {"protocol": "acars"},
                "acars": {"timestamp": 2, "text": "two"},
            }, origin="local_live_decoder"))
            self.assertTrue(stop.wait(2))
        finally:
            uploader.stop()
        self.assertEqual([json.loads(item)["acars"]["text"] for item in received], ["one", "two"])
        self.assertTrue(all(item.endswith(b"\n") for item in received))

    def test_http_json_batches_post_to_local_5599_contract(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                requests.append((self.path, self.headers.get("Content-Type"), json.loads(data)))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        uploader = AirframesUploader(
            "ais_json", station_id="XX-KSEA-AIS",
            host="127.0.0.1", port=server.server_port,
        )
        uploader.start()
        try:
            self.assertTrue(uploader.submit(
                {"protocol": "jsonaiscatcher", "encodetime": "20261207123456",
                 "receiver": {"description": "local"},
                 "msgs": [{"class": "AIS", "type": 1, "mmsi": 123456789}]},
                origin="local_live_decoder",
            ))
            deadline = time.monotonic() + 2
            while not requests and time.monotonic() < deadline:
                time.sleep(0.01)
        finally:
            uploader.stop()
            server.shutdown()
            server.server_close()
        self.assertEqual(requests[0][0:2], ("/", "application/json"))
        self.assertEqual(requests[0][2]["stationid"], "XX-KSEA-AIS")

    def test_queue_is_bounded_and_reports_drops(self):
        entered = threading.Event()
        release = threading.Event()

        class BlockedSocket:
            def settimeout(self, _timeout):
                pass

            def sendto(self, data, _address):
                entered.set()
                release.wait(2)
                return len(data)

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        uploader = AirframesUploader(
            "acars", station_id="XX-KSEA-ACARS",
            host="127.0.0.1", queue_capacity=1,
        )
        with patch("frw.airframes_upload.socket.socket", return_value=BlockedSocket()):
            uploader.start()
            try:
                self.assertTrue(uploader.submit({"timestamp": 1}, origin="local_live_decoder"))
                self.assertTrue(entered.wait(1))
                self.assertTrue(uploader.submit({"timestamp": 2}, origin="local_live_decoder"))
                self.assertFalse(uploader.submit({"timestamp": 3}, origin="local_live_decoder"))
                self.assertEqual(uploader.status()["dropped"], 1)
            finally:
                release.set()
                uploader.stop()
                if uploader._thread:
                    uploader._thread.join(1)


if __name__ == "__main__":
    unittest.main()
