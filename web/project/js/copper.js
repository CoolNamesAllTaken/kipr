// The copper of a board by net and part, read from the gerbers the viewer already has: KiCad writes the net
// (%TO.N), the part and its pin (%TO.P) of every pad, track, via and zone into them (Gerber X2). Used to
// highlight a net and to find what was clicked. Drawn with a 2D canvas, so it works without WebGL2 too.
//
// Everything is in the gerbers' own frame (mm, y up), which is view2d's world and the 3D board's x / y.
// parseCopper() and the hit test are pure (no DOM), so they are unit-tested in node.

/** A net or reference as written in a gerber attribute, or KiCad's own escapes ("{slash}") -> plain text. */
export function plainName(s) {
  let out = String(s ?? '');
  if (out.includes('\\u')) out = out.replace(/\\u([0-9a-fA-F]{4})/g, (_, h) => String.fromCharCode(parseInt(h, 16)));
  if (out.includes('{')) out = out.replace(/\{(slash|backslash|lt|gt|colon|dblquote|quote|brace|space|bar)\}/g, (_, k) => ESCAPES[k]);
  return out;
}
const ESCAPES = { slash: '/', backslash: '\\', lt: '<', gt: '>', colon: ':', dblquote: '"', quote: "'", brace: '{', space: ' ', bar: '|' };

const NO_NET = new Set(['', 'N/C']);

// --- apertures: what a flash (D03) draws, as circles [x, y, r], polygons [x, y, ...] and round-ended lines
// [x1, y1, x2, y2, width] around the flash point

/** Value of an aperture macro expression: numbers, $n, + - x / and parentheses. */
export function macroValue(expr, vars) {
  let i = 0;
  const s = expr.replace(/\s+/g, '');
  const atom = () => {
    if (s[i] === '-') { i++; return -atom(); }
    if (s[i] === '+') { i++; return atom(); }
    if (s[i] === '(') { i++; const v = sum(); i++; return v; }
    if (s[i] === '$') { i++; let n = ''; while (s[i] >= '0' && s[i] <= '9') n += s[i++]; return vars[+n] ?? 0; }
    const m = /^\d*\.?\d+|^\d+\.?/.exec(s.slice(i));
    if (!m) { i = s.length; return 0; }
    i += m[0].length;
    return +m[0];
  };
  const product = () => {
    let v = atom();
    while (s[i] === 'x' || s[i] === 'X' || s[i] === '/') { const op = s[i++]; const w = atom(); v = op === '/' ? v / w : v * w; }
    return v;
  };
  const sum = () => {
    let v = product();
    while (s[i] === '+' || s[i] === '-') { const op = s[i++]; const w = product(); v = op === '-' ? v - w : v + w; }
    return v;
  };
  const v = sum();
  return Number.isFinite(v) ? v : 0;
}

const turned = (pts, deg) => {
  if (!deg) return pts;
  const a = (deg * Math.PI) / 180; const c = Math.cos(a); const s = Math.sin(a);
  const out = [];
  for (let i = 0; i + 1 < pts.length; i += 2) out.push(pts[i] * c - pts[i + 1] * s, pts[i] * s + pts[i + 1] * c);
  return out;
};
const rectangle = (w, h, x = 0, y = 0) => [x - w / 2, y - h / 2, x + w / 2, y - h / 2, x + w / 2, y + h / 2, x - w / 2, y + h / 2];

/** Counter-clockwise: every shape turns the same way, so overlapping ones fill as one (nonzero rule). */
function ccw(p) {
  let a = 0;
  for (let i = 0, j = p.length - 2; i < p.length; j = i, i += 2) a += p[j] * p[i + 1] - p[i] * p[j + 1];
  if (a >= 0) return p;
  const out = new Array(p.length);
  for (let i = 0; i < p.length; i += 2) { out[p.length - 2 - i] = p[i]; out[p.length - 1 - i] = p[i + 1]; }
  return out;
}

function macroShapes(body, params) {
  const vars = [0, ...params];
  const shapes = { circles: [], polys: [], lines: [] };
  for (const raw of body) {
    const set = /^\$(\d+)=(.+)$/.exec(raw);
    if (set) { vars[+set[1]] = macroValue(set[2], vars); continue; }
    const v = raw.split(',').map((e, i) => (i ? macroValue(e, vars) : e.trim()));
    const code = v[0];
    if (code === '1' && v[1]) { const [x, y] = turned([v[3], v[4]], v[5] || 0); shapes.circles.push([x, y, v[2] / 2]); }
    else if (code === '20' && v[1]) {
      const [, , w, x1, y1, x2, y2, rot] = v;
      const l = Math.hypot(x2 - x1, y2 - y1);
      if (l < 1e-9 || w <= 0) continue;
      const nx = (-(y2 - y1) / l) * (w / 2); const ny = ((x2 - x1) / l) * (w / 2);
      shapes.polys.push(ccw(turned([x1 + nx, y1 + ny, x2 + nx, y2 + ny, x2 - nx, y2 - ny, x1 - nx, y1 - ny], rot || 0)));
    } else if (code === '21' && v[1]) shapes.polys.push(ccw(turned(rectangle(v[2], v[3], v[4], v[5]), v[6] || 0)));
    else if (code === '4' && v[1]) shapes.polys.push(ccw(turned(v.slice(3, 3 + 2 * (v[2] + 1)), v[3 + 2 * (v[2] + 1)] || 0)));
    else if (code === '5' && v[1]) shapes.polys.push(ccw(turned(regular(v[5], v[2], 0, v[3], v[4]), v[6] || 0)));
  }
  return shapes;
}

function regular(d, n, rot, x = 0, y = 0) {
  const out = [];
  for (let i = 0; i < n; i++) { const a = ((rot + (360 * i) / n) * Math.PI) / 180; out.push(x + (d / 2) * Math.cos(a), y + (d / 2) * Math.sin(a)); }
  return out;
}

function aperture(name, params, macros) {
  const p = params.map(Number);
  let s = { circles: [], polys: [], lines: [] };
  if (name === 'C') s.circles.push([0, 0, p[0] / 2]);
  else if (name === 'R') s.polys.push(rectangle(p[0], p[1]));
  else if (name === 'O') {
    const [w, h] = p; const d = Math.min(w, h);
    s.lines.push(w >= h ? [-(w - d) / 2, 0, (w - d) / 2, 0, d] : [0, -(h - d) / 2, 0, (h - d) / 2, d]);
  } else if (name === 'P') s.polys.push(regular(p[0], p[1], p[2] || 0));
  else if (macros.has(name)) s = macroShapes(macros.get(name), p);
  const b = [Infinity, Infinity, -Infinity, -Infinity];
  const grow = (x, y, r = 0) => { b[0] = Math.min(b[0], x - r); b[1] = Math.min(b[1], y - r); b[2] = Math.max(b[2], x + r); b[3] = Math.max(b[3], y + r); };
  for (const [x, y, r] of s.circles) grow(x, y, r);
  for (const q of s.polys) for (let i = 0; i < q.length; i += 2) grow(q[i], q[i + 1]);
  for (const [x1, y1, x2, y2, w] of s.lines) { grow(x1, y1, w / 2); grow(x2, y2, w / 2); }
  return { ...s, box: b[0] <= b[2] ? b : [0, 0, 0, 0], width: name === 'C' ? p[0] : Math.max(b[2] - b[0], b[3] - b[1], 0) || 0, func: '' };
}

/** Points of an arc from (x0, y0) to (x1, y1) about (cx, cy), the start left out; `cw`: G02. */
function arcPoints(x0, y0, x1, y1, cx, cy, cw) {
  const r = Math.hypot(x0 - cx, y0 - cy);
  const a0 = Math.atan2(y0 - cy, x0 - cx);
  let sweep = Math.atan2(y1 - cy, x1 - cx) - a0;
  if (cw) { while (sweep >= -1e-9) sweep -= 2 * Math.PI; } else while (sweep <= 1e-9) sweep += 2 * Math.PI;
  const n = Math.max(2, Math.ceil(Math.abs(sweep) / (Math.PI / 24)));
  const out = [];
  for (let i = 1; i < n; i++) out.push(cx + r * Math.cos(a0 + (sweep * i) / n), cy + r * Math.sin(a0 + (sweep * i) / n));
  out.push(x1, y1);
  return out;
}

/**
 * One copper gerber -> its objects, in file order:
 *   {kind: 'pad' | 'via', net, ref, pin, x, y, ap, box}   ap: the aperture's {circles, polys, lines}
 *   {kind: 'track', net, pts: [x, y, ...], width, box}
 *   {kind: 'zone', net, pts: [x, y, ...], box}
 * box is [minX, minY, maxX, maxY]. net is '' where there is none. Clear (LPC) objects are left out.
 */
export function parseCopper(text) {
  const items = [];
  const macros = new Map();
  const apertures = new Map();
  let scale = 1e-6; let unit = 1;
  let net = ''; let ref = ''; let pin = ''; let func = '';
  let ap = null; let x = 0; let y = 0; let mode = 1; let dark = true;
  let region = null; // contour points while inside G36 / G37
  let track = null; // the polyline being drawn
  const n = text.length;

  const boxOf = (pts, m = 0) => {
    let a = Infinity; let b = Infinity; let c = -Infinity; let d = -Infinity;
    for (let i = 0; i < pts.length; i += 2) {
      if (pts[i] < a) a = pts[i]; if (pts[i] > c) c = pts[i];
      if (pts[i + 1] < b) b = pts[i + 1]; if (pts[i + 1] > d) d = pts[i + 1];
    }
    return [a - m, b - m, c + m, d + m];
  };
  const endTrack = () => {
    if (track && track.length >= 4 && ap && dark) items.push({ kind: 'track', net, ref, pin, pts: track, width: ap.width, box: boxOf(track, ap.width / 2) });
    track = null;
  };
  const endContour = () => {
    if (region && region.length >= 6 && dark) { const pts = ccw(region); items.push({ kind: 'zone', net, ref, pin, pts, box: boxOf(pts) }); }
  };

  const attribute = (body) => { // the text between the % signs
    if (body.startsWith('TO.N,')) { net = plainName(body.slice(5)); if (NO_NET.has(net)) net = ''; } else if (body.startsWith('TO.P,')) { const p = body.slice(5).split(','); ref = plainName(p[0]); pin = plainName(p[1]); } else if (body.startsWith('TO.C,')) { ref = plainName(body.slice(5)); pin = ''; } else if (body.startsWith('TD')) {
      const what = body.slice(2);
      if (!what || what === '.N') net = '';
      if (!what || what === '.P' || what === '.C') { ref = ''; pin = ''; }
      if (!what || what === '.AperFunction') func = '';
    } else if (body.startsWith('TA.AperFunction,')) func = body.slice(16);
    else if (body.startsWith('FS')) { const m = /X\d(\d)Y/.exec(body); if (m) scale = 10 ** -m[1]; } else if (body.startsWith('MO')) unit = body.startsWith('MOIN') ? 25.4 : 1;
    else if (body.startsWith('LP')) dark = body[2] !== 'C';
    else if (body.startsWith('AD')) {
      const m = /^ADD(\d+)([A-Za-z_.$][\w.$-]*)(?:,(.*))?$/.exec(body);
      if (m) { const a = aperture(m[2], (m[3] || '').split('X').filter(Boolean), macros); a.func = func; apertures.set(+m[1], unit === 1 ? a : inches(a)); }
    }
  };

  let i = 0;
  while (i < n) {
    const ch = text.charCodeAt(i);
    if (ch === 37) { // %...%
      const end = text.indexOf('%', i + 1);
      if (end < 0) break;
      const block = text.slice(i + 1, end);
      if (!/^T[OAFD]/.test(block) || track || region) { if (track) endTrack(); }
      if (block.startsWith('AM')) {
        const [name, ...body] = block.replace(/[\r\n]+/g, '').split('*');
        macros.set(name.slice(2), body.filter((s) => s && !/^0(\s|$)/.test(s)));
      } else for (const s of block.split('*')) { const t = s.trim(); if (t) attribute(t); }
      i = end + 1;
      continue;
    }
    if (ch <= 32 || ch === 42) { i++; continue; } // white space, *
    let end = text.indexOf('*', i);
    if (end < 0) end = n;
    if (ch === 88 || ch === 89 || ch === 73 || ch === 74) { // X Y I J: a coordinate, then D01 / D02 / D03
      let nx = x; let ny = y; let ci = 0; let cj = 0; let op = 0;
      let k = i;
      while (k < end) {
        const letter = text.charCodeAt(k++);
        let neg = false; let v = 0;
        let c = text.charCodeAt(k);
        if (c === 45) { neg = true; c = text.charCodeAt(++k); } else if (c === 43) c = text.charCodeAt(++k);
        while (c >= 48 && c <= 57 && k < end) { v = v * 10 + (c - 48); c = text.charCodeAt(++k); }
        if (neg) v = -v;
        if (letter === 88) nx = v * scale * unit; else if (letter === 89) ny = v * scale * unit;
        else if (letter === 73) ci = v * scale * unit; else if (letter === 74) cj = v * scale * unit;
        else if (letter === 68) op = v;
      }
      if (op === 2) {
        if (region) { endContour(); region = [nx, ny]; } else { endTrack(); track = [nx, ny]; }
      } else if (op === 1) {
        const to = mode === 1 ? [nx, ny] : arcPoints(x, y, nx, ny, x + ci, y + cj, mode === 2);
        if (region) { for (const v of to) region.push(v); } else { track = track || [x, y]; for (const v of to) track.push(v); }
      } else if (op === 3 && ap && dark) {
        endTrack();
        items.push({ kind: ap.func === 'ViaPad' ? 'via' : 'pad', net, ref, pin, x: nx, y: ny, ap, box: [nx + ap.box[0], ny + ap.box[1], nx + ap.box[2], ny + ap.box[3]] });
      }
      x = nx; y = ny;
    } else {
      const word = text.slice(i, end);
      const d = /^(?:G54)?D(\d+)$/.exec(word);
      if (d) { endTrack(); if (+d[1] >= 10) ap = apertures.get(+d[1]) || null; } else if (/^G0?1$/.test(word)) mode = 1; else if (/^G0?2$/.test(word)) mode = 2; else if (/^G0?3$/.test(word)) mode = 3;
      else if (word === 'G36') { endTrack(); region = []; } else if (word === 'G37') { endContour(); region = null; } else if (/^M0?2$/.test(word)) break;
    }
    i = end + 1;
  }
  endTrack();
  return items;
}

function inches(a) {
  const k = (list) => list.map((q) => q.map((v) => v * 25.4));
  return { ...a, circles: k(a.circles), polys: k(a.polys), lines: k(a.lines), box: a.box.map((v) => v * 25.4), width: a.width * 25.4 };
}

/** Items by a key ('net' or 'ref'): Map(name -> items). */
export function groupItems(items, key) {
  const out = new Map();
  for (const it of items) {
    if (!it[key]) continue;
    let list = out.get(it[key]);
    if (!list) out.set(it[key], list = []);
    list.push(it);
  }
  return out;
}

/** The box [minX, minY, maxX, maxY] of items, or null. */
export function itemsBox(items) {
  if (!items.length) return null;
  const b = [Infinity, Infinity, -Infinity, -Infinity];
  for (const { box } of items) { b[0] = Math.min(b[0], box[0]); b[1] = Math.min(b[1], box[1]); b[2] = Math.max(b[2], box[2]); b[3] = Math.max(b[3], box[3]); }
  return b;
}

// --- hit test

function inPolygon(p, x, y, ox = 0, oy = 0) {
  let inside = false;
  for (let i = 0, j = p.length - 2; i < p.length; j = i, i += 2) {
    const xi = p[i] + ox; const yi = p[i + 1] + oy; const xj = p[j] + ox; const yj = p[j + 1] + oy;
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

export function segmentDistance(x, y, x1, y1, x2, y2) {
  const dx = x2 - x1; const dy = y2 - y1;
  const l2 = dx * dx + dy * dy;
  const t = l2 ? Math.max(0, Math.min(1, ((x - x1) * dx + (y - y1) * dy) / l2)) : 0;
  return Math.hypot(x - x1 - t * dx, y - y1 - t * dy);
}

function touches(it, x, y, slack) {
  const b = it.box;
  if (x < b[0] - slack || x > b[2] + slack || y < b[1] - slack || y > b[3] + slack) return false;
  if (it.kind === 'zone') return inPolygon(it.pts, x, y);
  if (it.kind === 'track') {
    for (let i = 0; i + 3 < it.pts.length; i += 2) if (segmentDistance(x, y, it.pts[i], it.pts[i + 1], it.pts[i + 2], it.pts[i + 3]) <= it.width / 2 + slack) return true;
    return false;
  }
  const px = x - it.x; const py = y - it.y;
  return it.ap.circles.some(([cx, cy, r]) => Math.hypot(px - cx, py - cy) <= r + slack)
    || it.ap.lines.some(([x1, y1, x2, y2, w]) => segmentDistance(px, py, x1, y1, x2, y2) <= w / 2 + slack)
    || it.ap.polys.some((p) => inPolygon(p, px, py));
}

const HIT_ORDER = { pad: 0, via: 0, track: 1, zone: 2 };
/** The object with a net under a point: a pad or via before a track before a zone; null: none. */
export function hitCopper(items, x, y, slack = 0) {
  let best = null;
  for (const it of items) {
    if (!it.net || (best && HIT_ORDER[it.kind] >= HIT_ORDER[best.kind])) continue;
    if (touches(it, x, y, slack)) best = it;
    if (best && HIT_ORDER[best.kind] === 0) break;
  }
  return best;
}

// --- drawing

const drawn = new WeakMap(); // items list -> its paths, made once

function pathsOf(items) {
  let p = drawn.get(items);
  if (p) return p;
  p = { solid: new Path2D(), zones: new Path2D(), strokes: new Map() };
  const stroke = (w) => { const k = w.toFixed(4); if (!p.strokes.has(k)) p.strokes.set(k, new Path2D()); return p.strokes.get(k); };
  const poly = (path, q, ox = 0, oy = 0) => {
    path.moveTo(q[0] + ox, q[1] + oy);
    for (let i = 2; i < q.length; i += 2) path.lineTo(q[i] + ox, q[i + 1] + oy);
    path.closePath();
  };
  for (const it of items) {
    if (it.kind === 'zone') poly(p.zones, it.pts);
    else if (it.kind === 'track') {
      const s = stroke(it.width);
      s.moveTo(it.pts[0], it.pts[1]);
      for (let i = 2; i < it.pts.length; i += 2) s.lineTo(it.pts[i], it.pts[i + 1]);
    } else {
      for (const [x, y, r] of it.ap.circles) { p.solid.moveTo(it.x + x + r, it.y + y); p.solid.arc(it.x + x, it.y + y, r, 0, 2 * Math.PI); }
      for (const q of it.ap.polys) poly(p.solid, q, it.x, it.y);
      for (const [x1, y1, x2, y2, w] of it.ap.lines) { const s = stroke(w); s.moveTo(it.x + x1, it.y + y1); s.lineTo(it.x + x2, it.y + y2); }
    }
  }
  drawn.set(items, p);
  return p;
}

/** Fill `items` with a CSS colour on a 2D context mapped to mm (y up); zones at `zoneAlpha` of it. */
export function paintCopper(ctx, items, color, { alpha = 1, zoneAlpha = 0.55 } = {}) {
  if (!items.length) return;
  const p = pathsOf(items);
  ctx.save();
  ctx.fillStyle = color; ctx.strokeStyle = color; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  ctx.globalAlpha = alpha * zoneAlpha;
  ctx.fill(p.zones);
  ctx.globalAlpha = alpha;
  ctx.fill(p.solid);
  for (const [w, s] of p.strokes) { ctx.lineWidth = +w; ctx.stroke(s); }
  ctx.restore();
}

// --- a project's copper

/** Whether two copper gerbers are the same but for the header's dates and project revision: objects, nets and parts. */
export function sameCopper(a, b) {
  if (a === b) return true;
  const cut = (t) => { const i = t.search(/%MO(MM|IN)\*%/); return i < 0 ? 0 : i; }; // KiCad's header ends with the unit
  const [i, j] = [cut(a), cut(b)];
  const head = (t) => t.replace(/%TF[^%]*%|G04[^*]*\*/g, '').replace(/\s+/g, '');
  return a.length - i === b.length - j && head(a.slice(0, i)) === head(b.slice(0, j)) && a.slice(i) === b.slice(j);
}

/**
 * The copper of a project's layers, parsed when first asked for and kept.
 *   layers      the contract's pcb.layers
 *   read(path)  the text of a file in OUT (util.js fetchText)
 */
export function createCopper(layers, read) {
  const copper = layers.filter((l) => l.kind === 'copper');
  const cache = new Map();
  const pathOf = (l, side) => (typeof l[side]?.gerber === 'string' ? l[side].gerber : null);

  function parsed(path) {
    if (!cache.has(path)) {
      const p = Promise.resolve(read(path)).then(async (text) => {
        await new Promise((r) => { setTimeout(r); }); // big boards: let the page draw between layers
        const items = parseCopper(text);
        return { items, nets: groupItems(items, 'net'), parts: groupItems(items, 'ref') };
      });
      p.catch(() => cache.delete(path));
      cache.set(path, p);
    }
    return cache.get(path);
  }

  /** The file to read a side's layer from. "unchanged" means the same drawing: its nets and parts may have
   * other names. Only when those are the same too, head's file stands for both and is parsed once. */
  const shared = new Map();
  function fileOf(l, side) {
    const [own, head] = [pathOf(l, side), pathOf(l, 'head')];
    if (side === 'head' || !own || !head || l.status !== 'unchanged') return Promise.resolve(own);
    if (!shared.has(own)) {
      const p = Promise.all([read(own), read(head)]).then(([b, h]) => (sameCopper(b, h) ? head : own));
      p.catch(() => shared.delete(own));
      shared.set(own, p);
    }
    return shared.get(own);
  }

  /** {items, nets: Map, parts: Map} of one layer on a side; empty when the side has no such layer. */
  async function layer(l, side) {
    const path = await fileOf(l, side);
    return path ? parsed(path) : { items: [], nets: new Map(), parts: new Map() };
  }

  return {
    layers: copper,
    layer,
    /** [{layer, items}] of a net on a side, only the layers that have some; `among`: the layers to read (all). */
    async net(name, side, among = copper) {
      const key = plainName(name);
      const out = [];
      for (const l of among) {
        const items = (await layer(l, side)).nets.get(key);
        if (items) out.push({ layer: l, items });
      }
      return out;
    },
  };
}
