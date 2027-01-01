"""Render the sticky PR comment (markdown) from project-review.json.

    kipr project ci make-comment --data project-review.json [--run-url URL] [--viewer-url URL] [--site-url URL]
        [--report-url URL] [--data-url URL] [--head-sha SHA] [--note TEXT] > comment.md

The repository may be private (no GitHub Pages), so the comment links to the run and its
artifacts instead of a hosted viewer; the one-file viewer (kipr project single) comes first. All text from the JSON is escaped.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from kipr.library.ci.common import cut, size
from kipr.library.ci.ping import link, sha_marker

from .brief import MAX_ROWS, block, compared, count_of
from .common import (CHECK_KINDS, MARKER, SHA_RE, code, d, font_warning, grid_findings, impedance_rows, load_review, lst, num, plain,
                     safe_http_url, text)

MAX_COMMENT = 60000  # GitHub's hard limit is 65536 characters
TITLE = "## KiCad project review"


ARTIFACTS = (("report", "report"), ("site", "viewer (zip)"), ("data", "data"), ("run", "workflow run"))


def links(run_url=None, site_url=None, report_url=None, data_url=None) -> str:
    """"[report](…) · [viewer (zip)](…)": the files of the run that have a link."""
    urls = {"run": run_url, "site": site_url, "report": report_url, "data": data_url}
    return " · ".join(f"[{name}]({u})" for key, name in ARTIFACTS if urls[key] and (u := safe_http_url(urls[key])))


def build_comment(doc: dict, run_url=None, site_url=None, report_url=None, data_url=None, head_sha=None,
                  note=None, details: bool = True, marker: bool = True, viewer_url=None) -> str:
    projects = doc["projects"]
    base, head = d(doc.get("base")), d(doc.get("head"))
    sha = text(head_sha) or text(head.get("sha"))
    lines = [MARKER] if marker else []
    lines.append(TITLE)
    viewer = safe_http_url(viewer_url) if viewer_url else None
    if viewer:
        lines += [f"### [🧭 Open the review]({viewer})", "One file. If it downloads, open it in your browser.", ""]
    if not projects:
        lines.append("No KiCad project changed.")
    names = [text(p.get("name")) or text(p.get("slug")) for p in projects]
    for p, name in zip(projects, names):
        same = names.count(name) > 1 and text(p.get("path"))  # two boards of one name: say where they are
        lines += block(p, details, MAX_ROWS if len(projects) < 3 else 10, f"{text(p.get('path'))}/{name}" if same else name) + [""]
    if note:
        lines += ["", f"> [!NOTE]\n> {plain(note, 600)}"]
    fw = font_warning(doc)
    if fw:
        lines += ["", "> [!WARNING]", f"> {fw}"]
    errs = [plain(e, 300) for e in lst(doc.get("errors")) if isinstance(e, str)]
    if errs:
        lines += ["", "> [!WARNING]"] + [f"> {e}" for e in errs[:5]]
    lk = links(run_url, site_url, report_url, data_url)
    if lk:
        lines += ["", ("**More files:** " if viewer else "**Open the review:** ") + lk + " (they expire with the run)"]
    foot = []
    if text(base.get("short")) and text(head.get("short")):
        foot.append(f"Compares {code(base.get('short'), 12)} (merge base) with {code(head.get('short'), 12)}")
    kicad = plain(d(doc.get("tool")).get("kicad"), 20)
    if kicad:
        foot.append(f"KiCad {kicad}")
    if sha:
        foot.append(f"kipr project review for {sha[:12] if SHA_RE.fullmatch(sha) else plain(sha[:12], 12)}")  # GitHub links the commit
    end = f"\n\n<sub>{' · '.join(foot)}</sub>\n" if foot else "\n"
    if sha and marker and SHA_RE.fullmatch(sha):
        end += sha_marker(sha) + "\n"
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).rstrip("\n")
    if size(body) + size(end) > MAX_COMMENT and details:
        return build_comment(doc, run_url, site_url, report_url, data_url, head_sha,
                             (note + " " if note else "") + "The details are too long for a comment. Open the review to see them.",
                             details=False, marker=marker, viewer_url=viewer_url)
    if size(body) + size(end) > MAX_COMMENT:  # hundreds of boards: whole lines, and the end stays (the next run looks for it)
        body = cut(body, MAX_COMMENT - size(end) - 60).rsplit("\n", 1)[0] + "\n\nThe list is cut. The review has all of it."
    return body + end


def ping_line(doc: dict, head_sha: str, results_url=None, run_url=None, failed: bool = False) -> str:
    """One line for the "review updated" ping, with the sticky comment's numbers (head_sha validated)."""
    projects = doc["projects"]
    if not projects:
        what = "no results" if lst(doc.get("errors")) else "no KiCad project changed"
    else:
        parts = []
        for kind in ("drc", "erc"):
            cs = [p for p in projects if compared(p, kind)]
            blind = sum(1 for p in projects if compared(p, kind) is False)
            if cs:
                new, fixed = sum(count_of(p, kind, "new") for p in cs), sum(count_of(p, kind, "fixed") for p in cs)
                parts.append(f"{new} new / {fixed} fixed {kind.upper()}" if fixed else
                             f"{new} new {kind.upper()}" if new else f"{kind.upper()} not known" if blind else f"0 {kind.upper()}")
            if blind and (not cs or parts[-1:] != [f"{kind.upper()} not known"]):
                parts.append(f"{kind.upper()} of {blind} board{'s' if blind != 1 else ''} not compared")
        comps = sum(num(d(d(p.get("summary")).get("components")).get(k))
                    for p in projects for k in ("added", "removed", "moved", "changed"))
        parts.append(f"{comps} component{'s' if comps != 1 else ''} changed")
        grids = sum(1 for p in projects for f in grid_findings(p) if f.get("change") not in ("unchanged", "unknown"))
        if grids:
            parts.append(f"{grids} off-grid")
        zs = sum(len(impedance_rows(p, "new")) for p in projects)
        if zs:
            parts.append(f"impedance newly out of tolerance on {zs} layer{'s' if zs != 1 else ''}")
        what = ", ".join(parts)
    if failed or lst(doc.get("errors")):
        what += " (⚠️ see the run)"
    return (f"🔁 KiCad review updated for `{head_sha[:7]}`: {what}"
            + link("results", safe_http_url(results_url)) + link("run", safe_http_url(run_url)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="kipr project ci make-comment", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True, type=Path, help="project-review.json")
    ap.add_argument("--run-url")
    ap.add_argument("--viewer-url", help="the one-file viewer (project-viewer.html)")
    ap.add_argument("--site-url")
    ap.add_argument("--report-url")
    ap.add_argument("--data-url")
    ap.add_argument("--head-sha")
    ap.add_argument("--note")
    a = ap.parse_args(argv)
    doc = load_review(a.data)
    sys.stdout.write(build_comment(doc, a.run_url, a.site_url, a.report_url, a.data_url, a.head_sha, a.note, viewer_url=a.viewer_url))
    return 0


if __name__ == "__main__":
    sys.exit(main())
