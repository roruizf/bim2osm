"""Sweep of the F2.1 editor (from a project's sweep script): every outline edge (±0.10 m) and every edge of
every vertical element (±0.05 m) of every storey is moved and undone on a throwaway session; none may fail."""

import itertools

from fixtures.synthetic_ifc import run_to_rooms


def _edges(ring):
    for a, b in itertools.pairwise([*ring, ring[0]]):
        if abs(a[0] - b[0]) < 1e-6:
            yield "x", a[0], [a[0], round((a[1] + b[1]) / 2, 4)]
        elif abs(a[1] - b[1]) < 1e-6:
            yield "y", a[1], [round((a[0] + b[0]) / 2, 4), a[1]]
        else:
            raise AssertionError(f"diagonal edge {a} {b}")


def test_every_outline_and_vertical_edge_moves_and_undoes(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    s = Session(Project.load(synthetic_ifc_project), reset=True, board_dir=tmp_path / "sweep", stage="outline")
    ok, fails = 0, []
    for lv in s.levels:
        for ax, c, at in list(_edges(s.envs[lv])):
            for d in (0.1, -0.1):
                try:
                    s.step(lv, [{"op": "move_envelope_edge", "at": at, "axis": ax, "to": round(c + d, 4)}])
                    s.undo()
                    ok += 1
                except Exception as e:  # noqa: BLE001 (a sweep collects every failure)
                    fails.append((lv, "outline", ax, c, d, str(e)[:120]))
        for z in [z for z in s.rooms[lv] if z["fixed"]]:
            for ax, c, at in list(_edges(z["polygon"])):
                for d in (0.05, -0.05):
                    try:
                        s.step(lv, [{"op": "move_edge", "room": z["name"], "at": at, "axis": ax, "to": round(c + d, 4),
                                     "vertical": True}])
                        s.undo()
                        ok += 1
                    except Exception as e:  # noqa: BLE001
                        fails.append((lv, z["name"], ax, c, d, str(e)[:120]))
    assert fails == []
    assert ok == 2 * 2 * 4 + 2 * 2 * 4  # 2 storeys x (4 outline edges + 4 stair edges) x (+, -)
    assert s.s["steps"] == []


def test_free_ring_edits_of_outline_and_vertical_stack(synthetic_ifc_project, tmp_path):
    """F2.1 free edits (2026-11-19): insert a vertex, move it off-axis (a slanted edge), move the slanted edge,
    delete the vertex; on the outline (rooms refitted) and on a vertical (its whole stack, or only here)."""
    from shapely.geometry import Polygon

    from bim2osm.board_server import Session, room_polygon
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    s = Session(Project.load(synthetic_ifc_project), reset=True, board_dir=tmp_path / "free", stage="outline")
    lv = s.levels[0]
    env0 = Polygon(s.envs[lv])
    (x0, _y0, x1, y1) = env0.bounds
    mid = [round((x0 + x1) / 2, 4), y1]
    s.step(lv, [{"op": "insert_vertex", "target": "envelope", "at": mid}])
    assert len(s.envs[lv]) == len(env0.exterior.coords) - 1 + 1
    s.step(lv, [{"op": "move_vertex", "target": "envelope", "at": mid, "to": [mid[0], y1 + 1.0]}])  # a gable: two slanted edges
    env1 = Polygon(s.envs[lv])
    assert env1.area > env0.area + 1.0
    assert abs(sum(room_polygon(z).area for z in s.rooms[lv]) - env1.area) < 0.05  # the plate grew with it
    a, b = [mid[0], y1 + 1.0], [x1, y1]
    s.step(lv, [{"op": "move_segment", "target": "envelope", "a": a, "b": b, "d": [0.0, 0.2]}])
    s.step(lv, [{"op": "delete_vertex", "target": "envelope", "at": [mid[0], y1 + 1.2]}])
    assert len(s.envs[lv]) == len(env0.exterior.coords) - 1  # the gable vertex is gone
    import pytest

    with pytest.raises(ValueError, match="that vertex is not in the polygon"):
        s.step(lv, [{"op": "delete_vertex", "target": "envelope", "at": [-99.0, -99.0]}])
    # a vertical: the stair stack of both storeys
    v = next(z for z in s.rooms[lv] if z["fixed"])
    ring = v["polygon"]
    q = ring[0]
    others = {o: next(z for z in s.rooms[o] if z["fixed"])["polygon"] for o in s.levels if o != lv}
    s.step(lv, [{"op": "move_vertex", "target": v["name"], "at": q, "to": [q[0] + 0.3, q[1] + 0.2]}])
    for o, before in others.items():
        after = next(z for z in s.rooms[o] if z["fixed"])["polygon"]
        assert after != before  # the stack followed
    total = sum(room_polygon(z).area for z in s.rooms[lv])
    assert abs(total - Polygon(s.envs[lv]).area) < 0.05  # the storey is still tiled
    n = len(s.s["steps"])
    up = s.levels[1]
    before_up = next(z for z in s.rooms[up] if z["fixed"])["polygon"]
    s.step(lv, [{"op": "insert_vertex", "target": v["name"], "at": [round((ring[1][0] + ring[2][0]) / 2, 4),
                                                                      round((ring[1][1] + ring[2][1]) / 2, 4)], "only_here": True}])
    assert next(z for z in s.rooms[up] if z["fixed"])["polygon"] == before_up  # only here
    for _ in range(n + 1):
        s.undo()
    assert s.s["steps"] == [] and Polygon(s.envs[lv]).equals(env0)


def test_outline_start_takes_the_verticals_of_the_programme(tmp_path):
    """F2.1 starts from the vertical elements approved in F1.1 (a lift the IFC has only in the basement, derived to
    the storeys above), cleaned to rectangles and rounded to 1 mm; stage B's are used only without a programme."""
    import ezdxf

    from bim2osm.board_server import outline_start, room_polygon

    dxf = tmp_path / "N01.dxf"
    doc = ezdxf.new()
    doc.modelspace().add_lwpolyline([(0, 0), (1, 0), (1, 1), (0, 1)], close=True, dxfattribs={"layer": "B2O_VERTICAL"})
    doc.saveas(dxf)
    env = [[0, 0], [20, 0], [20, 10], [0, 10]]
    stair = [[2, 2], [7.4, 2], [7.4, 4.6001], [2, 4.6]]  # 0.1 mm noise
    lift = [[8, 2], [9.68, 2], [9.68, 3.65], [8.6, 3.65], [8.6, 3.6], [8, 3.6]]  # a 5 cm wall jog
    recs = outline_start(dxf, env, "N01", [("R-N01-01 Stair", stair), ("R-N01-14 Lift", lift)])
    v = {z["source"]: z for z in recs if z["fixed"]}
    assert set(v) == {"vertical (phase 2 R-N01-01 Stair)", "vertical (phase 2 R-N01-14 Lift)"}
    assert len(v["vertical (phase 2 R-N01-14 Lift)"]["polygon"]) == 4  # jog removed: a clean rectangle
    assert all(abs(c * 1000 - round(c * 1000)) < 1e-6 for p in v["vertical (phase 2 R-N01-01 Stair)"]["polygon"] for c in p)
    plate = next(z for z in recs if not z["fixed"])
    assert abs(sum(room_polygon(z).area for z in recs) - 200.0) < 0.01 and room_polygon(plate).area < 200
    only_b = outline_start(dxf, env, "N01")
    assert [z["source"] for z in only_b if z["fixed"]] == ["vertical (energy schema)"]


def test_vertical_ring_edit_replays_the_same_after_later_approvals(synthetic_ifc_project, tmp_path):
    """A free edit of a vertical changes the storeys of its stack that were not approved at that moment; the replay
    (freeze, undo, reload) must give the same result after every storey is approved (2026-11-19, freeze failed)."""
    from bim2osm.board_server import Session, room_polygon
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    s = Session(Project.load(synthetic_ifc_project), reset=True, board_dir=tmp_path / "rp", stage="outline")
    lo, up = s.levels[0], s.levels[1]
    s.s["approved"][up] = True  # the upper storey is approved first: the edit stays on this one
    v = next(z for z in s.rooms[lo] if z["fixed"])
    q = v["polygon"][0]
    s.step(lo, [{"op": "move_vertex", "target": v["name"], "at": q, "to": [q[0] + 0.25, q[1]]}])
    live = {lv: sorted(round(room_polygon(z).area, 3) for z in s.rooms[lv]) for lv in s.levels}
    s.s["approved"][lo] = True
    s.save()
    again = Session(Project.load(synthetic_ifc_project), board_dir=tmp_path / "rp", stage="outline")
    assert {lv: sorted(round(room_polygon(z).area, 3) for z in again.rooms[lv]) for lv in again.levels} == live


def test_schema_uses_the_frozen_verticals(synthetic_ifc_project):
    """After F2.1 is frozen, stage B writes the frozen vertical elements (B2O_VERTICAL), not the ones of plan A."""
    import json

    import ezdxf

    from bim2osm.extract import Project
    from bim2osm.schema import build

    run_to_rooms(synthetic_ifc_project)
    b = synthetic_ifc_project / "work" / "B"
    lv = "N00"
    (b / f"{lv}-verticals.json").write_text(json.dumps({"level": lv, "verticals": [
        {"name": f"{lv}_V7", "polygon": [[4.0, 4.0], [6.0, 4.0], [6.0, 6.0], [4.0, 6.0]], "area": 4.0}]}))
    build(Project.load(synthetic_ifc_project))
    v = [e for e in ezdxf.readfile(b / f"{lv}.dxf").modelspace().query("LWPOLYLINE[layer=='B2O_VERTICAL']")]
    assert len(v) == 1 and sorted(map(tuple, v[0].get_points("xy"))) == [(4, 4), (4, 6), (6, 4), (6, 6)]
