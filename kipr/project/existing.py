"""The one rule by which a finding of head may be called existing. ERC and DRC (check_delta) and the impedance rows
(impedance_change) follow it here, and nowhere else.

THE RULE. A finding of head is existing only when base certainly has the same one and head's is not worse: the same check,
at the same place in the sheet hierarchy, about the same items, with no higher severity, and with an actual value that is no
further from the limit: not from base's limit, not from head's, and not when each is measured from its own. Whatever is
not certain is new, and says what base has instead. What is not known is never the same as something else that is not known:
no uuid, no text, no position, no copper, no circuit.

So a finding of head ends in one of three ways:

  existing                          the rule holds
  new, with `was`, `why`, `base`    base has one that is the same, or may be:
                                    "worse"    the same one, and worse by its severity or its figures
                                    "changed"  about the same items, but it says something else that can't be compared
                                    "unsure"   it can't be told whether it is the same one
  new                               base has none like it

and one of base's is fixed when none of head's is the same or may be.

The same items have the same uuids, wherever they are now and whatever they are called now. Items that were drawn again have
new uuids: they are the same when they say the same in the same spot, or are of a part that both versions have once; and only
if the old uuids are gone from head's file and the new ones are not in base's.

KiCad picks one of many items for some findings, and another one on the next run: any pad or track of a net for a missing
connection, any line of the outline for a distance from the edge. Those are compared by their number, and only when nothing
of the copper (and the outline) they are about has changed. In the same way, when KiCad does not say which copy of a sheet
it means, the finding is the same one only when nothing of the circuit has changed.
"""

from __future__ import annotations

import functools
import math
import re
from collections import defaultdict

from .names import net_in, plain_name, without_net

SEVERITIES = ("error", "warning", "info", "exclusion")
MAX_LISTED = 500  # findings that are listed of the ones the PR did not add
EPS = 1e-6


def rank(severity: str) -> int:
    """0 for an error; one that is not known comes last, and is never taken for a lower one (see no_worse_severity)."""
    return SEVERITIES.index(severity) if severity in SEVERITIES else len(SEVERITIES)


def no_worse_severity(base: str, head: str) -> bool:
    return base == head or (head in SEVERITIES and base in SEVERITIES and rank(head) > rank(base))


def no_further(base: float, base_limit: float, head: float, head_limit: float, eps: float = EPS) -> bool:
    """Whether head's value is no further beyond its limit than base's: with both measured from base's limit or from head's
    (which is the same question: has the value moved the wrong way?), and with each measured from its own. The side base's value is on
    tells a minimum from a maximum; False when head's is on the other side."""
    b, h = base - base_limit, head - head_limit
    if b * h < 0:
        return False
    wrong_way = 1 if (b or h) > 0 else -1
    return wrong_way * (head - base) <= eps and abs(h) <= abs(b) + eps


# --- what a description says -------------------------------------------------------------------------

_LENGTH = re.compile(r"\b(length|priority|area) -?[\d.]+")
_NUMBER = re.compile(r"(?<![\w/'.-])-?\d+(?:\.\d+)?(?![\w/'])")  # one that stands alone, not in a name
_QUOTED = re.compile(r"'[^']*'")
_ACTUAL = re.compile(r"\bactual (-?\d+(?:\.\d+)?)(?: ([^\s;,)]+))?")
OWNER = re.compile(r"(?:\bof|^Footprint) (\S+)(?= on | \(|$)|^Symbol (\S+)")  # the part an item is of: "Pad 1 [GND] of R7 on B.Cu"


def item_words(s: str) -> str:
    """An item's description without the figures that every small edit changes (a track's length, a zone's priority)."""
    return _LENGTH.sub(r"\1 #", s)


def owner(item: str) -> str | None:
    m = OWNER.search(without_net(item))
    return (m.group(1) or m.group(2)) if m else None


def figure(description: str):
    """(actual, limit, words) of "... minimum 0.2000 mm; actual 0.1500 mm", the words without the two figures; None when
    there is no such pair, or more than one."""
    actual = _ACTUAL.findall(description)
    if len(actual) != 1:
        return None
    before, after = description.split("actual ", 1)
    names = _QUOTED.sub(lambda m: "\0" * len(m.group()), before)  # the figures in a rule's name are none
    limits = list(_NUMBER.finditer(names))
    if len(limits) != 1:
        return None
    m = limits[0]
    return float(actual[0][0]), float(m.group()), (before[:m.start()] + "#" + before[m.end():], after[len(actual[0][0]):])


def compare(b: dict, h: dict, renamed=None) -> tuple[str, str] | None:
    """None when `h` is no worse than `b`, the same finding in base; else (why, what base said that is different).
    `renamed`: a function that puts head's names of parts and nets into a text of base."""
    was = [b["severity"]] if b["severity"] != h["severity"] else []
    worse = not no_worse_severity(b["severity"], h["severity"])
    said = b["description"]
    if said != h["description"] and renamed is not None:
        said = renamed(said)
    if said == h["description"]:
        return ("worse", was[0]) if worse else None
    fb, fh = figure(said), figure(h["description"])
    if fb is None or fh is None or fb[2] != fh[2]:
        return "worse" if worse else "changed", ", ".join([*was, b["description"]])
    was.append(" ".join(x for x in ("actual", *_ACTUAL.findall(said)[0]) if x) if fb[1] == fh[1] else b["description"])
    if worse or not no_further(fb[0], fb[1], fh[0], fh[1]):
        return "worse", ", ".join(was)
    if fb[0] != fh[0] and len(h["items"]) == 1 and h["items"][0].startswith("Zone"):
        return "unsure", ", ".join(was)  # a zone has many necks, and KiCad says where the zone is, not the neck
    return None


# --- the files behind the findings --------------------------------------------------------------------


def _nm(x: float) -> int:
    return round(x * 1e6)


class Board:
    """What the rule asks of a parsed board: each net's pads, and whether copper is the same as in another version.
    Copper is compared without where it is as a whole, what its parts are called, and all uuids: a board that was
    only moved, saved again or annotated again has the same."""

    def __init__(self, root):
        from boarddd.io.kicad.pcb import item_layers, net_of
        nets = {str(n.atoms()[0]): str(n.atoms()[1]) for n in root.children("net") if len(n.atoms()) >= 2}

        def net_of_(c):
            return plain_name(net_of(c, nets))
        self._shapes: dict[str | None, list] = defaultdict(list)  # None: the outline
        pads = defaultdict(set)

        def points(c, names=("start", "mid", "end", "at", "center")):
            return [tuple(map(_nm, c.child(k).nums()[:2])) for k in names if c.child(k) is not None] + [
                tuple(map(_nm, q.nums()[:2])) for p in c.children("pts") for q in p.children("xy")]

        def add(net, what, pts):
            self._shapes[net].append((repr(what), pts))
        for c in root.children():
            layers = tuple(map(str, item_layers(c))) if c.name not in ("footprint", "net") else ()
            if c.name in ("segment", "arc", "via"):
                add(net_of_(c), (c.name, layers, *(_nm(c.num(k, 0.0)) for k in ("width", "size", "drill"))), points(c))
            elif c.name == "zone":
                for p in (c.children("filled_polygon") or c.children("polygon")) if c.child("keepout") is None else ():
                    add(net_of_(c), ("zone", str(p.value("layer", ""))), points(p))
            elif c.name == "footprint":
                at = [*(c.child("at").nums() if c.child("at") is not None else ()), 0, 0, 0][:3]
                for p in c.children("pad"):
                    lay, size, drill, own = (p.child(k) for k in ("layers", "size", "drill", "at"))
                    net = net_of_(p)
                    add(net, ("pad", str(p.arg(0, "")), str(p.arg(2, "")), tuple(map(str, lay.atoms())) if lay is not None else (), round(at[2], 4),
                              *(tuple(map(_nm, x.nums())) if x is not None else () for x in (own, size, drill))), [tuple(map(_nm, at[:2]))])
                    pads[net].add(str(p.value("uuid", "")))
                for g in c.children():
                    if g.name.startswith("fp_") and g.value("layer") == "Edge.Cuts":
                        add(None, (g.name, round(at[2], 4), tuple(points(g))), [tuple(map(_nm, at[:2]))])
            elif c.name.startswith("gr_") and layers:
                add(None if layers == ("Edge.Cuts",) else net_of_(c), (c.name, layers), points(c))
        self.pads = {n: frozenset(u) for n, u in pads.items() if n and "" not in u}  # one without a uuid: not known
        self.refs = {str(f.value("uuid")): str(p.arg(1, "")) for f in root.children("footprint") if f.value("uuid")
                     for p in f.children("property") if p.arg(0) == "Reference"}

    def copper(self, *nets):
        """A value that is equal for the same copper of these nets (None: the outline), and None when one of them has none
        here: then it is not known, and not the same as anything."""
        if not all(n != "" and self._shapes.get(n) for n in nets):
            return None
        parts = [(i, w, ps) for i, n in enumerate(nets) for w, ps in self._shapes.get(n, ())]
        x0 = min((q[0] for _i, _w, ps in parts for q in ps), default=0)
        y0 = min((q[1] for _i, _w, ps in parts for q in ps), default=0)
        return sorted((i, w, [(x - x0, y - y0) for x, y in ps]) for i, w, ps in parts)


def renamed_nets(base: dict, head: dict) -> dict[str, str]:
    """{base's name: head's} of the nets that have exactly the same pins in both versions, by uuid, and another name.
    `base`, `head`: {name: pins}."""
    of = {pins: n for n, pins in head.items() if pins and n}
    return {n: of[pins] for n, pins in base.items() if pins and n and pins in of and of[pins] != n}


def renamed_parts(base: dict, head: dict) -> dict[str, str]:
    """{base's reference: head's} of the same symbols or footprints, by uuid. `base`, `head`: {uuid: reference}."""
    to = defaultdict(set)
    for u, ref in base.items():
        to[ref].add(head.get(u))
    return {ref: next(iter(new)) for ref, new in to.items() if ref and len(new) == 1 and new - {ref, None, ""}}


class Circuit:
    """What the rule asks of a schematic. `same` is equal for the same circuit, whatever its parts and nets are called and wherever
    they are drawn: which pins are connected, and which pins each sheet has."""

    def __init__(self, nets, refs, same):
        self.pads, self.refs, self.same = nets, refs, same


def circuit(sheets, netlist: str) -> Circuit | None:
    """The circuit of a schematic from KiCad's netlist, None when that can't be read."""
    from boarddd.io.kicad.sexpr import parse
    try:
        root = parse(netlist)
        who, seen = {}, []
        for c in root.child("components").children("comp"):
            path = c.child("sheetpath")
            who[str(c.value("ref", ""))] = (str(path.value("tstamps")), tuple(map(str, c.child("tstamps").atoms())))
            seen += [str(c.value("ref", "")), path.value("tstamps"), *(c.child("tstamps").atoms() or [None])]
        nets = {plain_name(net.value("name", "")): frozenset((who[str(n.value("ref", ""))], str(n.value("pin")), str(n.value("pintype")))
                                                             for n in net.children("node")) for net in root.child("nets").children("net")}
        seen += [v for net in root.child("nets").children("net") for n in net.children("node") for v in (n.value("pin"), n.value("pintype"))]
        pins = sorted((s.path, sorted((x.uuid, sorted(str(p[0]) for p in x.pins)) for x in s.subsheets)) for s in sheets)
        seen += [x.uuid for s in sheets for x in s.subsheets]
        if not nets or not pins or not all(x is not None and str(x) for x in seen):
            return None  # something in it is not known
        return Circuit(nets, {u: ref for ref, u in who.items()}, (frozenset(nets.values()), pins))
    except Exception:  # noqa: BLE001  not known, then
        return None


# --- where a finding is, and what it is about ----------------------------------------------------------


def _ids(v: dict) -> list:
    """The items' uuids, None for one without. A report's `_ids` has one for each item, `uuids` only the real ones."""
    ids = v.get("_ids") or []
    return ids if [u for u in ids if u] == v["uuids"] and len(ids) == len(v["items"]) else [*v["uuids"], *[None] * (len(v["items"]) - len(v["uuids"]))]


def places(v: dict) -> tuple:
    """For each item the sheets it can be on: one when that is known. Set by diff_net.locate_erc; a finding it has not
    seen is where KiCad says, and under "/", where KiCad lists the findings of all sheets, a symbol's reference counts."""
    if "_places" in v:
        return v["_places"]
    return tuple((v["sheet"] or "", owner(i) or "" if v["sheet"] == "/" else "") for i in v["items"])


def _known(v: dict) -> bool:
    if "_places" in v:
        return bool(v["_places"]) and all(len(p) == 1 for p in v["_places"])
    return v["sheet"] != "/" or all(map(owner, v["items"]))


def _complete(v: dict) -> bool:
    """A finding that says what it is and what it is about. One that doesn't is never the same as another."""
    return bool(v["type"] and v["description"] and v["items"] and all(v["items"]))


def _about(v: dict):
    """Equal for two findings of one check about the same items by uuid. None when no item has one, or when one without says
    only what it is ("Segment on Edge.Cuts"), not which."""
    if not v["uuids"] or not all(u or _NAMED.match(i) for u, i in zip(_ids(v), v["items"])):
        return None
    return v["type"], v["category"], tuple(sorted((u or "", "" if u else item_words(i)) for u, i in zip(_ids(v), v["items"])))


def _at(v: dict) -> tuple:
    return tuple(sorted((u or "", p) for u, p in zip(_ids(v), places(v))))


def _order(v: dict):
    """The worst first: of several findings about the same items the worst of base is compared with the worst of head."""
    f = figure(v["description"])
    return rank(v["severity"]), -abs(f[0] - f[1]) if f else 0.0, v["description"], str(v["pos_mm"])


_NAMED = re.compile(r"(Footprint \S+|(Reference|Value) field of \S+|Symbol \S+.*|((PTH|NPTH) p|P)ad \S+ \[.*\] of \S+.*)$")  # says which item of its part
_EDGE = re.compile(r" on Edge\.Cuts$")


class _Delta:
    def __init__(self, base, head, base_ids, head_ids, parts, boards, circuits):
        self.base, self.head, self.base_ids, self.head_ids, self.parts = base, head, base_ids, head_ids, parts
        self._boards, self._circuits = boards, circuits
        self.free_b, self.free_h = set(range(len(base))), set(range(len(head)))
        self.partner: dict[int, int] = {}  # head -> base: the same finding
        self.maybe: dict[int, tuple[int, str]] = {}  # head -> (base, what it says): perhaps the same one

    # asked only when a finding needs it: a large board takes seconds to read

    @functools.cached_property
    def boards(self):
        return self._boards() if self._boards else None

    @functools.cached_property
    def circuits(self):
        b, h = self._circuits() if self._circuits else (None, None)
        return (b, h) if b and h else None

    @functools.cached_property
    def same_circuit(self) -> bool:
        return bool(self.circuits) and self.circuits[0].same == self.circuits[1].same

    @functools.cached_property
    def renames(self) -> dict[str, str]:
        """{base's name: head's} of the nets that are certainly the same."""
        sides = self.boards or self.circuits
        return renamed_nets(sides[0].pads, sides[1].pads) if sides else {}

    @functools.cached_property
    def _names(self):
        sides = self.boards or self.circuits
        names = {**renamed_parts(sides[0].refs, sides[1].refs), **self.renames} if sides else {}
        # a net DATA[3] stays what it is when DATA has another name
        names.update({n: n for n in (sides[0].pads if names else ()) if n not in names and any(x in n for x in names)})
        return names, re.compile(r"(?<![\w/])(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + r")(?![\w/])") if names else None

    def renamed(self, text: str) -> str:
        """A text of base with head's names of the parts and nets that are certainly the same ones."""
        names, any_name = self._names
        return any_name.sub(lambda m: names[m.group()], text) if names else text

    def same(self, i: int, j: int, was: str | None = None):
        """Base's i and head's j are the same finding, or with `was` perhaps the same."""
        if was is None:
            self.partner[j] = i
        else:
            self.maybe[j] = (i, was)
        self.free_b.discard(i)
        self.free_h.discard(j)

    def groups(self, key):
        """Base's and head's findings that are still free and have the same key."""
        out = defaultdict(lambda: ([], []))
        for side, free, vs in ((0, self.free_b, self.base), (1, self.free_h, self.head)):
            for n in sorted(free):
                k = key(vs[n]) if _complete(vs[n]) else None
                if k is not None:
                    out[k][side].append(n)
        return [(k, *g) for k, g in out.items() if g[0] and g[1]]

    def pair(self, bs: list[int], hs: list[int]):
        """Partners among findings about the same items: first those that say the same, the nearest first, then the worst
        of base with the worst of head. Head's order in the report makes no difference."""
        said = defaultdict(lambda: ([], []))
        for side, ns, vs in ((0, bs, self.base), (1, hs, self.head)):
            for n in ns:
                said[vs[n]["severity"], vs[n]["description"]][side].append(n)
        for b, h in said.values():
            if len(b) * len(h) > 1:
                by_pos = defaultdict(list)
                for i in b:
                    by_pos[str(self.base[i]["pos_mm"])].append(i)
                for j in h:
                    if by_pos[str(self.head[j]["pos_mm"])]:
                        self.same(by_pos[str(self.head[j]["pos_mm"])].pop(0), j)
                b, h = [i for i in b if i in self.free_b], [j for j in h if j in self.free_h]
            if len(b) * len(h) <= 250_000:
                for _d, i, j in sorted((_apart(self.base[i], self.head[j]), i, j) for i in b for j in h):
                    if i in self.free_b and j in self.free_h:
                        self.same(i, j)
            else:
                for i, j in zip(b, h):
                    self.same(i, j)
        left = [sorted((n for n in ns if n in free), key=lambda n: _order(vs[n])) for ns, free, vs in (
            (bs, self.free_b, self.base), (hs, self.free_h, self.head))]
        for i, j in zip(*left):
            self.same(i, j)

    # the passes, the most certain first

    def by_uuid(self):
        for _k, bs, hs in self.groups(_about):
            at = defaultdict(lambda: ([], []))
            for side, ns, vs in ((0, bs, self.base), (1, hs, self.head)):
                for n in ns:
                    at[_at(vs[n])][side].append(n)
            for b, h in at.values():
                if b and h and (_known(self.base[b[0]]) or self.same_circuit):
                    self.pair(b, h)
            left = [i for i in bs if i in self.free_b]
            for j in sorted((j for j in hs if j in self.free_h), key=lambda j: _order(self.head[j])):
                i = next((i for i in left if not (_known(self.base[i]) and _known(self.head[j])) and _may_be(self.base[i], self.head[j])), None)
                if i is not None:
                    left.remove(i)
                    self.same(i, j, "the same here or on another sheet of the same file")

    def drawn_again(self):
        def gone(i, j):
            if not self.base_ids or not self.head_ids:
                return not self.base[i]["uuids"] and not self.head[j]["uuids"]  # it isn't known what the files have
            b, h = set(self.base[i]["uuids"]), set(self.head[j]["uuids"])
            return not (b - h) & self.head_ids and not (h - b) & self.base_ids

        def spot(v):
            where = v.get("_at") or []
            if v["pos_mm"] not in where:
                where = [v["pos_mm"]] * len(v["items"])
            return (v["type"], tuple(sorted(zip(v["items"], map(str, where), map(str, places(v)))))) if _known(v) and None not in where else None

        def part(v):
            ok = _known(v) and all(_NAMED.match(i) and owner(i) in self.parts for i in v["items"])
            return (v["type"], tuple(sorted(zip(v["items"], map(str, places(v)))))) if ok else None
        for key in (spot, part):
            for _k, bs, hs in self.groups(key):
                if key is part and len(bs) * len(hs) > 1:
                    continue  # which is which?
                if all(gone(i, j) for i in bs for j in hs):
                    self.pair(bs, hs)

    def by_number(self):
        """Findings for which KiCad picks one of many items (see above)."""
        def gap(v):
            nets = set(map(net_in, v["items"]))
            return ("gap", v["type"], *nets) if v["category"] == "unconnected" and len(nets) == 1 and None not in nets and len(v["items"]) == 2 else None

        def edge(v):
            other = [(u, i) for u, i in zip(_ids(v), v["items"]) if not _EDGE.search(i)]
            net = net_in(other[0][1]) if len(other) == 1 and len(v["items"]) == 2 else None
            return ("edge", v["type"], other[0][0], net) if net and other[0][0] else None
        for key in (gap, edge):
            renames = self.renames if any(key(self.head[j]) for j in self.free_h) and any(key(self.base[i]) for i in self.free_b) else {}
            back = {h: b for b, h in renames.items()}
            found = defaultdict(lambda: ([], []))
            for side, free, vs in ((0, self.free_b, self.base), (1, self.free_h, self.head)):
                for n in sorted(free):
                    k = key(vs[n]) if _complete(vs[n]) else None
                    if k:
                        found[(*k[:-1], k[-1] if side else renames.get(k[-1], k[-1]))][side].append(n)
            for k, (bs, hs) in found.items():
                if not bs or not hs or self.boards is None:
                    continue
                name, old = k[-1], back.get(k[-1], k[-1])
                with_edge = (None,) if key is edge else ()
                b, h = (board.copper(net, *with_edge) for board, net in zip(self.boards, (old, name)))
                if b is not None and b == h:
                    self.pair(bs, hs)
                else:
                    many = f"{len(bs)} " + ("missing connection" if key is gap else "place") + ("s" if len(bs) > 1 else "")
                    for i, j in zip(bs, hs):
                        self.same(i, j, f"{many} of this net, whose copper " + ("was changed" if b and h else "is not known") if key is gap else f"{many} of this item too close to the edge")

    def result(self) -> dict:
        new, existing = [], []
        for j, h in enumerate(self.head):
            b, diff = None, None
            if j in self.partner:
                b = self.base[self.partner[j]]
                diff = compare(b, h, self.renamed)
            elif j in self.maybe:
                b, diff = self.base[self.maybe[j][0]], ("unsure", self.maybe[j][1])
            v = _out_form(h)
            if b is None:
                new.append(v)
            elif diff:
                new.append({**v, "was": diff[1], "why": diff[0], "base": {k: b[k] for k in ("severity", "description", "pos_mm")}})
            else:
                v.pop("uuids", None)  # nobody looks these up in the files
                if v["pos_mm"] != b["pos_mm"]:
                    v["base_pos_mm"] = b["pos_mm"]
                existing.append(v)
        return {"base_count": len(self.base), "head_count": len(self.head), "new": new,
                "fixed": [_out_form(self.base[i]) for i in sorted(self.free_b)], "compared": True,
                "existing": by_severity(existing)[:MAX_LISTED]}


def _apart(a: dict, b: dict) -> float:
    if a["pos_mm"] is None or b["pos_mm"] is None:
        return 0.0 if a["pos_mm"] == b["pos_mm"] else math.inf
    return math.dist(a["pos_mm"], b["pos_mm"])


def _may_be(b: dict, h: dict) -> bool:
    """Whether two findings about the same uuids can be at the same place, when that is not known of one of them."""
    of = dict(zip(_ids(b), places(b)))
    return all(not p or not of.get(u) or set(p) & set(of[u]) for u, p in zip(_ids(h), places(h)))


def _out_form(v: dict) -> dict:
    """A finding without what only the comparison needs."""
    return {k: x for k, x in v.items() if k[0] != "_"}


def check_delta(base: list[dict] | None, head: list[dict] | None, base_ids=None, head_ids=None, parts=frozenset(),
                boards=None, circuits=None) -> dict:
    """checks.erc / checks.drc: which of head's findings are new and which existing, by THE RULE, and which of base's are
    fixed. `base_ids`, `head_ids`: all uuids of the two versions' files (without them it isn't asked whether an item is
    really gone, or really new). `parts`: the references that each version has exactly once, for the same kind of part.
    `boards`, `circuits`: functions that give base's and head's Board and Circuit; without them, what needs them is not certain."""
    d = _Delta(list(base or []), list(head or []), base_ids, head_ids, parts, boards, circuits)
    d.by_uuid()
    d.drawn_again()
    d.by_number()
    return d.result()


def by_severity(vs: list[dict]) -> list[dict]:
    return sorted(vs, key=lambda v: rank(v["severity"]))


def not_compared(head: list[dict]) -> dict:
    """The delta when only head has a result: its findings, without a word on which of them are new."""
    return {"base_count": None, "head_count": len(head), "new": [], "fixed": [], "compared": False,
            "unsorted": [_out_form(v) for v in by_severity(head)[:MAX_LISTED]]}


# --- impedance -------------------------------------------------------------------------------------------

WORSE_PCT, WORSE_MM = 0.05, 0.05  # what the solver's own noise can do to a deviation, what a redrawn corner does to a length


def _out(runs: list, target: float, tol_pct: float) -> tuple[float, float, float]:
    """(mm out of tolerance, the largest deviation above the target among them, and below it, in %) of a net's [(mm, Ω)]."""
    off = [(mm, 100 * (z - target) / target) for mm, z in runs if z is not None]
    off = [(mm, dev) for mm, dev in off if round(abs(dev), 2) > tol_pct]
    return sum(mm for mm, _d in off), max([0.0, *(dev for _mm, dev in off)]), max([0.0, *(-dev for _mm, dev in off)])


def _unsolved(runs: list) -> float:
    return sum(mm for mm, z in runs if z is None)


def impedance_change(b: dict | None, h: dict | None, tb: dict | None, th: dict | None, base_known: bool = True, renamed=dict) -> tuple[list[str], str | None]:
    """(flags, why) of one class on one layer by THE RULE: the check is the class's target, the place is the layer, the items are
    its nets, and the actual value is a net's impedance and how much of it is out. `_nets` of a side: {net: [(mm, Ω or None)]},
    `tb`, `th`: the targets, `renamed`: gives {base's name of a net: head's}.

      new_violation       out of tolerance; base was within it, or had no such tracks
      worse_violation     out in both, but not certainly as bad as before. `why`: "worse", a net is further out, or more of it;
                          "unsure", base has no result for a part of it; "net", a net is out that base does not have here
      violation           out in both, and the rule holds for every net: existing
      unsorted_violation  out of tolerance, and base has no result to compare with
      no_result           head has no result for tracks that base has one for, or that are new. Also beside one of the above
      fixed               out in base; in head within the tolerance, or gone"""
    flags, why = [], None
    hn, bn = ({plain_name(n): runs for n, runs in ((side or {}).get("_nets") or {}).items()} for side in (h, b))
    if b and set(hn) - set(bn):
        names = renamed()
        bn = {names.get(n, n): runs for n, runs in bn.items()}
    if h and h.get("within") is False:
        if b is None or b.get("within") is None:
            flags.append("new_violation" if b is None and base_known else "unsorted_violation")
        elif b["within"]:
            flags.append("new_violation")
        else:
            whys = set()
            base_t, head_t = ((t["target"], t["tolerance_pct"]) for t in (tb or th, th))
            for n, runs in hn.items():
                if not _out(runs, *head_t)[0]:
                    continue
                if n not in bn:
                    whys.add("net")
                elif any(x > y + e for t_h, t_b in ((base_t, base_t), (head_t, head_t), (head_t, base_t))
                         for x, y, e in zip(_out(runs, *t_h), _out(bn[n], *t_b), (WORSE_MM, WORSE_PCT, WORSE_PCT))):
                    whys.add("unsure" if _unsolved(bn[n]) > WORSE_MM else "worse")
            why = next((w for w in ("worse", "unsure", "net") if w in whys), None)
            flags.append("worse_violation" if why else "violation")
    lost = h is not None and any(_unsolved(runs) > _unsolved(bn.get(n, [])) + WORSE_MM for n, runs in hn.items())
    if lost or (h and h.get("error") and not (b and b.get("error"))) or (
            b and b.get("within") is not None and (h.get("within") is None if h else th is None)):
        flags.append("no_result")
    elif b and b.get("within") is False and (h is None or h.get("within") is True):
        flags.append("fixed")
    return flags, why
