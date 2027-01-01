// One version at a time, the soldermask, and finding parts and nets, in every view.
//
//   node select.mjs --site OUT [--mode http|single] [--browser chromium|firefox|webkit [--executable FILE]] [--shots DIR]
//                   [--only version,find,findings,changes,list,ticks,folds,places,names,views,3d,kept,xray,planes]     (OUT: make_mock.py --site)
// version: Compare / Base / Head beside the tabs shows one pane without the compare modes, stays from tab to
//   tab and is in the URL (ver=); a project with one version shows that one; the tables list that version.
// list: the one change list beside every view: opens on the first change, stays the same from tab to tab, n and p go
//   through all of it. ticks: they are kept and fall off a change that was altered; one header line and the drawing's
//   share of a laptop's window. folds: folded lines, filter. places: an address that is being opened wins, Copy link and
//   pasting, and a phone.
// kept: the 3D view is the same one after another tab, its mode and camera are in the address, and it is freed when
//   another project opens.
// find: "Find part or net" by reference, value and net name, with the keyboard; a part is outlined and named, the
//   other side of the board turned up, "only in head" said; a net is drawn and the rest dimmed, in every compare
//   mode; a click on copper, a part, a wire, a symbol; on to the right sheet, through a net's places, and back.
// findings: new, existing and fixed apart; each opens its sheet, or its side of the board, at its spot; a check
//   without a base result says neither new nor old. changes: a change's words, its fields and lines; the BOM's columns.
// names: base and head of one drawing with other names: a renumbered part and a renamed net are each version's own in
//   the search, the outline, the line and the copper, in 2D and 3D; a reference used twice; a net no pad is on.
// views: Real is the board as it is made, from either side, with parts and solder paste on request; Layers has the
//   layer menu, opaque or X-ray; from below both are mirrored; older addresses, the pointer, clicks, a change and a
//   DRC violation each find the view, the side and the layer they need.
// xray: with a net selected in 3D the board becomes see-through and the net's copper shows on every layer, inner ones
//   and blind vias included, with a legend; off, the board is as it was.
// planes: a trace that runs on under planes, clicked there: it is found, and seen along its whole length (pixels at every
//   half millimetre), in 2D and 3D, from both sides and aslant; before X-ray as dashes; a plane hides not even its own net.
// 3d: Overlay and Changes keep the board's soldermask; Soldermask off shows bare copper (mask=0 in the URL); a
//   part (also one without a 3D model) is framed on its side of the board, a net is drawn on it, a click finds it.
import fs from 'node:fs';
import path from 'node:path';
import * as playwright from 'playwright';
import { serve, launch, settle, args, singleFile, alone, pickSheet, more3d, PATIENCE } from './harness.mjs';

const a = args(process.argv.slice(2), { shots: '', mode: 'http', browser: 'chromium' });
if (!a.site) { console.error('usage: node select.mjs --site OUT [--mode http|single] [--browser NAME] [--shots DIR]'); process.exit(2); }
if (a.shots) fs.mkdirSync(a.shots, { recursive: true });
const only = a.only ? new Set(String(a.only).split(',')) : null;
const problems = [];
let checks = 0;
const check = (ok, msg) => { checks++; if (!ok) problems.push(msg); };
const same = (got, want, msg) => check(JSON.stringify(got) === JSON.stringify(want), `${msg}: ${JSON.stringify(got)}, expected ${JSON.stringify(want)}`);

let server = null; let base;
if (a.mode === 'single') base = singleFile(a.site); else ({ server, base } = await serve(a.site));
const browser = a.browser === 'chromium' ? await launch() : await playwright[a.browser].launch(a.executable ? { executablePath: a.executable } : {});
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
if (a.mode === 'single') await alone(ctx, problems);
const page = await ctx.newPage();
page.setDefaultTimeout(PATIENCE);
page.on('pageerror', (e) => problems.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error') problems.push(`console: ${m.text()}`); });

const P = '#/p/demo_board';
const q = () => new URLSearchParams(page.url().split('?')[1] || '');
/** [x, y, width] of the zoom in the address, once it is there: it is written when the view has settled. */
const zoomAt = async () => {
  for (const end = Date.now() + 10000; Date.now() < end && !q().get('z'); await page.waitForTimeout(100));
  return (q().get('z') || '').split(',').map(Number);
};
const open = async (hash) => { await page.goto('about:blank'); await page.goto(base + hash); await settle(page); };
const tab = async (t) => { await page.locator(`.tabs .tab[data-tab="${t}"]`).click(); await settle(page); if (t === 'pcba3d') await ready(); };
const version = async (v) => { await page.locator(`.version-bar [data-version="${v}"]`).click(); await settle(page); };
const pressed = () => page.locator('.version-bar [aria-pressed="true"]').textContent();
const panes = () => page.locator('.bd2-pane').evaluateAll((ps) => ps.map((p) => p.dataset.side));
const bar = async () => (await page.locator('.selection-bar').isVisible() ? (await page.locator('.selection-bar').innerText()).replace(/\s+/g, ' ') : null);
const find = async (text) => { await page.keyboard.press('/'); await page.keyboard.type(text); await page.keyboard.press('Enter'); await settle(page); };
const shot = async (name) => { if (a.shots) await page.screenshot({ path: path.join(a.shots, `${a.browser}-${name}.png`) }); };
/** Click the board or sheet at a point (KiCad / sheet mm) in pane `i`. */
async function clickAt(x, y, i = 0) {
  await page.mouse.click(...await spot(x, y, i));
  await page.waitForTimeout(400);
}
/** The point of the window where a point of the board or sheet is, in pane `i`. */
async function spot(x, y, i = 0) {
  // over the pane first: over a sheet the coordinates then show in the toolbar, which may wrap and move the stage
  await page.locator('.bd2-pane').nth(i).hover();
  await page.waitForTimeout(350);
  return page.evaluate(([mx, my, n]) => {
    const p = document.querySelectorAll('.bd2-pane')[n].getBoundingClientRect();
    const [cx, cy, s] = document.querySelector('.stage-wrap').dataset.view.split(',').map(Number);
    const flip = document.querySelector('.seg[aria-label="Board side"] [aria-selected="true"]')?.dataset.mode === 'bottom' ? -1 : 1;
    return [p.left + p.width / 2 + flip * (mx - cx) * s, p.top + p.height / 2 - (-my - cy) * s];
  }, [x, y, i]);
}
/** What `look` finds once it is `ok`, or after 10 s what it is then: a picture comes some frames after the click. */
const soon = async (look, ok) => { for (const end = Date.now() + 10000; ; await page.waitForTimeout(100)) { const v = await look(); if (ok(v) || Date.now() > end) return v; } };
/** same() and check() for what the viewer draws: it comes an animation frame after the click or move, or once a file is read. */
const sees = async (look, want, msg) => same(await soon(look, (v) => JSON.stringify(v) === JSON.stringify(want)), want, msg);
const holds = async (look, msg) => check(await soon(look, Boolean), msg);
/** What `look` finds once it is the same twice in a row: the picture to compare a later one with. */
const still = async (look) => { let v = await look(); for (let k = 0; k < 30; k++) { await page.waitForTimeout(300); const w = await look(); if (JSON.stringify(w) === JSON.stringify(v)) break; v = w; } return v; };
const pick = async (label, m) => { await page.locator(`.seg[aria-label="${label}"] [data-mode="${m}"]`).click(); await settle(page); };
const on = (label) => page.locator(`.seg[aria-label="${label}"] [aria-selected="true"]`).evaluateAll((bs) => bs.map((b) => b.textContent).join());
const boxes = () => page.locator('.bd2-pane').evaluateAll((ps) => ps.map((p) => p.querySelectorAll('.focus-box').length));
/** Per pane "d" for its dimmed pictures (one, or one per layer without WebGL2) and "-" for what stands out. */
const dims = () => page.locator('.bd2-pane').evaluateAll((ps) => ps.map((p) => [...p.querySelectorAll('.bd2-slot')].map((s) => (s.classList.contains('dimmed') ? 'd' : '-')).join('').replace(/d+/g, 'd')));
/** Pixels of the top content of pane i near a colour. */
const drawn = (rgb, i = 0) => page.evaluate(([[r, g, b], n]) => {
  const c = [...document.querySelectorAll('.bd2-pane')[n].querySelectorAll('.bd2-slot')].pop()?.querySelector('canvas');
  if (!c) return 0;
  const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let k = 0;
  for (let j = 0; j < d.length; j += 4) if (d[j + 3] > 100 && Math.abs(d[j] - r) + Math.abs(d[j + 1] - g) + Math.abs(d[j + 2] - b) < 40) k++;
  return k;
}, [rgb, i]);
/** Whether that colour comes: a net is drawn once its layers are parsed, on a slow machine after the page looks settled. */
const draws = async (rgb, i = 0) => {
  for (const end = Date.now() + 10000; Date.now() < end; await page.waitForTimeout(100)) if (await drawn(rgb, i) > 100) return true;
  return false;
};
const AMBER = [255, 194, 26]; const BLUE = [77, 184, 255];

async function part(name, fn) {
  if (only && !only.has(name)) return;
  const from = Date.now(); const [n, bad] = [checks, problems.length];
  try { await fn(); } catch (e) { problems.push(`${name}: stopped after ${checks - n} checks: ${e.message.split('\n').slice(0, 8).join(' | ')}`); await shot(`${name}-stopped`).catch(() => {}); }
  console.log(`  ${name}: ${checks - n} checks, ${problems.length - bad} problems, ${Math.round((Date.now() - from) / 1000)} s`);
}

await part('version', async () => {
  await open(`${P}/schematic?mode=side`);
  same(await panes(), ['base', 'head'], 'compare: two panes');
  await version('base');
  same([await pressed(), await panes(), q().get('ver'), await page.locator('.seg[aria-label="Compare mode"]').isVisible()], ['Base', ['base'], 'base', false], 'schematic: base alone');
  await shot('version-schematic-base');
  await pickSheet(page, 'Sensors');
  await settle(page);
  await holds(async () => /only in head/.test(await page.locator('.sheet-note').textContent()), 'schematic: a sheet the base does not have says so');
  await tab('layout');
  same([await panes(), q().get('ver'), await page.locator('.seg[aria-label="Compare mode"]').isVisible()], [['base'], 'base', false], 'layout: the choice came along');
  // U1 moved by 3 mm: its change box is where it is in this version
  const marks = () => page.locator('.bd2-pane .mark').count();
  const inBase = await marks();
  await page.keyboard.press('c');
  await settle(page);
  same([await pressed(), await panes(), q().get('ver')], ['Head', ['head'], 'head'], 'key c: head alone');
  await holds(async () => await marks() > inBase, 'the base shows no box for what was added');
  await page.reload();
  await settle(page);
  same([await pressed(), await panes()], ['Head', ['head']], 'a reload keeps it');
  await tab('bom');
  const refs = async () => (await page.locator('.view-box tbody tr td:nth-child(2)').allTextContents()).map((s) => s.trim());
  check((await refs()).includes('C2') && !(await refs()).includes('U9') && !await page.locator('.view-box del').count(), 'BOM of head: its parts, its values');
  await version('base');
  check((await refs()).includes('U9') && !(await refs()).includes('C2'), 'BOM of base');
  await tab('netlist');
  check((await page.locator('.view-box tbody tr').allTextContents()).some((s) => s.includes('/OLD')), 'netlist of base: every net, with /OLD');
  await tab('checks');
  same(await page.locator('.view-box .badge.status-new').count(), 0, 'ERC/DRC of base: nothing that is new in head');
  await page.locator('.item-link', { hasText: 'sensor_breakout' }).click();
  await settle(page);
  await tab('layout');
  same([await pressed(), await panes(), await page.locator('.version-bar button:disabled').count()], ['Head', ['head'], 2], 'an added board: head, nothing else to pick');
  await page.locator('.item-link', { hasText: 'demo_board' }).click();
  await settle(page);
  same(await pressed(), 'Base', 'back at a board with both: the choice is still there');
  await page.locator('.item-link', { hasText: 'sensor_breakout' }).click();
  await settle(page);
  same([await pressed(), q().get('ver')], ['Head', null], 'an added board: its address does not name a version it does not have');
  await open('#/p/sensor_breakout/layout?ver=base');
  same([await pressed(), q().get('ver')], ['Head', null], 'an added board: nor after a link that does');
  await open(`${P}/layout?ver=base`);
  await version('both');
  same([await panes(), q().get('ver'), q().get('mode')], [['base', 'head'], null, 'side'], 'compare again, in the mode it was');
});

await part('find', async () => {
  await open(`${P}/layout?view=top&mode=side`);
  await page.keyboard.press('/');
  await page.keyboard.type('4.7k');
  same(await page.locator('.find-name').allTextContents(), ['R2'], 'found by value');
  await page.locator('.find-input').fill('');
  const all = await page.locator('.find-row').count();
  await page.locator('.find-popup .seg [data-kind="net"]').click();
  const nets = await page.locator('.find-row').count();
  check(nets > 5 && nets < all, `the list has parts and nets (${all}), or nets only (${nets})`);
  same(await page.locator('.find-row .find-kind').first().textContent(), 'Net', 'nets only');
  await page.locator('.find-popup .seg [data-kind="all"]').click();
  await page.keyboard.type('zzz');
  check(/No parts or nets match/.test(await page.locator('.find-count').textContent()), 'no match: said so');
  await page.keyboard.press('Escape'); await page.keyboard.press('Escape');
  check(!await page.locator('.find-popup').isVisible(), 'Escape closes the list');

  await find('c2');
  await sees(async () => [await boxes(), q().get('part')], [[0, 1], 'C2'], 'C2: outlined in head only, in the URL');
  await holds(async () => /Part C2 only in head/.test(await bar()), `C2: said to be only in head: ${await bar()}`);
  await sees(async () => await page.locator('.focus-name').allTextContents(), ['C2'], 'its name on the board');
  await shot('part');
  await version('base');
  await holds(async () => /C2 is only in head\./.test(await bar()), 'C2 in base: why nothing is shown');
  await version('both');
  await find('r10');
  await sees(async () => [await on('Board side'), await boxes()], ['Bottom', [1, 1]], 'R10 is on the bottom: the board is turned');
  await find('/led');
  same(q().get('net'), '/LED', 'a net on the bottom');
  await page.keyboard.press('Escape');
  await page.waitForTimeout(200);
  await sees(async () => [await boxes(), q().get('part'), await bar()], [[0, 0], null, null], 'Escape clears the selection');

  await page.locator('.seg[aria-label="Board side"] [data-mode="top"]').click();
  await page.keyboard.press('f');
  await settle(page);
  await clickAt(110, 88); // the track from J1 to U1
  await sees(async () => [q().get('net'), await dims()], ['/VBUS', ['d-', 'd-']], 'a click on a track selects its net and dims the rest');
  check(await draws(AMBER) && await draws(AMBER, 1), 'the net is drawn on both sides');
  await shot('net');
  await clickAt(130, 80); // between R1's pads
  await sees(() => q().get('part'), 'R1', 'a click between the pads selects the part');
  await clickAt(115, 100);
  await sees(() => [q().get('part'), q().get('net')], [null, null], 'a click on bare board clears');
  await find('gnd'); // on the bottom only, but for J1's pins
  await page.locator('.seg[aria-label="Board side"] [data-mode="top"]').click();
  await settle(page);
  check(await draws(BLUE, 1), 'copper on the other side, in the other colour');
  for (const [m, want] of [['diff', ['d--']], ['onion', ['d-d-']], ['swipe', ['d-d-']]]) {
    await page.locator(`.seg[aria-label="Compare mode"] [data-mode="${m}"]`).click();
    await settle(page);
    await sees(async () => await dims(), want, `the net stands out in ${m}`);
  }
  await page.keyboard.press('v');
  await page.locator('.layer-name', { hasText: /^F\.Cu$/ }).click();
  await settle(page);
  await holds(async () => /GND has no copper on Edge|GND \d+ pins/.test(await bar()), 'one layer: the net stays selected');
  await page.locator('.seg[aria-label="Board view"] [data-mode="real"]').click();
  await page.locator('.seg[aria-label="Compare mode"] [data-mode="side"]').click();
  await settle(page);

  await find('/vbus');
  await page.locator('[data-show="schematic"]').click();
  await settle(page);
  const place = async () => [decodeURIComponent(page.url().split('/schematic/')[1].split('?')[0]), /Place \d+ of \d+/.exec(await bar())?.[0]];
  same(await place(), ['root/power', 'Place 1 of 2'], 'on to the sheet the net is on');
  await holds(async () => await page.locator('.net-wire').count() === 2 && await page.locator('.net-place').count() === 2, 'its wires are marked');
  await shot('net-sheet');
  await page.locator('[aria-label="Next place"]').click();
  await settle(page);
  same(await place(), ['root/connectors', 'Place 2 of 2'], 'the next place is on another sheet');
  await sees(async () => await page.locator('.side-item .count.here').allTextContents(), ['1 place', '1 place'], 'the sheet list says where');
  await clickAt(54, 52); // J1's symbol
  await sees(() => q().get('part'), 'J1', 'a click on a symbol selects the part');
  await clickAt(75, 52);
  await sees(() => q().get('net'), '/VBUS', 'a click on a wire selects the net');
  await page.locator('[data-show="layout"]').click();
  await settle(page);
  await sees(async () => [/\/layout/.test(page.url()), q().get('net'), await dims()], [true, '/VBUS', ['d-', 'd-']], 'and back to the board');
  await page.reload();
  await settle(page);
  await sees(async () => [q().get('net'), await dims()], ['/VBUS', ['d-', 'd-']], 'a copied link keeps the net');
  await tab('netlist');
  await page.locator('.pick', { hasText: '/SDA' }).first().click();
  await holds(async () => /Net \/SDA/.test(await bar()), 'a net picked in the netlist');
  await tab('bom');
  await page.locator('.pick', { hasText: /^R2$/ }).first().click();
  await settle(page);
  await holds(async () => /Part R2/.test(await bar()) && /\/layout/.test(page.url()) && q().get('part') === 'R2' && (await zoomAt())[2] > 0, `a part picked in the BOM is shown on the board: ${page.url()}`);
  await page.goBack();
  await settle(page);
  check(/\/bom/.test(page.url()), 'and back to the BOM');
  await page.locator('.item-link', { hasText: 'sensor_breakout' }).click();
  await settle(page);
  await sees(async () => await bar(), null, 'another project: nothing selected');
});

await part('findings', async () => {
  await open(`${P}/checks`);
  const text = async (sel) => (await page.locator(sel).first().innerText()).replace(/\s+/g, ' ');
  const side = () => on('Board side');
  check(/^7 new or worse findings 1 ERC, 2 DRC, 2 Grid, 2 Impedance/.test(await text('.findings-new')), `new ones first: ${(await text('.findings-new')).slice(0, 80)}`);
  same(await page.locator('.tabs .tab[data-tab="checks"] .tab-count').textContent(), '7', 'the tab counts the new ones');
  same([await text('.findings-existing summary'), await page.locator('.findings-existing').getAttribute('open')], ['3 existing findings 1 ERC, 2 DRC', null], 'existing ones are folded');
  check(/Worse, in base: warning, actual 0.18 mm/.test(await text('.findings-new tr:has-text("Clearance")')), 'a worse one is among them, with what base said');
  check(/sheet Sensors or Connectors \(same file\)/.test(await text('.findings-new tr:has-text("Pin not connected")')), 'a file used by two sheets: both named');
  await shot('findings');
  await page.locator('.findings-new tr', { hasText: 'Pin not connected' }).locator('a').click();
  await settle(page);
  await holds(async () => /schematic\/root%2Fsensors/.test(page.url()) && await page.locator('svg.bd2-overlay .hl').count(), `ERC: the sheet it is on, zoomed: ${page.url()}`);
  const z = await zoomAt();
  check(Math.hypot(z[0] - 85, z[1] - 72) < 3 && z[2] < 60, `ERC: the spot: ${z}`);
  await tab('checks');
  await page.locator('.findings-existing summary').click();
  await page.locator('.findings-existing tr', { hasText: 'Pins of type' }).locator('a').click();
  await settle(page);
  check(/schematic\/root%2Fpower/.test(page.url()), `ERC without the viewer's id: KiCad's /Power/ is found: ${page.url()}`);
  await open(`${P}/checks`); // Layout not opened before
  await page.locator('.findings-existing summary').click();
  check(/Elsewhere in base, 30.0 mm from here/.test(await text('.findings-existing tr:has-text("Track width")')), 'the same items at another spot: said');
  await page.locator('.findings-existing tr', { hasText: 'Track width' }).locator('a').click();
  await settle(page);
  same([await side(), q().get('side')], ['Bottom', 'bottom'], 'DRC on the bottom opens the bottom');
  const at = await zoomAt();
  check(Math.hypot(at[0] - 106, at[1] - 95) < 3, `DRC: the spot: ${at}`);
  await tab('checks');
  await page.locator('.findings-new tr', { hasText: 'Silkscreen overlap' }).locator('a').click();
  await settle(page);
  same(await side(), 'Top', "one without the backend's side: KiCad's F.Silkscreen says it");
  await find('r1');
  await tab('checks');
  await page.locator('.findings-new tr', { hasText: 'Clearance' }).locator('a').click();
  await settle(page);
  const near = await zoomAt();
  check(Math.hypot(near[0] - 135.3, near[1] - 91.6) < 3, `a finding wins over the selected part: ${near}`);
  await page.keyboard.press('Escape');
  await tab('checks');
  await page.locator('.findings-fixed summary').click();
  await page.locator('.findings-fixed tr', { hasText: 'unconnected end' }).locator('a').click();
  await settle(page);
  same([await pressed(), await panes()], ['Base', ['base']], 'a fixed one is shown in base');
  await version('both');
  // base has no result: nothing is called new or existing
  await open('#/p/renumbered/checks');
  const all = (await page.locator('.view-box').innerText()).replace(/\s+/g, ' ');
  check(/Which findings are new is not known/.test(all) && /Base has no DRC result/.test(all) && /2 findings that may be new or old 2 DRC/.test(all) && !/No new|existing/.test(all), `not compared: ${all.slice(0, 200)}`);
  same(await page.locator('.view-box .findings-unknown tbody tr').count(), 2, 'they are listed all the same');
  await version('base');
  check(/No findings in base Base has no DRC result/.test((await page.locator('.view-box').innerText()).replace(/\s+/g, ' ')), 'base alone: it has no result');
  await version('both');
});

await part('changes', async () => {
  await open(`${P}/schematic/root`);
  const row = page.locator('.change-row', { hasText: 'R2' }).first();
  const line = async (l) => (await l.innerText()).replace(/\s+/g, ' ').trim();
  same(await line(row.locator('.change')), 'R2 10k DNP → 4.7k footprint R_0402 → R_0603 RC0603FR-074K7L · C99782', 'a part: before and after, the rest below');
  same([await row.locator('del').first().textContent(), await row.locator('ins').first().textContent(), await row.locator('.say-fields').isVisible()], ['10k DNP', '4.7k', false], 'old and new marked, fields hidden');
  await row.locator('.change').click(); // the fields are offered on the picked change
  await row.locator('summary').click();
  same(await row.locator('.say-fields tr').count(), 2, 'Show fields');
  await row.locator('.change').click();
  await page.waitForTimeout(300);
  check(await row.locator('.say-fields').isVisible(), 'the fields stay open when the change is picked again');
  await shot('changes');
  await open(`${P}/schematic/root%2Fpower`);
  const note = page.locator('.change-row', { hasText: 'Revision history' });
  await note.locator('.change').click();
  await settle(page);
  same([await note.locator('.change .say-row').count(), (await note.locator('.say-row').first().innerText()).replace(/\s+/g, ' ')], [8, '−Rev A: first board'], 'an edited text: its changed lines');
  same((await note.locator('summary').textContent()), 'Show 7 more lines', 'and the others behind a click');
  await note.locator('summary').click();
  check(/3 more changed lines are not in this review/.test(await line(note)), 'what the review left out is said');
  await tab('bom');
  const cells = async (ref) => (await page.locator('.view-box tbody tr', { has: page.locator('.pick', { hasText: new RegExp(`^${ref}$`) }) }).locator('td').allInnerTexts()).map((t) => t.replace(/\s+/g, ' ').trim());
  same((await cells('R2')).slice(1), ['R2', '10k → 4.7k', 'DNP → populated', 'RC0603FR-0710KL → RC0603FR-074K7L C98220 → C99782', 'Resistor_SMD:R_0603_1608Metric', 'Show 1 field'], 'BOM: DNP and part number, old and new');
  same((await page.locator('.view-box thead th').allInnerTexts()).map((t) => t.trim()), ['Status', 'Ref', 'Value', 'DNP', 'Part number', 'Footprint', 'Other fields'], 'BOM columns');
  await shot('bom');
  await page.locator('.pick', { hasText: /^U9$/ }).click(); // not on the board
  await settle(page);
  check(/\/schematic/.test(page.url()), `a part that is not on the board opens in the schematic: ${page.url()}`);
  await page.keyboard.press('Escape');
});

const ready = async () => {
  await page.waitForFunction(() => document.querySelector('.pcba3d-host')?.dataset.ready !== undefined, null, { timeout: 120000 });
  await page.waitForTimeout(300);
  await page.waitForFunction(() => document.querySelector('.kp3d')?.dataset.painting !== '1', null, { timeout: 60000 });
  await page.waitForTimeout(700);
};

/** The change list as it is: title, rows by name, the picked one, what is ticked. */
const changeList = () => page.evaluate(() => ({
  head: [...document.querySelectorAll('.changes-head h2, .changes-done')].map((e) => e.textContent).join(', '),
  names: [...document.querySelectorAll('.changes-body > .change-list > .change-row')].map((r) => r.querySelector('.change-title').textContent),
  on: document.querySelector('.change.active .change-title')?.textContent ?? null,
  ticked: [...document.querySelectorAll('.change-row > input:checked')].map((c) => c.closest('.change-row').querySelector('.change-title').textContent),
  folds: [...document.querySelectorAll('.change-group > summary')].map((s) => s.textContent),
}));
const row = (name) => page.locator('.change-row', { has: page.locator('.change-title', { hasText: new RegExp(`^${name}$`) }) }).first();
const outlined = () => page.locator('svg.bd2-overlay .hl').count();
const storedTicks = () => page.evaluate(() => { try { return Object.values(JSON.parse(localStorage.getItem('kipr.reviewed')) || {}).flatMap((v) => v.ids).length; } catch { return -1; } });

await part('list', async () => {
  // it opens on the first change, on the sheet and side where that is
  await open(P);
  let l = await changeList();
  await sees(async () => [l.head, l.on, /\/schematic\/root%2Fsensors\?/.test(page.url()), (await outlined()) > 0], ['14 changes, 0 reviewed', 'C2', true, true], `a project opens on its first change: ${page.url()}`);
  check((await zoomAt())[2] < 80, `and zoomed to it: ${q().get('z')}`);
  await shot('list-first');
  await open('#/p/planes');
  await sees(async () => [await on('Board side'), (await changeList()).on, (await outlined()) > 0], ['Top', 'R1', true], 'a board opens on the side of its first change');
  await open('#/p/planes/layout?view=real&side=bottom');
  same([await on('Board side'), (await changeList()).on], ['Bottom', null], 'an address that names a side is not overruled');

  // the same list beside every view, the picked change with it
  await open(`${P}/schematic/root`);
  const { names } = await changeList();
  same(names.slice(0, 5), ['C2', 'R2', 'U1', 'U5', 'U9'], 'each part once, though the schematic and the board both have it');
  await row('R2').locator('.change').click();
  await settle(page);
  for (const t of ['layout', 'bom', 'netlist', 'checks', 'schematic']) {
    await tab(t);
    l = await changeList();
    same([l.names, l.on, q().get('change') !== null], [names, 'R2', true], `the list in ${t}`);
    if (t === 'layout') { const z = await zoomAt(); check(Math.hypot(z[0] - 130, z[1] - 84) < 2 && z[2] < 30 && await outlined(), `layout: gone to the picked change: ${z}`); }
    if (t === 'bom') same(await page.locator('tr.current').evaluateAll((rs) => rs.map((r) => r.children[1].textContent)), ['R2'], 'BOM: its row is marked');
  }
  await tab('layout');
  await page.keyboard.press('f');
  await page.waitForTimeout(400);
  await tab('schematic');
  await tab('layout');
  same(q().get('z'), null, 'a tab one comes back to is as it was left');

  // n goes through all of it, into the view that can show the change, and on to the next project
  await open(`${P}/layout?view=real&side=top`);
  const seen = [];
  for (let k = 0; k < names.length; k++) { await page.keyboard.press('n'); await settle(page); seen.push([(await changeList()).on, /#\/p\/[^/]+\/(\w+)/.exec(page.url())?.[1]]); }
  same(seen.map(([x]) => x), names, 'n goes through the whole list');
  same([seen.find(([x]) => x === 'U5')[1], seen.find(([x]) => x === 'zone')[1]], ['schematic', 'layout'], 'a change the open view does not have opens the one that has it');
  await page.keyboard.press('n');
  await settle(page);
  check(!/demo_board/.test(page.url()) && (await changeList()).on !== null, `at its end the next project: ${page.url()}`);
  await page.keyboard.press('p');
  await settle(page);
  same([/demo_board/.test(page.url()), (await changeList()).on], [true, names.at(-1)], 'and p back again');

});

await part('ticks', async () => {
  let l;
  // kept in the browser, one key ticks and goes on
  await open(`${P}/schematic/root`);
  await row('R2').locator('.change').click();
  await settle(page);
  await page.keyboard.press('e');
  await settle(page);
  l = await changeList();
  same([l.head, l.on, l.ticked], ['14 changes, 1 reviewed', 'U1', ['R2']], 'e marks a change as reviewed and goes to the next one');
  await row('U5').locator('input').focus();
  await page.keyboard.press('Space');
  same(await page.evaluate(() => [document.activeElement.type, document.activeElement.closest('.change-row')?.querySelector('.change-title').textContent]), ['checkbox', 'U5'], 'the keyboard stays on the row');
  check(/2 of 14 reviewed/.test(await page.locator('.item-link.active').innerText()), 'the project list counts along');
  await page.reload();
  await settle(page);
  same((await changeList()).ticked, ['R2', 'U5'], 'a reload keeps the ticks');
  await open(P);
  same((await changeList()).on, 'C2', 'it opens on the first change that is not reviewed');
  await row('C2').locator('input').check();
  await open(P);
  same((await changeList()).on, 'U1', 'the first one reviewed: on the next');
  await page.locator('.mark-reviewed').click();
  await settle(page);
  await row('U1').locator('.change').click();
  same(await page.locator('.mark-reviewed').textContent(), 'Mark as not reviewed', 'a reviewed change can be taken back');
  await page.locator('.mark-reviewed').click();
  same((await changeList()).ticked.includes('U1'), false, 'and then is not reviewed');
  if (a.mode === 'http') {
    // a later push altered R2 and nothing else: its tick falls off, the others stay
    await page.route('**/project-review.json', async (route) => {
      const d = JSON.parse(fs.readFileSync(path.join(a.site, 'project-review.json'), 'utf8'));
      const x = d.projects.find((p) => p.slug === 'demo_board').change_list.items.find((i) => i.ref === 'R2');
      x.id = 'ffffffffffffffff'; x.say.is[0][2] = '4.3k';
      d.head = { ...d.head, sha: '9'.repeat(40), ref: '9'.repeat(40), short: '9999999' };
      await route.fulfill({ json: d });
    });
    await open(`${P}/schematic/root`);
    same((await changeList()).ticked, ['C2', 'U5'], 'a change that a later push altered is not ticked any more, the others are');
    const header = await page.locator('#header').innerText();
    same([header.split('9999999').length - 1, /9{8}/.test(header)], [1, false], 'the header names each commit once');
    await page.unroute('**/project-review.json');
    // the review of one project: no list of projects, its header in one line, and the drawing gets most of a laptop's window
    await page.route('**/project-review.json', async (route) => { const d = JSON.parse(fs.readFileSync(path.join(a.site, 'project-review.json'), 'utf8')); await route.fulfill({ json: { ...d, fonts: null, projects: d.projects.filter((p) => p.slug === 'planes') } }); });
    await page.setViewportSize({ width: 1366, height: 650 });
    await open('#/');
    same([/#\/p\/planes\/layout/.test(page.url()), await page.locator('#project-list').count()], [true, 0], 'a review of one project opens it');
    const size = (sel) => page.locator(sel).first().evaluate((e) => { const b = e.getBoundingClientRect(); return [b.width, b.height]; });
    const [[w, h], [, line]] = [await size('.stage-wrap'), await size('#header')];
    const least = await page.locator('.diff-main > .notice:visible').count() ? 0.6 : 0.66; // without WebGL2 a line says so
    check(w * h > least * 1366 * 650 && line < 46, `the drawing gets ${(100 * w * h / 1366 / 650).toFixed(0)} % of the window, the header is ${line} px high`);
    await shot('list-laptop');
    await page.unroute('**/project-review.json');
    await open(`${P}/layout?view=real&side=top`); // several projects, six tabs, each with a count
    const [, full] = await size('#header');
    check(full < 46, `the header of a large review is one line on a laptop, too: ${full} px`);
    // the same with a pull request's number of five digits and a long name, down to a small laptop's width
    await page.route('**/project-review.json', async (route) => { const d = JSON.parse(fs.readFileSync(path.join(a.site, 'project-review.json'), 'utf8')); await route.fulfill({ json: { ...d, pr: 12345, projects: d.projects.map((p) => (p.slug === 'demo_board' ? { ...p, name: 'demo_board_with_quite_a_long_name' } : p)) } }); });
    for (const width of [1200, 1280, 1366, 1440]) {
      await page.setViewportSize({ width, height: 650 });
      await open(`${P}/bom`);
      const [[, high], over] = [await size('#header'), await page.evaluate(() => Math.max(...[...document.querySelectorAll('#header > *')].map((e) => e.getBoundingClientRect().right)) - innerWidth)];
      check(high < 46 && over <= 0 && await page.locator('#header .pr').isVisible(), `header at ${width} px with a pull request: ${high} px high, ${over} px too wide`);
    }
    await page.unroute('**/project-review.json');
    await page.setViewportSize({ width: 1440, height: 900 });
  }
  await page.evaluate(() => localStorage.removeItem('kipr.reviewed'));
  same(await storedTicks(), 0, 'nothing is kept without ticks');

});

await part('folds', async () => {
  let l;
  await open('#/p/planes/layout?view=layers&side=top');
  l = await changeList();
  same([l.head, l.names, l.folds], ['263 changes, 0 reviewed', ['R1', 'R10', 'GND zone'], ['260 tracks rerouted', '2 zones refilled, no visible change']], 'many of a kind are one line, the refill that came closer to another net is not');
  same([await page.locator('.change-group .change-row').count(), await page.locator('.change-fold.quiet input').count()], [0, 0], 'folded rows are not made yet, and quiet ones need no tick');
  await sees(async () => await page.locator('.bd2-pane').first().locator('.mark').count(), 3, 'no boxes around refills nobody can see');
  await shot('list-folds');
  await page.locator('.change-group > summary', { hasText: 'refilled' }).click();
  await page.locator('.change-group[data-group="refill"] .change').first().click();
  await settle(page);
  await sees(async () => [(await changeList()).on, (await outlined()) > 0], ['GND zone', true], 'the folded line opens, and a click shows the zone');
  await sees(async () => (await page.locator('.layer-row[data-layer="B.Cu"] .badge').textContent()), 'refilled', 'a layer that was only refilled says so');
  const rowsShown = () => page.locator('.layer-row:visible').evaluateAll((l) => l.map((r) => [r.dataset.layer, r.querySelector('input').checked, !!r.querySelector('.badge')]));
  const few = await rowsShown();
  check(few.every(([, ticked, differs]) => ticked || differs) && few.some(([, , differs]) => !differs), `the layer menu names what is drawn and what differs: ${JSON.stringify(few)}`);
  await page.locator('.all-layers').click();
  check((await rowsShown()).length > few.length, 'and all layers on request');
  await page.locator('.all-layers').click();
  const fold = page.locator('.change-fold', { hasText: '260 tracks' });
  await fold.locator(':scope > input').check();
  check(/^263 changes, 260 reviewed/.test((await changeList()).head), 'a tick for the whole line');
  await fold.locator(':scope > input').uncheck();
  await row('GND zone').locator('.change').click();
  await page.keyboard.press('n');
  await settle(page);
  same([(await changeList()).on, await fold.locator('.change-row').count()], ['/D0', 200], 'n opens the folded line; a long one is cut');
  await page.locator('.changes-filter').fill('/D255');
  same(await fold.locator('.change-title').allTextContents(), ['/D255'], 'the filter finds what was cut');
  await page.locator('.changes-filter').fill('');
  await row('R1').locator('input').check();
  await page.locator('.changes-tools input[type=checkbox]').check();
  same((await changeList()).names, ['R10', 'GND zone'], 'Hide reviewed');
  await page.locator('.changes-tools input[type=checkbox]').uncheck();
  await row('R1').locator('input').uncheck();

});

await part('places', async () => {
  // another address while the view is still writing its own (the zoom, once it has settled): the new one wins
  await open(`${P}/layout?view=real&side=top`);
  for (const wait of [0, 120, 190, 210]) {
    await row('U1').locator('.change').click();
    await page.evaluate((ms) => new Promise((done) => { setTimeout(() => {
      location.hash = '#/p/stacked/layout?view=real&side=top'; // hashchange comes later
      document.querySelector('.stage-wrap').dispatchEvent(new WheelEvent('wheel', { deltaY: -100, bubbles: true }));
      const until = performance.now() + 260; while (performance.now() < until); // the old view's timer is due first
      done();
    }, ms); }), wait);
    await settle(page);
    check(/#\/p\/stacked\//.test(page.url()), `an address opened ${wait} ms after a click is not written over: ${page.url()}`);
    await page.evaluate((h) => { location.hash = h; }, `${P}/layout?view=real&side=top`);
    await settle(page);
  }

  // what is copied opens for a colleague: here the page's address would not
  await open(`${P}/layout?view=real&side=top`);
  await row('U1').locator('.change').click();
  await settle(page);
  const copied = await page.evaluate(async () => {
    let text = null;
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (t) => { text = t; } } });
    document.querySelector('.copy-link').click();
    await new Promise((f) => { setTimeout(f, 50); });
    return text;
  });
  const lines = (copied || '').split('\n');
  check(lines.length === 3 && lines[0] === 'https://github.com/example/boards/pull/12' && lines[1] === 'demo_board, Layout, U1' && /paste this line into the review: #\/p\/demo_board\/layout\?change=[0-9a-f]{16}$/.test(lines[2]), `Copy link: ${copied}`);
  await open('#/p/stacked/layout?view=real&side=bottom');
  // by the keys, as a reader does it: copied somewhere else, pasted anywhere on the page
  await page.evaluate((text) => { const e = document.createElement('textarea'); e.id = 'else'; e.value = text; document.body.append(e); e.select(); }, copied);
  await page.keyboard.press('Control+C');
  await page.evaluate(() => { document.querySelector('#else').remove(); });
  await page.keyboard.press('Control+V');
  await settle(page);
  const z = await zoomAt();
  check(/demo_board\/layout/.test(page.url()) && (await changeList()).on === 'U1' && Math.hypot(z[0] - 119.5, z[1] - 85) < 3, `pasted into the review it goes there: ${page.url()}`);
  same([await page.locator('.find-popup').isVisible(), await page.locator('.find-input').inputValue()], [false, ''], 'and leaves nothing in the search');
  await open(`${P}/layout?change=0000000000000000`);
  check(/not in this review/.test(await page.locator('.view-head > .notice:visible').innerText()), 'a change that is gone: said');
  // what other tabs have is named under the list, and leads there
  await open(`${P}/layout?view=real&side=top`);
  await page.locator('.changes .elsewhere button', { hasText: /nets? changed/ }).click();
  await page.waitForFunction(() => /\/netlist/.test(location.hash));
  // the same in the tab that is open, with a change picked: the reader is told, and the pick does not stay as if it were the one
  await open(`${P}/layout?view=real&side=top`);
  await row('U1').locator('.change').click();
  await settle(page);
  const said = page.locator('.view-head > .notice:visible', { hasText: 'not in this review' });
  same([(await changeList()).on, await said.count()], ['U1', 0], 'before: U1 is picked, nothing is said');
  await page.evaluate(() => { location.hash = '#/p/demo_board/layout?change=1111111111111111'; });
  await page.waitForFunction(() => !document.querySelector('.change.active'));
  same([(await changeList()).on || null, await said.count()], [null, 1], 'a change that is gone, in the open tab: said, and nothing is picked');
  await row('R2').locator('.change').click();
  await settle(page);
  same([(await changeList()).on, await said.count()], ['R2', 0], 'after another pick the line is gone');

  // a phone: the drawing on top, the list one row under it, and a tap shows the change
  await page.setViewportSize({ width: 390, height: 700 });
  await open(`${P}/layout?view=real&side=top`);
  const at = (sel) => page.locator(sel).first().evaluate((e) => { const b = e.getBoundingClientRect(); return { top: b.top, bottom: b.bottom, height: b.height }; });
  const [stage, strip] = [await at('.stage-wrap'), await at('.changes')];
  check(stage.top >= 0 && stage.bottom <= strip.top + 1 && strip.bottom <= 701 && stage.height > 300, `phone: the drawing ${Math.round(stage.top)}-${Math.round(stage.bottom)}, the list under it ${Math.round(strip.top)}-${Math.round(strip.bottom)}`);
  await row('U1').locator('.change').click();
  await settle(page);
  const now = await at('.stage-wrap'); const hl = await at('svg.bd2-overlay .hl');
  check(now.top === stage.top && hl.top > now.top && hl.bottom < now.bottom, 'phone: a tap on a change shows it, the drawing stays where it is');
  await shot('list-phone');
  await page.setViewportSize({ width: 1440, height: 900 });
});

await part('kept', async () => {
  const ready = () => page.waitForFunction(() => document.querySelector('.pcba3d-host')?.dataset.ready !== undefined && document.querySelector('.kp3d')?.dataset.painting !== '1' && document.querySelector('.kp3d-progress')?.hidden, null, { timeout: 120000 });
  const cam = () => page.evaluate(() => { const v = document.querySelector('.pcba3d-host').viewer3d.view; return v.cameraText().split(',').map(Number); });
  const apart = (x, y) => Math.max(...x.map((v, i) => Math.abs(v - y[i])));
  await open(`${P}/layout?view=real&side=top`);
  await row('R2').locator('.change').click();
  await settle(page);
  await page.keyboard.press('3');
  await ready();
  await page.waitForTimeout(600);
  const selected = () => page.evaluate(() => [...document.querySelector('.pcba3d-host').viewer3d.view.selected.head]);
  same([await selected(), q().get('cam'), q().get('mode')], [['R2'], null, null], '3D: the picked change is selected and gone to');
  await page.evaluate(() => { window.kept = document.querySelector('.pcba3d-host').viewer3d; });
  await page.locator('.kp3d-modes [data-mode="overlay"]').click();
  const c = await page.locator('.kp3d-canvas').boundingBox();
  await page.mouse.move(c.x + c.width / 2, c.y + c.height * 0.3);
  await page.mouse.down(); await page.mouse.move(c.x + c.width / 2 + 90, c.y + c.height * 0.3 + 50, { steps: 5 }); await page.mouse.up();
  await page.waitForTimeout(1500);
  const before = await cam();
  check(q().get('mode') === 'overlay' && (q().get('cam') || '').split(',').length === 9, `3D: mode and camera are in the address: ${page.url()}`);
  const link = `#${page.url().split('#')[1]}`;
  const frames = () => page.evaluate(() => window.kept.view.viewer.stats.frames);
  await tab('schematic');
  const drawn3d = await frames();
  await page.waitForTimeout(1000);
  await tab('pcba3d');
  same([await frames() - drawn3d, await page.evaluate(() => window.kept.view.canvas.clientWidth > 300)], [0, true], '3D: it does not draw while another tab is open, nor because one comes back');
  await tab('schematic');
  await row('U1').locator('.change').click(); // something else is picked meanwhile
  await settle(page);
  const t0 = Date.now();
  await page.keyboard.press('3');
  await page.waitForTimeout(300);
  same(await page.evaluate(() => [document.querySelector('.pcba3d-host').viewer3d === window.kept, document.querySelector('.kp3d').dataset.mode, document.querySelector('.kp3d-progress').hidden]), [true, 'overlay', true], '3D: back in the tab it is the same view, not loaded again');
  same(await selected(), ['U1'], '3D: with what was picked meanwhile');
  check(Date.now() - t0 < 5000, `3D: back after ${Date.now() - t0} ms`);
  await page.locator('.item-link', { hasText: 'demo_panel' }).click();
  await settle(page);
  same(await page.evaluate(() => window.kept.view.disposed), true, '3D: another project opens: its memory is given back');
  await open(link);
  await ready();
  await page.waitForTimeout(800);
  same(await page.evaluate(() => document.querySelector('.kp3d').dataset.mode), 'overlay', '3D: a copied link opens the mode');
  check(apart(await cam(), before) < 0.2, `3D: and looks from the same place: ${await cam()} / ${before}`);
  // a part on the other side: the board turns
  await open('#/p/planes/pcba3d');
  await ready();
  await row('R10').locator('.change').click();
  await page.waitForTimeout(1200);
  check((await cam())[2] < 0, `3D: a part on the bottom is seen from below: ${await cam()}`);
  await shot('kept-bottom');
});

await part('names', async () => {
  const N = '#/p/renumbered';
  /** Per pane the outlined boxes' middles, KiCad mm. */
  const at = () => page.locator('.bd2-pane').evaluateAll((ps) => ps.map((p) => [...p.querySelectorAll('.focus-box')].map((r) => {
    const n = (k) => Number(r.getAttribute(k));
    return [Math.round(n('x') + n('width') / 2), Math.round(-(n('y') + n('height') / 2))];
  })));
  await open(`${N}/layout?view=top&mode=side&ver=base`);
  await find('r1'); // in base at (130, 80), 10k; head calls that one R2, and its R1 is at (130, 84), 22k
  same(await at(), [[[130, 80]]], 'R1 in base: the part the base calls R1');
  await holds(async () => /Part R1 R2 in head 10k/.test(await bar()), `R1 in base: its own value, and its name in head: ${await bar()}`);
  await version('head');
  same(await at(), [[[130, 84]]], 'R1 in head: the part head calls R1');
  await holds(async () => /Part R1 R2 in base 22k/.test(await bar()), `R1 in head: ${await bar()}`);
  await version('both');
  same(await at(), [[[130, 80]], [[130, 84]]], 'R1 compared: each version its own');
  await version('base');
  await find('c1');
  same(await at(), [[[130, 88]]], 'C1 is found in base, where it has that name');
  await clickAt(130, 88);
  await sees(() => q().get('part'), 'C1', 'a click in base selects it by the name it has there');
  await version('head');
  await holds(async () => /C1 is called C7 in head\./.test(await bar()), `C1 in head: what it is called: ${await bar()}`);
  await shot('names-renumbered');

  await version('both');
  await find('/data');
  await page.locator('.seg[aria-label="Board side"] [data-mode="top"]').click();
  await settle(page);
  same([await draws(AMBER, 1), await drawn(AMBER)], [true, 0], 'a renamed net: its new name in head only');
  await find('/sda');
  same([await draws(AMBER), await drawn(AMBER, 1)], [true, 0], 'a renamed net: its old name in base only, though the layer is unchanged');
  await version('base');
  check(await draws(AMBER) && !/no copper/.test(await bar()), `/SDA in base: ${await bar()}`);

  await version('both');
  await find('d1');
  same(await at(), [[[112, 76], [145, 78]], [[112, 76], [145, 78]]], 'D1 on two footprints: both outlined');
  await holds(async () => /Part D1 LED .* 2 on the board/.test(await bar()), `D1: said to be there twice: ${await bar()}`);
  await find('d1·1');
  same(await at(), [[[145, 78]], [[145, 78]]], 'D1·1: that one alone');
  await page.keyboard.press('Escape');
  await clickAt(145, 78); // zoomed in there: between its pads
  await sees(() => q().get('part'), 'D1·1', 'a click selects the one that is there');
  await find('/guard');
  check(/Net \/GUARD (Zoom|Show)/.test(await bar()) && await draws(AMBER), `a net no pad is on is found and drawn: ${await bar()}`);
  await tab('checks');
  await page.keyboard.press('/');
  same(await page.evaluate(() => document.activeElement?.getAttribute('aria-label')), 'Filter projects', 'ERC/DRC: / goes to the project filter');
  await tab('layout');
  await page.keyboard.press('/');
  same(await page.evaluate(() => document.activeElement?.getAttribute('aria-label')), 'Find part or net', 'layout: / goes to the search');
  await page.keyboard.press('Escape'); await page.keyboard.press('Escape');

  if (!await page.evaluate(() => !!document.createElement('canvas').getContext('webgl2'))) { console.log(`select (${a.browser}): no WebGL2 here, 3D not tried`); return; }
  /** Middle of the amber part on the canvas (the board from above, the same frame each time), shares of its size. */
  const amber = async () => {
    const png = (await page.locator('.kp3d-stage canvas').screenshot({ timeout: 60000 })).toString('base64');
    return page.evaluate(async (b64) => {
      const bmp = await createImageBitmap(new Blob([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], { type: 'image/png' }));
      const c = document.createElement('canvas'); c.width = bmp.width; c.height = bmp.height;
      const g = c.getContext('2d'); g.drawImage(bmp, 0, 0);
      const d = g.getImageData(0, 0, c.width, c.height).data;
      let n = 0; let sx = 0; let sy = 0;
      for (let i = 0; i < d.length; i += 4) if (d[i] > 190 && d[i + 1] > 110 && d[i + 1] < 200 && d[i + 2] < 60) { n++; sx += (i / 4) % c.width; sy += Math.floor(i / 4 / c.width); }
      return n ? { n, x: +(sx / n / c.width).toFixed(3), y: +(sy / n / c.height).toFixed(3) } : { n };
    }, png);
  };
  const above = async (v, ref) => { await open(`${N}/pcba3d?ver=${v}&part=${ref}`); await ready(); await page.locator('.kp3d-toolbar button', { hasText: /^Top$/ }).click(); await page.waitForTimeout(500); return amber(); };
  const [b1, b2, h1, h2] = [await above('base', 'R1'), await above('base', 'R2'), await above('head', 'R1'), await above('head', 'R2')];
  await shot('names-3d');
  const near = (p, o) => p.n > 20 && o.n > 20 && Math.abs(p.x - o.x) < 0.01 && Math.abs(p.y - o.y) < 0.01;
  check(near(b1, h2) && near(b2, h1), `3D: base's R1 is where head has R2, and the other way round ${JSON.stringify({ b1, b2, h1, h2 })}`);
  const [bc, hc] = [await above('base', 'C1'), await above('head', 'C7')];
  check(near(bc, hc), `3D: C1 in base is the part head calls C7 ${JSON.stringify({ bc, hc })}`);
  check(b2.y - b1.y > 0.03, `3D: R1 is above R2 in base ${JSON.stringify({ b1, b2 })}`);

  const mask = page.locator('input[data-toggle="mask"]');
  same(await mask.isEnabled(), true, '3D: Soldermask can be switched on the board from the gerbers');
  await more3d(page);
  await page.locator('.kp3d-board-source button', { hasText: 'GLB' }).click();
  same([await mask.isEnabled(), await page.locator('button[data-toggle="paste"]').isEnabled()], [false, false], '3D: not on the GLB\'s board, which has none (nor paste)');
  await page.locator('.kp3d-board-source button', { hasText: 'Fab' }).click();
  same(await mask.isEnabled(), true, '3D: and again on the board from the gerbers');
});

await part('views', async () => {
  const S = '#/p/stacked';
  const gl = await page.evaluate(() => !!document.createElement('canvas').getContext('webgl2'));
  /** What pane i shows at a point of the board, its pictures over each other: [r, g, b, a]. */
  const colour = async (x, y, i = 0) => {
    await page.mouse.move(2, 2);
    const [px, py] = await spot(x, y, i);
    await page.mouse.move(2, 2);
    return page.evaluate(([cx, cy, n]) => {
      const c = document.createElement('canvas'); c.width = 1; c.height = 1;
      const g = c.getContext('2d');
      for (const s of document.querySelectorAll('.bd2-pane')[n].querySelectorAll('.bd2-slot canvas')) {
        const r = s.getBoundingClientRect();
        const flip = new DOMMatrix(getComputedStyle(s).transform).a < 0;
        const u = (cx - r.left) / r.width; const v = (cy - r.top) / r.height;
        if (u < 0 || u >= 1 || v < 0 || v >= 1) continue;
        g.drawImage(s, (flip ? 1 - u : u) * s.width, v * s.height, 1, 1, 0, 0, 1, 1);
      }
      return [...g.getImageData(0, 0, 1, 1).data];
    }, [px, py, i]);
  };
  /** Look at 5 mm of the board around a point. */
  const near = async (x, y) => {
    await page.evaluate((z) => { const [h, s] = location.hash.split('?'); const u = new URLSearchParams(s); u.set('z', z); location.hash = `${h}?${decodeURIComponent(u)}`; }, `${x},${y},5`);
    await settle(page); await page.waitForTimeout(400);
  };
  const far = (p, r) => Math.abs(p[0] - r[0]) + Math.abs(p[1] - r[1]) + Math.abs(p[2] - r[2]);
  const menu = () => page.locator('.layer-panel').isVisible();
  const ticked = () => page.locator('.layer-list input:checked').evaluateAll((l) => l.map((c) => c.closest('.layer-row').dataset.layer));

  // older addresses
  await open(`${S}/layout?view=bottom&mode=side`);
  await sees(async () => [await on('Board view'), await on('Board side'), await menu(), q().get('view'), q().get('side')], ['Real', 'Bottom', false, 'real', 'bottom'], 'view=bottom is Real from below, without a layer menu');
  same(await page.locator('.seg[aria-label="Board view"] .seg-btn').allTextContents(), ['Real', 'Layers'], 'two views');
  await open(`${S}/layout/In1.Cu?view=top&mode=side`);
  await sees(async () => [await on('Board view'), await on('Board side'), await menu(), await page.locator('.layer-row.focus').getAttribute('data-layer')], ['Layers', 'Top', true, 'In1.Cu'], 'a layer in the address is that layer in Layers');
  await open(`${S}/layout?view=layers&mode=side`);
  same([await on('Board view'), await on('Board side'), await on('Layer look')], ['Layers', 'Top', 'Opaque'], 'view=layers is seen from the top');
  if (!gl) { console.log(`select (${a.browser}): no WebGL2 here, pictures of the views not tried`); return; }

  // opaque: what is in front hides what is behind; from below it is the bottom. A via's rim is on every layer.
  const red = [199, 51, 51]; const blue = [77, 128, 196]; const rim = [112.22, 96];
  await near(112, 96);
  const top = await soon(() => colour(...rim), (c) => far(c, red) < 60 && c[3] === 255);
  check(far(top, red) < 60 && top[3] === 255, `opaque from the top: F.Cu in front: ${top}`);
  await pick('Board side', 'bottom');
  const bottom = await soon(() => colour(...rim), (c) => far(c, blue) < 60 && c[3] === 255);
  check(far(bottom, blue) < 60 && bottom[3] === 255, `opaque from below: B.Cu in front: ${bottom}`);
  await pick('Layer look', 'xray');
  const through = await soon(() => colour(...rim), (c) => far(c, blue) > 60 && far(c, red) > 60);
  check(far(through, blue) > 60 && far(through, red) > 60, `X-ray: every layer shows through: ${through}`);
  await near(110, 89);
  const zone = await soon(() => colour(110, 89), (c) => c[3] > 60 && c[3] < 230);
  check(zone[3] > 60 && zone[3] < 230, `X-ray: a layer alone is see-through: ${zone}`);
  same([q().get('look'), q().get('side'), q().get('on')], ['xray', 'bottom', null], 'look and side are in the address, the usual layers are not');
  await page.locator('#ly-In1_Cu').uncheck();
  await settle(page);
  same((await soon(() => colour(110, 89), (c) => !c[3]))[3], 0, 'an unticked layer is gone');
  check(q().get('on')?.split(',').includes('In2.Cu') && !q().get('on').split(',').includes('In1.Cu'), `the ticked layers are in the address: ${q().get('on')}`);
  await shot('views-xray');
  const before = [page.url(), await ticked()];
  await page.reload(); await settle(page);
  same([page.url(), await ticked(), await on('Layer look'), await on('Board side')], [...before, 'X-ray', 'Bottom'], 'a reload brings all of it back');
  await page.locator('.presets button', { hasText: /^All$/ }).click(); await settle(page);
  same(q().get('on'), 'all', 'every layer');

  // from below both views are mirrored, clicks follow
  for (const v of ['layers', 'real']) {
    await pick('Board view', v);
    await near(146, 100);
    await clickAt(146, 100);
    await sees(() => q().get('part'), 'R10', `${v} from below: a click finds the part where one sees it`);
    await page.keyboard.press('Escape');
  }
  // the pointer says what a click would select
  const tip = async (x, y, want) => { await page.mouse.move(...await spot(x, y)); return soon(() => page.locator('.hover-tip').evaluate((t) => (t.hidden ? null : t.textContent)), (v) => v === want); };
  await page.keyboard.press('s'); await page.keyboard.press('f'); await settle(page);
  same(await on('Board side'), 'Top', 'key s: the other side');
  const over = async (x, y, want, msg) => same(await tip(x, y, want), want, msg);
  await over(108, 96, 'Track · net /THROUGH · F.Cu · 0.25 mm', 'the pointer over a track');
  await sees(async () => await page.locator('.bd2-overlay .hover-line').count(), 1, 'and outlines it');
  await over(112.8, 78, 'Pad R1.2 · net /STEPS', 'over a pad');
  await over(112, 78, 'Part R1 · 10k', 'over a part');
  await over(112.2, 96, 'Via · net /THROUGH', 'over a via');
  await over(104, 104, null, 'over bare board');

  // Real: parts and solder paste
  const box = (k) => page.locator(`input[data-show="${k}"]`);
  same([await box('parts').isChecked(), await box('paste').isChecked(), q().get('show')], [false, false, 'none'], 'the bare board first');
  const under0 = await still(() => colour(146, 100));
  await near(112, 78);
  const [body0, pad0] = [await still(() => colour(112, 78.3)), await still(() => colour(111.2, 78))];
  await box('paste').check(); await settle(page);
  const pad1 = await soon(() => colour(111.2, 78), (c) => far(pad0, c) > 40);
  check(far(pad0, pad1) > 40, `solder paste on the pad: ${pad0} -> ${pad1}`);
  await box('parts').check();
  await page.waitForFunction(() => !document.querySelector('.loading-parts') && document.querySelectorAll('.bd2-pane')[0].querySelectorAll('.bd2-slot').length > 1);
  await settle(page);
  const body1 = await soon(() => colour(112, 78.3), (c) => far(body0, c) > 40);
  check(far(body0, body1) > 40, `the part's body on the board: ${body0} -> ${body1}`);
  await clickAt(112.8, 78.2);
  await sees(() => q().get('part'), 'R1', 'with parts on, a click on a body is the part, not the pad under it');
  await page.keyboard.press('Escape');
  await page.keyboard.press('f'); await settle(page);
  same(await soon(() => colour(146, 100), (c) => far(c, under0) === 0), under0, 'a part on the other side is hidden by the board');
  check(await page.evaluate(() => { // U9 has no model: its outline
    const c = [...document.querySelectorAll('.bd2-pane')[0].querySelectorAll('.bd2-slot')].pop().querySelector('canvas');
    const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0;
    for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 60 && Math.abs(d[i] - 208) + Math.abs(d[i + 1] - 213) + Math.abs(d[i + 2] - 221) < 30) n++;
    return n;
  }) > 20, 'a part without a 3D model: its outline');
  await sees(async () => await page.locator('.legend .no-model').textContent(), 'Part without a 3D model', 'and what the outline means');
  await shot('views-real');
  same(q().get('show'), 'parts,paste', 'both are in the address');
  await pick('Board side', 'bottom');
  same([await box('parts').isChecked(), await box('paste').isDisabled()], [true, true], 'from below: parts stay, no solder paste layer there');
  await pick('Board side', 'top');
  await pick('Compare mode', 'diff');
  const areas = () => soon(() => page.locator('.diff-count').textContent().catch(() => ''), (v) => /on /.test(v));
  same([await box('parts').isDisabled(), await page.locator('.bd2-label').first().textContent(), await areas(), await page.locator('.layer-note').isVisible()],
    [true, 'diff: top', 'top: 1 changed area on F.Cu-In1.Cu', false], 'Diff compares the side, without parts; a blind hole that begins there counts');
  await pick('Board side', 'bottom');
  await sees(async () => await page.locator('.layer-note').textContent(), 'The bottom is identical in base and head: the diff shows no changes. Changed elsewhere: F.Cu-In1.Cu, In2.Cu.', 'nothing on this side: said, and where it is');
  await pick('Board side', 'top');
  await box('paste').uncheck().catch(() => {});
  await open('#/p/planes/layout?view=real&side=top&mode=diff&show=none');
  same(await areas(), 'top: 1 changed area on F.Paste · 1 zone refilled, no visible change', 'solder paste counts, though it is not ticked; a refill is named, not counted');
  // the count is in mm: the same however far one is zoomed in or out, also where the view opens
  await open(`${S}/layout/F.Cu-In1.Cu?mode=diff`);
  const count = () => page.locator('.diff-count').textContent().catch(() => '');
  const wide = await count();
  await page.locator('.diff-count').click(); await settle(page);
  const closer = (await zoomAt())[2];
  same([wide, await count(), closer < 20], ['F.Cu-In1.Cu: 1 changed area', wide, true], 'a hole 0.1 mm smaller counts at the size of the board, and a click goes there');
  await open(`${S}/layout/F.Cu-In1.Cu?mode=diff&z=150,100,0.5`);
  same(await count(), wide, 'and when the view opens zoomed in somewhere else');
  await open('#/p/planes/layout/B.Cu?mode=diff');
  await sees(async () => [await count(), await page.locator('.layer-note').textContent()], ['B.Cu: 1 zone refilled, no visible change', 'Zones of B.Cu were filled again. No visible change.'], 'a layer that was only refilled: no zero beside the listed change');
  await open(`${P}/schematic/root%2Fpower?mode=diff`);
  const sheet = await soon(count, Boolean);
  await open(`${P}/schematic/root%2Fpower?mode=diff&z=100,80,20`);
  same(await soon(count, Boolean), sheet, `a sheet's count does not follow the zoom either: ${sheet}`);
  await open('#/p/planes/layout?view=real&side=top&mode=diff&show=none');
  await pick('Board side', 'bottom');
  await sees(async () => await page.locator('.layer-note').textContent(), 'The bottom is drawn the same in base and head. Changed parts: R10. Changed elsewhere: F.Paste, F.Cu, In1.Cu, In2.Cu.', 'a part with another value is in no drawing: said');
  await open(`${S}/layout?view=real&side=top&mode=diff&show=parts,paste`);
  const label = page.locator('.layer-row[data-layer="F.Cu-In1.Cu"] .layer-name');
  await pick('Board view', 'layers');
  same([await label.evaluate((e) => e.scrollWidth <= e.clientWidth), (await label.getAttribute('title')).split(':')[0]], [true, 'F.Cu-In1.Cu'], 'the layer list names the drill files in full');
  await pick('Board view', 'real');
  await pick('Compare mode', 'side');
  await box('parts').uncheck(); await box('paste').uncheck();

  // a jump finds the view, the side and the layer
  await page.locator('.change').first().click(); await settle(page);
  await sees(async () => [await on('Board view'), await page.locator('.layer-row.focus').getAttribute('data-layer')], ['Layers', 'In2.Cu'], 'a change on an inner layer: that layer');
  // the addresses the other tabs link to
  const go = async (rest) => { await page.evaluate((h) => { location.hash = h; }, `${S}/layout${rest}`); await settle(page); };
  // the layout opens as it was, then turns to what the address names
  const seen = async () => [await on('Board view'), await on('Board side'), await page.locator('.layer-row.focus').evaluateAll((r) => r.map((x) => x.dataset.layer).join())];
  const middle = () => page.locator('.stage-wrap').getAttribute('data-view').then((v) => v.split(',').slice(0, 2).map((n) => Math.round(Math.abs(n))));
  await go('?at=140,92.5&view=bottom');
  await sees(async () => [await seen(), await middle()], [['Real', 'Bottom', ''], [140, 93]], 'a finding on the bottom');
  await go('?at=109,96&view=top');
  await sees(async () => [await seen(), await middle()], [['Real', 'Top', ''], [109, 96]], 'a finding on the top');
  await go('/In2.Cu?at=134,96');
  await sees(async () => [await seen(), await middle()], [['Layers', 'Top', 'In2.Cu'], [134, 96]], 'a finding on an inner layer');
  await go('/In1.Cu?net=/STEPS');
  await sees(async () => [(await seen())[2], q().get('net')], ['In1.Cu', '/STEPS'], 'a net on a layer');
  await page.keyboard.press('Escape');
  await tab('pcba3d'); // from another tab: the part's side is turned up
  await go('?part=R10');
  await sees(async () => [(await seen()).slice(0, 2), await boxes()], [['Layers', 'Bottom'], [1, 1]], 'a part of the BOM');
  await go('?at=140,92.5&view=bottom&ver=base');
  await sees(async () => [(await seen()).slice(0, 2), await panes()], [['Real', 'Bottom'], ['base']], 'a finding that is fixed: in base');
  await version('both');
  await go('/In2.Cu?side=bottom');
  await find('r1');
  same(await on('Board side'), 'Bottom', 'one layer on show: a part does not turn it');
  await page.locator('.layer-row.focus .layer-name').click(); await settle(page);
  await sees(async () => [await page.locator('.layer-row.focus').count(), q().get('part')], [0, 'R1'], 'the layer again: the ticked ones');

  // Diff in Real: all that differs on the side
  await open(`${P}/layout?view=real&side=top&mode=diff`);
  await holds(async () => /top: [1-9]\d* changed areas/.test(await page.locator('.legend').textContent()), `demo_board from the top: ${await page.locator('.legend').textContent()}`);
  await shot('views-diff');
});

/** Pixels of the 3D view near each of these colours. */
const in3d = (...colours) => page.evaluate((list) => {
  const src = document.querySelector('.kp3d-canvas');
  const c = document.createElement('canvas'); c.width = src.width; c.height = src.height;
  const g = c.getContext('2d'); g.drawImage(src, 0, 0);
  const d = g.getImageData(0, 0, c.width, c.height).data;
  return list.map(([r, gr, b]) => { let n = 0; for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - r) + Math.abs(d[i + 1] - gr) + Math.abs(d[i + 2] - b) < 24) n++; return n; });
}, colours);

const LAYER = { 'F.Cu': [255, 65, 65], 'In1.Cu': [164, 255, 164], 'In2.Cu': [255, 154, 53], 'B.Cu': [99, 166, 255] };

await part('xray', async () => {
  if (!await page.evaluate(() => !!document.createElement('canvas').getContext('webgl2'))) { console.log(`select (${a.browser}): no WebGL2 here, X-ray not tried`); return; }
  const seen = async () => (await in3d(...Object.values(LAYER))).map((n) => n > 20);
  const legend = () => page.locator('.kp3d-legend.xray').evaluate((e) => (getComputedStyle(e).display === 'none' ? null : [...e.querySelectorAll('[data-layer]')].map((x) => x.textContent)));
  const button = page.locator('.selection-bar [data-xray]');
  const picture = () => page.evaluate(() => document.querySelector('.kp3d-canvas').toDataURL());
  const all = () => soon(seen, (v) => v.every(Boolean));
  await open('#/p/stacked/pcba3d?ver=head');
  same(await button.count(), 0, 'no net selected: nothing to look at');
  await find('/steps');
  await page.waitForTimeout(500);
  await holds(async () => /Also on inner layers In1\.Cu, In2\.Cu\./.test(await bar()), `the net goes on inside the board: ${await bar()}`);
  same([await legend(), (await seen()).slice(1, 3)], [null, [false, false]], 'the board as it is');
  await page.waitForSelector('.kp3d[data-painting="0"]');
  const solid = await still(picture);
  await button.click();
  await page.waitForFunction(() => document.querySelector('.kp3d-legend.xray').dataset.net === '/STEPS');
  await page.waitForTimeout(500);
  same([await legend(), await all()], [['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'], [true, true, true, true]], 'X-ray: the net on its four layers, each in its colour');
  await sees(async () => [await button.getAttribute('aria-pressed'), q().get('xray'), /Also on/.test(await bar())], ['true', '1', false], 'the switch and the address');
  await holds(async () => !/evenly spaced/.test(await page.locator('.kp3d-legend.xray').textContent()), 'heights from the stackup');
  await shot('xray');
  // a click on the net's own copper, inside the board, keeps it
  const at = await page.evaluate(([r, g, b]) => {
    const src = document.querySelector('.kp3d-canvas'); const c = document.createElement('canvas'); c.width = src.width; c.height = src.height;
    const x = c.getContext('2d'); x.drawImage(src, 0, 0); const d = x.getImageData(0, 0, c.width, c.height).data; const hits = [];
    for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - r) + Math.abs(d[i + 1] - g) + Math.abs(d[i + 2] - b) < 24) hits.push(i / 4);
    const m = hits[Math.floor(hits.length / 2)]; const box = src.getBoundingClientRect();
    return [box.left + ((m % c.width) + 0.5) * box.width / c.width, box.top + (Math.floor(m / c.width) + 0.5) * box.height / c.height];
  }, LAYER['In1.Cu']);
  await page.mouse.move(...at);
  const IN1 = 'Track · net /STEPS · In1.Cu · 0.25 mm';
  same(await soon(() => page.locator('.kp3d-tip').evaluate((e) => (e.hidden ? null : e.textContent)), (v) => v === IN1), IN1, 'the pointer over inner copper names its layer');
  await page.mouse.click(...at); await page.waitForTimeout(400);
  same(q().get('net'), '/STEPS', 'a click on it keeps the net');
  await page.mouse.move(2, 2);
  await page.keyboard.press('x');
  const back = await soon(picture, (v) => v === solid) === solid;
  same([await legend(), q().get('xray'), back], [null, null, true], 'off (key x): the board as it was, to the pixel');

  await page.keyboard.press('x');
  await find('/through');
  await page.waitForFunction(() => document.querySelector('.kp3d-legend.xray').dataset.net === '/THROUGH');
  same(await legend(), ['F.Cu', 'In1.Cu vias only', 'In2.Cu', 'B.Cu vias only'], 'the next net too; where it only passes through is said');
  await version('both');
  await page.waitForTimeout(400);
  await holds(async () => /Layers evenly spaced: the board file does not say how thick they are\./.test(await page.locator('.kp3d-legend.xray').textContent()), 'base has no stackup: said');
  await sees(async () => await page.locator('.kp3d-legend.xray').count(), 1, 'one legend for both');
  await page.locator('.selection-bar button', { hasText: 'Clear' }).click();
  await page.waitForTimeout(400);
  same([await legend(), await button.count(), q().get('xray')], [null, 0, null], 'cleared: the board is back');
  await page.goto('about:blank');
  await page.goto(`${base}#/p/stacked/pcba3d?ver=head&net=/STEPS&xray=1`); await settle(page);
  await page.waitForFunction(() => document.querySelector('.kp3d-legend.xray')?.dataset.net === '/STEPS');
  same(await all(), [true, true, true, true], 'a link opens on it');
});

await part('planes', async () => {
  if (!await page.evaluate(() => !!document.createElement('canvas').getContext('webgl2'))) { console.log(`select (${a.browser}): no WebGL2 here, planes not tried`); return; }
  const S = '#/p/planes';
  // the nets' tracks as make_mock.py draws them; a point every half millimetre, clear of vias and pads
  const TRACKS = {
    '/RUN': [['F.Cu', [106.5, 90], [111.2, 90]], ['In2.Cu', [112.8, 90], [128, 90]], ['In2.Cu', [128, 90], [139.2, 78.8]], ['B.Cu', [140.4, 79], [148.7, 98.9]]],
    GND: [['In2.Cu', [120.8, 104], [140, 104]], ['B.Cu', [108, 100], [129.2, 100]]],
  };
  const Z = { 'F.Cu': 1.58, 'In1.Cu': 1.35, 'In2.Cu': 0.25, 'B.Cu': 0.02 };
  const points = (net) => TRACKS[net].flatMap(([layer, [x1, y1], [x2, y2]]) => { const n = Math.round(2 * Math.hypot(x2 - x1, y2 - y1)); return Array.from({ length: n }, (_, k) => ({ layer, x: x1 + ((k + 0.5) / n) * (x2 - x1), y: y1 + ((k + 0.5) / n) * (y2 - y1) })); });
  /** Where points of the board are in the window. */
  const on2d = (list) => page.evaluate((l) => {
    const p = document.querySelector('.bd2-pane').getBoundingClientRect(); const [cx, cy, s] = document.querySelector('.stage-wrap').dataset.view.split(',').map(Number);
    const flip = document.querySelector('.seg[aria-label="Board side"] [aria-selected="true"]').dataset.mode === 'bottom' ? -1 : 1;
    return l.map(({ x, y }) => [p.left + p.width / 2 + flip * (x - cx) * s, p.top + p.height / 2 - (-y - cy) * s]);
  }, list);
  const on3d = (list, z = Z) => page.evaluate((l) => {
    const v = document.querySelector('.pcba3d-host').viewer3d.view; const r = v.canvas.getBoundingClientRect(); const c = v.camera;
    c.aspect = r.width / r.height; c.updateProjectionMatrix(); c.updateMatrixWorld();
    return l.map(({ x, y, z }) => { const q = new c.position.constructor(x, -y, z).project(c); return [r.left + ((q.x + 1) / 2) * r.width, r.top + ((1 - q.y) / 2) * r.height]; });
  }, list.map((p) => ({ ...p, z: typeof z === 'number' ? z : z[p.layer] })));
  const onTop = (list) => on3d(list, 1.62); const onBottom = (list) => on3d(list, -0.02); // the dashes lie on the board
  /** Of each layer's points the share that has the colour it should, as one sees the page: {layer: 0..1}. */
  const seen = async (list, at, want) => {
    const where = await at(list);
    const png = (await page.screenshot()).toString('base64');
    const px = await page.evaluate(async ([src, l]) => {
      const im = new Image(); im.src = `data:image/png;base64,${src}`; await im.decode();
      const c = document.createElement('canvas'); c.width = im.width; c.height = im.height;
      const g = c.getContext('2d'); g.drawImage(im, 0, 0);
      return l.map(([x, y]) => [...g.getImageData(Math.floor(x) - 1, Math.floor(y) - 1, 3, 3).data]); // a track is a few pixels wide: one of the nine is in its middle
    }, [png, where]);
    const n = {};
    list.forEach(({ layer }, i) => { const s = (n[layer] ||= [0, 0]); s[1]++; const c = want(layer); if ([0, 1, 2, 3, 4, 5, 6, 7, 8].some((j) => Math.abs(px[i][4 * j] - c[0]) + Math.abs(px[i][4 * j + 1] - c[1]) + Math.abs(px[i][4 * j + 2] - c[2]) < 90)) s[0]++; });
    return Object.fromEntries(Object.entries(n).map(([k, [g, all]]) => [k, +(g / all).toFixed(2)]));
  };
  const whole = (s) => Object.values(s).every((v) => v >= 0.95);
  const dashed = (s, full) => { const rest = Object.entries(s).filter(([l]) => l !== full).map(([, v]) => v); return s[full] >= 0.95 && rest.every((v) => v > 0.4) && rest.reduce((n, v) => n + v, 0) / rest.length < 0.92; };
  const visible = async (net, at, want, ok, msg) => { await page.mouse.move(2, 2); const s = await soon(() => seen(points(net), at, want), ok); check(ok(s), `${msg}: ${JSON.stringify(s)}`); };
  const own = (l) => LAYER[l]; const real = (near) => (l) => (l === near ? AMBER : BLUE);
  /** Clicks a point, once the picture stands still (the selection bar moves it), and returns the net selected then: `want`, or
   * what it is after 10 s. The first click on a page just opened may take a second or two. */
  const click = async (p, at, want) => {
    const [to] = await still(() => at([p]));
    await page.mouse.click(...to); await page.waitForTimeout(500);
    return soon(() => q().get('net'), (v) => v === want);
  };
  const UNDER = { layer: 'In2.Cu', x: 122, y: 90 }; const NEXT = { layer: 'In2.Cu', x: 122, y: 91 }; // two GND planes above, one of +3V3 below

  for (const side of ['top', 'bottom']) {
    await open(`${S}/layout?view=layers&look=xray&side=${side}&ver=head&boxes=0`);
    same([await click(UNDER, on2d, '/RUN'), await click(NEXT, on2d, '/NEXT'), await click(UNDER, on2d, '/RUN')], ['/RUN', '/NEXT', '/RUN'], `X-ray from the ${side}: a click takes the trace, not the plane over it`);
    await visible('/RUN', on2d, own, whole, `X-ray from the ${side}: /RUN along its whole length`);
    await find('gnd'); await page.keyboard.press('f');
    await visible('GND', on2d, own, whole, `X-ray from the ${side}: GND's own tracks in its planes`);
    await pick('Layer look', 'opaque');
    await page.keyboard.press('Escape'); await page.keyboard.press('f'); await settle(page);
    const plane = side === 'top' ? 'GND' : '+3V3';
    same([await click(UNDER, on2d, plane), await click(UNDER, on2d, '/RUN')], [plane, '/RUN'], `Opaque from the ${side}: first the plane one sees, then the trace under it`);
    await page.keyboard.press('f'); await settle(page);
    const front = side === 'top' ? 'F.Cu' : 'B.Cu';
    await visible('/RUN', on2d, own, (s) => dashed(s, front), `Opaque from the ${side}: dashed behind the layer in front`);
    await pick('Board view', 'real');
    await visible('/RUN', on2d, real(front), (s) => dashed(s, front), `Real from the ${side}: dashed where it goes on under the board`);
  }
  await open(`${S}/layout?view=real&side=top&ver=head&boxes=0`);
  const order = ['GND', '/RUN', '+3V3', 'GND'];
  const down = []; for (const want of order) down.push(await click(UNDER, on2d, want));
  same(down, order, 'Real: the same spot again goes on to what lies below');
  await page.mouse.move(2, 2); await page.mouse.move(...(await on2d([UNDER]))[0]);
  same(await soon(() => page.locator('.hover-tip').textContent(), (v) => /again/.test(v)), 'Zone · net GND · F.Cu · click again for net /RUN', 'the pointer says what comes next');
  await shot('planes-2d');
  // base and head over each other: a track that is gone lies under head's plane, on the same layer
  for (const m of ['onion', 'diff']) {
    await open(`${S}/layout?view=real&side=top&mode=${m}&boxes=0`);
    same(await click({ x: 125, y: 95 }, on2d, '/GONE'), '/GONE', `${m}: a track only base has can be picked`);
  }

  const look = async (dir, up) => { await page.evaluate(([d, u]) => { const v = document.querySelector('.pcba3d-host').viewer3d.view; v.viewer.fit({ dir: d, up: u }, v.sceneBox(), 1.05); }, [dir, up]); await page.waitForTimeout(400); };
  await open(`${S}/pcba3d?ver=head&boxes=0`);
  await look([0, 0, 1], [0, 1, 0]);
  same([await click(UNDER, on3d, 'GND'), await click(UNDER, on3d, '/RUN')], ['GND', '/RUN'], '3D: the plane one sees first, then the trace below it');
  await visible('/RUN', onTop, real('F.Cu'), (s) => dashed(s, 'F.Cu'), '3D from the top: dashed where it goes on inside');
  await look([0, 0, -1], [0, 1, 0]);
  await visible('/RUN', onBottom, real('B.Cu'), (s) => dashed(s, 'B.Cu'), '3D from below: the same');
  await page.keyboard.press('x');
  await page.waitForFunction(() => document.querySelector('.kp3d-legend.xray').dataset.net === '/RUN');
  for (const [name, dir, up] of [['the top', [0, 0, 1], [0, 1, 0]], ['below', [0, 0, -1], [0, 1, 0]], ['aslant', [0.4, -1, 0.5], [0, 0, 1]], ['aslant below', [-0.5, -1, -0.45], [0, 0, 1]]]) {
    await look(dir, up);
    same([await click(NEXT, on3d, '/NEXT'), await click(UNDER, on3d, '/RUN')], ['/NEXT', '/RUN'], `3D X-ray from ${name}: a click takes the trace behind the planes`);
    await page.waitForFunction(() => document.querySelector('.kp3d-legend.xray').dataset.net === '/RUN');
    await visible('/RUN', on3d, own, whole, `3D X-ray from ${name}: /RUN along its whole length`);
  }
  await shot('planes-3d');
  // one version over the other: the legend names what is drawn
  await version('both'); await find('/next');
  await page.waitForFunction(() => document.querySelector('.kp3d-legend.xray').dataset.net === '/NEXT');
  await page.locator('.kp3d-modes button[data-mode="overlay"]').click();
  same(await soon(() => page.locator('.kp3d-legend.xray').evaluate((e) => [[...e.querySelectorAll('[data-layer]')].map((x) => x.textContent), e.querySelector('em')?.textContent]), (v) => /head/.test(v[1] || '')),
    [['In2.Cu'], 'Copper of head. In base: In1.Cu.'], 'Overlay: the legend is that of the copper one sees, and says where base has it');
  const legends = () => page.locator('.kp3d-legend').evaluateAll((l) => l.filter((e) => getComputedStyle(e).display !== 'none').map((e) => e.className.split(' ')[1]).join());
  same(await legends(), 'xray', 'one legend at a time');
  await page.keyboard.press('x');
  same(await soon(legends, (v) => v === 'net'), 'net', 'without X-ray too');
  await page.keyboard.press('x'); await page.waitForFunction(() => document.querySelector('.kp3d-legend.xray').dataset.net === '/NEXT');
  await page.locator('.kp3d-modes button[data-mode="side"]').click(); await version('head');
  await find('gnd');
  await page.waitForFunction(() => document.querySelector('.kp3d-legend.xray').dataset.net === 'GND');
  for (const [name, dir, up] of [['the top', [0, 0, 1], [0, 1, 0]], ['aslant below', [-0.5, -1, -0.45], [0, 0, 1]]]) {
    await look(dir, up);
    await visible('GND', on3d, own, whole, `3D X-ray from ${name}: GND's own tracks in its planes`);
  }
});

await part('3d', async () => {
  /** Colours of the board on show, seen from above: shares of green (mask), laminate and amber pixels. */
  const look = async () => {
    const png = (await page.locator('.kp3d-stage canvas').screenshot({ timeout: 60000 })).toString('base64');
    return page.evaluate(async (b64) => {
      const bmp = await createImageBitmap(new Blob([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], { type: 'image/png' }));
      const c = document.createElement('canvas'); c.width = bmp.width; c.height = bmp.height;
      const g = c.getContext('2d'); g.drawImage(bmp, 0, 0);
      const d = g.getImageData(0, 0, c.width, c.height).data;
      const n = { green: 0, laminate: 0, amber: 0 }; const all = d.length / 4;
      for (let i = 0; i < d.length; i += 4) {
        const [r, gr, b] = [d[i], d[i + 1], d[i + 2]];
        if (gr > r + 15 && gr > b + 10 && gr < 170) n.green++;
        else if (r > 170 && gr > 140 && b < gr - 20 && b > 70) n.laminate++;
        else if (r > 170 && gr > 110 && b < 70) n.amber++;
      }
      return Object.fromEntries(Object.entries(n).map(([k, v]) => [k, +(v / all).toFixed(3)]));
    }, png);
  };
  const mode = async (m) => { await page.locator(`.kp3d-modes button[data-mode="${m}"]`).click(); await ready(); };
  const top = () => page.locator('.kp3d-toolbar button', { hasText: /^Top$/ }).click();
  await page.goto(`${base}#/`);
  if (!await page.evaluate(() => !!document.createElement('canvas').getContext('webgl2'))) { console.log(`select (${a.browser}): no WebGL2 here, 3D not tried`); return; }
  await open(`${P}/pcba3d`);
  await ready();
  await top();
  const rows = await page.locator('.kp3d-toolbar').evaluate((t) => new Set([...t.children].map((c) => Math.round((c.getBoundingClientRect().top + c.getBoundingClientRect().bottom) / 20))).size);
  check(rows <= 2, `the 3D toolbar has ${rows} rows at 1440 px`);
  for (const m of ['side', 'overlay', 'highlight']) {
    await mode(m); await top(); await page.waitForTimeout(500);
    const l = await look();
    check(l.green > 0.15 && l.laminate < 0.05, `${m}: the board has its soldermask ${JSON.stringify(l)}`);
    await shot(`3d-${m}`);
  }
  await page.locator('input[data-toggle="mask"]').uncheck();
  await ready();
  let l = await look();
  check(l.laminate > 0.15 && l.green < 0.05 && q().get('mask') === '0', `Soldermask off: laminate and bare copper ${JSON.stringify(l)}, mask=${q().get('mask')}`);
  await shot('3d-no-mask');
  await version('base');
  await ready();
  same([await page.locator('.kp3d').getAttribute('data-version'), await page.locator('.kp3d-modes').isVisible(), await page.locator('.kp3d-label.base').isVisible(), await page.locator('.kp3d-label.head').isVisible()], ['base', false, true, false], '3D: base alone');
  await page.locator('input[data-toggle="mask"]').check();
  await ready();
  l = await look();
  check(l.green > 0.15 && q().get('mask') === null, `Soldermask on again ${JSON.stringify(l)}`);
  await version('both');
  await mode('side');

  await find('r10'); // bottom
  await ready();
  same(q().get('part'), 'R10', '3D: part found, also an unchanged one');
  const cube = () => page.evaluate(() => { const c = document.querySelector('.kp3d-stage canvas'); return !!c; });
  check(await cube(), '3D: canvas there');
  l = await look();
  check(l.amber > 0.01, `3D: the part on the bottom is in view and coloured ${JSON.stringify(l)}`);
  await shot('3d-part-bottom');
  await find('/vbus');
  await ready();
  l = await look();
  check(l.amber > 0.002, `3D: the net is drawn on the board ${JSON.stringify(l)}`);
  await shot('3d-net');
  await page.keyboard.press('Escape');
  await ready();
  await sees(async () => [q().get('net'), await bar()], [null, null], '3D: Escape clears');
  await mode('overlay');
  await top();
  await page.waitForTimeout(500);
  // the board's middle: nothing there but tracks, so a click is on the board
  const c = await page.locator('.kp3d-stage canvas').boundingBox();
  await page.mouse.click(c.x + c.width / 2, c.y + c.height * 0.72);
  await page.waitForTimeout(500);
  check(q().get('part') === null, '3D: a click on the board picks no part behind it');
  await tab('layout');
  await find('u1');
  await page.locator('[data-show="pcba3d"]').click();
  await ready();
  await sees(async () => [q().get('part'), /U1/.test(await bar())], ['U1', true], 'from the layout on to 3D with the part');
});

await browser.close();
server?.close();
if (problems.length) { console.error(`select (${a.browser}): ${problems.length} problem(s):\n  ${[...new Set(problems)].join('\n  ')}`); process.exit(1); }
console.log(`select (${a.browser}, ${a.mode}): OK, ${checks} checks`);
