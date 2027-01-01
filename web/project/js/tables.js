// BOM and netlist tables with text + status filters and sortable columns, and the impedance table. With one
// version picked (version.js) the BOM and the netlist list all of that version. ERC/DRC: findings.js.
import { el, clear, badge, arr, obj, cellText } from './util.js';
import { formatHash } from './route.js';
import { versionOf } from './version.js';
import { select } from './selection.js';
import { loadFound } from './found.js';
import { plainName } from './copper.js';

/** True if every whitespace-separated term of q occurs in hay (case-insensitive). */
export function matchesQuery(hay, q) {
  if (!q) return true;
  const h = String(hay).toLowerCase();
  return String(q).toLowerCase().split(/\s+/).filter(Boolean).every((t) => h.includes(t));
}

/** Counts of row.status values. */
export function statusCounts(rows, key = 'status') {
  const c = {};
  for (const r of rows) { const s = String(r[key] ?? 'unknown'); c[s] = (c[s] || 0) + 1; }
  return c;
}

/**
 * Generic filtered table. columns: [{title, get(row) -> Node|string, sort(row) -> string|number, cls}]
 * rows carry .status; hay(row) is the text searched by the filter box; at most `limit` rows are
 * shown at once; `tools`: with the filter box and the status buttons above.
 */
export function filteredTable(container, { rows, columns, hay, statuses, ctx, emptyText, rowClass, changesFilter = false, limit = Infinity, tools = true, current = () => false }) {
  // changesFilter: a first "Changes" option (every status but unchanged and minor), the default
  const state = { q: ctx.route.params.q || '', st: ctx.route.params.st || (changesFilter ? 'changes' : ''), sort: null, dir: 1 };
  const isChange = (r) => r.status !== 'unchanged' && r.status !== 'minor';
  const input = el('input', { type: 'search', class: 'table-filter', placeholder: 'Filter…', 'aria-label': 'Filter rows', value: state.q });
  const seg = el('div', { class: 'seg', role: 'group', 'aria-label': 'Status filter' });
  const counts = statusCounts(rows);
  const opts = [...(changesFilter ? [['changes', `Changes (${rows.filter(isChange).length})`]] : []),
    [changesFilter ? 'all' : '', `All (${rows.length})`], ...statuses.filter((s) => counts[s]).map((s) => [s, `${s} (${counts[s]})`])];
  for (const [s, label] of opts) {
    seg.append(el('button', { class: 'seg-btn', 'aria-selected': String(state.st === s), dataset: { st: s }, onclick: () => { state.st = s; sync(); } }, label));
  }
  const shown = el('span', { class: 'muted small' });
  const table = el('table', { class: 'grid' });
  const bar = el('div', { class: 'table-tools' }, input, seg, el('span', { class: 'spacer' }), shown);
  container.append(...(tools ? [bar] : []), el('div', { class: 'scroll-x' }, table));
  input.addEventListener('input', () => { state.q = input.value; sync(); });

  function sync() {
    for (const b of seg.children) b.setAttribute('aria-selected', String(b.dataset.st === state.st));
    ctx.setRoute({ params: { q: state.q || null, st: state.st === (changesFilter ? 'changes' : '') ? null : state.st || null } }, true);
    render();
  }

  function render() {
    clear(table);
    const head = el('tr', {}, columns.map((c, i) => el('th', { scope: 'col', class: c.cls || null },
      el('button', { class: 'th-sort', onclick: () => { state.dir = state.sort === i ? -state.dir : 1; state.sort = i; render(); } },
        c.title, state.sort === i ? (state.dir > 0 ? ' ▲' : ' ▼') : ''))));
    const byStatus = (r) => !state.st || state.st === 'all' || (state.st === 'changes' ? isChange(r) : r.status === state.st);
    let list = rows.filter((r) => byStatus(r) && matchesQuery(hay(r), state.q));
    if (state.sort !== null && columns[state.sort].sort) {
      const f = columns[state.sort].sort;
      list = [...list].sort((a, b) => {
        const x = f(a); const y = f(b);
        return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true })) * state.dir;
      });
    }
    const body = el('tbody', {}, list.slice(0, limit).map((r) => el('tr', { class: [rowClass?.(r), current(r) ? 'current' : ''].filter(Boolean).join(' ') || null, 'aria-current': current(r) ? 'true' : null }, columns.map((c) => el('td', { class: c.cls || null }, c.get(r))))));
    if (!list.length) body.append(el('tr', {}, el('td', { colspan: columns.length, class: 'muted' }, rows.length ? 'No rows match.' : emptyText)));
    table.append(el('thead', {}, head), body);
    shown.textContent = `${Math.min(list.length, limit)} of ${list.length > limit && list.length < rows.length ? `${list.length} matching` : rows.length}${list.length > limit ? '. Type to narrow the list.' : ''}`;
  }
  render();
  return {
    focus() { input.focus(); },
    /** `current` says something else: mark that row and go to it, past the filters if they hide it. */
    showCurrent(go) {
      const r = rows.find(current);
      if (r && go) {
        if (!matchesQuery(hay(r), state.q)) { state.q = ''; input.value = ''; }
        if (state.st && state.st !== 'all' && state.st !== r.status && !(state.st === 'changes' && isChange(r))) state.st = changesFilter ? 'all' : '';
        sync();
      } else render();
      if (r && go) table.querySelector('tr.current')?.scrollIntoView({ block: 'center' });
    },
  };
}

const ROW_CLASS = { added: 'row-added', removed: 'row-removed', changed: 'changed', modified: 'changed', moved: 'changed' };
const rowClass = (r) => ROW_CLASS[r.status] || null;

/** "old → new" cell: plain value when equal, del/ins when different. */
function delta(b, h) {
  const bs = cellText(b); const hs = cellText(h);
  if (bs === hs) return bs;
  return [bs ? el('del', {}, bs) : null, bs && hs ? ' → ' : null, hs ? el('ins', {}, hs) : null];
}

/** A net's name in a table: selects it (selection.js); the line above the table leads to it. */
const pickButton = (kind, id, text = id) => el('button', { class: 'pick', title: `Select ${kind} ${text}`, onclick: () => select({ kind, id }) }, text);

/** ref -> the tab that shows the part: the layout when it is on the board, else the schematic. */
function partTabs(project) {
  const onBoard = new Set();
  for (const c of arr(obj(project.pcba3d)?.components).filter(obj)) {
    for (const x of [c, obj(c.base), obj(c.head)]) for (const k of ['ref', 'designator']) if (typeof x?.[k] === 'string') onBoard.add(x[k]);
  }
  return (ref) => (obj(project.pcb) && onBoard.has(ref) ? 'layout' : obj(project.schematic) ? 'schematic' : null);
}

/** The references of a BOM row, each a link to the part. */
function refLinks(project) {
  const tabOf = partTabs(project);
  const link = (ref) => {
    const tab = tabOf(ref);
    return tab ? el('a', { class: 'pick', href: formatHash({ slug: project.slug, tab, params: { part: ref } }), title: `Show ${ref} in ${tab}`, onclick: () => select({ kind: 'part', id: ref }) }, ref)
      : pickButton('part', ref);
  };
  return (r) => { const refs = arr(r.refs).map(String); return refs.length ? refs.flatMap((ref, i) => (i ? [', ', link(ref)] : [link(ref)])) : String(r.key ?? ''); };
}

const field = (r, side, k) => obj(r[side])?.[k];
/** A field of a BOM row as text; "~" is KiCad's empty value. */
const val = (r, side, k) => { const t = cellText(field(r, side, k)).trim(); return t === '~' ? '' : t; };
const text = (r, k) => val(r, 'head', k) || val(r, 'base', k);

/** "DNP → populated" for a part of both versions, "DNP" for one that is not fitted. */
export function dnpWords(r) {
  const b = obj(r.base); const h = obj(r.head);
  const dnp = (s) => s.dnp === true;
  if (b && h && dnp(b) !== dnp(h)) return dnp(b) ? ['DNP', 'populated'] : ['populated', 'DNP'];
  return [b && dnp(b) ? 'DNP' : '', h && dnp(h) ? 'DNP' : ''];
}

/** The BOM of one version alone: every part it has, with that version's values. */
function bomOfVersion(container, rows, ctx, side, refs) {
  const list = rows.filter((r) => obj(r[side]));
  const get = (r, k) => val(r, side, k);
  return filteredTable(container, {
    rows: list, ctx, emptyText: `The ${side} version has no BOM.`,
    statuses: ['added', 'removed', 'changed', 'minor', 'unchanged'],
    hay: (r) => `${arr(r.refs).join(' ')} ${r.key} ${r.status} ${JSON.stringify(r[side])}`,
    columns: [
      { title: 'Status', get: (r) => badge('status', r.status), sort: (r) => r.status },
      { title: 'Ref', get: refs, sort: (r) => arr(r.refs)[0] || r.key || '' },
      { title: 'Value', get: (r) => get(r, 'value'), sort: (r) => get(r, 'value') },
      { title: 'DNP', get: (r) => (r[side].dnp === true ? 'DNP' : ''), sort: (r) => (r[side].dnp === true ? 0 : 1) },
      { title: 'Part number', get: (r) => [get(r, 'mpn'), get(r, 'supplier') ? el('div', { class: 'small muted' }, get(r, 'supplier')) : null], sort: (r) => get(r, 'mpn') || get(r, 'supplier') },
      { title: 'Footprint', get: (r) => get(r, 'footprint'), sort: (r) => get(r, 'footprint') },
    ],
  });
}

export function createBomView(project, container, ctx) {
  const bom = obj(project.bom);
  // minor rows (only fields that don't name the part changed; see kipr.project.classify) get their own status
  const rows = arr(bom?.rows).filter(obj).map((r) => ({ ...r, status: r.minor === true ? 'minor' : typeof r.status === 'string' ? r.status : 'unknown' }));
  if (!bom) { container.append(el('div', { class: 'empty' }, 'No BOM in this project.')); return { destroy() {} }; }
  const version = versionOf(project);
  const refs = refLinks(project);
  if (version !== 'both') {
    const one = bomOfVersion(container, rows, ctx, version, refs);
    return { destroy() {}, onKey: (e) => (e.key === '/' ? (e.preventDefault(), one.focus(), true) : false) };
  }
  // the fields that differ and have no column: behind a click, a changed part has up to a dozen
  const otherFields = (r) => {
    const b = obj(field(r, 'base', 'fields')) || {}; const h = obj(field(r, 'head', 'fields')) || {};
    const fc = obj(r.fields_changed);
    // the backend's classification when present (noise such as empty Sim.* fields is never listed)
    // (added/removed rows and older data: every non-empty field that differs, minus Sim.* / ki_* noise)
    const keys = fc ? [...arr(fc.significant), ...arr(fc.minor)].map(String) : [...new Set([...Object.keys(b), ...Object.keys(h)])]
      .filter((k) => !/^(sim\.|ki_)/i.test(k) && cellText(b[k]).trim() !== cellText(h[k]).trim());
    const inColumn = (k) => ['mpn', 'supplier'].some((c) => (val(r, 'base', c) || val(r, 'head', c)) && cellText(b[k]).trim() === val(r, 'base', c) && cellText(h[k]).trim() === val(r, 'head', c));
    const left = keys.filter((k) => !inColumn(k));
    return left.length ? el('details', {}, el('summary', {}, `Show ${left.length} field${left.length === 1 ? '' : 's'}`),
      left.map((k) => el('div', { class: 'small' }, el('span', { class: 'muted' }, `${k}: `), delta(b[k], h[k])))) : null;
  };
  // a design without part numbers, DNP parts or other fields has no column for them
  const some = (f) => rows.some(f);
  let picked = null; // the part of the picked change
  const t = filteredTable(container, {
    rows, ctx, emptyText: 'The BOM is empty.', rowClass, changesFilter: true, current: (r) => !!picked && arr(r.refs).includes(picked),
    statuses: ['added', 'removed', 'changed', 'minor', 'unchanged'],
    hay: (r) => `${arr(r.refs).join(' ')} ${r.key} ${r.status} ${dnpWords(r).join(' ')} ${JSON.stringify(r.base || {})} ${JSON.stringify(r.head || {})}`,
    columns: [
      { title: 'Status', get: (r) => badge('status', r.status), sort: (r) => r.status },
      { title: 'Ref', get: refs, sort: (r) => arr(r.refs)[0] || r.key || '' },
      { title: 'Value', get: (r) => delta(val(r, 'base', 'value'), val(r, 'head', 'value')), sort: (r) => text(r, 'value') },
      some((r) => dnpWords(r).some(Boolean)) && { title: 'DNP', get: (r) => delta(...dnpWords(r)), sort: (r) => { const [b, h] = dnpWords(r); return b !== h ? 0 : b ? 1 : 2; } },
      some((r) => text(r, 'mpn') || text(r, 'supplier')) && { title: 'Part number', get: (r) => [el('div', {}, delta(val(r, 'base', 'mpn'), val(r, 'head', 'mpn'))), el('div', { class: 'small muted' }, delta(val(r, 'base', 'supplier'), val(r, 'head', 'supplier')))], sort: (r) => text(r, 'mpn') || text(r, 'supplier') },
      { title: 'Footprint', get: (r) => delta(val(r, 'base', 'footprint'), val(r, 'head', 'footprint')), sort: (r) => text(r, 'footprint') },
      some(otherFields) && { title: 'Other fields', get: otherFields },
    ].filter(Boolean),
  });
  const apply = () => { const now = ctx.changes?.now('bom'); picked = now?.entry.ref || null; t.showCurrent(!!now?.bring); };
  const stop = ctx.changes?.on(apply);
  apply();
  return { destroy() { stop?.(); }, onKey: (e) => (e.key === '/' ? (e.preventDefault(), t.focus(), true) : false) };
}

export function createNetlistView(project, container, ctx) {
  const nl = obj(project.netlist);
  if (!nl) { container.append(el('div', { class: 'empty' }, 'No netlist in this project.')); return { destroy() {} }; }
  const rows = arr(nl.changes).filter(obj).map((r) => ({ ...r, status: typeof r.status === 'string' ? r.status : 'unknown' }));
  const pins = (list, cls) => arr(list).map((p) => el('code', { class: `pin ${cls}` }, String(p)));
  const version = versionOf(project);
  if (version !== 'both') return netsOfVersion(project, container, ctx, version, rows, pins);
  const t = filteredTable(container, {
    rows, ctx, emptyText: 'No net changes.', rowClass,
    statuses: ['added', 'removed', 'modified', 'renamed'],
    hay: (r) => `${r.net} ${r.status} ${arr(r.added).join(' ')} ${arr(r.removed).join(' ')} ${r.renamed_from || ''}`,
    columns: [
      { title: 'Status', get: (r) => badge('status', r.status), sort: (r) => r.status },
      { title: 'Net', get: (r) => [el('code', {}, pickButton('net', String(r.net ?? ''), plainName(r.net))), r.renamed_from ? el('div', { class: 'small muted' }, 'was ', el('code', {}, String(r.renamed_from))) : null], sort: (r) => String(r.net ?? '') },
      { title: 'Pins added', get: (r) => pins(r.added, 'add'), sort: (r) => arr(r.added).length },
      { title: 'Pins removed', get: (r) => pins(r.removed, 'del'), sort: (r) => arr(r.removed).length },
    ],
  });
  return { destroy() {}, onKey: (e) => (e.key === '/' ? (e.preventDefault(), t.focus(), true) : false) };
}

/** Every net of one version with its pins (the comparison lists the changed ones only). */
function netsOfVersion(project, container, ctx, side, changes, pins) {
  let t = null; let gone = false;
  const status = new Map(changes.map((r) => [r.net, r.status]));
  const loading = el('div', { class: 'loading' }, 'Loading nets…');
  container.append(loading);
  loadFound(project).then((found) => {
    if (gone) return;
    loading.remove();
    const rows = [...found.nets.values()].filter((n) => n.sides[side]).map((n) => ({ net: n.id, name: plainName(n.id), pins: n.sides[side].pins, status: status.get(n.id) || 'unchanged' }));
    t = filteredTable(container, {
      rows, ctx, emptyText: `The ${side} version has no nets.`, statuses: ['added', 'removed', 'modified', 'renamed', 'unchanged'],
      hay: (r) => `${r.name} ${r.status} ${r.pins.join(' ')}`,
      columns: [
        { title: 'Status', get: (r) => badge('status', r.status), sort: (r) => r.status },
        { title: 'Net', get: (r) => el('code', {}, pickButton('net', r.net, r.name)), sort: (r) => r.name },
        { title: 'Pins', get: (r) => String(r.pins.length), cls: 'num', sort: (r) => r.pins.length },
        { title: 'Connected to', get: (r) => pins(r.pins, '') },
      ],
    });
  });
  return { destroy() { gone = true; }, onKey: (e) => (e.key === '/' && t ? (e.preventDefault(), t.focus(), true) : false) };
}

const num = (v) => typeof v === 'number' && Number.isFinite(v);
// checks.impedance: Z per net class x layer (field solver or closed form), base -> head, judged by the controlled
// length out of tolerance. Compact: symbols in the table, the inputs (width groups, left-out stubs, stackup, model
// parameters, notes) in tooltips.
const IMP_FLAG = {
  new_violation: ['▲', 'newly out of tolerance', 'bad'],
  worse_violation: ['▲', 'out of tolerance, and not certainly as on base: see the finding', 'bad'],
  no_result: ['?', 'a result on base, none on head', 'warn'],
  violation: ['⚠', 'out of tolerance (also on base)', 'warn'],
  unsorted_violation: ['⚠', 'out of tolerance (base has no result to compare with)', 'warn'],
  fixed: ['✓', 'back in tolerance', 'ok'],
  stackup_shift: ['≋', 'Z moved by a stackup change', 'warn'],
  width_change: ['↔', 'track width or pair gap changed', 'warn'],
  target_change: ['◎', 'the class target changed', 'warn'],
};
const fx = (v, d = 1) => (num(v) ? v.toFixed(d) : '–');
const mmTxt = (v) => (num(v) ? String(+v.toFixed(4)) : '–');

/** Tooltip text for one side of an impedance row. */
export function impedanceSideTitle(label, sd) {
  if (!obj(sd)) return `${label}: —`;
  const routed = num(sd.routed_mm) ? sd.routed_mm : sd.length_mm;
  const lines = [`${label}: ${sd.structure ?? '?'} (${sd.model ?? 'no closed-form model'}), ${arr(sd.nets).length} net(s), ${fx(sd.length_mm)} of ${fx(routed)} mm controlled`];
  if (sd.solver) lines.push(`solver: ${sd.solver === 'field' ? `field${num(sd.error_pct) ? ` (error estimate ±${sd.error_pct.toFixed(2)} %)` : ''}` : 'closed form'}${num(sd.Z_closedform) && sd.solver === 'field' ? `, closed form ${fx(sd.Z_closedform)} Ω` : ''}`);
  const segs = arr(sd.segments).filter(obj);
  for (const g of segs) {
    lines.push(`${g.within === false ? '✗' : g.within ? '✓' : '·'} ${mmTxt(g.width)}${num(g.gap) ? `/${mmTxt(g.gap)}` : ''} mm × ${fx(g.length_mm)} mm: ${num(g.Z) ? `${fx(g.Z)} Ω (${g.deviation_pct > 0 ? '+' : ''}${fx(g.deviation_pct)} %)` : `no Z${g.error ? `: ${g.error}` : ''}`}`);
  }
  if (!segs.length) {
    const ws = arr(sd.widths).filter(obj);
    if (ws.length) lines.push(`widths: ${ws.map((w) => `${mmTxt(w.width)} mm × ${fx(w.length_mm)} mm`).join(', ')}`);
    const gs = arr(sd.gaps).filter(obj);
    if (gs.length) lines.push(`gaps: ${gs.map((g) => `${mmTxt(g.gap)} mm × ${fx(g.length_mm)} mm`).join(', ')}`);
  }
  const ex = arr(sd.excluded).filter(obj);
  if (ex.length) lines.push(`left out: ${ex.map((x) => `${mmTxt(x.width)} mm × ${fx(x.length_mm)} mm ${String(x.reason ?? '')}`).join(', ')}`);
  if (num(sd.coplanar_gap)) lines.push(`coplanar gap: ${mmTxt(sd.coplanar_gap)} mm`);
  const p = obj(sd.params);
  if (p) lines.push(`inputs: ${Object.entries(p).map(([k, v]) => `${k} ${mmTxt(v)}`).join(', ')}`);
  if (num(sd.Zcommon)) lines.push(`Zcommon ${fx(sd.Zcommon)} Ω`);
  for (const v of arr(sd.validity)) lines.push(`⚠ ${v}`);
  for (const v of arr(sd.notes)) lines.push(`· ${v}`);
  if (typeof sd.error === 'string' && sd.error) lines.push(`no Z: ${sd.error}`);
  return lines.join('\n');
}

/** checks.impedance of one version alone: its own numbers, nothing about what changed. */
export function impedanceOf(z, side) {
  const rows = arr(z.rows).filter((r) => obj(r) && obj(r[side])).map((r) => {
    const out = r[side].within === false;
    return { ...r, base: null, head: r[side], shift_pct: null, flags: [], severity: out ? 'warn' : 'ok', target: r.target };
  });
  return { ...z, rows, stackup_changes: [], count: { rows: rows.length, violations: rows.filter((r) => r.severity === 'warn').length, new_violations: 0 } };
}

export function impedanceCard(z) {
  const rows = arr(z.rows).filter(obj);
  const c = obj(z.count) || {};
  const sec = el('div', { class: 'impedance-check' });
  const field = z.solver === 'field';
  const method = `${z.method || 'closed-form estimate'}${z.boarddd ? `, boarddd ${z.boarddd}` : ''}. ${field
    ? 'Each Z carries the solver\'s own error estimate (hover a row).' : 'About ±2 % of a field solver inside the models\' validity ranges.'} Fab tolerance is ±10 %. Every track width (and pair gap) is evaluated and weighted by its length; launch stubs, breakouts and short pieces are left out. A review aid, not a sign-off.${z.solver_note ? `\n${z.solver_note}` : ''}`;
  sec.append(el('h3', {}, 'Impedance', ' ', el('span', { class: 'muted imp-method', title: method }, field ? 'field solver' : 'closed-form estimate'), ' ',
    num(c.new_violations) && c.new_violations ? badge('sev', 'error', 'newly out of tolerance, or worse') : num(c.violations) && c.violations ? badge('sev', 'warning') : null, ' ',
    rows.length ? badge('delta', `${num(c.violations) ? c.violations : 0} / ${num(c.rows) ? c.rows : 0} out of tol.`) : null));
  if (!rows.length) { sec.append(el('p', { class: 'muted' }, 'No net class has an impedance target.')); return sec; }
  const sc = arr(z.stackup_changes).filter(obj);
  if (sc.length) sec.append(el('p', { class: 'small muted' }, `Stackup: ${sc.map((x) => `${x.layer} ${x.field} ${cellText(x.base)} → ${cellText(x.head)}`).join('; ')}`));
  const body = rows.map((r) => {
    const t = obj(r.target) || {};
    const b = obj(r.base); const h = obj(r.head); const sd = h || b || {};
    const geo = (x) => (x ? `${mmTxt(x.width)}${num(x.gap) ? `/${mmTxt(x.gap)}` : ''}` : '–');
    const zTxt = b && h && num(b.Z) && num(h.Z) && Math.abs(h.Z - b.Z) >= 0.05 ? `${fx(b.Z)} → ${fx(h.Z)}` : fx((h || b || {}).Z);
    const dev = h && num(h.deviation_pct) ? `${h.deviation_pct > 0 ? '+' : ''}${h.deviation_pct.toFixed(1)} %` : '–';
    const out = h && num(h.length_out_mm) ? (h.length_out_mm > 0 ? `${fx(h.length_out_mm)} / ${fx(h.length_mm)}` : '0') : '–';
    const flags = arr(r.flags).filter((f) => IMP_FLAG[f]);
    const shift = num(r.shift_pct) ? ` (stackup alone ${r.shift_pct > 0 ? '+' : ''}${r.shift_pct.toFixed(1)} %)` : '';
    const warn = arr(sd.validity).length || (typeof sd.error === 'string' && sd.error);
    const title = [impedanceSideTitle('base', b), impedanceSideTitle('head', h), ...flags.map((f) => IMP_FLAG[f][1] + (f === 'stackup_shift' ? shift : ''))].join('\n\n');
    return el('tr', { class: r.severity === 'bad' ? 'row-removed' : null, title },
      el('td', { class: 'imp-sev' }, el('span', { class: `imp imp-${r.severity === 'bad' ? 'bad' : r.severity === 'warn' ? 'warn' : 'ok'}` }, r.severity === 'bad' ? '▲' : r.severity === 'warn' ? '⚠' : '✓')),
      el('td', {}, el('code', {}, String(r.class ?? '')), t.kind === 'differential' ? el('span', { class: 'muted small' }, ' diff') : null),
      el('td', {}, String(r.layer ?? '')),
      el('td', { class: 'small' }, String(sd.structure ?? '–').replace('coplanar_grounded', 'CPWG').replace('microstrip', 'MS').replace('stripline', 'SL')),
      el('td', { class: 'num' }, b && h && geo(b) !== geo(h) ? `${geo(b)} → ${geo(h)}` : geo(h || b)),
      el('td', { class: 'num' }, zTxt, warn ? el('span', { class: 'imp-warn-dot', title: 'outside the model\'s validity range or no Z: see the tooltip' }, ' *') : null),
      el('td', { class: 'num' }, `${fx(t.target, 0)} ±${fx(t.tolerance_pct, 0)}%`),
      el('td', { class: 'num' }, dev),
      el('td', { class: `num${h && h.within === false ? ' warn-text' : ''}`, title: 'controlled length out of tolerance / controlled length, mm' }, out),
      el('td', { class: 'imp-flags' }, flags.map((f) => el('span', { class: `imp imp-${IMP_FLAG[f][2]}`, title: IMP_FLAG[f][1] + (f === 'stackup_shift' ? shift : '') }, IMP_FLAG[f][0]))));
  });
  sec.append(el('div', { class: 'scroll-x' }, el('table', { class: 'grid impedance' },
    el('thead', {}, el('tr', {}, ['', 'Class', 'Layer', 'Str.', 'w/gap mm', 'Z Ω', 'Target', 'Dev.', 'Out mm', ''].map((x) => el('th', { scope: 'col' }, x)))),
    el('tbody', {}, body))),
  el('p', { class: 'small muted' }, 'w/gap, Z and Dev. are the longest-routed width; Out is the length (any width) out of tolerance. ▲ new or worse violation · ⚠ out of tolerance / check · ≋ stackup change · ↔ width/gap change · * outside the model\'s range. Hover a row for every width and the inputs.'));
  return sec;
}

