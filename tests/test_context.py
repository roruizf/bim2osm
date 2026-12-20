"""Site context: convex roof pieces, outward-facing shading boxes, model <-> map frame."""

import openstudio
from shapely.geometry import Point, Polygon, box

from bim2osm import context


def test_convex_parts_cover_an_l_shape():
    ell = Polygon([(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)])
    parts = context.convex_parts(ell)
    assert len(parts) >= 2 and all(p.convex_hull.area - p.area < 1e-3 for p in parts)
    assert abs(sum(p.area for p in parts) - ell.area) < 1e-6


def test_shading_boxes_face_out():
    osm = openstudio.model.Model()
    ctx = {"buildings": [{"footprint": Polygon([(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)]),
                          "height": 7.0}]}
    assert context.add_shading(osm, ctx) == 1
    assert osm.getOptionalSite().is_initialized()  # Site shading needs OS:Site (SketchUp)
    fp = Polygon([(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)])
    for s in osm.getShadingSurfaces():
        n, c = s.outwardNormal(), s.centroid()
        if "_Roof" in s.nameString():
            assert n.z() > 0.99
        else:
            assert not fp.contains(Point(c.x() + 0.05 * n.x(), c.y() + 0.05 * n.y()))


def test_frame_round_trip_and_north():
    lot = box(0, 0, 30, 40)
    fr = context.Frame(lot, 340.0, 40.0, -3.7)
    local = fr.to_local(lot)
    assert local.centroid.distance(Point(0, 0)) < 1e-6
    assert fr.to_model(local).symmetric_difference(lot).area < 1e-6
    a, b = fr.to_local(Point(0, 0)), fr.to_local(Point(0, 1))  # model +y points 20 deg west of north
    assert b.x - a.x < 0 and abs(b.y - a.y - 0.9397) < 1e-3  # cos 20 deg


def test_frame_can_use_an_ifc_site_anchor_instead_of_lot_centroid():
    lot = box(0, 0, 30, 40)
    anchor = (100.0, -50.0)
    fr = context.Frame(lot, 25.0, 40.0, -3.7, anchor)
    assert fr.to_local(Point(anchor)).distance(Point(0, 0)) < 1e-6
    assert fr.to_model(Point(0, 0)).distance(Point(anchor)) < 1e-6
