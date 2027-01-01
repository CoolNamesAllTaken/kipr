// One version at a time, the soldermask, and finding parts and nets, in every view.
//
//   node select.mjs --site OUT [--mode http|single] [--browser chromium|firefox|webkit [--executable FILE]] [--shots DIR]
//                   [--only version,find,findings,changes,names,3d]            (OUT: make_mock.py --site)
// version: Compare / Base / Head beside the tabs shows one pane without the compare modes, stays from tab to
//   tab and is in the URL (ver=); a project with one version shows that one; the tables list that version.
// find: "Find part or net" by reference, value and net name, with the keyboard; a part is outlined and named, the
//   other side of the board turned up, "only in head" said; a net is drawn and the rest dimmed, in every compare
//   mode; a click on copper, a part, a wire, a symbol; on to the right sheet, through a net's places, and back.
// findings: new, existing and fixed apart; each opens its sheet, or its side of the board, at its spot; a check
//   without a base result says neither new nor old. changes: a change's words, its fields and lines; the BOM's columns.
// names: base and head of one drawing with other names: a renumbered part and a renamed net are each version's own in
//   the search, the outline, the line and the copper, in 2D and 3D; a reference used twice; a net no pad is on.
// 3d: Overlay and Changes keep the board's soldermask; Soldermask off shows bare copper (mask=0 in the URL); a
//   part (also one without a 3D model) is framed on its side of the board, a net is drawn on it, a click finds it.
import fs from 'node:fs';
import path from 'node:path';
import * as playwright from 'playwright';
import { serve, launch, settle, args, singleFile, alone } from './harness.mjs';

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
page.on('pageerror', (e) => problems.push(`pageerror: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error') problems.push(`console: ${m.text()}`); });

const P = '#/p/demo_board';
const q = () => new URLSearchParams(page.url().split('?')[1] || '');
/** [x, y, width] of the zoom in the address, once it is there: it is written when the view has settled. */
const spot = async () => {
  for (const end = Date.now() + 10000; Date.now() < end && !q().get('z'); await page.waitForTimeout(100));
  return (q().get('z') || '').split(',').map(Number);
};
const open = async (hash) => { await page.goto('about:blank'); await page.goto(base + hash); await settle(page); };
const tab = async (t) => { await page.locator(`.tabs .tab[data-tab="${t}"]`).click(); await settle(page); };
const version = async (v) => { await page.locator(`.version-bar [data-version="${v}"]`).click(); await settle(page); };
const pressed = () => page.locator('.version-bar [aria-pressed="true"]').textContent();
const panes = () => page.locator('.bd2-pane').evaluateAll((ps) => ps.map((p) => p.dataset.side));
const bar = async () => (await page.locator('.selection-bar').isVisible() ? (await page.locator('.selection-bar').innerText()).replace(/\s+/g, ' ') : null);
const find = async (text) => { await page.keyboard.press('/'); await page.keyboard.type(text); await page.keyboard.press('Enter'); await settle(page); };
const shot = async (name) => { if (a.shots) await page.screenshot({ path: path.join(a.shots, `${a.browser}-${name}.png`) }); };
/** Click the board or sheet at a point (KiCad / sheet mm) in pane `i`. */
async function clickAt(x, y, i = 0) {
  // over the pane first: the coordinates then show in the toolbar, which may wrap and move the stage
  await page.locator('.bd2-pane').nth(i).hover();
  await page.waitForTimeout(350);
  const pt = await page.evaluate(([mx, my, n]) => {
    const p = document.querySelectorAll('.bd2-pane')[n].getBoundingClientRect();
    const [cx, cy, s] = document.querySelector('.stage-wrap').dataset.view.split(',').map(Number);
    const flip = document.querySelector('.seg[aria-label="Board view"] [aria-selected="true"]')?.dataset.mode === 'bottom' ? -1 : 1;
    return [p.left + p.width / 2 + flip * (mx - cx) * s, p.top + p.height / 2 - (-my - cy) * s];
  }, [x, y, i]);
  await page.mouse.click(...pt);
  await page.waitForTimeout(400);
}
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
  try { await fn(); } catch (e) { problems.push(`${name}: stopped: ${e.message.split('\n')[0]}`); await shot(`${name}-stopped`).catch(() => {}); }
}

await part('version', async () => {
  await open(`${P}/schematic?mode=side`);
  same(await panes(), ['base', 'head'], 'compare: two panes');
  await version('base');
  same([await pressed(), await panes(), q().get('ver'), await page.locator('.seg[aria-label="Compare mode"]').isVisible()], ['Base', ['base'], 'base', false], 'schematic: base alone');
  await shot('version-schematic-base');
  await page.locator('.side-item', { hasText: 'Sensors' }).click();
  await settle(page);
  check(/only in head/.test(await page.locator('.sheet-note').textContent()), 'schematic: a sheet the base does not have says so');
  await tab('layout');
  same([await panes(), q().get('ver'), await page.locator('.seg[aria-label="Compare mode"]').isVisible()], [['base'], 'base', false], 'layout: the choice came along');
  // U1 moved by 3 mm: its change box is where it is in this version
  const marks = () => page.locator('.bd2-pane .mark').count();
  const inBase = await marks();
  await page.keyboard.press('c');
  await settle(page);
  same([await pressed(), await panes(), q().get('ver')], ['Head', ['head'], 'head'], 'key c: head alone');
  check(await marks() > inBase, 'the base shows no box for what was added');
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
  same([await boxes(), q().get('part')], [[0, 1], 'C2'], 'C2: outlined in head only, in the URL');
  check(/Part C2 only in head/.test(await bar()), `C2: said to be only in head: ${await bar()}`);
  same(await page.locator('.focus-name').allTextContents(), ['C2'], 'its name on the board');
  await shot('part');
  await version('base');
  check(/C2 is only in head\./.test(await bar()), 'C2 in base: why nothing is shown');
  await version('both');
  await find('r10');
  same([await page.locator('.seg[aria-label="Board view"] [aria-selected="true"]').textContent(), await boxes()], ['Bottom', [1, 1]], 'R10 is on the bottom: the board is turned');
  await find('/led');
  same(q().get('net'), '/LED', 'a net on the bottom');
  await page.keyboard.press('Escape');
  await page.waitForTimeout(200);
  same([await boxes(), q().get('part'), await bar()], [[0, 0], null, null], 'Escape clears the selection');

  await page.locator('.seg[aria-label="Board view"] [data-mode="top"]').click();
  await page.keyboard.press('f');
  await settle(page);
  await clickAt(110, 88); // the track from J1 to U1
  same([q().get('net'), await dims()], ['/VBUS', ['d-', 'd-']], 'a click on a track selects its net and dims the rest');
  check(await draws(AMBER) && await draws(AMBER, 1), 'the net is drawn on both sides');
  await shot('net');
  await clickAt(130, 80); // between R1's pads
  same(q().get('part'), 'R1', 'a click between the pads selects the part');
  await clickAt(115, 100);
  same([q().get('part'), q().get('net')], [null, null], 'a click on bare board clears');
  await find('gnd'); // on the bottom only, but for J1's pins
  await page.locator('.seg[aria-label="Board view"] [data-mode="top"]').click();
  await settle(page);
  check(await draws(BLUE, 1), 'copper on the other side, in the other colour');
  for (const [m, want] of [['diff', ['d-']], ['onion', ['d-d-']], ['swipe', ['d-d-']]]) {
    await page.locator(`.seg[aria-label="Compare mode"] [data-mode="${m}"]`).click();
    await settle(page);
    same(await dims(), want, `the net stands out in ${m}`);
  }
  await page.locator('.layer-name', { hasText: /^F\.Cu$/ }).click();
  await settle(page);
  check(/GND has no copper on Edge|GND \d+ pins/.test(await bar()), 'one layer: the net stays selected');
  await page.locator('.seg[aria-label="Board view"] [data-mode="top"]').click();
  await page.locator('.seg[aria-label="Compare mode"] [data-mode="side"]').click();
  await settle(page);

  await find('/vbus');
  await page.locator('[data-show="schematic"]').click();
  await settle(page);
  const place = async () => [decodeURIComponent(page.url().split('/schematic/')[1].split('?')[0]), /Place \d+ of \d+/.exec(await bar())?.[0]];
  same(await place(), ['root/power', 'Place 1 of 2'], 'on to the sheet the net is on');
  check(await page.locator('.net-wire').count() === 2 && await page.locator('.net-place').count() === 2, 'its wires are marked');
  await shot('net-sheet');
  await page.locator('[aria-label="Next place"]').click();
  await settle(page);
  same(await place(), ['root/connectors', 'Place 2 of 2'], 'the next place is on another sheet');
  same(await page.locator('.side-item .count.here').allTextContents(), ['1 place', '1 place'], 'the sheet list says where');
  await clickAt(54, 52); // J1's symbol
  same(q().get('part'), 'J1', 'a click on a symbol selects the part');
  await clickAt(75, 52);
  same(q().get('net'), '/VBUS', 'a click on a wire selects the net');
  await page.locator('[data-show="layout"]').click();
  await settle(page);
  same([/\/layout/.test(page.url()), q().get('net'), await dims()], [true, '/VBUS', ['d-', 'd-']], 'and back to the board');
  await page.reload();
  await settle(page);
  same([q().get('net'), await dims()], ['/VBUS', ['d-', 'd-']], 'a copied link keeps the net');
  await tab('netlist');
  await page.locator('.pick', { hasText: '/SDA' }).first().click();
  check(/Net \/SDA/.test(await bar()), 'a net picked in the netlist');
  await tab('bom');
  await page.locator('.pick', { hasText: /^R2$/ }).first().click();
  await settle(page);
  check(/Part R2/.test(await bar()) && /\/layout/.test(page.url()) && q().get('part') === 'R2' && (await spot())[2] > 0, `a part picked in the BOM is shown on the board: ${page.url()}`);
  await page.goBack();
  await settle(page);
  check(/\/bom/.test(page.url()), 'and back to the BOM');
  await page.locator('.item-link', { hasText: 'sensor_breakout' }).click();
  await settle(page);
  same(await bar(), null, 'another project: nothing selected');
});

await part('findings', async () => {
  await open(`${P}/checks`);
  const text = async (sel) => (await page.locator(sel).first().innerText()).replace(/\s+/g, ' ');
  const side = () => page.locator('.seg[aria-label="Board view"] [aria-selected="true"]').textContent();
  check(/^7 new or worse findings 1 ERC, 2 DRC, 2 Grid, 2 Impedance/.test(await text('.findings-new')), `new ones first: ${(await text('.findings-new')).slice(0, 80)}`);
  same(await page.locator('.tabs .tab[data-tab="checks"] .tab-count').textContent(), '7', 'the tab counts the new ones');
  same([await text('.findings-existing summary'), await page.locator('.findings-existing').getAttribute('open')], ['3 existing findings 1 ERC, 2 DRC', null], 'existing ones are folded');
  check(/Worse, in base: warning, actual 0.18 mm/.test(await text('.findings-new tr:has-text("Clearance")')), 'a worse one is among them, with what base said');
  check(/sheet Sensors or Connectors \(same file\)/.test(await text('.findings-new tr:has-text("Pin not connected")')), 'a file used by two sheets: both named');
  await shot('findings');
  await page.locator('.findings-new tr', { hasText: 'Pin not connected' }).locator('a').click();
  await settle(page);
  check(/schematic\/root%2Fsensors/.test(page.url()) && await page.locator('svg.bd2-overlay .hl').count(), `ERC: the sheet it is on, zoomed: ${page.url()}`);
  const z = await spot();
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
  same([await side(), q().get('view')], ['Bottom', 'bottom'], 'DRC on the bottom opens the bottom');
  const at = await spot();
  check(Math.hypot(at[0] - 106, at[1] - 95) < 3, `DRC: the spot: ${at}`);
  await tab('checks');
  await page.locator('.findings-new tr', { hasText: 'Silkscreen overlap' }).locator('a').click();
  await settle(page);
  same(await side(), 'Top', "one without the backend's side: KiCad's F.Silkscreen says it");
  await find('r1');
  await tab('checks');
  await page.locator('.findings-new tr', { hasText: 'Clearance' }).locator('a').click();
  await settle(page);
  const near = await spot();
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
  const row = page.locator('ol.change-list > li').first();
  const line = async (l) => (await l.innerText()).replace(/\s+/g, ' ').trim();
  same(await line(row.locator('.change')), 'R2 10k DNP → 4.7k footprint R_0402 → R_0603 RC0603FR-074K7L · C99782', 'a part: before and after, the rest below');
  same([await row.locator('del').first().textContent(), await row.locator('ins').first().textContent(), await row.locator('.say-fields').isVisible()], ['10k DNP', '4.7k', false], 'old and new marked, fields hidden');
  await row.locator('summary').click();
  same(await row.locator('.say-fields tr').count(), 2, 'Show fields');
  await row.locator('.change').click();
  await page.waitForTimeout(300);
  check(await row.locator('.say-fields').isVisible(), 'the fields stay open when the change is selected');
  await shot('changes');
  await open(`${P}/schematic/root%2Fpower`);
  const note = page.locator('ol.change-list > li', { hasText: 'Revision history' });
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
  check(/Part R1 R2 in head 10k/.test(await bar()), `R1 in base: its own value, and its name in head: ${await bar()}`);
  await version('head');
  same(await at(), [[[130, 84]]], 'R1 in head: the part head calls R1');
  check(/Part R1 R2 in base 22k/.test(await bar()), `R1 in head: ${await bar()}`);
  await version('both');
  same(await at(), [[[130, 80]], [[130, 84]]], 'R1 compared: each version its own');
  await version('base');
  await find('c1');
  same(await at(), [[[130, 88]]], 'C1 is found in base, where it has that name');
  await clickAt(130, 88);
  same(q().get('part'), 'C1', 'a click in base selects it by the name it has there');
  await version('head');
  check(/C1 is called C7 in head\./.test(await bar()), `C1 in head: what it is called: ${await bar()}`);
  await shot('names-renumbered');

  await version('both');
  await find('/data');
  await page.locator('.seg[aria-label="Board view"] [data-mode="top"]').click();
  await settle(page);
  same([await draws(AMBER, 1), await drawn(AMBER)], [true, 0], 'a renamed net: its new name in head only');
  await find('/sda');
  same([await draws(AMBER), await drawn(AMBER, 1)], [true, 0], 'a renamed net: its old name in base only, though the layer is unchanged');
  await version('base');
  check(await draws(AMBER) && !/no copper/.test(await bar()), `/SDA in base: ${await bar()}`);

  await version('both');
  await find('d1');
  same(await at(), [[[112, 76], [145, 78]], [[112, 76], [145, 78]]], 'D1 on two footprints: both outlined');
  check(/Part D1 LED .* 2 on the board/.test(await bar()), `D1: said to be there twice: ${await bar()}`);
  await find('d1·1');
  same(await at(), [[[145, 78]], [[145, 78]]], 'D1·1: that one alone');
  await page.keyboard.press('Escape');
  await clickAt(145, 78); // zoomed in there: between its pads
  same(q().get('part'), 'D1·1', 'a click selects the one that is there');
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
  await page.locator('.kp3d-board-source button', { hasText: 'GLB' }).click();
  same([await mask.isEnabled(), await page.locator('button[data-toggle="paste"]').isEnabled()], [false, false], '3D: not on the GLB\'s board, which has none (nor paste)');
  await page.locator('.kp3d-board-source button', { hasText: 'Fab' }).click();
  same(await mask.isEnabled(), true, '3D: and again on the board from the gerbers');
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
  same([q().get('net'), await bar()], [null, null], '3D: Escape clears');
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
  same([q().get('part'), /U1/.test(await bar())], ['U1', true], 'from the layout on to 3D with the part');
});

await browser.close();
server?.close();
if (problems.length) { console.error(`select (${a.browser}): ${problems.length} problem(s):\n  ${[...new Set(problems)].join('\n  ')}`); process.exit(1); }
console.log(`select (${a.browser}, ${a.mode}): OK, ${checks} checks`);
