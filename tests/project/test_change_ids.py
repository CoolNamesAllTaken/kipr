"""The change list's promises, on made-up projects: two runs on the same commits give the same ids; an id goes as soon as
anything one can see of its change is another, and only then; no two entries share one; nothing that differs is missing."""
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from kipr.project import areas, board, changelist, diff_pcb, diff_sch, export, refill, review as rv, sch, unsaid

U = "00000000-0000-0000-0000-{:012d}"
LONG = " ".join(f"word{i}" for i in range(400))
NOTE = "Fabrication notes\\nall copper 35 um\\nfinish "
TABLE = f"""\t(table
\t\t(column_count 2)
\t\t(uuid "{U.format(410)}")
\t\t(layer "F.SilkS")
\t\t(cells
\t\t\t(table_cell "Thickness"
\t\t\t\t(start 100 40)
\t\t\t\t(end 115 46)
\t\t\t\t(layer "F.SilkS")
\t\t\t)
\t\t\t(table_cell "{{}}"
\t\t\t\t(start 115 40)
\t\t\t\t(end 130 46)
\t\t\t\t(layer "F.SilkS")
\t\t\t)
\t\t)
\t)
"""
PARTS = [f"R{i}" for i in range(1, 7)]
# what can change, each in three versions: 0 the base, 1 the head, 2 after a later push
BOARD = ([f"{r}.{k}" for r in PARTS for k in ("x", "value", "text", "pad", "nobom")] + [f"track{i}" for i in range(4)] + [f"via{i}" for i in range(3)]
         + ["text", "line", "zone", "mask", "paste", "stack", "stackwords", "layername", "rev", "comment", "btable", "bcode", "frame", "note", "var", "later"])
SHEETS = ([f"{r}.{k}" for r in PARTS for k in ("svalue", "mpn", "dnp")]
          + ["stext", "stitle", "wire", "label", "picture", "childtext", "childtitle", "childlabel", "boxname", "table"])
ONE = [k for k in BOARD + SHEETS if k != "boxname"]  # a sheet with another name is another sheet: one gone, one new


def board_text(v) -> str:
    """The board with version v[key] of everything."""
    n = lambda key, *of: of[v.get(key, 0)]  # noqa: E731
    out = [f"""(kicad_pcb
	(version 20241229)
	(generator "pcbnew")
	(general
		(thickness 1.6)
	)
	(title_block
		(title "T")
		(rev "{n('rev', 'A', 'B', 'C')}")
		(comment 1 "{LONG} {n('comment', 'a', 'b', 'c')}")
	)
	(layers
		(0 "F.Cu" signal{n('layername', '', ' "top"', ' "upper"')})
		(2 "B.Cu" signal)
		(25 "Edge.Cuts" user)
	)
	(setup
		(stackup
			(layer "dielectric 1"
				(type "core")
				(thickness {n('stack', 1.51, 1.2, 1.3)})
				(material "{LONG} {n('stackwords', 'a', 'b', 'c')}")
			)
		)
		(pad_to_mask_clearance {n('mask', 0, 0.05, 0.1)})
		(pad_to_paste_clearance {n('paste', 0, -0.05, -0.1)})
	)
"""]
    for i, r in enumerate(PARTS):
        out.append(f"""	(footprint "L:R"
		(layer "F.Cu")
		(uuid "{U.format(100 + i)}")
		(at {n(r + '.x', 10, 12, 12.5)} {10 * i})
		(property "Reference" "{r}"
			(at 0 -2 0)
			(layer "F.SilkS")
		)
		(property "Value" "{n(r + '.value', '10k', '4k7', '4k3')}"
			(at 0 2 0)
			(layer "F.Fab")
		)
		(attr smd{n(r + '.nobom', '', ' exclude_from_bom', ' exclude_from_bom exclude_from_pos_files')})
		(fp_text user "{n(r + '.text', 'a', 'b', 'c')}"
			(at 0 3 0)
			(layer "F.SilkS")
		)
		(pad "1" smd rect
			(at 0 0)
			(size {n(r + '.pad', 1, 1.1, 1.2)} 1)
			(layers "F.Cu")
			(net "P{i}")
		)
	)
""")
    for i in range(4):
        out.append(f'\t(segment\n\t\t(start 50 {5 * i})\n\t\t(end {n(f"track{i}", 60, 65, 66)} {5 * i})\n\t\t(width 0.2)\n\t\t(layer "F.Cu")\n\t\t(net "T{i}")\n\t\t(uuid "{U.format(200 + i)}")\n\t)\n')
    for i in range(3):
        out.append(f'\t(via\n\t\t(at 80 {5 * i})\n\t\t(size {n(f"via{i}", 0.6, 0.7, 0.8)})\n\t\t(drill 0.3)\n\t\t(layers "F.Cu" "B.Cu")\n\t\t(net "V{i}")\n\t\t(uuid "{U.format(300 + i)}")\n\t)\n')
    out.append(f'\t(gr_text "{LONG} {n("text", "a", "b", "c")}"\n\t\t(at 100 0 0)\n\t\t(layer "F.SilkS")\n\t\t(uuid "{U.format(400)}")\n\t)\n')
    out.append(f'\t(gr_line\n\t\t(start 100 20)\n\t\t(end {n("line", 110, 111, 112)} 20)\n\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type solid)\n\t\t)\n\t\t(layer "F.SilkS")\n\t\t(uuid "{U.format(401)}")\n\t)\n')
    out.append(TABLE.format(n("btable", "1.6 mm", "0.8 mm", "0.6 mm")))  # a frame around it, a long text under it
    out.append(f'\t(barcode "{n("bcode", "A1", "A2", "A3")}"\n\t\t(at 150 60 0)\n\t\t(layer "F.SilkS")\n\t\t(size 5 5)\n\t\t(type qr)\n\t\t(uuid "{U.format(412)}")\n\t)\n')
    out.append(f'\t(gr_rect\n\t\t(start 99 39)\n\t\t(end {n("frame", 131, 132, 133)} 61)\n\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type solid)\n\t\t)\n\t\t(layer "F.SilkS")\n\t\t(uuid "{U.format(413)}")\n\t)\n')
    out.append(f'\t(gr_text "{NOTE}{n("note", "HASL", "ENIG", "OSP")}"\n\t\t(at 100 62 0)\n\t\t(layer "F.SilkS")\n\t\t(uuid "{U.format(414)}")\n\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1 1)\n\t\t\t)\n\t\t\t(justify left top)\n\t\t)\n\t)\n')
    out.append(f'\t(gr_text "${{CODE}}"\n\t\t(at 140 80 0)\n\t\t(layer "F.SilkS")\n\t\t(uuid "{U.format(415)}")\n\t)\n')
    out.append(f'\t(hologram\n\t\t(at 150 90)\n\t\t(layer "F.SilkS")\n\t\t(shine {n("later", 1, 2, 3)})\n\t\t(uuid "{U.format(416)}")\n\t)\n')  # of a KiCad to come
    x = n("zone", 20, 21, 22)
    pts = lambda x: f"(xy 0 100) (xy {x} 100) (xy {x} 120) (xy 0 120)"  # noqa: E731
    out.append(f'\t(zone\n\t\t(net "GND")\n\t\t(layer "B.Cu")\n\t\t(uuid "{U.format(500)}")\n\t\t(polygon\n\t\t\t(pts {pts(30)})\n\t\t)\n\t\t(filled_polygon\n\t\t\t(layer "B.Cu")\n\t\t\t(pts {pts(x)})\n\t\t)\n\t)\n')
    return "".join(out) + ")\n"


def sheet_texts(v) -> dict[str, str]:
    """{file: text} of a root sheet with two boxes of one child sheet."""
    n = lambda key, *of: of[v.get(key, 0)]  # noqa: E731
    root = U.format(1)
    parts = "".join(f"""
 (symbol (lib_id "D:R") (at {20 * i} 50 0) (unit 1) (in_bom yes) (on_board yes) (dnp {n(r + '.dnp', 'no', 'yes', 'yes')}) (uuid "{U.format(600 + i)}")
  (property "Reference" "{r}" (at {20 * i} 48 0)) (property "Value" "{n(r + '.svalue', '10k', '4k7', '4k3')}" (at {20 * i} 52 0)) (property "MPN" "{n(r + '.mpn', 'a', 'b', 'c')}" (at 0 0 0) (hide yes))
  (pin "1" (uuid "{U.format(650 + i)}")) (instances (project "x" (path "/{root}" (reference "{r}") (unit 1)))))""" for i, r in enumerate(PARTS))
    boxes = "".join(f"""
 (sheet (at {100 + 40 * i} 100) (size 20 20) (uuid "{U.format(700 + i)}") (property "Sheetname" "{name}" (at 0 0 0)) (property "Sheetfile" "child.kicad_sch" (at 0 0 0))
  (instances (project "x" (path "/{root}" (page "{i + 2}")))))""" for i, name in enumerate([n("boxname", "one", "uno", "eins"), "two"]))
    head = '(kicad_sch (version 20250114) (generator "eeschema") (uuid "{}") (paper "A4") (title_block (title "S") (rev "{}"))'
    return {"x.kicad_sch": head.format(root, n("stitle", "A", "B", "C")) + f"""
 (lib_symbols (symbol "D:R" (property "Reference" "R" (at 0 0 0)) (symbol "R_1_1" (pin passive line (at 0 3.81 270) (length 1.27) (name "") (number "1")))))
 (text "{LONG} {n('stext', 'a', 'b', 'c')}" (at 200 50 0) (uuid "{U.format(800)}"))
 (wire (pts (xy 200 60) (xy {n('wire', 210, 211, 212)} 60)) (uuid "{U.format(801)}"))
 (label "{n('label', 'NET', 'NETZ', 'NETZE')}" (at 200 70 0) (uuid "{U.format(802)}"))
 (image (at 200 80) (uuid "{U.format(803)}") (data "{n('picture', 'aaaa', 'bbbb', 'cccc')}"))
 (table (column_count 1) (cells (table_cell "{n('table', 'a', 'b', 'c')}" (at 220 80 0) (size 10 10) (uuid "{U.format(804)}"))))
{parts}{boxes} (sheet_instances (path "/" (page "1"))))
""", "child.kicad_sch": head.format(U.format(2), n("childtitle", "1", "2", "3")) + f"""
 (lib_symbols) (text "{n('childtext', 'x', 'y', 'z')}" (at 20 20 0) (uuid "{U.format(810)}"))
 (label "{n('childlabel', 'SIG', 'SIGN', 'SIGNAL')}" (at 20 30 0) (uuid "{U.format(811)}")))
"""}


def boards(*versions) -> list:
    """The boards, with the project's text variable."""
    out = []
    for v in versions:
        out.append(board.load(board_text(v)))
        board.resolve(out[-1], {"CODE": ("red", "green", "blue")[v.get("var", 0)]})
    return out


def review(b: dict, h: dict) -> dict:
    """The change list between two versions of everything."""
    texts = board_text(b), board_text(h)
    changes = diff_pcb.diff_boards(*boards(b, h))[0]
    errors = []
    refill.annotate(changes, *texts, errors.append)
    assert not errors
    sheets = diff_sch.diff_schematics(*(sch.load_hierarchy(sheet_texts(v).get, "x.kicad_sch", "x") for v in (b, h)))
    return changelist.build({"schematic": {"sheets": sheets}, "pcb": {"changes": changes, "layers": []}})


def ids(got: dict) -> set[str]:
    assert len({x["id"] for x in got["items"]}) == len(got["items"])
    return {x["id"] for x in got["items"]}


def entry(key: str) -> str:
    """Changes of one part are one entry, and those of one table; the rest stands alone."""
    return {"mask": "setup", "paste": "setup", "rev": "title block", "comment": "title block", "stackwords": "stack"}.get(key, key.split(".")[0])


def some(seed: int) -> tuple[random.Random, dict]:
    r = random.Random(seed)
    return r, {k: 1 for k in r.sample(ONE, r.randint(3, 25))}


@pytest.mark.parametrize("key", BOARD + SHEETS)
def test_every_change_is_listed_and_its_id_goes_when_it_is_altered(key):
    first, later = review({}, {key: 1}), review({}, {key: 2})
    assert len(ids(first)) == len(ids(later)) == (3 if key == "boxname" else 1), first["items"]
    if not key.endswith(".dnp"):  # which has two states
        assert len(ids(first) & ids(later)) == (key == "boxname")  # the sheet "one" is gone in both


@pytest.mark.parametrize("seed", range(40))
def test_an_altered_change_loses_its_tick_and_no_other_does(seed):
    r, head = some(seed)
    first = review({}, head)
    assert len(ids(first)) == len({entry(k) for k in head}), [x["say"] for x in first["items"]]  # each once, none missing
    assert ids(review({}, head)) == ids(first)
    altered = r.choice([k for k in head if not k.endswith(".dnp")])
    later = ids(review({}, head | {altered: 2}))
    assert len(later) == len(ids(first)) and len(ids(first) - later) == 1
    new = r.choice([k for k in ONE if entry(k) not in {entry(h) for h in head}])  # one more change beside them
    assert len(ids(review({}, head | {new: 1})) - ids(first)) == 1 and ids(first) <= ids(review({}, head | {new: 1}))


def test_two_processes_give_the_same_ids():
    """Python's hash() is another one in each."""
    code = "import json, sys; from tests.project.test_change_ids import *; print(json.dumps([sorted(ids(review({}, some(s)[1]))) for s in range(8)]))"
    root = Path(__file__).resolve().parents[2]
    runs = [subprocess.run([sys.executable, "-c", code], cwd=root, env=os.environ | {"PYTHONHASHSEED": n, "PYTHONPATH": str(root)}, capture_output=True, text=True, check=True).stdout for n in "12"]
    assert runs[0] == runs[1] and all(json.loads(runs[0]))


def test_what_differs_in_the_layout_alone_is_said_beside_the_schematics_change():
    (x,) = review({}, {"R3.svalue": 1, "R3.nobom": 1})["items"]
    said = json.dumps(x["say"])
    assert "4k7" in said and "now excluded from the BOM" in said and "group" not in x


def test_two_sheets_that_differ_as_a_whole_are_two_entries():
    sheets = lambda fp: [{"id": f"root/{i}", "title": "amp", "status": "modified", "changes": [], "_fp": fp} for i in "ab"]  # noqa: E731
    a, b = (changelist.build({"schematic": {"sheets": sheets(fp)}}) for fp in ("one", "two"))
    assert len(ids(a)) == len(ids(b)) == 2 and not ids(a) & ids(b)


# --- layers: what their plots show and no change says ---

GERBER = "%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.200000*%\n%LPD*%\n"


def strokes(lines) -> str:
    at = lambda x, y: f"X{round(x * 1e6)}Y{round(-y * 1e6)}"  # noqa: E731
    return GERBER + "D10*\n" + "".join(f"{at(*a)}D02*\n{at(*b)}D01*\n" for a, b in lines) + "M02*\n"


def left(tmp_path, v, extra=((), ())):
    """F.Cu's entry in the list when its plots show the four tracks and `extra` strokes on each side."""
    both = boards({}, v)
    changes = diff_pcb.diff_boards(*both)[0]
    files = []
    for name, side, more in zip("bh", ({}, v), extra):
        files.append(tmp_path / f"{name}.gbr")
        files[-1].write_text(strokes([((50, 5 * i), ((60, 65, 66)[side.get(f"track{i}", 0)], 5 * i)) for i in range(4)] + list(more)))
    bits = areas.differences(*map(str, files))
    layer = {"id": "F.Cu", "status": "modified", "_left": unsaid.layer(unsaid.Said(changes, None, both), "F.Cu", bits, lambda: [f.read_text() for f in files], (0.0, 0.0))}
    got = changelist.build({"pcb": {"changes": changes, "layers": [layer]}})
    return got, [x for x in got["items"] if x["kind"] == "layer"]


@pytest.mark.parametrize("seed", range(20))
def test_a_layer_that_differs_in_more_than_the_changes_say_is_listed(tmp_path, seed):
    """A field that is shown now, a value nobody knows: no change of the board says so, the plot shows it."""
    r = random.Random(seed)
    v = {k: 1 for k in r.sample([f"track{i}" for i in range(4)], r.randint(1, 4))}
    assert left(tmp_path, v)[1] == []  # the tracks say it all
    word = lambda x: [((x, 60), (x + r.uniform(0.5, 3), 61))]  # noqa: E731
    was, now, later = word(100), word(100), word(100)
    (got, [one]), (_, [two]) = left(tmp_path, v, (was, now)), left(tmp_path, v, (was, later))
    assert one["say"]["is"][0][0].startswith("also differs") and one["boxes"] and one["id"] != two["id"]
    assert ids(got) - ids(left(tmp_path, v, (was, later))[0]) == {one["id"]}  # the tracks keep their ticks
    _, [alone] = left(tmp_path, {}, (was, now))
    assert alone["say"]["is"][0][0].startswith("drawing changed")


def silk(tmp_path, before: str, after: str, lines, values=({}, {})) -> list[str]:
    """What the change list says of two boards with these items on F.SilkS, whose plots draw `lines`, one list per side."""
    both = []
    for text, known in zip((before, after), values):
        both.append(board.load(board_text({})[:-2] + text + ")\n"))
        board.resolve(both[-1], {"CODE": "red", **known})
    changes = diff_pcb.diff_boards(*both)[0]
    files = [tmp_path / f"{n}.gbr" for n in "bh"]
    for f, more in zip(files, lines):
        f.write_text(strokes(more))
    layer = unsaid.layer(unsaid.Said(changes, None, both), "F.SilkS", areas.differences(*map(str, files)), str)
    return sorted(x["kind"] for x in changelist.build({"pcb": {"changes": changes, "layers": [{"id": "F.SilkS", "status": "modified", "_left": layer}]}})["items"])


VIA = '\t(via\n\t\t(at 200 200)\n\t\t(size 0.6)\n\t\t(drill 0.3)\n\t\t(layers "F.Cu" "B.Cu")\n{}\t\t(net "N")\n\t\t(uuid "00000000-0000-0000-0000-000000000920")\n\t)\n'
OPEN = '\t\t(tenting\n\t\t\t(front {})\n\t\t\t(back {})\n\t\t)\n'


def plots(tmp_path, base: str, head: str, layer: str, before: str, after: str) -> dict[str, str]:
    """{kind: id} of the change list of two boards with these items, for a layer with these plots."""
    both = [board.load(t if t.startswith("(kicad_pcb") else board_text({})[:-2] + t + ")\n") for t in (base, head)]
    changes = diff_pcb.diff_boards(*both)[0]
    files = [tmp_path / f"{n}.gbr" for n in "bh"]
    for f, text in zip(files, (before, after)):
        f.write_text(text)
    left = unsaid.layer(unsaid.Said(changes, None, both), layer, areas.differences(*map(str, files)), str)
    items = changelist.build({"pcb": {"changes": changes, "layers": [{"id": layer, "status": "modified", "_left": left}]}})["items"]
    return {x["kind"]: x["id"] for x in items}


def flashes(*at) -> str:
    return GERBER + "D10*\n" + "".join(f"X{round(x * 1e6)}Y{round(-y * 1e6)}D03*\n" for x, y in at) + "M02*\n"


def test_a_via_that_is_opened_in_the_solder_mask_later_is_another_change(tmp_path):
    tented = plots(tmp_path, "", VIA.format(""), "F.Mask", flashes(), flashes())
    opened = plots(tmp_path, "", VIA.format(OPEN.format("no", "no")), "F.Mask", flashes(), flashes((200, 200)))
    assert set(tented) == set(opened) == {"via"} and tented["via"] != opened["via"]
    # it answers for the side it leaves open, and for no other: the plot shows more than the file says
    assert set(plots(tmp_path, "", VIA.format(OPEN.format("no", "yes")), "B.Mask", flashes(), flashes((200, 200)))) == {"via", "layer"}
    assert set(plots(tmp_path, "", VIA.format(OPEN.format("no", "yes")), "F.Paste", flashes(), flashes((200, 200)))) == {"via", "layer"}
    (c,) = diff_pcb.diff_boards(*(board.load(board_text({})[:-2] + VIA.format(x) + ")\n") for x in ("", OPEN.format("no", "yes"))))[0]
    assert c["say"]["is"] == [["covered by solder mask", "as the board", "back yes, front no"]]


def test_the_boards_tenting_says_nothing_of_a_via_with_its_own(tmp_path):
    def whole(tenting: str, via: str) -> str:
        return (board_text({})[:-2] + via + ")\n").replace("\t(setup\n", f"\t(setup\n\t\t(tenting\n\t\t\t(front {tenting})\n\t\t\t(back {tenting})\n\t\t)\n")
    board_s = lambda via: (whole("yes", via), whole("no", via), "F.Mask", flashes(), flashes((200, 200)))  # noqa: E731
    assert set(plots(tmp_path, *board_s(VIA.format("")))) == {"board"}
    assert set(plots(tmp_path, *board_s(VIA.format(OPEN.format("yes", "yes"))))) == {"board", "layer"}


def test_a_part_that_only_is_written_differently_leaves_no_doubt():
    """Saved by another KiCad: the same pads and texts in other words."""
    new = board_text({})
    old = new.replace("(size 1 1)", "(size 1.0 1.000000)").replace("(at 0 3 0)", "(at 0 3)")
    both = [board.load(t) for t in (new, old)]
    assert new != old and diff_pcb.diff_boards(*both)[0] == [] and unsaid.Said([], None, both).doubt == []


def test_a_pad_of_a_custom_shape_is_its_parts(tmp_path):
    """KiCad plots it as an area."""
    def shape(size: float, owner: str = "%TO.P,R1,1*%\n", at: float = 10) -> str:
        ring = [(at, 0), (at + size, 0), (at + size, 1), (at, 1), (at, 0)]
        xy = [f"X{round(x * 1e6)}Y{round(-y * 1e6)}" for x, y in ring]
        return owner + "G36*\nG01*\n" + xy[0] + "D02*\n" + "".join(f"{p}D01*\n" for p in xy[1:]) + "G37*\n" + ("%TD*%\n" if owner else "")
    gerber = lambda *shapes: GERBER + "".join(shapes) + "M02*\n"  # noqa: E731
    texts = board_text({}), board_text({"R1.pad": 1})
    assert set(plots(tmp_path, *texts, "F.Cu", gerber(shape(1)), gerber(shape(1.1)))) == {"part"}
    for more in ([shape(1, "", 40)], [shape(1.2, "", 40)]), ([shape(1, "%TO.P,R2,1*%\n", 40)], [shape(1.2, "%TO.P,R2,1*%\n", 40)]), ([shape(1, "")], [shape(1.1, "")]):  # a zone's, another part's, one that lies on it
        assert set(plots(tmp_path, *texts, "F.Cu", gerber(shape(1), *more[0]), gerber(shape(1.1), *more[1]))) == {"part", "layer"}


def text_at(text: str, x: float, y: float, justify="", layer="F.SilkS") -> str:
    how = f"\n\t\t\t(justify {justify})" if justify else ""
    return f'\t(gr_text "{text}"\n\t\t(at {x} {y} 0)\n\t\t(layer "{layer}")\n\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1 1)\n\t\t\t){how}\n\t\t)\n\t)\n'


def rect_at(x1, y1, x2, y2) -> str:
    return f'\t(gr_rect\n\t\t(start {x1} {y1})\n\t\t(end {x2} {y2})\n\t\t(stroke\n\t\t\t(width 0.2)\n\t\t\t(type solid)\n\t\t)\n\t\t(layer "F.SilkS")\n\t)\n'


def box(x1, y1, x2, y2) -> list:
    return [((x1, y1), (x2, y1)), ((x2, y1), (x2, y2)), ((x2, y2), (x1, y2)), ((x1, y2), (x1, y1))]


def test_a_frame_says_nothing_of_what_is_inside_it(tmp_path):
    was, now = rect_at(200, 200, 240, 220), rect_at(200, 200, 241, 220)
    frames = box(200, 200, 240, 220), box(200, 200, 241, 220)
    assert silk(tmp_path, was, now, frames) == ["graphic"]
    inside = [((210, 210), (212, 210))], [((210, 210), (213, 210))]
    assert silk(tmp_path, was, now, [f + i for f, i in zip(frames, inside)]) == ["graphic", "layer"]


@pytest.mark.parametrize("justify,own,other", [("left", 203, 195), ("right", 197, 205), ("", 201, 212), ("left mirror", 197, 205), ("right mirror", 203, 195)])
def test_a_text_says_nothing_of_what_is_on_its_other_side(tmp_path, justify, own, other):
    was, now = text_at("finish 1", 200, 200, justify), text_at("finish 2", 200, 200, justify)
    word = lambda x, d: [((x, 200), (x + d, 200.3))]  # noqa: E731
    assert silk(tmp_path, was, now, (word(own, 0.5), word(own, 0.6))) == ["text"]
    assert silk(tmp_path, was, now, (word(own, 0.5) + word(other, 0.5), word(own, 0.6) + word(other, 0.6))) == ["layer", "text"]
    above = lambda d: [((own, 190), (own + d, 190))]  # noqa: E731
    assert silk(tmp_path, was, now, (word(own, 0.5) + above(0.5), word(own, 0.6) + above(0.6))) == ["layer", "text"]


def test_a_variable_says_what_it_stands_for_or_leaves_the_layer_in_the_list(tmp_path):
    text = text_at("made by ${WHO}", 200, 200)
    drawn = [((200, 200), (200.5, 200))], [((200, 200), (200.6, 200))]
    assert silk(tmp_path, text, text, drawn, ({"WHO": "ann"}, {"WHO": "bob"})) == ["text"]
    assert silk(tmp_path, text, text, drawn) == ["layer"]
    near = text_at("rev A", 200, 200), text_at("rev B", 200, 200)  # and a text that did change says nothing of it
    assert silk(tmp_path, near[0] + text, near[1] + text, drawn) == ["layer", "text"]


BODY = '\t\t(fp_rect\n\t\t\t(start -10 -10)\n\t\t\t(end 10 10)\n\t\t\t(stroke\n\t\t\t\t(width 0.1)\n\t\t\t\t(type solid)\n\t\t\t)\n\t\t\t(layer "F.Fab")\n\t\t)\n'


def test_a_changed_part_says_nothing_of_the_table_under_it(tmp_path):
    r = lambda v: board_text({"R1.value": v}).split("\t(footprint")[1]  # noqa: E731
    part = lambda v: "\t(footprint" + r(v).replace('"R1"', '"U1"').replace("(at 10 0)", "(at 200 200)").replace("000000100", "000000900").replace("\t\t(attr", BODY + "\t\t(attr")  # noqa: E731
    assert silk(tmp_path, part(0), part(1), ([((200, 208), (202, 208))], [((200, 208), (203, 208))])) == ["layer", "part"]


def test_variables_of_variables_do_not_grow_without_end():
    values = {f"A{i}": f"${{A{i + 1}}}" * 50 for i in range(9)} | {"LOOP": "${LOOP}${LOOP}"}
    assert len(board.expand("${A0} ${LOOP}", values)[0]) < 10 * board.MAX_TEXT


def test_a_page_with_many_changed_variables_loses_its_tick_with_any_of_them(tmp_path):
    """The list has room for 20 of them."""
    def page(last: str) -> dict:
        values = {"base": {f"V{i:02}": "a" for i in range(40)}, "head": {f"V{i:02}": "b" for i in range(39)} | {"V39": last}}
        me = object.__new__(rv.ProjectReview)
        me.out, me.page_inputs = str(tmp_path), lambda side, sheet: values[side]
        sh = {"id": "root", "base": "b.svg", "head": "h.svg", "changes": []}
        me.drawn_page(sh)
        return sh["changes"][0]
    for name in "bh":
        (tmp_path / f"{name}.svg").write_text(f"<svg>{name}</svg>")
    assert page("b")["_fp"] == page("b")["_fp"] != page("c")["_fp"]


def test_the_cache_may_be_a_relative_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ex = export.Exporter(type("Cli", (), {"version": "10"})(), "cache", 1)
    ex.close()
    assert ex.cache_dir == str(tmp_path / "cache")


def test_a_text_variable_kept_in_the_board_says_its_values():
    kept = lambda v: board.load(board_text({})[:-2] + f'\t(property "CODE" "{v}")\n)\n')  # noqa: E731
    (c,) = diff_pcb.diff_boards(kept("red"), kept("green"))[0]
    assert c["minor"] and c["say"]["is"] == [["CODE", "red", "green"]]
