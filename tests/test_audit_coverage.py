"""Audit G9 openings coverage, G10 shading coverage (envelope-check of the IFC, WARN) and G11 coplanar overlapping
surfaces (FAIL); the IFC inventory read with several threads gives the same elements as one at a time."""

import json
import math

import numpy as np
import openstudio
import pytest

from bim2osm import audit
from bim2osm import envelope_check as ec
from bim2osm.ifc_openings import add_building_shading


def _box(m, x0=0.0, w=10.0, d=8.0, h=3.0, z=0.0):
    pts = openstudio.Point3dVector([openstudio.Point3d(x0, 0, z), openstudio.Point3d(x0, d, z),
                                    openstudio.Point3d(x0 + w, d, z), openstudio.Point3d(x0 + w, 0, z)])  # facing down
    return openstudio.model.Space.fromFloorPrint(pts, h, m).get()


def _model(two_spaces=False):
    m = openstudio.model.Model()
    a = _box(m)
    if two_spaces:
        b = _box(m, x0=10.0)
        a.matchSurfaces(b)
    return m


def _shade(m, ring, group=None):
    if group is None:
        group = openstudio.model.ShadingSurfaceGroup(m)
        group.setShadingSurfaceType("Building")
    s = openstudio.model.ShadingSurface(openstudio.Point3dVector([openstudio.Point3d(*p) for p in ring]), m)
    s.setShadingSurfaceGroup(group)
    return s


def _g11(m):
    return audit.check_coplanar(m)


FIN = [(5.0, -0.2, 0.0), (5.0, -1.2, 0.0), (5.0, -1.2, 3.0), (5.0, -0.2, 3.0)]  # a fin in front of the south wall


def test_g11_catches_a_double_faced_fin_drawn_in_one_plane():
    m = _model()
    group = openstudio.model.ShadingSurfaceGroup(m)
    _shade(m, FIN, group)
    _shade(m, FIN[::-1], group)  # the back face in the same plane: SketchUp cannot draw both
    g = _g11(m)
    assert g["verdict"] == "FAIL" and g["n_bad"] == 1
    assert g["items"][0]["overlap_m2"] == pytest.approx(3.0, abs=0.02)
    assert audit.audit(m, None, None, require_g1=False)["approved"] is False


def test_a_fin_gets_one_face_and_energyplus_mirrors_it():
    m = _model()
    m.getOutputDiagnostics().addKey("DoNotMirrorDetachedShading")  # e.g. left by the site neighbours
    rec = {"name": "fin", "kind": "fin", "ifc_id": 7, "transmittance": 0.0, "polygons": [FIN]}
    rep = add_building_shading(m, [rec])
    assert rep["surfaces"] == 1  # no back face: EnergyPlus's mirrored copy casts the other way (modeller 2026-12-18)
    assert "DoNotMirrorDetachedShading" not in list(m.getOutputDiagnostics().keys())
    assert _g11(m)["verdict"] == "PASS"


def test_g11_catches_two_coplanar_overlapping_shades_and_passes_them_trimmed():
    panel = lambda x0, x1: [(x0, -2.0, 0.5), (x1, -2.0, 0.5), (x1, -2.0, 2.5), (x0, -2.0, 2.5)]  # screens in y = -2
    m = _model()
    _shade(m, panel(1.0, 4.05))
    _shade(m, panel(4.0, 7.0))  # 5 cm over the first one at the joint
    g = _g11(m)
    assert g["verdict"] == "FAIL" and g["items"][0]["overlap_m2"] == pytest.approx(0.1, abs=0.01)
    m = _model()  # the compiler trims the second panel (drop_coplanar_overlaps)
    recs = [{"name": f"s{i}", "kind": "screen", "ifc_id": i, "transmittance": 0.5, "polygons": [p]}
            for i, p in enumerate((panel(1.0, 4.05), panel(4.0, 7.0)))]
    add_building_shading(m, recs)
    assert _g11(m)["verdict"] == "PASS"


def test_g11_passes_edge_touching_and_sub_millimetre_slivers():
    m = _model()
    _shade(m, [(1.0, -2.0, 0.5), (4.0, -2.0, 0.5), (4.0, -2.0, 2.5), (1.0, -2.0, 2.5)])
    _shade(m, [(4.0, -2.0, 0.5), (7.0, -2.0, 0.5), (7.0, -2.0, 2.5), (4.0, -2.0, 2.5)])  # shares an edge
    _shade(m, [(6.9995, -2.0, 0.5), (9.0, -2.0, 0.5), (9.0, -2.0, 2.5), (6.9995, -2.0, 2.5)])  # 0.5 mm over
    _shade(m, [(1.0, -2.0005, 2.5), (4.0, -2.0005, 2.5), (4.0, -2.0005, 3.0), (1.0, -2.0005, 3.0)])  # 0.5 mm off
    assert _g11(m)["verdict"] == "PASS"


def test_g11_passes_adjacent_pairs_and_subsurfaces_on_their_host():
    m = _model(two_spaces=True)
    wall = next(s for s in m.getSurfaces() if s.outsideBoundaryCondition() == "Surface" and s.surfaceType() == "Wall")
    other = wall.adjacentSurface().get()
    x = wall.vertices()[0].x()
    sub = openstudio.model.SubSurface(openstudio.Point3dVector([openstudio.Point3d(x, y, z) for y, z in
                                                                ((2, 2.1), (2, 0.0), (3, 0.0), (3, 2.1))]), m)
    if sub.outwardNormal().dot(wall.outwardNormal()) < 0:
        sub.setVertices(openstudio.reverse(sub.vertices()))
    sub.setSurface(wall)
    mirror = openstudio.model.SubSurface(openstudio.reverse(sub.vertices()), m)
    mirror.setSurface(other)
    sub.setAdjacentSubSurface(mirror)
    window = openstudio.model.SubSurface(openstudio.Point3dVector([openstudio.Point3d(x0, 0, z) for x0, z in
                                                                   ((2, 2), (2, 1), (4, 1), (4, 2))]), m)
    south = next(s for s in m.getSurfaces() if s.outsideBoundaryCondition() == "Outdoors" and s.surfaceType() == "Wall"
                 and abs(s.outwardNormal().y() + 1) < 1e-6 and min(p.x() for p in s.vertices()) < 1)  # x 0-10
    if window.outwardNormal().dot(south.outwardNormal()) < 0:
        window.setVertices(openstudio.reverse(window.vertices()))
    window.setSurface(south)
    g = _g11(m)
    assert g["verdict"] == "PASS", g["items"]
    assert g["surfaces_compared"] == len(m.getSurfaces()) + 3


def test_g11_rule_on_plain_planes():
    sq = lambda z, x0=0.0: [(x0, 0, z), (x0 + 1, 0, z), (x0 + 1, 1, z), (x0, 1, z)]
    found = audit.coplanar_overlaps([("a", sq(0.0), set()), ("b", sq(0.0005, 0.5)[::-1], set()),
                                     ("c", sq(0.01), set()), ("d", sq(0.0, 0.5), {"a"})])
    assert sorted((a, b) for a, b, _ in found) == [("a", "b"), ("b", "d")]  # c is 1 cm above; a-d excluded
    t = math.radians(45)  # a wall at 45 deg, its twin turned 0.1 deg: compared although their main axes differ
    wall = lambda a: [(0, 0, 0), (math.cos(a) * 4, math.sin(a) * 4, 0), (math.cos(a) * 4, math.sin(a) * 4, 3), (0, 0, 3)]
    assert len(audit.coplanar_overlaps([("w1", wall(t), set()), ("w2", wall(t + math.radians(0.01)), set())])) == 1


def test_g11_compares_nearly_equal_planes_far_from_the_origin():
    """A wall at x 1000-1004 m and its twin turned 0.01 deg about its middle: <= 0.35 mm apart, but plane offsets
    0.17 m apart (cells of 1 cm would never compare them)."""
    def wall(deg):
        a, c = math.radians(deg), (1002.0, 0.0)
        rot = lambda x: (c[0] + (x - c[0]) * math.cos(a), c[1] + (x - c[0]) * math.sin(a))
        return [(*rot(1000.0), 0.0), (*rot(1004.0), 0.0), (*rot(1004.0), 3.0), (*rot(1000.0), 3.0)]

    found = audit.coplanar_overlaps([("a", wall(0.0), set()), ("b", wall(0.01)[::-1], set())])
    assert [(a, b) for a, b, _ in found] == [("a", "b")] and found[0][2] == pytest.approx(12.0, abs=0.01)


def test_g11_overlap_wider_than_1_mm_counts_and_a_contact_within_1_mm_does_not():
    strip = lambda x0, x1: [(x0, 0, 0), (x1, 0, 0), (x1, 3, 0), (x0, 3, 0)]
    found = audit.coplanar_overlaps([("a", strip(0.0, 2.0), set()), ("b", strip(1.9985, 4.0), set())])
    assert len(found) == 1 and found[0][2] == pytest.approx(0.0045, abs=1e-5)  # 1.5 mm x 3 m
    assert not audit.coplanar_overlaps([("a", strip(0.0, 2.0), set()), ("b", strip(1.9991, 4.0), set())])  # 0.9 mm


# ---------------------------------------------------------------- G9 / G10

def _rows(statuses, orient="S", area=2.0, covered=None):
    return [{"orient": orient, "ifc_ids": str(i), "ifc_names": f"W{i}", "status": s, "ifc_area_m2": area,
             "model_area_m2": area * (covered if covered is not None else {"ok": 1.0, "partial": 0.5, "missing": 0.0}[s]),
             "covered": covered if covered is not None else {"ok": 1.0, "partial": 0.5, "missing": 0.0}[s]}
            for i, s in enumerate(statuses)]


def _shading(statuses):
    return [{"ifc_id": i, "name": f"S{i}", "cls": "IfcSlab", "status": s, "covered_share": 1.0 if s == "covered" else 0.4}
            for i, s in enumerate(statuses)]


def test_g9_g10_verdicts():
    cov = {"rows": {"openings": _rows(["ok", "ok"]), "shading": _shading(["covered"])}}
    assert audit.check_opening_coverage(cov)["verdict"] == "PASS"
    assert audit.check_shading_coverage(cov)["verdict"] == "PASS"
    cov = {"rows": {"openings": _rows(["ok"] * 9 + ["missing"]), "shading": _shading(["covered", "partial"])}}
    g9, g10 = audit.check_opening_coverage(cov), audit.check_shading_coverage(cov)
    assert g9["verdict"] == "WARN" and g9["items"] == [{"ifc_ids": "9", "name": "W9", "orientation": "S",
                                                        "status": "missing", "covered": 0.0}]
    assert g9["coverage_by_orientation"]["S"]["covered"] == pytest.approx(0.9) and g9["orientations_below"] == []
    assert g10["verdict"] == "WARN" and [r["status"] for r in g10["items"]] == ["partial"]
    # every opening ok but the orientation below 90 %: still a warning
    cov = {"rows": {"openings": _rows(["ok"] * 3, covered=0.92) + _rows(["ok"], orient="E", covered=0.5), "shading": []}}
    cov["rows"]["openings"][-1]["status"] = "ok"
    g9 = audit.check_opening_coverage(cov)
    assert g9["verdict"] == "WARN" and g9["orientations_below"] == ["E"] and not g9["items"]
    na = audit.check_opening_coverage("no IFC")
    assert na["verdict"] == "n/a" and na["reason"] == "no IFC" and audit.check_shading_coverage("no IFC")["verdict"] == "n/a"
    assert audit.check_shading_coverage({"error": "boom"})["verdict"] == "WARN"


def test_g9_g10_never_change_the_approval(tmp_path):
    m = _model()
    cov = {"rows": {"openings": _rows(["missing"]), "shading": _shading(["missing"])}}
    report = audit.audit(m, None, tmp_path, coverage=cov, require_g1=False)
    verdict = {c["id"]: c["verdict"] for c in report["checks"]}
    assert report["approved"] and verdict["G9"] == verdict["G10"] == "WARN" and verdict["G11"] == "PASS"
    md = audit.write(report, tmp_path).read_text()
    assert "| G9 Openings coverage |" in md and "1 of 1 not ok; below 90%: S" in md
    report = audit.audit(m, None, tmp_path, require_g1=False)
    assert report["approved"] and {c["id"]: c["verdict"] for c in report["checks"]}["G9"] == "n/a"
    assert audit.NOT_MEASURED in audit.write(report, tmp_path).read_text()


def test_audit_tables_show_checks_without_g1_fields(tmp_path):
    """The F3.1 page and the model report read audit.json: an n/a check and the item counts."""
    m = _model()
    report = audit.audit(m, None, tmp_path, coverage={"rows": {"openings": _rows(["ok", "partial"]), "shading": []}}, require_g1=False)
    assert [audit.detail(c) for c in report["checks"] if c["id"] in ("G9", "G10", "G11")] == \
        ["1 of 2 not ok; below 90%: S", "0 of 0 not covered", "0"]
    assert audit.detail(audit.check_opening_coverage("why")) == "why"


# ---------------------------------------------------------------- with the synthetic IFC

def _registered_project(root, synthetic_ifc):
    """The synthetic IFC in a project with an explicit registration (IFC world -> building frame), no ifcplan run."""
    from fixtures.synthetic_ifc import ORIGIN, ROTATION_DEG

    from bim2osm.extract import Project

    (root / "inputs" / "ifc").mkdir(parents=True)
    (root / "inputs" / "ifc" / "model.ifc").write_bytes(synthetic_ifc.read_bytes())
    t = math.radians(ROTATION_DEG)
    basis = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    reg = {"basis_world_columns": basis.tolist(), "origin_in_basis_m": (np.asarray(ORIGIN) @ basis).tolist(),
           "z_datum_world_m": 0.0}
    cfg = {"name": "synthetic", "levels": [{"name": "N00", "height": 3.0}], "north_axis": 0.0,
           "ifc_openings": {"source": "inputs/ifc/model.ifc", "registration": reg}}
    (root / "project.json").write_text(json.dumps(cfg))
    return Project.load(root)


def _building(window: bool) -> openstudio.model.Model:
    """The synthetic building, one space per storey to its outer faces, with or without the IFC window on the south wall."""
    m = openstudio.model.Model()
    _box(m, w=16.0, d=10.0).matchSurfaces(_box(m, w=16.0, d=10.0, z=3.0))
    if window:
        south = next(s for s in m.getSurfaces() if s.surfaceType() == "Wall" and abs(s.outwardNormal().y() + 1) < 1e-6
                     and min(p.z() for p in s.vertices()) < 1)
        sub = openstudio.model.SubSurface(openstudio.Point3dVector([openstudio.Point3d(x, 0, z) for x, z in
                                                                    ((3, 2.1), (3, 0.9), (5, 0.9), (5, 2.1))]), m)
        if sub.outwardNormal().dot(south.outwardNormal()) < 0:
            sub.setVertices(openstudio.reverse(sub.vertices()))
        sub.setSurface(south)
    return m


def test_g9_g10_from_the_synthetic_ifc(synthetic_ifc, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # the inventory cache of this test only
    project = _registered_project(tmp_path / "p", synthetic_ifc)
    for window, expected in ((True, "PASS"), (False, "WARN")):
        osm_path = tmp_path / f"window-{window}.osm"
        _building(window).save(openstudio.path(str(osm_path)), True)
        cov = audit.measure_coverage(project, osm_path)
        assert (project.work / "agent" / "envelope" / "openings.csv").exists()
        m = openstudio.model.Model.load(openstudio.path(str(osm_path))).get()
        report = audit.audit(m, None, tmp_path, coverage=cov, require_g1=False)
        g = {c["id"]: c for c in report["checks"]}
        assert g["G9"]["verdict"] == expected and g["G9"]["openings"] == 1, g["G9"]
        assert g["G10"]["verdict"] == "PASS" and report["approved"]
    assert g["G9"]["items"][0]["status"] == "missing" and g["G9"]["items"][0]["orientation"] == "S"


def test_envelope_check_rewrites_an_empty_csv(synthetic_ifc, tmp_path, monkeypatch):
    """No rows: the CSV of a previous run is emptied, never left beside the new summary.json."""
    from bim2osm import viewer

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    project = _registered_project(tmp_path / "p", synthetic_ifc)
    osm_path = tmp_path / "b.osm"
    _building(True).save(openstudio.path(str(osm_path)), True)
    env = project.work / "agent" / "envelope"
    env.mkdir(parents=True)
    for name in ("openings-extra.csv", "shading.csv"):
        (env / name).write_text("ifc_id,status\n99,missing\n", encoding="utf-8-sig")
    res = ec.run(project, osm_path)
    assert not res["rows"]["shading"] and res["openings"]["extra_model_subsurfaces"] == 0
    for name in ("openings-extra.csv", "shading.csv"):
        assert (env / name).read_text(encoding="utf-8-sig") == "" and viewer._rows(env / name) == []


def test_g9_g10_not_applicable_or_warn(synthetic_ifc, tmp_path):
    from bim2osm.extract import Project

    project = _registered_project(tmp_path / "p", synthetic_ifc)
    (project.root / "inputs" / "ifc" / "model.ifc").unlink()
    cov = audit.measure_coverage(Project.load(project.root), tmp_path / "x.osm")
    assert cov == {"error": "IFC file not found: model.ifc"}  # configured but not measurable: a warning, not n/a
    g9 = audit.check_opening_coverage(cov)
    assert g9["verdict"] == "WARN" and g9["reason"] == "IFC file not found: model.ifc"
    cfg = json.loads((project.root / "project.json").read_text())
    cfg["ifc_openings"] = {"rules": []}  # configured, but no registration and no ifcplan run
    (project.root / "project.json").write_text(json.dumps(cfg))
    cov = audit.measure_coverage(Project.load(project.root), tmp_path / "x.osm")
    assert cov["error"].startswith("no IFC registration") and audit.check_shading_coverage(cov)["verdict"] == "WARN"
    (project.root / "project.json").write_text(json.dumps({"name": "plain", "levels": [{"name": "N00", "height": 3.0}]}))
    why = audit.measure_coverage(Project.load(project.root), tmp_path / "x.osm")
    assert isinstance(why, str) and "no ifc_openings" in why


def test_inventory_with_threads_equals_one_at_a_time(synthetic_ifc, tmp_path, monkeypatch):
    basis, origin = np.eye(2), np.zeros(2)
    one = ec._in_order(ec.read([synthetic_ifc], basis, origin, 0.0, threads=1))
    many = ec._in_order(ec.read([synthetic_ifc], basis, origin, 0.0, threads=4))
    assert [e["id"] for e in one] == [e["id"] for e in many] and len(one) == 12
    for a, b in zip(one, many, strict=True):
        assert {k: v for k, v in a.items() if k not in ("pts", "faces")} == {k: v for k, v in b.items() if k not in ("pts", "faces")}
        assert np.array_equal(a["faces"], b["faces"]) and np.allclose(a["pts"], b["pts"], atol=1e-5)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # the cache keeps its key and format: {key, elements}
    project = _registered_project(tmp_path / "p", synthetic_ifc)
    els = ec.inventory(project)
    cached = list((tmp_path / "home" / ".cache" / "bim2osm" / "ifc-inventory").glob("*.pkl"))
    assert len(cached) == 1 and ec.inventory(project, cached_only=True)[0]["id"] == els[0]["id"]


def test_the_viewer_reads_the_coverage_the_audit_wrote_in_the_compile_copy(tmp_path):
    """`run --from 2.3` audits the compile copy: its envelope-check is the one of the delivered OSM."""
    import re
    import shutil

    from fixtures import viewer_case

    from bim2osm import viewer

    p = viewer_case.project(tmp_path / "p")
    osm = p.layout.revisions("3.1") / "r2" / f"{viewer_case.NAME}.osm"
    work = p.layout.compile_copy / p.layout.work.name
    (work / "B").mkdir(parents=True)
    shutil.copy(osm, work / "B" / "building.osm")
    shutil.move(p.work / "agent", work / "agent")
    page = viewer.write(p, osm=osm, out=tmp_path / "v.html")["out"].read_text(encoding="utf-8")
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.DOTALL)[1])
    assert not any(m[0].startswith("coverage") for m in data["missing"]), data["missing"]
    shutil.rmtree(work / "agent")
    page = viewer.write(p, osm=osm, out=tmp_path / "v.html")["out"].read_text(encoding="utf-8")
    assert '"coverage"' in page


def test_inventory_reads_what_the_iterator_left_out(synthetic_ifc, monkeypatch):
    """An iterator that stops early (an internal error): the missing elements are read one at a time."""
    import ifcopenshell.geom

    create = ifcopenshell.geom.create_shape

    class Partial:
        def __init__(self, settings, f, threads, include):
            self.settings, self.els, self.k = settings, include[: len(include) // 2], 0

        def initialize(self):
            return True

        def get(self):
            return create(self.settings, self.els[self.k])

        def next(self):
            self.k += 1
            return self.k < len(self.els)

    one = ec._in_order(ec.read([synthetic_ifc], np.eye(2), np.zeros(2), 0.0, threads=1))
    monkeypatch.setattr(ifcopenshell.geom, "iterator", Partial)
    got = ec._in_order(ec.read([synthetic_ifc], np.eye(2), np.zeros(2), 0.0, threads=4))
    assert [e["id"] for e in got] == [e["id"] for e in one] and len(got) == 12
    assert all(np.array_equal(a["pts"], b["pts"]) for a, b in zip(one, got, strict=True))


def test_inventory_falls_back_to_one_at_a_time_when_the_iterator_cannot_start(synthetic_ifc, monkeypatch):
    import ifcopenshell.geom

    class Dead:
        def __init__(self, *args, **kwargs):
            pass

        def initialize(self):
            return False

    monkeypatch.setattr(ifcopenshell.geom, "iterator", Dead)
    els = ec._in_order(ec.read([synthetic_ifc], np.eye(2), np.zeros(2), 0.0, threads=4))
    assert len(els) == 12 and all(len(e["pts"]) for e in els)  # not an empty inventory cached silently


def test_g10_counts_an_element_within_the_spaces_as_not_a_shade_and_a_hand_removal_as_declined():
    """2026-12-19: a wall the compile dropped as lying within the spaces is not a shade; a tree the modeller removed
    in SketchUp (bim2osm handedits) is the modeller's decision. Neither leaves G10 at WARN."""
    from bim2osm.audit import check_shading_coverage

    rows = [{"ifc_id": 9, "name": "Basic Wall:US-12:1", "cls": "IfcWall", "status": "missing", "covered_share": 0.0},
            {"ifc_id": 8, "name": "Tree", "cls": "IfcGeographicElement", "status": "missing", "covered_share": 0.0},
            {"ifc_id": 7, "name": "Fin", "cls": "IfcWall", "status": "covered", "covered_share": 1.0}]
    cov = {"rows": {"shading": rows, "openings": []}}
    assert check_shading_coverage(cov)["verdict"] == "WARN"
    c = check_shading_coverage(cov, {"9"}, {"8"})
    assert c["verdict"] == "PASS" and c["not_a_shade"][0]["ifc_id"] == 9 and c["declined"][0]["ifc_id"] == 8
