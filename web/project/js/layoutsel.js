// The selected net on the 2D board: its copper as contents on top of the dimmed picture (compare.js `top`),
// and what a click on the board means. Drawn from copper.js, by the same rules in every compare mode:
//   Real                the copper of the side looked at in amber; what goes on under it as blue dashes
//   Layers              in each layer's own colour, brightened. X-ray: every ticked layer in full. Opaque: the layer in
//                       front in full, the others as dashes
//   one layer selected  that layer in full, the others as dashes
//   Diff                the net's part of the layer's diff: only base red, only head green, both white; dashes elsewhere
// Dashes always mean: there, but not to be seen in the picture itself. Planes are drawn first and faint, tracks, vias
// and pads of all layers over them with a dark rim, so that no plane hides them, not even one of the net itself.
import { layerRank, paintOrder, brightColor } from './board.js';
import { paintCopper, hitsCopper, itemsBox, plainName } from './copper.js';

export const NET_COLORS = { near: '#ffc21a', far: '#4db8ff', removed: '#ff4d4d', added: '#35d05f', common: '#f2f2f2' };

/** [{layer, items, color, hidden}] in paint order for one version's net; `hidden`: not in the picture itself, so dashed.
 * `show`: {view: 'real' | 'layers', side: 'top' | 'bottom', look: 'opaque' | 'xray', layer (one selected) | null,
 * visible(l), front: the id of the ticked copper layer in front}. */
export function netPaint(net, { view, side = 'top', look = 'xray', layer = null, visible = () => true, front = null }) {
  const byLayer = new Map(net.map((n) => [n.layer, n]));
  const order = paintOrder([...byLayer.keys()].sort((a, b) => layerRank(a) - layerRank(b)), side).map((l) => byLayer.get(l));
  if (view === 'real' && !layer) return order.map((n) => ({ ...n, hidden: n.layer.side !== side, color: n.layer.side === side ? NET_COLORS.near : NET_COLORS.far }));
  const shown = (l) => (layer ? l.id === layer.id : visible(l) && (look === 'xray' || l.id === front));
  return order.map((n) => ({ ...n, hidden: !shown(n.layer), color: brightColor(n.layer) }));
}

const RIM = '#05070a';
const LINE_PX = 2.4; // no track thinner than this on the screen: at the size of a whole board most would be under one pixel
const DASH_PX = 8;

/** view2d content drawing a netPaint() list. */
export function netContent(v2, paint) {
  return v2.draw((ctx, job) => {
    const px = 1 / job.r;
    for (const p of paint) paintCopper(ctx, p.items, p.color, p.hidden ? { copper: false, zoneAlpha: 0.08 } : { copper: false, zoneAlpha: 0.2, edge: px });
    const line = { zones: false, minWidth: LINE_PX * px };
    for (const p of paint) paintCopper(ctx, p.items, RIM, { ...line, grow: 2 * px, alpha: 0.75 });
    for (const p of paint) paintCopper(ctx, p.items, p.color, { ...line, dash: p.hidden ? DASH_PX * px : 0 });
  });
}

/** view2d content of a net's diff on one layer: base and head items compared pixel by pixel. */
export function netDiffContent(v2, base, head) {
  return v2.draw((ctx, job) => {
    const m = ctx.getTransform();
    const canvas = (paint) => {
      const c = document.createElement('canvas');
      c.width = job.width; c.height = job.height;
      paint(c.getContext('2d'));
      return c;
    };
    const area = (items) => canvas((g) => { g.setTransform(m); paintCopper(g, items, '#000', { zoneAlpha: 1, minWidth: LINE_PX / job.r }); });
    const [b, h] = [area(base), area(head)];
    // one area within ('source-in') or without ('source-out') the other, in a colour
    const part = (of, op, other, color) => canvas((g) => {
      g.drawImage(other, 0, 0);
      g.globalCompositeOperation = op;
      g.drawImage(of, 0, 0);
      g.globalCompositeOperation = 'source-in';
      g.fillStyle = color;
      g.fillRect(0, 0, job.width, job.height);
    });
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalAlpha = 0.75;
    ctx.drawImage(part(h, 'source-in', b, NET_COLORS.common), 0, 0);
    ctx.globalAlpha = 1;
    ctx.drawImage(part(b, 'source-out', h, NET_COLORS.removed), 0, 0);
    ctx.drawImage(part(h, 'source-out', b, NET_COLORS.added), 0, 0);
    ctx.restore();
  });
}

/** World box {minX, minY, maxX, maxY} of nets ([{items}] lists), or null. */
export function netBounds(...nets) {
  const b = itemsBox(nets.flat().flatMap((n) => n.items));
  return b && { minX: b[0], minY: b[1], maxX: b[2], maxY: b[3] };
}

/** "GND has no copper on F.Cu. Dashed: In1.Cu." when the view on show has none of a net that exists, else null.
 * `paint`: netPaint() of it. */
export function netNote(name, net, paint, { layer = null, version = 'both' } = {}) {
  if (paint.some((p) => !p.hidden)) return null;
  const label = plainName(name);
  if (!net.length) return `${label} has no copper on the board${version === 'both' ? '' : ` in ${version}`}.`;
  const dashed = [...new Set(paint.map((p) => p.layer.id))].join(', ');
  return `${label} has no copper on ${layer ? layer.id : 'the ticked layers'}.${dashed ? ` Dashed: ${dashed}.` : ''}`;
}

/**
 * Everything under a point of the board, first what a click there means: [{kind: 'net', id, item, layer} |
 * {kind: 'part', id, box}], each net and part once. Pads, vias and tracks come before the parts whose outline is there,
 * and those before the zones (a plane lies under every part and over most tracks); right under the point before beside it.
 *   copper    createCopper(); found: found.js; side: 'base' | 'head'
 *   layers    the copper layers one can see, nearest first; below: those under them, which come after everything else
 *   world     the point in the gerbers' frame, kicad: in KiCad mm; at(layer): the point on that layer, when one looks at
 *             the board aslant; faces: the board sides whose parts count, the nearer one first
 *   selected  the id of the selected net: its lines are drawn over all others, so they are what is there
 */
export async function boardHits({ copper, found, side, layers, below = [], world, kicad, at = null, slack = 0, faces = ['top', 'bottom'], selected = null }) {
  const nets = async (among) => {
    const all = [];
    for (const [i, l] of among.entries()) {
      const [x, y] = at ? at(l) || [NaN, NaN] : world;
      for (const { item, d } of hitsCopper((await copper.layer(l, side)).items, x, y, slack)) all.push({ kind: 'net', id: item.net, item, layer: l, d, i });
    }
    const zone = (h) => h.item.kind === 'zone';
    return { things: all.filter((h) => !zone(h)).sort((a, b) => (a.d > 0) - (b.d > 0) || (a.d > 0 ? a.d - b.d : 0) || a.i - b.i), zones: all.filter(zone) };
  };
  const parts = [];
  for (const p of found?.parts.values() || []) {
    const boards = p.sides[side]?.boards || [];
    for (const b of boards) {
      const depth = faces.indexOf(b.side);
      if (!b.box || depth < 0) continue;
      const { x, y, w, h } = b.box;
      if (kicad[0] < x || kicad[0] > x + w || kicad[1] < y || kicad[1] > y + h) continue;
      // the nearer, then the smaller part; of a reference used more than once the copy that is there, not all of them
      parts.push({ kind: 'part', id: p.id, box: b.box, depth, area: w * h, copies: boards.length });
    }
  }
  parts.sort((a, b) => a.depth - b.depth || a.area - b.area || a.copies - b.copies);
  const [near, far] = [await nets(layers), await nets(below)];
  const own = [...near.things, ...far.things].filter((h) => h.id === selected);
  const seen = new Set();
  return [...own, ...near.things, ...parts, ...near.zones, ...far.things, ...far.zones]
    .filter((h) => { const k = `${h.kind}:${h.id}`; return !seen.has(k) && seen.add(k); })
    .map((h) => (h.kind === 'part' ? { kind: h.kind, id: h.id, box: h.box } : { kind: h.kind, id: h.id, item: h.item, layer: h.layer }));
}

/** What a click on a point of the board means: the first of boardHits(), or null. */
export async function boardHit(o) { return (await boardHits(o))[0] || null; }

const AGAIN_PX = 4;
const DOUBLE_MS = 350; // the second half of a double click is no second click
/**
 * Clicks that go down through the board: next(hits, spot, selected) is the hit a click takes: the first, and on the same
 * spot again the one below the last. A spot is {x, y: window px, at: [x, y], near: mm of the board, view, t}. The same
 * one: the pointer has not moved, or it is on the same place of the board (the first click opens the selection bar, which
 * moves the picture under the pointer). `view`: anything that names the picture; `t`: when it was clicked, ms (not when
 * its hits were there: the first look at a layer takes a while). `selected`: 'net:GND', what is selected now (picked
 * elsewhere meanwhile: from the first again). next.reset(): the picture was moved or zoomed.
 */
export function clickThrough() {
  let last = null;
  const key = (h) => (h ? `${h.kind}:${h.id}` : '');
  const next = (hits, { x, y, at, near, view, t }, selected = '') => {
    const same = last && last.view === view && key(last.hits[last.i]) === selected
      && (Math.hypot(x - last.x, y - last.y) <= AGAIN_PX || Math.hypot(at[0] - last.at[0], at[1] - last.at[1]) <= near);
    if (same && t - last.t <= DOUBLE_MS) last.t = t;
    else if (same && last.hits.length) last = { ...last, x, y, t, i: (last.i + 1) % last.hits.length };
    else last = { x, y, at, view, t, hits, i: 0 };
    return last.hits[last.i] || null;
  };
  next.reset = () => { last = null; };
  return next;
}

/** What a boardHit() is, in one line: "Pad U3.7 · net /SCL", "Track · net GND · In1.Cu · 0.25 mm", "Part R5 · 10k".
 * `below`: how many more there are, which another click goes on to. */
export function hitText(hit, entry = null, side = 'head', below = 0) {
  if (!hit) return '';
  const more = below ? `${below} more below` : null;
  if (hit.kind === 'part') return [`Part ${hit.id}`, entry?.sides[side]?.value, more].filter(Boolean).join(' · ');
  const { item, layer } = hit;
  const what = { pad: `Pad ${[item.ref, item.pin].filter(Boolean).join('.')}`.trim(), via: 'Via', track: 'Track', zone: 'Zone' }[item.kind];
  return [what, `net ${plainName(item.net)}`, item.kind === 'pad' || item.kind === 'via' ? null : layer.id,
    item.kind === 'track' ? `${+item.width.toFixed(3)} mm` : null, more].filter(Boolean).join(' · ');
}

/** A net's id in found.js for the name a gerber writes. */
export function netId(found, name) {
  if (!found || found.nets.has(name)) return name;
  for (const n of found.nets.keys()) if (plainName(n) === name) return n;
  return name;
}
