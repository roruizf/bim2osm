"""Envelope check and openings from the inventory: rectangles of a composite opening, placement on a wall with a
door cut out, coverage of IFC openings by the model."""

import openstudio
from shapely.geometry import Polygon

from bim2osm import envelope_check as ec


def test_rectangles_of_a_noisy_l_shape():
    # a curtain wall around a door: a panel at the left and one across the top, with 1e-8 noise at the joint
    lshape = Polygon([(0.155, 4.25), (0.155, 6.85), (2.23, 6.85), (2.23, 6.325), (1.05500001, 6.325),
                      (1.055, 6.2999999), (1.055, 4.25)])
    rects = sorted(ec._rectangles(lshape))
    assert len(rects) == 2
    assert abs(sum((r[2] - r[0]) * (r[3] - r[1]) for r in rects) - lshape.area) < 1e-3
    assert all(r[3] - r[1] < 2.7 for r in rects) and rects[1][1] >= 6.32  # the top band does not reach down


def _wall_model():
    m = openstudio.model.Model()
    sp = openstudio.model.Space(m)
    pts = [(0, 0, 3), (0, 0, 0), (6, 0, 0), (6, 0, 3)]  # a wall in y = 0 facing -y (counter-clockwise from outside)
    w = openstudio.model.Surface(openstudio.Point3dVector([openstudio.Point3d(*p) for p in pts]), m)
    w.setSpace(sp)
    w.setOutsideBoundaryCondition("Outdoors")
    return m, w


def _element(cls, x0, z0, x1, z1, glass=True, eid=1):
    import numpy as np

    pts = np.array([[x0, -0.05, z0], [x1, -0.05, z0], [x1, -0.05, z1], [x0, -0.05, z1]], np.float32)
    return {"id": eid, "guid": f"g{eid}", "cls": cls, "name": f"{cls}:{eid}", "type": "", "parent": "",
            "parent_id": None, "storey": "L1", "external": True, "materials": ["Lasi - kirkas"] if glass else ["Steel"],
            "glass": glass, "source": "a.ifc", "pts": pts, "faces": np.array([[0, 1, 2], [0, 2, 3]], np.int32)}


def test_place_door_and_composite_window(tmp_path, monkeypatch):
    m, _wall = _wall_model()
    els = [_element("IfcDoor", 2.0, 0.0, 3.0, 2.1, glass=False, eid=1),
           _element("IfcPlate", 0.5, 0.5, 1.95, 2.5, eid=2), _element("IfcPlate", 2.05, 2.15, 4.0, 2.5, eid=3),
           _element("IfcWindow", 4.5, 1.0, 5.5, 2.0, eid=4)]
    monkeypatch.setattr(ec, "inventory", lambda project, refresh=False: els)
    project = type("P", (), {"cfg": {"north_axis": 0.0, "ifc_openings": {}}})()
    rep = ec.place(project, m, tmp_path)
    assert rep["by_type"].get("Door") == 1 and rep["by_type"].get("FixedWindow", 0) >= 2
    door = next(s for s in m.getSubSurfaces() if s.subSurfaceType() == "Door")
    win = [s for s in m.getSubSurfaces() if s.subSurfaceType() == "FixedWindow"]
    pz = lambda s: Polygon([(p.x(), p.z()) for p in s.vertices()])
    assert all(pz(w).intersection(pz(door)).area < 1e-6 for w in win)  # the door is cut out of the glazing
    assert min(p.z() for p in door.vertices()) > 0.0  # the door does not sit on the wall's edge (CHKSBS)
    env = ec.envelope(m, 0.0)
    res = ec.openings(els, env)
    assert res["rows"] and all(r["status"] == "ok" for r in res["rows"]) and not res["extra"]


def test_glass_from_the_name_only_when_no_material_has_a_name():
    """Second validation (s03), finding 4: a Revit IFC2x3 export gives every curtain-wall panel the material '<Unnamed>';
    'System Panel:Glazed' is glass by its name, 'System Panel:Solid' is not, and a named material that is not glass is
    never overruled by the name."""
    from bim2osm.envelope_check import glass_of

    assert glass_of(["Lasi - kirkas"], ["Panel"]) == "material 'Lasi - kirkas'"
    assert glass_of([" <Unnamed>"], ["System Panel", "Glazed", ""]) == "name 'Glazed'"
    assert glass_of([" <Unnamed>"], ["System Panel", "Solid", ""]) is None
    assert glass_of([], ["M_Curtain Wall Dbl Glass"]) == "name 'M_Curtain Wall Dbl Glass'"
    assert glass_of(["Steel"], ["Glazed door frame"]) is None


def test_g9_warns_on_a_curtain_wall_with_no_panel_read_as_glass():
    from bim2osm.audit import check_opening_coverage

    cov = {"rows": {"openings": [], "excluded": []},
           "openings": {"curtain_walls_without_glass": [{"ifc_guid": "CW1", "name": "Curtain Wall:CW-1", "panels": 12}]}}
    g9 = check_opening_coverage(cov)
    assert g9["verdict"] == "WARN" and g9["curtain_walls_without_glass"][0]["panels"] == 12
    assert check_opening_coverage({"rows": {"openings": [], "excluded": []}, "openings": {}})["verdict"] == "PASS"


def test_where_instead_names_the_ifc_rooms_on_its_sides():
    import numpy as np
    from shapely.geometry import box

    from bim2osm.envelope_check import where_instead

    rooms = [{"name": "120", "long_name": "CORRIDOR", "z_min": 55.5, "poly": box(-4, 0, 0, 5)},
             {"name": "150", "long_name": "PARKING", "z_min": 55.5, "poly": box(0, 0, 10, 5)},
             {"name": "022", "long_name": "SHELTER", "z_min": 51.7, "poly": box(20, 0, 25, 5)}]
    door = {"pts": np.array([[0.0, 1, 0], [0.0, 2, 0], [0.0, 2, 2.1], [0.0, 1, 2.1]], np.float32)}
    assert where_instead(door, rooms, 55.5) == \
        "a door or window in a wall between corridor 120 and parking 150 (IFC rooms): inside the building"
    hatch = {"pts": np.array([[25.0, 1, -2.8], [25.0, 2, -2.8], [25.0, 2, -1.5], [25.0, 1, -1.5]], np.float32)}
    assert where_instead(hatch, rooms, 55.5) == \
        "a door or window in a wall of shelter 022 (IFC room); the other side is no room of the IFC"
