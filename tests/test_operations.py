"""E4 synthetic tests: each operation, each rejection rule (Codex review 2026-10-29 included),
reproducibility, adjacency after a split, and DXF cut import."""

import json
from types import SimpleNamespace

import ezdxf
import pytest

from bim2osm import engine
from bim2osm.cuts import CutConflict, cuts_to_operations, read_cut_lines
from bim2osm.operations import AUTO_MAX_OVERSHOOT, apply, model_hash

T = {"kind": "test"}


def square(name="R", w=10.0, h=10.0):
    plate = engine.Plate(name, [(0, 0), (w, 0), (w, h), (0, h)], 0.0, 3.0,
                         ground_contact=True, top_exposed=True)
    return engine.to_dragonfly([plate])


def rooms(model):
    return {r.identifier: r for b in model.buildings for s in b.unique_stories for r in s.room_2ds}


def run(ops, model=None):
    return apply(model or square(), ops)


SPLIT_X5 = {"id": "s", "op": "split", "targets": ["R"], "line": [[5, -1], [5, 11]], "origin": T}


@pytest.mark.parametrize("geometry", [
    {"line": [[5, -1], [5, 11]]},
    {"polyline": [[5, -1], [5, 11]]},
    {"polyline": [[-1, 5], [5, 5], [5, 11]]},
    {"polygon": [[0, 0], [4, 0], [4, 4], [0, 4]]},
])
def test_split_conserves_area_and_names(geometry):
    m, res = run([{"id": "s", "op": "split", "targets": ["R"], **geometry, "origin": T,
                   "names": [{"name": "A", "at": [1, 1]}]}])
    assert res[0].status == "applied", res[0].detail
    rs = rooms(m)
    assert "A" in rs and "R" not in rs
    assert sum(r.floor_area for r in rs.values()) == pytest.approx(100.0, abs=0.01)
    assert all(n == "A" or n.startswith("R-") for n in rs)


def test_split_children_share_a_surface_boundary():
    m, _ = run([SPLIT_X5])
    for room in rooms(m).values():
        kinds = [type(bc).__name__ for bc in room.boundary_conditions]
        assert kinds.count("Surface") == 1


def _rejects(ops, model=None, expect=""):
    model = model or square()
    before = model_hash(model)
    out, res = apply(model, ops + [{"id": "later", "op": "set_height", "target": "R",
                                    "floor_to_ceiling": 4, "origin": T}])
    rejected = [r for r in res if r.status == "rejected"]
    assert rejected, [(r.id, r.status) for r in res]
    assert expect in rejected[0].detail
    assert res[-1].status == "skipped"
    if rejected[0] is res[0]:
        assert model_hash(out) == before
    return rejected[0]


@pytest.mark.parametrize("op, expect", [
    ({"op": "split", "targets": ["R"], "line": [[5, -1], [5, 4]]}, "does not divide"),
    ({"op": "split", "targets": ["NOPE"], "line": [[5, -1], [5, 11]]}, "does not exist"),
    ({"op": "split", "targets": ["R", "R"], "line": [[5, -1], [5, 11]]}, "repeated targets"),
    ({"op": "explode", "targets": ["R"]}, "unknown op"),
    ({"op": "split_vertical", "targets": ["R"], "line": [[5, -1], [5, 11]]}, "needs a polygon"),
    ({"op": "split", "targets": ["R"], "line": [[5, -1], [5, 11]],
      "names": [{"name": "X", "at": [5, 5]}]}, "matches 0 children"),
    ({"op": "split", "targets": ["R"], "line": [[5, -1], [5, 11]],
      "names": [{"name": "X", "at": [20, 20]}]}, "matches 0 children"),
    ({"op": "split", "targets": ["R"], "line": [[5, -1], [5, 11]],
      "names": [{"name": "bad@name", "at": [1, 1]}]}, "invalid identifier"),
    ({"op": "set_height", "target": "R", "floor_to_ceiling": 0}, "> 0"),
    ({"op": "rectify", "target": "R", "segments": [[[0, 5], [10, 5]]], "tolerance": 6}, "G2"),
    ({"op": "join"}, "malformed"),
])
def test_rejections_leave_model_unchanged(op, expect):
    _rejects([{"id": "x", **op, "origin": T}], expect=expect)


@pytest.mark.parametrize("origin", [None, {}, {"kind": "agent"}, {"kind": "dxf", "file": "a.dxf"}])
def test_origin_is_required_and_typed(origin):
    op = {"id": "x", "op": "set_height", "target": "R", "floor_to_ceiling": 4}
    if origin is not None:
        op["origin"] = origin
    _rejects([op], expect="origin")


def test_duplicate_child_name_is_rejected():
    ops = [SPLIT_X5, {"id": "t", "op": "split", "targets": ["R-1"], "line": [[-1, 5], [6, 5]],
                      "origin": T, "names": [{"name": "R-2", "at": [1, 1]}]}]
    _rejects(ops, expect="already exists")


def test_join_restores_parent_area():
    m, res = run([SPLIT_X5, {"id": "j", "op": "join", "targets": ["R-1", "R-2"], "name": "J",
                             "origin": T}])
    assert res[-1].status == "applied", res[-1].detail
    assert rooms(m)["J"].floor_area == pytest.approx(100.0, abs=0.01)


def test_join_rejects_different_heights_and_gaps():
    ops = [SPLIT_X5, {"id": "h", "op": "set_height", "target": "R-1", "floor_to_ceiling": 6,
                      "origin": T},
           {"id": "j", "op": "join", "targets": ["R-1", "R-2"], "name": "J", "origin": T}]
    assert "differ in floor_to_ceiling_height" in _rejects(ops).detail
    a = engine.Plate("A", [(0, 0), (1, 0), (1, 1), (0, 1)], 0.0, 3.0)
    b = engine.Plate("B", [(1.005, 0), (2.005, 0), (2.005, 1), (1.005, 1)], 0.0, 3.0)
    gap_model = engine.to_dragonfly([a, b])
    rs = list(rooms(gap_model).values())  # Plate gives one story each: move B into A's story
    gap_model.buildings[0].unique_stories[0].room_2ds = rs
    _, res = apply(gap_model, [{"id": "j", "op": "join", "targets": ["A", "B"], "name": "J",
                                "origin": T}])
    assert res[0].status == "rejected" and "contiguous" in res[0].detail


def test_set_height():
    m, _ = run([{"id": "h", "op": "set_height", "target": "R", "floor_to_ceiling": 6.1, "origin": T}])
    assert rooms(m)["R"].floor_to_ceiling_height == 6.1


def test_repeat_story_stacks_on_top():
    m, res = run([{"id": "r", "op": "repeat_story", "story": "R_Story", "new_story": "S2",
                   "floor_z": 3.0, "origin": T}])
    assert res[0].status == "applied", res[0].detail
    rs = rooms(m)
    assert rs["R-S2"].floor_height == pytest.approx(3.0)
    assert not rs["R-S2"].is_ground_contact and rs["R-S2"].is_top_exposed
    assert not rs["R"].is_top_exposed


@pytest.mark.parametrize("new_story, floor_z, expect", [
    ("R_Story", 3.0, "already exists"),
    ("S2", 0.0, "only stacks on top"),
    ("S2", -3.0, "only stacks on top"),
])
def test_repeat_story_rejections(new_story, floor_z, expect):
    _rejects([{"id": "r", "op": "repeat_story", "story": "R_Story", "new_story": new_story,
               "floor_z": floor_z, "origin": T}], expect=expect)


def test_rectify_moves_edge_within_tolerance():
    m, res = run([{"id": "r", "op": "rectify", "target": "R", "segments": [[[10.2, -1], [10.2, 11]]],
                   "tolerance": 0.3, "origin": T}])
    assert res[0].status == "applied", res[0].detail
    assert rooms(m)["R"].floor_area == pytest.approx(102.0, abs=0.01)


def test_rectify_rejects_overlap_with_neighbour():
    ops = [SPLIT_X5, {"id": "r", "op": "rectify", "target": "R-1",
                      "segments": [[[5.2, -1], [5.2, 11]]], "tolerance": 0.3, "origin": T}]
    assert "overlap" in _rejects(ops).detail


def test_auto_targets_divided_rooms_and_reports_overshoot():
    m, _ = run([SPLIT_X5])
    overshoot = AUTO_MAX_OVERSHOOT / 3
    cut = {"id": "a", "op": "split", "targets": "auto", "line": [[5 - overshoot, 5], [11, 5]],
           "origin": T}
    m, res = apply(m, [cut])
    assert res[0].status == "applied", res[0].detail
    assert "overshoot" in res[0].detail and "R-1" in res[0].detail
    assert set(rooms(m)) == {"R-1", "R-2-1", "R-2-2"}


def test_auto_rejects_cut_ending_inside_a_room():
    m, _ = run([SPLIT_X5])
    cut = {"id": "a", "op": "split", "targets": "auto", "line": [[3, 5], [11, 5]], "origin": T}
    _, res = apply(m, [cut])
    assert res[0].status == "rejected" and "without dividing" in res[0].detail


def test_auto_ignores_cut_along_a_shared_wall_and_keeps_narrow_rooms():
    narrow = square("R", 10.0, 0.2)
    _m, res = apply(narrow, [{"id": "a", "op": "split", "targets": "auto",
                             "line": [[5, -1], [5, 1.2]], "origin": T}])
    assert res[0].status == "applied", res[0].detail  # a 0.20 m wide room is divided, not skipped
    m2, _ = run([SPLIT_X5])
    _, res = apply(m2, [{"id": "a", "op": "split", "targets": "auto",
                         "line": [[5, -1], [5, 11]], "origin": T}])
    assert res[0].status == "rejected" and "divides no room" in res[0].detail


def test_reproducible_hash():
    ops = [SPLIT_X5, {"id": "j", "op": "join", "targets": ["R-1", "R-2"], "name": "J", "origin": T}]
    assert model_hash(run(ops)[0]) == model_hash(run(ops)[0])


# --- DXF cuts -----------------------------------------------------------------------------------

def _dxf(path, entities):
    doc = ezdxf.new()
    doc.layers.add("SPLIT")
    msp = doc.modelspace()
    for kind, pts, layer, kw in entities:
        if kind == "line":
            msp.add_line(*pts, dxfattribs={"layer": layer})
        else:
            msp.add_lwpolyline(pts, format=kw.get("format", "xy"), close=kw.get("close", False),
                               dxfattribs={"layer": layer})
    doc.saveas(path)
    return path


def test_read_cut_lines_filters_layer_and_orders_by_handle(tmp_path):
    p = _dxf(tmp_path / "c.dxf", [("line", ((0, 0), (1, 1)), "SPLIT", {}),
                                  ("line", ((0, 0), (2, 2)), "OTHER", {}),
                                  ("poly", [(0, 0), (1, 0), (1, 1)], "SPLIT", {"close": True})])
    cuts = read_cut_lines(p, "SPLIT")
    assert len(cuts) == 2
    assert [int(c["handle"], 16) for c in cuts] == sorted(int(c["handle"], 16) for c in cuts)
    assert [c["closed"] for c in cuts] == [False, True]


def test_read_cut_lines_rejects_arcs(tmp_path):
    p = _dxf(tmp_path / "c.dxf", [("poly", [(0, 0, 1.0), (1, 0, 0)], "SPLIT", {"format": "xyb"})])
    with pytest.raises(CutConflict, match="bulge"):
        read_cut_lines(p, "SPLIT")


def _project(tmp_path, dx=100.0, dy=-50.0):
    draft = tmp_path / "draft"
    (draft / "review").mkdir(parents=True)
    (draft / "draft.dfjson").write_text(json.dumps(square().to_dict()))
    (draft / "review" / "review.json").write_text(json.dumps(
        {"plates": [{"plate": "R", "registration": {"translation_draft_to_dxf": [dx, dy]}}]}))
    return SimpleNamespace(draft_dir=draft)


def test_cuts_to_operations_transform_story_and_idempotency(tmp_path):
    project = _project(tmp_path)
    p = _dxf(tmp_path / "c.dxf", [("line", ((105, -51), (105, -39)), "SPLIT", {})])
    ops = cuts_to_operations(project, p, plate="R")
    assert len(ops) == 1
    op = ops[0]
    assert op["polyline"] == [[5.0, -1.0], [5.0, 11.0]]
    assert op["story"] == "R_Story" and op["targets"] == "auto"
    assert op["origin"]["kind"] == "dxf" and op["origin"]["handle"]
    assert cuts_to_operations(project, p, plate="R") == []
    spec = json.loads((project.draft_dir / "operations.json").read_text())
    m, res = apply(square(), spec["operations"])
    assert res[0].status == "applied" and len(rooms(m)) == 2


def test_cuts_conflict_when_a_known_handle_changes(tmp_path):
    project = _project(tmp_path)
    p = tmp_path / "c.dxf"
    _dxf(p, [("line", ((105, -51), (105, -39)), "SPLIT", {})])
    cuts_to_operations(project, p, plate="R")
    _dxf(p, [("line", ((106, -51), (106, -39)), "SPLIT", {})])  # same file, same first handle
    with pytest.raises(CutConflict, match="changed geometry"):
        cuts_to_operations(project, p, plate="R")


def test_sketchup_style_lines_are_chained(tmp_path):
    """SketchUp exports each edge as a LINE: an L-shaped cut and a 4-LINE rectangle come back whole."""
    p = _dxf(tmp_path / "su.dxf", [
        ("line", ((-1, 5), (5, 5)), "SPLIT", {}),
        ("line", ((5, 11), (5, 5)), "SPLIT", {}),  # reversed direction on purpose
        ("line", ((1, 1), (3, 1)), "SPLIT", {}), ("line", ((3, 1), (3, 3)), "SPLIT", {}),
        ("line", ((3, 3), (1, 3)), "SPLIT", {}), ("line", ((1, 3), (1, 1)), "SPLIT", {}),
    ])
    cuts = read_cut_lines(p, "SPLIT")
    assert len(cuts) == 2
    path = next(c for c in cuts if not c["closed"])
    assert {tuple(path["points"][0]), tuple(path["points"][-1])} == {(-1, 5), (5, 11)}
    assert len(path["points"]) == 3 and len(path["handles"]) == 2
    rect = next(c for c in cuts if c["closed"])
    assert len(rect["points"]) == 4


def test_ref_envelope_corrects_an_origin_shift(tmp_path):
    """The DXF came back shifted (e.g. SketchUp moved the origin): REF_ENVELOPE re-measures it."""
    project = _project(tmp_path, dx=100.0, dy=-50.0)
    shift = (100.0 + 7.0, -50.0 - 3.0)
    doc = ezdxf.new()
    for layer in ("SPLIT", "REF_ENVELOPE"):
        doc.layers.add(layer)
    msp = doc.modelspace()
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    for a, b in zip(sq, sq[1:] + sq[:1], strict=True):
        msp.add_line((a[0] + shift[0], a[1] + shift[1]), (b[0] + shift[0], b[1] + shift[1]),
                     dxfattribs={"layer": "REF_ENVELOPE"})
    msp.add_line((5 + shift[0], -1 + shift[1]), (5 + shift[0], 11 + shift[1]),
                 dxfattribs={"layer": "SPLIT"})
    doc.saveas(tmp_path / "shifted.dxf")
    op = cuts_to_operations(project, tmp_path / "shifted.dxf", plate="R")[0]
    assert op["polyline"] == [[5.0, -1.0], [5.0, 11.0]]
    assert op["origin"]["registration"] == pytest.approx(list(shift))


def test_regularize_removes_interior_jog_and_keeps_envelope():
    """Two 30 m halls whose shared wall has a 0.5 m jog (2.8 % of the 18 m wall): after regularize
    both are rectangles, total and footprint unchanged; a facade setback is never touched."""
    from shapely.geometry import Polygon as SP

    a = engine.Plate("A", [(0, 0), (30, 0), (30, 18), (30.5, 18), (30.5, 30), (0, 30)], 0.0, 3.0)
    b = engine.Plate("B", [(30, 0), (60, 0), (60, 30), (30.5, 30), (30.5, 18), (30, 18)], 0.0, 3.0)
    model = engine.to_dragonfly([a, b])
    story = model.buildings[0].unique_stories[0]
    story.room_2ds = [r for s in model.buildings[0].unique_stories for r in s.room_2ds]
    model.buildings[0]._unique_stories = (story,)
    model, res = apply(model, [{"id": "r", "op": "regularize", "max_jog": 1.0, "origin": T}])
    assert res[0].status == "applied", res[0].detail
    shapes = {r.identifier: SP([(v.x, v.y) for v in r.floor_geometry.boundary]) for r in rooms(model).values()}
    for poly in shapes.values():
        assert poly.area == pytest.approx(poly.minimum_rotated_rectangle.area, abs=0.01)
    assert sum(p.area for p in shapes.values()) == pytest.approx(1800.0, abs=0.01)
    # an envelope with a 0.5 m setback (single room) stays as drawn
    model2 = engine.to_dragonfly([engine.Plate("S", [(0, 0), (10, 0), (10, 9.5), (5, 9.5), (5, 10), (0, 10)],
                                               0.0, 3.0)])
    _, res2 = apply(model2, [{"id": "r", "op": "regularize", "max_jog": 1.0, "origin": T}])
    assert res2[0].status == "applied" and res2[0].detail == ""


def test_split_children_keep_ground_and_roof_flags():
    model = engine.to_dragonfly([engine.Plate("R", [(0, 0), (10, 0), (10, 10), (0, 10)], 0.0, 3.0,
                                              ground_contact=True, top_exposed=True)])
    for geometry in ({"line": [[5, -1], [5, 11]]}, {"polyline": [[-1, 5], [5, 5], [5, 11]]}):
        m, res = apply(model.duplicate(), [{"id": "s", "op": "split", "targets": "auto", **geometry,
                                            "origin": T}])
        assert res[0].status == "applied"
        assert all(r.is_ground_contact and r.is_top_exposed for r in rooms(m).values())


def test_regularize_keeps_a_step_that_matters_in_a_small_room():
    """A 0.3 m step on a 4 m wall (7.5 %) is architecture, not noise: kept at the default 3 %."""
    a = engine.Plate("A", [(0, 0), (4, 0), (4, 2), (4.3, 2), (4.3, 4), (0, 4)], 0.0, 3.0)
    b = engine.Plate("B", [(4, 0), (8, 0), (8, 4), (4.3, 4), (4.3, 2), (4, 2)], 0.0, 3.0)
    model = engine.to_dragonfly([a, b])
    story = model.buildings[0].unique_stories[0]
    story.room_2ds = [r for s in model.buildings[0].unique_stories for r in s.room_2ds]
    model.buildings[0]._unique_stories = (story,)
    _, res = apply(model, [{"id": "r", "op": "regularize", "max_jog": 1.0, "origin": T}])
    assert res[0].status == "applied" and res[0].detail == ""
