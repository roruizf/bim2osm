"""Exposed horizontal surfaces: a figure-eight is split into
its parts; an exposed floor exactly on an exposed ceiling of another space is paired (audit G4)."""

import openstudio
import pytest

from bim2osm.schema import pair_coincident_exposed, split_self_touching


def _space(model, x0, y0, x1, y1, z):
    floor = openstudio.Point3dVector([openstudio.Point3d(x0, y0, z), openstudio.Point3d(x0, y1, z),
                                      openstudio.Point3d(x1, y1, z), openstudio.Point3d(x1, y0, z)])
    return openstudio.model.Space.fromFloorPrint(floor, 3.0, model).get()


def _of(space, kind):
    return [s for s in space.surfaces() if s.surfaceType() == kind]


def test_exposed_floor_on_exposed_ceiling_is_paired():
    model = openstudio.model.Model()
    low, high = _space(model, 0, 0, 5, 4, 0.0), _space(model, 0, 0, 5, 4, 3.0)
    for s in model.getSurfaces():
        s.setOutsideBoundaryCondition("Outdoors")
    other = _space(model, 10, 0, 15, 4, 3.0)  # same height, elsewhere: not paired
    for s in other.surfaces():
        s.setOutsideBoundaryCondition("Outdoors")
    assert pair_coincident_exposed(model) == 1
    floor, ceiling = _of(high, "Floor")[0], _of(low, "RoofCeiling")[0]
    assert floor.adjacentSurface().get().handle() == ceiling.handle()
    assert floor.outsideBoundaryCondition() == ceiling.outsideBoundaryCondition() == "Surface"
    assert _of(other, "Floor")[0].outsideBoundaryCondition() == "Outdoors"
    assert pair_coincident_exposed(model) == 0  # idempotent


def test_partial_overlap_is_left_for_the_audit():
    model = openstudio.model.Model()
    _space(model, 0, 0, 5, 4, 0.0)
    _space(model, 1, 0, 6, 4, 3.0)
    for s in model.getSurfaces():
        s.setOutsideBoundaryCondition("Outdoors")
    assert pair_coincident_exposed(model) == 0


def test_figure_eight_exposed_floor_becomes_its_parts():
    model = openstudio.model.Model()
    space = _space(model, 0, 0, 4, 4, 3.0)
    floor = _of(space, "Floor")[0]
    floor.setOutsideBoundaryCondition("Outdoors")
    eight = [(0, 0), (0, 2), (2, 2), (2, 4), (4, 4), (4, 2), (2, 2), (2, 0)]  # two squares touching at (2, 2)
    assert floor.setVertices(openstudio.Point3dVector([openstudio.Point3d(x, y, 3.0) for x, y in eight]))
    assert split_self_touching(model) == 1
    parts = _of(space, "Floor")
    assert len(parts) == 2
    assert sorted(round(p.grossArea(), 6) for p in parts) == [4.0, 4.0]
    assert all(p.outsideBoundaryCondition() == "Outdoors" for p in parts)
    assert all(p.outwardNormal().z() == pytest.approx(-1.0) for p in parts)  # still facing down
    assert split_self_touching(model) == 0


def test_keyhole_exposed_roof_keeps_its_hole():
    """Stair roofs: a keyhole ring around the lift is not a figure-eight; it is left whole here (the
    convex split keeps the hole), never replaced by its outer ring."""
    model = openstudio.model.Model()
    space = _space(model, 0, 0, 6, 6, 0.0)
    roof = _of(space, "RoofCeiling")[0]
    keyhole = [(0, 0), (6, 0), (6, 6), (0, 6), (0, 3), (2, 3), (2, 4), (4, 4), (4, 2), (2, 2), (2, 3), (0, 3)]
    assert roof.setVertices(openstudio.Point3dVector([openstudio.Point3d(x, y, 3.0) for x, y in keyhole]))
    assert split_self_touching(model) == 0
    assert len(_of(space, "RoofCeiling")) == 1
