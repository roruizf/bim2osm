"""verify --floor-areas: drawn floor polygons of the model against a reference OSM; the reference's
Space.floorArea is reported but never used (a reference model can carry area values that are not its floors)."""

import json

import openstudio
import pytest

from bim2osm.cli import main
from bim2osm.extract import Project
from bim2osm.verify import floor_areas


def _space(model, name, x0, y0, x1, y1, z=0.0):
    floor = openstudio.Point3dVector([openstudio.Point3d(x0, y0, z), openstudio.Point3d(x0, y1, z),
                                      openstudio.Point3d(x1, y1, z), openstudio.Point3d(x1, y0, z)])
    sp = openstudio.model.Space.fromFloorPrint(floor, 3.0, model).get()
    sp.setName(name)
    return sp


def _models(tmp_path):
    ours = openstudio.model.Model()
    _space(ours, "0.01-Office", 0, 0, 5, 4)
    _space(ours, "0.02-Meeting", 5, 0, 10, 4)
    _space(ours, "1.01-Office", 0, 0, 10, 4, z=3.0)
    ours.save(openstudio.path(str(tmp_path / "work/B/building.osm")), True)
    ref = openstudio.model.Model()
    a = _space(ref, "Office A", 0, 0, 5, 4)
    floor = next(s for s in a.surfaces() if s.surfaceType() == "Floor")
    twin = openstudio.model.Surface(floor.vertices(), ref)  # a duplicated floor: floorArea counts it twice
    twin.setSpace(a)
    _space(ref, "Meeting B", 5.5, 0, 10, 4)  # drawn 10 % smaller than ours
    _space(ref, "Upper", 0, 0, 10, 4, z=3.0)
    ref.save(openstudio.path(str(tmp_path / "ref.osm")), True)
    return tmp_path / "ref.osm"


def test_floor_polygons_not_the_floor_area_field(tmp_path, capsys):
    (tmp_path / "work/B").mkdir(parents=True)
    ref = _models(tmp_path)
    r = floor_areas(Project(root=tmp_path, cfg={}), ref)
    rows = {x["reference_space"]: x for x in r["spaces"]}
    office = rows["Office A"]
    assert office["reference_floor_m2"] == pytest.approx(20.0)  # the union of its floors, not 40
    assert office["reference_floorArea_field_m2"] == pytest.approx(40.0)
    assert office["model_space"] == "0.01-Office" and office["delta_pct"] == pytest.approx(0.0)
    assert rows["Meeting B"]["model_space"] == "0.02-Meeting" and rows["Meeting B"]["delta_pct"] == pytest.approx(11.1, abs=0.1)
    assert rows["Upper"]["model_space"] == "1.01-Office" and rows["Upper"]["iou"] == pytest.approx(1.0)
    assert r["field_differs"] == ["Office A"] and r["beyond_tolerance"] == ["Meeting B"] and r["unmatched"] == []
    assert r["levels"]["0.00"] == {"reference_m2": 38.0, "model_m2": 40.0, "delta_pct": 5.26}
    assert json.loads((tmp_path / "work/B/verify-floor-areas.json").read_text())["basis"].startswith("drawn Floor polygons")
    (tmp_path / "project.json").write_text(json.dumps({"reference_osm": "ref.osm"}))
    assert main(["verify", str(tmp_path), "--floor-areas"]) == 0
    out = capsys.readouterr().out
    assert "3 reference spaces: 0 without a model space, 1 beyond 2 %, floorArea field differs" in out
