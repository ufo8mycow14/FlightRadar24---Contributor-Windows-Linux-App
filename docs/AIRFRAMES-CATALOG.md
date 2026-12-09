# Airframes API catalogue

The in-app data browser uses a fixed, read-only allowlist generated from Airframes' OpenAPI document at commit `956a2519feb69485d4df05384902c65b17fb7c8a` (SHA-256 `3276ecdb106160d9f2f98aaa9f2477a6846aee2563845ca2a24e0695df337f1f`). The pinned document was last checked against `main` on 7 December 2026; the upstream copy matched except for a final newline.

GitHub does not identify a licence for the `airframesio/docs` repository or its OpenAPI document. The project does not vendor or redistribute that document. It stores the selected path/method allowlist and a compact generated set of operation and parameter metadata. The metadata includes the upstream source commit and hash for attribution and reproducibility; it does not claim a redistribution licence. Airframes API use remains subject to [Airframes API terms](https://docs.airframes.io/api/terms); provider availability, authentication and quotas can vary by operation and account.

## Authentication and receiver sharing

One verified credential-free `GET /v1/airframes/icao/406A9F` returned HTTP 200 with registration `G-ZBJH` and type `B788`. A separate verified recent-message query also returned HTTP 200 for one selected civil aircraft. These observations do not guarantee that a route will always be available without authentication, or that every catalogue operation is keyless. This app's key field is optional; account-specific requests can use a read-only key only when Airframes grants API-key access to the account. The app does not issue keys. Provider authentication and quotas may change.

### Selected-aircraft flight details

Flight enrichment is triggered only by selecting a live locally received aircraft while the Airframes lookup setting is enabled. New settings default lookup on; a saved off preference is honoured. The request is scoped to that ICAO address, a verified Airframes airframe ID, the locally received callsign and its UTC observation time. It queries `/v1/messages` for one airframe and a bounded recent window (at most 30 minutes). The app accepts a result only when the returned nested airframe matches the exact ICAO/ID, the callsign alias matches, and the message and flight update times are fresh (within 15 minutes and close to the local observation). It does not use `/v1/flights/live` for this selection flow.

The UI shows the provider flight number, airline only when the provider supplies one, origin/destination and departure/arrival times. A supplied flight IATA value is preferred for the flight number, then supplied ICAO/raw aliases; the app does not infer an airline from a callsign prefix. Time labels preserve the provider's meaning: `actual`, `estimated` or `scheduled`. The sanitized result distinguishes local `observed_at` from provider `flight_updated_at`; it also carries `airframes_message_at` with `airframes_message_time_kind` set to `receiver_reported` or `database_created`. A stale receiver-reported time is rejected even if the database record was created recently. Message bodies, positions, stations and unrelated provider rows are discarded. A stale or non-matching result does not produce flight details. Retry or reselect to request again; local receiver data continues to update while the lookup runs. Photo results are selected-aircraft only and remain in memory rather than being written to disk.

The optional read-only key is for operations where account access is available; it is not needed for station sharing. Choose a unique station identifier for each shared profile, send its first live report to create the station, then claim it from the same public IP address used by the feeder. A key neither enables sharing nor confirms Airframes credited the station.

To regenerate the compact metadata, run from the project root:

```powershell
uv run --with PyYAML==6.0.3 --python 3.12 python scripts/generate-airframes-catalog.py
```

The generator fetches only the pinned public schema, verifies its hash, and fails if an allowlisted operation is missing or the schema has changed. It writes `src/frw/airframes_catalog_generated.py`. The application reads that local Python module at runtime and makes no request until an operator runs a query.

The catalog combines 94 selected upstream read operations with the existing named local lookups. It includes aircraft and flight data, airport records and chart source listings, civil message lookup, ATC facilities/frequency directory metadata, D-ATIS, weather observations, fixes/navaids, radio station coverage and statistics, HFDL/VDL, radiosonde flights/sites/profiles, public space launches/sites/vehicles and AIS marine data. `POST /v1/acars/decode` is a stateless, allowlisted decoder operation; the entered ACARS label/text is sent to Airframes. Queries are bounded to 2 MB responses, 512-character query fields, 8,192-character decoder text, and a maximum list limit of 500. Provider quota errors surface the documented retry information.

The catalog does not include API key/account operations, mutations, billing, device backups, private account records, station merges, military searches, military/loadsheet message filters, ATC feeds/listening tokens/transcripts/clearances, message-search query trees, high-risk recent-position/object tracking, space object orbits/tracks, leaderboards, patches, ad events or other excluded admin routes. Airport chart results are reference links only; chart files are not downloaded or republished. Airframes says its fixes and airways are not for navigation.
