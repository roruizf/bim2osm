"""The model check of the third tab as a user (M20b): listed when the tab opens, marked through the model, next and previous,
flying to one, what a copy says about improving it, "Show in plan" with the lines of both storeys, the room card and the way
back, the counts of the tab. Nothing is marked, approved or sent."""

import json
import re
import threading
from http.server import HTTPServer

import pytest
from fixtures.synthetic_ifc import run_to_outlines
from test_editor_browser import _chromium
from test_editor_layout_browser import SCREEN
from test_preview3d_browser import SPANISH, _click, _frame

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")


@pytest.mark.parametrize(("size", "lang"), [((1366, 768), "en"), ((1920, 1080), "es"), ((1920, 1080), "en"), ((1366, 768), "es")])
def test_model_check_as_a_user(synthetic_ifc_project, tmp_path, size, lang):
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
        errors, posts = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.on("request", lambda r: r.method == "POST" and posts.append(r.url))
        page.goto(url + "/#N00")
        page.wait_for_function("ST && document.querySelectorAll('.room').length > 0")
        assert page.inner_text("#p3n") == ""  # not computed for the label
        assert board._preview is None
        for lv in board.outline.levels:
            board.outline.approve(lv, True)
        page.evaluate("loadStage('outline')")
        page.wait_for_function("!document.getElementById('close21').disabled")
        page.click("#close21")  # not computed: nothing about it, and nothing blocked
        page.wait_for_selector("#dlgf .main")
        assert say("p3.mc.title") not in page.inner_text("#dlgb")
        page.click("#dlgf button:not(.main)")
        page.click("#stage3")
        _frame(page)
        page.click("#stage1")
        page.click("#close21")
        page.wait_for_selector("#dlgf .main")
        n = board._preview["counts"]
        assert say("p3.mc.close", **n) in page.inner_text("#dlgb")  # informs
        page.click("#dlgf .main")
        page.wait_for_selector("#dlgb ol.job li.done:nth-child(6), #dlgb ol.job li.done:last-child", timeout=120_000)
        page.wait_for_function("document.querySelectorAll('#dlgf .main').length === 1", timeout=120_000)
        page.click("#dlgf .main")
        page.wait_for_function("ST.stage === 'rooms'")
        for lv, x in (("N01", 11.3), ("N01", 10.3)):
            board.rooms.step(lv, [{"op": "split_path", "line": [[x, 3.0], [x, 13.0]]}], "lines 0.30 m from those of N00; a narrow room")
        page.goto(url + "/?stage=rooms#N00")
        page.wait_for_function("ST && ST.stage === 'rooms'")

        # the tab opens on the check: counts first, marked in the model
        page.click("#stage3")
        f = _frame(page)
        n = board._preview["counts"]
        assert page.inner_text("#p3n").strip() == "· " + say("p3.mc.tab", fix=n["fix"], better=n["better"]) and n["better"] > 2
        text = f.inner_text("#card")
        assert say("p3.mc.title") in text and say("p3.mc.fix") in text and say("p3.mc.better") in text and say("p3.only") in f.inner_text("#only")
        assert f.locator(".en").count() == f.evaluate("PREVIEW.SEQ.length") == n["fix"] + n["better"] + n["accepted"]
        assert f.evaluate("PREVIEW.marks") > 0 and f.is_checked("#mk")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth") and f.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert f.evaluate("(() => { const c = document.getElementById('card'); return c.scrollWidth <= c.clientWidth })()")
        head = page.locator("header").bounding_box()
        for b in ("#stage3", "#export"):
            if page.locator(b).is_visible():
                box = page.locator(b).bounding_box()
                assert box["x"] >= 0 and box["x"] + box["width"] <= head["width"] + 1
        page.screenshot(path=str(tmp_path / f"open-{size[0]}-{lang}.png"))
        if lang == "en":
            assert not SPANISH.search(f.inner_text("body"))
        # the switch
        f.uncheck("#mk")
        assert f.evaluate("PREVIEW.marks") == 0
        f.check("#mk")
        assert f.evaluate("PREVIEW.marks") > 0

        # next, previous: buttons and keys
        home = f.evaluate("PREVIEW.view()")
        f.click("#nx")
        assert f.evaluate("PREVIEW.cur") == f.evaluate("PREVIEW.SEQ[0].id") and f.locator(".en.on").count() == 1
        page.keyboard.press("n")
        assert f.evaluate("PREVIEW.cur") == f.evaluate("PREVIEW.SEQ[1].id")
        page.keyboard.press("p")
        page.keyboard.press("p")
        assert f.evaluate("PREVIEW.cur") == f.evaluate("PREVIEW.SEQ[PREVIEW.SEQ.length - 1].id")
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        assert f.evaluate("PREVIEW.cur") is None and f.evaluate("PREVIEW.view().zoom") == pytest.approx(home["zoom"], rel=0.01) and f.evaluate("PREVIEW.stories") is None

        # one: the strip between the two storeys
        k = f.evaluate("PREVIEW.SEQ.findIndex(x => x.kind === 'lines' && x.pairs[0].axis === 'x' && Math.abs(x.pairs[0].c[0] - 11) < .01)")
        f.click(f'.en[data-i="{k}"]')
        f.wait_for_function("!document.querySelector('.try')", timeout=30_000)
        page.wait_for_timeout(600)
        on = f.inner_text(".en.on")
        assert "N00" in on and "N01" in on and re.search(r"0[.,]30 m", on) and say("p3.mc.tried") in on and re.search(r"11[.,]300", on)
        assert f.evaluate("[...PREVIEW.stories]") == [0, 1] and f.evaluate("PREVIEW.U.uHi.value.z") < 5  # cut above the floor of N01
        at = f.evaluate("(() => { const e = PREVIEW.E[[...PREVIEW.hot][0]]; return PREVIEW.proj(...PREVIEW.inside(e)); })()")
        stage = f.evaluate("(() => { const s = document.getElementById('stage'); return [s.clientWidth, s.clientHeight]; })()")
        assert 0 < at[0] < stage[0] and 0 < at[1] < stage[1]  # it is on the screen
        page.screenshot(path=str(tmp_path / f"one-{size[0]}-{lang}.png"))
        # a room: its card, and back to the list with the entry still open
        f.click('#views [data-v="1"]')
        page.wait_for_timeout(600)
        _click(page, f, "PREVIEW.inside(PREVIEW.E.find(e => PREVIEW.SP[e.sp].name === 'N01_R02' && e.t === 1))")
        page.wait_for_timeout(300)
        assert "N01_R02" in f.inner_text("#card h3") and not f.locator(".mch").count()
        f.click("#bk")
        assert f.locator(".en.on").count() == 1 and f.evaluate("PREVIEW.hot.size") == f.evaluate(f"PREVIEW.SEQ[{k}].els.length")

        # show in plan: the storey, the place, the lines of the other storey
        f.click(".en.on [data-plan]")
        page.wait_for_function("!S.preview && ST.stage === 'rooms' && S.level === 'N01'")
        assert page.evaluate("[S.show.below, S.show.above]") == [True, False] and page.locator(".ovl.below").count() and page.locator("circle.mark").count() == 1
        x, y = page.evaluate(SCREEN, [11.15, 8.0])
        box = page.locator("#svg").bounding_box()
        assert box["x"] < x < box["x"] + box["width"] and box["y"] < y < box["y"] + box["height"]
        assert page.inner_text("#p3n") != ""  # nothing was edited: still what was computed
        page.screenshot(path=str(tmp_path / f"plan-{size[0]}-{lang}.png"))
        assert not posts or all(u.endswith("/api/close") for u in posts)  # nothing was sent by looking
        # an edit: the counts are old, they go; opening the tab counts again
        page.keyboard.press("Escape")
        assert page.locator("circle.mark").count() == 0
        page.evaluate("step([{op: 'move_line', at: [11.3, 8.0], axis: 'x', to: 11.0}], 'as proposed')")
        page.wait_for_function("document.getElementById('p3n').textContent === ''")
        page.click("#stage3")
        page.wait_for_function("document.getElementById('p3n').textContent !== ''", timeout=30_000)
        page.wait_for_function("document.querySelector('#p3 iframe').contentWindow.PREVIEW && document.getElementById('p3w').className === ''")
        f = _frame(page)
        assert not f.evaluate("PREVIEW.SEQ.filter(x => x.kind === 'lines' && x.pairs[0].axis === 'x' && Math.abs(x.pairs[0].c[1] - 11.3) < .01).length")
        assert not f.locator("textarea").count() and not f.locator("[data-act]").count()
        browser.close()
    srv.shutdown()
    srv.server_close()
    assert errors == []


@pytest.mark.parametrize("lang", ["en", "es"])
def test_cut_floors_are_only_information(synthetic_ifc_project, tmp_path, lang):
    """Their own last group: not in the counts, no mark in the scene until it is opened, nothing to improve."""
    from fixtures.synthetic_ifc import run_to_rooms

    from bim2osm.board_server import make_handler
    from bim2osm.board_stages import Board
    from bim2osm.extract import Project

    run_to_outlines(synthetic_ifc_project)
    run_to_rooms(synthetic_ifc_project)
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    (synthetic_ifc_project / "project.json").write_text(json.dumps({**cfg, "ui_language": lang}))
    board = Board(Project.load(synthetic_ifc_project))
    for lv in board.outline.levels:
        board.outline.approve(lv, True)
    if not board.closed():
        board.close()
        board.thread.join(120)
    for x in (5.0, 7.0, 9.0):
        board.rooms.step("N01", [{"op": "split_path", "line": [[x, 3.0], [x, 13.0]]}], "lines")
        board.rooms.step("N00", [{"op": "split_path", "line": [[3.0, x], [11.0, x]]}], "lines the other way")
    board.worker and board.worker.wait(60)
    srv = HTTPServer(("127.0.0.1", 0), make_handler(board))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    say = board.t
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        errors, asked = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("request", lambda r: asked.append(r.url))
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/?stage=rooms#N01")
        page.wait_for_function("ST && ST.stage === 'rooms' && document.querySelectorAll('.room').length > 0")
        page.click("#stage3")
        f = _frame(page)
        n = board._preview["counts"]
        assert n["info"] == 1 and page.inner_text("#p3n").strip() == "· " + say("p3.mc.tab", fix=n["fix"], better=n["better"])
        assert f.evaluate("PREVIEW.SEQ.map(x => x.group).indexOf('info')") == f.evaluate("PREVIEW.SEQ.length") - 1 == n["fix"] + n["better"] + n["accepted"]
        assert f.inner_text("#info span") == say("p3.mc.info") and f.inner_text("#info .n") == "1"
        assert f.evaluate("document.getElementById('info').compareDocumentPosition([...document.querySelectorAll('.en')].pop())") == 4  # the last one
        last = f.locator(".en").last
        assert not last.locator(".g7").count()
        marks = f.evaluate("PREVIEW.marks")
        assert (marks > 0) == (n["fix"] + n["better"] > 0)
        page.keyboard.press("p")  # Previous from none: the last one
        page.wait_for_timeout(600)
        on = f.inner_text(".en.on")
        assert say("p3.mc.w.cuts") in on and say("p3.mc.how") not in on and say("p3.mc.trying") not in on and say("p3.show") in on
        assert f.evaluate("PREVIEW.hot.size") == f.evaluate("PREVIEW.SEQ.at(-1).els.length") and not [u for u in asked if "/api/improve" in u and "id=-1" not in u]
        assert f.evaluate("getComputedStyle(document.querySelector('.en.on > i')).backgroundColor") == "rgb(139, 151, 158)"
        page.screenshot(path=str(tmp_path / f"info-{lang}.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        assert f.evaluate("PREVIEW.marks") == marks and f.evaluate("PREVIEW.hot.size") == 0
        browser.close()
    srv.shutdown()
    srv.server_close()
    assert errors == []
