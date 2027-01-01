"""A board file for comparing: boarddd's items (`boarddd.io.kicad.pcb`), and what those leave out of a footprint or zone.

Whatever boarddd leaves out (tables, barcodes, images) is in `others`, so that nothing of the file is lost.

boarddd keeps a zone's fill as Python's hash(), another number in every process. An id made from it would be another one
in every run, so `load` puts a fingerprint of the fill's text there. `node` reads a listed footprint again when more
of it is wanted: where its texts stand, which the items don't say.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np
from boarddd.io.kicad import pcb
from boarddd.io.kicad.sexpr import Atom, Node, dumps, parse

from . import geom, stack
from .normal import normal, rest

_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_TOP = re.compile(r"([ \t]+)\((\w+)")
_VAR = re.compile(r"\$\{([^${}]+)\}")
# not what a footprint is, but what it is connected or linked to (the netlist has that)
LINKS = ("uuid", "tstamp", "path", "sheetname", "sheetfile", "net", "pinfunction", "pintype")
# what of a board file is compared by itself (diff_pcb.py), or is no part of the board: the program that wrote it
_READ = {"segment", "arc", "via", "zone", "footprint", "gr_text", "gr_text_box", "dimension", "gr_line", "gr_rect", "gr_circle", "gr_arc", "gr_poly",
         "gr_curve", "gr_bbox", "layers", "title_block", "net", "version", "generator", "generator_version", "host", "general", "setup"}
# the same in the plots of both sides
_SAME = {"LAYER", "KICAD_VERSION", "CURRENT_DATE", "#", "##"}
# a footprint's variables that are about itself: another value is another footprint
_OWN = {"REFERENCE", "VALUE", "FOOTPRINT_NAME", "FOOTPRINT_LIBRARY", "LAYER"}


MAX_TEXT = 100_000  # characters that variables may add to one text


@dataclass
class Other:
    """Something on the board that boarddd leaves out: a table, a barcode, an image, whatever a later KiCad adds."""
    name: str
    uuid: str
    layers: list[str]  # empty: nothing that is drawn
    key: str  # all of it, without uuids
    box: list[float] | None
    text: str  # what it says; a table's cells one per line
    net: str = ""


def _blocks(text: str) -> list[tuple[str, str]] | None:
    """[(name, text)] of everything directly on the board, from the line breaks KiCad writes; None when they are others."""
    out = []
    at = text.find("\n") + 1
    first = _TOP.match(text, at)
    if not text.startswith("(kicad_pcb") or not first:
        return None
    close = f"\n{first[1]})"
    while m := _TOP.match(text, at):
        if m[1] != first[1]:
            return None
        end = text.find("\n", at)
        block = text[at:end if end >= 0 else len(text)]
        bare = _STRING.sub("", block)
        if bare.count("(") != bare.count(")"):
            end = text.find(close, at)
            if end < 0:
                return None
            end += len(close)
            block = text[at:end]
            bare = _STRING.sub("", block)
            if bare.count("(") != bare.count(")"):
                return None
        out.append((m[2], block))
        at = end + 1
        while text[at:at + 1] in ("\n", "\r"):
            at += 1
    return out if text[at:].strip() == ")" else None


def _fill(zone: str | Node) -> str:
    """A fingerprint of a zone's filled areas."""
    if isinstance(zone, Node):
        fills = [dumps(f) for f in zone.children("filled_polygon")]
    else:
        fills = zone.split("(filled_polygon")[1:]
    return hashlib.sha256("\n".join(" ".join(f.split()) for f in fills).encode("utf-8", "surrogatepass")).hexdigest()


def _walk(n: Node):
    yield n
    for c in n.children():
        yield from _walk(c)


def _other(n: Node) -> Other:
    layers, pts, words = [], [], []
    for c in _walk(n):
        if c.name in ("layer", "layers"):
            layers += [str(a) for a in c.atoms()]
        elif c.name in ("start", "end", "at", "xy", "center", "mid") and len(c.nums()) >= 2:
            pts.append(tuple(c.nums()[:2]))
        elif c.name in ("table_cell", "text", "barcode") and c.atoms():
            words.append(str(c.arg(0, "")))
    if n.name == "property":  # a text variable of the project, kept in the board: its name and value
        words = [str(n.arg(0, "")), str(n.arg(1, ""))]
    drawn = n.name not in ("group", "generated")  # those only hold what is listed itself
    return Other(n.name, str(n.value("uuid", "") or ""), sorted(set(layers)) if drawn else [], normal(n) or "", geom.box_of(pts) if pts else None, "\n".join(words))


def load(text: str) -> pcb.PcbFile:
    board = pcb.load(text)
    found: list = _blocks(text) or []
    by = lambda name: [b for n, b in found if n == name]  # noqa: E731
    if len(by("zone")) != len(board.zones) or len(by("footprint")) != len(board.footprints):  # not as KiCad writes it
        found = [(c.name, c) for c in parse(text).children()]
    for z, block in zip(board.zones, by("zone")):
        z.fill = _fill(block)
        n = parse(f"(zone {z.settings})")
        z.settings = " ".join(sorted(x for x in map(normal, n.children()) if x))
        if "(teardrop" in z.settings:  # KiCad's own; the name it gave them is gone since KiCad 10
            z.name = ""
            z.settings = re.sub(r" \((?:island_area_min|thermal_gap|thermal_bridge_width) [^()]*\)", "", z.settings)  # it has no use for them
        z.layers = [y for x in z.layers for y in ((x.replace("F&B.", "F."), x.replace("F&B.", "B.")) if "F&B." in x else (x,))]
    for f, block in zip(board.footprints, by("footprint")):
        f.source = f.text = block
    board.setup_key = {k: v if k == "stackup" else normal(parse(v)) for k, v in board.setup_key.items()}
    board.setup_key = {k: v for k, v in board.setup_key.items() if v}
    _routing(board, [b for n, b in found if n in ("segment", "arc", "via")])
    board.others = []
    for name, block in found:
        if name not in _READ:
            board.others.append(_other(parse(block) if isinstance(block, str) else block))
        elif name in ("general", "setup"):  # of these, what is not read
            n = parse(block) if isinstance(block, str) else block
            for c in n.children():
                if (name, c.name) not in (("general", "thickness"),) and (name == "general" or c.name == "pcbplotparams"):
                    board.others.append(Other(c.name, "", [], normal(c) or "", None, ""))
    board.others = [o for o in board.others if o.key]
    return board


_TRACK = frozenset(("start", "mid", "end", "width", "layer", "layers", "net", "net_name", "uuid", "tstamp"))
_VIA = frozenset(("at", "size", "drill", "layers", "net", "net_name", "uuid", "tstamp"))
_TENTING = re.compile(r"\(tenting(?: \(back (\w+)\))?(?: \(front (\w+)\))?\)")


def _tenting(text: str) -> dict[str, str | None]:
    """{"B.Mask": "no", "F.Mask": None} of a via or of the board: None where it says nothing."""
    m = _TENTING.search(text)
    return dict(zip(("B.Mask", "F.Mask"), m.groups() if m else (None, None)))


def _routing(board: pcb.PcbFile, blocks: list) -> None:
    """What boarddd's keys of tracks and vias leave out (the solder mask, other sizes on other layers, whatever a later KiCad
    adds), and the layers where each one surely draws."""
    items = [it for it in board.items if it.kind in ("track", "via")]
    strict = frozenset(k for k in ("covering", "plugging", "capping", "filling") if "yes" in board.setup_key.get(k, ""))
    whole = _tenting(board.setup_key.get("tenting", ""))
    for it, block in zip(items, blocks):
        via = it.kind == "via"
        it.more = rest(block, _VIA if via else _TRACK, strict)
        it.key = it.key.removesuffix(" locked") + (f" | {it.more}" if it.more else "")
        it.draws = set(it.layers)
        if via:
            at = [board.copper.index(x) for x in it.layers if x in board.copper]
            span = board.copper[min(at):max(at) + 1] if at else []
            it.tented = _tenting(it.more)  # None: as the board has it
            open_ = {m for m, v in it.tented.items() if (v or whole[m]) == "no"}
            it.draws = {*span, *(x for x in open_ if x[0] + ".Cu" in span), stack.span_id(it.layers[0], it.layers[-1], board.copper) if it.layers else "PTH"}


def whole(it) -> str:
    """All there is of an item, in one form: what its change is made of."""
    if isinstance(it, Other) or it.kind in ("track", "via"):
        return it.key
    if getattr(it, "_whole", (None,))[0] != it.key:
        it._whole = it.key, f"{normal(parse(it.key), drop={'net', 'net_name'})} {it.net}"
    return it._whole[1]


def footprint(f) -> str:
    """All there is of a footprint, in one form: hidden fields with their places, too."""
    n = node(f)
    return " ".join(sorted(x for x in (normal(c, drop=set(LINKS)) for c in n.children() if c.name not in LINKS) if x)) if n is not None else ""


def _seen(n: Node, drop) -> list[Node]:
    out = []
    for c in n.children():
        if c.name in drop:
            continue
        if c.name in ("property", "fp_text") and _hidden(c):
            c = Node([c[0], *c.atoms()])
        elif any(isinstance(x, Node) and x.name in drop for x in c):
            c = Node([x for x in c if not (isinstance(x, Node) and x.name in drop)])
        out.append(c)
    return out


_JUDGED = {"at", "layer", "attr", "locked", "model", "descr", "tags", "version", "generator", "generator_version", "embedded_fonts", "units", "pad",
           "fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_curve", "fp_bbox", "fields_autoplaced"}


# of a footprint's items, those that KiCad writes in the board's frame and not in the footprint's
_ON_BOARD = {"zone", "dimension", "point", "image", "barcode"}
_PLACES = {"at", "xy", "start", "mid", "end", "center"}
_TURNS = {"pad", "barcode"}  # and those with an angle of their own; a text's is the same upside down
_CLOSED = {"fp_poly", "fp_rect", "fp_text_box", "table_cell"}
SAME_PLACE = 1e-5  # mm; KiCad rounds each place to 0.000001 after a turn
_QUOTED_OR_NUMBER = re.compile(r'"(?:[^"\\]|\\.)*"|(?<=[ (])-?\d+(?:\.\d+)?(?:e-?\d+)?(?=[ )])')


def looks_changed(b, h) -> tuple[bool, bool]:
    """Whether (the pads, anything else drawn or set) of a footprint differ beside what diff_pcb.fp_whats looks at: where its
    texts stand and how, clearances, keepouts, ... All of it in the footprint's own frame: that it was moved or turned is no
    change of its drawing."""
    if node(b) is None or node(h) is None:
        return b.pads_key != h.pads_key, b.graphics_key != h.graphics_key
    moved = (b.x, b.y, b.rot) != (h.x, h.y, h.rot)
    (bp, bo), (hp, ho) = _look(b, moved), _look(h, moved)
    return not _alike(bp, hp), not _alike(bo, ho)


def _look(f, moved: bool) -> tuple[list[str], list[str]]:
    pads, others = [], []
    at = node(f).child("at")
    place = tuple((at.nums() + [0, 0, 0])[:3]) if at is not None else (f.x, f.y, f.rot)  # f's own are rounded to 0.0001 mm
    for c in _seen(node(f), LINKS):
        if c.name == "pad":
            pads.append(_own(place, c))
        elif c.name in ("property", "fp_text"):
            if c.child("at") is not None and not _hidden(c):  # its value is compared as a field
                name = str(c.arg(0)).capitalize() if c.name == "fp_text" else str(c.arg(0))
                text = [c.arg(1, "")] if c.name == "fp_text" and c.arg(0) == "user" else []
                others.append(_own(place, Node([Atom("text"), name, *text, *c.children()])))
        elif c.name not in _JUDGED or c.name.startswith("fp_"):
            if moved and c.name == "zone":  # a fill is cut out anew where the part stands now
                c = Node([x for x in c if not (isinstance(x, Node) and x.name.startswith("fill") and x.name != "fill")])
            others.append(_own(place, c))
    return pads, [x for x in others if x]


def _from_one_corner(pts: Node) -> Node:
    """A closed outline, begun at the corner that lies farthest in one direction: KiCad begins where the part's last turn put it."""
    ends = [(x if x.name == "xy" else x.child("start") or x).nums() for x in pts.children()]
    if not ends or any(len(e) < 2 for e in ends):
        return pts
    first = min(range(len(ends)), key=lambda i: ends[i][0] + 0.6180339 * ends[i][1])  # no edge on a grid runs across that
    return Node([pts[0], *pts.children()[first:], *pts.children()[:first]])


def _numbers(name: str, *values: float) -> Node:
    return Node([Atom(name), *(Atom(f"{v:.6f}") for v in values)])


def _own(place, c: Node) -> str:
    """An item of a footprint in the footprint's own frame, in one form."""
    if c.name == "dimension":
        c = _dimension(c)
    at, board_s = c.child("at"), c.name in _ON_BOARD
    fx, fy, rot = place

    def own(x: float, y: float) -> tuple[float, float]:
        return geom.rotate(x - fx, y - fy, -rot) if board_s else (x, y)

    def angle(a: float, full: int) -> float:
        return round(round((a - rot) % full, 4) % full, 4)

    def to(n: Node, top=False) -> Node:
        if n.name in _PLACES and len(n.nums()) >= 2:
            x, y, *turn = n.nums()
            return _numbers(n.name, *own(x, y), *([angle(turn[0], 180)] if turn else []))
        if n.name == "across":  # a direction
            return _numbers(n.name, *geom.rotate(*n.nums()[:2], -rot))
        two = {x.name: x.nums() for x in n.children() if x.name in ("start", "end")} if n.name in ("fp_rect", "fp_text_box", "table_cell") else {}
        out = [to(x) if isinstance(x, Node) else x for x in n if not (top and x is at) and not (len(two) == 2 and isinstance(x, Node) and x.name in two)]
        if len(two) == 2:  # turned by an odd angle KiCad writes its four corners
            (x0, x1), (y0, y1) = (sorted(v) for v in zip(two["start"][:2], two["end"][:2]))
            r = (n.nums("radius") or [0])[0]
            k = r * (1 - math.sqrt(0.5))
            corners = ((x0, y0, 1, 1), (x1, y0, -1, 1), (x1, y1, -1, -1), (x0, y1, 1, -1))
            if r:  # and a rounded one as four arcs
                ends = [((x, y + v * r), (x + k * u, y + v * k), (x + u * r, y))[::u * v] for x, y, u, v in corners]
                out = [x for x in out if not (isinstance(x, Node) and x.name == "radius")]
                out.append(Node([Atom("pts"), *(Node([Atom("arc"), *(_numbers(name, *q) for name, q in zip(("start", "mid", "end"), e))]) for e in ends)]))
            else:
                out.append(Node([Atom("pts"), *(_numbers("xy", x, y) for x, y, *_ in corners)]))
        if n.name == "fp_rect":
            out[0] = Atom("fp_poly")
        if n.name in _CLOSED:
            out = [_from_one_corner(x) if isinstance(x, Node) and x.name == "pts" else x for x in out]
        return Node(out)
    stands = ""
    if at is not None:
        x, y, a = (at.nums() + [0, 0, 0])[:3]
        stands = " {:.6f} {:.6f} {} ".format(*own(x, y), 0 if c.name in ("image", "point") else angle(a, 360 if c.name in _TURNS else 180))
    text = normal(to(c, True))
    return f"{text}{stands}" if text or stands else ""


def _dimension(c: Node) -> Node:
    """Without what KiCad makes from the rest each time it opens the board: the measured value and where it stands."""
    style = c.child("style") or Node()
    kind, mode, along = (str(x.arg(0)) if x is not None else "" for x in (c.child("type"), style.child("text_position_mode"), style.child("keep_text_aligned")))
    out = []
    upright = str((c.child("orientation") or Node([Atom("")])).arg(0, 0)).split(".")[0] == "1"
    for x in c:
        name = x.name if isinstance(x, Node) else ""
        if name == "gr_text":
            measured, by_hand = kind in ("aligned", "orthogonal"), mode.split(".")[0] == "2"
            x = Node([y if not isinstance(y, Node) or y.name != "at" else _numbers("at", *y.nums()[:2 if along else 3]) for y in x
                      if not measured or y is x[0] or isinstance(y, Node) and (y.name != "at" or by_hand)])
        elif name == "orientation":
            continue
        elif name == "height" and kind == "orthogonal":  # along x or y of the board
            x = _numbers("across", *((x.nums()[0], 0.0) if upright else (0.0, x.nums()[0])))
        out.append(x)
    return Node(out)


def _alike(a: list[str], b: list[str]) -> bool:
    """Whether two lists of items are the same but for KiCad's rounding."""
    if len(a) != len(b):
        return False
    one, two = Counter(a), Counter(b)
    left: tuple[dict, dict] = {}, {}
    for side, only in zip(left, (one - two, two - one)):
        for x in only.elements():
            numbers: list[float] = []

            def take(m):
                if m[0][0] == '"':
                    return m[0]
                numbers.append(float(m[0]))
                return "#"
            side.setdefault(_QUOTED_OR_NUMBER.sub(take, x), []).append(numbers)
    if {k: len(v) for k, v in left[0].items()} != {k: len(v) for k, v in left[1].items()}:
        return False
    for k, mine in left[0].items():
        other = np.array(left[1][k], float).reshape(len(mine), -1)
        free = np.ones(len(mine), bool)
        for x in np.array(mine, float).reshape(len(mine), -1):
            at = np.flatnonzero(free & np.all(np.abs(other - x) <= SAME_PLACE, axis=1))
            if not len(at):
                return False
            free[at[0]] = False
    return True


def expand(text: str, values: dict[str, str]) -> tuple[str, bool]:
    """A text with its variables replaced; and whether all of them are known."""
    known, room = True, MAX_TEXT

    def one(m):
        nonlocal known, room
        if m[1] in _SAME:
            return m[0]
        if m[1] in values and len(values[m[1]]) <= room:  # a variable of many variables would grow without end
            room -= len(values[m[1]])
            return values[m[1]]
        known = False
        return m[0]
    for _ in range(4):  # a variable in a variable
        known, was = True, text
        text = _VAR.sub(one, text)
        if text == was:
            break
    return text, known


def resolve(board: pcb.PcbFile, project: dict[str, str]) -> None:
    """Fill the text variables in, so that a text which reads differently is a different text. `project`: those of the
    project. What no value is known for is in `board.unknown`: nobody can say whether it reads the same."""
    values = {"REVISION": board.title.get("rev", ""), "ISSUE_DATE": board.title.get("date", ""), "TITLE": board.title.get("title", ""), "COMPANY": board.title.get("company", "")}
    values |= {f"COMMENT{i}": board.title.get(f"comment{i}", "") for i in range(1, 10)} | project
    for f in board.footprints:  # ${R1:VALUE}
        values |= {f"{f.ref}:{k}": v for k, v in {**f.fields, "REFERENCE": f.ref, "VALUE": f.value}.items()} if f.ref else {}
    board.values = values
    board.unknown = []
    for it in [*board.items, *board.others]:
        if "${" not in it.key:
            continue
        shown, known = expand(it.key, {k: v.replace("\\", "\\\\").replace('"', '\\"') for k, v in values.items()})
        if shown != it.key and (not isinstance(it, Other) or it.layers):
            it.key, it.text = shown, expand(it.text, values)[0]
        if not known:
            board.unknown.append(it)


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


# of a footprint, what no plot of a layer shows
_UNPLOTTED = (*LINKS, "model", "attr", "locked", "descr", "tags", "embedded_fonts", "embedded_files", "layer", "at", "units")


def reads(f, values: dict[str, str]) -> tuple[str, bool]:
    """What plots can show of a footprint, with its variables filled in, and whether all of them are known."""
    own = {**f.fields, **{k: "" for k in _OWN}}  # another value of these is another footprint
    n = node(f)
    shown = [] if n is None else [normal(c, drop=set(LINKS)) or "" for c in n.children() if c.name not in _UNPLOTTED and not (c.name in ("property", "fp_text", "fp_text_box") and _hidden(c))]
    return expand(" ".join(sorted(shown)), {**values, **{k: f"\x00{k}" for k in own}})
