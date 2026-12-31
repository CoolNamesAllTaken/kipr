// The selected net on the 2D board: its copper as contents on top of the dimmed picture (compare.js `top`),
// and what a click on the board means. Drawn from copper.js, by the same rules in every compare mode:
//   Top / Bottom        the copper of that side in amber, all other layers under it in blue
//   Layers, one layer   the layers on show, each in its own colour, brightened
//   Diff                the net's part of the layer's diff: only base red, only head green, both white
import { layerRank, layerColor, cssColor } from './board.js';
import { paintCopper, hitCopper, itemsBox, plainName } from './copper.js';

export const NET_COLORS = { near: '#ffc21a', far: '#4db8ff', removed: '#ff4d4d', added: '#35d05f', common: '#f2f2f2' };

/** A layer colour, as bright as its hue allows. */
function bright(c) {
  const m = Math.max(...c, 0.01);
  return cssColor(c.map((v) => Math.min(1, v / m)));
}

/** [{layer, items, color, alpha}] in paint order for one side's net. `show`: {view, layer (one selected) | null, visible(l)}. */
export function netPaint(net, { view, layer = null, visible = () => true }) {
  const order = [...net].sort((a, b) => layerRank(a.layer) - layerRank(b.layer));
  if (layer) return order.filter((n) => n.layer.id === layer.id).map((n) => ({ ...n, color: bright(layerColor(n.layer)), alpha: 1 }));
  if (view === 'layers') return order.filter((n) => visible(n.layer)).map((n) => ({ ...n, color: bright(layerColor(n.layer)), alpha: 0.9 }));
  const near = view === 'bottom' ? 'bottom' : 'top';
  return [...order.filter((n) => n.layer.side !== near).map((n) => ({ ...n, color: NET_COLORS.far, alpha: 0.6 })),
    ...order.filter((n) => n.layer.side === near).map((n) => ({ ...n, color: NET_COLORS.near, alpha: 1 }))];
}

/** view2d content drawing a netPaint() list. */
export function netContent(v2, paint) {
  return v2.draw((ctx) => { for (const p of paint) paintCopper(ctx, p.items, p.color, { alpha: p.alpha }); });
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
    const area = (items) => canvas((g) => { g.setTransform(m); paintCopper(g, items, '#000', { zoneAlpha: 1 }); });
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

/** "GND has no copper on F.Cu." when the view on show has none of a net that exists, else null. */
export function netNote(name, net, paint, { layer = null, version = 'both' } = {}) {
  if (paint.length) return null;
  const label = plainName(name);
  if (!net.length) return `${label} has no copper on the board${version === 'both' ? '' : ` in ${version}`}.`;
  return layer ? `${label} has no copper on ${layer.id}.` : `${label} has no copper on the ticked layers.`;
}

/**
 * What is under a point of the board: {kind: 'net' | 'part', id} or null. A pad, via or track first, then the
 * part whose outline is there, then a copper zone (the ground pour lies under every part).
 *   copper  createCopper(); found: found.js; side: 'base' | 'head'; layers: the copper layers on show, front first
 *   world   the point in the gerbers' frame, kicad: in KiCad mm; faces: the board sides whose parts count
 */
export async function boardHit({ copper, found, side, layers, world, kicad, slack = 0, faces = ['top', 'bottom'] }) {
  let zone = null;
  for (const l of layers) {
    const hit = hitCopper((await copper.layer(l, side)).items, world[0], world[1], slack);
    if (hit && hit.kind !== 'zone') return { kind: 'net', id: hit.net };
    zone = zone || hit;
  }
  let part = null; let area = Infinity; let copies = Infinity;
  for (const p of found?.parts.values() || []) {
    const boards = p.sides[side]?.boards || [];
    for (const b of boards) {
      if (!b.box || !faces.includes(b.side)) continue;
      const { x, y, w, h } = b.box;
      if (kicad[0] < x || kicad[0] > x + w || kicad[1] < y || kicad[1] > y + h) continue;
      // the smaller part; of a reference used more than once the copy that was clicked, not all of them
      if (w * h > area || (w * h === area && boards.length >= copies)) continue;
      part = p; area = w * h; copies = boards.length;
    }
  }
  if (part) return { kind: 'part', id: part.id };
  return zone ? { kind: 'net', id: zone.net } : null;
}

/** A net's id in found.js for the name a gerber writes. */
export function netId(found, name) {
  if (!found || found.nets.has(name)) return name;
  for (const n of found.nets.keys()) if (plainName(n) === name) return n;
  return name;
}
