"""Phase 4 before the editor: rooms of phase 2 as seeds, lines aligned between storeys, what blocks closing, the page."""

import json
from types import SimpleNamespace

import pytest
from shapely.geometry import Polygon, box

from bim2osm.rooms import _move_stack, fix_strips, seeds_of
from bim2osm.rooms_page import match, problems
from bim2osm.schema import align_to_facade


def _project(tmp_path, spaces, rooms=None):
    f = tmp_path / "A" / "ifcplan" / "spaces.json"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps([{"guid": n, "name": n, "long_name": "OFFICE", "kind": "room", "level": "N00", "area": q.area,
                              "polygon": [list(c) for c in q.exterior.coords[:-1]]} for n, q in spaces.items()]))
    return SimpleNamespace(work=tmp_path, cfg={"rooms": rooms or {}})


def _session(start, now=None):
    recs = lambda d: [{"name": f"N00_{n}", "polygon": [list(c) for c in q.exterior.coords[:-1]], "fixed": False} for n, q in d.items()]
    return SimpleNamespace(levels=["N00"], plates0={}, envs0={}, rooms={"N00": recs(now or start)}, s={"start": {"N00": recs(start)}})


@pytest.fixture(autouse=True)
def _plans(monkeypatch):
    monkeypatch.setattr("bim2osm.rooms.plans_of", lambda w: w / "A")


TWO = {"1": box(0, 0, 4.8, 5), "2": box(5.2, 0, 10, 5)}


def test_the_proposal_starts_from_the_rooms_of_phase_2(tmp_path):
    p = _project(tmp_path, TWO)
    assert seeds_of(p, "N00") == "ifc_spaces" and seeds_of(p, "N01") == "walls"  # a storey without rooms: the walls
    p.cfg["rooms"] = {"seeds": "walls"}
    assert seeds_of(p, "N00") == "walls"


def test_two_rooms_that_came_as_one_block_the_close(tmp_path):
    p, one = _project(tmp_path, TWO), {"R01": box(0, 0, 10, 5)}
    assert [k for k, _ in problems(p, _session(one))] == ["b.p.together"]
    apart = {"R01": box(0, 0, 5, 5), "R02": box(5, 0, 10, 5)}
    assert problems(p, _session(one, apart)) == []  # separated in the editor
    assert problems(p, _session(apart, one)) == []  # merged by the modeller: a decision
    assert match(p, _session(apart))["in"] == {"N00_R01": ["1 OFFICE"], "N00_R02": ["2 OFFICE"]}


def test_a_room_that_is_not_drawn_blocks_the_close(tmp_path):
    p = _project(tmp_path, TWO)
    assert [k for k, _ in problems(p, _session({"R01": box(0, 0, 5, 5)}))] == ["b.p.missing"]


def test_a_line_shared_by_several_storeys_moves_on_all_of_them():
    env, at = box(0, 0, 20, 5), {"N00": 10.0, "N01": 10.0, "N02": 10.12, "N03": 10.12}
    rooms = {lv: {"a": box(0, 0, x, 5), "b": box(x, 0, 20, 5)} for lv, x in at.items()}
    order, fixed = list(at), {lv: set() for lv in at}
    envs = {lv: list(env.exterior.coords) for lv in at}
    kept = [{"between": "N01/N02", "axis": "x", "lines": [10.12, 10.0], "fixed": False}]
    assert _move_stack(order, rooms, fixed, envs, kept, 0.15, 0.10)
    assert len({round(r["a"].bounds[2], 3) for r in rooms.values()}) == 1
    assert not fix_strips(order, rooms, fixed, dict.fromkeys(order, env), 0.15, 0.10)


def test_a_volume_apart_takes_the_line_of_the_facade():
    rest = box(20, 0, 60, 15)
    part = Polygon([(0, 5), (20, 5), (20, 15), (20.35, 15), (20.35, 30), (0, 30)])
    assert align_to_facade(part, rest, 0.35).equals(box(0, 5, 20, 30))
    far = Polygon([(0, 5), (20, 5), (20, 15), (20.6, 15), (20.6, 30), (0, 30)])
    assert align_to_facade(far, rest, 0.35).equals(far)
