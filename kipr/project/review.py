"""`kipr project`: build OUT/project-review.json (see docs/CONTRACT-project.md) for a base..head range."""

from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import tempfile
import time
import traceback
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from boarddd.io.kicad import pcb
from boarddd.io.kicad.sexpr import parse

from .. import __version__
from . import areas, board as board_file, changelist, classify, diff_net, diff_pcb, diff_sch, discover, existing, export, find, fingerprint, grid, impedance, models, panel, refill, say, sch, stack, unsaid
from ..common import fonts as fonts_mod
from ..common import kicad_cli as kicad_cli_mod
from ..common.git import Git
from ..common.kicad_cli import KicadCli

SIDES = ("base", "head")

# Violation types that compare against the global libraries; meaningless with --fast-checks.
LIBRARY_CHECKS = {"lib_footprint_issues", "lib_footprint_mismatch", "footprint_link_issues",
                  "lib_symbol_issues", "lib_symbol_mismatch"}


def default_cache_dir() -> str:
    base = os.environ.get("KIPR_CACHE_DIR") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "kipr")
    return os.path.join(base, "project-exports")


def layer_file(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


@dataclass
class Side:
    """One revision of one project, checked out under `root` (repo-relative layout)."""
    name: str  # base | head
    sha: str
    root: str | None = None
    blobs: dict = field(default_factory=dict)
    pro: str | None = None  # paths relative to root
    sch: str | None = None
    pcb: str | None = None
    pcb_text: str | None = None  # the board as committed (the checkout's copy may get model fallbacks)
    model_subs: dict = field(default_factory=dict)  # {path in the board: path used for the export}
    model_counts: dict | None = None
    models_missing: list = field(default_factory=list)  # paths in the board that don't exist
    unread: bool = False  # the project is in this revision, but could not be checked out
    board: pcb.PcbFile | None = None
    schem: sch.SchematicSet | None = None
    futures: dict = field(default_factory=dict)
    results: dict = field(default_factory=dict)


class ProjectReview:
    def __init__(self, git: Git, proj: discover.Project, slug: str, out: str, tmp: str, shas: dict,
                 exporter: export.Exporter | None, step: bool, glb: bool, log, fast_checks: bool = False,
                 model_dirs: list[str] | None = None, grid_check: str = "changed", grid_mil: float = 50.0):
        self.git, self.proj, self.slug, self.out = git, proj, slug, out
        self.fonts: fonts_mod.FontSetup | None = None  # shared by all projects of the run (see _run)
        self.checked_out = False
        self.grid_check, self.grid_mil = grid_check, grid_mil
        self.tmp, self.exporter, self.step, self.glb, self.log = tmp, exporter, step, glb, log
        self.fast_checks = fast_checks
        self.model_dirs = model_dirs or []
        self.errors: list[str] = []
        self.timings: dict[str, float] = {}
        self.sides = {s: Side(s, shas[s]) for s in SIDES}
        self.pdir = proj.path

    # -- helpers ---------------------------------------------------------------------------
    def rel(self, *parts) -> str:
        return posixpath.join("p", self.slug, *parts)

    def err(self, msg: str):
        self.errors.append(msg)
        self.log(f"  ! {self.slug}: {msg}")

    def copy(self, src: str, rel: str) -> str:
        dst = os.path.join(self.out, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        return rel

    # -- stages ----------------------------------------------------------------------------
    def checkout_and_parse(self):
        self.checked_out = True
        t0 = time.monotonic()
        for s in self.sides.values():
            pro = self.proj.base_pro if s.name == "base" else self.proj.head_pro
            if pro is None:
                continue
            s.root = os.path.join(self.tmp, self.slug, s.name)
            try:
                paths = discover.checkout_paths(self.git, s.sha, self.proj, s.name)
                self.git.extract(s.sha, paths, s.root)
                s.blobs = self.git.ls_tree(s.sha, paths) if paths else {}
            except Exception as e:  # noqa: BLE001
                self.err(f"cannot check out {s.name}: {e}")
                s.root = None
                s.unread = True
                continue
            stem = posixpath.splitext(pro)[0]
            s.pro = stem + ".kicad_pro" if os.path.isfile(os.path.join(s.root, stem + ".kicad_pro")) else None
            if os.path.isfile(os.path.join(s.root, stem + ".kicad_sch")):
                s.sch = stem + ".kicad_sch"
            if os.path.isfile(os.path.join(s.root, stem + ".kicad_pcb")):
                s.pcb = stem + ".kicad_pcb"
                self.model_fallback(s)
        self.timings["checkout"] = time.monotonic() - t0

    def font_texts(self) -> dict[str, str]:
        """{"<side>:<path>": text} of the checked-out boards, schematics and drawing sheets (what
        kicad-cli lays out text from)."""
        out = {}
        for s in self.sides.values():
            if s.root is None:
                continue
            for p in sorted(s.blobs):
                if p.endswith((".kicad_pcb", ".kicad_sch", ".kicad_wks")):
                    try:
                        with open(os.path.join(s.root, p), encoding="utf-8", errors="replace") as fh:
                            out[f"{s.name}:{p}"] = fh.read()
                    except OSError:
                        pass
        return out

    def font_section(self) -> dict | None:
        """fonts: the faces this project's files use and the ones kicad-cli had to substitute."""
        if self.fonts is None:
            return None
        for s in self.sides.values():
            for r in s.results.values():
                for face, sub in r.font_substitutions.items():
                    self.fonts.mark_missing(face, sub)
        mine = [f for f, v in self.fonts.faces.items()
                if any(x.split(":", 1)[0] in SIDES and self._in_project(x.split(":", 1)[1]) for x in v.get("files", []))]
        for s in self.sides.values():
            for r in s.results.values():
                mine += [f for f in r.font_substitutions if f not in mine]
        if not mine:
            return None
        missing = sorted(f for f in mine if self.fonts.faces.get(f, {}).get("status") == "missing")
        return {"faces": sorted(mine), "missing": missing,
                "warning": fonts_mod.warning_text(missing) or None}

    def _in_project(self, path: str) -> bool:
        return any(path in s.blobs for s in self.sides.values())

    def model_fallback(self, s: Side):
        """Point the export checkout's board at X.step when it names a missing X.wrl (and so on);
        see kipr.project.models. The diffs keep reading the committed text (s.pcb_text)."""
        path = os.path.join(s.root, s.pcb)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                s.pcb_text = fh.read()
            if self.exporter is None:
                return
            text, s.model_subs, s.model_counts, s.models_missing = models.substitute(
                s.pcb_text, os.path.join(s.root, self.pdir), self.model_dirs)
            if s.model_subs:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)
                self.log(f"  {self.slug} {s.name}: {len(s.model_subs)} 3D model path(s) substituted for the export")
        except OSError as e:
            self.err(f"3D model fallback for {s.name}: {e}")

    def start_exports(self):
        if self.exporter is None:
            return
        for s in self.sides.values():
            if s.root is None:
                continue
            layers = []
            if s.pcb:
                layers = self._quick_layers(os.path.join(s.root, s.pcb))
            for job in export.side_jobs(s.pcb, s.sch, layers, step=self.step, glb=self.glb,
                                        fast_checks=self.fast_checks):
                # which models resolve depends on the machine (stock library, env vars), not only on the files
                salt = json.dumps([sorted(s.model_subs.items()), s.model_counts]) if job.name in ("glb", "step") else ""
                s.futures[job.name] = self.exporter.submit(job, s.root, s.blobs, self.pdir, salt=salt)

    @staticmethod
    def _quick_layers(path: str) -> list[str]:
        """Layer names from the board's (layers ...) header without a full parse."""
        with open(path, encoding="utf-8", errors="replace") as fh:
            head = fh.read(200_000)
        m = re.search(r"\(layers\s*((?:\(\s*\d+\s+\"[^\"]+\"[^()]*\)\s*)+)\)", head)
        names = re.findall(r"\(\s*\d+\s+\"([^\"]+)\"", m.group(1)) if m else []
        return names or ["F.Cu", "B.Cu", "F.Mask", "B.Mask", "F.SilkS", "B.SilkS", "F.Paste", "B.Paste",
                         "Edge.Cuts"]

    def parse(self):
        t0 = time.monotonic()
        for s in self.sides.values():
            if s.root is None:
                continue
            if s.pcb:
                try:
                    if s.pcb_text is None:
                        with open(os.path.join(s.root, s.pcb), encoding="utf-8", errors="replace") as fh:
                            s.pcb_text = fh.read()
                    s.board = board_file.load(s.pcb_text)
                except Exception as e:  # noqa: BLE001
                    self.err(f"cannot parse {s.name} board {s.pcb}: {e}")
            if s.sch:
                pdir_abs = os.path.join(s.root, self.pdir)

                def read(rel, _d=pdir_abs):
                    p = os.path.join(_d, rel)
                    if not os.path.isfile(p):
                        return None
                    with open(p, encoding="utf-8", errors="replace") as fh:
                        return fh.read()

                try:
                    s.schem = sch.load_hierarchy(read, posixpath.basename(s.sch), self.proj.name)
                    for e in s.schem.errors:
                        self.err(f"{s.name} schematic: {e}")
                except Exception as e:  # noqa: BLE001
                    self.err(f"cannot parse {s.name} schematic {s.sch}: {e}")
        self.timings["parse"] = time.monotonic() - t0

    def wait_exports(self):
        t0 = time.monotonic()
        for s in self.sides.values():
            for name, fut in s.futures.items():
                try:
                    r = fut.result()
                except Exception as e:  # noqa: BLE001
                    r = export.JobResult(name, False, None, [], f"{e}")
                s.results[name] = r
                if not r.ok:
                    self.err(f"kicad-cli {name} failed for {s.name}: {r.message.strip()[-400:]}")
        self.timings["export_wait"] = time.monotonic() - t0

    def result_file(self, side: Side, job: str, name: str) -> str | None:
        r = side.results.get(job)
        if r is None or not r.ok or name not in r.files:
            return None
        return os.path.join(r.dir, name)

    # -- sections --------------------------------------------------------------------------
    def schematic(self):
        b, h = self.sides["base"], self.sides["head"]
        if b.schem is None and h.schem is None:
            return None
        sheets = diff_sch.diff_schematics(b.schem, h.schem, self.sch_netlists()[0])
        svg_maps = {}
        for s in (b, h):
            r = s.results.get("sch_svg")
            if s.schem is not None and r is not None and r.ok:
                stem = posixpath.basename(s.sch)[: -len(".kicad_sch")]
                svg_maps[s.name] = (r, export.sheet_file_map(r.files, stem, s.schem.sheets))
                missing = [x.id for x in s.schem.sheets if x.id not in svg_maps[s.name][1]]
                if missing:
                    self.err(f"no kicad-cli SVG found for {s.name} sheet(s): {', '.join(missing)}")
        for sh in sheets:
            for side in SIDES:
                path = None
                if side in svg_maps and sh[f"{side}_file"] is not None:
                    r, m = svg_maps[side]
                    f = m.get(sh["id"])
                    if f:
                        path = self.copy(os.path.join(r.dir, f), self.rel("sch", side, sh["id"] + ".svg"))
                sh[side] = path
            if sh["base"] and sh["head"]:
                self.drawn_page(sh)
        return {"sheets": sheets}

    def drawn_page(self, sh: dict) -> None:
        """A page also shows what is not in its file: how many pages there are, the project's text variables, the drawing
        sheet. Says which of them differ, or that the page does and nobody knows why."""
        plots = [os.path.join(self.out, sh[n]) for n in SIDES]
        if export.same_content(*plots) is not False:
            return
        b, h = self.page_inputs("base", sh["id"]), self.page_inputs("head", sh["id"])
        rows = diff_pcb._rows(b, h)
        if not rows and sh["changes"]:
            return  # they say it
        # the same on every sheet: one entry. All that differs, also what `rows` has no room for
        fp = [[k, b.get(k), h.get(k)] for k in sorted({*b, *h}) if b.get(k) != h.get(k)] if rows else [export.content(f) for f in plots]
        only_number = bool(rows) and all(r[0].startswith("page") for r in rows)  # "2 of 5" -> "2 of 6"
        sh["changes"].append({"kind": "other", "what": "modified", "bbox_mm": None, **({"minor": True} if only_number else {}),
                              "detail": "rendered page differs (e.g. page count or text variables in the title block)",
                              "say": say.make("Sheet", rows or [["only the drawn page differs", None, None]]),
                              "_fp": fingerprint.of("page", fp)})
        sh["status"] = "modified"
        sh.update(diff_sch.sheet_counts(sh["changes"]))

    @staticmethod
    def project_file(s) -> dict:
        try:
            data = json.loads(Path(s.root, s.pro).read_text(encoding="utf-8", errors="replace")) if s.pro else {}
        except (OSError, ValueError):
            data = {}
        return data if isinstance(data, dict) else {}

    def text_variables(self, s) -> dict[str, str]:
        var = self.project_file(s).get("text_variables")
        return {str(k): str(v) for k, v in var.items()} if isinstance(var, dict) else {}

    def page_inputs(self, side: str, sheet_id: str) -> dict[str, str]:
        """{what: value} of what a schematic page shows that is not in the sheet's file."""
        s = self.sides[side]
        sheets = s.schem.sheets if s.schem else []
        me = next((x for x in sheets if x.id == sheet_id), None)
        if me is None:
            return {}
        out = {"page number": me.page, "pages": str(len(sheets))}
        data = self.project_file(s)
        name = (data.get("schematic") or {}).get("page_layout_descr_file") if isinstance(data.get("schematic"), dict) else None
        frame = ""
        if isinstance(name, str) and name:
            path = discover.resolve(name, self.pdir)  # None: outside the repository
            try:
                frame = Path(s.root, path).read_text(encoding="utf-8", errors="replace") if path else ""
            except OSError:
                pass
            out["drawing sheet"] = name + (f" ({fingerprint.of(frame)[:6]})" if frame else "")
        var = self.text_variables(s)
        text = "\n".join([frame, *(x.raw for x in [*me.symbols, *me.elements, *me.subsheets]), *(t for _, t in me.rest)])
        for _ in range(3):  # a variable in a variable
            text += "\n".join(v for k, v in var.items() if f"${{{k}}}" in text)
        out |= {f"${{{k}}}": v or "empty" for k, v in var.items() if f"${{{k}}}" in text}
        return out

    def pcb_section(self, changes):
        b, h = self.sides["base"], self.sides["head"]
        if b.board is None and h.board is None:
            return None
        ref = h.board or b.board
        eb = ref.edge_box
        board = {
            "size_mm": [round(eb[2] - eb[0], 4), round(eb[3] - eb[1], 4)] if eb else None,
            "origin_mm": [round(eb[0], 4), round(eb[1], 4)] if eb else None,
            "gerber_origin_mm": [0, 0],
            "thickness_mm": ref.thickness,
            "copper_layers": len(ref.copper),
            "mask_color": (ref.stackup.get("F.Mask") or {}).get("color", "").lower() or None,
            "silk_color": (ref.stackup.get("F.SilkS") or {}).get("color", "").lower() or None,
            "finish": ref.stackup.get("copper_finish"),
        }
        for s in (b, h):
            if s.board is not None:
                sb = s.board.edge_box
                board[s.name] = {"size_mm": [round(sb[2] - sb[0], 4), round(sb[3] - sb[1], 4)] if sb else None,
                                 "origin_mm": [round(sb[0], 4), round(sb[1], 4)] if sb else None,
                                 "thickness_mm": s.board.thickness, "copper_layers": len(s.board.copper),
                                 "copper_z_mm": stack.copper_heights(s.board)}
        # files per side
        files = {}
        for s in (b, h):
            if s.board is None:
                continue
            stem = posixpath.basename(s.pcb)[: -len(".kicad_pcb")]
            fs = {"gerber": {}, "svg": {}, "drill": {}}
            r = s.results.get("gerbers")
            if r is not None and r.ok:
                m = export.layer_file_map(r.files, stem, s.board.layers, ".gbr")
                renames = {}
                for lay, f in m.items():
                    fs["gerber"][lay] = self.copy(os.path.join(r.dir, f), self.rel("pcb", s.name, layer_file(lay) + ".gbr"))
                    renames[posixpath.basename(f)] = layer_file(lay) + ".gbr"
                job = next((f for f in r.files if f.endswith(".gbrjob")), None)
                if job:
                    fs["gbrjob"] = self._write_gbrjob(os.path.join(r.dir, job), renames, s.name)
            r = s.results.get("pcb_svg")
            if r is not None and r.ok:
                for lay, f in export.layer_file_map(r.files, stem, s.board.layers, ".svg").items():
                    fs["svg"][lay] = self.copy(os.path.join(r.dir, f), self.rel("pcb", s.name, layer_file(lay) + ".svg"))
            r = s.results.get("drill")
            if r is not None and r.ok:
                for f in (x for x in r.files if x.endswith(".drl")):
                    with open(os.path.join(r.dir, f), encoding="utf-8", errors="replace") as fh:
                        kind = stack.drill_layer(f, fh.read(4000), s.board.copper)
                    if kind and kind not in fs["drill"]:
                        fs["drill"][kind] = self.copy(os.path.join(r.dir, f), self.rel("pcb", s.name, layer_file(kind) + ".drl"))
            pos = self.result_file(s, "pos", "pos.csv")
            if pos:
                fs["pos"] = self.copy(pos, self.rel("pcb", s.name, "pos.csv"))
            files[s.name] = fs
        touched = diff_pcb.touched_layers(changes)
        order = []
        for s in (h, b):
            if s.board is not None:
                for ly in s.board.layers:
                    if ly["name"] not in order:
                        order.append(ly["name"])
        order = pcb.stack_order(order)  # a layer only one side has would land after the other's B.Cu
        present = {s.name: {ly["name"] for ly in s.board.layers} if s.board else set() for s in (b, h)}
        spans = {s.name: self._blind_spans(s, files.get(s.name)) for s in (b, h)}
        layers = []
        said = None
        origin = board.get("gerber_origin_mm") or (0, 0)

        def entry(lid, kind, side, sources):
            st_sem = lid in touched
            e = {"id": lid, "kind": kind, "side": side}
            inb, inh = (lid in present[sn] or lid in ("PTH", "NPTH") or lid in spans[sn] for sn in SIDES)
            if b.board is None or not inb:
                status = "added"
            elif h.board is None or not inh:
                status = "removed"
            else:
                same = None
                bf, hf = sources("base"), sources("head")
                if bf and hf:
                    same = export.same_content(os.path.join(self.out, bf), os.path.join(self.out, hf))
                status = ("modified" if not same else "unchanged") if same is not None else (
                    "modified" if st_sem else "unchanged")
            e["status"] = status
            e["semantic_changes"] = sum(1 for c in changes if lid in (c.get("layers") or [])
                                        or lid in (c.get("holes") or []))
            if status == "modified":
                here = [c for c in changes if lid in (c.get("layers") or []) and not c.get("minor")]
                quiet = [c for c in here if (c.get("refill") or {}).get("quiet")]
                at = None
                if sources("base") and sources("head"):
                    skip = frozenset().union(*(x.get(lid, ()) for c in quiet for x in c.get("_edges", ())))
                    plots = [os.path.join(self.out, sources(sn)) for sn in SIDES]
                    try:
                        bits = areas.differences(*plots)
                        at = areas.places(bits and [x for x in bits if x.edge not in skip], origin)
                        nonlocal said
                        said = said or unsaid.Said(changes, self.zones, [s.board for s in self.sides.values() if s.board is not None])
                        e["_left"] = unsaid.layer(said, lid, bits, lambda: [export.content(f) for f in plots], origin)
                    except OSError:
                        pass
                if at is not None:
                    e["areas"] = at
                if quiet and (len(quiet) == len(here) if at is None else not at["count"]):
                    e["refilled"] = True  # its zones were filled again, nobody can see where
            if kind in pcb.DOC_KINDS:
                # notes and drawings often sit outside the board: where they are, for the frame and report crop
                ext = []
                for sn in SIDES:
                    f = sources(sn)
                    if f:
                        try:
                            with open(os.path.join(self.out, f), encoding="utf-8", errors="replace") as fh:
                                ext.append(export.gerber_extent(fh.read(), board.get("gerber_origin_mm") or (0, 0)))
                        except OSError:
                            pass
                e["extent_mm"] = export.union_box(ext)
            for sn in SIDES:
                fs = files.get(sn)
                if fs is None or (sn == "base" and status == "added") or (sn == "head" and status == "removed"):
                    e[sn] = None
                elif kind == "drill":
                    e[sn] = {"gerber": fs["drill"].get(lid), "svg": None}
                else:
                    e[sn] = {"gerber": fs["gerber"].get(lid), "svg": fs["svg"].get(lid)}
            return e

        for lid in order:
            layers.append(entry(lid, pcb.layer_kind(lid), pcb.layer_side(lid),
                                lambda sn, _l=lid: (files.get(sn) or {}).get("gerber", {}).get(_l)))
        for lid in ("PTH", "NPTH"):
            has = any(lid in (files.get(sn) or {}).get("drill", {}) for sn in SIDES) or any(
                s.board is not None and any(lid in f.holes for f in s.board.footprints) for s in (b, h)) or (
                lid == "PTH" and any(s.board is not None and any(i.kind == "via" for i in s.board.items)
                                     for s in (b, h)))
            if has:
                layers.append(entry(lid, "drill", "none",
                                    lambda sn, _l=lid: (files.get(sn) or {}).get("drill", {}).get(_l)))
        pairs = stack.spans([x for x in order if x.endswith(".Cu")])
        for lid in [k for k in pairs if k in spans["base"] | spans["head"]]:
            # blind and buried vias: a file for each pair of layers
            e = entry(lid, "drill", "none", lambda sn, _l=lid: (files.get(sn) or {}).get("drill", {}).get(_l))
            layers.append({**e, "span": pairs[lid]})
        gbrjob = {sn: (files.get(sn) or {}).get("gbrjob") for sn in SIDES}
        pos = {sn: (files.get(sn) or {}).get("pos") for sn in SIDES}
        return {"board": board, "layers": layers, "gbrjob": gbrjob, "pos": pos, "changes": changes,
                "minor_groups": diff_pcb.minor_groups(changes)}

    @staticmethod
    def _blind_spans(s, files) -> set[str]:
        """The drill layers of a side that don't go through the whole board: of its drill files and its vias."""
        ids = set((files or {}).get("drill", {}))
        if s.board is not None:
            ids |= {stack.span_id(i.layers[0], i.layers[-1], s.board.copper) for i in s.board.items if i.kind == "via" and i.layers}
        return ids - {"PTH", "NPTH"}

    def _write_gbrjob(self, src: str, renames: dict, side: str) -> str:
        rel = self.rel("pcb", side, "board.gbrjob")
        try:
            with open(src, encoding="utf-8") as fh:
                data = json.load(fh)
            for fa in data.get("FilesAttributes", []):
                fa["Path"] = renames.get(fa.get("Path"), fa.get("Path"))
            dst = os.path.join(self.out, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
        except (OSError, ValueError) as e:
            self.err(f"cannot rewrite {side} gbrjob: {e}")
            return self.copy(src, rel)
        return rel

    def pcba3d(self, components):
        b, h = self.sides["base"], self.sides["head"]
        if b.board is None and h.board is None:
            return None
        res = {}
        for s in (b, h):
            d = {}
            for job, fname, ext in (("glb", "board.glb", "glb"), ("step", "board.step", "step")):
                f = self.result_file(s, job, fname)
                if f:
                    d[ext] = self.copy(f, self.rel("3d", f"{s.name}.{ext}"))
            res[s.name] = d or None
        res["frame"] = {"units": "m", "up": "+y", "x": "kicad_x / 1000", "z": "kicad_y / 1000",
                        "origin_mm": [0, 0]}
        res["components"] = components
        res["models"] = {}
        for s in (b, h):
            if s.board is None or s.model_counts is None:
                res["models"][s.name] = None
                continue
            refs: dict = {}
            for f in s.board.footprints:
                for m in f.models:
                    if m["path"] in s.model_subs:
                        refs.setdefault(m["path"], []).append(f.ref)
            res["models"][s.name] = {
                **s.model_counts,
                "substitutions": [{"from": k, "to": v, "refs": sorted(refs.get(k, []), key=diff_pcb.natural_key)}
                                  for k, v in sorted(s.model_subs.items())],
                "missing_models": models.missing_models(s.name, {x.name: x.models_missing for x in (b, h)}, components),
            }
        return res

    def bom(self):
        b, h = self.sides["base"], self.sides["head"]
        if b.schem is None and h.schem is None:
            return None
        res = diff_sch.diff_bom(b.schem.components() if b.schem else None,
                                h.schem.components() if h.schem else None)
        res["csv"] = {}
        for s in (b, h):
            f = self.result_file(s, "bom", "bom.csv")
            res["csv"][s.name] = self.copy(f, self.rel("bom", f"{s.name}.csv")) if f else None
        return res

    def sch_netlists(self):
        """({side: {net: pins}}, {side: copied file}) from kicad-cli's schematic netlists (parsed once)."""
        if getattr(self, "_sch_nets", None) is None:
            nets, files = {}, {}
            for s in self.sides.values():
                f = self.result_file(s, "netlist", "netlist.net")
                if f:
                    files[s.name] = self.copy(f, self.rel("netlist", f"{s.name}.net"))
                    try:
                        with open(f, encoding="utf-8", errors="replace") as fh:
                            nets[s.name] = diff_net.parse_kicad_netlist(fh.read())
                    except Exception as e:  # noqa: BLE001
                        self.err(f"cannot parse {s.name} netlist: {e}")
            self._sch_nets = (nets, files)
        return self._sch_nets

    def netlist(self):
        b, h = self.sides["base"], self.sides["head"]
        if not (b.sch or h.sch):
            return None  # a board without a schematic (a panel): its nets are the copies' nets
        nets, files = (dict(x) for x in self.sch_netlists())
        exists = {s.name: s.root is not None for s in (b, h)}
        source = "schematic"
        if not all(n in nets or not exists[n] for n in SIDES) or not nets:
            boards = {s.name: s.board for s in (b, h) if s.board is not None}
            if not boards:
                return None
            source = "board"
            nets = {n: diff_net.netlist_from_board(bd) for n, bd in boards.items()}
        res = diff_net.diff_netlists(nets.get("base"), nets.get("head"))
        res["source"] = source
        res["files"] = {n: files.get(n) for n in SIDES}
        res["base_count"] = len(nets.get("base") or {})
        res["head_count"] = len(nets.get("head") or {})
        return res

    def find(self):
        """{side: path of its part and net index} (kipr.project.find), None for a side without one."""
        nets = self.sch_netlists()[0]
        out = {}
        for s in self.sides.values():
            out[s.name] = None
            if s.schem is None and s.board is None:
                continue
            try:
                on_board = diff_net.netlist_from_board(s.board) if s.board is not None else {}
                for n in find.net_names(s.pcb_text or "") if s.board is not None else ():
                    on_board.setdefault(n, set())  # copper that no pad is on
                data = find.index(s.schem, nets.get(s.name) or on_board, on_board)
                rel = self.rel("find", f"{s.name}.json")
                dst = os.path.join(self.out, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
                out[s.name] = rel
            except Exception as e:  # noqa: BLE001  search is an extra: never fail the project
                self.err(f"part and net index of {s.name} failed: {e}")
        return out

    @staticmethod
    def uuids(s: Side, kind: str) -> set[str] | None:
        """The uuids of everything in a side's schematic (ERC) or board (DRC); None without the file."""
        if kind == "erc":
            return set(diff_net.sheet_uuids(s.schem.sheets)) if s.schem is not None else None
        return set(re.findall(r'\(uuid "?([0-9a-fA-F-]{36})', s.pcb_text)) if s.pcb_text else None

    @staticmethod
    def single_parts(s: Side, kind: str) -> set[tuple[str, str]]:
        """The references that a side's schematic (ERC) or board (DRC) has exactly once, each with what it is."""
        if kind == "erc":
            parts = [(sym.ref, f"{sym.lib_id} {sym.value}") for sh in s.schem.sheets for sym in sh.symbols] if s.schem else []
        else:
            parts = [(f.ref, f"{getattr(f, 'lib_id', '')} {getattr(f, 'value', '')}") for f in s.board.footprints] if s.board else []
        refs = Counter(r for r, _what in parts)
        return {(r, what) for r, what in parts if refs[r] == 1 and r and not r.endswith("?") and what.split(" ")[0]}  # not known what it is: no

    def boards(self) -> tuple | None:
        """Base's and head's board as the comparison of findings wants them, None when one is missing."""
        if getattr(self, "_boards", None) is None:
            try:
                self._boards = [existing.Board(parse(self.sides[n].pcb_text)) for n in SIDES] if all(self.sides[n].pcb_text for n in SIDES) else []
            except Exception as e:  # noqa: BLE001  then it is not known, and nothing is called existing for it
                self.err(f"cannot compare the copper of the boards: {e}")
                self._boards = []
        return tuple(self._boards) or None

    def circuits(self) -> tuple:
        """Base's and head's circuit (existing.circuit), None for one that is not known."""
        out = []
        for n in SIDES:
            s, f = self.sides[n], self.result_file(self.sides[n], "netlist", "netlist.net")
            text = Path(f).read_text(encoding="utf-8", errors="replace") if f and s.schem is not None else ""
            out.append(existing.circuit(s.schem.sheets, text) if text else None)
        return tuple(out)

    def checks(self, font_missing=()):
        """ERC/DRC deltas. DRC violations with text in a face from `font_missing` (not available to
        kicad-cli) get font_dependent: [faces]. When only head has a result nothing is called new
        (diff_net.not_compared)."""
        out = {}
        for kind in ("erc", "drc"):
            parsed, report = {}, {}
            unknown, scaled = set(), False
            for s in self.sides.values():
                if s.unread:
                    unknown.add(s.name)
                    report[s.name] = None
                    continue
                if s.root is None or (kind == "erc" and not s.sch) or (kind == "drc" and not s.pcb):
                    parsed[s.name] = []
                    report[s.name] = None
                    continue
                f = self.result_file(s, kind, f"{kind}.json")
                if f is None:
                    unknown.add(s.name)
                    report[s.name] = None
                    continue
                report[s.name] = self.copy(f, self.rel("checks", f"{kind}.{s.name}.json"))
                try:
                    with open(f, encoding="utf-8") as fh:
                        parsed[s.name] = diff_net.parse_report(fh.read(), kind)
                    if self.fast_checks:
                        parsed[s.name] = [v for v in parsed[s.name] if v["type"] not in LIBRARY_CHECKS]
                    if kind == "erc" and s.schem is not None and s.schem.sheets:
                        page = max(max(x.size_mm) for x in s.schem.sheets)
                        if diff_net.fix_erc_scale(parsed[s.name], page):
                            scaled = True
                    if kind == "erc":
                        diff_net.locate_erc(parsed[s.name], s.schem.sheets if s.schem else [])
                    else:
                        diff_net.locate_drc(parsed[s.name], s.board)
                except (ValueError, OSError) as e:
                    self.err(f"cannot read {s.name} {kind.upper()} report: {e}")
                    unknown.add(s.name)
            if "head" in unknown or all(report[n] is None for n in SIDES):
                out[kind] = None
                continue
            d = diff_net.not_compared(parsed["head"]) if "base" in unknown else diff_net.check_delta(
                parsed["base"], parsed["head"], base_ids=self.uuids(self.sides["base"], kind), head_ids=self.uuids(self.sides["head"], kind),
                parts={r for r, _what in self.single_parts(self.sides["base"], kind) & self.single_parts(self.sides["head"], kind)},
                boards=self.boards if kind == "drc" else None, circuits=self.circuits if kind == "erc" else None)
            d["report"] = report
            if kind == "drc" and font_missing:
                n = 0
                for side, key in (("head", "new"), ("base", "fixed")):
                    s = self.sides[side]
                    if s.pcb_text and d[key]:
                        try:
                            n += fonts_mod.mark_font_dependent(d[key], fonts_mod.text_index(s.pcb_text, font_missing))
                        except Exception as e:  # noqa: BLE001
                            self.err(f"cannot match DRC items to font faces ({side}): {e}")
                d["font_dependent"] = n
            if scaled:
                d["pos_scale_fixed"] = 100
            if self.fast_checks:
                d["libraries"] = "project"  # global libraries not loaded, library checks dropped
            out[kind] = d
        return out

    def grid(self):
        """checks.grid: schematic items off the connection grid (see kipr.project.grid)."""
        b, h = self.sides["base"], self.sides["head"]
        try:
            unknown = b.schem is None and (b.unread or b.sch is not None)  # base has one that could not be read
            return grid.check(b.schem, h.schem, self.pdir, self.grid_check, self.grid_mil, base_known=not unknown)
        except Exception as e:  # noqa: BLE001
            self.err(f"schematic grid check failed: {e}")
            return None

    def impedance(self):
        """checks.impedance: net classes with an impedance target, Z per layer and width (kipr.project.impedance)."""
        sides = {}
        for s in self.sides.values():
            if s.root is None or not s.pcb or s.pcb_text is None:
                sides[s.name] = None
                continue
            pro = os.path.join(s.root, s.pro) if s.pro and os.path.isfile(os.path.join(s.root, s.pro)) else None
            sides[s.name] = (os.path.join(s.root, s.pcb), pro, s.pcb_text)
        t0 = time.monotonic()
        try:
            return impedance.check(sides, self.err, base_known=not self.sides["base"].unread)
        except Exception as e:  # noqa: BLE001  a review aid: never fail the project
            self.err(f"impedance check failed: {e}")
            return None
        finally:
            self.timings["impedance"] = time.monotonic() - t0

    def kind(self) -> tuple[str, dict | None]:
        """("project" | "panel" | "board", the panel object or None): see kipr.project.panel."""
        if any(s.sch for s in self.sides.values()):
            return "project", None
        s = self.sides["head"] if self.sides["head"].board is not None else self.sides["base"]
        det = panel.detect(s.board, self.proj.name, self.pdir)
        if det is None:
            return ("board" if s.board is not None else "project"), None
        srcs, config = [], None
        try:
            srcs = panel.sources(self.git, s.sha, s.pcb, s.board)
            config = panel.config_file(self.git.ls_tree(s.sha, [self.pdir] if self.pdir else None), self.pdir,
                                       self.proj.name)
        except Exception as e:  # noqa: BLE001  a review aid: never fail the project
            self.err(f"panel source lookup failed: {e}")
        return "panel", panel.info(det, s.board, srcs, config)

    # -- main ------------------------------------------------------------------------------
    def run(self) -> dict:
        t0 = time.monotonic()
        if not self.checked_out:  # _run checks every project out first (fonts), then runs them
            self.checkout_and_parse()
        self.start_exports()
        self.parse()
        b, h = self.sides["base"], self.sides["head"]
        t1 = time.monotonic()
        kind, pinfo = self.kind()
        pcb_changes, components = [], []
        if b.board is not None or h.board is not None:
            for s in (b, h):
                if s.board is not None:
                    stem = s.pcb.rsplit("/", 1)[-1].removesuffix(".kicad_pcb") if s.pcb else ""
                    board_file.resolve(s.board, {"FILENAME": stem + ".kicad_pcb", "PROJECTNAME": stem} | self.text_variables(s))
            empty = pcb.PcbFile([], [], {}, [], [], [], {}, None, {}, None, {})
            pcb_changes, components = diff_pcb.diff_boards(b.board or empty, h.board or empty)
            if kind == "panel":
                pcb_changes, components = panel.annotate(pcb_changes, components, b.board or empty, h.board or empty)
                pcb_changes = diff_pcb.sort_changes(pcb_changes)
            self.zones = [refill.Zones(s.pcb_text) if s.board is not None and s.pcb_text else None for s in (b, h)] if any(c.get("_zone") for c in pcb_changes) else None
            refill.annotate(pcb_changes, b.pcb_text, h.pcb_text, self.err, self.zones)
        self.timings["diff"] = time.monotonic() - t1
        self.wait_exports()
        t2 = time.monotonic()
        doc = {"slug": self.slug, "name": self.proj.name, "path": self.proj.path, "status": self.proj.status,
               "kind": kind, "panel": pinfo, "reasons": self.proj.reasons}
        schematic = self.schematic()
        pcbs = self.pcb_section(pcb_changes)
        p3d = self.pcba3d(components)
        bom = self.bom()
        net = self.netlist()
        t3 = time.monotonic()
        found = self.find()
        self.timings["find"] = time.monotonic() - t3
        fonts = self.font_section()
        checks = self.checks((fonts or {}).get("missing") or ())
        checks["grid"] = self.grid()
        checks["impedance"] = self.impedance()
        self.timings["assemble"] = time.monotonic() - t2
        self.timings["total"] = time.monotonic() - t0
        comp_count = {"added": 0, "removed": 0, "moved": 0, "changed": 0, "minor": 0}
        for c in components:
            if c.get("minor"):
                comp_count["minor"] += 1
            elif c["status"] in ("moved", "rotated"):
                comp_count["moved"] += 1
            elif c["status"] in comp_count:
                comp_count[c["status"]] += 1
        if not components and bom:  # no board: count from the schematic
            for r in bom["rows"]:
                if r["status"] in comp_count:
                    comp_count[r["status"]] += 1
        doc["summary"] = {
            # smart: sheets whose only changes move things (sheets_moved) are not counted as changed
            "sheets_changed": sum(1 for s in (schematic or {}).get("sheets", [])
                                  if s["status"] != "unchanged" and not s.get("moved_only")),
            "sheets_moved": sum(1 for s in (schematic or {}).get("sheets", []) if s.get("moved_only")),
            "sch_moved": sum(s["counts"]["moved"] for s in (schematic or {}).get("sheets", [])),
            "layers_changed": sum(1 for ly in (pcbs or {}).get("layers", []) if ly["status"] != "unchanged"),
            "components": comp_count,
            "nets_changed": len((net or {}).get("changes", [])),
            # null also when base has no result to compare with: then nobody knows what is new
            **{k: {"new": len(checks[k]["new"]), "fixed": len(checks[k]["fixed"])} if checks.get(k) and checks[k]["compared"] else None
               for k in ("erc", "drc")},
            "grid": {"count": checks["grid"]["count"], "points": checks["grid"]["points"]} if checks.get("grid") else None,
            "impedance": {**checks["impedance"]["count"], "solver": checks["impedance"].get("solver")}
            if checks.get("impedance") else None,
            "fonts_missing": len((fonts or {}).get("missing") or []),
            "panel": panel.summary(pcb_changes) if kind == "panel" else None,
        }
        doc.update({"schematic": schematic, "pcb": pcbs, "pcba3d": p3d, "bom": bom, "netlist": net, "find": found,
                    "checks": checks, "fonts": fonts, "info": self.info(), "errors": self.errors,
                    "timings_s": {k: round(v, 3) for k, v in self.timings.items()},
                    "exports": self.export_stats()})
        doc["changes_once"] = say.once(doc)
        doc["change_list"] = changelist.build(doc)
        changelist.strip(doc)
        return doc

    def info(self):
        out = {}
        for s in self.sides.values():
            tb = {}
            if s.schem is not None and s.schem.sheets:
                tb.update(s.schem.sheets[0].title)
            if s.board is not None:
                tb.update({k: v for k, v in s.board.title.items() if v})
            out[s.name] = tb or None
        return out

    def export_stats(self):
        out = {}
        for s in self.sides.values():
            for name, r in s.results.items():
                out.setdefault(name, {})[s.name] = {"ok": r.ok, "cached": r.cached, "seconds": round(r.seconds, 2)}
        return out


def unique_slug(name: str, used: set) -> str:
    base = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-") or "project"
    s, i = base, 2
    while s in used:
        s, i = f"{base}-{i}", i + 1
    used.add(s)
    return s


def run(repo: str, base: str, head: str, out: str, patterns=None, kicad_cli: str | None = None,
        jobs: int = 4, cache_dir: str | None = None, step: bool = False, glb: bool = True,
        repo_url: str | None = None, no_export: bool = False, fast_checks: bool = False, log=print,
        significant_fields: str | None = None, grid_check: str = "changed", grid_mil: float = 50.0,
        font_dirs=(), fetch_fonts: bool = True, font_cache: str | None = None, pr_number: int | None = None) -> dict:
    """`significant_fields`: see kipr.project.classify (None = the defaults). `grid_check`:
    changed | all | off, `grid_mil`: the schematic connection grid (see kipr.project.grid).
    `font_dirs`: font files for kicad-cli; `fetch_fonts`: download faces that are still missing
    from Google Fonts into `font_cache` (see kipr.common.fonts)."""
    if grid_check not in grid.MODES:
        raise ValueError(f"grid_check must be one of {', '.join(grid.MODES)}")
    if not grid_mil > 0:
        raise ValueError("grid_mil must be > 0")
    cfg = classify.Config.from_option(significant_fields)
    prev = classify.set_active(cfg)
    try:
        return _run(repo, base, head, out, patterns, kicad_cli, jobs, cache_dir, step, glb, repo_url,
                    no_export, fast_checks, log, cfg, grid_check, grid_mil, list(font_dirs or ()), fetch_fonts,
                    font_cache, pr_number)
    finally:
        classify.set_active(prev)


def _run(repo, base, head, out, patterns, kicad_cli, jobs, cache_dir, step, glb, repo_url, no_export,
         fast_checks, log, cfg, grid_check="changed", grid_mil=50.0, font_dirs=(), fetch_fonts=True,
         font_cache=None, pr_number=None) -> dict:
    git = Git(repo)
    shas = {"base": git.rev(base), "head": git.rev(head)}
    os.makedirs(out, exist_ok=True)
    top_errors = []
    cli = None
    exe = None if no_export else kicad_cli_mod.find(kicad_cli)
    if exe:
        cli = KicadCli(os.path.abspath(exe))
    elif not no_export:
        top_errors.append("kicad-cli not found: no SVG/gerber/3D exports, netlist taken from the board, "
                          "no ERC/DRC (use --kicad-cli or $KIPR_KICAD_CLI)")
    exporter = export.Exporter(cli, cache_dir or default_cache_dir(), jobs) if cli else None
    model_dirs = models.stock_model_dirs(cli.exe) if cli else []
    projects = discover.find_projects(git, shas["base"], shas["head"], patterns)
    log(f"kipr project: {len(projects)} changed project(s) between {shas['base'][:7]} and {shas['head'][:7]}")
    url = repo_url or git.github_url()
    doc = {
        "version": 1,
        "tool": {"name": "kipr", "version": __version__, "kicad": cli.version if cli else None,
                 "stock_3d_models": bool(model_dirs) if cli else None,
                 "significant_fields": list(cfg.significant),
                 "grid_check": grid_check, "sch_grid_mil": grid_mil},
        "base": {"sha": shas["base"], "ref": base, "short": shas["base"][:7]},
        "head": {"sha": shas["head"], "ref": head, "short": shas["head"][:7]},
        "repo": {"url": url, "blob": f"{url}/blob/{{sha}}/{{path}}" if url else None},
        "pr": pr_number,
        "projects": [],
        "errors": top_errors,
    }
    for d in font_dirs:
        if not os.path.exists(d):
            top_errors.append(f"font directory {d} does not exist")
    tmp = tempfile.mkdtemp(prefix="kipr-project-")
    used: set = set()
    font_setup = None
    try:
        reviews = []
        for proj in projects:
            slug = unique_slug(proj.name, used)
            pr = ProjectReview(git, proj, slug, out, tmp, shas, exporter, step, glb, log, fast_checks, model_dirs,
                               grid_check, grid_mil)
            try:
                pr.checkout_and_parse()
            except Exception:  # noqa: BLE001  run() reports it
                pr.checked_out = False
            reviews.append(pr)
        if exporter:
            # every face the changed projects use must be installed before the first export
            texts = {}
            for pr in reviews:
                texts.update(pr.font_texts())
            need, embedded = fonts_mod.needed_faces(texts)
            font_setup = fonts_mod.setup(need, embedded, os.path.join(tmp, ".fonts"),
                                         [d for d in font_dirs if os.path.exists(d)], fetch_fonts, font_cache, log)
            exporter.env, exporter.env_salt = font_setup.env, font_setup.fingerprint
            for face, v in sorted(font_setup.faces.items()):
                log(f"font '{face}': {v['status']}")
        for pr in reviews:
            pr.fonts = font_setup
            proj, slug = pr.proj, pr.slug
            log(f"- {proj.path or '.'} ({proj.status}) -> p/{slug}")
            try:
                doc["projects"].append(pr.run())
            except Exception as e:  # noqa: BLE001  never crash the whole review for one project
                traceback.print_exc()
                doc["projects"].append({"slug": slug, "name": proj.name, "path": proj.path, "status": proj.status,
                                        "kind": None, "panel": None, "summary": None, "schematic": None, "pcb": None, "pcba3d": None,
                                        "bom": None, "netlist": None, "find": None, "change_list": None, "checks": {"erc": None, "drc": None, "grid": None, "impedance": None}, "fonts": None,
                                        "errors": pr.errors + [f"internal error: {e!r}"]})
    finally:
        if exporter:
            exporter.close()
        shutil.rmtree(tmp, ignore_errors=True)
    if font_setup is not None:
        doc["fonts"] = font_setup.report()
        doc["fonts"]["warning"] = fonts_mod.warning_text(font_setup.missing()) or None
        doc["fonts"]["fetch"] = bool(fetch_fonts)
        top_errors.extend(font_setup.errors)
    else:
        doc["fonts"] = None
    with open(os.path.join(out, "project-review.json"), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, ensure_ascii=False)
    return doc

