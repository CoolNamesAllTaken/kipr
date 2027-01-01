"""What a layer draws differently although no listed change says so.

The change list must account for every difference. A text with a variable (`${REVISION}`), a table, a moved field of a
part: the board's items are compared without them, the plots show them. So each difference between the two plots of a
layer (areas.py) is looked up among the changes: a part's own drawing by its reference, a zone's by its edges, anything
else by where it is. What is left gets a line of its own, "Layer F.SilkS: also differs in 2 places".
"""

from __future__ import annotations

import numpy as np

from boarddd.io.kicad.sexpr import parse
from boarddd.io.kicad.pcb import shape_points

from . import areas, board, geom
from .fingerprint import of

# differences of a footprint that its drawing does not show, or that are folded away as minor
NOT_DRAWN = {"model", "model_format", "attributes", "locked", "footprint_library", "fields_minor"}
MASK = ("solder_mask", "pad_to_mask", "allow_soldermask", "tenting", "covering", "plugging", "capping", "filling")


def _item_boxes(it) -> list[list[float]]:
    """Boxes that hold all a track, via, drawing or text draws."""
    if it.kind in ("track", "via"):
        return [geom.grow(it.box, 0.05)] if it.box else []
    n = parse(it.key)
    if it.kind == "text":
        return [b for b in (board.text_reach(n, it.text),) if b]
    out = [it.box]
    wide = n.child("stroke").num("width", 0) if n.child("stroke") is not None else n.num("width", 0)
    if n.name == "dimension":
        wide = 2 * abs(n.num("height", 0)) + 10
        out += [board.text_reach(t, str(t.arg(0, ""))) for t in n.children("gr_text")]
    else:
        out.append(geom.box_of(shape_points(n)))
    return [geom.grow(b, wide / 2 + 0.05) for b in out if b]


class Said:
    """What the changes of a board are about, as far as it is drawn. `zones`: both boards' refill.Zones, or None."""

    def __init__(self, changes: list[dict], zones):
        self.refs: set[str] = set()
        self.boxes: list = []  # (layers it is on, None: any; box)
        self.setup: list[str] = []
        self.zones = [(z, uuid) for c in changes for z, uuid in zip(zones or (), c.get("_zone") or ()) if uuid in getattr(z, "blocks", ())]
        self._edges: dict = {}
        for c in changes:
            self.setup += c.get("_setup") or []
            items = c.get("_of") or []
            if c.get("minor") or not items:
                continue
            if c["kind"] in ("track", "via", "graphic", "text", "outline"):
                self.boxes += [(None if it.kind == "via" else set(it.layers), b) for it in items for b in _item_boxes(it)]
            elif c.get("whats") is None or set(c["whats"]) - NOT_DRAWN:  # a footprint, or a panel's fiducials and holes
                self.boxes += [(None, b) for f in items for b in board.reach(f)]
                if "·" not in (c.get("ref") or ""):  # else other copies have the same reference
                    self.refs.update(f.ref for f in items if f.ref)

    def edges(self, layer: str) -> set:
        if not self._edges:
            for z, uuid in self.zones:
                for ly, keys in z.edge_keys(uuid).items():
                    self._edges.setdefault(ly, set()).update(keys)
            self._edges.setdefault("", set())
        return self._edges.get(layer, set())

    def left(self, bits: list, layer: str, origin=(0.0, 0.0)) -> list:
        """The differences of a layer that no change is about."""
        mask = layer.endswith(".Mask") and any(k.startswith(MASK) for k in self.setup)
        paste = layer.endswith(".Paste") and any(k.startswith("pad_to_paste") for k in self.setup)
        edges = self.edges(layer) if any(x.edge for x in bits) else ()
        bits = [x for x in bits if not (x.parts & self.refs) and x.edge not in edges and not ((mask or paste) and (x.parts or x.kind != "draw"))]
        boxes = np.array([b for on, b in self.boxes if on is None or layer in on or any(o.startswith(("*.", "F&B.")) for o in on)], float).reshape(-1, 4)
        if not bits or not len(boxes):
            return bits
        ox, oy = origin
        at = np.array([[x.box[0] + ox, oy - x.box[3], x.box[2] + ox, oy - x.box[1]] for x in bits])
        into = np.zeros(len(bits), bool)
        for k in range(0, len(boxes), 256):
            b = boxes[k:k + 256]
            into |= (np.all(at[:, None, :2] >= b[None, :, :2] - 0.02, axis=2) & np.all(at[:, None, 2:] <= b[None, :, 2:] + 0.02, axis=2)).any(1)
        return [x for x, hit in zip(bits, into) if not hit]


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
