# Airframes hardware and receiver connections

Research checked against Airframes' public hardware, xng, Airwaves OS and feed documentation on 7 December 2026. Airframes Shop pages returned HTTP 403 to direct public requests, so shop inventory could not be independently inspected.

## Hardware Airframes documents

Airframes' hardware guide says its listed hardware was personally tested and used in its own stations. It names Raspberry Pi 4/5 and the TRIGKEY Green G4 N100 mini PC as feeder computers. Recommended SDRs include the ADSBExchange Orange SDR, RTL-SDR Blog V3/V4, Nooelec HackRF One bundle and ADSBExchange Blue SDR. The guide also lists antennas, filters/LNAs, adapter kits and a powered Anker 10-port USB hub for multi-radio installations. It recommends unique serial numbers for separate RTL-SDRs and notes that the Blue SDR's 1090 MHz filter makes it unsuitable for ACARS/VDL2. Its linked Airframes Shop product is the Lothar ADS-B 1090 MHz cavity filter. Shop root, product, product JSON, all-products collection and sitemap requests returned HTTP 403. [Airframes hardware guide](https://docs.airframes.io/docs/hardware) · [Airframes Shop product](https://shop.airframes.io/products/crowhreidar-filtar-1090-mhz-filter)

Airframes xng documents RTL-SDR, Airspy R2/Mini, Airspy HF+/Discovery and SDRplay RSP. SDRplay uses SoapySDR. Other SoapySDR drivers can be used, with HackRF, LimeSDR, USRP and BladeRF as examples. Airframes describes the Airspy R2 as a 10 MS/s device capable of carrying ACARS and VDL2 together or the whole Iridium band. The mode guides place ACARS at 129–137 MHz, VDL2 at 136.6–137 MHz and HFDL at 2.8–22 MHz. HFDL calls for an HF-capable receiver such as Airspy HF+, SDRplay or RTL-SDR V4. [xng supported radios](https://docs.airframes.io/docs/xng) · [Airframes ACARS guide](https://docs.airframes.io/docs/feeding/acars) · [Airframes HFDL guide](https://docs.airframes.io/docs/feeding/hfdl)

Airwaves OS is Airframes' independent receiver system. Its compatibility page lists Raspberry Pi 3/4/5, Rock 5B, Orange Pi 5, and x86-64 UEFI mini PCs, servers and virtual machines. Out-of-box SDR support includes RTL-SDR Blog V3/V4 and generic RTL2832U, Airspy R2/Mini/HF+, HackRF One, SDRplay RSP, FlightAware Pro Stick/Pro Stick Plus and Funcube Dongle Pro/Pro+. FlightAware Pro Sticks are RTL-SDR-family receivers, not Airspy devices. The compatibility page warns multiple radios on one USB bus can exhaust its bandwidth. A powered hub supplies power but does not add USB bandwidth. [Airwaves OS hardware compatibility](https://docs.airframes.io/docs/aros/compatibility)

| Airframes/Airwaves receiver family | Published receive use | FlightRadar24 connection path |
| --- | --- | --- |
| RTL-SDR Blog V3/V4, generic RTL2832U, ADSBExchange Orange/Blue SDR | ACARS/VDL2 on VHF; Blue SDR is filtered for 1090 MHz ADS-B. Airframes also documents RTL-SDR for AIS, 400–406 MHz RS41 radiosondes, and selected satellite reception with suitable antenna/LNA. | Managed USB path uses RTL-SDR. Airwaves/xng can also send native 1090 MHz Beast or SBS over the network. |
| FlightAware Pro Stick / Pro Stick Plus | Listed as RTL-SDR-family devices by Airwaves OS. The Airwaves compatibility page does not specify each model's exact tuning range or filtering. | Treat as RTL-family hardware. Model-specific enumeration, RF range and reception with this package remain untested. |
| Airspy R2/Mini | ACARS 129–137 MHz and VDL2 136.6–137 MHz. Airspy R2's 10 MS/s capture can span ACARS and VDL2 together and covers the full Iridium downlink according to Airframes. | The ACARS-to-UDP recipe below is documented. |
| Airspy HF+ / Discovery and HF-capable SDRplay RSP | HFDL 2.8–22 MHz with a suitable HF antenna. | Use the HFDL TCP listener example below with a compatible dumphfdl/SoapySDR installation. |
| HackRF One | Airframes' hardware guide lists the Nooelec HackRF One bundle for wideband Iridium/SATCOM reception, and its xng docs allow SoapySDR radios. | A local aviation-only ACARS output is required. Do not forward unrelated raw Iridium/SBD message content into this app. |
| LimeSDR, USRP, BladeRF, Funcube | Airwaves OS/xng lists these as supported device families or SoapySDR backends; Airframes' compatibility pages do not give model-specific receive bands for each. | Network input can carry decoded data when a compatible producer and profile are configured. Per-model band and package-driver checks remain outstanding. |

Receive bands depend on the exact tuner, antenna, filter and xng/driver configuration. The table reports uses documented by Airframes, not a guarantee of installed drivers or reception in this application. [Airframes hardware guide](https://docs.airframes.io/docs/hardware) · [Airframes xng radios and modes](https://docs.airframes.io/docs/xng) · [ACARS](https://docs.airframes.io/docs/feeding/acars) · [HFDL](https://docs.airframes.io/docs/feeding/hfdl) · [AIS](https://docs.airframes.io/docs/feeding/ais) · [radiosondes](https://docs.airframes.io/docs/feeding/radiosondes) · [Iridium](https://docs.airframes.io/docs/feeding/iridium)

## Local receiver inputs

FlightRadar24's additional radio-source profiles accept USB decoding through the packaged RTL-SDR backend, decoded TCP client input, incoming TCP listener input, UDP input and serial input. The main receiver separately supports Beast, AVR, SBS and serial inputs. Profiles parse decoded JSON lines or AIS NMEA sentences. They do not transport raw RF samples or take control of a USB radio on another computer. [FlightRadar24 input guide](USER-GUIDE.md#usb-network-serial-and-recording-inputs)

Airframes' AIS guide documents dAISy as a standalone receiver with USB serial NMEA output at 38400 baud. The app can read it directly on Windows. Select protocol `AIS`, serial input, the device's COM port and baud rate `38400`. A profile in the app's accepted settings shape is:

```json
{
  "id": "a1b2c3d4",
  "name": "dAISy AIS",
  "protocol": "ais",
  "source": "serial",
  "serial_port": "COM3",
  "baud_rate": 38400,
  "enabled": true,
  "share": false
}
```

Enable profile sharing and enter a station identifier only when the received AIS reports should also be uploaded to Airframes through this app. Local reception and display work independently of that sharing preference. No dAISy device, Windows COM driver or live AIS signal was available for physical testing. [Airframes AIS and dAISy instructions](https://docs.airframes.io/docs/feeding/ais) · [FlightRadar24 input guide](USER-GUIDE.md#usb-network-serial-and-recording-inputs)

## Non-RTL network bridge example

An Airspy R2 can receive ACARS on 129–137 MHz. Airframes documents Airspy's 6–10 MHz capture bandwidth and its ability to run ACARS and VDL2 together on xng. Its xng station-file guide uses `driver=airspy`, and its output guide documents `--udp host:port` as acarsdec-compatible JSON. FlightRadar24 has an ACARS JSON UDP input. This provides a documented path from an Airspy attached to a separate Airwaves OS/Linux host to the app on a Windows PC. [Airframes ACARS hardware and xng guidance](https://docs.airframes.io/docs/feeding/acars) · [xng station-file Airspy example](https://docs.airframes.io/docs/xng/station-file) · [xng local output formats](https://docs.airframes.io/docs/xng/dashboard)

On the Airspy host, assign the receiver to one xng ACARS session and send its output to the FlightRadar24 PC's reachable LAN address and UDP port. The documented command shape is:

```text
xng listen --sdr driver=airspy --mode acars -r 10000000 -c 131.750M \
  --channels 131.525,131.725,131.825 \
  --udp 192.168.1.50:41001
```

On the FlightRadar24 PC, create an ACARS UDP profile bound to `192.168.1.50:41001`, replacing the sample address with the PC’s LAN address. Choose channels active at the receiving location. If xng already feeds Airframes, add the UDP destination to that existing session and retain its current station settings. A test with the shipped xng 0.35.1 decoded a synthetic ACARS waveform and delivered one message through this UDP path. The app displayed registration N471XG and flight XG0042 with sharing off. The Airspy R2 hardware itself has not been tested here. [Airwaves OS radio allocation](https://docs.airframes.io/docs/aros/setup)

The matching profile settings are:

```json
{
  "id": "b1b2c3d4",
  "name": "Airspy xng ACARS",
  "protocol": "acars",
  "source": "udp",
  "host": "192.168.1.50",
  "port": 41001,
  "enabled": true,
  "share": false
}
```

For an **SDRplay or Airspy HF+ already running dumphfdl**, add `--output decoded:json:tcp:address=192.168.1.50,port=49010` to its existing command. In this app choose **HFDL → TCP listener**, set the bind address to the Windows PC’s LAN address and use port 49010. Substitute that PC’s address in both places. dumphfdl supports multiple outputs, names both SoapySDR families and specifies the TCP JSON output grammar. The tuner, gain and station frequencies stay under the existing decoder’s control. The software accepts native `hfdl` records; physical testing with those radios is outstanding. [dumphfdl hardware and output settings](https://github.com/szpajder/dumphfdl/blob/master/README.md)

For **VDL Mode 2 from dumpvdl2**, add `--output decoded:json:udp:address=192.168.1.50,port=49011` on the decoder host. Configure a VDL2 UDP listener on the PC at the same address and port. dumpvdl2 documents SDRplay and other supported radios through SoapySDR and accepts JSON for its UDP output. Select the sample rate and RF settings for the tuner attached to the decoder host. [dumpvdl2 supported receivers and outputs](https://github.com/szpajder/dumpvdl2/blob/master/README.md)

For HackRF, LimeSDR, USRP and BladeRF, xng lists SoapySDR support where the appropriate driver exists on the decoder host. Reception depends on the radio’s band, antenna, sample rate and decoder mode. No model-specific USB test with the Windows package was performed for these families. [xng supported radios](https://docs.airframes.io/docs/xng) · [Airwaves OS hardware compatibility](https://docs.airframes.io/docs/aros/compatibility)

For a TCP producer, choose a `TCP listen` profile, bind a reachable PC address and port, and configure the producer to connect there with the decoded message format expected by that profile. The app can also connect out to a TCP producer. Serial, TCP and UDP inputs carry decoded data or protocol sentences, not RF samples. [FlightRadar24 input guide](USER-GUIDE.md#usb-network-serial-and-recording-inputs)

## ADS-B sharing restrictions

Airframes xng documents Beast TCP output on port 30005 for ADS-B partner feed clients and SBS/BaseStation output on port 30003. For raw ADS-B sharing through FlightRadar24, configure a native 1090 MHz Mode S/ADS-B session and connect the FlightRadar24 primary Beast input to the Beast endpoint. Do not treat arbitrary Beast output as raw feeder data. xng documents SBS positions from Mode S, UAT and HFDL, and cross-mode position products can include synthesized records. The shared stream must contain only eligible native 1090 MHz Mode S frames. [Airframes ADS-B output instructions](https://docs.airframes.io/docs/feeding/adsb) · [xng output format notes](https://docs.airframes.io/docs/xng/dashboard)

Airframes' station-ingest endpoints send data outward to Airframes and cannot receive an independent station's uploads back into FlightRadar24. Their documented ACARS, VDL2, HFDL, Aero, Iridium, AIS and radiosonde ingest ports describe Airframes upload destinations. For local interception, connect to a local decoder output or connect FlightRadar24 directly to the local serial/TCP/UDP receiver. [Airframes ingest reference](https://docs.airframes.io/docs/feeding/ingest)

## Hardware and shop limits

Airframes documents a broader set of radio hardware than FlightRadar24's direct managed USB selector. Airspy, SDRplay, HackRF, LimeSDR, USRP, BladeRF and Funcube paths currently depend on an external compatible decoder output. FlightAware Pro Stick and Pro Stick Plus belong to the RTL-SDR family, but the exact stick hardware and reception have not been tested with this package. Airframes' public hardware page links to a Lothar 1090 MHz filter; direct shop and product-catalogue requests returned HTTP 403, so live stock, pricing and additional current shop listings remain unverified. [Airframes hardware guide](https://docs.airframes.io/docs/hardware) · [Airwaves OS hardware compatibility](https://docs.airframes.io/docs/aros/compatibility)
