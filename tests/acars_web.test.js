'use strict';

const assert = require('node:assert/strict');
const Acars = require('../src/frw/web/acars.js');

assert.equal(Acars.validIcao('a00001'), 'A00001');
assert.equal(Acars.validIcao('A0001Z'), '');
assert.equal(Acars.validIcao(''), '');
assert.equal(Acars.timestampMs(1_800_000_000), 1_800_000_000_000);
assert.equal(Acars.timestampMs(1_800_000_000_000), 1_800_000_000_000);
assert.equal(Acars.timestampMs('2027-01-01T00:00:00Z'), Date.parse('2027-01-01T00:00:00Z'));
assert.equal(Acars.timestampMs('invalid'), null);
assert.equal(Acars.utcLabel('2027-01-01T00:00:00Z'), '2027-01-01 00:00:00 UTC');
assert.equal(Acars.utcLabel(Number.MAX_VALUE), 'Time unavailable');
const displayTime = Acars.messageTime({ timestamp: 1_800_000_000, received_at: 1_800_000_010 });
assert.equal(displayTime.label, '08:00:00 UTC');
assert.match(displayTime.tooltip, /Decoded UTC 2027-01-15 08:00:00 UTC/);
assert.match(displayTime.tooltip, /Received UTC 2027-01-15 08:00:10 UTC/);
assert.equal(displayTime.label.includes('UTC UTC'), false);
const originalText = '   2002  99/DS KJFK';
assert.equal(Acars.messageBody({ text: originalText }), originalText);
assert.equal(Acars.messageBody({ text: '' }), 'No decoded message text provided.');
assert.equal(Acars.protocolLabel({ protocol_name: 'VDL Mode 2', protocol: 'vdl2' }), 'VDL Mode 2');
assert.equal(Acars.protocolLabel({ protocol: 'acars' }), 'ACARS');
const emptyFeedStatus = Acars.feedStatus({
  available: true,
  total: 0,
  sources: [{ name: 'USB decoder', state: 'stopped' }, { name: 'TCP link', state: 'listening' }],
}, 0);
assert.match(emptyFeedStatus, /1 stopped/);
assert.match(emptyFeedStatus, /1 listening/);
assert.doesNotMatch(emptyFeedStatus, /^Listening on/);
assert.equal(Acars.feedStatus({ available: true, total: 0, sources: [] }, 0), 'Waiting for messages');
const oldMessages = [{ id: 'source:old' }, { id: 'source:new' }];
assert.deepEqual(Acars.dismissOldMessages(oldMessages, new Set(['source:old'])), [oldMessages[1]]);

console.log('ACARS web feed identity and UTC formatting checks passed.');
