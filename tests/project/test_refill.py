"""Zone refills: which ones may be folded as "no visible change", and which never."""
import pytest

from boarddd.io.kicad import pcb
from kipr.project import diff_pcb, refill, say

U = "11111111-2222-3333-4444-5555555555"
SQUARE = [(0, 0), (20, 0), (20, 20), (0, 20)]


def poly(pts):
    return "(pts " + " ".join(f"(xy {x} {y})" for x, y in pts) + ")"


def zone(n, net, fills, layer="B.Cu", outline=SQUARE, old=False):
    nets = f'(net {1 + ["GND", "+3V3"].index(net)})\n\t\t(net_name "{net}")' if old else f'(net "{net}")'
    body = "".join(f'\t\t(filled_polygon\n\t\t\t(layer "{layer}")\n\t\t\t{poly(f)}\n\t\t)\n' for f in fills)
    return f'\t(zone\n\t\t{nets}\n\t\t(layer "{layer}")\n\t\t(uuid "{U}{n:02d}")\n\t\t(polygon {poly(outline)})\n{body}\t)\n'


def board(*zones, tracks=(), vias=(), pads=(), old=False):
    n = (lambda net: f'(net {1 + ["GND", "+3V3"].index(net)})') if old else (lambda net: f'(net "{net}")')
    out = '(kicad_pcb\n\t(version 20241229)\n\t(general (thickness 1.6))\n\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
    if old:
        out += '\t(net 0 "")\n\t(net 1 "GND")\n\t(net 2 "+3V3")\n'
    for x, y, net in pads:
        out += (f'\t(footprint "L:P" (layer "B.Cu") (uuid "{U}90") (at {x} {y}) (property "Reference" "R1" (at 0 0) (layer "B.SilkS"))\n'
                f'\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "B.Cu") (net {n(net)[5:-1]}{" " + chr(34) + net + chr(34) if old else ""}))\n\t)\n')
    for (x1, y1, x2, y2), net in tracks:
        out += f'\t(segment (start {x1} {y1}) (end {x2} {y2}) (width 0.2) (layer "B.Cu") {n(net)} (uuid "{U}80"))\n'
    for x, y, net in vias:
        out += f'\t(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") {n(net)} (uuid "{U}70"))\n'
    return out + "".join(zones) + ")\n"


def judged(before, after):
    b, h = pcb.load(before), pcb.load(after)
    changes = diff_pcb.diff_boards(b, h)[0]
    errors = []
    refill.annotate(changes, before, after, errors.append)
    assert not errors
    (c,) = [c for c in changes if c["kind"] == "zone"]
    return c


def edge(x):
    return [(0, 0), (x, 0), (x, 20), (0, 20)]


@pytest.mark.parametrize("old", [False, True])
def test_a_refill_whose_edge_moved_by_micrometers_is_quiet(old):
    kw = {"tracks": [((15, 2, 15, 8), "+3V3")], "pads": [(5, 5, "GND")], "vias": [(3, 12, "GND")], "old": old}
    c = judged(board(zone(1, "GND", [edge(10)], old=old), **kw), board(zone(1, "GND", [edge(10.008)], old=old), **kw))
    # 8 µm along 20 mm are 0.16 mm²: more than one overlooks. A step in a part of the edge is less
    assert c["refill"] == {"moved_mm": 0.008, "area_mm2": 0.16, "quiet": False}
    near = judged(board(zone(1, "GND", [edge(10)], old=old), **kw), board(zone(1, "GND", [[(0, 0), (10, 0), (10, 9), (10.008, 9), (10.008, 12), (10, 12), (10, 20), (0, 20)]], old=old), **kw))
    assert near["refill"]["quiet"], near["refill"]
    assert near["say"]["is"] == [["refilled, no visible change", None, None]]


def step(x, y0=9, y1=12):
    return [(0, 0), (10, 0), (10, y0), (x, y0), (x, y1), (10, y1), (10, 20), (0, 20)]


@pytest.mark.parametrize("old", [False, True])
def test_closer_to_another_net_is_never_quiet(old):
    """The same step of 8 µm, toward a track of another net 0.3 mm away, or a zone of it."""
    track = {"tracks": [((10.4, 2, 10.4, 18), "+3V3")], "old": old}
    c = judged(board(zone(1, "GND", [step(10.0)], old=old), **track), board(zone(1, "GND", [step(10.008)], old=old), **track))
    assert not c["refill"]["quiet"] and c["refill"]["closer"] == ["+3V3", 0.3, 0.292]
    assert c["say"]["is"][0][0] == "refilled, 0.292 mm from +3V3, before 0.300 mm"
    other = zone(2, "+3V3", [[(10.3, 0), (20, 0), (20, 20), (10.3, 20)]], old=old)
    c = judged(board(zone(1, "GND", [step(10.0)], old=old), other, old=old), board(zone(1, "GND", [step(10.008)], old=old), other, old=old))
    assert not c["refill"]["quiet"] and c["refill"]["closer"][0] == "+3V3"
    # and away from it is quiet
    c = judged(board(zone(1, "GND", [step(10.008)], old=old), **track), board(zone(1, "GND", [step(10.0)], old=old), **track))
    assert c["refill"]["quiet"]


def test_a_via_or_pad_of_another_net_counts_too():
    for other in ({"vias": [(10.6, 10.5, "+3V3")]}, {"pads": [(10.8, 10.5, "+3V3")]}):
        c = judged(board(zone(1, "GND", [step(10.0)]), **other), board(zone(1, "GND", [step(10.01)]), **other))
        assert not c["refill"]["quiet"] and c["refill"]["closer"][0] == "+3V3", other


def test_other_pieces_holes_or_contacts_are_never_quiet():
    whole, two = [edge(10)], [[(0, 0), (10, 0), (10, 9.999), (0, 9.999)], [(0, 10.001), (10, 10.001), (10, 20), (0, 20)]]
    c = judged(board(zone(1, "GND", whole)), board(zone(1, "GND", two)))
    assert not c["refill"]["quiet"] and c["refill"]["pieces"] == [1, 2] and c["say"]["is"][0][0] == "refilled in 2 pieces, before 1"
    # a pad of the same net that the copper only just reached: 0.01 mm less and it is not connected any more
    pad = {"pads": [(10.505, 10.5, "GND")]}
    c = judged(board(zone(1, "GND", [step(10.01)]), **pad), board(zone(1, "GND", [step(10.0)]), **pad))
    assert not c["refill"]["quiet"] and c["refill"]["contacts"], c["refill"]


def test_an_edge_that_moved_visibly_is_listed():
    c = judged(board(zone(1, "GND", [step(10.0)])), board(zone(1, "GND", [step(10.3)])))
    assert not c["refill"]["quiet"] and c["say"]["is"] == [["refilled, edge moved 0.30 mm", None, None]]


def test_a_narrow_spike_is_listed_however_small_its_area():
    c = judged(board(zone(1, "GND", [step(10.0)])), board(zone(1, "GND", [step(10.05, 9, 9.5)])))
    assert c["refill"] == {"moved_mm": 0.05, "area_mm2": 0.025, "quiet": False}


def test_more_than_a_refill_is_not_judged():
    b, h = board(zone(1, "GND", [edge(10)])), board(zone(1, "GND", [edge(10.001)], outline=[(0, 0), (21, 0), (21, 20), (0, 20)]))
    assert "refill" not in judged(b, h)


def test_a_zone_that_cannot_be_read_is_listed_as_it_was():
    changes = [{"kind": "zone", "whats": ["fill"], "what": "fill", "_zone": (U + "01", U + "01"), "say": say.words("GND zone", "refilled")}]
    errors = []
    broken = '(kicad_pcb\n\t(zone\n\t\t(uuid "' + U + '01")\n\t\t(filled_polygon\n\t\t\t(layer "B.Cu" (pts (xy 1 1) (xy "a" 2)\n\t)\n)\n'
    refill.annotate(changes, broken, broken, errors.append)
    assert "refill" not in changes[0] and changes[0]["say"]["is"] == [["refilled", None, None]] and errors
