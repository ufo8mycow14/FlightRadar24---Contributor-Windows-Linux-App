'use strict';

const DetailsWindow = (() => {
  let root = null;
  let ownerDocument = null;
  let popup = null;
  let originalParent = null;
  let originalNextSibling = null;
  let titleObserver = null;
  let cleanupObserver = null;
  let status = null;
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

  function preparePopup(document) {
    document.title = 'Aircraft details';
    document.documentElement.lang = ownerDocument.documentElement.lang || 'en-AU';
    for (const stylesheet of ownerDocument.querySelectorAll('link[rel="stylesheet"]')) {
      const link = document.createElement('link');
      link.rel = 'stylesheet';
      link.href = stylesheet.href;
      document.head.append(link);
    }

    const style = document.createElement('style');
    style.textContent = [
      'html,body{width:100%;height:100%;min-width:0;min-height:0;margin:0;background:#eef3f4}',
      'body{overflow:hidden}',
      '.aircraft-details{position:relative;inset:auto;width:100%;height:100%;min-width:0;box-sizing:border-box;border:0;box-shadow:none}',
      '.details-header{position:sticky;top:0;z-index:1}',
      '.detail-scroll{flex:1;overflow:auto}',
      '.detail-window-status{display:block;flex:1 0 100%;font-size:11px;color:#b9d0dc}',
    ].join('');
    document.head.append(style);

    const skipLink = document.createElement('a');
    skipLink.className = 'skip';
    skipLink.href = '#detail-scroll';
    skipLink.textContent = 'Skip to aircraft details';
    document.body.append(skipLink);
    document.body.classList.add('details-open');
    document.body.setAttribute('aria-label', 'Selected aircraft details');
  }

  function dock({focusReturn = true, closeWindow = true} = {}) {
    if (!root || !originalParent) return;
    const previousPopup = popup;
    titleObserver?.disconnect();
    titleObserver = null;
    cleanupObserver?.disconnect();
    cleanupObserver = null;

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
    if (focusReturn) root.querySelector('#details-detach').focus({preventScroll: true});
    popup = null;
    status?.remove();
    status = null;
    if (root.ownerDocument !== ownerDocument) root = ownerDocument.adoptNode(root);
    if (closeWindow && previousPopup && !previousPopup.closed) previousPopup.close();
  }

  function detach() {
    if (!root || !root.isConnected || popup) return Boolean(popup);
    const opened = window.open('', windowName,
      'popup=yes,width=520,height=820,resizable=yes,scrollbars=yes');
    if (!opened) {
      setStatus('Allow pop-up windows to detach aircraft details.');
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
      opened.addEventListener('pagehide', () => dock({focusReturn: false, closeWindow: false}), {once: true});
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
    originalParent = root.parentNode;
    originalNextSibling = root.nextSibling;
    root.querySelector('#details-detach')?.addEventListener('click', detach);
    root.querySelector('#details-return')?.addEventListener('click', () => dock());
    root.querySelector('#details-close')?.addEventListener('click', () => {
      if (popup) dock({focusReturn: false});
    });
  }

  function dispose() {
    dock({focusReturn: false});
  }

  return {init, detach, dock, dispose, isDetached: () => Boolean(popup && !popup.closed)};
})();

if (typeof window !== 'undefined') window.DetailsWindow = DetailsWindow;
if (typeof module !== 'undefined') module.exports = DetailsWindow;
