"""Review page of the gates without editor (bim2osm.review_page): one template, data as JSON, feedback by ID."""

import json
import re

import pytest

from bim2osm import review_page

DATA = {"project": "p", "gate": "F1.1", "revision": "r2", "title": "p · F1.1 · r2", "folder": "F1/revisions/r2/",
        "context": {"lines": ["A residential building."], "source": "a report", "images": [],
                    "tables": [{"title": "Apartments", "head": ["Apartment", "Rooms"], "rows": [["AS1", 3]], "num": [1]}]},
        "kpis": [[3, "rooms"]], "tables": [{"title": "Storeys", "head": ["Level", "Rooms"], "rows": [["N00", 3]], "num": [1]}],
        "plans": [{"code": "N00", "label": "Ground", "legend": [["Office", "#88aadd"]], "units": True, "gaps": False,
                   "svg": '<svg xmlns="http://www.w3.org/2000/svg" class="plan" viewBox="0 0 10 10" data-vb="0 0 10 10">'
                          '<polygon class="rm" data-id="R-N00-01" points="0,0 10,0 10,10 0,10"/></svg>'}],
        "items": [{"id": "R-N00-01", "level": "N00", "name": "Office </script>", "type": "Office", "colour": "#88aadd",
                   "area": "12.0", "review": True, "check": "look", "unit": "AS1", "fields": [["IFC space", "01"]]}],
        "types": [{"type": "Office", "colour": "#88aadd", "definition": "d", "rooms": 1, "net": "12.0", "share": 100.0}],
        "questions": [{"id": "Q-01", "title": "Which?", "options": [{"key": "A", "label": "a"}, {"key": "B", "label": "b"}],
                       "recommended": "A"}],
        "registers": [{"id": "H-01", "kind": "assumption", "text": "assumed", "detail": "retaken at F2.2"}]}


def test_render_steps_and_self_contained():
    page = review_page.render(DATA)
    assert page.startswith("<!doctype html>")
    for step in ("Start · results", "Rooms", "Room types", "Questions", "Assumptions", "Send", "The building", "Apartments"):
        assert step in page, step
    data = page.split('<script id="data" type="application/json">')[1].split("</script>")[0]
    assert json.loads(data.replace("<\\/", "</"))["items"][0]["name"] == "Office </script>"  # escaped, still valid
    radios = re.findall(r'<input type="radio"[^>]*>', page)
    assert len(radios) == 2 and not [r for r in radios if "checked" in r]  # no option preselected
    assert '<em>(recommended)</em>' in page.split('value="A"')[1].split("</label>")[0]  # the recommendation stays visible
    assert 'select data-room="R-N00-01"' in page and 'data-type="Office"' in page and 'data-h="H-01"' in page


def test_page_without_plans_types_or_questions():
    page = review_page.render({**DATA, "plans": [], "items": [], "types": [], "questions": [], "context": {}})
    assert 'data-s="s1"' not in page and 'data-s="s2"' not in page and 'data-s="s3"' not in page
    assert 'data-s="s4"' in page and "Export feedback" in page


def test_from_registers_order_and_image(tmp_path):
    (tmp_path / "e.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    reg = {"questions": [{"id": "Q-01", "title": "t", "options": [{"key": "A"}], "recommended": "A"}],
           "gaps": [{"id": "G-01", "missing": "m", "covered_by": "H-01"}],
           "hypotheses": [{"id": "H-01", "value": "v", "retake_at": "F2.1", "image": "e.png"}],
           "decisions": [{"id": "D-01", "decision": "d", "by": "modeller"}], "carry": [{"id": "C-01", "note": "n"}]}
    qs, rows = review_page.from_registers(reg, tmp_path)
    assert [q["id"] for q in qs] == ["Q-01"] and [r["id"] for r in rows] == ["G-01", "H-01", "D-01", "C-01"]
    assert rows[1]["image"].startswith("data:image/png;base64,") and "retaken at F2.1" in rows[1]["detail"]


def test_room_label_shrinks_for_small_rooms():
    big = review_page.room_label([(0, 0), (200, 0), (200, 100), (0, 100)], 100, 50, "Living room", "Living", 30.0)
    small = review_page.room_label([(0, 0), (20, 0), (20, 10), (0, 10)], 10, 5, "Living room", "Living", 2.0)
    assert len(big[0]) == 3 and len(small[0]) <= 2 and small[1] < big[1]


def test_gate_page_for_a_compile_gate(tmp_path):
    """F2.3 / F3.1 / F3.2 get the same review page: results, package images, the agent's questions, export."""
    import yaml

    from bim2osm.extract import Project
    from bim2osm.package import gate_page

    (tmp_path / "project.json").write_text(json.dumps({"name": "p", "layout": 1}))
    p = Project.load(tmp_path)
    agent = p.layout.programme_notes.parent
    agent.mkdir(parents=True)
    (agent / "review-2.3.yaml").write_text(yaml.safe_dump({"registers": {"questions": [
        {"id": "Q-01", "title": "Basement exposed?", "options": [{"key": "A", "label": "yes"}, {"key": "B", "label": "no"}],
         "recommended": "A"}]}}))
    rev = tmp_path / "F2-schema" / "2.3-openings-zones" / "revisions" / "r1"
    rev.mkdir(parents=True)
    (rev / "facades.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    page = gate_page(p, "2.3", rev, [[53, "windows"]], [{"title": "WWR", "head": ["O", "WWR"], "rows": [["N", 0.1]]}],
                     [(rev / "facades.png", "Facades")]).read_text()
    assert "Basement exposed?" in page and "data:image/png;base64," in page and "53" in page and "Export feedback" in page
    assert 'data-s="s1"' not in page  # no plans step on a compile gate


def test_table_cells_show_two_decimals_and_keep_text():
    from bim2osm.review_page import _table, cell

    assert cell(3.563988456609316) == "3.56"
    assert cell("[15.200002648284642, 20.45509050229029]") == "[15.20, 20.46]"
    assert cell("+77.890") == "+77.89"
    assert cell(5.6e-05) == "5.6e-05"  # a small rate must not read 0.00
    assert cell("IFC TrueNorth (6.123031769111886e-17, 1.0)") == "IFC TrueNorth (6.123031769111886e-17, 1.0)"
    assert cell("R-N00-01") == "R-N00-01" and cell(12) == "12"
    html = _table({"head": ["w"], "rows": [[5.410000000000288]]})
    assert "5.41<" in html and "5.4100" not in html


@pytest.mark.parametrize(("lang", "west"), [("en", "W"), ("es", "O")])
def test_free_floating_page_shows_the_solar_by_orientation(tmp_path, lang, west):
    """F3.2: N / E / S / W values, not the dict of the run; the summary line too."""
    from bim2osm.extract import Project
    from bim2osm.package import publish_free_floating

    (tmp_path / "project.json").write_text(json.dumps({"name": "p", "layout": 1, "ui_language": lang}))
    result = {"status": "Success", "severe": 0, "zones": 3, "hours_below_18": 10, "hours_above_26": 2,
              "solar_mwh": {"N": 12.0, "E": 4.5, "S": 100.2, "W": 8.1}}
    rev = publish_free_floating(Project.load(tmp_path), tmp_path, result)
    page = (rev / "review.html").read_text()
    assert f"<b>N 12.0 / E 4.5 / S 100.2 / {west} 8.1</b>" in page and "MWh/" in page and "{'N'" not in page and "&#x27;N&#x27;" not in page
    assert "solar N 12.0 / E 4.5 / S 100.2 / W 8.1 MWh" in (rev.parents[1] / "review.md").read_text()
    del result["solar_mwh"]
    assert "<b>?</b>" in (publish_free_floating(Project.load(tmp_path), tmp_path, result) / "review.html").read_text()


def test_phase6_page_lists_each_warning_with_why_and_the_delivered_names(tmp_path):
    from bim2osm import package

    t = lambda k, **kw: k + (str(sorted(kw.items())) if kw else "")
    (tmp_path / "openings-source.csv").write_text(
        "ifc_id,status,why,name,detail\n7,unresolved,a door in a roof (hatch): not modelled,LU-1:x:1,a roof hatch of N04_R04_Space\n")
    audit = {"checks": [
        {"id": "G7", "verdict": "WARN", "items": [{"surface": "A_Floor_B", "bc": "Surface", "area_m2": 0.17, "width_m": 0.18}]},
        {"id": "G9", "verdict": "WARN", "items": [{"ifc_ids": "7", "name": "LU-1", "status": "missing"}]},
        {"id": "G10", "verdict": "WARN", "items": [{"ifc_id": 9, "name": "Basic Wall:US-12:1", "class": "IfcWall",
                                                    "status": "missing"}]}]}
    summary = {"names": [{"room": "N04_R04", "space": "4.01-Lift"}],
               "building_shading": {"clipped": {"dropped": [{"ifc_id": 9}]}}}
    rows = package._warnings(tmp_path, audit, t, summary)["rows"]
    assert rows[0][0] == "G7" and rows[0][3] == "f31.warn.g7_inner"
    assert rows[1] == ["G9", "LU-1", "a roof hatch of 4.01-Lift", "a door in a roof (hatch): not modelled"]
    assert rows[2] == ["G10", "US-12", "wall", "f23.check.shade_inside"]
    assert package._warnings(tmp_path, {"checks": []}, t, {}) is None
    # a shade the modeller removed in SketchUp says so (bim2osm handedits keeps the names)
    assert package._warnings(tmp_path, audit, t, summary, ("IFC-9-screen-1 2",))["rows"][2][3] == "f31.warn.by_hand"


def test_phase6_delivered_table_finds_the_files_by_their_final_names(tmp_path):
    """Once the package is closed the files carry their format 2 names (01-<p>.osm, verification/…): the table of
    the phase 6 page still lists them, under those names."""
    from bim2osm import package

    rev = tmp_path / "06-model" / "revisions" / "rev-01"
    (rev / "verification").mkdir(parents=True)
    (tmp_path / "99-work").mkdir()
    (tmp_path / "99-work" / "project.json").write_text(json.dumps({"name": "p", "layout": 2}))
    for f in ("01-p.osm", "03-p-3d_viewer.html", "verification/audit.md"):
        (rev / f).write_text("x")
    rows = package._delivered(rev, "p", lambda k, **kw: k)["rows"]
    assert [r[0] for r in rows if r[2] != "—"] == ["01-p.osm", "03-p-3d_viewer.html", "verification/audit.md"]
