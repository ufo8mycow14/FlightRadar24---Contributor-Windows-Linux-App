import time
import unittest
from types import SimpleNamespace

from frw.aircraft import Aircraft
from frw.aircraft_symbols import aircraft_symbol, firefighting_role, symbol_label
from frw.config import DEFAULT
from frw.control import Controller
from frw.display import aircraft_hover_html


class AircraftSymbolTests(unittest.TestCase):
    def test_responsewatch_roles_are_separate_from_received_categories(self):
        for callsign, role in [('AIROBS1', 'air_observer'), (' htk123 ', 'helitak'),
                              ('FB21', 'firebird'), ('FSP18', 'firespotter'), ('BD8', 'birddog')]:
            row = {'callsign': callsign}
            self.assertEqual(firefighting_role(row), role)
            self.assertEqual(aircraft_symbol(row), 'unknown')
        for callsign in ['JST230', 'FB', 'FB1234', 'BDX', '']:
            self.assertIsNone(firefighting_role({'callsign': callsign}))
        self.assertEqual(firefighting_role({'callsign': 'FB1', 'firefighting_role': 'helitak'}), 'helitak')
        self.assertIsNone(firefighting_role({'firefighting_role': []}))

    def test_status_projects_aircraft_key_for_live_and_radarcape_display_rows(self):
        rows = [{'icao': 'ABC123', 'callsign': 'HTK12', 'category_typecode': 4, 'category': 1,
                 'squawk': '7700', 'altitude': 900, 'vertical_rate': -900}]
        radar_rows = [{'icao': 'DEF456', 'callsign': 'BD14', 'on_ground': True}]
        receiver = SimpleNamespace(settings=SimpleNamespace(value={}),
            activity=SimpleNamespace(settings=SimpleNamespace(value={})),
            snapshot=lambda: {'aircraft': rows, 'radarcape': {'display_aircraft': radar_rows}})
        controller = Controller(receiver, lambda: None)
        key = controller.execute('/api/aircraft-key').data
        self.assertEqual(len(key['symbols']), 16)
        self.assertEqual(len(key['roles']), 5)
        self.assertEqual(key['roles']['helitak']['symbol'], 'helicopter')
        status = controller.execute('/api/status').data
        aircraft = status['aircraft'][0]
        self.assertEqual(aircraft['symbol'], 'light')
        self.assertEqual(aircraft['firefighting_role'], 'helitak')
        self.assertTrue(aircraft['map_emergency'])
        self.assertEqual(aircraft['flow'], 'arrival')
        surface = status['radarcape']['display_aircraft'][0]
        self.assertEqual((surface['symbol'], surface['firefighting_role'], surface['flow']),
                         ('unknown', 'birddog', 'ground'))
        self.assertIn('HELITAK', aircraft_hover_html(aircraft, {}))
        self.assertNotIn('firefighting_role', rows[0])
        self.assertNotIn('symbol', radar_rows[0])

    def test_category_set_disambiguates_rotorcraft_from_space_and_obstacle(self):
        for tc, expected in ((4, 'helicopter'), (3, 'space'), (2, 'obstacle'), (1, 'unknown')):
            self.assertEqual(aircraft_symbol({'category': 7, 'category_typecode': tc}), expected)

    def test_incomplete_reserved_and_untrusted_hints_stay_unknown(self):
        for row in ({}, {'category': 7}, {'category': 7, 'typecode': 4},
                    {'category': 0, 'category_typecode': 4},
                    {'category': 5, 'category_typecode': 3},
                    {'category': 2, 'category_typecode': 2},
                    {'category': True, 'category_typecode': 4},
                    {'category': '7', 'category_typecode': '4'},
                    {'callsign': 'HELI123', 'wake_vortex': 'Rotorcraft', 'groundspeed': 70},
                    {'on_ground': True}):
            self.assertEqual(aircraft_symbol(row), 'unknown', row)

    def test_live_identity_survives_other_typecodes_and_expires(self):
        aircraft = Aircraft(dict(DEFAULT))
        now = time.time()
        aircraft._update('A00001', {'df':17,'typecode':4,'category':7,'wake_vortex':'Rotorcraft'}, now)
        aircraft._update('A00001', {'df':17,'typecode':19,'subtype':1,'groundspeed':90}, now+1)
        self.assertEqual(aircraft_symbol(aircraft._view(aircraft.rows['A00001'], now+2)), 'helicopter')
        self.assertEqual(aircraft_symbol(aircraft._view(aircraft.rows['A00001'], now+301)), 'unknown')
        aircraft._update('A00001', {'df':17,'typecode':4,'category':0}, now+302)
        self.assertEqual(aircraft_symbol(aircraft._view(aircraft.rows['A00001'], now+302)), 'unknown')

    def test_hover_names_category_without_inventing_a_model(self):
        row = {'icao':'A00001','category':7,'category_typecode':4}
        text = aircraft_hover_html(row,{})
        self.assertIn('Map symbol', text)
        self.assertIn('Helicopter / rotorcraft', text)
        self.assertEqual(symbol_label({}), 'Unknown category')


if __name__ == '__main__':
    unittest.main()
