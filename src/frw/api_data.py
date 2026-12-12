"""Quota-aware, display-only aircraft data from independent API providers."""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypedDict

from .config import ConfigError, protect
from .fr24_api import validate_api_settings
from .api_data_providers import ApiDataProviders, MAX_RETRY_SECONDS, ProviderError

PROVIDERS = ("opensky", "flightaware", "planefinder")
DEFAULT_PROVIDER = {
    "enabled": False,
    "positions": True,
    "flights": True,
    "daily_limit": 25,
    "monthly_limit": 250,
    "min_interval_seconds": 0,
}
DEFAULT_SETTINGS: dict[str, Any] = {"bounds": "", "interval_seconds": 60, "automatic": False,
                    "providers": {name: {**DEFAULT_PROVIDER, "flights": name in ("flightaware", "planefinder")}
                                  for name in PROVIDERS}}
DEFAULT_SETTINGS["providers"]["flightaware"].update(daily_limit=1, monthly_limit=1)
DEFAULT_SETTINGS["providers"]["planefinder"].update(daily_limit=1, monthly_limit=1)
MIN_INTERVAL = 15
MAX_INTERVAL = 3600
MAX_BUDGET = 1_000_000
_IDENT = re.compile(r"^[A-Z0-9][A-Z0-9-]{0,15}$")


class UsageRecord(TypedDict):
    key: str
    used: int


Usage = dict[str, dict[str, UsageRecord]]


def _future_usage(records: dict[str, UsageRecord], day: str, month: str) -> bool:
    return any(records[period]['used'] > 0 and records[period]['key'] > key
               for period, key in (('day', day), ('month', month)))


def _validate_bounds(value: object, required: bool = False) -> str:
    if not isinstance(value, str) or len(value) > 100:
        raise ConfigError("Enter map bounds as north,south,west,east.")
    if not value:
        if required:
            raise ConfigError("Enter map bounds before requesting aircraft positions.")
        return ""
    checked = validate_api_settings({"bounds": value})
    return str(checked["bounds"])


def _validate_credentials(provider: str, value: object) -> dict[str, str]:
    fields = {"opensky": ("client_id", "client_secret"),
              "flightaware": ("api_key",), "planefinder": ("api_key",)}[provider]
    if not isinstance(value, dict) or set(value) - set(fields):
        raise ConfigError("Enter valid provider credentials.")
    if not value:
        return {}
    clean = {}
    for field in fields:
        item = value.get(field, "")
        if not isinstance(item, str) or len(item) > 4096 or any(ord(ch) < 33 or ord(ch) > 126 for ch in item):
            raise ConfigError("Enter valid provider credentials.")
        clean[field] = item
    if not all(clean.values()):
        raise ConfigError("Complete all required provider credential fields.")
    return clean


class ApiDataService:
    """Persists provider preferences and spends bounded quotas fairly."""

    def __init__(self, directory: str | Path, *, providers: ApiDataProviders | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._settings_path = self.directory / "api-data-settings.json"
        self._credentials_path = self.directory / ("api-data-credentials.dpapi" if os.name == "nt" else "api-data-credentials")
        self._usage_path = self.directory / "api-data-usage.json"
        self._provider_state_path = self.directory / "api-data-provider-state.json"
        self._lock = threading.RLock()
        self._busy = False
        self._clock = clock
        self._providers = providers if providers is not None else ApiDataProviders(self.directory)
        self._closed = False
        self._generation = 0
        self._credential_revisions = {name: 0 for name in PROVIDERS}
        self._next_due = 0.0
        self._worker: threading.Thread | None = None
        self._last = {"positions": self._empty("positions"), "flights": self._empty("flights")}
        self._by_provider: dict[str, dict[str, dict[str, Any]]] = {kind: {} for kind in ("positions", "flights")}
        self._settings_error = ""
        self._credentials_error = ""
        self._usage_error = ""
        self._storage_error = ""
        self._messages = {name: "" for name in PROVIDERS}
        self._retry_at = {name: 0.0 for name in PROVIDERS}
        self._cursor = {"positions": 0, "flights": 0}
        self._settings = self._read_settings()
        self._credentials = self._read_credentials()
        self._usage = self._read_usage()
        self._read_provider_state()

    @staticmethod
    def _empty(kind: str) -> dict[str, Any]:
        return {"kind": kind, "provider": "", "message": "No API request yet.", "rows": [], "received_at": None}

    def _read_settings(self) -> dict[str, Any]:
        try:
            saved = json.loads(self._settings_path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict) or set(saved) != set(DEFAULT_SETTINGS):
                raise ValueError
            bounds = _validate_bounds(saved["bounds"])
            interval = saved["interval_seconds"]
            automatic = saved["automatic"]
            if type(interval) is not int or not MIN_INTERVAL <= interval <= MAX_INTERVAL or type(automatic) is not bool:
                raise ValueError
            configs = saved["providers"]
            if not isinstance(configs, dict) or set(configs) != set(PROVIDERS):
                raise ValueError
            result: dict[str, Any] = {"bounds": bounds, "interval_seconds": interval, "automatic": automatic, "providers": {}}
            for name in PROVIDERS:
                entry = configs[name]
                if isinstance(entry, dict):
                    entry.setdefault('min_interval_seconds', 0)
                if not isinstance(entry, dict) or set(entry) != set(DEFAULT_PROVIDER):
                    raise ValueError
                if type(entry['min_interval_seconds']) is not int or not 0 <= entry['min_interval_seconds'] <= 86400:
                    raise ValueError
                for key in ("enabled", "positions", "flights"):
                    if type(entry[key]) is not bool:
                        raise ValueError
                for key in ("daily_limit", "monthly_limit"):
                    if type(entry[key]) is not int or not 1 <= entry[key] <= MAX_BUDGET:
                        raise ValueError
                result["providers"][name] = dict(entry)
            return result
        except FileNotFoundError:
            return copy.deepcopy(DEFAULT_SETTINGS)
        except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
            self._settings_error = "API settings could not be read. Review the API Data settings."
            return copy.deepcopy(DEFAULT_SETTINGS)

    def _read_credentials(self) -> dict[str, dict[str, str]]:
        try:
            raw = self._credentials_path.read_bytes()
            decoded = protect(raw, True) if os.name == "nt" else b""
            saved = json.loads(decoded.decode("utf-8"))
            if not isinstance(saved, dict) or set(saved) - set(PROVIDERS):
                raise ValueError
            return {name: _validate_credentials(name, saved.get(name, {})) for name in PROVIDERS}
        except FileNotFoundError:
            return {name: {} for name in PROVIDERS}
        except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
            self._credentials_error = "Saved API credentials could not be unlocked. Replace them in API Data settings."
            return {name: {} for name in PROVIDERS}

    def _read_usage(self) -> Usage:
        try:
            saved = json.loads(self._usage_path.read_text(encoding="utf-8"))
            if (not isinstance(saved, dict) or set(saved) != set(PROVIDERS)):
                raise ValueError
            usage: Usage = {}
            for name in PROVIDERS:
                entry = saved[name]
                if not isinstance(entry, dict) or set(entry) != {"day", "month"}:
                    raise ValueError
                usage[name] = {}
                for period in ("day", "month"):
                    record = entry.get(period, {})
                    if (not isinstance(record, dict) or set(record) != {"key", "used"}
                            or not isinstance(record["key"], str)
                            or type(record["used"]) is not int or not 0 <= record["used"] <= MAX_BUDGET):
                        raise ValueError
                    date = record["key"] if period == "day" else record["key"] + "-01"
                    if dt.date.fromisoformat(date).isoformat() != date:
                        raise ValueError
                    usage[name][period] = {"key": record["key"], "used": record["used"]}
                if usage[name]['day']['key'][:7] != usage[name]['month']['key']:
                    raise ValueError
            return usage
        except FileNotFoundError:
            now = self._period_keys()
            return {name: {"day": {"key": now[0], "used": 0}, "month": {"key": now[1], "used": 0}}
                    for name in PROVIDERS}
        except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
            self._usage_error = "API usage records could not be read. Requests are paused until the usage file is repaired."
            return {name: {"day": {"key": "", "used": MAX_BUDGET},
                           "month": {"key": "", "used": MAX_BUDGET}} for name in PROVIDERS}

    def _read_provider_state(self) -> None:
        try:
            cursor = self._cursor
            saved = json.loads(self._provider_state_path.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and set(saved) == {"providers", "cursor"}:
                cursor = saved["cursor"]
                if (not isinstance(cursor, dict) or set(cursor) != set(self._cursor)
                        or any(type(index) is not int or not 0 <= index < len(PROVIDERS)
                               for index in cursor.values())):
                    raise ValueError
                saved = saved["providers"]
            if not isinstance(saved, dict) or set(saved) != set(PROVIDERS):
                raise ValueError
            for name, entry in saved.items():
                if (not isinstance(entry, dict) or set(entry) != {"retry_at", "message"}
                        or isinstance(entry["retry_at"], bool)
                        or not isinstance(entry["retry_at"], (int, float))
                        or not 0 <= entry["retry_at"] <= self._clock() + 86400 * 366
                        or not isinstance(entry["message"], str) or len(entry["message"]) > 220):
                    raise ValueError
            self._cursor = cursor
            self._retry_at = {name: float(entry['retry_at']) for name, entry in saved.items()}
            self._messages = {name: entry['message'] for name, entry in saved.items()}
        except FileNotFoundError:
            return
        except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
            self._usage_error = "API provider status could not be read. Requests are paused until the state file is repaired."

    def _save_provider_state(self) -> None:
        if self._usage_error:
            return
        providers = {name: {"retry_at": self._retry_at[name], "message": self._messages[name]}
                     for name in PROVIDERS}
        saved = {"providers": providers, "cursor": self._cursor}
        try:
            self._write_atomic(self._provider_state_path, json.dumps(saved, indent=2).encode("utf-8"))
        except OSError:
            self._storage_error = "API provider status could not be saved. Requests are paused until storage is available."
            raise

    def _period_keys(self) -> tuple[str, str]:
        current = dt.datetime.fromtimestamp(self._clock(), dt.timezone.utc)
        return current.strftime("%Y-%m-%d"), current.strftime("%Y-%m")

    def _public_provider(self, name: str) -> dict[str, Any]:
        entry = self._settings["providers"][name]
        day, month = self._usage[name]["day"], self._usage[name]["month"]
        day_key, month_key = self._period_keys()
        clock_error = _future_usage(self._usage[name], day_key, month_key)
        return {**entry, "has_credentials": bool(self._credentials[name]),
                "used_today": day["used"] if day["key"] >= day_key else 0,
                "used_month": month["used"] if month["key"] >= month_key else 0,
                "message": ('Check the station clock. Usage is dated in the future.' if clock_error else
                            self._messages[name] or self._credentials_error or self._usage_error),
                "retry_at": self._retry_at[name]}

    def settings(self) -> dict[str, Any]:
        with self._lock:
            return {"bounds": self._settings["bounds"], "interval_seconds": self._settings["interval_seconds"],
                    "automatic": self._settings["automatic"],
                    "providers": {name: self._public_provider(name) for name in PROVIDERS},
                "message": self._settings_error or self._usage_error or self._storage_error}

    def configure(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict) or set(patch) - {"bounds", "interval_seconds", "automatic", "providers"}:
            raise ConfigError("Unknown API Data setting.")
        with self._lock:
            candidate = copy.deepcopy(self._settings)
            if "bounds" in patch:
                candidate["bounds"] = _validate_bounds(patch["bounds"])
            if "interval_seconds" in patch:
                interval = patch["interval_seconds"]
                if type(interval) is not int or not MIN_INTERVAL <= interval <= MAX_INTERVAL:
                    raise ConfigError(f"Automatic update interval must be {MIN_INTERVAL}–{MAX_INTERVAL} seconds.")
                candidate["interval_seconds"] = interval
            if "automatic" in patch:
                if type(patch["automatic"]) is not bool:
                    raise ConfigError("Select whether automatic API updates are enabled.")
                candidate["automatic"] = patch["automatic"]
            saved_providers = patch.get("providers", {})
            if not isinstance(saved_providers, dict) or set(saved_providers) - set(PROVIDERS):
                raise ConfigError("Choose a supported API provider.")
            credentials = copy.deepcopy(self._credentials)
            credentials_supplied = set()
            for name, updates in saved_providers.items():
                if not isinstance(updates, dict) or set(updates) - (set(DEFAULT_PROVIDER) | {"credentials"}):
                    raise ConfigError("Unknown provider setting.")
                entry = candidate["providers"][name]
                credential_update = None
                for key, value in updates.items():
                    if key == "credentials":
                        if value is not None:
                            credentials[name] = _validate_credentials(name, value)
                            credentials_supplied.add(name)
                            credential_update = credentials[name]
                    elif key == 'min_interval_seconds':
                        if type(value) is not int or not 0 <= value <= 86400:
                            raise ConfigError('Provider spacing must be between 0 and 86,400 seconds.')
                        entry[key] = value
                    elif key in ("enabled", "positions", "flights"):
                        if type(value) is not bool:
                            raise ConfigError("Select valid provider options.")
                        if name == "opensky" and key == "flights" and value:
                            raise ConfigError("OpenSky supports regional positions. Choose another provider for named flights.")
                        entry[key] = value
                    else:
                        if type(value) is not int or not 1 <= value <= MAX_BUDGET:
                            raise ConfigError(f"{key.replace('_', ' ').capitalize()} must be between 1 and {MAX_BUDGET}.")
                        entry[key] = value
                if credential_update == {} and entry["enabled"]:
                    entry["enabled"] = False
                if entry["enabled"] and not credentials[name] and name != "opensky":
                    raise ConfigError("Save API credentials before enabling this provider.")
            if self._credentials_error and credentials_supplied:
                for name in PROVIDERS:
                    if not credentials[name]:
                        candidate["providers"][name]["enabled"] = False
            for name in PROVIDERS:
                if candidate["providers"][name]["enabled"] and not credentials[name] and name != "opensky":
                    raise ConfigError("Save provider credentials before enabling this provider.")
            if candidate["automatic"] and not candidate["bounds"]:
                raise ConfigError("Enter map bounds before enabling automatic position updates.")
            credentials_changed = (credentials != self._credentials
                                   or bool(self._credentials_error and credentials_supplied))
            credentials_reset = {name for name in credentials_supplied
                                 if credentials[name] != self._credentials[name] or self._credentials_error}
            opensky_credentials_changed = "opensky" in credentials_reset
            next_opensky_credential_revision = self._credential_revisions["opensky"] + 1
            old_settings = self._settings
            credentials_bytes = json.dumps(credentials, separators=(",", ":")).encode("utf-8")
            if credentials_changed and any(credentials.values()) and os.name != "nt":
                raise ConfigError("Secure API credential storage requires Windows DPAPI.")
            previous_credentials = None
            if credentials_changed:
                try:
                    previous_credentials = self._credentials_path.read_bytes()
                except FileNotFoundError:
                    pass
            if opensky_credentials_changed:
                self._forget_provider_credentials("opensky", next_opensky_credential_revision)
            try:
                if credentials_changed:
                    if any(credentials.values()):
                        self._write_atomic(self._credentials_path, protect(credentials_bytes))
                    else:
                        self._credentials_path.unlink(missing_ok=True)
                self._write_atomic(self._settings_path, json.dumps(candidate, indent=2).encode("utf-8"))
            except OSError:
                if credentials_changed:
                    if previous_credentials is None:
                        self._credentials_path.unlink(missing_ok=True)
                    else:
                        self._write_atomic(self._credentials_path, previous_credentials)
                if opensky_credentials_changed:
                    self._forget_provider_credentials("opensky", self._credential_revisions["opensky"])
                raise
            self._settings = candidate
            self._credentials = credentials
            if opensky_credentials_changed:
                self._credential_revisions["opensky"] = next_opensky_credential_revision
            for name in credentials_reset:
                self._retry_at[name] = 0.0
                self._messages[name] = ""
            self._save_provider_state()
            self._settings_error = ""
            if credentials_reset:
                self._credentials_error = ""
            self._generation += 1
            self._next_due = 0.0
            if old_settings["bounds"] != candidate["bounds"]:
                self._last["positions"] = self._empty("positions")
                self._by_provider["positions"].clear()
            for name in PROVIDERS:
                for kind in ("positions", "flights"):
                    if (name in credentials_reset or not candidate["providers"][name]["enabled"]
                            or not candidate["providers"][name][kind]):
                        self._by_provider[kind].pop(name, None)
                        if self._last[kind].get('provider') == name:
                            self._last[kind] = self._empty(kind)
            for kind in ("positions", "flights"):
                if not any(entry["enabled"] and entry[kind] for entry in candidate["providers"].values()):
                    self._last[kind] = self._empty(kind)
                    self._by_provider[kind].clear()
            return self.settings()

    @staticmethod
    def _write_atomic(path: Path, payload: bytes) -> None:
        temporary = path.with_name(path.name + ".tmp")
        try:
            with open(temporary, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _save_usage(self) -> None:
        try:
            self._write_atomic(self._usage_path, json.dumps(self._usage, indent=2).encode("utf-8"))
        except OSError:
            self._storage_error = "API usage could not be saved. Requests are paused to protect the local budget."
            raise

    def _forget_provider_credentials(self, provider: str, revision: int | None = None) -> None:
        forget = getattr(self._providers, "forget_credentials", None)
        if callable(forget):
            if revision is None:
                forget(provider)
            else:
                forget(provider, revision=revision)

    def _charge(self, name: str) -> bool:
        day_key, month_key = self._period_keys()
        used = self._usage[name]
        if _future_usage(used, day_key, month_key):
            return False
        for period, key in (("day", day_key), ("month", month_key)):
            if used[period]["key"] != key:
                used[period] = {"key": key, "used": 0}
        entry = self._settings["providers"][name]
        if (self._usage_error or self._storage_error or used["day"]["used"] >= entry["daily_limit"]
                or used["month"]["used"] >= entry["monthly_limit"]):
            return False
        used["day"]["used"] += 1
        used["month"]["used"] += 1
        self._save_usage()
        return True

    def _eligible(self, name: str, kind: str) -> tuple[bool, str]:
        entry = self._settings["providers"][name]
        if not entry["enabled"] or not entry[kind]:
            return False, "Provider or request type is disabled."
        if kind == "flights" and name == "opensky":
            return False, "OpenSky does not provide individual flight lookups."
        if kind == "positions" and not self._settings["bounds"]:
            return False, "Enter map bounds before requesting aircraft positions."
        if name != "opensky" and not self._credentials[name]:
            return False, "Save provider credentials before requesting data."
        if name == "opensky" and self._credentials_error:
            return False, "Saved OpenSky credentials could not be unlocked. Replace or remove them before retrying."
        if self._retry_at[name] > self._clock():
            return False, self._messages[name] or "Provider cooldown is active."
        day, month = self._usage[name]["day"], self._usage[name]["month"]
        keys = self._period_keys()
        if _future_usage(self._usage[name], *keys):
            return False, 'Check the station clock. Usage is dated in the future.'
        if (self._usage_error or self._storage_error
                or day["key"] == keys[0] and day["used"] >= self._settings["providers"][name]["daily_limit"]
                or month["key"] == keys[1] and month["used"] >= self._settings["providers"][name]["monthly_limit"]):
            return False, "Local request budget is exhausted."
        return True, ""

    def refresh(self, kind: str = "positions", ident: str = "", provider: str = '') -> dict[str, Any]:
        if kind not in ("positions", "flights"):
            raise ConfigError("Choose aircraft positions or one flight lookup.")
        if not isinstance(provider, str) or (provider and provider not in PROVIDERS):
            raise ConfigError('Choose a known provider or balanced routing.')
        if provider == 'opensky' and kind == 'flights':
            raise ConfigError('OpenSky supports regional positions, not named flight requests.')
        if kind == "flights":
            if not isinstance(ident, str) or not _IDENT.fullmatch(ident.strip().upper()):
                raise ConfigError("Enter a flight number, callsign or registration of up to 16 letters, digits or hyphens.")
            ident = ident.strip().upper()
        elif ident:
            raise ConfigError("Position lookups use the configured map bounds.")
        with self._lock:
            if self._closed:
                raise ConfigError("API data service is closed.")
            if kind == "positions":
                _validate_bounds(self._settings["bounds"], required=True)
            if self._storage_error:
                raise ConfigError(self._storage_error)
            if self._busy:
                return {"kind": kind, "provider": "", "message": "Another API data request is already underway.",
                        "rows": [], "received_at": None}
            self._busy = True
            generation = self._generation
            all_names = [name for name in PROVIDERS if kind != "flights" or name != "opensky"]
            cursor = self._cursor[kind] % len(all_names)
            order = [provider] if provider else all_names[cursor:] + all_names[:cursor]
        failures = []
        try:
            for name in order:
                with self._lock:
                    if generation != self._generation or self._closed:
                        return copy.deepcopy(self._last[kind])
                    eligible, reason = self._eligible(name, kind)
                    if not eligible:
                        failures.append(f"{name}: {reason}")
                        continue
                    if not self._charge(name):
                        failures.append(f"{name}: local request budget is exhausted.")
                        continue
                    spacing = self._settings['providers'][name]['min_interval_seconds']
                    if spacing:
                        self._retry_at[name] = self._clock() + spacing
                        self._messages[name] = 'Waiting for the configured provider interval.'
                        self._save_provider_state()
                    credentials: dict[str, Any] = dict(self._credentials[name])
                    if name == "opensky":
                        credentials["_credential_revision"] = self._credential_revisions[name]
                    bounds = self._settings["bounds"]
                try:
                    rows, remaining = self._providers.fetch(name, kind, bounds=bounds, ident=ident,
                                                            credentials=credentials)
                    if not isinstance(rows, list):
                        raise ProviderError("Provider returned an invalid data response.")
                except ProviderError as error:
                    with self._lock:
                        if generation != self._generation or self._closed:
                            return copy.deepcopy(self._last[kind])
                        retry = error.retry_after
                        try:
                            retry = int(retry) if retry is not None else None
                        except (ValueError, TypeError, OverflowError):
                            retry = None
                        if retry is None:
                            retry = 86400 if error.status in (401, 402, 403) else 300 if error.status == 429 else 60
                        retry = min(MAX_RETRY_SECONDS, max(15, retry))
                        self._retry_at[name] = max(self._retry_at[name], self._clock() + retry)
                        self._messages[name] = f"{str(error)[:160]} Retry in {int(self._retry_at[name] - self._clock())} seconds."
                        self._cursor[kind] = (all_names.index(name) + 1) % len(all_names)
                        self._save_provider_state()
                        failures.append(f"{name}: {self._messages[name]}")
                    continue
                except Exception:
                    with self._lock:
                        if generation != self._generation or self._closed:
                            return copy.deepcopy(self._last[kind])
                        self._retry_at[name] = max(self._retry_at[name], self._clock() + 60)
                        self._messages[name] = f'Provider request failed. Retry in {int(self._retry_at[name] - self._clock())} seconds.'
                        self._cursor[kind] = (all_names.index(name) + 1) % len(all_names)
                        self._save_provider_state()
                        failures.append(f"{name}: {self._messages[name]}")
                    continue
                received = self._clock()
                with self._lock:
                    if generation != self._generation or self._closed:
                        return copy.deepcopy(self._last[kind])
                    self._cursor[kind] = (all_names.index(name) + 1) % len(all_names)
                    self._retry_at[name] = received + spacing if spacing else 0.0
                    self._messages[name] = (f"{remaining} provider credits remaining."
                                             if isinstance(remaining, int) else "Request completed.")
                    if spacing:
                        self._messages[name] += f' Provider interval: {spacing} seconds.'
                    if remaining == 0:
                        self._retry_at[name] = received + 86400
                        self._messages[name] = "Provider credits are at zero. Paused for 24 hours before rechecking."
                    self._save_provider_state()
                    result: dict[str, Any] = {"kind": kind, "provider": name, "message": self._messages[name],
                              "rows": copy.deepcopy(rows), "received_at": received}
                    if kind == "flights":
                        result['ident'] = ident
                    self._last[kind] = result
                    self._by_provider[kind][name] = copy.deepcopy(result)
                    return copy.deepcopy(result)
            message = "; ".join(failures) if failures else "No enabled provider can serve this request."
            result = {"kind": kind, "provider": "", "message": message[:360], "rows": [], "received_at": None}
            with self._lock:
                if generation == self._generation and not self._closed:
                    self._last[kind] = result
            return copy.deepcopy(result)
        finally:
            with self._lock:
                self._busy = False

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._last)

    def provider_snapshot(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Return the latest successful result per provider without changing the legacy snapshot."""
        with self._lock:
            return copy.deepcopy(self._by_provider)

    def provider_results(self, kind: str) -> tuple[tuple[str, dict[str, Any]], ...]:
        """Return cached result references for an internal identity filter.

        Results are replaced as a whole and never modified after insertion, so
        detail reads can inspect their rows without deep-copying every regional
        response on each aircraft refresh.
        """
        if kind not in ('positions', 'flights'):
            return ()
        with self._lock:
            return tuple(self._by_provider[kind].items())

    def provider_result(self, kind: str, provider: str) -> dict[str, Any] | None:
        if kind not in ('positions', 'flights'):
            return None
        with self._lock:
            return self._by_provider[kind].get(provider)

    def tick(self) -> bool:
        with self._lock:
            if (self._closed or self._storage_error or self._usage_error or not self._settings["automatic"]
                    or self._next_due > self._clock()):
                return False
            if self._worker is not None and self._worker.is_alive():
                return False
            if not any(self._eligible(name, "positions")[0] for name in PROVIDERS):
                self._next_due = self._clock() + self._settings["interval_seconds"]
                return False
            self._next_due = self._clock() + self._settings["interval_seconds"]
            self._worker = threading.Thread(target=self._automatic_refresh, daemon=True,
                                            name="api-data-refresh")
            self._worker.start()
            return True

    def _automatic_refresh(self) -> None:
        try:
            self.refresh("positions")
        except Exception:
            with self._lock:
                if not self._storage_error:
                    self._settings_error = "Automatic API refresh encountered a local error. Review API Data settings."

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._generation += 1
            self._forget_provider_credentials("opensky")
