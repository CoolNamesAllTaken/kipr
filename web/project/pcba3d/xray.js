// X-ray of a net: its copper on every layer at that layer's height in the board, with the barrels of its holes.
// Drawn as solids (tracks, pads and vias as thick as the copper), in each layer's colour, over everything else: the
// board and what is on it recede (viewer.js), other nets' tracks are thin and faint, and planes, also the net's own,
// are a faint sheet behind it, so that nothing hides a trace or washes it out.
//
// The copper comes from the project viewer (js/copper.js: pads, tracks, vias and zones in mm, y up), the heights
// from the board's stackup (pcb.board.{base,head}.copper_z_mm) and the holes from the drill files.

import * as THREE from '../vendor/three/three.module.js';
import { ribbon } from './ribbon.js';

const ROUND = 16;             // sides of a round pad, a via, a track's end
const ZONE_OPACITY = 0.4;     // of a plane's edges
const ZONE_FILL = 0.3;        // of that: what is inside them
const RIM = '#0b0f14';
const LINE_PX = 2.4;          // least width of the net's tracks on the screen
const DASH_PX = 13;
export const BARREL_CSS = '#aeb6c2';
const MIN_COPPER_MM = 0.03;

/* ─── Heights ──────────────────────────────────────────────────────────────── */

/**
 * Where a side's copper layers are: {z: Map(layer id -> [bottom, top] mm in the drawn board), even: true when the
 * board file doesn't say and the layers are spread evenly}. The board is drawn from 0 to `thickness`.
 */
export function layerHeights(copperIds, stated, thickness) {
  const ids = [...copperIds].sort((a, b) => depth(a) - depth(b));   // top first
  const z = new Map();
  const has = stated && ids.length > 1 && ids.every((id) => Array.isArray(stated[id]) && stated[id].every(Number.isFinite));
  if (has) {
    const lo = stated[ids[ids.length - 1]][0], hi = stated[ids[0]][1];
    const k = hi > lo ? thickness / (hi - lo) : 1;   // the board's stated thickness counts the soldermask too
    for (const id of ids) z.set(id, stated[id].map((v) => (v - lo) * k));
  } else {
    ids.forEach((id, i) => {
      const top = thickness - (ids.length > 1 ? (i * (thickness - MIN_COPPER_MM)) / (ids.length - 1) : 0);
      z.set(id, [top - MIN_COPPER_MM, top]);
    });
  }
  return { z, even: !has && ids.length > 2 };   // two layers are the board's two faces: nothing to guess
}

/** Order of a copper layer from the top. */
export function depth(id) {
  const n = /^In(\d+)\.Cu$/.exec(id);
  return n ? +n[1] : id === 'F.Cu' ? 0 : 1e4;
}

/* ─── Holes ────────────────────────────────────────────────────────────────── */

/** Whether a pad's or via's copper covers a point: its shape, not its box (a comb-shaped pad has other nets' vias between its teeth). */
function covers(it, x, y) {
  if (x < it.box[0] || x > it.box[2] || y < it.box[1] || y > it.box[3]) return false;
  const px = x - it.x, py = y - it.y;
  return it.ap.circles.some(([cx, cy, r]) => Math.hypot(px - cx, py - cy) <= r)
    || it.ap.lines.some(([x1, y1, x2, y2, w]) => {
      const dx = x2 - x1, dy = y2 - y1, l = dx * dx + dy * dy;
      const t = l ? Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / l)) : 0;
      return Math.hypot(px - x1 - t * dx, py - y1 - t * dy) <= w / 2;
    })
    || it.ap.polys.some((p) => {
      let inside = false;
      for (let i = 0, j = p.length - 2; i < p.length; j = i, i += 2) {
        if ((p[i + 1] > py) !== (p[j + 1] > py) && px < ((p[j] - p[i]) * (py - p[i + 1])) / (p[j + 1] - p[i + 1]) + p[i]) inside = !inside;
      }
      return inside;
    });
}

/**
 * The holes of a net, [{x, y, x2, y2, r, from, to}]: plated ones in one of its pads or vias. A via that the drill files
 * give no size (KiCad writes 0 for one without a drill of its own) goes from its first to its last layer.
 *   layers  [{id, items}] the net's copper; holes: [{x, y, diameter, x2?, y2?, span: [first, last] | null}],
 *           span null: through the whole board, between the layers `ends`
 */
export function netHoles(layers, holes, ends) {
  const at = new Map();   // pads and vias by the mm squares they touch
  const vias = new Map();   // by place: {x, y, r, from, to}, as far as the copper shows them
  const place = (x, y) => `${x.toFixed(2)},${y.toFixed(2)}`;
  for (const { id, items } of layers) {
    for (const it of items) {
      if (it.kind !== 'pad' && it.kind !== 'via') continue;
      if (it.kind === 'via') {
        const v = vias.get(place(it.x, it.y));
        const r = Math.max(...it.ap.circles.map((c) => c[2]), 0) / 2;
        if (!v) vias.set(place(it.x, it.y), { x: it.x, y: it.y, x2: null, y2: null, r, from: id, to: id });
        else { if (depth(id) < depth(v.from)) v.from = id; if (depth(id) > depth(v.to)) v.to = id; }
      }
      for (let i = Math.floor(it.box[0]); i <= it.box[2]; i++) {
        for (let j = Math.floor(it.box[1]); j <= it.box[3]; j++) {
          const k = `${i},${j}`;
          if (!at.has(k)) at.set(k, []);
          at.get(k).push([it, depth(id)]);
        }
      }
    }
  }
  const out = [];
  for (const h of holes) {
    const [from, to] = h.span || ends;
    const cx = h.x2 != null ? (h.x + h.x2) / 2 : h.x, cy = h.y2 != null ? (h.y + h.y2) / 2 : h.y;
    const own = (at.get(`${Math.floor(cx)},${Math.floor(cy)}`) || []).filter(([it, d]) => d >= depth(from) && d <= depth(to) && covers(it, cx, cy));
    const r = Number(h.diameter ?? h.d) / 2;
    if (!own.length || !(r > 0)) continue;
    for (const [it] of own) vias.delete(place(it.x, it.y));   // the drill file rounds: by the via it is in, not by its place
    out.push({ x: h.x, y: h.y, x2: h.x2 ?? null, y2: h.y2 ?? null, r, from, to });
  }
  return [...out, ...[...vias.values()].filter((v) => v.from !== v.to)];
}

/** The layers a net has copper on, from the top: [{id, only}], `only`: 'vias' where it just passes through. */
export function netLayers(layers) {
  return layers.filter((l) => l.items.length).sort((a, b) => depth(a.id) - depth(b.id))
    .map((l) => ({ id: l.id, color: l.color, only: l.items.every((it) => it.kind === 'via') ? 'vias' : null }));
}

/* ─── Shapes ───────────────────────────────────────────────────────────────── */

/** Triangles of upright prisms: outlines [x, y, …] (counter-clockwise, convex or not) from z0 to z1. */
export function prisms(outlines, z0, z1) {
  const pos = [];
  const v = (x, y, z) => pos.push(x, y, z);
  for (const p of outlines) {
    const n = p.length / 2;
    if (n < 3) continue;
    const at = (i) => [p[2 * i], p[2 * i + 1]];
    const tris = n <= 4 || p.convex ? Array.from({ length: n - 2 }, (_, i) => [0, i + 1, i + 2])
      : THREE.ShapeUtils.triangulateShape(Array.from({ length: n }, (_, i) => new THREE.Vector2(...at(i))), []);
    for (const [a, b, c] of tris) {
      for (const i of [a, b, c]) v(...at(i), z1);
      for (const i of [a, c, b]) v(...at(i), z0);
    }
    for (let i = 0; i < n; i++) {
      const [x1, y1] = at(i), [x2, y2] = at((i + 1) % n);
      v(x1, y1, z0); v(x2, y2, z0); v(x2, y2, z1);
      v(x1, y1, z0); v(x2, y2, z1); v(x1, y1, z1);
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  return g;
}

/** The outline of a line with round ends. */
export function capsule(x1, y1, x2, y2, width) {
  const a = Math.atan2(y2 - y1, x2 - x1), r = width / 2, half = ROUND / 2;
  const out = [];
  for (const [x, y, from] of [[x2, y2, a - Math.PI / 2], [x1, y1, a + Math.PI / 2]]) {
    for (let i = 0; i <= half; i++) { const t = from + (Math.PI * i) / half; out.push(x + r * Math.cos(t), y + r * Math.sin(t)); }
  }
  out.convex = true;
  return out;
}

/** The round pads and vias of a layer: [x, y, radius]. */
export function roundsOf(items) {
  return items.flatMap((it) => (it.ap ? it.ap.circles.map(([x, y, r]) => [it.x + x, it.y + y, r]) : []));
}

/** Upright cylinders [x, y, radius, z0, z1], one shape drawn many times (a ground net has thousands of vias). */
function cylinders(list, material, open = false) {
  const g = new THREE.CylinderGeometry(1, 1, 1, list.length > 5000 ? 8 : ROUND, 1, open).rotateX(Math.PI / 2);
  const mesh = new THREE.InstancedMesh(g, material, list.length);
  const m = new THREE.Matrix4();
  list.forEach(([x, y, r, z0, z1], i) => mesh.setMatrixAt(i, m.makeScale(r, r, z1 - z0).setPosition(x, y, (z0 + z1) / 2)));
  return mesh;
}

/** The outlines of a layer's tracks and of its pads that are not round. */
export function outlinesOf(items) {
  const out = [];
  for (const it of items) {
    if (it.kind === 'track') {
      for (let i = 0; i + 3 < it.pts.length; i += 2) out.push(capsule(it.pts[i], it.pts[i + 1], it.pts[i + 2], it.pts[i + 3], it.width));
    } else if (it.kind !== 'zone') {
      for (const p of it.ap.polys) out.push(p.map((v, i) => v + (i % 2 ? it.y : it.x)));
      for (const [x1, y1, x2, y2, w] of it.ap.lines) out.push(capsule(it.x + x1, it.y + y1, it.x + x2, it.y + y2, w));
    }
  }
  return out;
}

/** A layer's zones as a sheet: a picture over their box, sharp enough for `px` pixels in all. */
function zoneSheet(zones, color, z, px) {
  const b = [Infinity, Infinity, -Infinity, -Infinity];
  for (const { box } of zones) { b[0] = Math.min(b[0], box[0]); b[1] = Math.min(b[1], box[1]); b[2] = Math.max(b[2], box[2]); b[3] = Math.max(b[3], box[3]); }
  const w = Math.max(b[2] - b[0], 0.01), h = Math.max(b[3] - b[1], 0.01);
  const s = Math.min(60, 4096 / w, 4096 / h, Math.sqrt(px / (w * h)));   // px per mm
  const c = document.createElement('canvas');
  c.width = Math.max(1, Math.ceil(w * s)); c.height = Math.max(1, Math.ceil(h * s));
  const g = c.getContext('2d');
  g.setTransform(c.width / w, 0, 0, -c.height / h, (-b[0] * c.width) / w, (b[3] * c.height) / h);
  g.fillStyle = '#fff';
  const path = new Path2D();
  for (const { pts } of zones) { path.moveTo(pts[0], pts[1]); for (let i = 2; i < pts.length; i += 2) path.lineTo(pts[i], pts[i + 1]); path.closePath(); }
  g.globalAlpha = ZONE_FILL;
  g.fill(path);
  g.globalAlpha = 1;
  g.strokeStyle = '#fff';
  g.lineWidth = 2 / s;
  g.beginPath();
  for (const { edges } of zones) for (let i = 0; i + 3 < (edges?.length || 0); i += 4) { g.moveTo(edges[i], edges[i + 1]); g.lineTo(edges[i + 2], edges[i + 3]); }
  g.stroke();
  const map = new THREE.CanvasTexture(c);
  map.anisotropy = 4;
  const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color, map, transparent: true, opacity: ZONE_OPACITY, side: THREE.DoubleSide, depthWrite: false, toneMapped: false }));
  m.position.set((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, z);
  return m;
}

/* ─── The net ──────────────────────────────────────────────────────────────── */

/**
 * A net's copper in the board. layers: [{id, color, items, lines}], `lines` its tracks joined, [{width, pts}], a zone
 * with its `edges`, [x1, y1, x2, y2, …];
 * heights: layerHeights(); holes: netHoles(). Returns {group, dispose()}.
 */
export function buildNetXray(layers, heights, holes) {
  const group = new THREE.Group();
  group.name = 'net-xray';
  const add = (mesh, layer, order) => { mesh.renderOrder = order; mesh.userData.layer = layer; group.add(mesh); return mesh; };
  // the board has been drawn: what follows is not hidden by it
  const fresh = new THREE.Mesh(new THREE.PlaneGeometry(1e-3, 1e-3), new THREE.MeshBasicMaterial({ transparent: true, colorWrite: false, depthWrite: false }));
  fresh.frustumCulled = false;
  fresh.onBeforeRender = (renderer) => renderer.clearDepth();
  fresh.raycast = () => {};
  add(fresh, null, 4);
  const sheets = layers.filter((l) => l.items.some((it) => it.kind === 'zone')).length;
  for (const l of layers) {
    const z = heights.z.get(l.id);
    if (!z || !l.items.length) continue;
    const zones = l.items.filter((it) => it.kind === 'zone');
    if (zones.length) add(zoneSheet(zones, l.color, (z[0] + z[1]) / 2, 24e6 / sheets), l.id, 5);
    // "transparent" only to be drawn after the see-through board, over it
    const material = () => new THREE.MeshBasicMaterial({ color: l.color, transparent: true, side: THREE.DoubleSide, toneMapped: false });
    const [z0, z1] = [z[0], Math.max(z[1], z[0] + MIN_COPPER_MM)];
    const lines = outlinesOf(l.items);
    if (lines.length) add(new THREE.Mesh(prisms(lines, z0, z1), material()), l.id, 8);
    const tracks = (l.lines || []).map((t) => ({ ...t, z: (z0 + z1) / 2 }));
    if (tracks.length) { add(ribbon(tracks, { color: RIM, px: LINE_PX, grow: 1.2, opacity: 0.7 }), l.id, 7); add(ribbon(tracks, { color: l.color, px: LINE_PX, wide: false }), l.id, 9); }
    const rounds = roundsOf(l.items);
    if (rounds.length) add(cylinders(rounds.map((c) => [...c, z0, z1]), material()), l.id, 8);
  }
  const barrels = holes.map((h) => ({ h, z0: heights.z.get(h.to)?.[0], z1: heights.z.get(h.from)?.[1] })).filter((b) => b.z0 < b.z1 && b.h.r > 0);
  const metal = () => new THREE.MeshStandardMaterial({ color: BARREL_CSS, metalness: 0.2, roughness: 0.5, transparent: true, side: THREE.DoubleSide });
  const round = barrels.filter(({ h }) => h.x2 === null);
  if (round.length) add(cylinders(round.map(({ h, z0, z1 }) => [h.x, h.y, h.r, z0, z1]), metal(), true), null, 8);
  const slots = barrels.filter(({ h }) => h.x2 !== null);
  for (const { h, z0, z1 } of slots) add(new THREE.Mesh(prisms([capsule(h.x, h.y, h.x2, h.y2, 2 * h.r)], z0, z1), metal()), null, 8);
  return {
    group,
    dispose() { group.traverse((o) => { o.geometry?.dispose(); o.material?.map?.dispose(); o.material?.dispose(); o.dispose?.(); }); },
  };
}

/** All tracks of a side, thin and faint in their layers' colours: what there is to click while one looks through the
 * board. tracks: [{id, color, lines}]. A group to keep, whatever net is selected. */
export function buildTracks(tracks, heights) {
  const group = new THREE.Group();
  group.name = 'tracks-xray';
  for (const l of tracks) {
    const z = heights.z.get(l.id);
    if (!z || !l.lines.length) continue;
    const mesh = ribbon(l.lines.map((t) => ({ ...t, z: (z[0] + z[1]) / 2 })), { color: l.color, px: 1, opacity: 0.3 });
    mesh.renderOrder = 6;
    group.add(mesh);
  }
  return { group, dispose() { group.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); }); } };
}

/** The net on the board as it is, not looked through: on each face its tracks there, and as dashes where it goes on
 * under it. `near`, `far`: the two colours. */
export function buildNetLines(layers, thickness, { near, far }) {
  const group = new THREE.Group();
  group.name = 'net-lines';
  const order = [...layers].sort((a, b) => depth(a.id) - depth(b.id));
  for (const [face, id, z] of [['top', 'F.Cu', thickness + 0.02], ['bottom', 'B.Cu', -0.02]]) {
    const of = (list) => list.flatMap((l) => (l.lines || []).map((t) => ({ ...t, z })));
    for (const [lines, color, dashPx] of [[of(order.filter((l) => l.id !== id)), far, DASH_PX], [of(order.filter((l) => l.id === id)), near, 0]]) {
      if (!lines.length) continue;
      for (const [k, o] of [[0, { color: RIM, px: LINE_PX, grow: 1, opacity: 0.6 }], [1, { color, px: LINE_PX, dashPx }]]) {
        const mesh = ribbon(lines, o);
        mesh.renderOrder = 4 + k + (dashPx ? 0 : 2);
        mesh.userData.face = face;
        group.add(mesh);
      }
    }
  }
  return { group, dispose() { group.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); }); } };
}
