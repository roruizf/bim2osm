"""Hand edits of the delivered OSM (F3.1 visual check, 2026-11-19): diff by geometry, replay after a recompile,
entries the compile already satisfies are skipped."""

import pytest

openstudio = pytest.importorskip("openstudio")


def _model():
    m = openstudio.model.Model()
    pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, 0), openstudio.Point3d(0, 6, 0),
                                    openstudio.Point3d(8, 6, 0), openstudio.Point3d(8, 0, 0)])
    openstudio.model.Space.fromFloorPrint(pts, 3.0, m).get()
    wall = next(f for f in m.getSurfaces() if f.surfaceType() == "Wall" and f.outwardNormal().y() < -0.9)
    door = openstudio.model.SubSurface(openstudio.Point3dVector([openstudio.Point3d(3, 0, 2.1), openstudio.Point3d(3, 0, 0),
                                                                 openstudio.Point3d(4, 0, 0), openstudio.Point3d(4, 0, 2.1)]), m)
    door.setSurface(wall)
    door.setSubSurfaceType("Door")
    g = openstudio.model.ShadingSurfaceGroup(m)
    openstudio.model.ShadingSurface(openstudio.Point3dVector([openstudio.Point3d(0, -1, 3), openstudio.Point3d(8, -1, 3),
                                                              openstudio.Point3d(8, 0, 3), openstudio.Point3d(0, 0, 3)]), m
                                    ).setShadingSurfaceGroup(g)
    return m, wall


def test_diff_finds_type_changes_added_windows_and_reshaped_shades():
    from bim2osm.handedits import diff

    base, _ = _model()
    edited, wall = _model()
    edited.getSubSurfaces()[0].setSubSurfaceType("GlassDoor")
    w = openstudio.model.SubSurface(openstudio.Point3dVector([openstudio.Point3d(5, 0, 2), openstudio.Point3d(5, 0, 1),
                                                              openstudio.Point3d(6, 0, 1), openstudio.Point3d(6, 0, 2)]), edited)
    w.setSurface(wall)
    s = edited.getShadingSurfaces()[0]
    s.setVertices(openstudio.Point3dVector([openstudio.Point3d(0, -1.5, 3), openstudio.Point3d(8, -1.5, 3),
                                            openstudio.Point3d(8, 0, 3), openstudio.Point3d(0, 0, 3)]))
    d = diff(base, edited)
    assert [t["type"] for t in d["type_changes"]] == ["GlassDoor"]
    assert len(d["subsurfaces_added"]) == 1 and len(d["shades_added"]) == 1 and len(d["shades_removed"]) == 1


def test_replay_applies_once_and_then_finds_it_already_there():
    from bim2osm.handedits import replay

    m, wall = _model()
    patch = {"subsurfaces_add": [{"parent": wall.nameString(), "type": "FixedWindow",
                                  "vertices": [[5, 0, 2], [5, 0, 1], [6, 0, 1], [6, 0, 2]]}],
             "subsurface_types": [{"vertices": [[3, 0, 2.1], [3, 0, 0], [4, 0, 0], [4, 0, 2.1]], "type": "GlassDoor"}],
             "shades_remove": [[[0, -1, 3], [8, -1, 3], [8, 0, 3], [0, 0, 3]]],
             "shades_add": [{"vertices": [[0, -1.5, 3], [8, -1.5, 3], [8, 0, 3], [0, 0, 3]], "transmittance": None}]}
    assert replay(m, patch) == {"applied": 4, "already": 0, "stale": 0}
    assert sorted(s.subSurfaceType() for s in m.getSubSurfaces()) == ["FixedWindow", "GlassDoor"]
    assert replay(m, patch) == {"applied": 0, "already": 4, "stale": 0}


def test_clean_ring_drops_near_and_collinear_vertices():
    from bim2osm.ifc_openings import _clean_ring

    ring = [(0, 0), (0.004, 0), (2, 0), (4, 0), (4, 2), (0, 2)]
    assert _clean_ring(ring) == [(0, 0), (4, 0), (4, 2), (0, 2)]


def test_a_reversed_shade_is_found_and_replayed():
    from bim2osm.handedits import diff, replay

    base, _ = _model()
    edited, _ = _model()
    s = edited.getShadingSurfaces()[0]
    s.setVertices(openstudio.Point3dVector(list(reversed(list(s.vertices())))))
    d = diff(base, edited)
    assert len(d["shades_reversed"]) == 1 and not d["shades_added"]
    patch = {"shades_face": [d["shades_reversed"][0]["vertices"]]}
    assert replay(base, patch)["applied"] == 1
    assert replay(base, patch) == {"applied": 0, "already": 1, "stale": 0}


def test_the_edited_file_may_keep_the_number_of_the_delivered_one(tmp_path, monkeypatch):
    """Saved next to 01-<name>.osm as 01-<name>-edited.osm: found as the edited file."""
    from bim2osm import handedits

    rev = tmp_path / "rev-04"
    rev.mkdir()
    (rev / "01-p-edited.osm").write_text("x")
    (tmp_path / "building.osm").write_text("x")

    class L:
        def __init__(self, root, *a):
            self.compile_osm = tmp_path / "building.osm"

        def latest_revision(self, sid):
            return rev

    class P:
        root, cfg, work = tmp_path, {"name": "p"}, tmp_path

    monkeypatch.setattr(handedits, "Layout", L)
    assert handedits.find_files(P)[1].name == "01-p-edited.osm"
