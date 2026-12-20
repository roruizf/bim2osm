"""Openings by the inventory method, the default (2026-11-25): what only the rules method had (a storey below grade
with openings, hand edits kept as overrides), the modeller's keys by IFC GUID (overrides, exclude_guid) and the
method still chosen by ``ifc_openings.method``."""

import json
from pathlib import Path

import numpy as np
import pytest

openstudio = pytest.importorskip("openstudio")

from bim2osm import envelope_check as ec


def _el(cls, x0, z0, x1, z1, eid, glass=True, parent="", parent_guid="", y=-0.05):
    pts = np.array([[x0, y, z0], [x1, y, z0], [x1, y, z1], [x0, y, z1]], np.float32)
    return {"id": eid, "guid": f"g{eid}", "cls": cls, "name": f"{cls}:{eid}", "type": "", "parent": parent,
            "parent_id": 100 if parent else None, "parent_guid": parent_guid, "storey": "L1", "external": True,
            "materials": ["Lasi - kirkas"] if glass else ["Steel"], "glass": glass, "source": "a.ifc", "pts": pts,
            "faces": np.array([[0, 1, 2], [0, 2, 3]], np.int32)}


def _project(**ifc_openings):
    return type("P", (), {"cfg": {"north_axis": 0.0, "ifc_openings": ifc_openings}})()


def _box(m, z, height=3.0):
    pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, z), openstudio.Point3d(0, 6, z),
                                    openstudio.Point3d(8, 6, z), openstudio.Point3d(8, 0, z)])
    return openstudio.model.Space.fromFloorPrint(pts, height, m).get()


def _walls(space):
    return {round(f.outwardNormal().y()) if abs(f.outwardNormal().y()) > 0.9 else 10 + round(f.outwardNormal().x()): f
            for f in space.surfaces() if f.surfaceType() == "Wall"}


def _place(monkeypatch, tmp_path, m, els, **cfg):
    monkeypatch.setattr(ec, "inventory", lambda project, refresh=False: els)
    return ec.place(_project(**cfg), m, tmp_path)


def test_exposed_below_grade_with_the_inventory_method(monkeypatch, tmp_path):
    """A sunken entrance: the basement wall that hosts an IFC window becomes exposed and receives it; the other ground
    walls stay against the ground; a window an exterior wall holds stays on it."""
    m = openstudio.model.Model()
    low, high = _box(m, -3.0), _box(m, 0.0)
    for f in low.surfaces():
        if f.surfaceType() == "Wall":
            f.setOutsideBoundaryCondition("Ground")
    els = [_el("IfcWindow", 3.0, -2.0, 4.5, -0.8, eid=1), _el("IfcWindow", 3.0, 1.0, 4.5, 2.0, eid=2)]
    rep = _place(monkeypatch, tmp_path, m, els, exposed_below_grade=True)
    south = _walls(low)[-1]
    assert rep["exposed_below_grade_walls"] == [south.nameString()]
    assert sorted(f.outsideBoundaryCondition() for f in _walls(low).values()) == ["Ground", "Ground", "Ground", "Outdoors"]
    assert len(south.subSurfaces()) == 1 and len(_walls(high)[-1].subSurfaces()) == 1
    assert rep["unresolved_source_objects"] == 0


def test_without_exposed_below_grade_the_basement_window_is_listed(monkeypatch, tmp_path):
    m = openstudio.model.Model()
    low = _box(m, -3.0)
    for f in low.surfaces():
        if f.surfaceType() == "Wall":
            f.setOutsideBoundaryCondition("Ground")
    rep = _place(monkeypatch, tmp_path, m, [_el("IfcWindow", 3.0, -2.0, 4.5, -0.8, eid=1)])
    assert not m.getSubSurfaces() and rep["exposed_below_grade_walls"] == []
    assert [r["why"] for r in rep["records"]] == ["not on an exterior surface of the model"]
    assert all(f.outsideBoundaryCondition() == "Ground" for f in _walls(low).values())


def test_exclude_guid_leaves_an_element_and_a_whole_curtain_wall_out(monkeypatch, tmp_path):
    m = openstudio.model.Model()
    _box(m, 0.0)
    els = [_el("IfcWindow", 1.0, 1.0, 2.0, 2.0, eid=1),
           _el("IfcWindow", 3.0, 1.0, 4.0, 2.0, eid=2),
           _el("IfcPlate", 5.0, 0.5, 5.9, 2.5, eid=3, parent="Curtain Wall:LAS-9:1", parent_guid="cw"),
           _el("IfcPlate", 5.95, 0.5, 7.0, 2.5, eid=4, parent="Curtain Wall:LAS-9:1", parent_guid="cw")]
    rep = _place(monkeypatch, tmp_path, m, els, exclude_guid=[{"ifc_guid": "g2", "why": "a mirror, not glazing"},
                                                             {"ifc_guid": "cw", "why": "balcony glazing"},
                                                             {"ifc_guid": "nope", "why": "typo"}])
    assert len(m.getSubSurfaces()) == 1 and rep["by_type"] == {"FixedWindow": 1}
    ex = {r["ifc_guid"]: r for r in rep["records"] if r["status"] == "excluded"}
    assert set(ex) == {"g2", "cw", "nope"} and rep["excluded_source_objects"] == 3
    assert ex["cw"]["ifc_id"] == "3 4" and ex["cw"]["name"] == "Curtain Wall:LAS-9:1"
    assert ex["g2"]["why"] == "exclude_guid: a mirror, not glazing" and "not in the IFC" in ex["nope"]["why"]
    csv_rows = (tmp_path / "openings-source.csv").read_text().splitlines()
    assert sum(",excluded," in r for r in csv_rows) == 3


def test_an_excluded_element_is_not_missing_in_g9(monkeypatch, tmp_path):
    """Audit G9 measures with the same exclusions as the placement: listed as excluded, not as a problem."""
    from bim2osm.audit import check_opening_coverage

    m = openstudio.model.Model()
    _box(m, 0.0)
    els = [_el("IfcWindow", 1.0, 1.0, 2.0, 2.0, eid=1), _el("IfcWindow", 3.0, 1.0, 4.0, 2.0, eid=2)]
    cfg = {"exclude_guid": [{"ifc_guid": "g2", "why": "modeller"}]}
    _place(monkeypatch, tmp_path, m, els, **cfg)
    kept, left_out = ec.excluded(cfg, els)
    op = ec.openings(kept, ec.envelope(m, 0.0))
    g9 = check_opening_coverage({"rows": {"openings": op["rows"], "shading": [], "excluded": left_out}})
    assert g9["verdict"] == "PASS" and g9["openings"] == 1 and g9["excluded"][0]["ifc_guid"] == "g2"
    op_all = ec.openings(els, ec.envelope(m, 0.0))  # without the exclusion it would be missing
    assert check_opening_coverage({"rows": {"openings": op_all["rows"], "shading": []}})["verdict"] == "WARN"


def test_exclude_regex_still_works_and_is_listed(monkeypatch, tmp_path):
    m = openstudio.model.Model()
    _box(m, 0.0)
    els = [_el("IfcWindow", 1.0, 1.0, 2.0, 2.0, eid=1), _el("IfcWindow", 3.0, 1.0, 4.0, 2.0, eid=2)]
    els[1]["name"] = "Hatch:LU-9:2"
    rep = _place(monkeypatch, tmp_path, m, els, exclude_regex=["^Hatch:"])
    assert len(m.getSubSurfaces()) == 1
    assert [(r["ifc_id"], r["why"]) for r in rep["records"] if r["status"] == "excluded"] == [(2, "exclude_regex: ^Hatch:")]


@pytest.mark.parametrize("guids", [["g3"], ["cw"]])
def test_override_on_a_member_of_a_joined_opening(monkeypatch, tmp_path, guids):
    """Two panels 5 cm apart are one opening; an override on one panel, or on their curtain wall, types the whole."""
    m = openstudio.model.Model()
    _box(m, 0.0)
    els = [_el("IfcPlate", 1.0, 0.5, 2.0, 2.5, eid=2, parent="Curtain Wall:X:1", parent_guid="cw"),
           _el("IfcPlate", 2.05, 0.5, 3.0, 2.5, eid=3, parent="Curtain Wall:X:1", parent_guid="cw")]
    over = [{"ifc_guid": g, "subsurface_type": "OperableWindow", "why": "modeller"} for g in guids]
    rep = _place(monkeypatch, tmp_path, m, els, overrides=over)
    assert {s.subSurfaceType() for s in m.getSubSurfaces()} == {"OperableWindow"}
    row = next(r for r in rep["records"] if r["status"] == "compiled")
    assert row["ifc_guid"] == "g2 g3" and row["override"] == "modeller"


def test_overrides_that_disagree_leave_the_joined_opening_as_it_is(monkeypatch, tmp_path):
    m = openstudio.model.Model()
    _box(m, 0.0)
    els = [_el("IfcPlate", 1.0, 0.5, 2.0, 2.5, eid=2), _el("IfcPlate", 2.05, 0.5, 3.0, 2.5, eid=3)]
    over = [{"ifc_guid": "g2", "subsurface_type": "OperableWindow"}, {"ifc_guid": "g3", "subsurface_type": "GlassDoor"}]
    _place(monkeypatch, tmp_path, m, els, overrides=over)
    assert {s.subSurfaceType() for s in m.getSubSurfaces()} == {"FixedWindow"}


def test_override_of_a_door_by_guid(monkeypatch, tmp_path):
    m = openstudio.model.Model()
    _box(m, 0.0)
    rep = _place(monkeypatch, tmp_path, m, [_el("IfcDoor", 2.0, 0.0, 3.0, 2.1, eid=1, glass=False)],
                 overrides=[{"ifc_guid": "g1", "subsurface_type": "GlassDoor", "why": "modeller, F3.1"}])
    assert [s.subSurfaceType() for s in m.getSubSurfaces()] == ["GlassDoor"]
    assert rep["records"][0]["override"] == "modeller, F3.1"


def test_the_method_key(synthetic_ifc_project, monkeypatch, tmp_path):
    """No ``method``: the inventory; ``"rules"``: the rules; anything else: an error that names both."""
    from fixtures.synthetic_ifc import run_to_rooms

    from bim2osm.extract import Project
    from bim2osm.ifc_openings import method
    from bim2osm.schema import build

    assert method({}) == "inventory" and method({"method": "rules"}) == "rules"
    with pytest.raises(ValueError, match="inventory, rules"):
        method({"method": "inventroy"})
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    root = synthetic_ifc_project
    run_to_rooms(root)
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(compile_step="C6")
    assert "method" not in cfg["ifc_openings"]
    got = {}
    for key in (None, "rules"):
        if key:
            cfg["ifc_openings"]["method"] = key
        (root / "project.json").write_text(json.dumps(cfg))
        build(Project.load(root))
        rep = json.loads((root / "work" / "B" / "openings-source.json").read_text())
        got[key] = rep
        assert rep["compiled_subsurfaces"] == 1
    assert got[None]["method"] == "inventory" and "method" not in got["rules"]
    assert "bounds_xy_m" in got["rules"]["records"][0] and got[None]["records"][0]["links"]
    guid = got["rules"]["records"][0]["ifc_guid"]
    for key in ("rules", "inventory"):  # exclude_guid with both methods
        cfg["ifc_openings"].update(method=key, exclude_guid=[{"ifc_guid": guid, "why": "modeller"}])
        (root / "project.json").write_text(json.dumps(cfg))
        build(Project.load(root))
        rep = json.loads((root / "work" / "B" / "openings-source.json").read_text())
        assert rep["compiled_subsurfaces"] == 0
        assert [(r["ifc_guid"], r["status"], r["why"]) for r in rep["records"]] == [(guid, "excluded", "exclude_guid: modeller")]


@pytest.mark.parametrize("retype", ["all", "some"])
def test_handedits_with_the_inventory_method_and_a_recompile(monkeypatch, tmp_path, retype):
    """The csv of the inventory method has no boxes: the GUID comes from the final name in openings-source.json. One
    window across two storeys is one opening of two rectangles: both retyped -> one override, and the recompile retypes
    both; only one retyped -> a patch (an override would retype both), and the recompile plus the patch retype one."""
    from bim2osm import handedits
    from bim2osm.ifc_map import final_names
    from bim2osm.layout import SUBPHASES

    root = tmp_path / "p"
    work_b = root / "_work" / "compile" / "_work" / "B"
    rev = root / SUBPHASES["3.1"]["dir"] / "revisions" / "r2"
    work_b.mkdir(parents=True)
    rev.mkdir(parents=True)
    (root / "project.json").write_text(json.dumps({"name": "p", "layout": 1, "ifc_openings": {}}))
    els = [_el("IfcWindow", 3.0, 2.3, 4.0, 3.6, eid=7)]
    monkeypatch.setattr(ec, "inventory", lambda project, refresh=False: els)

    def compile_(cfg):
        m = openstudio.model.Model()
        _box(m, 0.0), _box(m, 3.0)
        ec.place(type("P", (), {"cfg": {"north_axis": 0.0, "ifc_openings": cfg}})(), m, work_b)
        final_names(m, work_b, {str(x.handle()): x.nameString() for x in m.getSubSurfaces()})
        return m

    m = compile_({})
    names = sorted(x.nameString() for x in m.getSubSurfaces())
    assert len(names) == 2
    m.save(openstudio.path(str(work_b / "building.osm")), True)
    for x in m.getSubSurfaces():
        if retype == "all" or x.nameString() == names[1]:
            x.setSubSurfaceType("OperableWindow")
    m.save(openstudio.path(str(rev / "p-edited.osm")), True)
    project = type("P", (), {"root": root, "cfg": {"name": "p"}, "work": root / "_work"})()
    out = handedits.run(project, apply=True)
    cfg = json.loads((root / "project.json").read_text())
    patch = json.loads((root / "_work" / "agent" / "hand-edits" / "patch.json").read_text())
    again = compile_(cfg["ifc_openings"])
    if retype == "all":
        assert cfg["ifc_openings"]["overrides"] == [{"ifc_guid": "g7", "subsurface_type": "OperableWindow",
                                                     "why": f"modeller, hand edit phase 6 r2 (IfcWindow, {names[0]})"}]
        assert patch["subsurface_types"] == []
        assert sorted(x.subSurfaceType() for x in again.getSubSurfaces()) == ["OperableWindow", "OperableWindow"]
    else:
        assert out["overrides"] == [] and "overrides" not in cfg["ifc_openings"] or cfg["ifc_openings"]["overrides"] == []
        assert len(patch["subsurface_types"]) == 1
        assert "1 of the 2 rectangles of IFC opening g7" in out["edits"][0]["kept_as"]
        assert handedits.replay(again, patch)["applied"] == 1
        assert sorted(x.subSurfaceType() for x in again.getSubSurfaces()) == ["FixedWindow", "OperableWindow"]


def test_a_window_across_two_storeys_gets_a_piece_on_each_wall(monkeypatch, tmp_path):
    """The silhouette lies on the walls of two stacked storeys: a piece on each, clipped to it, never more than the
    window (the rules method did the same); audit G9 counts both pieces. A door stays on one wall."""
    m = openstudio.model.Model()
    low, high = _box(m, 0.0), _box(m, 3.0)
    els = [_el("IfcWindow", 3.0, 2.3, 4.0, 3.6, eid=7)]
    rep = _place(monkeypatch, tmp_path, m, els)
    a, b = _walls(low)[-1], _walls(high)[-1]
    assert len(a.subSurfaces()) == 1 and len(b.subSurfaces()) == 1
    area = sum(s.grossArea() for s in m.getSubSurfaces())
    assert area <= 1.0 * 1.3 + 1e-9 and area == pytest.approx(1.0 * (0.68 + 0.58), abs=1e-6)  # less the 2 cm margins
    row = next(r for r in rep["records"] if r["status"] == "compiled")
    assert len(rep["records"]) == 2 and row["ifc_guid"] == "g7"
    op = ec.openings(els, ec.envelope(m, 0.0))
    assert len(op["rows"]) == 2 and sum(r["ifc_area_m2"] for r in op["rows"]) == pytest.approx(1.3, abs=1e-3)
    assert all(r["status"] == "ok" for r in op["rows"])
    m2 = openstudio.model.Model()
    _box(m2, 0.0), _box(m2, 3.0)
    _place(monkeypatch, tmp_path, m2, [_el("IfcDoor", 3.0, 1.0, 4.0, 3.4, eid=8, glass=False)])
    assert len(m2.getSubSurfaces()) == 1


def test_a_few_centimetres_over_the_next_wall_are_not_a_piece(monkeypatch, tmp_path):
    """Two rooms side by side, coplanar walls: a window 5 cm over the joint stays one window on its own wall."""
    m = openstudio.model.Model()
    for x0, x1 in ((0, 4), (4, 8)):
        pts = openstudio.Point3dVector([openstudio.Point3d(x0, 0, 0), openstudio.Point3d(x0, 6, 0),
                                        openstudio.Point3d(x1, 6, 0), openstudio.Point3d(x1, 0, 0)])
        openstudio.model.Space.fromFloorPrint(pts, 3.0, m)
    els = [_el("IfcWindow", 2.5, 1.0, 4.05, 2.0, eid=1)]
    rep = _place(monkeypatch, tmp_path, m, els)
    assert len(m.getSubSurfaces()) == 1 and len(rep["records"]) == 1
    op = ec.openings(els, ec.envelope(m, 0.0))
    assert len(op["rows"]) == 1 and op["rows"][0]["status"] == "ok"


def test_exclude_regex_anchored_on_the_curtain_wall_name(monkeypatch, tmp_path):
    m = openstudio.model.Model()
    _box(m, 0.0)
    els = [_el("IfcPlate", 1.0, 0.5, 2.0, 2.5, eid=2, parent="Curtain Wall:LAS-9:1", parent_guid="cw")]
    rep = _place(monkeypatch, tmp_path, m, els, exclude_regex=["^Curtain Wall:LAS-9:"])
    assert not m.getSubSurfaces() and [r["status"] for r in rep["records"]] == ["excluded"]


def test_a_parallel_wall_a_few_centimetres_behind_never_doubles_a_window(monkeypatch, tmp_path):
    """Two parallel exterior walls 3 cm apart, overlapping in projection: one piece only, never twice the glass."""
    m = openstudio.model.Model()
    sp = openstudio.model.Space(m)
    for y in (0.0, 0.03):
        w = openstudio.model.Surface(openstudio.Point3dVector([openstudio.Point3d(*p) for p in
                                                               ((0, y, 3), (0, y, 0), (6, y, 0), (6, y, 3))]), m)
        w.setSpace(sp)
        w.setOutsideBoundaryCondition("Outdoors")
    els = [_el("IfcWindow", 2.0, 1.0, 3.5, 2.2, eid=1)]
    rep = _place(monkeypatch, tmp_path, m, els)
    assert len(m.getSubSurfaces()) == 1 and len(rep["records"]) == 1
    assert sum(s.grossArea() for s in m.getSubSurfaces()) <= 1.5 * 1.2 + 1e-9
    per, _ = ec.assign(els, ec.envelope(m, 0.0))
    assert sum(len(v) for v in per.values()) == 1


def test_the_pieces_on_stacked_walls_never_overlap(monkeypatch, tmp_path):
    """Stacked storeys whose walls overlap by 1 cm in height: the pieces are disjoint and add up to the window."""
    m = openstudio.model.Model()
    _box(m, 0.0, 3.01)
    _box(m, 3.0)
    els = [_el("IfcWindow", 3.0, 2.3, 4.0, 3.6, eid=7)]
    per, _ = ec.assign(els, ec.envelope(m, 0.0))
    pieces = [q for v in per.values() for _, q in v]
    assert len(pieces) == 2 and sum(q.area for q in pieces) <= 1.3 + 1e-6
    assert sum(q.area for q in pieces) == pytest.approx(1.3, abs=1e-3)


def test_rules_method_uses_the_exclusion_rule_of_g9(monkeypatch, tmp_path):
    """Method "rules": exclude_regex (element or panel name) and exclude_guid (element, curtain wall or one of its
    panels) leave the record out, counted apart from unresolved; G9 leaves out the same elements (a panel takes its
    whole curtain wall, which the rules method places as one opening)."""
    from bim2osm import ifc_openings

    def rec(i, name, x0, parts=(), part_names=()):
        return {"ifc_id": i, "ifc_guid": f"r{i}", "name": name, "host": "wall", "subsurface_type": "FixedWindow",
                "bounds_xy_m": [x0, -0.1, x0 + 1.0, 0.1], "z_min_m": 1.0, "z_max_m": 2.0, "status": "extracted",
                "ifc_panels": list(parts), "ifc_panel_names": list(part_names)}

    records = [rec(1, "Window:A:1", 0.5), rec(2, "Hatch:LU-9:2", 2.0),
               rec(3, "Curtain Wall:X:3", 3.5, parts=["p1", "p2"], part_names=["Panel:1", "Panel:2"]),
               rec(4, "Curtain Wall:Y:4", 5.0, parts=["q1"], part_names=["Glass louvre:1"])]
    monkeypatch.setattr(ifc_openings, "extract", lambda project: [dict(r) for r in records])
    cfg = {"method": "rules", "rules": [], "exclude_regex": ["^Hatch:", "louvre"], "exclude_guid": [{"ifc_guid": "p2", "why": "m"}]}
    m = openstudio.model.Model()
    _box(m, 0.0)
    rep = ifc_openings.apply(_project(**cfg), m, tmp_path)
    st = {r["ifc_id"]: (r["status"], r.get("why", "")) for r in rep["records"]}
    assert st[1][0] == "compiled" and st[2] == ("excluded", "exclude_regex: ^Hatch:")
    assert st[3] == ("excluded", "exclude_guid: m") and st[4] == ("excluded", "exclude_regex: louvre")
    assert rep["excluded_source_objects"] == 3 and rep["unresolved_source_objects"] == 0
    els = [_el("IfcWindow", 0.5, 1.0, 1.5, 2.0, eid=1), _el("IfcPlate", 3.5, 1.0, 4.0, 2.0, eid=5, parent="Curtain Wall:X:3", parent_guid="r3"),
           _el("IfcPlate", 4.0, 1.0, 4.5, 2.0, eid=6, parent="Curtain Wall:X:3", parent_guid="r3")]
    els[2]["guid"] = "p2"
    kept, rows = ec.excluded(cfg, els)
    assert [e["id"] for e in kept] == [1]  # the other panel of the curtain wall goes with it, as in apply()
    assert {r["ifc_guid"]: r["ifc_id"] for r in rows} == {"r3": "5 6"}
    kept, _ = ec.excluded({**cfg, "method": "inventory"}, els)  # the inventory method places panels one by one
    assert [e["id"] for e in kept] == [1, 5]


def test_the_closeout_plan_takes_an_inventory_report(monkeypatch, tmp_path):
    """energy_draft (closeout) places openings with place_openings: its plan reads the inventory report too."""
    from bim2osm.ifc_openings import render_plan

    m = openstudio.model.Model()
    _box(m, 0.0)
    rep = _place(monkeypatch, tmp_path, m, [_el("IfcWindow", 1.0, 1.0, 2.0, 2.0, eid=1), _el("IfcWindow", 1.0, 5.0, 2.0, 6.0, eid=2)])
    assert rep["unresolved_source_objects"] == 1
    assert render_plan(m, tmp_path / "plan.png", rep).stat().st_size > 0


def test_walls_turned_one_degree_do_not_share_pieces():
    """Two walls end to end, the second turned 1 deg about their joint at the origin (so both planes pass through it,
    0 m apart there): not one plane, so a window over the joint stays on one wall."""
    import math

    m = openstudio.model.Model()
    sp = openstudio.model.Space(m)
    a = math.radians(1.0)
    p0, p1 = (0.0, 0.0), (3.0 * math.cos(a), 3.0 * math.sin(a))
    for (x0, y0), (x1, y1) in (((-3.0, 0.0), p0), (p0, p1)):
        w = openstudio.model.Surface(openstudio.Point3dVector([openstudio.Point3d(x0, y0, 3), openstudio.Point3d(x0, y0, 0),
                                                               openstudio.Point3d(x1, y1, 0), openstudio.Point3d(x1, y1, 3)]), m)
        w.setSpace(sp)
        w.setOutsideBoundaryCondition("Outdoors")
    env = ec.envelope(m, 0.0)
    assert len(env) == 2 and abs(env[0]["d"] - env[1]["d"]) < 0.01 and not ec._coplanar(env[0], env[1])
    per, _ = ec.assign([_el("IfcWindow", -1.2, 1.0, 1.2, 2.0, eid=1)], env)
    assert sum(len(v) for v in per.values()) == 1


def _curtain_wall_ifc(path):
    """A curtain wall with a shape of its own (a 2 x 1.5 m slab 0.1 m thick at y 0) and two glazed panels."""
    from ifcopenshell import api

    f = api.run("project.create_file", version="IFC4")
    project = api.run("root.create_entity", f, ifc_class="IfcProject", name="CW")
    api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "METERS"})
    model = api.run("context.add_context", f, context_type="Model")
    body = api.run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model)
    site = api.run("root.create_entity", f, ifc_class="IfcSite", name="Site")
    storey = api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="L0")
    api.run("aggregate.assign_object", f, relating_object=project, products=[site])
    api.run("aggregate.assign_object", f, relating_object=site, products=[storey])

    def shaped(cls, name, x0, length):
        e = api.run("root.create_entity", f, ifc_class=cls, name=name)
        rep = api.run("geometry.add_wall_representation", f, context=body, length=length, height=1.5, thickness=0.1)
        api.run("geometry.assign_representation", f, product=e, representation=rep)
        m = np.eye(4)
        m[:3, 3] = (x0, -0.1, 1.0)
        api.run("geometry.edit_object_placement", f, product=e, matrix=m)
        return e

    cw = shaped("IfcCurtainWall", "Curtain Wall:X:1", 3.0, 2.0)
    api.run("spatial.assign_container", f, relating_structure=storey, products=[cw])
    panels = [shaped("IfcPlate", f"Panel:{i}", 3.0 + i, 1.0) for i in (0, 1)]
    api.run("aggregate.assign_object", f, relating_object=cw, products=panels)
    f.write(str(path))
    return cw.GlobalId, [p.GlobalId for p in panels]


@pytest.mark.parametrize("how", ["guid", "name"])
def test_rules_method_excludes_a_curtain_wall_with_its_own_shape_by_a_panel(tmp_path, how):
    """extract() records the panels of a curtain wall that has a shape of its own too, so a panel GUID or name takes
    the record, as G9 does."""
    from bim2osm import ifc_openings

    cw, panels = _curtain_wall_ifc(tmp_path / "cw.ifc")
    reg = {"basis_world_columns": [[1, 0], [0, 1]], "origin_in_basis_m": [0, 0], "z_datum_world_m": 0}
    cfg = {"method": "rules", "source": "cw.ifc", "registration": reg,
           "rules": [{"ifc_class": "IfcCurtainWall", "include_regex": [".*"], "host": "wall", "subsurface_type": "FixedWindow"}]}
    project = type("P", (), {"root": tmp_path, "work": tmp_path / "_work", "cfg": {"ifc_openings": cfg}})()
    (rec,) = ifc_openings.extract(project)
    assert rec["ifc_guid"] == cw and sorted(rec["ifc_panels"]) == sorted(panels)
    assert sorted(rec["ifc_panel_names"]) == ["Panel:0", "Panel:1"]
    m = openstudio.model.Model()
    _box(m, 0.0)
    assert ifc_openings.apply(project, m, tmp_path)["compiled_subsurfaces"] == 1
    cfg.update({"exclude_guid": [{"ifc_guid": panels[1], "why": "m"}]} if how == "guid" else {"exclude_regex": ["^Panel:1$"]})
    m = openstudio.model.Model()
    _box(m, 0.0)
    rep = ifc_openings.apply(project, m, tmp_path)
    assert rep["compiled_subsurfaces"] == 0 and rep["excluded_source_objects"] == 1


def test_the_plan_draws_an_excluded_record_apart(monkeypatch, tmp_path):
    """render_plan: an excluded record is grey, not a red X of an unresolved one."""
    import pymupdf

    from bim2osm.ifc_openings import render_plan

    m = openstudio.model.Model()
    _box(m, 0.0)
    calls = []
    real = pymupdf.Page.draw_line
    monkeypatch.setattr(pymupdf.Page, "draw_line", lambda self, *a, **k: calls.append(k.get("color")) or real(self, *a, **k))
    rep = {"records": [{"ifc_id": 1, "status": "excluded", "bounds_xy_m": [1, 1, 2, 2]}], "excluded_source_objects": 1}
    render_plan(m, tmp_path / "plan.png", rep)
    assert (0.8, 0.0, 0.0) not in calls
    rep["records"][0]["status"] = "unresolved"
    render_plan(m, tmp_path / "plan.png", rep)
    assert calls.count((0.8, 0.0, 0.0)) == 2
