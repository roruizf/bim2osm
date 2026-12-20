"""A server answers with one version: the pages, the texts and the Python of its start, also when the files change under it;
the page learns it from /api/version."""

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path

import pytest
from fixtures.synthetic_ifc import run_to_outlines
from test_board_interrupted import _port

import bim2osm
from bim2osm import board_server

SERVER = "import sys; from bim2osm.cli import main; sys.exit(main(sys.argv[1:]))"


def _get(port, path):
    return urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=60).read().decode()


@pytest.fixture
def served(synthetic_ifc_project, tmp_path):
    """A server whose code is a copy of the package: (port, folder of the package)."""
    run_to_outlines(synthetic_ifc_project)
    pkg = tmp_path / "src" / "bim2osm"
    shutil.copytree(Path(bim2osm.__file__).parent, pkg, ignore=shutil.ignore_patterns("__pycache__"))
    port = _port()
    proc = subprocess.Popen([sys.executable, "-c", SERVER, "board", str(synthetic_ifc_project), "--port", str(port)],
                            env={**os.environ, "PYTHONPATH": str(pkg.parent)}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(300):
        try:
            _get(port, "/api/state")
            break
        except OSError:
            time.sleep(0.1)
    yield port, pkg
    proc.terminate()
    proc.wait(20)


def _preview(port):
    for _ in range(300):
        j = json.loads(_get(port, "/api/preview"))
        if j["state"] != "computing":
            return j
        time.sleep(0.1)
    raise AssertionError("not ready")


def test_files_that_change_under_a_running_server_are_not_served(served):
    port, pkg = served
    page = _get(port, "/")
    v = json.loads(_get(port, "/api/version"))
    assert v["loaded"] == v["disk"] and f'"version": "{v["loaded"]}"' in page
    for f in ("board_app.html", "board_app.css", "board_stages.js", "page_fail.js", "ui_tokens.css", "ui_strings/editor/en.json",
              "viewer3d/preview.html", "viewer3d/preview_ui.js", "viewer3d/check.js", "viewer3d/engine.js", "viewer3d/three-r160/three.module.min.js"):
        (pkg / f).write_text("CHANGED ON DISK")
    for f in ("model_check.py", "preview3d.py", "naming.py", "stack.py", "audit.py", "viewer3d/__init__.py"):  # imported when first used
        (pkg / f).write_text("raise RuntimeError('changed')")
    assert _get(port, "/") == page
    j = _preview(port)  # the first one: nothing of the 3D was asked before
    frame = _get(port, "/preview")
    assert j["state"] == "ready" and j["counts"] and "CHANGED ON DISK" not in frame
    assert "function entryPin" in frame and f'"version": "{v["loaded"]}"' in frame and "OrbitControls=" in _get(port, "/static/three.js")
    now = json.loads(_get(port, "/api/version"))
    assert now["loaded"] == v["loaded"] != now["disk"]


def test_an_error_of_the_server_is_an_answer(tmp_path, capsys):
    import threading

    class Broken:
        t = board_server.editor_texts({})

        def state(self):
            raise AttributeError("old code")

        def redo(self):
            raise OSError("disk full")

    srv = HTTPServer(("127.0.0.1", 0), board_server.make_handler(Broken()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for path, data, text in (("/api/state", None, "AttributeError: old code"), ("/api/redo", b"{}", "OSError: disk full")):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}{path}", data=data)
        assert e.value.code == 500 and json.loads(e.value.read())["error"] == text and e.value.headers["X-Version"] == board_server.loaded_version()
    srv.shutdown()
    srv.server_close()
    assert "Traceback" in capsys.readouterr().err


def test_closing_f21_refuses_to_start_with_other_code_on_disk(synthetic_ifc_project, monkeypatch):
    """Finding 36: closing (and proposing rooms) runs commands with the code on disk; with code that is not the one the
    editor started with, nothing is run or written and the modeller is told to restart."""
    from test_board_stages import _approve, _board, _tree, _wait

    from bim2osm import board_stages

    run_to_outlines(synthetic_ifc_project)
    board = _board(synthetic_ifc_project)
    board.worker and board.worker.wait(60)
    _approve(board.outline)
    before = _tree(synthetic_ifc_project)
    monkeypatch.setattr(board_stages, "code_version", lambda: "changed-on-disk")
    for start in (board.close, board.propose):
        with pytest.raises(ValueError, match="restart the editor"):
            start()
    assert board.job is None and not board.closed() and _tree(synthetic_ifc_project) == before
    monkeypatch.undo()
    board.close()
    assert _wait(board)["state"] == "done" and board.closed()


def test_a_close_stops_when_the_code_changes_while_it_runs(synthetic_ifc_project, monkeypatch):
    """Finding 36: checked again before every step of the job; a change half way fails the job the usual way (what it
    wrote is put back) and says to restart."""
    from test_board_stages import _approve, _board, _tree, _wait

    from bim2osm import board_stages

    run_to_outlines(synthetic_ifc_project)
    board = _board(synthetic_ifc_project)
    board.worker and board.worker.wait(60)
    _approve(board.outline)
    before = _tree(synthetic_ifc_project)
    calls = []
    real = board_server.loaded_version()
    monkeypatch.setattr(board_stages, "code_version", lambda: calls.append(1) or (real if len(calls) <= 2 else "changed"))
    board.close()  # start, then freeze: the same code; then schema: other code
    job = _wait(board)
    assert job["state"] == "failed" and "restart the editor" in job["error"]
    assert [s["state"] for s in job["steps"][:3]] == ["done", "failed", "pending"]
    assert not board.closed() and _tree(synthetic_ifc_project) == before
