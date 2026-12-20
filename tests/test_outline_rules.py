"""Phase 3 rules applied before the editor opens: facade coordinate, small jogs, edge strips of an own plate, stairs that
reach the facade on one storey only, leftovers beside a stair."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from shapely.geometry import Polygon, box

from bim2osm.board_server import outline_start, snap_start
from bim2osm.outline_page import problems
from bim2osm.schema import rectilinear, remove_jogs, take_edge_strips


def test_a_short_step_never_pulls_the_long_facade():
    """The facade keeps the coordinate with most length; shorter parallel edges within the tolerance come to it."""
    p = Polygon([(0, 0), (40, 0), (40, 0.24), (49, 0.24001), (49, 0), (60, 0), (60, 15), (0, 15)])
    q, info = rectilinear(p, 0.35)
    assert q.bounds == (0, 0, 60, 15) and q.area == pytest.approx(900) and info["merged"] >= 1


@pytest.mark.parametrize("y, kind", [(0.8, "recess"), (-0.8, "bump")])
def test_small_jog_is_removed_and_reported(y, kind):
    p = Polygon([(0, 0), (20, 0), (20, y), (22.3, y), (22.3, 0), (60, 0), (60, 15), (0, 15)])
    for ring in (p, Polygon(list(p.exterior.coords)[::-1])):  # any direction
        q, gone = remove_jogs(ring)
        assert q.area == pytest.approx(900) and [(g["kind"], g["width"], g["depth"]) for g in gone] == [(kind, 2.3, 0.8)]


def test_wide_or_deep_jogs_and_corners_stay():
    for p in (Polygon([(0, 0), (20, 0), (20, 0.8), (26, 0.8), (26, 0), (60, 0), (60, 15), (0, 15)]),
              Polygon([(0, 0), (20, 0), (20, 1.5), (22, 1.5), (22, 0), (60, 0), (60, 15), (0, 15)]),
              Polygon([(0, 0), (58, 0), (58, 0.8), (60, 0.8), (60, 15), (0, 15)])):
        assert remove_jogs(p) == (p, [])


def test_plate_takes_the_strip_its_box_left():
    env = Polygon([(0, 10), (20.3, 10), (20.3, 5), (60, 5), (60, -5), (20, -5), (20, 0), (0, 0)])
    part = env.intersection(box(-1, -1, 20, 11))
    plate, rest = take_edge_strips(env, part, env.difference(part), 0.35)
    assert rest.bounds == (20, -5, 60, 5) and rest.area == pytest.approx(400)
    assert plate.area == pytest.approx(200 + 0.3 * 5, abs=0.01)


def test_stair_reaches_the_facade_only_where_it_is_behind_it():
    stair, levels = box(10, 0.4, 15, 6), ["N00", "N01", "N02"]
    envs = {"N00": list(box(0, -8, 60, 15).exterior.coords), "N01": list(box(0, -8, 60, 15).exterior.coords),
            "N02": list(box(0, 0, 60, 15).exterior.coords)}
    got, _ = snap_start(levels, envs, {lv: [("S", stair)] for lv in levels}, {lv: [] for lv in levels})
    south = {lv: got[lv]["verticals"][0][1].bounds[1] for lv in levels}
    assert south == {"N00": 0.4, "N01": 0.4, "N02": 0.0}


def test_leftover_corner_joins_the_stair():
    env = list(box(0, 0, 60, 15).exterior.coords)
    stair = Polygon([(0, 8), (4, 8), (4, 15), (0.8, 15), (0.8, 14.2), (0, 14.2)])
    recs = outline_start(Path("x.dxf"), env, "N00", verticals=[("S", stair)], notes=[""])
    assert [(r["fixed"], r["area"]) for r in recs] == [(True, 28.0), (False, 872.0)]
    assert "leftover corner" in recs[0]["source"]


def _session(verticals, loose=()):
    levels = list(verticals)
    ring = lambda q: [list(c) for c in q.exterior.coords[:-1]]
    rooms = {lv: [{"name": f"{lv}_V{i}", "polygon": ring(q), "fixed": True} for i, q in enumerate(qs, 1)] for lv, qs in verticals.items()}
    for lv, q in loose:
        rooms[lv].append({"name": f"{lv}_R02", "polygon": ring(q), "fixed": False})
    return SimpleNamespace(levels=levels, base={lv: lv for lv in levels}, rooms=rooms)


def test_phase_3_closes_only_without_loose_pieces_skipped_storeys_or_volumes_without_height():
    stair, ell = box(0, 0, 5, 6), Polygon([(0, 0), (5, 0), (5, 4), (7, 4), (7, 6), (0, 6)])
    project = SimpleNamespace(cfg={})
    assert problems(project, _session({"NS1": [stair], "N00": [ell], "N01": []})) == []  # ends early, another shape: fine
    got = problems(SimpleNamespace(cfg={"plates": {"N00": [{"name": "PARKING"}]}}),
                   _session({"NS1": [stair], "N00": [], "N01": [stair]}, [("N01", box(5, 0, 5.4, 1))]))
    assert [k for k, _ in got] == ["b.p.loose", "b.p.skips", "b.p.height"] and got[1][1]["levels"] == "N00"
