"""Where two plots of a layer differ: counted in mm from the files, whatever the zoom of the viewer is."""
import math
import time
import pytest

from kipr.project import areas

HEAD = "%FSLAX46Y46*%\n%MOMM*%\n%AMRoundRect*0 Rectangle*4,1,4,$2,$3,$4,$5,$6,$7,$8,$9,$2,$3,0*%\n%ADD10C,0.200000*%\n%ADD11R,1.000000X0.600000*%\n%ADD12RoundRect,0.1X-0.4X-0.2X0.4X-0.2X0.4X0.2X-0.4X0.2X0*%\n%LPD*%\n"


def n(v):
    return str(round(v * 1e6))


def at(x, y):
    return f"X{n(x)}Y{n(y)}"


def line(x1, y1, x2, y2, ap=10):
    return f"D{ap}*\n{at(x1, y1)}D02*\n{at(x2, y2)}D01*\n"


def flash(x, y, ap=11):
    return f"D{ap}*\n{at(x, y)}D03*\n"


def region(*pts):
    return "G36*\n" + "".join(f"{at(x, y)}D0{1 if i else 2}*\n" for i, (x, y) in enumerate([*pts, pts[0]])) + "G37*\n"


@pytest.fixture
def count(tmp_path):
    def run(base, head, skip=frozenset(), ext="gbr", origin=(0, 0)):
        files = []
        for name, body in (("base", base), ("head", head)):
            f = tmp_path / f"{name}.{ext}"
            f.write_text((HEAD if ext == "gbr" else "") + body + ("M02*\n" if ext == "gbr" else ""))
            files.append(str(f))
        return areas.changed(*files, origin, skip)
    return run


def drill(*holes):
    tools = sorted({d for *_, d in holes})
    return "M48\nMETRIC\n" + "".join(f"T{i + 1}C{d:.3f}\n" for i, d in enumerate(tools)) + "%\n" + "".join(
        f"T{i + 1}\n" + "".join(f"X{x:.3f}Y{y:.3f}\n" for x, y, e in holes if e == d) for i, d in enumerate(tools)) + "M30\n"


def test_a_hole_a_twentieth_of_a_millimeter_wider_is_one_area(count):
    got = count(drill((10, -10, 0.3), (50, -50, 0.3)), drill((10, -10, 0.35), (50, -50, 0.3)), ext="drl")
    assert got == {"count": 1, "boxes": [[9.825, 9.825, 0.35, 0.35]]}  # KiCad's frame: y down
    assert count(drill((10, -10, 0.3)), drill((10, -10, 0.3)), ext="drl") == {"count": 0, "boxes": []}


def test_places_close_together_are_one(count):
    assert count("", flash(0, 0) + flash(2.4, 0) + flash(30, 0))["count"] == 2  # 1.4 mm between the first two
    assert count("", flash(0, 0) + flash(2.6, 0))["count"] == 2
    # a chain in any order
    assert count("", "".join(flash(x, 0) for x in (0, 4.8, 2.4, 7.2)))["count"] == 1


def test_a_pad_has_its_size_and_a_macro_its_own(count):
    assert count("", flash(10, -10))["boxes"] == [[9.5, 9.7, 1.0, 0.6]]
    assert count("", flash(10, -10, 12))["boxes"] == [[9.6, 9.6, 0.8, 0.8]]
    assert count(flash(10, -10), flash(10, -10), origin=(5, 5)) == {"count": 0, "boxes": []}


def test_a_track_in_two_pieces_draws_the_same(count):
    whole, halves = line(0, 0, 20, 0), line(0, 0, 8, 0) + line(20, 0, 8, 0)
    assert count(whole, halves)["count"] == 0
    assert count(line(0, 0, 20, 20), line(0, 0, 5, 5) + line(5, 5, 20, 20))["count"] == 0
    # longer by a piece: only the piece
    assert count(whole, halves + line(20, 0, 23, 0))["boxes"] == [[19.9, -0.1, 3.2, 0.2]]
    # another width is another track
    assert count(line(0, 0, 20, 0), line(0, 0, 20, 0, 11))["count"] == 1


SQUARE = [(0, 0), (40, 0), (40, 40), (0, 40)]


def test_copper_under_a_plane_that_is_in_both_does_not_count(count):
    plane = region(*SQUARE)
    assert count(plane + line(5, 5, 20, 5), plane)["count"] == 0
    assert count(plane + line(30, 5, 50, 5), plane)["count"] == 1  # it comes out of it
    assert count(line(5, 5, 20, 5), plane + line(5, 5, 20, 5))["count"] == 1  # the plane itself is new
    assert count(plane + line(5, 5, 20, 5), line(5, 5, 20, 5) + region((0, 0), (40, 0), (40, 40), (0, 41)))["count"] == 1


def test_a_refill_nobody_can_see_is_left_out_and_others_are_not(count):
    before, after = region(*SQUARE), region((0, 0), (40.008, 0), (40, 40), (0, 40))
    other = region((60, 0), (70, 0), (70, 10), (60, 10)), region((60, 0), (70.008, 0), (70, 10), (60, 10))
    assert count(before, after)["count"] == 1
    skip = {areas.edge_key(p, q) for r in (SQUARE, [(0, 0), (40.008, 0), (40, 40), (0, 40)]) for p, q in zip(r, r[1:] + r[:1])}
    assert count(before, after, skip)["count"] == 0
    assert count(before + other[0], after + other[1], skip)["boxes"] == [[60, -10, 10.008, 10]]


def test_what_cannot_be_counted_is_not_guessed(count, monkeypatch):
    assert count("M48\n%\nT1\nX100Y100\nM30\n", "M48\n%\nT1\nX100Y200\nM30\n", ext="drl") is None  # no decimal point: which unit?
    monkeypatch.setattr(areas, "MAX_OBJECTS", 3)
    assert count("", "".join(flash(5 * i, 0) for i in range(4))) is None


def test_the_edge_of_a_large_refilled_zone_is_counted(count, monkeypatch):
    """Thousands of short edges: joined where they lie together, with the same result as one by one."""
    import math
    def zone(r):  # a comb of arcs in short pieces, in two places 30 mm apart
        ring = [(r * math.cos(k / 400 * math.pi), r * math.sin(k / 400 * math.pi)) for k in range(800)]
        return region(*ring) + region(*((x + 30, y) for x, y in ring))
    few = count(zone(4), zone(4.05))
    monkeypatch.setattr(areas, "MAX_OBJECTS", 200)
    assert count(zone(4), zone(4.05)) == few and few["count"] == 2 and few["boxes"][0] == [-4.05, -4.05, 8.1, 8.1]


def test_more_boxes_than_shown_are_still_counted(count, monkeypatch):
    monkeypatch.setattr(areas, "MAX_BOXES", 2)
    got = count("", "".join(flash(5 * i, 0) for i in range(5)))
    assert got["count"] == 5 and len(got["boxes"]) == 2


def test_a_large_fill_is_read_once_not_once_for_each_edge(count):
    """Hashing its outline for every edge took minutes on a real board."""
    ring = [(round(20 + 19 * math.cos(i / 15000), 6), round(20 + 19 * math.sin(i / 15000), 6)) for i in range(90000)]
    start = time.process_time()
    assert count(region(*ring, ring[0]), region(*ring[:50], (45, 20), *ring[51:], ring[0]))["count"] == 1
    assert time.process_time() - start < 30
