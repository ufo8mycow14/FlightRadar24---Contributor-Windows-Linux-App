/* On-demand Airframes API catalogue. Credentials stay in the local controller. */
'use strict';
(function (global, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  global.AirframesCatalogViews = api;
})(typeof window === 'undefined' ? globalThis : window, function () {
  const MAX_OUTPUT = 200000;

  function el(doc, tag, text, className) {
    const node = doc.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function mount(root, services) {
    if (!root || !services || typeof services.api !== 'function') {
      throw new TypeError('Airframes catalogue needs a root element and API function.');
    }
    const doc = root.ownerDocument;
    const state = {active: false, loaded: false, busy: false, operations: [], timer: null};
    const page = el(doc, 'section', undefined, 'card airframes-catalog');
    page.append(el(doc, 'h3', 'Browse Airframes data'));
    page.append(el(doc, 'p', 'Run a documented, read-only query on demand. Public catalogue queries are available without a key; an optional API key enables account access and quota. Results depend on Airframes availability and any applicable plan limits. Data provided by Airframes.io and its community of feeders. The API key stays in the local app and is never sent to this page.','muted'));
    const status = el(doc, 'p', 'Loading local query catalogue…', 'muted');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    const form = el(doc, 'form', undefined, 'airframes-catalog-form');
    const operationLabel = el(doc, 'label', 'Data query');
    const operation = el(doc, 'select');
    operation.id = 'airframes-catalog-operation';
    operation.setAttribute('aria-label', 'Airframes data query');
    operation.disabled = true;
    operationLabel.htmlFor = operation.id;
    form.append(operationLabel, operation);
    const summary = el(doc, 'p', '', 'muted');
    summary.setAttribute('aria-live', 'polite');
    const fields = el(doc, 'div', undefined, 'airframes-catalog-fields');
    const buttons = el(doc, 'div', undefined, 'actions');
    const run = el(doc, 'button', 'Run query', 'primary');
    run.type = 'submit';
    run.disabled = true;
    const clear = el(doc, 'button', 'Clear response', 'secondary');
    clear.type = 'button';
    buttons.append(run, clear);
    form.append(summary, fields, buttons);
    const result = el(doc, 'pre', '', 'airframes-catalog-result');
    result.tabIndex = 0;
    result.setAttribute('role', 'region');
    result.setAttribute('aria-label', 'Airframes query response');
    result.setAttribute('aria-live', 'polite');
    page.append(status, form, result);
    root.replaceChildren(page);

    function selectedSpec() {
      return state.operations.find(item => item.key === operation.value) || null;
    }

    function renderFields() {
      fields.replaceChildren();
      result.textContent = '';
      const spec = selectedSpec();
      if (!spec) { summary.textContent = ''; return; }
      summary.textContent = [spec.summary, spec.note].filter(Boolean).join(' ');
      for (const parameter of spec.parameters || []) {
        const row = el(doc, 'div', undefined, 'airframes-catalog-field');
        const label = el(doc, 'label', `${parameter.label}${parameter.required ? ' *' : ''}`);
        const id = `airframes-catalog-${parameter.name}`;
        let input;
        if (Array.isArray(parameter.choices) && parameter.choices.length) {
          input = el(doc, 'select');
          for (const choice of parameter.choices) {
            const option = el(doc, 'option', String(choice));
            option.value = String(choice);
            input.append(option);
          }
          if (parameter.default !== undefined) input.value = String(parameter.default);
        } else if (parameter.type === 'boolean') {
          input = el(doc, 'input');
          input.type = 'checkbox';
          input.checked = parameter.default === true || parameter.default === 'true';
        } else if (parameter.type === 'textarea') {
          input = el(doc, 'textarea');
          input.rows = 5;
          input.maxLength = Math.min(8192, Number(parameter.max_length) || 8192);
          input.placeholder = parameter.required ? 'Required' : 'Optional';
        } else {
          input = el(doc, 'input');
          input.type = 'text';
          input.maxLength = Math.min(512, Number(parameter.max_length) || 512);
          input.autocomplete = 'off';
          input.spellcheck = false;
          if (parameter.default !== undefined) input.value = String(parameter.default);
          input.placeholder = parameter.required ? 'Required' : 'Optional';
          if (parameter.minimum !== undefined || parameter.maximum !== undefined) {
            input.title = `Range: ${parameter.minimum ?? '−∞'} to ${parameter.maximum ?? '∞'}`;
          }
        }
        input.id = id;
        input.dataset.parameter = parameter.name;
        input.setAttribute('aria-required', parameter.required ? 'true' : 'false');
        if (parameter.help) input.title = parameter.help;
        label.htmlFor = id;
        row.append(label, input);
        fields.append(row);
      }
    }

    async function load() {
      if (state.loaded || !state.active) return;
      status.textContent = 'Loading local query catalogue…';
      try {
        const data = await services.api('airframes/catalog');
        const catalog = data?.catalog || data;
        if (!catalog || !Array.isArray(catalog.operations)) throw new Error('The local query catalogue returned an unexpected response.');
        state.operations = catalog.operations.filter(item => item && typeof item.key === 'string' &&
          typeof item.title === 'string' && Array.isArray(item.parameters));
        state.loaded = true;
        operation.replaceChildren();
        const groups = new Map();
        for (const spec of state.operations) {
          let group = groups.get(spec.category);
          if (!group) {
            group = el(doc, 'optgroup');
            group.label = String(spec.category || 'Other');
            groups.set(spec.category, group);
            operation.append(group);
          }
          const option = el(doc, 'option', spec.title);
          option.value = spec.key;
          group.append(option);
        }
        operation.disabled = state.operations.length === 0;
        run.disabled = state.operations.length === 0;
        status.textContent = state.operations.length ? 'Ready · catalogue loaded. Queries run only when you choose Run query.' : 'No supported queries are available.';
        renderFields();
      } catch (error) {
        status.textContent = error?.message || 'Could not load the Airframes catalogue.';
      }
    }

    function readParams(spec) {
      const params = {};
      const allowed = new Map((spec.parameters || []).map(parameter => [parameter.name, parameter]));
      for (const input of fields.querySelectorAll('[data-parameter]')) {
        const name = input.dataset.parameter;
        const parameter = allowed.get(name);
        if (!parameter) continue;
        if (input.type === 'checkbox') params[name] = Boolean(input.checked);
        else if (input.value !== '') params[name] = input.value.trim();
      }
      for (const parameter of spec.parameters || []) {
        if (parameter.required && (params[parameter.name] === undefined || params[parameter.name] === '')) {
          const field = fields.querySelector(`[data-parameter="${parameter.name}"]`);
          field?.focus();
          throw new Error(`Enter ${parameter.label}.`);
        }
      }
      return params;
    }

    async function submit(event) {
      event.preventDefault();
      if (state.busy) return;
      const spec = selectedSpec();
      if (!spec) return;
      let params;
      try { params = readParams(spec); }
      catch (error) { status.textContent = error.message; return; }
      state.busy = true;
      run.disabled = true;
      operation.disabled = true;
      status.textContent = 'Querying Airframes…';
      result.textContent = '';
      try {
        const response = await services.api('airframes/query', {operation: spec.key, params});
        if (!response || typeof response !== 'object') throw new Error('The local controller returned an unexpected response.');
        if (response.state === 'error') {
          status.textContent = response.message || `Query failed (${response.error_code || 'error'}).`;
          return;
        }
        const text = JSON.stringify(response.result ?? response, null, 2);
        result.textContent = text.length > MAX_OUTPUT ? `${text.slice(0, MAX_OUTPUT)}\n… Response display truncated at ${MAX_OUTPUT.toLocaleString()} characters.` : text;
        status.textContent = response.title || 'Query complete.';
      } catch (error) {
        status.textContent = error?.message || 'Airframes query failed.';
      } finally {
        state.busy = false;
        run.disabled = state.operations.length === 0;
        operation.disabled = state.operations.length === 0;
      }
    }

    operation.addEventListener('change', renderFields);
    form.addEventListener('submit', submit);
    clear.addEventListener('click', () => { result.textContent = ''; status.textContent = 'Response cleared.'; });

    function setActive(active) {
      state.active = Boolean(active);
      if (state.active) load();
    }
    function refresh() {
      state.loaded = false;
      state.operations = [];
      operation.replaceChildren();
      operation.disabled = true;
      run.disabled = true;
      return load();
    }
    function clearView() {
      state.active = false;
      result.textContent = '';
      fields.replaceChildren();
    }
    return {setActive, refresh, clear: clearView};
  }

  return {mount};
});
