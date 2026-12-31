"""An id for a change as it is: the same for the same before and after, another as soon as either differs.

The viewer keeps a reader's "reviewed" ticks by it (docs/CONTRACT-project.md, "Change list"), so it is made from the
whole parsed items, not from the shortened words of a change, and leaves out what says nothing about them: uuids, and
what is derived from the rest.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json

SKIP = {"uuid", "path", "node", "digest", "box", "text_box", "pad_nets", "fill"}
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
