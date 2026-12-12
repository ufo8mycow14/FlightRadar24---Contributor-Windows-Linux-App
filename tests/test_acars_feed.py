import json
import unittest
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "work" / "applibs")]
from frw.acars_feed import build_acars_feed
from frw.control import Controller
from frw.datalink_reports import normalize_decoder_message
from frw.radio_sources import RadioSources


class AcarsFeedTests(unittest.TestCase):
    @staticmethod
    def _radio_event(protocol, payload, source_id, timestamp):
        normalized = normalize_decoder_message(protocol, payload, source_id=source_id)
        profile = {"id": source_id, "protocol": protocol, "station_id": ""}
        return RadioSources._normalized_event(profile, normalized, timestamp)

    def test_malformed_sources_and_nonfinite_times_do_not_hide_valid_messages(self):
        valid = dict(id='01', profile_id='test', protocol='acars', received_at=10, text='Valid', timestamp=float('inf'))
        feed = build_acars_feed(dict(profiles=[dict(protocol=[])], messages=[
            dict(valid, protocol={}), dict(valid, received_at=float('nan')), dict(valid, received_at=True), valid]))
        self.assertEqual(feed['total'], 1)
        self.assertFalse(feed['sources'])
        self.assertEqual(feed['messages'][0]['summary'], 'Valid')
        self.assertIsNone(feed['messages'][0]['timestamp'])
        json.dumps(feed, allow_nan=False)

    def test_selects_recent_acars_carriers_and_keeps_exact_text(self):
        snapshot = {
            "profiles": [
                {"id": "acars-1", "name": "Cabin receiver", "protocol": "acars",
                 "source": "decoder", "state": "running", "connected": True,
                 "error": ""},
                {"id": "ais-1", "name": "Marine receiver", "protocol": "ais",
                 "state": "running"},
            ],
            "messages": [
                {"id": "01", "profile_id": "acars-1", "protocol": "vdl2",
                 "timestamp": 199,
                 "received_at": 200, "icao": "A1B2C3", "registration": "N123AB",
                 "flight_number": "UA001", "direction": "downlink",
                 "message_type": "Q0", "text": "  ARRIVAL\n  GATE C24  ",
                 "decoder_data": {"vdl2": {"avlc": {"acars": {"msg_text": "  ARRIVAL\n  GATE C24  "}}}}},
                {"id": "02", "profile_id": "ais-1", "protocol": "ais",
                 "received_at": 300, "text": "not ACARS"},
                {"id": "03", "profile_id": "acars-1", "protocol": "acars",
                 "received_at": 100, "callsign": "UAL001", "text": "Link test mentioned in report",
                 "decoder_data": {"text": "Link test mentioned in report"}},
                {"id": "04", "profile_id": "acars-1", "protocol": "hfdl",
                 "received_at": 90, "message_type": "performance-data",
                 "decoder_data": {"hfdl": {"lpdu": {"hfnpdu": {"flight_id": "UA2"}}}}},
            ],
        }
        feed = build_acars_feed(snapshot)
        self.assertTrue(feed["available"])
        self.assertEqual(feed["total"], 2)
        self.assertEqual([row["id"] for row in feed["messages"]],
                         ["acars-1:01", "acars-1:03"])
        self.assertEqual(feed["messages"][0]["text"], "  ARRIVAL\n  GATE C24  ")
        self.assertEqual(feed["messages"][0]["timestamp"], 199)
        self.assertEqual(feed["messages"][0]["received_at"], 200)
        self.assertEqual(feed["messages"][0]["icao"], "A1B2C3")
        self.assertFalse(feed["messages"][0]["link_test"])
        self.assertFalse(feed["messages"][1]["link_test"])
        self.assertEqual(feed["sources"][0]["name"], "Cabin receiver")

    def test_bounds_results_and_returns_empty_state_without_acars_sources(self):
        snapshot = {"profiles": [], "messages": [
            {"id": str(index), "profile_id": "acars-1", "protocol": "acars",
             "received_at": index, "text": "message"}
            for index in range(5)
        ]}
        feed = build_acars_feed(snapshot, limit=2)
        self.assertFalse(feed["available"])
        self.assertEqual(feed["total"], 5)
        self.assertEqual(feed["limit"], 2)
        self.assertEqual(len(feed["messages"]), 2)
        self.assertEqual(feed["messages"][0]["id"], "acars-1:4")

    def test_actual_decoder_normalisation_keeps_acars_and_excludes_other_hfdl_events(self):
        event = self._radio_event("hfdl", {
            "mode": "hfdl", "timestamp": "2026-12-07T01:02:03Z",
            "body": {"type": "acars", "label": "Q0", "flight": "QF12",
                     "text": "Gate B7"},
        }, "source-1", 200)
        other = self._radio_event("hfdl", {
            "body": {"type": "hfdl", "kind": "performance-data",
                     "details": {"flight": "QF12"}},
        }, "source-1", 201)
        event["id"] = "event-1"
        other["id"] = "event-2"
        event_other = other
        feed = build_acars_feed({
            "profiles": [{"id": "source-1", "name": "HF source",
                           "protocol": "hfdl", "state": "running"}],
            "messages": [event, event_other],
        })
        self.assertEqual(len(feed["messages"]), 1)
        self.assertEqual(feed["messages"][0]["text"], "Gate B7")
        self.assertEqual(feed["messages"][0]["timestamp"], 1796605323)
        self.assertEqual(feed["messages"][0]["received_at"], 200)
        self.assertFalse(feed["messages"][0]["link_test"])
        self.assertNotIn("decoder_payload", event)

    def test_actual_native_vdl2_and_hfdl_records_keep_nested_acars_text(self):
        records = [
            ("vdl2", {"vdl2": {"t": {"sec": 100, "usec": 0},
                                "avlc": {"acars": {"reg": "N123AB", "flight": "UA1",
                                                    "label": "H1", "msg_text": "  ETA 2000  "}}}}),
            ("hfdl", {"hfdl": {"t": {"sec": 101, "usec": 0},
                                "lpdu": {"hfnpdu": {"acars": {"reg": "N456CD", "flight": "QF2",
                                                                  "label": "Q2", "msg_text": "   2002  99/DS KJFK"}}}}}),
        ]
        profiles = []
        events = []
        for index, (protocol, raw) in enumerate(records):
            source_id = f"source-{index}"
            event = self._radio_event(protocol, raw, source_id, 200 + index)
            profiles.append({"id": source_id, "name": protocol.upper(), "protocol": protocol})
            event["id"] = f"event-{index}"
            events.append(event)
        feed = build_acars_feed({"profiles": profiles, "messages": events})
        by_protocol = {message["protocol"]: message for message in feed["messages"]}
        self.assertEqual(by_protocol["vdl2"]["text"], "  ETA 2000  ")
        self.assertEqual(by_protocol["vdl2"]["timestamp"], 100)
        self.assertEqual(by_protocol["vdl2"]["registration"], "N123AB")
        self.assertEqual(by_protocol["hfdl"]["text"], "   2002  99/DS KJFK")
        self.assertEqual(by_protocol["hfdl"]["summary"],
                         "Estimated arrival at KJFK at 20:02 UTC.")

    def test_flat_xng_and_iridium_events_use_production_decoder_data(self):
        cases = [
            ("vdl2", {"body": {"type": "acars", "label": "H1",
                                "text": "Wind 280 at 12 knots"}}),
            ("iridium", {"label": "Q0", "text": ""}),
            ("acars", {"type": "acars", "label": "QF",
                       "details": {"text": "EWR2210ATL"}}),
        ]
        profiles = []
        events = []
        for index, (protocol, payload) in enumerate(cases):
            source_id = f"flat-{index}"
            event = self._radio_event(protocol, payload, source_id, 300 + index)
            profiles.append({"id": source_id, "name": protocol, "protocol": protocol})
            events.append(event)
            self.assertNotIn("decoder_payload", event)
        feed = build_acars_feed({"profiles": profiles, "messages": events})
        by_protocol = {message["protocol"]: message for message in feed["messages"]}
        self.assertEqual(by_protocol["vdl2"]["text"], "Wind 280 at 12 knots")
        self.assertEqual(by_protocol["iridium"]["label"], "Q0")
        self.assertTrue(by_protocol["iridium"]["link_test"])
        self.assertEqual(by_protocol["acars"]["text"], "EWR2210ATL")
        self.assertEqual(by_protocol["acars"]["summary"],
                         "Airborne from EWR at 22:10 UTC, destination ATL.")

    def test_details_text_is_preserved_without_repeating_raw_text_in_summary(self):
        event = self._radio_event("acars", {
            "label": "H1", "details": {"text": "  original details text\n "},
        }, "details-only", 400)
        self.assertEqual(event["text"], "original details text")
        self.assertEqual(event["raw_message_text"], "  original details text\n ")
        feed = build_acars_feed({
            "profiles": [{"id": "details-only", "name": "ACARS", "protocol": "acars"}],
            "messages": [event],
        })
        self.assertEqual(feed["messages"][0]["text"], "  original details text\n ")
        self.assertEqual(feed["messages"][0]["summary"], "")

    def test_documented_q_labels_return_conservative_summaries_and_keep_text(self):
        records = [
            ("Q0", "", "ACARS link test."),
            ("Q2", "   2002  99/DS KJFK", "Estimated arrival at KJFK at 20:02 UTC."),
            ("QF", "EWR2210ATL", "Airborne from EWR at 22:10 UTC, destination ATL."),
        ]
        events = []
        for index, (label, text, _) in enumerate(records):
            event = self._radio_event("acars", {
                "timestamp": 1_700_000_000 + index, "label": label, "text": text,
            }, "vhf-1", 1_700_000_100 + index)
            event["id"] = str(index)
            events.append(event)
        feed = build_acars_feed({
            "profiles": [{"id": "vhf-1", "name": "VHF", "protocol": "acars"}],
            "messages": events,
        })
        by_label = {message["label"]: message for message in feed["messages"]}
        self.assertEqual(by_label["Q0"]["summary"], "ACARS link test.")
        self.assertTrue(by_label["Q0"]["link_test"])
        self.assertEqual(by_label["Q2"]["summary"], records[1][2])
        self.assertEqual(by_label["Q2"]["text"], records[1][1])
        self.assertNotIn("99", by_label["Q2"]["summary"])
        self.assertEqual(by_label["QF"]["summary"], records[2][2])
        self.assertEqual(by_label["QF"]["text"], records[2][1])

    def test_invalid_times_keep_label_and_raw_text_without_expansion(self):
        event = self._radio_event("acars", {
            "label": "QF", "text": "EWR2461ATL",
        }, "vhf-1", 100)
        feed = build_acars_feed({
            "profiles": [{"id": "vhf-1", "name": "VHF", "protocol": "acars"}],
            "messages": [{**event, "id": "bad-time"}],
        })
        message = feed["messages"][0]
        self.assertEqual(message["summary"], "")
        self.assertEqual(message["text"], "EWR2461ATL")

    def test_controller_exposes_the_local_feed_read_route(self):
        class Sources:
            def snapshot(self):
                return {"profiles": [], "messages": []}

        class AirframesService:
            sources = Sources()

        class Receiver:
            settings = SimpleNamespace(value={})

            def airframes_service(self):
                return AirframesService()

        response = Controller(Receiver(), lambda: None).execute("/api/acars/feed")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.data, {
            "available": False, "total": 0, "limit": 250,
            "sources": [], "messages": [],
        })


if __name__ == "__main__":
    unittest.main()
