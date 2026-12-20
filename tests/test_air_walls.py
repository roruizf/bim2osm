"""Compound rooms (2026-11-19): a cut drawn as an air wall splits a room into functional areas of one air volume;
integrate records the pair of rooms, C6 gives their shared wall Construction:AirBoundary (both sides)."""

import json

import pytest
from fixtures.synthetic_ifc import run_to_rooms


def test_air_wall_cut_reaches_the_integrated_project(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session, integrate
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    s = Session(Project.load(synthetic_ifc_project), reset=True)
    office = max((z for z in s.rooms["N00"] if not z["fixed"]), key=lambda z: z["area"])
    xs = [p[0] for p in office["polygon"]]
    ys = [p[1] for p in office["polygon"]]
    x = round((min(xs) + max(xs)) / 2, 2)
    s.step("N00", [{"op": "split_path", "line": [[x, min(ys)], [x, max(ys)]], "air_wall": True}], "kitchen | living")
    s.step("N01", [{"op": "split_path", "line": [[x, min(ys)], [x, max(ys)]]}], "a real wall")  # not an air wall
    assert s.air_walls("N00") == [[[x, min(ys)], [x, max(ys)]]] and s.air_walls("N01") == []
    assert s.state()["levels"][0]["air_walls"] or s.state()["levels"][1]["air_walls"]
    for lv in s.levels:
        s.approve(lv, True)
    integrate(s, tmp_path / "copy")
    cfg = json.loads((tmp_path / "copy" / "project.json").read_text())
    pairs = cfg["air_boundaries"]["walls_between"]
    assert len(pairs) == 1 and all(n.startswith("N00_") for n in pairs[0])


def test_air_walls_set_both_sides_of_the_shared_wall():
    openstudio = pytest.importorskip("openstudio")
    from bim2osm.schema import air_walls

    m = openstudio.model.Model()
    sp = []
    for i, x0 in enumerate((0.0, 4.0)):
        pts = openstudio.Point3dVector([openstudio.Point3d(x0, 0, 0), openstudio.Point3d(x0, 4, 0),
                                        openstudio.Point3d(x0 + 4, 4, 0), openstudio.Point3d(x0 + 4, 0, 0)])
        s = openstudio.model.Space.fromFloorPrint(pts, 3.0, m).get()
        s.setName(f"N00_R0{i + 1}_Space")
        sp.append(s)
    openstudio.model.intersectSurfaces(openstudio.model.SpaceVector(sp))
    openstudio.model.matchSurfaces(openstudio.model.SpaceVector(sp))
    assert air_walls(m, [["N00_R01", "N00_R02"]]) == 2
    air = [f for s in sp for f in s.surfaces() if f.construction().is_initialized()
           and f.construction().get().iddObjectType() == openstudio.IddObjectType("OS:Construction:AirBoundary")]
    assert len(air) == 2 and {f.surfaceType() for f in air} == {"Wall"}
    with pytest.raises(ValueError, match="share no wall"):
        m2 = openstudio.model.Model()
        a = openstudio.model.Space.fromFloorPrint(openstudio.Point3dVector([openstudio.Point3d(0, 0, 0), openstudio.Point3d(0, 1, 0),
                                                  openstudio.Point3d(1, 1, 0), openstudio.Point3d(1, 0, 0)]), 3.0, m2).get()
        a.setName("A_Space")
        b = openstudio.model.Space.fromFloorPrint(openstudio.Point3dVector([openstudio.Point3d(5, 0, 0), openstudio.Point3d(5, 1, 0),
                                                  openstudio.Point3d(6, 1, 0), openstudio.Point3d(6, 0, 0)]), 3.0, m2).get()
        b.setName("B_Space")
        air_walls(m2, [["A", "B"]])
