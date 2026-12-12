# OmniRadar

**Combining Land Air & Sea**

[User guide](docs/USER-GUIDE.md) · [Connect a receiver or provider](docs/PROVIDERS.md) · [Local API](docs/API.md) · [Architecture](docs/ARCHITECTURE.md) · [Build and test](BUILDING.md)

OmniRadar is an independent open-source desktop application by **Kieran O'Rourke**. Watch aircraft and vessels on one map. Connect a compatible ADS-B / Mode S source or a serial AIS receiver, inspect reports, create aircraft and ship alerts and explore local reception statistics.

The application uses **native Qt Widgets**. It opens in its own program window, with no Chrome, WebView or browser engine. Windows x64 is the tested target. Linux x86-64 support is in development; macOS is a future option.

**2.3.2 source · ATC Radar | Marine Radar | Map 3D.** ATC Radar is the default. Select **Sea** to open Marine Radar automatically. Its north-up dial shows approximate nautical-mile rings around the map centre and current AIS positions, not radar echoes. Choose **Air + sea** and **Marine Radar** to keep aircraft visible too. Map 3D raises aircraft by reported altitude above a tilted ground plane. All three buttons preserve centre, zoom and selection without changing reception or sharing. [Reading the display](docs/USER-GUIDE.md#map). For monitoring only, not navigation or traffic control.

**Station pulse.** Press `Ctrl+Shift+H` in the desktop app or look above the browser map to check when reports last arrived. The five-second bars show the past minute. **Quiet input** means no accepted report for 30 seconds, not necessarily a fault. **Copy summary** omits aircraft IDs, station details, message content and credentials. [Status API and architecture](docs/STATION-PULSE.md)

The download below is an earlier public build, under its original name. It does not include the OmniRadar changes, shipping, ATC Radar, Map 3D or Station pulse.

## Download for Windows

### [Download FlightRadar24 0.21.1 — Windows x64 installer (.exe)](https://github.com/ufo8mycow14/FlightRadar24---Contributor-Windows-Linux-App/releases/download/v0.21.1/FlightRadar24-0.21.1-Windows-x64-Setup.exe)

[All release files and checksums](https://github.com/ufo8mycow14/FlightRadar24---Contributor-Windows-Linux-App/releases/tag/v0.21.1) · [Installation guide](docs/RELEASE.md)

Download the installer, run it, then open **FlightRadar24** from the Start menu. Python and a browser are not required. Setup includes the app and offline USB driver components. To share reception with Flightradar24, select **Install optional Flightradar24 sharing** during setup; that component downloads directly from its vendor and requires internet access. You can also add it by running setup again later.

This release is for **64-bit Windows**. It is unsigned; no verified-publisher certificate is claimed. Linux binaries and a macOS installer are not available yet.

> This community project is not affiliated with or endorsed by Flightradar24 AB. The optional official feeder is proprietary and separately licensed. It is obtained directly from Flightradar24, not redistributed in our installer. The app, dependency source archives, build instructions and licences are available with the release.

## USB receivers

Open **Settings → USB receivers and decoders** to add up to eight additional profiles. Mix supported air and sea decoders on separate USB radios, connect a USB serial AIS receiver, or use decoded network inputs. No slot is reserved for FLARM. Each active decoder needs its own compatible device. Australian [FLARM](docs/USER-GUIDE.md#flarm) remains an optional separate setup, not the purpose of a second receiver.

Use a suitable **1090 MHz antenna**. A receiver listing alone does not prove that its tuner or driver can receive aircraft.

| USB device / family | Support status | Driver notes |
| --- | --- | --- |
| **RTL-SDR Blog V4** | Live reception tested on Windows x64 | WinUSB on the SDR interface; the decoder includes Blog V4 support. |
| **A12E RTL2832U ADS-B / Mode-S (`0BDA:2832`)** | Live reception tested on Windows x64 | Single-interface WinUSB setup is supported by the bundled driver helper. |
| **RTL2832U with R820T / R820T2** | Intended compatible family; each other model remains unverified on hardware | Includes common Blog V3-style and generic RTL-SDR dongles when their hardware/IDs are compatible. |
| **USB IDs `0BDA:2832` and `0BDA:2838`** | Composite interface 0; also single-interface `0BDA:2832` | Complete Windows setup checks these devices and preserves an existing working WinUSB binding. Composite parents and other interfaces are excluded. |
| Other receivers with **Beast, AVR or SBS** output | Use the supported network/serial input instead of direct USB | Decoded SBS is display/SBS-forwarding only; it cannot reconstruct raw frames or feed the vendor service. |

For Airspy, HackRF, SDRplay and other radios with a separate decoder, connect to the decoder’s local data output. A standalone receiver can keep feeding its existing network while this app reads a second output. The full Windows package includes an offline WinUSB setup helper for compatible RTL devices. USB serial receivers use their own COM driver. [Airframes hardware and connections](docs/AIRFRAMES-HARDWARE.md) · [Flightradar24, FlightAware, OpenSky and Plane Finder hardware](docs/ADSB-RECEIVER-HARDWARE.md)

**Jetvision Radarcape.** Select the Radarcape HTTP input under **Settings → Receiver and antenna** and enter the unit’s LAN address to display its published `/aircraftlist.json`. For a direct USB connection, leave the unit on its own supply and use its rear mini-B data port. The app can read SBS or Beast from the matching virtual COM port. The front USB-A connector is for accessories. [Radarcape setup](docs/USER-GUIDE.md#read-a-jetvision-radarcape-while-it-keeps-feeding) · [Jetvision interface reference](https://wiki.jetvision.de/wiki/Radarcape:Software_Features)

## Features

- **Settings** (`Ctrl+,`) opens a centred dialog, not a detachable panel. Save each section, then press Escape or Close to return. Use **Settings → Data sharing** for aviation and marine providers. **View** controls the map and panels. **WX** opens a small weather card at the bottom of the desktop map.
- **Shipping** lists all tracked targets, including those without a current position. Choose from 28 columns and select a vessel to inspect reported fields, its latest decoded report and recent messages. Keep marine messages separate from aircraft ACARS. [Shipping and alerts](docs/USER-GUIDE.md#shipping-messages-and-marine-weather)
- **Marine weather and contributors.** Search received wind, wave, tide and waterway summaries. Enable local ship alerts separately. Eligible AISHub contributors can filter positions by area, MMSI or IMO, choose a maximum age or check a station's last update. [Provider setup and limitations](docs/PROVIDERS.md#marine)

- **Incoming API data.** Open **Settings → API Data** in the Windows app or browser. Request aircraft positions for a map area from OpenSky, Plane Finder or FlightAware, or look up a flight by callsign with Plane Finder or FlightAware. Choose which provider may answer each type, set local daily and monthly request caps, and optionally set an automatic position refresh interval. The app takes turns among eligible providers and tries the next one when a provider is unavailable or its allowance runs out. All three start off. [Account setup and usage limits](docs/USER-GUIDE.md#api-data)

- **Standalone receivers and USB serial (0.20.0).** Use the main receiver for Beast, AVR or SBS. Under **Airframes → Radio sources**, connect to a receiver’s decoded TCP output, accept an incoming TCP or UDP feed, or read decoded reports directly from a USB serial port. A dAISy can supply AIS vessel reports on its COM port at 38,400 baud. [Connection instructions](docs/USER-GUIDE.md#airframes-radio-sources)
- **Airframes selection details and receiver sharing (0.19.1).** New settings enable aircraft lookup by default. Selecting a live local aircraft requests Airframes details for that exact ICAO address and callsign; when an exact fresh civil flight match exists, the panel can show the provider's flight number, airline only when supplied, origin/destination, and departure/arrival times labelled actual, estimated or scheduled. Retry the request or reselect the aircraft to try again. Saved lookup-off settings remain off, and local reception continues to update. Optional account-key access depends on your Airframes account and provider availability/quota. When a matching registration is returned, credited public photos are searched on Wikimedia Commons only for the selected aircraft; those images remain in memory, not on disk, and are sourced separately from Airframes. Receiver feed sharing is separate and independently opt-in. [Airframes setup and limits](docs/USER-GUIDE.md#airframes-radio-sources)
- **Share one receiver with FlightAware, Flightradar24 and OpenSky Network (0.17.0).** The official Flightradar24 feeder and two external feeder clients can use the same live 1090 MHz receiver. [Set up receiver sharing](#share-one-receiver-with-three-networks)

- **Plane Finder sharing and returned details.** Contribute live local receiver observations with an opt-in share code. When enabled, matching details returned with upload replies can include registration, aircraft type, flight number and route. Selecting a received aircraft with a fresh Plane Finder registration automatically looks for matching public photos on Wikimedia Commons and shows eligible results inline with photographer/licence attribution and a link to the Commons file page. The selected registration is sent to Commons; images are kept in memory and are not saved as an archive. [Receiver dashboard](https://planefinder.net/account/receivers)
- **Native receiver views.** View → **3D receiver view**, **3D coverage** and **Receiver performance** show fresh locally received aircraft, 24 hours of observed position coverage and input/message health. Coverage is based on recorded aircraft positions, not a guaranteed RF boundary. Input stream rate is bytes per second, not RF bandwidth; unavailable hardware telemetry stays unavailable.
- **Customisable airspace workspace.** View the map alongside the aircraft table and ACARS messages. Move, resize, group or hide panels and detach them to another monitor. Choose the order and visibility of aircraft columns. The desktop and browser each remember your layout.
- **Local ACARS feed.** Read received message text, aircraft identifiers, UTC times and decoder source. Filter the feed or hide link tests while other panels continue updating. Configure a compatible input under Airframes and radio sources.
- **Map and aircraft selection.** Click a marker or table row to inspect the aircraft. Map controls include antenna (`Home`), fit (`0`), waypoints and zoom. Range rings, an NM/km scale and true or magnetic bearings work without map tiles. The system tray offers live status and quick receiver controls.
- **Airspace workspace.** Aviation or metric units with flight levels, distance/bearing from your antenna, climb/descent trend arrows, flashing-red emergency aircraft, Find (Ctrl+F), a sortable aircraft table, follow-selected map centring and a remembered window layout. Display choices never change reception, uploading or recorded history.
- **Live aircraft details.** Callsign, ICAO24 address, squawk, position, altitude, ground speed, track, vertical rate, source and measurement ages, plus one-click privacy-safe telemetry summary copy for local receiver aircraft. Expanded groups show additional broadcast fields when available. Plane Finder returned registration, type, flight number and route can be shown when supplied. Selecting an aircraft with a fresh returned registration loads matching reusable Wikimedia Commons photos inline; the photographer and licence credit links to the Commons file page.
- **Optional Flightradar24 API display.** Connect an API token, choose light or full live positions, populate geographic bounds directly from the current Airspace map view, and set a refresh interval and result cap. ICAO24 matches use the local receiver position when present; an API position fills in only when that local row has no position and is labelled “Receiver · FR24 position”. API-only aircraft show provider attribution and ground/airborne state.
- **On-demand API data browser.** Tools → Browse Flightradar24 API data provides documented live and historic positions, flight summaries, events, tracks, airport and airline details, counts and usage where the subscription allows them, with one-click map viewport bounds, `Ctrl+Return` execution and in-memory `Ctrl+F` response search. Queries are manual and show their estimated credit cost before sending.
- **Flexible display filters.** Callsigns/prefixes, exact ICAO24 addresses, squawks, altitude, speed, distance, emitter category, display source (`Local receiver only`, `Flightradar24 API`, or specific receiver transport), ground/airborne state, position and emergencies. Save named presets (`Ctrl+Shift+F`).
- **Aircraft watches and alerts.** In-app history, system sound, native desktop notification requests and optional TLS email or HTTPS ntfy/Discord/generic webhook delivery. Cooldowns, quiet hours and rate limits control noise.
- **Reception statistics.** Aircraft encounters show when each callsign was last received, days ago and the number of separate encounters for that ICAO24 across retained history. Older approximate callsign dates are marked ≈. Live reception and recorded playback stay separate.
- **Worldwide airport reference.** Offline search across 5,282 large and medium airports, plus manual entries. Proximity counts show nearby reception, not confirmed arrivals or departures.
- **Controlled storage.** Set history age/size, snapshot interval and rotating-log limits. Oldest managed history is pruned automatically. CSV exports remain under your control.
- **Multiple sources and outputs.** USB RTL-SDR, Beast/AVR TCP or serial, SBS TCP and unsigned 8-bit I/Q playback; configurable RAW, SBS and timestamped Beast outputs.
- **Receiver tuning.** Compare complete 60-second samples, accepted Mode S messages per second, app rejections and anonymous Mode A/C replies. Windows 2.4 MHz also reports decoded-frame strength and corrected bits. Choose a supported gain step when reported, or test bandwidth, PPM and decoder controls. Frame strength is not a noise-floor or clipping measurement.
- **Receiver view and health.** View → **3D receiver view** plots fresh local aircraft; **3D coverage** summarises 24 hours of observed positions; **Receiver performance** shows available message counts, input byte rate and retained traffic history. The views report observed data; they do not guarantee radio coverage. GPS, power and survey values depend on compatible hardware. The Plane Finder client dashboard link can open a configured device host on port 30053.
- **Private message capture.** Set a size limit in Receiver to record delivered frames before aircraft validation, including unidentified or rejected frames. The local archive reports drops and rotates at the selected limit. It cannot recover transmissions the radio never demodulated.
- **Optional Flightradar24 sharing.** Protected sharing-key storage, official registration integration, feeder supervision and connection/MLAT monitor values after installing the optional sharing component.
- **API and receiver controls remain separate.** API results appear in the live display only. They never enter USB/network input, the official sharing feeder, receiver history or statistics, alert evaluation, CSV exports or receiver outputs. API polling is optional and runs only while enabled and the program is open. Its credential uses protected local storage; use is subject to the FR24 API subscription and terms.
- **Offline Support centre.** Search the full guide, browse topics, save it to Markdown and use interactive prefilled dummy examples. F1 opens help.
- **Private-by-default setup.** No default external alert recipient, local-only stream binding and no automatic support submission. A safe support template contains version/platform information without station details.

Receiver filters affect display/export only. Hidden local traffic is still received, counted, evaluated for alerts and uploaded when sharing is enabled. The API overlay has a separate result cap and geographic area; it does not turn the USB or network receiver into an internet source. API query results and the current overlay are held in memory for display and are cleared when the program closes; the on-demand browser also keeps its response only in its open window.

## A look inside

![Aircraft silhouettes and their broadcast categories](docs/images/aircraft-symbols.png)

![OmniRadar offline Support centre with searchable guides](docs/images/support-centre.png)

*The native Support centre. The guide is bundled with the application and works offline.*

![Prefilled dummy aircraft alert in the OmniRadar practice workspace](docs/images/practice-alert.png)

*Synthetic practice data, not a real aircraft report. This workspace cannot send alerts, open a radio or modify the live profile.*

## Try the source application

Use **64-bit Python 3.12**. The source UI, help, practice and supported network/serial inputs do not require a bundled USB decoder. USB/IQ decoding, official registration/upload and a complete offline installer require separately prepared native components; see [Building](BUILDING.md).

```powershell
git clone https://github.com/ufo8mycow14/FlightRadar24---Contributor-Windows-Linux-App.git OmniRadar
cd OmniRadar
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-desktop.txt
.\.venv\Scripts\python.exe src/launcher.py --practice
```

The practice workspace starts with fictional aircraft and prefilled receiver, filter, alert and storage examples. It creates no profile and makes no network requests. To open the full desktop application:

```powershell
.\.venv\Scripts\pythonw.exe src/launcher.py
```

`pythonw.exe` avoids a persistent console window. A packaged build uses the windowed `OmniRadar.exe`. Choose a source under **Settings → Receiver and antenna**, save, then **Start receiver**. Do not use the example antenna coordinates for a real receiver.

Linux uses the equivalent virtual-environment commands with `python3` and `.venv/bin/python`. A graphical session and Qt system dependencies are required. Linux runtime/hardware tests remain outstanding.

## Keep the app up to date

Open **Support → Software updates**, or **Updates** in the bottom bar. The Windows app checks published GitHub releases every 12 hours while running and checks at startup when overdue. Checks can be disabled; no background service runs while the app is closed.

Choose **Download update**, then **Install and restart**, or opt into **Automatically download and install updates**. Automatic installation is off by default, provides a 60-second countdown and a **Postpone this version** option, and waits while settings are being edited. The download's size and SHA-256 digest must match GitHub. Saved settings/history are retained and reception resumes if it was running. Windows elevation prompts still apply. A Git push alone does not distribute an update: publish a stable release with its matching Windows installer.

## Aviation waypoints

Use **WPT** on the map or **View → Aviation waypoints** to turn the layer on or off. The choice is saved. Zoom in for named markers and hover for coordinates/source; aircraft retain selection priority.

The bundled worldwide layer contains 119,716 **historical October 2013** fixes. With waypoints on, select or hover over a moving aircraft to see a yellow dotted guide toward a nearby fix ahead of its reported track. This is a directional estimate, not the aircraft’s filed route or navigation guidance. **Settings → Aviation waypoint data** imports newer CSV or X-Plane/FlightGear fixes you are entitled to use; imports stay local. See [waypoint data and import formats](docs/WAYPOINTS.md).

## Aircraft symbols, labels, hover and estimated conflicts

Open **Aircraft key** on the Windows or browser map for the 16 ADS-B category silhouettes, five ResponseWatchSA firefighting roles and flight-status colours. Hover over an aircraft for its category. Recognised firefighting callsigns carry a role tag. When the broadcast category is missing, the map uses the matching role pictogram or a directional marker.

Open **Settings → Display, storage and delivery → Display & units** for individual map-label fields: callsign, ICAO, altitude, ground speed, track, vertical rate, squawk, antenna distance and last-seen age. Choose **Custom** and tick only the fields you want, then **Save display settings**. Presets and hidden labels remain available. Hover over a plane or its label for more received information; click to open its full details.

In **Aircraft Details**, choose **Customise** to arrange the fields and sections, or **Detach** to follow the selected aircraft in a separate window. The panel can show local measurements alongside available provider records. You can also open a specific cached flight from **API Data**, including a result with no ICAO24 address. [Aircraft Details guide](docs/USER-GUIDE.md#details)

Fresh airborne observations can produce **yellow or red estimated-conflict warnings on both aircraft**. The app checks projected horizontal and vertical proximity together, using TCAS II reference thresholds with a documented low-altitude fallback. Estimates include aircraft hidden by filters; stale, incomplete and ground observations are counted as unassessed. Emergency broadcasts keep red priority. Estimates and flashing each have their own on/off control.

These ground-display estimates are not airborne TCAS, confirmed collision courses or manoeuvre guidance. Read the [thresholds, primary references and limitations](docs/CONFLICT-ALERTS.md). Missing reception can hide a conflict.

## What the receiver and API can show

The receiver display shows the **data actually received** from your antenna or selected stream. The optional API adds only the data returned by the Flightradar24 API for the area, endpoint and account subscription you choose. A map that works worldwide does not imply worldwide data is fetched automatically; live API requests use your configured geographic bounds and result limit.

Many messages omit position or particular measurements. Missing or expired values are not guessed. Emitter category is not an aircraft model. Plane Finder may return matched details with its feeder replies when that option is enabled. When a selected aircraft has a fresh Plane Finder registration, the app automatically sends that registration to Wikimedia Commons to find matching public photos; results are shown inline and held in memory, not saved as a local archive. The feeder does not provide photos. Flightradar24 API data can add provider-supplied fields and historical lookups according to the documented endpoint and your subscription, but the website does not guarantee that every displayed website feature is available through its API. Airline, registration, model, aircraft age, routes, schedules and passenger details appear only when supplied by an available source; they are never inferred from radio data.

A unique-aircraft count means distinct ICAO24 addresses. An encounter is separated by a 20-minute reception gap; it is not necessarily one flight. Airport proximity is not evidence of departure, arrival, origin or destination. This is hobby monitoring software, not a navigation or safety-of-flight service.

## Alerts without an app subscription

Local sound and desktop alerts need no external account. For remote alerts, use your own SMTP account, an ntfy topic, a Discord webhook or an HTTPS JSON endpoint. Provider free tiers, limits, privacy and phone background delivery vary; the app itself adds no alert subscription.

An alert includes the rule, received identity, timestamp, available position and motion data, source and measurement ages. Quiet hours retain events but silence delivery. Service acceptance is distinguished from actual inbox/phone delivery. External channels remain disabled until you configure them.

Open **Settings → Aircraft alerts** for aircraft rules and **Settings → Display, storage and delivery** for delivery preferences. [The full alert guide](docs/USER-GUIDE.md#alerts) explains setup and tests.

**Settings → Ship alerts** watches local AIS by MMSI, range, speed, beacon identity or message category. The desktop can request a local notification or chime; external aircraft delivery channels do not apply. Session alerts are independent of map visibility. Imported traffic, own-vessel reports and playback do not trigger ship alerts. Not a distress monitoring system.

## Statistics and disk use

| Managed data | Default | User control |
| --- | --- | --- |
| History database plus journal | 256 MiB, 30 days | 8–4096 MiB; 1–3650 days; recording on/off |
| Per-aircraft snapshot interval | 15 seconds | 5–300 seconds |
| Rotating diagnostic logs | 20 MiB | 1–1024 MiB; rotated-log age 1–365 days |
| Rotated-log age | 3 days | Configurable |
| Map tiles | 64 MiB | Separate fixed cache cap |

Statistics come from structured observations, independently of log files. Part of the history budget is reserved for safe SQLite writes. A full/unavailable disk reports lost history while reception continues. Exports, backups, recordings, installers and build files are outside managed budgets. [Storage guide](docs/USER-GUIDE.md#storage).

## Share one receiver with three networks

Use a live USB receiver, a Beast TCP/serial stream or receiver-timestamped AVR from your own receiver. The app can supply FlightAware PiAware and the OpenSky feeder with the same timestamped radio messages while its official Flightradar24 feeder runs independently. You can use one supported Linux or Raspberry Pi host for both external clients. An aircraft-data API subscription is unnecessary.

1. Stop the receiver. Open **Settings → Data streams and operation** and enable **Share live Beast data with a feeder**. The dedicated port defaults to **31005**. Choose **Local network** if the clients run on another machine, or **This PC only** for clients that can reach the receiver's loopback address. Save the data settings. The output carries unauthenticated TCP on the selected interface, so use a trusted network.
2. Under **Settings → Data sharing → Aviation → Flightradar24**, enable the official feeder with your existing sharing key or complete registration. For a T-feed contributing to other networks, Flightradar24 asks operators to turn off both FR24 MLAT options. Save and start the receiver. [Flightradar24 T-feed instructions](https://support.fr24.com/support/solutions/articles/3000115339-how-to-disable-mlat-on-t-feeds-)
3. On the **FlightAware** feeder host, configure PiAware with `receiver-type other`, `receiver-host` set to the receiver PC's reachable address and `receiver-port` set to `31005` (or your chosen port). Apply the settings and restart PiAware. Claim the feeder in your FlightAware account if it is new. [PiAware external receiver settings](https://www.flightaware.com/adsb/piaware/advanced_configuration) · [Claim a FlightAware feeder](https://www.flightaware.com/adsb/piaware/claim)
4. On the **OpenSky Network** feeder host, install `opensky-feeder` on Debian or Ubuntu, or run `sudo dpkg-reconfigure opensky-feeder` for an existing installation. Set **Dump1090 Feeder Host** to the receiver PC's address and **Dump1090 Feeder Port** to the same port you chose in the app. If using the SDR Enthusiasts container instead, set `BEASTHOST` and `BEASTPORT` explicitly, enter your OpenSky username and antenna coordinates, supply altitude in metres above sea level and retain the assigned feeder serial across restarts. [OpenSky Debian feeder](https://opensky-network.org/feed/debian) · [OpenSky container settings and initial serial setup](https://github.com/sdr-enthusiasts/docker-opensky-network)

If you already use Docker Desktop with Linux containers on the receiver PC, the SDR Enthusiasts PiAware and OpenSky containers also document external Beast inputs. Use the app's **Local network** setting, set both containers' `BEASTHOST` to `host.docker.internal` and `BEASTPORT` to the configured port. In the PiAware container use its documented `RECEIVER_TYPE=relay` configuration. The containers do not need the USB device. [PiAware container example](https://github.com/sdr-enthusiasts/docker-piaware#example-docker-composeyml-with-external-mode-sbeast-provider) · [Docker Desktop host networking](https://docs.docker.com/desktop/features/networking/networking-how-tos/)

Once aircraft are being received, check each account for recent station data. The app shows local feeder connections, and a single client such as PiAware can open several connections. The connection count cannot establish which provider credited the station. If no clients connect, check the receiver is running with a supported input, the port matches on both ends and the feeder host can reach the selected interface. Recorded I/Q, practice traffic, FLARM tracks, API results, SBS reports and untimestamped AVR messages stay off this dedicated output.

## Flightradar24 API

Open **Settings → Flightradar24 API settings…** or **Settings → Data sharing → Aviation → Flightradar24** to configure the optional live map overlay. Choose **Tools → Browse Flightradar24 API data…** to make an individual documented API query. Create an API token and subscription with Flightradar24 separately; the API token and receiver sharing key are different credentials. Entering an API token does not enable the official receiver feeder.

Live overlay requests require a geographic area and are bounded by the requested result cap. Select light or full positions and a refresh interval between 15 and 3,600 seconds; the overlay defaults to off. Smaller areas, lower result limits and longer intervals reduce the number of returned flights and likely credit use. Settings show the refresh frequency and an indicative upper-bound credit estimate; the on-demand browser lists documented endpoint credit costs before each manual query. Actual credit use depends on returned data, account plan and current Flightradar24 pricing. Endpoint permissions, retention and terms are set by Flightradar24. Browser results appear in that dialog only and are cleared when it closes.

Aircraft matching uses an ICAO24 address. A matching local row stays a single aircraft entry and retains its receiver data. If it already has a position, that receiver position remains the displayed one. If it has no position, the API position may fill the map location and is labelled “Receiver · FR24 position”; this display fallback does not write back into receiver data. Other API records are shown as API-only and attributed to Flightradar24. API records are kept in memory for the display and never enter receiver inputs, uploads, alerts, history/statistics, CSV export or stream outputs. The API overlay is not part of the optional headless loopback control interface.

The overlay refreshes only at its configured interval while enabled and the program is open; selecting **Run query** sends one on-demand browser request. Manual queries share the configured minimum request interval, and provider rate limits can require longer waits. While the browser is open, automatic map polling pauses and resumes when it closes. The live overlay also pauses during recorded I/Q playback so historical traffic is not mixed with live API positions. Close the program to stop live requests. The feature requires internet access and API subscription permission. An account may reject an endpoint the subscription does not include. See the [Flightradar24 OpenAPI specification](https://fr24api.flightradar24.com/documentation/Flightradar24-API.yaml), [credit overview](https://fr24api.flightradar24.com/docs/credit-overview), [storage rules](https://fr24api.flightradar24.com/docs/storage-rules/) and [subscription information](https://fr24api.flightradar24.com/subscriptions-and-credits/).

## Help and support

- **Support → Search help** or **F1**: complete offline user guide with full-text search and categories.
- **Support → Practice with dummy data**: editable examples, filter results and an alert preview without live side effects.
- **Support → About**: running version, Kieran O'Rourke, licence and project information.
- [User guide](docs/USER-GUIDE.md): same content as the application help.
- [Report an issue](https://github.com/ufo8mycow14/FlightRadar24---Contributor-Windows-Linux-App/issues): include version, platform, steps, expected behaviour and the observed error. Review attachments first; never post receiver keys, passwords, station coordinates or your whole profile.
- [Contributing](CONTRIBUTING.md): development and documentation changes.

Support copies project/issue addresses for you to open separately; it never launches a browser automatically or submits a report.

## Project status

| Area | Evidence / limitation |
| --- | --- |
| Windows x64 native app | Built and exercised on Windows, with live RTL-SDR Blog V4 reception in the development installation. |
| Filters, history and storage | Automated validation includes stale/missing values, retention, bounded storage and isolated playback. |
| Native support and practice | Search/navigation, validation, filter evaluation and side-effect isolation tested. |
| Flightradar24 upload | Previously corroborated by vendor reports and the owner's account-side online/recent-data confirmation for one installation. |
| MLAT | Flightradar24 settings show the request and official feeder status. Plane Finder's ordinary observation uploader has no qualified MLAT timing path. [MLAT receiver requirements](docs/MLAT-PLANEFINDER.md) |
| External email/phone delivery | Tests use mocked services; actual destinations and phone/inbox receipt require user setup and verification. |
| Linux x86-64 | Source/build path present; target runtime and hardware verification outstanding. |
| macOS | Future option. |

## Licence and credits

Copyright © 2026 **Kieran O'Rourke**. Project-authored controller/UI and documentation are open source under the **GNU General Public License, version 3 or later**. See [LICENSE](LICENSE) and [COPYRIGHT](COPYRIGHT).

Third-party code/data retain their own terms. The optional official feeder is proprietary and is **not included** in the public source repository. Qt/PySide6, pyModeS, pyserial, decoder/runtime components, OurAirports and OpenStreetMap are credited in [Third-party notices](THIRD-PARTY-NOTICES.md). Publishing source does not grant rights to redistribute every optional binary dependency.
## Airframes and additional radio sources

In the desktop app, select **Settings → Airframes and radio sources…**. Its **Airframes**, **Radio sources** and **Decoded reports** tabs configure sharing, lookup and additional reception. In the browser, open **Settings → Data sharing → Airframes** for account options and **Settings → USB & radio decoders** for sources. Sharing and aircraft lookup are independent controls. New settings enable lookup by default; a saved disabled preference stays disabled. Select a live locally received aircraft to request Airframes identity and a narrowly matched recent flight record for its exact ICAO address and locally observed callsign. Available details can include the provider's flight number, airline only when supplied, origin/destination, and departure/arrival times labelled actual, estimated or scheduled. Retry the lookup or reselect the aircraft to try again. Your local reception data continues to update while the remote lookup runs. A saved read-only account key is optional and only applies where Airframes grants account access; this application does not issue keys. Provider availability and quotas may limit requests. On Windows a saved key is protected using the operating system's credential protection; the web panel does not return it. The [Airframes API catalogue](docs/AIRFRAMES-CATALOG.md) describes the on-demand query browser and its bounds. The optional ACARS decode operation sends the supplied label/text to Airframes. Airframes feed sharing remains a separate opt-in.

Airframes sharing is separate from both public lookups and account API access. It does not require an API key. Choose a unique station ID for each shared profile and enable sharing globally and for that profile. After its first live report creates the station, open [Claim this station](https://app.airframes.io/myip) from the same public internet address used by the feeder. Confirm recent credited data in your Airframes account. A local **sent** status only means the client transmitted; it does not confirm station credit.

The documented Airframes destination routes include ACARS JSON over UDP 5550; VDL2 JSON over UDP 5552 or JSON-lines TCP 5553 (dumpvdl2), and vdlm2dec JSON over UDP 5555; HFDL JSON over TCP or UDP 5556; Inmarsat Aero L JSON over UDP 5571 and Aero C JSON over UDP 5561; Iridium aviation ACARS JSON-lines over TCP 5590; verified AIS JSON batches over HTTP 5599 or received `!AIVDM` NMEA over UDP 5597 (own-vessel `!AIVDO` and GPS stay local); and Airframes-format radiosonde JSON over UDP 5573. Iridium is available in this app as an external aviation ACARS TCP input. The AIS HTTP format accepts a `stationid`; raw NMEA is credited by public IP and cannot carry a custom station ID.

The Airframes xng decoder is optional in source builds and included in the complete Windows 0.19.0 package. Its local modes are ADS-B, UAT, ACARS, VDL Mode 2, HFDL, Inmarsat Aero/Aero-C/STD-C (EGC), AIS, COSPAS-SARSAT 406 MHz, maritime DSC, NAVTEX, weather radiosondes, ADS-L, VDES, DME, VOR, ILS, APRS/AX.25, end-of-train telemetry and radio time signals. Airframes feed eligibility is narrower: xng ACARS, VDL2, HFDL, Aero/Aero-C, AIS and radiosonde formats have documented routes. Iridium aviation ACARS is available only as an external TCP JSON-lines source, not a local xng mode. Airframes explicitly does not accept ADS-B or UAT feeds; other locally decoded modes are not automatically Airframes feeds. See the [user guide](docs/USER-GUIDE.md#airframes-radio-sources).

Up to eight additional source profiles are available. The attached USB device selector currently exposes RTL-SDR only. A physical RTL-SDR can be assigned to only one active source and cannot also be assigned to the primary ADS-B/FLARM receiver. The complete Windows package includes verified SoapySDR/RTL-SDR sidecars, the stable RTL port-path selector and app-local Microsoft Visual C++ runtime 14.44.35211 for xng; the selected RTL-SDR still needs WinUSB. The selector uses a unique serial where available and stable port identity for devices with blank or duplicate serials. This lets the same physical tuner remain selected when enumeration order changes. Builds without the verified stable module use the selector behavior their UI reports. A stable identity identifies a USB port; it does not prove radio reception. A dedicated SDR is recommended for ACARS, VDL2 and HFDL when the main ADS-B RF filter blocks those bands. The xng process sets `SOAPY_SDR_ROOT` and its library `PATH` to the bundled sidecar. See [building a complete Windows package](BUILDING.md#complete-windows-package).
