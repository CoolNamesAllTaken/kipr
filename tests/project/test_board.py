"""A board file for comparing: what boarddd leaves out of a zone and a footprint."""
import os
import subprocess
import sys

from kipr.project import board
from tests.project.test_change_ids import board_text

ONE_LINE = '(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal)) (zone (net "A") (layer "F.Cu") (uuid "a") (polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))) (filled_polygon (layer "F.Cu") (pts (xy 0 0) (xy %s 0) (xy 1 1)))))'


def fills(text):
    return [z.fill for z in board.load(text).zones]


def test_a_fill_has_the_same_fingerprint_in_every_process():
    code = "import sys; from kipr.project import board; print([z.fill for z in board.load(sys.stdin.read()).zones])"
    out = {subprocess.run([sys.executable, "-c", code], input=board_text({}), env=os.environ | {"PYTHONHASHSEED": n}, capture_output=True, text=True, check=True).stdout for n in "123"}
    assert len(out) == 1 and fills(board_text({})) != fills(board_text({"zone": 1}))


def test_files_that_kicad_did_not_write_are_read_as_well():
    assert fills(ONE_LINE % 1) == fills(ONE_LINE % 1) != fills(ONE_LINE % 2)
    odd = board_text({}).replace('\t(footprint "L:R"\n\t\t(layer', '\t(footprint "L:R" (layer').replace("\n\t)\n\t(footprint", ")\n\t(footprint")
    assert [f.ref for f in board.load(odd).footprints] == [str(board.node(f).children("property")[0].arg(1)) for f in board.load(odd).footprints]
    text = board_text({}).replace('"Reference" "R2"', '"Reference" "R(2"')  # a bracket in a text is none
    assert board.node(board.load(text).footprints[1]).children("property")[0].arg(1) == "R(2"


def test_a_field_that_is_shown_or_moved_counts_and_a_hidden_ones_place_does_not():
    a = board.parse('(footprint "x" (uuid "1") (property "MPN" "a" (at 0 0 0) (layer "F.Fab") (hide yes)) (pad "1" smd rect (at 0 0) (net "A")))')
    same = board.parse('(footprint "x" (uuid "2") (property "MPN" "a" (at 5 0 0) (layer "F.Fab") (hide yes)) (pad "1" smd rect (at 0 0) (net "B")))')
    shown = board.parse('(footprint "x" (uuid "1") (property "MPN" "a" (at 0 0 0) (layer "F.Fab") (hide no)) (pad "1" smd rect (at 0 0) (net "A")))')
    assert board.drawn(a) == board.drawn(same) != board.drawn(shown)
