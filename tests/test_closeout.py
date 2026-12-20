from types import SimpleNamespace

import openstudio

from bim2osm.closeout import apply_metadata, write_lists


def test_closeout_metadata_and_lists_are_model_native(tmp_path):
    model = openstudio.model.Model()
    floor = openstudio.Point3dVector([
        openstudio.Point3d(0, 0, 0), openstudio.Point3d(0, 5, 0),
        openstudio.Point3d(10, 5, 0), openstudio.Point3d(10, 0, 0),
    ])
    space = openstudio.model.Space.fromFloorPrint(floor, 3, model).get()
    space.setName("WAREHOUSE_SPACE")
    project = SimpleNamespace(cfg={
        "site": {"lat": 1.0, "lon": 2.0, "elevation_m": 3.0},
        "approved_room_closeout": {
            "stories": [{"name": "N00", "z_m": 0}],
            "space_type_rules": [{"regex": "^WAREHOUSE", "name": "Warehouse"}],
        },
    })
    result = apply_metadata(project, model)
    assert result == {"stories": 1, "space_types": 1, "thermal_zones": 1, "site_from_ifc": True}
    assert space.buildingStory().get().nameString() == "N00"
    assert space.spaceType().get().nameString() == "Warehouse"
    assert space.thermalZone().get().nameString() == "TZ-WAREHOUSE_SPACE"
    lists = write_lists(model, tmp_path)
    assert lists["spaces"] == 1 and lists["surfaces"] == 6 and lists["thermal_zones"] == 1
    assert (tmp_path / "lists/spaces.csv").exists()
