// The selected net on the 2D board: its copper as contents on top of the dimmed picture (compare.js `top`),
// and what a click on the board means. Drawn from copper.js, by the same rules in every compare mode:
//   Real                the copper of the side looked at in amber, all other layers under it in blue
//   Layers, one layer   the layers on show, each in its own colour, brightened
//   Diff                the net's part of the layer's diff: only base red, only head green, both white
import { layerRank, paintOrder, brightColor } from './board.js';
import { paintCopper, hitCopper, itemsBox, plainName } from './copper.js';

export const NET_COLORS = { near: '#ffc21a', far: '#4db8ff', removed: '#ff4d4d', added: '#35d05f', common: '#f2f2f2' };

/** [{layer, items, color, alpha}] in paint order for one version's net. `show`: {view: 'real' | 'layers',
 * side: 'top' | 'bottom', layer (one selected) | null, visible(l)}. */
export function netPaint(net, { view, side = 'top', layer = null, visible = () => true }) {
  const byLayer = new Map(net.map((n) => [n.layer, n]));
  const order = paintOrder([...byLayer.keys()].sort((a, b) => layerRank(a) - layerRank(b)), side).map((l) => byLayer.get(l));
  if (layer) return order.filter((n) => n.layer.id === layer.id).map((n) => ({ ...n, color: brightColor(n.layer), alpha: 1 }));
  if (view === 'layers') return order.filter((n) => visible(n.layer)).map((n) => ({ ...n, color: brightColor(n.layer), alpha: 0.9 }));
  const near = side;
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
 * What is under a point of the board: {kind: 'net', id, item, layer}, {kind: 'part', id, box} or null. A pad, via
 * or track first, then the part whose outline is there, then a copper zone (the ground pour lies under every part).
 *   copper  createCopper(); found: found.js; side: 'base' | 'head'; layers: the copper layers on show, front first
 *   world   the point in the gerbers' frame, kicad: in KiCad mm; faces: the board sides whose parts count, the
 *           nearer one first
 */
export async function boardHit({ copper, found, side, layers, world, kicad, slack = 0, faces = ['top', 'bottom'] }) {
  let zone = null;
  for (const l of layers) {
    const item = hitCopper((await copper.layer(l, side)).items, world[0], world[1], slack);
    if (!item) continue;
    const hit = { kind: 'net', id: item.net, item, layer: l };
    if (item.kind !== 'zone') return hit;
    zone = zone || hit;
  }
  let part = null; let box = null; let depth = Infinity; let area = Infinity; let copies = Infinity;
  for (const p of found?.parts.values() || []) {
    const boards = p.sides[side]?.boards || [];
    for (const b of boards) {
      if (!b.box || !faces.includes(b.side)) continue;
      const { x, y, w, h } = b.box;
      if (kicad[0] < x || kicad[0] > x + w || kicad[1] < y || kicad[1] > y + h) continue;
      // the smaller part; of a reference used more than once the copy that was clicked, not all of them
      const d = faces.indexOf(b.side);
      if (d > depth || (d === depth && (w * h > area || (w * h === area && boards.length >= copies)))) continue;
      part = p; box = b.box; depth = d; area = w * h; copies = boards.length;
    }
  }
  return part ? { kind: 'part', id: part.id, box } : zone;
}

/** What a boardHit() is, in one line: "Pad U3.7 · net /SCL", "Track · net GND · In1.Cu · 0.25 mm", "Part R5 · 10k". */
export function hitText(hit, entry = null, side = 'head') {
  if (!hit) return '';
  if (hit.kind === 'part') return [`Part ${hit.id}`, entry?.sides[side]?.value].filter(Boolean).join(' · ');
  const { item, layer } = hit;
  const what = { pad: `Pad ${[item.ref, item.pin].filter(Boolean).join('.')}`.trim(), via: 'Via', track: 'Track', zone: 'Zone' }[item.kind];
  return [what, `net ${plainName(item.net)}`, item.kind === 'pad' || item.kind === 'via' ? null : layer.id,
    item.kind === 'track' ? `${+item.width.toFixed(3)} mm` : null].filter(Boolean).join(' · ');
}

/** A net's id in found.js for the name a gerber writes. */
export function netId(found, name) {
  if (!found || found.nets.has(name)) return name;
  for (const n of found.nets.keys()) if (plainName(n) === name) return n;
  return name;
}
