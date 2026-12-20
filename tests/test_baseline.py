"""E1 check: the baseline tables of a real reference OSM (case reference-osm) agree with two independent sources:
OpenStudio's own totals and azimuths, and `openstudio-toolkit dump` (pinned tag)."""

import csv
import math
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from conftest import case

from bim2osm import baseline


@pytest.fixture(scope="module")
def tables(tmp_path_factory):
    osm = case("reference-osm")
    out = tmp_path_factory.mktemp("baseline")
    r = baseline.build(osm, out)
    return {"osm": osm, "out": out, **r}


def _csv(path: Path) -> list[dict]:
    with path.open() as f:
        return list(csv.DictReader(f))


@pytest.mark.realdata
def test_csv_totals_equal_openstudio(tables):
    t = tables["totals"]
    out = tables["out"]
    spaces = _csv(out / "spaces.csv")
    stories = _csv(out / "stories.csv")
    surfaces = _csv(out / "surfaces.csv")
    subs = _csv(out / "subsurfaces.csv")
    facades = _csv(out / "facades.csv")

    assert len(spaces) == t["n_spaces"]
    assert len(surfaces) == t["n_surfaces"]
    assert len(subs) == t["n_sub_surfaces"]
    assert len({s["story"] for s in spaces}) == t["n_stories"]

    counted = sum(float(s["floor_area"]) * int(s["multiplier"])
                  for s in spaces if s["part_of_total_floor_area"] == "True")
    assert counted == pytest.approx(t["building_floor_area"], abs=0.01)
    assert sum(float(s["floor_area_counted"]) for s in stories) == pytest.approx(
        t["building_floor_area"], abs=0.05)
    assert sum(int(s["spaces"]) for s in stories) == t["n_spaces"]

    ext_walls = sum(float(f["area"]) for f in facades if f["type"] == "Wall (gross)")
    assert ext_walls == pytest.approx(t["building_exterior_wall_area"], abs=0.05)
    n_ext_subs = sum(1 for s in subs if s["host_boundary"] == "Outdoors")
    assert sum(int(f["count"]) for f in facades if "(gross)" not in f["type"]) == n_ext_subs


@pytest.mark.realdata
def test_orientation_agrees_with_openstudio_azimuth(tables):
    """Our absolute-normal azimuth vs OpenStudio's PlanarSurface.azimuth() + north axis, on walls."""
    model = tables["model"]
    north = model.getBuilding().northAxis()
    ours = {r.name: r for r in tables["surfaces"]}
    checked = 0
    for s in model.getSurfaces():
        if s.surfaceType() != "Wall":
            continue
        space = s.space().get()
        assert space.directionofRelativeNorth() == 0.0  # else the two azimuths are not comparable
        theirs = (math.degrees(s.azimuth()) + north) % 360.0
        diff = abs(ours[s.nameString()].azimuth - theirs) % 360.0
        assert min(diff, 360.0 - diff) < 0.1, s.nameString()
        checked += 1
    assert checked > 0


@pytest.mark.realdata
def test_counts_equal_toolkit_dump(tables, tmp_path):
    subprocess.run(
        ["openstudio-toolkit", "dump", str(tables["osm"]), "--out", str(tmp_path),
         "--families", "space,surface,sub_surface,building_story"],
        check=True, capture_output=True,
    )
    tk_spaces = _csv(tmp_path / "space.csv")
    tk_surfaces = _csv(tmp_path / "surface.csv")
    tk_subs = _csv(tmp_path / "sub_surface.csv")
    tk_stories = _csv(tmp_path / "building_story.csv")

    assert {r["Name"] for r in tk_spaces} == {r.name for r in tables["spaces"]}
    assert len(tk_stories) == tables["totals"]["n_stories"]
    assert Counter((r["Surface Type"], r["Outside Boundary Condition"]) for r in tk_surfaces) == \
        Counter((r.surface_type, r.boundary) for r in tables["surfaces"])
    assert Counter(r["Sub Surface Type"] for r in tk_subs) == \
        Counter(r.sub_surface_type for r in tables["subsurfaces"])
    story_of = {r["Name"]: r["Building Story Name"] for r in tk_spaces}
    assert all(story_of[r.name] == r.story for r in tables["spaces"])
