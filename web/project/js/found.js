// What can be found in a project: its parts and nets with where they are, on both sides. From the backend's
// index (contract "Find": pins, places on the sheets), the board's components and the BOM. Pure but for
// loadFound(), so it is unit-tested in node.
import { arr, obj, bbox, fetchText } from './util.js';
import { plainName } from './copper.js';

const SIDES = ['base', 'head'];
const natural = new Intl.Collator('en', { numeric: true, sensitivity: 'base' });

/** [what the part is listed as on a side, its reference there]: contract components, `ref` and `designator`. */
function namesOn(c, side) {
  const s = obj(c[side]);
  if (typeof s?.ref === 'string') return [s.ref, typeof s.designator === 'string' ? s.designator : s.ref];
  return [c.ref, typeof c.designator === 'string' ? c.designator : c.ref];
}

/** Nets people look for first: named ones, then KiCad's "Net-(R1-Pad1)", then unconnected pins. */
const netRank = (name) => (/^(.*-)?unconnected-\(/.test(name) ? 2 : /^(.*-)?Net-\(/.test(name) ? 1 : 0);

function placeOf(p, sheets) {
  const sheet = sheets[p?.s];
  const box = bbox(p?.box);
  if (typeof sheet !== 'string' || !box) return null;
  const nums = (v) => arr(v).filter(Number.isFinite);
  return { sheet, box, wires: nums(p.wires), pins: nums(p.pins), boxes: arr(p.boxes).map(bbox).filter(Boolean) };
}

/**
 * {parts, nets}: Maps of
 *   parts  ref -> {kind: 'part', id, sides: {base, head}}, a side {value, footprint, boards, places, other} or
 *          null. A side is the part its version calls `ref`: a renumbered part is under both of its references.
 *          boards: [{side: 'top' | 'bottom', box}] (KiCad mm), its footprints; several when the reference is
 *          used more than once (each copy also has an entry of its own, "R7·2").
 *          other: what the other version calls that footprint, when it has another reference there
 *   nets   name -> {kind: 'net', id, sides: {base, head}}, a side {pins, places} or null
 * places: [{sheet, box, wires, pins, boxes}] in sheet mm.
 */
export function buildFound(project, files = {}) {
  const parts = new Map();
  const nets = new Map();
  const at = (map, kind, id) => {
    if (!map.has(id)) map.set(id, { kind, id, sides: { base: null, head: null } });
    return map.get(id);
  };
  const part = (id, side) => {
    const p = at(parts, 'part', id);
    p.sides[side] = p.sides[side] || { value: '', footprint: '', boards: [], places: [], other: null };
    return p.sides[side];
  };
  const text = (v) => (typeof v === 'string' ? v : '');
  const copies = []; // [copy's entry, the entry of the reference it shares, side]
  for (const c of arr(obj(project?.pcba3d)?.components)) {
    if (typeof c?.ref !== 'string' || !c.ref) continue;
    const names = { base: namesOn(c, 'base'), head: namesOn(c, 'head') };
    for (const side of SIDES) {
      const s = obj(c[side]);
      const [name, designator] = names[side];
      if (!s || !name) continue;
      const other = names[side === 'base' ? 'head' : 'base'][0];
      for (const id of new Set([name, designator])) {
        const p = part(id, side);
        p.value = p.value || text(s.value); p.footprint = p.footprint || text(s.footprint);
        p.boards.push({ side: s.side === 'bottom' ? 'bottom' : 'top', box: bbox(s.bbox_mm) });
        if (id === name && obj(c[side === 'base' ? 'head' : 'base']) && other && other !== name) p.other = other;
      }
      if (designator !== name) copies.push([part(name, side), part(designator, side)]);
    }
  }
  for (const r of arr(obj(project?.bom)?.rows)) {
    for (const ref of arr(r?.refs)) {
      for (const side of SIDES) {
        const s = obj(r?.[side]);
        if (!s || typeof ref !== 'string') continue;
        const p = part(ref, side);
        p.value = p.value || text(s.value); p.footprint = p.footprint || text(s.footprint);
      }
    }
  }
  for (const side of SIDES) {
    const f = obj(files[side]);
    if (!f) continue;
    const sheets = arr(f.sheets);
    for (const [ref, v] of Object.entries(obj(f.parts) || {})) {
      const p = part(ref, side);
      p.value = p.value || text(v?.value); p.footprint = p.footprint || text(v?.footprint);
      p.places = arr(v?.at).map((a) => placeOf({ s: a?.[0], box: arr(a).slice(1) }, sheets)).filter(Boolean);
    }
    for (const [name, v] of Object.entries(obj(f.nets) || {})) {
      at(nets, 'net', name).sides[side] = { pins: arr(v?.pins).filter((x) => typeof x === 'string'), places: arr(v?.at).map((a) => placeOf(a, sheets)).filter(Boolean) };
    }
  }
  for (const [copy, whole] of copies) copy.places = whole.places; // the sheets know the reference only
  const sorted = (map, rank) => new Map([...map].sort((a, b) => rank(a[0]) - rank(b[0]) || natural.compare(a[0], b[0])));
  return { parts: sorted(parts, () => 0), nets: sorted(nets, netRank) };
}

/** The entry of a selection, or null. A net is also found by the name the gerbers write. */
export function foundEntry(found, sel) {
  if (!found || !sel) return null;
  if (sel.kind === 'part') return found.parts.get(sel.id) || null;
  const exact = found.nets.get(sel.id);
  if (exact) return exact;
  const name = plainName(sel.id);
  for (const n of found.nets.values()) if (plainName(n.id) === name) return n;
  return null;
}

/** The side an entry exists on alone ('base' | 'head'), else null. */
export function onlySide(entry) {
  const { base, head } = entry?.sides || {};
  return base && !head ? 'base' : head && !base ? 'head' : null;
}

/** A renumbered part: {name, side}, what the other version calls it; null for all others. `version`: the one on show. */
export function otherName(entry, version = 'both') {
  if (entry?.kind !== 'part') return null;
  const side = version === 'both' ? (entry.sides.head ? 'head' : 'base') : entry.sides[version] ? version : onlySide(entry);
  const name = side && entry.sides[side]?.other;
  return name ? { name, side: side === 'base' ? 'head' : 'base' } : null;
}

/** An entry's data for the version on show: that side's, for 'both' head's, else base's. */
export function sideData(entry, version) {
  if (!entry) return null;
  return version === 'both' ? entry.sides.head || entry.sides.base : entry.sides[version];
}

/** Its places in the schematic for the version on show. */
export function placesOf(entry, version) {
  if (version === 'both' && entry?.sides.head && !entry.sides.head.places.length) return entry.sides.base?.places || [];
  return sideData(entry, version)?.places || [];
}

/** One line about an entry: value and footprint (and how often it is on the board), or the number of pins. */
export function entryDetail(entry, version = 'both') {
  const d = sideData(entry, version) || sideData(entry, 'both');
  if (!d) return '';
  // a net that only the board's copper names has no pins listed
  if (entry.kind === 'net') return d.pins.length ? `${d.pins.length} pin${d.pins.length === 1 ? '' : 's'}` : '';
  return [d.value, d.footprint.split(':').pop(), d.boards.length > 1 ? `${d.boards.length} on the board` : ''].filter(Boolean).join(' · ');
}

/** Entries matching every word of `q` (name, value, footprint), best first: {rows, total}. */
export function searchFound(found, q, { kind = 'all', limit = 200 } = {}) {
  const words = String(q || '').trim().toLowerCase().split(/\s+/).filter(Boolean);
  const whole = words.join(' ');
  const lists = [...(kind === 'net' ? [] : [found.parts]), ...(kind === 'part' ? [] : [found.nets])];
  const hits = [];
  for (const map of lists) {
    for (const e of map.values()) {
      const name = e.id.toLowerCase();
      let rank = 0;
      if (words.length) {
        const plain = plainName(name);
        const short = plain.split('/').pop();
        if (name === whole || plain === whole || short === whole) rank = 0;
        else if (name.startsWith(whole) || short.startsWith(whole)) rank = 1;
        else if (words.every((w) => plain.includes(w))) rank = 2;
        else {
          const hay = e.kind === 'part' ? SIDES.map((s) => (e.sides[s] ? `${e.sides[s].value} ${e.sides[s].footprint}` : '')).join(' ').toLowerCase() : '';
          if (!hay || !words.every((w) => name.includes(w) || hay.includes(w))) continue;
          rank = 3;
        }
      }
      hits.push([rank, hits.length, e]);
    }
  }
  hits.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  return { rows: hits.slice(0, limit).map((h) => h[2]), total: hits.length };
}

/**
 * Why the selection can't be seen in a tab for the version on show, or null: "R5 is only in head.",
 * "R5 is not on the board."
 */
export function missingText(entry, sel, tab, version) {
  if (!entry) return sel.kind === 'part' ? `There is no part ${sel.id} in this project.` : `There is no net ${plainName(sel.id)} in this project.`;
  const name = entry.kind === 'net' ? plainName(entry.id) : entry.id;
  const only = onlySide(entry);
  if (only && version !== 'both' && version !== only) {
    const other = otherName(entry, version);
    return other ? `${name} is called ${other.name} in ${version}.` : `${name} is only in ${only}.`;
  }
  if (tab === 'schematic' && !placesOf(entry, version).length) return `${name} is not in the schematic.`;
  if ((tab === 'layout' || tab === 'pcba3d') && entry.kind === 'part') {
    const on = version === 'both' ? SIDES : [version];
    if (!on.some((s) => entry.sides[s]?.boards.length)) return `${name} is not on the board.`;
  }
  return null;
}

// --- loading: once per project

const loaded = new Map();
/** The project's {parts, nets}; without the index files (an older review) from what the review itself has. */
export function loadFound(project) {
  if (!loaded.has(project.slug)) {
    const read = (side) => {
      const path = obj(project.find)?.[side];
      return typeof path === 'string' ? fetchText(path).then((t) => JSON.parse(t)).catch(() => null) : Promise.resolve(null);
    };
    loaded.set(project.slug, Promise.all(SIDES.map(read)).then(([base, head]) => buildFound(project, { base, head })));
  }
  return loaded.get(project.slug);
}
