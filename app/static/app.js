'use strict';
const $ = id => document.getElementById(id);
let datasets = [], selected = null, latest = null, showingClean = false;
let token = sessionStorage.getItem('clearwork-token') || '';
function el(tag, text, cls) { const node = document.createElement(tag); if (text !== undefined) node.textContent = text; if (cls) node.className = cls; return node; }
function notice(message, success = false) { $('notice').textContent = message; $('notice').className = success ? 'success' : ''; $('notice').hidden = false; }
async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json');
  const response = await fetch('/api/' + path, {...options, headers});
  if (!response.ok) {
    let detail; try { detail = (await response.json()).detail; } catch { detail = response.statusText; }
    if (response.status === 401) $('token-dialog').showModal();
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return response;
}
async function json(path, options) { return (await api(path, options)).json(); }
function post(path, data) { return json(path, {method: 'POST', body: JSON.stringify(data)}); }
async function busy(button, fn) {
  const text = button.textContent; button.disabled = true; button.textContent = 'Working…'; $('notice').hidden = true;
  try { await fn(); } catch (error) { notice(error.message); } finally { button.textContent = text; button.disabled = false; if (button.id === 'run' && !selected) button.disabled = true; }
}
async function download(path, name) {
  const blob = await (await api(path)).blob(); const url = URL.createObjectURL(blob);
  const a = el('a'); a.href = url; a.download = name; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function metrics(node, entries) {
  node.replaceChildren(...entries.map(([number, label]) => { const div = el('div', undefined, 'metric'); div.append(el('b', number.toLocaleString()), el('small', label)); return div; })); node.hidden = false;
}
function table(node, headers, rows) {
  const t = el('table'), head = el('thead'), tr = el('tr'); tr.append(el('th', '#'));
  headers.forEach(header => tr.append(el('th', header))); head.append(tr); t.append(head);
  const body = el('tbody'); rows.forEach((row, i) => { const line = el('tr'); line.append(el('td', String(i + 1), 'row-index')); row.forEach(value => { const cell = el('td', value === '' ? '—' : value); cell.title = value; line.append(cell); }); body.append(line); });
  t.append(body); node.replaceChildren(t);
}
async function loadDatasets(id) {
  datasets = await json('datasets'); $('dataset').replaceChildren(el('option', 'Choose a dataset'));
  $('dataset').firstChild.value = '';
  datasets.forEach(data => { const option = el('option', `${data.name} · ${data.profile.rows.toLocaleString()} rows`); option.value = data.id; $('dataset').append(option); });
  if (id) { $('dataset').value = id; selectDataset(); }
}
function makeSelect(label, options, name, parent) {
  const container = el('div'), select = el('select'); select.dataset.field = name;
  const id = 'rule-' + crypto.randomUUID(); select.id = id;
  const l = el('label', label); l.htmlFor = id; container.append(l);
  options.forEach(([value, text]) => { const o = el('option', text); o.value = value; select.append(o); }); container.append(select); parent.append(container); return select;
}
function makeCheck(label, name, parent, checked = false) {
  const l = el('label', undefined, 'check'), input = el('input'); input.type = 'checkbox'; input.dataset.field = name; input.checked = checked;
  l.append(input, document.createTextNode(label)); parent.append(l);
}
function makeInput(label, name, parent, type = 'text') {
  const l = el('label', label), input = el('input'); input.type = type; input.dataset.field = name;
  input.id = 'rule-' + crypto.randomUUID(); l.htmlFor = input.id; parent.append(l, input); return input;
}
function selectDataset() {
  selected = datasets.find(d => d.id === $('dataset').value) || null; latest = null; $('result').hidden = true; showingClean = false;
  $('rules').replaceChildren(); $('run').disabled = !selected;
  if (!selected) { $('preview-badge').textContent = 'Original'; $('preview-caption').textContent = 'Your first 20 rows will appear here.'; $('rules').append(el('p', 'Choose a dataset to set rules.', 'muted')); $('preview').replaceChildren(el('p', 'Choose a dataset to view its preview.', 'muted')); $('metrics').hidden = true; return; }
  const info = selected.profile; table($('preview'), info.headers, info.preview);
  metrics($('metrics'), [[info.rows, 'source rows'], [info.headers.length, 'columns'], [info.columns.reduce((n, c) => n + c.missing, 0), 'empty cells']]);
  $('preview-badge').textContent = 'Original'; $('preview-caption').textContent = `First ${Math.min(20, info.rows)} rows · ${selected.name}`;
  info.columns.forEach(column => {
    const details = el('details', undefined, 'column-rule'); details.dataset.column = column.name; details.setAttribute('name', 'column-rules');
    const summary = el('summary', column.name); summary.append(el('small', `${column.missing} empty`)); details.append(summary);
    const options = el('div', undefined, 'rule-options'); makeCheck('Apply a rule to this column', 'enabled', options);
    makeSelect('Treat as', [['text', 'Text (preserve IDs)'], ['number', 'Number (explicit conversion)']], 'kind', options);
    makeCheck('Trim outer whitespace', 'trim', options, true); makeCheck('Collapse repeated spaces', 'collapse_spaces', options);
    makeCheck('Normalize Unicode (NFKC)', 'unicode_normalize', options);
    makeSelect('Text case', [['preserve', 'Keep original case'], ['lower', 'lowercase'], ['upper', 'UPPERCASE'], ['title', 'Title Case']], 'case', options);
    makeSelect('Invalid numbers', [['keep', 'Keep and flag'], ['blank', 'Replace with blank'], ['reject', 'Reject the run']], 'invalid', options);
    makeCheck('Fill missing cells', 'fill_enabled', options); makeInput('Fill value (may be empty)', 'fill_missing', options).maxLength = 1000;
    const bounds = el('div', undefined, 'rule-pair'); makeInput('Minimum (optional)', 'minimum', bounds, 'number').step = 'any'; makeInput('Maximum (optional)', 'maximum', bounds, 'number').step = 'any'; options.append(bounds);
    details.append(options); $('rules').append(details);
  });
}
function recipe() {
  const columns = [];
  $('rules').querySelectorAll('.column-rule').forEach(node => {
    const fields = {}; node.querySelectorAll('[data-field]').forEach(field => { fields[field.dataset.field] = field.type === 'checkbox' ? field.checked : field.value; });
    if (!fields.enabled) return;
    columns.push({column: node.dataset.column, kind: fields.kind, trim: fields.trim, collapse_spaces: fields.collapse_spaces, unicode_normalize: fields.unicode_normalize, case: fields.case, invalid: fields.invalid, fill_missing: fields.fill_enabled ? fields.fill_missing : null, minimum: fields.minimum || null, maximum: fields.maximum || null});
  });
  return {columns, deduplicate: $('deduplicate').checked, drop_empty_rows: $('drop-empty').checked, safe_export: $('safe-export').checked};
}
async function upload(file) {
  if (!file) return;
  await busy($('sample-button'), async () => {
    const form = new FormData(); form.append('file', file);
    const result = await json('datasets', {method: 'POST', body: form}); await loadDatasets(result.id); notice(`Added ${result.name}. Choose the changes you want to make.`, true);
  }); $('file').value = '';
}
$('file').addEventListener('change', event => upload(event.target.files[0]));
$('dropzone').addEventListener('dragover', event => { event.preventDefault(); $('dropzone').classList.add('drag'); });
$('dropzone').addEventListener('dragleave', () => $('dropzone').classList.remove('drag'));
$('dropzone').addEventListener('drop', event => { event.preventDefault(); $('dropzone').classList.remove('drag'); upload(event.dataTransfer.files[0]); });
$('dataset').addEventListener('change', selectDataset);
$('sample-button').addEventListener('click', async () => {
  const csv = 'name,email,balance,account\n Alice   Morgan , ALICE@EXAMPLE.COM ,"$1,250.50",00120\nBob Smith, bob@example.com ,42,00121\n Alice Morgan ,alice@example.com,1250.50,00120\n Cara Jones , CARA@example.com ,unknown,00122\n, ,,\nDana Cole,dana@example.com,-12.50,00123\n';
  await upload(new File([csv], 'example-contacts.csv', {type: 'text/csv'}));
});
$('run').addEventListener('click', () => busy($('run'), async () => {
  if (!selected) return; latest = await post(`datasets/${selected.id}/runs`, recipe()); const report = latest.report;
  table($('preview'), report.headers, report.preview); showingClean = true; $('preview-badge').textContent = 'Cleaned'; $('preview-caption').textContent = `First ${Math.min(20, report.output_rows)} cleaned rows · ${selected.name}`; $('rules').querySelectorAll('details').forEach(node => node.open = false);
  metrics($('result-stats'), [[report.output_rows, 'rows exported'], [report.changed_cells, 'cells changed'], [report.duplicates_removed, 'duplicates removed']]);
  $('result-issues').textContent = `${report.invalid_numeric} invalid numbers kept/handled · ${report.out_of_range} values outside bounds kept · ${report.empty_rows_removed} empty rows removed · ${report.formula_cells_escaped} formula-like cells escaped.`;
  $('result').hidden = false; $('toggle-preview').textContent = 'Show original'; $('result').scrollIntoView({block: 'nearest'});
}));
$('toggle-preview').addEventListener('click', () => {
  if (!latest || !selected) return; showingClean = !showingClean; const info = showingClean ? latest.report : selected.profile;
  table($('preview'), info.headers, info.preview); $('preview-badge').textContent = showingClean ? 'Cleaned' : 'Original'; $('toggle-preview').textContent = showingClean ? 'Show original' : 'Show cleaned'; $('preview-caption').textContent = `First ${Math.min(20, showingClean ? latest.report.output_rows : selected.profile.rows)} ${showingClean ? 'cleaned' : 'source'} rows · ${selected.name}`;
});
$('download').addEventListener('click', () => busy($('download'), () => download(`runs/${latest.id}/download`, 'cleaned-data.csv')));
$('audit').addEventListener('click', () => busy($('audit'), () => download(`runs/${latest.id}/report`, 'audit-report.json')));
function tab(name) {
  document.querySelectorAll('.tab').forEach(node => node.hidden = node.id !== name);
  document.querySelectorAll('.nav').forEach(node => {
    const current = node.dataset.tab === name;
    node.classList.toggle('active', current);
    if (current) node.setAttribute('aria-current', 'page');
    else node.removeAttribute('aria-current');
  });
  if (name === 'activity') loadHistory().catch(error => notice(error.message));
}
document.querySelectorAll('.nav').forEach(button => button.addEventListener('click', () => tab(button.dataset.tab)));
$('entry-form').addEventListener('submit', event => { event.preventDefault(); const button = event.target.querySelector('button'); busy(button, async () => {
  const result = await post('entries', {name: $('entry-name').value, records: JSON.parse($('entry-records').value)});
  await loadDatasets(result.id); tab('cleaner'); notice('Records imported. Your new dataset is ready to clean.', true);
}); });
$('draft-form').addEventListener('submit', event => { event.preventDefault(); const button = event.target.querySelector('button'); busy(button, async () => {
  const result = await post('drafts', {mode: $('draft-mode').value, template: $('draft-template').value, values: JSON.parse($('draft-values').value)});
  $('draft-output').value = result.body; $('copy-draft').disabled = false; notice('Draft saved for review.', true);
}); });
$('copy-draft').addEventListener('click', () => busy($('copy-draft'), async () => {
  try { await navigator.clipboard.writeText($('draft-output').value); notice('Draft copied.', true); }
  catch { $('draft-output').focus(); $('draft-output').select(); notice('Select and copy the draft using your keyboard.'); }
}));
$('event-form').addEventListener('submit', event => { event.preventDefault(); const button = event.target.querySelector('button'); busy(button, async () => {
  const result = await post('events', {title: $('event-title').value, start: new Date($('event-start').value).toISOString(), end: new Date($('event-end').value).toISOString(), description: $('event-description').value});
  await download(`events/${result.id}/download`, 'event.ics'); notice('Calendar file created. Import it into your calendar.', true);
}); });
async function loadHistory() {
  const [runs, actions] = await Promise.all([json('runs'), json('actions')]);
  if (!runs.length) $('run-history').replaceChildren(el('p', 'No cleaning runs yet. Add a dataset to get started.', 'muted'));
  else {
    const t = el('table'), head = el('thead'), row = el('tr'); ['Created', 'Status', 'Rows exported', 'Actions'].forEach(text => row.append(el('th', text))); head.append(row); t.append(head); const body = el('tbody');
    runs.forEach(run => {
      const r = el('tr'); r.append(el('td', new Date(run.created).toLocaleString()), el('td', run.status), el('td', String(run.report.output_rows ?? '—'))); const cell = el('td');
      const reportButton = el('button', 'Audit', 'text-button'); reportButton.addEventListener('click', () => busy(reportButton, () => download(`runs/${run.id}/report`, 'audit-report.json'))); cell.append(reportButton);
      if (run.status === 'completed') { const csvButton = el('button', 'CSV ↓', 'text-button'); csvButton.addEventListener('click', () => busy(csvButton, () => download(`runs/${run.id}/download`, 'cleaned-data.csv'))); cell.append(csvButton); }
      else if (run.report.error) cell.append(el('span', run.report.error)); r.append(cell); body.append(r);
    }); t.append(body); $('run-history').replaceChildren(t);
  }
  $('action-history').replaceChildren();
  if (!actions.length) $('action-history').append(el('p', 'No automations yet. Your saved local actions will appear here.', 'muted'));
  actions.forEach(action => {
    const div = el('div', undefined, 'history-item'); div.append(el('strong', action.kind.replaceAll('_', ' ')), el('small', ' · ' + new Date(action.created).toLocaleString()));
    if (action.kind === 'email_draft') div.append(el('p', action.payload.body));
    if (action.kind === 'data_entry') div.append(el('p', `${action.payload.rows} records imported`));
    if (action.kind === 'calendar_event') { div.append(el('p', action.payload.title)); const button = el('button', 'Download calendar file', 'text-button'); button.addEventListener('click', () => busy(button, () => download(`events/${action.id}/download`, 'event.ics'))); div.append(button); }
    $('action-history').append(div);
  });
}
$('refresh').addEventListener('click', () => busy($('refresh'), loadHistory));
$('token-button').addEventListener('click', () => $('token-dialog').showModal());
$('close-dialog').addEventListener('click', () => $('token-dialog').close());
$('token-form').addEventListener('submit', async event => {
  event.preventDefault(); token = $('api-token').value; sessionStorage.setItem('clearwork-token', token); $('api-token').value = ''; $('token-dialog').close();
  try { await loadDatasets(); notice('Token saved for this tab.', true); } catch (error) { notice(error.message); }
});
(async () => {
  try { const health = await json('health'); if (health.generation_configured) { const option = $('draft-mode').options[1]; option.disabled = false; option.textContent = 'Qwen AI · configured, review required'; } await loadDatasets(); }
  catch (error) { notice(error.message); }
})();
