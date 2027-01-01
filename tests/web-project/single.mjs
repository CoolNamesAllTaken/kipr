// The single-file review against the served viewer: the same controls in every view, and each one works.
//
//   node single.mjs --site OUT [--page FILE] [--shots DIR] [--only schematic,layout,3d,tables,shell]
//
// OUT is any `kipr project` directory with the viewer in it (site) and OUT/project-viewer.html (kipr project single;
// or --page). The file is opened from disk, alone in a folder, with no network. For every view of every project:
//   - its controls (buttons, links, inputs, selects, options) are those of the same view over http;
//   - it is used: base / head alone, finding a part and a net, compare modes, sliders, board views, layers, pan / zoom, measure, boxes, smart diff, changes,
//     filters, sorting, the 3D view's modes, cameras, boards, toggles, explode, chips, hover, pick, and the keys.
// Exits 1 on any difference, page or console error, or request. Prints what was used.
import fs from 'node:fs';
import path from 'node:path';
import { serve, launch, settle, args, singleFile, alone, allLayers, more3d, PATIENCE } from './harness.mjs';

const a = args(process.argv.slice(2), { shots: '' });
if (!a.site) { console.error('usage: node single.mjs --site OUT [--page FILE] [--shots DIR]'); process.exit(2); }
if (a.page) fs.copyFileSync(a.page, path.join(a.site, 'project-viewer.html'));
if (a.shots) fs.mkdirSync(a.shots, { recursive: true });
const review = JSON.parse(fs.readFileSync(path.join(a.site, 'project-review.json'), 'utf8'));
const only = a.only ? new Set(String(a.only).split(',')) : null;
const part = (name) => !only || only.has(name);
const problems = [];
const used = [];
const check = (ok, what) => { if (ok) used.push(what); else problems.push(what); };

const { server, base: http } = await serve(a.site);
const file = singleFile(a.site);
const browser = await launch();
async function open(offline) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  if (offline) await alone(ctx, problems);
  const page = await ctx.newPage();
  page.setDefaultTimeout(PATIENCE);
  const tag = offline ? 'single' : 'http';
  page.on('pageerror', (e) => problems.push(`${tag} pageerror: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') problems.push(`${tag} console: ${m.text()}`); });
  return page;
}
const served = await open(false);
const single = await open(true);

async function go(page, base, hash) {
  if (page.url().split('#')[0] !== base) await page.goto(base + hash);
  else await page.evaluate((h) => { location.hash = h; }, hash);
  await settle(page);
  if (hash.includes('/pcba3d')) {
    await page.waitForFunction(() => document.querySelector('.pcba3d-host')?.dataset.ready !== undefined || document.querySelector('.pcba3d-host > .empty'), null, { timeout: 120000 });
    const ready = await page.locator('.pcba3d-host').getAttribute('data-ready');
    if (ready !== '0') problems.push(`${hash}: 3D not ready (${ready}) ${await page.locator('.pcba3d-host').textContent()}`.slice(0, 300));
  }
}

const controls = (page) => page.evaluate(() => [...document.querySelectorAll('button, a[href], input, select, option, summary')].map((e) => [
  e.tagName, e.type || '', e.getAttribute('aria-label') || e.title || '', (e.textContent || '').trim().slice(0, 60),
  e.tagName === 'A' ? e.getAttribute('href') : '', e.disabled ? 'disabled' : ''].join('|')));

/** A picture of the stage, small enough to compare: changes when what is drawn changes. */
const look = (page, sel) => page.locator(sel).first().screenshot({ timeout: 120000 }).then((b) => b.toString('base64'));
async function changes(page, sel, what, act, wait = 350) {
  const before = await look(page, sel);
  await act();
  let after = before;
  for (let i = 0; i < 12 && after === before; i++) { await page.waitForTimeout(wait); after = await look(page, sel); }
  check(after !== before, what);
}
const shot = async (name) => { if (a.shots) await single.screenshot({ path: path.join(a.shots, `${name}.png`), timeout: 120000 }); };

await go(served, http, '#/');
await go(single, file, '#/');
const same = (name, x, y) => {
  // links back to a tab carry how it was left (the single file's page was used, the served one only looked at)
  for (const l of [x, y]) l.forEach((c, i) => { l[i] = c.replace(/(#\/p\/[^|?]*)\?[^|]*/, '$1'); });
  const missing = x.filter((c) => !y.includes(c));
  const extra = y.filter((c) => !x.includes(c));
  check(!missing.length && !extra.length && x.length === y.length, `${name}: same ${x.length} controls${missing.length ? `, missing ${missing.slice(0, 5).join(' ; ')}` : ''}${extra.length ? `, extra ${extra.slice(0, 5).join(' ; ')}` : ''}`);
};
if (part('shell')) same('overview', await controls(served), await controls(single));
await shot('overview');

for (const p of review.projects || []) {
  const h = `#/p/${encodeURIComponent(p.slug)}`;
  // one page at a time: a board's 3D scene takes a gigabyte in SwiftShader
  const visit = async (name, hash) => {
    await go(served, http, hash);
    const wanted = await controls(served);
    await served.goto('about:blank');
    await single.goto('about:blank');      // loaded anew, as the served one: its links then carry the same state
    await go(single, file, hash);
    same(`${p.slug} ${name}`, wanted, await controls(single));
    await shot(`${p.slug}-${name.replace(/\W+/g, '-')}`);
  };
  const STAGE = '.stage-wrap';
  /* What every view shares: one version alone, and the first part and net of the list. */
  const shared = async (name) => {
    const bar = single.locator('.version-bar button:not(:disabled)');
    if (await bar.count() > 1) {
      for (const v of ['base', 'head', 'both']) { await single.locator(`.version-bar [data-version="${v}"]`).click(); await settle(single); }
      const pane = () => single.locator('.bd2-pane').first().getAttribute('data-side');
      await single.keyboard.press('c');
      await settle(single);
      check(await pane() === 'base' && /[?&]ver=base/.test(single.url()), `${p.slug} ${name}: base alone (c)`);
      await single.locator('.version-bar [data-version="both"]').click();
      await settle(single);
    }
    for (const kind of ['part', 'net']) {
      await single.keyboard.press('/');
      await single.locator(`.find-popup .seg [data-kind="${kind}"]`).click();
      const n = await single.locator('.find-row').count();
      if (n) { await single.locator('.find-row').first().click(); await settle(single); check(single.url().includes(`${kind}=`) && await single.locator('.selection-bar').isVisible(), `${p.slug} ${name}: find a ${kind} (of ${n})`); await shot(`${p.slug}-${name}-${kind}`); }
      await single.locator('.find-popup .seg [data-kind="all"]').evaluate((b) => b.click());
      await single.evaluate(() => document.activeElement?.blur());
      await single.locator('.changes-head h2').click();
      await single.keyboard.press('Escape');
    }
    await single.keyboard.press('f'); // as it was
    await single.waitForTimeout(400);
  };
  // (none while they are hidden: a board with one version has nothing to compare)
  const segments = async (label) => single.locator(`.seg[aria-label="${label}"] .seg-btn:visible`).evaluateAll((bs) => bs.map((b) => b.dataset.mode));

  /* Compare modes, sliders, pan / zoom, boxes, changes: the schematic and the layout share the stage. */
  const stage = async (name) => {
    for (const m of await segments('Compare mode')) {
      const button = single.locator(`.seg[aria-label="Compare mode"] .seg-btn[data-mode="${m}"]`);
      await button.click();
      await settle(single);
      check(await button.getAttribute('aria-selected') === 'true', `${p.slug} ${name}: compare mode ${m}`);
      await shot(`${p.slug}-${name}-${m}`);
      const slider = single.locator('.view-box input[type="range"]:visible');
      if (await slider.count()) await changes(single, STAGE, `${p.slug} ${name}: ${m} slider`, () => slider.first().evaluate((e) => { e.value = '0.15'; e.dispatchEvent(new Event('input', { bubbles: true })); }));
    }
    if ((await segments('Compare mode')).length) await single.locator('.seg[aria-label="Compare mode"] .seg-btn').first().click();
    await settle(single);
    const zoom = () => single.locator('.readout.zoom').textContent();
    const box = await single.locator('.bd2-pane').first().boundingBox();
    const z0 = await zoom();
    await single.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await single.mouse.wheel(0, -600);
    await single.waitForTimeout(500);
    check(await zoom() !== z0, `${p.slug} ${name}: wheel zoom`);
    await changes(single, STAGE, `${p.slug} ${name}: drag to pan`, async () => {
      await single.mouse.down(); await single.mouse.move(box.x + box.width / 2 + 90, box.y + box.height / 2 + 40, { steps: 5 }); await single.mouse.up();
    });
    await single.keyboard.press('f');
    await single.waitForTimeout(400);
    check(await zoom() === z0, `${p.slug} ${name}: fit (f)`);
    if (await single.locator('.change').count()) {
      await single.keyboard.press('n');
      await single.waitForTimeout(400);
      check(/[?&]change=/.test(single.url()), `${p.slug} ${name}: next change (n)`);
      await single.locator('.change-row > input').first().check();
      check(await single.locator('.change-row > input').first().isChecked() && !/^0 reviewed/.test(await single.locator('.changes-done').textContent()), `${p.slug} ${name}: tick a change`);
      await single.locator('.change-row > input').first().uncheck();
      await single.keyboard.press('Escape');
      if (!single.url().includes(`/${name}`)) { await single.locator(`.tab[data-tab="${name}"]`).click(); await settle(single); } // it was in another view
    }
    const boxes = single.locator('.boxes-toggle');
    const pressed = await boxes.getAttribute('aria-pressed');
    await single.keyboard.press('b');
    check(await boxes.getAttribute('aria-pressed') !== pressed, `${p.slug} ${name}: boxes (b)`);
    await boxes.click();
  };

  if (part('schematic') && p.schematic?.sheets?.length) {
    const sheet = p.schematic.sheets.find((s) => s.status === 'modified') || p.schematic.sheets[0];
    await visit('schematic', `${h}/schematic/${encodeURIComponent(sheet.id)}`);
    await shared('schematic');
    await stage('schematic');
    const smart = single.locator('.smart-toggle');
    const on = await smart.getAttribute('aria-pressed');
    await single.keyboard.press('s');
    check(await smart.getAttribute('aria-pressed') !== on, `${p.slug} schematic: smart diff (s)`);
    await smart.click();
    if (p.schematic.sheets.length > 1) {
      const was = single.url();
      const on = decodeURIComponent(/\/schematic\/([^?]*)/.exec(was)?.[1] || ''); // the next change may have been on another one
      await single.keyboard.press(p.schematic.sheets.findIndex((s) => s.id === on) > 0 ? '[' : ']');
      await settle(single);
      check(single.url() !== was, `${p.slug} schematic: other sheet ([ ])`);
    }
  }
  if (part('layout') && p.pcb) {
    await visit('layout', `${h}/layout?view=top&mode=side`);
    for (const v of await segments('Board view')) {
      await single.locator(`.seg[aria-label="Board view"] .seg-btn[data-mode="${v}"]`).click();
      for (const s of [...await segments('Board side')].reverse()) for (const look of v === 'layers' ? await segments('Layer look') : [null]) {
        const want = [['Board view', v], ['Board side', s], ...(look ? [['Layer look', look]] : [])];
        for (const [label, m] of want) await single.locator(`.seg[aria-label="${label}"] .seg-btn[data-mode="${m}"]`).click();
        await settle(single);
        for (const [label, m] of want) check(await single.locator(`.seg[aria-label="${label}"] .seg-btn[data-mode="${m}"]`).getAttribute('aria-selected') === 'true', `${p.slug} layout: ${label} ${m}`);
        await shot(`${p.slug}-layout-${want.map(([, m]) => m).join('-')}`);
      }
      // what is on the board, where there is any
      for (const box of v === 'real' ? await single.locator('.show-bar input:enabled').all() : []) {
        const what = await box.getAttribute('data-show');
        await changes(single, STAGE, `${p.slug} layout: ${what} on the board`, async () => { await box.check(); await single.waitForFunction(() => !document.querySelector('.loading-parts'), null, { timeout: 60000 }); await settle(single); });
        await box.uncheck();
      }
    }
    await allLayers(single);
    await single.locator('.view-box button', { hasText: /^Copper$/ }).first().click();
    await settle(single);
    await changes(single, STAGE, `${p.slug} layout: tick a layer`, () => single.locator('input#ly-F_Cu').uncheck());
    await shared('layout');
    await visit('layout layer', `${h}/layout/F.Cu?view=top&mode=diff`);
    check(await single.locator('.bd2-slot canvas').count() > 0, `${p.slug} layout: gerbers drawn by WebGL`);
    await stage('layout');
    const layer = single.url();
    await single.keyboard.press('ArrowDown');
    await settle(single);
    check(single.url() !== layer, `${p.slug} layout: next layer (arrow)`);
    await single.keyboard.press('r');
    const box = await single.locator('.bd2-pane').first().boundingBox();
    await single.mouse.click(box.x + box.width * 0.3, box.y + box.height * 0.4);
    await single.mouse.click(box.x + box.width * 0.6, box.y + box.height * 0.6);
    check(/d \d+\.\d+ mm/.test(await single.locator('.readout.measure').textContent()), `${p.slug} layout: measure (r)`);
    await shot(`${p.slug}-measure`);
  }
  if (part('3d') && (p.pcba3d?.base?.glb || p.pcba3d?.head?.glb)) {
    await visit('pcba3d', `${h}/pcba3d`);
    const S = '.kp3d-stage';
    const silk = ['base', 'head'].some((k) => p.pcba3d[k]?.glb && fs.readFileSync(path.join(a.site, p.pcba3d[k].glb)).includes(`"${p.name}_silkscreen"`));
    const button = (text, where = '.kp3d-toolbar') => single.locator(`${where} button`, { hasText: new RegExp(`^${text}`) }).first();
    for (const m of ['Overlay', 'Changes', 'Side by side']) { await changes(single, S, `${p.slug} 3D: ${m}`, () => button(m).click()); await shot(`${p.slug}-3d-${m.replace(/\W+/g, '-')}`); }
    for (const v of ['Bottom', 'Top', 'Iso']) { await changes(single, S, `${p.slug} 3D: ${v} view`, () => button(v).click()); await shot(`${p.slug}-3d-${v}`); }
    await more3d(single);
    if (await button('GLB').isEnabled()) { await changes(single, S, `${p.slug} 3D: board from the GLB`, () => button('GLB').click()); if (silk) { await changes(single, S, `${p.slug} 3D: silk off (the GLB's board)`, () => single.locator('input[data-toggle="silk"]').uncheck()); await single.locator('input[data-toggle="silk"]').check(); } await button('Fab').click(); await single.waitForTimeout(800); used.push(`${p.slug} 3D: board from the gerbers`); }
    for (const t of ['components', 'board', 'mask']) { // (beside the panel: it closes)
      const cb = single.locator(`input[data-toggle="${t}"]`);
      await changes(single, S, `${p.slug} 3D: ${t} off`, () => cb.uncheck());
      await cb.check();
      await single.waitForTimeout(300);
    }
    await more3d(single);
    const paste = single.locator('button[data-toggle="paste"]');
    const was = await paste.getAttribute('aria-pressed');
    await paste.click();
    check(await paste.getAttribute('aria-pressed') !== was, `${p.slug} 3D: solder paste`);
    const fills = await single.locator('.kp3d-fill select option').evaluateAll((os) => os.map((o) => o.value).filter(Boolean));
    if (fills.length) {
      await single.locator('.kp3d-fill select').selectOption(fills[0]);
      await single.waitForTimeout(1500);
      check(await single.locator('.kp3d-fill select').inputValue() === fills[0], `${p.slug} 3D: fill holes up to ${fills[0]}`);
      await single.locator('.kp3d-fill select').selectOption('');
    }
    await changes(single, S, `${p.slug} 3D: explode`, () => single.locator('.kp3d-toolbar input[type="range"]').evaluate((e) => { e.value = '0.6'; e.dispatchEvent(new Event('input', { bubbles: true })); }));
    await shot(`${p.slug}-3d-exploded`);
    const st = await single.locator('.kp3d-stage canvas').first().boundingBox();
    await changes(single, S, `${p.slug} 3D: drag to turn`, async () => { await single.mouse.move(st.x + st.width / 4, st.y + st.height / 2); await single.mouse.down(); await single.mouse.move(st.x + st.width / 4 + 120, st.y + st.height / 2 + 30, { steps: 5 }); await single.mouse.up(); });
    await changes(single, S, `${p.slug} 3D: wheel zoom`, () => single.mouse.wheel(0, -500));
    const listed = () => single.locator('.kp3d-rows li[data-ref]').count();
    await single.locator('button[data-toggle="parts"]').click();
    const chip = single.locator('.kp3d-chip[data-status="unchanged"]');
    const n0 = await listed();
    await chip.click();
    check(await listed() > n0, `${p.slug} 3D: list chips`);
    await single.locator('.kp3d-list input[type="search"]').fill(await single.locator('.kp3d-rows li[data-ref]').last().getAttribute('data-ref'));
    const n1 = await listed();
    check(n1 > 0 && (n1 < p.pcba3d.components.length || p.pcba3d.components.length < 3), `${p.slug} 3D: list filter (${n1})`);
    await changes(single, S, `${p.slug} 3D: focus a part`, () => single.locator('.kp3d-rows li[data-ref]').first().click());
    await single.mouse.move(st.x + st.width / 4, st.y + st.height / 2);
    await single.waitForTimeout(500);
    if (await single.locator('.kp3d-tip:visible').count()) used.push(`${p.slug} 3D: hover card`);
  }
  for (const [t, has] of [['bom', p.bom], ['netlist', p.netlist], ['checks', p.checks]]) {
    if (!has || !part('tables')) continue;
    await visit(t, `${h}/${t}`);
    while (await single.locator('.findings:not([open]) > summary').count()) await single.locator('.findings:not([open]) > summary').first().click(); // the folded tables too
    const all = single.locator('.seg-btn[data-st="all"]').first();
    if (await all.count()) { await all.click(); used.push(`${p.slug} ${t}: status filter`); }
    // the first table that has rows ("3 of 5" beside its filter); one without a violation has nothing to filter
    const of = (k) => single.locator('.table-tools > .muted').nth(k).textContent();
    let k = 0;
    while (k < await single.locator('.table-filter').count() && /^0 /.test(await of(k))) k += 1;
    const filter = single.locator('.table-filter').nth(k);
    if (await filter.count()) {
      await filter.fill('zzzz-nothing');
      await single.waitForTimeout(300);
      check(/^0 of [1-9]/.test(await of(k)), `${p.slug} ${t}: filter box`);
      await filter.fill('');
      await single.waitForTimeout(300);
      const first = () => single.locator('.view-box tbody tr').first().textContent();
      const head = single.locator('.th-sort').nth(1);
      if (await head.count() && parseInt(await of(k), 10) > 1) {
        await head.click(); const up = await first(); await head.click(); const down = await first();
        if (t === 'bom') check(up !== down, `${p.slug} ${t}: sort`);
      }
    }
    if (t === 'checks' && await single.locator('.findings[open] a, section.findings a').count()) {
      await single.locator('.findings[open] a, section.findings a').first().click();
      await settle(single);
      check(/\/(layout|schematic)/.test(single.url()), `${p.slug} checks: show on the board / sheet`);
    }
  }
}
if (part('shell')) {
  await go(single, file, '#/');
  const dark = () => single.evaluate(() => document.documentElement.dataset.theme || '');
  const t0 = await dark();
  await single.keyboard.press('t');
  check(await dark() !== t0, 'theme (t)');
  await single.keyboard.press('?');
  check(await single.locator('#help').isVisible(), 'help (?)');
  await single.keyboard.press('Escape');
  if ((review.projects || []).length) {
    await single.locator('#sidebar .filter input').fill('zzzz');
    check(await single.locator('#project-list .item-link').count() === 0, 'project filter');
    await single.locator('#sidebar .filter input').fill('');
    await single.locator('#project-list .item-link').first().click();
    await settle(single);
    for (const key of ['2', '4', '1']) await single.keyboard.press(key);
    await settle(single);
    check(/#\/p\//.test(single.url()), 'tabs by number key');
    await single.goBack();
    used.push('back');
  }
}
await browser.close();
server.close();
console.log(used.map((u) => `  used: ${u}`).join('\n'));
if (problems.length) { console.error(`single: ${problems.length} problem(s):\n  ${[...new Set(problems)].join('\n  ')}`); process.exit(1); }
console.log(`single: OK, ${used.length} checks`);
