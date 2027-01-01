"""What a layer draws differently although no listed change says so.

The change list must account for every difference. What is in the board's file is compared item by item (diff_pcb.py,
board.Other), but a plot can differ in more: a variable nobody knows the value of, a field of a part that is shown now, a
pad that another setting made larger. So each difference between the two plots of a layer (areas.py) is looked up among
the changes, and one counts as said only when that is certain:

- it is a listed part's own, by the reference in the plot; or an edge of a listed zone's fill;
- it runs along a listed track or drawing, or lies in a listed text, and nothing uncertain (`Said.doubt`) reaches there;
- the board's own setting makes it: a mask opening of a pad or via that has none of its own.

And each answers only for the layers it is known to draw on: a via for its copper, its drill file, and the side of the solder
mask that it leaves open.

What is left gets a line of its own, "Layer F.SilkS: also differs in 2 places". A line too many costs a look; a line that
is missing hides a change.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np

from boarddd.io.kicad.sexpr import Node, parse
from boarddd.io.kicad.pcb import arc_points, shape_points

from . import areas, board, geom
from .fingerprint import of

# differences of a footprint that its drawing does not show, or that are folded away as minor
NOT_DRAWN = {"model", "model_format", "attributes", "locked", "footprint_library", "fields_minor", "dnp"}
MASK = ("solder_mask", "pad_to_mask", "allow_soldermask")
NEAR = 0.03  # mm that a plot may be beside the item: rounding, an arc in pieces
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:e-?\d+)?")


@dataclass
class Shape:
    """Where a listed change draws: along lines, or in a box that is turned."""
    layers: set | None  # None: on any
    lines: np.ndarray | None = None  # [[x1, y1, x2, y2]]
    half: float = 0.0  # half their width
    box: tuple | None = None  # (x, y of the anchor, degrees, [x0, y0, x1, y1] around it)
    ref: str | None = None  # a part's

    def on(self, layer: str) -> bool:
        return self.layers is None or covers(self.layers, layer)

    def reach(self) -> tuple[float, float, float, float]:
        """A box around all of it."""
        if self.box is None:
            d, a = self.half + NEAR, self.lines.reshape(-1, 2)
            return (*(a.min(0) - d), *(a.max(0) + d))
        x, y, rot, (x0, y0, x1, y1) = self.box
        if not rot % 360:
            return x + x0, y + y0, x + x1, y + y1
        r = math.hypot(max(abs(x0), abs(x1)), max(abs(y0), abs(y1)))
        return x - r, y - r, x + r, y + r

    def holds(self, p: np.ndarray) -> np.ndarray:
        """Which of the points [n, k, 2] are all in it."""
        if self.box is not None:
            x, y, rot, (x0, y0, x1, y1) = self.box
            a = math.radians(-rot)  # back into the text's own frame; y runs down
            dx, dy = p[..., 0] - x, p[..., 1] - y
            u, v = dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a)
            return ((u >= x0) & (u <= x1) & (v >= y0) & (v <= y1)).all(1)
        out = np.ones(len(p), bool)
        for k in range(p.shape[1]):
            q = p[:, k]
            d = np.full(len(q), np.inf)
            for x1, y1, x2, y2 in self.lines:
                ex, ey = x2 - x1, y2 - y1
                t = np.clip(((q[:, 0] - x1) * ex + (q[:, 1] - y1) * ey) / max(ex * ex + ey * ey, 1e-18), 0, 1)
                d = np.minimum(d, np.hypot(q[:, 0] - x1 - t * ex, q[:, 1] - y1 - t * ey))
            out &= d <= self.half + NEAR
        return out


def covers(names, layer: str) -> bool:
    """Whether one of the names a file gives ("F.Cu", "*.Mask", "F&B.Cu") is this layer."""
    return layer in names or any(layer.endswith(n[1:]) for n in names if n[:2] == "*.") or any(layer in (f"F.{n[4:]}", f"B.{n[4:]}") for n in names if n[:4] == "F&B.")


def _lines(pts, closed=False) -> np.ndarray:
    pts = [*pts, pts[0]] if closed else list(pts)
    return np.array([[*a, *b] for a, b in zip(pts, pts[1:])] or [[*pts[0], *pts[0]]], float)


def _text(n: Node, text: str, layers, at=(0.0, 0.0), rot=0.0, ref=None) -> Shape | None:
    """Where a text stands, by its size and how it is justified."""
    if n.child("at") is None:
        pts = [tuple(c.nums()[:2]) for c in n.children() if c.name in ("start", "end")] + [tuple(c.nums()[:2]) for c in (n.child("pts") or Node()).children("xy")]
        if not pts:
            return None
        x0, y0, x1, y1 = geom.grow(geom.box_of(pts), 0.3)
        return Shape(layers, box=(*at, rot, [x0, y0, x1, y1]), ref=ref)
    x, y, a = (n.child("at").nums() + [0, 0, 0])[:3]
    dx, dy = geom.rotate(x, y, rot)
    eff = n.child("effects")
    font = eff.child("font") if eff is not None else None
    h, w = ((font.nums("size") if font is not None else None) or [1.0, 1.0])[:2]
    how = {str(v) for v in eff.child("justify").atoms()} if eff is not None and eff.child("justify") is not None else set()
    lines = text.split("\n")
    wide, tall = max(len(ln) for ln in lines) * abs(w) * 1.1 + abs(w) * 0.3, (len(lines) - 1) * abs(h) * 1.7 + abs(h) * 1.5
    right = "right" in how if "mirror" not in how else "left" in how
    left = "left" in how if "mirror" not in how else "right" in how
    m = 0.4 * abs(h)
    x0, x1 = (-m, wide) if left else (-wide, m) if right else (-wide / 2, wide / 2)
    y0, y1 = (-m, tall) if "top" in how else (-tall, m) if "bottom" in how else (-tall / 2, tall / 2)
    return Shape(layers, box=(at[0] + dx, at[1] + dy, a, [x0, y0, x1, y1]), ref=ref)


def _shapes(it) -> list[Shape]:
    """Where a listed track, via, drawing, text or table draws."""
    on = set(it.layers)
    if it.kind == "via" if not isinstance(it, board.Other) else False:
        return [Shape(getattr(it, "draws", on), box=(0, 0, 0, geom.grow(it.box, 0.15)))] if it.box else []  # its mask opening is larger
    if isinstance(it, board.Other):
        return [Shape(on, box=(0, 0, 0, geom.grow(it.box, 0.2)))] if it.box and it.name == "table" else []
    if it.kind == "track":
        v = [float(x) for x in _NUMBER.findall(it.key.split("]")[0])]
        rest = [float(x) for x in _NUMBER.findall(it.key.split("]")[1].split("/")[0])[:3]]
        if it.key.startswith("seg"):
            return [Shape(on, _lines([v[:2], v[2:4]]), rest[0] / 2)]
        return [Shape(on, _lines(arc_points(tuple(v[:2]), tuple(rest[:2]), tuple(v[2:4]))), rest[2] / 2 + NEAR)]
    n = parse(it.key)
    if it.kind == "text":
        return [x for x in (_text(n, it.text, on),) if x]
    wide = (n.child("stroke").num("width", 0) if n.child("stroke") is not None else n.num("width", 0)) / 2
    if n.name == "dimension":
        pts = [tuple(c.nums()[:2]) for c in (n.child("pts") or Node()).children("xy")]
        if len(pts) < 2:
            return []
        (ax, ay), (bx, by) = pts[:2]
        tall, turned = n.num("height", 0), int(n.num("orientation", 0))
        size = math.hypot(bx - ax, by - ay) or 1
        off = (0, tall) if n.value("type") == "orthogonal" and not turned else (tall, 0) if n.value("type") == "orthogonal" else (-(by - ay) / size * tall, (bx - ax) / size * tall)
        corner = [(ax + off[0], ay + off[1]), (bx + off[0], by + off[1]) if n.value("type") != "orthogonal" else ((bx, ay + tall) if not turned else (ax + tall, by))]
        lines = np.vstack([_lines([pts[0], corner[0], corner[1]]), _lines([pts[1], corner[1]])])
        return [Shape(on, lines, 1.5), *(x for t in n.children("gr_text") if (x := _text(t, str(t.arg(0, "")), on)))]
    kind = n.name[3:]
    if kind == "circle":
        c, e = (tuple(n.child(k).nums()[:2]) for k in ("center", "end"))
        r = math.dist(c, e)
        pts = [(c[0] + r * math.cos(t * math.pi / 90), c[1] + r * math.sin(t * math.pi / 90)) for t in range(180)]
        return [Shape(on, _lines(pts, True), wide + r * 0.0002)]
    pts = shape_points(n)
    if not pts:
        return []
    if kind == "curve":  # inside its control points
        return [Shape(on, box=(0, 0, 0, geom.grow(geom.box_of(pts), wide + NEAR)))]
    return [Shape(on, _lines(pts, kind in ("rect", "poly", "bbox")), wide + NEAR)]


def _part(f) -> list[Shape]:
    """What of a footprint the plots don't give its name to: its texts, its holes, a pad's openings."""
    n = board.node(f)
    out = []
    for c in n.children() if n is not None else []:
        if c.name in ("property", "fp_text", "fp_text_box") and not board._hidden(c):
            text = str(c.arg(0 if c.name == "fp_text_box" else 1, "")).replace("${REFERENCE}", f.ref).replace("${VALUE}", f.value)
            out.append(_text(c, text, {str(a) for a in (c.child("layer") or Node()).atoms()}, (f.x, f.y), f.rot, f.ref))
        elif c.name == "pad" and c.child("at") is not None:
            x, y = geom.rotate(*c.child("at").nums()[:2], f.rot)
            r = max(c.nums("size") or [0]) * 0.71 + 0.2
            on = {str(a) for a in (c.child("layers") or Node()).atoms()} | {{"thru_hole": "PTH", "np_thru_hole": "NPTH"}.get(str(c.arg(1, "")), "")}
            out.append(Shape(on, box=(f.x + x, f.y + y, 0, [-r, -r, r, r]), ref=f.ref))
    return [x for x in out if x]


class _Near:
    """Points, to be asked which of them are in a box."""

    def __init__(self, p: np.ndarray):
        self.order = np.argsort(p[:, 0], kind="stable")
        self.x, self.y = p[self.order, 0], p[self.order, 1]

    def within(self, x0, y0, x1, y1) -> np.ndarray:
        a, b = np.searchsorted(self.x, x0, "left"), np.searchsorted(self.x, x1, "right")
        y = self.y[a:b]
        return self.order[a:b][(y >= y0) & (y <= y1)]


class Said:
    """What the changes of a board are about, as far as it is drawn. `zones`: both boards' refill.Zones, or None.
    `boards`: both boards, for what may look different although nothing says so."""

    def __init__(self, changes: list[dict], zones, boards=()):
        self.refs: dict[str, set] = {}  # {a listed part: the layers it is on}
        self.shapes: list[Shape] = []
        self.setup: list[str] = []
        self.zones = [(z, uuid) for c in changes for z, uuid in zip(zones or (), c.get("_zone") or ()) if uuid in getattr(z, "blocks", ())]
        self._edges: dict = {}
        drawn = set()
        for c in changes:
            self.setup += c.get("_setup") or []
            items = c.get("_of") or []
            if c.get("minor") or not items:
                continue
            if c["kind"] in ("track", "via", "graphic", "text", "outline"):
                self.shapes += [x for it in items for x in _shapes(it)]
            elif c.get("whats") is None or set(c["whats"]) - NOT_DRAWN:  # a footprint, or a panel's fiducials and holes
                drawn.update(map(id, items))
                self.shapes += [x for f in items for x in _part(f)]
                if "·" not in (c.get("ref") or ""):  # else other copies have the same reference
                    for f in items:
                        if f.ref:
                            self.refs.setdefault(f.ref, set()).update(f.layers)
        self.doubt = _doubt(boards, drawn)
        # where the board's tenting decides, as the via says nothing of it
        self.plain = {m: {(round(v.box[0] + v.box[2], 2), round(v.box[1] + v.box[3], 2)) for b in boards for v in b.items if v.kind == "via" and v.box and not v.tented[m]}
                      for m in ("F.Mask", "B.Mask")} if self.setup else {}

    def edges(self, layer: str) -> set:
        if not self._edges:
            for z, uuid in self.zones:
                for ly, keys in z.edge_keys(uuid).items():
                    self._edges.setdefault(ly, set()).update(keys)
            self._edges.setdefault("", set())
        return self._edges.get(layer, set())

    def left(self, bits: list, layer: str, origin=(0.0, 0.0)) -> list:
        """The differences of a layer that no change is about for certain."""
        mask = layer.endswith(".Mask") and any(k.startswith(MASK) for k in self.setup)
        pads = mask or layer.endswith(".Paste") and any(k.startswith("pad_to_paste") for k in self.setup)
        vias = self.plain.get(layer, ()) if mask or "tenting" in self.setup else ()
        edges = self.edges(layer) if any(x.edge for x in bits) else ()
        mine = {r for r, on in self.refs.items() if covers(on, layer)}
        ox, oy = origin
        at = lambda x: (round(2 * (x.pts[0][0] + ox), 2), round(2 * (oy - x.pts[0][1]), 2))  # noqa: E731
        bits = [x for x in bits if not (x.parts & mine) and x.edge not in edges and not (pads and x.parts) and not (vias and x.kind == "flash" and not x.parts and at(x) in vias)]
        if not bits:
            return bits
        p = np.array([[(a[0] + ox, oy - a[1]), ((a[0] + b[0]) / 2 + ox, oy - (a[1] + b[1]) / 2), (b[0] + ox, oy - b[1])] for a, b in ((x.pts[0], x.pts[-1]) for x in bits)], float)
        doubt = np.array([b for layers, b in self.doubt if layers is None or covers(layers, layer)], float).reshape(-1, 4)
        near = _Near(p.reshape(-1, 2))  # three points of each
        sure = np.ones(len(bits), bool)
        for box in doubt:
            sure[near.within(*box) // 3] = False
        near = _Near(p[:, 0])
        open_ = sure.copy()
        for s in self.shapes:
            if not s.on(layer):
                continue
            at = near.within(*s.reach())
            at = at[open_[at]]
            if len(at):
                at = at[s.holds(p[at])]
                open_[[i for i in at.tolist() if not bits[i].parts or s.ref in bits[i].parts]] = False  # else the plot says it is another part's
        return [x for x, stays in zip(bits, (open_ | ~sure).tolist()) if stays]


def _doubt(boards, listed: set) -> list[tuple]:
    """[(layers, box)] of what may look different with no change about it: a text whose variable nobody knows, a part whose
    drawing differs in a way that is not listed. Generous boxes: nothing in them counts as said."""
    out = []
    for b in boards:
        for it in getattr(b, "unknown", ()):
            n = parse(it.key)
            box = geom.grow(it.box, 1) if isinstance(it, board.Other) or n.name == "dimension" else board.text_reach(n, it.text)
            out.append((set(it.layers), box))
    if len(boards) == 2:
        parts = [[f for f in b.footprints if id(f) not in listed] for b in boards]
        raw = [Counter(_raw(f) for f in fs) for fs in parts]
        same = raw[0] & raw[1]
        seen: list[dict] = [{}, {}]
        for i, fs in enumerate(parts):
            for f in fs:
                if _raw(f) in same and "${" not in _raw(f).replace("${REFERENCE}", "").replace("${VALUE}", ""):
                    continue
                text, known = board.reads(f, getattr(boards[i], "values", {}))
                seen[i].setdefault((f.ref, f.x, f.y, f.rot, f.side, text) if known else object(), []).append(f)
        for mine, other in (seen, seen[::-1]):
            for key, fs in mine.items():
                if len(fs) != len(other.get(key, ())):
                    out += [(None, box) for f in fs for box in board.reach(f)]
    return [(layers, box) for layers, box in out if box]


def _raw(f) -> str:
    src = getattr(f, "source", None)
    return src if isinstance(src, str) else repr(board.node(f))


def layer(said: Said, name: str, bits: list | None, contents, origin=(0.0, 0.0)) -> dict | None:
    """{"fp", "count", "boxes"} of what a layer draws differently and no change says; None when there is nothing.
    `bits`: areas.differences, None when the plots can't be compared: then nobody knows, and `contents()` of both is in the id."""
    if bits is None:
        return {"fp": of("layer", name, contents())}
    left = said.left(bits, name, origin)
    if not left:
        return None
    at = areas.places(left, origin) or {"count": None, "boxes": []}
    return {"fp": of("layer", name, sorted(repr(x.what) for x in left)), **at}
