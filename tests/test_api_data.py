import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from frw.api_data import ApiDataService, MAX_BUDGET
from frw.api_data_providers import ProviderError


class ApiDataServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.clock = Mock(return_value=1_800_000_000)
        self.providers = Mock()
        self.service = ApiDataService(Path(self.temporary.name), providers=self.providers,
                                      clock=self.clock)

    def tearDown(self):
        self.service.close()
        self.temporary.cleanup()

    def enable(self, name):
        self.service._settings["bounds"] = "-30,-40,130,140"
        self.service._settings["providers"][name]["enabled"] = True
        if name != "opensky":
            self.service._credentials[name] = {"api_key": "test-key"}

    def test_defaults_disable_every_provider_and_bound_budgets(self):
        settings = self.service.settings()
        self.assertEqual(set(settings["providers"]), {"opensky", "flightaware", "planefinder"})
        self.assertTrue(all(not provider["enabled"] for provider in settings["providers"].values()))
        self.assertTrue(all(0 < provider["daily_limit"] <= MAX_BUDGET
                            for provider in settings["providers"].values()))

    def test_manual_route_and_gap_survive_restart_without_fallback(self):
        self.enable('opensky')
        self.service.configure({'providers': {'opensky': {'min_interval_seconds': 90}}})
        self.enable('flightaware')
        self.providers.fetch.return_value = ([], None)
        self.assertEqual(self.service.refresh(provider='opensky')['provider'], 'opensky')
        self.assertFalse(self.service.refresh(provider='opensky')['provider'])
        self.assertEqual(self.providers.fetch.call_count, 1)
        self.assertEqual(self.service.refresh()['provider'], 'flightaware')
        restored = ApiDataService(Path(self.temporary.name), providers=self.providers, clock=self.clock)
        self.addCleanup(restored.close)
        self.assertFalse(restored.refresh(provider='opensky')['provider'])
        self.clock.return_value += 91
        self.assertEqual(restored.refresh(provider='opensky')['provider'], 'opensky')

    def test_successful_request_is_cached_and_charged(self):
        self.enable("opensky")
        self.providers.fetch.return_value = ([{"icao24": "406a9f"}], 399)
        result = self.service.refresh("positions")
        self.assertEqual(result["provider"], "opensky")
        self.assertEqual(self.service.snapshot()["positions"], result)
        self.assertEqual(self.service.settings()["providers"]["opensky"]["used_today"], 1)
        self.providers.fetch.assert_called_once_with("opensky", "positions", bounds="-30,-40,130,140",
                                                     ident="", credentials={"_credential_revision": 0})

    def test_failed_provider_falls_back_and_preserves_cooldown(self):
        self.enable("opensky")
        self.enable("flightaware")
        self.providers.fetch.side_effect = [ProviderError("Quota exhausted", status=429),
                                             ([{"ident": "QFA1"}], None)]
        result = self.service.refresh("positions")
        self.assertEqual(result["provider"], "flightaware")
        self.assertEqual(self.providers.fetch.call_count, 2)
        status = self.service.settings()["providers"]["opensky"]
        self.assertEqual(status["retry_at"], self.clock.return_value + 300)
        self.assertIn("Quota exhausted", status["message"])

    def test_multiday_retry_after_is_respected(self):
        self.enable("opensky")
        self.providers.fetch.side_effect = [ProviderError("Wait", retry_after=172800),
                                             ([{"icao24": "406a9f"}], None)]
        self.enable("flightaware")
        self.service._settings["providers"]["flightaware"]["daily_limit"] = 10
        self.service._settings["providers"]["flightaware"]["monthly_limit"] = 10
        result = self.service.refresh("positions")
        self.assertEqual(result["provider"], "flightaware")
        self.assertEqual(self.service.settings()["providers"]["opensky"]["retry_at"],
                         self.clock.return_value + 172800)

    def test_position_requests_rotate_evenly_between_enabled_providers(self):
        self.enable("opensky")
        self.enable("flightaware")
        for name in ("opensky", "flightaware"):
            self.service._settings["providers"][name]["daily_limit"] = 10
            self.service._settings["providers"][name]["monthly_limit"] = 10
        self.providers.fetch.return_value = ([{"icao24": "406a9f"}], None)
        names = [self.service.refresh("positions")["provider"] for _ in range(4)]
        self.assertEqual(names, ["opensky", "flightaware", "opensky", "flightaware"])
        self.assertEqual(self.service.refresh("positions")["provider"], "opensky")
        self.service.close()
        self.service = ApiDataService(Path(self.temporary.name), providers=self.providers, clock=self.clock)
        self.enable("opensky")
        self.enable("flightaware")
        self.service._settings["providers"]["flightaware"].update(daily_limit=10, monthly_limit=10)
        self.assertEqual(self.service.refresh("positions")["provider"], "flightaware")

    def test_latest_successful_positions_are_retained_per_provider(self):
        self.enable("opensky")
        self.enable("flightaware")
        for name in ("opensky", "flightaware"):
            self.service._settings["providers"][name]["daily_limit"] = 10
            self.service._settings["providers"][name]["monthly_limit"] = 10
        self.providers.fetch.side_effect = [
            ([{"icao": "ABCDEF", "latitude": -34.9}], None),
            ([{"icao": "ABCDEF", "longitude": 138.6}], None),
        ]
        self.service.refresh("positions")
        self.service.refresh("positions")
        retained = self.service.provider_snapshot()["positions"]
        self.assertEqual(set(retained), {"opensky", "flightaware"})
        self.assertEqual(retained["opensky"]["rows"][0]["latitude"], -34.9)
        self.assertEqual(retained["flightaware"]["rows"][0]["longitude"], 138.6)

    def test_daily_and_monthly_caps_skip_exhausted_provider_until_utc_reset(self):
        self.enable("opensky")
        self.enable("flightaware")
        self.service._settings["providers"]["opensky"].update(daily_limit=1, monthly_limit=2)
        self.service._settings["providers"]["flightaware"].update(daily_limit=10, monthly_limit=10)
        self.providers.fetch.return_value = ([], None)
        self.clock.return_value = 1796083200  # 1 December 2026, 00:00 UTC.

        def next_three():
            return [self.service.refresh()["provider"] for _ in range(3)]

        self.assertEqual(next_three(), ["opensky", "flightaware", "flightaware"])
        self.clock.return_value += 86400
        self.assertEqual(next_three(), ["opensky", "flightaware", "flightaware"])
        self.clock.return_value += 86400
        self.assertEqual(next_three(), ["flightaware"] * 3)
        self.clock.return_value += 29 * 86400
        self.assertEqual(self.service.refresh()["provider"], "opensky")
        self.assertEqual(self.service.settings()["providers"]["opensky"]["used_month"], 1)

    def test_slow_provider_does_not_hold_settings_lock_and_stale_reply_is_discarded(self):
        self.service.configure({"bounds": "-30,-40,130,140",
                                "providers": {"opensky": {"enabled": True}}})
        self.providers.fetch.side_effect = lambda *args, **kwargs: (
            entered.set(), release.wait(2), ([{"icao24": "406a9f"}], None))[2]
        entered, release = threading.Event(), threading.Event()
        results = []
        worker = threading.Thread(target=lambda: results.append(self.service.refresh("positions")))
        worker.start()
        self.assertTrue(entered.wait(2))
        self.service.configure({"bounds": "-20,-30,100,110"})
        concurrent = self.service.refresh("positions")
        status = self.service.settings()
        release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(status["bounds"], "-20,-30,100,110")
        self.assertIn("already underway", concurrent["message"])
        self.assertEqual(results[0]["provider"], "")
        self.assertEqual(self.service.snapshot()["positions"]["rows"], [])

    def test_zero_remaining_persists_provider_cooldown(self):
        self.enable("opensky")
        self.providers.fetch.return_value = ([{"icao24": "406a9f"}], 0)
        result = self.service.refresh("positions")
        self.assertEqual(result["provider"], "opensky")
        self.assertGreater(self.service.settings()["providers"]["opensky"]["retry_at"], self.clock.return_value)
        reloaded = ApiDataService(Path(self.temporary.name), providers=self.providers, clock=self.clock)
        self.assertGreater(reloaded.settings()["providers"]["opensky"]["retry_at"], self.clock.return_value)
        reloaded.close()

    def test_flights_skip_opensky_and_require_valid_identifier(self):
        self.enable("opensky")
        self.enable("flightaware")
        self.providers.fetch.return_value = ([{"ident": "QFA1"}], None)
        with self.assertRaises(ValueError):
            self.service.refresh("flights", "invalid space")
        result = self.service.refresh("flights", "qfa1")
        self.assertEqual(result["provider"], "flightaware")
        self.providers.fetch.assert_called_once_with("flightaware", "flights", bounds="-30,-40,130,140",
                                                     ident="QFA1", credentials={"api_key": "test-key"})

    def test_status_read_does_not_issue_requests_and_close_prevents_pulls(self):
        self.enable("opensky")
        self.service.settings()
        self.service.snapshot()
        self.providers.fetch.assert_not_called()
        self.service.close()
        with self.assertRaises(ValueError):
            self.service.refresh("positions")
        self.providers.fetch.assert_not_called()

    def test_invalid_bounds_do_not_leave_refresh_busy(self):
        with self.assertRaises(ValueError):
            self.service.refresh("positions")
        self.service.configure({"bounds": "-30,-40,130,140",
                                "providers": {"opensky": {"enabled": True}}})
        self.providers.fetch.return_value = ([{"icao24": "406a9f"}], None)
        self.assertEqual(self.service.refresh("positions")["provider"], "opensky")
        self.providers.fetch.assert_called_once()

    def test_clock_rollback_never_resets_the_attempt_budget(self):
        self.enable('opensky')
        self.service.configure({'providers': {'opensky': {'daily_limit': 1}}})
        self.providers.fetch.return_value = ([], None)
        self.assertEqual(self.service.refresh()['provider'], 'opensky')
        self.clock.return_value -= 86400
        self.assertFalse(self.service.refresh()['provider'])
        self.clock.return_value += 86400
        self.assertFalse(self.service.refresh()['provider'])
        self.providers.fetch.assert_called_once()
        self.clock.return_value += 86400
        self.assertEqual(self.service.refresh()['provider'], 'opensky')

    def test_invalid_calendar_keys_do_not_reset_the_attempt_budget(self):
        self.enable('opensky')
        self.service.configure({})
        for period, value in (('day', '2026-02-30'), ('month', '2026-12-12'), ('month', '2026-00')):
            with self.subTest(period=period, value=value):
                self.service._usage['opensky'][period]['key'] = value
                self.service._save_usage()
                restored = ApiDataService(self.temporary.name, providers=self.providers, clock=self.clock)
                self.addCleanup(restored.close)
                self.assertFalse(restored.refresh()['provider'])
                self.assertIn('paused', restored.settings()['message'])
                self.providers.fetch.assert_not_called()
                day, month = self.service._period_keys()
                self.service._usage['opensky'][period]['key'] = day if period == 'day' else month

    def test_corrupt_provider_state_cannot_be_partially_loaded_or_silently_replaced(self):
        self.enable('opensky')
        self.service.configure({})
        state_path = self.service._provider_state_path
        state = json.loads(state_path.read_text(encoding='utf-8'))
        state['cursor']['positions'] = 1
        state['providers']['opensky']['message'] = 'uncommitted status'
        state['providers']['planefinder']['retry_at'] = -1
        state_path.write_text(json.dumps(state), encoding='utf-8')
        restored = ApiDataService(self.temporary.name, providers=self.providers, clock=self.clock)
        self.addCleanup(restored.close)
        self.assertEqual(restored._cursor['positions'], 0)
        self.assertNotIn('uncommitted', restored.settings()['providers']['opensky']['message'])
        restored.configure({'interval_seconds': 90})
        self.assertEqual(json.loads(state_path.read_text(encoding='utf-8')), state)
        self.assertFalse(restored.refresh()['provider'])
        self.providers.fetch.assert_not_called()

    def test_unreadable_previous_credentials_are_never_deleted_on_save(self):
        self.service._credentials['opensky'] = {'client_id': 'old-id', 'client_secret': 'old-secret'}
        path = self.service._credentials_path
        path.write_bytes(b'original test blob')
        with patch.object(Path, 'read_bytes', side_effect=PermissionError('locked')):
            with self.assertRaises(PermissionError):
                self.service.configure({'providers': {'opensky': {'credentials': {}}}})
        self.assertTrue(path.exists())
        self.assertEqual(path.read_bytes(), b'original test blob')
        self.assertTrue(self.service.settings()['providers']['opensky']['has_credentials'])

    def test_unreadable_usage_fails_closed(self):
        self.service._usage_error = "unreadable"
        self.enable("opensky")
        result = self.service.refresh("positions")
        self.assertEqual(result["provider"], "")
        self.providers.fetch.assert_not_called()

    def test_unreadable_saved_opensky_credentials_do_not_fall_back_to_anonymous(self):
        self.service._credentials_error = "sealed credential could not be read"
        self.enable("opensky")
        result = self.service.refresh("positions")
        self.assertEqual(result["provider"], "")
        self.assertIn("could not be unlocked", result["message"])
        self.providers.fetch.assert_not_called()

    def test_removing_credentials_disables_provider_and_forgets_cached_token(self):
        self.service._credentials["opensky"] = {"client_id": "old-id", "client_secret": "old-secret"}
        self.service._settings["bounds"] = "-30,-40,130,140"
        self.service._settings["providers"]["opensky"]["enabled"] = True
        self.providers.forget_credentials = Mock()
        configured = self.service.configure({"providers": {"opensky": {"credentials": {}}}})
        self.assertFalse(configured["providers"]["opensky"]["enabled"])
        self.assertFalse(configured["providers"]["opensky"]["has_credentials"])
        self.providers.forget_credentials.assert_called_once_with("opensky", revision=1)
        self.providers.fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
