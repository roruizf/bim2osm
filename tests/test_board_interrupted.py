"""The page interrupted half way (crash, kill -9): Back to F2.1 and Close F2.1 are all or nothing, no file is left half
written, and a session that cannot be read is never overwritten."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from fixtures.synthetic_ifc import run_to_outlines
from test_board_stages import _board, _close, _move_top, _tree

from bim2osm import atomic, package
from bim2osm.cli import main
from bim2osm.layout import Layout

SRC = str(Path(package.__file__).resolve().parents[1])


class Kill(BaseException):
    """The process is gone: nothing after it runs (no `except Exception` sees it)."""


@pytest.fixture
def root(synthetic_ifc_project):
    run_to_outlines(synthetic_ifc_project)
    return synthetic_ifc_project


def _what(root):
    """The state that matters after a start: (closed, stale, approved, reopened)."""
    b = _board(root)
    if b.worker:
        b.worker.wait(60)
    st = package.read_state(Layout(root))
    return (b.closed(), st.get("stale") or [], {lv: bool(v) for lv, v in b.outline.s["approved"].items()}, b.undo.reopened.exists(),
            b.rooms is not None and len(b.rooms.s["steps"])), b


def _cut(f, at, when, count):
    """`f`, with the process gone before or after the write number `at`."""
    def g(*a, **k):
        count[0] += 1
        if count[0] == at and when == "before":
            raise Kill
        out = f(*a, **k)
        if count[0] == at:
            raise Kill
        return out
    return g


def test_back_interrupted_at_every_write(root, tmp_path, monkeypatch):
    board = _board(root)
    _close(board)
    board.rooms.step("N00", [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "one room")
    before, _ = _what(root)
    assert before == (True, [], {"N00": True, "N01": True}, False, 1)
    kept = tmp_path / "kept"
    shutil.copytree(root, kept, symlinks=True)
    seen, n = set(), 0
    while True:
        for when in ("before", "after"):  # the n-th write lost, or the n-th write done
            shutil.rmtree(root)
            shutil.copytree(kept, root, symlinks=True)
            board, count = _board(root), [0]
            monkeypatch.setattr(os, "replace", _cut(os.replace, n + 1, when, count))
            monkeypatch.setattr(shutil, "copy2", _cut(shutil.copy2, n + 1, when, count))
            try:
                board.reopen(["N00", "N01"])
                done = True
            except Kill:
                done = False
            finally:
                monkeypatch.undo()
            after, again = _what(root)
            assert not again.undo.marker.exists()
            if done:
                assert after == (False, ["2.1"], {"N00": False, "N01": False}, True, False)
            else:
                assert after == before, (n, when, after)
                if again.recovered:
                    assert again.recovered["what"] == "reopen" and "Back to phase 3" in again.state(None)["stages"]["recovered"]
                seen.add(bool(again.recovered))
                again.reopen(["N01"])  # and it works
                assert again.outline.s["approved"] == {"N00": True, "N01": False}
        if done:
            break
        n += 1
    assert n > 10 and seen == {True, False}  # cut while copying (nothing to undo) and cut while writing (put back)


def test_back_that_fails_puts_everything_back(root, monkeypatch):
    board = _board(root)
    _close(board)
    before = _tree(root)
    for where in ("mark_stale", "write_readme"):
        monkeypatch.setattr(package, where, lambda *a: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises(ValueError, match="disk full"):
            board.reopen(["N00"])
        monkeypatch.undo()
        assert _tree(root) == before and board.closed() and board.rooms is not None and board.outline.s["approved"]["N00"]
    saves, real = [], board.outline.save
    monkeypatch.setattr(board.outline, "save", lambda: (saves.append(1), real()))
    board.reopen(["N00", "N01"])
    assert len(saves) == 1  # the session once, with every storey


def test_a_file_is_the_old_one_or_the_new_one(tmp_path, monkeypatch):
    f = tmp_path / "session.json"
    atomic.write_text(f, "old")
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(Kill()))
    with pytest.raises(Kill):
        atomic.write_text(f, "new, much longer")
    assert f.read_text() == "old"
    monkeypatch.undo()
    atomic.write_text(f, "new")
    atomic.copy(f, tmp_path / "copy.json")
    assert f.read_text() == (tmp_path / "copy.json").read_text() == "new"


# ---------------------------------------------------------------- kill -9 of the real server
SERVER = """
import os, sys, time
from pathlib import Path
from bim2osm import atomic, board_server, board_stages
from bim2osm.extract import Project
slow = int(sys.argv[3])
real, n = os.replace, [0]
def replace(a, b):
    real(a, b)
    if marker.exists():
        n[0] += 1
        if n[0] == slow:
            Path(sys.argv[4]).write_text(str(b))
            time.sleep(30)
os.replace = replace
p = Project.load(Path(sys.argv[1]))
marker = p.work / "B" / "board-outline" / "closing.json"
board_server.serve(p, port=int(sys.argv[2]), stage=None)
"""


def _port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _serve(root, slow, flag):
    port = _port()
    proc = subprocess.Popen([sys.executable, "-c", SERVER, str(root), str(port), str(slow), str(flag)], env={**os.environ, "PYTHONPATH": SRC},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(200):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5).read()
            return proc, port
        except OSError:
            time.sleep(0.1)
    raise AssertionError(proc.communicate(timeout=1))


def _post(port, path, body):
    try:
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode()), timeout=3).read()
    except OSError:
        pass  # the answer never comes: the server is stuck on purpose, then killed


def _until(cond, seconds=60):
    end = time.time() + seconds
    while not cond():
        assert time.time() < end
        time.sleep(0.05)


@pytest.mark.parametrize("slow", [2, 4])
def test_kill_9_during_back(root, tmp_path, slow):
    _close(_board(root))
    before = _what(root)[0]
    proc, port = _serve(root, slow, tmp_path / "flag")
    _post(port, "/api/reopen", {"levels": ["N00", "N01"]})
    _until((tmp_path / "flag").exists)
    proc.send_signal(signal.SIGKILL)
    proc.wait()
    after, board = _what(root)
    assert after == before and board.recovered["what"] == "reopen"


@pytest.mark.parametrize("point", ["schema", "gate"])
def test_kill_9_during_close(root, tmp_path, point):
    board = _board(root)
    _move_top(board.outline, "N01")
    for lv in board.outline.levels:
        board.outline.approve(lv, True)
    board.worker.wait(60) if board.worker else None
    before, state = _tree(root), _what(root)[0]
    out = root / "_work/B/levels.json"
    stamp = out.stat().st_mtime_ns
    proc, port = _serve(root, 10_000 if point == "schema" else 6, tmp_path / "flag")  # marker, 1 envelope, 2 verticals, README, state…
    _post(port, "/api/close", {})
    if point == "schema":  # while its child process is compiling
        _until(lambda: (root / "_work/B/N01-verticals.json").exists())
    else:
        _until((tmp_path / "flag").exists)
    proc.send_signal(signal.SIGKILL)
    proc.wait()
    after, again = _what(root)
    assert after == state and again.recovered["what"] == "close" and _tree(root) == before
    time.sleep(3)  # the child ended with the server: nothing writes afterwards
    assert _tree(root) == before and out.stat().st_mtime_ns == stamp
    _close(again)


# ---------------------------------------------------------------- a session that cannot be read
def test_a_truncated_session_is_said_and_never_overwritten(root, capsys):
    board = _board(root)
    _close(board)
    board.rooms.step("N00", [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "one room")
    f = board.rooms.path
    board._keep(f, "mine")
    broken = f.read_bytes()[:400]
    f.write_bytes(broken)
    from bim2osm.board_server import BrokenSession

    with pytest.raises(BrokenSession, match=r"cannot be read.*latest readable backup is .*-mine.json \(1 steps"):
        _board(root)
    assert f.read_bytes() == broken
    for args in (["--integrate"], ["--apply", str(root / "x.yaml")], ["--diff", str(root / "x.json")]):
        (root / "x.yaml").write_text(json.dumps({"steps": [{"level": "N00", "ops": [{"op": "merge"}], "why": "x"}]}))
        (root / "x.json").write_text("{}")
        assert main(["board", str(root), *args]) == 1
        assert "cannot be read" in capsys.readouterr().err
    assert f.read_bytes() == broken
    proc, port = _serve_any(root)
    try:
        url = f"http://127.0.0.1:{port}"
        page = urllib.request.urlopen(url + "/").read().decode()
        assert "This session cannot be read" in page and "-mine.json" in page and "Open this backup" in page
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(url + "/api/state")
        assert e.value.code == 409 and f.read_bytes() == broken  # still there until the modeller chooses
        urllib.request.urlopen(urllib.request.Request(url + "/open-backup", data=b"", method="POST"))
        st = json.loads(urllib.request.urlopen(url + "/api/state").read())
        assert st["stage"] == "rooms" and len(st["steps"]) == 1
    finally:
        proc.terminate()
        said = proc.communicate(timeout=20)[0]
    assert "cannot be read" in said and "-mine.json" in said
    kept = list(f.parent.glob("session.broken-*.json"))
    assert len(kept) == 1 and kept[0].read_bytes() == broken
    assert len(json.loads(f.read_text())["steps"]) == 1


def test_a_truncated_session_without_backup_and_a_reset(root, capsys):
    from bim2osm.board_server import BrokenSession, Session
    from bim2osm.extract import Project

    s = Session(Project.load(root), stage="outline")
    s.path.write_text('{"start": {')
    with pytest.raises(BrokenSession, match="No readable backup"):
        Session(Project.load(root), stage="outline")
    proc, port = _serve_any(root, "--stage", "outline")
    page = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
    proc.terminate()
    proc.wait(20)
    assert "No readable backup" in page and "Open this backup" not in page and s.path.read_text() == '{"start": {'
    Session(Project.load(root), stage="outline", reset=True)  # asked for: the broken one is kept apart
    assert [p.read_text() for p in s.dir.glob("session.broken-*.json")] == ['{"start": {']


def _serve_any(root, *args):
    port = _port()
    proc = subprocess.Popen([sys.executable, "-c", "import sys; from bim2osm.cli import main; sys.exit(main(sys.argv[1:]))", "board", str(root),
                             "--port", str(port), *args], env={**os.environ, "PYTHONPATH": SRC}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(200):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read()
            return proc, port
        except urllib.error.HTTPError:
            return proc, port
        except OSError:
            time.sleep(0.1)
    raise AssertionError(proc.communicate(timeout=1))
