"""The third tab of the editor, 3D preview, as a user (M20b): only to look; a click on a room says what it is and where it is
edited; it follows the sessions; nothing is asked outside the machine."""

import json
import re
import threading
from http.server import HTTPServer

import pytest
from fixtures.synthetic_ifc import run_to_outlines
from test_editor_browser import _chromium
from test_editor_layout_browser import SCREEN

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")
SPANISH = re.compile(r"[áéíóúñ¿¡«»]|\b(planta|borde|muro|solo|piso|ver)\b", re.IGNORECASE)


def _frame(page):
    page.wait_for_function("(() => { const f = document.querySelector('#p3 iframe'); return f.contentWindow && f.contentWindow.PREVIEW "
                           "&& document.getElementById('p3w').className === ''; })()", timeout=60_000)
    return next(f for f in page.frames if "/preview" in f.url)


def _click(page, frame, js):
    """A real click on the point of the model that `js` gives."""
    x, y = frame.evaluate(f"(() => {{ const q = ({js}); return PREVIEW.proj(...q); }})()")
    box, st = page.locator("#p3 iframe").bounding_box(), frame.evaluate("(() => { const r = document.getElementById('stage').getBoundingClientRect(); return [r.x, r.y]; })()")
    page.mouse.click(box["x"] + st[0] + x, box["y"] + st[1] + y)


@pytest.mark.parametrize(("size", "lang"), [((1366, 768), "en"), ((1920, 1080), "es")])
def test_preview_as_a_user(synthetic_ifc_project, tmp_path, size, lang):
    from bim2osm.board_server import make_handler
    from bim2osm.board_stages import Board
    from bim2osm.extract import Project

    run_to_outlines(synthetic_ifc_project)
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    (synthetic_ifc_project / "project.json").write_text(json.dumps({**cfg, "ui_language": lang}))
    board = Board(Project.load(synthetic_ifc_project))
    board.worker.wait(60)
    srv = HTTPServer(("127.0.0.1", 0), make_handler(board))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    say = board.t
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": size[0], "height": size[1]})
        errors, asked = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.on("request", lambda r: asked.append(r.url))
        page.goto(url + "/#N00")
        page.wait_for_function("ST && document.querySelectorAll('.room').length > 0")
        # while F2.1 is open: the storeys and the vertical elements
        page.click("#stage3")
        f = _frame(page)
        assert f.evaluate("PREVIEW.D.kind") == "outlines" and say("p3.noRooms") in f.inner_text("#card")
        assert f.evaluate("PREVIEW.SP.length") == 4 and say("p3.only") in f.inner_text("#only")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth") and f.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not page.locator("#tools").is_visible() and not page.locator("#close21").is_visible()
        page.click("#stage1")
        assert page.locator("#tools").is_visible() and page.locator("#p3").is_hidden()
        for lv in board.outline.levels:
            board.outline.approve(lv, True)
        board.close()
        board.thread.join(120)
        page.goto(url + "/?stage=rooms#N00")
        page.wait_for_function("ST && ST.stage === 'rooms'")
        page.click("#stage3")
        f = _frame(page)
        assert f.evaluate("PREVIEW.D.kind") == "rooms" and f.evaluate("PREVIEW.SP.length") == 5
        assert f.evaluate("[...document.querySelectorAll('#mode option')].map(o => o.value).join()") == "bc,fl,ty,sk,sm"
        assert f.evaluate("PREVIEW.cats.filter(c => c.n).map(c => c.key).join()") == "Outdoors,Ground,Surface"
        for mode in ("fl", "ty", "sk", "sm", "bc"):
            f.select_option("#mode", mode)
        # See inside: explode, cut, transparency, one storey, views
        for sid, v in (("ex", 6), ("cz", 2), ("cx", 3), ("cy", 2), ("op", 50)):
            f.evaluate("([i, v]) => { const e = document.getElementById(i); e.value = v; e.oninput({target: e}); }", [sid, v])
        assert f.inner_text("#exo").startswith("6") and f.evaluate("PREVIEW.U.uHi.value.z < 100 && PREVIEW.U.uExp.value === 6")
        page.screenshot(path=str(tmp_path / f"cut-{size[0]}.png"))
        f.click("#cutreset")
        for i in range(6):
            f.click(f'#views [data-v="{i}"]')
        f.click('#views [data-v="1"]')
        page.wait_for_timeout(700)
        f.click('#sts .st[data-s="0"] b')
        page.wait_for_timeout(900)
        # a click on a room: what it is, and the way to where it is edited
        _click(page, f, "PREVIEW.inside(PREVIEW.E.find(e => PREVIEW.SP[e.sp].name === 'N00_R02' && e.t === 1))")
        page.wait_for_timeout(300)
        card = f.inner_text("#card")
        assert "N00_R02" in card and "80" in card and say("p3.show") in card and "N00" in card
        assert f.evaluate("PREVIEW.hot.size") == f.evaluate("PREVIEW.SP.find(s => s.name === 'N00_R02').els.length")
        assert not f.locator("textarea").count() and not f.locator("[data-act]").count()  # nothing to mark, approve or send
        page.screenshot(path=str(tmp_path / f"room-{size[0]}.png"))
        if lang == "en":
            assert not SPANISH.search(f.inner_text("body"))
        view = f.evaluate("PREVIEW.view()")
        f.click("#go")
        page.wait_for_function("!S.preview && ST.stage === 'rooms' && S.level === 'N00'")
        assert page.evaluate("S.sel") == ["N00_R02"]
        x, y = page.evaluate(SCREEN, [7.0, 8.0])  # centred on it
        box = page.locator("#svg").bounding_box()
        assert box["x"] < x < box["x"] + box["width"] and box["y"] < y < box["y"] + box["height"]
        # nothing changed: the same view; an edit: the preview follows, seen from the same place
        page.click("#stage3")
        assert _frame(page).evaluate("PREVIEW.view().zoom") == pytest.approx(view["zoom"])
        page.click("#stage2")
        page.evaluate("S.sel = ['N00_R02', 'N00_R03']; startMode('merge')")
        page.wait_for_function("ST.steps.length === 1")
        page.click("#stage3")
        page.wait_for_function("document.querySelector('#p3 iframe').contentWindow.PREVIEW && document.querySelector('#p3 iframe').contentWindow.PREVIEW.SP.length === 4")
        f = _frame(page)
        assert f.evaluate("PREVIEW.view().zoom") == pytest.approx(view["zoom"], rel=0.01)
        # the editor's shortcuts do nothing here
        page.keyboard.press("Control+z")
        page.wait_for_timeout(300)
        assert len(board.rooms.s["steps"]) == 1
        browser.close()
    srv.shutdown()
    srv.server_close()
    assert errors == []
    assert {u.split("/")[2] for u in asked if not u.startswith(("blob:", "data:"))} == {url.split("/")[2]}
