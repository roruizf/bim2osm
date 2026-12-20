"""Doors and windows keep off the edges of their wall, the floor line included (modeller 2026-12-17: an opening on the
floor line was drawn by OpenStudio and dropped by EnergyPlus, so the energy model had fewer openings), and the audit
counts that EnergyPlus simulates every opening of the OSM."""

import sqlite3

from fixtures import viewer_case


def _model():
    return viewer_case.model()


def test_g8_rejects_a_door_on_the_floor_line():
    from bim2osm.audit import check_openings

    m = _model()
    assert check_openings(m)["verdict"] == "PASS"
    door = next(s for s in m.getSubSurfaces() if s.subSurfaceType() == "Door")
    pts = [type(v)(v.x(), v.y(), 0.0 if v.z() < 1.0 else v.z()) for v in door.vertices()]
    import openstudio

    door.setVertices(openstudio.Point3dVector(pts))
    g8 = check_openings(m)
    assert g8["verdict"] == "FAIL" and any(i["opening"] == door.nameString() and "floor line" in i["why"] for i in g8["items"])


def test_g1_names_the_openings_energyplus_did_not_simulate(tmp_path):
    from bim2osm.audit import lost_openings

    m = _model()
    names = sorted(s.nameString() for s in m.getSubSurfaces())
    sql = tmp_path / "eplusout.sql"
    with sqlite3.connect(sql) as c:
        c.execute("create table Surfaces (SurfaceName text, ClassName text)")
        c.executemany("insert into Surfaces values (?, ?)", [(n.upper(), "Window") for n in names[1:]] + [("A WALL", "Wall")])
    assert lost_openings(m, sql) == names[:1]
    assert lost_openings(m, tmp_path / "none.sql") == []  # no SQL output: nothing to count
