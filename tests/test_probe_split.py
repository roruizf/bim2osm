"""Engine probe as a test: two 20x10 m stories, 40 % windows, split at x=8, Dragonfly -> OSM.

Unlike the original probe, the ground floor touches the ground and the top story roof is exposed.
"""

import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from dragonfly.building import Building
from dragonfly.model import Model
from dragonfly.room2d import Room2D
from dragonfly.story import Story
from dragonfly.windowparameter import SimpleWindowRatio
from honeybee_openstudio.writer import model_to_openstudio
from ladybug_geometry.geometry2d import LineSegment2D, Point2D, Polygon2D

TOL = 0.01
N_STORIES = 2
HEIGHT = 3.0
OPENSTUDIO_EPW = Path("/usr/local/openstudio-3.11.0/Examples/compact_osw/files/srrl_2013_amy.epw")


def build_probe_osm():
    stories = []
    for i in range(N_STORIES):
        footprint = Polygon2D([Point2D(0, 0), Point2D(20, 0), Point2D(20, 10), Point2D(0, 10)])
        room = Room2D.from_polygon(f"P{i}", footprint, HEIGHT * i, HEIGHT)
        room.window_parameters = [SimpleWindowRatio(0.4)] * 4
        room.is_ground_contact = i == 0
        room.is_top_exposed = i == N_STORIES - 1
        cut = LineSegment2D.from_end_points(Point2D(8, -1), Point2D(8, 11))
        parts = room.split_with_line(cut, TOL)
        Room2D.intersect_adjacency(parts, TOL)
        Room2D.solve_adjacency(parts, TOL)
        stories.append(Story(f"S{i}", parts, floor_to_floor_height=HEIGHT))
    model = Model("probe", [Building("B", stories)], tolerance=TOL, angle_tolerance=1)
    hb_model = model.to_honeybee(
        "District", use_multiplier=False, solve_ceiling_adjacencies=True, tolerance=TOL
    )[0]
    return model_to_openstudio(hb_model)


@pytest.fixture(scope="module")
def probe_osm():
    return build_probe_osm()


def test_probe_counts_and_area(probe_osm):
    spaces = probe_osm.getSpaces()
    assert len(spaces) == 4
    assert len(probe_osm.getSurfaces()) == 24
    assert len(probe_osm.getSubSurfaces()) == 12
    assert round(sum(s.floorArea() for s in spaces), 2) == 400.0
    assert sorted(round(s.floorArea(), 2) for s in spaces) == [80.0, 80.0, 120.0, 120.0]


def test_probe_boundary_conditions(probe_osm):
    kinds = Counter(
        (s.surfaceType(), s.outsideBoundaryCondition()) for s in probe_osm.getSurfaces()
    )
    assert kinds[("Floor", "Ground")] == 2
    assert kinds[("Floor", "Outdoors")] == 0
    assert kinds[("RoofCeiling", "Outdoors")] == 2
    assert kinds[("Wall", "Surface")] == 4
    assert kinds[("Floor", "Surface")] == 2
    assert kinds[("RoofCeiling", "Surface")] == 2
    assert kinds[("Wall", "Outdoors")] == 12


def test_probe_cut_wall_has_no_window(probe_osm):
    for sub in probe_osm.getSubSurfaces():
        assert sub.surface().get().outsideBoundaryCondition() == "Outdoors"


@pytest.mark.energyplus
@pytest.mark.skipif(shutil.which("openstudio") is None, reason="openstudio CLI not on PATH")
@pytest.mark.skipif(not OPENSTUDIO_EPW.exists(), reason="EPW bundled with OpenStudio not found")
def test_probe_runs_in_energyplus(probe_osm, tmp_path):
    osm = tmp_path / "probe.osm"
    probe_osm.save(str(osm), True)
    shutil.copy(OPENSTUDIO_EPW, tmp_path / OPENSTUDIO_EPW.name)
    osw = tmp_path / "probe.osw"
    osw.write_text(json.dumps({"seed_file": osm.name, "weather_file": OPENSTUDIO_EPW.name}))

    result = subprocess.run(
        ["openstudio", "run", "-w", str(osw)],
        check=False, capture_output=True, text=True, timeout=600,
    )
    out_osw = json.loads((tmp_path / "out.osw").read_text())
    err = tmp_path / "run" / "eplusout.err"
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    assert out_osw["completed_status"] == "Success"
    err_text = err.read_text(errors="replace")
    assert "EnergyPlus Completed Successfully" in err_text
    assert " 0 Severe Errors" in err_text
