"""Shared helpers for the project-review CI tools.

In the privileged publish job, project-review.json comes from a pull-request run and is
UNTRUSTED: every value is type-checked here and every string is escaped (kipr.library.ci.common's
md_* helpers: no raw HTML, @-mentions or remote images) before it reaches markdown or the API.
"""
from __future__ import annotations

import re
from pathlib import Path

from kipr.library.ci.common import (SHA_RE, GitHub, check_repo, check_sha, load_json, log, md_inline,  # noqa: F401
                                    parse_pr_number, safe_http_url, safe_repo_path, truncate, write_outputs)

MARKER = "<!-- kipr-project-review -->"
CHECK_KINDS = ("erc", "drc")
STATUSES = ("added", "removed", "modified", "unchanged")
SEVERITY_ICON = {"error": "🔴", "warning": "🟠"}


# what markdown or GitHub gives a meaning to: written as character references it stays a character
_MARKUP = re.compile(r"[&<>\\`*~\[\]|#@]|(?<!\w)_|_(?!\w)|:(?=/)|(?<=mailto):|(?<=xmpp):", re.I)  # an _ within a word is only that


ZWSP = "&#8203;"  # a zero-width space: what stands on both sides of it is not read as one


def _one_line(v, maxlen: int) -> str:
    return truncate(re.sub(r"\s+", " ", str(v if v is not None else "").replace("\0", "")).strip(), maxlen)


def _characters(s: str) -> str:
    s = _MARKUP.sub(lambda m: f"&#{ord(m.group())};", s)
    s = re.sub(r"(?<=[\w.+-])&#64;", "&#64;" + ZWSP, s)  # GitHub makes a link of an e-mail address, also in <code>,
    return re.sub(r"\b(www)\.", r"\1&#46;", s, flags=re.I)  # and of a bare www.


def code(v, maxlen: int = 120) -> str:
    """A name or a text of the design as <code>: one line, no markup, no links, and GitHub looks for neither
    mentions nor issue numbers inside (a markdown code span would keep `<` and `|`)."""
    s = _characters(_one_line(v, maxlen))
    return f"<code>{s}</code>" if s else ""


def plain(v, maxlen: int = 200) -> str:
    """Untrusted words in the running text, on one line: as code(), with a zero-width space where GitHub would make a
    mention, an issue or a commit of them, and every $ by itself (two make a formula). GitHub looks for these in
    the finished page, where a character reference is the character."""
    s = _one_line(v, maxlen)
    # commit hashes first, while there are no character references with digits in them; digits alone are a date or a part number
    s = re.sub(r"(?<![0-9A-Za-z])(?=[0-9]*[a-f])[0-9a-f]{7,40}(?![0-9A-Za-z])", lambda m: "\0".join(re.findall(".{1,6}", m.group())), s, flags=re.I)
    s = _characters(s).replace("$", "<span>$</span>").replace("&#64;" + ZWSP, "&#64;")
    s = s.replace("&#64;", "&#64;" + ZWSP).replace("&#35;", "&#35;" + ZWSP)
    s = re.sub(r"\b(GH-)(?=\d)", "\\1\0", s, flags=re.I)
    s = re.sub(r"/(issues?|pulls?|discussions)/(?=\d)", "/\\1/\0", s, flags=re.I)
    return s.replace("\0", ZWSP)


def d(v) -> dict:
    return v if isinstance(v, dict) else {}


def lst(v) -> list:
    return v if isinstance(v, list) else []


def num(v) -> int:
    """A non-negative int from untrusted data (bools and junk count as 0)."""
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def text(v) -> str:
    return v if isinstance(v, str) else ""


def load_review(path: Path, max_bytes: int = 50_000_000) -> dict:
    """project-review.json with `projects` normalized to a list of dicts. Raises ValueError."""
    doc = load_json(Path(path), max_bytes=max_bytes)
    if not isinstance(doc, dict):
        raise ValueError(f"{path}: not a project-review.json object")
    doc["projects"] = [p for p in lst(doc.get("projects")) if isinstance(p, dict)]
    return doc


def kind_note(p: dict) -> str:
    """"▦ panel: 4× pic_programmer" / "board without a schematic" / "" (escaped)."""
    if p.get("kind") == "board":
        return "board without a schematic"
    if p.get("kind") != "panel":
        return ""
    srcs = [s for s in lst(d(p.get("panel")).get("sources")) if isinstance(s, dict) and text(s.get("path"))]
    what = ", ".join(f"{num(s.get('copies'))}× {plain(text(s.get('path')).rsplit('/', 1)[-1].removesuffix('.kicad_pcb'), 60)}"
                     for s in srcs[:4])
    return "▦ panel" + (f": {what}" if what else "")


def status_of(p: dict) -> str:
    s = p.get("status")
    return s if s in STATUSES else "modified"



def grid_findings(p: dict) -> list[dict]:
    """checks.grid.items: schematic items off the connection grid (warnings)."""
    return [f for f in lst(d(d(p.get("checks")).get("grid")).get("items")) if isinstance(f, dict)]



def grid_mil(p: dict) -> str:
    v = d(d(p.get("checks")).get("grid")).get("grid_mil")
    return f"{v:g}" if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 10000 else "?"


def grid_line(f: dict) -> str:
    """One off-grid finding: what (reference or label text), kind, sheet and detail, escaped."""
    kind = plain(text(f.get("kind")).replace("_", " "), 30)
    who = text(f.get("ref")) or text(f.get("text"))
    sheet = plain(text(f.get("sheet")), 60)
    return (f"- {SEVERITY_ICON['warning']} Grid: {kind}" + (f" {code(who, 60)}" if who else "") + (f" on {sheet}" if sheet else "")
            + f": {plain(text(f.get('detail')), 200) or 'off the grid'}")


def fnum(v):
    """A finite float from untrusted data, else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
        return None
    return float(v)



IMPEDANCE_FLAG_TEXT = {"new_violation": "newly out of tolerance", "worse_violation": "worse", "no_result": "no result for a part of it", "violation": "out of tolerance", "unsorted_violation": "out of tolerance",
                       "fixed": "back in tolerance", "stackup_shift": "stackup change", "width_change": "width/gap change",
                       "target_change": "target changed"}


# what a new finding says before the one that base has: its `why` (kipr/project/existing.py), none in an older review
WHY = {"worse": "worse, in base", "changed": "changed, in base", "unsure": "may not be new, in base", "net": "another net, in base"}


def why_text(x: dict) -> str:
    return WHY.get(text(x.get("why")), WHY["worse"])


def got_worse(x: dict) -> bool:
    """Whether a new finding, or an impedance row, is the same one as in base and worse."""
    return why_text(x) == WHY["worse"]


def impedance_worse(r: dict) -> bool:
    """Whether a row out of tolerance in both versions is not certainly as bad as before: said by the backend, in an older review by the figures."""
    if "worse_violation" in lst(r.get("flags")):
        return True
    b, h = d(r.get("base")), d(r.get("head"))
    if b.get("within") is not False or h.get("within") is not False or isinstance(h.get("nets_out"), list):
        return False
    old, new = [n for n in lst(b.get("nets")) if isinstance(n, str)], [n for n in lst(h.get("nets")) if isinstance(n, str)]
    return bool(isinstance(b.get("nets"), list) and set(new) - set(old)) or any(
        abs(fnum(h.get(k)) or 0) > abs(fnum(b.get(k)) or 0) + 0.05 for k in ("worst_deviation_pct", "deviation_pct", "length_out_mm")
        if fnum(b.get(k)) is not None)


def impedance_state(r: dict) -> str | None:
    """"new" (newly out of tolerance, or worse than in base), "existing" or "unknown" for a row out of tolerance,
    "noresult" for one that head has no result for, "changed" for one within it whose impedance, width or target
    changed, None for the others. The viewer's impedanceState (findings.js) says the same."""
    flags = [f for f in lst(r.get("flags")) if isinstance(f, str)]
    b, h = d(r.get("base")), d(r.get("head"))
    if impedance_worse(r):
        return "new"
    if "no_result" in flags and "new_violation" not in flags or isinstance(b.get("within"), bool) and h and not isinstance(h.get("within"), bool):
        return "noresult"
    if text(h.get("error")) and not isinstance(h.get("within"), bool):
        return "existing"  # no result in base either
    if h.get("within") is False or "new_violation" in flags or "violation" in flags:
        if "violation" in flags:
            return "existing"
        base = r.get("base")
        # a base row without a result: older reviews called that new
        return "new" if "new_violation" in flags and not (isinstance(base, dict) and base.get("within", True) is None) else "unknown"
    return "changed" if set(flags) & {"stackup_shift", "width_change", "target_change"} else None


def impedance_rows(p: dict, state: str) -> list[dict]:
    rows = [r for r in lst(d(d(p.get("checks")).get("impedance")).get("rows")) if isinstance(r, dict) and impedance_state(r) == state]
    return sorted(rows, key=lambda r: (text(r.get("class")), text(r.get("layer"))))


def impedance_lines(rows: list[dict], icon: str) -> list[str]:
    """One escaped bullet for each row."""
    out = []
    for r in rows:
        if impedance_state(r) == "noresult":
            b, h = d(r.get("base")), d(r.get("head"))
            part = isinstance(h.get("within"), bool)  # only some of its tracks have none
            errors = [text(x.get("error")) for x in lst(h.get("segments")) if isinstance(x, dict) and text(x.get("error"))] if part else []
            why = text(h.get("error")) or (errors[0] if errors else "no controlled length" if h else "the class has no target or tracks in head")
            was = f", in base {fnum(b.get('Z')):.1f} Ω" if fnum(b.get("Z")) is not None else ""
            out.append(f"- {icon} Impedance of {code(text(r.get('class')), 40)} on {plain(text(r.get('layer')), 20)}: no result in head{' for a part of it' if part else ''} ({plain(why, 120)}){was}")
            continue
        t, b, h = d(r.get("target")), d(r.get("base")), d(r.get("head"))
        key = "Zdiff" if t.get("kind") == "differential" else "Z0"
        tz, tol = fnum(t.get("target")), fnum(t.get("tolerance_pct"))
        zb, zh = fnum(b.get("Z")), fnum(h.get("Z"))
        z = (f"{zb:.1f} → {zh:.1f} Ω" if zb is not None and zh is not None and abs(zh - zb) >= 0.05
             else f"{zh:.1f} Ω" if zh is not None else f"{zb:.1f} Ω (removed)" if zb is not None else "no Z")
        dev = fnum(h.get("deviation_pct"))
        out_mm, ctl = fnum(h.get("length_out_mm")), fnum(h.get("length_mm"))
        worst = fnum(h.get("worst_deviation_pct"))
        w = fnum(h.get("width")) if h else fnum(b.get("width"))
        geo = f"w {w:g} mm" if w is not None else ""
        gp = fnum(h.get("gap"))
        if gp is not None:
            geo += f", gap {gp:g} mm"
        flags = [IMPEDANCE_FLAG_TEXT[f] for f in lst(r.get("flags")) if isinstance(f, str) and f in IMPEDANCE_FLAG_TEXT
                 and not f.endswith("violation")]  # the length out of tolerance says that
        sp = fnum(r.get("shift_pct"))
        if sp is not None:
            flags = [f"stackup change {sp:+.1f} %" if f == "stackup change" else f for f in flags]
        out.append(f"- {icon} {key} {code(text(r.get('class')), 40)} on {plain(text(r.get('layer')), 20)}"
                   f" ({plain(text(h.get('structure') or b.get('structure')), 20)}{', ' + geo if geo else ''}): {z}"
                   + (f" vs {tz:g} Ω ±{tol:g} % ({dev:+.1f} %)" if tz is not None and tol is not None and dev is not None else "")
                   + (f"; {out_mm:g} of {ctl:g} mm out of tolerance" + (f" (worst {worst:+.1f} %)" if worst is not None and dev is not None and abs(worst - dev) >= 0.05 else "")
                      if out_mm and ctl is not None else "")
                   + (f": {plain(', '.join(flags), 120)}" if flags else "")
                   + (f" ({why_text(r)} {zb:.1f} Ω" + (f", {fnum(b.get('length_out_mm')):g} mm out" if fnum(b.get("length_out_mm")) else "") + ")"
                      if zb is not None and impedance_worse(r) else ""))
    return out


def missing_fonts(doc: dict) -> list[str]:
    """fonts.missing: faces kicad-cli had to substitute (strings only, at most 20)."""
    return [f for f in lst(d(doc.get("fonts")).get("missing")) if isinstance(f, str) and f][:20]


def font_warning(doc: dict) -> str:
    """The missing-font warning as escaped markdown ("" when every face was available)."""
    faces = missing_fonts(doc)
    if not faces:
        return ""
    one = len(faces) == 1
    names = ", ".join(f"'{plain(f, 60)}'" for f in faces)
    return (f"Font{'' if one else 's'} {names} {'is' if one else 'are'} not available in CI; KiCad substituted "
            f"{'it' if one else 'them'}, so silkscreen text sizes and text-dependent DRC results "
            "(silk_edge_clearance, silk_overlap, text clearance…) may differ from the designer's machine. "
            "DRC violations involving that text are marked *font-dependent*. Commit the font files and pass "
            "them with the <code>fonts</code> workflow input.")


def missing_models_line(p: dict, limit: int = 3, refs_limit: int = 5) -> str:
    """"**3D model missing:** U2 (DIP-14.step), also on base": head's parts whose model file doesn't exist,
    escaped, new ones first, cut to `limit` files ("" when none)."""
    rows = []
    for m in lst(d(d(d(p.get("pcba3d")).get("models")).get("head")).get("missing_models")):
        refs = [r for r in lst(d(m).get("refs")) if isinstance(r, str)]
        if refs and text(m.get("path")):
            rows.append((refs, re.split(r"[/\\]", m["path"])[-1], m.get("also_on_base") is True))
    if not rows:
        return ""
    total = sum(len(refs) for refs, _, _ in rows)
    all_old = all(old for _, _, old in rows)
    out = []
    for refs, name, old in rows[:limit]:
        more = f" +{len(refs) - refs_limit}" if len(refs) > refs_limit else ""
        out.append(", ".join(plain(r, 30) or "?" for r in refs[:refs_limit]) + more
                   + f" ({plain(name, 80)}{', also on base' if old and not all_old else ''})")
    line = f"**3D model missing{f' on {total} parts' if total > 1 else ''}:** " + "; ".join(out)
    if len(rows) > limit:
        line += f"; {len(rows) - limit} more file{'s' if len(rows) - limit > 1 else ''} in the 3D tab"
    return line + (", also on base" if all_old and len(rows) == 1 else "; all also on base" if all_old else "")



def violation_line(v: dict, kind: str) -> str:
    icon = SEVERITY_ICON.get(text(v.get("severity")), "🔵")
    items = "; ".join(plain(i, 100) for i in lst(v.get("items"))[:3] if isinstance(i, str))
    pos = lst(v.get("pos_mm"))
    at = ""
    if len(pos) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in pos):
        at = f" @ ({pos[0]:.2f}, {pos[1]:.2f}) mm" + (f" on {plain(v.get('sheet_id'), 60)}" if text(v.get("sheet_id")) else "")
    faces = [f for f in lst(v.get("font_dependent")) if isinstance(f, str)][:3]
    fd = f" ⚠️ *font-dependent* ({', '.join(plain(f, 40) for f in faces)} missing)" if faces else ""
    return (f"- {icon} {kind.upper()} {code(text(v.get('type')), 40)}: "
            f"{plain(text(v.get('description')), 160)}{at}" + (f" — {items}" if items else "") + fd
            + (f" ({why_text(v)}: {plain(v.get('was'), 160)})" if text(v.get("was")) else ""))
