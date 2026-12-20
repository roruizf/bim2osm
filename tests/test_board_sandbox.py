"""bim2osm board --sandbox: the editor runs on a throwaway copy; the original is never written."""

import hashlib

import pytest
from fixtures.synthetic_ifc import run_to_rooms


def _tree(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def at_rooms(synthetic_ifc_project):
    run_to_rooms(synthetic_ifc_project)
    return synthetic_ifc_project


def test_steps_in_the_sandbox_leave_the_original_untouched(at_rooms, tmp_path):
    from bim2osm.board_server import Session, sandbox_copy
    from bim2osm.extract import Project

    Session(Project.load(at_rooms)).save()  # the modeller's own session exists
    before = _tree(at_rooms)
    copy = sandbox_copy(at_rooms, tmp_path / "sb")
    assert (copy / "inputs").is_symlink() and not (copy / "work").is_symlink()
    s = Session(Project.load(copy))
    s.step("N00", [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "try a merge")
    s.approve("N01", True)
    s.export(feedback_dir=copy / "feedback")
    assert len(Session(Project.load(copy)).s["steps"]) == 1
    assert _tree(at_rooms) == before
    assert Session(Project.load(at_rooms)).s["steps"] == []


def test_sandbox_refuses_a_non_empty_target_and_integrate(at_rooms, tmp_path, capsys):
    from bim2osm.board_server import sandbox_copy
    from bim2osm.cli import main

    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "x").write_text("x")
    with pytest.raises(FileExistsError):
        sandbox_copy(at_rooms, tmp_path / "busy")
    assert main(["board", str(at_rooms), "--sandbox", "--integrate", str(tmp_path / "t")]) == 2
    assert "--sandbox is for trying the editor" in capsys.readouterr().err
