"""A board file for comparing: boarddd's items (`boarddd.io.kicad.pcb`), and what those leave out of a footprint or zone.

boarddd keeps a zone's fill as Python's hash(), another number in every process. An id made from it would be another one
in every run, so `load` puts a fingerprint of the fill's text there. `node` reads a listed footprint again when more
of it is wanted: where its texts stand, which the items don't say.
"""

from __future__ import annotations

import hashlib
import re

from boarddd.io.kicad import pcb
from boarddd.io.kicad.sexpr import Node, dumps, parse

from . import geom

_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_BLOCK = re.compile(r"^([ \t]*)\((zone|footprint)\b", re.M)
# not what a footprint is, but what it is connected or linked to (the netlist has that)
LINKS = ("uuid", "tstamp", "path", "sheetname", "sheetfile", "net", "pinfunction", "pintype")


def _blocks(text: str) -> dict[str, list[str]]:
    """{"zone" | "footprint": the text of each on the board, in order}, from the line breaks KiCad writes."""
    out: dict = {"zone": [], "footprint": []}
    at = 0
    for m in _BLOCK.finditer(text):
        if m.start() < at:
            continue  # a zone in a footprint
        end = text.find(f"\n{m[1]})", m.end())
        if end < 0:
            return {"zone": [], "footprint": []}
        at = end + len(m[1]) + 2
        block = text[m.start():at]
        bare = _STRING.sub("", block)
        if bare.count("(") != bare.count(")"):
            return {"zone": [], "footprint": []}
        out[m[2]].append(block)
    return out


def _fill(zone: str | Node) -> str:
    """A fingerprint of a zone's filled areas."""
    if isinstance(zone, Node):
        fills = [dumps(f) for f in zone.children("filled_polygon")]
    else:
        fills = zone.split("(filled_polygon")[1:]
    return hashlib.sha256("\n".join(" ".join(f.split()) for f in fills).encode("utf-8", "surrogatepass")).hexdigest()


def load(text: str) -> pcb.PcbFile:
    board = pcb.load(text)
    blocks: dict = _blocks(text)
    if len(blocks["zone"]) != len(board.zones) or len(blocks["footprint"]) != len(board.footprints):  # not as KiCad writes it
        root = parse(text)
        blocks = {k: root.children(k) for k in blocks}
    for z, block in zip(board.zones, blocks["zone"]):
        z.fill = _fill(block)
    for f, block in zip(board.footprints, blocks["footprint"]):
        f.source = block
    return board


def node(f) -> Node | None:
    """A footprint as it is in the file; None for one that `load` did not read."""
    src = getattr(f, "source", None)
    if isinstance(src, str):
        src = f.source = parse(src)
    return src


def _hidden(n: Node) -> bool:
    eff = n.child("effects")
    return n.flag("hide") or (eff is not None and eff.flag("hide"))


def drawn(n: Node | None, drop=LINKS) -> str:
    """Everything one can see of a footprint or symbol, as text: of a hidden field only its name and value."""
    if n is None:
        return ""
    parts = []
    for c in n[1:]:
        if isinstance(c, Node) and c.name in drop:
            continue
        if isinstance(c, Node) and c.name in ("property", "fp_text") and _hidden(c):
            parts.append(dumps(Node([c[0], *c.atoms()])))
        else:
            parts.append(dumps(c, drop=drop))
    return " ".join(parts)


def text_reach(n: Node, text: str, at=(0.0, 0.0), rot: float = 0.0) -> list[float] | None:
    """A box that a text surely stays in, however it is justified or turned. A variable in it may be any length."""
    if n.child("at") is None:
        return geom.grow(geom.box_of([(x, y) for c in n.children() if c.name in ("start", "end") for x, y in [c.nums()[:2]]]
                                     + [tuple(p.nums()[:2]) for p in (n.child("pts") or Node()).children("xy")]), 1.0)
    x, y, a = (n.child("at").nums() + [0, 0, 0])[:3]
    dx, dy = geom.rotate(x, y, rot)
    eff = n.child("effects")
    font = eff.child("font") if eff is not None else None
    h, w = ((font.nums("size") if font is not None else None) or [1.0, 1.0])[:2]
    lines = text.split("\n")
    wide = max([len(ln) for ln in lines] + [60 if "${" in text else 1]) * w * 1.2 + w
    tall = len(lines) * h * 1.8 + h
    half = (max(wide, tall),) * 2 if rot % 180 or a % 180 else (wide, tall)
    return [at[0] + dx - half[0], at[1] + dy - half[1], at[0] + dx + half[0], at[1] + dy + half[1]]


def reach(f) -> list[list[float]]:
    """Boxes that hold everything a footprint draws: its body, its pads and its texts."""
    out = [geom.grow(f.box, 0.5)] if f.box else []
    n = node(f)
    if n is None:
        return out
    for c in n.children():
        if c.name in ("property", "fp_text", "fp_text_box") and not _hidden(c):
            text = str(c.arg(0 if c.name == "fp_text_box" else 1, ""))
            out.append(text_reach(c, text.replace("${REFERENCE}", f.ref).replace("${VALUE}", f.value), (f.x, f.y), f.rot))
        elif c.name == "pad" and c.child("at") is not None:
            x, y = geom.rotate(*c.child("at").nums()[:2], f.rot)
            r = max(c.nums("size") or [0]) + 0.5
            out.append([f.x + x - r, f.y + y - r, f.x + x + r, f.y + y + r])
        elif c.name.startswith("fp_"):
            pts = [geom.rotate(*p, f.rot) for p in pcb.shape_points(c)]
            if pts:
                out.append(geom.grow([f.x + min(p[0] for p in pts), f.y + min(p[1] for p in pts), f.x + max(p[0] for p in pts), f.y + max(p[1] for p in pts)], 0.5))
    return [b for b in out if b]
