# Station pulse

Select **Station pulse** or press `Ctrl+Shift+H`. The desktop toolbar and the browser overview use the same receiver sample. Choose **Performance** on the desktop for the separate, longer-term measurements. A quiet sky, missing input and an upload failure are different things. This is a receiver diagnostic, not a navigation service.

## How the data moves

```mermaid
flowchart LR
    Input[Receiver or recording] --> Tracker[Aircraft tracker]
    Tracker --> Window[Bounded report counts]
    Window --> Sample[Receiver snapshot]
    Quality[Measured signal and gain] --> Sample
    Radar[Radarcape display snapshot] --> Sample
    Sample --> Control[Controller: GET /api/status]
    Control --> Pulse[Station pulse]
    Pulse --> Qt[Qt Widgets]
    Pulse --> HTTP[Authenticated loopback adapter]
    HTTP --> Browser[Browser overview]
```

The tracker accumulates counts, not a second message archive. Timestamps are grouped in tenths of a second. Two adjacent five-second intervals supply the ten-second average. The last twelve intervals supply the chart. Polling, closing the window or changing the visible aircraft filter cannot create reports. A new receiver session creates a new window. No station database migration, vendor login, extra network request or second web server is needed.

## Local HTTP contract

The desktop calls the controller in process. For the optional headless interface, use only the loopback address and the current session's `Authorization: Bearer` credential. Do not publish a session URL, token, raw response or profile. `GET /api/status` returns JSON and is read-only. `reception` is additive; the existing top-level transport `state`, `aircraft`, `quality`, `messages` and `messages_per_second` remain available. `receiver_health` includes input capabilities and observed signal, gain, device or byte-source fields when supplied. No GPS fix or voltage is inferred.

| `reception` field | Meaning |
| --- | --- |
| `state` | `stopped`, `starting`, `waiting`, `recent`, `quiet`, `reconnecting`, `error`, `playback`, `complete`, `snapshot`, `delayed` or `unknown`. |
| `mode`, `source` | `receiver`, `snapshot` or `playback`, plus a human-readable input type, never the device path or address. |
| `label`, `guidance` | Display text. Use `state`, not translated wording, for decisions. |
| `age_seconds` | Non-negative age of the latest accepted report or Radarcape fetch, or `null` when unavailable. Not the age of every displayed position. |
| `counts` | Twelve five-second report counts, oldest first, or `[]` when inapplicable. `null` means an unobserved interval; `0` means no reports. The oldest observed interval may be partial. |
| `tracked`, `positioned` | Counts for the active input before display filters, excluding online overlays. For a snapshot these refer to the display rows. Inactive states return zero. |
| `summary` | Plain text for **Copy summary**. Contains only the input type, state, counts and age, not the rest of the API response. |

After 30 seconds with no accepted reports a receiving input becomes `quiet`. A Radarcape fetch of that age becomes `delayed`. The distinction is advisory. Playback is labelled separately and is not evidence of live traffic. None of these values confirms remote delivery or provider credit. A failed status read makes the chart and copying unavailable until a fresh response arrives.

The adapter returns `401` for missing or incorrect session credentials, `403` for a disallowed host or origin, and `404` for an unknown route. POST requests use a UTF-8 JSON object with unique names, finite numbers and one content length. Invalid requests return `400`, a timed-out body `408`, an oversized body (over 131,072 bytes) `413`, and an unsupported content type `415`. Error bodies have a string `error` field. Never retry a mutating request solely because the client lost contact.
