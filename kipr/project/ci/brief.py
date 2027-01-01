"""One project of a review in a few lines of markdown, for the PR comment and the job summary: what changed, each
change said once (kipr.project.say), and what is new among the findings. Nothing that is 0 is mentioned.

The review comes from a pull request's run and is UNTRUSTED: every value is type-checked and every text goes
through code() or plain() (common.py), which leave no markup, link, mention or issue reference in it.
"""
from __future__ import annotations

from kipr.project import say

from .common import (CHECK_KINDS, SEVERITY_ICON, code, d, got_worse, grid_findings, grid_line, impedance_lines, impedance_rows, impedance_worse, kind_note,
                     lst, missing_models_line, num, plain, status_of, text, violation_line)

MAX_ROWS = 25  # parts in the table
MAX_NETS = 5
MAX_TEXTS = 4
MAX_LINES = 8  # changed lines of one text
MAX_SHOWN = 5  # new findings in sight; the others are folded
MAX_FOLDED = 30


def many(n: int, one: str, more: str | None = None) -> str:
    return f"{n} {one if n == 1 else more or one + 's'}"


def joined(names) -> str:
    names = list(names)
    return " and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else "".join(names)


# --- changes ---------------------------------------------------------------------------------------

def _once(p: dict) -> dict | None:
    """The project's changes, each once: from the review, else (an older one) put together here. None when the
    file is not one that kipr writes."""
    given = p.get("changes_once")
    try:
        o = given if isinstance(given, dict) else say.once(p)
    except (TypeError, ValueError, KeyError, AttributeError):
        return None

    def says(k):
        out = []
        for r in lst(o.get(k)):
            s = say.valid(r)
            if s:
                out.append(s | {"kind": text(r.get("kind")), "in": [x for x in lst(r.get("in")) if isinstance(x, str)]})
        return out

    return {"parts": says("parts"), "texts": says("texts"), "moved": [x for x in lst(o.get("moved")) if isinstance(x, str)],
            "other": [(x[0], x[1], num(x[2])) for x in lst(o.get("other"))
                      if isinstance(x, list) and len(x) == 3 and isinstance(x[0], str) and isinstance(x[1], str)]}


def _news(row) -> str:
    """"footprint A → B", "pads changed" """
    of, b, h = row
    pair = f"{code(b, 80)} → {code(h, 80)}" if b and h else code(b or h, 80)
    return " ".join(x for x in (plain(of, 60), pair) if x)


def part_row(r: dict, twice: bool, both: bool) -> str:
    """One line of the table. `twice`: the part has another row; `both`: the project has a schematic and a board."""
    news = r["is"] or [["changed", None, None]]
    (of, b, h), rest = news[0], news[1:]
    who = code(r["title"], 60)
    if of in ("added", "removed"):
        before, after = code(b, 80) or "–", code(h, 80) or "–"
    elif b is None and h is None:
        before, after = "", plain(of, 80)
    else:
        before, after = code(b, 80), code(h, 80)
        who += f" {plain(of, 40)}" if of else ""
    if not of and not twice and b and h and b.removesuffix(" DNP") != h.removesuffix(" DNP") and "DNP" not in (b, h):
        # another value has another part number; the viewer has them. With the same value a new number is news
        rest = [x for x in rest if x[0] not in ("part number", "supplier number")]
    if not of and r["note"].endswith("(same part number)"):
        after += ", same part number"
    after += "".join("<br>" + _news(x) for x in rest[:3]) + (f"<br>and {len(rest) - 3} more" if len(rest) > 3 else "")
    if len(r["in"]) == 1 and (twice or both and of in ("", "added", "removed", "footprint", "part number", "supplier number", "reference")):
        who += f" ({plain(r['in'][0], 20)} only)"
    return f"| {who} | {before} | {after} |"


def text_lines(t: dict) -> str:
    head = "**Text**" if t["title"] == "Text" else f"**{plain(t['title'], 60)}**"
    if t["in"]:
        head += f" ({plain(t['in'][0], 60)}" + (f" and {len(t['in']) - 1} more)" if len(t["in"]) > 1 else ")")
    news = ", ".join(_news(x) for x in t["is"][:3])
    out = f"- {head}" + (f": {news}" if news else "")
    for sign, line in t["lines"][:MAX_LINES]:
        out += f"<br>{'−' if sign == '-' else '+'} {code(line, 160)}"
    left = len(t["lines"]) - MAX_LINES
    left = max(0, left) + t["more_lines"]
    return out + (f"<br>and {many(left, 'more line')}" if left else "")


def net_line(c: dict) -> str:
    st, was = text(c.get("status")), text(c.get("renamed_from"))
    if st in ("added", "removed"):
        return f"{code(text(c.get('net')), 60)} {st}"
    pins = [f"+{code(x, 20)}" for x in lst(c.get("added")) if isinstance(x, str)] + [f"−{code(x, 20)}" for x in lst(c.get("removed")) if isinstance(x, str)]
    what = " ".join(pins[:4]) + (f" and {len(pins) - 4} more" if len(pins) > 4 else "")
    return code(text(c.get("net")), 60) + (f" (was {code(was, 60)})" if was else "") + (f" {what}" if what else "")


def layout_text(kind: str, what: str, n: int) -> str:
    """"zone refilled", "3 tracks added" """
    name = {"tooling": "tooling hole", "board": ""}.get(kind, kind)
    return f"{plain(name, 30)} {plain(what, 40)}".strip() if n < 2 or kind == "mousebites" else f"{many(n, plain(name or 'board', 30))} {plain(what, 40)}"


def nets_of(p: dict) -> list[dict]:
    return [c for c in lst(d(p.get("netlist")).get("changes")) if isinstance(c, dict) and not text(c.get("net")).startswith("unconnected-(")]


# --- findings --------------------------------------------------------------------------------------

def compared(p: dict, kind: str) -> bool | None:
    """Whether the check has a result for both sides; None: no result for head either."""
    c = d(d(p.get("checks")).get(kind))
    return None if not c else c.get("compared") is not False


def count_of(p: dict, kind: str, state: str) -> int:
    """How many ERC or DRC findings are "new", "fixed", "existing" or "unsorted" (may be new or old)."""
    c = d(d(p.get("checks")).get(kind))
    n = len([v for v in lst(c.get(state)) if isinstance(v, dict)])
    if state == "existing" and compared(p, kind):  # the list may be cut, or missing from an older review
        n = max(n, num(c.get("head_count")) - count_of(p, kind, "new"))
    if state == "unsorted" and compared(p, kind) is False:
        n = max(n, num(c.get("head_count")))
    return n


def findings_text(p: dict) -> list[str]:
    """What the headline says of ERC and DRC: the new ones, else that there are none, and what is not known."""
    out, none = [], []
    for kind in CHECK_KINDS:
        name = kind.upper()
        ok = compared(p, kind)
        if ok is None:
            if d(p.get("schematic" if kind == "erc" else "pcb")):
                out.append(f"no {name} result")
        elif ok is False:
            out.append(many(count_of(p, kind, "unsorted"), f"{name} finding") + f", new or old not known (base has no {name} result)")
        elif n := count_of(p, kind, "new"):
            worse = any(text(d(v).get("was")) and got_worse(d(v)) for v in lst(d(d(p.get("checks")).get(kind)).get("new")))
            out.append("**" + many(n, f"new {'or worse ' if worse else ''}{name} finding") + "**")
        else:
            none.append(name)
    grid = [f for f in grid_findings(p) if f.get("change") not in ("unchanged", "unknown")]
    if grid:
        out.append(f"**{many(len(grid), 'item')} off the grid**")
    z = len(impedance_rows(p, "new"))
    if z:
        out.append(f"**impedance {'newly' if not any(impedance_worse(r) and got_worse(r) for r in impedance_rows(p, 'new')) else 'newly or further'} out of tolerance on {many(z, 'layer')}**")
    lost = len(impedance_rows(p, "noresult"))
    if lost:
        out.append(f"**no impedance result on {many(lost, 'layer')}**")
    if none:
        out.append(f"no new {' or '.join(none)} findings")
    return out


def existing_text(p: dict) -> str:
    """"532 ERC and 199 DRC findings, impedance out of tolerance on 2 layers": what base had, too."""
    parts = [f"{n} {kind.upper()}" for kind in CHECK_KINDS if (n := count_of(p, kind, "existing"))]
    one = parts and sum(count_of(p, k, "existing") for k in CHECK_KINDS) == 1
    out = [f"{joined(parts)} finding{'' if one else 's'}"] if parts else []
    g = len([f for f in grid_findings(p) if f.get("change") == "unchanged"])
    if g:
        out.append(f"{many(g, 'item')} off the grid")
    z = len(impedance_rows(p, "existing"))
    if z:
        out.append(f"impedance out of tolerance or without a result on {many(z, 'layer')}" if any(
            not isinstance(d(r.get("head")).get("within"), bool) for r in impedance_rows(p, "existing")) else f"impedance out of tolerance on {many(z, 'layer')}")
    return ", ".join(out)


def new_lines(p: dict) -> list[str]:
    """One bullet for each new finding: errors first, a library that is not installed last."""
    vs = [(v, kind) for kind in CHECK_KINDS for v in lst(d(d(p.get("checks")).get(kind)).get("new")) if isinstance(v, dict)]
    library = lambda v: text(v.get("type")).startswith(("lib_", "footprint_link_issues"))  # noqa: E731
    vs.sort(key=lambda x: (text(x[0].get("severity")) != "error", library(x[0])))
    lines = [(violation_line(v, kind), library(v)) for v, kind in vs]
    return impedance_lines(impedance_rows(p, "new"), SEVERITY_ICON["error"]) + [x for x, late in lines if not late] + \
        [grid_line(f) for f in grid_findings(p) if f.get("change") not in ("unchanged", "unknown")] + [x for x, late in lines if late]


# --- the project -----------------------------------------------------------------------------------

def block(p: dict, details: bool = True, max_rows: int = MAX_ROWS, name: str | None = None) -> list[str]:
    """The project's lines. `details`: False keeps the headline only (a comment that would be too long)."""
    once = _once(p)
    readable = once is not None
    once = once or {"parts": [], "texts": [], "moved": [], "other": []}
    of_kind = {k: len([t for t in once["texts"] if t["kind"] == k]) for k in ("text", "label", "sheet")}
    st = status_of(p)
    refs = [r["title"] for r in once["parts"]]
    nets = nets_of(p)
    what = []
    if st == "added":
        what.append("new project" + (f" with {many(len(set(refs)), 'part')}" if refs else ""))
    elif st == "removed":
        what.append("project removed")
    else:
        for n, words in ((len(set(refs)), ("part changed", "parts changed")), (len(set(once["moved"])), ("part moved", "parts moved")),
                         (len(nets), ("net changed", "nets changed")), (of_kind["sheet"], ("sheet box changed", "sheet boxes changed")),
                         (of_kind["text"], ("text changed", "texts changed")), (0 if nets else of_kind["label"], ("label changed", "labels changed"))):
            if n:
                what.append(many(n, *words))
        if not what:
            what.append("layout changed" if once["other"] else "no part, net or text changed" if readable else "changes not readable")
    note = kind_note(p)
    out = [f"**{code(name or text(p.get('name')) or text(p.get('slug')), 100)}**{f' ({note})' if note else ''}: "
           + ", ".join(what + ([] if st == "removed" else findings_text(p))) + "."]
    if not details:
        return out
    lines = []
    if st == "modified":
        if refs:
            both = bool(d(p.get("schematic"))) and bool(d(p.get("pcb")))
            out += ["", "| Part | Before | After |", "|---|---|---|"]
            out += [part_row(r, refs.count(r["title"]) > 1, both) for r in once["parts"][:max_rows]]
            if len(refs) > max_rows:
                lines.append(f"- {many(len(refs) - max_rows, 'more part')} in the review")
        if once["moved"]:
            lines.append("- **Moved:** " + ", ".join(code(r, 20) for r in once["moved"][:20])
                         + (f" and {len(once['moved']) - 20} more" if len(once["moved"]) > 20 else ""))
        if nets:
            lines.append("- **Nets:** " + ", ".join(net_line(c) for c in nets[:MAX_NETS]) + (f" and {len(nets) - MAX_NETS} more" if len(nets) > MAX_NETS else ""))
        texts = sorted(once["texts"], key=lambda t: t["kind"] == "label")
        lines += [text_lines(t) for t in texts[:MAX_TEXTS]]
        if len(texts) > MAX_TEXTS:
            lines.append(f"- {many(len(texts) - MAX_TEXTS, 'more text, label or sheet', 'more texts, labels and sheets')} in the review")
        if once["other"]:
            lines.append("- **Layout:** " + ", ".join(layout_text(*x) for x in once["other"][:8]))
    if st != "removed":
        new = new_lines(p)
        lines += new[:MAX_SHOWN]
        lines += impedance_lines(impedance_rows(p, "noresult"), SEVERITY_ICON["warning"])
        fixed = [f"{n} {kind.upper()}" for kind in CHECK_KINDS if (n := count_of(p, kind, "fixed"))]
        if fixed:
            lines.append(f"- ✅ **Fixed:** {joined(fixed)}")
        shifts = impedance_lines(impedance_rows(p, "changed"), SEVERITY_ICON["warning"])
        old = existing_text(p)
        if old:
            lines.append(f"- **Not new:** {old}")
        unknown = len(impedance_rows(p, "unknown")) + len([f for f in grid_findings(p) if f.get("change") == "unknown"])
        if unknown:
            lines.append(f"- **New or old not known:** {many(unknown, 'grid or impedance finding')} (base has no result)")
        mm = missing_models_line(p)
        if mm:
            lines.append("- ⚠️ " + mm)
        errs = [plain(e, 300) for e in lst(p.get("errors")) if isinstance(e, str)]
        folded = new[MAX_SHOWN:MAX_SHOWN + MAX_FOLDED] + shifts[:10] + [f"- ⚠️ {e}" for e in errs[:10]]
        if len(new) > MAX_SHOWN + MAX_FOLDED:
            folded.append(f"- {len(new) - MAX_SHOWN - MAX_FOLDED} more in the review")
        title = [x for x in (many(len(new) - MAX_SHOWN, "more new finding") if len(new) > MAX_SHOWN else "",
                             many(len(shifts), "changed impedance", "changed impedances") if shifts else "", many(len(errs), "export problem") if errs else "") if x]
        if lines:
            out += [""] + lines
        if folded:
            out += ["", f"<details><summary>{', '.join(title)}</summary>", ""] + folded + ["", "</details>"]
    return out
