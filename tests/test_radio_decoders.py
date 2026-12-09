from __future__ import annotations

import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import frw.radio_decoders as radio_decoders
from frw.radio_decoders import (RadioDecoderError, decoder_catalog,
                                decoder_environment, resolve_decoder,
                                resolve_device_key, resolve_device_serial,
                                stable_backend_available, xng_executable)


class RadioDecoderCatalogTests(unittest.TestCase):
    def test_catalog_has_one_entry_per_safe_xng_aviation_maritime_mode(self):
        catalog = decoder_catalog()
        self.assertGreaterEqual(len(catalog), 18)
        decoder_rows = [row for row in catalog if row["source"] == "decoder"]
        self.assertTrue(all(row["id"] == "xng" and row["decoder_id"] == "xng"
                            and row["protocol"] and row["mode"] and row["enabled"]
                            and row["output"] == "json" for row in decoder_rows))
        protocols = {row["protocol"] for row in decoder_rows}
        self.assertTrue({"acars", "vdl2", "hfdl", "aero", "aero_c", "std_c",
                         "ais", "adsb", "uat", "sarsat", "dsc",
                         "navtex", "sonde", "ads_l", "aprs", "eot", "time"}.issubset(protocols))
        self.assertTrue(next(row for row in catalog if row["protocol"] == "acars")["airframes_feed"])
        self.assertFalse(next(row for row in catalog if row["protocol"] == "adsb")["airframes_feed"])
        self.assertTrue(next(row for row in catalog if row["protocol"] == "ais")["airframes_feed"])
        presets = {row["protocol"]: row["preset"] for row in decoder_rows}
        self.assertEqual(presets["acars"]["channels_hz"], [131_550_000, 131_725_000])
        self.assertEqual(presets["vdl2"]["channels_hz"][-1], 136_975_000)
        self.assertEqual(presets["hfdl"]["sample_rate"], 768_000)
        self.assertEqual(presets["aprs"]["channels_hz"], [145_175_000, 145_825_000])
        self.assertEqual(presets["time"]["frequency_hz"], 10_000_000)
        self.assertIsNone(presets["uat"]["frequency_hz"])
        self.assertIsNone(presets["aero_c"]["frequency_hz"])
        self.assertIsNone(presets["eot"]["frequency_hz"])
        self.assertNotIn("atcs", protocols)
        self.assertNotIn("iridium", protocols)
        iridium = next(row for row in catalog if row["protocol"] == "iridium")
        self.assertEqual((iridium["source"], iridium["host"], iridium["port"]),
                         ("tcp", "127.0.0.1", None))
        self.assertTrue(iridium["port_required"])

    def test_resolves_profile_to_exact_json_argv_without_shell_fragments(self):
        with tempfile.TemporaryDirectory() as temporary:
            bundle = Path(temporary)
            exe = bundle / "decoder" / "xng" / "xng.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"synthetic executable marker")
            argv = resolve_decoder({
                "decoder_id": "xng", "protocol": "acars", "device_index": "serial:RTL123",
                "frequency_hz": 131_550_000, "channels": [131_550_000, 131_725_000],
                "sample_rate": 2_400_000, "gain": 32.5,
            }, bundle)
            self.assertEqual(argv, [str(exe), "listen", "--sdr", "driver=rtlsdr,serial=RTL123",
                                    "--mode", "acars", "--sample-rate", "2400000",
                                    "--center-freq", "131.55M", "--channels", "131.55,131.725",
                                    "--json", "--gain", "32.5"])
            self.assertTrue(all(";" not in part and "`" not in part for part in argv))

    def test_child_environment_points_to_packaged_soapysdr_without_mutating_parent(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = Path(temporary) / "app"
            root = app / "runtime"
            exe = root / "decoder" / "xng" / "xng.exe"
            library = exe.parent / "soapy" / "Library"
            (library / "bin").mkdir(parents=True)
            (library / "lib" / "SoapySDR" / "modules0.8").mkdir(parents=True)
            (app / "_internal").mkdir(parents=True)
            exe.write_bytes(b"marker")
            original = {"PATH": "C:\\Windows\\System32"}
            env = decoder_environment({}, root, original)
            self.assertEqual(env["SOAPY_SDR_ROOT"], str(library))
            self.assertTrue(env["PATH"].startswith(str(app / "_internal")))
            self.assertIn(str(library / "bin"), env["PATH"])
            self.assertEqual(original, {"PATH": "C:\\Windows\\System32"})

    def test_stable_backend_is_unavailable_without_the_pinned_component(self):
        with tempfile.TemporaryDirectory() as temporary:
            xng = Path(temporary) / "decoder" / "xng"
            module = xng / "soapy" / "Library" / "lib" / "SoapySDR" / "modules0.8"
            module.mkdir(parents=True)
            (xng / "xng.exe").write_bytes(b"marker")
            (module / radio_decoders._STABLE_DRIVER_NAME).write_bytes(b"unverified")
            self.assertFalse(stable_backend_available(temporary))
            with self.assertRaisesRegex(RadioDecoderError, "pinned package hash"):
                decoder_environment({}, temporary, {})

    def test_stable_key_requires_exact_inventory_match_and_verified_driver(self):
        key = "rtl:" + "a" * 64
        inventory = [{"device_key": key, "index": "0", "serial": ""}]
        self.assertEqual(resolve_device_key(key, inventory), key)
        with self.assertRaises(RadioDecoderError):
            resolve_device_key(key, [])
        with self.assertRaises(RadioDecoderError):
            resolve_device_key("rtl:" + "A" * 64, inventory)
        with tempfile.TemporaryDirectory() as temporary:
            exe = Path(temporary) / "xng.exe"
            exe.write_bytes(b"marker")
            profile = {"decoder_id": "xng", "protocol": "acars", "device_index": 0,
                       "device_key": key, "frequency_hz": 131_550_000}
            with self.assertRaisesRegex(RadioDecoderError, "no verified stable RTL backend"):
                resolve_decoder(profile, temporary)

    def test_pinned_stable_driver_enables_only_device_key_selector(self):
        key = "rtl:" + "b" * 64
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            exe = root / "decoder" / "xng" / "xng.exe"
            module = exe.parent / "soapy" / "Library" / "lib" / "SoapySDR" / "modules0.8"
            module.mkdir(parents=True)
            exe.write_bytes(b"marker")
            plugin = module / radio_decoders._STABLE_DRIVER_NAME
            plugin.write_bytes(b"pinned test plugin")
            digest = __import__("hashlib").sha256(plugin.read_bytes()).hexdigest()
            manifest = exe.parent / "soapy" / "rtlsdr-stable-provenance.json"
            manifest.write_text(json.dumps({
                "component_id": radio_decoders._STABLE_DRIVER_COMPONENT_ID,
                "version": radio_decoders._STABLE_DRIVER_VERSION,
                "runtime_file_sha256": {radio_decoders._STABLE_DRIVER_NAME: digest},
            }), encoding="utf-8")
            with patch.object(radio_decoders, "_STABLE_DRIVER_SHA256", digest):
                self.assertTrue(stable_backend_available(root))
                argv = resolve_decoder({"decoder_id": "xng", "protocol": "acars",
                                        "device_index": None, "device_key": key,
                                        "frequency_hz": 131_550_000}, root)
            selector = argv[argv.index("--sdr") + 1]
            self.assertEqual(selector, f"driver=rtlsdr-stable,device_key={key}")

    def test_stable_backend_rejects_manifest_identity_or_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            exe = root / "decoder" / "xng" / "xng.exe"
            module = exe.parent / "soapy" / "Library" / "lib" / "SoapySDR" / "modules0.8"
            module.mkdir(parents=True)
            exe.write_bytes(b"marker")
            plugin = module / radio_decoders._STABLE_DRIVER_NAME
            plugin.write_bytes(b"artifact")
            digest = __import__("hashlib").sha256(plugin.read_bytes()).hexdigest()
            manifest = exe.parent / "soapy" / "rtlsdr-stable-provenance.json"
            valid = {"component_id": radio_decoders._STABLE_DRIVER_COMPONENT_ID,
                     "version": radio_decoders._STABLE_DRIVER_VERSION,
                     "runtime_file_sha256": {radio_decoders._STABLE_DRIVER_NAME: digest}}
            with patch.object(radio_decoders, "_STABLE_DRIVER_SHA256", digest):
                for body in ({**valid, "component_id": "other"},
                             {**valid, "version": "0.0.0"},
                             {**valid, "runtime_file_sha256": {radio_decoders._STABLE_DRIVER_NAME: "0" * 64}}):
                    manifest.write_text(json.dumps(body), encoding="utf-8")
                    self.assertFalse(stable_backend_available(root))

    def test_stable_backend_fails_closed_on_unreadable_or_non_object_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            exe = root / "decoder" / "xng" / "xng.exe"
            module = exe.parent / "soapy" / "Library" / "lib" / "SoapySDR" / "modules0.8"
            module.mkdir(parents=True)
            exe.write_bytes(b"marker")
            (module / radio_decoders._STABLE_DRIVER_NAME).write_bytes(b"artifact")
            manifest = exe.parent / "soapy" / "rtlsdr-stable-provenance.json"
            with patch.object(radio_decoders, "_STABLE_DRIVER_SHA256", "a" * 64):
                for invalid in ("{", "[]", "null", "\"string\""):
                    manifest.write_text(invalid, encoding="utf-8")
                    self.assertFalse(stable_backend_available(root), invalid)
                manifest.write_bytes(b"\xff")
                self.assertFalse(stable_backend_available(root))

    def test_key_profile_uses_serial_only_when_unique_serial_fallback_is_supplied(self):
        with tempfile.TemporaryDirectory() as temporary:
            exe = Path(temporary) / "xng.exe"
            exe.write_bytes(b"marker")
            argv = resolve_decoder({"decoder_id": "xng", "protocol": "acars",
                                    "device_index": 0, "device_key": "rtl:" + "c" * 64,
                                    "device_serial": "RTL123", "frequency_hz": 131_550_000}, temporary)
            self.assertEqual(argv[argv.index("--sdr") + 1], "driver=rtlsdr,serial=RTL123")

    def test_accepts_stable_serial_selector_and_optional_receiver_position(self):
        with tempfile.TemporaryDirectory() as temporary:
            exe = Path(temporary) / "xng.exe"
            exe.write_bytes(b"synthetic executable marker")
            argv = resolve_decoder({
                "decoder_id": "xng", "protocol": "ais", "device_index": "serial:RTL123",
                "frequency_hz": 161_975_000, "sample_rate": 2_400_000,
                "receiver_pos": [-34.9, 138.6],
            }, temporary)
            self.assertIn("driver=rtlsdr,serial=RTL123", argv)
            self.assertEqual(argv[argv.index("--receiver-pos") + 1], "-34.9,138.6")
            self.assertEqual(xng_executable(temporary), exe)

    def test_resolves_aprs_time_and_eot_to_published_xng_modes(self):
        with tempfile.TemporaryDirectory() as temporary:
            exe = Path(temporary) / "xng.exe"
            exe.write_bytes(b"marker")
            base = {"decoder_id": "xng", "device_index": "serial:RTL123",
                    "sample_rate": 2_400_000}
            for protocol, frequency in (("aprs", 145_500_000),
                                        ("time", 10_000_000),
                                        ("eot", 457_937_500)):
                with self.subTest(protocol=protocol):
                    argv = resolve_decoder({**base, "protocol": protocol,
                                            "frequency_hz": frequency}, temporary)
                    self.assertEqual(argv[argv.index("--mode") + 1], protocol)
                    self.assertIn("--json", argv)

    def test_rejects_unknown_mode_and_arbitrary_sdr_selector(self):
        with tempfile.TemporaryDirectory() as temporary:
            exe = Path(temporary) / "xng.exe"
            exe.write_bytes(b"marker")
            base = {"decoder_id": "xng", "protocol": "acars", "device_index": "serial:RTL123",
                    "frequency_hz": 131_550_000}
            with self.assertRaises(RadioDecoderError):
                resolve_decoder({**base, "protocol": "pocsag"}, temporary)
            with self.assertRaises(RadioDecoderError):
                resolve_decoder({**base, "protocol": "iridium"}, temporary)
            with self.assertRaises(RadioDecoderError):
                resolve_decoder({**base, "device_index": "driver=evil;touch=pwn"}, temporary)
            with self.assertRaises(RadioDecoderError):
                resolve_decoder({**base, "decoder_id": "shell"}, temporary)

    def test_rejects_invalid_tuning_and_channel_bounds(self):
        with tempfile.TemporaryDirectory() as temporary:
            exe = Path(temporary) / "xng.exe"
            exe.write_bytes(b"marker")
            base = {"decoder_id": "xng", "protocol": "acars", "device_index": "serial:RTL123",
                    "frequency_hz": 131_550_000}
            for change in ({"frequency_hz": 0}, {"frequency_hz": True},
                           {"sample_rate": 2_401_000},
                           {"channels": [131_550_000, 132_800_000]},
                           {"channels": "131.550M"}, {"gain": float("nan")},
                           {"receiver_pos": [90.1, 0]}):
                with self.subTest(change=change), self.assertRaises(RadioDecoderError):
                    resolve_decoder({**base, **change}, temporary)

    def test_omits_secrets_and_network_outputs_from_child_arguments(self):
        with tempfile.TemporaryDirectory() as temporary:
            exe = Path(temporary) / "xng.exe"
            exe.write_bytes(b"marker")
            argv = resolve_decoder({"decoder_id": "xng", "protocol": "acars",
                                    "device_index": "serial:RTL123", "frequency_hz": 131_550_000,
                                    "station_id": "private", "api_key": "secret"}, temporary)
            self.assertNotIn("secret", argv)
            self.assertNotIn("private", argv)
            self.assertNotIn("--udp", argv)

    def test_rejects_unresolved_numeric_or_ambiguous_tuner_selectors(self):
        with tempfile.TemporaryDirectory() as temporary:
            exe = Path(temporary) / "xng.exe"
            exe.write_bytes(b"marker")
            base = {"decoder_id": "xng", "protocol": "acars", "frequency_hz": 131_550_000}
            with self.assertRaisesRegex(RadioDecoderError, "no unique RTL serial"):
                resolve_decoder({**base, "device_index": 0}, temporary)
            with self.assertRaises(RadioDecoderError):
                resolve_decoder({**base, "device_index": "rtl:" + "a" * 64}, temporary)

    def test_resolves_numeric_selection_only_from_unique_verified_inventory(self):
        inventory = [{"index": "0", "serial": "RTL0001"},
                     {"index": "1", "serial": "RTL0002"}]
        self.assertEqual(resolve_device_serial(1, inventory), "RTL0002")
        with self.assertRaises(RadioDecoderError):
            resolve_device_serial(2, inventory)
        with self.assertRaises(RadioDecoderError):
            resolve_device_serial(0, [{"index": "0", "serial": ""}])
        with self.assertRaises(RadioDecoderError):
            resolve_device_serial(0, [{"index": "0", "serial": "DUP"},
                                      {"index": "1", "serial": "DUP"}])
        with tempfile.TemporaryDirectory() as temporary:
            exe = Path(temporary) / "xng.exe"
            exe.write_bytes(b"marker")
            argv = resolve_decoder({"decoder_id": "xng", "protocol": "aero_c",
                                    "device_index": 0, "device_serial": "RTL0001",
                                    "frequency_hz": 1_545_000_000, "channels": [],
                                    "airframes_share_enabled": True, "station_id": "XX-ADL-1"}, temporary)
            self.assertEqual(argv[argv.index("--mode") + 1], "aero-c")
            self.assertIn("driver=rtlsdr,serial=RTL0001", argv)
            self.assertIn("--feed-airframes", argv)

    def test_gates_direct_airframes_feed_to_documented_modes_and_requires_station_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            exe = Path(temporary) / "xng.exe"
            exe.write_bytes(b"marker")
            base = {"decoder_id": "xng", "device_index": "serial:RTL123",
                    "frequency_hz": 131_550_000, "airframes_share_enabled": True,
                    "station_id": "XX-ADL-ACARS1"}
            argv = resolve_decoder({**base, "protocol": "acars"}, temporary)
            self.assertEqual(argv[-2:], ["--station-id", "XX-ADL-ACARS1"])
            self.assertIn("--feed-airframes", argv)
            with self.assertRaisesRegex(RadioDecoderError, "does not document"):
                resolve_decoder({**base, "protocol": "adsb"}, temporary)
            with self.assertRaisesRegex(RadioDecoderError, "station identifier"):
                resolve_decoder({**base, "protocol": "acars", "station_id": "bad id"}, temporary)


if __name__ == "__main__":
    unittest.main()
