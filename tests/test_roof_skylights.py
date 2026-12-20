"""Sloped glazing just above a flat roof becomes a Skylight on it: a skylight of
curtain-wall panels on a curb stands 0.2-0.65 m above its roof, outside the plane tolerance of the inventory method.
Upright glazing above a roof (a lantern's sides) and sloped glazing far above it stay out; a skylight across two
coplanar roof surfaces keeps its narrow piece on the neighbour."""

import math

import numpy as np
import pytest
from shapely.geometry import box

openstudio = pytest.importorskip("openstudio")

from bim2osm import envelope_check as ec
from bim2osm import prepare


def _pane(pts, eid=1, cls="IfcPlate", assembly="IfcRoof", faces=((0, 1, 2), (0, 2, 3))):
    """A glazed panel; by default one of a roof's sloped glazing (an IfcRoof aggregates it, as Revit exports it)."""
    return {"id": eid, "guid": f"g{eid}", "cls": cls, "name": f"System Panel:Glazed:{eid}", "type": "Glazed",
            "parent": "", "parent_id": None, "parent_guid": "", "assembly": assembly, "storey": "Roof",
            "external": True, "materials": ["Glass"], "glass": True, "source": "a.ifc",
            "pts": np.array(pts, np.float32), "faces": np.array(faces, np.int32)}


def _tilted(x0, x1, y0, y1, z_low, slope_deg=14.0, eid=1, **kw):
    """A pane sloped along y, its low edge at `z_low` (a skylight panel on a curb)."""
    z_high = z_low + (y1 - y0) * math.tan(math.radians(slope_deg))
    return _pane([[x0, y0, z_low], [x1, y0, z_low], [x1, y1, z_high], [x0, y1, z_high]], eid, **kw)


def _upright(x0, x1, y, z0, z1, eid=2):
    return _pane([[x0, y, z0], [x1, y, z0], [x1, y, z1], [x0, y, z1]], eid)


def _space(m, x0, x1, height=3.0):
    pts = openstudio.Point3dVector([openstudio.Point3d(x0, 0, 0), openstudio.Point3d(x0, 6, 0),
                                    openstudio.Point3d(x1, 6, 0), openstudio.Point3d(x1, 0, 0)])
    return openstudio.model.Space.fromFloorPrint(pts, height, m).get()


def _roof(space):
    return next(f for f in space.surfaces() if f.surfaceType() == "RoofCeiling")


def _place(monkeypatch, tmp_path, m, els):
    monkeypatch.setattr(ec, "inventory", lambda project, refresh=False: els)
    project = type("P", (), {"cfg": {"north_axis": 0.0, "ifc_openings": {}}})()
    return ec.place(project, m, tmp_path)


def test_a_tilted_pane_half_a_metre_above_the_roof_is_a_skylight_on_it(monkeypatch, tmp_path):
    m = openstudio.model.Model()
    sp = _space(m, 0.0, 8.0)
    pane = _tilted(2.0, 4.0, 2.0, 3.5, 3.5)
    per, unplaced = ec.assign([pane], ec.envelope(m, 0.0))
    assert not unplaced and len(per) == 1
    (_, items), = per.items()
    assert items[0][1].area == pytest.approx(2.0 * 1.5, abs=1e-3)  # its plan silhouette
    rep = _place(monkeypatch, tmp_path, m, [pane])
    subs = list(_roof(sp).subSurfaces())
    assert [s.subSurfaceType() for s in subs] == ["Skylight"] and rep["unresolved_source_objects"] == 0
    assert subs[0].grossArea() == pytest.approx(3.0, abs=1e-3)


def test_an_upright_pane_above_the_roof_is_not_a_skylight():
    """A lantern's side: vertical glazing 0.5 m above the roof is not roof glazing."""
    m = openstudio.model.Model()
    _space(m, 0.0, 8.0)
    per, unplaced = ec.assign([_upright(2.0, 4.0, 3.0, 3.5, 4.5)], ec.envelope(m, 0.0))
    assert not per and [e["id"] for e in unplaced] == [2]


def test_a_tilted_pane_far_above_the_roof_is_not_a_skylight():
    m = openstudio.model.Model()
    _space(m, 0.0, 8.0)
    per, unplaced = ec.assign([_tilted(2.0, 4.0, 2.0, 3.5, 4.5)], ec.envelope(m, 0.0))
    assert not per and [e["id"] for e in unplaced] == [1]


def test_a_steep_pane_above_the_roof_is_not_a_skylight():
    """Sloped 70 deg from the horizontal: vertical fenestration (a skylight slopes under 60 deg)."""
    m = openstudio.model.Model()
    _space(m, 0.0, 8.0)
    per, _ = ec.assign([_tilted(2.0, 4.0, 2.0, 2.5, 3.3, slope_deg=70.0)], ec.envelope(m, 0.0))
    assert not per


def test_a_skylight_across_two_coplanar_roofs_keeps_its_narrow_piece(monkeypatch, tmp_path):
    """Two roofs side by side at one height: a skylight with 0.26 m over the first one gets a piece there, although
    the edge margin leaves 0.24 m of it (the piece was measured before the margin, as ``assign`` measures it)."""
    m = openstudio.model.Model()
    a, b = _space(m, 0.0, 4.0), _space(m, 4.0, 8.0)
    pane = _tilted(3.74, 5.5, 2.0, 3.27, 3.21)
    rep = _place(monkeypatch, tmp_path, m, [pane])
    on_a, on_b = list(_roof(a).subSurfaces()), list(_roof(b).subSurfaces())
    assert len(on_a) == 1 and len(on_b) == 1 and rep["unresolved_source_objects"] == 0
    width = max(p.x() for p in on_a[0].vertices()) - min(p.x() for p in on_a[0].vertices())
    assert width == pytest.approx(0.24, abs=1e-3)


def test_the_f23_proposal_does_not_ask_about_a_skylight_above_a_roof():
    """prepare.unused: sloped glazing just above a storey's top is held (a skylight); upright glazing above it and a
    pane far above it are still asked about."""
    prisms = [(box(0, 0, 8, 6), 0.0, 3.0)]
    assert prepare.over_roof(_tilted(2.0, 4.0, 2.0, 3.5, 3.5), prisms)
    assert not prepare.over_roof(_upright(2.0, 4.0, 3.0, 3.5, 4.5), prisms)
    assert not prepare.over_roof(_tilted(2.0, 4.0, 2.0, 3.5, 4.5), prisms)
    assert not prepare.over_roof(_tilted(2.0, 4.0, 2.0, 3.5, 1.5), prisms)  # inside the storey
    left = prepare.unused({}, [_tilted(2.0, 4.0, 2.0, 3.5, 3.5, eid=1), _upright(2.0, 4.0, 3.0, 3.5, 4.5, eid=2)], prisms)
    assert [r["guid"] for r in left] == ["g2"]


def test_a_tilted_window_above_the_roof_is_a_skylight():
    m = openstudio.model.Model()
    _space(m, 0.0, 8.0)
    per, unplaced = ec.assign([_tilted(2.0, 4.0, 2.0, 3.5, 3.4, cls="IfcWindow", assembly="")], ec.envelope(m, 0.0))
    assert not unplaced and len(per) == 1


def test_a_loose_glass_plate_above_the_roof_is_not_a_skylight():
    """No evidence of fenestration: a glass plate no curtain wall or roof aggregates (a low canopy, a glass floor)
    0.65 m above the roof is left as before (unplaced, and the F2.3 proposal asks about it; within the 0.6 m plane
    tolerance the plane test still takes it, as before); another class is never roof glazing."""
    m = openstudio.model.Model()
    _space(m, 0.0, 8.0)
    loose = _tilted(2.0, 4.0, 2.0, 3.5, 3.65, assembly="")  # out of the 0.6 m plane tolerance
    per, unplaced = ec.assign([loose], ec.envelope(m, 0.0))
    assert not per and [e["id"] for e in unplaced] == [1]
    assert not ec.roof_glazing({**_tilted(2.0, 4.0, 2.0, 3.5, 3.3), "cls": "IfcRailing"}, 3.0)
    prisms = [(box(0, 0, 8, 6), 0.0, 3.0)]
    assert not prepare.over_roof(loose, prisms)
    assert [r["guid"] for r in prepare.unused({}, [loose], prisms)] == ["g1"]


def test_a_bent_panel_is_not_roof_glazing():
    """Two halves of equal area, sloped 14 deg and 74 deg: not planar, not a skylight."""
    t1, t2 = math.tan(math.radians(14.0)), math.tan(math.radians(74.0))
    z1 = 3.3 + 1.0 * t1
    pts = [[2, 2, 3.3], [4, 2, 3.3], [4, 3, z1], [2, 3, z1],  # 2 x 1 m in plan at 14 deg
           [4, 3 + 0.287, z1 + 0.287 * t2], [2, 3 + 0.287, z1 + 0.287 * t2]]  # about the same area at 74 deg
    bent = _pane(pts, faces=((0, 1, 2), (0, 2, 3), (3, 2, 4), (3, 4, 5)))
    assert ec._normal(bent) is None and not ec.roof_glazing(bent, 3.0)


def test_roof_glazing_goes_to_the_closest_roof_below():
    """Roofs at 3.0 m and 3.4 m side by side; a skylight 0.2 m above the higher one, mostly over the lower one in plan:
    it goes on the higher roof (the closest below), never on a wall."""
    m = openstudio.model.Model()
    _low, high = _space(m, 0.0, 4.0, 3.0), _space(m, 4.0, 8.0, 3.4)
    per, unplaced = ec.assign([_tilted(2.5, 4.6, 2.0, 3.5, 3.6)], ec.envelope(m, 0.0))
    env = ec.envelope(m, 0.0)
    assert not unplaced and [env[k]["name"] for k in per] == [_roof(high).nameString()]


def test_a_skylight_on_the_boundary_of_two_roofs_is_placed_and_not_asked():
    """Centred exactly on the edge between two roofs: ``assign`` places it, and the F2.3 proposal does not ask."""
    m = openstudio.model.Model()
    _space(m, 0.0, 4.0), _space(m, 4.0, 8.0)
    pane = _tilted(3.0, 5.0, 2.0, 3.5, 3.4)
    per, unplaced = ec.assign([pane], ec.envelope(m, 0.0))
    assert not unplaced and len(per) == 2
    prisms = [(box(0, 0, 4, 6), 0.0, 3.0), (box(4, 0, 8, 6), 0.0, 3.0)]
    assert prepare.over_roof(pane, prisms) and prepare.unused({}, [pane], prisms) == []


def test_a_sloped_panel_crossing_the_roof_is_not_roof_glazing():
    """Its lowest point under the roof (a sloped facade panel through the roof plane): not on the roof."""
    assert not ec.roof_glazing(_tilted(2.0, 4.0, 2.0, 5.0, 2.6, slope_deg=18.0), 3.0)
    assert ec.roof_glazing(_tilted(2.0, 4.0, 2.0, 3.5, 3.0), 3.0)  # resting on the roof plane


def test_the_roof_elevation_is_its_own_height_far_from_the_origin():
    """A nearly flat roof (5 mm over its length) 1 km from the origin: its height, not the plane at x = y = 0."""
    n = np.array([-0.0005, 0.0, 1.0])
    n = n / np.linalg.norm(n)
    s = {"kind": "RoofCeiling", "n": n, "d": float(n @ np.array([1000.0, 0.0, 3.0])), "z0": 3.0, "z1": 3.005}
    assert ec._flat_roof(s) == pytest.approx(3.0025, abs=1e-6)
