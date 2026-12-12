"""Fail-closed monthly FlightAware allowance guard."""
from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import threading
import time
from collections.abc import Callable
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from pathlib import Path
from typing import TypedDict

from .api_data_providers import ProviderError, RequestJson, _finite


class Reservation(TypedDict):
    created_at: float
    month: str
    cost_mills: int


class FlightAwareAllowance:
    """Keep AeroAPI data requests under a conservative USD 5 monthly limit.

    AeroAPI usage aggregates update every ten minutes. Local reservations remain
    in an atomic, credential-free ledger for fifteen minutes so concurrent and
    newly submitted requests account for charges not yet present in that feed.
    """

    FREE_LIMIT_MILLS = 5000
    SEARCH_COST_MILLS = 50
    IDENT_COST_MILLS = 5
    RESERVATION_SECONDS = 15 * 60
    MAX_RESERVATIONS = 1024

    def __init__(self, directory: Path | str | None = None, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._path = (Path(directory) / 'api-data-flightaware-reservations.json'
                      if directory is not None else None)
        self._memory_reservations: list[Reservation] = []

    def reserve(self, *, api_key: str, named_lookup: bool, request: RequestJson) -> None:
        """Verify month-to-date usage, then persist a request-cost reservation."""
        current_time = self._clock()
        month = _month_start(current_time)
        cost = self.IDENT_COST_MILLS if named_lookup else self.SEARCH_COST_MILLS
        with self._lock:
            reservations = self._read_reservations()
            reservations = [item for item in reservations
                            if item['month'] == month
                            and current_time - item['created_at'] < self.RESERVATION_SECONDS]
            if len(reservations) >= self.MAX_RESERVATIONS:
                raise ProviderError('FlightAware free allowance could not be verified safely. Try again later.')
            try:
                usage, _headers = request(
                    'https://aeroapi.flightaware.com/aeroapi/account/usage',
                    {'start': month, 'all_keys': 'true'},
                    {'Accept': 'application/json', 'x-apikey': api_key})
            except ProviderError as error:
                raise ProviderError(
                    'FlightAware free allowance could not be verified. The request was stopped.',
                    retry_after=error.retry_after, status=error.status) from None
            spend = _usage_cost_mills(usage)
            if spend is None:
                raise ProviderError('FlightAware free allowance returned invalid usage data. The request was stopped.')
            pending = sum(item['cost_mills'] for item in reservations)
            if spend + cost > self.FREE_LIMIT_MILLS:
                raise ProviderError(
                    'FlightAware free allowance is exhausted. Use another enabled provider.',
                    retry_after=_seconds_until_next_month(current_time), status=402)
            if spend + pending + cost > self.FREE_LIMIT_MILLS:
                oldest = min(item['created_at'] for item in reservations)
                delay = max(1, int(oldest + self.RESERVATION_SECONDS - current_time))
                raise ProviderError(
                    'FlightAware requests are waiting for recent usage to appear in its account totals.',
                    retry_after=delay, status=429)
            reservations.append({'created_at': current_time, 'month': month, 'cost_mills': cost})
            self._write_reservations(reservations)

    def _read_reservations(self) -> list[Reservation]:
        if self._path is None:
            return list(self._memory_reservations)
        try:
            with self._path.open('rb') as stream:
                raw = stream.read(256 * 1024 + 1)
        except FileNotFoundError:
            return []
        except (OSError, UnicodeError):
            raise ProviderError('FlightAware allowance state could not be read safely.') from None
        if len(raw) > 256 * 1024:
            raise ProviderError('FlightAware allowance state is too large to verify safely.')
        try:
            payload = json.loads(raw.decode('utf-8'))
        except (ValueError, RecursionError):
            raise ProviderError('FlightAware allowance state is invalid. The request was stopped.') from None
        reservations = payload.get('reservations') if isinstance(payload, dict) else None
        if not isinstance(reservations, list) or len(reservations) > self.MAX_RESERVATIONS:
            raise ProviderError('FlightAware allowance state is invalid. The request was stopped.')
        checked: list[Reservation] = []
        for item in reservations:
            if (not isinstance(item, dict) or set(item) != {'created_at', 'month', 'cost_mills'}
                    or not _finite(item.get('created_at'), 0, 253402300799)
                    or not isinstance(item.get('month'), str)
                    or type(item.get('cost_mills')) is not int
                    or item['cost_mills'] not in (self.SEARCH_COST_MILLS, self.IDENT_COST_MILLS)):
                raise ProviderError('FlightAware allowance state is invalid. The request was stopped.')
            try:
                recorded_month = _month_start(item['created_at'])
            except (ValueError, OverflowError, OSError):
                raise ProviderError('FlightAware allowance state is invalid. The request was stopped.') from None
            if recorded_month != item['month']:
                raise ProviderError('FlightAware allowance state is invalid. The request was stopped.')
            checked.append({'month': recorded_month, 'created_at': item['created_at'], 'cost_mills': item['cost_mills']})
        return checked

    def _write_reservations(self, reservations: list[Reservation]) -> None:
        if self._path is None:
            self._memory_reservations = reservations
            return
        temporary = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(prefix=self._path.name + '.', dir=self._path.parent)
            with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
                json.dump({'reservations': reservations}, stream, separators=(',', ':'))
                stream.flush()
                os.fsync(stream.fileno())
            if os.name != 'nt':
                os.chmod(temporary, 0o600)
            os.replace(temporary, self._path)
        except OSError:
            try:
                if temporary is not None:
                    os.unlink(temporary)
            except OSError:
                pass
            raise ProviderError('FlightAware allowance state could not be saved safely.') from None


def _month_start(timestamp: float) -> str:
    value = dt.datetime.fromtimestamp(timestamp, tz=dt.timezone.utc)
    return value.replace(day=1, hour=0, minute=0, second=0, microsecond=0).date().isoformat()


def _seconds_until_next_month(timestamp: float) -> int:
    current = dt.datetime.fromtimestamp(timestamp, tz=dt.timezone.utc)
    if current.month == 12:
        following = dt.datetime(current.year + 1, 1, 1, tzinfo=dt.timezone.utc)
    else:
        following = dt.datetime(current.year, current.month + 1, 1, tzinfo=dt.timezone.utc)
    return max(1, min(86400, int((following - current).total_seconds())))


def _usage_cost_mills(payload: object) -> int | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get('total_cost')
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        text = str(value)
        if len(text) > 64:
            return None
        amount = Decimal(text)
        if not amount.is_finite() or amount < 0 or not -24 <= amount.adjusted() <= 12:
            return None
        return int((amount * 1000).to_integral_value(rounding=ROUND_CEILING))
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        return None
