# OmniRadar receiver and provider connections

Receiving, contributing and requesting API data are three different actions. No website signup or account benefit is implied by selecting a provider. Ask the network to confirm the station, data rights and access plan. Keep private keys in the relevant settings panel, not in a script, URL, screenshot or environment template.

## Aviation

In the desktop app, open **Settings → Data sharing → Aviation** and select Flightradar24, Plane Finder, FlightAware, OpenSky Network or Airframes. The browser lists these under **Settings → Data sharing**. The FlightAware and OpenSky tabs edit the same contributor output; configure the separate clients against that one port. Incoming API requests have separate controls under **Settings → API Data**.

| Service | Send observations | Display data and limits |
| --- | --- | --- |
| Flightradar24 | Optional official feeder and station sharing key. The vendor-free installer does not contain the proprietary feeder. | Separate [FR24 API](https://fr24api.flightradar24.com/) token, area, refresh and result limits. Native catalogue requests are manual. Not a fallback for other providers. |
| Plane Finder | Opt-in sharing with the receiver code. Returned metadata is optional and can be absent. | Separate API key for regional positions and named flights. A receiver code is not an API key. [Receiver account](https://planefinder.net/account/receivers). |
| FlightAware / PiAware | Connect the separate [PiAware client](https://github.com/flightaware/piaware) to the timestamped Beast output. PiAware is the feeder, not a second data provider. | [AeroAPI](https://www.flightaware.com/commercial/aeroapi/) key for regional positions and named flights. Check plan and endpoint entitlement first. |
| OpenSky Network | Use a separately provisioned compatible feeder on the Beast output. | [OpenSky states](https://openskynetwork.github.io/opensky-api/rest.html): regional positions, anonymous where available or OAuth client ID and secret. No named-flight operation in this adapter. |

The dedicated contributor port defaults to TCP 31005. Keep it off unless required. Limit access to the intended client and trusted network. Do not expose it to the internet. Use timestamped live input, not an SBS position list, imported traffic or practice playback. Check each provider dashboard for accepted uploads. A connected client is not proof of acceptance, MLAT participation, plan eligibility or billing credit. See [receiver sharing](../README.md#share-one-receiver-with-three-networks).

In **API Data**, choose eligible operations, provider spacing and daily/monthly caps. Automatic updates request regional positions only. Balanced requests rotate eligible providers and can fall back. To use only one supplier for a manual request, select it explicitly. A local attempt counter is not a currency or credit meter; providers can bill different amounts per query or page.

## Marine

Open **Settings → Data sharing → Marine** for individual partner tabs. On Windows you can also jump to a partner by name. Use Left and Right on the tabs or, in the browser, Home and End. Drafts stay separate while you switch partners. **Save** applies only to the selected partner. **Discard edits** reloads all destinations. Changes to a shared serial source require stopping the sources and disabling any partner using it first.

For local reception choose **Air + sea** or **Sea**, then **Shipping → AIS sources**. Configure a serial AIS profile, usually 38,400 baud. A physical USB serial device and driver are required. Optional GGA/RMC fixes and own-vessel VDO stay local. Radio reception does not require a contributor account.

**Shipping → Sharing** provides named slots for partner-assigned public UDP destinations. Only enable one after the partner confirms that it accepts your station and this transport. These slots send received AIVDM sentences, including their payloads, unencrypted. They are not thirteen signed-in service integrations. They do not implement proprietary authentication, TLS uploads or automatic enrolment. Leave any unconfirmed destination off. A partner may disclose your position or coverage publicly.

Before changing the serial port, disabling the source or deleting it, stop the sources and disable every destination assigned to that source. Save, make the change, then check the new assignment before opting back in. This prevents a replacement receiver from silently inheriting an upload agreement.

| Partner | What to confirm before enabling |
| --- | --- |
| [AISHub](https://www.aishub.net/join-us) | Check station coverage and public location terms. Registration alone does not qualify for [API access](https://www.aishub.net/api). |
| [VesselFinder](https://stations.vesselfinder.com/become-partner) | Confirm the assigned feed. A Premium website account is not proof of API access. |
| MyShipTracking | Obtain current partner instructions, station assignment and endpoint. |
| MarineTraffic | Use a current station assignment. A contributor stream of your own data is not a network-wide REST key. Do not feed a return stream back to a provider. |
| [ShipXplorer](https://www.shipxplorer.com/addcoverage) | Confirm NMEA over UDP and the assigned endpoint in the coverage process. |
| [PocketMariner / Boat Beacon](https://pocketmariner.com/ais-ship-tracking/cover-your-area/set-up-and-ais-shore-station/) | Confirm the UDP destination or request a dedicated station port. A station web view is not a contributor API contract. |
| FleetMon | Confirm current service and station arrangements before using a historical destination. |
| [aprs.fi](https://aprs.fi/page/ais_feeding) | Its published submission instructions require an account and an upload URL, not raw NMEA over UDP. Leave the slot off unless explicitly assigned a compatible UDP relay. Its [lookup API](https://aprs.fi/page/api) is separate. |
| Shiptracker.live, CruiseMapper, VesselsValue | No verified self-service receiver or contributor API contract here. Keep disabled pending confirmation. |
| Spire Maritime, Kpler | Ask the current partner network about station provisioning. Do not assume a commercial feed is included. |

**AISHub is the only implemented marine read adapter.** No second qualifying free contributor API was established, so there is no cross-provider marine balancing. The aviation policy does not spend a marine allowance. Do not redistribute imported data.

1. Stop radio sources and open **Settings → Data sharing → Marine → AISHub**. Save a contributor key. An assigned UDP feed is separate and is not required to check a station.
2. For **Get positions**, save a small area or enter up to 20 comma-separated nine-digit MMSIs or seven-digit IMO numbers per list. Set the maximum age (1–10 minutes) separately from the automatic request interval (60–86,400 seconds). The voyage option controls which identity and voyage fields are retained for display, not which fields the provider transmits. Requests use saved filters, not the open draft.
3. For **Check station**, enter the numeric ID from the station page. This manual check does not require vessel filters and does not save the ID. It shows the last update in UTC, the number of ships received and how many were heard only by that station. This is not proof that this computer delivered data. It does not replace the position list.

Both operations share a one-minute minimum wait. A provider error can extend the wait. The app keeps the automatic interval across restarts. A failed refresh does not discard a still-current position. Fresh local fixes take precedence, and the latest eligible provider report for a vessel can fill a gap. In vessel details, **Identity source** identifies fields retained from local AIS. A provider position never becomes receiver input or triggers a local ship alert. See the [AISHub API and Stations API](https://www.aishub.net/api) for the external field definitions and request limits.

For fields, failure behaviour and request examples see the [local API](API.md). For display settings see [Shipping, messages and weather](USER-GUIDE.md#shipping-messages-and-marine-weather).
