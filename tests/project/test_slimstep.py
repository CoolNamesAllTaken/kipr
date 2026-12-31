"""STEP files are stored small (kipr.common.slimstep): in the board's STEP export and the library's models."""

import os
import re
import shutil
import sys

import pytest

from kipr.common import slimstep
from kipr.library.render import main as library
from kipr.project import export

STEP = os.path.join(os.path.dirname(__file__), "..", "library", "fixtures", "color", "blue_board.step")


def text(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def count(what, step):
    return len(re.findall(rf"=\s*{what}\s*\(", step))


def test_smaller_with_every_face_and_colour(tmp_path):
    f = shutil.copy(STEP, tmp_path / "part.step")
    slimstep.slim(str(f), films=False)
    before, after = text(STEP), text(f)
    assert len(after) < len(before) and after.startswith("ISO-10303-21;")
    for what in ("ADVANCED_FACE", "EDGE_CURVE", "VERTEX_POINT", "MANIFOLD_SOLID_BREP", "PRODUCT", "STYLED_ITEM"):
        assert count(what, after) == count(what, before) > 0, what
    assert set(re.findall(r"COLOUR_RGB\s*\([^)]*\)", after)) == set(re.findall(r"COLOUR_RGB\s*\([^)]*\)", before))
    assert os.listdir(tmp_path) == ["part.step"]


@pytest.mark.parametrize("data", [b"", b"not a STEP file", b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1=PL"])
def test_what_cannot_be_read_stays_as_it_is(tmp_path, data):
    f = tmp_path / "part.step"
    f.write_bytes(data)
    slimstep.slim(str(f), films=True)
    assert f.read_bytes() == data and os.listdir(tmp_path) == ["part.step"]


def test_an_older_boarddd_leaves_the_file(tmp_path, monkeypatch):
    f = shutil.copy(STEP, tmp_path / "part.step")
    monkeypatch.setitem(sys.modules, "boarddd.step", None)
    slimstep.slim(str(f), films=False)
    assert text(f) == text(STEP)


def test_board_export(tmp_path):
    class Cli:
        version = "10.0.6"

        def run(self, cmd, options, target, cwd=None, env=None):
            shutil.copy(STEP, dict(o for o in options if isinstance(o, tuple))["--output"])
            return True, "", 0

    ex = export.Exporter(Cli(), str(tmp_path), 1)
    try:
        job = next(j for j in export.side_jobs("b.kicad_pcb", None, ["F.Cu"], step=True) if j.name == "step")
        r = ex.submit(job, str(tmp_path), {"b.kicad_pcb": "1"}, "").result()
    finally:
        ex.close()
    assert r.ok and r.files == ["board.step"]
    assert os.path.getsize(os.path.join(r.dir, "board.step")) < os.path.getsize(STEP)


@pytest.mark.parametrize("above, small", [(0, True), (10**9, False)])
def test_library_model(tmp_path, monkeypatch, above, small):
    monkeypatch.setattr(library, "SLIM_ABOVE", above)
    r = library.Renderer.__new__(library.Renderer)
    r._model_files, r._model_n = {}, 0
    rel = r._copy_model(STEP, ".step", str(tmp_path), os.path.basename)
    assert rel == "model_1.step" == r._copy_model(STEP, ".step", str(tmp_path), os.path.basename)
    assert (os.path.getsize(tmp_path / rel) < os.path.getsize(STEP)) is small
