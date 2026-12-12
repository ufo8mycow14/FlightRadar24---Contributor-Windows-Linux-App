'use strict';

(() => {
  const storageKey = 'frw-workspace-layout-v1';
  const detached = new URLSearchParams(location.search).get('workspace');
  const overview = document.getElementById('page-overview');
  if (!overview) return;

  let saved = {};
  try {
    saved = JSON.parse(localStorage.getItem(storageKey) || '{}');
  } catch {
    saved = {};
  }

  const grid = document.createElement('div');
  grid.className = 'workspace-grid';
  overview.append(grid);

  const definitions = [
    ['map', '.map-panel', 'Traffic map', 'map'],
    ['ships', '#ships-widget', 'Shipping', 'side', false],
    ['marine-messages', '#marine-messages-widget', 'Shipping messages and weather', 'lower', false],
    ['acars', '#acars-widget', 'ACARS messages', 'side'],
    ['aircraft', '.aircraft-card', 'Aircraft traffic', 'map'],
    ['radar', '.radar-panel', 'Range radar', 'side'],
    ['station', '.station', 'Receiver and upload status', 'side'],
    ['metrics', '.metrics', 'Receiver statistics', 'lower'],
  ];
  const widgets = new Map();
  let panelWindows = null;
  let restoreIds = [];

  function addTools(node, id, title) {
    let heading = node.querySelector(':scope > .panel-heading, :scope > .workspace-widget-heading');
    if (!heading) {
      heading = document.createElement('header');
      heading.className = 'workspace-widget-heading';
      const label = document.createElement('h2');
      label.textContent = title;
      heading.append(label);
      node.prepend(heading);
    }
    heading.draggable = true;
    heading.title = 'Drag this heading to reorder the panel, or use the layout controls.';
    heading.addEventListener('dragstart', event => {
      if (event.target.closest('button, input, select, a')) {
        event.preventDefault();
        return;
      }
      event.dataTransfer?.setData('text/plain', id);
      if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move';
      node.classList.add('workspace-dragging');
    });
    heading.addEventListener('dragend', () => node.classList.remove('workspace-dragging'));
    const tools = document.createElement('div');
    tools.className = 'workspace-widget-tools';
    const detach = document.createElement('button');
    detach.className = 'secondary';
    detach.type = 'button';
    detach.textContent = 'Open in window';
    detach.addEventListener('click', () => openWidget(id));
    const hide = document.createElement('button');
    hide.className = 'secondary';
    hide.type = 'button';
    hide.textContent = 'Hide';
    hide.addEventListener('click', () => updateWidget(id, { visible: false }));
    const returnButton = document.createElement('button');
    returnButton.className = 'secondary workspace-return';
    returnButton.type = 'button';
    returnButton.textContent = 'Return to workspace';
    returnButton.addEventListener('click', () => {
      if (window.WorkspaceWindows?.returnToWorkspace) {
        window.WorkspaceWindows.returnToWorkspace();
        return;
      }
      const url = new URL(location.href);
      url.searchParams.delete('workspace');
      location.assign(url.pathname + url.search + location.hash);
    });
    tools.append(detach, hide, returnButton);
    heading.append(tools);
  }

  for (const [id, selector, label, defaultGroup, initial=true] of definitions) {
    const node = overview.querySelector(selector);
    if (!node) continue;
    const previous = Array.isArray(saved.widgets) ? saved.widgets.find(item => item.id === id) : null;
    const widget = {
      id,
      node,
      label,
      visible: detached===id || (previous ? previous.visible !== false : initial),
      group: previous?.group || defaultGroup,
      order: Number.isFinite(previous?.order) ? previous.order : widgets.size,
    };
    node.dataset.workspaceWidget = id;
    node.dataset.workspaceLabel = label;
    node.classList.add('workspace-widget');
    addTools(node, id, label);
    grid.append(node);
    widgets.set(id, widget);

    node.addEventListener('dragover', event => event.preventDefault());
    node.addEventListener('drop', event => {
      event.preventDefault();
      const from = event.dataTransfer?.getData('text/plain');
      if (!widgets.has(from) || from === id) return;
      const current = ordered();
      const sourceIndex = current.findIndex(item => item.id === from);
      const targetIndex = current.findIndex(item => item.id === id);
      const [moving] = current.splice(sourceIndex, 1);
      current.splice(targetIndex, 0, moving);
      current.forEach((item, index) => { item.order = index; });
      save();
    });
  }

  for (const page of document.querySelectorAll('.page:not(#page-overview)')) {
    if (!['page-receiver-views', 'page-logs'].includes(page.id)) continue;
    const id = `page:${page.id.slice('page-'.length)}`;
    const nav = document.querySelector(`.nav[data-page="${page.id.slice('page-'.length)}"]`);
    const label = nav?.textContent.trim() || page.id.replace(/^page-/, '').replaceAll('-', ' ');
    const previous = Array.isArray(saved.widgets) ? saved.widgets.find(item => item.id === id) : null;
    const widget = {
      id,
      node: page,
      label,
      visible: previous?.visible !== false,
      group: previous?.group || 'lower',
      order: Number.isFinite(previous?.order) ? previous.order : widgets.size,
      isPage: true,
    };
    page.dataset.workspaceWidget = id;
    page.dataset.workspaceLabel = label;
    addTools(page, id, label);
    widgets.set(id, widget);
  }

  function ordered() {
    return [...widgets.values()].sort((first, second) => first.order - second.order);
  }

  function save(focus = null) {
    const layout = ordered().map((item, order) => ({
      id: item.id,
      visible: item.visible,
      group: item.group,
      order,
    }));
    try { localStorage.setItem(storageKey, JSON.stringify({ widgets: layout })); } catch {}
    apply();
    renderManager();
    if (focus) {
      const row = [...document.querySelectorAll('.workspace-layout-row')]
        .find(item => item.dataset.workspaceId === focus.id);
      row?.querySelector(`[data-workspace-action="${focus.action}"]`)?.focus();
    }
  }

  function apply() {
    overview.classList.toggle('workspace-current', Boolean(detached && widgets.get(detached)?.node.closest('#page-overview')));
    for (const item of ordered()) {
      item.node.style.order = String(item.order);
      item.node.classList.toggle('workspace-current', item.id === detached);
      if (item.isPage) {
        const nav = document.querySelector(`.nav[data-page="${item.id.slice('page:'.length)}"]`);
        if (nav) {
          nav.hidden = !item.visible;
          nav.style.order = String(item.order);
        }
        if (!item.visible) item.node.hidden = true;
      } else {
        item.node.hidden = !item.visible || item.node.classList.contains('workspace-is-detached');
      item.node.dataset.workspaceGroup = item.group;
      }
    }
    document.body.classList.toggle('workspace-detached', Boolean(detached));
    if (detached && widgets.has(detached)) {
      document.title = `${widgets.get(detached).label} · OmniRadar`;
    }
  }

  function updateWidget(id, changes) {
    const widget = widgets.get(id);
    if (!widget) return;
    Object.assign(widget, changes);
    save();
  }

  window.showWorkspaceWidget = id => {
    const widget=widgets.get(id);
    if (!widget) return;
    if (widget.node.classList.contains('workspace-is-detached')) openWidget(id);
    else if (!widget.visible) updateWidget(id, {visible:true});
  };

  function moveWidget(id, delta, action) {
    const list = ordered();
    const index = list.findIndex(item => item.id === id);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= list.length) return;
    [list[index].order, list[target].order] = [list[target].order, list[index].order];
    save({id, action});
  }

  function openWidget(id) {
    if (window.WorkspaceWindows?.open) {
      window.WorkspaceWindows.open(id);
      return;
    }
    const popup = window.open(`/?workspace=${encodeURIComponent(id)}`, `frw-workspace-${id}`, 'popup,width=1180,height=820,resizable=yes,scrollbars=yes');
    if (!popup) {
      const status = document.getElementById('workspace-popup-status');
      if (status) status.textContent = 'Allow pop-ups for this app, then open this panel again.';
      const manager = document.getElementById('workspace-manager');
      if (manager && !manager.open) manager.showModal();
    }
  }

  function renderManager() {
    const list = document.getElementById('workspace-widget-list');
    if (!list) return;
    list.replaceChildren();
    const hint = document.createElement('p');
    hint.className = 'workspace-layout-hint';
    hint.textContent = 'Use the arrows to change widget order. Group a panel in the map area, side panel or lower section. Your choices are saved on this PC.';
    list.append(hint);

    for (const widget of ordered()) {
      const row = document.createElement('div');
      row.className = 'workspace-layout-row';
      row.dataset.workspaceId = widget.id;
      const label = document.createElement('label');
      const visibility = document.createElement('input');
      visibility.type = 'checkbox';
      visibility.dataset.workspaceAction = 'visibility';
      visibility.checked = widget.visible;
      visibility.setAttribute('aria-label', `Show ${widget.label}`);
      visibility.addEventListener('change', () => {
        widget.visible = visibility.checked;
        save({id: widget.id, action: 'visibility'});
      });
      const title = document.createElement('span');
      title.textContent = widget.label;
      label.append(visibility, title);

      const group = document.createElement('select');
      group.className = 'workspace-placement';
      group.dataset.workspaceAction = 'group';
      group.setAttribute('aria-label', `Group for ${widget.label}`);
      if (widget.isPage) {
        group.add(new Option('Page view', 'page'));
        group.disabled = true;
        group.setAttribute('aria-label', `${widget.label} uses its own page layout`);
      } else {
        for (const [value, text] of [['map', 'Map area'], ['side', 'Side panel'], ['lower', 'Lower section']]) {
          group.add(new Option(text, value));
        }
        group.value = widget.group;
        group.addEventListener('change', () => {
          widget.group = group.value;
          save({id: widget.id, action: 'group'});
        });
      }

      const earlier = document.createElement('button');
      earlier.type = 'button';
      earlier.dataset.workspaceAction = 'earlier';
      earlier.className = 'secondary';
      earlier.textContent = '↑';
      earlier.setAttribute('aria-label', `Move ${widget.label} earlier`);
      earlier.disabled = widget.order === 0;
      earlier.addEventListener('click', () => moveWidget(widget.id, -1, 'earlier'));
      const later = document.createElement('button');
      later.type = 'button';
      later.dataset.workspaceAction = 'later';
      later.className = 'secondary';
      later.textContent = '↓';
      later.setAttribute('aria-label', `Move ${widget.label} later`);
      later.disabled = widget.order >= widgets.size - 1;
      later.addEventListener('click', () => moveWidget(widget.id, 1, 'later'));
      const open = document.createElement('button');
      open.type = 'button';
      open.className = 'secondary';
      open.textContent = 'Open';
      open.setAttribute('aria-label', `Open ${widget.label} in a separate window`);
      open.addEventListener('click', () => openWidget(widget.id));
      row.append(label, group, earlier, later, open);
      list.append(row);
    }
  }

  const manager = document.getElementById('workspace-manager');
  window.addEventListener('frw-workspace-restore-available', event => {
    restoreIds = (event.detail?.ids || []).filter(id => widgets.has(id));
    const button = document.getElementById('workspace-restore');
    if (button) {
      button.hidden = restoreIds.length === 0;
      button.textContent = `Restore ${restoreIds.length} detached panel${restoreIds.length === 1 ? '' : 's'}`;
    }
  });
  window.addEventListener('frw-workspace-popup-blocked', event => {
    const status = document.getElementById('workspace-popup-status');
    if (status) status.textContent = `Allow pop-ups to open ${event.detail?.label || 'this panel'} in a separate window.`;
    const restore = document.getElementById('workspace-restore');
    if (restore) restore.title = 'Allow pop-ups, then retry the saved detached panels';
  });
  panelWindows = window.WorkspaceWindows?.init({
    widgets: [...widgets.values()].map(({id, node, label}) => ({id, node, label})),
    onAircraftSelection: icao => window.dispatchEvent(new CustomEvent('frw-workspace-selection', {detail: {icao}})),
  });
  document.getElementById('workspace-customise')?.addEventListener('click', () => {
    renderManager();
    manager?.showModal();
  });
  document.getElementById('workspace-restore')?.addEventListener('click', () => {
    restoreIds = restoreIds.filter(id => !panelWindows?.open(id));
    const button = document.getElementById('workspace-restore');
    if (button) {
      button.hidden = restoreIds.length === 0;
      button.textContent = `Restore ${restoreIds.length} detached panel${restoreIds.length === 1 ? '' : 's'}`;
      if (!restoreIds.length) button.removeAttribute('title');
    }
  });
  apply();
  renderManager();

  window.addEventListener('storage', event => {
    if (event.key !== storageKey || !event.newValue) return;
    try {
      const next = JSON.parse(event.newValue);
      for (const item of next.widgets || []) {
        const current = widgets.get(item.id);
        if (current) Object.assign(current, item);
      }
      apply();
      renderManager();
    } catch {
      // Ignore a malformed preference value and retain the current layout.
    }
  });
})();
