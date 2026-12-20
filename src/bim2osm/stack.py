"""Building shell by complete passes (steps 1-2): floors -> families of typical floors ->
one silhouette per family (simplified: narrow bumps by opening/closing, then Visvalingam-Whyatt
within the area budget; aligned to the family below) -> one volume per floor, stacked; exposed roof
overhangs <= 2 % clipped (silhouette noise); a floor is split where the floor above is smaller
(exposed roof) and where it overhangs the floor below (below grade: ground contact; above grade:
exposed floor, split convex because it casts shadows). Dragonfly sets below-grade walls to Ground.

project.json:
  "floors": [{"name": "PISO -2", "dxf": "work/dxf/...", "height": 4.2}, ...]   bottom to top
  "base_floor": "PISO 0"                       z = 0 at this floor; others stacked by height
  "stack": {"family_iou": 0.92, "families": {"F1": ["PISO -1", ...]} (optional override),
            "simplify_width": 0.7, "align_tol": 0.5,
            "envelope_files": {"F1": "work/stack/F1-edited.dxf"} (optional, human-corrected)}
Writes <project>/work/stack/: silhouettes per floor, families.json, F*.dxf/.png (editable, layer
ENVELOPE), building.dfjson, building.osm, stack.md.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

from shapely.geometry import Polygon
from shapely.ops import unary_union

from bim2osm import engine, stable_osm
from bim2osm.extract import read_envelope, silhouette, write_envelope_dxf
from bim2osm.layout import model_name

MAX_AREA_CHANGE = 0.02  # silhouette simplification may not change the area by more than this


def iou(a: Polygon, b: Polygon) -> float:
    u = a.union(b).area
    return a.intersection(b).area / u if u else 0.0


def simplify_outline(poly: Polygon, width: float) -> tuple[Polygon, dict]:
    """Remove protrusions and notches narrower than `width` (pilasters, small recesses): a
    morphological opening then closing with radius width/2, square corners kept (mitre). Rejected
    (original kept) if the area changes by more than MAX_AREA_CHANGE."""
    if width <= 0:
        return poly, {"applied": False}
    r = width / 2
    opened = poly.buffer(-r, join_style="mitre").buffer(r, join_style="mitre")
    closed = opened.buffer(r, join_style="mitre").buffer(-r, join_style="mitre")
    if closed.geom_type != "Polygon":
        closed = max(getattr(closed, "geoms", [poly]), key=lambda g: g.area)
    closed = Polygon(closed.exterior).simplify(0.05)
    change = abs(closed.area - poly.area) / poly.area
    info = {"width_m": width, "vertices_before": len(poly.exterior.coords) - 1,
            "vertices_after": len(closed.exterior.coords) - 1,
            "area_before": round(poly.area, 2), "area_after": round(closed.area, 2),
            "area_change": round(change, 4)}
    if change > MAX_AREA_CHANGE or not closed.is_valid:
        return poly, {**info, "applied": False, "why": "area change above limit"}
    return closed, {**info, "applied": True}


def visvalingam(poly: Polygon, min_area: float, max_change: float = MAX_AREA_CHANGE) -> tuple[Polygon, int]:
    """Visvalingam-Whyatt: repeatedly drop the vertex whose triangle with its neighbours is smallest,
    while that triangle is below `min_area` (m²) and the outline area stays within `max_change`."""
    pts = list(poly.exterior.coords)[:-1]
    base = poly.area
    removed = 0

    def tri(i):
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
        return abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2

    while len(pts) > 4:
        i = min(range(len(pts)), key=tri)
        if tri(i) >= min_area:
            break
        trial = pts[:i] + pts[i + 1:]
        q = Polygon(trial)
        if not q.is_valid or abs(q.area - base) / base > max_change:
            break
        pts = trial
        removed += 1
    return Polygon(pts), removed


def convex_parts(poly: Polygon, min_area: float = 1.0) -> list[Polygon]:
    """Split a polygon into convex pieces by cutting along the extension of an edge at each reflex
    vertex (EnergyPlus wants convex shadow-casting surfaces)."""
    from shapely.geometry import LineString
    from shapely.ops import split as shp_split

    todo, done = [poly], []
    while todo:
        p = todo.pop()
        if p.area < min_area or p.convex_hull.area - p.area < 1e-3 * max(p.area, 1.0):
            done.append(p)
            continue
        cs = list(Polygon(p.exterior).exterior.coords)[:-1]
        if not Polygon(cs).exterior.is_ccw:
            cs = cs[::-1]
        piece = None
        for i in range(len(cs)):
            a, b, c = cs[i - 1], cs[i], cs[(i + 1) % len(cs)]
            if (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) < 0:  # reflex at b
                dx, dy = b[0] - a[0], b[1] - a[1]
                n = (dx * dx + dy * dy) ** 0.5
                far = 1e4
                cut = LineString([b, (b[0] + dx / n * far, b[1] + dy / n * far)])
                parts = [g for g in shp_split(p, cut).geoms if g.area > 1e-6]
                if len(parts) > 1:
                    piece = parts
                    break
        if piece is None:
            done.append(p)
        else:
            todo += piece
    return done


def _clean(poly: Polygon, tol: float = 0.02) -> Polygon:
    """Drop vertices closer than `tol` and collinear ones: unions and differences leave near-duplicates
    that EnergyPlus collapses into degenerate surfaces."""
    q = Polygon(poly.exterior).simplify(tol, preserve_topology=True)
    return q if q.is_valid and q.area > 0 else poly


def _without_holes(poly: Polygon) -> list[Polygon]:
    """A volume around a carved shaft has a hole; plates have one outer ring only. Split through each
    hole with a line parallel to the longest edge, so every piece is a simple polygon."""
    from shapely.geometry import LineString
    from shapely.ops import split as shp_split

    todo, done = [poly], []
    while todo:
        p = todo.pop()
        if not p.interiors:
            done.append(p)
            continue
        hole = Polygon(p.interiors[0])
        cs = list(p.exterior.coords)
        a, b = max(itertools.pairwise(cs), key=lambda e: (e[1][0] - e[0][0]) ** 2 + (e[1][1] - e[0][1]) ** 2)
        ux, uy = b[0] - a[0], b[1] - a[1]
        n = (ux * ux + uy * uy) ** 0.5
        ux, uy = ux / n, uy / n
        c = hole.centroid
        far = 1e4
        cut = LineString([(c.x - ux * far, c.y - uy * far), (c.x + ux * far, c.y + uy * far)])
        pieces = [g for g in shp_split(p, cut).geoms if g.area > 1e-6]
        if len(pieces) < 2:
            done.append(Polygon(p.exterior))  # could not split: keep outline (declared by caller)
            continue
        todo += pieces
    return done


def _merge_small(pieces: list, min_area: float) -> list:
    """Pieces of one floor smaller than min_area are slivers of silhouette differences: merge each
    into the neighbouring piece it shares most boundary with (keeps the floor area exact)."""
    pieces = list(pieces)
    changed = True
    while changed and len(pieces) > 1:
        changed = False
        for k, (g, top, ground) in enumerate(sorted(pieces, key=lambda p: p[0].area)):
            if g.area >= min_area:
                break
            others = [p for p in pieces if p[0] is not g]
            best = max(others, key=lambda p: p[0].boundary.intersection(g.boundary).length)
            merged = best[0].union(g).buffer(0)
            if merged.geom_type != "Polygon":
                continue
            pieces = [p for p in others if p is not best] + [(Polygon(merged.exterior), best[1], best[2])]
            changed = True
            break
    return pieces


def align_to(poly: Polygon, below: Polygon, tol: float) -> tuple[Polygon, int]:
    """Snap vertices of `poly` onto the outline of `below` when within `tol` (facades that continue
    vertically become the same line)."""
    ring = below.exterior
    moved = 0
    pts = []
    for x, y in poly.exterior.coords[:-1]:
        from shapely.geometry import Point

        p = Point(x, y)
        d = ring.distance(p)
        if 1e-6 < d <= tol:
            q = ring.interpolate(ring.project(p))
            pts.append((q.x, q.y))
            moved += 1
        else:
            pts.append((x, y))
    out = Polygon(pts).buffer(0)
    if out.geom_type != "Polygon" or abs(out.area - poly.area) / poly.area > MAX_AREA_CHANGE:
        return poly, 0
    return Polygon(out.exterior).simplify(0.01), moved


def _elevations(floors: list[dict], base: str) -> dict[str, float]:
    names = [f["name"] for f in floors]
    i0 = names.index(base)
    z = {base: 0.0}
    for i in range(i0 + 1, len(floors)):
        z[names[i]] = z[names[i - 1]] + float(floors[i - 1]["height"])
    for i in range(i0 - 1, -1, -1):
        z[names[i]] = z[names[i + 1]] - float(floors[i]["height"])
    return z


def families(sil: dict[str, Polygon], order: list[str], threshold: float,
             override: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    if override:
        return override
    fams: list[list[str]] = []
    for name in order:
        if fams and iou(sil[fams[-1][-1]], sil[name]) >= threshold:
            fams[-1].append(name)
        else:
            fams.append([name])
    return {f"F{i + 1}": members for i, members in enumerate(fams)}


def build_stack(project) -> dict:
    cfg = project.cfg
    st = cfg.get("stack", {})
    floors = cfg["floors"]
    order = [f["name"] for f in floors]
    out = project.work / "stack"
    out.mkdir(parents=True, exist_ok=True)

    sil = {}
    for f in floors:  # silhouettes per floor (cached)
        cache = out / f"silhouette-{f['name'].replace(' ', '_')}.json"
        if cache.exists():
            sil[f["name"]] = Polygon(json.loads(cache.read_text()))
        else:
            poly, _ = silhouette(project.root / f["dxf"])
            cache.write_text(json.dumps([list(c) for c in poly.exterior.coords[:-1]]))
            sil[f["name"]] = poly

    fams = families(sil, order, float(st.get("family_iou", 0.92)), st.get("families"))
    family_of = {m: fid for fid, ms in fams.items() for m in ms}
    shapes, report = {}, {}
    previous = None
    for fid, members in fams.items():  # bottom-up: each family aligned to the one below
        rep = max(members, key=lambda m: sum(iou(sil[m], sil[o]) for o in members))
        human = st.get("envelope_files", {}).get(fid)
        if human:
            poly, simp = Polygon(read_envelope(project.root / human)), {"applied": False, "human": human}
        else:
            poly, simp = simplify_outline(sil[rep], float(st.get("simplify_width", 0.7)))
            budget = MAX_AREA_CHANGE - simp.get("area_change", 0.0) if simp.get("applied") else MAX_AREA_CHANGE
            poly, dropped = visvalingam(poly, float(st.get("vw_min_area", 0.5)), max(budget, 0.0))
            simp = {**simp, "vw_vertices_removed": dropped, "vertices_final": len(poly.exterior.coords) - 1}
        moved = 0
        if previous is not None and not human:
            poly, moved = align_to(poly, previous, float(st.get("align_tol", 0.5)))
        clipped = 0.0
        if previous is not None and not human:
            over = poly.difference(previous).area
            if 0 < over <= max(2.0, MAX_AREA_CHANGE * poly.area):  # silhouette noise, not a cantilever
                inside = poly.intersection(previous)
                inside = max(getattr(inside, "geoms", [inside]), key=lambda g: g.area)
                if inside.geom_type == "Polygon":
                    poly, clipped = Polygon(inside.exterior).simplify(0.01), round(over, 2)
        shapes[fid] = poly
        previous = poly
        write_envelope_dxf(out / f"{fid}.dxf", poly)
        report[fid] = {"floors": members, "representative": rep,
                       "silhouette_ious": {m: round(iou(sil[m], sil[rep]), 3) for m in members},
                       "simplification": simp, "aligned_vertices": moved,
                       "overhang_clipped_m2": clipped,
                       "area": round(poly.area, 2), "vertices": len(poly.exterior.coords) - 1}

    compiled = compile_floors(
        [{"name": f["name"], "height": f["height"], "plates": [(f["name"], shapes[family_of[f["name"]]])]}
         for f in floors],
        cfg.get("base_floor", order[0]), out, model_name(project.root), float(cfg.get("north_axis", 0.0)),
        float(cfg.get("stack", {}).get("min_piece", 5.0)))
    z, unresolved, osm, buried = compiled["z"], compiled["unresolved"], compiled["osm"], compiled["buried"]
    summary = {"floors": {f["name"]: {"family": family_of[f["name"]], "z": round(z[f["name"]], 3),
                                      "height": f["height"], "silhouette_area": round(sil[f["name"]].area, 2)}
                          for f in floors},
               "families": report, "spaces": len(osm.getSpaces()),
               "surfaces": len(osm.getSurfaces()), "buried_roofs_set_to_ground": buried,
               "unresolved": unresolved}
    (out / "families.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    _render(out, project.root.name, sil, shapes, fams)
    return {"summary": summary, "osm": osm, "out": out}


def compile_floors(floors: list[dict], base_floor: str, out: Path, name: str, north: float = 0.0,
                   min_piece: float = 5.0) -> dict:
    """Stage C: floors bottom-up, each {"name", "height", "plates": [(label, polygon), ...],
    "vertical": [(label, polygon), ...]} -> stacked Dragonfly model -> OSM.

    A floor's footprint is the union of its plates. Each plate is split where the floor above does
    not cover it (exposed roof) and where it is not over the floor below (below grade: ground; above:
    exposed floor, convex pieces). Vertical elements are carved out of the plates as their own
    volumes, with the same polygon on every floor they cross. Roofs below grade are set to Ground."""
    z = _elevations(floors, base_floor)
    order = [f["name"] for f in floors]
    footprint = {f["name"]: unary_union([p for _, p in f["plates"]]) for f in floors}
    plates, unresolved = [], []

    def parts(geom):
        return [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon" and g.area > 1e-6]

    for i, f in enumerate(floors):
        fname = f["name"]
        above = footprint[order[i + 1]] if i + 1 < len(order) else None
        below = footprint[order[i - 1]] if i > 0 else None
        units = []  # vertical elements are carved first: they keep one polygon on every floor
        for label, poly in f["plates"]:
            rest = poly
            for vlabel, v in f.get("vertical", []):
                inside = rest.intersection(v)
                if inside.area > 0.5:
                    units += [(vlabel, h) for h in parts(inside)]
                    rest = rest.difference(v)
            units += [(label, h) for h in parts(rest)]
        units = [(label, h) for label, poly in units for h in _without_holes(poly)]
        used: set[str] = set()
        for label, poly in units:
            pieces = [(poly, above is None, i == 0)]  # (polygon, top_exposed, ground_contact)
            if above is not None and not above.contains(poly.buffer(-0.01)):
                pieces = [(g, False, i == 0) for g in parts(poly.intersection(above))] + \
                         [(g, True, i == 0) for g in parts(poly.difference(above))]
            if below is not None and poly.difference(below).area > 1.0:
                split = []
                for g, top, _ in pieces:
                    split += [(h, top, False) for h in parts(g.intersection(below))]
                    for h in parts(g.difference(below)):
                        if z[fname] < 0:
                            split.append((h, top, True))
                        else:
                            split += [(c, top, False) for c in convex_parts(h)]
                pieces = split
                unresolved.append({"what": f"{label}: {poly.difference(below).area:.1f} m² not over the "
                                           "floor below", "why": "ground if below grade, else exposed floor"})
            pieces = _merge_small(pieces, min_piece)
            for j, (g, exposed, ground) in enumerate(pieces):
                base = label.replace(" ", "_") + (f"_{j + 1}" if len(pieces) > 1 else "")
                pname, n = base, 1
                while pname in used:  # identifiers must be unique (Dragonfly matches by them)
                    n += 1
                    pname = f"{base}_{n}"
                used.add(pname)
                g = _clean(g)
                plates.append(engine.Plate(
                    name=pname, polygon=[(round(x, 4), round(y, 4)) for x, y in g.exterior.coords[:-1]],
                    floor_z=z[fname], floor_to_floor=float(f["height"]),
                    ground_contact=ground, top_exposed=exposed))
    model = engine.to_dragonfly(plates, name=name)
    model.user_data = {"north_axis": north, "route": "stack"}
    out.mkdir(parents=True, exist_ok=True)
    (out / "building.dfjson").write_text(json.dumps(model.to_dict()))
    osm = engine.to_openstudio(model, north_axis=north)
    buried = 0
    for surf in osm.getSurfaces():  # a roof below grade is in contact with the ground, not outdoors
        if surf.surfaceType() == "RoofCeiling" and surf.outsideBoundaryCondition() == "Outdoors":
            zmax = max(v.z() for v in surf.space().get().transformation() * surf.vertices())
            if zmax <= 1e-6:
                surf.setOutsideBoundaryCondition("Ground")
                buried += 1
    stable_osm.save(osm, out / "building.osm")
    return {"z": z, "unresolved": unresolved, "osm": osm, "buried": buried, "model": model}


def _render(out: Path, name: str, sil: dict, shapes: dict, fams: dict) -> None:
    from bim2osm.review import _svg, render_png

    for fid, members in fams.items():
        hints = [(sil[m], m) for m in members]
        title = f"{name} {fid}: {', '.join(members)} - grey dashed = floor silhouettes, green = family envelope"
        bounds = unary_union([shapes[fid], *[sil[m] for m in members]]).buffer(4).bounds
        svg = out / f"{fid}.svg"
        svg.write_text(_svg([list(s.exterior.coords) for s, _ in hints], [], [(shapes[fid], fid)], title,
                            bounds, width=1800))
        render_png(svg)
