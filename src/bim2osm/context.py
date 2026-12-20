"""Site context: the lot from the plan, placed on the map, and neighbouring buildings as
shading surfaces of the OSM.

- lot: the boundary strokes of `lot_width` in the base floor's PDF view (model coordinates);
- placement: the lot centroid at the site address point (`site.lat/lon`), turned by the north axis;
- neighbours: footprints of a GeoJSON (e.g. Overture Maps buildings) within `radius` m of the lot, minus
  those touching the lot (existing state) and those farther than `reach` x their height (their shadow
  does not reach the lot with the sun above ~18 deg), extruded to an assumed height by footprint area
  (`heights`: [[max_area, height], ..., [null, height]]), as Site shading surfaces (walls + convex roofs).

project.json "context": {"buildings": "inputs/context/overture-buildings.geojson", "lot_width": 2.83,
                         "radius": 50, "reach": 3.0, "heights": [[200, 3.5], [null, 7.0]]}
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math

from shapely import affinity
from shapely.geometry import LineString, MultiLineString, Point, Polygon, shape
from shapely.ops import unary_union

from bim2osm.layout import plans_of

M_PER_DEG_LAT = 110574.0


def lot_polygon(project) -> Polygon:
    """Lot boundary of the base floor's view: hull of the `lot_width` strokes (model coordinates)."""
    explicit = project.cfg.get("context", {}).get("analysis_polygon")
    if explicit:
        polygon = Polygon(explicit)
        if not polygon.is_valid or polygon.area <= 0:
            raise ValueError("context.analysis_polygon must be a valid positive-area polygon")
        return polygon
    import pymupdf

    from bim2osm.pdfplan import PT

    cfg = project.cfg
    level = cfg.get("base_floor", cfg["levels"][0]["name"])
    view = cfg["views"][level]
    A = json.loads((plans_of(project.work) / "levels.json").read_text())[level]
    dx, dy = A["frame_shift"][:2]
    k = PT * float(view["scale"])
    page = pymupdf.open(project.root / cfg["pdf"])[int(view.get("page", cfg.get("page", 0)))]
    rect = pymupdf.Rect(view["bbox_pt"])
    width = float(cfg["context"]["lot_width"])
    segs = [LineString([(a.x * k + dx, -a.y * k + dy), (b.x * k + dx, -b.y * k + dy)])
            for d in page.get_drawings() if d["rect"].intersects(rect) and abs((d.get("width") or 0) - width) < 0.05
            for _, a, b in (it for it in d["items"] if it[0] == "l")]
    return MultiLineString(segs).convex_hull


class Frame:
    """Model coordinates <-> local metres east/north of the site point (lot centroid on the site point)."""

    def __init__(self, lot: Polygon, north: float, lat: float, lon: float,
                 anchor_model_xy: tuple[float, float] | None = None):
        self.north, self.lat, self.lon = north, lat, lon
        self.kx = 111320.0 * math.cos(math.radians(lat))
        anchor = Point(anchor_model_xy) if anchor_model_xy is not None else lot.centroid
        c = affinity.rotate(anchor, -north, origin=(0, 0))
        self.cx, self.cy = c.x, c.y

    def to_local(self, g):  # model -> east/north metres (model +y is `north` deg clockwise of true north)
        return affinity.translate(affinity.rotate(g, -self.north, origin=(0, 0)), -self.cx, -self.cy)

    def to_model(self, g):
        return affinity.rotate(affinity.translate(g, self.cx, self.cy), self.north, origin=(0, 0))

    def from_lonlat(self, g):
        return affinity.affine_transform(g, [self.kx, 0, 0, M_PER_DEG_LAT, -self.lon * self.kx,
                                             -self.lat * M_PER_DEG_LAT])


def height(area: float, rules: list) -> float:
    for max_area, h in rules:
        if max_area is None or area < float(max_area):
            return float(h)
    return float(rules[-1][1])


def neighbours(project, north: float) -> dict:
    """Neighbour footprints in model coordinates with their assumed heights, the lot and the street."""
    cfg = project.cfg
    site, ccfg = cfg["site"], cfg["context"]
    source = project.root / ccfg["buildings"]
    if ccfg.get("buildings_sha256") and hashlib.sha256(source.read_bytes()).hexdigest() != ccfg["buildings_sha256"]:
        raise ValueError("context building source hash mismatch")
    lot = lot_polygon(project)
    anchor = ccfg.get("anchor_model_xy")
    fr = Frame(lot, north, float(site["lat"]), float(site["lon"]), tuple(anchor) if anchor else None)
    local_lot = fr.to_local(lot)
    # shadow reach in heights: set, or from the site latitude (winter-solstice noon sun: 90 - |lat| - 23.44 deg)
    reach = float(ccfg["reach"]) if ccfg.get("reach") not in (None, "auto") else \
        1.0 / math.tan(math.radians(max(5.0, 90.0 - abs(float(site["lat"])) - 23.44)))
    data = json.loads(source.read_text())
    kept, removed = [], 0
    for f in data["features"]:
        g = fr.from_lonlat(shape(f["geometry"]))
        for p in getattr(g, "geoms", [g]):
            if p.distance(local_lot) > float(ccfg.get("radius", 50.0)):
                continue
            if p.intersects(local_lot):
                removed += 1
                continue
            src = (f["properties"].get("sources") or [{}])[0].get("dataset", "")
            props = f["properties"]  # measured height, else floors x storey height, else the area rule
            floors = props.get("num_floors")
            h = props.get("height") or (floors * float(ccfg.get("floor_height", 3.5)) if floors else None) \
                or height(p.area, ccfg["heights"])
            if p.distance(local_lot) > reach * float(h):
                continue  # its shadow (sun >= ~18 deg) does not reach the lot
            kept.append({"footprint": fr.to_model(p.buffer(0)), "height": float(h), "area": round(p.area, 1),
                         "source": src, "height_assumed": not props.get("height"),
                         "height_from": "measured" if props.get("height") else "floors" if floors else "area rule"})
    street = None
    if site.get("street_line"):
        street = fr.to_model(fr.from_lonlat(LineString([(lon, lat) for lat, lon in site["street_line"]])))
    return {"lot": lot, "buildings": kept, "removed_in_lot": removed, "street": street, "frame": fr,
            "mirror": ccfg.get("mirror", False),  # closed boxes; one-sided building shades are written double-faced
            "simplify_m": float(ccfg.get("simplify_m", 0.25)), "max_walls": ccfg.get("max_walls"),
            "reach": round(reach, 2)}


def convex_parts(p: Polygon, tol: float = 1e-3) -> list[Polygon]:
    """Convex pieces of a polygon (EnergyPlus shades with convex casting surfaces only): constrained
    triangulation, then neighbouring triangles merged while the union stays convex."""
    import shapely

    if p.convex_hull.area - p.area < tol:
        return [p]
    parts = [t for t in shapely.constrained_delaunay_triangles(p).geoms if t.area > 1e-6]
    merged = True
    while merged:
        merged = False
        for i, j in itertools.combinations(range(len(parts)), 2):
            if parts[i].intersection(parts[j]).length < 1e-6:
                continue  # not sharing an edge
            u = unary_union([parts[i], parts[j]])
            if u.geom_type == "Polygon" and u.convex_hull.area - u.area < tol:
                parts[i] = Polygon(u.simplify(1e-6).exterior)
                parts.pop(j)
                merged = True
                break
    return parts


def add_shading(osm, ctx: dict) -> int:
    """Each neighbour as a Site shading group: walls (outward) and a flat roof, from z=0."""
    import openstudio

    # many shades on every facade: EnergyPlus's default overlap limit (15000 figures) is reached
    sc = osm.getShadowCalculation()
    sc.setMaximumFiguresInShadowOverlapCalculations(max(200000, sc.maximumFiguresInShadowOverlapCalculations()))
    one_sided = any(g.shadingSurfaceType() == "Building" and g.shadingSurfaces() for g in osm.getShadingSurfaceGroups())
    if ctx.get("mirror") is False and not one_sided:  # closed boxes cast from their outer faces: mirrored copies only
        osm.getOutputDiagnostics().addKey("DoNotMirrorDetachedShading")  # add figures; one-sided building shades need them
    site = osm.getSite()  # Site shading groups hang from OS:Site (SketchUp cannot draw them without it)
    fr = ctx.get("frame")
    if fr is not None:
        site.setLatitude(fr.lat)
        site.setLongitude(fr.lon)
    n = 0
    for i, b in enumerate(ctx["buildings"], 1):
        p = b["footprint"].simplify(float(ctx.get("simplify_m", 0.25)))  # machine-learnt outlines: no fine detail
        if len(p.exterior.coords) - 1 > int(ctx.get("max_walls", 0) or 10**6):  # still intricate: its rectangle
            p = p.minimum_rotated_rectangle
        if p.is_empty or p.area < 1.0:
            continue
        p = Polygon(p.exterior)
        if not p.exterior.is_ccw:
            p = Polygon(list(p.exterior.coords)[::-1])
        group = openstudio.model.ShadingSurfaceGroup(osm)
        group.setShadingSurfaceType("Site")
        group.setName(f"Context-{i:03d}")
        pts = list(p.exterior.coords)[:-1]
        h = b["height"]
        for j, (a, c) in enumerate(zip(pts, pts[1:] + pts[:1], strict=True)):
            wall = openstudio.Point3dVector([openstudio.Point3d(a[0], a[1], h), openstudio.Point3d(a[0], a[1], 0),
                                             openstudio.Point3d(c[0], c[1], 0), openstudio.Point3d(c[0], c[1], h)])
            s = openstudio.model.ShadingSurface(wall, osm)
            s.setShadingSurfaceGroup(group)
            s.setName(f"Context-{i:03d}_Wall_{j + 1}")
        for k, part in enumerate(convex_parts(p), 1):
            part = part if part.exterior.is_ccw else Polygon(list(part.exterior.coords)[::-1])
            roof = openstudio.Point3dVector([openstudio.Point3d(x, y, h) for x, y in list(part.exterior.coords)[:-1]])
            s = openstudio.model.ShadingSurface(roof, osm)
            s.setShadingSurfaceGroup(group)
            s.setName(f"Context-{i:03d}_Roof_{k}")
        n += 1
    return n


def summary(ctx: dict) -> dict:
    hs = [b["height"] for b in ctx["buildings"]]
    return {"lot_m2": round(ctx["lot"].area, 1), "neighbours": len(ctx["buildings"]),
            "removed_in_lot": ctx["removed_in_lot"],
            "heights": {str(h): hs.count(h) for h in sorted(set(hs))},
            "height_assumed": sum(b["height_assumed"] for b in ctx["buildings"]), "reach_heights": ctx.get("reach"),
            "union_m2": round(unary_union([b["footprint"] for b in ctx["buildings"]]).area, 1)
            if ctx["buildings"] else 0.0}


def render(ctx: dict, path) -> None:
    """Plan review of the analysis footprint and retained Overture context."""
    import pymupdf

    geometries = [ctx["lot"], *[building["footprint"] for building in ctx["buildings"]]]
    bounds = unary_union(geometries).bounds
    x0, y0, x1, y1 = bounds
    doc = pymupdf.open(); page = doc.new_page(width=1600, height=1200)
    page.draw_rect(page.rect, color=None, fill=(1, 1, 1))
    page.insert_text((35, 45), "OS:SITE CONTEXT | OVERTURE BUILDINGS", fontsize=25)
    page.insert_text((35, 72), "Grey = approved building analysis footprint; orange = retained neighbouring shading.", fontsize=11)
    area = pymupdf.Rect(55, 100, 1545, 1135)
    scale = min(area.width / (x1 - x0), area.height / (y1 - y0))
    left = area.x0 + (area.width - (x1 - x0) * scale) / 2
    bottom = area.y1 - (area.height - (y1 - y0) * scale) / 2
    point = lambda x, y: pymupdf.Point(left + (x - x0) * scale, bottom - (y - y0) * scale)
    lot = [point(x, y) for x, y in ctx["lot"].exterior.coords]
    page.draw_polyline(lot, color=(.12, .2, .28), fill=(.78, .82, .86), fill_opacity=.7, width=1.5)
    for index, building in enumerate(ctx["buildings"], 1):
        polygon = building["footprint"]
        page.draw_polyline([point(x, y) for x, y in polygon.exterior.coords], color=(.65, .25, .05),
                           fill=(.95, .58, .22), fill_opacity=.65, width=.8)
        centre = polygon.representative_point(); at = point(centre.x, centre.y)
        if polygon.area * scale * scale > 400:
            page.insert_text((at.x, at.y), f"{index} | {building['height']:.1f}m", fontsize=6)
    page.insert_text((35, 1175), f"{len(ctx['buildings'])} neighbours retained; heights absent from Overture follow project.json rules.", fontsize=10)
    page.get_pixmap(matrix=pymupdf.Matrix(1.25, 1.25), alpha=False).save(path)
    doc.close()
