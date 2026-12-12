"""Run defensive control regressions mapped to OWASP Top 10:2025, using isolated fixtures."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('tests', 'src', 'work/desktoplibs', 'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
CONTROLS = {
    'A01 Access control': (
        'control.private_loopback_responses_and_safe_serialisation_failure',
        'control.native_settings_errors_and_live_mutation_guard'),
    'A02 Configuration': (
        'flarm.invalid_persisted_settings_fail_closed',
        'responsewatch_feed.no_network_by_default_and_outgoing_body_omits_station_and_flarm'),
    'A03 Supply chain': (
        'radio_decoders.stable_backend_rejects_manifest_identity_or_hash_mismatch',
        'updates.metadata_requires_unique_bounded_exact_repo_installer_and_digest'),
    'A04 Cryptography': (
        'planefinder_tls.default_opener_rejects_untrusted_certificate_before_post',
        'planefinder.disabled_platform_rejects_secret_unless_secure_backend_injected',
        'features.feature_credentials_are_protected_and_not_returned'),
    'A05 Injection': (
        'control.loopback_rejects_invalid_json_before_dispatch',
        'pi24_pages.unsafe_decoder_arguments_are_rejected_before_save'),
    'A06 Design': (
        'control.native_and_http_use_one_operation_lock_without_blocking_status',
        'api_data_control.authenticated_routes_fall_back_and_keep_provider_data_out_of_receiver_outputs'),
    'A07 Authentication': (
        'airframes_control.loopback_api_requires_authentication_and_new_script_is_allowlisted',
        'api_data.removing_credentials_disables_provider_and_forgets_cached_token'),
    'A08 Integrity': (
        'updates.verified_download_reuses_cache_and_rejects_truncation_and_tampering',
        'planefinder.settings_write_failure_restores_the_previous_code'),
    'A09 Logging and alerts': (
        'control.diagnostics_exclude_flarm_tracks_and_tuner_identity',
        'features.webhook_format_disable_redirects_and_redact_failure',
        'planefinder.network_failure_is_redacted_and_retries_with_backoff'),
    'A10 Exceptional conditions': (
        'reception_quality.capture_rotation_disk_failure_and_disabled',
        'responsewatch_feed.provider_failure_and_serialisation_do_not_expose_private_data',
        'control.private_loopback_responses_and_safe_serialisation_failure'),
}


def run() -> int:
    selected: dict[str, unittest.TestCase] = {}
    for control, checks in CONTROLS.items():
        print(control, flush=True)
        for check in checks:
            module, method = check.split('.')
            loader = unittest.TestLoader()
            loader.testNamePatterns = [f'*.test_{method}']
            suite = loader.loadTestsFromName('test_' + module)
            if loader.errors or suite.countTestCases() != 1:
                raise RuntimeError(f'Missing or ambiguous control: {check}. {loader.errors}')
            case = next(case for group in suite for case in group)
            print(' ', case.id(), flush=True)
            selected[case.id()] = case
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(selected.values()))
    return int(not result.wasSuccessful() or bool(result.skipped))


if __name__ == '__main__':
    raise SystemExit(run())
