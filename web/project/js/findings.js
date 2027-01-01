// ERC, DRC, schematic grid and impedance findings in one place: what is new first, what was there before folded
// away, and nothing called new or old when the review does not know. A finding links to its spot: the right
// sheet, the right side of the board, the version it is in.
import { el, badge, arr, obj } from './util.js';
import { formatHash } from './route.js';
import { versionOf } from './version.js';
import { select } from './selection.js';
import { plainName } from './copper.js';
import { filteredTable, impedanceCard, impedanceOf } from './tables.js';

const num = (v) => typeof v === 'number' && Number.isFinite(v);
const str = (v) => (typeof v === 'string' ? v : '');
const point = (p) => (Array.isArray(p) && p.length === 2 && p.every(num) ? p : null);
const box4 = (b) => Array.isArray(b) && b.length === 4 && b.every(num) && b[2] > 0 && b[3] > 0;
const many = (n, one, more = `${one}s`) => `${n} ${n === 1 ? one : more}`;
const list = (names) => (names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`);

/** Link to a spot on a schematic sheet: #/p/<slug>/schematic/<sheet>?at=x,y,w,h (or x,y). */
export function sheetSpotHash(slug, sheet, bboxMm, posMm, ver = null) {
  let at = null;
  if (box4(bboxMm)) at = bboxMm.map((v) => +v.toFixed(3)).join(',');
  else if (point(posMm)) at = posMm.map((v) => +v.toFixed(3)).join(',');
  return formatHash({ slug, tab: 'schematic', item: typeof sheet === 'string' ? sheet : null, params: { at, ver } });
}

/** The viewer's id of an ERC finding's sheet: the backend's, else the one KiCad's path ("/power/") must be, else null. */
export function sheetIdOf(project, v) {
  const ids = new Set(arr(obj(project.schematic)?.sheets).filter(obj).map((s) => s.id));
  if (typeof v.sheet_id === 'string') return ids.has(v.sheet_id) ? v.sheet_id : null;
  if (typeof v.sheet !== 'string') return null;
  const slug = (n) => n.toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'sheet';
  // KiCad 10 lists the findings of every sheet under "/": without the backend's word that is no answer
  if (v.sheet === '/' && ids.size > 1) return null;
  const id = ['root', ...v.sheet.split('/').filter(Boolean).map(slug)].join('/');
  return ids.has(id) && !ids.has(`${id}-2`) ? id : null; // two sheets of one name: which one is not known
}

/** {layer, side} of a DRC finding: the backend's, else from KiCad's own layer names in the items ("on B.Cu"). */
export function boardSpotOf(v) {
  const said = arr(v.items).map((t) => /\bon ([FB])\.[A-Za-z]+(?:,|$)/.exec(str(t))).find(Boolean);
  const side = v.side === 'top' || v.side === 'bottom' ? v.side : said && typeof v.layer !== 'string' ? (said[1] === 'F' ? 'top' : 'bottom') : null;
  return { side, layer: str(v.layer) || null };
}

/** The version to show a finding in, as a ver= value: a fixed one is only in base, the others are in head. */
const verFor = (state, version) => (state === 'fixed' ? 'base' : version === 'base' ? 'both' : null);

function drcWhere(project, v, state, version, onBase) {
  const p = point(onBase ? v.base_pos_mm : null) || point(v.pos_mm);
  if (!p || !obj(project.pcb)) return null;
  const { side, layer } = boardSpotOf(v);
  const inner = !side && /^In\d+\.Cu$/.test(layer || '') && arr(project.pcb.layers).some((l) => obj(l)?.id === layer) ? layer : null;
  const at = p.map((x) => +x.toFixed(3)).join(',');
  return {
    href: formatHash({ slug: project.slug, tab: 'layout', item: inner, params: { at, view: side, ver: onBase ? null : verFor(state, version) } }),
    label: 'Show in layout', text: `${layer || side || ''} (${p[0].toFixed(2)}, ${p[1].toFixed(2)})`.trim(),
  };
}

function ercWhere(project, v, state, version, onBase) {
  const id = sheetIdOf(project, v);
  const sheets = arr(obj(project.schematic)?.sheets).filter(obj);
  const title = (x) => str(sheets.find((s) => s.id === x)?.title);
  if (id === null) return { href: null, text: str(v.sheet) && v.sheet !== '/' ? `sheet ${v.sheet}` : 'sheet not known' };
  // a file used by several sheets: this one, or one of the others
  const others = arr(v.sheet_ids).filter((x) => x !== id && title(x)).map(title);
  const text = `${title(id) || str(v.sheet)}${others.length ? ` or ${list(others)} (same file)` : ''}`;
  return { href: sheetSpotHash(project.slug, id, null, point(onBase ? v.base_pos_mm : null) || v.pos_mm, onBase ? null : verFor(state, version)), label: 'Show in schematic', text: `sheet ${text}` };
}

const fx = (v, d = 1) => (num(v) ? v.toFixed(d) : '?');

// what a new finding says before the one that base has: its `why` (kipr/project/existing.py), none in an older review
const WHY = { worse: 'Worse, in base', changed: 'Changed, in base', unsure: 'May not be new, in base', net: 'Another net, in base' };
const whyOf = (x) => (Object.hasOwn(WHY, str(x.why)) ? x.why : 'worse');
const AWAY = 2; // mm: an existing finding farther than that from where base has it says so

/** Whether a row out of tolerance in both versions is not certainly as bad as before: said by the backend, in an older review by the figures. */
export function impedanceWorse(r) {
  if (arr(r.flags).includes('worse_violation')) return true;
  const b = obj(r.base); const h = obj(r.head);
  if (!b || !h || b.within !== false || h.within !== false || Array.isArray(h.nets_out)) return false;
  return ['worst_deviation_pct', 'deviation_pct', 'length_out_mm'].some((k) => num(b[k]) && num(h[k]) && Math.abs(h[k]) > Math.abs(b[k]) + 0.05)
    || (Array.isArray(b.nets) && arr(h.nets).some((n) => !b.nets.includes(n)));
}

/**
 * What an impedance row is for the reviewer: 'new' (newly out of tolerance, or worse than in base), 'existing',
 * 'fixed', 'unknown' (out of tolerance, base has no result), 'noresult' (head has none), null when it is fine.
 */
export function impedanceState(r) {
  const flags = arr(r.flags);
  const b = obj(r.base); const h = obj(r.head);
  if (impedanceWorse(r)) return 'new';
  if ((flags.includes('no_result') && !flags.includes('new_violation')) || (typeof b?.within === 'boolean' && h && typeof h.within !== 'boolean')) return 'noresult';
  if (str(h?.error) && typeof h.within !== 'boolean') return 'existing'; // no result in base either
  if (h?.within === false) {
    if (flags.includes('violation')) return 'existing';
    // base has this class on this layer, but no result for it: older reviews called that new
    if (flags.includes('new_violation') && !(obj(r.base) && typeof r.base.within !== 'boolean')) return 'new';
    return 'unknown';
  }
  return flags.includes('fixed') ? 'fixed' : null;
}

/** State of a schematic item off the grid: a check of all items also lists the ones that are not new. */
export const gridState = (g, f) => (g.compared === false || f.change === 'unknown' ? 'unknown' : f.change === 'unchanged' ? 'existing' : 'new');

/**
 * All findings of a project: [{state: 'new' | 'noresult' | 'unknown' | 'existing' | 'fixed', check, severity, type, text, items, fonts,
 * was: what base has instead of a new one, why: 'worse' | 'changed' | 'unsure' | 'net', away: mm between an existing one and where base has it, where: {href, label, text} | null, nets, layer}], and what is not known: missing (checks without a result),
 * noBase (checks whose base has none), unlisted ({check: n} existing ones an older or a long review does not list).
 */
export function findingsOf(project, version = 'both') {
  const apart = (a, b) => { const [p, q] = [point(a), point(b)]; return p && q ? Math.hypot(p[0] - q[0], p[1] - q[1]) : 0; };
  const checks = obj(project.checks) || {};
  const out = []; const missing = []; const noBase = []; const unlisted = {}; const checked = [];
  const onBase = version === 'base';
  for (const [kind, name, there] of [['erc', 'ERC', obj(project.schematic)], ['drc', 'DRC', obj(project.pcb)]]) {
    const c = obj(checks[kind]);
    if (!c) { if (there) missing.push(name); continue; }
    checked.push(name);
    if (c.compared === false) noBase.push(name);
    const add = (state, rows) => {
      for (const r of arr(rows).filter(obj)) {
        const old = onBase && state === 'new' ? obj(r.base) : null; // one that got worse, as base has it
        const v = old ? { ...r, severity: old.severity, description: old.description, base_pos_mm: old.pos_mm } : r;
        out.push({
          state, check: name, severity: str(v.severity), type: str(v.type), text: str(v.description), items: arr(v.items).filter((x) => typeof x === 'string'),
          was: old ? '' : str(v.was), why: whyOf(v), inBase: !!obj(r.base), away: state === 'existing' && !onBase ? apart(v.pos_mm, v.base_pos_mm) : 0,
          fonts: arr(v.font_dependent).filter((x) => typeof x === 'string'), nets: [], where: (kind === 'drc' ? drcWhere : ercWhere)(project, v, state, version, onBase),
        });
      }
    };
    add('new', c.new); add('unknown', c.unsorted); add('existing', c.existing); add('fixed', c.fixed);
    const total = c.compared === false ? c.head_count : num(c.head_count) ? c.head_count - arr(c.new).length : 0;
    const left = total - arr(c.compared === false ? c.unsorted : c.existing).length;
    if (left > 0) unlisted[name] = { state: c.compared === false ? 'unknown' : 'existing', n: left };
  }
  const g = obj(checks.grid);
  if (g) {
    checked.push('grid');
    if (g.compared === false) noBase.push('Grid');
    for (const f of arr(g.items).filter(obj)) {
      const who = str(f.ref) || str(f.text);
      const file = str(f.file) ? `${f.file}${Number.isInteger(f.line) ? `:${f.line}` : ''}` : '';
      out.push({
        state: gridState(g, f), check: 'Grid', severity: 'warning', type: '', text: `${str(f.kind).replace(/_/g, ' ')} ${who}: ${str(f.detail)}`.trim(),
        items: arr(f.related).filter(obj).map((r) => `${str(r.kind).replace(/_/g, ' ')}${str(r.text) ? ` ${r.text}` : ''}${Number.isInteger(r.line) ? ` (line ${r.line})` : ''}`),
        was: '', fonts: [], nets: [], where: { href: sheetSpotHash(project.slug, f.sheet, f.bbox_mm, f.pos_mm, verFor('new', version)), label: 'Show in schematic', text: file },
      });
    }
  }
  const z = obj(checks.impedance);
  if (z) {
    if (arr(z.rows).length) checked.push('impedance');
    for (const r of arr(z.rows).filter(obj)) {
      const state = impedanceState(r);
      if (!state) continue;
      const some = state === 'noresult' && typeof obj(r.head)?.within === 'boolean'; // only some of its tracks have no result
      const none = state === 'noresult' || typeof obj(r.head)?.within !== 'boolean';
      const d = obj(state === 'fixed' || onBase || !obj(r.head) ? r.base : r.head) || {};
      const t = obj(r.target) || {};
      const out1 = (x) => (num(x.length_out_mm) && x.length_out_mm ? `, ${fx(x.length_out_mm)} mm out of tolerance` : '');
      const b = obj(r.base) || {};
      const why = str(obj(r.head)?.error) || (some && str(arr(r.head.segments).find((s) => str(obj(s)?.error))?.error)) || (obj(r.head) ? 'no controlled length' : 'the class has no target or tracks in head');
      const part = !none && num(d.length_out_mm) && num(d.length_mm) && d.length_out_mm < d.length_mm ? [`${fx(d.length_out_mm)} of ${fx(d.length_mm)} mm out of tolerance`] : [];
      out.push({
        state, check: 'Impedance', severity: state === 'new' ? 'error' : 'warning', type: str(r.class),
        text: none && state !== 'fixed' && !onBase ? `on ${str(r.layer)}: no result in head${some ? ' for a part of it' : ''} (${why})` : `on ${str(r.layer)}: ${fx(d.Z)} Ω, target ${fx(t.target, 0)} Ω ±${fx(t.tolerance_pct, 0)} %`,
        inBase: state === 'new' && impedanceWorse(r),
        was: onBase ? '' : (state === 'new' && impedanceWorse(r)) || (state === 'noresult' && num(b.Z)) ? `${fx(b.Z)} Ω${out1(b)}` : '',
        why: whyOf(r), items: part, fonts: [], nets: (arr(d.nets_out).length ? arr(d.nets_out).map((o) => obj(o)?.net) : arr(d.nets)).filter((x) => typeof x === 'string'), layer: str(r.layer), where: null,
      });
    }
  }
  // what got worse was in base too: there it is not a new one
  const inBase = (f) => ['existing', 'fixed'].includes(f.state) || !!f.inBase;
  const keep = { both: () => true, base: inBase, head: (f) => f.state !== 'fixed' }[version];
  return { list: out.filter(keep).map((f) => (onBase && f.state === 'new' ? { ...f, state: 'existing' } : f)), checked, missing, noBase, unlisted };
}

/** How many findings a reviewer has to look at: the new and worse ones, those nobody can say it of, and checks without a result in head. */
export function openCount(project) {
  const { list: all, unlisted } = findingsOf(project);
  return all.filter((f) => ['new', 'unknown', 'noresult'].includes(f.state)).length + Object.values(unlisted).reduce((n, u) => n + (u.state === 'unknown' ? u.n : 0), 0);
}

/** "2 DRC, 1 ERC" */
function perCheck(rows, extra = {}) {
  const n = new Map();
  for (const f of rows) n.set(f.check, (n.get(f.check) || 0) + 1);
  for (const [k, v] of Object.entries(extra)) n.set(k, (n.get(k) || 0) + v);
  return [...n].map(([k, v]) => `${v} ${k}`).join(', ');
}

const SEV_ORDER = { error: 0, warning: 1, info: 2, exclusion: 3 };
// what KiCad says of nearly every part where a library is not installed: after the findings about the design
const LIBRARY = /^(lib_|footprint_link_issues$)/;
const rank = (f) => (SEV_ORDER[f.severity] ?? 9) * 2 + (LIBRARY.test(f.type) ? 1 : 0);
const NETS = 4; // net links of an impedance finding
const ROWS = 200; // rows of one table; the filter finds the rest

/** "font-dependent" badge for a finding whose items are text in a font kicad-cli didn't have. */
const fontBadge = (f) => (f.fonts.length ? [' ', badge('sev', 'font-dependent', `text in ${f.fonts.join(', ')}, which was not available: KiCad substituted another font`)] : null);

export function createChecksView(project, container, ctx) {
  const version = versionOf(project);
  const all = findingsOf(project, version);
  const quiet = { ...ctx, route: { ...ctx.route, params: {} }, setRoute: () => {} }; // these tables' filters are not in the URL
  const tables = [];

  // a net, selected and shown on the layer it is out of tolerance on
  const netLink = (f, net, text = plainName(net)) => el('a', {
    href: formatHash({ slug: project.slug, tab: 'layout', item: arr(obj(project.pcb)?.layers).some((l) => obj(l)?.id === f.layer) ? f.layer : null, params: { net, ver: verFor(f.state, version) } }),
    title: `Show net ${plainName(net)} in layout`, onclick: () => select({ kind: 'net', id: net }),
  }, text);
  const where = (f) => {
    if (f.nets.length) {
      const more = f.nets.length > NETS ? ` and ${f.nets.length - NETS} more` : '';
      return [netLink(f, f.nets[0], 'Show in layout'), el('div', { class: 'small muted nets' }, f.nets.length > 1 ? ['nets ', f.nets.slice(0, NETS).flatMap((n, i) => [i ? ', ' : null, netLink(f, n)]), more] : `net ${plainName(f.nets[0])}`)];
    }
    if (!f.where) return '';
    return [f.where.href ? el('a', { href: f.where.href }, f.where.label) : null, el('div', { class: 'small muted path' }, f.where.text)];
  };
  function table(box, rows, state = false) {
    const by = (f) => f.severity || 'unknown';
    tables.push(filteredTable(box, {
      rows: rows.map((f) => ({ ...f, status: by(f) })).sort((a, b) => rank(a) - rank(b)), ctx: quiet, emptyText: 'No findings.', limit: ROWS, tools: rows.length > 12,
      statuses: ['error', 'warning', 'info', 'exclusion'],
      hay: (f) => `${f.check} ${f.severity} ${f.type} ${f.text} ${f.items.join(' ')} ${f.nets.map(plainName).join(' ')} ${f.where?.text || ''}${f.fonts.length ? ' font-dependent' : ''}${f.was ? ` was ${f.was}` : ''}`,
      columns: [
        { title: 'Check', get: (f) => f.check, sort: (f) => f.check },
        ...(state ? [{ title: 'State', get: (f) => badge('status', f.state), sort: (f) => f.state }] : []),
        { title: 'Severity', get: (f) => badge('sev', f.severity), sort: (f) => SEV_ORDER[f.severity] ?? 9 },
        { title: 'Finding', get: (f) => [f.check === 'Impedance' ? [el('code', {}, f.type), ' ', f.text] : [f.text, f.type ? [' ', el('code', { class: 'muted small' }, f.type)] : null], fontBadge(f), f.was ? el('div', { class: 'was' }, f.state === 'noresult' ? `In base: ${f.was}` : `${WHY[f.why]}: ${f.was}`) : null, f.away > AWAY ? el('div', { class: 'muted small' }, `Elsewhere in base, ${fx(f.away)} mm from here`) : null,
          f.items.length ? el('ul', { class: 'items' }, f.items.map((i) => el('li', {}, i))) : null], sort: (f) => `${f.type} ${f.text}` },
        { title: 'Where', get: where, sort: (f) => f.where?.text || f.layer || '' },
      ],
    }));
  }
  const unlisted = (state) => Object.fromEntries(Object.entries(all.unlisted).filter(([, u]) => u.state === state).map(([k, u]) => [k, u.n]));
  const sum = (o) => Object.values(o).reduce((a, b) => a + b, 0);
  function fold(state, one, more, open) {
    const rows = all.list.filter((f) => f.state === state);
    const extra = unlisted(state);
    const n = rows.length + sum(extra);
    if (!n) return;
    const d = el('details', { class: `card findings findings-${state}`, open: open || null }, el('summary', {}, el('strong', {}, many(n, one, more)), ' ', el('span', { class: 'muted' }, perCheck(rows, extra))));
    if (rows.length) table(d, rows);
    if (sum(extra)) d.append(el('p', { class: 'muted small' }, `${perCheck([], extra)} not listed in this review.`));
    container.append(d);
  }

  const noResult = all.missing.length ? el('p', { class: 'warn-text' }, `${list(all.missing)} ${all.missing.length === 1 ? 'has' : 'have'} no result in this review.`) : null;
  const head = el('section', { class: 'card findings findings-new' });
  container.append(head);
  if (version !== 'both') {
    // one version: everything it has
    const extra = unlisted('existing'); const unknown = version === 'head' ? unlisted('unknown') : {};
    const n = all.list.length + sum(extra) + sum(unknown);
    head.append(el('h3', {}, n ? `${many(n, 'finding')} in ${version}` : `No findings in ${version}`, ' ', el('span', { class: 'muted' }, perCheck(all.list, { ...extra, ...unknown }))));
    if (noResult) head.append(noResult);
    if (version === 'base' && all.noBase.length) head.append(el('p', { class: 'warn-text' }, `Base has no ${list(all.noBase)} result.`));
    if (all.list.length) table(head, all.list, true);
    if (sum(extra) + sum(unknown)) head.append(el('p', { class: 'muted small' }, `${perCheck([], { ...extra, ...unknown })} not listed in this review.`));
  } else {
    const fresh = all.list.filter((f) => f.state === 'new');
    const sure = all.checked.filter((c) => !all.noBase.some((b) => b.toLowerCase() === c.toLowerCase()));
    const lost = all.list.filter((f) => f.state === 'noresult').length;
    const worse = fresh.some((f) => f.was && f.why === 'worse') ? 'new or worse' : 'new';
    if (fresh.length) head.append(el('h3', { class: 'bad' }, many(fresh.length, `${worse} finding`), ' ', el('span', { class: 'muted' }, perCheck(fresh))));
    else if (sure.length) head.append(el('h3', { class: lost ? null : 'good' }, `${lost ? '' : '✓ '}No new findings `, el('span', { class: 'muted' }, `${list(sure)} checked`)));
    else head.append(el('h3', {}, all.checked.length ? 'Which findings are new is not known' : 'No check results'));
    if (noResult) head.append(noResult);
    if (all.noBase.length) head.append(el('p', { class: 'warn-text' }, `Base has no ${list(all.noBase)} result to compare with.`));
    if (fresh.length) table(head, fresh);
    fold('noresult', 'check without a result in head', 'checks without a result in head', true);
    fold('unknown', 'finding that may be new or old', 'findings that may be new or old', true);
    fold('existing', 'existing finding', 'existing findings', !fresh.length && all.list.filter((f) => f.state === 'existing').length <= 12);
    fold('fixed', 'fixed finding', 'fixed findings', false);
  }
  const z = obj(obj(project.checks)?.impedance);
  if (z && arr(z.rows).length) {
    const rows = arr(z.rows).filter(obj);
    const moved = rows.some((r) => arr(r.flags).some((f) => ['stackup_shift', 'width_change', 'target_change'].includes(f)));
    container.append(el('details', { class: 'card findings findings-impedance', open: (version === 'both' && moved) || null },
      el('summary', {}, el('strong', {}, 'Impedance table'), ' ', el('span', { class: 'muted' }, `${many(rows.length, 'row')}${version === 'both' && moved ? ', impedance changed' : ''}`)),
      impedanceCard(version === 'both' ? z : impedanceOf(z, version))));
  }
  return { destroy() {} };
}
