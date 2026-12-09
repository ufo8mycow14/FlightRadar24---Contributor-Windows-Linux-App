# FLARM receiver integration

## Scope

The secondary receiver is a receive-only local FLARM display path. It decodes the 24-byte Legacy Air V6/V7 position frames supported by the pinned SoftRF implementation. It does not transmit FLARM packets, send these observations to Flightradar24 or Plane Finder, or resolve registrations and pilot details. Support for this implementation does not establish support for every FLARM revision or every message type.

The input to [flarm_legacy.py](../src/frw/flarm_legacy.py) is a CRC-checked 24-byte payload from the local radio adapter. The decoder needs the receive UTC timestamp and the station's latitude and longitude to decrypt/unwrap the position. The adapter owns radio tuning, timing, demodulation, Manchester decoding and CRC validation.

Australian FLARM equipment uses the 917.0–926.6 MHz band in the cited FLARM installation manual. This is different from the 868 MHz band used in some other regions. The receiver scans the Australian channel plan only; it does not guarantee reception of each aircraft in that band. An aircraft must transmit a supported FLARM message within the antenna's reception range. Terrain, antenna placement, transmitter settings, frequency-plan differences and timing affect coverage.

## Privacy and identity handling

The decoder suppresses anonymous-address, stealth and no-track reports before supplying any coordinates to the map. A privacy event contains only the decoded address and receive time, for the local service to remove a matching in-memory track. It must not be logged, displayed, persisted or sent to an external provider. Aircraft identifiers are held only in volatile memory for short-lived local track updates; changing identifiers are not joined into a continuing identity or history.

Permitted local tracks expire after 30 seconds. FLARM traffic is separate from ADS-B reception, recording, provider sharing and aircraft-detail enrichment. The visible count reflects the local receiver's current tracks, not all aircraft nearby.

## Supported source and licence boundary

The decoder adapts only receive-side functions from [SoftRF `Legacy.cpp`](https://github.com/lyusupov/SoftRF/blob/e25313547f49654e4c23336ac08a6865e78d784b/software/firmware/source/SoftRF/src/protocol/radio/Legacy.cpp) and the corresponding [header](https://github.com/lyusupov/SoftRF/blob/e25313547f49654e4c23336ac08a6865e78d784b/software/firmware/source/SoftRF/src/protocol/radio/Legacy.h), pinned at commit `e25313547f49654e4c23336ac08a6865e78d784b` (5 December 2026). The upstream repository is GPL-3.0; the adaptation preserves the upstream attribution and is GPL-3.0-or-later. No encoder, transmitter or vendor client is included.

SoftRF labels its compatibility as a minimum implementation and identifies Legacy Air V6 and V7. This is not independent certification against every FLARM revision or message type. FLARM's [FAMP Public Protocol page](https://www.flarm.com/en/integration/flarm-famp-public-protocol/) lists FTD-116 v1.02 and states that FFPP is free to use for non-commercial applications that do not transmit FFPP radio packets, subject to its licence terms. This application path is receive-only and does not transmit FFPP packets. The legacy V6/V7 implementation remains a subset and is not presented as full FTD-116 certification.

## Verification

`tests/test_flarm_legacy.py` includes static V6 vectors produced by the pinned SoftRF Python Emulator's `legacy_protocol.py` `pack_values` and `encrypt_packet` routines, plus static V7 vectors produced by the pinned SoftRF firmware's `legacy_encode` path. The V7 reference harness compiled the extracted upstream C bodies with GCC 16.2.0 using `-mno-ms-bitfields`; it asserted that `legacy_v7_packet_t` is 24 bytes before generating the fixtures. The allowed V7 vector checks identity, position, altitude, aircraft type, speed and course; its no-track vector checks purge-only suppression. Additional tests cover V7 stealth and anonymous-address suppression, stale timestamps, malformed lengths, unsupported packet types and invalid station coordinates. Tests use these fixed fixtures plus minimal clear-header cases for privacy flags; no packet encoder or radio transmitter is included in the application.

The V6 and V7 vectors verify the local parser against the pinned upstream reference implementations. They do not verify live RF reception, the SDR demodulator, antenna coverage or output from an actual FLARM unit, and they do not certify support for every FLARM revision or message type.
