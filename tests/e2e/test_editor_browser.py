"""The rooms editor driven as a user in a real browser (from a project's ui_*.js scripts), on the
synthetic IFC project. Marked slow; needs the optional e2e group (`uv sync --group e2e`) and a Playwright
Chromium (`playwright install chromium`, or any build under ~/.cache/ms-playwright or BIM2OSM_CHROMIUM)."""

import json
import os
import threading
import urllib.request
from http.server import HTTPServer
from pathlib import Path

import pytest
from fixtures.synthetic_ifc import run_to_rooms

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")


def _chromium() -> str | None:
    if os.environ.get("BIM2OSM_CHROMIUM"):
        return os.environ["BIM2OSM_CHROMIUM"]
    found = sorted(Path.home().glob(".cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/"
                                    "chrome-headless-shell"), key=lambda p: int(p.parts[-3].rsplit("-", 1)[1]))
    return str(found[-1]) if found else None


@pytest.fixture(autouse=True)
def spanish(synthetic_ifc_project):
    """These tests read the texts of the editor in Spanish (the page is in English by default)."""
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    (synthetic_ifc_project / "project.json").write_text(json.dumps({**cfg, "ui_language": "es"}))


@pytest.fixture
def editor(synthetic_ifc_project):
    from bim2osm.board_server import Session, make_handler
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    session = Session(Project.load(synthetic_ifc_project))
    srv = HTTPServer(("127.0.0.1", 0), make_handler(session))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", session
    srv.shutdown()
    srv.server_close()


def test_drag_merge_undo_review_as_a_user(editor, tmp_path):
    url, session = editor
    state = lambda: json.loads(urllib.request.urlopen(url + "/api/state").read())
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url + "/#N00")
        page.wait_for_timeout(1500)

        def screen(x, y):
            return page.evaluate("""([x, y]) => { const l = ST.levels.find(q => q.name === S.level),
                svg = document.getElementById('svg'); const P = svg.createSVGPoint();
                P.x = (x - l.dx) / l.k; P.y = -(y - l.dy) / l.k; const r = P.matrixTransform(svg.getScreenCTM());
                return [r.x, r.y]; }""", [x, y])

        rooms = {r["name"]: r for r in next(lv for lv in state()["levels"] if lv["name"] == "N00")["rooms"]}
        office, meeting = rooms["N00_R02"], rooms["N00_R03"]
        assert office["area"] == pytest.approx(80.0)
        # drag the shared edge (x 11, the office's right side) 0.4 m into the meeting room
        x0, y0 = screen(11.0, 8.0)
        x1, _ = screen(11.4, 8.0)
        page.mouse.move(x0, y0)
        page.mouse.down()
        for i in range(1, 11):
            page.mouse.move(x0 + (x1 - x0) * i / 10, y0)
        page.mouse.up()
        page.wait_for_timeout(1000)
        s1 = state()
        assert len(s1["steps"]) == 1 and s1["steps"][0]["ops"][0]["op"] in ("move_edge", "move_corner")
        after = {r["name"]: r["area"] for r in next(lv for lv in s1["levels"] if lv["name"] == "N00")["rooms"]}
        assert after["N00_R02"] > office["area"] and after["N00_R03"] < meeting["area"]
        page.screenshot(path=str(tmp_path / "after-drag.png"))
        # merge the two by clicks (shift adds) and the Fusionar button
        page.mouse.click(*screen(6.0, 8.0))
        page.keyboard.down("Shift")
        page.mouse.click(*screen(14.0, 8.0))
        page.keyboard.up("Shift")
        page.click('button[data-act="merge"]')
        page.wait_for_timeout(400)
        if page.eval_on_selector("#compose", "e => getComputedStyle(e).display !== 'none'"):
            page.click("#cok")
        page.wait_for_timeout(1000)
        s2 = state()
        assert s2["steps"][-1]["ops"][0]["op"] == "merge"
        page.click("#undo")
        page.wait_for_timeout(800)
        page.click("#undo")
        page.wait_for_timeout(800)
        assert state()["steps"] == []
        page.click("#review")
        page.wait_for_timeout(1500)
        # the review lists the wall strip the proposal gave the meeting room (leftover rule), to be checked
        assert "tomó 3.90 m² sin room" in page.inner_text("#checklist")
        page.screenshot(path=str(tmp_path / "review.png"))
        browser.close()
    assert errors == []
    assert json.loads(session.path.read_text())["steps"] == []


@pytest.fixture
def outline_editor(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session, make_handler
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    session = Session(Project.load(synthetic_ifc_project), reset=True, board_dir=tmp_path / "outline", stage="outline")
    srv = HTTPServer(("127.0.0.1", 0), make_handler(session))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", session
    srv.shutdown()
    srv.server_close()


def test_free_outline_edits_as_a_user(outline_editor):
    """F2.1 free edits with the mouse (2026-11-19): double click on an outline edge adds a vertex, dragging it
    off-axis makes slanted edges, Supr on it deletes it; the plate is labelled as the outline, not as a room."""
    url, session = outline_editor
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url + "/#N00")
        page.wait_for_timeout(1500)
        page.check("#envlock")

        def screen(x, y):
            return page.evaluate("""([x, y]) => { const l = ST.levels.find(q => q.name === S.level),
                svg = document.getElementById('svg'); const P = svg.createSVGPoint();
                P.x = (x - l.dx) / l.k; P.y = -(y - l.dy) / l.k; const r = P.matrixTransform(svg.getScreenCTM());
                return [r.x, r.y]; }""", [x, y])

        env = session.envs["N00"]
        ys = [p[1] for p in env]
        top, (xa, xb) = max(ys), (min(p[0] for p in env), max(p[0] for p in env))
        xm = round((xa + xb) / 2, 1)
        page.mouse.dblclick(*screen(xm, top))
        page.wait_for_timeout(500)
        assert any(abs(p[0] - xm) < 0.05 and abs(p[1] - top) < 1e-3 for p in session.envs["N00"])
        sx, sy = screen(xm, top)
        tx, ty = screen(xm + 0.7, top + 1.0)
        page.mouse.move(sx, sy)
        page.mouse.down()
        for i in range(1, 11):
            page.mouse.move(sx + (tx - sx) * i / 10, sy + (ty - sy) * i / 10)
        page.keyboard.down("Shift")
        page.mouse.move(tx, ty)
        page.mouse.up()
        page.keyboard.up("Shift")
        page.wait_for_timeout(500)
        moved = [p for p in session.envs["N00"] if p[1] > top + 0.5]
        assert len(moved) == 1 and abs(moved[0][0] - xm) < 0.05  # locked (default): the vertex moved only vertically
        page.check("#freemove")  # free: any direction, a gable with two slanted edges
        sx, sy = screen(*moved[0])
        tx, ty = screen(moved[0][0] + 0.7, moved[0][1])
        page.mouse.move(sx, sy)
        page.mouse.down()
        for i in range(1, 11):
            page.mouse.move(sx + (tx - sx) * i / 10, sy + (ty - sy) * i / 10)
        page.keyboard.down("Shift")
        page.mouse.move(tx, ty)
        page.mouse.up()
        page.keyboard.up("Shift")
        page.wait_for_timeout(500)
        moved = [p for p in session.envs["N00"] if p[1] > top + 0.5]
        assert len(moved) == 1 and abs(moved[0][0] - (xm + 0.7)) < 0.05
        page.mouse.move(*screen(*moved[0]))
        page.wait_for_timeout(200)
        page.keyboard.press("Delete")
        page.wait_for_timeout(500)
        assert not [p for p in session.envs["N00"] if p[1] > top + 0.5]
        assert "Contorno N00" in page.evaluate("document.getElementById('svg').textContent")
        assert [st["ops"][0]["op"] for st in session.s["steps"]] == ["insert_vertex", "move_vertex", "move_vertex", "delete_vertex"]
        browser.close()
    assert errors == []


def test_air_wall_cut_as_a_user(editor):
    """Compound room: with «corte = air wall» on, a cut drawn across the office splits it and is recorded (and drawn)
    as an air wall."""
    url, session = editor
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url + "/#N00")
        page.wait_for_timeout(1500)

        def screen(x, y):
            return page.evaluate("""([x, y]) => { const l = ST.levels.find(q => q.name === S.level),
                svg = document.getElementById('svg'); const P = svg.createSVGPoint();
                P.x = (x - l.dx) / l.k; P.y = -(y - l.dy) / l.k; const r = P.matrixTransform(svg.getScreenCTM());
                return [r.x, r.y]; }""", [x, y])

        office = next(z for z in session.rooms["N00"] if abs(z["area"] - 80.0) < 1)
        ys = [p[1] for p in office["polygon"]]
        n0 = len(session.rooms["N00"])
        page.check("#airwall")
        page.click('button[data-act="draw"]')
        page.mouse.click(*screen(7.0, min(ys)))
        page.mouse.click(*screen(7.0, max(ys)))
        page.wait_for_timeout(800)
        assert len(session.rooms["N00"]) == n0 + 1
        assert session.s["steps"][-1]["ops"][0].get("air_wall") is True
        assert page.locator("polyline.airwall").count() == 1
        browser.close()
    assert errors == []


def test_reopened_after_integration_shows_final_codes(synthetic_ifc_project, tmp_path):
    """After `board --integrate` the editor names rooms by their final code: labels, review list; a room
    reshaped since shows its session id marked as new; the review on approving does not ask an accepted observation
    again."""
    from bim2osm.board_server import Session, integrate, make_handler
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    s = Session(Project.load(synthetic_ifc_project))
    s.step("N01", [{"op": "split_path", "line": [[7.0, 3.0], [7.0, 13.0]]}], "cut")
    for lv in s.levels:
        s.approve(lv, True, [{"key": i["key"], "msg": i["en"]} for i in s.check(lv)])
    integrate(s, tmp_path / "copy")
    session = Session(Project.load(synthetic_ifc_project))  # opened again
    session.approve("N00", False)
    srv = HTTPServer(("127.0.0.1", 0), make_handler(session))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        with sync_api.sync_playwright() as pw:
            exe = _chromium()
            try:
                browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
            except sync_api.Error as e:
                pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
            page = browser.new_page(viewport={"width": 1600, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            labels = lambda: page.eval_on_selector_all("text.lbl:not(.area), text.lbl.vert",  # a vertical: one line, "1.01 12.0 m²"
                                                           "ts => ts.map(t => t.firstChild.textContent.replace(/ [\\d.]+ m²$/, ''))")
            page.goto(url + "/#N01")
            page.wait_for_function("ST && document.querySelectorAll('text.lbl').length > 0")
            assert sorted(labels()) == ["1.01", "1.02", "1.03"]
            page.goto(url + "/#N00")
            page.wait_for_function("ST && document.querySelectorAll('text.lbl').length > 0")
            page.click("#review")
            page.wait_for_function("document.getElementById('checklist').innerText.length > 0")
            text = page.inner_text("#checklist")
            assert "0.03 tomó 3.90 m²" in text and "R03" not in text and "aceptada antes" in text
            page.click("#approve")  # the one observation was accepted and did not change: approved without asking
            page.wait_for_function("ST.levels.find(l => l.name === 'N00').approved")
            assert session.s["approved"]["N00"]
            x = 6.0
            req = urllib.request.Request(url + "/api/approve", method="POST", data=json.dumps({"level": "N01", "approved": False}).encode())
            urllib.request.urlopen(req).read()
            req = urllib.request.Request(url + "/api/step", method="POST", data=json.dumps(  # a reason the page records: session id
                {"level": "N01", "ops": [], "why": "storeys of R01: N00, N01"}).encode())
            urllib.request.urlopen(req).read()
            req = urllib.request.Request(url + "/api/step", method="POST", data=json.dumps(
                {"level": "N01", "ops": [{"op": "move_edge", "room": "N01_R02b", "at": [7.0, 8.0], "axis": "x", "to": x}]}).encode())
            urllib.request.urlopen(req).read()
            page.goto(url + "/#N01")
            page.wait_for_function("ST && document.querySelectorAll('text.lbl').length > 0")
            assert sorted(labels()) == ["1.01", "R02 (nuevo)", "R02b (nuevo)"]
            history = page.inner_text("#steps")  # rendered by label: the stored reason keeps the session id
            assert "plantas de 1.01: N00, N01" in history and "borde de R02b (nuevo)" in history and "R01" not in history
            assert session.s["steps"][-2]["why"] == "storeys of R01: N00, N01"
            lines = page.evaluate("""() => { const L = {N01_R02: '1.03', N00_R03: '0.03'}, lv = ['N00', 'N01'];
                return ['move_edge N01_R02 -> 3.0', 'R02 renamed R02b2', 'N00: split R03 and N00_R03, N00_R09', 'merge N01_R07 + R07']
                  .map(l => logLine(l, 'N01', L, lv)); }""")
            assert lines == ["move_edge 1.03 -> 3.0", "1.03 renamed R02b2", "N00: split 0.03 and 0.03, N00_R09", "merge N01_R07 + R07"]
            browser.close()
        assert errors == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_approve_anyway_on_a_stale_review_reviews_again(editor):
    """Finding 38: the modeller edits the storey with the review list open; "Approve anyway" does not approve that storey,
    it says why and shows the review of the plan as it is now."""
    url, session = editor
    session.step("N01", [{"op": "split_path", "line": [[3.08, 3.0], [3.08, 13.0]]}], "a sliver")  # an observation to accept
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "409" not in m.text and errors.append(m.text))
        page.goto(url + "/#N01")
        page.wait_for_function("ST && document.querySelectorAll('.room').length > 0")
        page.click("#approve")
        page.wait_for_selector("#check.on #apanyway")
        first = page.evaluate("S.check.token")
        assert first == session.check_token()
        page.evaluate("step([{op: 'split_path', line: [[7.0, 3.0], [7.0, 13.0]]}], 'edited with the list open')")
        page.wait_for_function("ST.steps.length === 2")
        page.click("#apanyway")
        page.wait_for_function(f"S.check && S.check.token !== '{first}' && document.getElementById('check').classList.contains('on')")
        assert not session.s["approved"].get("N01") and page.evaluate("S.check.token") == session.check_token()
        assert session.t("e.stale", level="N01") in page.inner_text("#toast")
        page.click("#apanyway")  # on the fresh review: approved
        page.wait_for_function("ST.levels.find(l => l.name === 'N01').approved")
        assert session.s["approved"]["N01"] and session.s["approved_notes"]["N01"]
        # the automatic approval (nothing new to accept) sends the token too: with a stale one it reviews again
        sent = []
        page.on("request", lambda r: r.url.endswith("/api/approve") and sent.append(json.loads(r.post_data)))
        page.click('#tabs button:text-matches("^N00")')
        page.wait_for_function("S.level === 'N00'")
        page.evaluate("checked({level: 'N00', items: [], token: 'stale'}, true)")
        page.wait_for_function("ST.levels.find(l => l.name === 'N00').approved || document.getElementById('check').classList.contains('on')")
        assert sent[0]["token"] == "stale" and all(b.get("token") for b in sent)
        if session.s["approved"].get("N00"):  # the fresh review had nothing to ask: approved with its token
            assert len(sent) == 2 and sent[1]["token"] == session.check_token()
        browser.close()
    assert errors == []
