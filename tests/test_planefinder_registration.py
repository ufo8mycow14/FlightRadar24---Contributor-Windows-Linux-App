import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from frw.config import ConfigError
from frw.planefinder_registration import RECIPIENT, SUBJECT, registration_draft


class PlaneFinderRegistrationDraftTests(unittest.TestCase):
    def test_creates_local_email_draft_with_software_identity_and_coordinates(self):
        draft = registration_draft(-34.9285, 138.6007)
        parsed = urlsplit(draft)
        fields = parse_qs(parsed.query)

        self.assertEqual(parsed.scheme, 'mailto')
        self.assertEqual(parsed.path, RECIPIENT)
        self.assertEqual(fields['subject'], [SUBJECT])
        self.assertIn('Software: FlightRadar24 for Windows', fields['body'][0])
        self.assertIn('Receiver latitude: -34.928500', fields['body'][0])
        self.assertIn('Receiver longitude: 138.600700', fields['body'][0])
        self.assertIn('Could you please advise how to obtain and link a receiver share code',
                      fields['body'][0])

    def test_accepts_zero_and_boundary_coordinates(self):
        fields = parse_qs(urlsplit(registration_draft(0, -180)).query)
        self.assertIn('Receiver latitude: 0.000000', fields['body'][0])
        self.assertIn('Receiver longitude: -180.000000', fields['body'][0])
        self.assertIn('Receiver latitude: 90.000000',
                      parse_qs(urlsplit(registration_draft(90, 180)).query)['body'][0])

    def test_rejects_invalid_coordinates(self):
        for latitude, longitude in (
            (None, 0), (True, 0), (91, 0), (-90.1, 0),
            (0, 181), (0, float('nan')), (0, float('inf')),
            ('north', 0), (0, None),
        ):
            with self.subTest(latitude=latitude, longitude=longitude):
                with self.assertRaises(ConfigError):
                    registration_draft(latitude, longitude)


if __name__ == '__main__':
    unittest.main()
