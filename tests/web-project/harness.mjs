// Shared bits of the browser tests: a static server for a site dir and a Chromium launcher.
// Chromium runs headless with SwiftShader, so WebGL2 (the gerber renderer) works without a GPU.
// On the fleet container: `source /workspace/projects/kipr-tools/bin/pw-env` first (Chromium's shared
// libraries, fonts, and PW_CHROMIUM_ARGS).
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { chromium } from 'playwright';

const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css',
  '.json': 'application/json', '.svg': 'image/svg+xml', '.wasm': 'application/wasm', '.png': 'image/png',
  '.gbr': 'text/plain', '.drl': 'text/plain', '.glb': 'model/gltf-binary', '.txt': 'text/plain',
};

export function serve(root) {
  const abs = path.resolve(root);
  const server = http.createServer((req, res) => {
    const u = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    let p = path.join(abs, u);
    if (!p.startsWith(abs)) { res.writeHead(403).end(); return; }
    if (u.endsWith('/')) p = path.join(p, 'index.html');
    fs.readFile(p, (err, data) => {
      if (err) { res.writeHead(404).end('not found'); return; }
      res.writeHead(200, { 'content-type': TYPES[path.extname(p)] || 'application/octet-stream', 'cache-control': 'no-cache' });
      res.end(data);
    });
  });
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve({ server, base: `http://127.0.0.1:${server.address().port}/` })));
}

export function launch() {
  const env = process.env.PW_CHROMIUM_ARGS;
  return chromium.launch({ args: env ? env.split(' ').filter(Boolean) : ['--enable-unsafe-swiftshader', '--use-angle=swiftshader', '--ignore-gpu-blocklist'] });
}

/**
 * The single-file review of a site dir (kipr project single), alone in a folder of its own, as a reader has it:
 * its file:// URL. Contexts that open it should be `alone(ctx, problems)`: no network, and any try is a problem.
 */
export function singleFile(site) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kipr-single-'));
  fs.copyFileSync(path.join(site, 'project-viewer.html'), path.join(dir, 'review.html'));
  process.on('exit', () => fs.rmSync(dir, { recursive: true, force: true }));
  return `file://${dir}/review.html`;
}

export async function alone(ctx, problems) {
  await ctx.setOffline(true);
  ctx.on('request', (r) => { if (!/^(data|blob):/.test(r.url()) && !/^file:.*\/review\.html([#?]|$)/.test(r.url())) problems.push(`the single file asked for ${r.url()}`); });
}

/** How long a click or a wait may take. Without a graphics card the first 3D view paints the board in software and the page answers
 *  nothing meanwhile: 20 to 90 s on a busy machine, with CI's 30 s by default a red by chance. */
export const PATIENCE = 120000;

/** Wait until the viewer has settled: no loading placeholders, no pending renders. */
export async function settle(page, timeout = 20000) {
  await page.waitForLoadState('networkidle', { timeout }).catch(() => {});
  await page.waitForFunction(() => ![...document.querySelectorAll('.loading')].some((e) => e.offsetParent !== null), null, { timeout }).catch(() => {});
  await page.waitForTimeout(250);
}

export function args(argv, defaults) {
  const out = { ...defaults };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (!a.startsWith('--')) continue;
    const k = a.slice(2);
    const v = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[++i] : true;
    out[k] = v;
  }
  return out;
}

/** Another sheet, by the menu in the schematic's toolbar. `want`: a part of its name, or its id. */
export async function pickSheet(page, want) {
  await page.locator('.sheet-menu > summary').click();
  await page.locator('.side-item', /\//.test(want) ? { has: page.locator(`.side-name[title="${want}"]`) } : { hasText: want }).click();
}
/** The layer list shows the changed layers; with this, all of them. */
export async function allLayers(page) {
  const more = page.locator('.all-layers[aria-expanded="false"]');
  if (await more.count()) await more.click();
}
/** What is behind "More" in the 3D view's toolbar. */
export async function more3d(page) { if (!await page.locator('.kp3d-more[open]').count()) await page.locator('.kp3d-more > summary').click(); }
