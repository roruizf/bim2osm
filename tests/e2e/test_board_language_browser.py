"""The editor page in the two languages (M23): no Spanish on the English page, in any mode; the Spanish page shows in
Spanish the reasons a session records in English."""

import json
import re
import threading
from http.server import HTTPServer

import pytest
from fixtures.synthetic_ifc import run_to_outlines, run_to_rooms
from test_editor_browser import _chromium
from test_editor_layout_browser import SCREEN

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")
ALL = """() => { const out = [document.title, document.body.innerText];
  document.querySelectorAll('[title],[placeholder],[aria-label]').forEach(e => out.push(e.title, e.placeholder || '', e.getAttribute('aria-label') || ''));
  return out.join('\\n'); }"""


def _open(pw, target):
    from bim2osm.board_server import make_handler

    srv = HTTPServer(("127.0.0.1", 0), make_handler(target))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    exe = _chromium()
    try:
        browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
    except sync_api.Error as e:
        pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
    page = browser.new_page(viewport={"width": 1366, "height": 768})
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.goto(f"http://127.0.0.1:{srv.server_address[1]}/#N00")
    page.wait_for_function("ST && document.querySelectorAll('.room').length > 0")
    return srv, page


def _project(root, lang=None):
    from bim2osm.extract import Project

    if lang:
        cfg = json.loads((root / "project.json").read_text())
        (root / "project.json").write_text(json.dumps({**cfg, "ui_language": lang}))
    return Project.load(root)


def test_the_english_page_says_nothing_in_spanish(synthetic_ifc_project):
    from bim2osm.board_stages import Board

    run_to_outlines(synthetic_ifc_project)
    spanish = re.compile(r"[áéíóúñ¿¡«»]|\b(planta|borde|contorno|sin|con|las?|los|aprobar|clic|vértice)\b", re.IGNORECASE)
    with sync_api.sync_playwright() as pw:
        board = Board(_project(synthetic_ifc_project))
        srv, page = _open(pw, board)
        seen = [page.evaluate(ALL)]

        def look():
            seen.append(page.evaluate(ALL))
        page.evaluate("document.getElementById('help').open = true")
        look()
        said = {"pegado a línea de N01 (R03) y contorno exterior": "snapped to line of N01 (R03) and exterior outline", "fusión": "merge",
                "vertical: ajuste manual": "vertical: adjusted by hand", "contorno: vértice movido": "outline: vertex moved",
                "línea completa: pegado a borde de R05": "whole line: snapped to edge of R05", "the modeller said so": "the modeller said so"}
        for old, now in said.items():  # the reasons of a session from before, shown in English
            assert page.evaluate("w => trWhy(w)", old) == now
        for act in ("merge", "notch", "addvert", "splitlift", "vertlevels", "delvert", "envcopy", "align"):
            page.evaluate("a => { window.confirm = () => false; window.prompt = m => { document.title = m; return null; }; startMode(a); }", act)
            page.wait_for_timeout(120)
            look()
            page.keyboard.press("Escape")
        v = next(z["name"] for z in board.outline.rooms["N00"] if z["fixed"])
        for act in ("delvert", "splitlift", "vertlevels"):
            page.evaluate("([a, v]) => { S.sel = [v]; startMode(a); }", [act, v])
            page.wait_for_timeout(250)
            look()
            page.keyboard.press("Escape")
        page.click("#review")
        page.wait_for_timeout(400)
        look()
        for lv in ("N00", "N01"):
            board.outline.approve(lv, True)
        page.reload()
        page.wait_for_function("ST && !document.getElementById('close21').disabled")
        page.click("#close21")
        page.wait_for_selector("#dlg:not([hidden]) table")
        look()
        page.click("#dlgf .main")
        page.wait_for_function("document.querySelector('#dlgf .main') && document.querySelector('.job')", timeout=120_000)
        look()
        page.click("#dlgf .main")
        page.wait_for_function("ST.stage === 'rooms'")
        look()
        for act in ("merge", "draw", "jog", "stack", "strips", "delete", "assign", "comment"):
            page.evaluate("a => { S.sel = []; startMode(a); }", act)
            page.wait_for_timeout(120)
            look()
            page.keyboard.press("Escape")
        page.click("#review")
        page.wait_for_timeout(400)
        look()
        page.click("#stage1")
        page.wait_for_function("ST.stage === 'outline'")
        look()
        page.click("#reopen21")
        page.wait_for_selector("#dlg:not([hidden])")
        look()
        assert page.errors == []
        srv.shutdown()
        srv.server_close()
    bad = {m.group(0): line for text in seen for line in text.splitlines() for m in [spanish.search(line)] if m}
    assert not bad
    assert any("Close phase 3" in s for s in seen) and any("What is done here" in s for s in seen)


def test_the_spanish_page_shows_in_spanish_what_the_session_records_in_english(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session

    run_to_rooms(synthetic_ifc_project)
    with sync_api.sync_playwright() as pw:
        s = Session(_project(synthetic_ifc_project, "es"), reset=True, board_dir=tmp_path / "s")
        srv, page = _open(pw, s)
        (x0, y0), (x1, _) = page.evaluate(SCREEN, [11.0, 8.0]), page.evaluate(SCREEN, [11.4, 8.0])
        page.mouse.move(x0, y0)
        page.mouse.down()
        page.keyboard.down("Shift")
        for i in range(1, 9):
            page.mouse.move(x0 + (x1 - x0) * i / 8, y0)
        page.mouse.up()
        page.keyboard.up("Shift")
        page.wait_for_function("ST.steps.length === 1")
        assert s.s["steps"][0]["why"] == "adjusted by hand" and "ajuste manual" in page.inner_text("#steps")
        assert page.evaluate("trWhy('vertical: snapped to line of N01 (R03) and exterior outline')") == "vertical: pegado a línea de N01 (R03) y contorno exterior"
        assert page.evaluate("trWhy('outline: vertex moved')") == "contorno: vértice movido"
        assert page.evaluate("trWhy('the modeller said so')") == "the modeller said so"
        assert page.evaluate("trWhy('pegado a contorno exterior')") == "pegado a contorno exterior"  # a session from before
        assert page.evaluate("trWhy('fusión')") == "fusión"
        page.fill("#why", "nota del modelador")
        page.evaluate("S.sel = ['N00_R02', 'N00_R03']; startMode('merge')")
        page.wait_for_function("ST.steps.length === 2")
        assert s.s["steps"][1]["why"] == "nota del modelador" and "Aprobar planta" in page.inner_text("footer")
        assert page.errors == []
        srv.shutdown()
        srv.server_close()
