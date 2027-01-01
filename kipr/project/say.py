"""The words for a change: what the viewer's change lists, the BOM, the report and the PR comment show.

Every entry of `schematic.sheets[].changes` and `pcb.changes` carries a `say` (docs/CONTRACT-project.md, "Say"),
made here from the parsed files, and `once()` folds a project's changes so that each part, text and net is said
one time however many files it touches (`changes_once`).

A say is {"title", "is": [[of, before, after], ...], "note", "fields": [[name, before, after], ...],
"lines": [["-" | "+", text], ...], "more_lines"}; empty keys are left out. `is[0]` is the news: a part's value
and DNP have no `of` ("10K DNP" -> "4.7K"), everything else names what differs ("footprint", "R_0402" -> "R_0603")
or is only words ("moved 1.20 mm", None, None). Every text is shortened around the difference, so a before and an
after never read the same.
"""

from __future__ import annotations

import difflib
import itertools
import re

from . import classify

MAX_TEXT = 160  # one before / after
MAX_LINES = 40  # changed lines of one text
MAX_FIELDS = 60
_WORDS = re.compile(r"\s+")
SUPPLIER = re.compile(r"^(lcsc|jlc|digikey|mouser|farnell|newark|arrow|tme|rspn|octopart)")


def squash(v) -> str:
    return _WORDS.sub(" ", str(v)).strip() if v is not None else ""


def clip(s: str, n: int = MAX_TEXT) -> str:
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def clip_pair(a: str, b: str, n: int = MAX_TEXT) -> tuple[str, str]:
    """Both texts in at most `n` characters, cut so that where they start to differ is in both."""
    if len(a) <= n and len(b) <= n:
        return a, b
    same = 0
    for x, y in zip(a, b):
        if x != y:
            break
        same += 1
    start = max(0, same - n // 4)
    if start < 8:
        start = 0

    def cut(s):
        t = ("…" if start else "") + s[start:]
        return t if len(t) <= n else t[: n - 1] + "…"

    return cut(a), cut(b)


def make(title, is_=(), note=None, fields=(), lines=(), more_lines=0) -> dict:
    out = {"title": clip(squash(title), 80)}
    rows = []
    for of, before, after in is_:
        if before is not None and after is not None:
            before, after = clip_pair(str(before), str(after))
        rows.append([str(of or ""), None if before is None else clip(str(before)), None if after is None else clip(str(after))])
    for k, v in (("is", rows), ("note", note), ("fields", list(fields)[:MAX_FIELDS]), ("lines", list(lines)),
                 ("more_lines", more_lines)):
        if v:
            out[k] = v
    return out


# --- parts ---------------------------------------------------------------------------------------


def short_name(lib_id: str) -> str:
    return (lib_id or "").rsplit(":", 1)[-1]


def _value(v) -> str:
    v = squash(v)
    return "" if v == "~" else v  # KiCad's empty value


def value_text(value: str, dnp: bool) -> str:
    return " ".join(x for x in (_value(value), "DNP" if dnp else "") if x) or "no value"


def value_pair(b_value, b_dnp, h_value, h_dnp) -> tuple[str, str]:
    """"10K DNP" / "4.7K"; with the same value on both sides the DNP side is only that: "DNP" / "4.7K"."""
    if _value(b_value) == _value(h_value) and _value(b_value) and bool(b_dnp) != bool(h_dnp):
        return ("DNP", _value(h_value)) if b_dnp else (_value(b_value), "DNP")
    return value_text(b_value, b_dnp), value_text(h_value, h_dnp)


def supplier_of(fields: dict) -> str:
    """The first supplier number among a part's fields (LCSC, Digi-Key, ...): short, one word."""
    for k, v in fields.items():
        v = squash(v)
        if v and v != "~" and len(v) <= 40 and " " not in v and "/" not in v and SUPPLIER.match(classify.norm_key(k)):
            return v
    return ""


def _numbers(fields: dict) -> list[str]:
    from .diff_sch import mpn_of
    out = []
    for v in (squash(mpn_of(fields)), supplier_of(fields)):
        if v and v not in out:
            out.append(clip(v, 60))
    return out


def _yes(v) -> str:
    return "yes" if v else "no"


def _footprint(x) -> str:
    """The footprint name of a symbol (its field) or of a footprint (its own library id)."""
    return short_name(x.footprint if hasattr(x, "in_bom") else x.lib_id)


def part(b, h, extra=(), title: str = "") -> dict:
    """A schematic symbol or a footprint; `b` or `h` is None for an added or removed one. `extra`: what else is
    different, in words ("pads changed", "moved 1.20 mm")."""
    from .diff_sch import mpn_of
    one = h or b
    title = title or one.ref or short_name(one.lib_id) or "Part"
    if b is None or h is None:
        v = value_text(one.value, one.dnp)
        return make(title, [["added", None, v] if b is None else ["removed", v, None]], note=" · ".join(_numbers(one.fields)))
    is_ = []
    new_value = _value(b.value) != _value(h.value)
    if new_value or b.dnp != h.dnp:
        is_.append(["", *value_pair(b.value, b.dnp, h.value, h.dnp)])
    if _footprint(b) != _footprint(h):
        is_.append(["footprint", _footprint(b) or "none", _footprint(h) or "none"])
    bm, hm = squash(mpn_of(b.fields)), squash(mpn_of(h.fields))
    if bm.lower() != hm.lower():
        is_.append(["part number", bm or "none", hm or "none"])
    bs, hs = supplier_of(b.fields), supplier_of(h.fields)
    if bs.lower() != hs.lower():
        is_.append(["supplier number", bs or "none", hs or "none"])
    if b.ref != h.ref:
        is_.append(["reference", b.ref or "none", h.ref or "none"])
    if getattr(b, "side", None) != getattr(h, "side", None):
        is_.append(["side", b.side, h.side])
    if hasattr(b, "in_bom"):  # a symbol
        if short_name(b.lib_id) != short_name(h.lib_id):
            is_.append(["symbol", short_name(b.lib_id), short_name(h.lib_id)])
        for flag, name in (("in_bom", "in BOM"), ("on_board", "on board")):
            if getattr(b, flag) != getattr(h, flag):
                is_.append([name, _yes(getattr(b, flag)), _yes(getattr(h, flag))])
        bf = {**b.fields, "Datasheet": b.datasheet, "Description": b.description}
        hf = {**h.fields, "Datasheet": h.datasheet, "Description": h.description}
    else:
        bf, hf = b.fields, h.fields
    fd = classify.field_diff(bf, hf)
    fields = [[k, *clip_pair(squash(bf.get(k)), squash(hf.get(k)))] for k in fd.significant_keys + fd.minor_keys]
    shown = {x[2] for x in is_} | {None}
    for k in fd.significant_keys:  # who makes or sells it, when the part number does not say it already
        if not is_ and squash(hf.get(k)) not in shown:
            is_.append([k, squash(bf.get(k)) or "none", squash(hf.get(k)) or "none"])
    is_ += [[x, None, None] for x in extra]
    note = " · ".join(_numbers(h.fields))
    if note and new_value and hm and bm.lower() == hm.lower():
        note += " (same part number)"  # a new value on the old order code is worth a look
    if not (new_value or b.dnp != h.dnp or bm.lower() != hm.lower() or bs.lower() != hs.lower() or (is_ and is_[0][0] == "footprint")):
        note = None
    if not is_ and fields:
        is_.append([f"{len(fields)} fields changed" if len(fields) > 1 else f"{clip(fields[0][0], 60)} changed", None, None])
    return make(title, is_, note=note, fields=fields)


# --- texts ---------------------------------------------------------------------------------------


def text_title(text: str) -> str:
    """What a text is called in a list: its first line."""
    first = next((squash(ln) for ln in (text or "").split("\n") if ln.strip()), "")
    return clip(first, 40)


def edits_in(a: str, b: str, around: int = 30) -> list[tuple[str, str]]:
    """The edits of one line as (before, after): the whole line when it is short, else a piece around each edit."""
    if len(a) <= MAX_TEXT and len(b) <= MAX_TEXT:
        return [(a, b)]
    x, y = re.findall(r"\s+|\S+", a), re.findall(r"\s+|\S+", b)
    if len(x) * len(y) > 4_000_000:
        return [clip_pair(a, b)]
    spans = []  # [i0, i1, j0, j1] in characters
    at = lambda w: [0, *itertools.accumulate(map(len, w))]  # noqa: E731
    px, py = at(x), at(y)
    for op, i0, i1, j0, j1 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        s = [px[i0], px[i1], py[j0], py[j1]]
        if spans and s[0] - spans[-1][1] < 2 * around:
            spans[-1] = [spans[-1][0], s[1], spans[-1][2], s[3]]
        else:
            spans.append(s)

    def piece(t, i, j):
        return ("…" if i > around else "") + t[max(0, i - around):j + around] + ("…" if j + around < len(t) else "")

    return [clip_pair(piece(a, i0, i1), piece(b, j0, j1)) for i0, i1, j0, j1 in spans]


def text_lines(b: str, h: str) -> tuple[list, int, bool]:
    """([["-" | "+", line], ...], lines left out, whether only spaces or empty lines differ)."""
    a, z = b.split("\n"), h.split("\n")
    if len(a) * len(z) > 4_000_000:  # not worth a minute: say that it changed
        return [], abs(len(a) - len(z)) or 1, False
    out, blank = [], False
    for op, i0, i1, j0, j1 in difflib.SequenceMatcher(None, a, z, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        old, new = [squash(x) for x in a[i0:i1]], [squash(x) for x in z[j0:j1]]
        old, new = [x for x in old if x], [x for x in new if x]
        if old == new:
            blank = True
            continue
        if len(old) == len(new):  # line by line, each cut to where it differs, at every place
            pairs = [p for x, y in zip(old, new) if x != y for p in edits_in(x, y)]
            a_, z_ = old, new
            old, new = [p[0] for p in pairs], [p[1] for p in pairs]
            if len(pairs) > sum(x != y for x, y in zip(a_, z_)):  # several edits of a line: each one's before and after together
                out += [ln for x, y in pairs for ln in (["-", clip(x)], ["+", clip(y)])]
                continue
        out += [["-", clip(x)] for x in old] + [["+", clip(x)] for x in new]
    return out[:MAX_LINES], max(0, len(out) - MAX_LINES), blank and not out


def text_edit(b: str, h: str, name: str = "Text") -> dict:
    """A text that was edited: before and after of a short one, else the lines that were removed and added."""
    if "\n" not in b.strip() and "\n" not in h.strip() and max(len(b), len(h)) <= 60 and squash(b) != squash(h):
        return make(name, [["", squash(b) or "empty", squash(h) or "empty"]])
    lines, more, spaces = text_lines(b, h)
    bt, ht = text_title(b), text_title(h)
    title = f"{name}: {ht}" if ht and ht == bt else name
    return make(title, [["only spaces changed", None, None]] if spaces else [], lines=lines, more_lines=more)


def text_one(what: str, text: str, name: str = "Text") -> dict:
    """An added or removed text (or label): its lines."""
    lines = [squash(x) for x in text.split("\n") if x.strip()]
    if len(lines) <= 1 and len(text) <= 60:
        v = lines[0] if lines else "empty"
        return make(name, [[what, None, v] if what == "added" else [what, v, None]])
    sign = "+" if what == "added" else "-"
    return make(name, [[what, None, None]], lines=[[sign, clip(x)] for x in lines[:MAX_LINES]], more_lines=max(0, len(lines) - MAX_LINES))


# --- everything drawn or routed --------------------------------------------------------------------


def counted(count: dict, one: str = "", many: str = "") -> str:
    """{"added": 3, "removed": 1} -> "+3 −1"."""
    return " ".join(x for x in (f"+{count['added']}" if count.get("added") else "", f"−{count['removed']}" if count.get("removed") else "",
                                (one if count.get("added", 0) + count.get("removed", 0) == 1 else many)) if x)


def words(title: str, *text: str) -> dict:
    """A change that is only words: "Outline" / "+2 −2 shapes"."""
    return make(title, [[t, None, None] for t in text if t])


# --- one list for a project ------------------------------------------------------------------------

PLACED = re.compile(r"^(moved|rotated|mirrored)\b")
# a footprint's attributes, in words: "now …", "no longer …"
ATTRS = {"exclude_from_bom": "excluded from the BOM", "exclude_from_pos_files": "excluded from position files",
         "board_only": "without a symbol", "allow_missing_courtyard": "allowed without a courtyard",
         "allow_soldermask_bridges": "allowed to have solder mask bridges"}


def attributes(before: list[str], after: list[str]) -> list[str]:
    """What changed in a footprint's attributes."""
    out = [f"now {ATTRS[a]}" for a in after if a in ATTRS and a not in before] + [f"no longer {ATTRS[a]}" for a in before if a in ATTRS and a not in after]
    return out if out and not (set(before) ^ set(after)) - set(ATTRS) else [*out, "attributes changed"]


# what only the schematic, or only the layout, can say of a part: no news about the other one
OWN = {"symbol", "in BOM", "on board", "simulation setting changed", "unit changed", "symbol drawing changed",
       "side", "pads changed", "drawing changed", "3D model changed", "attributes changed", "locked", "unlocked",
       "footprint library renamed", "3D model format changed", *(f"{w} {a}" for w in ("now", "no longer") for a in ATTRS.values())}


def valid(v) -> dict | None:
    """A `say` from a file with everything of the wrong type dropped, or None."""
    if not isinstance(v, dict) or not isinstance(v.get("title"), str):
        return None

    def rows(k, n, first=str):
        out = []
        for r in v.get(k) if isinstance(v.get(k), list) else []:
            if isinstance(r, list) and len(r) == n and isinstance(r[0], first) and all(x is None or isinstance(x, str) for x in r[1:]):
                out.append(r)
        return out

    more = v.get("more_lines")
    return {"title": v["title"], "is": rows("is", 3), "note": v["note"] if isinstance(v.get("note"), str) else "",
            "fields": rows("fields", 3), "lines": [r for r in rows("lines", 2) if r[0] in "+-" and r[0] and r[1] is not None],
            "more_lines": more if isinstance(more, int) and not isinstance(more, bool) and more > 0 else 0}


def of_change(c: dict) -> dict:
    """The say of a change; one from a review made before there were any gets it from its other fields."""
    s = valid(c.get("say"))
    return s or valid(_of_old(c))


def _of_old(c: dict) -> dict:
    get = lambda k: c[k] if isinstance(c.get(k), str) else ""  # noqa: E731
    title = get("ref") or get("net") or get("feature") or get("kind") or "Change"
    dnp = [["DNP changed", None, None]] if isinstance(c.get("whats"), list) and "dnp" in c["whats"] else []
    if get("base") != get("head"):
        of = "" if get("what") in ("value", "edited", "renamed") else get("what")
        return make(title, [[of, "" if get("base") == "~" else get("base"), get("head")]] + dnp)
    if get("kind") in ("text", "label") and get("base"):
        return words(title, get("what") + " (the difference is not in this review)")
    return make(title, [[get("detail") or get("what"), None, None]])


def _dicts(v) -> list[dict]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def once(project: dict) -> dict:
    """The changes of a project, each said one time: {"parts", "moved", "texts", "other"}.

    parts  [{"title", "is", "note", "in": ["schematic", "layout"]}] by reference: what is different about them, not
           where they sit. One row only when the schematic and the layout say the same (what only one of them can
           say, OWN, may stand beside it); else a row for each, and `in` says whose it is.
    moved  the references that only moved, turned or were mirrored
    texts  [{"kind": "text" | "label" | "sheet", "title", "is", "lines", "more_lines", "in"}]
    other  [[kind, what, count], ...] of everything else in the layout (["track", "rerouted", 3]); the schematic's
           wiring is not repeated here, the netlist says what it changed.
    """
    parts: dict[str, list[dict]] = {}
    moved: dict[str, bool] = {}
    texts: dict = {}
    other: dict[tuple, int] = {}

    def add_part(c, where):
        s = of_change(c)
        ref = s["title"]
        news = [x for x in s["is"] if not PLACED.match(x[0])]
        if len(news) < len(s["is"]) and not news:
            moved.setdefault(ref, True)
        if not news:
            return
        rows = parts.setdefault(ref, [])
        if rows and not valid(c.get("say")):  # an older review: the same part again, in other words
            return
        shared = lambda xs: sorted((x for x in xs if x[0] not in OWN), key=str)  # noqa: E731
        for r in rows:
            if where in r["in"]:  # another unit of the part, on this sheet or another
                same = r["is"] == news
            else:
                same = shared(r["is"]) == shared(news) and shared(news) and r["note"] == s["note"]
            if same:
                r["is"] += [x for x in news if x not in r["is"]]
                if where not in r["in"]:
                    r["in"].append(where)
                return
        rows.append({"title": ref, "is": list(news), "note": s["note"], "in": [where]})

    def add_text(c, where):
        s = of_change(c)
        key = repr((c["kind"], s["title"], s["is"], s["lines"], s["more_lines"]))
        t = texts.setdefault(key, {"kind": c["kind"]} | {k: s[k] for k in ("title", "is", "lines", "more_lines") if s[k]} | {"in": []})
        if where not in t["in"]:
            t["in"].append(where)

    sch = project.get("schematic")
    for sheet in _dicts(sch.get("sheets")) if isinstance(sch, dict) else []:
        where = sheet.get("title") if isinstance(sheet.get("title"), str) and sheet.get("title") else str(sheet.get("id") or "schematic")
        for c in _dicts(sheet.get("changes")):
            if c.get("minor") or c.get("move_only") or c.get("power"):
                continue
            if c.get("kind") == "symbol":
                add_part(c, "schematic")
            elif c.get("kind") in ("text", "label", "sheet"):
                add_text(c, where)
    pcb = project.get("pcb")
    for c in _dicts(pcb.get("changes")) if isinstance(pcb, dict) else []:
        if c.get("minor"):
            continue
        kind = c.get("kind") if isinstance(c.get("kind"), str) else "change"
        if kind == "footprint":
            add_part(c, "layout")
        elif kind == "text":
            add_text(c, "layout")
        else:
            what = c.get("what") if isinstance(c.get("what"), str) else "changed"
            if kind == "zone" and what == "fill":
                what = "refilled, no visible change" if isinstance(c.get("refill"), dict) and c["refill"].get("quiet") else "refilled"
            elif kind in ("zone", "board") and what not in ("added", "removed"):
                what += " changed"
            other[(kind, what)] = other.get((kind, what), 0) + 1
    from .diff_pcb import natural_key
    return {"parts": [r for ref in sorted(parts, key=natural_key) for r in parts[ref]],
            "moved": sorted((r for r in moved if r not in parts), key=natural_key),
            "texts": list(texts.values()), "other": [[*k, n] for k, n in other.items()]}
