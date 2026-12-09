'use strict';

const assert = require('node:assert/strict');
const {merge} = require('../src/frw/web/radarcape-display.js');

const local = [{icao: 'ABCDEF', latitude: 1, callsign: 'LOCAL'}];
const prepared = [
  {icao: 'ABCDEF', source: 'radarcape-http', radarcape_data: {callsign: 'RADAR'}},
  {icao: '123456', source: 'radarcape-http', callsign: 'MLAT1',
    latitude: 51.5, longitude: -0.12, altitude: 30000, groundspeed: 420,
    track: 270, vertical_rate: -500, seen: 10,
    data_source: 'Jetvision MLAT · Radarcape display data'},
  {icao: '654321', source: 'radarcape-http', callsign: 'IDENTITY', seen: null},
];
const rows = merge(local, {display_aircraft: prepared});
assert.equal(rows.length, 3);
assert.equal(rows[0].latitude, 1);
assert.equal(rows[0].radarcape_data.callsign, 'RADAR');
assert.equal(local[0].radarcape_data, undefined);
assert.equal(rows[1].altitude, 30000);
assert.equal(rows[1].groundspeed, 420);
assert.equal(rows[1].data_source, 'Jetvision MLAT · Radarcape display data');
assert.equal(rows[2].seen, null);
