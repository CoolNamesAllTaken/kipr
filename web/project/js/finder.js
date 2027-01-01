// The controls every view of a project shares, beside its tabs: which version is shown (version.js), the
// "Find part or net" box, and the line about the selected part or net with the ways to it (selection.js).
import { xrayShown, setXray, onXray } from './xray.js';
import { el, clear, badge } from './util.js';
import { VERSIONS, onlyVersion, versionOf, setVersion, onVersion } from './version.js';
import { selection, select, moveAgain, askMove, onSelection, onPlace, placeNow, setPlace } from './selection.js';
import { loadFound, searchFound, foundEntry, entryDetail, onlySide, otherName, placesOf, missingText } from './found.js';
import { plainName } from './copper.js';

const nameOf = (e) => (e.kind === 'net' ? plainName(e.id) : e.id);
const onlyBadge = (side) => (side ? badge('status', side === 'head' ? 'added' : 'removed', `Not in ${side === 'head' ? 'base' : 'head'}`) : null);
/** "only in head", coloured as added; "only in base", as removed; a renumbered part: "R9 in base". */
function onlyIn(entry, version = 'both') {
  const other = otherName(entry, version);
  if (other) {
    const b = badge('status', 'changed', `This part has the reference ${other.name} in ${other.side}`);
    b.textContent = `${other.name} in ${other.side}`;
    b.classList.add('as-is');
    return b;
  }
  const side = onlySide(entry);
  const b = onlyBadge(side);
  if (b) b.textContent = `only in ${side}`;
  return b;
}

/** Compare | Base | Head. A project with one version shows which it is. */
export function createVersionBar(project) {
  const only = onlyVersion(project);
  const bar = el('div', { class: 'seg version-bar', role: 'group', 'aria-label': 'Version' });
  const why = only && (only === 'head' ? 'This project was added: it has no base version.' : 'This project was removed: it has no head version.');
  const titles = { both: 'Compare base and head (c)', base: 'Show only the base version (c)', head: 'Show only the head version (c)' };
  for (const [v, label] of VERSIONS) {
    bar.append(el('button', { class: 'seg-btn', dataset: { version: v }, title: only && v !== only ? why : titles[v], disabled: only && v !== only ? true : null, onclick: () => setVersion(v) }, label));
  }
  const mark = () => { for (const b of bar.children) b.setAttribute('aria-pressed', String(b.dataset.version === versionOf(project))); };
  mark();
  return { el: bar, stop: onVersion(mark) };
}

const KINDS = [['all', 'All'], ['part', 'Parts'], ['net', 'Nets']];
let boxIds = 0;

/** The "Find part or net" box: a combobox over the project's parts and nets. */
export function createFinder(project) {
  const id = `find-list-${++boxIds}`;
  let found = null; let kind = 'all'; let rows = []; let active = -1;
  const input = el('input', { type: 'search', class: 'find-input', placeholder: 'Find part or net', title: 'Find a part or net (/)', 'aria-label': 'Find part or net',
    role: 'combobox', 'aria-expanded': 'false', 'aria-controls': id, 'aria-autocomplete': 'list', autocomplete: 'off', spellcheck: 'false' });
  const seg = el('div', { class: 'seg', role: 'group', 'aria-label': 'Search in' }, KINDS.map(([k, label]) => el('button', {
    class: 'seg-btn', type: 'button', dataset: { kind: k }, 'aria-pressed': String(k === kind),
    onclick: () => { kind = k; for (const b of seg.children) b.setAttribute('aria-pressed', String(b.dataset.kind === k)); render(); input.focus(); },
  }, label)));
  const list = el('ul', { id, class: 'find-list', role: 'listbox', 'aria-label': 'Parts and nets' });
  const count = el('p', { class: 'hint find-count', role: 'status' });
  const popup = el('div', { class: 'find-popup' }, seg, list, count);
  popup.hidden = true;
  const box = el('div', { class: 'find-box' }, input, popup);

  function render() {
    clear(list);
    active = -1;
    input.removeAttribute('aria-activedescendant');
    if (!found) { count.textContent = 'Loading…'; return; }
    const r = searchFound(found, input.value, { kind });
    rows = r.rows;
    rows.forEach((e, i) => {
      list.append(el('li', { id: `${id}-${i}`, role: 'option', class: 'find-row', 'aria-selected': 'false', dataset: { kind: e.kind, id: e.id },
        // before the input loses the focus
        onpointerdown: (ev) => ev.preventDefault(), onclick: () => pick(i), onpointermove: () => mark(i, false) },
      el('span', { class: 'find-kind' }, e.kind === 'net' ? 'Net' : 'Part'), el('span', { class: 'find-name' }, nameOf(e)),
      el('span', { class: 'find-detail' }, entryDetail(e)), onlyIn(e)));
    });
    const what = kind === 'part' ? 'parts' : kind === 'net' ? 'nets' : 'parts and nets';
    count.textContent = !r.total ? (input.value.trim() ? `No ${what.replace('and', 'or')} match.` : `This project has no ${what.replace('and', 'or')}.`)
      : r.total > rows.length ? `${rows.length} of ${r.total} ${what}. Type to narrow the list.` : `${r.total} ${r.total === 1 ? what.replace(/s\b/g, '').replace(' and ', ' or ') : what}`;
    if (rows.length && input.value.trim()) mark(0);
  }
  function mark(i, scroll = true) {
    list.children[active]?.setAttribute('aria-selected', 'false');
    active = i;
    const li = list.children[i];
    if (!li) return;
    li.setAttribute('aria-selected', 'true');
    input.setAttribute('aria-activedescendant', li.id);
    if (scroll) li.scrollIntoView({ block: 'nearest' });
  }
  function open() {
    if (!popup.hidden) return;
    popup.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    render();
  }
  function close() {
    popup.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }
  function pick(i) {
    const e = rows[i];
    if (!e) return;
    input.value = '';
    close();
    input.blur(); // the keys are the view's again
    select({ kind: e.kind, id: e.id });
  }
  input.addEventListener('focus', open);
  input.addEventListener('click', open);
  input.addEventListener('input', () => { open(); render(); });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (popup.hidden) { open(); return; }
      const n = rows.length;
      if (n) mark((active + (e.key === 'ArrowDown' ? 1 : -1) + n + (active < 0 && e.key === 'ArrowUp' ? 1 : 0)) % n);
    } else if (e.key === 'Enter') { e.preventDefault(); pick(active < 0 ? 0 : active); } else if (e.key === 'Escape') {
      e.preventDefault();
      if (input.value) { input.value = ''; render(); } else { close(); input.blur(); }
    }
  });
  const away = (e) => { if (!box.contains(e.target)) close(); };
  document.addEventListener('pointerdown', away);
  box.addEventListener('focusout', (e) => { if (e.relatedTarget && !box.contains(e.relatedTarget)) close(); });
  loadFound(project).then((f) => { found = f; if (!popup.hidden) render(); });
  return { el: box, focus() { input.focus(); input.select(); }, close() { input.value = ''; close(); input.blur(); }, stop() { document.removeEventListener('pointerdown', away); } };
}

/**
 * The selected part or net: what it is, the version it is only in, why the view can't show it, and the
 * buttons to each view. tabs: the project's tab ids; tab(): the one on show; go(tab) opens one.
 */
export function createSelectionBar(project, { tabs, tab, go }) {
  const bar = el('div', { class: 'selection-bar', role: 'region', 'aria-label': 'Selection' });
  bar.hidden = true;
  let found = null;
  let note = null; // what the view itself has to say, for one selection
  const WHERE = [['schematic', 'Show in schematic'], ['layout', 'Show in layout'], ['pcba3d', 'Show in 3D']];

  function render() {
    const sel = selection();
    bar.hidden = !sel;
    clear(bar);
    if (!sel) return;
    const entry = foundEntry(found, sel);
    const version = versionOf(project);
    const here = tab();
    const kind = sel.kind === 'net' ? 'net' : 'part';
    const missing = found ? missingText(entry, sel, here, version) : null;
    const text = missing || (note?.of === `${sel.kind}:${sel.id}` ? note.text : null);
    const places = entry ? placesOf(entry, version) : [];
    const now = Math.min(placeNow() ?? 0, Math.max(places.length - 1, 0));
    const step = (d) => setPlace((now + d + places.length) % places.length);
    bar.append(
      el('span', { class: 'selection-what', title: entry ? `${nameOf(entry)} ${entryDetail(entry, version)}` : null }, el('span', { class: 'muted' }, kind === 'net' ? 'Net' : 'Part'), ' ', el('strong', {}, entry ? nameOf(entry) : plainName(sel.id)),
        ' ', onlyIn(entry, version), ' ', el('span', { class: 'muted' }, entry ? entryDetail(entry, version) : '')),
      ...(text ? [el('span', { class: 'selection-note', role: 'status' }, text)] : []),
      el('span', { class: 'spacer' }),
      ...(here === 'pcba3d' && kind === 'net' && !missing ? [el('button', {
        class: 'btn small', dataset: { xray: '' }, 'aria-pressed': String(xrayShown()), title: 'See through the board to this net on every layer (x)',
        onclick: () => setXray(!xrayShown()),
      }, 'X-ray')] : []),
      ...(here === 'schematic' && places.length > 1 ? [el('span', { class: 'selection-places' },
        el('button', { class: 'btn small', 'aria-label': 'Previous place', title: 'Previous place', onclick: () => step(-1) }, '‹'),
        el('span', { role: 'status' }, `Place ${now + 1} of ${places.length}`),
        el('button', { class: 'btn small', 'aria-label': 'Next place', title: 'Next place', onclick: () => step(1) }, '›'))] : []),
      ...WHERE.filter(([t]) => tabs.includes(t)).map(([t, label]) => el('button', {
        class: 'btn small', dataset: { show: t }, disabled: entry && missingText(entry, sel, t, version) ? true : null,
        title: entry ? missingText(entry, sel, t, version) : null,
        onclick: () => { if (t === here) moveAgain(); else { askMove(); go(t); } },
      }, t === here ? `Zoom to ${kind}` : label)),
      el('button', { class: 'btn small', title: 'Clear selection (Esc)', onclick: () => select(null) }, 'Clear'));
  }
  const stops = [onSelection(render), onPlace(render), onVersion(render), onXray(render)];
  loadFound(project).then((f) => { found = f; render(); });
  render();
  return {
    el: bar, render,
    /** What the view has to say about the selection on show ("GND has no copper on this layer."), or null. */
    setNote(textNow) { const sel = selection(); note = textNow && sel ? { of: `${sel.kind}:${sel.id}`, text: textNow } : null; render(); },
    stop() { for (const s of stops) s(); },
  };
}
