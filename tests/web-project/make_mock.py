#!/usr/bin/env python3
"""Write a synthetic, contract-conformant `kipr project` OUT directory for viewer/report tests.

    python3 tests/web-project/make_mock.py --out /tmp/kipr-mock [--site]

Five projects (docs/CONTRACT-project.md):
  demo_board      modified: 5 sheets (modified/added/removed/unchanged), 2-layer PCB with real
                  RS-274X gerbers + Excellon drills + per-layer SVGs, BOM, netlist, ERC/DRC deltas
  sensor_breakout added: head only (1 sheet, PCB)
  old_adapter     removed: base only (schematic only)
  demo_panel      modified panel of demo_board: no schematic, fiducial / mousebite / tab changes, DRC
  renumbered      the same board in base and head but for names: R1 and R2 swapped, C1 now C7, net /SDA now
                  /DATA; D1 on two footprints, and a track of a net no pad is on (/GUARD)
  stacked         four copper layers: /STEPS goes down through a blind, a buried and a blind via, /THROUGH through a
                  through via to In2.Cu, where head moves its end and drills the first blind via smaller; only head's
                  stackup is known; U9 has no 3D body
  planes          the same four layers full of planes: /RUN starts on top, goes on under two GND planes and ends on the
                  bottom under a +3V3 plane; /NEXT runs close beside it; GND has tracks of its own under its planes.
                  Head: /NEXT moved from In1.Cu to In2.Cu, /GONE on F.Cu is gone, a pad of R1 has no solder paste, R10
                  has another value
Everything is generated here from a small board model; nothing is copied from any real design.
--site also copies the viewer in (kipr.project.site) so the OUT can be opened directly.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
from kipr.project import areas, changelist, say  # noqa: E402

# ─── board model ───────────────────────────────────────────────────────────────────────────────
# KiCad frame, mm, y down. The board: 60 x 40 mm at (100, 70).
BOARD = (100.0, 70.0, 60.0, 40.0)


def soic8(ref, x, y, value="MCU", rot=0):
    pads = []
    for i in range(4):
        pads.append((x - 2.7, y - 1.905 + i * 1.27, 1.55, 0.6))
        pads.append((x + 2.7, y + 1.905 - i * 1.27, 1.55, 0.6))
    return {"ref": ref, "value": value, "fp": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "x": x, "y": y, "rot": rot,
            "side": "top", "pads": pads, "body": (x - 2.0, y - 2.5, 4.0, 5.0)}


def r0603(ref, x, y, value, side="top", fp="Resistor_SMD:R_0603_1608Metric"):
    return {"ref": ref, "value": value, "fp": fp, "x": x, "y": y, "rot": 0, "side": side,
            "pads": [(x - 0.8, y, 0.8, 0.95), (x + 0.8, y, 0.8, 0.95)], "body": (x - 1.45, y - 0.7, 2.9, 1.4)}


def header2(ref, x, y):
    return {"ref": ref, "value": "Conn_01x02", "fp": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
            "x": x, "y": y, "rot": 0, "side": "top", "tht": True,
            "pads": [(x, y, 1.7, 1.7), (x, y + 2.54, 1.7, 1.7)], "drills": [(x, y, 1.0), (x, y + 2.54, 1.0)],
            "body": (x - 1.3, y - 1.3, 2.6, 5.1)}


def board(side: str) -> dict:
    """base / head variants of the demo board."""
    head = side == "head"
    comps = [
        soic8("U1", 118.0 + (3.0 if head else 0.0), 85.0),
        r0603("R1", 130.0, 80.0, "10k"),
        r0603("R2", 130.0, 84.0, "4.7k" if head else "10k"),
        r0603("C1", 130.0, 88.0, "100n", fp="Capacitor_SMD:C_0603_1608Metric"),
        header2("J1", 106.0, 88.0),
        r0603("R10", 140.0, 100.0, "1k", side="bottom"),
    ]
    if head:
        comps.append(r0603("C2", 136.0, 92.0, "1u", fp="Capacitor_SMD:C_0603_1608Metric"))
    ux = 118.0 + (3.0 if head else 0.0)
    tracks_top = [
        [(106.0, 88.0), (112.0, 88.0), (ux - 2.7, 83.095)],
        [(ux + 2.7, 83.095), (129.2, 80.0)],
        [(ux + 2.7, 84.365), (129.2, 84.0)],
        [(131.0, 80.0), (134.0, 80.0), (134.0, 88.0), (130.8, 88.0)],
    ]
    nets_top = ["/VBUS", "/SDA", "/SCL", "/+3V3"]
    if head:
        tracks_top.append([(130.8, 88.0), (135.2, 92.0)])
        nets_top.append("/+3V3")
    else:
        tracks_top.append([(ux + 2.7, 85.635), (126.0, 86.0), (129.2, 88.0)])
        nets_top.append("/OLD")
    tracks_bottom = [[(106.0, 90.54), (106.0, 100.0), (139.2, 100.0)], [(140.8, 100.0), (150.0, 100.0), (150.0, 90.0)]]
    vias = [(150.0, 90.0)] + ([(126.0, 95.0)] if head else [])
    zone_bottom = [(145.0, 74.0), (157.0, 74.0), (157.0, 84.0), (145.0, 84.0)] if head else None
    npth = [(104.0, 74.0, 3.2), (156.0, 74.0, 3.2), (104.0, 106.0, 3.2), (156.0, 106.0, 3.2)]
    return {"side": side, "comps": comps, "tracks": {"top": tracks_top, "bottom": tracks_bottom}, "vias": vias,
            "zone": {"bottom": zone_bottom}, "npth": npth, "nets": {"top": nets_top, "bottom": ["GND", "/LED"]},
            "via_nets": ["/LED", "GND"], "zone_net": "GND"}


def renumbered_board(side: str) -> dict:
    """demo_board's base with other names in head; the drawing is the same, so every layer is "unchanged"."""
    b = board("base")
    b["comps"] += [r0603("D1", 112.0, 76.0, "LED"), r0603("D1", 145.0, 78.0, "LED")]
    next(c for c in b["comps"] if c["ref"] == "R2")["value"] = "22k"
    b["tracks"]["bottom"].append([(110.0, 74.0), (124.0, 74.0)])
    b["nets"]["bottom"].append("/GUARD")
    if side == "head":
        names = {"R1": "R2", "R2": "R1", "C1": "C7"}
        for c in b["comps"]:
            c["ref"] = names.get(c["ref"], c["ref"])
        b["nets"]["top"] = [{"/SDA": "/DATA"}.get(n, n) for n in b["nets"]["top"]]
    return b


def pad_net(b: dict, ref: str, i: int) -> str:
    """The net of a part's pad: the track that ends on it, else KiCad's name for an unconnected pin."""
    c = next(c for c in b["comps"] if c["ref"] == ref)
    x, y = c["pads"][i][:2]
    for side in ("top", "bottom"):
        for t, net in zip(b["tracks"][side], b["nets"][side]):
            if any(math.hypot(x - q[0], y - q[1]) < 0.3 for q in (t[0], t[-1])):
                return net
    return f"unconnected-({ref}-Pad{i + 1})"


# ─── gerber / excellon writers ─────────────────────────────────────────────────────────────────

class Gerber:
    """Minimal RS-274X in mm, 4.6 format. Input in KiCad frame; y is negated (KiCad's plot convention)."""

    def __init__(self, name):
        self.lines = ["G04 kipr mock gerber*", f"%TF.FileFunction,{name}*%", "%FSLAX46Y46*%", "%MOMM*%", "%LPD*%"]
        self.apertures = {}
        self.body = []

    @staticmethod
    def c(v):
        return str(int(round(v * 1e6)))

    def xy(self, x, y):
        return f"X{self.c(x)}Y{self.c(-y)}"

    def ap(self, shape, w, h=None):
        key = (shape, round(w, 4), round(h or w, 4))
        if key not in self.apertures:
            code = 10 + len(self.apertures)
            self.apertures[key] = code
            self.lines.append(f"%ADD{code}C,{w:.4f}*%" if shape == "C" else f"%ADD{code}R,{w:.4f}X{h:.4f}*%")
        return self.apertures[key]

    def use(self, code):
        self.body.append(f"D{code}*")

    def flash(self, shape, x, y, w, h=None):
        self.use(self.ap(shape, w, h))
        self.body.append(f"{self.xy(x, y)}D03*")

    def via(self, x, y, d):
        if "via" not in self.apertures:
            self.apertures["via"] = 10 + len(self.apertures)
            self.lines += ["%TA.AperFunction,ViaPad*%", f"%ADD{self.apertures['via']}C,{d:.4f}*%", "%TD*%"]
        self.use(self.apertures["via"])
        self.body.append(f"{self.xy(x, y)}D03*")

    def path(self, pts, width):
        self.use(self.ap("C", width))
        self.body.append(f"{self.xy(*pts[0])}D02*")
        for p in pts[1:]:
            self.body.append(f"{self.xy(*p)}D01*")

    def rect_outline(self, x, y, w, h, width):
        self.path([(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)], width)

    def region(self, pts):
        self.body.append("G36*")
        self.body += [f"{self.xy(*pts[0])}D02*", "G01*"]  # the mode on a line of its own, as KiCad writes it
        for p in pts[1:] + [pts[0]]:
            self.body.append(f"{self.xy(*p)}D01*")
        self.body.append("G37*")

    def attrs(self, *names):
        """Object attributes as KiCad writes them (Gerber X2): attrs("N,GND"), attrs("P,R1,1", "N,GND"), attrs() clears."""
        self.body.append("%TD*%")
        self.body += [f"%TO.{n}*%" for n in names]

    def text(self):
        return "\n".join(self.lines + self.body + ["M02*"]) + "\n"


def excellon(holes, plated):
    tools = sorted({round(d, 3) for (_, _, d) in holes})
    out = ["M48", f"; kipr mock {'PTH' if plated else 'NPTH'} drill", "FMAT,2", "METRIC"]
    out += [f"T{i + 1}C{d:.3f}" for i, d in enumerate(tools)]
    out += ["%", "G90", "G05"]
    for i, d in enumerate(tools):
        out.append(f"T{i + 1}")
        out += [f"X{x:.3f}Y{-y:.3f}" for (x, y, dd) in holes if round(dd, 3) == d]
    out.append("M30")
    return "\n".join(out) + "\n"


# ─── SVG writers ───────────────────────────────────────────────────────────────────────────────

PAGE = (297.0, 210.0)


def svg_doc(body, w=PAGE[0], h=PAGE[1]):
    return (f'<?xml version="1.0" standalone="no"?>\n<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
            f'width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}">\n{body}</svg>\n')


# A fab note on Dwgs.User 50 mm right of the board (KiCad users put notes beside the board, outside the
# outline): a frame and stroked "NOTE" glyphs; head adds a fourth line under the text.
NOTE_X, NOTE_Y = BOARD[0] + BOARD[2] + 50, BOARD[1] + 10


def note_strokes(side: str) -> list:
    x, y = NOTE_X, NOTE_Y
    s = [[(x, y), (x + 30, y), (x + 30, y + 14), (x, y + 14), (x, y)]]            # frame
    s += [[(x + 2, y + 10), (x + 2, y + 3), (x + 7, y + 10), (x + 7, y + 3)]]      # N
    s += [[(x + 9, y + 3), (x + 14, y + 3), (x + 14, y + 10), (x + 9, y + 10), (x + 9, y + 3)]]  # O
    s += [[(x + 16, y + 3), (x + 21, y + 3)], [(x + 18.5, y + 3), (x + 18.5, y + 10)]]          # T
    s += [[(x + 28, y + 3), (x + 23, y + 3), (x + 23, y + 10), (x + 28, y + 10)], [(x + 23, y + 6.5), (x + 27, y + 6.5)]]  # E
    if side == "head":
        s += [[(x + 2, y + 12), (x + 28, y + 12)]]
    return s


def note_extent(sides) -> list:
    return [NOTE_X, NOTE_Y, 30, 14]


def layer_svg(b: dict, layer: str, color: str) -> str:
    """Per-layer SVG in page mode: viewBox units = KiCad mm, like `kicad-cli pcb export svg`."""
    parts = []
    side = "top" if layer.startswith("F.") else "bottom"
    kind = layer.split(".")[1] if "." in layer else layer
    for c in b["comps"]:
        on_side = c["side"] == side or c.get("tht")
        if kind in ("Cu", "Mask", "Paste") and on_side:
            if kind == "Paste" and c.get("tht"):
                continue
            grow = 0.1 if kind == "Mask" else 0.0
            for (x, y, w, h) in c["pads"]:
                parts.append(f'<rect x="{x - w / 2 - grow:.4f}" y="{y - h / 2 - grow:.4f}" width="{w + 2 * grow:.4f}" height="{h + 2 * grow:.4f}" fill="{color}"/>')
        if kind == "SilkS" and c["side"] == side:
            x, y, w, h = c["body"]
            parts.append(f'<rect x="{x:.4f}" y="{y:.4f}" width="{w:.4f}" height="{h:.4f}" fill="none" stroke="{color}" stroke-width="0.15"/>')
    if kind == "Cu":
        for t in b["tracks"][side]:
            pts = " ".join(f"{x:.4f},{y:.4f}" for x, y in t)
            parts.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="0.25" stroke-linecap="round" stroke-linejoin="round"/>')
        for (x, y) in b["vias"]:
            parts.append(f'<circle cx="{x}" cy="{y}" r="0.4" fill="{color}"/>')
        z = b["zone"].get(side)
        if z:
            parts.append(f'<polygon points="{" ".join(f"{x},{y}" for x, y in z)}" fill="{color}" fill-opacity="0.8"/>')
    if layer == "Dwgs.User":
        for st in note_strokes(b["side"]):
            pts = " ".join(f"{x:.4f},{y:.4f}" for x, y in st)
            parts.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="0.6" stroke-linecap="round" stroke-linejoin="round"/>')
    if layer == "Edge.Cuts":
        x, y, w, h = BOARD
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="none" stroke="{color}" stroke-width="0.1"/>')
    return svg_doc("\n".join(parts) + "\n")


def layer_gerber(b: dict, layer: str) -> str:
    g = Gerber(layer.replace(".", "_"))
    side = "top" if layer.startswith("F.") else "bottom"
    kind = layer.split(".")[1] if "." in layer else layer
    if layer == "Edge.Cuts":
        g.rect_outline(*BOARD, 0.1)
        return g.text()
    if layer == "Dwgs.User":
        for st in note_strokes(b["side"]):
            g.path(st, 0.6)
        return g.text()
    for c in b["comps"]:
        on_side = c["side"] == side or c.get("tht")
        if kind in ("Cu", "Mask", "Paste") and on_side:
            if kind == "Paste" and c.get("tht"):
                continue
            grow = 0.1 if kind == "Mask" else 0.0
            for i, (x, y, w, h) in enumerate(c["pads"]):
                if kind == "Paste" and i in c.get("no_paste", []):
                    continue
                if kind == "Cu":
                    g.attrs(f"P,{c['ref']},{i + 1}", f"N,{pad_net(b, c['ref'], i)}")
                if c.get("tht"):
                    g.flash("C", x, y, w + 2 * grow)
                else:
                    g.flash("R", x, y, w + 2 * grow, h + 2 * grow)
        if kind == "SilkS" and c["side"] == side:
            g.rect_outline(*c["body"], 0.15)
    if kind == "Cu":
        for t, net in zip(b["tracks"][side], b["nets"][side]):
            g.attrs(f"N,{net}")
            g.path(t, 0.25)
        for (x, y), net in zip(b["vias"], b["via_nets"]):
            g.attrs(f"N,{net}")
            g.flash("C", x, y, 0.8)
        z = b["zone"].get(side)
        if z:
            g.attrs(f"N,{b['zone_net']}")
            g.region(z)
        g.attrs()
    if kind == "Mask":
        for (x, y) in b["vias"]:
            pass  # tented vias
        for (x, y, d) in b["npth"]:
            g.flash("C", x, y, d + 0.2)
    return g.text()


def drills(b: dict):
    pth = [(x, y, d) for c in b["comps"] for (x, y, d) in c.get("drills", [])] + [(x, y, 0.4) for (x, y) in b["vias"]]
    return excellon(pth, True), excellon(b["npth"], False)


LAYERS = [
    ("F.Cu", "copper", "top", "#C83434"), ("B.Cu", "copper", "bottom", "#4D7FC4"),
    ("F.Mask", "mask", "top", "#D864FF"), ("B.Mask", "mask", "bottom", "#02FFEE"),
    ("F.Paste", "paste", "top", "#B4A0A0"), ("F.SilkS", "silk", "top", "#F2EDA1"), ("B.SilkS", "silk", "bottom", "#E8B2A7"),
    ("Edge.Cuts", "outline", "none", "#D0D200"), ("Dwgs.User", "user", "none", "#C2C2C2"),
]


def write_pcb(out: Path, slug: str, sides: list[str], changed: set[str], board=board) -> dict:
    layers = []
    for (lid, kind, side, color) in LAYERS:
        entry = {"id": lid, "kind": kind, "side": side, "status": status_for(sides, lid in changed), "base": None, "head": None}
        for s in sides:
            b = board(s)
            d = out / "p" / slug / "pcb" / s
            d.mkdir(parents=True, exist_ok=True)
            fn = lid.replace(".", "_")
            (d / f"{fn}.gbr").write_text(layer_gerber(b, lid))
            (d / f"{fn}.svg").write_text(layer_svg(b, lid, color))
            entry[s] = {"gerber": f"p/{slug}/pcb/{s}/{fn}.gbr", "svg": f"p/{slug}/pcb/{s}/{fn}.svg"}
        if kind == "user":
            entry["extent_mm"] = note_extent(sides)
        layers.append(entry)
    for did, plated in (("PTH", True), ("NPTH", False)):
        entry = {"id": did, "kind": "drill", "side": "none", "status": status_for(sides, did in changed), "base": None, "head": None}
        for s in sides:
            pth, npth = drills(board(s))
            d = out / "p" / slug / "pcb" / s
            (d / f"{did}.drl").write_text(pth if plated else npth)
            entry[s] = {"gerber": f"p/{slug}/pcb/{s}/{did}.drl", "svg": None}
        layers.append(entry)
    return {
        "board": {"size_mm": [BOARD[2], BOARD[3]], "origin_mm": [BOARD[0], BOARD[1]], "gerber_origin_mm": [0, 0],
                  "thickness_mm": 1.6, "copper_layers": 2, "mask_color": "green", "silk_color": "white", "finish": "ENIG"},
        "layers": layers,
        "gbrjob": {"base": None, "head": None},
        "changes": [],
    }


def status_for(sides, changed):
    if sides == ["head"]:
        return "added"
    if sides == ["base"]:
        return "removed"
    return "modified" if changed else "unchanged"


sys.path.insert(0, str(ROOT))
from kipr.project.diff_sch import sheet_counts  # noqa: E402

# ─── schematic sheets ──────────────────────────────────────────────────────────────────────────

def sheet_svg(title: str, symbols: list[tuple], wires: list[list[tuple]], texts: list[tuple] = ()) -> str:
    """A4 sheet like `kicad-cli sch export svg`: drawing-sheet frame + title block + symbols."""
    w, h = PAGE
    p = [f'<rect x="10" y="10" width="{w - 20}" height="{h - 20}" fill="none" stroke="#840000" stroke-width="0.15"/>',
         f'<rect x="{w - 120}" y="{h - 40}" width="110" height="30" fill="none" stroke="#840000" stroke-width="0.15"/>',
         f'<text x="{w - 115}" y="{h - 28}" font-size="4" fill="#840000" font-family="sans-serif">{title}</text>',
         f'<text x="{w - 115}" y="{h - 18}" font-size="2.5" fill="#840000" font-family="sans-serif">kipr mock sheet</text>']
    for (ref, value, x, y) in symbols:
        p.append(f'<rect x="{x}" y="{y}" width="10" height="4" fill="#FFFFC2" stroke="#840000" stroke-width="0.25"/>')
        p.append(f'<text x="{x}" y="{y - 1.2}" font-size="2" fill="#006464" font-family="sans-serif">{ref}</text>')
        p.append(f'<text x="{x + 1}" y="{y + 7.2}" font-size="2" fill="#006464" font-family="sans-serif">{value}</text>')
    for wpts in wires:
        p.append(f'<polyline points="{" ".join(f"{a},{b}" for a, b in wpts)}" fill="none" stroke="#009600" stroke-width="0.25"/>')
    for (t, x, y) in texts:
        p.append(f'<text x="{x}" y="{y}" font-size="2.5" fill="#000084" font-family="sans-serif">{t}</text>')
    return svg_doc("\n".join(p) + "\n")


def sheets(side: str) -> dict:
    head = side == "head"
    mv = 20 if head else 0  # R3 / C3 block: moved, same connections (smart diff)
    root = sheet_svg("Root", [("U1", "MCU", 120 + (15 if head else 0), 80), ("R1", "10k", 60, 60), ("R2", "4.7k" if head else "10k", 60, 90),
                              ("R3", "1k", 160 + mv, 30), ("C3", "100n", 160 + mv, 50)],
                     [[(70, 62), (120 + (15 if head else 0), 82)], [(70, 92), (100, 92), (100, 84)],
                      [(165 + mv, 34), (165 + mv, 50)], [(170 + mv, 32), (215, 32), (215, 20)]])
    power = sheet_svg("Power", [("U2", "LDO", 100, 100), ("C1", "100n", 150, 100)],
                      [[(110, 102), (150, 102)]] + ([[(160, 102), (200, 102), (200, 130)]] if head else []),
                      [("+3V3", 200, 132)] if head else [])
    conn = sheet_svg("Connectors", [("J1", "Conn_01x02", 50, 50)], [[(60, 52), (90, 52)]])
    mount = sheet_svg("Mounting", [("H1", "MountingHole", 50 + (10 if head else 0), 50)], [[(60 + (10 if head else 0), 52), (90, 52)]])
    out = {"root": root, "power": power, "connectors": conn, "mounting": mount}
    if head:
        out["sensors"] = sheet_svg("Sensors", [("U5", "BME280", 80, 70), ("C2", "1u", 120, 70)], [[(90, 72), (120, 72)]])
    else:
        out["legacy"] = sheet_svg("Legacy", [("U9", "OLD", 80, 70)], [[(90, 72), (140, 72)]])
    return out


# ─── project records ───────────────────────────────────────────────────────────────────────────

# The nets of the sheets' wires, in the order sheets() draws them (base, head).
WIRE_NETS = {"root": ["/SDA", "/SCL", "Net-(C3-Pad1)", "/+3V3"], "power": ["/VBUS", "/+3V3"], "connectors": ["/VBUS"], "mounting": ["GND"],
             "sensors": ["/SDA"], "legacy": ["/OLD"]}


def write_find(out, slug, sides, meta, with_board=True):
    """The part and net index (docs/CONTRACT-project.md, "Find"), read back from the sheets' own drawing."""
    import re
    paths = {"base": None, "head": None}
    for s in sides:
        drawn = sheets(s)
        ids = [sid for sid, *_ in meta if sid.split("/")[-1] in drawn]
        parts, nets = {}, {}
        b = board(s)
        for c in b["comps"] if with_board else []:
            for i in range(len(c["pads"])):
                nets.setdefault(pad_net(b, c["ref"], i), {"pins": [], "at": []})["pins"].append(f"{c['ref']}.{i + 1}")
        for n, sid in enumerate(ids):
            svg, key = drawn[sid.split("/")[-1]], sid.split("/")[-1]
            boxes = re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="10" height="4"', svg)
            refs = re.findall(r'fill="#006464"[^>]*>([^<]+)</text>', svg)
            for i, (x, y) in enumerate(boxes):
                part = parts.setdefault(refs[2 * i], {"value": refs[2 * i + 1], "footprint": "", "at": []})
                part["at"].append([n, float(x), float(y), 10, 4])
            for i, pts in enumerate(re.findall(r'<polyline points="([^"]+)"', svg)):
                p = [tuple(float(v) for v in q.split(",")) for q in pts.split()]
                xs, ys = [q[0] for q in p], [q[1] for q in p]
                place = {"s": n, "box": [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)],
                         "wires": [v for q, r in zip(p, p[1:]) for v in (*q, *r)], "pins": [*p[0], *p[-1]]}
                nets.setdefault(WIRE_NETS[key][i], {"pins": [], "at": []})["at"].append(place)
        paths[s] = f"p/{slug}/find/{s}.json"
        (out / paths[s]).parent.mkdir(parents=True, exist_ok=True)
        (out / paths[s]).write_text(json.dumps({"sheets": ids, "parts": parts, "nets": nets}))
    return paths


def write_sheets(out, slug, sides, meta):
    result = []
    content = {s: sheets(s) for s in sides}
    for sid, title, file, page, status, changes in meta:
        entry = {"id": sid, "title": title, "file": file, "page": page, "status": status, "base": None, "head": None,
                 "size_mm": list(PAGE), "changes": changes, **sheet_counts(changes)}
        for s in sides:
            key = sid.split("/")[-1]
            if key in content[s]:
                d = out / "p" / slug / "sch" / s
                d.mkdir(parents=True, exist_ok=True)
                fn = sid.replace("/", "__") + ".svg"
                (d / fn).write_text(content[s][key])
                entry[s] = f"p/{slug}/sch/{s}/{fn}"
        result.append(entry)
    return {"sheets": result}


def demo_board(out: Path) -> dict:
    slug = "demo_board"
    sch = write_sheets(out, slug, ["base", "head"], [
        ("root", "Root", "demo_board.kicad_sch", "1", "modified", [
            {"kind": "symbol", "ref": "R2", "what": "value", "base": "10k", "head": "4.7k", "bbox_mm": [58.5, 87.5, 13, 11],
             "say": {"title": "R2", "is": [["", "10k DNP", "4.7k"], ["part number", "RC0603FR-0710KL", "RC0603FR-074K7L"], ["footprint", "R_0402", "R_0603"]],
                     "note": "RC0603FR-074K7L · C99782", "fields": [["MPN", "RC0603FR-0710KL", "RC0603FR-074K7L"], ["Datasheet", "", "https://example.com/r.pdf"]]}},
            {"kind": "symbol", "ref": "U1", "what": "moved", "base": [120, 80], "head": [135, 80], "bbox_mm": [118, 77.5, 29, 11]},
            {"kind": "wire", "what": "rerouted", "bbox_mm": [69, 61, 67, 22]},
            {"kind": "symbol", "ref": "R3", "what": "moved", "whats": ["moved"], "move_only": True, "detail": "moved (165, 32) -> (185, 32)",
             "bbox_mm": [159.5, 27.5, 31, 7], "base_bbox_mm": [159.5, 27.5, 11, 7], "head_bbox_mm": [179.5, 27.5, 11, 7]},
            {"kind": "symbol", "ref": "C3", "what": "moved", "whats": ["moved"], "move_only": True, "detail": "moved (165, 52) -> (185, 52)",
             "bbox_mm": [159.5, 47.5, 31, 10], "base_bbox_mm": [159.5, 47.5, 11, 10], "head_bbox_mm": [179.5, 47.5, 11, 10]},
            {"kind": "wire", "what": "rerouted", "move_only": True, "count": {"added": 2, "removed": 2},
             "detail": "+2 wire, -2 wire (same connections)", "bbox_mm": [164.5, 19.5, 51, 31]},
        ]),
        ("root/power", "Power", "power.kicad_sch", "2", "modified", [
            {"kind": "wire", "what": "added", "bbox_mm": [159, 101, 42, 30]},
            {"kind": "label", "ref": "+3V3", "what": "added", "bbox_mm": [199, 129.5, 8, 3.5]},
            {"kind": "text", "what": "edited", "base": "…rev A", "head": "…rev B", "bbox_mm": [20, 20, 60, 30],
             "say": {"title": "Text: Revision history", "lines": [["-", "Rev A: first board"], *(["+", f"Rev B: note {i}"] for i in range(1, 12))], "more_lines": 3}},
        ]),
        ("root/connectors", "Connectors", "connectors.kicad_sch", "3", "unchanged", []),
        ("root/sensors", "Sensors", "sensors.kicad_sch", "4", "added", [
            {"kind": "symbol", "ref": "U5", "what": "added", "bbox_mm": [78, 67, 14, 12]},
            {"kind": "symbol", "ref": "C2", "what": "added", "bbox_mm": [118, 67, 14, 12]},
        ]),
        ("root/legacy", "Legacy", "legacy.kicad_sch", "4", "removed", [
            {"kind": "symbol", "ref": "U9", "what": "removed", "bbox_mm": [78, 67, 14, 12]},
        ]),
        ("root/mounting", "Mounting", "mounting.kicad_sch", "5", "modified", [  # moved items only (smart diff)
            {"kind": "symbol", "ref": "H1", "what": "moved", "whats": ["moved"], "move_only": True, "detail": "moved (50, 50) -> (60, 50)",
             "bbox_mm": [49.5, 47.5, 21, 10], "base_bbox_mm": [49.5, 47.5, 11, 10], "head_bbox_mm": [59.5, 47.5, 11, 10]},
            {"kind": "wire", "what": "rerouted", "move_only": True, "count": {"added": 1, "removed": 1},
             "detail": "+1 wire, -1 wire (same connections)", "bbox_mm": [59.5, 51.5, 31, 1]},
        ]),
    ])
    pcb = write_pcb(out, slug, ["base", "head"], {"F.Cu", "B.Cu", "F.Mask", "F.Paste", "F.SilkS", "PTH", "Dwgs.User"})
    for side in ("base", "head"):
        write_glb(out / "p" / slug / "3d" / f"{side}.glb", board(side))
    pcb["changes"] = [
        {"kind": "footprint", "ref": "U1", "what": "moved", "layer": "F.Cu", "bbox_mm": [115.3, 82.2, 8.4, 5.6], "detail": "+3.00 mm x"},
        {"kind": "footprint", "ref": "C2", "what": "added", "layer": "F.Cu", "bbox_mm": [134.6, 91.3, 2.9, 1.4]},
        {"kind": "track", "what": "rerouted", "layer": "F.Cu", "bbox_mm": [120, 85, 12, 5], "detail": "net /SDA"},
        {"kind": "zone", "what": "added", "layer": "B.Cu", "bbox_mm": [145, 74, 12, 10], "detail": "GND pour"},
        {"kind": "via", "what": "added", "layer": "B.Cu", "bbox_mm": [125.6, 94.6, 0.8, 0.8]},
        {"kind": "footprint", "ref": "R2", "what": "value", "whats": ["value"], "layer": "F.Cu", "layers": ["F.Fab"], "bbox_mm": [128.5, 83.3, 3.0, 1.4], "detail": "value 10k -> 4.7k",
         "say": say.make("R2", [["", "10k DNP", "4.7k"]])},
        {"kind": "footprint", "what": "model_format", "whats": ["model_format"], "ref": "J1", "layer": "F.Cu", "layers": [],
         "bbox_mm": [138.7, 76.7, 2.6, 5.1], "minor": True, "detail": "3D model format .wrl -> .step"},
        {"kind": "footprint", "what": "model_format", "whats": ["model_format"], "ref": "C1", "layer": "F.Cu", "layers": [],
         "bbox_mm": [104.6, 86.3, 2.9, 1.4], "minor": True, "detail": "3D model format .wrl -> .step"},
    ]
    pcb["minor_groups"] = [{"what": "model_format", "detail": "3D model format .wrl -> .step", "count": 2, "refs": ["C1", "J1"]}]
    comps = []
    for ref, st, what in (("U1", "moved", ["position"]), ("R2", "changed", ["value"]), ("C2", "added", []),
                          ("R1", "unchanged", []), ("R10", "unchanged", []), ("C1", "minor", ["model_format"]), ("J1", "minor", ["model_format"])):
        def pos(side):
            if st == "added" and side == "base":
                return None
            c = next((c for c in board(side)["comps"] if c["ref"] == ref), None)
            return c and {"x": c["x"], "y": c["y"], "rot": c["rot"], "side": c["side"], "footprint": c["fp"], "value": c["value"], "model": None,
                          "bbox_mm": list(c["body"])}
        c = {"ref": ref, "status": "changed" if st == "minor" else st, "base": pos("base"), "head": pos("head"), "what": what}
        if st == "minor":
            c["minor"] = True
            c["base"] = c["base"] and {**c["base"], "model": f"${{KICAD6_3DMODEL_DIR}}/Mock.3dshapes/{ref}.wrl"}
            c["head"] = c["head"] and {**c["head"], "model": f"${{KICAD6_3DMODEL_DIR}}/Mock.3dshapes/{ref}.step"}
        comps.append(c)
    return {
        "slug": slug, "name": "demo_board", "path": "boards/demo_board", "status": "modified",
        "find": write_find(out, slug, ["base", "head"], [(s["id"],) for s in sch["sheets"]]),
        "summary": {"sheets_changed": 4, "sheets_moved": 1, "sch_moved": 5, "layers_changed": 6, "components": {"added": 1, "removed": 0, "moved": 1, "changed": 1, "minor": 2},
                    "nets_changed": 3, "erc": {"new": 1, "fixed": 1}, "drc": {"new": 2, "fixed": 1},
                    "grid": {"count": 2, "points": 5},
                    "impedance": {"rows": 3, "violations": 2, "length_out_mm": 44.0, "new_violations": 2, "stackup_shifts": 1, "width_changes": 1, "solver": "field"}},
        "schematic": sch, "pcb": pcb,
        "pcba3d": {"base": {"glb": f"p/{slug}/3d/base.glb"}, "head": {"glb": f"p/{slug}/3d/head.glb"}, "components": comps,
                   "models": {side: {"found": 3, "substituted": 0, "missing": 1, "unknown": 0, "substitutions": [],
                                     "missing_models": [{"path": "${MOCK_LIBS}/3d/<b>no_such_file.step", "refs": ["R1"], **extra}]}
                              for side, extra in (("base", {}), ("head", {"also_on_base": True}))}},
        "bom": {"rows": [
            {"key": "R2", "refs": ["R2"], "status": "changed",
             "base": {"value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric", "dnp": True, "mpn": "RC0603FR-0710KL", "supplier": "C98220",
                      "fields": {"MPN": "RC0603FR-0710KL", "LCSC": "C98220", "Tolerance": "5%"}},
             "head": {"value": "4.7k", "footprint": "Resistor_SMD:R_0603_1608Metric", "dnp": False, "mpn": "RC0603FR-074K7L", "supplier": "C99782",
                      "fields": {"MPN": "RC0603FR-074K7L", "LCSC": "C99782", "Tolerance": "1%"}},
             "what": ["value", "dnp", "fields", "fields_minor"], "fields_changed": {"significant": ["MPN", "LCSC"], "minor": ["Tolerance"]}},
            {"key": "C2", "refs": ["C2"], "status": "added", "base": None, "head": {"value": "1u", "footprint": "Capacitor_SMD:C_0603_1608Metric", "fields": {"MPN": "GRM188R61A105KA61D"}}, "what": []},
            {"key": "U9", "refs": ["U9"], "status": "removed", "base": {"value": "OLD", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "fields": {}}, "head": None, "what": []},
            {"key": "C1", "refs": ["C1"], "status": "changed", "minor": True, "what": ["fields_minor"],
             "fields_changed": {"significant": [], "minor": ["Standard Cost"]},
             "base": {"value": "100n", "footprint": "Capacitor_SMD:C_0603_1608Metric", "fields": {"MPN": "CL10B104", "Standard Cost": "0.01"}},
             "head": {"value": "100n", "footprint": "Capacitor_SMD:C_0603_1608Metric", "fields": {"MPN": "CL10B104", "Standard Cost": "0.02", "Sim.Library": ""}}},
            {"key": "R1", "refs": ["R1"], "status": "unchanged", "base": {"value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric", "fields": {"MPN": "RC0603FR-0710KL"}},
             "head": {"value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric", "fields": {"MPN": "RC0603FR-0710KL"}}, "what": []},
            {"key": "U1", "refs": ["U1"], "status": "unchanged", "base": {"value": "MCU", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "fields": {}},
             "head": {"value": "MCU", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "fields": {}}, "what": []},
        ]},
        "netlist": {"changes": [
            {"net": "/SDA", "status": "modified", "added": ["C2.1"], "removed": ["R2.2"], "renamed_from": None},
            {"net": "/+3V3", "status": "added", "added": ["U2.3", "C2.2"], "removed": [], "renamed_from": None},
            {"net": "/LEGACY_EN", "status": "removed", "added": [], "removed": ["U9.1"], "renamed_from": None},
            {"net": "/SCL", "status": "renamed", "added": [], "removed": [], "renamed_from": "/I2C_CLK"},
        ]},
        "checks": {
            "erc": {"base_count": 2, "head_count": 2, "compared": True,
                    "new": [{"severity": "warning", "type": "pin_not_connected", "description": "Pin not connected", "items": ["U5 pin 3 (SDO)"], "pos_mm": [85.0, 72.0], "sheet": "/", "sheet_id": "root/sensors", "sheet_ids": ["root/sensors", "root/connectors"]}],
                    "existing": [{"severity": "warning", "type": "pin_to_pin", "description": "Pins of type Output and Output are connected", "items": ["U2 pin 3"], "pos_mm": [180.0, 115.0], "sheet": "/Power/"}],
                    "fixed": [{"severity": "error", "type": "power_pin_not_driven", "description": "Input power pin not driven", "items": ["U9 pin 8"], "pos_mm": [80.0, 70.0], "sheet": "/Legacy/", "sheet_id": "root/legacy"}],
                    "report": {"base": None, "head": None}},
            "drc": {"base_count": 3, "head_count": 4, "compared": True,
                    "existing": [{"severity": "error", "type": "track_width", "description": "Track width (0.1 mm < 0.15 mm)", "items": ["Track [GND] on bottom_copper, length 9.4 mm"], "pos_mm": [106.0, 95.0], "base_pos_mm": [106.0, 65.0], "layer": "B.Cu", "side": "bottom"},
                                 {"severity": "warning", "type": "lib_footprint_issues", "description": "The library 'Mock' is not installed", "items": ["Footprint R10"], "pos_mm": [140.0, 100.0], "side": "bottom"}],
                    "new": [{"severity": "error", "type": "clearance", "description": "Clearance violation (0.15 mm < 0.2 mm)", "items": ["Track /SDA", "Pad C2.1"], "pos_mm": [135.3, 91.6],
                             "was": "warning, actual 0.18 mm", "base": {"severity": "warning", "description": "Clearance violation (0.18 mm < 0.2 mm)", "pos_mm": [135.3, 91.6]}},
                            {"severity": "warning", "type": "silk_overlap", "description": "Silkscreen overlap", "items": ["U1 silk", "PCB text 'SENSORS' on F.Silkscreen"], "pos_mm": [124.0, 84.0],
                             "font_dependent": ["Poppins"]}],
                    "fixed": [{"severity": "warning", "type": "track_dangling", "description": "Track has unconnected end", "items": ["Track /OLD"], "pos_mm": [126.0, 86.0]}],
                    "report": {"base": None, "head": None}},
            # schematic items off the 50 mil grid (kipr.project.grid): one symbol with its pins + a wire, one label
            "grid": {"grid_mil": 50.0, "grid_mm": 1.27, "tolerance_mm": 0.001, "mode": "changed", "checked": 41, "count": 2, "points": 5,
                     "sheets": [{"id": "root", "file": "boards/demo_board/demo_board.kicad_sch", "count": 1},
                                {"id": "root/power", "file": "boards/demo_board/power.kicad_sch", "count": 1}],
                     "items": [
                         {"kind": "symbol", "severity": "warning", "change": "moved", "ref": "U1", "text": "MCU", "sheet": "root", "sheets": ["root"],
                          "file": "boards/demo_board/demo_board.kicad_sch", "line": 412, "uuid": "5b0e6c1e-0000-4000-8000-000000000001",
                          "pos_mm": [135.5, 80.0], "bbox_mm": [133.5, 76.5, 14, 11], "off_count": 3,
                          "points": [{"name": "1", "pos_mm": [135.5, 82.0], "off_mm": [0.48, 0.06]}, {"name": "2", "pos_mm": [145.5, 82.0], "off_mm": [-0.13, 0.06]},
                                     {"name": "3", "pos_mm": [140.5, 76.0], "off_mm": [0.17, -0.2]}],
                          "related": [{"kind": "wire", "uuid": "5b0e6c1e-0000-4000-8000-000000000002", "line": 530, "text": None, "change": "moved", "off_count": 1}],
                          "detail": "3 of 3 pins off the 50 mil grid, e.g. pin 1 at (135.5, 82) (x +0.48 y +0.06 mm); also 1 wire attached"},
                         {"kind": "global_label", "severity": "warning", "change": "added", "ref": None, "text": "+3V3", "sheet": "root/power", "sheets": ["root/power"],
                          "file": "boards/demo_board/power.kicad_sch", "line": 88, "uuid": "5b0e6c1e-0000-4000-8000-000000000003",
                          "pos_mm": [200.0, 130.0], "bbox_mm": [198.73, 128.73, 2.54, 2.54], "off_count": 1,
                          "points": [{"name": "", "pos_mm": [200.0, 130.0], "off_mm": [-0.66, 0.54]}], "related": [],
                          "detail": "off the 50 mil grid at (200, 130) (x -0.66 y +0.54 mm)"},
                     ]},
            "impedance": mock_impedance(),
        },
        "fonts": {"faces": ["Poppins"], "missing": ["Poppins"], "warning": "Font 'Poppins' is not available in CI; …"},
        "errors": ["kicad-cli: STEP export skipped (mock)"],
    }


def mock_impedance():
    """checks.impedance: a passing CPWG class, a new diff-pair violation, an inner class moved by a stackup change."""
    def sd(cls, layer, nets, w, model, structure, params, z, tgt, gap=None, cg=None, notes=(), validity=(), zc=None,
           more=(), excluded=()):
        """One side; `more`: other (width, gap, length, Z) groups besides the main 41.2 mm one."""
        dev = round(100 * (z - tgt) / tgt, 2)
        segs = [{"width": w, "gap": gap, "length_mm": 41.2, "Z": z, "Zcommon": zc, "deviation_pct": dev,
                 "within": abs(dev) <= 10, "error_pct": 0.45, "error": None}]
        for mw, mg, ml, mz in more:
            md = round(100 * (mz - tgt) / tgt, 2)
            segs.append({"width": mw, "gap": mg, "length_mm": ml, "Z": mz, "Zcommon": None, "deviation_pct": md,
                         "within": abs(md) <= 10, "error_pct": 0.5, "error": None})
        ctl = round(sum(x["length_mm"] for x in segs), 3)
        out = round(sum(x["length_mm"] for x in segs if not x["within"]), 3)
        exc = [{"width": ew, "reason": er, "length_mm": el} for ew, er, el in excluded]
        return {"class": cls, "layer": layer, "nets": nets, "width": w,
                "widths": [{"width": x["width"], "length_mm": x["length_mm"]} for x in segs],
                "length_mm": ctl, "routed_mm": round(ctl + sum(x["length_mm"] for x in exc), 3), "gap": gap,
                "coplanar_gap": cg, "structure": structure, "model": model, "solver": "field", "params": params,
                "Z": z, "Zcommon": zc, "Z_closedform": round(z * 1.004, 3), "error_pct": max(x["error_pct"] for x in segs),
                "deviation_pct": dev, "worst_deviation_pct": max((x["deviation_pct"] for x in segs), key=abs),
                "within": out == 0, "length_out_mm": out, "segments": segs, "excluded": exc,
                "validity": list(validity), "notes": list(notes), "error": None,
                **({"gaps": [{"gap": gap, "length_mm": 38.0}]} if gap else {})}
    t = lambda kind, target, structure: {"kind": kind, "target": target, "tolerance_pct": 10.0, "tolerance_default": True,  # noqa: E731
                                         "common_mode": None, "structure": structure, "source": "name"}
    cp = dict(w=0.26, t=0.035, h=0.2104, er=4.4, gap=0.15)
    dp_b = dict(w=0.2, t=0.035, h=0.2104, er=4.4, s=0.15)
    dp_h = dict(w=0.15, t=0.035, h=0.2104, er=4.4, s=0.2)
    sl_b = dict(w=0.15, t=0.035, h1=0.2104, h2=0.4, er=4.53)
    sl_h = dict(w=0.15, t=0.035, h1=0.18, h2=0.4, er=4.53)
    return {
        "method": "field solver (boarddd.impedance tier 2, 2D quasi-static)", "solver": "field", "solver_note": None,
        "boarddd": "0.4.0", "tolerance_default_pct": 10.0, "rules": {"min_run_mm": 0.5, "launch_max_mm": 3.0},
        "field_solves": 7, "classes": ["DP_90_MS", "SE_50_CP", "SE_50_SL"],
        "stackup_changes": [{"layer": "dielectric 1", "field": "thickness", "base": 0.2104, "head": 0.18}],
        "count": {"rows": 3, "violations": 2, "length_out_mm": 44.0, "new_violations": 2, "stackup_shifts": 1,
                  "width_changes": 1},
        "rows": [
            {"class": "DP_90_MS", "layer": "F.Cu", "status": "changed", "target": t("differential", 90.0, "microstrip"),
             "base": sd("DP_90_MS", "F.Cu", ["/USB_D+", "/USB_D-"], 0.2, "coupled_microstrip", "microstrip", dp_b, 93.1, 90, gap=0.15, zc=31.0,
                        notes=["microstrip differential: the solder mask is not modelled (tier 1)"]),
             "head": sd("DP_90_MS", "F.Cu", ["/USB_D+", "/USB_D-"], 0.15, "coupled_microstrip", "microstrip", dp_h, 109.4, 90, gap=0.2, zc=35.2,
                        excluded=[(0.15, "breakout", 1.2), (0.15, "uncoupled", 0.9)]),
             "delta_pct": 17.51, "shift_pct": None, "flags": ["width_change", "new_violation"], "severity": "bad"},
            {"class": "SE_50_CP", "layer": "F.Cu", "status": "same", "target": t("single", 50.0, "coplanar"),
             "base": sd("SE_50_CP", "F.Cu", ["/RF_IN"], 0.26, "cpwg", "coplanar_grounded", cp, 52.77, 50, cg=0.15,
                        notes=["coplanar with a plane below: evaluated as grounded CPW"]),
             "head": sd("SE_50_CP", "F.Cu", ["/RF_IN"], 0.26, "cpwg", "coplanar_grounded", cp, 52.77, 50, cg=0.15,
                        notes=["coplanar with a plane below: evaluated as grounded CPW"],
                        more=[(0.18, None, 2.8, 58.9)], excluded=[(0.8, "launch", 1.9), (0.26, "short", 0.3)]),
             "delta_pct": 0.0, "shift_pct": None, "flags": ["new_violation"], "severity": "bad"},
            {"class": "SE_50_SL", "layer": "In1.Cu", "status": "changed", "target": t("single", 50.0, "stripline"),
             "base": sd("SE_50_SL", "In1.Cu", ["/CLK"], 0.15, "stripline", "stripline", sl_b, 49.6, 50),
             "head": sd("SE_50_SL", "In1.Cu", ["/CLK"], 0.15, "stripline", "stripline", sl_h, 47.2, 50),
             "delta_pct": -4.84, "shift_pct": -4.84, "flags": ["stackup_shift"], "severity": "warn"},
        ],
    }


def write_glb(path: Path, b: dict) -> None:
    """A tiny GLB laid out like `kicad-cli pcb export glb` (docs/CONTRACT-project.md): metres, +Y up,
    x = kicad_x / 1000, z = kicad_y / 1000; a root node with one node per component named by its
    ref (the model mesh is a child node) and the board body (mesh name `<board>_PCB`)."""
    import struct
    bx, by, bw, bh = BOARD
    t = 1.6

    def box(x0, y0, z0, x1, y1, z1):
        v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
        f = [0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 2, 3, 7, 2, 7, 6, 1, 2, 6, 1, 6, 5, 3, 0, 4, 3, 4, 7]
        return [c / 1000 for p in v for c in p], f

    meshes = [("mock_PCB", box(bx, 0, by, bx + bw, t, by + bh), 0)]
    for c in b["comps"]:
        x, y, w, h = c["body"]
        y0, y1 = (t, t + 1.0) if c["side"] == "top" else (-1.0, 0)
        cx, cz = c["x"], c["y"]  # model boxes relative to the component node
        meshes.append((c["ref"], box(x - cx, y0, y - cz, x + w - cx, y1, y + h - cz), 1))
    buf, views, accessors, gl_meshes = b"", [], [], []
    for name, (pos, idx), mat in meshes:
        for data, fmt, typ, comp, target in ((pos, "f", "VEC3", 5126, 34962), (idx, "I", "SCALAR", 5125, 34963)):
            raw = struct.pack(f"<{len(data)}{fmt}", *data)
            views.append({"buffer": 0, "byteOffset": len(buf), "byteLength": len(raw), "target": target})
            acc = {"bufferView": len(views) - 1, "componentType": comp, "count": len(data) // (3 if typ == "VEC3" else 1), "type": typ}
            if typ == "VEC3":
                acc["min"] = [min(data[i::3]) for i in range(3)]
                acc["max"] = [max(data[i::3]) for i in range(3)]
            accessors.append(acc)
            buf += raw + b"\0" * (-len(raw) % 4)
        gl_meshes.append({"name": name, "primitives": [{"attributes": {"POSITION": len(accessors) - 2}, "indices": len(accessors) - 1, "material": mat}]})
    nodes = [{"name": "mock", "children": []}, {"name": "=>[0:1:1:900]", "mesh": 0}]
    nodes[0]["children"].append(1)
    for i, c in enumerate(b["comps"], start=1):
        nodes.append({"name": c["ref"], "translation": [c["x"] / 1000, 0, c["y"] / 1000], "children": [len(nodes) + 1]})
        nodes[0]["children"].append(len(nodes) - 1)
        nodes.append({"name": f"=>[0:1:1:{i}]", "mesh": i})
    doc = {"asset": {"version": "2.0", "generator": "kipr tests/web-project mock"}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": nodes, "meshes": gl_meshes, "accessors": accessors, "bufferViews": views,
           "buffers": [{"byteLength": len(buf)}],
           "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [0.1, 0.35, 0.2, 1]}},
                         {"pbrMetallicRoughness": {"baseColorFactor": [0.15, 0.15, 0.17, 1]}}]}
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    body = struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(buf), b"BIN\0") + buf
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)


def sensor_breakout(out: Path) -> dict:
    slug = "sensor_breakout"
    sch = write_sheets(out, slug, ["head"], [("root/sensors", "Sensors", "sensor_breakout.kicad_sch", "1", "added", [])])
    pcb = write_pcb(out, slug, ["head"], set())
    return {"slug": slug, "name": "sensor_breakout", "path": "boards/sensor_breakout", "status": "added",
            "summary": {"sheets_changed": 1, "layers_changed": 10, "components": {"added": 7, "removed": 0, "moved": 0, "changed": 0},
                        "nets_changed": 5, "erc": {"new": 0, "fixed": 0}, "drc": {"new": 0, "fixed": 0}},
            "schematic": sch, "pcb": pcb, "pcba3d": None, "find": write_find(out, slug, ["head"], [("root/sensors",)]),
            "bom": {"rows": [{"key": "U5", "refs": ["U5"], "status": "added", "base": None, "head": {"value": "BME280", "footprint": "Package_LGA:Bosch_LGA-8", "fields": {}}, "what": []}]},
            "netlist": {"changes": []}, "checks": {"erc": None, "drc": None}, "errors": []}


def old_adapter(out: Path) -> dict:
    slug = "old_adapter"
    sch = write_sheets(out, slug, ["base"], [("root/legacy", "Legacy", "old_adapter.kicad_sch", "1", "removed", [])])
    return {"slug": slug, "name": "old_adapter", "path": "boards/old_adapter", "status": "removed",
            "summary": {"sheets_changed": 1, "layers_changed": 0, "components": {"added": 0, "removed": 1, "moved": 0, "changed": 0},
                        "nets_changed": 0, "erc": {"new": 0, "fixed": 0}, "drc": {"new": 0, "fixed": 0}},
            "schematic": sch, "pcb": None, "pcba3d": None, "find": write_find(out, slug, ["base"], [("root/legacy",)], with_board=False), "bom": None, "netlist": None, "checks": {"erc": None, "drc": None}, "errors": []}


def renumbered(out: Path) -> dict:
    slug = "renumbered"
    pcb = write_pcb(out, slug, ["base", "head"], set(), renumbered_board)
    both = {s: renumbered_board(s) for s in ("base", "head")}
    find = {}
    for s, b in both.items():
        write_glb(out / "p" / slug / "3d" / f"{s}.glb", b)
        nets = {n: {"pins": [], "at": []} for k in ("top", "bottom") for n in b["nets"][k]}
        for c in b["comps"]:
            for i in range(len(c["pads"])):
                nets.setdefault(pad_net(b, c["ref"], i), {"pins": [], "at": []})["pins"].append(f"{c['ref']}.{i + 1}")
        find[s] = f"p/{slug}/find/{s}.json"
        (out / find[s]).parent.mkdir(parents=True, exist_ok=True)
        (out / find[s]).write_text(json.dumps({"sheets": [], "parts": {}, "nets": nets}))
    comps, copies = [], 0
    for b, h in zip(both["base"]["comps"], both["head"]["comps"]):
        c = {"ref": h["ref"], "status": "unchanged" if b["ref"] == h["ref"] else "changed", "what": [] if b["ref"] == h["ref"] else ["reference"]}
        if h["ref"] == "D1":
            c.update(ref=f"D1·{copies}", designator="D1")
            copies += 1
        for s, x in (("base", b), ("head", h)):
            c[s] = {"x": x["x"], "y": x["y"], "rot": 0, "side": x["side"], "footprint": x["fp"], "value": x["value"], "model": None, "bbox_mm": list(x["body"])}
        if b["ref"] != h["ref"]:
            c["base"]["ref"] = b["ref"]
        comps.append(c)
    return {"slug": slug, "name": slug, "path": "boards/renumbered", "status": "modified", "kind": "board",
            "summary": {"sheets_changed": 0, "layers_changed": 0, "components": {"added": 0, "removed": 0, "moved": 0, "changed": 3}, "nets_changed": 1,
                        "erc": None, "drc": None},
            "schematic": None, "pcb": pcb, "find": find,
            "pcba3d": {"base": {"glb": f"p/{slug}/3d/base.glb"}, "head": {"glb": f"p/{slug}/3d/head.glb"}, "components": comps},
            "bom": None, "netlist": None, "checks": {"erc": None, "drc": {  # base has no DRC result: nobody knows which of head's are new
                "base_count": None, "head_count": 2, "new": [], "fixed": [], "compared": False, "report": {"base": None, "head": None},
                "unsorted": [{"severity": "error", "type": "track_dangling", "description": "Track has unconnected end", "items": ["Track [/GUARD] on B.Cu"], "pos_mm": [124.0, 74.0], "side": "bottom", "layer": "B.Cu"},
                             {"severity": "warning", "type": "silk_overlap", "description": "Silkscreen overlap", "items": ["Reference field of D1"], "pos_mm": [112.0, 76.0]}]}},
            "errors": []}


STACK = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]


def stacked_board(side: str) -> dict:
    """Tracks {layer: [(points, net)]} and vias [(x, y, net, first layer, last layer)] of the four layers."""
    end = (134.0, 96.0) if side == "head" else (140.0, 96.0)
    return {"side": side, "npth": [], "comps": [r0603("R1", 112.0, 78.0, "10k"), r0603("R10", 146.0, 100.0, "1k", side="bottom"), r0603("U9", 150.0, 78.0, "MCU")],
            "tracks": {"F.Cu": [([(112.8, 78.0), (118.0, 78.0)], "/STEPS"), ([(106.0, 96.0), (112.0, 96.0)], "/THROUGH")],
                       "In1.Cu": [([(118.0, 78.0), (124.0, 78.0)], "/STEPS")],
                       "In2.Cu": [([(124.0, 78.0), (130.0, 78.0)], "/STEPS"), ([(112.0, 96.0), end], "/THROUGH")],
                       "B.Cu": [([(130.0, 78.0), (145.2, 100.0)], "/STEPS")]},
            "vias": [(118.0, 78.0, "/STEPS", "F.Cu", "In1.Cu"), (124.0, 78.0, "/STEPS", "In1.Cu", "In2.Cu"), (130.0, 78.0, "/STEPS", "In2.Cu", "B.Cu"),
                     (112.0, 96.0, "/THROUGH", "F.Cu", "B.Cu")],
            "zone": ("In1.Cu", "GND", [(102.0, 86.0), (158.0, 86.0), (158.0, 92.0), (102.0, 92.0)])}


def planes_board(side: str) -> dict:
    head = side == "head"
    next_to = ([(118.0, 91.0), (128.4, 91.0), (140.0, 79.4)], "/NEXT")
    whole = [(101.0, 71.0), (159.0, 71.0), (159.0, 109.0), (101.0, 109.0)]
    # open on top at the left, where /RUN begins; a hole in the plane as KiCad stores it, with a cut there and back
    top = [(116.0, 71.0), (159.0, 71.0), (159.0, 80.0), (152.0, 80.0), (152.0, 84.0), (156.0, 84.0), (156.0, 80.0), (152.0, 80.0), (159.0, 80.0), (159.0, 109.0), (116.0, 109.0)]
    return {"side": side, "npth": [], "comps": [{**r0603("R1", 105.0, 90.0, "10k"), "no_paste": [0] if head else []}, r0603("R10", 150.0, 100.0, "2k" if head else "1k", side="bottom")],
            "tracks": {"F.Cu": [([(105.8, 90.0), (112.0, 90.0)], "/RUN")] + ([] if head else [([(120.0, 95.0), (130.0, 95.0)], "/GONE")]),
                       "In1.Cu": [] if head else [next_to],
                       "In2.Cu": [([(112.0, 90.0), (128.0, 90.0), (140.0, 78.0)], "/RUN"), ([(120.0, 104.0), (140.0, 104.0)], "GND")] + ([next_to] if head else []),
                       "B.Cu": [([(140.0, 78.0), (149.2, 100.0)], "/RUN"), ([(108.0, 100.0), (130.0, 100.0)], "GND")]},
            "width": 0.15,
            "vias": [(112.0, 90.0, "/RUN", "F.Cu", "B.Cu"), (140.0, 78.0, "/RUN", "F.Cu", "B.Cu"), (120.0, 104.0, "GND", "F.Cu", "B.Cu"), (130.0, 100.0, "GND", "F.Cu", "B.Cu")],
            "zone": [("F.Cu", "GND", top), ("In1.Cu", "GND", whole), ("B.Cu", "+3V3", [(118.0, 72.0), (134.0, 72.0), (134.0, 98.0), (118.0, 98.0)])]}


def zones_of(b: dict) -> list:
    return b["zone"] if isinstance(b["zone"], list) else [b["zone"]]


def stacked_copper(b: dict, layer: str) -> str:
    g = Gerber(layer.replace(".", "_"))
    for c in b["comps"]:
        if layer == ("F.Cu" if c["side"] == "top" else "B.Cu"):
            for i, (x, y, w, h) in enumerate(c["pads"]):
                net = next((n for pts, n in b["tracks"][layer] if (x, y) in pts), f"unconnected-({c['ref']}-Pad{i + 1})")
                g.attrs(f"P,{c['ref']},{i + 1}", f"N,{net}")
                g.flash("R", x, y, w, h)
    for pts, net in b["tracks"][layer]:
        g.attrs(f"N,{net}")
        g.path(pts, b.get("width", 0.25))
    for x, y, net, first, last in b["vias"]:
        if STACK.index(first) <= STACK.index(layer) <= STACK.index(last):
            g.attrs(f"N,{net}")
            g.via(x, y, 0.6)
    for on, net, pts in zones_of(b):
        if on == layer:
            g.attrs(f"N,{net}")
            g.region(pts)
    return g.text()


def planes(out: Path) -> dict:
    p = stacked(out, "planes", planes_board, {"/RUN": ["R1.2", "R10.1"], "/NEXT": [], "/GONE": [], "GND": [], "+3V3": []})
    p["checks"] = {"erc": None, "drc": {"base_count": 0, "head_count": 0, "new": [], "fixed": [], "report": {"base": None, "head": None}}}
    p["summary"]["drc"] = {"new": 0, "fixed": 0}
    p["pcb"]["changes"] = [
        {"kind": "footprint", "what": "value", "ref": "R10", "whats": ["value"], "layer": "B.Cu", "layers": ["B.Fab"], "bbox_mm": [148.5, 99.3, 3.0, 1.4], "detail": "value 1k -> 2k"},
        {"kind": "footprint", "what": "pads", "ref": "R1", "whats": ["pads"], "layer": "F.Cu", "layers": ["F.Cu", "F.Mask", "F.Paste"], "bbox_mm": [103.5, 89.3, 3.0, 1.4], "detail": "pads changed"},
        # KiCad filled two zones again: no visible change; a third came closer to another net
        *({"kind": "zone", "what": "fill", "whats": ["fill"], "layer": ly, "layers": [ly], "net": "GND", "bbox_mm": [101, 71, 58, 38], "detail": "zone GND: fill", "refill": {"quiet": quiet, "moved_mm": 0.008, "area_mm2": 0.01},
           "say": say.words("GND zone", "refilled, no visible change" if quiet else "refilled, 0.192 mm from +3V3, before 0.200 mm")} for ly, quiet in (("F.Cu", True), ("B.Cu", True), ("In1.Cu", False))),
        # and a large reroute
        *({"kind": "track", "what": "rerouted", "group": "routing", "layer": "In2.Cu", "layers": ["In2.Cu"], "net": f"/D{i}", "bbox_mm": [105 + i % 20, 75 + i // 20, 1, 0.3],
           "detail": "+1/-1 segments", "say": say.words(f"/D{i}", "track rerouted, same length")} for i in range(260))]
    for ly in p["pcb"]["layers"]:
        if ly["id"] == "B.Cu":
            ly |= {"status": "modified", "refilled": True}
    return p


def stacked(out: Path, slug: str = "stacked", board=stacked_board, nets=None) -> dict:
    both = {s: board(s) for s in ("base", "head")}
    layers, find = [], {}
    kinds = {lid: (kind, side) for lid, kind, side, _ in LAYERS}
    spans = {}
    for x, y, _, first, last in both["head"]["vias"]:
        spans.setdefault("PTH" if (first, last) == ("F.Cu", "B.Cu") else f"{first}-{last}", []).append((x, y, 0.3))
    for lid in [*STACK, "F.Mask", "B.Mask", "F.Paste", "F.SilkS", "B.SilkS", "Edge.Cuts", *spans]:
        kind, side = ("drill", "none") if lid in spans else kinds.get(lid, ("copper", "inner"))
        entry = {"id": lid, "kind": kind, "side": side}
        texts = {}
        if kind == "drill" and lid != "PTH":
            entry["span"] = lid.split("-")
        for s, b in both.items():
            f = f"p/{slug}/pcb/{s}/{lid.replace('.', '_')}.{'drl' if kind == 'drill' else 'gbr'}"
            (out / f).parent.mkdir(parents=True, exist_ok=True)
            flat = {**b, "vias": [], "via_nets": [], "zone": {}, "tracks": {"top": [], "bottom": []}, "nets": {"top": [], "bottom": []}}
            smaller = lid == "F.Cu-In1.Cu" and s == "head"
            texts[s] = excellon([(x, y, 0.2 if smaller else d) for x, y, d in spans[lid]], True) if kind == "drill" else stacked_copper(b, lid) if kind == "copper" else layer_gerber(flat, lid)
            (out / f).write_text(texts[s])
            entry[s] = {"gerber": f, "svg": None}
        entry["status"] = "unchanged" if texts["base"] == texts["head"] else "modified"
        layers.append(entry)
    comps = []
    for old, c in zip(both["base"]["comps"], both["head"]["comps"]):
        at = {"x": c["x"], "y": c["y"], "rot": 0, "side": c["side"], "footprint": c["fp"], "value": c["value"], "model": "x.step", "bbox_mm": list(c["body"])}
        same = old["value"] == c["value"]
        comps.append({"ref": c["ref"], "status": "unchanged" if same else "changed", "what": [] if same else ["value"], "base": {**at, "value": old["value"]}, "head": at})
    for s, b in both.items():
        write_glb(out / "p" / slug / "3d" / f"{s}.glb", {**b, "comps": [c for c in b["comps"] if c["ref"] != "U9"]})
        nets = nets or {"/STEPS": ["R1.2", "R10.1"], "/THROUGH": [], "GND": []}
        find[s] = f"p/{slug}/find/{s}.json"
        (out / find[s]).parent.mkdir(parents=True, exist_ok=True)
        (out / find[s]).write_text(json.dumps({"sheets": [], "parts": {}, "nets": {n: {"pins": p, "at": []} for n, p in nets.items()}}))
    size = {"size_mm": [BOARD[2], BOARD[3]], "origin_mm": [BOARD[0], BOARD[1]], "thickness_mm": 1.6, "copper_layers": 4}
    z = {"B.Cu": [0.0, 0.035], "In2.Cu": [0.235, 0.2525], "In1.Cu": [1.3175, 1.335], "F.Cu": [1.535, 1.57]}
    drc = [{"severity": "error", "type": "track_dangling", "description": "Track has unconnected end", "items": [i], "pos_mm": p}
           for i, p in (("Track [/STEPS] on B.Cu, length 26.7 mm", [140.0, 92.5]), ("Track [/THROUGH] on In2.Cu, length 22 mm", [134.0, 96.0]))]
    return {"slug": slug, "name": slug, "path": f"boards/{slug}", "status": "modified", "kind": "board",
            "summary": {"sheets_changed": 0, "layers_changed": sum(x["status"] != "unchanged" for x in layers), "components": {"added": 0, "removed": 0, "moved": 0, "changed": sum(x["status"] != "unchanged" for x in comps)},
                        "nets_changed": 0, "erc": None, "drc": {"new": 2, "fixed": 0}},
            "schematic": None, "find": find,
            "pcb": {"board": {**size, "gerber_origin_mm": [0, 0], "mask_color": "green", "silk_color": "white", "finish": "ENIG",
                              "base": {**size, "copper_z_mm": None}, "head": {**size, "copper_z_mm": z}},
                    "layers": layers, "gbrjob": {"base": None, "head": None},
                    "changes": [{"kind": "track", "what": "rerouted", "layer": "In2.Cu", "layers": ["In2.Cu"], "net": "/THROUGH", "bbox_mm": [111.8, 95.8, 28.4, 0.4],
                                 "detail": "+1/-1 segments, length -6.00 mm"}]},
            "pcba3d": {"base": {"glb": f"p/{slug}/3d/base.glb"}, "head": {"glb": f"p/{slug}/3d/head.glb"}, "components": comps},
            "bom": None, "netlist": None, "checks": {"erc": None, "drc": {"base_count": 0, "head_count": 2, "new": drc, "fixed": [], "report": {"base": None, "head": None}}},
            "errors": []}


def demo_panel(out: Path) -> dict:
    """A KiKit panel of demo_board (no schematic): fiducial added, a tab and its mousebites moved."""
    slug = "demo_panel"
    pcb = write_pcb(out, slug, ["base", "head"], {"F.Cu", "F.Mask", "Edge.Cuts", "NPTH"})
    pcb["changes"] = [
        {"kind": "fiducial", "ref": "KiKit_FID_T_4", "what": "added", "layer": "F.Cu", "layers": ["F.Cu", "F.Mask"],
         "bbox_mm": [148.4, 104.4, 1.2, 1.2], "detail": "kikit:Fiducial Fiducial"},
        {"kind": "mousebites", "what": "moved", "layer": None, "layers": ["F.Mask"], "holes": ["NPTH"],
         "bbox_mm": [110.0, 70.25, 10.3, 0.5], "detail": "7 holes moved 5.000 mm", "refs": [f"KiKit_MB_1_{i}" for i in range(1, 8)]},
        {"kind": "outline", "what": "modified", "feature": "tabs", "layer": "Edge.Cuts", "layers": ["Edge.Cuts"],
         "bbox_mm": [105.0, 68.0, 20.0, 3.0], "detail": "+6/-6 shapes"},
    ]
    return {"slug": slug, "name": "demo_panel", "path": "panels/demo_panel", "status": "modified", "kind": "panel",
            "panel": {"signals": ["kikit", "copies", "name"], "copies": 4,
                      "sources": [{"path": "boards/demo_board/demo_board.kicad_pcb", "copies": 4}],
                      "config": "panels/demo_panel/kikit.json", "fiducials": 8, "tooling": 4, "mousebites": 112},
            "summary": {"sheets_changed": 0, "layers_changed": 4, "components": {"added": 0, "removed": 0, "moved": 0, "changed": 0, "minor": 0},
                        "nets_changed": 0, "erc": None, "drc": {"new": 1, "fixed": 0}, "grid": None, "impedance": None,
                        "panel": {"fiducial": 1, "mousebites": 1, "tabs": 1}},
            "schematic": None, "pcb": pcb, "pcba3d": None, "bom": None, "netlist": None,
            "checks": {"erc": None, "grid": None, "impedance": None,
                       "drc": {"base_count": 3, "head_count": 4, "report": {"base": None, "head": None}, "fixed": [],
                               "new": [{"severity": "warning", "type": "npth_inside_courtyard", "description": "NPTH inside courtyard",
                                        "items": ["NPTH pad of KiKit_MB_1_1", "Footprint J1"], "pos_mm": [111.0, 70.5]}]}},
            "errors": []}


def make(out: Path) -> dict:
    if (out / "p").exists():
        shutil.rmtree(out / "p")
    out.mkdir(parents=True, exist_ok=True)
    review = {
        "version": 1,
        "tool": {"name": "kipr", "version": "0.1.0", "kicad": "10.0.6"},
        "base": {"sha": "1111111aaaaaaa2222222bbbbbbb3333333ccccc", "ref": "main", "short": "1111111"},
        "head": {"sha": "4444444ddddddd5555555eeeeeee6666666fffff", "ref": "feature/sensors", "short": "4444444"},
        "repo": {"url": "https://github.com/example/boards", "blob": "https://github.com/example/boards/blob/{sha}/{path}"},
        "pr": 12,
        "projects": [demo_board(out), sensor_breakout(out), old_adapter(out), demo_panel(out), renumbered(out), stacked(out), planes(out)],
        "fonts": {"faces": [{"face": "Poppins", "status": "missing", "files": ["head:boards/demo_board/demo_board.kicad_pcb"],
                             "substitute": "DejaVu Sans Bold"}],
                  "missing": ["Poppins"], "warning": "Font 'Poppins' is not available in CI; …", "errors": [], "checked": True,
                  "fetch": True},
    }
    for p in review["projects"]:
        for ly in (p["pcb"] or {}).get("layers", []):
            plots = [(ly.get(s) or {}).get("gerber") for s in ("base", "head")]
            at = areas.changed(*(str(out / f) for f in plots)) if ly["status"] == "modified" and all(plots) else None
            if at:
                ly["areas"] = at
        p["change_list"] = changelist.build(p)
        changelist.strip(p)
    (out / "project-review.json").write_text(json.dumps(review, indent=1))
    return review


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--site", action="store_true", help="also copy the viewer in (kipr.project.site)")
    a = ap.parse_args(argv)
    make(a.out)
    if a.site:
        sys.path.insert(0, str(ROOT))
        from kipr.project import site
        site.build_site(a.out)
        site.build_offline(a.out)
    print(f"make_mock: wrote {a.out}/project-review.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
