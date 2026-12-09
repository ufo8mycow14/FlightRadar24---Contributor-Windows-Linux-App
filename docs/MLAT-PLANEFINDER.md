# Plane Finder MLAT capability

Updated 6 December 2026.

## What the current integration does

The Plane Finder sender in this application submits decoded aircraft observations over HTTPS. Its observation payload contains aircraft identity, available decoded measurements and observation time. It does not include per-message radio-frequency arrival timestamps or a GPS-disciplined receiver clock reference. See the field mapping and transport implementation in [`planefinder_transport.py`](../src/frw/planefinder_transport.py).

Consequently, enabling Plane Finder sharing does not make this station an MLAT contributor. The current sender cannot establish the timing capability or receiver qualification described by Plane Finder. Plane Finder may still return or display tracks positioned by its network; that is not evidence that this station contributed to those positions.

The service status reports `mlat_status=disabled` when sharing is off and `mlat_status=unsupported_receiver` when sharing is on. `mlat_message` explains the distinction. These fields describe this station's contribution capability, not whether the account can display network-calculated MLAT tracks.

## Vendor guidance and constraints

Plane Finder's [Radar FAQ](https://shop.planefinder.net/pages/faqs#) describes its MLAT support for GPS-enabled Plane Finder Radar and Radarcape receivers, and says its client can display MLAT positions calculated using other receivers. A [Plane Finder forum discussion](https://forum.planefinder.net/threads/is-it-possible-to-add-a-gps-receiver-to-the-system.1354/) contains staff guidance that third-party receiver eligibility is not specified as a public qualification process and requires benchmarking/calibration; the reply describes NTP-timed RTL receiver results as unacceptable and discusses timing tolerance on the order of 50 ns. These statements are vendor guidance, not a guarantee that every named hardware variant is currently accepted.

The [Plane Finder API pricing page](https://api.planefinder.net/pricing) lists MLAT within its API offering. Global API access is a separate paid product; this integration does not call it. An ordinary feeder connection is not evidence of API entitlement.

## Practical next steps for actual contribution

1. Ask Plane Finder to confirm in writing whether it will qualify a third-party receiver and what receiver, antenna, clock, timestamp format, calibration and account conditions it requires.
2. If Plane Finder requires a GPS-disciplined timing receiver, use hardware that exposes trustworthy per-message RF arrival timestamps. A consumer RTL-SDR plus NTP is not a substitute for the timing accuracy described in the vendor discussion.
3. Implement and validate the hardware timestamp acquisition path separately from ordinary decoded observations. Do not mark MLAT available until timestamps are measured and the service explicitly permits the station.
4. Verify service-side participation separately from local decoding and from seeing MLAT-positioned aircraft in the display.

This status is intentionally conservative. No local setting can manufacture clock accuracy, an undocumented receiver qualification, service permission or nearby contributing receivers.
