# OmniRadar architecture

One receiver profile has one owner. The normal desktop uses Qt Widgets and calls the controller in process. It does not need a browser or an HTTP listener. Optional headless mode serves a bundled browser client over authenticated loopback. Both clients consume the same receiver and shipping snapshots; switching views does not restart or reconfigure a radio.

```mermaid
flowchart LR
    radio[ADS-B / Mode S inputs] --> receiver[Receiver and aircraft store]
    radio --> stream[Opt-in timestamped Beast stream]
    stream --> clients[External PiAware or OpenSky client]
    receiver --> local[(Local history and statistics)]
    receiver --> send[Opt-in feeder and Plane Finder]
    ais[Serial NMEA] --> serial[Framing, checksum, fragment assembly]
    serial --> parser[AIS message and vessel stores]
    serial -->|Opt-in received VDM only| partners[Assigned UDP partners]
    extra[Additional radio sources] --> parser
    extra --> acars[Aircraft message store]
    parser --> ships[Shipping display merge]
    parser -->|Fresh local AIS only| watches[Ship watches and session events]
    watches --> controller
    aishub[AISHub contributor API] -->|Expiring overlay| ships
    aishub -->|Manual station summary only| controller
    provider[Aircraft API adapters] -->|Display only| results[Cached results]
    local --> controller[Controller]
    receiver --> controller
    ships --> controller
    acars --> controller
    results --> controller
    controller --> qt[Qt workers and QPainter map]
    controller --> http[Loopback HTTP adapter]
    http --> browser[Browser panels and Leaflet map]
```

## Data flow and failure boundaries

- `native_settings.py` hosts a parent-owned, screen-bounded Qt dialog. Settings pages are distinct from `NativeWorkspacePages`; only monitoring panels participate in docking. The browser uses a native modal dialog with a narrow section selector. Neither client creates a new live receiver when opening settings.
- `ship_panel.py` defines the 28 ship columns and optional per-MMSI detail. `ship_alerts.py` evaluates fresh local reports before the AISHub display merge, independent of the selected projection, filters and panel visibility. Watch preferences use a revision and atomic file replacement. Recent events, rate limits and acknowledgements are session-local. There is no marine forwarding to aircraft alert services.

- `runtime.py` owns the receiver lifecycle. Adapters provide decoded reports or raw messages. A decoded position is not a timestamped raw frame. Display-only results cannot become contributions, statistics, alert evidence or new local reception.
- `radio_sources.py` isolates radio profiles. `ais_reports.py` handles vessel state and multipart identity; `ais_messages.py` decodes AIS type-specific fields. Text, maritime weather and GPS are distinct from aircraft ACARS. Stale identity can remain readable without a marker. A fresh receiver position wins over a matching provider position.
- `marine_exchange.py` separates a bounded outbound queue from the inbound API worker. Endpoints are explicit. An accepted socket write is not a delivery receipt. The station and vessel requests share one worker and reserve a persisted cooldown before network I/O. Only vessel requests advance the automatic schedule. Station checks never replace vessel rows. Configuration changes use a revision and require stopped sources. The overlay retains only unexpired fixes, identifies local identity fields and never enters the outbound queue or local alert engine.
- `server.py` authenticates every browser request before sharing an in-progress `/api/status` read. Concurrent callers receive the same encoded snapshot. The server detaches that read on completion or after a POST, so new polls do not reuse a completed or pre-write response. No response cache is written to disk.
- `api_data.py` selects eligible aviation adapters by operation, configured caps, spacing and cooldown. A named operation cannot silently incur a charge on another service. The separate Flightradar24 catalogue and map subscription are not part of this rotation.
- `control.py` serialises mutations. Read-only snapshots and long lookups have separate paths. `server.py` checks the host, origin when supplied, bearer token, request framing and JSON shape before dispatch. The native client does not send controller requests over the network.
- `reception.py` keeps the status trend and a session-only change journal. The widgets can lose contact independently. A missing receiver snapshot clears stale traffic; a failed side panel must not imply receiver failure. Pausing a reading view is not a command to stop reception.

## Three map views, one position

Traffic selection is separate from the projection. Entering Sea selects Marine Radar once; a feed refresh never resets the display. Leaving Sea restores the earlier Air or Air + sea view. The desktop and browser keep those preferences locally. No display choice starts an input or shares observations.

Marine Radar uses the same flat Web Mercator positions as ATC Radar. A north-up bearing scale and three or four rings use the local map scale at the viewport centre, not an assumed own-ship position. Distances are approximate, especially at high latitudes and wide zooms. The overlay moves with the viewport; the antenna and AIS markers stay at their geographic coordinates. The short course stroke has a fixed length, not a time or distance prediction. Missing positions do not create contacts.

ATC Radar is the default for a fresh workspace and for the old flat-map preference. Its labels show reported values, not predictions. Map 3D is an oblique orthographic view: ground distances in the screen's vertical direction are compressed to 80%, with a separate visual lift of one pixel per 400 ft, capped at 108 pixels. Missing, ground and non-positive altitudes get no lift. Vessels remain on the ground plane. Stems end at reported coordinates, not the elevated aircraft icons. This is not a terrain model, navigation display or air traffic control system.

Projection and traffic scope are separate preferences. The local view choice survives reopening. The workspace owns docking and panel visibility; the receiver owns observations. Tiles are a background dependency, not a position source. Tile providers can see the requested area. The range radar is an offline alternative.

## Upgrades and rollback

The launcher, installer, display names and shortcuts use OmniRadar. Older profile paths, single-instance names and the installer upgrade identifier are compatibility keys. Keep them stable to avoid a second empty profile or two processes writing one history database. Do not rename external providers. For an upgrade, close the owner normally, preserve the existing program and closed profile, verify package hashes, install into the existing directory and confirm fresh local reception. Roll back with the matching prior installer and closed backup if validation fails. Never put profiles, session files, logs, captures, keys or station coordinates in a release archive.

See [API contracts](API.md), [provider boundaries](PROVIDERS.md), [Station pulse](STATION-PULSE.md) and [build instructions](../BUILDING.md).
