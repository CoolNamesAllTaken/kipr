// A change entry of the contract as text, for the change list (changelist.js).
import { sayOf, sayText } from './say.js';

/**
 * Human text for a contract change entry: {title, detail}, and its `say` (say.js) with `where`, the layer it is on.
 * An entry without a say (a review made by an older kipr) is told by its other fields.
 */
export function describeChange(c) {
  const say = sayOf(c);
  if (say) return { title: say.title, detail: sayText(say, false), say, where: typeof c.layer === 'string' ? c.layer : '' };
  const ref = typeof c.ref === 'string' ? c.ref : typeof c.feature === 'string' ? c.feature : ''; // feature: a panel outline's tabs | frame
  const what = typeof c.what === 'string' ? c.what : '';
  let title = [ref, what].filter(Boolean).join(' ');
  if (!title) title = typeof c.kind === 'string' ? c.kind : 'change';
  const parts = [];
  if (c.base !== undefined || c.head !== undefined) parts.push(`${fmt(c.base)} → ${fmt(c.head)}`);
  if (typeof c.layer === 'string') parts.push(c.layer);
  if (typeof c.detail === 'string' && c.detail) parts.push(c.detail);
  return { title, detail: parts.join(' · ') };
}

function fmt(v) {
  if (v === null || v === undefined || v === '') return '∅';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}
