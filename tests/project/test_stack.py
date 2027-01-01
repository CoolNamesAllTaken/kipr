"""Where copper layers and holes are in depth (kipr/project/stack.py) and how they enter the review."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from boarddd.io.kicad import pcb

from kipr.project import diff_pcb, stack
from kipr.project.review import ProjectReview

CU = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
STACKUP = """(stackup (layer "F.SilkS" (type "Top Silk Screen")) (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
  (layer "F.Cu" (type "copper") (thickness 0.035)) (layer "dielectric 1" (type "prepreg") (thickness 0.2))
  (layer "In1.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 2" (type "core") (thickness 0.5) (material "FR4") addsublayer (thickness 0.565) (material "FR4"))
  (layer "In2.Cu" (type "copper") (thickness 0.0175)) (layer "dielectric 3" (type "prepreg") (thickness 0.2))
  (layer "B.Cu" (type "copper")) (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01)))"""


def board(setup=STACKUP, items=""):
    return pcb.load(f"""(kicad_pcb (version 20250114) (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (setup {setup}) (net 0 "") (net 1 "GND") {items})""")


def via(first, last, x=5, kind=""):
    return f'(via {kind} (at {x} 5) (size 0.6) (drill 0.3) (layers "{first}" "{last}") (net 1) (uuid "v{x}"))'


def test_heights_add_up_from_the_lowest_copper():
    # a dielectric of two sheets counts whole; copper without a thickness is KiCad's 35 µm; the masks don't count
    assert stack.copper_heights(board()) == {"B.Cu": [0.0, 0.035], "In2.Cu": [0.235, 0.2525], "In1.Cu": [1.3175, 1.335],
                                             "F.Cu": [1.535, 1.57]}


@pytest.mark.parametrize("setup", [
    "", STACKUP.replace('(layer "dielectric 1" (type "prepreg") (thickness 0.2))', '(layer "dielectric 1" (type "prepreg"))'),
    STACKUP.replace('(layer "In2.Cu" (type "copper") (thickness 0.0175))', "")])
def test_heights_that_the_file_does_not_say_are_not_guessed(setup):
    assert stack.copper_heights(board(setup)) is None


def test_a_drill_file_is_named_by_the_layers_it_goes_through():
    def of(function, name="b-front-in1.drl"):
        return stack.drill_layer(name, f"M48\n; #@! TF.FileFunction,{function}\nMETRIC\n", CU)
    assert of("Plated,1,4,PTH") == "PTH"
    assert of("NonPlated,1,4,NPTH") == "NPTH"
    assert of("Plated,1,2,Blind") == "F.Cu-In1.Cu"
    assert of("Plated,2,3,Buried") == "In1.Cu-In2.Cu"
    assert of("Plated,3,4,Blind") == "In2.Cu-B.Cu"
    assert of("NonPlated,1,2,Blind") is None
    assert of("Plated,1,9,Blind") is None
    # an older file that doesn't say: by its name
    assert [stack.drill_layer(n, "M48\n", CU) for n in ("b-PTH.drl", "b-NPTH.drl", "b.drl", "b.gbr")] == ["PTH", "NPTH", "PTH", None]


def test_a_change_of_a_blind_via_names_its_drill_layer():
    def holes(*v):
        changes, _ = diff_pcb.diff_boards(board(), board(items=via(*v)))
        return [c["holes"] for c in changes if c["kind"] == "via"]
    assert holes("F.Cu", "B.Cu") == [["PTH"]]
    assert holes("In1.Cu", "F.Cu") == [["F.Cu-In1.Cu"]]


def review_of(tmp_path, files, head=None):
    """The review's PCB part of a board added in head, whose drill export wrote `files`."""
    src = tmp_path / "drill"
    src.mkdir()
    for name, text in files.items():
        (src / name).write_text(text)
    r = ProjectReview.__new__(ProjectReview)
    r.out, r.slug, r.errors = str(tmp_path / "out"), "b", []
    drill = SimpleNamespace(ok=True, dir=str(src), files=sorted(files))
    vias = via("F.Cu", "B.Cu") + via("F.Cu", "In1.Cu", 6, "blind") + via("In1.Cu", "In2.Cu", 7, "blind")
    r.sides = {"base": SimpleNamespace(name="base", board=None, results={}, pcb=None),
               "head": SimpleNamespace(name="head", board=head or board(items=vias), results={"drill": drill}, pcb="b.kicad_pcb")}
    return r.pcb_section([])


def test_blind_drill_files_are_layers_of_their_own_and_leave_the_through_holes_alone(tmp_path):
    text = {n: f"M48\n; #@! TF.FileFunction,{f}\n; {n}\n" for n, f in (
        ("b-NPTH.drl", "NonPlated,1,4,NPTH"), ("b-PTH.drl", "Plated,1,4,PTH"), ("b-front-in1.drl", "Plated,1,2,Blind"),
        ("b-in1-in2.drl", "Plated,2,3,Buried"))}
    section = review_of(tmp_path, text)
    drills = [ly for ly in section["layers"] if ly["kind"] == "drill"]
    assert [(ly["id"], ly.get("span")) for ly in drills] == [
        ("PTH", None), ("NPTH", None), ("F.Cu-In1.Cu", ["F.Cu", "In1.Cu"]), ("In1.Cu-In2.Cu", ["In1.Cu", "In2.Cu"])]
    read = {ly["id"]: (Path(tmp_path) / "out" / ly["head"]["gerber"]).read_text() for ly in drills}
    assert "b-PTH.drl" in read["PTH"]  # KiCad's file for a pair of layers used to be taken for it
    assert "b-in1-in2.drl" in read["In1.Cu-In2.Cu"]
    assert section["board"]["head"]["copper_z_mm"]["In1.Cu"] == [1.3175, 1.335]


def test_a_layer_name_with_a_dash_does_not_stop_the_review(tmp_path):
    vias = via("F.Cu", "In2.Cu", 6, "blind") + via("In2.Cu", "In1-a.Cu", 7, "blind")
    odd = pcb.load(f"""(kicad_pcb (version 20250114) (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (4 "In1-a.Cu" signal) (6 "In2.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (setup) (net 0 "") (net 1 "GND") {vias})""")
    drills = [ly for ly in review_of(tmp_path, {}, odd)["layers"] if ly["kind"] == "drill" and ly.get("span")]
    assert [(ly["id"], ly["span"]) for ly in drills] == [("F.Cu-In2.Cu", ["F.Cu", "In2.Cu"]), ("In2.Cu-In1-a.Cu", ["In2.Cu", "In1-a.Cu"])]


def test_a_thickness_that_is_no_number_is_not_used():
    assert stack.copper_heights(board(STACKUP.replace("(thickness 0.5)", "(thickness nan)"))) is None
