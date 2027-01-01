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
            rings = []
            for poly in self.blocks[uuid].split("(filled_polygon")[1:]:
                on = _LAYER.search(poly)
                if on and on[1] == layer:
                    rings.append([(float(x), -float(y)) for x, y in _XY.findall(poly)])
            self._edges[uuid, layer] = _edges([x for x in rings if len(x) >= 3])
        return self._edges[uuid, layer]


def _fills(block: str) -> dict[str, list[cu.FillPolygon]]:
    """{layer: filled areas} in the board frame (y up)."""
    out: dict = {}
    for f in parse(block).children("filled_polygon"):
        pts = f.child("pts")
        ring = [(p.nums()[0], -p.nums()[1]) for p in pts.children("xy")] if pts is not None else []
        if len(ring) >= 3:
            out.setdefault(str(f.value("layer", "")), []).extend(cu.unfracture(ring))
    return out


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


def _to_edges(p: np.ndarray, e: np.ndarray) -> np.ndarray:
    """The distance of each point to the nearest edge."""
    if not len(e) or not len(p):
        return np.full(len(p), np.inf)
    out = []
    for q in np.array_split(p, max(1, len(p) * len(e) // 2_000_000)):
        a, d = e[None, :, :2], (e[:, 2:] - e[:, :2])[None]
        t = np.clip(((q[:, None] - a) * d).sum(2) / np.maximum((d * d).sum(2), 1e-18), 0, 1)[..., None]
        out.append(np.sqrt((((q[:, None] - a) - t * d) ** 2).sum(2)).min(1))
    return np.concatenate(out)


def _apart(a: np.ndarray, b: np.ndarray) -> float:
    """The smallest distance between two sets of edges that don't cross."""
    if not len(a) or not len(b):
        return math.inf
    return float(min(_to_edges(np.vstack([a[:, :2], a[:, 2:]]), b).min(), _to_edges(np.vstack([b[:, :2], b[:, 2:]]), a).min()))


def _along(e: np.ndarray, step: float = 0.2) -> np.ndarray:
    """Points on the edges: the ends and what is between them."""
    out = []
    for x1, y1, x2, y2 in e.tolist():
        n = min(200, max(2, int(math.hypot(x2 - x1, y2 - y1) / step) + 2))
        out.append(np.stack([np.linspace(x1, x2, n), np.linspace(y1, y2, n)], 1))
    return np.vstack(out) if out else np.zeros((0, 2))


def _between(old: np.ndarray, new: np.ndarray) -> float:
    """The area between the edges only the old fill has and those only the new one has: they close to loops."""
    after: dict = {}
    for x1, y1, x2, y2 in [*new.tolist(), *(old[:, [2, 3, 0, 1]]).tolist()]:
        after.setdefault((x1, y1), []).append((x2, y2))
    total = 0.0
    while after:
        start = at = next(iter(after))
        ring = []
        while after.get(at):
            nxt = after[at].pop()
            if not after[at]:
                del after[at]
            ring.append(at)
            at = nxt
            if at == start:
                break
        total += abs(cu.signed_area(ring)) if len(ring) > 2 else 0.0
    return total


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


def _touched(items, net, fill) -> dict[str, int]:
    """{item of the net: the filled area it has contact with}, areas counted by size."""
    order = sorted(range(len(fill)), key=lambda i: -cu.fill_area([fill[i]]))
    out = {}
    for n, name, outline in items:
        if n != net:
            continue
        p = np.asarray(outline, float)
        p = np.vstack([p, (p + np.roll(p, -1, axis=0)) / 2, p.mean(0)[None]])
        for rank, i in enumerate(order):
            if inside(p, [_edges([r]) for r in (fill[i].outline, *fill[i].holes)]).any():
                out[name] = rank
                break
    return out


# --- the judgement ---------------------------------------------------------------------------------------


def _compare(fb, fh) -> dict:
    """One layer's fill before and after: how far its edge moved, the area between, and its pieces."""
    eb, eh = _edges(_rings(fb)), _edges(_rings(fh))
    old, new = _only(eb, eh), _only(eh, eb)
    both = np.vstack([old, new])
    far = 0.0
    for mine, other in ((new, eb), (old, eh)):
        for box in _windows(mine):
            far = max(far, float(_to_edges(_along(_near(mine, box, 0)), _near(other, box, 5.0)).max(initial=0)))
    return {"moved": far, "area": _between(old, new) if len(both) else 0.0, "edges": both, "all": (eb, eh),
            "pieces": ((len(fb), len(fh)), (sum(len(f.holes) for f in fb), sum(len(f.holes) for f in fh)))}


def _windows(e: np.ndarray) -> list:
    """Boxes around the places where edges are."""
    items = [([min(a, c), min(b, d), max(a, c), max(b, d)], None) for a, b, c, d in e.tolist()]
    return [box for box, _ in geom.cluster(items, 0.5)] if items else []


def judge(zones: tuple[Zones, Zones], ids: tuple[str, str], docs) -> dict:
    """{"moved_mm", "area_mm2", "quiet"} of a zone's refill, and why it is not quiet: "pieces": [before, after],
    "contacts": true, or "closer": [net, mm before, mm after]. `docs(layer)`: both boards' _Copper there, read when needed."""
    fb, fh = (_fills(z.blocks[i]) for z, i in zip(zones, ids))
    layers = sorted(set(fb) | set(fh))
    seen = {ly: _compare(fb.get(ly, []), fh.get(ly, [])) for ly in layers}
    out = {"moved_mm": round(max((s["moved"] for s in seen.values() if math.isfinite(s["moved"])), default=0.0), 4),
           "area_mm2": round(sum(s["area"] for s in seen.values()), 4), "quiet": False}
    for s in seen.values():
        (a, b), (c, d) = s["pieces"]
        if a != b or c != d:
            return {**out, "pieces": [a, b] if a != b else [c, d], "holes": a == b or None}
    if any(not s["moved"] <= VISIBLE_MM for s in seen.values()) or out["area_mm2"] > VISIBLE_MM2:
        return out
    nets = [z.net(i) for z, i in zip(zones, ids)]
    for ly, s in seen.items():
        if not len(s["edges"]):
            continue
        sides = docs(ly)
        for box in _windows(s["edges"]):
            near = [c.around(box, WINDOW_MM) for c in sides]
            contact = [_touched([x for x in c.around(box, 0.2)], net, f.get(ly, [])) for c, net, f in zip(sides, nets, (fb, fh))]
            if contact[0] != contact[1]:
                return {**out, "contacts": True}
            gaps: list[dict] = [{}, {}]
            for k, (c, items, uid, net) in enumerate(zip(sides, near, ids, nets)):
                mine = _near(s["all"][k], box, 0.05)
                others = [(n, _edges([o])) for n, _, o in items if n != net] + [(n, _near(e, box, WINDOW_MM)) for i, n, e in c.zones if i != uid and n != net]
                for n, e in others:
                    gaps[k][n] = min(gaps[k].get(n, math.inf), _apart(mine, e))
            for n, d in gaps[1].items():
                was = gaps[0].get(n, math.inf)
                if d < was - NOISE_MM and d < WINDOW_MM:
                    return {**out, "closer": [n, None if math.isinf(was) else round(was, 4), round(d, 4)]}
    return {**out, "quiet": True}


def words(r: dict) -> str:
    """What a judged refill changed, for its `say`: "refilled, no visible change", "refilled in 2 pieces, before 1", …"""
    if r.get("quiet"):
        return "refilled, no visible change"
    if "pieces" in r:
        was, now = r["pieces"]
        return f"refilled with {now} hole{'' if now == 1 else 's'}, before {was}" if r.get("holes") else f"refilled in {now} piece{'' if now == 1 else 's'}, before {was}"
    if r.get("contacts"):
        return "refilled, touches other pads, tracks or vias than before"
    if "closer" in r:
        net, was, now = r["closer"]
        return f"refilled, {now:.3f} mm from {net or 'copper without a net'}" + (f", before {was:.3f} mm" if was is not None else "")
    return f"refilled, edge moved {r['moved_mm']:.2f} mm" if r.get("moved_mm", 0) >= 0.005 else "refilled"


def annotate(changes: list[dict], base_text: str | None, head_text: str | None, err=print) -> None:
    """Judge every zone change whose copper was only refilled: sets its `refill` (see judge) and says what it found.
    The change's `_zone`: its uuids, before and after."""
    zones = [c for c in changes if c.get("kind") == "zone" and c.get("whats") == ["fill"] and c.get("_zone")]
    if not zones or not base_text or not head_text or len(base_text) + len(head_text) > 2 * MAX_TEXT:
        return
    both = Zones(base_text), Zones(head_text)
    read: dict = {}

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
            r = judge(both, c["_zone"], docs)
        except Exception as e:  # noqa: BLE001  a review aid: an unjudged refill is listed like any change
            err(f"zone refill of {c.get('net') or 'a zone'} could not be compared: {e}")
            continue
        c["refill"] = {k: v for k, v in r.items() if v is not None}
        if r["quiet"]:
            c["_edges"] = [z.edge_keys(i) for z, i in zip(both, c["_zone"])]  # not counted as changed (areas.py)
        if isinstance(c.get("say"), dict):
            c["say"]["is"] = [[words(r), None, None]]
