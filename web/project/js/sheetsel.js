// What a click on a schematic sheet means: the net of the wire, pin or label there, or the part. Pure, so it
// is unit-tested in node.
import { segmentDistance } from './copper.js';

const inside = (b, x, y) => x >= b.x && x <= b.x + b.w && y >= b.y && y <= b.y + b.h;

/**
 * {kind, id, box} at a point of a sheet (sheet mm), or null; box: that place's (found.js). `slack`: how far
 * from a wire still counts, kept between 0.5 and 0.9 mm (the pins of KiCad's 1.27 mm grid stay apart).
 */
export function sheetHit(found, sheet, side, x, y, slack = 0.5) {
  const near = Math.min(0.9, Math.max(0.5, slack));
  let best = null; let d0 = Infinity;
  for (const n of found.nets.values()) {
    for (const p of n.sides[side]?.places || []) {
      if (p.sheet !== sheet || !inside({ x: p.box.x - near, y: p.box.y - near, w: p.box.w + 2 * near, h: p.box.h + 2 * near }, x, y)) continue;
      let d = Infinity;
      for (let i = 0; i + 3 < p.wires.length; i += 4) d = Math.min(d, segmentDistance(x, y, p.wires[i], p.wires[i + 1], p.wires[i + 2], p.wires[i + 3]));
      for (let i = 0; i + 1 < p.pins.length; i += 2) d = Math.min(d, Math.hypot(x - p.pins[i], y - p.pins[i + 1]));
      if (d > near && p.boxes.some((b) => inside(b, x, y))) d = near;
      if (d <= near && d < d0) { best = { kind: 'net', id: n.id, box: p.box }; d0 = d; }
    }
  }
  if (best) return best;
  let area = Infinity;
  for (const e of found.parts.values()) {
    for (const p of e.sides[side]?.places || []) {
      if (p.sheet !== sheet || !inside(p.box, x, y) || p.box.w * p.box.h >= area) continue;
      best = { kind: 'part', id: e.id, box: p.box }; area = p.box.w * p.box.h;
    }
  }
  return best;
}
