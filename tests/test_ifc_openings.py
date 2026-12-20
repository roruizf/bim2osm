import openstudio

from bim2osm.ifc_openings import _add_roof, _add_wall, _matches, _wall_segments


def _box_model():
    model = openstudio.model.Model()
    floor = openstudio.Point3dVector([
        openstudio.Point3d(0, 0, 0), openstudio.Point3d(0, 5, 0),
        openstudio.Point3d(10, 5, 0), openstudio.Point3d(10, 0, 0),
    ])
    assert openstudio.model.Space.fromFloorPrint(floor, 3, model).is_initialized()
    return model


def _two_box_model():
    model = openstudio.model.Model()
    for x0, x1 in ((0, 5), (5, 10)):
        floor = openstudio.Point3dVector([
            openstudio.Point3d(x0, 0, 0), openstudio.Point3d(x0, 5, 0),
            openstudio.Point3d(x1, 5, 0), openstudio.Point3d(x1, 0, 0),
        ])
        assert openstudio.model.Space.fromFloorPrint(floor, 3, model).is_initialized()
    return model


def test_ifc_name_selectors_are_configuration_driven():
    assert _matches("external window", [r"window$"])
    assert not _matches("internal door", [r"window$"])


def test_wall_and_roof_openings_are_attached_to_compatible_hosts():
    model = _box_model()
    wall = {"ifc_id": 1, "bounds_xy_m": [2, -0.1, 4, 0.1], "z_min_m": 1,
            "z_max_m": 2, "subsurface_type": "FixedWindow"}
    names = _add_wall(model, wall, _wall_segments(model), {"wall_plane_tolerance_m": 0.2})
    assert len(names) == 1
    roof = {"ifc_id": 2, "bounds_xy_m": [6, 1, 8, 2], "subsurface_type": "Skylight"}
    assert _add_roof(model, roof, {}) == ["IFC-2-1"]
    assert sorted(sub.subSurfaceType() for sub in model.getSubSurfaces()) == ["FixedWindow", "Skylight"]


def test_roof_opening_outside_the_host_is_not_guessed():
    model = _box_model()
    roof = {"ifc_id": 3, "bounds_xy_m": [9, 4, 11, 6], "subsurface_type": "Skylight"}
    assert _add_roof(model, roof, {}) == []


def test_roof_opening_crossing_host_boundary_is_split_without_moving_it():
    model = _two_box_model()
    roof = {"ifc_id": 4, "bounds_xy_m": [4, 1, 6, 3], "subsurface_type": "Skylight"}
    assert _add_roof(model, roof, {}) == ["IFC-4-1", "IFC-4-2"]
    assert len(model.getSubSurfaces()) == 2
