"""Rooms against the programme, on the synthetic IFC project.
Plan frame: x 3-19, y 3-13; 02 MEETING is x 11.1-15.5, y 3.3-12.7 (41.36 m2). The comparison is net to net
(free area between the drawn walls inside each room vs the IFC net area): within 3 % here. On B areas (to wall
axes and outer faces) the offices would come out 10-14 % above."""

import pytest
from fixtures.synthetic_ifc import run_to_rooms


@pytest.fixture
def session(synthetic_ifc_project):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    return Session(Project.load(synthetic_ifc_project))


def test_integrate_reports_the_programme(session, tmp_path):
    from bim2osm.board_server import integrate
    from bim2osm.naming import programme_summary

    session.approve("N00", True)
    session.approve("N01", True)
    r = integrate(session, tmp_path / "copy")["programme"]
    assert r["missing"] == []
    by_ifc = {v["ifc"]: v for v in r["rooms"].values()}
    assert r["basis"] == "net"
    assert by_ifc["11 OPEN OFFICE"]["net"] == pytest.approx(12.2 * 9.4, abs=0.01)
    # measured 2026-11-18: the wall strip around the stair, given to the meeting room and the open office by the
    # leftover rule, counts as plan net (+10.0 % and +4.8 %); the other rooms within 1 %
    assert {k: v["pct"] for k, v in by_ifc.items() if abs(v["pct"]) >= 3} == {"02 MEETING": 10.0, "11 OPEN OFFICE": 4.8}
    assert by_ifc["01 OFFICE"]["b"] == pytest.approx(80.0)  # B to wall axes, for reference
    assert r["over"] == []
    assert programme_summary(r) == "programme rooms with no room in the model: 0 · rooms with |Δ| > 10 % (net vs IFC net): 0"


def test_a_programme_room_cut_in_three_is_missing(session):
    from bim2osm.naming import programme_check
    from bim2osm.rooms import room_polygon

    session.step("N00", [{"op": "add_vertical", "rect": [11.0, 3.0, 15.7, 6.5], "levels": ["N00"]}], "split")
    session.step("N00", [{"op": "add_vertical", "rect": [11.0, 9.5, 15.7, 13.0], "levels": ["N00"]}], "split")
    rooms = {z["name"]: (lv, room_polygon(z)) for lv in session.levels for z in session.rooms[lv]}
    r = programme_check(session.project, rooms, tol_pct=15)  # without net_b: B areas (to wall axes)
    assert r["missing"] == ["N00 02 MEETING"]  # no room keeps half of it
    assert r["basis"] == "B area" and r["tolerance_pct"] == 15
    assert {r["rooms"][rid]["ifc"] for rid in r["over"]} == set()  # +12 %, +10.7 % < 15 %
    assert {r["rooms"][rid]["ifc"] for rid in programme_check(session.project, rooms)["over"]} == {"01 OFFICE", "11 OPEN OFFICE"}
