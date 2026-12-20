"""The new orders of the editor as a user: split lift from stair, storeys of a vertical, jog in an edge (M20b)."""

import threading
from http.server import HTTPServer

import pytest
from fixtures.synthetic_ifc import run_to_rooms
from test_editor_browser import _chromium
from test_editor_layout_browser import SCREEN

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def page_of(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session, make_handler
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    open_ = []

    def start(pw, stage):
        session = Session(Project.load(synthetic_ifc_project), reset=True, board_dir=tmp_path / stage, stage=stage)
        srv = HTTPServer(("127.0.0.1", 0), make_handler(session))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "422" not in m.text and errors.append(m.text))
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/#N00")
        page.wait_for_function("ST && document.querySelectorAll('.room').length > 0")
        open_.append((srv, browser))
        return page, session, errors, lambda x, y: page.mouse.click(*page.evaluate(SCREEN, [x, y]))

    yield start
    for srv, _ in open_:
        srv.shutdown()
        srv.server_close()


def _verticals(s, lv):
    return [z for z in s.rooms[lv] if z["fixed"]]


def test_split_the_lift_and_choose_the_storeys_of_a_vertical(page_of):
    with sync_api.sync_playwright() as pw:
        page, s, errors, click = page_of(pw, "outline")
        v = _verticals(s, "N00")[0]
        x0, y0 = min(p[0] for p in v["polygon"]), min(p[1] for p in v["polygon"])
        page.click('[data-act="splitlift"]')  # nothing selected
        page.wait_for_selector("#toast.err")
        click(x0 + 1.5, y0 + 6)
        assert page.evaluate("S.sel") == [v["name"]]
        page.click('[data-act="splitlift"]')
        page.wait_for_selector("#compose.on")
        click(x0, y0)
        page.mouse.move(*page.evaluate(SCREEN, [x0 + 1, y0 + 1]))
        click(x0 + 1.6, y0 + 1.8)
        page.wait_for_selector('#cbody input[name="stk"]')
        assert page.locator('#cbody input[name="stk"]:checked').count() == 2
        page.uncheck('#cbody input[value="N01"]')
        page.click("#cok")
        page.wait_for_function("ST.steps.length === 1")
        op = s.s["steps"][0]["ops"][0]
        assert op["op"] == "add_vertical" and op["inside"] and op["levels"] == ["N00"]
        lift = next(z for z in _verticals(s, "N00") if z["area"] < 4)
        # the same lift, copied on the other storey
        page.click('#tabs button:text-matches("^N01")')
        click(x0 + 1.5, y0 + 6)
        page.click('[data-act="splitlift"]')
        page.click("#cbody [data-from]")
        page.wait_for_selector('#cbody input[name="stk"]')
        assert page.locator('#cbody input[name="stk"]').count() == 1  # N00 has it already
        page.click("#cok")
        page.wait_for_function("ST.steps.length === 2")
        assert next(z["polygon"] for z in _verticals(s, "N01") if z["area"] < 4) == lift["polygon"]
        assert sorted(z["polygon"] for z in _verticals(s, "N00")) == sorted(z["polygon"] for z in _verticals(s, "N01"))
        # the lift does not serve N00 after all
        click(x0 + 0.8, y0 + 0.9)
        page.click('[data-act="vertlevels"]')
        page.wait_for_selector('#cbody input[name="stk"]')
        assert page.locator('#cbody input[name="stk"]:checked').count() == 2
        page.uncheck('#cbody input[value="N00"]')
        page.click("#cok")
        page.wait_for_function("ST.steps.length === 3")
        assert len(_verticals(s, "N00")) == 1 and len(_verticals(s, "N01")) == 2
        click(x0 + 0.8, y0 + 0.9)
        page.click('[data-act="vertlevels"]')
        page.check('#cbody input[value="N00"]')
        page.click("#cok")
        page.wait_for_function("ST.steps.length === 4")
        assert s.s["steps"][3]["ops"][0]["op"] == "add_vertical" and len(_verticals(s, "N00")) == 2
        for n in (3, 2, 1, 0):
            page.keyboard.press("Control+z")
            page.wait_for_function(f"ST.steps.length === {n}")
        assert len(_verticals(s, "N00")) == 1
    assert errors == []


def test_jog_in_an_edge_between_two_rooms(page_of):
    with sync_api.sync_playwright() as pw:
        page, s, errors, click = page_of(pw, "rooms")
        page.click('[data-act="jog"]')
        click(11.0, 5.0)
        click(11.0, 7.0)
        page.mouse.move(*page.evaluate(SCREEN, [11.2, 6.0]))
        page.keyboard.down("Shift")
        click(11.4, 6.0)
        page.keyboard.up("Shift")
        page.wait_for_function("ST.steps.length === 1")
        op = s.s["steps"][0]["ops"][0]
        assert op["op"] == "notch_edge" and op["axis"] == "x" and op["c"] == 11.0 and abs(op["to"] - 11.4) < 0.1
        a = {z["name"]: z["area"] for z in s.rooms["N00"]}
        assert a["N00_R02"] > 80 and not [z for z in s.rooms["N00"] if z.get("void")]
        page.keyboard.press("Control+z")
        page.wait_for_function("ST.steps.length === 0")
        page.click('[data-act="jog"]')  # the outline is not jogged here
        click(8.0, 13.0)
        page.wait_for_selector("#toast.err")
        page.keyboard.press("Escape")
        assert page.evaluate("S.mode") is None and s.s["steps"] == []
    assert errors == []
