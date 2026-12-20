"""A page of the editor that fails says so: what failed, and "restart the editor" when the code changed; never an endless
"Loading" or "Drawing"."""

import json
import re
import threading
from http.server import HTTPServer

import pytest
from fixtures.synthetic_ifc import run_to_outlines
from test_editor_browser import _chromium
from test_preview3d_browser import _frame

from bim2osm import board_server

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")
FRAME = re.compile("/preview[?]key")


@pytest.mark.parametrize("lang", ["en", "es"])
def test_what_failed_is_said(synthetic_ifc_project, tmp_path, lang, monkeypatch):
    from bim2osm.board_stages import Board
    from bim2osm.extract import Project

    run_to_outlines(synthetic_ifc_project)
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    (synthetic_ifc_project / "project.json").write_text(json.dumps({**cfg, "ui_language": lang}))
    board = Board(Project.load(synthetic_ifc_project))
    board.worker.wait(60)
    srv = HTTPServer(("127.0.0.1", 0), board_server.make_handler(board))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url, say = f"http://127.0.0.1:{srv.server_address[1]}", board.t
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": 1366, "height": 768})

        def answer(body, status=200, kind="text/html; charset=utf-8"):  # not route.fetch: this server takes one connection at a time
            return lambda route: route.fulfill(status=status, body=body() if callable(body) else body, headers={"Content-Type": kind})

        def home():
            page.goto("about:blank")
            page.goto(url + "/#N00")
            page.wait_for_function("ST && document.querySelectorAll('.room').length > 0")
            assert not page.locator("#fail").count()

        # the 3D frame: a script error while drawing (an old page asked for what a newer file renamed)
        home()
        page.route(FRAME, answer(lambda: board.preview_page().replace("function entryPin(", "function entryPin2(")))
        page.click("#stage3")
        f = page.frame_locator("#p3 iframe")
        f.locator("#fail").wait_for(timeout=30_000)
        page.wait_for_function("document.getElementById('p3w').className === ''")  # no "Drawing…" over it
        assert f.locator("#fail").inner_text().startswith(say("fail.load")) and "entryPin is not defined" in f.locator("#fail").inner_text()
        assert f.locator("#fail").is_visible() and say("fail.restart") not in f.locator("#fail").inner_text()
        page.screenshot(path=str(tmp_path / f"frame-{lang}.png"))
        # the same, and the files are not those of the server; opening the tab tries again
        with monkeypatch.context() as m:
            m.setattr(board_server, "code_version", lambda: "other")
            page.click("#stage1")
            page.click("#stage3")
            f.locator("#fail", has_text=say("fail.restart")).wait_for(timeout=30_000)
            page.screenshot(path=str(tmp_path / f"restart-{lang}.png"))
        page.unroute(FRAME)
        page.click("#stage1")
        page.click("#stage3")  # it works again: drawn
        _frame(page)
        assert not f.locator("#fail").count()
        # the frame: a request that fails
        home()
        page.route("**/static/three.js", lambda r: r.abort())
        page.click("#stage3")
        f.locator("#fail", has_text=say("fail.script")).wait_for(timeout=30_000)
        page.unroute("**/static/three.js")
        home()
        page.route(FRAME, answer('{"error": "no preview here"}', 422, "application/json"))
        page.click("#stage3")
        page.locator("#fail", has_text="no preview here").wait_for(timeout=30_000)
        assert "no preview here" in page.inner_text("#p3w.err")
        page.unroute(FRAME)
        home()
        page.route("**/api/preview*", answer('{"error": "AttributeError: x"}', 500, "application/json"))
        page.click("#stage3")
        page.locator("#fail", has_text="AttributeError: x").wait_for(timeout=30_000)
        page.unroute("**/api/preview*")

        # the editor: a script error and a request that fails while it loads
        hint = lambda: page.locator("#hint").is_visible() and say("loading") in page.inner_text("#hint")
        page.route(url + "/", answer(board_server.page(board.t).replace("function enterStage(", "function enterStage2(")))
        page.goto(url + "/")
        page.locator("#fail", has_text="enterStage").wait_for()
        assert page.inner_text("#fail").startswith(say("fail.load")) and not hint()
        page.screenshot(path=str(tmp_path / f"editor-{lang}.png"))
        page.unroute(url + "/")
        page.route("**/api/state*", lambda r: r.abort())
        page.goto(url + "/")
        page.locator("#fail", has_text="/api/state").wait_for()
        assert not hint()
        page.unroute("**/api/state*")
        page.route("**/api/backdrop/**", answer("x", 500))
        page.goto(url + "/")
        page.locator("#fail", has_text="HTTP 500").wait_for()
        page.click("#fail button")
        assert not page.locator("#fail").count()
        page.unroute("**/api/backdrop/**")

        # a page left open over a restart with other code: what the server refuses says it; a plain refusal does not
        home()
        assert page.evaluate("api('/api/step', {level: 'N00', ops: [{op: 'nothing'}]}).then(() => 0, () => 1)") == 1
        page.wait_for_timeout(300)
        assert not page.locator("#fail").count()
        page.evaluate("PAGE_VERSION = 'before'")
        page.evaluate("api('/api/step', {level: 'N00', ops: [{op: 'nothing'}]}).catch(() => 0)")
        page.locator("#fail").wait_for()
        # the editor is gone
        home()
        srv.shutdown()
        srv.server_close()
        page.click("#stage3")
        page.locator("#fail", has_text=say("fail.gone")).wait_for(timeout=30_000)
        browser.close()
