"""E4 on real data: example operations on a real ifc-areas draft (case ifc-areas-draft; ids and areas are the
test fixture, not the modeller's cuts), reproduction by hash in separate processes, and a valid OSM afterwards."""

import json
import subprocess
import sys

import pytest
from conftest import case

from bim2osm import engine
from bim2osm.operations import apply, load_draft, model_hash

OPS = [
    {"id": "op-001", "op": "split", "targets": ["L0"],
     "polyline": [[-1.0, 85.5], [144.9, 85.5], [144.9, 158.0]],
     "names": [{"name": "L0-rest", "at": [50, 40]}, {"name": "L0-northwest", "at": [50, 120]}],
     "origin": {"kind": "test"}},
    {"id": "op-002", "op": "split", "targets": ["L0-rest"],
     "polygon": [[0.0, 0.0], [12.65, 0.0], [12.65, 30.48], [0.0, 30.48]],
     "names": [{"name": "ADM-A", "at": [6, 15]}], "origin": {"kind": "test"}},
    {"id": "op-003", "op": "set_height", "target": "ADM-A", "floor_to_ceiling": 6.1,
     "origin": {"kind": "test"}},
    {"id": "op-004", "op": "split", "targets": "auto",
     "polyline": [[144.8, 100.0], [218.0, 100.0]], "origin": {"kind": "test", "note": "overshoot"}},
]


@pytest.fixture(scope="module")
def applied():
    draft = case("ifc-areas-draft") / "draft.dfjson"
    if not draft.exists():
        pytest.skip(f"case 'ifc-areas-draft': {draft} not present (run bim2osm extract)")
    return apply(load_draft(draft), OPS), draft


@pytest.mark.realdata
def test_real_draft_ops_apply_and_conserve_area(applied):
    (model, results), _ = applied
    assert [r.status for r in results] == ["applied"] * 4
    rooms = {r.identifier: r for b in model.buildings for s in b.unique_stories for r in s.room_2ds}
    assert set(rooms) == {"L0-northwest", "L0-rest-1-1", "L0-rest-1-2", "ADM-A"}
    assert sum(r.floor_area for r in rooms.values()) == pytest.approx(31405.84, abs=0.01)
    assert rooms["ADM-A"].floor_area == pytest.approx(385.57, abs=0.01)  # = IFC area ADM - PISO 0
    assert rooms["ADM-A"].floor_to_ceiling_height == 6.1


@pytest.mark.realdata
def test_real_draft_ops_reproducible_across_processes(applied):
    (model, _), draft = applied
    code = (
        "import json,sys; from pathlib import Path;"
        "from bim2osm.operations import apply, load_draft, model_hash;"
        f"ops=json.loads({json.dumps(json.dumps(OPS))});"
        f"m,_=apply(load_draft(Path({str(draft)!r})), ops);"
        "print(model_hash(m))"
    )
    hashes = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             check=True).stdout.strip() for _ in range(2)}
    assert hashes == {model_hash(model)}


@pytest.mark.realdata
def test_real_draft_applied_model_translates(applied):
    (model, _), _ = applied
    osm = engine.to_openstudio(model, north_axis=76.349)
    assert len(osm.getSpaces()) == 4
    assert osm.getBuilding().floorArea() == pytest.approx(31405.84, abs=0.05)
    assert osm.getBuilding().northAxis() == pytest.approx(76.349)
