// Mount point for the 3D PCBA diff module, which lives in ../pcba3d/ (built separately).
// Its contract: pcba3d/index.js exports async mountPcba3d(el, project, baseUrl) -> {destroy()}.
// From file:// ES modules can't load, so there it is pcba3d/pcba3d.bundle.js (a classic script built by
// pcba3d/build_offline.mjs, run by site.py) setting window.KIPR_PCBA3D = {mountPcba3d}; it loads its own
// data packs. If the module (or, offline, its bundle) is missing, show a placeholder.
import { el, clear, obj, fetchText, OFFLINE, loadOfflineBundle, fillViewport } from './util.js';
import { boxesShown, setBoxesShown, toggleBoxes, onBoxes } from './boxes.js';
import { maskShown, setMaskShown, onMask } from './mask.js';
import { versionOf } from './version.js';
import { selection, select, selectionKey, takeMove, onSelection } from './selection.js';
import { loadFound, foundEntry } from './found.js';
import { layerList, brightColor } from './board.js';
import { xrayShown, setXray, onXray } from './xray.js';
import { debounce } from './util.js';
import { createCopper, paintCopper, plainName, trackLines } from './copper.js';
import { NET_COLORS, netBounds, boardHits, clickThrough, hitText, netId } from './layoutsel.js';

export function createPcba3dView(project, container, ctx) {
  const host = el('div', { class: 'pcba3d-host' });
  container.append(host);
  let stopFill = fillViewport(host, { watch: [ctx.head] });
  let parked = false; // another tab is open: nothing moves here until one comes back
  let missed = false; // something was picked meanwhile
  let stops = [];
  let handle = null;
  let destroyed = false;
  const placeholder = (...msg) => clear(host).append(el('div', { class: 'empty' }, ...msg));

  const baseUrl = new URL('./', document.baseURI).href;
  const serveHint = () => placeholder('The 3D view needs a web server here: run ', el('code', {}, 'python3 serve.py'), ' in this folder and open the address it prints.');
  const options = {
    version: versionOf(project), mask: maskShown(), xray: xrayShown(),
    onSelect: (ref, { frame }) => select(ref ? { kind: 'part', id: ref } : null, { bring: frame }),
    onBoard: (at) => { boardClick(at); },
    onHint: (at) => boardHint(at),
    onView: () => writeView(),
    mode: ctx.route.params.mode,
    parts: false, // the change list is beside it
  };
  // the address names the compare mode and where one looks from, once it was moved by hand
  const writeView = debounce(() => { if (!destroyed && !parked && handle?.view) ctx.setRoute({ params: { mode: handle.mode === 'side' ? null : handle.mode, cam: handle.camera() } }); }, 250);
  host.append(el('div', { class: 'loading' }, 'Loading 3D view…'));
  let version = null; // that the module shows
  function setVersion(v) { version = v; handle?.setVersion?.(v); }
  const mount = async (mod) => {
    clear(host);
    const h = await mod.mountPcba3d(host, project, baseUrl, options);
    if (destroyed) { h?.destroy?.(); return; }
    handle = h;
    setVersion(versionOf(project)); // picked while the module was loading
    stops = [syncToggle(host, 'markers', { get: boxesShown, set: setBoxesShown, on: onBoxes }), syncToggle(host, 'mask', { get: maskShown, set: setMaskShown, on: onMask }),
      onSelection(() => { applySelection(); }), onXray((on) => { h?.setXray?.(on); noteNet(); }), ctx.changes.on(() => { applyChange(); })];
    h?.setXray?.(xrayShown());
    host.viewer3d = h; // for tests and scripts
    markReady(host, h);
    // the parts are there once the models are
    Promise.all([loadFound(project), h?.ready]).then(([f]) => {
      found = f;
      if (destroyed) return;
      applySelection();
      const went = applyChange();
      if (ctx.route.params.cam && !went) h?.setCamera?.(ctx.route.params.cam);
    });
  };
  if (OFFLINE) {
    loadOfflineBundle().then(async (mod) => {
      if (destroyed) return;
      if (!mod) { serveHint(); return; }
      await mount(mod);
    }).catch(() => { if (!destroyed) serveHint(); });
  } else {
    import('../pcba3d/index.js')
      .then(async (mod) => {
        if (destroyed) return;
        if (typeof mod.mountPcba3d !== 'function') { placeholder('3D module has no mountPcba3d().'); return; }
        await mount(mod);
      })
      .catch((e) => {
        if (destroyed) return;
        console.warn('pcba3d module unavailable:', e); // eslint-disable-line no-console
        placeholder('The 3D PCBA view is not included in this build.');
      });
  }

  // --- the selected part or net (selection.js)
  const copper = createCopper(layerList(obj(project.pcb)), fetchText);
  let found = null;
  let token = 0;
  let shownNet = null; // the key of the net on the board
  let netNow = null; // {id, nets: {base, head}}: its copper on every layer, once read
  const outer = (side) => copper.layers.find((l) => l.side === side) || null;

  async function applySelection() {
    if (parked) { missed = true; return; }
    if (!handle?.view || !found || destroyed) return;
    const mine = ++token;
    const sel = selection();
    const move = takeMove();
    const entry = foundEntry(found, sel);
    if (sel?.kind !== 'net') {
      if (shownNet) { handle.setNet(null); shownNet = null; netNow = null; ctx.setNote?.(null); }
      if (sel && entry && Object.values(entry.sides).some((s) => s?.boards.length)) handle.focus(sel.id, { frame: move });
      else if (!ctx.changes.entry) handle.clearSelection();
      return;
    }
    const id = entry?.id ?? sel.id;
    // first what is on the board's faces, then the inner layers (the note, the zoom, the X-ray)
    const read = async (among) => Object.fromEntries(await Promise.all(['base', 'head'].map(async (s) => [s, await copper.net(id, s, among)])));
    let nets = await read(copper.layers.filter((l) => l.side !== 'inner'));
    if (destroyed || mine !== token) return;
    const on = (s, face) => nets[s].find((n) => n.layer === outer(face))?.items || [];
    const draw = (s, face) => (on(s, face).length ? (g) => paintCopper(g, on(s, face), NET_COLORS.near, { zoneAlpha: 0.7 }) : null);
    if (shownNet !== selectionKey(sel)) {
      const faces = (s) => ({ top: draw(s, 'top'), bottom: draw(s, 'bottom') });
      const layers = async (s) => (await copper.net(id, s)).map(({ layer, items }) => ({ id: layer.id, color: brightColor(layer), items, lines: trackLines(items) }));
      const tracks = async (s) => (await copper.tracks(s)).map(({ layer, lines }) => ({ id: layer.id, color: brightColor(layer), lines }));
      handle.setNet({ id, base: faces('base'), head: faces('head'), layers, tracks, colors: { near: NET_COLORS.near, far: NET_COLORS.far } });
      shownNet = selectionKey(sel);
    }
    nets = await read();
    if (destroyed || mine !== token) return;
    netNow = { id, nets };
    noteNet();
    const v = versionOf(project);
    const shown = v === 'both' ? ['head', 'base'] : [v];
    const outside = ['top', 'bottom'].filter((f) => shown.some((s) => on(s, f).length));
    const b = netBounds(...shown.map((s) => nets[s]));
    if (move && b) handle.focusNet(b, outside.length === 1 ? outside[0] : null);
  }

  /** The picked change: its part, selected and, when it is asked for, gone to (then true). */
  function applyChange() {
    if (parked) { missed = true; return false; }
    if (!handle?.view || !found || destroyed || selection()) return false;
    const now = ctx.changes.now('pcba3d');
    if (now?.entry.ref && handle.focus(now.entry.ref, { frame: now.bring })) return now.bring;
    handle.clearSelection();
    return false;
  }

  /** Only the outer layers can be seen on the 3D board: say so when the net has copper elsewhere (the X-ray shows it). */
  function noteNet() {
    if (!netNow) return;
    const { id, nets } = netNow;
    const v = versionOf(project);
    const shown = v === 'both' ? ['head', 'base'] : [v];
    const all = shown.flatMap((s) => nets[s]);
    const inner = new Set(all.filter((n) => n.layer.side === 'inner').map((n) => n.layer.id));
    const outside = all.some((n) => n.layer.side !== 'inner');
    ctx.setNote?.(!all.length ? `${plainName(id)} has no copper on the board.`
      : inner.size && !xrayShown() ? `${outside ? 'Also on' : 'Only on'} inner layer${inner.size === 1 ? '' : 's'} ${[...inner].join(', ')}.` : null);
  }

  /** What is under a point of the board (viewer.js pickClient), first what a click there takes. Looked through, every
   * layer counts, each where the line of sight meets it; else the side one sees, and under that the others. */
  async function boardHitsAt({ side, face, x, y, layers, slack }) {
    const v = versionOf(project);
    const from = side === 'base' || side === 'head' ? side : v === 'both' ? 'head' : v;
    const points = new Map((layers || []).map((p) => [p.id, [p.x, p.y]]));
    const near = outer(face);
    const sight = [...points.keys()].map((id) => copper.layers.find((l) => l.id === id)).filter(Boolean);
    const through = xrayShown() && !!netNow;
    const hits = await boardHits({ copper, found: null, side: from, layers: through ? sight : [near].filter(Boolean), below: through ? [] : sight.filter((l) => l !== near), through,
      world: [x, y], kicad: [x, -y], at: (l) => points.get(l.id) || [x, y], slack, selected: netNow ? plainName(netNow.id) : null });
    return hits.map((h) => ({ ...h, id: netId(found, h.id) }));
  }

  /** A click on the board: the net of the copper there; on the same spot again: the one below that. */
  const through = clickThrough();
  async function boardClick(at) {
    if (!found) return;
    const t = performance.now();
    const hits = await boardHitsAt(at);
    if (destroyed) return;
    const hit = through(hits, { x: at.clientX, y: at.clientY, at: [at.x, at.y], near: 1.4 * at.slack, t, view: `${at.side},${at.camera}` }, selectionKey());
    select(hit && { kind: 'net', id: hit.id }, { bring: false });
  }
  /** What a click there takes, in a line, while a net is selected (its copper is read already). */
  async function boardHint(at) {
    if (!found || !netNow) return '';
    const hits = await boardHitsAt(at);
    return hits[0]?.hidden ? '' : hitText(hits[0], null, hits[0]?.side, hits[1]);
  }

  return {
    destroy() { destroyed = true; writeView.cancel(); stopFill(); for (const s of stops) s(); try { handle?.destroy?.(); } catch { /* module teardown errors are not ours */ } },
    focusRef(ref) { handle?.focus?.(ref); },
    /** Compare, or base / head alone (version.js): the camera and the selection stay. */
    setVersion(v) { setVersion(v); applySelection(); },
    onParams(p) {
      if (p.mode && p.mode !== handle?.mode) handle?.setMode?.(p.mode);
      if (p.cam && p.cam !== handle?.camera?.()) handle?.setCamera?.(p.cam);
    },
    /** Another tab opens: the loaded boards stay, nothing is drawn. */
    park() { parked = true; missed = false; writeView.cancel(); stopFill(); },
    /** Back in the tab: as it was, with what was picked or switched meanwhile. */
    resume(context) {
      ctx = context;
      parked = false;
      stopFill = fillViewport(host, { watch: [ctx.head] });
      if (handle && versionOf(project) !== version) setVersion(versionOf(project)); // only what is different: each draws the boards again
      if (handle?.mode && ctx.route.params.mode && ctx.route.params.mode !== handle.mode) handle.setMode(ctx.route.params.mode);
      noteNet();
      if (missed) { applySelection(); applyChange(); }
    },
    onKey(e) {
      if (e.key === 'b') { toggleBoxes(); return true; }
      if (e.key === 'x' && selection()?.kind === 'net') { setXray(!xrayShown()); return true; }
      return false;
    },
  };
}

/** A checkbox of the module follows a choice kept outside it (boxes.js, mask.js), and sets it. */
function syncToggle(host, key, { get, set, on }) {
  const cb = host.querySelector(`input[data-toggle="${key}"]`);
  if (!cb) return () => {};
  const apply = (v) => {
    if (cb.checked === v) return;
    cb.checked = v;
    cb.dispatchEvent(new Event('change'));
  };
  cb.addEventListener('change', () => { if (cb.checked !== get()) set(cb.checked); });
  apply(get());
  return on(apply);
}

/** host[data-ready] = number of viewer errors once the module has loaded its data (for tests and scripts). */
function markReady(host, h) {
  Promise.resolve(h?.ready).then(() => { host.dataset.ready = String((h?.errors || []).length); }, () => { host.dataset.ready = 'failed'; });
}
