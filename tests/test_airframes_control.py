"""Controller and loopback contracts for Airframes account and enrichment routes."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch

from frw.control import Controller
from frw.radio_sources import RadioSources, validate_profile
from frw.server import ControlServer


ROOT = Path(__file__).resolve().parents[1]


class _Lookup:
    def __init__(self):
        self.calls = []
        self.flight_calls = []
        self.on_flight = None
        self.result = {"state": "ready", "airframe": {"icao": "A12B34", "tail": "VH-ABC"}}
        self.on_lookup = None

    def lookup_icao(self, icao):
        self.calls.append(icao)
        if self.on_lookup:
            self.on_lookup()
        return self.result

    def cached_icao(self, icao):
        return self.result

    def lookup_current_flight(self, icao, callsign, *, observed_at, tail=None):
        self.flight_calls.append((icao, callsign, observed_at, tail))
        if self.on_flight:
            self.on_flight()
        return {"state": "ready", "source": "Airframes", "flight_number": "XY123",
                "airline": "Example airline", "origin": "YSSY", "destination": "YPAD"}


class _Sources:
    def __init__(self):
        self.match = {"registration": "VH-ABC", "type": "B738", "provider": "Radio source",
                      "received_at": 1_800_000_000.0}
        self.running = False
        self.reserved = set()
        self.match_args = None
        self.message_args = None

    def matches(self, icao, callsign="", registration=""):
        self.match_args = (icao, callsign, registration)
        return self.match

    def messages_for(self, icao, callsign="", registration=""):
        self.message_args = (icao, callsign, registration)
        return [{"icao": icao, "protocol": "acars", "text": f"message {index}"}
                for index in range(25)]

    def reserved_device_aliases(self):
        return set(self.reserved)

    def claimed_devices(self):
        return set(self.reserved)


class _Airframes:
    def __init__(self):
        self.lookup = _Lookup()
        self.sources = _Sources()
        self.enabled = True
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block_query = False
        self.query_args = None
        self.state = {"status": {"running": False}, "sharing": {"state": "stopped"}}
        self.private_key = "airframes-private-test-key"

    def settings(self):
        return {"profiles": [], "catalog": [{"id": "xng", "protocol": "acars"}],
                "settings": {"share_enabled": False, "lookup_enabled": self.enabled,
                             "has_api_key": self.enabled}, **self.state}

    def preferences(self):
        return self.settings()["settings"]

    def snapshot(self):
        return self.state

    def selection_status(self):
        return {"lookup_enabled": self.enabled}

    def configure(self, changes):
        self.query_args = ("configure", changes)
        return self.settings()

    def start(self):
        self.query_args = ("start", {})
        return self.state

    def stop(self):
        self.query_args = ("stop", {})
        return self.state

    def query(self, operation, params):
        self.query_args = (operation, params)
        if self.block_query:
            self.entered.set()
            if not self.release.wait(3):
                raise TimeoutError("test query timed out")
        return {"state": "ready", "operation": operation, "title": "Fixture", "result": {"rows": []}}


class _Receiver:
    def __init__(self):
        self.settings = SimpleNamespace(value={"receiver": "beast-tcp"})
        self._airframes_service = _Airframes()
        self.aircraft = self
        self.thread = None
        self.planefinder = SimpleNamespace(metadata_for=lambda *_args, **_kwargs: None)
        self.details = {"icao": "A12B34", "callsign": "TEST123", "seen": 2.0}
        self.radio_inventory = {"devices": [{"index": "1", "serial": "rtl-01"}],
                                "error": "", "scan_allowed": True}
        self.log = SimpleNamespace(add=lambda *_args: None)

    def airframes_service(self):
        return self._airframes_service

    def radio_devices(self):
        return self.radio_inventory

    def detail(self, icao):
        return dict(self.details) if icao == self.details["icao"] else None


class AirframesControllerRouteTests(unittest.TestCase):
    def setUp(self):
        self.receiver = _Receiver()
        self.controller = Controller(self.receiver, lambda: None)

    def test_local_catalogue_and_account_routes_keep_key_private(self):
        with patch("frw.airframes_catalog.build_opener", side_effect=AssertionError("catalogue must be local")):
            catalogue = self.controller.execute("/api/airframes/catalog")
        self.assertEqual(catalogue.status, 200)
        self.assertTrue(catalogue.data["read_only"])
        self.assertGreater(len(catalogue.data["operations"]), 10)
        account = self.controller.execute("/api/airframes")
        self.assertEqual(account.status, 200)
        self.assertTrue(account.data["settings"]["has_api_key"])
        self.assertNotIn(self.receiver._airframes_service.private_key, json.dumps(account.data))
        self.assertEqual(self.controller.execute("/api/airframes/status").data, self.receiver._airframes_service.state)
        self.assertEqual(self.controller.execute("/api/airframes/devices").data, self.receiver.radio_inventory)

    def test_airframes_settings_and_start_stop_routes_delegate_to_service(self):
        saved = self.controller.execute("/api/airframes", "POST", {"share_enabled": True})
        self.assertEqual(saved.status, 200)
        self.assertEqual(self.receiver._airframes_service.query_args, ("configure", {"share_enabled": True}))
        self.assertEqual(self.controller.execute("/api/airframes/start", "POST", {}).status, 200)
        self.assertEqual(self.receiver._airframes_service.query_args[0], "start")
        self.assertEqual(self.controller.execute("/api/airframes/stop", "POST", {}).status, 200)
        self.assertEqual(self.receiver._airframes_service.query_args[0], "stop")
        self.assertEqual(self.controller.execute("/api/airframes/start", "POST", {"extra": True}).status, 400)

    def test_catalog_query_is_allowlisted_by_service_and_not_blocked_by_operation_lock(self):
        service = self.receiver._airframes_service
        service.block_query = True
        result = []
        worker = threading.Thread(target=lambda: result.append(self.controller.execute(
            "/api/airframes/query", "POST", {"operation": "airframe.icao", "params": {"icao": "A12B34"}})))
        worker.start()
        try:
            self.assertTrue(service.entered.wait(1))
            status = self.controller.execute("/api/airframes/status")
            self.assertEqual(status.status, 200)
            self.assertTrue(worker.is_alive())
        finally:
            service.release.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result[0].status, 200)
        self.assertEqual(service.query_args, ("airframe.icao", {"icao": "A12B34"}))
        self.assertEqual(self.controller.execute("/api/airframes/query", "POST", {"operation": "x"}).status, 400)

    def test_selection_enrichment_has_local_match_and_only_queries_when_enabled(self):
        result = self.controller.execute("/api/aircraft/A12B34/enrichment", "POST", {})
        self.assertEqual(result.status, 200)
        self.assertEqual(result.data["local"]["radio_source"]["registration"], "VH-ABC")
        self.assertEqual(len(result.data["local"]["messages"]), 20)
        self.assertEqual(result.data["local"]["messages"][0]["icao"], "A12B34")
        self.assertEqual(result.data["airframes"]["airframe"]["tail"], "VH-ABC")
        self.assertEqual(result.data["photo_registration"], "VH-ABC")
        self.assertEqual(self.receiver._airframes_service.lookup.calls, ["A12B34"])
        self.assertEqual(self.receiver._airframes_service.sources.match_args[2], "VH-ABC")
        self.assertEqual(self.receiver._airframes_service.sources.message_args[2], "VH-ABC")

        self.receiver._airframes_service.enabled = False
        disabled = self.controller.execute("/api/aircraft/A12B34/enrichment", "POST", {})
        self.assertEqual(disabled.status, 200)
        self.assertEqual(disabled.data["airframes"]["state"], "disabled")
        self.assertIsNone(disabled.data["photo_registration"])
        self.assertEqual(self.receiver._airframes_service.lookup.calls, ["A12B34"])
        self.receiver._airframes_service.enabled = True
        self.receiver.planefinder.metadata_for = lambda *_args, **_kwargs: {"registration": "VH-PF"}
        conflicting = self.controller.execute("/api/aircraft/A12B34/enrichment", "POST", {})
        self.assertTrue(conflicting.data["local"]["registration_conflict"])
        self.assertEqual(self.receiver._airframes_service.sources.match_args[2], "")
        self.assertIsNone(conflicting.data["photo_registration"])

    def test_real_radio_source_tail_only_report_joins_to_current_live_airframes_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            sources = RadioSources(directory, reserved_devices=lambda: ())
            profile = validate_profile({
                "id": "acaf0001-0001", "name": "ACARS", "protocol": "acars",
                "source": "tcp", "host": "127.0.0.1", "port": 30005,
                "station_id": "local-test", "enabled": True, "share": False,
            })
            accepted = sources._accept(profile, {"tail": ".N471XG", "flight": "XG0042",
                                                  "text": "ACARS local report"})
            self.assertTrue(accepted)
            self.receiver._airframes_service.sources = sources
            self.receiver._airframes_service.lookup.result = {
                "state": "ready", "airframe": {"icao": "A12B34", "tail": "N471XG"}}
            result = self.controller.execute("/api/aircraft/A12B34/enrichment", "POST", {})
            self.assertEqual(result.status, 200)
            self.assertEqual(result.data["local"]["radio_source"]["registration"], "N471XG")
            self.assertEqual(result.data["local"]["messages"][0]["registration"], "N471XG")
            self.assertEqual(result.data["photo_registration"], "N471XG")

            sources._accept(profile, {"icao": "A12B34", "callsign": "SAME123",
                                      "registration": "N123AA", "text": "selected flight"})
            sources._accept(profile, {"icao": "B12C34", "callsign": "SAME123",
                                      "registration": "N123BB", "text": "other flight"})
            self.receiver.details["callsign"] = "SAME123"
            self.receiver._airframes_service.enabled = False
            ambiguous = self.controller.execute("/api/aircraft/A12B34/enrichment", "POST", {})
            self.assertIsNone(ambiguous.data["local"]["radio_source"])
            self.assertTrue(all(row.get("icao") != "B12C34" for row in ambiguous.data["local"]["messages"]))

    def test_enrichment_rejects_stale_playback_or_extra_request_fields(self):
        self.receiver.details["seen"] = 61
        self.assertEqual(self.controller.execute("/api/aircraft/A12B34/enrichment", "POST", {}).status, 404)
        self.receiver.details["seen"] = 1
        self.receiver.settings.value["receiver"] = "iq-file"
        self.assertEqual(self.controller.execute("/api/aircraft/A12B34/enrichment", "POST", {}).status, 409)
        self.receiver.settings.value["receiver"] = "beast-tcp"
        self.assertEqual(self.controller.execute("/api/aircraft/A12B34/enrichment", "POST", {"icao": "A12B34"}).status, 400)

    def test_enrichment_rechecks_live_identity_after_external_lookup(self):
        self.receiver._airframes_service.lookup.on_lookup = lambda: self.receiver.details.update(seen=61)
        result = self.controller.execute("/api/aircraft/A12B34/enrichment", "POST", {})
        self.assertEqual(result.status, 409)

    def test_airframes_photo_rechecks_registration_before_fetching_commons(self):
        with patch("frw.control.lookup_aircraft_photos", return_value={"state": "ready", "photos": []}) as photos:
            result = self.controller.execute("/api/aircraft/A12B34/photo", "POST",
                                              {"registration": "VH-ABC", "provider": "airframes"})
        self.assertEqual(result.status, 200)
        photos.assert_called_once_with("VH-ABC")
        self.receiver._airframes_service.lookup.result = {
            "state": "ready", "airframe": {"icao": "A12B34", "tail": "VH-OTHER"}}
        with patch("frw.control.lookup_aircraft_photos") as photos:
            rejected = self.controller.execute("/api/aircraft/A12B34/photo", "POST",
                                               {"registration": "VH-ABC", "provider": "airframes"})
        self.assertEqual(rejected.status, 409)
        photos.assert_not_called()
        self.assertEqual(self.receiver._airframes_service.lookup.calls, [])

    def test_detail_refresh_updates_local_radio_without_provider_lookups(self):
        service = self.receiver._airframes_service
        for _ in range(3):
            detail = self.controller.execute('/api/aircraft/A12B34').data
            self.assertEqual(detail['radio_source']['registration'], 'VH-ABC')
            self.assertEqual(len(detail['radio_messages']), 20)
        self.assertEqual(service.lookup.calls, [])
        self.assertEqual(service.lookup.flight_calls, [])

    def test_selection_fills_gaps_preserving_local_origin_and_flight_number(self):
        service = self.receiver._airframes_service
        service.sources.match.update(flight_number='LOCAL123', origin='YMML')
        self.receiver.details['field_times'] = {'callsign': 42}
        result = self.controller.execute('/api/aircraft/A12B34/enrichment', 'POST', {}).data
        self.assertEqual(service.lookup.flight_calls, [('A12B34', 'TEST123', 42, 'VH-ABC')])
        self.assertEqual(result['flight']['destination'], 'YPAD')
        self.assertIn('Adelaide', result['flight']['destination_name'])
        self.assertNotIn('flight_number', result['flight'])
        self.assertNotIn('origin', result['flight'])
        self.assertEqual(result['local']['radio_source']['origin'], 'YMML')
        service.sources.match.update(airline='Local carrier', destination='YPAD',
                                     departure_time='12:30', arrival_time='14:00')
        complete = self.controller.execute('/api/aircraft/A12B34/enrichment', 'POST', {}).data
        self.assertEqual(complete['flight']['state'], 'local')
        self.assertEqual(len(service.lookup.flight_calls), 1)
        service.sources.match['registration'] = 'VH-OTHER'
        conflict = self.controller.execute('/api/aircraft/A12B34/enrichment', 'POST', {}).data
        self.assertTrue(conflict['local']['registration_conflict'])
        self.assertIsNone(conflict['photo_registration'])
        self.assertEqual(len(service.lookup.flight_calls), 1)

    def test_changed_encounter_discards_slow_flight_lookup(self):
        lookup = self.receiver._airframes_service.lookup
        lookup.on_flight = lambda: self.receiver.details.update(callsign='NEXT123')
        result = self.controller.execute('/api/aircraft/A12B34/enrichment', 'POST', {})
        self.assertEqual(result.status, 409)
        self.assertNotIn('flight', result.data)

    def test_shutdown_stops_additional_radios_before_receiver_and_exit(self):
        order = []
        receiver = SimpleNamespace(
            settings=SimpleNamespace(value={"receiver": "beast-tcp"}),
            feeder=SimpleNamespace(signup_stop=lambda: order.append("signup")),
            stop_radio_sources=lambda: order.append("additional radios"),
            stop=lambda: order.append("main receiver"),
        )
        controller = Controller(receiver, lambda: order.append("shutdown"))
        result = controller.execute("/api/shutdown", "POST", {})
        self.assertEqual(result.status, 200)
        self.assertEqual(order, ["signup", "additional radios", "main receiver", "shutdown"])

    def test_usb_inventory_scans_respect_reserved_aliases_during_worker_transition(self):
        sources = self.receiver._airframes_service.sources
        sources.running = False
        sources.reserved = {"serial:rtl-02"}
        with patch("frw.control.subprocess.run", side_effect=AssertionError("USB scan must be blocked")):
            result = self.controller.devices()
        self.assertFalse(result["scan_allowed"])
        self.assertIn("Stop Airframes radio sources", result["error"])

    def test_loopback_api_requires_authentication_and_new_script_is_allowlisted(self):
        server = ControlServer(("127.0.0.1", 0), self.receiver, ROOT / "src/frw/web")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with self.assertRaises(HTTPError) as denied:
                urlopen(base + "/api/airframes/catalog", timeout=2)
            self.assertEqual(denied.exception.code, 401)
            request = Request(base + "/api/airframes/catalog",
                              headers={"Authorization": "Bearer " + server.token})
            with urlopen(request, timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(json.loads(response.read())["read_only"])
            with urlopen(base + "/airframes-catalog.js", timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertIn(b"AirframesCatalogViews", response.read())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)


if __name__ == "__main__":
    unittest.main()
