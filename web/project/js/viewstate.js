// View state that survives navigation: route param merging, stepping through layers / sheets, the last
// route of each tab, and the short notes shown when the kept compare mode does not fit the newly selected
// layer or sheet. Pure (no DOM) so it can be unit-tested.
//
// URL params (besides route.js's mode, c, view, q, ...), written and read with boarddd/view2d's
// formatRegion / parseRegion / formatSlider / parseSlider:
//   z=cx,cy,w    zoomed region: centre (KiCad mm) and visible width (mm) of the first pane; absent: fitted
//   sw=0.3       swipe divider position (0..1), in swipe mode; absent: as it is (the sliders are shared)
//   op=0.7       onion skin head opacity (0..1), in onion mode; absent: as it is
// and the layout's (layoutView, layoutParams):
//   view=real | layers, side=top | bottom (which side is looked at, in both views)
//   show=parts,paste        Real: what is on the board; absent: as it is
//   look=xray               Layers: see-through; absent: opaque
//   on=F.Cu,B.Cu | all | none   Layers: the ticked layers; absent: copper, silkscreen, outline and holes

/** params with `patch` merged over them; null / undefined / '' values remove a key. */
export function mergeParams(params, patch) {
  const out = { ...(params || {}), ...(patch || {}) };
  for (const [k, v] of Object.entries(out)) if (v === null || v === undefined || v === '') delete out[k];
  return out;
}

/** Two world boxes of the same size (sheets: keep the zoom when stepping between equal paper sizes). */
export function sameSize(a, b, tolMm = 0.5) {
  return !!a && !!b && Math.abs(a.w - b.w) <= tolMm && Math.abs(a.h - b.h) <= tolMm;
}

const oneOf = (v, list) => (list.includes(v) ? v : null);

/**
 * What a route says about the layout: {view: 'real' | 'layers', side: 'top' | 'bottom', look: 'opaque' | 'xray',
 * show: {parts, paste}, on: [layer ids] | 'all' | 'default'}, null for what it leaves open. In older addresses
 * view=top | bottom was the realistic board, or with a layer that layer alone, and view=layers was seen from the top.
 */
export function layoutView(params = {}, item = null) {
  const p = params || {};
  const old = oneOf(p.view, ['top', 'bottom']);
  const view = item ? 'layers' : old ? 'real' : oneOf(p.view, ['real', 'layers']);
  const show = typeof p.show === 'string' ? p.show.split(',') : null;
  const on = typeof p.on === 'string' && p.on ? p.on : null;
  return {
    view,
    side: oneOf(p.side, ['top', 'bottom']) ?? old ?? (p.view === 'layers' ? 'top' : null),
    look: oneOf(p.look, ['opaque', 'xray']) ?? (view === 'layers' && p.view ? 'opaque' : null),
    show: show && { parts: show.includes('parts'), paste: show.includes('paste') },
    on: on === 'all' ? 'all' : on === 'none' ? [] : on ? on.split(',') : view === 'layers' && p.view === 'layers' ? 'default' : null,
  };
}

/** The route params of the layout's state; `on`: the ticked layer ids. */
export function layoutParams({ view, side, look, show, on }, layers, defaultOn) {
  const real = view === 'real';
  const ids = layers.map((l) => l.id);
  const ticked = ids.filter((id) => on.includes(id));
  const usual = layers.filter(defaultOn).map((l) => l.id);
  const same = ticked.length === usual.length && ticked.every((id) => usual.includes(id));
  return {
    view, side,
    show: real ? ['parts', 'paste'].filter((k) => show[k]).join(',') || 'none' : null,
    look: !real && look === 'xray' ? 'xray' : null,
    on: real || same ? null : !ticked.length ? 'none' : ticked.length === ids.length ? 'all' : ticked.join(','),
  };
}

/** The item `d` steps from `cur` in `list`; wraps around with `wrap`, else stops at the ends. */
export function stepItem(list, cur, d, wrap = false) {
  if (!list.length) return null;
  const i = list.indexOf(cur);
  if (i < 0) return list[d > 0 ? 0 : list.length - 1];
  const j = i + d;
  if (wrap) return list[((j % list.length) + list.length) % list.length];
  return list[Math.min(Math.max(j, 0), list.length - 1)];
}

// Params that are not a tab's own state: these are the same for every view (boxes.js, version.js, selection.js,
// mask.js, xray.js); at= is a one-off "zoom here" from a link.
const NOT_REMEMBERED = new Set(['boxes', 'at', 'ver', 'part', 'net', 'change', 'mask', 'xray']);

/** Remember a project tab's route (item + params) in `mem` (a Map), so going back to that tab restores it. */
export function rememberRoute(mem, r) {
  if (!r?.slug || !r.tab) return mem;
  const params = Object.fromEntries(Object.entries(r.params || {}).filter(([k]) => !NOT_REMEMBERED.has(k)));
  mem.set(`${r.slug}|${r.tab}`, { item: r.item ?? null, params });
  return mem;
}

/** The route to open for a project tab: the remembered one, else the tab's default. */
export function routeFor(mem, slug, tab) {
  const m = mem.get(`${slug}|${tab}`);
  return { slug, tab, item: m?.item ?? null, params: { ...(m?.params || {}) } };
}

/**
 * Note for the selected PCB layer under the kept compare mode, or null when the combination is fine.
 * solo: a layer is selected (every mode shows it alone); otherwise only Diff shows a single layer.
 * version: 'base' / 'head' while only that one is shown (version.js).
 */
export function layerNote(layer, mode, { bothSides = true, solo = true, version = 'both' } = {}) {
  if (!layer || typeof layer.id !== 'string' || (mode !== 'diff' && !solo)) return null;
  const id = layer.id;
  if (version !== 'both') {
    const only = layer.status === 'added' ? 'head' : layer.status === 'removed' ? 'base' : null;
    return bothSides && only && only !== version ? `${id} is only in ${only}.` : null;
  }
  const diff = mode === 'diff';
  if (layer.refilled === true) return `Zones of ${id} were filled again. No visible change.`;
  if (layer.status === 'unchanged') return `${id} is identical in base and head${diff ? ': the diff shows no changes' : ''}.`;
  if (bothSides && layer.status === 'added') return `${id} is only in head: ${diff ? 'all of it shows as added' : 'the base side is empty'}.`;
  if (bothSides && layer.status === 'removed') return `${id} is only in base: ${diff ? 'all of it shows as removed' : 'the head side is empty'}.`;
  return null;
}

/** Note for a schematic sheet under the kept compare mode, or null. */
export function sheetNote(sheet, mode, { hasBase = true, hasHead = true, bothSides = true, version = 'both' } = {}) {
  if (!sheet) return null;
  if (version !== 'both') {
    if (hasBase === hasHead || (version === 'head' ? hasHead : hasBase)) return null;
    return `This sheet is only in ${hasHead ? 'head (added)' : 'base (removed)'}.`;
  }
  if (bothSides && hasBase !== hasHead && (hasBase || hasHead)) {
    const only = hasHead ? 'head (added)' : 'base (removed)';
    if (mode === 'diff') return `This sheet is only in ${only}: all of it shows as ${hasHead ? 'added' : 'removed'}.`;
    return `This sheet is only in ${only}: the ${hasHead ? 'base' : 'head'} side is empty.`;
  }
  if (mode === 'diff' && sheet.status === 'unchanged') return 'This sheet is identical in base and head: the diff shows no changes.';
  return null;
}

/**
 * What a diff says about how much differs: "top: 3 changed areas on F.Cu, F.Paste", "B.Cu: 2 zones refilled, no visible
 * change". Never a zero: the change list beside it may have a change there that no drawing shows. `on`: [{id, count}]
 * of the layers compared, `refills`: zones on them that were only filled again, `names`: say which layers.
 */
export function areasText(what, on, { refills = 0, names = false } = {}) {
  const n = on.reduce((a, l) => a + l.count, 0);
  const zones = refills ? `${refills} zone${refills === 1 ? '' : 's'} refilled, no visible change` : '';
  if (!n) return zones ? `${what}: ${zones}` : '';
  return [`${what}: ${n} changed area${n === 1 ? '' : 's'}${names ? ` on ${on.filter((l) => l.count).map((l) => l.id).join(', ')}` : ''}`, zones].filter(Boolean).join(' · ');
}
