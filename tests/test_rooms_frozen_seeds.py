"""F2.2 proposal inputs: frozen F2.1 verticals as fixed rooms, IFC spaces as seeds (shafts excluded),
leftover pieces given back to the space they come from."""

import json

from shapely.geometry import Polygon, box

from bim2osm.extract import Project
from bim2osm.rooms import _give_back, frozen_verticals, ifc_seeds

ENV = box(0, 0, 20, 10)


def test_frozen_verticals_cut_the_lift_out_of_its_stair(tmp_path):
    (tmp_path / "L1-verticals.json").write_text(json.dumps({"verticals": [
        {"name": "L1_V3", "polygon": [[0, 0], [6, 0], [6, 6], [0, 6]], "area": 29.0},   # stair, outer ring only
        {"name": "L1_V2", "polygon": [[2, 2], [4, 2], [4, 4], [2, 4]], "area": 4.0}]}))  # lift inside it
    v = frozen_verticals(tmp_path, "L1", ENV)
    assert sorted(round(p.area, 2) for p in v) == [4.0, 32.0]
    assert sum(a.intersection(b).area for i, a in enumerate(v) for b in v[i + 1:]) < 1e-9
    assert frozen_verticals(tmp_path, "L2", ENV) is None  # nothing frozen: caller falls back to plan A


def test_ifc_seeds_skip_shafts_and_frozen_verticals_and_cut_nested_rooms(tmp_path):
    (tmp_path / "work" / "A" / "ifcplan").mkdir(parents=True)
    sp = [
        {"level": "L1", "name": "10", "long_name": "OPEN OFFICE", "kind": "room", "polygon": [[7, 0], [20, 0], [20, 10], [7, 10]]},
        {"level": "L1", "name": "11", "long_name": "TOILET", "kind": "room", "polygon": [[10, 4], [12, 4], [12, 6], [10, 6]]},
        {"level": "L1", "name": "12", "long_name": "SHAFT", "kind": "room", "polygon": [[15, 4], [16, 4], [16, 6], [15, 6]]},
        {"level": "L1", "name": "13", "long_name": "STAIRCASE", "kind": "vertical", "polygon": [[0, 0], [6, 0], [6, 6], [0, 6]]},
        {"level": "L1", "name": "14", "long_name": "STAIRCASE", "kind": "vertical", "polygon": [[0, 7], [3, 7], [3, 10], [0, 10]]},
        {"level": "L2", "name": "20", "long_name": "OFFICE", "kind": "room", "polygon": [[0, 0], [5, 0], [5, 5], [0, 5]]},
    ]
    (tmp_path / "work" / "A" / "ifcplan" / "spaces.json").write_text(json.dumps(sp))
    seeds, labels, whole = ifc_seeds(Project(root=tmp_path, cfg={}), "L1", ENV, box(0, 0, 6, 6), ["SHAFT"])
    assert set(labels) == {"10 OPEN OFFICE", "11 TOILET", "14 STAIRCASE"}  # shaft and frozen stair give no seed
    office = seeds[labels.index("10 OPEN OFFICE")]
    toilet = seeds[labels.index("11 TOILET")]
    assert office.intersection(toilet).area < 1e-9  # the toilet drawn inside the office is cut out of it
    assert round(whole[labels.index("10 OPEN OFFICE")].area, 2) == 130.0


def test_leftover_goes_back_to_the_room_of_its_ifc_space():
    office, meeting, strip = box(5, 0, 20, 10), box(0, 5, 5, 10), box(0, 0, 5, 5)
    rooms, srcs = _give_back([office, meeting, strip], ["10 OPEN OFFICE", "11 MEETING", None], 0,
                             [box(6, 1, 19, 9), box(1, 6, 4, 9)], ["10 OPEN OFFICE", "11 MEETING"],
                             [Polygon([(0, 0), (20, 0), (20, 10), (5, 10), (5, 5), (0, 5)]), box(0, 5, 5, 10)])
    assert len(rooms) == 2 and None not in srcs
    assert round(rooms[srcs.index("10 OPEN OFFICE")].area, 2) == 175.0  # the strip joined the office it belongs to


def test_fix_strips_moves_the_upper_line_onto_the_lower_one():
    from bim2osm.rooms import fix_strips

    env = box(0, 0, 10, 5)
    rooms = {"L0": {"L0_R01": box(0, 0, 5, 5), "L0_R02": box(5, 0, 10, 5)},
             "L1": {"L1_R01": box(0, 0, 5.12, 5), "L1_R02": box(5.12, 0, 10, 5)}}  # 12 cm strip
    log = fix_strips(["L0", "L1"], rooms, {"L0": set(), "L1": set()}, {"L0": env, "L1": env}, 0.20, 0.10)
    assert log and log[0]["fixed"] and log[0]["move"]["to"] == 5.0
    assert abs(rooms["L1"]["L1_R01"].area - 25.0) < 1e-6 and abs(rooms["L1"]["L1_R02"].area - 25.0) < 1e-6


def test_exposed_roof_with_a_hole_keeps_the_hole_when_split_convex():
    import openstudio

    from bim2osm.schema import convex_exposed_floors

    m = openstudio.model.Model()
    sp = openstudio.model.Space(m)
    ring = [(0, 7), (0, 0), (5, 0), (5, 7), (4, 5), (4, 2), (1, 2), (1, 5), (4, 5), (5, 7)]  # stair around a lift (keyhole)
    s = openstudio.model.Surface(openstudio.Point3dVector([openstudio.Point3d(x, y, 3.0) for x, y in ring]), m)
    s.setSpace(sp)
    s.setSurfaceType("RoofCeiling")
    s.setOutsideBoundaryCondition("Outdoors")
    assert convex_exposed_floors(m) == 1
    roofs = [q for q in m.getSurfaces() if q.surfaceType() == "RoofCeiling"]
    assert abs(sum(q.grossArea() for q in roofs) - (35 - 9)) < 1e-3  # the 3 x 3 hole stays open
