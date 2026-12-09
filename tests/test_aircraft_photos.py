import json
import copy
import sys
import unittest
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from frw import aircraft_photos as photos


def png(width=320, height=200):
    return (b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" +
            width.to_bytes(4, "big") + height.to_bytes(4, "big") +
            b"\x08\x02\0\0\0" + b"\0\0\0\0IEND\xaeB`\x82")


class Response:
    def __init__(self, data, content_type):
        self.data = data
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self.headers["Content-Length"] = str(len(data))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return self.data[:size]


def api_result(description="Qantas aircraft VH-OQA", categories="Aircraft of Qantas"):
    metadata = {
        "ImageDescription": {"value": description},
        "Categories": {"value": categories},
        "Artist": {"value": "<a href=\"https://commons.wikimedia.org/wiki/User:Photographer\">Photographer</a>"},
        "LicenseShortName": {"value": "CC BY-SA 4.0"},
        "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
    }
    return json.dumps({"query": {"pages": {"1": {
        "ns": 6, "index": 1, "title": "File:VH-OQA.jpg",
        "imageinfo": [{"descriptionurl": "https://commons.wikimedia.org/wiki/File:VH-OQA.jpg",
                        "thumburl": "https://upload.wikimedia.org/thumb/aircraft.jpg",
                        "extmetadata": metadata}],
    }}}}).encode()


def fake_opener(api_data=None, image_data=None):
    calls = []

    def open(request, timeout):
        calls.append(request.full_url)
        if request.full_url.startswith("https://commons.wikimedia.org/w/api.php"):
            return Response(api_data if api_data is not None else api_result(), "application/json")
        return Response(image_data if image_data is not None else png(), "image/png")

    return open, calls


class AircraftPhotosTests(unittest.TestCase):
    def setUp(self):
        photos._CACHE.clear()

    def test_exact_registration_returns_credited_inline_photo_and_file_page(self):
        opener, calls = fake_opener()
        result = photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)
        self.assertEqual(result["state"], "ready")
        photo = result["photos"][0]
        self.assertTrue(photo["image_data_url"].startswith("data:image/png;base64,"))
        self.assertEqual(photo["photo_url"], "https://commons.wikimedia.org/wiki/File:VH-OQA.jpg")
        self.assertEqual(photo["author"], "Photographer")
        self.assertTrue(photo["author_url"].endswith("/User:Photographer"))
        self.assertEqual(photo["license_name"], "CC BY-SA 4.0")
        self.assertTrue(photo["license_url"].startswith("https://creativecommons.org/licenses/"))
        self.assertEqual(len(calls), 2)

    def test_malformed_registration_is_rejected_without_network(self):
        for registration in ("https://evil.test", "", "-VH-OQA", "A" * 13):
            with self.subTest(registration=registration):
                opener, calls = fake_opener()
                result = photos.lookup_aircraft_photos(registration, opener=opener, now=10)
                self.assertEqual(result["error_code"], "invalid_registration")
                self.assertEqual(calls, [])

    def test_ambiguous_or_nonmatching_registration_is_skipped(self):
        for description in ("VH-OQA/VH-OQB aircraft", "VH-OQB aircraft"):
            with self.subTest(description=description):
                opener, _ = fake_opener(api_data=api_result(description=description))
                result = photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)
                self.assertEqual(result["state"], "empty")

    def test_match_after_descriptive_prose_is_not_lost_to_greedy_scan(self):
        opener, _ = fake_opener(api_data=api_result(description="Qantas Airbus aircraft VH-OQA"))
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)["state"], "ready")

    def test_missing_aircraft_category_is_skipped(self):
        opener, _ = fake_opener(api_data=api_result(categories="Qantas"))
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)["state"], "empty")

    def test_missing_author_credit_is_skipped(self):
        data = json.loads(api_result())
        data["query"]["pages"]["1"]["imageinfo"][0]["extmetadata"].pop("Artist")
        opener, _ = fake_opener(api_data=json.dumps(data).encode())
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)["state"], "empty")

    def test_disallowed_licence_or_external_host_is_skipped(self):
        data = json.loads(api_result())
        metadata = data["query"]["pages"]["1"]["imageinfo"][0]["extmetadata"]
        metadata["LicenseShortName"]["value"] = "All rights reserved"
        opener, _ = fake_opener(api_data=json.dumps(data).encode())
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)["state"], "empty")
        data = json.loads(api_result())
        data["query"]["pages"]["1"]["imageinfo"][0]["thumburl"] = "https://evil.test/a.png"
        opener, _ = fake_opener(api_data=json.dumps(data).encode())
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)["state"], "empty")

    def test_invalid_or_oversized_image_is_not_returned(self):
        opener, _ = fake_opener(image_data=b"not an image")
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)["state"], "empty")
        opener, _ = fake_opener(image_data=png(5000, 4000))
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)["state"], "empty")

    def test_results_are_cached_in_memory_and_expire(self):
        opener, calls = fake_opener()
        first = photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)
        second = photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=11)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 2)
        photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=311)
        self.assertEqual(len(calls), 4)

    def test_empty_search_is_reported(self):
        opener, _ = fake_opener(api_data=b'{"query":{"pages":{}}}')
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)["state"], "empty")

    def test_api_error_is_not_misreported_as_empty_or_cached(self):
        calls = []
        def opener(request, timeout):
            calls.append(request.full_url)
            if len(calls) == 1:
                return Response(b'{"error":{"code":"badvalue","info":"invalid query"}}', "application/json")
            if request.full_url.startswith("https://commons.wikimedia.org/w/api.php"):
                return Response(api_result(), "application/json")
            return Response(png(), "image/png")
        first = photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)
        self.assertEqual(first["error_code"], "provider_error")
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=11)["state"], "ready")
        self.assertEqual(len(calls), 3)

    def test_malformed_pages_and_metadata_are_skipped_safely(self):
        data = json.loads(api_result())
        malformed = copy.deepcopy(data["query"]["pages"]["1"])
        malformed["index"] = "not-an-index"
        malformed["imageinfo"][0]["extmetadata"]["Artist"] = "unexpected string"
        malformed["imageinfo"][0]["extmetadata"]["LicenseShortName"] = None
        data["query"]["pages"] = {"bad": None, "also_bad": 42, "candidate": malformed}
        opener, _ = fake_opener(api_data=json.dumps(data).encode())
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)["state"], "empty")

    def test_thumbnail_transport_failure_is_unavailable_not_no_matches(self):
        calls = []
        def opener(request, timeout):
            calls.append(request.full_url)
            if request.full_url.startswith("https://commons.wikimedia.org/w/api.php"):
                return Response(api_result(), "application/json")
            raise TimeoutError()
        result = photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)
        self.assertEqual(result["error_code"], "unavailable")
        self.assertEqual(len(calls), 2)

    def test_thumbnail_attempts_are_bounded(self):
        data = json.loads(api_result())
        first = data["query"]["pages"]["1"]
        pages = {str(i): copy.deepcopy(first) for i in range(1, 10)}
        for index, item in enumerate(pages.values(), 1):
            item["index"] = index
            item["title"] = f"File:VH-OQA-{index}.jpg"
        payload = json.dumps({"query": {"pages": pages}}).encode()
        calls = []
        def opener(request, timeout):
            calls.append(request.full_url)
            if request.full_url.startswith("https://commons.wikimedia.org/w/api.php"):
                return Response(payload, "application/json")
            raise TimeoutError()
        result = photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=10)
        self.assertEqual(result["error_code"], "unavailable")
        self.assertEqual(len(calls), 4)  # one search and at most three thumbnails

    def test_expired_entries_are_purged_on_lookup(self):
        photos._CACHE["OLD1"] = (0, {"state": "empty"})
        photos._CACHE["OLD2"] = (1, {"state": "empty"})
        opener, _ = fake_opener(api_data=b'{"query":{"pages":{}}}')
        photos.lookup_aircraft_photos("VH-OQA", opener=opener, now=400)
        self.assertNotIn("OLD1", photos._CACHE)
        self.assertNotIn("OLD2", photos._CACHE)

    def test_timeout_and_rate_limit_have_actionable_states(self):
        def timeout(request, timeout):
            raise TimeoutError()
        self.assertEqual(photos.lookup_aircraft_photos("VH-OQA", opener=timeout, now=10)["error_code"], "unavailable")

        def limited(request, timeout):
            headers = Message()
            headers["Retry-After"] = "60"
            raise HTTPError(request.full_url, 429, "slow down", headers, None)
        result = photos.lookup_aircraft_photos("VH-OQA", opener=limited, now=10)
        self.assertEqual(result["error_code"], "rate_limited")
        self.assertEqual(result["retry_after"], 60)


if __name__ == "__main__":
    unittest.main()
