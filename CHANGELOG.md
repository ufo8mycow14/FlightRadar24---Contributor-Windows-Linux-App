# Changes

## 0.12.0

- **Windows taskbar & shell icon reliability.** Guarded `[Icons]` entries in `installer/FlightRadar24.iss` with `not IsIsolatedInstall` (preventing isolated installer test runs from overwriting the Start Menu shortcut when `DisableProgramGroupPage=yes` ignores `/NOICONS`), refreshed existing desktop shortcuts automatically on upgrade, added `SetupIconFile` embedding and `SHChangeNotify` shell icon-cache refresh on install/upgrade, and set explicit window icons on the main window, detached Aircraft table window, and Practice dialog.
- **Interactive system tray menu & live status.** Always initialise the system tray icon with a context menu (`Show FlightRadar24`, `Airspace`, `Alerts`, live-synced `Start receiver` / `Stop receiver`, and `Quit FlightRadar24`), bring the window forward on click without changing the active tab, and show live receiver state and aircraft counts in the tray tooltip.
- **Map scale bar, crisp vector buttons & keyboard shortcuts.** Aligned the Airspace map scale bar with the chosen display units (`NM` in aviation mode, `km`/`m` in metric mode), replaced missing-glyph Unicode characters (`◎`, `⛶`) on the antenna and fit map buttons with crisp vector icons, and added `Home` (centre on antenna) and `0` (fit aircraft) keyboard shortcuts on the map canvas.
- **Logs filtering, USB double-click, high-contrast banners & updater notes.** Fixed dark-theme WCAG AA contrast on `Receiver & settings` notification banners (`#ffb2a8` error / `#96d8b3` success on tinted surfaces), added source filtering (`All sources`, `App`, `Decoder`, `Feeder`, `fr24feed`), text search, and `Copy visible logs` on `Logs & diagnostics`, enabled double-click selection on scanned USB devices, added a `Release notes…` button to `Software updates`, and fixed headless Web UI CSV filter/BOM export and non-disruptive log polling.
- **Performance optimisations.** Accelerated conflict evaluation (`13.8×` faster via precomputed ECEF position/velocity vectors, vertical pre-rejection, and yellow-before-red short-circuiting), Airspace map painting (`4.0×` faster via single-pass projection, cached range-ring geometry, and float AABB label placement with zero-overlap early exit), SQLite history batching (`1.60×` faster via in-memory batch aggregation, single-commit writes with `SQLITE_FULL` chunk fallback, and throttled pruning), and aircraft tracker monotonic history/trail updates.

## 0.11.0

- **Map-viewport bounds & API browser workflow.** Added one-click **Use current map view** / **Use map view** bounds fill in both Flightradar24 API display settings and the on-demand API browser (computing the uncovered Airspace viewport in decimal `north,south,west,east`), added `Ctrl+Return` query execution and `Ctrl+F` / **Next** in-memory response search in the API browser, and kept geographic bounds editable even when the live overlay is turned off.
- **Display-source filters & accurate FR24 ground/count display.** Airspace filters and saved presets (`Ctrl+Shift+F`) now support **Local receiver only** and **Flightradar24 API** sources while keeping alert rules strictly scoped to local receiver traffic. Normalised FR24 API `onground` (`0`/`1`) state so grounded API aircraft show `On ground · FR24 API` and match ground/airborne filters, and fixed the Airspace aircraft count denominator when API aircraft are displayed (`X / Y aircraft shown (Z FR24 API)`).
- **Local aircraft summary copy, keyboard navigation & accessibility.** Added a privacy-safe **Copy** action in Aircraft details for local receiver aircraft (excluding station coordinates and FR24 API fields), `Enter` on aircraft rows to centre the map, `F5` refresh for Statistics/Logs, high-contrast checkbox/radio indicators, escaped `&` tab labels (`Receiver & settings`, `Data & settings`, `Logs & diagnostics`, `Storage & alerts`), balanced top-bar status sizing, and explicit accessible names across all interactive controls and tables.
- **Performance optimisations.** Cached the immutable 119,716-fix worldwide waypoint catalogue (~963 ms to ~0.18 ms on load, cutting cold window startup by ~60%), cached and indexed the 5,282-airport OurAirports reference (~212 ms to ~13 ms across 12 searches) and offline help topics (~139 ms to ~59 ms), replaced generic `deepcopy` in FR24 display merges (~58% faster), and batched diff-only cell updates in the 1 Hz Airspace table (~42% faster).
- **Installer & documentation parity.** Published the complete `0.11.0` Windows x64 installer, portable archive, source archive, corresponding-source bundle and `SHA256SUMS.txt` (including the 0.10.0–0.10.1 Flightradar24 API display/browser and Pi24 profile tools), synchronised single-interface `0BDA:2832` USB setup documentation in `Setup-Info.txt` and offline help, and updated outbound HTTP `User-Agent` / loopback server version strings.

## 0.10.1 — source release

- Edit the Pi24 feeder profile in the native Flightradar24 settings and export it without the sharing key. The Windows receiver still opens its RTL-SDR directly; the FR24 uploader still consumes the decoded stream. Saving a profile does not enable direct DVB-T in the uploader or override the service's MLAT decision.

## 0.10.0 — source release

- Added an optional Flightradar24 API live map overlay with light/full data, a user-selected geographic area, result cap, refresh interval and protected API token. Local receiver positions take priority; a matched unpositioned receiver row can display a clearly labelled FR24 position without changing receiver data. Unmatched API aircraft show provider attribution.
- Added a read-only browser for documented API live and historic positions, events, summaries, tracks, airports, airlines, counts and account usage. Requests are user initiated and display endpoint credit estimates.
- Kept API results display-only and temporary: API aircraft do not enter USB/network receiver inputs, sharing uploads, receiver alerts, statistics/history, CSV exports or stream outputs. Automatic map requests pause during recorded I/Q playback and while the manual data browser is open; manual and automatic requests share the configured interval and provider cooldowns.
- Aligned the Qt window, tray, executable, Start menu and desktop shortcut icon with the shared FlightRadar24 application identity.

## 0.9.1

- Fixed Storage & alerts preferences staying stuck on startup values after display/filter updates elsewhere, which previously triggered false unsaved-change warnings and deferred automatic updates.
- Isolated window and detached-table layout state inside each profile folder (`ui-state.ini`), migrating existing default-profile layout settings on first launch without leaking across `--data-dir` profiles.
- Fixed Practice receiver validation when optional coordinates or antenna altitude are left blank, updated the waypoint import dialog and offline guide to the 150,000-record limit, and fixed optional feeder setup path handling on UNC/provider paths.
- Fixed headless loopback web UI settings saves (`key_storage` rejection), updated its version badge, and exposed tuner bandwidth, Mode A/C, inferred Comm-B weather and local message capture controls.
- Airspace usability: `View → Follow selected aircraft on map` is now a live checkable toggle on the map, double-clicking a bundled airport search result selects and saves it immediately, `Ctrl+E` exports visible aircraft CSV, and `Esc` closes the selected aircraft details panel when not in full screen.

## 0.9.0

- Worldwide historical waypoints and a yellow dotted heading-based guide on aircraft hover or selection. The guide advances toward nearby fixes; it is not a filed route.
- Receiver: compare full-minute quality samples, select supported RF/decoder settings for each input, and optionally rotate a private raw message archive.
- Decode anonymous Mode A/C replies alongside Mode S at both Windows sample rates. Expose additional operational status and optional inferred weather fields without mapping anonymous replies or ambiguous data.

## 0.8.2

- Statistics → Aircraft encounters and its CSV show when a callsign was last received, local calendar days since, and the number of separate encounters with that aircraft across retained history. Older callsign dates are marked approximate.

## 0.8.1

- Fixed Statistics tab freezes: table refreshes batch column sizing and retain unchanged cells instead of repeatedly recalculating widths for every cell.
- Added a saved aviation-waypoint layer switch in View and a compact WPT map button, with named purple markers, zoom decluttering and hover details.
- Bundled 5,185 Australia-region historical fixes from October 2013 under GPL-2.0-or-later, with source/date shown on the map. This is a reference layer, not current AIRAC or navigation data.
- View → Aviation waypoint data imports newer local CSV or X-Plane/FlightGear fix files and switches between the bundled reference and the last import. Invalid imports preserve the previous data; imported files stay in the local profile.

## 0.8.0

- Added native GitHub update controls: manual checks/download/install, automatic checks every 12 hours while running, and overdue startup checks. Automatic installation is optional and off by default.
- Verified HTTPS downloads enforce the official repository, stable newer versions, bounded installer size and GitHub SHA-256 digest. Automatic installation offers a 60-second countdown and postpone control, defers for unsaved settings, and preserves the profile and prior receiving state. Application updates skip driver provisioning and vendor downloads.

## 0.7.1

- Original vector map symbols distinguish light, small, large, heavy and high-performance aircraft, helicopters, gliders, lighter-than-air craft, parachutists, ultralights and uncrewed aircraft. Sizes follow broad received categories; unknown categories use a directional marker. Surface vehicles and obstacles have their own symbols.
- View → Aircraft symbol guide explains every silhouette. Hover details identify the map category; selection, emergency/conflict flashing and click targets work across all sizes. No model or engine type is guessed.

## 0.7.0

- Both aircraft in an estimated close approach flash yellow, escalating to red for the shorter/tighter window. Uses fresh airborne pressure-altitude and motion data; separate enable/flashing switches, stale-data expiry and hidden-partner checks. Estimates are explicitly not TCAS or manoeuvre guidance.
- Choose individual map-label fields and hover over aircraft for more received information. Existing presets, units, click-to-open details and compact map layout are retained.
- The bundled WinUSB setup now supports the A12E RTL2832U single-interface 0BDA:2832 receiver while preserving healthy drivers and other interfaces.

## 0.6.4

- Removed receiver starting/started/stopping/stopped and normal shutdown notices from over the map. Routine receiver status stays in the top bar; errors remain visible.
- Published a Windows installer with optional vendor sharing download, a portable receiver package, matching application/dependency sources and checksums.

## 0.6.3

- The bottom Aircraft table can detach into its own resizable window for another monitor. Move to monitor, independent full screen (F11, Esc to exit), and Dock back controls keep the map and table synchronised. Closing the table docks it; saved layouts reopen, with a bottom-drawer fallback when a monitor is disconnected.
- Emergency aircraft now flash red on the map: the plane marker alternates bright red/pale about once a second with a pulsing red ring and an inverted red label, so a 7500/7600/7700 or transponder emergency state draws the eye immediately. Display & units can switch flashing off for a steady red marker instead.

## 0.6.2

- Corrected the aircraft list placement: it is again a floating box along the bottom of the map, now spanning the map's length at a modest depth (collapsible to a slim bar), with Find and filter controls reorganised into two compact rows so more of the box is table.
- Selected-aircraft details are back to a compact floating popup at the left (capped height, scrolling) instead of a full-height panel.

## 0.6.1

- Layout corrections from live use: reception metrics, sharing status and receiver status now run across the very top bar (right-aligned before the window buttons) instead of a bottom strip; transient notices appear as a chip over the map.
- The aircraft list now runs the full length of the screen at the left at its established width, collapsible to a slim rail; selected-aircraft details pop up floating beside it (covering it on narrow windows).
- OpenStreetMap attribution moved into the bottom bar at the right-hand corner, freeing the map's bottom edge.

## 0.6.0

- Rebuilt the home screen around the map: it now fills the Airspace page, with the aircraft list, Find and filters overlaid on the left (collapsible), live details on the right, zoom/antenna/fit controls overlaid on the map, and reception and sharing status on a single strip along the bottom.
- Start/Stop receiver (with icons), receiver health and the page tabs now share one top line beneath the menu bar.
- Removed the separate range-radar box. Its job is done on the map itself: dotted range rings every 50 NM (or 50 km), distance labels, and N/E/S/W cardinal markers, plus a compass rose.
- Added a north-reference choice: bearings, cardinals and the compass can read in true north or magnetic north using the variation you enter for your location (°T/°M shown in the table). The background map remains true-north up.

## 0.5.0

- Modernised the Airspace workspace: aviation/metric display units with flight levels, distance and bearing from your antenna, climb/descent trend arrows, on-ground state, and red emergency-squawk highlighting in the table and on the map.
- Added a Find box (Ctrl+F), click-to-sort table columns (missing values stay last), station range rings, detailed map labels, follow-selected map centring, and View toggles for the radar and table.
- Window geometry, splitter proportions and layout are now remembered between launches; the header also reports maximum received range and any emergency squawks.
- Display preferences live under Receiver & settings → Storage & alerts → Display & units and affect presentation only — reception, uploading, filters, alerts and history are unchanged. Existing profiles migrate automatically.

## 0.4.0

- Added a native Support menu and searchable offline help covering receiver setup, airspace, filters, alerts, statistics, storage, sharing and troubleshooting.
- Added an isolated practice workspace with prefilled dummy receiver values, real filter evaluation, synthetic alert previews and storage examples. `--practice` opens it without a profile or receiver.
- Added About with the running version, Kieran O'Rourke, open-source licence and independent-project attribution.
- Added a safe, prefilled support report template, guide export and copyable project/issue addresses.
- Unified the app/installer version and documented supported versus tested USB hardware.
- Prepared a public source repository with fresh history, GPL v3-or-later licensing, user/developer documentation and synthetic screenshots. Private evidence and optional native/vendor binaries are excluded.
- Added a downloadable Windows x64 receiver installer with bundled offline USB setup and an optional, integrity-checked sharing-component download from Flightradar24. The proprietary feeder is not in the public installer. Matching dependency sources, source digests and build instructions accompany the release.

## 0.3.0

- Added display filters, alert rules and delivery channels, structured statistics, airport proximity, CSV export and configurable bounded history/log storage.

## 0.2.x

- Introduced the standalone Qt desktop, native worldwide map and broadcast details, offline WinUSB provisioning for allowed devices and Linux build adapters.

