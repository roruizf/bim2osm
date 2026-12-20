"""Model check of the third tab (M20b): each kind found on a synthetic case, one entry per cause, what was accepted apart,
and no way to improve that was not made on a copy and did not work. On the two real projects: the same small pieces as the
audit, the same list every time."""

import json
import shutil

import pytest
from conftest import case
from fixtures.synthetic_ifc import run_to_rooms
from shapely.geometry import Polygon, box

from bim2osm import audit, model_check, preview3d
from bim2osm.rooms import room_polygon


@pytest.fixture
def pair(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    p = Project.load(synthetic_ifc_project)
    return Session(p, board_dir=tmp_path / "o", stage="outline"), Session(p, board_dir=tmp_path / "r")


class Now:
    """The preview and the check of two sessions as they are."""

    def __init__(self, outline, rooms=None):
        self.o, self.r, self.keep = outline, rooms, {}
        self.data = preview3d.build(outline.project, outline, rooms, self.keep)
        self.check = model_check.find(outline, rooms, self.data, self.keep)
        self.entries = self.check["entries"]

    def of(self, kind, **match):
        return [e for e in self.entries if e["kind"] == kind and all(e[k] == v for k, v in match.items())]

    def pair(self, axis, c1, c2):
        return [e for e in self.entries if any(p["axis"] == axis and abs(p["c"][0] - c1) < 0.01 and abs(p["c"][1] - c2) < 0.01 for p in e["pairs"])]

    def improve(self, e):
        return model_check.improve(self.o.project, self.o, self.r, self.data, self.keep, self.check, e["id"])


def _cut(s, lv, x):
    s.step(lv, [{"op": "split_path", "line": [[x, 3.0], [x, 13.0]]}], "two rooms")


def test_two_lines_between_storeys_are_one_entry_and_moving_one_works(pair):
    o, s = pair
    _cut(s, "N01", 11.3)  # N00 has a line at 11.0: a strip of 0.30 m, 10 m long, cut in two by a wall of N00
    s.step("N00", [{"op": "split_path", "line": [[3.0, 8.0], [11.0, 8.0]]}], "two rooms more")
    n = Now(o, s)
    (e,) = n.pair("x", 11.0, 11.3)
    assert e["kind"] == "lines" and e["group"] == "better" and e["between"] and e["st"] == ["N00", "N01"] and not e["acc"] and not e["f21"]
    assert e["n"] == 1 and e["m2"] == pytest.approx(3.0) and e["d"] == pytest.approx(0.3)
    assert e["go"] == {"stage": "rooms", "level": "N01", "at": e["at"], "size": e["go"]["size"], "names": ["N01_R02"], "show": ["below"]}
    way = n.improve(e)
    assert len(way["moves"]) == 1 and way["moves"][0]["do"] == "line" and not way["f21"] and abs(max(way["change"].values(), key=abs)) <= model_check.MAX_CHANGE
    m = way["moves"][0]  # made by the modeller, it does what it says
    s.step(m["level"], [{"op": "move_line", "at": [m["from"], 8.5], "axis": "x", "to": m["to"]}], "as proposed")
    after = Now(o, s)
    assert not after.pair("x", 11.0, 11.3) and len(after.entries) < len(n.entries)
    # the pieces a wall across cuts are the same cause
    s.undo()
    s.step("N01", [{"op": "split_path", "line": [[3.0, 8.0], [11.3, 8.0]]}], "a wall across")
    (e,) = Now(o, s).pair("x", 11.0, 11.3)
    assert e["n"] == 2 and e["m2"] == pytest.approx(3.0)


def test_a_jog_its_walls_and_its_strips_are_one_entry(pair):
    o, s = pair
    s.step("N00", [{"op": "notch_edge", "axis": "x", "c": 11.0, "lo": 5.0, "hi": 7.0, "to": 11.3}], "a jog")
    n = Now(o, s)
    (e,) = n.pair("x", 11.0, 11.3)
    assert e["kind"] == "jog" and e["n"] == 2 and e["st"] == ["N00"] and not e["f21"]  # its two short walls
    way = n.improve(e)
    assert [m["do"] for m in way["moves"]] == ["line"] and way["moves"][0]["to"] in (11.0, 11.3)
    m = way["moves"][0]
    s.step("N00", [{"op": "move_line", "at": [m["from"], 6.0], "axis": "x", "to": m["to"]}], "as proposed")
    assert not Now(o, s).pair("x", 11.0, 11.3)


def test_a_small_exterior_wall_belongs_to_the_outline(pair):
    o, _ = pair  # F2.1 open: the outline
    for lv in o.levels:
        o.step(lv, [{"op": "envelope_notch", "axis": "y", "c": 13.0, "lo": 3.0, "hi": 10.0, "to": 12.6}], "a jog of 0.40 m")
    n = Now(o)
    assert n.data["kind"] == "outlines"
    (e,) = n.pair("y", 12.6, 13.0)
    assert e["kind"] == "jog" and e["f21"] and e["st"] == ["N00", "N01"] and e["n"] == 2 and e["go"]["stage"] == "outline"
    way = n.improve(e)
    assert way["f21"] and {m["do"] for m in way["moves"]} == {"outline"} and {m["level"] for m in way["moves"]} == {"N00", "N01"}
    for m in way["moves"]:
        edge = next(ln for ln in model_check.Check(o, None, n.data, n.keep).lines(m["level"]) if ln[0] == "y" and ln[5] == "outline" and abs(ln[1] - m["from"]) < 1e-3)
        o.step(m["level"], [{"op": "move_envelope_edge", "axis": "y", "at": [(edge[2] + edge[3]) / 2, edge[1]], "to": m["to"]}], "as proposed")
    assert not Now(o).pair("y", 12.6, 13.0)


def test_a_vertical_out_of_line_is_one_entry_with_its_edges(pair):
    o, s = pair
    s.step("N01", [{"op": "move_edge", "room": "N01_R01", "axis": "x", "at": [15.7, 8.0], "to": 15.5, "vertical": True, "only_here": True},
                   {"op": "move_edge", "room": "N01_R01", "axis": "y", "at": [17.0, 12.7], "to": 12.5, "vertical": True, "only_here": True}], "another stair")
    n = Now(o, s)
    (e,) = n.of("stack")
    assert e["f21"] and e["st"] == ["N00", "N01"] and {"N00_R01", "N01_R01"} <= set(e["rooms"]) and {p["axis"] for p in e["pairs"]} == {"x", "y"}
    assert e["n"] >= 2 and any(k.startswith("stack|") for k in e["items"])  # the observation of Review is in it


def test_a_vertical_beside_the_outline_and_moving_its_edge(pair):
    o, s = pair  # the stair ends 0.30 m before the outline (x 18.7 and 19.0): a strip of room on both storeys
    n = Now(o, s)
    (e,) = n.pair("x", 18.7, 19.0)
    assert e["f21"] and e["st"] == ["N00", "N01"] and e["go"]["stage"] == "outline"
    way = n.improve(e)
    assert way["f21"] and [(m["do"], m["level"], m["to"], m["rooms"]) for m in way["moves"]] == [("vertical", "N00", 19.0, ["N00_V1"])]  # its name in F2.1
    for x, room in ((o, "N00_V1"), (s, "N00_R01")):
        x.step("N00", [{"op": "move_edge", "room": room, "axis": "x", "at": [18.7, 8.0], "to": 19.0, "vertical": True}], "as proposed")
    assert not Now(o, s).pair("x", 18.7, 19.0)


def test_a_step_of_a_vertical_and_of_heights(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    f = synthetic_ifc_project / "project.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), "room_heights": [{"level": "N01", "at": [5.0, 8.0], "height": 2.7}]}))
    p = Project.load(synthetic_ifc_project)
    o, s = Session(p, board_dir=tmp_path / "o", stage="outline"), Session(p, board_dir=tmp_path / "r")
    _cut(s, "N01", 11.0)
    (e,) = Now(o, s).of("step")
    assert e["f21"] and e["d"] == pytest.approx(0.3) and e["n"] >= 1
    o.step("N00", [{"op": "add_vertical", "polygon": [[6, 6], [9, 6], [9, 8.6], [8.6, 8.6], [8.6, 9], [6, 9]], "levels": ["N00", "N01"]}], "a shaft with a small step")
    (e,) = Now(o).of("corner")
    assert e["f21"] and e["n"] >= 4 and e["st"] == ["N00", "N01"] and {model_check._short(r) for r in e["rooms"]} == {"V2"}


def test_narrow_rooms_and_merging_them(pair):
    o, s = pair
    _cut(s, "N01", 11.0)
    _cut(s, "N01", 10.0)
    n = Now(o, s)
    (e,) = n.of("narrow")
    assert e["d"] == pytest.approx(1.0, abs=0.01) and e["st"] == ["N01"] and len(e["rooms"]) == 1 and e["m2"] == pytest.approx(10.0)
    way = n.improve(e)
    assert [m["do"] for m in way["moves"]] == ["merge"]
    s.step("N01", [{"op": "merge", "rooms": way["moves"][0]["rooms"]}], "as proposed")
    assert not Now(o, s).of("narrow")


def test_what_the_integration_closes_and_what_was_accepted(pair):
    o, s = pair
    _cut(s, "N01", 11.1)  # 10 cm from the line of N00: Review says it, the integration closes it
    n = Now(o, s)
    (e,) = n.pair("x", 11.0, 11.1)
    assert e["kind"] == "closing" and e["n"] == 0 and e["closing"] and any(k.startswith("strips_fix|") for k in e["items"])
    way = n.improve(e)  # the same move, made by the modeller now
    assert way["moves"][0] == {"do": "line", "level": "N01", "axis": "x", "from": 11.1, "to": 11.0, "rooms": [e["closing"][0]["level"] + "_" + e["closing"][0]["room"]]}
    was = n.check["counts"]
    for lv in s.levels:
        s.approve(lv, True, [{"key": i["key"], "msg": i["en"]} for i in s.precheck(lv)])
    n = Now(o, s)
    (e,) = n.pair("x", 11.0, 11.1)
    assert e["acc"] and n.check["counts"]["accepted"] > 0 and n.check["counts"]["better"] == was["better"] - n.check["counts"]["accepted"]
    s.approve("N01", False)  # reopened: pending again
    assert not Now(o, s).pair("x", 11.0, 11.1)[0]["acc"]


def test_to_fix(pair):
    o, s = pair
    assert Now(o, s).check["counts"]["fix"] == 0
    _cut(s, "N01", 11.008)  # 8 mm from the line of N00: the same line for nobody
    s.project.cfg["strips_fix"] = {"enabled": False}
    n = Now(o, s)
    (e,) = n.pair("x", 11.0, 11.008)
    assert e["group"] == "fix" and e["kind"] in ("near", "degenerate") and n.check["counts"]["fix"] == 1  # Review, G6 and the piece: one cause
    assert n.improve(e)["moves"][0]["do"] == "line"
    s.undo()
    s.step("N00", [{"op": "delete", "rooms": ["N00_R02"]}], "left unassigned")
    (e,) = Now(o, s).of("unassigned")
    assert e["group"] == "fix" and e["m2"] == pytest.approx(80.0) and e["rooms"] == ["N00_V01"]
    s.undo()
    z = next(z for z in s.rooms["N00"] if z["name"] == "N00_R02")  # two rooms on the same place (no tool of the editor does it)
    ring = z["polygon"]
    z["polygon"] = [[12.0 if x == 11.0 else x, y] for x, y in ring]
    n = Now(o, s)
    (e,) = n.of("overlap")
    assert e["group"] == "fix" and e["rooms"] == ["N00_R02", "N00_R03"] and e["m2"] == pytest.approx(10.0)
    z["polygon"] = [[11.2 if (x, y) == (11.0, 13.0) else x, y] for x, y in ring]
    r3 = next(z for z in s.rooms["N00"] if z["name"] == "N00_R03")
    r3["polygon"] = [[11.2 if (x, y) == (11.0, 13.0) else x, y] for x, y in r3["polygon"]]
    (e,) = Now(o, s).of("slant")
    assert e["group"] == "fix" and e["rooms"] == ["N00_R02", "N00_R03"] and e["els"]


def test_a_missing_adjacency_and_a_piece_without_partner(pair):
    o, s = pair
    keep = {}
    d = preview3d.build(s.project, o, s, keep)
    w = next(f for f in d["surfaces"] if f["type"] == "Wall" and f["bc"] == "Surface")
    w["bc"], w["other"] = "Outdoors", None
    c = model_check.find(o, s, d, keep)
    assert {e["kind"] for e in c["entries"] if e["group"] == "fix"} == {"hidden", "partner"}


def test_floors_cut_into_many_pieces(pair):
    o, s = pair
    for x in (5.0, 7.0, 9.0):
        _cut(s, "N01", x)
        s.step("N00", [{"op": "split_path", "line": [[3.0, x], [11.0, x]]}], "lines the other way")
    n = Now(o, s)
    (e,) = n.of("cuts")
    assert e["group"] == "info" and n.entries[-1] is e and n.check["counts"]["info"] == 1  # only good to know, after the rest
    assert n.check["counts"]["better"] == sum(x["group"] == "better" for x in n.entries) and not e["g7"]
    assert e["count"] == [6, 5] and e["n"] > 1.5 * 6 and e["st"] == ["N00", "N01"] and e["go"]["show"] == ["below"]


def test_the_rules_are_those_of_the_audit():
    assert audit.is_small(0.49, 1) and audit.is_small(9, 0.09) and not audit.is_small(0.5, 0.1)
    assert audit.near_vertices([(0, 0, 0), (0.009, 0, 0), (1, 0, 0)])[0][2] == pytest.approx(0.009)
    sq = lambda x: [(x, 0, 0), (x + 1, 0, 0), (x + 1, 1, 0), (x, 1, 0)]
    assert [b[:2] for b in audit.hidden_exteriors([("a", "A", "Outdoors", sq(0)), ("b", "B", "Surface", sq(0)), ("c", "B", "Outdoors", sq(5))])] == [("a", "b")]
    ring, core = [(0, 0, 0), (9, 0, 0), (9, 9, 0), (0, 9, 0)], [(4, 4, 0), (5, 4, 0), (5, 5, 0), (4, 5, 0)]
    assert not audit.hidden_exteriors([("a", "A", "Ground", ring, core), ("b", "B", "Ground", core)])
    small = {"small": True, "area": 9, "width": 9, "type": "Floor", "bc": "Surface"}
    assert model_check.could_be_better(small) and not model_check.could_be_better({**small, "small": False})
    assert model_check.WIDE_AREA > audit.SMALL_AREA and min(model_check.WIDTH.values()) > audit.SMALL_WIDTH


def test_a_piece_narrow_both_ways_goes_with_the_pair_of_lines_more_pieces_have():
    f = lambda x0, y0, x1, y1: {"type": "RoofCeiling", "bc": "Surface", "ring": [[x0, y0, 3], [x1, y0, 3], [x1, y1, 3], [x0, y1, 3]]}
    assert [p["axis"] for p in model_check.pairs_of(f(0, 0, 0.3, 5))] == ["x"]
    assert [p["axis"] for p in model_check.pairs_of(f(0, 0, 0.3, 0.34))] == ["x", "y"]
    (p,) = model_check.pairs_of({"type": "Wall", "bc": "Outdoors", "ring": [[0, 2, 0], [0, 2.4, 0], [0, 2.4, 3], [0, 2, 3]]})
    assert p["axis"] == "y" and p["c"] == (2, 2.4) and p["along"] == (0, 0)
    assert model_check.pairs_of({"type": "Wall", "bc": "Outdoors", "ring": [[0, 0, 3.4], [9, 0, 3.4], [9, 0, 4.2], [0, 0, 4.2]]})[0]["axis"] == "z"
    assert Polygon(box(0, 0, 1.0, 9)).buffer(-model_check.ROOM_WIDTH / 2).is_empty and room_polygon  # the width of a room


def _real(tmp_path, role):
    from bim2osm.board_server import Session
    from bim2osm.deliver import osm_name
    from bim2osm.extract import Project

    root = case(role)
    p, ss = Project.load(root), {}
    if not (root / "F3-model/3.1-compile-deliver" / f"{osm_name(p)}.osm").exists():
        pytest.skip(f"case '{role}': no delivered model under {root}")
    for stage, d in (("outline", "board-outline"), ("rooms", "board")):
        (tmp_path / stage).mkdir()
        shutil.copy2(p.work / "B" / d / "session.json", tmp_path / stage / "session.json")
        ss[stage] = Session(p, board_dir=tmp_path / stage, stage=stage)
    return p, Now(ss["outline"], ss["rooms"])


@pytest.mark.realdata
@pytest.mark.parametrize(("role", "counts", "n"), [("ifc-office", {"fix": 0, "better": 14, "info": 3, "accepted": 1}, 12),
                                                   ("ifc-housing", {"fix": 0, "better": 10, "info": 0, "accepted": 0}, 3)])
def test_real_projects(tmp_path, role, counts, n):
    # office, accepted 1 (was 2): the area of a storey counts its own plate now, so N00 is no longer "-26.9 %"
    p, now = _real(tmp_path, role)
    c = now.check
    assert c["counts"] == counts
    # every small piece of the audit is in the list, once
    g7 = json.loads((p.work / "compile/_work/B/audit.json").read_text())
    assert c["g7"] == now.data["small"] == len(next(x for x in g7["checks"] if x["id"] == "G7")["items"]) == n
    inside = [i for e in c["entries"] if e["kind"] not in ("cuts", "narrow") for i in e["els"]]
    assert len(inside) == len(set(inside))
    assert json.dumps(c) == json.dumps(Now(now.o, now.r).check)  # the same list every time
    tried = {e["id"]: now.improve(e) for e in now.entries if e["kind"] in ("closing", "narrow")}
    assert tried and all(w["moves"] for w in tried.values())
    before = {s.stage: (s.path.read_bytes(), json.dumps(s.rooms)) for s in (now.o, now.r)}
    for e in now.entries[:4]:
        now.improve(e)
    assert before == {s.stage: (s.path.read_bytes(), json.dumps(s.rooms)) for s in (now.o, now.r)}  # nothing is written
