"""The review page of F1.1 driven as the modeller in a real browser: the feedback of the old and the new page is
byte-identical for the same answers (but for the question items, no longer preselected); the decisions on rooms (change type, same volume, not a room, it is a room, a
room is missing) are recorded, undone and kept across a reload; coordinates in the model frame; pages of the other
gates; two languages and two window sizes (skipped without Playwright)."""

import json
import os
import re
from pathlib import Path

import pytest
import yaml
from old_review_page import old_review_page
from test_review_page import DATA

from bim2osm import review_page

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")

SIZES = [(1366, 768), (1920, 1080)]


@pytest.fixture(scope="module")
def browser():
    exe = os.environ.get("BIM2OSM_CHROMIUM")
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        yield b
        b.close()


class Page:
    """A page opened as a user, with what must never happen collected: script errors and network requests."""

    def __init__(self, browser, path, size=(1400, 900)):
        self.ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, accept_downloads=True)
        self.pg, self.errors, self.net = self.ctx.new_page(), [], []
        self.pg.on("pageerror", lambda e: self.errors.append(str(e)))
        self.pg.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        self.pg.on("request", lambda r: self.net.append(r.url) if r.url.split(":")[0] not in ("file", "data", "blob") else None)
        self.pg.add_init_script("delete window.showSaveFilePicker")
        self.pg.goto(Path(path).as_uri())

    def step(self, s):
        self.pg.click(f'button.st[data-s="{s}"]')

    def export(self) -> str:
        with self.pg.expect_download() as dl:
            self.pg.click("header button.export")
        return Path(dl.value.path()).read_text(encoding="utf-8")

    def items(self) -> list[dict]:
        return yaml.safe_load(self.export())["items"]

    def spot(self, sel) -> tuple[float, float]:
        """A point of the element where a click really hits it (not a label or another shape over it)."""
        return tuple(self.pg.evaluate("""s=>{const e=document.querySelector(s),r=e.getBoundingClientRect();
            for(let i=1;i<40;i++)for(let j=1;j<40;j++){const x=r.left+r.width*i/40,y=r.top+r.height*j/40,h=document.elementFromPoint(x,y);
            if(h===e||(h&&e.contains(h)))return[x,y]}throw Error('covered: '+s)}""", sel))

    def click(self, sel, key=None):
        if key:
            self.pg.keyboard.down(key)
        self.pg.mouse.click(*self.spot(sel))
        if key:
            self.pg.keyboard.up(key)

    def room(self, rid, key=None):
        self.click(f'svg.plan.on .rm[data-id="{rid}"]', key)

    def reload(self):
        self.pg.wait_for_timeout(400)  # Chromium stores localStorage in the background: a reload in the same instant may miss it
        self.pg.reload()
        self.step("s1")

    def close(self):
        assert self.errors == [] and self.net == []
        self.ctx.close()


# ------------------------------------------------------------------------------------------------ parity of the YAML

RICH = {**DATA,
        "items": [{**DATA["items"][0], "id": f"R-N00-0{i}", "name": f"Room {i}", "review": i == 2, "check": ""} for i in range(1, 5)],
        "types": [DATA["types"][0], {**DATA["types"][0], "type": "Storage \"x\""}],
        "questions": [*DATA["questions"], {"id": "Q-02", "title": "And?", "options": [{"key": "A"}, {"key": "B"}], "recommended": "B"},
                      {"id": "Q-03", "title": "No options"}],
        "registers": [*DATA["registers"], {"id": "C-01", "kind": "carried", "text": "t"}]}
SCRIPTS = {
    "nothing": [],
    "rooms": [("select", 'select[data-room="R-N00-01"]', "change"), ("fill", 'input[data-c="R-N00-01"]', 'move "it": 1 ñ\\'),
              ("select", 'select[data-room="R-N00-02"]', "reject"), ("fill", 'input[data-c="R-N00-03"]', "only a comment")],
    "everything": [("select", 'select[data-room="R-N00-04"]', "change"), ("step", "s2"), ("fill", "input[data-type='Office']", "ok"),
                   ("fill", "input[data-type='Storage \"x\"']", "merge with Office"), ("step", "s3"),
                   ("check", 'input[name="Q-01"][value="B"]'), ("fill", 'input[data-q="Q-01"]', "because"),
                   ("fill", 'input[data-q="Q-02"]', "fine"), ("step", "s4"), ("fill", 'input[data-h="C-01"]', "later"),
                   ("fill", 'input[data-h="H-01"]', "no: 2 m"), ("step", "s5"), ("fill", "#general", "All good, see # 3")]}


def _without_questions(text: str) -> str:
    """The feedback with the question items left out: the old page preselected the recommended option and always
    exported an answer, the new one exports only what the modeller chose (finding 13 of Phase C)."""
    out = re.sub(r"  - id: Q-\d+\n(?:    .*\n)*", "", text)
    return re.sub(r"items:\n(?=$|\S)", "items:\n  []\n", out)


# question items of the new page per script: an answer only where an option was chosen, a typed comment alone
QUESTIONS = {"nothing": [], "rooms": [],
             "everything": [{"id": "Q-01", "action": "answer", "choice": "B", "text": "because"},
                            {"id": "Q-02", "action": "comment", "text": "fine"}]}


def _answer(p: Page, script):
    p.step("s1")
    for what, sel, *value in script:
        if what == "step":
            p.step(sel)
        elif what == "select":
            p.pg.select_option(sel, *value)
        elif what == "check":
            p.pg.check(sel)
        else:
            p.pg.fill(sel, *value)


@pytest.mark.parametrize("name", SCRIPTS)
@pytest.mark.parametrize("data", [DATA, RICH], ids=["data", "rich"])
def test_same_answers_same_yaml_as_the_old_page(browser, tmp_path, name, data):
    old = old_review_page()
    if old is None:
        pytest.skip("the old page is not in the git history here")
    script = [s for s in SCRIPTS[name] if data is RICH or s[0] == "step" or re.search(r"R-N00-01|Office|Q-01|H-01|general", s[1])]
    out = {}
    for who, write in (("old", lambda f: old.write(f, data)), ("new", lambda f: review_page.write(f, data)),
                       ("es", lambda f: review_page.write(f, {**data, "lang": "es"}))):
        p = Page(browser, write(tmp_path / f"{who}.html"))
        _answer(p, script)
        out[who] = p.export()
        p.reload()  # the marks are kept
        assert p.export() == out[who]
        p.close()
    assert out["es"] == out["new"]
    assert _without_questions(out["new"]) == _without_questions(out["old"])
    want = [q for q in QUESTIONS[name] if data is RICH or q["id"] == "Q-01"]
    got = [i for i in yaml.safe_load(out["new"])["items"] or [] if str(i.get("id", "")).startswith("Q-")]
    assert got == want


# ------------------------------------------------------------------------------------------------ the F1.1 page

@pytest.fixture
def f11(synthetic_ifc_project):
    """The F1.1 page of the synthetic IFC, written by `programme` (with its excluded spaces and a question)."""
    from bim2osm import ifcplan
    from bim2osm.extract import Project
    from bim2osm.programme import write

    root = synthetic_ifc_project
    cfg = json.loads((root / "project.json").read_text())
    cfg["programme"] = {"types": {"OFFICE": "Enclosed office", "MEETING": "Meeting room", "STAIRCASE": "Stair", "OPEN OFFICE": "Open office"},
                        "definitions": {"Enclosed office": "Closed office.", "Meeting room": "Meetings."},
                        "exclude_reasons": [{"match": r"\| GFA \|", "reason": "Area object {name} ({area:.0f} m²)"},
                                            {"match": "^TSTO", "reason": "Tenant zone"}]}
    (root / "project.json").write_text(json.dumps(cfg))
    notes = root / "method" / "F1" / "notes.yaml"
    notes.parent.mkdir(parents=True)
    notes.write_text(yaml.safe_dump({"review": {"by_long_name": {"OFFICE": "look at it"}}, "registers": {"questions": [
        {"id": "Q-01", "title": "Which?", "options": [{"key": "A"}, {"key": "B"}], "recommended": "A"}]}}))
    ifcplan.build(Project.load(root))
    res = write(Project.load(root), images=False)
    return root, res, root / "method" / "F1" / "r1" / "review.html"


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("lang", ["en", "es"])
def test_plan_tools_and_layout(f11, browser, tmp_path, size, lang):
    root, _, path = f11
    if lang != "en":
        from bim2osm.extract import Project
        from bim2osm.programme import write

        cfg = json.loads((root / "project.json").read_text())
        (root / "project.json").write_text(json.dumps({**cfg, "ui_language": lang}))
        path = write(Project.load(root), images=False)["out"] / "review.html"
    p = Page(browser, path, size)
    pg = p.pg
    for s in pg.eval_on_selector_all(".st", "b=>b.map(x=>x.dataset.s)"):
        p.step(s)
        assert pg.evaluate("document.documentElement.scrollWidth") == size[0], s
        assert pg.evaluate("[...document.querySelectorAll('section.on,section.on .top,.side')].every(e=>e.scrollWidth<=e.clientWidth)"), s
        assert pg.locator("header .export").is_visible()
    p.step("s1")
    stage = pg.locator(".stage").bounding_box()
    assert stage["width"] * stage["height"] > 0.55 * size[0] * size[1]  # the plan is the protagonist
    # drawing under the rooms; north, 10 m, labels, red dashes of the room to check
    order = pg.eval_on_selector("svg.plan.on", "s=>[...s.children].map(c=>c.getAttribute('class'))")
    assert order.index("bg") < order.index("rooms") < order.index("lab")
    svg = pg.eval_on_selector("svg.plan.on", "s=>s.textContent")
    assert "10 m" in svg and "N" in svg and "Meeting room" in svg and "!" in svg
    assert pg.eval_on_selector("svg.plan.on .rm.rv", "e=>e.getAttribute('stroke-dasharray')")
    # storeys
    tabs = pg.locator(".lv")
    assert tabs.count() == 2 and "3" in tabs.nth(0).inner_text()
    tabs.nth(1).click()
    assert pg.locator("svg.plan.on").get_attribute("data-l") == "N01" and pg.locator(".it:visible").count() == 2
    tabs.nth(0).click()
    # fill opacity, 0 included, kept across a reload
    op = "document.querySelector('svg.plan.on .rm').computedStyleMap().get('fill-opacity').value"
    assert pg.evaluate(op) == pytest.approx(0.55)
    pg.locator("#fill").focus()
    pg.keyboard.press("Home")
    assert pg.evaluate(op) == 0
    p.room("R-N00-03")  # a room without fill is still clickable
    assert pg.locator("#card h3").is_visible()
    p.reload()
    assert pg.evaluate(op) == 0
    # zoom at the cursor, pan, double click = fit, Fit
    vb = lambda: [float(x) for x in pg.locator("svg.plan.on").get_attribute("viewBox").split()]
    fit = vb()
    x, y = p.spot('svg.plan.on .rm[data-id="R-N00-03"]')
    pg.mouse.move(x, y)
    pg.mouse.wheel(0, -100)
    pg.wait_for_function(f"document.querySelector('svg.plan.on').getAttribute('viewBox').split(' ')[2]<{fit[2] - 1}")
    zoomed = vb()
    assert pg.evaluate("([x,y])=>document.elementFromPoint(x,y).dataset.id", [x, y]) == "R-N00-03"
    pg.mouse.down()
    pg.mouse.move(x + 60, y + 20, steps=4)
    pg.mouse.up()
    assert vb()[0] < zoomed[0] and pg.locator("#card").is_hidden()  # a drag is not a click
    pg.click("#fit")
    assert vb() == fit
    pg.mouse.move(x, y)
    pg.mouse.wheel(0, -100)
    pg.mouse.dblclick(stage["x"] + 5, stage["y"] + stage["height"] - 5)
    assert vb() == fit
    # plan -> list and card; close; filters
    p.room("R-N00-02")
    pg.wait_for_function("(()=>{const i=document.querySelector('.it.sel').getBoundingClientRect(),l=document.querySelector('.list')"
                         ".getBoundingClientRect();return i.top>=l.top-1&&i.bottom<=l.bottom+1})()")
    card = pg.locator("#card").inner_text()
    assert "look at it" in card and "Enclosed office" in card and "Closed office." in card and "R-N00-02" in card
    pg.click("#card .x")
    assert pg.locator("#card").is_hidden() and pg.locator(".rm.sel,.it.sel").count() == 0
    pg.locator('.it[data-id="R-N00-03"] .m').click()
    assert pg.locator('svg.plan.on .rm.sel[data-id="R-N00-03"]').count() == 1
    pg.check("#fr")
    assert pg.locator(".it:visible").count() == 1 and pg.locator("#cnt").inner_text() == "1 rooms"
    p.room("R-N00-03")  # hidden by the filter: the filter opens
    assert not pg.is_checked("#fr") and pg.locator(".it:visible").count() == 3
    pg.select_option("#ft", "Stair")
    assert pg.locator(".it:visible").count() == 1
    p.close()


def test_change_type_of_one_and_of_several_rooms(f11, browser):
    p = Page(browser, f11[2])
    pg = p.pg
    p.step("s1")
    p.room("R-N00-03")
    pg.click('[data-f="type"]')
    assert pg.is_disabled("#card .go")
    pg.select_option("#card .tp", "Enclosed office")
    pg.click("#card .go")
    # several: Ctrl and Shift click on the plan, then a checkbox and Ctrl click in the list
    p.room("R-N00-02")
    p.room("R-N00-01", "Control")
    assert pg.locator("#card h3").inner_text() == "2 rooms selected"
    p.room("R-N00-01", "Shift")
    assert pg.locator(".rm.sel").count() == 1
    pg.check('.pk[data-p="R-N00-01"]')
    pg.locator('.it[data-id="R-N00-03"] .m').click(modifiers=["Control"])
    assert pg.locator("svg.plan.on .rm.sel").count() == 3
    pg.locator('.it[data-id="R-N00-03"] .m').click(modifiers=["Control"])
    pg.click('[data-f="type"]')
    pg.select_option("#card .tp", "+")
    pg.fill("#card .tn", 'Archive "old"')
    pg.fill("#card .td", "Files, occasional access.")
    pg.click("#card .go")
    new = {"action": "change_type", "type": 'Archive "old"', "definition": "Files, occasional access."}
    want = [{"id": "R-N00-03", "action": "change_type", "type": "Enclosed office"}, {"id": "R-N00-02", **new}, {"id": "R-N00-01", **new}]
    assert p.items() == want
    assert "Archive" in pg.locator('.it[data-id="R-N00-01"] .tag').inner_text()
    # plain marks stay as they are, next to the decisions
    pg.select_option('select[data-room="R-N00-02"]', "change")
    pg.fill('input[data-c="R-N00-02"]', "and the door")
    assert p.items() == [{"id": "R-N00-02", "action": "change", "text": "and the door"}, *want]
    p.reload()
    assert len(p.items()) == 4
    # the new type can be given to another room; a second decision on a room replaces the first
    pg.click(".lv >> nth=1")
    p.room("R-N01-02")
    pg.click('[data-f="type"]')
    pg.select_option("#card .tp", 'Archive "old"')
    pg.click("#card .go")
    pg.click('[data-f="type"]')
    pg.select_option("#card .tp", "Meeting room")
    pg.click("#card .go")
    assert [i["type"] for i in p.items() if i["id"] == "R-N01-02"] == ["Meeting room"]
    p.close()


def test_same_volume_and_not_a_room(f11, browser):
    p = Page(browser, f11[2])
    pg = p.pg
    p.step("s1")
    p.room("R-N00-03")
    assert pg.locator('[data-f="same"]').count() == 0  # one room is not a group
    p.room("R-N00-02", "Control")
    pg.click('[data-f="same"]')
    assert "separated by walls is not decided here: it is recorded and carried to F2.2" in pg.locator("#card").inner_text()
    pg.fill("#card .tt", "open to each other")
    pg.click("#card .go")
    rec = {"action": "same_volume", "level": "N00", "rooms": ["R-N00-02", "R-N00-03"], "text": "open to each other"}
    assert p.items() == [rec]
    # a group that shares a room is the same volume
    p.room("R-N00-01")
    p.room("R-N00-02", "Control")
    pg.click('[data-f="same"]')
    pg.click("#card .go")
    assert p.items() == [{**rec, "rooms": ["R-N00-01", "R-N00-02", "R-N00-03"]}]
    # not a room: needs a reason, and takes the room out of the group
    p.room("R-N00-01")
    pg.click('[data-f="not"]')
    assert pg.is_disabled("#card .go")
    pg.fill("#card .tt", "it is a shaft")
    pg.keyboard.press("Enter")
    assert p.items() == [rec, {"id": "R-N00-01", "action": "not_a_room", "reason": "it is a shaft"}]
    p.close()


def test_excluded_space_is_a_room(f11, browser):
    _, res, path = f11
    p = Page(browser, path)
    pg = p.pg
    p.step("s1")
    assert pg.locator(".exc:visible").count() == 0 and pg.locator('.tabs [data-p="exc"]').is_hidden()  # off by default
    pg.check("#exb")
    here = [e for e in res["excluded"] if e["level"] == "N00"]
    assert pg.locator("svg.plan.on .ex").count() == len(here) and pg.locator(".xi").count() == len(here)
    assert pg.locator("#exl .grp").all_inner_texts() and "Tenant zone (1)" in pg.locator("#exl").inner_text()
    ts = next(e for e in here if e["name"].startswith("TSTO"))
    assert "Tenant zone" in pg.eval_on_selector(f'.ex[data-x="{ts["guid"]}"] title', "e=>e.textContent")
    p.room("R-N00-03")  # the rooms are still clickable under the outlines
    assert pg.locator("#card h3").inner_text() == next(r["display_name"] for r in res["rows"] if r["id"] == "R-N00-03")
    pg.click('.tabs [data-p="exc"]')
    pg.locator(f'.xi[data-x="{ts["guid"]}"]').click()
    assert "Tenant zone" in pg.locator("#card").inner_text()
    pg.click('[data-f="is"]')
    pg.select_option("#card .tp", "Open office")
    pg.fill("#card .tt", "Studio")
    pg.click("#card .go")
    assert p.items() == [{"id": ts["guid"], "action": "is_a_room", "level": "N00", "type": "Open office", "name": "Studio"}]
    pg.uncheck("#exb")
    assert pg.locator(".exc:visible").count() == 0 and pg.locator("#card").is_hidden()
    p.reload()
    pg.click('.tabs [data-p="dec"]')
    pg.click("#dec .de span")  # from the list of decisions: the space is shown again on the plan
    assert pg.is_checked("#exb") and "Tenant zone" in pg.locator("#card").inner_text()
    pg.click("#dec .un")
    assert p.items() == []  # no question answered: nothing for it
    p.close()


def test_missing_room_in_the_model_frame(f11, browser):
    """The conversion, proved with known rooms: a click in the middle of a room of the page gives the middle of its
    polygon in spaces.json, on two storeys and after a zoom."""
    from bim2osm.layout import work_dir

    root, res, path = f11
    spaces = {s["guid"]: s for s in json.loads((work_dir(root) / "A" / "ifcplan" / "spaces.json").read_text())}
    p = Page(browser, path, (1920, 1080))
    pg = p.pg
    p.step("s1")
    done = []
    for rid, level, zoom in (("R-N00-02", "N00", 0), ("R-N00-03", "N00", 3), ("R-N01-02", "N01", 0)):
        pg.click(f'.lv[data-l="{level}"]')
        box = pg.locator(f'svg.plan.on .rm[data-id="{rid}"]').bounding_box()
        for _ in range(zoom):
            pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            pg.mouse.wheel(0, -100)
            pg.wait_for_timeout(50)
        b = pg.eval_on_selector(f'svg.plan.on .rm[data-id="{rid}"]', "e=>{const b=e.getBBox(),m=e.getScreenCTM(),f=(x,y)=>"
                                "new DOMPoint(x,y).matrixTransform(m),c=f(b.x+b.width/2,b.y+b.height/2);return[c.x,c.y,m.a]}")
        pg.click("#miss")
        assert pg.locator(".msg").is_visible()
        pg.mouse.click(b[0], b[1])
        assert pg.locator(".msg").is_hidden()  # one click, one marker
        poly = spaces[next(r["_guid"] for r in res["rows"] if r["id"] == rid)]["polygon"]
        xs, ys = [c[0] for c in poly], [c[1] for c in poly]
        done.append((level, [(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2], 0.0254 / 72 * 100 / b[2]))
    items = p.items()
    assert [i["id"] for i in items] == ["NEW-N00-1", "NEW-N00-2", "NEW-N01-1"]
    for it, (level, at, m_per_px) in zip(items, done, strict=True):
        assert it["action"] == "missing_room" and it["level"] == level
        assert it["at"] == pytest.approx(at, abs=m_per_px + 0.006), it["id"]  # one pixel
    # type and note; move it; keep after a reload; remove it; the numbers of the others do not move
    pg.click('.lv[data-l="N00"]')
    p.click('.mk[data-m="NEW-N00-1"]')
    pg.select_option("#card .tp", "+")
    pg.fill("#card .tn", "Electric panel")
    pg.fill("#card .td", "Small technical room.")
    pg.fill("#card .tt", "next to the stair")
    x, y = p.spot('.mk[data-m="NEW-N00-1"]')
    scale = pg.evaluate("document.querySelector('svg.plan.on .mks').getScreenCTM().a")
    pg.mouse.move(x, y)
    pg.mouse.down()
    pg.mouse.move(x + 40, y - 30, steps=5)
    pg.mouse.up()
    first = {i["id"]: i for i in p.items()}["NEW-N00-1"]
    k = 0.0254 / 72 * 100 / scale
    was = items[0]["at"]
    # the marker centre lands under the pointer (grabbed within its radius of 11 px)
    assert first["at"][0] - was[0] == pytest.approx(40 * k, abs=12 * k) and first["at"][1] - was[1] == pytest.approx(30 * k, abs=12 * k)
    assert first["at"][0] > was[0] and first["at"][1] > was[1]  # right and up on the page = +x, +y in the model
    assert first["type"] == "Electric panel" and first["definition"] == "Small technical room." and first["text"] == "next to the stair"
    p.reload()
    assert {i["id"]: i for i in p.items()}["NEW-N00-1"] == first
    p.click('.mk[data-m="NEW-N00-1"]')
    pg.click("#card .del")
    assert [i["id"] for i in p.items()] == ["NEW-N00-2", "NEW-N01-1"]
    pg.click("#miss")
    pg.keyboard.press("Escape")  # cancel: nothing placed, a click selects again
    p.room("R-N00-03")
    assert pg.locator("#card h3").is_visible() and len(p.items()) == 2
    p.close()


def test_decisions_are_listed_and_undone(f11, browser):
    p = Page(browser, f11[2])
    pg = p.pg
    p.step("s1")
    blank = p.export()
    pg.select_option('select[data-room="R-N00-01"]', "reject")
    pg.fill('input[data-c="R-N00-01"]', "no")
    p.room("R-N00-03")
    pg.click('[data-f="type"]')
    pg.select_option("#card .tp", "Enclosed office")
    pg.click("#card .go")
    assert pg.locator("#nd").inner_text() == "2"
    pg.click("#card .done .un")  # from the card
    assert pg.locator("#nd").inner_text() == "1" and not pg.locator('.it[data-id="R-N00-03"] .tag').is_visible()
    pg.click('[data-f="not"]')
    pg.fill("#card .tt", "a niche")
    pg.click("#card .go")
    p.step("s2")
    pg.fill("input[data-type] >> nth=0", "ok")
    p.step("s3")
    pg.check('input[name="Q-01"][value="B"]')
    p.step("s5")
    assert "2 rooms changed or commented (the other 3 approved)" in pg.locator("#sum").inner_text()
    assert "1 decisions recorded on the plan" in pg.locator("#sum").inner_text()
    assert pg.locator("#decs .de").count() == 4
    pg.click("#decs .de span >> nth=1")  # a decision opens its place
    assert pg.locator("#s1.on").count() == 1 and pg.locator('.rm.sel[data-id="R-N00-03"]').count() == 1
    p.reload()
    p.step("s5")
    for _ in range(4):
        pg.click("#decs .un >> nth=0")
    assert pg.locator("#decs .de").count() == 0 and pg.locator('input[name="Q-01"]:checked').count() == 0  # undo clears the choice
    assert p.export() == blank == pg.locator("#pv").inner_text().rstrip("\n") + "\n"
    p.reload()
    assert p.export() == blank
    p.close()


@pytest.mark.parametrize("lang", ["en", "es"])
def test_pages_of_the_other_gates(browser, tmp_path, lang):
    """F0, F2.3, F3.1, F3.2: the same template without the plan steps; answers export as always."""
    from bim2osm.extract import Project
    from bim2osm.package import gate_page

    (tmp_path / "project.json").write_text(json.dumps({"name": "p", "layout": 1, "ui_language": lang}))
    pr = Project.load(tmp_path)
    agent = pr.layout.programme_notes.parent
    agent.mkdir(parents=True)
    for sid in ("2.3", "3.1", "3.2"):
        (agent / f"review-{sid}.yaml").write_text(yaml.safe_dump({"registers": {
            "questions": [{"id": "Q-01", "title": "Exposed?", "options": [{"key": "A"}, {"key": "B"}], "recommended": "A"}],
            "hypotheses": [{"id": "H-01", "value": "v", "retake_at": "F3.2"}]}}))
        rev = pr.layout.revisions(sid) / "r1"
        rev.mkdir(parents=True)
        path = gate_page(pr, sid, rev, [[53, "windows"], ["APPROVED", "audit"]],
                         [{"title": "Long", "head": list("abcdefgh"), "rows": [["x" * 30] * 8] * 3, "num": [3]}], [])
        for size in SIZES:
            p = Page(browser, path, size)
            assert p.pg.locator(".st").count() == 4 and p.pg.locator("#s1").count() == 0
            for s in ("s0", "s3", "s4", "s5"):
                p.step(s)
                assert p.pg.evaluate("document.documentElement.scrollWidth") == size[0]
                assert p.pg.evaluate("(s=>s.scrollWidth<=s.clientWidth)(document.querySelector('section.on'))"), (sid, s, size)
            p.step("s0")
            p.pg.click("#s0 [data-go]")  # Next
            p.pg.check('input[name="Q-01"][value="B"]')
            p.pg.click("#s3 [data-go]")
            p.pg.fill('input[data-h="H-01"]', "ok")
            p.pg.click("#s4 [data-go]")
            assert p.items() == [{"id": "Q-01", "action": "answer", "choice": "B"}, {"id": "H-01", "action": "comment", "text": "ok"}]
            p.close()


def test_copy_and_save_dialog(browser, tmp_path):
    """Copy gives the same text as Export; with the browser's save dialog the file is written there, no download."""
    p = Page(browser, review_page.write(tmp_path / "review.html", DATA))
    pg = p.pg
    text = p.export()
    p.step("s5")
    pg.evaluate("navigator.clipboard.writeText=t=>{window.copied=t;return Promise.resolve()}")
    pg.click("#copy")
    pg.wait_for_function("window.copied")
    assert pg.evaluate("window.copied") == text and pg.locator("#saved").inner_text() == "Copied: paste it in the chat."
    pg.evaluate("window.showSaveFilePicker=async o=>({createWritable:async()=>({write:async t=>{window.saved=[o.suggestedName,t]},close:async()=>0})})")
    pg.click("#s5 .export")
    pg.wait_for_function("window.saved")
    assert pg.evaluate("window.saved") == ["feedback.yaml", text]
    assert pg.locator("#saved").inner_text() == "Saved. It belongs in F1/revisions/r2/ (or paste it in the chat)."
    p.close()
