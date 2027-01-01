"""The one change list: each change once, its places, its id (what a "reviewed" tick hangs on), the folded buckets."""
import json

import pytest

from boarddd.io.kicad import pcb
from kipr.project import changelist, diff_pcb, diff_sch, fingerprint, say, sch


def sym(ref, b, h, **kw):
    return {"kind": "symbol", "what": "value", "ref": ref, "bbox_mm": [1, 2, 3, 4], "say": say.make(ref, [["", b, h]], **{k: kw.pop(k) for k in ("note",) if k in kw}), "_fp": fingerprint.of("symbol", ref, b, h)} | kw


def fp(ref, rows, **kw):
    return {"kind": "footprint", "what": "value", "ref": ref, "layer": "B.Cu", "layers": ["B.Fab"], "bbox_mm": [5, 6, 1, 1], "say": say.make(ref, rows), "_fp": fingerprint.of("footprint", ref, rows)} | kw


def doc(sheets=(), pcb_changes=None, layers=()):
    return {"schematic": {"sheets": [{"id": i, "title": i, "status": "modified", "changes": c} for i, c in sheets]} if sheets else None,
            "pcb": None if pcb_changes is None else {"changes": pcb_changes, "layers": list(layers)}}


def items(d):
    return changelist.build(d)["items"]


def test_a_part_is_one_entry_with_all_its_places():
    (x,) = items(doc([("root", [sym("R7", "10k", "4k7", note="RES-4K7")]), ("root/amp", [sym("R7", "10k", "4k7")])], [fp("R7", [["", "10k", "4k7"], ["moved 1.20 mm", None, None]])]))
    assert x["ref"] == "R7" and x["sch"] == [["root", 0], ["root/amp", 0]] and x["pcb"] == [0] and "only" not in x
    assert x["say"] == {"title": "R7", "is": [["", "10k", "4k7"], ["moved 1.20 mm", None, None]], "note": "RES-4K7"}


def test_schematic_and_layout_that_disagree_are_both_said():
    (x,) = items(doc([("root", [sym("R7", "10k", "4k7")])], [fp("R7", [["", "10k", "1k"]])]))
    assert x["say"]["is"] == [["", "10k", "4k7"], ["in the layout", "10k", "1k"]]
    (x,) = items(doc([("root", [sym("R7", "10k", "4k7")])], []))
    assert x["only"] == "schematic"
    (x,) = items(doc([("root", [])], [fp("R7", [["moved 1.20 mm", None, None]])]))[-1:]
    assert "only" not in x  # where a part sits is the layout's alone


def test_parts_without_a_number_are_not_one_part():
    assert len(items(doc([("root", [sym("R?", "1k", "2k"), sym("R?", "3k", "4k")])]))) == 2


def test_an_id_stays_with_its_change_and_goes_with_any_other():
    """What a "reviewed" tick hangs on."""
    a, b = sym("R7", "10k", "4k7"), fp("R7", [["", "10k", "4k7"]])
    (one,) = items(doc([("root", [dict(a)])], [dict(b)]))
    more = items(doc([("root", [sym("C1", "1u", "2u"), dict(a)])], [fp("C1", [["", "1u", "2u"]]), dict(b)]))
    assert one["id"] in {x["id"] for x in more} and len({x["id"] for x in more}) == 2  # another change beside it
    for d in (doc([("root", [sym("R7", "10k", "4k3")])], [dict(b)]), doc([("root", [dict(a)])], [fp("R7", [["", "10k", "4k7"], ["moved 0.10 mm", None, None]])]), doc([("root", [dict(a)])], [])):
        assert one["id"] not in {x["id"] for x in items(d)}


SHEET = """(kicad_sch (version 20250114) (generator "eeschema") (uuid "00000000-0000-0000-0000-000000000001") (paper "A4")
 (lib_symbols (symbol "Device:R" (property "Reference" "R" (at 0 0 0)) (symbol "R_1_1" (pin passive line (at 0 3.81 270) (length 1.27) (name "") (number "1")) (pin passive line (at 0 -3.81 90) (length 1.27) (name "") (number "2")))))
 (text "%(text)s" (exclude_from_sim no) (at 50 50 0) (uuid "00000000-0000-0000-0000-000000000002"))
 (symbol (lib_id "Device:R") (at 100 100 0) (unit 1) (in_bom yes) (on_board yes) (dnp no) (uuid "%(uuid)s")
  (property "Reference" "R7" (at 102 99 0)) (property "Value" "%(value)s" (at 102 101 0)) (property "Footprint" "" (at 100 100 0)) (property "MPN" "%(mpn)s" (at 100 100 0) (hide yes))
  (instances (project "x" (path "/00000000-0000-0000-0000-000000000001" (reference "R7") (unit 1))))))
"""


def sheets_of(**kw):
    text = (SHEET % ({"text": "Note", "uuid": "00000000-0000-0000-0000-000000000003", "value": "10k", "mpn": "A"} | kw))
    return sch.load_hierarchy(lambda _path: text, "x.kicad_sch", "x")


@pytest.mark.parametrize("later,same", [({}, True), ({"uuid": "00000000-0000-0000-0000-000000000009"}, True), ({"text": "Note, longer"}, True),
                                        ({"value": "4k3"}, False), ({"mpn": "C"}, False)])
def test_the_id_of_a_real_part_after_a_later_push(later, same):
    base = sheets_of()
    first = {"value": "4k7", "mpn": "B"}

    def ids(**kw):
        d = {"schematic": {"sheets": diff_sch.diff_schematics(base, sheets_of(**kw))}, "pcb": None}
        out = {x["id"] for x in items(d) if x.get("ref") == "R7"}
        changelist.strip(d)
        assert "_fp" not in json.dumps(d)
        return out

    assert (ids(**first) == ids(**(first | later))) is same


def test_a_long_text_edited_beyond_what_is_shown_has_another_id():
    base = sheets_of(text="\\n".join(f"line {i}" for i in range(200)))

    def text_id(last):
        lines = [f"line {i} changed" for i in range(199)] + [last]
        d = {"schematic": {"sheets": diff_sch.diff_schematics(base, sheets_of(text="\\n".join(lines)))}, "pcb": None}
        (x,) = [x for x in items(d) if x["kind"] == "text"]
        return x["id"], x["say"]

    (a, said), (b, said2) = text_id("the end"), text_id("another end")
    assert said == said2 and a != b


def test_quiet_changes_are_folded_and_loud_ones_are_not():
    zone = {"kind": "zone", "what": "fill", "whats": ["fill"], "layers": ["B.Cu"], "say": say.words("GND zone", "refilled")}
    tracks = [{"kind": "track", "what": "rerouted", "group": "routing", "net": f"N{i}", "say": say.words(f"N{i}", "track rerouted")} for i in range(5)]
    vias = [{"kind": "via", "what": "added", "group": "routing", "net": f"N{i}", "say": say.words(f"N{i}", "via added")} for i in range(2)]
    d = doc([("root", [sym("R7", "1k", "1k", move_only=True), sym("#PWR01", "GND", "GNDA", power=True), {"kind": "other", "what": "modified", "minor": True, "say": say.words("Sheet", "title block")}])],
            [zone | {"refill": {"quiet": True}}, zone | {"refill": {"quiet": False}}, *tracks, *vias, fp("C1", [], minor=True, detail="3D model format .wrl -> .step")])
    got = changelist.build(d)
    assert [g["label"] for g in got["groups"].values()] == ["5 tracks rerouted", "1 power symbol", "1 zone refilled, no visible change", "1 item moved, same connections",
                                                            "1 part: 3D model format .wrl -> .step", "1 item: title block, hidden fields or library names"]
    assert [g["quiet"] for g in got["groups"].values()] == [False, False, True, True, True, True]
    assert sorted(x["kind"] for x in got["items"] if "group" not in x) == ["via", "via", "zone"]  # the loud refill, and two vias: too few to fold


def test_hundreds_of_the_same_are_one_line():
    d = doc([("root", [{"kind": "symbol", "what": "added", "ref": f"R{i}", "say": say.make(f"R{i}", [["added", None, "1k"]])} for i in range(400)] + [sym("U1", "A", "B")])])
    got = changelist.build(d)
    assert got["groups"] == {"part added": {"label": "400 parts added", "quiet": False}} and [x["ref"] for x in got["items"] if "group" not in x] == ["U1"]


def test_a_text_on_two_instances_of_a_sheet_is_one_entry():
    t = {"kind": "text", "what": "edited", "say": say.text_edit("rev A", "rev B"), "_fp": "x"}
    w = {"kind": "wire", "what": "added", "say": say.words("Wiring", "1 wire added"), "_fp": "w"}
    got = items(doc([("root/a", [dict(t), dict(w)]), ("root/b", [dict(t), dict(w)])]))
    assert [(x["kind"], x["sch"]) for x in got] == [("wire", [["root/a", 1], ["root/b", 1]]), ("text", [["root/a", 0], ["root/b", 0]])]


def test_labels_that_moved_are_as_many_entries():
    """What they are is in the note alone."""
    moved = [{"kind": "label", "what": "moved", "move_only": True, "say": say.make("Label", [["moved", None, None]], note=n)} for n in ("SDA", "SCL", "SDA")]
    got = changelist.build(doc([("root", moved)]))
    assert [(x["say"]["note"], x["sch"]) for x in got["items"]] == [("SDA", [["root", 0], ["root", 2]]), ("SCL", [["root", 1]])]
    assert got["groups"]["moved"]["label"] == "2 items moved, same connections"


def test_a_drawing_that_differs_in_more_than_the_changes_say_is_listed():
    """_left: what unsaid.py found no change for."""
    d = doc([("root", [])], [], [{"id": "F.SilkS", "status": "modified", "_left": {"fp": "1"}}, {"id": "F.Cu", "status": "modified"}])
    assert [(x["say"]["title"], x.get("sch"), x.get("layer")) for x in items(d)] == [("Layer F.SilkS", None, "F.SilkS"), ("Sheet root", [["root", None]], None)]


@pytest.mark.parametrize("junk", [{}, {"schematic": "x", "pcb": 4}, {"schematic": {"sheets": [3, {"changes": "x"}]}, "pcb": {"changes": [None, {"kind": 4, "ref": ["x"], "say": "no", "layers": "x"}], "layers": [7]}}])
def test_what_is_not_a_review_makes_no_list_but_no_crash(junk):
    json.dumps(changelist.build(junk))


def test_fingerprints_see_every_item_and_no_uuid():
    b = pcb.load('(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal)) (segment (start 0 0) (end 1 0) (width 0.2) (layer "F.Cu") (net "A") (uuid "a")))')
    def head(x, u):
        return pcb.load(f'(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal)) (segment (start 0 0) (end {x} 0) (width 0.2) (layer "F.Cu") (net "A") (uuid "{u}")))')
    f = lambda h: [c["_fp"] for c in diff_pcb.diff_boards(b, h)[0]]  # noqa: E731
    assert f(head(2, "b")) == f(head(2, "c")) != f(head(2.5, "b"))
