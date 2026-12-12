"""On-demand, credited aircraft photo thumbnails from Wikimedia Commons."""
from __future__ import annotations

import base64
import html
from html.parser import HTMLParser
import json
import re
import threading
import time
from collections import OrderedDict
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from . import __version__, PROJECT_URL


_API = "https://commons.wikimedia.org/w/api.php"
_CACHE_SECONDS = 300
_CACHE_LIMIT = 48
_API_LIMIT = 1_000_000
_IMAGE_LIMIT = 600_000
_MAX_WIDTH = 4096
_MAX_HEIGHT = 3072
_MAX_PIXELS = 8_000_000
_USER_AGENT = f"OmniRadar/{__version__} ({PROJECT_URL}; user-triggered aircraft photo lookup)"
_CACHE: OrderedDict[str, tuple[float, dict]] = OrderedDict()
_CACHE_LOCK = threading.Lock()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def _request(request: Request, timeout: float):
    return build_opener(_NoRedirect()).open(request, timeout=timeout)


def _error(code: str, message: str, retry_after: int | None = None) -> dict:
    return {"state": "error", "photos": [], "error_code": code,
            "message": message, "retry_after": retry_after}


def _clean(value, maximum=500) -> str:
    if not isinstance(value, str):
        return ""
    plain = re.sub(r"<[^>]*>", " ", value)
    return re.sub(r"\s+", " ", html.unescape(plain)).strip()[:maximum]


class _FirstLink(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.href = ""

    def handle_starttag(self, tag, attrs):
        if tag == "a" and not self.href:
            self.href = dict(attrs).get("href", "")


def _safe_https_url(value, hosts, path_prefix=None):
    if not isinstance(value, str) or len(value) > 2048:
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or parsed.hostname not in hosts or
                parsed.username or parsed.password or parsed.port not in (None, 443)):
            return ""
        if path_prefix and not parsed.path.startswith(path_prefix):
            return ""
    except ValueError:
        return ""
    return value


def _registration(value: str) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip().upper()
    if (not 2 <= len(value) <= 12 or
            not re.fullmatch(r"[A-Z0-9]+(?:[ -][A-Z0-9]+)*", value)):
        return ""
    return value


def _normalise_registration(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def _contains_registration(text: str, registration: str) -> bool:
    # Match only the requested identifier. A greedy token scan over prose can
    # consume the registration after earlier words and miss a valid result.
    chars = [re.escape(char) for char in _normalise_registration(registration)]
    pattern = r"(?<![A-Z0-9])" + r"[ -]?".join(chars) + r"(?![A-Z0-9])"
    return re.search(pattern, text.upper()) is not None


def _ambiguous_slash_reference(text: str, registration: str) -> bool:
    return re.search(rf"(?i)(?<![A-Z0-9]){re.escape(registration)}/[A-Z0-9]", text) is not None


def _licensed(metadata: dict) -> tuple[str, str]:
    name_field = metadata.get("LicenseShortName")
    url_field = metadata.get("LicenseUrl")
    short_name = _clean(name_field.get("value") if isinstance(name_field, dict) else "", 100)
    url = _safe_https_url(url_field.get("value") if isinstance(url_field, dict) else "",
                          {"creativecommons.org"})
    if re.fullmatch(r"CC BY(?:-SA)? (?:1\.0|2\.0|2\.5|3\.0|4\.0)", short_name):
        if url.startswith("https://creativecommons.org/licenses/"):
            return short_name, url
        return "", ""
    if short_name.casefold() in {"public domain", "cc0 1.0", "cc0"}:
        if not url or url.startswith("https://creativecommons.org/publicdomain/"):
            return short_name, url
    return "", ""


def _image_dimensions(data: bytes, media_type: str) -> tuple[int, int] | None:
    if media_type == "image/png" and data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        if data[12:16] != b"IHDR":
            return None
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if media_type == "image/jpeg" and data.startswith(b"\xff\xd8"):
        offset = 2
        while offset + 4 <= min(len(data), 64_000):
            if data[offset] != 0xFF:
                offset += 1
                continue
            while offset < len(data) and data[offset] == 0xFF:
                offset += 1
            if offset >= len(data):
                break
            marker = data[offset]
            offset += 1
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0x01:
                continue
            if offset + 2 > len(data):
                break
            segment_length = int.from_bytes(data[offset:offset + 2], "big")
            if segment_length < 2 or offset + segment_length > len(data):
                break
            if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
                if segment_length < 7:
                    return None
                return (int.from_bytes(data[offset + 5:offset + 7], "big"),
                        int.from_bytes(data[offset + 3:offset + 5], "big"))
            offset += segment_length
    return None


def _read_limited(response, limit: int) -> bytes:
    length = response.headers.get("Content-Length")
    if length:
        if not length.isdigit() or int(length) > limit:
            raise ValueError("response has invalid or excessive content length")
    content = response.read(limit + 1)
    if len(content) > limit:
        raise ValueError("response exceeds size limit")
    return content


def _response_data(data: bytes, registration: str, opener) -> dict:
    try:
        payload = json.loads(data.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError
        if "error" in payload:
            return _error("provider_error", "Wikimedia Commons could not process the photo search.")
        query = payload.get("query")
        if not isinstance(query, dict) or not isinstance(query.get("pages"), dict):
            raise ValueError
        pages = query["pages"]
    except (UnicodeError, ValueError, TypeError, AttributeError):
        return _error("invalid_response", "Wikimedia Commons returned an unreadable photo response.")

    photos: list[dict[str, str]] = []
    thumbnail_failures = False
    candidates = [item for item in pages.values() if isinstance(item, dict)]
    candidates.sort(key=lambda item: item.get("index", 10_000) if isinstance(item.get("index", 10_000), int) else 10_000)
    thumbnail_attempts = 0
    for page in candidates:
        if len(photos) >= 3 or not isinstance(page, dict):
            continue
        if page.get("ns") != 6 or not isinstance(page.get("title"), str):
            continue
        info_list = page.get("imageinfo")
        if not isinstance(info_list, list) or not info_list or not isinstance(info_list[0], dict):
            continue
        info = info_list[0]
        metadata = info.get("extmetadata")
        if not isinstance(metadata, dict):
            continue

        def meta_value(key, fields=metadata):
            item = fields.get(key)
            return item.get("value") if isinstance(item, dict) else ""

        title = _clean(page["title"], 240)
        description = _clean(meta_value("ImageDescription"), 700)
        categories = _clean(meta_value("Categories"), 2500)
        evidence = f"{title} {description} {categories}"
        if not _contains_registration(evidence, registration):
            continue
        if _ambiguous_slash_reference(f"{title} {description}", registration):
            continue
        if "aircraft" not in categories.casefold():
            continue

        license_name, license_url = _licensed(metadata)
        if not license_name:
            continue
        description_url = _safe_https_url(info.get("descriptionurl"), {"commons.wikimedia.org"}, "/wiki/File:")
        image_url = _safe_https_url(info.get("thumburl"), {"upload.wikimedia.org", "thumb.wikimedia.org"})
        if not description_url or not image_url:
            continue
        extension = urlsplit(image_url).path.rsplit(".", 1)[-1].casefold()
        if extension not in {"jpg", "jpeg", "png"}:
            continue

        if thumbnail_attempts >= 3:
            continue
        thumbnail_attempts += 1

        request = Request(image_url, headers={"User-Agent": _USER_AGENT, "Accept": "image/jpeg,image/png"})
        try:
            with opener(request, 4) as response:
                content_type = response.headers.get_content_type().casefold()
                if content_type not in {"image/jpeg", "image/png"}:
                    continue
                image_bytes = _read_limited(response, _IMAGE_LIMIT)
        except HTTPError as error:
            if error.code == 429:
                retry = error.headers.get("Retry-After", "")
                retry_after = min(3600, int(retry)) if retry.isdigit() else None
                return _error("rate_limited", "Wikimedia Commons asked the app to wait before looking up another photo.",
                              retry_after)
            if error.code >= 500:
                thumbnail_failures = True
            continue
        except (URLError, TimeoutError, OSError, ValueError):
            thumbnail_failures = True
            continue

        dimensions = _image_dimensions(image_bytes, content_type)
        if not dimensions:
            continue
        width, height = dimensions
        if (width < 80 or height < 60 or width > _MAX_WIDTH or height > _MAX_HEIGHT or
                width * height > _MAX_PIXELS):
            continue

        artist_field = meta_value("Artist")
        artist = _clean(artist_field, 160)
        artist = re.sub(r"\s*\(\s*talk\s*\)\s*$", "", artist, flags=re.IGNORECASE)
        if not artist:
            continue
        link_parser = _FirstLink()
        try:
            link_parser.feed(artist_field)
        except Exception:
            link_parser.href = ""
        author_url = _safe_https_url(link_parser.href, {"commons.wikimedia.org"}, "/wiki/User:")
        author = artist
        attribution = f"Photo by {author} on Wikimedia Commons · {license_name}"
        photos.append({
            "title": title.removeprefix("File:").removesuffix(".jpg").removesuffix(".png"),
            "image_data_url": f"data:{content_type};base64,{base64.b64encode(image_bytes).decode('ascii')}",
            "photo_url": description_url,
            "author": author,
            "author_url": author_url,
            "license_name": license_name,
            "license_url": license_url,
            "attribution": attribution,
            "source": "Wikimedia Commons",
        })

    if not photos and thumbnail_failures:
        return _error("unavailable", "A matching photo was found, but its thumbnail could not be loaded. Try again later.")
    return {"state": "ready" if photos else "empty", "photos": photos,
            "error_code": None, "message": "" if photos else
            f"No reusable Wikimedia Commons aircraft photos were found for {registration}.",
            "retry_after": None}


def lookup_aircraft_photos(registration: str, *, opener=None, now=None) -> dict:
    """Return transient, credited photos for one explicitly selected aircraft.

    Run this function in a worker. Only the aircraft registration is sent to
    Wikimedia Commons. Image bytes are held in process memory for up to five
    minutes and are not written to disk.
    """
    registration = _registration(registration)
    if not registration:
        return _error("invalid_registration", "Enter a valid aircraft registration before looking up photos.")
    current = time.monotonic() if now is None else now
    cache_key = registration.upper()
    with _CACHE_LOCK:
        for key, (created, _) in list(_CACHE.items()):
            if current - created >= _CACHE_SECONDS:
                _CACHE.pop(key, None)
        cached = _CACHE.get(cache_key)
        if cached and current - cached[0] < _CACHE_SECONDS:
            _CACHE.move_to_end(cache_key)
            return json.loads(json.dumps(cached[1]))
        if cached:
            _CACHE.pop(cache_key, None)

    query = urlencode({
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": registration, "gsrnamespace": 6, "gsrlimit": 12,
        "prop": "imageinfo", "iiprop": "url|extmetadata",
        "iiextmetadatafilter": "Artist|LicenseShortName|LicenseUrl|ImageDescription|Categories",
        "iiextmetadatalanguage": "en", "iiurlwidth": 640,
    })
    request = Request(f"{_API}?{query}", headers={
        "User-Agent": _USER_AGENT, "Accept": "application/json",
    })
    opener = opener or _request
    try:
        with opener(request, 8) as response:
            if response.headers.get_content_type().casefold() != "application/json":
                return _error("invalid_response", "Wikimedia Commons returned an unexpected photo response.")
            data = _read_limited(response, _API_LIMIT)
        result = _response_data(data, registration, opener)
    except HTTPError as error:
        if error.code == 429:
            retry = error.headers.get("Retry-After", "")
            retry_after = min(3600, int(retry)) if retry.isdigit() else None
            return _error("rate_limited", "Wikimedia Commons asked the app to wait before another photo lookup.",
                          retry_after)
        return _error("unavailable", f"Wikimedia Commons could not complete the photo lookup (HTTP {error.code}).")
    except (URLError, TimeoutError, OSError):
        return _error("unavailable", "Wikimedia Commons could not be reached. Try again later.")
    except (ValueError, TypeError):
        return _error("invalid_response", "Wikimedia Commons returned an unreadable photo response.")

    if result.get("state") in {"ready", "empty"}:
        with _CACHE_LOCK:
            _CACHE[cache_key] = (current, result)
            _CACHE.move_to_end(cache_key)
            while len(_CACHE) > _CACHE_LIMIT:
                _CACHE.popitem(last=False)
    return json.loads(json.dumps(result))
