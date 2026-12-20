"""Stage B4: exterior openings of one level read from the PDF plan, on the schema envelope.

Plans rarely give heights; positions and widths come from the drawing, heights are declared assumptions.

- glazing: facade modules between posts (small rectangles of `post_width` strokes on the facade, e.g.
  mullions every 1.25 m); a run of modules no farther apart than `max_bay` m is glazed facade;
- doors: door swings (a polyline of `door_width` strokes, about square, 0.6-1.6 m) touching the facade.

project.json "openings": {"post_width": 1.42, "door_width": 0.28, "max_bay": 2.5,
                          "window": {"sill": 1.0, "head": 2.6}, "door": {"head": 2.1}}

Output: work/B/<level>-openings.json (glazed runs and doors as positions along the envelope ring) and
<level>-openings.png (envelope, posts, glazed runs, doors over the PDF view).
"""

from __future__ import annotations

import itertools
import json

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import substring, unary_union

from bim2osm.layout import plans_of, schema_of

DEFAULTS = {"post_width": 1.42, "door_width": 0.28, "max_bay": 2.5, "post_dist": 0.4, "door_dist": 0.3,
            "window": {"sill": 1.0, "head": 2.6}, "door": {"head": 2.1}}


def _cfg(project, level: str) -> dict:
    cfg = {**DEFAULTS, **{k: v for k, v in project.cfg.get("openings", {}).items() if k != "by_level"}}
    return {**cfg, **project.cfg.get("openings", {}).get("by_level", {}).get(level, {})}


def detect(project, level: str) -> dict:
    import pymupdf

    from bim2osm.pdfplan import PT

    cfg = _cfg(project, level)
    view = project.cfg["views"][level]
    A = json.loads((plans_of(project.work) / "levels.json").read_text())[level]
    env = Polygon(json.loads((schema_of(project.work) / "levels.json").read_text())["envelopes"][level])
    ring = env.exterior
    k = PT * float(view["scale"])
    dx, dy = A["frame_shift"][:2]
    x0, y0, x1, y1 = view["bbox_pt"]
    page = pymupdf.open(project.root / project.cfg["pdf"])[int(project.cfg["views"][level].get("page", project.cfg.get("page", 0)))]

    def m(p):
        return (p.x * k + dx, -p.y * k + dy)

    post_lines, swings = [], []
    for d in page.get_drawings():
        r = d["rect"]
        if not (x0 <= r.x0 and r.x1 <= x1 and y0 <= r.y0 and r.y1 <= y1):
            continue
        w = d.get("width") or 0
        lines = [LineString([m(it[1]), m(it[2])]) for it in d["items"] if it[0] == "l"]
        if abs(w - cfg["post_width"]) < 0.03:
            post_lines += lines
        elif abs(w - cfg["door_width"]) < 0.03 and len(lines) >= 6:
            g = unary_union(lines)
            bx0, by0, bx1, by1 = g.bounds
            side = max(bx1 - bx0, by1 - by0)
            if 0.6 <= side <= 1.6 and min(bx1 - bx0, by1 - by0) >= 0.6 * side:
                swings.append(box(bx0, by0, bx1, by1))
    posts = [g for g in getattr(unary_union([ln.buffer(0.02) for ln in post_lines]), "geoms", [])
             if ring.distance(g) <= cfg["post_dist"]]
    # corners of the envelope count as posts (a glazed facade reaches its corner), but two corners
    # alone never make glazing (a jog with no posts stays opaque)
    corners = [ring.project(Point(c)) for c in ring.coords[:-1]] + [ring.length]
    marks = sorted([(ring.project(g.centroid), True) for g in posts] + [(c, False) for c in corners])
    runs = []  # glazed runs along the ring: consecutive marks closer than max_bay, one a real post
    for (a, real_a), (b, real_b) in itertools.pairwise(marks):
        if b - a <= cfg["max_bay"] and (real_a or real_b) and b - a > 1e-6:
            if runs and abs(runs[-1][1] - a) < 1e-6:
                runs[-1][1] = b
            else:
                runs.append([a, b])
    doors = []
    for sw in swings:
        if ring.distance(sw) > cfg["door_dist"]:
            continue
        touch = ring.intersection(sw.buffer(cfg["door_dist"]))
        parts = [g for g in getattr(touch, "geoms", [touch]) if g.length > 0.3]
        if parts:
            seg = max(parts, key=lambda g: g.length)
            s0, s1 = sorted((ring.project(Point(seg.coords[0])), ring.project(Point(seg.coords[-1]))))
            width = max(sw.bounds[2] - sw.bounds[0], sw.bounds[3] - sw.bounds[1])
            mid = (s0 + s1) / 2
            doors.append([mid - width / 2, mid + width / 2])
    doors = _merge(sorted(doors))  # double doors: two leaves side by side
    glazed = sum(b - a for a, b in runs)
    return {"level": level, "perimeter": round(ring.length, 2), "posts": len(posts),
            "glazed_runs": [[round(a, 3), round(b, 3)] for a, b in runs], "glazed_length": round(glazed, 2),
            "doors": [[round(a, 3), round(b, 3)] for a, b in doors],
            "window": cfg["window"], "door": cfg["door"], "post_centres": [list(g.centroid.coords[0]) for g in posts]}


def _merge(spans: list[list[float]], gap: float = 0.15) -> list[list[float]]:
    out: list[list[float]] = []
    for a, b in spans:
        if out and a - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def write(project, level: str) -> dict:
    import pymupdf

    from bim2osm.pdfplan import PT

    r = detect(project, level)
    out = schema_of(project.work)
    (out / f"{level}-openings.json").write_text(json.dumps(r, indent=2))
    env = Polygon(json.loads((out / "levels.json").read_text())["envelopes"][level])
    ring = env.exterior
    view = project.cfg["views"][level]
    A = json.loads((plans_of(project.work) / "levels.json").read_text())[level]
    dx, dy = A["frame_shift"][:2]
    k = PT * float(view["scale"])
    x0, y0, x1, y1 = view["bbox_pt"]
    zoom, head = 2.0, 60
    page = pymupdf.open(project.root / project.cfg["pdf"])[int(project.cfg["views"][level].get("page", project.cfg.get("page", 0)))]
    pix = page.get_pixmap(clip=pymupdf.Rect(x0, y0, x1, y1), matrix=pymupdf.Matrix(zoom, zoom))
    doc = pymupdf.open()
    pg = doc.new_page(width=pix.width, height=pix.height + head + 40)
    pg.draw_rect(pg.rect, color=None, fill=(1, 1, 1))
    pg.insert_image(pymupdf.Rect(0, head, pix.width, head + pix.height), pixmap=pix)
    pg.draw_rect(pymupdf.Rect(0, head, pix.width, head + pix.height), color=None, fill=(1, 1, 1), fill_opacity=0.55)

    def px(pts):
        return [pymupdf.Point(((x - dx) / k - x0) * zoom, head + (-(y - dy) / k - y0) * zoom) for x, y in pts]

    q = px(list(ring.coords))
    pg.draw_polyline(q, color=(0.4, 0.4, 0.4), width=4)
    for a, b in r["glazed_runs"]:
        pg.draw_polyline(px(list(substring(ring, a, b).coords)), color=(0.1, 0.45, 1.0), width=6)
    for a, b in r["doors"]:
        pg.draw_polyline(px(list(substring(ring, a, b).coords)), color=(1.0, 0.45, 0.0), width=9)
    for c in r["post_centres"]:
        p = px([c])[0]
        pg.draw_circle(p, 2.2, color=(0, 0.55, 0), fill=(0, 0.55, 0))
    pg.insert_text((6, 22), f"{level}: openings read from the plan", fontsize=15)
    pg.insert_text((6, 42), f"{r['posts']} mullions, glazed {r['glazed_length']} m of {r['perimeter']} m of facade, "
                            f"{len(r['doors'])} doors", fontsize=10, color=(0.3, 0.3, 0.3))
    y = pix.height + head + 24
    for col, label, x in (((0.1, 0.45, 1.0), "glazed facade (between mullions)", 6),
                          ((1.0, 0.45, 0.0), "exterior door", 260), ((0.4, 0.4, 0.4), "no mullions (opaque?)", 400),
                          ((0, 0.55, 0), "mullion", 590)):
        pg.draw_line((x, y - 4), (x + 22, y - 4), color=col, width=5)
        pg.insert_text((x + 28, y), label, fontsize=10)
    path = out / f"{level}-openings.png"
    pg.get_pixmap().save(path)
    return {**r, "image": path}
