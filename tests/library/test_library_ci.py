"""Tests for the library review's CI glue (kipr.library.ci): python -m pytest tests/library"""
import json
import re
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lib_mock_site as make_mock  # noqa: E402

from kipr.library.ci import common, deploy_pages, job_summary, post_review, resolve_pr, sanitize_site  # noqa: E402
from kipr.library.ci.make_comment import Ctx, build_comment, finding_key, reencoded_section  # noqa: E402

HEAD = "1627ad2136c15edddf09c6034d03ee3de04acf9b"
PAGES = "0123456789abcdef0123456789abcdef01234567"
REPO = "PantsForBirds/kicad-libs"


class Tmp(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        make_mock.main(self.tmp / "mock")
        self.site = self.tmp / "mock" / "site"
        self.files = json.loads((self.tmp / "mock" / "pr_files.json").read_text())

    def tearDown(self):
        self._td.cleanup()


class TestValidation(unittest.TestCase):
    def test_pr_number(self):
        self.assertEqual(common.parse_pr_number(8), 8)
        self.assertEqual(common.parse_pr_number("12"), 12)
        for bad in ("12; rm -rf /", "-1", 0, True, "1e3", None, 1.5, "../1"):
            with self.assertRaises(ValueError, msg=bad):
                common.parse_pr_number(bad)

    def test_sha_repo(self):
        common.check_sha(HEAD)
        common.check_repo(REPO)
        for bad in ("abc", HEAD.upper(), HEAD + "\n"):
            with self.assertRaises(ValueError):
                common.check_sha(bad)
        with self.assertRaises(ValueError):
            common.check_repo("a/../b")

    def test_markdown_escaping(self):
        text = "<img src=x onerror=alert(1)> @team | ![p](http://e/x.png)\n<!-- component-review -->"
        for s in (common.plain(text), common.code(text)[6:-7], common.prose(text).replace("<br>", "")):
            for bad in "<>@|[]\n":
                self.assertNotIn(bad, s)
        self.assertNotIn(common.MARKER, common.prose(common.MARKER))

    def test_plain_text_makes_no_reference(self):
        """GitHub looks for mentions, issues, commits and formulas in the finished page: a zero-width space parts them."""
        z = common.ZWSP
        for text, want in (("a @team", f"a &#64;{z}team"), ("me@x.example", f"me&#64;{z}x.example"), ("#12", f"&#35;{z}12"), ("gh-12", f"gh-{z}12"),
                           ("o/r/issues/12", f"o/r/issues/{z}12"), ("o/r/pull/7", f"o/r/pull/{z}7"), ("$x$", "<span>$</span>x<span>$</span>"),
                           ("7fd1a60b01f9", f"7fd1a6{z}0b01f9"), ("www.x.example", "www&#46;x.example"), ("https://x.example", "https&#58;//x.example")):
            self.assertEqual(common.plain(text), want)
        # what a library's names and texts really look like stays as it is
        for text in ("R_0402_1005Metric", "SOIC-8-1EP_3.9x4.9mm", "LQW15AN3N9B00D", "0.5 mm (min. 0.2)", "format 20231120 → 20251024", "Custom_Audio:NS4168", "10 µF ±10 %"):
            self.assertEqual(common.plain(text), text)
        self.assertEqual(common.plain("a\0b"), "ab")

    def test_letters_as_github_counts_them(self):
        """An _ or an é before it does not hide a www., a GH- or an _ from GitHub, as Python's \\b and \\w would have it."""
        z, u = common.ZWSP, "&#95;"
        for text, want in (("X_www.x.example", "X_www&#46;x.example"), ("éwww.x.example", "éwww&#46;x.example"), ("éGH-1", f"éGH-{z}1"), ("_gh-1", f"{u}gh-{z}1"),
                           ("__i__", f"{u}{u}i{u}{u}"), ("a__b", f"a{u}{u}b"), ("a_b", "a_b"),
                           ("CVE-2021-44228", f"CVE-{z}2021-44228"), ("xGHSA-jfh8-c2jp-5v3q", f"xGHSA-{z}jfh8-c2jp-5v3q"), (":tada:", f":{z}tada:"), ("a:+1:", f"a:{z}+1:")):
            self.assertEqual(common.plain(text), want)
            self.assertEqual(common.prose(text), want)
        self.assertEqual(common.code("X_www.x.example"), "<code>X_www&#46;x.example</code>")
        for text in ("12:30:45", "Device:R:C", "a: b: c"):
            self.assertEqual(common.plain(text).replace(z, ""), text)
        self.assertEqual(common.plain("12:30:45"), "12:30:45")

    def test_characters_that_nobody_sees_are_left_out(self):
        for hidden in "\0\x01\x7f\u00ad\u200b\u200d\u200e\u202e\u2066\u2069\ufeff\u3164\U000e0041":
            for f in (common.plain, common.prose, lambda v: common.code(v)[6:-7]):
                self.assertEqual(f(f"a{hidden}b"), "ab", ascii(hidden))
            self.assertEqual(common.plain(f"GH-{hidden}1"), f"GH-{common.ZWSP}1")
        for seen in ("é 漢 µ Ω °", "😀", "עברית", "a\u00a0b"):
            self.assertEqual(common.plain(seen), " ".join(seen.split()))
        self.assertEqual(common.code("a\ud83d"), "<code>a\ufffd</code>")

    def test_a_text_begins_no_list_and_no_line(self):
        for text, want in (("- a", "&#45; a"), ("+ a", "&#43; a"), ("1. a", "1&#46; a"), ("12) a", "12&#41; a"), ("---", "&#45;--"), ("- - -", "&#45; - -"), ("===", "&#61;=="), ("-", "&#45;"),
                           ("-5 V", "-5 V"), ("+3V3", "+3V3"), ("1.5 k", "1.5 k"), ("a - b", "a - b"), ("2026-12-31", "2026-12-31")):
            self.assertEqual((common.plain(text), common.prose(text)), (want, want))

    def test_a_text_is_no_box_to_tick_and_no_coloured_note(self):
        """GitHub reads "[x] " at the start of a list entry and "[!NOTE]" at the start of a quote, also as character references."""
        z = common.ZWSP
        for text, want in (("[x] a", f"&#91;{z}x&#93; a"), ("[X] a", f"&#91;{z}X&#93; a"), ("[ ] a", f"&#91;{z} &#93; a"), ("[!NOTE]", f"&#91;{z}!NOTE&#93;"), ("[!warning]\na", None),
                           ("[1] a", "&#91;1&#93; a"), ("a [x] b", "a &#91;x&#93; b")):
            for f in (common.plain, common.prose):
                self.assertEqual(f(text), want or f"&#91;{z}!warning&#93;" + (" a" if f is common.plain else "<br>a"))
        manifest = {"items": [], "reencoded_items": [], "reencoded_files": [{"note": "[x] done"}, {"note": "[!NOTE]\nread"}]}
        ctx = Ctx(Path("none"), REPO, 8, HEAD, "https://x.example", None)
        body = "\n".join(reencoded_section(ctx, manifest))
        self.assertIn(f"\n- &#91;{z}x&#93; done\n- &#91;{z}!NOTE&#93;<br>read", body)
        self.assertIn(f"\n> &#91;{z}!NOTE&#93;<br>read", job_summary.summary(Path("none"), manifest, None, []))

    def test_lengths_count_an_emoji_as_two(self):
        self.assertEqual((common.size("a😀"), common.cut("a😀b", 2), common.cut("a😀b", 3), common.cut("ab", 9)), (3, "a", "a😀", "ab"))
        self.assertEqual(common.truncate("😀" * 5, 10), "😀" * 5)
        self.assertEqual(common.truncate("😀" * 6, 10), "😀" * 4 + "…")
        self.assertEqual(common.fitting(["😀" * 5, "b"], 11, "{n} more"), ["😀" * 5, "1 more"])

    def test_prose_keeps_our_own_markdown_only(self):
        s = common.prose("Pin `A|B` has **no** number ([F5.3](https://klc.kicad.org/footprint/f5/f5.3/)).\n\n# not a heading\n- [x](https://e.example) `open")
        self.assertEqual(s, "Pin <code>A&#124;B</code> has <b>no</b> number ([F5.3](https://klc.kicad.org/footprint/f5/f5.3/))."
                            f"<br>&#35;{common.ZWSP} not a heading<br>- &#91;x&#93;(https&#58;//e.example) &#96;open")
        for other in ("[F5.3](https://klc.kicad.org.e.example/)", "[F5.3](https://klc.kicad.org/a)b(c)", "[Fix](https://klc.kicad.org/)", "**a `b** c`"):
            self.assertNotIn("](https://klc.kicad.org.e", common.prose(other))
        self.assertNotIn("[Fix]", common.prose("[Fix](https://klc.kicad.org/)"))
        self.assertEqual((common.prose(None), common.plain(None), common.code(None)), ("", "", ""))

    def test_files_with_odd_values_still_get_a_comment(self):
        """A list, an object or half a surrogate pair where a text belongs: the PR keeps its comment, and the rest of it is right."""
        with tempfile.TemporaryDirectory() as td:
            site = Path(td)
            finding = {"severity": "error", "category": "c", "message": "told", "line": 2, "path": "lib_fp/A.pretty/B.kicad_mod"}
            item = {"id": "a", "slug": "a", "kind": "footprint", "library": "A", "name": "B", "status": "added", "path": "lib_fp/A.pretty/B.kicad_mod"}
            for where, keys in (("item", ("id", "kind", "status", "library", "name", "path", "slug", "warnings", "renders", "line_range", "reencode", "datasheet")),
                                ("finding", ("severity", "category", "message", "suggestion", "path", "line")), ("review", ("verdict", "summary", "checks", "klc", "findings"))):
                for key in keys:
                    for odd in ([1], {"a": [1]}, 7, True, "\ud800", "a\udc00b", {"head": {"a": 1}}, {"head": [[1]]}):
                        i, f = dict(item), dict(finding)
                        r = {"verdict": "fail", "findings": [f]}
                        {"item": i, "finding": f, "review": r}[where][key] = odd
                        manifest = {"items": [i, {**item, "id": "z", "slug": "z", "name": "Other"}]}
                        (site / "manifest.json").write_text(json.dumps(manifest))
                        (site / "review.json").write_text(json.dumps({"items": {"a": r, "z": {"verdict": "warn", "findings": [finding]}}, "pr_findings": [f]}))
                        with self.subTest(where=where, key=key, odd=ascii(odd)):
                            m, rv = common.load_site(site)
                            body = build_comment(Ctx(site, REPO, 8, HEAD, "https://x.example", None), m, rv)
                            self.assertIn("A:Other", body)
                            self.assertTrue(body.startswith(common.MARKER) and HEAD in body)
                            inline, _ = post_review.inline_candidates(m, rv, {"lib_fp/A.pretty/B.kicad_mod": {1, 2}})
                            sent = [body, [post_review.inline_body(x, y) for x, y, _p in inline], post_review.check_payload(HEAD, m, rv, "https://x.example/", "neutral"), job_summary.annotations(m, rv)]
                            json.dumps(sent, ensure_ascii=False).encode("utf-8")

    def test_findings_of_the_pr_that_are_no_list(self):
        for odd in (7, True, "text", {"a": 1}, None):
            review = {"items": {}, "pr_findings": odd}
            self.assertEqual(job_summary.annotations({"items": []}, review), [], odd)
            self.assertIn("Component review", job_summary.summary(Path("none"), {"items": []}, review, []))

    def test_a_deeply_nested_file_is_one_that_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as td:
            site = Path(td)
            (site / "manifest.json").write_text('{"items": ' + "[" * 200_000 + "]" * 200_000 + "}")
            (site / "review.json").write_text('{"items": ' + '{"a":' * 200_000 + "1" + "}" * 200_000 + "}")
            manifest, review = common.load_site(site)
            self.assertEqual((manifest["items"], review), ([], None))
            self.assertTrue(build_comment(Ctx(site, REPO, 8, HEAD, "https://x.example", None), manifest, review).startswith(common.MARKER))

    def test_annotations_stay_one_line_and_one_command(self):
        text = "x\r\n::error::planted\n##[error]y\u2028\x85\x0b::warning::z%0A::stop-commands::t,title=q:: @team <b>"
        finding = {"severity": "error", "category": text, "message": text, "suggestion": text, "line": 3}
        items = [{"id": k, "library": text, "name": text, "path": p} for k, p in (("a", "lib_fp/a,b:.kicad_mod"), ("b", "lib_fp/A.pretty/a,line=9.kicad_mod"))]
        out = job_summary.annotations({"items": items}, {"items": {k: {"findings": [finding]} for k in "ab"}, "pr_findings": [{**finding, "path": "lib_3d/x.step"}]})
        self.assertEqual(len(out), 2)  # a path with a colon is none, and that finding is not annotated
        for line in out:
            self.assertNotRegex(line, r"[\r\n]")  # what ends a line for the runner
            self.assertTrue(line.startswith("::error file="))
            self.assertEqual(line.split("::")[1].count(","), 2, line)  # file, line, title, and no other property

    def test_urls(self):
        self.assertIsNone(common.safe_http_url("javascript:alert(1)"))
        self.assertNotIn(")", common.safe_http_url("https://x.com/a)b"))

    def test_repo_path(self):
        self.assertTrue(common.safe_repo_path("lib_fp/A.pretty/B (1).kicad_mod"))
        for bad in ("../x", "/etc/passwd", "a/../../b", "a\nb"):
            self.assertIsNone(common.safe_repo_path(bad), bad)


class TestSanitize(Tmp):
    def test_drops_active_content(self):
        src = self.site
        slug_dir = next((src / "items").iterdir())
        (src / "index.html").write_text("<script>evil()</script>")
        (slug_dir / "x.js").write_text("evil()")
        (slug_dir / "evil.svg").write_text('<svg><script>alert(1)</script></svg>')
        (slug_dir / "evil2.svg").write_text('<svg><image href="https://evil/x"/></svg>')
        (slug_dir / "evil3.svg").write_text('<svg onload="x()"/>')
        (slug_dir / "link.png").symlink_to("/etc/passwd")
        (src / "other").mkdir()
        (src / "other" / "a.png").write_bytes(b"x")
        dst = self.tmp / "clean"
        stats = sanitize_site.sanitize(src, dst)
        kept = {str(p.relative_to(dst)) for p in dst.rglob("*") if p.is_file()}
        self.assertIn("manifest.json", kept)
        self.assertNotIn("review.json", kept)
        self.assertNotIn("index.html", kept)
        for name in ("x.js", "evil.svg", "evil2.svg", "evil3.svg", "link.png"):
            self.assertFalse((dst / slug_dir.relative_to(src) / name).exists(), name)
        self.assertFalse((dst / "other").exists())
        self.assertTrue(any(k.endswith("head.svg") for k in kept))
        self.assertTrue(stats["dropped"])

    def test_requires_manifest(self):
        (self.site / "manifest.json").unlink()
        with self.assertRaises(SystemExit):
            sanitize_site.sanitize(self.site, self.tmp / "clean")


class TestSanitizeLimits(Tmp):
    def item_dir(self, idx=0):
        m = json.loads((self.site / "manifest.json").read_text())
        return m, m["items"][idx]["slug"]

    def add_step(self, name, size, magic=True):
        m, slug = self.item_dir()
        p = self.site / "items" / slug / name
        with open(p, "wb") as f:
            f.write(b"ISO-10303-21;\nHEADER;\n" if magic else b"not a step file")
            f.truncate(size)
        m["items"][0]["model3d"] = [{"path_raw": "x", "file": f"items/{slug}/{name}"}]
        m["items"][0]["geom"] = {"head": f"items/{slug}/head_geom.json", "base": None}
        (self.site / "items" / slug / "head_geom.json").write_text('{"bbox": [0, 0, 1, 1], "pads": []}')
        (self.site / "manifest.json").write_text(json.dumps(m))
        return slug

    def test_geom_and_step_kept(self):
        slug = self.add_step("model_1.step", 1000)
        sanitize_site.sanitize(self.site, self.tmp / "clean")
        clean = self.tmp / "clean" / "items" / slug
        self.assertTrue((clean / "model_1.step").is_file())
        self.assertTrue((clean / "head_geom.json").is_file())
        m = json.loads((self.tmp / "clean" / "manifest.json").read_text())
        self.assertEqual(m["items"][0]["model3d"][0]["file"], f"items/{slug}/model_1.step")

    def test_step_cap_nulls_manifest(self):
        slug = self.add_step("model_1.step", 26 * 1024 * 1024)
        stats = sanitize_site.sanitize(self.site, self.tmp / "clean")
        self.assertFalse((self.tmp / "clean" / "items" / slug / "model_1.step").exists())
        m = json.loads((self.tmp / "clean" / "manifest.json").read_text())
        self.assertIsNone(m["items"][0]["model3d"][0]["file"])
        self.assertTrue(any("model_1.step not published" in w for w in m["items"][0]["warnings"]))
        self.assertEqual(stats["manifest_refs_nulled"], 1)

    def test_fake_step_dropped(self):
        slug = self.add_step("model_1.step", 1000, magic=False)
        sanitize_site.sanitize(self.site, self.tmp / "clean")
        self.assertFalse((self.tmp / "clean" / "items" / slug / "model_1.step").exists())

    def test_site_budget_drops_bulky_first(self):
        slug = self.add_step("model_1.step", 3 * 1024 * 1024)
        sanitize_site.sanitize(self.site, self.tmp / "clean", max_total=2 * 1024 * 1024)
        clean = self.tmp / "clean" / "items" / slug
        self.assertFalse((clean / "model_1.step").exists())
        self.assertTrue((clean / "head.png").exists())
        self.assertTrue((clean / "head_geom.json").exists())


class TestReview(Tmp):
    def load(self):
        return common.load_site(self.site)

    def test_right_lines(self):
        self.assertEqual(post_review.right_lines("@@ -10,4 +10,5 @@\n x\n-y\n+z\n+w\n x\n x\n"), {10, 11, 12, 13, 14})
        self.assertEqual(post_review.right_lines("@@ -0,0 +1,2 @@\n+a\n+b\n\\ No newline at end of file"), {1, 2})

    def test_inline_only_in_diff(self):
        manifest, review = self.load()
        allowed = post_review.commentable(self.files)
        inline, rest = post_review.inline_candidates(manifest, review, allowed)
        got = {(p, f["line"]) for _i, f, p in inline}
        self.assertIn(("lib_sch/Custom_Audio.kicad_sym", 130), got)
        # patch omitted by GitHub for an added file -> bounded by its additions
        self.assertIn(("lib_fp/Custom_Connector_Card.pretty/microSD_SHOU-HAN_TF-PUSH.kicad_mod", 120), got)
        self.assertNotIn(9999, {line for _p, line in got})
        # modified file, line 3 outside the hunk; info findings never inline
        self.assertFalse(any(p.endswith("SH1421.kicad_mod") for p, _l in got))
        self.assertFalse(any(f["severity"] == "info" for _i, f, _p in inline))

    def test_dedupe(self):
        manifest, review = self.load()
        inline, _ = post_review.inline_candidates(manifest, review, post_review.commentable(self.files))
        first = post_review.build_review_payload(HEAD, inline, set())
        self.assertEqual(len(first["comments"]), len(inline))
        keys = set()
        for c in first["comments"]:
            keys.update(common.FINDING_MARKER_RE.findall(c["body"]))
        self.assertIsNone(post_review.build_review_payload(HEAD, inline, keys))

    def test_comment(self):
        manifest, review = self.load()
        ctx = Ctx(self.site, REPO, 8, HEAD, "https://pantsforbirds.github.io/kicad-libs/", PAGES)
        body = build_comment(ctx, manifest, review, artifact_url="https://github.com/x/y/actions/runs/1/artifacts/2",
                             report_url="https://github.com/x/y/actions/runs/1/artifacts/3")
        self.assertTrue(body.startswith(common.MARKER))
        self.assertEqual(body.count(common.MARKER), 1)
        self.assertIn(f"https://raw.githubusercontent.com/{REPO}/{PAGES}/pr/8/items/", body)
        self.assertIn("https://pantsforbirds.github.io/kicad-libs/pr/8/#symbol__Custom_Audio__NS4168", body)
        self.assertIn("diff.png", body)
        self.assertIn("[⬇️ offline viewer (zip)](https://github.com/x/y/actions/runs/1/artifacts/2)", body)
        self.assertIn("[📄 HTML report (single file, no JS)](https://github.com/x/y/actions/runs/1/artifacts/3)", body)
        self.assertNotIn("<script", body)
        self.assertNotIn("@someone", body)
        self.assertEqual(body.count("<details>"), body.count("</details>"))

    def test_comment_klc_not_checked(self):
        review = json.loads((self.site / "review.json").read_text())
        rid = "symbol:Custom_Audio:NS4168"
        review["items"][rid]["klc"] = {"status": "error", "reason": "KLC checker crashed", "attempts": 1}
        (self.site / "review.json").write_text(json.dumps(review))
        manifest, review = self.load()
        ctx = Ctx(self.site, REPO, 8, HEAD, "https://pantsforbirds.github.io/kicad-libs/", PAGES)
        body = build_comment(ctx, manifest, review)
        row = next(l for l in body.splitlines() if l.startswith("|") and "NS4168" in l)
        self.assertIn("<br>⚠️ KLC not checked |", row)
        self.assertEqual(body.count("KLC not checked"), 2)    # table row + details summary
        out = self.tmp / "summary.md"
        job_summary.main(["--out", str(self.site), "--summary", str(out)])
        self.assertIn("**KLC could not check 1 item(s)**", out.read_text())

    def test_comment_without_review_and_missing_images(self):
        (self.site / "review.json").unlink()
        for p in self.site.rglob("*.png"):
            p.unlink()
        manifest, review = self.load()
        self.assertIsNone(review)
        ctx = Ctx(self.site, REPO, 8, HEAD, "https://pantsforbirds.github.io/kicad-libs/", None)
        body = build_comment(ctx, manifest, review)
        self.assertIn("not reviewed", body)
        self.assertNotIn("<img", body)

    def test_image_paths_must_stay_in_item_dir(self):
        m = json.loads((self.site / "manifest.json").read_text())
        m["items"][0]["renders"]["head"]["png"] = "../../../etc/passwd"
        m["items"][1]["renders"]["head"]["png"] = "items/" + m["items"][2]["slug"] + "/head.png"
        m["items"][2]["slug"] = "bad slug/.."
        (self.site / "manifest.json").write_text(json.dumps(m))
        manifest, review = self.load()
        ctx = Ctx(self.site, REPO, 8, HEAD, "https://o.github.io/r/", PAGES)
        body = build_comment(ctx, manifest, review)
        self.assertNotIn("passwd", body)
        self.assertNotIn("bad slug", body)
        self.assertEqual(body.count("<img"), 5)   # 8 in the mock, minus 3 rejected

    def test_size_limit(self):
        m = json.loads((self.site / "manifest.json").read_text())
        base = m["items"][0]
        m["items"] = [dict(base, id=f"footprint:L:n{i}", name=f"n{i}", slug=base["slug"]) for i in range(400)]
        (self.site / "manifest.json").write_text(json.dumps(m))
        manifest, review = self.load()
        ctx = Ctx(self.site, REPO, 8, HEAD, "https://o.github.io/r/", PAGES)
        body = build_comment(ctx, manifest, review)
        self.assertLess(len(body), 65536)
        self.assertIn("omitted", body)

    HOSTILE = ("<b>x</b> @octocat [a](https://e.example) ![b](https://e.example/i.png) https://e.example www.e.example me@e.example "
               "#12 GH-12 o/r/issues/12 `c` | <!-- component-review --> $z$")

    def hostile(self, big=1):
        """The mock review with that text in every field of the manifest and the review that a comment shows."""
        text = self.HOSTILE * big
        manifest, review = self.load()
        finding = {"severity": "error", "category": text, "message": text, "suggestion": text, "path": "lib_fp/A.pretty/B.kicad_mod", "line": 3}
        for i in manifest["items"]:
            i.update(name=text, library=text, kind=text, warnings=[text] * 5, datasheet={"url": text})
            review["items"][i["id"]] = {"verdict": "fail", "summary": text, "findings": [dict(finding, line=n) for n in range(30)],
                                        "checks": [{"name": text, "result": "fail"}] * 9}
        manifest["items"][0]["status"] = text
        manifest["reencoded_items"] = [dict(manifest["items"][1], reencode={"explanation": text})] * 60
        manifest["reencoded_files"] = [{"note": text}] * 60
        review.update(summary_markdown=text, generator=text, pr_findings=[finding] * 60)
        return manifest, review

    def test_hostile_text_in_every_field(self):
        manifest, review = self.hostile()
        ctx = Ctx(self.site, REPO, 8, HEAD, "https://o.github.io/r/", PAGES)
        item = manifest["items"][0]
        inline = post_review.inline_body(item, review["items"][item["id"]]["findings"][0])
        check = post_review.check_payload(HEAD, manifest, review, "https://o.github.io/r/", "neutral")["output"]["summary"]
        for text in (build_comment(ctx, manifest, review, note=self.HOSTILE), inline, check):
            self.assertIn("octocat", text)
            for bad in ("<b>x", "@octocat", "](https://e.", "![", "https://e.", "www.e", " #12", "`", "issues/12", "$z$", "me@e"):
                self.assertNotIn(bad, text)
            outside = re.sub(r"<code>.*?</code>", "", text)
            self.assertNotRegex(outside, r"&#(64|35);(?!&#8203;)|GH-12")
        body = build_comment(ctx, manifest, review)
        self.assertEqual(body.count(common.MARKER), 1)
        rows = [r for r in body.splitlines() if r.startswith("| ❌")]
        self.assertEqual(len(rows), len(manifest["items"]))
        self.assertTrue(all(r.count("|") == 7 for r in rows))      # the text's own | does not make a cell

    def test_longest_text_stays_under_githubs_limit(self):
        manifest, review = self.hostile(big=40)
        manifest["items"] = [dict(i, kind=f"{n} {self.HOSTILE}") for n in range(60) for i in manifest["items"]]
        ctx = Ctx(self.site, REPO, 8, HEAD, "https://o.github.io/r/", PAGES)
        body = build_comment(ctx, manifest, review, note=self.HOSTILE * 9)
        self.assertLess(len(body), 65536)
        self.assertTrue(body.startswith(common.MARKER))
        self.assertIn("kipr-sha:" + HEAD, body)
        self.assertIn("more in the viewer", body)
        self.assertEqual(body.count("<details>"), body.count("</details>"))

    def test_pr_findings_and_generator(self):
        r = json.loads((self.site / "review.json").read_text())
        r["generator"] = "deterministic checks + KLC"
        r["pr_findings"] = [
            {"severity": "warning", "category": "3d-model", "path": "lib_3d/Custom_Module/SH1421-C.step",
             "line": None, "message": "3D model file is unreferenced <b>@x</b>", "suggestion": "Drop it."},
            "junk", {"severity": "bogus", "message": None}]
        (self.site / "review.json").write_text(json.dumps(r))
        manifest, review = self.load()
        ctx = Ctx(self.site, REPO, 8, HEAD, "https://o.github.io/r/", PAGES)
        body = build_comment(ctx, manifest, review)
        self.assertIn("### PR-level findings", body)
        self.assertIn("<code>lib_3d/Custom_Module/SH1421-C.step</code>", body)
        self.assertIn(f"unreferenced &#60;b&#62;&#64;{common.ZWSP}x&#60;/b&#62;", body)
        self.assertNotIn("<b>@x", body)
        self.assertNotIn("**info** ·  — ", body)      # message-less finding skipped
        self.assertIn("(deterministic checks + KLC)", body)
        self.assertLess(body.index("PR-level"), body.index("### Details"))
        check = post_review.check_payload(HEAD, manifest, review, "u", "neutral")
        self.assertIn("5 warning(s)", check["output"]["title"])   # 4 item warnings + 1 PR-level

    def test_old_model_field_is_fallback(self):
        r = json.loads((self.site / "review.json").read_text())
        del r["generator"]
        r["model"] = "deterministic checks only"
        (self.site / "review.json").write_text(json.dumps(r))
        manifest, review = self.load()
        body = build_comment(Ctx(self.site, REPO, 8, HEAD, "https://o.github.io/r/", PAGES), manifest, review)
        self.assertIn("(deterministic checks only)", body)

    def test_odd_generator_types(self):
        r = json.loads((self.site / "review.json").read_text())
        r.update(generator={"x": 1}, model=None, pr_findings="nope")
        (self.site / "review.json").write_text(json.dumps(r))
        manifest, review = self.load()
        body = build_comment(Ctx(self.site, REPO, 8, HEAD, "https://o.github.io/r/", PAGES), manifest, review)
        self.assertNotIn("PR-level", body)
        self.assertIn("Generated by the component-review workflow. ", body)

    def test_check_conclusion(self):
        manifest, review = self.load()
        self.assertEqual(post_review.check_payload(HEAD, manifest, review, "u", "neutral")["conclusion"], "neutral")
        self.assertEqual(post_review.check_payload(HEAD, manifest, review, "u", "failure")["conclusion"], "failure")
        self.assertEqual(post_review.check_payload(HEAD, manifest, None, "u", "failure")["conclusion"], "neutral")

    def test_cli_dry_run(self):
        out = subprocess.run([sys.executable, "-m", "kipr.cli", "library", "ci", "post-review", "--site", str(self.site),
                              "--repo", REPO, "--pr", "8", "--head-sha", HEAD, "--pages-sha", PAGES,
                              "--files-json", str(self.tmp / "mock" / "pr_files.json"), "--dry-run"],
                             capture_output=True, text=True, env={**os.environ, "GITHUB_TOKEN": ""})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("review payload", out.stdout)


class FakeGH:
    def __init__(self, pr):
        self.pr = pr

    def get(self, path):
        return self.pr


class TestResolve(unittest.TestCase):
    def pr(self, **kw):
        d = {"state": "open", "head": {"sha": HEAD}, "base": {"sha": PAGES, "repo": {"full_name": REPO}}}
        d.update(kw)
        return d

    def test_ok(self):
        r = resolve_pr.resolve({"pr": 8, "head_sha": HEAD}, REPO, HEAD, FakeGH(self.pr()))
        self.assertFalse(r["skip"])
        self.assertEqual(r["pr"], 8)

    def test_spoofed_pr_number(self):
        other = self.pr(head={"sha": "f" * 40})
        self.assertTrue(resolve_pr.resolve({"pr": 3, "head_sha": HEAD}, REPO, HEAD, FakeGH(other))["skip"])
        self.assertTrue(resolve_pr.resolve({"pr": 8, "head_sha": "e" * 40}, REPO, HEAD, FakeGH(self.pr()))["skip"])
        self.assertTrue(resolve_pr.resolve({"pr": 8, "head_sha": HEAD}, REPO, HEAD, FakeGH(self.pr(state="closed")))["skip"])
        with self.assertRaises(ValueError):
            resolve_pr.resolve({"pr": "8 && x", "head_sha": HEAD}, REPO, HEAD, FakeGH(self.pr()))


class FakeAPI:
    """In-memory GitHub: PR review comments (REST) and review threads (GraphQL)."""
    def __init__(self, comments, resolve_error=False):
        self.token = "t"
        self.comments = comments
        self.resolved: set[int] = set()       # databaseId of the threads' first comments
        self.resolve_error = resolve_error
        self.calls: list[tuple] = []

    def paginate(self, path):
        self.calls.append(("GET", path))
        if path.endswith("/pulls/8/comments"):
            return [dict(c) for c in self.comments]
        if path.endswith("/issues/8/comments") or path.endswith("/pulls/8/files"):
            return []
        raise AssertionError(path)

    def request(self, method, path, body=None):
        self.calls.append((method, path))
        m = re.fullmatch(r"/repos/[^/]+/[^/]+/pulls/comments/(\d+)", path)
        if method == "PATCH" and m:
            c = next(c for c in self.comments if c["id"] == int(m.group(1)))
            c["body"] = body["body"]
            return c, ""
        return {}, ""

    def graphql(self, query, variables=None):
        self.calls.append(("GRAPHQL", query.split("(")[0].strip()))
        if query.strip().startswith("mutation"):
            if self.resolve_error:
                raise RuntimeError("GitHub GraphQL error: Resource not accessible by integration")
            self.resolved.add(int(variables["id"].split("_")[1]))
            return {}
        nodes = [{"id": f"T_{c['id']}", "isResolved": c["id"] in self.resolved,
                  "comments": {"nodes": [{"databaseId": c["id"]}]}}
                 for c in self.comments if not c.get("in_reply_to_id")]
        return {"repository": {"pullRequest": {"reviewThreads": {
            "nodes": nodes, "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}

    def writes(self):
        return [c for c in self.calls if c[0] in ("PATCH", "GRAPHQL") and c[1] != "query"]


class TestStaleInline(Tmp):
    BOT = {"login": "github-actions[bot]"}

    def setUp(self):
        super().setUp()
        self.manifest, self.review = common.load_site(self.site)
        live = next(f for i in self.manifest["items"]
                    for f in common.findings_of(common.item_review(self.review, i["id"])))
        self.live_key = finding_key(live)
        gone = {"path": "lib_sch/Old.kicad_sym", "line": 3, "severity": "warning", "category": "klc",
                "message": "Pin 4 (GP29/ADC3) is on 50 mil but not 100 mil grid"}
        self.gone_key = finding_key(gone)
        self.gone_body = post_review.inline_body({"name": "RP2040-Zero"}, gone)
        self.live_body = f"🟠 still here\n\n<!-- cr-finding:{self.live_key} -->"
        self.human_body = f"I disagree\n\n<!-- cr-finding:{self.gone_key} -->"   # copied marker, not ours
        self.other_bot = f"lint\n\n<!-- cr-finding:{self.gone_key} -->"
        self.gh = FakeAPI([
            {"id": 1, "user": self.BOT, "body": self.gone_body},
            {"id": 2, "user": self.BOT, "body": self.live_body},
            {"id": 3, "user": {"login": "designer"}, "body": self.human_body},
            {"id": 4, "user": {"login": "other[bot]"}, "body": self.other_bot},
        ])

    def run_publish(self, gh):
        posted = post_review.finding_comments(gh, REPO, 8)
        return post_review.retire_stale(gh, REPO, 8, posted, post_review.current_finding_keys(self.manifest, self.review), HEAD)

    def test_stale_resolved_and_edited_others_untouched(self):
        self.assertEqual(self.run_publish(self.gh), 1)
        body = self.gh.comments[0]["body"]
        self.assertTrue(body.startswith(post_review.STALE_MARKER))
        self.assertIn(f"No longer reported as of {HEAD[:7]}", body)
        self.assertIn("<details><summary>Original comment</summary>", body)
        self.assertIn(self.gone_body.rstrip(), body)                # original text kept
        self.assertEqual(self.gh.resolved, {1})
        self.assertEqual(self.gh.comments[1]["body"], self.live_body)
        self.assertEqual(self.gh.comments[2]["body"], self.human_body)
        self.assertEqual(self.gh.comments[3]["body"], self.other_bot)
        patched = [p for m, p in self.gh.calls if m == "PATCH"]
        self.assertEqual(patched, [f"/repos/{REPO}/pulls/comments/1"])

    def test_second_run_is_noop(self):
        self.run_publish(self.gh)
        self.gh.calls.clear()
        self.assertEqual(self.run_publish(self.gh), 0)
        self.assertEqual(self.gh.writes(), [])
        self.assertFalse(any(c[0] == "GRAPHQL" for c in self.gh.calls))   # no thread lookup either

    def test_resolve_fails_edit_only(self):
        gh = FakeAPI(self.gh.comments, resolve_error=True)
        self.assertEqual(self.run_publish(gh), 1)
        self.assertTrue(gh.comments[0]["body"].startswith(post_review.STALE_MARKER))
        self.assertEqual(gh.resolved, set())

    def test_thread_lookup_fails_edit_only(self):
        gh = FakeAPI(self.gh.comments)
        gh.graphql = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("GraphQL 403"))
        self.assertEqual(self.run_publish(gh), 1)
        self.assertTrue(gh.comments[0]["body"].startswith(post_review.STALE_MARKER))

    def test_dedupe_ignores_stale_but_keeps_live(self):
        self.run_publish(self.gh)
        keys = post_review.posted_finding_keys(post_review.finding_comments(self.gh, REPO, 8))
        self.assertEqual(keys, {self.live_key})       # a finding that comes back is posted again

    def test_main_retires_and_skips_without_review(self):
        argv = ["--site", str(self.site), "--repo", REPO, "--pr", "8", "--head-sha", HEAD, "--no-check"]
        orig = post_review.GitHub.from_env
        try:
            post_review.GitHub.from_env = classmethod(lambda cls, read_only=False: self.gh)
            (self.site / "review.json").rename(self.tmp / "review.json")      # no review: touch nothing
            self.assertEqual(post_review.main(argv), 0)
            self.assertEqual(self.gh.comments[0]["body"], self.gone_body)
            (self.tmp / "review.json").rename(self.site / "review.json")
            self.assertEqual(post_review.main(argv), 0)
            self.assertTrue(self.gh.comments[0]["body"].startswith(post_review.STALE_MARKER))
            self.assertEqual(self.gh.resolved, {1})
            self.assertEqual(self.gh.comments[1]["body"], self.live_body)
            self.gh.calls.clear()
            self.assertEqual(post_review.main(argv), 0)
            self.assertFalse([c for c in self.gh.calls if c[0] == "PATCH" and "/pulls/comments/" in c[1]])
        finally:
            post_review.GitHub.from_env = orig


class TestGraphQLURL(unittest.TestCase):
    def test_urls(self):
        for api, want in (("https://api.github.com", "https://api.github.com/graphql"),
                          ("https://ghe.example.com/api/v3", "https://ghe.example.com/api/graphql")):
            gh = common.GitHub("t", api)
            seen = []
            gh.request = lambda m, u, b=None: (seen.append(u), ({"data": {"ok": 1}}, ""))[1]
            self.assertEqual(gh.graphql("query{x}"), {"ok": 1})
            self.assertEqual(seen, [want])
        gh.request = lambda m, u, b=None: ({"errors": [{"message": "nope"}]}, "")
        with self.assertRaises(RuntimeError):
            gh.graphql("query{x}")


class TestDeploy(Tmp):
    def test_deploy_and_delete(self):
        remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        env_backup = os.environ.pop("GITHUB_TOKEN", None)
        try:
            kw = dict(remote=str(remote), branch="gh-pages", push=True)
            deploy_pages.deploy(REPO, 8, self.site, workdir=self.tmp / "w1", **kw)
            sha = deploy_pages.deploy(REPO, 9, self.site, workdir=self.tmp / "w2", **kw)
            ls = subprocess.run(["git", "--git-dir", str(remote), "ls-tree", "-r", "--name-only", sha],
                                capture_output=True, text=True, check=True).stdout.split()
            self.assertIn("pr/8/manifest.json", ls)
            self.assertIn("pr/9/manifest.json", ls)
            self.assertIn(".nojekyll", ls)
            # a stale clone (w1 is behind) must still land its change: simulates a push race
            sha = deploy_pages.deploy(REPO, 8, None, workdir=self.tmp / "w1", **kw)
            ls = subprocess.run(["git", "--git-dir", str(remote), "ls-tree", "-r", "--name-only", sha],
                                capture_output=True, text=True, check=True).stdout.split()
            self.assertFalse(any(p.startswith("pr/8/") for p in ls))
            self.assertIn("pr/9/manifest.json", ls)
            # deleting when there is no gh-pages branch at all is a no-op
            empty = self.tmp / "empty.git"
            subprocess.run(["git", "init", "-q", "--bare", str(empty)], check=True)
            self.assertIsNone(deploy_pages.deploy(REPO, 8, None, workdir=self.tmp / "w3",
                                                  remote=str(empty), branch="gh-pages", push=True))
        finally:
            if env_backup is not None:
                os.environ["GITHUB_TOKEN"] = env_backup


class TestJobSummary(Tmp):
    def test_annotations(self):
        review = json.loads((self.site / "review.json").read_text())
        rid = "footprint:Custom_Connector_Card:microSD_SHOU-HAN_TF-PUSH"
        review["items"][rid]["findings"].append({"severity": "error", "category": "a,b:c", "line": 5,
                                                 "path": "lib_fp/x.kicad_mod", "message": "50% bad\n::error::x"})
        (self.site / "review.json").write_text(json.dumps(review))
        manifest, review = common.load_site(self.site)
        lines = job_summary.annotations(manifest, review)
        self.assertTrue(lines[0].startswith("::error "))           # most severe first
        self.assertTrue(all(len(l.splitlines()) == 1 for l in lines))
        inj = next(l for l in lines if "50%25 bad" in l)
        self.assertIn("file=lib_fp/x.kicad_mod,line=5,title=a%2Cb%3Ac%3A Custom_Connector_Card%3AmicroSD_SHOU-HAN_TF-PUSH::", inj)
        self.assertTrue(inj.endswith("::50%25 bad ::error::x"))   # one line; the message part is inert
        self.assertFalse(any(l.startswith("::info") or l.startswith("::notice") for l in lines))
        self.assertTrue(any("file=lib_3d/Custom_Module/SH1421-C.step" in l for l in lines))  # PR-level

    def test_no_line_zero(self):
        """KLC-checker findings have no line: annotate/link the item's first line, never 0."""
        review = json.loads((self.site / "review.json").read_text())
        rid = "symbol:Custom_Audio:NS4168"             # line_range head [5, 180]
        review["items"][rid]["findings"] += [
            {"severity": "warning", "category": "klc", "message": "KLC S3.1 no line", "path": "lib_sch/Custom_Audio.kicad_sym"},
            {"severity": "warning", "category": "klc", "message": "KLC S3.2 line 0", "line": 0,
             "path": "lib_sch/Custom_Audio.kicad_sym"}]
        (self.site / "review.json").write_text(json.dumps(review))
        manifest, review = common.load_site(self.site)
        lines = job_summary.annotations(manifest, review)
        self.assertTrue(all(re.search(r"(^|,)line=[1-9][0-9]*(,|::)", l) for l in lines), lines)
        for msg in ("KLC S3.1 no line", "KLC S3.2 line 0"):
            self.assertIn("file=lib_sch/Custom_Audio.kicad_sym,line=5,", next(l for l in lines if msg in l))
        self.assertIn("line=1,", next(l for l in lines if "SH1421-C.step" in l))   # PR-level: line 1
        ctx = Ctx(self.site, REPO, 8, HEAD, "https://pantsforbirds.github.io/kicad-libs/", PAGES)
        body = build_comment(ctx, manifest, review)
        self.assertNotIn("#L0", body)
        self.assertNotIn("[L0]", body)
        self.assertIn("Custom_Audio.kicad_sym#L5)", body)
        self.assertEqual(common.finding_line_no({"line": True}, None), (1, False))
        self.assertEqual(common.finding_line_no({"line": 7}, None), (7, True))

    def test_summary(self):
        (self.site / "review.md").write_text("## Component review\n\n| a | b |\n")
        out = self.tmp / "summary.md"
        job_summary.main(["--out", str(self.site), "--summary", str(out),
                          "--link", "component-review.html (report)=https://github.com/o/r/actions/runs/1/artifacts/9",
                          "--link", "empty=", "--link", "bad=javascript:alert(1)"])
        text = out.read_text()
        self.assertIn("[component-review.html (report)](https://github.com/o/r/actions/runs/1/artifacts/9)", text)
        self.assertNotIn("javascript", text)
        self.assertNotIn("empty", text)
        self.assertIn("### Findings", text)
        self.assertIn("6** changed component(s)", text)


if __name__ == "__main__":
    unittest.main()
