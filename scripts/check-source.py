"""Run source-only tests without native/vendor payloads or external destinations."""
from pathlib import Path
import os
import sys
import unittest

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root/'tests'), str(root/'src'), str(root/'work/desktoplibs'), str(root/'work/applibs')]
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
names = ['test_pi24_config', 'test_pi24_pages', 'test_app_icon', 'test_fr24_api', 'test_fr24_catalog', 'test_fr24_display', 'test_fr24_isolation', 'test_native_fr24',
         'test_aircraft_details', 'test_aircraft_symbols', 'test_airport_paths_weather_layers', 'test_conflicts', 'test_control', 'test_display', 'test_desktop', 'test_features',
         'test_instance', 'test_launcher', 'test_updates', 'test_native_updates', 'test_waypoints', 'test_native_details', 'test_native_features',
         'test_native_map', 'test_native_pages', 'test_platform_support', 'test_received_data_coverage', 'test_reception_quality', 'test_release_0110', 'test_release_0120', 'test_runtime_recovery', 'test_support']
names += ['test_planefinder', 'test_planefinder_registration', 'test_planefinder_code_creation', 'test_planefinder_transport',
          'test_planefinder_display', 'test_planefinder_ui', 'test_planefinder_integration', 'test_planefinder_tls']
names += ['test_contributor_stream', 'test_contributor_ui']
names += ['test_api_data', 'test_api_data_providers', 'test_api_data_planefinder',
          'test_api_data_control', 'test_native_api_data']
names += ['test_desktop_detached_details', 'test_native_detail_layout', 'test_selected_api_details_flow']
names += ['test_airframes_catalog', 'test_airframes_control', 'test_airframes_lookup',
          'test_airframes_service', 'test_airframes_upload', 'test_native_airframes',
          'test_radio_decoders', 'test_radio_sources', 'test_datalink_reports', 'test_acars_feed',
          'test_ais_reports', 'test_marine_exchange', 'test_native_marine', 'test_ship_alerts', 'test_sonde_reports']
names += ['test_aircraft_photos', 'test_receiver_metrics', 'test_receiver_hardware',
          'test_native_receiver_performance', 'test_native_receiver_views', 'test_native_receiver_dialog',
          'test_native_acars', 'test_native_aircraft_columns', 'test_native_workspace_pages',
          'test_native_panel_menu']
names += ['test_radarcape', 'test_radarcape_display', 'test_radarcape_runtime', 'test_responsewatch_feed']
names += sorted(path.stem for path in (root/'tests').glob('test_flarm*.py')
                if path.stem not in ('test_flarm_helper_cli', 'test_flarm_end_to_end'))
result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
raise SystemExit(not result.wasSuccessful())
