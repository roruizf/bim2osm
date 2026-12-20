"""D20 geometry audit: approves a clean model, catches near-coincident vertices and broken adjacency."""

import json

from shapely.geometry import box

from bim2osm import audit
from bim2osm.extract import Project
from bim2osm.schema import build


def _ring(poly):
    return [list(c) for c in poly.exterior.coords[:-1]]


def _model(tmp_path):
    levels = {"L1": {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []},
              "L2": {"outline": _ring(box(0, 0, 12, 10)), "inside_faces": [], "separate_faces": []}}
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    project = Project(root=tmp_path, cfg={"levels": [{"name": "L1", "height": 3.0}, {"name": "L2", "height": 3.0}],
                                                 "base_floor": "L1"})
    return build(project)["osm"]


def test_audit_approves_clean_model(tmp_path):
    report = audit.audit(_model(tmp_path), None, tmp_path / "sim", require_g1=False)
    assert report["approved"], [c for c in report["checks"] if c["verdict"] == "FAIL"]


def test_audit_catches_near_vertices_and_broken_adjacency(tmp_path):
    import openstudio

    osm = _model(tmp_path)
    s = next(x for x in osm.getSurfaces() if x.outsideBoundaryCondition() == "Surface")
    vs = list(s.vertices())
    vs[0] = openstudio.Point3d(vs[0].x() + 0.0004, vs[0].y(), vs[0].z())  # 0.4 mm off
    s.setVertices(openstudio.Point3dVector(vs))
    verdict = {c["id"]: c["verdict"] for c in audit.audit(osm, None, tmp_path / "sim", require_g1=False)["checks"]}
    assert verdict["G6"] == "FAIL" and verdict["G3"] == "PASS"  # 0.4 mm: within adjacency tolerance
    vs[0] = openstudio.Point3d(vs[0].x() + 0.05, vs[0].y(), vs[0].z())  # 5 cm: the pair no longer matches
    s.setVertices(openstudio.Point3dVector(vs))
    verdict = {c["id"]: c["verdict"] for c in audit.audit(osm, None, tmp_path / "sim", require_g1=False)["checks"]}
    assert verdict["G3"] == "FAIL"


def test_audit_without_weather_file_is_not_approved(tmp_path):
    """G1 needs the EPW: with none the model is not approved (G1 FAIL, not run), the rest still checked."""
    report = audit.audit(_model(tmp_path), None, tmp_path / "sim")
    g1 = report["checks"][0]
    assert (g1["id"], g1["verdict"], g1["status"]) == ("G1", "FAIL", audit.G1_NOT_RUN)
    assert report["approved"] is False and audit.detail(g1) == audit.G1_NOT_RUN
    assert {c["id"] for c in report["checks"]} >= {"G2", "G11"}
