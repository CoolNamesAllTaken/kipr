"""Semantic diff of two parsed boards (see `kipr.project.board.load`).

Working keys of a change, dropped before the review is written (changelist.strip): `_fp`, what its id is made of
(fingerprint.py: everything one can see of it, before and after), `_of`, the items themselves (unsaid.py), `_zone`, the
uuids of a zone before and after (refill.py)."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

from . import board, classify, geom, say, stack
from .normal import normal
from .fingerprint import of
from boarddd.io.kicad.sexpr import parse
from boarddd.io.kicad.pcb import PcbFile as Board, PcbFootprint as Footprint, Zone

MOVE_EPS = 0.001  # mm
ROT_EPS = 0.01  # degrees

# Order in which a footprint's differences are named when one "what" has to be picked.
FP_WHAT_ORDER = ("footprint", "flipped", "moved", "rotated", "pads", "graphics", "value", "reference",
                 "model", "dnp", "attributes", "fields", "locked", "footprint_library", "model_format",
                 "fields_minor")
FP_GEOMETRIC = {"footprint", "flipped", "moved", "rotated", "pads", "graphics"}
# Changes that don't change the assembled board (kipr.project.classify): a 3D model path that only
# swaps the file format (same dir and stem, e.g. .wrl -> .step), a footprint whose library nickname
# changed while the footprint itself is identical, fields that don't name the part. They are listed
# with minor: true but not counted as "changed".
MINOR_WHATS = classify.MINOR_WHATS
MODEL_EXTS = (".wrl", ".wrz", ".step", ".stp", ".stpz", ".igs", ".iges")


def split_model_ext(path: str) -> tuple[str, str] | None:
    """("dir/stem", ".ext") for a 3D model path with a known model extension, else None."""
    low = path.lower()
    for ext in MODEL_EXTS:
        if low.endswith(ext):
            return path[: -len(ext)], ext
    return None


def model_format_only(bm: list[dict], hm: list[dict]) -> list[tuple[str, str]] | None:
    """[(base ext, head ext)] if the two model lists differ only in file extensions, else None."""
    if len(bm) != len(hm) or bm == hm:
        return None
    swaps = []
    for a, b in zip(bm, hm):
        if {k: v for k, v in a.items() if k != "path"} != {k: v for k, v in b.items() if k != "path"}:
            return None
        if a["path"] == b["path"]:
            continue
        sa, sb = split_model_ext(a["path"]), split_model_ext(b["path"])
        if not sa or not sb or sa[0] != sb[0]:
            return None
        swaps.append((sa[1].lower(), sb[1].lower()))
    return swaps or None


def lib_name(lib_id: str) -> tuple[str, str]:
    nick, _, name = lib_id.rpartition(":")
    return nick, name


def match(base_items, head_items, keys):
    """Pair items across revisions by successive key functions. Returns (pairs, only_base, only_head).
    Several items with one key (the copies of a part in a panel) pair up nearest first."""
    rb, rh = list(base_items), list(head_items)
    pairs = []
    for key in keys:
        ib, ih = defaultdict(list), defaultdict(list)
        for h in rh:
            k = key(h)
            if k:
                ih[k].append(h)
        for b in rb:
            k = key(b)
            if k and k in ih:
                ib[k].append(b)
        for k, bs in ib.items():
            pairs.extend(_pair_nearest(bs, ih[k]))
        used = {id(x) for p in pairs for x in p}
        rb, rh = [b for b in rb if id(b) not in used], [h for h in rh if id(h) not in used]
    return pairs, rb, rh


def _pair_nearest(bs, hs):
    if len(bs) == 1 and len(hs) == 1 or not hasattr(bs[0], "x"):
        return list(zip(bs, hs))
    dist = sorted((math.hypot(b.x - h.x, b.y - h.y), i, j) for i, b in enumerate(bs) for j, h in enumerate(hs))
    out, ub, uh = [], set(), set()
    for _d, i, j in dist:
        if i not in ub and j not in uh:
            ub.add(i)
            uh.add(j)
            out.append((bs[i], hs[j]))
    return out


COPY_NET = re.compile(r"^Board_(\d+)-")  # KiKit's default net renaming, "Board_{n}-{orig}"


def copy_labels(board: Board) -> dict[int, str]:
    """{id(footprint): "R7·2"} for footprints whose reference repeats on the board (the copies of a
    board in a panel): the copy number from KiKit's `Board_<n>-` net prefix of its pads, else its
    rank among the copies (top to bottom, left to right)."""
    by_ref = defaultdict(list)
    for f in board.footprints:
        if f.ref and not f.ref.startswith(("REF", "#")):
            by_ref[f.ref].append(f)
    out = {}
    for ref, fs in by_ref.items():
        if len(fs) < 2:
            continue
        rank = {id(f): i for i, f in enumerate(sorted(fs, key=lambda f: (round(f.y, 1), round(f.x, 1))))}
        for f in fs:
            ns = Counter(m.group(1) for n in (f.pad_nets or {}).values() if n for m in [COPY_NET.match(n)] if m)
            out[id(f)] = f"{ref}·{ns.most_common(1)[0][0] if ns else rank[id(f)]}"
    return out


def copper_span(layers: list[str], copper: list[str]) -> list[str]:
    """Via layers "F.Cu"/"B.Cu" -> every copper layer in between (stack order)."""
    idx = [copper.index(ly) for ly in layers if ly in copper]
    if len(idx) < 2:
        return list(layers)
    lo, hi = min(idx), max(idx)
    return copper[lo:hi + 1]


def cu(f: Footprint) -> str:
    return "B.Cu" if f.side == "bottom" else "F.Cu"


def fp_whats(b: Footprint, h: Footprint) -> tuple[list[str], list[str]]:
    whats, details = [], []
    pads = graphics = False
    if getattr(b, "text", b) != getattr(h, "text", h):  # else the same word for word
        (bp, bg), (hp, hg) = board.looks(b), board.looks(h)
        pads, graphics = bp != hp, bg != hg
    same_body = not pads and not graphics
    if b.lib_id != h.lib_id:
        if lib_name(b.lib_id)[1] == lib_name(h.lib_id)[1] and b.side == h.side and same_body:
            whats.append("footprint_library")
            details.append(f"footprint library {lib_name(b.lib_id)[0] or '-'} -> {lib_name(h.lib_id)[0] or '-'} (same footprint)")
        else:
            whats.append("footprint")
            details.append(f"footprint {b.lib_id} -> {h.lib_id}")
    if b.side != h.side:
        whats.append("flipped")
        details.append(f"side {b.side} -> {h.side}")
    d = math.hypot(h.x - b.x, h.y - b.y)
    if d > MOVE_EPS:
        whats.append("moved")
        details.append(f"moved {d:.3f} mm ({b.x:g}, {b.y:g}) -> ({h.x:g}, {h.y:g})")
    dr = (h.rot - b.rot + 180) % 360 - 180
    if abs(dr) > ROT_EPS:
        whats.append("rotated")
        details.append(f"rotated {b.rot:g}° -> {h.rot:g}°")
    if lib_name(b.lib_id)[1] == lib_name(h.lib_id)[1] and b.side == h.side:
        if pads:
            whats.append("pads")
            details.append("pads changed")
        if graphics:
            whats.append("graphics")
            details.append("footprint graphics changed")
    if b.value != h.value:
        whats.append("value")
        details.append(f"value {b.value} -> {h.value}")
    if b.ref != h.ref:
        whats.append("reference")
        details.append(f"reference {b.ref} -> {h.ref}")
    swaps = model_format_only(b.models, h.models)
    if swaps:
        whats.append("model_format")
        details.append("3D model format " + ", ".join(sorted({f"{x} -> {y}" for x, y in swaps})))
    elif b.models != h.models:
        whats.append("model")
        bm = ", ".join(m["path"] for m in b.models) or "none"
        hm = ", ".join(m["path"] for m in h.models) or "none"
        details.append(f"3D model {bm} -> {hm}" if bm != hm else "3D model offset/scale/rotation changed")
    if b.dnp != h.dnp:
        whats.append("dnp")
        details.append("now DNP" if h.dnp else "no longer DNP")
    ba, ha = [a for a in b.attrs if a != "dnp"], [a for a in h.attrs if a != "dnp"]
    if ba != ha:
        whats.append("attributes")
        details.append(f"attributes {' '.join(ba) or '-'} -> {' '.join(ha) or '-'}")
    fd = classify.field_diff(b.fields, h.fields)
    if fd.significant:
        whats.append("fields")
        details.append("; ".join(fd.significant))
    if fd.minor:
        whats.append("fields_minor")
        details.append("minor: " + "; ".join(fd.minor))
    if b.locked != h.locked:
        whats.append("locked")
        details.append("locked" if h.locked else "unlocked")
    whats.sort(key=FP_WHAT_ORDER.index)
    return whats, details


_FP_WORDS = {"pads": "pads changed", "graphics": "drawing changed", "model": "3D model changed",
             "footprint_library": "footprint library renamed", "model_format": "3D model format changed"}


def _fp_words(b: Footprint, h: Footprint, whats) -> list[str]:
    """The differences that say.part() has no before and after for, in words."""
    dr = (h.rot - b.rot + 180) % 360 - 180
    placed = {"moved": f"moved {math.hypot(h.x - b.x, h.y - b.y):.2f} mm", "rotated": f"rotated {abs(dr):g}°",
              "locked": "locked" if h.locked else "unlocked"}
    out = []
    for w in whats:
        out += say.attributes(*([a for a in f.attrs if a != "dnp"] for f in (b, h))) if w == "attributes" else [x] if (x := _FP_WORDS.get(w) or placed.get(w)) else []
    return out


def _change(kind, what, layers, box, layer=None, **kw):
    c = {"kind": kind, "what": what, "layer": layer or (layers[0] if layers else None),
         "layers": sorted(set(layers)), "bbox_mm": geom.to_xywh(box)}
    c.update({k: v for k, v in kw.items() if v is not None})
    return c


def _print(b: Footprint | None, h: Footprint | None) -> str:
    """What the id of a footprint's change is made of: the items' fields, and where its texts stand."""
    return of("footprint", *(None if f is None else [f.ref, f.value, f.lib_id, f.x, f.y, f.rot, f.side, f.fields, f.attrs, f.dnp, f.locked, f.models, board.footprint(f)] for f in (b, h)))


def diff_footprints(base: Board, head: Board):
    pairs, removed, added = match(base.footprints, head.footprints, [
        lambda f: f.uuid, lambda f: f.ref if f.ref and not f.ref.startswith(("REF", "#")) else None,
        lambda f: (f.lib_id, f.x, f.y)])
    labels = {**copy_labels(base), **copy_labels(head)}  # keys are object ids: no clashes
    name = lambda f: labels.get(id(f), f.ref)  # noqa: E731
    changes, components = [], []
    for f in removed:
        changes.append(_change("footprint", "removed", sorted(f.layers), f.box, layer=cu(f), ref=name(f),
                               detail=f"{f.lib_id} {f.value}", holes=sorted(f.holes) or None,
                               base_bbox_mm=geom.to_xywh(f.box), say=say.part(f, None, title=name(f)), _fp=_print(f, None), _of=[f]))
        components.append(component("removed", f, None, [], name))
    for f in added:
        changes.append(_change("footprint", "added", sorted(f.layers), f.box, layer=cu(f), ref=name(f),
                               detail=f"{f.lib_id} {f.value}", holes=sorted(f.holes) or None,
                               head_bbox_mm=geom.to_xywh(f.box), say=say.part(None, f, title=name(f)), _fp=_print(None, f), _of=[f]))
        components.append(component("added", None, f, [], name))
    for b, h in pairs:
        whats, details = fp_whats(b, h)
        comp_what = [w for w in ("position", "rotation", "footprint", "value", "model", "side", "dnp", "pads",
                                 "graphics", "fields", "footprint_library", "model_format", "fields_minor")
                     if {"position": "moved", "rotation": "rotated", "side": "flipped"}.get(w, w) in whats]
        minor = classify.is_minor(whats)
        if not whats:
            components.append(component("unchanged", b, h, [], name))
            continue
        geo = any(w in FP_GEOMETRIC for w in whats)
        layers = sorted(b.layers | h.layers) if geo else []
        if not geo and ("value" in whats or "reference" in whats):
            layers = sorted(ly for ly in (b.layers | h.layers) if ly.endswith(("Fab", "SilkS")))
        holes = sorted(b.holes | h.holes) if geo and (b.holes or h.holes) else None
        changes.append(_change("footprint", whats[0], layers, geom.union(b.box, h.box), layer=cu(h),
                               ref=name(h) if h.ref else name(b),
                               whats=whats, detail="; ".join(details), holes=holes, minor=minor or None,
                               base_bbox_mm=geom.to_xywh(b.box), head_bbox_mm=geom.to_xywh(h.box),
                               say=say.part(b, h, _fp_words(b, h, whats), title=name(h) if h.ref else name(b)),
                               _fp=_print(b, h), _of=[b, h]))
        # a different part (value, footprint, part number, pads, ...) is the bigger news than where
        # it sits: "changed" wins over "moved"/"rotated"; minor whats never make a part changed
        real = [w for w in whats if w not in ("moved", "rotated") and w not in classify.MINOR_WHATS]
        if real:
            st = "changed"
        elif "moved" in whats:
            st = "moved"
        elif "rotated" in whats:
            st = "rotated"
        else:
            st = "changed"  # minor only (marked below)
        c = component(st, b, h, comp_what or whats, name)
        if minor:
            c["minor"] = True
        components.append(c)
    components.sort(key=lambda c: natural_key(c["ref"]))
    return changes, components


def minor_groups(changes: list[dict]) -> list[dict]:
    """Minor footprint changes grouped by what they are: [{"what", "detail", "count", "refs"}],
    e.g. {"what": "model_format", "detail": "3D model format .wrl -> .step", "count": 112, ...}."""
    groups: dict = {}
    for c in changes:
        if c.get("kind") == "footprint" and c.get("minor"):
            key = (tuple(c.get("whats") or [c["what"]]), c.get("detail") or "")
            groups.setdefault(key, []).append(c.get("ref") or "?")
    out = [{"what": "+".join(k[0]), "detail": k[1], "count": len(refs), "refs": sorted(refs, key=natural_key)}
           for k, refs in groups.items()]
    return sorted(out, key=lambda g: -g["count"])


def natural_key(s: str):
    import re
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s or "")]


def fp_side(f: Footprint | None):
    if f is None:
        return None
    return {"x": f.x, "y": f.y, "rot": f.rot, "side": f.side, "footprint": f.lib_id, "value": f.value,
            "model": f.models[0]["path"] if f.models else None, "models": f.models, "dnp": f.dnp,
            "bbox_mm": geom.to_xywh(f.box), "uuid": f.uuid}


def component(status, b: Footprint | None, h: Footprint | None, what, name=lambda f: f.ref):
    """One part of both boards. `name(footprint)`: what it is listed as on its board, a copy label ("R7·2", see
    copy_labels) or its reference. The part's `ref` is head's name (base's when head has none); the footprint's
    own reference is then `designator`. A side that calls the part something else (it was renumbered) says so
    in its own `ref` (and `designator`)."""
    named = h if h is not None and h.ref else b if b is not None and b.ref else h or b
    c = {"ref": name(named), "status": status, "base": fp_side(b), "head": fp_side(h), "what": list(what)}
    if c["ref"] != named.ref:
        c["designator"] = named.ref
    for side, f in (("base", b), ("head", h)):
        if f is not None and (name(f), f.ref) != (c["ref"], named.ref):
            c[side]["ref"] = name(f)
            if name(f) != f.ref:
                c[side]["designator"] = f.ref
    return c


def _counter_diff(base_items, head_items):
    same = Counter(i.key + i.net for i in base_items) & Counter(i.key + i.net for i in head_items)
    if same:  # word for word: nothing to read again
        left = []
        for items in (base_items, head_items):
            have, rest = Counter(same), []
            for i in items:
                if have[i.key + i.net]:
                    have[i.key + i.net] -= 1
                else:
                    rest.append(i)
            left.append(rest)
        base_items, head_items = left
    cb, ch = Counter(map(board.whole, base_items)), Counter(map(board.whole, head_items))
    removed, added = [], []
    rem, add = cb - ch, ch - cb
    for i in base_items:
        if rem.get(board.whole(i), 0) > 0:
            rem[board.whole(i)] -= 1
            removed.append(i)
    for i in head_items:
        if add.get(board.whole(i), 0) > 0:
            add[board.whole(i)] -= 1
            added.append(i)
    return removed, added


def diff_items(base: Board, head: Board, gap: float = 1.0):
    """Tracks/vias clustered per (layer, net); graphics/outline/text clustered per layer."""
    changes = []
    copper = head.copper or base.copper
    for kinds in (("track", "via"), ("graphic",), ("outline",), ("text",)):
        bi = [i for i in base.items if i.kind in kinds]
        hi = [i for i in head.items if i.kind in kinds]
        removed, added = _counter_diff(bi, hi)
        groups = defaultdict(list)
        for side, lst in (("removed", removed), ("added", added)):
            for it in lst:
                if kinds[0] == "track":
                    lays = [it.layers[0]] if it.kind == "track" else ["via:" + "/".join(it.layers)]
                    for ly in lays:
                        groups[(ly, it.net)].append((side, it))
                else:
                    groups[(it.layers[0] if it.layers else "", "")].append((side, it))
        for (layer, net), members in sorted(groups.items()):
            boxed = [(it.box or [0, 0, 0, 0], (side, it)) for side, it in members]
            for box, grp in geom.cluster(boxed, gap):
                changes.append(_item_change(kinds[0], layer, net, box, grp, copper))
    return changes


def _same_place(grp) -> list:
    """Rows for tracks or vias that only have other settings now (solder mask, filling, ...), [] when more differs."""
    old, new = ({it.key.split(" | ")[0]: it for s, it in grp if s == side} for side in ("removed", "added"))
    if len(old) + len(new) != len(grp) or old.keys() != new.keys():
        return []
    rows = []
    for k, b in old.items():
        x, y = ({c.name: _values(normal(c) or "") or "yes" for c in parse(f"(x {it.more})").children()} for it in (b, new[k]))
        for n in ("tenting", "covering", "plugging", "capping", "filling"):
            if (n in x) != (n in y):
                (x if n in y else y)[n] = "as the board"
        rows += [r for r in _rows(x, y, lambda n: {"tenting": "covered by solder mask"}.get(n, n.replace("_", " "))) if r not in rows]
    return rows[:MAX_ROWS]


def _item_change(kind, layer, net, box, grp, copper):
    n_add = sum(1 for s, _ in grp if s == "added")
    n_rem = len(grp) - n_add
    what = "added" if not n_rem else "removed" if not n_add else "modified"
    first = grp[0][1]
    count = {"added": n_add, "removed": n_rem}
    if layer.startswith("via:"):
        kind = "via"
        via_layers = layer[4:].split("/")
        layers = copper_span(via_layers, copper)
        layer = via_layers[0]
    elif kind == "track" and all(it.kind == "via" for _, it in grp):
        kind, layers = "via", first.layers
    else:
        layers = [layer]
    if kind == "track":
        dl = sum(it.length if s == "added" else -it.length for s, it in grp)
        detail = f"+{n_add}/-{n_rem} segments, length {dl:+.2f} mm"
        if what == "modified":
            what = "rerouted"
        length = f"{dl:+.2f} mm".replace("-", "−") if abs(dl) >= 0.005 else "same length"
        words = say.make(net or "Track", _same_place(grp) or [[f"track {what}, {length}", None, None]])
    elif kind == "via":
        detail = f"+{n_add}/-{n_rem} vias"
        words = say.make(net or "Via", _same_place(grp) or [[say.counted(count, "via", "vias"), None, None]])
    elif kind == "text":
        texts = sorted({it.text for _, it in grp})
        if n_add and n_rem and len(grp) == 2:
            old = next(it.text for s, it in grp if s == "removed")
            new = next(it.text for s, it in grp if s == "added")
            detail = "{!r} -> {!r}".format(*say.clip_pair(old, new, 300)) if old != new else "moved/restyled"
            words = say.text_edit(old, new) if old != new else say.make("Text", [["moved or restyled", None, None]], note=say.text_title(new))
        else:
            detail = "; ".join(repr(t) for t in texts[:5])
            words = say.make("Text", [[say.counted(count, "text", "texts"), None, None]] if len(grp) > 1 else [[what, None, None]],
                             lines=[["-" if s == "removed" else "+", say.clip(say.squash(it.text))] for s, it in grp[:say.MAX_LINES]],
                             more_lines=max(0, len(grp) - say.MAX_LINES))
    else:
        detail = f"+{n_add}/-{n_rem} shapes"
        words = say.words("Outline" if kind == "outline" else "Drawing", say.counted(count, "shape", "shapes"))
    c = _change(kind, what, layers, box, net=net or None, detail=detail, count=count, say=words,
                _fp=of(kind, sorted([s, board.whole(it)] for s, it in grp)), _of=[it for _, it in grp])
    if kind == "via":
        c["holes"] = [stack.span_id(first.layers[0], first.layers[-1], copper) if first.layers else "PTH"]
    return c


_OTHER = {"table": "Table", "barcode": "Barcode", "image": "Image", "target": "Target"}
_UNDRAWN = {"pcbplotparams": "plot settings", "group": "groups", "generated": "tuning patterns", "embedded_files": "embedded files", "embedded_fonts": "embedded fonts",
            "property": "text variables", "page": "paper", "net_class": "net classes"}


def diff_others(base: Board, head: Board):
    """What boarddd leaves out of a board (board.Other), each by itself: a table by its cells."""
    b, h = ([o for o in getattr(x, "others", [])] for x in (base, head))
    changes = []
    removed, added = _counter_diff([o for o in b if o.layers], [o for o in h if o.layers])
    pairs, removed, added = match(removed, added, [lambda o: (o.name, o.uuid) if o.uuid else None, lambda o: (o.name, tuple(o.layers), o.text), lambda o: (o.name, tuple(o.layers))])
    for x, y in [*pairs, *((o, None) for o in removed), *((None, o) for o in added)]:
        one = y or x
        what = "modified" if x and y else "added" if y else "removed"
        words = [[what, None, None]]
        if x and y:
            cells = x.text.split("\n"), y.text.split("\n")
            words = [["", p or "empty", q or "empty"] for p, q in zip(*cells) if p != q] if len(cells[0]) == len(cells[1]) else [["cells", str(len(cells[0])), str(len(cells[1]))]]
            words = words[:MAX_ROWS] + ([[f"and {len(words) - MAX_ROWS} more", None, None]] if len(words) > MAX_ROWS else []) or [["moved or drawn differently", None, None]]
        title = _OTHER.get(one.name, one.name.replace("_", " ").capitalize())
        changes.append(_change("graphic", what, sorted({*(x.layers if x else ()), *(y.layers if y else ())}), geom.union(*(o.box for o in (x, y) if o)) if x and y else one.box,
                               detail=f"{one.name} {what}", say=say.make(title, words, note=say.text_title(one.text.replace("\n", " ")) if one.text and len(words) < 2 and words[0][0] else ""),
                               _fp=of("other", one.name, x and x.key, y and y.key), _of=[o for o in (x, y) if o]))
    removed, added = _counter_diff([o for o in b if not o.layers], [o for o in h if not o.layers])
    if (removed or added) and base.layers and head.layers:  # nothing one sees on the board
        b, h = (dict(o.text.split("\n", 1) for o in x if o.name == "property") for x in (removed, added))
        rows = _rows(b, h)
        names = sorted({_UNDRAWN.get(o.name, o.name.replace("_", " ")) for o in (*removed, *added) if o.name != "property" or not rows})
        changes.append(_change("board", "modified", [], None, minor=True, detail="other settings in the board file", say=say.make("Board", [*rows, *([[f"{', '.join(names)} changed", None, None]] if names else [])]),
                               _fp=of("other", sorted(o.key for o in removed), sorted(o.key for o in added))))
    return changes


def diff_zones(base: Board, head: Board):
    changes = []
    pairs, removed, added = match(base.zones, head.zones, [
        lambda z: z.uuid, lambda z: (z.net, tuple(z.layers), z.name, z.keepout, z.outline),
        lambda z: (z.net, tuple(z.layers), z.name, z.keepout)])

    def label(z: Zone):
        return ("rule area" if z.keepout else "zone") + (f" '{z.name}'" if z.name else "") + (
            f" {z.net}" if z.net else "")

    def title(z: Zone):
        return " ".join(x for x in (z.net, "rule area" if z.keepout else "zone", z.name) if x)

    for z in removed:
        changes.append(_change("zone", "removed", z.layers, z.box, net=z.net or None, detail=label(z), say=say.words(title(z), "removed"), _fp=of("zone", z, None), _zone=(z.uuid, None)))
    for z in added:
        changes.append(_change("zone", "added", z.layers, z.box, net=z.net or None, detail=label(z), say=say.words(title(z), "added"), _fp=of("zone", None, z), _zone=(None, z.uuid)))
    for b, h in pairs:
        whats = []
        if b.outline != h.outline:
            whats.append("outline")
        if b.layers != h.layers:
            whats.append("layers")
        if b.net != h.net:
            whats.append("net")
        if b.settings != h.settings or b.name != h.name:
            whats.append("settings")
        if b.fill != h.fill:
            whats.append("fill")
        if not whats:
            continue
        detail = label(h) + ": " + ", ".join(whats)
        if "net" in whats:
            detail += f" (net {b.net} -> {h.net})"
        changes.append(_change("zone", whats[0], sorted(set(b.layers) | set(h.layers)), geom.union(b.box, h.box),
                               net=h.net or None, whats=whats, detail=detail, say=say.make(title(h), [
                                   ["net", b.net or "none", h.net or "none"] if w == "net" else ["refilled" if w == "fill" else f"{w} changed", None, None]
                                   for w in whats]), _fp=of("zone", b, h), _zone=(b.uuid, h.uuid)))
    return changes


MAX_ROWS = 20  # values of one change of the board that are said
_TITLE = {"rev": "revision", "title": "title", "date": "date", "company": "company"}


def _values(text: str) -> str:
    """"(name 0.1 (front yes))" -> "0.1, front yes"."""
    n = parse(text)
    flat = lambda x: " ".join(flat(c) if isinstance(c, list) else str(c) for c in x)  # noqa: E731
    return ", ".join(x for x in (" ".join(map(str, n.atoms())), *(flat(c) for c in n.children())) if x)


def _stackup(text: str | None) -> dict[str, str]:
    """{"F.Mask thickness": "0.01", "copper finish": "ENIG", ...} of a board's stackup."""
    out: dict = {}
    if not text:
        return out
    for c in parse(text).children():
        if c.name != "layer":
            out[c.name.replace("_", " ")] = " ".join(map(str, c.atoms()))
            continue
        name = str(c.arg(0, ""))
        out[name] = " ".join(map(str, c.atoms()[1:]))  # "addsublayer"
        for v in c.children():  # a dielectric of several sheets has each value several times
            k = f"{name} {v.name.replace('_', ' ')}"
            out[k] = " / ".join(x for x in (out.get(k), " ".join(map(str, v.atoms()))) if x)
    return out


def _rows(b: dict, h: dict, names=lambda k: k) -> list:
    """The values two dicts differ in as rows of a say."""
    rows = [[names(k), b.get(k) or "none", h.get(k) or "none"] for k in dict.fromkeys([*h, *b]) if (b.get(k) or "none") != (h.get(k) or "none")]
    more = len(rows) - MAX_ROWS
    return rows if more <= 0 else [*rows[:MAX_ROWS], [f"{more} more values", None, None]]


def _layer_rows(base: Board, head: Board) -> list:
    bl, hl = ({ly["name"]: (ly["type"], ly.get("user_name") or "") for ly in b.layers} for b in (base, head))
    rows = [["copper layers", str(len(base.copper)), str(len(head.copper))]] if len(base.copper) != len(head.copper) else []
    for what, a, b in (("added", hl, bl), ("removed", bl, hl)):
        names = ", ".join(n for n in a if n not in b)
        if names:
            rows.append(["layers " + what, None, names] if what == "added" else ["layers " + what, names, None])
    for i, of_ in ((0, "type"), (1, "name")):
        b, h = ({n: v[i] for n, v in x.items() if n in bl and n in hl} for x in (bl, hl))
        rows += _rows(b, h, lambda n, of_=of_: f"{n} {of_}")
    return rows or [["layers in another order", None, None]]


def diff_setup(base: Board, head: Board):
    def change(what, detail, rows, *fp, **kw):
        return {"kind": "board", "what": what, "layer": None, "layers": [], "bbox_mm": None, "detail": detail,
                "say": say.make("Board", rows), "_fp": of("board", what, *fp), **kw}

    if not base.layers or not head.layers:  # there is none on that side
        if not base.layers and not head.layers:
            return []
        what, b = ("added", head) if not base.layers else ("removed", base)
        v = ", ".join([f"{len(b.copper)} copper layers"] + ([f"{b.thickness:g} mm"] if b.thickness else []))
        return [change(what, f"board {what}", [[what, None, v] if what == "added" else [what, v, None]], b.setup_key, b.layers, b.thickness, b.title)]
    changes = []
    keys = sorted(set(base.setup_key) | set(head.setup_key))
    diffs = [k for k in keys if base.setup_key.get(k) != head.setup_key.get(k)]
    if "stackup" in diffs:
        det = []
        for k in sorted(set(base.stackup) | set(head.stackup)):
            if base.stackup.get(k) != head.stackup.get(k):
                det.append(f"{k}: {base.stackup.get(k)} -> {head.stackup.get(k)}")
        b, h = (x.setup_key.get("stackup") for x in (base, head))
        rows = [["stackup added" if not b else "stackup removed", None, None]] if not b or not h else _rows(_stackup(b), _stackup(h)) or [["stackup changed", None, None]]
        changes.append(change("stackup", "; ".join(det)[:1000], rows, b, h))
        diffs.remove("stackup")
    if diffs:
        b, h = ({k: _values(x.setup_key[k]) or "yes" for k in diffs if k in x.setup_key} for x in (base, head))
        changes.append(change("setup", "board setup changed: " + ", ".join(diffs),
                              _rows(b, h, lambda k: k.replace("_", " ")) or [["setup changed: " + ", ".join(diffs), None, None]],
                              [[x.setup_key.get(k) for x in (base, head)] for k in diffs], _setup=diffs))
    if base.thickness != head.thickness:
        b, h = (f"{x.thickness} mm" if x.thickness is not None else "none" for x in (base, head))
        changes.append(change("thickness", f"thickness {base.thickness} -> {head.thickness} mm", [["thickness", b, h]], base.thickness, head.thickness))
    bl, hl = ([(ly["name"], ly["type"], ly.get("user_name") or "") for ly in b.layers] for b in (base, head))
    if bl != hl:
        changes.append(change("layers", f"layer stack changed ({len(base.copper)} -> {len(head.copper)} copper layers)", _layer_rows(base, head), bl, hl))
    bt, ht = ({k: v for k, v in b.title.items() if v} for b in (base, head))
    if bt != ht:
        changes.append(change("title block", "title block changed", _rows(bt, ht, lambda k: _TITLE.get(k, k.replace("comment", "comment "))), bt, ht))
    return changes


# Footprint differences that don't change the board's copper or placement: shown together in a
# collapsed "properties" group (the BOM tab has the details).
PROPERTY_WHATS = {"fields", "attributes", "locked", "reference"}
IDENTITY_WHATS = {"footprint", "flipped", "pads", "value", "dnp"}


def significance(c: dict) -> tuple[int, str | None]:
    """(rank, group) of a change: lower ranks matter more to a reviewer. `group` names the
    collapsed bucket a viewer may fold it into: "routing" (tracks, vias), "properties" (footprint
    fields/attributes only) or "minor" (see MINOR_WHATS); None = list it individually."""
    kind, whats = c.get("kind"), set(c.get("whats") or [c.get("what")])
    if c.get("minor"):
        return 9, "minor"
    if kind == "footprint":
        if c["what"] in ("added", "removed") or whats & IDENTITY_WHATS:
            return 0, None
        if whats & {"moved", "rotated"}:
            return 2, None
        if whats <= PROPERTY_WHATS | MINOR_WHATS:
            return 8, "properties"
        return 4, None  # graphics, 3D model
    if kind in ("board", "outline", "fiducial", "tooling", "mousebites"):  # the last three: panels
        return 1, None
    if kind == "zone":
        return 5 if whats == {"fill"} else 3, None
    if kind in ("track", "via"):
        return 6, "routing"
    return 7, None  # texts, graphics


def diff_boards(base: Board, head: Board):
    """-> (changes, components). Changes are sorted by significance (see `significance`): parts
    added/removed/replaced, the outline and board setup, moves, zones, other footprint changes,
    then routing, texts and graphics, property-only and minor changes; within a rank by kind, then
    reference or net. Collapsible buckets carry a `group`."""
    fp_changes, components = diff_footprints(base, head)
    changes = fp_changes + diff_items(base, head) + diff_others(base, head) + diff_zones(base, head) + diff_setup(base, head)
    return sort_changes(changes), components


def sort_changes(changes: list[dict]) -> list[dict]:
    """Order changes by significance (see `diff_boards`) and set their `group`."""
    for c in changes:
        rank, group = significance(c)
        if group:
            c["group"] = group
        c["_rank"] = rank
    changes.sort(key=lambda c: (c["_rank"], c["kind"], natural_key(c.get("ref") or c.get("net") or ""), c.get("layer") or ""))
    for c in changes:
        del c["_rank"]
    return changes


def touched_layers(changes) -> set[str]:
    out = set()
    for c in changes:
        out.update(c.get("layers") or [])
        out.update(c.get("holes") or [])
    return out
