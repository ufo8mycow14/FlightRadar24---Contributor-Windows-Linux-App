'use strict';

const DetailsWindow = (() => {
  let root = null;
  let ownerDocument = null;
  let ownerWindow = null;
  let popup = null;
  let originalParent = null;
  let originalNextSibling = null;
  let titleObserver = null;
  let cleanupObserver = null;
  let selectionObserver = null;
  let lastSelectionKey = '';
  let status = null;
  const preferenceKey = 'frw-aircraft-details-window-v1';
  const windowName = 'flight-radar-aircraft-details-' +
    (globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`);

  function setStatus(message) {
    if (!status || !status.isConnected) {
      status = ownerDocument.createElement('span');
      status.className = 'detail-window-status';
      status.setAttribute('role', 'status');
      status.setAttribute('aria-live', 'polite');
      root.querySelector('.details-header').append(status);
    }
    status.textContent = message;
  }

  function readPreference() {
    try {
      const value = JSON.parse(ownerWindow.localStorage.getItem(preferenceKey) || '{}');
      return value && typeof value === 'object' ? value : {};
    } catch (_) {
      return {};
    }
  }

  function savePreference(changes) {
    try {
      ownerWindow.localStorage.setItem(preferenceKey, JSON.stringify({...readPreference(), ...changes}));
    } catch (_) {
      // The popup remains usable when browser storage is unavailable.
    }
  }

  function availableScreen() {
    const screen = ownerWindow.screen || {};
    return {
      left: Number.isFinite(screen.availLeft) ? screen.availLeft : 0,
      top: Number.isFinite(screen.availTop) ? screen.availTop : 0,
      width: Number.isFinite(screen.availWidth) && screen.availWidth > 0 ? screen.availWidth : 1280,
      height: Number.isFinite(screen.availHeight) && screen.availHeight > 0 ? screen.availHeight : 800,
      isExtended: typeof screen.isExtended === 'boolean' ? screen.isExtended : undefined,
    };
  }

  function popupGeometry() {
    const screen = availableScreen();
    const saved = readPreference().geometry;
    const wellFormed = saved && ['left', 'top', 'width', 'height'].every(key => Number.isFinite(saved[key])) &&
      saved.width >= 360 && saved.height >= 420 &&
      Math.abs(saved.left) <= 32768 && Math.abs(saved.top) <= 32768 &&
      saved.width <= 8192 && saved.height <= 8192;
    const onOwnerScreen = wellFormed && saved.left >= screen.left && saved.top >= screen.top &&
      saved.left + saved.width <= screen.left + screen.width &&
      saved.top + saved.height <= screen.top + screen.height;
    const extendedDesktop = screen.isExtended === true;
    const displayPresenceUnknown = screen.isExtended === undefined;
    // Reuse a previously observed rectangle on an extended or unreported desktop.
    // The browser constrains requested window coordinates when a saved display is unavailable.
    if (wellFormed && (onOwnerScreen || extendedDesktop || displayPresenceUnknown)) return saved;
    const width = Math.min(520, screen.width);
    const height = Math.min(820, screen.height);
    return {
      left: screen.left + Math.max(0, (screen.width - width) / 2),
      top: screen.top + Math.max(0, (screen.height - height) / 2),
      width,
      height,
    };
  }

  function rememberGeometry(target = popup) {
    if (!target || target.closed) return;
    const geometry = {
      left: Number(target.screenX),
      top: Number(target.screenY),
      width: Number(target.outerWidth),
      height: Number(target.outerHeight),
    };
    if (Object.values(geometry).every(Number.isFinite)) savePreference({geometry});
  }

  function offerReopen() {
    if (!root || root.hidden || popup || !readPreference().detached) return;
    const button = root.querySelector('#details-detach');
    if (button) button.textContent = 'Reopen detached window';
    setStatus('Aircraft details were detached previously. Select Reopen detached window to open them again.');
  }

  function selectionKey() {
    return [root?.querySelector('#detail-callsign')?.textContent,
      root?.querySelector('#detail-subtitle')?.textContent].join('\u0000');
  }

  function restoreOnSelection(records = []) {
    const currentSelection = selectionKey();
    const selectionChanged = currentSelection !== lastSelectionKey;
    const becameVisible = records.some(record => record.target === root && record.attributeName === 'hidden') && !root.hidden;
    if (!selectionChanged && !becameVisible) return false;
    lastSelectionKey = currentSelection;
    if (!root || root.hidden || popup || !readPreference().detached) return false;
    const button = root.querySelector('#details-detach');
    if (button) button.textContent = 'Reopen detached window';
    if (detach({restoring: true})) return true;
    offerReopen();
    return false;
  }

  function preparePopup(document) {
    document.title = 'Aircraft details';
    document.documentElement.lang = ownerDocument.documentElement.lang || 'en-AU';
    for (const stylesheet of ownerDocument.querySelectorAll('link[rel="stylesheet"]')) {
      const link = document.createElement('link');
      link.rel = 'stylesheet';
      link.href = stylesheet.href;
      document.head.append(link);
    }
    const popupStylesheet = document.createElement('link');
    popupStylesheet.rel = 'stylesheet';
    popupStylesheet.href = '/details-popup.css';
    document.head.append(popupStylesheet);

    const skipLink = document.createElement('a');
    skipLink.className = 'skip';
    skipLink.href = '#detail-scroll';
    skipLink.textContent = 'Skip to aircraft details';
    document.body.append(skipLink);
    document.body.classList.add('details-open');
    document.body.setAttribute('aria-label', 'Selected aircraft details');
  }

  function dock({focusReturn = true, closeWindow = true, clearPreference = false} = {}) {
    if (!root || !originalParent) return;
    const previousPopup = popup;
    rememberGeometry(previousPopup);
    titleObserver?.disconnect();
    titleObserver = null;
    cleanupObserver?.disconnect();
    cleanupObserver = null;
    if (clearPreference) savePreference({detached: false});

    if (root.ownerDocument !== ownerDocument) {
      if (originalNextSibling?.parentNode === originalParent) {
        originalParent.insertBefore(root, originalNextSibling);
      } else {
        originalParent.append(root);
      }
    }
    if (!root.hidden) ownerDocument.body.classList.add('details-open');
    root.classList.remove('is-detached');
    root.querySelector('#details-return').hidden = true;
    root.querySelector('#details-detach').hidden = false;
    root.querySelector('#details-detach').textContent = readPreference().detached
      ? 'Reopen detached window' : 'Detach';
    if (focusReturn) root.querySelector('#details-detach').focus({preventScroll: true});
    popup = null;
    status?.remove();
    status = null;
    if (root.ownerDocument !== ownerDocument) root = ownerDocument.adoptNode(root);
    if (closeWindow && previousPopup && !previousPopup.closed) previousPopup.close();
    offerReopen();
  }

  function detach({restoring = false} = {}) {
    if (!root || !root.isConnected || popup) return Boolean(popup);
    const geometry = popupGeometry();
    savePreference({detached: true});
    const features = [
      'popup=yes',
      `left=${Math.round(geometry.left)}`,
      `top=${Math.round(geometry.top)}`,
      `width=${Math.round(geometry.width)}`,
      `height=${Math.round(geometry.height)}`,
      'resizable=yes',
      'scrollbars=yes',
    ].join(',');
    const opened = ownerWindow.open('', windowName, features);
    if (!opened) {
      setStatus(restoring
        ? 'The browser blocked the saved detached window. Select Reopen detached window to try again.'
        : 'Allow pop-up windows to detach aircraft details.');
      return false;
    }

    popup = opened;
    try {
      preparePopup(opened.document);
      root.hidden = false;
      root.classList.add('is-detached');
      root.querySelector('#details-detach').hidden = true;
      root.querySelector('#details-return').hidden = false;
      ownerDocument.body.classList.remove('details-open');
      opened.document.body.append(root);

      root.querySelector('#details-return').focus({preventScroll: true});
      opened.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !event.defaultPrevented && !root.querySelector('dialog[open]')) {
          event.preventDefault();
          root.querySelector('#details-close').click();
        }
      });
      opened.addEventListener('resize', () => rememberGeometry(opened));
      opened.addEventListener('move', () => rememberGeometry(opened));
      opened.addEventListener('pagehide', () => {
        if (popup !== opened) return;
        rememberGeometry(opened);
        dock({focusReturn: false, closeWindow: false});
      }, {once: true});
      titleObserver = new MutationObserver(() => {
        opened.document.title = root.querySelector('#detail-callsign')?.textContent || 'Aircraft details';
      });
      titleObserver.observe(root.querySelector('#detail-callsign'), {childList: true, characterData: true, subtree: true});
      cleanupObserver = new MutationObserver(() => {
        if (!root.isConnected) dock({focusReturn: false});
      });
      cleanupObserver.observe(opened.document.body, {childList: true});
      setStatus('Aircraft details detached. This window follows the selected aircraft.');
      opened.document.title = root.querySelector('#detail-callsign')?.textContent || 'Aircraft details';
      opened.focus();
      return true;
    } catch (error) {
      dock({focusReturn: false});
      setStatus('The aircraft details window could not be opened.');
      return false;
    }
  }

  function init(detailsRoot) {
    root = detailsRoot;
    ownerDocument = root.ownerDocument;
    ownerWindow = ownerDocument.defaultView || window;
    originalParent = root.parentNode;
    originalNextSibling = root.nextSibling;
    root.querySelector('#details-detach')?.addEventListener('click', detach);
    root.querySelector('#details-return')?.addEventListener('click', () => dock({clearPreference: true}));
    root.querySelector('#details-close')?.addEventListener('click', () => {
      if (popup) dock({focusReturn: false});
    });
    if (ownerWindow.MutationObserver) {
      lastSelectionKey = selectionKey();
      selectionObserver = new ownerWindow.MutationObserver(records => restoreOnSelection(records));
      selectionObserver.observe(root, {attributes: true, attributeFilter: ['hidden']});
      for (const selector of ['#detail-callsign', '#detail-subtitle']) {
        const selectionPart = root.querySelector(selector);
        if (selectionPart) selectionObserver.observe(selectionPart, {childList: true, characterData: true, subtree: true});
      }
      const title = root.querySelector('#detail-callsign');
      if (title) selectionObserver.observe(title, {childList: true, characterData: true, subtree: true});
    }
    offerReopen();
  }

  function dispose() {
    dock({focusReturn: false});
    selectionObserver?.disconnect();
    selectionObserver = null;
  }

  return {
    init, detach, dock, dispose, restoreOnSelection, offerReopen, popupGeometry, readPreference,
    isDetached: () => Boolean(popup && !popup.closed),
  };
})();

if (typeof window !== 'undefined') window.DetailsWindow = DetailsWindow;
if (typeof module !== 'undefined') module.exports = DetailsWindow;
