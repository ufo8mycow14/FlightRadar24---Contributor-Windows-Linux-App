"""Display-only Radarcape snapshot shaping."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.radarcape_display import merge_radarcape_display_rows


class RadarcapeDisplayTests(unittest.TestCase):
    def test_fresh_snapshot_rows_keep_source_age_and_position_provenance(self):
        source = {
            "hex": "ABCDEF",
            "callsign": "RADAR1",
            "latitude": 51.5,
            "longitude": -0.12,
            "altitude_ft": 32000,
            "ground_speed_knots": 450,
            "track_deg": 271,
            "vertical_rate_fpm": -640,
            "squawk": "4321",
            "last_seen": 990,
            "seen": 10,
            "position_source": "Jetvision MLAT",
        }

        rows = merge_radarcape_display_rows([], {"aircraft": [source]}, now=1000)

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["icao"], "ABCDEF")
        self.assertEqual(row["source"], "radarcape-http")
        self.assertEqual(row["seen"], 10)
        self.assertEqual(row["latitude"], 51.5)
        self.assertEqual(row["altitude"], 32000)
        self.assertEqual(row["groundspeed"], 450)
        self.assertEqual(row["field_sources"]["latitude"], "Jetvision MLAT")
        self.assertEqual(row["field_times"]["latitude"], 990)
        self.assertNotIn("source", source)

    def test_position_age_uses_snapshot_clock_not_aircraft_report_clock(self):
        source = {
            "hex": "ABCDEF", "latitude": 51.5, "longitude": -0.12,
            "last_seen": 970, "seen": 30, "position_age_seconds": 2.5,
        }
        row, = merge_radarcape_display_rows(
            [], {"updated_at": 1000, "aircraft": [source]}, now=1005,
        )

        # Aircraft report is 30 seconds old, but its position was observed 2.5
        # seconds before this snapshot. Do not subtract lla from uti/last_seen.
        self.assertEqual(row["seen"], 30)
        self.assertEqual(row["field_times"]["latitude"], 997.5)
        self.assertEqual(row["field_ages"]["latitude"], 7.5)
        self.assertEqual(row["position_time"], 997.5)

    def test_expired_or_invalid_snapshots_are_not_displayed(self):
        records = [
            {"hex": "ABCDEF", "last_seen": 939},
            {"hex": "123456", "last_seen": 1010},
            {"hex": "invalid", "last_seen": 995},
            {"hex": "654321", "last_seen": True},
        ]

        self.assertEqual(
            merge_radarcape_display_rows([], {"aircraft": records}, now=1000),
            [],
        )

    def test_local_row_wins_and_both_input_sets_remain_unmodified(self):
        local = [{"icao": "ABCDEF", "callsign": "LOCAL", "latitude": 1.0}]
        source = {"hex": "ABCDEF", "callsign": "RADAR", "latitude": 2.0,
                  "last_seen": 999}
        rows = merge_radarcape_display_rows(local, {"aircraft": [source]}, now=1000)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["callsign"], "LOCAL")
        self.assertEqual(rows[0]["latitude"], 1.0)
        self.assertEqual(rows[0]["radarcape_data"]["callsign"], "RADAR")
        self.assertNotIn("radarcape_data", local[0])
        self.assertNotIn("icao", source)

    def test_identity_without_position_or_aircraft_time_stays_positionless(self):
        row, = merge_radarcape_display_rows(
            [], {"updated_at": 1000, "aircraft": [
                {"icao": "ABCDEF", "callsign": "RADAR", "age_seconds": None,
                 "position_age_seconds": None, "latitude": None, "longitude": None},
            ]}, now=1000,
        )

        self.assertEqual(row["callsign"], "RADAR")
        self.assertIsNone(row["seen"])
        self.assertNotIn("latitude", row)
        self.assertNotIn("longitude", row)
        self.assertEqual(row["snapshot_received_at"], 1000)


if __name__ == "__main__":
    unittest.main()
