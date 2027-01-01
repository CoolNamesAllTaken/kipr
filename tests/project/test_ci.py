import json
import re

import pytest

from kipr.cli import main as kipr_main
from kipr.project.ci import job_summary, limit_size, make_comment, post_comment, pr_meta
from kipr.project.ci.common import MARKER, load_review

SHA = "a" * 40
EVIL = '<script>alert(1)</script> @octocat ![x](https://evil/x.png) | `tick`'


def violation(kind="track_width", severity="error", uuid="3221cb6a-381f-4645-aae4-cf1c02ac5acb"):
    return {"severity": severity, "type": kind, "description": "Track width (actual 0.15 mm)",
            "items": ["Track [/LED_A] on B.Cu"], "uuids": [uuid], "pos_mm": [193.04, 66.04], "sheet": None}


def review_doc(**over):
    p = {"slug": "board", "name": "board", "path": "hw/board", "status": "modified",
         "summary": {"sheets_changed": 1, "layers_changed": 3,
                     "components": {"added": 1, "removed": 0, "moved": 2, "changed": 1}, "nets_changed": 2,
                     "erc": {"new": 0, "fixed": 1}, "drc": {"new": 1, "fixed": 0}},
         "schematic": {"sheets": [{"id": "root", "title": "board", "status": "modified",
                                   "changes": [{"kind": "symbol", "what": "value", "ref": "R1",
                                                "detail": "value 10k -> 4.7k"},
                                               {"kind": "symbol", "what": "added", "ref": "#PWR01", "power": True}]}]},
         "pcb": {"changes": [{"kind": "footprint", "what": "moved", "ref": "U1", "detail": "moved 1 mm"}],
                 "layers": []},
         "checks": {"erc": {"new": [], "fixed": [violation("pin_not_connected")]},
                    "drc": {"new": [violation()], "fixed": []}},
         "errors": []}
    p.update(over)
    return {"version": 1, "tool": {"kicad": "10.0.6"}, "base": {"short": "1111111", "sha": "1" * 40},
            "head": {"short": "2222222", "sha": SHA}, "projects": [p], "errors": []}


def write(tmp_path, doc, name="project-review.json"):
    f = tmp_path / name
    f.write_text(json.dumps(doc))
    return f


# --- comment ---------------------------------------------------------------------------

def comment(tmp_path, doc, **kw):
    return make_comment.build_comment(load_review(write(tmp_path, doc)), **kw)


def change(kind="symbol", ref="R1", what="value", is_=(("", "10k", "4.7k"),), **over):
    return {"kind": kind, "ref": ref, "what": what, "say": {"title": ref, "is": [list(x) for x in is_]}, **over}


def changed_doc(sch=(), pcb=(), **over):
    return review_doc(schematic={"sheets": [{"id": "root", "title": "main", "status": "modified", "changes": list(sch)}]},
                      pcb={"changes": list(pcb), "layers": []}, **over)


def test_comment_says_each_change_once(tmp_path):
    r7 = (("", "10K DNP", "4.7K"), ("part number", "A", "B"))
    doc = changed_doc([change(ref="R7", is_=r7), change(ref="C1", what="added", is_=[("added", None, "1u")]),
                       change(ref="#PWR01", power=True)],
                      [change("footprint", "R7", is_=r7), change("footprint", "C1", "added", [("added", None, "1u")]),
                       change("footprint", "U1", "moved", [("moved 1.00 mm", None, None)]),
                       {"kind": "track", "what": "rerouted", "net": "A"}, {"kind": "track", "what": "rerouted", "net": "B"},
                       {"kind": "zone", "what": "fill", "net": "GND"}])
    body = comment(tmp_path, doc, run_url="https://github.com/o/r/actions/runs/5", report_url="https://github.com/o/r/actions/runs/5/artifacts/9")
    assert body.startswith(MARKER + "\n## KiCad project review")
    assert "**<code>board</code>**: 2 parts changed, 1 part moved, **1 new DRC finding**, no new ERC findings." in body
    assert "| Part | Before | After |" in body and "| <code>C1</code> | – | <code>1u</code> |" in body
    assert "| <code>R7</code> | <code>10K DNP</code> | <code>4.7K</code> |" in body
    assert body.count("R7") == 1 and body.count("U1") == 1 and "- **Moved:** <code>U1</code>" in body
    assert "- **Layout:** 2 tracks rerouted, zone refilled" in body
    assert "🔴 DRC <code>track_width</code>" in body and "@ (193.04, 66.04) mm" in body and "✅ **Fixed:** 1 ERC" in body
    assert "[report](https://github.com/o/r/actions/runs/5/artifacts/9) · [workflow run]" in body and "viewer (zip)" not in body
    assert "Compares <code>1111111</code> (merge base) with <code>2222222</code> · KiCad 10.0.6" in body
    assert "#PWR01" not in body and "PWR01" not in body  # power symbols are noise in a comment
    assert " 0 " not in body and "0 / " not in body  # a count of 0 is left out


def test_comment_schematic_and_layout_disagree(tmp_path):
    body = comment(tmp_path, changed_doc([change(ref="R1"), change(ref="R2")], [change("footprint", "R1", is_=[("", "10k", "5k")])]))
    assert "| <code>R1</code> (schematic only) | <code>10k</code> | <code>4.7k</code> |" in body
    assert "| <code>R1</code> (layout only) | <code>10k</code> | <code>5k</code> |" in body
    assert "| <code>R2</code> (schematic only) |" in body and "2 parts changed" in body


def test_comment_same_part_number_and_other_news(tmp_path):
    c = change(is_=[("", "10k", "4.7k"), ("footprint", "R_0402", "R_0603"), ("pads changed", None, None), ("unlocked", None, None), ("attributes changed", None, None)])
    c["say"]["note"] = "X1 (same part number)"
    body = comment(tmp_path, changed_doc([c], [change("footprint", "J1", "flipped", [("side", "top", "bottom")])]))
    assert ("<code>4.7k</code>, same part number<br>footprint <code>R_0402</code> → <code>R_0603</code><br>pads changed<br>unlocked<br>and 1 more |") in body
    assert "| <code>J1</code> side | <code>top</code> | <code>bottom</code> |" in body


def test_comment_shows_what_changed_in_a_text(tmp_path):
    say = {"title": "Text: History", "lines": [["-", "old"]] + [["+", f"line {i}"] for i in range(12)], "more_lines": 2}
    body = comment(tmp_path, changed_doc([{"kind": "text", "what": "edited", "say": say}]))
    assert "- **Text: History** (main)<br>− <code>old</code><br>+ <code>line 0</code>" in body and "1 text changed" in body
    assert "line 6" in body and "line 7" not in body and "<br>and 7 more lines" in body


def test_comment_never_guesses_what_is_new(tmp_path):
    d = review_doc()
    checks = d["projects"][0]["checks"]
    checks["erc"] = None
    checks["drc"] = {"base_count": None, "head_count": 7, "new": [], "fixed": [], "compared": False, "unsorted": [violation()] * 7}
    d["projects"][0]["pcb"] = {"changes": [], "layers": [{"id": "F.Cu"}]}
    body = comment(tmp_path, d)
    assert "no ERC result" in body and "7 DRC findings, new or old not known (base has no DRC result)" in body
    assert "no new" not in body and "new DRC finding**" not in body and "Not new" not in body
    ping = make_comment.ping_line(load_review(write(tmp_path, d)), SHA)
    assert "DRC of 1 board not compared" in ping and "0 DRC" not in ping
    d["projects"].append(json.loads(json.dumps(review_doc()["projects"][0])))
    d["projects"][1]["checks"]["drc"] = {"new": [], "fixed": []}  # another board, compared, without new ones
    ping = make_comment.ping_line(load_review(write(tmp_path, d)), SHA)
    assert "DRC not known" in ping and "0 DRC" not in ping


def test_comment_names_what_got_worse(tmp_path):
    d = review_doc()
    d["projects"][0]["checks"]["drc"]["new"][0]["was"] = "warning, actual 0.1700 mm"
    body = comment(tmp_path, d)
    assert "**1 new or worse DRC finding**" in body and "(worse, in base: warning, actual 0.1700 mm)" in body
    (line,) = job_summary.annotations(load_review(write(tmp_path, d)), None)
    assert "title=Worse DRC error" in line


@pytest.mark.parametrize("why, said, headline, title", [
    ("worse", "worse, in base", "new or worse DRC finding", "Worse"), ("changed", "changed, in base", "new DRC finding", "New"),
    ("unsure", "may not be new, in base", "new DRC finding", "New"), (["x"], "worse, in base", "new or worse DRC finding", "Worse")])
def test_comment_says_why_a_finding_is_not_an_old_one(tmp_path, why, said, headline, title):
    d = review_doc()
    d["projects"][0]["checks"]["drc"]["new"][0].update(was="before", why=why)
    body = comment(tmp_path, d)
    assert f"**1 {headline}**" in body and f"({said}: before)" in body
    (line,) = job_summary.annotations(load_review(write(tmp_path, d)), None)
    assert f"title={title} DRC error" in line


def test_comment_part_number_that_changed_with_dnp_only(tmp_path):
    def row(*is_):
        return next(x for x in comment(tmp_path, changed_doc([], [change("footprint", "R1", is_=is_)])).splitlines() if x.startswith("| <code>R1"))
    number = ("part number", "A1", "B2")
    assert "part number <code>A1</code> → <code>B2</code>" in row(("", "DNP", "10k"), number)
    assert "part number" not in row(("", "10k", "20k"), number)  # another value has another number


def test_comment_keeps_its_end_when_the_list_is_cut(tmp_path):
    d = review_doc()
    d["projects"] = [dict(d["projects"][0], slug=f"b{i}", name=f"board-{i}" + "x" * 60) for i in range(600)]
    body = comment(tmp_path, d)
    assert len(body) <= make_comment.MAX_COMMENT and body.endswith(f"<!-- kipr-sha:{SHA} -->\n") and "The list is cut." in body
    assert body.count("<code>") == body.count("</code>")


def test_comment_counts_existing_findings(tmp_path):
    d = review_doc()
    checks = d["projects"][0]["checks"]
    checks["erc"] = {"base_count": 1, "head_count": 1, "new": [], "fixed": [], "compared": True, "existing": [violation()]}
    checks["drc"] = {"base_count": 4, "head_count": 5, "new": [violation()], "fixed": []}  # an older review: no list
    assert "- **Not new:** 1 ERC and 4 DRC findings" in comment(tmp_path, d)
    checks["drc"] = {"base_count": 0, "head_count": 0, "new": [], "fixed": [], "compared": True, "existing": []}
    body = comment(tmp_path, d)
    assert "- **Not new:** 1 ERC finding\n" in body and "no new ERC or DRC findings" in body


def test_comment_of_an_older_review(tmp_path):
    """Without a `say` the change is told by its other fields, and nothing is said to be unchanged."""
    d = changed_doc([{"kind": "symbol", "ref": "R1", "what": "value", "base": "10k", "head": "4.7k", "detail": "value 10k -> 4.7k"},
                     {"kind": "text", "what": "edited", "base": "x" * 300, "head": "x" * 300}],
                    [{"kind": "footprint", "ref": "R1", "what": "value", "detail": "value 10k -> 4.7k"},
                     {"kind": "footprint", "ref": "U1", "what": "moved", "detail": "moved 1 mm"}])
    body = comment(tmp_path, d)
    assert "| <code>R1</code> (schematic only) | <code>10k</code> | <code>4.7k</code> |" in body or "| <code>R1</code> | <code>10k</code> | <code>4.7k</code> |" in body
    assert "the difference is not in this review" in body and "<code>U1</code>" in body and "xxx" not in body
    d["projects"][0]["changes_once"] = "junk"
    d["projects"][0]["schematic"] = {"sheets": 5}
    assert "**<code>board</code>**" in comment(tmp_path, d)


def test_comment_escapes_untrusted_text(tmp_path):
    evil = EVIL + " [click](https://evil.example) https://evil.example www.evil.example a@evil.example #12 GH-12 o/r/issues/12 $z$ 7fd1a60b01f91b314f59955a4e4d4e80d8edf11d **b** _i_ ~~s~~"
    v = violation()
    v.update(description=evil, items=[evil], font_dependent=[evil])
    say = {"title": evil, "is": [["", evil, evil + "2"], [evil, evil, None], [evil, None, None]], "note": evil, "lines": [["+", evil]], "fields": [[evil, evil, evil]]}
    d = changed_doc([{"kind": "symbol", "ref": evil, "say": say}, {"kind": "text", "say": say}, {"kind": "label", "say": dict(say, title="x")}],
                    [{"kind": evil, "what": evil}, {"kind": "footprint", "say": {"title": evil, "is": [["moved", None, None]]}}], name=evil, errors=[evil],
                    netlist={"changes": [{"net": evil, "status": evil, "added": [evil], "removed": [evil], "renamed_from": evil}]})
    d["projects"][0]["checks"] = {"drc": {"new": [v]}, "erc": None}
    d["errors"], d["tool"], d["base"]["short"] = [evil], {"kicad": evil}, evil
    body = comment(tmp_path, d, note=evil)
    for bad in ("<script", "@octocat", "![x]", "](https://evil", "https://evil", "www.evil", " #12", "issues/12", "**b**", " _i_", "~~s", "`"):
        assert bad not in body, bad
    # GitHub looks for mentions and issue numbers in the finished page, but not in <code>
    outside = re.sub(r"<code>.*?</code>", "", body)
    assert "7fd1a60b01f91b" not in outside and "issues/12" not in outside and "$z$" not in outside
    assert "GH-12" not in outside and "GH-&#8203;12" in outside and not re.search(r"&#(64|35);(?!&#8203;)", outside)
    assert "&#60;script&#62;" in body and "&#64;&#8203;octocat" in body and "a&#64;evil" not in body
    rows = [x for x in body.splitlines() if x.startswith("| <code>")]
    assert rows and all(x.count("|") == 4 for x in rows)  # the text's own | does not make a cell


def test_comment_rejects_bad_urls_and_types(tmp_path):
    d = review_doc(schematic=[1], pcb={"changes": [None, 5, {"kind": 7, "say": {"title": "x", "is": [1, ["a"], ["", 5, 6]], "lines": [["*", "x"], 3]}}]},
                   netlist={"changes": "x"}, changes_once={"parts": [1, {"title": 4}, {"title": "R1", "is": 5, "in": 7}], "texts": 1, "other": [[1, 2, 3], ["a", "b", "c"]]},
                   checks={"erc": [1], "drc": {"new": 5, "head_count": "x", "existing": {}}, "grid": {"items": 3}, "impedance": {"rows": [1, {"flags": 3}]}})
    d["projects"][0]["summary"] = {"sheets_changed": True, "components": "lots", "erc": [1]}
    body = comment(tmp_path, d, run_url="javascript:alert(1)", site_url="https://x/)[evil](https://y")
    assert "javascript:" not in body
    assert "](https://x/%29%5Bevil%5D%28https://y)" in body or "https://x/%29" in body
    assert "| <code>R1</code> |" in body


def test_comment_starts_with_the_one_file_viewer(tmp_path):
    plain = comment(tmp_path, review_doc(), run_url="https://x/run", site_url="https://x/site")
    assert "**Open the review:** [viewer (zip)]" in plain and "### [" not in plain
    body = comment(tmp_path, review_doc(), run_url="https://x/run", site_url="https://x/site", viewer_url="https://x/v.html")
    assert body.index("### [🧭 Open the review](https://x/v.html)") < body.index("**<code>board</code>**") < body.index("**More files:**")
    assert "https://x/site" in body and "**Open the review:**" not in body
    assert "evil" not in comment(tmp_path, review_doc(), viewer_url="javascript:evil")


def test_comment_no_projects_and_size_cap(tmp_path):
    assert "No KiCad project changed" in comment(tmp_path, {"projects": [], "head": {"sha": SHA}})
    many = [change(ref=f"R{i}", is_=[("", "x" * 80, "y" * 80)]) for i in range(300)]
    one = comment(tmp_path, changed_doc(many))
    assert one.count("| <code>R") == 25 and "- 275 more parts in the review" in one
    d = changed_doc(many)
    d["projects"] = [dict(d["projects"][0], slug=f"b{i}", name=f"b{i}") for i in range(30)]
    body = comment(tmp_path, d)
    assert len(body) <= make_comment.MAX_COMMENT
    assert "The details are too long for a comment" in body and "| Part |" not in body and "300 parts changed" in body


def test_comment_added_and_removed_projects(tmp_path):
    d = changed_doc([change(ref=f"R{i}", what="added", is_=[("added", None, "1k")]) for i in range(9)], status="added")
    d["projects"].append(dict(review_doc()["projects"][0], status="removed", path="old"))
    body = comment(tmp_path, d)
    assert "**<code>hw/board/board</code>**: new project with 9 parts, **1 new DRC finding**" in body  # two of one name: with the path
    assert "**<code>old/board</code>**: project removed." in body and "| Part |" not in body


def test_make_comment_cli(tmp_path, capsys):
    f = write(tmp_path, review_doc())
    assert kipr_main(["project", "ci", "make-comment", "--data", str(f)]) == 0
    assert capsys.readouterr().out.startswith(MARKER)


# --- job summary / annotations ---------------------------------------------------------

def test_annotations_locate_items_by_uuid(tmp_path):
    repo = tmp_path / "repo"
    (repo / "hw" / "board").mkdir(parents=True)
    (repo / "hw" / "board" / "board.kicad_pcb").write_text(
        '(kicad_pcb\n  (segment (start 0 0) (end 1 1)\n    (uuid "3221cb6a-381f-4645-aae4-cf1c02ac5acb"))\n)\n')
    doc = review_doc()
    doc["projects"][0]["checks"]["drc"]["new"].append(violation("silk_overlap", "warning", uuid="nope"))
    doc["projects"][0]["checks"]["drc"]["new"].append(violation("excluded_thing", "exclusion"))
    lines = job_summary.annotations(load_review(write(tmp_path, doc)), repo)
    assert len(lines) == 2
    assert lines[0].startswith("::error file=hw/board/board.kicad_pcb,line=3,title=New DRC error%3A track_width (board)::")
    assert lines[0].endswith("(at 193.04, 66.04 mm)")
    assert lines[1].startswith("::warning file=hw/board/board.kicad_pcb,line=1,")  # unknown uuid -> main file


def test_annotations_escape_workflow_commands(tmp_path):
    doc = review_doc()
    v = doc["projects"][0]["checks"]["drc"]["new"][0]
    v["description"] = "bad\n::error::injected%"
    v["type"] = "a,b:c"
    (line,) = job_summary.annotations(load_review(write(tmp_path, doc)), None)
    assert "\n" not in line and "::error::injected%25" in line  # newline gone, % escaped
    assert "title=New DRC error%3A a%2Cb%3Ac" in line


def test_annotations_skip_unsafe_project_names_and_paths(tmp_path):
    doc = review_doc(name="../../x;rm", path="/etc")
    assert job_summary.annotations(load_review(write(tmp_path, doc)), tmp_path) == []


def test_job_summary_cli(tmp_path, capsys):
    out = tmp_path / "out"
    out.mkdir()
    write(out, review_doc())
    summ = tmp_path / "summary.md"
    rc = kipr_main(["project", "ci", "job-summary", "--out", str(out), "--annotate", "--repo-dir", str(tmp_path),
                    "--summary", str(summ), "--link", "run=https://github.com/o/r/actions/runs/1",
                    "--link", "site=", "--link", "extra=https://example.com/x"])
    assert rc == 0
    assert capsys.readouterr().out.startswith("::error ")
    text = summ.read_text()
    assert MARKER not in text and "## KiCad project review" in text
    assert "[workflow run](https://github.com/o/r/actions/runs/1)" in text
    assert "- [extra](https://example.com/x)" in text


# --- limit-size ------------------------------------------------------------------------

def make_out(tmp_path):
    out = tmp_path / "out"

    def f(rel, kb):
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * kb * 1024)
        return rel

    doc = review_doc()
    p = doc["projects"][0]
    p["pcb"]["layers"] = [
        {"id": "F.Cu", "status": "modified", "base": {"gerber": f("p/b/pcb/base/F_Cu.gbr", 100), "svg": f("p/b/pcb/base/F_Cu.svg", 100)},
         "head": {"gerber": f("p/b/pcb/head/F_Cu.gbr", 100), "svg": f("p/b/pcb/head/F_Cu.svg", 100)}},
        {"id": "B.Cu", "status": "unchanged", "base": {"gerber": f("p/b/pcb/base/B_Cu.gbr", 100), "svg": f("p/b/pcb/base/B_Cu.svg", 300)},
         "head": {"gerber": f("p/b/pcb/head/B_Cu.gbr", 100), "svg": f("p/b/pcb/head/B_Cu.svg", 300)}}]
    p["pcba3d"] = {"base": {"glb": f("p/b/3d/base.glb", 400), "step": f("p/b/3d/base.step", 500)}, "head": None}
    p["schematic"]["sheets"][0].update({"base": f("p/b/sch/base/root.svg", 50), "head": f("p/b/sch/head/root.svg", 50)})
    write(out, doc)
    return out


def test_limit_size_noop_when_small(tmp_path):
    out = make_out(tmp_path)
    before = (out / "project-review.json").read_text()
    assert limit_size.limit(out, 10 * 1024 * 1024)[0] == 0
    assert (out / "project-review.json").read_text() == before


def test_limit_size_prunes_in_order_and_nulls_paths(tmp_path):
    out = make_out(tmp_path)
    removed, size = limit_size.limit(out, 1200 * 1024)  # total ~2.2 MB
    assert removed == 3 and size <= 1200 * 1024  # STEP, then the two unchanged-layer SVGs
    doc = json.loads((out / "project-review.json").read_text())
    p = doc["projects"][0]
    assert p["pcba3d"]["base"] == {"glb": "p/b/3d/base.glb", "step": None}
    b_cu = p["pcb"]["layers"][1]
    assert b_cu["base"]["svg"] is None and b_cu["base"]["gerber"] == "p/b/pcb/base/B_Cu.gbr"
    assert p["pcb"]["layers"][0]["head"]["svg"] == "p/b/pcb/head/F_Cu.svg"  # changed layer kept
    assert not (out / "p/b/3d/base.step").exists() and (out / "p/b/3d/base.glb").exists()
    assert "artifact size limit: removed SVGs of unchanged layers" in p["errors"]


def test_limit_size_last_resort_and_traversal(tmp_path):
    out = make_out(tmp_path)
    outside = tmp_path / "keep.txt"
    outside.write_text("precious")
    doc = json.loads((out / "project-review.json").read_text())
    doc["projects"][0]["pcb"]["layers"][0]["base"]["svg"] = "../keep.txt"
    write(out, doc)
    removed, size = limit_size.limit(out, 1)
    assert outside.read_text() == "precious"  # never deletes outside OUT
    left = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    assert left == ["p/b/pcb/base/F_Cu.svg", "project-review.json"]  # only the file no longer referenced


# --- pr-meta / post-comment ------------------------------------------------------------

def test_pr_meta(tmp_path):
    assert pr_meta.main(["--pr", "12", "--head-sha", SHA, "--base-sha", "b" * 40, "--merge-base", "c" * 40,
                         "--out", str(tmp_path)]) == 0
    assert json.loads((tmp_path / "pr.json").read_text()) == {
        "pr": 12, "head_sha": SHA, "base_sha": "b" * 40, "merge_base": "c" * 40}
    with pytest.raises(ValueError):
        pr_meta.main(["--pr", "12; rm -rf /", "--head-sha", SHA, "--base-sha", SHA, "--merge-base", SHA,
                      "--out", str(tmp_path)])
    with pytest.raises(ValueError):
        pr_meta.main(["--pr", "1", "--head-sha", "HEAD", "--base-sha", SHA, "--merge-base", SHA, "--out", str(tmp_path)])


class FakeGitHub:
    def __init__(self, comments, token="t"):
        self.token = token
        self.comments = comments
        self.calls = []

    def paginate(self, path, limit_pages=30):
        return self.comments

    def request(self, method, path, body=None, accept=None):
        self.calls.append((method, path, body))
        return {"html_url": "u"}, ""


BOT = {"login": "github-actions[bot]"}


def test_post_comment_create_update_skip():
    gh = FakeGitHub([{"id": 1, "user": {"login": "someone"}, "body": MARKER}])  # not ours
    assert post_comment.publish(gh, "o/r", 3, "B", has_projects=True) == ("created", None)
    assert gh.calls == [("POST", "/repos/o/r/issues/3/comments", {"body": "B"})]
    gh = FakeGitHub([{"id": 7, "user": BOT, "body": "x " + MARKER}])
    assert post_comment.publish(gh, "o/r", 3, "B", has_projects=False)[0] == "updated"
    assert gh.calls == [("PATCH", "/repos/o/r/issues/comments/7", {"body": "B"})]
    gh = FakeGitHub([])
    assert post_comment.publish(gh, "o/r", 3, "B", has_projects=False) == ("skipped", None) and gh.calls == []
    gh = FakeGitHub([])
    assert post_comment.publish(gh, "o/r", 3, "B", has_projects=True, dry_run=True) == ("created", None) and gh.calls == []


def test_post_comment_dry_run_cli_offline(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setattr("kipr.library.ci.common.subprocess.run", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    f = write(tmp_path, review_doc())
    rc = post_comment.main(["--data", str(f), "--repo", "o/r", "--pr", "3", "--head-sha", SHA, "--dry-run",
                            "--comment-out", str(tmp_path / "c.md")])
    assert rc == 0
    out = capsys.readouterr().out
    assert "would be created" in out and MARKER in out
    assert (tmp_path / "c.md").read_text().startswith(MARKER)
    # missing data file (failed run): still a comment, saying so
    rc = post_comment.main(["--data", str(tmp_path / "nope.json"), "--repo", "o/r", "--pr", "3", "--head-sha", SHA,
                            "--dry-run", "--note", "The review run failed"])
    out = capsys.readouterr().out
    assert "project-review.json missing" in out and "The review run failed" in out


def test_ci_dispatch(capsys):
    assert kipr_main(["project", "ci", "--help"]) == 0
    assert "post-comment" in capsys.readouterr().out
    assert kipr_main(["project", "ci", "nope"]) == 2


def test_minor_changes_are_not_in_the_comment(tmp_path):
    minor = [change("footprint", f"R{i}", "model_format", [("3D model format changed", None, None)], minor=True) for i in range(1, 41)]
    body = comment(tmp_path, changed_doc([], [change("footprint", "C1", is_=[("", "1u", "2u")])] + minor))
    assert "1 part changed" in body and "R30" not in body and "3D model format" not in body


def test_model_path_resolution(tmp_path, monkeypatch):
    from kipr.project import models
    monkeypatch.delenv("KICAD_LIBS_DIR", raising=False)
    assert models.resolve("${KICAD_LIBS_DIR}/x.step", str(tmp_path), []) is None
    assert models.resolve("${KICAD9_3DMODEL_DIR}/x.step", str(tmp_path), []) is None
    assert models.resolve("kicad-embed://x.step", str(tmp_path), []) is None
    assert models.resolve("m/x.step", str(tmp_path), []) == [str(tmp_path / "m/x.step")]
    monkeypatch.setenv("KICAD_LIBS_DIR", str(tmp_path / "libs"))
    assert models.resolve("${KICAD_LIBS_DIR}/x.step", str(tmp_path), []) == [str(tmp_path / "libs/x.step")]
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "x.STEP").write_text("")
    stock = tmp_path / "stock"
    (stock / "R.3dshapes").mkdir(parents=True)
    (stock / "R.3dshapes" / "R.step").write_text("")
    text, subs, counts, missing = models.substitute(
        '(model "m/x.wrl") (model "m/y.wrl") (model "${NOPE}/z.wrl") (model "R.3dshapes/R.step") (model "m/a\\"b.step")', str(tmp_path), [str(stock)])
    assert subs == {"m/x.wrl": "m/x.STEP"} and '(model "m/x.STEP")' in text
    assert counts == {"found": 1, "substituted": 1, "missing": 2, "unknown": 1}  # KiCad looks up a relative path in its stock library too
    assert missing == ["m/y.wrl", 'm/a"b.step']


def test_missing_models_names_parts_and_what_is_new():
    from kipr.project import models

    def side(*paths, **over):
        return {"models": [{"path": p, **over} for p in paths]}
    comps = [{"ref": "C1", "base": side("gone.step"), "head": side("gone.step")},
             {"ref": "C2", "base": None, "head": side("gone.step")},           # new part, same missing file
             {"ref": "C3", "base": side("gone.step"), "head": None},           # removed with the PR
             {"ref": "SW1", "base": side("ok.step"), "head": side("ok.step", "typo.step")},
             {"ref": "SW2", "base": side("gone.step"), "head": side("gone.step", hide=True)},
             {"ref": "TP1", "base": side(), "head": side()}, {"ref": "H1", "head": {"models": None}}]
    missing = {"base": ["gone.step"], "head": ["gone.step", "typo.step"]}
    assert models.missing_models("head", missing, comps) == [
        {"path": "gone.step", "refs": ["C2"], "also_on_base": False},
        {"path": "typo.step", "refs": ["SW1"], "also_on_base": False},
        {"path": "gone.step", "refs": ["C1"], "also_on_base": True}]
    assert models.missing_models("base", missing, comps) == [{"path": "gone.step", "refs": ["C1", "C3", "SW2"]}]
    assert models.missing_models("head", {"head": []}, comps) == []


def missing_doc(*rows):
    doc = review_doc()
    doc["projects"][0]["pcba3d"] = {"models": {"base": None, "head": {"missing_models": list(rows)}}}
    return doc


def missing_line(*rows):
    lines = [x for x in make_comment.build_comment(missing_doc(*rows)).splitlines() if "3D model missing" in x]
    assert len(lines) <= 1
    return lines[0] if lines else None


def test_comment_names_missing_models():
    def row(name, *refs, old=False):
        return {"path": f"${{LIBS}}/3d/{name}", "refs": list(refs), "also_on_base": old}
    assert missing_line() is None
    assert missing_line(row("SW.STEP", "SW3")) == "- ⚠️ **3D model missing:** SW3 (SW.STEP)"
    assert missing_line(row("SW.STEP", "SW3", old=True)) == "- ⚠️ **3D model missing:** SW3 (SW.STEP), also on base"
    assert missing_line(row("a.step", "R1"), row("b.step", "R2", "R3", old=True)) == (
        "- ⚠️ **3D model missing on 3 parts:** R1 (a.step); R2, R3 (b.step, also on base)")
    many = [row(f"f{i}.step", *(f"R{i}{k}" for k in range(9)), old=True) for i in range(1, 60)]
    assert missing_line(*many) == ("- ⚠️ **3D model missing on 531 parts:** " + "; ".join(
        f"R{i}0, R{i}1, R{i}2, R{i}3, R{i}4 +4 (f{i}.step)" for i in (1, 2, 3)) + "; 56 more files in the 3D tab; all also on base")


def test_missing_models_are_untrusted_in_comment_and_report(tmp_path):
    from kipr.project import report
    evil = {"path": "x/" + EVIL.replace("/", "_"), "refs": [EVIL, 7, None], "also_on_base": "yes"}
    line = missing_line(evil, "junk", {"path": 5, "refs": ["R1"]}, {"path": "x", "refs": "R1"}, {"path": "x", "refs": []})
    assert line and "also on base" not in line
    assert "<script" not in line and "@octocat" not in line and "![x]" not in line and "\n" not in line
    note = report.missing_models_note(missing_doc(evil)["projects"][0]["pcba3d"])
    assert "&lt;script&gt;" in note and "<script" not in note
    assert report.missing_models_note({"models": {"head": {"missing_models": []}}}) == report.missing_models_note(None) == ""


# --- schematic grid ----------------------------------------------------------------------

def grid_finding(ref="R2", line=17, **over):
    f = {"kind": "symbol", "severity": "warning", "change": "moved", "ref": ref, "text": "10k", "sheet": "root/power",
         "file": "hw/board/power.kicad_sch", "line": line, "uuid": "u1", "pos_mm": [110.0, 50.8],
         "bbox_mm": [108, 45, 4, 11], "off_count": 2, "points": [], "related": [],
         "detail": "2 of 2 pins off the 50 mil grid, e.g. pin 1 at (110, 46.99) (x -0.49 mm)"}
    f.update(over)
    return f


def grid_doc(findings):
    doc = review_doc()
    p = doc["projects"][0]
    p["checks"]["grid"] = {"grid_mil": 50.0, "grid_mm": 1.27, "mode": "changed", "count": len(findings),
                           "points": 2 * len(findings), "items": findings}
    p["summary"]["grid"] = {"count": len(findings), "points": 2 * len(findings)}
    return doc


def test_comment_lists_off_grid_items(tmp_path):
    body = comment(tmp_path, grid_doc([grid_finding()]))
    assert "**1 item off the grid**" in body
    assert "- 🟠 Grid: symbol <code>R2</code> on root/power: 2 of 2 pins off the 50 mil grid, e.g. pin 1 at (110, 46.99)" in body
    many = comment(tmp_path, grid_doc([grid_finding(f"R{i}") for i in range(40)]))
    shown, folded = many.split("<details>")
    assert shown.count("Grid: symbol") == 4 and folded.count("Grid: symbol") == 30 and "36 more new findings" in folded and "- 6 more in the review" in folded
    assert "grid" not in comment(tmp_path, review_doc())  # the check didn't run (older data or --grid-check off)
    # a check of all items also has the ones that were off before, or nobody knows
    old = comment(tmp_path, grid_doc([grid_finding(change="unchanged"), grid_finding("R3", change="unknown")]))
    assert "**1 item off" not in old and "- **Not new:** 1 item off the grid" in old and "**New or old not known:** 1 grid" in old


def test_comment_escapes_grid_text(tmp_path):
    body = make_comment.build_comment(load_review(write(tmp_path, grid_doc([grid_finding(EVIL, detail=EVIL, sheet=EVIL)]))))
    assert "<script>" not in body and "@octocat" not in body and "![x]" not in body


def test_grid_annotations_on_the_sheet_line_after_erc_drc(tmp_path):
    doc = grid_doc([grid_finding(), grid_finding("R3", line="7"), grid_finding("R4", file="/etc/passwd")])
    lines = job_summary.annotations(load_review(write(tmp_path, doc)), None)
    assert lines[0].startswith("::error ") and len(lines) == 4  # the DRC error first
    assert lines[1].startswith("::warning file=hw/board/power.kicad_sch,line=17,"
                               "title=Off the 50 mil grid%3A symbol R2 (board)::symbol R2 on sheet root/power: 2 of 2 pins")
    assert "line=1," in lines[2]  # junk line -> 1
    assert lines[3].startswith("::warning title=")  # unsafe path -> no file
