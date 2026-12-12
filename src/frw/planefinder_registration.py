"""Prepare a user-reviewed email draft to request Plane Finder onboarding."""
from __future__ import annotations

import math
import json
import re
from http.client import HTTPException
from urllib.parse import quote, urlencode
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener
from urllib.error import HTTPError, URLError

from .config import ConfigError


RECIPIENT = 'support@planefinder.net'
SUBJECT = 'Third-party receiver software sharing code request'
REGISTRATION_URL = 'https://pfclient-upload.planefinder.net/ng-client/auth.php'
REGISTRATION_TIMEOUT = 12
MAX_RESPONSE_BYTES = 64 * 1024


class RegistrationError(Exception):
    """A safe, user-facing outcome from the remote registration request."""

    def __init__(self, message, *, uncertain=False):
        super().__init__(message)
        self.uncertain = uncertain


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def registration_opener(*, context=None):
    """Create the production HTTPS client, with redirect following disabled."""
    return build_opener(HTTPSHandler(context=context), _NoRedirect())


def create_share_code(email, latitude, longitude, *, opener=None):
    """Submit the vendor client's receiver form over verified HTTPS."""
    if not isinstance(email, str) or len(email.strip()) > 254 or not email.strip().isascii() or not re.fullmatch(
            r"[^\s@]+@[^\s@]+\.[^\s@]+", email.strip()):
        raise ConfigError('Enter a valid Plane Finder account email address.')
    return _receiver_request({'r': 'register', 'email': email.strip()}, latitude, longitude, opener)


def check_existing_code(code, latitude, longitude, *, opener=None):
    """Confirm the existing station identity without registering or replacing it."""
    try:
        returned = _receiver_request({'r': 'check', 'sharecode': code}, latitude, longitude, opener)
    except RegistrationError:
        return False
    return returned == code


def _receiver_request(fields, latitude, longitude, opener):
    latitude = _coordinate(latitude, lower=-90, upper=90, name='latitude')
    longitude = _coordinate(longitude, lower=-180, upper=180, name='longitude')
    payload = urlencode({
        **fields,
        'lat': f'{latitude:.6f}', 'lon': f'{longitude:.6f}',
    }).encode('ascii')
    request = Request(REGISTRATION_URL, data=payload, headers={
        'Content-Type': 'application/x-www-form-urlencoded',
        'Accept': 'application/json',
        'User-Agent': 'FlightRadar24-Windows receiver setup',
    }, method='POST')
    if opener is None:
        opener = registration_opener()
    try:
        with opener.open(request, timeout=REGISTRATION_TIMEOUT) as response:
            status = response.status
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as error:
        try:
            body = error.read(MAX_RESPONSE_BYTES + 1)
        except (HTTPException, OSError):
            body = b''
        finally:
            error.close()
        status = error.code
    except (TimeoutError, OSError, URLError, HTTPException) as error:
        raise RegistrationError(
            'Plane Finder’s reply could not be confirmed. Check the receiver dashboard before trying again.',
            uncertain=True,
        ) from error
    if len(body) > MAX_RESPONSE_BYTES:
        raise RegistrationError('Plane Finder returned an invalid registration response.', uncertain=True)
    try:
        result = json.loads(body.decode('utf-8'))
    except (UnicodeError, ValueError, RecursionError):
        raise RegistrationError('Plane Finder returned an invalid registration response.', uncertain=True) from None
    if not isinstance(result, dict):
        raise RegistrationError('Plane Finder returned an unrecognised registration response.', uncertain=True)
    if type(result.get('success')) is not bool:
        raise RegistrationError('Plane Finder returned an unrecognised registration response.', uncertain=True)
    if 300 <= status < 400:
        raise RegistrationError('Plane Finder redirected the request without confirming its outcome.', uncertain=True)
    if result['success'] is False:
        if status >= 500:
            raise RegistrationError(
                'Plane Finder could not confirm the request. Check the receiver dashboard before trying again.',
                uncertain=True,
            )
        raise RegistrationError('Plane Finder declined the request. Check the email and receiver location.')
    if not 200 <= status < 300:
        raise RegistrationError('Plane Finder returned an unconfirmed registration response.', uncertain=True)
    payload = result.get('payload')
    share_code = payload.get('sharecode') if isinstance(payload, dict) else None
    if not isinstance(share_code, str) or not share_code.strip():
        raise RegistrationError('Plane Finder accepted the request but did not return a receiver code.', uncertain=True)
    try:
        from .planefinder import _validate_share_code
        return _validate_share_code(share_code)
    except ConfigError:
        raise RegistrationError('Plane Finder returned a receiver code in an unsupported format.', uncertain=True) from None


def _coordinate(value, *, lower, upper, name):
    if isinstance(value, bool):
        raise ConfigError(f'Enter a valid receiver {name}.')
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ConfigError(f'Enter a valid receiver {name}.') from None
    if not math.isfinite(number) or not lower <= number <= upper:
        raise ConfigError(f'Enter a valid receiver {name}.')
    return number


def registration_draft(latitude, longitude) -> str:
    """Return a mailto URI for the user to review and send themselves.

    Plane Finder's documented third-party onboarding route is an email to its
    support team with the receiver location. This function creates a local
    draft URI only. It does not open an email application or send a message.
    """
    latitude = _coordinate(latitude, lower=-90, upper=90, name='latitude')
    longitude = _coordinate(longitude, lower=-180, upper=180, name='longitude')
    body = (
        'Hello Plane Finder Support,\n\n'
        'I would like to onboard my receiver for sharing through third-party software. '
        'Could you please advise how to obtain and link a receiver share code for this setup? '
        'My app will identify itself and send observations from my own ADS-B receiver over HTTPS. '
        'Please confirm which upload format you support and whether my app may display the '
        'registration, aircraft type, flight number and route returned for those observations.\n\n'
        'Software: FlightRadar24 for Windows\n'
        f'Receiver latitude: {latitude:.6f}\n'
        f'Receiver longitude: {longitude:.6f}\n'
    )
    return f'mailto:{RECIPIENT}?subject={quote(SUBJECT)}&body={quote(body)}'
