"""Tests for the South Australia-locked ResponseWatch SA feed projection."""
from __future__ import annotations

from frw.responsewatch_feed import (
    SA_BOUNDS,
    ResponseWatchFeedPublisher,
    build_sa_feed_snapshot,
    in_sa_bounds,
)


def test_in_sa_bounds_accepts_sa_and_rejects_interstate():
    assert in_sa_bounds(-34.945, 138.531) is True  # Adelaide (YPAD)
    assert in_sa_bounds(-37.82, 140.78) is True    # Mount Gambier
    assert in_sa_bounds(-27.0, 134.0) is True      # Far North SA
    assert in_sa_bounds(-33.86, 151.20) is False   # Sydney (NSW)
    assert in_sa_bounds(-37.81, 144.96) is False   # Melbourne (VIC)
    assert in_sa_bounds(float('nan'), 138.5) is False
    assert in_sa_bounds(None, 138.5) is False


def test_build_sa_feed_snapshot_filters_non_sa_and_sanitizes_fields():
    status = {
        'state': 'receiving',
        'messages_per_second': 42.5,
        'aircraft': [
            {
                'icao': '7c6b0a',
                'callsign': 'QLK561D ',
                'latitude': -34.95,
                'longitude': 138.53,
                'altitude_ft': 2024,
                'groundspeed_kt': 188,
                'track': 215,
                'vertical_rate_fpm': -640,
                'squawk': '1234',
                'category_typecode': 4,
                'category': 2,
                'trail': [[-34.92, 138.56], [-33.86, 151.20]],
                'private_path': 'C:\\Users\\secret\\file.txt',
                'planefinder': {'registration': 'VH-QOA', 'type': 'DH8D'},
            },
            {
                'icao': '7C1234',
                'callsign': 'SYD999',
                'latitude': -33.86,
                'longitude': 151.20,
                'altitude_ft': 15000,
            },
            {
                'icao': '7C9999',
                'callsign': 'NOPOS',
            },
        ],
        'flarm': {
            'tracks': [
                {'id': 'fl1', 'callsign': 'GLD1', 'latitude': -34.5, 'longitude': 138.9, 'expires_at': 2000},
                {'id': 'fl2', 'callsign': 'VIC1', 'latitude': -37.8, 'longitude': 144.9, 'expires_at': 2000},
            ]
        },
    }
    snap = build_sa_feed_snapshot(
        status,
        {'latitude': -34.945, 'longitude': 138.531},
        now_ts=1000.0,
    )
    assert snap['region'] == 'SA'
    assert snap['bounds'] == SA_BOUNDS
    assert snap['stats']['positioned'] == 1
    assert snap['stats']['withoutCoordinates'] == 1
    assert snap['stats']['flarmTracks'] == 1
    assert len(snap['aircraft']) == 1
    ac = snap['aircraft'][0]
    assert ac['icao'] == '7C6B0A'
    assert ac['callsign'] == 'QLK561D'
    assert ac['symbol'] == 'small'
    assert ac['flow'] == 'arrival'
    assert ac['registration'] == 'VH-QOA'
    assert ac['trail'] == [[-34.92, 138.56]]
    assert 'private_path' not in ac


def test_publisher_stays_disabled_unless_https_and_enabled():
    pub = ResponseWatchFeedPublisher(endpoint='http://insecure.local/ingest', token='abc', enabled=True)
    assert pub.enabled is False
    assert pub.push_once({'aircraft': []}) is False
