(function (global, factory) {
  const apiData = factory(global);
  if (typeof module === 'object' && module.exports) module.exports = apiData;
  else global.ApiData = apiData;
})(typeof globalThis !== 'undefined' ? globalThis : this, function (global) {
'use strict';

const PROVIDERS = ['opensky', 'planefinder', 'flightaware'];
const PROVIDER_TITLES = {opensky: 'OpenSky Network', planefinder: 'Plane Finder', flightaware: 'FlightAware'};
const RESULT_FIELDS = [
  ['icao', 'ICAO'], ['callsign', 'Callsign'], ['latitude', 'Latitude'],
  ['longitude', 'Longitude'], ['altitude', 'Altitude (feet)'],
  ['groundspeed', 'Groundspeed (kt)'], ['track', 'Track'],
  ['origin', 'Origin'], ['destination', 'Destination'],
  ['departure_time', 'Scheduled departure (UTC)'], ['arrival_time', 'Scheduled arrival (UTC)'],
  ['registration', 'Registration'], ['status', 'Status'], ['timestamp', 'Observed (UTC)'],
];

function formatUtc(value) {
  const milliseconds = typeof value === 'number' ? value * 1000 : Date.parse(value);
  const date = new Date(milliseconds);
  if (!Number.isFinite(date.getTime())) return String(value);
  return date.toISOString().replace('T', ' ').replace('.000Z', ' UTC').replace(/Z$/, ' UTC');
}

const DETAIL_LABELS = {
  icao: 'ICAO24 address', ident_icao: 'ICAO flight ident', ident_iata: 'IATA flight ident',
  origin_country: 'Country of registration', fa_flight_id: 'FlightAware flight ID',
  groundspeed: 'Ground speed', true_track: 'True track', baro_altitude_ft: 'Barometric altitude',
  geo_altitude_ft: 'Geometric altitude', velocity_mps: 'Ground speed', vertical_rate_mps: 'Vertical rate',
  filed_altitude: 'Filed altitude', filed_ete: 'Filed runway-to-runway duration',
  filed_altitude_ft: 'Filed altitude', filed_ete_seconds: 'Filed runway-to-runway duration',
  filed_airspeed_knots: 'Filed airspeed', route_distance_miles: 'Planned route distance',
  departure_delay_seconds: 'Departure delay', arrival_delay_seconds: 'Arrival delay',
  route_distance: 'Planned route distance', progress_percent: 'Flight progress',
  gate_origin: 'Departure gate', gate_destination: 'Arrival gate',
  terminal_origin: 'Departure terminal', terminal_destination: 'Arrival terminal',
  timestamp: 'Observation time', time_position: 'Position time', last_contact: 'Last contact',
  departure_time: 'Scheduled departure', arrival_time: 'Scheduled arrival', received_at: 'Retrieved',
  spi: 'Special position identification', sensors: 'Reporting sensors',
};
const EVENT_LABELS = {out: 'gate departure', off: 'runway departure', on: 'runway arrival', in: 'gate arrival'};
const DETAIL_UNITS = {
  altitude: 'ft', baro_altitude_ft: 'ft', geo_altitude_ft: 'ft', filed_altitude_ft: 'ft',
  groundspeed: 'kt', filed_airspeed: 'kt', velocity_mps: 'm/s', vertical_rate_mps: 'm/s',
  vertical_rate: 'ft/min', track: '°', true_track: '°', latitude: '°', longitude: '°',
  progress_percent: '%', route_distance: 'statute mi', filed_ete: 's', arrival_delay: 's', departure_delay: 's',
  route_distance_miles: 'statute mi', filed_airspeed_knots: 'kt', filed_ete_seconds: 's',
  departure_delay_seconds: 's', arrival_delay_seconds: 's',
};

function formatDetailField(path, value) {
  const parts = String(path || 'Value').split(' · ');
  const key = parts.at(-1);
  const event = /^(scheduled|estimated|actual|predicted)_(out|off|on|in)$/.exec(key);
  const plainLabel = item => {
    const words = item.replace(/_/g, ' ').replace(/([a-z])([A-Z])/g, '$1 $2')
      .replace(/\b(icao|iata|id|utc|lid)\b/gi, word => word.toUpperCase());
    return words.charAt(0).toUpperCase() + words.slice(1);
  };
  const label = parts.map((item, index) => index === parts.length - 1 && event
    ? plainLabel(event[1]) + ' ' + EVENT_LABELS[event[2]]
    : DETAIL_LABELS[item] || plainLabel(item)).join(' · ');
  let display = String(value);
  if (event || ['timestamp', 'time_position', 'first_position_time', 'last_contact', 'last_movement', 'last_seen', 'departure_time', 'arrival_time', 'received_at'].includes(key)) {
    display = formatUtc(value);
  } else if (typeof value === 'boolean') {
    display = value ? 'Yes' : 'No';
  } else if (typeof value === 'number' && Number.isFinite(value)) {
    const coordinate = key === 'latitude' || key === 'longitude';
    const number = key === 'filed_altitude' ? value * 100 : value;
    const unit = key === 'filed_altitude' ? 'ft' : DETAIL_UNITS[key];
    display = number.toLocaleString(undefined, {maximumFractionDigits: coordinate ? 6 : 3});
    if (unit) display += (unit === '°' || unit === '%' ? '' : ' ') + unit;
  }
  return {label, value: display};
}

function mount(root, {api, onMessage = () => {}, onInspect}) {
  let current = null;
  let dirty = false;
  let busy = false;
  let lastLoadAt = 0;
  let generation = 0;
  let active = false;
  let loadPromise = null;
  let inspection = 0;
  const renderedResults = new Map();
  let cachedSnapshot;
  const sourceOptions = new Map();

  function element(id) { return root.querySelector(`#${id}`); }
  function providerControl(id, control) {
    if (id === 'planefinder' && (control === 'enabled' || control === 'status'))
      return element(`api-data-planefinder-${control}`);
    return element(`${id}-${control}`);
  }
  function input(id) { return element(id).value; }
  function checked(id) { return element(id).checked; }
  function text(id, value) { element(id).textContent = value; }
  function showMessage(message, error = false) {
    text('api-data-notice', message);
    element('api-data-notice').classList.toggle('error', error);
    element('api-data-notice').hidden = !message;
    if (message) onMessage(message, error);
  }

  function readSettings() {
    const providers = {};
    for (const id of PROVIDERS) {
      const credentials = {};
      if (id === 'opensky') {
        credentials.client_id = input('api-data-opensky-id').trim();
        credentials.client_secret = input('api-data-opensky-secret');
      } else if (id === 'planefinder') {
        credentials.api_key = input('api-data-planefinder-key');
      } else {
        credentials.api_key = input('api-data-flightaware-key');
      }
      const provider = {
        enabled: providerControl(id, 'enabled').checked,
        positions: checked(`${id}-positions-enabled`),
        flights: id !== 'opensky' && checked(`${id}-flights-enabled`),
        daily_limit: Number(input(`${id}-daily-limit`)),
        monthly_limit: Number(input(`${id}-monthly-limit`)),
        min_interval_seconds: Number(input(`${id}-gap`)),
      };
      const hasNewCredential = Object.values(credentials).some(value => value !== '');
      if (hasNewCredential) provider.credentials = credentials;
      providers[id] = provider;
    }
    return {
      bounds: input('api-data-bounds').trim(),
      automatic: checked('api-data-automatic'),
      interval_seconds: Number(input('api-data-interval')),
      providers,
    };
  }

  function fillSettings(settings) {
    current = settings;
    if (!dirty) {
      element('api-data-bounds').value = settings.bounds || '';
      element('api-data-automatic').checked = !!settings.automatic;
      element('api-data-interval').value = String(settings.interval_seconds || 60);
      for (const id of PROVIDERS) {
        const provider = settings.providers?.[id] || {};
        providerControl(id, 'enabled').checked = !!provider.enabled;
        element(`${id}-positions-enabled`).checked = !!provider.positions;
        element(`${id}-daily-limit`).value = String(provider.daily_limit ?? '100');
        element(`${id}-monthly-limit`).value = String(provider.monthly_limit ?? '1000');
        element(`${id}-gap`).value = String(provider.min_interval_seconds ?? 0);
        if (id === 'flightaware') element(`${id}-flights-enabled`).checked = !!provider.flights;
        if (id === 'planefinder') element(`${id}-flights-enabled`).checked = !!provider.flights;
        text(`${id}-usage`, `${provider.used_today ?? 0} today · ${provider.used_month ?? 0} this month`);
        providerControl(id, 'status').textContent = provider.message || (provider.has_credentials ? 'Credentials saved' : 'Credentials not saved');
        element(`${id}-clear-credentials`).disabled = !provider.has_credentials;
      }
    } else {
      for (const id of PROVIDERS) {
        const provider = settings.providers?.[id] || {};
        text(`${id}-usage`, `${provider.used_today ?? 0} today · ${provider.used_month ?? 0} this month`);
        providerControl(id, 'status').textContent = provider.message || (provider.has_credentials ? 'Credentials saved' : 'Credentials not saved');
      }
    }
  }

  function renderRows(snapshot) {
    cachedSnapshot = snapshot;
    for (const kind of ['positions', 'flights']) {
      const retained = snapshot?.by_provider?.[kind] || {};
      const providers = PROVIDERS.filter(id => retained[id]);
      const select = element(`api-data-${kind}-source`);
      if (sourceOptions.get(kind) !== providers.join(',')) {
        const selected = select.value;
        const options = ['', ...providers].map(id => {
          const option = document.createElement('option');
          option.value = id;
          option.textContent = PROVIDER_TITLES[id] || 'Latest request';
          return option;
        });
        select.replaceChildren(...options);
        select.value = providers.includes(selected) ? selected : '';
        sourceOptions.set(kind, providers.join(','));
      }
      select.hidden = providers.length === 0;
      element(`api-data-${kind}-source-label`).hidden = select.hidden;
      const result = retained[select.value] || snapshot?.[kind];
      const body = element(`api-data-${kind}-rows`);
      const status = element(`api-data-${kind}-result-status`);
      const stamp = result?.received_at ? new Date(result.received_at * 1000).toLocaleString() : '';
      status.textContent = [result?.provider ? `Source: ${result.provider}` : '', result?.message || '', stamp].filter(Boolean).join(' · ') || 'No data requested yet.';
      const rows = result?.rows || [];
      const previous = renderedResults.get(kind);
      if (previous && previous.provider === result?.provider && previous.received_at === result?.received_at
          && previous.ids.length === rows.length && rows.every((row, i) => row.row_id && row.row_id === previous.ids[i])) continue;
      renderedResults.set(kind, {provider: result?.provider, received_at: result?.received_at, ids: rows.map(row => row.row_id)});
      body.replaceChildren();
      for (const [index, row] of rows.entries()) {
        const tr = document.createElement('tr');
        for (const [key] of RESULT_FIELDS) {
          const td = document.createElement('td');
          const value = row[key];
          if (key === 'icao' && typeof onInspect === 'function' && row.row_id) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'secondary';
            button.textContent = value || 'View details';
            button.setAttribute('aria-label', 'Open aircraft details for ' + (row.callsign || row.registration || value || 'this flight'));
            const reference = {kind, provider: result.provider, received_at: result.received_at, index, row_id: row.row_id};
            button.addEventListener('click', () => inspect(reference, button));
            td.append(button);
          } else {
            td.textContent = value == null || value === '' ? '—' : ['departure_time', 'arrival_time', 'timestamp'].includes(key) ? formatUtc(value) : typeof value === 'number' ? value.toLocaleString(undefined, {maximumFractionDigits: 2}) : String(value);
          }
          tr.append(td);
        }
        body.append(tr);
      }
      element(`api-data-${kind}-empty`).hidden = !!(result?.rows?.length);
    }
  }

  async function inspect(reference, button) {
    const request = ++inspection;
    button.disabled = true;
    try {
      const detail = await api('api-data/inspect', reference);
      if (!active || request !== inspection || button.isConnected === false) return;
      if (detail?.source !== 'api-data') throw new Error('The selected result is no longer available.');
      onInspect(detail);
    } catch (error) {
      if (active && request === inspection) showMessage(error.message, true);
    } finally {
      button.disabled = false;
    }
  }

  async function load(force = false) {
    if (!active) return current;
    if (!force && Date.now() - lastLoadAt < 5000) return current;
    if (loadPromise) return loadPromise;
    loadPromise = (async () => {
      lastLoadAt = Date.now();
      const requestGeneration = generation;
      const settings = await api('api-data');
      if (!active || requestGeneration !== generation) return current;
      fillSettings(settings);
      const snapshot = await api('api-data/results');
      if (!active || requestGeneration !== generation) return current;
      renderRows(snapshot);
      return settings;
    })();
    try {
      return await loadPromise;
    } finally {
      loadPromise = null;
    }
  }

  async function save() {
    if (busy) return;
    busy = true;
    element('api-data-save').disabled = true;
    try {
      const requestGeneration = generation;
      current = await api('api-data', readSettings());
      if (requestGeneration !== generation) {
        showMessage('Saved settings. Newer edits remain on screen.');
        return;
      }
      dirty = false;
      for (const id of PROVIDERS) {
        if (id === 'opensky') {
          element('api-data-opensky-id').value = '';
          element('api-data-opensky-secret').value = '';
        } else {
          element(`api-data-${id}-key`).value = '';
        }
      }
      fillSettings(current);
      showMessage('API data settings saved.');
    } finally {
      busy = false;
      element('api-data-save').disabled = false;
    }
  }

  async function refresh(kind) {
    if (busy) return;
    const ident = kind === 'flights' ? input('api-data-flight-ident').trim() : '';
    if (kind === 'flights' && !ident) throw new Error('Enter a flight number or aircraft registration.');
    if (dirty) throw new Error('Save API settings before requesting data.');
    busy = true;
    const button = element(`api-data-${kind}-refresh`);
    button.disabled = true;
    try {
      if (!current) await load();
      const requestGeneration = generation;
      if (!active) return;
      if (dirty) throw new Error('Save API settings before requesting data.');
      const hasProvider = PROVIDERS.some(id => {
        const provider = current?.providers?.[id];
        return provider?.enabled && provider[kind];
      });
      if (!hasProvider) throw new Error(`Enable at least one provider for ${kind}.`);
      const provider = input(`api-data-${kind}-route`);
      await api('api-data/refresh', provider ? {kind, ident, provider} : {kind, ident});
      if (!active || requestGeneration !== generation) return;
      const snapshot = await api('api-data/results');
      const settings = await api('api-data');
      if (!active || requestGeneration !== generation) return;
      fillSettings(settings);
      renderRows(snapshot);
      const result = snapshot[kind];
      showMessage(result?.message || 'Data request complete.', !result?.provider && !!result?.message);
    } finally {
      busy = false;
      button.disabled = false;
    }
  }

  async function clearCredentials(id) {
    if (busy) throw new Error('Wait for the current API request to finish.');
    if (dirty) throw new Error('Save or discard API settings before removing credentials.');
    const patch = {providers: {[id]: {credentials: {}}}};
    current = await api('api-data', patch);
    dirty = false;
    fillSettings(current);
    showMessage(`${{opensky: 'OpenSky', planefinder: 'Plane Finder', flightaware: 'FlightAware'}[id]} credentials removed.`);
  }

  root.querySelectorAll('input,select').forEach(node => {
    const markSettingsDirty = () => {
      if (node.id === 'api-data-flight-ident' || /^api-data-(positions|flights)-(source|route)$/.test(node.id)) return;
      dirty = true;
      generation += 1;
    };
    node.addEventListener('input', markSettingsDirty);
    node.addEventListener('change', markSettingsDirty);
  });
  element('api-data-save').addEventListener('click', () => save().catch(error => showMessage(error.message, true)));
  for (const kind of ['positions', 'flights']) {
    element(`api-data-${kind}-source`).addEventListener('change', () => renderRows(cachedSnapshot));
    element(`api-data-${kind}-refresh`).addEventListener('click', () => refresh(kind).catch(error => showMessage(error.message, true)));
  }
  for (const id of PROVIDERS) {
    element(`${id}-clear-credentials`).addEventListener('click', () => clearCredentials(id).catch(error => showMessage(error.message, true)));
  }

  return {
    load, refresh, save, renderRows,
    setActive(value) {
      active = !!value;
      if (!active) {
        generation += 1;
        inspection += 1;
      }
    },
  };
}

return {mount, RESULT_FIELDS, formatUtc, formatDetailField};
});
