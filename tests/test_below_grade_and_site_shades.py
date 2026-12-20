"""F2.3 (2026-11-19): a basement with a sunken entrance (its walls with openings exposed, the rest against the ground)
and shades read from another IFC of the project (trees as one crown panel)."""

import json

import pytest

openstudio = pytest.importorskip("openstudio")


def test_expose_below_grade_only_the_walls_with_openings():
    from bim2osm.ifc_openings import expose_below_grade

    m = openstudio.model.Model()
    pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, -3), openstudio.Point3d(0, 6, -3),
                                    openstudio.Point3d(8, 6, -3), openstudio.Point3d(8, 0, -3)])
    sp = openstudio.model.Space.fromFloorPrint(pts, 3.0, m).get()
    for f in sp.surfaces():
        if f.surfaceType() == "Wall":
            f.setOutsideBoundaryCondition("Ground")
    rec = {"ifc_id": 1, "status": "unresolved", "host": "wall", "subsurface_type": "FixedWindow",
           "bounds_xy_m": [3.0, -0.1, 4.5, 0.1], "z_min_m": -2.0, "z_max_m": -0.8}
    exposed = expose_below_grade(m, [rec], {"wall_plane_tolerance_m": 0.6, "edge_margin_m": 0.02, "minimum_width_m": 0.25,
                                            "minimum_height_m": 0.25})
    bc = sorted(f.outsideBoundaryCondition() for f in sp.surfaces() if f.surfaceType() == "Wall")
    assert rec["status"] == "compiled" and len(exposed) == 1
    assert bc == ["Ground", "Ground", "Ground", "Outdoors"]


def test_tree_shade_from_another_ifc(synthetic_ifc_project):
    from fixtures.synthetic_ifc import run_to_rooms

    from bim2osm.extract import Project
    from bim2osm.ifc_openings import shading

    run_to_rooms(synthetic_ifc_project)
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    cfg["ifc_shading"] = {"rules": [{"ifc": "inputs/ifc/model.ifc", "ifc_class": "IfcWall", "include_regex": [".*"],
                                     "kind": "tree", "transmittance": 0.4}]}
    (synthetic_ifc_project / "project.json").write_text(json.dumps(cfg))
    recs = shading(Project.load(synthetic_ifc_project))
    assert recs and all(r["kind"] == "tree" and r["transmittance"] == 0.4 and len(r["polygons"][0]) == 4 for r in recs)
    z = [p[2] for p in recs[0]["polygons"][0]]
    assert min(z) > 0  # the crown starts above the trunk


def test_a_deep_window_box_is_placed_on_its_wall():
    """A window whose plan box is deeper than wide (frame or sill, 1.0 x 1.5 m) still finds its facade wall."""
    from bim2osm.ifc_openings import _add_wall, _wall_segments

    m = openstudio.model.Model()
    pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, 0), openstudio.Point3d(0, 6, 0),
                                    openstudio.Point3d(8, 6, 0), openstudio.Point3d(8, 0, 0)])
    openstudio.model.Space.fromFloorPrint(pts, 3.0, m)
    rec = {"ifc_id": 2, "subsurface_type": "FixedWindow", "bounds_xy_m": [3.0, -0.75, 4.0, 0.75], "z_min_m": 0.5, "z_max_m": 2.0}
    names = _add_wall(m, rec, _wall_segments(m), {"wall_plane_tolerance_m": 0.6, "edge_margin_m": 0.02,
                                                   "minimum_width_m": 0.25, "minimum_height_m": 0.25}, {})
    assert len(names) == 1


def test_a_window_across_two_storeys_gets_a_piece_on_each_wall():
    from bim2osm.ifc_openings import _add_wall, _wall_segments

    m = openstudio.model.Model()
    for z in (0.0, 3.0):
        pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, z), openstudio.Point3d(0, 6, z),
                                        openstudio.Point3d(8, 6, z), openstudio.Point3d(8, 0, z)])
        openstudio.model.Space.fromFloorPrint(pts, 3.0, m).get()
    rec = {"ifc_id": 7, "host": "wall", "subsurface_type": "FixedWindow", "bounds_xy_m": [3.0, -0.1, 4.0, 0.1],
           "z_min_m": 2.3, "z_max_m": 3.6}
    names = _add_wall(m, rec, _wall_segments(m), {"minimum_height_m": 0.25, "edge_margin_m": 0.02})
    assert len(names) == 2
    assert round(sum(s.grossArea() for s in m.getSubSurfaces()), 2) == round(1.0 * (0.68 + 0.58), 2)


def test_the_compiler_never_reads_a_declined_guid(synthetic_ifc_project):
    """Step 6.6: ``ifc_shading.declined`` is final in the compiler too (an old config): a declined GUID inside a rule by
    type is left out, a rule by GUID left without GUIDs is dropped (never a rule matching everything)."""
    from fixtures.synthetic_ifc import run_to_rooms

    from bim2osm.extract import Project
    from bim2osm.ifc_openings import shading

    run_to_rooms(synthetic_ifc_project)
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    by_type = {"ifc": "inputs/ifc/model.ifc", "ifc_class": "IfcWall", "include_regex": [".*"], "kind": "tree",
               "transmittance": 0.4}
    cfg["ifc_shading"] = {"rules": [by_type]}
    (synthetic_ifc_project / "project.json").write_text(json.dumps(cfg))
    guids = [e["ifc_guid"] for r in shading(Project.load(synthetic_ifc_project)) for e in r["elements"]]
    assert len(guids) >= 2
    cfg["ifc_shading"] = {"rules": [by_type, {**by_type, "ifc_guid": [guids[0]]}],
                          "declined": [{"why": "a note"}, {"ifc_guid": [guids[0]], "why": "modeller, F2.3 r1 Q-01"}]}
    (synthetic_ifc_project / "project.json").write_text(json.dumps(cfg))
    left = [e["ifc_guid"] for r in shading(Project.load(synthetic_ifc_project)) for e in r["elements"]]
    assert left == guids[1:]
    cfg["ifc_shading"] = {"rules": [{**by_type, "ifc_guid": []}]}  # present but empty: matches nothing
    (synthetic_ifc_project / "project.json").write_text(json.dumps(cfg))
    assert shading(Project.load(synthetic_ifc_project)) == []
