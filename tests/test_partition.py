"""Generic room partition from plan linework (bim2osm.partition) and its DXF round trip."""

import json
from types import SimpleNamespace

import pytest
from shapely.geometry import Polygon, box

from bim2osm import engine
from bim2osm.cuts import faces_to_operations
from bim2osm.operations import apply
from bim2osm.partition import Params, partition
from bim2osm.propose import network, write_dxf

ENV = box(0, 0, 20, 10)


def areas(faces):
    return sorted(round(f.area, 1) for f in faces)


def wall(x, y0, y1, gap=None, t=0.2):
    """Vertical wall drawn as two faces (thickness t), optional door gap (y_from, y_to)."""
    spans = [(y0, y1)] if gap is None else [(y0, gap[0]), (gap[1], y1)]
    return [[(x - t / 2, a), (x - t / 2, b)] for a, b in spans] + \
        [[(x + t / 2, a), (x + t / 2, b)] for a, b in spans]


def test_double_line_wall_with_door_gives_two_rooms():
    faces, _ = partition(wall(10, 0.2, 9.8, gap=(4, 5)), ENV)
    assert areas(faces) == [100.0, 100.0]


def test_arrays_hatch_and_facade_faces_are_ignored():
    racks = [[(x, 2), (x, 8)] for x in (3, 4.2, 5.4, 6.6, 7.8, 9)]  # 6 equal parallel lines
    hatch = [[(i, 0), (i + 10, 10)] for i in range(-5, 15, 2)]  # 45° lines
    facade = [[(0.2, 0), (0.2, 10)], [(0, 9.8), (20, 9.8)]]  # inner faces of exterior walls
    faces, _ = partition(racks + hatch + facade, ENV)
    assert areas(faces) == [200.0]


def test_dotted_line_is_not_bridged_into_a_wall():
    caps = [[(x, 5), (x + 0.8, 5)] for x in range(0, 20, 3)]  # 0.8 drawn every 3 m (27 %)
    faces, _ = partition(caps, ENV)
    assert areas(faces) == [200.0]


def test_corridor_mouth_is_not_closed_like_a_door():
    env = box(0, 0, 30, 20)
    lines = [[(0, 9), (20, 9)], [(0, 11), (20, 11)],  # corridor walls
             [(20, 0), (20, 9)], [(20, 11), (20, 20)]]  # wall with a 2 m opening = corridor mouth
    faces, _ = partition(lines, env)
    assert areas(faces) == [180.0, 180.0, 240.0]  # corridor joins the room it opens into


def test_same_opening_without_perpendicular_walls_is_a_door():
    env = box(0, 0, 30, 20)
    faces, _ = partition([[(20, 0), (20, 9)], [(20, 11), (20, 20)]], env)
    assert areas(faces) == [200.0, 400.0]


def test_free_end_extends_to_the_envelope_and_loose_pieces_do_not_anchor():
    lines = [[(10, 0.0), (10, 7.5)],  # stops 2.5 m short of the facade
             [(9, 8.5), (11, 8.5)]]  # 2 m loose piece (door header): must not stop the wall
    faces, _ = partition(lines, ENV, Params(min_wall=1.0))
    assert areas(faces) == [100.0, 100.0]


def test_slivers_are_merged():
    faces, _ = partition([[(10, 0), (10, 10)], [(10.5, 0), (10.5, 10)]], ENV,
                         Params(wall_max=0.1))  # two walls 0.5 m apart: the strip is a sliver
    assert len(faces) == 2 and sum(f.area for f in faces) == pytest.approx(200.0)


def _project(tmp_path, env: Polygon):
    plate = engine.Plate("L0", list(env.exterior.coords)[:-1], 0.0, 3.0,
                         ground_contact=True, top_exposed=True)
    draft = tmp_path / "draft"
    (draft / "review").mkdir(parents=True)
    (draft / "draft.dfjson").write_text(json.dumps(engine.to_dragonfly([plate]).to_dict()))
    (draft / "review" / "review.json").write_text(json.dumps(
        {"plates": [{"plate": "L0", "registration": {"translation_draft_to_dxf": [50.0, 20.0]}}]}))
    return SimpleNamespace(draft_dir=draft)


def test_proposal_dxf_round_trip_gives_the_same_rooms(tmp_path):
    env = box(0, 0, 30, 20)
    lines = [[(0, 9), (20, 9)], [(0, 11), (20, 11)], [(20, 0), (20, 9)], [(20, 11), (20, 20)],
             *wall(10, 0, 9, gap=(4, 5))]
    faces, _ = partition(lines, env)
    project = _project(tmp_path, env)
    dxf = tmp_path / "proposal.dxf"
    write_dxf(dxf, network(faces, env), env, 50.0, 20.0)
    ops = faces_to_operations(project, dxf, plate="L0")
    assert len(ops) == len(faces)
    model = engine.to_dragonfly([engine.Plate("L0", list(env.exterior.coords)[:-1], 0.0, 3.0)])
    model, res = apply(model, ops)
    assert all(r.status == "applied" for r in res), [(r.id, r.detail) for r in res]
    got = sorted(round(r.floor_area, 1) for b in model.buildings for s in b.unique_stories
                 for r in s.room_2ds)
    assert got == areas(faces)


def test_face_op_equal_to_room_is_a_noop_and_spanning_two_rooms_is_rejected():
    model = engine.to_dragonfly([engine.Plate("R", [(0, 0), (10, 0), (10, 10), (0, 10)], 0.0, 3.0)])
    T = {"kind": "test"}
    model, res = apply(model, [{"id": "f1", "op": "split", "targets": "auto",
                                "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]], "origin": T}])
    assert res[0].status == "applied" and "nothing to split" in res[0].detail
    model, res = apply(model, [
        {"id": "f2", "op": "split", "targets": "auto", "polygon": [[0, 0], [5, 0], [5, 10], [0, 10]],
         "origin": T},
        {"id": "f3", "op": "split", "targets": "auto", "polygon": [[3, 0], [7, 0], [7, 10], [3, 10]],
         "origin": T}])
    assert res[0].status == "applied"
    assert res[1].status == "rejected" and "exactly one room" in res[1].detail


def test_grid_lines_are_not_walls():
    """Structural grid: lines crossing the whole building and sticking out at both ends."""
    grid = [[(-5, y), (25, y)] for y in (2.5, 5, 7.5)] + [[(x, -5), (x, 15)] for x in (5, 15)]
    faces, _ = partition(grid + wall(10, 0.2, 9.8, gap=(4, 5)), ENV)
    assert areas(faces) == [100.0, 100.0]  # only the real wall divides


def test_grid_and_annotation_layers_are_skipped(tmp_path):
    import ezdxf

    from bim2osm.review import dxf_polylines

    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_line((0, 0), (10, 0), dxfattribs={"layer": "I-WALL-____-MCUT"})
    msp.add_line((0, 5), (10, 5), dxfattribs={"layer": "S-GRID-____-OTLN"})
    msp.add_line((0, 6), (10, 6), dxfattribs={"layer": "A-AREA-____-IDEN"})
    msp.add_line((0, 7), (10, 7), dxfattribs={"layer": "PDF_MP_GENERICO"})
    doc.saveas(tmp_path / "p.dxf")
    ys = sorted(pl[0][1] for pl in dxf_polylines(tmp_path / "p.dxf"))
    assert ys == [0.0, 7.0]
