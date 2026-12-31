"""STEP files made small, with every part exactly as it was (boarddd.step.slimfile).

Equal geometry is stored once and a board's own films (pads, silkscreen, solder mask, copper) go; no face
is simplified and no number rounded. It runs in a child process with limits on memory, time and size, as
the files may come from a pull request. What can't be made smaller stays as it is.
"""

from __future__ import annotations

import os

SECONDS = 120


def slim(path: str, films: bool) -> None:
    """Make the STEP file at `path` small, in place. `films`: also leave out the board's own films (a
    board export; False for the model of a part, which may be an exported board itself)."""
    try:
        from boarddd.step import slimfile
    except ImportError:  # a boarddd before v0.25.0 (project-review.yml's boarddd-ref)
        return
    small = f"{path}.small.step"
    try:
        slimfile.run(path, small, films=slimfile.FILMS if films else (), seconds=SECONDS)
        if os.path.getsize(small) < os.path.getsize(path):
            os.replace(small, path)
    except (slimfile.NotSlimmed, OSError):
        pass  # the original is as good, only larger
    finally:
        if os.path.exists(small):
            os.unlink(small)
