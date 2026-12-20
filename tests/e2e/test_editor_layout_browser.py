"""The editor at the two screen sizes of the modeller, both stages (M20b): no horizontal scroll, every tool on screen
without scrolling the page, the plan larger than anything else, real drags and no console error."""

import json
import threading
import urllib.request
from http.server import HTTPServer

import pytest
from fixtures.synthetic_ifc import run_to_rooms
from test_editor_browser import _chromium

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")

SCREEN = """([x, y]) => { const l = ST.levels.find(q => q.name === S.level), svg = document.getElementById('svg');
    const P = svg.createSVGPoint(); P.x = (x - l.dx) / l.k; P.y = -(y - l.dy) / l.k;
    const r = P.matrixTransform(svg.getScreenCTM()); return [r.x, r.y]; }"""
TOOLS = {"outline": ["envcopy", "envalign", "notch", "addvert", "delvert", "align", "outdoor", "comment"],
         "rooms": ["merge", "draw", "stack", "align", "strips", "delete", "assign", "outdoor", "comment"]}
CONTROLS = ["above", "below", "showaxes", "showdims", "measure", "linemode", "envlock", "onlyhere", "airwall", "freemove",
            "vertedit", "undo", "redo", "review", "approve", "export", "zin", "zout", "zfit", "why"]


@pytest.fixture(params=["outline", "rooms"])
def editor(request, synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session, make_handler
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    session = Session(Project.load(synthetic_ifc_project), reset=True, board_dir=tmp_path / "s", stage=request.param)
    srv = HTTPServer(("127.0.0.1", 0), make_handler(session))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", session, request.param
    srv.shutdown()
    srv.server_close()


@pytest.mark.parametrize("size", [(1366, 768), (1920, 1080)])
def test_both_stages_fit_the_screen_and_take_a_drag(editor, size, tmp_path):
    url, session, stage = editor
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
        page.goto(url + "/#N00")
        page.wait_for_function("ST && document.querySelectorAll('.room').length > 0")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth && document.documentElement.scrollHeight <= innerHeight")
        box = page.locator("#svg").bounding_box()
        assert box["width"] * box["height"] > 0.62 * size[0] * size[1]
        for sel in [f'[data-act="{a}"]' for a in TOOLS[stage]] + [f"#{c}" for c in CONTROLS]:
            b = page.locator(sel).bounding_box()
            assert b and b["x"] >= 0 and b["x"] + b["width"] <= size[0] + 1 and b["y"] + b["height"] <= size[1] + 1, sel
        other = "rooms" if stage == "outline" else "outline"
        for a in set(TOOLS[other]) - set(TOOLS[stage]):
            assert not page.locator(f'[data-act="{a}"]').is_visible(), a
        # a drag: the top outline edge (F2.1), the shared edge between two rooms (F2.2)
        if stage == "outline":
            top = max(p[1] for p in session.envs["N00"])
            a, b, op = (8.0, top), (8.0, top + 0.4), "move_envelope_edge"
        else:
            a, b, op = (11.0, 8.0), (11.4, 8.0), "move_edge"
        (x0, y0), (x1, y1) = page.evaluate(SCREEN, list(a)), page.evaluate(SCREEN, list(b))
        page.mouse.move(x0, y0)
        page.mouse.down()
        for i in range(1, 9):
            page.mouse.move(x0 + (x1 - x0) * i / 8, y0 + (y1 - y0) * i / 8)
        page.mouse.up()
        page.wait_for_function("ST.steps.length === 1")
        assert session.s["steps"][0]["ops"][0]["op"] == op
        page.screenshot(path=str(tmp_path / f"{stage}-{size[0]}.png"))
        page.keyboard.press("Control+z")
        page.wait_for_function("ST.steps.length === 0")
        page.keyboard.press("m")
        assert page.is_checked("#measure")
        page.keyboard.press("Escape")
        assert not page.is_checked("#measure")
        browser.close()
    assert errors == []
    assert json.loads(urllib.request.urlopen(url + "/api/state").read())["steps"] == []
