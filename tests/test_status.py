"""Timing log and bim2osm status."""

import json

from fixtures.synthetic_ifc import run_to_rooms

from bim2osm.cli import main

STATE = """project: x
phase: F2.2
gates:
  F0: {date: '2026-11-15', disposition: approved}
  F1.1/r4: {date: '2026-11-16', disposition: approved-with-corrections}
  F1.1: {date: '2026-11-16', disposition: approved, revision: r5}
  F1.2: {date: '2026-11-16', disposition: not activated (1 room = 1 space)}
  F2.1: {date: '2026-11-17', disposition: rework-required}
"""


def test_status_reads_gates_and_the_last_times(tmp_path, capsys):
    (tmp_path / "method").mkdir()
    (tmp_path / "method/state.yaml").write_text(STATE)
    assert main(["status", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "F0 ok · F1.1 ok (r5) · F1.2 off · F2.1 rework\n"
    from bim2osm.status import record

    record(tmp_path, "run", 1_700_000_000, 1_700_000_319)
    record(tmp_path, "board", 1_700_000_400, 1_700_001_000, steps=3, active_seconds=250)
    main(["status", str(tmp_path)])
    out = capsys.readouterr().out
    assert "| last run 5 min 19 s (" in out and "| last editor 10 min 0 s open, 3 steps, active 4 min 10 s" in out


def test_hand_written_state_with_a_yaml_error(tmp_path, capsys):
    """A hand-written state.yaml can have a status line that breaks YAML and aliases into other blocks."""
    (tmp_path / "method").mkdir()
    (tmp_path / "method/state.yaml").write_text(
        "project: k\nstatus: approved; delivery in d/.\n  Open: F3.2 viewer\napproved:\n  F0:\n    hashes: &id001\n"
        "      a: b\ngates:\n  F0:\n    disposition: approved\n    hashes: *id001\n  F3:\n    disposition: approved\nnotes:\n- x\n")
    main(["status", str(tmp_path)])
    out = capsys.readouterr().out
    assert out.startswith("F0 ok · F3 ok\n") and "not valid YAML (line 3); gates read alone" in out


def test_run_writes_a_timing_line(synthetic_ifc_project):
    root = synthetic_ifc_project
    run_to_rooms(root)
    cfg = json.loads((root / "project.json").read_text())
    cfg["compile_step"] = "C6"
    (root / "project.json").write_text(json.dumps(cfg))
    assert main(["run", str(root), "--to", "F3.1"]) == 0
    lines = [json.loads(x) for x in (root / "work/timing.jsonl").read_text().splitlines()]
    assert len(lines) == 1 and lines[0]["command"] == "run" and lines[0]["exit"] == 0
    assert [s["step"] for s in lines[0]["steps"]] == ["schema", "audit"] and lines[0]["seconds"] > 0


def test_editor_active_time_skips_long_pauses():
    from bim2osm.board_server import active_seconds

    assert active_seconds(0, [60, 90, 1000, 1030]) == 60 + 30 + 300 + 30
