"""The change list's promises, on made-up projects: two runs on the same commits give the same ids; an id goes as soon as
anything one can see of its change is another, and only then; no two entries share one; nothing that differs is missing."""
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from kipr.project import areas, board, changelist, diff_pcb, diff_sch, refill, sch, unsaid

U = "00000000-0000-0000-0000-{:012d}"
LONG = " ".join(f"word{i}" for i in range(400))
PARTS = [f"R{i}" for i in range(1, 7)]
# what can change, each in three versions: 0 the base, 1 the head, 2 after a later push
BOARD = ([f"{r}.{k}" for r in PARTS for k in ("x", "value", "text", "pad", "nobom")] + [f"track{i}" for i in range(4)] + [f"via{i}" for i in range(3)]
         + ["text", "line", "zone", "mask", "paste", "stack", "stackwords", "layername", "rev", "comment"])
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


def review(b: dict, h: dict) -> dict:
    """The change list between two versions of everything."""
    texts = board_text(b), board_text(h)
    changes = diff_pcb.diff_boards(*map(board.load, texts))[0]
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
    texts = board_text({}), board_text(v)
    changes = diff_pcb.diff_boards(*map(board.load, texts))[0]
    files = []
    for name, side, more in zip("bh", ({}, v), extra):
        files.append(tmp_path / f"{name}.gbr")
        files[-1].write_text(strokes([((50, 5 * i), ((60, 65, 66)[side.get(f"track{i}", 0)], 5 * i)) for i in range(4)] + list(more)))
    bits = areas.differences(*map(str, files))
    layer = {"id": "F.Cu", "status": "modified", "_left": unsaid.layer(unsaid.Said(changes, None), "F.Cu", bits, lambda: [f.read_text() for f in files], (0.0, 0.0))}
    got = changelist.build({"pcb": {"changes": changes, "layers": [layer]}})
    return got, [x for x in got["items"] if x["kind"] == "layer"]


@pytest.mark.parametrize("seed", range(20))
def test_a_layer_that_differs_in_more_than_the_changes_say_is_listed(tmp_path, seed):
    """A text with a variable, a table: no change of the board says so, the plot shows it."""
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
