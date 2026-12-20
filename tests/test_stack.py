"""D17 building shell: families, setback, below-grade overhang, buried roof, simplification."""

import itertools
import json
from collections import Counter

import ezdxf
import pytest
from shapely.geometry import Polygon, box

from bim2osm.extract import Project
from bim2osm.stack import build_stack, families, simplify_outline, visvalingam


def _floor_dxf(path, poly):
    doc = ezdxf.new()
    msp = doc.modelspace()
    cs = list(poly.exterior.coords)
    for a, b in itertools.pairwise(cs):
        msp.add_line(a, b, dxfattribs={"layer": "A-WALL-____-MCUT"})
    doc.saveas(path)


def test_families_by_consecutive_overlap():
    sil = {"B": box(0, 0, 10, 10), "0": box(0, 0, 20, 10), "1": box(0, 0, 20, 10.1), "2": box(0, 0, 10, 10)}
    assert families(sil, ["B", "0", "1", "2"], 0.92) == {"F1": ["B"], "F2": ["0", "1"], "F3": ["2"]}


def test_simplification_removes_pilasters_and_keeps_area():
    poly = box(0, 0, 30, 10)
    for x in (5, 10, 15, 20, 25):  # 0.4 x 0.3 pilasters on one facade
        poly = poly.union(box(x, -0.3, x + 0.4, 0))
    simple, info = simplify_outline(poly, 0.7)
    assert info["applied"] and len(simple.exterior.coords) - 1 == 4
    assert simple.area == pytest.approx(300.0, abs=0.5)
    chamfer = Polygon([(0, 0), (30, 0), (30, 9.8), (29.8, 10), (0, 10)])
    out, removed = visvalingam(chamfer, 1.5)  # the chamfer vertex spans a 1.0 m² triangle
    assert removed == 1 and len(out.exterior.coords) - 1 == 4


def test_stack_setback_basement_overhang_and_buried_roof(tmp_path):
    (tmp_path / "work").mkdir()
    shapes = {"S2": box(0, 0, 10, 10),        # deep basement, smaller
              "S1": box(0, 0, 20, 10),        # basement overhangs S2 -> rests on the ground
              "P0": box(0, 0, 20, 10),
              "P1": box(0, 0, 10, 10)}        # setback: half of P0's roof is exposed
    floors = []
    for name, poly in shapes.items():
        _floor_dxf(tmp_path / "work" / f"{name}.dxf", poly)
        floors.append({"name": name, "dxf": f"work/{name}.dxf", "height": 3.0})
    project = Project(root=tmp_path, cfg={"floors": floors, "base_floor": "P0",
                                                  "stack": {"family_iou": 0.92}})
    r = build_stack(project)
    s = r["summary"]
    assert [f["floors"] for f in s["families"].values()] == [["S2"], ["S1", "P0"], ["P1"]]
    kinds = Counter((x.surfaceType(), x.outsideBoundaryCondition()) for x in r["osm"].getSurfaces())
    assert kinds[("Floor", "Outdoors")] == 0       # S1's overhang is below grade: ground
    assert kinds[("Floor", "Ground")] >= 2
    assert kinds[("RoofCeiling", "Outdoors")] >= 2  # P0 exposed half + P1 roof
    assert sum(x.floorArea() for x in r["osm"].getSpaces()) == pytest.approx(100 + 200 + 200 + 100, abs=0.5)
    assert json.loads((tmp_path / "work" / "stack" / "families.json").read_text())["spaces"] == s["spaces"]
