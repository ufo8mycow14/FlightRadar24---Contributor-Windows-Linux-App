import json
import threading
import unittest
from unittest.mock import MagicMock, Mock

from frw.responsewatch_feed import ResponseWatchFeedPublisher, build_sa_feed_snapshot


class FeedContractTests(unittest.TestCase):
    def test_local_fields_use_explicit_units_and_exclude_expired_tracks(self):
        row = dict(icao='AA1234', latitude=-34.5, longitude=138.5, altitude=8500,
                   groundspeed=198, vertical_rate=-500, seen=3, trail=[[-34, 139], [40, 0]],
                   planefinder={'type': 'Example', 'secret': 'NOT-FOR-EXPORT'})
        track = dict(id='demo', latitude=-34.5, longitude=138.5, altitude_m=1000, heading_deg=272)
        raw = {'aircraft':[row, dict(row, longitude=0), {}, None], 'messages_per_second':float('nan'),
               'flarm':{'tracks':[track, dict(track, expires_at=100), dict(track, expires_at=101)]}}
        result = build_sa_feed_snapshot(raw, now_ts=100)
        self.assertNotIn('NOT-FOR-EXPORT', json.dumps(result, allow_nan=False))
        self.assertEqual(result['stats']['withoutCoordinates'], 1)
        aircraft, = result['aircraft']
        self.assertEqual(aircraft['trail'], [[-34, 139]])
        self.assertEqual(aircraft['altitude_ft'], 8500)
        self.assertEqual(aircraft['groundspeed_kt'], 198)
        self.assertEqual(aircraft['vertical_rate_fpm'], -500)
        self.assertEqual(aircraft['flow'], 'arrival')
        self.assertEqual(aircraft['seen_s'], 3)
        nearby, = result['flarmTracks']
        self.assertEqual(nearby['altitude_ft'], 3280.8)
        self.assertEqual(nearby['track'], 272)

    def test_no_network_by_default_and_outgoing_body_omits_station_and_flarm(self):
        client = MagicMock()
        client.return_value.__enter__.return_value.status = 202
        publisher = ResponseWatchFeedPublisher('https://example.invalid')
        self.assertFalse(publisher.push_once({}, opener=client))
        client.assert_not_called()
        enabled = ResponseWatchFeedPublisher('https://example.invalid', enabled=True)
        snapshot = {'station':{'latitude':-34}, 'flarmTracks':[{'id':'example'}], 'stats':{'flarmTracks':1}}
        self.assertTrue(enabled.push_once(snapshot, opener=client))
        request = client.call_args.args[0]
        sent = json.loads(request.data)
        self.assertIsNone(sent['station'])
        self.assertEqual(sent['flarmTracks'], [])
        self.assertEqual(sent['stats']['flarmTracks'], 0)
        self.assertIsNotNone(snapshot['station'])
        self.assertEqual(snapshot['stats']['flarmTracks'], 1)

    def test_provider_failure_and_serialisation_do_not_expose_private_data(self):
        client = Mock(side_effect=OSError('sensitive'))
        sender = ResponseWatchFeedPublisher('https://example.invalid', enabled=True)
        self.assertFalse(sender.push_once({'value':float('inf')}, opener=client))
        client.assert_not_called()
        self.assertFalse(sender.push_once({}, opener=client))
        self.assertNotIn('sensitive', sender.last_error)
        self.assertTrue(sender.last_error)

    def test_restart_observes_new_events_without_running_duplicate_workers(self):
        sender = ResponseWatchFeedPublisher('https://example.invalid', enabled=True)
        for attempt in range(2):
            received = threading.Event()
            try:
                sender.start(received.set)
                self.assertTrue(received.wait(1), attempt)
                worker = sender._thread
                sender.start(received.set)
                self.assertIs(sender._thread, worker)
            finally:
                sender.stop()
