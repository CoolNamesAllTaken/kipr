"""The part and net index behind the viewer's search (kipr.project.find)."""

from kipr.project import find, sch

from .test_sch_diff import child, load, sub_sheet, sym
from .test_sch_smart import gnd, label, root, wire


def flag(x, y, ref="#FLG01", uuid="f1"):
    """A PWR_FLAG: a power symbol that names no net."""
    return gnd(x, y, ref, uuid).replace('"Value" "GND"', '"Value" "PWR_FLAG"')


def index(files, nets, board=None):
    return find.index(load(files), nets, board)


def test_parts_with_their_symbol_boxes():
    d = index({"demo.kicad_sch": root(sym("R1"), sym("R?", uuid="s3", x=200))}, {})
    assert d["sheets"] == ["root"]
    assert list(d["parts"]) == ["R1"]  # not the one without a number yet
    assert d["parts"]["R1"] == {"value": "10k", "footprint": "R:R_0603", "at": [[0, 99, 46.19, 2, 7.62]]}


def test_a_net_joined_by_a_label_has_one_place_per_piece_the_one_with_most_pins_first():
    # R1.1 alone at a label SIG; R2.1 and R3.1 wired together at the same label further right
    d = index({"demo.kicad_sch": root(
        sym("R1", x=50, uuid="s1"), wire(50, 46.19, 50, 40), label("SIG", 50, 40, "l1"),
        sym("R2", x=100, uuid="s2"), sym("R3", x=120, uuid="s3"),
        wire(100, 46.19, 100, 40), wire(100, 40, 120, 40), wire(120, 40, 120, 46.19), label("SIG", 110, 40, "l2"))},
        {"/SIG": {"R1.1", "R2.1", "R3.1"}, "": {"X.1"}})
    assert list(d["nets"]) == ["/SIG"]
    net = d["nets"]["/SIG"]
    assert net["pins"] == ["R1.1", "R2.1", "R3.1"]
    assert [p["s"] for p in net["at"]] == [0, 0]
    big, small = net["at"]
    assert big["pins"] == [100, 46.19, 120, 46.19] and small["pins"] == [50, 46.19]
    assert len(big["wires"]) == 12 and small["wires"] == [50, 46.19, 50, 40]
    assert big["box"][0] <= 100 and big["box"][0] + big["box"][2] >= 120
    assert len(big["boxes"]) == 1  # the label


def test_power_symbols_join_a_net_and_flags_do_not():
    d = index({"demo.kicad_sch": root(
        sym("R1", x=100, uuid="s1"), gnd(100, 53.81, uuid="g1"),
        sym("R2", x=150, uuid="s2"), gnd(150, 53.81, "#PWR02", "g2"), flag(150, 53.81, uuid="f1"),
        sym("R3", x=200, uuid="s3"), flag(200, 46.19, "#FLG02", "f2"))},
        {"GND": {"R1.2", "R2.2"}, "VIN": {"R3.1"}})
    assert len(d["nets"]["GND"]["at"]) == 2
    assert [p["pins"] for p in d["nets"]["VIN"]["at"]] == [[200, 46.19]]  # not pulled into GND by the flags


def test_wires_between_sheet_pins_and_hierarchical_labels_belong_to_the_net():
    def pin(box, name, x, y):
        return box.rstrip()[:-1] + f'(pin "{name}" input (at {x} {y} 0) (uuid "p{name}{x}"))\n)\n'

    def hier(name, x, y):
        return f'(hierarchical_label "{name}" (shape input) (at {x} {y} 0) (uuid "h{name}"))\n'

    amp = child(sym("R1", path="/root-uuid/sa").replace(
        '(path "/root-uuid/sa" (reference "R1") (unit 1))',
        '(path "/root-uuid/sa" (reference "R101") (unit 1)) (path "/root-uuid/sb" (reference "R201") (unit 1))'),
        wire(100, 46.19, 100, 40), hier("IN", 100, 40))
    files = {"demo.kicad_sch": root(pin(sub_sheet("Left", "amp.kicad_sch", "sa", "2"), "IN", 30, 25),
                                    pin(sub_sheet("Right", "amp.kicad_sch", "sb", "3"), "IN", 60, 25), wire(30, 25, 60, 25)),
             "amp.kicad_sch": amp}
    d = index(files, {"/IN": {"R101.1", "R201.1"}})
    assert d["sheets"] == ["root", "root/left", "root/right"]
    # the wire on the root sheet has no part's pin on it: it is named through the sheet pins
    assert [p["s"] for p in d["nets"]["/IN"]["at"]] == [0, 1, 2]
    assert d["nets"]["/IN"]["at"][0]["wires"] == [30, 25, 60, 25]


def test_a_board_without_a_schematic_and_nets_only_the_board_has():
    assert find.index(None, None, {"GND": {"R2.1", "R1.1"}}) == {"sheets": [], "parts": {}, "nets": {"GND": {"pins": ["R1.1", "R2.1"], "at": []}}}
    d = index({"demo.kicad_sch": root(sym("R1"))}, {"A": {"R1.1"}}, {"A": {"R1.1"}, "EXTRA": {"H1.1"}})
    assert d["nets"]["EXTRA"] == {"pins": ["H1.1"], "at": []} and len(d["nets"]["A"]["at"]) == 1


def test_groups_of_one_name_stay_apart_only_when_asked():
    s = load({"demo.kicad_sch": root(gnd(10, 10, uuid="g1"), gnd(50, 50, "#PWR02", "g2"))}).sheets[0]
    assert len(sch.Connectivity(s).anchors) == 1
    assert len(sch.Connectivity(s, join_names=False).anchors) == 2


def test_net_names_of_a_board_file():
    # KiCad 10 writes the name on every object, older files a number and a list at the top
    assert find.net_names('(pad "1" (net "GND")) (segment (net "/A{slash}B"))(zone (net 3) (net_name "X"))') == {"GND", "/A{slash}B"}
    assert find.net_names('(net 0 "") (net 5 "say \\"hi\\" \\\\") (net_class "D" (add_net "Y"))') == {'say "hi" \\'}
