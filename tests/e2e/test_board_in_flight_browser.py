"""What the modeller does while an edit is on its way (the answer of the server is held here until the test lets it go): it is
done after it on the plan that comes back, or refused with a message; never on what was there before."""

import json
import threading
from contextlib import contextmanager
from http.server import HTTPServer

import pytest
from fixtures.synthetic_ifc import run_to_rooms
from test_editor_browser import _chromium
from test_editor_layout_browser import SCREEN

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")


class Held:
    """A server whose answers to the methods in `held` wait; the edit itself is done at once."""

    def __init__(self, session):
        self.s, self.gate, self.inside = session, threading.Event(), threading.Event()
        self.gate.set()
        for name in ("step", "precheck", "undo"):
            setattr(session, name, self._wrap(getattr(session, name)))

    def _wrap(self, f):
        def g(*a, **k):
            try:
                return f(*a, **k)
            finally:
                if not self.gate.is_set():
                    self.inside.set()
                    assert self.gate.wait(20)
        return g


@pytest.fixture
def opened(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session, make_handler
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    servers, errors = [], []

    @contextmanager
    def open_(stage):
        s = Session(Project.load(synthetic_ifc_project), reset=True, board_dir=tmp_path / stage, stage=stage)
        held = Held(s)
        srv = HTTPServer(("127.0.0.1", 0), make_handler(s))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        with sync_api.sync_playwright() as pw:
            exe = _chromium()
            try:
                browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
            except sync_api.Error as e:
                pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
            page = browser.new_page(viewport={"width": 1600, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{srv.server_address[1]}/#N00")
            page.wait_for_function("ST && ST.levels.every(l => l.axes) && BG.N00 && BG.N00.url")
            yield User(page, s, held)
            held.gate.set()
            browser.close()
        assert errors == []
    yield open_
    for srv in servers:
        srv.shutdown()
        srv.server_close()


class User:
    def __init__(self, page, s, held):
        self.page, self.s, self.held = page, s, held

    def at(self, p):
        return self.page.evaluate(SCREEN, list(p))

    def press(self, a):
        self.page.mouse.move(*self.at(a))
        self.page.mouse.down()

    def move(self, a, b):
        (x0, y0), (x1, y1) = self.at(a), self.at(b)
        for i in range(1, 9):
            self.page.mouse.move(x0 + (x1 - x0) * i / 8, y0 + (y1 - y0) * i / 8)
        self.page.keyboard.down("Shift")  # no snap
        self.page.mouse.move(x1, y1 + 0.5)
        self.page.mouse.move(x1, y1)

    def drop(self):
        self.page.mouse.up()
        self.page.keyboard.up("Shift")

    def drag(self, a, b):
        self.press(a)
        self.move(a, b)
        self.drop()

    @contextmanager
    def on_its_way(self, first, n=1):
        """`first` is an edit whose answer is held while the body runs; then it arrives and everything ends."""
        before = len(self.s.s["steps"])
        self.held.inside.clear()
        self.held.gate.clear()
        first()
        assert self.held.inside.wait(10)
        drawn = self.page.evaluate("ST.steps.length")
        yield
        assert self.page.evaluate("ST.steps.length") == drawn  # still the old plan
        assert abs(len(self.s.s["steps"]) - before) <= n  # and only the first edit was sent
        self.held.gate.set()
        self.settle()

    def settle(self):
        self.page.wait_for_function("!S.busy", timeout=20_000)
        self.page.wait_for_function(f"ST.steps.length === {len(self.s.s['steps'])} && !S.busy", timeout=20_000)
        self.page.wait_for_timeout(150)
        self.page.wait_for_function("!S.busy")
        assert self.page.evaluate("ST.steps.length") == len(self.s.s["steps"])

    def ops(self):
        return [op["op"] for st in self.s.s["steps"] for op in st["ops"]]

    def reset(self):
        while self.s.s["steps"]:
            self.s.undo()
        self.s.s["redo"] = []
        self.s.s["approved"] = {}
        self.page.keyboard.press("Escape")
        self.page.evaluate("post('/api/approve', {level: 'N00', approved: false})")
        self.page.wait_for_function("ST.steps.length === 0 && !S.busy")
        self.page.evaluate("S.view = {}; render(); $('toast').style.display = 'none'; $('toast').textContent = ''")

    def said(self, key):
        return self.s.t(key) in self.page.inner_text("#toast.err")


def _outline(s):
    env = s.envs["N00"]
    return max(p[1] for p in env), min(p[0] for p in env)


def test_the_outline(opened):
    with opened("outline") as u:
        page, s = u.page, u.s
        top, left = _outline(s)
        env = lambda: [tuple(p) for p in s.envs["N00"]]
        near = lambda p, q: abs(p[0] - q[0]) < 0.06 and abs(p[1] - q[1]) < 0.06

        # a vertex, and a drag of it before the page knows it
        with u.on_its_way(lambda: page.mouse.dblclick(*u.at((11.0, top)))):
            u.drag((11.0, top), (11.0, top + 1))
        assert u.ops() == ["insert_vertex", "move_vertex"] and len([p for p in env() if p[1] > top + 0.5]) == 1
        # … and one that begins before the answer and ends after it
        u.reset()
        with u.on_its_way(lambda: page.mouse.dblclick(*u.at((11.0, top)))):
            u.press((11.0, top))
            page.mouse.move(*u.at((11.0, top + 0.2)))
        u.move((11.0, top + 0.2), (11.0, top + 1))
        u.drop()
        u.settle()
        assert u.ops() == ["insert_vertex", "move_vertex"] and len([p for p in env() if p[1] > top + 0.5]) == 1
        # the edge that moved, taken where it is now
        u.reset()
        with u.on_its_way(lambda: u.drag((8.0, top), (8.0, top + 1))):
            u.drag((8.0, top + 1), (8.0, top + 1.6))
        assert u.ops() == ["move_envelope_edge"] * 2 and max(p[1] for p in env()) == pytest.approx(top + 1.6, abs=0.06)
        # the edge that moved, taken where it was: refused, nothing is panned
        u.reset()
        view = page.evaluate("S.view.N00")
        with u.on_its_way(lambda: u.drag((8.0, top), (8.0, top + 1))):
            u.drag((8.0, top), (8.0, top - 1))
        assert u.ops() == ["move_envelope_edge"] and u.said("later.gone") and page.evaluate("S.view.N00") == view
        # Delete on what the mouse is on, without moving it
        u.reset()
        with u.on_its_way(lambda: page.mouse.dblclick(*u.at((11.0, top)))):
            page.keyboard.press("Delete")
        assert u.ops() == ["insert_vertex", "delete_vertex"]
        # a double click
        u.reset()
        with u.on_its_way(lambda: u.drag((8.0, top), (8.0, top + 1))):
            page.mouse.dblclick(*u.at((11.0, top + 1)))
        assert u.ops() == ["move_envelope_edge", "insert_vertex"] and any(near(p, (11.0, top + 1)) for p in env())
        # a jog: the order and its three clicks
        u.reset()
        with u.on_its_way(lambda: u.drag((8.0, top), (8.0, top + 1))):
            page.click('[data-act="notch"]')
            for p in ((6.0, top + 1), (9.0, top + 1), (7.0, top + 1.5)):
                page.mouse.click(*u.at(p))
        assert u.ops() == ["move_envelope_edge", "envelope_notch"] and s.s["steps"][1]["ops"][0]["c"] == pytest.approx(top + 1, abs=0.06)
        # a switch counts for what comes after it
        u.reset()
        with u.on_its_way(lambda: page.mouse.dblclick(*u.at((11.0, top)))):
            u.drag((11.0, top), (11.5, top + 1))
            page.check("#freemove")
        assert any(near(p, (11.0, top + 1)) for p in env())  # it was locked then
        u.drag((11.0, top + 1), (11.6, top + 1.3))
        u.settle()
        assert any(near(p, (11.6, top + 1.3)) for p in env())
        page.uncheck("#freemove")
        # a step that is refused takes with it what was done on top
        u.reset()
        with u.on_its_way(lambda: page.evaluate("void step([{op: 'move_vertex', target: 'envelope', at: [0, 0], to: [1, 1]}], 'x')")):
            u.drag((8.0, top), (8.0, top + 1))
        assert u.ops() == [] and u.said("later.gone")
        # another storey meanwhile: it is not done there
        with u.on_its_way(lambda: u.drag((8.0, top), (8.0, top + 1))):
            u.drag((left, 8.0), (left - 0.5, 8.0))
            page.click('#tabs button:text-matches("^N01")')
        assert u.ops() == ["move_envelope_edge"] and u.said("later.gone") and s.s["steps"][0]["level"] == "N00"
        page.click('#tabs button:text-matches("^N00")')
        # only looking meanwhile is not an edit: no message
        u.reset()
        with u.on_its_way(lambda: u.drag((8.0, top), (8.0, top + 1))):
            page.mouse.move(*u.at((9.0, 9.0)))
            page.mouse.move(*u.at((10.0, 9.0)))
            page.click('#tabs button:text-matches("^N01")')
        assert not page.locator("#toast.err").is_visible()
        page.click('#tabs button:text-matches("^N00")')
        # undo twice: one after the other
        u.reset()
        for d in (0.3, 0.6):
            u.drag((8.0, top + d - 0.3), (8.0, top + d))
            u.settle()
        with u.on_its_way(lambda: page.keyboard.press("Control+z")):
            page.keyboard.press("Control+z")
        page.wait_for_function("ST.steps.length === 0")
        assert s.s["steps"] == [] and len(s.s["redo"]) == 2
        # undo with something in hand: after it is dropped
        u.drag((8.0, top), (8.0, top + 1))
        u.settle()
        u.press((left, 8.0))
        u.move((left, 8.0), (left - 0.5, 8.0))
        page.keyboard.up("Shift")
        page.keyboard.press("Control+z")
        page.wait_for_timeout(300)
        assert u.ops() == ["move_envelope_edge"] and page.evaluate("!!S.drag")
        page.mouse.up()
        page.wait_for_timeout(300)
        u.settle()
        assert u.ops() == ["move_envelope_edge"] and len(s.s["redo"]) == 1  # dropped, then undone
        assert min(p[0] for p in env()) == pytest.approx(left) and max(p[1] for p in env()) > top + 0.9
        # undo in the middle of an order: it starts again
        page.click('[data-act="notch"]')
        page.mouse.click(*u.at((6.0, max(p[1] for p in env()))))
        page.keyboard.press("Control+z")
        page.wait_for_function("ST.steps.length === 0")
        assert page.evaluate("S.mode") is None and u.said("later.mode")


def test_the_rooms(opened):
    with opened("rooms") as u:
        page, s = u.page, u.s
        x_of = lambda n="N00_R02": max(p[0] for z in s.rooms["N00"] if z["name"] == n for p in z["polygon"])
        # the edge between two rooms, taken where it is now; and where it was
        with u.on_its_way(lambda: u.drag((11.0, 8.0), (12.0, 8.0))):
            u.drag((12.0, 8.0), (12.6, 8.0))
        assert u.ops() == ["move_edge"] * 2 and x_of() == pytest.approx(12.6, abs=0.06)
        u.reset()
        view = page.evaluate("S.view.N00")
        with u.on_its_way(lambda: u.drag((11.0, 8.0), (12.0, 8.0))):
            u.drag((11.0, 8.0), (10.0, 8.0))
        assert u.ops() == ["move_edge"] and u.said("later.gone") and x_of() == pytest.approx(12.0, abs=0.06) and page.evaluate("S.view.N00") == view
        # begun before the answer, ended after it
        u.reset()
        with u.on_its_way(lambda: u.drag((11.0, 8.0), (12.0, 8.0))):
            u.press((12.0, 8.0))
            page.mouse.move(*u.at((12.2, 8.0)))
        u.move((12.2, 8.0), (12.6, 8.0))
        u.drop()
        u.settle()
        assert u.ops() == ["move_edge"] * 2 and x_of() == pytest.approx(12.6, abs=0.06)
        # a cut drawn point by point: the order (L), its clicks
        u.reset()
        ys = [p[1] for z in s.rooms["N00"] if z["name"] == "N00_R02" for p in z["polygon"]]
        with u.on_its_way(lambda: u.drag((11.0, 8.0), (12.0, 8.0))):
            page.click('[data-act="draw"]')
            page.mouse.click(*u.at((7.0, min(ys))))
            page.mouse.click(*u.at((7.0, max(ys))))
        assert u.ops() == ["move_edge", "split_path"]
        # a jog in the edge that moved
        u.reset()
        with u.on_its_way(lambda: u.drag((11.0, 8.0), (12.0, 8.0))):
            page.click('[data-act="jog"]')
            for p in ((12.0, 5.0), (12.0, 7.0), (12.4, 6.0)):
                page.mouse.click(*u.at(p))
        assert u.ops() == ["move_edge", "notch_edge"] and s.s["steps"][1]["ops"][0]["c"] == pytest.approx(12.0, abs=0.06)
        # select and merge
        u.reset()
        with u.on_its_way(lambda: u.drag((11.0, 8.0), (12.0, 8.0))):
            page.mouse.click(*u.at((6.0, 8.0)))
            page.mouse.click(*u.at((14.0, 8.0)))
            page.click('[data-act="merge"]')
        assert u.ops() == ["move_edge", "merge"]
        # the storey edited while it is reviewed to be approved: reviewed again, not approved
        u.reset()
        u.held.inside.clear()
        u.held.gate.clear()
        page.click("#approve")
        assert u.held.inside.wait(10)
        u.drag((11.0, 8.0), (12.0, 8.0))  # nothing that changes the plan is on its way: it is sent
        u.held.gate.set()
        u.settle()
        page.wait_for_function("document.getElementById('toast').classList.contains('err')")
        assert u.ops() == ["move_edge"] and not s.s["approved"].get("N00") and s.t("later.check", level="N00") in page.inner_text("#toast")
    assert json.loads(s.path.read_text())["steps"]
