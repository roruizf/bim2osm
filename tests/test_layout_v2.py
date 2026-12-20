"""Project format 2 (one folder per workflow phase, numbered in working order, rev-01 revisions, project.json in 99-work), the workspace where projects live,
and `bim2osm migrate` from format 1."""

import json

import pytest
import yaml

from bim2osm import migrate, workspace
from bim2osm.cli import main
from bim2osm.layout import DIRS_V2, LATEST, Layout, config_path, order, subphase_id


def test_v2_folders_sort_in_working_order():
    names = ["00-inputs", *[DIRS_V2[s] for s in order(2)], "98-log", "99-work"]
    assert names == sorted(names)
    assert [n[:2] for n in names[1:-2]] == ["01", "02", "03", "04", "05", "06"]  # folder number = phase number
    for n in names:  # lower case, `-` between the parts of a name, `_` for a space, no one-letter names
        assert n == n.lower() and " " not in n and n[:2].isdigit() and n[2] == "-" and len(n) > 4
    assert "3.2" not in order(2) and "3.2" in order(1)  # the free-floating run is out of the workflow


def test_v2_ids_parse():
    assert [subphase_id(x) for x in ("04-rooms", "PH2.3", "01-open_project", "06-model", "04-PH2.2-rooms")] == [
        "2.2", "2.3", "0", "3.1", "2.2"]


def test_v2_layout_paths(tmp_path):
    (tmp_path / "99-work").mkdir()
    (tmp_path / "99-work/project.json").write_text(json.dumps({"name": "p", "layout": 2}))
    lay = Layout(tmp_path)
    assert lay.format == 2 and lay.config == config_path(tmp_path) == tmp_path / "99-work/project.json"
    assert (lay.inputs.name, lay.log.name, lay.work.name) == ("00-inputs", "98-log", "99-work")
    assert (lay.plans, lay.schema) == (tmp_path / "99-work/02-plans", tmp_path / "99-work/03-schema")
    assert lay.subphase("2.2") == tmp_path / "04-rooms"
    assert lay.next_revision("2.2").name == "rev-01"
    (lay.revisions("2.2") / "rev-09").mkdir(parents=True)
    assert lay.next_revision("2.2").name == "rev-10" and lay.latest_revision("2.2").name == "rev-09"
    assert lay.compile_osm == tmp_path / "99-work/05-compile/99-work/03-schema/building.osm"
    assert lay.card == tmp_path / "01-open_project/revisions/rev-01/project-card.yaml"
    with pytest.raises(ValueError):
        lay.subphase("3.2")


def test_ingest_starts_latest_format(tmp_path, synthetic_ifc):
    root = tmp_path / "new"
    assert main(["ingest", str(root), str(synthetic_ifc)]) == 0
    assert json.loads((root / "99-work/project.json").read_text()) == {"name": "new", "layout": LATEST}
    assert not (root / "project.json").exists()  # for the code and the agent: out of the modeller's way
    assert (root / "00-inputs/ifc/model.ifc").exists() and (root / "00-inputs/inventory.md").exists()
    assert not (root / "inputs").exists()
    readme = (root / "README.md").read_text()
    assert "`04-rooms/`" in readme and "01-open_project/revisions/rev-01/project-card.yaml" in readme


def test_workspace_resolves_bare_names(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.delenv(workspace.ENV, raising=False)
    monkeypatch.chdir(tmp_path)
    r = workspace.init(ws)
    assert (ws / "workspace.yaml").exists() and (ws / "projects").is_dir() and "README.md" in r["created"]
    assert yaml.safe_load(r["config"].read_text())["workspace"] == str(ws.resolve())
    assert workspace.resolve("tower") == ws.resolve() / "projects" / "tower"
    assert workspace.resolve("./tower") == tmp_path.joinpath("tower").relative_to(tmp_path)  # a path stays a path
    (tmp_path / "local").mkdir()
    assert workspace.resolve("local").name == "local" and not workspace.resolve("local").is_absolute()
    monkeypatch.setenv(workspace.ENV, str(tmp_path / "other"))  # the variable wins over the config
    assert workspace.resolve("tower") == tmp_path / "other" / "projects" / "tower"


def test_ingest_by_name_lands_in_workspace(tmp_path, monkeypatch, synthetic_ifc):
    monkeypatch.setenv(workspace.ENV, str(tmp_path / "ws"))
    monkeypatch.chdir(tmp_path)
    assert main(["ingest", "tower", str(synthetic_ifc)]) == 0
    assert (tmp_path / "ws/projects/tower/00-inputs/ifc/model.ifc").exists()
    assert main(["status", "tower"]) == 0


def _format1(root):
    """A small format 1 project as the tool wrote them: approved F0 (r1) and F2.2 (r10), feedback in method/."""
    (root / "F0-project-card/revisions/r1").mkdir(parents=True)
    (root / "F0-project-card/revisions/r1/project-card.yaml").write_text("name: p\n")
    (root / "F0-project-card/project-card.yaml").write_text("name: p\n")
    for k in (2, 10):
        (root / f"F2-schema/2.2-rooms/revisions/r{k}").mkdir(parents=True)
    (root / "F2-schema/2.2-rooms/revisions/r10/feedback.yaml").write_text("ok: true\n")
    (root / "F2-schema/2.2-rooms/N00-rooms.png").write_bytes(b"png")
    (root / "inputs/ifc").mkdir(parents=True)
    (root / "inputs/ifc/model.ifc").write_text("ISO")
    (root / "_work/A/ifcplan").mkdir(parents=True)
    (root / "_work/board.json").write_text(json.dumps({"log": ["x"], "inputs": {"a": 1},
                                                       "plans": "_work/A/ifcplan/plans.pdf"}))
    (root / "_work/compile/_work/B").mkdir(parents=True)
    (root / "_work/compile/project.json").write_text(json.dumps({"name": "p", "layout": 1,
                                                                 "ifc": "inputs/ifc/model.ifc"}))
    (root / "_work/compile/F1-understand/1.1-programme").mkdir(parents=True)
    (root / "method/feedback").mkdir(parents=True)
    (root / "method/feedback/F2-board-r1.yaml").write_text("x: 1\n")
    (root / "log").mkdir()
    (root / "log/state.yaml").write_text(yaml.safe_dump({
        "project": "p", "layout": 1, "delivered": {"F0/r1": {}, "F2.2/r10": {}},
        "gates": {"F0": {"revision": "r1", "disposition": "approved", "hashes": {"project-card.yaml": "h"},
                         "feedback": "F0-project-card/revisions/r1/feedback.yaml"},
                  "F2.2": {"revision": "r10", "disposition": "approved", "hashes": {},
                           "feedback": "F2-schema/2.2-rooms/revisions/r10/feedback.yaml"}}}, sort_keys=False))
    (root / "project.json").write_text(json.dumps({"name": "p", "layout": 1, "ifc": "inputs/ifc/model.ifc",
                                                   "space_types": {"from_programme": {
                                                       "programme": "F1-understand/1.1-programme/programme.csv"}},
                                                   "plans": "_work/A/ifcplan/plans.pdf"}))


def test_migrate_format_1(tmp_path):
    root = tmp_path / "p"
    _format1(root)
    before = (root / "F2-schema/2.2-rooms/N00-rooms.png").read_bytes()
    assert main(["migrate", str(root), "--dry-run"]) == 0 and (root / "F2-schema").exists()  # dry run: untouched
    assert main(["migrate", str(root)]) == 0
    names = sorted(p.name for p in root.iterdir())
    assert names == ["00-inputs", "01-open_project", "04-rooms", "98-log", "99-work", "README.md"]
    assert sorted(p.name for p in (root / "04-rooms/revisions").iterdir()) == ["rev-02", "rev-10"]
    assert (root / "04-rooms/n00-rooms.png").read_bytes() == before  # approved files untouched
    cfg = json.loads((root / "99-work/project.json").read_text())
    assert cfg["layout"] == 2 and cfg["ifc"] == "00-inputs/ifc/model.ifc"
    assert cfg["space_types"]["from_programme"]["programme"] == "02-read_building/programme.csv"
    assert cfg["plans"] == "99-work/02-plans/ifcplan/plans.pdf"
    assert (root / "99-work/02-plans/ifcplan").is_dir() and not (root / "99-work/A").exists()
    board = json.loads((root / "99-work/board.json").read_text())
    assert board == {"log": ["x"], "inputs": {"a": 1}, "plans": "99-work/02-plans/ifcplan/plans.pdf"}  # keys kept
    st = yaml.safe_load((root / "98-log/state.yaml").read_text())
    assert st["gates"]["phase-1"]["revision"] == "rev-01" and st["gates"]["phase-4"]["revision"] == "rev-10"
    assert st["gates"]["phase-1"]["feedback"] == "01-open_project/revisions/rev-01/feedback.yaml"
    assert set(st["delivered"]) == {"phase-1/rev-01", "phase-4/rev-10"}
    assert (root / "98-log/editor-feedback/phase-4-rev-01.yaml").exists() and not (root / "method").exists()
    sub = root / "99-work/05-compile"  # the compile copy is migrated as a project of its own
    assert json.loads((sub / "99-work/project.json").read_text())["layout"] == 2
    assert (sub / "99-work/03-schema").is_dir() and (sub / "02-read_building").is_dir()
    status = {r["id"]: r["status"] for r in __import__("bim2osm.package", fromlist=["x"]).subphase_status(root)}
    assert status["0"].startswith("approved (rev-01") and status["2.2"].startswith("approved (rev-10")
    assert "3.2" not in status
    assert migrate.run(root)["already"]  # a second run changes nothing


def test_migrate_refuses_format_0_and_existing_targets(tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    (old / "project.json").write_text(json.dumps({"name": "old"}))
    assert main(["migrate", str(old)]) == 1
    root = tmp_path / "p"
    _format1(root)
    (root / "98-log").mkdir()
    with pytest.raises(FileExistsError):
        migrate.run(root)
    assert (root / "F2-schema").exists()  # nothing moved


def test_migrate_to_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv(workspace.ENV, str(tmp_path / "ws"))
    root = tmp_path / "data" / "p"
    _format1(root)
    assert main(["migrate", str(root), "--to-workspace"]) == 0
    assert not root.exists() and (tmp_path / "ws/projects/p/04-rooms").is_dir()


def test_state_keys_people_read_and_the_code_keys():
    from bim2osm.layout import feedback_name, state_from_disk, state_to_disk

    code = {"gates": {"F0": {"revision": "rev-01"}, "F2.3": {}}, "stale": ["2.3", "3.1"],
            "delivered": {"F2.1/r2": {}, "F2.3/rev-10": {}}}
    disk = state_to_disk(code, 2)
    assert list(disk["gates"]) == ["phase-1", "phase-5"] and disk["stale"] == ["phase-5", "phase-6"]
    assert list(disk["delivered"]) == ["phase-3/rev-02", "phase-5/rev-10"]
    assert state_from_disk(disk)["gates"] == code["gates"] and state_from_disk(disk)["stale"] == code["stale"]
    assert state_to_disk(code, 1) is code and state_from_disk(code) == code  # format 1 as it was
    assert feedback_name("outline", 1, 2) == "phase-3-rev-01.yaml" and feedback_name("rooms", 12, 2) == "phase-4-rev-12.yaml"
    assert feedback_name("outline", 1, 1) == "F2.1-r1.yaml" and feedback_name("rooms", 3, 1) == "F2-board-r3.yaml"


def test_feedback_of_a_page_says_its_phase_and_the_old_gate_is_still_read(tmp_path):
    from bim2osm import prepare

    f = tmp_path / "feedback.yaml"
    for head in ("phase: 5", "gate: F2.3"):
        f.write_text(f"{head}\nrevision: rev-02\napprove_rest: true\nitems:\n  - id: Q-01\n    action: answer\n    choice: B\n")
        assert prepare.read_answers(f, "rev-02") == ({"Q-01": "B"}, True)
    f.write_text("phase: 6\nrevision: rev-02\n")
    with pytest.raises(prepare.FeedbackError, match="phase 6 rev-02, not phase 5 rev-02"):
        prepare.read_answers(f, "rev-02")


def test_migrate_renames_approved_files_and_their_hashes_still_hold(tmp_path):
    from bim2osm import package
    from bim2osm.layout import Layout

    root = tmp_path / "Office"
    (root / "inputs/ifc").mkdir(parents=True)
    (root / "inputs/ifc/model.ifc").write_text("ISO")
    (root / "inputs/ifc/SHA256SUMS").write_text("x  model.ifc\n")
    (root / "project.json").write_text(json.dumps({"name": "Office", "layout": 1}))
    rev = Layout(root).revision("2.2", 1)
    rev.mkdir(parents=True)
    (rev / "N00-rooms.png").write_bytes(b"png")
    (rev / "rooms-vs-programme.csv").write_text("a\n")
    (rev / "checks.json").write_text("{}")
    package.deliver(root, "2.2", rev, ["m"], ["N00-rooms.png"])
    rev31 = Layout(root).revision("3.1", 1)
    rev31.mkdir(parents=True)
    for f in ("Office.osm", "report.pdf", "viewer.html", "sheets.pdf", "Office-model.xlsx", "weather.epw", "audit.md",
              "mapping.csv"):
        (rev31 / f).write_text(f)
    package.deliver(root, "3.1", rev31, ["m"], ["Office.osm"])
    package.approve(root, ["2.2", "3.1"])
    assert main(["migrate", str(root)]) == 0
    assert sorted(p.name for p in (root / "04-rooms").iterdir()) == [
        "n00-rooms.png", "review.md", "revisions", "rooms-vs-programme.csv", "verification"]
    assert sorted(p.name for p in (root / "06-model").iterdir() if p.is_file()) == [
        "01-office.osm", "02-office-verification_report.pdf", "03-office-3d_viewer.html", "04-office-plans.pdf",
        "05-office-tables.xlsx", "06-office-weather.epw", "review.md"]
    assert sorted(p.name for p in (root / "06-model/verification").iterdir()) == ["audit.md", "manifest.json", "mapping.csv"]
    assert (root / "00-inputs/ifc/sha256sums.txt").exists() and not (root / "00-inputs/ifc/SHA256SUMS").exists()
    lay = Layout(root)
    gates = package.read_state(lay)["gates"]
    for sid, gate in (("2.2", "F2.2"), ("3.1", "F3.1")):
        for rel, h in gates[gate]["hashes"].items():  # every recorded hash is the file's, under its new name
            assert package._sha(lay.subphase(sid) / rel) == h, rel
        man = json.loads((lay.revision(sid, 1) / "verification/manifest.json").read_text())
        assert all(package._sha(lay.revision(sid, 1) / k) == v for k, v in man["files"].items())
    assert [r["status"].split(" ")[0] for r in package.subphase_status(root) if r["id"] in ("2.2", "3.1")] == [
        "approved", "approved"]


def test_phase6_cannot_be_closed_while_g1_has_not_run(tmp_path):
    import pytest

    from bim2osm import package
    from bim2osm.audit import G1_NOT_RUN

    root = tmp_path / "Office"
    root.mkdir()
    (root / "project.json").write_text(json.dumps({"name": "Office", "layout": 2}))
    lay = Layout(root)
    rev = lay.revision("3.1", 1)
    rev.mkdir(parents=True)
    (rev / "Office.osm").write_text("osm")
    lay.schema.mkdir(parents=True, exist_ok=True)
    g1 = {"id": "G1", "verdict": "FAIL", "status": G1_NOT_RUN}
    (lay.schema / "audit.json").write_text(json.dumps({"approved": False, "checks": [g1]}))
    with pytest.raises(ValueError, match="G1"):
        package.approve(root, ["3.1"])
    g1.update(verdict="PASS", status="Success")
    (lay.schema / "audit.json").write_text(json.dumps({"approved": True, "checks": [g1]}))
    package.approve(root, ["3.1"])
    assert package.read_state(lay)["gates"]["F3.1"]["revision"] == "rev-01"
