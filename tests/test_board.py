"""D28 rooms review board: feedback format, order comparison, split order, closed-case replay."""

import json
from pathlib import Path

import pytest
from conftest import case
from shapely.geometry import Polygon, box

from bim2osm import board
from bim2osm.extract import Project
from bim2osm.rooms import apply_ops, room_polygon


class _Project:  # apply_ops only touches root/cfg for orders that read other levels
    def __init__(self):
        self.root, self.cfg = Path("/nonexistent"), {}
        self.work = self.root / "work"


def _records(*polys, level="L1"):
    return [{"name": f"{level}_R{i + 1:02d}", "polygon": [list(c) for c in p.exterior.coords[:-1]],
             "area": p.area, "fixed": False} for i, p in enumerate(polys)]


def test_split_cuts_room_in_two_and_keeps_total():
    env = box(0, 0, 10, 4)
    recs, log = apply_ops(_Project(), "L1", env, _records(box(0, 0, 6, 4), box(6, 0, 10, 4)),
                          [{"op": "split", "room": "R01", "line": [[3, 1], [3, 2]]}])  # short line, extended
    areas = sorted(round(room_polygon(r).area, 6) for r in recs)
    assert areas == [12.0, 12.0, 16.0]
    assert any("split" in line for line in log)
    assert sum(r["source"].endswith("(split)") for r in recs) == 2


def test_split_rejects_line_outside_room():
    with pytest.raises(ValueError, match="does not cross"):
        apply_ops(_Project(), "L1", box(0, 0, 10, 4), _records(box(0, 0, 6, 4), box(6, 0, 10, 4)),
                  [{"op": "split", "room": "R01", "line": [[8, 0], [8, 4]]}])


def test_compare_ops_matches_by_content_not_order_and_flags_parameters():
    expected = {"N1": [{"op": "merge", "rooms": ["R11", "R15"]},
                       {"op": "edge", "y": 26.28, "side": "above", "rooms": ["R02", "R03"], "leftover_to": "R11"}]}
    given = {"N1": [{"op": "edge", "y": 26.282, "side": "above", "rooms": ["R03", "R02"], "leftover_to": "R11"},
                    {"op": "merge", "rooms": ["R11", "R15"]}]}
    assert board.compare_ops(expected, given)["match"] == 2  # 2 mm on a line is the same line
    given["N1"][0]["y"] = 26.5
    rows = board.compare_ops(expected, given)["rows"]
    assert [r["status"] for r in rows] == ["match", "params"]
    given["N1"].append({"op": "merge", "rooms": ["R01", "R02"]})
    statuses = [r["status"] for r in board.compare_ops(expected, given)["rows"]]
    assert statuses.count("extra") == 1


def test_feedback_yaml_round_trip_and_echo(tmp_path):
    text = """phase: F2
revision: 1
approve_rest: true
items:
  - id: "N1-01"
    level: "N1"
    action: change
    op:
      op: "merge"
      rooms: ["R11", "R15"]
    why: "linea simple"
  - id: "N1-02"
    level: "N1"
    action: change
    op:
      op: "split"
      room: "R05"
      line: [[1.0, 2.0], [1.0, 5.5]]
    why: "dos recintos"
  - id: "N1-03"
    level: "N1"
    action: comment
    rooms: ["R04"]
    text: "revisar"
    why: "revisar"
"""
    f = tmp_path / "F2-r1.yaml"
    f.write_text(text)
    fb = board.read_feedback(f)
    ops = board.feedback_ops(fb)
    assert [o["op"] for o in ops["N1"]] == ["merge", "split"]  # comments are not orders
    assert ops["N1"][1]["line"] == [[1.0, 2.0], [1.0, 5.5]]
    lines = board.echo(fb)
    assert lines[0].startswith("N1-01 [N1] fusionar R11, R15")
    assert "comentario" in lines[2]


def test_unknown_order_is_rejected():
    with pytest.raises(ValueError, match="unknown op"):
        board.feedback_ops({"items": [{"id": "x", "level": "N1", "op": {"op": "rotate"}}]})


def test_editor_page_is_self_contained():
    from importlib import resources

    html = resources.files("bim2osm").joinpath("board_app.html").read_text(encoding="utf-8")
    assert "/api/step" in html and "move_edge" in html
    assert "googleapis" not in html and "cdn" not in html  # nothing leaves the machine


def test_move_edge_grows_shrinks_and_keeps_tiling():
    from bim2osm.rooms import move_edge

    env = box(0, 0, 10, 6)
    rooms = {"A": box(0, 0, 4, 6), "B": box(4, 0, 10, 3), "C": box(4, 3, 10, 6)}
    assert move_edge(rooms, set(), env, "A", [4, 1], "x", 4.5) == {"A", "B", "C"}  # grows into both
    assert rooms["A"].area == pytest.approx(27.0)
    move_edge(rooms, set(), env, "A", [4.5, 1], "x", 3.0)  # shrinks: B and C take their stretch
    assert (rooms["B"].area, rooms["C"].area) == (pytest.approx(21.0), pytest.approx(21.0))
    assert sum(r.area for r in rooms.values()) == pytest.approx(60.0)
    with pytest.raises(ValueError, match="no neighbouring room"):
        move_edge(rooms, set(), env, "A", [0, 1], "x", 0.5)  # envelope side: nobody takes it
    with pytest.raises(ValueError, match="outside the envelope"):
        move_edge(rooms, set(), env, "A", [0, 1], "x", -0.5)


def test_move_edge_gives_to_the_neighbour_beside_when_nobody_is_across():
    from bim2osm.rooms import move_edge

    env = box(0, 0, 10, 6)
    rooms = {"A": box(0, 0, 4, 6), "B": box(4, 2, 10, 6), "S": box(4, 0, 10, 2)}  # S: fixed shaft
    assert move_edge(rooms, {"S"}, env, "B", [7, 2], "y", 4) == {"A", "B"}
    assert (rooms["A"].area, rooms["B"].area, rooms["S"].area) == (36.0, 12.0, 12.0)


def test_move_corner_moves_both_edges():
    recs, _ = apply_ops(_Project(), "L1", box(0, 0, 10, 6), _records(box(0, 0, 4, 3), box(4, 0, 10, 3), box(0, 3, 10, 6)),
                        [{"op": "move_corner", "room": "R01", "at": [4, 3], "to": [5, 4]}], renumber=False)
    a = next(room_polygon(r) for r in recs if r["name"] == "L1_R01")
    assert a.bounds == (0.0, 0.0, 5.0, 4.0)
    assert sum(room_polygon(r).area for r in recs) == pytest.approx(60.0)


def test_move_envelope_edge_pushes_and_pulls_rooms_along():
    from bim2osm.rooms import move_envelope_edge

    rooms = {"A": box(0, 0, 4, 6), "B": box(4, 0, 10, 3), "C": box(4, 3, 10, 6)}
    env, touched = move_envelope_edge(box(0, 0, 10, 6), rooms, set(), [10, 1], "x", 11)
    assert env.area == pytest.approx(66.0) and touched == {"B", "C"}
    assert rooms["B"].bounds == (4.0, 0.0, 11.0, 3.0)
    env, touched = move_envelope_edge(env, rooms, set(), [5, 6], "y", 5)  # pulled in: rooms lose the strip
    assert touched == {"A", "C"} and sum(r.area for r in rooms.values()) == pytest.approx(env.area)
    with pytest.raises(ValueError, match="fixed"):
        move_envelope_edge(env, {"S": box(0, 0, 4, 5), "B": box(4, 0, 11, 5)}, {"S"}, [0, 1], "x", 1)


def _plate():  # west column R01 (bottom), R02 (top); east R03 (bottom), R04 (top); 10 x 6 m
    return _records(box(0, 0, 3, 3), box(0, 3, 3, 6), box(3, 0, 10, 3), box(3, 3, 10, 6), level="L")


def _areas(recs):
    return {r["name"].split("_", 1)[1]: (round(r["area"], 2), bool(r.get("void"))) for r in recs}


def test_delete_leaves_unassigned_area_that_rooms_can_take():
    env = box(0, 0, 10, 6)
    recs, _ = apply_ops(_Project(), "L", env, _plate(), [{"op": "delete", "rooms": ["R01"]}], renumber=False)
    assert _areas(recs)["V01"] == (9.0, True)
    part, _ = apply_ops(_Project(), "L", env, recs, [{"op": "move_edge", "room": "R03", "at": [3, 1], "axis": "x", "to": 1.5}],
                        renumber=False)
    assert _areas(part)["V01"] == (4.5, True) and _areas(part)["R03"] == (25.5, False)
    full, _ = apply_ops(_Project(), "L", env, part, [{"op": "move_edge", "room": "R03", "at": [1.5, 1], "axis": "x", "to": 0}],
                        renumber=False)
    assert "V01" not in _areas(full)  # the unassigned area is gone once covered
    absorbed, _ = apply_ops(_Project(), "L", env, recs, [{"op": "merge", "rooms": ["L_V01", "R02"]}], renumber=False)
    assert _areas(absorbed)["R02"] == (18.0, False)  # a room absorbs a void, whatever the click order
    with pytest.raises(ValueError, match="unassigned area left"):
        apply_ops(_Project(), "L", env, _plate(), [{"op": "delete", "rooms": ["R01"]}])  # never into the pipeline


def test_delete_joins_touching_unassigned_areas():
    recs, _ = apply_ops(_Project(), "L", box(0, 0, 10, 6), _plate(),
                        [{"op": "delete", "rooms": ["R01"]}, {"op": "delete", "rooms": ["R02"]}], renumber=False)
    voids = [r for r in recs if r.get("void")]
    assert len(voids) == 1 and voids[0]["area"] == pytest.approx(18.0)


def test_move_line_moves_every_room_on_it():
    recs, _ = apply_ops(_Project(), "L", box(0, 0, 10, 6), _plate(),
                          [{"op": "move_line", "at": [3, 2], "axis": "x", "to": 4}], renumber=False)
    assert _areas(recs) == {"R01": (12.0, False), "R02": (12.0, False), "R03": (18.0, False), "R04": (18.0, False)}
    with pytest.raises(ValueError, match="cannot move that way|outline"):
        apply_ops(_Project(), "L", box(0, 0, 10, 6), _plate(), [{"op": "move_line", "at": [0, 2], "axis": "x", "to": 1}])


def test_split_path_cuts_along_a_drawn_polyline():
    env = box(0, 0, 10, 6)
    # an L-shaped cut through R04 (3..10 x 3..6): from its bottom edge up, then right to its east edge
    recs, _ = apply_ops(_Project(), "L", env, _plate(),
                        [{"op": "split_path", "line": [[6, 3], [6, 4.5], [10, 4.5]]}], renumber=False)
    a = _areas(recs)
    assert a["R04"][0] + a["R04b"][0] == pytest.approx(21.0) and sorted((a["R04"][0], a["R04b"][0])) == [6.0, 15.0]
    with pytest.raises(ValueError, match="edge to edge"):
        apply_ops(_Project(), "L", env, _plate(), [{"op": "split_path", "line": [[6, 3], [6, 4.5]]}])


def test_unassigned_area_becomes_a_room_or_a_patio():
    env = box(0, 0, 10, 6)
    recs, _ = apply_ops(_Project(), "L", env, _plate(), [{"op": "delete", "rooms": ["R01"]}], renumber=False)
    room, _ = apply_ops(_Project(), "L", env, recs, [{"op": "assign", "rooms": ["V01"]}], renumber=False)
    assert _areas(room)["N01"] == (9.0, False)
    patio, _ = apply_ops(_Project(), "L", env, recs, [{"op": "mark_outdoor", "rooms": ["V01"]}], renumber=False)
    assert next(r for r in patio if r["name"] == "L_V01").get("outdoor")
    with pytest.raises(ValueError, match="patio"):  # not compiled until the outline gets that hole
        apply_ops(_Project(), "L", env, _plate(), [{"op": "delete", "rooms": ["R01"]}, {"op": "mark_outdoor", "rooms": ["V01"]}])
    with pytest.raises(ValueError, match="room already"):
        apply_ops(_Project(), "L", env, _plate(), [{"op": "assign", "rooms": ["R02"]}])


def test_a_gap_inside_the_outline_shows_up_as_unassigned():
    recs = _plate()[1:]  # R01 missing: 9 m2 inside the outline belong to no room
    out, log = apply_ops(_Project(), "L", box(0, 0, 10, 6), recs, [], renumber=False)
    assert _areas(out)["V01"] == (9.0, True) and any(line.startswith("gap") for line in log)


def test_a_new_piece_never_overwrites_a_room_with_the_same_name():
    """Session bug (2026-11-13): splitting R11b named its new piece R11bb, which existed; that room
    vanished and its area belonged to no room. Now the existing room moves to a free name."""
    env = box(0, 0, 10, 6)
    recs = _records(box(0, 0, 5, 6), box(5, 0, 10, 3), box(5, 3, 10, 6), level="L")
    recs[0]["name"], recs[1]["name"], recs[2]["name"] = "L_R11b", "L_R11bb", "L_R12"
    out, log = apply_ops(_Project(), "L", env, recs, [{"op": "split", "room": "R11b", "line": [[2.5, 0], [2.5, 6]]}],
                         renumber=False)
    a = _areas(out)
    assert set(a) == {"R11b", "R11bb", "R11bb2", "R12"} and sum(v[0] for v in a.values()) == pytest.approx(60.0)
    assert any("renamed" in line for line in log)


def test_a_vertical_element_is_never_merged_cut_or_deleted_in_a_session():
    recs = _plate()
    recs[0]["fixed"] = True  # R01: a lift
    env = box(0, 0, 10, 6)
    for op in ({"op": "merge", "rooms": ["R02", "R01"]}, {"op": "delete", "rooms": ["R01"]},
               {"op": "split", "room": "R01", "line": [[1.5, 0], [1.5, 3]]}):
        with pytest.raises(ValueError, match="vertical element"):
            apply_ops(_Project(), "L", env, recs, [op], renumber=False)
    with pytest.raises(ValueError, match="Editar verticales"):
        apply_ops(_Project(), "L", env, recs, [{"op": "move_edge", "room": "R01", "at": [3, 1], "axis": "x", "to": 3.2}],
                  renumber=False)
    out, _ = apply_ops(_Project(), "L", env, recs, [{"op": "move_edge", "room": "R01", "at": [3, 1], "axis": "x", "to": 3.2,
                                                     "vertical": True}], renumber=False)
    lift = next(r for r in out if r["name"] == "L_R01")
    assert lift["fixed"] and lift["area"] == pytest.approx(9.6)  # it moved and is still the lift
    merged, _ = apply_ops(_Project(), "L", env, recs, [{"op": "merge", "rooms": ["R02", "R01"]}])  # pipeline: as before
    assert len(merged) == 3


def test_despike_keeps_two_touching_holes():
    """A lift beside a stair, both standing free in a car park: the holes merge, none is lost (the car
    park used to end up covering the stair)."""
    from bim2osm.rooms import _despike

    park = Polygon(box(0, 0, 10, 10).exterior.coords, [box(4, 4, 5, 6).exterior.coords, box(5, 4, 7, 6).exterior.coords])
    d = _despike(park)
    assert d.is_valid and d.area == pytest.approx(94.0) and len(d.interiors) == 1


def _rooms_case():
    """A real project with its stage-B rooms and approved rooms orders (levels N1, N-1, ...)."""
    root = case("editor-stage-b-rooms")
    if not (root / "work" / "B" / "N1-rooms.json").exists():
        pytest.skip(f"case 'editor-stage-b-rooms': {root}/work/B/N1-rooms.json not present")
    from bim2osm.extract import Project

    return Project.load(root)


@pytest.mark.realdata
def test_real_case_orders_replayed_as_feedback_equal_approved_rooms():
    """Regression base of the board test: the approved orders, given as feedback, reproduce the approved
    rooms exactly. If this fails, the case changed and the board test has no reference."""
    p = _rooms_case()
    items = [{"id": f"{lv}-{i}", "level": lv, "op": {k: v for k, v in o.items() if k != "why"}, "why": o["why"]}
             for lv, ops in p.cfg["rooms_ops"].items() for i, o in enumerate(ops)]
    res = board.compare(p, {"items": items})
    assert res["ops"]["match"] == res["ops"]["expected"]
    assert all(v["ok"] for v in res["geometry"].values()), json.dumps(res["geometry"], default=str)[:500]


@pytest.mark.realdata
def test_real_case_editor_session_steps_undo_and_export(tmp_path):
    from bim2osm.board_server import Session

    p = _rooms_case()
    s = Session(p, reset=True, board_dir=tmp_path / "board")
    n_auto = len(s.rooms["N1"])
    s.step("N1", [{"op": "merge", "rooms": ["N1_R11", "N1_R15"]}], "linea simple")
    assert len(s.rooms["N1"]) == n_auto - 1
    r02 = next(z for z in s.rooms["N-1"] if z["name"] == "N-1_R02")
    y0 = min(y for _, y in r02["polygon"])
    s.step("N-1", [{"op": "move_edge", "room": "N-1_R02", "at": [7.0, y0], "axis": "y", "to": round(y0 + 0.06, 4)}])
    assert next(z for z in s.rooms["N-1"] if z["name"] == "N-1_R02")["area"] < r02["area"]
    env0 = list(s.envs["N1"])
    e = next(((a, b) for a, b in zip(env0, env0[1:] + env0[:1]) if abs(a[1] - b[1]) < 1e-9 and abs(a[0] - b[0]) > 2), None)
    (ax, ay), (bx, _) = e
    from shapely.geometry import Polygon as P

    probe_out = P(env0).contains(__import__("shapely").geometry.Point((ax + bx) / 2, ay + 0.01))
    to = round(ay - 0.2 if probe_out else ay + 0.2, 4)  # push the outline out by 0.2 m
    s.step("N1", [{"op": "move_envelope_edge", "at": [round((ax + bx) / 2, 4), ay], "axis": "y", "to": to}])
    assert P(s.envs["N1"]).area > P(env0).area
    assert sum(room_polygon(z).area for z in s.rooms["N1"]) == pytest.approx(P(s.envs["N1"]).area, abs=0.01)
    s.undo()
    assert s.envs["N1"] == env0
    s.step("N-1", [{"op": "delete", "rooms": ["N-1_R01"]}])
    with pytest.raises(ValueError, match="unassigned"):
        s.approve("N-1", True)  # a level is not approved with area left unassigned
    s.undo()
    s.approve("N-1", True)
    with pytest.raises(ValueError, match="approved"):
        s.step("N-1", [{"op": "merge", "rooms": ["N-1_R01", "N-1_R02"]}])
    s.undo()
    assert next(z for z in s.rooms["N-1"] if z["name"] == "N-1_R02")["area"] == r02["area"]
    resumed = Session(p, board_dir=tmp_path / "board")  # the session survives a restart
    assert len(resumed.s["steps"]) == 1 and len(resumed.s["redo"]) == 2  # a new step clears the redo list
    out = resumed.export(feedback_dir=tmp_path / "feedback")
    fb = board.read_feedback(Path(out["feedback"]))
    assert board.feedback_ops(fb)["N1"][0]["op"] == "merge"
    assert set(out["levels"]) == {"N-1", "N1", "N2"}


@pytest.mark.realdata
def test_real_case_lift_edge_moves_on_every_level_of_its_stack(tmp_path):
    from bim2osm.board_server import Session

    s = Session(_rooms_case(), reset=True, board_dir=tmp_path / "board")
    lift1 = next(z for z in s.rooms["N1"] if z["name"] == "N1_R01")
    lift2 = next(z for z in s.rooms["N2"] if z["name"] == "N2_R02")
    assert lift1["fixed"] and lift2["fixed"]
    x1 = max(x for x, _ in lift1["polygon"])
    ym = sum(y for _, y in lift1["polygon"]) / len(lift1["polygon"])
    log = s.step("N1", [{"op": "move_edge", "room": "N1_R01", "at": [x1, round(ym, 4)], "axis": "x", "to": round(x1 + 0.05, 4),
                         "vertical": True}])
    n1 = next(z for z in s.rooms["N1"] if z["name"] == "N1_R01")
    n2 = next(z for z in s.rooms["N2"] if z["name"] == "N2_R02")
    assert max(x for x, _ in n1["polygon"]) == pytest.approx(x1 + 0.05, abs=1e-3)
    assert max(x for x, _ in n2["polygon"]) == pytest.approx(x1 + 0.05, abs=1e-3), log  # the stack followed
    assert n1["fixed"] and n2["fixed"] and s.s["steps"][-1].get("links")
    s.undo()
    assert next(z for z in s.rooms["N2"] if z["name"] == "N2_R02")["area"] == lift2["area"]


@pytest.mark.realdata
def test_real_case_session_integrates_into_a_project_copy(tmp_path):
    from bim2osm.board_server import Session, integrate
    from bim2osm.rooms import read_rooms

    p = _rooms_case()
    s = Session(p, reset=True, board_dir=tmp_path / "board")
    with pytest.raises(ValueError, match="not approved"):
        integrate(s, tmp_path / "copy")
    for lv in s.levels:
        s.approve(lv, True)
    with pytest.raises(ValueError, match="copy"):
        integrate(s, p.root)
    r = integrate(s, tmp_path / "copy")
    for lv in s.levels:  # the DXF reads back as the session rooms, names renumbered, verticals first
        back = read_rooms(tmp_path / "copy" / "work" / "B" / f"{lv}-rooms.dxf")
        assert len(back) == r["levels"][lv] == len(s.rooms[lv])
        assert sum(q.area for q in back.values()) == pytest.approx(sum(z["area"] for z in s.rooms[lv]), abs=0.05)
        recs = json.loads((tmp_path / "copy" / "work" / "B" / f"{lv}-rooms.json").read_text())["rooms"]
        assert all(room_polygon(z).area > 0 for z in recs)  # lists and report read these records
    cfg = json.loads((tmp_path / "copy" / "project.json").read_text())
    assert "rooms_ops" not in cfg and cfg["board_session"]["steps"] == 0
    assert (p.root / "project.json").read_text().count("rooms_ops")  # the source is untouched


@pytest.mark.realdata
def test_real_case_precheck_finds_what_the_audit_would(tmp_path):
    from bim2osm.board_server import Session

    s = Session(_rooms_case(), reset=True, board_dir=tmp_path / "board")
    json.dumps([s.precheck(lv) for lv in s.levels])  # served as JSON
    r02 = next(z for z in s.rooms["N-1"] if z["name"] == "N-1_R02")
    y0 = min(y for _, y in r02["polygon"])
    above = min(y for z in s.rooms["N1"] if z["name"] == "N1_R02" for _, y in z["polygon"])  # the N1 line over it
    s.step("N-1", [{"op": "move_edge", "room": "N-1_R02", "at": [7.0, y0], "axis": "y", "to": round(above - 0.006, 4)}])
    items = s.precheck("N-1")
    assert any(i["kind"] in ("near_lines", "strip") and i["severity"] == "error" and "6 mm" in i["msg"] for i in items), items
    s.step("N-1", [{"op": "delete", "rooms": ["N-1_R03"]}])
    assert s.precheck("N-1")[0]["kind"] == "unassigned"  # errors first


@pytest.mark.realdata
def test_real_case_editor_server_answers(tmp_path):
    import threading
    import urllib.request
    from http.server import HTTPServer

    from bim2osm.board_server import Session, make_handler

    p = _rooms_case()
    srv = HTTPServer(("127.0.0.1", 0), make_handler(Session(p, reset=True, board_dir=tmp_path)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert b"/api/step" in urllib.request.urlopen(base + "/").read()
        st = json.loads(urllib.request.urlopen(base + "/api/state").read())
        assert [lv["name"] for lv in st["levels"]] == ["N-1", "N1", "N2"]
        req = urllib.request.Request(base + "/api/step", method="POST", data=json.dumps(
            {"level": "N1", "ops": [{"op": "merge", "rooms": ["N1_R01", "N1_R99"]}]}).encode())
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 422  # an order the engine rejects comes back as a message
        assert urllib.request.urlopen(base + "/api/backdrop/N1").read()[:4] == b"\x89PNG"
    finally:
        srv.shutdown()


@pytest.mark.realdata
def test_real_case_edited_outline_reaches_stage_c(tmp_path):
    """F2.1: an outline edge moved in the editor is written as work/B/<level>-envelope.json and stage C
    compiles that outline as it is (it used to recompute B from A and drop the edit)."""

    from bim2osm.board_server import Session, integrate
    from bim2osm.schema import build

    p = _rooms_case()
    s = Session(p, reset=True, board_dir=tmp_path / "board")
    lv = s.levels[0]
    env = Polygon(s.envs[lv])
    x1 = env.bounds[2]
    edge = next((a, b) for a, b in zip(env.exterior.coords[:-1], env.exterior.coords[1:], strict=True)
                if abs(a[0] - x1) < 1e-6 and abs(b[0] - x1) < 1e-6)
    at = [x1, round((edge[0][1] + edge[1][1]) / 2, 4)]
    s.step(lv, [{"op": "move_envelope_edge", "at": at, "axis": "x", "to": round(x1 - 0.05, 4)}], why="test")
    for v in s.levels:
        s.approve(v, True)
    r = integrate(s, tmp_path / "copy")
    rec = json.loads((tmp_path / "copy" / "work" / "B" / f"{lv}-envelope.json").read_text())
    assert r["edited_outlines"][lv]["steps"] == [1]
    assert rec["area_edited"] < rec["area_auto_b"] and rec["max_offset_m"] == pytest.approx(0.05, abs=1e-3)
    assert all(not (tmp_path / "copy" / "work" / "B" / f"{v}-envelope.json").exists() for v in s.levels if v != lv)
    cfg = json.loads((tmp_path / "copy" / "project.json").read_text())
    copy = Project(root=tmp_path / "copy", cfg={**cfg, "compile_step": "C4", "pdf": None, "context": None})
    out = build(copy)["summary"]
    assert Polygon(out["envelopes"][lv]).equals_exact(Polygon(rec["polygon"]), 1e-6)
    assert out["levels"][lv]["envelope_source"].startswith("editor")



@pytest.mark.realdata
def test_real_case_outline_stage_edits_and_freezes_outlines(tmp_path):
    """F2.1 editor (--stage outline): each storey starts as verticals (fixed) + one plate; an outline edit,
    once the storey is approved, is frozen as work/B/<level>-envelope.json (backed up if it existed)."""
    import shutil

    from bim2osm.board_server import Session, freeze_outlines
    from bim2osm.extract import Project

    src = _rooms_case().root
    root = tmp_path / "project"
    shutil.copytree(src / "work", root / "work")
    shutil.copy2(src / "project.json", root / "project.json")
    for f in ("inputs",):
        if (src / f).exists():
            shutil.copytree(src / f, root / f)
    p = Project.load(root)
    s = Session(p, reset=True, stage="outline")
    assert s.dir.name == "board-outline" and s.state()["stage"] == "outline"
    lv = s.levels[-1]
    plates = [z for z in s.rooms[lv] if not z["fixed"]]
    assert len(plates) >= 1 and sum(z["area"] for z in s.rooms[lv]) == pytest.approx(Polygon(s.envs[lv]).area, rel=1e-3)
    env = Polygon(s.envs[lv])
    x1 = env.bounds[2]
    edge = next((a, b) for a, b in zip(env.exterior.coords[:-1], env.exterior.coords[1:], strict=True)
                if abs(a[0] - x1) < 1e-6 and abs(b[0] - x1) < 1e-6)
    s.step(lv, [{"op": "move_envelope_edge", "at": [x1, round((edge[0][1] + edge[1][1]) / 2, 4)], "axis": "x",
                 "to": round(x1 - 0.1, 4)}], why="test")
    assert isinstance(s.precheck(lv), list)
    ex = s.export(feedback_dir=tmp_path / "fb")
    assert Path(ex["feedback"]).name == "F2.1-r1.yaml" and "phase: F2.1" in Path(ex["feedback"]).read_text()
    was = s.project.cfg.get("layout")
    s.project.cfg["layout"] = 2  # format 2: the file and its header say the phase
    ex2 = s.export(feedback_dir=tmp_path / "fb2")
    assert Path(ex2["feedback"]).name == "phase-3-rev-01.yaml" and "\nphase: 3\n" in Path(ex2["feedback"]).read_text()
    s.project.cfg.pop("layout") if was is None else s.project.cfg.update(layout=was)
    r = freeze_outlines(s)
    assert lv in r["not_approved"] and not r["written"]
    for v in s.levels:
        s.approve(v, True)
    r = freeze_outlines(s)
    assert list(r["written"]) == [lv] and set(r["unchanged"]) == set(s.levels) - {lv}
    rec = json.loads((root / "work" / "B" / f"{lv}-envelope.json").read_text())
    assert rec["max_offset_m"] == pytest.approx(0.1, abs=1e-3)
    vs = json.loads((root / "work" / "B" / f"{lv}-verticals.json").read_text())["verticals"]
    assert len(vs) == sum(z["fixed"] for z in s.rooms[lv])
    freeze_outlines(s)  # again: the previous file is backed up
    assert list((s.dir / "backups").glob(f"{lv}-envelope-*.json"))
    with pytest.raises(ValueError, match="phase 3"):
        freeze_outlines(Session(p, board_dir=tmp_path / "rooms-board"))


@pytest.mark.realdata
def test_real_case_outline_ops_copy_align_jog_and_verticals(tmp_path):
    """F2.1 orders: copy the outline of the storey below, align edges to it (no 2 % limit: the modeller
    asked), a jog on one edge, add a vertical carved from what it covers and remove it again; undo works."""
    from bim2osm.board_server import Session

    s = Session(_rooms_case(), reset=True, board_dir=tmp_path / "board", stage="outline")
    lo, hi = s.levels[0], s.levels[1]
    env = Polygon(s.envs[hi])
    x1 = env.bounds[2]
    edge = next((a, b) for a, b in zip(env.exterior.coords[:-1], env.exterior.coords[1:], strict=True)
                if abs(a[0] - x1) < 1e-6 and abs(b[0] - x1) < 1e-6)
    mid = round((edge[0][1] + edge[1][1]) / 2, 4)
    s.step(hi, [{"op": "move_envelope_edge", "at": [x1, mid], "axis": "x", "to": round(x1 + 0.4, 4)}])
    below_x = [c[0] for c in Polygon(s.envs[lo]).exterior.coords]
    log = s.step(hi, [{"op": "align_envelope", "to": lo}])
    assert "aligned" in log[0] and round(Polygon(s.envs[hi]).bounds[2], 3) in [round(v, 3) for v in below_x + [x1]]
    s.step(hi, [{"op": "copy_envelope", "from": lo}])
    assert Polygon(s.envs[hi]).equals(Polygon(s.envs[lo]))
    total = sum(z["area"] for z in s.rooms[hi] if not z.get("void"))
    assert total == pytest.approx(Polygon(s.envs[hi]).area, rel=1e-3) or any(z.get("void") for z in s.rooms[hi])
    e = Polygon(s.envs[lo])
    y0 = e.bounds[1]
    bottom = next((a, b) for a, b in zip(e.exterior.coords[:-1], e.exterior.coords[1:], strict=True)
                  if abs(a[1] - y0) < 1e-6 and abs(b[1] - y0) < 1e-6)
    xa = min(bottom[0][0], bottom[1][0])
    before = e.area
    s.step(lo, [{"op": "envelope_notch", "axis": "y", "c": y0, "lo": xa + 1, "hi": xa + 3, "to": y0 + 0.5}])
    assert Polygon(s.envs[lo]).area == pytest.approx(before - 1.0, abs=1e-3)
    plate = max((z for z in s.rooms[lo] if not z["fixed"]), key=lambda z: z["area"])
    c = room_polygon(plate).representative_point()
    n_fixed = sum(z["fixed"] for z in s.rooms[lo])
    s.step(lo, [{"op": "add_vertical", "rect": [c.x - 0.5, c.y - 0.5, c.x + 0.5, c.y + 0.5], "levels": [lo]}])
    new = [z for z in s.rooms[lo] if z["fixed"]]
    assert len(new) == n_fixed + 1
    assert sum(z["area"] for z in s.rooms[lo]) == pytest.approx(Polygon(s.envs[lo]).area, rel=1e-3)
    added = next(z for z in new if z.get("source") == "vertical (drawn in phase 3)")
    s.step(lo, [{"op": "remove_vertical", "room": added["name"], "levels": [lo]}])
    assert sum(z["fixed"] for z in s.rooms[lo]) == n_fixed
    s.undo()
    assert sum(z["fixed"] for z in s.rooms[lo]) == n_fixed + 1
    with pytest.raises(ValueError):
        s.step(lo, [{"op": "add_vertical", "rect": [-500, -500, -499, -499], "levels": [lo]}])


def test_send_to_a_closed_browser_connection_is_quiet():
    """A browser that drops a waiting request (reload while a backdrop renders) must not print a traceback."""
    from bim2osm.board_server import make_handler

    class Gone:
        def write(self, _):
            raise BrokenPipeError(32, "Broken pipe")

    Handler = make_handler(None)
    h = Handler.__new__(Handler)
    h.wfile, h.request_version, h.requestline, h.command = Gone(), "HTTP/1.1", "GET / HTTP/1.1", "GET"
    h.close_connection = False
    h._headers_buffer = []
    h._send(200, b"<html></html>", "text/html")
    assert h.close_connection is True
