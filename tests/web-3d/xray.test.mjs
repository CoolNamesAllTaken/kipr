// The X-ray of a net (web/project/pcba3d/xray.js): heights, holes, layers and solids, without a browser.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as THREE from '../../web/project/vendor/three/three.module.js';
import { layerHeights, netHoles, netLayers, buildNetXray, buildNetLines, prisms, capsule } from '../../web/project/pcba3d/xray.js';

const near = (a, b, tol = 1e-6) => assert.ok(Math.abs(a - b) <= tol, `${a} is not ${b}`);
const CU = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'];
const STATED = { 'B.Cu': [0, 0.035], 'In2.Cu': [0.235, 0.2525], 'In1.Cu': [1.3175, 1.335], 'F.Cu': [1.535, 1.57] };
const box = (x, y, r) => [x - r, y - r, x + r, y + r];
const via = (x, y, r = 0.3) => ({ kind: 'via', x, y, ap: { circles: [[0, 0, r]], polys: [], lines: [] }, box: box(x, y, r) });
const pad = (x, y) => ({ ...via(x, y, 0.5), kind: 'pad' });
const track = (...pts) => ({ kind: 'track', pts, width: 0.2, box: [Math.min(pts[0], pts[2]), Math.min(pts[1], pts[3]), Math.max(pts[0], pts[2]), Math.max(pts[1], pts[3])] });
const boxOf = (o) => new THREE.Box3().setFromObject(o);

test('heights: the stackup\'s, fitted to the board that is drawn', () => {
  const { z, even } = layerHeights(CU, STATED, 1.57);
  assert.equal(even, false);
  assert.deepEqual([...z.keys()], CU);
  near(z.get('In1.Cu')[0], 1.3175); near(z.get('F.Cu')[1], 1.57);
  const thick = layerHeights(CU, STATED, 1.6).z; // the board's stated thickness counts the soldermask: outer copper on its faces
  near(thick.get('F.Cu')[1], 1.6); near(thick.get('B.Cu')[0], 0); near(thick.get('In2.Cu')[0], 0.235 * (1.6 / 1.57));
});

test('heights: spread evenly, and said so, when the board file does not tell them', () => {
  for (const stated of [null, undefined, { ...STATED, 'In1.Cu': undefined }, { ...STATED, 'In1.Cu': ['0', 1] }]) {
    const { z, even } = layerHeights([...CU].reverse(), stated, 1.6);
    assert.equal(even, true);
    const tops = CU.map((id) => z.get(id)[1]);
    near(tops[0], 1.6); near(z.get('B.Cu')[0], 0);
    near(tops[0] - tops[1], tops[1] - tops[2]);
  }
  assert.equal(layerHeights(['F.Cu', 'B.Cu'], null, 1.6).even, false); // two layers are the two faces: nothing is guessed
});

test('holes: those in the net\'s pads and vias, blind ones only over their span', () => {
  const layers = [{ id: 'F.Cu', items: [via(1, 1), pad(5, 5)] }, { id: 'In1.Cu', items: [via(1, 1)] }, { id: 'In2.Cu', items: [] }, { id: 'B.Cu', items: [pad(5, 5)] }];
  const holes = [{ x: 1, y: 1, diameter: 0.3, span: ['F.Cu', 'In1.Cu'] }, { x: 1, y: 1, diameter: 0.3, span: ['In2.Cu', 'B.Cu'] }, // another net's, right under it
    { x: 5, y: 5, diameter: 0.8 }, { x: 5, y: 9, diameter: 0.8 }, { x: 4.8, y: 5, x2: 5.2, y2: 5, diameter: 0.4 }];
  assert.deepEqual(netHoles(layers, holes, ['F.Cu', 'B.Cu']).map((h) => [h.x, h.x2, h.from, h.to]),
    [[1, null, 'F.Cu', 'In1.Cu'], [5, null, 'F.Cu', 'B.Cu'], [4.8, 5.2, 'F.Cu', 'B.Cu']]);
});

test('holes: a via between the teeth of another net\'s pad is not its own', () => {
  const comb = { kind: 'pad', x: 10, y: 10, box: [10, 10, 14, 13], ap: { circles: [], lines: [], polys: [[0, 0, 4, 0, 4, 3, 3, 3, 3, 1, 1, 1, 1, 3, 0, 3]] } };
  const oval = { kind: 'pad', x: 20, y: 20, box: [19, 19.5, 21, 20.5], ap: { circles: [], polys: [], lines: [[-0.5, 0, 0.5, 0, 1]] } };
  const at = (x, y) => netHoles([{ id: 'F.Cu', items: [comb, oval] }], [{ x, y, diameter: 0.3 }], ['F.Cu', 'B.Cu']).length;
  assert.deepEqual([at(12, 12), at(10.5, 12), at(12, 10.5)], [0, 1, 1]);
  assert.deepEqual([at(20.8, 20), at(20.95, 20.45)], [1, 0]);
});

test('holes: a via without a drill size goes from its first to its last layer', () => {
  const on = (id, ...items) => ({ id, items });
  const layers = [on('F.Cu', via(1, 1)), on('In1.Cu', via(1, 1), via(3, 3)), on('In2.Cu', via(3, 3)), on('B.Cu', pad(7, 7))];
  const spans = (holes) => netHoles(layers, holes, ['F.Cu', 'B.Cu']).map((h) => [h.x, h.r, h.from, h.to]);
  assert.deepEqual(spans([{ x: 1, y: 1, diameter: 0 }]), [[1, 0.15, 'F.Cu', 'In1.Cu'], [3, 0.15, 'In1.Cu', 'In2.Cu']]);
  assert.deepEqual(spans([{ x: 1.005, y: 1, diameter: 0.2 }, { x: 3, y: 2.995, diameter: 0.2 }]).length, 2); // the drill file rounds
  assert.deepEqual(spans([{ x: 1, y: 1, diameter: 0.2, span: ['F.Cu', 'In1.Cu'] }]), [[1, 0.1, 'F.Cu', 'In1.Cu'], [3, 0.15, 'In1.Cu', 'In2.Cu']]);
});

test('layers: from the top, and where the net only passes through', () => {
  const l = (id, ...items) => ({ id, color: '#fff', items });
  assert.deepEqual(netLayers([l('B.Cu', via(1, 1), track(1, 1, 2, 1)), l('In10.Cu', via(1, 1)), l('In2.Cu', pad(1, 1)), l('F.Cu', via(1, 1)), l('In3.Cu')]).map((x) => [x.id, x.only]),
    [['F.Cu', 'vias'], ['In2.Cu', null], ['In10.Cu', 'vias'], ['B.Cu', null]]);
});

test('solids: every layer at its height, barrels over their true span', () => {
  const heights = layerHeights(CU, STATED, 1.57);
  const items = { 'F.Cu': [track(0, 0, 4, 0), via(4, 0)], 'In1.Cu': [via(4, 0), track(4, 0, 4, 5)] };
  const x = buildNetXray(Object.entries(items).map(([id, list]) => ({ id, color: '#ff0000', items: list })), heights,
    [{ x: 4, y: 0, x2: null, y2: null, r: 0.15, from: 'F.Cu', to: 'In1.Cu' }, { x: 3.8, y: 0, x2: 4.2, y2: 0, r: 0.15, from: 'In2.Cu', to: 'B.Cu' }]);
  const solids = x.group.children.filter((m) => m.renderOrder === 8);
  const of = (layer) => { const b = new THREE.Box3(); for (const m of solids.filter((s) => s.userData.layer === layer)) b.union(boxOf(m)); return b; };
  near(of('F.Cu').min.z, 1.535, 1e-5); near(of('F.Cu').max.z, 1.57, 1e-5);
  near(of('In1.Cu').min.z, 1.3175, 1e-5);
  near(of('F.Cu').min.x, -0.1, 1e-5); near(of('F.Cu').max.x, 4.3, 1e-5); // the track's round end, the via's edge
  const barrels = solids.filter((s) => s.userData.layer === null).map(boxOf);
  near(barrels[0].min.z, 1.3175, 1e-5); near(barrels[0].max.z, 1.57, 1e-5);
  near(barrels[1].min.z, 0, 1e-5); near(barrels[1].max.z, 0.2525, 1e-5); // a slot
  near(barrels[1].max.x - barrels[1].min.x, 0.7, 1e-5);
  x.dispose();
});

test('order: nothing is drawn over the net itself, and its planes hide nothing', () => {
  globalThis.document ??= { createElement: () => ({ getContext: () => new Proxy({}, { get: () => () => {}, set: () => true }), width: 0, height: 0 }) };
  globalThis.Path2D ??= class { moveTo() {} lineTo() {} closePath() {} };
  const zone = { kind: 'zone', pts: [0, 0, 9, 0, 9, 9, 0, 9], edges: [], box: [0, 0, 9, 9] };
  const x = buildNetXray([{ id: 'F.Cu', color: '#ff0000', items: [zone] }, { id: 'In1.Cu', color: '#00ff00', items: [track(0, 0, 4, 0)], lines: [{ width: 0.2, pts: [0, 0, 4, 0] }] }], layerHeights(CU, STATED, 1.57), []);
  const order = (layer) => x.group.children.filter((m) => m.userData.layer === layer).map((m) => m.renderOrder);
  assert.ok(Math.max(...order('F.Cu')) < Math.min(...order('In1.Cu')), 'a plane in front is drawn before a trace behind it');
  assert.equal(x.group.children.find((m) => m.userData.layer === 'F.Cu').material.depthWrite, false);
  assert.equal(Math.max(...order('In1.Cu')), 9);
  x.dispose();
});

test('lines on the board: full on their own side, dashed on the other one and where they run inside', () => {
  const line = (id) => ({ id, lines: [{ width: 0.2, pts: [0, 0, 4, 0, 4, 3] }] });
  const x = buildNetLines([line('F.Cu'), line('In1.Cu')], 1.6, { near: '#ffc21a', far: '#4db8ff' });
  const of = (face) => x.group.children.filter((m) => m.userData.face === face).map((m) => [m.geometry.instanceCount, m.material.uniforms.color.value.getHexString()]).filter(([, c]) => c !== '0b0f14');
  assert.deepEqual(of('top'), [[2, '4db8ff'], [2, 'ffc21a']]);
  assert.deepEqual(of('bottom'), [[4, '4db8ff']]); // both of them, none is on that side
  x.dispose();
});

test('prisms: a pad that is not round keeps its shape', () => {
  const area = (g) => { // of the triangles that look up
    const p = g.attributes.position.array; let a = 0;
    for (let i = 0; i < p.length; i += 9) {
      const n = (p[i + 3] - p[i]) * (p[i + 7] - p[i + 1]) - (p[i + 4] - p[i + 1]) * (p[i + 6] - p[i]);
      if (p[i + 2] === 1 && p[i + 5] === 1 && p[i + 8] === 1) a += n / 2;
    }
    return a;
  };
  near(area(prisms([[0, 0, 2, 0, 2, 1, 0, 1]], 0, 1)), 2);
  near(area(prisms([[0, 0, 3, 0, 3, 1, 1, 1, 1, 3, 0, 3]], 0, 1)), 5); // an L
  near(area(prisms([capsule(0, 0, 2, 0, 1)], 0, 1)), 2 + Math.PI / 4, 0.03);
  assert.equal(prisms([], 0, 1).attributes.position.count, 0);
});
