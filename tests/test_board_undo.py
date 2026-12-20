"""Undo asks before it takes back approved work, and the storeys it changes lose their approval; an approval on
a review of an older state is refused; closing F2.1 says before how many room steps it sets aside."""

import json
import threading
import urllib.error
import urllib.request
from http.server import HTTPServer

import pytest
from fixtures.synthetic_ifc import run_to_outlines
from test_board_stages import _board, _close, _move_top

from bim2osm.board_server import Session, StaleCheck, make_handler, reviewed
from bim2osm.extract import Project


@pytest.fixture
def root(synthetic_ifc_project):
    run_to_outlines(synthetic_ifc_project)
    return synthetic_ifc_project


def _old(s):
    """The session as a version without the times wrote it."""
    s.s.pop("approved_at", None)
    s.save()
    return Session(s.project, stage=s.stage)


def test_a_step_is_protected_by_the_approval_after_it(root):
    s = Session(Project.load(root), stage="outline")
    _move_top(s, "N01")
    assert s.undo_protected() is None and s.state()["undo_protected"] is None
    s.approve("N00", True)  # another storey
    assert s.undo_protected() is None
    s.approve("N01", True)
    asked = {"seq": 1, "level": "N01", "levels": ["N01"]}
    assert s.undo_protected() == asked == s.state()["undo_protected"]
    s.approve("N01", False)
    assert s.undo_protected() == asked
    s = Session(s.project, stage="outline")  # kept in the file
    assert s.undo_protected() == asked
    _move_top(s, "N01", 0.1)  # present work: free, as always
    assert s.undo_protected() is None
    s.undo()
    assert s.undo_protected() == asked
    s.redo()
    assert s.undo_protected() is None and len(s.s["steps"]) == 2
    s.undo()
    s.undo()
    assert s.s["steps"] == [] and s.undo_protected() is None
    s.redo()
    assert s.undo_protected() == asked  # back, and still what was approved


def test_a_step_that_changed_another_storey_that_was_approved(root):
    s = Session(Project.load(root), stage="outline")
    x0, y0 = (min(p[k] for p in s.envs["N00"]) for k in (0, 1))
    s.step("N00", [{"op": "add_vertical", "rect": [x0 + 1, y0 + 1, x0 + 3, y0 + 3], "levels": ["N00", "N01"]}], "shaft")
    s.approve("N01", True)
    assert s.undo_protected() == {"seq": 1, "level": "N00", "levels": ["N01"]}


def test_sessions_from_before_the_times(root):
    s = Session(Project.load(root), stage="outline")
    _move_top(s, "N01")
    s.approve("N01", True)
    s = _old(s)
    assert s.undo_protected()["levels"] == ["N01"]  # approved now: everything on it was made before
    s.approve("N01", False)
    assert s.undo_protected()["levels"] == ["N01"]  # reopened: recorded then
    s = _old(s)
    assert s.undo_protected() is None  # nothing tells it: as before
    (s.dir / "reopened.json").write_text(json.dumps({"at": "2999-01-01T00:00:00", "stale_before": []}))
    assert s.undo_protected()["levels"] == ["N01"]  # the last Back to F2.1, still open
    for st in s.s["steps"]:
        st.pop("t")
    assert s.undo_protected()["seq"] == 1


def test_back_to_f21_protects_every_outline_step(root):
    board = _board(root)
    _move_top(board.outline, "N00")
    _move_top(board.outline, "N01")
    _close(board)
    board.outline = _old(board.outline)
    board.reopen(["N01", "N00"])
    for lv in ("N01", "N00"):
        assert board.outline.undo_protected()["level"] == lv
        board.outline.undo()
    board.outline.redo()
    _move_top(board.outline, "N01", 0.05)
    assert board.state("outline")["undo_protected"] is None
    board.outline.undo()
    assert board.state("outline")["undo_protected"]["level"] == "N00"


def test_the_server_undoes_one_protected_step_per_confirmation(root):
    s = Session(Project.load(root), stage="outline")
    for d in (0.1, 0.1, 0.1):
        _move_top(s, "N01", d)
    s.approve("N01", True)
    s.approve("N01", False)
    _move_top(s, "N01", 0.1)
    srv = HTTPServer(("127.0.0.1", 0), make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def undo(**body):
        r = urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/undo", data=json.dumps(body).encode())
        return len(json.loads(r.read())["steps"])
    assert undo() == 3  # present work
    for body in ({}, {"confirm": 2}, {"confirm": "3"}):
        with pytest.raises(urllib.error.HTTPError) as e:
            undo(**body)
        assert e.value.code == 422 and "approved work" in json.loads(e.value.read())["error"] and len(s.s["steps"]) == 3
    assert undo(confirm=3) == 2
    with pytest.raises(urllib.error.HTTPError):
        undo(confirm=3)
    assert undo(confirm=2) == 1 and json.loads(s.path.read_text())["steps"][0]["seq"] == 1
    srv.shutdown()
    srv.server_close()


def test_closing_says_what_it_sets_aside(root):
    board = _board(root)
    _close(board)
    r = board.rooms
    r.step("N00", [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "one room")
    r.step("N01", [{"op": "split_path", "line": [[7.0, 3.0], [7.0, 13.0]]}], "cut")
    r.step("N01", [{"op": "split_path", "line": [[9.0, 3.0], [9.0, 13.0]]}], "cut")
    board.reopen(["N00", "N01"])
    assert board.close_preview()["loss"] == {"steps": 0, "total": 3, "ask": False}
    _move_top(board.outline, "N00", 0.15)
    assert board.close_preview()["loss"] == {"steps": 1, "total": 3, "ask": False}
    _move_top(board.outline, "N01", 0.15)
    p = board.close_preview()
    assert p["loss"] == {"steps": 3, "total": 3, "ask": True} and p["changed"] == ["N00", "N01"]  # every storey
    board.outline.undo()
    board.outline.undo()
    _move_top(board.outline, "N01", 0.15)
    assert board.close_preview()["loss"] == {"steps": 2, "total": 3, "ask": True}  # more than half
    job = _close(board)
    assert sum(job["result"]["lost_steps"].values()) == 2 and list(job["result"]["step_files"]) == ["N01"]
    board.reopen(["N00", "N01"])
    _move_top(board.outline, "N01", 0.15)
    assert board.close_preview()["loss"] == {"steps": 0, "total": 1, "ask": False}  # N01 has none now


# ---------------------------------------------------------------- finding 35: undo takes the approval away

def test_undoing_approved_work_takes_the_approval_away(root):
    s = Session(Project.load(root), stage="outline")
    _move_top(s, "N01")
    s.step("N01", [], "a note")  # changes no geometry
    s.approve("N00", True)
    s.approve("N01", True, [{"key": "k", "msg": "accepted"}])
    assert s.undo_protected()["levels"] == ["N01"]
    assert s.undo() == [] and s.s["approved"]["N01"]  # the note: the geometry is the same, still approved
    assert s.undo() == ["N01"]  # the move: approved no more; N00 untouched
    assert s.s["approved"] == {"N00": True, "N01": False} and s.s["approved_notes"]["N01"]  # a record, not counted
    assert not Session(s.project, stage="outline").s["approved"]["N01"]  # kept in the file
    assert s.undo_protected() is None and not s.accepted_records().get("N01")
    assert s.redo() == [] and not s.s["approved"]["N01"]  # redo never approves again
    s.redo()
    s.approve("N01", True)
    s.undo()
    s.undo()
    s.approve("N01", True)  # approved again after the undo, then redone: its geometry changes, the approval goes
    assert s.redo() == ["N01"] and not s.s["approved"]["N01"]


def test_undoing_a_step_of_another_storey_takes_only_the_changed_ones(root):
    s = Session(Project.load(root), stage="outline")
    x0, y0 = (min(p[k] for p in s.envs["N00"]) for k in (0, 1))
    s.step("N00", [{"op": "add_vertical", "rect": [x0 + 1, y0 + 1, x0 + 3, y0 + 3], "levels": ["N00", "N01"]}], "shaft")
    s.approve("N00", True)
    s.approve("N01", True)
    assert s.undo() == ["N00", "N01"] and not any(s.s["approved"].values())


def test_an_old_session_keeps_the_steps_protected_after_losing_the_approval(root):
    s = Session(Project.load(root), stage="outline")
    _move_top(s, "N01")
    _move_top(s, "N01")
    s.approve("N01", True)
    s = _old(s)
    assert s.undo() == ["N01"] and s.undo_protected()["seq"] == 1  # the step before still asks


# ---------------------------------------------------------------- finding 38: a review of an older state

def test_an_approval_on_a_stale_review_is_refused(root):
    s = Session(Project.load(root), stage="outline")
    token, items = s.check_token(), s.check("N01")
    _move_top(s, "N01")  # edited with the list open
    with pytest.raises(StaleCheck, match="N01"):
        s.approve("N01", True, [{"key": i["key"], "msg": i["en"]} for i in items], token)
    assert not s.s["approved"].get("N01") and "N01" not in (s.s.get("approved_notes") or {})
    s.undo()
    s.redo()
    assert s.check_token() != token
    s.approve("N01", True, [], s.check_token())  # the fresh review
    assert s.s["approved"]["N01"]
    s.approve("N01", False, None, token)  # opening is not refused
    s.approve("N00", True)  # without a token: as before
    assert s.s["approved"]["N00"] and not s.s["approved"]["N01"]


def test_the_server_answers_a_stale_approval_with_a_fresh_review_to_ask(root):
    s = Session(Project.load(root), stage="outline")
    srv = HTTPServer(("127.0.0.1", 0), make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, body=None):
        return json.loads(urllib.request.urlopen(base + path, data=None if body is None else json.dumps(body).encode()).read())
    try:
        first = call("/api/check/N01")
        assert first["token"] == s.check_token()
        call("/api/step", {"level": "N01", "ops": [{"op": "move_envelope_edge", "at": [8, max(p[1] for p in s.envs["N01"])],
                                                     "axis": "y", "to": max(p[1] for p in s.envs["N01"]) + 0.2}], "why": "x"})
        with pytest.raises(urllib.error.HTTPError) as e:
            call("/api/approve", {"level": "N01", "approved": True, "ack": [], "token": first["token"]})
        j = json.loads(e.value.read())
        assert e.value.code == 409 and j["stale"] and "N01" in j["error"] and not s.s["approved"].get("N01")
        fresh = call("/api/check/N01")
        assert fresh["token"] != first["token"]
        st = call("/api/approve", {"level": "N01", "approved": True, "ack": [], "token": fresh["token"]})
        assert next(lv for lv in st["levels"] if lv["name"] == "N01")["approved"]
    finally:
        srv.shutdown()
        srv.server_close()



def test_the_token_follows_the_files_the_review_reads(root):
    import os

    s = Session(Project.load(root), stage="outline")
    t0 = s.check_token()
    for f in (s.out / "N00.dxf", s.project.work / "A" / "levels.json"):
        st = f.stat()
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))  # redrawn (B2O_EXTRA), or plan A again
        assert s.check_token() != t0
        t0 = s.check_token()
    assert s.check_token() == t0  # nothing changed: the same


# ---------------------------------------------------------------- an edit never changes another approved storey

def test_a_vertical_over_an_approved_storey_is_refused(root):
    s = Session(Project.load(root), stage="outline")
    x0, y0 = (min(p[k] for p in s.envs["N00"]) for k in (0, 1))
    s.approve("N01", True)
    before, file = json.dumps([s.rooms, s.envs], sort_keys=True), s.path.read_text()
    shaft = {"op": "add_vertical", "rect": [x0 + 1, y0 + 1, x0 + 3, y0 + 3], "levels": ["N00", "N01"]}
    with pytest.raises(ValueError, match="N01 is approved"):
        s.step("N00", [shaft], "shaft")
    assert json.dumps([s.rooms, s.envs], sort_keys=True) == before and s.path.read_text() == file and not s.s["steps"]
    s.step("N00", [{**shaft, "levels": ["N00"]}], "shaft here")  # leaving the approved storey out: as always
    s.approve("N01", False)
    s.step("N01", [{**shaft, "levels": ["N01"]}], "shaft")
    s.approve("N01", True)
    room = next(z["name"] for z in s.rooms["N00"] if z["name"].endswith("_V" + str(sum(z["fixed"] for z in s.rooms["N00"]))))
    before = json.dumps([s.rooms, s.envs], sort_keys=True)
    with pytest.raises(ValueError, match="N01 is approved"):  # removed from a stack that reaches it
        s.step("N00", [{"op": "remove_vertical", "room": room, "levels": ["N00", "N01"]}], "no shaft")
    assert json.dumps([s.rooms, s.envs], sort_keys=True) == before and len(s.s["steps"]) == 2



def test_a_step_that_fails_half_way_leaves_every_storey_as_it_was(root):
    s = Session(Project.load(root), stage="outline")
    x0, y0 = (min(p[k] for p in s.envs["N00"]) for k in (0, 1))
    before = json.dumps([s.rooms, s.envs], sort_keys=True)
    with pytest.raises(ValueError):  # N00 carved, then the next storey refuses
        s.step("N01", [{"op": "add_vertical", "rect": [x0 + 1, y0 + 1, x0 + 3, y0 + 3], "levels": ["N00", "N99"]}], "shaft")
    assert json.dumps([s.rooms, s.envs], sort_keys=True) == before and not s.s["steps"]


def test_only_geometry_counts_as_a_change(root):
    s = Session(Project.load(root), stage="outline")
    s.approve("N01", True)
    before = s._shapes()
    recs = s.rooms["N01"]
    z = recs[0]
    s.rooms["N01"] = [*recs[1:], {**z, "source": "renamed", "name": "N01_X", "area": 0,  # order, fields, ring start/direction
                                  "polygon": list(reversed(z["polygon"][1:] + z["polygon"][:1]))}]
    s.envs["N01"] = [[x + 1e-8, y] for x, y in s.envs["N01"][1:] + s.envs["N01"][:1]]
    assert s._shapes() == before and s._unapprove_changed(before) == [] and s.s["approved"]["N01"]
    s.rooms["N01"][-1] = {**z, "polygon": [[x + 0.01, y] for x, y in z["polygon"]]}
    assert s._unapprove_changed(before) == ["N01"] and not s.s["approved"]["N01"]


def test_a_review_has_the_token_of_the_state_it_was_computed_on(root, monkeypatch):
    import os

    s = Session(Project.load(root), stage="outline")
    f, real, calls = s.out / "N00.dxf", s.check, []

    def check(level):  # the drawing of stage B is rewritten while the review is computed (once, then twice)
        calls.append(level)
        if len(calls) <= limit:
            st = f.stat()
            os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
        return real(level)
    monkeypatch.setattr(s, "check", check)
    limit = 1
    r = reviewed(s, "N01")
    assert len(calls) == 2 and r["token"] == s.check_token()  # computed again: the token is the one of the review
    calls.clear()
    limit = 5
    r = reviewed(s, "N01")
    assert len(calls) == 3 and r["token"] != s.check_token()  # never held: an approval with it is refused
    with pytest.raises(StaleCheck):
        s.approve("N01", True, [], r["token"])


def test_undoing_an_assign_takes_the_approval_away(synthetic_ifc_project):
    from fixtures.synthetic_ifc import run_to_rooms

    run_to_rooms(synthetic_ifc_project)
    s = Session(Project.load(synthetic_ifc_project))
    s.step("N00", [{"op": "delete", "rooms": ["N00_R02"]}], "unassigned")
    void = next(z["name"] for z in s.rooms["N00"] if z.get("void"))
    s.step("N00", [{"op": "assign", "rooms": [void]}], "a room again")  # the same polygon, now a room
    s.approve("N00", True)
    assert s.undo() == ["N00"] and not s.s["approved"]["N00"]  # unassigned again: not what was approved


def test_a_step_that_cannot_be_recorded_changes_nothing(root, monkeypatch):
    s = Session(Project.load(root), stage="outline")
    _move_top(s, "N01")
    s.undo()  # something to redo
    state = lambda: json.dumps([s.rooms, s.envs, s.s["steps"], s.s["redo"]], sort_keys=True)
    before, file = state(), s.path.read_text()
    y1 = max(p[1] for p in s.envs["N01"])
    op = {"op": "move_envelope_edge", "at": [8, y1], "axis": "y", "to": y1 + 0.2}
    with pytest.raises(ValueError):
        s.step("N01", [op], "x", clicks="many")  # bad input: refused before anything is applied
    assert state() == before

    def fail():
        raise OSError("disk full")
    monkeypatch.setattr(s, "save", fail)
    with pytest.raises(OSError):
        s.step("N01", [op], "x")
    assert state() == before and s.path.read_text() == file
    monkeypatch.undo()


def test_the_caller_orders_are_not_changed_and_the_step_records_its_storeys(root):
    s = Session(Project.load(root), stage="outline")
    v = next(z for z in s.rooms["N00"] if z["fixed"])
    q = v["polygon"][0]
    ops = [{"op": "move_vertex", "target": v["name"], "at": q, "to": [q[0] + 0.3, q[1] + 0.2]}]  # the whole stack
    sent = json.dumps(ops)
    s.step("N00", ops, "x")
    assert json.dumps(ops) == sent  # the caller's objects as they were sent
    assert s.s["steps"][-1]["ops"][0]["_levels"] == ["N00", "N01"]  # the step records what it changed, as always
    s.approve("N01", True)
    assert s.undo_protected()["levels"] == ["N01"]
