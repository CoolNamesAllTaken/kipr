// The words for a change, as the backend wrote them (kipr/project/say.py; docs/CONTRACT-project.md, "Say"): a
// line with before and after, and behind it the fields or the changed lines of a text. For every list of changes.
import { el, arr, obj } from './util.js';

const str = (v) => (typeof v === 'string' ? v : null);
const rows = (v, n) => arr(v).filter((r) => Array.isArray(r) && r.length === n && r.every((x) => x === null || typeof x === 'string'));

/** The say of a change entry, everything of the wrong type dropped, or null when it has none. */
export function sayOf(c) {
  const s = obj(c?.say);
  if (!s || str(s.title) === null) return null;
  return {
    title: s.title, is: rows(s.is, 3), note: str(s.note) || '', fields: rows(s.fields, 3),
    lines: rows(s.lines, 2).filter(([sign, t]) => (sign === '-' || sign === '+') && t !== null),
    moreLines: Number.isInteger(s.more_lines) && s.more_lines > 0 ? s.more_lines : 0,
  };
}

/** One difference as plain text: "10K DNP → 4.7K", "footprint R_0402 → R_0603", "added 100nF", "moved 1.20 mm". */
const pairText = ([of, b, h]) => [of, b !== null && h !== null ? `${b} → ${h}` : b ?? h].filter(Boolean).join(' ');

/** A say as plain text; `title`: with what it is about. */
export function sayText(s, title = true) {
  const lines = s.lines.map(([sign, t]) => `${sign === '-' ? '−' : '+'} ${t}`);
  return [title ? s.title : '', [...s.is.map(pairText), ...lines].join(', ')].filter(Boolean).join(' ');
}

/** "old → new" with the old struck through and the new in green; either may be null. */
export const pair = (b, h) => [b !== null && b !== '' ? el('del', {}, b) : null, b && h ? ' → ' : null, h !== null && h !== '' ? el('ins', {}, h) : null];

const one = ([of, b, h]) => [of ? el('span', { class: 'say-of' }, of) : null, of && (b || h) ? ' ' : null, pair(b, h)];
const LINES = 8; // changed lines of a text that are shown without a click

const lineEls = (lines) => lines.map(([sign, t]) => el('span', { class: 'say-row' }, el('span', { class: 'say-sign' }, sign === '-' ? '−' : '+'),
  el(sign === '-' ? 'del' : 'ins', {}, t)));

/** The row of a change: what it is about and the first difference, then the others, part numbers and changed lines. */
export function sayLine(s, where = '') {
  const [first, ...rest] = s.is.filter(([of], i) => !(i && of === 'part number' && s.note) && !(i && of === 'supplier number' && s.note)); // the note has the new numbers, the fields both
  return [
    el('span', { class: 'say-line' }, el('span', { class: 'change-title' }, s.title), first ? [' ', one(first)] : null, where ? el('span', { class: 'say-where' }, ` ${where}`) : null),
    rest.length ? el('span', { class: 'say-also' }, rest.map((r, i) => [i ? ', ' : null, one(r)])) : null,
    s.note ? el('span', { class: 'say-note' }, s.note) : null,
    s.lines.length ? el('span', { class: 'say-lines' }, lineEls(s.lines.slice(0, LINES))) : null,
  ];
}

/** What a click opens under the row, or null: the fields that differ, or the rest of the lines. `opened`: the open ones. */
export function sayMore(s, opened, key) {
  if (!s) return null;
  const hidden = s.lines.slice(LINES);
  if (!s.fields.length && !hidden.length && !s.moreLines) return null;
  const n = hidden.length + s.moreLines;
  const box = el('details', { class: 'say-more', open: opened?.has(key) || null },
    el('summary', {}, s.fields.length ? 'Show fields' : `Show ${n} more line${n === 1 ? '' : 's'}`),
    s.fields.length ? el('table', { class: 'say-fields' }, el('tbody', {}, s.fields.map(([k, b, h]) => el('tr', {}, el('th', { scope: 'row' }, k), el('td', {}, pair(b, h)))))) : null,
    hidden.length ? el('div', { class: 'say-lines' }, lineEls(hidden)) : null,
    s.moreLines ? el('p', { class: 'muted small' }, `${s.moreLines} more changed line${s.moreLines === 1 ? ' is' : 's are'} not in this review.`) : null);
  box.addEventListener('toggle', () => { if (box.open) opened?.add(key); else opened?.delete(key); });
  return box;
}
