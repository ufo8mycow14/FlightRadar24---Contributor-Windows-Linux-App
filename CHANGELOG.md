# Changes

## 2.3.2 — Provider tabs and ship alerts · 12 December 2026

- **fix(sharing):** Keep unsaved endpoint changes when a marine partner tab is reselected by keyboard or pointer. Separate saving the current partner from switching partners.
- **fix(ais):** Assemble verified AIS-catcher and external xng reports for the opt-in Airframes HTTP route. Preserve multipart sentences, exclude unrelated receiver fields and reject own-vessel data on output. No automatic enrolment or new default destinations.
- **fix(alerts):** Use elapsed time for ship alert cooldowns and rolling limits. Keep display timestamps and quiet hours on the station clock.
- **fix(api):** Preserve unreadable credentials, reject invalid usage dates and FlightAware reservations, and prevent backwards clock corrections from resetting an attempt budget. Handle incomplete provider responses and discard out-of-range measurements without losing valid aircraft.
- **fix(radios):** Route explicit AIS UDP output to NMEA rather than the JSON transport. Keep other UDP formats unchanged.
- **refactor(api):** Type the OpenSky, Plane Finder, FlightAware and Flightradar24 adapters, shared request scheduling and allowance records. Share the no-redirect policy.
- **refactor(radios):** Type serial streams, device resolution, profile workers, decoder launch and Airframes uploads. Remove a duplicate sharing check and handle a missing decoder directory explicitly.
- **test(sharing):** Exercise tab reselection, independent drafts, clock corrections, AIS privacy and the complete source-to-encoder format without live partner submissions.

## 2.3.1 — Alert recovery and map clarity · 12 December 2026

- **fix(alerts):** Do not mark a suppressed first sighting as delivered. A new matching AIS report can raise the alert once capacity and its cooldown allow. Keep repeat notifications bounded.
- **fix(sharing):** Reject a damaged marine schedule before restoring any partner settings. Report incomplete provider replies without exposing their contents, keep unexpired fixes and persist the retry delay. Reject late stream clients as the local broadcaster closes.
- **fix(display):** Keep full contributor credits on the map while provider vessels are visible. Wrap the native credit, separate the scale from attribution on narrow displays, correct the OmniRadar help heading and ignore malformed ACARS timestamps.
- **perf(tracks):** Compute the sort value once per track, including distance and bearing. Preserve missing and tied entries and handle mixed numeric and text fields.
- **refactor(types):** Type map geometry, symbols, waypoint imports, dock controls, message feeds, settings, streams and help data. Validate runway endpoints before projecting them.
- **test(receiver):** Add recovery, throttling, address selection, keyboard credit, moving vessel and sorting checks. Include the ship alert suite in the portable test runner.

## 2.3.0 — Ship reports and contributor controls · 12 December 2026

- **feat(shipping):** Show observed wind, waves, current, tidal windows and waterway notices in searchable marine messages and local alerts. Keep raw binary payloads and distinguish unavailable values from zero.
- **feat(providers):** Add AISHub IMO filters, maximum position age and an explicit station check to desktop and browser settings. Use the saved key, preserve unsaved drafts and keep the station ID out of saved settings.
- **fix(ships):** Select the newest provider fix, retain fresh local positions and label locally supplied identity details. Keep measurements numeric, discard unavailable codes and retain unexpired results if a refresh fails. Do not offer Watch ship for imported or own-vessel positions.
- **perf(receiver):** Share simultaneous authenticated status reads without caching completed results. Reuse field ages within a snapshot and avoid sorting vertical rates on every aircraft update.
- **fix(accessibility):** Improve map controls, attribution and scale contrast. Hide empty API tables until results arrive.
- **test(contracts):** Exercise multipart marine observations, provider filters and cooldowns, older profiles, station errors, overlapping status requests and precise aircraft field expiry.

## 2.2.1 — Accessible settings and map guidance · 12 December 2026

- **fix(settings):** Give Plane Finder, FlightAware and OpenSky Network valid tab panels while keeping their existing settings and shared output form. Correct the aircraft details dialog, receiver summaries, session log and empty ACARS list for assistive technology.
- **fix(map):** Switch the desktop map guidance immediately when leaving Marine Radar, including while updates are paused. Keep the ATC Radar, Marine Radar and Map 3D buttons in the same order.

## 2.2.0 — Marine Radar · 12 December 2026

- **feat(map):** Put ATC Radar, Marine Radar and Map 3D side by side in the desktop and browser. Selecting Sea opens Marine Radar. Returning to Air or Air + sea restores the prior display.
- **feat(shipping):** Overlay a north-up bearing scale, zoom-sensitive nautical-mile rings and AIS symbols on the geographic map. Keep unknown directions visible as squares. No simulated returns, new network service or changes to receiver and sharing settings.
- **fix(browser):** Queue simultaneous startup requests for local scripts so busy stations do not lose map controls. Improve contrast for the tile warning and sharing shortcut.
- **test(map):** Cover narrow maps, keyboard switching, saved views, AIS selection, stale positions, mixed traffic and range changes.

## 2.1.0 — Receivers, settings and ship alerts · 12 December 2026

- **feat(settings):** Open a dedicated, screen-bounded settings dialog in both clients. Keep configuration out of detachable workspaces. Separate View, Tools and Settings, group aviation and marine sharing by provider and preserve per-partner drafts.
- **feat(receivers):** Add shortcuts for air, sea and serial AIS alongside the full protocol list. Allow mixed profiles on distinct devices and prevent competing use of a serial port.
- **feat(shipping):** Add the 28-column ship list, selectable decoded reports and separate local AIS alerts with cooldowns, quiet hours, tests and acknowledgement.
- **fix(map):** Show WX as a compact bottom weather card and remove the satellite layer. Keep ATC Radar as the default with the Map 3D switch.
- **fix(accessibility):** Keep settings controls reachable on short and narrow screens, restore keyboard focus and label the marine history and partner panels.

## 2.0.0 — OmniRadar · Combining Land Air & Sea · 12 December 2026

- **feat(identity)!:** Launch as OmniRadar. New installations use the new product name, executable and icon. Upgrades retain the existing installation identity, profile, credentials and single-instance protection. Scripts which start the executable by name must use `OmniRadar.exe`.
- **feat(map)!:** Open new and legacy flat-map workspaces in ATC Radar. Switch directly to Map 3D, with a tilted ground plane, altitude stems and ground anchors. Keep selection, zoom and the independent Air / Air + sea / Sea filter. Remember the chosen view locally.
- **feat(ais):** Read USB serial AIS at a configurable rate, validate checksums and reassemble per source and channel. Decode types 1–27, mark emergency identities and retain application payloads alongside supported weather and safety fields. Optional GPS fixes stay local.
- **feat(shipping):** Add detachable vessel and maritime message panels with search, pause and inspection. Keep ACARS separate. Support explicitly configured, partner-assigned UDP destinations and a bounded AISHub contributor overlay, never a replay of imported traffic.
- **feat(api):** Allow a named provider or balanced routing, per-provider minimum intervals, daily and monthly limits and saved cooldowns. Keep subscription lookups separate from receiver statistics and contributions.
- **feat(workspace):** Add a tool finder, a session journal, clearer keyboard focus and responsive controls on desktop and web. Keep the receiver running independently of map tiles, panel visibility and provider requests.
- **fix(reception):** Remove stale positions on contact loss, recover background polling, preserve keyboard focus across refreshes and reject malformed request bodies. Isolate serial fragments and avoid forwarding own-vessel and GPS reports.
- **perf(history):** Index time-window queries, reuse recent reports, bound expiry scans and use a spatial grid for label placement.
- **build(windows):** Refresh Qt, packaging and AIS dependencies, include their notices and preserve the vendor-free installer option. This source change does not replace the previous public installer.
- **test(controls):** Exercise data isolation, request budgets, decoder vectors, projection and recovery with synthetic inputs. See the [API](docs/API.md) and [provider matrix](docs/PROVIDERS.md) for limits and prerequisites.

## 1.1.0 — ATC radar overlay · 12 December 2026

- **feat(map):** Switch between Map and ATC radar directly on the desktop or browser map. Keep the current position, zoom and selection, and remember the view locally without changing the receiver settings.
- **feat(display):** Show received positions as squares on a dark map with reported track, dotted history and compact labels. Keep alerts, firefighting tags and FLARM traffic distinct. The separate range radar is unchanged.
- **fix(ui):** Arrange the desktop map controls in multiple columns on short maps and place radar labels around controls and nearby targets.

## 1.0.0 — Station pulse · 12 December 2026

- **feat(receiver):** Show a rolling minute of accepted reports and their age. Distinguish no data, a quiet input, reconnecting, recorded playback, display-only snapshots and lost status. No extra requests, service or database migration.
- **feat(ui):** Add keyboard-accessible Station pulse, a responsive trend chart and a copyable status summary to the native app and browser. Keep upload status separate. Existing panel arrangements and settings remain in place.
- **fix(metrics):** Count bursts above 20,000 messages per ten seconds, preserve measured hardware fields in `/api/status` and keep newer counts and contact times when a delayed report arrives at the history limit.
- **fix(api):** Reject ambiguous JSON, non-finite numbers and invalid request lengths before dispatch. Do not mark the receiver disconnected when only a separate browser panel fails.
- **perf(receiver):** Bound rate history by time, avoid repeated table scans at capacity and reuse a single quality sample per snapshot.
- **build(windows):** Share full-runtime version checks between the builders and retain vendor-free installer validation. The source update alone does not replace the public installer.

## 0.22.2 — Aircraft key

- Open **Aircraft key** from the map to identify all 16 ADS-B categories, the five ResponseWatchSA firefighting roles and the colours for flight phase, selection and alerts. Both the Windows and browser maps show category silhouettes and tag recognised firefighting callsigns.

## 0.22.1 — local build

- Plane Finder sharing now shows an upload denial on the main screen and records the HTTP status. After a previously successful upload, the app waits at least five minutes and asks Plane Finder to confirm the saved station code. If confirmed, it resumes with fresh observations. A failed confirmation or a second denied upload pauses sharing for an operator check.

## 0.22.0 — local build

- View the airspace map, aircraft table and received ACARS messages together. Move, group or hide workspace panels, or detach them for a second monitor. The desktop saves its arrangement in the receiver profile and the web app saves its arrangement in the browser.
- Inspect the original message text, source and UTC time. Recognised link tests and supported arrival and departure reports have local explanations. Clear view dismisses messages from the panel while the receiver continues collecting reports.
- Choose visible aircraft columns and their order. Inspect individual altitude and speed observations on the history charts with the pointer or arrow keys.

## 0.21.1 — 9 December 2026

- Plane Finder sharing now recovers after temporary upload failures and rejected batches. It retries with fresh observations, honours the provider’s retry delay and records delivery status changes in diagnostics. If Plane Finder rejects the credentials (HTTP 401 or 403), sharing pauses for the operator to check the receiver code.

## 0.21.0

- Redesign Aircraft Details in the Windows and web apps with saved field and section layouts, custom labels, adjustable spacing and multiple columns. Detach the panel to another screen and keep it in sync with selections on the main map and aircraft table.
- Show available incoming aircraft and flight fields with their provider and retrieval time. Open a specific cached result from API Data, including a named flight without an ICAO24 address.

## 0.20.1

- Save a Plane Finder receiver share code before entering antenna coordinates. Both the Windows and web settings confirm when Windows has stored the code. If sharing still needs a location, the app keeps the code and explains how to enable sharing.

## 0.20.0

- Display a Jetvision Radarcape’s published aircraft list over HTTP while its own feeders continue running. A Radarcape configured for BaseStation output on its rear USB gadget can also supply decoded reports through SBS serial.
- Read a standalone receiver’s decoded output over USB serial or an incoming TCP connection. The desktop and web radio-source settings also support connecting to an existing TCP server or listening for UDP. Added setup guides for Airframes, Flightradar24, FlightAware, OpenSky and Plane Finder hardware.
- Accept additional standard baud rates on the main Beast and AVR serial inputs. Reassemble multipart AIS sentences separately for each sender and connection, and forward all original sentences from a completed report when sharing is enabled.

## 0.19.1

- Changed Airframes enrichment to run only when an operator selects a live locally received aircraft. A fresh exact civil match on ICAO and locally received callsign can return flight number, airline only when supplied, origin/destination and departure/arrival times labelled actual, estimated or scheduled. Stale results are discarded when the aircraft encounter changes. Retry or reselect to request again. New settings default lookups on, while a saved lookup-off preference remains off. Local receiver updates continue while enrichment runs.
- Search credited public photos only for the selected aircraft with a matching registration. Photo images remain in process memory and are not saved to disk.
- Verified the selected flight lookup with anonymous access. Selecting the same aircraft can reuse its cached result. Idle receiver updates make no Airframes lookup requests.

## 0.19.0

- Added Airframes settings in desktop and web controls, separate opt-in feed sharing and display-only ICAO airframe lookups. The identity lookup supported public access and an optional account key. Added on-demand catalogue queries and up to eight additional radio-source profiles. Confirm station credit in the Airframes account after sending live traffic.
- Added documented Airframes ingest routes for ACARS, VDL2, HFDL, Inmarsat Aero, Iridium ACARS, AIS and radiosonde sources. Iridium is available in this app as an external aviation ACARS TCP input. ADS-B/UAT are not uploaded to Airframes, and decoder support for other modes does not imply a feed route.
- Added the pinned Airframes xng v0.35.1 Windows x64 decoder and verified SoapySDR 0.8.1, SoapyRTLSDR 0.3.4, RTL-SDR 2.0.3 and libusb 1.0.29 sidecars to complete Windows packages, with corresponding sources, licence notices and hash provenance. The app supplies an app-local VC++ runtime; RTL still needs a compatible WinUSB driver. No live radio hardware was tested.

## 0.18.1

- Load credited public aircraft photos automatically inline when an aircraft is selected and a fresh Plane Finder registration is available. The selected registration is searched on Wikimedia Commons; retrieved images remain in memory and are not saved as a local archive.

## 0.18.0

- Extended the existing Plane Finder returned metadata with searchable/sortable registration and aircraft-type columns. Flight number and route remain in the attributed details panel, with a link to the matching Plane Finder aircraft page. Added credited Wikimedia Commons photo lookups by exact registration; these are on demand and do not use Plane Finder's undocumented photo endpoint.
- Added native and web receiver views for a 3D view of fresh received aircraft, 24-hour observed-position coverage, and receiver input/message performance. Coverage is based on observed positions and does not promise RF range; hardware telemetry is shown only when the receiver reports it.
- Added a Plane Finder client dashboard link on port 30053 and clear availability states for GPS, power and survey information that the selected receiver cannot report.

## 0.17.0

- FlightAware PiAware and the OpenSky Network feeder can now connect simultaneously to a dedicated live Beast output while Flightradar24 uses its official feeder. Configure the output in desktop or web settings. It defaults to off and pauses for recorded playback and unsupported inputs.
- Added feeder setup instructions and a local connection count. Check each provider's station page to confirm recent uploads.

## 0.16.0

- Added a secondary Windows RTL-SDR receiver setting for Australian FLARM. Nearby aircraft with a supported, trackable position report can appear on the map and in the aircraft list. The app remembers the selected Windows USB device, including receivers that report a blank serial number.
- Added separate MLAT diagnostics for Flightradar24 and Plane Finder. Flightradar24 shows the feeder's decision alongside the local request. Plane Finder shows whether the sender can contribute timed observations.
- Excluded synthetic MLAT result frames carrying the reserved `FF004D4C4154` timestamp from timestamped AVR and Beast receiver inputs so a calculated position cannot be uploaded as a local radio observation.

## 0.15.1

- Added **Create receiver share code** to the Windows and web Plane Finder settings. The app submits your email address and saved antenna coordinates over HTTPS when you select the button. It stores an issued code on the receiver computer and leaves sharing off until you enable it.
- Added a copy action for linking the saved code in the Plane Finder receiver dashboard. You can also enter a code you already have or open a support email draft.

## 0.15.0

- Added **Receiver & settings → Plane Finder** to the Windows desktop and headless control panel. Operators can prepare a share-code request for Plane Finder support, store an issued code with Windows DPAPI, and switch sharing on or off during reception.
- Added an independent HTTPS sender for live local USB, Beast and AVR observations. The aircraft detail view can show provider-attributed registration, type, flight number and route when Plane Finder includes them in the upload reply. Live acceptance and station credit still require a check with an issued receiver code.

## 0.14.0

- **Per-airport observed flight paths (runway & wind filters).** Bundled public-domain OurAirports runway geometry (`src/frw/data/runways.json`, 12,532 airports / 15,748 runways with provenance) and added a per-airport **Airport flight paths** layer (`PTH` map button or `View → Airport flight paths`). Reconstructs observed arrival, departure and overflight tracks from your own local SQLite `samples` history (`GET /api/airport-paths`), lets you toggle each airport on or off independently (persisted in `airport-paths-ui.json`), and filters tracks by **All flows**, **By runway** (highlighting the selected runway in gold), or **By wind** (8-point wind direction matching headwind runways with an airfield wind arrow).
- **Dotted aircraft trails & Arrival / Departure colour-coding.** Changed live plane trailing lines to a crisp single dotted line and colour-coded live aircraft icons and trails by observed vertical/terminal flow: **Emerald Green** for descending arrivals, **Royal Blue** for climbing departures, **Teal** for en-route/cruise traffic, and **Slate** for aircraft on the ground (while preserving Amber for selected, flashing Red for emergencies, and Yellow/Red conflict alerts at highest priority).
- **Road vs Aerial (Satellite) map layer.** Added a right-hand `SAT` map toggle (plus `View → Aerial (Satellite) map layer` and `Display & units`) switching between OpenStreetMap Road tiles and Esri World Imagery satellite tiles with matching dynamic attribution and separate tile-cache keys.
- **Bottom-right Airport Weather card.** Added a compact closable **Weather** overlay (`WX` map button or `View → Weather card`) displaying public NOAA AviationWeather.gov METAR observations by 4-letter airport ICAO code only (never sending station coordinates): custom-painted sky icon, condition, spoken wind speed/direction, observation time, temperature, pressure, visibility, and a one-click button linking the current airport wind direction directly into **Airport flight paths**.
- **Clean map-first startup without an automatic bottom aircraft list bar.** Hid the bottom **Aircraft list** overlay by default when the program loads; enable or hide it on demand via the `LIST` button on the right-hand map toolbar, `View → Aircraft list`, or `Ctrl+F` (multi-monitor Detach remains available whenever the list is open).

## 0.13.0

- **Complete received-data display in Aircraft details & Receiver quality.** Exposed list-valued Comm-B registers (`supported_bds` under **Signal integrity & capability** and `bds_candidates` under **Additional received data**), per-aircraft 48-bit 12 MHz receiver clock ticks (`receiver_clock_ticks`), last raw Mode S hex frame (`last_raw_frame`), and previously ignored BaseStation/SBS columns (`sbs_msg_type`, `sbs_session_id`, `sbs_aircraft_id`, `sbs_flight_id`, `sbs_generated`, `sbs_logged`) across both the native desktop and headless web UIs. Added a live session decoder rejection breakdown (CRC fail, untrusted ICAO, position rejected/out-of-range, altitude/velocity mismatch, CPR bootstrap held/reset, ambiguous Comm-B, reserved ADS-B) and a live **Anonymous Mode A/C replies** table (showing alternative Mode A squawk, SPI, and possible Mode C Gillham pressure altitude without linking them to ICAO24 tracks) on **Receiver → Reception quality**.
- **Richer SQLite history (`user_version = 3`) & new Statistics views.** Migrated `airspace.sqlite3` cleanly to schema v3 without losing retained data: expanded `encounters` with `min_alt`, `max_distance`, `squawk`, `category`, `emergency_state`, mean signal level (`signal_sum`/`signal_count`), `corrected_count`, and vertical-rate extremes (`min_vr`/`max_vr`); expanded `samples` with callsign, altitude source, GNSS altitude, vertical rate, squawk, flight state, category, emergency state, signal level, corrected bits, IAS/TAS/Mach, heading, roll, selected altitude, pressure setting, data source, and sparse JSON extras (autopilot modes, integrity codes, `supported_bds`, and opt-in Comm-B weather); and added a retention-bounded `quality_history` table recording RF signal quality, Mode A/C counts, and decoder rejection diagnostics independently of log files. Surfaced both **Sampled observations** (with live search filtering) and **Reception quality** as dedicated exportable tabs in **Statistics**.
- **Expanded receiver CSV exports.** Expanded desktop (`File → Export aircraft CSV…`) and headless web CSV exports from 10 columns to full receiver telemetry (including distance, bearing, altitude/vertical-rate sources, airspeeds, heading/roll, selected targets/autopilot modes, signal strength/corrections, integrity codes, `supported_bds`, opt-in weather, clock ticks, raw hex, and message counts) while preserving formula-injection neutralisation and keeping Flightradar24 API data strictly display-only.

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

