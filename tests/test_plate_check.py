"""The editor check against the own plates of a storey (programme stage 1; M6): a line of an
attached car park 3 cm from a room line of its storey reached the audit as a small surface (G7) and "Check" never
said it. F2.2 compares each own plate's frozen outline with the rooms of its storey; F2.1 a plate tab with its storey."""

import json

import pytest
from fixtures.synthetic_ifc import run_to_rooms

PLATE_EAST = 7.0  # the plate is the N00 outline west of x = 7 (building x 4 + the 3 m frame shift of the fixture)


def _with_plate(root, box):
    """The format 1 synthetic project with an own plate P of N00 (the N00 outline inside `box`), up to the rooms proposal."""
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(layout=1, plates={"N00": [{"name": "P", "box": box, "height": 3.0}]})
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    run_to_rooms(root)
    return root


@pytest.fixture
def plated(synthetic_ifc_project):
    """N00 carries an own plate P: its outline west of x = 7."""
    return _with_plate(synthetic_ifc_project, [-100, -100, PLATE_EAST, 100])


def _session(root, tmp_path, stage, name="s"):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    return Session(Project.load(root), reset=True, board_dir=tmp_path / f"{stage}-{name}", stage=stage)


def _plate_items(s, lv):
    return [i for i in s.precheck(lv) if i["kind"] == "strip" and i["values"].get("side") == "plate"]


def _split_at(s, x):
    """A room line of N00 at x, parallel to the east edge of the plate."""
    z = next(r for r in s.rooms["N00"] if not r["fixed"] and min(p[0] for p in r["polygon"]) <= x <= max(p[0] for p in r["polygon"]))
    ys = [p[1] for p in z["polygon"]]
    s.step("N00", [{"op": "split_path", "line": [[x, min(ys)], [x, max(ys)]]}], "test")


def test_rooms_check_lists_a_room_line_near_an_own_plate(plated, tmp_path):
    s = _session(plated, tmp_path, "rooms", "cm")
    assert s.plates0["N00-P"]["level"] == "N00" and "N00-P" not in s.levels  # a plate has no rooms tab in F2.2
    assert not _plate_items(s, "N00")  # the line where the plate is cut out of N00 is shared: not listed
    _split_at(s, PLATE_EAST + 0.03)
    it = _plate_items(s, "N00")
    assert len(it) == 1 and it[0]["severity"] == "warn" and it[0]["text"] == "strip_cm", it
    v = it[0]["values"]
    assert v["other"] == "N00-P" and v["cm"] == "3.0" and v["o2"] == "@outline" and v["axis"] == "x"
    assert it[0]["at"][0] == pytest.approx(PLATE_EAST + 0.03, abs=1e-3)
    assert "3.0 cm with N00-P (own plate)" in it[0]["en"]
    assert it[0]["key"] == next(i["key"] for i in _plate_items(s, "N00"))  # stable: an accepted one is matched by key
    assert not _plate_items(s, "N01")  # the plate belongs to N00 only

    s = _session(plated, tmp_path, "rooms", "mm")
    _split_at(s, PLATE_EAST + 0.005)
    it = _plate_items(s, "N00")
    assert len(it) == 1 and it[0]["severity"] == "error" and it[0]["text"] == "strip_mm" and it[0]["values"]["mm"] == "5"

    s = _session(plated, tmp_path, "rooms", "far")
    _split_at(s, PLATE_EAST + 0.20)
    assert not _plate_items(s, "N00")


def test_outline_check_lists_a_strip_between_a_plate_tab_and_its_storey(plated, tmp_path):
    s = _session(plated, tmp_path, "outline")
    assert "N00-P" in s.levels
    assert not _plate_items(s, "N00") and not _plate_items(s, "N00-P")
    env = s.envs["N00-P"]
    ys = [p[1] for p in env]
    s.step("N00-P", [{"op": "move_envelope_edge", "at": [PLATE_EAST, (min(ys) + max(ys)) / 2], "axis": "x",
                      "to": PLATE_EAST - 0.05}], "test")
    for lv in ("N00", "N00-P"):
        it = _plate_items(s, lv)
        assert len(it) == 1 and it[0]["text"] == "strip_cm" and it[0]["values"]["cm"] == "5.0", (lv, it)


def test_rooms_check_lists_a_jog_where_a_room_line_meets_the_plate_end_to_end(synthetic_ifc_project, tmp_path):
    """The real case: the plate's north edge (y = 8) and a room line of the storey (y = 8.03) meet end to end on the wall
    they share (x = 7): the two volumes cut that wall 3 cm apart, a small wall surface."""
    root = _with_plate(synthetic_ifc_project, [-100, -100, PLATE_EAST, 8.0])
    s = _session(root, tmp_path, "rooms")
    assert not _plate_items(s, "N00")
    s.step("N00", [{"op": "split_path", "line": [[PLATE_EAST, 8.0], [PLATE_EAST, 13.0]]}], "test")  # the room over the plate apart
    z = next(r for r in s.rooms["N00"] if not r["fixed"] and min(p[0] for p in r["polygon"]) == pytest.approx(PLATE_EAST))
    s.step("N00", [{"op": "split_path", "line": [[PLATE_EAST, 8.03], [max(p[0] for p in z["polygon"]), 8.03]]}], "test")
    it = _plate_items(s, "N00")
    assert len(it) == 1 and it[0]["severity"] == "warn" and it[0]["text"] == "plate_jog", it
    assert it[0]["values"]["cm"] == "3.0" and it[0]["at"] == [pytest.approx(PLATE_EAST), pytest.approx(8.03)]
    assert "end to end or along less than 0.3 m" in it[0]["en"]


def test_rooms_stage_moves_a_free_edge_of_an_own_plate_to_the_line_of_the_rooms(plated, tmp_path):
    """The volume apart is shown with the rooms and its free edges move up to 35 cm; the integrated copy carries it."""
    from bim2osm.board_server import integrate

    s = _session(plated, tmp_path, "rooms")
    ring = next(q for lv in s.state()["levels"] if lv["name"] == "N00" for q in lv["plates"])["polygon"]
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    x, y, rooms = (min(xs) + max(xs)) / 2, min(ys), json.dumps(s.rooms)
    move = lambda at, axis, to: s.step("N00", [{"op": "move_plate_edge", "plate": "N00-P", "at": at, "axis": axis, "to": to}], "test")
    with pytest.raises(ValueError):
        move([x, y], "y", y + 0.5)  # a larger change belongs to phase 3
    with pytest.raises(ValueError):
        move([PLATE_EAST, (min(ys) + max(ys)) / 2], "x", PLATE_EAST - 0.1)  # the wall it shares with the storey
    move([x, y], "y", round(y + 0.12, 3))
    assert min(p[1] for p in s.plates["N00-P"]) == pytest.approx(y + 0.12) and json.dumps(s.rooms) == rooms
    s.undo()
    assert min(p[1] for p in s.plates["N00-P"]) == pytest.approx(y)
    s.redo()
    again = type(s)(s.project, board_dir=s.dir)  # read from disk
    assert again.plates == s.plates
    for lv in s.levels:
        s.approve(lv, True, [i["key"] for i in s.precheck(lv)])
    integrate(s, tmp_path / "copy")
    env = next((tmp_path / "copy").rglob("N00-P-envelope.json"))
    assert min(p[1] for p in json.loads(env.read_text())["polygon"]) == pytest.approx(y + 0.12)


def test_phase3_page_compares_each_volume_apart_with_the_ifc_object_that_marks_it(plated, tmp_path):
    """A volume apart and the IFC object outside the programme with its footprint (a garage volume): the same, or a warning."""
    from bim2osm import outline_page
    from bim2osm.extract import Project
    from bim2osm.layout import plans_of, work_dir

    s = _session(plated, tmp_path, "outline")
    project = Project.load(plated)
    g = outline_page.read(project, s)
    f = plans_of(work_dir(project.root)) / "ifcplan" / "spaces.json"
    spaces = json.loads(f.read_text())
    assert outline_page._ifc_volumes(project, g) == []  # the IFC marks no volume: nothing is said
    ring = [list(p) for p in s.envs["N00-P"]]

    def mark(poly):
        f.write_text(json.dumps(spaces + [{"name": "G", "object_type": "VOLUME / GARAGE:x", "kind": "excluded", "polygon": poly}]))
        return outline_page._ifc_volumes(project, outline_page.read(project, s))

    (_, name, iou), = mark(ring)
    assert name == "VOLUME / GARAGE" and iou == pytest.approx(1.0)
    xs = [p[0] for p in ring]
    (_, name, iou), = mark([[x + (max(xs) - min(xs)) / 2, y] for x, y in ring])  # half of it elsewhere
    assert iou < outline_page.IFC_VOLUME_IOU
