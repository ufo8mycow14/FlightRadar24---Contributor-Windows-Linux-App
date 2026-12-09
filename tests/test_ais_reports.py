"""Offline tests for checksum-verified AIS NMEA and AIS-catcher JSON."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.ais_reports import AISReceiver, _ASCII6
from frw.radio_sources import RadioSources, _ProfileWorker, validate_profile


def _checksum(body):
    value = 0
    for character in body:
        value ^= ord(character)
    return f"{value:02X}"


def _sentence(payload, *, total=1, number=1, sequence="", channel="A", fill=0, kind="VDM"):
    body = f"AI{kind},{total},{number},{sequence},{channel},{payload},{fill}"
    return f"!{body}*{_checksum(body)}"


def _payload(bits):
    padded = bits + "0" * ((-len(bits)) % 6)
    values = [int(padded[index:index + 6], 2) for index in range(0, len(padded), 6)]
    text = "".join(chr(value + (48 if value < 40 else 56)) for value in values)
    return text, len(padded) - len(bits)


def _bits(width, value):
    return format(value, f"0{width}b")


def _sixbit(text, width):
    values = []
    for character in text.ljust(width, "@"): 
        value = _ASCII6.index(character.upper() if character.isalpha() else character)
        values.append(_bits(6, value))
    return "".join(values)


def _class_a(mmsi=366967102, latitude_raw=14_749_756, longitude_raw=3_047_313):
    # Message type 1 with live position fields and a valid standard MMSI.
    bits = (
        _bits(6, 1) + _bits(2, 0) + _bits(30, mmsi)
        + _bits(4, 0) + _bits(8, 0) + _bits(10, 125) + "1"
        + _bits(28, longitude_raw) + _bits(27, latitude_raw)
        + _bits(12, 851) + _bits(9, 90) + _bits(6, 18)
    )
    bits += "0" * (168 - len(bits))
    payload, fill = _payload(bits)
    return _sentence(payload, fill=fill)


def _type5(mmsi=366967102, name="PACIFIC STAR", callsign="WDA1234", ship_type=70):
    bits = _bits(6, 5) + _bits(2, 0) + _bits(30, mmsi)
    bits += _bits(2, 0) + _bits(30, 1234567)
    bits += _sixbit(callsign, 7) + _sixbit(name, 20) + _bits(8, ship_type)
    bits += _bits(30, 0) + _bits(4, 5)
    bits += _bits(4, 2) + _bits(5, 30) + _bits(5, 12) + _bits(6, 45)
    bits += _bits(8, 75) + _bits(120, 0) + _bits(1, 0) + _bits(1, 0)
    if len(bits) != 424:
        raise AssertionError(f"test Type 5 payload has {len(bits)} bits")
    payload, fill = _payload(bits)
    return _sentence(payload, fill=fill)


class AISReportTests(unittest.TestCase):
    def test_real_ais_sentence_decodes_identity_position_and_units(self):
        receiver = AISReceiver()
        # Established AIS sample payload with checksum recalculated for this test.
        payload = "15Muq?P0000G?tR>4@?4?wvl0<0u"
        sentence = _sentence(payload)
        row, = receiver.feed_nmea(sentence, source_id="harbor-a", received_at=1000.0)
        self.assertEqual(row["mmsi"], "366967102")
        self.assertEqual(row["message_type"], 1)
        self.assertAlmostEqual(row["latitude"], 24.5829266667)
        self.assertAlmostEqual(row["longitude"], 5.078855)
        self.assertAlmostEqual(row["course_over_ground_deg"], 108.7)
        self.assertEqual(row["source_id"], "harbor-a")
        self.assertEqual(row["position_received_at"], 1000.0)
        self.assertNotIn("icao", row)

    def test_type_five_static_data_merges_without_refreshing_old_position(self):
        receiver = AISReceiver()
        dynamic, = receiver.feed_nmea(_class_a(), received_at=100.0)
        static, = receiver.feed_nmea(_type5(), received_at=130.0)
        self.assertEqual(static["mmsi"], dynamic["mmsi"])
        self.assertAlmostEqual(static["latitude"], dynamic["latitude"])
        self.assertEqual(static["position_received_at"], 100.0)
        self.assertEqual(static["identity_received_at"], 130.0)
        self.assertEqual(static["name"], "PACIFIC STAR")
        self.assertEqual(static["callsign"], "WDA1234")
        self.assertEqual(static["ship_type"], 70)
        self.assertEqual(receiver.snapshot(now=130.0)[0]["last_seen"], 130.0)

    def test_multipart_assembly_uses_source_channel_and_sequence(self):
        sentence = _type5()
        payload = sentence.split(",", 5)[5].split(",", 1)[0]
        first, second = payload[:38], payload[38:]
        receiver = AISReceiver()
        self.assertEqual(receiver.feed_nmea(_sentence(second, total=2, number=2, sequence="1", fill=0),
                                             source_id="one", received_at=1), [])
        self.assertEqual(receiver.feed_nmea(_sentence(first, total=2, number=1, sequence="1", fill=0),
                                             source_id="one", received_at=2), [])
        self.assertEqual(receiver.feed_nmea(_sentence(first, total=2, number=1, sequence="1", fill=0),
                                             source_id="two", received_at=2), [])
        rows = receiver.feed_nmea(_sentence(second, total=2, number=2, sequence="1", fill=2),
                                  source_id="one", received_at=3)
        self.assertEqual(rows[0]["name"], "PACIFIC STAR")
        self.assertEqual(rows[0]["callsign"], "WDA1234")
        self.assertEqual(receiver.snapshot(now=3)[0]["source_id"], "one")

    def test_bad_checksum_and_invalid_armouring_are_rejected(self):
        receiver = AISReceiver()
        sentence = _class_a()
        self.assertEqual(receiver.feed_nmea(sentence[:-2] + "00"), [])
        self.assertEqual(receiver.feed_nmea(_sentence("~~~")), [])
        self.assertEqual(receiver.snapshot(), [])

    def test_serial_long_range_report_uses_standard_96_bit_layout(self):
        bits = (_bits(6, 27) + _bits(2, 0) + _bits(30, 366967102)
                + "10" + _bits(4, 5) + _bits(18, (-600) % (1 << 18))
                + _bits(17, 1200) + _bits(6, 15) + _bits(9, 240) + "00")
        payload, fill = _payload(bits)
        report, = AISReceiver().feed_nmea(_sentence(payload, fill=fill))
        self.assertEqual((report["longitude"], report["latitude"]), (-1.0, 2.0))
        self.assertEqual((report["speed_over_ground_knots"], report["course_over_ground_deg"]),
                         (15.0, 240.0))

    def test_fragment_sharing_keeps_each_sender_and_connection_separate(self):
        payload = _type5().split(",")[5]
        first = _sentence(payload[:38], total=2, number=1, sequence="3")
        second = _sentence(payload[38:], total=2, number=2, sequence="3", fill=2)
        profile = validate_profile({"protocol": "ais", "source": "udp", "share": True,
                                    "station_id": "test-station"})
        shared = []
        with tempfile.TemporaryDirectory() as directory:
            sources = RadioSources(directory, share=shared.append, sharing_enabled=lambda: True)
            worker = _ProfileWorker(sources, profile)
            worker._consume_line(first.encode(), sender=("127.0.0.1", 1234))
            worker._consume_line(second.encode(), sender=("127.0.0.1", 1235))
            worker._reset_stream_framing()
            worker._consume_line(second.encode(), sender=("127.0.0.1", 1234))
            self.assertEqual(sources.marine_snapshot(), [])
            self.assertEqual(shared, [])
            worker._consume_line(first.encode(), sender=("127.0.0.1", 1234))
            worker._consume_line(second.encode(), sender=("127.0.0.1", 1234))
            self.assertEqual(sources.marine_snapshot()[0]["name"], "PACIFIC STAR")
            self.assertEqual([item["payload"]["sentence"] for item in shared], [first, second])
            self.assertEqual((worker.accepted, worker.rejected), (3, 2))

    def test_documented_ais_catcher_json_uses_verified_nmea_array(self):
        receiver = AISReceiver()
        sentence = _class_a()
        payload = {"class": "AIS", "device": "AIS-catcher", "rxuxtime": 1001.25,
                   "nmea": [sentence], "type": 1, "mmsi": 1}
        rows = receiver.feed_json(payload, source_id="usb-ais")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_id"], "usb-ais")
        self.assertEqual(rows[0]["received_at"], 1001.25)
        self.assertEqual(rows[0]["mmsi"], "366967102")
        # A JSON object without documented class/device or its source sentences is not trusted.
        self.assertEqual(receiver.feed_json({**payload, "class": "other"}), [])
        self.assertEqual(receiver.feed_json({**payload, "nmea": []}), [])
        self.assertEqual(receiver.feed_json({"class": "AIS", "device": "AIS-catcher",
                                             "mmsi": 366967102, "latitude": 1, "longitude": 2}), [])

    def test_xng_json_message_envelope_renders_vessel_and_keeps_decoder_details(self):
        receiver = AISReceiver()
        message = {
            "mode": "ais",
            "timestamp": "2026-12-07T01:02:03Z",
            "frequency_hz": 161975000,
            "body": {
                "type": "ais",
                "nmea": [_class_a()],
                "msg_type": 1,
                "mmsi": 366967102,
                "details": {
                    "lat": 24.5,
                    "lon": 5.25,
                    "sog_kt": 12.3,
                    "cog_deg": 108.7,
                    "nav_status": "under way (engine)",
                    "distress": "SART",
                    "private": {"nested": "discarded"},
                },
            },
            "source": {"app": {"name": "xng"}},
        }
        rows = receiver.feed_json(message, source_id="xng-ais", received_at=110.0)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["mmsi"], "366967102")
        self.assertEqual(row["source_id"], "xng-ais")
        self.assertEqual(row["message_type"], 1)
        self.assertEqual(row["latitude"], 24.5)
        self.assertEqual(row["longitude"], 5.25)
        self.assertEqual(row["speed_over_ground_knots"], 12.3)
        self.assertEqual(row["navigation_status_name"], "under way (engine)")
        self.assertEqual(row["xng_details"]["distress"], "SART")
        self.assertNotIn("private", row["xng_details"])
        self.assertEqual(receiver.snapshot(now=110.0)[0]["xng_details"]["distress"], "SART")

        spoofed_identity = {**message, "body": {**message["body"], "mmsi": 123456789}}
        self.assertEqual(receiver.feed_json(spoofed_identity, received_at=111.0), [])

    def test_expiry_and_capacity_bound_fragment_and_vessel_state(self):
        receiver = AISReceiver(fragment_ttl=4, vessel_ttl=5, max_assemblies=1, max_vessels=1)
        multipart = _type5()
        payload = multipart.split(",", 5)[5].split(",", 1)[0]
        first, second = payload[:38], payload[38:]
        self.assertEqual(receiver.feed_nmea(
            _sentence(first, total=2, number=1, sequence="1"), received_at=90), [])
        # A different assembly evicts the oldest one when the configured bound is hit.
        self.assertEqual(receiver.feed_nmea(
            _sentence(first, total=2, number=1, sequence="2"), received_at=91), [])
        self.assertEqual(len(receiver._assemblies), 1)
        self.assertEqual(receiver.feed_nmea(
            _sentence(second, total=2, number=2, sequence="1", fill=2), received_at=92), [])
        # An expired first fragment cannot be completed by a later fragment.
        self.assertEqual(receiver.feed_nmea(
            _sentence(first, total=2, number=1, sequence="3"), received_at=100), [])
        self.assertEqual(receiver.feed_nmea(
            _sentence(second, total=2, number=2, sequence="3", fill=2), received_at=105), [])
        self.assertEqual(len(receiver._assemblies), 0)

        row, = receiver.feed_nmea(_class_a(), received_at=100)
        self.assertEqual(receiver.feed_nmea(_type5(234567890), received_at=102)[0]["mmsi"], "234567890")
        self.assertEqual(list(receiver._vessels), ["234567890"])
        receiver.feed_nmea(_class_a(), received_at=108)
        self.assertEqual(len(receiver.snapshot(now=108)), 1)
        self.assertEqual(row["mmsi"], "366967102")


if __name__ == "__main__":
    unittest.main()
