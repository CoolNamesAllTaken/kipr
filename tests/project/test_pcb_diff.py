from boarddd.io.kicad import pcb

from kipr.project import diff_pcb

HEADER = """(kicad_pcb (version 20250114) (generator "pcbnew")
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (2 "B.Cu" signal) (1 "F.Mask" user) (3 "B.Mask" user)
          (5 "F.SilkS" user "F.Silkscreen") (25 "Edge.Cuts" user) (31 "F.CrtYd" user "F.Courtyard"))
  (setup (stackup (layer "F.Mask" (type "Top Solder Mask") (color "Green")) (copper_finish "ENIG")))
  (net 0 "") (net 1 "GND") (net 2 "VCC")
  (gr_rect (start 0 0) (end 50 40) (stroke (width 0.1) (type default)) (layer "Edge.Cuts") (uuid "e1"))
"""


def fp(ref="R1", x=10, y=10, rot=0, value="10k", layer="F.Cu", lib="R:R_0603", uuid="u-r1", pad_rot=None,
       extra=""):
    a = rot if pad_rot is None else pad_rot
    at = f"{x} {y} {rot}" if rot else f"{x} {y}"
    return f"""(footprint "{lib}" (layer "{layer}") (uuid "{uuid}") (at {at})
    (property "Reference" "{ref}" (at 0 -1.5 {rot}) (layer "F.SilkS") (uuid "p1-{uuid}"))
    (property "Value" "{value}" (at 0 1.5 {rot}) (layer "F.Fab") (uuid "p2-{uuid}"))
    (property "MPN" "RC0603" (at 0 0 0) (layer "F.Fab") (hide yes) (uuid "p3-{uuid}"))
    (attr smd) {extra}
    (fp_line (start -1.5 -0.8) (end 1.5 -0.8) (stroke (width 0.05) (type solid)) (layer "F.CrtYd") (uuid "c1-{uuid}"))
    (fp_line (start -1.5 0.8) (end 1.5 0.8) (stroke (width 0.05) (type solid)) (layer "F.CrtYd") (uuid "c2-{uuid}"))
    (pad "1" smd rect (at -0.8 0 {a}) (size 0.8 0.9) (layers "F.Cu" "F.Mask") (net 1 "GND") (uuid "pa-{uuid}"))
    (pad "2" smd rect (at 0.8 0 {a}) (size 0.8 0.9) (layers "F.Cu" "F.Mask") (net 2 "VCC") (uuid "pb-{uuid}"))
    (model "${{KICAD10_3DMODEL_DIR}}/R.3dshapes/R_0603.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))
  )
"""


def seg(x1, y1, x2, y2, net=1, layer="F.Cu", w=0.25, uuid="s"):
    return f'(segment (start {x1} {y1}) (end {x2} {y2}) (width {w}) (layer "{layer}") (net {net}) (uuid "{uuid}"))\n'


def board(*parts):
    return pcb.load(HEADER + "".join(parts) + ")")


def diff(a, b):
    return diff_pcb.diff_boards(board(*a), board(*b))


def only(changes, kind):
    return [c for c in changes if c["kind"] == kind]


def test_parse_basics():
    b = board(fp(), seg(0, 0, 10, 0))
    assert b.copper == ["F.Cu", "In1.Cu", "B.Cu"]
    assert b.edge_box == [0, 0, 50, 40]
    assert b.thickness == 1.6
    assert b.stackup["copper_finish"] == "ENIG"
    f = b.footprints[0]
    assert (f.ref, f.value, f.side, f.fields["MPN"]) == ("R1", "10k", "top", "RC0603")
    assert f.pad_nets == {"1": "GND", "2": "VCC"}
    assert f.box == [8.5, 9.2, 11.5, 10.8]  # courtyard
    assert {"F.Cu", "F.Mask", "F.CrtYd"} <= f.layers


def test_unchanged_ignores_uuids_and_formatting():
    changes, comps = diff([fp(), seg(0, 0, 10, 0, uuid="a")], [fp(uuid="u-r1"), seg(10, 0, 0, 0, uuid="b")])
    assert changes == []
    assert [c["status"] for c in comps] == ["unchanged"]


def test_footprint_moved_value_changed():
    changes, comps = diff([fp()], [fp(x=12, value="4.7k")])
    (c,) = only(changes, "footprint")
    assert c["ref"] == "R1" and c["what"] == "moved" and c["whats"] == ["moved", "value"]
    assert c["layer"] == "F.Cu" and "F.Cu" in c["layers"]
    assert c["bbox_mm"] == [8.5, 9.2, 5.0, 1.6]  # union of base and head courtyards
    assert c["base_bbox_mm"] == [8.5, 9.2, 3.0, 1.6] and c["head_bbox_mm"] == [10.5, 9.2, 3.0, 1.6]
    assert comps[0]["status"] == "changed" and comps[0]["what"] == ["position", "value"]
    assert comps[0]["base"]["x"] == 10 and comps[0]["head"]["x"] == 12


def test_rotation_is_not_a_pad_change():
    # KiCad stores pad angles including the footprint rotation
    changes, comps = diff([fp()], [fp(rot=90)])
    (c,) = only(changes, "footprint")
    assert c["whats"] == ["rotated"]
    assert comps[0]["status"] == "rotated"


def test_value_only_change_touches_fab_silk_only():
    changes, _ = diff([fp()], [fp(value="1k")])
    (c,) = changes
    assert c["what"] == "value" and set(c["layers"]) <= {"F.Fab", "F.SilkS"}


def test_added_removed_replaced_uuid_matches_by_ref():
    changes, comps = diff([fp(), fp(ref="C1", uuid="u-c1", x=30)], [fp(uuid="new-uuid"), fp(ref="C2", uuid="u-c2", x=40)])
    fps = {(c["ref"], c["what"]) for c in only(changes, "footprint")}
    assert fps == {("C1", "removed"), ("C2", "added")}
    assert {c["ref"]: c["status"] for c in comps} == {"C1": "removed", "C2": "added", "R1": "unchanged"}


def test_flip_footprint_and_dnp_and_model():
    b = fp()
    h = fp(layer="B.Cu", extra="(dnp yes)").replace("R_0603.step", "R_0603_alt.step")
    changes, comps = diff([b], [h])
    (c,) = changes
    assert c["whats"][0] == "flipped" and "model" in c["whats"] and "dnp" in c["whats"]
    assert c["layer"] == "B.Cu"
    assert set(comps[0]["what"]) >= {"side", "model"}


def test_tracks_clustered_per_net_and_layer():
    base = [seg(0, 0, 10, 0, uuid="a")]
    head = [seg(0, 0, 5, 0, uuid="b"), seg(5, 0, 10, 1, uuid="c"), seg(30, 30, 40, 30, net=2, uuid="d")]
    changes, _ = diff(base, head)
    tr = only(changes, "track")
    assert len(tr) == 2
    gnd = next(c for c in tr if c["net"] == "GND")
    assert gnd["what"] == "rerouted" and gnd["count"] == {"added": 2, "removed": 1}
    assert gnd["bbox_mm"][0] <= 0 and gnd["bbox_mm"][0] + gnd["bbox_mm"][2] >= 10
    vcc = next(c for c in tr if c["net"] == "VCC")
    assert vcc["what"] == "added" and vcc["layers"] == ["F.Cu"]


def test_far_apart_changes_on_same_net_are_separate_clusters():
    changes, _ = diff([], [seg(0, 0, 1, 0, uuid="a"), seg(40, 30, 41, 30, uuid="b")])
    assert len(only(changes, "track")) == 2


def test_via_spans_copper_layers_and_kicad10_net_names():
    via = '(via (at 5 5) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND") (uuid "v"))\n'
    changes, _ = diff([], [via])
    (c,) = changes
    assert c["kind"] == "via" and c["net"] == "GND"
    assert c["layers"] == ["B.Cu", "F.Cu", "In1.Cu"] and c["holes"] == ["PTH"]


def zone(pts, fill="(xy 0 0)", uuid="z1"):
    return f"""(zone (net 1) (net_name "GND") (layer "F.Cu") (uuid "{uuid}") (hatch edge 0.5)
      (polygon (pts {pts})) (filled_polygon (layer "F.Cu") (pts {fill})))\n"""


def test_zone_outline_vs_fill():
    sq = "(xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10)"
    changes, _ = diff([zone(sq)], [zone(sq, fill="(xy 1 1)")])
    assert [c["what"] for c in changes] == ["fill"]
    changes, _ = diff([zone(sq)], [zone("(xy 0 0) (xy 20 0) (xy 20 10) (xy 0 10)")])
    (c,) = changes
    assert c["what"] == "outline" and c["bbox_mm"] == [0, 0, 20, 10] and c["net"] == "GND"


def test_text_edit_and_outline_change():
    t1 = '(gr_text "REV A" (at 20 30 0) (layer "F.SilkS") (uuid "t") (effects (font (size 1 1))))\n'
    t2 = t1.replace("REV A", "REV B")
    o2 = '(gr_line (start 50 0) (end 60 10) (stroke (width 0.1) (type default)) (layer "Edge.Cuts") (uuid "e2"))\n'
    changes, _ = diff([t1], [t2, o2])
    txt = only(changes, "text")[0]
    assert txt["what"] == "modified" and txt["detail"] == "'REV A' -> 'REV B'" and txt["layer"] == "F.SilkS"
    out = only(changes, "outline")[0]
    assert out["what"] == "added" and out["layers"] == ["Edge.Cuts"]
    assert diff_pcb.touched_layers(changes) == {"F.SilkS", "Edge.Cuts"}


def test_stackup_change_reported_as_board_change():
    b = board()
    h = pcb.load(HEADER.replace('(copper_finish "ENIG")', '(copper_finish "HAL SnPb")') + ")")
    changes, _ = diff_pcb.diff_boards(b, h)
    assert [(c["kind"], c["what"]) for c in changes] == [("board", "stackup")]
    assert "HAL SnPb" in changes[0]["detail"]


def test_model_format_swap_is_minor():
    wrl = fp().replace("R_0603.step", "R_0603.wrl")
    changes, comps = diff((wrl, fp("R2", 20, 10, uuid="u-r2")),
                          (fp(), fp("R2", 22, 10, uuid="u-r2").replace("R_0603.step", "R_0603.wrl")))
    r1 = next(c for c in comps if c["ref"] == "R1")
    assert r1["status"] == "changed" and r1["minor"] is True and r1["what"] == ["model_format"]
    (c,) = [c for c in only(changes, "footprint") if c["ref"] == "R1"]
    assert c["what"] == "model_format" and c["minor"] is True and c["layers"] == []
    assert c["detail"] == "3D model format .step -> .wrl" or c["detail"] == "3D model format .wrl -> .step"
    # a real change next to a format swap is not minor
    r2 = next(c for c in comps if c["ref"] == "R2")
    assert r2["status"] == "moved" and "minor" not in r2 and "model_format" in r2["what"]
    (g,) = diff_pcb.minor_groups(changes)
    assert (g["what"], g["count"], g["refs"]) == ("model_format", 1, ["R1"])


def test_model_path_change_other_than_extension_is_not_minor():
    other = fp().replace("R_0603.step", "R_0805.wrl")
    _, comps = diff((other,), (fp(),))
    assert comps[0]["status"] == "changed" and "minor" not in comps[0] and comps[0]["what"] == ["model"]
    moved = fp().replace("${KICAD10_3DMODEL_DIR}/R.3dshapes", "models")
    _, comps = diff((moved,), (fp(),))
    assert "minor" not in comps[0]


def test_footprint_library_rename_with_same_body_is_minor():
    _, comps = diff((fp(lib="OldLib:R_0603"),), (fp(lib="NewLib:R_0603"),))
    assert comps[0]["minor"] is True and comps[0]["what"] == ["footprint_library"]
    # same name, different pads: a real footprint change
    changes, comps = diff((fp(lib="OldLib:R_0603"),), (fp(lib="NewLib:R_0603").replace("(size 0.8 0.9)", "(size 1.0 0.9)"),))
    assert "minor" not in comps[0] and "footprint" in comps[0]["what"]
    assert "pads" in only(changes, "footprint")[0]["whats"]

def test_changes_ordered_by_significance_with_groups():
    base = (fp("R1"), fp("R2", 20, 10, uuid="u-r2"), fp("R3", 30, 10, uuid="u-r3"))
    head = (fp("R1", value="1k"), fp("R2", 21, 10, uuid="u-r2"),
            fp("R3", 30, 10, uuid="u-r3").replace('"MPN" "RC0603"', '"MPN" "RC0603-X"'), seg(0, 0, 10, 0, uuid="t1"))
    changes, _ = diff(base, head)
    assert [(c["kind"], c.get("ref"), c.get("group")) for c in changes] == [
        ("footprint", "R1", None), ("footprint", "R2", None), ("track", None, "routing"), ("footprint", "R3", "properties")]
    assert [diff_pcb.significance(c)[0] for c in changes] == sorted(diff_pcb.significance(c)[0] for c in changes)


def test_stack_order_is_physical_and_numeric():
    assert [pcb.copper_index(n) for n in ("F.Cu", "In1.Cu", "In10.Cu", "B.Cu", "F.SilkS")] == [0, 1, 10, 1000, None]
    # head (4 layers) then base (6 layers) merged: In3/In4 must not end up below B.Cu
    merged = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu", "F.Mask", "B.Mask", "Edge.Cuts", "In3.Cu", "In4.Cu"]
    assert pcb.stack_order(merged) == ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu", "F.Mask", "B.Mask", "Edge.Cuts"]
    names = ["F.Cu", "B.Cu", "F.SilkS"] + [f"In{i}.Cu" for i in range(10, 0, -1)]
    assert pcb.stack_order(names) == ["F.Cu"] + [f"In{i}.Cu" for i in range(1, 11)] + ["B.Cu", "F.SilkS"]


def test_gerber_extent():
    from kipr.project import export
    g = "%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.1*%\nD10*\nX100000000Y-50000000D02*\nG01X150000000Y-20000000D01*\nX120000000D03*\nM02*\n"
    assert export.gerber_extent(g) == [100.0, 20.0, 50.0, 30.0]          # KiCad frame: y negated
    assert export.gerber_extent(g, (10, 0)) == [110.0, 20.0, 50.0, 30.0]
    assert export.gerber_extent("%FSLAX24Y24*%\n%MOIN*%\nX10000Y-10000D03*\n") == [25.4, 25.4, 0.0, 0.0]
    assert export.gerber_extent("%FSLAX46Y46*%\n%MOMM*%\nM02*\n") is None
    assert export.union_box([None, [0, 0, 1, 1], [2, -1, 1, 1]]) == [0, -1, 3, 2]


def sides(c):
    """(ref, designator) of a component and what its sides say themselves."""
    own = [{k: v for k, v in (c[s] or {}).items() if k in ("ref", "designator")} for s in ("base", "head")]
    return (c["ref"], c.get("designator"), *own)


def test_a_renumbered_part_keeps_its_base_reference_on_the_base_side():
    _, comps = diff([fp("R9", uuid="a"), fp("C3", x=20, uuid="b"), fp("C5", x=30, uuid="c"), fp("R1", x=40, uuid="d")],
                    [fp("R90", uuid="a"), fp("C5", x=20, uuid="b"), fp("C3", x=30, uuid="c"), fp("R1", x=40, uuid="d")])
    assert [sides(c) for c in comps] == [("C3", None, {"ref": "C5"}, {}), ("C5", None, {"ref": "C3"}, {}),
                                         ("R1", None, {}, {}), ("R90", None, {"ref": "R9"}, {})]
    assert [c["base"]["x"] for c in comps] == [30, 20, 40, 10]


def test_references_of_added_removed_and_unnamed_parts():
    # R5 goes and another part is renumbered to R5: two components of one name, each side says its own
    _, comps = diff([fp("R5", uuid="a"), fp("R6", x=20, uuid="b")], [fp("R5", x=20, uuid="b")])
    assert sorted((c["status"], *sides(c)) for c in comps) == [("changed", "R5", None, {"ref": "R6"}, {}), ("removed", "R5", None, {}, {})]
    _, (c,) = diff([fp("R7", uuid="a")], [fp("", uuid="a")])  # head took the reference away
    assert sides(c) == ("R7", None, {}, {"ref": ""})


def test_copies_of_a_repeated_reference_say_what_each_side_lists_them_as():
    _, comps = diff([fp("C1", uuid="a"), fp("C1", x=20, uuid="b")], [fp("C1", uuid="a"), fp("C2", x=20, uuid="b")])
    assert [sides(c) for c in comps] == [("C1", None, {"ref": "C1·0", "designator": "C1"}, {}),
                                         ("C2", None, {"ref": "C1·1", "designator": "C1"}, {})]
    _, comps = diff([fp("C1", uuid="a"), fp("C1", x=20, uuid="b")], [fp("C1", uuid="a"), fp("C1", x=20, uuid="b")])
    assert [sides(c) for c in comps] == [("C1·0", "C1", {}, {}), ("C1·1", "C1", {}, {})]
