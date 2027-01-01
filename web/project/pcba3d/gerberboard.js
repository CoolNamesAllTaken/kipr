// The board built from the fab outputs rather than taken from the GLB: Edge.Cuts outline
// extruded to the stackup's thickness, drilled and plated from the drill files, and both faces
// painted with the gerbers as the board will come back from the fab (mask colour, finish on
// exposed copper, silkscreen, see-through holes). facePictures() paints the same faces for the view's
// other states, all in that frame: without the solder mask, with the changed copper, outline and holes on
// top for the overlay modes (removed red, added green; the board under it stays as it looks), and with a
// net's copper on the dimmed board.
//
// The board itself is boarddd/board (web/vendor/boarddd: readFabFiles, buildGerberBoard,
// paintFaces, outlineGhost, buildPaste), drawn by boarddd/gerber from the same vendored copy.
// What stays here is kipr's: which of the contract's layers make the board, the stackup's colours
// and thickness, and the file:// WASM pack. Options: filled and capped holes up to a drill size
// (boarddd fillFab) and the solder paste as solids, built on demand.

import * as gerber from '../vendor/boarddd/src/gerber/index.js';
import * as wasmGlue from '../vendor/boarddd/third_party/wasm-gerber-renderer/core/wasm/wasm_gerber_processor.js';
import {
  readFabFiles, faceBounds, buildGerberBoard, paintFaces, buildPaste, canvasTexture, outlineGhost, outlinesDiffer, MAX_FACE_PX,
} from '../vendor/boarddd/src/board/index.js';
import { drillSizes } from '../vendor/boarddd/src/geom/index.js';

// The vendored wasm, relative to web/project/; also its key in the file:// pack offline/pcba3d-vendor.js
// (kipr/project/site.py PCBA3D_WASM).
export const OFFLINE_WASM_KEY = 'vendor/boarddd/third_party/wasm-gerber-renderer/core/wasm/wasm_gerber_processor_bg.wasm';
const WASM_URL = new URL(`../${OFFLINE_WASM_KEY}`, import.meta.url);
export const FAB_KINDS = new Set(['copper', 'mask', 'silk', 'paste', 'outline', 'drill']);   // the layers a board is built from
// boarddd/board takes the gerber implementation explicitly: the same module, so the bundle has one copy.
// Each picture is finished, and the page has had a turn, before the next one is begun or this one is read (it is kept, see
// makeRenderer): all of them in one go held the page for up to a minute and a half without a graphics card, and no tab took a click.
const inTurn = (draw) => async (renderer, ...args) => {
  const gl = renderer.getContext?.();
  await drawingDone(gl);
  const frame = await draw(renderer, ...args);
  await drawingDone(gl);
  return frame;
};
const GERBER = { ...gerber, renderFaceRaster: inTurn(gerber.renderFaceRaster), renderLayerDiff: inTurn(gerber.renderLayerDiff) };
// The changed copper over the board: brighter than any solder mask, with a dark edge, so green shows on green.
const CHANGE_STYLE = { removed: { color: [1, 0.25, 0.22], alpha: 1 }, added: { color: [0.24, 0.95, 0.4], alpha: 1 } };
const CHANGE_EDGE = '#0b0f14';
const NET_DIM = 'rgba(8, 10, 14, 0.68)';

/** Until the graphics process has done all it was given, without holding the page as readPixels() or getError() do. */
export async function drawingDone(gl) {
  const fence = gl?.fenceSync?.(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
  if (!fence) return;
  gl.flush();
  while (!gl.isContextLost() && gl.getSyncParameter(fence, gl.SYNC_STATUS) !== gl.SIGNALED) await new Promise((r) => { setTimeout(r, 10); });
  gl.deleteSync(fence);
}

function basename(path) {
  return String(path).split('/').pop();
}

/** boarddd/gerber's renderer on its own canvas, with the WASM from the vendored copy (or the pack). */
async function makeRenderer(assets) {
  let module_or_path = WASM_URL;
  if (assets.offline) module_or_path = new Uint8Array(await assets.bytes(OFFLINE_WASM_KEY));
  return gerber.createGerberRenderer(document.createElement('canvas'), {
    wasmModule: wasmGlue,
    wasmInitInput: { module_or_path },
    contextAttributes: { preserveDrawingBuffer: true },
  });
}

/** One side's fab files, [{name, text, plated?}]: the contract's outer copper, mask, silk, outline and drills. */
async function loadSideFiles(project, side, assets) {
  const layers = (project.pcb?.layers || []).filter((l) => l[side]?.gerber && FAB_KINDS.has(l.kind)
    && !(l.kind === 'copper' && l.side === 'inner') && !l.span);   // span: blind and buried vias, no holes to see through
  return Promise.all(layers.map(async (l) => {
    const name = basename(l[side].gerber);
    const file = { name, text: await assets.text(l[side].gerber) };
    if (l.kind === 'drill') file.plated = !/NPTH/i.test(l.id) && !/NPTH/i.test(name);
    return file;
  }));
}

/** A side's blind and buried holes, [{x, y, diameter, span: [first, last copper layer]}]: a drill file per pair of layers. */
export async function blindHoles(project, side, assets) {
  const files = (project.pcb?.layers || []).filter((l) => l.kind === 'drill' && Array.isArray(l.span) && l.span.length === 2 && l[side]?.gerber);
  const holes = await Promise.all(files.map(async (l) => gerber.parseExcellon(await assets.text(l[side].gerber)).map((x) => ({ ...x, span: l.span }))));
  return holes.flat();
}

function boardInfo(project, side) {
  const b = project.pcb?.board || {};
  return { ...b, ...(b[side] || {}) };
}

function palette(info) {
  const p = {};
  if (info.mask_color) p.mask = info.mask_color;
  if (info.silk_color) p.silk = info.silk_color;
  if (info.finish && !/^none$/i.test(info.finish)) p.finish = info.finish;
  return p;
}

/**
 * Build both sides' boards.
 *   project  Project (reads pcb.layers, pcb.board and its base/head)
 *   assets   assetLoader (assets.js)
 *   onStatus (text) progress messages
 *   fillUpTo mm: fill and cap plated round holes up to this drill diameter (null: all open)
 * Resolves to null when the project has no fab outputs, else
 *   {bounds, sides: {base, head}, outlineChanged, ghost: THREE.Group | null, fillUpTo,
 *    drillSizes: [{diameter, count, vias}] (both sides' plated round holes, per side the larger count),
 *    facePictures(side, {mask, changes, net}): Promise<{top, bottom}> (textures, the caller's to dispose),
 *    paste(): Promise<boolean> (adds each side's paste solids to its group as side.paste; false when no
 *    side has paste), dispose()}
 * where a side is boarddd's buildGerberBoard() result ({group, body, barrels, outline, materials,
 * textures, holes, thickness, fab, painted, ...}) plus `approximate`.
 */
export async function buildGerberBoards(project, assets, { onStatus = () => {}, maxTextureSize = MAX_FACE_PX, fillUpTo = null } = {}) {
  if (!project.pcb?.layers?.length) return null;
  const files = {};
  const fab = {};
  for (const side of ['base', 'head']) {
    const wanted = project.pcba3d?.[side] || project.pcb.board?.[side] || project.status !== (side === 'base' ? 'added' : 'removed');
    files[side] = wanted ? await loadSideFiles(project, side, assets).catch(() => null) : null;
    if (!files[side]?.length) { files[side] = null; continue; }
    fab[side] = readFabFiles(GERBER, files[side], boardInfo(project, side));
  }
  const present = ['base', 'head'].filter((s) => fab[s]?.outline);
  if (!present.length) return null;

  // One frame for every picture of either side, so any texture fits any face.
  const bounds = faceBounds(present.map((s) => fab[s].outline), 0.5);
  const renderer = await makeRenderer(assets);
  const sides = {};
  try {
    for (const side of present) {
      const info = boardInfo(project, side);
      onStatus(`Painting the ${side} board…`);
      const s = await buildGerberBoard(GERBER, renderer, files[side], {
        thickness: Number(info.thickness_mm) > 0 ? Number(info.thickness_mm) : 1.6,
        board: info, palette: palette(info), bounds, maxTextureSize, name: `gerber-${side}`, fillUpTo,
      });
      s.body.userData.boardKind = 'substrate';
      s.approximate = !!s.outline.approximate;
      sides[side] = s;
    }
  } catch (e) {
    for (const s of Object.values(sides)) s.dispose();
    renderer.dispose?.();
    throw e;
  }

  // The base outline as a ghost edge on the head board, when the two differ.
  const outlineChanged = !!(sides.base && sides.head && outlinesDiffer(sides.base.outline, sides.head.outline));
  const ghost = outlineChanged ? outlineGhost(sides.base.outline, [sides.base.thickness + 0.03, -0.03]) : null;
  if (ghost) ghost.name = 'base-outline-ghost';

  // The renderer draws one frame at a time: the on-demand jobs below take turns.
  let queue = Promise.resolve();
  const exclusive = (job) => {
    const run = queue.then(job, job);
    queue = run.catch(() => {});
    return run;
  };

  // The faces without the solder mask: laminate, bare copper, silkscreen. On demand, kept.
  const bare = {};
  const bareFaces = (side) => {
    const s = sides[side];
    bare[side] ??= exclusive(() => {
      const grouped = { ...s.fab.grouped, top: { ...s.fab.grouped.top, mask: null }, bottom: { ...s.fab.grouped.bottom, mask: null } };
      return paintFaces(GERBER, renderer, { ...s.fab, grouped }, { bounds, maxTextureSize, palette: palette(boardInfo(project, side)) });
    });
    return bare[side];
  };

  // What changed on each face between base and head: outer copper, outline and holes; transparent elsewhere.
  let changesPromise = null;
  const changePictures = () => {
    changesPromise ??= exclusive(async () => {
      onStatus('Comparing the copper…');
      const { size, view } = (sides.head || sides.base).painted;
      const pick = (f, face) => (f ? [f.grouped[face]?.copper?.source, f.edge, ...f.drills.map((d) => gerber.holesToGerber(d.holes))].filter(Boolean) : null);
      const out = {};
      for (const face of ['top', 'bottom']) {
        await GERBER.renderLayerDiff(renderer, { base: pick(fab.base, face), head: pick(fab.head, face) },
          { width: size.width, height: size.height, view, background: null, showUnchanged: false, style: CHANGE_STYLE });
        out[face] = gerber.copyScaled(renderer.canvas, maxTextureSize);
      }
      return out;
    });
    return changesPromise;
  };

  /**
   * Both faces of a side for a state of the view, as textures:
   *   mask     false: without the solder mask
   *   changes  the changed copper on top (overlay modes)
   *   net      {top, bottom}: draw(ctx) on a 2D context in mm (y up), on the dimmed board; null: no net
   */
  const facePictures = async (side, { mask = true, changes = false, net = null } = {}) => {
    const s = sides[side];
    const [board, changed] = await Promise.all([mask ? s.painted : bareFaces(side), changes ? changePictures() : null]);
    const out = {};
    for (const face of ['top', 'bottom']) {
      const c = document.createElement('canvas');
      c.width = board[face].width; c.height = board[face].height;
      const g = c.getContext('2d');
      g.drawImage(board[face], 0, 0);
      if (changed) {
        g.save();
        g.shadowColor = CHANGE_EDGE;
        g.shadowBlur = Math.max(2, 0.12 * (c.width / (bounds.maxX - bounds.minX)));   // 0.12 mm
        for (let i = 0; i < 2; i++) g.drawImage(changed[face], 0, 0, c.width, c.height);
        g.restore();
      }
      if (net) {
        g.fillStyle = NET_DIM;
        g.fillRect(0, 0, c.width, c.height);
        const sx = c.width / (bounds.maxX - bounds.minX), sy = c.height / (bounds.maxY - bounds.minY);
        g.setTransform(sx, 0, 0, -sy, -bounds.minX * sx, bounds.maxY * sy);
        net[face]?.(g);
      }
      out[face] = canvasTexture(c);
    }
    return out;
  };

  // Paste solids, on demand (traced from a raster of each face's paste layer).
  let pastePromise = null;
  const paste = () => {
    pastePromise ??= exclusive(async () => {
      let any = false;
      for (const s of Object.values(sides)) {
        if (!s.fab.grouped.top?.paste && !s.fab.grouped.bottom?.paste) continue;
        onStatus('Tracing the solder paste…');
        s.paste = await buildPaste(GERBER, renderer, s.fab, s.painted, { thickness: s.thickness, name: `${s.group.name}-paste` });
        s.group.add(s.paste.group);
        any = any || !!(s.paste.meshes.top || s.paste.meshes.bottom);
      }
      return any;
    });
    return pastePromise;
  };

  // The sizes there are to fill: per size, the larger of the two sides' counts.
  const sizes = new Map();
  for (const s of Object.values(sides)) {
    for (const d of drillSizes(s.fab.holes)) {
      const had = sizes.get(d.diameter);
      if (!had || had.count < d.count) sizes.set(d.diameter, d);
    }
  }

  return {
    bounds, sides, outlineChanged, ghost, facePictures, paste, fillUpTo: Number(fillUpTo) > 0 ? Number(fillUpTo) : null,
    drillSizes: [...sizes.values()].sort((a, b) => a.diameter - b.diameter),
    dispose() {
      for (const s of Object.values(sides)) { s.paste?.dispose(); s.dispose(); }
      ghost?.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); });
      renderer.dispose?.();
    },
  };
}
