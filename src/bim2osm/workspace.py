"""Where projects live: the bim2osm workspace.

Projects never live inside the tool's repository. A workspace is a plain folder::

    bim2osm-workspace/
      workspace.yaml     schema_version, and the list is just the folders under projects/
      README.md
      projects/<project>/

The workspace is found, in this order: the ``BIM2OSM_WORKSPACE`` environment variable; ``workspace`` in
``~/.config/bim2osm/config.yaml`` (written by ``bim2osm workspace init``); the default ``~/bim2osm-workspace``.

A project argument of any command may be a path (``./x``, ``/abs/x``, ``data/x``) or a bare name: a bare name that
is not an existing folder of the current directory is ``<workspace>/projects/<name>``.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

from bim2osm.layout import is_project

ENV = "BIM2OSM_WORKSPACE"
DEFAULT = Path("~/bim2osm-workspace")
SCHEMA_VERSION = 1


def config_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "bim2osm" / "config.yaml"


def _from_config() -> Path | None:
    f = config_file()
    try:
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    w = data.get("workspace") if isinstance(data, dict) else None
    return Path(w).expanduser() if w else None


def root() -> Path:
    """The workspace folder (it may not exist yet)."""
    env = os.environ.get(ENV)
    if env:
        return Path(env).expanduser()
    return _from_config() or DEFAULT.expanduser()


def projects_dir(ws: Path | None = None) -> Path:
    return (ws or root()) / "projects"


def resolve(arg: str | Path) -> Path:
    """A project argument -> its folder. Paths are kept; a bare name goes to the workspace unless a folder of that
    name exists in the current directory."""
    s = str(arg)
    p = Path(s).expanduser()
    if p.is_absolute() or "/" in s or os.sep in s or s in (".", "..") or p.exists():
        return p
    return projects_dir() / s


README = """# bim2osm workspace

Projects made with [bim2osm](https://github.com/roruizf/bim2osm), one folder each under `projects/`.

- New project: `bim2osm ingest <name> <files…>` (a bare name is created here).
- Where a project is: `bim2osm status <name>` (it also rewrites the project's `README.md`).
- Each project lists its folders in working order: `00-inputs`, `01-open_project` … `06-model` (one per phase),
  `98-log`, `99-work`.

Client files stay here, never in the bim2osm repository. Back this folder up like any other project folder.
"""


def init(path: Path | None = None, write_config: bool = True) -> dict:
    """Create (or complete) a workspace; record it in the user config so bare project names find it."""
    ws = Path(path).expanduser().resolve() if path else root().resolve()
    (ws / "projects").mkdir(parents=True, exist_ok=True)
    made = []
    if not (ws / "workspace.yaml").exists():
        (ws / "workspace.yaml").write_text(
            "# bim2osm workspace (bim2osm.workspace). Projects are the folders under projects/.\n"
            f"schema_version: {SCHEMA_VERSION}\n", encoding="utf-8")
        made.append("workspace.yaml")
    if not (ws / "README.md").exists():
        (ws / "README.md").write_text(README, encoding="utf-8")
        made.append("README.md")
    cfg = None
    if write_config:
        cfg = config_file()
        data = {}
        if cfg.exists():
            try:
                data = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
            except yaml.YAMLError:
                data = {}
        data["workspace"] = str(ws)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return {"workspace": ws, "created": made, "config": cfg}


def list_projects(ws: Path | None = None) -> list[Path]:
    d = projects_dir(ws)
    return sorted(p for p in d.iterdir() if is_project(p)) if d.is_dir() else []
