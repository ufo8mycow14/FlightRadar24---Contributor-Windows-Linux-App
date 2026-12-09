"""Decoder JSON records retain messages without guessing aircraft identities."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.datalink_reports import normalize_decoder_message, parse_decoder_line


class DatalinkReportTests(unittest.TestCase):
    def test_acarsdec_json_sample_normalises_registration_and_keeps_flight_distinct(self):
        record = {
            "timestamp": 1516206744.1849549, "channel": 2, "freq": 130.025,
            "level": -22, "error": 0, "mode": "2", "label": "H1",
            "block_id": "6", "ack": False, "tail": ".N842UA",
            "flight": "UA1412", "msgno": "D04G", "text": " report ",
            "end": True, "station_id": "not an aircraft identifier",
        }
        result = parse_decoder_line("acars", __import__("json").dumps(record), source_id="acars-1")
        self.assertEqual(result["timestamp"], 1516206744.1849549)
        self.assertEqual(result["registration"], "N842UA")
        self.assertEqual(result["aircraft_id"], "N842UA")
        self.assertIsNone(result["icao"])
        self.assertIsNone(result["callsign"])
        self.assertEqual(result["flight_number"], "UA1412")
        self.assertEqual(result["text"], "report")
        self.assertEqual(result["source_id"], "acars-1")
        self.assertNotIn("station_id", result["decoder_payload"])
        self.assertEqual(result["native_payload"]["tail"], ".N842UA")
        self.assertNotIn("station_id", result["native_payload"])

    def test_xng_0351_acars_envelope_normalises_body_and_preserves_units(self):
        # Captured from the pinned xng 0.35.1 `selftest --json` vector.
        record = {
            "mode": "acars_poa", "timestamp": "2026-12-07T01:02:03Z",
            "frequency_hz": 131550000,
            "signal": {"rssi_db": -18.4, "snr_db": 14.2},
            "decode": {"crc_ok": True},
            "body": {
                "type": "acars", "mode": "2", "tail": "N471XG",
                "label": "Q0", "block_id": "5", "flight": "XG0042",
                "msg_num": "M00A", "text": "XNG SELFTEST 0",
                "more_to_come": False,
            },
            "raw": {"must_not_be_forwarded": True}, "source": {"private": "metadata"},
        }
        result = normalize_decoder_message("acars", record, source_id="xng-1")
        self.assertEqual(result["timestamp"], 1796605323.0)
        self.assertEqual(result["registration"], "N471XG")
        self.assertEqual(result["flight_number"], "XG0042")
        self.assertEqual(result["message_type"], "Q0")
        self.assertEqual(result["text"], "XNG SELFTEST 0")
        self.assertEqual(result["decoder_payload"]["frequency_hz"], 131550000)
        self.assertEqual(result["decoder_payload"]["msg_num"], "M00A")
        self.assertEqual(result["decoder_payload"]["signal_rssi_db"], -18.4)
        self.assertEqual(result["decoder_payload"]["signal_snr_db"], 14.2)
        self.assertTrue(result["decoder_payload"]["crc_ok"])
        self.assertNotIn("raw", result["decoder_payload"])
        self.assertNotIn("source", result["decoder_payload"])

    def test_xng_acars_core_is_shared_by_vdl2_hfdl_and_aero_carriers(self):
        record = {
            "mode": "hfdl", "timestamp": "2026-12-07T01:02:03Z",
            "frequency_hz": 8927000,
            "body": {
                "type": "acars", "mode": "2", "tail": "N471XG",
                "label": "Q0", "flight": "XG0042", "msg_num": "M00A",
                "text": "carrier-independent ACARS body", "more_to_come": False,
            },
        }
        for protocol in ("vdl2", "hfdl", "aero_l", "aero_c"):
            with self.subTest(protocol=protocol):
                result = normalize_decoder_message(protocol, record)
                self.assertEqual(result["registration"], "N471XG")
                self.assertEqual(result["flight_number"], "XG0042")
                self.assertEqual(result["text"], "carrier-independent ACARS body")
                self.assertEqual(result["decoder_payload"]["carrier_mode"], "hfdl")
                self.assertEqual(result["decoder_payload"]["frequency_hz"], 8927000)

    def test_xng_vdl2_non_acars_body_is_retained_without_promoting_avlc_source(self):
        result = normalize_decoder_message("vdl2", {
            "mode": "vdl2", "timestamp": "2026-12-07T07:38:50Z",
            "frequency_hz": 136975000, "decode": {"crc_ok": True},
            "body": {
                "type": "vdl2", "kind": "xid",
                "details": {
                    "dst": 0x123456, "src": 0x654321,
                    "control": {"kind": "Unnumbered", "name": "XID"},
                    "params": {"acars": True}, "info_hex": "0102", "info_len": 2,
                },
            },
        })
        self.assertEqual(result["message_type"], "xid")
        self.assertIsNone(result["aircraft_id"])
        self.assertEqual(result["decoder_payload"]["details"]["src"], 0x654321)
        self.assertEqual(result["decoder_payload"]["frequency_hz"], 136975000)
        self.assertTrue(result["decoder_payload"]["crc_ok"])

    def test_xng_hfdl_performance_event_maps_verified_flight_position_and_direction(self):
        result = normalize_decoder_message("hfdl", {
            "mode": "hfdl", "timestamp": "2026-12-07T07:38:50Z",
            "frequency_hz": 8927000,
            "body": {
                "type": "hfdl", "kind": "performance-data",
                "details": {
                    "flight": "QF0012", "lat": -33.9, "lon": 151.2,
                    "who": {"dir": "downlink", "gs_id": 7,
                            "aircraft_id": 9, "icao": "A1B2C3"},
                },
            },
        })
        self.assertEqual(result["message_type"], "performance-data")
        self.assertEqual(result["direction"], "downlink")
        self.assertEqual(result["icao"], "A1B2C3")
        self.assertEqual(result["flight_number"], "QF0012")
        self.assertEqual(result["position"], {"latitude": -33.9, "longitude": 151.2})

        uplink = normalize_decoder_message("hfdl", {
            "body": {
                "type": "hfdl", "kind": "performance-data",
                "details": {
                    "flight": "QF0012", "icao": "A1B2C3",
                    "who": {"dir": "uplink"},
                },
            },
        })
        self.assertEqual(uplink["direction"], "uplink")
        self.assertIsNone(uplink["icao"])
        self.assertIsNone(uplink["aircraft_id"])

    def test_xng_aero_non_acars_event_keeps_details_without_treating_aes_as_icao(self):
        result = normalize_decoder_message("aero_l", {
            "mode": "aero_l", "timestamp": "2026-12-07T07:38:50Z",
            "frequency_hz": 1546000000,
            "body": {
                "type": "aero", "kind": "call-announcement",
                "details": {
                    "su_type": "call-announcement", "aes_id": "76CCA9",
                    "ges_id": 144, "channel": "p-channel", "line_bit_rate": 1200,
                },
            },
        })
        self.assertEqual(result["message_type"], "call-announcement")
        self.assertIsNone(result["icao"])
        self.assertIsNone(result["aircraft_id"])
        self.assertEqual(result["decoder_payload"]["details"]["aes_id"], "76CCA9")

    def test_xng_non_acars_metrics_and_nested_payloads_are_bounded(self):
        result = normalize_decoder_message("aprs", {
            "mode": "aprs", "timestamp": "2026-12-07T07:38:50Z",
            "frequency_hz": 144390000,
            "signal": {"rssi_db": -30.0, "freq_skew_hz": 12.5},
            "decode": {"crc_ok": True, "fec_corrected": 2},
            "body": {"type": "aprs", "kind": "position", "details": {"path": ["WIDE1-1"]}},
            "raw": "hidden",
        })
        self.assertEqual(result["message_type"], "position")
        self.assertEqual(result["decoder_payload"]["signal_freq_skew_hz"], 12.5)
        self.assertEqual(result["decoder_payload"]["fec_corrected"], 2)
        self.assertEqual(result["decoder_payload"]["details"]["path"], ["WIDE1-1"])
        self.assertNotIn("raw", result["decoder_payload"])

    def test_xng_ancillary_civilian_modes_have_local_summaries_not_aircraft_matches(self):
        cases = {
            "std_c": {
                "type": "std_c", "name": "SafetyNET", "text": "GALE WARNING",
                "details": {"service": "SafetyNET", "priority": "distress"},
            },
            "sarsat": {
                "type": "sarsat", "kind": "aircraft_address",
                "details": {
                    "message_type": "Standard Location (Long)", "hex_id": "ABC123",
                    "country_code": 227, "protocol_type": "Aircraft Address",
                    "aircraft_24bit_address_hex": "A1B2C3",
                    "position": {"latitude": -33.9, "longitude": 151.2},
                },
            },
            "dsc": {
                "type": "dsc", "kind": "distress",
                "details": {"from": "503123456", "to": "ALL SHIPS",
                             "nature": "Fire", "position": "12° 34' N, 045° 67' W"},
            },
            "navtex": {
                "type": "navtex", "kind": "D",
                "details": {"station": "A", "subject_category": "Search and rescue information",
                             "message_number": 12, "text": "DISTRESS ALERT"},
            },
            "ads_l": {
                "type": "ad_sl", "kind": "iconspicuity",
                "details": {"address": "ABC123", "latitude_deg": -33.9,
                             "longitude_deg": 151.2, "ground_speed_mps": 30.0,
                             "altitude_hae_m": 1250, "vertical_rate_mps": -1.0,
                             "ground_track_deg": 180.0, "flight_state_name": "airborne"},
            },
            "vdes": {
                "type": "vdes", "kind": "addressed",
                "details": {"source_mmsi": 503123456, "dac": 1, "fid": 2,
                             "application": "weather"},
            },
            "dme": {
                "type": "dme", "kind": "ident",
                "details": {"ident": "KRN", "morse": "-.- .-. -. ",
                             "ident_rate_hz": 30.0, "spacing_us": 1000,
                             "paired_vhf_hz": 113000000},
            },
            "vor": {
                "type": "navaid", "kind": "vor", "ident": "SYD",
                "details": {"status": "normal", "vor": {"radial_deg": 123.4}},
            },
            "ils": {
                "type": "navaid", "kind": "localizer", "ident": "YSSY",
                "details": {"status": "normal", "ils": [{"ddm": 0.03,
                             "ddm_ua": 29.0, "sdm_pct": 40.0}]},
            },
            "aprs": {
                "type": "aprs", "kind": "position",
                "details": {"source": "N0CALL-7", "dest": "APRS",
                             "lat": 49.058333, "lon": -72.029167,
                             "comment": "terrestrial report"},
            },
            "eot": {
                "type": "eot", "kind": "hot",
                "details": {"unit_addr": 81234, "battery_condition_text": "OK",
                             "pressure_psi": 75, "battery_charge_pct": 87,
                             "motion": 1, "marker_light": 1},
            },
            "time": {
                "type": "time", "station": "CHU",
                "details": {"utc": "2026-12-07T07:38:50Z", "year": 2026,
                             "day_of_year": 341, "dut1_s": 0.1,
                             "valid": True, "sync_confidence": 0.99},
            },
        }
        for protocol, body in cases.items():
            with self.subTest(protocol=protocol):
                result = normalize_decoder_message(protocol, {
                    "mode": protocol, "timestamp": "2026-12-07T07:38:50Z",
                    "frequency_hz": 145000000, "body": body,
                })
                self.assertIsNotNone(result["text"])
                self.assertIsNone(result["aircraft_id"])
                if protocol == "sarsat":
                    self.assertEqual(result["position"],
                                     {"latitude": -33.9, "longitude": 151.2})
                    self.assertIn("beacon ID ABC123", result["text"])
                elif protocol == "ads_l":
                    self.assertEqual(result["position"],
                                     {"latitude": -33.9, "longitude": 151.2})
                    self.assertIn("ground speed 30 m/s", result["text"])
                    self.assertIn("altitude 1250 m HAE", result["text"])
                elif protocol == "vor":
                    self.assertIn("radial 123.4 degrees", result["text"])
                elif protocol == "ils":
                    self.assertIn("DDM 0.03", result["text"])
                    self.assertIn("SDM 40 %", result["text"])
                elif protocol == "eot":
                    self.assertIn("brake-pipe pressure 75 psig", result["text"])
                    self.assertIn("battery charge 87 %", result["text"])

    def test_native_vdl2_and_hfdl_provider_envelopes_keep_nested_wire_fields(self):
        vdl2 = normalize_decoder_message("vdl2", {
            "timestamp": "2026-12-07T07:38:50Z",
            "vdl2": {
                "t": {"sec": 1796605323, "usec": 0},
                "station": "foreign-station", "freq": 136975000,
                "avlc": {"src": {"addr": "0468D2", "type": "Aircraft"},
                          "dst": {"type": "Ground station"},
                          "acars": {"reg": ".HB-IJW", "flight": "LX072K",
                                    "msg_num": "M06", "msg_text": "VDL report",
                                    "label": "B9"}},
                "app": {"name": "dumpvdl2", "ver": "2.6.0"},
            },
            "raw": "not forwarded", "source": {"password": "not forwarded"},
        })
        self.assertEqual(vdl2["native_payload"]["vdl2"]["freq"], 136975000)
        self.assertEqual(vdl2["timestamp"], 1796605323)
        self.assertEqual(vdl2["native_payload"]["vdl2"]["avlc"]["src"]["addr"], "0468D2")
        self.assertEqual(vdl2["registration"], "HB-IJW")
        self.assertEqual(vdl2["direction"], "downlink")
        self.assertEqual(vdl2["text"], "VDL report")
        self.assertNotIn("station", vdl2["native_payload"]["vdl2"])
        self.assertNotIn("raw", vdl2["native_payload"])
        self.assertNotIn("source", vdl2["native_payload"])

        hfdl = normalize_decoder_message("hfdl", {
            "timestamp": "2026-12-07T07:38:50Z",
            "hfdl": {
                "t": {"sec": 1796605323, "usec": 500000},
                "station": "foreign-station", "freq": 8927000,
                "lpdu": {"src": {"type": "Aircraft", "id": 56},
                         "ac_info": {"icao": "A1B2C3"},
                         "dst": {"type": "Ground station", "id": 7},
                         "hfnpdu": {"acars": {"reg": ".N12345", "flight": "UA0001",
                                                "msg_text": "HF report"}}},
            },
            "raw": "not forwarded",
        })
        self.assertEqual(hfdl["native_payload"]["hfdl"]["freq"], 8927000)
        self.assertEqual(hfdl["timestamp"], 1796605323.5)
        self.assertEqual(hfdl["native_payload"]["hfdl"]["lpdu"]["ac_info"]["icao"], "A1B2C3")
        self.assertEqual(hfdl["icao"], "A1B2C3")
        self.assertEqual(hfdl["direction"], "downlink")
        self.assertEqual(hfdl["registration"], "N12345")
        self.assertEqual(hfdl["flight_number"], "UA0001")
        self.assertEqual(hfdl["text"], "HF report")
        self.assertNotIn("station", hfdl["native_payload"]["hfdl"])

    def test_native_jaero_jdump_structure_is_preserved_without_station_attribution(self):
        result = normalize_decoder_message("aero_l", {
            "app": {"name": "xng", "ver": "0.35.1"},
            "t": {"sec": 1796605323, "usec": 123000},
            "isu": {
                "src": {"type": "Aircraft Earth Station", "addr": "76CCA9"},
                "dst": {"type": "Ground Earth Station", "addr": "90"},
                "acars": {"mode": "2", "label": "Q0", "reg": "N123AB",
                          "flight": "QF123", "msg_text": "hello"},
            },
            "station": "foreign-station",
        })
        self.assertEqual(result["native_payload"]["isu"]["acars"]["msg_text"], "hello")
        self.assertEqual(result["native_payload"]["t"]["sec"], 1796605323)
        self.assertNotIn("station", result["native_payload"])
        self.assertAlmostEqual(result["timestamp"], 1796605323.123)
        self.assertEqual(result["registration"], "N123AB")
        self.assertEqual(result["flight_number"], "QF123")
        self.assertEqual(result["direction"], "downlink")

    def test_vdl2_uses_icao_not_destination_address(self):
        result = normalize_decoder_message("vdl2", {
            "timestamp": 1_700_000_000, "icao": 0xA12345, "toaddr": 0xABCDEF,
            "tail": "VHABC", "flight": "QF123", "label": "H1", "text": "message",
        })
        self.assertEqual(result["icao"], "A12345")
        self.assertEqual(result["aircraft_id"], "A12345")
        self.assertEqual(result["registration"], "VHABC")
        self.assertEqual(result["decoder_payload"]["toaddr"], 0xABCDEF)

    def test_explicit_uplink_cannot_create_an_aircraft_match_from_any_address(self):
        result = normalize_decoder_message("vdl2", {
            "timestamp": 1_700_000_000, "direction": "ground-to-air",
            "icao": "A12345", "toaddr": 0xABCDEF, "tail": ".N842UA",
            "flight": "UA1412", "text": "uplink",
        })
        self.assertEqual(result["direction"], "uplink")
        self.assertIsNone(result["icao"])
        self.assertIsNone(result["registration"])
        self.assertIsNone(result["aircraft_id"])
        self.assertEqual(result["text"], "uplink")

    def test_messages_without_identifiers_remain_visible(self):
        for protocol in ("acars", "vdl2", "hfdl", "jaero", "inmarsat_acars",
                         "inmarsat_adsc", "aero", "aero_l", "aero_c", "std_c",
                         "iridium", "ais", "aprs", "time", "eot", "satdump"):
            with self.subTest(protocol=protocol):
                result = normalize_decoder_message(protocol, {
                    "timestamp": "2026-10-04T17:33:03.123Z",
                    "text": "received message", "label": "Q0",
                })
                self.assertIsNotNone(result)
                self.assertEqual(result["text"], "received message")
                self.assertIsNone(result["aircraft_id"])
                self.assertIsNone(result["position"])

    def test_hfdl_envelope_keeps_the_nested_received_message(self):
        result = normalize_decoder_message("hfdl", {
            "station": "station-1",
            "hfdl": {
                "timestamp": 1_700_000_000,
                "icao": "A12345",
                "text": "HFDL message",
                "direction": "downlink",
            },
        })
        self.assertEqual(result["icao"], "A12345")
        self.assertEqual(result["text"], "HFDL message")
        self.assertEqual(result["direction"], "downlink")

    def test_untrusted_identity_timestamp_and_position_values_are_ignored(self):
        result = normalize_decoder_message("vdl2", {
            "timestamp": True, "icao": "QF1234", "toaddr": "A12345",
            "tail": ".?", "callsign": ["QFA1"], "latitude": 91, "longitude": 0,
            "text": "bad\x00value",
        })
        self.assertIsNone(result["timestamp"])
        self.assertIsNone(result["icao"])
        self.assertIsNone(result["aircraft_id"])
        self.assertIsNone(result["position"])
        self.assertEqual(result["text"], "bad value")

    def test_iso_timestamp_requires_a_timezone(self):
        utc = normalize_decoder_message("acars", {"timestamp": "2026-10-04T17:33:03Z"})
        naive = normalize_decoder_message("acars", {"timestamp": "2026-10-04T17:33:03"})
        self.assertEqual(utc["timestamp"], 1791135183.0)
        self.assertIsNone(naive["timestamp"])

    def test_invalid_json_oversize_lines_and_unknown_protocols_are_dropped(self):
        self.assertIsNone(parse_decoder_line("acars", "{bad json"))
        self.assertIsNone(parse_decoder_line("acars", b"{" + b"x" * 65536))
        self.assertIsNone(normalize_decoder_message("adsb", {}))
        self.assertIsNone(normalize_decoder_message("acars", ["not", "a", "record"]))


if __name__ == "__main__":
    unittest.main()
