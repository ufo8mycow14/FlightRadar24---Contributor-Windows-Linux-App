/* Detach one workspace widget while keeping its owner and other panels live. */
(() => {
  'use strict';
  const stateKey = 'frw-workspace-detached-v1';
  const route = new URLSearchParams(location.search);
  const panelId = route.get('workspace') || '';
  const requestedOwner = route.get('owner') || '';
  const isPopup = Boolean(panelId && requestedOwner && window.opener && !window.opener.closed);
  let ownerId = '';
  let items = new Map();
  let onSelection = null;
  let popupChannel = null;
  const openPopups = new Map();
  const detachedIds = new Set();
  const desiredIds = new Set();
  function readState() {
    try { const state = JSON.parse(localStorage.getItem(stateKey) || '{}'); return state && typeof state === 'object' ? state : {}; }
    catch { return {}; }
  }
  function writeState(state) {
    try { localStorage.setItem(stateKey, JSON.stringify(state)); } catch { /* Browser storage can be unavailable. */ }
  }
  function loadLayout() {
    try { return JSON.parse(localStorage.getItem('frw-workspace-layout-v1') || '{}'); } catch { return {}; }
  }
  function channelFor(id, owner) { return new BroadcastChannel('frw-workspace-window-v1:' + owner + ':' + id); }
  function saveDesired() {
    const state = readState();
    writeState({...state, owner: ownerId, desired: [...desiredIds], detached: [...detachedIds]});
  }
  function notifyRestoreAvailable() {
    const restore = [...desiredIds].filter(id => items.has(id) && !detachedIds.has(id));
    window.dispatchEvent(new CustomEvent('frw-workspace-restore-available', {detail: {ids: restore}}));
  }
  function setDetached(id, detached) {
    if (!items.has(id)) return;
    if (detached) detachedIds.add(id); else detachedIds.delete(id);
    const item = items.get(id);
    item.node.classList.toggle('workspace-is-detached', detached);
    if (detached) item.node.hidden = true;
    else {
      const entry = loadLayout().widgets?.find(widget => widget.id === id);
      item.node.hidden = entry?.visible === false;
    }
    saveDesired();
    window.dispatchEvent(new CustomEvent('frw-workspace-detached', {detail: {id, detached}}));
    notifyRestoreAvailable();
  }
  function geometryFor(id) {
    const saved = readState().geometry?.[id] || {};
    const width = Number.isFinite(saved.width) ? Math.max(440, saved.width) : 1080;
    const height = Number.isFinite(saved.height) ? Math.max(360, saved.height) : 820;
    const left = Number.isFinite(saved.left) ? saved.left : Math.max(0, (screen.availWidth - width) / 2);
    const top = Number.isFinite(saved.top) ? saved.top : Math.max(0, (screen.availHeight - height) / 2);
    return {left, top, width, height};
  }
  function rememberGeometry(id, win) {
    if (!win || win.closed) return;
    const state = readState();
    const geometry = state.geometry && typeof state.geometry === 'object' ? state.geometry : {};
    const next = {left: Number.isFinite(win.screenX) ? win.screenX : 0,
      top: Number.isFinite(win.screenY) ? win.screenY : 0,
      width: Number.isFinite(win.outerWidth) ? win.outerWidth : 1080,
      height: Number.isFinite(win.outerHeight) ? win.outerHeight : 820};
    if (JSON.stringify(geometry[id]) === JSON.stringify(next)) return;
    geometry[id] = next;
    writeState({...state, geometry});
  }
  function popupName(id) {
    return 'frw-workspace-' + ownerId + '-' + id.replace(/[^a-z0-9-]/gi, '-');
  }
  function popupUrl(id) {
    const url = new URL('/', location.origin);
    url.searchParams.set('workspace', id);
    url.searchParams.set('owner', ownerId);
    return url.href;
  }
  function attachWindow(id, win) {
    const previous = openPopups.get(id);
    previous?.channel?.close();
    const channel = channelFor(id, ownerId);
    const entry = {win, channel};
    openPopups.set(id, entry);
    setDetached(id, true);
    channel.onmessage = event => {
      if (!event.data || typeof event.data.type !== 'string') return;
      if (event.data.type === 'ready') {
        rememberGeometry(id, win);
        win.focus();
      } else if (event.data.type === 'return') {
        desiredIds.delete(id);
        saveDesired();
        rememberGeometry(id, win);
        channel.close();
        openPopups.delete(id);
        setDetached(id, false);
        if (!win.closed) win.close();
      } else if (event.data.type === 'closed') {
        setDetached(id, false);
        window.setTimeout(() => {
          if (win.closed && openPopups.get(id) === entry) {
            channel.close();
            openPopups.delete(id);
            notifyRestoreAvailable();
          }
        }, 1200);
      } else if (event.data.type === 'geometry') {
        const frame = event.data.geometry;
        if (frame && typeof frame === 'object') rememberGeometry(id, {
          closed: false, screenX: frame.screenX, screenY: frame.screenY,
          outerWidth: frame.outerWidth, outerHeight: frame.outerHeight,
        });
      } else if (event.data.type === 'selection' && /^[A-Fa-f0-9]{6}$/.test(event.data.icao)) {
        const detail = {icao: event.data.icao.toUpperCase(), sourceWindowId: id};
        if (onSelection) onSelection(detail.icao, id);
        else window.dispatchEvent(new CustomEvent('frw-workspace-selection', {detail}));
      }
    };
    const watchClose = window.setInterval(() => {
      if (!win.closed) { rememberGeometry(id, win); return; }
      window.clearInterval(watchClose);
      if (openPopups.get(id) !== entry) return;
      channel.close();
      openPopups.delete(id);
      setDetached(id, false);
    }, 800);
  }
  function open(id) {
    if (!items.has(id)) return false;
    desiredIds.add(id);
    ownerId ||= globalThis.crypto?.randomUUID?.() || Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);
    saveDesired();
    const existing = openPopups.get(id);
    if (existing?.win && !existing.win.closed) { existing.win.focus(); return true; }
    const geometry = geometryFor(id);
    const features = 'popup=yes,width=' + geometry.width + ',height=' + geometry.height +
      ',left=' + geometry.left + ',top=' + geometry.top + ',resizable=yes,scrollbars=yes';
    let win = null;
    try { win = window.open('', popupName(id), features); } catch { /* Browser may reject a popup. */ }
    if (!win) {
      window.dispatchEvent(new CustomEvent('frw-workspace-popup-blocked', {detail: {id, label: items.get(id).label}}));
      return false;
    }
    let currentUrl = '';
    try { currentUrl = win.location.href; } catch { /* The name belongs to this app. */ }
    if (currentUrl === 'about:blank' || !currentUrl.startsWith(location.origin + '/')) {
      win.location.replace(popupUrl(id));
    } else {
      const current = new URL(currentUrl);
      if (current.searchParams.get('workspace') !== id || current.searchParams.get('owner') !== ownerId)
        win.location.replace(popupUrl(id));
    }
    attachWindow(id, win);
    return true;
  }
  function publishSelection(icao) {
    if (!/^[A-Fa-f0-9]{6}$/.test(String(icao))) return;
    const message = {type: 'selection', icao: String(icao).toUpperCase()};
    if (isPopup) { popupChannel?.postMessage(message); return; }
    for (const entry of openPopups.values()) entry.channel.postMessage(message);
  }
  function returnToWorkspace() {
    if (!isPopup) return false;
    if (!window.opener || window.opener.closed) {
      const state = readState();
      const desired = new Set(state.desired || state.detached || []);
      desired.delete(panelId);
      writeState({...state, desired: [...desired]});
      const url = new URL('/', location.origin);
      location.assign(url.href);
      return true;
    }
    popupChannel?.postMessage({type: 'return'});
    window.setTimeout(() => window.close(), 80);
    return true;
  }
  function init({widgets = [], onAircraftSelection} = {}) {
    items = new Map(widgets.filter(item => item?.id && item.node instanceof Element).map(item => [item.id, item]));
    onSelection = typeof onAircraftSelection === 'function' ? onAircraftSelection : null;
    if (isPopup && items.has(panelId)) {
      popupChannel = channelFor(panelId, requestedOwner);
      popupChannel.onmessage = event => {
        if (event.data?.type === 'selection' && /^[A-Fa-f0-9]{6}$/.test(event.data.icao))
          window.dispatchEvent(new CustomEvent('frw-workspace-selection', {detail: {icao: event.data.icao.toUpperCase(), sourceWindowId: panelId}}));
      };
      popupChannel.postMessage({type: 'ready'});
      window.addEventListener('pagehide', () => popupChannel?.postMessage({type: 'closed'}), {once: true});
      window.addEventListener('resize', () => popupChannel?.postMessage({type: 'geometry', geometry: {
        screenX: window.screenX, screenY: window.screenY, outerWidth: window.outerWidth, outerHeight: window.outerHeight}}));
      window.addEventListener('beforeunload', () => popupChannel?.close(), {once: true});
      window.dispatchEvent(new CustomEvent('frw-workspace-panel-open', {detail: {id: panelId}}));
    } else if (!isPopup) {
      const state = readState();
      ownerId = state.owner || '';
      const savedIds = state.desired || state.detached || [];
      for (const id of savedIds) if (items.has(id)) desiredIds.add(id);
      // app.js consumes a bearer from the URL fragment and stores it in
      // sessionStorage. Deferred scripts run in document order, but this file
      // precedes app.js; wait until DOMContentLoaded so a newly opened same-
      // origin popup inherits the authenticated sessionStorage snapshot.
      const restoreSavedWindows = () => {
        if (desiredIds.size) {
          ownerId ||= globalThis.crypto?.randomUUID?.() || Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);
          saveDesired();
          for (const id of desiredIds) open(id);
        }
        notifyRestoreAvailable();
      };
      // Deferred scripts execute with readyState === "interactive", before
      // DOMContentLoaded. Only restore immediately after the full load event.
      if (document.readyState !== 'complete')
        document.addEventListener('DOMContentLoaded', restoreSavedWindows, {once: true});
      else
        restoreSavedWindows();
    }
    return {isPopup, panelId: isPopup ? panelId : '', open, returnToWorkspace, publishSelection,
      isDetached: id => detachedIds.has(id)};
  }
  function sendTo(id, data) {
    const target = openPopups.get(id)?.win;
    if (target && !target.closed) target.postMessage(data, location.origin);
  }
  const owns = source => [...openPopups.values()].some(entry => entry.win === source && !source.closed);
  window.WorkspaceWindows = {init, open, publishSelection, returnToWorkspace, sendTo, owns};
})();
