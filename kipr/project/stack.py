"""The board in depth: where each copper layer is in the stackup, and which layers a drill file goes through.

Behind the viewer's X-ray of a net (docs/CONTRACT-project.md, "Depth").
"""

from __future__ import annotations

import math
import re

from boarddd.io.kicad import pcb
from boarddd.io.kicad.sexpr import parse

COPPER_MM = 0.035  # KiCad's default, where the stackup names a copper layer without its thickness
_FUNCTION = re.compile(r"TF\.FileFunction,(NonPlated|Plated),(\d+),(\d+)")


def copper_heights(board) -> dict[str, list[float]] | None:
    """{copper layer: [bottom, top]} in mm above the underside of the lowest copper, from the board's stackup;
    None when the file doesn't say how thick every layer between the outer copper layers is."""
    text = (board.setup_key or {}).get("stackup")
    if not text:
        return None
    try:
        layers = pcb.read_stackup(parse(f"(kicad_pcb (setup {text}))")).layers
    except (ValueError, TypeError, AttributeError):
        return None
    ids = [i for i, ly in enumerate(layers) if ly.kind == "copper"]
    if [layers[i].name for i in ids] != pcb.stack_order(list(board.copper)):
        return None  # a stackup of another layer count, e.g. not updated
    out, z = {}, 0.0
    for ly in reversed(layers[ids[0]: ids[-1] + 1] if ids else []):
        t = ly.thickness or (COPPER_MM if ly.kind == "copper" else None)
        if not t or not math.isfinite(t):
            return None
        if ly.kind == "copper":
            out[ly.name] = [round(z, 4), round(z + t, 4)]
        z += t
    return out or None


def spans(copper: list[str]) -> dict[str, list[str]]:
    """{drill layer: [first, last copper layer]} of every blind or buried hole a board can have, from the top down."""
    order = pcb.stack_order(list(copper))
    return {span_id(a, b, order): [a, b] for i, a in enumerate(order) for b in order[i + 1:]
            if (a, b) != (order[0], order[-1])}


def span_id(first: str, last: str, copper: list[str]) -> str:
    """The drill layer of a plated hole from one copper layer to another: "PTH" through the whole board, else
    "F.Cu-In1.Cu" (top one first)."""
    order = pcb.stack_order(list(copper))
    if first not in order or last not in order:
        return "PTH"
    a, b = sorted((order.index(first), order.index(last)))
    return "PTH" if a == 0 and b == len(order) - 1 else f"{order[a]}-{order[b]}"


def drill_layer(name: str, text: str, copper: list[str]) -> str | None:
    """Which drill layer a drill file of kicad-cli is: "PTH", "NPTH", or a blind or buried hole's span (KiCad
    writes one file per pair of layers); None for any other kind of file."""
    m = _FUNCTION.search(text[:4000])
    if m:
        order = pcb.stack_order(list(copper))
        a, b = int(m[2]), int(m[3])  # copper layers from the top, counted from 1
        if m[1] == "NonPlated":
            return "NPTH" if (a, b) == (1, len(order)) else None
        return span_id(order[a - 1], order[b - 1], copper) if 1 <= a <= b <= len(order) else None
    if re.search(r"-NPTH\.drl$", name):
        return "NPTH"
    return "PTH" if name.endswith(".drl") else None
