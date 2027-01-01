"""Where two plots of a layer differ, in mm: counted once, from the objects in the files.

The viewer's Diff paints the difference in pixels, so how much of it there is to see depends on the zoom: a hole 0.05 mm
wider is nothing at the size of a board. What it *counts* is this: the places where base and head have other objects,
those closer together than GAP_MM as one. Left out are what draws the same (a track in two pieces, or one under a plane on the same layer) and the edges of zones
that were only filled again without a visible change (refill.py).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np

from . import geom
from .export import _FS, drill_objects, gerber_objects

GAP_MM = 1.5
MAX_OBJECTS = 4000  # more than that differ: nobody needs them counted, and it would take long
MAX_BOXES = 200
MAX_SHAPES = 400
_NUM = re.compile(r"[-+]?\d*\.?\d+")
_HOLE = re.compile(r"([XY])([-+]?\d*\.\d+|[-+]?\d+\.)")


def _half(ap) -> tuple[float, float]:
    """Half the width and height of an aperture, in mm; of a macro the largest number it is made with."""
    if not isinstance(ap, tuple):
        return 0.0, 0.0
    shape, args = ap
    n = [abs(float(x)) for x in _NUM.findall(args)]
    if shape in ("C", "P"):
        return (n[0] / 2,) * 2 if n else (0.0, 0.0)
    if shape in ("R", "O"):
        return (n[0] / 2, n[1] / 2) if len(n) > 1 else (0.0, 0.0)
    if not n:  # its numbers are in the macro: an outline "4,1,n,x,y,…"
        n = [abs(float(x)) for part in shape.split("*") if part.startswith("4,") for x in part.split(",")[3:-1] if _NUM.fullmatch(x)]
    return (max(n),) * 2 if n else (0.0, 0.0)


def _line(seg):
    """(line, t0, t1) of a straight segment of integer points; two on the same line have the same `line`."""
    (x1, y1), (x2, y2) = seg[1], seg[2]
    dx, dy = x2 - x1, y2 - y1
    g = math.gcd(dx, dy)
    if not g:
        return None
    dx, dy = dx // g, dy // g
    if (dx, dy) < (0, 0):
        dx, dy = -dx, -dy
    a, b = x1 * dx + y1 * dy, x2 * dx + y2 * dy
    return (dx, dy, x1 * dy - y1 * dx), min(a, b), max(a, b)


def _apart(one: list, two: list) -> list[tuple]:
    """The parts of a line that only one of two lists of intervals covers."""
    marks = sorted({t for iv in (*one, *two) for t in iv})
    inside = lambda ivs, t: any(a <= t <= b for a, b in ivs)  # noqa: E731
    return [(a, b) for a, b in zip(marks, marks[1:]) if inside(one, (a + b) / 2) != inside(two, (a + b) / 2)]


def _edge(p, q) -> tuple:
    return (p, q) if p <= q else (q, p)


def edge_key(p, q) -> tuple:
    """An edge between two points in mm, whichever way it runs, as nanometers: what `skip` holds."""
    return _edge(*((round(x * 1e6), round(y * 1e6)) for x, y in (p, q)))


def inside(points: np.ndarray, rings: list[np.ndarray]) -> np.ndarray:
    """Which points an area covers, its outline and holes given as edges [x1, y1, x2, y2]: even-odd."""
    odd = np.zeros(len(points), bool)
    for e in rings:
        for k in range(0, len(points), 512):
            y, x = points[k:k + 512, 1][:, None], points[k:k + 512, 0][:, None]
            cross = (e[:, 1] > y) != (e[:, 3] > y)
            with np.errstate(divide="ignore", invalid="ignore"):
                at = e[:, 0] + (y - e[:, 1]) * (e[:, 2] - e[:, 0]) / (e[:, 3] - e[:, 1])
            odd[k:k + 512] ^= (np.count_nonzero(cross & (x < at), axis=1) % 2).astype(bool)
    return odd


def _regions(objs: Counter, scale: float) -> list[np.ndarray]:
    """The filled areas of a layer as edges, in mm; none when something is cut out of them afterwards."""
    if any(o[2 if o[0] == "flash" else 1] == "C" or (o[0] == "draw" and o[2] == "C") for o in objs):
        return []
    return [np.array([[*s[1], *s[2]] for s in o[2] if s[0] != "move"], float).reshape(-1, 4) * scale for o in objs if o[0] == "region"]


def _under(shapes: list[np.ndarray], areas: list[np.ndarray]) -> np.ndarray:
    """Which shapes, each given by points on it, lie wholly in one of the areas."""
    out = np.zeros(len(shapes), bool)
    if not shapes:
        return out
    pts, ends = np.vstack(shapes), np.cumsum([len(s) for s in shapes])
    for e in areas:
        if not len(e):
            continue
        lo, hi = np.minimum(e[:, :2], e[:, 2:]).min(0), np.maximum(e[:, :2], e[:, 2:]).max(0)
        near = np.all((pts >= lo) & (pts <= hi), axis=1)
        into = np.zeros(len(pts), bool)
        into[near] = inside(pts[near], [e])
        out |= np.array([s.all() for s in np.split(into, ends[:-1])])
    return out


@dataclass
class Bit:
    """Something that only one of two plots draws."""
    box: list[float]  # [x0, y0, x1, y1] in mm, in the plot's frame
    kind: str  # flash | draw | edge (of a filled area) | hole
    parts: frozenset  # the references of the parts that draw it
    what: object  # all of it: which side, where, how wide
    edge: tuple | None = None  # edge_key of an edge
    pts: tuple = ()  # where it runs, in mm: a point or the two ends; of an arc its ends


def _gerber(base: Counter, head: Counter, scale: float, owners: dict) -> list[Bit]:
    """What only one of two gerbers draws."""
    only = (base - head, head - base)
    out, solid = [], []  # solid: (index into out, points on the shape) of what may lie under a zone

    def add(kind, what, pts, half=(0.0, 0.0), shape=False, parts=frozenset(), edge=None, ends=None):
        xs, ys = [p[0] * scale for p in pts], [p[1] * scale for p in pts]
        out.append(Bit([min(xs) - half[0], min(ys) - half[1], max(xs) + half[0], max(ys) + half[1]], kind, frozenset(parts), what, edge, tuple((p[0] * scale, p[1] * scale) for p in ends or pts)))
        if shape:  # along it and on its rim
            n = min(24, int(math.hypot(xs[-1] - xs[0], ys[-1] - ys[0]) / 0.5) + 2)
            mid = np.stack([np.linspace(xs[0], xs[-1], n), np.linspace(ys[0], ys[-1], n)], 1)
            solid.append((len(out) - 1, np.vstack([mid + np.array(half) * d for d in ((0, 0), (1, 1), (1, -1), (-1, 1), (-1, -1), (1, 0), (-1, 0), (0, 1), (0, -1))])))

    lines: dict = {}  # {line: the parts on it}
    edges = (Counter(), Counter())
    whose: dict = {}  # {edge: whose the areas with it are}: a pad of a custom shape is an area, too
    for side, objs in enumerate(only):
        for o, n in objs.items():
            if o[0] == "flash":
                add("flash", (side, *o[1:]), [o[3]], _half(o[1]), True, owners.get(o, ()))
            elif o[0] == "region":
                its = frozenset(owners.get(o, ()))  # once: finding a fill of 100,000 edges takes as long as reading it
                for s in o[2]:
                    if s[0] != "move":
                        edges[side][e := (s[0], *_edge(s[1], s[2]), s[3], s[4])] += n
                        whose.setdefault(e, set()).add(its)
            elif o[3][0] == "G01" and _line(o[3]):
                lines.setdefault((o[1], o[2], _line(o[3])[0]), set()).update(owners.get(o, ()))
            else:  # an arc, by its circle; a dot
                _, p, q, i, j = o[3]
                r = math.hypot(i or 0, j or 0)
                c = (p[0] + (i or 0), p[1] + (j or 0))
                add("draw", (side, *o[1:]), [p, q] if not r else [(c[0] - r, c[1] - r), (c[0] + r, c[1] + r)], _half(o[1]), parts=owners.get(o, ()), ends=[p, q])
    if lines:  # with all that lies on them: a track in two pieces draws the same as in one
        on: dict = {k: ([], []) for k in lines}
        for side, objs in enumerate((base, head)):
            for o in objs:
                if o[0] == "draw" and o[3][0] == "G01" and (at := _line(o[3])) and (o[1], o[2], at[0]) in on:
                    on[o[1], o[2], at[0]][side].append(at[1:])
        for key, (one, two) in on.items():
            ap, _, (dx, dy, c) = key
            k = dx * dx + dy * dy
            for a, b in _apart(one, two):
                side = int(not any(x <= (a + b) / 2 <= y for x, y in one))
                add("draw", (side, key, a, b), [((t * dx + c * dy) / k, (t * dy - c * dx) / k) for t in (a, b)], _half(ap), True, lines[key])
    for side, (mine, other) in enumerate((edges, edges[::-1])):
        for e in mine - other:
            _, p, q, *_ = e
            add("edge", (side, *e), [p, q], parts=next(iter(whose[e])) if len(whose[e]) == 1 else (), edge=edge_key(*((x * scale, y * scale) for x, y in (p, q))))
    if solid and len(solid) <= MAX_SHAPES:  # copper under a zone that is there in both shows nowhere
        hidden = np.ones(len(solid), bool)
        for objs in (base, head):
            hidden &= _under([pts for _, pts in solid], _regions(objs, scale))
        gone = {i for (i, _), h in zip(solid, hidden) if h}
        out = [x for i, x in enumerate(out) if i not in gone]
    return out


def _drill(base: Counter, head: Counter) -> list[Bit] | None:
    out = []
    for side, objs in enumerate((base - head, head - base)):
        for dia, line in objs:
            at = _HOLE.findall(line)
            xs, ys = [float(v) for k, v in at if k == "X"], [float(v) for k, v in at if k == "Y"]
            if not at or not xs or not ys:
                if re.search(r"[XY]", line):
                    return None  # coordinates without a decimal point: their scale is not known here
                continue
            r = float(dia or 0) / 2
            out.append(Bit([min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r], "hole", frozenset(), (side, dia, line), pts=tuple(zip(xs, ys))))
    return out


def _joined(boxes: list) -> list:
    """Small boxes in one cell of GAP_MM belong together anyway: the edge of a refilled zone has tens of thousands."""
    cells: dict = {}
    out = []
    for b in boxes:
        if b[2] - b[0] > GAP_MM or b[3] - b[1] > GAP_MM:
            out.append(b)
            continue
        cell = (b[0] // GAP_MM, b[1] // GAP_MM)
        cells[cell] = geom.union(cells[cell], b) if cell in cells else b
    return out + list(cells.values())


def _scale(text: str) -> float:
    fs = _FS.search(text)
    return (10.0 ** -int(fs.group(2)) if fs else 1e-6) * (25.4 if "%MOIN*%" in text else 1)


def differences(a: str, b: str) -> list[Bit] | None:
    """What only one of two plot files (gerber or Excellon) draws; None when that is not known."""
    texts = []
    for f in (a, b):
        with open(f, encoding="utf-8", errors="replace") as fh:
            texts.append(fh.read())
    try:
        if a.endswith(".drl"):
            return _drill(*(drill_objects(t) for t in texts))
        scale = _scale(texts[0])
        if scale != _scale(texts[1]):
            return None
        owners: dict = {}
        return _gerber(*(gerber_objects(t, owners) for t in texts), scale, owners)
    except (ValueError, IndexError, OverflowError):
        return None


def places(bits: list[Bit] | None, origin=(0.0, 0.0)) -> dict | None:
    """{"count", "boxes": [[x, y, w, h], ...]} of differences, in KiCad mm; None when they are too many to count."""
    if bits is None:
        return None
    boxes = _joined([x.box for x in bits])
    if len(boxes) > MAX_OBJECTS or sum(x.kind != "edge" for x in bits) > MAX_OBJECTS:
        return None
    n = None
    while len(boxes) != n:  # a place that grew may reach the next one
        n = len(boxes)
        boxes = [box for box, _ in geom.cluster([(x, None) for x in boxes], GAP_MM)]
    ox, oy = origin
    found = sorted([round(x0 + ox, 3), round(oy - y1, 3), round(x1 - x0, 3), round(y1 - y0, 3)] for x0, y0, x1, y1 in boxes)
    return {"count": len(found), "boxes": found[:MAX_BOXES]}


def changed(a: str, b: str, origin=(0.0, 0.0), skip=frozenset()) -> dict | None:
    """The places (see above) where two plot files differ. `skip`: the edges (edge_key) of zone fills that don't
    count, in the gerber's frame (see refill.py)."""
    bits = differences(a, b)
    return places(bits and [x for x in bits if x.edge not in skip], origin)
