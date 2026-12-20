"""Convert a format 1 project to format 2 (numbered folders, bim2osm.layout) and optionally move it into the workspace.

What changes:

- folders are renamed: ``inputs`` -> ``00-inputs``, ``F0-project-card`` -> ``01-open_project``,
  ``F1-understand/1.1-programme`` -> ``02-read_building`` … ``F3-model/3.1-compile-deliver`` -> ``06-model``,
  ``log`` -> ``98-log``, ``_work`` -> ``99-work`` with ``F0`` -> ``01-open_project``, ``A`` -> ``02-plans``,
  ``B`` -> ``03-schema``, ``compile`` -> ``05-compile``, ``report`` -> ``06-model_report`` inside it; the free-floating run (``F3-model/3.2-free-floating``, no longer part of the workflow)
  is kept in ``99-work/free_floating``; the emptied phase parents (``F1-understand``…) are removed;
  ``method/feedback`` (rooms editor exports) goes to ``98-log/editor-feedback``;
- ``project.json`` moves to ``99-work/project.json`` (it is for the code and the agent);
- revisions are renamed: ``r5`` -> ``rev-05``;
- path strings are rewritten in the files the tool reads back: ``project.json``, ``98-log/state.yaml``, and the
  JSON/YAML files of ``99-work`` (including the compile copy, which is migrated the same way);
- ``project.json -> "layout"`` becomes 2 and ``README.md`` is rewritten.

What does not change: the content of approved and delivered files (their hashes in ``state.yaml`` stay valid, so no
gate goes stale), the contents of ``revisions/`` (archives: an old ``review.html`` may name old folders), file
contents of inputs.

``plan()`` lists every move and rewrite without touching anything (``--dry-run``); ``run()`` refuses when a target
already exists, so a half-done migration is never overwritten.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import yaml

from bim2osm.ingest import SUMS_V2
from bim2osm.layout import (
    CONFIG,
    DIRS_V2,
    ORDER,
    SUBPHASES,
    TOP_V2,
    VERIFICATION,
    WORK_V2,
    Layout,
    feedback_name,
    format_of,
    name_of,
    normalize_package,
    state_from_disk,
    state_to_disk,
    v2_file,
)

TEXT_SUFFIXES = {".json", ".yaml", ".yml"}
SKIP_DIRS = {"backups", "free-floating", "run", "sandbox", "removed-inputs"}  # large or historical: not rewritten


FREE_FLOATING = f"{TOP_V2['work']}/free_floating"


def _folder_pairs() -> list[tuple[str, str]]:
    """(format 1 folder, format 2 folder), in the order they are moved."""
    pairs = [(SUBPHASES[s]["dir"], DIRS_V2[s]) for s in ORDER if s in DIRS_V2]
    pairs += [("inputs", TOP_V2["inputs"]), ("log", TOP_V2["log"]), ("_work", TOP_V2["work"]),
              ("method/feedback", f"{TOP_V2['log']}/editor-feedback")]
    # after _work: moved into 99-work, which must not exist before _work becomes it
    return pairs + [(SUBPHASES[s]["dir"], FREE_FLOATING) for s in ORDER if s not in DIRS_V2]


def _renames() -> list[tuple[str, str]]:
    """(format 1 path, format 2 path), longest first so a prefix never shadows a longer one."""
    pairs = _folder_pairs() + [(f"_work/{old}", f"{TOP_V2['work']}/{new}") for old, new in WORK_V2.items()]
    return sorted(pairs, key=lambda p: -len(p[0]))


def _rewrite(text: str) -> str:
    """Rewrite path strings: a format 1 folder at the start of a relative path, or after '/' or a quote/space."""
    for old, new in _renames():
        text = re.sub(rf"(?<![\w.-]){re.escape(old)}(?=/)", new, text)
        if "-" in old:  # a sub-phase folder named alone (`F2-schema/2.2-rooms`); never `log`, `inputs`: JSON keys
            text = re.sub(rf"(?<![\w.-]){re.escape(old)}(?=[\"'`\s,)\]]|$)", new, text, flags=re.MULTILINE)
    # revisions/r5 -> revisions/rev-05 and gate/revision ids F2.2/r5 -> F2.2/rev-05
    text = re.sub(r"(revisions/)r(\d+)(?!\d)", lambda m: f"{m[1]}{_rev(m[2])}", text)
    text = re.sub(r"\b(F\d(?:\.\d)?/)r(\d+)(?!\d)", lambda m: f"{m[1]}{_rev(m[2])}", text)
    return text


def _rev(n: str) -> str:
    return f"rev-{int(n):02d}"


def _state_rewrite(text: str) -> str:
    text = _rewrite(text)
    return re.sub(r"(^\s*revision: )r(\d+)\s*$", lambda m: f"{m[1]}{_rev(m[2])}", text, flags=re.MULTILINE)


def _state_keys(text: str) -> str:
    """Gate keys of state.yaml as a person reads them (``F2.3`` -> ``phase-5``); unchanged if it is not valid YAML."""
    try:
        state = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return text
    state = state_to_disk(state_from_disk(state), 2)
    state["layout"] = 2
    return yaml.safe_dump(state, sort_keys=False, allow_unicode=True, width=120)


def _rev_moves(root: Path, sp_dir: Path) -> list[tuple[Path, Path]]:
    rv = sp_dir / "revisions"
    if not rv.is_dir():
        return []
    return [(p, p.with_name(_rev(p.name[1:]))) for p in sorted(rv.iterdir())
            if p.is_dir() and p.name[:1] == "r" and p.name[1:].isdigit()]


def plan(root: Path) -> dict:
    """Every move and rewrite `run` would make; nothing is touched."""
    root = Path(root)
    fmt = format_of(root)
    if fmt == 0:
        raise ValueError(f"{root}: format 0 project (no \"layout\" in project.json): it is not migrated")
    if fmt >= 2:
        return {"root": root, "format": fmt, "moves": [], "rewrites": [], "nested": []}
    moves: list[tuple[Path, Path]] = []
    for old, new in _folder_pairs():
        if (root / old).exists():
            moves.append((root / old, root / new))
    for old, new in WORK_V2.items():  # one-letter machine folders get a name (moved after _work itself)
        if (root / "_work" / old).exists():
            moves.append((root / TOP_V2["work"] / old, root / TOP_V2["work"] / new))
    if (root / CONFIG).exists():
        moves.append((root / CONFIG, root / TOP_V2["work"] / CONFIG))
    rewrites = [root / "project.json", root / "log" / "state.yaml"]
    work = root / "_work"
    nested = [work / "compile"] if (work / "compile" / CONFIG).exists() else []
    if work.is_dir():
        for p in sorted(work.rglob("*")):
            rel = p.relative_to(work).parts
            if nested and rel[:1] == ("compile",):
                continue  # the compile copy is a project of its own: migrated by itself
            if p.is_file() and p.suffix in TEXT_SUFFIXES and not (set(rel) & SKIP_DIRS):
                rewrites.append(p)
    return {"root": root, "format": fmt, "moves": moves, "rewrites": [p for p in rewrites if p.exists()],
            "nested": nested}


def _migrate_in_place(root: Path) -> dict:
    p = plan(root)
    if p["format"] >= 2:
        return {"root": root, "moved": 0, "rewritten": 0, "revisions": 0, "already": True}
    for _, dest in p["moves"]:
        if dest.exists():
            raise FileExistsError(f"{dest} exists: migrate refuses to merge folders (move it away first)")
    nested = []
    for sub in p["nested"]:  # the compile copy is a project in the same layout: migrated first, as a project
        if format_of(sub) == 1:
            nested.append(_migrate_in_place(sub))
    # rewrite text first (paths are still the old ones), then move
    rewritten = 0
    for f in p["rewrites"]:
        old = f.read_text(encoding="utf-8")
        new = _state_rewrite(old) if f.name == "state.yaml" else _rewrite(old)
        if f.name == "state.yaml":
            new = _state_keys(new)
        if f.name == "project.json":
            cfg = json.loads(new)
            cfg["layout"] = 2
            new = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
        if new != old:
            f.write_text(new, encoding="utf-8")
            rewritten += 1
    revs = 0
    for s in ORDER:
        for a, b in _rev_moves(root, root / SUBPHASES[s]["dir"]):
            a.rename(b)
            revs += 1
    for src, dest in p["moves"]:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
    for fb in sorted((root / TOP_V2["log"] / "editor-feedback").glob("*.yaml")):  # F2.1-r1 -> phase-3-rev-01
        m = re.fullmatch(r"(F2\.1|F2-board)-r(\d+)\.yaml", fb.name)
        if m:
            fb.rename(fb.with_name(feedback_name("outline" if m[1] == "F2.1" else "rooms", int(m[2]), 2)))
    renamed = _rename_files(root)
    for parent in ("F1-understand", "F2-schema", "F3-model", "method"):
        d = root / parent
        if d.is_dir() and not any(d.rglob("*")):
            shutil.rmtree(d)
    return {"root": root, "moved": len(p["moves"]), "rewritten": rewritten, "revisions": revs, "files": renamed,
            "nested": nested,
            "left": sorted(x.name for x in root.iterdir() if x.name in ("F1-understand", "F2-schema", "F3-model",
                                                                          "method"))}


def _fix_links(page: Path, sid: str, name: str) -> bool:
    """The links of a review page to files of the project (the 3D viewer button), to their format 2 folders and
    names. True when the page changed (its hash is then recorded again)."""
    if not page.is_file():
        return False
    by_dir = {d: k for k, d in DIRS_V2.items()}
    html = page.read_text(encoding="utf-8")

    old_top = len(SUBPHASES[sid]["dir"].split("/"))  # depth of the phase folder below the root, format 1

    def fix(m: re.Match) -> str:
        path = _rewrite(m[2])
        ups = len(re.match(r"(\.\./)*", path)[0]) // 3
        old, new = (old_top, 1) if m[1] == "data-top" else (old_top + 2, 3)  # data-top: the page on top
        if ups == old:  # a path from the project root: one level less deep in format 2
            path = "../" * new + path[3 * ups:]
        parts = path.split("/")
        target = next((by_dir[p] for p in parts if p in by_dir), sid)
        parts[-1] = v2_file(target, parts[-1], name) if parts[-1] else parts[-1]
        return f'{m[1]}="{"/".join(parts)}"'

    new = re.sub(r'\b(href|data-top)="((?![a-z]+:|#)[^"]+)"', fix, html)
    if new == html:
        return False
    page.write_text(new, encoding="utf-8")
    return True


def _rename_files(root: Path) -> int:
    """File names of format 2 in every phase folder and revision, and ``sha256sums.txt`` in the inputs.
    Contents do not change: each manifest lists the new names with the same hashes, and the hashes of state.yaml are
    keyed by the new names (only the manifests' own hash is new), so every gate stays approved."""
    from bim2osm.package import _sha, read_state, write_state

    lay = Layout(root)
    name, n = name_of(root), 0
    for sums in sorted(lay.inputs.glob("*/SHA256SUMS")):
        sums.rename(sums.with_name(SUMS_V2))
        n += 1
    state = read_state(lay)
    for sid, d in DIRS_V2.items():
        folder = root / d
        if not folder.is_dir():
            continue
        revs = sorted(p for p in (folder / "revisions").iterdir() if p.is_dir()) if (folder / "revisions").is_dir() else []
        new_name = lambda k: v2_file(sid, k, name)  # noqa: B023 (used in this iteration)
        for f in [*revs, folder]:
            moved = normalize_package(f)
            n += len(moved)
            links = _fix_links(f / "review.html", sid, name)
            mf = f / VERIFICATION / "manifest.json"
            if (moved or links) and mf.exists():
                data = json.loads(mf.read_text())
                if isinstance(data.get("files"), dict):
                    data["files"] = {new_name(k): v for k, v in data["files"].items()}
                    if links and "review.html" in data["files"]:
                        data["files"]["review.html"] = _sha(f / "review.html")
                    if isinstance(data.get("osm"), str):
                        data["osm"] = new_name(data["osm"])
                    mf.write_text(json.dumps(data, indent=1))
        gate = (state.get("gates") or {}).get(SUBPHASES[sid]["gate"])
        if gate and isinstance(gate.get("hashes"), dict):
            hashes = {}
            for k, v in gate["hashes"].items():
                k2 = new_name(k)
                again = k2.endswith("manifest.json") or k2 == "review.html"  # the only files migration rewrites
                hashes[k2] = _sha(folder / k2) if again and (folder / k2).exists() else v
            gate["hashes"] = hashes
    write_state(lay, state)
    return n


def run(root: Path, into: Path | None = None) -> dict:
    """Migrate `root` to format 2 in place; with `into` (a folder, e.g. the workspace's projects/), move it to
    `into/<name>` first. Returns a summary; README.md is rewritten."""
    root = Path(root)
    if into is not None:
        dest = Path(into) / root.name
        if dest.exists():
            raise FileExistsError(f"{dest} exists")
        plan(root)  # refuses format 0 before anything moves
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(root), str(dest))
        root = dest
    res = _migrate_in_place(root)
    from bim2osm.package import write_readme

    write_readme(root)
    res["root"] = root
    return res
