"""Stage A from a vector PDF: per-level normalized plan in metres, common frame.

project.json:
  "pdf": "inputs/pdf/sheet.pdf", "page": 0,
  "views": {"N1": {"bbox_pt": [x0, y0, x1, y1], "scale": 200}, ...}   one rectangle per level
  "outline_widths": [5.67, 3.97, 1.98]      stroke widths (pt) that draw area outlines (thick)
  "reference_width": 2.83                   stroke width of a reference drawn in every view (site
                                            boundary): used to put all views in one frame
  "area_table": {"N1": 381.9, ...}          second source (cuadro de superficies)

Outline = largest closed face of the thick strokes; open ends are joined to the nearest thick line
within `gap_tol` (a wall thickness: outlines often switch between exterior and interior face).
Other closed thick faces inside the outline are reported as vertical-element candidates.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pymupdf
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize, unary_union

from bim2osm.layout import plans_of

PT = 0.0254 / 72  # metres per PDF point on paper


def _segments(page, bbox, widths, tol=0.06):
    x0, y0, x1, y1 = bbox
    out = []
    for d in page.get_drawings():
        r = d["rect"]
        w = d.get("width") or 0
        if not (x0 <= r.x0 and r.x1 <= x1 and y0 <= r.y0 and r.y1 <= y1):
            continue
        if not any(abs(w - ww) <= tol for ww in widths):
            continue
        for it in d["items"]:
            if it[0] == "l":
                out.append(LineString([(it[1].x, -it[1].y), (it[2].x, -it[2].y)]))
            elif it[0] == "re":
                q = it[1]
                out.append(LineString([(q.x0, -q.y0), (q.x1, -q.y0), (q.x1, -q.y1), (q.x0, -q.y1), (q.x0, -q.y0)]))
            elif it[0] == "qu":  # closed quadrilateral (PyMuPDF reports a drawn rectangle this way)
                q = it[1]
                ring = [q.ul, q.ur, q.lr, q.ll, q.ul]
                out.append(LineString([(p.x, -p.y) for p in ring]))
            elif it[0] == "c":  # bezier: chord (arcs are rare in outlines; declared by vertex count)
                out.append(LineString([(it[1].x, -it[1].y), (it[4].x, -it[4].y)]))
    return out


def _close_gaps(segs, gap):
    """Join each free end to the nearest other segment within `gap` (orthogonal projection)."""
    ends = {}
    for i, s in enumerate(segs):
        for c in (s.coords[0], s.coords[-1]):
            ends.setdefault((round(c[0], 2), round(c[1], 2)), []).append(i)
    extra = []
    for (x, y), owners in ends.items():
        if len(owners) > 1:
            continue
        p = Point(x, y)
        near = sorted(((s.distance(p), s) for j, s in enumerate(segs) if j not in owners), key=lambda t: t[0])
        if near and 1e-6 < near[0][0] <= gap:
            q = near[0][1].interpolate(near[0][1].project(p))
            extra.append(LineString([(x, y), (q.x, q.y)]))
    return segs + extra


def _orthogonal_completions(main_segs):
    """If the main outline (thickest width) is one open chain, the two L-shaped ways to close it."""
    from shapely.ops import linemerge

    joined = unary_union(main_segs)
    merged = joined if joined.geom_type == "LineString" else linemerge(joined)
    chains = [merged] if merged.geom_type == "LineString" else list(getattr(merged, "geoms", []))
    if not chains:
        return []
    chain = max(chains, key=lambda c: c.length)
    if chain.is_ring:
        return []
    (ax, ay), (bx, by) = chain.coords[0], chain.coords[-1]
    out = []
    for corner in ((ax, by), (bx, ay)):
        ring = list(chain.coords) + [corner]
        poly = Polygon(ring).buffer(0)
        if poly.geom_type == "Polygon" and poly.area > 0:
            out.append(poly)
    return out


def read_view(page, view: dict, widths, gap_m: float = 0.3, expected_area: float | None = None):
    """Faces of the outline strokes (metres). If the outline is open, also the two L-shaped
    completions (`options`), to be chosen against the reference level (vertical continuity)."""
    scale = float(view["scale"])
    k = PT * scale  # metres per point at this scale
    if view.get("outline_fill"):
        return [fill_outline(page, view, k)], k, []
    if view.get("outline_trace"):
        return [trace_outline(page, view["outline_trace"], view["bbox_pt"], k)], k, []
    segs = _segments(page, view["bbox_pt"], widths)
    closed = _close_gaps(segs, gap_m / k)
    faces = sorted(polygonize(unary_union(closed)), key=lambda g: -g.area)
    faces = [affinity.scale(f, k, k, origin=(0, 0)) for f in faces]
    options = []
    thick = max((w for w in widths if _segments(page, view["bbox_pt"], [w])), default=None)
    if thick is not None:
        options = [affinity.scale(c, k, k, origin=(0, 0))
                   for c in _orthogonal_completions(_segments(page, view["bbox_pt"], [thick]))]
    big_face = faces[0].area if faces else 0.0
    if options and max(o.area for o in options) > 1.5 * big_face:  # outline is open: faces are pieces
        return faces, k, options
    return faces, k, []


def trace_outline(page, trace: dict, bbox, k: float) -> Polygon:
    """Draft a footprint from ordered PDF facade segments, extending adjacent lines to corners.

    Selection and the reason for bridging interruptions are project data, never a reference OSM.
    This traces a proposed envelope only; it does not classify walls, rooms or vertical elements.
    """
    if not trace.get("why") or len(trace.get("segments", [])) < 3:
        raise ValueError("outline_trace needs why and at least three ordered segments")
    drawings = page.get_drawings()
    lines = []
    for source in trace["segments"]:
        item = drawings[source["path"]]["items"][source["item"]]
        if item[0] != "l":
            raise ValueError("outline_trace source must be a straight PDF line")
        a, b = item[1:]
        if abs(a - b) < 1e-6 or not all(
            bbox[0] <= p.x <= bbox[2] and bbox[1] <= p.y <= bbox[3] for p in (a, b)
        ):
            raise ValueError("outline_trace source is degenerate or outside the view")
        lines.append((a, b))
    corners = []
    for (a, b), (c, d) in zip(lines[-1:] + lines[:-1], lines):
        ux, uy = b.x - a.x, b.y - a.y
        vx, vy = d.x - c.x, d.y - c.y
        cross = ux * vy - uy * vx
        if abs(cross) < 1e-9:
            raise ValueError("outline_trace consecutive lines must intersect")
        t = ((c.x - a.x) * vy - (c.y - a.y) * vx) / cross
        corners.append(((a.x + t * ux) * k, -(a.y + t * uy) * k))
    poly = Polygon(corners)
    if not poly.is_valid or poly.area <= 0:
        raise ValueError("outline_trace forms an invalid polygon")
    if not all(bbox[0] <= x / k <= bbox[2] and bbox[1] <= -y / k <= bbox[3]
               for x, y in corners):
        raise ValueError("outline_trace corners extend outside the view")
    return poly


def fill_outline(page, view: dict, k: float) -> Polygon:
    """A selected connected component of source fill, without closing gaps or simplifying it."""
    from shapely.geometry import box

    cfg = view["outline_fill"]
    if not cfg.get("why"):
        raise ValueError("outline_fill requires why")
    parts = []
    clip = box(*view["bbox_pt"])
    for d in page.get_drawings():
        color = d.get("fill")
        if color is None or max(abs(a - b) for a, b in zip(color, cfg["color"])) > cfg.get("color_tol", 0.005):
            continue
        if any(it[0] not in ("l", "re") for it in d["items"]):
            raise ValueError("outline_fill currently requires straight source edges")
        segs = [LineString([tuple(it[1]), tuple(it[2])]) for it in d["items"] if it[0] == "l"]
        segs += [LineString([it[1].tl, it[1].tr, it[1].br, it[1].bl, it[1].tl])
                 for it in d["items"] if it[0] == "re"]
        edges = [(a, b) for s in segs for a, b in zip(list(s.coords), list(s.coords)[1:])]
        for p in polygonize(unary_union(segs)):
            q = p.representative_point()
            winding = 0
            for (ax, ay), (bx, by) in edges:
                cross = (bx - ax) * (q.y - ay) - (q.x - ax) * (by - ay)
                if ay <= q.y < by and cross > 0:
                    winding += 1
                elif by <= q.y < ay and cross < 0:
                    winding -= 1
            filled = winding % 2 != 0 if d.get("even_odd") else winding != 0
            if filled and clip.covers(p):
                parts.append(p)
    merged = unary_union(parts)
    polys = [merged] if merged.geom_type == "Polygon" else list(getattr(merged, "geoms", []))
    polys = sorted((p for p in polys if p.area * k * k >= cfg.get("min_area_m2", 1)), key=lambda p: -p.area)
    index = int(cfg.get("component", 0))
    if not 0 <= index < len(polys):
        raise ValueError("outline_fill component not found")
    # Source PDF +y points down; normalized +y points up.
    return affinity.scale(polys[index], k, -k, origin=(0, 0))


def labels(page, view: dict, k: float, margin: float = 25.0):
    """Words whose centre falls in the view (plus a margin: area captions sit just below plans)."""
    x0, y0, x1, y1 = view["bbox_pt"]
    out = []
    for w in page.get_text("words"):
        cx, cy = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        if x0 - margin <= cx <= x1 + margin and y0 - margin <= cy <= y1 + margin:
            out.append({"text": w[4], "x": (w[0] + w[2]) / 2 * k, "y": -(w[1] + w[3]) / 2 * k})
    return out


def reference(page, view: dict, width: float, k: float) -> Polygon | None:
    """The common reference (site boundary) as a polygon, from its stroke width (dashed lines)."""
    segs = _segments(page, view["bbox_pt"], [width])
    if not segs:
        return None
    hull = unary_union(segs).convex_hull
    return affinity.scale(hull, k, k, origin=(0, 0)) if hull.geom_type == "Polygon" else None


def extract(project) -> dict:
    cfg = project.cfg
    if cfg.get("pdf_sha256"):
        from bim2osm.dwg import sha256

        if sha256(project.root / cfg["pdf"]) != cfg["pdf_sha256"]:
            raise ValueError("PDF hash differs from the configured source; review segment selections")
    doc = pymupdf.open(project.root / cfg["pdf"])
    widths = cfg["outline_widths"]
    out = plans_of(project.work)
    out.mkdir(parents=True, exist_ok=True)
    levels = {}
    ref0 = None
    pending_completion: dict[str, list] = {}
    shifts: dict[str, tuple[float, float]] = {}
    for name, view in cfg["views"].items():
        page = doc[int(view.get("page", cfg.get("page", 0)))]
        expected = cfg.get("area_table", {}).get(name)
        faces, k, options = read_view(page, view, widths, float(cfg.get("gap_m", 0.3)), expected)
        note = ("agent-selected PDF facade segments extended to their intersections; pending human review"
                if view.get("outline_trace") else "closed faces of the outline strokes")
        if view.get("outline_fill"):
            note = "connected component of selected source PDF fill; no gap closing or simplification"
        if options:
            pending_completion[name] = options
            faces = [max(options, key=lambda o: o.area)] + faces  # provisional; chosen below
            note = "open outline: closed by orthogonal completion (chosen against the reference level)"
        if not faces:
            levels[name] = {"error": "no closed outline"}
            continue
        outline, others = faces[0], [f for f in faces[1:] if f.area > 1.0]
        if cfg.get("vertical_widths"):  # vertical elements drawn apart: never split the outline face
            vsegs = _segments(page, view["bbox_pt"], cfg["vertical_widths"])
            others += [g for g in (affinity.scale(f, k, k, origin=(0, 0))
                                   for f in polygonize(unary_union(vsegs))) if g.area > 1.0]
        ref = reference(page, view, float(cfg["reference_width"]), k) if cfg.get("reference_width") else None
        dx = dy = 0.0
        if "origin_pt" in view:
            dx, dy = -float(view["origin_pt"][0]) * k, float(view["origin_pt"][1]) * k
        if ref is not None:  # common frame: reference's min corner at the origin
            bx, by = ref.bounds[:2]
            if ref0 is None:
                ref0 = ref
            dx, dy = -bx, -by
        shifts[name] = (dx, dy)
        move = lambda g, dx=dx, dy=dy: affinity.translate(g, dx, dy)
        outline = move(outline)
        inside = [move(f) for f in others if f.representative_point().within(faces[0])]
        apart = [move(f) for f in others if not f.representative_point().within(faces[0])]
        levels[name] = {
            "how": note,
            "page": int(view.get("page", cfg.get("page", 0))),
            "kind": view.get("kind", "floor"),
            "outline": [list(c) for c in outline.exterior.coords[:-1]],
            "outline_holes": [[list(c) for c in ring.coords[:-1]] for ring in outline.interiors],
            "outline_area": round(outline.area, 2), "vertices": len(outline.exterior.coords) - 1,
            "area_table": expected,
            "area_delta_rel": round((outline.area - expected) / expected, 4) if expected else None,
            "inside_faces": [{"area": round(f.area, 2), "polygon": [list(c) for c in f.exterior.coords[:-1]]}
                             for f in inside],
            "separate_faces": [{"area": round(f.area, 2), "polygon": [list(c) for c in f.exterior.coords[:-1]]}
                               for f in apart],
            "reference_size": [round(ref.bounds[2] - ref.bounds[0], 2), round(ref.bounds[3] - ref.bounds[1], 2)]
            if ref is not None else None,
            "labels": [{"text": t["text"], "x": round(t["x"] + dx, 2), "y": round(t["y"] + dy, 2)}
                       for t in labels(page, view, k)],
        }
    base = cfg.get("align_to")
    if base and base in levels and "outline" in levels[base]:
        ref = Polygon(levels[base]["outline"])
        for name, options in pending_completion.items():  # vertical continuity decides the closure
            if name == base:
                continue
            dx, dy = shifts[name]
            scored = []
            for o in options:
                moved = affinity.translate(o, dx, dy)
                rx, ry, _ = refine_translation(moved, ref)
                moved = affinity.translate(moved, rx, ry)
                scored.append((moved.intersection(ref).area / moved.union(ref).area, o, moved))
            best_iou, best, moved = max(scored, key=lambda t: t[0])
            lv = levels[name]
            lv["outline"] = [[round(x - 0, 4), round(y, 4)] for x, y in
                             affinity.translate(best, dx, dy).exterior.coords[:-1]]
            lv["outline_area"] = round(best.area, 2)
            lv["vertices"] = len(best.exterior.coords) - 1
            lv["completion_iou_with_" + base] = round(best_iou, 4)
            if lv.get("area_table"):
                lv["area_delta_rel"] = round((best.area - lv["area_table"]) / lv["area_table"], 4)
        for name, lv in levels.items():
            if name == base or "outline" not in lv or cfg["views"][name].get("align_to") is False:
                continue
            dx, dy, hits = refine_translation(Polygon(lv["outline"]), ref)
            lv["refine_translation"] = [round(dx, 3), round(dy, 3)]
            lv["refine_matched_corners"] = hits
            if dx or dy:
                shift = lambda pts, dx=dx, dy=dy: [[round(x + dx, 4), round(y + dy, 4)] for x, y in pts]
                lv["outline"] = shift(lv["outline"])
                lv["outline_holes"] = [shift(pts) for pts in lv["outline_holes"]]
                for key in ("inside_faces", "separate_faces"):
                    for f in lv[key]:
                        f["polygon"] = shift(f["polygon"])
                for t in lv["labels"]:
                    t["x"], t["y"] = round(t["x"] + dx, 2), round(t["y"] + dy, 2)
    _classify(levels)
    for name, lv in levels.items():  # visual check: extraction drawn over the PDF itself
        if "outline" not in lv:
            continue
        page = doc[lv["page"]]
        dx, dy = shifts.get(name, (0.0, 0.0))
        rdx, rdy = lv.get("refine_translation") or (0.0, 0.0)
        lv["frame_shift"] = [round(dx + rdx, 4), round(dy + rdy, 4)]
        lv["check_image"] = str(render_check(page, cfg["views"][name], lv, dx + rdx, dy + rdy,
                                             out / f"{name}-check.png").relative_to(project.root))
        if cfg["views"][name].get("overlays"):
            lv["overlay_image"] = str(render_overlays(page, cfg["views"][name], lv, levels,
                                                       out / f"{name}-overlay.png").relative_to(project.root))
    (out / "levels.json").write_text(json.dumps(levels, indent=2, ensure_ascii=False))
    return levels


def _classify(levels: dict) -> None:
    """Separate faces: vertical element if the same polygon is in another level; otherwise labelled
    by a number in the plan text equal to its area (the plan's own name for it)."""
    import re

    for name, lv in levels.items():
        if "outline" not in lv:
            continue
        words = lv["labels"]
        for f in lv["inside_faces"] + lv["separate_faces"]:
            poly = Polygon(f["polygon"])
            f["role"] = "unknown"
            for other, ov in levels.items():
                if other == name or "outline" not in ov:
                    continue
                for g in ov["inside_faces"] + ov["separate_faces"]:
                    q = Polygon(g["polygon"])
                    if poly.intersection(q).area / poly.union(q).area > 0.8:
                        f["role"] = "vertical"
                        f.setdefault("levels", sorted({name, other}))
            if f["role"] != "unknown":
                continue
            for w in words:
                try:
                    value = float(re.sub(r"[^0-9.]", "", w["text"].replace(",", ".")) or "nan")
                except ValueError:
                    continue
                if math.isnan(value) or abs(value - poly.area) > max(0.05, 0.005 * poly.area):
                    continue
                # the caption is the text just above the number, overlapping it horizontally
                above = [t for t in words if not re.search(r"[0-9]", t["text"])
                         and 0.3 < t["y"] - w["y"] < 2.5 and abs(t["x"] - w["x"]) < 3.0]
                if above:
                    first = min(above, key=lambda t: (t["y"], abs(t["x"] - w["x"])))
                    row = [t for t in words if abs(t["y"] - first["y"]) < 0.3
                           and not re.search(r"[0-9]", t["text"])]
                    caption = [first]
                    for t in sorted(row, key=lambda t: t["x"]):  # contiguous words to the right
                        if t is not first and 0 < t["x"] - caption[-1]["x"] < 3.0:
                            caption.append(t)
                    f["role"] = "labelled"
                    f["label"] = " ".join(t["text"] for t in caption)
                    break


def render_check(page, view: dict, lv: dict, dx: float, dy: float, path: Path) -> Path:
    """The PDF view with the extraction on top: red = outline, green = vertical elements,
    blue = labelled separate areas, orange = unknown. Looked at before anything is delivered."""
    k = PT * float(view["scale"])
    x0, y0, x1, y1 = view["bbox_pt"]
    clip = pymupdf.Rect(x0, y0, x1, y1)
    zoom = 2.0
    pix = page.get_pixmap(clip=clip, matrix=pymupdf.Matrix(zoom, zoom))
    tmp = pymupdf.open()
    pg = tmp.new_page(width=pix.width, height=pix.height)
    pg.insert_image(pg.rect, pixmap=pix)

    def to_px(pts):
        return [pymupdf.Point(((x - dx) / k - x0) * zoom, (-(y - dy) / k - y0) * zoom) for x, y in pts]

    def draw(pts, color, width):
        q = to_px(pts)
        pg.draw_polyline(q + [q[0]], color=color, width=width)

    draw(lv["outline"], (1, 0, 0), 3)
    for pts in lv.get("outline_holes", []):
        draw(pts, (1, 0.5, 0), 1)
    colors = {"vertical": (0, 0.6, 0), "labelled": (0, 0.3, 1), "unknown": (1, 0.5, 0)}
    for f in lv["inside_faces"] + lv["separate_faces"]:
        draw(f["polygon"], colors[f.get("role", "unknown")], 2)
        if f.get("name"):  # optional label at the face's inner point
            c = to_px([Polygon(f["polygon"]).representative_point().coords[0]])[0]
            pg.insert_text((c.x - 8, c.y + 4), f["name"], fontsize=9, color=colors[f.get("role", "unknown")])
    pg.get_pixmap().save(path)
    return path


def render_overlays(page, view: dict, lv: dict, levels: dict, path: Path) -> Path:
    """Current contour and named neighbouring footprints in the same normalized frame."""
    from shapely.geometry import box

    clip = pymupdf.Rect(view["bbox_pt"])
    zoom = min(2000 / clip.width, 1400 / clip.height)
    pix = page.get_pixmap(clip=clip, matrix=pymupdf.Matrix(zoom, zoom))
    doc = pymupdf.open()
    pg = doc.new_page(width=pix.width, height=pix.height + 100)
    pg.insert_image(pymupdf.Rect(0, 100, pix.width, pix.height + 100), pixmap=pix)
    pg.draw_rect(pymupdf.Rect(0, 100, pix.width, pix.height + 100), fill=(1, 1, 1),
                 color=None, fill_opacity=0.45)
    k = PT * float(view["scale"])
    dx, dy = lv["frame_shift"]
    bounds = box(clip.x0 * k + dx, -clip.y1 * k + dy, clip.x1 * k + dx, -clip.y0 * k + dy)
    palette = [(0, 0.35, 0.9), (0.5, 0, 0.7), (0, 0.6, 0.25)]
    legend = [f"{['BLUE', 'PURPLE', 'GREEN'][i % 3]} dashed = {n}" for i, n in enumerate(view["overlays"])]
    pg.insert_text((15, 25), "RED = current contour", fontsize=16)
    pg.insert_text((15, 48), " | ".join(legend), fontsize=13)
    pg.insert_text((15, 72), "Source registration; no shape fitting.", fontsize=12)
    entries = [(lv, (0.9, 0, 0), None)] + [(levels[n], palette[i % len(palette)], "[6 4] 0")
                                         for i, n in enumerate(view["overlays"])]
    for item, color, dashes in entries:
        rings = [item["outline"]] + item.get("outline_holes", [])
        for pts in rings:
            line = LineString(pts + [pts[0]]).intersection(bounds)
            for seg in ([line] if line.geom_type == "LineString" else getattr(line, "geoms", [])):
                if seg.geom_type != "LineString":
                    continue
                q = [pymupdf.Point(((x - dx) / k - clip.x0) * zoom,
                                    (-(y - dy) / k - clip.y0) * zoom + 100) for x, y in seg.coords]
                pg.draw_polyline(q, color=color, width=2, dashes=dashes)
    pg.get_pixmap().save(path)
    doc.close()
    return path




def refine_translation(poly: Polygon, ref: Polygon, search: float = 2.0, tol: float = 0.05):
    """Translation (within +-search m) that puts most corners of `poly` on corners of `ref`; ties
    broken by overlap. Coarse alignment by a drawn reference is rarely exact between views."""
    a = list(poly.exterior.coords)[:-1]
    b = list(ref.exterior.coords)[:-1]
    best = (0.0, 0.0, -1, 0.0)
    cands = {(round(bx - ax, 3), round(by - ay, 3)) for ax, ay in a for bx, by in b
             if abs(bx - ax) <= search and abs(by - ay) <= search}
    cands.add((0.0, 0.0))
    for dx, dy in cands:
        hits = sum(any(abs(ax + dx - bx) <= tol and abs(ay + dy - by) <= tol for bx, by in b) for ax, ay in a)
        overlap = affinity.translate(poly, dx, dy).intersection(ref).area
        if (hits, overlap) > (best[2], best[3]):
            best = (dx, dy, hits, overlap)
    return best[0], best[1], best[2]

