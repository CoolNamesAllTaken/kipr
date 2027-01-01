// The 3D view's X-ray of a selected net: off until switched on, then for every net picked in this visit; in the URL
// as xray=1. The switch is in the selection bar (finder.js), next to the net it is for.
let on = false;
const listeners = new Set();

export const xrayShown = () => on;
export function setXray(v) {
  if (!!v === on) return;
  on = !!v;
  for (const fn of [...listeners]) fn(on);
}
/** xray= from a route's params; absent: keep the choice. */
export function xrayFromParams(params) { if (params?.xray) setXray(params.xray === '1'); }
export const xrayParam = () => (on ? '1' : null);
/** Call fn(on) on every change; returns the unsubscribe function. */
export function onXray(fn) { listeners.add(fn); return () => listeners.delete(fn); }
