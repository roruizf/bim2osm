"""bim2osm: from building documentation (IFC, PDF, DWG) to an EnergyPlus-clean OpenStudio geometry model.

A project is a folder with a project.json. <project> is a path, or a bare name that lives in the workspace
(<workspace>/projects/<name>; `bim2osm workspace init` creates it, BIM2OSM_WORKSPACE overrides it).
The workflow has 6 phases: 1 Open the project, 2 Read the building, 3 Fix outlines and verticals, 4 Draw the rooms,
5 Define openings, shading and zones, 6 Compile, audit and deliver. New projects (format 2) have one folder per
phase: 00-inputs, 01-open_project … 06-model, 98-log, 99-work.
Resume with `bim2osm status <p>` and `bim2osm run <p> --from <phase>`. `bim2osm migrate <p>` converts a
format 1 project (F0-project-card/, F1-understand/…). Format 0 projects (work/, method/, delivery/) keep working.
"""

import argparse
import json
import sys
from pathlib import Path

from bim2osm import __version__
from bim2osm.layout import config_path, phase_label, phase_number, schema_of


def _project(arg: str) -> Path:
    """A project argument: a path, or a bare name in the workspace (bim2osm.workspace)."""
    from bim2osm.workspace import resolve

    return resolve(arg)


# Not built yet: name -> (help, deliverable that builds it)
PENDING: dict[str, tuple[str, str]] = {}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bim2osm", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"bim2osm {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, (help_text, deliverable) in PENDING.items():
        p = sub.add_parser(name, help=f"{help_text} [not built yet: {deliverable}]")
        p.add_argument("args", nargs="*")

    p = sub.add_parser("ingest", help="copy source files into the project's inputs folder (00-inputs/<type>/) with sha256sums.txt and "
                       "inventory.md; creates the project when new; IfcSite checks; --reference, --remove")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("files", type=Path, nargs="*")
    p.add_argument("--force", action="store_true", help="replace an input that is already there with another hash")
    p.add_argument("--reference", type=Path, nargs="+", default=[], metavar="FILE_OR_DIR",
                   help="copy to <inputs>/reference/ (a directory recursively, under its own name), any extension; "
                        "never read as the building IFC")
    p.add_argument("--remove", nargs="+", default=[], metavar="INPUTS_PATH",
                   help="take an input out (path relative to the inputs folder, a file or a folder): moved to "
                        "99-work/removed-inputs/, its sha256sums.txt line dropped, inventory rewritten")
    p = sub.add_parser("dossier", help="phase 1: building and project dossier -> dossier.json (99-work) + review.html and project_summary.pdf in the phase 1 revision")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--out", type=Path, default=None, help="folder for both files (default: work folder + the phase 1 revision)")
    p = sub.add_parser("handedits", help="phase 6 visual check: the modeller's hand edits of the delivered OSM -> "
                       "hand-edits.yaml; --apply keeps them (IFC overrides + a patch replayed after each compile)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--apply", action="store_true", help="write the overrides into project.json and the patch")
    p = sub.add_parser("model-report", help="phase 6 model report: how the model was made and what it is -> "
                       "model-report.pdf in the latest phase 6 revision")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--out", type=Path, default=None, help="PDF path (default: the latest phase 6 revision; the report of "
                                                          "an approved revision is not rewritten)")
    p = sub.add_parser("envelope-check", help="phases 5 and 6: measured check: every opening and shading element of the IFC "
                       "against the OSM -> 99-work/agent/envelope/ (CSV, facade elevations, shading plan)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--osm", type=Path, default=None, help="OSM to check (default: the compile copy's building.osm)")
    p.add_argument("--refresh", action="store_true", help="read the IFC again (the inventory is cached by IFC hash)")
    p = sub.add_parser("programme", help="phase 2 programme from the IfcSpace of ifcplan -> the next phase 2 revision (CSV, Excel, "
                       "registers, exclusions, checks, plans with rooms)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--rev", default=None, help="revision folder name (default: the next free one)")
    p.add_argument("--out", type=Path, default=None, help="folder (default: the phase 2 revision folder)")
    p.add_argument("--no-images", action="store_true", help="skip the plan images")
    p = sub.add_parser("workspace", help="where projects live: `init [path]` creates the workspace and records it in "
                       "~/.config/bim2osm/config.yaml; `list` shows its projects; `where` prints its path")
    p.add_argument("action", choices=["init", "list", "where"])
    p.add_argument("path", nargs="?", type=Path, help="init: the workspace folder (default ~/bim2osm-workspace)")
    p = sub.add_parser("migrate", help="bring a project made by an earlier version of bim2osm (format 1) to the current folder layout (numbered phase "
                       "folders, rev-01 revisions); --to-workspace also moves it into the workspace. Approved files are not changed")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--dry-run", action="store_true", help="list the moves and rewrites, touch nothing")
    p.add_argument("--to-workspace", action="store_true", help="move the project into <workspace>/projects/ first")
    p = sub.add_parser("status", help="gates and the last run/editor times; rewrites the project's README.md")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p = sub.add_parser("approve", help="close the gate of phase(s): copy the latest revision to the "
                       "phase folder, hashes in 98-log/state.yaml, README.md")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("subphases", nargs="+", metavar="phase",
                   help="1-6 (or the phase folder name, e.g. 04-rooms)")
    p.add_argument("--with-corrections", action="store_true", help="disposition approved-with-corrections")
    p = sub.add_parser("extract", help="draft (Dragonfly) + provenance + unresolved + area hints")
    p.add_argument("project", type=_project, help="project folder with project.json")
    p = sub.add_parser("review", help="SVG/PNG per plate over the plan backdrop, review.json")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p = sub.add_parser("verify", help="compare the draft with a reference OSM (never feeds back)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--against", type=Path, help="reference OSM (default: project.json reference_osm)")
    p.add_argument("--rooms", action="store_true",
                   help="also compare applied rooms with reference spaces (needs applied.dfjson)")
    p.add_argument("--floor-areas", action="store_true",
                   help="compare drawn floor polygons of 99-work/03-schema/building.osm with the reference (never Space.floorArea)")
    p.add_argument("--osm", type=Path, default=None, help="with --floor-areas: the model OSM (default 99-work/03-schema/building.osm)")
    p = sub.add_parser("apply", help="apply draft/operations.json -> applied.dfjson + applied.json")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p = sub.add_parser("cuts", help="read cut lines from a DXF layer into operations (with handles)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("dxf", type=Path, help="DXF with the cut lines (same drawing as the backdrop)")
    p.add_argument("--layer", default="SPLIT")
    p.add_argument("--plate", default="L0", help="plate whose review registration maps DXF -> draft")
    p.add_argument("--mode", choices=("faces", "lines"), default="faces",
                   help="faces: polygonize all SPLIT lines (order-free); lines: one op per line")
    p = sub.add_parser("split", help="tree step: split a volume into k near-convex children")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("room", help="volume id (see the last level image)")
    p.add_argument("--k", type=int, required=True)
    p.add_argument("--min-fraction", type=float, default=0.20, help="each child >= this share")
    p.add_argument("--min-solidity", type=float, default=0.99,
                   help="area / convex hull of each detached child (the remainder is free)")
    p = sub.add_parser("cut", help="manual cut: split the volumes a polyline divides (x,y x,y ...)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("points", nargs="+", help="vertices as x,y in the draft frame")
    p.add_argument("--by", required=True, help="who decided the cut")
    p.add_argument("--note", default="")
    p = sub.add_parser("done", help="tree step: close a branch (volume needs no more splits)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("rooms", nargs="+")
    p = sub.add_parser("level", help="image + DXF of the current volumes (next review / SketchUp pass)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p = sub.add_parser("ifcplan", help="plan set from an IFC: one section per storey as a vector PDF the "
                       "PDF chain reads, plus the IfcSpace programme (99-work/02-plans/ifcplan/)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p = sub.add_parser("normalize", help="phase 2 step: vector PDF views -> normalized plan per storey (99-work/02-plans/)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p = sub.add_parser("schema", help="phases 3-6 step: normalized plan -> energy schema (outlines, rooms, openings, zones) -> compiled OSM")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--simulate", action="store_true", help="also run EnergyPlus (project epw)")
    modes.add_argument("--draft-only", action="store_true", help="simple outline proposal from the energy_draft config; no OSM")
    modes.add_argument("--massing-draft", action="store_true", help="compile approved variable-height energy_draft volumes to a coarse OSM")
    modes.add_argument("--approved-rooms", action="store_true", help="compile approved room sets and explicit vertical stacks to an audited OSM")
    p = sub.add_parser("openings", help="phase 5 step (projects without IFC openings): exterior windows and doors read from the plan -> JSON + image")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--level", required=True)
    p = sub.add_parser("audit", help="geometry audit of 99-work/03-schema/building.osm (OpenStudio/EnergyPlus, G1-G11; "
                                     "G9/G10 run envelope-check when the project reads openings or shading from an IFC)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--osm", type=Path, default=None, help="another OSM (e.g. one saved from SketchUp)")
    p.add_argument("--explain", action="store_true", help="one location image per G1 geometry warning (99-work/03-schema/g1-NN.png)")
    p = sub.add_parser("lists", help="rooms, spaces, surfaces, subsurfaces of 99-work/03-schema/building.osm -> CSV")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--osm", type=Path, default=None, help="another OSM (e.g. one saved from SketchUp)")
    p = sub.add_parser("sheets", help="A3 plans and sections drawn from the compiled OSM -> 99-work/03-schema/sheets/")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p = sub.add_parser("report", help="verification and assumptions report -> 99-work/03-schema/report.md + .pdf")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p = sub.add_parser("freefloat", help="annual free-floating EnergyPlus run (no loads, no HVAC) -> 99-work/03-schema/free-floating/")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p = sub.add_parser("deliver", help="phase 6 delivery: OSM, plans, reports, model Excel, 3D viewer, manifest with hashes")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--out", type=Path, default=None, help="folder (default 99-work/delivery/; run --from 5 and --from 6 write into the phase 6 revision)")
    p = sub.add_parser("export", help="optional, outside the gates: the delivered OSM (approved phase 6) as IDF, gbXML and/or glTF "
                                      "with OpenStudio's translators -> <project>/export/ (state, README and OSM untouched)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--to", default="idf,gbxml,gltf", help="formats, comma separated: idf, gbxml, gltf (default: all three)")
    p.add_argument("--osm", type=Path, default=None, help="another OSM (default: the approved phase 6; if not approved, its latest "
                                                          "revision, with a warning)")
    p.add_argument("--out", type=Path, default=None, help="folder (default <project>/export)")
    p = sub.add_parser("viewer", help="phases 5 and 6: the final 3D viewer of a delivered OSM: one self-contained viewer.html "
                                      "(deliver writes it too)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--osm", type=Path, default=None, help="another OSM (default: the latest phase 6 revision, else the delivery or the compile)")
    p.add_argument("--previous", default=None, help="OSM to compare with (default: the revision before; none = no comparison)")
    p.add_argument("--out", type=Path, default=None, help="default: viewer.html beside the OSM of a revision that is not approved, "
                                                          "else 99-work/viewer/viewer.html")
    p.add_argument("--lang", choices=["en", "es"], default=None, help="language of the page (default: ui_language of project.json, else English)")
    p = sub.add_parser("run", help="run a phase (--from 1-6) and the next ones up to the first approval or editor; phases 5-6: "
                                   "[integrate the rooms editor session] -> schema -> audit -> lists -> sheets -> report "
                                   "-> deliver; stops at the first failure")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--integrate", type=Path, default=None,
                   help=argparse.SUPPRESS)
    p.add_argument("--from", dest="from_", default=None, metavar="PHASE",
                   help="run phase 1-6 (or the phase folder name, e.g. 05-openings_shading_zones) "
                        "and the next ones up to the first gate or editor; earlier phases must be approved")
    p.add_argument("--to", choices=["F3.1", "F3.2", "F3.3"], default=None,
                   help=argparse.SUPPRESS)  # projects of earlier versions only (formats 0 and 1): last sub-phase to run
    p.add_argument("--out", type=Path, default=None, help=argparse.SUPPRESS)  # projects of earlier versions only (format 0): delivery folder
    p = sub.add_parser("rooms", help="phase 4 step: interior room proposal for one storey -> DXF + image")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--level", required=True)
    p.add_argument("--force", action="store_true", help="replace an existing <level>-rooms.dxf")
    p = sub.add_parser("board", help="the editor of phases 3 and 4 (local server): outlines and verticals, rooms, 3D preview; Close phase 3 / Close phase 4")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--reset", action="store_true", help="start a new session from the automatic proposal")
    p.add_argument("--host", default="127.0.0.1", help="interface to listen on (default: this machine only)")
    p.add_argument("--integrate", type=Path, metavar="TARGET", nargs="?", const=Path(""),
                   help="what Close phase 4 does, without the page: write the approved rooms into the compile copy (99-work/05-compile/) "
                        "and the phase 4 package")
    p.add_argument("--stage", choices=["rooms", "outline"], default=None,
                   help="one tab only: outline = phase 3 outlines and verticals; rooms = phase 4 rooms. Without it the page has both")
    p.add_argument("--freeze-outlines", action="store_true",
                   help="what Close phase 3 does, without the page: write the approved outlines as 99-work/03-schema/<level>-envelope.json")
    p.add_argument("--sandbox", action="store_true",
                   help="run the editor on a throwaway copy of the project (temporary folder); the original is never written")
    p.add_argument("--apply", type=Path, metavar="STEPS",
                   help="apply agent steps (YAML: level, ops, why) to the session: backup + before|after image")
    p.add_argument("--reopen", action="store_true", help="with --apply: steps may reopen an approved level")
    p.add_argument("--diff", type=Path, metavar="BACKUP",
                   help="before (a backup session.json) | after (the live session) image per changed level")
    p.add_argument("--level", default=None, help="with --diff: only this level")
    p.add_argument("--echo", type=Path, metavar="FEEDBACK", help="restate a feedback file as actions (no change)")
    p.add_argument("--compare", type=Path, metavar="FEEDBACK",
                   help="replay a feedback file and compare it with the approved rooms_ops (closed cases)")
    p = sub.add_parser("stack", help="building shell: floor silhouettes -> families -> stacked OSM")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--simulate", action="store_true", help="also run EnergyPlus (project epw)")
    p = sub.add_parser("propose", help="agent room proposal for a plate from the plan backdrop")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--plate", default="L0")
    p = sub.add_parser("build", help="draft (or applied, if present) -> OSM (+ EnergyPlus)")
    p.add_argument("project", type=_project, help="a bare name in the workspace, or a path")
    p.add_argument("--no-simulate", action="store_true")
    p = sub.add_parser("baseline", help="geometric baseline tables (CSV + baseline.md) of a reference OSM")
    p.add_argument("osm", type=Path)
    p.add_argument("--out", type=Path, required=True, help="output folder (keep it under data/)")
    return parser


def run_baseline(osm: Path, out: Path) -> int:
    from bim2osm import baseline
    from bim2osm.dwg import sha256

    path = baseline.report(osm, out, sha256(osm))
    print(f"baseline -> {path}")
    return 0


def run_ingest(root: Path, files: list[Path], force: bool, reference: list[Path] = (),
               remove: list[str] = ()) -> int:
    from bim2osm.ingest import site_warnings, update

    if not (files or reference or remove):
        print("ingest: give files, --reference or --remove", file=sys.stderr)
        return 2
    try:  # everything is validated before anything is touched
        res = update(root, files, force, reference=list(reference), remove=list(remove))
    except (FileNotFoundError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    for r in res["removed"]:
        where = f"moved to {r['moved_to']}" if r["moved_to"] else "file was already missing"
        sums = f", line dropped from {', '.join(r['sums'])}" if r["sums"] else ", was in no sha256sums.txt"
        print(f"removed {r['file']} ({where}{sums})")
        if r["still_named_in_project_json"]:
            print(f"   note: project.json still names {r['file']}")
    for d in res["done"]:
        print(f"{d['file']} ({d['type']}) sha256 {d['sha256'][:12]}" + (" (replaced)" if d["replaced"] else ""))
    if res["skipped_links"]:
        print("note: symlinks in reference folders not followed, not copied:\n   " + "\n   ".join(res["skipped_links"]))
    for w in site_warnings(root):
        print(f"WARNING {w}")
    from bim2osm.layout import Layout

    print(f"-> {Layout(root).inputs / 'inventory.md'}")
    if res["error"]:
        print(res["error"], file=sys.stderr)
        return 1
    return 0


def run_extract(root: Path) -> int:
    from bim2osm.extract import Project, extract_ifc_areas, extract_polygon, extract_silhouette

    project = Project.load(root)
    route = project.cfg.get("route")
    routes = {"ifc-areas": extract_ifc_areas, "polygon": extract_polygon,
              "silhouette": extract_silhouette}
    if route not in routes:
        print(f"route {route!r} not built yet (built: {', '.join(routes)})", file=sys.stderr)
        return 2
    r = routes[route](project)
    print(f"extract -> {project.draft_dir}: {len(r['provenance']['plates'])} plate(s), "
          f"{len(r['unresolved'])} unresolved, {len(r['hints'])} area hints")
    return 0


def run_review(root: Path) -> int:
    from bim2osm.extract import Project
    from bim2osm.review import review

    r = review(Project.load(root))
    for p in r["plates"]:
        reg = p["registration"]
        matched = (f", plan corners {reg['corners_matched']}, perimeter {reg['matched_perimeter']:.0%}"
                   if reg else "")
        print(f"review {p['plate']}: {p['area_m2']} m2 -> {p['svg']}{matched}")
    return 0


def run_verify(root: Path, against: Path | None, rooms: bool = False, floor: bool = False,
               osm: Path | None = None) -> int:
    from bim2osm.extract import Project
    from bim2osm.verify import floor_areas, verify, verify_rooms

    project = Project.load(root)
    ref = against or project.path("reference_osm")
    if floor:
        r = floor_areas(project, ref, osm)
        for z, v in r["levels"].items():
            print(f"z {z}: reference {v['reference_m2']} m2, model {v['model_m2']} m2 ({v['delta_pct']} %)")
        print(f"{len(r['spaces'])} reference spaces: {len(r['unmatched'])} without a model space, "
              f"{len(r['beyond_tolerance'])} beyond {r['tolerance_pct']:g} %, floorArea field differs from the floor "
              f"polygon in {len(r['field_differs'])} -> verify-floor-areas.md in the schema folder")
        return 0
    r = verify(project, ref)
    print(json.dumps(r, indent=2, ensure_ascii=False))
    if rooms:
        v = verify_rooms(project, ref)
        print(f"rooms: {v['iou_ge_0.9']}/{v['spaces']} reference spaces at IoU >= 0.9, "
              f"mean IoU {v['mean_iou']} -> draft/verify_rooms.md")
    return 0 if r["all_checks_pass"] else 1


def run_build(root: Path, simulate: bool) -> int:
    from dragonfly.model import Model

    from bim2osm import engine
    from bim2osm.extract import Project

    project = Project.load(root)
    applied = project.draft_dir / "applied.dfjson"
    source = applied if applied.exists() else project.draft_dir / "draft.dfjson"
    data = json.loads(source.read_text())
    print(f"build from {source.name}")
    model = Model.from_dict(data)
    osm = engine.to_openstudio(model, north_axis=data.get("user_data", {}).get("north_axis", 0.0))
    out = project.draft_dir / "build"
    out.mkdir(exist_ok=True)
    osm.save(str(out / "draft.osm"), True)
    print(f"build -> {out / 'draft.osm'}: {len(osm.getSpaces())} spaces, "
          f"{osm.getBuilding().floorArea():.2f} m2")
    if not simulate:
        return 0
    r = engine.simulate(osm, project.path("epw"), out / "sim")
    print(f"energyplus: {r.completed_status}, severe={r.severe}, warnings={r.warnings}")
    for note in r.notes:
        print(f"  note: {note}")
    return 0 if r.ok else 1


def run_apply(root: Path) -> int:
    from bim2osm.extract import Project
    from bim2osm.operations import run

    r = run(Project.load(root))
    for op in r["operations"]:
        extra = f" -> {', '.join(op['created'])}" if op["created"] else ""
        detail = f" ({op['detail']})" if op["detail"] else ""
        print(f"{op['id']} {op['op']}: {op['status']}{extra}{detail}")
    print(f"model sha256 {r['model_sha256'][:16]}…, {len(r['rooms'])} rooms")
    return 0 if r["all_applied"] else 1


def run_cuts(root: Path, dxf: Path, layer: str, plate: str, mode: str) -> int:
    from bim2osm.cuts import cuts_to_operations, faces_to_operations
    from bim2osm.extract import Project

    fn = faces_to_operations if mode == "faces" else cuts_to_operations
    ops = fn(Project.load(root), dxf, layer, plate)
    print(f"{len(ops)} {mode} operation(s) written to draft/operations.json from layer {layer!r}")
    return 0


def run_ifcplan(root: Path) -> int:
    from bim2osm.extract import Project
    from bim2osm.ifcplan import build
    from bim2osm.layout import plans_of, work_dir

    meta = build(Project.load(root))
    print(f"rotation {meta['rotation_deg']} deg (measured {meta['rotation_measured_deg']}), "
          f"north axis {meta['north_axis']} deg")
    for code, lv in meta["levels"].items():
        print(f"{code} = {lv['storey']} z {lv['z']}: outline {lv['outline_area']} m2, cut {lv['cut_elements']}, "
              f"spaces {lv['spaces']}")
    for w in meta.get("warnings", []):
        print(f"WARNING {w}")
    print(f"-> {(plans_of(work_dir(root)) / 'ifcplan').relative_to(root)}/plans.pdf, spaces.json, ifcplan.json; project.json updated (pdf, views)")
    return 0


def has_ifcplan(cfg: dict) -> bool:
    """The plan set comes from an IFC: ``ifcplan.ifc`` is set (an ifcplan block without it is not enough)."""
    ip = cfg.get("ifcplan")
    return isinstance(ip, dict) and bool(ip.get("ifc"))


def plan_source_missing(cfg: dict) -> str | None:
    """Why stage A (ifcplan -> normalize) cannot start: project.json names neither the IFC of the plan set
    (``ifcplan.ifc``) nor a PDF (``pdf``); None when either is there."""
    if has_ifcplan(cfg) or cfg.get("pdf"):
        return None
    block = " (its ifcplan block has no ifc)" if cfg.get("ifcplan") is not None else ""
    return (f"project.json has no ifcplan.ifc (the IFC of the plan set) nor pdf (a vector PDF plan set){block}: "
            "set ifcplan.ifc to inputs/ifc/<file>.ifc, or pdf to the plan PDF with its views (see docs/USAGE.md, "
            "From an IFC: plan set)")


def run_normalize(root: Path) -> int:
    from bim2osm.extract import Project
    from bim2osm.pdfplan import extract

    project = Project.load(root)
    if not project.cfg.get("pdf"):  # ifcplan writes pdf; a PDF project declares it
        why = plan_source_missing(project.cfg) or "project.json has no pdf: run bim2osm ifcplan first"
        print(f"normalize: {why}", file=sys.stderr)
        return 1
    levels = extract(project)
    for name, lv in levels.items():
        if "outline" not in lv:
            print(f"{name}: {lv.get('error')}")
            continue
        table = f" (area table {lv['area_table']})" if lv.get("area_table") else ""
        print(f"{name}: outline {lv['outline_area']} m2{table}, {lv['vertices']} vertices | {lv['how']}")
        for f in lv["inside_faces"] + lv["separate_faces"]:
            print(f"   {f['area']} m2 {f.get('role')} {f.get('label', '')}")
        print(f"   check: {lv['check_image']}")
    return 0


def run_schema(root: Path, simulate: bool) -> int:
    from bim2osm import engine
    from bim2osm.extract import Project
    from bim2osm.schema import build

    project = Project.load(root)
    r = build(project)
    s = r["summary"]
    later = " (in the schema; not in the first model yet)" if s["step"] == "C1" else ""
    for name, v in s["levels"].items():
        print(f"{name}: {v['area_a']} -> {v['area_b']} m2 ({v['area_change']:+.2%}), {v['vertices']} vertices"
              + (f", extra {v['extras']}{later}" if v["extras"] else "")
              + (f", vertical {v['vertical']}{later}" if v["vertical"] else ""))
    print(f"OSM ({'first model, one volume per storey' if s['step'] == 'C1' else 'full compile'}): {s['spaces']} spaces, {s['surfaces']} surfaces ({s['tiny_surfaces_lt_1m2']} < 1 m2) "
          f"-> {r['out']}/building.osm")
    for row in s.get("check_vs_schema", []):
        status = "OK" if row.get("ok") else "CHECK"
        print(f"   {status} {row['level']}: floor IoU vs schema {row.get('iou')}, z {row.get('z')}, h {row.get('height')}")
    for zz, c in (s.get("vs_reference") or {}).items():
        if c.get("reference_area"):
            print(f"   z={zz}: {c['area']} vs reference {c['reference_area']} m2 ({c['delta_rel']:+.1%}), IoU {c['iou_after_alignment']}")
    if not simulate:
        return 0
    res = engine.simulate(r["osm"], project.path("epw"), r["out"] / "sim")
    print(f"energyplus: {res.completed_status}, severe={res.severe}, warnings={res.warnings}")
    return 0 if res.ok else 1


def run_openings(root: Path, level: str) -> int:
    from bim2osm.extract import Project
    from bim2osm.openings import write

    r = write(Project.load(root), level)
    print(f"{level}: {r['posts']} posts, glazed {r['glazed_length']} m of {r['perimeter']} m facade "
          f"({len(r['glazed_runs'])} runs), {len(r['doors'])} doors -> {r['image']}")
    return 0


def _removed_by_hand(project) -> set:
    """IFC ids of the shades the modeller removed in the delivered OSM (``bim2osm handedits``, names IFC-<id>-...)."""
    import re

    from bim2osm.package import _removed_by_hand as names

    return {m.group(1) for n in names(project) if (m := re.match(r"IFC-(\d+)-", n))}


def run_audit(root: Path, osm_path: Path | None, explain: bool = False) -> int:
    import openstudio

    from bim2osm import audit
    from bim2osm.extract import Project

    project = Project.load(root)
    out = schema_of(project.work)
    path = osm_path or out / "building.osm"
    osm = openstudio.model.Model.load(openstudio.path(str(path))).get()
    epw = project.path("epw") if project.cfg.get("epw") else None
    coverage = audit.measure_coverage(project, path)  # G9/G10: envelope-check of this OSM, or why not
    lv = out / "levels.json"  # what the compile dropped as lying within the spaces: not a shade (G10)
    clip = ((json.loads(lv.read_text()) if lv.exists() else {}).get("building_shading") or {}).get("clipped") or {}
    inside = {str(d.get("ifc_id")) for d in clip.get("dropped") or []} if isinstance(clip, dict) else set()
    report = audit.audit(osm, epw, out / "audit-sim", int(project.cfg.get("audit", {}).get("g1_days", 2)), coverage,
                         (project.cfg.get("audit") or {}).get("declared_small"), inside, _removed_by_hand(project))
    if explain:
        for c in report["checks"]:
            if c.get("geometry_details"):
                audit.explain_images(osm, c["geometry_details"], out)
    md = audit.write(report, out)
    print(f"{path.name}: {'APPROVED' if report['approved'] else 'NOT APPROVED'} "
          f"({report['spaces']} spaces, {report['surfaces']} surfaces)")
    for c in report["checks"]:
        print(f"   {c['verdict']:4} {c['id']} {c['name']}: {c['criterion']} [{audit.detail(c)}]")
    if isinstance(coverage, dict) and "error" not in coverage:
        print(f"   envelope-check -> {project.work / 'agent' / 'envelope'}")
    print(f"   -> {md}")
    fails = [c for c in report["checks"] if c["verdict"] == "FAIL"]
    if fails and all(c["id"] == "G1" and c.get("status") == audit.G1_NOT_RUN for c in fails):
        # the packages are still written; phase 6 cannot be closed until G1 has run
        print("   G1 not run: no weather file (project.json -> epw). The model is not approved and phase 6 cannot "
              "be closed until the EnergyPlus run passes.")
        return 0
    return 0 if report["approved"] else 1


def run_lists(root: Path, osm_path: Path | None) -> int:
    from bim2osm import lists
    from bim2osm.extract import Project
    from bim2osm.naming import programme_summary

    r = lists.write(Project.load(root), osm_path)
    for name, path in r["paths"].items():
        print(f"{name}: {len(r['tables'][name])} rows -> {path}")
    if r["tables"]["programme"]["available"]:
        codes = {row[lists.ROOM_KEY]: row["Code"] for row in r["tables"]["rooms"] if row.get(lists.ROOM_KEY)}
        print(f"   {programme_summary(r['tables']['programme'], codes)}")
    return 0


def run_sheets(root: Path) -> int:
    from bim2osm import sheets
    from bim2osm.extract import Project

    r = sheets.write(Project.load(root))
    for path in r["pngs"]:
        print(f"   {path}")
    print(f"-> {r['pdf']}")
    return 0


def run_report(root: Path) -> int:
    from bim2osm import report
    from bim2osm.extract import Project

    r = report.write(Project.load(root))
    print(f"-> {r['md']}\n-> {r['pdf']}")
    return 0


def run_board(root: Path, port: int, reset: bool, echo: Path | None, compare: Path | None,
              host: str = "127.0.0.1", integrate: Path | None = None, stage: str | None = None,
              freeze: bool = False, sandbox: bool = False, diff: Path | None = None,
              level: str | None = None, apply: Path | None = None, reopen: bool = False) -> int:
    from bim2osm import board
    from bim2osm.extract import Project

    if sandbox:
        if integrate or freeze:
            print("--sandbox is for trying the editor; --integrate and --freeze-outlines work on the real session",
                  file=sys.stderr)
            return 2
        from bim2osm.board_server import sandbox_copy

        root = sandbox_copy(root)
        print(f"sandbox: {root} (copy; the original project is not written)")
    project = Project.load(root)
    if freeze or integrate or apply or diff or stage:  # the page does it by itself
        from bim2osm.board_stages import recover

        try:
            said = recover(project)
        except RuntimeError as e:
            print(f"board: {e}", file=sys.stderr)
            return 1
        if said:
            print(said)
    if freeze:  # freezes and compiles as Close F2.1 does (the same functions); it does not approve the gate
        from bim2osm.board_server import Session
        from bim2osm.board_stages import freeze_as_approved, schema_as_approved

        session = Session(project, stage="outline")
        from bim2osm.i18n import editor_table
        from bim2osm.outline_page import problems

        if project.layout.v2 and (bad := [editor_table("en")[k].format(**v) for k, v in problems(project, session)]):
            print("board: phase 3 cannot be closed yet: " + "; ".join(bad), file=sys.stderr)
            return 1
        r = freeze_as_approved(session)
        print(f"outlines frozen: {r['written'] or 'none'}; unchanged {r['unchanged']}; not approved {r['not_approved']}"
              + (f"; frozen as approved (put back as they started) {r['forced']}" if r["forced"] else ""))
        if project.layout.v1 and not r["not_approved"]:  # F2.1 package: C1 with the frozen outlines
            from bim2osm.package import publish_outlines

            def schema() -> str:
                if run_schema(root, False) != 0:
                    raise RuntimeError("schema failed")
                return ""

            try:
                _, forced, bad = schema_as_approved(session, schema)
            except RuntimeError as e:
                print(f"board: {e}", file=sys.stderr)
                return 1
            if forced:
                print(f"compiled outlines not as approved (computed again from the normalised plan): frozen as approved {forced}")
            if bad:
                print(f"board: the compiled outline is still not the approved one in {', '.join(bad)}", file=sys.stderr)
                return 1
            rev = publish_outlines(Project.load(root))
            print(f"Phase 3 package -> {rev.relative_to(root)}; review -> {rev.parent.parent.relative_to(root)}/review.md")
        return 0
    if integrate:
        from bim2osm.board_server import Session, integrate_lines
        from bim2osm.board_server import integrate as do_integrate

        default_target = str(integrate) in ("", ".")
        if default_target:
            if not project.layout.v1:
                print("--integrate needs a TARGET folder in a format 0 project", file=sys.stderr)
                return 2
            integrate = project.layout.compile_copy
        r = do_integrate(Session(project), integrate)
        for line in integrate_lines(r):  # the same lines are the log of Close F2.2 in the editor (board_stages.Board.close22)
            print(line)
        if project.layout.v1 and default_target:  # `run --from 2.3` integrates again without a new F2.2 package
            from bim2osm.package import publish_rooms

            rev = publish_rooms(project, r, Path(integrate))
            print(f"Phase 4 package -> {rev.relative_to(root)}; review -> {rev.parent.parent.relative_to(root)}/review.md")
        return 0
    if apply:
        from bim2osm.board_server import apply_steps

        try:
            r = apply_steps(project, apply, reopen, stage if stage == "outline" else None)
        except (RuntimeError, ValueError, KeyError) as e:
            print(f"not applied: {e}", file=sys.stderr)
            return 1
        print(f"{r['steps']} step(s) applied; backup {r['backup']}" + (f"; reopened {r['reopened']}" if r["reopened"] else ""))
        for line in r["log"]:
            print(f"   {line}")
        for lv, im in r["images"].items():
            ch = ", ".join(f"{c['name']} {c['before'] or '—'}→{c['after'] or '—'}" for c in im["changed"])
            print(f"   {lv}: {ch} -> {im['image']}")
        return 0
    if diff:
        from bim2osm.board_server import diff as do_diff

        for r in do_diff(project, diff, level, stage or "rooms"):
            ch = ", ".join(f"{c['name']} {c['before'] or '—'}→{c['after'] or '—'}" for c in r["changed"]) or "outline only"
            print(f"{r['level']}: {ch} -> {r['image']}")
        return 0
    if echo or compare:
        fb = board.read_feedback(echo or compare)
        from bim2osm.i18n import language

        for line in board.echo(fb, language(project.cfg)):
            print(line)
        if compare:
            res = board.compare(project, fb)
            out = schema_of(project.work) / "board" / f"compare-{Path(compare).stem}.md"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(board.compare_report(res))
            print(f"orders matching: {res['ops']['match']}/{res['ops']['expected']}; levels equal to approved: "
                  f"{sum(1 for v in res['geometry'].values() if v.get('ok'))}/{len(res['geometry'])} -> {out}")
        return 0
    from bim2osm.board_server import serve

    if stage is None and not project.layout.v1:
        stage = "rooms"  # format 0: as always
    try:
        serve(project, port=port, reset=reset, host=host, stage=stage)
    except (FileNotFoundError, RuntimeError) as e:
        print(f"board: {e}", file=sys.stderr)
        return 1
    return 0


def run_rooms(root: Path, level: str, force: bool) -> int:
    from bim2osm.extract import Project
    from bim2osm.rooms import write

    try:
        r = write(Project.load(root), level, force)
    except (FileExistsError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    fixed = [z["name"] for z in r["rooms"] if z["fixed"]]
    print(f"{level}: {len(r['rooms'])} rooms ({len(fixed)} fixed: shafts/voids), envelope {r['envelope_area']} m2, "
          f"coverage {r['coverage']:.2%}, overlap {r['overlap_m2']} m2")
    for a in r.get("assigned_leftovers", []):
        print(f"   leftover {a['area']} m2 -> {a['to'] or 'UNASSIGNED (no neighbour room)'} "
              f"(shared edge {a['shared_m']} m)")
    for line in r.get("ops_log", []):
        print(f"   order: {line}")
    for z in r["rooms"]:
        print(f"   {z['name']}: {z['area']} m2" + ("  (fixed)" if z["fixed"] else "")
              + (f"  [{z['source']}]" if z.get("source") else "") + ("  (with hole)" if z.get("holes") else ""))
    print(f"   -> {r['dxf']}\n   -> {r['image']}")
    return 0


def run_stack(root: Path, simulate: bool) -> int:
    from bim2osm import engine
    from bim2osm.extract import Project
    from bim2osm.stack import build_stack

    project = Project.load(root)
    r = build_stack(project)
    s = r["summary"]
    for fid, f in s["families"].items():
        simp = f["simplification"]
        print(f"{fid}: {', '.join(f['floors'])} | rep {f['representative']} | {f['area']} m2, "
              f"{simp.get('vertices_before', '?')} -> {f['vertices']} vertices"
              + (f", overhang clipped {f['overhang_clipped_m2']} m2" if f["overhang_clipped_m2"] else ""))
    print(f"building: {s['spaces']} spaces, {s['surfaces']} surfaces -> {r['out']}/building.osm")
    for u in s["unresolved"]:
        print(f"  unresolved: {u['what']}")
    if not simulate:
        return 0
    res = engine.simulate(r["osm"], project.path("epw"), r["out"] / "sim")
    print(f"energyplus: {res.completed_status}, severe={res.severe}, warnings={res.warnings}")
    return 0 if res.ok else 1


def run_propose(root: Path, plate: str) -> int:
    from bim2osm.extract import Project
    from bim2osm.propose import propose

    s = propose(Project.load(root), plate)
    print(f"propose {plate}: {s['rooms']} rooms, {s['total_area']} of {s['envelope_area']} m2 "
          f"-> draft/proposal/ (proposal.dxf to edit, proposal.png to look at)")
    return 0


def run_tree(args) -> int:
    from bim2osm import tree
    from bim2osm.extract import Project

    project = Project.load(args.project)
    if args.command == "split":
        r = tree.split_room(project, args.room, args.k, args.min_fraction, args.min_solidity)
        if not r["children"]:
            print(f"{args.room}: {r['note']}")
            return 1
        for c in r["children"]:
            flag = "  (below min fraction: could not be absorbed keeping shapes convex)" \
                if c["below_min_fraction"] else ""
            role = "remainder" if c["remainder"] else "detached"
            print(f"  {c['name']}: {c['area']} m2, {c['fraction']:.0%}, {role}, solidity {c['solidity']}{flag}")
        return 0 if r["all_applied"] else 1
    if args.command == "cut":
        pts = [[float(v) for v in p.split(",")] for p in args.points]
        r = tree.cut(project, pts, args.by, args.note)
        print(f"{r['id']}: {r['status']} {r['detail']} -> {', '.join(r['created'])}")
        return 0 if r["status"] == "applied" else 1
    if args.command == "done":
        for room in args.rooms:
            tree.mark_done(project, room)
        print(f"closed: {', '.join(args.rooms)}")
        return 0
    r = tree.render_level(project)
    print(f"level {r['level']}: {len(r['volumes'])} volumes, {len(r['done'])} closed -> {r['png']}, "
          f"{r['dxf']}, {r['osm']} ({r['osm_spaces']} spaces)")
    return 0


def _steps(root: Path, steps: list[list[str]], done: list[dict]) -> int:
    import time

    for st in steps:
        t0 = time.time()
        print(f"== bim2osm {' '.join(st)}", flush=True)
        code = main(st)
        done.append({"step": st[0], "seconds": round(time.time() - t0, 1)})
        print(f"   ({time.time() - t0:.0f} s)", flush=True)
        if code != 0:
            print(f"stopped at '{st[0]}' (exit {code})")
            return code
    return 0


def run_from(root: Path, from_: str | None, to: str | None = None) -> int:
    """Format 1: run a sub-phase and the next ones up to the first gate or editor. The free-floating
    run (F3.2) goes only with ``--from 3.2``, on a compile the modeller accepted, or with an explicit ``--to F3.2``."""
    import time

    from bim2osm import package
    from bim2osm.extract import Project
    from bim2osm.layout import ORDER, SUBPHASES, subphase_id
    from bim2osm.status import record

    project = Project.load(root)
    lay = project.layout
    sid = subphase_id(from_ or "2.3")
    to = to or "F3.1"
    state = package.read_state(lay)
    gates = state.get("gates") or {}
    active = package._active(project.cfg)
    if sid == "3.2" and not active["3.2"]:
        print("--from 3.2: F3.2 is off (project.json -> activation.free_floating)" if not lay.v2 else
              "--from 3.2: the free-floating run is not part of the workflow of format 2 projects", file=sys.stderr)
        return 1
    if sid == "1.1" and (why := plan_source_missing(project.cfg)):  # refused before anything is written
        print(f"--from 1.1: {why}", file=sys.stderr)
        return 1
    missing = [phase_label(s, short=True) for s in ORDER[:ORDER.index(sid)]
               if active.get(s, True) and SUBPHASES[s]["gate"] not in gates]
    if missing:
        print(f"--from {phase_number(sid)}: approve first {', '.join(missing)} (bim2osm status {root})",
              file=sys.stderr)
        return 1
    if sid == "3.2":  # _work/compile must be the compile the modeller accepted; refused before anything is written
        again = [s for s in ("2.3", "3.1") if active.get(s, True) and s in (state.get("stale") or [])]
        if again:
            print(f"--from 3.2: {', '.join(phase_label(s, short=True) for s in again)} stale: the compile changed "
                  f"after it was approved. Review it and approve again first: bim2osm approve {root} "
                  f"{' '.join(phase_number(s) for s in again)} "
                  f"(bim2osm status {root})", file=sys.stderr)
            return 1
        osm = lay.compile_osm  # deliver copies it into F3.1 byte for byte
        gate = gates.get("F3.1") or {}
        accepted = {h for f, h in (gate.get("hashes") or {}).items() if f.endswith(".osm")}
        if accepted and not (osm.exists() and package._sha(osm) in accepted):
            print(f"--from 3.2: {osm.relative_to(root)} is not the OSM approved in phase 6 ({gate.get('revision')}): the "
                  "model was compiled again, or the delivered OSM was edited by hand and approved. Keep the hand edits "
                  f"if any (bim2osm handedits {root} --apply), then bim2osm run {root} --from 2.3 and bim2osm approve "
                  f"{root} 2.3 3.1", file=sys.stderr)
            return 1
    stale = package.mark_stale(root, sid)
    p, target = str(root), lay.compile_copy
    start, done, code, stop = time.time(), [], 0, ""
    if sid == "0":
        code = _steps(root, [["dossier", p]], done)
        stop = f"gate of phase 1: {lay.subphase_rel('0')}/review.md"
    elif sid == "1.1":
        code = _steps(root, ([["ifcplan", p]] if has_ifcplan(project.cfg) else []) + [["normalize", p], ["programme", p]], done)
        stop = f"gate of phase 2: {lay.subphase_rel('1.1')}/review.md"
    elif sid == "2.1":
        code = _steps(root, [["schema", p]], done)
        if code == 0 and lay.v2 and project.cfg.get("pdf"):  # the proposal to read before the editor
            rev = package.publish_outline_proposal(Project.load(root))
            print(f"phase 3 proposal -> {(rev / 'review.html').relative_to(root)}")
        stop = (f"editor, stage 1: bim2osm board {p} (Close phase 3 delivers the phase 3 package and proposes the rooms; "
                "or --stage outline and --freeze-outlines)")
    elif sid == "2.2":
        steps = [["rooms", p, "--level", lv["name"]] for lv in project.cfg.get("levels", [])
                 if not (lay.schema / f"{lv['name']}-rooms.dxf").exists()]
        if (lay.schema / "board" / "session.json").exists():
            print("rooms editor session exists: proposals are not rewritten (bim2osm board --reset starts over)")
            steps = []
        code = _steps(root, steps, done)
        if code == 0 and steps:
            from bim2osm.rooms import align_storeys

            print(f"lines aligned between storeys: {sum(e['fixed'] for e in align_storeys(project))}")
        if code == 0 and lay.v2 and project.cfg.get("pdf"):  # the proposal to read before the editor
            rev = package.publish_rooms_proposal(Project.load(root))
            print(f"phase 4 proposal -> {(rev / 'review.html').relative_to(root)}")
        stop = f"rooms editor: bim2osm board {p} (then Close phase 4 in the page, or --integrate, delivers the phase 4 package)"
    else:
        steps, ask = [], None
        if sid == "2.3":  # integrate, then the F2.3 proposal (bim2osm.prepare): open questions stop before the compile
            code = _steps(root, [["board", p, "--integrate", str(target)]], done)
            if code == 0:
                from bim2osm import prepare

                try:
                    ask = prepare.before_compile(root, target)
                except prepare.FeedbackError as e:  # nothing written: the modeller corrects feedback.yaml
                    print(f"feedback.yaml refused: {e}", file=sys.stderr)
                    code = 1
            steps += [["schema", str(target)]]
        if sid in ("2.3", "3.1"):
            steps += [["audit", str(target)], ["lists", str(target)], ["sheets", str(target)], ["report", str(target)]]
        if code == 0 and ask is None:
            code = _steps(root, steps, done)
        if code == 0 and ask is None and sid in ("2.3", "3.1"):
            if sid == "2.3":
                package.publish_compiled(Project.load(root), target)
            rev = lay.next_revision("3.1")
            code = _steps(root, [["deliver", str(target), "--out", str(rev)]], done)
            if code == 0:
                package.publish_delivery(Project.load(root), rev, target)
                if sid == "3.1":  # the F2.3 page in review still opened the viewer of the previous F3.1 revision
                    print(package.relink_viewer(Project.load(root), rev))
        free = active["3.2"] and (sid == "3.2" or to != "F3.1") and ask is None
        if code == 0 and free:
            from bim2osm import freefloat

            t0 = time.time()
            print(f"== bim2osm freefloat {target}", flush=True)
            res = freefloat.run(Project.load(target))
            done.append({"step": "freefloat", "seconds": round(time.time() - t0, 1)})
            package.publish_free_floating(Project.load(root), target, res)
            code = 0 if res["status"] == "Success" and not res["severe"] else 1
        at = {"2.3": ["2.3", "3.1"], "3.1": ["3.1"], "3.2": []}[sid] + (["3.2"] if free else [])
        names = [phase_label(s, short=True) for s in at]
        gate = f"gates of {', '.join(names[:-1])} and {names[-1]}" if len(at) > 1 else f"gate of {names[0]}"
        stop = f"{gate}: " + ", ".join(f"{lay.subphase_rel(s)}/review.md" for s in at)
        if active["3.2"] and not free:
            stop += f"; after approving phase 6, the free-floating run: bim2osm run {p} --from 3.2"
        if ask is not None:
            stop = ask
    record(root, "run", start, time.time(), from_=sid, to=to, steps=done, exit=code)
    package.write_readme(root)
    if stale:
        print(f"stale until approved again: {', '.join(phase_label(s, short=True) for s in stale)}")
    print(f"next: {stop}" if code == 0 else "stopped: see the message above")
    return code


def run_pipeline(root: Path, integrate: Path | None, to: str | None, out: Path | None, from_: str | None = None) -> int:
    """F3 in one go. Each step is the same CLI command run by hand; the first failure stops the chain."""
    import time

    from bim2osm.ingest import changed_inputs
    from bim2osm.layout import format_of

    for folder in (root, integrate):
        changed = changed_inputs(folder) if folder is not None and folder.exists() else []
        if changed:
            print("stopped: source inputs changed since ingest\n   " + "\n   ".join(changed))
            return 1
    if format_of(root) >= 1:
        if integrate is not None or out is not None:
            from bim2osm.layout import Layout

            lay = Layout(root)
            print(f"format {lay.format}: the compile copy is {lay.compile_copy.relative_to(root)} and the delivery "
                  f"{lay.subphase_rel('3.1')}/; --integrate/--out are for format 0 projects", file=sys.stderr)
            return 2
        return run_from(root, from_, to)
    if from_ is not None:
        print("--from needs a format 1+ project (\"layout\" in project.json); this one uses the previous "
              "format: run the commands as before (docs/USAGE.md)", file=sys.stderr)
        return 2
    to = to or "F3.3"  # format 0: everything by default, the free-floating run included
    target = root
    if integrate is not None:
        if main(["board", str(root), "--integrate", str(integrate)]) != 0:
            return 1
        target = integrate
    steps = [["schema", str(target)], ["audit", str(target)]]
    if to in ("F3.2", "F3.3"):
        steps += [["lists", str(target)], ["sheets", str(target)], ["report", str(target)]]
    if to == "F3.3":
        steps += [["freefloat", str(target)]]
    if to in ("F3.2", "F3.3"):
        steps += [["deliver", str(target), "--out", str(out or root / "delivery")]]
    from bim2osm.status import record

    start, done = time.time(), []
    for st in steps:
        t0 = time.time()
        print(f"== bim2osm {' '.join(st)}", flush=True)
        code = main(st)
        done.append({"step": st[0], "seconds": round(time.time() - t0, 1)})
        print(f"   ({time.time() - t0:.0f} s)", flush=True)
        if code != 0:
            print(f"stopped at '{st[0]}' (exit {code})")
            record(root, "run", start, time.time(), to=to, target=str(target), steps=done, exit=code)
            return code
    record(root, "run", start, time.time(), to=to, target=str(target), steps=done, exit=0)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    proj = getattr(args, "project", None)
    if isinstance(proj, Path) and args.command != "ingest" and not proj.exists():
        print(f"{proj}: no bim2osm project here (no such folder). Projects in the workspace: "
              f"bim2osm workspace list; a new one starts with bim2osm ingest {proj.name} <files>", file=sys.stderr)
        return 1
    if args.command == "baseline":
        return run_baseline(args.osm, args.out)
    if args.command == "programme":
        from bim2osm.extract import Project
        from bim2osm.programme import summary
        from bim2osm.programme import write as write_programme

        try:
            r = write_programme(Project.load(args.project), args.rev, args.out, images=not args.no_images)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 1
        print("\n".join(summary(r)))
        return 0 if r["checks"]["ok"] else 1
    if args.command == "dossier":
        from bim2osm.dossier import write as write_dossier
        from bim2osm.extract import Project

        r = write_dossier(Project.load(args.project), args.out)
        print(f"dossier: {r['pages']} page(s) -> {r['pdf']}; data -> {r['json']}")
        for x in r["warnings"]:
            print(f"WARNING {x}", file=sys.stderr)
        return 0
    if args.command == "handedits":
        from bim2osm.extract import Project
        from bim2osm.handedits import run as run_handedits

        r = run_handedits(Project.load(args.project), args.apply)
        print(f"hand edits of {r['edited']} ({len(r['edits'])}):")
        for x in r["edits"]:
            print(f"  - {x['edit']} -> {x['kept_as']}")
        print("kept (project.json + patch); recompile with run --from 5" if args.apply else "dry run: add --apply to keep them")
        return 0
    if args.command == "envelope-check":
        from bim2osm.envelope_check import run as envelope_run
        from bim2osm.extract import Project

        project = Project.load(args.project)
        osm = args.osm or (project.layout.compile_osm if project.layout.v1
                           else schema_of(project.work) / "building.osm")
        res = envelope_run(project, osm, args.refresh)
        o, sh = res["openings"], res["shading"]
        print(f"openings: {o['ifc_openings']} IFC openings on the envelope ({o['ifc_area_m2']} m²), model covers "
              f"{o['model_area_on_ifc_m2']} m²; {o['by_status']}; model openings over no IFC opening: "
              f"{o['extra_model_subsurfaces']}")
        print(f"shading: {sh['candidates']} candidates; covered {sh['covered']}, partial {sh['partial']}, missing {sh['missing']}")
        print(f"-> {project.work / 'agent' / 'envelope'}")
        return 0 if not (o["by_status"]["missing"] or o["by_status"]["partial"] or sh["missing"]) else 2
    if args.command == "model-report":
        from bim2osm.extract import Project
        from bim2osm.model_report import build

        try:
            pdf = build(Project.load(args.project), args.out)
        except FileExistsError as err:
            print(f"model-report: {err}", file=sys.stderr)
            return 1
        print(f"model report -> {pdf}")
        from bim2osm.layout import package_name, phase_of_folder

        where = phase_of_folder(pdf.parent)
        if args.out is None and where is not None:  # written into the revision: its manifest lists it (Codex test, 2026-12-19)
            from bim2osm.package import manifest

            manifest(pdf.parent, f"{package_name(where[1], 2)}/{pdf.parent.name}")
        return 0
    if args.command == "approve":
        from bim2osm.package import approve

        try:
            for d in approve(args.project, args.subphases,
                             "approved-with-corrections" if args.with_corrections else "approved"):
                print(f"{d['subphase']} approved ({d['revision']}, {d['files']} files)")
                for x in d.get("handed") or []:
                    print(f"  project.json: {x}")
        except ValueError as e:
            print(e, file=sys.stderr)
            return 1
        print(f"-> {args.project / 'README.md'}")
        return 0
    if args.command == "workspace":
        from bim2osm import workspace

        if args.action == "init":
            r = workspace.init(args.path)
            print(f"workspace: {r['workspace']}" + (f" (created {', '.join(r['created'])})" if r["created"] else ""))
            if r["config"]:
                print(f"recorded in {r['config']}: bare project names now resolve to {r['workspace'] / 'projects'}")
            return 0
        if args.action == "where":
            print(workspace.root())
            return 0
        ps = workspace.list_projects()
        if not ps:
            print(f"no projects in {workspace.projects_dir()}")
        for p in ps:
            from bim2osm.layout import format_of

            print(f"{p.name}  (format {format_of(p)})")
        return 0
    if args.command == "migrate":
        from bim2osm import migrate, workspace

        try:
            if args.dry_run:
                pl = migrate.plan(args.project)
                for a, b in pl["moves"]:
                    print(f"move {a.relative_to(args.project)} -> {b.relative_to(args.project)}")
                print(f"rewrite paths in {len(pl['rewrites'])} files; compile copies: {len(pl['nested'])}")
                if args.to_workspace:
                    print(f"then move the project to {workspace.projects_dir() / args.project.name}")
                return 0
            r = migrate.run(args.project, workspace.projects_dir() if args.to_workspace else None)
        except (ValueError, FileExistsError) as e:
            print(e, file=sys.stderr)
            return 1
        if r.get("already"):
            print(f"{r['root']}: already format 2")
            return 0
        print(f"{r['root']}: format 2 ({r['moved']} folders moved, {r['revisions']} revisions renamed, "
              f"{r['rewritten']} files rewritten)")
        if r.get("left"):
            print(f"left in place (not empty): {', '.join(r['left'])}")
        print(f"-> {r['root'] / 'README.md'}")
        return 0
    if args.command == "status":
        from bim2osm.layout import format_of
        from bim2osm.status import line

        if format_of(args.project) >= 1:
            from bim2osm.package import subphase_status, write_readme

            for row in subphase_status(args.project):
                print(f"{row['label']:<46} {row['status']}")
            print(f"-> {write_readme(args.project)}")
            return 0
        text, notes = line(args.project)
        print(text)
        for n in notes:
            print(f"   note: {n}")
        return 0
    if args.command == "ingest":
        return run_ingest(args.project, args.files, args.force, args.reference, args.remove)
    if args.command == "extract":
        return run_extract(args.project)
    if args.command == "review":
        return run_review(args.project)
    if args.command == "verify":
        return run_verify(args.project, args.against, args.rooms, args.floor_areas, args.osm)
    if args.command == "apply":
        return run_apply(args.project)
    if args.command == "cuts":
        return run_cuts(args.project, args.dxf, args.layer, args.plate, args.mode)
    if args.command in ("split", "cut", "done", "level"):
        return run_tree(args)
    if args.command == "propose":
        return run_propose(args.project, args.plate)
    if args.command == "stack":
        return run_stack(args.project, args.simulate)
    if args.command == "openings":
        return run_openings(args.project, args.level)
    if args.command == "audit":
        return run_audit(args.project, args.osm, args.explain)
    if args.command == "freefloat":
        from bim2osm import freefloat
        from bim2osm.extract import Project

        r = freefloat.run(Project.load(args.project))
        print(f"free-floating: {r['status']}, severe={r['severe']}, {r['zones']} zones, hours <18 C {r['hours_below_18']}, "
              f">26 C {r['hours_above_26']}; solar MWh {r['solar_mwh']} -> {r['out']}")
        return 0 if r["status"] == "Success" and not r["severe"] else 1
    if args.command == "deliver":
        from bim2osm import deliver
        from bim2osm.extract import Project

        r = deliver.build(Project.load(args.project), args.out)
        print(f"delivery: {r['files']} files, audit {r['audit']} -> {r['out']}")
        print("   mapping.csv, OSM objects with an IFC element: " + ", ".join(
            f"{k} {v['with_guid']}/{v['objects']}" for k, v in r["mapping"]["objects"].items()))
        t = r["thermal"]
        found = "; ".join(f"{src}: " + ", ".join(f"{k} {s['elements']}/{s['class_total']}" for k, s in by.items())
                          for src, by in t["summary"].items())
        print("   thermal-register.csv: " + " | ".join(x for x in (t.get("error"), found, t["note"]) if x))
        v = r["viewer"]
        print("   viewer.html: " + (v.get("error") or f"{v['size_kb']} KB, {v['seconds']} s"))
        return 0
    if args.command == "export":
        from bim2osm import export
        from bim2osm.extract import Project

        formats, unknown = export.parse_formats(args.to)
        if unknown or not formats:
            print(f"export: unknown format(s) {', '.join(unknown) or repr(args.to)} (known: {', '.join(export.FORMATS)})",
                  file=sys.stderr)
            return 2
        try:
            # not Project.load: it may rewrite the input hash cache in _work/; export writes only its output folder
            project = Project(args.project, json.loads(config_path(args.project).read_text()))
            r = export.export(project, formats, args.out, args.osm)
        except (FileNotFoundError, ValueError, OSError) as e:
            print(f"export: ERROR {e}", file=sys.stderr)
            return 1
        print("\n".join(export.summary(r)))
        return 1 if export.problems(r) else 0
    if args.command == "viewer":
        from bim2osm import viewer
        from bim2osm.extract import Project

        try:
            r = viewer.write(Project.load(args.project), args.osm, args.out, args.previous, args.lang)
        except (FileNotFoundError, ValueError) as e:
            print(f"viewer: {e}", file=sys.stderr)
            return 1
        c = r["counts"]
        print(f"3D viewer: {c['S']} surfaces, {c['O']} openings, {c['H']} shades; compared with {r['previous'] or 'nothing'}; "
              f"{r['size_kb']} KB, {r['seconds']} s -> {r['out']}")
        if r["missing"]:
            print("   not available (the page says it): " + ", ".join(r["missing"]))
        return 0
    if args.command == "run":
        return run_pipeline(args.project, args.integrate, args.to, args.out, args.from_)
    if args.command == "sheets":
        return run_sheets(args.project)
    if args.command == "report":
        return run_report(args.project)
    if args.command == "lists":
        return run_lists(args.project, args.osm)
    if args.command == "board":
        from bim2osm.board_server import BrokenSession

        try:
            return run_board(args.project, args.port, args.reset, args.echo, args.compare, args.host, args.integrate,
                             args.stage, args.freeze_outlines, args.sandbox, args.diff, args.level,
                             args.apply, args.reopen)
        except BrokenSession as e:
            print(f"board: {e}", file=sys.stderr)
            return 1
    if args.command == "rooms":
        return run_rooms(args.project, args.level, args.force)
    if args.command == "ifcplan":
        return run_ifcplan(args.project)
    if args.command == "normalize":
        return run_normalize(args.project)
    if args.command == "schema":
        if args.draft_only:
            from bim2osm.energy_draft import build as draft
            from bim2osm.extract import Project

            r = draft(Project.load(args.project))
            print(f"B outline draft: {len(r['report']['elements'])} elements -> {r['out']} (no OSM)")
            return 0
        if args.massing_draft:
            from bim2osm.energy_draft import compile_massing
            from bim2osm.extract import Project

            r = compile_massing(Project.load(args.project))
            print(f"Massing OSM: {r['summary']['spaces']} spaces, {r['summary']['surfaces']} surfaces -> {r['out']}/building.osm")
            return 0
        if args.approved_rooms:
            from bim2osm.energy_draft import compile_approved_rooms
            from bim2osm.extract import Project

            r = compile_approved_rooms(Project.load(args.project))
            print(f"Approved-room OSM: {r['summary']['spaces']} spaces, {r['summary']['surfaces']} surfaces -> {r['out']}/building.osm")
            return 0
        return run_schema(args.project, args.simulate)
    if args.command == "build":
        return run_build(args.project, not args.no_simulate)
    _, deliverable = PENDING[args.command]
    print(f"bim2osm {args.command}: not built yet (deliverable {deliverable})", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
