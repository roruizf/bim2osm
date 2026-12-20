"""Space types from the approved programme with Revit IFC names ("ROOM:1717918") and compound rooms split by air walls
(seen on a real housing IFC at F2.3: every space came out as a generic "Room")."""

import csv
import json

from shapely.geometry import box

from bim2osm.extract import Project
from bim2osm.naming import programme_types

COLS = ["id", "display_name", "name", "storey", "candidate_type", "useful_area_m2", "merged_from"]


def _project(tmp_path):
    rows = [
        {"id": "R-N01-07", "display_name": "Room + Vestibule + Kitchen", "name": "ROOM KITCHEN + ROOM + VESTIBULE",
         "storey": "Level_02", "candidate_type": "Living room + kitchen + hall", "useful_area_m2": "36.0",
         "merged_from": "ROOM:11 + VESTIBULE:12 + KITCHEN:13"},
        {"id": "R-N01-08", "display_name": "Room", "name": "ROOM ROOM", "storey": "Level_02",
         "candidate_type": "Bedroom", "useful_area_m2": "8.0", "merged_from": ""},
        {"id": "R-N01-09", "display_name": "Room", "name": "ROOM ROOM", "storey": "Level_02",
         "candidate_type": "Bedroom", "useful_area_m2": "12.0", "merged_from": ""}]
    (tmp_path / "prog.csv").write_text("")
    with open(tmp_path / "prog.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, COLS)
        w.writeheader()
        w.writerows(rows)
    sq = lambda x0, y0, x1, y1: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    spaces = [
        {"name": "ROOM:11", "long_name": "ROOM", "level": "N01", "kind": "room", "area": 20.0, "polygon": sq(0, 0, 5, 4)},
        {"name": "VESTIBULE:12", "long_name": "VESTIBULE", "level": "N01", "kind": "room", "area": 8.0, "polygon": sq(5, 0, 7, 4)},
        {"name": "KITCHEN:13", "long_name": "KITCHEN", "level": "N01", "kind": "room", "area": 8.0, "polygon": sq(7, 0, 9, 4)},
        {"name": "ROOM:14", "long_name": "ROOM", "level": "N01", "kind": "room", "area": 8.0, "polygon": sq(0, 5, 2, 9)},
        {"name": "ROOM:15", "long_name": "ROOM", "level": "N01", "kind": "room", "area": 12.0, "polygon": sq(3, 5, 6, 9)}]
    (tmp_path / "spaces.json").write_text(json.dumps(spaces))
    cfg = {"ifcplan": {"levels": {"N01": "Level_02"}},
           "space_types": {"from_programme": {"programme": "prog.csv", "spaces": "spaces.json"}},
           "programme": {"merge": {"area_types": {"KITCHEN": "Kitchen", "ROOM": "Living room + hall",
                                                  "VESTIBULE": "Living room + hall"}}}}
    return Project(root=tmp_path, cfg=cfg)


def test_revit_names_and_split_compound_room(tmp_path):
    p = _project(tmp_path)
    rooms = {"N01_R01": ("N01", box(0, 0, 7, 4), False), "N01_R02": ("N01", box(7, 0, 9, 4), False),  # split by an air wall
             "N01_R03": ("N01", box(0, 5, 2, 9), False), "N01_R04": ("N01", box(3, 5, 6, 9), False)}
    t = {k: v[0] for k, v in programme_types(p, rooms).items()}
    assert t == {"N01_R01": "Living room + hall", "N01_R02": "Kitchen", "N01_R03": "Bedroom", "N01_R04": "Bedroom"}


def test_unsplit_compound_room_keeps_its_type(tmp_path):
    p = _project(tmp_path)
    t = programme_types(p, {"N01_R01": ("N01", box(0, 0, 9, 4), False)})
    assert t["N01_R01"][0] == "Living room + kitchen + hall"


def test_a_corridor_cut_off_a_stair_is_a_corridor(tmp_path):
    p = _project(tmp_path)
    spaces = json.loads((tmp_path / "spaces.json").read_text()) + [
        {"name": "STAIRCASE:20", "long_name": "STAIRCASE", "level": "N01", "kind": "vertical", "area": 20.0,
         "polygon": [[10, 0], [15, 0], [15, 4], [10, 4]]}]
    (tmp_path / "spaces.json").write_text(json.dumps(spaces))
    with open(tmp_path / "prog.csv", "a", newline="", encoding="utf-8-sig") as f:
        csv.DictWriter(f, COLS).writerow({"id": "R-N01-01", "display_name": "Staircase", "name": "STAIRCASE STAIRCASE",
                                          "storey": "Level_02", "candidate_type": "Stair", "useful_area_m2": "20.0",
                                          "merged_from": ""})
    t = programme_types(p, {"N01_R01": ("N01", box(10, 0, 13, 4), True), "N01_R02": ("N01", box(13, 0, 15, 4), False)})
    assert t["N01_R01"][0] == "Stair" and t["N01_R02"][:2] == ("Corridor", "Corridor")


def _verticals(monkeypatch, rows):
    """Programme vertical rows as `programme.build` would give them (Phase D3): [(id, type, level, box, derived)]."""
    from bim2osm import naming

    monkeypatch.setattr(naming, "programme_vertical_rows", lambda project, approved=None: [
        {"id": i, "candidate_type": t, "display_name": t, "name": t, "level": lv, "polygon": q, "derived": d,
         "approved": True} for i, t, lv, q, d in rows])


def test_vertical_type_comes_from_its_programme_row(tmp_path, monkeypatch):
    """D3: a lift of 11.88 m2 whose programme row is Lift is a Lift, not a Stair by area; a small
    vertical whose programme row is Stair is a Stair; with no programme row, the area rule as before."""
    p = _project(tmp_path)
    spaces = json.loads((tmp_path / "spaces.json").read_text()) + [
        {"name": "STAIRCASE:20", "long_name": "STAIRCASE", "level": "N01", "kind": "vertical", "area": 6.0,
         "polygon": [[10, 0], [13, 0], [13, 2], [10, 2]]}]
    (tmp_path / "spaces.json").write_text(json.dumps(spaces))
    with open(tmp_path / "prog.csv", "a", newline="", encoding="utf-8-sig") as f:
        csv.DictWriter(f, COLS).writerow({"id": "R-N01-01", "display_name": "Staircase", "name": "STAIRCASE STAIRCASE",
                                          "storey": "Level_02", "candidate_type": "Stair", "useful_area_m2": "6.0",
                                          "merged_from": ""})
    lift_q = box(20, 0, 23.3, 3.6)  # 11.88 m2
    rooms = {"N01_V1": ("N01", lift_q, True), "N01_V2": ("N01", box(10, 0, 13, 2), True),
             "N01_V3": ("N01", box(30, 0, 32, 2), True), "N01_V4": ("N01", box(40, 0, 41, 2), True)}
    _verticals(monkeypatch, [("R-N01-05", "Lift", "N01", box(20, 0, 23.3, 3.6), True),   # D1a polygon row
                             ("R-N01-01", "Stair", "N01", box(10, 0, 13, 2), False),
                             ("R-N01-06", "Lift", "N01", box(40, 0, 41, 2), False)])
    t = programme_types(p, rooms)
    assert t["N01_V1"] == ("Lift", "Lift", "programme R-N01-05 Lift (vertical element, 11.88 m2)")
    assert t["N01_V2"][0] == "Stair" and t["N01_V2"][2] == "programme R-N01-01 (IFC STAIRCASE:20 STAIRCASE)"
    assert t["N01_V3"] == ("Lift", "Lift", "vertical element < 8 m2")  # no programme row: area rule
    assert t["N01_V4"] == ("Lift", "Lift", "vertical element < 8 m2")  # both rules agree: today's output
    # a derived Stair row (no IfcSpace on this storey) gives its own type
    _verticals(monkeypatch, [("R-N01-07", "Stair", "N01", box(30, 0, 32, 2), True)])
    assert programme_types(p, {"N01_V3": ("N01", box(30, 0, 32, 2), True)})["N01_V3"] == (
        "Stair", "Stair", "programme R-N01-07 (derived vertical)")
    # a row that overlaps the vertical by less than half (IoU < 0.5) is not its row: area rule
    _verticals(monkeypatch, [("R-N01-08", "Stair", "N01", box(30, 0, 40, 2), False)])
    assert programme_types(p, {"N01_V3": ("N01", box(30, 0, 32, 2), True)})["N01_V3"][0] == "Lift"


def test_expand_copy_from_reads_lift_or_stair_from_the_programme_row():
    """`add_vertical copy_from kind: lift|stair` (D3): the F1.1 row named in the vertical's source decides, then area."""
    from types import SimpleNamespace

    from bim2osm.board_server import _expand

    sq = lambda x0, y0, x1, y1: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    rooms = [{"name": "N00_V1", "polygon": sq(0, 0, 3.3, 3.6), "fixed": True, "source": "vertical (F1.1 R-N00-05 Lift)"},
             {"name": "N00_V2", "polygon": sq(5, 0, 7, 2), "fixed": True, "source": "vertical (F1.1 R-N00-01 Stair)"},
             {"name": "N00_V3", "polygon": sq(9, 0, 10, 2), "fixed": True, "source": "vertical (stage B)"},
             {"name": "N00_R01", "polygon": sq(0, 5, 10, 9), "fixed": False}]
    s = SimpleNamespace(rooms={"N00": rooms}, project=SimpleNamespace(cfg={}))
    got = lambda kind: [o["copied_from"] for o in _expand(s, "N01", {"op": "add_vertical", "copy_from": "N00",
                                                                     "kind": kind})]
    assert got("lift") == ["N00 V1", "N00 V3"]  # 11.88 m2 Lift row; 2 m2 with no row (area rule)
    assert got("stair") == ["N00 V2"]           # 4 m2 Stair row
    assert got("all") == ["N00 V1", "N00 V2", "N00 V3"]


def test_lift_type_is_the_whole_type_name():
    """D3: the default `lift_type` matches the whole programme type name: a "Lift lobby" vertical is not a lift."""
    from bim2osm.naming import is_lift_type

    assert all(is_lift_type(t) for t in ("Lift", "lifts", "Elevator", " Lift "))
    assert not any(is_lift_type(t) for t in ("Lift lobby", "Lift and service lobby", "Stair", "Lift shaft", ""))
    assert is_lift_type("Lift shaft", r"(?i)^lift( shaft)?$")  # configurable (space_types.from_programme.lift_type)


def test_expand_lift_lobby_is_not_a_lift():
    from types import SimpleNamespace

    from bim2osm.board_server import _expand

    rooms = [{"name": "N00_V1", "polygon": [[0, 0], [2, 0], [2, 2], [0, 2]], "fixed": True,
              "source": "vertical (F1.1 R-N00-06 Lift lobby)"}]
    s = SimpleNamespace(rooms={"N00": rooms}, project=SimpleNamespace(cfg={}))
    got = lambda kind: [o["copied_from"] for o in _expand(s, "N01", {"op": "add_vertical", "copy_from": "N00",
                                                                     "kind": kind})]
    assert got("stair") == ["N00 V1"]  # 4 m2, but its row is not a lift
    import pytest

    with pytest.raises(ValueError, match="no vertical element of kind 'lift'"):
        got("lift")


def test_unbuildable_programme_warns_and_types_as_before(tmp_path, monkeypatch, capsys):
    """D3: when `programme.build` fails, a warning, and exactly the typing before D3 (area rule, then the approved
    programme), never silently."""
    from bim2osm import programme

    p = _project(tmp_path)
    rooms = {"N01_R01": ("N01", box(0, 0, 7, 4), False), "N01_V1": ("N01", box(30, 0, 32, 2), True),
             "N01_R03": ("N01", box(0, 5, 2, 9), False)}

    def boom(project):
        raise ValueError("programme.derived[0]: unknown storey N09")
    monkeypatch.setattr(programme, "build", boom)
    t = programme_types(p, rooms)
    out = capsys.readouterr().out
    assert "naming: WARNING the phase 2 programme cannot be built (programme.derived[0]: unknown storey N09)" in out
    assert t["N01_V1"] == ("Lift", "Lift", "vertical element < 8 m2") and t["N01_R03"][0] == "Bedroom"


def test_from_programme_empty_dict_is_on_with_defaults(tmp_path, monkeypatch):
    """Second validation #10: `space_types.from_programme: {}` is on with every default; only absent or null is off."""
    from bim2osm import naming, preview3d
    from bim2osm.layout import from_programme

    assert from_programme({"space_types": {"from_programme": {}}}) == {}
    assert from_programme({"space_types": {"from_programme": None}}) is None
    assert from_programme({"space_types": {}}) is None and from_programme({}) is None
    monkeypatch.setattr(naming, "programme_types", lambda project, rooms: {k: ("Office", k, "why") for k in rooms})
    spaces, levels = [{"id": "s1", "level": 0, "poly": box(0, 0, 1, 1)}], [{"name": "N00"}]
    where = {"s1": {"fixed": False, "void": False}}
    for fp, typed in (({}, {"s1": "Office"}), ({"lift_max_m2": 8}, {"s1": "Office"}), (None, {})):
        p = Project(root=tmp_path, cfg={"space_types": {"from_programme": fp}})
        assert preview3d.room_types(p, spaces, levels, where) == typed
    monkeypatch.undo()
    p = _project(tmp_path)  # programme_types with {}: the approved programme and spaces.json at their defaults
    rooms = {"N01_R01": ("N01", box(0, 0, 7, 4), False), "N01_R02": ("N01", box(7, 0, 9, 4), False)}
    explicit = programme_types(p, rooms)
    (tmp_path / "method/F1/r1").mkdir(parents=True)
    (tmp_path / "prog.csv").rename(tmp_path / "method/F1/r1/programme.csv")
    (p.work / "A/ifcplan").mkdir(parents=True)
    (tmp_path / "spaces.json").rename(p.work / "A/ifcplan/spaces.json")
    p.cfg["space_types"]["from_programme"] = {}
    assert programme_types(p, rooms) == explicit
