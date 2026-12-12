"""Aircraft map categories and the ResponseWatchSA firefighting role key."""
from __future__ import annotations

import re

# Keys use the identification message typecode, NOT the most recent message's
# typecode (which will usually be a position/velocity message).
CATEGORY_SYMBOLS = {
    (4, 1): 'light', (4, 2): 'small', (4, 3): 'large',
    (4, 4): 'vortex', (4, 5): 'heavy', (4, 6): 'performance', (4, 7): 'helicopter',
    (3, 1): 'glider', (3, 2): 'balloon', (3, 3): 'parachute',
    (3, 4): 'ultralight', (3, 6): 'uav', (3, 7): 'space',
    (2, 1): 'vehicle', (2, 3): 'vehicle',
    (2, 4): 'obstacle', (2, 5): 'obstacle', (2, 6): 'obstacle', (2, 7): 'obstacle',
}

# Label, nominal height in logical pixels. Size indicates category, not true scale.
SYMBOLS = {
    'unknown': ('Unknown category', 28),
    'light': ('Light aircraft', 24),
    'small': ('Small aircraft · medium 1', 29),
    'large': ('Large aircraft · medium 2', 34),
    'vortex': ('High-vortex aircraft', 36),
    'heavy': ('Heavy aircraft', 40),
    'performance': ('High-performance aircraft', 32),
    'helicopter': ('Helicopter / rotorcraft', 32),
    'glider': ('Glider / sailplane', 32),
    'balloon': ('Lighter-than-air', 28),
    'parachute': ('Parachutist / skydiver', 26),
    'ultralight': ('Ultralight / hang-glider / paraglider', 28),
    'uav': ('Uncrewed aircraft', 28),
    'space': ('Space / transatmospheric vehicle', 32),
    'vehicle': ('Surface vehicle', 24),
    'obstacle': ('Ground obstacle', 24),
}

# Keep the role pictograms separate from the received emitter categories.
FIREFIGHTING_ROLES = {
    'air_observer': {
        'label': 'Air Observers', 'tag': 'AIR OBSERVER', 'symbol': 'light',
        'fill': '#f97316', 'stroke': '#7c2d12',
        'description': 'Aerial observation, reconnaissance and fire-edge mapping.',
    },
    'helitak': {
        'label': 'Helitak', 'tag': 'HELITAK', 'symbol': 'helicopter',
        'fill': '#ea580c', 'stroke': '#7c2d12',
        'description': 'Helicopters used for water or retardant drops and crew support.',
    },
    'firebird': {
        'label': 'Firebird', 'tag': 'FIREBIRD', 'symbol': 'helicopter',
        'fill': '#ef4444', 'stroke': '#7f1d1d',
        'description': 'Rotary-wing command, coordination and specialist support.',
    },
    'firespotter': {
        'label': 'Firespotter', 'tag': 'FIRESPOTTER', 'symbol': 'light',
        'fill': '#fb923c', 'stroke': '#9a3412',
        'description': 'Aircraft used to spot ignitions, smoke and fire spread.',
    },
    'birddog': {
        'label': 'Birddog', 'tag': 'BIRDDOG', 'symbol': 'small',
        'fill': '#dc2626', 'stroke': '#7f1d1d',
        'description': 'Lead aircraft coordinating air tankers and waterbombers.',
    },
}


def firefighting_role(row: dict[str, object]) -> str | None:
    """Return a recognised display role or match a ResponseWatchSA callsign convention."""
    supplied = row.get('firefighting_role')
    if isinstance(supplied, str) and supplied in FIREFIGHTING_ROLES:
        return supplied
    callsign = str(row.get('callsign') or '').strip().upper()
    if 'HELITAK' in callsign or callsign.startswith('HTK'):
        return 'helitak'
    if 'FIREBIRD' in callsign or re.fullmatch(r'FB[0-9]{1,3}', callsign):
        return 'firebird'
    if 'FIRESPOT' in callsign or 'SPOTTER' in callsign or callsign.startswith('FSP'):
        return 'firespotter'
    if 'BIRDDOG' in callsign or re.fullmatch(r'BD[0-9]{1,3}', callsign):
        return 'birddog'
    if 'OBSERVER' in callsign or 'AIROBS' in callsign:
        return 'air_observer'
    return None


def aircraft_key() -> dict[str, object]:
    """The local browser uses the same key as the native map, including in offline mode."""
    return {
        'symbols': {key: {'label': label, 'size': size} for key, (label, size) in SYMBOLS.items()},
        'roles': {key: spec.copy() for key, spec in FIREFIGHTING_ROLES.items()},
    }


def aircraft_symbol(row: dict[str, object]) -> str:
    """Only a complete received category pair selects a specific silhouette.

    Aircraft._view expires both fields after the identity TTL. A bare category,
    callsign, speed or on-ground state cannot establish a type or propulsion.
    """
    tc, category = row.get('category_typecode'), row.get('category')
    if type(tc) is not int or type(category) is not int:
        return 'unknown'
    return CATEGORY_SYMBOLS.get((tc, category), 'unknown')


def symbol_label(row: dict[str, object]) -> str:
    return SYMBOLS[aircraft_symbol(row)][0]


def symbol_radius(symbol: str) -> float:
    # All paths fit within a unit-radius circle; include outline and click margin.
    return max(20, SYMBOLS.get(symbol, SYMBOLS['unknown'])[1] / 2 + 3)
