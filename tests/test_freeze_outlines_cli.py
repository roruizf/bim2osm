"""`board --freeze-outlines` freezes as Close F2.1 does: the same functions write the outlines and the
verticals, so an outline put back as it started replaces an older frozen file, and an outline nobody edited that the
schema computes again differently is frozen as approved."""

import json
import shutil

import pytest
from fixtures.synthetic_ifc import run_to_outlines
from shapely.geometry import Polygon

from bim2osm.cli import main


@pytest.fixture
def root(synthetic_ifc_project):
    run_to_outlines(synthetic_ifc_project)
    return synthetic_ifc_project


def _session(root):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    return Session(Project.load(root), stage="outline")


def _move_top(session, lv, d=0.2):
    y1 = max(p[1] for p in session.envs[lv])
    xs = [p[0] for p in session.envs[lv]]
    session.step(lv, [{"op": "move_envelope_edge", "at": [(min(xs) + max(xs)) / 2, y1], "axis": "y", "to": round(y1 + d, 4)}], "test")


def _approve(session, yes=True):
    for lv in session.levels:
        session.approve(lv, yes)


def _put_back_with_an_old_file(root, lv):
    """`lv` edited, frozen (the old file), then the edit taken back: the session holds the outline it started with."""
    from bim2osm.board_server import freeze_outlines

    s = _session(root)
    _move_top(s, lv, 0.5)
    _approve(s)
    assert lv in freeze_outlines(s)["written"]
    _approve(s, False)
    s.undo()
    assert s.envs[lv] == s.s["start_envelopes"][lv]
    return s


def _envelope(root, lv):
    rec = json.loads((root / "_work" / "B" / f"{lv}-envelope.json").read_text())
    return Polygon(rec["polygon"], rec.get("holes") or [])


def test_an_outline_put_back_replaces_the_old_frozen_file(root, capsys):
    s = _put_back_with_an_old_file(root, "N01")
    start = Polygon(s.s["start_envelopes"]["N01"])
    assert not _envelope(root, "N01").equals_exact(start, 1e-4)  # the old file
    _approve(s)
    capsys.readouterr()
    assert main(["board", str(root), "--stage", "outline", "--freeze-outlines"]) == 0
    out = capsys.readouterr().out
    assert "frozen as approved (put back as they started) ['N01']" in out
    assert _envelope(root, "N01").symmetric_difference(start).area < 1e-6
    levels = json.loads((root / "_work" / "B" / "levels.json").read_text())
    assert Polygon(levels["envelopes"]["N01"]).symmetric_difference(start).area < 1e-2  # compiled as approved
    assert any((root / "_work" / "B" / "board-outline" / "backups").glob("N01-envelope-*.json"))


def _recomputed(monkeypatch, lv, times):
    """The schema computes `lv` again differently (as from plan A and the storey below) the first `times` runs."""
    from bim2osm import schema

    real, n = schema.build, {"runs": 0}

    def build(project, *a, **k):
        r = real(project, *a, **k)
        n["runs"] += 1
        if n["runs"] <= times:
            f = project.work / "B" / "levels.json"
            s = json.loads(f.read_text())
            s["envelopes"][lv] = [[x + 0.3, y] for x, y in s["envelopes"][lv]]
            f.write_text(json.dumps(s))
        return r

    monkeypatch.setattr(schema, "build", build)
    return n


def test_an_outline_nobody_edited_compiled_differently_is_frozen_as_approved(root, monkeypatch, capsys):
    from bim2osm import package
    from bim2osm.layout import Layout

    s = _session(root)
    _approve(s)
    assert not (root / "_work" / "B" / "N01-envelope.json").exists()
    n = _recomputed(monkeypatch, "N01", 1)
    capsys.readouterr()
    assert main(["board", str(root), "--stage", "outline", "--freeze-outlines"]) == 0
    assert "frozen as approved ['N01']" in capsys.readouterr().out and n["runs"] == 2
    assert _envelope(root, "N01").symmetric_difference(Polygon(s.s["start_envelopes"]["N01"])).area < 1e-6
    assert (Layout(root).revisions("2.1") / "r1" / "outlines.csv").exists()  # the F2.1 package, as before
    assert "F2.1" not in (package.read_state(Layout(root)).get("gates") or {})  # the CLI does not approve the gate


def test_still_different_after_freezing_fails(root, monkeypatch, capsys):
    from bim2osm.layout import Layout

    _approve(_session(root))
    _recomputed(monkeypatch, "N00", 2)
    assert main(["board", str(root), "--stage", "outline", "--freeze-outlines"]) == 1
    assert "still not the approved one in N00" in capsys.readouterr().err
    assert not (Layout(root).revisions("2.1") / "r1").exists()  # no package


def test_schema_as_approved_directly(root):
    from bim2osm.board_stages import schema_as_approved

    s = _session(root)
    _approve(s)
    calls = []

    def schema():
        calls.append(1)
        if len(calls) == 1:
            f = root / "_work" / "B" / "levels.json"
            d = json.loads(f.read_text())
            d["envelopes"]["N00"] = [[x, y + 0.4] for x, y in d["envelopes"]["N00"]]
            f.write_text(json.dumps(d))
        else:
            assert main(["schema", str(root)]) == 0
        return f"run {len(calls)}\n"

    out, forced, bad = schema_as_approved(s, schema)
    assert (out, forced, bad) == ("run 1\nrun 2\n", ["N00"], []) and (root / "_work" / "B" / "N00-envelope.json").exists()


def _frozen(root):
    b = root / "_work" / "B"
    return {f.name: json.loads(f.read_text()) for f in sorted([*b.glob("*-envelope.json"), *b.glob("*-verticals.json")])}


def test_the_cli_and_close_f21_freeze_the_same_files(root, tmp_path):
    from bim2osm.board_stages import Board
    from bim2osm.extract import Project

    s = _put_back_with_an_old_file(root, "N00")
    _move_top(s, "N01", 0.3)
    _approve(s)
    other = tmp_path / "other"
    shutil.copytree(root, other)

    def run(args):
        assert main(args) == 0, args
        return " ".join(args)

    board = Board(Project.load(root), run=run)
    board.close()
    board.thread.join(300)
    assert board.job_state()["state"] == "done", board.job_state()["error"]
    assert main(["board", str(other), "--stage", "outline", "--freeze-outlines"]) == 0
    page, cli = _frozen(root), _frozen(other)
    assert set(page) == {"N00-envelope.json", "N01-envelope.json", "N00-verticals.json", "N01-verticals.json"}
    assert page == cli
    lv = lambda r: json.loads((r / "_work" / "B" / "levels.json").read_text())["envelopes"]
    assert lv(root) == lv(other)  # the same schema result
