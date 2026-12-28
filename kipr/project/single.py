"""The whole interactive viewer and its data as ONE .html file: open it from disk, no server, no network.

    kipr project single --out OUT [--output FILE] [--max-mb 100]

OUT is the `kipr project` directory. The page is the viewer of `kipr project site` (web/project/), with its
scripts, styles, WebAssembly, 3D models, gerbers, drill files and schematic / layer SVGs inside
(web/project/single/embed.js hands them out). Every tab works as it does from `serve.py`.

Size: a file's base and head are nearly the same, so they are packed together with zstd, whose window (unlike
zip's 32 KB) reaches from one to the other. Over --max-mb the largest things that have a stand-in are left
out, and the page's overview says which: first the layer SVGs (only shown without WebGL2), then the 3D models.

Everything in OUT comes from a pull request: the page's CSP allows no network at all and only the inline
scripts and styles whose hashes it lists (kipr's own); the data is inert base64. Stdlib + zstandard.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import sys
from pathlib import Path

from . import WEB_DIR
from .site import PCBA3D_BUNDLE, PCBA3D_WASM, SLUG_RE, confined_file, js_literal, load_json, make_bundle, project_assets

NAME = "project-viewer.html"
LEVEL = 17
WINDOW_LOG = 27             # 128 MB: base and head of a board's GLB; fzstd takes up to 2 GB
CODE = "code"               # the block of the viewer's own files
SVG, GLB = "layer SVGs (shown only without WebGL2)", "3D models"

TEMPLATE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="{csp}">
  <meta name="referrer" content="no-referrer">
  <title>Project review · kipr</title>
  <style>{css}</style>
  <style data-kipr="pcba3d">{css3d}</style>
  <link rel="icon" href="data:,">
</head>
<body>
  <header id="header"><span class="title">Project review</span></header>
  <div id="layout">
    <aside id="sidebar"></aside>
    <main id="main"><p class="muted pad">Loading…</p></main>
  </div>
  <noscript>This review needs JavaScript. If this is a preview, download the file and open it in a browser.</noscript>
<script type="application/json" id="kipr-index">{index}</script>
{blocks}
<script>{boot}</script>
</body>
</html>
"""


def csp_hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii") + "'"


def pair_key(rel: str) -> str:
    """The same for a file's base and head: p/<slug>/<what>/{base,head}[/...]."""
    return "/".join("*" if i > 2 and seg.split(".")[0] in ("base", "head") else seg for i, seg in enumerate(rel.split("/")))


def review_files(out: Path, review: dict) -> list[tuple[str, Path, str]]:
    """[(path in OUT, file, what it is for the size budget: SVG, GLB or '')]"""
    found: dict[str, tuple[str, Path, str]] = {}
    for proj in review.get("projects") or []:
        slug = proj.get("slug") if isinstance(proj, dict) else None
        if not isinstance(slug, str) or not SLUG_RE.match(slug):
            continue
        p3 = proj.get("pcba3d") if isinstance(proj.get("pcba3d"), dict) else {}
        glbs = [p3[side].get("glb") for side in ("base", "head") if isinstance(p3.get(side), dict)]
        for rel in [*project_assets(proj), *glbs]:
            file = confined_file(out, rel, slug)
            if file and rel not in found:
                kind = GLB if rel in glbs else SVG if rel.endswith(".svg") and rel.startswith(f"p/{slug}/pcb/") else ""
                found[rel] = (rel, file, kind)
    return list(found.values())


def pack(entries: list[tuple[str, bytes]]) -> tuple[bytes, dict[str, tuple[int, int]]]:
    """(one zstd frame, {path: (at, size)}); equal files are stored once."""
    import zstandard

    data, where, seen = bytearray(), {}, {}
    for path, content in entries:
        digest = hashlib.sha256(content).digest()
        if digest not in seen:
            seen[digest] = len(data)
            data += content
        where[path] = (seen[digest], len(content))
    params = zstandard.ZstdCompressionParameters.from_level(LEVEL, source_size=len(data), window_log=WINDOW_LOG, enable_ldm=True)
    return zstandard.ZstdCompressor(compression_params=params).compress(bytes(data)), where


def build(out: Path, max_mb: float = 100, web: Path = WEB_DIR) -> tuple[str, list[str]]:
    """(the page, what was left out to stay under max_mb)."""
    review = load_json(out / "project-review.json")
    if not isinstance(review, dict):
        raise ValueError(f"{out}/project-review.json is missing or no review")
    app = make_bundle(web / "js")
    module = web / "pcba3d" / PCBA3D_BUNDLE
    code = {"js/bundle.js": app.encode("utf-8")}
    scripts = [app]
    if module.is_file():
        code[f"pcba3d/{PCBA3D_BUNDLE}"] = module.read_bytes()
        code[PCBA3D_WASM] = (web / PCBA3D_WASM).read_bytes()
        scripts.append(code[f"pcba3d/{PCBA3D_BUNDLE}"].decode("utf-8"))

    groups: dict[str, list[tuple[str, bytes]]] = {}
    kinds: dict[str, str] = {}
    for rel, file, kind in review_files(out, review):
        key = pair_key(rel)
        groups.setdefault(key, []).append((rel, file.read_bytes()))
        kinds[key] = kind
    packed = {key: pack(sorted(entries)) for key, entries in groups.items()}

    left_out: list[str] = []
    size = lambda: sum(len(blob) for blob, _ in packed.values()) * 4 / 3 + 1_500_000  # noqa: E731 -- base64, and the viewer itself
    for kind in (SVG, GLB):
        if size() > max_mb * 1_000_000 and any(kinds[key] == kind for key in packed):
            packed = {key: value for key, value in packed.items() if kinds[key] != kind}
            left_out.append(kind)
    if left_out:
        review = {**review, "errors": [*(review.get("errors") or []), f"Left out of this file to keep it under {max_mb:g} MB: {', '.join(left_out)}."]}
    packed[CODE] = pack([*code.items(), ("project-review.json", json.dumps(review, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))])

    files, blocks = {}, []
    for n, (blob, where) in enumerate(packed.values()):
        blocks.append(f'<script type="application/zstd" id="kipr-block-{n}">{base64.b64encode(blob).decode("ascii")}</script>')
        files.update({path: [n, at, length] for path, (at, length) in where.items()})
    css, css3d = (web / "viewer.css").read_text(encoding="utf-8"), ""
    if (web / "pcba3d" / "pcba3d.css").is_file():
        css3d = (web / "pcba3d" / "pcba3d.css").read_text(encoding="utf-8")
    boot = ";\n".join((web / "single" / name).read_text(encoding="utf-8") for name in ("fzstd/fzstd.js", "embed.js"))
    for name, text in (("a stylesheet", css), ("a stylesheet", css3d), ("the loader", boot)):
        if "</s" in text.lower() or "<!--" in text or "\r" in text:
            raise ValueError(f"{name} can't be put inline as it is")
    csp = "; ".join(["default-src 'none'", f"script-src {' '.join(csp_hash(text) for text in (boot, *scripts))} 'wasm-unsafe-eval'",
                     f"style-src {csp_hash(css)} {csp_hash(css3d)}", "img-src data: blob:", "connect-src data: blob:", "worker-src blob:",
                     "base-uri 'none'", "form-action 'none'"])
    page = TEMPLATE.format(csp=html.escape(csp, quote=True).replace("&#x27;", "'"), css=css, css3d=css3d, index=js_literal({"files": files}),
                           blocks="\n".join(blocks), boot=boot)
    return page, left_out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="kipr project single", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, type=Path, help="the `kipr project` OUT dir")
    ap.add_argument("--output", type=Path, help=f"the file to write (default OUT/{NAME})")
    ap.add_argument("--max-mb", type=float, default=100.0, help="leave out what has a stand-in above this size (default 100)")
    args = ap.parse_args(argv)
    target = args.output or args.out / NAME
    try:
        page, left_out = build(args.out, args.max_mb)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(page.encode("utf-8"))
    except (OSError, ValueError, ImportError) as e:
        print(f"kipr single: failed: {e}", file=sys.stderr)
        return 1
    print(f"kipr single: {target}: {target.stat().st_size / 1e6:.1f} MB" + (f"; left out: {', '.join(left_out)}" if left_out else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
