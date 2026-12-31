"""The tests of a pull request start for the files they use: the `paths` of the two test workflows cover every kipr
module that is loaded while the comments of both reviews are made and posted (tests/library/test_ping.py)."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
USED = """
import sys, pathlib, pytest
code = pytest.main(["-q", "-p", "no:cacheprovider", "tests/library/test_ping.py"])
root = pathlib.Path.cwd()
files = {pathlib.Path(m.__file__).resolve() for n, m in list(sys.modules.items()) if n.split(".")[0] == "kipr" and getattr(m, "__file__", None)}
print("USED", int(code), *sorted(str(f.relative_to(root)) for f in files if f.is_relative_to(root)))
"""


def paths(workflow: str) -> list[str]:
    text = (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    block = re.search(r"^    paths:\n((?:      .*\n)+)", text, re.M).group(1)
    return re.findall(r'^      - "([^"]+)"', block, re.M)


def covered(file: str, patterns: list[str]) -> bool:
    return any(file.startswith(p[:-2]) if p.endswith("/**") else file == p for p in patterns)


@pytest.fixture(scope="module")
def used() -> list[str]:
    out = subprocess.run([sys.executable, "-c", USED], cwd=ROOT, capture_output=True, text=True, timeout=120).stdout
    code, *files = next(line for line in out.splitlines() if line.startswith("USED ")).split()[1:]
    assert code == "0" and "kipr/project/ci/post_comment.py" in files and "kipr/library/ci/common.py" in files, out
    return files


@pytest.mark.parametrize("workflow", ["library-tests.yml", "project-tests.yml"])
def test_the_tests_start_for_every_file_they_use(used, workflow):
    # the packages' own __init__ of kipr itself is in neither: it holds the version only
    missing = [f for f in used if f != "kipr/__init__.py" and not covered(f, paths(workflow))]
    assert not missing, f"add to the paths of {workflow}: {missing}"
