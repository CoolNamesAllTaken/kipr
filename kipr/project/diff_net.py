"""Netlist diff (with best-effort rename detection) and ERC/DRC deltas."""

from __future__ import annotations

import itertools
import json
import re
from collections import Counter, defaultdict

from boarddd.io.kicad.sexpr import parse

from .existing import MAX_LISTED, check_delta, not_compared, owner  # noqa: F401  used from here, too
from .names import plain_name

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
                    "category": category,
                    "_ids": [i["uuid"] if isinstance(i.get("uuid"), str) and i["uuid"].strip("0-") else None for i in items],
                    "_at": [[round(x, 4) for x in i["pos"]] if i["pos"] and None not in i["pos"] else None for i in items]})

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
            v["_at"] = [p and [round(x * 100, 4) for x in p] for p in v.get("_at", [])]
        return True
    return False


# KiCad's item descriptions: "Pad 1 [GND] of R7 on B.Cu", "Footprint R7", "Reference field of R7", "Via [GND] on F.Cu - B.Cu"
_ON = re.compile(r"\bon ([^,]+?)(?:, (?:length|priority) .*)?$")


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
            ref = owner(text)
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
    names a sub-sheet that the item can be on. The item's uuid says in which file it is drawn, and a symbol's reference on
    which of the sheets that use the file. Nothing is added when neither tells: no sheet is better than a wrong one.

    `_places` is for check_delta: for each item the sheets it can be on, by their uuids, which stay when one is renamed."""
    drawn = sheet_uuids(sheets)
    refs = defaultdict(list)
    for s in sheets:
        for sym in s.symbols:
            refs[sym.uuid, sym.ref].append(s.id)
    path = {s.id: "/".join(s.path.split("/")[2:]) for s in sheets}
    twice = {p for p, n in Counter(path.values()).items() if n > 1}  # sheets without a uuid: which is which is not known
    pin_of = {p: str(n.child("uuid").arg(0)) for s in sheets if s.node is not None for n in s.node.children("symbol") if n.child("uuid") is not None
              for p in (str(x.child("uuid").arg(0)) for x in n.children("pin") if x.child("uuid") is not None)}

    def can_be(uuid, text):
        on = drawn.get(uuid, [])
        mine = refs.get((pin_of.get(uuid, uuid), owner(text))) if len(on) > 1 else None
        return mine or on
    by_name: dict = {}
    for s in sheets:
        by_name.setdefault(plain_name("/" + "".join(f"{n}/" for n in s.names[1:])), []).append(s.id)
    seen: dict = {}
    for v in violations:
        ids = v["_ids"] if "_ids" in v else v["uuids"]
        each = [can_be(u, i or "") for u, i in itertools.zip_longest(ids, v["items"])]
        on = next((x for x in each if x), [])  # the first item is the one with the position
        said = by_name.get(plain_name(v["sheet"]), []) if v["sheet"] != "/" else []
        if len(said) == 1 and (not on or said[0] in on):
            v["sheet_id"] = said[0]
        elif len(on) == 1 or (not on and len(sheets) == 1):
            v["sheet_id"] = on[0] if on else sheets[0].id
        elif on:
            seen.setdefault((tuple(v["uuids"]), tuple(v["items"]), v["type"], v["description"]), []).append((v, on))
        first = next((k for k, x in enumerate(each) if x), 0)
        v["_places"] = () if twice else tuple((path[said[0]],) if k == first and v.get("sheet_id") in said else tuple(path[x] for x in e or path) for k, e in enumerate(each))
    for same in seen.values():  # a finding reported once for each sheet of its file: one each, else any and the others named
        for k, (v, on) in enumerate(same):
            v["sheet_id"] = on[k % len(on)]
            if len(same) < len(on):
                v["sheet_ids"] = on
            elif v["_places"]:
                first = next(n for n, p in enumerate(v["_places"]) if p == tuple(path[x] for x in on))
                v["_places"] = (*v["_places"][:first], (path[v["sheet_id"]],), *v["_places"][first + 1:])
