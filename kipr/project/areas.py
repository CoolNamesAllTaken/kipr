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


def _gerber(base: Counter, head: Counter, scale: float, skip) -> list | None:
    """Boxes [x0, y0, x1, y1] in mm (gerber frame) of what only one of them draws."""
    only = (base - head, head - base)
    if sum(len(o) for o in only) > MAX_OBJECTS:
        return None
    out, solid = [], []  # solid: (index into out, points on the shape) of what may lie under a zone

    def add(pts, half=(0.0, 0.0), shape=False):
        xs, ys = [p[0] * scale for p in pts], [p[1] * scale for p in pts]
        out.append([min(xs) - half[0], min(ys) - half[1], max(xs) + half[0], max(ys) + half[1]])
        if shape:  # along it and on its rim
            n = min(24, int(math.hypot(xs[-1] - xs[0], ys[-1] - ys[0]) / 0.5) + 2)
            mid = np.stack([np.linspace(xs[0], xs[-1], n), np.linspace(ys[0], ys[-1], n)], 1)
            solid.append((len(out) - 1, np.vstack([mid + np.array(half) * d for d in ((0, 0), (1, 1), (1, -1), (-1, 1), (-1, -1), (1, 0), (-1, 0), (0, 1), (0, -1))])))

    lines, edges = set(), (Counter(), Counter())
    for side, objs in enumerate(only):
        for o, n in objs.items():
            if o[0] == "flash":
                add([o[3]], _half(o[1]), shape=True)
            elif o[0] == "region":
                for s in o[2]:
                    if s[0] != "move":
                        edges[side][(s[0], *_edge(s[1], s[2]), s[3], s[4])] += n
            elif o[3][0] == "G01" and _line(o[3]):
                lines.add((o[1], o[2], _line(o[3])[0]))
            else:  # an arc, by its circle; a dot
                _, p, q, i, j = o[3]
                r = math.hypot(i or 0, j or 0)
                c = (p[0] + (i or 0), p[1] + (j or 0))
                add([p, q] if not r else [(c[0] - r, c[1] - r), (c[0] + r, c[1] + r)], _half(o[1]))
    if lines:  # with all that lies on them: a track in two pieces draws the same as in one
        on: dict = {k: ([], []) for k in lines}
        for side, objs in enumerate((base, head)):
            for o in objs:
                if o[0] == "draw" and o[3][0] == "G01" and (at := _line(o[3])) and (o[1], o[2], at[0]) in on:
                    on[o[1], o[2], at[0]][side].append(at[1:])
        for (ap, _, (dx, dy, c)), (one, two) in on.items():
            k = dx * dx + dy * dy
            for a, b in _apart(one, two):
                add([((t * dx + c * dy) / k, (t * dy - c * dx) / k) for t in (a, b)], _half(ap), shape=True)
    for mine, other in (edges, edges[::-1]):
        for e in mine - other:
            _, p, q, *_ = e
            if edge_key(*((x * scale, y * scale) for x, y in (p, q))) not in skip:
                add([p, q])
    if solid and len(solid) <= MAX_SHAPES:  # copper under a zone that is there in both shows nowhere
        hidden = np.ones(len(solid), bool)
        for objs in (base, head):
            hidden &= _under([pts for _, pts in solid], _regions(objs, scale))
        gone = {i for (i, _), h in zip(solid, hidden) if h}
        out = [box for i, box in enumerate(out) if i not in gone]
    return out


def _drill(base: Counter, head: Counter) -> list | None:
    out = []
    for objs in (base - head, head - base):
        for dia, line in objs:
            at = _HOLE.findall(line)
            xs, ys = [float(v) for k, v in at if k == "X"], [float(v) for k, v in at if k == "Y"]
            if not at or not xs or not ys:
                if re.search(r"[XY]", line):
                    return None  # coordinates without a decimal point: their scale is not known here
                continue
            r = float(dia or 0) / 2
            out.append([min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r])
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


def changed(a: str, b: str, origin=(0.0, 0.0), skip=frozenset()) -> dict | None:
    """{"count", "boxes": [[x, y, w, h], ...]} of two plot files (gerber or Excellon), KiCad mm; None when that is not
    known. `skip`: the edges (edge_key) of zone fills that don't count, in the gerber's frame (see refill.py)."""
    texts = []
    for f in (a, b):
        with open(f, encoding="utf-8", errors="replace") as fh:
            texts.append(fh.read())
    try:
        if a.endswith(".drl"):
            boxes = _drill(*(drill_objects(t) for t in texts))
        else:
            scale = _scale(texts[0])
            if scale != _scale(texts[1]):
                return None
            boxes = _gerber(*(gerber_objects(t) for t in texts), scale, skip)
    except (ValueError, IndexError, OverflowError):
        return None
    boxes = boxes and _joined(boxes)
    if boxes is None or len(boxes) > MAX_OBJECTS:
        return None
    n = None
    while len(boxes) != n:  # a place that grew may reach the next one
        n = len(boxes)
        boxes = [box for box, _ in geom.cluster([(x, None) for x in boxes], GAP_MM)]
    ox, oy = origin
    found = sorted([round(x0 + ox, 3), round(oy - y1, 3), round(x1 - x0, 3), round(y1 - y0, 3)] for x0, y0, x1, y1 in boxes)
    return {"count": len(found), "boxes": found[:MAX_BOXES]}
