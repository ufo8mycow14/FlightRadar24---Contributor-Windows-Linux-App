"""Safe launch catalogue for optional xng aviation and maritime decoders.

Decoder commands are assembled from validated profile fields. Profiles never
contain an executable path, shell fragment, or arbitrary command-line options.
"""
from __future__ import annotations

from collections.abc import Mapping
import math
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any


Bundle = str | Path | None


XNG_ID = "xng"
_MODES = (
    ("adsb", "adsb", "ADS-B", False),
    ("uat", "uat", "UAT", False),
    ("acars", "acars", "ACARS", True),
    ("vdl2", "vdl2", "VDL Mode 2", True),
    ("hfdl", "hfdl", "HFDL", True),
    ("aero", "aero", "Inmarsat Aero", True),
    ("aero_c", "aero-c", "Inmarsat Aero-C", True),
    ("std_c", "std-c", "Inmarsat STD-C / EGC", False),
    ("ais", "ais", "AIS", True),
    ("sarsat", "sarsat", "COSPAS-SARSAT 406 MHz beacons", False),
    ("dsc", "dsc", "Maritime DSC", False),
    ("navtex", "navtex", "NAVTEX", False),
    ("sonde", "sonde", "Weather radiosondes", True),
    ("ads_l", "ads-l", "ADS-L", False),
    ("vdes", "vdes", "VHF Data Exchange System", False),
    ("dme", "dme", "DME", False),
    ("vor", "vor", "VOR", False),
    ("ils", "ils", "ILS localizer / glideslope", False),
    ("aprs", "aprs", "APRS / AX.25 amateur packet radio", False),
    ("eot", "eot", "End-of-train telemetry", False),
    ("time", "time", "Radio time signals", False),
)
_MODE_BY_ID = {item[0]: item for item in _MODES}
_SERIAL = re.compile(r"serial:([A-Za-z0-9_.:-]{1,96})\Z")
_SERIAL_VALUE = re.compile(r"[A-Za-z0-9_.:-]{1,96}\Z")
_DEVICE_KEY = re.compile(r"rtl:[0-9a-f]{64}\Z")
# Set only to the separately reviewed/pinned Soapy component digest. Keeping
# this empty makes stable-key capability fail closed until that runtime ships.
_STABLE_DRIVER_SHA256 = "6209ddb75a37851602b7b80866bd5d0e51f4f6175bf0d408936cc39889c17645"
_STABLE_DRIVER_NAME = "rtlsdrStableSupport.dll"
_STABLE_DRIVER_COMPONENT_ID = "frw-soapy-rtlsdr-stable-win-x64"
_STABLE_DRIVER_VERSION = "1.0.0"
_PRESETS = {
    "adsb": {"frequency_hz": 1_090_000_000, "channels_hz": [1_090_000_000],
             "sample_rate": 2_400_000, "label": "1090 MHz Mode S",
             "region": "Worldwide", "guidance": "Local ADS-B only; Airframes does not ingest ADS-B."},
    "acars": {"frequency_hz": 131_650_000, "channels_hz": [131_550_000, 131_725_000],
              "sample_rate": 2_400_000, "label": "Common VHF ACARS pair",
              "region": "Worldwide", "guidance": "131.550 and 131.725 MHz are common global channels; confirm local activity."},
    "vdl2": {"frequency_hz": 136_800_000,
             "channels_hz": [136_650_000, 136_800_000, 136_925_000, 136_975_000],
             "sample_rate": 2_400_000, "label": "Worldwide common signalling group",
             "region": "Worldwide", "guidance": "Common VDL2 channels from xng documentation; verify local coverage."},
    "hfdl": {"frequency_hz": 10_060_000,
             "channels_hz": [10_027_000, 10_060_000, 10_063_000, 10_081_000, 10_084_000, 10_087_000],
             "sample_rate": 768_000, "label": "Published HFDL reference group",
             "region": "Worldwide", "guidance": "Requires an HF-capable receiver and suitable HF antenna; propagation varies by time and region."},
    "aero": {"frequency_hz": 1_546_000_000, "channels_hz": [1_545_880_000, 1_546_045_000],
             "sample_rate": 2_400_000, "label": "Inmarsat Aero L-band reference pair",
             "region": "Worldwide", "guidance": "Requires an L-band patch antenna and low-noise amplifier."},
    "std_c": {"frequency_hz": 1_537_500_000, "channels_hz": [1_537_100_000, 1_537_700_000],
              "sample_rate": 2_400_000, "label": "Inmarsat STD-C reference pair",
              "region": "Worldwide", "guidance": "Maritime safety broadcasts; requires an L-band antenna and low-noise amplifier."},
    "ais": {"frequency_hz": 162_000_000, "channels_hz": [161_975_000, 162_025_000],
            "sample_rate": 2_400_000, "label": "AIS A/B channels",
            "region": "Worldwide", "guidance": "Marine AIS A/B channels; use an antenna suited to VHF marine band."},
    "sarsat": {"frequency_hz": 406_050_000, "channels_hz": [406_050_000],
               "sample_rate": 2_400_000, "label": "COSPAS-SARSAT 406 MHz beacon band",
               "region": "Worldwide", "guidance": "Emergency beacon bursts; choose a suitable 406 MHz antenna."},
    "dsc": {"frequency_hz": 2_187_500, "channels_hz": [2_187_500],
            "sample_rate": 2_400_000, "label": "GMDSS DSC distress channel",
            "region": "Worldwide", "guidance": "International maritime distress and calling frequency; requires an HF receiver and antenna."},
    "navtex": {"frequency_hz": 518_000, "channels_hz": [518_000],
               "sample_rate": 2_400_000, "label": "International NAVTEX channel",
               "region": "Worldwide", "guidance": "518 kHz international NAVTEX; national services may use additional frequencies."},
    "uat": {"frequency_hz": None, "channels_hz": [], "sample_rate": 2_400_000,
            "label": "No automatic regional preset", "region": "United States only",
            "guidance": "978 MHz UAT is a North American service; choose manually only where it is in use."},
    "aero_c": {"frequency_hz": None, "channels_hz": [], "sample_rate": 2_400_000,
               "label": "Manual C-band tuning", "region": "Region specific",
               "guidance": "No centre frequency is prefilled; use a compatible C-band antenna and a verified local plan."},
    "sonde": {"frequency_hz": None, "channels_hz": [], "sample_rate": 2_400_000,
              "label": "Manual local radiosonde channel", "region": "Region specific",
              "guidance": "Radiosonde channels vary by launch site and date; choose from the current local frequency plan."},
    "aprs": {"frequency_hz": 145_500_000, "channels_hz": [145_175_000, 145_825_000],
             "sample_rate": 2_400_000, "label": "Australian APRS + ISS channels",
             "region": "Australia / ISS", "guidance": "145.175 MHz is the Australian 2 m APRS channel; 145.825 MHz is the international ISS/satellite digipeat channel. Receive only."},
    "eot": {"frequency_hz": None, "channels_hz": [], "sample_rate": 2_400_000,
            "label": "Manual regional EOT tuning", "region": "Region specific",
            "guidance": "End-of-train telemetry uses region-specific rail frequencies; no Australian frequency is prefilled."},
    "time": {"frequency_hz": 10_000_000, "channels_hz": [10_000_000],
             "sample_rate": 2_400_000, "label": "10 MHz long-range time signal",
             "region": "Worldwide reference stations", "guidance": "WWV/BPM examples from xng documentation; propagation varies, and this is not an Australian local time station."},
}


class RadioDecoderError(ValueError):
    """A profile cannot be represented safely by the installed decoder."""


def decoder_catalog() -> list[dict[str, Any]]:
    """Return the stable catalogue contract used by radio source settings."""
    catalog = [{
        "id": XNG_ID,
        "decoder_id": XNG_ID,
        "label": f"Airframes xng · {mode[2]}",
        "protocol": mode[0],
        "mode": mode[1],
        "enabled": True,
        "source": "decoder",
        "output": "json",
        "airframes_feed": mode[3],
        "requires_station_id": mode[3],
        "preset": _PRESETS.get(mode[0]),
        "supports_multiple_devices": True,
        "notes": "Uses the packaged Soapy RTL-SDR backend; a supported tuner and WinUSB driver are required on Windows.",
    } for mode in _MODES]
    catalog.append({
        "id": "external-iridium-acars-tcp",
        "decoder_id": None,
        "label": "External aviation-only Iridium ACARS (TCP)",
        "protocol": "iridium",
        "mode": None,
        "enabled": True,
        "source": "tcp",
        "output": "json",
        "preset": None,
        "host": "127.0.0.1",
        "port": None,
        "port_required": True,
        "airframes_feed": True,
        "requires_station_id": True,
        "supports_multiple_devices": False,
        "notes": "Set the host and port to an external decoder's approved aviation-only JSON output. Airframes ingest is available for this source; the bundled xng Iridium RF mode remains unavailable because it also decodes unrelated private traffic.",
    })
    return catalog


def xng_executable(bundle: Bundle) -> Path:
    """Resolve xng from a trusted bundle root without accepting profile paths."""
    if bundle is None:
        raise RadioDecoderError('The decoder runtime directory is unavailable.')
    root = Path(bundle).resolve()
    candidates = (root / "decoder" / "xng" / ("xng.exe" if os.name == "nt" else "xng"),
                  root / "decoder" / ("xng.exe" if os.name == "nt" else "xng"),
                  root / ("xng.exe" if os.name == "nt" else "xng"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RadioDecoderError("The optional xng decoder is not installed in this package.")


def decoder_environment(profile: dict[str, Any], bundle: Bundle,
                        base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build a child-only environment for the bundled SoapySDR RTL backend."""
    if bundle is None:
        raise RadioDecoderError('The decoder runtime directory is unavailable.')
    env = dict(os.environ if base_env is None else base_env)
    executable = xng_executable(bundle)
    library = executable.parent / "soapy" / "Library"
    module_dir = library / "lib" / "SoapySDR" / "modules0.8"
    bin_dir = library / "bin"
    stable_driver = module_dir / _STABLE_DRIVER_NAME
    if stable_driver.is_file() and not stable_backend_available(bundle):
        raise RadioDecoderError("The bundled stable RTL backend did not match its pinned package hash.")
    parent_dirs = []
    internal_dir = Path(bundle).resolve().parent / "_internal"
    if internal_dir.is_dir():
        parent_dirs.append(internal_dir)
    if module_dir.is_dir() and bin_dir.is_dir():
        env["SOAPY_SDR_ROOT"] = str(library)
        parent_dirs.append(bin_dir)
    current_entries = env.get("PATH", "").split(os.pathsep) if env.get("PATH") else []
    current_folded = {entry.casefold() for entry in current_entries}
    prefixes = [str(path) for path in parent_dirs if str(path).casefold() not in current_folded]
    if prefixes:
        env["PATH"] = os.pathsep.join(prefixes + current_entries)
    return env


def _stable_driver_path(bundle: Bundle) -> Path:
    return (xng_executable(bundle).parent / "soapy" / "Library" / "lib" / "SoapySDR"
            / "modules0.8" / _STABLE_DRIVER_NAME)


def _stable_driver_manifest(bundle: Bundle) -> Path:
    return xng_executable(bundle).parent / "soapy" / "rtlsdr-stable-provenance.json"


def stable_backend_available(bundle: Bundle) -> bool:
    """Return true only when the exact separately pinned backend is packaged."""
    if not _STABLE_DRIVER_SHA256:
        return False
    try:
        path = _stable_driver_path(bundle)
        manifest_path = _stable_driver_manifest(bundle)
        if not path.is_file() or not manifest_path.is_file():
            return False
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            return False
        file_hashes = manifest.get("runtime_file_sha256")
        if (manifest.get("component_id") != _STABLE_DRIVER_COMPONENT_ID
                or manifest.get("version") != _STABLE_DRIVER_VERSION
                or not isinstance(file_hashes, dict)
                or file_hashes.get(_STABLE_DRIVER_NAME) != _STABLE_DRIVER_SHA256):
            return False
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest() == _STABLE_DRIVER_SHA256
    except (OSError, RadioDecoderError, TypeError, ValueError):
        return False


def resolve_device_key(device_key: object, inventory: object) -> str:
    """Validate an exact stable key against the current receiver inventory."""
    if not isinstance(device_key, str) or not _DEVICE_KEY.fullmatch(device_key):
        raise RadioDecoderError("The selected stable tuner key is invalid. Rescan devices.")
    if not isinstance(inventory, (list, tuple)):
        raise RadioDecoderError("Rescan USB devices before starting xng.")
    matches = [item for item in inventory if isinstance(item, dict)
               and item.get("device_key") == device_key]
    if len(matches) != 1:
        raise RadioDecoderError("The selected tuner key is missing or ambiguous. Rescan devices.")
    return device_key


def _sdr_selector(profile: dict[str, Any], bundle: Bundle) -> str:
    device_key = profile.get("device_key")
    if device_key not in (None, ""):
        if not isinstance(device_key, str) or not _DEVICE_KEY.fullmatch(device_key):
            raise RadioDecoderError("The selected stable tuner key is invalid. Rescan devices.")
        if stable_backend_available(bundle):
            return f"driver=rtlsdr-stable,device_key={device_key}"
        # A stable identity is never silently replaced with an index or another
        # tuner. Only a separately verified matching serial may be used instead.
        serial = profile.get("device_serial")
        if isinstance(serial, str) and _SERIAL_VALUE.fullmatch(serial):
            return f"driver=rtlsdr,serial={serial}"
        raise RadioDecoderError("This package has no verified stable RTL backend and the selected tuner has no unique serial number.")
    device = profile.get("device_index")
    serial = None
    if isinstance(device, str):
        match = _SERIAL.fullmatch(device)
        if match:
            serial = match.group(1)
    elif type(device) is int:
        # Numeric UI selections are safe only after the manager resolves them
        # against a unique, current RTL inventory. Soapy index ordering is not
        # assumed to match the legacy decoder's index ordering.
        serial = profile.get("device_serial")
        if not isinstance(serial, str) or not _SERIAL_VALUE.fullmatch(serial):
            raise RadioDecoderError("The selected tuner has no unique RTL serial. Rescan devices and select a tuner with a readable serial number.")
    if serial:
        return f"driver=rtlsdr,serial={serial}"
    raise RadioDecoderError("Choose a tuner with a unique serial number for xng.")


def resolve_device_serial(device_index: object, inventory: object) -> str:
    """Resolve the UI's current numeric selection to one unique RTL serial.

    `inventory` must be the same fresh, trusted device inventory used by the
    receiver manager for primary/FLARM reservations. It is not discovered by
    assuming xng's Soapy device order matches dump1090's RTL order.
    """
    if not isinstance(inventory, (list, tuple)) or type(device_index) is not int:
        raise RadioDecoderError("Rescan USB devices before starting xng.")
    matches = [item for item in inventory if isinstance(item, dict)
               and str(item.get("index")) == str(device_index)]
    if len(matches) != 1:
        raise RadioDecoderError("The selected USB index is missing or ambiguous. Rescan devices.")
    serial = matches[0].get("serial")
    if not isinstance(serial, str) or not _SERIAL_VALUE.fullmatch(serial):
        raise RadioDecoderError("The selected tuner has no readable serial number and cannot be selected safely by xng.")
    if sum(1 for item in inventory if isinstance(item, dict)
           and isinstance(item.get("serial"), str)
           and item["serial"].casefold() == serial.casefold()) != 1:
        raise RadioDecoderError("The selected tuner serial is duplicated. Select a different uniquely identified tuner.")
    return serial


def _mhz(value: int) -> str:
    return f"{value / 1_000_000:.6f}".rstrip("0").rstrip(".")


def _frequencies(profile: dict[str, Any]) -> tuple[int, int, list[int], float | None]:
    center = profile.get("frequency_hz")
    if type(center) is not int or not 100_000 <= center <= 2_000_000_000:
        raise RadioDecoderError("Enter the centre frequency in Hz for this radio mode.")
    rate = profile.get("sample_rate", 2_400_000)
    if type(rate) is not int or not 48_000 <= rate <= 100_000_000:
        raise RadioDecoderError("The sample rate must be an integer from 48,000 to 100,000,000 samples/s.")
    if rate % 24_000:
        raise RadioDecoderError("Choose a sample rate that is a multiple of 24,000 samples/s.")
    raw_channels = profile.get("channels")
    if raw_channels is None or raw_channels == []:
        channels = [center]
    elif (not isinstance(raw_channels, (list, tuple)) or not raw_channels
          or len(raw_channels) > 32 or any(type(item) is not int for item in raw_channels)):
        raise RadioDecoderError("Channels must be a list of 1 to 32 frequencies in Hz.")
    else:
        channels = list(raw_channels)
    if len(set(channels)) != len(channels):
        raise RadioDecoderError("Channel frequencies must be unique.")
    for frequency in channels:
        if not 100_000 <= frequency <= 2_000_000_000:
            raise RadioDecoderError("A channel frequency is outside the supported range.")
        if abs(frequency - center) > rate / 2:
            raise RadioDecoderError("Every channel must fit within half the configured sample rate of the centre frequency.")
    gain = profile.get("gain")
    if gain is not None and (isinstance(gain, bool) or not isinstance(gain, (int, float))
                             or not math.isfinite(gain) or not -10 <= gain <= 100):
        raise RadioDecoderError("Gain must be between -10 and 100 dB, or omitted for hardware AGC.")
    return center, rate, channels, gain


def resolve_decoder(profile: dict[str, Any], bundle: Bundle, port: int | None = None) -> list[str]:
    """Build argv for one xng mode, with JSON records on stdout.

    `port` is accepted to match the radio source resolver contract. JSON stdout
    is consumed directly by that worker, so the xng network outputs stay off.
    """
    if not isinstance(profile, dict):
        raise RadioDecoderError("A decoder profile must be an object.")
    if profile.get("decoder_id") not in (None, XNG_ID):
        raise RadioDecoderError("Choose the Airframes xng decoder for this mode.")
    protocol = profile.get("protocol")
    if protocol not in _MODE_BY_ID:
        raise RadioDecoderError("This radio mode is not supported by the installed xng integration.")
    mode = _MODE_BY_ID[protocol]
    center, rate, channels, gain = _frequencies(profile)
    argv = [str(xng_executable(bundle)), "listen", "--sdr", _sdr_selector(profile, bundle),
            "--mode", mode[1], "--sample-rate", str(rate), "--center-freq", f"{_mhz(center)}M",
            "--channels", ",".join(_mhz(item) for item in channels), "--json"]
    if gain is not None:
        argv += ["--gain", str(gain)]
    if profile.get("airframes_share_enabled") is True:
        if not mode[3]:
            raise RadioDecoderError("Airframes does not document an ingest format for this radio mode.")
        station = profile.get("station_id")
        if not isinstance(station, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", station):
            raise RadioDecoderError("Enter a valid Airframes station identifier before enabling this feed.")
        argv += ["--feed-airframes", "--station-id", station]
    receiver_pos = profile.get("receiver_pos")
    if receiver_pos is not None:
        if (not isinstance(receiver_pos, (list, tuple)) or len(receiver_pos) != 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                       for v in receiver_pos)
                or not -90 <= receiver_pos[0] <= 90 or not -180 <= receiver_pos[1] <= 180):
            raise RadioDecoderError("Receiver position must be valid latitude and longitude.")
        argv += ["--receiver-pos", f"{receiver_pos[0]},{receiver_pos[1]}"]
    return argv


__all__ = ["RadioDecoderError", "decoder_catalog", "resolve_decoder",
           "resolve_device_key", "resolve_device_serial", "decoder_environment",
           "stable_backend_available", "xng_executable"]
