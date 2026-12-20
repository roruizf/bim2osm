"""F1.1 `bim2osm programme`: generic rules on the synthetic IFC; an approved F1.1 r5 programme as a
private integration test (case programme-approved-r5; skipped without client data)."""

import csv
import json

import pytest
import yaml
from conftest import case


def _load(root):
    from bim2osm.extract import Project

    return Project.load(root)


def test_programme_synthetic(synthetic_ifc_project, tmp_path):
    from bim2osm import ifcplan
    from bim2osm.programme import write

    root = synthetic_ifc_project
    ifcplan.build(_load(root))
    cfg = json.loads((root / "project.json").read_text())
    cfg["programme"] = {
        "types": {"OFFICE": "Enclosed office", "MEETING": {"type": "Meeting room", "assumed": True},
                  "STAIRCASE": "Stair"},  # OPEN OFFICE left out on purpose
        "definitions": {"Enclosed office": "Closed office.", "Meeting room": "Meetings.", "Stair": "Stair."},
        "exclude_reasons": [{"match": r"\| GFA \|", "reason": "Area object {name} ({area:.0f} m²)"}],  # no TSTO rule
        "derived": [{"match": "^02 ", "from": "N00", "to": ["N01"], "provenance": "derived (test)", "note": "copied"}],
    }
    (root / "project.json").write_text(json.dumps(cfg))
    f1 = root / "method" / "F1"
    f1.mkdir(parents=True)
    (f1 / "notes.yaml").write_text(yaml.safe_dump({
        "review": {"by_long_name": {"OFFICE": "look at it"}},
        "registers": {"hypotheses": [{"id": "H-01", "value": "x"}], "gaps": [{"id": "G-01", "covered_by": "H-09"}]}}))

    r = write(_load(root), images=False)
    assert r["rev"] == "r1" and (f1 / "r1" / "programme.csv").exists()
    rows = {x["id"]: x for x in r["rows"]}
    # verticals first, then by name; the derived room is appended after the read ones
    assert [(i, x["name"]) for i, x in rows.items()] == [
        ("R-N00-01", "03 STAIRCASE"), ("R-N00-02", "01 OFFICE"), ("R-N00-03", "02 MEETING"),
        ("R-N01-01", "13 STAIRCASE"), ("R-N01-02", "11 OPEN OFFICE"), ("R-N01-03", "02 MEETING")]
    assert rows["R-N00-02"]["review"] == "needed" and rows["R-N00-02"]["description"] == "look at it"
    assert rows["R-N00-03"]["provenance"] == "read (+H)"
    assert rows["R-N01-03"]["provenance"] == "derived (test)" and rows["R-N01-03"]["description"] == "copied"
    assert rows["R-N00-02"]["useful_area_m2"] == pytest.approx(7.6 * 9.4, abs=0.05)
    assert rows["R-N00-02"]["net_area_m2"] == rows["R-N00-02"]["useful_area_m2"]
    c = r["checks"]
    assert c["coverage_ok"] and c["derived_rooms"] == ["R-N01-03"]
    assert c["unknown_types"] == ["R-N01-02"]
    assert c["exclusions_without_reason"] == ["N00 TSTO1"]
    assert not c["markers_outside_room"]
    assert any("H-01" in p for p in c["register_problems"]) and any("G-01" in p for p in c["register_problems"])
    assert c["ok"] is False
    # the review page of the gate (one template for every gate without editor): plans with clickable rooms,
    # one card per register item, Export feedback
    page = (f1 / "r1" / "review.html").read_text()
    assert page.count('class="plan" data-l=') == 2 and 'data-id="R-N00-02"' in page
    assert 'class="it needed"' in page and 'data-h="H-01"' in page and "Export feedback" in page
    gfa = [e for e in r["excluded"] if e["long_name"] == "GFA"]
    assert gfa[0]["reason"] == "Area object GFA-0 (160 m²)"

    # the agent completes the table -> the checks pass; the next run is r2
    cfg["programme"]["types"]["OPEN OFFICE"] = "Open office"
    cfg["programme"]["definitions"]["Open office"] = "Open plan."
    cfg["programme"]["exclude_reasons"].append({"match": "^TSTO", "reason": "Tenant zone"})
    (root / "project.json").write_text(json.dumps(cfg))
    (f1 / "notes.yaml").write_text(yaml.safe_dump({"registers": {
        "hypotheses": [{"id": "H-01", "value": "x", "retake_at": "F2.1"}], "gaps": [{"id": "G-01", "missing": "m", "covered_by": "H-01"}]}}))
    r = write(_load(root), images=False)
    assert r["rev"] == "r2" and r["checks"]["ok"], r["checks"]
    from bim2osm.cli import main

    assert main(["programme", str(root), "--out", str(tmp_path / "cli"), "--no-images"]) == 0
    assert (tmp_path / "cli" / "programme.xlsx").exists() and (tmp_path / "cli" / "manifest.json").exists()


@pytest.mark.realdata
def test_programme_reproduces_an_approved_r5(tmp_path):
    """An approved F1.1 r5 is reproduced: 203 rows, same types and areas (byte-identical CSV)."""
    from bim2osm.programme import write

    root = case("programme-approved-r5")
    R5 = root / "method" / "F1" / "r5" / "programme.csv"
    if not R5.exists():
        pytest.skip(f"case 'programme-approved-r5': {R5} not present")
    r = write(_load(root), "r5-test", tmp_path, images=False)
    assert r["checks"]["ok"], r["checks"]
    with open(tmp_path / "programme.csv", encoding="utf-8-sig") as fn, open(R5, encoding="utf-8-sig") as fo:
        new, old = list(csv.DictReader(fn)), list(csv.DictReader(fo))
    assert len(new) == len(old) == 203
    for a, b in zip(old, new):
        assert (a["id"], a["name"], a["candidate_type"], a["net_area_m2"], a["useful_area_m2"],
                a["thermal_envelope"]) == (b["id"], b["name"], b["candidate_type"], b["net_area_m2"],
                                           b["useful_area_m2"], b["thermal_envelope"])
    assert (tmp_path / "programme.csv").read_bytes() == R5.read_bytes()
    assert (tmp_path / "room-types.csv").read_bytes() == (R5.parent / "room-types.csv").read_bytes()


def test_merge_groups_no_wall_between():
    """programme.merge: IfcSpaces with no wall between them are one room with all their labels; stairs never merge;
    the same function seeds F2.2 (rooms.ifc_seeds)."""
    from bim2osm.programme import merge_groups, merged_space

    sq = lambda x0, x1: [[x0, 0], [x1, 0], [x1, 4], [x0, 4]]
    sp = [{"guid": "a", "name": "1", "long_name": "ROOM", "kind": "room", "level": "N01", "polygon": sq(0, 5), "area": 20, "point": [2, 2]},
          {"guid": "b", "name": "2", "long_name": "KITCHEN", "kind": "room", "level": "N01", "polygon": sq(5, 7), "area": 8, "point": [6, 2]},
          {"guid": "c", "name": "3", "long_name": "BEDROOM", "kind": "room", "level": "N01", "polygon": sq(7.15, 10), "area": 11, "point": [8, 2]},
          {"guid": "d", "name": "4", "long_name": "STAIRCASE", "kind": "vertical", "level": "N01", "polygon": sq(-3, 0), "area": 12, "point": [-1, 2]}]
    rule = {"touching_m": 0.03, "except": "^STAIRCASE$", "types": [{"labels": ["ROOM", "KITCHEN"], "type": "Living + kitchen"}]}
    groups = merge_groups(sp, "N01", rule)
    assert [[s["guid"] for s in g] for g in groups] == [["a", "b"]]  # the bedroom behind a 0.15 m wall stays apart
    m = merged_space(groups[0], rule)
    assert m["long_name"] == "KITCHEN + ROOM" and m["area"] == 28 and m["_merge_type"] == "Living + kitchen"
    assert abs(__import__("shapely.geometry", fromlist=["Polygon"]).Polygon(m["polygon"]).area - 28) < 0.1
    assert merge_groups(sp, "N01", None) == []


def test_programme_derived_polygon(synthetic_ifc_project, capsys):
    """programme.derived `source: polygon` (Phase D1a): a vertical with no IfcSpace, drawn at its interior faces,
    is appended at the end of every storey in `to` as a vertical row; its area leaves the host room (which has no
    hole for it), the host is exempt from useful_gt_net and says why; F2.1 gets it as a vertical."""
    from shapely.geometry import Polygon

    from bim2osm import ifcplan
    from bim2osm.board_server import programme_verticals
    from bim2osm.layout import work_dir
    from bim2osm.programme import build, write

    root = synthetic_ifc_project
    ifcplan.build(_load(root))
    spaces = json.loads((work_dir(root) / "A" / "ifcplan" / "spaces.json").read_text())
    office = next(s for s in spaces if s["name"] == "01")
    x0, y0 = min(x for x, _ in office["polygon"]), min(y for _, y in office["polygon"])
    lift = [[x0 + 1, y0 + 1], [x0 + 3, y0 + 1], [x0 + 3, y0 + 2.5], [x0 + 1, y0 + 2.5]]  # 3.0 m2
    cfg = json.loads((root / "project.json").read_text())
    entry = {"source": "polygon", "polygon": lift, "to": ["N00", "N01"], "type": "Lift", "name": "Lift EL-01",
             "provenance": "lift shaft walls on the plan", "note": "no IfcSpace for the lift"}
    cfg["programme"] = {
        "types": {"OFFICE": "Office", "OPEN OFFICE": "Office", "MEETING": "Office", "STAIRCASE": "Stair"},
        "definitions": {"Office": "o", "Stair": "s", "Lift": "l"},
        "exclude_reasons": [{"match": ".", "reason": "not a room"}],
        # the polygon entry first in the list: the copied room still comes first (an approved ID never moves)
        "derived": [entry,
                    {"match": "^02 ", "from": "N00", "to": ["N01"], "provenance": "derived (test)", "note": "copied"}]}
    (root / "project.json").write_text(json.dumps(cfg))
    r = write(_load(root), images=False)
    rows = {x["id"]: x for x in r["rows"]}
    # ids of the read rooms never move: the copied room, then the polygon one, at the end of each storey
    assert list(rows) == ["R-N00-01", "R-N00-02", "R-N00-03", "R-N00-04",
                          "R-N01-01", "R-N01-02", "R-N01-03", "R-N01-04"]
    assert rows["R-N01-03"]["provenance"] == "derived (test)" and rows["R-N01-03"]["net_area_m2"] == 41.36
    for lv, host in (("N00", "R-N00-02"), ("N01", "R-N01-02")):
        d = rows[f"R-{lv}-04"]
        assert (d["name"], d["display_name"], d["candidate_type"], d["_kind"], d["review"]) == (
            "Lift EL-01", "Lift EL-01", "Lift", "vertical", "needed")
        assert d["provenance"] == "derived (no IfcSpace: lift shaft walls on the plan)"
        assert d["description"] == "no IfcSpace for the lift" and d["type_definition"] == "l"
        assert d["net_area_m2"] == d["useful_area_m2"] == 3.0
        h = rows[host]
        assert h["net_area_m2"] == h["useful_area_m2"]  # both lose the shaft: the storey useful stays the IFC's
        assert "net and useful exclude the derived Lift EL-01" in h["description"] and h["review"] == "needed"
    assert rows["R-N00-02"]["name"] == "01 OFFICE" and rows["R-N01-02"]["name"] == "11 OPEN OFFICE"
    assert rows["R-N00-02"]["useful_area_m2"] == pytest.approx(7.6 * 9.4 - 3.0, abs=0.05)
    assert r["checks"]["useful_area_total_m2"] == pytest.approx(sum(
        float(s["area"]) for s in spaces if s["kind"] != "excluded") + 41.36, abs=0.1)  # IFC + the copied room
    c = r["checks"]
    assert c["derived_rooms"] == ["R-N00-04", "R-N01-03", "R-N01-04"] and c["coverage_ok"]
    assert c["useful_gt_net"] == [] and c["ok"], c
    assert Polygon(rows["R-N00-04"]["_poly"]).area == pytest.approx(3.0)
    with open(r["out"] / "programme.csv", encoding="utf-8-sig") as fh:
        assert [x["id"] for x in csv.DictReader(fh) if x["candidate_type"] == "Lift"] == ["R-N00-04", "R-N01-04"]
    assert 'data-id="R-N01-04"' in (r["out"] / "review.html").read_text()
    # F2.1 receives it as a vertical, unchanged code
    v = programme_verticals(_load(root))
    assert [lab for lab, _ in v["N00"]] == ["R-N00-01 Stair", "R-N00-04 Lift"]
    assert [lab for lab, _ in v["N01"]] == ["R-N01-01 Stair", "R-N01-04 Lift"]

    # invalid entries: a clear error naming the entry, not a crash
    def err(**kw):
        cfg["programme"]["derived"] = [{**entry, **kw}]
        (root / "project.json").write_text(json.dumps(cfg))
        with pytest.raises(ValueError, match=r"programme\.derived\[0\]") as e:
            build(_load(root))
        return str(e.value)
    assert "unknown storey N09" in err(to=["N00", "N09"])
    assert "not a valid polygon" in err(polygon=[[0, 0], [1, 1], [0, 1], [1, 0]])  # bow tie
    assert "not a valid polygon" in err(polygon=[[0, 0], [1, 0]])
    assert "unknown source" in err(source="ifc")
    assert "no 'type'" in err(type="")
    (work_dir(root) / "A").mkdir(exist_ok=True)
    (work_dir(root) / "A" / "levels.json").write_text(json.dumps(
        {"N01": {"outline": [[x0 + 5, y0], [x0 + 9, y0], [x0 + 9, y0 + 4], [x0 + 5, y0 + 4]]}}))
    assert "not inside the outline of N01" in err()
    # F2.1 falls back to stage B's verticals and says why
    assert programme_verticals(_load(root)) == {}
    out = capsys.readouterr().out
    assert "WARNING the phase 2 programme cannot be read (programme.derived[0]" in out and "verticals of the schema" in out
    from bim2osm.cli import main

    assert main(["programme", str(root), "--no-images"]) == 1  # the CLI prints the error and stops


def test_programme_derived_polygon_hosts_and_rules(synthetic_ifc_project):
    """A polygon across two rooms leaves each its own part (totals stay the IFC's); a polygon not carved out of rooms,
    two polygon entries on the same floor, and an entry that is not an object are named errors."""
    from bim2osm import ifcplan
    from bim2osm.layout import work_dir
    from bim2osm.programme import build

    root = synthetic_ifc_project
    ifcplan.build(_load(root))
    sp_path = work_dir(root) / "A" / "ifcplan" / "spaces.json"
    spaces = json.loads(sp_path.read_text())
    office = next(s for s in spaces if s["name"] == "01")
    x0, y0 = min(x for x, _ in office["polygon"]), min(y for _, y in office["polygon"])
    xe = max(x for x, _ in office["polygon"])  # east face of the office; the meeting room starts 0.2 m further
    sq = lambda a, b, c, d: [[a, c], [b, c], [b, d], [a, d]]
    cfg = json.loads((root / "project.json").read_text())
    cfg["programme"] = {"types": {"OFFICE": "Office", "OPEN OFFICE": "Office", "MEETING": "Office",
                                  "STAIRCASE": "Stair"},
                        "definitions": {"Office": "o", "Stair": "s", "Lift": "l"},
                        "exclude_reasons": [{"match": ".", "reason": "not a room"}]}

    def run(derived):
        cfg["programme"]["derived"] = derived
        (root / "project.json").write_text(json.dumps(cfg))
        return build(_load(root))

    def err(derived):
        with pytest.raises(ValueError, match=r"programme\.derived\[\d\]") as e:
            run(derived)
        return str(e.value)

    lift = {"source": "polygon", "to": ["N00"], "type": "Lift", "name": "Lift"}
    # across the wall between office and meeting room: 0.2 m x 2 m of 2.5 m x 2 m is no room -> refused
    assert "only 92 % of the polygon lies on rooms of N00" in err(
        [{**lift, "polygon": sq(xe - 1.5, xe + 1.0, y0 + 1, y0 + 3)}])
    # the meeting room made to touch the office (no wall): the polygon is carved out of both
    for s in spaces:
        if s["name"] == "02":
            s["polygon"] = [[xe if abs(x - (xe + 0.2)) < 0.01 else x, y] for x, y in s["polygon"]]
    sp_path.write_text(json.dumps(spaces))
    base = run([])
    r = run([{**lift, "polygon": sq(xe - 1.5, xe + 1.0, y0 + 1, y0 + 3)}])  # 3 m2 in the office, 2 in the meeting
    rows = {x["id"]: x for x in r["rows"]}
    before = {x["id"]: x for x in base["rows"]}
    assert rows["R-N00-04"]["net_area_m2"] == rows["R-N00-04"]["useful_area_m2"] == 5.0
    for rid, part in (("R-N00-02", 3.0), ("R-N00-03", 2.0)):
        assert before[rid]["useful_area_m2"] - rows[rid]["useful_area_m2"] == pytest.approx(part, abs=0.011)
        assert before[rid]["net_area_m2"] - rows[rid]["net_area_m2"] == pytest.approx(part, abs=0.011)
        assert f"({part:.2f} m², no IfcSpace)" in rows[rid]["description"]
    assert r["checks"]["useful_area_total_m2"] == base["checks"]["useful_area_total_m2"]
    assert r["checks"]["net_area_total_m2"] == base["checks"]["net_area_total_m2"]
    assert r["checks"]["useful_gt_net"] == []
    # two polygon entries on the same floor of a shared storey
    a = {**lift, "polygon": sq(x0 + 1, x0 + 3, y0 + 1, y0 + 3)}
    assert "overlaps programme.derived[0] on N00" in err([a, {**a, "to": ["N00", "N01"]}])
    assert len(run([a, {**a, "to": ["N01"]}])["checks"]["derived_rooms"]) == 2  # other storeys: fine
    # not an object
    assert "programme.derived[1]: None is not an entry" in err([a, None])


def test_programme_types_of_a_derived_polygon_lift(synthetic_ifc_project):
    """D3: the F2.3 type of a vertical comes from its F1.1 programme row before the area rule,
    derived `source: polygon` rows included: a 3 m2 lift with `lift_max_m2: 2` is still a Lift, and the staircase
    (a read IfcSpace row of type Stair) stays a Stair with `lift_max_m2: 1000`."""
    from shapely.geometry import Polygon

    from bim2osm import ifcplan
    from bim2osm.layout import work_dir
    from bim2osm.naming import programme_types
    from bim2osm.programme import write

    root = synthetic_ifc_project
    ifcplan.build(_load(root))
    spaces = json.loads((work_dir(root) / "A" / "ifcplan" / "spaces.json").read_text())
    office = next(s for s in spaces if s["name"] == "01")
    x0, y0 = min(x for x, _ in office["polygon"]), min(y for _, y in office["polygon"])
    lift = [[x0 + 1, y0 + 1], [x0 + 3, y0 + 1], [x0 + 3, y0 + 2.5], [x0 + 1, y0 + 2.5]]  # 3.0 m2
    cfg = json.loads((root / "project.json").read_text())
    cfg["programme"] = {
        "types": {"OFFICE": "Office", "OPEN OFFICE": "Office", "MEETING": "Office", "STAIRCASE": "Stair"},
        "definitions": {"Office": "o", "Stair": "s", "Lift": "l"},
        "exclude_reasons": [{"match": ".", "reason": "not a room"}],
        "derived": [{"source": "polygon", "polygon": lift, "to": ["N00", "N01"], "type": "Lift", "name": "Lift EL-01"}]}
    (root / "project.json").write_text(json.dumps(cfg))
    r = write(_load(root), images=False)
    rows = {x["id"]: x for x in r["rows"]}
    stair = Polygon(rows["R-N00-01"]["_poly"])
    sp = (work_dir(root) / "A" / "ifcplan" / "spaces.json").relative_to(root).as_posix()
    rooms = {"N00_V1": ("N00", Polygon(lift), True), "N00_V2": ("N00", stair, True)}

    def types(lift_max):
        cfg["space_types"] = {"from_programme": {"programme": (r["out"] / "programme.csv").relative_to(root).as_posix(),
                                                 "spaces": sp, "lift_max_m2": lift_max}}
        (root / "project.json").write_text(json.dumps(cfg))
        return programme_types(_load(root), rooms)

    t = types(2)
    assert t["N00_V1"] == ("Lift", "Lift", "programme R-N00-04 Lift (vertical element, 3.00 m2)")
    assert t["N00_V2"][0] == "Stair"
    t = types(1000)
    assert t["N00_V1"] == ("Lift", "Lift", "vertical element < 1000 m2")  # both rules agree: today's text
    assert t["N00_V2"][0] == "Stair"  # a Stair row: not a lift by area

    # the type comes from the APPROVED programme by row id, not from the current build
    import shutil
    csv_path = r["out"] / "programme.csv"
    shutil.copy(csv_path, csv_path.with_suffix(".bak"))
    with open(csv_path, encoding="utf-8-sig") as fh:
        approved = list(csv.DictReader(fh))
    for x in approved:
        if x["id"] == "R-N00-04":
            x["candidate_type"] = "Stair"  # the modeller approved it as a stair
    approved = [x for x in approved if x["id"] != "R-N01-03"]  # a row added to the build after the approval
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, list(approved[0]))
        w.writeheader()
        w.writerows(approved)
    rooms["N01_V1"] = ("N01", Polygon(lift), True)
    t = types(2)
    assert t["N00_V1"] == ("Stair", "Lift EL-01", "programme R-N00-04 (derived vertical)")
    assert t["N01_V1"] == ("Lift", "Lift", ("programme R-N01-03 Lift (vertical element, 3.00 m2); type from the "
                           "current programme build (row not in the approved programme)"))


def _space(guid, long_name, *box, kind="room"):
    from shapely.geometry import box as rect

    return {"guid": guid, "name": guid, "long_name": long_name, "object_type": None, "kind": kind, "polygon": rect(*box)}


def test_types_without_a_colour_and_texts_in_the_wrong_field():
    from bim2osm.programme import _colors, check_registers

    c = _colors({"space_types": {"colors": {"Office": [1, 2, 3]}}}, ["Office", "Store", "Shop", "Stair"])
    assert c["Office"] == (1 / 255, 2 / 255, 3 / 255) and len({c[x] for x in ("Office", "Store", "Shop", "Stair")}) == 4
    assert check_registers({"carry": [{"id": "C-01", "text": "x"}]}) == ["C-01: no text; carry write it in `note`"]


def test_small_ducts_go_to_the_largest_room_they_touch():
    import re

    from bim2osm.ifcplan import mark_absorbed

    never = re.compile("(?!)")

    def spaces():
        return [_space("office", "OFFICE", 0, 0, 5, 4), _space("hall", "CORRIDOR", 0, 5.2, 20, 8),
                _space("between", "SHAFT", 1, 4.1, 3, 5.1), _space("big", "SHAFT", 6, 0, 10, 4), _space("wc", "TOILET", 10.1, 0, 11, 1),
                _space("lift", "LIFT SHAFT", 12, 4, 13, 5.1), _space("far", "CHASE", 40, 0, 41, 1)]

    s = spaces()
    alone = mark_absorbed(s, None, never)
    by = {x["guid"]: x for x in s}
    assert by["between"]["absorbed_by"] == "hall" and by["between"]["excluded_by"] == "absorbed"
    assert [x["guid"] for x in alone] == ["far"]
    assert [x["guid"] for x in s if x["kind"] == "excluded"] == ["between"]  # not a WC, a lift or a large shaft
    for rule, keep in ((False, never), (None, re.compile("SHAFT"))):
        s = spaces()
        mark_absorbed(s, rule, keep)
        assert not any(x["kind"] == "excluded" for x in s)


def test_absorbed_area_system_and_points_of_phase_1(synthetic_ifc_project, capsys):
    """The host takes the area of the duct; each room has a system; phase 2 closes only with the points of phase 1
    answered and the modeller's changes applied."""
    from shapely.geometry import Polygon

    from bim2osm import ifcplan
    from bim2osm.cli import main
    from bim2osm.layout import Layout, plans_of, work_dir
    from bim2osm.programme import build, write

    root = synthetic_ifc_project
    ifcplan.build(_load(root))
    (root / "99-work/agent").mkdir(parents=True)
    cfg = json.loads((root / "project.json").read_text())
    f = plans_of(work_dir(root)) / "ifcplan/spaces.json"
    spaces = json.loads(f.read_text())
    host = next(s for s in spaces if s["long_name"] == "OFFICE")
    x, y = Polygon(host["polygon"]).exterior.coords[0]
    spaces.append({**host, "guid": "duct", "name": "SHAFT:1", "long_name": "SHAFT", "kind": "excluded", "excluded_by": "absorbed",
                   "absorbed_by": host["guid"], "area": 2.0, "polygon": [[x - 3, y - 3], [x - 2, y - 3], [x - 2, y - 1], [x - 3, y - 1]]})
    cfg.update(layout=2, pdf="99-work/02-plans/ifcplan/plans.pdf", programme={
        "types": {"OFFICE": "Office", "OPEN OFFICE": "Office", "MEETING": "Office", "STAIRCASE": "Stair"},
        "definitions": {"Office": "Work.", "Stair": "Stair."}, "exclude_reasons": [{"match": "GFA|TSTO", "reason": "Area"}],
        "systems": [{"match": "OFFICE", "levels": ["N00"], "system": "heated"}]})
    plans = root / "99-work/02-plans"
    plans.parent.mkdir(exist_ok=True)
    if not plans.exists():
        f.parent.parent.rename(plans)
    (plans / "ifcplan/spaces.json").write_text(json.dumps(spaces))
    (root / "project.json").unlink()
    (root / "99-work/project.json").write_text(json.dumps(cfg))
    lay = Layout(root)
    lay.dossier_extra.write_text(yaml.safe_dump({"register": [
        {"id": "G-01", "kind": "gap", "text": "Heated area?", "retake_at": "phase 2"},
        {"id": "G-02", "kind": "gap", "text": "Glass?", "retake_at": "scenario"}]}))
    notes = root / "99-work/agent/programme-notes.yaml"
    notes.write_text(yaml.safe_dump({"registers": {"gaps": [{"id": "G-02", "missing": "other"}]}}))

    res = build(_load(root))
    office = next(r for r in res["rows"] if r["name"] == "01 OFFICE")
    assert office["useful_area_m2"] == pytest.approx(host["area"] + 2, abs=0.02) and office["absorbed"] == "SHAFT:1 2.00"
    assert office["system"] == "heated" and {r["system"] for r in res["rows"] if r["_level"] == "N01"} == {"not_stated"}
    assert any("01 OFFICE" in e["reason"] for e in res["excluded"] if e["guid"] == "duct")
    assert res["checks"]["coverage_ok"] and res["checks"]["phase1_open"] == ["G-01"]
    assert any("G-02" in p and "phase 1" in p for p in res["checks"]["register_problems"])

    write(_load(root), images=False)
    assert main(["approve", str(root), "2"]) == 1
    err = capsys.readouterr().err
    assert "phase 2 cannot be closed" in err and "G-01" in err
    notes.write_text(yaml.safe_dump({"phase1": {"G-01": {"answer": "Net area"}}}))
    rev = write(_load(root), images=False)["out"]
    page = (rev / "review.html").read_text()
    assert 'class="rm part" data-id="R-N00-02"' in page and "White areas are walls" in page  # the duct is drawn in its room
    (rev / "feedback.yaml").write_text(yaml.safe_dump({"items": [{"id": "R-N00-02", "action": "change_type", "type": "Store"}]}))
    assert main(["approve", str(root), "2", "--with-corrections"]) == 1
    assert "R-N00-02" in capsys.readouterr().err
    (rev / "feedback.yaml").write_text(yaml.safe_dump({"items": [{"id": "G-01", "action": "comment", "text": "ok"}], "general": "ok"}))
    assert main(["approve", str(root), "2"]) == 0
