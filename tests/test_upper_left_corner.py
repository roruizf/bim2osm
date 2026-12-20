"""Subsurfaces start at their upper-left corner seen from outside (EnergyPlus GlobalGeometryRules UpperLeftCorner):
given another first vertex, EnergyPlus computes the shading of the window wrong without a warning. Audit G8 fails such a
wall opening."""

import json
from pathlib import Path

import pytest

openstudio = pytest.importorskip("openstudio")

from bim2osm import audit
from bim2osm import envelope_check as ec
from bim2osm.ifc_openings import upper_left_first


def _starts_upper_left(sub) -> bool:
    """The first vertex is the highest and, among the highest, the leftmost seen from outside."""
    v = [(p.x(), p.y(), p.z()) for p in sub.vertices()]
    n = sub.outwardNormal()
    if abs(n.z()) > 0.9:
        return True
    top = max(p[2] for p in v)
    left = lambda p: p[0] * -n.y() + p[1] * n.x()  # coordinate to the right seen from outside
    return v[0][2] > top - 1e-6 and left(v[0]) <= min(left(p) for p in v if p[2] > top - 1e-6) + 1e-6


def test_the_ring_turns_to_its_upper_left_corner():
    south = [(3, 0, 0.9), (5, 0, 0.9), (5, 0, 2.1), (3, 0, 2.1)]  # counterclockwise seen from the south, lower first
    assert upper_left_first(south, (0, -1, 0)) == [(3, 0, 2.1), (3, 0, 0.9), (5, 0, 0.9), (5, 0, 2.1)]  # west is left
    east = [(10, 2, 0.9), (10, 4, 0.9), (10, 4, 2.1), (10, 2, 2.1)]
    assert upper_left_first(east, (1, 0, 0))[0] == (10, 2, 2.1)  # seen from the east, south (small y) is left
    roof = [(0, 0, 3), (1, 0, 3), (1, 1, 3), (0, 1, 3)]
    assert upper_left_first(roof, (0, 0, 1)) == [tuple(map(float, p)) for p in roof]  # no up: as it is


def _box(m, z=0.0, height=3.0):
    pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, z), openstudio.Point3d(0, 6, z),
                                    openstudio.Point3d(8, 6, z), openstudio.Point3d(8, 0, z)])
    return openstudio.model.Space.fromFloorPrint(pts, height, m).get()


def _el(cls, x0, z0, x1, z1, eid, y=-0.05, glass=True):
    import numpy as np

    pts = np.array([[x0, y, z0], [x1, y, z0], [x1, y, z1], [x0, y, z1]], np.float32)
    return {"id": eid, "guid": f"g{eid}", "cls": cls, "name": f"{cls}:{eid}", "type": "", "parent": "", "parent_id": None,
            "parent_guid": "", "storey": "L1", "external": True, "materials": ["Glass"] if glass else ["Oak"],
            "glass": glass, "source": "a.ifc", "pts": pts, "faces": np.array([[0, 1, 2], [0, 2, 3]], np.int32)}


def test_place_lays_every_opening_from_its_upper_left_corner(monkeypatch, tmp_path):
    m = openstudio.model.Model()
    _box(m)
    els = [_el("IfcWindow", 1.0, 0.9, 3.0, 2.1, 1), _el("IfcDoor", 5.0, 0.0, 6.0, 2.1, 2, glass=False)]
    monkeypatch.setattr(ec, "inventory", lambda project, refresh=False: els)
    project = type("P", (), {"cfg": {"north_axis": 0.0, "ifc_openings": {}}})()
    assert ec.place(project, m, tmp_path)["compiled_subsurfaces"] == 2
    assert all(_starts_upper_left(s) for s in m.getSubSurfaces())


def test_g8_fails_a_wall_opening_that_starts_at_a_lower_corner():
    m = openstudio.model.Model()
    space = _box(m)
    south = next(s for s in space.surfaces() if s.surfaceType() == "Wall" and abs(s.outwardNormal().y() + 1) < 1e-6)
    for name, ring in (("ok", ((1, 2.1), (1, 0.9), (3, 0.9), (3, 2.1))), ("low", ((5, 0.9), (7, 0.9), (7, 2.1), (5, 2.1)))):
        sub = openstudio.model.SubSurface(openstudio.Point3dVector([openstudio.Point3d(x, 0, z) for x, z in ring]), m)
        if sub.outwardNormal().y() > 0:
            sub.setVertices(openstudio.Point3dVector([openstudio.Point3d(x, 0, z) for x, z in reversed(ring)]))
        sub.setName(name)
        sub.setSurface(south)
    g8 = audit.check_openings(m)
    assert g8["verdict"] == "FAIL" and [i["opening"] for i in g8["items"]] == ["low"]
    assert g8["items"][0]["why"].startswith("vertex order: EnergyPlus reads UpperLeftCorner")


def test_the_synthetic_ifc_compiles_its_openings_from_the_upper_left_corner(synthetic_ifc_project, monkeypatch, tmp_path):
    from fixtures.synthetic_ifc import run_to_rooms

    from bim2osm.extract import Project
    from bim2osm.schema import build

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    root = synthetic_ifc_project
    run_to_rooms(root)
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(compile_step="C5")
    (root / "project.json").write_text(json.dumps(cfg))
    build(Project.load(root))
    osm = openstudio.model.Model.load(openstudio.path(str(root / "work" / "B" / "building.osm"))).get()
    subs = [s for s in osm.getSubSurfaces() if s.surface().get().surfaceType() == "Wall"]
    assert subs and all(_starts_upper_left(s) for s in subs)
    assert audit.check_openings(osm)["verdict"] == "PASS"


def test_a_trapezoid_starts_at_the_vertex_nearest_the_upper_left_of_its_box():
    """A window with a rising top edge (seen from the south: 2 m high on the left, 3 m on the right): the vertex nearest
    the upper-left corner of its bounding box, then counterclockwise (down)."""
    ring = [(4, 0, 3), (0, 0, 2), (0, 0, 1), (4, 0, 1)]
    assert upper_left_first(ring, (0, -1, 0)) == [(0, 0, 2), (0, 0, 1), (4, 0, 1), (4, 0, 3)]
    clockwise = [(0, 0, 2), (4, 0, 3), (4, 0, 1), (0, 0, 1)]
    assert upper_left_first(clockwise, (0, -1, 0)) == [(0, 0, 2), (0, 0, 1), (4, 0, 1), (4, 0, 3)]


def _wn(s):
    """Outward normal of a surface in the building frame."""
    t = s.space().get().transformation()
    v = [t * p for p in s.vertices()]
    n = openstudio.getOutwardNormal(openstudio.Point3dVector(v)).get()
    return (n.x(), n.y(), n.z())


def _world_first_is_upper_left(sub):
    t = sub.surface().get().space().get().transformation()
    v = [(p.x(), p.y(), p.z()) for p in (t * sub.vertices())]
    n = openstudio.getOutwardNormal(openstudio.Point3dVector([openstudio.Point3d(*p) for p in v])).get()
    return v == upper_left_first(v, (n.x(), n.y(), n.z()))


@pytest.mark.parametrize("way", ["rules", "plan-ring", "handedits"])
def test_a_rotated_space_gets_the_same_corner(way):
    """A space turned 90 deg: the ring is turned in the frame of its host, so the corner is the upper-left one in the
    building frame too, whoever creates the subsurface; a clockwise ring comes out counterclockwise."""
    from bim2osm import handedits
    from bim2osm.ifc_openings import _set_parent_vertices, subsurface_ring

    m = openstudio.model.Model()
    space = _box(m)
    space.setDirectionofRelativeNorth(90.0)  # the space's frame turned: its local normals are not the building's
    wall = next(s for s in space.surfaces() if s.surfaceType() == "Wall" and abs(_wn(s)[0] - 1) < 1e-6)  # faces +x now
    t = space.transformation()
    pts = [(p.x(), p.y(), p.z()) for p in (t * wall.vertices())]
    x = pts[0][0]
    ys = sorted({round(p[1], 6) for p in pts})
    ring = [(x, ys[0] + 1, 0.9), (x, ys[0] + 3, 0.9), (x, ys[0] + 3, 2.1), (x, ys[0] + 1, 2.1)]  # lower first
    ring = ring[::-1]  # and clockwise seen from outside
    if way == "rules":
        sub = _set_parent_vertices(m, wall, ring, "FixedWindow", "w")
    elif way == "plan-ring":
        sub = openstudio.model.SubSurface(subsurface_ring(wall, ring), m)
        sub.setSurface(wall)
    else:
        handedits.replay(m, {"subsurfaces_add": [{"parent": wall.nameString(), "type": "FixedWindow", "vertices": ring}]})
        sub = wall.subSurfaces()[0]
    assert _world_first_is_upper_left(sub)
    q = openstudio.getOutwardNormal(t * sub.vertices()).get()
    assert sum(a * b for a, b in zip(_wn(wall), (q.x(), q.y(), q.z()), strict=True)) > 0.999  # counterclockwise, outside
    assert audit.check_openings(m)["verdict"] == "PASS"


def test_g8_fails_upper_right_first_and_clockwise():
    m = openstudio.model.Model()
    space = _box(m)
    south = next(s for s in space.surfaces() if s.surfaceType() == "Wall" and abs(s.outwardNormal().y() + 1) < 1e-6)
    rings = {"upper-right": ((3, 2.1), (1, 2.1), (1, 0.9), (3, 0.9)),   # counterclockwise from outside, wrong start
             "clockwise": ((5, 2.1), (7, 2.1), (7, 0.9), (5, 0.9))}     # upper-left first but the other way round
    for name, ring in rings.items():
        sub = openstudio.model.SubSurface(openstudio.Point3dVector([openstudio.Point3d(x, 0, z) for x, z in ring]), m)
        sub.setName(name)
        sub.setSurface(south)
    g8 = audit.check_openings(m)
    why = {i["opening"]: i["why"] for i in g8["items"]}
    assert g8["verdict"] == "FAIL" and why["upper-right"].startswith("vertex order")
    assert why["clockwise"] == "faces the other way than its wall"


def test_openings_from_the_plan_start_at_the_upper_left_corner(tmp_path):
    """schema.add_openings (openings from the plan symbols) lays its rings through the same rule."""
    from bim2osm.ifc_openings import subsurface_ring

    m = openstudio.model.Model()
    space = _box(m)
    south = next(s for s in space.surfaces() if s.surfaceType() == "Wall" and abs(s.outwardNormal().y() + 1) < 1e-6)
    quad = [(1, 0, 2.1), (1, 0, 0.9), (3, 0, 0.9), (3, 0, 2.1)]  # as add_openings builds it, from the first point
    sub = openstudio.model.SubSurface(subsurface_ring(south, quad[::-1]), m)
    sub.setSurface(south)
    assert _world_first_is_upper_left(sub)
