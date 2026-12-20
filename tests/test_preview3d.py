"""The 3D preview of the editor (M20b): the same pieces as the compile, without compiling. Checked against the OSM of stage
C on the synthetic project and on the two real ones (areas per class and storey, number of pieces, small pieces)."""

import json
import shutil
from collections import defaultdict

import pytest
from conftest import case
from fixtures.synthetic_ifc import run_to_outlines, run_to_rooms
from shapely.geometry import Polygon, box

from bim2osm import preview3d


def _tally(rows):
    out = defaultdict(lambda: [0, 0.0])
    for key, area in rows:
        out[key][0] += 1
        out[key][1] += area
    return dict(out)


def _of_preview(r):
    z = [s[1] for s in r["stories"]]
    return _tally(((round(z[r["spaces"][f["space"]]["level"]], 1), f["type"], "Air" if f["air"] else f["bc"]), f["area"]) for f in r["surfaces"])


def _of_osm(osm):
    out = []
    for sp in osm.getSpaces():
        t = sp.transformation()
        zs = [v.z() for f in sp.surfaces() for v in t * f.vertices()]
        for f in sp.surfaces():
            c = f.construction()
            air = f.surfaceType() == "Wall" and c.is_initialized() and c.get().iddObjectType().valueName().endswith("AirBoundary")
            out.append(((round(min(zs), 1), f.surfaceType(), "Air" if air else f.outsideBoundaryCondition()), f.grossArea()))
    return _tally(out)


def _same(a, b):
    assert set(a) == set(b)
    for k in a:
        assert a[k][0] == b[k][0] and a[k][1] == pytest.approx(b[k][1], rel=1e-3, abs=0.01), (k, a[k], b[k])


@pytest.fixture
def rooms(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    p = Project.load(synthetic_ifc_project)
    return Session(p, reset=True, board_dir=tmp_path / "o", stage="outline"), Session(p, reset=True, board_dir=tmp_path / "r")


def test_the_pieces_are_those_of_the_compile(rooms, tmp_path):
    openstudio = pytest.importorskip("openstudio")
    from bim2osm.board_server import integrate
    from bim2osm.extract import Project
    from bim2osm.schema import build

    outline, s = rooms
    z = next(r for r in s.rooms["N01"] if not r["fixed"])
    ys = [p[1] for p in z["polygon"]]
    s.step("N01", [{"op": "split_path", "line": [[8.0, min(ys)], [8.0, max(ys)]]}], "two rooms over two")
    s.step("N00", [{"op": "notch_edge", "axis": "x", "c": 11.0, "lo": 5.0, "hi": 7.0, "to": 11.3}], "a jog: a small wall")
    r = preview3d.build(s.project, outline, s)
    assert r["kind"] == "rooms" and r["north"] == float(s.project.cfg.get("north_axis", 0.0)) and r["unassigned"] == 0
    for lv in s.levels:
        s.approve(lv, True)
    integrate(s, tmp_path / "copy")
    cfg = json.loads((tmp_path / "copy/project.json").read_text())
    build(Project(root=tmp_path / "copy", cfg={**cfg, "compile_step": "C4", "pdf": None, "context": None}))
    osm = openstudio.osversion.VersionTranslator().loadModel(openstudio.path(str(tmp_path / "copy/work/B/building.osm"))).get()
    _same(_of_preview(r), _of_osm(osm))
    assert len(r["spaces"]) == len(osm.getSpaces())


def test_closed_volumes_and_where_each_one_is_edited(rooms):
    outline, s = rooms
    for r, stage in ((preview3d.build(s.project, outline, s), "rooms"), (preview3d.build(s.project, outline), "outline")):
        for i, sp in enumerate(r["spaces"]):
            mine = [f for f in r["surfaces"] if f["space"] == i]
            floor = sum(f["area"] for f in mine if f["type"] == "Floor")
            assert floor == pytest.approx(sp["area"], abs=0.02) == sum(f["area"] for f in mine if f["type"] == "RoofCeiling")
            assert sp["stage"] == stage and sp["edit"] in s.levels and sp["height"] == 3.0
        z0 = {f["bc"] for f in r["surfaces"] if f["type"] == "Floor" and r["spaces"][f["space"]]["level"] == 0}
        assert z0 == {"Ground"}
        pairs = [f for f in r["surfaces"] if f["bc"] == "Surface"]
        assert len(pairs) % 2 == 0 and all(f["other"] is not None for f in pairs)
    assert preview3d.build(s.project, outline)["kind"] == "outlines"
    v = [sp for sp in r["spaces"] if sp["fixed"]]
    assert len(v) == 2 and {sp["stack"] for sp in v} == {0}


def test_heights_below_grade_and_air_walls():
    """A storey below grade, a plate with its own lower height beside a taller room, a lower room, an air wall."""
    levels = [{"name": "B", "height": 3.0, "polygon": box(0, 0, 10, 6), "extras": [], "rooms": [("B_R01", box(0, 0, 10, 6))]},
              {"name": "G", "height": 4.0, "polygon": box(0, 0, 10, 6), "extras": [("P", box(10, 0, 14, 6))], "extra_heights": {"P": 3.0},
               "room_heights": [((9.0, 3.0), 2.5)],
               "rooms": [("G_R01", box(0, 0, 4, 6)), ("G_R02", box(4, 0, 8, 6)), ("G_R03", box(8, 0, 10, 6))]}]
    spaces, z = preview3d.spaces_of(levels, "G")
    assert z == {"G": 0.0, "B": -3.0} and {s["id"]: round(s["z1"] - s["z0"], 2) for s in spaces} == {
        "B_R01": 3.0, "G_R01": 4.0, "G_R02": 4.0, "G_R03": 2.5, "G_P": 3.0}
    t = _tally(((spaces[f["space"]]["id"], f["type"], "Air" if f["air"] else f["bc"]), f["area"])
               for f in preview3d.surfaces(spaces, [["G_R01", "G_R02"]]))
    assert t["B_R01", "Wall", "Ground"][1] == pytest.approx(96) and t["B_R01", "RoofCeiling", "Surface"] == [3, pytest.approx(60)]
    assert t["G_R01", "Wall", "Air"] == [1, pytest.approx(24)] and t["G_R02", "Wall", "Air"][1] == pytest.approx(24)
    assert t["G_R02", "Wall", "Surface"][1] == pytest.approx(15) and t["G_R02", "Wall", "Outdoors"][1] == pytest.approx(32 + 9)  # above the low room
    assert t["G_R03", "RoofCeiling", "Outdoors"][1] == pytest.approx(12)
    assert t["G_P", "Floor", "Ground"][1] == pytest.approx(24) and t["G_P", "Wall", "Surface"][1] == pytest.approx(15)
    assert t["G_P", "Wall", "Outdoors"][1] == pytest.approx(4 * 3 * 2 + 6 * 3 + 3)  # and the strip above the low room
    assert t["G_R01", "Floor", "Surface"][1] == pytest.approx(24)


def test_small_pieces_have_the_thresholds_of_the_audit():
    assert preview3d.width([[0, 0, 0], [2, 0, 0], [2, 0.05, 0], [0, 0.05, 0]]) == pytest.approx(0.05)
    assert preview3d.width([[0, 0, 0], [0, 4, 0], [0, 4, 0.08], [0, 0, 0.08]]) == pytest.approx(0.08)
    spaces = [{"id": "a", "poly": box(0, 0, 4, 4), "z0": 0, "z1": 3, "level": 0}, {"id": "b", "poly": box(0.05, 0, 4, 4), "z0": 3, "z1": 6, "level": 1}]
    strips = [f for f in preview3d.surfaces(spaces) if f["type"] == "RoofCeiling" and f["space"] == 0 and f["bc"] == "Outdoors"]
    assert len(strips) == 1 and strips[0]["area"] == pytest.approx(0.2)


def test_unassigned_area_and_free_standing_rooms(rooms):
    outline, s = rooms
    s.step("N00", [{"op": "delete", "rooms": ["N00_R02"]}], "left unassigned")
    r = preview3d.build(s.project, outline, s)
    assert r["unassigned"] == 1 and [sp["name"] for sp in r["spaces"] if sp["void"]] == ["N00_V01"]
    ring = Polygon(box(0, 0, 10, 10).exterior, [box(4, 4, 6, 6).exterior])
    spaces = [{"id": "ring", "poly": ring, "z0": 0.0, "z1": 3.0, "level": 0}, {"id": "core", "poly": box(4, 4, 6, 6), "z0": 0.0, "z1": 3.0, "level": 0}]
    fs = preview3d.surfaces(spaces)
    slab = [f for f in fs if f["space"] == 0 and f["type"] == "Floor"]
    assert len(slab) == 1 and slab[0]["holes"] and slab[0]["area"] == pytest.approx(96)  # on the ground: whole, with its hole
    roof = [f for f in fs if f["space"] == 0 and f["type"] == "RoofCeiling"]
    assert len(roof) > 1 and sum(f["area"] for f in roof) == pytest.approx(96) and not any(f.get("holes") for f in roof)  # exposed: convex
    assert sum(f["area"] for f in fs if f["space"] == 0 and f["bc"] == "Surface") == pytest.approx(24)


@pytest.mark.realdata
@pytest.mark.parametrize("role", ["ifc-housing", "ifc-office"])
def test_real_projects_against_the_delivered_model(tmp_path, role):
    openstudio = pytest.importorskip("openstudio")
    from bim2osm.board_server import Session
    from bim2osm.deliver import osm_name
    from bim2osm.extract import Project

    root = case(role)
    p, ss = Project.load(root), {}
    osm = root / "F3-model/3.1-compile-deliver" / f"{osm_name(p)}.osm"
    if not osm.exists():
        pytest.skip(f"case '{role}': {osm} not present")
    for stage, d in (("outline", "board-outline"), ("rooms", "board")):
        (tmp_path / stage).mkdir()
        shutil.copy2(p.work / "B" / d / "session.json", tmp_path / stage / "session.json")
        ss[stage] = Session(p, board_dir=tmp_path / stage, stage=stage)
    r = preview3d.build(p, ss["outline"], ss["rooms"])
    a, b = _of_preview(r), _of_osm(openstudio.osversion.VersionTranslator().loadModel(openstudio.path(str(osm))).get())
    moved = [k for k in b if k[0] < 0 and k[1:] == ("Wall", "Outdoors")]  # exposed by its openings in F2.3 (ifc_openings.expose_below_grade)
    for k in moved:
        n, area = b.pop(k)
        b[k[0], "Wall", "Ground"][0] += n
        b[k[0], "Wall", "Ground"][1] += area
    _same(a, b)
    audit = json.loads((p.work / "compile/_work/B/audit.json").read_text())
    assert r["small"] == len(next(c for c in audit["checks"] if c["id"] == "G7")["items"])


def test_the_board_computes_it_on_demand_off_the_path_of_the_edits(synthetic_ifc_project):
    import threading
    import time

    from test_board_stages import _board, _close, _move_top

    run_to_outlines(synthetic_ifc_project)
    board = _board(synthetic_ifc_project)

    def ready():
        for _ in range(200):
            p = board.preview()
            if p["state"] != "computing":
                return p
            time.sleep(0.05)
        raise AssertionError("not ready")
    with pytest.raises(ValueError):
        board.preview_page()
    first = ready()
    assert first["state"] == "ready" and board._preview["data"]["kind"] == "outlines"
    assert board.preview()["key"] == first["key"]  # nothing changed: the same one
    _move_top(board.outline, "N01")
    assert ready()["key"] != first["key"]
    _close(board)
    assert ready()["state"] == "ready" and board._preview["data"]["kind"] == "rooms"
    page = board.preview_page()
    assert "Verification only" in page and "{{" not in page.split("<script")[0] and 'src="/static/three.js"' in page
    assert "http://" not in page.replace("http://www.w3.org", "") and "https://" not in page
    # an edit made while it is computed is not in it, and does not wait for it
    gate = threading.Event()
    real = preview3d.levels_of

    def slow(*a):
        gate.wait(20)
        return real(*a)
    preview3d.levels_of = slow
    try:
        board.rooms.step("N00", [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "x")
        assert board.preview()["state"] == "computing"
        n = len(board.rooms.rooms["N00"])
        board.rooms.undo()
        assert len(board.rooms.rooms["N00"]) == n + 1
        gate.set()
    finally:
        preview3d.levels_of = real
    time.sleep(0.5)
    assert ready()["state"] == "ready" and len(board._preview["data"]["spaces"]) == 5


def test_engine_and_three_travel_with_the_package():
    from bim2osm import viewer3d

    js = viewer3d.three_js()
    assert "MIT License" in js and "const OrbitControls=" in js and len(js) > 600_000
    for f in ("core.js", "engine.js", "base.css", "preview.html", "preview.css", "preview_model.js", "preview_ui.js", "three-r160/LICENSE"):
        assert (viewer3d.HERE / f).is_file()
