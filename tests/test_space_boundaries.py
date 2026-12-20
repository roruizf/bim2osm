"""Helper IfcSpace (area objects, turning circles, zones) proposed as not rooms (ifcplan): from the space boundaries
(no IfcRelSpaceBoundary and at least half of the footprint on spaces of the storey that have them), or, when the IFC has
no space boundaries at all, from the overlap (at least half of the footprint on smaller spaces of the storey)."""

import hashlib
import json
import re

import pytest
from fixtures.synthetic_ifc import SIZE, SPACES, project_cfg
from shapely.geometry import box
from shapely.ops import unary_union

pytest.importorskip("ifcopenshell.api")

from bim2osm import ifcplan, programme
from bim2osm.extract import Project

ROOMS = ("01", "02", "03", "11", "13")
OUTLINE = SIZE[0] * SIZE[1]


def _project(tmp_path, spaces=SPACES, bounded=ROOMS, boundary_class="IfcRelSpaceBoundary", **ifc):
    """The synthetic project without room_exclude, and its ifcplan settings."""
    from fixtures.synthetic_ifc import make_ifc

    path = make_ifc(tmp_path / "inputs" / "ifc" / "model.ifc", spaces, bounded, boundary_class)
    cfg = project_cfg("inputs/ifc/model.ifc", hashlib.sha256(path.read_bytes()).hexdigest())
    del cfg["ifcplan"]["room_exclude"]
    cfg["ifcplan"].update(ifc)
    (tmp_path / "project.json").write_text(json.dumps(cfg, indent=2))
    return tmp_path


def _run(root):
    meta = ifcplan.build(Project.load(root))
    return meta, {s["name"]: s for s in json.loads((root / "work/A/ifcplan/spaces.json").read_text())}


def _kinds(spaces):
    return {n: s["kind"] for n, s in spaces.items()}


def _about(meta):
    return [w for w in meta["warnings"] if "no space boundaries" in w]


ALL_ROOMS = {"01": "room", "02": "room", "03": "vertical", "11": "room", "13": "vertical"}
HELPERS = {"GFA-0": "excluded", "GFA-1": "excluded", "TSTO1": "excluded"}


@pytest.mark.parametrize("cls", ["IfcRelSpaceBoundary", "IfcRelSpaceBoundary2ndLevel"])
def test_helpers_are_proposed_as_not_rooms(tmp_path, cls):
    root = _project(tmp_path, boundary_class=cls)
    meta, spaces = _run(root)
    assert _kinds(spaces) == ALL_ROOMS | HELPERS
    cover = (7.6 + 4.4 + 3.0) * 9.4
    assert spaces["GFA-0"]["excluded_by"] == "space_boundaries"
    assert spaces["GFA-0"]["boundary_overlap"] == round(cover / OUTLINE, 2)
    assert spaces["TSTO1"]["boundary_overlap"] == round(cover / (15.4 * 9.4), 2)
    assert "excluded_by" not in spaces["01"]
    (line,) = _about(meta)
    assert line.startswith("3 space(s) proposed as not rooms") and "N00 2, N01 1: GFA x2, TSTO Tenant zone" in line
    assert meta["levels"]["N00"]["spaces"] == {"room": 2, "vertical": 1, "excluded": 2}
    assert json.loads((root / "work/A/ifcplan/ifcplan.json").read_text())["warnings"] == meta["warnings"]
    assert "room_exclude" not in json.loads((root / "project.json").read_text())["ifcplan"]


def test_room_without_boundaries_and_without_overlap_is_kept_with_a_warning(tmp_path):
    meta, spaces = _run(_project(tmp_path, bounded=("01", "03", "11", "13")))  # 02 MEETING: none
    assert spaces["02"]["kind"] == "room" and "excluded_by" not in spaces["02"]
    kept = [w for w in _about(meta) if "kept: check" in w]
    assert kept == ["1 space(s) with no space boundaries, kept: check (not a room: ifcplan.room_exclude): N00 1: MEETING"]


def test_overlap_threshold():
    space = lambda g, poly, kind="room", **k: {"guid": g, "name": g, "long_name": None, "object_type": None,
                                               "kind": kind, "polygon": poly, **k}
    room = box(0, 0, 10, 10)

    def mark(poly, overlap=ifcplan.BOUNDARY_OVERLAP):
        s = space("z", poly)
        kept = ifcplan.mark_helper_spaces([space("a", room), s], {"a"}, overlap, re.compile(r"(?!)"))
        assert (kept == [s]) == (s["kind"] == "room")
        return s

    assert ifcplan.BOUNDARY_OVERLAP == 0.5
    assert mark(box(5, 0, 15.1, 10))["kind"] == "room"  # 49.5 %
    at = mark(box(5, 0, 15, 10))
    assert (at["kind"], at["excluded_by"], at["boundary_overlap"]) == ("excluded", "space_boundaries", 0.5)
    assert mark(box(5, 0, 14.9, 10))["kind"] == "excluded"  # 50.5 %
    assert mark(box(5, 0, 14.9, 10), 0.6)["kind"] == "room"
    none = space("n", None)  # no footprint: not touched, not listed
    assert ifcplan.mark_helper_spaces([space("a", room), none], {"a"}, 0.5, re.compile(r"(?!)")) == []
    assert none["kind"] == "room"


def test_boundaries_of_another_storey_do_not_count(tmp_path):
    meta, spaces = _run(_project(tmp_path, bounded=("01", "02", "03")))
    assert (spaces["GFA-0"]["kind"], spaces["GFA-1"]["kind"], spaces["11"]["kind"]) == ("excluded", "room", "room")
    assert any("room_exclude): N01 2: " in w for w in _about(meta))


def test_boundary_overlap_key(tmp_path):
    _, spaces = _run(_project(tmp_path, boundary_overlap=0.95))
    assert (spaces["GFA-0"]["kind"], spaces["TSTO1"]["kind"]) == ("room", "excluded")


@pytest.mark.parametrize("bounded", [(), ROOMS])
def test_switched_off_nothing_changes(tmp_path, bounded):
    meta, spaces = _run(_project(tmp_path, bounded=bounded, boundary_filter=False, boundary_overlap=None))
    assert _kinds(spaces) == ALL_ROOMS | dict.fromkeys(HELPERS, "room")
    assert _about(meta) == [] and not any("excluded_by" in s for s in spaces.values())
    assert all(list(s)[:8] == ["guid", "name", "long_name", "object_type", "kind", "qto_net_floor_area",
                               "occupancy_type", "z_min"] for s in spaces.values())


def test_without_any_boundaries_the_larger_spaces_over_smaller_ones_are_proposed(tmp_path):
    meta, spaces = _run(_project(tmp_path, bounded=()))
    assert _kinds(spaces) == ALL_ROOMS | HELPERS
    assert {n: s.get("excluded_by") for n, s in spaces.items() if n in HELPERS} == dict.fromkeys(HELPERS, "overlap")
    assert spaces["GFA-0"]["boundary_overlap"] == round(15.4 * 9.4 / OUTLINE, 2)  # on TSTO1, smaller, over the rooms
    assert spaces["TSTO1"]["boundary_overlap"] == round((7.6 + 4.4 + 3.0) * 9.4 / (15.4 * 9.4), 2)
    assert spaces["GFA-1"]["boundary_overlap"] == round((12.2 + 3.0) * 9.4 / OUTLINE, 2)
    (line,) = _about(meta)
    assert line.startswith("3 space(s) proposed as not rooms (the IFC has no space boundaries")
    assert "N00 2, N01 1: GFA x2, TSTO Tenant zone" in line
    assert meta["levels"]["N00"]["spaces"] == {"room": 2, "vertical": 1, "excluded": 2}


def test_without_any_boundaries_room_keep_gives_the_content_of_the_filter_off(tmp_path):
    root = _project(tmp_path, bounded=(), room_keep=r"^TSTO|\| GFA \|")
    _run(root)  # the first run writes the levels of project.json, with their own warnings
    meta, spaces = _run(root)
    cfg = json.loads((root / "project.json").read_text())
    cfg["ifcplan"]["boundary_filter"] = False
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    assert _run(root) == (meta, spaces)


def _space(g, poly, kind="room", name=None):
    return {"guid": g, "name": name or g, "long_name": None, "object_type": None, "kind": kind, "polygon": poly}


def _overlap(*spaces, keep=r"(?!)"):
    dup = ifcplan.mark_overlapping_spaces(list(spaces), ifcplan.BOUNDARY_OVERLAP, re.compile(keep))
    return {s["guid"]: s["kind"] for s in spaces}, {(a["guid"], b["guid"]) for a, b in dup}


def test_overlap_helper_over_three_rooms():
    rooms = [_space(f"r{i}", box(4 * i, 0, 4 * i + 3.8, 5)) for i in range(3)]
    helper = _space("h", box(0, 0, 12, 5))
    kinds, dup = _overlap(*rooms, helper)
    assert kinds == {"r0": "room", "r1": "room", "r2": "room", "h": "excluded"} and dup == set()
    assert (helper["excluded_by"], helper["boundary_overlap"]) == ("overlap", 0.95)
    assert "excluded_by" not in rooms[0]
    kinds, _ = _overlap(*rooms[:2], _space("s", box(8, 0, 11.8, 5), "vertical"), _space("h", box(0, 0, 12, 5)))
    assert kinds["h"] == "excluded"  # a stair under the helper counts as a smaller space
    assert _overlap(*rooms, _space("h", box(0, 0, 12, 5)), keep=r"^h \|")[0]["h"] == "room"


def test_overlap_equal_duplicates_are_both_kept_with_a_warning():
    a, b = _space("a", box(0, 0, 10, 5)), _space("b", box(0, 0, 10, 4.98))  # 0.4 % apart: the same size
    kinds, dup = _overlap(a, b, _space("x", box(20, 0, 22, 2)))
    assert kinds == {"a": "room", "b": "room", "x": "room"} and dup == {("a", "b")}
    kinds, dup = _overlap(_space("a", box(0, 0, 10, 5)), _space("b", box(0, 0, 10, 4.94)))  # 1.2 % larger: a helper
    assert kinds == {"a": "excluded", "b": "room"} and dup == set()
    lines = ifcplan.boundary_warnings({"N00": {"spaces": [a, b], "duplicates": [(a, b)]}})
    assert lines == ["2 space(s) on another of the same size (duplicates), both kept: check: N00 2: a, b"]
    c = _space("c", box(0, 0, 10, 4.99))  # three copies: three pairs, still three spaces in the warning
    lines = ifcplan.boundary_warnings({"N00": {"spaces": [a, b, c], "duplicates": [(a, b), (a, c), (b, c)]}})
    assert lines == ["3 space(s) on another of the same size (duplicates), both kept: check: N00 3: a, b, c"]


def test_overlap_hall_with_rooms_inside_is_kept():
    hall, room = _space("hall", box(0, 0, 20, 10)), _space("r", box(2, 2, 8, 8))  # the room covers 18 % of the hall
    assert _overlap(hall, room) == ({"hall": "room", "r": "room"}, set())
    rooms = [_space(f"r{i}", box(1 + 5 * i, 1, 4.5 + 5 * i, 9)) for i in range(4)]  # 56 % of the hull, in its holes
    holed = _space("hall", box(0, 0, 20, 10).difference(unary_union([r["polygon"] for r in rooms])))
    assert _overlap(holed, *rooms)[0] == {"hall": "room", "r0": "room", "r1": "room", "r2": "room", "r3": "room"}
    drawn_over = _space("hall", box(0, 0, 20, 10))  # the same hall drawn over its rooms: a helper by the rule
    assert _overlap(drawn_over, *rooms)[0]["hall"] == "excluded"


def test_overlap_a_room_inside_a_larger_space_is_kept():
    kinds, _ = _overlap(_space("big", box(0, 0, 10, 10)), _space("in", box(0, 0, 9, 9)))
    assert kinds == {"big": "excluded", "in": "room"}


def test_room_keep_rescues(tmp_path):
    meta, spaces = _run(_project(tmp_path, room_keep=r"^TSTO|\| GFA \|"))
    assert _kinds(spaces) == ALL_ROOMS | dict.fromkeys(HELPERS, "room") and _about(meta) == []


def test_vertical_is_never_excluded(tmp_path):
    spaces = (*SPACES, ("S", "STAIRCASE", "L0", (1.0, 1.0, 3.0, 3.0)))  # inside 01, no boundaries
    meta, got = _run(_project(tmp_path, spaces))
    assert got["S"]["kind"] == "vertical" and "excluded_by" not in got["S"]
    assert not any("kept" in w for w in _about(meta))


def test_room_exclude_goes_first(tmp_path):
    meta, spaces = _run(_project(tmp_path, room_exclude="^(GFA|02)"))
    assert spaces["GFA-0"]["kind"] == spaces["02"]["kind"] == "excluded"  # 02 has boundaries: the regex decides
    assert "excluded_by" not in spaces["GFA-0"] and spaces["TSTO1"]["excluded_by"] == "space_boundaries"
    assert _about(meta)[0].startswith("1 space(s) proposed as not rooms")
    meta, _ = _run(_project(tmp_path / "all", room_exclude="^(GFA|TSTO)"))
    assert _about(meta) == []  # everything the rule would propose is excluded by hand already


def test_outline_is_drawn_without_the_helpers(tmp_path):
    spaces = (*SPACES[:5], ("GFA-0", "GFA", "L0", (0.0, 0.0, 24.0, 10.0)))  # an area object past the facade
    meta, got = _run(_project(tmp_path / "on", spaces))
    assert got["GFA-0"]["kind"] == "excluded" and got["GFA-0"]["boundary_overlap"] < 0.6
    assert meta["levels"]["N00"]["outline_area"] == pytest.approx(OUTLINE, rel=0.002)
    meta, _ = _run(_project(tmp_path / "off", spaces, boundary_filter=False))
    assert meta["levels"]["N00"]["outline_area"] == pytest.approx(240.0, rel=0.002)


def test_programme_reason_and_readers_of_the_exclusions(tmp_path):
    root = _project(tmp_path)
    cfg = json.loads((root / "project.json").read_text())
    cfg["programme"] = {"types": {"OFFICE": "Office", "MEETING": "Meeting", "OPEN OFFICE": "Office", "STAIRCASE": "Stair"},
                        "definitions": {"Office": "o", "Meeting": "m", "Stair": "s"},
                        "exclude_reasons": [{"match": "^TSTO", "reason": "Tenant zone"}],
                        "apartments": {"match": "Tenant zone", "label": r"TSTO\d+"}}
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    _run(root)
    res = programme.write(Project.load(root))
    reasons = {e["name"]: e["reason"] for e in res["excluded"]}
    assert reasons["TSTO1"] == "Tenant zone"  # the project's own reason wins
    assert reasons["GFA-0"] == ("Helper space: the IFC gives it no space boundaries "
                                "(88 % of it lies on rooms that have them)")
    c = res["checks"]
    assert c["ok"] and c["exclusions_without_reason"] == [] and c["coverage_ok"] and c["excluded"] == 3
    assert [x["gfa_objects_m2"] for x in res["recon"]] == [160.0, 160.0]  # area objects still reconcile the storeys
    assert {r["apartment"] for r in res["rows"] if r["_level"] == "N00"} == {"TSTO1"}  # zone objects still label rooms
    assert list(res["excluded"][0]) == ["level", "name", "long_name", "object_type", "area", "guid", "reason"]
    assert (res["out"] / "programme.xlsx").exists()
    page = (res["out"] / "review.html").read_text()
    assert "Helper space: the IFC gives it no space boundaries" in page


def test_programme_reason_of_the_overlap_proposal(tmp_path):
    root = _project(tmp_path, bounded=())
    cfg = json.loads((root / "project.json").read_text())
    cfg["programme"] = {"types": {"OFFICE": "Office", "MEETING": "Meeting", "OPEN OFFICE": "Office", "STAIRCASE": "Stair"},
                        "definitions": {"Office": "o", "Meeting": "m", "Stair": "s"}}
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    _run(root)
    res = programme.write(Project.load(root))
    reasons = {e["name"]: e["reason"] for e in res["excluded"]}
    assert reasons["GFA-0"] == ("Helper space: drawn over smaller spaces of its storey "
                                "(90 % of it lies on them; the IFC has no space boundaries)")
    assert res["checks"]["exclusions_without_reason"] == [] and res["checks"]["excluded"] == 3
