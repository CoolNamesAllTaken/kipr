"""The words for a change (kipr.project.say), from the files to the list where each change is said once."""
import json

from kipr.project import diff_pcb, report, say

from .test_pcb_diff import board, fp
from .test_sch_diff import diff as sch_diff
from .test_sch_diff import sym


def one(changes, kind="symbol"):
    (c,) = [c for c in changes if c["kind"] == kind]
    return c


def text(t, x=20, uuid="t1"):
    return f'(text {json.dumps(t)} (at {x} 20 0) (uuid "{uuid}"))\n'


def edits(b, h):
    return one(sch_diff([text(b)], [text(h)])[0]["changes"], "text")


def test_a_part_in_one_line():
    c = one(sch_diff([sym(value="10K").replace("(dnp no)", "(dnp yes)")], [sym(value="4.7K")])[0]["changes"])
    s = c["say"]
    assert s["title"] == "R1" and s["is"][0] == ["", "10K DNP", "4.7K"]
    assert s["is"][1] == ["part number", "RC0603FR-10K", "RC0603FR-4.7K"] and s["note"] == "RC0603FR-4.7K"
    assert s["fields"] == [["MPN", "RC0603FR-10K", "RC0603FR-4.7K"]]


def test_only_dnp_changed():
    dnp = sym().replace("(dnp no)", "(dnp yes)")
    assert one(sch_diff([dnp], [sym()])[0]["changes"])["say"]["is"] == [["", "DNP", "10k"]]
    assert one(sch_diff([sym()], [dnp])[0]["changes"])["say"]["is"] == [["", "10k", "DNP"]]
    assert say.value_pair("~", True, "1k", False) == ("DNP", "1k") and say.value_pair("", False, "", True) == ("no value", "DNP")


def test_a_new_value_on_the_old_part_number():
    s = one(sch_diff([sym()], [sym().replace('"Value" "10k"', '"Value" "22k"')])[0]["changes"])["say"]
    assert s["is"] == [["", "10k", "22k"]] and s["note"] == "RC0603FR-10k (same part number)"


def test_added_removed_moved_footprint():
    assert one(sch_diff([], [sym()])[0]["changes"])["say"] == {"title": "R1", "is": [["added", None, "10k"]], "note": "RC0603FR-10k"}
    assert one(sch_diff([sym()], [])[0]["changes"])["say"]["is"] == [["removed", "10k", None]]
    assert one(sch_diff([sym(fp="R:R_0402")], [sym(x=110)])[0]["changes"])["say"]["is"] == [["footprint", "R_0402", "R_0603"], ["moved", None, None]]


def test_an_edit_deep_in_a_long_text_is_in_every_text_of_the_change():
    old = "Revision history\n" + "\n".join(f"Rev {i}: something was changed on this day" for i in range(40))
    c = edits(old, old + "\nRev B: R7 populated\nRev C: C9 added")
    assert len(old) > 1000 and c["base"] != c["head"] and "Rev B" in c["head"] and "Rev B" in c["detail"]
    assert c["say"] == {"title": "Text: Revision history", "lines": [["+", "Rev B: R7 populated"], ["+", "Rev C: C9 added"]]}
    page = "".join("".join(r) for r in report.change_rows([c]))
    assert "+ <ins>Rev B: R7 populated</ins>" in page and "something was changed" not in page


def test_one_long_line_is_cut_around_the_edit():
    a = "word " * 100
    (minus, plus) = edits(a + "old end", a + "new end")["say"]["lines"]
    assert minus[1] != plus[1] and "old end" in minus[1] and "new end" in plus[1] and max(len(minus[1]), len(plus[1])) <= say.MAX_TEXT


def test_short_text_blank_lines_and_very_long_texts():
    assert edits("REV A", "REV B")["say"] == {"title": "Text", "is": [["", "REV A", "REV B"]]}
    assert edits("a\nb", "a\n\nb")["say"]["is"] == [["only spaces changed", None, None]]
    s = edits("t", "t\n" + "\n".join(f"n{i}" for i in range(100)))["say"]
    assert len(s["lines"]) == say.MAX_LINES and s["more_lines"] == 100 - say.MAX_LINES
    lines, more, spaces = say.text_lines("a\n" * 3000, "b\n" * 3000)
    assert not lines and more and not spaces  # not compared line by line, but not called the same either


def test_clip_pair_never_makes_two_texts_the_same():
    for n in (0, 5, 150, 400):
        for tail in (0, 300):
            a, b = "x" * n + "A" + "y" * tail, "x" * n + "B" + "y" * tail
            p = say.clip_pair(a, b)
            assert p[0] != p[1] and max(map(len, p)) <= say.MAX_TEXT, (n, tail)
    assert say.clip_pair("x" * 500, "x" * 501)[0] != say.clip_pair("x" * 500, "x" * 501)[1]


def test_layout_words():
    changes, _ = diff_pcb.diff_boards(board(fp()), board(fp(x=13, y=14, value="22k")))
    assert one(changes, "footprint")["say"]["is"] == [["", "10k", "22k"], ["moved 5.00 mm", None, None]]
    track = '(segment (start 0 0) (end {} 0) (width 0.2) (layer "F.Cu") (net 1) (uuid "{}"))'
    changes, _ = diff_pcb.diff_boards(board(track.format(10, "a")), board(track.format(8, "b")))
    assert one(changes, "track")["say"] == {"title": "GND", "is": [["track rerouted, −2.00 mm", None, None]]}


def once(sch=(), pcb=()):
    return say.once({"schematic": {"sheets": [{"id": "root", "title": "main", "changes": list(sch)}]}, "pcb": {"changes": list(pcb)}})


def part(kind, ref, *is_, **kw):
    return {"kind": kind, "ref": ref, "say": {"title": ref, "is": [list(x) for x in is_]}, **kw}


def test_once_joins_only_the_same_news():
    v, fp_, model = ("", "1k", "2k"), ("footprint", "A", "B"), ("3D model changed", None, None)

    def parts(sch, pcb):
        o = once([part("symbol", "R7", *sch)] if sch else [], [part("footprint", "R7", *pcb)] if pcb else [])
        return [([tuple(x) for x in r["is"]], r["in"]) for r in o["parts"]]
    both = ["schematic", "layout"]
    assert parts([v], [v]) == [([v], both)]
    assert parts([v, fp_], [v, fp_, model]) == [([v, fp_, model], both)]  # what only a layout has beside the same news
    # a value in the schematic only, a footprint in the layout only: two rows, each says whose it is
    assert parts([v], [fp_]) == [([v], ["schematic"]), ([fp_], ["layout"])]
    assert parts([v], [v, fp_]) == [([v], ["schematic"]), ([v, fp_], ["layout"])]
    assert parts([v], [("", "1k", "3k")]) == [([v], ["schematic"]), ([("", "1k", "3k")], ["layout"])]
    assert parts([v], [model]) == [([v], ["schematic"]), ([model], ["layout"])]
    assert parts([("symbol drawing changed", None, None)], [("pads changed", None, None)])[0][1] == ["schematic"]


def test_once_order_and_the_rest():
    v = ("", "1k", "2k")
    o = once([part("symbol", "R10", v), part("symbol", "R2", v, ("moved", None, None)), part("symbol", "R3", v, move_only=True)],
             [part("footprint", "R2", v, ("rotated 90°", None, None)), part("footprint", "U1", ("moved 1.00 mm", None, None)),
              {"kind": "zone", "what": "fill"}, {"kind": "zone", "what": "fill"}, {"kind": "outline", "what": "modified"}])
    assert [(p["title"], p["in"]) for p in o["parts"]] == [("R2", ["schematic", "layout"]), ("R10", ["schematic"])]
    assert o["moved"] == ["U1"] and o["other"] == [["zone", "refilled", 2], ["outline", "modified", 1]]


def test_a_unit_or_another_sheet_is_not_a_part_added_or_removed():
    from kipr.project import diff_sch, sch

    def schem(root, sub):
        lib = '(lib_symbols (symbol "Device:R"))'
        sheet = '(sheet (at 0 0) (size 9 9) (uuid "s") (property "Sheetname" "amp") (property "Sheetfile" "amp.kicad_sch"))'
        files = {"r.kicad_sch": f'(kicad_sch (version 20250114) (uuid "root-uuid") {lib}{root}{sheet})', "amp.kicad_sch": f"(kicad_sch (version 20250114) {lib}{sub})"}
        return sch.load_hierarchy(files.get, "r.kicad_sch", "main")

    def unit(n, uuid, **kw):
        return sym(ref="U1", value="LM358", uuid=uuid, **kw).replace("(unit 1)", f"(unit {n})")
    a, b = unit(1, "a"), unit(2, "b", x=150)
    says = lambda x, y: [c["say"]["is"] for s in diff_sch.diff_schematics(x, y) for c in s["changes"] if c["kind"] == "symbol"]  # noqa: E731
    assert says(schem(a + b, ""), schem(a, "")) == [[["unit B removed", None, None]]]
    assert says(schem(a, ""), schem(a + b, "")) == [[["unit B added", None, None]]]
    sub = unit(1, "z", path="/root-uuid/s")
    assert says(schem(a, ""), schem("", sub)) == [[["moved to sheet amp", None, None]], [["moved from sheet main", None, None]]]
    assert says(schem(a, ""), schem("", "")) == [[["removed", "LM358", None]]]


def test_every_edit_of_a_long_line_is_shown():
    words = "a supply that this long note describes at some length and more than once "
    old, new = f"Input 5 V. {words * 4}Output 3 A max.", f"Input 9 V. {words * 4}Output 30 A max."
    s = edits(old, new)["say"]
    assert len(s["lines"]) == 4 and [x[0] for x in s["lines"]] == ["-", "+", "-", "+"]
    text_ = " ".join(x[1] for x in s["lines"])
    assert "5 V" in text_ and "9 V" in text_ and "3 A" in text_ and "30 A" in text_ and max(len(x[1]) for x in s["lines"]) <= say.MAX_TEXT


def test_an_order_code_that_changed_alone():
    old, new = sym(), sym()
    old, new = [x.replace('(property "MPN"', f'(property "LCSC" "{c}" (at 0 0 0)) (property "MPN"') for x, c in ((old, "C1"), (new, "C2"))]
    assert one(sch_diff([old], [new])[0]["changes"])["say"]["is"] == [["supplier number", "C1", "C2"]]


def test_once_says_a_text_of_two_sheets_one_time():
    t = {"kind": "text", "say": {"title": "Text", "is": [["", "A", "B"]]}}
    o = say.once({"schematic": {"sheets": [{"title": "left", "changes": [t]}, {"title": "right", "changes": [t]}]}})
    assert o["texts"] == [{"kind": "text", "title": "Text", "is": [["", "A", "B"]], "in": ["left", "right"]}]
    assert say.once({}) == {"parts": [], "moved": [], "texts": [], "other": []}


def test_wiring_in_words():
    from types import SimpleNamespace as E
    from kipr.project.diff_sch import _counts
    grp = [("added", E(sub="wire"))] * 3 + [("removed", E(sub="junction"))] + [("added", E(sub="bus_entry"))] * 2
    assert _counts(grp) == "+2 bus entries, +3 wires, −1 junction"
