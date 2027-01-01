"""The one list of a project's changes: every change once, with all the places it shows (docs/CONTRACT-project.md,
"ChangeList"). The viewer shows it beside every view; the words are those of say.py.

A part is one entry however many symbols and footprints it has, and so are a text on two instances of a sheet and the
same wiring there. Bulky or quiet changes carry a `group`: the viewer folds them into one line. A group is `quiet` when
nobody has to look at it (refills without a visible change, moved items with the same connections, minor differences).

An entry's `id` is made from the items themselves, before and after (fingerprint.py): it stays as long as the change
stays as it is, and a "reviewed" tick with it.
"""

from __future__ import annotations

import re
from collections import Counter

from . import fingerprint, say

MANY = 30  # more changes than that which say the same ("added") are one line
FEW = 3  # so many of a bucket are listed one by one
PLACED = re.compile(r"^(moved|rotated|mirrored|turned|flipped)\b")
_SCH, _PCB = "sch", "pcb"


def _n(n: int, one: str, more: str | None = None) -> str:
    return f"{n} {one if n == 1 else more or one + 's'}"


# key -> (label of n entries, quiet); in the order they are listed
GROUPS = {
    "properties": (lambda n: f"{_n(n, 'part')}: only fields or attributes", False),
    "power": (lambda n: f"{_n(n, 'power symbol')}", False),
    "refill": (lambda n: f"{_n(n, 'zone')} refilled, no visible change", True),
    "moved": (lambda n: f"{_n(n, 'item')} moved, same connections", True),
}
_QUIET_LAST = ("power", "refill", "moved", "minor")


def _dicts(v) -> list[dict]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _group(c: dict, where: str) -> str | None:
    """The bucket of one change, None when it stands on its own."""
    if where == _SCH:
        return "moved" if c.get("move_only") else "minor" if c.get("minor") else "power" if c.get("power") else None
    if c.get("minor"):
        return "minor"
    if isinstance(c.get("refill"), dict) and c["refill"].get("quiet"):
        return "refill"
    if c.get("group") == "routing":
        return f"{c.get('kind')} {c.get('what')}"
    return "properties" if c.get("group") == "properties" else None


def _key(c: dict, where: str, n: int):
    """What makes two changes the same one."""
    kind, ref = c.get("kind"), c.get("ref")
    if kind in ("symbol", "footprint") and isinstance(ref, str) and ref and not ref.endswith("?") and not c.get("power"):
        return "part", ref
    if where == _SCH and kind in ("text", "label", "sheet"):
        s = say.of_change(c)
        return kind, repr([s[k] for k in ("title", "is", "note", "lines", "more_lines")]), bool(c.get("move_only"))
    if where == _SCH and c.get("_fp"):
        return kind, c["_fp"]  # the same wires, on another instance of the sheet
    return where, n


def _part_say(ref: str, members: list) -> dict:
    """What is different about a part, from its symbols and its footprint; where they don't agree, the layout's part
    says so."""
    rows, fields, note = [], [], ""
    for where, c in members:
        s = say.of_change(c)
        for r in s["is"]:
            of = r[0] or ""
            if r in rows:
                continue
            if where == _PCB and not PLACED.match(of) and any(x[0] == of and x[1:] != [None, None] for x in rows):
                r = [f"{of} in the layout".strip(), *r[1:]]
            rows.append(r)
        note = note or s["note"]
        fields += [f for f in s["fields"] if f[0] not in {x[0] for x in fields}]
    rows.sort(key=lambda r: bool(PLACED.match(r[0] or "")))  # what it is before where it sits
    return say.make(ref, rows, note, fields)


def _rank(kind: str, s: dict) -> int:
    """The order of the list: what the board is made of first, then how it is wired, then how it looks."""
    if kind == "part":
        news = [r[0] or "" for r in s["is"]]
        return 3 if news and all(PLACED.match(x) for x in news) else 5 if news and all(x.startswith(("3D model", "graphics")) for x in news) else 0
    return {"board": 1, "outline": 1, "fiducial": 1, "tooling": 1, "mousebites": 1, "sheet": 2, "wire": 2, "label": 2, "zone": 4}.get(kind, 6)


def build(doc: dict) -> dict:
    """{"items": [entry], "groups": {key: {"label", "quiet"}}} of a project. Takes the changes' `_fp` (see strip)."""
    found: dict = {}
    n = 0

    def add(where, at, c):
        nonlocal n
        n += 1
        e = found.setdefault(_key(c, where, n), {"members": [], "sch": [], "pcb": [], "ids": []})
        e["members"].append((where, c))
        e[where].append(at)
        e["ids"].append(c.get("_fp") or fingerprint.of({k: v for k, v in c.items() if not k.startswith("_")}))

    sch, pcb = doc.get("schematic"), doc.get("pcb")
    sheets = _dicts(sch.get("sheets")) if isinstance(sch, dict) else []
    for sh in sheets:
        for i, c in enumerate(_dicts(sh.get("changes"))):
            add(_SCH, [str(sh.get("id")), i], c)
    touched = set()
    for i, c in enumerate(_dicts(pcb.get("changes")) if isinstance(pcb, dict) else []):
        touched.update(c.get("layers") or [], c.get("holes") or [])
        add(_PCB, i, c)

    items = []
    for key, e in found.items():
        groups = [_group(c, where) for where, c in e["members"]]
        loud = [m for m, g in zip(e["members"], groups) if g is None]
        group = None if loud else min(groups, key=lambda g: (_QUIET_LAST.index(g) if g in _QUIET_LAST else -1))
        shown = loud or [m for m, g in zip(e["members"], groups) if g == group]
        kind = "part" if key[0] == "part" else str(shown[0][1].get("kind") or "change")
        words = _part_say(key[1], shown) if kind == "part" else {k: v for k, v in say.of_change(shown[0][1]).items() if v}
        out = {"id": fingerprint.of(kind, sorted(set(e["ids"]))), "kind": kind, "say": words}
        if kind == "part":
            out["ref"] = key[1]
            if sheets and isinstance(pcb, dict) and not (e["sch"] and e["pcb"]) and not all(PLACED.match(r[0] or "") for r in words.get("is", [])):
                out["only"] = "schematic" if e["sch"] else "layout"
        if group == "minor":
            group = "minor " + (str(shown[0][1].get("detail") or "") if shown[0][0] == _PCB else "fields")
        if group:
            out["group"] = group
        items.append(out | {k: e[k] for k in (_SCH, _PCB) if e[k]})

    # what differs without a known change: the drawing of a sheet or a layer
    for sh in sheets:
        if sh.get("status") not in (None, "unchanged") and not _dicts(sh.get("changes")):
            items.append(_drawing("sheet", sh.get("title") or sh.get("id"), {"sch": [[str(sh.get("id")), None]]}, sh))
    if isinstance(pcb, dict) and not _dicts(pcb.get("changes")):
        for ly in _dicts(pcb.get("layers")):
            if ly.get("status") not in (None, "unchanged") and ly.get("id") not in touched:
                items.append(_drawing("layer", ly.get("id"), {"layer": str(ly.get("id"))}, ly))

    _unfold_few(items)
    _fold_many(items)
    from .diff_pcb import natural_key
    items.sort(key=lambda x: (_rank(x["kind"], {"is": [], **x["say"]}), natural_key(x["say"]["title"])))
    return {"items": items, "groups": _labels(items)}


def _drawing(what: str, name, at: dict, entry: dict) -> dict:
    words = {"added": "added", "removed": "removed"}.get(entry.get("status"), "drawing changed")
    return {"id": fingerprint.of("drawing", what, str(name), str(entry.get("_files") or [entry.get("base"), entry.get("head")])), "kind": "drawing" if what == "sheet" else "layer",
            "say": say.words(f"{what.title()} {name}", words)} | at


def _unfold_few(items: list[dict]) -> None:
    count = Counter(x.get("group") for x in items)
    for x in items:
        g = x.get("group")
        if g and count[g] <= FEW and g.split(" ")[0] not in _QUIET_LAST:
            del x["group"]


def _fold_many(items: list[dict]) -> None:
    """More than MANY entries of a kind that say the same one thing ("added") become a group of their own."""
    same: dict = {}
    for x in items:
        rows = x["say"].get("is") or []
        if "group" not in x and len(rows) == 1 and (rows[0][0] in ("added", "removed", "drawing changed") or PLACED.match(rows[0][0])):
            same.setdefault((x["kind"], PLACED.match(rows[0][0])[1] if PLACED.match(rows[0][0]) else rows[0][0]), []).append(x)
    for (kind, what), xs in same.items():
        if len(xs) > (FEW if kind == "layer" else MANY):  # a new board has dozens of layers
            for x in xs:
                x["group"] = f"{kind} {what}"


def _labels(items: list[dict]) -> dict:
    count: dict[str, int] = {}
    for x in items:
        if x.get("group"):
            count[x["group"]] = count.get(x["group"], 0) + 1
    order = lambda g: (list(GROUPS).index(g) + 1 if g in GROUPS else 9 if g.startswith("minor ") else 0, -count[g])  # noqa: E731
    out = {}
    for g in sorted(count, key=order):
        k = count[g]
        if g in GROUPS:
            label, quiet = GROUPS[g]
            out[g] = {"label": label(k), "quiet": quiet}
        elif g.startswith("minor "):
            why = g[6:]
            out[g] = {"label": say.clip(f"{_n(k, 'item')}: hidden fields or library names" if why in ("fields", "") else f"{_n(k, 'part')}: {why}", 120), "quiet": True}
        else:
            kind, what = g.rsplit(" ", 1)
            out[g] = {"label": f"{_n(k, kind)} {what}", "quiet": False}
    return out


def strip(doc: dict) -> None:
    """Drop the working keys (`_fp`, …) of the changes: they are in the entries' ids."""
    sch, pcb = doc.get("schematic"), doc.get("pcb")
    for holder in [*(_dicts(sch.get("sheets")) if isinstance(sch, dict) else []), *([pcb] if isinstance(pcb, dict) else [])]:
        for c in _dicts(holder.get("changes")):
            for k in [k for k in c if k.startswith("_")]:
                del c[k]
