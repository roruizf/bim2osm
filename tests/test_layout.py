"""Project format 1: sub-phase folders with the approved package
on top, revisions/ below, log/, _work/; `approve`, `run --from`, README.md. Format 0 projects keep their paths."""

import json

import pytest
import yaml

from bim2osm.cli import main
from bim2osm.layout import Layout, subphase_id


def test_subphase_ids():
    assert [subphase_id(x) for x in ("0", "F0", "1.1", "F2.2", "2.2-rooms", "F2-schema/2.3-openings-zones", "3.3")] == [
        "0", "0", "1.1", "2.2", "2.2", "2.3", "3.2"]
    with pytest.raises(ValueError):
        subphase_id("1.2")  # F1.2 is a block inside F1.1 now


def test_room_to_space_block_stops_until_built(tmp_path):
    from bim2osm.layout import check_room_to_space

    check_room_to_space({"activation": {"room_to_space": False}})
    with pytest.raises(ValueError, match="not built yet"):
        check_room_to_space({"activation": {"room_to_space": True}})


def test_format_0_paths_unchanged(tmp_path):
    (tmp_path / "project.json").write_text(json.dumps({"name": "old"}))
    lay = Layout(tmp_path)
    assert (lay.work, lay.state, lay.timing_jsonl) == (tmp_path / "work", tmp_path / "method" / "state.yaml",
                                                       tmp_path / "work" / "timing.jsonl")
    assert lay.programme_notes == tmp_path / "method" / "F1" / "notes.yaml"
    assert main(["approve", str(tmp_path), "1.1"]) == 1  # approve is for format 1
    assert main(["run", str(tmp_path), "--from", "2.2"]) == 2


def test_ingest_keeps_format_1(tmp_path, synthetic_ifc):
    """A format 1 project keeps inputs/ (new projects start in format 2: test_layout_v2)."""
    root = tmp_path / "new"
    root.mkdir()
    (root / "project.json").write_text(json.dumps({"name": "new", "layout": 1}, indent=2) + "\n")
    epw = tmp_path / "site.epw"
    epw.write_text("LOCATION,x\n")
    rvt = tmp_path / "model.rvt"
    rvt.write_text("x")
    assert main(["ingest", str(root), str(rvt)]) == 1  # a Revit model enters as an exported IFC
    assert main(["ingest", str(root), str(synthetic_ifc), str(epw)]) == 0
    assert json.loads((root / "project.json").read_text()) == {"name": "new", "layout": 1}
    assert (root / "inputs/ifc/model.ifc").exists() and (root / "inputs/weather/site.epw").exists()
    assert (root / "inputs/inventory.md").exists() and (root / "README.md").exists()
    assert "Phase 4 · Draw the rooms" in (root / "README.md").read_text()
    assert (root / "_work/inputs-hash-cache.json").exists() or not (root / "_work").exists()


def _set(root, **changes):
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(changes)
    (root / "project.json").write_text(json.dumps(cfg, indent=2))


def _approve_editor(root, stage):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    s = Session(Project.load(root), stage=stage)
    for lv in s.levels:
        s.approve(lv, True)


def test_format_1_end_to_end(tmp_path, synthetic_ifc):
    from fixtures.synthetic_ifc import project_cfg

    root = tmp_path / "synthetic"
    root.mkdir()  # a format 1 project (new ones start in format 2): the whole route stays covered for format 1
    (root / "project.json").write_text(json.dumps({"name": "synthetic", "layout": 1}) + "\n")
    assert main(["ingest", str(root), str(synthetic_ifc)]) == 0
    cfg = project_cfg("inputs/ifc/model.ifc", json.loads((root / "project.json").read_text()) and
                      (root / "inputs/ifc/SHA256SUMS").read_text().split()[0])
    cfg["compile_step"] = "C1"
    cfg["activation"] = {"free_floating": False}  # no weather file in the test
    cfg["space_types"] = {"from_programme": {}}  # on, with the defaults: the approved F1.1 programme names the spaces
    cfg["programme"] = {"types": {"OFFICE": "Office", "MEETING": "Meeting", "OPEN OFFICE": "Office",
                                  "STAIRCASE": "Stair"},
                        "definitions": {"Office": "o", "Meeting": "m", "Stair": "s"},
                        "exclude_reasons": [{"match": ".", "reason": "area object"}]}
    _set(root, **cfg)
    lay = Layout(root)

    # F0: the agent writes the card draft in the revision; dossier delivers it
    (lay.revisions("0") / "r1").mkdir(parents=True)
    (lay.revisions("0") / "r1" / "project-card.yaml").write_text(yaml.safe_dump(
        {"identity": {"name": "synthetic"}, "location": {"city": "Brussels", "country": "BE"}}))
    assert main(["run", str(root), "--from", "1.1"]) == 1  # F0 not approved yet
    assert main(["run", str(root), "--from", "0"]) == 0
    assert (lay.revisions("0") / "r1" / "project_summary.pdf").exists()
    assert "waiting for the modeller" in (lay.subphase("0") / "review.md").read_text()
    assert main(["approve", str(root), "0"]) == 0
    assert (lay.subphase("0") / "project_summary.pdf").exists() and (lay.subphase("0") / "project-card.yaml").exists()

    # F1.1: plan normalisation + programme, one gate
    assert main(["run", str(root), "--from", "1.1"]) == 0
    r1 = lay.revisions("1.1") / "r1"
    assert {"programme.xlsx", "programme.csv", "manifest.json", "N00-rooms.png"} <= {p.name for p in r1.iterdir()}
    review = (lay.subphase("1.1") / "review.md").read_text()
    assert "base floor" in review and "north axis" in review
    assert not list((root / "_work/A").glob("*.dxf")) and not list((root / "_work/A").glob("*-review.png"))
    _set(root, levels=[{"name": "N00", "height": 3.0}, {"name": "N01", "height": 3.0}], heights={"N00": 3.0, "N01": 3.0})
    assert main(["approve", str(root), "1.1"]) == 0
    assert (lay.subphase("1.1") / "programme.csv").exists()

    # F2.1: schema C1 -> outline editor -> freeze delivers the package
    assert main(["run", str(root), "--from", "2.1"]) == 0
    assert not (root / "_work/B/osm-axonometric.svg").exists()
    _approve_editor(root, "outline")
    assert main(["board", str(root), "--stage", "outline", "--freeze-outlines"]) == 0
    r21 = lay.revisions("2.1") / "r1"
    assert (r21 / "N00-outline.png").exists() and (r21 / "outlines.csv").exists()
    assert main(["approve", str(root), "2.1"]) == 0
    assert (r21 / "session.json").exists() and not (lay.subphase("2.1") / "session.json").exists()

    # F2.2: proposals -> rooms editor -> integrate (default _work/compile) delivers the package
    assert main(["run", str(root), "--from", "2.2"]) == 0
    _approve_editor(root, "rooms")
    assert main(["board", str(root), "--integrate"]) == 0
    r22 = lay.revisions("2.2") / "r1"
    assert (r22 / "N00-rooms.png").exists() and (r22 / "rooms-vs-programme.csv").exists()
    assert (root / "_work/compile/project.json").exists()
    assert main(["approve", str(root), "2.2"]) == 0

    # F2.3 + F3.1 from one compile; approved together
    assert main(["run", str(root), "--from", "2.3"]) == 0
    r23, r31 = lay.revisions("2.3") / "r1", lay.revisions("3.1") / "r1"
    assert (r23 / "spaces.csv").exists() and (r23 / "openings-source.csv").exists()
    assert (r31 / "synthetic-ifc.osm").exists() and (r31 / "synthetic-ifc-model.xlsx").exists()
    assert not (r31 / "report.md").exists()  # format 1 delivery: the client folder only
    assert main(["approve", str(root), "2.3", "3.1"]) == 0
    status = (root / "README.md").read_text()
    assert "nothing: every active phase is approved" in status and "| F3.2 Free-floating |" in status
    state = yaml.safe_load((root / "log/state.yaml").read_text())
    assert set(state["gates"]) == {"F0", "F1.1", "F2.1", "F2.2", "F2.3", "F3.1"}

    # resume from 2.2: later approvals become stale, folders are kept until approved again
    assert main(["run", str(root), "--from", "2.2"]) == 0
    status = (root / "README.md").read_text()
    assert "stale" in status and (lay.subphase("3.1") / "synthetic-ifc.osm").exists()
    assert main(["status", str(root)]) == 0
    assert (root / "log/timing.jsonl").exists()


def test_project_skill_is_installed():
    """The Claude Code project skill is a link to skills/bim2osm (one source for Claude Code, Codex, OpenCode)."""
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    link = repo / ".claude" / "skills" / "bim2osm"
    if not (repo / ".claude").exists():
        import pytest

        pytest.skip("no .claude/ in this checkout (the public repository): ./install.sh --link makes the link")
    assert link.is_symlink() and link.resolve() == (repo / "skills" / "bim2osm").resolve()
    assert (link / "SKILL.md").read_text().startswith("---\nname: bim2osm\n")
