"""New orders of the editor (M20b): a lift split from its stair, the storeys a vertical serves, a jog in an edge shared by
rooms, and what Revisar adds (lines under 10 mm between storeys; the strips integration will close). All are steps:
undone, replayed."""

import json

import pytest
from fixtures.synthetic_ifc import run_to_rooms
from shapely.geometry import Polygon, box

from bim2osm.rooms import notch_edge, room_polygon


def _session(root, tmp_path, stage, **kw):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    return Session(Project.load(root), reset=True, board_dir=tmp_path / stage, stage=stage, **kw)


@pytest.fixture
def outline(synthetic_ifc_project, tmp_path):
    run_to_rooms(synthetic_ifc_project)
    return _session(synthetic_ifc_project, tmp_path, "outline")


@pytest.fixture
def rooms(synthetic_ifc_project, tmp_path):
    run_to_rooms(synthetic_ifc_project)
    return _session(synthetic_ifc_project, tmp_path, "rooms")


def _again(s):
    """The same session read from its file: the replay gives the same polygons."""
    from bim2osm.board_server import Session

    r = Session(s.project, board_dir=s.dir, stage=s.stage)
    assert r.rooms == s.rooms and r.envs == s.envs
    return r


def _tiled(s, lv):
    polys = [room_polygon(z) for z in s.rooms[lv]]
    env = Polygon(s.envs[lv])
    assert sum(p.area for p in polys) == pytest.approx(env.area, abs=1e-4)
    assert not [z for z in s.rooms[lv] if z.get("void")]


def _verticals(s, lv):
    return {z["name"].split("_", 1)[1]: room_polygon(z) for z in s.rooms[lv] if z["fixed"]}


def test_a_lift_split_from_its_stair_gives_two_stacks_with_the_same_polygons(outline):
    s = outline
    x0, y0, x1, y1 = _verticals(s, "N00")["V1"].bounds
    rect = [x0, y0, round(x0 + 1.6, 4), round(y0 + 1.8, 4)]
    s.step("N00", [{"op": "add_vertical", "rect": rect, "levels": ["N00", "N01"], "inside": True}], "lift")
    a, b = _verticals(s, "N00"), _verticals(s, "N01")
    assert a["V2"].equals(box(*rect)) and a["V2"].equals(b["V2"]) and a["V1"].equals(b["V1"])
    assert a["V1"].area + a["V2"].area == pytest.approx((x1 - x0) * (y1 - y0))
    for lv in s.levels:
        _tiled(s, lv)
    _again(s)
    assert not [i for i in s.precheck("N00") if i["kind"] in ("stack", "near_storeys")]
    s.undo()
    assert set(_verticals(s, "N00")) == {"V1"}
    for bad, why in ((["N00"], [x0 - 1, y0, x0 + 1, y0 + 1]), (["N00"], [x0, (y0 + y1) / 2 - 0.5, x1, (y0 + y1) / 2 + 0.5])):
        with pytest.raises(ValueError):  # outside the stair; the stair in two pieces
            s.step("N00", [{"op": "add_vertical", "rect": why, "levels": bad, "inside": True}])
    assert s.s["steps"] == []
    s.step("N00", [{"op": "add_vertical", "rect": rect, "levels": ["N00"], "inside": True}], "only N00")
    copy = _verticals(s, "N00")["V2"]  # copied from the storey that has it
    s.step("N01", [{"op": "add_vertical", "rect": [round(v, 4) for v in copy.bounds], "levels": ["N01"], "inside": True}], "copy")
    assert _verticals(s, "N01")["V2"].equals(copy) and _verticals(s, "N01")["V1"].equals(_verticals(s, "N00")["V1"])


def test_the_storeys_a_vertical_serves(outline):
    s = outline
    assert s.stack("N00", "N00_V1") == [{"name": "N00", "approved": False, "same": True}, {"name": "N01", "approved": False, "same": True}]
    s.step("N00", [{"op": "remove_vertical", "room": "N00_V1", "levels": ["N01"]}], "only the ground floor")
    assert [x["same"] for x in s.stack("N00", "N00_V1")] == [True, False]
    _tiled(s, "N01")
    s.step("N00", [{"op": "move_vertex", "target": "N00_V1", "at": list(_verticals(s, "N00")["V1"].exterior.coords[0]),
                    "to": [v + 0.4 for v in _verticals(s, "N00")["V1"].exterior.coords[0]]}], "not a rectangle")
    ring = next(z["polygon"] for z in s.rooms["N00"] if z["fixed"])
    s.step("N00", [{"op": "add_vertical", "polygon": ring, "levels": ["N01"]}], "back, the same polygon")
    assert _verticals(s, "N01")["V1"].equals(_verticals(s, "N00")["V1"])
    _tiled(s, "N01")
    _again(s)
    with pytest.raises(ValueError):
        s.step("N00", [{"op": "add_vertical", "polygon": ring, "levels": ["N09"]}])
    s.approve("N01", True)
    assert s.stack("N00", "N00_V1")[1] == {"name": "N01", "approved": True, "same": True}
    with pytest.raises(ValueError):
        s.stack("N00", "N00_R01")


def test_jog_in_a_shared_edge():
    env = box(0, 0, 10, 6)
    make = lambda: {"A": box(0, 0, 4, 3), "B": box(0, 3, 4, 6), "C": box(4, 0, 10, 6)}
    r = make()
    assert notch_edge(r, set(), env, "x", 4, 1, 2, 4.5) == {"A", "C"}  # into C
    assert r["A"].area == pytest.approx(12.5) and r["C"].area == pytest.approx(35.5)
    r = make()
    notch_edge(r, set(), env, "x", 4, 2, 5, 5)  # two rooms behind: each takes its part
    assert r["A"].area == pytest.approx(13) and r["B"].area == pytest.approx(14)
    r = make()
    notch_edge(r, set(), env, "x", 4, 1, 2, 3.5)  # the other way: C takes it from A
    assert r["C"].area == pytest.approx(36.5) and r["A"].area == pytest.approx(11.5)
    r = make()
    notch_edge(r, set(), env, "y", 3, 1, 2, 3.4)
    assert r["A"].area == pytest.approx(12.4) and r["B"].area == pytest.approx(11.6)
    for q in (r, make()):
        assert sum(p.area for p in q.values()) == pytest.approx(60)
    for bad, why in (((set(), "x", 10, 1, 2, 9.5), "outline|edge between"), ((set(), "x", 10, 1, 2, 11), "outline"), ((set(), "x", 5, 1, 2, 5.5), "runs inside"),
                     (({"A"}, "x", 4, 1, 2, 4.5), "vertical"), (({"C"}, "x", 4, 1, 2, 4.5), "vertical"),
                     ((set(), "x", 4, 1, 1.01, 4.5), "too small"), ((set(), "x", 4, 0, 3, 0), "disappear")):
        with pytest.raises(ValueError, match=why):
            notch_edge(make(), bad[0], env, *bad[1:])
    with pytest.raises(ValueError, match="unassigned"):
        notch_edge(make(), set(), env, "x", 4, 1, 2, 4.5, {"A"})


def test_jog_is_a_step_of_the_rooms_session(rooms):
    s = rooms
    before = s.rooms["N00"]
    log = s.step("N00", [{"op": "notch_edge", "axis": "x", "c": 11.0, "lo": 5.0, "hi": 7.0, "to": 11.3}], "kitchen jog")
    assert "notch_edge" in log[0]
    a = {z["name"]: z["area"] for z in s.rooms["N00"]}
    assert a["N00_R02"] == pytest.approx(80.6) and a["N00_R03"] == pytest.approx(50.3, abs=0.01)
    _tiled(s, "N00")
    _again(s)
    s.undo()
    assert s.rooms["N00"] == before
    with pytest.raises(ValueError):
        s.step("N00", [{"op": "notch_edge", "axis": "y", "c": 13.0, "lo": 5.0, "hi": 7.0, "to": 12.5}])  # the outline
    assert s.rooms["N00"] == before and s.s["steps"] == []


def test_review_lists_lines_under_10_mm_between_storeys(outline):
    """1 mm in the stair of one storey was seen only in F3.1."""
    s = outline
    x0 = _verticals(s, "N00")["V1"].bounds[0]
    ym = _verticals(s, "N00")["V1"].centroid.y
    assert not [i for lv in s.levels for i in s.precheck(lv) if i["kind"] == "near_storeys"]
    s.step("N00", [{"op": "move_edge", "room": "N00_V1", "at": [x0, ym], "axis": "x", "to": round(x0 + 0.001, 4), "vertical": True, "only_here": True}])
    for lv in s.levels:
        it = [i for i in s.precheck(lv) if i["kind"] == "near_storeys"]
        assert len(it) == 1 and "1.0 mm" in it[0]["msg"] and it[0]["at"][0] == pytest.approx(x0, abs=0.002)


def test_review_lists_the_strips_integration_closes(synthetic_ifc_project, tmp_path):
    """Finding 20: strips of 15-20 cm were closed by integration without the modeller having seen them."""
    from bim2osm.board_server import integrate

    run_to_rooms(synthetic_ifc_project)
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    (synthetic_ifc_project / "project.json").write_text(json.dumps({**cfg, "strips_fix": {"max_gap": 0.2, "max_change": 0.1}}))
    s = _session(synthetic_ifc_project, tmp_path, "rooms")
    z = next(r for r in s.rooms["N01"] if not r["fixed"])
    ys = [p[1] for p in z["polygon"]]
    s.step("N01", [{"op": "split_path", "line": [[11.175, min(ys)], [11.175, max(ys)]]}], "17.5 cm from the line of N00")
    it = [i for lv in s.levels for i in s.precheck(lv) if i["kind"] == "strips_fix"]
    assert len(it) == 2 and "17.5 cm" in it[0]["msg"]
    for lv in s.levels:
        s.approve(lv, True)
    r = integrate(s, tmp_path / "copy")
    fixed = [e for e in json.loads((tmp_path / "copy/work/B/strips-fixed.json").read_text()) if e["fixed"]]
    assert r["strips"]["fixed"] == 1 and fixed[0]["gap_cm"] == 17.5
    assert f"{fixed[0]['move']['room']} of {fixed[0]['move']['level']}" in it[0]["msg"]
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    (synthetic_ifc_project / "project.json").write_text(json.dumps({**cfg, "strips_fix": {"enabled": False}}))
    assert not [i for i in _session(synthetic_ifc_project, tmp_path, "rooms").precheck("N01") if i["kind"] == "strips_fix"]
