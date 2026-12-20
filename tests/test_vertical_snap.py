"""Phase D, D2: a new F2.1 session starts with each vertical's edges snapped to the outline (exterior face) or to the
axis of the wall on whose face they lie, then a stack vote keeps one polygon per stack; `vertical_snap: false` turns it
off; an existing session is never changed."""

import json

from fixtures.synthetic_ifc import run_to_outlines
from shapely.geometry import Polygon, box

from bim2osm.board_server import snap_start

ENV = [[0, 0], [20, 0], [20, 10], [0, 10]]


def _wall(axis, lo, hi, span):
    return {"axis": axis, "faces": [lo, hi], "c": round((lo + hi) / 2, 3), "span": list(span)}


FACADE = [_wall("x", 0.0, 0.4, (0, 10)), _wall("y", 0.0, 0.4, (0, 20))]  # exterior walls 0.4 m, outer face = outline
PARTITIONS = [_wall("x", 3.4, 3.6, (0, 10)), _wall("y", 4.4, 4.6, (0, 20))]  # interior walls 0.2 m


def _one(raw, walls, levels=("N00",)):
    snapped, report = snap_start(list(levels), {lv: ENV for lv in levels},
                                 {lv: [("R-01 Stair", raw)] for lv in levels}, {lv: walls for lv in levels})
    return snapped, report


def test_inset_stair_goes_to_the_outline_and_the_partition_axes():
    snapped, report = _one(box(0.4, 0.4, 3.4, 4.4), FACADE + PARTITIONS)
    q = snapped["N00"]["verticals"][0][1]
    assert q.equals(box(0, 0, 3.5, 4.5))
    assert snapped["N00"]["notes"] == ["2 edges to outline, 2 to wall axes"]
    assert report["N00"][0]["moved"] == {"outline": 2, "axis": 2, "stack": 0}


def test_outline_close_outward_without_a_face_pair_still_snaps():
    snapped, _ = _one(box(0.4, 0.4, 3.4, 4.4), [])  # no walls drawn: the outline 0.4 m away, along the whole edge
    assert snapped["N00"]["verticals"][0][1].equals(box(0, 0, 3.4, 4.4))
    assert snapped["N00"]["notes"] == ["2 edges to outline"]


def test_interior_stair_with_a_real_gap_to_the_facade_is_not_moved():
    raw = box(1.2, 1.2, 4.2, 5.2)  # 1.2 m from the facade (> 0.6 m), no wall face under its edges
    snapped, report = _one(raw, FACADE + PARTITIONS)
    assert snapped["N00"]["verticals"][0][1].equals(raw)
    assert snapped["N00"]["notes"] == [""] and report["N00"][0]["moved"] == {"outline": 0, "axis": 0, "stack": 0}


def test_an_edge_only_moves_outward_to_a_wall_it_lies_on():
    raw = box(0.4, 0.4, 3.6, 4.4)  # east edge on the far face of the partition: the wall is inward, not outward
    snapped, _ = _one(raw, FACADE + PARTITIONS)
    assert snapped["N00"]["verticals"][0][1].equals(box(0, 0, 3.6, 4.5))


def test_stack_vote_makes_the_storeys_equal():
    """The partition is drawn on two of three storeys: the third takes the mode, so the stack keeps one polygon."""
    levels = ["N00", "N01", "N02"]
    walls = {"N00": FACADE + PARTITIONS, "N01": FACADE + PARTITIONS, "N02": FACADE}
    raw = box(0.4, 0.4, 3.4, 4.4)
    snapped, _ = snap_start(levels, {lv: ENV for lv in levels}, {lv: [(f"R-{lv} Stair", raw)] for lv in levels}, walls)
    polys = [snapped[lv]["verticals"][0][1] for lv in levels]
    assert all(p.equals(box(0, 0, 3.5, 4.5)) for p in polys)
    without_vote = snap_start(["N02"], {"N02": ENV}, {"N02": [("x", raw)]}, {"N02": FACADE})[0]
    assert without_vote["N02"]["verticals"][0][1].equals(box(0, 0, 3.4, 4.4))  # alone it would not reach the axes


def test_polygon_with_a_hole_is_left_as_it_is_and_said():
    raw = box(0.4, 0.4, 3.4, 4.4).difference(box(1, 1, 2, 2))
    snapped, _ = _one(raw, FACADE + PARTITIONS)
    assert snapped["N00"]["verticals"][0][1].equals(raw)
    assert snapped["N00"]["notes"][0].startswith("not snapped")


# -- the session: only a new one, with a programme, and not when the project turns it off

def _setup(root, monkeypatch):
    """A synthetic project with an approved programme stair 0.4 m inside the south-west corner of every storey and its
    walls (exterior 0.4 m, partitions 0.2 m) as plans.pdf would give them."""
    from bim2osm import board_server

    run_to_outlines(root)
    envs = json.loads((root / "_work" / "B" / "levels.json").read_text())["envelopes"]
    x0, y0 = min(p[0] for p in envs["N00"]), min(p[1] for p in envs["N00"])
    stair = box(x0 + 0.4, y0 + 0.4, x0 + 3.4, y0 + 4.4)
    walls = [_wall("x", x0, x0 + 0.4, (y0, y0 + 10)), _wall("y", y0, y0 + 0.4, (x0, x0 + 10)),
             _wall("x", x0 + 3.4, x0 + 3.6, (y0, y0 + 10)), _wall("y", y0 + 4.4, y0 + 4.6, (x0, x0 + 10))]
    monkeypatch.setattr(board_server, "programme_verticals",
                        lambda project: {lv: [(f"R-{lv}-01 Stair", list(stair.exterior.coords)[:-1])] for lv in envs})
    monkeypatch.setattr(board_server, "wall_faces_of", lambda project, level, base=None: {"x": [], "y": [], "walls": walls})
    return stair, box(x0, y0, x0 + 3.5, y0 + 4.5)


def _stair(session, lv="N00"):
    return next(z for z in session.rooms[lv] if z["fixed"])


def test_new_session_starts_snapped_with_image_and_record(synthetic_ifc_project, monkeypatch):
    from bim2osm.board_server import Session, room_polygon
    from bim2osm.extract import Project

    _, want = _setup(synthetic_ifc_project, monkeypatch)
    s = Session(Project.load(synthetic_ifc_project), stage="outline")
    z = _stair(s)
    assert room_polygon(z).equals(want)
    assert z["source"] == "vertical (phase 2 R-N00-01 Stair; 2 edges to outline, 2 to wall axes)"
    assert (s.dir / "verticals-snap.png").exists() and s.s["vertical_snap"]["image"] == "verticals-snap.png"
    assert "2 edges to outline" in json.dumps(s.s["vertical_snap"]["levels"]["N00"])
    plate = [room_polygon(r) for r in s.rooms["N00"] if not r["fixed"]]
    assert abs(sum(p.area for p in plate) + want.area - Polygon(s.envs["N00"]).area) < 0.01  # the plate follows


def test_vertical_snap_false_starts_from_the_ifcspace(synthetic_ifc_project, monkeypatch):
    from bim2osm.board_server import Session, room_polygon
    from bim2osm.extract import Project

    stair, _ = _setup(synthetic_ifc_project, monkeypatch)
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    (synthetic_ifc_project / "project.json").write_text(json.dumps({**cfg, "vertical_snap": False}))
    s = Session(Project.load(synthetic_ifc_project), stage="outline")
    assert room_polygon(_stair(s)).equals(stair) and _stair(s)["source"] == "vertical (phase 2 R-N00-01 Stair)"
    assert "vertical_snap" not in s.s and not (s.dir / "verticals-snap.png").exists()


def test_an_existing_session_is_not_changed(synthetic_ifc_project, monkeypatch):
    from bim2osm import board_server
    from bim2osm.board_server import Session, room_polygon
    from bim2osm.extract import Project

    stair, want = _setup(synthetic_ifc_project, monkeypatch)
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    (synthetic_ifc_project / "project.json").write_text(json.dumps({**cfg, "vertical_snap": False}))
    Session(Project.load(synthetic_ifc_project), stage="outline")  # a session made before D2 (no snap)
    (synthetic_ifc_project / "project.json").write_text(json.dumps(cfg))
    path = synthetic_ifc_project / "_work" / "B" / "board-outline" / "session.json"
    before = path.read_text()
    called, real = [], board_server.snap_start
    monkeypatch.setattr(board_server, "snap_start", lambda *a, **k: called.append(1))
    s = Session(Project.load(synthetic_ifc_project), stage="outline")
    assert not called and room_polygon(_stair(s)).equals(stair) and path.read_text() == before
    monkeypatch.setattr(board_server, "snap_start", real)
    again = Session(Project.load(synthetic_ifc_project), stage="outline", reset=True)  # --reset: a new session
    assert room_polygon(_stair(again)).equals(want)


# -- Codex review of D2 (2026-11-28): one repro each

def test_a_snap_that_would_make_two_verticals_overlap_is_undone():
    """Both west edges would go to the outline x = 0 (0.3 m² overlap). Undoing the smaller B is not enough (A at x = 0
    still covers B), so A's snap is undone and B keeps its own."""
    a, b = box(0.4, 2, 2, 4), box(0.1, 2.5, 0.3, 3.5)
    snapped, _ = snap_start(["N00"], {"N00": ENV}, {"N00": [("A", a), ("B", b)]}, {"N00": []})
    (_, qa), (_, qb) = snapped["N00"]["verticals"]
    assert qa.equals(a) and qb.equals(box(0, 2.5, 0.3, 3.5))
    assert snapped["N00"]["notes"] == ["not snapped: would overlap B", "1 edge to outline"]
    assert qa.intersection(qb).area == 0


def test_a_lift_in_its_stair_may_grow_inside_it():
    stair, lift = box(0.4, 0.4, 3.4, 4.4), box(0.8, 0.8, 1.4, 1.6)  # the lift 0.8 m from the facade: not to it
    walls = FACADE + PARTITIONS + [_wall("x", 1.4, 1.6, (0, 10)), _wall("y", 1.6, 1.8, (0, 20))]
    snapped, _ = snap_start(["N00"], {"N00": ENV}, {"N00": [("S", stair), ("L", lift)]}, {"N00": walls})
    (_, qs), (_, ql) = snapped["N00"]["verticals"]
    assert qs.equals(box(0, 0, 3.5, 4.5)) and ql.equals(box(0.8, 0.8, 1.5, 1.7))


def test_two_verticals_of_one_storey_never_join_one_stack():
    a, b = box(1, 1, 3, 3), box(1.05, 1, 3.05, 3)  # IoU 0.95 with each other, on two storeys
    walls = [_wall("x", 3.05, 3.25, (0, 10))]  # only B's east edge lies on a wall face
    levels = ["N00", "N01"]
    snapped, _ = snap_start(levels, {lv: ENV for lv in levels}, {lv: [("A", a), ("B", b)] for lv in levels},
                            {lv: walls for lv in levels})
    for lv in levels:
        (_, qa), (_, qb) = snapped[lv]["verticals"]
        assert qa.equals(a) and qb.equals(box(1.05, 1, 3.15, 3))  # A is not moved onto B, B not onto A


def test_a_vote_that_does_not_hold_on_every_storey_is_not_applied():
    """The outline starts at x = 0 on N00 and at x = 0.2 on N01: the vote (0, 0) would put N01's stair outside its
    outline, so each storey keeps its own snapped value and says so."""
    envs = {"N00": ENV, "N01": [[0.2, 0], [20, 0], [20, 10], [0.2, 10]]}
    raw = box(0.4, 0.4, 3.4, 4.4)
    levels = ["N00", "N01", "N02"]
    envs["N02"] = ENV
    snapped, _ = snap_start(levels, envs, {lv: [(f"S {lv}", raw)] for lv in levels}, {lv: [] for lv in levels})
    assert snapped["N00"]["verticals"][0][1].equals(box(0, 0, 3.4, 4.4))
    assert snapped["N02"]["verticals"][0][1].equals(box(0, 0, 3.4, 4.4))
    assert snapped["N01"]["verticals"][0][1].equals(box(0.2, 0, 3.4, 4.4))  # its own value, inside its outline
    assert "stack vote not applied" in snapped["N01"]["notes"][0] and "N01" in snapped["N01"]["notes"][0]


def test_a_plan_page_out_of_range_snaps_to_the_outline_only(synthetic_ifc_project, monkeypatch, capsys):
    from bim2osm import board_server
    from bim2osm.board_server import Session, room_polygon
    from bim2osm.extract import Project

    _setup(synthetic_ifc_project, monkeypatch)
    monkeypatch.setattr(board_server, "wall_faces_of", _page_out_of_range)
    s = Session(Project.load(synthetic_ifc_project), stage="outline")
    z = next(r for r in s.rooms["N00"] if r["fixed"])
    assert z["source"] == "vertical (phase 2 R-N00-01 Stair; 2 edges to outline)"
    assert room_polygon(z).area > 0
    assert "WARNING the walls of N00 cannot be read" in capsys.readouterr().out


def _page_out_of_range(project, level, base=None):
    raise IndexError("page 7 is not in document")
