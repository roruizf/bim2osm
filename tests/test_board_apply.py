"""bim2osm board --apply steps.yaml, on the synthetic IFC project at the rooms stage.
Plan frame of the synthetic model: x 3-19, y 3-13 (ifcplan frame shift)."""

import json
import os

import pytest
from fixtures.synthetic_ifc import run_to_rooms

from bim2osm.cli import main


@pytest.fixture
def at_rooms(synthetic_ifc_project):
    run_to_rooms(synthetic_ifc_project)
    return synthetic_ifc_project


def _steps(path, steps, stage="rooms"):
    import yaml

    path.write_text(yaml.safe_dump({"stage": stage, "steps": steps}, allow_unicode=True))
    return path


LIFT = {"level": "N01", "why": "Q-07 A: lift split from the staircase, same polygon as N00",
        "ops": [{"op": "add_vertical", "copy_from": "N00", "kind": "lift", "levels": ["N01"]}]}


def _session(root):
    return json.loads((root / "work/B/board/session.json").read_text())


def test_apply_backs_up_steps_and_draws(at_rooms, tmp_path, capsys):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    s = Session(Project.load(at_rooms))
    s.step("N00", [{"op": "add_vertical", "rect": [16.0, 3.6, 18.0, 5.6], "levels": ["N00"]}], "a lift in the stair")
    f = _steps(tmp_path / "steps-N01-lift.yaml", [LIFT])
    assert main(["board", str(at_rooms), "--apply", str(f)]) == 0
    out = capsys.readouterr().out
    steps = _session(at_rooms)["steps"]
    assert [st["level"] for st in steps] == ["N00", "N01"] and steps[1]["why"].startswith("Q-07 A")
    assert steps[1]["ops"][0]["rect"] == [16.0, 3.6, 18.0, 5.6] and steps[1]["ops"][0]["copied_from"] == "N00 V1"
    backups = list((at_rooms / "work/B/board/backups").glob("*-before-steps-N01-lift.json"))
    assert len(backups) == 1 and len(json.loads(backups[0].read_text())["steps"]) == 1
    assert (at_rooms / "work/B/board/steps-N01-lift.png").exists()
    assert "N01_V1 —→4.0" in out
    s = Session(Project.load(at_rooms))  # undo works on an applied step like on a clicked one
    s.undo()
    assert len(_session(at_rooms)["steps"]) == 1


def test_refused_while_the_server_holds_the_session(at_rooms, tmp_path, capsys):
    from bim2osm.board_server import LOCK, Session
    from bim2osm.extract import Project

    Session(Project.load(at_rooms))
    lock = at_rooms / "work/B/board" / LOCK
    lock.write_text(json.dumps({"pid": os.getpid(), "port": 8765}))
    before = (at_rooms / "work/B/board/session.json").read_bytes()
    assert main(["board", str(at_rooms), "--apply", str(_steps(tmp_path / "s.yaml", [LIFT]))]) == 1
    assert "server is running" in capsys.readouterr().err
    assert (at_rooms / "work/B/board/session.json").read_bytes() == before
    assert not (at_rooms / "work/B/board/backups").exists()
    lock.write_text(json.dumps({"pid": 999999999, "port": 8765}))  # a stale lock (dead process) does not block
    assert main(["board", str(at_rooms), "--apply", str(_steps(tmp_path / "s.yaml", [LIFT]))]) == 1  # no N00 lift
    assert "no vertical element of kind 'lift'" in capsys.readouterr().err


def test_approved_level_needs_reopen_and_errors_restore(at_rooms, tmp_path, capsys):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    s = Session(Project.load(at_rooms))
    s.approve("N01", True)
    before = (at_rooms / "work/B/board/session.json").read_bytes()
    step = {"level": "N01", "why": "a shaft", "ops": [{"op": "add_vertical", "rect": [4, 4, 5, 5], "levels": ["N01"]}]}
    assert main(["board", str(at_rooms), "--apply", str(_steps(tmp_path / "a.yaml", [step]))]) == 1
    assert "use --reopen" in capsys.readouterr().err
    assert (at_rooms / "work/B/board/session.json").read_bytes() == before  # all or nothing
    bad = {"level": "N00", "why": "outside", "ops": [{"op": "add_vertical", "rect": [-5, -5, -4, -4]}]}
    assert main(["board", str(at_rooms), "--apply", str(_steps(tmp_path / "b.yaml", [step, bad])), "--reopen"]) == 1
    assert (at_rooms / "work/B/board/session.json").read_bytes() == before
    assert main(["board", str(at_rooms), "--apply", str(_steps(tmp_path / "c.yaml", [step])), "--reopen"]) == 0
    sess = _session(at_rooms)
    assert sess["approved"]["N01"] is False and len(sess["steps"]) == 1
    nowhy = {"level": "N00", "ops": [{"op": "add_vertical", "rect": [4, 4, 5, 5]}]}
    assert main(["board", str(at_rooms), "--apply", str(_steps(tmp_path / "d.yaml", [nowhy]))]) == 1
    assert "why are required" in capsys.readouterr().err
