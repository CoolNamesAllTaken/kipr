// Layout diff on the gerbers: Real, the board as it is made (either side, with parts and solder paste on
// request), and Layers, any of its layers as opaque sheets or see-through; pixel diff, side-by-side / onion /
// swipe, measure tool; goes to the change picked in the list beside it (changelist.js). Both views show the side
// looked at: from below, mirrored.
// Without WebGL2 (or from file:// without the offline renderer) it falls back to the per-layer SVG exports.
// The stage, the renders and the compare modes are boarddd/view2d (stage2d.js); this is the app around it.
import { el, clear, badge, arr, obj, bbox, fetchText, parseViewBox, debounce, parseAtParam, fillViewport, assetUrl, OFFLINE } from './util.js';
import { loadView2d, view2dNow, createKiprStage } from './stage2d.js';
import { createModeBar, legend, boxesToggle } from './widgets.js';
import { boxesShown, toggleBoxes } from './boxes.js';
import { showCompare, compareSliders, setCompareSliders, preferredMode, setPreferredMode } from './compare.js';
import { stepItem, layerNote, layoutView, layoutParams, areasText } from './viewstate.js';
import {
  layerList, sortLayers, defaultOn, docExtent, frameBox, faceLayers, gerberOf, svgOf, boardRect, gerberOrigin,
  layerColor, cssColor, layerAlpha, paintOrder, isPhysical, grow, union, areasOf,
} from './board.js';
import { getRenderer, gerberUnavailableReason } from './gerber.js';
import { onlyVersion, versionOf } from './version.js';
import { selection, select, selectionKey, takeMove, onSelection } from './selection.js';
import { loadFound, foundEntry } from './found.js';
import { createCopper, plainName } from './copper.js';
import { netPaint, netContent, netDiffContent, netBounds, netNote, boardHits, clickThrough, hitText, netId, NET_COLORS } from './layoutsel.js';
import { partsPicture, hasParts } from './parts2d.js';
import { createPref } from './pref.js';

const MODES = [['side', 'Side by side'], ['diff', 'Diff'], ['onion', 'Onion skin'], ['swipe', 'Swipe']];
const VIEWS = [['real', 'Real'], ['layers', 'Layers']];
const SIDES = [['top', 'Top'], ['bottom', 'Bottom']];
const LOOKS = [['opaque', 'Opaque'], ['xray', 'X-ray']];
// same red / green / grey as the SVG and schematic ink diffs (boarddd/view2d DIFF_COLORS)
const GPU_DIFF_COLORS = { removed: [0.88, 0.16, 0.16], added: [0.12, 0.69, 0.27], unchanged: [0.43, 0.43, 0.43] };
const layerVisible = new Map(); // persists across projects, like the library viewer's layer state
const preferred = { view: 'real', side: 'top', look: 'opaque' }; // compare mode: preferredMode() (compare.js), shared with the schematic
// Real: what is on the bare board, remembered per browser
const SHOW = { parts: createPref('kipr.real.parts', 'parts', false), paste: createPref('kipr.real.paste', 'paste', false) };

/** Which face a layer belongs to, for switching the realistic view when a change is selected. */
export function faceOf(layerId) {
  if (typeof layerId !== 'string') return null;
  if (layerId.startsWith('F.')) return 'top';
  if (layerId.startsWith('B.')) return 'bottom';
  return null;
}

/** The layer the diff shows first: modified copper on the preferred face, else any modified layer, else the first. */
export function pickDiffLayer(layers, face) {
  const changed = layers.filter((l) => l.status && l.status !== 'unchanged');
  const onFace = (l) => (face === 'bottom' ? l.side === 'bottom' : face === 'top' ? l.side === 'top' : true);
  return changed.find((l) => l.kind === 'copper' && onFace(l)) || changed.find(onFace) || changed[0] || layers[0] || null;
}

/** "at=x,y" from a DRC link -> a 4 mm box around the point ("x,y,w,h": that box). */
export function parseAt(v) {
  return parseAtParam(v);
}

export function createLayoutView(project, container, ctx) {
  const pcb = obj(project.pcb);
  const layers = sortLayers(layerList(pcb));
  if (!pcb || !layers.length) {
    container.append(el('div', { class: 'empty' }, pcb ? 'No layers in this PCB export.' : 'No PCB in this project (or it was not exported).'));
    return { destroy() {} };
  }
  const params = ctx.route.params;
  const noGl = gerberUnavailableReason();
  const hasGerbers = layers.some((l) => gerberOf(l, 'head') || gerberOf(l, 'base'));
  const useGl = !noGl && hasGerbers;
  const origin = gerberOrigin(pcb);
  const b0 = obj(pcb.board) || {};
  // the fork's palette resolves colour names / #hex itself; unknown values fall back to its defaults
  const palette = { mask: typeof b0.mask_color === 'string' ? b0.mask_color : undefined, silk: typeof b0.silk_color === 'string' ? b0.silk_color : undefined,
    finish: typeof b0.finish === 'string' && b0.finish.toLowerCase() !== 'none' ? b0.finish : undefined, maskAlpha: 0.85 };
  const sides = { base: project.status !== 'added', head: project.status !== 'removed' };
  const bothSides = !onlyVersion(project);
  // compareMode: how base and head are compared; mode: what is on show, 'single' while only one version is
  // (version.js: Base / Head beside the tabs, or a project that has only one)
  let version = versionOf(project);
  let compareMode = pick(MODES, params.mode, preferredMode());
  const modeOf = () => (version === 'both' ? compareMode : 'single');
  let mode = modeOf();
  for (const l of layers) if (!layerVisible.has(l.id)) layerVisible.set(l.id, defaultOn(l));
  const urlLayer = layers.find((l) => l.id === ctx.route.item);
  const asked = layoutView(params, urlLayer?.id);
  let view = asked.view ?? preferred.view; // 'real' | 'layers'
  let face = asked.side ?? preferred.side; // 'top' | 'bottom': the side looked at, in both views
  let look = asked.look ?? preferred.look; // Layers: 'opaque' | 'xray'
  applySwitches(asked);
  // The selected layer, in the Layers view. While one is selected (`solo`: a click, [ / ], a layer in the URL)
  // every compare mode shows that one layer, base vs head; clicking it again shows the ticked layers. Diff shows
  // all of the side in Real, in Layers `focus` (the default diff layer when nothing is selected).
  let focus = urlLayer || pickDiffLayer(layers, face);
  let solo = !!urlLayer;
  let stepFrom = null; // the layer that was on show before the ticked ones: ↑ / ↓ go on from there
  let destroyed = false;
  let stage = null; // createKiprStage(): view2d stage in KiCad terms
  let cmp = null; // view2d compare on show
  let svgBoxes = new Map(); // svg path -> viewBox
  const cache = new Map(); // content key -> Promise<view2d content>: the same object keeps its tiles

  // --- shell
  const readout = el('span', { class: 'readout' });
  const zoomLbl = el('span', { class: 'readout zoom' });
  const measureOut = el('span', { class: 'readout measure' });
  // the panes change (side by side <-> one), so the region's width does: write the URL again once shown
  const modeBar = createModeBar(MODES, compareMode, (m) => { setMode(m).then((shown) => { if (shown) pushRoute(); }); pushRoute(); });
  modeBar.el.hidden = version !== 'both';
  const viewBar = createModeBar(VIEWS, view, (v) => { showBoard(v); pushRoute(); }, 'Board view');
  const sideBar = createModeBar(SIDES, face, (s) => { setFace(s); pushRoute(); }, 'Board side');
  const lookBar = createModeBar(LOOKS, look, (l) => { setLook(l); pushRoute(); }, 'Layer look');
  // Real: what is on the board. A box that can't show anything is disabled and says why.
  const check = (key, label) => {
    const input = el('input', { type: 'checkbox', checked: SHOW[key].get() || null, dataset: { show: key } });
    input.addEventListener('change', () => { SHOW[key].set(input.checked); setMode(mode); pushRoute(); });
    return { input, el: el('label', { class: 'check' }, input, label) };
  };
  const partsBox = check('parts', 'Parts');
  const pasteBox = check('paste', 'Solder paste');
  const showBar = el('div', { class: 'show-bar', role: 'group', 'aria-label': 'On the board' }, partsBox.el, pasteBox.el);
  const measureBtn = el('button', { class: 'btn', title: 'Measure distance (r): click two points', 'aria-pressed': 'false', onclick: () => toggleMeasure() }, 'Measure');
  const extra = el('div', { class: 'toolbar-extra' });
  const boxes = boxesToggle((on) => stage?.setBoxes(on));
  const toolbar = el('div', { class: 'toolbar' }, viewBar.el, sideBar.el, showBar, modeBar.el, extra, el('span', { class: 'spacer' }), el('div', { class: 'tool-group' }, boxes.el, measureBtn,
    el('button', { class: 'btn', title: 'Fit (f, or double-click)', onclick: () => stage?.fit() }, 'Fit')));
  const note = el('div', { class: 'notice small' });
  note.hidden = true;
  const layerNoteEl = el('div', { class: 'notice small layer-note', role: 'status' });
  layerNoteEl.hidden = true;
  const layerNoteElBox = el('div', { class: 'view-note' }, layerNoteEl);
  const stageWrap = el('div', { class: 'stage-wrap board' });
  const legendBox = el('div', { class: 'legend' });
  // over the stage: they come and go with the pointer, which must not move the picture under it
  const readouts = el('div', { class: 'stage-readouts' }, measureOut, readout, zoomLbl);
  const tip = el('div', { class: 'hover-tip', role: 'tooltip' });
  tip.hidden = true;
  stageWrap.append(readouts, tip);
  const layerPanel = el('div', { class: 'layer-panel' });
  const layerCol = el('div', { class: 'side-col card' }, el('div', { class: 'layer-head' }, el('h3', {}, 'Layers'), lookBar.el), layerPanel);
  const mainCol = el('div', { class: 'diff-main' }, toolbar, note, layerNoteElBox, stageWrap, legendBox);
  const grid = el('div', { class: 'diff-grid' }, layerCol, mainCol);
  container.append(grid);
  const stopFill = fillViewport(stageWrap, { until: mainCol, watch: [toolbar, note, legendBox, ctx.head] });
  if (noGl && hasGerbers) { note.hidden = false; note.textContent = noGl; }
  if (!hasGerbers) { note.hidden = false; note.textContent = 'No gerbers in this export; showing the per-layer SVGs.'; }

  // --- the boxes around the changes: not around what the list folds away as bulk (routing, attributes) or as not worth
  // a look (refills nobody can see, minor differences)
  const toItem = (c) => ({ what: c.what, box: bbox(c.bbox_mm), sides: bbox(c.base_bbox_mm) || bbox(c.head_bbox_mm) ? { base: bbox(c.base_bbox_mm), head: bbox(c.head_bbox_mm) } : null, layer: typeof c.layer === 'string' ? c.layer : null, layers: arr(c.layers).concat(arr(c.holes)).filter((x) => typeof x === 'string') });
  const allChanges = arr(pcb.changes).filter(obj);
  const quiet = new Set(ctx.changes.data.groups.filter((g) => g.quiet || g.key === 'properties' || g.key === 'routing').map((g) => g.key));
  const folded = new Set(ctx.changes.data.items.filter((x) => quiet.has(x.group) || (x.group && ['track', 'via'].includes(x.kind))).flatMap((x) => x.places.layout.map((p) => p.change)));
  const changeItems = allChanges.filter((c) => !folded.has(c)).map(toItem);

  /** Show the picked change: on its side of the board or its layer, zoomed to it and outlined. */
  function applyChange() {
    if (!stage) return;
    const now = ctx.changes.now('layout');
    const place = now?.place;
    if (!place || now.passive) { if (outlined) stage.highlight(null); } else stage.highlight(place.box, place.sides); // a link's spot stays outlined
    outlined = !!place && !now.passive;
    if (!place) return;
    if (now.bring) {
      if (place.layer) showLayer(layers.find((x) => x.id === place.layer));
      if (place.box) stage.zoomTo(grow(place.box, Math.max(4, Math.max(place.box.w, place.box.h) * 0.4))); // with what is around it
      pushRoute();
    }
  }
  let outlined = false; // the picked change is

  const ticked = () => layers.filter((l) => layerVisible.get(l.id)).map((l) => l.id);
  // The URL holds the whole view: layer (item), view, side, switches, compare mode, change, zoom region, sliders.
  function pushRoute(replace = true) {
    writeView.cancel();
    ctx.setRoute({ item: solo ? focus?.id : null, params: { ...layoutParams({ view, side: face, look, show: { parts: SHOW.parts.get(), paste: SHOW.paste.get() }, on: ticked() }, layers, defaultOn), mode: bothSides ? compareMode : null, ...viewParams() } }, replace);
  }
  function viewParams() {
    const sl = compareSliders();
    const v = view2dNow();
    if (!v) return {}; // not loaded yet: the URL keeps what it has
    const z = v.formatRegion(stage?.region());
    const out = { z, sw: v.formatSlider(sl.swipe, mode === 'swipe'), op: v.formatSlider(sl.opacity, mode === 'onion') };
    if (z) out.at = null; // zoomed somewhere else since: the region replaces a link's at=
    return out;
  }
  // zoom / pan and slider moves: replace the URL once they settle
  const writeView = debounce(() => { if (!destroyed && stage) ctx.setRoute({ params: viewParams() }, true); }, 200);

  /**
   * Select layer l: every compare mode now shows that layer, base vs head (Diff: its diff). Only the
   * selection changes: the compare mode, sliders, Boxes, ticked layers and zoom region stay (a doc layer
   * reframes the world but keeps the region on show). A new history entry unless `push` is false.
   */
  function selectLayer(l, push = true) {
    if (!l) return;
    if (l !== focus || !solo || view !== 'layers') {
      focus = l;
      solo = true;
      setView('layers'); // also marks the row
    }
    if (push) pushRoute(false);
  }

  /** Real / Layers picked: that view, no layer selected (Diff in Layers keeps its layer). */
  function showBoard(v) {
    if (v === view && !solo) return;
    stepFrom = v === view ? focus : null;
    solo = false;
    setView(v);
  }

  /** Turn to where layer l can be seen: its side of the board, in Real if it is part of what one sees there,
   * else in Layers: alone, unless it is ticked and not covered by the others. */
  function showLayer(l) {
    if (!l) return;
    const now = () => [view, face, focus?.id, solo].join();
    const was = now();
    face = faceOf(l.id) || face;
    const hidden = view === 'real' && (!isPhysical(l) || l.side === 'inner' || l.span);
    if (hidden) view = 'layers';
    const covered = look === 'opaque' && l.side === 'inner';
    if (hidden || (view === 'layers' && (mode === 'diff' || solo || covered || !layerVisible.get(l.id)))) { focus = l; solo = true; }
    if (now() !== was) setView(view);
  }

  function updateLayerNote() {
    const t = view === 'real' ? sideNote() : layerNote(focus, mode, { bothSides, solo, version });
    layerNoteEl.hidden = !t;
    layerNoteEl.textContent = t || '';
  }

  /** Diff in Real: what differs on this side and can't be seen in the picture, or that nothing does. */
  function sideNote() {
    if (mode !== 'diff') return null;
    const { drawn, undrawn } = changedLayers();
    const some = (list) => `${list.slice(0, 6).join(', ')}${list.length > 6 ? ` and ${list.length - 6} more` : ''}`;
    if (undrawn.length) return `Changed on the ${face}, without a drawing to compare: ${some(undrawn.map((l) => l.id))}.`;
    if (drawn.length) return null;
    // a part's value, or whether it is fitted, is in no drawing
    const parts = [...new Set(allChanges.filter((c) => c.kind === 'footprint' && !c.minor && faceOf(c.layer) === face && typeof c.ref === 'string').map((c) => c.ref))];
    const elsewhere = [...layers].reverse().filter((l) => l.status && l.status !== 'unchanged' && l.refilled !== true && isPhysical(l)).map((l) => l.id);
    const refilled = layers.filter((l) => l.refilled === true && l.side === face).map((l) => l.id);
    return [parts.length || refilled.length ? `The ${face} is drawn the same in base and head.` : `The ${face} is identical in base and head: the diff shows no changes.`,
      parts.length ? `Changed parts: ${some(parts)}.` : '', refilled.length ? `Zones refilled, no visible change: ${some(refilled)}.` : '',
      elsewhere.length ? `Changed elsewhere: ${some(elsewhere)}.` : ''].filter(Boolean).join(' ');
  }

  // --- layer panel
  // the highlighted row: the selected layer, or in Diff the diffed one
  function markFocus() {
    for (const row of layerPanel.querySelectorAll('.layer-row')) {
      const on = row.dataset.layer === focus?.id && (solo || mode === 'diff');
      row.classList.toggle('focus', on);
      const name = row.querySelector('.layer-name');
      if (on && solo) name?.setAttribute('aria-current', 'true'); else name?.removeAttribute('aria-current');
    }
  }
  let allLayers = false; // also those that are neither drawn nor different
  function renderLayerPanel() {
    clear(layerPanel);
    const preset = (label, pred) => el('button', { class: 'btn small', onclick: () => { for (const l of layers) layerVisible.set(l.id, pred(l)); showTicked(); renderLayerPanel(); } }, label);
    const differs = (l) => l.status && l.status !== 'unchanged';
    const rest = (l) => !differs(l) && !layerVisible.get(l.id);
    layerPanel.append(el('div', { class: 'presets' },
      preset('All', () => true), preset('Front', (l) => l.side !== 'bottom' && l.side !== 'inner'), preset('Back', (l) => l.side !== 'top' && l.side !== 'inner'),
      preset('Copper', (l) => ['copper', 'outline', 'drill'].includes(l.kind)), preset('Changed', (l) => differs(l) || l.kind === 'outline')));
    const ul = el('ul', { class: 'layer-list' });
    layerPanel.append(ul);
    for (const l of [...layers].reverse()) {
      const id = `ly-${l.id.replace(/[^A-Za-z0-9]/g, '_')}`;
      const cb = el('input', { type: 'checkbox', id, checked: layerVisible.get(l.id) || null, 'aria-label': `show ${l.id}` });
      cb.addEventListener('change', () => { layerVisible.set(l.id, cb.checked); showTicked(); });
      const sw = el('span', { class: 'swatch' });
      sw.style.background = cssColor(layerColor(l));
      ul.append(el('li', { class: `layer-row${!allLayers && rest(l) ? ' rest' : ''}`, dataset: { layer: l.id } },
        cb, sw,
        el('button', { class: 'layer-name', title: `${l.id}: show only this layer (↑ / ↓ or [ / ] step); click again for the ticked layers`, onclick: () => { if (solo && focus === l) showTicked(); else selectLayer(l); } }, l.span ? [`${l.span[0]}-`, el('wbr'), l.span[1]] : l.id),
        l.refilled === true ? el('span', { class: 'badge status-minor', title: 'Its zones were filled again. No visible change.' }, 'refilled') : differs(l) ? badge('status', l.status) : null));
    }
    if (allLayers || layers.some(rest)) ul.after(el('button', { class: 'btn small all-layers', 'aria-expanded': String(allLayers), onclick: () => { allLayers = !allLayers; renderLayerPanel(); } }, allLayers ? 'Fewer layers' : `All ${layers.length} layers`));
    layerPanel.append(el('p', { class: 'hint' }, 'Tick the layers to show. Click a name to show only that layer (↑ / ↓ or [ / ] step), again for the ticked layers.'));
    markFocus();
  }
  /** Show the ticked layers, no layer selected. */
  function showTicked() {
    if (view === 'layers' && !solo) refresh(); else showBoard('layers');
    pushRoute();
  }

  // --- world box
  function boardBox() {
    // base and head outlines can differ (a board that grew): frame both
    const b = union([boardRect(pcb), boardRect({ board: obj(obj(pcb.board)?.base) }), boardRect({ board: obj(obj(pcb.board)?.head) })]);
    if (b) return grow(b, Math.max(2, Math.max(b.w, b.h) * 0.03));
    const u = union([...svgBoxes.values()]) || union(changeItems.map((c) => c.box).filter(Boolean));
    return u ? grow(u, 2) : { x: 0, y: 0, w: 100, h: 80 };
  }
  // The board, plus the documentation layers on show (fab notes and drawings often sit outside the
  // outline): the visible ones in the Layers view, the selected / diffed one. Board layers alone: the board.
  function worldBox() {
    const ext = [];
    if (view === 'layers' && (mode === 'diff' || solo)) ext.push(docExtent(focus || pickDiffLayer(layers, face)));
    else if (view === 'layers') for (const l of layers) if (layerVisible.get(l.id)) ext.push(docExtent(l));
    return frameBox(boardBox(), ext);
  }
  const boxKey = (b) => [b.x, b.y, b.w, b.h].map((v) => v.toFixed(3)).join(',');

  // --- content: view2d content for a side (gerber faces / layer stacks, or the SVG exports)
  // single: the selected layer alone (in the Layers view's colours), else the board view
  function layerSetFor(v, single = solo) {
    const of = (list) => list.map((l) => ({ l, path: gerberOf(l, v), svg: svgOf(l, v) }));
    if (single) return of([focus]);
    return of(view === 'layers' ? paintOrder(layers, face).filter((l) => layerVisible.get(l.id)) : sideLayers());
  }
  /** Real: the layers that make the side looked at, in paint order. */
  function sideLayers() {
    const f = faceLayers(layers, face);
    return [f.outline, f.copper, f.mask, f.silk, SHOW.paste.get() ? f.paste : null, ...f.drills].filter(Boolean);
  }
  /** Everything of this side that differs to see, whether it is switched on or not: its layers, the solder paste, the holes
   * through the board and the blind ones that begin here. {drawn, undrawn}: `undrawn` has no file to compare. */
  function changedLayers() {
    const f = faceLayers(layers, face);
    const outer = f.copper?.id;
    const all = [f.outline, f.copper, f.mask, f.silk, f.paste, ...layers.filter((l) => l.kind === 'drill' && (!l.span || l.span.includes(outer)))];
    const changed = all.filter((l) => l?.status && l.status !== 'unchanged' && l.refilled !== true);
    const has = (l) => ['base', 'head'].some((s) => (useGl ? gerberOf(l, s) : svgOf(l, s)));
    return { drawn: changed.filter(has), undrawn: changed.filter((l) => !has(l)) };
  }

  function memo(key, make) {
    if (!cache.has(key)) {
      if (cache.size > 32) cache.delete(cache.keys().next().value);
      const p = make();
      p.catch(() => cache.delete(key));
      cache.set(key, p);
    }
    return cache.get(key);
  }

  // gerber / drill text as a view2d source, null when missing or empty (e.g. an NPTH file without holes)
  const source = (path, name, drill = false) => (path
    ? fetchText(path).then((text) => (v2.isEmptySource(text, drill) ? null : { source: text, name })).catch((e) => { showNote(`Could not render: ${path} (${e.message})`); return null; })
    : Promise.resolve(null));
  // an SVG export over its viewBox: over http the URL, from disk its text (a file:// image taints canvases)
  const svgImage = (path) => (OFFLINE ? fetchText(path) : Promise.resolve(assetUrl(path)))
    .then((src) => v2.image(src, stage.frame.bounds(svgBoxes.get(path) || worldBox())));

  // The board's own picture of a version, with its parts and solder paste (Real) as far as they are switched on.
  async function makeSide(side, single = solo, parts = true) {
    const board = await makeBoard(side, single);
    if (!board || !parts || !bodies() || !hasParts(project, side)) return board;
    return [board, await memo(`parts|${side}|${face}`, () => Promise.resolve(v2.draw((ctx, job) => picture.draw(ctx, job, side, face))))];
  }

  // single (default: a layer is selected): that layer alone; null when this side has none of it, so the
  // compare pane says "not in base / head". Diff's faint underlay is always the board view.
  function makeBoard(side, single = solo) {
    if (!sides[side]) return Promise.resolve(null);
    if (single && !gerberOf(focus, side) && !svgOf(focus, side)) return Promise.resolve(null);
    if (useGl) {
      if (single || view === 'layers') {
        const set = layerSetFor(side, single).filter((x) => x.path);
        if (!set.length) return Promise.resolve(null);
        const coppers = set.filter(({ l }) => l.kind === 'copper').length;
        const alpha = (l) => (single ? 1 : layerAlpha(l, look, coppers));
        const key = `${side}|layers|${JSON.stringify(set.map(({ l, path }) => [path, layerColor(l), alpha(l)]))}`;
        return memo(key, () => Promise.all(set.map(({ l, path }) => source(path, l.id, l.kind === 'drill')))
          .then((srcs) => v2.layers(set.map(({ l }, i) => srcs[i] && { ...srcs[i], color: layerColor(l), alpha: alpha(l), kind: l.kind === 'drill' ? 'drill' : 'gerber' }).filter(Boolean))));
      }
      const f = faceLayers(layers, face);
      const paste = SHOW.paste.get();
      const paths = { outline: gerberOf(f.outline, side), copper: gerberOf(f.copper, side), mask: gerberOf(f.mask, side), silk: gerberOf(f.silk, side), paste: paste ? gerberOf(f.paste, side) : null,
        drills: f.drills.map((l) => gerberOf(l, side)).filter(Boolean) };
      if (!paths.outline && !paths.copper) return Promise.resolve(null);
      return memo(`${side}|${face}|${JSON.stringify(paths)}`, async () => {
        const [outline, copper, mask, silk, solder, ...drills] = await Promise.all([source(paths.outline, 'outline'), source(paths.copper, 'copper'),
          source(paths.mask, 'mask'), source(paths.silk, 'silk'), source(paths.paste, 'paste'), ...paths.drills.map((p) => source(p, 'drill', true))]);
        // not mirrored: the stage mirrors the bottom view itself
        return v2.face({ outline, [face]: { copper, mask, silk, paste: solder }, drills: drills.filter(Boolean) }, { side: face, palette, holes: true, clipSilk: true, paste });
      });
    }
    // SVG fallback: one image per layer, placed over its own viewBox (KiCad mm)
    const set = single || view === 'layers' ? layerSetFor(side, single) : layerSetFor(side).filter(({ l }) => l.kind !== 'mask');
    const svgs = set.filter((x) => x.svg);
    if (!svgs.length) return Promise.resolve(null);
    return memo(`${side}|svg|${svgs.map((x) => x.svg).join('|')}|${boxKey(worldBox())}`, () => Promise.all(svgs.map((x) => svgImage(x.svg))));
  }

  function showNote(t) { note.hidden = false; note.textContent = t; }

  // --- per-layer diff: the GPU layer diff of the gerbers, or the ink diff of the SVG exports
  function diffContent(layer, whole = false) {
    // whole: one of several that make the diff of a side; what they have in common is the board under them
    const box = worldBox();
    if (useGl) {
      const drill = layer.kind === 'drill';
      return memo(`diff|${layer.id}|${whole}`, () => Promise.all(['base', 'head'].map((s) => (sides[s] ? source(gerberOf(layer, s), layer.id, drill) : null)))
        .then(([b, h]) => v2.diff(b, h, { colors: GPU_DIFF_COLORS, style: { unchanged: { alpha: 0.45 } }, showUnchanged: !whole, regions: !areasOf(layer) }))); // reading the pixels back takes longer than painting them: only to count what the review has not
    }
    const one = (s) => (sides[s] && svgOf(layer, s) ? svgImage(svgOf(layer, s)) : Promise.resolve(null));
    return memo(`diff|svg|${layer.id}|${boxKey(box)}`, () => Promise.all([one('base'), one('head')])
      .then(([b, h]) => v2.inkdiff(b && { src: b.src, rect: b.rect }, h && { src: h.src, rect: h.rect }, stage.frame.bounds(box), { mode: 'ink', tol: 1 })));
  }

  // --- modes / views
  let modeToken = 0;
  let diffShown = []; // the diffs on show, [{layer, content}] (their renders report the changed areas)
  async function setMode(m) {
    const token = ++modeToken;
    let made = []; // Diff: its contents by layer
    mode = m;
    if (m !== 'single') { compareMode = m; setPreferredMode(m); } // the mode on show is the one the next view opens in
    modeBar.select(compareMode);
    markView();
    updateLayerNote();
    markFocus();
    if (!stage) return;
    loadParts();
    const box = worldBox();
    if (boxKey(box) !== boxKey(stage.box)) { stage.setBox(box); stageWrap.dataset.world = boxKey(box); } // a doc layer came or went: new frame, same region
    stageWrap.className = `stage-wrap board${m === 'side' ? ' split' : ''}${view === 'layers' ? ' dark' : ''}`;
    let content;
    // Diff: in Layers of one layer, in Real of every layer that differs on this side
    const layer = view === 'real' ? faceLayers(layers, face).copper : focus || pickDiffLayer(layers, face);
    const changed = view === 'real' ? changedLayers().drawn : [];
    const compared = changed.length ? changed : [layer].filter(Boolean);
    if (m === 'diff') {
      const [under, ...diffs] = await Promise.all([makeSide(sides.head ? 'head' : 'base', false, false), ...compared.map((l) => diffContent(l, changed.length > 0))]);
      content = { underlay: under, diff: diffs.length ? diffs : null };
      made = compared.map((l, i) => ({ layer: l, content: diffs[i] }));
    } else {
      const [base, head] = await Promise.all(['base', 'head'].map((s) => (m === 'single' && s !== version ? null : makeSide(s))));
      content = { base, head };
    }
    if (destroyed || token !== modeToken) return false;
    const top = addNet(content, m, layer);
    cmp?.destroy();
    clear(extra); clear(legendBox);
    diffShown = made;
    if (m === 'diff') {
      legendBox.append(...legend());
      // only the listed changes that can alter this layer get a box: the diff itself has to pop
      stage.setMarks(changeItems.filter((c) => c.box && compared.some((l) => c.layer === l.id || c.layers.includes(l.id))).map((c) => ({ box: c.box, cls: 'outline' })));
    } else {
      // one version alone: the change where it is in that version, none for what the version doesn't have
      const only = m === 'single' ? version : null;
      const absent = only === 'base' ? 'added' : only === 'head' ? 'removed' : null;
      stage.setMarks(changeItems.filter((c) => c.box && !(absent && c.what === absent)).map((c) => ({ box: (only && c.sides?.[only]) || c.box })));
    }
    if (top.size) legendBox.append(...netLegend(m));
    if (m !== 'diff' && bodies() && shownSides().some((s) => picture.outlines(s, face))) legendBox.append(el('span', { class: 'key no-model' }, 'Part without a 3D model'));
    if (m === 'diff') showDiffRegions();
    cmp = showCompare(stage, m, content, extra, {
      single: version === 'base' ? 'base' : 'head', top,
      labels: { base: 'base', head: 'head', diff: `diff: ${view === 'real' ? face : layer ? layer.id : '—'}` },
      onSlide: () => writeView(),
    });
    return true;
  }

  // Where the layers compared differ: as the review has counted it, in mm. An older review, or a layer it could not
  // count: the changed areas of the diff's first render (boxes in KiCad mm; they don't follow the zoom from then on).
  const diffRegions = new WeakMap();
  function onRender(e) {
    if (destroyed || !e.info?.regions || diffRegions.has(e.content)) return;
    const boxes = e.info.regions.map((q) => stage.frame.box(q));
    diffRegions.set(e.content, { count: boxes.length, boxes });
    if (diffShown.some((d) => d.content === e.content)) showDiffRegions();
  }
  let areaAt = -1; // the one gone to last
  function showDiffRegions() {
    const on = diffShown.map((d) => ({ id: d.layer.id, ...(areasOf(d.layer) || diffRegions.get(d.content)) }));
    if (!on.length || on.some((l) => l.count === undefined)) return;
    const ids = on.map((l) => l.id);
    const face1 = faceLayers(layers, face).copper?.id;
    const refills = allChanges.filter((c) => obj(c.refill)?.quiet === true && arr(c.layers).some((l) => ids.includes(l) || (view === 'real' && l === face1))).length;
    const boxes = on.flatMap((l) => l.boxes);
    const text = areasText(view === 'real' ? face : ids[0], on, { refills, names: view === 'real' });
    legendBox.querySelector('.diff-count')?.remove();
    areaAt = -1;
    if (text) {
      legendBox.append(boxes.length ? el('button', { class: 'pick diff-count', title: 'Go to the next one', onclick: () => {
        areaAt = (areaAt + 1) % boxes.length;
        stage.zoomTo(grow(boxes[areaAt], Math.max(1, Math.max(boxes[areaAt].w, boxes[areaAt].h) * 0.4)));
        stage.highlight(boxes[areaAt]);
      } }, text) : el('span', { class: 'muted diff-count' }, text));
    }
    if (!allChanges.length) { // the drawings are all that is known to differ
      for (const l of on) ctx.changes.setRegions('layout', l.id, l.boxes);
      stage.setMarks(boxes.map((b) => ({ box: b })));
    }
  }

  // The stage is made once; the other side mirrors it, in every view, and keeps the region on show
  // (view2d's world is the board frame, so the same region also across top <-> bottom).
  function buildStage() {
    const box = worldBox();
    stage = createKiprStage(v2, stageWrap, { box, origin, flip: face === 'bottom', renderer: useGl ? getRenderer : null, readout, zoomLabel: zoomLbl, boxes: boxesShown(), minRender: 4 });
    stageWrap.dataset.world = boxKey(box); // KiCad mm x,y,w,h of the frame (for tests and scripts)
    stage.onMeasure((t) => { measureOut.textContent = t; });
    stage.onTransform(() => { writeView(); hoverAt(null); });
    stage.stage.on('render', onRender);
    stage.stage.on('click', (e) => { pickAt(e); });
    stage.stage.on('move', (e) => { hoverAt(e); });
    stage.stage.on('leave', () => { hoverAt(null); });
    stage.stage.on('error', (e) => showNote(`Render failed: ${e.error?.message || e.error}`));
    return setMode(mode);
  }

  /** The controls that belong to the view on show. */
  function markView() {
    Object.assign(preferred, { view, side: face, look });
    viewBar.select(view); sideBar.select(face); lookBar.select(look);
    const real = view === 'real';
    layerCol.hidden = real;
    grid.classList.toggle('no-side', real);
    showBar.hidden = !real;
    for (const [key, box, why] of [['parts', partsBox, noParts()], ['paste', pasteBox, noPaste()]]) {
      box.input.disabled = !!why;
      box.input.checked = SHOW[key].get() && !why;
      box.el.title = why || '';
    }
  }
  function noParts() {
    if (!useGl) return 'Parts need WebGL2 and the gerbers.';
    if (!shownSides().some((s) => hasParts(project, s))) return 'No 3D models in this review.';
    return mode === 'diff' ? 'The diff compares the board without parts.' : null;
  }
  function noPaste() {
    const l = faceLayers(layers, face).paste;
    return l && shownSides().some((s) => (gerberOf(l, s) || svgOf(l, s)) && !noDeposits.has(gerberOf(l, s))) ? null : `No solder paste on the ${face}.`;
  }
  // paste files that draw nothing (a side with through-hole parts only)
  const noDeposits = new Set();
  function readPaste() {
    const files = ['top', 'bottom'].flatMap((f) => ['base', 'head'].map((s) => gerberOf(faceLayers(layers, f).paste, s))).filter(Boolean);
    for (const f of new Set(files)) fetchText(f).then((t) => { if (v2.isEmptySource(t)) { noDeposits.add(f); if (!destroyed) markView(); } }, () => {});
  }
  /** Real / Layers, the side and the layer on show are as set: draw them. */
  function setView(v) {
    view = v;
    stage?.setFlip(face === 'bottom');
    hoverAt(null);
    return setMode(mode);
  }
  function setFace(f) { if (f !== face) { face = f; setView(view); } }
  function setLook(l) { if (l !== look) { look = l; setMode(mode); } }
  /** The switches a route names. */
  function applySwitches({ show, on }) {
    if (show) for (const k of ['parts', 'paste']) if (show[k] !== SHOW[k].get()) SHOW[k].fromParams({ [k]: show[k] ? '1' : '0' });
    if (on) for (const l of layers) layerVisible.set(l.id, on === 'all' || (on === 'default' ? defaultOn(l) : on.includes(l.id)));
  }

  // --- Real: the parts, seen straight from above or below (parts2d.js), loaded when first switched on
  let picture = null;
  let pictureAsked = false;
  const bodies = () => view === 'real' && !!picture && SHOW.parts.get();
  function loadParts() {
    if (pictureAsked || noParts() || view !== 'real' || !SHOW.parts.get()) return;
    pictureAsked = true;
    partsBox.el.classList.add('loading-parts');
    partsPicture(project).then((p) => { picture = p; }, (e) => { showNote(`Could not load the parts: ${e.message || e}`); }).then(() => {
      partsBox.el.classList.remove('loading-parts');
      if (!destroyed && picture) setMode(mode);
    });
  }

  function refresh() { setMode(mode); }

  // --- the selected part or net
  const copper = createCopper(layers, fetchText);
  let found = null; // the project's parts and nets, once read
  let net = null; // the selected net's copper, once read: {id, base: [{layer, items}], head: [...]}
  let selectToken = 0;
  /** The version(s) on show. */
  const shownSides = () => (version === 'both' ? ['base', 'head'] : [version]);
  /** Layers: the ticked copper layers as they lie, the nearest first. */
  const shownCopper = () => paintOrder(layers, face).filter((l) => l.kind === 'copper' && layerVisible.get(l.id)).reverse();
  const paintOptions = (layer = solo ? focus : null) => ({ view, side: face, look, layer, visible: (l) => layerVisible.get(l.id), front: shownCopper()[0]?.id });

  /** Put the selected net's copper on top of `content`; returns those contents (compare.js dims the others). */
  function addNet(content, m, layer) {
    const top = new Set();
    if (!net) return top;
    const o = paintOptions();
    const add = (key, c) => { content[key] = [content[key], c].flat().filter(Boolean); top.add(c); };
    const kept = (key, make) => { if (!net.contents.has(key)) net.contents.set(key, make()); return net.contents.get(key); }; // the same object keeps its tiles
    if (m === 'diff') {
      const on = (s) => net[s].find((n) => n.layer.id === layer?.id)?.items || [];
      const paint = netPaint(net[net.head.length ? 'head' : 'base'], paintOptions(layer));
      if (content.diff) {
        const rest = paint.filter((p) => p.hidden); // where the net goes on, on the other layers
        if (rest.length) add('diff', kept(`diff|${face}|${layer.id}|rest`, () => netContent(v2, rest)));
        add('diff', kept(`diff|${layer.id}`, () => netDiffContent(v2, on('base'), on('head'))));
      }
      setNetNote([...paint.filter((p) => p.hidden), ...(on('base').length + on('head').length ? [{ layer, hidden: false }] : [])], layer);
      return top;
    }
    const seen = [];
    const key = JSON.stringify([o.view, o.side, o.look, o.layer?.id ?? null, o.view === 'layers' ? layers.filter(o.visible).map((l) => l.id) : null]);
    for (const s of shownSides()) {
      if (!content[s]) continue;
      const paint = netPaint(net[s], o);
      seen.push(...paint);
      add(s, kept(`${s}|${key}`, () => netContent(v2, paint)));
    }
    setNetNote(seen, o.layer);
    return top;
  }
  function setNetNote(seen, layer) {
    net.seen = seen;
    ctx.setNote?.(netNote(net.id, shownSides().flatMap((s) => net[s]), seen, { layer, version }));
  }
  /** Which layer a piece of the net is on, and what the dashes mean. */
  function netLegend(m) {
    const key = (color, text, hidden) => { const k = el('span', { class: `key net-key${hidden ? ' dashed' : ''}` }, text); k.style.setProperty('--key', color); return k; };
    const on = new Map(net.seen.map((p) => [p.layer.id, p]));
    if (view === 'real' && m !== 'diff') return [key(NET_COLORS.near, `Net on the ${face} layer`), key(NET_COLORS.far, 'Net on other layers', true)];
    const keys = [...on.values()].filter((p) => p.color).map((p) => key(p.color, p.layer.id, p.hidden)).reverse();
    const why = solo || m === 'diff' ? 'on other layers' : look === 'opaque' ? 'behind the layer in front, or not ticked' : 'not ticked';
    return [...(keys.length ? [el('span', { class: 'muted' }, 'Net:')] : []), ...keys, ...([...on.values()].some((p) => p.hidden) ? [el('span', { class: 'muted' }, `Dashed: ${why}`)] : [])];
  }

  /** Show the selection (selection.js): a part's outline or a net's copper, the rest dimmed; move to it when asked. */
  async function applySelection() {
    if (!stage || !found) return;
    const token = ++selectToken;
    const sel = selection();
    const move = takeMove();
    const entry = foundEntry(found, sel);
    if (sel?.kind === 'net') {
      if (net?.key !== selectionKey(sel)) {
        const id = entry?.id ?? sel.id;
        const [base, head] = await Promise.all(['base', 'head'].map((s) => (sides[s] ? copper.net(id, s) : [])));
        if (destroyed || token !== selectToken) return;
        net = { key: selectionKey(sel), id, base, head, contents: new Map() };
      }
      stage.setFocus(null);
      const outer = ['top', 'bottom'].filter((f) => shownSides().some((s) => net[s].some((n) => n.layer.side === f)));
      if (move && !solo && outer.length === 1 && outer[0] !== face && !shownSides().some((s) => net[s].some((n) => n.layer.side === 'inner'))) { setFace(outer[0]); pushRoute(); } // all of it is on the other side
      await setMode(mode);
      const b = netBounds(...shownSides().map((s) => net[s]));
      if (move && b && token === selectToken) stage.zoomTo(stage.frame.box(b), { pad: 0.05 });
      return;
    }
    if (net) { net = null; ctx.setNote?.(null); await setMode(mode); if (destroyed || token !== selectToken) return; }
    const at = (s) => (shownSides().includes(s) && entry?.sides[s]?.boards) || []; // a reference used twice: both
    const boxes = (s) => at(s).map((b) => b.box).filter(Boolean);
    const faces = [...at('head'), ...at('base')].map((b) => b.side);
    // a part on the other side of the board: turn it over
    if (move && faces.length && !solo && !faces.includes(face)) { setFace(faces[0]); pushRoute(); }
    stage.setFocus(faces.length ? { base: boxes('base'), head: boxes('head'), label: entry.id } : null);
    const all = union([...boxes('base'), ...boxes('head')]);
    if (move && all) stage.zoomTo(grow(all, Math.max(2, Math.max(all.w, all.h) * 0.6)));
  }
  const stopSelection = onSelection(() => { applySelection(); });
  const stopChanges = ctx.changes.on(() => { applyChange(); });

  /** What is under a point of a pane, first what a click there means (boardHits). `deep`: also what one doesn't see there. */
  async function hitsAt(e, deep = true) {
    const pane = e.side === 'swipe' ? (e.px < compareSliders().swipe * stage.stage.panes[e.pane].el.clientWidth ? 'base' : 'head') : e.side;
    const over = pane === 'base' || pane === 'head' ? [pane] : ['head', 'base']; // Diff, Onion skin: both in one picture
    const one = view === 'layers' && (solo || mode === 'diff') ? focus : null;
    const front = (one ? [one] : view === 'real' ? [faceLayers(layers, face).copper] : shownCopper()).filter((l) => l?.kind === 'copper');
    const below = deep || net ? paintOrder(copper.layers, face).reverse().filter((l) => !front.includes(l) && (view === 'real' || layerVisible.get(l.id))) : [];
    const near = view === 'real' ? [face] : one?.side === 'top' || one?.side === 'bottom' ? [one.side] : [face, face === 'top' ? 'bottom' : 'top'];
    const bodyOf = (s) => { const id = bodies() && mode !== 'diff' ? picture.at(s, face, e.x, e.y) : null; return id && { id, side: s, box: found.parts.get(id)?.sides[s]?.boards[0]?.box }; };
    const hits = await boardHits({ copper, found, side: over, layers: front, below, through: view === 'layers' && look === 'xray' && !one, world: [e.x, e.y], kicad: stage.frame.kicad(e.x, e.y),
      slack: 3 * stage.stage.mmPerPx(), faces: near, selected: net ? plainName(net.id) : null, outlined: view === 'real', body: over.map(bodyOf).find(Boolean) || null });
    if (destroyed) return [];
    return hits.map((h) => (h.kind === 'net' ? { ...h, id: netId(found, h.id) } : h));
  }

  /** A click on the board: the net of the copper there, or the part; on the same spot again: what lies below that. */
  const through = clickThrough();
  stageWrap.addEventListener('wheel', () => through.reset(), { passive: true, capture: true });
  async function pickAt(e) {
    if (!found || stage.measuring) return;
    const t = performance.now();
    const hits = await hitsAt(e);
    if (destroyed) return;
    const hit = through(hits, { x: e.event.clientX, y: e.event.clientY, at: [e.x, e.y], near: 4 * stage.stage.mmPerPx(), t, view: [e.pane, view, face, look, mode].join() }, selectionKey());
    select(hit && { kind: hit.kind, id: hit.id }, { bring: false });
  }

  // The pointer over the board: what a click there selects, outlined and named. One look at a time, the last
  // position wins (the first one on a layer reads its copper).
  let hover = null;
  let looking = false;
  async function hoverAt(e) {
    hover = e;
    if (!e) showHover(null);
    if (!e || looking || !found) return;
    looking = true;
    try {
      for (let at = null; at !== hover && hover && !destroyed;) {
        at = hover;
        await new Promise((r) => { requestAnimationFrame(r); });
        const hits = stage.measuring ? [] : await hitsAt(at, false).catch(() => []);
        if (hover && !destroyed) showHover(at, hits.length && !hits[0].hidden ? { ...hits[0], next: hits[1] } : null);
      }
    } finally { looking = false; }
  }
  function showHover(e, hit = null) {
    stage?.setHover(hit && { pane: e.pane, item: hit.item?.kind === 'zone' ? null : hit.item, box: hit.box });
    stageWrap.classList.toggle('over-item', !!hit);
    tip.hidden = !hit;
    if (!hit) return;
    tip.textContent = hitText(hit, hit.kind === 'part' ? found.parts.get(hit.id) : null, hit.side, hit.next);
    const x = stage.stage.panes[e.pane].el.offsetLeft + e.px;
    tip.style.setProperty('--x', `${Math.max(0, Math.min(x + 14, stageWrap.clientWidth - tip.offsetWidth - 4))}px`);
    tip.style.setProperty('--y', `${e.py + 18 + tip.offsetHeight > stageWrap.clientHeight ? e.py - 8 - tip.offsetHeight : e.py + 18}px`);
  }

  function toggleMeasure() {
    const on = !stage?.measuring;
    stage?.setMeasuring(on);
    measureBtn.setAttribute('aria-pressed', String(on));
    if (!on) measureOut.textContent = '';
  }

  markView();
  // --- start: view2d and the SVG viewBoxes (fallback placement), then build
  let v2 = null;
  const svgPaths = useGl ? [] : [...new Set(layers.flatMap((l) => [svgOf(l, 'base'), svgOf(l, 'head')]).filter(Boolean))];
  Promise.all([loadView2d(), ...svgPaths.map((p) => fetchText(p).then((t) => [p, parseViewBox(t)]).catch(() => [p, null]))]).then(([mod, ...pairs]) => {
    if (destroyed) return;
    v2 = mod;
    setCompareSliders({ swipe: v2.parseSlider(params.sw), opacity: v2.parseSlider(params.op) });
    svgBoxes = new Map(pairs.filter(([, v]) => v));
    renderLayerPanel();
    readPaste();
    return buildStage();
  }).then(() => {
    if (destroyed || !stage) return;
    // the deep link's change / spot / region, once the panes are there (zooms are sized to them)
    const at = parseAt(params.at);
    const z = v2.parseRegion(params.z);
    if (at) { stage.zoomTo(at); stage.highlight(at); } else applyChange();
    if (z) stage.showRegion(z); // a link / reload with a zoom region: exactly that region
    updateLayerNote();
    pushRoute(); // the URL names the whole view from the start (layer, view, mode)
    return loadFound(project).then((f) => { found = f; return destroyed ? null : applySelection(); });
  }).catch((e) => {
    if (destroyed) return;
    showNote(e.message);
  });

  return {
    destroy() { destroyed = true; writeView.cancel(); stopSelection(); stopChanges(); stopFill(); boxes.stop(); cmp?.destroy(); stage?.destroy(); },
    /** Compare, or base / head alone (version.js): the layer, view, zoom and selection stay. */
    setVersion(v) {
      version = v;
      modeBar.el.hidden = v !== 'both';
      setMode(modeOf()).then((shown) => { if (shown) { pushRoute(); applySelection(); } });
    },
    // back / forward, or a link to this view: apply what the URL says, keep what it does not mention
    onParams(p, item) {
      writeView.cancel();
      if (setCompareSliders({ swipe: view2dNow()?.parseSlider(p.sw), opacity: view2dNow()?.parseSlider(p.op) }) && stage && mode !== 'diff') setMode(mode);
      const l = item ? layers.find((x) => x.id === item) : null;
      const asked = layoutView(p, l?.id);
      const now = () => JSON.stringify([view, face, look, solo && focus?.id, ticked(), SHOW.parts.get(), SHOW.paste.get()]);
      const was = now();
      applySwitches(asked);
      face = asked.side ?? face;
      look = asked.look ?? look;
      solo = !!l; // an entry without a layer: the ticked ones
      if (l) focus = l;
      if (now() !== was || (asked.view ?? view) !== view) { setView(asked.view ?? view); renderLayerPanel(); }
      if (p.mode && p.mode !== compareMode && MODES.some(([m]) => m === p.mode)) { compareMode = p.mode; if (mode !== 'single') setMode(p.mode); }
      const at = parseAt(p.at);
      const z = view2dNow().parseRegion(p.z);
      if (!stage) return;
      if (z) { if (!view2dNow().sameRegion(z, stage.region())) stage.showRegion(z); } else if (at) { stage.zoomTo(at); stage.highlight(at); } else if (!p.change && stage.region()) stage.fit();
    },
    onKey(e) {
      if (e.key === 'f') { stage?.fit(); return true; }
      if (e.key === 'b') { toggleBoxes(); return true; }
      if (e.key === 'r') { toggleMeasure(); return true; }
      if (e.key === 'v') { showBoard(view === 'real' ? 'layers' : 'real'); pushRoute(); return true; }
      if (e.key === 's') { setFace(face === 'top' ? 'bottom' : 'top'); pushRoute(); return true; }
      if (e.key === 'x' && view === 'layers') { setLook(look === 'xray' ? 'opaque' : 'xray'); pushRoute(); return true; }
      if (e.key === 'm') {
        if (mode === 'single') return true; // one version: nothing to compare
        const i = MODES.findIndex(([m]) => m === mode);
        setMode(MODES[(i + 1) % MODES.length][0]).then((shown) => { if (shown) pushRoute(); }); pushRoute(); return true;
      }
      if (e.key === '[' || e.key === ']') {
        // in the order of the layer list (top of the stack first), wrapping around
        selectLayer(stepItem([...layers].reverse(), focus, e.key === ']' ? 1 : -1, true));
        return true;
      }
      if ((e.key === 'ArrowUp' || e.key === 'ArrowDown') && !e.shiftKey && view === 'layers') {
        // up / down the layer list, stopping at the ends; with no row highlighted, from the top / bottom
        const cur = solo || mode === 'diff' ? focus : stepFrom;
        const l = stepItem([...layers].reverse(), cur, e.key === 'ArrowDown' ? 1 : -1);
        if (l !== focus || !solo) selectLayer(l);
        layerPanel.querySelector('.layer-row.focus')?.scrollIntoView({ block: 'nearest' });
        return true;
      }
      if (e.key === 'Escape') { stage?.highlight(null); if (stage?.measuring) toggleMeasure(); return true; }
      return false;
    },
  };
}

function pick(list, want, pref) {
  if (list.some(([m]) => m === want)) return want;
  if (list.some(([m]) => m === pref)) return pref;
  return list[0][0];
}

