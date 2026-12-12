'use strict';

const OmniConsole = (() => {
  const byId = id => document.getElementById(id);
  function preference(key, fallback) {
    try { return localStorage.getItem('omni-' + key) || fallback; } catch { return fallback; }
  }
  function remember(key, value) {
    try { localStorage.setItem('omni-' + key, value); } catch {}
  }
  function matches(row, query, filter) {
    const fields = ['mmsi', 'name', 'callsign', 'destination', 'channel', 'text', 'title', 'target', 'emergency', 'imo'];
    if (query && !fields.map(key => row[key]).join(' ').toLowerCase().includes(query)) return false;
    switch (filter) {
      case 'All messages': case 'All targets': return true;
      case 'With position': return row.position_current;
      case 'Beacons': return Boolean(row.emergency);
      case 'Local AIS': return row.data_source === 'AIS';
      case 'AISHub': return row.data_source === 'AISHub';
      default: return row.category === filter;
    }
  }
  function summary(row, messages) {
    if (messages) {
      const weather = row.weather;
      const info = weather ? `Wind ${weather.wind_knots ?? '—'} kt · Waves ${weather.wave_metres ?? '—'} m` : row.text || row.title;
      return `${row.utc.slice(11, 19)} UTC · ${row.category} · ${row.mmsi} · ${row.channel || '—'}\n${info}`;
    }
    const speed = row.position_current ? `${row.speed_over_ground_knots ?? '—'} kt · ${row.course_over_ground_deg ?? '—'}°` : 'No current position';
    return `${row.emergency || ''} ${row.name || row.callsign || row.target || 'AIS'} · ${row.mmsi}\n${row.data_source} · ${speed}`.trim();
  }
  function panel(id, locate) {
    const messages = id !== 'ships';
    const field = part => byId(`${id}-${part}`);
    const list = field('list'), filter = field('filter'), search = field('search'), pause = field('pause');
    const entries = new Map();
    let selected = '', records = [], latest = {}, limit = 80;
    const identity = row => messages ? JSON.stringify([row.utc, row.mmsi, row.channel, row.raw_nmea, row.received_at]) : row.mmsi;
    const saved = preference(id, '');
    if ([...filter.options].some(option => option.value === saved)) filter.value = saved;
    const more = document.createElement('button');
    more.type = 'button'; more.className = 'secondary'; more.textContent = 'Show more'; more.hidden = true;
    more.onclick = () => { limit += 80; render(); };
    list.after(more);
    function render() {
      const query = search.value.trim().toLowerCase();
      const filtered = records.filter(row => matches(row, query, filter.value));
      let state = `${latest.active || 0} AIS inputs · ${Math.min(filtered.length, limit)} shown of ${records.length}`;
      if (latest.fixes?.length) state += ' · GPS fix';
      if (!latest.profiles?.length && !records.length) state = 'Add a serial AIS profile in AIS sources, then start radio sources.';
      if (!messages && latest.provider && latest.provider !== 'No API request yet.') state += ' ' + latest.provider;
      field('state').textContent = pause.checked ? 'Paused list · not current. The map still updates.' : latest.error || state;
      more.hidden = filtered.length <= limit;
      const active = new Set();
      let current = null, index = 0;
      for (const row of filtered.slice(0, limit)) {
        const key = identity(row);
        if (active.has(key)) continue;
        active.add(key);
        let button = entries.get(key);
        if (!button) {
          button = document.createElement('button'); button.type = 'button';
          button.onclick = () => { selected = key; render(); };
          entries.set(key, button);
        }
        const label = summary(row, messages);
        if (button.textContent !== label) button.textContent = label;
        button.setAttribute('aria-pressed', String(key === selected));
        if (key === selected) current = row;
        if (list.children[index] !== button) list.insertBefore(button, list.children[index] || null);
        index++;
      }
      for (const [key, button] of entries) {
        if (!active.has(key)) { button.remove(); entries.delete(key); }
      }
      const details = current ? JSON.stringify(current, null, 2) : 'Select a report for details.';
      if (field('report').textContent !== details) field('report').textContent = details;
      if (!messages) byId('ship-locate').disabled = pause.checked || !current?.position_current;
    }
    function update(feed) {
      latest = feed;
      if (!pause.checked) {
        records = (messages ? feed.messages : feed.tracks) || [];
        if (!messages) byId('marine-credit').hidden = !feed.remote;
      }
      render();
    }
    pause.onchange = () => update(latest);
    filter.onchange = () => { remember(id, filter.value); limit = 80; render(); };
    search.oninput = () => { limit = 80; render(); };
    if (!messages) byId('ship-locate').onclick = () => locate(selected);
    return {update, highlight(key) {
      pause.checked = false; filter.selectedIndex = 0; search.value = ''; selected = key;
      limit = Math.max(80, (latest.tracks || []).findIndex(row => row.mmsi === key) + 1);
      update(latest); entries.get(key)?.focus();
    }};
  }

  function connections(api, map) {
    const field = key => byId('marine-' + key);
    const dialog = field('dialog');
    let saved, generation = 0;
    function partner() {
      const name = field('partner').value;
      const target = saved.destinations[name];
      const counts = saved.counts[name] || {};
      field('partner-note').textContent = `${saved.partners[name]} Sent ${counts.sent || 0} · failed ${counts.failed || 0} · dropped ${counts.dropped || 0}. UDP delivery is not confirmed.`;
      field('host').value = target?.host || '';
      field('port').value = target?.port || '';
      field('enabled').checked = Boolean(target?.enabled);
      field('source').selectedIndex = 0;
      if (target) field('source').value = target.source;
    }
    function enable(enabled) {
      field('save').disabled = byId('partner-fields').disabled = byId('aishub-fields').disabled = !enabled;
      field('request').disabled = !enabled || !saved?.has_key;
    }
    async function load(operation) {
      const revision = ++generation;
      enable(false); field('feedback').textContent = 'Working…';
      try {
        const result = await operation();
        if (revision !== generation) return;
        saved = result;
        field('feedback').textContent = result.message;
        if (!field('partner').options.length) {
          for (const name of Object.keys(saved.partners)) field('partner').add(new Option(name, name));
        }
        partner();
        field('key').value = '';
        field('key').placeholder = saved.has_key ? 'Saved · leave blank to keep' : 'No key saved';
        field('clear').checked = false;
        field('mmsi').value = saved.mmsi; field('bounds').value = saved.bounds;
        field('interval').value = saved.interval_seconds;
        field('voyage').checked = saved.voyage; field('auto').checked = saved.automatic;
      } catch (error) {
        if (revision === generation) field('feedback').textContent = error.message;
      } finally {
        if (revision === generation) enable(Boolean(saved && !saved.blocked));
      }
    }
    field('partner').onchange = partner;
    field('area').onclick = () => { field('bounds').value = map.bounds(); };
    field('request').onclick = () => load(() => api('marine/refresh', {}));
    field('form').onsubmit = event => {
      event.preventDefault();
      if (field('save').disabled) return;
      const destinations = {...saved.destinations}, name = field('partner').value;
      const host = field('host').value.trim(), enabled = field('enabled').checked;
      if (host || enabled) destinations[name] = {host, enabled, source:field('source').value, port:Number(field('port').value)};
      else delete destinations[name];
      const patch = {destinations, bounds:field('bounds').value.trim(), mmsi:field('mmsi').value.trim(),
        interval_seconds:Number(field('interval').value), automatic:field('auto').checked, voyage:field('voyage').checked,
        revision:saved.revision};
      if (field('clear').checked || field('key').value) patch.api_key = field('clear').checked ? '' : field('key').value;
      load(() => api('marine/settings', patch));
    };
    dialog.onclose = () => { generation++; saved = null; field('form').reset(); field('key').value = ''; };
    return () => {
      dialog.showModal();
      load(async () => {
        const [value, feed] = await Promise.all([api('marine/settings'), api('marine')]);
        const profiles = feed.profiles.filter(row => row.enabled && row.source === 'serial');
        field('source').replaceChildren(...profiles.map(row => new Option(row.name, row.id)));
        return value;
      });
    };
  }

  function tools({navigate, reading, show, map}) {
    const journal = byId('journal-dialog'), finder = byId('tool-dialog');
    function openJournal() {
      const state = reading(), pulse = state?.reception, entry = state?.station_journal;
      const report = pulse && entry ? [`${entry.utc} UTC`, pulse.summary, pulse.guidance, '',
        'Observed changes · newest first · UTC',
        ...entry.changes.map(item => `${item.utc}   ${item.label} · ${item.source}`), '',
        'Up to 24 changes in this session. Gaps between checks are not measured.'] :
        ['Status unavailable. No current station reading.'];
      byId('journal-reading').textContent = report.join('\n');
      const next = byId('journal-next');
      next.textContent = entry?.action || 'Review diagnostics';
      next.onclick = () => {
        journal.close();
        navigate(entry?.destination === 'performance' ? 'receiver-views' : entry?.destination === 'receiver' ? 'receiver' : 'logs');
      };
      journal.showModal();
    }
    const display = mode => { navigate('overview'); window.showWorkspaceWidget('map'); map.setViewMode(mode); byId('airspace-map').focus(); };
    const items = [
      ['ATC Radar','air traffic control default',() => display('atc')],
      ['Map 3D','tilt altitude perspective',() => display('map3d')],
      ['Station journal','history changes health',openJournal],
      ['Shipping','vessels boats mmsi ais sea',() => show('ships')],
      ['Shipping messages and weather','ais safety notices',() => show('marine-messages')],
      ['Shipping connections','api aishub udp partner',() => byId('ship-connect').click()],
      ['Aircraft messages','acars',() => show('acars')],
      ['Customise layout','panels detach reorder',() => byId('workspace-customise').click()],
      ...[...document.querySelectorAll('.nav[data-page]')].map(button => [button.textContent.trim(),button.dataset.page,() => navigate(button.dataset.page)])
    ];
    const query = byId('tool-query'), results = byId('tool-options');
    function filter() {
      const terms = query.value.toLowerCase().split(/\s+/);
      const visible = items.filter(([title, keywords]) => terms.every(term => `${title} ${keywords}`.toLowerCase().includes(term)));
      results.replaceChildren(...visible.map(([title, , open]) => {
        const button = document.createElement('button');
        button.className = 'secondary'; button.textContent = title;
        button.onclick = () => { finder.close(); open(); };
        return button;
      }));
      byId('tool-count').textContent = visible.length ? `${visible.length} tools · use arrows and Enter` : 'No matches. Try a shorter search.';
    }
    function find() { query.value = ''; filter(); finder.showModal(); query.focus(); }
    query.oninput = filter;
    finder.onkeydown = event => {
      if (event.target === query && event.key === 'Enter') { event.preventDefault(); results.firstChild?.click(); }
      if (!['ArrowDown','ArrowUp'].includes(event.key)) return;
      event.preventDefault();
      const sequence = [query, ...results.children];
      const step = event.key === 'ArrowDown' ? 1 : -1;
      sequence[(sequence.indexOf(document.activeElement) + step + sequence.length) % sequence.length].focus();
    };
    byId('find-tools').onclick = find;
    byId('journal-open').onclick = openJournal;
    for (const button of document.querySelectorAll('.console-dialog [data-dismiss]')) {
      button.onclick = () => button.closest('dialog').close();
    }
    document.addEventListener('keydown', event => {
      if (event.repeat || event.altKey || !event.ctrlKey || document.querySelector('dialog[open]')) return;
      if (!event.shiftKey && event.key.toLowerCase() === 'k') { event.preventDefault(); find(); }
      if (event.shiftKey && event.key.toLowerCase() === 'j') { event.preventDefault(); openJournal(); }
    });
  }

  function mount({api, navigate, map, reading, stopped}) {
    const traffic = byId('traffic-mode');
    const popup = new URLSearchParams(location.search).get('workspace');
    let feed = {}, pending = false;
    const saved = preference('traffic', 'air');
    traffic.value = ['both', 'sea'].includes(saved) ? saved : 'air';
    const send = (type, identity) => {
      const owner = popup && window.opener;
      if (!owner || owner.closed) return false;
      owner.postMessage({type, identity}, location.origin);
      owner.focus(); return true;
    };
    function show(id) {
      if (popup && popup !== id && send('omni-show', id)) return;
      navigate('overview'); window.showWorkspaceWidget(id);
      byId(id + '-search')?.focus(); refresh();
    }
    function locate(identity) {
      if (send('omni-locate', identity)) return;
      if (traffic.value === 'air') { traffic.value = 'both'; change(); }
      navigate('overview'); window.showWorkspaceWidget('map'); map.focusShip(identity);
      window.WorkspaceWindows?.sendTo?.('map', {type:'omni-map-focus', identity});
      byId('airspace-map').focus();
    }
    const ships = panel('ships', locate), messages = panel('marine-messages');
    function highlight(identity) {
      if (popup && popup !== 'ships' && send('omni-highlight', identity)) return;
      window.showWorkspaceWidget('ships'); ships.highlight(identity);
      window.WorkspaceWindows?.sendTo?.('ships', {type:'omni-highlight', identity});
    }
    function plot() { map.setShipping(traffic.value, feed.tracks || [], highlight); }
    function change() {
      remember('traffic', traffic.value); plot();
      if (traffic.value !== 'air' && !popup) window.showWorkspaceWidget('ships');
      refresh();
    }
    window.addEventListener('message', event => {
      if (event.origin !== location.origin || !event.data || !event.source) return;
      if (popup ? event.source !== window.opener : !window.WorkspaceWindows?.owns?.(event.source)) return;
      const {type, identity} = event.data;
      if (type === 'omni-show' && ['ships','marine-messages','acars'].includes(identity)) show(identity);
      if (type === 'omni-sources') navigate('airframes');
      if (typeof identity !== 'string' || !/^\d{9}$/.test(identity)) return;
      if (type === 'omni-locate' && !popup) locate(identity);
      if (type === 'omni-highlight') highlight(identity);
      if (type === 'omni-map-focus' && popup === 'map') {
        if (traffic.value === 'air') { traffic.value='both'; change(); }
        map.focusShip(identity);
      }
    });
    window.addEventListener('storage', event => {
      if (event.key === 'omni-traffic' && ['air','both','sea'].includes(event.newValue)) {
        traffic.value = event.newValue; plot(); refresh();
      }
    });
    async function refresh() {
      if (pending || stopped()) return;
      const needed = popup ? ['ships','marine-messages'].includes(popup) || (popup==='map' && traffic.value!=='air') :
        traffic.value !== 'air' || !byId('ships-widget').hidden || !byId('marine-messages-widget').hidden;
      if (!needed) {
        if (!feed.tracks) return;
        feed = {};
      } else {
        pending = true;
        try { feed = await api('marine', undefined, {signal:AbortSignal.timeout(8000)}); }
        catch { feed = {error:'Shipping unavailable. Waiting for a new report.'}; }
        finally { pending = false; }
      }
      ships.update(feed); messages.update(feed); plot();
    }
    traffic.onchange = change;
    byId('ship-messages').onclick = () => show('marine-messages');
    byId('ship-sources').onclick = () => { if (!send('omni-sources')) navigate('airframes'); };
    byId('ship-connect').onclick = connections(api, map);
    tools({navigate, reading, show, map});
    plot(); refresh();
    const timer = setInterval(() => { if (stopped()) clearInterval(timer); else refresh(); }, 1800);
  }
  return {mount, matches, summary};
})();
