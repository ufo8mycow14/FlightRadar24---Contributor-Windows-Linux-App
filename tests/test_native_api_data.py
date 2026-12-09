import os
import unittest
import tempfile

from PySide6.QtWidgets import QApplication, QScrollArea

from frw.api_data import ApiDataService
from frw.native_api_data import ApiDataDialog, PROVIDERS


class NativeApiDataDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_open_exact_flight_result_without_icao_and_keep_draft(self):
        snapshot = {'flights': {'provider': 'flightaware', 'received_at': 1770000000, 'rows': [
            {'row_id': 'first', 'callsign': 'QF123', 'origin': 'YSSY'},
            {'row_id': 'second', 'callsign': 'QF123', 'origin': 'YMML'},
        ]}}
        requests = []
        detail = {'source': 'api-data', 'callsign': 'QF123', 'origin': 'YMML'}

        def invoke(path, data, callback):
            requests.append((path, data))
            if path == '/api/api-data/inspect':
                callback(detail, None)
            else:
                callback(self._settings() if path == '/api/api-data' else snapshot, None)

        dialog = ApiDataDialog(invoke)
        self.addCleanup(dialog.reject)
        dialog.show()
        dialog.kind.setCurrentIndex(dialog.kind.findData('flights'))
        dialog.table.sortItems(7)
        target = next(i for i in range(2) if dialog.table.item(i, 7).text() == 'YMML')
        dialog.table.selectRow(target)
        dialog._loaded_results(snapshot, None)
        self.assertTrue(dialog.inspect.isEnabled())
        selected = []
        dialog.inspectResultRequested.connect(selected.append)
        dialog.daily_limits['flightaware'].setValue(11)
        dialog.inspect.click()
        self.assertEqual(requests[-1], ('/api/api-data/inspect', {
            'kind': 'flights', 'provider': 'flightaware', 'received_at': 1770000000,
            'index': 1, 'row_id': 'second'}))
        self.assertEqual(selected, [detail])
        self.assertFalse(dialog.isVisible())
        dialog.open()
        self.assertEqual(dialog.daily_limits['flightaware'].value(), 11)
        alternate = {**snapshot['flights'], 'provider': 'planefinder',
                     'rows': [{'row_id': 'pf-flight', 'callsign': 'QF123'}]}
        dialog._loaded_results({**snapshot, 'by_provider': {'flights': {
            'flightaware': snapshot['flights'], 'planefinder': alternate}}}, None)
        dialog.result_source.setCurrentIndex(dialog.result_source.findData('planefinder'))
        dialog.table.selectRow(0)
        dialog.inspect.click()
        self.assertEqual(requests[-1][1]['row_id'], 'pf-flight')
        self.assertEqual(requests[-1][1]['provider'], 'planefinder')

    @staticmethod
    def _settings():
        providers = {}
        for provider in PROVIDERS:
            providers[provider] = {
                'enabled': False, 'positions': True,
                'flights': provider in ('flightaware', 'planefinder'),
                'daily_limit': 100, 'monthly_limit': 1000,
                'has_credentials': provider != 'opensky',
                'used_today': 2, 'used_month': 7,
                'message': 'Ready', 'retry_at': 0,
            }
        return {'bounds': '-38,-39,144,145', 'interval_seconds': 60,
                'automatic': False, 'providers': providers}

    def test_credentials_are_never_loaded_into_fields_and_provider_status_is_visible(self):
        requests = []

        def invoke(path, data, callback):
            requests.append((path, data))
            if path == '/api/api-data':
                callback(self._settings(), None)
            else:
                callback({'positions': {}, 'flights': {}}, None)

        dialog = ApiDataDialog(invoke)
        self.assertEqual(len(requests), 2)
        self.assertTrue(all(field.text() == '' for field in dialog.credential_fields.values()))
        self.assertTrue(dialog.provider_checks['planefinder'].isEnabled())
        self.assertIn('2 calls today', dialog.provider_status['opensky'].text())
        self.assertFalse(dialog.ident.isEnabled())
        dialog.kind.setCurrentIndex(dialog.kind.findData('flights'))
        self.assertTrue(dialog.ident.isEnabled())
        dialog.reject()

    def test_save_sends_only_entered_secrets_as_nested_write_only_credentials(self):
        requests = []

        def invoke(path, data, callback):
            requests.append((path, data))
            if path == '/api/api-data':
                callback(self._settings(), None)

        dialog = ApiDataDialog(invoke)
        dialog.automatic.setChecked(True)
        dialog.provider_checks['flightaware'].setChecked(True)
        dialog.credential_fields['flightaware_api_key'].setText('example-key')
        dialog._save()
        path, payload = requests[-1]
        self.assertEqual(path, '/api/api-data')
        self.assertEqual(payload['bounds'], '-38,-39,144,145')
        self.assertEqual(payload['providers']['flightaware']['credentials'], {'api_key': 'example-key'})
        self.assertNotIn('credentials', payload)
        self.assertEqual(dialog.credential_fields['flightaware_api_key'].text(), '')
        dialog.reject()

    def test_remove_credentials_uses_empty_provider_credentials(self):
        requests = []

        def invoke(path, data, callback):
            requests.append((path, data))
            if path == '/api/api-data':
                callback(self._settings(), None)

        dialog = ApiDataDialog(invoke)
        dialog.remove_credentials['flightaware'].setChecked(True)
        dialog._save()
        payload = requests[-1][1]
        self.assertEqual(payload['providers']['flightaware']['credentials'], {})
        self.assertNotIn('credentials', payload['providers']['opensky'])
        self.assertNotIn('credentials', payload['providers']['planefinder'])
        dialog.reject()

    @unittest.skipUnless(os.name == 'nt', 'Saved API keys use Windows DPAPI')
    def test_flight_lookup_save_reopen_and_credential_removal(self):
        class ProviderFixture:
            def __init__(self):
                self.calls = []

            def fetch(self, provider, kind, *, bounds, ident, credentials):
                self.calls.append((provider, kind, bounds, ident, credentials))
                return ([{
                    'icao': '7C6B20', 'callsign': ident, 'origin': 'ADL',
                    'destination': 'MEL', 'registration': 'VH-ABC',
                    'departure_time': '2026-12-07T03:00:00Z',
                    'arrival_time': '2026-12-07T04:10:00Z',
                    'status': 'En route',
                }], None)

        with tempfile.TemporaryDirectory() as directory:
            provider = ProviderFixture()
            service = ApiDataService(directory, providers=provider, clock=lambda: 1796600000)

            def invoke(path, data, callback):
                if path == '/api/api-data':
                    callback(service.configure(data) if data is not None else service.settings(), None)
                elif path == '/api/api-data/results':
                    callback(service.snapshot(), None)
                elif path == '/api/api-data/refresh':
                    callback(service.refresh(data['kind'], data.get('ident', '')), None)
                else:
                    callback(None, RuntimeError('Unexpected API route'))

            first = ApiDataDialog(invoke)
            first.use_bounds.setChecked(True)
            for key, value in zip(('north', 'south', 'west', 'east'), (-38, -39, 144, 145)):
                first.bounds[key].setValue(value)
            first.provider_checks['flightaware'].setChecked(True)
            first.dataset_checks['flightaware']['flights'].setChecked(True)
            first.credential_fields['flightaware_api_key'].setText('fixture-key')
            first._save()
            self.assertTrue(service.settings()['providers']['flightaware']['has_credentials'])
            self.assertEqual(service.settings()['providers']['flightaware']['enabled'], True)
            first.accept()

            reopened = ApiDataDialog(invoke)
            self.assertTrue(reopened.provider_checks['flightaware'].isChecked())
            self.assertTrue(reopened.dataset_checks['flightaware']['flights'].isChecked())
            self.assertTrue(reopened.provider_status['flightaware'].text().startswith('Credentials saved'))
            self.assertEqual(reopened.credential_fields['flightaware_api_key'].text(), '')
            reopened.kind.setCurrentIndex(reopened.kind.findData('flights'))
            reopened.ident.setText('QFA12')
            reopened._request_data()
            self.assertEqual(provider.calls, [(
                'flightaware', 'flights', '-38,-39,144,145', 'QFA12',
                {'api_key': 'fixture-key'},
            )])
            self.assertEqual(reopened.table.rowCount(), 1)
            self.assertEqual(reopened.table.item(0, 11).text(), '2026-12-07T03:00:00Z')
            self.assertEqual(reopened.table.item(0, 12).text(), '2026-12-07T04:10:00Z')
            reopened.remove_credentials['flightaware'].setChecked(True)
            reopened._save()
            self.assertFalse(service.settings()['providers']['flightaware']['has_credentials'])
            self.assertFalse(service.settings()['providers']['flightaware']['enabled'])
            reopened.accept()

            after_removal = ApiDataDialog(invoke)
            self.assertFalse(after_removal.provider_checks['flightaware'].isChecked())
            self.assertIn('Credentials not saved', after_removal.provider_status['flightaware'].text())
            self.assertEqual(after_removal.credential_fields['flightaware_api_key'].text(), '')
            after_removal.reject()
            service.close()

    def test_flight_lookup_requires_a_callsign_and_does_not_request_automatically(self):
        requests = []

        def invoke(path, data, callback):
            requests.append((path, data))
            if path == '/api/api-data':
                callback(self._settings(), None)
            elif path == '/api/api-data/results':
                callback({'positions': {}, 'flights': {}}, None)
            elif path == '/api/api-data/refresh':
                callback(data, None)

        dialog = ApiDataDialog(invoke)
        self.assertFalse(any(path == '/api/api-data/refresh' for path, _ in requests))
        dialog.kind.setCurrentIndex(dialog.kind.findData('flights'))
        dialog._request_data()
        self.assertFalse(any(path == '/api/api-data/refresh' for path, _ in requests))
        dialog.ident.setText('QFA12')
        dialog._request_data()
        self.assertIn(('/api/api-data/refresh', {'kind': 'flights', 'ident': 'QFA12'}), requests)
        dialog.kind.setCurrentIndex(dialog.kind.findData('positions'))
        dialog._request_data()
        self.assertIn(('/api/api-data/refresh', {'kind': 'positions', 'ident': ''}), requests)
        dialog.reject()

    def test_layout_scrolls_and_map_bounds_reject_date_line_crossing(self):
        settings = self._settings()
        settings['bounds'] = ''

        def invoke(path, data, callback):
            callback(settings if path == '/api/api-data' else {'positions': {}, 'flights': {}}, None)

        dialog = ApiDataDialog(invoke, bounds_provider=lambda: (10, -10, 170, -170))
        scroll = dialog.findChild(QScrollArea)
        self.assertIsNotNone(scroll)
        self.assertFalse(dialog.use_bounds.isChecked())
        self.assertTrue(all(not control.isEnabled() for control in dialog.bounds.values()))
        self.assertFalse(dialog.dataset_checks['opensky']['flights'].isEnabled())
        dialog._use_map_bounds()
        self.assertFalse(dialog.use_bounds.isChecked())
        self.assertIn('crosses the date line', dialog.results_status.text())

        dialog.bounds_provider = lambda: (-38, -39, 144, 145)
        dialog._use_map_bounds()
        self.assertTrue(dialog.use_bounds.isChecked())
        self.assertEqual(dialog.bounds['west'].value(), 144)
        dialog.show()
        self.app.processEvents()
        self.assertLessEqual(dialog.height(), dialog.screen().availableGeometry().height())
        dialog.reject()

    def test_live_status_poll_keeps_unsaved_settings_draft(self):
        settings = self._settings()
        requests = []

        def invoke(path, data, callback):
            requests.append((path, data))
            callback(settings if path == '/api/api-data' else {'positions': {}, 'flights': {}}, None)

        dialog = ApiDataDialog(invoke)
        dialog.provider_checks['flightaware'].setChecked(True)
        dialog.daily_limits['flightaware'].setValue(9)
        before = len(requests)
        dialog._refresh_live_status()
        self.assertEqual(dialog.provider_checks['flightaware'].isChecked(), True)
        self.assertEqual(dialog.daily_limits['flightaware'].value(), 9)
        self.assertEqual(requests[before:], [('/api/api-data', None),
                                              ('/api/api-data/results', None)])
        dialog.reject()


if __name__ == '__main__':
    unittest.main()
