"""Where every file of a project lives.

Two formats, chosen explicitly by ``project.json -> "layout"``:

- **0** (no key; the oldest projects): ``work/``, ``method/``, ``delivery/`` as before.
- **1** (written by ``bim2osm ingest`` in a new folder): the folders a modeller reads, one per sub-phase, each
  with the approved current package + ``review.md`` on top and ``revisions/r<k>/`` (package + feedback) below;
  ``log/`` (state and times); ``_work/`` for machine intermediates (same inner layout as the old ``work/``)::

    README.md  project.json  log/  inputs/
    F0-project-card/  F1-understand/1.1-programme/
    F2-schema/{2.1-envelope,2.2-rooms,2.3-openings-zones}/  F3-model/{3.1-compile-deliver,3.2-free-floating}/
    _work/

- **2** (written by ``bim2osm ingest`` since format 2; ``bim2osm migrate`` converts a format 1 project): one folder per
  phase, numbered with the phase number so any file browser lists them in working order (workflow phases 1-6); lower case, ``-`` between the parts of a name and ``_`` for a space, no one-letter names;
  revisions ``rev-01``. ``project.json`` is for the code and the agent, so it lives in ``99-work/``, out of the
  modeller's way. The free-floating run (format 1 ``3.2``) is not part of the workflow: format 2 has no folder for it::

    README.md
    00-inputs/  01-open_project/  02-read_building/  03-outlines_verticals/  04-rooms/
    05-openings_shading_zones/  06-model/  98-log/
    99-work/  project.json  01-open_project/  02-plans/ (stage A)  03-schema/ (stage B)  05-compile/
              06-model_report/  agent/

Format 0 projects are never migrated; every path the code uses goes through this module.
"""

from __future__ import annotations

import json
from pathlib import Path

# sub-phase id -> folder (format 1), gate name in state.yaml, title
SUBPHASES: dict[str, dict[str, str]] = {
    "0": {"dir": "F0-project-card", "gate": "F0", "title": "Project card"},
    "1.1": {"dir": "F1-understand/1.1-programme", "gate": "F1.1", "title": "Reading & programme"},
    "2.1": {"dir": "F2-schema/2.1-envelope", "gate": "F2.1", "title": "Envelope & verticals"},
    "2.2": {"dir": "F2-schema/2.2-rooms", "gate": "F2.2", "title": "Rooms"},
    "2.3": {"dir": "F2-schema/2.3-openings-zones", "gate": "F2.3", "title": "Openings, shading & zones"},
    "3.1": {"dir": "F3-model/3.1-compile-deliver", "gate": "F3.1", "title": "Compile, audit & deliver"},
    "3.2": {"dir": "F3-model/3.2-free-floating", "gate": "F3.2", "title": "Free-floating"},
}
ORDER = list(SUBPHASES)
# the workflow's phases: number and name shown to people; the
# sub-phase ids and the gate keys of state.yaml (F0 … F3.1) stay as the code's keys
PHASES: dict[str, tuple[int, str]] = {
    "0": (1, "Open the project"),
    "1.1": (2, "Read the building"),
    "2.1": (3, "Fix outlines and verticals"),
    "2.2": (4, "Draw the rooms"),
    "2.3": (5, "Define openings, shading and zones"),
    "3.1": (6, "Compile, audit and deliver"),
}
LATEST = 2  # the format a new project is created in

# format 2: one flat folder per workflow phase, numbered with the phase number
DIRS_V2: dict[str, str] = {
    "0": "01-open_project",
    "1.1": "02-read_building",
    "2.1": "03-outlines_verticals",
    "2.2": "04-rooms",
    "2.3": "05-openings_shading_zones",
    "3.1": "06-model",
}
TOP_V2 = {"inputs": "00-inputs", "log": "98-log", "work": "99-work"}
# machine folders inside the work folder: format 2 names, formats 0 and 1 names
WORK_V2 = {"F0": "01-open_project", "A": "02-plans", "B": "03-schema", "compile": "05-compile",
           "report": "06-model_report"}  # numbered with the phase that creates them; agent/ serves every phase
CONFIG = "project.json"


def order(fmt: int) -> list[str]:
    """The sub-phases of a project in format `fmt`, in working order (format 2 has no free-floating run)."""
    return [s for s in ORDER if fmt < 2 or s in DIRS_V2]


def subphase_dir(sid: str, fmt: int) -> str:
    """Folder of a sub-phase, relative to the project root, in format `fmt` (>= 1)."""
    sid = subphase_id(sid)
    if fmt >= 2 and sid not in DIRS_V2:
        raise ValueError(f"sub-phase {sid} is not part of the workflow in format 2 projects (free-floating run, "
                         "removed 2026-12-11)")
    return DIRS_V2[sid] if fmt >= 2 else SUBPHASES[sid]["dir"]


def phase_label(sid: str, short: bool = False) -> str:
    """'2.3' -> 'Phase 5 · Define openings, shading and zones' ('Phase 5' when short); the free-floating run,
    outside the workflow, keeps its sub-phase name."""
    if sid not in PHASES:
        return f"F{sid} {SUBPHASES[sid]['title']}" if not short else f"F{sid}"
    n, title = PHASES[sid]
    return f"Phase {n}" if short else f"Phase {n} · {title}"


def phase_number(sid: str) -> str:
    """'2.3' -> '5': what a command takes and a message names (the free-floating run keeps '3.2')."""
    return str(PHASES[sid][0]) if sid in PHASES else sid


# the gate keys of 98-log/state.yaml in format 2: what a person reads (phase-5); the code keeps F0 … F3.1 in memory
DISK_GATE = {**{sid: f"phase-{n}" for sid, (n, _) in PHASES.items()}, "3.2": "free_floating"}
_FROM_DISK = {v: k for k, v in DISK_GATE.items()}
_GATE_SID = {v["gate"]: k for k, v in SUBPHASES.items()}


def _rev_disk(rev: str) -> str:
    n = rev_number(rev)
    return f"rev-{n:02d}" if n is not None else rev


def state_from_disk(state: dict) -> dict:
    """A state.yaml as read -> the code's keys: gates ``phase-5`` -> ``F2.3``, stale ``phase-5`` -> ``2.3``,
    delivered ``phase-5/rev-10`` -> ``F2.3/rev-10``. Formats 0 and 1 (already in those keys) are returned as they are."""
    if not isinstance(state, dict):
        return {}
    gate = lambda k: SUBPHASES[_FROM_DISK[k]]["gate"] if k in _FROM_DISK else k
    out = dict(state)
    if isinstance(state.get("gates"), dict):
        out["gates"] = {gate(k): v for k, v in state["gates"].items()}
    if isinstance(state.get("stale"), list):
        out["stale"] = [_FROM_DISK.get(str(x), x) for x in state["stale"]]
    if isinstance(state.get("delivered"), dict):
        out["delivered"] = {"/".join([gate(k.split("/")[0])] + k.split("/")[1:]): v for k, v in state["delivered"].items()}
    elif isinstance(state.get("delivered"), list):
        out["delivered"] = ["/".join([gate(k.split("/")[0])] + k.split("/")[1:]) for k in state["delivered"]]
    return out


def state_to_disk(state: dict, fmt: int) -> dict:
    """The code's keys -> those written in state.yaml: format 2 writes ``phase-5`` (gates, stale, delivered) and
    ``rev-NN`` revisions; formats 0 and 1 are written as they are."""
    if fmt < 2:
        return state
    gate = lambda k: DISK_GATE.get(_GATE_SID.get(k, ""), k)
    item = lambda k: "/".join([gate(k.split("/")[0])] + [_rev_disk(x) for x in k.split("/")[1:]])
    out = dict(state)
    if isinstance(state.get("gates"), dict):
        out["gates"] = {gate(k): v for k, v in state["gates"].items()}
    if isinstance(state.get("stale"), list):
        out["stale"] = [DISK_GATE.get(str(x), x) for x in state["stale"]]
    if isinstance(state.get("delivered"), dict):
        out["delivered"] = {item(k): v for k, v in state["delivered"].items()}
    elif isinstance(state.get("delivered"), list):
        out["delivered"] = [item(k) for k in state["delivered"]]
    return out


# file names inside a phase folder of format 2: lower case; the files people
# read on top, the machine's files in verification/; phase 6 numbered in reading order with the project name
VERIFICATION = "verification"
_STAY = {"review.md", "review.html", "feedback.yaml", "feedback-3d.yaml", "feedback-editor.yaml", "session.json"}
_MACHINE = {".json", ".yaml", ".yml", ".md", ".jsonl", ".txt"}
_MACHINE_CSV = {"mapping.csv", "thermal-register.csv"}


def model_files(name: str) -> dict[str, str]:
    """Phase 6 deliverables: name written by the compile -> name in the folder (``name`` = the project's)."""
    p = name.lower()
    return {f"{p}.osm": f"01-{p}.osm", "report.pdf": f"02-{p}-verification_report.pdf",
            "viewer.html": f"03-{p}-3d_viewer.html", "sheets.pdf": f"04-{p}-plans.pdf",
            f"{p}-model.xlsx": f"05-{p}-tables.xlsx", "weather.epw": f"06-{p}-weather.epw",
            "model-report.pdf": f"07-{p}-model_report.pdf"}


def v2_file(sid: str, rel: str, name: str) -> str:
    """Where a file a command wrote in a phase folder goes in format 2 (relative to the folder): ``N00-rooms.png`` ->
    ``n00-rooms.png``; ``checks.json`` -> ``verification/checks.json``; phase 6 ``<p>.osm`` -> ``01-<p>.osm``. A name
    already in the format 2 form is returned as it is (applying it twice changes nothing)."""
    if rel in _STAY or "/" in rel:
        return rel
    low = rel.lower()
    if sid == "3.1" and low in model_files(name):
        return model_files(name)[low]
    if Path(low).suffix in _MACHINE or low in _MACHINE_CSV:
        return f"{VERIFICATION}/{low}"
    return low


def name_of(root: Path) -> str:
    """The project's name as the delivered files carry it: project.json ``name``, else the folder."""
    try:
        return json.loads(config_path(root).read_text()).get("name") or Path(root).name
    except (OSError, ValueError):
        return Path(root).name


def phase_of_folder(folder: Path) -> tuple[Path, str] | None:
    """(project root, phase id) of a revision folder or a phase folder of a format 2 project; None otherwise."""
    folder = Path(folder)
    by_dir = {d: k for k, d in DIRS_V2.items()}
    for top in (folder, folder.parent.parent):
        if top.name in by_dir and format_of(top.parent) >= 2:
            return top.parent, by_dir[top.name]
    return None


def normalize_package(folder: Path) -> dict[str, str]:
    """Rename the files of a revision (or approved) folder of a format 2 project to their format 2 names (`v2_file`);
    a newer file replaces one already there under the new name. {old: new}; nothing for other formats."""
    where = phase_of_folder(folder)
    if where is None:
        return {}
    root, sid = where
    name, moved = name_of(root), {}
    for p in sorted(Path(folder).iterdir()):
        if not p.is_file():
            continue
        new = v2_file(sid, p.name, name)
        if new != p.name:
            dest = Path(folder) / new
            dest.parent.mkdir(parents=True, exist_ok=True)
            p.replace(dest)
            moved[p.name] = new
    return moved


def final_file(folder: Path, rel: str) -> Path:
    """Where a file of a revision will be once its package is closed (format 2 name), to link to it before that."""
    where = phase_of_folder(folder)
    return Path(folder) / (v2_file(where[1], rel, name_of(where[0])) if where else rel)


def phase_file(folder: Path, rel: str) -> Path:
    """A file of a phase or revision folder by the name the code writes (``report.pdf``, ``N00-rooms.png``): its
    format 2 name when that file exists, else the name as given (formats 0 and 1, or a package not yet renamed)."""
    folder = Path(folder)
    where = phase_of_folder(folder)
    if where is not None:
        new = folder / v2_file(where[1], rel, name_of(where[0]))
        if new.exists():
            return new
    return folder / rel


def package_name(sid: str, fmt: int) -> str:
    """Name of a phase in a package's manifest and in state.yaml: ``phase-5`` (format 2), ``F2.3`` before."""
    return DISK_GATE[sid] if fmt >= 2 else SUBPHASES[sid]["gate"]


def feedback_name(stage: str, k: int, fmt: int) -> str:
    """File of an editor's feedback export in 98-log/editor-feedback: ``phase-3-rev-01.yaml`` (outline editor) or
    ``phase-4-rev-01.yaml`` (rooms editor); before format 2 ``F2.1-r1.yaml`` / ``F2-board-r1.yaml``."""
    if fmt >= 2:
        return f"{DISK_GATE['2.1' if stage == 'outline' else '2.2']}-rev-{k:02d}.yaml"
    return f"{'F2.1' if stage == 'outline' else 'F2-board'}-r{k}.yaml"


def subphase_id(name: str) -> str:
    """'5', 'phase 5', 'p5', '2.2', 'F2.2', '2.2-rooms', 'F2-schema/2.2-rooms', '04-rooms', 'F0', '0' -> canonical
    sub-phase id; ValueError otherwise. A bare number 1-6 is a workflow phase; '0' is still the project card."""
    s = str(name).strip().rstrip("/").split("/")[-1]
    low = s.lower().replace("phase", "").replace("_", "").replace("-", "").replace(" ", "")
    low = low[1:] if low[:1] == "p" and low[1:].isdigit() else low
    if low.isdigit() and s.lower().lstrip("p").lstrip("hase -_").isdigit():
        by_number = {n: k for k, (n, _) in PHASES.items()}
        if int(low) in by_number:
            return by_number[int(low)]
    by_dir = {d: k for k, d in DIRS_V2.items()}
    if s in by_dir:  # format 2 folder: 04-rooms
        return by_dir[s]
    if s[:2].isdigit() and s[2:3] == "-":  # format 2 folder of the first draft: 04-PH2.2-rooms
        s = s[3:]
    s = s[2:] if s[:2] in ("PH", "Ph", "ph") and s[2:3].isdigit() else s
    s = s[1:] if s[:1] in "Ff" and s[1:2].isdigit() else s
    s = s.split("-", 1)[0]
    if s in ("0", "0.0"):
        return "0"
    if s in SUBPHASES:
        return s
    if s == "3.3":  # v0.3 name of the free-floating run
        return "3.2"
    raise ValueError(f"unknown phase {name!r} (known: 1-6, or the earlier ids {', '.join(ORDER)}, or their "
                     f"folder names)")


def config_path(root: Path) -> Path:
    """The project.json of a project: `99-work/project.json` (format 2), else at the root. A folder with neither
    gives the format 2 place only when it already has a `99-work/` folder, else the root."""
    root = Path(root)
    v2 = root / TOP_V2["work"] / CONFIG
    if v2.exists():
        return v2
    top = root / CONFIG
    return top if top.exists() or not (root / TOP_V2["work"]).is_dir() else v2


def new_config_path(root: Path, fmt: int) -> Path:
    """Where a new project of format `fmt` writes its project.json."""
    return Path(root) / TOP_V2["work"] / CONFIG if fmt >= 2 else Path(root) / CONFIG


def is_project(root: Path) -> bool:
    root = Path(root)
    return (root / CONFIG).exists() or (root / TOP_V2["work"] / CONFIG).exists()


def format_of(root: Path) -> int:
    try:
        return int(json.loads(config_path(root).read_text()).get("layout", 0))
    except (OSError, ValueError, TypeError):
        return 0


class Layout:
    def __init__(self, root: Path, fmt: int | None = None):
        self.root = Path(root)
        self.format = format_of(self.root) if fmt is None else fmt

    @property
    def v1(self) -> bool:
        """Folders per sub-phase (format 1 or later)."""
        return self.format >= 1

    @property
    def v2(self) -> bool:
        return self.format >= 2

    # machine
    @property
    def work(self) -> Path:
        return self.root / (TOP_V2["work"] if self.v2 else "_work" if self.v1 else "work")

    @property
    def config(self) -> Path:
        """project.json: in the work folder (format 2), else at the root."""
        return self.work / CONFIG if self.v2 else self.root / CONFIG

    @property
    def plans(self) -> Path:
        """Stage A, the normalised plans (`99-work/plans`; `A` before format 2)."""
        return plans_of(self.work)

    @property
    def schema(self) -> Path:
        """Stage B, the energy schema (`99-work/schema`; `B` before format 2)."""
        return schema_of(self.work)

    @property
    def open_project_work(self) -> Path:
        """Machine files of phase 1 (`99-work/open_project`; `F0` before format 2)."""
        return self.work / (WORK_V2["F0"] if self.v2 else "F0")

    @property
    def report_cache(self) -> Path:
        """Images and tables the model report reuses (`99-work/06-model_report`; `report` before format 2)."""
        return self.work / (WORK_V2["report"] if self.v2 else "report")

    @property
    def inputs(self) -> Path:
        return self.root / (TOP_V2["inputs"] if self.v2 else "inputs")

    def input_rel(self, *parts: str) -> str:
        """A path under the inputs folder, relative to the project root (as project.json stores it)."""
        return "/".join([self.inputs.name, *parts])

    # state and times
    @property
    def log(self) -> Path:
        return self.root / (TOP_V2["log"] if self.v2 else "log" if self.v1 else "method")

    @property
    def state(self) -> Path:
        return self.log / "state.yaml"

    @property
    def timing_jsonl(self) -> Path:
        return (self.log if self.v1 else self.work) / "timing.jsonl"

    @property
    def timing_md(self) -> Path:
        return self.log / "timing.md"

    # agent inputs
    @property
    def programme_notes(self) -> Path:
        return self.work / "agent" / "programme-notes.yaml" if self.v1 else self.root / "method" / "F1" / "notes.yaml"

    @property
    def dossier_extra(self) -> Path:
        return self.work / "agent" / "dossier.yaml" if self.v1 else self.root / "method" / "F0" / "dossier.yaml"

    # sub-phases (format 1 and later)
    def subphase_rel(self, sid: str) -> str:
        return subphase_dir(sid, max(self.format, 1))

    def subphase(self, sid: str) -> Path:
        return self.root / self.subphase_rel(sid)

    def revisions(self, sid: str) -> Path:
        return self.subphase(sid) / "revisions"

    def rev_name(self, n: int) -> str:
        """Folder name of revision `n`: rev-01 (format 2, sorts in any file browser), r1 before."""
        return f"rev-{n:02d}" if self.v2 else f"r{n}"

    def revision(self, sid: str, n: int) -> Path:
        return self.revisions(sid) / self.rev_name(n)

    def revision_numbers(self, sid: str) -> list[int]:
        d = self.revisions(sid)
        return sorted(n for p in d.iterdir() if p.is_dir() and (n := rev_number(p.name)) is not None) if d.is_dir() else []

    def latest_revision(self, sid: str) -> Path | None:
        n = self.revision_numbers(sid)
        return self.revision(sid, n[-1]) if n else None

    def next_revision(self, sid: str) -> Path:
        n = self.revision_numbers(sid)
        return self.revision(sid, (n[-1] + 1) if n else 1)

    @property
    def card(self) -> Path:
        """The project card the commands read: format 1 = approved, else the latest draft revision."""
        if not self.v1:
            return self.root / "method" / "project-card.yaml"
        top = phase_file(self.subphase("0"), "project-card.yaml")
        if top.exists():
            return top
        last = self.latest_revision("0")
        return phase_file(last or self.revision("0", 1), "project-card.yaml")

    @property
    def feedback(self) -> Path:
        """Where the rooms editor exports its echo/compare feedback: `method/feedback` (formats 0 and 1),
        `98-log/editor-feedback` (format 2). Gate feedback stays inside each revision."""
        return self.log / "editor-feedback" if self.v2 else self.root / "method" / "feedback"

    @property
    def compile_copy(self) -> Path:
        """Default target of `board --integrate` / `run` (format 1+): the project-shaped copy stage C compiles."""
        return self.work / (WORK_V2["compile"] if self.v2 else "compile")

    @property
    def compile_osm(self) -> Path:
        """The OSM stage C writes in the compile copy (same layout as the project it copies)."""
        return Layout(self.compile_copy, self.format).schema / "building.osm"


def check_room_to_space(cfg: dict) -> None:
    """The room -> space block of F1.1 (was F1.2) is method only until a real case needs it."""
    if (cfg.get("activation") or {}).get("room_to_space"):
        raise ValueError("activation.room_to_space: the room -> space block (core/perimeter, grouping) is not built "
                         "yet; it is built with the first real case that needs it, with its form "
                         "proposed first. Switch it off to go on with 1 room = 1 space")


def work_dir(root: Path) -> Path:
    return Layout(root).work


def _v2_work(work: Path) -> bool:
    return Path(work).name == TOP_V2["work"]


def model_name(root: Path) -> str:
    """Name Dragonfly gives the model (and ``<name>_Building`` in the OSM): the project's name,
    project.json ``name``, else the folder. The compile copy carries the project.json of the project it copies."""
    return name_of(root)


def plans_of(work: Path) -> Path:
    """Stage A folder inside a work folder (`99-work/plans`, `_work/A`, `work/A`)."""
    return Path(work) / (WORK_V2["A"] if _v2_work(work) else "A")


def schema_of(work: Path) -> Path:
    """Stage B folder inside a work folder (`99-work/schema`, `_work/B`, `work/B`)."""
    return Path(work) / (WORK_V2["B"] if _v2_work(work) else "B")


def rev_number(name: str) -> int | None:
    """`rev-07`, `r07`, `r7` -> 7; anything else -> None."""
    for pre in ("rev-", "r"):
        if name.startswith(pre) and name[len(pre):].isdigit():
            return int(name[len(pre):])
    return None


def from_programme(cfg: dict) -> dict | None:
    """`space_types.from_programme` of a project.json: None (off) when null, or when absent in a format 0 project; a
    dict otherwise, `{}` meaning on with every default. Formats 1 and 2 read the approved phase 2 programme by default
    (2026-12-17: a project without the key got generic types, Room / LargeRoom, after approving its room types)."""
    st = cfg.get("space_types") or {}
    if "from_programme" not in st:
        return {} if int(cfg.get("layout", 0) or 0) >= 1 else None
    p = st["from_programme"]
    return None if p is None else dict(p)


def programme_csv(project) -> str | None:
    """The approved programme the later steps read, relative to the project root: `space_types.from_programme.
    programme` if set; format 1 = `F1-understand/1.1-programme/programme.csv` (approved), else the latest revision;
    format 0 = the last `method/F1/r<k>/programme.csv`."""
    pcfg = from_programme(project.cfg) or {}
    if pcfg.get("programme"):
        return pcfg["programme"]
    lay = Layout(project.root, int(project.cfg.get("layout", 0)))
    if lay.v1:
        top = lay.subphase("1.1") / "programme.csv"
        last = lay.latest_revision("1.1")
        f = top if top.exists() else (last / "programme.csv" if last else None)
    else:
        found = sorted((project.root / "method" / "F1").glob("r*/programme.csv"),
                       key=lambda p: int(p.parent.name[1:]) if p.parent.name[1:].isdigit() else 0)
        f = found[-1] if found else None
    return f.relative_to(project.root).as_posix() if f is not None and f.exists() else None
