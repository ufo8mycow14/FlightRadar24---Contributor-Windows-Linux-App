'use strict';

/* Local received ACARS messages for the live workspace and detachable panels. */
const FrwAcars = (() => {
  const MAX_VISIBLE = 100;
  const TESTS_KEY = 'frw-acars-hide-link-tests';
  const FILTER_KEY = 'frw-acars-filters';
  const DISMISSED_KEY = 'frw-acars-dismissed-messages';
  let root = null;
  let items = new Map();
  let suppressedIds = new Set();
  let latest = null;
  let error = '';
  let selectAircraft = null;

  function text(value) {
    return typeof value === 'string' ? value.trim() : '';
  }

  function timestampMs(value) {
    if (typeof value === 'number' && Number.isFinite(value)) {
      return value < 100000000000 ? value * 1000 : value;
    }
    const parsed = Date.parse(value);
    return Number.isFinite(parsed) ? parsed : null;
  }

  function utcLabel(value) {
    const ms = timestampMs(value);
    if (ms === null) return 'Time unavailable';
    const date = new Date(ms);
    if (!Number.isFinite(date.getTime())) return 'Time unavailable';
    return date.toISOString().replace('T', ' ').replace(/\.\d{3}Z$/, ' UTC');
  }

  function utcClock(value) {
    const ms = timestampMs(value);
    if (ms === null) return '';
    const date = new Date(ms);
    return Number.isFinite(date.getTime())
      ? date.toISOString().slice(11, 19) + ' UTC' : '';
  }

  function messageTime(message) {
    const decodedMs = timestampMs(message.timestamp);
    const receivedMs = timestampMs(message.received_at);
    const displayValue = decodedMs !== null ? message.timestamp : message.received_at;
    const displayMs = decodedMs !== null ? decodedMs : receivedMs;
    const label = decodedMs !== null
      ? utcClock(message.timestamp)
      : receivedMs !== null ? `Received ${utcClock(message.received_at)}` : 'Time unavailable';
    const tooltip = [
      decodedMs !== null ? `Decoded UTC ${utcLabel(message.timestamp)}` : '',
      receivedMs !== null ? `Received UTC ${utcLabel(message.received_at)}` : '',
    ].filter(Boolean).join(' · ');
    const date = displayMs === null ? null : new Date(displayMs);
    return {
      label,
      tooltip,
      datetime: date && Number.isFinite(date.getTime()) ? date.toISOString() : '',
    };
  }

  function messageBody(message) {
    return typeof message.text === 'string' && message.text.length
      ? message.text : 'No decoded message text provided.';
  }

  function dismissOldMessages(messages, dismissedIds) {
    return messages.filter(message => message && !dismissedIds.has(text(message.id)));
  }

  function validIcao(value) {
    const icao = text(value).toUpperCase();
    return /^[0-9A-F]{6}$/.test(icao) ? icao : '';
  }

  function protocolLabel(message) {
    return text(message.protocol_name) || text(message.protocol).toUpperCase() || 'ACARS';
  }

  function rowLabel(message) {
    return [message.source_name, protocolLabel(message), message.direction, message.label,
      message.callsign, message.registration, message.flight_number, message.icao, message.text]
      .map(text).filter(Boolean).join(' ').toLowerCase();
  }

  function shouldShow(message, options) {
    if (options.hideTests && message.link_test === true) return false;
    if (options.protocol && text(message.protocol).toLowerCase() !== options.protocol) return false;
    return !options.search || rowLabel(message).includes(options.search);
  }

  function nodes() {
    if (!root) return null;
    return {
      status: root.querySelector('#acars-feed-status'),
      sourceStatus: root.querySelector('#acars-source-status'),
      search: root.querySelector('#acars-filter'),
      protocol: root.querySelector('#acars-protocol-filter'),
      hideTests: root.querySelector('#acars-hide-test-input'),
      list: root.querySelector('#acars-messages'),
    };
  }

  function createCard(message) {
    const doc = root.ownerDocument;
    const article = doc.createElement('div');
    article.className = 'acars-message';
    article.setAttribute('role', 'listitem');
    article.dataset.messageId = message.id;

    const header = doc.createElement('header');
    header.className = 'acars-message-header';
    const identity = doc.createElement('div');
    identity.className = 'acars-message-identity';
    const title = doc.createElement('strong');
    title.dataset.field = 'identity';
    const meta = doc.createElement('span');
    meta.className = 'acars-message-meta';
    meta.dataset.field = 'meta';
    const time = doc.createElement('time');
    time.dataset.field = 'time';
    identity.append(title, meta);
    header.append(identity, time);

    const direction = doc.createElement('p');
    direction.className = 'acars-message-direction';
    direction.dataset.field = 'direction';
    const summary = doc.createElement('p');
    summary.className = 'acars-message-summary';
    summary.dataset.field = 'summary';
    const body = doc.createElement('p');
    body.className = 'acars-message-text';
    body.dataset.field = 'text';
    article.append(header, direction, summary, body);
    article._acarsFields = { title, meta, time, direction, summary, body };
    return article;
  }

  function setField(node, value) {
    if (node.textContent !== value) node.textContent = value;
  }

  function updateCard(article, message) {
    const fields = article._acarsFields;
    const icao = validIcao(message.icao);
    const callsign = text(message.callsign) || text(message.registration) || text(message.flight_number);
    const title = callsign ? `${callsign}${icao ? ` · ${icao}` : ''}` : icao || 'Aircraft not identified';
    setField(fields.title, title);
    setField(fields.meta, [text(message.source_name), protocolLabel(message), text(message.label)]
      .filter(Boolean).join(' · '));
    const time = messageTime(message);
    setField(fields.time, time.label);
    if (fields.time.title !== time.tooltip) fields.time.title = time.tooltip;
    fields.time.dateTime = time.datetime;
    setField(fields.direction, text(message.direction) || 'Direction not reported');
    setField(fields.summary, text(message.summary));
    fields.summary.hidden = !text(message.summary);
    setField(fields.body, messageBody(message));
    article.dataset.icao = icao;
    article.classList.toggle('is-link-test', message.link_test === true);
    fields.title.classList.toggle('acars-aircraft-link', Boolean(icao && selectAircraft));
    fields.title.setAttribute('aria-label', icao && selectAircraft ? `Select aircraft ${icao}` : title);
    fields.title.setAttribute('role', icao && selectAircraft ? 'button' : 'heading');
    fields.title.tabIndex = icao && selectAircraft ? 0 : -1;
  }

  function currentOptions() {
    const el = nodes();
    return {
      hideTests: el?.hideTests ? el.hideTests.checked : localStorage.getItem(TESTS_KEY) !== 'false',
      protocol: el?.protocol?.value?.toLowerCase() || '',
      search: el?.search?.value?.trim().toLowerCase() || '',
    };
  }

  function savedFilters() {
    try { return JSON.parse(localStorage.getItem(FILTER_KEY) || '{}'); } catch (_) { return {}; }
  }

  function feedStatus(feed, visibleCount, errorMessage = '') {
    if (errorMessage) return `ACARS feed unavailable. ${errorMessage}`;
    if (!feed?.available) return 'No ACARS feed is available from the configured decoders.';
    const sources = Array.isArray(feed.sources) ? feed.sources : [];
    const counts = new Map();
    for (const source of sources) {
      const state = text(source.state).toLowerCase() || 'unknown';
      counts.set(state, (counts.get(state) || 0) + 1);
    }
    const sourceSummary = [...counts].map(([state, count]) => `${count} ${state}`).join(' · ');
    const total = Number(feed.total) || 0;
    if (!total) {
      const configured = sources.length ? `${sources.length} configured source${sources.length === 1 ? '' : 's'}` : '';
      return [configured, sourceSummary, 'Waiting for messages'].filter(Boolean).join(' · ');
    }
    const messages = Array.isArray(feed.messages) ? feed.messages : [];
    const allRowsDismissed = messages.length > 0 &&
      dismissOldMessages(messages, suppressedIds).length === 0;
    if (!visibleCount && allRowsDismissed) {
      return [sourceSummary, 'Displayed messages cleared · waiting for new messages'].filter(Boolean).join(' · ');
    }
    const shown = `Showing ${visibleCount} of ${total} recent message${total === 1 ? '' : 's'}`;
    const filtered = visibleCount < total ? ' · filters applied' : '';
    return [sourceSummary, `${shown}${filtered}`].filter(Boolean).join(' · ');
  }

  function renderStatus(el, visibleCount, total) {
    if (!el) return;
    if (error) {
      el.textContent = feedStatus(latest, visibleCount, error);
      return;
    }
    el.textContent = feedStatus(latest, visibleCount);
  }

  function updateProtocolOptions(select, sources, messages) {
    if (!select) return;
    const protocols = new Map();
    for (const entry of [...(Array.isArray(sources) ? sources : []), ...(Array.isArray(messages) ? messages : [])]) {
      const value = text(entry?.protocol).toLowerCase();
      if (value && !protocols.has(value)) protocols.set(value, text(entry.protocol_name) || value.toUpperCase());
    }
    const current = select.value;
    const expected = [...protocols.entries()];
    const matches = select.options.length === expected.length + 1 &&
      select.options[0]?.value === '' && expected.every(([value], index) => select.options[index + 1]?.value === value);
    if (!matches) {
      select.replaceChildren(new Option('All protocols', ''));
      for (const [value, label] of expected) select.add(new Option(label, value));
      select.value = protocols.has(current) ? current : '';
    }
    if (select.dataset.acarsPreferenceLoaded !== 'true') {
      select.value = protocols.has(text(savedFilters().protocol).toLowerCase())
        ? text(savedFilters().protocol).toLowerCase() : '';
      select.dataset.acarsPreferenceLoaded = 'true';
    }
  }

  function render(data, options = {}) {
    if (options.root && options.root !== root) {
      root = options.root;
      restoreDismissed();
    }
    if (!root) {
      root = document.getElementById('acars-widget');
      if (root) restoreDismissed();
    }
    if (!root) return;
    if (typeof options.onSelect === 'function') selectAircraft = options.onSelect;
    latest = data && typeof data === 'object' ? data : { available: false, messages: [] };
    error = '';
    const el = nodes();
    if (!el?.list) return;
    if (el.hideTests && el.hideTests.dataset.acarsBound !== 'true') {
      el.hideTests.checked = localStorage.getItem(TESTS_KEY) !== 'false';
      el.hideTests.addEventListener('change', () => {
        localStorage.setItem(TESTS_KEY, String(el.hideTests.checked));
        render(latest);
      });
      el.hideTests.dataset.acarsBound = 'true';
    }
    if (el.search && el.search.dataset.acarsBound !== 'true') {
      el.search.value = text(savedFilters().search);
      el.search.addEventListener('input', () => {
        saveFilters(el);
        render(latest);
      });
      el.search.dataset.acarsBound = 'true';
    }
    if (el.protocol && el.protocol.dataset.acarsBound !== 'true') {
      el.protocol.addEventListener('change', () => {
        saveFilters(el);
        render(latest);
      });
      el.protocol.dataset.acarsBound = 'true';
    }
    if (el.list.dataset.acarsBound !== 'true') {
      el.list.addEventListener('click', event => {
        const card = event.target.closest('.acars-message');
        if (card?.dataset.icao && selectAircraft) selectAircraft(card.dataset.icao);
      });
      el.list.addEventListener('keydown', event => {
        if (event.key !== 'Enter' && event.key !== ' ') return;
        const title = event.target.closest('.acars-aircraft-link');
        if (!title) return;
        event.preventDefault();
        const icao = title.closest('.acars-message')?.dataset.icao;
        if (icao && selectAircraft) selectAircraft(icao);
      });
      el.list.dataset.acarsBound = 'true';
    }

    const messages = Array.isArray(latest.messages) ? latest.messages.slice(0, MAX_VISIBLE) : [];
    updateProtocolOptions(el.protocol, latest.sources, messages);
    const optionsNow = currentOptions();
    const visible = dismissOldMessages(messages, suppressedIds)
      .filter(message => shouldShow(message, optionsNow));
    const wanted = new Set();
    const ordered = [];
    for (const message of visible) {
      const id = text(message.id);
      if (!id) continue;
      wanted.add(id);
      let card = items.get(id);
      if (!card) {
        card = createCard(message);
        items.set(id, card);
      }
      updateCard(card, message);
      ordered.push(card);
    }
    for (const [id, card] of items) {
      if (!wanted.has(id)) {
        card.remove();
        items.delete(id);
      }
    }
    let cursor = el.list.firstElementChild;
    for (const card of ordered) {
      if (card !== cursor) el.list.insertBefore(card, cursor);
      cursor = card.nextElementSibling;
    }
    el.list.hidden = ordered.length === 0;
    renderStatus(el.status, visible.length, Number(latest.total) || 0, latest.sources?.length || 0);
    renderSourceStatus(el.sourceStatus, latest.sources);
  }

  function renderSourceStatus(node, sources) {
    if (!node) return;
    const rows = (Array.isArray(sources) ? sources : []).map(source => {
      const label = text(source.name) || text(source.protocol_name) || text(source.protocol).toUpperCase() || 'ACARS source';
      const state = text(source.state) || 'unknown';
      const errorText = text(source.error);
      return `${label} · ${state}${errorText ? ` · ${errorText}` : ''}`;
    });
    const value = rows.join('\n');
    if (node.textContent !== value) node.textContent = value;
    node.hidden = rows.length === 0;
  }

  function saveFilters(el) {
    localStorage.setItem(FILTER_KEY, JSON.stringify({
      search: el.search?.value || '',
      protocol: el.protocol?.value || '',
    }));
  }

  function restoreDismissed() {
    try {
      const ids = JSON.parse(sessionStorage.getItem(DISMISSED_KEY) || '[]');
      suppressedIds = new Set(Array.isArray(ids) ? ids.filter(id => typeof id === 'string').slice(-500) : []);
    } catch (_) {
      suppressedIds = new Set();
    }
  }

  function setError(message) {
    error = text(message) || 'The connection failed.';
    const el = nodes();
    if (el?.status) el.status.textContent = `ACARS feed unavailable. ${error}`;
  }

  function clearDisplay() {
    for (const message of latest?.messages || []) {
      if (message && typeof message.id === 'string') {
        suppressedIds.add(message.id);
        if (suppressedIds.size > 500) suppressedIds.delete(suppressedIds.values().next().value);
      }
    }
    try { sessionStorage.setItem(DISMISSED_KEY, JSON.stringify([...suppressedIds])); } catch (_) { /* display can still clear in memory */ }
    for (const card of items.values()) card.remove();
    items.clear();
    const el = nodes();
    if (el?.list) el.list.hidden = true;
    if (el?.status) el.status.textContent = 'ACARS message display cleared.';
  }

  function init({ onSelect } = {}) {
    if (typeof onSelect === 'function') selectAircraft = onSelect;
    root = document.getElementById('acars-widget');
    if (root) render(latest || { available: false, total: 0, messages: [] });
  }

  return {
    render, setError, clearDisplay, init, validIcao, timestampMs, utcLabel,
    utcClock, messageTime, messageBody, dismissOldMessages, feedStatus, protocolLabel,
  };
})();

if (typeof module === 'object' && module.exports) module.exports = FrwAcars;
if (typeof window !== 'undefined') window.FrwAcars = FrwAcars;
