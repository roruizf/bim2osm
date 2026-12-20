"""The whole IFC chain on the synthetic IFC4 (tests/fixtures/synthetic_ifc.py):
ifcplan -> normalize -> schema C1 -> rooms with IFC seeds -> schema C6 with the IFC window -> audit -> lists."""

import json

import pytest
from fixtures.synthetic_ifc import ROTATION_DEG, SIZE, TRUE_NORTH_DEG
from shapely.geometry import Polygon


def _load(root):
    from bim2osm.extract import Project

    return Project.load(root)


def _set(root, **changes):
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(changes)
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    return cfg


def test_ifc_chain_end_to_end(synthetic_ifc_project):
    from bim2osm import audit, ifcplan, lists, pdfplan, rooms
    from bim2osm.schema import build

    root = synthetic_ifc_project
    outline = SIZE[0] * SIZE[1]

    # ifcplan: rotation from the walls, north from TrueNorth, spaces sorted into rooms / vertical / excluded
    meta = ifcplan.build(_load(root))
    assert meta["rotation_deg"] == pytest.approx(ROTATION_DEG, abs=0.05)
    assert meta["north_axis"] == pytest.approx(TRUE_NORTH_DEG - ROTATION_DEG, abs=0.05)
    assert meta["levels"]["N00"]["spaces"] == {"room": 2, "vertical": 1, "excluded": 2}
    assert meta["levels"]["N01"]["spaces"] == {"room": 1, "vertical": 1, "excluded": 1}
    assert meta["levels"]["N00"]["cut_elements"] == {"IfcWall": 6, "IfcWindow": 1}
    cfg = json.loads((root / "project.json").read_text())
    # the top storey takes the height of the one below by default, noted and warned
    assert cfg["levels"] == [{"name": "N00", "height": 3.0}, {"name": "N01", "height": 3.0}]
    assert "top level N01 = height of N00" in cfg["heights_source"]
    assert any(w.startswith("top level N01 height 3.0 m") for w in meta["warnings"])
    # a real case checks the default top height against the roof slabs
    _set(root, levels=[{"name": "N00", "height": 3.0}, {"name": "N01", "height": 3.0}],
         heights={"N00": 3.0, "N01": 3.0}, compile_step="C1")

    # normalize (stage A) reads the generated plan set: outer faces, stair as a vertical element
    levels = pdfplan.extract(_load(root))
    for lv in levels.values():
        assert lv["outline_area"] == pytest.approx(outline, rel=0.001)
        assert [f.get("role") for f in lv["inside_faces"]] == ["vertical"]

    # schema C1, then the rooms proposal seeded by the IFC rooms of the programme
    build(_load(root))
    props = {lv: rooms.write(_load(root), lv) for lv in ("N00", "N01")}
    sources = {lv: sorted(z.get("source") or "" for z in r["rooms"] if not z["fixed"]) for lv, r in props.items()}
    assert sources == {"N00": ["01 OFFICE", "02 MEETING"], "N01": ["11 OPEN OFFICE"]}
    areas = {z.get("source"): z["area"] for z in props["N00"]["rooms"]}
    assert areas["01 OFFICE"] == pytest.approx(80.0, abs=0.1)  # to the outer face and the wall axis
    for r in props.values():
        assert r["overlap_m2"] < 1e-3
        # the frozen stair keeps its own face; the 0.3 m exterior wall strip around it (3.9 m2) goes to the room
        # sharing the longest edge with it (leftover rule)
        assert r["coverage"] == pytest.approx(1.0, abs=1e-6)
        assert [a["area"] for a in r["assigned_leftovers"]] == [3.9]

    # schema C6: one space per room, the IFC window on its wall, the north from the IFC
    _set(root, compile_step="C6")
    r = build(_load(root))
    osm = r["osm"]
    assert len(osm.getSpaces()) == 5
    assert sorted(st.nameString() for st in osm.getBuildingStorys()) == ["N00", "N01"]
    assert all(row["ok"] for row in r["summary"]["check_vs_schema"])
    assert osm.getBuilding().northAxis() == pytest.approx(TRUE_NORTH_DEG - ROTATION_DEG, abs=0.05)
    subs = osm.getSubSurfaces()
    assert [s.subSurfaceType() for s in subs] == ["FixedWindow"]
    assert subs[0].grossArea() == pytest.approx(2.0 * 1.2, rel=0.01)
    assert subs[0].surface().get().outsideBoundaryCondition() == "Outdoors"

    # audit without EPW (G2-G8) and the lists
    report = audit.audit(osm, None, root / "work/B/audit-sim", require_g1=False)
    assert report["approved"], [c for c in report["checks"] if c["verdict"] == "FAIL"]
    tables = lists.write(_load(root))["tables"]
    assert (root / "work/B/lists/rooms.csv").exists()
    # each room against its IFC space, net to net (Plan Net of B vs IFC net area); B is to the wall axes
    office = next(row for row in tables["rooms"] if row["IFC space"] == "01 OFFICE")
    assert office["Programme Net (m²)"] == pytest.approx(7.6 * 9.4, abs=0.01)
    assert office["Model (m²)"] == pytest.approx(80.0, abs=0.01)
    assert office["Model vs programme (%)"] == pytest.approx(100 * (office["Plan Net (m²)"] - 71.44) / 71.44, abs=0.1)
    assert abs(office["Model vs programme (%)"]) < 2
    assert tables["programme"]["missing"] == []


def test_fixture_spaces_match_the_ifc(synthetic_ifc_project):
    """spaces.json holds the IfcSpace polygons in the plan frame (mm -> m, rotation removed)."""
    from bim2osm import ifcplan

    root = synthetic_ifc_project
    ifcplan.build(_load(root))
    spaces = json.loads((root / "work/A/ifcplan/spaces.json").read_text())
    office = next(s for s in spaces if s["level"] == "N00" and s["long_name"] == "OFFICE")
    assert Polygon(office["polygon"]).area == pytest.approx(7.6 * 9.4, rel=0.001)
    assert {s["name"] for s in spaces if s["kind"] == "excluded"} == {"GFA-0", "GFA-1", "TSTO1"}


def test_schema_stops_on_unset_top_height(synthetic_ifc_project):
    """A top storey height left null by hand: schema names the level instead of a TypeError (sweep F-02)."""
    from bim2osm import ifcplan, pdfplan
    from bim2osm.schema import build

    root = synthetic_ifc_project
    ifcplan.build(_load(root))
    _set(root, compile_step="C1", levels=[{"name": "N00", "height": 3.0}, {"name": "N01", "height": None}],
         heights={"N00": 3.0, "N01": None})
    pdfplan.extract(_load(root))
    with pytest.raises(ValueError, match="no height for level.*N01"):
        build(_load(root))
    _set(root, levels=[{"name": "N00", "height": 0.0}, {"name": "N01", "height": 3.0}],
         heights={"N00": 0.0, "N01": 3.0})  # two storeys at one elevation (sweep F-07)
    with pytest.raises(ValueError, match=r"height <= 0 for level.*N00 \(0.0\)"):
        build(_load(root))


def test_rooms_without_ifc_seeds(synthetic_ifc_project):
    """The automatic proposal (rooms.seeds "walls") on an IFC plan: rooms come out, none labelled (sweep F-03)."""
    from bim2osm import ifcplan, pdfplan, rooms
    from bim2osm.schema import build

    root = synthetic_ifc_project
    ifcplan.build(_load(root))
    cfg = json.loads((root / "project.json").read_text())
    cfg["rooms"]["seeds"] = "walls"
    _set(root, rooms=cfg["rooms"], compile_step="C1", levels=[{"name": "N00", "height": 3.0},
                                                                 {"name": "N01", "height": 3.0}],
         heights={"N00": 3.0, "N01": 3.0})
    pdfplan.extract(_load(root))
    build(_load(root))
    r = rooms.write(_load(root), "N00")
    assert r["rooms"] and all("source" not in x for x in r["rooms"] if not x.get("fixed"))
    _set(root, rooms=dict(cfg["rooms"], min_area=1e6))  # no seed at all (s05 roof hatch, sweep F-09): one room
    r = rooms.write(_load(root), "N01", force=True)
    assert len([x for x in r["rooms"] if not x["fixed"]]) == 1 and r["coverage"] > 0.999


def test_interior_curtain_wall_separates_rooms(tmp_path):
    """An interior IfcCurtainWall between two spaces is drawn at its own width, which the default rooms.widths of
    ifcplan takes as a partition: two rooms. A hand-set rooms.widths without it is kept: one room."""
    pytest.importorskip("ifcopenshell.api")
    import hashlib

    from fixtures.synthetic_ifc import SPACES, make_ifc, project_cfg

    from bim2osm import ifcplan, pdfplan, rooms
    from bim2osm.schema import build

    root = tmp_path / "curtain"
    spaces = tuple(s for s in SPACES if s[0] != "11") + (("11", "OFFICE A", "L1", (0.3, 0.3, 6.2, 9.7)),
                                                          ("12", "OFFICE B", "L1", (6.4, 0.3, 12.5, 9.7)))
    path = make_ifc(root / "inputs" / "ifc" / "model.ifc", spaces, elements=[("IfcCurtainWall", "L1", 6.4, 0.3, 90, 9.4, 0.2)])
    cfg = project_cfg("inputs/ifc/model.ifc", hashlib.sha256(path.read_bytes()).hexdigest())
    cfg["rooms"] = {"seeds": "walls"}  # the widths of ifcplan, no IFC seeds
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    meta = ifcplan.build(_load(root))
    assert meta["levels"]["N01"]["cut_elements"].get("IfcCurtainWall") == 1
    saved = _set(root, compile_step="C1", levels=[{"name": "N00", "height": 3.0}, {"name": "N01", "height": 3.0}],
                 heights={"N00": 3.0, "N01": 3.0})
    assert saved["rooms"]["widths"] == [ifcplan.W_WALL, ifcplan.W_CURTAIN]
    pdfplan.extract(_load(root))
    build(_load(root))
    free = [x for x in rooms.write(_load(root), "N01")["rooms"] if not x["fixed"]]
    assert len(free) == 2  # split at the curtain wall axis (x 6.3): the west room is 6.3 x 10 m to the outer faces
    assert min(x["area"] for x in free) == pytest.approx(63.0, abs=0.5)
    _set(root, rooms={"seeds": "walls", "widths": [ifcplan.W_WALL, ifcplan.W_COLUMN]})  # set by hand: kept, curtain walls ignored
    ifcplan.build(_load(root))
    assert json.loads((root / "project.json").read_text())["rooms"]["widths"] == [ifcplan.W_WALL, ifcplan.W_COLUMN]
    free = [x for x in rooms.write(_load(root), "N01", force=True)["rooms"] if not x["fixed"]]
    assert len(free) == 1


def _two_rooms_with_a_wide_door(tmp_path, door):
    """L1 split at x 6.2-6.4 by an interior wall with a 2.3 m gap (y 3.8-6.1); the rooms proposal of N01 (ifcplan
    defaults, no IFC seeds). ``door``: None (no door), "box" (an IfcDoor body filling the gap) or "leaves" (two leaves
    drawn open, perpendicular to the wall, and the IfcOpeningElement they fill spanning the gap)."""
    import hashlib

    from fixtures.synthetic_ifc import SPACES, make_ifc, project_cfg

    from bim2osm import ifcplan, pdfplan, rooms
    from bim2osm.schema import build

    root = tmp_path / (door or "nodoor")
    spaces = tuple(s for s in SPACES if s[0] != "11") + (("11", "OFFICE A", "L1", (0.3, 0.3, 6.2, 9.7)),
                                                          ("12", "OFFICE B", "L1", (6.4, 0.3, 12.5, 9.7)))
    elements = [("IfcWall", "L1", 6.4, 0.3, 90, 3.5, 0.2), ("IfcWall", "L1", 6.4, 6.1, 90, 3.6, 0.2)]
    if door == "box":
        elements.append(("IfcDoor", "L1", 6.4, 3.8, 90, 2.3, 0.2))
    elif door == "leaves":
        opening = (6.4, 3.8, 90, 2.3, 0.2)
        elements += [("IfcDoor", "L1", 6.4, 3.8, 0, 1.1, 0.05, opening), ("IfcDoor", "L1", 6.4, 6.05, 0, 1.1, 0.05)]
    path = make_ifc(root / "inputs" / "ifc" / "model.ifc", spaces, elements=elements)
    cfg = project_cfg("inputs/ifc/model.ifc", hashlib.sha256(path.read_bytes()).hexdigest())
    cfg["rooms"] = {"seeds": "walls"}
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    ifcplan.build(_load(root))
    saved = _set(root, compile_step="C1", levels=[{"name": "N00", "height": 3.0}, {"name": "N01", "height": 3.0}],
                 heights={"N00": 3.0, "N01": 3.0})
    assert saved["rooms"]["door_widths"] == [ifcplan.W_DOOR] and "door_m" not in saved["rooms"]  # door_m 1.4
    pdfplan.extract(_load(root))
    build(_load(root))
    return root, [x for x in rooms.write(_load(root), "N01")["rooms"] if not x["fixed"]]


def test_drawn_door_bridges_a_wide_doorway(tmp_path):
    """A 2.3 m gap (> door_m 1.4) in a partition is a doorway when an IfcDoor is drawn in it: two rooms. The same
    gap without the door joins them: one room. Over door_max_m the door does not bridge."""
    pytest.importorskip("ifcopenshell.api")
    from bim2osm import rooms

    root, free = _two_rooms_with_a_wide_door(tmp_path, "box")
    assert len(free) == 2
    assert min(x["area"] for x in free) == pytest.approx(63.0, abs=0.5)
    _set(root, rooms=dict(json.loads((root / "project.json").read_text())["rooms"], door_max_m=2.0))
    assert len([x for x in rooms.write(_load(root), "N01", force=True)["rooms"] if not x["fixed"]]) == 1
    _, free = _two_rooms_with_a_wide_door(tmp_path, None)
    assert len(free) == 1


def test_door_opening_spans_the_doorway(tmp_path):
    """Leaves drawn open (perpendicular to the wall) do not cover the gap; ifcplan also draws the IfcOpeningElement
    the door fills (IfcRelFillsElement), which spans it: two rooms."""
    pytest.importorskip("ifcopenshell.api")
    from bim2osm.layout import work_dir

    root, free = _two_rooms_with_a_wide_door(tmp_path, "leaves")
    meta = json.loads((work_dir(root) / "A" / "ifcplan" / "ifcplan.json").read_text())
    cut = meta["levels"]["N01"]["cut_elements"]
    assert (cut["IfcDoor"], cut["IfcOpeningElement"]) == (2, 1)  # two leaves and the opening they fill
    assert meta["levels"]["N01"]["outline_area"] == pytest.approx(160.0, rel=0.001)  # a void is not in the outline
    assert len(free) == 2
    assert min(x["area"] for x in free) == pytest.approx(63.0, abs=0.5)
