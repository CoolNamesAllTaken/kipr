// kipr project review viewer: app shell. Loads project-review.json (docs/CONTRACT-project.md) from the
// same directory; project list -> per-project tabs, deep-linkable through the URL hash (route.js).
import { el, svgEl, clear, append, fetchJson, commitUrl, blobUrl, shortSha, badge, arr, obj, SLUG_RE } from './util.js';
import { parseHash, formatHash, TABS } from './route.js';
import { initTheme, toggleTheme, themeButton } from './theme.js';
import { createSchematicView } from './schematic.js';
import { createLayoutView } from './layout.js';
import { createPcba3dView } from './pcba3d.js';
import { createChanges, countIn, changesOf, sequence } from './changelist.js';
import { createReviewed, reviewKey } from './reviewed.js';
import { isShared, placeText, pullUrl, routeIn } from './place.js';
import { boxesFromParams, boxesParam, onBoxes } from './boxes.js';
import { smartFromParams, smartParam, onSmart, sheetsChanged, smartOn } from './smart.js';
import { mergeParams, rememberRoute, routeFor } from './viewstate.js';
import { onlyVersion, versionOf, cycleVersion, versionFromParams, versionParam, onVersion } from './version.js';
import { selection, select, selectionKey, askMove, takeMove, selectionFromParams, selectionParams, onSelection } from './selection.js';
import { maskFromParams, maskParam, onMask } from './mask.js';
import { xrayFromParams, xrayParam, onXray } from './xray.js';
import { createVersionBar, createFinder, createSelectionBar } from './finder.js';
import { createBomView, createNetlistView } from './tables.js';
import { createChecksView, openCount } from './findings.js';

const $ = (sel) => document.querySelector(sel);
const STATUS_ORDER = { modified: 0, added: 1, removed: 2 };
const VIEWS = { schematic: createSchematicView, layout: createLayoutView, pcba3d: createPcba3dView, bom: createBomView, netlist: createNetlistView, checks: createChecksView };

// tabRoutes: the last route of each project tab ("slug|tab" -> {item, params}), so tab, project and
// sidebar links come back to the layer / sheet, compare mode and zoom that were on show (viewstate.js)
// movedTo: the change, part or net each tab last brought into view, so a tab opened later goes to a newer one
// address: the hash that is on show; location.hash is ahead of it while another one is being opened
// shell: what stays while the tabs of a project change: header, change list, selection bar, and its 3D view once loaded
const state = { review: null, projects: [], filter: '', route: parseHash(''), project: null, view: null, viewKey: null, tabRoutes: new Map(), movedTo: new Map(), selectedIn: null, shell: null, reviewed: null, arrive: null, address: null };

/** Link to a project tab: back to how it was left, else its default. */
function tabHash(slug, tab) {
  return formatHash(tab ? routeFor(state.tabRoutes, slug, tab) : { slug });
}

/** Projects from the review: valid slug, unique, sorted by status then name. */
export function projectsOf(review) {
  const seen = new Set();
  return arr(review?.projects).filter((p) => {
    if (!obj(p) || typeof p.slug !== 'string' || !SLUG_RE.test(p.slug) || seen.has(p.slug)) return false;
    seen.add(p.slug);
    return true;
  }).sort((a, b) => (STATUS_ORDER[a.status] ?? 9) - (STATUS_ORDER[b.status] ?? 9) || String(a.name || a.slug).localeCompare(String(b.name || b.slug)));
}

async function boot() {
  initTheme();
  onBoxes(() => { if (state.route.slug) setRoute({ params: { ...state.route.params } }); }); // keep boxes=0 in the URL
  onSmart(() => { if (state.route.slug) setRoute({ params: { ...state.route.params } }); refreshCounts(); });
  onMask(() => writeShared());
  onXray(() => writeShared());
  onSelection(() => { writeShared(); noteMoved(); });
  onVersion(() => { writeShared(); showVersion(); });
  try {
    state.review = await fetchJson('project-review.json');
  } catch (e) {
    const msg = location.protocol === 'file:'
      ? ['Browsers block loading data from file:// pages and this copy has no ', el('code', {}, 'data.js'), '. Run ', el('code', {}, 'python3 serve.py'), ' in this folder and open the address it prints.']
      : [`Could not load project-review.json (${e.message}).`];
    clear($('#main')).append(el('div', { class: 'fatal' }, el('h2', {}, 'No project review data'), el('p', {}, ...msg)));
    renderHeader();
    return;
  }
  state.projects = projectsOf(state.review);
  state.reviewed = createReviewed(reviewKey(state.review));
  state.reviewed.on(() => renderList());
  window.addEventListener('hashchange', route);
  document.addEventListener('keydown', onKey);
  document.addEventListener('paste', (e) => {
    const h = routeIn(e.clipboardData?.getData('text'), (slug) => state.projects.some((p) => p.slug === slug));
    if (!h) return;
    e.preventDefault();
    state.shell?.finder.close();
    document.activeElement?.blur?.();
    if (h === location.hash) route(); else location.hash = h;
  });
  route();
}

// --- header -------------------------------------------------------------------------------------------

/** "1a2b3c4 → 5d6e7f8", each a link to its commit; a branch is named, a full commit id is not written out again. */
function revisions(r) {
  const side = (s) => {
    const o = obj(s);
    if (!o) return el('span', { class: 'muted' }, '—');
    const url = commitUrl(r.repo, o.sha);
    const label = el('code', {}, typeof o.short === 'string' ? o.short : shortSha(o.sha));
    const ref = typeof o.ref === 'string' && !/^[0-9a-f]{7,64}$/i.test(o.ref) ? o.ref : '';
    return el('span', { title: [ref, typeof o.sha === 'string' ? o.sha : ''].filter(Boolean).join(' ') }, url ? el('a', { href: url }, label) : label);
  };
  return el('span', { class: 'hdr-item revisions' }, side(r.base), ' → ', side(r.head));
}

/** The one line above everything; `middle` and `tools`: the open project's tabs and controls. */
function renderHeader(p = null, { middle = [], tools = [] } = {}) {
  const r = obj(state.review) || {};
  const pr = pullUrl(r);
  const repo = typeof obj(r.repo)?.url === 'string' ? r.repo.url : null;
  const src = p ? blobUrl(r.repo, obj(p.status === 'removed' ? r.base : r.head)?.sha, typeof p.path === 'string' ? p.path : '') : null;
  const name = p ? String(p.name || p.slug) : '';
  append(clear($('#header')), [
    !p || state.projects.length > 1 ? el('a', { class: 'title', href: '#/', title: p ? 'All projects of this review' : null }, p ? '‹ Projects' : 'Project review') : null,
    p ? el('h1', { title: [String(p.path || name), kindIcon(p) ? kindTitle(p) : ''].filter(Boolean).join('\n') }, kindIcon(p), src ? el('a', { href: src }, name) : name) : null,
    p && p.status !== 'modified' ? badge('status', p.status) : null,
    !p && repo ? el('span', { class: 'hdr-item' }, el('a', { href: repo }, repo.replace(/^https?:\/\/(www\.)?/, ''))) : null,
    pr ? el('a', { class: 'hdr-item pr', href: pr, title: ['Pull request', ...[r.base, r.head].map((s) => obj(s)?.short).filter((s) => typeof s === 'string')].join(' · ') }, `#${r.pr}`) : null,
    state.review ? revisions(r) : null,
    ...middle,
    el('span', { class: 'spacer' }),
    ...tools,
    el('button', { class: 'btn small keys', title: 'Keyboard shortcuts (?)', 'aria-label': 'Keyboard shortcuts', onclick: () => toggleHelp() }, '?'),
    themeButton(),
  ]);
}

// --- sidebar ------------------------------------------------------------------------------------------

/** The projects, when there are several, and under them the open project's changes. */
function renderSidebar(changes = null) {
  const side = clear($('#sidebar'));
  const many = state.projects.length > 1 || !changes;
  side.hidden = !changes && state.projects.length < 2;
  if (many) {
    const input = el('input', { type: 'search', placeholder: 'Filter projects…', 'aria-label': 'Filter projects', value: state.filter });
    input.addEventListener('input', () => { state.filter = input.value; renderList(); });
    side.append(el('div', { class: `projects${changes ? '' : ' alone'}` }, el('div', { class: 'filter' }, input), el('nav', { id: 'project-list', 'aria-label': 'Projects' })));
  }
  if (changes) side.append(changes.el);
  renderList();
}

function matches(p, q) {
  if (!q) return true;
  const hay = `${p.name} ${p.slug} ${p.path} ${p.status} ${p.kind || ''}`.toLowerCase();
  return q.toLowerCase().split(/\s+/).every((t) => hay.includes(t));
}

/** Short summary chips for a project: [label, value, title] with value > 0 only. */
export function summaryChips(summary) {
  const s = obj(summary) || {};
  const c = obj(s.components) || {};
  const n = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : 0);
  const chips = [
    ['sch', sheetsChanged(s), smartOn() && n(s.sheets_moved) ? `schematic sheets changed (+${n(s.sheets_moved)} with moved items only)` : 'schematic sheets changed'],
    ['pcb', n(s.layers_changed), 'PCB layers changed'],
    ['+', n(c.added), 'components added'],
    ['−', n(c.removed), 'components removed'],
    ['mv', n(c.moved), 'components moved'],
    ['chg', n(c.changed), 'components changed'],
    ['minor', n(c.minor), 'minor component changes (3D model format or footprint library name only)'],
    ['nets', n(s.nets_changed), 'nets changed'],
    ['ERC', n(obj(s.erc)?.new), 'new ERC violations'],
    ['DRC', n(obj(s.drc)?.new), 'new DRC violations'],
    ['grid', n(obj(s.grid)?.count), 'schematic items off the connection grid (warnings)'],
    ['panel', panelCount(s.panel), panelText(s.panel)],
    ['Z', n(obj(s.impedance)?.violations), `of ${n(obj(s.impedance)?.rows)} controlled-impedance class × layer out of tolerance (${obj(s.impedance)?.solver === 'field' ? 'field solver' : 'closed-form estimate'}${n(obj(s.impedance)?.new_violations) ? `, ${n(obj(s.impedance)?.new_violations)} new` : ''})`],
  ];
  return chips.filter(([, v]) => v > 0);
}

const PANEL_WORDS = { fiducial: ['fiducial', 'fiducials'], tooling: ['tooling hole', 'tooling holes'], mousebites: ['mousebite group', 'mousebite groups'], tabs: ['tab/cut change', 'tab/cut changes'], frame: ['frame change', 'frame changes'] };

function panelCount(ps) {
  return Object.values(obj(ps) || {}).reduce((a, v) => a + (typeof v === 'number' && Number.isFinite(v) ? v : 0), 0);
}

/** "changed: 2 fiducials, 1 mousebite group" (summary.panel). */
function panelText(ps) {
  const parts = Object.entries(obj(ps) || {}).filter(([k, v]) => PANEL_WORDS[k] && typeof v === 'number' && v > 0)
    .map(([k, v]) => `${v} ${PANEL_WORDS[k][v === 1 ? 0 : 1]}`);
  return `panel changes: ${parts.join(', ')}`;
}

/** Small icon for a project that is a panel (2×2 boards) or a board without a schematic, else null. */
export function kindIcon(p) {
  const kind = obj(p)?.kind;
  if (kind !== 'panel' && kind !== 'board') return null;
  const shapes = kind === 'panel'
    ? [svgEl('rect', { x: 1, y: 1, width: 14, height: 14, rx: 1.5 }), ...[[3, 3], [9, 3], [3, 9], [9, 9]].map(([x, y]) => svgEl('rect', { x, y, width: 4, height: 4, rx: 0.5 }))]
    : [svgEl('rect', { x: 1, y: 3, width: 14, height: 10, rx: 1.5 }), svgEl('circle', { cx: 4, cy: 6, r: 1 })];
  return el('span', { class: `kind-icon kind-${kind}`, title: kindTitle(p), role: 'img', 'aria-label': kind },
    svgEl('svg', { viewBox: '0 0 16 16', 'aria-hidden': 'true' }, shapes));
}

/** Tooltip of the kind icon: "Panel: 4 × pic_programmer · KiKit markers, repeated references". */
export function kindTitle(p) {
  if (p.kind === 'board') return 'Board without a schematic';
  const pn = obj(p.panel) || {};
  const src = arr(pn.sources).filter(obj).map((s) => `${s.copies || '?'} × ${String(s.path || '').split('/').pop().replace(/\.kicad_pcb$/, '')}`);
  const why = { kikit: 'KiKit markers', copies: 'repeated references', name: '"panel" in its name' };
  const sig = arr(pn.signals).map((s) => why[s]).filter(Boolean);
  return ['Panel', src.length ? `: ${src.join(', ')}` : pn.copies ? `: ${pn.copies} copies` : '', sig.length ? ` · ${sig.join(', ')}` : ''].join('');
}

/** Panels and lone boards have no schematic: no Schematic, BOM or Netlist tab. */
export function tabsOf(p) {
  const noSch = p?.kind === 'panel' || p?.kind === 'board';
  return TABS.filter(([t]) => !noSch || !['schematic', 'bom', 'netlist'].includes(t))
    .map(([t, label]) => [t, noSch && t === 'checks' ? 'DRC' : label]);
}

function chipEls(summary) {
  return summaryChips(summary).map(([k, v, t]) => el('span', { class: `chip${k === 'ERC' || k === 'DRC' || (k === 'Z' && obj(obj(summary)?.impedance)?.new_violations) ? ' bad' : k === 'grid' || k === 'Z' ? ' warn' : ''}`, title: `${v} ${t}` }, `${k} ${v}`));
}

function renderList() {
  const list = $('#project-list');
  if (!list) return;
  clear(list);
  const shown = state.projects.filter((p) => matches(p, state.filter));
  if (!shown.length) list.append(el('p', { class: 'muted pad' }, state.projects.length ? 'No projects match.' : 'No changed projects in this review.'));
  const ul = el('ul');
  for (const p of shown) {
    const active = state.project?.slug === p.slug;
    ul.append(el('li', {}, el('a', {
      href: tabHash(p.slug, state.route.tab), class: `item-link${active ? ' active' : ''}`, 'aria-current': active ? 'page' : null,
    },
    el('span', { class: 'item-name', title: String(p.path || p.name || p.slug) }, kindIcon(p), String(p.name || p.slug)),
    el('span', { class: 'item-meta' }, badge('status', p.status), progress(p), chipEls(p.summary).filter((c) => c.classList.contains('bad'))))));
  }
  list.append(ul);
}

/** "3 of 12 reviewed" of a project in the list. */
function progress(p) {
  const all = sequence(changesOf(p));
  const n = all.filter((e) => state.reviewed?.has(`${p.slug}:${e.id}`)).length;
  return el('span', { class: 'muted' }, !all.length ? 'no changes' : n === all.length ? `${n} change${n === 1 ? '' : 's'}, all reviewed` : n ? `${n} of ${all.length} reviewed` : `${all.length} change${all.length === 1 ? '' : 's'}`);
}

// --- routing ------------------------------------------------------------------------------------------

/**
 * Update the hash for the current project/tab without re-rendering (views call this). partial.params are
 * merged into the current ones (null removes a key), so a view only names what it changed. replace=false
 * adds a history entry (a new layer or sheet), so back / forward step through them.
 */
function writeShared() { if (state.route.slug && state.project) setRoute({ params: {} }); }

/** What every view's URL carries besides its own state: hidden change boxes, the raw schematic diff, the version, the selection, the soldermask. */
const sharedParams = () => ({ boxes: boxesParam(), smart: smartParam(), ver: onlyVersion(state.project) ? null : versionParam(), mask: maskParam(), xray: selection()?.kind === 'net' ? xrayParam() : null, ...selectionParams(), ...(state.shell?.changes.params() || { change: null }) });

/** The tab on show has gone to what is picked now. */
function noteMoved() { if (state.viewKey) state.movedTo.set(state.viewKey, pickedKey()); }
const pickedKey = () => selectionKey() || (state.shell?.changes.entry ? `change:${state.shell.changes.entry.id}` : '');

function setRoute(partial, replace = true) {
  const cur = state.route;
  const next = {
    slug: cur.slug, tab: cur.tab,
    item: 'item' in partial ? partial.item : cur.item,
    params: mergeParams(partial.params ? mergeParams(cur.params, partial.params) : cur.params, sharedParams()),
  };
  state.route = next;
  rememberRoute(state.tabRoutes, next);
  const tab = document.querySelector('.tabs .tab[aria-selected="true"]');
  if (tab) tab.href = formatHash(next);
  // another address was opened and route() has not seen it yet: a view that is about to go must not write over it
  if (location.hash !== state.address) return;
  const h = formatHash(next);
  if (h === location.hash) return;
  if (replace) history.replaceState(null, '', h); else history.pushState(null, '', h);
  state.address = location.hash;
}

/** The view that shows the first change, else the first there is. */
function defaultTab(p) {
  const t = state.shell?.changes.firstTab();
  if (t) return t;
  if (p.schematic) return 'schematic';
  if (p.pcb) return 'layout';
  return 'bom';
}

// a route with one of these says what to show; else a view opens on the first change
const PLACED = ['z', 'at', 'part', 'net', 'change', 'cam', 'view', 'side', 'on', 'q', 'st'];

function route() {
  const r = parseHash(location.hash);
  if (!r.slug && state.projects.length === 1) { // nothing to choose from
    r.slug = state.projects[0].slug;
    history.replaceState(null, '', formatHash(r));
  }
  state.address = location.hash;
  const p = r.slug ? state.projects.find((x) => x.slug === r.slug) : null;
  if (state.shell && state.shell.project !== p) closeProject();
  if (p && !state.shell) openProject(p);
  const changes = state.shell?.changes;
  const arrive = state.arrive?.slug === p?.slug ? state.arrive : null;
  state.arrive = null;
  const all = arrive ? sequence(changes.data) : []; // n or p came from another project: where it goes on
  const going = arrive?.undone ? all.find((x) => !state.reviewed.has(`${p.slug}:${x.id}`)) : all.at(arrive?.end ?? 0);
  if (p && (!r.tab || !tabsOf(p).some(([t]) => t === r.tab))) r.tab = (going && changes.tabOf(going)) || defaultTab(p);
  // The item (layer, sheet) is not part of the key: back / forward or a link to another layer or sheet of
  // the view on show goes to its onParams(params, item), which keeps the compare mode, zoom etc.
  const key = p ? `${p.slug}|${r.tab}` : null;
  const same = p && key === state.viewKey && state.view;
  const first = !state.viewKey; // the page just opened, or it came from the overview
  const fresh = p && !state.tabRoutes.has(key) && !r.item && !PLACED.some((k) => r.params[k]);
  if (!same) closeView();
  state.route = r;
  if (p) rememberRoute(state.tabRoutes, r);
  boxesFromParams(r.params);
  if (!onlyVersion(p)) versionFromParams(r.params); // a project with one version has nothing to choose
  maskFromParams(r.params);
  xrayFromParams(r.params);
  if (!selectionFromParams(r.params) && p && state.selectedIn && state.selectedIn !== p.slug) select(null); // another project's parts
  if (p) state.selectedIn = p.slug;
  const known = changes?.fromParams(r.params, !(first && (r.params.z || r.params.cam)));
  // a link to a spot is not about the change one had picked, nor is one to a change that is gone
  if ((r.params.at || r.params.change) && !known) changes?.clear();
  const smartWas = smartOn();
  smartFromParams(r.params);
  if (smartOn() !== smartWas) refreshCounts();
  const gone = r.params.change && !known ? 'This change is not in this review. A later push has altered it, or it is from another review.' : null;
  if (same) {
    state.shell.notice(gone);
    state.view.onParams?.(r.params, r.item);
    return;
  }
  state.viewKey = key;
  state.project = p;
  if (going) changes.pick(going, { place: 0, go: false });
  // nothing asked for: the first change, on the sheet or the side of the board where it is
  else if (fresh && !selection()) changes.open(r.tab);
  // a tab opened with a change or selection it has not shown yet goes to it, unless the link says what to show
  if (p && pickedKey()) {
    if (r.params.at) takeMove(); // a link to a spot goes there, not to the selection (at= is never remembered); a table's tab leaves the request untaken
    else if (state.movedTo.get(key) !== pickedKey() && !(first && (r.params.z || r.params.cam))) { if (selection()) askMove(); else if (changes.asked || fresh) changes.askBring(); }
    state.movedTo.set(key, pickedKey());
  }
  renderList();
  document.querySelector('.item-link.active')?.scrollIntoView({ block: 'nearest' });
  if (p) { showTab(p, r); state.shell.notice(gone); } else renderOverview(r.slug);
  // hidden boxes (remembered from an earlier visit), the version and the selection go into the URL too, so a copied link keeps them
  if (p && Object.entries(sharedParams()).some(([k, v]) => (r.params[k] || null) !== v)) setRoute({ params: {} });
}

/** Leave the view on show; a loaded 3D view is kept for when one comes back to it. */
function closeView() {
  const { view, shell } = state;
  state.view = null;
  if (view?.park && shell && state.route.tab === 'pcba3d') {
    view.park();
    // out of sight, but as large as it was: so it is not drawn again when one comes back
    shell.box.style.setProperty('--parked-w', `${shell.box.getBoundingClientRect().width}px`);
    shell.box.classList.add('parked');
    document.body.append(shell.box);
    shell.kept = { view, box: shell.box };
  } else view?.destroy?.();
}

/** Another version was picked: a view with a stage changes in place, a table is made again. */
function showVersion() {
  const p = state.project;
  if (!p || !state.view) return;
  if (state.view.setVersion) { state.view.setVersion(versionOf(p)); return; }
  state.view.destroy?.();
  state.view = VIEWS[state.route.tab](p, clear(state.shell.box), viewContext());
}

// --- overview -----------------------------------------------------------------------------------------

function renderOverview(unknownSlug) {
  renderHeader();
  renderSidebar();
  const main = clear($('#main'));
  document.title = 'Project review · kipr';
  if (unknownSlug) main.append(el('div', { class: 'notice' }, `No project "${unknownSlug}" in this review; showing the overview.`));
  main.append(el('h1', {}, 'Projects'));
  append(main, runNotices());
  if (!state.projects.length) { main.append(el('p', { class: 'muted' }, 'No KiCad projects changed between these commits.')); return; }
  const cols = ['Project', 'Status', 'Sheets', 'Layers', 'Comp. +', 'Comp. −', 'Moved', 'Changed', 'Nets', 'ERC new', 'DRC new', 'Off grid', 'Z out', 'Problems'];
  const n = (v) => (typeof v === 'number' ? String(v) : '');
  const rows = state.projects.map((p) => {
    const s = obj(p.summary) || {};
    const c = obj(s.components) || {};
    const errs = arr(p.errors).length;
    return el('tr', {},
      el('td', {}, kindIcon(p), el('a', { href: formatHash({ slug: p.slug }) }, String(p.name || p.slug)), el('div', { class: 'small muted path' }, String(p.path || ''))),
      el('td', {}, badge('status', p.status)),
      [sheetsChanged(s), s.layers_changed, c.added, c.removed, c.moved, c.changed, s.nets_changed, obj(s.erc)?.new, obj(s.drc)?.new, obj(s.grid)?.count].map((v) => el('td', { class: 'num' }, n(v))),
      el('td', { class: 'num', title: `controlled-impedance class × layer out of tolerance / checked (${obj(s.impedance)?.solver === 'field' ? 'field solver' : 'closed-form estimate'})` }, obj(s.impedance) ? `${n(s.impedance.violations)} / ${n(s.impedance.rows)}` : ''),
      el('td', { class: 'num' }, errs ? el('span', { class: 'warn-text', title: 'non-fatal export problems' }, String(errs)) : ''));
  });
  main.append(el('section', { class: 'card' }, el('div', { class: 'scroll-x' }, el('table', { class: 'grid overview' },
    el('thead', {}, el('tr', {}, cols.map((t) => el('th', { scope: 'col' }, t)))), el('tbody', {}, rows)))));
  main.append(el('p', { class: 'hint' }, 'Press ? for keyboard shortcuts.'));
}

/** What went wrong while the review was made, and the fonts it did without. */
function runNotices() {
  const errors = arr(state.review?.errors).filter((x) => typeof x === 'string');
  return [errors.length ? el('details', { class: 'notice' }, el('summary', {}, `${errors.length} problem${errors.length > 1 ? 's' : ''} while generating this review`),
    el('ul', {}, errors.map((e) => el('li', {}, e)))) : null, fontWarning(state.review)];
}

/** Notice for fonts.missing (faces kicad-cli substituted) of the review or of one project, or null. */
export function fontWarning(holder) {
  const faces = arr(obj(obj(holder)?.fonts)?.missing).filter((x) => typeof x === 'string' && x).slice(0, 20);
  if (!faces.length) return null;
  const one = faces.length === 1;
  return el('details', { class: 'notice font-warning' }, el('summary', {}, `Font${one ? '' : 's'} replaced: ${faces.join(', ')}`), el('p', {},
    `Font${one ? '' : 's'} ${faces.map((f) => `'${f}'`).join(', ')} ${one ? 'is' : 'are'} not available in CI; KiCad substituted ${one ? 'it' : 'them'}, `
    + 'so silkscreen text sizes and text-dependent DRC results (silk_edge_clearance, silk_overlap, text clearance…) may differ from '
    + "the designer's machine. DRC violations involving that text are marked font-dependent."));
}

// --- project page -------------------------------------------------------------------------------------

/** What stays while one goes from tab to tab: the header with the tabs, the change list, the line about the selection. */
function openProject(p) {
  const tabs = tabsOf(p);
  const tab = () => state.route.tab;
  const go = (t) => { location.hash = tabHash(p.slug, t); };
  const tabBar = el('div', { class: 'tabs', role: 'tablist' }, tabs.map(([t, label]) => el('a', {
    class: 'tab', role: 'tab', dataset: { tab: t }, title: `${label} (${TABS.findIndex(([x]) => x === t) + 1})`,
  }, label)));
  const version = createVersionBar(p);
  const finder = createFinder(p);
  const bar = createSelectionBar(p, { tabs: tabs.map(([t]) => t), tab, go });
  const changes = createChanges(p, { tab, go, further: (d, undone) => further(p, d, undone), reviewed: state.reviewed, changed: () => { if (changes.entry) state.shell.notice(null); writeShared(); noteMoved(); } });
  const note = el('div', { class: 'notice small', role: 'status' });
  note.hidden = true;
  const errors = arr(p.errors).filter((x) => typeof x === 'string');
  const head = el('div', { class: 'view-head' }, el('div', { class: 'notices' }, panelLine(p, obj(state.review) || {}), ...(state.projects.length === 1 ? runNotices() : []),
    errors.length ? el('details', { class: 'notice' }, el('summary', {}, `${errors.length} export problem${errors.length > 1 ? 's' : ''}`), el('ul', {}, errors.map((e) => el('li', {}, e)))) : null,
    obj(state.review)?.fonts && state.projects.length === 1 ? null : fontWarning(p)), note, bar.el);
  state.shell = {
    project: p, changes, finder, bar, tabBar, head, box: null, kept: null,
    notice(text) { note.hidden = !text; note.textContent = text || ''; },
    stop() { for (const x of [version, finder, bar, changes]) x.stop(); },
  };
  renderHeader(p, { middle: [tabBar], tools: [version.el, finder.el,
    el('button', { class: 'btn small copy-link', title: isShared(location) ? 'Copy the address of this view' : 'Copy the pull request and a code for this view. Paste the code into the review to open the view.', onclick: (e) => copyLink(e.currentTarget) }, 'Copy link')] });
  renderSidebar(changes);
  markCounts(p);
}

function closeProject() {
  closeView();
  const { shell } = state;
  state.shell = null;
  shell.stop();
  shell.kept?.view.destroy(); // its 3D view gives its memory back
  shell.kept?.box.remove();
}

/** The list has no change left in this direction: the next project's. Returns false when there is none. */
function further(p, d, undone = false) {
  const open = (x) => sequence(changesOf(x)).some((e) => !undone || !state.reviewed.has(`${x.slug}:${e.id}`));
  const list = state.projects;
  const i = list.indexOf(p);
  const next = Array.from({ length: list.length - 1 }, (_, k) => list[(i + d * (k + 1) + list.length * 2) % list.length]).find(open);
  if (!next) return false;
  state.arrive = { slug: next.slug, end: d > 0 ? 0 : -1, undone };
  location.hash = formatHash({ slug: next.slug });
  return true;
}

const viewContext = () => ({ route: state.route, setRoute, head: state.shell.head, setNote: state.shell.bar.setNote, changes: state.shell.changes });

function showTab(p, r) {
  const { shell } = state;
  const main = $('#main');
  main.scrollTop = 0;
  document.title = `${p.name || p.slug} · ${tabsOf(p).find(([t]) => t === r.tab)?.[1] || ''} · Project review`;
  for (const a of shell.tabBar.children) {
    const on = a.dataset.tab === r.tab;
    a.href = on ? formatHash(r) : tabHash(p.slug, a.dataset.tab);
    a.setAttribute('aria-selected', String(on));
  }
  shell.bar.setNote(null);
  const kept = r.tab === 'pcba3d' ? shell.kept : null;
  shell.box = kept?.box || el('div', { class: `view-box tab-${r.tab}` });
  shell.box.classList.remove('parked');
  main.replaceChildren(shell.head, shell.box);
  if (kept) { shell.kept = null; state.view = kept.view; kept.view.resume(viewContext()); } else state.view = VIEWS[r.tab](p, shell.box, viewContext());
}

/** "▦ 4 × pic_programmer · kikit.json · 8 fiducials, 4 tooling holes, 112 mousebites": what a panel holds. */
function panelLine(p, review) {
  if (p.kind !== 'panel') return null;
  const pn = obj(p.panel) || {};
  const sha = obj(p.status === 'removed' ? review.base : review.head)?.sha;
  const fileLink = (path, text) => {
    const u = blobUrl(review.repo, sha, path);
    return u ? el('a', { href: u, title: path }, text) : el('span', { title: path }, text);
  };
  const srcs = arr(pn.sources).filter((s) => obj(s) && typeof s.path === 'string').map((s) => {
    const dir = s.path.includes('/') ? s.path.slice(0, s.path.lastIndexOf('/')) : '';
    const stem = s.path.split('/').pop().replace(/\.kicad_pcb$/, '');
    const other = state.projects.find((x) => x.path === dir && x.name === stem);
    return el('span', {}, `${s.copies || '?'} × `, other ? el('a', { href: formatHash({ slug: other.slug }), title: `${s.path} (also in this review)` }, stem) : fileLink(s.path, stem));
  });
  const n = (v) => (typeof v === 'number' && v > 0 ? v : 0);
  const feats = [['fiducials', 'fiducial'], ['tooling', 'tooling hole'], ['mousebites', 'mousebite']]
    .filter(([k]) => n(pn[k])).map(([k, w]) => `${pn[k]} ${w}${pn[k] === 1 ? '' : 's'}`).join(', ');
  const parts = [srcs.length ? srcs : pn.copies ? `${pn.copies} copies` : 'panel',
    typeof pn.config === 'string' ? fileLink(pn.config, pn.config.split('/').pop()) : null, feats || null].filter(Boolean);
  return el('p', { class: 'panel-line muted', title: kindTitle(p) }, kindIcon(p), parts.flatMap((x, i) => (i ? [' · ', x] : [x])));
}

/** The number on a tab: the changes it shows, the nets, the findings to look at. */
export function tabCount(p, t) {
  if (t === 'netlist') { const n = obj(p.summary)?.nets_changed; return typeof n === 'number' && Number.isFinite(n) ? n : 0; }
  return t === 'checks' ? openCount(p) : countIn(p, t);
}

function markCounts(p) {
  for (const a of state.shell.tabBar.children) {
    a.querySelector('.tab-count')?.remove();
    const n = tabCount(p, a.dataset.tab);
    const what = a.dataset.tab === 'netlist' ? 'net' : a.dataset.tab === 'checks' ? 'finding' : 'change';
    if (n) a.append(el('span', { class: 'tab-count', title: `${n} ${what}${n === 1 ? '' : 's'}` }, String(n)));
  }
}

/** The smart / raw schematic choice changed: the counts that depend on it (project list, tabs, overview). */
function refreshCounts() {
  if (!state.review) return;
  renderList();
  if (state.shell) markCounts(state.shell.project); else if (!state.route.slug) renderOverview();
}

function copyLink(btn) {
  const { route: r, project: p } = state;
  const e = state.shell.changes.entry;
  const text = isShared(location) ? location.href
    : placeText(state.review, r, [String(p.name || p.slug), TABS.find(([t]) => t === r.tab)?.[1], e ? e.say.title : selection()?.id ?? r.item]);
  const done = () => { btn.textContent = 'Copied'; setTimeout(() => { btn.textContent = 'Copy link'; }, 1200); };
  if (navigator.clipboard) navigator.clipboard.writeText(text).then(done, () => prompt('Link', text));
  else prompt('Link', text);
}

// --- keyboard -----------------------------------------------------------------------------------------

const SHORTCUTS = [
  ['1 – 6', 'switch tab (Schematic, Layout, 3D, BOM, Netlist, ERC/DRC)'],
  ['j / k', 'next / previous project'],
  ['↑ / ↓', 'layer above / below in the layer list (layout; stops at the ends)'],
  ['[ / ]', 'previous / next layer (layout: that one layer, base vs head, in any compare mode) or sheet (schematic); the mode, slider and zoom stay'],
  ['n / p', 'next / previous change, through all projects'],
  ['e', 'mark the change as reviewed and go to the next one'],
  ['Ctrl V', 'go to the place of a copied link, or find the copied text'],
  ['click', 'board: select the trace, pad, via or part on top; on the same spot again: the next one below. In an X-ray traces come before planes'],
  ['c', 'compare base and head / show only base / show only head (every tab)'],
  ['m', 'cycle compare mode (side by side, diff, onion, swipe)'],
  ['v', 'layout: Real (the board as it is made) / Layers'],
  ['f', 'fit to view (double-click also works)'],
  ['r', 'measure tool (layout)'],
  ['b', 'show / hide the boxes around changes (schematic, layout; Markers in 3D)'],
  ['s', 'layout: top / bottom; schematic: smart diff (items that only moved, same connections, stay quiet) / raw diff'],
  ['x', 'X-ray: see through the layers (layout, Layers), or through the board to the selected net (3D)'],
  ['t', 'toggle dark / light theme'],
  ['/', 'find a part or net (schematic, layout, 3D); filter the table (BOM, netlist); filter projects (ERC/DRC, overview)'],
  ['Esc', 'clear the selected part or net and the highlight / close this help'],
  ['?', 'this help'],
];

/** "kipr 0.1.0 · KiCad 10.0.6": what made this review. */
function toolLine() {
  const tool = obj(obj(state.review)?.tool);
  const text = tool ? [tool.name && tool.version ? `${tool.name} ${tool.version}` : '', tool.kicad ? `KiCad ${tool.kicad}` : ''].filter(Boolean).join(' · ') : '';
  return text ? el('p', { class: 'muted small' }, `Made with ${text}`) : null;
}

function toggleHelp(force) {
  let dlg = $('#help');
  if (!dlg) {
    dlg = el('div', { id: 'help', class: 'help', role: 'dialog', 'aria-label': 'Keyboard shortcuts', hidden: true },
      el('div', { class: 'help-card' }, el('h2', {}, 'Keyboard shortcuts'),
        el('table', { class: 'kv' }, el('tbody', {}, SHORTCUTS.map(([k, d]) => el('tr', {}, el('th', { scope: 'row' }, el('kbd', {}, k)), el('td', {}, d))))),
        toolLine(),
        el('button', { class: 'btn', onclick: () => toggleHelp(false) }, 'Close')));
    dlg.addEventListener('click', (e) => { if (e.target === dlg) toggleHelp(false); });
    document.body.append(dlg);
  }
  dlg.hidden = force === undefined ? !dlg.hidden : !force;
}

function onKey(e) {
  // a ticked checkbox (a layer, Soldermask) keeps focus: the keys still work from there
  const field = e.target.closest?.('input, textarea, select');
  // pasted anywhere on the page: Safari tells a text field only. A code goes to its place, other text is looked for
  if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'v' && (!field || field.type === 'checkbox')) { if (state.shell) state.shell.finder.focus(); else $('#sidebar .filter input')?.focus(); return; }
  if ((field && field.type !== 'checkbox') || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === 'Escape' && $('#help') && !$('#help').hidden) { toggleHelp(false); return; }
  if (e.key === '?') { toggleHelp(); return; }
  if (e.key === 'Escape') { if (selection()) select(null); else state.shell?.changes.clear(); }
  if (state.view?.onKey?.(e)) { e.preventDefault(); return; }
  if (state.shell?.changes.onKey(e)) { e.preventDefault(); return; }
  if (e.key === 't') { toggleTheme(); return; }
  if (e.key === 'c' && state.project && !onlyVersion(state.project)) { cycleVersion(); return; }
  if (/^[1-6]$/.test(e.key) && state.project) {
    const t = TABS[+e.key - 1][0];
    if (tabsOf(state.project).some(([x]) => x === t)) location.hash = tabHash(state.project.slug, t);
    return;
  }
  if (e.key === 'j' || e.key === 'k') {
    const vis = state.projects.filter((p) => matches(p, state.filter));
    const idx = vis.findIndex((p) => p.slug === state.project?.slug);
    const next = vis[Math.min(Math.max(idx + (e.key === 'j' ? 1 : -1), 0), vis.length - 1)];
    if (next) location.hash = tabHash(next.slug, state.route.tab);
  } else if (e.key === '/') {
    e.preventDefault();
    // the drawings are where a part or net is looked for; from the ERC/DRC tab and the overview / goes to the projects
    if (state.project && state.route.tab !== 'checks') state.shell?.finder.focus(); else ($('#sidebar .filter input') || $('.find-input'))?.focus();
  }
}

if (typeof document !== 'undefined' && document.getElementById('main')) boot();
