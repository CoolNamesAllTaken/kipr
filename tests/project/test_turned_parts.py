"""A part that is only moved, turned or flipped has the same drawing: KiCad writes some of a footprint's items in the board's
frame, others with other words after a turn. turned_parts.kicad_pcb holds one footprint with every kind of item a footprint can
have, as KiCad 10 wrote it after moving and turning it."""
import re
from pathlib import Path

import pytest

from kipr.project import board, diff_pcb

from .test_every_field import variants

TEXT = (Path(__file__).parent / "fixtures" / "turned_parts.kicad_pcb").read_text()
BLOCKS = {re.search(r'"Reference" "(\w+)"', m[0])[1]: m[0] for m in re.finditer(r"^\t\(footprint .*?^\t\)\n", TEXT, re.M | re.S)}
START = TEXT[:TEXT.index("\t(footprint ")]
# a dimension along one axis of the board: at another angle it measures something else
ALONG_AXIS = re.compile(r"^\t\t\(dimension\n\t\t\t\(type orthogonal\).*?^\t\t\)\n", re.M | re.S)
# what KiCad makes from the rest each time it opens the board: a measured value and where it stands; the angle of a text that is kept aligned
MADE = re.compile(r'footprint/dimension/gr_text (?!"Leader")|footprint/dimension/gr_text/at |footprint/dimension/style/keep_text_aligned')


def part(block: str, ref: str = "R1"):
    (f,) = board.load(START + re.sub(r'("Reference" )"\w+"', rf'\1"{ref}"', block) + ")\n").footprints
    return f


def whats(a: str, b: str) -> set[str]:
    return set(diff_pcb.fp_whats(part(a), part(b))[0])


@pytest.mark.parametrize("ref,want", [("MOVED", {"moved"}), ("R90", {"rotated"}), ("R180", {"rotated"}), ("R270", {"rotated"}), ("R37", {"rotated"}), ("BOTH", {"moved", "rotated"}),
                                      ("FLIPPED", {"flipped", "rotated"})])
def test_a_part_in_another_place_has_the_same_drawing(ref, want):
    a, b = BLOCKS["SAME"], BLOCKS[ref]
    if ref in ("R37", "BOTH"):
        assert whats(a, b) == want | {"graphics"}  # 0.2047 in became 0.1896 in
        a, b = ALONG_AXIS.sub("", a), ALONG_AXIS.sub("", b)
    assert whats(a, b) == want and whats(b, a) == want


@pytest.mark.parametrize("ref", ["R90", "R37"])
def test_and_nothing_else_goes_unseen_by_that(ref):
    """Each value of each item altered in the part that stands elsewhere."""
    a, b = (ALONG_AXIS.sub("", BLOCKS[x]) if ref == "R37" else BLOCKS[x] for x in ("SAME", ref))
    first = part(a)
    missed = []
    for where, other in variants(b):
        if re.match(r'footprint( "|/(at|layer|property|embedded_fonts|image/data|dimension/orientation)\b)', where) or MADE.match(where):
            continue
        if not {"pads", "graphics"} & set(diff_pcb.fp_whats(first, part(other))[0]):
            missed.append(where)
    assert missed == []
    if "(orientation" in b:
        assert "graphics" in whats(a, b.replace("(orientation 1)", "(orientation 0)"))


def test_a_hair_is_rounding_and_more_is_not():
    a = BLOCKS["SAME"]
    assert whats(a, a.replace("(at 7.62 0)", "(at 7.620001 0.000001)")) == set()
    assert whats(a, a.replace("(at 7.62 0)", "(at 7.6201 0)")) == {"pads"}
    assert whats(a, a.replace("(xy 53.1 50)", "(xy 53.1001 50)")) == {"graphics"}
