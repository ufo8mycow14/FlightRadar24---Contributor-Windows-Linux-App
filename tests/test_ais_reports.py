"""Offline tests for checksum-verified AIS NMEA and AIS-catcher JSON."""
from pathlib import Path
import json
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.ais_reports import AISReceiver
from frw.airframes_upload import encode_payload
from frw.radio_sources import RadioSources, _ProfileWorker, _LineFramer, validate_profile

_ASCII6 = "@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^- !\"#$%&'()*+,-./0123456789:;<=>?"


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


def _frame(message_type, body, identity=123456789, **options):
    payload, fill = _payload(_bits(6, message_type) + '00' + _bits(30, identity) + body)
    return _sentence(payload, fill=fill, **options)


def _weather_frame(kind=8, *, unavailable=False):
    header = _bits(25, 138 * 60000) + _bits(24, (1 << 24) - 34 * 60000) + '1'
    header += _bits(5, 14) + _bits(5, 23) + _bits(6, 17)
    if unavailable:
        readings = [127, 127, 360, 511, 1024, 101, 501, 511, 3, 127, 4001, 3, 255, 360,
                    252, 361, 31, 255, 360, 31, 255, 63, 360, 252, 62, 360, 13, 501, 7, 511, 3]
    else:
        readings = [18, 26, 247, 259, 2048 - 32, 74, 1024 - 57, 216, 1, 128 + 46, 1095, 2, 24, 123,
                    35, 143, 7, 42, 167, 15, 16, 9, 137, 12, 11, 152, 5, 198, 1, 356, 0]
    widths = [7, 7, 9, 9, 11, 7, 10, 9, 2, 8, 12, 2, 8, 9, 8, 9, 5, 8, 9, 5, 8, 6, 9, 8, 6, 9, 4, 10, 3, 9, 2]
    data = header + ''.join(_bits(width, value) for width, value in zip(widths, readings, strict=True)) + '0' * 10
    prefix = {6: '00' + _bits(30, 234567891) + '00', 8: '00', 26: '01'}[kind]
    return _frame(kind, prefix + _bits(10, 1) + _bits(6, 31) + data + ('0' * 20 if kind == 26 else ''), channel='B')


class AISReportTests(unittest.TestCase):
    def test_all_27_message_types_are_json_and_retain_wire_identity(self):
        sizes = [168, 168, 168, 168, 424, 104, 72, 72, 168, 72, 168, 78, 72, 46,
                 88, 96, 80, 168, 312, 72, 272, 168, 160, 160, 56, 80, 96]
        for kind, size in enumerate(sizes, start=1):
            with self.subTest(kind=kind):
                sentence = _frame(kind, '0' * (size - 38), channel='B')
                event, = AISReceiver().feed_nmea(sentence, received_at=1000)
                self.assertEqual(event['message_type'], kind)
                self.assertEqual(event['fields']['msg_type'], kind)
                self.assertEqual(event['mmsi'], '123456789')
                self.assertEqual(event['utc'], '1970-01-01T00:16:40+00:00')
                self.assertEqual(event['channel'], 'B')
                self.assertEqual(event['raw_nmea'], sentence)
                self.assertNotRegex(json.dumps(event, allow_nan=False), 'rssi|ppm|icao')
        for kind in (0, 1, 5, 8, 21, 24, 25, 26, 28, 63):
            self.assertFalse(AISReceiver().feed_nmea(_frame(kind, '0')))

    def test_safety_text_does_not_create_position_or_appear_on_the_next_track(self):
        receiver = AISReceiver()
        for kind, prefix in ((12, '00' + _bits(30, 998877665) + '00'), (14, '00')):
            single = _frame(kind, prefix + _sixbit('TEST MESSAGE', 80))
            payload = single.split(',')[5]
            first = _sentence(payload[:50], total=2, number=1, sequence='7')
            last = _sentence(payload[50:], total=2, number=2, sequence='7', fill=int(single[-4]))
            self.assertEqual(receiver.feed_nmea(first), [])
            event, = receiver.feed_nmea(last)
            self.assertEqual(event['text'], 'TEST MESSAGE')
            self.assertEqual(event['raw_nmea'], first + '\r\n' + last)
            self.assertEqual(event.get('addressed_to'), '998877665' if kind == 12 else None)
        self.assertFalse(receiver.snapshot())
        self.assertNotIn('text', receiver.feed_nmea(_class_a(123456789))[0])

    def test_weather_tide_notices_and_binary_fallback(self):
        for function, offset in ((31, 50), (11, 49)):
            data = '0' * (offset + 16) + _bits(7, 21) + _bits(7, 35) + _bits(9, 123)
            body = '00' + _bits(10, 1) + _bits(6, function) + data.ljust(304, '0')
            event, = AISReceiver().feed_nmea(_frame(8, body))
            self.assertEqual(event['category'], 'Weather')
            self.assertEqual(event['weather']['wind_knots'], 21)
            self.assertEqual(event['weather']['wind_deg'], 123)
            self.assertIn('wave_metres', event['weather'])
            self.assertIn('current_knots', event['weather'])
        for function, offset, width in ((14, 55, 7), (32, 49, 8)):
            data = '0' * (9 + offset + 22) + _bits(9, 245) + _bits(width, 38)
            body = '0' * 34 + _bits(10, 1) + _bits(6, function) + data
            event, = AISReceiver().feed_nmea(_frame(6, body))
            self.assertEqual(event['tide']['windows'][0]['speed_knots'], 3.8)
            self.assertEqual(event['tide']['windows'][0]['direction_deg'], 245)
        notice = '00' + _bits(10, 1) + _bits(6, 13) + _sixbit('TEST CLOSURE', 60) + '0' * 56
        event, = AISReceiver().feed_nmea(_frame(8, notice))
        self.assertEqual(event['closure']['reason'], 'TEST CLOSURE')
        for kind in (6, 8, 25, 26):
            body = {6: '0' * 34, 8: '00', 25: '01', 26: '01'}[kind]
            body += _bits(10, 512) + _bits(6, 12) + '10111101' + ('0' * 20 if kind == 26 else '')
            event, = AISReceiver().feed_nmea(_frame(kind, body))
            self.assertEqual((event['dac'], event['fi'], event['binary_hex']), (512, 12, 'bd'))

    def test_multipart_met_hydro_values_and_unavailable_codes(self):
        for kind in (6, 8, 26):
            with self.subTest(kind=kind):
                single = _weather_frame(kind)
                payload = single.split(',')[5]
                first = _sentence(payload[:31], total=2, number=1, sequence='1', channel='B')
                last = _sentence(payload[31:], total=2, number=2, sequence='1', channel='B', fill=int(single[-4]))
                receiver = AISReceiver()
                self.assertFalse(receiver.feed_nmea(first))
                event, = receiver.feed_nmea(last)
                self.assertEqual(event['binary_bits'], 304)
                self.assertEqual(event['raw_nmea'], first + '\r\n' + last)
                values = event['weather']
                for field, value in {'air_celsius': -3.2, 'water_celsius': 19.8, 'dew_point_celsius': -5.7,
                                     'pressure_hpa': 1015, 'wind_knots': 18, 'gust_deg': 259, 'visibility_nm': 4.6,
                                     'visibility_exceeded': True, 'current_deg': 123, 'current_knots': 2.4,
                                     'current_2_knots': 3.5, 'current_3_depth_metres': 15, 'level_metres': 0.95,
                                     'wave_metres': 1.6, 'swell_deg': 152, 'swell_seconds': 11}.items():
                    self.assertEqual(values[field], value, field)
                self.assertIn('Wind 18 kt', event['summary'])
                self.assertIn('Current 2.4 kt', event['summary'])
                self.assertIn('Waves 1.6 m', event['summary'])
                self.assertEqual(receiver.snapshot(), [])
        missing, = AISReceiver().feed_nmea(_weather_frame(unavailable=True))
        self.assertFalse(missing['weather'])
        self.assertNotIn('0 kt', missing['summary'])

    def test_short_weather_data_is_preserved_as_binary_not_default_readings(self):
        for kind, prefix in ((8, '00'), (25, '01')):
            with self.subTest(kind=kind):
                body = prefix + _bits(10, 1) + _bits(6, 31) + '10101010'
                event, = AISReceiver().feed_nmea(_frame(kind, body))
                self.assertEqual((event['category'], event['binary_hex']), ('Binary', 'aa'))
                self.assertNotIn('weather', event)

    def test_ship_observation_and_area_notices_include_meaningful_summaries(self):
        data = '0' + _sixbit('TEST SITE', 20) + '0' * 49 + _bits(5, 12) + _bits(5, 16) + _bits(6, 37)
        data += _bits(4, 3) + _bits(8, 9) + _bits(7, 77) + _bits(7, 14) + _bits(9, 185)
        data += _bits(9, 213) + _bits(4, 1) + _bits(11, 178) + _bits(10, 165)
        data += _bits(6, 9) + _bits(8, 19) + _bits(9, 225) + _bits(8, 11) + _bits(9, 237) + _bits(6, 11) + '000'
        event, = AISReceiver().feed_nmea(_frame(8, '00' + _bits(10, 1) + _bits(6, 21) + data))
        self.assertEqual((event['weather']['conditions'], event['weather']['visibility_nm']), ('Fog', 0.9))
        self.assertIn('Fog', event['summary'])
        for kind, function, prefix in ((6, 23, '00' + _bits(30, 234567891) + '00'), (8, 22, '00')):
            notice = _bits(10, 88) + _bits(7, 45) + '0' * 20 + _bits(18, 30) + '101' + _sixbit('TEST REPORT', 14)
            event, = AISReceiver().feed_nmea(_frame(kind, prefix + _bits(10, 1) + _bits(6, function) + notice))
            self.assertEqual((event['notice'], event['duration_minutes'], event['linkage']), (45, 30, 88))
            self.assertIn('TEST REPORT', event['summary'])
            if kind == 6:
                self.assertEqual(event['addressed_to'], '234567891')

    def test_static_parts_beacons_and_age(self):
        receiver = AISReceiver()
        receiver.feed_nmea(_frame(24, '00' + _sixbit('TEST SHIP', 20)), received_at=10)
        part = '01' + _bits(8, 70) + '0' * 42 + _sixbit('TEST123', 7) + _bits(9, 24) + '0' * 27
        row, = receiver.feed_nmea(_frame(24, part), received_at=12)
        self.assertEqual((row['name'], row['callsign'], row['to_bow']), ('TEST SHIP', 'TEST123', 24))
        for prefix, label in ((970, 'AIS-SART'), (972, 'MOB'), (974, 'EPIRB-AIS')):
            row, = receiver.feed_nmea(_class_a(prefix * 1000000 + 123456), received_at=20)
            self.assertEqual(row['emergency'], label)
        self.assertTrue(receiver.tracks(620)[0]['position_current'])
        self.assertNotIn('latitude', receiver.tracks(621)[0])

    def test_split_serial_lines_gps_checksum_and_forwarding_boundary(self):
        profile = validate_profile({'protocol': 'ais', 'source': 'serial', 'serial_port': 'COM5', 'ais_gps': True})
        self.assertEqual(profile['baud_rate'], 38400)
        for port, speed in (('/dev/ttyACM0', 4800), ('/dev/ttyUSB0', 115200), ('/dev/cu.usbserial', 38400)):
            self.assertEqual(validate_profile(dict(profile, serial_port=port, baud_rate=speed))['baud_rate'], speed)
        forwarded = []
        with tempfile.TemporaryDirectory() as directory:
            owner = RadioSources(directory, marine_output=lambda source, lines: forwarded.extend(lines))
            worker = _ProfileWorker(owner, profile)
            framer = _LineFramer(worker._consume_line, worker._rejected)
            fix = 'GPRMC,084204,A,3456.0,S,13830.0,E,0.0,0.0,121226,,,'
            lines = [f'${fix}*{_checksum(fix)}', _class_a(), _frame(1, '0' * 130, kind='VDO'), _class_a()[:-2] + 'ZZ']
            packet = ('\r\n'.join(lines) + '\r\n').encode('ascii')
            for index in range(0, len(packet), 7):
                framer.feed(packet[index:index + 7])
            self.assertEqual((worker.accepted, worker.rejected), (3, 1))
            self.assertAlmostEqual(owner.gps_fixes[profile['id']]['longitude'], 138.5)
            self.assertEqual(forwarded, [_class_a()])
            self.assertEqual(len(owner.shipping()['messages']), 2)
            self.assertFalse(owner.snapshot()['messages'])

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
        spoofed_type = {**message, 'body': {**message['body'], 'msg_type': 5}}
        self.assertEqual(receiver.feed_json(spoofed_type, received_at=111.0), [])
        self.assertEqual(receiver.snapshot(now=111)[0]['last_seen'], 110)
        receiver.reset_source('xng-ais')
        self.assertFalse(receiver.tracks(now=111)[0]['position_current'])

    def test_vdo_and_receiver_gps_never_reach_airframes(self):
        sent = []
        with tempfile.TemporaryDirectory() as directory:
            owner = RadioSources(directory, share=sent.append, sharing_enabled=lambda: True)
            profile = validate_profile(dict(protocol='ais', source='serial', serial_port='COM5', share=True, station_id='TEST'))
            worker = _ProfileWorker(owner, profile)
            own = _frame(1, '0' * 130, kind='VDO')
            self.assertTrue(worker._accept_nmea(own, None))
            envelope = dict(device='AIS-catcher', nmea=[own], gps='sensitive', **{'class':'AIS'})
            self.assertTrue(owner._accept(profile, envelope))
            self.assertFalse(sent)
            self.assertTrue(owner._accept(profile, dict(envelope, nmea=[_class_a()])))
            self.assertEqual(len(sent), 1)
            self.assertNotIn('gps', sent[0]['payload'])

    def test_airframes_json_uses_verified_reports_and_excludes_receiver_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            sent = []
            owner = RadioSources(directory, share=sent.append, sharing_enabled=lambda: True)
            profile = validate_profile(dict(protocol='ais', source='serial', serial_port='COM5',
                                            share=True, station_id='TEST'))
            good = _class_a()
            envelope = {'class': 'AIS', 'device': 'AIS-catcher', 'nmea': [good, good[:-2] + 'ZZ'],
                        'gps': 'private fix', 'description': 'private name', 'mmsi': 1, 'type': 27}
            self.assertTrue(owner._accept(profile, envelope))
            outgoing, = sent
            route, encoded = encode_payload(outgoing['protocol'], outgoing['payload'],
                                            station_id=outgoing['station_id'], transport=outgoing['transport'])
            self.assertEqual((route.transport, route.port), ('http-json', 5599))
            batch = json.loads(encoded)
            self.assertEqual(batch['stationid'], 'TEST')
            self.assertNotIn(b'private', encoded)
            self.assertRegex(batch['encodetime'], r'^\d{14}$')
            report, = batch['msgs']
            self.assertEqual((report['type'], report['mmsi'], report['channel']), (1, 366967102, 'A'))
            self.assertEqual(report['nmea'], [good])
            sent.clear()
            self.assertTrue(owner._accept(profile, dict(envelope, rxuxtime=10)))
            self.assertTrue(owner._accept(profile, dict(envelope, rxuxtime=True)))
            self.assertTrue(owner._accept(profile, dict(envelope, nmea=[good, _frame(1, '0' * 130, kind='VDO')])))
            self.assertTrue(owner._accept(dict(profile, share=False), envelope))
            self.assertTrue(owner._accept(dict(profile, station_id=''), envelope))
            self.assertTrue(owner._accept(dict(profile, source='decoder'), envelope))
            self.assertEqual(sent, [])

    def test_airframes_json_reassembled_fragments_and_xng_have_verified_nmea_only(self):
        with tempfile.TemporaryDirectory() as directory:
            sent = []
            owner = RadioSources(directory, share=sent.append, sharing_enabled=lambda: True)
            profile = validate_profile(dict(protocol='ais', source='serial', serial_port='COM5',
                                            share=True, station_id='TEST'))
            source = _type5()
            payload = source.split(',')[5]
            first = _sentence(payload[:40], total=2, number=1, sequence='2')
            second = _sentence(payload[40:], total=2, number=2, sequence='2', fill=int(source[-4]))
            envelope = {'class': 'AIS', 'device': 'AIS-catcher', 'nmea': [first]}
            self.assertFalse(owner._accept(profile, envelope))
            self.assertTrue(owner._accept(profile, dict(envelope, nmea=[second])))
            self.assertEqual(sent.pop()['payload']['msgs'][0]['nmea'], [first, second])
            native = {'mode': 'ais', 'body': {'type': 'ais', 'msg_type': 1, 'mmsi': 366967102,
                      'nmea': [_class_a()], 'details': {'station': 'private name'}}}
            self.assertTrue(owner._accept(profile, native))
            batch = sent.pop()['payload']
            self.assertEqual(batch['msgs'][0]['nmea'], [_class_a()])
            self.assertNotIn('private', str(batch))
            with self.assertRaises(ValueError):
                encode_payload('ais_nmea', _frame(1, '0' * 130, kind='VDO'), station_id='TEST')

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
