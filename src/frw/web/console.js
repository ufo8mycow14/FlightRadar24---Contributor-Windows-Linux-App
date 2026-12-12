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
    const fields = ['mmsi', 'name', 'callsign', 'destination', 'channel', 'text', 'title', 'target', 'emergency', 'imo', 'receiver', 'navigation_status_name', 'ship_type', 'data_source', 'summary'];
    if (query && !fields.map(key => row[key]).join(' ').toLowerCase().includes(query)) return false;
    switch (filter) {
      case 'All messages': case 'All targets': return true;
      case 'With position': return row.position_current;
      case 'No current fix': return !row.position_current;
      case 'Beacons': return Boolean(row.emergency);
      case 'Local AIS': return row.data_source === 'AIS';
      case 'AISHub': return row.data_source === 'AISHub';
      default: return row.category === filter;
    }
  }
  function summary(row, messages) {
    if (messages) {
      const weather = row.weather;
      const info = row.summary || (weather ? `Wind ${weather.wind_knots ?? '—'} kt · Waves ${weather.wave_metres ?? '—'} m` : row.text || row.title);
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
    let selected = '', records = [], latest = {}, limit = 80, descending = false, columns = [];
    const sort = field('sort'), order = field('order');
    if (!messages) {
      sort.onchange = () => { order.hidden = !sort.value; render(); };
      order.onclick = () => { descending = !descending; order.textContent = descending ? 'Descending' : 'Ascending'; render(); };
    }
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
      if (sort?.value) {
        const key = sort.value;
        filtered.sort((left, right) => {
          if (left[key] == null || right[key] == null) return Number(left[key] == null) - Number(right[key] == null);
          const comparison = typeof left[key] === 'number' && typeof right[key] === 'number'
            ? left[key] - right[key] : String(left[key]).localeCompare(String(right[key]), undefined, {numeric:true});
          return descending ? -comparison : comparison;
        });
      }
      if (selected && !messages) limit = Math.max(limit, filtered.findIndex(row => row.mmsi === selected) + 1);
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
        if (columns.length) {
          if (!button.children.length) button.replaceChildren(...columns.map(() => document.createElement('span')));
          columns.forEach(([fieldName, title], offset) => {
            const cell = button.children[offset], value = String(row[fieldName] ?? '—');
            if (cell.textContent !== value) { cell.textContent = value; cell.title = `${title}: ${value}`; }
          });
        } else {
          const label = summary(row, messages);
          if (button.textContent !== label) button.textContent = label;
        }
        button.setAttribute('aria-pressed', String(key === selected));
        if (key === selected) current = row;
        if (list.children[index] !== button) list.insertBefore(button, list.children[index] || null);
        index++;
      }
      for (const [key, button] of entries) {
        if (!active.has(key)) { button.remove(); entries.delete(key); }
      }
      const details = current && !messages && latest.selected_mmsi === selected && !pause.checked ? latest.selected_details :
        current && columns.length ? columns.filter(([key]) => current[key] != null).map(([key, title]) => `${title}: ${current[key]}`).join('\n') :
        current ? JSON.stringify(current, null, 2) : 'Select a report for details.';
      if (field('report').textContent !== details) field('report').textContent = details;
      if (!messages) byId('ship-locate').disabled = pause.checked || !current?.position_current;
      if (!messages) byId('ship-watch').disabled = current?.data_source !== 'AIS' || Boolean(current?.own_vessel);
    }
    function update(feed) {
      latest = feed;
      if (!messages && !columns.length && feed.columns?.length) {
        columns = feed.columns;
        const titles = document.createElement('div'); titles.className = 'ship-titles';
        for (const [key, title] of columns) {
          sort.add(new Option(title, key));
          const cell = document.createElement('span'); cell.textContent = title; titles.append(cell);
        }
        list.classList.add('ship-grid'); list.before(titles);
        list.onscroll = () => { titles.scrollLeft = list.scrollLeft; };
      }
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
    return {update, selected: () => selected, highlight(key) {
      pause.checked = false; filter.selectedIndex = 0; search.value = ''; selected = key;
      limit = Math.max(80, (latest.tracks || []).findIndex(row => row.mmsi === key) + 1);
      update(latest); entries.get(key)?.focus();
    }};
  }

  function tabs(container, panels, changed) {
    const buttons = [];
    function select(index) {
      for (const [, id] of panels) byId(id).hidden = true;
      const [title, id] = panels[index];
      byId(id).hidden = false;
      byId(id).setAttribute('aria-labelledby', buttons[index].id);
      buttons.forEach((button, position) => {
        button.tabIndex = index === position ? 0 : -1;
        button.setAttribute('aria-selected', String(index === position));
      });
      changed(title);
    }
    container.replaceChildren();
    panels.forEach(([title, id], index) => {
      const button = document.createElement('button');
      button.id = `${container.id}-${index}`; button.type = 'button'; button.textContent = title;
      button.setAttribute('role','tab'); button.setAttribute('aria-controls', id);
      byId(id).setAttribute('role','tabpanel');
      button.onclick = () => select(index);
      button.onkeydown = event => {
        const target = {ArrowLeft:(index+panels.length-1)%panels.length, ArrowRight:(index+1)%panels.length, Home:0, End:panels.length-1}[event.key];
        if (typeof target === 'number') { event.preventDefault(); buttons[target].focus(); select(target); }
      };
      buttons.push(button); container.append(button);
    });
    select(0);
    return select;
  }

  function connections(api, map, navigate) {
    const field = key => byId('marine-' + key);
    const drafts = new Map();
    let saved, current = '', busy = false;
    const draft = () => ({host:field('host').value.trim(), enabled:field('enabled').checked,
      source:field('source').value, port:Number(field('port').value)});
    function partner(name) {
      if (current === name) return;
      if (current) drafts.set(current, draft());
      current = name;
      showPartner(name);
    }
    function showPartner(name) {
      const target = drafts.get(name) || saved.destinations[name];
      field('save').textContent = `Save ${name}`;
      byId('aishub-fields').hidden = field('request').hidden = name !== 'AISHub';
      byId('aishub-fields').disabled = name !== 'AISHub' || Boolean(saved.blocked);
      const counts = saved.counts[name] || {};
      field('partner-note').textContent = `${saved.partners[name]} Sent ${counts.sent || 0} · failed ${counts.failed || 0} · dropped ${counts.dropped || 0}. UDP delivery is not confirmed.`;
      field('host').value = target?.host || '';
      field('port').value = target?.port || '';
      field('enabled').checked = Boolean(target?.enabled);
      field('source').selectedIndex = 0;
      if (target) field('source').value = target.source;
    }
    function enable(enabled) {
      field('save').disabled = byId('partner-fields').disabled = !enabled;
      byId('aishub-fields').disabled = !enabled || current !== 'AISHub';
      byId('partner-tabs').inert = !enabled;
      field('reload').disabled = busy;
      field('check-station').disabled = !enabled || !saved?.has_key;
      field('request').disabled = !enabled || !saved?.has_key || !(saved.bounds || saved.mmsi || saved.imo);
    }
    async function load(operation, mode) {
      if (busy) return;
      busy = true;
      enable(false); field('feedback').textContent = 'Working…';
      try {
        let result = await operation();
        field('feedback').textContent = result.message;
        if (mode === 'request') {
          for (let poll = 0; result.request_pending && poll < 30; poll++) {
            await new Promise(resolve => setTimeout(resolve, 500));
            result = await api('marine/settings');
            field('feedback').textContent = result.message;
          }
          if (result.blocked) saved.blocked = true;
          if (result.request_pending) field('feedback').textContent = 'AISHub is still working. Check the Ships panel for the result.';
          return;
        }
        saved = result;
        if (mode === 'load') {
          drafts.clear(); current = '';
          field('station-id').value = '';
          tabs(byId('partner-tabs'), Object.keys(saved.partners).map(name => [name, 'marine-options']), partner);
        } else {
          drafts.delete(current); showPartner(current);
          if (current !== 'AISHub') return;
        }
        field('key').value = '';
        field('key').placeholder = saved.has_key ? 'Saved · leave blank to keep' : 'No key saved';
        field('clear').checked = false;
        field('mmsi').value = saved.mmsi; field('bounds').value = saved.bounds;
        field('imo').value = saved.imo || ''; field('max-age').value = saved.max_age_minutes ?? 10;
        field('interval').value = saved.interval_seconds;
        field('voyage').checked = saved.voyage; field('auto').checked = saved.automatic;
      } catch (error) {
        field('feedback').textContent = error.message;
      } finally {
        busy = false; enable(Boolean(saved && !saved.blocked));
      }
    }
    field('area').onclick = () => { field('bounds').value = map.bounds(); };
    field('request').onclick = () => load(() => api('marine/refresh', {}), 'request');
    field('check-station').onclick = () => {
      const station = field('station-id').value.trim();
      if (!station) {
        field('feedback').textContent = 'Enter your AISHub station ID first.';
        field('station-id').focus();
        return;
      }
      load(() => api('marine/refresh', {station_id:station}), 'request');
    };
    field('form').onsubmit = event => {
      event.preventDefault();
      if (field('save').disabled) return;
      const destinations = {...saved.destinations}, target = draft();
      if (target.host || target.enabled) destinations[current] = target;
      else delete destinations[current];
      const patch = {destinations, revision:saved.revision};
      if (current === 'AISHub') {
        Object.assign(patch, {bounds:field('bounds').value.trim(), mmsi:field('mmsi').value.trim(),
          imo:field('imo').value.trim(), max_age_minutes:Number(field('max-age').value),
          interval_seconds:Number(field('interval').value), automatic:field('auto').checked, voyage:field('voyage').checked});
        if (field('clear').checked || field('key').value) patch.api_key = field('clear').checked ? '' : field('key').value;
      }
      load(() => api('marine/settings', patch));
    };
    field('reload').onclick = () => {
      load(async () => {
        const [value, feed] = await Promise.all([api('marine/settings'), api('marine')]);
        const profiles = feed.profiles.filter(row => row.enabled && row.source === 'serial');
        field('source').replaceChildren(...profiles.map(row => new Option(row.name, row.id)));
        return value;
      }, 'load');
    };
    enable(false);
    byId('fr24-sharing').append(byId('feeder-monitor').closest('article'));
    byId('page-sharing').append(field('dialog'));
    const output = byId('shared-output'), stream = byId('contributor-fields').closest('article');
    output.insertBefore(stream, output.lastElementChild);
    const account = document.querySelector('.airframes-account');
    const notice = document.createElement('p'); notice.setAttribute('role', 'status');
    byId('airframes-sharing').append(notice, account);
    const accountStatus = document.querySelector('.airframes-notice');
    new MutationObserver(() => { notice.textContent = accountStatus.textContent; }).observe(accountStatus, {childList:true});
    const choose = tabs(byId('provider-tabs'), [['Flightradar24','fr24-sharing'], ['Plane Finder','planefinder-card'],
      ['FlightAware','shared-output-panel'], ['OpenSky Network','shared-output-panel'], ['Airframes','airframes-sharing'], ['Marine','marine-dialog']], title => {
      if (title === 'Marine' && !saved) field('reload').click();
      if (!byId('shared-output-panel').hidden) {
        byId('network-title').textContent = title;
        byId('network-guidance').textContent = (title === 'FlightAware' ? 'Install PiAware separately and select receiver type “other”.' : 'Install the OpenSky feeder separately and select a Beast input.') + ' Both feeders use this same output.';
      }
    });
    return index => { navigate('sharing'); choose(index); byId('provider-tabs').children[index].focus(); };
  }

  let loadAlerts = () => {};
  function shipAlerts(api, navigate) {
    const form = byId('ship-alert-form'), fields = byId('watch-fields');
    const feedback = byId('watch-feedback'), reload = byId('watch-reload'), banner = byId('ship-notification');
    const inputs = [...form.querySelectorAll('input')];
    let settings, latest, pendingWatch = '';
    function watch(identity) {
      if (!settings || fields.disabled) { pendingWatch = identity; return; }
      const input = form.elements.mmsi;
      const ids = input.value.split(',').map(item => item.trim()).filter(Boolean);
      input.value = [...new Set([...ids, identity])].join(', ');
      feedback.textContent = 'Watchlist edited. Enable ship alerts and save to apply.';
      input.focus();
    }
    async function request(data) {
      if (reload.disabled) return;
      fields.disabled = reload.disabled = true;
      try {
        const saved = await api('marine/alerts', data);
        if (typeof saved?.revision !== 'string') throw new Error('Ship alerts unavailable.');
        settings = saved;
        for (const input of inputs) {
          if (input.type === 'checkbox') input.checked = saved[input.name];
          else input.value = saved[input.name];
        }
        feedback.textContent = saved.blocked ? 'Saved preferences could not be read. Ship alerts are off.' : data ? 'Ship alerts saved.' : 'Saved settings loaded.';
      } catch (error) { feedback.textContent = error.message; }
      finally { reload.disabled = false; fields.disabled = !settings || settings.blocked; }
      if (pendingWatch && !fields.disabled) { watch(pendingWatch); pendingWatch = ''; }
    }
    form.onsubmit = event => {
      event.preventDefault();
      if (fields.disabled) return;
      const changes = {revision:settings.revision};
      for (const input of inputs) changes[input.name] = input.type === 'checkbox' ? input.checked : input.type === 'number' ? input.valueAsNumber : input.value;
      request(changes);
    };
    reload.onclick = () => request();
    byId('watch-test').onclick = () => { feedback.textContent = 'Local ship alert test · no AIS report or external delivery.'; };
    banner.onclick = () => navigate('ship-alerts');
    const acknowledge = byId('watch-ack');
    function render(status) {
      if (!status) return;
      const events = status.events || [];
      latest = events.at(-1)?.id;
      const unread = events.filter(event => !event.acknowledged);
      const current = unread.filter(event => !event.quiet).at(-1);
      banner.hidden = !current;
      if (current) banner.textContent = `${current.title} · ${current.body} · ${unread.length} unread`;
      acknowledge.disabled = !unread.length;
      byId('watch-summary').textContent = `${unread.length} unread · ${status.suppressed || 0} rate-limited`;
      const text = [...events].reverse().map(event => `${event.time} · ${event.rule} · MMSI ${event.mmsi} · ${event.acknowledged ? 'Read' : 'New'}\n${event.body}`).join('\n\n');
      byId('watch-events').textContent = text || 'No ship alerts this session.';
    }
    acknowledge.onclick = async () => {
      try { render(await api('marine/alerts/acknowledge', {through:latest})); }
      catch (error) { feedback.textContent = error.message; }
    };
    loadAlerts = () => { if (!settings) request(); };
    return {watch, render};
  }

  function tools({navigate, reading, show, map, sharing}) {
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
      ['Marine Radar','sea shipping AIS range rings north up',() => display('marine')],
      ['Map 3D','tilt altitude perspective',() => display('map3d')],
      ['Station journal','history changes health',openJournal],
      ['Shipping','vessels boats mmsi ais sea',() => show('ships')],
      ['Shipping messages and weather','ais safety notices',() => show('marine-messages')],
      ['Shipping connections','api aishub udp partner',() => byId('ship-connect').click()],
      ...['Flightradar24','Plane Finder','FlightAware','OpenSky Network','Airframes'].map((name,index) => [name + ' sharing','provider settings', () => sharing(index)]),
      ['Aircraft messages','acars',() => show('acars')],
      ['Customise layout','panels detach reorder',() => byId('workspace-customise').click()],
      ...[...document.querySelectorAll('.nav[data-page], #settings-sections [data-page]')].map(button => [button.textContent.trim(),button.dataset.page,() => navigate(button.dataset.page)])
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
    const sharing = connections(api, map, navigate), alerts = shipAlerts(api, navigate);
    const sources = () => { navigate('airframes'); document.querySelector('.airframes-sources').scrollIntoView({block:'center'}); };
    const watch = identity => { navigate('ship-alerts'); alerts.watch(identity); };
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
      if (type === 'omni-sources') sources();
      if (type === 'omni-sharing') sharing(5);
      if (typeof identity !== 'string' || !/^\d{9}$/.test(identity)) return;
      if (type === 'omni-watch') watch(identity);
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
        const selected = ships.selected();
        try { feed = await api(selected ? 'marine?mmsi=' + encodeURIComponent(selected) : 'marine', undefined, {signal:AbortSignal.timeout(8000)}); }
        catch { feed = {error:'Shipping unavailable. Waiting for a new report.'}; }
        finally { pending = false; }
      }
      ships.update(feed); messages.update(feed); plot();
    }
    traffic.onchange = change;
    byId('ship-messages').onclick = () => show('marine-messages');
    byId('ship-sources').onclick = () => { if (!send('omni-sources')) sources(); };
    byId('manage-radios').onclick = sources;
    byId('ship-connect').onclick = () => { if (!send('omni-sharing')) sharing(5); };
    byId('ship-watch').onclick = () => { if (!send('omni-watch', ships.selected())) watch(ships.selected()); };
    const shipButton = document.createElement('button');
    shipButton.className = 'secondary'; shipButton.textContent = 'Ships'; shipButton.onclick = () => show('ships');
    byId('map-fit').after(shipButton);
    tools({navigate, reading, show, map, sharing});
    plot(); refresh();
    const timer = setInterval(() => {
      if (stopped()) { clearInterval(timer); return; }
      if (!popup) alerts.render(reading()?.ship_alerts);
      refresh();
    }, 1800);
  }
  return {mount, matches, summary, loadAlerts: () => loadAlerts()};
})();
