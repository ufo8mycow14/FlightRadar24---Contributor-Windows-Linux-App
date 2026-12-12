# OmniRadar user guide

Version 2.3.2 · Kieran O'Rourke

All example aircraft, coordinates and delivery addresses are dummy data. Practice never changes your live profile.

- [Your first reception](#start)
- [Share a receiver with Plane Finder](#planefinder)
- [Explore receiver views and performance](#receiver-views)
- [Receive nearby FLARM aircraft in Australia](#flarm)
- [Supported USB devices and drivers](#hardware)
- [USB, network, serial and recording inputs](#inputs)
- [Gain, sample rate and receiver tuning](#tuning)
- [Antenna location, altitude and range](#location)
- [Shipping, messages and marine weather](#shipping)
- [Map, rings and the aircraft list](#map)
- [Read the aircraft details panel](#details)
- [Create and save aircraft filters](#filters)
- [Watch an aircraft or an emergency code](#alerts)
- [Sound and desktop notifications](#local-alerts)
- [Send an email alert](#email)
- [Phone, ntfy, Discord and webhooks](#phone)
- [Quiet hours, cooldowns and delivery status](#quiet)
- [What an alert contains](#alert-content)
- [Understand the Statistics screen](#statistics)
- [Airports and proximity counts](#airports)
- [Limit history and log file growth](#storage)
- [Export aircraft and statistics](#export)
- [Share one receiver with FlightAware, Flightradar24 and OpenSky Network](#contributor-feeders)
- [Register and upload to Flightradar24](#sharing)
- [MLAT status and verification](#mlat)
- [RAW, SBS and Beast data outputs](#outputs)
- [Startup, stale aircraft and reconnects](#operation)
- [Import and export INI settings](#import)
- [Recorded playback and dummy practice](#playback)
- [Practice with prefilled dummy data](#practice)
- [No aircraft, sparse reception or blank map](#reception)
- [Logs, diagnostics and requesting support](#logs)
- [Profiles, backups and upgrades](#backup)
- [Privacy, credentials and network access](#privacy)
- [Glossary and units](#glossary)
- [About, licence and project](#about)
- [Software updates from GitHub](#updates)
- [Incoming API Data](#api-data)
- [Flightradar24 API data](#fr24-api)
- [Aviation waypoints on the map](#waypoints)
- [Airframes sharing, aircraft lookup and radio sources](#airframes-radio-sources)

<a id="start"></a>
## Your first reception

OmniRadar — Combining Land Air & Sea. View aircraft and vessels on one map, inspect ADS-B, Mode S and AIS reports, and choose whether to share them. The desktop runs in its own window.

### Start here

1. Connect a supported RTL-SDR USB receiver and a suitable 1090 MHz antenna. Keep the antenna clear of obstructions where practical.
2. On Windows, run the complete installer if the receiver needs its WinUSB driver. Open OmniRadar.
3. Open Settings from the menu or press Ctrl+comma. The settings window is separate from movable panels. Save the changes you want on each page. Close or Escape returns to the workspace. In a narrow browser window use the section selector at the top.
4. Choose Settings → Receiver and antenna. Set Input type to USB RTL-SDR · 1090 MHz. Scan USB receivers and select the decoder index, normally 0.
5. Enter your own antenna coordinates and altitude if known, then Save receiver settings. The altitude field is in feet above mean sea level: metres × 3.28084.
6. Select Start receiver. Watch accepted messages and the aircraft table in Airspace. A map marker appears only after a position has been decoded.
7. Use Support → Practice with dummy data to explore without a receiver. Close the app normally to stop its receiver and feeder.

### Check Station pulse

Choose Station pulse in the toolbar or press Ctrl+Shift+H. The browser shows the same summary above the map. Each bar covers five seconds of accepted reports, oldest first. A short dash means zero reports; an empty bar predates this receiver session.

Quiet input means 30 seconds have passed without an accepted report. Check local traffic and your connection before changing settings. Reconnecting, recorded playback and display-only snapshots are separate states. None confirms upload credit.

Copy summary copies the source type, status, counts and age. It does not include identifiers, credentials, locations or message text. Performance opens more detailed receiver measurements.

### What to expect

Radio range depends on antenna, placement, local terrain, aircraft and interference. A connected device with no messages does not establish a software failure. The local receiver shows traffic from your antenna or stream; the optional Flightradar24 API overlay can add provider-supplied live data for its configured geographic area, limit and account subscription.

Uploading is optional. Plane Finder may return aircraft details with a matching upload reply. When you select an aircraft and a fresh Plane Finder registration is available, the app automatically searches Wikimedia Commons for public photos. The selected registration is sent to Commons; the photo is not sent by Plane Finder.

<a id="planefinder"></a>
## Share a receiver with Plane Finder

The Windows app can contribute live receiver observations directly using a Plane Finder share code. You can use the receiver dashboard to check station credit.

### Connect your receiver

1. If you already have a receiver code, open Settings → Data sharing → Aviation → Plane Finder. Paste the code into Receiver share code and choose Save receiver code. You can do this before entering your antenna coordinates. The field clears after Windows stores the code and the status confirms it is saved for this Windows user.
2. If you need a new code, save your antenna latitude and longitude in Receiver. Under Plane Finder, enter your account email, check the displayed coordinates and choose Create receiver share code. The app sends your email and coordinates to Plane Finder over HTTPS and stores the returned code on this computer.
3. Sign in to the Plane Finder receiver dashboard to link or check this receiver. Use Copy share code if the dashboard asks for it. Your Plane Finder password belongs on the Plane Finder website.
4. To start sharing, save your antenna latitude and longitude in Receiver, select Share live receiver observations with Plane Finder and choose Save Plane Finder settings. Start live USB, Beast or AVR reception and check the receiver dashboard for station credit.
5. If the app reports that the result is unknown, check your account or contact Plane Finder support before requesting another code. If Plane Finder issued a code but Windows could not save it, use Copy share code before closing the app, paste the code into the existing-code field and save it.

### Returned aircraft details

Enable Show Plane Finder aircraft details to see registration, aircraft type, flight number and route when an upload reply supplies them. Select an aircraft you receive and look for the Plane Finder aircraft details section. Missing details are normal.

The returned details come from Plane Finder's reply to your own uploaded observations, not a global flight-data lookup. Results require an enabled sender, a matching callsign and a reply containing those fields. They can be absent even when the aircraft is received.

When a fresh Plane Finder registration is available, selecting that aircraft automatically searches Wikimedia Commons for public images. Results that match the exact registration and have a reusable licence appear inline in the details panel. Each result shows photographer/licence attribution and links to its Commons file page; Open Plane Finder aircraft page links to Plane Finder. The selected registration is sent to Wikimedia Commons. Images are held in memory for display and are not saved as a local archive. This lookup does not use an undocumented Plane Finder photo endpoint. Photos may not exist, and no photo is included in Plane Finder's upload reply.

<a id="receiver-views"></a>
## Explore receiver views and performance

Use the View menu to inspect nearby received aircraft, observed position coverage and measured receiver input health.

### 3D receiver view

1. Open View → 3D receiver view. The scene uses fresh local receiver aircraft with usable positions and altitude. Select an aircraft to open its details.
2. Use the arrow keys to rotate the view, plus/minus to zoom and Home to reset. The perspective is an alternate visualisation of received positions, not a source of additional aircraft data.

### 3D coverage

Open View → 3D coverage to inspect locally recorded aircraft positions over the available 24-hour period. A position needs valid antenna coordinates and a received aircraft position. Empty time buckets are gaps, not evidence that reception was impossible.

The plotted envelope describes where aircraft positions were observed. It is not an RF propagation model, signal-strength survey or guaranteed range boundary. Its shape depends on traffic, aircraft altitude, terrain, antenna and receiver uptime.

### Receiver performance

Open View → Receiver performance to inspect available Mode S and Mode A/C counts, accepted messages, message-type breakdown and recent traffic history. History uses retained local receiver observations and shows gaps where no samples were recorded.

Input stream rate is measured in bytes per second at the input boundary; it is not RF bandwidth. GPS fix, receiver power, surveyed antenna pattern and noise-floor readings appear only if the selected hardware reports them. Current generic inputs may not provide those measurements. Missing hardware telemetry is shown as unavailable rather than estimated.

### Plane Finder hardware dashboard

For a Plane Finder Radar device that exposes its client dashboard, enter that device's host in the Plane Finder client dashboard section of View → Receiver performance, then open the dashboard on port 30053. This is a link to the device dashboard; it does not make GPS-survey measurements available to other receiver hardware. GPS survey controls apply to compatible Plane Finder Radar hardware.

<a id="flarm"></a>
## Receive nearby FLARM aircraft in Australia

Use a separate, available Windows RTL-SDR and an antenna suitable for 917–926.2 MHz to receive Australian FLARM position broadcasts alongside your 1090 MHz receiver.

### Select a free radio for FLARM

1. Connect an available RTL-SDR whose tuner and antenna cover the Australian FLARM band. A 1090 MHz-only filtered receiver or antenna amplifier can block these signals.
2. Save your antenna coordinates in Settings → Receiver and antenna and check that the computer clock is synchronised. The decoder uses reception time and the station location to interpret broadcasts.
3. In Settings → Open settings → FLARM, select Find USB tuners. Choose an unused device, enable Receive and show nearby FLARM aircraft and select Save FLARM settings. Windows can identify a tuner by its USB interface even when its serial number is blank. If you move that tuner to another port, scan again and confirm the selection.
4. Check the FLARM receiver status. Look in Airspace for a fresh FLARM position from an aircraft within radio range. Tracks expire when fresh position reports stop.

### Which aircraft can appear

The decoder recognises FLARM Air v6 and v7 position reports. Visibility depends on the aircraft transmitting a supported report, local terrain, antenna placement and the frequency the tuner can hear at that instant. The European 868 MHz plan uses different channels.

No-track and stealth reports are excluded. FLARM positions are held temporarily for local display. The ADS-B sharing services, historical sightings and raw ADS-B outputs use their own input.

<a id="hardware"></a>
## Supported USB devices and drivers

The intended receiver family is RTL2832U RTL-SDR with a suitable tuner for 1090 MHz. Compatibility and observed hardware tests are different.

### Hardware support

| Setting | Example / value | Meaning |
| --- | --- | --- |
| RTL-SDR Blog V4 | Live reception tested on Windows x64 | This is the physically tested USB receiver. |
| RTL2832U with R820T / R820T2 | Supported family; other models unverified | RTL-SDR Blog V3 and generic dongles need their own device/tuner check. |
| Installer USB IDs | 0BDA:2832, 0BDA:2838; SDR interface 0 or single-interface 0BDA:2832 | Automatic WinUSB installation is restricted to composite Realtek 0BDA:2832/0BDA:2838 SDR interface 0 and single-interface 0BDA:2832 devices. It leaves composite parents and secondary interfaces alone. |
| Other radios | Beast / AVR / decoded SBS input | A network or serial source can supply data even when its USB radio is unsupported. |

### Windows driver setup

1. Close other software using the dongle. Connect it directly to a reliable USB port.
2. Run the complete installer. It checks supported devices and preserves a working WinUSB binding; Windows may ask for administrator or driver confirmation.
3. The helper uses Windows' inbox WinUSB driver. Its device-specific catalogue is locally signed, not WHQL certified.
4. Open the app and Scan USB receivers again. The portable app does not install drivers; rerun setup when a supported device needs provisioning.

### Limits

A device appearing in a USB list is not proof of usable reception. Airspy, HackRF, SDRplay, 978 MHz UAT and Kinetic proprietary binary modes are not supported USB paths in this application.

Windows x64 is the tested platform. Linux x86-64 has source/build support but no hardware/runtime verification in this project. macOS is a future option.

<a id="inputs"></a>
## USB, network, serial and recording inputs

Stop reception before changing an input. Save the settings and start again. Only one configured input is active at a time.

### Choose a source

| Setting | Example / value | Meaning |
| --- | --- | --- |
| USB RTL-SDR | Decoder index 0 | First receiver enumerated by the decoder, not a Windows port number. |
| Beast TCP | 127.0.0.1 : 30005 | Timestamped binary stream. Use the actual source host/port. |
| AVR TCP | 127.0.0.1 : 30002 | Raw hexadecimal messages. Plain AVR without sample timestamps cannot provide MLAT timing. |
| SBS TCP | 127.0.0.1 : 30003 | Decoded BaseStation reports; supports local display and SBS output, not raw reconstruction or uploading. |
| Radarcape aircraft list (HTTP) | Radarcape LAN hostname or address, normally port 80 | Read the receiver’s aircraftlist.json for the map and aircraft list. Its own decoder and built-in feeders continue to run. |
| Beast / AVR / SBS serial | COM3 on Windows; /dev/ttyUSB0 on Linux | Choose the receiver’s published baud rate. Available rates range from 9,600 to 3,000,000 and include 230,400 and 460,800. |
| Recorded I/Q file | Unsigned 8-bit interleaved I/Q .uc8 | Choose the file and original sample rate. Recorded playback cannot be uploaded as live traffic. |

### Read a Jetvision Radarcape while it keeps feeding

1. For the aircraft list, connect the PC to the Radarcape’s network. In Settings → Receiver and antenna choose the Radarcape HTTP input, enter the device hostname or IP address and its HTTP port (normally 80), save and start. The app requests /aircraftlist.json. Jetvision provides this endpoint for external applications. No file share, SSH login or disk mount is required.
2. For USB, leave the Radarcape on its own power supply. Jetvision specifies connecting the external 5 V supply before attaching the rear mini-B data cable. The front USB-A port is for accessories. If Windows exposes a network interface on the rear gadget and the Radarcape web page is reachable there, the same HTTP input can use that address.
3. If Windows exposes a COM port, choose the Radarcape’s USB serial output format in its configuration. Jetvision says this selection takes effect without rebooting. For its Port 30003 format, choose SBS serial in this app and select the matching COM port. On first-generation units, one of the two serial ports is a debug console. Use the data port. For Beast binary output, choose Beast serial.
4. For an Ethernet stream, Jetvision documents CRC-checked Mode S on port 10003 and decoded SBS on port 30003. Use Beast TCP or AVR TCP to match the selected raw wire format, or SBS TCP for decoded reports. Keep the app’s optional uploads off if the Radarcape already feeds those accounts.

### Practical checks

Host fields take a hostname or IP address without http://. The input TCP port can be 1–65535. If you use a remote source, configure its host rather than leaving the example loopback address.

Windows accepts 2.0 or 2.4 MHz USB/IQ sample rates. Linux's decoder requires 2.4 MHz. Windows playback runs at decoder processing speed; Linux playback is paced. Playback statistics are kept separate from live statistics.

<a id="tuning"></a>
## Gain, sample rate and receiver tuning

Begin with defaults, change one setting at a time, and compare accepted traffic over similar periods. More gain does not always produce better reception.

### Tuning reference

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Tuner gain | −10 dB | Automatic gain sentinel; manual gain accepts 0–60 dB. |
| Frequency correction | 0 PPM | Offset correction from −1000 to 1000 PPM; tune only with evidence. |
| Digital automatic gain | Off | Digital AGC is separate from tuner automatic gain. |
| Bias tee power | Off | Enable only if the attached active antenna or amplifier requires it and the radio supports it. |
| DC filter | On | Decoder DC filtering. |
| Phase enhancement | Off | Optional decoder enhancement. |
| Bit error correction | 1 bit | Off, 1 bit, or up to 2 bits. Correction is not proof of message authenticity. |
| Sample rate | 2.4 MHz | Match the decoder/input. A recording must use the rate at which it was captured. |

### Apply changes

1. While receiving, keep a complete 60-second baseline on the Receiver tab. Change one setting at a time and compare similar traffic over several minutes. Accepted Mode S per second, app rejects, corrections and strong-frame share describe received messages, not all transmissions. Frame level in dBFS is not RF SNR or a clipping measurement. Missing measurements are unavailable, not zero.
2. Stop receiver, change the Receiver tab values and Save receiver settings.
3. Start receiver and compare messages, rejects and range. Check Logs & diagnostics if the decoder rejects an option.
4. Windows USB bandwidth: leave at 0 for driver default, or request 300–3200 kHz. A narrow filter can distort pulses. Phase enhancement applies at 2.0 MHz only. Windows 2.4 MHz provides frame strength and correction counts; Beast may supply strength, while standard AVR and SBS have no RF levels. Network and serial receivers must be tuned at the source.
5. Mode A/C replies have neither an aircraft address nor a position; they are counted but never assigned to a plane. GPS and altimeter readings are available only through transmitted ADS-B or Mode S fields. No filed route, 978 MHz UAT, 1030 MHz interrogations or direct sensor data are obtained from a 1090 MHz receiver.
6. For a private rotating archive set Local message archive above zero (MiB). The message-capture folder in the application data directory contains JSON Lines arrays: Unix reception time, input, message type, hex payload, receiver clock, signal byte and corrected bits. Null means not provided. Anonymous replies append possible Mode A code and, only for valid Gillham patterns, an alternative Mode C pressure altitude; neither is an identified flight. SBS stores original line bytes including the terminator. Capture precedes app validation but follows radio demodulation. Oldest segments expire; dropped entries and disk errors are reported. No archive is uploaded.
7. Try better antenna placement before assuming a tuning change can compensate for an unsuitable antenna.

<a id="location"></a>
## Antenna location, altitude and range

Your receiver location enables local range calculations and a useful map centre. Enter the antenna location, not an aircraft or an airport location.

### Example only

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Latitude | 0.000000 | Dummy point in the Atlantic. South is negative; valid range −90 to 90. |
| Longitude | −30.000000 | Dummy point. West is negative; valid range −180 to 180. |
| Antenna altitude AMSL | 100 feet | Dummy altitude above mean sea level, not height above ground. Metres × 3.28084 = feet. |
| Maximum position range | 300 NM | Local position plausibility/display range; 1–21600 NM. It does not improve radio sensitivity. |

### Use your own values

Enter both latitude and longitude or leave both blank. The map starts globally when no station is configured. Distance filters cannot match when a station or fresh aircraft position is missing.

Use the same accurate antenna location and altitude for the official feeder registration. MLAT also depends on timestamp quality, surrounding stations and vendor permission.

<a id="shipping"></a>
## Shipping, messages and marine weather

Use Air, Air + sea or Sea to choose which traffic appears. The display choice never starts an input or grants permission to share data.

### Connect a USB AIS receiver

1. Choose Air + sea, then Settings → USB receivers and decoders. Stop radio sources before editing. Add AIS serial for a receiver that sends NMEA, or Add sea · AIS for a supported SDR. Add air · ADS-B and Add any source provide other choices. Use a different device per active decoder. You can mix up to eight additional profiles. Leave sharing off for local use.
2. Choose the receiver's data port, for example COM5 or /dev/ttyACM0. Start at 38,400 baud. If the device manual specifies 4,800 or 115,200, use that instead. Optional GPS parsing accepts valid GGA and RMC fixes and does not change your antenna location.
3. Save the profile and start radio sources. Check input and rejection counts. Bad checksums, unmatched fragments and malformed messages do not create positions. The aircraft Start receiver button is separate.
4. Open View → Shipping or use Ships on the map. Choose All targets for the complete list, including those without a current fix. Use Columns to select from 28 fields. Select a vessel for identity, voyage, dimensions, movement, range, reception and the available decoded report. Use Show vessel on map for a current fix. Stale positions disappear after ten minutes or on disconnect. Missing coordinates are never replaced with zero.

### Read separate reports

Blue marks local AIS; purple marks an AISHub position. Unknown headings use squares. Beacon identities beginning with 970, 972 or 974 are flagged, not confirmed distress incidents. This display is not a navigation, distress monitoring or rescue service.

Open Shipping messages and weather independently of ACARS. Filter by safety text, weather, notices, binary data, network traffic, position or identity. Select a report for UTC, channel, raw NMEA and decoded fields. Unrecognised binary applications retain a hex payload. GPS is local and is not an AIS message.

Search summaries for wind, gusts, waves, current, water level, visibility, tidal windows and waterway notices. A ≥ or > sign marks a lower bound, not an exact reading. A missing reading is not zero. Select an entry for reported current depths, temperatures and other available measurements.

Pause a list to keep reading while the map updates. Unpause to locate a current position. Use Panels to move, float or close either list. Desktop columns can be resized and reordered; browser panels can be moved in Customise layout or opened in a window.

### Set ship alerts

1. Select a local vessel and choose Watch ship, or open Settings → Ship alerts. Enter up to 100 nine-digit MMSIs separated by commas. You can also watch a radius around your saved receiver, a speed threshold, beacon identities, safety messages, waterway notices or marine weather.
2. Choose desktop notifications or a chime if wanted. Set a cooldown per vessel and condition, enable ship alerts and save. Test locally does not send a message. The native app handles desktop and sound requests. Quiet hours silence those channels.
3. The station limits ship alerts to 20 events per minute. Limits and cooldowns use elapsed time, so correcting the station clock does not restart or extend them. A suppressed alert is not queued. A fresh matching report can raise it when the limit and cooldown allow. Do not rely on this monitor for emergency notification.
4. The receiver and local AIS source must be running to receive new reports. Imported positions, playback and own-vessel messages do not trigger alerts. Acknowledge displayed alerts to mark them read. Up to 50 events stay in this session. Aircraft alerts remain separate.

### Use a partner connection

Sharing is off by default. Get an agreement, host and UDP port from the partner first. Stop radio sources, open Settings → Data sharing → Marine, select the partner tab, choose an enabled serial AIS source and enter that partner's assigned details. Enable only the intended partner, save, then restart sources. This sends unencrypted AIVDM, including safety messages. A sent count is not proof of delivery. Before changing a port or removing a source, disable and save every partner using it. Airframes sharing is a separate setting.

Use Left and Right to switch partner tabs. In the browser, Home and End reach the first and last partner. Switching tabs keeps edits in that window; Save applies only to the selected partner. Discard edits reloads all saved destinations. A named tab is not proof that the site accepts raw UDP.

Eligible AISHub contributors can save a key and choose a small area, nine-digit MMSIs or seven-digit IMO numbers. Enter up to 20 numbers per list separated by commas. Choose a maximum position age of 1–10 minutes. Save, then choose Get positions or enable automatic requests. The refresh interval is separate from the age limit.

Choose Check station with the numeric ID from the AISHub station page for its last update, ship count and the number heard only by that station. The ID is not saved. Both actions use the saved key and share a one-minute wait. The Ships panel shows the latest result. A station update is not proof of delivery from this computer.

A fresh local position takes priority. An imported fix can retain local identity fields, labelled in vessel details. Only incoming local reports can trigger alerts. Imported positions are display-only and are never shared back. Review station location and data terms before joining.

<a id="map"></a>
## Map, rings and the aircraft list

Display aircraft and vessels on the same map. Choose the panels and columns you want to see, or move panels to another monitor. Your layout is saved for the next session.

### Find tools and review station changes

Select Find a tool or press Ctrl+K and type words such as radar, AIS or sharing. Use arrows and Enter to open a match. Browser shortcuts can be reserved by the browser, so the on-screen controls are always available.

Open Station journal (Ctrl+Shift+J) for a paused reading of Station pulse and up to 24 observed changes, newest first. Times are UTC. Reception continues; reopen to refresh. The journal is held in memory and cannot reconstruct gaps between checks.

### Switch between ATC Radar, Marine Radar and Map 3D

ATC Radar is the default dark geographic view. Choose Map 3D for a tilted map with aircraft silhouettes and lines down to their reported coordinates. The vertical scale is illustrative: 400 ft per pixel, capped at 108 pixels, with no lift for ground, unknown or non-positive altitudes. It does not show terrain clearance. Switch back without losing centre, zoom or selection. Each interface remembers an explicit choice locally when storage is available.

Choose Sea to open Marine Radar automatically. The three map buttons change the display, not the traffic filter. To show aircraft and ships together, choose Air + sea and then Marine Radar. Leaving Sea restores your earlier air display. The desktop View menu and Find a tool offer the same three views.

Marine Radar is a north-up map overlay, not a radar sensor. Rings show approximate nautical miles from the map centre, not your own ship. Pan to change the reference, centre on the antenna to use its position, or zoom to change range. Use the ship list for receiver-relative distance and bearing. The dial is illustrative, especially at high latitudes or wide zooms.

A triangle points along the reported heading or, when unavailable, the course over ground. A short line shows reported course, not speed or a prediction. A square means direction is unknown. Select a vessel for details. Only current AIS positions appear. Unreported vessels and other hazards may be absent. Not for navigation.

In ATC Radar each aircraft square marks a received position. A short line shows the reported direction of travel, not a predicted route. Dots trace recent positions. Select a square or its label to open details. Cyan marks your selection. Emergency and estimated-conflict colours take priority.

Labels normally show the callsign or ICAO address, then altitude or GND and ground speed when available. Desktop display units and custom or hidden labels still apply. The separate range radar is unchanged. Use this display for monitoring only, not navigation or air traffic control.

### Explore your airspace

1. Drag the map to pan. Double-click to zoom in one level around that point; use the +/− overlay buttons or wheel to adjust further.
2. Select an aircraft marker or table row to open its live details. Double-click a row to centre that aircraft.
3. Use the antenna reticle button (or press Home on the map) to return to your receiver location, or the fit button (or press 0) to frame current received positions.
4. Use Ctrl+F to open the Aircraft table and search. Choose Columns to show, hide or reorder its fields. In the desktop app, you can also drag a column header or resize it by its edge.
5. Toggle the PTH button (or View → Airport flight paths) to display observed local arrival, departure and overflight tracks per airport, filtered by all flows, specific runways, or 8-point wind direction using bundled OurAirports runway geometry.
6. Choose WX or View → Weather card to show nearby METAR weather at the bottom of the map without moving your panels. Choose WX again to hide it. The app sends the public four-letter airport code when it fetches weather. Choose the wind-direction control to view flight paths for the current wind.
7. Open Filters to limit displayed traffic. Clear filters to restore all received aircraft.
8. Use Find (Ctrl+F) to jump to a callsign or ICAO address without changing your saved filters. Click a column heading to sort the list; aircraft missing that value stay at the bottom.
9. Distance, bearing, the map scale bar and the dotted rings follow your chosen display units (nautical miles in aviation display, or kilometres/metres in metric display); rings step every 50 units from your antenna latitude/longitude. Leave the station position unset and station rings/distances stay blank rather than guessing.
10. An aircraft broadcasting an emergency squawk (7500, 7600 or 7700) or transponder emergency state flashes red on the map with a pulsing ring, and its list row is red. Display & units can switch the flashing off for a steady red marker. It is shown as received and is not independently verified.
11. Window size and layout are remembered for next time. Close the details panel to regain space. The system tray icon shows live receiver status on hover, brings the window forward on click, and provides quick Start/Stop receiver and navigation actions on right-click.

### Identify aircraft silhouettes

Shapes and sizes follow the received ADS-B emitter category: light, small, large, high-vortex, heavy, high-performance, helicopter/rotorcraft, glider, lighter-than-air, parachutist, ultralight, uncrewed and space/transatmospheric craft. Surface vehicles and ground obstacles have distinct symbols too.

Open Aircraft key on the Windows or browser map to see each silhouette alongside its name. The Windows Tools → Aircraft symbol guide menu also opens the key. Hover over an aircraft to read its category.

The key includes Air Observers, Helitak, Firebird, Firespotter and Birddog. Recognised firefighting callsigns carry a role tag on the map and in the aircraft list. When a role matches and the broadcast category is unknown, the marker uses the role's pictogram and the category still reads Unknown category. Other unknown categories use a directional marker. A role tag identifies a callsign convention. The current assignment and exact aircraft model can require other information.

Silhouettes turn with received ground track. Balloons, parachutists and obstacles stay upright. Live aircraft and their dotted trailing lines are colour-coded by observed flow: emerald green for descending arrivals, royal blue for climbing departures, teal for en-route/level traffic, and slate on the ground. Selected aircraft stay amber; emergency and estimated-conflict colours and flashing apply to every silhouette with highest priority.

### Arrange your workspace and use two monitors

1. In the desktop app, use Panels → Arrange panel to choose a dock position, group two panels as tabs or send a panel to a monitor. You can also drag a panel by its title. Drag a divider to change the space each panel receives.
2. For example, leave the map on the main screen and put ACARS messages and the aircraft table on a second screen. Selecting an aircraft still opens the same live details. Aircraft Details → Customise controls the fields within that panel.
3. The desktop saves the workspace in the receiver profile. If a monitor is disconnected before the next launch, its detached panels reopen on an available screen.
4. In the browser, choose Customise layout to show or hide widgets, move them earlier or later, or place them in the Map area, Side panel or Lower section. Choose Open in window to detach a widget. The browser remembers its own layout. If it blocks a saved window, allow pop-ups for the app and choose Restore detached panels.

### Read live ACARS messages

Open Settings → Airframes and radio sources to configure and start a compatible local decoder or an external decoded input. You can use a separate receiver for ACARS while the main receiver continues to supply the aircraft map. The message feed works locally with Airframes sharing turned off.

Look for the flight or aircraft identifier, the UTC time, the receiving source and the carrier protocol on each message. The panel shows the supplied text and can explain recognised message formats. A message can arrive without an aircraft position or an aircraft identifier.

Use the search field to narrow the feed and Hide link tests to remove routine test traffic from the display. Clear view dismisses the current messages from the panel. Reception continues.

### Internet and freshness

OpenStreetMap Road tiles and optional Esri World Imagery Aerial tiles require internet access and share a separate 64 MiB cache. Attribution stays visible in the bottom bar at the right. The tile provider sees map-area requests and your IP address, not your aircraft payload or sharing key.

Range rings, the compass and aircraft positions work without map tiles. Dotted track lines are recent session observations, and Airport flight paths reflect locally recorded SQLite history only—never official ATC procedures or filed routes. Stale or missing positions are not current aircraft locations.

### Choose aircraft labels and hover details

1. Open Settings → Display, storage and delivery → Display & units.
2. Choose Custom map labels. Tick callsign, ICAO, altitude, ground speed, track, vertical rate, squawk, antenna distance and last-seen age individually. Save display settings applies only display preferences. Callsign/detailed/hidden presets remain available.
3. Hover over an aircraft or its label to see more available broadcast information, position, measurement source and age. Click opens the full details panel. Hover can be switched off independently. Missing registration, routes or other database information is not invented.

### Yellow and red estimated conflicts

Both aircraft flash yellow for a predicted close approach and red for the shorter, tighter proximity window. Emergency broadcasts retain red priority. Table rows and the selected details panel describe the estimate. The enable and flashing switches are independent; flashing off leaves a steady warning colour.

Estimates require airborne status, coordinates, barometric altitude, ground speed, true track and barometric vertical rate no more than five seconds old. Both horizontal and vertical proximity must occur at the same time. Missing, stale and ground observations count as unassessed, not safe. All received aircraft are checked, including partners hidden by filters.

TCAS II reference thresholds vary with altitude: caution timing is 20–48 seconds and resolution advisory timing is 15–35 seconds. This app uses a simplified proximity prediction, not TCAS tracking or advisory logic. Below 5,000 ft pressure altitude it uses a documented 25/15-second fallback because height above terrain is unavailable. These ground-display estimates must not be used for navigation or separation decisions and give no manoeuvre instructions. See docs/CONFLICT-ALERTS.md for the complete thresholds and FAA/EUROCONTROL sources.

### Display units, labels, rings and north reference

Settings → Display, storage and delivery → Display & units chooses aviation units (feet, knots, nautical miles) or metric conversions (metres, km/h, kilometres), map label detail, station range rings and keeping the selected aircraft centred (also available directly via View → Follow selected aircraft on map). Press Esc on the map to exit full screen or close the selected aircraft details panel, and Ctrl+E to export the visible aircraft table to CSV. These choices affect presentation only; reception, uploading, alerts and history keep broadcast values.

Altitude at or above 10,000 ft is also shown as an approximate flight level, for example 35,000 ft · FL350. The receiver cannot confirm the pressure setting, so treat FL as shorthand. Metric values are converted from the broadcast feet and knots, not re-measured. Up/down arrows summarise the broadcast vertical rate; a level arrow covers rates within ±100 ft/min.

The compass and the N/E/S/W labels on the rings follow your chosen north reference. The background map itself is drawn with true north up. For magnetic bearings, enter the current magnetic variation for your antenna location from a chart (degrees, east positive); the compass, cardinals and table bearings then read in degrees magnetic (°M). The app does not calculate variation itself.

<a id="details"></a>
## Read the aircraft details panel

Select an aircraft on the map or in the aircraft table to see its receiver measurements and available provider information. You can arrange the details and keep them on another screen as you change aircraft.

### Arrange your details

Open Customise in the panel. Select the sections and individual fields to show, change their order or labels, and choose the column count, spacing and text size. Apply the layout to use it for subsequent aircraft. Reset restores the default arrangement. The Windows app and the web panel each remember their own layout.

Create a named group to bring fields from different sections together. For example, put the receiver’s altitude beside a departure gate returned by FlightAware. The web panel also has Favourites for frequently used fields. Your selections are remembered when an aircraft has no value for a field.

Choose Detach and move the details window to another monitor. Select another aircraft on the main map or in the list to update the same window. Use its dock control to bring it back. In the web panel, allow the app to open its details window if your browser asks.

### Inspect incoming provider data

Available regional observations and named flight results are grouped by provider and request type. Each record shows its source and retrieval time. OpenSky can supply position source, reporting sensors and altitude measurements. Plane Finder can supply registration, flight number, route and movement information. FlightAware can supply codeshares, flight progress, delays, gates, terminals, baggage claim and separate scheduled, estimated and actual gate and runway times. Fields appear when the provider returns a value for the selected aircraft or flight.

To inspect one specific result, open API Data and select its aircraft details action. This also works for flights with no ICAO24 address, or several flights using the same callsign. It reads the result the app already holds. Fetching newer data uses the separate API Data controls and your configured request limits.

### Identity and motion

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Callsign / ICAO24 | DEMO101 / A00001 | Dummy identifiers. A callsign is transmitted text; ICAO24 is the aircraft's 24-bit address. |
| Altitude | 6500 ft | Barometric and GNSS values are separate when available. |
| Ground speed / track | 145 kt / 075° | Movement over the ground; not necessarily airspeed or heading. |
| Vertical rate | +320 ft/min | Positive is climbing; negative is descending. |
| Squawk | 1200 | Four octal digits. Special codes include 7500, 7600 and 7700. |
| Emitter category | Light | Broadcast category, not make or model. |

### More broadcast fields

Expand the detail groups for available barometric/GNSS measurements, indicated/true airspeed, headings, selected altitude/heading, emergency state, integrity and capability fields. Data source and ages help distinguish fresh measurements from old observations. For local receiver aircraft, choose Copy in the details header to copy a compact telemetry summary without coordinates or API fields.

Recent altitude and speed charts use received session history and show gaps. Hover over a sample to inspect its UTC time and measured value, or focus the chart and use the Left and Right Arrow keys to step between samples.

Radio transmissions do not supply an airline database, registration, model, aircraft age, photo, route, scheduled times or confirmed departure/destination. Plane Finder may separately return registration, type, flight number or route for an aircraft matched to your upload. When you select an aircraft with a fresh returned registration, its public-photo search goes to Wikimedia Commons; neither radio messages nor the Plane Finder feeder reply supplies the image. Results appear inline and are not saved to a local image archive. None of this extra information is inferred.

<a id="filters"></a>
## Create and save aircraft filters

Display filters affect the map, radar, table and current-aircraft CSV. Reception, uploading, statistics and alert evaluation still use all received traffic.

### Build a filter

1. Open Airspace → Filters (or press Ctrl+Shift+F). Set only the conditions you need; blank numeric values mean any.
2. For the dummy example, set Callsigns to DEMO* and Maximum altitude to 10000 feet. In Practice, only DEMO101 matches.
3. Optionally name the preset, such as Low demo aircraft, and Apply. Select saved presets from the Airspace list.
4. Use Clear filters to show all aircraft. The Filters dialog can remove a named preset.

### Matching rules

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Callsigns | DEMO*, SAMPLE3 | Case-insensitive exact values or a final * prefix wildcard; comma-separated alternatives. |
| ICAO24 addresses | A00001, A00002 | Exact six hexadecimal digits. No partial ICAO wildcard. |
| Squawks | 1200, 7700 | Exactly four octal digits each. |
| Altitude / ground speed | 0–10000 ft / any kt | Optional minimum and maximum, inclusive. Missing/expired values do not match. |
| Antenna distance | 50 NM | Requires receiver coordinates and a fresh aircraft position. |
| Category / source / flight state | Light / ADS-B / Local receiver only / Flightradar24 API / airborne | Category uses received text; Airspace filters can isolate Local receiver only, Flightradar24 API, or specific receiver sources, while alert rules evaluate local receiver sources only. |
| Position / emergency | Fresh position; emergency only | Emergency matches special squawks or decoded emergency states. |

### Why nothing matches

All different fields must match together (AND). Values inside each code list are alternatives (OR). A narrow combination, unknown measurement or stale position can exclude every aircraft. Clear one condition at a time. Up to 20 presets can be saved.

<a id="alerts"></a>
## Watch an aircraft or an emergency code

Alerts run while the app and receiver are running. The master switch, individual rule and channel settings all matter.

### Create your first rule

1. Open Settings → Aircraft alerts → Add rule, or select an aircraft in Airspace and choose Alert for selected aircraft.
2. Name the rule. Enter an exact ICAO24 address for one aircraft, or use callsign and other filter fields for a group.
3. Choose In-app history, Sound and/or Desktop for local delivery. Email and Webhook also require configured destinations in Storage & alerts.
4. Set Minimum repeat interval (30–86400 seconds), save the enabled rule, then enable the Alerts master switch.
5. Use the emergency preset to watch decoded emergency states and squawks 7500, 7600 or 7700. Review the event history and delivery status.

### When rules fire

A rule fires on first match or re-entry after a non-match/reception gap, subject to its cooldown. A continuously matching aircraft does not alert on every message. Retained cooldowns survive restarts. A global limit of 20 events per minute and bounded delivery queues reduce bursts; suppressed/dropped counts are shown.

Up to 50 rules can be saved. Playback requires an explicit per-rule opt-in and is labelled. Quiet hours keep events in history but silence delivery. Notifications are for hobby monitoring, not aviation safety or emergency response.

<a id="local-alerts"></a>
## Sound and desktop notifications

Local alerts use the system chime and the operating system's native tray notification facility. In-app history remains available when the desktop suppresses a notification.

### Try a local notification

1. Open Settings → Display, storage and delivery and choose the local sound/desktop test.
2. Check speaker volume, system sounds and your operating system's notification settings if the chime or message does not appear.
3. For real events, enable the master alert switch and choose Sound or Desktop on the matching rule.
4. Click a delivered desktop notification to open Alerts and inspect the retained event.

### Interpret the result

The local test requests a chime and notification; it does not send email or webhooks. A successful request does not certify that Windows displayed a toast or that you heard the sound. Quiet/focus modes and Linux desktop tray support can change the result.

<a id="email"></a>
## Send an email alert

Email uses your own SMTP provider and verified TLS. The app adds no subscription, but your provider may impose limits or charges. The registration email is not automatically an alert recipient.

### Configure delivery

1. Open Settings → Display, storage and delivery. Enter the SMTP server, port, username, sender, recipient and provider-issued password or app password.
2. Choose STARTTLS (commonly port 587) or implicit TLS (commonly port 465) to match the provider. OAuth-only providers need a compatible relay.
3. Enable email delivery and save. Choose Email on the relevant alert rule and enable alerts.
4. The external test button sends a clearly labelled synthetic message to saved enabled destinations. Only use it once you intend to contact those destinations.
5. Review the delivery result and recipient inbox. Service acceptance is not proof that the message was read or delivered to the inbox.

### Dummy form example

| Setting | Example / value | Meaning |
| --- | --- | --- |
| SMTP host / port | smtp.example.invalid / 587 | Reserved, deliberately non-deliverable example; replace with your provider. |
| Username / sender | receiver@example.invalid | Dummy account, not a usable credential. |
| Recipient | observer@example.invalid | Dummy address. Choose your real recipient locally. |
| Password | Leave empty in practice | Never post credentials in an issue or screenshot. |

### Secret handling

Windows secrets are encrypted for the Windows user with DPAPI; Linux uses owner-only files. Leaving a secret field blank preserves the stored secret. SMTP details are separate from the Flightradar24 sharing key. Delivery failures are recorded without automatic retries that could duplicate messages.

<a id="phone"></a>
## Phone, ntfy, Discord and webhooks

HTTPS delivery can use an ntfy topic, a Discord webhook, or a generic JSON endpoint. Some providers offer free tiers or self-hosting; mobile delivery and quotas depend on the provider and phone.

### Set up a destination

1. Create or choose a destination using that service's own instructions. Subscribe on your phone when using ntfy.
2. In Storage & alerts, choose the webhook type, enter the HTTPS URL and optional bearer token, enable delivery and save.
3. Choose Webhook / phone on the matching rule. Use the external test only when you want to send a synthetic event to saved destinations.
4. Check provider acceptance and the phone/channel itself. A phone can suppress background notifications even when the server accepts the event.

### Payload and privacy

Generic JSON contains title, message, icao and time. The message includes available aircraft observations. The practice URL https://example.invalid/aircraft-alerts is deliberately unusable.

Anyone who knows a public ntfy topic may be able to read its messages. Use an authenticated/private destination for sensitive information. Treat webhook URLs as secrets. TLS certificate verification remains enabled; redirects are not followed by the delivery client.

No destination is enabled by default. There are no automatic retries. Stopping cancels queued delivery and waits for any in-flight request.

<a id="quiet"></a>
## Quiet hours, cooldowns and delivery status

Use quiet hours to retain events without disturbing you, and cooldowns to reduce repeat notifications.

### Control alert volume

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Quiet start / end | 22:00 / 07:00 | Local 24-hour time. Set both or leave both blank; overnight windows are supported. |
| Rule repeat interval | 900 seconds | Minimum time between alerts for that rule/aircraft; matching continuously does not create a timed reminder. |
| Master switch | Alerts enabled | Turning it off stops rule alert generation. |
| Rate limit | 20 events per minute | Shared across rules. Check suppressed and delivery-drop counters. |

### Read status correctly

Saved means the event is retained locally. Service acceptance means the remote service accepted the request, not that someone read it. Failure means the delivery attempt did not succeed. Quiet events are retained without channel delivery.

The app, receiver and relevant channels must remain running/enabled. If delivery stops, check quiet hours, rule criteria, cooldown, master switch and saved destination before changing reception settings.

<a id="alert-content"></a>
## What an alert contains

An alert identifies the rule and aircraft, records the event time, and includes only available received measurements. Practice previews are explicitly labelled synthetic.

### Available fields

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Identity | DEMO101 · A00001 | Received callsign and ICAO24. |
| Rule and time | Demo low aircraft; local time with UTC offset | Ties the event to your watch rule. |
| Motion | Altitude, speed, track, vertical rate | Measurements are included when available. |
| Position and status | Latitude/longitude, squawk, emergency state | Missing fields are omitted rather than guessed. |
| Provenance | Source, field ages, playback label | Shows how recent the underlying information is. |

### Information that is absent

No confirmed route, passenger details, registration, aircraft model or airline database is attached. Coordinates are observations, not a guarantee of the aircraft's current location. Alert history is subject to the configured retention/size budget.

<a id="statistics"></a>
## Understand the Statistics screen

Statistics are collected directly from decoded observations, independently of diagnostic log text. New history starts when recording is enabled; old logs are not converted into a flight archive.

### Explore the data

1. Open Statistics. Choose Live or Playback and a retained time period, then refresh.
2. Inspect traffic/message and unique-aircraft charts, range by bearing, source totals and headline measurements.
3. Use encounter, airport and alert views to inspect the retained records. Export the selected table to CSV when needed.

### What the numbers mean

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Unique aircraft | Distinct ICAO24 addresses | Not a count of verified registrations or scheduled flights. |
| Encounter | Reception separated by a 20-minute gap | A local reception encounter, not a confirmed flight. |
| Callsign last seen / Days ago | Latest reception of that callsign and local calendar days since (0 means today) | A callsign can move between aircraft. Dates marked ≈ are approximate: older versions kept the associated encounter end, not the time of the callsign message. |
| Aircraft times seen | Distinct retained encounters for this ICAO24 address across all callsigns | Uses all retained history for the selected source, including encounters outside the displayed period. Live reception and playback are counted separately. |
| Accepted / rejected frames | Input processing counters | Not all frames contain a position or every aircraft field. |
| Vendor aircraft reports sent | Feeder monitor reports | Different from received RF messages or unique aircraft. |
| Range sectors | Maximum received range by bearing | Requires positions and antenna coordinates; not a guaranteed coverage boundary. |
| Maximum altitude/speed; closest distance | Observed retained measurements | Not predictions or complete flight records. |

### Time and limits

Periods use minute-rounded boundaries. Empty minutes can include receiver downtime. Encounter tables show the latest 500 rows and alert tables 200; headline totals cover the retained selected period. Filters do not reduce collected history. Live and playback remain separate.

<a id="airports"></a>
## Airports and proximity counts

The offline reference contains 5,282 large and medium airports worldwide from OurAirports. Search by code, name or city, or add another facility manually.

### Add an airport

1. Use Add airport in Statistics or Storage & alerts.
2. Search for a code such as KJFK. Select the reference result to prefill its name and coordinates, or enter your own facility's details.
3. Set a proximity radius and save. Up to 100 airports can be configured.
4. As new observations arrive, the airport view counts encounters inside that radius. Earlier history is not reclassified when an airport is added.

### Interpret proximity carefully

An aircraft passing near an airport is not necessarily arriving or departing. These counts do not establish route, origin, destination or airport movements. OurAirports data is a public-domain reference, not a certified navigation database.

The practice station is an arbitrary Atlantic point and is unrelated to airport examples or any user's home location.

<a id="storage"></a>
## Limit history and log file growth

Settings → Display, storage and delivery controls structured history and rotating diagnostic logs. Oldest managed data is removed when age or size limits are reached.

### Storage settings

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Collect structured history | On by default | Disable new recording without treating logs as an alternative archive. |
| Keep history for | 30 days; range 1–3650 | Age retention for stored observations and events. |
| History database + journal budget | 256 MiB; range 8–4096 | Shared budget includes space reserved for safe SQLite rollback writes. |
| Sample each aircraft | 15 seconds; range 5–300 | At most one sampled snapshot per aircraft per interval; per-minute message counts remain separate. |
| Total diagnostic log budget | 20 MiB; range 1–1024 | Bounded rotating files, independent of history. |
| Keep rotated logs for | 3 days; range 1–365 | Rotated-log age limit. |
| Map cache | 64 MiB fixed | Separate budget for requested background tiles. |

### What budgets exclude

CSV exports, diagnostic ZIPs, manual backups, input recordings, installation packages and build outputs are outside managed budgets. Manage those files yourself. MiB means 1,048,576 bytes.

A full/unavailable disk leaves reception running and reports history loss. Queue overload and dropped reports are counted. Smaller budgets retain less history; sampling less frequently reduces snapshot volume. Back up important data before reducing limits because pruning removes old records.

<a id="export"></a>
## Export aircraft and statistics

CSV exports create a file you choose; nothing is uploaded automatically. Formula-like text is escaped for safer spreadsheet opening.

### Export options

1. Use File → Export aircraft CSV for the currently visible, filtered aircraft. It contains available identity, position, altitude, speed, track, vertical rate, squawk and age.
2. In Statistics, select the desired table and use its CSV export. Check the selected Live/Playback mode and period first.
3. Open the result in your spreadsheet program. Preserve units and the distinction between observations, encounters and confirmed flights.

### Before sharing

Exports can disclose aircraft positions and timestamps. Review the file before posting. Exports are not automatically aged or size-limited by the app. Table exports follow the displayed record limits; they are not an unlimited raw database dump.

<a id="contributor-feeders"></a>
## Share one receiver with FlightAware, Flightradar24 and OpenSky Network

FlightAware PiAware and the OpenSky feeder can connect to the same live Beast output. Flightradar24 uses its own optional feeder and sharing key. The two external clients can run together on a supported Linux host.

### Set up the receiver computer

1. Stop reception and select a live USB, Beast or receiver-timestamped AVR input. For a TCP or serial input, use messages from your own single receiver.
2. Open Settings → Data streams and operation. Enable Share live Beast data with a feeder. Choose Local network for clients on another computer you trust, or This PC only for clients that can connect to loopback. Save the settings. The dedicated port defaults to 31005.
3. Open Flightradar24 to enter your sharing key or register with the official feeder, then enable uploads. Flightradar24 asks T-feed operators contributing to other networks to turn off both FR24 MLAT settings. Save and start reception.

### Connect the feeder clients

1. FlightAware PiAware: select receiver-type other, enter the receiver PC's reachable address as receiver-host and the configured port as receiver-port. Restart PiAware. Claim the station with FlightAware if needed.
2. OpenSky Network: install opensky-feeder on a supported Debian or Ubuntu host. Set the Dump1090 feeder host to the receiver PC's address and its port to the app's configured port. To change an existing setup, run sudo dpkg-reconfigure opensky-feeder. Supply the station details for your receiver.
3. Check for recent data in each provider account. The number of TCP connections in the app shows how many local connections are open. A single feeder may open several.

### When a feeder is waiting

Verify the receiver has live messages and the companion client can reach the address and port. A client on a separate host needs the receiver PC's LAN address. Use 127.0.0.1 only when the client and the app share the same network environment.

For recorded I/Q and SBS inputs, the dedicated output pauses. AVR sources need to supply messages beginning with @ and the receiver timestamp. Plain AVR messages beginning with * have no timing and are skipped. The ordinary data outputs have their own settings.

<a id="sharing"></a>
## Register and upload to Flightradar24

Optional sharing uses the unchanged official feeder. Local reception works without a sharing key. A receiver key is different from an API credential.

### Configure sharing

1. Stop reception. Open Settings → Data sharing → Aviation → Flightradar24.
2. Enter your existing 16-character sharing key in its protected field, or start the official registration wizard.
3. For registration, enter your own email and accurate antenna coordinates/altitude at the prompts. Select Beast TCP when asked; the application manages the local source address.
4. Enable Upload live reception to Flightradar24, save and start receiver.
5. Inspect vendor connection status and aircraft-sent reports. Check your Flightradar24 data-sharing account for online/recent data to corroborate acceptance.

### Pi24 settings on Windows

Settings → Data sharing → Aviation → Flightradar24 lets you edit the Pi24 configuration, including decoder path and arguments, RAW, BaseStation, MPX, logging and window mode. Export saved Pi24 profile writes a separate INI without reading or exporting your sharing key. Do not overwrite the active feeder configuration.

The [FR24 Pi24 example](https://support.fr24.com/support/solutions/articles/3000115469-how-should-my-configuration-file-look-like-when-using-pi24-image-) is for a receiver sharing only with FR24. FR24 says to set both MLAT options to **no** if you also share with other sites. The template does not export antenna coordinates; verify those on the target station during registration. Port 30003 is an optional BaseStation output, not an MLAT switch.

To reuse profile values with a Windows USB receiver, choose Apply supported Pi24 settings to Windows receiver. Review and save the gain on Receiver, and the RAW/SBS output switches and diagnostic logging on Data & settings. This does not change the device, enable LAN access or restart reception. Windows logging uses the app's storage limits rather than Pi24's retention periods.

The Windows receiver opens the selected physical RTL-SDR. Its uploader receives a local Beast or AVR stream; it cannot open the USB stick itself in this build. Editing a Pi24 profile does not change that connection. Use the Windows receiver controls for its own gain, outputs and diagnostic logging. The sharing controls request MLAT, but the vendor monitor indicates whether the service permits it.

### Understand the boundary

A running process or connected status alone is not proof of accepted aircraft uploads. Use a sharing key on only one receiver at a time. Recorded playback cannot upload, and decoded SBS input cannot recreate the raw data needed for sharing.

On Windows the vendor's Linux x86-64 executable runs through the bundled Blink/Cygwin user-mode runtime; no Linux OS or VM is required. Linux runs its feeder natively. The feeder is proprietary and separately licensed; it is not part of this project's open-source licence.

The public source repository excludes vendor binaries. A full Windows package and feeder runtime must be obtained/prepared separately under their applicable terms.

<a id="mlat"></a>
## MLAT status and verification

Multilateration needs accurately timed observations from multiple receivers and permission from the receiving service. Enabling the option does not establish active MLAT.

### Check Flightradar24

1. Use a supported source with valid sample timestamps, accurate antenna coordinates and altitude, and stable reception.
2. Enable Request MLAT with timestamped input in Flightradar24 sharing settings. Allow MLAT without a GPS receiver only as appropriate for your station.
3. Inspect the vendor monitor and account-side status separately from ordinary ADS-B upload.
4. When sharing this T-feed with Plane Finder or another network, Flightradar24 asks you to switch off both Request MLAT and Allow MLAT without a GPS receiver. When using an FR24-only station, a valid timing flag and a NOT-PERMITTED decision can appear together. Flightradar24 support can check eligibility using your radar ID and the monitor result.
5. If the monitor reports NOT-PERMITTED or mlat-disabled, record the exact result together with the input type and time. Flightradar24 decides whether the station participates.

### Check Plane Finder

Open Settings → Data sharing → Aviation → Plane Finder. Its sharing status describes ordinary ADS-B uploads. The separate MLAT status describes this station's ability to contribute timed radio observations.

The built-in sender submits decoded aircraft observations. Plane Finder describes MLAT contribution using qualified GPS-timed receivers such as its Radar and Radarcape. The second FLARM tuner supplies local aircraft positions and does not add a timing reference to the 1090 MHz receiver.

### Known limits

Plain AVR without timestamps and decoded SBS cannot supply MLAT timing. The project's live upload path has been tested, but active vendor MLAT has not been verified. A username or display-name change does not itself enable MLAT. Service permission and surrounding receiver coverage cannot be manufactured by local settings.

<a id="outputs"></a>
## RAW, SBS and Beast data outputs

Data settings can expose received streams to other software. They are separate from Flightradar24 uploading and from the native desktop interface.

### Output reference

| Setting | Example / value | Meaning |
| --- | --- | --- |
| RAW / AVR | Port 30002 | Raw messages where the input supports them. |
| BaseStation / SBS | Port 30003 | Decoded text reports. |
| Beast | Port 30005 | Binary stream with receiver timestamps when available. |
| This PC only | 127.0.0.1 | Default binding; other computers cannot connect. |
| Local network · all interfaces | 0.0.0.0 | Binds all interfaces; streams have no application authentication. |

### Configure deliberately

Stop receiver before saving. Enabled output ports must be distinct and between 1024 and 65535. Avoid a port already used by your input server or another application.

Only expose streams to a network you intend to share with. Setup does not create firewall rules. SBS input supports SBS forwarding only; it cannot reconstruct raw messages. Normal desktop use opens no browser and no HTTP control API.

<a id="operation"></a>
## Startup, stale aircraft and reconnects

Data settings controls automatic reception, inactive inputs and how long aircraft remain in the current display.

### Operation reference

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Start receiver when this app opens | Off by default | Starts reception after opening; it does not install a Windows startup task. |
| Remove stale aircraft after | 60 seconds; 10–3600 | Current-display lifetime after last reception, separate from stored history. |
| Reconnect after no frames | 600 seconds; 0–86400 | 0 disables the inactivity timeout. |
| Diagnostic file logging | On by default | Off stops file logging; structured statistics have their own switch. |

### Shutdown and duplicate launches

Close the main window or choose File → Exit to stop receiver/feeder components cleanly. If shutdown reports a failure, read the message and retry after resolving the cause. Closing is not a minimise-to-tray action.

A second launch using the same profile activates the existing application. Different test profiles can run separately; never have two processes compete for the same USB receiver or sharing key.

<a id="import"></a>
## Import and export INI settings

The settings importer previews recognised receiver options from an INI file. It does not execute imported Linux commands.

### Use an INI safely

1. Stop reception and open the INI import/export controls in Data settings.
2. Select an INI and inspect its preview, including warnings for unsupported settings.
3. Apply the recognised values only after reviewing them, then check input, antenna, outputs and sharing settings before starting.
4. Use INI export for a key-free settings file. Store and share it deliberately; settings may still reveal station location or network details.

### Scope

Recognised options are mapped into typed settings. Other original values may be preserved but remain unapplied. Arbitrary Linux procargs, Pi Wi-Fi, OS updates/shutdown and unsupported UAT/Kinetic modes are not recreated. Sharing keys belong in protected storage, not in public fixtures or issue reports.

<a id="playback"></a>
## Recorded playback and dummy practice

Recorded I/Q playback decodes a real file locally. Support practice uses built-in fictional observations and requires neither a recording nor a radio.

### Recorded I/Q

1. Stop reception. Choose Recorded I/Q file in Receiver and browse to an unsigned 8-bit interleaved .uc8 recording.
2. Match its sample rate, save and start. Inspect the decoded aircraft.
3. Choose Playback in Statistics. Live and playback history remain separate.

### Keep examples identifiable

Playback cannot be uploaded as live data. Alerts for playback require per-rule opt-in and include a playback label. A successful recording test verifies decoding, not antenna reception, live upload or MLAT.

The Support practice workspace is even more isolated: it holds examples in memory, does not save settings/history, send notifications, access USB or connect to destinations. Use it to learn filter matching, validation and alert content.

<a id="practice"></a>
## Practice with prefilled dummy data

Choose Support → Practice with dummy data for an editable sandbox. All values are examples and no practice change reaches your receiver profile.

### Try the examples

1. On Receiver, inspect the prefilled USB index, sample coordinates and altitude. Change a field and choose Check example to see validation feedback.
2. On Filters, start with DEMO* and maximum altitude 10000 ft. Preview matches: DEMO101 at 6500 ft matches; DEMO202 at 18000 ft does not. SAMPLE3 has no altitude.
3. Clear the filter values or change maximum altitude to 20000 and preview again. Matching uses the same evaluator as the live app.
4. On Alert, edit the sample rule and preview the synthetic notification text. No sound, desktop notification, email or webhook is sent.
5. On Storage, change retention, budget and sample interval, then validate the example. Reset examples restores the dummy values.

### Dummy identities

DEMO101, DEMO202, SAMPLE3 and A00001–A00003 are fictional examples in this workspace, not asserted real flights. The station 0°, −30° is an arbitrary Atlantic point. example.invalid email/URL values cannot deliver messages. Never use these examples as real antenna or feeder registration details.

<a id="reception"></a>
## No aircraft, sparse reception or blank map

Work from the source outward: USB visibility, decoder status, messages, positions, then map tiles. These are separate checks.

### Recovery checklist

1. If USB scan is empty, reconnect the receiver, use a reliable port and close other SDR applications. Check driver setup for a supported device.
2. If the receiver cannot start, read Logs & diagnostics. Check decoder index, source address, port conflicts, driver access and recording path.
3. If messages arrive but coverage is sparse, improve the 1090 MHz antenna and placement. An unsuitable indoor antenna can receive very little.
4. If the table has aircraft but the map is empty, clear filters and inspect position age. Some messages carry no coordinates.
5. If aircraft/radar work but the basemap is blank, check internet availability and tile-service errors. Offline range rings remains usable.
6. If history is missing, check recording enabled, Live/Playback selection, retention, size budget and history error/drop counters.

### Do not mistake status for evidence

Connected hardware does not prove RF reception; RF messages do not prove a position; feeder connected does not prove uploaded aircraft; upload does not prove MLAT. Compare the relevant stage and report the exact observed error.

<a id="logs"></a>
## Logs, diagnostics and requesting support

Logs & diagnostics shows receiver/controller messages and can export a redacted diagnostic ZIP. Nothing is submitted automatically.

### Prepare a useful report

1. Note what you were trying to do, the exact visible error and steps that reproduce it.
2. Choose Support → Copy support report template. It prefills app version, operating-system family and architecture without your hostname, profile paths, location or credentials.
3. Paste the template into your editor and complete the description. Review any screenshot or attachment for private data.
4. Filter session logs by source (App, Decoder, Feeder, fr24feed) or keyword, or use Copy visible logs to copy redacted entries while troubleshooting. If needed, export diagnostics from Logs & diagnostics and inspect the ZIP before sharing. The support menu can copy the GitHub Issues address for you to visit separately.

### What diagnostics excludes

The built-in ZIP excludes sharing keys, antenna coordinates, raw logs, feeder monitor contents and registration answers. Do not zip your whole application profile: it can contain credentials, locations and a temporary feeder configuration.

There is no automatic crash upload or issue submission. A report is not created by copying the template. Public GitHub issues are visible to everyone; never attach account passwords, sharing keys, webhook secrets or private station details.

<a id="backup"></a>
## Profiles, backups and upgrades

The app keeps each user's settings and history outside the installation directory. An ordinary upgrade preserves that profile.

### Where your data lives

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Windows | %LOCALAPPDATA%\OmniRadar (upgrades retain FlightRadarWindows) | Established profile name retained across the app rename. |
| Linux | User data directory for OmniRadar (upgrades retain FlightRadarWindows) | Follows platform data-directory selection. |
| settings.json / features.json | Receiver / filters, alerts and storage preferences | May contain private location or delivery account details. |
| airspace.sqlite3 | Structured reception history | Close the app before making a manual backup. |
| Protected secrets | Sharing key and alert credentials | Windows DPAPI is bound to its Windows user; copying files does not make them portable. |

### Upgrade and recovery

Close the app cleanly before replacing installation files or backing up its profile. Keep the complete executable/runtime/_internal folder together for portable installs. Do not overwrite settings with sample files.

A crash can leave a plaintext feeder configuration needed by the vendor process; normal stop deletes it and the next launch clears stale configuration. Keep profiles private. Manual backups and exports are outside the app's storage limits.

<a id="privacy"></a>
## Privacy, credentials and network access

Normal desktop operation uses native widgets and no browser or HTTP control server. Network access depends on the features you enable.

### Connections and data

| Setting | Example / value | Meaning |
| --- | --- | --- |
| Map tiles | Requested map area and network address | OpenStreetMap tile requests; aircraft payloads and keys are not sent to the tile service. |
| Feeder / registration | Your explicitly configured vendor integration | Official Flightradar24 service and its own terms. |
| Email / HTTPS alerts | Aircraft observations and configured delivery identity | Only enabled destinations; no default recipient. |
| Network inputs/outputs | Configured aircraft data streams | LAN outputs have no built-in authentication. |
| Support / practice | Offline content and in-memory examples | No automatic reporting or external delivery. |

### Protect your credentials

Do not publish the profile, real logs, registration answers, sharing key or webhook URL. Windows uses DPAPI for secrets; Linux uses restricted file permissions. Do not disable TLS verification to solve a connection problem.

A headless loopback HTTP API exists for explicit development tests. It is not part of normal desktop operation and its session URL/token should never be posted.

<a id="glossary"></a>
## Glossary and units

Common terms used throughout the receiver, map, filters and statistics.

### Quick reference

| Setting | Example / value | Meaning |
| --- | --- | --- |
| ADS-B | Automatic Dependent Surveillance–Broadcast | Aircraft broadcast position and other measurements when equipped. |
| Mode S / Comm-B | Transponder message families | May contain identity and measurements without a position. |
| ICAO24 | 24-bit aircraft address | Six hexadecimal characters; distinct from callsign and registration. |
| MLAT | Multilateration | Position derived by a service from accurately timed observations at several stations. |
| AMSL | Above mean sea level | Altitude reference used for the antenna. |
| ft / kt / NM | Feet / knots / nautical miles | 1 NM = 1.852 km; 1 kt = 1 NM per hour; 1 metre ≈ 3.28084 ft. |
| MiB | Mebibyte | 1,048,576 bytes; used by storage budgets. |
| UTC offset | Local time's difference from UTC | Shown with event timestamps to reduce timezone ambiguity. |
| Encounter | Locally observed reception period | Not a confirmed scheduled flight or airport movement. |

<a id="about"></a>
## About, licence and project

OmniRadar is an independent open-source desktop project by Kieran O'Rourke. See Support → About for the running software version.

### Open source

Project-authored controller, UI and documentation are licensed under GNU GPL v3 or later. Copyright © 2026 Kieran O'Rourke. The licence text is included with the source and app. There is no warranty to the extent permitted by the licence.

Dependencies retain their own licences. The official Flightradar24 feeder is proprietary and excluded from the project's GPL grant and public source snapshot. OurAirports data is public domain; map data is © OpenStreetMap contributors. Third-party notices describe these boundaries.

### Project and status

Source and issue tracker: https://github.com/ufo8mycow14/FlightRadar24---Contributor-Windows-Linux-App . Support can copy these addresses; it never launches a browser automatically.

This project is not affiliated with or endorsed by Flightradar24 AB. Windows x64 is the tested target; Linux execution remains unverified and macOS is deferred. Active MLAT and real external notification delivery remain separately verifiable features, not guaranteed outcomes.

<a id="updates"></a>
## Software updates from GitHub

Check for a new Windows release, install it manually or opt into automatic installation.

### Choose how to update

1. Open Support → Software updates, or click Updates in the bottom bar. Check now looks for the latest published stable release in the project’s GitHub repository. A raw source commit without a published installer is not an application update.
2. Automatic checking is on by default in the packaged Windows application. Checks run every 12 hours while the program is open, with an overdue check shortly after startup. No service or scheduled task runs when the program is closed. You can disable these checks.
3. Automatic installation is off by default. Select Automatically download and install updates and Save preferences to enable it. Otherwise choose Download update, then Install and restart. Choose Release notes… to open the GitHub release page before installing.
4. Automatic mode provides a 60-second countdown in the bottom status bar. Open Updates and choose Postpone this version to keep using it until you install manually. Settings edits and active dialogs defer an automatic restart. Save pending changes before installing.

### What installation does

The installer is downloaded over HTTPS from the project’s GitHub release and its size and SHA-256 digest are verified before execution. Older versions, prereleases, missing installers, untrusted URLs and mismatched hashes are rejected. No GitHub account is needed. This validates downloaded bytes against GitHub, not a signed publisher identity.

The app closes the receiver cleanly, waits for the process to exit, runs the installer and reopens the same profile. Reception resumes if it was running beforehand. Saved settings, sharing keys, optional vendor components and history are retained. Application updates skip USB driver provisioning and vendor downloads. Windows elevation prompts can still require your response.

If download or preparation fails, the current app keeps running. If installation fails after shutdown, the helper records the failure and attempts to reopen the existing executable; the update page reports that the previous attempt failed. Review updates/install.log in the profile directory for setup details. Failed installation attempts and postponed versions are not retried automatically until a newer version appears; manual retry remains available. Download failures may retry at the next scheduled check.

Checks and downloads contact GitHub, which sees your connection IP address. The app sends no receiver settings, sharing keys, aircraft data or history. Source and Linux builds do not automatically check or run a Windows installer.

<a id="api-data"></a>
## Incoming API Data

Choose the providers that can supply regional aircraft positions and named flight results to the API Data panel.

### Choose a provider and request data

1. Open Settings → API Data in Windows or in the browser. Allow the providers and request types you want. Each provider starts off. For regional positions, enter the north, south, west and east edges of the area. In Windows you can copy the current map view.
2. Set each provider’s daily and monthly request limits, then save. Request regional positions or enter a flight callsign such as QFA12 for a named lookup. Each result shows its provider. Plane Finder returns matching live aircraft. FlightAware can also return recent or scheduled flights for the same ident.
3. Balanced routing rotates eligible providers and can fall back after a failure. Choose a specific provider for a manual request to prevent fallback. A minimum gap applies to all calls to that provider. Zero adds no delay; provider cooldowns and local caps always apply.
4. Enable automatic positions and choose an interval to refresh the area while the app runs. Named lookups are manual. Recorded I/Q playback and the practice screen make no incoming API requests. Aircraft results stay in memory in API Data. The receiver, its statistics and its sharing outputs use their own observations.

### Accounts and allowances

OpenSky supports anonymous regional positions. For the allowance attached to your account, create an OAuth client at https://opensky-network.org/account and enter its client ID and client secret. The area determines how many credits each request costs. OpenSky documents the current allowances at https://openskynetwork.github.io/opensky-api/rest.html.

Plane Finder requires an active API subscription and a key from its API dashboard. The standard live aircraft endpoint costs 10 credits for a non-empty page and one credit for an empty result. Account setup and credit rules are at https://api.planefinder.net/docs/getting-started and https://api.planefinder.net/docs/credits.

FlightAware requires an AeroAPI key. Before each data lookup, the app makes a free account-usage request for the current UTC month. It checks the reported cost, allows for recent requests from this profile, and stays within a US$5 estimated monthly spend. It uses this conservative threshold even for accounts with a larger allowance. If the check fails or the next page would exceed the threshold, another enabled provider can take the request.

FlightAware updates reported usage every ten minutes. Other apps using the account, price changes and your plan can affect the final bill. The app estimates one page at US$0.05 for a regional search or US$0.005 for a named lookup. The local request counters count data attempts, including attempts stopped by the spending check. Check current prices and your account at https://www.flightaware.com/commercial/aeroapi/. Windows protects saved credentials for the signed-in user.

### How requests are shared

For each request type, the app takes turns among providers you enabled for that data. A local cap, provider quota response, rejected key or temporary failure moves the request to the next eligible provider. A successful empty result completes the request. Paid APIs fetch at most one page per attempt.

The daily and monthly counters measure data request attempts from this app profile, including failed attempts. They reset on UTC calendar boundaries and survive restarts. A provider may count credits or fees differently and other apps may use the same account. Check the provider dashboard for your account balance and billing period.

<a id="fr24-api"></a>
## Flightradar24 API data

Connect an API subscription to the live map, or run bounded lookups against documented API endpoints.

### Set up the live aircraft overlay

1. Open Settings → Flightradar24 API settings or Settings → Data sharing → Aviation → Flightradar24. Enter the API token from your separate Flightradar24 API subscription, choose light or full positions, set a geographic area (or choose Use current map view to copy the uncovered Airspace viewport), a maximum result count and a refresh interval, then save. The receiver sharing key is a different credential and does not unlock API access.
2. The overlay starts off. Live requests run only while enabled and the program is open, and pause during recorded I/Q playback or while the on-demand browser is open. The minimum refresh interval is 15 seconds; manual lookups share this interval, and provider cooldowns can require a longer wait. Choose an area, result cap and interval that fit the account. Smaller result sets and less frequent requests generally use fewer credits. Settings show refresh frequency and an indicative upper-bound credit estimate; the on-demand browser shows endpoint credit costs. Actual credit use depends on the data returned and your Flightradar24 plan and current pricing.
3. Windows protects the API token with DPAPI for the signed-in user. Linux stores it in a file restricted to the profile owner. The field stays blank for an existing saved token; replace or remove it using the API settings.
4. Data provided by Flightradar24. Access is subject to your subscription and Flightradar24 API terms. The API may reject requests when a subscription does not include that endpoint or the account has insufficient credits.

### Read the combined map

API aircraft are shown alongside aircraft from your selected local receiver or stream. When ICAO24 matches, there is one row. Existing local receiver positions stay on the map; when the local row has no position, its display may use an API position labelled Receiver · FR24 position, with the map marker labelled FR24. This display fallback does not change local receiver data. API fields remain available in aircraft details. Other returned aircraft appear as API-only entries with Flightradar24 attribution. Callsigns alone do not join records. The settings include an aircraft result cap and geographic bounds; they control live API requests.

API positions and additional fields describe the data returned by the selected endpoint and can have a different update time from local reception. The details panel shows their provider attribution. An API request error or expired response is reported in the API status; local receiver activity continues independently.

### Browse the documented API

1. Open Tools → Browse Flightradar24 API data. Choose a documented live or historic position, count, event, summary, track, airport, airline or usage endpoint, enter its supported query fields (choose Use map view on geographic endpoints to fill the current Airspace bounds) and review the displayed credit estimate before selecting Run query (Ctrl+Return). Use Find in response (Ctrl+F) and Next to search within large responses. Queries are on demand; browsing does not run a background refresh. A manual query shares the configured minimum request interval, and provider cooldowns may require a longer wait. Automatic map polling pauses while this browser is open and resumes after it closes.
2. A permission or account-credit error applies to that API endpoint or account. Follow the Flightradar24 API documentation and subscription information for endpoint access, prices, credit use and terms.
3. Data provided by Flightradar24. Responses are displayed in the open browser window and cleared when it closes. Live map API positions remain in memory and are cleared when the program closes.

### What the API does not change

API data is used only by the live display. It is not provided to USB or network receiver inputs, the official sharing feeder, receiver history or statistics, alert evaluation, CSV exports or RAW/SBS/Beast outputs. Local receiver aircraft alone contribute to the receiver metrics. The normal headless loopback control interface does not expose the API results.

The API token is stored separately from the Flightradar24 sharing key. Starting or enabling the API overlay does not start the sharing feeder or submit API records. Closing the app ends automatic API requests.

### Provider documentation

See the Flightradar24 OpenAPI specification at https://fr24api.flightradar24.com/documentation/Flightradar24-API.yaml, the credit overview at https://fr24api.flightradar24.com/docs/credit-overview, the endpoint overview at https://fr24api.flightradar24.com/docs/endpoints/overview, the storage rules at https://fr24api.flightradar24.com/docs/storage-rules/ and subscription information at https://fr24api.flightradar24.com/subscriptions-and-credits/. Endpoint availability, retention rules and credit costs can change.

<a id="waypoints"></a>
## Aviation waypoints on the map

Show or hide worldwide historical waypoints, preview fixes ahead of an aircraft, or import your own newer waypoint data.

### Show or hide waypoints

1. Click WPT on the map or View → Aviation waypoints. The on/off choice is saved and starts off. Save pending settings before using the quick toggle.
2. Zoom in to see small purple triangles and identifiers; labels thin out to limit overlap. Hover for coordinates, source and date. Aircraft retain hover and selection priority. Waypoints do not establish an aircraft’s intended route.

### Reference date and coverage

The bundle contains 119,716 worldwide historical fixes from cycle October 2013. When waypoints are enabled, hover over or select a moving aircraft for a yellow dotted guide to a plausible fix ahead. The guide follows the reported ground track and updates as the aircraft approaches a fix. It is not a filed route, current AIRAC data or navigation guidance.

The source is Robin A. Peel / FlightGear, GPL version 2 or later. Original notice, exact source URL/hash and geographic subset details are included in the bundled JSON; the GPL text is included alongside it.

### Import a newer file

1. Open Settings → Aviation waypoint data. Enter the source cycle/date if known and choose Import waypoint file. Import only data you are entitled to use. The date is user supplied, not verified.
2. Use UTF-8 CSV with ident,latitude,longitude columns and decimal degrees, or X-Plane/FlightGear fix.dat/.dat.gz (600/1100/1101/1200 formats). Files are limited to 12 MB after decompression and 150,000 records. Invalid coordinates/files leave the previous data intact.
3. The imported layer replaces the selected reference. Use historical reference and Use last import switch between them. Imported data stays in the local profile and is never uploaded; program updates retain it.

<a id="airframes-radio-sources"></a>
## Airframes sharing, aircraft lookup and radio sources

Configure Airframes station sharing, aircraft detail lookups and additional radio decoders without confusing local decoding with accepted feed routes.

### Open the settings

1. In the desktop app, select Settings → Airframes and radio sources…. The dialog has Airframes, Radio sources and Decoded reports tabs. In the browser, use Settings → Data sharing → Airframes for sharing and lookups. Choose Settings → USB & radio decoders to edit sources.
2. Sharing and aircraft lookup are separate options. New settings enable aircraft lookup by default; a saved lookup-off preference stays off. When lookup is enabled, selecting a live locally received aircraft requests Airframes data for its exact ICAO address. This happens on selection, not as a background sweep, and local reception continues to update while the request runs.
3. If a request fails, use Look up aircraft information / Retry in the selected aircraft details or select that aircraft again. Results for an aircraft encounter or callsign that changes while the request is running are discarded. A flight match requires the exact Airframes aircraft record, the locally received callsign and a recent timestamp. Available details can include flight number, airline when returned, origin/destination, and departure/arrival times labelled actual, estimated or scheduled. The application discards message bodies and remote positions; local decoded observations remain a separate view.
4. A read-only account key is optional and only available if Airframes grants API-key access to your account; this app does not issue keys. Some requests may work without a saved key, but endpoint access, account eligibility and quotas are controlled by Airframes. On Windows a saved key is protected with Windows credential protection; the web panel does not return it. The on-demand browser allowlist and bounds are documented in docs/AIRFRAMES-CATALOG.md. The optional ACARS decoder query sends the supplied label and text to Airframes.
5. When a matching registration is available, credited public photos are searched on Wikimedia Commons only for the selected aircraft. Those images are separate from Airframes data, show source credits, remain in memory and are not saved to disk.

### Share a supported feed

1. Choose a unique station ID for each shared profile and enable Airframes sharing globally and for that profile. Start the source and wait for its first live report; Airframes creates the station from that report. Open Claim this station at https://app.airframes.io/myip from the same public internet address the feeder uses. Check station credit in your Airframes account; a local sent count cannot confirm Airframes credited the data.
2. Documented Airframes destination routes supported by the app include ACARS JSON/UDP 5550; VDL2 JSON/UDP 5552 or JSON-lines/TCP 5553 for dumpvdl2 and JSON/UDP 5555 for vdlm2dec; HFDL JSON/TCP or UDP 5556; Inmarsat Aero L JSON/UDP 5571 and Aero C JSON/UDP 5561; aviation-only Iridium ACARS JSON-lines/TCP 5590; AIS JSON/HTTP 5599; received !AIVDM NMEA/UDP 5597 (own-vessel !AIVDO and GPS stay local); and Airframes-format radiosonde JSON/UDP 5573. Iridium is available in this app as an external aviation ACARS TCP input.
3. AIS HTTP posts may set a stationid. Raw AIS NMEA has no station field and Airframes derives station attribution from the public IP address. Use HTTP if you need a custom station ID.
4. Airframes does not ingest 1090 MHz ADS-B or 978 MHz UAT. Those modes can be decoded locally or used with eligible partner feeders, but they are not sent to Airframes. A locally decodable mode is not automatically an Airframes feed route.

### Read a standalone receiver or USB serial device

1. For a 1090 MHz receiver that serves Beast, AVR or SBS, open Settings → Receiver and antenna and choose the corresponding TCP input. Enter the receiver’s LAN address and documented output port. A dump1090 station commonly serves Beast on 30005, AVR on 30002 and decoded SBS on 30003. Check the output on your model. Leave its existing feeder running.
2. For a USB serial receiver, open Airframes → Radio sources, add a profile and select the decoded protocol and USB serial input. For a dAISy, choose AIS, the COM port assigned by Windows and 38400 baud. A serial port carries decoded sentences or JSON lines. An SDR that produces raw samples needs its own decoder.
3. For ACARS from an independent xng station, create an ACARS UDP listener on the receiver PC’s LAN address and an unused port such as 49010. Configure the station’s xng ACARS output with --udp RECEIVER_PC:49010, substituting the PC’s LAN address. Save and start the profile, then check its accepted count and Decoded reports.
4. Choose TCP client when the receiver listens for connections. Enter the receiver’s address. Choose TCP listener when the receiver opens an outgoing connection. Bind the listener to this PC’s LAN address and set that same address and port on the receiver. Use 127.0.0.1 for a decoder running on this PC. Each profile reads one decoded protocol. Enable sharing separately only for your own eligible live receiver output.

### Configure radio hardware

1. Local xng modes are ADS-B, UAT, ACARS, VDL Mode 2, HFDL, Inmarsat Aero, Aero-C, STD-C/EGC, AIS, COSPAS-SARSAT 406 MHz, maritime DSC, NAVTEX, weather radiosondes, ADS-L, VDES, DME, VOR, ILS, APRS/AX.25, end-of-train telemetry and radio time signals. Only ACARS, VDL2, HFDL, Aero/Aero-C, AIS and radiosonde have supported Airframes feed routes. Iridium is available in this app as an external aviation ACARS TCP input.
2. Up to eight additional radio-source profiles are supported. A physical RTL-SDR can belong to only one active source and cannot also be reserved for the primary ADS-B/FLARM receiver. The complete Windows package uses a unique serial when available and a stable USB port identity when the serial is blank or duplicated; this remains the same tuner if USB enumeration order changes. A stable identity does not prove the radio is receiving. Builds without the verified stable module use the selector behavior their UI reports; the web panel prevents a managed USB source from starting if it cannot identify the device safely.
3. The complete Windows app includes xng v0.35.1, verified SoapySDR/RTL-SDR sidecars and app-local Microsoft Visual C++ 2015–2022 x64 runtime 14.44.35211. RTL-SDR still needs a compatible WinUSB driver. The app configures the sidecar for the xng process. Source-only builds need compatible VC++ runtime 14.44.35208 or newer and may omit xng.
4. A decoder may tune several channel frequencies that fit within its configured sample bandwidth. A dedicated extra SDR is recommended for ACARS, VDL2 or HFDL if the main ADS-B RF filter blocks those bands.

### Account and data-use limits

Some Airframes requests may work without a saved key, while other requests may require account access. Availability and quotas depend on the provider and account. This app does not issue keys. Catalogue queries are on demand; check account usage when using account-specific access. Attribute Airframes and its feeder community when displaying API data, and follow Airframes' current API terms for redistribution, commercial use and retention.

Receiver sharing is a separate opt-in. It does not require an API key, create an account station by itself, or confirm station credit. Airframes creates a station after its first live report; claim it from the same public IP address the feeder uses.
