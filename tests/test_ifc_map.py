"""Map between the IFC and the delivered OSM (bim2osm.ifc_map): final opening names, mapping.csv and both directions."""

import csv
import json
from pathlib import Path

import numpy as np
import pytest

openstudio = pytest.importorskip("openstudio")

from bim2osm import envelope_check as ec
from bim2osm import ifc_map


def _p(*points):
    return openstudio.Point3dVector([openstudio.Point3d(*p) for p in points])


def _box(m, x0, y0, x1, y1, h=3.0):
    sp = openstudio.model.Space.fromFloorPrint(_p((x0, y0, 0), (x0, y1, 0), (x1, y1, 0), (x1, y0, 0)), h, m).get()
    for s in sp.surfaces():
        s.setOutsideBoundaryCondition("Ground" if s.surfaceType() == "Floor" else "Outdoors")
    return sp


def _wall_at(m, axis, value):
    return next(s for s in m.getSurfaces() if s.surfaceType() == "Wall"
                and all(abs((s.space().get().transformation() * v).__getattribute__(axis)() - value) < 1e-6 for v in s.vertices()))


def _solid(eid, cls, lo, hi, external=True, glass=False, parent=None, guid=None):
    """An inventory element that is an axis-aligned box."""
    c = np.array([[x, y, z] for z in (lo[2], hi[2]) for y in (lo[1], hi[1]) for x in (lo[0], hi[0])], np.float32)
    quads = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)]
    faces = np.array([t for a, b, d, e in quads for t in ((a, b, d), (a, d, e))], np.int32)
    return {"id": eid, "guid": guid or f"guid-{eid:017d}", "cls": cls, "name": f"{cls}:{eid}", "type": f"T{eid}",
            "parent": f"CW:{parent}" if parent else "", "parent_id": parent, "parent_guid": f"guid-{parent:017d}" if parent else "",
            "storey": "L0", "external": external, "materials": ["glass"] if glass else [], "glass": glass,
            "source": "a.ifc", "pts": c, "faces": faces}


def _project(tmp_path, **cfg):
    from bim2osm.extract import Project

    root = tmp_path / "p"
    (root / "work" / "B").mkdir(parents=True, exist_ok=True)
    (root / "project.json").write_text(json.dumps({"north_axis": 0.0, "levels": [], **cfg}))
    return Project.load(root)


def _rename(m, suffix="final"):  # what the naming step does: every subsurface gets another name, handles stay
    for s in m.getSubSurfaces():
        s.setName(f"{s.surface().get().nameString()}_{suffix}_{s.subSurfaceType()}")


def _placed(m):
    return {str(s.handle()): s.nameString() for s in m.getSubSurfaces()}


def test_inventory_pieces_and_merges_get_final_names_and_shares(tmp_path, monkeypatch):
    """Two panels joined in one window, one curtain wall across two spaces, a door; names changed afterwards."""
    m = openstudio.model.Model()
    _box(m, 0, 0, 6, 5)
    _box(m, 6, 0, 10, 5)
    els = [_solid(1, "IfcWindow", (0.5, 0.0, 1.0), (1.5, 0.2, 2.0), glass=True),
           _solid(2, "IfcWindow", (1.5, 0.0, 1.0), (2.5, 0.2, 2.0), glass=True),
           _solid(3, "IfcDoor", (3.0, 0.0, 0.0), (4.0, 0.2, 2.1)),
           _solid(4, "IfcPlate", (4.5, 0.0, 1.0), (6.0, 0.2, 2.0), glass=True, parent=90),
           _solid(5, "IfcPlate", (6.0, 0.0, 1.0), (7.5, 0.2, 2.0), glass=True, parent=90)]
    monkeypatch.setattr(ec, "inventory", lambda project, refresh=False, cached_only=False: els)
    project = _project(tmp_path, ifc_openings={"method": "inventory"})
    b = project.work / "B"
    (b / "openings-source.json").write_text('{"records": []}')  # of an earlier compile with the other method
    ec.place(project, m, b)
    placed = _placed(m)
    _rename(m)
    ifc_map.final_names(m, b, placed)

    with (b / "openings-source.csv").open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert {n for r in rows for n in r["osm_subsurfaces"].split(";") if n} == set(placed.values())  # unchanged column
    final = [n for r in rows for n in r[ifc_map.FINAL].split(";") if n]
    assert sorted(final) == sorted(s.nameString() for s in m.getSubSurfaces()) and all(r["ifc_guid"] for r in rows)
    data = json.loads((b / "openings-source.json").read_text())  # both files tell the same model
    assert [r[ifc_map.FINAL] for r in data["records"]] == [r[ifc_map.FINAL].split(";") for r in rows]

    table, summary = ifc_map.rows(project, m)
    assert summary["objects"]["SubSurface"] == {"objects": 4, "with_guid": 4}
    subs = [r for r in table if r["osm_object"] == "SubSurface"]
    joined = [r for r in subs if r["ifc_id"] in (1, 2)]
    assert len({r["osm_name"] for r in joined}) == 1 and sum(r["share"] for r in joined) == pytest.approx(1.0, abs=0.01)
    assert all(r["how"] == "placed from 2 joined IFC elements" for r in joined)
    whole = [r for r in subs if r["ifc_id"] == 90]  # the curtain wall of the panels, on both spaces
    assert len({r["osm_name"] for r in whole}) == 2 and {r["ifc_class"] for r in whole} == {"IfcCurtainWall"}
    assert next(r for r in subs if r["ifc_id"] == 3)["surface_type"] == "Door"


def test_one_element_on_two_walls_hand_edit_and_removed_piece(tmp_path):
    """Method of one rectangle per element: two pieces, one removed by hand, one window added by hand."""
    m = openstudio.model.Model()
    _box(m, 0, 0, 6, 5)
    _box(m, 6, 0, 10, 5)
    from bim2osm.ifc_openings import _add_wall, _wall_segments

    rec = {"ifc_id": 7, "ifc_guid": "guid-7", "ifc_class": "IfcWindow", "ifc_type": "W", "source_file": "a.ifc", "name": "W:7",
           "host": "wall", "subsurface_type": "FixedWindow", "status": "compiled", "bounds_xy_m": [5, -0.1, 7, 0.1],
           "z_min_m": 1.0, "z_max_m": 2.0, "source_geometry": "IfcWindow"}
    rec["osm_subsurfaces"] = _add_wall(m, rec, _wall_segments(m), {})
    lost = {**rec, "ifc_id": 8, "ifc_guid": "guid-8", "status": "unresolved", "osm_subsurfaces": [], "why": "no host"}
    assert len(rec["osm_subsurfaces"]) == 2
    project = _project(tmp_path)
    b = project.work / "B"
    (b / "openings-source.json").write_text(json.dumps({"records": [rec, lost]}))
    with (b / "openings-source.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, ["ifc_id", "ifc_guid", "host", "subsurface_type", "status", "osm_subsurfaces", "why", "name"],
                           extrasaction="ignore")
        w.writeheader()
        w.writerows([{**r, "osm_subsurfaces": ";".join(r["osm_subsurfaces"])} for r in (rec, lost)])
    placed = _placed(m)
    _rename(m)
    gone, kept = sorted(m.getSubSurfaces(), key=lambda s: placed[str(s.handle())])
    gone.remove()
    hand = openstudio.model.SubSurface(_p((0, 1, 2), (0, 1, 1), (0, 2, 1), (0, 2, 2)), m)
    hand.setSurface(_wall_at(m, "x", 0.0))
    hand.setName("X_hand_1")
    ifc_map.final_names(m, b, placed)

    with (b / "openings-source.csv").open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["osm_subsurfaces"] == "IFC-7-1;IFC-7-2" and rows[0][ifc_map.FINAL] == f";{kept.nameString()}"
    assert rows[1][ifc_map.FINAL] == "" and rows[2]["status"] == "hand edit" and rows[2][ifc_map.FINAL] == "X_hand_1"
    links, why = ifc_map.opening_links(m, b, {})
    assert [x["meta"]["ifc_guid"] for x in links[kept.nameString()]] == ["guid-7"] and links[kept.nameString()][0]["share"] == 1.0
    assert "X_hand_1" not in links and why["X_hand_1"] == ifc_map.REASONS["opening_hand"]


def test_one_element_under_two_rules_keeps_both_names():
    from bim2osm.ifc_openings import _add_wall, _wall_segments

    m = openstudio.model.Model()
    _box(m, 0, 0, 6, 5)
    rec = {"ifc_id": 7, "host": "wall", "subsurface_type": "FixedWindow", "bounds_xy_m": [1, -0.1, 2, 0.1], "z_min_m": 1.0, "z_max_m": 2.0}
    names = _add_wall(m, rec, _wall_segments(m), {}) + _add_wall(m, {**rec, "bounds_xy_m": [3, -0.1, 4, 0.1]}, _wall_segments(m), {})
    assert sorted(names) == sorted(s.nameString() for s in m.getSubSurfaces()) and len(set(names)) == 2


def test_surfaces_take_the_body_that_lies_on_them():
    m = openstudio.model.Model()
    a, b = _box(m, 0, 0, 6, 5), _box(m, 6, 0, 10, 5)
    a.matchSurfaces(b)
    els = [_solid(1, "IfcWall", (0, 0, 0), (10, 0.3, 3)),                       # south facade, both rooms
           _solid(2, "IfcWall", (5.9, 0.3, 0), (6.1, 5, 3), external=False),    # between the rooms; ends on the facade
           _solid(3, "IfcWall", (0, 0.32, 0), (6, 0.5, 3), external=False),     # an inner lining behind the facade
           _solid(4, "IfcWall", (0, 4.5, 0), (10, 4.9, 3)),                     # north facade drawn 0.10 m inside
           _solid(5, "IfcSlab", (0, 0, -0.3), (10, 5, 0.0)),
           _solid(6, "IfcWall", (-0.1, 0, 0), (0.1, 5, 3), external=False),     # on the west facade, but not exterior
           _solid(7, "IfcWall", (9.0, -2, 0), (10.0, 5, 3), external=True),     # too thick to be the east wall
           _solid(8, "IfcPlate", (0, -0.02, 0), (6, 0.0, 3), parent=80)]        # a screen that is a shade of the model
    parents = {("a.ifc", 80): {"ifc_guid": "screen"}}
    got = ifc_map.surface_links(m, els, parents, {"screen"})
    ids = lambda s: [x["meta"]["ifc_id"] for x in got[s.nameString()]]
    south = [s for s in m.getSurfaces() if s.surfaceType() == "Wall" and s.outsideBoundaryCondition() == "Outdoors"
             and abs(s.outwardNormal().y() + 1) < 1e-6]
    assert len(south) == 2 and all(ids(s) == [1] for s in south)
    north = [s for s in m.getSurfaces() if s.surfaceType() == "Wall" and abs(s.outwardNormal().y() - 1) < 1e-6]
    assert all(ids(s) == [4] and got[s.nameString()][0]["note"] == "0.10 m from the surface" for s in north)
    assert ids(_wall_at(m, "x", 0.0)) == [] and ids(_wall_at(m, "x", 10.0)) == []
    inner = [s for s in m.getSurfaces() if s.outsideBoundaryCondition() == "Surface"]
    assert len(inner) == 2 and all(ids(s) == [2] for s in inner)
    assert all(ids(s) == [5] and got[s.nameString()][0]["share"] == 1.0 for s in m.getSurfaces() if s.surfaceType() == "Floor")
    assert all(ids(s) == [] for s in m.getSurfaces() if s.surfaceType() == "RoofCeiling")  # nothing there: no guess


def test_the_parts_of_a_curtain_wall_are_one_element_and_its_guid_is_found(tmp_path):
    m = openstudio.model.Model()
    _box(m, 0, 0, 6, 5)
    els = [_solid(i, "IfcPlate", (2 * i - 2, 0.0, 0), (2 * i, 0.05, 3), parent=80) for i in (1, 2, 3)]
    for e in els:
        del e["parent_guid"]  # an inventory cached before it held the curtain wall's GUID
    project = _project(tmp_path, ifcplan={"ifc": "a.ifc"})
    (project.root / "a.ifc").write_text("#8=IFCWALL('0000000000000000000000',$);\n#80= IFCCURTAINWALL('cw_$AAAAAAAAAAAAAAAAAA',$);\n")
    parents = ifc_map._Parents(project, els).by_id
    links = ifc_map.surface_links(m, els, parents, set())[_wall_at(m, "y", 0.0).nameString()]
    assert [(x["meta"]["ifc_guid"], x["meta"]["ifc_class"], x["share"], x["note"]) for x in links] == \
        [("cw_$AAAAAAAAAAAAAAAAAA", "IfcCurtainWall", 1.0, "3 parts")]


def test_shades_groups_and_hand_shades(tmp_path):
    from bim2osm.ifc_openings import add_building_shading

    m = openstudio.model.Model()
    _box(m, 0, 0, 6, 5)
    el = lambda i, parts=(): {"ifc_id": i, "ifc_guid": f"g{i}", "ifc_class": "IfcMember", "ifc_name": f"M{i}", "ifc_type": "T",
                              "source_file": "a.ifc", "parts": list(parts)}
    ring = lambda y: [(0, y, 3), (0, y, 0), (2, y, 0), (2, y, 3)]
    recs = [{"name": "dev", "ifc_id": 1, "kind": "screen", "transmittance": 0.0, "polygons": [ring(-1)], "elements": [el(1), el(2)]},
            {"name": "cw", "ifc_id": 3, "kind": "screen", "transmittance": 0.5, "polygons": [ring(-2)], "elements": [el(3, ["p1", "p2"])]},
            {"name": "cw", "ifc_id": 3, "kind": "screen", "transmittance": 0.2, "polygons": [ring(-3)], "elements": [el(3)]}]
    add_building_shading(m, recs)
    hand = openstudio.model.ShadingSurface(_p(*ring(-4)), m)
    g = openstudio.model.ShadingSurfaceGroup(m)
    g.setName("Hand-edited shading")
    hand.setShadingSurfaceGroup(g)
    hand.setName("Hand shade 1")
    project = _project(tmp_path)
    b = project.work / "B"
    (b / "shading-source.json").write_text(json.dumps([{k: r[k] for k in ("name", "ifc_id", "kind", "elements", "osm_shades")} for r in recs]))
    links, why = ifc_map.shade_links(m, b)
    assert sorted(links) == sorted(s.nameString() for s in m.getShadingSurfaces() if s.nameString() != "Hand shade 1")
    assert sorted(len(v) for v in links.values()) == [1, 1, 2] and why == {"Hand shade 1": ifc_map.REASONS["shade_hand"]}
    assert sum("2 parts" in x["note"] for v in links.values() for x in v) == 2  # both bands of the screen
    ifc_map.write(project, _saved(m, b))
    both = ifc_map.load(project)
    assert {r["osm_name"] for r in both.ifc("p1")} == {r["osm_name"] for r in both.ifc("g3")} and len(both.ifc("g3")) == 2
    assert both.reason("Hand shade 1") == ifc_map.REASONS["shade_hand"] and both.osm("Hand shade 1") == []


def _saved(m, b: Path) -> Path:
    m.save(str(b / "building.osm"), True)
    return b / "building.osm"


def test_project_without_ifc_and_project_delivered_before_the_file(tmp_path):
    m = openstudio.model.Model()
    _box(m, 0, 0, 6, 5)
    w = openstudio.model.SubSurface(_p((1, 0, 2), (1, 0, 1), (2, 0, 1), (2, 0, 2)), m)
    w.setSurface(_wall_at(m, "y", 0.0))
    w.setName("Window")
    project = _project(tmp_path)
    assert not ifc_map.load(project).available and ifc_map.load(project).osm("Window") == []  # no file: empty, no error
    r = ifc_map.write(project, _saved(m, project.work / "B"))
    assert all(v["with_guid"] == 0 for v in r["objects"].values()) and r["rows"] == 1 + 6 + 1
    reasons = ifc_map.load(project)
    assert reasons.reason("Window") == ifc_map.REASONS["opening"] and ifc_map.REASONS["no_ifc"] in r["without_origin"]
    # a compile made before the origin was recorded: its openings-source has no final names
    b = project.work / "B"
    (b / "openings-source.json").write_text(json.dumps({"records": [{"ifc_guid": "g", "ifc_id": 1, "status": "compiled", "osm_subsurfaces": ["IFC-1-1"]}]}))
    ifc_map.write(project)
    assert ifc_map.load(project).reason("Window") == ifc_map.REASONS["opening_old"]


def test_chain_from_the_ifc_to_the_delivery(synthetic_ifc_project, tmp_path, monkeypatch):
    """ifcplan -> rooms -> C6 -> deliver: the file, its sheet and manifest line; without and with a cached inventory."""
    from fixtures.synthetic_ifc import run_to_rooms
    from openpyxl import load_workbook

    from bim2osm import deliver
    from bim2osm.extract import Project
    from bim2osm.schema import build

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    root = synthetic_ifc_project
    run_to_rooms(root)
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(compile_step="C6")
    cfg["ifc_openings"]["method"] = "rules"  # the inventory method would build the inventory in the compile
    (root / "project.json").write_text(json.dumps(cfg))
    build(Project.load(root))
    b = root / "work" / "B"
    (b / "audit.json").write_text(json.dumps({"approved": True, "checks": []}))
    before = (b / "building.osm").read_bytes()
    r = deliver.build(Project.load(root))["mapping"]  # nothing cached: surfaces say so, the rest is there
    assert r["objects"]["SubSurface"] == {"objects": 1, "with_guid": 1} and r["objects"]["Surface"]["with_guid"] == 0
    assert r["objects"]["Space"] == {"objects": 5, "with_guid": 5} and ifc_map.REASONS["no_inventory"] in r["without_origin"]
    assert not (tmp_path / "home").exists()  # the inventory is never built here

    ec.inventory(Project.load(root))  # what envelope-check does
    r = deliver.build(Project.load(root))["mapping"]
    assert r["surfaces"]["Wall Outdoors"]["with_guid"] == r["surfaces"]["Wall Outdoors"]["surfaces"]
    assert r["surfaces"]["Wall Outdoors"]["explained_m2"] == pytest.approx(r["surfaces"]["Wall Outdoors"]["net_m2"], rel=0.05)
    assert r["surfaces"]["Floor Ground"]["with_guid"] == 0  # the synthetic IFC has no slabs: reason, not a guess
    assert (b / "building.osm").read_bytes() == before == (root / "delivery" / "synthetic-ifc.osm").read_bytes()
    man = json.loads((root / "delivery" / "manifest.json").read_text())
    assert "mapping.csv" in man["files"]
    ws = load_workbook(root / "delivery" / "synthetic-ifc-model.xlsx")["mapping"]
    assert [c.value for c in ws[1]] == ifc_map.COLUMNS and ws.max_row == r["rows"] + 1
    # the thermal register (M19): its files, its sheet (GUIDs as text) and manifest lines; the OSM untouched (above)
    from bim2osm import thermal_register

    assert {"thermal-register.csv", "thermal-register.json"} <= set(man["files"])
    assert (root / "delivery" / "thermal-register.csv").read_bytes() == (b / "thermal-register.csv").read_bytes()
    ws = load_workbook(root / "delivery" / "synthetic-ifc-model.xlsx")["thermal register"]
    head = [c.value for c in ws[1]]
    assert head == thermal_register.COLUMNS and ws.max_row == 3  # window (occurrence) and exterior walls (type)
    got = {row[head.index("ifc_class")]: row for row in ws.iter_rows(min_row=2, values_only=True)}
    assert got["IfcWindow"][head.index("value")] == 1.1 and isinstance(got["IfcWindow"][head.index("guids")], str)
    assert got["IfcWall"][head.index("possible_template")] == "yes"
    (b / "thermal-register.csv").unlink()  # a register that cannot be written never stops the delivery
    (b / "thermal-register.csv").mkdir()
    r = deliver.build(Project.load(root))
    assert "not written" in r["thermal"]["error"]
    assert "thermal-register.csv" not in json.loads((root / "delivery" / "manifest.json").read_text())["files"]
    (b / "thermal-register.csv").rmdir()

    import ifcopenshell

    f = ifcopenshell.open(root / "inputs" / "ifc" / "model.ifc")
    win = f.by_type("IfcWindow")[0]
    both = ifc_map.load(Project.load(root))
    (row,) = both.ifc(win.GlobalId)
    assert row["osm_object"] == "SubSurface" and row["osm_name"].endswith("_FixedWindow_1") and float(row["share"]) == 1.0
    osm = openstudio.model.Model.load(openstudio.path(str(b / "building.osm"))).get()
    sub = osm.getSubSurfaces()[0]
    assert [x["ifc_guid"] for x in both.osm(sub.nameString())] == [win.GlobalId]
    handle = str(sub.handle())
    sub.setName("renamed by hand in SketchUp")  # the name is no longer in the file; the handle is
    assert both.osm(sub.nameString()) == [] and both.osm(sub.nameString(), handle)[0]["ifc_guid"] == win.GlobalId
    office = next(x for x in f.by_type("IfcSpace") if x.Name == "01")
    assert [x["osm_object"] for x in both.ifc(office.GlobalId)] == ["Space"]
    import ifcopenshell.util.element as ue

    for x in both.rows:  # an interior IFC wall is never on an exterior surface; an exterior one between rooms is said
        if x["osm_object"] == "Surface" and x["ifc_guid"]:
            external = any(p.get("IsExternal") for p in ue.get_psets(f.by_guid(x["ifc_guid"])).values())
            assert external == (x["boundary"] != "Surface" or "flagged IsExternal" in x["note"]), x


def test_a_room_inside_a_larger_one_is_not_both(tmp_path):
    """spaces.json has outlines without holes: the room in the hole takes its own IfcSpace only; a room cut in two
    by the modeller says so on both parts."""
    m = openstudio.model.Model()
    for n, (x0, x1) in {"big-a": (0, 3), "small": (3, 5), "big-b": (5, 8)}.items():
        _box(m, x0, 0, x1, 4).setName(n)
    _box(m, 20, 0, 24, 4).setName("drawn")
    project = _project(tmp_path, ifcplan={"ifc": "a.ifc"})
    (project.work / "A" / "ifcplan").mkdir(parents=True)
    sq = lambda x0, x1: [[x0, 0], [x1, 0], [x1, 4], [x0, 4]]
    (project.work / "A" / "ifcplan" / "spaces.json").write_text(json.dumps([
        {"guid": "G", "name": "1", "long_name": "HALL", "kind": "room", "level": "N00", "polygon": sq(0, 8)},
        {"guid": "S", "name": "2", "long_name": "STORE", "kind": "room", "level": "N00", "polygon": sq(3, 5)}]))
    (project.work / "B" / "levels.json").write_text(json.dumps(
        {"names": [{"space": n, "level": "N00"} for n in ("big-a", "small", "big-b", "drawn")]}))
    got = ifc_map.space_links(project, m)
    assert [x["meta"]["ifc_guid"] for x in got["small"]] == ["S"] and got["drawn"] == []
    assert [x["meta"]["ifc_guid"] for x in got["big-a"]] == ["G"] and "also in big-b" in got["big-a"][0]["note"]


def test_chain_with_the_default_method(synthetic_ifc_project, tmp_path, monkeypatch):
    """ifcplan -> rooms -> C6 with the default method (inventory, no ``method`` key) -> deliver: the compile reads the
    inventory, so mapping.csv links the window and the exterior walls at once, and the viewer is written."""
    from fixtures.synthetic_ifc import run_to_rooms

    from bim2osm import deliver
    from bim2osm.extract import Project
    from bim2osm.schema import build

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    root = synthetic_ifc_project
    run_to_rooms(root)
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(compile_step="C6")
    assert "method" not in cfg["ifc_openings"]
    (root / "project.json").write_text(json.dumps(cfg))
    build(Project.load(root))
    b = root / "work" / "B"
    assert json.loads((b / "openings-source.json").read_text())["method"] == "inventory"
    (b / "audit.json").write_text(json.dumps({"approved": True, "checks": []}))
    before = (b / "building.osm").read_bytes()
    got = deliver.build(Project.load(root))
    r = got["mapping"]
    assert r["objects"]["SubSurface"] == {"objects": 1, "with_guid": 1}
    assert r["surfaces"]["Wall Outdoors"]["with_guid"] == r["surfaces"]["Wall Outdoors"]["surfaces"]
    assert not got["viewer"].get("error") and (root / "delivery" / "viewer.html").stat().st_size > 10_000
    assert (b / "building.osm").read_bytes() == before == (root / "delivery" / "synthetic-ifc.osm").read_bytes()

    import ifcopenshell

    win = ifcopenshell.open(root / "inputs" / "ifc" / "model.ifc").by_type("IfcWindow")[0]
    (row,) = ifc_map.load(Project.load(root)).ifc(win.GlobalId)
    assert row["osm_object"] == "SubSurface" and row["osm_name"].endswith("_FixedWindow_1") and float(row["share"]) == 1.0
