// Unit tests for the pure parts of the project viewer.   node --test tests/web-project/unit.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { parseHash, formatHash, TABS } from '../../web/project/js/route.js';
import {
  sortLayers, copperIndex, isDocLayer, docExtent, frameBox, faceLayers, kicadBoxToGerber, gerberPointToKicad, boardRect, gerberOrigin, boardStyle, union, grow, layerColor,
  paintOrder, layerAlpha, isPhysical, brightColor, defaultOn,
} from '../../web/project/js/board.js';
import { kicadFrame, measureText } from '../../web/project/js/stage2d.js';
// the URL's z= / sw= / op= strings are boarddd/view2d's (vendored): pinned here so old links keep working
import {
  formatRegion as formatZoom, parseRegion as parseZoom, sameRegion as sameZoom, formatSlider as sliderParam, parseSlider,
} from '../../web/vendor/boarddd/src/view2d/viewstate.js';
import {
  mergeParams, sameSize, stepItem, rememberRoute, routeFor, layerNote, sheetNote, layoutView, layoutParams,
} from '../../web/project/js/viewstate.js';
import { areasText } from '../../web/project/js/viewstate.js';
import { areasOf } from '../../web/project/js/board.js';
import { safeUrl, assetUrl, commitUrl, blobUrl, bbox, parseViewBox, cellText, parseAtParam } from '../../web/project/js/util.js';
import { matchesQuery, statusCounts, dnpWords, impedanceSideTitle, impedanceOf } from '../../web/project/js/tables.js';
import { sheetSpotHash, sheetIdOf, boardSpotOf, findingsOf, openCount, impedanceState, gridState } from '../../web/project/js/findings.js';
import { sayOf, sayText } from '../../web/project/js/say.js';
import { parseCopper, plainName, macroValue, hitCopper, itemsBox, groupItems, createCopper, sameCopper, hitsCopper, trackLines } from '../../web/project/js/copper.js';
import { buildFound, searchFound, foundEntry, onlySide, otherName, placesOf, entryDetail, missingText } from '../../web/project/js/found.js';
import { netPaint, netNote, boardHit, boardHits, clickThrough, hitText, netId } from '../../web/project/js/layoutsel.js';
import { sheetHit } from '../../web/project/js/sheetsel.js';
import { onlyVersion, versionOf, setVersion, cycleVersion, versionFromParams, versionParam, onVersion } from '../../web/project/js/version.js';
import { selection, select, takeMove, setPlace, placeNow, selectionFromParams, selectionParams, onSelection } from '../../web/project/js/selection.js';
import { faceOf, pickDiffLayer, parseAt } from '../../web/project/js/layout.js';
import { pickSheet } from '../../web/project/js/schematic.js';
import { describeChange } from '../../web/project/js/changes.js';
import { changesOf, sequence, countIn, isQuiet } from '../../web/project/js/changelist.js';
import { createReviewed, reviewKey } from '../../web/project/js/reviewed.js';
import { isShared, pullUrl, placeCode, placeText, routeIn } from '../../web/project/js/place.js';
import { summaryChips, tabCount, projectsOf, tabsOf, kindTitle } from '../../web/project/js/app.js';

// --- route ---------------------------------------------------------------------------------------

test('route: overview and unknown', () => {
  assert.deepEqual(parseHash(''), { slug: null, tab: null, item: null, params: {} });
  assert.deepEqual(parseHash('#/'), { slug: null, tab: null, item: null, params: {} });
  assert.equal(parseHash('#/whatever').slug, null);
});

test('route: project, tab, item with slashes, params', () => {
  const r = parseHash('#/p/demo/schematic/root%2Fpower?mode=diff&c=2');
  assert.deepEqual(r, { slug: 'demo', tab: 'schematic', item: 'root/power', params: { mode: 'diff', c: '2' } });
  assert.equal(parseHash('#/p/demo').tab, null);
  assert.equal(parseHash('#/p/demo/bogus/x').tab, null);
  assert.equal(parseHash('#/p/demo/bogus/x').item, null);
});

test('route: round trip', () => {
  for (const r of [
    { slug: 'a_b-1', tab: 'layout', item: 'F.Cu', params: { view: 'bottom', mode: 'swipe', c: '0' } },
    { slug: 'x', tab: 'schematic', item: 'root/sub sheet/ü', params: {} },
    { slug: 'x', tab: 'bom', item: null, params: { q: 'a&b=c #d' } },
  ]) assert.deepEqual(parseHash(formatHash(r)), r);
  assert.equal(formatHash({ slug: 'x', tab: 'bom', params: { q: '', st: null } }), '#/p/x/bom');
  assert.equal(formatHash({}), '#/');
  assert.equal(TABS.length, 6);
});

test('route: hostile input never throws and drops odd param names', () => {
  const r = parseHash('#/p/%E0%A4%A/schematic/%?<script>=1&ok=%&x y=2');
  assert.equal(r.slug, '%E0%A4%A');
  assert.equal(r.params.ok, '%');
  assert.ok(!('<script>' in r.params));
  assert.ok(!('x y' in r.params));
});

// --- board ---------------------------------------------------------------------------------------

const L = (id, kind, side, status = 'unchanged') => ({ id, kind, side, status });
const LAYERS = [L('F.SilkS', 'silk', 'top'), L('Edge.Cuts', 'outline', 'none'), L('B.Cu', 'copper', 'bottom', 'modified'),
  L('PTH', 'drill', 'none'), L('F.Cu', 'copper', 'top', 'modified'), L('In1.Cu', 'copper', 'inner'), L('F.Mask', 'mask', 'top'), L('B.SilkS', 'silk', 'bottom')];

test('board: layer stack order back -> inner -> front -> outline -> drills', () => {
  assert.deepEqual(sortLayers(LAYERS).map((l) => l.id), ['B.SilkS', 'B.Cu', 'In1.Cu', 'F.Cu', 'F.Mask', 'F.SilkS', 'Edge.Cuts', 'PTH']);
});

// a board's layers as the backend lists them (header order), for an n-layer stack
function stack(n) {
  const inner = Array.from({ length: n - 2 }, (_, i) => L(`In${i + 1}.Cu`, 'copper', 'inner'));
  return [L('F.Cu', 'copper', 'top'), ...inner, L('B.Cu', 'copper', 'bottom'), L('F.Mask', 'mask', 'top'), L('B.Mask', 'mask', 'bottom'),
    L('F.SilkS', 'silk', 'top'), L('B.SilkS', 'silk', 'bottom'), L('Edge.Cuts', 'outline', 'none')];
}
const copperOf = (ls) => ls.filter((l) => l.kind === 'copper').map((l) => l.id);
const shuffled = (ls) => [...ls].reverse().sort((a, b) => (a.id.length % 3) - (b.id.length % 3));

test('board: inner copper in physical order (4, 6, 10 and 32 layers)', () => {
  for (const n of [4, 6, 10, 32]) {
    const top = ['F.Cu', ...Array.from({ length: n - 2 }, (_, i) => `In${i + 1}.Cu`), 'B.Cu'];
    const sorted = sortLayers(shuffled(stack(n)));
    // paint order: B.Cu first, then In<n-2> ... In1, F.Cu last
    assert.deepEqual(copperOf(sorted), [...top].reverse(), `paint order, ${n} layers`);
    // the layer list shows the stack top -> bottom
    const list = [...sorted].reverse().map((l) => l.id);
    assert.deepEqual(list.filter((id) => id.endsWith('.Cu')), top, `list order, ${n} layers`);
    assert.deepEqual(list.slice(0, 3), ['Edge.Cuts', 'F.SilkS', 'F.Mask'], `list starts with the front, ${n} layers`);
    assert.deepEqual(list.slice(-2), ['B.Mask', 'B.SilkS'], `list ends with the back, ${n} layers`);
  }
  // numeric, not lexical: In10 below In9, In2 above In10
  const ten = [...sortLayers(shuffled(stack(12)))].reverse().map((l) => l.id);
  assert.ok(ten.indexOf('In9.Cu') < ten.indexOf('In10.Cu') && ten.indexOf('In2.Cu') < ten.indexOf('In10.Cu'));
  assert.deepEqual(['F.Cu', 'In1.Cu', 'In10.Cu', 'B.Cu', 'F.SilkS', 'In1.User'].map(copperIndex), [0, 1, 10, 1000, null, null]);
  const users = ['User.10', 'User.2', 'User.1', 'Dwgs.User', 'Cmts.User'].map((id) => L(id, 'user', 'none'));
  assert.deepEqual([...sortLayers(users)].reverse().map((l) => l.id), ['Cmts.User', 'Dwgs.User', 'User.1', 'User.2', 'User.10']);
});

test('board: documentation layers are framed by their own extents', () => {
  const dwgs = { id: 'Dwgs.User', kind: 'user', side: 'none', extent_mm: [210, 80, 30, 14] };
  const fab = { id: 'F.Fab', kind: 'fab', side: 'top', extent_mm: [90, 60, 5, 5] };
  const silk = { id: 'F.SilkS', kind: 'silk', side: 'top', extent_mm: [0, 0, 500, 500] };
  assert.deepEqual([dwgs, fab, silk].map(isDocLayer), [true, true, false]);
  assert.equal(docExtent(silk), null); // board layers never grow the frame
  assert.equal(docExtent({ id: 'Cmts.User', kind: 'user' }), null);
  const board = { x: 98, y: 68, w: 64, h: 44 };
  assert.deepEqual(frameBox(board, []), board);
  assert.deepEqual(frameBox(board, [null]), board);
  assert.deepEqual(frameBox(board, [docExtent(dwgs)]), { x: 98, y: 68, w: 144, h: 44 });
  assert.deepEqual(frameBox(board, [docExtent(dwgs), docExtent(fab)]), { x: 88, y: 58, w: 154, h: 54 });
});

test('board: realistic face picks that side', () => {
  const f = faceLayers(LAYERS, 'bottom');
  assert.equal(f.copper.id, 'B.Cu');
  assert.equal(f.silk.id, 'B.SilkS');
  assert.equal(f.mask, null);
  assert.equal(f.outline.id, 'Edge.Cuts');
  assert.deepEqual(f.drills.map((l) => l.id), ['PTH']);
});

test('board: KiCad <-> gerber frame (y negated, origin offset)', () => {
  assert.deepEqual(kicadBoxToGerber({ x: 100, y: 70, w: 60, h: 40 }), { minX: 100, maxX: 160, minY: -110, maxY: -70 });
  assert.deepEqual(kicadBoxToGerber({ x: 100, y: 70, w: 60, h: 40 }, [100, 110]), { minX: 0, maxX: 60, minY: 0, maxY: 40 });
  assert.deepEqual(gerberPointToKicad(118, -85), [118, 85]);
  assert.deepEqual(gerberPointToKicad(18, 25, [100, 110]), [118, 85]);
});

test('board: rect, origin, style from the contract', () => {
  const pcb = { board: { origin_mm: [87.9, 51.8], size_mm: [100.7, 80], mask_color: 'red', finish: 'HASL', gerber_origin_mm: [1, 2] } };
  assert.deepEqual(boardRect(pcb), { x: 87.9, y: 51.8, w: 100.7, h: 80 });
  assert.equal(boardRect({ board: { origin_mm: [1, 2] } }), null);
  assert.deepEqual(gerberOrigin(pcb), [1, 2]);
  assert.deepEqual(gerberOrigin({ board: {} }), [0, 0]);
  const s = boardStyle(pcb.board);
  assert.deepEqual(s.mask, [0.55, 0.06, 0.06]);
  assert.deepEqual(boardStyle({ mask_color: '#ff0000' }).mask, [1, 0, 0]);
  assert.deepEqual(boardStyle({ mask_color: 'javascript:1' }).mask, boardStyle({}).mask);
  assert.deepEqual(union([null, { x: 0, y: 0, w: 1, h: 1 }, { x: 2, y: -1, w: 1, h: 1 }]), { x: 0, y: -1, w: 3, h: 2 });
  assert.equal(union([]), null);
  assert.deepEqual(grow({ x: 1, y: 1, w: 2, h: 2 }, 1), { x: 0, y: 0, w: 4, h: 4 });
  assert.equal(layerColor({ id: 'weird', kind: 'nope' }).length, 3);
});

// --- util ----------------------------------------------------------------------------------------

test('util: URL filters', () => {
  assert.equal(safeUrl('javascript:alert(1)'), null);
  assert.equal(safeUrl(' JaVaScRiPt:alert(1)'), null);
  assert.equal(safeUrl('data:text/html,x'), null);
  assert.equal(safeUrl('https://x.y/a b'), 'https://x.y/a%20b');
  assert.equal(safeUrl('#/p/x'), '#/p/x');
  assert.equal(assetUrl('p/x/../../etc/passwd'), null);
  assert.equal(assetUrl('/etc/passwd'), null);
  assert.equal(assetUrl('p\\x'), null);
  assert.equal(assetUrl('p/x/./a'), null);
  assert.equal(assetUrl('p/x/sch/head/root/power sheet#1.svg'), 'p/x/sch/head/root/power%20sheet%231.svg');
});

test('util: forge links only for https + hex SHAs', () => {
  const repo = { url: 'https://github.com/o/r', blob: 'https://github.com/o/r/blob/{sha}/{path}' };
  assert.equal(commitUrl(repo, 'abc1234'), 'https://github.com/o/r/commit/abc1234');
  assert.equal(commitUrl(repo, 'abc"><x'), null);
  assert.equal(commitUrl({ url: 'javascript:alert(1)' }, 'abc1234'), null);
  assert.equal(commitUrl({ url: 'http://insecure/x' }, 'abc1234'), null);
  assert.equal(blobUrl(repo, 'abc1234', 'boards/a b'), 'https://github.com/o/r/blob/abc1234/boards/a%20b');
  assert.equal(blobUrl(repo, 'abc1234', '../x'), null);
  assert.equal(blobUrl({ blob: 'javascript:{sha}{path}' }, 'abc1234', 'x'), null);
});

test('util: bbox, viewBox, cellText', () => {
  assert.deepEqual(bbox([1, 2, 3, 4]), { x: 1, y: 2, w: 3, h: 4 });
  assert.equal(bbox([1, 2, -3, 4]), null);
  assert.equal(bbox([1, 2, 3]), null);
  assert.equal(bbox([1, 2, 3, '4']), null);
  assert.equal(bbox([1, 2, 3, NaN]), null);
  assert.deepEqual(parseViewBox('<svg width="297mm" viewBox="0 0 297.0022 210.0072">'), { x: 0, y: 0, w: 297.0022, h: 210.0072 });
  assert.equal(parseViewBox('<svg viewBox="0 0 0 5">'), null);
  assert.equal(cellText([1, 'a']), '1, a');
  assert.equal(cellText(null), '');
});

// --- tables / views -------------------------------------------------------------------------------

test('tables: query terms all have to match; status counts', () => {
  assert.ok(matchesQuery('R5 10k Resistor_SMD', 'r5 smd'));
  assert.ok(!matchesQuery('R5 10k', 'r5 4.7k'));
  assert.ok(matchesQuery('x', ''));
  assert.deepEqual(statusCounts([{ status: 'added' }, { status: 'added' }, {}]), { added: 2, unknown: 1 });
});

test('layout: face of a layer, diff layer choice, at= parsing', () => {
  assert.equal(faceOf('B.Cu'), 'bottom');
  assert.equal(faceOf('F.SilkS'), 'top');
  assert.equal(faceOf('In1.Cu'), null);
  assert.equal(faceOf(null), null);
  assert.equal(pickDiffLayer(LAYERS, 'bottom').id, 'B.Cu');
  assert.equal(pickDiffLayer(LAYERS, 'top').id, 'F.Cu');
  assert.equal(pickDiffLayer([L('F.Cu', 'copper', 'top')], 'top').id, 'F.Cu');
  assert.deepEqual(parseAt('135.3,91.6'), { x: 133.3, y: 89.6, w: 4, h: 4 });
  assert.equal(parseAt('1,2,3'), null);
  assert.equal(parseAt('javascript:1'), null);
});

test('board: seen from below the stack turns over, outline and holes stay on top', () => {
  const ids = (side) => paintOrder(sortLayers(LAYERS), side).map((l) => l.id);
  assert.deepEqual(ids('top'), sortLayers(LAYERS).map((l) => l.id));
  assert.deepEqual(ids('bottom').slice(-2), ['Edge.Cuts', 'PTH']);
  const copper = (side) => ids(side).filter((id) => id.endsWith('.Cu'));
  assert.deepEqual(copper('top'), ['B.Cu', 'In1.Cu', 'F.Cu']);
  assert.deepEqual(copper('bottom'), ['F.Cu', 'In1.Cu', 'B.Cu']);
  assert.equal(ids('bottom').indexOf('B.SilkS') > ids('bottom').indexOf('B.Cu'), true);
});

test('board: a blind hole lies on the layer it begins at, seen from either side', () => {
  const hole = { ...L('F.Cu-In1.Cu', 'drill', 'none'), span: ['F.Cu', 'In1.Cu'] };
  const ids = (side) => paintOrder(sortLayers([...LAYERS, hole]), side).map((l) => l.id);
  const over = (side, a, b) => ids(side).indexOf(a) > ids(side).indexOf(b);
  assert.ok(over('top', hole.id, 'F.Cu') && over('bottom', hole.id, 'In1.Cu'));
  assert.ok(over('bottom', 'B.Cu', hole.id)); // the bottom copper covers it
  assert.equal(new Set(ids('bottom')).size, LAYERS.length + 1);
  assert.equal(ids('bottom').at(-1), 'PTH');
});

test('board: opaque layers hide what is under them; the more coppers in an X-ray, the thinner each', () => {
  const cu = L('F.Cu', 'copper', 'top');
  assert.equal(layerAlpha(cu, 'opaque', 6), 1);
  const [two, four, twelve] = [2, 4, 12].map((n) => layerAlpha(cu, 'xray', n));
  assert.ok(two > four && four > twelve && twelve >= 0.3 && two < 0.8);
  assert.ok((1 - layerAlpha(cu, 'xray', 6)) ** 5 > 0.09); // five pours let through a tenth of the sixth
  assert.equal(layerAlpha(L('Edge.Cuts', 'outline', 'none'), 'xray', 2), 1);
});

test('board: what one sees of a board: no drawing layers, no blind vias; inner layers have colours of their own', () => {
  assert.deepEqual(['copper', 'mask', 'paste', 'silk', 'outline', 'drill', 'fab', 'courtyard', 'user', 'adhesive'].filter((kind) => !isPhysical({ kind })), ['fab', 'courtyard', 'user', 'adhesive']);
  const f = faceLayers([...LAYERS, L('F.Paste', 'paste', 'top'), { ...L('F.Cu-In1.Cu', 'drill', 'none'), span: ['F.Cu', 'In1.Cu'] }], 'top');
  assert.deepEqual([f.paste.id, f.drills.map((l) => l.id)], ['F.Paste', ['PTH']]);
  const inner = Array.from({ length: 12 }, (_, i) => brightColor({ id: `In${i + 1}.Cu`, kind: 'copper' }));
  assert.equal(new Set([...inner, brightColor({ id: 'F.Cu' }), brightColor({ id: 'B.Cu' })]).size, 14);
  assert.deepEqual(layerColor({ id: 'In13.Cu', kind: 'copper' }), layerColor({ id: 'In1.Cu', kind: 'copper' }));
});

test('layout: view, side and switches from the address, older ones to the nearest view', () => {
  const of = (params, item) => { const { show, on, ...v } = layoutView(params, item); return v; };
  assert.deepEqual(of({ view: 'real', side: 'bottom' }), { view: 'real', side: 'bottom', look: null });
  assert.deepEqual(of({ view: 'layers', side: 'bottom', look: 'xray' }), { view: 'layers', side: 'bottom', look: 'xray' });
  // before Real and Layers
  assert.deepEqual(of({ view: 'top' }), { view: 'real', side: 'top', look: null });
  assert.deepEqual(of({ view: 'bottom', mode: 'diff' }), { view: 'real', side: 'bottom', look: null });
  assert.deepEqual(of({ view: 'layers' }), { view: 'layers', side: 'top', look: 'opaque' });
  assert.deepEqual(of({ view: 'bottom' }, 'F.Cu'), { view: 'layers', side: 'bottom', look: 'opaque' });
  // left open: as it is
  assert.deepEqual(layoutView({ at: '1,2' }), { view: null, side: null, look: null, show: null, on: null });
  assert.deepEqual(layoutView({ view: '<b>', side: 'x', look: '' }), { view: null, side: null, look: null, show: null, on: null });
  assert.deepEqual(layoutView({ show: 'paste' }).show, { parts: false, paste: true });
  assert.deepEqual(layoutView({ show: 'none' }).show, { parts: false, paste: false });
  assert.deepEqual(['all', 'none', 'F.Cu,B.Cu', undefined].map((on) => layoutView({ view: 'layers', on }).on), ['all', [], ['F.Cu', 'B.Cu'], 'default']);
});

test('layout: the address names what is on show and reads back the same', () => {
  const on = LAYERS.filter(defaultOn).map((l) => l.id);
  const state = { view: 'real', side: 'bottom', look: 'xray', show: { parts: true, paste: true }, on };
  const of = (o) => layoutParams({ ...state, ...o }, LAYERS, defaultOn);
  assert.deepEqual(of({}), { view: 'real', side: 'bottom', show: 'parts,paste', look: null, on: null });
  assert.equal(of({ show: { parts: false, paste: false } }).show, 'none');
  assert.deepEqual(of({ view: 'layers' }), { view: 'layers', side: 'bottom', show: null, look: 'xray', on: null });
  assert.equal(of({ view: 'layers', on: LAYERS.map((l) => l.id) }).on, 'all');
  assert.equal(of({ view: 'layers', on: [] }).on, 'none');
  const some = of({ view: 'layers', on: ['PTH', 'F.Cu'] });
  assert.deepEqual(new Set(layoutView(some).on), new Set(['PTH', 'F.Cu']));
});

test('schematic: sheet choice', () => {
  const s = [{ id: 'a', status: 'unchanged' }, { id: 'b', status: 'modified' }];
  assert.equal(pickSheet(s, 'a').id, 'a');
  assert.equal(pickSheet(s, 'zz').id, 'b');
  assert.equal(pickSheet([], 'a'), null);
});

test('changes: description', () => {
  assert.deepEqual(describeChange({ kind: 'symbol', ref: 'R5', what: 'value', base: '10k', head: '4.7k' }), { title: 'R5 value', detail: '10k → 4.7k' });
  assert.deepEqual(describeChange({ kind: 'zone', layer: 'B.Cu', detail: 'GND' }), { title: 'zone', detail: 'B.Cu · GND' });
  assert.deepEqual(describeChange({ what: 'added', base: null, head: [1, 2] }), { title: 'added', detail: '∅ → [1,2]' });
});

test('app: summary chips, tab counts, project list hygiene', () => {
  const p = { checks: { drc: { new: [{}, {}], existing: [{}], head_count: 3 } }, summary: { sheets_changed: 2, layers_changed: 0, components: { added: 1, moved: 3 }, nets_changed: 'x', erc: { new: 0 }, drc: { new: 2 } },
    bom: { rows: [{ status: 'added' }, { status: 'unchanged' }, null] } };
  assert.deepEqual(summaryChips(p.summary).map(([k, v]) => `${k}${v}`), ['sch2', '+1', 'mv3', 'DRC2']);
  assert.equal(tabCount(p, 'checks'), 2);
  assert.equal(tabCount(p, 'netlist'), 0);
  assert.equal(tabCount({ summary: { nets_changed: 3 } }, 'netlist'), 3);
  const list = projectsOf({ projects: [{ slug: 'b', status: 'added' }, { slug: 'a', status: 'modified' }, { slug: 'a' }, { slug: '../x' }, { slug: '<img>' }, null, 'x'] });
  assert.deepEqual(list.map((x) => x.slug), ['a', 'b']);
  assert.deepEqual(projectsOf(null), []);
});

/** A project with one part in both files, a text, routing and a quiet refill. */
const listed = () => ({
  slug: 'demo',
  schematic: { sheets: [{ id: 'root', title: 'Main', changes: [{ kind: 'symbol', ref: 'R7', what: 'value', bbox_mm: [1, 2, 3, 4] }, { kind: 'text', bbox_mm: [9, 9, 1, 1] }, { kind: 'symbol', ref: 'C1', move_only: true }] }, { id: 'root/a', title: 'Amp', changes: [{ kind: 'text', bbox_mm: [8, 8, 1, 1] }] }] },
  pcb: { changes: [{ kind: 'footprint', ref: 'R7', layer: 'B.Cu', layers: ['B.Fab'], holes: ['PTH'], bbox_mm: [5, 6, 1, 1], head_bbox_mm: [5, 6, 1, 1] }, { kind: 'zone', layer: 'B.Cu', refill: { quiet: true } }, { kind: 'track', layer: 'F.Cu' }] },
  pcba3d: { components: [{ ref: 'R7' }, { ref: 'U1' }] }, bom: { rows: [{ refs: ['R7'], status: 'changed' }, { refs: ['C1'], status: 'unchanged' }] },
  change_list: {
    items: [{ id: 'aa', kind: 'part', ref: 'R7', say: { title: 'R7', is: [['', '10k', '4k7']] }, sch: [['root', 0]], pcb: [0] },
      { id: 'bb', kind: 'text', say: { title: 'Text' }, sch: [['root', 1], ['root/a', 0]] }, { id: 'cc', kind: 'zone', say: { title: 'GND zone' }, group: 'refill', pcb: [1] },
      { id: 'dd', kind: 'track', say: { title: '/SDA' }, group: 'track rerouted', pcb: [2] }, { id: 'ee', kind: 'part', ref: 'C1', say: { title: 'C1' }, group: 'moved', sch: [['root', 2]] }],
    groups: { 'track rerouted': { label: '1 track rerouted', quiet: false }, refill: { label: '1 zone refilled, no visible change', quiet: true }, moved: { label: '1 item moved, same connections', quiet: true } },
  },
});

test('change list: entries with their places, folded lines, and what one goes through', async () => {
  const { setSmart, resetSmart } = await import('../../web/project/js/smart.js');
  const p = listed();
  const { items, groups } = changesOf(p);
  assert.equal(changesOf(p).items, items); // read once: the same entries everywhere
  assert.deepEqual([items[0].places.schematic[0].sheet, items[0].places.schematic[0].box, items[0].places.layout[0].layer, items[0].places.layout[0].layers, items[0].places.layout[0].sides],
    ['root', { x: 1, y: 2, w: 3, h: 4 }, 'B.Cu', ['B.Fab', 'PTH'], { base: null, head: { x: 5, y: 6, w: 1, h: 1 } }]);
  assert.deepEqual(items.map((x) => x.where), ['', 'Main and 1 more', 'B.Cu', 'F.Cu', '']);
  assert.deepEqual(groups.map((g) => [g.key, isQuiet(g)]), [['track rerouted', false], ['refill', true], ['moved', true]]);
  assert.deepEqual(sequence(changesOf(p)).map((x) => x.id), ['aa', 'bb', 'dd']); // quiet ones need no look
  assert.deepEqual(['schematic', 'layout', 'pcba3d', 'bom', 'checks'].map((t) => countIn(p, t)), [2, 2, 1, 1, 0]);
  setSmart(false);
  assert.deepEqual(sequence(changesOf(p)).map((x) => x.id), ['aa', 'bb', 'dd', 'ee']); // the raw diff counts moves
  resetSmart();
});

test('change list: a layer that differs by itself has its places, and what is elsewhere is named', () => {
  const p = listed();
  const list = (more) => changesOf({ ...p, change_list: { items: [{ id: 'aa', kind: 'layer', say: { title: 'Layer F.Cu', is: [['also differs in 2 places', null, null]] }, layer: 'F.Cu', ...more }], groups: {}, elsewhere: more.elsewhere } });
  const at = (more) => list(more).items[0].places.layout.map((x) => [x.layer, x.box]);
  assert.deepEqual(at({ boxes: [[1, 2, 3, 4], [5, 6, 1, 1]] }), [['F.Cu', { x: 1, y: 2, w: 3, h: 4 }], ['F.Cu', { x: 5, y: 6, w: 1, h: 1 }]]);
  for (const boxes of [undefined, 'x', [], [null, 'x', [1, 2], ['a', 1, 1, 1]]]) assert.deepEqual(at({ boxes }), [['F.Cu', null]]);
  const label = '<img src=x onerror=alert(1)>';
  assert.deepEqual(list({ elsewhere: [{ tab: 'netlist', label: '3 nets changed' }, { tab: 'javascript:alert(1)', label }, { tab: 'checks' }, 5, null] }).elsewhere, [{ tab: 'netlist', label: '3 nets changed' }, { tab: null, label }]);
  for (const elsewhere of [undefined, 'x', 5, {}]) assert.deepEqual(list({ elsewhere }).elsewhere, []);
});

test('change list: a review without one, and hostile ones', () => {
  const old = { ...listed(), change_list: undefined };
  const { items, groups } = changesOf(old);
  assert.equal(items.length, 7);
  assert.deepEqual(groups.map((g) => g.key), ['moved']);
  assert.ok(new Set(items.map((x) => x.id)).size >= 5 && items.every((x) => /^x[0-9a-f]+$/.test(x.id)));
  for (const list of ['x', 5, [], { items: 'x' }, { items: [null, 5, 'x', {}, { id: {}, sch: [5, ['nope', 0], ['root', 99], ['root', 'x']], pcb: ['x', -1, 99], group: '__proto__', say: 5 }], groups: [null] }]) {
    const p = { ...listed(), change_list: list };
    for (const e of changesOf(p).items) assert.ok(typeof e.id === 'string' && typeof e.say.title === 'string' && Array.isArray(e.say.is) && (e.group === null || e.group === 'moved'));
    assert.ok(sequence(changesOf(p)).length >= 0);
  }
  assert.deepEqual(changesOf({}).items, []);
});

const memory = (start = {}) => { const m = new Map(Object.entries(start)); return { m, getItem: (k) => m.get(k) ?? null, setItem: (k, v) => { m.set(k, v); } }; };

test('reviewed: ticks are kept per pull request', () => {
  const review = { repo: { url: 'https://github.com/o/r' }, pr: 12, head: { ref: 'x' } };
  assert.equal(reviewKey(review), 'https://github.com/o/r|#12');
  assert.equal(reviewKey({ ...review, pr: null }), 'https://github.com/o/r|x'); // the commit is not in it: a later push keeps the ticks
  const s = memory();
  const a = createReviewed(reviewKey(review), s);
  let told = 0;
  const stop = a.on(() => { told++; });
  a.set(['demo:1', 'demo:2'], true); a.set(['demo:2'], false); stop(); a.set(['demo:3'], true);
  assert.deepEqual([a.has('demo:1'), a.has('demo:2'), told, a.kept], [true, false, 2, true]);
  assert.deepEqual([createReviewed(reviewKey(review), s).has('demo:1'), createReviewed('another', s).has('demo:1')], [true, false]);
  for (let i = 0; i < 70; i++) createReviewed(`r${i}`, s).set(['x'], true);
  assert.equal(Object.keys(JSON.parse(s.m.get('kipr.reviewed'))).length, 60); // it does not grow for ever
});

test('reviewed: a page that may not store, or holds junk, still ticks', () => {
  for (const s of [null, { getItem() { throw new Error('no'); }, setItem() { throw new Error('no'); } }, memory({ 'kipr.reviewed': '{"k":{"ids":"x"}}' }), memory({ 'kipr.reviewed': '[[' })]) {
    const a = createReviewed('k', s);
    a.set(['demo:1'], true);
    assert.ok(a.has('demo:1'));
    assert.equal(a.kept, !!s?.m);
  }
});

test('place: what is copied, and what a pasted text goes to', () => {
  assert.deepEqual([{ protocol: 'https:', hostname: 'x.github.io' }, { protocol: 'http:', hostname: '127.0.0.1' }, { protocol: 'file:' }, { protocol: 'about:' }].map(isShared), [true, false, false, false]);
  const review = { repo: { url: 'https://github.com/o/r/' }, pr: 12 };
  assert.equal(pullUrl(review), 'https://github.com/o/r/pull/12');
  for (const bad of [{ ...review, pr: '12/../x' }, { ...review, pr: 0 }, { pr: 3 }, { repo: { url: 'javascript:alert(1)' }, pr: 3 }, null]) assert.equal(pullUrl(bad), null);
  const route = { slug: 'demo', tab: 'layout', item: 'In1.Cu', params: { mode: 'side', view: 'layers', z: '1,2,3' } };
  assert.equal(placeCode(route), '#/p/demo/layout/In1.Cu?view=layers&z=1,2,3');
  assert.equal(placeCode({ ...route, params: { ...route.params, change: 'abcd', ver: 'base' } }), '#/p/demo/layout?change=abcd&ver=base');
  const text = placeText(review, { ...route, params: { change: 'abcd' } }, ['demo', 'Layout', 'R7', null]);
  assert.deepEqual(text.split('\n'), ['https://github.com/o/r/pull/12', 'demo, Layout, R7', 'To open this place, paste this line into the review: #/p/demo/layout?change=abcd']);
  const known = (slug) => slug === 'demo';
  assert.equal(routeIn(`see ${text} please`, known), '#/p/demo/layout?change=abcd');
  for (const other of ['R7', '', null, '#/p/else/layout', 'https://x.y/#/', '#/p/<img src=x>']) assert.equal(routeIn(other, known), null);
  assert.equal(routeIn('#/p/demo/javascript:alert(1)', known), '#/p/demo'); // only what a route can be
});

test('layout: a layer that was only refilled says so', () => {
  assert.equal(layerNote({ id: 'B.Cu', status: 'modified', refilled: true }, 'diff'), 'Zones of B.Cu were filled again. No visible change.');
  assert.equal(layerNote({ id: 'B.Cu', status: 'modified' }, 'diff'), null);
});

test('app: panels and boards without a schematic', () => {
  const panel = { kind: 'panel', panel: { signals: ['kikit', 'copies'], copies: 4, sources: [{ path: 'boards/a/a.kicad_pcb', copies: 4 }] },
    summary: { layers_changed: 3, panel: { fiducial: 2, mousebites: 1, bogus: 'x' } } };
  assert.deepEqual(tabsOf(panel).map(([t]) => t), ['layout', 'pcba3d', 'checks']);
  assert.equal(tabsOf(panel).at(-1)[1], 'DRC');
  assert.deepEqual(tabsOf({ kind: 'board' }).map(([t]) => t), ['layout', 'pcba3d', 'checks']);
  assert.equal(tabsOf({ kind: 'project' }).length, TABS.length);
  assert.equal(tabsOf({}).length, TABS.length); // older reviews: no kind
  assert.equal(kindTitle(panel), 'Panel: 4 × a · KiKit markers, repeated references');
  assert.equal(kindTitle({ kind: 'panel', panel: null }), 'Panel');
  assert.equal(kindTitle({ kind: 'board' }), 'Board without a schematic');
  const chips = summaryChips(panel.summary);
  assert.deepEqual(chips.map(([k, v]) => `${k}${v}`), ['pcb3', 'panel3']);
  assert.equal(chips[1][2], 'panel changes: 2 fiducials, 1 mousebite group');
});

test('findings: links to the spot on a sheet', () => {
  assert.equal(sheetSpotHash('demo', 'root/power', [198.73, 128.73, 2.54, 2.54], [200, 130]),
    '#/p/demo/schematic/root%2Fpower?at=198.73,128.73,2.54,2.54');
  assert.equal(sheetSpotHash('demo', 'root', 'junk', [200, 130]), '#/p/demo/schematic/root?at=200,130');
  assert.equal(sheetSpotHash('demo', 'root', null, ['x', 1]), '#/p/demo/schematic/root');
  assert.deepEqual(parseAtParam('198.73,128.73,2.54,2.54'), { x: 198.73, y: 128.73, w: 2.54, h: 2.54 });
  assert.deepEqual(parseAtParam('200,130'), { x: 198, y: 128, w: 4, h: 4 });
  assert.equal(parseAtParam('1,2,0,3'), null);
  assert.equal(parseAtParam('1,2,3'), null);
  assert.equal(parseAtParam('1e3,2'), null);
});

// --- findings: what is new, what is not, and what nobody knows -------------------------------------------

const V = (over) => ({ severity: 'error', type: 'clearance', description: 'd', items: [], pos_mm: [10, 20], ...over });
const PROJ = (checks, over = {}) => ({ slug: 'p', checks, schematic: { sheets: [{ id: 'root', title: 'main' }, { id: 'root/pic_sockets', title: 'Sockets' }, { id: 'root/a' }, { id: 'root/a-2' }] },
  pcb: { layers: [{ id: 'F.Cu' }, { id: 'In1.Cu' }, { id: 'B.Cu' }] }, ...over });

test('findings: an ERC finding opens its sheet at its spot', () => {
  const p = PROJ({ erc: { compared: true, head_count: 2, new: [V({ sheet: '/pic_sockets/' }), V({ sheet: '/x/', sheet_id: 'root/pic_sockets' })] } });
  for (const f of findingsOf(p).list) assert.equal(f.where.href, '#/p/p/schematic/root%2Fpic_sockets?at=10,20');
  // KiCad lists the findings of every sheet under "/": an older review that says no more doesn't say which
  assert.equal(sheetIdOf(p, { sheet: '/' }), null);
  assert.equal(sheetIdOf({ schematic: { sheets: [{ id: 'root' }] } }, { sheet: '/' }), 'root');
  const twice = findingsOf(PROJ({ erc: { new: [V({ sheet: '/', sheet_id: 'root', sheet_ids: ['root', 'root/pic_sockets'] }), V({ sheet: '/' })] } })).list;
  assert.deepEqual(twice.map((f) => f.where.text), ['sheet main or Sockets (same file)', 'sheet not known']);
  assert.equal(sheetIdOf(p, { sheet: '/gone/' }), null);
  assert.equal(sheetIdOf(p, { sheet: '/a/' }), null); // two sheets have that name
  assert.equal(sheetIdOf(p, { sheet: '/a/', sheet_id: 'root/a-2' }), 'root/a-2');
  assert.equal(findingsOf(PROJ({ erc: { new: [V({ sheet: '/gone/' })] } })).list[0].where.href, null); // no link rather than a wrong one
});

test('findings: a DRC finding opens its side, an inner layer alone, a fixed one in base', () => {
  const href = (v, state = 'new', ver = 'both') => findingsOf(PROJ({ drc: { compared: true, [state]: [V(v)] } }), ver).list[0].where.href;
  assert.equal(href({ side: 'bottom', layer: 'B.Cu' }), '#/p/p/layout?at=10,20&view=bottom');
  assert.equal(href({ side: 'top' }), '#/p/p/layout?at=10,20&view=top');
  assert.equal(href({ layer: 'In1.Cu' }), '#/p/p/layout/In1.Cu?at=10,20');
  assert.equal(href({}), '#/p/p/layout?at=10,20'); // both sides
  assert.equal(href({ items: ['Pad 1 of R7 on B.Cu', 'Track on F.Cu, length 1 mm'] }), '#/p/p/layout?at=10,20&view=bottom'); // an older review
  assert.equal(href({ side: 'bottom' }, 'fixed'), '#/p/p/layout?at=10,20&view=bottom&ver=base');
  assert.equal(href({ base_pos_mm: [11, 20] }, 'existing', 'base'), '#/p/p/layout?at=11,20');
  assert.equal(findingsOf(PROJ({ drc: { new: [V({ pos_mm: null })] } })).list[0].where, null);
  assert.deepEqual(boardSpotOf({ side: 'x', items: [5] }), { side: null, layer: null });
});

test('findings: new, existing, fixed and unknown', () => {
  const p = PROJ({
    erc: { compared: false, base_count: null, head_count: 5, new: [], fixed: [], unsorted: [V(), V()] },
    drc: { base_count: 9, head_count: 9, new: [V()], fixed: [V()] }, // an older review: the other 8 are not listed
    grid: { items: [{ change: 'moved', sheet: 'root' }, { change: 'unchanged', sheet: 'root' }] },
    impedance: { rows: [{ class: 'A', layer: 'F.Cu', flags: ['violation'], head: { within: false, nets: ['/RF'] }, base: { within: false } }] },
  });
  const all = findingsOf(p);
  assert.deepEqual(all.list.map((f) => `${f.check} ${f.state}`), ['ERC unknown', 'ERC unknown', 'DRC new', 'DRC fixed', 'Grid new', 'Grid existing', 'Impedance existing']);
  assert.deepEqual(all.unlisted, { ERC: { state: 'unknown', n: 3 }, DRC: { state: 'existing', n: 8 } });
  assert.deepEqual([all.noBase, all.missing], [['ERC'], []]);
  assert.equal(openCount(p), 7); // 2 + 3 unknown, 1 DRC, 1 grid: what was there before does not count
  assert.ok(findingsOf(p, 'base').list.every((f) => ['existing', 'fixed'].includes(f.state)));
  assert.ok(findingsOf(p, 'head').list.every((f) => f.state !== 'fixed'));
  assert.deepEqual(findingsOf(PROJ({})).missing, ['ERC', 'DRC']);
  assert.deepEqual(findingsOf(PROJ({}, { schematic: null })).missing, ['DRC']); // a panel has no ERC to miss
  assert.deepEqual(findingsOf({ slug: 'x', checks: 5 }).list, []);
});

test('findings: a worse one is new, with what base said; a result that head lost is a state of its own', () => {
  const worse = { flags: ['worse_violation'], class: 'A', layer: 'F.Cu', base: { within: false, Z: 61.3, length_out_mm: 10 }, head: { within: false, Z: 85.2, length_out_mm: 30, nets: ['/A', '/B'], nets_out: [{ net: '/B' }] } };
  const p = PROJ({
    drc: { compared: true, head_count: 1, new: [V({ description: 'actual 0.05 mm', was: 'actual 0.15 mm', base: { severity: 'warning', description: 'actual 0.15 mm', pos_mm: [1, 2] } })], existing: [], fixed: [] },
    impedance: { rows: [worse, { flags: ['no_result'], class: 'B', layer: 'F.Cu', base: { within: true, Z: 50 }, head: { within: null, error: 'no gap' } }] },
  });
  const { list } = findingsOf(p);
  assert.deepEqual(list.map((f) => [f.state, f.was]), [['new', 'actual 0.15 mm'], ['new', '61.3 Ω, 10.0 mm out of tolerance'], ['noresult', '50.0 Ω']]);
  assert.deepEqual(list[1].nets, ['/B']); // the net that is out, not all of the class
  assert.match(list[2].text, /no result in head \(no gap\)/);
  assert.equal(openCount(p), 3);
  const base = findingsOf(p, 'base').list; // base has its own words
  assert.deepEqual(base.map((f) => [f.check, f.severity, f.text, f.was]).slice(0, 1), [['DRC', 'warning', 'actual 0.15 mm', '']]);
  assert.deepEqual(base.map((f) => f.state), ['existing', 'existing']);
  // an older review only has the figures
  const old = (b, h) => impedanceState({ flags: ['violation'], base: { within: false, ...b }, head: { within: false, ...h } });
  assert.equal(old({ worst_deviation_pct: 20 }, { worst_deviation_pct: -30 }), 'new');
  assert.equal(old({ length_out_mm: 3 }, { length_out_mm: 9 }), 'new');
  assert.equal(old({ nets: ['a'] }, { nets: ['a', 'b'] }), 'new');
  assert.equal(old({ worst_deviation_pct: 20, nets: ['a'] }, { worst_deviation_pct: 20, nets: ['a'] }), 'existing');
  assert.equal(impedanceState({ flags: [], base: { within: true }, head: { within: null } }), 'noresult');
});

test('findings: why one is not called existing, and where base has an existing one', () => {
  const z = (flags, why, head = {}) => ({ flags, why, class: 'A', layer: 'F.Cu', base: { within: false, Z: 61.3, length_out_mm: 10 }, head: { within: false, Z: 61.3, nets_out: [], ...head } });
  const p = PROJ({
    drc: {
      compared: true, head_count: 5, fixed: [], new: ['worse', 'changed', 'unsure', undefined].map((why) => V({ was: 'x', why })).concat(V({ why: 'constructor', was: 'x' })),
      existing: [V({ pos_mm: [1, 2], base_pos_mm: [1, 42] }), V({ pos_mm: [1, 2], base_pos_mm: [1, 2.5] }), V({ base_pos_mm: 'x' })],
    },
    impedance: { rows: [z(['worse_violation'], 'net'), z(['violation', 'no_result'], null, { segments: [{}, { error: 'too thin' }] }), z(['worse_violation', 'no_result'], 'worse')] },
  });
  const { list } = findingsOf(p);
  assert.deepEqual(list.filter((f) => f.state === 'new').map((f) => f.why), ['worse', 'changed', 'unsure', 'worse', 'worse', 'net', 'worse']);
  assert.deepEqual(list.filter((f) => f.state === 'existing').map((f) => f.away), [40, 0.5, 0]);
  assert.deepEqual(list.filter((f) => f.state === 'noresult').map((f) => f.text), ['on F.Cu: no result in head for a part of it (too thin)']);
});

test('findings: impedance and grid are only new when base was looked at', () => {
  const out = { within: false };
  assert.equal(impedanceState({ flags: ['new_violation'], head: out, base: null }), 'new');
  assert.equal(impedanceState({ flags: ['new_violation'], head: out, base: { within: true } }), 'new');
  assert.equal(impedanceState({ flags: ['new_violation'], head: out, base: { within: null } }), 'unknown');
  assert.equal(impedanceState({ flags: ['unsorted_violation'], head: out }), 'unknown');
  assert.equal(impedanceState({ flags: ['violation'], head: out }), 'existing');
  assert.equal(impedanceState({ flags: ['fixed'], head: { within: true } }), 'fixed');
  assert.equal(impedanceState({ flags: ['width_change'], head: { within: true } }), null);
  assert.deepEqual([gridState({}, { change: 'added' }), gridState({}, { change: 'unchanged' }), gridState({ compared: false }, { change: 'added' })], ['new', 'existing', 'unknown']);
});

// --- the words of a change --------------------------------------------------------------------------------

test('say: the backend\'s words, wrong types dropped; an older entry has none', () => {
  const s = sayOf({ say: { title: 'R7', is: [['', '10K DNP', '4.7K'], ['footprint', 'A', 'B'], ['moved', null, null], 'x', [1, 2, 3], ['a']], lines: [['+', 'l'], ['*', 'x'], ['-', null]], note: 5, more_lines: -1 } });
  assert.equal(sayText(s), 'R7 10K DNP → 4.7K, footprint A → B, moved, + l');
  assert.deepEqual([s.note, s.moreLines, s.fields], ['', 0, []]);
  assert.equal(sayText(sayOf({ say: { title: 'C1', is: [['added', null, '1u']] } })), 'C1 added 1u');
  for (const c of [null, {}, { say: 'x' }, { say: { title: 3 } }]) assert.equal(sayOf(c), null);
  assert.deepEqual(Object.keys(describeChange({ say: { title: 'R1' }, layer: 'B.Cu' })), ['title', 'detail', 'say', 'where']);
});

test('BOM: DNP in words', () => {
  assert.deepEqual(dnpWords({ base: { dnp: true }, head: { dnp: false } }), ['DNP', 'populated']);
  assert.deepEqual(dnpWords({ base: { dnp: false }, head: { dnp: true } }), ['populated', 'DNP']);
  assert.deepEqual(dnpWords({ base: { dnp: true }, head: { dnp: true } }), ['DNP', 'DNP']);
  assert.deepEqual(dnpWords({ base: null, head: { dnp: true } }), ['', 'DNP']);
  assert.deepEqual(dnpWords({ base: {}, head: {} }), ['', '']);
});

// --- boxes toggle --------------------------------------------------------------------------------------

test('boxes: default shown, toggle remembered, deep link wins without being remembered', async () => {
  const { boxesShown, setBoxesShown, toggleBoxes, boxesFromParams, boxesParam, onBoxes, resetBoxes } = await import('../../web/project/js/boxes.js');
  const store = new Map();
  globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)) };
  try {
    resetBoxes();
    assert.equal(boxesShown(), true);
    assert.equal(boxesParam(), null);
    const seen = [];
    onBoxes((on) => seen.push(on));
    toggleBoxes();
    assert.equal(boxesShown(), false);
    assert.equal(boxesParam(), '0');
    assert.equal(store.get('kipr.boxes'), '0');
    resetBoxes(); // a new page load
    assert.equal(boxesShown(), false);
    assert.equal(boxesFromParams({ boxes: '1' }), true); // a link with boxes=1
    assert.equal(store.get('kipr.boxes'), '0', 'a link does not change the remembered choice');
    assert.equal(boxesFromParams({}), true, 'no param: keep the current choice');
    assert.deepEqual(seen, [false]);
    // storage that throws (private mode, blocked site data): still works, just not remembered
    globalThis.localStorage = { getItem() { throw new Error('denied'); }, setItem() { throw new Error('denied'); } };
    resetBoxes();
    assert.equal(boxesShown(), true);
    setBoxesShown(false);
    assert.equal(boxesShown(), false);
  } finally {
    delete globalThis.localStorage;
    resetBoxes();
  }
});

// --- smart schematic diff (smart.js) ------------------------------------------------------------------

test('smart: default on, remembered, smart=0 deep link; counts and changed sheets follow the mode', async () => {
  const { smartOn, toggleSmart, smartFromParams, smartParam, resetSmart, sheetCounts, sheetsChanged, onlyMoved } = await import('../../web/project/js/smart.js');
  const store = new Map();
  globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)) };
  try {
    resetSmart();
    assert.equal(smartOn(), true);
    assert.equal(smartParam(), null);
    toggleSmart();
    assert.equal(smartOn(), false);
    assert.equal(smartParam(), '0');
    assert.equal(store.get('kipr.schSmart'), '0');
    resetSmart();
    assert.equal(smartFromParams({ smart: '1' }), true);
    assert.equal(store.get('kipr.schSmart'), '0', 'a link does not change the remembered choice');
  } finally {
    delete globalThis.localStorage;
    resetSmart();
  }
  const sheet = { changes: [{ what: 'moved', move_only: true }, { what: 'rerouted', move_only: true }, { what: 'value' }, { what: 'modified', minor: true }, null] };
  assert.deepEqual(sheetCounts(sheet, true), { changed: 1, minor: 1, moved: 2 });
  assert.deepEqual(sheetCounts(sheet, false), { changed: 3, minor: 1, moved: 0 });
  assert.deepEqual(sheetCounts({}, true), { changed: 0, minor: 0, moved: 0 });
  assert.equal(sheetsChanged({ sheets_changed: 2, sheets_moved: 1 }, true), 2);
  assert.equal(sheetsChanged({ sheets_changed: 2, sheets_moved: 1 }, false), 3);
  assert.equal(sheetsChanged({ sheets_changed: 2 }, false), 2);
  // ink diff regions inside the moved items and away from real changes are not counted
  const q = { boxes: [{ x: 0, y: 0, w: 50, h: 50 }, { x: 50, y: 0, w: 20, h: 20 }], holes: [{ x: 30, y: 30, w: 5, h: 5 }] };
  assert.equal(onlyMoved({ x: 5, y: 5, w: 10, h: 10 }, q), true);
  assert.equal(onlyMoved({ x: 40, y: 5, w: 20, h: 10 }, q), true, 'spans two quiet boxes');
  assert.equal(onlyMoved({ x: 28, y: 28, w: 4, h: 4 }, q), false, 'over a real change');
  assert.equal(onlyMoved({ x: 45, y: 40, w: 20, h: 5 }, q), false, 'sticks out');
  assert.equal(onlyMoved({ x: 5, y: 5, w: 1, h: 1 }, { boxes: [] }), false);
});

// --- view state kept across layer / sheet / tab changes (viewstate.js) ----------------------------

test('viewstate: mergeParams keeps what a view does not name, null removes', () => {
  const cur = { view: 'top', mode: 'swipe', c: '2', z: '120,80,30', sw: '0.3', boxes: '0' };
  // a layer change names only the layer-related keys: mode, slider, zoom, boxes stay
  assert.deepEqual(mergeParams(cur, { view: 'top', mode: 'swipe', c: null }), { view: 'top', mode: 'swipe', z: '120,80,30', sw: '0.3', boxes: '0' });
  assert.deepEqual(mergeParams(cur, { z: null, at: undefined, q: '' }), { view: 'top', mode: 'swipe', c: '2', sw: '0.3', boxes: '0' });
  assert.deepEqual(mergeParams(null, { a: 1 }), { a: 1 });
  assert.deepEqual(mergeParams({ a: '1' }, null), { a: '1' });
  assert.deepEqual(cur.c, '2', 'input not mutated');
});

test('viewstate: zoom region in the URL round trips', () => {
  for (const r of [{ cx: 124.76, cy: 88.68, w: 7.027 }, { cx: -10.5, cy: 0, w: 300 }, { cx: 1.2345, cy: 2.3456, w: 0.5 }]) {
    const back = parseZoom(formatZoom(r));
    assert.ok(sameZoom(back, r), `${JSON.stringify(r)} -> ${formatZoom(r)}`);
  }
  assert.equal(formatZoom(null), null);
  assert.equal(formatZoom({ cx: 1, cy: 2, w: 0 }), null);
  assert.equal(formatZoom({ cx: NaN, cy: 2, w: 3 }), null);
  for (const bad of ['', '1,2', '1,2,3,4', 'a,b,c', '1,2,-3', '1,2,0', '1,2,1e9', undefined, 5]) assert.equal(parseZoom(bad), null, String(bad));
  assert.ok(sameZoom(null, null));
  assert.ok(!sameZoom(null, { cx: 0, cy: 0, w: 1 }));
  assert.ok(!sameZoom({ cx: 0, cy: 0, w: 10 }, { cx: 0.5, cy: 0, w: 10 }));
});

test('viewstate: sliders in the URL (only the one on show; absent keeps the current value)', () => {
  assert.equal(sliderParam(0.5), '0.5');
  assert.equal(sliderParam(0.3, false), null);
  assert.equal(sliderParam(0.3), '0.3');
  assert.equal(sliderParam(0.12345), '0.123');
  assert.equal(sliderParam(1.5), '1');
  assert.equal(parseSlider('0.3'), 0.3);
  assert.equal(parseSlider('0'), 0);
  for (const bad of [undefined, '', 'x', '-0.1', '1.1']) assert.equal(parseSlider(bad), null, String(bad));
  assert.equal(parseSlider(sliderParam(0.7)), 0.7);
});

test('viewstate: stepping through layers / sheets', () => {
  const l = ['a', 'b', 'c'];
  assert.equal(stepItem(l, 'a', 1), 'b');
  assert.equal(stepItem(l, 'c', 1), 'c'); // stops at the end
  assert.equal(stepItem(l, 'a', -1), 'a');
  assert.equal(stepItem(l, 'c', 1, true), 'a'); // wraps
  assert.equal(stepItem(l, 'a', -1, true), 'c');
  assert.equal(stepItem(l, 'zz', 1), 'a');
  assert.equal(stepItem(l, 'zz', -1), 'c');
  assert.equal(stepItem([], 'a', 1), null);
});

test('viewstate: sheet zoom kept only for the same paper size', () => {
  assert.ok(sameSize({ w: 297, h: 210 }, { w: 297.2, h: 210 }));
  assert.ok(!sameSize({ w: 297, h: 210 }, { w: 420, h: 297 }));
  assert.ok(!sameSize(null, { w: 1, h: 1 }));
});

test('viewstate: each tab remembers its route (not boxes / at)', () => {
  const mem = new Map();
  rememberRoute(mem, { slug: 'a', tab: 'layout', item: 'B.Cu', params: { mode: 'diff', z: '1,2,3', boxes: '0', at: '4,5' } });
  rememberRoute(mem, { slug: 'a', tab: 'schematic', item: 'root/power', params: { mode: 'swipe', sw: '0.3' } });
  rememberRoute(mem, { slug: null, tab: null, item: null, params: {} }); // overview: nothing
  assert.deepEqual(routeFor(mem, 'a', 'layout'), { slug: 'a', tab: 'layout', item: 'B.Cu', params: { mode: 'diff', z: '1,2,3' } });
  assert.deepEqual(routeFor(mem, 'a', 'schematic').params, { mode: 'swipe', sw: '0.3' });
  assert.deepEqual(routeFor(mem, 'b', 'layout'), { slug: 'b', tab: 'layout', item: null, params: {} });
  assert.equal(formatHash(routeFor(mem, 'a', 'layout')), '#/p/a/layout/B.Cu?mode=diff&z=1,2,3');
  // the copy is the caller's: changing it does not change the memory
  routeFor(mem, 'a', 'layout').params.mode = 'side';
  assert.equal(routeFor(mem, 'a', 'layout').params.mode, 'diff');
  assert.equal(mem.size, 2);
});

test('viewstate: notes when the kept mode does not fit the layer / sheet', () => {
  const L = (status) => ({ id: 'In1.Cu', status });
  assert.equal(layerNote(L('modified'), 'diff'), null);
  assert.match(layerNote(L('unchanged'), 'diff'), /identical/);
  assert.match(layerNote(L('added'), 'diff'), /only in head/);
  assert.match(layerNote(L('removed'), 'diff'), /only in base/);
  assert.equal(layerNote(L('added'), 'diff', { bothSides: false }), null); // an added project: every layer is
  assert.match(layerNote(L('unchanged'), 'diff', { solo: false }), /identical/); // Diff always shows one layer
  // a selected layer in the other modes: base vs head of that layer
  assert.equal(layerNote(L('modified'), 'swipe'), null);
  assert.match(layerNote(L('unchanged'), 'side'), /^In1\.Cu is identical in base and head\.$/);
  assert.match(layerNote(L('added'), 'swipe'), /only in head: the base side is empty/);
  assert.match(layerNote(L('removed'), 'onion'), /only in base: the head side is empty/);
  // no layer selected: the board view, nothing to say
  assert.equal(layerNote(L('unchanged'), 'side', { solo: false }), null);
  assert.equal(layerNote(null, 'diff'), null);
  const S = (status) => ({ id: 'root', status });
  assert.equal(sheetNote(S('modified'), 'diff'), null);
  assert.match(sheetNote(S('unchanged'), 'diff'), /identical/);
  assert.equal(sheetNote(S('unchanged'), 'side'), null);
  assert.match(sheetNote(S('added'), 'side', { hasBase: false }), /only in head.*base side is empty/);
  assert.match(sheetNote(S('removed'), 'diff', { hasHead: false }), /only in base.*removed/);
  assert.equal(sheetNote(S('added'), 'single', { hasBase: false, bothSides: false }), null);
});

// --- KiCad frame <-> view2d world (stage2d.js) ------------------------------------------------------

test('stage2d: KiCad mm (y down) <-> view2d world (y up, from the gerber origin), boxes and regions', () => {
  const f = kicadFrame([100, 50]);
  assert.deepEqual(f.point(110, 60), [10, -10]);
  assert.deepEqual(f.kicad(...f.point(123.4, -7.5)), [123.4, -7.5]);
  const b = { x: 120, y: 40, w: 30, h: 20 };
  assert.deepEqual(f.bounds(b), { minX: 20, maxX: 50, minY: -10, maxY: 10 });
  assert.deepEqual(f.box(f.bounds(b)), b);
  const r = { cx: 124.76, cy: 88.68, w: 7.027 };
  assert.deepEqual(f.toKicad(f.toWorld(r)), r);
  assert.equal(f.toWorld(null), null);
  // the schematic: no origin, y negated
  assert.deepEqual(kicadFrame().bounds({ x: 0, y: 0, w: 297, h: 210 }), { minX: 0, maxX: 297, minY: -210, maxY: 0 });
});

test('stage2d: measure readout in KiCad mm', () => {
  assert.equal(measureText([], true), 'click two points');
  assert.equal(measureText([], false), '');
  assert.equal(measureText([{ x: 0, y: 0 }, { x: 3, y: 4 }], true), 'Δx 3.000  Δy 4.000  d 5.000 mm');
});


test('viewer.css carries view2d STAGE_CSS verbatim (the CSP refuses the <style> view2d would inject)', async () => {
  const { STAGE_CSS } = await import('../../web/vendor/boarddd/src/view2d/stage.js');
  const css = (await import('node:fs')).readFileSync(new URL('../../web/project/viewer.css', import.meta.url), 'utf8');
  assert.ok(css.includes(STAGE_CSS.trim()), 'viewer.css: paste the vendored STAGE_CSS between the STAGE_CSS markers');
});

test('impedance row tooltip: inputs, widths, notes; missing side', () => {
  const t = impedanceSideTitle('head', { structure: 'coplanar_grounded', model: 'cpwg', nets: ['/RF'], length_mm: 41.25,
    widths: [{ width: 0.26, length_mm: 40 }, { width: 0.2, length_mm: 1.25 }], coplanar_gap: 0.15,
    params: { w: 0.26, h: 0.2104, er: 4.4 }, validity: ['w/h = 9 is outside'], notes: ['coplanar with a plane below'], error: null });
  assert.match(t, /^head: coplanar_grounded \(cpwg\), 1 net\(s\), 41\.3 of 41\.3 mm controlled/);
  assert.match(t, /widths: 0\.26 mm × 40\.0 mm, 0\.2 mm × 1\.3 mm/);
  assert.match(t, /coplanar gap: 0\.15 mm\ninputs: w 0\.26, h 0\.2104, er 4\.4\n⚠ w\/h = 9 is outside\n· coplanar with a plane below$/);
  assert.equal(impedanceSideTitle('base', null), 'base: —');
});

test('impedance row tooltip: field solver, every width group, left-out stubs', () => {
  const t = impedanceSideTitle('head', { structure: 'coplanar_grounded', model: 'cpwg', nets: ['/RF'], length_mm: 34.87,
    routed_mm: 41.5, solver: 'field', error_pct: 0.426, Z_closedform: 51.17,
    segments: [{ width: 0.26, gap: null, length_mm: 32, Z: 51.01, deviation_pct: 2.03, within: true },
      { width: 0.18, gap: null, length_mm: 2.87, Z: 58.9, deviation_pct: 17.8, within: false }, { width: 0.3, error: 'x' }],
    excluded: [{ width: 0.8, reason: 'launch', length_mm: 4.76 }], widths: [{ width: 0.26, length_mm: 40 }] });
  assert.match(t, /34\.9 of 41\.5 mm controlled\nsolver: field \(error estimate ±0\.43 %\), closed form 51\.2 Ω/);
  assert.match(t, /✓ 0\.26 mm × 32\.0 mm: 51\.0 Ω \(\+2\.0 %\)\n✗ 0\.18 mm × 2\.9 mm: 58\.9 Ω \(\+17\.8 %\)\n· 0\.3 mm × – mm: no Z: x/);
  assert.match(t, /left out: 0\.8 mm × 4\.8 mm launch/);
  assert.doesNotMatch(t, /widths:/);  // the groups replace the plain width list
});

// --- one version ---------------------------------------------------------------------------------

test('version: one choice, in the URL, a project with one version keeps to it', () => {
  const seen = [];
  const stop = onVersion((v) => seen.push(v));
  assert.equal(versionOf({ status: 'modified' }), 'both');
  assert.equal(versionParam(), null);
  versionFromParams({ ver: 'base' });
  versionFromParams({}); // absent: kept
  versionFromParams({ ver: '<img>' }); // unknown: kept
  assert.equal(versionOf({ status: 'modified' }), 'base');
  assert.equal(versionParam(), 'base');
  assert.equal(onlyVersion({ status: 'added' }), 'head');
  assert.equal(versionOf({ status: 'added' }), 'head');
  assert.equal(versionOf({ status: 'removed' }), 'base');
  cycleVersion(); cycleVersion();
  assert.deepEqual(seen, ['base', 'head', 'both']);
  setVersion('both'); // no change, nobody told
  assert.equal(seen.length, 3);
  stop();
});

test('version: notes for a layer or sheet the version on show does not have', () => {
  const added = { id: 'In1.Cu', status: 'added' };
  assert.equal(layerNote(added, 'single', { version: 'base' }), 'In1.Cu is only in head.');
  assert.equal(layerNote(added, 'single', { version: 'head' }), null);
  assert.equal(layerNote({ id: 'F.Cu', status: 'unchanged' }, 'single', { version: 'head' }), null);
  assert.equal(sheetNote({ status: 'added' }, 'single', { hasBase: false, version: 'base' }), 'This sheet is only in head (added).');
  assert.equal(sheetNote({ status: 'added' }, 'single', { hasBase: false, version: 'head' }), null);
});

test('impedance of one version: its own numbers only', () => {
  const z = { rows: [{ class: 'A', base: { Z: 50, within: true }, head: { Z: 70, within: false }, flags: ['new_violation'], severity: 'bad' }, { class: 'B', base: null, head: { Z: 50, within: true } }], stackup_changes: [{}] };
  const b = impedanceOf(z, 'base');
  assert.deepEqual(b.rows.map((r) => [r.class, r.base, r.head.Z, r.severity, r.flags]), [['A', null, 50, 'ok', []]]);
  assert.deepEqual(impedanceOf(z, 'head').count, { rows: 2, violations: 1, new_violations: 0 });
  assert.deepEqual(b.stackup_changes, []);
});

// --- copper by net -------------------------------------------------------------------------------

// written the way KiCad 10 does (Gerber X2 object attributes)
const COPPER = `%TF.FileFunction,Copper,L1,Top*%
%FSLAX46Y46*%
G04 comment X1Y1D03*
%MOMM*%
%LPD*%
G01*
%AMRoundRect*
0 Rectangle with rounded corners*
0 $1 Rounding radius*
4,1,4,$2,$3,$4,$5,$6,$7,$8,$9,$2,$3,0*
1,1,$1+$1,$2,$3*
1,1,$1+$1,$4,$5*
1,1,$1+$1,$6,$7*
1,1,$1+$1,$8,$9*
20,1,$1+$1,$2,$3,$4,$5,0*%
%TA.AperFunction,SMDPad,CuDef*%
%ADD10RoundRect,0.250000X-0.500000X-0.250000X0.500000X-0.250000X0.500000X0.250000X-0.500000X0.250000X0*%
%TD*%
%ADD11O,2.000000X1.000000*%
%TA.AperFunction,ViaPad*%
%ADD12C,0.800000*%
%TD*%
%TA.AperFunction,Conductor*%
%ADD13C,0.200000*%
%TD*%
D10*
%TO.P,R1,1*%
%TO.N,/VPP{slash}MCLR*%
X10000000Y-20000000D03*
D11*
%TO.P,R1,2*%
%TO.N,Net-(U1-\\u002AINT)*%
X14000000Y-20000000D03*
%TD*%
D12*
%TO.N,GND*%
X20000000Y-20000000D03*
D13*
%TO.N,GND*%
X20000000Y-20000000D02*
X25000000Y-20000000D01*
X25000000Y-25000000D01*
%TD*%
%TO.N,N/C*%
X0Y0D02*
X1000000Y0D01*
%TD*%
%TA.AperFunction,Conductor*%
%TO.N,GND*%
G36*
X0Y-30000000D02*
G01*
X30000000Y-30000000D01*
X30000000Y-40000000D01*
X0Y-40000000D01*
X0Y-30000000D01*
G37*
%TD*%
M02*
`;

test('copper: net, part and pin of every pad, via, track and zone in a KiCad gerber', () => {
  const items = parseCopper(COPPER);
  assert.deepEqual(items.map((i) => [i.kind, i.net, i.ref, i.pin]), [
    ['pad', '/VPP/MCLR', 'R1', '1'], ['pad', 'Net-(U1-*INT)', 'R1', '2'], ['via', 'GND', '', ''], ['track', 'GND', '', ''],
    ['track', '', '', ''], ['zone', 'GND', '', '']]);
  const [pad, oval, via, track, , zone] = items;
  assert.deepEqual(pad.box.map((v) => +v.toFixed(3)), [9.25, -20.5, 10.75, -19.5]); // the macro: 1 x 0.5 mm grown by its 0.25 mm corners
  assert.deepEqual(oval.box, [13, -20.5, 15, -19.5]);
  assert.deepEqual(via.box, [19.6, -20.4, 20.4, -19.6]);
  assert.deepEqual(track.pts, [20, -20, 25, -20, 25, -25]);
  assert.equal(track.width, 0.2);
  assert.deepEqual(zone.box, [0, -40, 30, -30]);
  assert.deepEqual([...groupItems(items, 'net').keys()], ['/VPP/MCLR', 'Net-(U1-*INT)', 'GND']);
  assert.deepEqual(itemsBox(items.filter((i) => i.net === 'GND')), [0, -40, 30, -19.6]);
  assert.equal(itemsBox([]), null);
});

test('copper: arcs, inches, clear objects, broken files', () => {
  const arc = parseCopper('%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.2*%\nD10*\n%TO.N,A*%\nX1000000Y0D02*\nG75*\nG03*\nX0Y1000000I-1000000J0D01*\nM02*\n')[0];
  assert.ok(arc.pts.length > 10);
  for (let i = 0; i < arc.pts.length; i += 2) assert.ok(Math.abs(Math.hypot(arc.pts[i], arc.pts[i + 1]) - 1) < 1e-6);
  const inch = parseCopper('%FSLAX24Y24*%\n%MOIN*%\n%ADD10C,0.1*%\nD10*\n%TO.N,A*%\nX10000Y0D03*\n')[0];
  assert.ok(Math.abs(inch.x - 25.4) < 1e-9 && Math.abs(inch.box[2] - 26.67) < 1e-9);
  assert.equal(parseCopper('%FSLAX46Y46*%\n%ADD10C,1*%\nD10*\n%LPC*%\nX0Y0D03*\n').length, 0);
  for (const bad of ['', '%', '%AM', 'D10*X1Y1D03*', '%ADD10Nope,1*%\nD10*\nX1Y1D03*', 'G36*X1D01*G37*']) assert.doesNotThrow(() => parseCopper(bad));
});

test('copper: names and macro expressions', () => {
  assert.equal(plainName('/VPP{slash}MCLR'), '/VPP/MCLR');
  assert.equal(plainName('~{RESET}'), '~{RESET}'); // an overbar, not an escape
  assert.equal(plainName('a\\u002Cb'), 'a,b');
  assert.equal(macroValue('$1+$1', [0, 0.25]), 0.5);
  assert.equal(macroValue('-($2-1)x2/4', [0, 0, 3]), -1);
  assert.equal(macroValue('$9', [0]), 0);
});

test('copper: a click hits a pad or via, then a track, then the zone', () => {
  const items = parseCopper(COPPER);
  assert.equal(hitCopper(items, 14.9, -20).net, 'Net-(U1-*INT)');
  assert.equal(hitCopper(items, 14.99, -20.45), null); // outside the oval's round end
  assert.equal(hitCopper(items, 22, -20.05).kind, 'track');
  assert.equal(hitCopper(items, 22, -20.3), null);
  assert.equal(hitCopper(items, 22, -20.3, 0.25).kind, 'track');
  assert.equal(hitCopper(items, 20.2, -20).kind, 'via');
  assert.equal(hitCopper(items, 5, -35).kind, 'zone');
  assert.equal(hitCopper(items, 0.5, 0), null); // copper without a net
});

const CU = [{ id: 'F.Cu', kind: 'copper', side: 'top', status: 'modified', base: { gerber: 'b/F' }, head: { gerber: 'h/F' } },
  { id: 'In1.Cu', kind: 'copper', side: 'inner', status: 'unchanged', base: { gerber: 'b/I' }, head: { gerber: 'h/I' } },
  { id: 'B.Cu', kind: 'copper', side: 'bottom', status: 'added', base: null, head: { gerber: 'h/B' } }, { id: 'F.Mask', kind: 'mask' }];

// the same export a day and a revision later: only the header's dates differ
const LATER = COPPER.replace('%TF.FileFunction', '%TF.CreationDate,2026-01-02T00:00:00+00:00*%\n%TF.ProjectId,x,y,B*%\n%TF.FileFunction').replace('G04 comment X1Y1D03*', 'G04 Created by KiCad date 2026-01-02*');

test('copper: every version has its own; a file that is the same in both is parsed once', async () => {
  const c = createCopper(CU, async (p) => (p.startsWith('h/') ? LATER : COPPER));
  assert.deepEqual((await c.net('GND', 'base')).map((n) => n.layer.id), ['F.Cu', 'In1.Cu']);
  assert.deepEqual((await c.net('/VPP{slash}MCLR', 'head')).map((n) => n.layer.id), ['F.Cu', 'In1.Cu', 'B.Cu']);
  assert.deepEqual(await c.net('nope', 'head'), []);
  assert.equal((await c.layer(CU[1], 'base')).items, (await c.layer(CU[1], 'head')).items); // the same objects: parsed once
  assert.notEqual((await c.layer(CU[0], 'base')).items, (await c.layer(CU[0], 'head')).items);
});

test('copper: a net renamed on a layer whose drawing is unchanged keeps its old name in base', async () => {
  const c = createCopper(CU, async (p) => (p.startsWith('h/') ? LATER.replaceAll('TO.N,GND*', 'TO.N,EARTH*') : COPPER));
  const on = async (net, side) => (await c.net(net, side)).map((n) => n.layer.id).join();
  assert.equal(await on('GND', 'base'), 'F.Cu,In1.Cu');
  assert.equal(await on('GND', 'head'), '');
  assert.equal(await on('EARTH', 'base'), '');
  assert.equal(await on('EARTH', 'head'), 'F.Cu,In1.Cu,B.Cu');
});

test('copper: what counts as the same file', () => {
  assert.equal(sameCopper(COPPER, COPPER), true);
  assert.equal(sameCopper(COPPER, LATER), true);
  assert.equal(sameCopper(COPPER, LATER.replace('TO.P,R1,2*', 'TO.P,R7,2*')), false); // a renumbered part
  assert.equal(sameCopper(COPPER, LATER.replace('X22', 'X23').replace('X25000000Y-25', 'X26000000Y-25')), false);
  assert.equal(sameCopper(COPPER, COPPER.replace('FSLAX46Y46', 'FSLAX45Y45')), false); // the header's format counts
  assert.equal(sameCopper('', 'x'), false);
});

test('layout: a net is painted far layers first, one layer alone, or the ticked ones; notes say what is missing', async () => {
  const c = createCopper(CU, async () => COPPER);
  const net = await c.net('GND', 'head');
  const ids = (o) => netPaint(net, o).map((p) => p.layer.id);
  assert.deepEqual(ids({ view: 'real' }), ['B.Cu', 'In1.Cu', 'F.Cu']);
  assert.deepEqual(ids({ view: 'real', side: 'bottom' }), ['F.Cu', 'In1.Cu', 'B.Cu']);
  assert.equal(new Set(netPaint(net, { view: 'real' }).slice(0, 2).map((p) => p.color)).size, 1);
  // in full what is in the picture, dashed (hidden) what is not: every piece of the net is drawn in every view
  const full = (o) => { const p = netPaint(net, o); assert.equal(p.length, 3); return p.filter((x) => !x.hidden).map((x) => x.layer.id); };
  assert.deepEqual(full({ view: 'real' }), ['F.Cu']);
  assert.deepEqual(full({ view: 'real', side: 'bottom' }), ['B.Cu']);
  assert.deepEqual(full({ view: 'layers', layer: CU[1] }), ['In1.Cu']);
  assert.deepEqual(full({ view: 'layers', look: 'xray' }), ['B.Cu', 'In1.Cu', 'F.Cu']);
  assert.deepEqual(full({ view: 'layers', look: 'xray', visible: (l) => l.id !== 'F.Cu' }), ['B.Cu', 'In1.Cu']);
  assert.deepEqual(full({ view: 'layers', look: 'opaque', front: 'F.Cu' }), ['F.Cu']);
  assert.deepEqual(ids({ view: 'layers', side: 'bottom' }), ['F.Cu', 'In1.Cu', 'B.Cu']); // from below the bottom is in front
  const on = (hidden) => [{ layer: CU[1], hidden }];
  assert.equal(netNote('GND', net, on(false)), null);
  assert.equal(netNote('GND', net, on(true), { layer: CU[0] }), 'GND has no copper on F.Cu. Dashed: In1.Cu.');
  assert.equal(netNote('GND', net, [], { layer: CU[0] }), 'GND has no copper on F.Cu.');
  assert.equal(netNote('GND', net, []), 'GND has no copper on the ticked layers.');
  assert.equal(netNote('a{slash}b', [], [], { version: 'base' }), 'a/b has no copper on the board in base.');
});

// --- parts and nets ------------------------------------------------------------------------------

const PROJECT = {
  pcba3d: { components: [
    { ref: 'R1', base: { value: '10k', footprint: 'R:R_0402', side: 'top', bbox_mm: [9, 19, 6, 2] }, head: { value: '4.7k', footprint: 'R:R_0402', side: 'bottom', bbox_mm: [9, 19, 6, 2] } },
    { ref: 'U1', base: { value: 'MCU', footprint: 'QFN', side: 'top', bbox_mm: [0, 15, 40, 30] }, head: { value: 'MCU', footprint: 'QFN', side: 'top', bbox_mm: [0, 15, 40, 30] } },
    { ref: 'C10', base: null, head: { value: '100n', footprint: 'C:C_0402', side: 'top', bbox_mm: [50, 50, 1, 1] } }, null, { ref: 5 }] },
  bom: { rows: [{ refs: ['TP1'], base: { value: 'Test', footprint: '' }, head: null }, 'x'] },
};
const FILES = {
  base: { sheets: ['root'], parts: { R1: { value: '10k', footprint: 'R:R_0402', at: [[0, 10, 10, 4, 8]] } }, nets: { GND: { pins: ['R1.1'], at: [] }, OLD: { pins: ['R1.2'], at: [{ s: 0, box: [0, 0, 5, 0], wires: [0, 0, 5, 0] }] } } },
  head: { sheets: ['root', 'root/power'], parts: { R1: { value: '4.7k', footprint: 'R:R_0402', at: [[1, 10, 10, 4, 8], [9, 1, 1, 1, 1], 'x'] } },
    nets: { 'unconnected-(U1-Pad9)': { pins: ['U1.9'], at: [] }, 'Net-(R1-Pad1)': { pins: ['R1.1'], at: [] }, '/VPP{slash}MCLR': { pins: ['R1.2', 'U1.1'], at: [] },
      GND: { pins: ['R1.1', 'U1.2', 'C10.1'], at: [{ s: 1, box: [11, 18, 2, 7], wires: [12, 18, 12, 23], pins: [12, 18], boxes: [[11, 23, 2, 2]] }, { s: 0, box: [30, 30, 10, 0], wires: [30, 30, 40, 30] }, { s: 7, box: [0, 0, 1, 1] }] } } },
};

test('found: parts of the board, the BOM and the schematic; nets named ones first', () => {
  const f = buildFound(PROJECT, FILES);
  assert.deepEqual([...f.parts.keys()], ['C10', 'R1', 'TP1', 'U1']);
  assert.deepEqual([...f.nets.keys()], ['/VPP{slash}MCLR', 'GND', 'OLD', 'Net-(R1-Pad1)', 'unconnected-(U1-Pad9)']);
  const r1 = f.parts.get('R1');
  assert.deepEqual(r1.sides.head.boards.map((b) => b.side), ['bottom']);
  assert.deepEqual(r1.sides.head.places.map((p) => p.sheet), ['root/power']); // hostile places dropped
  assert.equal(entryDetail(r1, 'base'), '10k · R_0402');
  assert.equal(entryDetail(f.nets.get('GND')), '3 pins');
  assert.equal(onlySide(f.parts.get('C10')), 'head');
  assert.equal(onlySide(f.nets.get('OLD')), 'base');
  assert.equal(onlySide(r1), null);
  assert.deepEqual(placesOf(f.nets.get('GND'), 'both').map((p) => p.sheet), ['root/power', 'root']);
  assert.deepEqual(placesOf(f.nets.get('GND'), 'base'), []);
  assert.equal(foundEntry(f, { kind: 'net', id: '/VPP/MCLR' }).id, '/VPP{slash}MCLR');
  assert.deepEqual(['A{slash}B{comma}', '~{slash}', '~{RESET}', 'DATA[3]'].map(plainName), ['A/B,', '~{slash}', '~{RESET}', 'DATA[3]']); // as kipr/project/names.py
  assert.equal(netId(f, '/VPP/MCLR'), '/VPP{slash}MCLR');
  assert.equal(foundEntry(f, null), null);
  assert.doesNotThrow(() => buildFound(null, { base: { parts: 'x', nets: [1], sheets: 3 }, head: 'y' }));
});

// base: R9, and C3 at x 20, C5 at x 30; head calls them R90, and the capacitors the other way round
const at = (x, value, own = {}) => ({ value, footprint: 'C:C_0402', side: 'top', bbox_mm: [x, 10, 2, 2], ...own });
const RENUMBERED = { pcba3d: { components: [
  { ref: 'R90', base: at(10, '1k', { ref: 'R9' }), head: at(10, '1k') },
  { ref: 'C5', base: at(20, '100n', { ref: 'C3' }), head: at(20, '100n') },
  { ref: 'C3', base: at(30, '22p', { ref: 'C5' }), head: at(30, '22p') },
  { ref: 'R1', base: at(40, '0R'), head: at(40, '0R') }] } };

test('found: a renumbered part is under the reference each version gives it', () => {
  const f = buildFound(RENUMBERED);
  assert.deepEqual([...f.parts.keys()], ['C3', 'C5', 'R1', 'R9', 'R90']);
  const where = (ref, side) => f.parts.get(ref).sides[side]?.boards.map((b) => b.box.x);
  assert.deepEqual([where('C3', 'base'), where('C3', 'head')], [[20], [30]]);
  assert.deepEqual([where('R9', 'base'), where('R9', 'head'), where('R90', 'base'), where('R90', 'head')], [[10], undefined, undefined, [10]]);
  assert.equal(entryDetail(f.parts.get('C3'), 'base'), '100n · C_0402');
  assert.equal(entryDetail(f.parts.get('C3'), 'head'), '22p · C_0402');
  assert.deepEqual(otherName(f.parts.get('C3'), 'base'), { name: 'C5', side: 'head' });
  assert.deepEqual(otherName(f.parts.get('R90')), { name: 'R9', side: 'base' });
  assert.equal(otherName(f.parts.get('R1')), null);
  const say = (id, v) => missingText(foundEntry(f, { kind: 'part', id }), { kind: 'part', id }, 'layout', v);
  assert.equal(say('R9', 'base'), null);
  assert.equal(say('R9', 'head'), 'R9 is called R90 in head.');
  assert.equal(say('R90', 'base'), 'R90 is called R9 in base.');
});

test('found: a reference used twice is found by itself, with every copy of it', async () => {
  const copy = (n, x, side = 'top') => ({ ref: `C1·${n}`, designator: 'C1', base: null, head: { ...at(x, '1u'), side } });
  const sheet = { sheets: ['root'], parts: { C1: { value: '1u', footprint: 'C:C_0402', at: [[0, 1, 1, 2, 2]] } }, nets: {} };
  const f = buildFound({ pcba3d: { components: [copy(0, 10), copy(1, 20, 'bottom'), { ref: 'C2', base: null, head: at(30, '1u') }] } }, { head: sheet });
  assert.deepEqual(searchFound(f, 'c1').rows.map((e) => e.id), ['C1', 'C1·0', 'C1·1']);
  const c1 = f.parts.get('C1');
  assert.deepEqual(c1.sides.head.boards.map((b) => [b.side, b.box.x]), [['top', 10], ['bottom', 20]]);
  assert.equal(entryDetail(c1), '1u · C_0402 · 2 on the board');
  for (const id of ['C1', 'C1·1']) for (const tab of ['layout', 'pcba3d', 'schematic']) assert.equal(missingText(f.parts.get(id), { kind: 'part', id }, tab, 'both'), null, `${id} ${tab}`);
  const hit = await boardHit({ copper: createCopper([], null), found: f, side: 'head', layers: [], world: [11, -11], kicad: [11, 11] });
  assert.deepEqual([hit.kind, hit.id, hit.box.x], ['part', 'C1·0', 10]); // a click means the copy that is there
});

test('found: a net without a pad is in the list, and nothing false is said about it', () => {
  const f = buildFound({}, { head: { sheets: [], parts: {}, nets: { GUARD: { pins: [], at: [] } } } });
  assert.deepEqual(searchFound(f, 'guard').rows.map((e) => e.id), ['GUARD']);
  assert.equal(entryDetail(f.nets.get('GUARD')), '');
  assert.equal(missingText(f.nets.get('GUARD'), { kind: 'net', id: 'GUARD' }, 'layout', 'both'), null);
});

test('found: search by reference, value, footprint and net name, the best match first', () => {
  const f = buildFound(PROJECT, FILES);
  const ids = (q, o) => searchFound(f, q, o).rows.map((e) => e.id);
  assert.equal(ids('r1')[0], 'R1');
  assert.deepEqual(ids('4.7K'), ['R1']);
  assert.deepEqual(ids('0402'), ['C10', 'R1']);
  assert.deepEqual(ids('vpp/mclr'), ['/VPP{slash}MCLR']);
  assert.deepEqual(ids('100n c_0402'), ['C10']);
  assert.deepEqual(ids('', { kind: 'net' }).length, 5);
  assert.deepEqual(ids('', { kind: 'part' }).length, 4);
  assert.deepEqual(searchFound(f, '', { limit: 2 }).total, 9);
  assert.equal(searchFound(f, '', { limit: 2 }).rows.length, 2);
  assert.deepEqual(ids('zzz'), []);
});

test('found: why a view can not show the selection', () => {
  const f = buildFound(PROJECT, FILES);
  const say = (kind, id, tab, v) => missingText(foundEntry(f, { kind, id }), { kind, id }, tab, v);
  assert.equal(say('part', 'C10', 'layout', 'base'), 'C10 is only in head.');
  assert.equal(say('part', 'C10', 'layout', 'both'), null);
  assert.equal(say('part', 'C10', 'schematic', 'head'), 'C10 is not in the schematic.');
  assert.equal(say('part', 'TP1', 'pcba3d', 'both'), 'TP1 is not on the board.');
  assert.equal(say('part', 'TP1', 'bom', 'both'), null);
  assert.equal(say('part', 'Q9', 'layout', 'both'), 'There is no part Q9 in this project.');
  assert.equal(say('net', 'OLD', 'schematic', 'head'), 'OLD is only in base.');
});

test('copper: a mode and a coordinate in one word', () => {
  const words = (g) => `%FSLAX46Y46*%%MOMM*%%TO.N,GND*%G36*X0Y0D02*${g}X1000000Y0D01*${g}X1000000Y1000000D01*G37*M02*`;
  for (const g of ['G01', 'G1', 'G01*']) assert.deepEqual(parseCopper(words(g)).map((z) => [z.kind, z.net, z.pts]), [['zone', 'GND', [0, 0, 1, 0, 1, 1]]], g);
});

test('copper: the nearest track beside the pointer, not the first in the file', () => {
  const track = (net, y) => ({ kind: 'track', net, pts: [0, y, 10, y], width: 0.2, box: [-0.1, y - 0.1, 10.1, y + 0.1] });
  const zone = { kind: 'zone', net: 'GND', pts: [0, -5, 10, -5, 10, 5, 0, 5], box: [0, -5, 10, 5] };
  const items = [zone, track('A', 0), track('B', 1)];
  const nets = (x, y, slack) => hitsCopper(items, x, y, slack).map((h) => h.item.net);
  assert.deepEqual(nets(5, 0.7, 1), ['B', 'A', 'GND']);
  assert.deepEqual(nets(5, 0.05, 1), ['A', 'B', 'GND']);
  assert.deepEqual(nets(5, 0.5), ['GND']);
  assert.deepEqual(nets(-0.5, 3, 1), []); // beside a zone is not on it
});

test('copper: tracks joined to lines, whichever way each was drawn; a fork ends them', () => {
  const t = (...pts) => ({ kind: 'track', net: 'A', pts, width: 0.2 });
  const lines = (...items) => trackLines(items).map((l) => l.pts.join(' '));
  const one = lines(t(1, 0, 2, 0), t(0, 0, 1, 0), t(3, 1, 2, 0));
  assert.equal(one.length, 1);
  assert.ok(['0 0 1 0 2 0 3 1', '3 1 2 0 1 0 0 0'].includes(one[0]), one[0]);
  assert.equal(lines(t(0, 0, 1, 0), t(1, 0, 2, 0), t(1, 0, 1, 5)).length, 3);
  assert.equal(lines(t(0, 0, 1, 0), t(1, 0, 1, 1), t(1, 1, 0, 0)).length, 1); // a ring
  assert.equal(trackLines([t(0, 0, 1, 0), { ...t(1, 0, 2, 0), width: 0.5 }]).length, 2);
});

test('layout: under a point first the traces, behind planes too, then planes; clicks go down through them', async () => {
  const track = (net, y) => ({ kind: 'track', net, pts: [0, y, 10, y], width: 0.2, box: [-0.1, y - 0.1, 10.1, y + 0.1] });
  const plane = (net) => ({ kind: 'zone', net, pts: [0, -5, 10, -5, 10, 5, 0, 5], box: [0, -5, 10, 5] });
  const on = { 'F.Cu': [plane('GND')], 'In1.Cu': [plane('GND'), track('RUN', 0)], 'B.Cu': [plane('+3V3'), track('NEXT', 0.3)] };
  const copper = { layer: async (l) => ({ items: on[l.id] }) };
  const [F, I, B] = CU;
  const ids = async (o) => (await boardHits({ copper, found: null, side: 'head', layers: [F, I, B], through: true, world: [5, 0], kicad: [5, 0], slack: 0.25, ...o })).map((h) => h.id);
  assert.deepEqual(await ids(), ['RUN', 'NEXT', 'GND', '+3V3']); // looked through: right under the point, beside it, planes
  assert.deepEqual(await ids({ world: [5, 0.3] }), ['NEXT', 'RUN', 'GND', '+3V3']);
  const seen = { through: false };
  assert.deepEqual(await ids({ ...seen, layers: [F], below: [I, B] }), ['GND', 'RUN', 'NEXT', '+3V3']); // the board as it is: its plane first, then layer by layer
  assert.deepEqual(await ids({ ...seen, layers: [F], below: [I, B], selected: 'RUN' }), ['RUN', 'GND', 'NEXT', '+3V3']); // drawn over it
  assert.deepEqual(await ids(seen), ['GND', 'RUN', 'NEXT', '+3V3']); // opaque layers: the same
  assert.deepEqual(await ids({ ...seen, layers: [B, I, F] }), ['NEXT', '+3V3', 'RUN', 'GND']); // from below: beside the track on the near layer, but on its plane
  on['F.Cu'] = [];
  assert.equal(await boardHit({ copper, found: null, side: 'head', layers: [F], below: [I, B], world: [5, 0], kicad: [5, 0] }), null);
  assert.deepEqual(await ids(seen), ['RUN', 'GND', 'NEXT', '+3V3']); // no copper in front there: one sees the next layer
  // one over the other: what only base has lies under head's plane
  const both = { layer: async (l, side) => ({ items: side === 'base' ? [plane('GND'), track('GONE', 0)] : [plane('GND')] }) };
  const hits2 = await boardHits({ copper: both, found: null, side: ['head', 'base'], layers: [F], world: [5, 0], kicad: [5, 0] });
  assert.deepEqual(hits2.map((h) => [h.id, h.side]), [['GONE', 'base'], ['GND', 'head']]);
  assert.deepEqual(await ids({ at: (l) => (l === I ? [5, 3] : [5, 0]) }), ['NEXT', 'GND', '+3V3']); // aslant: another point on each layer
  // clicks
  let t = 0;
  const next = clickThrough();
  const hits = ['GND', 'RUN', '+3V3'].map((id) => ({ kind: 'net', id }));
  const click = (dt, x = 0, sel = '', view = 'a') => { t += dt; return next(hits, { x, y: 0, at: [x / 10, 0], near: 0.3, view, t }, sel)?.id; };
  assert.equal(click(1000), 'GND');
  assert.equal(click(100, 0, 'net:GND'), 'GND'); // a double click
  assert.equal(click(1000, 2, 'net:GND'), 'RUN');
  assert.equal(click(1000, 0, 'net:RUN'), '+3V3');
  assert.equal(click(1000, 0, 'net:+3V3'), 'GND'); // around
  assert.equal(click(1000, 0, 'net:GND'), 'RUN');
  assert.equal(click(1000, 0, 'part:R1'), 'GND'); // something else was selected meanwhile
  assert.equal(click(1000, 30, 'net:GND'), 'GND'); // another spot
  assert.equal(click(1000, 30, 'net:GND', 'b'), 'GND'); // another view
  // the selection bar opened and moved the picture: the pointer stayed, or went along with the board
  const spot = (x, y, at) => ({ x, y, at, near: 0.3, view: 'c', t: t += 1000 });
  assert.equal(next(hits, spot(50, 50, [5, 5]), '').id, 'GND');
  assert.equal(next(hits, spot(50, 50, [5, 8.7]), 'net:GND').id, 'RUN');
  assert.equal(next(hits, spot(50, 87, [5, 5]), 'net:RUN').id, '+3V3');
  // nothing to see there: nothing first, then what lies below
  const under = [{ kind: 'net', id: 'RUN', hidden: true }];
  assert.equal(next(under, spot(200, 0, [90, 0]), ''), null);
  assert.equal(next(under, spot(200, 0, [90, 0]), '').id, 'RUN');
  assert.equal(next(under, spot(200, 0, [90, 0]), 'net:RUN'), null);
  assert.equal(next(hits, spot(50, 50, [5, 5]), '').id, 'GND');
  next.reset(); // zoomed there
  assert.equal(next(hits, spot(50, 87, [5, 5]), 'net:+3V3').id, 'GND');
  assert.equal(next([], { x: 0, y: 0, at: [0, 0], near: 0.3, view: 'a', t }, ''), null);
  const run = { kind: 'net', id: 'RUN', item: track('RUN', 0), layer: I };
  assert.equal(hitText({ kind: 'net', id: 'GND', item: plane('GND'), layer: F }, null, 'head', run), 'Zone · net GND · F.Cu · click again for net RUN');
  assert.equal(hitText(run, null, 'head', { kind: 'net', id: 'GND' }), 'Track · net RUN · In1.Cu · 0.2 mm');
});

test('layout: a part as large as the board does not stand before what one means', async () => {
  const track = (net, y) => ({ kind: 'track', net, pts: [0, y, 10, y], width: 0.2, box: [-0.1, y - 0.1, 10.1, y + 0.1] });
  const plane = (net) => ({ kind: 'zone', net, pts: [0, -5, 10, -5, 10, 5, 0, 5], box: [0, -5, 10, 5] });
  const on = { 'F.Cu': [plane('GND')], 'In1.Cu': [track('RUN', 0)] };
  const copper = { layer: async (l) => ({ items: on[l.id] || [] }) };
  const [F, I] = CU;
  const part = (id, box) => [id, { id, sides: { base: null, head: { boards: [{ side: 'top', box }] } } }];
  const small = { x: 4, y: -1, w: 2, h: 2 }; const all = { x: -50, y: -50, w: 100, h: 100 };
  const found = { nets: new Map(), parts: new Map([part('LCD1', all), part('BT1', { ...all, w: 90 }), part('R5', small), ...Array.from({ length: 8 }, (_, k) => part(`C${k}`, { x: -50 + 10 * k, y: 40, w: 1, h: 1 }))]) };
  const ids = async (o) => (await boardHits({ copper, found, side: 'head', layers: [F], below: [I], world: [5, 0], kicad: [5, 0], slack: 0.1, ...o })).map((h) => h.id);
  const layers = { outlined: false };
  assert.deepEqual(await ids(layers), ['GND', 'RUN', 'R5', 'BT1', 'LCD1']); // Opaque: what is drawn, the copper below, then the part there, the board-sized ones last
  assert.deepEqual(await ids({ ...layers, kicad: [5, 3], world: [5, 0] }), ['GND', 'RUN', 'BT1', 'LCD1']); // a trace under a plane: the second click
  assert.deepEqual(await ids({ ...layers, layers: [F, I], below: [], through: true }), ['RUN', 'GND', 'R5', 'BT1', 'LCD1']); // X-ray: all copper is drawn
  assert.deepEqual(await ids(), ['R5', 'GND', 'RUN', 'BT1', 'LCD1']); // Real: one sees the part's pads and silkscreen
  // Real with parts: a body lies over the copper; the board-sized one after the traces, vias and pads in the picture
  const body = (id, box) => ({ body: { id, side: 'head', box } });
  on['In1.Cu'].unshift(plane('+3V3')); // one more plane over the trace
  assert.deepEqual(await ids(layers), ['GND', 'RUN', '+3V3', 'R5', 'BT1', 'LCD1']);
  on['In1.Cu'].shift();
  on['F.Cu'].push(track('OPEN', 0));
  assert.deepEqual(await ids(body('R5', small)), ['R5', 'OPEN', 'GND', 'RUN', 'BT1', 'LCD1']);
  assert.deepEqual(await ids(body('LCD1', all)), ['OPEN', 'LCD1', 'GND', 'RUN', 'R5', 'BT1']); // what it hides, parts too, comes later
  // a keypad over four switches, a tenth of the board; a module of the same size with nothing under it
  const pad = { x: 0, y: -10, w: 10, h: 40 };
  const board = (...own) => ({ nets: new Map(), parts: new Map([part('J1', { x: -60, y: -60, w: 5, h: 5 }), part('J2', { x: 60, y: 40, w: 5, h: 5 }), ...Array.from({ length: 6 }, (_, k) => part(`C${k}`, { x: -50 + 10 * k, y: 45, w: 1, h: 1 })), part('BIG', pad), ...own]) });
  const switches = Array.from({ length: 4 }, (_, k) => part(`SW${k}`, { x: 1, y: -9 + 10 * k, w: 8, h: 9.5 }));
  assert.deepEqual(await ids({ found: board(...switches), ...body('BIG', pad), kicad: [5, 2] }), ['OPEN', 'BIG', 'GND', 'RUN', 'SW1']);
  assert.deepEqual(await ids({ found: board(), ...body('BIG', pad), kicad: [5, 2] }), ['BIG', 'OPEN', 'GND', 'RUN']);
  // a board with a handful of parts has none that is large beside the others
  const few = { nets: new Map(), parts: new Map([part('U1', all), part('R5', small)]) };
  assert.deepEqual(await ids({ found: few, kicad: [5, 3] }), ['OPEN', 'U1', 'GND', 'RUN']);
});

test('layout: how much differs is counted in the review, and never said as a zero', () => {
  assert.deepEqual(areasOf({ status: 'modified', areas: { count: 2, boxes: [[1, 2, 3, 4], ['x', 0, 0, 0]] } }), { count: 2, boxes: [{ x: 1, y: 2, w: 3, h: 4 }] });
  assert.deepEqual(areasOf({ status: 'unchanged' }), { count: 0, boxes: [] });
  for (const areas of [undefined, null, 5, 'x', [], { count: -1 }, { count: '3' }, { count: 1.5 }]) assert.equal(areasOf({ status: 'modified', areas }), null);
  assert.equal(areasText('top', [{ id: 'F.Cu', count: 2 }, { id: 'F.Mask', count: 0 }, { id: 'PTH', count: 1 }], { names: true }), 'top: 3 changed areas on F.Cu, PTH');
  assert.equal(areasText('B.Cu', [{ id: 'B.Cu', count: 1 }], { refills: 1 }), 'B.Cu: 1 changed area · 1 zone refilled, no visible change');
  assert.equal(areasText('B.Cu', [{ id: 'B.Cu', count: 0 }], { refills: 2 }), 'B.Cu: 2 zones refilled, no visible change');
  assert.equal(areasText('B.Cu', [{ id: 'B.Cu', count: 0 }]), ''); // a part's value is in no drawing: the change list has it
});

test('found: a click on the board or on a sheet', async () => {
  const f = buildFound(PROJECT, FILES);
  const copper = createCopper(CU, async () => COPPER);
  const whole = (x, y, o = {}) => boardHit({ copper, found: f, side: 'base', layers: [CU[0]], world: [x, -y], kicad: [x, y], faces: ['top'], ...o });
  const at = async (...a) => { const h = await whole(...a); return h && { kind: h.kind, id: h.id }; };
  assert.deepEqual(await at(10, 20), { kind: 'net', id: '/VPP/MCLR' }); // the pad, not the part it belongs to
  assert.deepEqual(await at(12, 20), { kind: 'part', id: 'R1' }); // between the pads: the smaller part
  assert.deepEqual(await at(5, 35), { kind: 'part', id: 'U1' }); // over the ground zone: the part
  assert.deepEqual(await at(5, 35, { found: null }), { kind: 'net', id: 'GND' });
  assert.deepEqual(await at(12, 20, { side: 'head' }), { kind: 'part', id: 'U1' }); // R1 is on the bottom there
  assert.equal(await at(100, 100), null);
  // in one line, for the pointer
  assert.equal(hitText(await whole(10, 20)), 'Pad R1.1 · net /VPP/MCLR');
  assert.equal(hitText(await whole(22, 20.3, { slack: 0.25 })), 'Track · net GND · F.Cu · 0.2 mm');
  assert.equal(hitText(await whole(5, 35, { found: null })), 'Zone · net GND · F.Cu');
  assert.equal(hitText(await whole(12, 20), f.parts.get('R1'), 'base'), 'Part R1 · 10k');
  assert.equal(hitText(null), '');
  const on = (sheet, side, x, y) => { const h = sheetHit(f, sheet, side, x, y); return h && `${h.kind}:${h.id}`; };
  assert.equal(on('root/power', 'head', 12, 20), 'net:GND');
  assert.equal(on('root/power', 'head', 12.4, 24.5), 'net:GND'); // its label
  assert.equal(on('root/power', 'head', 13.5, 12), 'part:R1');
  assert.equal(on('root', 'head', 35, 30.4), 'net:GND');
  assert.equal(on('root', 'head', 35, 32), null);
  assert.equal(on('root', 'base', 11, 11), 'part:R1');
});

test('selection: one for every view, in the URL; a pick asks to be shown, a click does not', () => {
  let told = 0;
  const stop = onSelection(() => { told++; });
  select({ kind: 'part', id: 'R1' });
  assert.deepEqual(selection(), { kind: 'part', id: 'R1' });
  assert.equal(takeMove(), true);
  assert.equal(takeMove(), false); // taken once
  assert.deepEqual(selectionParams(), { part: 'R1', net: null });
  select({ kind: 'net', id: 'GND' }, { bring: false, at: 2 });
  assert.equal(takeMove(), false);
  assert.equal(placeNow(), 2);
  assert.equal(selectionFromParams({ net: 'GND' }), true); // the same one: nothing happens, the place stays
  assert.equal(told, 2);
  assert.equal(placeNow(), 2);
  setPlace(0);
  assert.equal(takeMove(), true);
  assert.equal(selectionFromParams({}), false); // absent: kept
  assert.equal(selection().id, 'GND');
  select(null);
  assert.equal(selection(), null);
  select({ kind: 'part', id: '' });
  assert.equal(selection(), null);
  stop();
});
