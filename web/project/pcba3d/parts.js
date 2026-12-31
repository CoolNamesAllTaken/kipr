// The parts of one side of a board seen straight from above (or below): a flat picture of their 3D models for
// the layout tab, drawn at whatever zoom it asks for. The models are placed as in the 3D view (scene.js).

import * as THREE from '../vendor/three/three.module.js';
import { kicadLights, roomEnvironment } from '../vendor/boarddd/src/scene/index.js';
import { disposeObject } from '../vendor/boarddd/src/models/index.js';
import { normalizeComponents, sideRef } from './diff.js';
import { parseGlb, prepareSide } from './scene.js';
import { assetLoader } from './assets.js';

const FAR = 1000;   // mm: the camera's distance; the picture has no perspective

/**
 * Load a project's models. Resolves to
 *   draw(ctx, job, version, face)   paint the parts on `face` ('top' | 'bottom') of a version into a view2d
 *                                   tile: ctx in mm (y up), job {rect, width, height}
 *   at(version, face, x, y)         the reference of the part whose body is there, or null
 *   outlines(version, face)         how many parts are drawn as an outline: their model is missing
 *   dispose()
 */
export async function createPartsPicture(project, baseUrl) {
  const assets = assetLoader(new URL(baseUrl, document.baseURI), project.slug);
  const components = normalizeComponents(project.pcba3d?.components);
  const byKey = new Map(components.map((c) => [c.key, c]));
  const board = project.pcb?.board || null;
  const sides = { base: null, head: null };
  const errors = [];
  await Promise.all(['base', 'head'].map(async (k) => {
    const glb = project.pcba3d?.[k]?.glb;
    if (!glb) return;
    try {
      const model = await parseGlb(await assets.bytes(glb));
      sides[k] = prepareSide(model, components, k, board?.[k] ? { ...board, ...board[k] } : board, project.pcba3d.frame || null);
    } catch (e) { errors.push(`${k}: ${e.message || e}`); }
  }));
  if (!sides.base && !sides.head) throw new Error(errors.join('; ') || 'no 3D model');

  const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true });
  renderer.setPixelRatio(1);
  renderer.setClearColor(0x000000, 0);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.NeutralToneMapping;
  const scene = new THREE.Scene();
  const room = roomEnvironment(renderer);   // the light of the 3D view (boarddd createViewer)
  scene.environment = room.texture;
  scene.environmentIntensity = 0.15;
  scene.environmentRotation.x = Math.PI / 2;
  const lights = kicadLights();
  scene.add(lights.group);
  // the board itself: not drawn (the gerbers' picture is under this one), but it hides what is on its other side
  const sheet = new THREE.Mesh(new THREE.PlaneGeometry(1e4, 1e4), new THREE.MeshBasicMaterial({ colorWrite: false, side: THREE.DoubleSide }));
  sheet.renderOrder = -1;
  scene.add(sheet);
  for (const s of Object.values(sides)) {
    if (!s) continue;
    s.root.visible = false;
    for (const p of Object.values(s.parts).flat()) p.visible = false;
    scene.add(s.root);
  }
  scene.updateMatrixWorld(true);
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, 2 * FAR);
  const target = new THREE.Vector3();
  const raycaster = new THREE.Raycaster();

  /** Parts that should have a model on this face but have none: their outlines are drawn instead. */
  const without = (k, face) => components.filter((c) => c[k]?.side === face && c[k].model !== null && !sides[k].comps.has(c.key) && c[k].bbox_mm?.length === 4);

  return {
    draw(ctx, job, k, face) {
      const s = sides[k];
      if (!s) return;
      const { rect, width, height } = job;
      const up = face === 'bottom' ? -1 : 1;
      for (const o of ['base', 'head']) if (sides[o]) sides[o].root.visible = o === k;
      sheet.position.z = s.boardMidZ;
      camera.position.set(0, 0, up * FAR);
      camera.up.set(0, 1, 0);
      camera.lookAt(target);
      // from below x runs the other way: seen so, and turned back below (the stage mirrors the whole side itself)
      [camera.left, camera.right] = up > 0 ? [rect.minX, rect.maxX] : [-rect.maxX, -rect.minX];
      [camera.bottom, camera.top] = [rect.minY, rect.maxY];
      camera.updateProjectionMatrix();
      lights.update(camera, target);
      renderer.setSize(width, height, false);
      renderer.render(scene, camera);
      ctx.save();
      ctx.setLineDash([0.4, 0.25]);
      ctx.lineWidth = 0.1;
      ctx.strokeStyle = '#d0d5dd';
      for (const c of without(k, face)) { const [x, y, w, h] = c[k].bbox_mm; ctx.strokeRect(x, -(y + h), w, h); }
      ctx.setTransform(up, 0, 0, 1, up > 0 ? 0 : width, 0);
      ctx.drawImage(renderer.domElement, 0, 0);
      ctx.restore();
    },
    at(k, face, x, y) {
      const s = sides[k];
      if (!s) return null;
      const up = face === 'bottom' ? -1 : 1;
      raycaster.set(new THREE.Vector3(x, y, up * FAR), new THREE.Vector3(0, 0, -up));
      raycaster.far = FAR - up * s.boardMidZ;
      const key = raycaster.intersectObjects(s.meshes, false)[0]?.object.userData.ref;
      return key ? sideRef(byKey.get(key), k) : null;
    },
    outlines: (k, face) => (sides[k] ? without(k, face).length : 0),
    dispose() {
      for (const s of Object.values(sides)) if (s) disposeObject(s.root);
      sheet.geometry.dispose(); sheet.material.dispose();
      lights.dispose(); room.dispose(); renderer.dispose(); renderer.forceContextLoss();
    },
  };
}
