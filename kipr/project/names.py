"""Names as KiCad shows them. A board and a schematic file hold some characters of a name as a word in braces, KiCad's reports
don't: the net "Net-(U9-P/A3)" of a DRC report is "Net-(U9-P{slash}A3)" in the file. Every comparison of a name from a file
with one from a report goes through plain_name(); the viewer's plainName (copper.js) is its counterpart."""

from __future__ import annotations

import re

# KiCad's UnescapeString (common/string_utils.cpp). In a net's name KiCad 10 itself only writes {slash}.
ESCAPES = {"slash": "/", "backslash": "\\", "lt": "<", "gt": ">", "colon": ":", "dblquote": '"', "quote": "'", "brace": "{", "space": " ",
           "bar": "|", "comma": ",", "dollar": "$", "tab": "\t", "return": "\n"}
_ESCAPED = re.compile(r"(?<![$~^_])\{(" + "|".join(ESCAPES) + r")\}")  # ~{slash} is a name with a bar over it, and stays
# the net of an item in a report: "Track [DATA[3]] on F.Cu, length 1 mm", "PTH pad 1 [GND] of U5"
_NET = re.compile(r" ?\[(.*)\](?= of | on |$)")


def plain_name(name) -> str:
    s = str(name or "")
    return _ESCAPED.sub(lambda m: ESCAPES[m[1]], s) if "{" in s else s


def net_in(item: str) -> str | None:
    """The net that an item's description in a report names; None when it names none, or has none."""
    m = _NET.search(item)
    return m[1] if m and m[1] and m[1] != "<no net>" else None


def without_net(item: str) -> str:
    return _NET.sub("", item, count=1)
