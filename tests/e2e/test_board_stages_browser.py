"""F2.1 and F2.2 in one page, as a user: approve the outlines, close F2.1 (table, progress, rooms), edit a room, go back,
change one storey, close again (M20b)."""

import json
import threading
from http.server import HTTPServer

import pytest
from fixtures.synthetic_ifc import run_to_outlines
from test_editor_browser import _chromium
from test_editor_layout_browser import SCREEN

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def both(synthetic_ifc_project):
    from bim2osm.board_server import make_handler
    from bim2osm.board_stages import Board
    from bim2osm.extract import Project

    run_to_outlines(synthetic_ifc_project)
    board = Board(Project.load(synthetic_ifc_project))
    srv = HTTPServer(("127.0.0.1", 0), make_handler(board))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", board
    srv.shutdown()
    srv.server_close()


def _drag(page, a, b):
    (x0, y0), (x1, y1) = page.evaluate(SCREEN, list(a)), page.evaluate(SCREEN, list(b))
    page.mouse.move(x0, y0)
    page.mouse.down()
    for i in range(1, 9):
        page.mouse.move(x0 + (x1 - x0) * i / 8, y0 + (y1 - y0) * i / 8)
    page.mouse.up()


def _approve_storey(page, lv):
    page.click(f'#tabs button:text-matches("^{lv}")')
    page.click("#approve")
    page.wait_for_function(f"ST.levels.find(l => l.name === '{lv}').approved || document.getElementById('check').classList.contains('on')")
    if not page.evaluate(f"ST.levels.find(l => l.name === '{lv}').approved"):
        page.click("#apanyway")
        page.wait_for_function(f"ST.levels.find(l => l.name === '{lv}').approved")


def _close(page):
    page.click("#close21")
    page.wait_for_selector("#dlg:not([hidden]) table")
    page.click("#dlgf .main")
    page.wait_for_function("document.querySelector('#dlgf .main') && document.querySelector('.job')", timeout=120_000)


@pytest.mark.parametrize("size", [(1366, 768), (1920, 1080)])
def test_from_the_outlines_to_the_rooms_and_back(both, size, tmp_path):
    url, board = both
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": size[0], "height": size[1]})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "422" not in m.text and errors.append(m.text))
        page.goto(url)
        page.wait_for_function("ST && document.querySelectorAll('.room').length > 0")
        fits = lambda: page.evaluate("document.documentElement.scrollWidth <= innerWidth && document.querySelector('header').scrollWidth <= innerWidth")
        assert fits() and page.is_disabled("#close21") and not page.locator('[data-act="merge"]').is_visible()
        page.click("#stage2")  # locked: the strip says why and what to do
        assert "Not approved yet: N00, N01" in page.inner_text("#lock.on") and page.evaluate("ST.stage") == "outline"
        page.screenshot(path=str(tmp_path / "stage2-locked.png"))
        page.click("#lock .main")  # Go to N00
        page.wait_for_function("ST.levels.every(l => l.axes)")  # prepared in the background
        assert page.evaluate("S.level") == "N00" and page.locator("#lock").is_hidden()
        page.click('#tabs button:text-matches("^N01")')
        top = max(p[1] for p in board.outline.envs["N01"])
        _drag(page, (8.0, top), (8.0, top + 0.5))  # snaps or not, the outline grew
        page.wait_for_function("ST.steps.length === 1")
        _approve_storey(page, "N00")
        assert page.is_disabled("#close21")
        _approve_storey(page, "N01")
        page.screenshot(path=str(tmp_path / "outline.png"))
        page.click("#close21")
        page.wait_for_selector("#dlg:not([hidden]) table")
        assert "N01" in page.inner_text("#dlgb table")
        page.screenshot(path=str(tmp_path / "close.png"))
        page.keyboard.press("Escape")
        assert page.locator("#dlg").is_hidden() and not board.closed()
        _close(page)
        page.screenshot(path=str(tmp_path / "done.png"))
        assert board.closed() and page.evaluate("document.querySelectorAll('.job .done').length") == 7
        page.click("#dlgf .main")
        page.wait_for_function("ST.stage === 'rooms' && document.querySelectorAll('.room').length >= 2")
        assert fits() and page.locator('[data-act="merge"]').is_visible() and not page.locator('[data-act="envcopy"]').is_visible()
        assert page.evaluate("S.envEdit") is False
        page.click('#tabs button:text-matches("^N00")')
        _drag(page, (11.0, 8.0), (11.4, 8.0))
        page.wait_for_function("ST.steps.length === 1")
        office = next(z["polygon"] for z in board.rooms.rooms["N00"] if z["name"] == "N00_R02")
        page.reload()  # the page opens again in the same stage
        page.wait_for_function("ST && ST.stage === 'rooms'")
        page.click("#stage1")
        page.wait_for_function("ST.stage === 'outline'")
        assert page.is_disabled("#approve") and page.locator("#reopen21").is_visible() and page.locator("#close21").is_hidden()
        # a closed stage looks closed: the strip, the tools off with the reason, a click on the plan flashes the strip
        assert "Phase 3 is closed" in page.inner_text("#lock.on")
        for sel in ('[data-act="envcopy"]', '[data-act="addvert"]', "#envlock", "#vertedit", "#freemove", "#undo"):
            assert page.is_disabled(sel), sel
        assert "Phase 3 is closed" in page.get_attribute('[data-act="envcopy"]', "title")
        assert page.is_enabled("#below") or page.is_enabled("#above")
        assert page.is_enabled("#showaxes") and page.is_enabled("#measure") and page.is_enabled("#zin")
        page.mouse.click(*page.evaluate(SCREEN, [8.0, 8.0]))
        assert page.evaluate("document.getElementById('lock').classList.contains('flash')")
        page.screenshot(path=str(tmp_path / "closed.png"))
        page.click('#tabs button:text-matches("^N01")')
        page.click("#lock .main")  # THE button that unlocks it
        page.wait_for_selector("#dlg:not([hidden]) table")
        assert "N00" in page.inner_text("#dlgb table") and "1" in page.inner_text("#dlgb table")
        assert page.is_checked('#dlgb input[value="N01"]') and not page.is_checked('#dlgb input[value="N00"]')
        page.screenshot(path=str(tmp_path / "back.png"))
        page.click("#dlgf .main")  # one action leaves the modeller editing
        page.wait_for_function("ST.stage === 'outline' && !ST.stages.closed && !cur().approved")
        page.wait_for_function("cur().axes")
        assert page.locator("#lock").is_hidden() and page.evaluate("S.level") == "N01"
        page.click('#tabs button:text-matches("^N00")')  # this one is still approved
        assert "N00 is approved" in page.inner_text("#lock.on") and page.is_disabled("#envlock")
        page.mouse.click(*page.evaluate(SCREEN, [8.0, 8.0]))
        assert page.evaluate("document.getElementById('lock').classList.contains('flash')")
        page.click('#tabs button:text-matches("^N01")')
        assert page.is_enabled("#envlock") and page.is_checked("#envlock")
        left = min(p[0] for p in board.outline.envs["N01"])
        _drag(page, (left, 8.0), (left - 0.4, 8.0))
        page.wait_for_function("ST.steps.length === 2")
        _approve_storey(page, "N01")
        page.click("#close21")
        page.wait_for_selector("#dlg:not([hidden]) table")
        page.screenshot(path=str(tmp_path / "close-again.png"))
        page.click("#dlgf .main")
        page.wait_for_function("document.querySelector('#dlgf .main') && document.querySelector('.job')", timeout=120_000)
        assert board.closed() and next(z["polygon"] for z in board.rooms.rooms["N00"] if z["name"] == "N00_R02") == office
        page.click("#dlgf .main")
        page.wait_for_function("ST.stage === 'rooms'")
        assert page.evaluate("ST.steps.length") == 1
        browser.close()
    assert errors == []
    assert len(json.loads((board.b / "board" / "session.json").read_text())["steps"]) == 1
