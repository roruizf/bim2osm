"""Presentation sheets, drawn FROM work/B/building.osm (C6): one A3 sheet per level.

Each sheet: spaces filled with their space type color (code, type, area), exterior windows and doors on
the facade, the outline of the level below (dotted) and above (dashed) for vertical adjacency, north
arrow, scale bar, the table of spaces and a title block. Output work/B/sheets/<level>.png + sheets.pdf.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from shapely.geometry import Polygon
from shapely.ops import unary_union

from bim2osm.layout import schema_of

A3 = (1190.0, 842.0)  # landscape, pt
INK, GREY = (0.1, 0.1, 0.1), (0.45, 0.45, 0.45)
WINDOW, DOOR = (0.1, 0.45, 1.0), (1.0, 0.45, 0.0)
BELOW, ABOVE = (0.45, 0.1, 0.7), (0.8, 0.1, 0.1)
ZONE = (0.05, 0.2, 0.55)


def _rgb(st) -> tuple[float, float, float]:
    c = st.renderingColor().get()
    return (c.renderingRedValue() / 255, c.renderingGreenValue() / 255, c.renderingBlueValue() / 255)


def level_data(osm, names: list[dict]) -> dict[str, dict]:
    """Per level: spaces (row, footprint, color), envelope, exterior openings as plan segments."""
    from bim2osm.audit import _world
    from bim2osm.schema import space_footprint

    spaces = {s.nameString(): s for s in osm.getSpaces()}
    out: dict[str, dict] = {}
    for r in names:
        d = out.setdefault(r["level"], {"spaces": [], "openings": [], "story": r["story"], "z": r["z"],
                                        "height": r["height"]})
        sp = spaces[r["space"]]
        st = sp.spaceType().get()
        zone = sp.thermalZone().get().nameString() if sp.thermalZone().is_initialized() else ""
        d["spaces"].append({**r, "zone": zone, "footprint": space_footprint(sp), "color": _rgb(st),
                            "type": st.nameString(),
                            "area": round(sp.floorArea(), 2), "volume": round(sp.volume(), 2),
                            "glazing": round(sum(x.grossArea() for f in sp.surfaces() for x in f.subSurfaces()
                                                 if "Window" in x.subSurfaceType()), 2)})
        for f in sp.surfaces():
            for x in f.subSurfaces():
                pts = _world(x)
                xy = sorted({(round(p[0], 4), round(p[1], 4)) for p in pts})
                d["openings"].append({"a": xy[0], "b": xy[-1], "door": "Door" in x.subSurfaceType()})
    for d in out.values():
        d["envelope"] = unary_union([s["footprint"].buffer(0.01, join_style="mitre") for s in d["spaces"]]
                                    ).buffer(-0.01, join_style="mitre")
    return out


def draw_level(pg, frame, levels: dict, order: list[str], level: str, north: float, meta: dict) -> None:
    import pymupdf

    d = levels[level]
    x0, y0, x1, y1 = frame
    i = order.index(level)
    below = levels.get(order[i - 1]) if i > 0 else None
    above = levels.get(order[i + 1]) if i + 1 < len(order) else None
    allb = [d["envelope"]] + [o["envelope"] for o in (below, above) if o]
    bx0, by0, bx1, by1 = unary_union(allb).bounds
    s = min((x1 - x0 - 40) / (bx1 - bx0), (y1 - y0 - 60) / (by1 - by0))  # pt per metre
    ox = x0 + (x1 - x0 - s * (bx1 - bx0)) / 2
    oy = y0 + 30 + (y1 - y0 - 60 - s * (by1 - by0)) / 2

    def P(x, y):
        return pymupdf.Point(ox + (x - bx0) * s, oy + (by1 - y) * s)

    def ring(poly):
        return [P(*c) for c in poly.exterior.coords]

    for sp in d["spaces"]:
        g = sp["footprint"]
        pg.draw_polyline(ring(g), color=GREY, fill=sp["color"], fill_opacity=0.55, width=0.5)
        for h in g.interiors:
            pg.draw_polyline([P(*c) for c in h.coords], color=GREY, fill=(1, 1, 1), width=0.5)
    zones: dict[str, list] = {}
    for sp in d["spaces"]:
        zones.setdefault(sp["zone"], []).append(sp["footprint"])
    for fps in zones.values():  # a thermal zone of several spaces: one outline around them
        if len(fps) > 1:
            u = unary_union([f.buffer(0.01, join_style="mitre") for f in fps]).buffer(-0.01, join_style="mitre")
            for g in getattr(u, "geoms", [u]):
                pg.draw_polyline(ring(g.buffer(-0.12, join_style="mitre")), color=ZONE, width=2.2)
    for e in getattr(d["envelope"], "geoms", [d["envelope"]]):
        pg.draw_polyline(ring(e), color=INK, width=2.0)
    for other, dash, col in ((below, "[1.5 2] 0", BELOW), (above, "[7 3] 0", ABOVE)):
        if other:
            for e in getattr(other["envelope"], "geoms", [other["envelope"]]):
                pg.draw_polyline(ring(e), color=col, width=1.2, dashes=dash)
    for o in d["openings"]:
        pg.draw_line(P(*o["a"]), P(*o["b"]), color=DOOR if o["door"] else WINDOW, width=3.2 if o["door"] else 2.6)
    for sp in d["spaces"]:
        c = P(*sp["footprint"].representative_point().coords[0])
        lines = [(sp["code"], 8.5, INK)] + ([(sp["type"], 6.5, GREY), (f"{sp['area']:.1f} m²", 6.5, GREY)]
                                             if sp["footprint"].area >= 6 else [])
        for j, (t, fs, col) in enumerate(lines):
            w = pymupdf.get_text_length(t, fontsize=fs)
            pg.insert_text((c.x - w / 2, c.y + 9 * j), t, fontsize=fs, color=col)
    # north arrow: model +y is `north` degrees clockwise of true north
    a = math.radians(-north)
    cx, cy, r = x1 - 45, y0 + 50, 22
    pg.draw_circle((cx, cy), r + 4, color=GREY, width=0.6)
    tip = pymupdf.Point(cx + r * math.sin(a), cy - r * math.cos(a))
    tail = pymupdf.Point(cx - r * math.sin(a), cy + r * math.cos(a))
    pg.draw_line(tail, tip, color=INK, width=1.2)
    left = pymupdf.Point(tip.x - 5 * math.sin(a) - 4 * math.cos(a), tip.y + 5 * math.cos(a) - 4 * math.sin(a))
    right = pymupdf.Point(tip.x - 5 * math.sin(a) + 4 * math.cos(a), tip.y + 5 * math.cos(a) + 4 * math.sin(a))
    pg.draw_polyline([left, tip, right], color=INK, fill=INK, width=1)
    pg.insert_text((tip.x + 3, tip.y - 3), "N", fontsize=10, color=INK)
    # scale bar 10 m
    sx, sy = x0 + 20, y1 - 18
    for k in range(5):
        pg.draw_rect(pymupdf.Rect(sx + k * 2 * s, sy, sx + (k + 1) * 2 * s, sy + 4), color=INK,
                     fill=INK if k % 2 == 0 else (1, 1, 1), width=0.5)
    pg.insert_text((sx, sy - 3), "0", fontsize=7)
    pg.insert_text((sx + 10 * s - 8, sy - 3), "10 m", fontsize=7)


def draw_table(pg, frame, d: dict, legend: dict) -> None:
    import pymupdf

    x0, y0, x1, y1 = frame
    cols = [("Space", 0), ("Type", 92), ("Zone", 150), ("m²", 196), ("m³", 226), ("Glass m²", 256)]
    y = y0 + 12
    pg.insert_text((x0, y), "Spaces", fontsize=10, color=INK)
    y += 14
    for t, dx in cols:
        pg.insert_text((x0 + dx, y), t, fontsize=7, color=GREY)
    pg.draw_line((x0, y + 3), (x1, y + 3), color=GREY, width=0.4)
    rows = sorted(d["spaces"], key=lambda s: (s["code"].startswith("S"), [int(p) for p in
                                                                         s["code"].lstrip("S").split(".")]))
    fs = 7 if len(rows) <= 30 else 6
    step = min(11.0, (y1 - y - 140) / max(len(rows) + 2, 1))
    for sp in rows:
        y += step
        pg.draw_rect(pymupdf.Rect(x0 - 9, y - 6, x0 - 3, y), color=None, fill=sp["color"])
        m = re.match(r"TZ-(S?[\d.]+(?:-S?[\d.]+(?=-))?)", sp["zone"])
        vals = [sp["space"], sp["type"], m.group(1) if m else sp["zone"], f"{sp['area']:.1f}", f"{sp['volume']:.0f}",
                f"{sp['glazing']:.1f}" if sp["glazing"] else "–"]
        for (_, dx), v in zip(cols, vals, strict=True):
            pg.insert_text((x0 + dx, y), v, fontsize=fs, color=INK)
    y += step + 2
    pg.draw_line((x0, y - 6), (x1, y - 6), color=GREY, width=0.4)
    tot_a = sum(s["area"] for s in rows)
    tot_v = sum(s["volume"] for s in rows)
    tot_g = sum(s["glazing"] for s in rows)
    for (_, dx), v in zip(cols, ["Total", f"{len(rows)} spaces", f"{len({s['zone'] for s in rows})} zones",
                                 f"{tot_a:.1f}", f"{tot_v:.0f}",
                                 f"{tot_g:.1f}"], strict=True):
        pg.insert_text((x0 + dx, y + 2), v, fontsize=fs, color=INK)
    y += 24
    pg.insert_text((x0, y), "Legend", fontsize=10, color=INK)
    for name, col in sorted(legend.items()):
        y += 12
        pg.draw_rect(pymupdf.Rect(x0, y - 7, x0 + 12, y + 1), color=GREY, fill=col, fill_opacity=0.55, width=0.4)
        pg.insert_text((x0 + 18, y), name, fontsize=7.5)
    for col, label, dash, w in ((WINDOW, "window (exterior)", None, 2.6), (DOOR, "door (exterior)", None, 3.2),
                                (BELOW, "outline of level below", "[1.5 2] 0", 1.2),
                                (ABOVE, "outline of level above", "[7 3] 0", 1.2),
                                (ZONE, "thermal zone of several spaces", None, 2.2)):
        y += 12
        pg.draw_line((x0, y - 3), (x0 + 12, y - 3), color=col, width=w, dashes=dash)
        pg.insert_text((x0 + 18, y), label, fontsize=7.5)


def _frame(pg, project, line1: str, line2: str, n: int, total: int) -> None:
    import pymupdf

    pg.draw_rect(pymupdf.Rect(20, 20, A3[0] - 20, A3[1] - 20), color=INK, width=0.8)
    pg.draw_line((20, A3[1] - 70), (A3[0] - 20, A3[1] - 70), color=INK, width=0.8)
    pg.insert_text((32, A3[1] - 46), project.cfg.get("title", project.cfg.get("name", project.root.name)),
                   fontsize=14, color=INK)
    pg.insert_text((32, A3[1] - 30), line1, fontsize=9, color=GREY)
    pg.insert_text((520, A3[1] - 46), "Energy model geometry (OpenStudio), drawn from building.osm", fontsize=9,
                   color=INK)
    pg.insert_text((520, A3[1] - 30), line2, fontsize=8, color=GREY)
    pg.insert_text((A3[0] - 160, A3[1] - 46), f"Sheet {n}/{total}", fontsize=11, color=INK)
    pg.insert_text((A3[0] - 160, A3[1] - 30), "bim2osm", fontsize=8, color=GREY)


def _image(pg, path: Path, rect) -> None:
    """Place a PNG inside rect keeping its aspect ratio."""
    import pymupdf

    if not path.exists():  # e.g. no PDF view: the facade image is not drawn
        return
    pix = pymupdf.Pixmap(str(path))
    x0, y0, x1, y1 = rect
    k = min((x1 - x0) / pix.width, (y1 - y0) / pix.height)
    w, h = pix.width * k, pix.height * k
    pg.insert_image(pymupdf.Rect(x0, y0, x0 + w, y0 + h), filename=str(path))


def _table(pg, x: float, y: float, title: str, cols: list[tuple[str, float]], rows: list[list[str]],
           fs: float = 8) -> float:
    pg.insert_text((x, y), title, fontsize=10, color=INK)
    y += 15
    for t, dx in cols:
        pg.insert_text((x + dx, y), t, fontsize=fs - 1, color=GREY)
    pg.draw_line((x, y + 3), (x + cols[-1][1] + 50, y + 3), color=GREY, width=0.4)
    for row in rows:
        y += fs + 4
        bold = row[0] == "Total"
        if bold:
            pg.draw_line((x, y - fs - 1), (x + cols[-1][1] + 50, y - fs - 1), color=GREY, width=0.4)
        for (_, dx), v in zip(cols, row, strict=True):
            pg.insert_text((x + dx, y), v, fontsize=fs, color=INK)
    return y + 20


def facades_sheet(pg, osm, out: Path, ifc_openings: bool = False) -> None:
    from bim2osm.audit import check_openings

    _image(pg, out / "osm-facades.png", (40, 40, 800, A3[1] - 90))
    wwr = check_openings(osm)["wwr_by_orientation"]
    rows = [[o, f"{v['wall_m2']:.1f}", f"{v['window_m2']:.1f}", f"{100 * v['wwr']:.0f} %"] for o, v in wwr.items()]
    tw, tg = sum(v["wall_m2"] for v in wwr.values()), sum(v["window_m2"] for v in wwr.values())
    rows.append(["Total", f"{tw:.1f}", f"{tg:.1f}", f"{100 * tg / tw:.0f} %"])
    y = _table(pg, 860, 50, "Window-to-wall ratio",
               [("Orientation", 0), ("Walls m²", 80), ("Glazing m²", 150), ("WWR", 230)], rows)
    doors = sum(1 for x in osm.getSubSurfaces() if x.subSurfaceType() == "Door")
    gdoors = sum(1 for x in osm.getSubSurfaces() if x.subSurfaceType() == "GlassDoor")
    wins = sum(1 for x in osm.getSubSurfaces() if "Window" in x.subSurfaceType())
    lines = ("Exterior walls above grade; glass doors count as glazing.",) + ((f"{wins} windows, {gdoors} glass doors (light blue), {doors} doors (orange)",
              "Windows, glazed curtain walls and exterior doors read from the IFC",
              "(position, width and height of each element flagged external).",
              "Orientation by true north (north axis of the model).") if ifc_openings else
             (f"{wins} windows, {doors} exterior doors (one window per space wall)",
              "Positions and widths read from the plan (mullions, door swings);",
              "heights are assumptions (no elevations): sill 1.0 m, head 2.6 m, door 2.1 m.",
              "Orientation by true north (north axis of the model)."))
    for line in lines:
        pg.insert_text((860, y), line, fontsize=8, color=GREY)
        y += 12


def summary_sheet(pg, osm, levels: dict, order: list[str], out: Path) -> None:
    """The delivered model as it is (four corners: walls, roofs, ground contact, windows, glass doors, doors,
    shading) and its figures. The massing by boundary condition is a compile check, not a picture of the model
    (modeller, F3.1 r9)."""
    from bim2osm import views3d

    img = views3d.osm_views(osm, out / "osm-final-views.png", size=(1100, 800))
    _image(pg, img, (40, 40, 760, A3[1] - 110))
    pg.insert_text((44, A3[1] - 96), "Walls (light), roofs (red), ground contact (brown), windows (blue), glass doors "
                   "(light blue), doors (orange), shading (grey), trees (green)", fontsize=8, color=(0.35, 0.35, 0.35))
    rows = []
    for level in order[::-1]:
        d = levels[level]
        sp = d["spaces"]
        rows.append([d["story"], f"{d['z']:+.2f}", f"{d['height']:.2f}", str(len(sp)),
                     f"{sum(s['area'] for s in sp):.1f}", f"{sum(s['volume'] for s in sp):.0f}",
                     f"{sum(s['glazing'] for s in sp):.1f}"])
    allsp = [s for d in levels.values() for s in d["spaces"]]
    rows.append(["Total", "", "", str(len(allsp)), f"{sum(s['area'] for s in allsp):.1f}",
                 f"{sum(s['volume'] for s in allsp):.0f}", f"{sum(s['glazing'] for s in allsp):.1f}"])
    cols = [("Story", 0), ("z m", 45), ("h m", 85), ("Spaces", 120), ("m²", 165), ("m³", 215), ("Glass m²", 260)]
    y = _table(pg, 800, 50, "By story", cols, rows)
    types: dict[str, list] = {}
    for s in allsp:
        types.setdefault(s["type"], []).append(s)
    rows = [[t, str(len(v)), f"{sum(s['area'] for s in v):.1f}",
             f"{100 * sum(s['area'] for s in v) / sum(s['area'] for s in allsp):.0f} %",
             f"{sum(s['volume'] for s in v):.0f}"] for t, v in sorted(types.items())]
    y = _table(pg, 800, y, "By space type (generic proposal)",
               [("Space type", 0), ("Spaces", 90), ("m²", 140), ("Share", 190), ("m³", 240)], rows)
    bc: dict[tuple[str, str], float] = {}
    for f in osm.getSurfaces():
        k = (f.surfaceType(), f.outsideBoundaryCondition())
        bc[k] = bc.get(k, 0.0) + f.grossArea()
    rows = [[t, b, f"{a:.1f}"] for (t, b), a in sorted(bc.items()) if b != "Surface"]
    sub: dict[str, float] = {}
    for x in osm.getSubSurfaces():
        sub[x.subSurfaceType()] = sub.get(x.subSurfaceType(), 0.0) + x.grossArea()
    rows += [[t, "in exterior walls", f"{a:.1f}"] for t, a in sorted(sub.items())]
    _table(pg, 800, y, "Envelope surfaces (gross)", [("Type", 0), ("Boundary", 90), ("m²", 170)], rows)


def site_sheet(pg, project, osm, levels: dict, order: list[str], north: float) -> None:
    """North up: building outlines, the lot, the street and the neighbours (Site shading of the OSM, with
    their heights), the address."""
    import pymupdf
    from shapely import affinity
    from shapely.geometry import box

    site = project.cfg.get("site", {})

    def turn(g):  # model +y is `north` deg clockwise of true north: rotate counter-clockwise by it
        return affinity.rotate(g, -north, origin=(0, 0))

    shapes = {lv: turn(levels[lv]["envelope"]) for lv in order}
    ctx = None
    if project.cfg.get("context") and project.cfg.get("pdf"):
        from bim2osm import context

        ctx = context.neighbours(project, north)
    shades = []
    for g in osm.getShadingSurfaceGroups():
        if g.shadingSurfaceType() != "Site":
            continue
        roofs = [s for s in g.shadingSurfaces() if "_Roof" in s.nameString()]
        if roofs:
            fp = unary_union([Polygon([(v.x(), v.y()) for v in r.vertices()]) for r in roofs])
            shades.append((turn(fp), roofs[0].vertices()[0].z()))
    items = list(shapes.values()) + [g for g, _ in shades] + ([turn(ctx["lot"])] if ctx else [])
    allg = unary_union(items)
    bx0, by0, bx1, by1 = allg.bounds
    pad = 12.0
    x0, y0, x1, y1 = 60, 110, 800, A3[1] - 100
    s = min((x1 - x0) / (bx1 - bx0 + 2 * pad), (y1 - y0) / (by1 - by0 + 2 * pad))

    def P(x, y):
        return pymupdf.Point(x0 + (x - bx0 + pad) * s, y0 + (by1 + pad - y) * s)

    view = box(bx0 - pad, by0 - pad, bx1 + pad, by1 + pad)
    if ctx and ctx["street"] is not None:  # centreline from OpenStreetMap, carriageway drawn 7 m wide
        line = turn(ctx["street"])
        a, b = line.coords[0], line.coords[-1]
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        from shapely.geometry import LineString

        long = LineString([(a[0] - ux * 500, a[1] - uy * 500), (b[0] + ux * 500, b[1] + uy * 500)])
        band = long.buffer(3.5, cap_style="flat").intersection(view)
        if not band.is_empty:
            pg.draw_polyline([P(*c) for c in band.exterior.coords], color=None, fill=(0.93, 0.93, 0.93))
            mid = long.intersection(view)
            pg.draw_line(P(*mid.coords[0]), P(*mid.coords[-1]), color=GREY, width=0.6, dashes="[6 4] 0")
            c = band.centroid
            pg.insert_text((P(c.x, c.y).x - 30, P(c.x, c.y).y + 3), site.get("street", "street"), fontsize=9,
                           color=GREY)
    for g, h in shades:
        for q in getattr(g, "geoms", [g]):
            pg.draw_polyline([P(*c) for c in q.exterior.coords], color=GREY, fill=(0.75, 0.75, 0.75),
                             fill_opacity=0.5, width=0.6)
            c = q.representative_point()
            t = f"{h:.1f} m"
            pg.insert_text((P(c.x, c.y).x - pymupdf.get_text_length(t, fontsize=7) / 2, P(c.x, c.y).y + 2), t,
                           fontsize=7, color=INK)
    if ctx:
        pg.draw_polyline([P(*c) for c in turn(ctx["lot"]).exterior.coords], color=(0.2, 0.55, 0.2), width=1.2,
                         dashes="[8 3 2 3] 0")
    styles = {"NS": (BELOW, "[1.5 2] 0", 1.2)}
    for lv in order:
        story = levels[lv]["story"]
        col, dash, w = styles.get(story[:2], (INK, None, 1.4 if story != "N00" else 2.2))
        for g in getattr(shapes[lv], "geoms", [shapes[lv]]):
            pg.draw_polyline([P(*c) for c in g.exterior.coords], color=col, width=w, dashes=dash,
                             fill=(0.85, 0.85, 0.85) if story == "N00" else None, fill_opacity=0.6)
    cx, cy, r = 760, 90, 22  # north arrow (north is up on this sheet)
    pg.draw_circle((cx, cy), r + 4, color=GREY, width=0.6)
    pg.draw_polyline([pymupdf.Point(cx - 6, cy + 6), pymupdf.Point(cx, cy - r), pymupdf.Point(cx + 6, cy + 6)],
                     color=INK, fill=INK, width=1)
    pg.insert_text((cx - 4, cy - r - 8), "N", fontsize=11, color=INK)
    sx, sy = 70, 80
    for k in range(5):
        pg.draw_rect(pymupdf.Rect(sx + k * 4 * s, sy, sx + (k + 1) * 4 * s, sy + 4), color=INK,
                     fill=INK if k % 2 == 0 else (1, 1, 1), width=0.5)
    pg.insert_text((sx, sy - 3), "0", fontsize=7)
    pg.insert_text((sx + 20 * s - 8, sy - 3), "20 m", fontsize=7)
    y = 60
    for label, value in (("Address", site.get("address", "")),
                         ("Position", f"lat {site['lat']:.5f}, lon {site['lon']:.5f}" if "lat" in site else ""),
                         ("North axis", f"{north:.1f}° (plan +y clockwise from true north)"),
                         ("Street", f"{site.get('street', '')} at {site.get('street_bearing', '')}°"),
                         ("Weather file", Path(project.cfg.get("epw", "")).name)):
        pg.insert_text((860, y), label, fontsize=8, color=GREY)
        pg.insert_text((940, y), value, fontsize=8, color=INK)
        y += 14
    y += 10
    for col, label, dash in ((INK, "ground floor N00 (filled) and upper stories", None),
                             (BELOW, "basement NS1", "[1.5 2] 0"),
                             ((0.2, 0.55, 0.2), "lot (boundary of the plan)", "[8 3 2 3] 0"),
                             (GREY, "street centreline (OpenStreetMap)", "[6 4] 0")):
        pg.draw_line((860, y - 3), (880, y - 3), color=col, width=1.4, dashes=dash)
        pg.insert_text((886, y), label, fontsize=8)
        y += 14
    pg.draw_rect(pymupdf.Rect(860, y - 9, 880, y + 1), color=GREY, fill=(0.75, 0.75, 0.75), fill_opacity=0.5,
                 width=0.6)
    pg.insert_text((886, y), "neighbour in the model (Site shading), assumed height", fontsize=8)
    y += 14
    reach = (ctx or {}).get("reach")
    n_meas = sum(1 for b in (ctx or {}).get("buildings", []) if not b.get("height_assumed"))
    for line in (f"Neighbours: Overture Maps footprints; height measured ({n_meas}), else floors x 3.5 m,",
                 "else 3.5 m below 200 m2 / 7.0 m above; only those closer to the lot than",
                 f"{reach or 3:.1f} x their height (winter noon sun); lot centroid on the site point; flat terrain."):
        pg.insert_text((860, y + 6), line, fontsize=8, color=GREY)
        y += 12


def write(project, osm_path: Path | None = None) -> dict:
    import openstudio
    import pymupdf

    out = schema_of(project.work)
    summary = json.loads((out / "levels.json").read_text())
    if not summary.get("names"):
        raise ValueError("the compiled building.osm has no workbook names: compile the full model (bim2osm run <project> --from 5)")
    osm = openstudio.model.Model.load(openstudio.path(str(osm_path or out / "building.osm"))).get()
    levels = level_data(osm, summary["names"])
    order = [lv["name"] for lv in project.cfg["levels"] if lv["name"] in levels]
    north = osm.getBuilding().northAxis()
    folder = out / "sheets"
    folder.mkdir(exist_ok=True)
    note = ("Names and uses from the reference model (owner's choice); other types from geometry"
            if project.cfg.get("space_types", {}).get("reference") else
            "Space types and names from the approved room programme" if project.cfg.get("space_types", {}).get("why") else
            "Space types: generic proposal from geometry until uses are defined")
    pages = [("site", "Site: location, orientation and context", ("Position and street from OpenStreetMap; "
              "neighbours from Overture Maps (assumed heights)"))]
    pages += [(lv, (f"Story {levels[lv]['story']}  ·  z {levels[lv]['z']:+.2f} m  ·  floor to floor "
                   f"{levels[lv]['height']:.2f} m"), note) for lv in order[::-1]]  # top story first
    pages += [("facades", "Facades drawn from the OSM", "Openings read from the IFC" if project.cfg.get("ifc_openings")
               else "Window heights are assumptions (no elevations)"),
              ("summary", "Model summary", note)]
    book = pymupdf.open()
    paths = []
    for n, (key, line1, line2) in enumerate(pages, 1):
        doc = pymupdf.open()
        for target in (doc, book):
            pg = target.new_page(width=A3[0], height=A3[1])
            if key == "site":
                site_sheet(pg, project, osm, levels, order, north)
            elif key == "facades":
                facades_sheet(pg, osm, out, bool(project.cfg.get("ifc_openings")))
            elif key == "summary":
                summary_sheet(pg, osm, levels, order, out)
            else:
                d = levels[key]
                draw_level(pg, (30, 30, 830, A3[1] - 80), levels, order, key, north, {})
                pg.draw_line((840, 30), (840, A3[1] - 80), color=GREY, width=0.4)
                draw_table(pg, (860, 30, A3[0] - 30, A3[1] - 80), d, {s["type"]: s["color"] for s in d["spaces"]})
            _frame(pg, project, line1, line2, n, len(pages))
        name = levels[key]["story"] if key in levels else key
        path = folder / f"{n:02d}-{name}.png"
        doc[0].get_pixmap(dpi=110).save(path)
        paths.append(path)
    book.save(folder / "sheets.pdf")
    return {"pngs": paths, "pdf": folder / "sheets.pdf", "levels": order}
