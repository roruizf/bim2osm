"""Review packages, approval and the project README (format 1; bim2osm.layout).

A sub-phase delivers its package in ``<sub-phase>/revisions/r<k>/`` (with ``manifest.json``) and writes
``<sub-phase>/review.md`` pointing to it. ``bim2osm approve <p> <sub-phase>`` copies that revision to the
sub-phase folder (the approved current package), records hashes in ``log/state.yaml`` and rewrites
``README.md``. Feedback stays in the revision (``feedback.yaml``, editor ``session.json``).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import date, datetime
from pathlib import Path

import yaml

from bim2osm import atomic
from bim2osm.layout import (
    ORDER,
    SUBPHASES,
    VERIFICATION,
    Layout,
    config_path,
    final_file,
    normalize_package,
    order,
    package_name,
    phase_file,
    phase_label,
    phase_number,
    phase_of_folder,
    plans_of,
    schema_of,
    state_from_disk,
    state_to_disk,
    subphase_id,
)

KEEP_IN_REVISION = {"feedback.yaml", "feedback-3d.yaml", "feedback-editor.yaml", "session.json"}  # never copied to the top
TOP_KEEP = {"review.md", "revisions"}


def _rev_int(name) -> int | None:
    """'r5', 'r05' -> 5; anything else -> None."""
    from bim2osm.layout import rev_number

    return rev_number(str(name or ""))


def _project_arg(root: Path) -> str:
    """How the README tells a person to name this project in a command: the bare name inside the workspace."""
    from bim2osm import workspace

    try:
        if root.resolve().parent == workspace.projects_dir().resolve():
            return root.name
    except OSError:
        pass
    return f"data/{root.name}" if root.parent.name == "data" else str(root)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def manifest(folder: Path, package: str) -> dict:
    """sha256 of every file of a package; a format 2 package is first given its format 2 names (`normalize_package`)
    and its manifest goes in `verification/`."""
    v2 = phase_of_folder(folder) is not None
    if v2:
        normalize_package(folder)
    files = {p.relative_to(folder).as_posix(): _sha(p) for p in sorted(folder.rglob("*"))
             if p.is_file() and p.name != "manifest.json" and not p.name.startswith("~$")}
    data = {"package": package, "date": str(date.today()), "files": files}
    out = folder / VERIFICATION / "manifest.json" if v2 else folder / "manifest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1))
    return data


def read_state(lay: Layout) -> dict:
    if lay.state.exists():
        try:
            return state_from_disk(yaml.safe_load(lay.state.read_text(encoding="utf-8")) or {})
        except yaml.YAMLError:
            return {}
    return {}


def write_state(lay: Layout, state: dict) -> None:
    lay.state.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_text(lay.state, yaml.safe_dump(state_to_disk(state, lay.format), sort_keys=False, allow_unicode=True,
                                                width=120))


def deliver(root: Path, sid: str, rev_dir: Path, measured: list[str], look: list[str],
            questions: list[str] | None = None) -> Path:
    """Close a candidate package: manifest in `rev_dir`, `review.md` of the sub-phase, `delivered` in state, README."""
    lay = Layout(root)
    sid = subphase_id(sid)
    sp = SUBPHASES[sid]
    moved = normalize_package(rev_dir)  # format 2 names; the files to look at are named as they are now
    look = [moved.get(x, x) for x in look]
    manifest(rev_dir, f"{package_name(sid, lay.format)}/{rev_dir.name}")
    rel = rev_dir.relative_to(lay.subphase(sid)).as_posix()
    lines = [f"# Review: {phase_label(sid)} — {rev_dir.name}", "",
             f"Status: **waiting for the modeller** (delivered {date.today()}).", "",
             f"Look at `{rel}/`: " + ", ".join(f"`{x}`" for x in look), "", "## Measured", ""]
    lines += [f"- {m}" for m in measured] or ["- (nothing measured)"]
    lines += ["", "## Questions (recommendation first)", ""]
    if questions is None and (rev_dir / "registers.yaml").exists():  # the open questions of the package
        import yaml

        reg = yaml.safe_load((rev_dir / "registers.yaml").read_text()) or {}
        questions = []
        for q in reg.get("questions") or []:
            rec = next((o for o in q.get("options") or [] if o.get("key") == q.get("recommended")), {})
            questions.append(f"**{q['id']}** {q.get('title', '')} Rec: {rec.get('key', '?')} {rec.get('label', '')}".strip())
    empty = "No open questions: check the items marked (!) and the assumptions." if questions == [] else \
        "(the agent adds them here and in the chat)"
    lines += [f"{i}. {q}" for i, q in enumerate(questions or [], 1)] or [empty]
    page = (rev_dir / "review.html").exists()
    n = phase_number(sid)
    lines += ["", "## Answer", "",
              (f"Open `{rel}/review.html` in a browser, answer the questions and comment what is wrong, press "
               f"**Export feedback** and save the file as `{rel}/feedback.yaml` (or paste it in the chat). " if page else "")
              + (f"{'Or answer' if page else 'Answer'} in the chat (\"ok\", or corrections by number); the agent writes "
                 f"`{rel}/feedback.yaml` and runs `bim2osm approve <project> {n}`.")]
    (lay.subphase(sid) / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    state = read_state(lay)
    state.setdefault("project", root.name)
    state.setdefault("layout", lay.format)
    state.setdefault("delivered", {})[f"{sp['gate']}/{rev_dir.name}"] = {"date": str(date.today())}
    write_state(lay, state)
    write_readme(root)
    return lay.subphase(sid) / "review.md"


AGREED = {"", "ok", "okay", "yes", "si", "sí", "agreed", "de acuerdo"}


def feedback_problems(rev: Path, questions: list[dict], with_corrections: bool, must_redo, how: str) -> list[str]:
    """What the modeller's ``feedback.yaml`` of a revision asks and the revision does not show yet. ``must_redo(item)``:
    a correction that always needs a new revision; any other comment passes with --with-corrections."""
    f = rev / "feedback.yaml"
    fb = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
    items = [x for x in fb.get("items") or [] if isinstance(x, dict)]
    said = {str(x.get("id")): x for x in items}
    flag = "or approve with --with-corrections if it changes nothing on the page"
    out = []
    for q in questions:
        choice = said.get(q["id"], {}).get("choice")
        if not choice and not q.get("recommended"):
            out.append(f"{q['id']} has no answer: {q.get('text') or q.get('title', '')}")
        elif choice and choice != q.get("recommended") and not with_corrections:
            out.append(f"{q['id']} was answered {choice}, not the recommended option the revision was written with: {how}, {flag}")

    def plain(x) -> str:
        return str(x or "").strip()

    for x in items:
        text, name = plain(x.get("text") or x.get("reason")), x.get("id") or x.get("type") or " + ".join(x.get("rooms") or [])
        if must_redo(x) and (x.get("action") != "comment" or text.lower().rstrip(".! ") not in AGREED):
            out.append(f"the modeller corrected {name}" + (f" (\"{text}\")" if text else f" ({x['action']})") + f": {how}; {rev.name} stays as it was")
        elif x.get("action") in ("comment", "change", "reject") and text.lower().rstrip(".! ") not in AGREED and not with_corrections:
            out.append(f"the modeller commented {name} (\"{text}\"): {how}, {flag}")
    general = plain(fb.get("general"))
    if general.lower().rstrip(".! ") not in AGREED and not with_corrections:
        out.append(f"the modeller wrote a general comment (\"{general}\"): {how}, {flag}")
    return out


def approve(root: Path, sids: list[str], disposition: str = "approved", via: str | None = None) -> list[dict]:
    """Copy the latest revision of each sub-phase to its folder; hashes in log/state.yaml; README. `via`: how the
    modeller approved, when it was not a command (a gate closed in the editor)."""
    lay = Layout(root)
    if not lay.v1:
        raise ValueError("format 0 project (no \"layout\": 1 in project.json): approve gates in method/state.yaml "
                         "as before")
    state = read_state(lay)
    done = []
    for sid in [x for x in map(subphase_id, sids) if lay.v2 and x in ("0", "1.1")]:  # refused before anything is written
        from bim2osm import dossier, programme
        from bim2osm.extract import Project

        last = lay.latest_revision(sid)
        why = last and (dossier if sid == "0" else programme).blockers(Project.load(root), last, disposition == "approved-with-corrections")
        if why:
            raise ValueError(f"phase {phase_number(sid)} cannot be closed ({last.name}):\n" + "\n".join(f"- {x}" for x in why))
    for raw in sids:
        sid = subphase_id(raw)
        if sid == "2.1" and lay.v2 and (r := lay.latest_revision(sid)) and not phase_file(r, "outlines.csv").exists():
            raise ValueError(f"phase 3 cannot be closed ({r.name}): it is the proposal, nothing is frozen. Correct it in the "
                             f"editor (bim2osm board {_project_arg(root)}) and press Close phase 3")
        if sid == "2.2" and lay.v2 and (r := lay.latest_revision(sid)) and not phase_file(r, "rooms-vs-programme.csv").exists():
            raise ValueError(f"phase 4 cannot be closed ({r.name}): it is the proposal. Correct it in the editor "
                             f"(bim2osm board {_project_arg(root)}) and press Close phase 4")
        if sid == "3.1" and lay.v2 and (a := lay.schema / "audit.json").exists():
            from bim2osm.audit import G1_NOT_RUN

            g1 = next((c for c in json.loads(a.read_text()).get("checks", []) if c.get("id") == "G1"), None)
            if g1 is None or g1.get("status") == G1_NOT_RUN:
                raise ValueError("phase 6 cannot be closed: G1 (the EnergyPlus run) was not run, so the model was never "
                                 "simulated. Put the weather file of the site in project.json -> epw (an .epw, e.g. from "
                                 f"climate.onebuilding.org) and run bim2osm run {_project_arg(root)} --from 6")
        sp, top = SUBPHASES[sid], lay.subphase(sid)
        rev = lay.latest_revision(sid)
        if rev is None:
            raise ValueError(f"{lay.subphase_rel(sid)}: no revision to approve (run the phase first)")
        if sid in ("2.1", "2.2"):  # the editor session is the feedback of an editor gate
            live = lay.schema / ("board-outline" if sid == "2.1" else "board") / "session.json"
            if live.exists():
                shutil.copy2(live, rev / "session.json")
                manifest(rev, f"{package_name(sid, lay.format)}/{rev.name}")
        if sid == "0":
            from bim2osm.dossier import seal

            if seal(root, rev, str(date.today())):
                manifest(rev, f"{package_name(sid, lay.format)}/{rev.name}")
        if normalize_package(rev):  # files added after the delivery (model report, a viewer) get their names
            manifest(rev, f"{package_name(sid, lay.format)}/{rev.name}")
        for p in top.iterdir():
            if p.name not in TOP_KEEP:
                shutil.rmtree(p) if p.is_dir() else p.unlink()
        hashes = {}
        for p in sorted(rev.rglob("*")):
            if p.is_file() and p.name not in KEEP_IN_REVISION:
                dest = top / p.relative_to(rev)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dest)
                hashes[p.relative_to(rev).as_posix()] = _sha(p)
        gate = {"phase": phase_label(sid), "date": str(date.today()), "disposition": disposition,
                "revision": rev.name, "hashes": hashes}  # phase: the name people read; the key stays F0 … F3.1
        if via:
            gate["via"] = via
        if (rev / "feedback.yaml").exists():
            gate["feedback"] = (rev / "feedback.yaml").relative_to(root).as_posix()
        if (rev / "feedback-3d.yaml").exists():  # the marks of the 3D viewer
            gate["feedback_3d"] = (rev / "feedback-3d.yaml").relative_to(root).as_posix()
        state.setdefault("gates", {})[sp["gate"]] = gate
        state.setdefault("stale", [])
        state["stale"] = [s for s in state["stale"] if s != sid]
        (top / "review.md").write_text(f"# {phase_label(sid)}: approved ({rev.name}, {date.today()})\n\n"
                                       f"The files of this folder are the approved package; its history is in "
                                       f"`revisions/`.\n", encoding="utf-8")
        done.append({"subphase": sid, "revision": rev.name, "files": len(hashes)})
        if sid == "0" and lay.v2:
            from bim2osm.dossier import hand_over
            from bim2osm.extract import Project

            done[-1]["handed"] = hand_over(Project.load(root), rev)
    write_state(lay, state)
    write_readme(root)
    return done


def mark_stale(root: Path, from_sid: str) -> list[str]:
    """Sub-phases >= from_sid already approved become stale (kept until approved again)."""
    lay = Layout(root)
    state = read_state(lay)
    gates = state.get("gates") or {}
    i = ORDER.index(subphase_id(from_sid))
    stale = sorted(set(state.get("stale") or []) | {s for s in ORDER[i:] if SUBPHASES[s]["gate"] in gates
                                                     and s in order(lay.format)}, key=ORDER.index)
    state["stale"] = stale
    write_state(lay, state)
    return stale


def _active(cfg: dict) -> dict[str, bool]:
    """Optional sub-phases switched on. Format 2 has no free-floating run (removed from the workflow, 2026-12-11)."""
    act = cfg.get("activation") or {}
    return {"2.3": act.get("openings_shading", True) or act.get("zones", False),
            "3.2": int(cfg.get("layout", 0)) < 2 and act.get("free_floating", True)}


def subphase_status(root: Path) -> list[dict]:
    lay = Layout(root)
    state = read_state(lay)
    gates, stale = state.get("gates") or {}, set(state.get("stale") or [])
    try:
        cfg = json.loads(config_path(root).read_text())
    except (OSError, ValueError):
        cfg = {}
    active = _active(cfg)
    rows = []
    for sid in order(lay.format):
        sp = SUBPHASES[sid]
        revs = lay.revision_numbers(sid)
        g = gates.get(sp["gate"])
        if not active.get(sid, True):
            word = "off"
        elif g and sid in stale:
            word = f"stale (approved {g.get('revision')}, an earlier step changed)"
        elif g and revs and revs[-1] != _rev_int(g.get("revision")):
            word = f"in review ({lay.rev_name(revs[-1])}; approved {g.get('revision')})"
        elif g:
            word = f"approved ({g.get('revision')}, {g.get('date')})"
        elif revs:
            word = f"in review ({lay.rev_name(revs[-1])})"
        else:
            word = "not started"
        rows.append({"id": sid, "dir": lay.subphase_rel(sid), "gate": sp["gate"], "title": sp["title"],
                     "label": phase_label(sid), "status": word})
    return rows


NEXT = {"0": "write the card draft in {card}, then `bim2osm run {p} --from 1`",
        "1.1": "`bim2osm run {p} --from 2` (plan normalisation + programme)",
        "2.1": "`bim2osm run {p} --from 3`, then the editor `bim2osm board {p}` (stage 1; closing phase 3 proposes "
               "the rooms)",
        "2.2": "the editor `bim2osm board {p}` (stage 2; `bim2osm run {p} --from 4` first if there are no room proposals)",
        "2.3": "`bim2osm run {p} --from 5` (compile; delivers phases 5 and 6 together)",
        "3.1": "`bim2osm run {p} --from 6`",
        "3.2": "`bim2osm run {p} --from 3.2`"}


def _phase_arg(x) -> str:
    """A logged `--from` value as a person types it now: '0' -> '1', '2.3' -> '5'; anything else as it is."""
    try:
        return phase_number(subphase_id(str(x)))
    except (KeyError, ValueError):
        return str(x)


def write_readme(root: Path) -> Path:
    """README.md of a format 1 project: state per sub-phase, what is missing, how to resume."""
    root = Path(root)
    lay = Layout(root)
    try:
        cfg = json.loads(config_path(root).read_text())
    except (OSError, ValueError):
        cfg = {}
    rows = subphase_status(root)
    p = _project_arg(root)
    L = [f"# {cfg.get('name', root.name)} — OpenStudio geometry (bim2osm)", "",
         f"Written by bim2osm on {datetime.now():%Y-%m-%d %H:%M}; do not edit (it is rewritten).", "",
         "## State", "", "| Phase | Folder | State |", "|---|---|---|"]
    L += [f"| {r['label']} | `{r['dir']}/` | {r['status']} |" for r in rows]
    todo = [r for r in rows if not r["status"].startswith(("approved", "off"))]
    L += ["", "## What is missing", ""]
    if todo:
        for r in todo:
            what = ("answer `review.md` in the folder" if r["status"].startswith("in review")
                    else NEXT[r["id"]].format(p=p, card=f"`{lay.card.relative_to(root).as_posix()}`"))
            L.append(f"- {r['label']}: {what}")
    else:
        L.append(f"- nothing: every active phase is approved. The model is in `{lay.subphase_rel('3.1')}/`.")
    L += ["", "## How to resume", "",
          ("- With the agent: open your agent (Claude Code, Codex, OpenCode) and type "
          f"`/bim2osm {root.name}` (or say \"resume {root.name}\")."),
          (f"- By hand: `uv run bim2osm status {p}`, then `uv run bim2osm run {p} --from <phase>` "
          "(runs that phase, 1 to 6, and the next ones up to the first approval or editor)."),
          ("- Approved = the files in each phase folder. Revisions and feedback = `revisions/` inside it. "
          f"State and times = `{lay.log.name}/`. `{lay.work.name}/` is for the machine."), ""]
    from bim2osm.status import read_timing

    times = read_timing(root)[-6:]
    if times:
        said = {"close-F2.1": "Close phase 3", "close-F2.2": "Close phase 4", "close-phase-3": "Close phase 3",
                "close-phase-4": "Close phase 4", "package22": "package", "gate22": "approve", "gate": "approve"}
        L += ["## Last runs", ""] + [f"- {t['end'][:16].replace('T', ' ')} {said.get(t['command'], t['command'])}"
                                       + (f" --from {_phase_arg(t['from_'])}" if t.get("from_") else "")
                                       + (f" ({', '.join(said.get(s['step'], s['step']) for s in t['steps'])})" if isinstance(t.get("steps"), list)
                                          else f" ({t['steps']} editor steps)" if t.get("steps") else "")
                                       + f": {t['seconds']} s"
                                       for t in times] + [""]
    out = root / "README.md"
    atomic.write_text(out, "\n".join(L))
    return out


# -- publication of each sub-phase's candidate package (format 1) -------------------------------------------------

def _copy(src: Path, dest: Path) -> bool:
    if src.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        return True
    return False


def _csv(path: Path, rows: list[dict]) -> None:
    import csv

    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        if rows:
            w = csv.DictWriter(fh, list(rows[0]))
            w.writeheader()
            w.writerows(rows)


def _frozen_outline_image(project, name: str, path: Path) -> bool:
    """F2.1 package image of a storey: the source plan, the frozen outline (red) and the frozen vertical elements
    (blue, filled, with name and area), i.e. exactly what F2.2 starts from. False when there is nothing frozen."""
    import pymupdf
    from shapely.geometry import Polygon

    from bim2osm.layout import work_dir
    from bim2osm.pdfplan import PT

    b = schema_of(project.work)
    env_f, ver_f = b / f"{name}-envelope.json", b / f"{name}-verticals.json"
    a = json.loads((plans_of(work_dir(project.root)) / "levels.json").read_text()).get(name, {})
    if not (env_f.exists() and project.cfg.get("pdf") and "frame_shift" in a):
        return False
    view = project.cfg["views"][name]
    page = pymupdf.open(project.root / project.cfg["pdf"])[int(view.get("page", 0))]
    k, (dx, dy) = PT * float(view["scale"]), a["frame_shift"]
    x0, y0, x1, y1 = view["bbox_pt"]
    zoom = 2.0
    pix = page.get_pixmap(clip=pymupdf.Rect(x0, y0, x1, y1), matrix=pymupdf.Matrix(zoom, zoom))
    doc = pymupdf.open()
    pg = doc.new_page(width=pix.width, height=pix.height)
    pg.insert_image(pg.rect, pixmap=pix)
    to_px = lambda pts: [pymupdf.Point(((x - dx) / k - x0) * zoom, (-(y - dy) / k - y0) * zoom) for x, y in pts]
    env = json.loads(env_f.read_text())
    ring = to_px(env["polygon"])
    pg.draw_polyline(ring + [ring[0]], color=(0.85, 0, 0), width=3.5)
    for v in (json.loads(ver_f.read_text())["verticals"] if ver_f.exists() else []):
        q = to_px(v["polygon"])
        pg.draw_polyline(q + [q[0]], color=(0.1, 0.3, 0.8), fill=(0.35, 0.55, 0.95), fill_opacity=0.45, width=2.2)
        c = to_px([Polygon(v["polygon"]).representative_point().coords[0]])[0]
        pg.insert_text((c.x - 30, c.y + 5), f"{v['name'].split('_', 1)[-1]} {v['area']} m²", fontsize=13, color=(0.05, 0.15, 0.5))
    pg.insert_text((20, pg.rect.height - 20), f"{name} · phase 3 frozen: outline {Polygon(env['polygon']).area:.1f} m² (red), "
                   "vertical elements (blue)", fontsize=14, color=(0, 0, 0))
    pg.get_pixmap().save(path)
    return True


def publish_outlines(project) -> Path:
    """F2.1 package after `board --freeze-outlines` + `schema` (C1): <L>-outline.png (drawn from the OSM) and
    outlines.csv (level, height, area A, area B, change, vertices)."""
    lay, b = project.layout, schema_of(project.work)
    rev = lay.next_revision("2.1")
    rev.mkdir(parents=True)
    summary = json.loads((b / "levels.json").read_text())
    heights = {lv["name"]: lv.get("height") for lv in project.cfg.get("levels", [])}
    rows = []
    for name, v in summary.get("levels", {}).items():
        if not _frozen_outline_image(project, name, rev / f"{name}-outline.png"):
            _copy(b / f"{name}-from-osm.png", rev / f"{name}-outline.png")
        rows.append({"level": name, "height_m": heights.get(name), "area_A_m2": v.get("area_a"),
                     "area_B_m2": v.get("area_b"), "change": v.get("area_change"), "vertices": v.get("vertices"),
                     "edited_in_editor": (b / f"{name}-envelope.json").exists(),
                     "verticals": "; ".join(f"{x['name'].split('_', 1)[-1]} {x['area']} m²" for x in
                                            json.loads((b / f"{name}-verticals.json").read_text())["verticals"])
                     if (b / f"{name}-verticals.json").exists() else ""})
    _csv(rev / "outlines.csv", rows)
    measured = [f"{r['level']}: {r['area_A_m2']} -> {r['area_B_m2']} m² ({(r['change'] or 0):+.2%}), h {r['height_m']} m"
                + (" (edited)" if r["edited_in_editor"] else "") for r in rows]
    measured.append(f"first model (one volume per storey): {summary.get('spaces')} spaces, {summary.get('surfaces')} surfaces "
                    f"({summary.get('tiny_surfaces_lt_1m2')} < 1 m²)")
    page = _outline_page(project, rev, closed=True)
    deliver(project.root, "2.1", rev, measured, page + ["outlines.csv"] + sorted(p.name for p in rev.glob("*-outline.png")))
    return rev


def _outline_page(project, rev: Path, closed: bool) -> list[str]:
    """review.html of phase 3 from the editor session; [] when the project has no plan page to draw on."""
    from bim2osm import outline_page
    from bim2osm.board_server import Session

    if not project.cfg.get("pdf"):
        return []
    live = schema_of(project.work) / "board-outline" / "session.json"
    old = json.loads(live.read_text()) if live.exists() else {}
    fresh = not closed and not old.get("steps") and not old.get("approved")  # nothing edited: start from this proposal
    outline_page.write(project, Session(project, stage="outline", reset=fresh), rev, closed)
    return ["review.html"]


def publish_outline_proposal(project) -> Path:
    """Phase 3 before the editor (`run --from 3`): a revision with only review.html, the proposal the editor opens with.
    Phase 3 is closed in the editor, which delivers the next revision (`publish_outlines`)."""
    rev = project.layout.next_revision("2.1")
    rev.mkdir(parents=True)
    look = _outline_page(project, rev, closed=False)
    deliver(project.root, "2.1", rev, ["Automatic proposal; nothing frozen yet. Close phase 3 in the editor."], look)
    return rev


def _rooms_page(project, rev: Path, closed: bool) -> list[str]:
    """review.html of phase 4 from a copy of the rooms session (the live one is never written); [] without a plan page."""
    import tempfile

    from bim2osm import rooms_page
    from bim2osm.board_server import Session

    if not project.cfg.get("pdf"):
        return []
    live = schema_of(project.work) / "board" / "session.json"
    with tempfile.TemporaryDirectory(prefix="bim2osm-rooms-page-") as tmp:
        if live.exists():
            shutil.copy2(live, Path(tmp) / "session.json")
        rooms_page.write(project, Session(project, board_dir=Path(tmp)), rev, closed)
    return ["review.html"]


def publish_rooms_proposal(project) -> Path:
    """Phase 4 before the editor: a revision with only review.html, the rooms the editor opens with. Phase 4 is closed in
    the editor, which delivers the next revision (`publish_rooms`)."""
    rev = project.layout.next_revision("2.2")
    rev.mkdir(parents=True)
    look = _rooms_page(project, rev, closed=False)
    deliver(project.root, "2.2", rev, ["Automatic proposal; nothing approved yet. Close phase 4 in the editor."], look)
    return rev


def publish_rooms(project, result: dict, target: Path) -> Path:
    """F2.2 package after `board --integrate`: <L>-rooms.png (automatic proposal | approved) and
    rooms-vs-programme.csv (room, programme net, B net, change). Rooms are named by their final code."""
    from bim2osm.layout import Layout

    lay = project.layout
    rev = lay.next_revision("2.2")
    rev.mkdir(parents=True)
    tw = Layout(target, lay.format).schema / "board-integrate"
    for lv in result.get("levels", {}):
        _copy(tw / f"{lv}-before-after.png", rev / f"{lv}-rooms.png")
    prog = result.get("programme") or {}
    names = result.get("names") or {}  # integrated id -> final code (older results: the id)
    rows = [{"room": names.get(rid, rid), "ifc_spaces": x.get("ifc"),
             "programme_net_m2": x.get("net"), "b_m2": x.get("b"), "b_net_m2": x.get("b_net"), "change_pct": x.get("pct")}
            for rid, x in sorted((prog.get("rooms") or {}).items())]
    _csv(rev / "rooms-vs-programme.csv", rows)
    measured = ["rooms per level: " + ", ".join(f"{k} {v}" for k, v in result.get("levels", {}).items())]
    if prog.get("available"):
        from bim2osm.naming import programme_summary

        measured.append(programme_summary(prog, names))
    st = result.get("strips") or {}
    measured.append(f"strips between storeys closed: {st.get('fixed', 0)}; kept: {len(st.get('kept', []))}")
    look = _rooms_page(project, rev, closed=True) if lay.v2 else []
    deliver(project.root, "2.2", rev, measured,
            look + ["rooms-vs-programme.csv"] + sorted(p.name for p in rev.glob("*-rooms.png")))
    return rev


def _texts(project):
    """The fixed texts of the review pages in the language of the project (bim2osm.i18n)."""
    from bim2osm.i18n import Texts, language

    return Texts(language(project.cfg))


def gate_page(project, sid: str, rev: Path, kpis: list, tables: list, images: list[tuple[Path, str]],
              notes: list[str] | None = None, viewer: tuple[str, str] | None = None,
              questions: list[dict] | None = None) -> Path:
    """review.html of a gate without editor whose package is not a programme (F2.3, F3.1, F3.2): the same template
    (bim2osm.review_page): results, the package images, the agent's questions and registers of the gate
    (`<agent folder>/review-<sid>.yaml`: registers format), Export feedback. `viewer`: the link to the 3D viewer from the
    revision and from the approved copy on top. `questions`: questions of the code (the F2.3 proposal), before the
    agent's."""
    import yaml

    from bim2osm import review_page as rp

    t = _texts(project)
    agent = project.layout.programme_notes.parent
    reg_f = agent / f"review-{sid}.yaml"
    reg = (yaml.safe_load(reg_f.read_text()) or {}) if reg_f.exists() else {}
    qs, regs = rp.from_registers(reg.get("registers", reg), project.root, t.lang)
    sp = SUBPHASES[subphase_id(sid)]
    data = {"project": project.cfg.get("name") or project.root.name, "gate": sp["gate"], "revision": rev.name,
            "lang": t.lang, "phase": t.phase(subphase_id(sid), short=True),
            "phase_number": phase_number(subphase_id(sid)),
            "title": f"{project.cfg.get('name') or project.root.name} · {t.phase(subphase_id(sid))} · {rev.name}",
            "folder": f"{rev.relative_to(project.root).as_posix()}/", "kpis": kpis, "tables": tables,
            "images": [{"src": rp.data_uri(p), "caption": c} for p, c in images if p.exists()],
            "questions": (questions or []) + qs, "registers": regs, "notes": notes or [], "viewer": viewer}
    return rp.write(rev / "review.html", data)


def publish_questions(project, rev: Path, proposal: dict) -> Path:
    """F2.3 before the compile (``bim2osm.prepare``): the review page of revision ``rev`` with only the questions of
    the proposal (options, the recommended one, the evidence), the proposal as tables, Export feedback; no compile, no
    3D. ``review.md`` asks for ``feedback.yaml`` in the revision."""
    t = _texts(project)
    sh = proposal["shading"]
    yes = lambda b: t("f23p.yes") if b else t("f23p.no")
    kpis = [[n, t(f"f23p.{k}")] for k, n in (("kpi.questions", len(proposal["questions"])), ("kpi.rules", len(sh["rules"])),
                                             ("kpi.kept", len(sh["units"])),
                                             ("kpi.discarded", sum(sh["discarded_counts"].values())),
                                             ("kpi.doors", len(proposal["doors"])))]
    tables = [
        {"title": t("f23p.tab.rules_cmp") if sh["decided"] else t("f23p.tab.rules"),
         "head": [t("f23p.col.kind"), t("f23p.col.options"), "IFC", t("f23p.col.why")],
         "rows": [[r["kind"], " ".join(f"{k}={r[k]}" for k in ("screen_mode", "panel", "group", "transmittance") if k in r),
                   f"{r['ifc_class']} ×{len(r['ifc_guid'])}", r["why"]] for r in sh["rules"]]},
        {"title": t("f23p.tab.doors"),
         "head": [t("f23p.col.type"), t("f23p.col.count"), t("f23p.col.materials"), t("f23p.col.proposed"),
                  t("f23p.col.why"), t("f23p.col.decided")],
         "rows": [[d["type"], d["count"], ", ".join(d["materials"]), d["proposed"] or t("f23p.ask"), d["why"],
                   yes(d["decided"])] for d in proposal["doors"]]},
        {"title": t("f23p.tab.unused"), "head": [t("f23p.col.name"), t("f23p.col.storey"), t("f23p.col.area"), "GUID"],
         "rows": [[r["name"], r["storey"], r["area_m2"], r["guid"]] for r in proposal["unused"]]},
        {"title": t("f23p.tab.discarded"), "head": [t("f23p.col.name"), "IFC", t("f23p.col.reason")],
         "rows": [[u["label"], u["cls"], u["reason"]] for u in sh["discarded"]]}]
    questions = [{"id": q["id"], "title": q["title"], "why": q["why_we_ask"], "text": q["context"],
                  "options": [{k: o[k] for k in ("key", "label", "consequence")} for o in q["options"]],
                  "recommended": q["recommended"]} for q in proposal["questions"]]
    gate_page(project, "2.3", rev, kpis, [x for x in tables if x["rows"]], [], notes=[t("f23p.note")],
              questions=questions)
    measured = (f"Phase 5 proposal from the IFC inventory: {len(sh['rules'])} shading rule(s), {len(proposal['doors'])} "
                "exterior door type(s); not compiled yet")
    deliver(project.root, "2.3", rev, [measured],
            ["review.html (open it in a browser)", "proposal.md", "proposal.json"],
            [f"**{q['id']}** {q['title']} Rec: {q['recommended']} "
             f"{next(o['label'] for o in q['options'] if o['key'] == q['recommended'])}" for q in proposal["questions"]])
    return rev


def _storey_order(project) -> list[str]:
    """Storey names bottom to top (NS2, NS1, N00, N01, ...)."""
    import re

    def rank(n):
        m = re.match(r"N(S?)(\d+)", n)
        return (0, -int(m.group(2))) if m and m.group(1) else (1, int(m.group(2))) if m else (2, 0)
    return sorted((lv["name"] for lv in project.cfg.get("levels", [])), key=rank)


def _csv_table(path: Path, title: str, limit: int = 200) -> dict | None:
    import csv

    if not path.exists():
        return None
    with open(path, encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    return {"title": title, "head": rows[0], "rows": rows[1:limit + 1]} if rows else None


def _shades_by_type(source: Path, rules: list, t) -> dict | None:
    """Phase 5 page: the shades of the model by IFC type: how many elements and surfaces, the transmittance and why
    (the rule that took them, in its own words, without the element list)."""
    import re

    if not source.exists():
        return None
    why = {}
    for r in rules:
        text = re.sub(r"^.*?(proposed from the IFC inventory|as approved for this building on [\d-]+): ", "", r.get("why", ""))
        text = re.split(r"; \d+ element\(s\)", text)[0]
        who = "" if r.get("why", "").startswith("proposed") else r.get("why", "").split(" (")[0].split(",")[0]
        for g in r.get("ifc_guid", []):
            why[g] = text + (f" ({who})" if who else "")
    groups: dict = {}
    for r in json.loads(source.read_text()):
        e = (r.get("elements") or [{}])[0]
        kind = e.get("ifc_type") or (r.get("name", "").split(":")[1] if ":" in r.get("name", "") else r.get("name", ""))
        g = groups.setdefault((e.get("ifc_class", ""), kind), {"ids": set(), "n": 0, "tau": [], "why": ""})
        g["ids"].add(e.get("ifc_id"))
        g["n"] += len(r.get("osm_shades", []))
        g["tau"].append(float(r.get("transmittance", 0)))
        g["why"] = g["why"] or why.get(e.get("ifc_guid"), "")
    rows = []
    for (cls, kind), g in sorted(groups.items(), key=lambda kv: -kv[1]["n"]):
        lo, hi = min(g["tau"]), max(g["tau"])
        tau = f"{lo:.2f}" if hi - lo < 0.005 else f"{lo:.2f}–{hi:.2f}"
        rows.append([f"{kind} ({cls.removeprefix('Ifc')})", len(g["ids"]), g["n"], tau, g["why"]])
    return {"title": t("f23.shades"), "head": [t(f"f23.shades.{k}") for k in ("type", "elements", "surfaces", "tau", "why")],
            "rows": rows} if rows else None


def _renamer(names: list | None):
    """Texts written before naming (``N04_R04_Space``) with the final space names (``4.01-Lift``)."""
    import re

    final = {f"{n['room']}_Space": n["space"] for n in names or [] if n.get("room") and n.get("space")}
    return lambda text: re.sub(r"\b\w+_R\d+\w*_Space\b", lambda m: final.get(m.group(0), m.group(0)), text)


def _to_check(openings: Path, audit: dict, t, names: list | None = None, dropped: list | None = None) -> dict | None:
    """Phase 5 page: only what the model does not take from the IFC, each with what happened and where it lies in the
    model (the full list stays in openings-source.csv). Openings not placed and IFC shades not covered (G10)."""
    import csv

    rename = _renamer(names)
    rows = []
    if openings.exists():
        with open(openings, encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                if r.get("status") != "compiled":
                    rows.append([r.get("name", "").split(":")[0], r.get("storey", ""), t("f23.check.opening"),
                                 r.get("why", ""), rename(r.get("detail", ""))])
    g10 = next((c for c in audit.get("checks", []) if c.get("id") == "G10"), {})
    inside = {str(d.get("ifc_id")) for d in dropped or []}
    for i in g10.get("items", []):
        if i.get("status") == "missing":
            rows.append([i.get("name", "").split(":")[0] + (f" ({i['name'].split(':')[1]})" if i.get("name", "").count(":") else ""),
                         "", t("f23.check.shade"), t("f23.check.shade_why"),
                         t("f23.check.shade_inside") if str(i.get("ifc_id")) in inside else ""])
    if not rows:
        return None
    return {"title": t("f23.check"), "head": [t(f"f23.check.{k}") for k in ("element", "storey", "kind", "why", "where")],
            "rows": rows}


def _viewer_links(lay: Layout, rev: Path) -> tuple[str, str]:
    """From a F2.3 page to the viewer of the F3.1 revision of the same compile (the next one, delivered after it): from
    the revision and from the approved copy on top. A revision stays where it is, so both keep working."""
    to = final_file(lay.next_revision("3.1"), "viewer.html").relative_to(lay.root).as_posix()
    up = lambda p: "../" * len(p.relative_to(lay.root).parts)
    return up(rev) + to, up(lay.subphase("2.3")) + to


def relink_viewer(project, rev31: Path) -> str:
    """After ``run --from 3.1`` delivered F3.1 ``rev31``: the viewer button of the latest F2.3 revision opens
    ``rev31/viewer.html`` (from the revision and from the approved copy on top), unless that revision is approved (its
    files are hashed in log/state.yaml) or its page has no button. Only the two link values are rewritten: regenerating
    the page would read the compile copy and the agent's registers as they are now, not as they were when the revision
    was delivered. The revision's manifest gets the new hash. Returns the line to print."""
    from bim2osm import review_page as rp
    from bim2osm.status import SHORT

    lay = project.layout
    rev = lay.latest_revision("2.3")
    if rev is None:
        return "Phase 5 viewer button: no phase 5 revision"
    gate = (read_state(lay).get("gates") or {}).get("F2.3") or {}
    where = f"{rev.relative_to(lay.root).as_posix()}/review.html"
    if gate.get("revision") == rev.name and SHORT.get(gate.get("disposition")) == "ok":
        return f"Phase 5 viewer button: {where} not changed (approved {rev.name})"
    if not phase_file(rev, "manifest.json").exists():  # a revision never delivered (interrupted): not certified by a new manifest
        return f"Phase 5 viewer button: {where} not changed (not delivered: no manifest.json)"
    page = rev / "review.html"
    html = page.read_text(encoding="utf-8") if page.exists() else ""
    head, mid = '<a class="v3d" href="', '" data-top="'  # the anchor review_page._viewer writes, once per page
    if html.count(head) != 1:
        return f"Phase 5 viewer button: {where} has no viewer button"
    a = html.index(head) + len(head)
    b = html.index('"', a)
    if not html.startswith(mid, b):
        return f"Phase 5 viewer button: {where} has no viewer button"
    c = b + len(mid)
    d = html.index('"', c)
    to = final_file(rev31, "viewer.html").relative_to(lay.root).as_posix()
    up = lambda p: "../" * len(p.relative_to(lay.root).parts)
    new = html[:a] + rp.esc(up(rev) + to) + html[b:c] + rp.esc(up(lay.subphase("2.3")) + to) + html[d:]
    if new != html:
        page.write_text(new, encoding="utf-8")
        mf = phase_file(rev, "manifest.json")  # the delivery date stays; only the hash of the page changes
        data = json.loads(mf.read_text())
        data.setdefault("files", {})["review.html"] = _sha(page)
        mf.write_text(json.dumps(data, indent=1))
    return f"Phase 5 viewer button: {where} opens {to}"


def publish_compiled(project, compiled_root: Path) -> Path:
    """F2.3 package from the compiled copy: facades, site, openings and shading sources, spaces (space -> type
    -> zone), space-type plans."""
    from bim2osm.layout import Layout

    lay = project.layout
    b = Layout(compiled_root, lay.format).schema
    rev = lay.next_revision("2.3")
    rev.mkdir(parents=True)
    for f in ("proposal.json", "proposal.md"):  # the F2.3 proposal this compile comes from (bim2osm.prepare)
        _copy(lay.work / "agent" / "f23-proposal" / f, rev / f)
    _copy(b / "sheets" / "08-facades.png", rev / "facades.png") or _copy(b / "osm-facades.png", rev / "facades.png")
    _copy(b / "sheets" / "01-site.png", rev / "site.png")
    for f in ("openings-source.csv", "shading-source.json"):
        _copy(b / f, rev / f)
    if not (b / "conditions.png").exists():  # the plans by space type only without zones by attributes (approved in phase 2)
        for p in sorted(b.glob("*-spacetypes.png")):
            _copy(p, rev / p.name)
    _copy(b / "conditions.png", rev / "conditions.png")
    zone_plans = []  # zones by attributes (bim2osm.zoning): a plan per storey, the zones and the space table
    for name in ("zones.csv", "zoning.csv", "zoning.xlsx"):
        _copy(b / name, rev / name)
    for p in sorted(b.glob("*-zones.png")):
        _copy(p, rev / p.name)
        zone_plans.append(rev / p.name)
    spaces = b / "lists" / "spaces.csv"
    if spaces.exists():
        import csv

        with open(spaces, encoding="utf-8-sig") as fh:
            src = list(csv.DictReader(fh))
        keep = [k for k in (src[0] if src else {}) if any(w in k.lower() for w in
                                                            ("space", "code", "name", "story", "type", "zone", "surface", "volume", "area"))]
        _csv(rev / "spaces.csv", [{k: r[k] for k in keep} for r in src])
    summary = json.loads((b / "levels.json").read_text())
    op = summary.get("openings") or {}
    sh = summary.get("building_shading") or {}
    zones = {r.get("zone") for r in summary.get("names") or [] if r.get("zone")}
    measured = [f"openings: {op.get('windows', '?')} windows, {op.get('doors', '?')} doors",
                f"building shading surfaces: {sh.get('surfaces', sh) if sh else 0}",
                f"site neighbours: {(summary.get('context') or {}).get('neighbours', 0)}",
                f"{summary.get('spaces')} spaces, {len(zones) or '?'} thermal zones"]
    audit = json.loads((b / "audit.json").read_text()) if (b / "audit.json").exists() else {}
    wwr = next((c.get("wwr_by_orientation") for c in audit.get("checks", []) if c.get("id") == "G8"), None) or {}
    t = _texts(project)
    zoning = (summary.get("naming") or {}).get("zoning") or {}
    zone_plans.sort(key=lambda p: next((i for i, n in enumerate(_storey_order(project))
                                        if p.name.lower() == f"{n}-zones.png".lower()), 99))
    merges = {"title": t("f23.merges"), "head": [t("f23.merges.zone"), t("f23.merges.with"), t("f23.merges.why")],
              "rows": [[*m["zones"], m["why"]] for m in zoning.get("proposals", [])]} if zoning.get("proposals") else None
    asks = {"title": t("f23.zoning_questions"), "head": [t("f23.merges.space"), t("f23.zoning_missing")],
            "rows": [[q["space"], ", ".join(q["missing"])] for q in zoning.get("questions", [])]} if zoning.get("questions") else None
    gate_page(project, "2.3", rev,
              [[op.get("windows", "?"), t("f23.kpi.windows")], [op.get("doors", "?"), t("f23.kpi.doors")],
               [op.get("unresolved_source_objects", 0), t("f23.kpi.unplaced")],
               [sh.get("surfaces", 0) if isinstance(sh, dict) else sh, t("f23.kpi.shading")],
               [summary.get("spaces"), t("f23.kpi.spaces")], [len(zones) or "?", t("f23.kpi.zones")],
               [summary.get("air_walls") or 0, t("f23.kpi.air_walls")]]
              + ([[len(zoning["proposals"]), t("f23.kpi.merges")]] if zoning.get("proposals") else []),
              [x for x in (
                  {**(_csv_table(rev / "zones.csv", t("f23.zones")) or {}), "audit": True} if (rev / "zones.csv").exists() else None,
                  merges, asks,
                  {"title": t("f23.wwr"), "head": [t(f"f23.wwr.{k}") for k in ("orientation", "walls", "windows", "wwr")],
                   "rows": [[o, w.get("wall_m2"), w.get("window_m2"), w.get("wwr")] for o, w in wwr.items()]} if wwr else None,
                  None if zoning else _csv_table(rev / "spaces.csv", t("f23.spaces")),
                  _shades_by_type(b / "shading-source.json", (project.cfg.get("ifc_shading") or {}).get("rules", []), t),
                  _to_check(rev / "openings-source.csv", audit, t, summary.get("names"),
                            ((sh.get("clipped") or {}).get("dropped") if isinstance(sh, dict) else None))) if x],  # long tables folded: the plans first
              ([(rev / "conditions.png", t("f23.img.conditions"))] if (rev / "conditions.png").exists() else [])
              + [(p, t("f23.img.zones").format(storey=p.name.removesuffix("-zones.png").upper())) for p in zone_plans]
              + [(rev / "facades.png", t("f23.img.facades")), (rev / "site.png", t("f23.img.site"))]
              + [(p, p.stem) for p in sorted(rev.glob("*-spacetypes.png"))], viewer=_viewer_links(lay, rev),
              notes=[t("f23.note.zoning")] if zoning else None)
    deliver(project.root, "2.3", rev, measured,
            ["review.html (open it in a browser)"]
            + [x for x in ("facades.png", "site.png", "conditions.png", "zones.csv", "zoning.xlsx", "spaces.csv", "openings-source.csv")
               if (rev / x).exists()])
    return rev


def _warnings(b: Path, audit: dict, t, summary: dict, by_hand: tuple = ()) -> dict | None:
    """Phase 6 page: every WARN item of the audit (G7 small surfaces, G9 openings, G10 shades) with where it lies and
    why it is accepted, from the records the compile kept (openings-source.csv, the shading clip) and the shades the
    modeller removed by hand (``by_hand``: their names, ``IFC-<id>-...``)."""
    import csv

    rename = _renamer(summary.get("names"))
    checks = {c.get("id"): c for c in audit.get("checks", []) if c.get("verdict") == "WARN"}
    rows = []
    for i in (checks.get("G7") or {}).get("items", []):
        rows.append(["G7", i.get("surface", ""), t("f31.warn.g7_where", area=i.get("area_m2"), width=i.get("width_m")),
                     t("f31.warn.g7_inner") if i.get("bc") == "Surface" else t("f31.warn.g7_outer")])
    src = {}
    if (b / "openings-source.csv").exists():
        with open(b / "openings-source.csv", encoding="utf-8-sig") as fh:
            src = {r["ifc_id"]: r for r in csv.DictReader(fh)}
    for i in (checks.get("G9") or {}).get("items", []):
        r = src.get(str(i.get("ifc_ids", "")).split(";")[0], {})
        rows.append(["G9", i.get("name", ""), rename(r.get("detail", "")) or i.get("orientation", ""),
                     r.get("why", "") or i.get("status", "")])
    sh = summary.get("building_shading") or {}
    inside = {str(d.get("ifc_id")) for d in ((sh.get("clipped") or {}).get("dropped") or [] if isinstance(sh, dict) else [])}
    for i in (checks.get("G10") or {}).get("items", []):
        if i.get("status") == "missing":
            name = i.get("name", "")
            rows.append(["G10", name.split(":")[1] if name.count(":") else name, i.get("class", "").removeprefix("Ifc").lower(),
                         t("f31.warn.by_hand") if any(n.startswith(f"IFC-{i.get('ifc_id')}-") for n in by_hand)
                         else t("f23.check.shade_inside") if str(i.get("ifc_id")) in inside else t("f23.check.shade_why")])
    # declared by the modeller: the check passes, the page still says what and why
    every = {c.get("id"): c for c in audit.get("checks", [])}
    for i in (every.get("G7") or {}).get("declared", []):
        rows.append(["G7", i.get("surface", ""), t("f31.warn.g7_where", area=i.get("area_m2"), width=i.get("width_m")),
                     i.get("why", "")])
    for i in (every.get("G9") or {}).get("excluded", []):
        r = src.get(str(i.get("ifc_ids", "")), {})
        nm = str(i.get("name", "")).split(":")
        rows.append(["G9", nm[0], rename(r.get("detail", "")) or (nm[1] if len(nm) > 1 else ""),
                     re.sub(r"^exclude_(guid|regex): ", "", i.get("why", ""))])
    for i in (every.get("G10") or {}).get("declined", []) + [x for x in (every.get("G10") or {}).get("not_a_shade", [])
                                                           if "dropped by the compile" in x.get("why", "")]:
        name = i.get("name", "")
        rows.append(["G10", name.split(":")[1] if name.count(":") else name, i.get("class", "").removeprefix("Ifc").lower(),
                     t("f31.warn.by_hand") if "by hand" in i.get("why", "") else
                     t("f23.check.shade_inside") if "dropped by the compile" in i.get("why", "") else i.get("why", "")])
    if not rows:
        return None
    return {"title": t("f31.warn"), "head": [t(f"f31.warn.{k}") for k in ("check", "element", "where", "why")], "rows": rows}


def _removed_by_hand(project) -> tuple:
    """Names of the shades the modeller removed in the delivered OSM (`bim2osm handedits`), from the patch."""
    rel = (project.cfg.get("hand_edits") or {}).get("patch")
    if not rel:
        return ()
    root = Path(project.root).resolve()  # the compile copy names it from the project it came from, as schema finds it
    pf = next((r / rel for r in (root, *root.parents[:3]) if (r / rel).exists()), None)
    return tuple(json.loads(pf.read_text()).get("shades_removed_names", [])) if pf else ()


def _hand_review(rev: Path, name: str, t) -> dict:
    """The last step of phase 6: the modeller's own look at the model in SketchUp, hand fixes kept
    by ``bim2osm handedits``."""
    from bim2osm.layout import final_file

    osm = final_file(rev, f"{name.lower()}.osm").name
    edited = f"{name.lower()}-edited.osm"
    return {"title": t("f31.hand"), "head": [t("f31.hand.step"), t("f31.hand.do")],
            "rows": [[k, t(f"f31.hand.{k}", osm=osm, edited=edited)] for k in (1, 2, 3, 4)]}


def _delivered(rev: Path, name: str, t) -> dict:
    """The delivered files by the names the client folder gives them (01-... and verification/), what each is for."""
    from bim2osm.layout import final_file

    p = name.lower()
    what = {f"{p}.osm": "osm", "report.pdf": "report", "viewer.html": "viewer", "sheets.pdf": "sheets",
            f"{p}-model.xlsx": "xlsx", "weather.epw": "epw", "model-report.pdf": "model_report", "audit.md": "audit",
            "manifest.json": "manifest", "mapping.csv": "mapping", "thermal-register.csv": "thermal"}
    rows = []
    for raw, key in what.items():  # by the name the compile wrote, or by its name once the package is closed
        f = next((x for x in (rev / raw, final_file(rev, raw)) if x.is_file()), None)
        if f is not None:
            rows.append([final_file(rev, raw).relative_to(rev).as_posix(), t(f"f31.file.{key}"), round(f.stat().st_size / 1024)])
    report = final_file(rev, "model-report.pdf")
    if not report.exists() and not (rev / "model-report.pdf").exists():  # written after the page (bim2osm model-report)
        rows.append([report.relative_to(rev).as_posix(), t("f31.file.model_report_missing"), "—"])
    return {"title": t("f31.files"), "head": [t("f31.files.file"), t("f31.files.what"), t("f31.files.size")],
            "rows": sorted(rows)}


def publish_delivery(project, rev: Path, compiled_root: Path) -> Path:
    """F3.1 package: `deliver` already wrote the delivery into `rev`; G1 images if the audit explained any."""
    from bim2osm.audit import detail as audit_detail
    from bim2osm.layout import Layout

    b = Layout(compiled_root, project.layout.format).schema
    for p in sorted(b.glob("g1-*.png")):
        _copy(p, rev / p.name)
    a = json.loads((b / "audit.json").read_text()) if (b / "audit.json").exists() else {}
    measured = [f"audit: {'APPROVED' if a.get('approved') else 'NOT APPROVED'}"]
    measured += [f"{c['id']} {c['name']}: {c['verdict']}" for c in a.get("checks", [])]
    name = project.cfg.get("name", project.root.name)
    imgs = []
    t = _texts(project)
    sheets = rev / "sheets.pdf"
    if sheets.exists():  # the storey sheets and sections as images on the page
        import pymupdf

        (b / "review-sheets").mkdir(exist_ok=True)
        with pymupdf.open(sheets) as doc:
            for i, pg in enumerate(doc):
                f = b / "review-sheets" / f"sheet-{i + 1:02d}.png"
                pg.get_pixmap(dpi=60).save(f)
                imgs.append((f, t("f31.img.sheet", n=i + 1)))
    summary = json.loads((b / "levels.json").read_text()) if (b / "levels.json").exists() else {}
    gate_page(project, "3.1", rev,
              [[t("f31.approved") if a.get("approved") else t("f31.not_approved"), t("f31.kpi.audit")],
               [summary.get("spaces", "?"), t("f31.kpi.spaces")], [summary.get("surfaces", "?"), t("f31.kpi.surfaces")]],
              [{"title": t("f31.audit"), "head": [t(f"f31.audit.{k}") for k in ("check", "name", "verdict", "items")],
                "rows": [[c["id"], c["name"], c["verdict"], audit_detail(c)] for c in a.get("checks", [])]},
               *[x for x in (_warnings(b, a, t, summary, _removed_by_hand(project)),) if x], _hand_review(rev, name, t), _delivered(rev, name, t)],
              imgs[:12], viewer=(final_file(rev, "viewer.html").name,) * 2
              if (rev / "viewer.html").exists() or final_file(rev, "viewer.html").exists() else None)
    deliver(project.root, "3.1", rev, measured,
            ["review.html (open it in a browser)"]
            + [x for x in ("viewer.html", f"{name}.osm", f"{name}-model.xlsx", "sheets.pdf", "report.pdf", "audit.md") if (rev / x).exists()])
    return rev


def _solar(result: dict, text: str = "N {N} / E {E} / S {S} / W {W}") -> str:
    """Solar through the windows by orientation (MWh in the year), as text."""
    v = result.get("solar_mwh") or {}
    return text.format(**{o: f"{v[o]:.1f}" if o in v else "?" for o in "NESW"}) if v else "?"


def publish_free_floating(project, compiled_root: Path, result: dict) -> Path:
    from bim2osm.layout import Layout

    lay = project.layout
    ff = Layout(compiled_root, lay.format).schema / "free-floating"
    rev = lay.next_revision("3.2")
    rev.mkdir(parents=True)
    _copy(ff / "free-floating.xlsx", rev / "free-floating.xlsx")
    _copy(ff / "free-floating.png", rev / "free-floating.png")
    _copy(ff / "summary.md", rev / "free-floating.md")
    t = _texts(project)
    gate_page(project, "3.2", rev,
              [[result.get("status"), t("f32.kpi.energyplus")], [result.get("severe"), t("f32.kpi.severe")],
               [result.get("zones"), t("f32.kpi.zones")], [result.get("hours_below_18"), t("f32.kpi.below")],
               [result.get("hours_above_26"), t("f32.kpi.above")], [_solar(result, t("f32.solar")), t("f32.kpi.solar")]], [],
              [(rev / "free-floating.png", t("f32.img"))])
    deliver(project.root, "3.2", rev,
            [(f"{result.get('status')}, severe {result.get('severe')}, {result.get('zones')} zones, hours < 18 °C "
             f"{result.get('hours_below_18')}, > 26 °C {result.get('hours_above_26')}, solar {_solar(result)} MWh")],
            ["free-floating.xlsx", "free-floating.png", "free-floating.md"])
    return rev
