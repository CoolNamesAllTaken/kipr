"""One form for an item of a board file, however it was written: what two files say the same is the same text.

KiCad writes the same thing in other words from version to version (`locked` or `(locked yes)`, `(fill none)` or
`(fill no)`, a via's `(plugging (front none))`, `(plugging (front no))` or nothing), and in another order. Compared as they
stand, every via of a board saved by a newer KiCad would be a change. Left out is only what says nothing: uuids, what KiCad
makes from the rest (the outlines of a text's letters), and a value that is the same as none at all. Everything else stays,
also what this module has never heard of, so that no field can change unnoticed.
"""

from __future__ import annotations

import re
from functools import lru_cache

from boarddd.io.kicad.sexpr import Atom, Node, dumps, parse

DROP = {"uuid", "tstamp", "tedit", "render_cache"}
_FLAGS = {"locked", "unlocked", "hide", "bold", "italic", "free", "keep_text_aligned"}  # once a word, now (word yes)
_ORDERED = {"pts", "cells", "rows", "columns"}  # here the order is a difference
_SAME_AS_NONE = {("island_removal_mode", "0.0"), ("arrow_direction", "outward"), ("type", "default"), ("in_bom", "yes"), ("on_board", "yes"), ("in_pos_files", "yes")}
# where "no" is not the same as nothing
_NO_COUNTS = {"connect_pads", "in_bom", "on_board", "in_pos_files"}
_SIDES = {"tenting", "covering", "plugging"}
_SIMPLE = re.compile(r'\((\w+)((?: +(?:"(?:[^"\\]|\\.)*"|[^\s()"]+))*)\)')


def normal(n: Node, drop=frozenset(), strict=frozenset(), inside: str = "") -> str | None:
    """`n` as one text; None when it says nothing. `drop`: children to leave out. `strict`: names whose "no" counts here."""
    name = n.name
    atoms, parts = [], []
    for c in n[1:]:
        if isinstance(c, Node):
            if c.name not in DROP and c.name not in drop and (t := normal(c, frozenset(), strict, name)) is not None:
                parts.append(t)
        elif isinstance(c, Atom) and str(c) in _FLAGS and inside != "justify":
            if name not in ("pad", "at"):  # those of (at) are the item's own; a pad's own lock is gone since KiCad 8
                parts.append(f"({c} yes)")
        else:
            atoms.append(dumps(c))
        if isinstance(c, Node) and c.name == "at":  # (at 1 2 unlocked)
            parts += [f"({a} yes)" for a in c.atoms() if isinstance(a, Atom) and str(a) in _FLAGS]
    bare = len(n) == 1  # (free)
    if name == "at" and len(atoms) == 3 and atoms[2] == "0.0":
        atoms.pop()
    elif name == "fill" and atoms:
        atoms[0] = {"none": "no", "solid": "yes"}.get(atoms[0], atoms[0])
    elif name in _SIDES and atoms:  # (tenting front back), (tenting none)
        parts += [f"({s} {'yes' if s in atoms else 'no'})" for s in ("front", "back") if s in atoms or name == "tenting" or name in strict]
        atoms = []
    elif name in ("layers", "justify"):
        atoms = sorted(a for x in atoms for a in ((x.replace("F&B.", "F."), x.replace("F&B.", "B.")) if "F&B." in x else (x,)))
    if bare:
        if name not in _FLAGS:  # (zone_layer_connections)
            return None
        atoms = ["yes"]
    if name not in _ORDERED:
        parts.sort()
    if not parts:
        if not atoms or atoms == ['""'] or atoms == ["none"] or (name, atoms[0]) in _SAME_AS_NONE and len(atoms) == 1:
            return None
        if atoms == ["no"] and name not in _NO_COUNTS and inside != "tenting" and not {name, inside} & strict:
            return None
    return f"({' '.join([name, *atoms, *parts])})"


@lru_cache(maxsize=20_000)
def _rest(text: str, strict: frozenset) -> str:
    n = parse(text)
    return " ".join(sorted(x for x in (normal(c, strict=strict, inside=n.name) for c in
                                       [*n.children(), *(Node([Atom(a)]) for a in n.atoms() if isinstance(a, Atom) and str(a) in _FLAGS)]) if x))


def rest(block: str | Node, known: frozenset, strict=frozenset()) -> str:
    """Of a track or via all that is not in `known`, in one form. A board has tens of thousands with the same few rests: so
    what is known goes first, and each rest is read once."""
    if isinstance(block, Node):
        block = dumps(block, drop=("uuid", "tstamp"))
    depth, out, at = 0, [], 0
    text = block.strip()
    for m in _SIMPLE.finditer(text):
        between = text[at:m.start()]
        depth += between.count("(") - between.count(")")
        out.append(between)
        if depth != 1 or m[1] not in known:  # a (size ...) inside (padstack ...) is another
            out.append(m[0])
        at = m.end()
    out.append(text[at:])
    return _rest(" ".join("".join(out).split()), strict)
