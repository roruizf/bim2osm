"""F2.1 and F2.2 in one page (M20b): closing F2.1 freezes, compiles C1, delivers the package, records the gate and
proposes the rooms as one job; a failure leaves everything as it was; going back keeps the rooms of the storeys whose
outline and verticals do not change."""

import csv
import hashlib
import json
import threading
import urllib.error
import urllib.request
from http.server import HTTPServer

import pytest
import yaml
from fixtures.synthetic_ifc import run_to_outlines

from bim2osm import package
from bim2osm.cli import main
from bim2osm.layout import Layout


@pytest.fixture
def root(synthetic_ifc_project):
    run_to_outlines(synthetic_ifc_project)
    return synthetic_ifc_project


def _board(root, **kw):
    from bim2osm.board_stages import Board
    from bim2osm.extract import Project

    return Board(Project.load(root), run=_run, **kw)


def _run(args):  # the same commands, in this process (the subprocess is tested apart)
    assert main(args) == 0, args
    return " ".join(args)


def _approve(session):
    for lv in session.levels:
        session.approve(lv, True, [f"accepted in {lv}"] if lv == "N00" else None)


def _wait(board):
    board.thread.join(120)
    return board.job_state()


def _tree(root):
    """Every file the modeller's project has, without backups, locks, times and the README clock."""
    skip = ("backups", "timing.jsonl", "README.md", "backdrop-", "axes-", "prepare.", "server.lock")
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*"))
            if p.is_file() and not any(s in str(p.relative_to(root)) for s in skip)}


def _close(board):
    _approve(board.outline)
    board.close()
    job = _wait(board)
    assert job["state"] == "done", job["error"]
    return job


def _move_top(session, lv, d=0.2):
    y1 = max(p[1] for p in session.envs[lv])
    xs = [p[0] for p in session.envs[lv]]
    session.step(lv, [{"op": "move_envelope_edge", "at": [(min(xs) + max(xs)) / 2, y1], "axis": "y", "to": round(y1 + d, 4)}], "test")


def test_closing_f21_freezes_publishes_approves_and_proposes(root):
    board = _board(root)
    lay = Layout(root)
    assert not board.closed() and board.rooms is None and board.session(None) is board.outline
    with pytest.raises(ValueError):
        board.session("rooms")  # stage 2 is locked
    with pytest.raises(ValueError, match="N00, N01"):
        board.close()  # every outline must be approved first
    _move_top(board.outline, "N01")
    _approve(board.outline)
    pre = board.close_preview()
    assert pre["observations"] == {"N00": ["accepted in N00"]} and pre["blocking"] == [] and pre["changed"] == ["N00", "N01"]
    job = _close(board)
    assert [(s["key"], s.get("level"), s["state"]) for s in job["steps"]] == [
        ("freeze", None, "done"), ("schema", None, "done"), ("package", None, "done"), ("gate", None, "done"),
        ("rooms", "N00", "done"), ("rooms", "N01", "done"), ("session", None, "done")]
    rev = lay.revisions("2.1") / "r1"
    with open(rev / "outlines.csv", encoding="utf-8-sig") as fh:  # the table shown before confirming is the package's
        rows = list(csv.DictReader(fh))
    for r, p in zip(rows, pre["table"], strict=True):
        for k in ("level", "height_m", "area_A_m2", "area_B_m2", "change", "verticals"):
            assert r[k] == str(p[k]), (k, r, p)
    state = yaml.safe_load(lay.state.read_text())
    gate = state["gates"]["F2.1"]
    assert gate["disposition"] == "approved" and gate["revision"] == "r1" and gate["via"].startswith("editor: Close phase 3")
    fb = yaml.safe_load((rev / "feedback.yaml").read_text())
    assert fb["items"][0] == {"id": "N00", "action": "approve", "accepted": ["accepted in N00"]} and gate["feedback"].endswith("r1/feedback.yaml")
    assert json.loads((rev / "session.json").read_text())["steps"] and (lay.subphase("2.1") / "outlines.csv").exists()
    assert not state.get("stale")
    assert board.closed() and board.rooms.levels == ["N00", "N01"] and board.session(None) is board.rooms
    assert not (board.dir / "closing.json").exists()
    with pytest.raises(ValueError, match="phase 3"):
        board.check_edit("outline")
    board.check_edit("rooms")
    again = _board(root)  # the page opens again in the rooms
    assert again.rooms is not None and again.state(None)["stage"] == "rooms"
    assert main(["run", str(root), "--from", "2.2"]) == 0  # the CLI sees the same state


@pytest.mark.parametrize("step", ["_freeze", "_schema", "_publish", "_approve", "_propose", "_rooms_session"])
def test_a_failed_step_leaves_everything_as_it_was(root, step, monkeypatch):
    board = _board(root)
    _move_top(board.outline, "N01")
    _approve(board.outline)
    before = _tree(root)
    real = getattr(board, step)

    def fail(*a, **k):
        if step == "_propose" and a == ("N00",):
            return real(*a, **k)  # the second storey fails
        real(*a, **k)  # it did its work, and then something broke
        raise RuntimeError("broken on purpose")

    monkeypatch.setattr(board, step, fail)
    board.close()
    job = _wait(board)
    assert job["state"] == "failed" and job["error"] == "broken on purpose"
    assert [s["state"] for s in job["steps"]].count("failed") == 1
    assert _tree(root) == before
    assert not board.closed() and board.rooms is None
    monkeypatch.undo()
    board.outline.approve("N01", False)  # still an editor: reopen, edit, approve, close
    _move_top(board.outline, "N01", 0.1)
    _close(board)
    assert board.rooms is not None


def test_a_server_killed_half_way_restores_at_the_next_start(root, monkeypatch):
    board = _board(root)
    _approve(board.outline)
    before = _tree(root)
    board._snapshot()
    board._freeze()
    (board.b / "levels.json").write_text("{}")
    marker = json.loads((board.dir / "closing.json").read_text())
    monkeypatch.setattr("os.kill", lambda pid, sig: None)  # that process is alive: somebody is closing it right now
    (board.dir / "closing.json").write_text(json.dumps({**marker, "pid": 999999999}))
    with pytest.raises(RuntimeError, match="another editor"):
        _board(root)
    monkeypatch.undo()
    again = _board(root)
    assert again.recovered and _tree(root) == before and again.state(None)["stages"]["recovered"]
    _close(again)


def test_back_to_f21_keeps_the_storeys_that_do_not_change(root, capsys):
    board = _board(root)
    _close(board)
    rooms = board.rooms
    rooms.step("N00", [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "one room")
    z = next(r for r in rooms.rooms["N01"] if not r["fixed"])
    x0, x1 = min(p[0] for p in z["polygon"]), max(p[0] for p in z["polygon"])
    ys = [p[1] for p in z["polygon"]]
    rooms.step("N01", [{"op": "split_path", "line": [[(x0 + x1) / 2, min(ys)], [(x0 + x1) / 2, max(ys)]]}], "two rooms")
    rooms.approve("N00", True)
    kept, n01 = rooms.rooms["N00"], rooms.rooms["N01"]
    pre = board.reopen_preview()
    assert pre["rooms"] == [{"level": "N00", "steps": 1, "approved": True}, {"level": "N01", "steps": 1, "approved": False}]
    assert pre["stale"] == ["Phase 3"]
    board.reopen()
    assert not board.closed() and board.rooms is None
    assert package.read_state(Layout(root))["stale"] == ["2.1"]
    assert len(list((board.dir / "backups").glob("*-before-reopen.json"))) == 1
    assert len(list((board.b / "board" / "backups").glob("*-before-reopen-phase-3.json"))) == 1
    board.outline.approve("N01", False)
    xm = min(p[0] for p in board.outline.envs["N01"])
    ym = sum(p[1] for p in board.outline.envs["N01"]) / 4
    board.outline.step("N01", [{"op": "move_envelope_edge", "at": [xm, ym], "axis": "x", "to": round(xm - 0.3, 4)}], "test")
    _approve(board.outline)
    pre = board.close_preview()
    assert pre["changed"] == ["N01"] and [r["changed"] for r in pre["rooms"]] == [False, True]
    board.close()
    job = _wait(board)
    assert job["state"] == "done", job["error"]
    assert [s["level"] for s in job["steps"] if s["key"] == "rooms"] == ["N01"]
    assert job["result"]["kept"] == ["N00"] and job["result"]["lost_steps"] == {"N01": 1} and job["result"]["undoable"]
    s = board.rooms
    assert s.rooms["N00"] == kept and s.s["approved"] == {"N00": True, "N01": False}
    assert [st["level"] for st in s.s["steps"]] == ["N00"] and s.rooms["N01"] != n01
    assert min(p[0] for r in s.rooms["N01"] for p in r["polygon"]) == pytest.approx(xm - 0.3)
    f = root / job["result"]["step_files"]["N01"]
    (board.b / "board" / "server.lock").unlink(missing_ok=True)
    n = sum(not z["fixed"] for z in s.rooms["N01"])
    assert main(["board", str(root), "--apply", str(f)]) == 0, capsys.readouterr().err  # the lost steps apply again
    assert sum(not z["fixed"] for z in _board(root).rooms.rooms["N01"]) == n + 1
    assert Layout(root).revision_numbers("2.1") == [1, 2]


def test_a_step_that_depends_on_a_changed_storey_keeps_its_result(root):
    """N00 aligned to N01: when N01 gets a new proposal, N00's rooms stay exactly as they were, as done steps."""
    board = _board(root)
    _close(board)
    s = board.rooms
    z = next(r for r in s.rooms["N01"] if not r["fixed"])
    x0, x1 = min(p[0] for p in z["polygon"]), max(p[0] for p in z["polygon"])
    ys = [p[1] for p in z["polygon"]]
    s.step("N01", [{"op": "split_path", "line": [[x0 + 5.2, min(ys)], [x0 + 5.2, max(ys)]], "air_wall": True}], "cut")
    part = next(r for r in s.rooms["N01"] if not r["fixed"] and max(p[0] for p in r["polygon"]) < x1 - 1)
    s.step("N00", [{"op": "stack", "from": "N01", "rooms": [part["name"]], "replace": []}], "copy")
    kept = s.rooms["N00"]
    board.reopen()
    board.outline.approve("N01", False)
    _move_top(board.outline, "N01", 0.3)
    job = _close(board)
    assert job["result"]["undoable"] is False and job["result"]["kept_steps"] == 1
    assert board.rooms.rooms["N00"] == kept and not board.rooms.state()["can_undo"]
    with pytest.raises(ValueError):
        board.rooms.undo()
    assert len(board.rooms.s["steps"]) == 1
    board.rooms.step("N00", [{"op": "delete", "rooms": [kept[-1]["name"]]}], "after")
    board.rooms.undo()
    assert board.rooms.rooms["N00"] == kept
    again = _board(root)
    assert again.rooms.rooms["N00"] == kept and again.rooms.air_walls("N01") == []  # N01's cut went with its step
    board.reopen()  # and again
    board.outline.approve("N00", False)
    _move_top(board.outline, "N00", 0.15)
    job = _close(board)
    assert job["result"]["changed"] == ["N00"] and job["result"]["kept"] == ["N01"]
    assert board.rooms.s["steps"] == [] and board.rooms.state()["can_undo"] is False


def test_opened_and_closed_without_a_change_makes_nothing_stale(root):
    board = _board(root)
    _close(board)
    lay = Layout(root)
    st = package.read_state(lay)
    st["gates"]["F2.2"] = dict(st["gates"]["F2.1"])
    package.write_state(lay, st)
    board.rooms.step("N00", [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "one room")
    before = board.rooms.path.read_bytes()
    board.reopen()
    assert package.read_state(lay)["stale"] == ["2.1", "2.2"]
    job = _close(board)
    assert not [s for s in job["steps"] if s["key"] == "rooms"] and job["result"]["changed"] == []
    assert package.read_state(lay)["stale"] == [] and board.rooms.path.read_bytes() == before
    board.reopen()
    board.outline.approve("N01", False)
    _move_top(board.outline, "N01")
    _close(board)
    assert package.read_state(lay)["stale"] == ["2.2"]  # something approved was redone


def test_an_outline_put_back_replaces_the_one_frozen_before(root):
    board = _board(root)
    _move_top(board.outline, "N01")
    _close(board)
    start = board.outline.s["start_envelopes"]["N01"]
    board.reopen()
    board.outline.approve("N01", False)
    board.outline.undo()
    assert board.outline.envs["N01"] == start
    _close(board)
    from shapely.geometry import Polygon

    rec = json.loads((board.b / "N01-envelope.json").read_text())
    assert Polygon(rec["polygon"]).equals(Polygon(start))
    assert Polygon(json.loads((board.b / "levels.json").read_text())["envelopes"]["N01"]).symmetric_difference(Polygon(start)).area < 1e-6


def test_going_back_opens_the_storeys_chosen(root):
    board = _board(root)
    _close(board)
    assert board.reopen_preview()["levels"] == ["N00", "N01"]
    board.reopen(["N01"])
    assert board.outline.s["approved"] == {"N00": True, "N01": False}
    _move_top(board.outline, "N01")
    with pytest.raises(ValueError, match="approved"):
        _move_top(board.outline, "N00")


def test_axes_and_plans_are_prepared_by_another_process(root):
    """The state never waits for them; once there, both stages read the same ones, and the next start finds them."""
    board = _board(root)
    worker = board.worker
    assert worker is not None and board.preparing() and board.loading() is not None
    st = board.state("outline")
    assert st["loading"] is not None and all(lv["axes"] is None for lv in st["levels"]) or not board.preparing()
    board.want("N01")
    assert worker.wait(60) == 0 and board.loading() is None
    axes = {lv["name"]: lv["axes"] for lv in board.state("outline")["levels"]}
    from bim2osm.board_server import wall_axes_of

    assert axes == {lv: wall_axes_of(board.project, lv) for lv in axes} and axes["N00"]["x"]
    assert board.backdrop("outline", "N00")[:4] == b"\x89PNG"
    _close(board)
    if board.worker:
        board.worker.wait(60)
    assert {lv["name"]: lv["axes"] for lv in board.state("rooms")["levels"]} == axes
    again = _board(root)
    assert again.worker is None  # everything is there
    f = board.dir / "axes-N00.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), "key": "of another outline"}))
    changed = _board(root)
    assert changed.worker is not None and changed.worker.wait(60) == 0
    board = _board(root)
    board.prepare()
    board.stop()
    assert not board.preparing()


def test_a_vertical_moved_one_millimetre_is_a_change(root):
    board = _board(root)
    _close(board)
    assert board.changed() == []
    board.reopen()
    for lv in board.outline.levels:
        board.outline.approve(lv, False)
    v = next(z for z in board.outline.rooms["N00"] if z["fixed"])
    x = min(p[0] for p in v["polygon"])
    ym = (min(p[1] for p in v["polygon"]) + max(p[1] for p in v["polygon"])) / 2
    board.outline.step("N00", [{"op": "move_edge", "room": v["name"], "at": [x, ym], "axis": "x", "to": x + 0.001, "vertical": True}], "1 mm")
    assert board.changed() == ["N00", "N01"]  # the stack followed


def test_f21_closed_outside_the_page_only_asks_for_the_proposals(root):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    _approve(Session(Project.load(root), stage="outline"))
    assert main(["board", str(root), "--stage", "outline", "--freeze-outlines"]) == 0  # as before the page existed
    assert main(["approve", str(root), "2.1"]) == 0
    board = _board(root)
    assert board.closed() and board.missing_proposals() == ["N00", "N01"]
    board.propose()
    assert _wait(board)["state"] == "done"
    assert board.rooms.levels == ["N00", "N01"]


def test_the_page_api_and_the_real_subprocess(root):
    """Over HTTP: a job that fails says why in readable words; the rooms are locked until F2.1 is closed."""
    from bim2osm.board_server import make_handler
    from bim2osm.board_stages import Board
    from bim2osm.extract import Project

    board = Board(Project.load(root))
    srv = HTTPServer(("127.0.0.1", 0), make_handler(board))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode())
        return json.loads(urllib.request.urlopen(req).read())

    try:
        st = call("/api/state")
        assert st["stage"] == "outline" and st["stages"]["not_approved"] == ["N00", "N01"] and not st["stages"]["closed"]
        with pytest.raises(urllib.error.HTTPError) as e:
            call("/api/state?stage=rooms")
        assert e.value.code == 422
        for lv in ("N00", "N01"):
            st = call("/api/approve", {"level": lv, "approved": True, "stage": "outline"})
        cfg = json.loads((root / "project.json").read_text())
        (root / "project.json").write_text(json.dumps({**cfg, "levels": [{**lv, "height": 0} for lv in cfg["levels"]]}))
        call("/api/close", {})
        assert call("/api/job")["state"] in ("running", "failed")
        with pytest.raises(urllib.error.HTTPError):  # nothing is edited meanwhile, nor closed twice
            call("/api/close", {})
        board.thread.join(120)
        job = call("/api/job")
        assert job["state"] == "failed" and "height <= 0" in job["error"] and not call("/api/state")["stages"]["closed"]
        (root / "project.json").write_text(json.dumps(cfg))
        call("/api/close", {})
        board.thread.join(120)
        assert call("/api/job")["state"] == "done"
        st = call("/api/state")
        assert st["stage"] == "rooms" and st["stages"]["closed"]
        with pytest.raises(urllib.error.HTTPError):
            call("/api/step", {"stage": "outline", "level": "N00", "ops": []})
        call("/api/step", {"stage": "rooms", "level": "N00", "ops": [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "why": "x"})
        assert call("/api/state?stage=outline")["steps"] == [] and len(call("/api/state?stage=rooms")["steps"]) == 1
        assert call("/api/check/N00?stage=rooms")["level"] == "N00"
        assert urllib.request.urlopen(base + "/api/backdrop/N00?stage=rooms").read()[:4] == b"\x89PNG"
        call("/api/reopen", {})
        assert call("/api/state")["stage"] == "outline"
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_sandbox_takes_everything_closing_writes(root, tmp_path):
    from bim2osm.board_server import sandbox_copy

    _close(_board(root))
    (root / "method" / "feedback").mkdir(parents=True)
    before = {**_tree(root), "log": (root / "log/timing.jsonl").read_text(), "readme": (root / "README.md").read_text()}
    copy = sandbox_copy(root, tmp_path / "sb")
    assert (copy / "inputs").is_symlink() and not (copy / "log").is_symlink() and not (copy / "F2-schema/2.1-envelope").is_symlink()
    board = _board(copy)
    board.reopen()
    board.outline.approve("N01", False)
    _move_top(board.outline, "N01")
    _close(board)
    board.rooms.export()
    assert Layout(copy).revision_numbers("2.1") == [1, 2] and (copy / "method/feedback/F2-board-r1.yaml").exists()
    assert {**_tree(root), "log": (root / "log/timing.jsonl").read_text(), "readme": (root / "README.md").read_text()} == before


def test_the_command_opens_both_stages_only_in_format_1(root, synthetic_ifc_project, monkeypatch, capsys):
    from bim2osm import board_server

    seen = []
    monkeypatch.setattr(board_server, "serve", lambda project, **kw: seen.append(kw["stage"]))
    assert main(["board", str(root)]) == 0 and main(["board", str(root), "--stage", "rooms"]) == 0
    cfg = json.loads((root / "project.json").read_text())
    cfg.pop("layout")
    (root / "project.json").write_text(json.dumps(cfg))
    assert main(["board", str(root)]) == 0 and main(["board", str(root), "--stage", "outline"]) == 0
    assert seen == [None, "rooms", "rooms", "outline"]


# -- Close F2.2: what `board --integrate` does in a format 1 project, then gate F2.2, as one job

def _tree_no_compile(root):
    # the walls kept per storey (`lists.plan_free`) are a cache, not the state of the project
    return {k: v for k, v in _tree(root).items() if not k.startswith("_work/compile/") and "/cache/walls-" not in k}


def test_closing_f22_integrates_publishes_and_approves(root, capsys):
    from bim2osm.board_server import programme_line

    board = _board(root)
    with pytest.raises(ValueError):
        board.close22()  # F2.1 is not closed: the rooms are locked
    assert "F2.1" in board.close22_preview()["blocking"]
    _close(board)
    board.rooms.step("N00", [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "one room")
    board.rooms.approve("N00", True)
    pre = board.close22_preview()
    assert pre["blocking"] == [] and pre["not_approved"] == ["N01"] and pre["format1"] and not pre["closed22"]
    assert [(r["level"], r["steps"], r["approved"]) for r in pre["rooms"]] == [("N00", 1, True), ("N01", 0, False)]
    assert pre["rooms"][0]["rooms"] == sum(not z.get("outdoor") for z in board.rooms.rooms["N00"])
    assert pre["target"] == "_work/compile" and pre["approved22"] is None
    with pytest.raises(ValueError, match="N01"):
        board.close22()  # every storey approved first
    board.rooms.approve("N01", True, ["accepted in N01"])
    assert board.close22_preview()["observations"] == {"N01": ["accepted in N01"]}
    assert board.state("rooms")["stages"]["format1"] and not board.state("rooms")["stages"]["closed22"]
    board.close22()
    with pytest.raises(ValueError):
        board.check_edit("rooms")  # nothing is edited while it runs
    job = _wait(board)
    assert job["state"] == "done", job["error"]
    assert job["what"] == "close22" and [(s["key"], s["state"]) for s in job["steps"]] == [
        ("integrate", "done"), ("package22", "done"), ("gate22", "done")]
    lay = Layout(root)
    rev = lay.revisions("2.2") / "r1"
    r = job["result"]
    assert r["package"] == rev.relative_to(root).as_posix() and r["feedback"] == (rev / "feedback.yaml").relative_to(root).as_posix()
    assert (rev / "rooms-vs-programme.csv").exists() and (rev / "N00-rooms.png").exists() and (root / "_work/compile/project.json").exists()
    assert r["levels"] == {x["level"]: x["rooms"] for x in pre["rooms"]}  # the counts shown before confirming
    state = yaml.safe_load(lay.state.read_text())
    gate = state["gates"]["F2.2"]
    assert gate["revision"] == "r1" and gate["via"].startswith("editor: Close phase 4 confirmed by the modeller, ")
    assert json.loads((rev / "session.json").read_text())["steps"]  # the live session is the feedback of the gate
    assert (lay.subphase("2.2") / "rooms-vs-programme.csv").exists()
    fb = yaml.safe_load((rev / "feedback.yaml").read_text())  # as Close F2.1: the record of the gate, with the programme line
    assert fb["disposition"] == "approved" and fb["items"][1] == {"id": "N01", "action": "approve", "accepted": ["accepted in N01"]}
    assert gate["feedback"].endswith("2.2-rooms/revisions/r1/feedback.yaml")
    assert r["programme"] == programme_line(board._integrated)
    assert r["programme"] is None or r["programme"] in fb["measured"]
    assert board.closed22() and board.state("rooms")["stages"]["closed22"] and not (board.dir / "closing.json").exists()
    assert board.close22_preview()["approved22"]["revision"] == "r1"
    board.check_edit("rooms")  # the rooms stay editable; closing again writes r2
    state["gates"]["F2.3"] = {"disposition": "approved", "revision": "r1"}  # a later gate approved on the rooms before
    lay.state.write_text(yaml.safe_dump(state))
    assert board.close22_preview()["stale"] == ["Phase 5"]
    board.close22()
    assert _wait(board)["state"] == "done" and lay.revision_numbers("2.2") == [1, 2]
    state = yaml.safe_load(lay.state.read_text())
    assert state["gates"]["F2.2"]["revision"] == "r2" and state["stale"] == ["2.3"]


@pytest.mark.parametrize("step", ["_integrate", "_publish22", "_approve22"])
def test_a_failed_f22_close_leaves_the_project_as_it_was(root, step, monkeypatch):
    board = _board(root)
    _close(board)
    _approve(board.rooms)
    before = _tree_no_compile(root)
    real = getattr(board, step)

    def fail(*a, **k):
        real(*a, **k)
        raise RuntimeError("broken on purpose")

    monkeypatch.setattr(board, step, fail)
    osm = root / "_work/compile/_work/B/building.osm"
    osm.parent.mkdir(parents=True, exist_ok=True)
    osm.write_text("an OSM of the rooms before")
    board.close22()
    job = _wait(board)
    assert job["state"] == "failed" and job["error"] == "broken on purpose"
    assert _tree_no_compile(root) == before and Layout(root).revision_numbers("2.2") == []
    assert not osm.exists()  # set aside: the compile copy may hold the new rooms
    assert not board.closed22() and board.rooms is not None and board.closed()
    monkeypatch.undo()
    board.close22()
    assert _wait(board)["state"] == "done" and board.closed22()


def test_close_f22_over_http_and_the_code_guard(root, monkeypatch):
    from bim2osm import board_stages
    from bim2osm.board_server import make_handler

    board = _board(root)
    _close(board)
    _approve(board.rooms)
    srv = HTTPServer(("127.0.0.1", 0), make_handler(board))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode())
        return json.loads(urllib.request.urlopen(req).read())

    try:
        assert call("/api/close22")["not_approved"] == []
        monkeypatch.setattr(board_stages, "code_version", lambda: "another")  # finding 36: the code on disk changed
        with pytest.raises(urllib.error.HTTPError) as e:
            call("/api/close22", {})
        assert e.value.code == 422 and "restart" in json.loads(e.value.read())["error"] and board.job["what"] == "close"  # nothing started
        monkeypatch.undo()
        call("/api/close22", {})
        board.thread.join(120)
        job = call("/api/job")
        assert job["state"] == "done" and job["what"] == "close22" and job["result"]["package"].endswith("revisions/r1")
        assert call("/api/state?stage=rooms")["stages"]["closed22"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_command_integrate_prints_the_same_lines(root, capsys):
    """The CLI keeps its output: the lines come from the same function the editor's job logs."""
    board = _board(root)
    _close(board)
    _approve(board.rooms)
    (board.b / "board" / "server.lock").unlink(missing_ok=True)
    capsys.readouterr()
    assert main(["board", str(root), "--integrate"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-1].startswith("Phase 4 package -> F2-schema/2.2-") and "review.md" in out[-1]
    assert any(ln.startswith("integrated -> ") for ln in out) and any(ln.startswith("strips between storeys closed: ") for ln in out)
