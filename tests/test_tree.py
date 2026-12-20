"""D16 workflow on a synthetic project: split the plate, split a child, close a branch, render."""

import json
from types import SimpleNamespace

import ezdxf
import pytest
from shapely.geometry import box

from bim2osm import engine, tree


@pytest.fixture
def project(tmp_path):
    env = box(0, 0, 40, 20)
    draft = tmp_path / "draft"
    (draft / "review").mkdir(parents=True)
    plate = engine.Plate("L0", list(env.exterior.coords)[:-1], 0.0, 4.0, ground_contact=True,
                         top_exposed=True)
    (draft / "draft.dfjson").write_text(json.dumps(engine.to_dragonfly([plate]).to_dict()))
    (draft / "review" / "review.json").write_text(json.dumps(
        {"plates": [{"plate": "L0", "registration": {"translation_draft_to_dxf": [0.0, 0.0]}}]}))
    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_line((20, 0), (20, 20))  # strong wall: two halls
    msp.add_line((30, 0), (30, 20))  # second wall in the right hall
    msp.add_line((0, 15), (5, 15))   # small office corner in the left hall
    msp.add_line((5, 15), (5, 20))
    doc.saveas(tmp_path / "plan.dxf")
    return SimpleNamespace(root=tmp_path, cfg={"dwg_backdrop": {"L0": "plan.dxf"}}, draft_dir=draft)


def test_tree_steps(project):
    r = tree.split_room(project, "L0", k=2)
    assert [c["area"] for c in r["children"]] == [400.0, 400.0]
    rooms = tree.current_rooms(project)
    assert set(rooms) == {"L0.1", "L0.2"}
    left = min(rooms, key=lambda n: rooms[n][1].centroid.x)
    right = max(rooms, key=lambda n: rooms[n][1].centroid.x)
    small = tree.split_room(project, left, k=2)  # office is 25 m² = 6 %: blocked at 20 %
    assert small["children"] == []
    office = tree.split_room(project, left, k=2, min_fraction=0.05)
    assert sorted(c["area"] for c in office["children"]) == [25.0, 375.0]
    tree.mark_done(project, right)
    with pytest.raises(SystemExit):
        tree.split_room(project, right, k=2)
    r = tree.cut(project, [[19.9, 10.0], [41.0, 10.0]], by="test")  # edge to edge, small overshoots
    assert r["status"] == "applied" and len(r["created"]) == 2
    level = tree.render_level(project)
    assert level["level"] == 1 and len(level["volumes"]) == 4
    assert level["osm_spaces"] == 4
    for key in ("png", "dxf", "osm"):
        assert (project.root / level[key]).exists()
