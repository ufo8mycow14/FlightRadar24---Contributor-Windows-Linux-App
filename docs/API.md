# OmniRadar local API · 2.3.2

The native UI calls `Controller.execute` directly. The optional headless server exposes the same operations on `127.0.0.1`. This is a local application interface, not a public tracking service. Use the port and bearer token for the running session only. Never put a token in a query string, diagnostic log or shared file. Do not forward the listener to another host. A token can control radios, reveal private data and shut down the process.

## Request contract

The browser sends `Authorization: Bearer <session token>`. Both Host and any Origin must match the local listener. Use GET for snapshots and POST for commands, with `Content-Type: application/json`, one Content-Length and a UTF-8 JSON object no larger than 131,072 bytes. Send `{}` for a command with no arguments. Duplicate fields, non-finite numbers and transfer encoding are rejected. Responses are non-cacheable. Inspect the content type before reading exports and diagnostics. Do not embed credentials or account data in saved request examples.

Errors normally contain an `error` string. Expect 400 for invalid fields or framing, 401 for missing/expired authorisation, 403 for host/origin mismatches, 404 for missing resources, 408 for timeouts, 409 for conflicting state, 413 for oversized bodies, 415 for missing JSON media type and 500 for unexpected local failures. A successful HTTP result can still indicate an empty response, waiting state or provider cooldown. Check `message`, timestamps, source and status; never interpret an HTTP 200 as delivery confirmation.

## Route inventory

Each path below is relative to the session origin. `{icao}` is a six-character hexadecimal address for a local aircraft. Do not manufacture result references, source IDs or credentials. Stop reception or radio sources before replacing their configuration.

| Method | Path | Operation |
| --- | --- | --- |
| GET | `/api/status` | Current receiver snapshot, aircraft, reception trend and session journal. See [Station pulse](STATION-PULSE.md). |
| GET | `/api/settings` | Receiver preferences and key presence. |
| POST | `/api/settings` | Validate and save a complete `settings` object while stopped. |
| GET | `/api/devices` | Available receiver hardware. Treat identifiers as private. |
| POST | `/api/start` | Start the configured receiver. |
| POST | `/api/stop` | Stop reception. |
| POST | `/api/restart` | Validate the input, stop and start. |
| GET | `/api/aircraft-key` | Symbol, role and colour reference. |
| GET | `/api/aircraft/{icao}` | Current aircraft detail and available metadata. |
| POST | `/api/aircraft/{icao}/photo` | Look up an eligible `registration` and optional `provider` against the current encounter. |
| POST | `/api/aircraft/{icao}/enrichment` | Request enabled Airframes enrichment for a live aircraft. |
| GET | `/api/airport-paths` | Local path history for an airport `code` and optional `hours`. |
| GET | `/api/statistics` | Local history by `mode` and `hours`. |
| GET | `/api/receiver-performance` | Live 24-hour performance history. |
| GET | `/api/receiver-coverage` | Live 24-hour observed coverage. |
| GET | `/api/responsewatch/sa-feed` | Local regional snapshot, not an upload. |
| GET | `/api/features` | Public part of history, watch and alert preferences. |
| POST | `/api/features` | Save `settings` and optional `secrets`. |
| POST | `/api/alerts/test` | Test configured external notification delivery. May contact a real destination. |
| GET | `/api/api-data` | Aviation API preferences, usage and credential presence. |
| POST | `/api/api-data` | Patch provider configuration. |
| GET | `/api/api-data/results` | Latest `positions`, `flights` and `by_provider` results. |
| POST | `/api/api-data/refresh` | Manual named or balanced request. |
| POST | `/api/api-data/inspect` | Read a current result by `kind`, `provider`, `received_at`, `index` and `row_id`. |
| GET | `/api/airframes` | Airframes and radio profile settings. |
| POST | `/api/airframes` | Save supported radio sources, upload and lookup options. |
| GET | `/api/airframes/status` | Source states and recent reports. |
| GET | `/api/airframes/catalog` | Supported lookup definitions. |
| GET | `/api/airframes/devices` | Additional decoder devices. |
| GET | `/api/airframes/serial-ports` | Available serial interfaces. |
| POST | `/api/airframes/query` | Run an allowed `operation` with a `params` object. |
| POST | `/api/airframes/start` | Start enabled sources and explicitly configured sharing. |
| POST | `/api/airframes/stop` | Stop radio sources and sending. |
| GET | `/api/acars/feed` | Recent aircraft messages only. |
| GET | `/api/marine` | Local shipping, maritime messages, optional fixes and attributed display overlay. |
| GET | `/api/marine/alerts` | Read local AIS alert settings, opaque revision, `blocked` and `has_station`. |
| POST | `/api/marine/alerts` | Submit the current revision and changed watch settings. |
| POST | `/api/marine/alerts/acknowledge` | Mark session alerts read through the displayed event ID. |
| GET | `/api/marine/settings` | Destinations, partner notes, key presence, revision, counters and request state. |
| POST | `/api/marine/settings` | Patch sharing and AISHub preferences while stopped. |
| POST | `/api/marine/refresh` | Start a manual position request with `{}` or a station check with `{"station_id":"42"}`. |
| GET | `/api/flarm` | Current FLARM settings and state. |
| GET | `/api/flarm/devices` | Compatible FLARM device choices. |
| POST | `/api/flarm` | Configure FLARM separately from other receivers. |
| GET | `/api/planefinder` | Sharing and returned metadata status. |
| POST | `/api/planefinder` | Save `enabled`, `receive_metadata`, `interval_seconds` or `share_code`. |
| POST | `/api/planefinder/disconnect` | Disconnect the configured account. |
| POST | `/api/planefinder/register` | Prepare a support email draft with the saved location. |
| POST | `/api/planefinder/register-code` | Request a real station code using `email` and the saved location. |
| POST | `/api/planefinder/copy-code` | Sensitive: retrieve an existing share code on explicit request. |
| POST | `/api/key` | Save the Flightradar24 sharing `key`. |
| GET | `/api/signup` | Official feeder registration state. |
| POST | `/api/signup/start` | Start interactive feeder registration. |
| POST | `/api/signup/answer` | Submit an `answer` to the current prompt. |
| POST | `/api/signup/stop` | Stop registration. |
| POST | `/api/import` | Preview INI `text` and warnings without saving. |
| POST | `/api/import/apply` | Apply reviewed INI `text` while stopped. |
| GET | `/api/export` | Download application configuration export. |
| GET | `/api/export/pi24` | Download compatible INI export. |
| GET | `/api/logs` | Local log snapshot. |
| GET | `/api/diagnostics` | Diagnostic download. Review before sharing. |
| POST | `/api/shutdown` | Request normal shutdown of the session owner. |

## Aviation request policy

This example configures a disabled provider without making an external request:

```json
{"automatic":false,"interval_seconds":90,"providers":{"opensky":{"enabled":false,"positions":true,"flights":false,"daily_limit":15,"monthly_limit":150,"min_interval_seconds":120}}}
```

The automatic interval is 15–3,600 seconds. Enter `bounds` as `north,south,west,east` before requesting positions. Per-provider spacing is 0–86,400 seconds and both attempt caps are 1–1,000,000. Save the relevant `credentials` object (`client_id` and `client_secret` for OpenSky, `api_key` for FlightAware or Plane Finder) in the settings UI. Omitting credentials keeps them; an empty credentials object removes them and disables the provider.

For `/api/api-data/refresh`, `{"kind":"positions"}` uses balanced routing. `{"kind":"flights","provider":"flightaware","ident":"TEST21"}` permits only the named adapter. **These examples can spend credits if submitted.** Automatic position requests never schedule named flights. Provider results are display data, not locally received observations. See [providers](PROVIDERS.md).

Attempt caps use UTC days and months. If the station clock moves behind a recorded attempt period, that provider pauses until the clock catches up. A damaged usage or routing file pauses requests; changing preferences does not repair or clear the file. Preserve the original records when recovering the station. No local allowance check guarantees an external bill.

## Shipping contract

Ship alert timestamps and quiet hours use the station clock. Cooldowns, the continuous-sighting window and the 20-event rolling minute measure elapsed time. Moving the clock does not grant another minute of events or prevent the previous minute expiring. Suppressed events are not replayed.

Airframes sharing is independent of `/api/marine/settings`. When both Airframes and profile sharing are enabled, an external AIS JSON source with a station ID can contribute a `jsonaiscatcher` HTTP batch. It contains the UTC encode time, station ID, a generic receiver description and verified reports (type, MMSI, channel, observation time and original received NMEA fragments). An explicit `rxuxtime` must be numeric and between 30 seconds before and 5 seconds after receipt. Own-vessel groups, GPS data, unrelated decoder fields and unverified sentences are excluded. Raw received NMEA follows the separate UDP route. No provider API result is sent to either route.

`GET /api/marine?mmsi=123456789` selects one nine-digit identity. The response includes `columns` (28 key/title pairs) and, for a matching track, `selected_mmsi` and `selected_details`. The detailed view may contain raw local NMEA and message text. Do not publish it or include it in diagnostics.

`GET /api/marine/alerts` returns the current watch preferences. POST only the changed values plus the returned `revision`; reload after a stale revision. `enabled`, `beacons`, `safety`, `notices`, `weather`, `desktop` and `sound` are booleans. `mmsi` accepts up to 100 comma-separated nine-digit identities. `radius_nm` (0–1,000) and `speed_knots` (0–102) are integers; zero disables that condition. A radius needs saved station coordinates. `cooldown` is 30–86,400 seconds per identity and condition. The maximum is 20 new events per minute. A suppressed match is not queued or marked as delivered; it needs another fresh, eligible report.

`GET /api/status` includes `ship_alerts` with the latest 50 session events, suppression count and state. POST an object with only `through` set to the last displayed event ID to `/api/marine/alerts/acknowledge`. Later events stay unread. Unknown or expired IDs are rejected. Acknowledgement does not contact a provider. Ship watches run on fresh local AIS, not imports, own-vessel reports or replay.

`/api/marine` returns `tracks`, `messages`, `fixes`, `profiles`, `active`, `remote` and provider status. Use `position_current` before plotting coordinates. Local AIS and imported positions are distinguished by `data_source`. Inspect the received time, channel and original NMEA on local reports, not on imported rows. Decoded fields vary by message type; absent values are not zero. Unrecognised application payloads can include `binary_hex` and `binary_bits`. Do not infer signal strength from a serial sentence.

Local messages may include `summary`, `weather`, `tide`, `sensors`, `closure` or `areas`. `weather.lower_bounds` lists readings at the encoded upper limit; `visibility_exceeded` marks a lower bound on visibility. The `fields` object retains decoder-level values, including unavailable codes. An imported position with `identity_source` names the fields supplied by local AIS. Use `position_received_at` for the fix, not `identity_received_at`.

Read the current settings and send back the observed `revision` when editing. A patch such as `{"automatic":false,"interval_seconds":300,"max_age_minutes":3,"imo":"1234567","voyage":true}` keeps other settings. Omit `api_key` to retain it or set it to an empty string with automatic requests disabled to clear it. Position requests need a saved key and `bounds` (north,south,west,east), `mmsi` or `imo`. Each list accepts up to 20 comma-separated identifiers: nine digits for MMSI, seven for IMO. `max_age_minutes` is an integer from 1 to 10 (default 10), checked at import and display. Automatic spacing is 60–86,400 seconds. Old profiles default to an empty IMO filter and ten minutes.

`POST /api/marine/refresh` accepts only `{}` or a sole `station_id` string of 1–10 decimal digits without a leading zero. A station check uses the saved key without vessel filters. It returns a summary through `message`, not the station ID, contributor or location. Both operations share a persisted 60-second minimum wait. HTTP 200 acknowledges dispatch, not provider success. Poll `GET /api/marine/settings` for `request_pending`, `message`, `retry_seconds` and `blocked`; do not repeat the POST. Invalid, busy or unconfigured requests return 400, and practice or playback returns 409. Failure preserves unexpired positions; a successful empty response clears them.

An interrupted HTTP reply triggers a five-minute retry delay. A damaged stored schedule leaves `blocked` true, no key or destinations loaded and the stored file unchanged. Do not treat a zero `retry_seconds` as permission to poll when `blocked` is true.

`destinations` replaces the destination dictionary; each key must be a returned partner name. Each value contains `enabled` (boolean), `host` (assigned public host), `port` (integer 1024–65535) and `source` (an enabled serial AIS profile ID). Sending `{ "destinations": {} }` removes all partner destinations. Stop radio sources first. Playback and practice reject marine changes and remote refreshes. Do not use real accounts to run contract tests.
