"""Zone refills: whether refilled copper looks and works as before.

KiCad fills zones again whenever a board is saved after an edit, and the new edges run a few micrometres beside the
old ones. Such a refill is folded in the viewer ("no visible change"). One that anybody should see is never folded:
when its edge moved more than VISIBLE_MM, when it falls into other pieces or touches other pads, tracks or vias of its
net than before, and when it comes closer to the copper of another net.
"""

from __future__ import annotations

import math
import re

import numpy as np
from boarddd import copper as cu
from boarddd.io.kicad import read_kicad_copper
from boarddd.io.kicad.sexpr import parse

from . import geom
from .areas import edge_key, inside

VISIBLE_MM = 0.02  # an edge that moved less can't be seen, nor made
NOISE_MM = 0.002  # distances within the rounding of the edges' arcs
VISIBLE_MM2 = 0.1  # all differences of a zone together
WINDOW_MM = 1.0  # how far around a changed edge other copper counts
MAX_EDGES = 200_000  # changed edges of a board's refills that are measured: under half a minute
MAX_TEXT = 40_000_000  # characters: not worth the minutes on a larger board

_ZONE = re.compile(r"^([ \t]*)\(zone\b", re.M)
_LAYER = re.compile(r'\(layer "?([^")]+)"?\)')
_XY = re.compile(r"\(xy (-?[\d.]+) (-?[\d.]+)\)")


class Zones:
    """The zones of a board's text, by uuid, and the text without them. They are most of a board file, and reading all
    of them as copper takes long, so each is read only when it is asked for."""

    def __init__(self, text: str):
        self.blocks: dict[str, str] = {}
        rest, at = [], 0
        for m in _ZONE.finditer(text):
            if m.start() < at:
                continue
            end = text.find(f"\n{m[1]})", m.end())
            if end < 0:
                break
            end += len(m[1]) + 2
            block = text[m.start():end]
            uuid = re.search(r'\((?:uuid|tstamp) "?([0-9a-fA-F-]+)"?\)', block)
            self.blocks.setdefault(uuid[1] if uuid else f"at {m.start()}", block)
            rest.append(text[at:m.start()])
            at = end
        self.rest = "".join([*rest, text[at:]])
        self._net: dict[str, str] = {}
        self._edges: dict = {}

    def net(self, uuid: str) -> str:
        if uuid not in self._net:
            block = self.blocks[uuid]
            head = parse(block.split("(filled_polygon", 1)[0].rstrip() + ")") if "(filled_polygon" in block else parse(block)
            name = head.value("net_name")
            self._net[uuid] = str((name if name is not None else head.value("net", "")) or "")
        return self._net[uuid]

    def rings(self, uuid: str) -> dict[str, list]:
        """{layer: the outlines of a zone's fill} as KiCad writes them."""
        out: dict[str, list] = {}
        for poly in self.blocks[uuid].split("(filled_polygon")[1:]:
            on = _LAYER.search(poly)
            ring = [(float(x), -float(y)) for x, y in _XY.findall(poly)]
            if not on or len(ring) != poly.count("(xy") or "(arc" in poly:
                raise ValueError("a filled area that can't be read")  # never the same as before, then
            if len(ring) >= 3:
                out.setdefault(on[1], []).append(ring)
        return out

    def edge_keys(self, uuid: str) -> dict[str, set]:
        """{layer: the edges of a zone's fill} as areas.py knows them."""
        out: dict[str, set] = {}
        for poly in self.blocks[uuid].split("(filled_polygon")[1:]:
            on = _LAYER.search(poly)
            ring = [(float(x), -float(y)) for x, y in _XY.findall(poly)]
            if on:
                out.setdefault(on[1], set()).update(edge_key(p, q) for p, q in zip(ring, ring[1:] + ring[:1]) if p != q)
        return out

    def edges(self, uuid: str, layer: str) -> np.ndarray:
        """The edges of a zone's fill on a layer, KiCad's cuts to its holes among them: those run inside the copper."""
        if (uuid, layer) not in self._edges:
            self._edges[uuid, layer] = _edges(self.rings(uuid).get(layer, []))
        return self._edges[uuid, layer]


def _fills(zones: Zones, uuid: str) -> dict[str, list[cu.FillPolygon]]:
    """{layer: filled areas} in the board frame (y up)."""
    return {layer: [f for ring in rings for f in cu.unfracture(ring)] for layer, rings in zones.rings(uuid).items()}


# --- edges: arrays of [x1, y1, x2, y2] ---------------------------------------------------------------


def _rings(fill) -> list:
    return [r for f in fill for r in (f.outline, *f.holes)]


def _edges(rings) -> np.ndarray:
    parts = []
    for r in rings:
        a = np.round(np.asarray(r, float), 4)
        e = np.hstack([a, np.roll(a, -1, axis=0)])
        parts.append(e[np.any(e[:, :2] != e[:, 2:], axis=1)])
    return np.vstack(parts) if parts else np.zeros((0, 4))


def _only(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The edges of a that b does not have."""
    have = {tuple(e) for e in b.tolist()}
    return np.array([e for e in a.tolist() if tuple(e) not in have]).reshape(-1, 4)


def _near(e: np.ndarray, box, grow: float) -> np.ndarray:
    """The edges that come within `grow` of a box [x0, y0, x1, y1]."""
    if not len(e):
        return e
    lo, hi = np.minimum(e[:, :2], e[:, 2:]), np.maximum(e[:, :2], e[:, 2:])
    return e[(lo[:, 0] <= box[2] + grow) & (hi[:, 0] >= box[0] - grow) & (lo[:, 1] <= box[3] + grow) & (hi[:, 1] >= box[1] - grow)]


def _to_edges(p: np.ndarray, e: np.ndarray, enough: float = math.inf) -> np.ndarray:
    """The distance of each point to the nearest edge; one farther than `enough` may be said to be too far (inf)."""
    if len(p) * len(e) < 20_000:
        return _to_all(p, e) if len(p) and len(e) else np.full(len(p), np.inf)
    out = np.full(len(p), np.inf)
    left, r = np.arange(len(p)), 0.1
    while len(left):  # the edges in reach of r, looked up in a grid; who finds none within r looks farther
        d = _in_reach(p[left], e, r)
        sure = d <= r
        out[left[sure]] = d[sure]
        left = left[~sure]
        if r >= enough:
            break
        if len(left) * len(e) < 20_000 or r > 20:
            out[left] = _to_all(p[left], e) if len(left) else 0
            break
        r = min(r * 4, max(enough, r))
    return out


def _spread(first: np.ndarray, n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(which, number) of every number in the ranges first .. first + n."""
    which = np.repeat(np.arange(len(n)), n)
    return which, np.arange(len(which)) - np.repeat(np.cumsum(n) - n, n) + first[which]


def _in_reach(p: np.ndarray, e: np.ndarray, r: float) -> np.ndarray:
    """The distance of each point to the nearest edge as far as that is within r; else anything above it."""
    lo, hi = np.minimum(e[:, :2], e[:, 2:]), np.maximum(e[:, :2], e[:, 2:])
    e = e[np.all((lo <= p.max(0) + r) & (hi >= p.min(0) - r), axis=1)]
    out = np.full(len(p), np.inf)
    if not len(e):
        return out
    near = np.all((p >= np.minimum(e[:, :2], e[:, 2:]).min(0) - r) & (p <= np.maximum(e[:, :2], e[:, 2:]).max(0) + r), axis=1)
    if not near.all():
        out[near] = _in_reach(p[near], e, r) if near.any() else 0
        return out
    cut, k = _spread(np.zeros(len(e), int), n := np.ceil(np.hypot(*(e[:, 2:] - e[:, :2]).T) / (4 * r)).astype(int).clip(1))  # long ones in pieces
    a, step = e[cut, :2], (e[cut, 2:] - e[cut, :2]) / n[cut, None]
    a, b = a + step * k[:, None], a + step * (k[:, None] + 1)
    lo, hi = (np.floor((f(a, b) + d) / r).astype(np.int64) for f, d in ((np.minimum, -r), (np.maximum, r)))
    nx, ny = (hi - lo + 1).T
    piece, at = _spread(np.zeros(len(a), int), nx * ny)
    base = np.floor(p.min(0) / r).astype(np.int64) - 8
    wide = int(np.floor(p[:, 1].max() / r)) - base[1] + 16
    cell = lambda x, y: (x - base[0]) * wide + np.clip(y - base[1], 0, wide - 1)  # noqa: E731
    keys = cell(lo[piece, 0] + at // ny[piece], lo[piece, 1] + at % ny[piece])
    order = np.argsort(keys)
    keys, piece = keys[order], piece[order]
    mine = cell(*np.floor(p / r).astype(np.int64).T)
    first = np.searchsorted(keys, mine)
    count = np.searchsorted(keys, mine, "right") - first
    for part in np.split(np.arange(len(p)), np.nonzero(np.diff(np.cumsum(count) // 2_000_000))[0] + 1):
        who, where = _spread(first[part], count[part])
        if len(who):
            q, i = p[part[who]], piece[where]
            d = b[i] - a[i]
            t = np.clip(((q - a[i]) * d).sum(1) / np.maximum((d * d).sum(1), 1e-18), 0, 1)[:, None]
            np.minimum.at(out, part[who], np.sqrt(((q - a[i] - t * d) ** 2).sum(1)))
    return out


def _to_all(p: np.ndarray, e: np.ndarray) -> np.ndarray:
    out = []
    for q in np.array_split(p, max(1, len(p) * len(e) // 500_000)):
        a, d = e[None, :, :2], (e[:, 2:] - e[:, :2])[None]
        t = np.clip(((q[:, None] - a) * d).sum(2) / np.maximum((d * d).sum(2), 1e-18), 0, 1)[..., None]
        out.append(np.sqrt((((q[:, None] - a) - t * d) ** 2).sum(2)).min(1))
    return np.concatenate(out)


def _apart(a: np.ndarray, b: np.ndarray, enough: float = 2 * WINDOW_MM) -> float:
    """The smallest distance between two sets of edges that don't cross; inf when it is more than `enough`."""
    if not len(a) or not len(b):
        return math.inf
    both = ((np.vstack([a[:, :2], a[:, 2:]]), b), (np.vstack([b[:, :2], b[:, 2:]]), a))
    r = 0.1
    while True:
        d = min(float(_in_reach(p, e, r).min()) for p, e in both)
        if d <= r:
            return d
        if r >= enough:
            return math.inf
        r = min(r * 4, enough)


def _along(e: np.ndarray, step: float = 0.2) -> np.ndarray:
    """Points on the edges: the ends and what is between them."""
    out = []
    for x1, y1, x2, y2 in e.tolist():
        n = min(200, max(2, int(math.hypot(x2 - x1, y2 - y1) / step) + 2))
        out.append(np.stack([np.linspace(x1, x2, n), np.linspace(y1, y2, n)], 1))
    return np.vstack(out) if out else np.zeros((0, 2))


def _between(old: np.ndarray, new: np.ndarray) -> float:
    """The area that only one of two fills covers, from the edges only one of them has: the even-odd area of these (an
    edge both have cancels out). In strips between the heights where an edge ends or two cross, so it is exact."""
    e = np.vstack([old, new])
    e = e[e[:, 1] != e[:, 3]]
    if not len(e):
        return 0.0
    e = np.where((e[:, 1] < e[:, 3])[:, None], e, e[:, [2, 3, 0, 1]])
    ys = np.unique(e[:, [1, 3]])
    slope = (e[:, 2] - e[:, 0]) / (e[:, 3] - e[:, 1])
    for _ in range(12):
        first, last = np.searchsorted(ys, e[:, 1]), np.searchsorted(ys, e[:, 3])
        n = last - first
        edge = np.repeat(np.arange(len(e)), n)
        strip = np.arange(len(edge)) - np.repeat(np.cumsum(n) - n, n) + first[edge]
        low, high = (e[edge, 0] + (y - e[edge, 1]) * slope[edge] for y in (ys[strip], ys[strip + 1]))
        order = np.lexsort((low + high, strip))
        strip, edge, low, high = strip[order], edge[order], low[order], high[order]
        # neighbours that change places within their strip cross there: cut it at that height
        pair = (strip[1:] == strip[:-1]) & ((low[1:] - low[:-1]) * (high[1:] - high[:-1]) < 0)
        gap0, gap1 = (low[1:] - low[:-1])[pair], (high[1:] - high[:-1])[pair]
        y0, y1 = ys[strip[1:][pair]], ys[strip[1:][pair] + 1]
        more = np.setdiff1d(y0 + (y1 - y0) * gap0 / (gap0 - gap1), ys)
        more = more[np.min(np.abs(more[:, None] - ys[np.clip(np.searchsorted(ys, more)[:, None] + np.array([-1, 0]), 0, len(ys) - 1)]), axis=1) > 1e-9] if len(more) else more
        if not len(more):
            break
        ys = np.union1d(ys, more)
    # of each strip every second gap between its edges is covered
    first = np.r_[True, strip[1:] != strip[:-1]]
    rank = np.arange(len(strip)) - np.maximum.accumulate(np.where(first, np.arange(len(strip)), 0))
    return float(abs((np.where(rank % 2, 1, -1) * (low + high) / 2 * (ys[strip + 1] - ys[strip])).sum()))


# --- what is around ------------------------------------------------------------------------------------


def _circle(c, r, n=16) -> list:
    return [(c[0] + r * math.cos(2 * math.pi * i / n), c[1] + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def _strip(a, b, w) -> list:
    """The outline of a track segment: a line with round ends."""
    t = math.atan2(b[1] - a[1], b[0] - a[0])
    ends = ((b, t - math.pi / 2), (a, t + math.pi / 2))
    return [(c[0] + w / 2 * math.cos(s + math.pi * i / 8), c[1] + w / 2 * math.sin(s + math.pi * i / 8)) for c, s in ends for i in range(9)]


def _ring(v: cu.Via, layer: str, order: list[str]) -> float:
    """The diameter of a via's copper on a layer: its ring, its bare barrel where it has none, 0 outside its span."""
    if layer not in order or not all(s in order for s in v.span):
        return 0.0
    first, last = sorted(order.index(s) for s in v.span)
    if not first <= order.index(layer) <= last:
        return 0.0
    if v.pad_layers is not None and layer not in v.pad_layers:
        return v.drill
    return next((p.diameter for p in v.padstack or [] if p.layer == layer), v.diameter)


class _Copper:
    """The copper of a board on one layer as outlines: [(net, name, outline)], and its zones' edges: [(id, net, edges)]."""

    def __init__(self, doc: cu.Copper, zones: Zones, layer: str):
        self.items = [(p.net, f"{p.ref}.{p.number}@{p.at[0]:.3f},{p.at[1]:.3f}", poly) for p in doc.pads if layer in p.layers for poly in p.polygons]
        for v in doc.vias:
            d = _ring(v, layer, doc.layers)
            if d:
                self.items.append((v.net, f"via@{v.at[0]:.3f},{v.at[1]:.3f}", _circle(v.at, d / 2)))
        for t in doc.tracks:
            if t.layer == layer:
                pts = [t.start, t.end] if t.mid is None else geom_arc(t.start, t.mid, t.end)
                for a, b in zip(pts, pts[1:]):
                    self.items.append((t.net, f"track@{a[0]:.3f},{a[1]:.3f},{b[0]:.3f},{b[1]:.3f}", _strip(a, b, t.width)))
        self.boxes = np.array([[min(x for x, _ in o), min(y for _, y in o), max(x for x, _ in o), max(y for _, y in o)] for *_, o in self.items]).reshape(-1, 4)
        self.zones = [(i, zones.net(i), e) for i in zones.blocks if len(e := zones.edges(i, layer))]
        self.zones += [(z.id, z.net, _edges(_rings(z.fill))) for z in doc.zones if z.layer == layer]  # copper drawings

    def around(self, box, grow: float) -> list:
        b = self.boxes
        hit = (b[:, 0] <= box[2] + grow) & (b[:, 2] >= box[0] - grow) & (b[:, 1] <= box[3] + grow) & (b[:, 3] >= box[1] - grow)
        return [self.items[i] for i in np.nonzero(hit)[0]]


def geom_arc(a, m, b) -> list:
    from boarddd.io.kicad.pcb import arc_points
    return arc_points(a, m, b)


def _by_size(fill) -> list[list[np.ndarray]]:
    """The edges of each filled area, the largest first."""
    return [[_edges([r]) for r in (f.outline, *f.holes)] for f in sorted(fill, key=lambda f: -cu.fill_area([f]))]


def _touched(items, net, areas) -> dict[str, int]:
    """{item of the net: the filled area (_by_size) it has contact with}."""
    out = {}
    for n, name, outline in items:
        if n != net:
            continue
        p = np.asarray(outline, float)
        p = np.vstack([p, (p + np.roll(p, -1, axis=0)) / 2, p.mean(0)[None]])
        for rank, rings in enumerate(areas):
            if inside(p, rings).any():
                out[name] = rank
                break
    return out


# --- the judgement ---------------------------------------------------------------------------------------


def _pieces(fb, fh) -> dict | None:
    """Whether a layer's fill has another number of pieces or holes than before."""
    (a, b), (c, d) = (len(fb), len(fh)), (sum(len(f.holes) for f in fb), sum(len(f.holes) for f in fh))
    return {"pieces": [a, b]} if a != b else {"pieces": [c, d], "holes": True} if c != d else None


def _compare(eb, eh, old, new) -> dict:
    """One layer's fill before and after: how far its edge moved and the area between. `old`, `new`: the edges only one has."""
    far = 0.0
    for mine, other in ((new, eb), (old, eh)):
        for box in _windows(mine):
            far = max(far, float(_to_edges(_along(_near(mine, box, 0)), _near(other, box, 5.0), 5.0).max(initial=0)))
    return {"moved": far, "area": _between(old, new), "edges": np.vstack([old, new]), "all": (eb, eh)}


def _windows(e: np.ndarray) -> list:
    """Boxes around the places where edges are."""
    items = [([min(a, c), min(b, d), max(a, c), max(b, d)], None) for a, b, c, d in e.tolist()]
    return [box for box, _ in geom.cluster(items, 0.5)] if items else []


def judge(zones: tuple[Zones, Zones], ids: tuple[str, str], docs, budget: list[int] | None = None) -> dict:
    """{"moved_mm", "area_mm2", "quiet"} of a zone's refill, and why it is not quiet: "pieces": [before, after],
    "contacts": true, or "closer": [net, mm before, mm after]. One with other pieces is not measured, nor is one with
    more changed edges than `budget` ([number], taken from it): "unmeasured": true. (Edges, not seconds: what is said
    must be the same in every run.) `docs(layer)`: both boards' _Copper there, read when needed."""
    budget = budget or [MAX_EDGES]
    fb, fh = (_fills(z, i) for z, i in zip(zones, ids))
    layers = sorted(set(fb) | set(fh))
    for ly in layers:
        if other := _pieces(fb.get(ly, []), fh.get(ly, [])):
            return {"quiet": False, **other}
    edges = {ly: (_edges(_rings(fb.get(ly, []))), _edges(_rings(fh.get(ly, [])))) for ly in layers}
    only = {ly: (_only(b, h), _only(h, b)) for ly, (b, h) in edges.items()}
    n = sum(len(x) for pair in only.values() for x in pair)
    if n > budget[0]:
        return {"quiet": False, "unmeasured": True}
    budget[0] -= n
    seen = {ly: _compare(*edges[ly], *only[ly]) for ly in layers}
    out = {"moved_mm": round(max((s["moved"] for s in seen.values() if math.isfinite(s["moved"])), default=0.0), 4),
           "area_mm2": round(sum(s["area"] for s in seen.values()), 4), "quiet": False}
    if any(not s["moved"] <= VISIBLE_MM for s in seen.values()) or out["area_mm2"] > VISIBLE_MM2:
        return out
    nets = [z.net(i) for z, i in zip(zones, ids)]
    for ly, s in seen.items():
        if not len(s["edges"]):
            continue
        sides = docs(ly)
        areas = [_by_size(f.get(ly, [])) for f in (fb, fh)]
        for box in _windows(s["edges"]):
            near = [c.around(box, WINDOW_MM) for c in sides]
            contact = [_touched(c.around(box, 0.2), net, a) for c, net, a in zip(sides, nets, areas)]
            if contact[0] != contact[1]:
                return {**out, "contacts": True}
            gaps: list[dict] = [{}, {}]
            for k, (c, items, uid, net) in enumerate(zip(sides, near, ids, nets)):
                mine = _near(s["all"][k], box, 0.05)
                others: dict[str, list] = {}
                for n, _, outline in items:
                    if n != net:
                        others.setdefault(n, []).append(_edges([outline]))
                for i, n, e in c.zones:
                    if i != uid and n != net:
                        others.setdefault(n, []).append(_near(e, box, WINDOW_MM))
                gaps[k] = {n: _apart(mine, np.vstack(e)) for n, e in others.items()}
            for n, d in gaps[1].items():
                was = gaps[0].get(n, math.inf)
                if d < was - NOISE_MM and d < WINDOW_MM:
                    return {**out, "closer": [n, None if math.isinf(was) else round(was, 4), round(d, 4)]}
    return {**out, "quiet": True}


def words(r: dict) -> str:
    """What a judged refill changed, for its `say`: "refilled, no visible change", "refilled in 2 pieces, before 1", …"""
    if r.get("quiet"):
        return "refilled, no visible change"
    if r.get("unmeasured"):
        return "refilled, too many edges moved to compare them"
    if "pieces" in r:
        was, now = r["pieces"]
        return f"refilled with {now} hole{'' if now == 1 else 's'}, before {was}" if r.get("holes") else f"refilled in {now} piece{'' if now == 1 else 's'}, before {was}"
    if r.get("contacts"):
        return "refilled, touches other pads, tracks or vias than before"
    if "closer" in r:
        net, was, now = r["closer"]
        return f"refilled, {now:.3f} mm from {net or 'copper without a net'}" + (f", before {was:.3f} mm" if was is not None else "")
    return f"refilled, edge moved {r['moved_mm']:.2f} mm" if r.get("moved_mm", 0) >= 0.005 else "refilled"


def annotate(changes: list[dict], base_text: str | None, head_text: str | None, err=print, both=None) -> None:
    """Judge every zone change whose copper was only refilled: sets its `refill` (see judge) and says what it found.
    The change's `_zone`: its uuids, before and after. `both`: the boards' Zones, when they are read already."""
    zones = [c for c in changes if c.get("kind") == "zone" and c.get("whats") == ["fill"] and c.get("_zone")]
    if not zones or not base_text or not head_text or len(base_text) + len(head_text) > 2 * MAX_TEXT:
        return
    both = both or (Zones(base_text), Zones(head_text))
    read: dict = {}
    budget = [MAX_EDGES]

    def docs(layer):
        if not read:
            read[None] = [read_kicad_copper(z.rest) for z in both]
        if layer not in read:
            read[layer] = [_Copper(d, z, layer) for d, z in zip(read[None], both)]
        return read[layer]

    for c in zones:
        if any(i not in z.blocks for i, z in zip(c["_zone"], both)):
            continue
        try:
            r = judge(both, c["_zone"], docs, budget)
        except Exception as e:  # noqa: BLE001  a review aid: an unjudged refill is listed like any change
            err(f"zone refill of {c.get('net') or 'a zone'} could not be compared: {e}")
            continue
        c["refill"] = {k: v for k, v in r.items() if v is not None}
        if r["quiet"]:
            c["_edges"] = [z.edge_keys(i) for z, i in zip(both, c["_zone"])]  # not counted as changed (areas.py)
        if isinstance(c.get("say"), dict):
            c["say"]["is"] = [[words(r), None, None]]
