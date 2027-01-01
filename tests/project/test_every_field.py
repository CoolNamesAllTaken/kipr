"""Every field of every kind of item: a board as KiCad 10 writes it with one of each and all they can have set. Whatever of it is
altered, the change list says so, and an item that is a change already gets another id."""
import re
from pathlib import Path

import pytest

from kipr.project import board, changelist, diff_pcb
from kipr.project.normal import normal
from boarddd.io.kicad.sexpr import parse

TEXT = (Path(__file__).parent / "fixtures" / "every_item.kicad_pcb").read_text()
TAIL = ")\n"
# what makes no change of its own as nothing shows it (docs/CONTRACT-project.md); a change that is there gets another id by it
UNSEEN = re.compile(r'footprint/(embedded_fonts |property "|property/)')
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|(?<=[ (])[^\s()"]+(?=[\s)])')
# not of the item itself: what it is connected to is the netlist's
ASIDE = {"uuid", "net", "pinfunction", "pintype", "path"}


ITEMS = [m[0] for m in re.finditer(r"^\t\((?!general|layers|setup)\w+(?: [^\n()]+)?\n.*?^\t\)\n", TEXT, re.M | re.S)]
START = TEXT[:TEXT.index(ITEMS[0])]
SETUP = re.compile(r"^\t\(setup\n.*?^\t\)\n", re.M | re.S)


def path(text: str, at: int) -> list[str]:
    """The names of the lists around a place."""
    depth, out = 0, []
    for i in range(at - 1, -1, -1):
        if text[i] == ")":
            depth += 1
        elif text[i] == "(":
            if depth:
                depth -= 1
            else:
                out.append(re.match(r"\((\w*)", text[i:])[1])
    return out[::-1]


def alter(token: str, where: str) -> str:
    if where == "footprint/layer":  # it has two sides only
        return '"B.Cu"'
    if token.startswith('"'):
        return {'"F.Cu"': '"In1.Cu"', '"B.Cu"': '"In2.Cu"'}.get(token, '"zz' + token[1:])
    if re.fullmatch(r"-?[\d.]+", token):
        return repr(round(float(token) + 0.37, 3))
    return {"yes": "no", "no": "yes"}.get(token, token + "x")


def variants(block: str):
    """(where, the block with one value altered)."""
    for m in TOKEN.finditer(block):
        where = path(block, m.start())
        if where and m.start() and block[m.start() - 1] != "(" and not ASIDE & set(where):
            yield "/".join(where) + " " + m[0], block[:m.start()] + alter(m[0], "/".join(where)) + block[m.end():]


def ids(base: str, head: str) -> set[str]:
    a, b = (board.load(START + x + TAIL) for x in (base, head))
    return {x["id"] for x in changelist.build({"pcb": {"changes": diff_pcb.diff_boards(a, b)[0], "layers": []}})["items"]}


def test_no_item_of_the_board_is_left_out():
    names = [c.name for c in parse(TEXT).children() if c.child("uuid")]
    assert sorted(names) == sorted(x.split()[0][1:] for x in ITEMS) and {"footprint", "gr_text", "gr_text_box", "via", "table"} <= set(names)


@pytest.mark.parametrize("i", range(len(ITEMS)), ids=[b.split()[0][1:] for b in ITEMS])
def test_an_altered_field_is_a_change_and_gives_a_change_another_id(i):
    block = ITEMS[i]
    added = ids("", block)
    assert len(added) == 1 and not ids(block, block)
    found = [(where, len(ids(block, other)), ids("", other) == added) for where, other in variants(block)]
    assert found
    assert [x for x in found if not x[1] and not UNSEEN.match(x[0])] == [], "no change"
    assert [x for x in found if x[2]] == [], "the same id"


def test_every_setting_of_the_board_is_a_change():
    for where, other in variants(SETUP.search(TEXT)[0]):
        assert diff_pcb.diff_boards(board.load(TEXT), board.load(SETUP.sub(lambda m: other, TEXT)))[0], where


@pytest.mark.parametrize("new,old", [
    ("(locked yes)", "locked"), ("(free yes)", "(free)"), ("(fill yes)", "(fill solid)"), ("(fill no)", "(fill none)"), ("(at 1 2 0)", "(at 1 2)"), ("(at 1 2) (unlocked yes)", "(at 1 2 unlocked)"),
    ("(tenting (front yes) (back no))", "(tenting front)"), ("(tenting (front no) (back no))", "(tenting none)"), ("(size 1 2)", "(size 1.0 2.000000)"), ('(layers "F.Cu" "F.Mask")', '(layers "F.Mask" "F.Cu")'),
    ("", "(plugging (front no) (back no)) (covering (front none) (back none)) (capping no) (filling none)"), ("", "(hide no) (knockout no) (remove_unused_layers no)"),
    ('(layers "F.Cu" "B.Cu")', '(layers "F&B.Cu")'), ('(width 0.1) (layer "F.SilkS")', '(layer "F.SilkS") (width 0.1) (uuid "a")')])
def test_what_says_the_same_is_the_same_however_it_is_written(new, old):
    assert normal(parse(f"(item {new} (x 1))")) == normal(parse(f"(item {old} (x 1))"))


def test_what_a_board_does_by_default_counts_where_the_board_does_it():
    """A via that says no where the board says yes."""
    assert normal(parse("(via (plugging (front no)))"), strict={"plugging"}) != normal(parse("(via)"), strict={"plugging"})


def test_only_hidden_fields_of_a_part_move_unseen():
    """The exception above is no wider than it says."""
    block = next(x for x in ITEMS if x.startswith("\t(footprint"))
    shown = re.search(r'\t\t\(property "Reference".*?\n\t\t\)\n', block, re.S)[0]
    for where, other in variants(shown):
        assert ids(block, block.replace(shown, other)), where
