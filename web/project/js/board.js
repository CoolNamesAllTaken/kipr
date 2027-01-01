// Board model helpers for the layout view. Pure (no DOM): layer ordering, colours, the KiCad <-> gerber
// frame, and which layers make up a realistic face. Colours are renderer triples (0..1).
import { arr, obj, bbox, assetUrl } from './util.js';

// KiCad's default layer colours, for the per-layer view (dark background, like pcbnew).
const LAYER_COLOR = {
  'F.Cu': [0.78, 0.20, 0.20], 'B.Cu': [0.30, 0.50, 0.77], 'In1.Cu': [0.50, 0.78, 0.50], 'In2.Cu': [0.81, 0.49, 0.17],
  'In3.Cu': [0.96, 0.46, 0.66], 'In4.Cu': [0.58, 0.42, 0.95], 'In5.Cu': [0.25, 0.80, 0.80], 'In6.Cu': [0.85, 0.82, 0.25],
  'In7.Cu': [0.56, 0.80, 0.18], 'In8.Cu': [0.80, 0.30, 0.80], 'In9.Cu': [0.10, 0.72, 0.52], 'In10.Cu': [0.90, 0.80, 0.62],
  'In11.Cu': [0.93, 0.64, 0.55], 'In12.Cu': [0.60, 0.80, 1.0],
  'F.Mask': [0.85, 0.39, 1.0], 'B.Mask': [0.01, 1.0, 0.93], 'F.Paste': [0.71, 0.63, 0.63], 'B.Paste': [0.0, 0.76, 0.76],
  'F.SilkS': [0.95, 0.93, 0.63], 'B.SilkS': [0.91, 0.70, 0.65], 'F.Silkscreen': [0.95, 0.93, 0.63], 'B.Silkscreen': [0.91, 0.70, 0.65],
  'F.Fab': [0.69, 0.69, 0.69], 'B.Fab': [0.35, 0.36, 0.52], 'F.CrtYd': [1.0, 0.15, 0.89], 'B.CrtYd': [0.15, 0.91, 1.0],
  'F.Courtyard': [1.0, 0.15, 0.89], 'B.Courtyard': [0.15, 0.91, 1.0],
  'Edge.Cuts': [0.82, 0.82, 0.0], PTH: [0.86, 0.86, 0.86], NPTH: [0.55, 0.85, 0.95],
  'Dwgs.User': [0.76, 0.76, 0.76], 'Cmts.User': [0.35, 0.55, 0.9],
};
const KIND_COLOR = {
  copper: [0.8, 0.6, 0.2], mask: [0.5, 0.3, 0.8], paste: [0.7, 0.7, 0.72], silk: [0.95, 0.95, 0.9],
  outline: [0.82, 0.82, 0.0], fab: [0.6, 0.6, 0.65], courtyard: [0.9, 0.3, 0.8], user: [0.6, 0.6, 0.6], drill: [0.86, 0.86, 0.86],
};

// What a board looks like (from gentoo's palette.js): substrate, finishes, mask and silk colours.
export const FR4 = [0.79, 0.70, 0.49];
const FINISH = { enig: [0.85, 0.70, 0.30], hasl: [0.78, 0.78, 0.80], osp: [0.80, 0.55, 0.35], default: [0.84, 0.66, 0.30] };
const MASK = {
  green: [0.05, 0.32, 0.16], red: [0.55, 0.06, 0.06], blue: [0.05, 0.16, 0.45], black: [0.06, 0.06, 0.07],
  white: [0.92, 0.92, 0.90], yellow: [0.80, 0.70, 0.10], purple: [0.30, 0.10, 0.40], matte_black: [0.06, 0.06, 0.07],
};
const SILK = { white: [0.96, 0.96, 0.96], black: [0.08, 0.08, 0.08], yellow: [0.95, 0.85, 0.2] };

function colorFrom(v, table, fallback) {
  if (typeof v !== 'string') return fallback;
  const s = v.trim().toLowerCase().replace(/[\s-]+/g, '_');
  if (table[s]) return table[s];
  if (/^#[0-9a-f]{6}$/.test(s)) return [1, 3, 5].map((i) => parseInt(s.slice(i, i + 2), 16) / 255);
  return fallback;
}

export function boardStyle(board) {
  const b = obj(board) || {};
  return {
    mask: colorFrom(b.mask_color, MASK, MASK.green),
    silk: colorFrom(b.silk_color, SILK, SILK.white),
    copper: FINISH[String(b.finish || '').toLowerCase()] || FINISH.default,
    fr4: FR4,
  };
}

export function layerColor(layer) {
  const inner = /^In(\d+)\.Cu$/.exec(layer.id); // more than 12 inner layers: the colours again from the first
  return LAYER_COLOR[layer.id] || (inner && LAYER_COLOR[`In${((+inner[1] - 1) % 12) + 1}.Cu`]) || KIND_COLOR[layer.kind] || [0.6, 0.6, 0.6];
}

/** A layer's colour as bright as its hue allows (CSS): a selected net on its layers. */
export function brightColor(layer) {
  const c = layerColor(layer);
  const m = Math.max(...c, 0.01);
  return cssColor(c.map((v) => Math.min(1, v / m)));
}

export function cssColor(c, a = 1) {
  return `rgba(${c.map((v) => Math.round(v * 255)).join(', ')}, ${a})`;
}

/** Valid layers from the contract. */
export function layerList(pcb) {
  return arr(obj(pcb)?.layers).filter((l) => obj(l) && typeof l.id === 'string' && l.id.length < 80);
}

/** Physical copper index top -> bottom: F.Cu 0, In<n>.Cu n (numeric: In10 after In9), B.Cu last; null if not copper. */
export function copperIndex(id) {
  if (id === 'F.Cu') return 0;
  if (id === 'B.Cu') return 1000;
  const n = /^In(\d+)\.Cu$/.exec(id);
  return n ? +n[1] : null;
}

/**
 * Paint order bottom -> top: back side, inner copper from the bottom up (In<n> ... In2, In1: KiCad numbers
 * inner layers in stack order from the top), front, then outline and drills on top. Lists show it reversed
 * (top of the stack first).
 */
export function layerRank(l) {
  const kindRank = { copper: 0, mask: 1, paste: 2, silk: 3, fab: 4, courtyard: 5, user: 6 };
  if (l.kind === 'outline') return 400;
  if (l.kind === 'drill') return 500;
  const k = kindRank[l.kind] ?? 6;
  if (l.side === 'bottom') return 100 + (6 - k);
  if (l.side === 'inner') {
    const n = copperIndex(l.id);
    return 200 + (n !== null && n < 999 ? (999 - n) / 10 : 0);
  }
  if (l.side === 'top') return 300 + k;
  return 350 + k;
}

const natural = new Intl.Collator('en', { numeric: true });

/** Paint order (layerRank); equal ranks in reverse natural order, so the list (reversed) reads User.1, User.2, … User.10. */
export function sortLayers(layers) {
  return [...layers].sort((a, b) => layerRank(a) - layerRank(b) || natural.compare(b.id, a.id));
}

/** Paint order seen from a side of the board: from below the stack turns over, the bottom's layers come last.
 * `layers` as sortLayers() gives them; outline and through holes stay on top. Blind and buried holes (`span`) lie on
 * the layer they begin at, seen from this side: what is over that one covers them. */
export function paintOrder(layers, side) {
  const stack = (l) => ['top', 'inner', 'bottom'].includes(l.side);
  const out = side === 'bottom' ? [...layers.filter(stack).reverse(), ...layers.filter((l) => !stack(l))] : [...layers];
  for (const l of layers.filter((x) => x.span)) {
    const at = out.findIndex((x) => x.id === l.span[side === 'bottom' ? 1 : 0]);
    if (at < 0) continue;
    out.splice(out.indexOf(l), 1);
    out.splice(out.findIndex((x) => x.id === l.span[side === 'bottom' ? 1 : 0]) + 1, 0, l);
  }
  return out;
}

/** Layers that become part of the board, not drawings about it (fab, courtyard, comments, adhesive, User.N). */
export function isPhysical(l) {
  return ['copper', 'mask', 'paste', 'silk', 'outline', 'drill'].includes(l?.kind);
}

/** How opaque a layer is drawn in the Layers view: opaque as a sheet of colour, X-ray as film on a light table:
 * the more of the `coppers` are on show, the thinner each, so that the deepest one still shows through the pours. */
export function layerAlpha(l, look, coppers = 2) {
  if (look !== 'xray') return 1;
  return { copper: Math.max(0.3, 1 - 0.1 ** (1 / Math.max(coppers, 1))), mask: 0.3, paste: 0.45, silk: 0.8, fab: 0.7, courtyard: 0.7, user: 0.7, adhesive: 0.45 }[l.kind] ?? 1;
}

/** Documentation layers (fab, Dwgs/Cmts/Eco/User.N, Margin): drawn anywhere on the page, framed by their own extents. */
export function isDocLayer(l) {
  return l?.kind === 'fab' || l?.kind === 'user';
}

/** A doc layer's extent_mm (KiCad mm box of what it draws, both sides), or null. */
export function docExtent(l) {
  return isDocLayer(l) ? bbox(l.extent_mm) : null;
}

/** The stage frame: the board box (already with its margin) grown to cover `extents` (+2 mm each). */
export function frameBox(boardBox, extents = []) {
  return union([boardBox, ...extents.filter(Boolean).map((e) => grow(e, 2))]);
}

/** Layers shown by default in the per-layer view: copper, silk, outline, drills. */
export function defaultOn(l) {
  return ['copper', 'silk', 'outline', 'drill'].includes(l.kind);
}

/**
 * The layers of one realistic face, in paint order: substrate (outline), copper, mask, silk, paste, drills.
 * Returns {outline, copper, mask, silk, paste, drills[]} (entries may be null). Blind and buried vias (a drill
 * layer with a `span`) are no holes one can see through.
 */
export function faceLayers(layers, side) {
  const on = (kind) => layers.find((l) => l.kind === kind && l.side === side) || null;
  return {
    outline: layers.find((l) => l.kind === 'outline') || null,
    copper: on('copper'),
    mask: on('mask'),
    silk: on('silk'),
    paste: on('paste'),
    drills: layers.filter((l) => l.kind === 'drill' && !l.span),
  };
}

/** Gerber path of a layer on a side, or null. */
export function gerberOf(layer, side) {
  const p = obj(layer?.[side])?.gerber;
  return assetUrl(p) ? p : null;
}
export function svgOf(layer, side) {
  const p = obj(layer?.[side])?.svg;
  return assetUrl(p) ? p : null;
}

/** Board rect in KiCad mm {x, y, w, h}, from board.origin_mm + size_mm; null if not stated. */
export function boardRect(pcb) {
  const b = obj(obj(pcb)?.board);
  if (!b) return null;
  const o = b.origin_mm; const s = b.size_mm;
  return bbox(Array.isArray(o) && Array.isArray(s) ? [o[0], o[1], s[0], s[1]] : null);
}

/** KiCad coords of the gerber origin (default: gerbers in absolute KiCad coords, y negated). */
export function gerberOrigin(pcb) {
  const g = obj(obj(pcb)?.board)?.gerber_origin_mm;
  return Array.isArray(g) && g.length === 2 && g.every(Number.isFinite) ? g : [0, 0];
}

/** Gerber-frame bounds {minX, maxX, minY, maxY} of a KiCad-frame box. Gerber y = oy - kicad y. */
export function kicadBoxToGerber(box, origin = [0, 0]) {
  const [ox, oy] = origin;
  return { minX: box.x - ox, maxX: box.x + box.w - ox, minY: oy - (box.y + box.h), maxY: oy - box.y };
}

export function gerberPointToKicad(x, y, origin = [0, 0]) {
  return [x + origin[0], origin[1] - y];
}

/** Grow a box by `m` mm on every side. */
export function grow(b, m) {
  return { x: b.x - m, y: b.y - m, w: b.w + 2 * m, h: b.h + 2 * m };
}

/** Union of boxes (null entries ignored); null if none. */
export function union(boxes) {
  const bs = boxes.filter(Boolean);
  if (!bs.length) return null;
  const x0 = Math.min(...bs.map((b) => b.x)); const y0 = Math.min(...bs.map((b) => b.y));
  const x1 = Math.max(...bs.map((b) => b.x + b.w)); const y1 = Math.max(...bs.map((b) => b.y + b.h));
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

/** Where a layer differs, in mm, as the review has counted it (contract "Areas"): boxes, and how many there are. */
export function areasOf(layer) {
  const a = layer?.areas;
  if (!a || typeof a !== 'object' || !Number.isInteger(a.count) || a.count < 0) return layer?.status === 'unchanged' ? { count: 0, boxes: [] } : null;
  return { count: a.count, boxes: (Array.isArray(a.boxes) ? a.boxes : []).map(bbox).filter(Boolean) };
}
