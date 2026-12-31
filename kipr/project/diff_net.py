"""Netlist diff (with best-effort rename detection) and ERC/DRC deltas."""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict

from boarddd.io.kicad.sexpr import parse

# --- netlist ---------------------------------------------------------------------------


def parse_kicad_netlist(text: str) -> dict[str, set[str]]:
    """kicad-cli `sch export netlist --format kicadsexpr` -> {net name: {"REF.PIN", ...}}."""
    root = parse(text)
    out: dict[str, set[str]] = {}
    nets = root.child("nets")
    if nets is None:
        return out
    for n in nets.children("net"):
        name = str(n.value("name", ""))
        nodes = {f"{nd.value('ref', '')}.{nd.value('pin', '')}" for nd in n.children("node")}
        out.setdefault(name, set()).update(nodes)
    return out


def netlist_from_board(board) -> dict[str, set[str]]:
    """Fallback netlist from a parsed board's pad nets (no kicad-cli needed)."""
    out: dict[str, set[str]] = defaultdict(set)
    for fp in board.footprints:
        if not fp.ref:
            continue
        for pad, net in fp.pad_nets.items():
            if net:
                out[net].add(f"{fp.ref}.{pad}")
    return dict(out)


AUTO_NET = re.compile(r"^(Net-\(|unconnected-\()")


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


def diff_netlists(base: dict[str, set[str]] | None, head: dict[str, set[str]] | None,
                  rename_threshold: float = 0.5):
    """-> {"changes": [...], "moved_pins": [...]}.

    A net that exists only in base and one that exists only in head are paired as a rename when
    their node sets are similar enough (Jaccard >= threshold); auto-named nets (Net-(…),
    unconnected-(…)) that are renamed with identical pins are not reported at all.
    """
    base, head = base or {}, head or {}
    only_b = {n: s for n, s in base.items() if n not in head}
    only_h = {n: s for n, s in head.items() if n not in base}
    renames = {}  # head name -> base name
    cands = sorted(((_jaccard(sb, sh), nb, nh) for nb, sb in only_b.items() for nh, sh in only_h.items()
                    if sb & sh), reverse=True)
    used_b, used_h = set(), set()
    for score, nb, nh in cands:
        if score < rename_threshold or nb in used_b or nh in used_h:
            continue
        renames[nh] = nb
        used_b.add(nb)
        used_h.add(nh)
    changes = []
    for name in sorted(set(base) | set(head)):
        if name in used_b:
            continue
        if name in base and name in head:
            b, h = base[name], head[name]
            if b == h:
                continue
            changes.append({"net": name, "status": "modified", "added": sorted(h - b), "removed": sorted(b - h),
                            "renamed_from": None})
        elif name in head:
            src = renames.get(name)
            if src is not None:
                b, h = base[src], head[name]
                if b == h and AUTO_NET.match(src) and AUTO_NET.match(name):
                    continue
                changes.append({"net": name, "status": "renamed" if b == h else "modified",
                                "added": sorted(h - b), "removed": sorted(b - h), "renamed_from": src})
            else:
                changes.append({"net": name, "status": "added", "added": sorted(head[name]), "removed": [],
                                "renamed_from": None})
        else:
            changes.append({"net": name, "status": "removed", "added": [], "removed": sorted(base[name]),
                            "renamed_from": None})
    # pins that changed net (net identity follows renames)
    pin_b = {p: n for n, s in base.items() for p in s}
    pin_h = {p: renames.get(n, n) for n, s in head.items() for p in s}
    moved = []
    for p in sorted(set(pin_b) & set(pin_h)):
        if pin_b[p] != pin_h[p]:
            head_name = next((n for n, s in head.items() if p in s), pin_h[p])
            moved.append({"pin": p, "from": pin_b[p], "to": head_name})
    return {"changes": changes, "moved_pins": moved}


# --- ERC / DRC -------------------------------------------------------------------------


def _items(v):
    out = []
    for it in v.get("items", []) or []:
        pos = it.get("pos") or {}
        out.append({"description": it.get("description", ""), "pos": [pos.get("x"), pos.get("y")]
                    if "x" in pos else None, "uuid": it.get("uuid")})
    return out


def parse_report(text: str, kind: str) -> list[dict]:
    """Flatten a kicad-cli ERC or DRC JSON report into violations."""
    data = json.loads(text)
    out = []

    def add(v, sheet=None, category="violation"):
        items = _items(v)
        first = next((i for i in items if i["pos"] and i["pos"][0] is not None), None)
        pos = first and first["pos"]
        out.append({"severity": v.get("severity", "error"), "type": v.get("type", ""),
                    "description": v.get("description", ""), "items": [i["description"] for i in items],
                    "uuids": [i["uuid"] for i in items if isinstance(i.get("uuid"), str) and i["uuid"].strip("0-")],
                    "pos_mm": [round(pos[0], 4), round(pos[1], 4)] if pos else None, "sheet": sheet,
                    "category": category})

    if kind == "erc":
        for sh in data.get("sheets", []) or []:
            for v in sh.get("violations", []) or []:
                add(v, sheet=sh.get("path"))
    else:
        for key, cat in (("violations", "violation"), ("unconnected_items", "unconnected"),
                         ("schematic_parity", "parity")):
            for v in data.get(key, []) or []:
                add(v, category=cat)
    return out


def fix_erc_scale(violations: list[dict], page_max_mm: float) -> bool:
    """KiCad 10.0.x writes ERC positions in the JSON report 100x too small (schematic IU mix-up).
    If every position fits in 1/50 of the page but x100 still lands on the page, scale them.
    Returns True when a correction was applied."""
    ps = [v["pos_mm"] for v in violations if v.get("pos_mm")]
    if not ps or page_max_mm <= 0:
        return False
    m = max(max(abs(p[0]), abs(p[1])) for p in ps)
    if m < page_max_mm / 50 and m * 100 <= page_max_mm * 1.05:
        for v in violations:
            if v.get("pos_mm"):
                v["pos_mm"] = [round(v["pos_mm"][0] * 100, 4), round(v["pos_mm"][1] * 100, 4)]
        return True
    return False


_LENGTH = re.compile(r"\b(length|priority|area) -?[\d.]+")


def _norm(s: str) -> str:
    """An item's description without the figures that every small edit changes (a track's length, a zone's priority)."""
    return _LENGTH.sub(r"\1 #", s)


# KiCad's item descriptions: "Pad 1 [GND] of R7 on B.Cu", "Footprint R7", "Reference field of R7", "Via [GND] on F.Cu - B.Cu"
_ON = re.compile(r"\bon ([^,]+?)(?:, (?:length|priority) .*)?$")
_OWNER = re.compile(r"(?:\bof|^Footprint) (\S+)(?= on | \(|$)|^Symbol (\S+)")


def locate_drc(violations: list[dict], board) -> None:
    """Add `layer` (canonical name) and `side` ("top" | "bottom") to DRC violations: where the item is that the
    position is of, else the next item that says. A board may call its layers anything ("bottom_copper"). Left
    out when nothing says (a through-hole pad, an outline): such a spot is on both sides."""
    if board is None:
        return
    names = {}
    for ly in board.layers:
        names[ly["name"]] = ly["name"]
        names[ly["name"].replace("SilkS", "Silkscreen").replace("CrtYd", "Courtyard").replace("Adhes", "Adhesive")] = ly["name"]
    for ly in board.layers:  # a name the board gives itself wins over KiCad's default spelling
        if ly.get("user_name"):
            names[ly["user_name"]] = ly["name"]
    sides, twice = {}, set()
    for f in board.footprints:
        if sides.setdefault(f.ref, f.side) != f.side:
            twice.add(f.ref)
    for v in violations:
        for text in v["items"]:
            m = _ON.search(text)
            layer = names.get(m.group(1)) if m else None
            if layer:
                v["layer"] = layer
                if layer[:2] in ("F.", "B."):
                    v["side"] = "top" if layer[0] == "F" else "bottom"
                break
            own = _OWNER.search(text)
            ref = own and (own.group(1) or own.group(2))
            side = sides.get(ref) if ref and ref not in twice and not re.match(r"(PTH|NPTH|Through)", text) else None
            if side in ("top", "bottom"):
                v["side"] = side
                break


def sheet_uuids(sheets) -> dict[str, list[str]]:
    """{uuid of anything drawn on a sheet: the ids of the sheets it is on}: several for a file used more than once."""
    of_file: dict[int, set[str]] = {}
    out: dict[str, list[str]] = defaultdict(list)
    for s in sheets:
        if s.node is None:
            continue
        if id(s.node) not in of_file:
            of_file[id(s.node)] = {str(n.arg(0)) for n in s.node.walk() if n.name == "uuid" and n.arg(0)}
        for u in of_file[id(s.node)]:
            out[u].append(s.id)
    return out


def locate_erc(violations: list[dict], sheets) -> None:
    """Add `sheet_id`, the viewer's id of the sheet a violation is on, and `sheet_ids` when its file is used by
    several sheets and KiCad does not say which one is meant.

    KiCad 10.0 lists nearly every violation under "/", whatever sheet it is on, so its path is only believed when it
    names a sub-sheet that the item can be on. The item's uuid says in which file it is drawn. Nothing is added when
    neither tells: no sheet is better than a wrong one."""
    drawn = sheet_uuids(sheets)
    by_name: dict = {}
    for s in sheets:
        by_name.setdefault("/" + "".join(f"{n}/" for n in s.names[1:]), []).append(s.id)
    seen: dict = {}
    for v in violations:
        on = next((drawn[u] for u in v["uuids"] if u in drawn), [])  # the first item is the one with the position
        said = by_name.get(v["sheet"] or "", []) if v["sheet"] != "/" else []
        if len(said) == 1 and (not on or said[0] in on):
            v["sheet_id"] = said[0]
        elif len(on) == 1 or (not on and len(sheets) == 1):
            v["sheet_id"] = on[0] if on else sheets[0].id
        elif on:
            seen.setdefault((tuple(v["uuids"]), v["type"], v["description"]), []).append((v, on))
    for same in seen.values():  # a finding reported once for each sheet of its file: one each, else any and the others named
        for k, (v, on) in enumerate(same):
            v["sheet_id"] = on[k % len(on)]
            if len(same) < len(on):
                v["sheet_ids"] = on


MAX_LISTED = 500  # findings that are listed of the ones the PR did not add
SEVERITIES = ("error", "warning", "info", "exclusion")


def _by_severity(vs: list[dict]) -> list[dict]:
    return sorted(vs, key=_rank)


def not_compared(head: list[dict]) -> dict:
    """The delta when only head has a result: its findings, without a word on which of them are new."""
    return {"base_count": None, "head_count": len(head), "new": [], "fixed": [], "compared": False,
            "unsorted": _by_severity(head)[:MAX_LISTED]}


_FIGURE = re.compile(r"\bactual (-?\d+(?:\.\d+)?) ?([^\s;,)]*)")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def _figure(v: dict):
    """(how far the actual value is from the limit, unit, the words around) of "... minimum 0.2000 mm; actual 0.1500 mm",
    None when the description has no such pair of figures, or several."""
    m = _FIGURE.findall(v["description"])
    if len(m) != 1:
        return None
    before = v["description"].split("actual", 1)[0]
    limits = _NUMBER.findall(re.sub(r"'[^']*'", "", before))
    if not limits:
        return None
    return abs(float(limits[-1]) - float(m[0][0])), m[0][1], _NUMBER.sub("#", v["description"])


def _rank(v: dict) -> int:
    return SEVERITIES.index(v["severity"]) if v["severity"] in SEVERITIES else len(SEVERITIES)


def worse(b: dict, h: dict) -> bool:
    """Whether the finding `h` in head is worse than the same one in base, or may be: a higher severity, an actual
    value further from its limit, or a description that says something else and cannot be compared."""
    if h["severity"] != b["severity"] and (_rank(h) < _rank(b) or _rank(h) == len(SEVERITIES)):
        return True
    if b["description"] == h["description"]:
        return False
    fb, fh = _figure(b), _figure(h)
    if fb is None or fh is None or fb[1:] != fh[1:]:
        return True
    return fh[0] > fb[0] + 1e-6


def _was(b: dict, h: dict) -> str:
    """What base said of a finding that got worse: "warning", "actual 0.1500 mm", or its whole description."""
    out = [b["severity"]] if b["severity"] != h["severity"] else []
    if b["description"] != h["description"]:
        m = _FIGURE.findall(b["description"])
        out.append(f"actual {m[0][0]} {m[0][1]}".strip() if len(m) == 1 and _figure(h) else b["description"])
    return ", ".join(out)


def check_delta(base: list[dict] | None, head: list[dict] | None, tol: float = 2.0, base_ids=None, head_ids=None, parts=frozenset()):
    """Which of head's violations are new, worse than in base, or were there before; and which of base's are gone.

    A violation is the same one when it is about the same items: the same uuids, wherever they are now; or, for
    items that were drawn again and have new uuids, the same descriptions within `tol` mm, or anywhere when every
    item is of a part in `parts`, the references that each version has exactly once. `base_ids`, `head_ids`: all
    uuids of the two versions' files, to tell a new item from one that was there before (without them it isn't
    asked). Anything less certain is not matched: it is called new, and the old one fixed. One that got worse
    (`worse`) is among the new ones, with `was`: what base said that is different, and `base`: all of it."""
    base, head = list(base or []), list(head or [])

    def dist(a, b):
        if a["pos_mm"] is None or b["pos_mm"] is None:
            return 0.0 if a["pos_mm"] == b["pos_mm"] else math.inf
        return math.dist(a["pos_mm"], b["pos_mm"])

    def texts(v):
        return tuple(sorted(_norm(i) for i in v["items"]))

    def by_uuid(v):
        if not v["uuids"]:
            return None
        return v["type"], tuple(sorted(v["uuids"])), len(v["items"]), texts(v) if len(v["uuids"]) < len(v["items"]) else None

    def by_text(v):
        return v["type"], v.get("sheet_id") or v["sheet"], texts(v)

    def by_parts(v):
        own = [_OWNER.search(i) for i in v["items"]]
        return by_text(v) if own and all(m and (m.group(1) or m.group(2)) in parts for m in own) else None

    def redrawn(b, h):
        """Whether the items that differ can be the same things drawn again: the old ones gone, the others new."""
        if base_ids is None or head_ids is None:
            return True
        ub, uh = set(b["uuids"]), set(h["uuids"])
        return not (ub - uh) & head_ids and not (uh - ub) & base_ids

    def alike(v):
        return v["severity"], v["description"]

    # the same words first, so that of several alike the unchanged ones find each other
    passes = [(by_uuid, math.inf, lambda b, h: True), (by_text, tol, redrawn), (by_parts, math.inf, redrawn)]
    rem_b, rem_h = list(range(len(base))), list(range(len(head)))
    same = {}  # head index -> base index
    for key, max_d, may in passes:
        for exact in (True, False):
            idx = defaultdict(list)
            for j in rem_h:
                k = key(head[j])
                if k is not None:
                    idx[k, alike(head[j]) if exact else None].append(j)
            taken = set()
            left_b = []
            for i in rem_b:
                k = key(base[i])
                cands = [j for j in idx.get((k, alike(base[i]) if exact else None), []) if j not in taken and may(base[i], head[j])] if k is not None else []
                best = min(cands, key=lambda j: dist(base[i], head[j]), default=None)
                if best is not None and dist(base[i], head[best]) <= max_d:
                    taken.add(best)
                    same[best] = i
                else:
                    left_b.append(i)
            rem_b, rem_h = left_b, [j for j in rem_h if j not in taken]
    new, existing = [], []
    for j, v in enumerate(head):
        if j not in same:
            new.append(v)
            continue
        b = base[same[j]]
        if worse(b, v):
            new.append({**v, "was": _was(b, v), "base": {k: b[k] for k in ("severity", "description", "pos_mm")}})
            continue
        v = {k: x for k, x in v.items() if k != "uuids"}  # nobody looks these up in the files
        if v["pos_mm"] != b["pos_mm"]:
            v["base_pos_mm"] = b["pos_mm"]
        existing.append(v)
    return {"base_count": len(base), "head_count": len(head), "new": new,
            "fixed": [base[i] for i in rem_b], "compared": True, "existing": _by_severity(existing)[:MAX_LISTED]}
