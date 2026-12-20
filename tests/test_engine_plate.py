"""E2 done-criterion: one real floor envelope (case plate-108: plate.json, 108 points) -> OSM 640.2 m² ± 0.1,
E+ green.

floor_to_floor = 3.0 m is an ASSUMPTION (not in plate.json nor the handoff); the criterion is area.
"""

import json
from pathlib import Path

import pytest
from conftest import case

from bim2osm import engine

EPW = Path("/usr/local/openstudio-3.11.0/Examples/compact_osw/files/srrl_2013_amy.epw")
ASSUMED_FLOOR_TO_FLOOR = 3.0


@pytest.fixture(scope="module")
def plate_osm():
    path = case("plate-108")
    plate = engine.Plate("plate-108", json.loads(path.read_text()), floor_z=0.0,
                         floor_to_floor=ASSUMED_FLOOR_TO_FLOOR, ground_contact=True, top_exposed=True)
    return plate, engine.to_openstudio(engine.to_dragonfly([plate]))


@pytest.mark.realdata
def test_plate_108_area(plate_osm):
    plate, osm = plate_osm
    assert sum(s.floorArea() for s in osm.getSpaces()) == pytest.approx(640.2, abs=0.1)
    assert len(plate.polygon) == 108
    walls = [s for s in osm.getSurfaces() if s.surfaceType() == "Wall"]
    assert len(walls) == 107  # 108 points, the last repeats the first


@pytest.mark.realdata
@pytest.mark.energyplus
@pytest.mark.skipif(not EPW.exists(), reason="EPW bundled with OpenStudio not found")
def test_plate_108_energyplus(plate_osm, tmp_path):
    _, osm = plate_osm
    result = engine.simulate(osm, EPW, tmp_path)
    assert result.ok, result
    assert result.severe == 0
    assert not osm.getOptionalSiteGroundTemperatureBuildingSurface().empty()
