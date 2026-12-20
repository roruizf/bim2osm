"""G1 explained: each EnergyPlus geometry warning with its surface, space and a location image."""

import json
from pathlib import Path

import pytest
from shapely.geometry import box

from bim2osm import audit
from bim2osm.extract import Project
from bim2osm.schema import build

EPW = Path("/usr/local/openstudio-3.11.0/Examples/compact_osw/files/srrl_2013_amy.epw")


def _faulty(tmp_path):
    """Two storeys; a window wider than its wall (CHKSBS) and a collinear vertex on an exposed roof."""
    import openstudio

    ring = [list(c) for c in box(0, 0, 10, 6).exterior.coords[:-1]]
    levels = {lv: {"outline": ring, "inside_faces": [], "separate_faces": []} for lv in ("L1", "L2")}
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    project = Project(root=tmp_path, cfg={"levels": [{"name": "L1", "height": 3.0}, {"name": "L2", "height": 3.0}],
                                                 "base_floor": "L1"})
    osm = build(project)["osm"]
    south = next(s for s in osm.getSurfaces() if s.surfaceType() == "Wall" and s.outsideBoundaryCondition() == "Outdoors"
                 and abs(s.outwardNormal().y() + 1) < 1e-6 and s.space().get().nameString().startswith("L1"))
    t = south.space().get().transformation().inverse()
    win = openstudio.model.SubSurface(t * openstudio.Point3dVector([
        openstudio.Point3d(x, 0, z) for x, z in ((-1, 2.0), (-1, 1.0), (3, 1.0), (3, 2.0))]), osm)
    win.setSurface(south)
    win.setName("Wide window")
    roof = next(s for s in osm.getSurfaces() if s.surfaceType() == "RoofCeiling" and s.outsideBoundaryCondition() == "Outdoors")
    vs = list(roof.vertices())
    a, b = vs[0], vs[1]
    mid = openstudio.Point3d((a.x() + b.x()) / 2, (a.y() + b.y()) / 2, (a.z() + b.z()) / 2)
    roof.setVertices(openstudio.Point3dVector([a, mid, *vs[1:]]))
    return osm, south.nameString(), roof.nameString()


def test_blocks_name_surface_space_and_code(tmp_path):
    osm, wall, roof = _faulty(tmp_path)
    chk = audit.explain_block(
        "   ** Warning ** Base surface does not surround subsurface (CHKSBS), Overlap Status=Partial-Overlap\n"
        "   **   ~~~   **   The base surround errors occurred 1 times.\n"
        f'   **   ~~~   ** Surface "{wall.upper()}" overlaps SubSurface "WIDE WINDOW"', osm)
    assert chk["code"] == "CHKSBS" and chk["surface"] == wall and chk["subsurface"] == "WIDE WINDOW"
    assert chk["space"].startswith("L1") and chk["what"] == "subsurface outside its wall"
    col = audit.explain_block(f'   ** Warning ** CheckConvexity: Surface="{roof.upper()}", vertex 2 is colinear with previous and next.', osm)
    assert (col["code"], col["surface"], col["what"]) == ("CheckConvexity", roof, "collinear vertex (removed by EnergyPlus)")
    assert col["vertex"] == 2
    report = {"approved": False, "spaces": 2, "surfaces": 12, "checks": [
        {"id": "G1", "name": "EnergyPlus", "criterion": "", "verdict": "FAIL", "status": "Success", "severe": 0,
         "geometry_warnings": ["a", "b"], "geometry_details": [chk, col]}]}
    audit.explain_images(osm, report["checks"][0]["geometry_details"], tmp_path)
    assert (tmp_path / "g1-01.png").exists() and (tmp_path / "g1-02.png").exists()
    md = audit.write(report, tmp_path).read_text()
    assert f"| CHKSBS | {wall} / WIDE WINDOW | {chk['space']} | subsurface outside its wall | g1-01.png |" in md
    assert f"| CheckConvexity | {roof} |" in md


@pytest.mark.energyplus
@pytest.mark.skipif(not EPW.exists(), reason="EPW bundled with OpenStudio not found")
def test_energyplus_warnings_are_explained(tmp_path):
    osm, wall, roof = _faulty(tmp_path)
    g1 = audit.check_energyplus(osm, EPW, tmp_path / "sim", days=1)
    found = {(d["code"], d["surface"]) for d in g1["geometry_details"]}
    assert ("CHKSBS", wall) in found
    assert ("CheckConvexity", roof) in found
    assert all(d["space"] for d in g1["geometry_details"] if d["surface"] in (wall, roof))
