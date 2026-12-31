"""Where every part and net of one side is: the index behind the viewer's "Find part or net".

One compact JSON per side, OUT/p/<slug>/find/{base,head}.json (docs/CONTRACT-project.md, "Find"): each part
with its symbols' boxes and each net with its pins and its places on the sheets. A place is one connected
piece of drawing (wires, pins, labels, power symbols that touch): a net joined by labels or power symbols
has several. The copper is not repeated here: KiCad's gerbers name the net of every pad, track, via and zone.
"""

from __future__ import annotations

import re
from collections import Counter

from . import geom
from .sch import Connectivity, SchematicSet, is_pin_anchor

LABEL_SUBS = ("label", "global_label", "hierarchical_label")
_NET = re.compile(r'\(net\s+(?:\d+\s+)?"((?:[^"\\]|\\.)*)"\s*\)')


def net_names(pcb_text: str) -> set[str]:
    """Every net a board file names: on pads, tracks, vias and zones, so also one that no pad is on."""
    return {re.sub(r"\\(.)", r"\1", n) for n in set(_NET.findall(pcb_text))} - {""}


def _num(v: float):
    v = round(v, 2)
    return int(v) if v == int(v) else v


def _box(b) -> list:
    return [_num(b[0]), _num(b[1]), _num(b[2] - b[0]), _num(b[3] - b[1])]


def _is_part(sym) -> bool:
    return bool(sym.ref) and not sym.power and not sym.ref.startswith("#") and not sym.ref.endswith("?")


class _Names:
    """The net name of each piece of drawing: by the netlist when it has pins, else the name of what it is
    connected to by labels, power symbols and sheet pins (a wire between two sheet pins has no pin itself)."""

    def __init__(self, schem: SchematicSet, conns: list[Connectivity], pin_net: dict[str, str]):
        self.pin_net, self.conns = pin_net, conns
        self._parent: dict = {}
        index = {s.path: i for i, s in enumerate(schem.sheets)}
        for i, (sheet, c) in enumerate(zip(schem.sheets, conns)):
            for g, anchors in c.anchors.items():
                for a in anchors:
                    if is_pin_anchor(a) or a == "power:PWR_FLAG":  # a flag names no net
                        continue
                    kind, _, name = a.partition(":")
                    if kind in ("power", "global"):
                        self._union((i, g), ("global", name))
                    elif kind in ("label", "hier"):
                        self._union((i, g), ("sheet", i, name))
            for sub in sheet.subsheets:
                child = index.get(f"{sheet.path}/{sub.uuid}")
                if child is not None:
                    for name, g in c.sheet_pin_groups(sub).items():
                        self._union((i, g), ("sheet", child, name))
        self._votes: dict = {}
        for i, c in enumerate(conns):
            for g in c.anchors:
                self._votes.setdefault(self._find((i, g)), Counter()).update(self._own(i, g))

    def _own(self, i, g) -> list[str]:
        return [self.pin_net[a] for a in self.conns[i].anchors.get(g, ()) if a in self.pin_net]

    def _find(self, a):
        self._parent.setdefault(a, a)
        while self._parent[a] != a:
            self._parent[a] = self._parent[self._parent[a]]
            a = self._parent[a]
        return a

    def _union(self, a, b):
        ra, rb = self._find(a), self._find(b)
        if ra != rb:
            self._parent[ra] = rb

    def name(self, i: int, g) -> str | None:
        votes = Counter(self._own(i, g)) or self._votes.get(self._find((i, g)))
        return min(votes, key=lambda n: (-votes[n], n)) if votes else None


def _pieces(sheet, c: Connectivity) -> dict:
    """{group: {"segs", "pins", "boxes", "count"}}: what touches on the sheet (`c`: not joined by names)."""
    out: dict = {}

    def piece(g):
        return out.setdefault(g, {"segs": [], "pins": [], "boxes": [], "count": 0})

    for e in sheet.elements:
        g = c.group_of(e)
        if g is None:
            continue
        if e.sub == "wire":
            piece(g)["segs"] += [(*a, *b) for a, b in zip(e.pts, e.pts[1:])]
        elif e.sub in LABEL_SUBS and e.box:
            piece(g)["boxes"].append(e.box)
    for sym in sheet.symbols:
        groups = c.pin_groups(sym)
        for num, x, y in sym.pins:
            if num not in groups:
                continue
            p = piece(groups[num])
            p["pins"].append((x, y))
            if sym.power:
                p["boxes"] += [sym.box] if sym.box else []
            elif _is_part(sym):
                p["count"] += 1
    for sub in sheet.subsheets:
        groups = c.sheet_pin_groups(sub)
        for name, x, y in sub.pins:
            if name in groups:
                piece(groups[name])["pins"].append((x, y))
    return out


def index(schem: SchematicSet | None, nets: dict[str, set[str]] | None, board_nets: dict[str, set[str]] | None = None) -> dict:
    """The index of one side. `nets`: {net: {"REF.PIN"}} of the schematic, `board_nets` of the board (a net
    only the board has is listed too, without a place; without pins when no pad is on it)."""
    nets, board_nets = nets or {}, board_nets or {}
    out_nets: dict[str, dict] = {}
    for source in (nets, board_nets):
        for name, pins in source.items():
            if name and name not in out_nets:
                out_nets[name] = {"pins": sorted(pins), "at": []}
    parts: dict[str, dict] = {}
    sheets = schem.sheets if schem is not None else []
    if sheets:
        conns = [Connectivity(s, join_names=False) for s in sheets]
        names = _Names(schem, conns, {p: n for n, pins in nets.items() for p in pins})
        for i, sheet in enumerate(sheets):
            for sym in sheet.symbols:
                if not _is_part(sym) or not sym.box:
                    continue
                part = parts.setdefault(sym.ref, {"value": sym.value, "footprint": sym.footprint, "at": []})
                part["at"].append([i, *_box(sym.box)])
            places: dict[str, list] = {}
            for g, p in _pieces(sheet, conns[i]).items():
                name = names.name(i, g)
                if name is None:
                    continue
                pts = [q for s in p["segs"] for q in (s[:2], s[2:])] + p["pins"]
                box = geom.union(geom.box_of(pts), *p["boxes"])
                if box is None:
                    continue
                place = {"s": i, "box": _box(box)}
                if p["segs"]:
                    place["wires"] = [_num(v) for s in p["segs"] for v in s]
                if p["pins"]:
                    place["pins"] = [_num(v) for q in sorted(set(p["pins"])) for v in q]
                if p["boxes"]:
                    place["boxes"] = [_box(b) for b in p["boxes"]]
                places.setdefault(name, []).append((-p["count"], box[1], box[0], place))
            for name, found in places.items():
                net = out_nets.setdefault(name, {"pins": [], "at": []})
                net["at"] += [x[3] for x in sorted(found, key=lambda x: x[:3])]   # the piece with most pins first
    return {"sheets": [s.id for s in sheets], "parts": parts, "nets": out_nets}
