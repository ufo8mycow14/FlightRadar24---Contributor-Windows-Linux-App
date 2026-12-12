"""Presentation-safe station measurements shared by the native and loopback clients."""
from __future__ import annotations

import math
from collections import deque
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Literal, TypedDict

from .receiver_hardware import input_label


class Reception(TypedDict):
    state: str
    label: str
    mode: Literal['receiver', 'playback', 'snapshot']
    source: str
    guidance: str
    age_seconds: float | None
    counts: list[int | None]
    tracked: int
    positioned: int
    summary: str


class StationChange(TypedDict):
    utc: str
    label: str
    source: str


class Reading(TypedDict):
    utc: str
    changes: list[StationChange]
    destination: Literal['logs', 'receiver', 'performance']
    action: str


class StationJournal:
    """Record changes seen by this controller, not unobserved time between polls."""

    def __init__(self) -> None:
        self._changes: deque[StationChange] = deque(maxlen=24)
        self._last_sample = -1
        self._lock = Lock()

    def observe(self, pulse: Reception, sample: int, now: float) -> Reading:
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        destination: Literal['logs', 'receiver', 'performance']
        if pulse['state'] in ('error', 'reconnecting', 'unknown'):
            destination, action = 'logs', 'Review diagnostics'
        elif pulse['state'] in ('stopped', 'complete', 'delayed', 'waiting', 'starting') or pulse['mode'] != 'receiver':
            destination, action = 'receiver', 'Check receiver settings'
        else:
            destination, action = 'performance', 'Inspect receiver performance'
        with self._lock:
            if sample > self._last_sample:
                self._last_sample = sample
                previous = self._changes[0] if self._changes else None
                if not previous or previous['label'] != pulse['label'] or previous['source'] != pulse['source']:
                    self._changes.appendleft(StationChange(utc=stamp, label=pulse['label'], source=pulse['source']))
            changes = [event.copy() for event in self._changes]
        return Reading(utc=stamp, changes=changes, destination=destination, action=action)


_STATES = {
    'stopped': ('Stopped', 'Start the receiver when you are ready. Previous observations are not current.'),
    'starting': ('Starting', 'Opening the selected input. Waiting for receiver status.'),
    'reconnecting': ('Reconnecting', 'Check the input connection. The receiver is retrying automatically.'),
    'error': ('Input error', 'Open Logs and diagnostics to check the input before restarting.'),
    'complete': ('Playback complete', 'The recording has ended. No live reception is shown.'),
    'playback': ('Recorded playback', 'These reports come from an I/Q file, not live reception.'),
    'snapshot': ('Display only', 'Radarcape supplies snapshots, not raw messages or upload confirmation.'),
    'waiting': ('Waiting for data', 'The input is open. No accepted report has arrived yet.'),
    'quiet': ('Quiet input', 'No accepted report for 30 seconds. Check the source and local traffic.'),
    'delayed': ('Snapshot delayed', 'No new snapshot for 30 seconds. Check the Radarcape connection.'),
    'recent': ('Receiving', 'Recent reports from this receiver. Upload status is shown separately.'),
    'unknown': ('Status unknown', 'Wait for the next status update or check Logs and diagnostics.'),
}


def _number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1e12 and math.isfinite(value):
        return float(value)
    return None


def station_pulse(status: dict[str, Any], now: float) -> Reception:
    source = status.get('input') or ''
    mode: Literal['receiver', 'playback', 'snapshot'] = (
        'snapshot' if source == 'radarcape-http' else 'playback' if source == 'iq-file' else 'receiver')
    transport = status.get('state')
    started = _number(status.get('started'))
    elapsed = max(0, now - started) if started is not None else None
    rows = status.get('aircraft') or []
    age = _number(status.get('last_message_age'))
    if mode == 'snapshot':
        snapshot = status.get('radarcape') or {}
        rows = snapshot.get('display_aircraft') or []
        updated = _number(snapshot.get('updated_at'))
        age = round(now - updated, 1) if updated is not None and updated <= now else None

    counts: list[int | None] = []
    if transport != 'receiving':
        state = transport if transport in ('starting', 'stopped', 'reconnecting', 'error') else 'unknown'
        if transport == 'playback complete':
            state = 'complete'
        rows, age = [], None
    elif mode == 'snapshot':
        state = 'delayed' if (age if age is not None else elapsed or 0) >= 30 else 'snapshot'
    else:
        if mode == 'playback':
            state = 'playback'
        elif (age if age is not None else elapsed or 0) >= 30:
            state = 'quiet'
        else:
            state = 'recent' if age is not None else 'waiting'
        bins = status.get('message_intervals') or []
        if len(bins) == 12 and all(type(count) is int and count >= 0 for count in bins):
            counts = [count if count or (elapsed is not None and elapsed >= (11 - index) * 5) else None
                      for index, count in enumerate(bins)]

    label, guidance = _STATES[state]
    source_name = input_label(source)
    positioned = sum(row.get('latitude') is not None and row.get('longitude') is not None for row in rows)
    summary = f'{source_name} · {label} · {len(rows)} aircraft · {positioned} with positions'
    if age is not None:
        item = 'snapshot' if mode == 'snapshot' else 'report'
        summary += f' · Last {item} {age:g} s ago'
    if counts:
        summary += f' · {sum(count or 0 for count in counts)} reports in the last 60 s'
    return Reception(state=state, label=label, mode=mode, source=source_name, guidance=guidance,
                     age_seconds=age, counts=counts, tracked=len(rows), positioned=positioned, summary=summary)
