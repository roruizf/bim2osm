"""Close F2.2 as a user: in the rooms stage, approve the storeys, Close F2.2 (table, confirm, progress); the
page says where the F2.2 package is and gate F2.2 is approved in log/state.yaml."""

import threading
from http.server import HTTPServer

import pytest
import yaml
from fixtures.synthetic_ifc import run_to_outlines
from test_board_stages_browser import _approve_storey
from test_editor_browser import _chromium

from bim2osm.cli import main
from bim2osm.layout import Layout

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")


def _run(args):  # the commands of closing F2.1, in this process (the subprocess is tested apart)
    assert main(args) == 0, args
    return " ".join(args)


@pytest.fixture
def rooms_stage(synthetic_ifc_project):
    """F2.1 closed (outlines approved, the job of Close F2.1 done): the page opens in the rooms."""
    from bim2osm.board_server import make_handler
    from bim2osm.board_stages import Board
    from bim2osm.extract import Project

    run_to_outlines(synthetic_ifc_project)
    board = Board(Project.load(synthetic_ifc_project), run=_run)
    for lv in board.outline.levels:
        board.outline.approve(lv, True)
    board.close()
    board.thread.join(120)
    assert board.job_state()["state"] == "done"
    srv = HTTPServer(("127.0.0.1", 0), make_handler(board))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", board
    srv.shutdown()
    srv.server_close()


def test_close_f22_from_the_rooms_stage(rooms_stage, tmp_path):
    url, board = rooms_stage
    root = board.root
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "422" not in m.text and errors.append(m.text))
        page.goto(url)
        page.wait_for_function("ST && ST.stage === 'rooms' && document.querySelectorAll('.room').length > 0")
        fits = lambda: page.evaluate("document.documentElement.scrollWidth <= innerWidth && document.querySelector('header').scrollWidth <= innerWidth")
        # where Close F2.1 sits in the outlines: disabled until every storey is approved, with the reason
        assert page.locator("#close22").is_visible() and page.is_disabled("#close22") and page.locator("#close21").is_hidden()
        assert "N00, N01" in page.get_attribute("#close22", "title") and fits()
        page.wait_for_function("ST.levels.every(l => l.axes)")
        _approve_storey(page, "N00")
        assert page.is_disabled("#close22")
        _approve_storey(page, "N01")
        assert page.is_enabled("#close22") and fits()
        page.click("#stage1")  # not in the outlines
        page.wait_for_function("ST.stage === 'outline'")
        assert page.locator("#close22").is_hidden() and page.locator("#reopen21").is_visible()
        page.click("#stage2")
        page.wait_for_function("ST.stage === 'rooms'")
        page.click("#close22")
        page.wait_for_selector("#dlg:not([hidden]) table")
        table = page.inner_text("#dlgb table")
        assert "N00" in table and "N01" in table and table.count("✓") == 2
        assert "_work/compile" in page.inner_text("#dlgb") and "programme" in page.inner_text("#dlgb")
        page.screenshot(path=str(tmp_path / "close22.png"))
        page.keyboard.press("Escape")  # nothing happens until confirmed
        assert page.locator("#dlg").is_hidden() and Layout(root).revision_numbers("2.2") == []
        page.click("#close22")
        page.wait_for_selector("#dlg:not([hidden]) table")
        page.click("#dlgf .main")
        page.wait_for_selector("#pkg22", timeout=180_000)
        assert page.evaluate("document.querySelectorAll('.job .done').length") == 3
        pkg = page.inner_text("#pkg22")
        assert pkg == "F2-schema/2.2-rooms/revisions/r1" and "Phase 4" in page.inner_text("#dlgt")
        page.screenshot(path=str(tmp_path / "closed22.png"))
        page.click("#dlgf .main")
        page.wait_for_function("ST.stage === 'rooms' && document.getElementById('dlg').hidden && ST.stages.closed22", timeout=10_000)
        assert page.locator("#close22").is_visible()
        assert "closing again" in page.get_attribute("#close22", "title")
        browser.close()
    assert errors == []
    assert (root / pkg / "rooms-vs-programme.csv").exists() and (root / pkg / "feedback.yaml").exists()
    gate = yaml.safe_load((root / "log" / "state.yaml").read_text())["gates"]["F2.2"]
    assert gate["revision"] == "r1" and gate["via"].startswith("editor: Close F2.2 confirmed by the modeller")
