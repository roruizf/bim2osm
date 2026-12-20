"""Simple flat energetic proposals: geometry reduction, source guards and partition checks."""

import json

import ezdxf
import openstudio
import pytest
from shapely.geometry import Polygon, box, mapping

from bim2osm.energy_draft import _geometry_hash, approved_room_plates, build, massing_plates
from bim2osm.extract import Project
from bim2osm.schema import convex_outdoor_walls


def project(tmp_path, elements, checks=None):
    (tmp_path / "work/A").mkdir(parents=True)
    (tmp_path / "work/A/levels.json").write_text(json.dumps({
        "RAW": {"outline": [[0, 0], [10, 0], [10, 8], [5, 8], [5, 7.9], [0, 7.9]],
                "outline_holes": [[[2, 2], [2.1, 2], [2.1, 2.1], [2, 2.1]]]}}))
    return Project(root=tmp_path, cfg={"energy_draft": {
        "why": "approved energetic simplification", "elements": elements,
        "partition_checks": checks or []}})


def item(name="R", bounds=None):
    return {"id": name, "source_views": ["RAW"], "mode": "rectangle", "role": "roof", "group": "roof",
            "bounds": bounds or [0, 0, 10, 8], "z_m": 4.5, "why": "flat rectangular proposal"}


def test_rectangular_draft_has_four_corners_no_holes_and_flat_elevation(tmp_path):
    p = project(tmp_path, [item()], [{"group": "roof", "bounds": [0, 0, 10, 8]}])
    r = build(p)
    e = r["report"]["elements"][0]
    assert e["vertices"] == 4 and e["holes"] == 0
    assert e["area_m2"] == pytest.approx(80)
    assert e["source_coverage"] > 0.99
    cad = ezdxf.readfile(r["out"] / "outlines.dxf")
    poly = next(iter(cad.modelspace().query('LWPOLYLINE[layer=="B2O_ROOF"]')))
    assert poly.closed and len(poly) == 4 and poly.dxf.elevation == pytest.approx(4.5)
    assert cad.units == 6
    assert not r["report"]["compiled_osm"]


def test_partition_rejects_overlap_before_writing_any_draft(tmp_path):
    p = project(tmp_path, [item("A"), item("B")], [{"group": "roof", "bounds": [0, 0, 10, 8]}])
    with pytest.raises(ValueError, match="overlapping"):
        build(p)
    assert not (tmp_path / "work/B").exists()


def test_large_extrapolation_is_rejected(tmp_path):
    p = project(tmp_path, [item(bounds=[0, 0, 100, 80])])
    with pytest.raises(ValueError, match="source coverage"):
        build(p)
    assert not (tmp_path / "work/B").exists()


def test_declared_partition_must_cover_the_scope(tmp_path):
    p = project(tmp_path, [item(bounds=[0, 0, 5, 8])], [{"group": "roof", "bounds": [0, 0, 10, 8]}])
    with pytest.raises(ValueError, match="does not cover"):
        build(p)


def test_source_anchored_polygon_can_be_simplified_without_becoming_a_rectangle(tmp_path):
    source = [[0, 3.9], [5.1, 3.9], [5.1, 0], [6.2, 0],
              [6.2, 8], [5.0, 8], [5.0, 4.1], [0, 4.1]]
    proposed = [[0, 3.9], [5, 3.9], [5, 0], [6.2, 0],
                [6.2, 8], [5, 8], [5, 4.1], [0, 4.1]]
    element = {"id": "T", "role": "floor", "group": "ground", "source_polygon": source,
               "source_why": "measured wall axes", "mode": "polygon",
               "proposed_polygon": proposed, "proposal_why": "one straight shared stem axis",
               "z_m": 0, "why": "simple T corridor"}
    result = build(project(tmp_path, [element]))["report"]["elements"][0]
    assert result["vertices"] == 8
    assert result["source_coverage"] > 0.95
    assert result["proposal_why"] == "one straight shared stem axis"


def test_partition_can_target_a_normalized_source_view(tmp_path):
    left = item("L", [0, 0, 5, 8])
    right = item("R", [5, 0, 10, 8])
    p = project(tmp_path, [left, right], [{"group": "roof", "source_views": ["RAW"]}])
    # The source has a small notch and hole, so two rectangles are not an exact partition.
    with pytest.raises(ValueError, match="does not cover"):
        build(p)


def test_massing_plates_keep_declared_variable_heights(tmp_path):
    elements = [item("LOW", [0, 0, 5, 8]), item("HIGH", [5, 0, 10, 8])]
    elements[0].update({"role": "floor", "z_m": 0, "top_z_m": 4})
    elements[1].update({"role": "floor", "z_m": 0, "top_z_m": 7})
    p = project(tmp_path, elements)
    p.cfg["massing_draft"] = {"approved_by": "human ok", "why": "coarse review",
                                "volume_elements": ["LOW", "HIGH"]}
    report = build(p)["report"]
    plates = massing_plates(p, report)
    assert [plate.floor_to_floor for plate in plates] == [4, 7]
    assert all(plate.ground_contact and plate.top_exposed for plate in plates)


def test_nonconvex_outdoor_wall_is_split_for_energyplus_shading():
    model = openstudio.model.Model()
    space = openstudio.model.Space(model)
    points = [(0, 0), (0, 3), (1, 3), (1, 1), (3, 1), (3, 0)]
    wall = openstudio.model.Surface(
        openstudio.Point3dVector([openstudio.Point3d(x, 0, z) for x, z in points]), model)
    wall.setSpace(space)
    wall.setSurfaceType("Wall")
    wall.setOutsideBoundaryCondition("Outdoors")
    assert convex_outdoor_walls(model) == 1
    walls = model.getSurfaces()
    assert len(walls) == 2
    for surface in walls:
        poly = Polygon([(v.x(), v.z()) for v in surface.vertices()])
        assert poly.convex_hull.area == pytest.approx(poly.area)


def test_approved_room_plates_create_explicit_occupied_and_air_stacks(tmp_path):
    review_path = tmp_path / "work/B/review.json"
    review_path.parent.mkdir(parents=True)
    rooms = {
        "admin_ground": [{"code": "A.A.0-01", "geometry": mapping(Polygon([(0, 0), (2, 0), (2, 2), (0, 2)]))}],
        "admin_upper": [{"code": "A.A.1-01", "geometry": mapping(Polygon([(0, 0), (2, 0), (2, 2), (0, 2)]))}],
        "nave_ground": [{"code": "A.P.0-01", "geometry": mapping(Polygon([(2, 0), (5, 0), (5, 2), (2, 2)]))}],
    }
    review_path.write_text(json.dumps({"rooms": rooms}))
    set_cfg = {
        "A_ADMIN_P0": {"records": "admin_ground", "z_m": 0, "top_z_m": 3,
                       "count": 1, "geometry_sha256": _geometry_hash(rooms["admin_ground"])},
        "A_ADMIN_P1": {"records": "admin_upper", "z_m": 3, "top_z_m": 5,
                       "count": 1, "geometry_sha256": _geometry_hash(rooms["admin_upper"])},
        "A_NAVE_P0": {"records": "nave_ground", "z_m": 0,
                      "count": 1, "geometry_sha256": _geometry_hash(rooms["nave_ground"])},
    }
    p = Project(root=tmp_path, cfg={
        "approved_room_sets": {"geometry": "work/B/review.json#/rooms", "sets": set_cfg},
        "approved_room_compile": {
            "occupied_tops_m": {"A.P.0-01": 2}, "air_tops_m": {"A.P.0-01": 6},
            "room_stack_rules": [
                {"set": "A_ADMIN_P0", "name_prefix": "OCC_", "ground_contact": True,
                 "top_exposed": False},
                {"set": "A_NAVE_P0", "name_prefix": "OCC_", "ground_contact": True,
                 "top_by_code": "occupied_tops_m",
                 "air": {"mode": "per_room", "name_prefix": "AIR_",
                         "top_by_code": "air_tops_m"}},
                {"set": "A_ADMIN_P1", "name_prefix": "OCC_", "top_exposed": False,
                 "air": {"mode": "per_room", "name_prefix": "AIR_", "top_z_m": 6}},
            ],
            "retain_massing": [],
            "unresolved_volumes": [{"id": "UNRESOLVED", "bounds": [5, 0, 6, 2],
                                    "z_m": 3, "top_z_m": 6, "why": "unknown use"}],
        },
    })
    plates = approved_room_plates(p, {"elements": []})
    by_name = {plate.name: plate for plate in plates}
    assert len(plates) == 6
    assert by_name["OCC_A.P.0-01"].floor_to_floor == pytest.approx(2)
    assert by_name["AIR_A.P.0-01"].floor_z == pytest.approx(2)
    assert by_name["AIR_A.P.0-01"].floor_to_floor == pytest.approx(4)
    assert by_name["AIR_A.A.1-01"].floor_z == pytest.approx(5)
    assert by_name["UNRESOLVED"].top_exposed
    p.cfg["approved_room_compile"]["room_stack_rules"][2]["air"] = {
        "mode": "union", "id": "AIR_UPPER", "top_z_m": 6,
    }
    p.cfg["approved_room_compile"]["maximum_top_z_m"] = 6
    single = {plate.name: plate for plate in approved_room_plates(p, {"elements": []})}
    assert "AIR_UPPER" in single
    assert "AIR_A.A.1-01" not in single
    assert max(plate.floor_z + plate.floor_to_floor for plate in single.values()) == pytest.approx(6)

    p.cfg["massing_draft"] = {"approved_by": "test", "why": "test",
                              "volume_elements": ["WAREHOUSE_B"]}
    p.cfg["approved_room_compile"]["retain_massing"] = ["WAREHOUSE_B"]
    p.cfg["approved_room_compile"]["coarse_subvolume_splits"] = [{
        "id": "ADMIN_B", "parent": "WAREHOUSE_B",
        "polygon": [[6, 0], [8, 0], [8, 2], [6, 2]],
        "z_m": 0, "top_z_m": 6, "why": "approved future admin",
    }]
    draft = {"elements": [{"id": "WAREHOUSE_B", "polygon": mapping(box(6, 0, 10, 2)),
                           "z_m": 0, "top_z_m": 6, "height_status": "approved", "why": "source"}]}
    split = {plate.name: plate for plate in approved_room_plates(p, draft)}
    assert Polygon(split["ADMIN_B"].polygon).area == pytest.approx(4)
    assert Polygon(split["WAREHOUSE_B"].polygon).area == pytest.approx(4)
    assert Polygon(split["ADMIN_B"].polygon).union(Polygon(split["WAREHOUSE_B"].polygon)).area == pytest.approx(8)
