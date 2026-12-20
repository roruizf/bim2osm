"""Stage B+C: normalized levels -> schema -> OSM; shaft carved on every level it crosses."""

import json
from collections import Counter

import pytest
from shapely.geometry import Polygon, box

from bim2osm.extract import Project
from bim2osm.schema import build, orthogonalize, snap_edges


def _ring(poly):
    return [list(c) for c in poly.exterior.coords[:-1]]


def test_orthogonalize_straightens_near_axis_edges():
    skew = Polygon([(0, 0), (20, 0.3), (20, 10), (0, 10)])  # bottom edge 0.86 deg off
    out, fixed = orthogonalize(skew, 3.0)
    assert fixed >= 1
    assert out.area == pytest.approx(out.minimum_rotated_rectangle.area, abs=0.01)


def test_schema_builds_stack_with_shaft_and_extra(tmp_path):
    shaft = box(2, 2, 4, 4)
    levels = {
        "B1": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []},
        "L1": {"outline": _ring(box(0, 0, 20, 10)), "separate_faces": [
                   {"polygon": _ring(box(25, 0, 28, 3)), "role": "labelled", "label": "Interior booth"}],
               "inside_faces": [{"polygon": _ring(shaft), "role": "vertical"}]},
        "L2": {"outline": _ring(box(0, 0, 12, 10)), "separate_faces": [],
               "inside_faces": [{"polygon": _ring(shaft), "role": "vertical"}]},
    }
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    project = Project(root=tmp_path, cfg={
        "levels": [{"name": "B1", "height": 4.5}, {"name": "L1", "height": 3.2}, {"name": "L2", "height": 3.2}],
        "base_floor": "L1", "include_labels": ["Interior booth"], "compile_step": "C3"})
    r = build(project)
    osm = r["osm"]
    names = sorted(s.nameString() for s in osm.getSpaces())
    assert sum(1 for n in names if "vertical" in n.lower()) == 2  # shaft on L1 and L2
    assert any("booth" in n.lower() for n in names)
    assert sum(s.floorArea() for s in osm.getSpaces()) == pytest.approx(200 + 200 + 9 + 120, abs=0.5)
    kinds = Counter((s.surfaceType(), s.outsideBoundaryCondition()) for s in osm.getSurfaces())
    assert kinds[("RoofCeiling", "Outdoors")] >= 2  # L1 exposed part + L2 roof
    assert r["summary"]["z"] == {"B1": -4.5, "L1": 0.0, "L2": 3.2}
    assert (tmp_path / "work" / "B" / "L1.dxf").exists()


def test_step_c1_one_space_per_level_and_surface_adjacency(tmp_path):
    levels = {"B1": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []},
              "L1": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []},
              "L2": {"outline": _ring(box(0, 0, 12, 10)), "inside_faces": [], "separate_faces": []}}
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    project = Project(root=tmp_path, cfg={
        "levels": [{"name": "B1", "height": 4.5}, {"name": "L1", "height": 3.2}, {"name": "L2", "height": 3.2}],
        "base_floor": "L1"})
    r = build(project)
    osm = r["osm"]
    assert len(osm.getSpaces()) == 3
    assert all(row["ok"] for row in r["summary"]["check_vs_schema"])
    kinds = Counter((s.surfaceType(), s.outsideBoundaryCondition()) for s in osm.getSurfaces())
    assert kinds[("RoofCeiling", "Surface")] == 2   # B1 under L1, L1 under L2 (part)
    assert kinds[("RoofCeiling", "Outdoors")] == 2  # L1 exposed part + L2 roof
    assert kinds[("Floor", "Ground")] == 1


def test_snap_edges_moves_whole_edge_onto_parallel_edge_below():
    below = Polygon([(0, 0), (20, 0), (20, 10), (12, 10), (12, 6), (0, 6)])
    upper = Polygon([(0, 0), (20, 0), (20, 6.05), (0, 6.05)])  # corners not near the edge below
    out, moved = snap_edges(upper, below, 0.5)
    assert moved == 1
    assert out.difference(below).area == pytest.approx(0, abs=1e-6)  # no sliver left
    assert out.area == pytest.approx(120, abs=1e-6)


def test_step_c2_extra_is_own_space_and_exposed_floors_convex(tmp_path):
    # L2 overhangs L1 on the right; a booth under the overhang touches L2's floor (U-shaped exposed part)
    levels = {"L1": {"outline": _ring(box(0, 0, 10, 10)), "inside_faces": [], "separate_faces": [
                  {"polygon": _ring(box(13, 0, 16, 3)), "role": "labelled", "label": "Interior booth"}]},
              "L2": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []}}
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    project = Project(root=tmp_path, cfg={
        "levels": [{"name": "L1", "height": 3.0}, {"name": "L2", "height": 3.0}], "base_floor": "L1",
        "include_labels": ["Interior booth"], "compile_step": "C2"})
    r = build(project)
    osm = r["osm"]
    assert sorted(s.nameString() for s in osm.getSpaces()) == ["L1_Interior_booth_Space", "L1_Space", "L2_Space"]
    assert all(row["ok"] for row in r["summary"]["check_vs_schema"])
    exposed = [s for s in osm.getSurfaces() if (s.surfaceType(), s.outsideBoundaryCondition()) == ("Floor", "Outdoors")]
    assert len(exposed) == 3 and r["summary"]["exposed_floors_split_convex"] == 1
    for s in exposed:
        poly = Polygon([(v.x(), v.y()) for v in s.vertices()])
        assert poly.convex_hull.area == pytest.approx(poly.area, abs=1e-6)
    assert sum(s.grossArea() for s in exposed) == pytest.approx(100 - 9, abs=1e-3)
    booth = next(s for s in osm.getSpaces() if "booth" in s.nameString())
    assert Counter(f.outsideBoundaryCondition() for f in booth.surfaces())["Surface"] == 1  # ceiling = L2 floor


def test_step_c4_each_room_a_space_with_hole(tmp_path):
    import ezdxf

    levels = {"L1": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []},
              "L2": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []}}
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    out = tmp_path / "work" / "B"
    out.mkdir(parents=True)
    rooms = {"L1": {"L1_R01": box(0, 0, 20, 10), "L1_R02": box(8, 4, 10, 6)},  # hall around a free-standing lift
             "L2": {"L2_R01": box(0, 0, 12, 10), "L2_R02": box(12, 0, 20, 10)}}
    for lv, rs in rooms.items():
        doc = ezdxf.new()
        msp = doc.modelspace()
        for name, b in rs.items():
            msp.add_lwpolyline(list(b.exterior.coords)[:-1], close=True, dxfattribs={"layer": "B2O_ROOMS"})
            msp.add_text(name, dxfattribs={"layer": "B2O_ROOMS"}).set_placement(
                (b.bounds[0] + 0.5, b.bounds[1] + 0.5))
        doc.saveas(out / f"{lv}-rooms.dxf")
    project = Project(root=tmp_path, cfg={
        "levels": [{"name": "L1", "height": 3.0}, {"name": "L2", "height": 3.0}], "base_floor": "L1",
        "compile_step": "C4"})
    r = build(project)
    osm = r["osm"]
    assert len(osm.getSpaces()) == 4
    assert all(row["ok"] for row in r["summary"]["check_vs_schema"])
    hall = next(row for row in r["summary"]["check_vs_schema"] if row["room"] == "L1_R01")
    assert hall["area_osm"] == pytest.approx(196, abs=0.01)  # 200 minus the lift


def test_step_c5_windows_and_doors_on_space_walls(tmp_path):
    import ezdxf

    from bim2osm import audit

    levels = {"L1": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []}}
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    out = tmp_path / "work" / "B"
    out.mkdir(parents=True)
    doc = ezdxf.new()
    msp = doc.modelspace()
    for name, b in (("L1_R01", box(0, 0, 10, 10)), ("L1_R02", box(10, 0, 20, 10))):
        msp.add_lwpolyline(list(b.exterior.coords)[:-1], close=True, dxfattribs={"layer": "B2O_ROOMS"})
        msp.add_text(name, dxfattribs={"layer": "B2O_ROOMS"}).set_placement((b.bounds[0] + 1, b.bounds[1] + 1))
    doc.saveas(out / "L1-rooms.dxf")
    # ring of box(0,0,20,10) starts at (20,0) going ccw: glazing on the first 20 m (east 10 m + north 10 m)
    (out / "L1-openings.json").write_text(json.dumps({
        "glazed_runs": [[0.0, 20.0]], "doors": [[14.0, 15.2]],
        "window": {"sill": 1.0, "head": 2.6}, "door": {"head": 2.1}}))
    project = Project(root=tmp_path, cfg={"levels": [{"name": "L1", "height": 3.0}], "base_floor": "L1",
                                                 "compile_step": "C5"})
    r = build(project)
    osm = r["osm"]
    kinds = Counter(s.subSurfaceType() for s in osm.getSubSurfaces())
    assert kinds["Door"] == 1 and kinds["FixedWindow"] == 3  # east wall, north wall split by the door
    report = audit.audit(osm, None, tmp_path / "sim", require_g1=False)
    assert report["approved"], [c for c in report["checks"] if c["verdict"] == "FAIL"]


def _rooms_dxf(out, lv, rooms):
    import ezdxf

    doc = ezdxf.new()
    msp = doc.modelspace()
    for name, b in rooms.items():
        msp.add_lwpolyline(list(b.exterior.coords)[:-1], close=True, dxfattribs={"layer": "B2O_ROOMS"})
        msp.add_text(name, dxfattribs={"layer": "B2O_ROOMS"}).set_placement(b.representative_point().coords[0])
    doc.saveas(out / f"{lv}-rooms.dxf")


def test_edited_outline_is_used_as_is_and_checked(tmp_path):
    """F2.1: an outline approved in the editor (work/B/<level>-envelope.json) replaces the automatic B of
    that storey without re-schematizing; storeys without one still come from plan A."""
    skewed = Polygon([(0, 0), (20, 0), (20, 10), (0.25, 10), (0.1, 5)])  # automatic B keeps a step here
    levels = {"L1": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []},
              "L2": {"outline": _ring(skewed), "inside_faces": [], "separate_faces": []}}
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    out = tmp_path / "work" / "B"
    out.mkdir(parents=True)
    (out / "L2-envelope.json").write_text(json.dumps({"level": "L2", "polygon": _ring(box(0, 0, 20, 10)),
                                                       "holes": [], "steps": [3, 4]}))
    project = Project(root=tmp_path, cfg={
        "levels": [{"name": "L1", "height": 3.0}, {"name": "L2", "height": 3.0}], "base_floor": "L1"})
    r = build(project)
    s = r["summary"]
    assert Polygon(s["envelopes"]["L2"]).equals(box(0, 0, 20, 10))
    assert s["levels"]["L2"]["envelope_source"] == "editor (2 steps)"
    assert all(c["ok"] for c in s["levels"]["L2"]["edited_checks"])
    assert "envelope_source" not in s["levels"]["L1"]
    assert all(row["ok"] for row in s["check_vs_schema"])
    kinds = Counter((x.surfaceType(), x.outsideBoundaryCondition()) for x in r["osm"].getSurfaces())
    assert kinds[("RoofCeiling", "Surface")] == 1  # L2 sits exactly on L1: no sliver of exposed roof


def test_edited_outline_checks_flag_skew_near_vertices_and_slivers():
    from bim2osm.schema import check_edited_envelope

    env = Polygon([(0, 0), (20, 0), (20, 10.2), (0.005, 10.2), (0, 10.2), (0, 5)])  # 0.2 m off the storey below
    items = {c["check"]: c for c in check_edited_envelope(env, box(0, 0, 20, 10), box(0, 0, 20, 10))}
    assert not items["G6 vertices >= 10 mm"]["ok"]
    assert not items["CV aligned with the storey below"]["ok"]
    assert items["area vs normalised plan (+-2 %)"]["ok"]
    skew = check_edited_envelope(Polygon([(0, 0), (20, 0), (20, 10), (0.3, 10)]), box(0, 0, 20, 10), None)
    assert not next(c for c in skew if c["check"] == "orthogonal")["ok"]


def test_patio_hole_compiles_with_outdoor_walls_and_exposed_roof_below(tmp_path):
    levels = {"L1": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []},
              "L2": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []}}
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    out = tmp_path / "work" / "B"
    out.mkdir(parents=True)
    patio = box(8, 3, 12, 7)
    (out / "L2-envelope.json").write_text(json.dumps({"level": "L2", "polygon": _ring(box(0, 0, 20, 10)),
                                                       "holes": [_ring(patio)], "steps": [1]}))
    _rooms_dxf(out, "L1", {"L1_R01": box(0, 0, 20, 10)})
    _rooms_dxf(out, "L2", {"L2_R01": box(0, 0, 8, 10), "L2_R02": box(12, 0, 20, 10),
                           "L2_R03": box(8, 0, 12, 3), "L2_R04": box(8, 7, 12, 10)})
    project = Project(root=tmp_path, cfg={
        "levels": [{"name": "L1", "height": 3.0}, {"name": "L2", "height": 3.0}], "base_floor": "L1",
        "compile_step": "C4"})
    r = build(project)
    s = r["summary"]
    assert s["envelope_holes"]["L2"] and all(row["ok"] for row in s["check_vs_schema"])
    osm = r["osm"]
    walls_on_patio, roof_under_patio = 0, 0.0
    for srf in osm.getSurfaces():
        t = srf.space().get().transformation()
        pts = [t * v for v in srf.vertices()]
        xs, ys, zs = [p.x() for p in pts], [p.y() for p in pts], [p.z() for p in pts]
        if srf.surfaceType() == "Wall" and srf.outsideBoundaryCondition() == "Outdoors" \
                and all(8 - 1e-6 <= x <= 12 + 1e-6 for x in xs) and all(3 - 1e-6 <= y <= 7 + 1e-6 for y in ys):
            walls_on_patio += 1
        if srf.surfaceType() == "RoofCeiling" and srf.outsideBoundaryCondition() == "Outdoors" \
                and max(zs) == pytest.approx(3.0):
            roof_under_patio += Polygon(list(zip(xs, ys))).area
    assert walls_on_patio == 4
    assert roof_under_patio == pytest.approx(16.0, abs=0.01)


def test_room_outside_an_edited_outline_is_refused(tmp_path):
    levels = {"L1": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []}}
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    out = tmp_path / "work" / "B"
    out.mkdir(parents=True)
    (out / "L1-envelope.json").write_text(json.dumps({"level": "L1", "polygon": _ring(box(0, 0, 18, 10)), "holes": []}))
    _rooms_dxf(out, "L1", {"L1_R01": box(0, 0, 10, 10), "L1_R02": box(10, 0, 20, 10)})
    project = Project(root=tmp_path, cfg={"levels": [{"name": "L1", "height": 3.0}], "base_floor": "L1",
                                                  "compile_step": "C4"})
    with pytest.raises(ValueError, match="L1_R02"):
        build(project)


def test_drop_duplicate_exposed_floor_left_by_intersection():
    """A copy of a paired floor, left Outdoors by the surface intersection, is removed; the paired one stays."""
    import openstudio

    from bim2osm.schema import drop_duplicate_exposed

    m = openstudio.model.Model()
    up, down = openstudio.model.Space(m), openstudio.model.Space(m)
    up.setName("up")
    down.setName("down")
    sq = lambda z, rev: openstudio.Point3dVector([openstudio.Point3d(x, y, z) for x, y in
                                                 ([(0, 0), (0, 2), (2, 2), (2, 0)] if rev else [(0, 0), (2, 0), (2, 2), (0, 2)])])
    floor = openstudio.model.Surface(sq(3, True), m)
    floor.setSpace(up)
    ceiling = openstudio.model.Surface(sq(3, False), m)
    ceiling.setSpace(down)
    floor.setAdjacentSurface(ceiling)
    copy = openstudio.model.Surface(sq(3, True), m)
    copy.setName("copy")
    copy.setSpace(up)
    copy.setOutsideBoundaryCondition("Outdoors")
    other = openstudio.model.Surface(openstudio.Point3dVector([openstudio.Point3d(x, y, 3) for x, y in
                                                               [(5, 0), (5, 2), (7, 2), (7, 0)]]), m)
    other.setSpace(up)
    other.setOutsideBoundaryCondition("Outdoors")
    assert floor.surfaceType() == "Floor" and copy.surfaceType() == "Floor"
    assert drop_duplicate_exposed(m) == ["copy"]
    names = {s.nameString() for s in m.getSurfaces()}
    assert "copy" not in names and other.nameString() in names and floor.adjacentSurface().is_initialized()
