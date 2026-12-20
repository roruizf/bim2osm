"""Plan set from an IFC: section, rotation to the building axes, north axis, and the PDF chain reads it."""

import itertools
import json
import math

import numpy as np
import pytest
from shapely import affinity
from shapely.geometry import Polygon, box

from bim2osm.extract import Project
from bim2osm.ifcplan import build, dominant_angle, north_axis, slice_mesh


def _box_mesh(x0, y0, x1, y1, z0, z1):
    v = np.array([[x, y, z] for z in (z0, z1) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))], float)
    f = np.array([[0, 1, 2], [0, 2, 3], [4, 6, 5], [4, 7, 6], [0, 4, 5], [0, 5, 1], [1, 5, 6], [1, 6, 2],
                  [2, 6, 7], [2, 7, 3], [3, 7, 4], [3, 4, 0]])
    return v, f


def test_slice_box_and_outside_plane():
    v, f = _box_mesh(0, 0, 4, 0.3, 0, 3)
    polys = slice_mesh(v, f, 1.2)
    assert len(polys) == 1 and polys[0].area == pytest.approx(1.2, rel=1e-6)
    assert slice_mesh(v, f, 3.5) == []


def test_dominant_angle_and_north_axis():
    rects = [affinity.rotate(box(0, 0, 20, 0.3), 40.33, origin=(0, 0)),
             affinity.rotate(box(0, 0, 0.3, 8), 40.33, origin=(0, 0))]
    assert dominant_angle(rects) == pytest.approx(40.33, abs=0.05)
    # IFC +Y is true north; removing a 40.33 deg CCW turn puts the model +y at 319.67 deg
    assert north_axis((0.0, 1.0), 40.33) == pytest.approx(319.67, abs=1e-3)
    assert north_axis((0.0, 1.0), 0.0) == pytest.approx(0.0, abs=1e-9)
    # true north along IFC +X: model +y (= IFC +Y, no turn) is 270 deg clockwise from north
    assert north_axis((1.0, 0.0), 0.0) == pytest.approx(270.0, abs=1e-9)


def _ifc(path, angle_deg=30.0):
    """Two storeys, each: four 0.3 m walls around a 12 x 8 m exterior (rotated), one room, one stair."""
    import ifcopenshell
    from ifcopenshell import api

    f = api.run("project.create_file", version="IFC4")
    proj = api.run("root.create_entity", f, ifc_class="IfcProject", name="t")
    api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "METERS"})
    ctx = api.run("context.add_context", f, context_type="Model")
    body = api.run("context.add_context", f, context_type="Model", context_identifier="Body",
                   target_view="MODEL_VIEW", parent=ctx)
    site = api.run("root.create_entity", f, ifc_class="IfcSite")
    bld = api.run("root.create_entity", f, ifc_class="IfcBuilding")
    api.run("aggregate.assign_object", f, relating_object=proj, products=[site])
    api.run("aggregate.assign_object", f, relating_object=site, products=[bld])
    a = math.radians(angle_deg)
    R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])

    def place(obj, x, y, z, along):  # local x along `along` (degrees in the building frame)
        ang = a + math.radians(along)
        p = R @ np.array([x, y])
        m = np.eye(4)
        m[:2, 0] = [math.cos(ang), math.sin(ang)]
        m[:2, 1] = [-math.sin(ang), math.cos(ang)]
        m[:3, 3] = [p[0], p[1], z]
        api.run("geometry.edit_object_placement", f, product=obj, matrix=m)

    for i, (name, z) in enumerate((("L0", 0.0), ("L1", 3.0))):
        st = api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name=name)
        st.Elevation = z
        api.run("aggregate.assign_object", f, relating_object=bld, products=[st])
        walls = [(0, 0, 0, 12), (12, 0, 90, 8), (12, 8, 180, 12), (0, 8, 270, 8)]
        for x, y, along, length in walls:
            w = api.run("root.create_entity", f, ifc_class="IfcWall")
            rep = api.run("geometry.add_wall_representation", f, context=body, length=length, height=3.0,
                          thickness=0.3)
            api.run("geometry.assign_representation", f, product=w, representation=rep)
            place(w, x, y, z, along)
            # thickness grows to the wall's local +y: inward for this counter-clockwise loop
            api.run("spatial.assign_container", f, relating_structure=st, products=[w])
        for sname, lname, (x0, y0, x1, y1) in (("01", "OFFICE", (0.3, 0.3, 8.0, 7.7)),
                                              ("02", "STAIRCASE", (8.0, 0.3, 11.7, 7.7))):
            sp = api.run("root.create_entity", f, ifc_class="IfcSpace", name=sname)
            sp.LongName = lname
            prof = f.createIfcRectangleProfileDef("AREA", None, None, x1 - x0, y1 - y0)
            rep = api.run("geometry.add_profile_representation", f, context=body, profile=prof, depth=2.8)
            api.run("geometry.assign_representation", f, product=sp, representation=rep)
            place(sp, (x0 + x1) / 2, (y0 + y1) / 2, z, 0)
            api.run("aggregate.assign_object", f, relating_object=st, products=[sp])
    f.write(str(path))
    return ifcopenshell


def test_ifc_to_pdf_chain(tmp_path):
    pytest.importorskip("ifcopenshell.api")
    _ifc(tmp_path / "m.ifc", 30.0)
    cfg = {"ifcplan": {"ifc": "m.ifc", "levels": {"N00": "L0", "N01": "L1"}, "cut_m": 1.2, "scale": 100,
                       "rotation_deg": None, "vertical": "^STAIRCASE$", "threads": 1}}
    (tmp_path / "project.json").write_text(json.dumps(cfg))
    project = Project(root=tmp_path, cfg=cfg)
    meta = build(project)
    assert meta["rotation_deg"] == pytest.approx(30.0, abs=0.05)
    assert meta["north_axis"] == pytest.approx(330.0, abs=0.05)
    assert meta["levels"]["N00"]["outline_area"] == pytest.approx(96.0, rel=0.01)
    assert meta["levels"]["N01"]["spaces"] == {"room": 1, "vertical": 1, "excluded": 0}
    spaces = json.loads((tmp_path / "work/A/ifcplan/spaces.json").read_text())
    office = next(s for s in spaces if s["level"] == "N00" and s["long_name"] == "OFFICE")
    assert Polygon(office["polygon"]).area == pytest.approx(7.7 * 7.4, rel=0.01)
    assert project.cfg["levels"][0] == {"name": "N00", "height": 3.0}
    # the existing stage A reads the generated drawing: same outline, stair kept as a vertical element
    from bim2osm.pdfplan import extract

    levels = extract(project)
    lv = levels["N00"]
    assert lv["outline_area"] == pytest.approx(96.0, rel=0.01)
    out = Polygon(lv["outline"])
    xs, ys = zip(*lv["outline"])
    assert max(xs) - min(xs) == pytest.approx(12.0, abs=0.02)  # orthogonal in the model frame
    assert max(ys) - min(ys) == pytest.approx(8.0, abs=0.02)
    assert out.is_valid
    roles = [f.get("role") for f in lv["inside_faces"]]
    assert "vertical" in roles


def test_default_levels_from_storeys():
    """No ifcplan.levels (robustness sweep F-01): every storey bottom up, N00 nearest z 0, NS<k> below."""
    from types import SimpleNamespace as S

    from bim2osm.ifcplan import default_levels

    st = [S(Name="Roof", Elevation=6.0), S(Name="Ground", Elevation=0.1), S(Name="Base", Elevation=-3.0),
          S(Name="First", Elevation=3.0)]
    codes, src = default_levels(st, 1.0)
    assert codes == {"NS1": "Base", "N00": "Ground", "N01": "First", "N02": "Roof"}
    assert list(codes) == ["NS1", "N00", "N01", "N02"] and "'Ground'" in src
    with pytest.raises(ValueError, match="repeat"):
        default_levels([S(Name="L", Elevation=0.0), S(Name="L", Elevation=3.0)], 1.0)


def test_default_levels_with_declared_ground_storey():
    """Absolute storey levels (sea level 0, basement +49 m): nearest z 0 would make 'Sea level' N00 and, once the
    empty storeys are left out, put z 0 in the basement. ifcplan.ground_storey names N00."""
    from types import SimpleNamespace as S

    from bim2osm.ifcplan import default_levels

    st = [S(Name="Sea level", Elevation=0.0), S(Name="Foundations", Elevation=47.3), S(Name="Basement", Elevation=49.07),
          S(Name="Level_01", Elevation=52.0), S(Name="Level_02", Elevation=54.93), S(Name="Roof", Elevation=64.035)]
    assert default_levels(st, 1.0)[0]["N00"] == "Sea level"
    codes, src = default_levels(st, 1.0, "Level_01")
    assert codes == {"NS3": "Sea level", "NS2": "Foundations", "NS1": "Basement", "N00": "Level_01",
                     "N01": "Level_02", "N02": "Roof"}
    assert "ground_storey, declared" in src
    with pytest.raises(ValueError, match="ground_storey"):
        default_levels(st, 1.0, "Level_09")


def test_top_height_from_roof_slab():
    """The largest roof slab above the top floor that covers half its outline gives the top storey height."""
    from shapely.geometry import box

    from bim2osm.ifcplan import top_from_roof_slab

    top = {"z": 61.13, "outline": box(0, 0, 30, 15)}  # 450 m2
    slabs = [{"name": "YP-1", "z_bottom": 63.835, "z_top": 64.6, "area": 434.8},
             {"name": "YP-3", "z_bottom": 63.91, "z_top": 64.21, "area": 31.6},
             {"name": "KA-1", "z_bottom": 54.589, "z_top": 54.784, "area": 84.3}]  # roof of a lower storey
    assert top_from_roof_slab(slabs, top)["name"] == "YP-1"
    assert top_from_roof_slab(slabs[1:], top) is None  # a canopy-sized slab does not set the height


def test_ifcplan_ground_storey_sets_base_floor(synthetic_ifc_project):
    from bim2osm import ifcplan
    from bim2osm.extract import Project

    root = synthetic_ifc_project
    cfg = json.loads((root / "project.json").read_text())
    del cfg["ifcplan"]["levels"]
    cfg["ifcplan"]["ground_storey"] = "L0"
    cfg["ifcplan"]["top_height"] = "roof_slab"  # the synthetic model has no roof slab: default + warning
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    meta = ifcplan.build(Project.load(root))
    saved = json.loads((root / "project.json").read_text())
    assert saved["ifcplan"]["levels"] == {"N00": "L0", "N01": "L1"}
    assert saved["base_floor"] == "N00" and "declared" in saved["base_floor_source"]
    assert any("no roof slab" in w for w in meta["warnings"])


@pytest.mark.parametrize("roof", ["aggregate", "body", "auxiliary"])
def test_ifcplan_top_height_from_ifcroof(synthetic_ifc_project, roof):
    """Second validation #3: a roof exported as an IfcRoof (its own body, or slabs of any type it aggregates, as
    Revit IFC2x3 does) gives the top storey height with top_height roof_slab, like an IfcSlab ROOF."""
    import hashlib

    from fixtures.synthetic_ifc import ROOF, make_ifc

    from bim2osm import ifcplan
    from bim2osm.extract import Project

    root = synthetic_ifc_project
    ifc = make_ifc(root / "inputs" / "ifc" / "model.ifc", roof=roof)
    cfg = json.loads((root / "project.json").read_text())
    cfg["ifcplan"].update(ifc_sha256=hashlib.sha256(ifc.read_bytes()).hexdigest(), top_height="roof_slab")
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    meta = ifcplan.build(Project.load(root))
    saved = json.loads((root / "project.json").read_text())
    assert saved["heights"]["N01"] == pytest.approx(ROOF["z"] + ROOF["thickness"] - 3.0, abs=0.01)
    assert ("top of IfcRoof Roof" if roof == "body" else "top of slab of IfcRoof Roof") in saved["heights_source"]
    assert not any("no roof slab" in w for w in meta["warnings"])


def test_ifcplan_without_levels_writes_them(synthetic_ifc_project):
    from bim2osm import ifcplan
    from bim2osm.extract import Project

    root = synthetic_ifc_project
    cfg = json.loads((root / "project.json").read_text())
    del cfg["ifcplan"]["levels"]
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    meta = ifcplan.build(Project.load(root))
    assert list(meta["levels"]) == ["N00", "N01"]
    saved = json.loads((root / "project.json").read_text())["ifcplan"]
    assert saved["levels"] == {"N00": "L0", "N01": "L1"} and "nearest z 0" in saved["levels_source"]
    assert json.loads((root / "project.json").read_text())["base_floor"] == "N00"  # sweep F-04


def _add_empty_storey(root, name="Parapet", z_mm=9000.0):
    """Add a storey with nothing in it to the synthetic model (default: 'Parapet' on top); return the new hash."""
    import hashlib

    import ifcopenshell
    from ifcopenshell import api

    path = root / "inputs" / "ifc" / "model.ifc"
    f = ifcopenshell.open(str(path))
    st = api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name=name)
    st.Elevation = z_mm
    api.run("aggregate.assign_object", f, relating_object=f.by_type("IfcBuilding")[0], products=[st])
    f.write(str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_ifcplan_default_levels_leave_out_empty_storey(synthetic_ifc_project):
    """A storey with nothing at the cut (s03 'Parapet', sweep F-06) is left out of the default levels."""
    from bim2osm import ifcplan
    from bim2osm.extract import Project

    root = synthetic_ifc_project
    cfg = json.loads((root / "project.json").read_text())
    cfg["ifcplan"]["ifc_sha256"] = _add_empty_storey(root)
    hand = dict(cfg["ifcplan"]["levels"], N02="Parapet")
    del cfg["ifcplan"]["levels"]
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    meta = ifcplan.build(Project.load(root))
    assert list(meta["levels"]) == ["N00", "N01"]
    saved = json.loads((root / "project.json").read_text())["ifcplan"]
    assert "N02" not in saved["levels"] and "left out, nothing cut: N02 'Parapet'" in saved["levels_source"]
    cfg["ifcplan"]["levels"] = hand  # set by hand: stop and name the level
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    with pytest.raises(ValueError, match="nothing cut .* N02"):
        ifcplan.build(Project.load(root))


def test_ifcplan_without_vertical_rule_keeps_unnamed_spaces_as_rooms(synthetic_ifc_project):
    """No ifcplan.vertical: a space without LongName is a room, not a vertical element (sweep F-08)."""
    import hashlib

    import ifcopenshell

    from bim2osm import ifcplan
    from bim2osm.extract import Project

    root = synthetic_ifc_project
    path = root / "inputs" / "ifc" / "model.ifc"
    f = ifcopenshell.open(str(path))
    next(s for s in f.by_type("IfcSpace") if s.Name == "02").LongName = None
    f.write(str(path))
    cfg = json.loads((root / "project.json").read_text())
    cfg["ifcplan"]["ifc_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    del cfg["ifcplan"]["vertical"], cfg["ifcplan"]["room_exclude"]
    cfg["ifcplan"]["boundary_filter"] = False  # only the vertical rule here (no helper proposal from the overlap)
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    meta = ifcplan.build(Project.load(root))
    assert meta["levels"]["N00"]["spaces"] == {"room": 5, "vertical": 0, "excluded": 0}


def test_ifcplan_rotation_with_empty_first_storey(synthetic_ifc_project):
    """An empty reference storey first (s06 'Sea Level', sweep F-10) does not zero the measured rotation."""
    from fixtures.synthetic_ifc import ROTATION_DEG

    from bim2osm import ifcplan
    from bim2osm.extract import Project

    root = synthetic_ifc_project
    cfg = json.loads((root / "project.json").read_text())
    cfg["ifcplan"]["ifc_sha256"] = _add_empty_storey(root, "Sea Level", -6000.0)
    del cfg["ifcplan"]["levels"]
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    meta = ifcplan.build(Project.load(root))
    assert list(meta["levels"]) == ["N00", "N01"]
    assert meta["rotation_measured_deg"] == pytest.approx(ROTATION_DEG, abs=0.05)


def test_ifcplan_warns_on_stale_north_axis(synthetic_ifc_project):
    """A north_axis kept in project.json that differs from the measured one by > 0.5 deg is warned, never
    overwritten (s05 2026-11-18: 0.0 kept from a run with the wrong rotation, measured 330.6)."""
    from bim2osm import ifcplan
    from bim2osm.extract import Project

    root = synthetic_ifc_project
    meta = ifcplan.build(Project.load(root))
    assert not any("north_axis" in w for w in meta["warnings"])  # first run writes it
    assert not any("north_axis" in w for w in ifcplan.build(Project.load(root))["warnings"])  # same value
    cfg = json.loads((root / "project.json").read_text())
    cfg["north_axis"] = round((meta["north_axis"] + 0.4) % 360, 3)  # within 0.5 deg: quiet
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    assert not any("north_axis" in w for w in ifcplan.build(Project.load(root))["warnings"])
    cfg["north_axis"] = round((meta["north_axis"] + 10) % 360, 3)
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    meta2 = ifcplan.build(Project.load(root))
    assert any(w.startswith(f"north_axis in project.json is {cfg['north_axis']}") for w in meta2["warnings"])
    assert json.loads((root / "project.json").read_text())["north_axis"] == cfg["north_axis"]  # kept
    saved = json.loads((root / "work" / "A" / "ifcplan" / "ifcplan.json").read_text())
    assert saved["warnings"] == meta2["warnings"]


def test_rooms_widths_default_and_upgrade():
    """rooms.widths left by ifcplan: absent -> walls and curtain walls; the old default [W_WALL] of an earlier
    ifcplan -> upgraded; any other value (set by hand) kept."""
    from bim2osm.ifcplan import ELEMENT_WIDTHS, W_CURTAIN, W_WALL, rooms_widths

    assert rooms_widths(None) == [W_WALL, W_CURTAIN]
    assert rooms_widths([0.5]) == [W_WALL, W_CURTAIN]
    assert rooms_widths([0.51]) == [0.51]
    assert rooms_widths([0.5, 0.7]) == [0.5, 0.7]
    assert rooms_widths([W_WALL, W_CURTAIN]) == [W_WALL, W_CURTAIN]
    assert rooms_widths([]) == []
    # each drawn width is distinguishable by pdfplan._segments (tolerance 0.06 pt), windows apart from curtain walls
    from bim2osm import ifcplan

    ws = sorted({*ELEMENT_WIDTHS.values(), ifcplan.W_OUTLINE, ifcplan.W_VERTICAL, ifcplan.W_SPACE})
    assert all(b - a > 0.06 for a, b in itertools.pairwise(ws))
    assert ELEMENT_WIDTHS["IfcCurtainWall"] != ELEMENT_WIDTHS["IfcWindow"]
