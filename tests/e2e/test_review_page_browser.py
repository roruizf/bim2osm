"""The review page of a gate without editor, used like a modeller: click a room, mark it, answer a question,
export feedback.yaml (real browser; skipped without Playwright)."""

import os

import pytest
import yaml

sync_api = pytest.importorskip("playwright.sync_api")


def test_click_room_note_answer_and_export(tmp_path):
    from test_review_page import DATA

    from bim2osm import review_page

    page_path = review_page.write(tmp_path / "review.html", DATA)
    exe = os.environ.get("BIM2OSM_CHROMIUM")
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        pg = browser.new_context(viewport={"width": 1400, "height": 900}, accept_downloads=True).new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.add_init_script("delete window.showSaveFilePicker")
        pg.goto(page_path.as_uri())
        pg.click('button.st[data-s="s1"]')
        box = pg.locator('svg.plan.on polygon[data-id="R-N00-01"]').bounding_box()
        pg.mouse.click(box["x"] + box["width"] * 0.6, box["y"] + box["height"] * 0.3)
        pg.wait_for_selector("#card h3")
        pg.select_option('select[data-room="R-N00-01"]', "change")
        pg.fill('input[data-c="R-N00-01"]', "move the wall")
        pg.click('button.st[data-s="s3"]')
        pg.check('input[name="Q-01"][value="B"]')
        pg.click('button.st[data-s="s5"]')
        with pg.expect_download() as dl:
            pg.click("#s5 button.export")
        out = tmp_path / "feedback.yaml"
        dl.value.save_as(out)
        browser.close()
    fb = yaml.safe_load(out.read_text())
    assert errors == []
    assert fb["gate"] == "F1.1" and fb["revision"] == "r2" and fb["approve_rest"] is True
    items = {i["id"]: i for i in fb["items"]}
    assert items["R-N00-01"] == {"id": "R-N00-01", "action": "change", "text": "move the wall"}
    assert items["Q-01"]["choice"] == "B"


def test_no_preselected_answer_only_what_was_chosen(tmp_path):
    """Finding 13 of Phase C: no option is preselected; the export holds an answer only for the question the modeller
    touched, the summary names the unanswered one, and the F2.3 reader takes that export as it is."""
    from test_review_page import DATA

    from bim2osm import prepare, review_page

    q2 = {"id": "Q-02", "title": "And?", "options": [{"key": "A", "label": "a"}, {"key": "B", "label": "b"}], "recommended": "A"}
    page_path = review_page.write(tmp_path / "review.html", {**DATA, "gate": "F2.3", "revision": "r1",
                                                               "questions": [DATA["questions"][0], q2]})
    exe = os.environ.get("BIM2OSM_CHROMIUM")
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        pg = browser.new_context(viewport={"width": 1400, "height": 900}, accept_downloads=True).new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.add_init_script("delete window.showSaveFilePicker")
        pg.goto(page_path.as_uri())
        pg.click('button.st[data-s="s3"]')
        assert pg.locator('#s3 input[type="radio"]:checked').count() == 0  # nothing preselected
        assert "(recommended)" in pg.locator('label.op:has(input[name="Q-02"][value="A"])').inner_text()
        pg.check('input[name="Q-02"][value="B"]')  # only Q-02, the option that is not the recommended one
        pg.click('button.st[data-s="s5"]')
        summary = pg.locator("#sum").inner_text()
        assert "Not answered: Q-01 (the recommended option applies)" in summary and "Q-02 B" in summary
        assert [d.inner_text() for d in pg.locator("#decs .de span").all()] == ["Q-02: B"]
        pg.reload()  # the choice survives a reload, the untouched question stays empty
        assert pg.is_checked('input[name="Q-02"][value="B"]') and pg.locator('input[name="Q-01"]:checked').count() == 0
        pg.click('button.st[data-s="s5"]')
        with pg.expect_download() as dl:
            pg.click("#s5 button.export")
        out = tmp_path / "feedback.yaml"
        dl.value.save_as(out)
        pg.click("#decs .un")  # undo clears the choice: no option checked, no answer exported
        assert pg.locator('input[name="Q-02"]:checked').count() == 0
        assert "Q-02" not in pg.locator("#pv").inner_text() and "Not answered: Q-01, Q-02" in pg.locator("#sum").inner_text()
        browser.close()
    assert errors == []
    fb = yaml.safe_load(out.read_text())
    assert fb["approve_rest"] is True
    assert [i for i in fb["items"] if i["id"].startswith("Q-")] == [{"id": "Q-02", "action": "answer", "choice": "B"}]
    assert prepare.read_answers(out, "r1") == ({"Q-02": "B"}, True)
