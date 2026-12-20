"""The exterior-wall strip a frozen vertical leaves uncovered goes to the neighbouring room sharing the longest
edge (rule of shafts and fix_strips): logged, recorded on the room, shown in the editor review."""

import pytest
from fixtures.synthetic_ifc import run_to_rooms
from shapely.geometry import box

from bim2osm.rooms import assign_leftovers


def test_longest_shared_edge_wins_and_fixed_rooms_never_take_it():
    env = box(0, 0, 16, 10)
    stair = box(12.7, 0, 15.7, 9.7)                  # frozen, keeps its face: the strip around it is left over
    rooms = [stair, box(0, 0, 8, 10), box(8, 0, 12.7, 10)]
    out, log = assign_leftovers(env, rooms, fixed=1)
    assert out[0].equals(stair)
    assert [(a["to"], a["area"]) for a in log] == [(2, 3.9)]
    assert out[2].area == pytest.approx(47.0 + 3.9) and out[2].geom_type == "Polygon"
    alone = assign_leftovers(box(0, 0, 10, 10), [box(1, 1, 9, 9)], fixed=1)[1]  # only a fixed neighbour
    assert alone[0]["to"] is None


def test_proposal_logs_it_and_the_editor_shows_it(synthetic_ifc_project, capsys):
    from bim2osm.board_server import Session
    from bim2osm.cli import main
    from bim2osm.extract import Project

    root = synthetic_ifc_project
    run_to_rooms(root)
    assert main(["rooms", str(root), "--level", "N00", "--force"]) == 0
    out = capsys.readouterr().out
    assert "coverage 100.00%" in out and "leftover 3.9 m2 -> N00_R03 (shared edge 0.302 m)" in out
    s = Session(Project.load(root), reset=True)
    meeting = next(z for z in s.rooms["N00"] if z["name"] == "N00_R03")
    assert meeting["area"] == pytest.approx(50.9) and meeting["absorbed"][0]["area"] == 3.9
    items = s.precheck("N00")
    assert [i["kind"] for i in items] == ["absorbed"] and items[0]["severity"] == "warn"
    s.approve("N00", True)  # a warning, not a block
    # the modeller gives most of the strip to the stair instead (its edge to the outline): the warning goes away
    s.approve("N00", False)
    s.step("N00", [{"op": "move_edge", "room": "N00_R01", "at": [18.7, 7.0], "axis": "x", "to": 19.0,
                    "vertical": True, "only_here": True}], "stair to the outline")
    assert all(i["kind"] != "absorbed" for i in s.precheck("N00"))
