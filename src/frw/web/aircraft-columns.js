/* Manage the visible data fields without changing receiver rows or CSV exports. */
(() => {
  'use strict';
  const table = document.getElementById('aircraft-table');
  const trigger = document.getElementById('aircraft-columns');
  if (!table || !trigger) return;
  const keys = ['icao', 'callsign', 'registration', 'type', 'altitude', 'groundspeed',
    'track', 'squawk', 'distance_nm', 'messages', 'seen'];
  const header = table.tHead.rows[0];
  if (header.cells.length !== keys.length) return;
  const titles = new Map(keys.map((key, i) => [key, header.cells[i].textContent.trim()]));
  const storageKey = 'frw.aircraft-columns.v1';
  const originalCells = new WeakMap();

  function load() {
    let saved;
    try { saved = JSON.parse(localStorage.getItem(storageKey)); } catch (_) { /* browser storage unavailable */ }
    const order = Array.isArray(saved?.order) ? saved.order.filter(key => titles.has(key)) : [];
    const hidden = Array.isArray(saved?.hidden) ? saved.hidden.filter(key => titles.has(key)) : [];
    return {order: [...new Set([...order, ...keys])], hidden: new Set(hidden).size === keys.length ? [] : hidden};
  }
  let layout = load();

  function applyRow(row) {
    let cells = originalCells.get(row);
    if (!cells) {
      cells = Array.from(row.cells);
      if (cells.length !== keys.length) return;
      originalCells.set(row, cells);
    }
    for (const [position, key] of layout.order.entries()) {
      const cell = cells[keys.indexOf(key)];
      cell.hidden = layout.hidden.includes(key);
      if (row.cells[position] !== cell) row.insertBefore(cell, row.cells[position]);
    }
    // The identity column owns the selection action. Keep it keyboard accessible
    // in the first displayed field when the user hides that column.
    if (row === header) return;
    const existing = row.querySelector('.column-select-aircraft');
    const select = cells[0].querySelector('button');
    const firstVisible = cells[keys.indexOf(layout.order.find(key => !layout.hidden.includes(key)))];
    if (existing && (!cells[0].hidden || existing.parentNode !== firstVisible))
      existing.replaceWith(document.createTextNode(existing.textContent));
    if (select && cells[0].hidden && !firstVisible.querySelector('button')) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'icao column-select-aircraft';
      button.textContent = firstVisible.textContent;
      button.setAttribute('aria-label', select.getAttribute('aria-label') || select.textContent);
      button.addEventListener('click', () => {
        if (window.FrwSelectAircraft) window.FrwSelectAircraft(select.textContent, true, true);
        else select.click();
      });
      firstVisible.replaceChildren(button);
    }
  }
  function applyRows() {
    for (const row of table.tBodies[0].rows) applyRow(row);
  }
  function applyLayout() {
    applyRow(header);
    applyRows();
  }
  function action(label, className) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = className;
    button.textContent = label;
    return button;
  }
  trigger.addEventListener('click', () => {
    const dialog = document.createElement('dialog');
    dialog.className = 'detail-layout-dialog aircraft-columns-dialog';
    dialog.setAttribute('aria-labelledby', 'aircraft-columns-title');
    const title = document.createElement('h2');
    title.id = 'aircraft-columns-title';
    title.textContent = 'Aircraft table columns';
    const list = document.createElement('ul');
    list.className = 'column-settings-list';
    const actions = document.createElement('div');
    actions.className = 'actions';
    const reset = action('Restore defaults', 'secondary');
    const cancel = action('Cancel', 'secondary');
    const save = action('Apply', 'primary');
    actions.append(reset, cancel, save);
    dialog.append(title, list, actions);
    document.body.append(dialog);

    function syncButtons() {
      save.disabled = !list.querySelector('input:checked');
      for (const item of list.children) {
        item.querySelector('.column-up').disabled = !item.previousElementSibling;
        item.querySelector('.column-down').disabled = !item.nextElementSibling;
      }
    }
    function populate(order, hidden) {
      list.replaceChildren();
      for (const key of order) {
        const li = document.createElement('li');
        li.dataset.key = key;
        const label = document.createElement('label');
        label.className = 'check';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = !hidden.includes(key);
        checkbox.addEventListener('change', syncButtons);
        label.append(checkbox, document.createTextNode(titles.get(key)));
        li.append(label);
        for (const up of [true, false]) {
          const button = action(up ? '↑' : '↓', up ? 'secondary column-up' : 'secondary column-down');
          button.setAttribute('aria-label', 'Move ' + titles.get(key) + (up ? ' up' : ' down'));
          button.addEventListener('click', () => {
            const neighbour = up ? li.previousElementSibling : li.nextElementSibling;
            if (!neighbour) return;
            if (up) list.insertBefore(li, neighbour);
            else list.insertBefore(neighbour, li);
            syncButtons();
            (button.disabled ? li.querySelector(up ? '.column-down' : '.column-up') : button).focus();
          });
          li.append(button);
        }
        list.append(li);
      }
      syncButtons();
    }
    reset.addEventListener('click', () => populate(keys, []));
    cancel.addEventListener('click', () => dialog.close());
    save.addEventListener('click', () => {
      const rows = Array.from(list.children);
      layout = {order: rows.map(row => row.dataset.key),
        hidden: rows.filter(row => !row.querySelector('input').checked).map(row => row.dataset.key)};
      try { localStorage.setItem(storageKey, JSON.stringify(layout)); } catch (_) { /* usable for this window */ }
      applyLayout();
      dialog.close();
    });
    dialog.addEventListener('close', () => { dialog.remove(); trigger.focus(); }, {once: true});
    populate(layout.order, layout.hidden);
    dialog.showModal();
  });
  window.addEventListener('storage', event => {
    if (event.key === storageKey || event.key === null) { layout = load(); applyLayout(); }
  });
  window.AircraftColumns = {applyRows};
  applyLayout();
})();
