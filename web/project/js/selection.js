// The selected part or net: one selection for every view. Picked in the "Find part or net" list, on a board,
// on a sheet or in a table; each view highlights it its own way. In the URL as part=R5 or net=/VBUS.
// A selection can have several places in the schematic; which of them is on show is kept here too.

let current = null; // {kind: 'part' | 'net', id}
let place = null; // index into its places; null: not chosen yet (the schematic starts on the open sheet)
let move = false; // the next view that applies the selection also brings it into view
const listeners = new Set();
const placeListeners = new Set();

export const selection = () => current;
/** 'part:R5', '' for none. */
export const selectionKey = (s = current) => (s ? `${s.kind}:${s.id}` : '');

/**
 * Select {kind, id} or null. `bring`: also bring it into view (a pick from a list; not a click on it, it is
 * on show already). `at`: the place that was clicked.
 */
export function select(sel, { bring = true, at = null } = {}) {
  const next = (sel?.kind === 'net' || sel?.kind === 'part') && sel.id ? { kind: sel.kind, id: String(sel.id) } : null;
  if (selectionKey(next) === selectionKey() && place === at && !(bring && next)) return;
  current = next;
  place = at;
  move = !!next && bring;
  for (const fn of [...listeners]) fn(current);
}

/** Whether to bring the selection into view now; asking takes the request. */
export function takeMove() { const v = move; move = false; return v; }
/** Bring the selection into view again, or in the view that opens next. */
export function askMove() { move = !!current; }
export function moveAgain() { if (current) { askMove(); for (const fn of [...listeners]) fn(current); } }

export const placeNow = () => place;
/** Show place i of the selection; `quiet`: only say so (the view is there already). */
export function setPlace(i, { quiet = false } = {}) {
  place = i;
  for (const fn of [...placeListeners]) fn(i);
  if (!quiet) moveAgain();
}

/** part= / net= from a route's params; absent: keep the selection. Returns whether it named one. */
export function selectionFromParams(params) {
  if (!params?.part && !params?.net) return false;
  select(params.part ? { kind: 'part', id: params.part } : { kind: 'net', id: params.net }, { bring: false, at: selectionKey() === (params.part ? `part:${params.part}` : `net:${params.net}`) ? place : null });
  return true;
}
export const selectionParams = () => ({ part: current?.kind === 'part' ? current.id : null, net: current?.kind === 'net' ? current.id : null });
/** Call fn(selection) on every change and on every request to bring it into view; returns the unsubscribe function. */
export function onSelection(fn) { listeners.add(fn); return () => listeners.delete(fn); }
export function onPlace(fn) { placeListeners.add(fn); return () => placeListeners.delete(fn); }
