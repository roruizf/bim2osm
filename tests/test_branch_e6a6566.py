"""Tests of feat/ifc-rooms e6a6566 that apply to main's route. The ifc_rooms-only ones
(_snap, _align_levels, read_registry) test a module main does not have."""

import pytest


def test_exposed_roof_with_a_hole_keeps_the_hole():
    """A top-floor room around a lift: the convex split of its exposed roof must not cover the lift."""
    import openstudio

    from bim2osm.schema import convex_exposed_floors

    model = openstudio.model.Model()
    keyhole = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 5), (4, 5), (4, 6), (6, 6), (6, 4), (4, 4), (4, 5), (0, 5)]
    roof = openstudio.model.Surface(openstudio.Point3dVector([openstudio.Point3d(x, y, 3) for x, y in keyhole]), model)
    roof.setSpace(openstudio.model.Space(model))
    roof.setSurfaceType("RoofCeiling")
    roof.setOutsideBoundaryCondition("Outdoors")
    assert convex_exposed_floors(model) == 1
    assert sum(s.grossArea() for s in model.getSurfaces()) == pytest.approx(96.0)


def test_read_rooms_drops_zero_area_slivers_of_holes(tmp_path):
    """A room around a shaft whose cut leaves a zero-area sliver is still one polygon."""
    import ezdxf

    from bim2osm.rooms import read_rooms

    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    for name, ring in (("HALL", [(0, 0), (10, 0), (10, 10), (0, 10)]), ("LIFT", [(4, 4), (6, 4), (6, 6), (4, 6)])):
        msp.add_lwpolyline(ring, close=True, dxfattribs={"layer": "B2O_ROOMS"})
    msp.add_text("HALL", dxfattribs={"layer": "B2O_ROOMS"}).set_placement((1, 1))
    msp.add_text("LIFT", dxfattribs={"layer": "B2O_ROOMS"}).set_placement((5, 5))
    doc.saveas(tmp_path / "L-rooms.dxf")
    rooms = read_rooms(tmp_path / "L-rooms.dxf")
    assert rooms["HALL"].geom_type == "Polygon" and rooms["HALL"].area == pytest.approx(96.0)


def test_room_names_must_be_identifiers():
    """e6a6566 validated registry codes as Honeybee identifiers; in main the names come from the rooms DXF
    (editor). A bad name is reported with its level, not as a dragonfly assertion."""
    from shapely.geometry import box

    from bim2osm.schema import check_room_names

    ok = [{"name": "L0", "rooms": [("0.01 Office", box(0, 0, 1, 1)), ("N00_R02", box(1, 0, 2, 1))]}]
    check_room_names(ok)
    bad = [{"name": "L0", "rooms": [("CHASE:31", box(0, 0, 1, 1)), ("A", box(1, 0, 2, 1))]},
           {"name": "L1", "rooms": [("A", box(0, 0, 1, 1))]}]
    with pytest.raises(ValueError) as exc:
        check_room_names(bad)
    assert "L0: 'CHASE:31'" in str(exc.value) and "L1: 'A' repeats a room of L0" in str(exc.value)
