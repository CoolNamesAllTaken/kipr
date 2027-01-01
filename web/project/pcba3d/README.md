# 3D PCBA diff viewer (`web/project/pcba3d/`)

Shows a KiCad project's assembled board in 3D at base and head. It uses the GLBs that
`kicad-cli pcb export glb` writes (components included) and the component list in
`project.pcba3d` (docs/CONTRACT-project.md).

```js
import { mountPcba3d } from './pcba3d/index.js';
const h = await mountPcba3d(el, project, baseUrl, { baseLabel: 'Base · abc123', headLabel: 'Head · def456', mode: 'side' });
await h.ready;            // GLBs loaded (never rejects; problems are shown in the viewer and in h.errors)
h.setMode('overlay');     // 'side' | 'overlay' | 'highlight'
h.setVersion('head');     // 'both' (compared as the mode says) | 'base' | 'head' (that one alone)
h.setMask(false);         // the board from the gerbers without its soldermask
h.focus('U3');            // select what each version calls U3 in the list and both views, frame it (on its side of the board)
h.setNet({ id, base: { top, bottom }, head: { top, bottom } });   // a net's copper: draw(ctx) in mm, y up; null: none
h.setXray(true);          // see through the board to the net's copper on every layer (setNet's `layers`)
h.dispose();              // (alias: destroy) frees the WebGL context and empties el
```

- `el`: an element with a height. The module owns its contents until `dispose()`.
- `project`: one Project from `OUT/project-review.json`. The module reads `pcba3d`, `pcb.board`
  (including `board.base`/`board.head` if present), `project.errors` and `project.status`.
- `baseUrl`: the OUT directory's URL. Relative paths in the contract are resolved against it.
- Options: `{baseLabel, headLabel, mode, fabBoard, version, mask, xray, onSelect, onBoard, onHint}`. `fabBoard: false` keeps the GLB's
  own board. `onSelect(ref | null, {frame})` is called when a part is picked here (the host then calls `focus`), and
  `onBoard({side, face, x, y, layers, slack, …})` when the board is clicked (mm, y up: the gerbers' frame).
  The handle also has `setBoardSource('gerber' | 'glb')`.
- The module takes its styles from the host's `--bg --panel --text --muted --border --accent --add --del`,
  with fallbacks, and follows `data-theme` on `<html>`. It loads `pcba3d.css` itself. It needs
  no importmap and no CDN: [boarddd](https://github.com/CoolNamesAllTaken/boarddd) and three.js
  are vendored once for both viewers in `web/vendor/` (here `../vendor/boarddd` and
  `../vendor/three`, symlinks), with relative imports. The gerber renderer is boarddd's own
  `boarddd/gerber` from the same vendored copy (see below).
- It is CSP-clean for the project viewer (`style-src 'self'`): no inline style attributes or
  `<style>` tags, only classes and `element.style`.

## What it does

- **Modes**:
  - *Side by side*: one canvas and one camera drawn into two viewports, so the two views
    always stay in sync.
  - *Overlay*: base in translucent red, head in translucent green, unchanged parts in neutral grey.
  - *Changes*: the head in its own colours, with changed parts tinted by status and ghosts
    where removed and moved parts used to be.
  In both, the board under the parts looks as it does side by side, with the changed copper on top.
- **One version** (`setVersion`): the base or the head alone, as it is, without the compare modes.
- **References**: each side goes by its own. A part renumbered between base and head is matched to the base's model under
  the base's reference, and a selected reference marks what each version calls so. Inside the module a part goes by its
  `key` (`diff.js`), not by a reference.
- **Selection**: the part is coloured and boxed; a part without a 3D model gets a box over its footprint. Framing it
  turns the board over when it is on the other side. A selected net is drawn on the dimmed faces and the parts turn faint;
  where it goes on inside the board or on its other side, dashes on the surface show the way (`buildNetLines`).
- **X-ray** (`setXray`, `xray.js`): the board turns see-through and the selected net shows on every layer, each in its
  colour, with a legend. `setNet`'s `layers(side)` resolves to `[{id, color, items, lines}]` (`js/copper.js`). Its
  tracks are drawn over everything else, at least 2.4 px wide from any distance or angle (`ribbon.js`); planes,
  also its own, are faint sheets behind them; the other nets' tracks (`tracks(side)`) are thin and faint, to be clicked.
  A click on the board tells the host where the line of sight crosses every copper layer (`onBoard`'s `layers`), and
  `onHint` what to say about that place. Heights are the stackup's (`pcb.board.{base,head}.copper_z_mm`); without one the layers are spread evenly and the
  legend says so. Barrels come from the drill files, blind and buried vias from their first to their last layer.
- **Change markers**: a box in the status colour around every changed part, so a moved 0402 is
  easy to find.
- **Change list**: filter chips per status, plus a text filter on ref, value and footprint. Click
  a row to select and frame the part; hover a row to highlight it. Hovering a part in 3D shows
  ref, status and base→head for value, footprint, side, position, rotation, model and DNP.
- **View**: top, bottom and iso presets, fit, and a view cube (click a face). The trackball has
  no poles, so the board turns over freely.
- **Toggles**: components, board (substrate, mask and copper), soldermask (of the board from the gerbers; the GLB's has
  none), silk, and markers. An explode
  slider lifts parts and layers off the board.
- **Loading**: per-side progress bars. If one GLB is missing or broken, the other side still
  works and the error is shown. A project that is added or removed shows one side only.

## What is boarddd's and what is kipr's

boarddd does the 3D: the viewer (renderer, trackball, KiCad-like lighting, render on demand,
view cube, presets, and the side-by-side panes drawn with one camera), loading and preparing
the GLBs (units, up axis, board bodies, matching meshes to refs), and the board from the fab
outputs (solid, holes, barrels, gerber faces, copper diff). This module keeps what is kipr's:
the contract (`index.js`, `assets.js`, `diff.js`), the diff UI (modes, change list, markers,
chips, tags, minor, hover card, explode; `viewer.js`), and the adapters that feed boarddd the
contract's data (`scene.js`, `gerberboard.js`).

## The board from the fab outputs (`gerberboard.js`, boarddd/board)

When the project has `pcb.layers`, each side's board is rebuilt from its fab files and replaces
the GLB's board bodies. The **Fab / GLB** switch goes back to the GLB's bodies, and so does any
failure, which is reported in the status line.

- **Outline**: the fork's `outline.boardOutline()` stitches the Edge.Cuts strokes and arcs into
  the board loop and its cutouts (in mm). If a side has no usable outline, the contract's board
  box is used and the status line says so.
- **Solid**: the outline is extruded to `thickness_mm`, bottom face at z = 0 and top at the
  thickness, which is where kicad-cli mounts the parts. Holes from `PTH.drl`/`NPTH.drl`
  (`drills.parseExcellon`) are drilled through. Plated holes get copper barrels. A hole is only
  drilled if it clears the outline and the cutouts by its own radius. Only the 400 largest
  openings are drilled, because triangulation cost grows with the square of the hole count;
  the rest stay painted and the status line says how many. Ported from gentoo's
  `buildBoard`/`usableDrills`/`buildBarrels`/`planarUVs`/`splitCaps`.
- **Faces**: `board.renderFaceRaster()` paints each face as it comes back from the fab: laminate,
  copper, mask in the stackup's colour, finish on exposed copper, clipped silkscreen, and
  see-through holes. It uses one raster frame (the union of both sides' outlines) at
  24 px/mm, capped at 4096 px, with planar UVs over the same bounds.
- **Other states of the faces** (`facePictures()`, painted when first needed): without the soldermask (the same
  raster without the mask layer: laminate, bare copper, silkscreen); in *Overlay* and *Changes* the head's face with the
  changed copper on top, removed red and added green with a dark edge, from `diff.renderLayerDiff()` over that face's
  copper, the Edge.Cuts outline and the holes (`holesToGerber`); with a selected net, that net over the dimmed face. All are
  in the face raster's own frame, so they share UVs.
- **Outline changes**: when the base outline differs from the head's, it is drawn as a red edge
  on both faces in the overlaid modes. The copper diff also shows the outline's removed and
  added strokes.
- **Solder paste** (toolbar icon, on by default): each face's paste Gerber is rasterised in the
  face frame, traced back to outlines and extruded 0.12 mm (boarddd `buildPaste`). Built on first use.
- **Filled and capped holes** (toolbar select: off or a drill size, counts in the tooltips): every
  plated round hole up to that drill, vias and pad holes alike, is left out of the solid and of the
  painted drill files (boarddd `fillFab`), so the pad copper caps it on both faces, under the mask
  or finished where the mask opens (VIPPO). Unplated holes and slots stay open. Changing it
  repaints the boards. Both choices are remembered per browser (`kipr.3d.paste`, `kipr.3d.fill`);
  `mountPcba3d(..., {paste, fillUpTo})` and demo.html's `paste=` / `fill=` override them.

Empty KiCad layers (a header-only `B_SilkS.gbr`, or an `NPTH.drl` with no holes) are skipped by
the renderer, and drill tools with no diameter (KiCad 10's `T1C0.000` for drill-less vias) are dropped
by boarddd/gerber's `dropEmptyTools` instead of failing the whole file; an empty mask is drawn as mask
over the whole board.

### The shared gerber renderer

Both the layout viewer and this module use `boarddd/gerber` from the one vendored boarddd,
`web/vendor/boarddd/src/gerber/` (boarddd's board, diff, drills, layers, outline and raster modules),
with the renderer core and its committed wasm in `web/vendor/boarddd/third_party/wasm-gerber-renderer/core/`
(boarddd builds the wasm in its CI). `web/vendor/sync_vendor.bash` pins the boarddd tag. This module
imports `boarddd/gerber` once, creates the renderer with `wasmModule` and `wasmInitInput` passed
explicitly (so a bundle needs no dynamic import), and hands the same module to boarddd/board.

## Opening a report from disk (`file://`)

Browsers block ES modules and `fetch()` on `file://`. `build_offline.mjs` works around both,
following kicad-libs' component-review viewer:

```sh
node web/project/pcba3d/build_offline.mjs --out OUT   # needs npx (esbuild@0.28.2 is fetched once)
node web/project/pcba3d/build_offline.mjs --no-packs  # rebuild the committed bundle after a change
node web/project/pcba3d/build_offline.mjs --check     # CI: fail if the committed bundle is stale
```

- It writes `pcba3d.bundle.js` (sets `window.KIPR_PCBA3D = {mountPcba3d}` for the shell) and
  `demo.bundle.js`. Both are classic IIFE scripts with `import.meta.url` replaced by the
  script's own URL, so relative assets resolve as before. `pcba3d.bundle.js` is **committed**
  (and shipped in the wheel), so `kipr project site` needs no node: it copies the bundle and
  writes the same packs in Python (`kipr/project/site.py`). `demo.bundle.js` is git-ignored.
- It writes data packs in `OUT/offline/`:
  - `review.js`
  - `pcba3d-<slug>.js`: that project's GLBs as base64 and its fab files as text (`kipr project
    site` leaves the fab files out: they are in the project viewer's `offline/<slug>.js`, where
    `assets.js` looks them up)
  - `pcba3d-vendor.js`: the renderer's WASM

  All pack JSON is script-safe: `<`, `>`, `&`, U+2028 and U+2029 are escaped.
- `assets.js` reads through `fetch` over http, and through the packs on `file://`. Packs are
  loaded with `<script>` the first time a file from them is needed. `demo.html` boots with
  `demo-boot.js`: the module on http, the bundles and packs on `file://`.
- Cost: the packs repeat the GLBs at +33 %. pic_programmer's pack is 29 MB and the WASM pack
  is 1.3 MB. None of this is used over http.
- For the shell: on `file://`, load `pcba3d.bundle.js` plus the packs and call
  `window.KIPR_PCBA3D.mountPcba3d` instead of importing `index.js`.

## How meshes become refs (`scene.js`, boarddd/models)

KiCad 10.0.6 GLBs (checked on the pic_programmer and complex_hierarchy demos) are in metres
with +Y up, x = KiCad x and z = KiCad y. Each component is a node named by its refdes, with an
opaque child mesh node. Board bodies are opaque nodes; their glTF mesh names give the kind
(`<board>_PCB`, `_pad`, `_silkscreen`, `_soldermask`).

`scene.js` works out the up axis (the board's thinnest axis) and the units from the file, unless
`pcba3d.frame` gives them. It classifies board bodies by name, then by size and colour. Then it
maps nodes to refs:

1. By name: exact, or with a copy suffix (`R5_1`, `R5 (2)`).
2. By position for the rest. It first fits the translation between the contract's KiCad
   coordinates and the GLB: the median offset from name matches, or a Hough vote over all
   (component, node) pairs. Then each component takes the nearest node, but only if that node is
   clearly nearer than the runner-up; pairs that are each other's nearest are settled after
   that. Ported from gentoo's `matchToDesignators`/`settleTies`.

This makes the export origin irrelevant (page, drill, grid or user origin), and base and head
line up even if they were exported with different origins. On the real pic_programmer GLB with
every name removed and the origin shifted, position matching still finds 56/56 modelled parts.
Parts with no 3D model (mounting holes, jumpers) are reported as such, not as failures.

For speed, each component's and each board layer's primitives are merged into one mesh per
material. kicad-cli writes about 7000 primitives for pic_programmer, which is ~7000 draw calls
per side before merging. Frames are only drawn when something changes.

## Prior art (credited in the code)

Camera handling (trackball without damping), lighting, the view cube and position matching came
from gentoo's `viewer3d.js` and now live in boarddd, which credits them. The see-through two-colour comparison follows
`compare3d.js` (PantsForBirds/internal, branch john/gentoo, `fab/static/fab/`). The API shape
(`setMode`, groups, view presets) follows kicad-libs' `tools/component-review/viewer/js/view3d.js`.

## Develop and test

```sh
python3 -m http.server -d . 8000        # from the repository root; file:// cannot load modules/GLBs
# http://localhost:8000/web/project/pcba3d/demo.html?out=../../../tests/web-3d/out/mock/&project=demo
#   also: &mode=overlay|highlight &focus=R10 &theme=dark &explode=0.5, or type any OUT dir (relative URL)
sh tests/web-3d/run.sh                  # node unit tests (generates the mock OUT)
sh tests/web-3d/run.sh --real --browser # + real kicad-cli OUT + playwright screenshots (http and file://)
```

`tests/web-3d/mock/make_mock.mjs` writes synthetic KiCad-like GLBs: `demo` (every change kind),
`big` (480 parts), `unnamed` (no ref names, board-centre origin) and `newboard` (added
project). `tests/web-3d/real/make_real.py` exports base/head GLBs from any two `.kicad_pcb`
files, defaulting to KiCad's pic_programmer demo with scripted edits (including three deleted
tracks, so the copper diff has something red). It also exports the fab files (gerbers and drill
files, one layer per call) and writes the contract.

## Known gaps

- Packs for boards with big GLBs are large (base64, +33 %).
- The silk toggle affects only the GLB's board. On the fab board the silkscreen is part of the
  face texture.
- Only the head board is drawn in the overlay modes. A changed board outline or copper shows in
  side-by-side, but is not diffed in 3D (the layout diff covers it).
- Parts are compared as whole parts: a model swapped for an identical-looking one shows only as
  `changed` in the list.

## parts.js

`createPartsPicture(project, baseUrl)` draws the parts of one side of the board seen straight from above or below, for
the layout's Real view: `draw(ctx, job, version, face)` into a boarddd/view2d tile, `at(version, face, x, y)` names the
part whose body is at a point. Its models are placed like the 3D view's (`scene.js`). From file:// it is in the bundle.
