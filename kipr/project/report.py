"""Build ONE self-contained HTML report (no JavaScript) from a `kipr project` OUT directory.

    python3 -m kipr.project.report --out OUT [--output FILE] [--max-mb 25]

Reads OUT/project-review.json (docs/CONTRACT-project.md) and the SVG exports it names, and writes
OUT/project-review.html: summary, per changed sheet before / after / ink-diff images with the change
table, per changed PCB layer before / after / diff images (cropped to the board; documentation layers to the board plus what they draw), and the BOM,
netlist and ERC/DRC deltas. CSS is inline, every image is a PNG `data:` URI, nothing is loaded from
the network, all text is escaped, links are https only.

Images need Pillow and cairosvg (external references refused while rasterising). Without them the
report embeds the SVG exports as <img> data URIs (never as markup) and has no diff images. If the
page would exceed --max-mb, the layer images go first, then images are downscaled, then dropped,
and the report says so at the top.
"""
from __future__ import annotations

import argparse
import base64
import datetime as _dt
import html
import io
import json
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from kipr.project import say
from kipr.project.ci.common import why_text
from kipr.project.site import confined_file, load_json, SLUG_RE

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
except ImportError:  # pragma: no cover - exercised only without Pillow
    Image = None
try:
    import cairosvg
except (ImportError, OSError):  # OSError: cairosvg installed but libcairo missing
    cairosvg = None

MB = 1024 * 1024
MAX_SVG_BYTES = 20 * MB
MAX_ROWS = 400
# (sheet image width px, layer image width px or 0 = no layer images, note)
LEVELS = [
    (1600, 1000, None),
    (1600, 0, "per-layer PCB images left out to stay under the size limit"),
    (1100, 0, "per-layer PCB images left out; sheet images downscaled"),
    (700, 0, "per-layer PCB images left out; sheet images heavily downscaled"),
    (0, 0, "all images left out to stay under the size limit"),
]
DIFF = {"removed": (225, 40, 40, 255), "added": (30, 175, 70, 255), "common": (110, 110, 110, 150)}


def esc(v) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def fmt(v) -> str:
    if v is None or v == "":
        return "—"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)[:300]
    return str(v)[:1000]


def https_url(u) -> str | None:
    if isinstance(u, str) and re.fullmatch(r"https://[A-Za-z0-9.-]+(/[A-Za-z0-9._~%/+-]*)?", u.strip()):
        return u.strip().rstrip("/")
    return None


def sha_ok(s) -> str | None:
    return s if isinstance(s, str) and re.fullmatch(r"[0-9a-fA-F]{7,64}", s) else None


def d(v) -> dict:
    return v if isinstance(v, dict) else {}


def lst(v) -> list:
    return v if isinstance(v, list) else []


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# --------------------------------------------------------------------------- images

def _refuse_fetch(url, *a, **kw):
    raise ValueError(f"external reference refused: {url[:80]}")


def _fetch_kw() -> dict:
    """Refuse every fetch where this cairosvg version takes a url_fetcher. Newer versions don't, and with
    unsafe=False they only resolve data: URLs (cairosvg.url.safe_fetch), which is equally closed."""
    import inspect
    try:
        return {"url_fetcher": _refuse_fetch} if "url_fetcher" in inspect.signature(cairosvg.svg2png).parameters else {}
    except (TypeError, ValueError, AttributeError):
        return {}


_FETCH_KW = _fetch_kw() if cairosvg is not None else {}


DATA_B64_RE = re.compile(rb'(href\s*=\s*["\'])data:([\w/+.-]+);base64,([^"\']*)')


def pad_data_uris(data: bytes) -> bytes:
    """KiCad writes embedded bitmaps (schematic images) as base64 without the trailing `=` padding and
    with line breaks. Browsers accept that; cairosvg's decoder does not, so normalise them."""
    def fix(m):
        b64 = re.sub(rb"\s+", b"", m.group(3)).rstrip(b"=")
        return m.group(1) + b"data:" + m.group(2) + b";base64," + b64 + b"=" * (-len(b64) % 4)
    return DATA_B64_RE.sub(fix, data) if b"base64," in data else data


def render_png(path: str, width: int, crop) -> bytes:
    """PNG bytes of the SVG file at `width` px across (only the crop box, in viewBox units, if given).
    Module-level so the report can run it in worker processes."""
    data = pad_data_uris(Path(path).read_bytes())
    if crop and view_box(data):
        data = with_view_box(data, crop)  # render only the board area, not the whole page
    return cairosvg.svg2png(bytestring=data, output_width=width, unsafe=False, **_FETCH_KW)


def raster_jobs() -> int:
    """Worker processes for rasterising: $KIPR_REPORT_JOBS, else the CPUs (at most 8)."""
    try:
        return max(1, int(os.environ.get("KIPR_REPORT_JOBS") or min(8, os.cpu_count() or 1)))
    except ValueError:
        return 1


class Images:
    """Rasterise SVG exports inside OUT to PNG and diff them. Cached per (file, width, crop)."""

    def __init__(self, out: Path):
        self.out = out
        self.can_raster = Image is not None and cairosvg is not None
        self._cache: dict = {}
        self._png: dict = {}  # PNG bytes rendered ahead of time by prefetch()
        self.failed: list[str] = []

    def prefetch(self, wanted, jobs: int | None = None) -> None:
        """Render [(rel, slug, width, crop)] in parallel worker processes; raster() then only decodes.
        Anything that fails here is simply rendered (and reported) again by raster()."""
        jobs = raster_jobs() if jobs is None else jobs
        todo = {}
        for rel, slug, width, crop in wanted:
            p = self.svg_path(rel, slug) if rel and width > 0 else None
            if p and (rel, width, crop) not in self._cache:
                todo[(rel, width, crop)] = str(p)
        if not self.can_raster or jobs < 2 or len(todo) < 2:
            return
        failed = []
        workers = min(jobs, len(todo))
        try:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                futs = {k: pool.submit(render_png, path, k[1], k[2]) for k, path in todo.items()}
                for k, f in futs.items():
                    try:
                        self._png[k] = f.result()
                    except Exception as e:  # noqa: BLE001 - raster() retries and records the failure
                        failed.append(f"{k[0]}: {type(e).__name__}: {e}"[:200])
        except (OSError, RuntimeError) as e:  # no process pool here (sandbox, frozen app): render serially
            failed.append(f"process pool: {type(e).__name__}: {e}"[:200])
        print(f"kipr report: rasterised {len(self._png)}/{len(todo)} image(s) with {workers} worker processes"
              + (f"; {len(failed)} left to render serially: {failed[0]}" if failed else ""), file=sys.stderr)

    def svg_path(self, rel, slug: str) -> Path | None:
        p = confined_file(self.out, rel, slug)
        if not p or p.suffix.lower() != ".svg" or p.stat().st_size > MAX_SVG_BYTES:
            return None
        return p

    def raster(self, rel, slug, width: int, crop=None):
        """RGBA PIL image of the SVG at `width` px across (the crop box in viewBox units if given)."""
        key = (rel, width, crop)
        if key in self._cache:
            return self._cache[key]
        img = None
        p = self.svg_path(rel, slug)
        if p and self.can_raster and width > 0:
            try:
                png = self._png.pop(key, None) or render_png(str(p), width, crop)
                img = Image.open(io.BytesIO(png)).convert("RGBA")
            except Exception as e:  # noqa: BLE001 - a broken export must not break the report
                self.failed.append(f"{rel}: {type(e).__name__}")
                img = None
        self._cache[key] = img
        return img

    def px_per_unit(self, rel, slug, width: int):
        """(x0, y0, px per viewBox unit) of an SVG rasterised `width` px across, or None."""
        p = self.svg_path(rel, slug) if rel else None
        vb = view_box(p.read_bytes()[:4096]) if p else None
        return (vb[0], vb[1], width / vb[2]) if vb else None

    @staticmethod
    def wash(img, quiet, holes, frame, keep: float = 0.18):
        """Fade `img` (a diff) inside the `quiet` boxes [x, y, w, h] but outside `holes` (viewBox units,
        `frame` from px_per_unit) to `keep` of its opacity: the schematic's moved items."""
        if img is None or not quiet or frame is None:
            return img
        x0, y0, k = frame
        mask = Image.new("L", img.size, 0)
        g = ImageDraw.Draw(mask)
        for boxes, fill in ((quiet, 255), (holes, 0)):
            for b in boxes:
                g.rectangle([(b[0] - x0) * k, (b[1] - y0) * k, (b[0] + b[2] - x0) * k, (b[1] + b[3] - y0) * k], fill=fill)
        a = img.getchannel("A")
        img = img.copy()
        img.putalpha(Image.composite(a.point(lambda v: int(v * keep)), a, mask))
        return img

    def diff(self, base, head, mode: str):
        """Coloured ink diff of two same-size RGBA images (either may be None)."""
        ref = base or head
        if ref is None:
            return None
        blank = Image.new("RGBA", ref.size, (0, 0, 0, 0))
        b = ink(base or blank, mode)
        h = ink(head or blank, mode)
        if b.size != h.size:
            h = h.resize(b.size)
        grow = ImageFilter.MaxFilter(3)
        removed = ImageChops.subtract(b, h.filter(grow))
        added = ImageChops.subtract(h, b.filter(grow))
        common = ImageChops.subtract(ImageChops.subtract(ImageChops.lighter(b, h), removed), added)
        out = Image.new("RGBA", b.size, (255, 255, 255, 0))
        for mask, color in ((common, DIFF["common"]), (removed, DIFF["removed"]), (added, DIFF["added"])):
            out.paste(Image.new("RGBA", b.size, color), (0, 0), mask)
        return out


def view_box(data: bytes):
    m = re.search(rb'viewBox\s*=\s*["\']\s*(-?[\d.eE+-]+)[\s,]+(-?[\d.eE+-]+)[\s,]+([\d.eE+-]+)[\s,]+([\d.eE+-]+)', data[:4096])
    if not m:
        return None
    v = tuple(float(x) for x in m.groups())
    return v if v[2] > 0 and v[3] > 0 else None


def with_view_box(data: bytes, box) -> bytes:
    """The SVG with its root viewBox (and width/height) replaced by `box` = (x, y, w, h) in viewBox units."""
    m = re.search(rb"<svg\b[^>]*>", data)
    if not m:
        return data
    tag = m.group(0)
    x, y, w, h = box
    new = re.sub(rb'\sviewBox\s*=\s*("[^"]*"|\'[^\']*\')', f' viewBox="{x:.4f} {y:.4f} {w:.4f} {h:.4f}"'.encode(), tag, count=1)
    new = re.sub(rb'\swidth\s*=\s*("[^"]*"|\'[^\']*\')', f' width="{w:.4f}mm"'.encode(), new, count=1)
    new = re.sub(rb'\sheight\s*=\s*("[^"]*"|\'[^\']*\')', f' height="{h:.4f}mm"'.encode(), new, count=1)
    return data[:m.start()] + new + data[m.end():]


def ink(img, mode: str):
    """'L' mask, 255 where the pixel is ink ('ink': dark on paper; 'alpha': any opaque pixel)."""
    a = img.getchannel("A").point(lambda v: 255 if v > 40 else 0)
    if mode == "alpha":
        return a
    over_white = Image.alpha_composite(Image.new("RGBA", img.size, (255, 255, 255, 255)), img).convert("L")
    dark = over_white.point(lambda v: 255 if v < 235 else 0)
    return ImageChops.multiply(a, dark)


def png_uri(img, background=None) -> str | None:
    if img is None:
        return None
    if background:
        img = Image.alpha_composite(Image.new("RGBA", img.size, background), img)
    buf = io.BytesIO()
    q = img.convert("RGBA").quantize(colors=64, method=Image.Quantize.FASTOCTREE)
    q.save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def svg_uri(p: Path | None) -> str | None:
    """Fallback without Pillow/cairosvg: the export itself as an <img> data URI (never inline markup)."""
    if not p or p.stat().st_size > 3 * MB:
        return None
    return "data:image/svg+xml;base64," + base64.b64encode(p.read_bytes()).decode("ascii")


def img_tag(uri, alt: str) -> str:
    if not uri:
        return f'<div class="noimg">{esc(alt)}: no image</div>'
    return f'<img src="{uri}" alt="{esc(alt)}" loading="lazy">'


# --------------------------------------------------------------------------- sections

def status_badge(s) -> str:
    s = str(s or "")
    cls = re.sub(r"[^a-z]", "", s.lower())
    return f'<span class="b s-{cls}">{esc(s or "?")}</span>' if s else ""


def table(headers, rows, cls="") -> str:
    if not rows:
        return '<p class="muted">None.</p>'
    more = ""
    if len(rows) > MAX_ROWS:
        more = f'<p class="muted">First {MAX_ROWS} of {len(rows)} rows shown.</p>'
        rows = rows[:MAX_ROWS]
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="tw"><table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>{more}'


def news(row) -> str:
    """One difference of a say (kipr.project.say): what, before and after."""
    of, b, h = row
    pair = " → ".join(x for x in (f"<del>{esc(b)}</del>" if b else "", f"<ins>{esc(h)}</ins>" if h else "") if x)
    return " ".join(x for x in (f'<span class="muted">{esc(of)}</span>' if of else "", pair) if x)


def change_rows(changes) -> list:
    rows = []
    for c in lst(changes):
        c = d(c)
        bb = c.get("bbox_mm")
        where = ", ".join(f"{x:g}" for x in bb[:2]) if isinstance(bb, list) and len(bb) == 4 and all(num(x) is not None for x in bb) else ""
        kind = " ".join(str(x) for x in (c.get("kind"), c.get("feature")) if x)  # outline feature (panels): tabs | frame
        s = say.of_change(c)
        what = ", ".join(news(x) for x in s["is"])
        what += "".join(f'<div>{"−" if sign == "-" else "+"} <{"del" if sign == "-" else "ins"}>{esc(t)}</{"del" if sign == "-" else "ins"}></div>' for sign, t in s["lines"])
        if s["more_lines"]:
            what += f'<div class="muted">and {s["more_lines"]} more changed lines</div>'
        fields = "; ".join(f"{esc(k)}: {esc(b or '—')} → {esc(h or '—')}" for k, b, h in s["fields"])
        rows.append([esc(kind), esc(s["title"]), what, esc(c.get("layer") or ""), esc(s["note"]) if not fields else f'<span class="small">{fields}</span>', esc(where)])
    return rows


CHANGE_HEAD = ["Kind", "Item", "Change", "Layer", "Fields", "At (mm)"]


def triple(imgs: Images, slug, base_rel, head_rel, width, crop, mode, bg, alt, quiet=None) -> str:
    """Base, head and diff images. `quiet`: (boxes, holes) in viewBox units washed out of the diff."""
    if width <= 0:
        return ""
    if imgs.can_raster:
        b = imgs.raster(base_rel, slug, width, crop) if base_rel else None
        h = imgs.raster(head_rel, slug, width, crop) if head_rel else None
        if b is None and h is None:
            return '<p class="muted">No image (export missing or unreadable).</p>'
        if b is not None and h is not None and b.size != h.size:
            h = h.resize(b.size)
        diff = imgs.diff(b, h, mode)
        if quiet and quiet[0] and crop is None:
            diff = imgs.wash(diff, quiet[0], quiet[1], imgs.px_per_unit(base_rel or head_rel, slug, width))
        figs = [("base", png_uri(b, bg) if b else None), ("head", png_uri(h, bg) if h else None), ("diff", png_uri(diff, bg))]
    else:
        figs = [("base", svg_uri(imgs.svg_path(base_rel, slug)) if base_rel else None),
                ("head", svg_uri(imgs.svg_path(head_rel, slug)) if head_rel else None)]
    return '<div class="trio">' + "".join(
        f'<figure><figcaption>{esc(n)}</figcaption>{img_tag(u, f"{alt} {n}")}</figure>' for n, u in figs) + "</div>"


def schematic_section(imgs, slug, sch, width) -> str:
    sheets = [d(s) for s in lst(d(sch).get("sheets"))]
    if not sheets:
        return ""
    out = ['<h3>Schematic</h3>']
    unchanged = [s for s in sheets if s.get("status") == "unchanged"]
    moved_only = [s for s in sheets if s.get("moved_only") and s.get("status") != "unchanged"]
    for s in sheets:
        if s.get("status") == "unchanged" or s in moved_only:
            continue
        out.append(f'<h4>{esc(s.get("title") or s.get("id"))} <span class="muted">{esc(s.get("file") or "")}</span> {status_badge(s.get("status"))}</h4>')
        allc = [d(c) for c in lst(s.get("changes"))]
        real = [c for c in allc if not c.get("minor") and not c.get("move_only")]
        out.append(table(CHANGE_HEAD, change_rows(real)))
        moved = [c for c in allc if c.get("move_only")]
        if moved:  # smart diff: only moved, same connections (kipr.project.classify): collapsed, faded in the diff
            out.append(f'<details class="minor"><summary><span class="b s-minor">moved</span> {len(moved)} moved, same connections</summary>'
                       + table(CHANGE_HEAD, change_rows(moved)) + "</details>")
        smin = [c for c in allc if c.get("minor")]
        if smin:  # fields that don't name the part, sim flags, hidden-field edits: one collapsed block
            out.append(f'<details class="minor"><summary><span class="b s-minor">minor</span> {len(smin)} minor change(s)</summary>'
                       + table(CHANGE_HEAD, change_rows(smin)) + "</details>")
        box = lambda c, k="bbox_mm": c.get(k) if isinstance(c.get(k), list) and len(c[k]) == 4 else None  # noqa: E731

        def parts(c):  # what to fade: each rerouted item, a moved item's old and new place
            ps = [b for b in lst(c.get("parts_mm")) if isinstance(b, list) and len(b) == 4] or \
                [b for b in (box(c, "base_bbox_mm"), box(c, "head_bbox_mm")) if b]
            return ps or [b for b in [box(c)] if b]

        holes = [[b[0] - 1, b[1] - 1, b[2] + 2, b[3] + 2] for b in (box(c) for c in real) if b]
        out.append(triple(imgs, slug, s.get("base"), s.get("head"), width, None, "ink", (245, 244, 239, 255), f"sheet {s.get('id')}",
                          quiet=([b for c in moved for b in parts(c)], holes)))
    for s in moved_only:  # smart diff: nothing but moved items (same connections): one collapsed line each
        moved = [d(c) for c in lst(s.get("changes")) if d(c).get("move_only")]
        out.append(f'<details class="minor"><summary><span class="b s-minor">moved</span> {esc(s.get("title") or s.get("id"))}: '
                   f'{len(moved)} moved, same connections</summary>' + table(CHANGE_HEAD, change_rows([d(c) for c in lst(s.get("changes"))]))
                   + "</details>")
    if unchanged:
        out.append(f'<p class="muted">Unchanged sheets: {esc(", ".join(str(s.get("title") or s.get("id")) for s in unchanged))}</p>')
    return "\n".join(out)


def board_crop(pcb):
    """The board's box plus a margin in KiCad mm (x, y, w, h), or None."""
    b = d(d(pcb).get("board"))
    o, s = b.get("origin_mm"), b.get("size_mm")
    if isinstance(o, list) and isinstance(s, list) and len(o) == 2 and len(s) == 2 and all(num(x) is not None for x in o + s):
        m = max(2.0, max(s) * 0.03)
        return (o[0] - m, o[1] - m, s[0] + 2 * m, s[1] + 2 * m)
    return None


def layer_crop(pcb, layer):
    """Crop for one layer's images: the board box, grown to the layer's own extent_mm (+2 mm) for the
    documentation layers (fab notes and drawings often sit outside the board)."""
    crop = board_crop(pcb)
    e = d(layer).get("extent_mm")
    if crop is None or not (isinstance(e, list) and len(e) == 4 and all(num(x) is not None for x in e)):
        return crop
    x0, y0 = min(crop[0], e[0] - 2), min(crop[1], e[1] - 2)
    x1, y1 = max(crop[0] + crop[2], e[0] + e[2] + 2), max(crop[1] + crop[3], e[1] + e[3] + 2)
    return (x0, y0, x1 - x0, y1 - y0)


def changed_layers(pcb) -> list:
    layers = [d(l) for l in lst(d(pcb).get("layers"))]
    return [l for l in layers if l.get("status") not in (None, "unchanged") and l.get("kind") != "drill"]


def changed_sheets(sch) -> list:
    return [s for s in (d(x) for x in lst(d(sch).get("sheets"))) if s.get("status") != "unchanged"]


def wanted_images(projects, width_sheet: int, width_layer: int) -> list:
    """Every (rel, slug, width, crop) raster the sections below will ask for."""
    out = []
    for p in projects:
        slug = p["slug"]
        if width_sheet > 0:
            for s in changed_sheets(p.get("schematic")):
                out += [(s.get("base"), slug, width_sheet, None), (s.get("head"), slug, width_sheet, None)]
        if width_layer > 0:
            for l in changed_layers(p.get("pcb")):
                crop = layer_crop(p.get("pcb"), l)
                out += [(d(l.get(side)).get("svg"), slug, width_layer, crop) for side in ("base", "head")]
    return out


def missing_models_note(p3d) -> str:
    """Head's parts whose 3D model file doesn't exist, all of them (see kipr.project.models)."""
    out = []
    for m in (d(x) for x in lst(d(d(d(p3d).get("models")).get("head")).get("missing_models"))):
        refs = [str(r) for r in lst(m.get("refs"))]
        if refs:
            out.append(f"<li>{esc(', '.join(refs))}: <code>{esc(m.get('path'))}</code>"
                       f"{' (also on base)' if m.get('also_on_base') is True else ''}</li>")
    return f'<div class="note"><b>3D model missing</b><ul>{"".join(out)}</ul></div>' if out else ""


def model_note(p3d) -> str:
    """Which 3D model paths the export swapped for the other format (see kipr.project.models)."""
    out = []
    for side, m in d(d(p3d).get("models")).items():
        subs = [d(x) for x in lst(d(m).get("substitutions"))]
        if not subs:
            continue
        exts = sorted({f"{Path(str(x.get('from'))).suffix.lower()} → {Path(str(x.get('to'))).suffix.lower()}" for x in subs})
        refs = sorted({str(r) for x in subs for r in lst(x.get("refs"))})
        out.append(f"<li>{esc(side)}: {len(subs)} model path(s) not found, exported with the other format "
                   f"({esc(', '.join(exts))}); parts: {esc(', '.join(refs[:40]))}{' …' if len(refs) > 40 else ''}</li>")
    if not out:
        return ""
    return ('<details class="minor"><summary>3D export: model format fallbacks</summary><ul>' + "".join(out)
            + '</ul><p class="muted">Only the 3D export used the substituted paths; the diffs compare the files as committed.</p></details>')


GROUPS = {"routing": "track / via changes", "properties": "footprints with field / attribute changes only (see the BOM)"}


def minor_blocks(minor) -> list:
    """Minor footprint changes (3D model format / library name only), one collapsed <details> per kind."""
    groups: dict = {}
    for c in minor:
        c = d(c)
        groups.setdefault(str(c.get("detail") or c.get("what") or "minor"), []).append(str(c.get("ref") or "?"))
    out = []
    for label, refs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        out.append(f'<details class="minor"><summary><span class="b s-minor">minor</span> {len(refs)} part{"s" if len(refs) != 1 else ""}: '
                   f'{esc(label)}</summary><p class="muted">{esc(", ".join(refs))}</p></details>')
    return out


def pcb_section(imgs, slug, pcb, width) -> str:
    pcb = d(pcb)
    if not pcb:
        return ""
    allc = [d(c) for c in lst(pcb.get("changes"))]
    out = ['<h3>Layout</h3>', table(CHANGE_HEAD, change_rows([c for c in allc if not c.get("minor") and c.get("group") not in GROUPS]))]
    for group, title in GROUPS.items():  # bulky, low-signal changes: collapsed tables
        rows = [c for c in allc if c.get("group") == group and not c.get("minor")]
        if rows:
            out.append(f'<details class="minor"><summary><span class="b s-minor">{esc(group)}</span> {len(rows)} {esc(title)}</summary>'
                       + table(CHANGE_HEAD, change_rows(rows)) + "</details>")
    out += minor_blocks([c for c in allc if c.get("minor")])
    changed = changed_layers(pcb)
    if changed and width > 0:
        for l in changed:
            out.append(f'<h4>{esc(l.get("id"))} {status_badge(l.get("status"))}</h4>')
            out.append(triple(imgs, slug, d(l.get("base")).get("svg"), d(l.get("head")).get("svg"), width, layer_crop(pcb, l), "alpha",
                              (14, 17, 22, 255), f"layer {l.get('id')}"))
    elif changed:
        out.append(f'<p class="muted">Changed layers: {esc(", ".join(str(l.get("id")) for l in changed))}</p>')
    return "\n".join(out)


def bom_section(bom) -> str:
    allrows = [d(r) for r in lst(d(bom).get("rows")) if d(r).get("status") not in (None, "unchanged")]
    rows = [r for r in allrows if not r.get("minor")]
    minor = [r for r in allrows if r.get("minor")]
    if not bom:
        return ""
    def delta(r, k, words=lambda v: v):
        b, h = d(r.get("base")), d(r.get("head"))
        b, h = [("" if words(x.get(k)) in (None, "~") else str(words(x.get(k)))) if x else "" for x in (b, h)]
        return esc(h) if b == h else news(["", b, h])

    trs = []
    for r in rows:
        refs = ", ".join(str(x) for x in lst(r.get("refs"))) or str(r.get("key") or "")
        both = bool(d(r.get("base")) and d(r.get("head")))
        dnp = delta(r, "dnp", lambda v: "DNP" if v is True else "populated" if both and d(r["base"]).get("dnp") != d(r["head"]).get("dnp") else "")
        trs.append([status_badge(r.get("status")), esc(refs), delta(r, "value"), dnp, delta(r, "mpn"), delta(r, "footprint"),
                    esc(", ".join(str(x) for x in lst(d(r.get("fields_changed")).get("significant"))))])
    out = "<h3>BOM changes</h3>" + table(["Status", "Ref", "Value", "DNP", "Part number", "Footprint", "Other fields"], trs)
    if minor:  # only fields that don't name the part (cost, description, ...): not counted
        keys = sorted({k for r in minor for k in lst(d(r.get("fields_changed")).get("minor"))})
        out += (f'<details class="minor"><summary><span class="b s-minor">minor</span> {len(minor)} row(s): '
                f'{esc(", ".join(keys) or "other fields")} only</summary><p class="muted">'
                f'{esc(", ".join(str(r.get("key")) for r in minor))}</p></details>')
    return out


def netlist_section(nl) -> str:
    if not nl:
        return ""
    trs = [[status_badge(c.get("status")), f"<code>{esc(c.get('net'))}</code>" + (f' <span class="muted">was {esc(c.get("renamed_from"))}</span>' if c.get("renamed_from") else ""),
            esc(", ".join(str(x) for x in lst(c.get("added")))), esc(", ".join(str(x) for x in lst(c.get("removed"))))]
           for c in (d(x) for x in lst(d(nl).get("changes")))]
    return "<h3>Netlist changes</h3>" + table(["Status", "Net", "Pins added", "Pins removed"], trs)


def finding_rows(items, state: str) -> list:
    rows = []
    for v in (d(x) for x in lst(items)):
        pos = v.get("pos_mm")
        at = ", ".join(f"{x:g}" for x in pos) if isinstance(pos, list) and len(pos) == 2 and all(num(x) is not None for x in pos) else ""
        faces = [f for f in lst(v.get("font_dependent")) if isinstance(f, str)]
        fd = (f' <span class="b s-modified" title="text in a font that was not available ({esc(", ".join(faces))})">'
              'font-dependent</span>') if faces else ""
        rows.append([status_badge(state), esc(v.get("severity")), f"<code>{esc(v.get('type'))}</code>{fd}", esc(v.get("description")) + (f'<div class="muted">{esc(why_text(v)).capitalize()}: {esc(v.get("was"))}</div>' if v.get("was") else ""),
                     esc("; ".join(str(x) for x in lst(v.get("items")))), esc(" ".join(str(x) for x in (at, v.get("sheet") or v.get("layer") or v.get("side")) if x))])
    return rows


def checks_section(checks) -> str:
    out = []
    head = ["", "Severity", "Type", "Description", "Items", "Where"]
    for kind, label in (("drc", "DRC"), ("erc", "ERC")):
        c = d(d(checks).get(kind))
        if not c:
            continue
        if c.get("compared") is False:  # nobody knows which are new
            out.append(f'<h3>{label} <span class="muted">{esc(fmt(c.get("head_count")))} findings, new or old not known: base has no {label} result</span></h3>'
                       + table(head, finding_rows(c.get("unsorted"), "unknown")))
            continue
        out.append(f"<h3>{label} <span class=\"muted\">{esc(fmt(c.get('base_count')))} → {esc(fmt(c.get('head_count')))}</span></h3>"
                   + table(head, finding_rows(c.get("new"), "new") + finding_rows(c.get("fixed"), "fixed")))
        old = finding_rows(c.get("existing"), "existing")
        n = max(len(old), (num(c.get("head_count")) or 0) - len(lst(c.get("new"))))
        if n:
            out.append(f'<details class="minor"><summary>{n:g} existing finding{"" if n == 1 else "s"}</summary>'
                       + (table(head, old) if old else '<p class="muted">Not listed in this review.</p>') + "</details>")
    out.append(grid_section(d(checks).get("grid")))
    out.append(impedance_section(d(checks).get("impedance")))
    return "\n".join(out)


IMP_FLAGS = {"new_violation": ("new", "out of tolerance, new"), "violation": ("modified", "out of tolerance"), "worse_violation": ("new", "out of tolerance, worse"), "no_result": ("modified", "no result"), "unsorted_violation": ("modified", "out of tolerance"),
             "fixed": ("fixed", "back in tolerance"), "stackup_shift": ("modified", "stackup change"),
             "width_change": ("modified", "width/gap change"), "target_change": ("modified", "target changed")}

IMP_WHY = {"net": "out of tolerance, another net", "unsure": "out of tolerance, may not be new"}


def impedance_section(z) -> str:
    """checks.impedance: one row per class x layer, base -> head (field solver or closed-form estimates)."""
    z = d(z)
    if not z:
        return ""
    c = d(z.get("count"))
    how = ("field solver (boarddd {v}, 2D quasi-static, with its error estimate" if z.get("solver") == "field" else
           "closed-form estimate (boarddd {v}, quasi-static, about ±2 % at best").format(v=esc(fmt(z.get("boarddd"))))
    head = (f'<h3>Impedance <span class="muted">{how}; fab tolerance is ±10 %): {esc(fmt(num(c.get("violations")) or 0))} of '
            f'{esc(fmt(num(c.get("rows")) or 0))} out of tolerance</span></h3>'
            + (f'<p class="muted">{esc(z.get("solver_note"))}</p>' if z.get("solver_note") else "")
            + '<p class="muted small">Every track width (and pair gap) is evaluated and weighted by its length; launch stubs '
              '(another width ending on a pad), pair breakouts, short pieces and covered tracks are left out. Width, Z and '
              'deviation are the longest-routed width’s; “out” is the controlled length out of tolerance.</p>')
    rows = [d(r) for r in lst(z.get("rows"))]
    if not rows:
        return head + '<p class="muted">No net class has an impedance target.</p>'

    def f(v, nd=1):
        v = num(v)
        return "–" if v is None else f"{v:.{nd}f}"

    def geo(sd):
        if not sd:
            return "–"
        g = f'{f(sd.get("width"), 3)}'
        if num(sd.get("gap")) is not None:
            g += f' / {f(sd.get("gap"), 3)}'
        if num(sd.get("coplanar_gap")) is not None:
            g += f' ⟂{f(sd.get("coplanar_gap"), 3)}'
        return g

    trs = []
    for r in rows:
        t, b, h = d(r.get("target")), d(r.get("base")), d(r.get("head"))
        side = h or b
        flags = "".join(f' <span class="b s-{IMP_FLAGS[x][0]}">{esc(IMP_WHY.get(str(r.get("why")), "out of tolerance, worse") if x == "worse_violation" else IMP_FLAGS[x][1])}</span>'
                        for x in lst(r.get("flags")) if x in IMP_FLAGS)
        if num(r.get("shift_pct")) is not None:
            flags += f' <span class="muted">stackup alone {num(r.get("shift_pct")):+.1f} %</span>'
        notes = [str(x) for x in lst(side.get("validity")) + lst(side.get("notes"))]
        segs = [d(x) for x in lst(side.get("segments")) if d(x)]
        if len(segs) > 1:
            notes.insert(0, "widths: " + ", ".join(
                f'{f(x.get("width"), 3)}' + (f'/{f(x.get("gap"), 3)}' if num(x.get("gap")) is not None else "")
                + f' × {f(x.get("length_mm"))} mm → {f(x.get("Z"))} Ω' for x in segs))
        exc = [d(x) for x in lst(side.get("excluded")) if d(x)]
        if exc:
            notes.append("left out: " + ", ".join(f'{f(x.get("width"), 3)} × {f(x.get("length_mm"))} mm {x.get("reason")}' for x in exc))
        if num(side.get("error_pct")) is not None:
            notes.append(f'field solver error estimate ±{num(side.get("error_pct")):.2f} %'
                         + (f', closed form {f(side.get("Z_closedform"))} Ω' if num(side.get("Z_closedform")) is not None else ""))
        if side.get("error"):
            notes.insert(0, f"no Z: {side.get('error')}")
        sev = {"bad": "new", "warn": "modified"}.get(str(r.get("severity")), "unchanged")
        zt = f'{esc(f(t.get("target"), 0))} ±{esc(f(t.get("tolerance_pct"), 0))} %' + (
            ' <span class="muted">(default)</span>' if t.get("tolerance_default") else "")
        trs.append([f'<span class="b s-{sev}">{esc(r.get("severity"))}</span>',
                    f'<code>{esc(r.get("class"))}</code> <span class="muted">{esc(t.get("kind"))}</span>',
                    esc(r.get("layer")), f'{esc(side.get("structure"))} <span class="muted">{esc(side.get("model"))}</span>',
                    (f"{geo(b)} → {geo(h)}" if b and h and geo(b) != geo(h) else geo(h or b)),
                    (f'{f(b.get("Z"))} → {f(h.get("Z"))}' if b and h and f(b.get("Z")) != f(h.get("Z")) else f((h or b).get("Z"))), zt,
                    (f'{num(h.get("deviation_pct")):+.1f} %' if num(h.get("deviation_pct")) is not None else "–"),
                    (f'{f(h.get("length_out_mm"))} / {f(h.get("length_mm"))}' if num(h.get("length_out_mm")) is not None else "–"),
                    flags.strip() + (f'<br><span class="muted small">{esc("; ".join(notes))}</span>' if notes else "")])
    sc = [d(x) for x in lst(z.get("stackup_changes"))]
    stack = ""
    if sc:
        stack = ('<p class="muted">Stackup changes: ' + esc("; ".join(
            f'{x.get("layer")} {x.get("field")} {fmt(x.get("base"))} → {fmt(x.get("head"))}' for x in sc)) + "</p>")
    return (head + table(["", "Class", "Layer", "Structure", "Width / gap mm (base → head)", "Z Ω (base → head)", "Target",
                          "Deviation", "Out / controlled mm", "Flags, notes"], trs) + stack)


def grid_section(g) -> str:
    """checks.grid: schematic items off the connection grid, one table per sheet."""
    g = d(g)
    if not g:
        return ""
    mil = num(g.get("grid_mil"))
    scope = "added or moved items" if g.get("mode") == "changed" else "all items"
    head = (f'<h3>Schematic grid <span class="muted">{esc(fmt(mil))} mil, {esc(scope)}: '
            f'{esc(fmt(num(g.get("count")) or 0))} off grid</span></h3>')
    items = [d(f) for f in lst(g.get("items"))]
    if not items:
        return head + '<p class="muted">Everything checked is on the grid.</p>'
    out = [head]
    for sheet in dict.fromkeys(str(f.get("sheet") or "") for f in items):
        rows = []
        for f in (f for f in items if str(f.get("sheet") or "") == sheet):
            pos = f.get("pos_mm")
            at = ", ".join(f"{x:g}" for x in pos) if isinstance(pos, list) and len(pos) == 2 and all(num(x) is not None for x in pos) else ""
            line = f.get("line") if isinstance(f.get("line"), int) else None
            where = esc(f"{f.get('file') or ''}" + (f":{line}" if line else ""))
            rows.append([status_badge(f.get("change")), esc(str(f.get("kind") or "").replace("_", " ")),
                         f"<code>{esc(f.get('ref') or f.get('text') or '')}</code>", esc(f.get("detail")), esc(at), where])
        out.append(f"<h4>{esc(sheet)}</h4>" + table(["", "Kind", "Item", "Detail", "At (mm)", "File"], rows))
    return "\n".join(out)


def kind_mark(p) -> str:
    """▦ before a panel's name, ▭ before a board without a schematic (with a tooltip)."""
    if p.get("kind") == "panel":
        return f'<span title="{esc(panel_text(p))}">▦</span> '
    if p.get("kind") == "board":
        return '<span title="board without a schematic">▭</span> '
    return ""


def panel_text(p) -> str:
    """"panel: 4 × pic_programmer/pic_programmer.kicad_pcb · kikit.json · 8 fiducials, 4 tooling holes, 112 mousebites"."""
    pn = d(p.get("panel"))
    srcs = ", ".join(f"{fmt(num(s.get('copies')))} × {s.get('path')}" for s in (d(x) for x in lst(pn.get("sources"))) if s.get("path"))
    feats = ", ".join(f"{num(pn.get(k))} {w}{'s' if num(pn.get(k)) != 1 else ''}"
                      for k, w in (("fiducials", "fiducial"), ("tooling", "tooling hole"), ("mousebites", "mousebite")) if num(pn.get(k)))
    cfg = str(pn.get("config") or "").rsplit("/", 1)[-1]
    return " · ".join(x for x in ("panel" + (f": {srcs}" if srcs else ""), cfg, feats) if x)


def summary_row(p) -> list:
    s = d(p.get("summary"))
    c = d(s.get("components"))
    n = lambda v: esc(fmt(num(v))) if num(v) is not None else ""  # noqa: E731
    return [kind_mark(p) + f'<a href="#p-{esc(p["slug"])}">{esc(p.get("name") or p["slug"])}</a>', status_badge(p.get("status")),
            n(s.get("sheets_changed")) + (f' <span class="muted" title="sheets with moved items only (same connections)">+{esc(fmt(num(s.get("sheets_moved"))))} moved</span>'
                                          if num(s.get("sheets_moved")) else ""), n(s.get("layers_changed")), n(c.get("added")), n(c.get("removed")), n(c.get("moved")),
            n(c.get("changed")) + (f' <span class="muted">+{esc(fmt(num(c.get("minor"))))} minor</span>' if num(c.get("minor")) else ""),
            n(s.get("nets_changed")), n(d(s.get("erc")).get("new")), n(d(s.get("drc")).get("new")), n(d(s.get("grid")).get("count")),
            (f'{n(d(s.get("impedance")).get("violations"))} / {n(d(s.get("impedance")).get("rows"))}' if d(s.get("impedance")) else "")]


CSS = """
:root{color-scheme:light dark;--bg:#f6f7f9;--panel:#fff;--text:#1c2026;--muted:#667085;--border:#d9dde3;--accent:#2463d6;
--add:#1a7f37;--add-bg:#dafbe1;--del:#cf222e;--del-bg:#ffebe9;--chg-bg:#fff4c2;--warn:#9a6700}
@media (prefers-color-scheme:dark){:root{--bg:#111418;--panel:#191d23;--text:#e3e7ec;--muted:#8b949e;--border:#30363d;--accent:#6ea8fe;
--add:#56d364;--add-bg:#12301b;--del:#ff7b72;--del-bg:#3d1618;--chg-bg:#3a3212;--warn:#e3b341}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1500px;margin:0 auto;padding:16px}a{color:var(--accent)}code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.92em}
h1{font-size:20px;margin:0 0 4px}h2{font-size:18px;margin:0 0 8px}h3{font-size:15px;margin:18px 0 6px}h4{font-size:14px;margin:14px 0 6px}
.muted{color:var(--muted)}.small{font-size:12px}.card{background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:12px 16px;margin:14px 0}
.note{background:var(--chg-bg);padding:6px 10px;border-radius:6px}.tw{overflow-x:auto}
del{color:var(--del)}ins{color:var(--add);text-decoration:none}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:3px 8px;border-bottom:1px solid var(--border);vertical-align:top}
th{color:var(--muted);font-size:12px}.b{display:inline-block;padding:0 7px;border-radius:10px;font-size:11px;font-weight:600;line-height:18px}
.s-added,.s-fixed{background:var(--add-bg);color:var(--add)}.s-removed,.s-deleted,.s-new{background:var(--del-bg);color:var(--del)}
.s-modified,.s-changed,.s-moved,.s-rotated,.s-renamed{background:var(--chg-bg);color:var(--warn)}.s-unchanged,.s-minor{color:var(--muted);border:1px solid var(--border)}details.minor{margin:6px 0}details.minor summary{cursor:pointer}
.trio{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:8px}figure{margin:0}figcaption{font-size:12px;font-weight:600;color:var(--muted)}
.trio img{width:100%;height:auto;border:1px solid var(--border);border-radius:6px;display:block}.noimg{padding:20px;border:1px dashed var(--border);color:var(--muted);text-align:center}
.legend span{margin-right:14px;font-size:12px}.k{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:-1px}
"""


def font_warning(review) -> str:
    """Plain-text warning for fonts.missing ("" when none)."""
    faces = [f for f in lst(d(d(review).get("fonts")).get("missing")) if isinstance(f, str) and f][:20]
    if not faces:
        return ""
    one = len(faces) == 1
    names = ", ".join(f"'{f}'" for f in faces)
    return (f"Font{'' if one else 's'} {names} {'is' if one else 'are'} not available in CI; "
            f"KiCad substituted {'it' if one else 'them'}, so silkscreen text sizes and text-dependent DRC results "
            "(silk_edge_clearance, silk_overlap, text clearance…) may differ from the designer's machine. DRC violations "
            "involving that text are marked font-dependent.")


def build(out: Path, width_sheet: int, width_layer: int, note: str | None) -> tuple[str, Images]:
    review = load_json(out / "project-review.json")
    imgs = Images(out)
    if not isinstance(review, dict):
        return (f"<!doctype html><meta charset=utf-8><title>Project review</title><style>{CSS}</style>"
                "<main><h1>Project review</h1><p>No readable project-review.json.</p></main>"), imgs
    projects = [p for p in (d(x) for x in lst(review.get("projects"))) if isinstance(p.get("slug"), str) and SLUG_RE.match(p["slug"])]
    repo = https_url(d(review.get("repo")).get("url"))

    def side(s):
        s = d(s)
        sha = sha_ok(s.get("sha"))
        label = esc(s.get("short") or (sha or "?")[:8])
        link = f'<a href="{esc(repo)}/commit/{esc(sha)}"><code>{label}</code></a>' if repo and sha else f"<code>{label}</code>"
        return f"{esc(s.get('ref') or '')} {link}"

    imgs.prefetch(wanted_images(projects, width_sheet, width_layer))
    tool = d(review.get("tool"))
    parts = [f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width, initial-scale=1'>"
             f"<meta http-equiv=Content-Security-Policy content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
             f"<meta name=referrer content=no-referrer><title>Project review</title><style>{CSS}</style></head><body><main>",
             f"<h1>Project review</h1><p>{f'<a href={chr(34)}{esc(repo)}{chr(34)}>{esc(repo)}</a> · ' if repo else ''}"
             f"{side(review.get('base'))} → {side(review.get('head'))} · {esc(tool.get('name') or 'kipr')} {esc(tool.get('version') or '')}"
             f"{' · KiCad ' + esc(tool.get('kicad')) if tool.get('kicad') else ''} · generated {esc(_dt.datetime.now(_dt.timezone.utc).strftime('%Y-%m-%d %H:%M UTC'))}</p>"]
    if note:
        parts.append(f'<p class="note">{esc(note)}.</p>')
    fw = font_warning(review)
    if fw:
        parts.append(f'<p class="note"><b>Fonts:</b> {esc(fw)}</p>')
    if not imgs.can_raster:
        parts.append('<p class="note">Pillow and cairosvg are not installed: the SVG exports are shown as they are, without diff images.</p>')
    parts.append('<p class="legend"><span><i class="k" style="background:rgb(225,40,40)"></i>removed (base only)</span>'
                 '<span><i class="k" style="background:rgb(30,175,70)"></i>added (head only)</span>'
                 '<span><i class="k" style="background:rgba(110,110,110,.6)"></i>unchanged</span></p>')
    parts.append('<section class="card"><h2>Projects</h2>' + table(
        ["Project", "Status", "Sheets", "Layers", "Comp. +", "Comp. −", "Moved", "Changed", "Nets", "ERC new", "DRC new", "Off grid", "Z out / checked"],
        [summary_row(p) for p in projects]) + "</section>")
    for p in projects:
        slug = p["slug"]
        errs = "".join(f"<li>{esc(e)}</li>" for e in lst(p.get("errors")) if isinstance(e, str))
        parts.append(f'<section class="card" id="p-{esc(slug)}"><h2>{kind_mark(p)}{esc(p.get("name") or slug)} {status_badge(p.get("status"))} '
                     f'<span class="muted">{esc(p.get("path") or "")}</span></h2>'
                     + (f'<p class="muted">{esc(panel_text(p))}</p>' if p.get("kind") == "panel" else "")
                     + (f'<details class="note"><summary>Export problems</summary><ul>{errs}</ul></details>' if errs else ""))
        parts.append(schematic_section(imgs, slug, p.get("schematic"), width_sheet))
        parts.append(pcb_section(imgs, slug, p.get("pcb"), width_layer))
        parts.append(missing_models_note(p.get("pcba3d")))
        parts.append(model_note(p.get("pcba3d")))
        parts.append(bom_section(p.get("bom")))
        parts.append(netlist_section(p.get("netlist")))
        parts.append(checks_section(p.get("checks")))
        parts.append("</section>")
    if imgs.failed:
        parts.append(f'<p class="muted">Could not rasterise: {esc(", ".join(imgs.failed[:20]))}</p>')
    parts.append("<p class='muted'>Interactive version: open index.html in this folder (or run python3 serve.py).</p></main></body></html>")
    return "\n".join(parts), imgs


def make_report(out, output=None, max_mb: float = 25.0) -> Path:
    out = Path(out)
    output = Path(output) if output else out / "project-review.html"
    page = ""
    for width_sheet, width_layer, note in LEVELS:
        page, _ = build(out, width_sheet, width_layer, note)
        if len(page.encode("utf-8")) <= max_mb * MB:
            break
    output.write_text(page, encoding="utf-8")
    return output


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, type=Path, help="the `kipr project` OUT dir")
    ap.add_argument("--output", type=Path, help="default: OUT/project-review.html")
    ap.add_argument("--max-mb", type=float, default=25.0)
    a = ap.parse_args(argv)
    try:
        path = make_report(a.out, a.output, a.max_mb)
    except OSError as e:
        print(f"kipr report: failed: {e}", file=sys.stderr)
        return 1
    print(f"kipr report: wrote {path} ({path.stat().st_size / MB:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
