"""Shades are clipped against the spaces (never inside a space, glued to a wall or under the ground), fins
perpendicular to the facade cast from both faces, and glass doors are recognised from their IFC material."""

import openstudio
from shapely.geometry import Polygon

from bim2osm.ifc_openings import GLASS, add_building_shading, clip_to_spaces, orient_shades


def _box_space(m, x0, y0, x1, y1, h):
    sp = openstudio.model.Space(m)
    pts = [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]  # floor faces down
    f = openstudio.model.Surface(openstudio.Point3dVector([openstudio.Point3d(x, y, 0) for x, y in pts]), m)
    f.setSpace(sp)
    r = openstudio.model.Surface(openstudio.Point3dVector([openstudio.Point3d(x, y, h) for x, y in reversed(pts)]), m)
    r.setSpace(sp)
    return sp


def test_clip_removes_inside_trims_glued_and_below_ground():
    m = openstudio.model.Model()
    _box_space(m, 0, 0, 10, 10, 3)
    recs = [
        {"name": "inside", "ifc_id": 1, "kind": "screen", "transmittance": 0.5,
         "polygons": [[(5, 2, 2), (5, 2, 0.5), (5, 8, 0.5), (5, 8, 2)]]},          # plane x=5 inside the space
        {"name": "wall", "ifc_id": 2, "kind": "screen", "transmittance": 0.0,
         "polygons": [[(10.05, 12, 3), (10.05, 12, -1.5), (10.05, -5, -1.5), (10.05, -5, 3)]]},  # 5 cm off the wall
        {"name": "fence", "ifc_id": 3, "kind": "screen", "transmittance": 0.3,
         "polygons": [[(14, 0, 2), (14, 0, 0), (14, 10, 0), (14, 10, 2)]]},        # 4 m away: untouched
        {"name": "canopy", "ifc_id": 4, "kind": "horizontal", "transmittance": 0.0,
         "polygons": [[(8, 2, 2.5), (12, 2, 2.5), (12, 6, 2.5), (8, 6, 2.5)]]},    # half inside at 2.5 m
    ]
    out, stats = clip_to_spaces(recs, m)
    names = {r["name"]: r for r in out}
    assert "inside" not in names and stats["removed"] == 1
    fence = names["fence"]["polygons"]
    assert fence == recs[2]["polygons"]
    wall = names["wall"]["polygons"]  # what lies along the space (y 0-10, grown by 10 cm) and below 0 is cut
    for ring in wall:
        ys, zs = [p[1] for p in ring], [p[2] for p in ring]
        assert min(zs) >= -1e-9 and (max(ys) <= -0.1 + 1e-6 or min(ys) >= 10.1 - 1e-6)
    canopy = sum(Polygon([(p[0], p[1]) for p in ring]).area for ring in names["canopy"]["polygons"])
    assert abs(canopy - (12 - 10.1) * 4) < 1e-6


def test_fin_perpendicular_to_facade_has_one_face_and_energyplus_mirrors_it():
    m = openstudio.model.Model()
    _box_space(m, 0, 0, 10, 10, 3)
    m.getOutputDiagnostics().addKey("DoNotMirrorDetachedShading")
    fin = {"name": "fin", "ifc_id": 5, "kind": "screen", "transmittance": 0.0,
           "polygons": [[(5, 10.2, 3), (5, 10.2, 0), (5, 11.0, 0), (5, 11.0, 3)]]}  # sticks out of the facade y=10
    face = {"name": "screen", "ifc_id": 6, "kind": "screen", "transmittance": 0.0,
            "polygons": [[(2, 11, 3), (2, 11, 0), (8, 11, 0), (8, 11, 3)]]}  # parallel to the facade
    orient_shades([fin, face], Polygon([(0, 0), (0, 10), (10, 10), (10, 0)]))
    rep = add_building_shading(m, [fin, face])
    assert rep["surfaces"] == 2 and "double_faced_fins" not in rep
    assert len([s for s in m.getShadingSurfaces() if s.nameString().startswith("IFC-5-")]) == 1
    assert "DoNotMirrorDetachedShading" not in list(m.getOutputDiagnostics().keys())  # shades both ways


def test_glass_material_names():
    for name in ("Lasi - kirkas", "M31.60 Lasilevyt, kirkas", "Glass, clear", "Glazing", "Verre"):
        assert GLASS.search(name)
    for name in ("Metalli - teräs, valkoinen", "Puu - kovapuu", "Glasfiber", "NCS S 0502-Y"):
        assert not GLASS.search(name)


def test_coplanar_screens_do_not_overlap():
    from bim2osm.ifc_openings import drop_coplanar_overlaps

    a = {"name": "a", "ifc_id": 7, "kind": "screen", "transmittance": 0.3,
         "polygons": [[(0, 5, 3), (0, 5, 0), (4.05, 5, 0), (4.05, 5, 3)]]}
    b = {"name": "b", "ifc_id": 8, "kind": "screen", "transmittance": 0.3,
         "polygons": [[(4, 5, 3), (4, 5, 0), (8, 5, 0), (8, 5, 3)]]}  # 5 cm over a at the joint
    assert drop_coplanar_overlaps([a, b]) == 1
    xs = [p[0] for p in b["polygons"][0]]
    assert abs(min(xs) - 4.05) < 1e-6 and all(abs(p[1] - 5) < 1e-9 for p in b["polygons"][0])


def test_screen_with_bays_keeps_the_bays_open():
    from shapely.geometry import box
    from shapely.ops import unary_union

    from bim2osm.ifc_openings import screen_openings

    # a 6 x 3 m screen: posts 0.2 m wide every 2 m, a beam on top, and between two posts a field of slats
    # (0.05 m slats every 0.1 m) -> two bays 1.8 x 2.6 m open, the slat field at about half transmittance
    posts = [box(x, 0, x + 0.2, 3) for x in (0, 2, 4, 5.8)]
    beam = box(0, 2.6, 6, 3)
    slats = [box(2.2 + k * 0.1, 0, 2.25 + k * 0.1, 2.6) for k in range(18)]
    solid = unary_union(posts + [beam] + slats)
    cells = screen_openings(solid, (0, 0, 6, 3))
    covered = sum((r[2] - r[0]) * (r[3] - r[1]) for r, _ in cells)
    assert abs((6 * 3 - covered) - (1.8 + 1.6) * 2.6) < 0.05  # the two bays (1.8 and 1.6 m wide) stay open
    slat_cells = [t for r, t in cells if r[0] <= 2.2 and r[2] >= 4.0]  # the slat field (with its post and beam)
    assert slat_cells and all(0.2 < t < 0.6 for t in slat_cells)


def test_below_the_ground_only_in_front_of_a_sunken_opening():
    """A shade below z 0 is kept only within the proposal's reach of an exterior subsurface whose top is below z 0, and
    only down to its sill (a sunken entrance); elsewhere the ground still cuts it."""
    m = openstudio.model.Model()
    pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, -3), openstudio.Point3d(0, 8, -3),
                                    openstudio.Point3d(10, 8, -3), openstudio.Point3d(10, 0, -3)])
    space = openstudio.model.Space.fromFloorPrint(pts, 3.0, m).get()
    south = next(s for s in space.surfaces() if s.surfaceType() == "Wall" and abs(s.outwardNormal().y() + 1) < 1e-6)
    south.setOutsideBoundaryCondition("Outdoors")
    win = openstudio.model.SubSurface(openstudio.Point3dVector([openstudio.Point3d(x, 0, z) for x, z in
                                                                ((3, -0.8), (3, -2.0), (5, -2.0), (5, -0.8))]), m)
    if win.outwardNormal().y() > 0:
        win.setVertices(openstudio.reverse(win.vertices()))
    win.setSurface(south)
    recs = [{"name": "retaining", "ifc_id": 1, "kind": "screen", "transmittance": 0.0,     # 1.5 m in front of it
             "polygons": [[(1, -1.5, -0.2), (1, -1.5, -3.0), (7, -1.5, -3.0), (7, -1.5, -0.2)]]},
            {"name": "site", "ifc_id": 2, "kind": "screen", "transmittance": 0.0,          # 30 m away, below grade
             "polygons": [[(40, -1.5, 1.0), (40, -1.5, -1.0), (46, -1.5, -1.0), (46, -1.5, 1.0)]]}]
    out, _ = clip_to_spaces(recs, m)
    by = {r["name"]: r for r in out}
    zs = [p[2] for ring in by["retaining"]["polygons"] for p in ring]
    assert abs(min(zs) + 2.0) < 1e-6 and abs(max(zs) + 0.2) < 1e-6  # kept from the sill (-2.0) up
    assert min(p[2] for ring in by["site"]["polygons"] for p in ring) >= -1e-9  # still cut at the ground
