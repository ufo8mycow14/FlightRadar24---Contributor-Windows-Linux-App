/* Airframes account, decoder sources and contribution controls. */
'use strict';
(function (global, factory) {
  const api = factory(global);
  if (typeof module === 'object' && module.exports) module.exports = api;
  global.AirframesViews = api;
})(typeof window === 'undefined' ? globalThis : window, function (global) {
  const PROTOCOLS = [
    ['adsb', 'ADS-B'], ['uat', 'UAT'], ['acars', 'ACARS'], ['vdl2', 'VDL Mode 2'],
    ['hfdl', 'HFDL'], ['aero', 'Inmarsat Aero'], ['aero_c', 'Inmarsat Aero-C'],
    ['std_c', 'Inmarsat STD-C / EGC'], ['iridium', 'Iridium aviation'], ['ais', 'AIS'],
    ['sarsat', 'COSPAS-SARSAT'], ['dsc', 'Maritime DSC'], ['navtex', 'NAVTEX'],
    ['sonde', 'Weather radiosonde'], ['ads_l', 'ADS-L'], ['atcs', 'Air traffic control data'],
    ['aprs', 'APRS'], ['pocsag', 'POCSAG'], ['eot', 'End-of-train telemetry'],
    ['flex', 'FLEX paging'], ['vdes', 'VHF Data Exchange System'], ['time', 'Time signals'],
    ['dme', 'DME'], ['meshtastic', 'Meshtastic'], ['meshcore', 'MeshCore'],
    ['vor', 'VOR'], ['ils', 'ILS'], ['inmarsat_acars', 'Inmarsat ACARS'],
    ['inmarsat_adsc', 'Inmarsat ADS-C'], ['satdump', 'SatDump'],
  ];
  const SOURCES = [['decoder', 'Managed USB / SDR decoder'], ['tcp', 'Connect to TCP output'],
    ['tcp-listen', 'Accept TCP receiver output'], ['udp', 'Listen for UDP output'],
    ['serial', 'Connect to USB serial output']];
  const PROTOCOL_KEYS = new Set(PROTOCOLS.map(([key]) => key));
  const MAX_MESSAGES = 100;

  function element(doc, tag, text, className) {
    const node = doc.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function option(doc, value, text) {
    const node = element(doc, 'option', text);
    node.value = value;
    return node;
  }

  function finite(value) {
    return typeof value === 'number' && Number.isFinite(value);
  }

  function validSerialPort(value) {
    return /^COM[1-9][0-9]{0,2}$/i.test(value) ||
      /^\/dev\/(?:tty|cu\.)[A-Za-z0-9_.-]{1,80}$/.test(value) ||
      /^\/dev\/serial\/by-(?:id|path)\/[A-Za-z0-9_.:+-]{1,200}$/.test(value);
  }

  function formatTime(value) {
    return finite(value) ? new Date(value * 1000).toLocaleTimeString() : '—';
  }

  function normalizeProfile(value = {}) {
    const profile = {
      id: typeof value.id === 'string' ? value.id : '',
      name: typeof value.name === 'string' ? value.name : '',
      protocol: PROTOCOL_KEYS.has(value.protocol) ? value.protocol : 'acars',
      source: SOURCES.some(([key]) => key === value.source) ? value.source : 'decoder',
      decoder_id: typeof value.decoder_id === 'string' ? value.decoder_id : '',
      device_key: typeof value.device_key === 'string' && /^rtl:[0-9a-f]{64}$/.test(value.device_key) ? value.device_key : null,
      device_index: (Number.isInteger(value.device_index) || typeof value.device_index === 'string') ? value.device_index : null,
      host: typeof value.host === 'string' ? value.host : '127.0.0.1',
      port: value.port === null ? null : Number.isInteger(value.port) ? value.port : 30005,
      frequency_hz: Number.isInteger(value.frequency_hz) ? value.frequency_hz : null,
      sample_rate: Number.isInteger(value.sample_rate) ? value.sample_rate : 2400000,
      gain: finite(value.gain) ? value.gain : -10,
      channels: Array.isArray(value.channels) ? value.channels.filter(Number.isInteger).slice(0, 32) : [],
      station_id: typeof value.station_id === 'string' ? value.station_id : '',
      enabled: value.enabled !== false,
      share: value.share === true,
    };
    if (profile.source === 'serial') {
      profile.serial_port = typeof value.serial_port === 'string' ? value.serial_port : 'COM3';
      profile.baud_rate = Number.isInteger(value.baud_rate) ? value.baud_rate : profile.protocol === 'ais' ? 38400 : 115200;
      if (profile.protocol === 'ais' && value.ais_gps === true) profile.ais_gps = true;
    }
    return profile;
  }

  function messageSummary(row = {}) {
    const summary = {};
    for (const key of ['id', 'profile_id', 'protocol', 'station_id', 'received_at', 'icao', 'mmsi',
      'callsign', 'registration', 'name', 'vessel_name', 'latitude', 'longitude', 'altitude_ft', 'speed',
      'speed_over_ground_knots', 'course_over_ground_deg', 'track', 'flight', 'flight_number', 'route',
      'origin', 'destination', 'type', 'text', 'message_type', 'frequency', 'source']) {
      const value = row[key];
      if ((typeof value === 'string' && value.length <= (key === 'text' ? 4096 : 256)) || finite(value)) summary[key] = value;
    }
    const decoder = row.decoder_data;
    if (decoder && typeof decoder === 'object' && !Array.isArray(decoder)) {
      const safe = {};
      for (const key of ['temp', 'humidity', 'pressure', 'pressure_source', 'dewpoint_c', 'software_version']) {
        const value = decoder[key];
        if ((typeof value === 'string' && value.length <= 128) || finite(value)) safe[key] = value;
      }
      if (Object.keys(safe).length) summary.decoder_data = safe;
    }
    return summary;
  }

  function mount(root, services) {
    if (!root || !services || typeof services.api !== 'function') {
      throw new TypeError('Airframes needs a root element and an API function.');
    }
    const doc = root.ownerDocument;
    const state = {active: false, loaded: false, busy: false, settings: null, data: null, error: '', timer: null};

    const page = element(doc, 'div', undefined, 'airframes-page');
    const heading = element(doc, 'header', undefined, 'airframes-heading');
    const title = element(doc, 'h2', 'Airframes');
    const intro = element(doc, 'p', 'Connect supported radio decoders, contribute their live messages, and add Airframes aircraft details to received aircraft.', 'muted');
    heading.append(title, intro);
    const notice = element(doc, 'p', '', 'airframes-notice');
    notice.setAttribute('role', 'status');
    notice.setAttribute('aria-live', 'polite');

    const account = element(doc, 'section', undefined, 'card airframes-account');
    account.append(element(doc, 'h3', 'Account and data sharing'));
    const description = element(doc, 'p', 'Share eligible live decoder messages with Airframes and enable aircraft lookups when you select a locally received aircraft. Public aircraft information can be looked up without a key; an optional API key provides account access and quota.', 'muted');
    const sharingLabel = element(doc, 'label', undefined, 'check');
    const sharingToggle = element(doc, 'input');
    sharingToggle.type = 'checkbox';
    sharingToggle.id = 'airframes-share';
    sharingLabel.htmlFor = sharingToggle.id;
    sharingLabel.append(sharingToggle, doc.createTextNode(' Share eligible live decoder data with Airframes'));
    const lookupLabel = element(doc, 'label', undefined, 'check');
    const lookupToggle = element(doc, 'input');
    lookupToggle.type = 'checkbox';
    lookupToggle.id = 'airframes-lookup';
    lookupLabel.htmlFor = lookupToggle.id;
    lookupLabel.append(lookupToggle, doc.createTextNode(' Look up Airframes aircraft details on selection'));
    const keyForm = element(doc, 'form', undefined, 'airframes-key-form');
    const keyLabel = element(doc, 'label', 'Optional Airframes API key');
    keyLabel.htmlFor = 'airframes-api-key';
    const keyRow = element(doc, 'div', undefined, 'airframes-key-row');
    const keyInput = element(doc, 'input');
    keyInput.id = 'airframes-api-key';
    keyInput.type = 'password';
    keyInput.autocomplete = 'new-password';
    keyInput.spellcheck = false;
    keyInput.placeholder = 'Optional · paste a key for account access and quota';
    keyInput.maxLength = 512;
    const keySave = element(doc, 'button', 'Save key', 'secondary');
    keySave.type = 'submit';
    const keyClear = element(doc, 'button', 'Remove key', 'text-button');
    keyClear.type = 'button';
    keyRow.append(keyInput, keySave, keyClear);
    const keyState = element(doc, 'p', '', 'muted');
    keyState.id = 'airframes-key-state';
    keyForm.append(keyLabel, keyRow, keyState);
    const accountLinks = element(doc, 'p', undefined, 'airframes-links');
    const dashboard = element(doc, 'a', 'Airframes dashboard');
    dashboard.href = 'https://app.airframes.io/user/dashboard';
    dashboard.target = '_blank';
    dashboard.rel = 'noopener noreferrer';
    const keys = element(doc, 'a', 'API keys');
    keys.href = 'https://app.airframes.io/user/settings/api-keys';
    keys.target = '_blank';
    keys.rel = 'noopener noreferrer';
    const claim = element(doc, 'a', 'Claim or manage your receiver');
    claim.href = 'https://app.airframes.io/myip';
    claim.target = '_blank';
    claim.rel = 'noopener noreferrer';
    const claimHelp = element(doc, 'p', 'After your first live report, open the claim page from the same public internet address as this receiver so Airframes can associate the station with your account.', 'muted');
    accountLinks.append(dashboard, doc.createTextNode(' · '), keys, doc.createTextNode(' · '), claim);
    account.append(description, sharingLabel, lookupLabel, keyForm, accountLinks, claimHelp);

    const sources = element(doc, 'section', undefined, 'card airframes-sources');
    const sourcesHeading = element(doc, 'div', undefined, 'airframes-section-heading');
    sourcesHeading.append(element(doc, 'h3', 'Radio sources'));
    const addProfile = element(doc, 'button', 'Add source', 'secondary');
    addProfile.type = 'button';
    const scanDevices = element(doc, 'button', 'Scan RTL-SDR devices', 'secondary');
    scanDevices.type = 'button';
    const scanSerialPorts = element(doc, 'button', 'Scan USB serial ports', 'secondary');
    scanSerialPorts.type = 'button';
    const sourceActions = element(doc, 'div', undefined, 'airframes-source-actions');
    sourceActions.append(scanDevices, scanSerialPorts, addProfile);
    for (const [title, protocol, source] of [['Add air · ADS-B','adsb','decoder'],['Add sea · AIS','ais','decoder'],['Add AIS serial','ais','serial']]) {
      const add = element(doc, 'button', title, 'secondary');
      add.type = 'button';
      add.addEventListener('click', () => addSource(protocol, source));
      sourceActions.append(add);
    }
    sourcesHeading.append(sourceActions);
    const deviceNote = element(doc, 'p', 'Run up to eight additional sources. Assign a separate device to each decoder. No account is required for local reception.', 'muted');
    const profileList = element(doc, 'div', undefined, 'airframes-profiles');
    const noProfiles = element(doc, 'p', 'No additional radio sources are configured.', 'muted');
    const saveProfiles = element(doc, 'button', 'Save radio sources', 'primary');
    saveProfiles.type = 'button';
    const runButtons = element(doc, 'div', undefined, 'actions');
    const start = element(doc, 'button', 'Start enabled sources', 'secondary');
    start.type = 'button';
    const stop = element(doc, 'button', 'Stop sources', 'secondary');
    stop.type = 'button';
    const overallState = element(doc, 'p', 'Stopped', 'muted');
    overallState.setAttribute('role', 'status');
    runButtons.append(start, stop);
    const uploadState = element(doc, 'p', '', 'airframes-upload-state');
    uploadState.setAttribute('role', 'status');
    sources.append(sourcesHeading, deviceNote, noProfiles, profileList, saveProfiles, runButtons, overallState, uploadState);

    const activity = element(doc, 'section', undefined, 'card airframes-activity');
    activity.append(element(doc, 'h3', 'Recent local radio activity'));
    activity.append(element(doc, 'p', 'These observations were decoded by your local radio sources. Airframes aircraft and query results are attributed separately in their respective sections.', 'muted'));
    const profileStatus = element(doc, 'div', undefined, 'airframes-profile-status');
    const messages = element(doc, 'div', undefined, 'airframes-message-table');
    activity.append(profileStatus, messages);
    const catalogRoot = element(doc, 'div', undefined, 'airframes-catalog-root');

    page.append(heading, notice, account, sources, activity, catalogRoot);
    root.replaceChildren(page);
    const catalog = global.AirframesCatalogViews?.mount
      ? global.AirframesCatalogViews.mount(catalogRoot, {api: services.api})
      : null;

    function setNotice(message, failed = false) {
      notice.textContent = message;
      notice.hidden = !message;
      notice.classList.toggle('error', failed);
    }

    function decoderChoices(profile) {
      const catalog = Array.isArray(state.settings?.catalog) ? state.settings.catalog : [];
      return catalog.filter(item => item.protocol === profile.protocol && item.enabled !== false &&
        typeof (item.decoder_id || item.id) === 'string' && (item.source === 'decoder' || !item.source));
    }

    function networkInputChoices(profile) {
      const catalog = Array.isArray(state.settings?.catalog) ? state.settings.catalog : [];
      return catalog.filter(item => item.protocol === profile.protocol && item.enabled !== false &&
        ['tcp', 'udp'].includes(item.source) && typeof item.id === 'string');
    }

    function sourceChoiceValue(item) {
      return item?.id ? `${item.source}::${item.id}` : item;
    }

    function sourceTransport(value) {
      return String(value).split('::', 1)[0];
    }

    function sourceTemplate(value, profile) {
      const parts = String(value).split('::');
      if (parts.length < 2) return null;
      return networkInputChoices(profile).find(item => item.source === parts[0] && item.id === parts[1]) || null;
    }

    function deviceForSelector(selector) {
      const devices = Array.isArray(state.settings?.devices) ? state.settings.devices : [];
      return devices.find(device => selector.startsWith('rtl:') ? device.device_key === selector :
        selector.startsWith('serial:') ? `serial:${device.serial}` === selector : String(device.index) === selector) || null;
    }

    function uniqueDeviceSerial(device) {
      if (!device || typeof device.serial !== 'string' || !/^[A-Za-z0-9_.:-]{1,96}$/.test(device.serial)) return false;
      return (state.settings?.devices || []).filter(item => item.serial === device.serial).length === 1;
    }

    function selectorForProfile(profile) {
      if (profile.device_key) return profile.device_key;
      if (profile.device_index === null) return '';
      const saved = String(profile.device_index);
      const device = deviceForSelector(saved);
      if (uniqueDeviceSerial(device)) return `serial:${device.serial}`;
      if (state.settings?.stable_key_supported && typeof device?.device_key === 'string' && /^rtl:[0-9a-f]{64}$/.test(device.device_key)) return device.device_key;
      return saved;
    }

    function statusFor(id) {
      const item = (state.data?.status?.profiles || []).find(row => row.id === id);
      if (!item) return 'Stopped';
      const parts = [item.state || (item.connected ? 'Connected' : 'Stopped')];
      if (Number.isInteger(item.received)) parts.push(`${item.received.toLocaleString()} received`);
      if (Number.isInteger(item.accepted)) parts.push(`${item.accepted.toLocaleString()} accepted`);
      if (Number.isInteger(item.rejected)) parts.push(`${item.rejected.toLocaleString()} rejected`);
      if (item.error) parts.push(String(item.error).slice(0, 200));
      return parts.join(' · ');
    }

    function renderProfiles() {
      profileList.replaceChildren();
      const profiles = Array.isArray(state.settings?.profiles) ? state.settings.profiles : [];
      noProfiles.hidden = profiles.length > 0;
      saveProfiles.disabled = state.busy;
      for (const raw of profiles) {
        const profile = normalizeProfile(raw);
        const card = element(doc, 'fieldset', undefined, 'airframes-profile');
        card.dataset.profileId = profile.id;
        card.append(element(doc, 'legend', profile.name || 'Decoder source'));
        const grid = element(doc, 'div', undefined, 'airframes-profile-grid');
        const input = (labelText, control, key) => {
          const label = element(doc, 'label', labelText);
          label.htmlFor = `airframes-${key}-${profile.id}`;
          control.id = label.htmlFor;
          label.append(control);
          grid.append(label);
          return control;
        };
        const name = input('Source name', element(doc, 'input'), 'name');
        name.value = profile.name;
        name.maxLength = 64;
        const protocol = element(doc, 'select');
        for (const [key, text] of PROTOCOLS) protocol.append(option(doc, key, text));
        protocol.value = profile.protocol;
        input('Protocol', protocol, 'protocol');
        const source = element(doc, 'select');
        for (const [key, text] of SOURCES) source.append(option(doc, key, text));
        for (const choice of networkInputChoices(profile)) source.append(option(doc, sourceChoiceValue(choice), choice.label || `${choice.protocol} ${choice.source.toUpperCase()} input`));
        const selectedInput = networkInputChoices(profile).find(choice => choice.source === profile.source &&
          (profile.port === null ? choice.port_required === true :
            (choice.port === undefined || choice.port === profile.port) &&
            (choice.host === undefined || choice.host === profile.host)));
        source.value = selectedInput ? sourceChoiceValue(selectedInput) : profile.source;
        input('Input', source, 'source');
        const decoder = element(doc, 'select');
        const choices = decoderChoices(profile);
        decoder.append(option(doc, '', choices.length ? 'Select an available decoder' : 'No installed decoder available'));
        for (const choice of choices) decoder.append(option(doc, choice.decoder_id || choice.id, choice.label || choice.id));
        decoder.value = profile.decoder_id;
        input('Decoder', decoder, 'decoder');
        const device = element(doc, 'select');
        device.append(option(doc, '', 'Select a receiver'));
        const inventory = Array.isArray(state.settings?.devices) ? state.settings.devices : [];
        for (const dev of inventory) {
          const serialUnique = uniqueDeviceSerial(dev);
          const stableKey = typeof dev.device_key === 'string' && /^rtl:[0-9a-f]{64}$/.test(dev.device_key) && state.settings?.stable_key_supported;
          const selector = serialUnique ? `serial:${dev.serial}` : stableKey ? dev.device_key : '';
          if (selector) {
            const label = (dev.label || dev.FriendlyName || `USB receiver ${String(dev.index ?? selector)}`) +
              (serialUnique ? ' · serial' : ' · stable key');
            device.append(option(doc, String(selector), label));
          }
        }
        const savedDevice = selectorForProfile(profile);
        device.value = savedDevice;
        if (savedDevice && device.value !== savedDevice) {
          const savedOption = option(doc, savedDevice, `Saved receiver selector ${savedDevice}${savedDevice.startsWith('rtl:') && !state.settings?.stable_key_supported ? ' · stable selector unavailable in this build' : /^\d+$/.test(savedDevice) ? ' · index-only selector unavailable in this build' : ''}`);
          if (savedDevice.startsWith('rtl:') && !state.settings?.stable_key_supported || /^\d+$/.test(savedDevice)) savedOption.disabled = true;
          device.append(savedOption);
          device.value = savedDevice;
        }
        input('USB receiver', device, 'device');
        const host = input('Input host or bind address', element(doc, 'input'), 'host');
        host.value = profile.host;
        host.maxLength = 253;
        const frequency = input('Frequency (Hz)', element(doc, 'input'), 'frequency');
        frequency.type = 'number'; frequency.min = '100000'; frequency.max = '2000000000'; frequency.step = '1';
        frequency.value = Number.isInteger(profile.frequency_hz) ? String(profile.frequency_hz) : '';
        const sampleRate = input('Sample rate (samples/s)', element(doc, 'input'), 'sample-rate');
        sampleRate.type = 'number'; sampleRate.min = '250000'; sampleRate.max = '20000000'; sampleRate.step = '1';
        sampleRate.value = Number.isInteger(profile.sample_rate) ? String(profile.sample_rate) : '2400000';
        const gain = input('Gain (dB, −10 automatic)', element(doc, 'input'), 'gain');
        gain.type = 'number'; gain.min = '-10'; gain.max = '60'; gain.step = '0.1';
        gain.value = finite(profile.gain) ? String(profile.gain) : '-10';
        const channels = input('Additional channel frequencies (Hz, comma separated)', element(doc, 'input'), 'channels');
        channels.value = profile.channels.join(', ');
        channels.maxLength = 400;
        channels.placeholder = 'Optional · centre frequency is used when empty';
        const port = input('Input or listening port', element(doc, 'input'), 'port');
        port.type = 'number'; port.min = '1'; port.max = '65535'; port.step = '1'; port.value = profile.port === null ? '' : String(profile.port);
        const serialPort = input('USB serial port', element(doc, 'input'), 'serial-port');
        serialPort.value = profile.serial_port || 'COM3'; serialPort.maxLength = 253; serialPort.placeholder = 'COM3 or /dev/ttyUSB0';
        const serialPortList = element(doc, 'datalist');
        serialPortList.id = `airframes-serial-ports-${profile.id}`;
        serialPort.setAttribute('list', serialPortList.id);
        for (const item of state.settings?.serial_ports || []) {
          if (typeof item.device !== 'string' || !item.device) continue;
          const detected = option(doc, item.device, item.description || item.device);
          serialPortList.append(detected);
        }
        const baudRate = input('Serial speed', element(doc, 'select'), 'baud-rate');
        for (const rate of [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600]) baudRate.append(option(doc, String(rate), `${rate} baud`));
        baudRate.value = String(profile.baud_rate || 115200);
        const stationId = input('Airframes feed ID', element(doc, 'input'), 'station');
        stationId.value = profile.station_id;
        stationId.maxLength = 64;
        stationId.autocomplete = 'off';
        const enabledLabel = element(doc, 'label', undefined, 'check');
        const enabled = element(doc, 'input'); enabled.type = 'checkbox'; enabled.checked = profile.enabled;
        enabledLabel.append(enabled, doc.createTextNode(' Enable this source'));
        const shareLabel = element(doc, 'label', undefined, 'check');
        const share = element(doc, 'input'); share.type = 'checkbox'; share.checked = profile.share;
        shareLabel.append(share, doc.createTextNode(' Share messages from this source'));
        const controls = element(doc, 'div', undefined, 'airframes-profile-controls');
        const gps = element(doc, 'input');
        gps.type = 'checkbox'; gps.checked = !!profile.ais_gps;
        if (profile.protocol === 'ais' && profile.source === 'serial') {
          const gpsLabel = element(doc, 'label', undefined, 'check');
          gpsLabel.append(gps, doc.createTextNode(' Read local GPS fixes (GGA / RMC)'));
          controls.append(gpsLabel);
        }
        const remove = element(doc, 'button', 'Remove', 'text-button'); remove.type = 'button';
        controls.append(enabledLabel, shareLabel, remove);
        const status = element(doc, 'p', statusFor(profile.id), 'airframes-profile-state');
        status.setAttribute('role', 'status');
        card.append(grid, serialPortList, controls, status);
        const values = {name, protocol, source, decoder, device, host, port, serialPort, baudRate, stationId,
          frequency, sampleRate, gain, channels, enabled, share, gps};
        for (const [key, control] of Object.entries(values)) control.dataset.profileField = key;
        card._airframesValues = values;
        protocol.addEventListener('change', () => {
          const drafts = readProfiles(false);
          const draft = drafts.find(item => item.id === profile.id);
          if (!draft) return;
          draft.protocol = protocol.value;
          if (draft.source === 'serial') draft.baud_rate = draft.protocol === 'ais' ? 38400 : 115200;
          draft.decoder_id = '';
          applyModePreset(draft);
          renderProfilesFromDraft(drafts);
        });
        source.addEventListener('change', () => {
          const drafts = readProfiles(false);
          const draft = drafts.find(item => item.id === profile.id);
          if (!draft) return;
          const selectedTemplate = sourceTemplate(source.value, draft);
          draft.source = sourceTransport(source.value);
          if (draft.source === 'serial') draft.baud_rate = draft.protocol === 'ais' ? 38400 : 115200;
          if (selectedTemplate) {
            draft.host = typeof selectedTemplate.host === 'string' ? selectedTemplate.host : '127.0.0.1';
            draft.port = Number.isInteger(selectedTemplate.port) ? selectedTemplate.port : null;
          }
          if (draft.source === 'tcp-listen' && (!Number.isInteger(draft.port) || draft.port === 30005)) draft.port = 49010;
          if (draft.source === 'decoder') { draft.host = '127.0.0.1'; applyModePreset(draft); }
          else draft.decoder_id = null;
          renderProfilesFromDraft(drafts);
        });
        remove.addEventListener('click', () => {
          state.settings.profiles = readProfiles().filter(item => item.id !== profile.id);
          renderProfiles();
        });
        profileList.append(card);
        updateProfileInputs(card);
      }
      if (state.data) renderStatus(state.data);
    }

    function updateProfileInputs(card) {
      const values = card._airframesValues;
      const source = values.source.value;
      const isDecoder = source === 'decoder';
      values.decoder.disabled = !isDecoder || !values.decoder.value && decoderChoices({protocol: values.protocol.value}).length === 0;
      values.device.disabled = !isDecoder;
      values.host.disabled = !['tcp', 'tcp-listen', 'udp'].includes(source);
      values.port.disabled = !['tcp', 'tcp-listen', 'udp'].includes(source);
      values.serialPort.disabled = source !== 'serial';
      values.baudRate.disabled = source !== 'serial';
      if (isDecoder && !values.decoder.value && decoderChoices({protocol: values.protocol.value}).length === 0) {
        const note = element(doc, 'p', 'No installed decoder supports this protocol yet.', 'muted');
        note.dataset.decoderNote = 'true';
        if (!card.querySelector('[data-decoder-note]')) card.append(note);
      } else {
        card.querySelector('[data-decoder-note]')?.remove();
      }
      const choice = decoderChoices({protocol: values.protocol.value}).find(item => (item.decoder_id || item.id) === values.decoder.value);
      let presetNote = card.querySelector('[data-preset-note]');
      if (choice?.preset && typeof choice.preset === 'object') {
        if (!presetNote) { presetNote = element(doc, 'p', undefined, 'muted'); presetNote.dataset.presetNote = 'true'; card.append(presetNote); }
        presetNote.textContent = [choice.preset.label, choice.preset.region, choice.preset.guidance, choice.notes].filter(value => typeof value === 'string' && value.trim()).join(' · ');
      } else presetNote?.remove();
      const networkChoice = sourceTemplate(values.source.value, {protocol: values.protocol.value});
      let inputNote = card.querySelector('[data-input-note]');
      if (networkChoice) {
        if (!inputNote) { inputNote = element(doc, 'p', undefined, 'muted'); inputNote.dataset.inputNote = 'true'; card.append(inputNote); }
        inputNote.textContent = [networkChoice.label, networkChoice.notes,
          networkChoice.port_required ? 'Set the local upstream decoder port before saving.' : ''].filter(value => typeof value === 'string' && value.trim()).join(' · ');
      } else if (values.source.value === 'serial') {
        if (!inputNote) { inputNote = element(doc, 'p', undefined, 'muted'); inputNote.dataset.inputNote = 'true'; card.append(inputNote); }
        inputNote.textContent = 'Reads newline-delimited JSON reports from the USB serial port. AIS profiles also accept NMEA sentences.';
      } else if (values.source.value === 'tcp-listen') {
        if (!inputNote) { inputNote = element(doc, 'p', undefined, 'muted'); inputNote.dataset.inputNote = 'true'; card.append(inputNote); }
        inputNote.textContent = 'Accepts newline-delimited JSON reports from another receiver. AIS profiles also accept NMEA sentences. Keep 127.0.0.1 for local use. Use 0.0.0.0 only when another device must connect over your network.';
      } else inputNote?.remove();
    }

    function applyModePreset(profile) {
      const choice = decoderChoices(profile)[0];
      if (!choice) return profile;
      profile.decoder_id = choice.decoder_id || choice.id;
      const preset = choice.preset;
      if (preset && typeof preset === 'object') {
        if (Number.isInteger(preset.frequency_hz)) profile.frequency_hz = preset.frequency_hz;
        if (Number.isInteger(preset.sample_rate)) profile.sample_rate = preset.sample_rate;
        if (Array.isArray(preset.channels_hz)) profile.channels = preset.channels_hz.filter(Number.isInteger).slice(0, 32);
      }
      return profile;
    }

    function readProfiles(validate = true) {
      const profiles = [...profileList.querySelectorAll('.airframes-profile')].map(card => {
        const v = card._airframesValues;
        const device = v.device.value;
        const rawChannels = v.channels.value.trim();
        const channels = rawChannels ? rawChannels.split(',').map(value => Number(value.trim())) : [];
        if (channels.some(value => !Number.isInteger(value) || value < 100000 || value > 2000000000)) {
          throw new Error('Enter channel frequencies as comma-separated whole numbers from 100000 to 2000000000 Hz.');
        }
        const transport = sourceTransport(v.source.value);
        const sourcePreset = sourceTemplate(v.source.value, {protocol: v.protocol.value});
        if (validate && ['tcp', 'tcp-listen', 'udp'].includes(transport) && v.port.value.trim() === '') throw new Error(`Enter a port for ${v.name.value.trim() || 'each radio source'}.`);
        if (validate && transport === 'serial' && !validSerialPort(v.serialPort.value.trim())) {
          throw new Error('Enter a USB serial device path such as COM3 or /dev/ttyUSB0.');
        }
        return normalizeProfile({
          id: card.dataset.profileId, name: v.name.value.trim(), protocol: v.protocol.value,
          source: transport, decoder_id: transport === 'decoder' ? v.decoder.value || null : null,
          device_key: transport === 'decoder' && device.startsWith('rtl:') ? device : null,
          device_index: transport !== 'decoder' || device === '' ? null : device.startsWith('rtl:')
            ? deviceForSelector(device)?.index ?? null : /^\d+$/.test(device) ? Number(device) : device,
          host: (sourcePreset?.host || v.host.value).trim(),
          port: ['tcp', 'tcp-listen', 'udp'].includes(transport) ? Number(v.port.value) : null,
          ...(transport === 'serial' ? {serial_port: v.serialPort.value.trim(), baud_rate: Number(v.baudRate.value), ais_gps: v.gps.checked} : {}),
          station_id: v.stationId.value.trim(),
          frequency_hz: v.frequency.value === '' ? null : Number(v.frequency.value),
          sample_rate: Number(v.sampleRate.value), gain: Number(v.gain.value),
          channels,
          enabled: v.enabled.checked, share: v.share.checked,
        });
      });
      if (validate) {
        for (const profile of profiles) {
          if (profile.enabled && profile.source === 'decoder' && !decoderChoices(profile).some(item => (item.decoder_id || item.id) === profile.decoder_id)) {
            throw new Error(`Choose an installed decoder for ${profile.name || 'each enabled source'}, or disable that source.`);
          }
          if (profile.enabled && profile.source === 'decoder') {
            const selector = profile.device_key || String(profile.device_index ?? '');
            const device = selector ? deviceForSelector(selector) : null;
            const usableSerial = profile.device_index === `serial:${device?.serial}` && uniqueDeviceSerial(device);
            const usableStableKey = state.settings?.stable_key_supported === true && profile.device_key === device?.device_key;
            if (!usableSerial && !usableStableKey) {
              throw new Error('This build can start a USB decoder only with a unique device serial or an advertised stable RTL key.');
            }
          }
        }
        const claimed = profiles.filter(profile => profile.enabled && profile.source === 'decoder' && profile.device_index !== null);
        const deviceKey = profile => {
          if (profile.device_key) return profile.device_key;
          const selector = String(profile.device_index);
          const match = deviceForSelector(selector);
          return match?.device_key || (typeof match?.serial === 'string' && match.serial ? `serial:${match.serial}` : selector);
        };
        if (new Set(claimed.map(deviceKey)).size !== claimed.length) {
          throw new Error('Each USB receiver can be used by only one enabled decoder source.');
        }
      }
      return profiles;
    }

    function renderProfilesFromDraft(profiles) {
      state.settings.profiles = profiles;
      renderProfiles();
    }

    function renderStatus(data = {}) {
      state.data = data;
      const status = data.status || {};
      overallState.textContent = status.running ? 'Decoder sources are running' : 'Decoder sources are stopped';
      const statuses = Array.isArray(status.profiles) ? status.profiles : [];
      for (const card of profileList.querySelectorAll('.airframes-profile')) {
        const node = card.querySelector('.airframes-profile-state');
        const profileStatus = statuses.find(item => item.id === card.dataset.profileId);
        const parts = [profileStatus?.state || (profileStatus?.connected ? 'Connected' : 'Stopped')];
        if (Number.isInteger(profileStatus?.received)) parts.push(`${profileStatus.received.toLocaleString()} received`);
        if (Number.isInteger(profileStatus?.accepted)) parts.push(`${profileStatus.accepted.toLocaleString()} accepted`);
        if (Number.isInteger(profileStatus?.rejected)) parts.push(`${profileStatus.rejected.toLocaleString()} rejected`);
        if (profileStatus?.error) parts.push(String(profileStatus.error).replace(/[\u0000-\u001f]+/g, ' ').slice(0, 160));
        if (node) node.textContent = parts.join(' · ');
      }
      profileStatus.replaceChildren();
      if (!statuses.length) profileStatus.append(element(doc, 'p', 'No decoder status is available yet.', 'muted'));
      for (const item of statuses) {
        const line = element(doc, 'p');
        const name = String(item.name || item.protocol || 'Radio source').slice(0, 80);
        const values = [item.state || (item.connected ? 'Connected' : 'Stopped')];
        if (Number.isInteger(item.received)) values.push(`${item.received.toLocaleString()} received`);
        if (Number.isInteger(item.accepted)) values.push(`${item.accepted.toLocaleString()} accepted`);
        if (Number.isInteger(item.rejected)) values.push(`${item.rejected.toLocaleString()} rejected`);
        if (item.error) values.push(String(item.error).replace(/[\u0000-\u001f]+/g, ' ').slice(0, 180));
        line.textContent = `${name} · ${values.join(' · ')}`;
        profileStatus.append(line);
      }
      const recent = Array.isArray(status.messages) ? status.messages.map((row, index) => ({row, index}))
        .sort((a, b) => (finite(b.row?.received_at) ? b.row.received_at : -Infinity) -
          (finite(a.row?.received_at) ? a.row.received_at : -Infinity) || a.index - b.index)
        .slice(0, MAX_MESSAGES).map(item => messageSummary(item.row)) : [];
      messages.replaceChildren();
      const sharing = data.sharing || {};
      const upload = [sharing.state || 'Stopped'];
      for (const key of ['sent', 'errors', 'dropped', 'queued']) {
        if (Number.isInteger(sharing[key])) upload.push(`${sharing[key].toLocaleString()} ${key}`);
      }
      const uploadError = sharing.last_error || sharing.error;
      if (uploadError) upload.push(String(uploadError).replace(/[\u0000-\u001f]+/g, ' ').slice(0, 180));
      uploadState.textContent = `Airframes feed · ${upload.join(' · ')}`;
      if (!recent.length) {
        messages.append(element(doc, 'p', 'No live decoder messages have been received.', 'muted'));
        return;
      }
      const table = element(doc, 'table', undefined, 'airframes-message-list');
      const head = element(doc, 'thead');
      const heading = element(doc, 'tr');
      for (const text of ['Received', 'Source', 'Identity', 'Details']) heading.append(element(doc, 'th', text));
      head.append(heading);
      const body = element(doc, 'tbody');
      for (const row of recent) {
        const tr = element(doc, 'tr');
        const identity = row.icao || row.mmsi || row.registration || row.callsign || row.name || row.vessel_name || '—';
        const detailParts = [];
        for (const [key, label] of [['name', 'Name'], ['callsign', 'Callsign'], ['registration', 'Registration'],
          ['type', 'Aircraft/type'], ['route', 'Route'], ['origin', 'Origin'], ['destination', 'Destination'],
          ['latitude', 'Lat'], ['longitude', 'Lon'], ['altitude_ft', 'Alt ft'], ['speed', 'Speed'],
          ['track', 'Track'], ['frequency', 'Frequency'], ['flight', 'Flight'], ['flight_number', 'Flight no.'],
          ['message_type', 'Message']]) {
          const value = row[key];
          if (typeof value === 'string' && value.trim()) detailParts.push(`${label} ${value.trim().slice(0, 80)}`);
          else if (finite(value)) detailParts.push(`${label} ${value}`);
        }
        if (row.protocol === 'sonde' && row.callsign) detailParts.push(`Sonde serial ${row.callsign}`);
        if (row.protocol === 'acars' && row.text) detailParts.push(`Decoded ${String(row.text).slice(0, 1000)}`);
        if (row.protocol === 'ais') {
          if (finite(row.speed_over_ground_knots)) detailParts.push(`SOG ${row.speed_over_ground_knots} kn`);
          if (finite(row.course_over_ground_deg)) detailParts.push(`COG ${row.course_over_ground_deg}°`);
        }
        if (row.decoder_data) for (const [key, label] of [['temp', 'Temp'], ['humidity', 'Humidity'], ['pressure', 'Pressure'], ['dewpoint_c', 'Dewpoint']]) {
          const value = row.decoder_data[key];
          if (typeof value === 'string' || finite(value)) detailParts.push(`${label} ${value}`);
        }
        for (const text of [formatTime(row.received_at), String(row.protocol || '—').toUpperCase(), String(identity).slice(0, 80), detailParts.join(' · ') || 'No decoded position']) {
          tr.append(element(doc, 'td', text));
        }
        body.append(tr);
      }
      table.append(head, body);
      messages.append(table);
    }

    async function load() {
      if (state.busy) return;
      state.busy = true;
      try {
        const knownDevices = Array.isArray(state.settings?.devices) ? state.settings.devices : [];
        const stableKeySupported = state.settings?.stable_key_supported === true;
        const [data, serialPortData] = await Promise.all([
          services.api('airframes'), services.api('airframes/serial-ports').catch(() => ({serial_ports: []})),
        ]);
        state.settings = {
          profiles: Array.isArray(data.profiles) ? data.profiles.map(normalizeProfile) : [],
          catalog: Array.isArray(data.catalog) ? data.catalog : [],
          devices: knownDevices,
          serial_ports: Array.isArray(serialPortData.serial_ports) ? serialPortData.serial_ports : [],
          stable_key_supported: stableKeySupported,
          share_enabled: Boolean(data.settings?.share_enabled),
          lookup_enabled: Boolean(data.settings?.lookup_enabled),
          has_api_key: Boolean(data.settings?.has_api_key),
        };
        deviceNote.textContent = state.settings.devices.length
          ? (state.settings.stable_key_supported
            ? 'Each physical receiver can belong to one active decoder profile. Stable RTL keys identify devices with missing or duplicate USB serials.'
            : 'Each physical receiver can belong to one active decoder profile. Managed USB decoding needs a unique tuner serial on this build.')
          : 'Scan RTL-SDR devices to select an attached tuner. Serial port suggestions are available separately for independent receivers.';
        sharingToggle.checked = state.settings.share_enabled;
        lookupToggle.checked = state.settings.lookup_enabled;
        keyInput.value = '';
        keyState.textContent = state.settings.has_api_key
          ? 'A key is stored securely. It is never displayed here.'
          : 'No key is stored. Public aircraft lookups and catalogue queries remain available.';
        renderProfiles();
        renderStatus(data);
        state.loaded = true;
        setNotice('');
      } catch (error) {
        setNotice(error.message || 'Airframes settings are unavailable.', true);
      } finally {
        state.busy = false;
      }
    }

    async function saveSettings(changes) {
      setNotice('Saving Airframes settings…');
      const data = await services.api('airframes', changes);
      if (data.profiles || data.settings) {
        state.settings = {...state.settings, ...data.settings};
        if (Array.isArray(data.profiles)) state.settings.profiles = data.profiles.map(normalizeProfile);
      }
      if (data.status || data.sharing) renderStatus({status: data.status || state.data?.status,
        sharing: data.sharing || state.data?.sharing});
      setNotice('Airframes settings saved.');
    }

    scanDevices.addEventListener('click', async () => {
      try {
        const result = await services.api('airframes/devices');
        state.settings.devices = Array.isArray(result.devices) ? result.devices : [];
        state.settings.stable_key_supported = result.stable_key_supported === true;
        deviceNote.textContent = state.settings.stable_key_supported
          ? 'Each physical receiver can belong to one active decoder profile. Stable RTL keys identify devices with missing or duplicate USB serials.'
          : 'Each physical receiver can belong to one active decoder profile. Managed USB decoding needs a unique tuner serial on this build.';
        renderProfiles();
        setNotice(result.error || `Found ${state.settings.devices.length} RTL-SDR device(s).`, Boolean(result.error));
      } catch (error) {
        setNotice(`RTL-SDR scan failed. ${String(error.message || error).slice(0, 180)}`, true);
      }
    });
    scanSerialPorts.addEventListener('click', async () => {
      try {
        const result = await services.api('airframes/serial-ports');
        state.settings.serial_ports = Array.isArray(result.serial_ports) ? result.serial_ports : [];
        renderProfiles();
        setNotice(`Found ${state.settings.serial_ports.length} USB serial port(s).`);
      } catch (error) {
        setNotice(`Serial port scan failed. ${String(error.message || error).slice(0, 180)}`, true);
      }
    });
    function addSource(protocol, source) {
      if (!state.settings) return;
      let profiles;
      try { profiles = readProfiles(false); } catch (error) { setNotice(error.message, true); return; }
      if (profiles.length >= 8) { setNotice('All eight source slots are in use.', true); return; }
      const id = global.crypto?.randomUUID?.() || Array.from({length: 32}, () => Math.floor(Math.random() * 16).toString(16)).join('');
      const item = normalizeProfile({id, name:`${protocol.toUpperCase()} ${profiles.length + 1}`, protocol, source, enabled:true, share:false, baud_rate:protocol === 'ais' ? 38400 : 115200});
      profiles.push(source === 'decoder' ? applyModePreset(item) : item);
      renderProfilesFromDraft(profiles);
    }
    addProfile.addEventListener('click', () => addSource('acars','decoder'));
    saveProfiles.addEventListener('click', async () => {
      try {
        await saveSettings({profiles: readProfiles()});
        await load();
      } catch (error) { setNotice(error.message || 'Could not save decoder sources.', true); }
    });
    sharingToggle.addEventListener('change', async () => {
      try { await saveSettings({share_enabled: sharingToggle.checked}); }
      catch (error) { sharingToggle.checked = !sharingToggle.checked; setNotice(error.message, true); }
    });
    lookupToggle.addEventListener('change', async () => {
      try { await saveSettings({lookup_enabled: lookupToggle.checked}); }
      catch (error) { lookupToggle.checked = !lookupToggle.checked; setNotice(error.message, true); }
    });
    keyForm.addEventListener('submit', async event => {
      event.preventDefault();
      const key = keyInput.value.trim();
      if (!key) return;
      keySave.disabled = true;
      try {
        await saveSettings({api_key: key});
        keyInput.value = '';
        keyState.textContent = 'Key stored securely. It will not be shown again.';
        if (state.settings) state.settings.has_api_key = true;
      } catch (error) { setNotice(error.message || 'Could not save the API key.', true); }
      finally { keySave.disabled = false; }
    });
    keyClear.addEventListener('click', async () => {
      keyClear.disabled = true;
      try {
        await saveSettings({api_key: ''});
        keyInput.value = '';
        keyState.textContent = 'No key is stored. Public aircraft lookups and catalogue queries remain available.';
        if (state.settings) state.settings.has_api_key = false;
      } catch (error) { setNotice(error.message || 'Could not remove the API key.', true); }
      finally { keyClear.disabled = false; }
    });
    start.addEventListener('click', async () => {
      start.disabled = true;
      try { renderStatus(await services.api('airframes/start', {})); setNotice('Enabled decoder sources started.'); }
      catch (error) { setNotice(error.message || 'Could not start decoder sources.', true); }
      finally { start.disabled = false; }
    });
    stop.addEventListener('click', async () => {
      stop.disabled = true;
      try { renderStatus(await services.api('airframes/stop', {})); setNotice('Decoder sources stopped.'); }
      catch (error) { setNotice(error.message || 'Could not stop decoder sources.', true); }
      finally { stop.disabled = false; }
    });

    function update(status) {
      if (!state.settings) return;
      renderStatus({status: status?.airframes?.status || status?.airframes || {},
        sharing: status?.airframes?.sharing || {}});
    }

    function setActive(active) {
      state.active = Boolean(active);
      if (!state.active) {
        if (state.timer) clearTimeout(state.timer);
        state.timer = null;
        catalog?.setActive(false);
        return;
      }
      catalog?.setActive(true);
      if (!state.loaded) load();
      if (state.timer) clearTimeout(state.timer);
      const poll = async () => {
        if (!state.active) return;
        try { renderStatus(await services.api('airframes/status')); } catch (_) { /* Keep the last visible state. */ }
        if (state.active) state.timer = setTimeout(poll, 4000);
      };
      poll();
    }

    load();
    return {setActive, update, refresh: load, lookupEnabled: () => state.settings ? Boolean(state.settings.lookup_enabled) : true};
  }

  return {mount, normalizeProfile, messageSummary, formatTime};
});
