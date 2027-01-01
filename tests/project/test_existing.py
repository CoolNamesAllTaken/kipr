"""The one rule of kipr/project/existing.py: no finding that may be new or worse is called existing, and nothing that is the same is called new."""
import itertools
import json
import random
import re
import uuid
from collections import Counter
from pathlib import Path

import pytest
from boarddd.io.kicad.sexpr import parse

from kipr.project import diff_net, existing, sch
from kipr.project.names import net_in, plain_name

REPORTS = Path(__file__).with_name("reports")


def text(name):
    return (REPORTS / f"{name}.json").read_text(encoding="utf-8")


# --- a made-up project: a root with one file used by two sheets, and a board. What is wrong with it is known. ----------

A, B = "aaaaaaaa-0000-4000-8000-000000000001", "bbbbbbbb-0000-4000-8000-000000000001"
NAMES = {"": "/", A: "/left/", B: "/right/"}
LIMITS = {"clearance": "Clearance violation (netclass '{rule}' clearance {:.4f} mm; actual {:.4f} mm)",
          "track_width": "Track width (board setup constraints min width {:.4f} mm; actual {:.4f} mm)"}


class Version:
    """One version of the project: `nets` {id: name}, `refs` {id: reference}, `found` the findings."""

    def __init__(self, r):
        self.r = r
        # as the files write them; a report shows a / for {slash}
        self.nets = dict(enumerate(r.sample(["/N0", "/N1", "/DATA", "/DATA[3]", "/DATA[3]_X", "Net-(U9-P{slash}A3)", "Net-(U9-P{slash}A4)", "A B", "~{CS}{slash}EN"], 6)))
        self.refs = {(p, k): f"{'R' if p == '' else 'U'}{k + 1 + 10 * i}" for i, p in enumerate(("", A, B)) for k in range(4)}
        self.extra = {n: 0 for n in self.nets}  # tracks that were added to a net
        self.shift, self.wired = 0.0, 0
        self.found = []

    def copy(self):
        v = Version(self.r)
        v.nets, v.refs, v.extra, v.shift, v.wired = dict(self.nets), dict(self.refs), dict(self.extra), self.shift, self.wired
        v.found = [dict(f) for f in self.found]
        return v

    # the files

    def sheets(self):
        def symbol(k, inst):
            paths = "".join(f'(path "/r{"/" + p if p else ""}" (reference "{self.refs[p, k]}") (unit 1))' for p in inst)
            return f'(symbol (lib_id "x:y") (at {k} 0 0) (unit 1) (uuid "{uid("sym", bool(inst[0]), k)}") (property "Reference" "{self.refs[inst[0], k]}" (at 0 0 0)) ' \
                   f'(pin "1" (uuid "{uid("pin", bool(inst[0]), k)}")) (instances (project "x" {paths})))'
        wires = "".join(f'(wire (pts (xy 0 {k}) (xy 5 {k})) (uuid "{uid("wire", k)}"))' for k in range(3))
        root = '(kicad_sch (version 20250114) (uuid "r")' + "".join(symbol(k, [""]) for k in range(4)) + "".join(
            f'(sheet (at 0 0) (size 9 9) (uuid "{u}") (property "Sheetname" "{NAMES[u][1:-1]}") (property "Sheetfile" "c.kicad_sch") (pin "P" input (at 0 0 0) (uuid "{u[:-1]}2")))' for u in (A, B)) + ")"
        child = '(kicad_sch (version 20250114) (uuid "c")' + "".join(symbol(k, [A, B]) for k in range(4)) + wires + ")"
        return sch.load_hierarchy({"r.kicad_sch": root, "c.kicad_sch": child}.get, "r.kicad_sch", "x").sheets

    def netlist(self):
        comps = "".join(f'(comp (ref "{ref}") (sheetpath (names "/") (tstamps "/{p}")) (tstamps "{uid("sym", bool(p), k)}"))' for (p, k), ref in self.refs.items())
        nodes = {n: [] for n in self.nets}
        for i, key in enumerate(self.refs):
            nodes[(i + (self.wired if i == 0 else 0)) % len(nodes)].append(self.refs[key])
        return f'(export (components {comps}) (nets ' + "".join(
            f'(net (code "{n}") (name "{self.nets[n]}")' + "".join(f'(node (ref "{x}") (pin "1") (pintype "input"))' for x in nodes[n]) + ")" for n in nodes) + "))"

    def board(self):
        s = self.shift
        parts = "".join(f'(footprint "l:f" (layer "F.Cu") (uuid "{uid("fp", k)}") (at {10 * k + s} {s}) (property "Reference" "{self.refs["", k]}") ' + "".join(
            f'(pad "{n}" smd rect (at {n} 0) (size 0.5 0.5) (layers "F.Cu") (net "{self.nets[n]}") (uuid "{uid("pad", k, n)}"))' for n in self.nets) + ")" for k in range(4))
        tracks = "".join(f'(segment (start {n + s} {5 + s}) (end {n + s} {9 + s + i}) (width 0.2) (layer "F.Cu") (net "{self.nets[n]}") (uuid "{uid("seg", n, i)}"))'
                         for n in self.nets for i in range(1 + self.extra[n]))
        edge = "".join(f'(gr_line (start {a + s} {b + s}) (end {c + s} {d + s}) (layer "Edge.Cuts") (uuid "{uid("edge", a, b)}"))'
                       for a, b, c, d in ((0, 0, 50, 0), (50, 0, 50, 50), (50, 50, 0, 50), (0, 50, 0, 0)))
        zones = "".join(f'(zone (net "{self.nets[n]}") (layer "F.Cu") (uuid "{uid("zone", n)}"))' for n in self.nets)
        return f"(kicad_pcb (version 20250114) {parts}{tracks}{edge}{zones})"

    # the reports, in KiCad's words and in any order

    def shown(self, net):
        return self.nets[net].replace("{slash}", "/")

    def drc(self):
        out = {"violations": [], "unconnected_items": []}
        for f in self.found:
            if f["kind"] in ("pin", "wire"):
                continue
            if f["kind"] == "gap":
                n, pads = f["net"], self.r.sample(range(4), 2)
                f["pick"] = tuple(sorted(pads))
                items = [(f"Pad {n} [{self.shown(n)}] of {self.refs['', k]} on F.Cu", uid("pad", k, n), (10 * k + n + self.shift, self.shift)) for k in pads]
                out["unconnected_items"].append(row(f, "unconnected_items", "Missing connection between items", items))
                continue
            net = f["net"]
            at = [(x + self.shift + f["moved"], y + self.shift) for x, y in ((net, 5), (30, 5))]
            track = (f"Track [{self.shown(net)}] on F.Cu, length {self.r.random():.4f} mm", uid("seg", net, f["n"]), at[0])
            if f["kind"] == "short":
                other = f["other"]
                items = [track, (f"Pad {other} [{self.shown(other)}] of {self.refs['', 0]} on F.Cu", uid("pad", 0, other), at[1])]
                out["violations"].append(row(f, "shorting_items", f"Items shorting two nets (nets {self.shown(net)} and {self.shown(other)})", items))
            elif f["kind"] == "edge":
                side = f["pick"] = self.r.choice(((0, 0), (50, 0), (50, 50), (0, 50)))
                out["violations"].append(row(f, "copper_edge_clearance", "Board edge clearance violation", [
                    ("Segment on Edge.Cuts", uid("edge", *side), side), (f"Zone [{self.shown(net)}] on F.Cu, priority 0", uid("zone", net), at[0])]))
            else:
                items = [track] if f["kind"] == "track_width" else [track, (f"Footprint {self.refs['', f['part']]}", uid("fp", f["part"]), at[1])]
                self.r.shuffle(items)
                out["violations"].append(row(f, f["kind"], LIMITS[f["kind"]].format(f["limit"], f["actual"], rule=f["rule"]), items))
        for rows in out.values():
            self.r.shuffle(rows)
        return json.dumps(out)

    def erc(self):
        said = {p: [] for p in NAMES}
        for f in self.found:
            if f["kind"] == "pin":
                p = f["place"]
                rows = row(f, "pin_not_driven", "Input pin not driven", [(f"Symbol {self.refs[p, f['k']]} Pin 1 [P, Input, Line]", uid("pin", bool(p), f["k"]), (1, 1))])
                said[p if f["named"] else ""].append(rows)
            elif f["kind"] == "wire":  # KiCad does not say on which of the two sheets
                said[""].append(row(f, "wire_dangling", "Wire is dangling", [("Horizontal Wire, length 5.00 mm", uid("wire", f["k"]), (0, f["k"]))]))
        for rows in said.values():
            self.r.shuffle(rows)
        return json.dumps({"sheets": [{"path": NAMES[p], "violations": rows} for p, rows in said.items()]})


def uid(*what):
    return str(uuid.uuid5(uuid.NAMESPACE_OID, repr(what)))


def row(f, kind, description, items):
    return {"type": kind, "severity": f["severity"], "description": description, "excluded": f["id"],
            "items": [{"description": t, "uuid": u, "pos": {"x": x, "y": y}} for t, u, (x, y) in items]}


def start(r):
    v, ids = Version(r), itertools.count()
    severity = lambda: r.choice(("error", "warning", "info", "exclusion"))  # noqa: E731
    for n in v.nets:
        for kind in ("clearance", "track_width", "short", "edge", "gap"):
            if r.random() < .5:
                f = {"kind": kind, "net": n, "n": 0, "severity": severity(), "moved": 0.0, "limit": 0.2, "actual": r.choice((0.05, 0.1, 0.15)), "part": r.randrange(4), "rule": "Default 0.3"}
                f["other"] = r.choice([m for m in v.nets if m != n])
                v.found += [{**f, "id": next(ids)} for _ in range(r.randint(1, 3) if kind == "gap" else 1)]
    for p, k in v.refs:
        if r.random() < .4:
            v.found.append({"kind": "pin", "place": p, "k": k, "severity": severity(), "named": p != "" and r.random() < .5, "id": next(ids)})
    for k in range(3):
        if r.random() < .5:
            v.found.append({"kind": "wire", "k": k, "severity": severity(), "id": next(ids)})
    return v, ids


def harmless(v):
    """Nothing is wrong that was not wrong before."""
    v.shift = v.r.choice((0.0, 25.4))
    if v.r.random() < .5:  # the nets renamed, some get a name that another one had
        names = list(v.nets.values())
        v.r.shuffle(names)
        v.nets = {n: x + v.r.choice(("", "_Y")) for n, x in zip(v.nets, names)}
    if v.r.random() < .5:  # annotated again
        refs = list(v.refs.values())
        v.r.shuffle(refs)
        v.refs = {k: f"{x}0" for k, x in zip(v.refs, refs)} if v.r.random() < .5 else dict(zip(v.refs, refs))
    for f in v.found:
        f["moved"] = f.get("moved", 0.0) + v.r.choice((0.0, 0.0, 40.0))
        f["named"] = f.get("named") and v.r.random() < .8


def change(v, ids):
    """A pull request: returns {id: must it be new} of head's findings."""
    r, want = v.r, {}
    have = {(f["kind"], f.get("net"), f.get("place"), f.get("k")) for f in v.found}
    limits = {k: r.choice((0.2, 0.2, 0.12, 0.3)) for k in LIMITS}
    v.wired = r.choice((0, 0, 1))
    for n in v.nets:
        v.extra[n] = r.choice((0, 0, 0, 1))
    left = []
    for f in v.found:
        new = False
        if r.random() < .15:
            continue  # cured
        if r.random() < .2:
            s = r.choice(existing.SEVERITIES)
            new |= existing.SEVERITIES.index(s) < existing.SEVERITIES.index(f["severity"])
            f["severity"] = s
        if f["kind"] in LIMITS:
            b, lb, lh = f["actual"], f["limit"], limits[f["kind"]]
            h = r.choice((b, b, b * .5, b * 1.1, lh - .005))
            if h >= lh:
                continue  # within the limit now
            new |= lb - h > lb - b + 1e-9 or lh - h > lh - b + 1e-9 or lh - h > lb - b + 1e-9
            f["actual"], f["limit"] = h, lh
            if f["kind"] == "clearance" and r.random() < .1:
                f["rule"], new = "HV", True  # another rule
        if f["kind"] == "pin" and f["place"] and r.random() < .3:  # cured on this sheet, born on the other one
            other = B if f["place"] == A else A
            if not any(g["kind"] == "pin" and (g["place"], g["k"]) == (other, f["k"]) for g in v.found):
                f["place"], new = other, True
        if f["kind"] == "wire" and v.wired:
            new = None  # on which sheet it is isn't known, and the circuit is another one: it has to be called new
        if f["kind"] in ("gap", "edge") and v.extra[f["net"]]:
            new = None
        want[f["id"]] = new
        left.append(f)
    fresh, _ids = start(r)
    for f in fresh.found:  # born
        if r.random() < .3 and (f["kind"], f.get("net"), f.get("place"), f.get("k")) not in have | {(f["kind"], f.get("net"), f.get("place"), f.get("k")) for f in left}:
            f["id"] = next(ids)
            if f["kind"] in LIMITS:
                f["limit"] = limits[f["kind"]]
                f["actual"] = min(f["actual"], f["limit"] - .01)
            want[f["id"]] = True
            left.append(f)
    v.found = left
    return want


def compared(base, head):
    """{id: the finding of head as check_delta has it, with `state`}, and the number of fixed ones."""
    got, fixed = {}, 0
    for kind in ("drc", "erc"):
        sides = []
        for v in (base, head):
            raw = v.drc() if kind == "drc" else v.erc()
            vs = diff_net.parse_report(raw, kind)
            rows = [x for k in ("violations", "unconnected_items") for x in json.loads(raw).get(k, [])] if kind == "drc" else [x for s in json.loads(raw)["sheets"] for x in s["violations"]]
            for x, y in zip(vs, rows):
                x["id"] = y["excluded"]
            if kind == "erc":
                diff_net.locate_erc(vs, v.sheets())
            sides.append(vs)
        ids = [set(re.findall(r'\(uuid "([^"]+)"', v.board())) if kind == "drc" else set(diff_net.sheet_uuids(v.sheets())) for v in (base, head)]
        d = diff_net.check_delta(*sides, base_ids=ids[0], head_ids=ids[1],
                                 boards=lambda: tuple(existing.Board(parse(v.board())) for v in (base, head)),
                                 circuits=lambda: tuple(existing.circuit(v.sheets(), v.netlist()) for v in (base, head)))
        assert len(d["new"]) + len(d["existing"]) == d["head_count"] == len(sides[1])
        assert not any(k[0] == "_" for x in d["new"] + d["existing"] + d["fixed"] for k in x)
        for state in ("new", "existing"):
            got.update({x["id"]: {**x, "state": state} for x in d[state]})
        fixed += len(d["fixed"])
    return got, fixed


@pytest.mark.parametrize("seed", range(6))
def test_random_changes_hide_nothing(seed):
    """Limits, severities, sheets used twice, renamed nets and parts, KiCad's choice of a partner and the order of the report vary at once."""
    planted = known = 0
    for n in range(60):
        r = random.Random(1000 * seed + n)
        base, ids = start(r)
        head = base.copy()
        harmless(head)
        want = change(head, ids)
        got, _fixed = compared(base, head)
        gaps, picks = {}, [(f["id"], f["pick"]) for f in base.found if f["kind"] == "edge"]
        for f in head.found:
            new, x = want[f["id"]], got[f["id"]]
            if f["kind"] == "gap":  # which gap is which only their number tells
                gaps.setdefault(f["net"], []).append((new, x["state"] == "new"))
            elif new or (new is None and (f["kind"] == "wire" or (f["id"], f["pick"]) not in picks)):
                assert x["state"] == "new", (seed, n, f, x)
                planted += 1
            elif new is False:
                assert x["state"] == "existing", (seed, n, f, x)
                known += 1
        for net, rows in gaps.items():
            if all(new is False for new, _got in rows):
                assert not any(got for _new, got in rows), (seed, n, net)
            else:
                assert sum(got for _new, got in rows) >= sum(new is True for new, _got in rows), (seed, n, net, rows)
            if head.extra[net]:  # its copper was changed: only a connection between the same two items is the same one
                had, now = (Counter(f["pick"] for f in v.found if (f["kind"], f.get("net")) == ("gap", net)) for v in (base, head))
                assert sum(not got for _new, got in rows) <= (had & now).total(), (seed, n, net, rows)
    assert planted > 300 and known > 300


@pytest.mark.parametrize("seed", range(4))
def test_an_unchanged_project_has_nothing_new(seed):
    """Moved, annotated again, nets renamed, KiCad's choices and order another one: 0 new, 0 fixed."""
    for n in range(50):
        r = random.Random(5000 * seed + n)
        base, _ids = start(r)
        head = base.copy()
        harmless(head)
        got, fixed = compared(base, head)
        assert not fixed and [x for x in got.values() if x["state"] == "new"] == [], (seed, n)


# --- the second review's cases ---------------------------------------------------------------------------


def _twice():
    """The sheets of the project behind reports/twice.*: child.kicad_sch used by a and b, U1 on a, U2 on b."""
    a, b, u = "20000000-0000-4000-8000-00000000000a", "20000000-0000-4000-8000-00000000000b", "30000000-0000-4000-8000-{:012d}"
    root = '(kicad_sch (version 20250114) (uuid "r")' + "".join(f'(symbol (lib_id "t:x") (at 0 0 0) (uuid "{u.format(k)}"))' for k in (21, 31)) + "".join(
        f'(sheet (at 0 0) (size 9 9) (uuid "{x}") (property "Sheetname" "{n}") (property "Sheetfile" "c.kicad_sch"))' for x, n in ((a, "a"), (b, "b"))) + ")"
    child = f'(kicad_sch (version 20250114) (uuid "c") (symbol (lib_id "t:IN") (at 0 0 0) (unit 1) (uuid "{u.format(1)}") (pin "1" (uuid "{u.format(51)}")) ' \
            f'(instances (project "x" (path "/r/{a}" (reference "U1") (unit 1)) (path "/r/{b}" (reference "U2") (unit 1))))))'
    return sch.load_hierarchy({"r.kicad_sch": root, "c.kicad_sch": child}.get, "r.kicad_sch", "x").sheets


@pytest.mark.parametrize("under_root", [False, True])
@pytest.mark.parametrize("turned", [False, True])
def test_real_report_a_new_error_on_the_other_copy_of_a_sheet(under_root, turned):
    """U1's input on sheet a is cured, U2's on sheet b is undriven now: the same uuids, and not the same finding."""
    sides = []
    for name in ("twice.base", "twice.head"):
        raw = json.loads(text(name))
        if under_root:  # KiCad lists many kinds of findings there, whatever sheet they are on
            for s in raw["sheets"]:
                s["path"] = "/"
        vs = diff_net.parse_report(json.dumps(raw), "erc")
        sides.append(vs[::-1] if turned else vs)
    both = sides[1] + [dict(v) for v in sides[0] if v["type"] == "pin_not_driven"]
    for vs in (*sides, both):
        diff_net.locate_erc(vs, _twice())
    d = diff_net.check_delta(*sides)
    assert [(v["items"][0][:9], v["sheet_id"]) for v in d["new"]] == [("Symbol U2", "root/b")] and "was" not in d["new"][0]
    assert [(v["items"][0][:9], v["sheet_id"]) for v in d["fixed"]] == [("Symbol U1", "root/a")] and len(d["existing"]) == 3
    d = diff_net.check_delta(sides[0], both)  # both copies now: the new one is named, in any order
    assert [v["sheet_id"] for v in d["new"]] == ["root/b"] and not d["fixed"]


def test_real_report_a_narrower_track_under_a_looser_limit():
    """0.10 -> 0.05 mm while the minimum goes from 0.20 to 0.12 mm: nearer to its limit, and still worse."""
    d = diff_net.check_delta(diff_net.parse_report(text("looser.base"), "drc"), diff_net.parse_report(text("looser.head"), "drc"))
    assert [(v["type"], v["why"]) for v in d["new"]] == [("track_width", "worse")] and "min width 0.2000 mm; actual 0.1000 mm" in d["new"][0]["was"]


@pytest.mark.parametrize("base, head, same", [
    ((.10, .20), (.10, .20), True), ((.10, .20), (.05, .20), False), ((.10, .20), (.05, .12), False), ((.10, .20), (.10, .12), True),
    ((.10, .20), (.11, .30), False), ((.10, .12), (.10, .20), False), ((.10, .20), (.15, .20), True), ((.30, .25), (.35, .25), False),
    ((.30, .25), (.28, .25), True), ((.10, .20), (.25, .20), False), ((.10, .20), (.35, .20), False), ((.19, .20), (.11, .10), False)])
def test_no_further_from_either_limit(base, head, same):
    assert existing.no_further(*base, *head) is same


def one(items, description="d", uuids=("u", "w"), **kw):
    return {"severity": "error", "type": "t", "description": description, "items": list(items), "uuids": list(uuids), "pos_mm": [1.0, 2.0],
            "sheet": None, "category": "violation", **kw}


def test_only_a_rename_is_not_worse():
    """A text that names a net or a part: the same one when the files say that only its name changed, else "changed"."""
    b = one(("Track [/A] on F.Cu, length 1 mm", "Pad 1 [GND] of R1 on F.Cu"), "Items shorting two nets (nets /A and GND) of R1")
    h = one(("Track [/A2] on F.Cu, length 1 mm", "Pad 1 [GND] of R7 on F.Cu"), "Items shorting two nets (nets /A2 and GND) of R7")
    board = lambda ref, net, pad: existing.Board(parse(  # noqa: E731
        f'(kicad_pcb (footprint "f" (uuid "f") (at 0 0) (property "Reference" "{ref}") (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "{net}") (uuid "{pad}"))))'))
    d = diff_net.check_delta([b], [h], boards=lambda: (board("R1", "/A", "p"), board("R7", "/A2", "p")))
    assert not d["new"] and len(d["existing"]) == 1
    for boards in (None, lambda: (board("R1", "/A", "p"), board("R7", "/A2", "q"))):  # another pad: it may be another net
        d = diff_net.check_delta([b], [h], boards=boards)
        assert [(v["why"], v["was"]) for v in d["new"]] == [("changed", b["description"])]


def test_a_severity_nobody_knows_is_not_taken_for_a_lower_one():
    assert not existing.no_worse_severity("error", "fatal") and not existing.no_worse_severity("fatal", "warning") and existing.no_worse_severity("fatal", "fatal")


def test_what_is_called_unsure_says_so():
    zone = lambda a: one(["Zone [GND] on F.Cu, priority 1"], f"Copper connection too narrow (minimum 0.3000 mm; actual {a} mm)", ["z"])  # noqa: E731
    d = diff_net.check_delta([zone("0.2000")], [zone("0.2500")])  # the neck that was wider now, or another one
    assert [(v["why"], v["was"]) for v in d["new"]] == [("unsure", "actual 0.2000 mm")]
    assert not diff_net.check_delta([zone("0.2000")], [zone("0.2000")])["new"]


# --- what is not known is never the same ------------------------------------------------------------------


def files(net, *, track=True, edge=True, uuid_="p", second=""):
    """A board with two pads of `net` (as the file writes it) and, in part, a track and an outline."""
    return existing.Board(parse('(kicad_pcb (footprint "f" (uuid "f") (at 0 0) (property "Reference" "R1")' + "".join(
        f'(pad "{k}" smd rect (at {k} 0) (size 1 1) (layers "F.Cu") (net "{net}") (uuid "{uuid_}{k}"))' for k in (1, 2)) + ")"
        + (f'(segment (start 0 5) (end 9 5) (width 0.2) (layer "F.Cu") (net "{net}") (uuid "s"))' if track else "") + second
        + ('(gr_line (start 0 0) (end 50 0) (layer "Edge.Cuts") (uuid "e"))' if edge else "") + ")"))


def gap(net, a="1", b="2"):
    return one((f"Pad {a} [{net}] of R1 on F.Cu", f"Pad {b} [{net}] of R1 on F.Cu"), "Missing connection between items", (f"x{a}", f"x{b}"), type="unconnected_items", category="unconnected")


def test_names_as_files_and_as_reports_have_them():
    for raw, want in (("Net-(U9-P{slash}A3)", "Net-(U9-P/A3)"), ("A{backslash}B{lt}{gt}{colon}{dblquote}{quote}{bar}{comma}{space}{dollar}{brace}", "A\\B<>:\"'|, ${"),
                      ("~{RESET}", "~{RESET}"), ("~{slash}", "~{slash}"), ("${slash}", "${slash}"), ("A{B}", "A{B}"), ("a{slash", "a{slash"), (None, ""), ("DATA[3]", "DATA[3]")):
        assert plain_name(raw) == want
    for item, want in (("Track [DATA[3]] on F.Cu, length 1.0 mm", "DATA[3]"), ("PTH pad 1 [A[0]] of U5", "A[0]"), ("Pad A1 [Net-(U9-P/A3)] of U9 on F.Cu", "Net-(U9-P/A3)"),
                       ("Zone [GND] on F.Cu and B.Cu, priority 1", "GND"), ("Via [] on F.Cu - B.Cu", None), ("Track [<no net>] on F.Cu", None), ("Footprint R1", None)):
        assert net_in(item) == want
    assert existing.owner("Pad 1 [x of R9 on y] of R1 on F.Cu") == "R1" and existing.owner("Symbol U1 Pin 1 [P, Input, Line]") == "U1"


@pytest.mark.parametrize("raw, shown", [("Net-(U9-P{slash}A3)", "Net-(U9-P/A3)"), ("DATA[3]", "DATA[3]")])
def test_a_new_missing_connection_of_a_net_with_an_odd_name(raw, shown):
    """The net's copper was changed: another missing connection is not the old one. Unchanged: it is."""
    more = f'(segment (start 0 7) (end 3 7) (width 0.2) (layer "F.Cu") (net "{raw}") (uuid "t"))'
    b, h = [gap(shown, "1", "2")], [gap(shown, "3", "4")]
    d = diff_net.check_delta(b, h, boards=lambda: (files(raw), files(raw, second=more)))
    assert [v["why"] for v in d["new"]] == ["unsure"] and "copper was changed" in d["new"][0]["was"]
    d = diff_net.check_delta(b, h, boards=lambda: (files(raw), files(raw)))
    assert not d["new"] and len(d["existing"]) == 1


@pytest.mark.parametrize("net, boards", [
    ("GONE", lambda: (files("N"), files("N"))), ("N", None), ("<no net>", lambda: (files(""), files(""))), ("", lambda: (files(""), files("")))])
def test_a_net_without_copper_is_not_unchanged(net, boards):
    d = diff_net.check_delta([gap(net, "1", "2")], [gap(net, "3", "4")], boards=boards)
    assert len(d["new"]) == 1 and not d["existing"]
    assert d["new"][0].get("was") in (None, "1 missing connection of this net, whose copper is not known")


@pytest.mark.parametrize("edge", [True, False])
def test_an_outline_that_is_not_known_is_not_unchanged(edge):
    v = lambda u: one(("Segment on Edge.Cuts", "Zone [N] on F.Cu, priority 0"), "Board edge clearance violation", (u, "z"), type="copper_edge_clearance")  # noqa: E731
    d = diff_net.check_delta([v("e1")], [v("e2")], boards=lambda: (files("N", edge=edge), files("N", edge=edge)))
    assert (len(d["new"]), len(d["existing"])) == ((0, 1) if edge else (1, 0))


@pytest.mark.parametrize("name, base, head", [
    ("no text of the finding", one(["Footprint R1"], "", ["u"]), one(["Footprint R1"], "", ["u"])),
    ("no kind", one(["Footprint R1"], uuids=["u"], type=""), one(["Footprint R1"], uuids=["u"], type="")),
    ("no items", one([], uuids=[]), one([], uuids=[])),
    ("an item without text", one([""], uuids=["u"]), one([""], uuids=["u"])),
    ("an item without a uuid, which one isn't said", one(["Track [A] on F.Cu, length 1 mm", "Segment on Edge.Cuts"], uuids=["u"]),
     one(["Track [A] on F.Cu, length 1 mm", "Segment on Edge.Cuts"], uuids=["u"], pos_mm=[9.0, 9.0])),
    ("no uuid and no position", one(["Track [A] on F.Cu"], uuids=[], pos_mm=None), one(["Track [A] on F.Cu"], uuids=[], pos_mm=None)),
    ("the sheet isn't said", one(["Horizontal Wire"], uuids=["u"], sheet="/"), one(["Horizontal Wire"], uuids=["u"], sheet="/")),
    ("no sheet is known", one(["Symbol U1 Pin 1"], uuids=["u"], sheet="/", _places=()), one(["Symbol U1 Pin 1"], uuids=["u"], sheet="/", _places=())),
    ("drawn again, the files' uuids aren't known", one(["Track [A] on F.Cu"], uuids=["u"]), one(["Track [A] on F.Cu"], uuids=["w"]))])
def test_two_that_are_not_known_are_not_the_same(name, base, head):
    d = diff_net.check_delta([base], [head])
    assert len(d["new"]) == 1 and not d["existing"], name


def test_boards_without_uuids_rename_nothing():
    """Two footprints, or pads, without a uuid are not one footprint, or net, with another name."""
    b, h = (existing.Board(parse(f'(kicad_pcb (footprint "f" (at 0 0) (property "Reference" "{ref}") (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "{net}"))))'))
            for ref, net in (("R1", "A"), ("R9", "B")))
    assert existing.renamed_nets(b.pads, h.pads) == {} == existing.renamed_parts(b.refs, h.refs)


def test_a_circuit_that_is_not_known_is_none():
    v = Version(random.Random(1))
    sheets, text = v.sheets(), v.netlist()
    assert existing.circuit(sheets, text).same == existing.circuit(sheets, text).same
    for bad in ("", "(export)", "(export (components) (nets))", text.replace('(pintype "input")', "", 1), text.replace('(pin "1")', "", 1), re.sub(r'\(tstamps "[^/"]+"\)', "(tstamps)", text, count=1)):
        assert existing.circuit(sheets, bad) is None
    assert existing.circuit([], text) is None


def test_sheets_without_a_uuid_are_not_told_apart():
    sheets = Version(random.Random(1)).sheets()
    for s in sheets[1:]:
        s.path = "/r/"
    vs = [one(["Symbol U11 Pin 1"], uuids=[uid("pin", True, 0)], sheet="/")]
    diff_net.locate_erc(vs, sheets)
    assert vs[0]["_places"] == ()


def test_a_renamed_net_leaves_a_longer_name_alone():
    board = lambda a, b: existing.Board(parse('(kicad_pcb (footprint "f" (uuid "f") (at 0 0) (property "Reference" "R1")' + "".join(  # noqa: E731
        f'(pad "{k}" smd rect (at {k} 0) (size 1 1) (layers "F.Cu") (net "{n}") (uuid "p{k}"))' for k, n in enumerate((a, b))) + "))"))
    b, h = (one(("Track [x] on F.Cu", "Pad 1 [y] of R1 on F.Cu"), f"Items shorting two nets (nets {n} and GND)") for n in ("DATA[3]", "BUS[3]"))
    d = diff_net.check_delta([b], [h], boards=lambda: (board("DATA", "DATA[3]"), board("BUS", "DATA[3]")))
    assert [v["why"] for v in d["new"]] == ["changed"]
