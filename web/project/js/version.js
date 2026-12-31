// Which version of a board every view shows: base and head together (the view's own compare modes), or just
// one of them. One choice for the schematic, the layout, the 3D view and the tables; it stays when switching
// tab, sheet, layer or project, and is in every view's URL (ver=base | head).

export const VERSIONS = [['both', 'Compare'], ['base', 'Base'], ['head', 'Head']];

let chosen = 'both';
const listeners = new Set();

/** The only version an added or removed project has, or null when it has both. */
export function onlyVersion(project) {
  return project?.status === 'added' ? 'head' : project?.status === 'removed' ? 'base' : null;
}

/** 'both' | 'base' | 'head' for a project: its only version, else the choice. */
export function versionOf(project) { return onlyVersion(project) || chosen; }

export function setVersion(v) {
  if (v === chosen || !VERSIONS.some(([k]) => k === v)) return;
  chosen = v;
  for (const fn of listeners) fn(v);
}

/** The next choice (key c): Compare, Base, Head. */
export function cycleVersion() {
  const i = VERSIONS.findIndex(([k]) => k === chosen);
  setVersion(VERSIONS[(i + 1) % VERSIONS.length][0]);
}

/** ver= from a route's params; absent: keep the choice. */
export function versionFromParams(params) { if (params?.ver) setVersion(params.ver); }
/** The URL value: nothing for Compare. */
export const versionParam = () => (chosen === 'both' ? null : chosen);
/** Call fn(version) on every change; returns the unsubscribe function. */
export function onVersion(fn) { listeners.add(fn); return () => listeners.delete(fn); }
