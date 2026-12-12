/* Local receiver views. Fetches retained statistics only while explicitly open. */
'use strict';
(function (global, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  global.ReceiverViews = api;
})(typeof window === 'undefined' ? globalThis : window, function () {
  const VIEW_NAMES = {
    perspective: '3D view',
    coverage: 'Coverage',
    performance: 'Performance · 24 hours',
  };
  const EARTH_NM = 3440.065;

  function finite(value) {
    return typeof value === 'number' && Number.isFinite(value);
  }

  function isLiveReceiver(status) {
    return Boolean(status && status.state === 'receiving' && status.input !== 'iq-file');
  }

  function relativePosition(station, aircraft) {
    if (!station || !aircraft || !finite(station.latitude) || !finite(station.longitude) ||
        !finite(aircraft.latitude) || !finite(aircraft.longitude)) return null;
    const toRad = degrees => degrees * Math.PI / 180;
    const lat1 = toRad(station.latitude);
    const lat2 = toRad(aircraft.latitude);
    const deltaLat = lat2 - lat1;
    const deltaLon = toRad(aircraft.longitude - station.longitude);
    const a = Math.sin(deltaLat / 2) ** 2 +
      Math.cos(lat1) * Math.cos(lat2) * Math.sin(deltaLon / 2) ** 2;
    const distance = 2 * EARTH_NM * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
    const y = Math.sin(deltaLon) * Math.cos(lat2);
    const x = Math.cos(lat1) * Math.sin(lat2) -
      Math.sin(lat1) * Math.cos(lat2) * Math.cos(deltaLon);
    const bearing = (Math.atan2(y, x) * 180 / Math.PI + 360) % 360;
    return { distance_nm: distance, bearing_deg: bearing };
  }

  function projectPerspective(position, altitudeFt, options = {}) {
    const width = finite(options.width) ? options.width : 800;
    const height = finite(options.height) ? options.height : 440;
    const rangeNm = finite(options.rangeNm) && options.rangeNm > 0 ? options.rangeNm : 150;
    const yaw = finite(options.yaw) ? options.yaw * Math.PI / 180 : 0;
    const pitch = finite(options.pitch) ? options.pitch * Math.PI / 180 : 0.42;
    if (!position || !finite(position.distance_nm) || !finite(position.bearing_deg) ||
        !finite(altitudeFt) || position.distance_nm > rangeNm) return null;

    const angle = position.bearing_deg * Math.PI / 180;
    const east = position.distance_nm * Math.sin(angle);
    const north = position.distance_nm * Math.cos(angle);
    const rotatedEast = east * Math.cos(yaw) + north * Math.sin(yaw);
    const rotatedNorth = north * Math.cos(yaw) - east * Math.sin(yaw);
    const scale = Math.min(width * 0.0036, height * 0.0052);
    if (pitch < 0.01) {
      return {
        x: width / 2 + rotatedEast * scale,
        y: height * 0.79 - rotatedNorth * scale,
        depth: rotatedNorth,
      };
    }
    const camera = Math.max(0.2, 1 + rotatedNorth / (rangeNm * 2.8));
    const x = width / 2 + rotatedEast * scale * camera;
    const groundY = height * 0.79 - rotatedNorth * scale * Math.sin(pitch);
    const altitudeY = Math.max(-4, altitudeFt) / 10000 * scale * Math.cos(pitch) * 4.4;
    return { x, y: groundY - altitudeY, depth: rotatedNorth };
  }

  function safeRows(rows) {
    if (!Array.isArray(rows)) return [];
    const now = Date.now() / 1000;
    return rows.filter(row =>
      row && finite(row.latitude) && finite(row.longitude) && finite(row.altitude) &&
      finite(row.position_time) && row.position_time <= now && now - row.position_time <= 45 &&
      row.source !== 'fr24-api' && row.source !== 'practice');
  }

  function finitePoints(value) {
    return Array.isArray(value) ? value.filter(point => point && finite(point.t)) : [];
  }

  function observedMetric(point, key) {
    const value = point && point[key];
    return finite(value) && value >= 0 ? value : null;
  }

  function performanceSeries(points, key, bucketSeconds = 60) {
    const segments = [];
    let segment = [];
    for (const point of points) {
      const value = observedMetric(point, key);
      if (value === null) {
        if (segment.length) segments.push(segment);
        segment = [];
        continue;
      }
      if (segment.length && point.t - segment[segment.length - 1].t > bucketSeconds * 1.5) {
        segments.push(segment);
        segment = [];
      }
      segment.push({ t: point.t, value });
    }
    if (segment.length) segments.push(segment);
    return segments;
  }

  function planeFinderDashboardUrl(host) {
    if (typeof host !== 'string' || !host || host.trim() !== host || host.length > 253) {
      throw new TypeError('Enter a hostname or IP address without a URL scheme or port.');
    }
    if (host.includes(':')) {
      try {
        const url = new URL(`http://[${host}]:30053`);
        if (!url.hostname || url.port !== '30053') throw new Error('invalid host');
        return url.href;
      } catch (_error) {
        throw new TypeError('Enter a valid hostname or IP address.');
      }
    }
    const ipv4Like = /^\d+(?:\.\d+){3}$/.test(host);
    if (ipv4Like && host.split('.').some(part => Number(part) > 255)) {
      throw new TypeError('Enter a valid hostname or IP address.');
    }
    const validHost = host.split('.').every(label => label.length > 0 && label.length <= 63 &&
      /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/i.test(label));
    if (!validHost) throw new TypeError('Enter a valid hostname or IP address.');
    return `http://${host}:30053/`;
  }

  function receiverHealthItems(health) {
    const source = health && typeof health === 'object' ? health : {};
    return [
      ['GPS', source.gps],
      ['Receiver power', source.power],
      ['GPS survey', source.gps_survey],
    ].map(([label, item]) => {
      if (item && typeof item === 'object') {
        return [label, item.message ||
          [item.state, item.value].filter(value => value !== undefined && value !== null && value !== '').join(' · ') ||
          'Not reported by this receiver input.'];
      }
      return [label, item === undefined || item === null || item === ''
        ? 'Not reported by this receiver input.' : String(item)];
    });
  }

  function fitCanvas(canvas) {
    if (!canvas || typeof canvas.getContext !== 'function') return null;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(320, rect.width || 760);
    const height = Math.max(240, rect.height || 400);
    const ratio = Math.min(2, globalThis.devicePixelRatio || 1);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const context = canvas.getContext('2d');
    if (!context) return null;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    return { context, width, height };
  }

  function text(canvas, lines) {
    if (!canvas || !canvas.parentElement) return;
    const container = canvas.parentElement.querySelector('.receiver-view-text');
    if (!container) return;
    let list = container.querySelector('ul');
    if (!list) {
      list = canvas.ownerDocument.createElement('ul');
      container.replaceChildren(list);
    }
    list.replaceChildren(...lines.map(line => {
      const item = canvas.ownerDocument.createElement('li');
      item.textContent = line;
      return item;
    }));
  }

  function drawGrid(ctx, width, height, rangeNm, yaw = 0, pitch = 0.42) {
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = '#102638';
    ctx.fillRect(0, 0, width, height);
    ctx.save();
    ctx.translate(width / 2, height * 0.79);
    ctx.rotate(-yaw);
    ctx.strokeStyle = '#446174';
    ctx.lineWidth = 1;
    for (const ring of [0.25, 0.5, 0.75, 1]) {
      ctx.beginPath();
      const ellipseHeight = pitch < 0.01 ? height * ring * 0.35 : height * ring * 0.38 * Math.sin(pitch);
      ctx.ellipse(0, 0, width * ring * 0.35, ellipseHeight,
        0, Math.PI, Math.PI * 2);
      ctx.stroke();
    }
    ctx.beginPath();
    ctx.moveTo(0, -height * 0.55);
    ctx.lineTo(0, 0);
    ctx.moveTo(-width * 0.36, 0);
    ctx.lineTo(width * 0.36, 0);
    ctx.stroke();
    ctx.restore();
    ctx.fillStyle = '#b5cbd7';
    ctx.font = '12px system-ui, sans-serif';
    ctx.fillText('N', width / 2 - 4, height * 0.13);
    ctx.fillText('E', width * 0.87, height * 0.78);
    ctx.fillText('S', width / 2 - 4, height * 0.93);
    ctx.fillText('W', width * 0.11, height * 0.78);
    ctx.fillText(`Range ${rangeNm} NM`, 14, height - 13);
    ctx.beginPath();
    ctx.arc(width / 2, height * 0.79, 5, 0, Math.PI * 2);
    ctx.fillStyle = '#ffffff';
    ctx.fill();
  }

  function altitudeColour(altitude) {
    const hue = Math.max(0, Math.min(120, 120 - Math.max(0, altitude) / 400));
    return `hsl(${hue} 78% 61%)`;
  }

  function drawPerspective(canvas, rows, config, options) {
    const sized = fitCanvas(canvas);
    if (!sized) return;
    const { context: ctx, width, height } = sized;
    const rangeNm = options.rangeNm;
    drawGrid(ctx, width, height, rangeNm, options.yaw, options.pitch);
    const station = config && {
      latitude: config.latitude,
      longitude: config.longitude,
    };
    const visible = safeRows(rows).map(row => {
      const position = relativePosition(station, row);
      const altitudeAboveStation = row.altitude - (finite(config?.altitude_ft) ? config.altitude_ft : 0);
      const point = projectPerspective(position, altitudeAboveStation, {
        width, height, rangeNm, yaw: options.yaw, pitch: options.pitch,
      });
      return point ? { row, point } : null;
    }).filter(Boolean).sort((a, b) => a.point.depth - b.point.depth);
    for (const { row, point } of visible) {
      ctx.beginPath();
      ctx.arc(point.x, point.y, 3.5, 0, Math.PI * 2);
      ctx.fillStyle = altitudeColour(row.altitude);
      ctx.fill();
    }
    const lines = visible.slice(0, 80).map(({ row }) => {
      const pos = relativePosition(station, row);
      const label = row.callsign || row.icao || 'Aircraft';
      return `${label} · ${Math.round(pos.distance_nm)} NM · ${Math.round(pos.bearing_deg)}° · ${Math.round(row.altitude).toLocaleString()} ft`;
    });
    text(canvas, lines.length ? lines : ['No fresh local aircraft positions with measured altitude are within this view.']);
    return visible.length;
  }

  function drawCoverage(canvas, coverage) {
    const sized = fitCanvas(canvas);
    if (!sized) return;
    const { context: ctx, width, height } = sized;
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = '#102638';
    ctx.fillRect(0, 0, width, height);
    const points = Array.isArray(coverage && coverage.points) ? coverage.points.slice(0, 768) : [];
    const centreX = width / 2;
    const centreY = height * 0.74;
    const radius = Math.min(width, height) * 0.38;
    const altitudeScale = height * 0.42 / Math.max(10000,
      ...points.map(point => finite(point.altitude_max_ft) ? point.altitude_max_ft : 0));
    ctx.strokeStyle = '#446174';
    ctx.fillStyle = '#b5cbd7';
    ctx.font = '12px system-ui, sans-serif';
    for (const ring of [0.25, 0.5, 0.75, 1]) {
      ctx.beginPath();
      ctx.ellipse(centreX, centreY, radius * ring, radius * ring * 0.5, 0, 0, Math.PI * 2);
      ctx.stroke();
    }
    for (const altitude of [10000, 20000, 30000, 40000]) {
      const y = centreY - altitude * altitudeScale;
      if (y < 12) continue;
      ctx.beginPath();
      ctx.moveTo(centreX - radius * 0.77, y);
      ctx.lineTo(centreX + radius * 0.77, y);
      ctx.strokeStyle = '#304b5d';
      ctx.stroke();
      ctx.fillStyle = '#b5cbd7';
      ctx.fillText(`${Math.round(altitude / 1000)}k ft`, 8, y + 4);
    }
    for (const [label, x, y] of [
      ['N', centreX, centreY - radius * 0.5 - 8], ['E', centreX + radius + 9, centreY],
      ['S', centreX, centreY + radius * 0.5 + 18], ['W', centreX - radius - 17, centreY],
    ]) ctx.fillText(label, x, y);
    const maxRange = Math.max(1, ...points.map(point => finite(point.range_nm) ? point.range_nm : 0));
    const lines = points.map(point => {
      const bearing = (point.bearing_sector * 22.5 + 11.25) * Math.PI / 180;
      const distance = Math.max(0, point.range_nm || 0) / maxRange;
      const x = centreX + Math.sin(bearing) * radius * distance;
      const groundY = centreY - Math.cos(bearing) * radius * 0.5 * distance;
      const altitude = Math.max(0, point.altitude_max_ft || 0);
      const y = groundY - altitude * altitudeScale;
      const alt = (point.altitude_min_ft + point.altitude_max_ft) / 2;
      ctx.beginPath();
      ctx.moveTo(x, groundY);
      ctx.lineTo(x, y);
      ctx.strokeStyle = altitudeColour(alt);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(x, y, Math.min(11, 3 + Math.sqrt(Math.max(1, point.aircraft || 1))), 0, Math.PI * 2);
      ctx.fillStyle = altitudeColour(alt);
      ctx.globalAlpha = 0.8;
      ctx.fill();
      ctx.globalAlpha = 1;
      return `${Math.round(point.bearing_sector * 22.5 + 11.25)}° bearing · ${Math.round(point.range_nm)} NM · ${Math.round(point.altitude_min_ft).toLocaleString()}–${Math.round(point.altitude_max_ft).toLocaleString()} ft · ${point.aircraft} aircraft`;
    });
    text(canvas, lines.length ? lines : [coverage && coverage.history_enabled === false
      ? 'Turn on receiver history to build a coverage view.'
      : coverage && coverage.message || 'No measured position and altitude samples are available yet.']);
    return points.length;
  }

  function drawPerformance(canvas, report) {
    const sized = fitCanvas(canvas);
    if (!sized) return;
    const { context: ctx, width, height } = sized;
    const points = finitePoints(report && report.points).slice(-1440);
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, width, height);
    ctx.strokeStyle = '#dce3e9';
    ctx.fillStyle = '#596b7c';
    ctx.font = '12px system-ui, sans-serif';
    const left = 76, right = width - 15, top = 18, bottom = height - 30;
    const bucketSeconds = finite(report?.bucket_seconds) && report.bucket_seconds > 0
      ? report.bucket_seconds : 60;
    const startTime = points[0]?.t || 0;
    const endTime = points[points.length - 1]?.t || startTime;
    const timeSpan = Math.max(bucketSeconds, endTime - startTime);
    const bands = [
      ['mode_s', 'Mode S', '#087f6b'],
      ['mode_ac', 'Mode A/C', '#ae6a19'],
      ['aircraft', 'Aircraft', '#3c74a8'],
      ['input_bytes', 'Data bytes', '#8a55a2'],
    ];
    const bandHeight = (bottom - top) / bands.length;
    bands.forEach(([key, label, colour], bandIndex) => {
      const yTop = top + bandIndex * bandHeight;
      const yBottom = yTop + bandHeight - 5;
      ctx.strokeStyle = '#dce3e9';
      ctx.beginPath();
      ctx.moveTo(left, yBottom);
      ctx.lineTo(right, yBottom);
      ctx.stroke();
      ctx.fillStyle = '#596b7c';
      ctx.fillText(label, 5, yTop + bandHeight * 0.55);
      const segments = performanceSeries(points, key, bucketSeconds);
      const samples = segments.flat();
      if (!samples.length) {
        ctx.fillText('No measured samples', left + 6, yTop + bandHeight * 0.55);
        return;
      }
      const maximum = Math.max(1, ...samples.map(sample => sample.value));
      ctx.strokeStyle = colour;
      ctx.fillStyle = colour;
      for (const segment of segments) {
        ctx.beginPath();
        segment.forEach((sample, index) => {
          const x = left + (right - left) * (sample.t - startTime) / timeSpan;
          const y = yBottom - (yBottom - yTop - 8) * sample.value / maximum;
          if (index === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
          ctx.moveTo(x + 2, y);
          ctx.arc(x, y, 2, 0, Math.PI * 2);
        });
        ctx.stroke();
        ctx.fill();
      }
    });
    ctx.fillStyle = '#596b7c';
    ctx.fillText('Older', left, height - 8);
    ctx.fillText('Now', right - 22, height - 8);
    const metricText = (point, key) => {
      const value = observedMetric(point, key);
      return value === null ? 'unavailable' : value.toLocaleString();
    };
    const lines = points.slice(-36).reverse().map(point =>
      `${new Date(point.t * 1000).toLocaleTimeString()} · Mode S ${metricText(point, 'mode_s')} · Mode A/C ${metricText(point, 'mode_ac')} · Aircraft ${metricText(point, 'aircraft')} · Decoded bytes ${metricText(point, 'input_bytes')}`);
    if (!points.length) {
      text(canvas, [report && report.history_enabled === false
        ? 'Turn on receiver history to build the 24-hour chart.'
        : 'No receiver history has been recorded yet.']);
      return 0;
    }
    const totals = Object.fromEntries(bands.map(([key, label]) => {
      const values = points.map(point => observedMetric(point, key)).filter(value => value !== null);
      return [key, { label, observations: values.length,
        text: values.length ? values.reduce((sum, value) => sum + value, 0).toLocaleString() : 'unavailable' }];
    }));
    const downlinks = {};
    for (const point of points) {
      for (const [type, count] of Object.entries(point.df_counts || {})) {
        if (finite(Number(count))) downlinks[type] = (downlinks[type] || 0) + Number(count);
      }
    }
    const breakdown = Object.entries(downlinks)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 8)
      .map(([type, count]) => `DF${type.replace(/^DF/i, '')} ${count.toLocaleString()}`)
      .join(' · ');
    lines.unshift(`Totals · ${bands.map(([key]) => `${totals[key].label} ${totals[key].text} (${totals[key].observations} observed buckets)`).join(' · ')}`);
    if (totals.input_bytes.observations) {
      const measuredSeconds = totals.input_bytes.observations * bucketSeconds;
      const decodedBytesPerSecond = points.reduce((sum, point) => {
        const value = observedMetric(point, 'input_bytes');
        return sum + (value === null ? 0 : value);
      }, 0) / measuredSeconds;
      lines.unshift(`Average decoded input ${decodedBytesPerSecond.toFixed(1)} bytes/s · not RF bandwidth`);
    }
    if (breakdown) lines.unshift(`Downlink types · ${breakdown}`);
    text(canvas, lines);
    return points.length;
  }

  function mount(root, services) {
    if (!root || !services) throw new TypeError('Receiver views need a root element and data services.');
    const doc = root.ownerDocument;
    root.innerHTML = `
      <div class="receiver-views">
        <header class="receiver-view-heading">
          <div><h2>Receiver views</h2><p class="muted">Local traffic received by this station.</p></div>
        </header>
        <nav class="receiver-view-tabs" aria-label="Receiver views">
          <button type="button" class="secondary" data-view="perspective">2D / 3D traffic</button>
          <button type="button" class="secondary" data-view="coverage">3D polar coverage</button>
          <button type="button" class="secondary" data-view="performance">Performance · 24h</button>
        </nav>
        <p class="note" data-status role="status" aria-live="polite"></p>
        <section data-panel="perspective">
          <p class="muted">Bird’s-eye view with selectable perspective. Points use fresh aircraft positions and transmitted altitude. Drag on the canvas to rotate the view.</p>
          <div class="receiver-view-controls"><label for="receiver-range">View range</label><select id="receiver-range"><option value="50">50 NM</option><option value="100">100 NM</option><option value="150" selected>150 NM</option><option value="250">250 NM</option><option value="500">500 NM</option></select><button type="button" class="secondary" data-projection>Switch to 2D</button></div>
          <canvas data-canvas="perspective" role="img" aria-label="Local receiver aircraft plotted by bearing, distance and transmitted altitude"></canvas>
          <div class="receiver-view-text" role="group" aria-label="Aircraft in view"></div>
        </section>
        <section data-panel="coverage" hidden>
          <p class="muted">Observed receiver coverage grouped by bearing, range and transmitted altitude during the last 24 hours. Height is shown vertically. It records observed aircraft and does not measure obstructions.</p>
          <canvas data-canvas="coverage" role="img" aria-label="Observed aircraft coverage by bearing, range and altitude"></canvas>
          <div class="receiver-view-text" role="group" aria-label="Coverage observations"></div>
          <p data-coverage-note class="muted"></p>
        </section>
        <section data-panel="performance" hidden>
          <p class="muted">Received Mode S and Mode A/C message counts and distinct aircraft, grouped by minute. Decoded byte volume is separate from radio-frequency bandwidth.</p>
          <p data-live-rates></p>
          <div class="receiver-health" data-health aria-live="polite"></div>
          <section class="receiver-dashboard" aria-labelledby="receiver-dashboard-title">
            <h3 id="receiver-dashboard-title">Plane Finder client dashboard</h3>
            <p class="muted">Open the local dashboard on this computer or enter the host running the Plane Finder client. The dashboard is opened only when you select the button.</p>
            <div class="receiver-view-controls">
              <label for="receiver-dashboard-host">Dashboard host</label>
              <input id="receiver-dashboard-host" type="text" value="127.0.0.1" autocomplete="off" spellcheck="false">
              <button type="button" class="secondary" data-open-dashboard>Open Plane Finder client dashboard</button>
            </div>
            <p data-dashboard-status class="muted" role="status" aria-live="polite"></p>
          </section>
          <canvas data-canvas="performance" role="img" aria-label="24-hour received aircraft and message history"></canvas>
          <div class="receiver-view-text" role="group" aria-label="Recent receiver counts"></div>
          <p data-performance-note class="muted"></p>
        </section>
      </div>`;
    const panel = name => root.querySelector(`[data-panel="${name}"]`);
    const canvas = name => root.querySelector(`[data-canvas="${name}"]`);
    const statusNode = root.querySelector('[data-status]');
    const healthNode = root.querySelector('[data-health]');
    const rangeControl = root.querySelector('#receiver-range');
    const dashboardHost = root.querySelector('#receiver-dashboard-host');
    const dashboardStatus = root.querySelector('[data-dashboard-status]');
    const state = {
      active: false, view: 'perspective', status: null, config: null, performance: null, coverage: null,
      loading: new Map(), nextFetch: new Map(), projection: '3d',
      rangeNm: 150, yaw: 0, pitch: 0.42, pointer: null, cleaned: false,
    };

    function eligible() {
      const page = root.closest?.('.page');
      return state.active && !root.hidden && !(page && page.hidden) &&
        (!doc || !doc.hidden);
    }

    function renderActive() {
      if (!state.view) return;
      for (const name of Object.keys(VIEW_NAMES)) panel(name).hidden = name !== state.view;
      if (state.view === 'perspective') {
        const live = isLiveReceiver(state.status);
        const count = drawPerspective(canvas('perspective'), live ? state.status.aircraft : [],
          state.config, state);
        statusNode.textContent = count
          ? `${count} local aircraft with fresh positions and altitude in this view.`
          : live ? 'Waiting for fresh local aircraft with positions and altitude.' : 'Start live reception to see aircraft in this view.';
      } else if (state.view === 'coverage') {
        const count = drawCoverage(canvas('coverage'), state.coverage);
        const bins = state.coverage?.points?.length || 0;
        statusNode.textContent = count
          ? `${bins} bearing and altitude groups from up to 24 hours of receiver history.`
          : state.coverage?.message || (state.coverage?.history_enabled === false
            ? 'Receiver history is turned off.' : 'No coverage samples are available yet.');
      } else {
        const count = drawPerformance(canvas('performance'), state.performance);
        const points = finitePoints(state.performance?.points);
        const dfTypes = new Set();
        for (const point of points) {
          for (const [type, count] of Object.entries(point.df_counts || {})) {
            if (count > 0) dfTypes.add(type);
          }
        }
        statusNode.textContent = count
          ? `${count} one-minute samples · downlink types ${[...dfTypes].sort().join(', ') || 'unavailable'}.`
          : state.performance?.message || (state.performance?.history_enabled === false
            ? 'Receiver history is turned off.' : 'No performance history is available yet.');
        renderHealth();
      }
    }

    function renderHealth() {
      const quality = isLiveReceiver(state.status) ? state.status.quality : null;
      const rates = quality?.message_rates || {};
      const rate = (value, unit) => finite(value) ? value.toLocaleString() + unit : 'unavailable';
      const formats = Object.entries(quality?.df_counts_60s || {})
        .filter(([, count]) => finite(count) && count > 0)
        .map(([format, count]) => format + ' ' + count.toLocaleString());
      root.querySelector('[data-live-rates]').textContent = [
        'Last 60 seconds', 'Mode S ' + rate(rates.mode_s, '/s'), 'Mode A/C ' + rate(rates.mode_ac, '/s'),
        'Input ' + rate(rates.bytes, ' bytes/s'), formats.join(', ') || 'Downlink formats unavailable'
      ].join(' · ');
      const inputs = receiverHealthItems(state.status?.receiver_health);
      healthNode.replaceChildren(...inputs.map(([label, value]) => {
        const line = doc.createElement('p');
        line.textContent = `${label}: ${value}`;
        return line;
      }));
    }

    root.querySelector('[data-open-dashboard]').addEventListener('click', () => {
      try {
        const url = planeFinderDashboardUrl(dashboardHost.value);
        const link = doc.createElement('a');
        link.href = url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.hidden = true;
        dashboardStatus.parentElement.appendChild(link);
        link.click();
        link.remove();
        dashboardStatus.textContent = `Opened ${url}`;
      } catch (error) {
        dashboardStatus.textContent = error.message;
        dashboardHost.focus();
      }
    });

    async function load(name) {
      const fn = name === 'coverage' ? services.fetchCoverage : services.fetchPerformance;
      if (typeof fn !== 'function' || !state.status || state.loading.has(name)) return;
      const previous = state.nextFetch.get(name) || 0;
      if (Date.now() < previous) return;
      const request = {};
      state.loading.set(name, request);
      statusNode.textContent = 'Loading receiver history…';
      try {
        const value = await fn();
        if (state.cleaned || state.loading.get(name) !== request) return;
        if (name === 'coverage') state.coverage = value;
        else state.performance = value;
        state.nextFetch.set(name, Date.now() + 60000);
        if (state.view === name && eligible()) renderActive();
      } catch (error) {
        if (state.cleaned || state.loading.get(name) !== request) return;
        if (state.view === name && eligible()) statusNode.textContent = `Receiver history could not be loaded. ${error && error.message || 'Try again later.'}`;
        state.nextFetch.set(name, Date.now() + 15000);
      } finally {
        if (state.loading.get(name) === request) state.loading.delete(name);
      }
    }

    function show(name) {
      if (!Object.prototype.hasOwnProperty.call(VIEW_NAMES, name)) return false;
      root.hidden = false;
      state.view = name;
      for (const button of root.querySelectorAll('[data-view]')) {
        const selected = button.getAttribute('data-view') === name;
        button.setAttribute('aria-pressed', String(selected));
      }
      if (!eligible()) {
        return true;
      }
      if (name === 'perspective') renderActive();
      else {
        renderActive();
        load(name);
      }
      return true;
    }

    for (const button of root.querySelectorAll('[data-view]')) {
      button.addEventListener('click', () => show(button.getAttribute('data-view')));
    }
    rangeControl.addEventListener('change', () => {
      state.rangeNm = Number(rangeControl.value) || 150;
      renderActive();
    });
    root.querySelector('[data-projection]').addEventListener('click', event => {
      state.projection = state.projection === '3d' ? '2d' : '3d';
      state.pitch = state.projection === '3d' ? 0.42 : 0;
      event.currentTarget.textContent = state.projection === '3d' ? 'Switch to 2D' : 'Switch to 3D';
      renderActive();
    });

    const perspectiveCanvas = canvas('perspective');
    perspectiveCanvas.addEventListener('pointerdown', event => {
      state.pointer = { x: event.clientX, y: event.clientY };
      perspectiveCanvas.setPointerCapture?.(event.pointerId);
    });
    perspectiveCanvas.addEventListener('pointermove', event => {
      if (!state.pointer || !eligible() || state.view !== 'perspective') return;
      state.yaw += (event.clientX - state.pointer.x) * 0.7;
      state.pitch = Math.max(0, Math.min(0.95, state.pitch + (event.clientY - state.pointer.y) * 0.004));
      state.pointer = { x: event.clientX, y: event.clientY };
      renderActive();
    });
    perspectiveCanvas.addEventListener('pointerup', () => { state.pointer = null; });
    perspectiveCanvas.addEventListener('pointercancel', () => { state.pointer = null; });

    function update(status, config) {
      if (['latitude', 'longitude', 'altitude_ft'].some(key => state.config?.[key] !== config?.[key])) {
        state.coverage = null;
        state.nextFetch.delete('coverage');
        state.loading.delete('coverage');
        if (state.view === 'coverage' && eligible()) drawCoverage(canvas('coverage'), null);
      }
      state.status = status || null;
      state.config = config || null;
      if (!eligible()) {
        statusNode.textContent = state.status?.input === 'iq-file'
          ? 'Recorded playback is excluded from live receiver views.'
          : 'Live receiver views are paused.';
        if (state.view === 'perspective') drawPerspective(canvas('perspective'), [], state.config, state);
        return;
      }
      if (!status) {
        if (state.view === 'perspective') drawPerspective(canvas('perspective'), [], config, state);
        if (state.view === 'performance') renderHealth();
        statusNode.textContent = 'Receiver disconnected. Live readings are unavailable.';
        return;
      }
      if (state.view === 'perspective') renderActive();
      if (state.view === 'performance') renderHealth();
      if (state.view && state.view !== 'perspective') load(state.view);
    }

    function setActive(active) {
      state.active = Boolean(active);
      if (!state.active) return;
      if (state.view) show(state.view);
    }

    function close() {
      state.cleaned = true;
      state.active = false;
      root.hidden = true;
    }

    return { show, update, setActive, close, state };
  }

  return {
    mount,
    relativePosition,
    projectPerspective,
    isLiveReceiver,
    observedMetric,
    performanceSeries,
    planeFinderDashboardUrl,
    receiverHealthItems,
    safeRows,
    drawPerspective,
    drawCoverage,
    drawPerformance,
  };
});
