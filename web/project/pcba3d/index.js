// 3D PCBA diff viewer: the module the project viewer mounts.
//
//   import { mountPcba3d } from './pcba3d/index.js';
//   const h = await mountPcba3d(el, project, baseUrl, { baseLabel, headLabel });
//   h.setMode('side' | 'overlay' | 'highlight'); h.focus('U3'); await h.ready; h.dispose();
//   h.setPaste(true); await h.setFill(0.3);   // fab board only: paste solids, filled + capped holes
//   h.setVersion('both' | 'base' | 'head');   // compare as the mode says, or one version alone
//   h.setMask(false);                         // fab board only: without its solder mask
//   h.setNet({id, base: {top, bottom}, head: {…}, box, face, layers});  // a net's copper: draw(ctx) in mm, y up
//   h.setXray(true);                          // see through the board to the net's copper on every layer
//
// options: baseLabel, headLabel, mode, chips, version, mask, xray; parts: false folds the list of parts away;
// onView(): the camera or the mode was changed by hand (api.mode, api.camera()); onSelect(ref | null): a part was picked here;
// onBoard({side, face, x, y, layers, slack, clientX, clientY}): the board was clicked (viewer.js pickClient).
//
// `project` is one Project of OUT/project-review.json (docs/CONTRACT-project.md); this reads
// project.pcba3d, project.pcb.board (for units and a fallback origin) and project.errors.
// `baseUrl` is the OUT directory's URL; the contract's relative paths resolve against it.
// `el` is emptied and owned by the module until dispose(); give it a height.
//
// The returned promise resolves once the UI is up; the GLBs keep loading behind a progress bar
// and `ready` resolves when they are in (it never rejects: problems are shown in the viewer
// and listed in `h.errors`).

import { normalizeComponents, countByStatus, describe, summary, tagsOf, isChange, missingModels, keysOf, sideRef, STATUSES } from './diff.js';
import { parseGlb, prepareSide } from './scene.js';
import { assetLoader } from './assets.js';
import { buildGerberBoards, blindHoles } from './gerberboard.js';
import { layerHeights, netHoles, netLayers, buildNetXray, buildNetLines, buildTracks, depth, BARREL_CSS } from './xray.js';
import { Pcba3dView, MODES } from './viewer.js';

const MODE_LABELS = { side: 'Side by side', overlay: 'Overlay', highlight: 'Changes' };

// Paste and filled holes are remembered per browser (localStorage, best effort), like the Boxes choice.
const PREFS = { paste: 'kipr.3d.paste', fill: 'kipr.3d.fill' };
function readPref(key) {
  try { return localStorage.getItem(PREFS[key]); } catch { return null; }
}
function writePref(key, value) {
  try { if (value == null) localStorage.removeItem(PREFS[key]); else localStorage.setItem(PREFS[key], value); } catch { /* not remembered */ }
}
const mm = (v) => (Number(v) > 0 ? Number(v) : null);
const fmtMm = (d) => d.toFixed(d * 100 % 1 ? 3 : 2);

const SVG_NS = 'http://www.w3.org/2000/svg';
/** A 16 px icon from [tag, attrs] parts, drawn in currentColor. */
function icon(...parts) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('class', 'kp3d-icon');
  for (const [tag, attrs] of parts) {
    const e = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    svg.append(e);
  }
  return svg;
}
// a paste deposit on a pad; a via ring with its hole filled
const PASTE_ICON = () => icon(['rect', { x: 1.5, y: 11, width: 13, height: 3, rx: 0.5, fill: 'currentColor', opacity: 0.45 }],
  ['path', { d: 'M3.5 11C3.5 7 12.5 7 12.5 11Z', fill: 'currentColor' }]);
const FILL_ICON = () => icon(['circle', { cx: 8, cy: 8, r: 5.5, fill: 'none', stroke: 'currentColor', 'stroke-width': 2 }],
  ['circle', { cx: 8, cy: 8, r: 2.6, fill: 'currentColor' }]);
const STATUS_LABELS = { added: 'Added', removed: 'Removed', moved: 'Moved', rotated: 'Rotated', changed: 'Changed', minor: 'Minor', unchanged: 'Unchanged' };

let cssLoaded = null;
/** Add pcba3d.css once; resolves when it applies (the scene background is read from it). */
function ensureCss() {
  if (cssLoaded) return cssLoaded;
  if (document.querySelector('style[data-kipr="pcba3d"]')) { cssLoaded = Promise.resolve(); return cssLoaded; }   // the single-file review
  const href = new URL('./pcba3d.css', import.meta.url).href;
  const existing = [...document.querySelectorAll('link[rel="stylesheet"]')].find((l) => l.href === href);
  if (existing) { cssLoaded = Promise.resolve(); return cssLoaded; }
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = href;
  cssLoaded = new Promise((resolve) => {
    link.onload = resolve;
    link.onerror = resolve;          // unstyled beats not at all
    setTimeout(resolve, 3000);
  });
  document.head.appendChild(link);
  return cssLoaded;
}

function h(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) e.append(c);
  return e;
}

function note(el, text) {
  el.replaceChildren(h('div', { class: 'kp3d-note' }, text));
}

/** Names the parts without a 3D model file above the stage; opens to the whole list when it is cut. */
function missingLine(list) {
  const m = missingModels(list);
  if (!m) return '';
  const paths = m.rows.map((r) => r.path).join('\n');
  const line = [h('b', {}, m.head), m.text];
  if (!m.cut) return h('div', { class: 'kp3d-nomodel', title: paths }, line);
  return h('details', { class: 'kp3d-nomodel' }, h('summary', {}, line),
    h('ul', {}, m.rows.map((r) => h('li', { title: r.path }, `${r.refs.join(', ')} (${r.name})${r.old ? ', also on base' : ''}`))));
}

export async function mountPcba3d(el, project, baseUrl, options = {}) {
  await ensureCss();
  const pcba = project?.pcba3d;
  const noop = { dispose() {}, destroy() {}, focus() { return false; }, setMode() {}, ready: Promise.resolve(), errors: [] };
  el.replaceChildren();
  el.classList.add('kp3d-host');
  if (!pcba) {
    note(el, 'No 3D PCBA data for this project (the backend did not export a GLB).');
    return noop;
  }
  const base = baseUrl ? new URL(baseUrl, document.baseURI) : new URL('.', document.baseURI);
  const assets = assetLoader(base, project.slug);
  const components = normalizeComponents(pcba.components);
  const byKey = new Map(components.map((c) => [c.key, c]));
  const counts = countByStatus(components);
  const errors = [];
  const board = project?.pcb?.board || null;

  /* ── DOM ── */
  const versionFrom = (v) => (v === 'base' || v === 'head' ? v : 'both');
  const root = h('div', { class: 'kp3d', 'data-mode': options.mode && MODES.includes(options.mode) ? options.mode : 'side', 'data-version': versionFrom(options.version) });
  const modeButtons = MODES.map((m) => h('button', { type: 'button', 'data-mode': m, onclick: () => { api.setMode(m); options.onView?.(); } }, MODE_LABELS[m]));
  const viewButtons = [['top', 'Top'], ['bottom', 'Bottom'], ['iso', 'Iso'], [null, 'Fit']].map(([v, label]) =>
    h('button', { type: 'button', title: v ? `${label} view` : 'Fit the board', onclick: () => { view.fit(v || 'iso'); view.byHand = !!v && v !== 'iso'; options.onView?.(); } }, label));
  const toggle = (key, label, on = true, title = null) => h('label', { title }, h('input', {
    type: 'checkbox', checked: on, 'data-toggle': key,
    onchange: (e) => view.setVisible(key, e.target.checked),
  }), label);
  const explode = h('input', { type: 'range', min: 0, max: 1, step: 0.01, value: 0, 'aria-label': 'Explode',
    oninput: (e) => view.setExplode(e.target.value) });
  // Which board: the one built from the fab outputs (gerbers + drills), or the GLB's own bodies.
  const sourceButtons = [['gerber', 'Fab'], ['glb', 'GLB']].map(([src, label]) => h('button', {
    type: 'button', 'data-board': src, 'aria-pressed': String(src === 'gerber'), disabled: true,
    title: src === 'gerber' ? 'Board built from the gerbers and drill files' : 'Board bodies from the kicad-cli GLB',
    onclick: () => setBoardSource(src),
  }, label));
  const sourceSeg = h('div', { class: 'kp3d-seg kp3d-board-source', role: 'group', 'aria-label': 'Board source', hidden: true }, sourceButtons);
  // Fab board options: paste solids, and plated holes up to a drill size filled and capped (VIPPO).
  let pasteOn = options.paste ?? readPref('paste') !== '0';   // on unless turned off
  let fillUpTo = options.fillUpTo !== undefined ? mm(options.fillUpTo) : mm(readPref('fill'));
  const pasteButton = h('button', {
    type: 'button', class: 'kp3d-iconbtn', 'data-toggle': 'paste', 'aria-pressed': String(pasteOn), 'aria-label': 'Solder paste',
    title: 'Solder paste (board from the gerbers)', disabled: true, onclick: () => api.setPaste(!pasteOn),
  }, PASTE_ICON());
  const fillSelect = h('select', { 'aria-label': 'Fill and cap plated holes up to drill', disabled: true,
    onchange: (e) => api.setFill(e.target.value) }, h('option', { value: '' }, 'off'));
  const fillGroup = h('label', { class: 'kp3d-fill', title: 'Filled and capped holes: plated holes up to this drill (board from the gerbers)' },
    FILL_ICON(), fillSelect);
  const boardNote = h('div', { class: 'kp3d-board-note', hidden: true });
  const partsButton = h('button', { type: 'button', class: 'kp3d-btn', 'data-toggle': 'parts', 'aria-pressed': String(options.parts !== false), title: 'List of all parts by what changed',
    onclick: () => { list.hidden = !list.hidden; partsButton.setAttribute('aria-pressed', String(!list.hidden)); } }, 'Parts list');
  const more = h('details', { class: 'kp3d-more' }, h('summary', { class: 'kp3d-btn' }, 'More'), h('div', { class: 'kp3d-more-panel' },
    toggle('silk', 'Silk'), h('div', { class: 'kp3d-row' }, 'Paste', pasteButton, fillGroup), toggle('markers', 'Markers'), h('div', { class: 'kp3d-row' }, 'Board from', sourceSeg),
    h('label', { title: 'Lift components off the board' }, 'Explode', explode)));
  const closeMore = (e) => { if (more.open && !more.contains(e.target)) more.open = false; };
  document.addEventListener('pointerdown', closeMore);
  const toolbar = h('div', { class: 'kp3d-toolbar' },
    h('div', { class: 'kp3d-seg kp3d-modes', role: 'group', 'aria-label': 'Mode' }, modeButtons),
    h('div', { class: 'kp3d-seg', role: 'group', 'aria-label': 'View' }, viewButtons),
    toggle('components', 'Components'), toggle('board', 'Board'),
    toggle('mask', 'Soldermask', options.mask !== false, 'Show the soldermask (board from the gerbers); without it: laminate and bare copper'),
    more, partsButton);

  const maskBox = toolbar.querySelector('[data-toggle="mask"]');
  maskBox.disabled = true;   // until the fab board is there

  const bars = {};
  const progress = h('div', { class: 'kp3d-progress' },
    ['base', 'head'].map((k) => {
      bars[k] = h('progress', { max: 1, value: 0 });
      return h('div', { class: 'row' }, h('span', {}, k), bars[k]);
    }),
    h('div', { class: 'msg' }, 'Loading 3D models…'));
  // Classes, not style attributes: the project viewer's CSP is style-src 'self'.
  const swatch = (kind) => h('span', { class: `kp3d-swatch ${kind}` });
  const stage = h('div', { class: 'kp3d-stage' },
    h('div', { class: 'kp3d-divider' }),
    h('div', { class: 'kp3d-label base' }, options.baseLabel || 'Base'),
    h('div', { class: 'kp3d-label head' }, options.headLabel || 'Head'),
    h('div', { class: 'kp3d-legend overlay' },
      h('span', {}, swatch('removed'), 'base'), h('span', {}, swatch('added'), 'head'),
      h('span', {}, swatch('unchanged'), 'unchanged')),
    h('div', { class: 'kp3d-legend highlight' },
      STATUSES.filter((s) => s !== 'unchanged' && s !== 'minor').map((s) => h('span', {}, swatch(s), s))),
    h('div', { class: 'kp3d-legend xray', role: 'status' }), h('div', { class: 'kp3d-legend net' }), progress, boardNote);
  const xrayLegend = stage.querySelector('.kp3d-legend.xray');
  const netLegend = stage.querySelector('.kp3d-legend.net');
  const whose = h('em', {});   // one over the other: whose copper that is
  const tip = h('div', { class: 'kp3d-tip', hidden: true });

  // The active chips filter the list AND decide which parts get a marker / tint, so the default is
  // what a reviewer must look at: parts added, removed or changed (value, footprint, part number,
  // DNP, ...). Moved and rotated parts are one click away; minor ones are never emphasised.
  const DEFAULT_CHIPS = ['added', 'removed', 'changed'];
  const filters = new Set(options.chips || DEFAULT_CHIPS);
  const search = h('input', { type: 'search', placeholder: 'Filter ref, value, footprint…', oninput: () => renderList() });
  const chips = STATUSES.map((s) => h('button', {
    type: 'button', class: 'kp3d-chip', 'data-status': s, 'aria-pressed': String(filters.has(s)),
    onclick: (e) => {
      if (filters.has(s)) filters.delete(s); else filters.add(s);
      e.currentTarget.setAttribute('aria-pressed', String(filters.has(s)));
      view?.setEmphasis(filters);
      renderList();
    },
  }, h('span', { class: `kp3d-dot ${s}` }), `${STATUS_LABELS[s]} ${counts[s]}`));
  const rows = h('ul', { class: 'kp3d-rows', role: 'listbox', 'aria-label': 'Component changes' });
  const list = h('aside', { class: 'kp3d-list', hidden: options.parts === false }, h('div', { class: 'kp3d-filters' }, search, chips), rows);
  const status = h('div', { class: 'kp3d-status' }, 'Loading…');
  root.append(toolbar, missingLine(pcba.models?.head?.missing_models), h('div', { class: 'kp3d-body' }, stage, list), status);
  el.append(root);
  document.body.append(tip);

  /* ── View ── */
  let selected = keysOf([], null); // the parts the selected reference means on each side (diff.js)
  const isSelected = (key) => (root.dataset.version === 'both' ? ['base', 'head'] : [root.dataset.version]).some((k) => selected[k].has(key));
  const boardState = { fab: null };
  const view = new Pcba3dView(stage, {
    onError: (e) => { errors.push(e); statusLine(); },
    onHover: (hit) => showTip(hit),
    onPick: (hit) => {
      if (hit?.ref) pick(sideRef(byKey.get(hit.ref), hit.side || 'head'), false);
      else if (hit && options.onBoard) options.onBoard({ ...hit, clientX: hit.clientX, clientY: hit.clientY });
      else pick(null, false);
    },
    onPaint: (busy) => {
      root.dataset.painting = busy ? '1' : '0';
      if (boardState.loading) return;
      boardNote.hidden = !busy;
      if (busy) boardNote.textContent = 'Painting the board…';
    },
  });
  view.show.mask = options.mask !== false;
  view.version = root.dataset.version;
  stage.insertBefore(view.canvas, stage.firstChild);
  const moved = () => { view.byHand = true; options.onView?.(); };
  view.controls.addEventListener?.('end', moved);
  view.canvas.addEventListener('wheel', moved, { passive: true });

  function themeBackground() {
    const bg = getComputedStyle(stage).backgroundColor;
    if (bg && bg !== 'rgba(0, 0, 0, 0)' && bg !== 'transparent') view.setBackground(bg);
  }
  themeBackground();
  const themeObserver = new MutationObserver(() => requestAnimationFrame(themeBackground));
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class', 'style'] });
  const media = window.matchMedia?.('(prefers-color-scheme: dark)');
  media?.addEventListener?.('change', themeBackground);

  /* ── List ── */
  let rowByKey = new Map();
  let meshless = new Set();
  function renderList() {
    const q = search.value.trim().toLowerCase();
    const version = root.dataset.version;
    const nameOf = (c) => sideRef(c, version === 'both' ? (c.head ? 'head' : 'base') : version);
    const shown = components.filter((c) => (version === 'both' || c[version]) && tagsOf(c).some((t) => filters.has(t)) && (!q || [c.ref, sideRef(c, 'base'), sideRef(c, 'head'), c.base?.value, c.head?.value, c.base?.footprint, c.head?.footprint]
      .some((v) => v && String(v).toLowerCase().includes(q))));
    rowByKey = new Map();
    rows.replaceChildren(...shown.map((c) => {
      const li = h('li', {
        role: 'option', 'data-ref': nameOf(c), 'aria-selected': String(isSelected(c.key)), title: `${nameOf(c)}: ${c.status}`,
        onclick: () => pick(nameOf(c), true),
        onmouseenter: () => view.highlight(c.key),
        onmouseleave: () => view.highlight(null),
      }, h('span', { class: `kp3d-dot ${c.status}` }), h('span', { class: 'ref' }, nameOf(c)),
      h('span', { class: 'sum' }, summary(c) || STATUS_LABELS[c.status]),
      tagsOf(c).length > 1 ? h('span', { class: 'kp3d-tags' }, tagsOf(c).map((t) =>
        h('span', { class: `kp3d-badge ${t}`, title: STATUS_LABELS[t] }, t))) : null,
      meshless.has(c.key) ? h('span', { class: 'nomesh', title: 'No 3D geometry found for this component' }, 'no 3D') : null);
      rowByKey.set(c.key, li);
      return li;
    }));
    if (!shown.length) rows.append(h('li', { class: 'kp3d-empty' }, components.length ? 'No components match the filter.' : 'No components listed.'));
  }
  renderList();

  /** A part was picked here (null: none): the project viewer's selection when it is there, else this module's own. */
  function pick(ref, frame) {
    if (options.onSelect) options.onSelect(ref, { frame });
    else if (ref) api.focus(ref, { frame });
    else select(null);
  }

  function select(ref) {
    selected = keysOf(components, ref);
    for (const [key, li] of rowByKey) li.setAttribute('aria-selected', String(isSelected(key)));
    [...rowByKey].find(([key]) => isSelected(key))?.[1].scrollIntoView({ block: 'nearest' });
    view.select(selected);
  }

  /* ── Hover card ── */
  let tipRun = 0;
  function showTip(hit) {
    const mine = ++tipRun;
    if (!hit) { tip.hidden = true; return; }
    if (!hit.ref) { // the board, while a net is selected: what a click there takes, as the host knows it
      Promise.resolve(options.onHint?.(hit)).then((text) => {
        if (mine !== tipRun || disposed) return;
        tip.hidden = !text;
        if (text) { tip.replaceChildren(text); placeTip(hit); }
      }, () => {});
      return;
    }
    const c = byKey.get(hit.ref);
    const trs = c ? describe(c).map((r) => {
      let cell;
      if (r.changed) cell = h('td', {}, h('span', { class: 'old' }, r.base), h('span', { class: 'arrow' }, ' → '), r.head);
      else if (r.base !== null && r.head !== null) cell = h('td', {}, r.head);
      else cell = h('td', {}, r.head ?? r.base);
      return h('tr', { class: r.changed ? 'changed' : '' }, h('td', {}, r.label), cell);
    }) : [];
    tip.replaceChildren(h('div', {}, h('strong', {}, c ? sideRef(c, hit.side || 'head') : hit.ref), ' ',
      h('span', { class: `kp3d-badge ${c?.status || ''}` }, c?.status || 'unknown'),
      h('span', { class: 'kp3d-muted' }, `  ${hit.side}`)), h('table', {}, trs));
    placeTip(hit);
  }
  function placeTip(hit) {
    tip.hidden = false;
    const pad = 14;
    const w = tip.offsetWidth, ht = tip.offsetHeight;
    const x = hit.clientX + pad + w > window.innerWidth ? hit.clientX - w - pad : hit.clientX + pad;
    const y = hit.clientY + pad + ht > window.innerHeight ? hit.clientY - ht - pad : hit.clientY + pad;
    tip.style.left = `${Math.max(0, x)}px`;
    tip.style.top = `${Math.max(0, y)}px`;
  }

  /* ── Loading ── */
  const controller = new AbortController();
  const sideSpec = { base: pcba.base, head: pcba.head };
  const sideState = { base: null, head: null };
  function showMissing(k, text) {
    stage.querySelector(`.kp3d-missing.${k}`)?.remove();
    if (text) stage.append(h('div', { class: `kp3d-missing ${k}` }, text));
  }

  async function loadSide(k) {
    const spec = sideSpec[k];
    if (!spec || !spec.glb) {
      bars[k].value = 1;
      showMissing(k, project?.status === (k === 'base' ? 'added' : 'removed') ? `Not present in ${k}` : `No ${k} 3D model`);
      return null;
    }
    try {
      const bytes = await assets.bytes(spec.glb, (loaded, total) => {
        bars[k].value = total ? loaded / total : 0.5;
      }, controller.signal);
      bars[k].value = 1;
      const gltf = await parseGlb(bytes);
      return prepareSide(gltf, components, k, board?.[k] ? { ...board, ...board[k] } : board, pcba.frame || null);
    } catch (e) {
      if (controller.signal.aborted) return null;
      const msg = `${k}: could not load 3D model (${e.message || e})`;
      errors.push(msg);
      showMissing(k, `Could not load the ${k} 3D model`);
      return null;
    }
  }

  function fallbackKinds(subs) {
    const ext = (p) => (String(p).match(/\.[A-Za-z0-9]+$/) || [''])[0].toLowerCase();
    return [...new Set(subs.map((s) => `${ext(s.from)} → ${ext(s.to)}`))].join(', ');
  }

  function statusLine() {
    const parts = [];
    const total = components.length;
    const changed = components.filter(isChange).length;
    const minor = components.filter((c) => c.status === 'minor').length;
    parts.push(`${total} components, ${changed} changed` + (minor ? ` (+${minor} minor: model format, library name or non-part fields only)` : ''));
    for (const k of ['base', 'head']) {
      const s = sideState[k];
      if (!s) continue;
      const r = s.report;
      // Footprints with no 3D model (mounting holes, jumpers) have nothing to find in the GLB.
      const noModel = components.filter((c) => c[k] && c[k].model === null && !s.comps.has(c.key)).length;
      const missing = r.expected - r.matched - noModel;
      let t = `${k}: ${r.matched} parts matched to 3D (${r.method}${r.byPosition && r.byName ? `: ${r.byName} by name, ${r.byPosition} by position` : ''})`;
      if (noModel) t += `, ${noModel} without a 3D model`;
      if (missing > 0) t += `, ${missing} not found`;
      if (r.loose) t += `, ${r.loose} unassigned bodies`;
      const subs = project?.pcba3d?.models?.[k]?.substitutions;
      if (Array.isArray(subs) && subs.length) t += `, ${subs.length} missing model path(s) exported with the other format (${fallbackKinds(subs)})`;
      parts.push(t);
    }
    const fab = boardState.fab;
    if (fab) {
      const h0 = fab.sides.head || fab.sides.base;
      let t = `board from gerbers: ${h0.holes.kept.length} holes drilled`;
      if (h0.holes.leftOut) t += `, ${h0.holes.leftOut.count} smallest painted only`;
      const filled = h0.fab.holes.filter((x) => x.filled).length;
      if (fab.fillUpTo) t += `, ${filled} filled and capped (≤ ${fmtMm(fab.fillUpTo)} mm)`;
      if (Object.values(fab.sides).some((x) => x?.approximate)) t += ', outline approximated by its bounding box';
      if (fab.outlineChanged) t += ', outline changed (base outline shown as a red edge)';
      parts.push(t);
    }
    status.replaceChildren(parts.join(' · '),
      ...[...(project?.errors || []).filter((e) => /3d|glb|pcba/i.test(e)), ...errors].map((e) => h('div', { class: 'err' }, e)));
  }

  let pendingFocus = null;
  let disposed = false;
  const ready = (async () => {
    const [b, hd] = await Promise.all([loadSide('base'), loadSide('head')]);
    if (disposed) return;
    progress.querySelector('.msg').textContent = 'Building scene…';
    sideState.base = b; sideState.head = hd;
    // A component listed on a side but with no geometry found there.
    meshless = new Set(components.filter((c) =>
      ['base', 'head'].some((k) => c[k] && c[k].model !== null && sideState[k] && !sideState[k].comps.has(c.key))).map((c) => c.key));
    view.setSides({ base: b, head: hd }, byKey);
    view.setEmphasis(filters);
    view.setMode(root.dataset.mode);
    view.fit('iso');
    renderList();
    statusLine();
    progress.hidden = true;
    if (!b && !hd) {
      stage.append(h('div', { class: 'kp3d-note kp3d-stage-note' },
        'No 3D model could be loaded for either side.'));
    }
    if (pendingFocus) api.focus(pendingFocus);
    if (options.fabBoard !== false) await loadFabBoard();
  })().catch((e) => {
    errors.push(`3D viewer: ${e.message || e}`);
    progress.hidden = true;
    statusLine();
  });

  function setBoardSource(src) {
    for (const b of sourceButtons) b.setAttribute('aria-pressed', String(b.dataset.board === src));
    view.setBoardSource(src);
    fabControls();
  }

  /** Soldermask, paste and fill apply to the fab board (the GLB's has no soldermask): enabled while it is shown. */
  function fabControls() {
    const off = !boardState.fab || view.boardSource !== 'gerber' || boardState.loading;
    maskBox.disabled = off;
    pasteButton.disabled = off;
    fillSelect.disabled = off;
  }

  /** The fill choices: off and each plated round drill size on the board, with counts in the tooltips. */
  function fillOptions(sizes) {
    const opts = [h('option', { value: '' }, 'off')];
    const list = sizes.slice();
    if (fillUpTo && !list.some((d) => Math.abs(d.diameter - fillUpTo) < 1e-6)) list.push({ diameter: fillUpTo, count: 0, vias: 0, custom: true });
    list.sort((a, b) => a.diameter - b.diameter);
    let upTo = 0;
    for (const d of list) {
      upTo += d.count;
      const what = `${d.count} hole${d.count === 1 ? '' : 's'}${d.vias ? ` (${d.vias} via${d.vias === 1 ? '' : 's'})` : ''}`;
      opts.push(h('option', { value: String(d.diameter), title: d.custom ? 'remembered size' : `${fmtMm(d.diameter)} mm: ${what}; ${upTo} up to here` },
        `≤ ${fmtMm(d.diameter)}`));
    }
    fillSelect.replaceChildren(...opts);
    fillSelect.value = fillUpTo ? String(list.find((d) => Math.abs(d.diameter - fillUpTo) < 1e-6).diameter) : '';
    fillGroup.title = ['Filled and capped holes: plated holes (vias and pads) up to this drill, mm (board from the gerbers)',
      ...sizes.map((d) => `${fmtMm(d.diameter)} mm: ${d.count}${d.vias ? ` (${d.vias} vias)` : ''}`)].join('\n');
  }

  /** The board from the fab outputs, painted with the gerbers; the GLB's board until it is in. */
  let fabRun = 0;
  async function loadFabBoard() {
    if (!project.pcb?.layers?.length) return;
    const run = ++fabRun;
    boardNote.hidden = false;
    boardNote.textContent = 'Painting the board from the gerbers…';
    boardState.loading = true;
    fabControls();
    try {
      const gb = await buildGerberBoards(project, assets, { fillUpTo, onStatus: (t) => { boardNote.textContent = t; } });
      if (disposed || run !== fabRun) { gb?.dispose(); return; }
      if (!gb) { boardNote.hidden = true; return; }
      view.setGerberBoards(gb);
      sourceSeg.hidden = false;
      for (const b of sourceButtons) b.disabled = false;
      boardState.fab = gb;
      fillOptions(gb.drillSizes);
      updateXray();
      if (pasteOn) await showPaste(gb);
      statusLine();
    } catch (e) {
      errors.push(`board from gerbers: ${e.message || e} (showing the GLB's board)`);
      statusLine();
    } finally {
      if (run === fabRun) {
        boardState.loading = false;
        boardNote.hidden = true;
        fabControls();
      }
    }
  }

  /** Build the paste solids of `gb` (once) and show them. */
  async function showPaste(gb) {
    boardNote.hidden = false;
    try {
      const any = await gb.paste();
      if (!any) pasteButton.title = 'Solder paste: no paste layer in the gerbers';
    } catch (e) {
      errors.push(`solder paste: ${e.message || e}`);
    }
    if (boardState.fab === gb) view.applyMode();
  }

  /* ── X-ray of the selected net ── */
  let net = null;
  let xrayOn = !!options.xray;
  let xrayRun = 0;
  const blind = {};
  const tracks = {};   // side -> buildTracks(), made at the first X-ray and kept
  /** A side's copper layers by height in the board that is drawn. */
  function heightsOf(k) {
    const ids = project.pcb.layers.filter((l) => l.kind === 'copper' && l[k]).map((l) => l.id).sort((a, b) => depth(a) - depth(b));
    return layerHeights(ids, board?.[k]?.copper_z_mm ?? null, boardState.fab.sides[k].thickness);
  }
  /** The net's copper on every layer in the see-through board; without X-ray, over the board's faces, dashed where it goes on under them. */
  async function updateXray() {
    const run = ++xrayRun;
    const fab = boardState.fab;
    const built = {}, seen = {};
    if (fab) view.layerZ = Object.fromEntries(['base', 'head'].filter((k) => fab.sides[k]).map((k) => [k, heightsOf(k)]));
    const through = xrayOn;
    if (net?.layers && fab) {
      try {
        for (const k of ['base', 'head']) {
          if (!fab.sides[k]) continue;
          const layers = await net.layers(k);
          if (!layers.length) continue;
          if (!through) { built[k] = buildNetLines(layers, fab.sides[k].thickness, net.colors); continue; }
          const heights = view.layerZ[k];
          const ids = [...heights.z.keys()];
          blind[k] ??= blindHoles(project, k, assets);
          const all = [...fab.sides[k].fab.holes.filter((x) => x.plated !== false), ...await blind[k]];
          tracks[k] ??= net.tracks ? net.tracks(k).then((list) => buildTracks(list, heights)) : Promise.resolve(null);
          await tracks[k];
          if (disposed || run !== xrayRun) break;
          const holes = netHoles(layers, all, [ids[0], ids[ids.length - 1]]);
          built[k] = buildNetXray(layers, heights, holes);
          seen[k] = { layers: netLayers(layers), even: heights.even, holes: holes.length };
        }
      } catch (e) { errors.push(`X-ray: ${e.message || e}`); statusLine(); }
    }
    if (disposed || run !== xrayRun) { for (const b of Object.values(built)) b.dispose(); return; }
    const any = built.base || built.head;
    if (through) view.setXray(any ? built : null, { base: await tracks.base, head: await tracks.head });
    else view.setLines(any ? built : null);
    boardState.xray = view.xray ? seen : null;
    root.dataset.net = view.lines ? '1' : '0';
    xrayText();
  }
  /** The layers the net is on, in the versions on show. */
  function xrayText() {
    const seen = boardState.xray;
    whose.textContent = view.overlaid && view.lines ? `Copper of ${view.lines.head ? 'head' : 'base'}.` : '';
    root.dataset.xray = seen ? '1' : '0';
    xrayLegend.dataset.net = seen ? net.id : '';
    if (!seen) { xrayLegend.replaceChildren(); return; }
    // one over the other, head's copper is drawn: base's only where head has none of the net
    const drawn = view.overlaid ? [seen.head ? 'head' : 'base'] : view.shown;
    const on = drawn.map((k) => seen[k]).filter(Boolean);
    const names = (s) => s.layers.map((l) => `${l.id}${l.only ? ' (vias only)' : ''}`).join(', ');
    const other = view.overlaid && seen.head && seen.base ? names(seen.base) : '';
    const layers = new Map();
    for (const l of on.flatMap((s) => s.layers)) layers.set(l.id, { ...l, only: layers.has(l.id) ? layers.get(l.id).only && l.only : l.only });
    const key = (color, ...text) => { const s = h('span', { class: 'kp3d-swatch' }); s.style.background = color; return h('span', {}, s, ...text); };
    xrayLegend.replaceChildren(...[...layers.values()].sort((a, b) => depth(a.id) - depth(b.id)).map((l) => {
      const e = key(l.color, l.id, l.only ? h('i', {}, ' vias only') : null);
      e.dataset.layer = l.id;
      return e;
    }), on.some((s) => s.holes) ? key(BARREL_CSS, 'plated holes') : '',
    view.overlaid && seen[drawn[0]] ? h('em', {}, `Copper of ${drawn[0]}.${other && other !== names(seen.head) ? ` In base: ${other}.` : ''}`) : '',
    on.some((s) => s.even) ? h('em', {}, 'Layers evenly spaced: the board file does not say how thick they are.') : '');
  }

  /* ── API ── */
  const api = {
    ready,
    errors,
    view,
    setBoardSource,
    get mode() { return root.dataset.mode; },
    /** Where one looks from as text, null while it is as the view itself has chosen. */
    camera() { return view.byHand ? view.cameraText() : null; },
    setCamera(text) { return view.setCameraText(text); },
    setMode(mode) {
      if (!MODES.includes(mode)) return;
      root.dataset.mode = mode;
      for (const b of modeButtons) b.setAttribute('aria-pressed', String(b.dataset.mode === mode));
      view.setMode(mode);
      xrayText();
    },
    /** Select what each version calls `ref` in the list and both views, and frame it. Returns false if unknown. */
    focus(ref, { frame = true } = {}) {
      const parts = keysOf(components, ref);
      if (!parts.base.size && !parts.head.size) return false;
      if (!sideState.base && !sideState.head) { pendingFocus = ref; select(ref); return true; }
      select(ref);
      if (frame) view.focus(parts);
      return true;
    },
    capture() { return view.capture(); },
    /** 'both': compared as the mode says; 'base' / 'head': that version alone. */
    setVersion(v) {
      root.dataset.version = versionFrom(v);
      view.setVersion(root.dataset.version);
      renderList();
      xrayText();
    },
    /** Show / hide the fab board's solder mask. */
    setMask(on) {
      maskBox.checked = !!on;
      view.setVisible('mask', !!on);
    },
    /**
     * The selected net's copper on the board's faces, the rest dimmed and the parts faint; null: none.
     * {id, base: {top, bottom}, head: {top, bottom}: draw(ctx) on a 2D context in mm (y up),
     *  layers(side): Promise<[{id, color, items, lines}]>, its copper on every layer (js/copper.js items, trackLines),
     *  tracks(side): Promise<[{id, color, lines}]>, all tracks, for the X-ray; colors: {near, far}: the net on the face
     *  looked at, and under it}
     */
    setNet(n) {
      if (n) select(null);
      net = n || null;
      if (net?.colors) netLegend.replaceChildren(...[[net.colors.near, 'Net on this side', ''], [net.colors.far, 'Net inside or on the other side', ' dashed']].map(([c, text, more]) => {
        const s = h('span', { class: `kp3d-swatch${more}` });
        s.style.setProperty('--key', c);
        return h('span', {}, s, text);
      }), whose);
      xrayRun++;   // of another net
      view.setNet(net);
      updateXray();
    },
    /** See through the board to the selected net's copper on every layer; stays on for the next net. */
    setXray(on) { xrayOn = !!on; return updateXray(); },
    /** Frame a net: {minX, minY, maxX, maxY} (mm, y up); `face`: 'top' / 'bottom' when all of it is there. */
    focusNet(box, face = null) { view.focusNet(box, face); },
    clearSelection() { select(null); api.setNet(null); },
    /** Show / hide the fab board's paste solids (remembered). Resolves once they are built. */
    async setPaste(on) {
      pasteOn = !!on;
      writePref('paste', pasteOn ? '1' : '0');
      pasteButton.setAttribute('aria-pressed', String(pasteOn));
      view.setVisible('paste', pasteOn);
      if (pasteOn && boardState.fab) {
        boardState.loading = true;
        fabControls();
        await showPaste(boardState.fab);
        boardState.loading = false;
        boardNote.hidden = true;
        fabControls();
      }
    },
    /** Fill and cap plated round holes up to `upTo` mm drill (null / '' / 0: all open; remembered). Rebuilds the fab board. */
    async setFill(upTo) {
      const next = mm(upTo);
      writePref('fill', next ? String(next) : null);
      if (next === fillUpTo && boardState.fab?.fillUpTo === next) return;
      fillUpTo = next;
      if (boardState.fab) await loadFabBoard();
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      controller.abort();
      for (const t of Object.values(tracks)) t.then((x) => x?.dispose(), () => {});
      themeObserver.disconnect();
      media?.removeEventListener?.('change', themeBackground);
      document.removeEventListener('pointerdown', closeMore);
      view.dispose();
      tip.remove();
      el.replaceChildren();
      el.classList.remove('kp3d-host');
    },
  };
  api.destroy = api.dispose;
  api.setMode(root.dataset.mode);
  view.setVisible('paste', pasteOn);
  return api;
}
