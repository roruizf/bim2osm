"""E3 (route ifc-areas): synthetic tests of the helpers + one real-data run on a real ifc-areas project."""

import json
import math
from pathlib import Path

import numpy as np
import pytest
from conftest import case
from shapely import affinity
from shapely.geometry import Polygon

from bim2osm.extract import _remove_colinear, _shift_into
from bim2osm.ifc import north_axis_of
from bim2osm.review import register
from bim2osm.verify import rigid_fit

L_SHAPE = Polygon([(0, 0), (30, 0), (30, 10), (12, 10), (12, 25), (0, 25)])


def _rotation_matrix(deg):
    a = math.radians(deg)
    m = np.eye(4)
    m[:2, :2] = [[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]
    return m


@pytest.mark.parametrize("x_dir_deg, expected", [(0, 0.0), (-76.35, 76.35), (90, 270.0)])
def test_north_axis_from_placement(x_dir_deg, expected):
    assert north_axis_of(_rotation_matrix(x_dir_deg), (0.0, 1.0)) == pytest.approx(expected % 360)


def test_north_axis_respects_true_north():
    # True north rotated 10 deg east of +Y: a placement aligned with world axes is 350 deg.
    north = (math.sin(math.radians(10)), math.cos(math.radians(10)))
    assert north_axis_of(np.eye(4), north) == pytest.approx(350.0)


def test_remove_colinear_drops_only_within_tolerance():
    with_mid = Polygon([(0, 0), (15, 0.02), (30, 0), (30, 10), (0, 10)])
    poly, removed = _remove_colinear(with_mid, 0.05)
    assert removed == [[15.0, 0.02]]
    assert len(poly.exterior.coords) - 1 == 4
    _kept, removed = _remove_colinear(Polygon([(0, 0), (15, 0.2), (30, 0), (30, 10), (0, 10)]), 0.05)
    assert removed == []


def test_shift_into_finds_grid_multiple():
    inner = Polygon([(2, 2), (8, 2), (8, 6), (2, 6)])
    far = affinity.translate(inner, -500, 250)
    dx, dy, inside = _shift_into(far, L_SHAPE, (500.0, 250.0))
    assert (dx, dy) == (500.0, -250.0)
    assert inside == pytest.approx(1.0)


@pytest.mark.parametrize("deg", [0.0, 37.5, -76.35])
def test_rigid_fit_recovers_rotation_and_ignores_vertex_order(deg):
    target = affinity.translate(affinity.rotate(L_SHAPE, deg, origin=(0, 0)), 100, -40)
    reversed_order = Polygon(list(target.exterior.coords)[::-1])
    fit = rigid_fit(L_SHAPE, reversed_order)
    assert fit["ok"]
    assert fit["rotation_deg"] == pytest.approx(deg, abs=1e-6)
    assert fit["residual_max_m"] < 1e-6
    assert fit["iou"] == pytest.approx(1.0)


def test_rigid_fit_rejects_mirror_and_vertex_mismatch():
    mirrored = affinity.scale(L_SHAPE, xfact=-1, origin=(0, 0))
    fit = rigid_fit(L_SHAPE, mirrored)
    assert not fit["ok"] or fit["residual_max_m"] > 1.0
    square = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    assert rigid_fit(L_SHAPE, square)["ok"] is False


def test_register_finds_translation_of_the_plan():
    big = affinity.scale(L_SHAPE, 2, 2, origin=(0, 0))  # edges >= 20 m: registration anchors
    plan_outline = list(affinity.translate(big, 7.5, -3.25).exterior.coords)
    decoy = [(-50, -50), (-50, 200)]
    reg = register(big, [plan_outline, decoy])
    assert (reg.dx, reg.dy) == pytest.approx((7.5, -3.25))
    assert reg.matched_perimeter == pytest.approx(1.0)


@pytest.mark.realdata
def test_real_ifc_areas_extract_and_verify(tmp_path):
    from bim2osm.extract import Project, extract_ifc_areas
    from bim2osm.verify import verify

    root = case("ifc-areas-project")
    if not (root / "project.json").exists():
        pytest.skip(f"case 'ifc-areas-project': {root}/project.json not present")
    cfg = json.loads((root / "project.json").read_text())
    work = tmp_path / "project"
    work.mkdir()
    for key in ("ifc", "reference_osm"):
        (work / Path(cfg[key]).parent).mkdir(parents=True, exist_ok=True)
        (work / cfg[key]).symlink_to(root / cfg[key])
    (work / "project.json").write_text(json.dumps(cfg))
    project = Project.load(work)

    r = extract_ifc_areas(project)
    assert r["plate"].floor_to_floor == pytest.approx(13.91)
    assert r["provenance"]["frame"]["north_axis_deg"] == pytest.approx(76.349, abs=1e-3)
    assert all(h["inside_envelope"] == pytest.approx(1.0) for h in r["hints"])

    v = verify(project, work / cfg["reference_osm"])
    plate = v["plates"][0]
    assert plate["draft_area_m2"] == pytest.approx(31405.84, abs=0.01)
    assert plate["fit"]["rotation_deg"] == pytest.approx(0.0, abs=0.01)
    assert plate["fit"]["residual_max_m"] < 0.05
    assert v["north_axis"]["difference_deg"] == pytest.approx(76.349, abs=1e-3)
    assert v["all_checks_pass"]


def test_register_prefers_wall_corners_over_a_long_parallel_line():
    """Regression (seen on a real IFC plan): a long eave line 3 m outside one edge used to pull the outline off."""
    big = affinity.scale(L_SHAPE, 4, 4, origin=(0, 0))
    walls = list(affinity.translate(big, 10.0, 20.0).exterior.coords)
    # Wall faces drawn in short pieces (< LONG_SEGMENT) except two long edges used as anchors.
    pieces = [[walls[i], walls[i + 1]] for i in range(len(walls) - 1)]
    x0, y1 = 10.0, 20.0 + 100.0  # top edge of the scaled L (height 25 * 4)
    eave = [(x0 - 2, y1 + 3.0), (x0 + 50, y1 + 3.0)]  # longer than the top edge, offset 3 m
    reg = register(big, [*pieces, eave])
    assert (reg.dx, reg.dy) == pytest.approx((10.0, 20.0))
    assert reg.corners_matched == reg.corners_total
