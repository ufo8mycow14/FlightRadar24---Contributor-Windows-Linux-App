"""Hardware status available from the currently supported receiver inputs."""

from __future__ import annotations

import ipaddress
import re

_INPUT_LABELS = {
    "usb": "RTL-SDR USB receiver",
    "beast-tcp": "Beast TCP receiver",
    "beast-serial": "Beast serial receiver",
    "avr-tcp": "AVR TCP receiver",
    "avr-serial": "AVR serial receiver",
    "sbs-tcp": "SBS TCP receiver",
    "sbs-serial": "SBS serial receiver",
    "radarcape-http": "Radarcape HTTP snapshot",
    "iq-file": "Recorded I/Q playback",
}


def input_label(receiver: str) -> str:
    return _INPUT_LABELS.get(receiver, 'Receiver input')


def status_for_input(receiver: str) -> dict[str, str | dict[str, str]]:
    """Describe health fields the selected input cannot report.

    A saved antenna location and a timestamped sample stream do not establish
    GPS fix, supply voltage, or access to receiver survey controls.
    """
    label = input_label(receiver)
    return {
        "input": label,
        "gps": {
            "state": "not_reported",
            "message": f"{label} does not report GPS fix status to this app.",
        },
        "power": {
            "state": "not_reported",
            "message": f"{label} does not report receiver supply status to this app.",
        },
        "gps_survey": {
            "state": "not_available",
            "message": "GPS survey controls are not available through this receiver input.",
        },
    }


def planefinder_client_dashboard_url(host: str = "127.0.0.1") -> str:
    """Return Plane Finder's documented client dashboard URL.

    The operator supplies only a hostname or IP address. Scheme, port, path,
    credentials and query strings are rejected so links cannot be redirected
    away from the documented HTTP dashboard port.
    """
    if not isinstance(host, str) or not host or host.strip() != host:
        raise ValueError("Enter a receiver hostname or IP address.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253:
            raise ValueError("Enter a hostname or IP address without a URL scheme or port.")
        labels = host.split(".")
        if any(
            len(label) > 63
            or not re.fullmatch(r"(?i)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
            for label in labels
        ):
            raise ValueError("Enter a valid hostname or IP address.")
        authority = host
    else:
        authority = f"[{host}]" if address.version == 6 else host
    return f"http://{authority}:30053"
