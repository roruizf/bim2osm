"""Synthetic tests for the minimal engine: Plate -> Dragonfly -> OSM.

No EnergyPlus run here. The ground-temperature test only reads the EPW header and writes the
Site:GroundTemperature:BuildingSurface object, which is the part `simulate` needs before it runs.
"""

from collections import Counter
from pathlib import Path

import pytest

from bim2osm.engine import Plate, set_ground_temperatures, to_dragonfly, to_openstudio

TOL = 0.01
EPW = Path("/usr/local/openstudio-3.11.0/Examples/compact_osw/files/srrl_2013_amy.epw")

# 10 x 5 m rectangle traced clockwise. The engine must reverse it, not the caller.
CW_RECT = [(0.0, 0.0), (0.0, 5.0), (10.0, 5.0), (10.0, 0.0)]


def boundary_counts(osm):
    return Counter((s.surfaceType(), s.outsideBoundaryCondition()) for s in osm.getSurfaces())


def test_clockwise_plate_is_reversed_to_ccw():
    plate = Plate("P", list(CW_RECT), 0.0, 3.0, ground_contact=True)

    osm = to_openstudio(to_dragonfly([plate]))

    assert not plate.polygon2d().is_clockwise
    assert any("reversed" in note for note in plate.notes)
    spaces = osm.getSpaces()
    assert len(spaces) == 1
    assert spaces[0].floorArea() == pytest.approx(50.0, abs=TOL)


def test_closing_vertex_is_dropped_and_noted():
    closing = [*CW_RECT, CW_RECT[0]]
    plate = Plate("C", closing, 0.0, 3.0)

    polygon = plate.polygon2d()

    assert len(polygon.vertices) == 4
    assert polygon.area == pytest.approx(50.0, abs=TOL)
    assert any("closing vertex" in note for note in plate.notes)


def test_stacked_plates_share_surface_boundaries():
    lower = Plate("L", list(CW_RECT), 0.0, 3.0, ground_contact=True)
    upper = Plate("U", list(CW_RECT), 3.0, 3.0, top_exposed=True)

    osm = to_openstudio(to_dragonfly([lower, upper], name="stacked"))

    kinds = boundary_counts(osm)
    assert kinds[("Floor", "Ground")] == 1
    assert kinds[("RoofCeiling", "Outdoors")] == 1
    assert kinds[("Floor", "Surface")] == 1
    assert kinds[("RoofCeiling", "Surface")] == 1
    assert len(osm.getSpaces()) == 2


def test_ceiling_plenum_adds_a_plenum_space_without_changing_floor_area():
    plate = Plate("PL", list(CW_RECT), 0.0, 3.0, ground_contact=True)
    baseline = to_openstudio(to_dragonfly([plate], name="no_plenum"))
    baseline_area = baseline.getSpaces()[0].floorArea()

    plate = Plate("PL", list(CW_RECT), 0.0, 3.0, ground_contact=True, plenum_depth=0.6)
    osm = to_openstudio(to_dragonfly([plate], name="with_plenum"))

    spaces = osm.getSpaces()
    plenum_spaces = [s for s in spaces if "Plenum" in s.nameString()]
    occupied_spaces = [s for s in spaces if "Plenum" not in s.nameString()]
    assert len(spaces) == 2
    assert len(plenum_spaces) == 1
    assert len(occupied_spaces) == 1
    # Occupied floor area is unchanged by the plenum; the plenum keeps the same footprint.
    assert occupied_spaces[0].floorArea() == pytest.approx(baseline_area, abs=TOL)
    assert occupied_spaces[0].floorArea() == pytest.approx(50.0, abs=TOL)
    assert plenum_spaces[0].floorArea() == pytest.approx(50.0, abs=TOL)
    # Like the reference models' intermediate ceilings: the plenum is not counted in building area.
    assert not plenum_spaces[0].partofTotalFloorArea()
    assert osm.getBuilding().floorArea() == pytest.approx(50.0, abs=TOL)
    # floor_to_floor 3.0 - plenum 0.6 = 2.4 m occupied, 0.6 m plenum, over 50 m2.
    assert occupied_spaces[0].volume() == pytest.approx(120.0, abs=TOL)
    assert plenum_spaces[0].volume() == pytest.approx(30.0, abs=TOL)
    kinds = boundary_counts(osm)
    assert kinds[("Floor", "Ground")] == 1
    assert kinds[("RoofCeiling", "Outdoors")] == 1
    assert kinds[("Floor", "Surface")] == 1
    assert kinds[("RoofCeiling", "Surface")] == 1


@pytest.mark.parametrize("plenum_depth", [3.0, 4.0])
def test_plenum_depth_at_or_above_floor_to_floor_raises(plenum_depth):
    plate = Plate("X", list(CW_RECT), 0.0, 3.0, plenum_depth=plenum_depth)

    with pytest.raises(ValueError, match="plenum_depth"):
        to_dragonfly([plate])


@pytest.mark.skipif(not EPW.exists(), reason="EPW bundled with OpenStudio not found")
def test_set_ground_temperatures_from_epw():
    plate = Plate("G", list(CW_RECT), 0.0, 3.0, ground_contact=True)
    osm = to_openstudio(to_dragonfly([plate]))
    assert osm.getOptionalSiteGroundTemperatureBuildingSurface().empty()

    depth, values = set_ground_temperatures(osm, EPW)

    assert depth > 0
    assert len(values) == 12
    ground = osm.getSiteGroundTemperatureBuildingSurface()
    assert [ground.getTemperatureByMonth(m) for m in range(1, 13)] == values
