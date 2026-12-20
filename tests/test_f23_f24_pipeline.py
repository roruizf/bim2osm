"""F2.3/F2.4/F3 helpers promoted from a project run: types and names from the programme, neighbour reach from
the latitude, the one-go pipeline command."""

import csv
import json
import math

from shapely.geometry import box

from bim2osm.cli import build_parser
from bim2osm.extract import Project
from bim2osm.naming import programme_types


def test_programme_types_take_the_ifc_space_the_room_covers_most(tmp_path):
    (tmp_path / "work/A/ifcplan").mkdir(parents=True)
    spaces = [
        {"level": "L1", "name": "10", "long_name": "OPEN OFFICE", "kind": "room", "polygon": [[0, 0], [20, 0], [20, 10], [0, 10]]},
        {"level": "L1", "name": "11", "long_name": "WC / ACCESSIBLE", "kind": "room", "polygon": [[2, 2], [4, 2], [4, 4], [2, 4]]},
        {"level": "L1", "name": "12", "long_name": "SHAFT", "kind": "room", "polygon": [[8, 2], [9, 2], [9, 4], [8, 4]]},
    ]
    (tmp_path / "work/A/ifcplan/spaces.json").write_text(json.dumps(spaces))
    with open(tmp_path / "programme.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["id", "name", "display_name", "candidate_type"])
        w.writeheader()
        w.writerow({"id": "R-1", "name": "10 OPEN OFFICE", "display_name": "Open office 10", "candidate_type": "Open office"})
        w.writerow({"id": "R-2", "name": "11 WC / ACCESSIBLE", "display_name": "WC / accessible 11", "candidate_type": "Toilet"})
    project = Project(root=tmp_path, cfg={"space_types": {"from_programme": {"programme": "programme.csv"}}})
    out = programme_types(project, {"L1_R01": ("L1", box(1.9, 1.9, 4.1, 4.1), False),   # a bit larger than the WC
                                    "L1_R02": ("L1", box(0, 5, 20, 10), False),
                                    "L1_R03": ("L1", box(8, 2, 9, 4), False),
                                    "L1_V1": ("L1", box(15, 2, 17, 4), True)})
    assert out["L1_R01"][:2] == ("Toilet", "WC accessible 11")  # the small space wins on share; no slash in names
    assert out["L1_R02"][0] == "Open office"
    assert out["L1_R03"] == ("Technical", "Shaft 12", "IFC 12 SHAFT")
    assert out["L1_V1"][0] == "Lift"


def test_neighbour_reach_follows_the_latitude(tmp_path):
    from bim2osm import context

    (tmp_path / "ctx.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"height": 10.0}, "geometry": {"type": "Polygon", "coordinates": [[
            [4.0, 50.0], [4.0001, 50.0], [4.0001, 50.0001], [4.0, 50.0001], [4.0, 50.0]]]}}]}))
    project = Project(root=tmp_path, cfg={"site": {"lat": 50.8, "lon": 4.33},
                                                  "context": {"buildings": "ctx.geojson", "analysis_polygon": [[0, 0], [10, 0], [10, 10], [0, 10]],
                                                              "reach": "auto", "heights": [[None, 7.0]]}})
    ctx = context.neighbours(project, 0.0)
    assert abs(ctx["reach"] - 1 / math.tan(math.radians(90 - 50.8 - 23.44))) < 0.01  # ~3.55 in Brussels


def test_run_command_chains_f3():
    a = build_parser().parse_args(["run", "data/x", "--integrate", "data/x-editor", "--to", "F3.2"])
    assert a.command == "run" and a.to == "F3.2" and str(a.integrate) == "data/x-editor"


def test_screen_bands_and_one_face_per_shade():
    import openstudio
    from shapely.geometry import box as b
    from shapely.ops import unary_union

    from bim2osm.ifc_openings import add_building_shading, screen_bands

    posts = [b(x, 0, x + 0.05, 5.8) for x in [i * 0.75 for i in range(25)]]
    slats = [b(x, 4.5, x + 0.05, 5.8) for x in [i * 0.1 for i in range(180)]]
    bands = screen_bands(unary_union(posts + slats), 0, 18, 0, 5.8)
    assert len(bands) == 2 and bands[0][2] > 0.9 and abs(bands[1][2] - 0.5) < 0.06  # open below, slat band on top
    m = openstudio.model.Model()
    rec = {"name": "screen", "ifc_id": 1, "kind": "screen", "transmittance": 0.5,
           "polygons": [[(0, 0, 1), (0, 0, 0), (1, 0, 0), (1, 0, 1)]]}
    r = add_building_shading(m, [rec])
    assert r["surfaces"] == 1  # one face: EnergyPlus mirrors it, a back face would let 0.5 x 0.5 through
    assert all(s.transmittanceSchedule().is_initialized() for s in m.getShadingSurfaces())


def test_screen_bars_merge_rail_pieces_and_drop_end_on_members():
    import numpy as np

    from bim2osm.ifc_openings import screen_bars

    def member(u0, u1, z0, z1):  # a box: its 8 corners in (u, normal, z)
        return np.array([[u, n, z] for u in (u0, u1) for n in (0.0, 0.05) for z in (z0, z1)]), None

    meshes = [member(0.0, 0.5, 2.0, 2.05), member(0.5, 1.0, 2.0, 2.05),   # one rail cut in two pieces
              member(0.2, 0.25, 0.0, 2.0),                                  # a vertical slat
              member(0.6, 0.61, 1.0, 1.01)]                                 # end-on, 1 cm square: dropped
    bars = sorted(screen_bars(meshes, 0))
    assert bars == [(0.0, 1.0, 2.0, 2.05), (0.2, 0.25, 0.0, 2.0)]


def test_shades_are_turned_to_face_out():
    from shapely.geometry import box as b

    from bim2osm.ifc_openings import orient_shades

    house = b(0, 0, 10, 10)
    screen_in = {"kind": "screen", "polygons": [[(0, 11, 3), (0, 11, 0), (10, 11, 0), (10, 11, 3)]]}  # faces -y (house)
    screen_out = {"kind": "screen", "polygons": [[(10, 11, 3), (10, 11, 0), (0, 11, 0), (0, 11, 3)]]}  # faces +y
    canopy_down = {"kind": "horizontal", "polygons": [[(0, 0, 9), (0, 5, 9), (5, 5, 9), (5, 0, 9)]]}  # clockwise from above
    assert orient_shades([screen_in, screen_out, canopy_down], house) == 2
    assert screen_in["polygons"][0][0] == (10, 11, 3)  # reversed: now looks away from the house
    assert screen_out["polygons"][0][0] == (10, 11, 3)  # already right: untouched
    assert canopy_down["polygons"][0][1] == (5, 5, 9)  # reversed: now faces up


def test_shadow_overflow_between_two_shades_is_declared_not_failed():
    from bim2osm.audit import shade_on_shade

    head = "   ** Warning ** Too many figures [>=1000000] in a shadow overlap\n   **   ~~~   ** Overlapping figure=IFC-1-SCREEN-1A, Surface Class=[Detached Shading:Building]\n"
    assert shade_on_shade(head + "   **   ~~~   ** Figure being Overlapped=IFC-2-SCREEN-1A, Surface Class=[Detached Shading:Building]")
    assert not shade_on_shade(head + "   **   ~~~   ** Figure being Overlapped=N01_R03-WALL-2, Surface Class=[Wall]")
