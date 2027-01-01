"""An id for a change as it is: the same for the same before and after, another as soon as either differs.

The viewer keeps a reader's "reviewed" ticks by it (docs/CONTRACT-project.md, "ChangeList"), so it is made from
everything one can see of a change: the whole parsed items, not only the shortened words. It leaves out what says
nothing about them: uuids, what is derived from the rest, and the nets of a part's pads (the netlist's; the name of one
changes with parts elsewhere). It is the same in every run: nothing in it may come from Python's hash().
"""

from __future__ import annotations

import dataclasses
import hashlib
import json

SKIP = {"uuid", "path", "node", "box", "text_box", "pad_nets", "raw", "sheet_id"}
LENGTH = 16


def _plain(v):
    if dataclasses.is_dataclass(v):
        return [type(v).__name__, {f.name: _plain(getattr(v, f.name)) for f in dataclasses.fields(v) if f.name not in SKIP}]
    if isinstance(v, float):
        return round(v, 4) + 0.0  # -0.0 -> 0.0
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (set, frozenset)):
        return sorted((_plain(x) for x in v), key=str)
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v if v is None or isinstance(v, (str, int, bool)) else str(v)


def of(*things) -> str:
    """The id of a change from everything that makes it: kind, the item before, the item after, …"""
    text = json.dumps(_plain(things), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:LENGTH]
