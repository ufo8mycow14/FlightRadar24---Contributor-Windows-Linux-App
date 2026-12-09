"""Hardware status never invents GPS or power values for receiver inputs."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frw.receiver_hardware import planefinder_client_dashboard_url, status_for_input


class ReceiverHardwareStatusTests(unittest.TestCase):
    def test_supported_radio_and_stream_inputs_do_not_claim_gps_or_power(self):
        for receiver in ("usb", "beast-tcp", "beast-serial", "avr-tcp",
                         "avr-serial", "sbs-tcp", "sbs-serial", "radarcape-http", "iq-file"):
            with self.subTest(receiver=receiver):
                status = status_for_input(receiver)
                self.assertEqual(status["gps"]["state"], "not_reported")
                self.assertEqual(status["power"]["state"], "not_reported")
                self.assertEqual(status["gps_survey"]["state"], "not_available")

    def test_plane_finder_dashboard_uses_documented_port_and_validates_host(self):
        self.assertEqual(
            planefinder_client_dashboard_url(),
            "http://127.0.0.1:30053",
        )
        self.assertEqual(
            planefinder_client_dashboard_url("pfclient.example"),
            "http://pfclient.example:30053",
        )
        self.assertEqual(
            planefinder_client_dashboard_url("2001:db8::1"),
            "http://[2001:db8::1]:30053",
        )
        for invalid in ("", " ", "http://example.com", "example.com:80",
                        "example.com/path", "user@example.com", "foo..bar",
                        "-bad.example", "bad-.example"):
            with self.subTest(host=invalid), self.assertRaises(ValueError):
                planefinder_client_dashboard_url(invalid)


if __name__ == "__main__":
    unittest.main(verbosity=2)
