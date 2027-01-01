// Tracks as lines that face the viewer and are never thinner on the screen than one can see: at the size of a whole
// board, or from a flat angle, most tracks are under one pixel wide and would fade away.
//
// One quad per track segment, drawn many times. `lines`: [{width, pts: [x, y, …], z}], mm.

import * as THREE from '../vendor/three/three.module.js';

const VERTEX = `
attribute vec3 a, b;
attribute vec2 w;                       // the track's width, how far along its line it starts (mm)
uniform vec2 res;                       // the pane, px
uniform float px, grow, wide;           // least width, rim (px); 1: at least as wide as the track is
varying vec4 q;                         // (along, across, length, half width) px, times clip w
varying float cw, mm;
void main() {
  vec4 A = projectionMatrix * modelViewMatrix * vec4(a, 1.0), B = projectionMatrix * modelViewMatrix * vec4(b, 1.0);
  const float near = 1e-3;
  if (A.w < near && B.w < near) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  float ta = 0.0, tb = 1.0;
  if (A.w < near) { ta = (near - A.w) / (B.w - A.w); A = mix(A, B, ta); }
  else if (B.w < near) { tb = 1.0 - (near - B.w) / (A.w - B.w); B = mix(A, B, tb); }
  vec2 sa = A.xy / A.w * res * 0.5, sb = B.xy / B.w * res * 0.5;
  float l = length(sb - sa);
  vec2 d = l > 1e-4 ? (sb - sa) / l : vec2(1.0, 0.0);
  bool end = position.x > 0.5;
  vec4 P = end ? B : A;
  float perMm = projectionMatrix[1][1] * res.y * 0.5 / P.w;
  float r = 0.5 * max(px, wide * w.x * perMm) + grow;
  float along = end ? l + r : -r;
  vec2 s = sa + d * along + vec2(-d.y, d.x) * position.y * r;
  gl_Position = vec4(s / (res * 0.5) * P.w, P.z, P.w);
  q = vec4(along, position.y * r, l, r) * P.w;
  cw = P.w;
  mm = w.y + distance(a, b) * (end ? tb : ta);
}`;
const FRAGMENT = `
uniform vec3 color;
uniform float opacity, dash;            // dash: mm of a dash and its gap, 0: a full line
varying vec4 q;
varying float cw, mm;
void main() {
  vec4 p = q / cw;
  float past = p.x < 0.0 ? -p.x : max(0.0, p.x - p.z);
  if (past * past + p.y * p.y > p.w * p.w) discard;   // round ends
  if (dash > 0.0 && mod(mm, dash) > 0.6 * dash) discard;
  gl_FragColor = vec4(color, opacity);
  #include <colorspace_fragment>
}`;
const QUAD = new Float32Array([0, -1, 0, 1, -1, 0, 1, 1, 0, 0, 1, 0]);

/**
 * color: CSS; px: least width on the screen; wide: also as wide as the track itself; grow: a rim of so many px around
 * that; dashPx: dashes, a dash and its gap about this long. Never picked by a ray.
 */
export function ribbon(lines, { color, px = 2.4, wide = true, grow = 0, dashPx = 0, opacity = 1 }) {
  const a = [], b = [], w = [];
  for (const { width, pts, z } of lines) {
    let along = 0;
    for (let i = 0; i + 3 < pts.length; i += 2) {
      a.push(pts[i], pts[i + 1], z); b.push(pts[i + 2], pts[i + 3], z); w.push(width, along);
      along += Math.hypot(pts[i + 2] - pts[i], pts[i + 3] - pts[i + 1]);
    }
  }
  const g = new THREE.InstancedBufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(QUAD, 3));
  g.setIndex([0, 1, 2, 0, 2, 3]);
  for (const [name, list, n] of [['a', a, 3], ['b', b, 3], ['w', w, 2]]) g.setAttribute(name, new THREE.InstancedBufferAttribute(new Float32Array(list), n));
  g.instanceCount = w.length / 2;
  const material = new THREE.ShaderMaterial({
    vertexShader: VERTEX, fragmentShader: FRAGMENT, transparent: true, side: THREE.DoubleSide, depthWrite: false, toneMapped: false,
    uniforms: { res: { value: new THREE.Vector2(1, 1) }, px: { value: px }, grow: { value: grow }, wide: { value: wide ? 1 : 0 },
      color: { value: new THREE.Color(color) }, opacity: { value: opacity }, dash: { value: 0 } },
  });
  const mesh = new THREE.Mesh(g, material);
  mesh.frustumCulled = false;
  mesh.raycast = () => {};
  const box = new THREE.Box3().setFromArray(a.length ? [...a.slice(0, 3000), ...b.slice(-3000)] : [0, 0, 0]);
  const middle = box.getCenter(new THREE.Vector3());
  const pane = new THREE.Vector4(), at = new THREE.Vector3();
  mesh.onBeforeRender = (renderer, scene, camera) => {
    renderer.getCurrentViewport(pane);
    const u = material.uniforms, ratio = renderer.getPixelRatio();
    u.res.value.set(pane.z, pane.w);
    u.px.value = px * ratio; u.grow.value = grow * ratio;
    if (dashPx) {   // in steps, so that the dashes stand still while one turns the board
      const perMm = (camera.projectionMatrix.elements[5] * pane.w) / 2 / Math.max(1e-3, at.copy(middle).applyMatrix4(mesh.matrixWorld).distanceTo(camera.position));
      u.dash.value = 2 ** Math.round(Math.log2((dashPx * ratio) / perMm));
    }
    material.uniformsNeedUpdate = true;
  };
  return mesh;
}
