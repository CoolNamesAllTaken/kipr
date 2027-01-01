# Project viewer tests

```sh
cd tests/web-project && npm install          # playwright (dev only)
source /workspace/projects/kipr-tools/bin/pw-env   # fleet container: Chromium libraries + args
bash run_all.sh [--quick] [--real OUT] [--part served|file|hostile]   # everything below, or one part as CI does; SHOTS=dir keeps the screenshots
```

| file | what |
|---|---|
| `make_mock.py` | synthetic contract-conformant OUT: 7 projects (modified / added / removed, a panel, other names, four layers with blind vias, four layers full of planes), A4 sheets, RS-274X gerbers, Excellon drills, per-layer SVGs, BOM, netlist, ERC/DRC. `--site` also copies the viewer in. Nothing from a real design. |
| `unit.test.mjs` | `node --test`: routing, view-state merge (viewstate.js) and the URL format of view2d's zoom / slider strings, board frame maths, layer order, KiCad ⇄ view2d frame, `STAGE_CSS` in viewer.css, URL filters, table filters, view helpers |
| `test_site.py` | `python3 -m unittest`: site copy, file:// bundle, data.js escaping, pack confinement, report content/size cap/ink diff |
| `screens.mjs` | playwright smoke test: every view in light + dark, desktop + narrow; fails on page errors, console errors, failed requests; `--mode file` opens from disk; for any other OUT (`--site`) it derives the views from its JSON |
| `persist.mjs` | playwright: clicking layers / sheets and `[` `]` keep the compare mode, slider, zoom region and Boxes (swipe, side by side, diff; a doc layer reframes but keeps the region); the panes redraw with the selected layer (pixels change per layer in side by side and swipe), Real clears the selection; the URL follows; back / forward, reload and tab switches restore the view |
| `select.mjs` | one version at a time in every tab; "Find part or net" by keyboard, clicks on copper, parts, wires and symbols, the way between schematic, layout and 3D; the layout's Real and Layers, from both sides, with parts, solder paste and X-ray; the 3D board's soldermask in every mode and off; a net's X-ray; traces behind planes: clicked there, and seen along their whole length (pixels counted), from both sides and aslant. `--browser firefox` / `webkit` (`--executable FILE`) run it there |
| `single.mjs` | the one-file viewer against the served one: the same controls in every view, then each is used (compare modes, sliders, pan / zoom, measure, layers, boxes, filters, sorting, the 3D view's modes, cameras, toggles, explode, list, keys), from disk without network |
| `xss_check.mjs` | hostile strings and paths in every field; viewer (http + file://), data.js / packs and report |
| `harness.mjs` | static server, Chromium launcher (`PW_CHROMIUM_ARGS`), settle helper |
