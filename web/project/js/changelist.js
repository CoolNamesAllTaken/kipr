// The one list of a project's changes, the same beside every view (docs/CONTRACT-project.md, "ChangeList"): each change
// once, its words (say.js), a tick for "reviewed" (reviewed.js) and the places it shows. Picking one shows it in the
// view that is open, or in one that can show it. Everything in here comes from a pull request: text only, no markup.
import { el, clear, arr, obj, bbox } from './util.js';
import { describeChange } from './changes.js';
import { sayOf, sayLine, sayMore } from './say.js';
import { smartOn, onSmart } from './smart.js';
import { select, selection, onSelection } from './selection.js';
import { matchesQuery } from './tables.js';

const LONG = 12; // a longer list gets a filter
const ROWS = 200; // rows of a folded line that are made at once

// --- the data --------------------------------------------------------------------------------------------

const str = (v) => (typeof v === 'string' ? v : '');
const hash = (s) => { let a = 0x811c9dc5; for (let i = 0; i < s.length; i++) a = Math.imul(a ^ s.charCodeAt(i), 0x01000193) >>> 0; return `x${a.toString(16)}${s.length.toString(16)}`; };
const sidesOf = (c) => { const base = bbox(c?.base_bbox_mm); const head = bbox(c?.head_bbox_mm); return base || head ? { base, head } : null; };

/** A review made before there was one list: each change is an entry of its own. */
function singly(project) {
  const items = []; const count = {};
  const add = (c, at) => {
    const group = c.minor ? 'minor' : c.move_only ? 'moved' : ['routing', 'properties'].includes(c.group) ? c.group : undefined;
    if (group) count[group] = (count[group] || 0) + 1;
    items.push({ kind: str(c.kind), ref: ['symbol', 'footprint'].includes(c.kind) ? c.ref : undefined, group, ...at });
  };
  for (const s of arr(obj(project.schematic)?.sheets).filter(obj)) arr(s.changes).forEach((c, i) => { if (obj(c)) add(c, { sch: [[s.id, i]] }); });
  arr(obj(project.pcb)?.changes).forEach((c, i) => { if (obj(c)) add(c, { pcb: [i] }); });
  const words = { routing: ['tracks and vias', false], properties: ['parts: only fields or attributes', false], moved: ['moved, same connections', true], minor: ['minor changes', true] };
  return { items, groups: Object.fromEntries(Object.entries(words).filter(([g]) => count[g]).map(([g, [label, quiet]]) => [g, { label: `${count[g]} ${label}`, quiet }])) };
}

const read = new WeakMap();
/**
 * The project's changes: {items: [entry], groups: [{key, label, quiet}], elsewhere: [{tab, label}]}. An entry: {id, kind, ref, say, where, group,
 * places: {schematic: [{sheet, box, sides, what, change}], layout: [{layer, layers, box, sides, what, change}]}}.
 */
export function changesOf(project) {
  if (read.has(project)) return read.get(project);
  const sheets = new Map(arr(obj(project.schematic)?.sheets).filter((s) => obj(s) && typeof s.id === 'string').map((s) => [s.id, s]));
  const pcb = arr(obj(project.pcb)?.changes);
  const list = obj(project.change_list) || singly(project);
  const groups = Object.entries(obj(list.groups) || {}).filter(([, g]) => obj(g)).map(([key, g]) => ({ key, label: str(g.label) || key, quiet: g.quiet === true }));
  const known = new Set(groups.map((g) => g.key));
  const place = (c) => ({ change: c, box: bbox(c?.bbox_mm), sides: sidesOf(c), what: str(c?.what) });
  const items = arr(list.items).filter(obj).map((x) => {
    const schematic = arr(x.sch).map((at) => {
      const s = Array.isArray(at) ? sheets.get(at[0]) : null;
      const c = s && at[1] !== null ? obj(arr(s.changes)[at[1]]) : null;
      return !s || (at[1] !== null && !c) ? null : { sheet: s.id, ...place(c) };
    }).filter(Boolean);
    const layout = arr(x.pcb).map((i) => obj(pcb[i])).filter(Boolean).map((c) => ({ ...place(c), layer: str(c.layer) || null, layers: [...arr(c.layers), ...arr(c.holes)].filter((l) => typeof l === 'string') }));
    if (typeof x.layer === 'string') {
      const at = { ...place(null), layer: x.layer, layers: [x.layer] };
      const boxes = arr(x.boxes).map(bbox).filter(Boolean);
      layout.push(...(boxes.length ? boxes.map((box) => ({ ...at, box })) : [at]));
    }
    const change = [...schematic, ...layout].map((p) => p.change).find(Boolean) || {};
    const say = sayOf(x) || describeChange(change).say || ((d) => ({ title: d.title, is: d.detail ? [[d.detail, null, null]] : [], note: '', fields: [], lines: [], moreLines: 0 }))(describeChange(change));
    return {
      id: str(x.id).slice(0, 64) || hash(JSON.stringify([x, change])), kind: str(x.kind), ref: str(x.ref) || null, say, group: known.has(x.group) ? x.group : null,
      where: whereText(x, schematic, layout, sheets), places: { schematic, layout },
    };
  });
  const elsewhere = arr(list.elsewhere).filter((x) => obj(x) && str(x.label)).map((x) => ({ tab: ['netlist', 'checks'].includes(x.tab) ? x.tab : null, label: x.label.slice(0, 300) }));
  const out = { items, groups: groups.filter((g) => items.some((x) => x.group === g.key)), elsewhere };
  read.set(project, out);
  return out;
}

/** Where a change is, as far as its words don't say it: "Power", "Power and 2 more", "B.Cu", "only in the schematic". */
function whereText(x, schematic, layout, sheets) {
  if (x.only === 'schematic' || x.only === 'layout') return `only in the ${x.only}`;
  if (x.ref || x.kind === 'drawing' || x.kind === 'layer') return '';
  if (schematic.length) {
    const names = [...new Set(schematic.map((p) => str(sheets.get(p.sheet).title) || p.sheet))];
    return sheets.size > 1 ? names[0] + (names.length > 1 ? ` and ${names.length - 1} more` : '') : '';
  }
  return layout[0]?.layer || '';
}

/** Whether nobody has to look at a folded line. Moved items with the same connections only count in the raw diff. */
export const isQuiet = (g) => !!g?.quiet && !(g.key === 'moved' && !smartOn());

/** What one goes through with n and p: the listed changes, then those of the folded lines that aren't quiet. */
export function sequence({ items, groups }) {
  return [...items.filter((x) => !x.group), ...groups.filter((g) => !isQuiet(g)).flatMap((g) => items.filter((x) => x.group === g.key))];
}

/** The views an entry can be shown in. `parts`: the references of the 3D view, `bom`: of the BOM. */
export function tabsOfEntry(entry, { parts, bom }) {
  return [entry.places.schematic.length && 'schematic', entry.places.layout.length && 'layout', entry.ref && parts.has(entry.ref) && 'pcba3d', entry.ref && bom.has(entry.ref) && 'bom'].filter(Boolean);
}

const among = new WeakMap();
/** The references the 3D view has, and those the BOM lists as changed. */
function partsIn(project) {
  if (!among.has(project)) {
    const refs = (rows, get) => new Set(arr(rows).filter(obj).flatMap(get).filter((r) => typeof r === 'string'));
    among.set(project, { parts: refs(obj(project.pcba3d)?.components, (c) => [c.ref]), bom: refs(obj(project.bom)?.rows, (r) => (r.status === 'unchanged' || r.minor ? [] : arr(r.refs))) });
  }
  return among.get(project);
}

/** How many changes a view shows. */
export const countIn = (project, view) => sequence(changesOf(project)).filter((e) => tabsOfEntry(e, partsIn(project)).includes(view)).length;

// --- the list of the open project ------------------------------------------------------------------------

/**
 * The change list beside the views. tab(): the open one; go(tab): open another; further(d): the next project's list when
 * n or p runs off this one (false: there is none); reviewed: createReviewed(); changed(): what belongs in the URL changed.
 */
export function createChanges(project, { tab, go, further, reviewed, changed }) {
  const data = changesOf(project);
  const tabsOf = (e) => tabsOfEntry(e, partsIn(project));
  const listeners = new Set();
  const opened = new WeakSet(); // entries whose fields are open
  const unfolded = new Set(); // groups that are open
  let current = null; // the picked entry
  let active = false; // and whether it is what the views show (not after a part or net was picked)
  let at = 0; // which of its places
  let bring = false; // the view that applies it next also goes there
  let auto = false; // a view has picked it when it first opened, not the reader
  let peek = null; // where a view opens that can't show the picked one
  let query = '';
  let hide = false; // reviewed ones
  const done = (e) => reviewed.has(`${project.slug}:${e.id}`);
  const listed = () => sequence(data);

  const title = el('h2', {});
  const count = el('span', { class: 'muted changes-done' });
  const prevBtn = el('button', { class: 'btn small', title: 'Previous change (p)', 'aria-label': 'Previous change', onclick: () => step(-1) }, '‹');
  const nextBtn = el('button', { class: 'btn small', title: 'Next change (n)', 'aria-label': 'Next change', onclick: () => step(1) }, '›');
  const filter = el('input', { type: 'search', class: 'changes-filter', placeholder: 'Filter changes', 'aria-label': 'Filter changes' });
  filter.addEventListener('input', () => { query = filter.value; render(); });
  const hideBox = el('input', { type: 'checkbox' });
  hideBox.addEventListener('change', () => { hide = hideBox.checked; render(); });
  const tools = el('div', { class: 'changes-tools' }, filter, el('label', { class: 'check' }, hideBox, 'Hide reviewed'));
  const list = el('ol', { class: 'change-list' });
  const folds = el('div', { class: 'change-groups' });
  const aside = el('p', { class: 'hint elsewhere' }, 'Not in this list: ', data.elsewhere.flatMap((x, i) => [i ? ', ' : '', x.tab ? el('button', { class: 'linklike', onclick: () => go(x.tab) }, x.label) : x.label]));
  const body = el('div', { class: 'changes-body' }, list, folds, aside);
  const markBtn = el('button', { class: 'btn primary mark-reviewed', title: 'Tick this change and go to the next one that is not reviewed (e)', onclick: () => mark() });
  const notKept = el('p', { class: 'hint' }, 'This page can’t save the ticks. They are gone when you close it.');
  const box = el('section', { class: 'changes', 'aria-label': 'Changes' },
    el('div', { class: 'changes-head' }, title, count, el('span', { class: 'spacer' }), prevBtn, nextBtn), tools, body, markBtn, notKept);

  const matches = (e) => (!hide || !done(e) || (active && e === current)) && matchesQuery([e.say.title, e.say.note, e.where, ...e.say.is.flat(), ...e.say.lines.map((l) => l[1]), ...e.say.fields.flat()].filter(Boolean).join(' '), query);

  function row(e) {
    const more = sayMore(e.say, opened, e);
    const on = active && e === current;
    const ticked = done(e);
    const tick = el('input', { type: 'checkbox', checked: ticked || null, title: 'Reviewed', 'aria-label': `Reviewed: ${e.say.title}` });
    tick.addEventListener('change', () => reviewed.set([`${project.slug}:${e.id}`], tick.checked));
    return el('li', { class: `change-row${ticked ? ' reviewed' : ''}${more ? ' has-more' : ''}`, dataset: { id: e.id } }, tick,
      el('div', { class: 'change-cell' }, el('button', { class: `change${on ? ' active' : ''}`, 'aria-current': on ? 'true' : null, onclick: () => pick(e) }, sayLine(e.say, e.where)), more));
  }

  function renderFold(g) {
    const items = data.items.filter((x) => x.group === g.key);
    const shown = items.filter(matches);
    if (!shown.length) return null;
    const quiet = isQuiet(g);
    const n = items.filter(done).length;
    const tick = quiet ? null : el('input', { type: 'checkbox', checked: n === items.length || null, title: 'Reviewed', 'aria-label': `Reviewed: ${g.label}` });
    if (tick) {
      tick.indeterminate = n > 0 && n < items.length;
      tick.addEventListener('change', () => reviewed.set(items.map((x) => `${project.slug}:${x.id}`), tick.checked));
    }
    const rows = el('ol', { class: 'change-list' });
    const fill = () => {
      clear(rows);
      const here = shown.indexOf(current);
      const upTo = Math.max(ROWS, here + 1);
      rows.append(...shown.slice(0, upTo).map(row));
      if (shown.length > upTo) rows.append(el('li', { class: 'muted small' }, `${shown.length - upTo} more. Filter to find one.`));
    };
    const fold = el('details', { class: 'change-group', dataset: { group: g.key }, open: unfolded.has(g.key) || null }, el('summary', {}, g.label), rows);
    if (fold.open) fill();
    fold.addEventListener('toggle', () => { if (fold.open === unfolded.has(g.key)) return; if (fold.open) { unfolded.add(g.key); fill(); } else unfolded.delete(g.key); });
    return el('div', { class: `change-fold${quiet ? ' quiet' : ''}${!quiet && n === items.length ? ' reviewed' : ''}` }, tick, fold);
  }

  function render() {
    const all = listed();
    const n = all.filter(done).length;
    const plain = data.items.filter((x) => !x.group || (x.group === 'moved' && !smartOn()));
    title.textContent = `${all.length} change${all.length === 1 ? '' : 's'}`;
    count.textContent = all.length ? (n === all.length ? 'all reviewed' : `${n} reviewed`) : '';
    count.hidden = !n;
    tools.hidden = data.items.length <= LONG;
    prevBtn.disabled = nextBtn.disabled = !all.length;
    const shown = plain.filter(matches);
    const top = body.scrollTop;
    const focus = focused();
    clear(list); clear(folds);
    list.append(...shown.map(row));
    folds.append(...data.groups.filter((g) => !(g.key === 'moved' && !smartOn())).map(renderFold).filter(Boolean));
    if (!shown.length && !folds.children.length) list.append(el('li', { class: 'muted empty-li' }, all.length ? 'No change matches.' : 'No changes listed.'));
    aside.hidden = !data.elsewhere.length || !!query;
    body.scrollTop = top;
    markBtn.hidden = !active || !current || !all.includes(current);
    markBtn.textContent = current && done(current) ? 'Mark as not reviewed' : 'Mark as reviewed';
    notKept.hidden = reviewed.kept;
    focus?.();
  }
  /** The rows are made anew: what gives the keyboard's focus back to the same row, null when it is elsewhere. */
  function focused() {
    const f = document.activeElement;
    if (!body.contains(f)) return null;
    const id = f.closest('.change-row')?.dataset.id;
    const group = f.closest('.change-fold')?.querySelector('.change-group')?.dataset.group;
    const tick = f.matches('input');
    return () => {
      const li = id ? [...body.querySelectorAll('.change-row')].find((x) => x.dataset.id === id) : [...body.querySelectorAll('.change-fold')].find((x) => x.querySelector('.change-group').dataset.group === group);
      li?.querySelector(tick ? ':scope > input' : id ? '.change' : 'summary')?.focus({ preventScroll: true });
    };
  }

  function tell() { for (const fn of [...listeners]) fn(); }

  /** Show an entry; picked again: its next place. `go: false`: in the view that is opening, whichever has it. */
  function pick(e, { place = null, go: open = true, byItself = false } = {}) {
    const again = active && e === current;
    const here = e.places[tab()] || [];
    at = place ?? (again && here.length > 1 ? (at + 1) % here.length : 0);
    current = e;
    active = true;
    auto = byItself;
    bring = true;
    if (e.group) unfolded.add(e.group);
    if (selection()) select(null);
    render();
    reveal();
    changed();
    if (open && !tabsOf(e).includes(tab()) && tabsOf(e).length) { go(tabsOf(e).find((t) => t !== 'bom') || 'bom'); return; } // comes back here through the view
    tell();
  }
  function reveal() {
    const li = [...box.querySelectorAll('.change-row')].find((x) => x.dataset.id === current?.id);
    li?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }

  function step(d) {
    const seq = listed().filter((e) => matches(e));
    if (!seq.length) { further(d); return; }
    const i = seq.indexOf(current);
    const j = i < 0 ? (d > 0 ? 0 : seq.length - 1) : i + d;
    if (j < 0 || j >= seq.length) { if (!further(d)) pick(seq[(j + seq.length) % seq.length], { place: 0 }); return; }
    pick(seq[j], { place: 0 });
  }

  /** Tick the picked change and go on to the next one that isn't; on a ticked one: take the tick off. */
  function mark() {
    if (!active || !current) return;
    const was = done(current);
    const seq = listed();
    const i = seq.indexOf(current);
    if (i < 0) return;
    reviewed.set([`${project.slug}:${current.id}`], !was);
    if (was) return;
    const next = [...seq.slice(i + 1), ...seq.slice(0, i)].find((e) => !done(e));
    if (next) pick(next, { place: 0 }); else further(1, true);
  }

  const stops = [reviewed.on(render), onSmart(render), onSelection((sel) => { if (sel && active) { active = false; render(); tell(); } })];
  render();

  return {
    el: box, data, pick, step, mark,
    /** What the view shows: {entry, place, bring} of the picked change, or null. Asking takes the request to go there. */
    now(view) {
      if (!active || !current) return null;
      const aside = peek;
      peek = null;
      if (aside && !tabsOf(current).includes(view)) return { entry: aside, place: aside.places[view]?.[0] || null, bring: true, passive: true };
      const places = current.places[view] || [];
      const b = bring;
      if (tabsOf(current).includes(view)) bring = false;
      return { entry: current, place: places[at % Math.max(places.length, 1)] || null, bring: b };
    },
    /** Where the view that opens now is about to go: a place, or null when it stays as it was left. */
    ahead(view) {
      if (!active || !current) return null;
      const places = current.places[view] || [];
      if (!tabsOf(current).includes(view)) return peek?.places[view]?.[0] || null;
      return bring ? places[at % Math.max(places.length, 1)] || null : null;
    },
    /** Go there again, or in the view that opens next. */
    askBring() { bring = active; },
    get entry() { return active ? current : null; },
    /** Whether the reader picked it: then every view goes to it, also one that was left somewhere else. */
    get asked() { return active && !auto; },
    /** A view opens for the first time and nothing else is asked for: pick the first change it can show that is not
     * reviewed; when another one is picked already, the view only opens there (now().passive). */
    open(view) {
      const all = listed().filter((e) => tabsOf(e).includes(view));
      const e = all.find((x) => !done(x)) || all[0];
      if (!e || (active && tabsOf(current).includes(view))) return;
      if (active) peek = e; else pick(e, { go: false, byItself: true });
    },
    /** The view to see a change in, and that of the first one that is not reviewed. */
    tabOf: (e) => tabsOf(e).find((t) => t !== 'bom') || null,
    firstTab() { const e = listed().find((x) => !done(x)) || listed()[0]; return e ? tabsOf(e).find((t) => t !== 'bom') || null : null; },
    /** A drawing that differs without a known change: where it differs, once that is measured. */
    setRegions(view, item, boxes) {
      if (!boxes.length) return;
      for (const e of data.items) {
        const p = e.places[view]?.[0];
        if (!p || p.change || p.box || (p.sheet ?? p.layer) !== item) continue; // known already
        e.places[view] = boxes.map((b) => ({ ...p, box: b }));
        if (e === current && active) { bring = true; tell(); }
      }
    },
    params: () => ({ change: active && current ? current.id : null }),
    /** change= of a route; whether it names one of this project. `goThere`: false when the route says what to zoom to. */
    fromParams(params, goThere = true) {
      const e = params?.change ? data.items.find((x) => x.id === params.change) : null;
      if (e && !(active && e === current)) { current = e; active = true; auto = false; at = 0; bring = goThere; if (e.group) unfolded.add(e.group); render(); reveal(); tell(); }
      return !!e;
    },
    clear() { if (!active) return; active = false; render(); tell(); changed(); },
    on(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    onKey(e) {
      if (e.key === 'n') { step(1); return true; }
      if (e.key === 'p') { step(-1); return true; }
      if (e.key === 'e') { mark(); return true; }
      return false;
    },
    stop() { for (const s of stops) s(); listeners.clear(); },
  };
}
