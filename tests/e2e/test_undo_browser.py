"""Undo as a user: a held key is one step; approved work asks, one step at a time, and Enter cancels; undoing a step of an
approved storey takes its approval away; closing F2.1 says what it sets aside and, when it is much, asks for a
second yes."""

import json
import threading
from http.server import HTTPServer

import pytest
from fixtures.synthetic_ifc import run_to_outlines
from test_board_stages import _close, _move_top
from test_editor_browser import _chromium

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")


@pytest.mark.parametrize(("lang", "size"), [("en", (1366, 768)), ("es", (1920, 1080))])
def test_undo_and_closing_again(synthetic_ifc_project, tmp_path, lang, size):
    from bim2osm.board_server import make_handler
    from bim2osm.board_stages import Board
    from bim2osm.extract import Project

    run_to_outlines(synthetic_ifc_project)
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    (synthetic_ifc_project / "project.json").write_text(json.dumps({**cfg, "ui_language": lang}))
    board = Board(Project.load(synthetic_ifc_project))
    board.worker.wait(60)
    for _ in range(3):
        _move_top(board.outline, "N01", 0.1)
    _close(board)
    r = board.rooms
    r.step("N00", [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "one room")
    top = max(p[1] for p in r.envs["N01"])
    for x in (7.0, 9.0):
        r.step("N01", [{"op": "split_path", "line": [[x, 3.0], [x, top]]}], "cut")
    board.outline.s.pop("approved_at")  # as a session from before
    board.reopen(["N01", "N00"])
    board.worker and board.worker.wait(60)
    srv = HTTPServer(("127.0.0.1", 0), make_handler(board))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    say, o = board.t, board.outline
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": size[0], "height": size[1]})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/?stage=outline#N01")
        page.wait_for_function("ST && ST.levels.every(l => l.axes) && document.querySelectorAll('.room').length > 0")
        ring, shown = list(o.envs["N01"]), page.locator("#dlg:not([hidden])")

        # present work: no question; a held key is one step
        for _ in range(3):
            page.evaluate("step([{op: 'move_envelope_edge', at: [8, Math.max(...cur().envelope.map(p => p[1]))], axis: 'y', to: Math.max(...cur().envelope.map(p => p[1])) + 0.1}], 'now')")
        page.wait_for_function("ST.steps.length === 6")
        page.keyboard.down("Control")
        for _ in range(15):
            page.keyboard.down("z")  # a key held down: the same keydown again and again
            page.wait_for_timeout(20)
        page.keyboard.up("z")
        page.keyboard.up("Control")
        page.wait_for_timeout(300)
        assert len(o.s["steps"]) == 5 and not shown.count()
        page.keyboard.down("Control")
        for _ in range(8):
            page.keyboard.down("y")
            page.wait_for_timeout(20)
        page.keyboard.up("y")
        page.keyboard.up("Control")
        page.wait_for_function("ST.steps.length === 6")
        for n in (5, 4, 3):
            page.keyboard.press("Control+z")
            page.wait_for_function(f"ST.steps.length === {n}")
        assert not shown.count() and o.envs["N01"] == ring

        # approved work: it asks; Enter, Escape and Cancel leave everything
        for leave in ("Enter", "Escape", "click"):
            page.keyboard.press("Control+z")
            shown.wait_for()
            assert say("undo.title") == page.inner_text("#dlgt")
            assert say("undo.what", seq=3, level="N01", levels="N01") in page.inner_text("#dlgb")
            page.keyboard.press("Control+z")  # another one while it asks: nothing
            page.keyboard.press(leave) if leave != "click" else page.click("#dlgf button:not(.main)")
            shown.wait_for(state="hidden")
            page.wait_for_timeout(200)
            assert len(o.s["steps"]) == 3 and o.envs["N01"] == ring
        page.click("#undo")  # the button too
        shown.wait_for()
        page.screenshot(path=str(tmp_path / f"undo-{lang}.png"))
        page.click("#dlgf .main")
        page.wait_for_function("ST.steps.length === 2")
        assert not shown.count() and o.envs["N01"] != ring
        page.keyboard.press("Control+z")  # the next one asks again
        shown.wait_for()
        assert say("undo.what", seq=2, level="N01", levels="N01") in page.inner_text("#dlgb") and len(o.s["steps"]) == 2
        page.keyboard.press("Escape")
        page.keyboard.press("Control+y")
        page.wait_for_function("ST.steps.length === 3")
        assert o.envs["N01"] == ring and not shown.count()

        # approved now: the dialog says the approval goes; undone, the storey is to be approved again; redo does not approve
        o.approve("N01", True)
        page.evaluate("loadStage('outline')")
        page.wait_for_function("ST.levels.find(l => l.name === 'N01').approved")
        page.keyboard.press("Control+z")
        shown.wait_for()
        assert say("undo.lose", levels="N01") in page.inner_text("#dlgb")
        page.click("#dlgf .main")
        page.wait_for_function("ST.steps.length === 2 && !ST.levels.find(l => l.name === 'N01').approved")
        assert not o.s["approved"]["N01"]
        page.keyboard.press("Control+y")
        page.wait_for_function("ST.steps.length === 3")
        assert not o.s["approved"]["N01"] and o.envs["N01"] == ring
        page.keyboard.press("Control+z")  # not approved now: the question does not mention it
        shown.wait_for()
        assert say("undo.lose", levels="N01") not in page.inner_text("#dlgb")
        page.keyboard.press("Escape")
        shown.wait_for(state="hidden")

        # closing again: nothing changed
        def dialog():
            for lv in o.levels:
                o.approve(lv, True)
            page.evaluate("loadStage('outline')")
            page.wait_for_function("!document.getElementById('close21').disabled")
            page.click("#close21")
            page.wait_for_selector("#dlgb #loss")
            return page.inner_text("#loss")

        def leave():
            page.keyboard.press("Escape")
            for lv in o.levels:
                o.approve(lv, False)
        assert dialog() == say("close.same") and page.is_enabled("#dlgf .main") and not page.locator("#knowloss").count()
        leave()
        _move_top(o, "N00", 0.15)  # one storey, 1 of 3 steps
        text = dialog()
        assert say("close.changed", levels="N00", n=1, all=2) in text and say("close.loss", list="N00: 1", n=1, total=3) in text
        assert page.is_enabled("#dlgf .main") and not page.locator("#knowloss").count()
        leave()
        o.undo()
        _move_top(o, "N01", 0.15)  # 2 of 3 steps: a second yes
        text = dialog()
        assert say("close.changed", levels="N01", n=1, all=2) in text and say("close.loss", list="N01: 2", n=2, total=3) in text
        assert say("close.know", n=2) in page.inner_text("#dlgf") and page.is_disabled("#dlgf .main")
        assert page.evaluate("document.activeElement.textContent") == say("cancel")
        assert page.evaluate("(() => { const f = document.getElementById('dlgf'); return f.scrollWidth <= f.clientWidth && f.getBoundingClientRect().bottom <= innerHeight; })()")
        page.check("#knowloss")
        assert page.is_enabled("#dlgf .main")
        page.uncheck("#knowloss")
        assert page.is_disabled("#dlgf .main")
        page.screenshot(path=str(tmp_path / f"close-{lang}.png"))
        leave()
        assert not board.closed() and len(r.s["steps"]) == 3
        _move_top(o, "N00", 0.15)  # every storey
        text = dialog()
        assert say("close.loss", list="N00: 1, N01: 2", n=3, total=3) in text and page.is_disabled("#dlgf .main")
        page.check("#knowloss")
        page.click("#dlgf .main")
        page.wait_for_function("document.querySelector('#dlgf .main') && document.querySelector('.job')", timeout=120_000)
        done = page.inner_text("#dlgb")
        assert board.closed() and say("job.files") in done and "--apply" in done
        for f in board.job["result"]["step_files"].values():
            assert f in done and (synthetic_ifc_project / f).is_file()
        page.screenshot(path=str(tmp_path / f"done-{lang}.png"))
        browser.close()
    srv.shutdown()
    srv.server_close()
    assert errors == []
