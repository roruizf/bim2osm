"""Stage A from a vector PDF: outlines by stroke width, scale, gap closing, common frame."""

import json

import pymupdf
import pytest

from bim2osm.extract import Project
from bim2osm.pdfplan import PT, extract, trace_outline


def _sheet(path):
    doc = pymupdf.open()
    page = doc.new_page(width=1000, height=600)
    k = PT * 200  # 1:200
    def rect_pts(x, y, w, h):  # metres -> points, view origin at (x, y) points
        return pymupdf.Rect(x, y, x + w / k, y + h / k)
    # view A at x=50: a 20 x 10 m outline (thick) + a dashed site boundary (reference) 26 x 16 m
    for ox, open_corner in ((50, False), (550, True)):
        site = rect_pts(ox, 100, 26, 16)
        page.draw_rect(site, color=(0, 0, 0), width=2.0, dashes="[6 3] 0")
        r = rect_pts(ox + 3 / k, 100 + 3 / k, 20, 10)
        if open_corner:  # second level: outline drawn open at one corner (closed by completion)
            page.draw_polyline([r.bl, r.tl, r.tr, r.br + (0, -4 / k)], color=(0, 0, 0), width=4.0)
            page.draw_line(r.bl, r.br + (-4 / k, 0), color=(0, 0, 0), width=4.0)
        else:
            page.draw_rect(r, color=(0, 0, 0), width=4.0)
    doc.save(path)


def test_two_views_scaled_aligned_and_completed(tmp_path):
    _sheet(tmp_path / "s.pdf")
    project = Project(root=tmp_path, cfg={
        "pdf": "s.pdf", "views": {"L1": {"bbox_pt": [0, 0, 500, 600], "scale": 200},
                                  "L2": {"bbox_pt": [500, 0, 1000, 600], "scale": 200}},
        "outline_widths": [4.0], "reference_width": 2.0,
        "area_table": {"L1": 200.0, "L2": 200.0}, "align_to": "L1"})
    levels = extract(project)
    assert levels["L1"]["outline_area"] == pytest.approx(200.0, rel=0.01)
    assert levels["L2"]["outline_area"] == pytest.approx(200.0, rel=0.01)
    assert "orthogonal completion" in levels["L2"]["how"]
    b1 = [round(v, 1) for v in __import__("shapely.geometry", fromlist=["Polygon"]).Polygon(levels["L1"]["outline"]).bounds]
    b2 = [round(v, 1) for v in __import__("shapely.geometry", fromlist=["Polygon"]).Polygon(levels["L2"]["outline"]).bounds]
    assert b1 == b2
    assert json.loads((tmp_path / "work" / "A" / "levels.json").read_text())["L1"]["vertices"] == 4


def test_trace_from_interrupted_facades_and_reject_unsafe_selections():
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    # Short facade fragments do not meet: the declared trace bridges openings.
    for a, b in [((50, 50), (90, 50)), ((250, 90), (250, 120)),
                 ((200, 150), (160, 150)), ((50, 130), (50, 100))]:
        page.draw_line(a, b)
    trace = {"segments": [{"path": i, "item": 0} for i in range(4)],
             "why": "proposed facade continuation across openings"}
    poly = trace_outline(page, trace, [0, 0, 400, 300], 0.1)
    assert poly.bounds == pytest.approx((5, -15, 25, -5))
    assert poly.area == pytest.approx(200)
    with pytest.raises(ValueError, match="why"):
        trace_outline(page, {**trace, "why": ""}, [0, 0, 400, 300], 0.1)
    with pytest.raises(ValueError, match="outside"):
        trace_outline(page, trace, [0, 0, 200, 300], 0.1)
    crossed = {**trace, "segments": [trace["segments"][i] for i in (0, 2, 1, 3)]}
    with pytest.raises(ValueError, match="intersect"):
        trace_outline(page, crossed, [0, 0, 400, 300], 0.1)


def test_trace_refuses_changed_pdf_before_writing_artifacts(tmp_path):
    _sheet(tmp_path / "s.pdf")
    project = Project(root=tmp_path, cfg={"pdf": "s.pdf", "pdf_sha256": "stale"})
    with pytest.raises(ValueError, match="hash differs"):
        extract(project)
    assert not (tmp_path / "work").exists()


def test_multiple_pages_keep_explicit_registration_and_overlay(tmp_path):
    doc = pymupdf.open()
    for origin, size in [((40, 30), (100, 100)), ((200, 150), (50, 80))]:
        page = doc.new_page(width=400, height=300)
        x, y = origin
        w, h = size
        for a, b in [((x, y), (x + w, y)), ((x + w, y), (x + w, y + h)),
                     ((x + w, y + h), (x, y + h)), ((x, y + h), (x, y))]:
            page.draw_line(a, b)
    doc.save(tmp_path / "multi.pdf")
    trace = {"segments": [{"path": i, "item": 0} for i in range(4)], "why": "source facade directions"}
    project = Project(root=tmp_path, cfg={
        "pdf": "multi.pdf", "page": 0, "outline_widths": [1], "align_to": "BASE",
        "views": {
            "BASE": {"bbox_pt": [0, 0, 400, 300], "scale": 200, "origin_pt": [40, 130], "outline_trace": trace},
            "UP": {"page": 1, "bbox_pt": [0, 0, 400, 300], "scale": 200,
                   "origin_pt": [200, 230], "outline_trace": trace, "align_to": False, "overlays": ["BASE"]}}})
    levels = extract(project)
    assert levels["UP"]["page"] == 1
    assert levels["UP"]["outline_area"] == pytest.approx(50 * 80 * (PT * 200) ** 2, abs=0.01)
    assert "refine_translation" not in levels["UP"]
    assert (tmp_path / levels["UP"]["overlay_image"]).exists()
    assert min(p[0] for p in levels["UP"]["outline"]) == pytest.approx(0)


def test_fill_keeps_source_hole_and_connected_components(tmp_path):
    from bim2osm.pdfplan import fill_outline

    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    drawing = page.new_shape()
    drawing.draw_rect(pymupdf.Rect(10, 10, 110, 110))
    drawing.draw_rect(pymupdf.Rect(40, 40, 60, 60))
    drawing.finish(color=None, fill=(0.5, 0.5, 0.5), even_odd=True)
    drawing.commit()
    page.draw_rect(pymupdf.Rect(150, 10, 200, 60), fill=(0.5, 0.5, 0.5))
    view = {"bbox_pt": [0, 0, 400, 300],
            "outline_fill": {"color": [0.5, 0.5, 0.5], "why": "source roof fill", "component": 0}}
    poly = fill_outline(page, view, 0.1)
    assert poly.area == pytest.approx(96)
    assert len(poly.interiors) == 1
    view["outline_fill"]["component"] = 1
    assert fill_outline(page, view, 0.1).area == pytest.approx(25)
    view["outline_fill"]["component"] = 2
    with pytest.raises(ValueError, match="not found"):
        fill_outline(page, view, 0.1)
