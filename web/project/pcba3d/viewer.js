// The 3D PCBA diff view: one canvas, one camera, two prepared sides (scene.js).
//
// The renderer, camera, trackball, lighting, view cube and render-on-demand loop are boarddd's
// createViewer (web/vendor/boarddd/src/scene). Side-by-side is its panes: the base drawn into the
// left half and the head into the right half with the SAME camera, so the two views cannot drift
// apart and a drag anywhere turns both. Overlay and highlight draw both sides into the full canvas
// with materials swapped per component status: that, the change markers, hover and explode are
// kipr's and stay here. With a version picked (setVersion 'base' / 'head') the full canvas shows that
// side alone, as it is, whatever the mode. Frames only render when something changed (camera, mode, hover).
//
// The see-through two-colour comparison follows gentoo's compare3d.js (PantsForBirds/internal,
// branch john/gentoo, fab/static/fab/).

import * as THREE from '../vendor/three/three.module.js';
import { createViewer, VIEWS as BOARDDD_VIEWS } from '../vendor/boarddd/src/scene/index.js';
import { disposeObject } from '../vendor/boarddd/src/models/index.js';
import { tagsOf } from './diff.js';

export const STATUS_COLORS = {
  added: 0x2ea043, removed: 0xe5534b, moved: 0xd29922, rotated: 0xa371f7, changed: 0x388bfd,
};
export const MODES = ['side', 'overlay', 'highlight'];
const EXPLODE_MM = { component: 10, silk: 3, mask: 2, copper: 1, substrate: 0, loose: 10 };
const CLICK_SLOP_PX = 5;
export const SELECTED_COLOR = 0xffb000;   // the project viewer's --hl
const MIN_FRAME_MM = 6;

export const VIEWS = BOARDDD_VIEWS;

const o3 = (v) => `${v.x.toFixed(2)},${v.y.toFixed(2)},${v.z.toFixed(2)};`;

function ghost(color, opacity) {
  return new THREE.MeshStandardMaterial({
    color, transparent: true, opacity, depthWrite: false, roughness: 0.6, metalness: 0,
    side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -1,
  });
}

export class Pcba3dView {
  /**
   * host: element the canvas goes into (sized by the caller).
   * callbacks: onHover({ref, side, x, y} | null), onPick(hit | null): pickClient()'s, a part or a point of
   * the board; onPaint(busy): the board's faces are being painted again
   * `ref` is a component's `key` everywhere in here (diff.js normalizeComponents), not a side's reference.
   */
  constructor(host, { onHover = () => {}, onPick = () => {}, onError = () => {}, onPaint = () => {} } = {}) {
    this.host = host;
    this.onHover = onHover;
    this.onPick = onPick;
    this.onError = onError;
    this.onPaint = onPaint;
    this.sides = { base: null, head: null };
    this.statusOf = new Map();
    this.mode = 'side';
    this.version = 'both';   // 'both' (compared as `mode` says) | 'base' | 'head' (that one alone)
    // paste: the fab board's paste solids (built on demand, gerberboard.js paste()); mask: the solder mask
    this.show = { components: true, board: true, silk: true, markers: true, paste: true, mask: true };
    this.net = null;         // the selected net: {id, base: {top, bottom}, head: {…}} (draw(ctx) in mm each)
    this.xray = null;        // the net's copper on every layer, {base, head}: buildNetXray() (xray.js) each; the board is see-through
    // the change kinds the reviewer asked for (the list's active chips): only these get a marker and,
    // in the Changes view, a tint. null = every change (the module's API default).
    this.emphasis = null;
    this.explode = 0;
    this.selected = { base: new Set(), head: new Set() };   // the selected parts of each side (diff.js keysOf)
    this.hovered = null;
    this.disposed = false;
    this.byHand = false;   // the camera was moved since the last frame()
    this.pointer = null;

    this.viewer = createViewer(host, { controls: 'trackball', preserveDrawingBuffer: true });
    this.renderer = this.viewer.renderer;
    this.renderer.debug.checkShaderErrors = false;   // asking waits for everything that is still to be drawn
    this.scene = this.viewer.scene;
    this.camera = this.viewer.camera;
    this.canvas = this.viewer.canvas;
    this.canvas.classList.add('kp3d-canvas');
    // Markers per side, so side-by-side shows each side's own in its own half.
    this.helpers = { base: new THREE.Group(), head: new THREE.Group() };
    // One holder per side: side-by-side shows one holder per viewport. Each holds the side's GLB
    // root and, when there is one, the board built from its fab outputs (gerberboard.js).
    this.holders = { base: new THREE.Group(), head: new THREE.Group() };
    this.fab = { base: new THREE.Group(), head: new THREE.Group() };
    for (const k of ['base', 'head']) {
      this.holders[k].name = `pcba3d-holder-${k}`;
      this.holders[k].userData.side = k;
      this.holders[k].add(this.fab[k], this.helpers[k]);
      this.viewer.add(this.holders[k]);
    }
    this.gerber = null;              // buildGerberBoards() result
    this.boardSource = 'gerber';     // 'gerber' (fab outputs) | 'glb' (the GLB's own board bodies)
    this.faces = { base: null, head: null };   // {key, materials}: a side's faces painted for a state (_faces)
    this.painting = new Map();       // side -> key being painted

    this.materials = {
      baseGhost: ghost(STATUS_COLORS.removed, 0.45),
      baseFaint: ghost(STATUS_COLORS.removed, 0.22),
      headGhost: ghost(STATUS_COLORS.added, 0.45),
      neutral: new THREE.MeshStandardMaterial({ color: 0xb8bcc4, roughness: 0.7, metalness: 0 }),
      faint: ghost(0x9aa3ad, 0.14),   // every part while a net is selected: its copper is under them
    };
    this.glass = { base: null, head: null };   // [top, bottom, walls]: the board while one looks through it
    this.lines = null;       // without X-ray: the net's tracks over each face, {base, head}: buildNetLines() each
    this.layerZ = {};        // side -> layerHeights(): where its copper layers are

    this.pressed = null;
    // Hover: at most one pick per frame. Clicks: a press and release in place (not on the cube).
    this.canvas.addEventListener('pointerdown', (e) => {
      this.pressed = this.viewer.cubeAt(e.clientX, e.clientY) ? null : { x: e.clientX, y: e.clientY, id: e.pointerId };
    });
    this.canvas.addEventListener('pointerup', (e) => this._up(e));
    this.canvas.addEventListener('pointermove', (e) => {
      if (!this.pointer) requestAnimationFrame(() => { const p = this.pointer; this.pointer = null; if (p && !this.disposed) this._hover(p); });
      this.pointer = e;
    });
    this.canvas.addEventListener('pointerleave', () => { this.pointer = null; this._setHovered(null); });
  }

  /** Draw again (boarddd draws on demand). */
  redraw() { if (!this.disposed) this.viewer.requestRender(); }
  get controls() { return this.viewer.controls; }

  /* ─── Sides and state ──────────────────────────────────────────────────────── */

  /** sides: {base, head}, each a prepareSide() result or null. statusOf: Map ref -> component. */
  setSides(sides, statusOf) {
    for (const k of ['base', 'head']) {
      const old = this.sides[k];
      if (old && old !== sides[k]) { this.holders[k].remove(old.root); disposeObject(old.root); }
      this.sides[k] = sides[k] || null;
      if (this.sides[k]) this.holders[k].add(this.sides[k].root);
    }
    this.statusOf = statusOf || new Map();
    this._computeExplodeDirs();
    this.applyMode();
    this.fit('iso');
  }

  /** Boards built from the fab outputs (gerberboard.js), or null to go back to the GLB's. */
  setGerberBoards(gerber) {
    if (this.gerber && this.gerber !== gerber) {
      for (const k of ['base', 'head']) this.fab[k].clear();
      this._dropFaces();
      this.gerber.dispose();
    }
    this.gerber = gerber || null;
    if (gerber) {
      for (const k of ['base', 'head']) if (gerber.sides[k]) this.fab[k].add(gerber.sides[k].group);
      if (gerber.ghost) this.fab.head.add(gerber.ghost);
    }
    this.applyMode();
  }

  /** 'gerber' (the board from the fab outputs) or 'glb' (the board bodies in the GLB). */
  setBoardSource(source) {
    this.boardSource = source === 'glb' ? 'glb' : 'gerber';
    this.applyMode();
  }

  /** The board from the fab outputs is on show. A net can only be drawn on that one. */
  get usingFabBoard() {
    return !!this.gerber && (this.boardSource === 'gerber' || !!this.net);
  }

  /** The sides on show, and whether they lie over each other (overlay, highlight). */
  get shown() { return this.version === 'both' ? ['base', 'head'] : [this.version]; }
  get overlaid() { return this.version === 'both' && this.mode !== 'side'; }

  _dropFaces() {
    for (const k of ['base', 'head']) {
      for (const m of Object.values(this.faces[k]?.materials || {})) { m.map?.dispose(); m.dispose(); }
      this.faces[k] = null;
    }
    this.painting.clear();
  }

  /**
   * The materials of a side's faces for the state on show: the board as painted, or that picture without the
   * solder mask, with the changed copper (overlaid modes) or with the selected net (gerberboard.js
   * facePictures). Painted on demand; what was on show stays until it is there.
   */
  _faces(k) {
    const s = this.gerber.sides[k];
    const plain = [s.materials.top, s.materials.bottom];
    const state = { mask: this.show.mask, changes: this.overlaid && !this.xray, net: this.xray ? null : this.net?.[k] || null };
    const key = state.mask && !state.changes && !state.net ? null : `${state.mask}|${state.changes}|${state.net ? this.net.id : ''}`;
    if (key === null) { this.painting.delete(k); this._reportPaint(); return plain; }
    const have = this.faces[k];
    const now = have ? [have.materials.top, have.materials.bottom] : plain;
    if (have?.key === key) { this.painting.delete(k); this._reportPaint(); return now; }
    if (this.painting.get(k) !== key) {
      const gerber = this.gerber;
      this.painting.set(k, key);
      gerber.facePictures(k, state).then((t) => {
        if (this.disposed || this.gerber !== gerber || this.painting.get(k) !== key) { t.top.dispose(); t.bottom.dispose(); return; }
        const old = this.faces[k]?.materials;
        const material = (map) => new THREE.MeshStandardMaterial({ map, roughness: 0.55, metalness: 0.05 });   // boarddd's faceMaterial
        this.faces[k] = { key, materials: { top: material(t.top), bottom: material(t.bottom) } };
        this.painting.delete(k);
        this.applyMode();
        for (const m of Object.values(old || {})) { m.map?.dispose(); m.dispose(); }
      }).catch((e) => { if (this.painting.get(k) === key) this.painting.delete(k); this._reportPaint(); this.onError(`board faces: ${e.message || e}`); });
      this._reportPaint();
    }
    return now;
  }

  _reportPaint() {
    const busy = this.painting.size > 0;
    if (busy !== this._paintSaid) { this._paintSaid = busy; this.onPaint(busy); }
  }

  /** Show base and head as the mode compares them ('both'), or one version alone. */
  setVersion(v) {
    this.version = v === 'base' || v === 'head' ? v : 'both';
    this.applyMode();
    this.resize();
  }

  /** The selected net ({id, base, head}: draw functions per face), or null; parts are faint meanwhile. */
  setNet(net) {
    this.net = net || null;
    this._dropXray();
    this.applyMode();
  }

  /** The net's tracks over the board's faces while it is not looked through ({base, head}: buildNetLines()); null: none. */
  setLines(lines) {
    this._dropXray();
    this.lines = this.net && lines && (lines.base || lines.head) ? lines : null;
    for (const k of ['base', 'head']) if (this.lines?.[k]) this.holders[k].add(this.lines[k].group);
    this.applyMode();
  }

  /** See through the board to the net's copper on every layer ({base, head}: buildNetXray() or null); null: the board as
   * before. `tracks`: {base, head}, buildTracks() of each side, kept by the caller. */
  setXray(xray, tracks = {}) {
    this._dropXray();
    this.xray = this.net && xray && (xray.base || xray.head) ? xray : null;
    this.tracks = this.xray ? tracks : {};
    for (const k of ['base', 'head']) {
      if (this.xray?.[k]) this.holders[k].add(this.xray[k].group);
      if (this.tracks[k]) this.holders[k].add(this.tracks[k].group);
    }
    this.applyMode();
  }

  _dropXray() {
    for (const k of ['base', 'head']) {
      const x = this.xray?.[k];
      if (x) { this.holders[k].remove(x.group); x.dispose(); }
      if (this.tracks?.[k]) this.holders[k].remove(this.tracks[k].group);
      if (this.lines?.[k]) { this.holders[k].remove(this.lines[k].group); this.lines[k].dispose(); }
      for (const m of this.glass[k] || []) m.dispose();   // their pictures are the board's own
      this.glass[k] = null;
    }
    this.xray = null;
    this.lines = null;
    this.tracks = {};
  }

  /** The see-through board of a side: its faces and walls, darkened, behind the net's copper. It covers itself, so that
   * one looks through one face only and not at every hole's wall; the copper then starts afresh (xray.js). */
  _glass(k, faces) {
    this.glass[k] ||= [0, 1, 2].map(() => new THREE.MeshBasicMaterial({ color: 0x5a636e, transparent: true, opacity: 0.55, depthFunc: THREE.LessDepth }));
    faces.forEach((m, i) => { if (this.glass[k][i].map !== m.map) { this.glass[k][i].map = m.map; this.glass[k][i].needsUpdate = true; } });
    return this.glass[k];
  }

  setMode(mode) {
    if (!MODES.includes(mode)) throw new Error(`unknown mode ${mode}`);
    this.mode = mode;
    this.applyMode();
    this.resize();
  }

  setVisible(which, on) {
    this.show[which] = !!on;
    this.applyMode();
  }

  /** The host's panel colour behind the board; the view cube follows its lightness. */
  setBackground(color) {
    const c = new THREE.Color(color);
    this.viewer.setTheme(0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b < 0.2 ? 'dark' : 'light');
    this.viewer.setBackground(color);
  }

  /** Emphasise only components with one of these tags (added, removed, moved, rotated, changed, ...). */
  setEmphasis(tags) {
    this.emphasis = tags ? new Set(tags) : null;
    this.applyMode();
    this._updateHelpers();
    this.redraw();
  }

  emphasised(ref) {
    const c = this.statusOf.get(ref);
    if (!c || c.status === 'unchanged' || c.status === 'minor') return false;
    return !this.emphasis || tagsOf(c).some((t) => this.emphasis.has(t));
  }

  statusFor(ref) {
    return this.statusOf.get(ref)?.status || 'unchanged';
  }

  /** Materials and visibility for the current mode and toggles. */
  applyMode() {
    const { show, overlaid } = this;
    const mode = this.version === 'both' ? this.mode : 'single';
    for (const k of ['base', 'head']) this.holders[k].visible = this.shown.includes(k);
    for (const k of ['base', 'head']) {
      const side = this.sides[k];
      if (!side) continue;
      const isBase = k === 'base';
      for (const [ref, entry] of side.comps) {
        const status = this.statusFor(ref);
        const changed = status !== 'unchanged' && status !== 'minor';
        let visible = show.components;
        let material = null;                     // null = the model's own
        if (mode === 'overlay') {
          if (isBase) { visible = visible && changed; material = this.materials.baseGhost; }
          else material = changed ? this.materials.headGhost : this.materials.neutral;
        } else if (mode === 'highlight') {
          if (isBase) {
            visible = visible && changed && this.emphasised(ref) && status !== 'changed' && status !== 'added';
            material = status === 'removed' ? this.materials.baseGhost : this.materials.baseFaint;
          } else if (changed && this.emphasised(ref)) material = 'tint';
        }
        if (this.net) material = this.materials.faint;
        else if (this.selected[k].has(ref)) material = 'selected';
        for (const m of entry.meshes) {
          m.visible = visible;
          m.material = material === 'tint' ? this._tint(m, status) : material === 'selected' ? this._tint(m, 'selected') : material || m.userData.orig;
        }
      }
      for (const o of side.loose) {
        o.traverse((m) => {
          if (!m.isMesh) return;
          m.visible = show.components && !(isBase && overlaid);
          m.material = this.net ? this.materials.faint : mode === 'overlay' ? this.materials.neutral : m.userData.orig;
        });
      }
      for (const [kind, list] of Object.entries(side.parts)) {
        const on = (kind === 'silk' ? show.silk : show.board) && !this.usingFabBoard;
        for (const p of list) {
          p.traverse((m) => {
            if (!m.isMesh) return;
            // One board per view: in the overlaid modes only the head's is drawn, as it looks.
            m.visible = on && !(isBase && overlaid);
            m.material = m.userData.orig;
          });
        }
      }
    }
    this._applyFab();
    this._updateHelpers();
    const panes = mode === 'side' ? [[this.holders.base], [this.holders.head]] : null;
    if (!!panes !== !!this.viewer.panes) this.viewer.setPanes(panes);
    this.redraw();
  }

  /** The fab board: its faces as the state on show asks for (_faces); in the overlaid modes the head's only. */
  _applyFab() {
    const g = this.gerber;
    const { overlaid } = this;
    for (const k of ['base', 'head']) {
      const s = g?.sides[k];
      this.fab[k].visible = !!s && this.usingFabBoard && this.show.board && !(overlaid && k === 'base');
      if (!s) continue;
      if (s.paste) s.paste.group.visible = this.show.paste && !this.xray;
      if (s.barrels) s.barrels.visible = !this.xray;
      if (!this.fab[k].visible || !this.holders[k].visible) { this.painting.delete(k); continue; }
      const [top, bottom] = this._faces(k);
      s.body.renderOrder = this.xray ? 1 : 0;   // after the faint parts, which it would hide
      s.body.material = this.xray ? this._glass(k, [top, bottom, s.materials.walls]) : [top, bottom, s.materials.walls];
    }
    // over each other: head's copper, base's where head has none of the net
    for (const k of ['base', 'head']) {
      const covered = overlaid && k === 'base' && (this.xray?.head || this.lines?.head);
      for (const x of [this.xray?.[k], this.lines?.[k], this.tracks?.[k]]) if (x) x.group.visible = !covered;
      if (this.lines?.[k] && !(this.usingFabBoard && this.show.board)) this.lines[k].group.visible = false;
    }
    if (g?.ghost) g.ghost.visible = overlaid;
    this._reportPaint();   // a side that was hidden meanwhile is no longer waited for
  }

  /** The mesh's own material with an emissive glow in the status colour (cached per mesh). */
  _tint(mesh, status) {
    const color = status === 'selected' ? SELECTED_COLOR : STATUS_COLORS[status] || 0xffffff;
    const cache = mesh.userData.tints || (mesh.userData.tints = {});
    if (!cache[status]) {
      const orig = mesh.userData.orig;
      const m = (Array.isArray(orig) ? orig[0] : orig).clone();
      const c = new THREE.Color(color);
      if (m.emissive) { m.emissive = c; m.emissiveIntensity = 0.45; }
      if (m.color) m.color.lerp(c, 0.8);
      cache[status] = m;
      (this._tintList || (this._tintList = [])).push(m);
    }
    return cache[status];
  }

  /* ─── Explode ──────────────────────────────────────────────────────────────── */

  _computeExplodeDirs() {
    const up = new THREE.Vector3();
    const w0 = new THREE.Vector3(), w1 = new THREE.Vector3();
    const dirFor = (o) => {
      // Unit world +z expressed in the object's parent frame (parents carry the GLB's rotation
      // and unit scale), so a world-space lift can be applied to a local position.
      o.parent.updateMatrixWorld(true);
      o.getWorldPosition(w0);
      w1.copy(w0).add(up.set(0, 0, 1));
      return o.parent.worldToLocal(w1.clone()).sub(o.parent.worldToLocal(w0.clone()));
    };
    for (const side of Object.values(this.sides)) {
      if (!side) continue;
      for (const entry of side.comps.values()) {
        for (const o of entry.objects) {
          o.position.copy(o.userData.home);
          o.userData.lift = dirFor(o).multiplyScalar(entry.bottom ? -1 : 1);
          o.userData.liftMm = EXPLODE_MM.component;
        }
      }
      const mid = side.boardMidZ;
      const signOf = (o) => (new THREE.Box3().setFromObject(o).getCenter(w0).z < mid ? -1 : 1);
      for (const o of side.loose) {
        o.position.copy(o.userData.home);
        o.userData.lift = dirFor(o).multiplyScalar(signOf(o));
        o.userData.liftMm = EXPLODE_MM.loose;
      }
      for (const [kind, list] of Object.entries(side.parts)) {
        for (const o of list) {
          o.position.copy(o.userData.home);
          o.userData.lift = dirFor(o).multiplyScalar(signOf(o));
          o.userData.liftMm = EXPLODE_MM[kind] || 0;
        }
      }
    }
  }

  /** 0 = assembled, 1 = components lifted EXPLODE_MM.component off the board. */
  setExplode(f) {
    this.explode = Math.max(0, Math.min(1, Number(f) || 0));
    for (const side of Object.values(this.sides)) {
      if (!side) continue;
      const all = [...[...side.comps.values()].flatMap((e) => e.objects), ...side.loose,
        ...Object.values(side.parts).flat()];
      for (const o of all) {
        if (!o.userData.lift) continue;
        o.position.copy(o.userData.home).addScaledVector(o.userData.lift, this.explode * o.userData.liftMm);
      }
    }
    this._updateHelpers();
    this.redraw();
  }

  /* ─── Camera ───────────────────────────────────────────────────────────────── */

  resize() {
    this.viewer.resize();
  }

  sceneBox() {
    const box = new THREE.Box3();
    for (const side of Object.values(this.sides)) {
      if (!side) continue;
      box.union(side.boardBox.isEmpty() ? side.bounds : side.boardBox);
    }
    for (const s of Object.values(this.gerber?.sides || {})) if (s) box.union(new THREE.Box3().setFromObject(s.body));
    if (box.isEmpty()) box.setFromCenterAndSize(new THREE.Vector3(), new THREE.Vector3(50, 50, 2));
    return box;
  }

  /** Look at `box` from a named view direction (or keep the current direction). */
  frame(box, view = null, pad = 1.0) {
    this.byHand = false;
    this.viewer.fit(view, box, pad);
  }

  /** The camera as "x,y,z, target x,y,z, up x,y,z" in mm: what an address keeps of the view. */
  cameraText() {
    const n = (v, d) => v.toArray().map((x) => String(Number(x.toFixed(d))));
    return [...n(this.camera.position, 1), ...n(this.controls.target, 1), ...n(this.camera.up, 2)].join(',');
  }
  setCameraText(text) {
    const v = String(text).split(',').map(Number);
    if (v.length !== 9 || !v.every((x) => Number.isFinite(x) && Math.abs(x) < 1e5)) return false;
    const at = new THREE.Vector3(...v.slice(0, 3)), to = new THREE.Vector3(...v.slice(3, 6)), up = new THREE.Vector3(...v.slice(6));
    if (at.distanceTo(to) < 0.1 || up.length() < 0.1 || at.clone().sub(to).cross(up).length() < 1e-3) return false;
    this.camera.position.copy(at);
    this.controls.target.copy(to);
    this.camera.up.copy(up.normalize());
    this.camera.lookAt(to);
    this.controls.update();
    this.byHand = true;
    this.redraw();
    return true;
  }

  /** Fit the whole board from a preset ('top' | 'bottom' | 'iso' | 'isoBottom' | a view-cube face) or as is. */
  fit(name = null) {
    const view = name ? VIEWS[name] || VIEWS[name.toLowerCase()] : null;
    this.frame(this.sceneBox(), view);
  }

  /** [bottom, top] height of a side's board. */
  _boardZ(k) {
    const s = this.gerber?.sides[k];
    if (s && this.usingFabBoard) return [0, s.thickness];
    const b = this.sides[k]?.boardBox;
    return b && !b.isEmpty() ? [b.min.z, b.max.z] : [0, 1.6];
  }

  /** Box of a component on one side: its 3D geometry, else (a part without a 3D model) its outline on the board. */
  sideBox(k, ref) {
    const box = new THREE.Box3();
    for (const o of this.sides[k]?.comps.get(ref)?.objects || []) box.union(new THREE.Box3().setFromObject(o));
    if (!box.isEmpty()) return box;
    const c = this.statusOf.get(ref)?.[k];
    const b = c?.bbox_mm;
    if (!Array.isArray(b) || b.length !== 4 || !b.every(Number.isFinite)) return box;
    const [lo, hi] = this._boardZ(k);
    const z = c.side === 'bottom' ? [lo - 0.6, lo] : [hi, hi + 0.6];
    return box.set(new THREE.Vector3(b[0], -(b[1] + b[3]), z[0]), new THREE.Vector3(b[0] + b[2], -b[1], z[1]));   // KiCad's y grows down
  }

  /** Box of parts ({base: Set, head: Set}) on the sides on show (a moved part: old and new place). */
  boxOf(parts = this.selected) {
    const box = new THREE.Box3();
    for (const k of this.shown) for (const ref of parts[k]) box.union(this.sideBox(k, ref));
    return box;
  }

  /** Select parts ({base: Set, head: Set}) and frame them. The viewing direction stays, unless they are on the board's other face. */
  focus(parts) {
    this.select(parts);
    const box = this.boxOf();
    if (box.isEmpty()) return false;
    const faces = new Set(this.shown.flatMap((k) => [...this.selected[k]].map((ref) => this.statusOf.get(ref)?.[k]?.side)).filter(Boolean));
    this._frameSmall(box, faces.size === 1 ? [...faces][0] : null);
    return true;
  }

  /** Frame a net: box {minX, minY, maxX, maxY} (mm, y up); `face`: turn to 'top' / 'bottom' when it is only there. */
  focusNet(b, face = null) {
    const [lo, hi] = this._boardZ(this.shown[this.shown.length - 1]);
    this._frameSmall(new THREE.Box3(new THREE.Vector3(b.minX, b.minY, lo), new THREE.Vector3(b.maxX, b.maxY, hi)), face);
  }

  _frameSmall(box, face) {
    // Pad small parts so a 0402 is shown with its neighbourhood, not as a wall of pixels.
    const size = box.getSize(new THREE.Vector3());
    box.expandByVector(new THREE.Vector3(Math.max(0, (MIN_FRAME_MM - size.x) / 2), Math.max(0, (MIN_FRAME_MM - size.y) / 2), 0));
    const look = this.camera.position.clone().sub(this.controls.target).normalize();
    let view = null;
    if (face && (look.z < 0) !== (face === 'bottom')) {
      const flat = Math.abs(look.z) > 0.95;
      view = face === 'bottom' ? (flat ? VIEWS.bottom : VIEWS.isoBottom) : (flat ? VIEWS.top : VIEWS.iso);
    }
    this.frame(box, view, 1.6);
  }

  /** Hover highlight from outside the canvas (the change list). */
  highlight(ref) {
    if (ref === this.hovered) return;
    this.hovered = ref || null;
    this._updateHelpers();
    this.redraw();
  }

  /** parts: {base: Set, head: Set} of keys, null: none. */
  select(parts) {
    const next = { base: parts?.base || new Set(), head: parts?.head || new Set() };
    const same = (k) => next[k].size === this.selected[k].size && [...next[k]].every((ref) => this.selected[k].has(ref));
    if (same('base') && same('head')) return;
    this.selected = next;
    this.applyMode();
  }

  _updateHelpers() {
    for (const g of Object.values(this.helpers)) {
      for (const h of g.children.slice()) { g.remove(h); h.geometry?.dispose(); h.material?.dispose(); }
    }
    // `on`: the sides to mark it on; `always`: also a part that is hidden or has no 3D geometry (the selected one)
    const add = (ref, color, grow, opacity, on = this.shown, always = false) => {
      for (const k of on) {
        const e = this.sides[k]?.comps.get(ref);
        if (!always && !e?.meshes.some((m) => m.visible)) continue;
        const box = this.sideBox(k, ref);
        if (box.isEmpty()) continue;
        box.expandByScalar(grow);
        // the box is in world space; the holders are not transformed
        const helper = new THREE.Box3Helper(box, color);
        helper.userData.side = k;
        helper.raycast = () => {};
        helper.material.depthTest = false;
        helper.material.transparent = opacity < 1;
        helper.material.opacity = opacity;
        helper.renderOrder = 10;
        this.helpers[k].add(helper);
      }
    };
    // Change markers: a box in the status colour around every changed part, so a moved 0402
    // on a board of hundreds can be found at a glance. In the overlaid modes the base's copy is
    // drawn only where the base's part is (removed, and the old place of a moved one).
    if (this.show.markers) {
      for (const [ref, c] of this.statusOf) {
        if (!this.emphasised(ref) || ref === this.hovered) continue;
        add(ref, STATUS_COLORS[c.status], 0.25, 0.8, this.shown.filter((k) => !this.selected[k].has(ref)));
      }
    }
    for (const k of this.shown) {
      for (const ref of this.selected[k]) { add(ref, SELECTED_COLOR, 0.15, 1, [k], true); add(ref, SELECTED_COLOR, 0.35, 0.6, [k], true); }
      if (this.hovered && !this.selected[k].has(this.hovered)) add(this.hovered, 0xff9500, 0.15, 1, [k]);
    }
  }

  /* ─── Drawing ──────────────────────────────────────────────────────────────── */

  /** Draw now (tests time this; normally boarddd draws on demand). */
  render() {
    this.viewer.render();
  }

  /* ─── Pointer ──────────────────────────────────────────────────────────────── */

  _up(e) {
    const press = this.pressed;
    this.pressed = null;
    if (!press || press.id !== e.pointerId) return;
    if (Math.hypot(e.clientX - press.x, e.clientY - press.y) > CLICK_SLOP_PX) return;
    const hit = this.pickClient(e.clientX, e.clientY);
    this.onPick(hit && { ...hit, clientX: e.clientX, clientY: e.clientY });
  }

  /**
   * What is in front under a client point (only what that pane shows): a component {ref, side, distance}, a
   * point of the board {ref: null, side, face: 'top' | 'bottom', x, y, layers, slack} (mm, y up), or null. While a net
   * is selected the faint parts don't count. `layers`: where the line of sight goes through each copper layer, the
   * nearest first, [{id, x, y}]; `slack`: mm beside it that are still the pointer's (3 px); `camera`: names the view.
   */
  pickClient(clientX, clientY) {
    const meshes = new Set();
    if (!this.net) for (const side of Object.values(this.sides)) for (const m of side?.meshes || []) meshes.add(m);
    const boards = new Set();
    for (const k of this.shown) {
      if (this.gerber?.sides[k]) boards.add(this.gerber.sides[k].body);
      for (const list of Object.values(this.sides[k]?.parts || {})) for (const p of list) p.traverse((m) => { if (m.isMesh) boards.add(m); });
    }
    const hit = this.viewer.pick(clientX, clientY, { filter: (o) => meshes.has(o) || boards.has(o) });
    if (!hit) return null;
    let side = null;
    for (let o = hit.object; o && !side; o = o.parent) side = o.userData?.side || null;
    const distance = this.camera.position.distanceTo(new THREE.Vector3(...hit.point));
    if (meshes.has(hit.object)) return { ref: hit.object.userData.ref, side, distance };
    const [x, y, z] = hit.point;
    const [lo, hi] = this._boardZ(side || 'head');
    const slack = (6 * distance * Math.tan((this.camera.fov * Math.PI) / 360)) / Math.max(1, this.canvas.clientHeight);
    return { ref: null, side, distance, face: z > (lo + hi) / 2 ? 'top' : 'bottom', x, y, layers: this._sight(hit.point, side), slack, camera: o3(this.camera.position) + o3(this.controls.target) };
  }

  /** The points where the line of sight through a point of the board crosses the side's copper layers, nearest first. */
  _sight([x, y, z], side) {
    const o = this.camera.position;
    const [dx, dy, dz] = [x - o.x, y - o.y, z - o.z];
    if (Math.abs(dz) < 1e-6) return [];
    const at = [...(this.layerZ[side || 'head']?.z || [])].map(([id, [a, b]]) => { const t = ((a + b) / 2 - o.z) / dz; return { id, x: o.x + t * dx, y: o.y + t * dy, t }; });
    return at.sort((a, b) => a.t - b.t).map(({ id, x: px, y: py }) => ({ id, x: px, y: py }));
  }

  /** Component under a canvas point (CSS px from the canvas' top left): {ref, side} or null. */
  pick(px, py) {
    const r = this.canvas.getBoundingClientRect();
    return this.pickClient(r.left + px, r.top + py);
  }

  _hover(e) {
    if (e.buttons || this.viewer.cubeAt(e.clientX, e.clientY)) { this._setHovered(null); return; }
    const hit = this.pickClient(e.clientX, e.clientY);
    this._setHovered(hit?.ref || (hit && this.net) ? hit : null, e);
  }

  _setHovered(hit, e) {
    const ref = hit?.ref || null;
    if (ref !== this.hovered) {
      this.hovered = ref;
      this._updateHelpers();
      this.redraw();
    }
    this.onHover(hit ? { ...hit, clientX: e.clientX, clientY: e.clientY } : null);
  }

  /** PNG data URL of the current view. */
  capture() {
    return this.viewer.capture({ viewCube: true });
  }

  dispose() {
    this.disposed = true;
    this._dropXray();
    this._dropFaces();
    this.gerber?.dispose();
    for (const m of Object.values(this.materials)) m.dispose();
    for (const m of this._tintList || []) m.dispose();
    for (const g of Object.values(this.helpers)) for (const h of g.children) { h.geometry?.dispose(); h.material?.dispose(); }
    this.viewer.dispose();   // the sides' GLB roots and the fab boards with it
  }
}
