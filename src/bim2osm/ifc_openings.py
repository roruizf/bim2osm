"""Exterior wall and roof openings read from a registered IFC.

All project-specific selectors and coordinate registration live in ``project.json``.  Wall
fillings are projected onto every compatible exterior OSM wall segment (an opening can be split
at a thermal-space boundary).  Roof fillings must fit wholly inside one exterior roof surface;
ambiguous or unsupported objects are reported instead of being guessed.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from pathlib import Path

import numpy as np
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box

from bim2osm.layout import plans_of
from bim2osm.stable_osm import by_name


def _matches(name: str, patterns: list[str]) -> bool:
    return any(re.search(pattern, name, re.IGNORECASE) for pattern in patterns)


GLASS = re.compile(r"(lasi|glass|glas\b|glazing|verre|vidrio|vetro)", re.IGNORECASE)


def glass_material(element) -> str | None:
    """The first material of the element (or of its type) that is glass (Finnish 'Lasi', 'Lasilevyt', English,
    Swedish, French, Spanish, Italian), else None. A door whose leaf is glass is a GlassDoor in OpenStudio
    (2026-11-20: the IFC types said so; the doors had been modelled opaque)."""
    import ifcopenshell.util.element as ue

    try:
        mats = ue.get_materials(element) or []
    except Exception:  # noqa: BLE001  # pragma: no cover - unusual material sets
        return None
    return next((m.Name for m in mats if m.Name and GLASS.search(m.Name)), None)


def _world(surface) -> list[tuple[float, float, float]]:
    space = surface.space() if hasattr(surface, "space") else surface.surface().get().space()
    transform = space.get().transformation()
    return [(v.x(), v.y(), v.z()) for v in transform * surface.vertices()]


def extract(project) -> list[dict]:
    """Extract configured IFC fillings in the already-approved local coordinate frame."""
    import ifcopenshell
    import ifcopenshell.geom
    import ifcopenshell.util.element as ue

    cfg = project.cfg["ifc_openings"]
    basis, origin, datum, source, sha = registration(project, cfg)  # explicit, or the ifcplan frame
    if sha and hashlib.sha256(source.read_bytes()).hexdigest() != sha:
        raise ValueError("IFC opening source hash mismatch")
    model = ifcopenshell.open(source)
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    records: list[dict] = []
    for rule in cfg["rules"]:
        for element in model.by_type(rule["ifc_class"]):
            name = element.Name or ""
            if not _matches(name, rule["include_regex"]):
                continue
            # external_only: only elements the IFC flags as external (Pset_*Common.IsExternal)
            if rule.get("external_only") and not any(v.get("IsExternal") is True for v in ue.get_psets(element).values()):
                continue
            itype = ue.get_type(element)
            origin_of = {"ifc_class": element.is_a(), "ifc_type": (itype.Name if itype else "") or "",
                         "source_file": source.name}
            geometry_element = element
            # the panels of a curtain wall, with or without a shape of its own: an exclusion by panel takes the record
            panels = sorted((o for rel in getattr(element, "IsDecomposedBy", None) or [] for o in rel.RelatedObjects
                             if o.is_a("IfcPlate")), key=lambda o: o.id())
            # The related void is a cleaner aperture than door hardware, dock levellers, or frames.
            if rule["host"] == "wall" and getattr(element, "FillsVoids", None):
                geometry_element = element.FillsVoids[0].RelatingOpeningElement
            try:
                parts = [geometry_element]
                if not geometry_element.Representation and getattr(geometry_element, "IsDecomposedBy", None):
                    # a curtain wall has no shape of its own: its panels (IfcPlate) are the glazing
                    parts = [o for rel in geometry_element.IsDecomposedBy for o in rel.RelatedObjects if o.is_a("IfcPlate")]
                    geometry_element = element  # source label below
                    if not parts:
                        raise ValueError("no IfcPlate panels in the decomposition")
                vertices = np.vstack([np.asarray(ifcopenshell.geom.create_shape(settings, q).geometry.verts).reshape(-1, 3)
                                      for q in parts])
            except Exception as exc:  # noqa: BLE001  # pragma: no cover - IFC kernel errors vary
                records.append({"ifc_id": element.id(), "ifc_guid": element.GlobalId,
                                "name": name, "host": rule["host"], "status": "unresolved",
                                "why": f"IFC geometry failure: {exc}"})
                continue
            xy = vertices[:, :2] @ basis - origin
            xmin, ymin = xy.min(axis=0); xmax, ymax = xy.max(axis=0)
            kind, why = rule["subsurface_type"], ""
            if kind == "Door" and rule.get("glass_from_material", True) and (g := glass_material(element)):
                kind, why = "GlassDoor", f"glass door from its IFC material '{g}'"
            records.append({
                "ifc_id": element.id(), "ifc_guid": element.GlobalId, "name": name, "why": why, **origin_of,
                "ifc_parts": [q.GlobalId for q in parts if q.is_a("IfcPlate") and q is not element],
                "ifc_panels": [q.GlobalId for q in panels], "ifc_panel_names": [q.Name or "" for q in panels],
                "host": rule["host"], "subsurface_type": kind,
                "bounds_xy_m": [float(xmin), float(ymin), float(xmax), float(ymax)],
                "z_min_m": float(vertices[:, 2].min() - datum),
                "z_max_m": float(vertices[:, 2].max() - datum),
                "source_geometry": "related IfcOpeningElement" if geometry_element is not element
                                   else (f"{len(parts)} IfcPlate panels" if parts[0] is not element else rule["ifc_class"]),
                "status": "extracted",
            })
    return records


def upper_left_first(points, normal) -> list[tuple[float, float, float]]:
    """A planar ring made counterclockwise seen from outside (``normal``: its outward normal) and turned to start at its
    upper-left corner seen from outside, as EnergyPlus reads subsurfaces (GlobalGeometryRules UpperLeftCorner, then
    counterclockwise: for a rectangle the second vertex goes down). Given another first vertex EnergyPlus computes their
    shading wrong without a warning (2026-11-26: the west windows of one building lost 11.7 % to shading instead of
    28.8 %). The upper-left corner is the vertex nearest the upper-left corner of the ring's bounding box in its own plane
    seen from outside (the corner itself for a rectangle; for a trapezoid with a rising top edge, the vertex nearest it).
    A horizontal ring (a skylight) has no up: only made counterclockwise, its first vertex kept."""
    pts = [tuple(float(c) for c in p) for p in points]
    n = np.asarray([float(c) for c in normal])
    if len(pts) < 3:
        return pts
    a = np.asarray(pts)
    q = np.roll(a, -1, axis=0)
    newell = np.array([((a[:, 1] - q[:, 1]) * (a[:, 2] + q[:, 2])).sum(), ((a[:, 2] - q[:, 2]) * (a[:, 0] + q[:, 0])).sum(),
                       ((a[:, 0] - q[:, 0]) * (a[:, 1] + q[:, 1])).sum()])
    if newell @ n < 0:  # clockwise seen from outside: the same ring the other way round, its first vertex kept
        pts = pts[:1] + pts[1:][::-1]
    if abs(n[2]) > 0.9:
        return pts
    right = np.array([-n[1], n[0], 0.0])
    right /= np.linalg.norm(right)
    up = np.cross(n, right)  # in the plane, pointing up (z up for a wall; along the slope for a tilted ring)
    up /= np.linalg.norm(up)
    if up[2] < 0:
        up = -up
    uv = [(np.asarray(p) @ right, np.asarray(p) @ up) for p in pts]
    corner = (min(x for x, _ in uv), max(y for _, y in uv))
    i0 = min(range(len(pts)), key=lambda i: ((uv[i][0] - corner[0]) ** 2 + (uv[i][1] - corner[1]) ** 2, i))
    return pts[i0:] + pts[:i0]


def subsurface_ring(host, points):
    """The ring of a new subsurface of ``host`` from points in the building frame: in the host space's own frame, made
    counterclockwise seen from outside and started at its upper-left corner (``upper_left_first``) against the host's
    normal in that same frame (a rotated space gives the same corner)."""
    import openstudio

    t = host.space().get().transformation().inverse() if host.space().is_initialized() else openstudio.Transformation()
    local = [t * openstudio.Point3d(*map(float, p)) for p in points]
    n = host.outwardNormal()
    ring = upper_left_first([(v.x(), v.y(), v.z()) for v in local], (n.x(), n.y(), n.z()))
    return openstudio.Point3dVector([openstudio.Point3d(*p) for p in ring])


def _set_parent_vertices(osm, host, points: list[tuple[float, float, float]], kind: str, name: str):
    import openstudio

    sub = openstudio.model.SubSurface(subsurface_ring(host, points), osm)  # EnergyPlus UpperLeftCorner, counterclockwise
    sub.setName(name)
    sub.setSurface(host)
    sub.setSubSurfaceType(kind)
    return sub


def _wall_segments(osm, bc: str = "Outdoors") -> list[dict]:
    result = []
    for surface in by_name(osm.getSurfaces()):
        if surface.surfaceType() != "Wall" or surface.outsideBoundaryCondition() != bc:
            continue
        points = _world(surface)
        xy = sorted({(round(x, 7), round(y, 7)) for x, y, _ in points})
        if len(xy) != 2:
            continue
        a, b = np.asarray(xy[0]), np.asarray(xy[1]); length = float(np.linalg.norm(b - a))
        if length <= 0:
            continue
        result.append({"surface": surface, "a": a, "b": b, "u": (b - a) / length,
                       "length": length, "z0": min(p[2] for p in points),
                       "z1": max(p[2] for p in points)})
    return result


def _add_wall(osm, record: dict, walls: list[dict], cfg: dict, taken: dict | None = None, along_x: bool | None = None) -> list[str]:
    """The opening on the exterior wall it lies on. Its direction is the longer side of its plan box; a deep box
    (a frame or a sill deeper than the glass is wide, both sides > 0.3 m) is tried the other way too."""
    xmin, ymin, xmax, ymax = record["bounds_xy_m"]
    if along_x is None:
        first = xmax - xmin >= ymax - ymin
        names = _add_wall(osm, record, walls, cfg, taken, first)
        if not names and min(xmax - xmin, ymax - ymin) > 0.3:
            names = _add_wall(osm, record, walls, cfg, taken, not first)
        return names
    if along_x:
        source_a, source_b = np.array([xmin, (ymin + ymax) / 2]), np.array([xmax, (ymin + ymax) / 2])
    else:
        source_a, source_b = np.array([(xmin + xmax) / 2, ymin]), np.array([(xmin + xmax) / 2, ymax])
    source_u = (source_b - source_a) / np.linalg.norm(source_b - source_a)
    centre = (source_a + source_b) / 2
    tolerance = float(cfg.get("wall_plane_tolerance_m", 0.6))
    margin = float(cfg.get("edge_margin_m", 0.02))
    minimum = float(cfg.get("minimum_width_m", 0.25))
    names = []
    for wall in walls:
        if abs(float(np.dot(source_u, wall["u"]))) < 0.98:
            continue
        line = LineString([wall["a"], wall["b"]])
        if line.distance(Point(centre)) > tolerance:
            continue
        q0, q1 = sorted((float(np.dot(source_a - wall["a"], wall["u"])),
                         float(np.dot(source_b - wall["a"], wall["u"]))))
        lo, hi = max(q0, margin), min(q1, wall["length"] - margin)
        if hi - lo < minimum:
            continue
        zr = min(record["z_max_m"], wall["z1"]) - max(record["z_min_m"], wall["z0"])
        door = "Door" in record["subsurface_type"]
        if door and zr < 0.5 * (record["z_max_m"] - record["z_min_m"]):
            continue  # mostly on another storey's wall (or beside a lower plate): not this host
        if not door and zr < float(cfg.get("minimum_height_m", 0.25)):
            continue  # a window across two storeys gets a piece on each storey's wall (2026-11-19)
        z0 = max(record["z_min_m"], wall["z0"] + margin)  # a door too keeps the margin above the floor line (G1 counts)
        z1 = min(record["z_max_m"], wall["z1"] - margin)
        if z1 - z0 < float(cfg.get("minimum_height_m", 0.25)):
            continue
        key = wall["surface"].handle()
        spans = [(lo, hi)]
        if not door and taken:  # a door set in a glazed wall: the glazing goes around it
            for d0, d1, dz0, dz1 in taken.get(key, []):
                if min(z1, dz1) - max(z0, dz0) <= 0:
                    continue
                spans = [piece for s0, s1 in spans
                         for piece in ((s0, min(s1, d0 - margin)), (max(s0, d1 + margin), s1)) if piece[1] - piece[0] >= minimum]
        for s0, s1 in spans:
            a = wall["a"] + wall["u"] * s0; b = wall["a"] + wall["u"] * s1
            name = f"IFC-{record['ifc_id']}-{len(names) + 1}"
            sub = _set_parent_vertices(osm, wall["surface"], [(a[0], a[1], z1), (a[0], a[1], z0),
                                                              (b[0], b[1], z0), (b[0], b[1], z1)],
                                       record["subsurface_type"], name)
            names.append(sub.nameString())  # OpenStudio numbers a repeated name (one element under two rules)
            if door and taken is not None:
                taken.setdefault(key, []).append((s0, s1, z0, z1))
    return names


def _add_roof(osm, record: dict, cfg: dict) -> list[str]:
    source = box(*record["bounds_xy_m"])
    margin = float(cfg.get("roof_edge_margin_m", 0.02))
    candidates = []
    for surface in by_name(osm.getSurfaces()):
        if surface.surfaceType() != "RoofCeiling" or surface.outsideBoundaryCondition() != "Outdoors":
            continue
        points = _world(surface); polygon = Polygon([(x, y) for x, y, _ in points]).buffer(0)
        overlap = polygon.intersection(source).area / source.area
        if overlap > 0:
            candidates.append((overlap, surface, polygon, points))
    if not candidates:
        return []
    overlap, host, polygon, points = max(candidates, key=lambda item: item[0])
    required = float(cfg.get("roof_min_host_overlap", 0.995))
    if overlap >= required and polygon.buffer(-margin).covers(source):
        z = sum(point[2] for point in points) / len(points)
        coords = list(source.exterior.coords)[:-1]
        name = f"IFC-{record['ifc_id']}-1"
        sub = _set_parent_vertices(osm, host, [(x, y, z) for x, y in coords], record["subsurface_type"], name)
        return [sub.nameString()]
    covered = sum(item[2].intersection(source).area for item in candidates) / source.area
    if covered < required:
        return []
    names = []
    for _, host, polygon, points in candidates:
        piece = polygon.intersection(source).buffer(-margin, join_style="mitre")
        for part in getattr(piece, "geoms", [piece]):
            if part.geom_type != "Polygon" or part.area < float(cfg.get("minimum_roof_area_m2", 0.05)):
                continue
            z = sum(point[2] for point in points) / len(points)
            name = f"IFC-{record['ifc_id']}-{len(names) + 1}"
            sub = _set_parent_vertices(osm, host, [(x, y, z) for x, y in list(part.exterior.coords)[:-1]],
                                       record["subsurface_type"], name)
            names.append(sub.nameString())
    return names


def expose_below_grade(osm, records: list[dict], cfg: dict, taken: dict | None = None) -> list[str]:
    """A storey below grade with openings (a sunken entrance): the ground walls that host an unresolved wall opening
    become exposed (Outdoors) and receive it; every other ground wall stays against the ground. Returns the names of
    the walls made exposed."""
    ground = [w for w in _wall_segments(osm, "Ground") if w["z1"] <= 0.01]
    for w in ground:
        w["surface"].setOutsideBoundaryCondition("Outdoors")
    for record in records:
        if record["status"] != "unresolved" or record.get("host") != "wall" or not record.get("bounds_xy_m"):
            continue  # (an IFC element without geometry stays unresolved with its own reason)
        names = _add_wall(osm, record, ground, cfg, taken if taken is not None else {})
        if names:
            record.update(osm_subsurfaces=names, status="compiled", why="below grade: its wall made exposed (exposed_below_grade)")
    exposed = []
    for w in ground:
        if len(w["surface"].subSurfaces()):
            exposed.append(w["surface"].nameString())
        else:
            w["surface"].setOutsideBoundaryCondition("Ground")
    return exposed


METHODS = ("inventory", "rules")


def method(cfg: dict) -> str:
    """``ifc_openings.method``: "inventory" (the default since 2026-11-25: every opening of the IFC measured on the
    exterior surface it lies on, envelope_check.place) or "rules" (the configured rules, ``apply``)."""
    m = (cfg or {}).get("method", "inventory")
    if m not in METHODS:
        raise ValueError(f"ifc_openings.method {m!r}: use one of {', '.join(METHODS)}")
    return m


def place_openings(project, osm, out: Path) -> dict:
    """The openings of the IFC on the OSM by the configured method (see ``method``)."""
    if method(project.cfg["ifc_openings"]) == "rules":
        return apply(project, osm, out)
    from bim2osm.envelope_check import place

    return place(project, osm, out)


def apply(project, osm, out: Path) -> dict:
    """Add every unambiguous configured opening and write source-to-host evidence (``method: "rules"``)."""
    cfg = project.cfg["ifc_openings"]
    records = extract(project)
    over = {o["ifc_guid"]: o for o in cfg.get("overrides", [])}  # the modeller's corrections, by IFC GUID
    from bim2osm.envelope_check import exclusion

    left_out = exclusion(cfg)  # the rule audit G9 uses (envelope_check.excluded)
    for record in records:
        o = over.get(record.get("ifc_guid"))
        if o:
            record["subsurface_type"] = o.get("subsurface_type", record["subsurface_type"])
            record["override"] = o.get("why", "modeller")
        why = left_out([record.get("ifc_guid", ""), *record.get("ifc_panels", [])],
                       [record.get("name", ""), *record.get("ifc_panel_names", [])])
        if why and record["status"] == "extracted":
            record.update(status="excluded", why=why)
    walls = _wall_segments(osm)
    taken: dict = {}  # doors first: the glazing around them is cut out
    for record in sorted(records, key=lambda r: "Door" not in r.get("subsurface_type", "")):
        if record["status"] != "extracted":
            continue
        names = (_add_wall(osm, record, walls, cfg, taken) if record["host"] == "wall"
                 else _add_roof(osm, record, cfg))
        record["osm_subsurfaces"] = names
        record["status"] = "compiled" if names else "unresolved"
        if not names:
            record["why"] = "no unique compatible exterior host surface in the simplified OSM"
    exposed = expose_below_grade(osm, records, cfg, taken) if cfg.get("exposed_below_grade") else []
    compiled = [record for record in records if record["status"] == "compiled"]
    unresolved = [record for record in records if record["status"] not in ("compiled", "excluded")]
    result = {
        "exposed_below_grade_walls": exposed,
        "source": cfg.get("source", "ifcplan IFC"), "source_sha256": cfg.get("source_sha256", "ifcplan.json"),
        "registration": cfg.get("registration", {}).get("why", "frame of bim2osm ifcplan (99-work/02-plans/ifcplan/ifcplan.json)"),
        "source_objects": len(records), "compiled_source_objects": len(compiled),
        "compiled_subsurfaces": sum(len(record["osm_subsurfaces"]) for record in compiled),
        "unresolved_source_objects": len(unresolved),
        "excluded_source_objects": sum(record["status"] == "excluded" for record in records),
        "by_type": {kind: sum(len(record.get("osm_subsurfaces", [])) for record in compiled
                              if record["subsurface_type"] == kind)
                    for kind in sorted({record.get("subsurface_type", "") for record in records}) if kind},
        "records": records,
    }
    (out / "openings-source.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    columns = ["ifc_id", "ifc_guid", "host", "subsurface_type", "status", "osm_subsurfaces",
               "bounds_xy_m", "z_min_m", "z_max_m", "source_geometry", "why", "name", "override"]
    with (out / "openings-source.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for record in records:
            writer.writerow({**record,
                             "osm_subsurfaces": ";".join(record.get("osm_subsurfaces", [])),
                             "bounds_xy_m": json.dumps(record.get("bounds_xy_m"))})
    return result


def render_plan(osm, path: Path, report: dict | None = None) -> Path:
    """Before/after roof plan plus wall-opening positions, read back from the OSM."""
    import pymupdf
    from shapely.ops import unary_union

    roofs = []; skylights = []; wall_openings = []
    for surface in osm.getSurfaces():
        if surface.outsideBoundaryCondition() != "Outdoors":
            continue
        points = _world(surface)
        if surface.surfaceType() == "RoofCeiling":
            roofs.append(Polygon([(x, y) for x, y, _ in points]))
        for sub in surface.subSurfaces():
            xy = [(x, y) for x, y, _ in _world(sub)]
            if sub.subSurfaceType() == "Skylight":
                skylights.append(Polygon(xy))
            else:
                wall_openings.append(LineString(xy))
    bounds = unary_union(roofs).bounds
    x0, y0, x1, y1 = bounds
    doc = pymupdf.open(); page = doc.new_page(width=1800, height=900)
    page.draw_rect(page.rect, color=None, fill=(1, 1, 1))
    page.insert_text((35, 42), "OSM OPENINGS BEFORE / AFTER", fontsize=24)
    for panel, after in enumerate((False, True)):
        left = 35 + panel * 880
        k = min(820 / (x1 - x0), 730 / (y1 - y0))
        ox, oy = left + 20 - x0 * k, 820 + y0 * k
        def point(x, y, ox=ox, oy=oy, k=k):
            return pymupdf.Point(ox + x * k, oy - y * k)
        for polygon in roofs:
            points = [point(x, y) for x, y in polygon.exterior.coords]
            page.draw_polyline(points, color=(0.45, 0.45, 0.45), width=0.45)
        if after:
            for polygon in skylights:
                points = [point(x, y) for x, y in polygon.exterior.coords]
                page.draw_polyline(points, color=(0.1, 0.4, 0.8), fill=(0.3, 0.65, 1.0), width=0.7)
            for line in wall_openings:
                coords = list(line.coords)
                page.draw_line(point(*coords[0]), point(*coords[-1]), color=(0.95, 0.35, 0.05), width=2.2)
            records = [record for record in (report or {}).get("records", []) if record.get("bounds_xy_m")]
            for record in (r for r in records if r["status"] == "excluded"):  # left out by the modeller: not an error
                xmin, ymin, xmax, ymax = record["bounds_xy_m"]
                centre = point((xmin + xmax) / 2, (ymin + ymax) / 2)
                page.draw_circle(centre, 3, color=(0.55, 0.55, 0.55), width=1.0)
                page.insert_text((centre.x + 5, centre.y - 2), str(record["ifc_id"]), fontsize=5, color=(0.5, 0.5, 0.5))
            unresolved = [record for record in records if record["status"] not in ("compiled", "excluded")]
            for record in unresolved:
                xmin, ymin, xmax, ymax = record["bounds_xy_m"]
                centre = point((xmin + xmax) / 2, (ymin + ymax) / 2)
                page.draw_line((centre.x - 4, centre.y - 4), (centre.x + 4, centre.y + 4),
                               color=(0.8, 0.0, 0.0), width=1.2)
                page.draw_line((centre.x - 4, centre.y + 4), (centre.x + 4, centre.y - 4),
                               color=(0.8, 0.0, 0.0), width=1.2)
                page.insert_text((centre.x + 5, centre.y - 2), str(record["ifc_id"]), fontsize=5,
                                 color=(0.65, 0.0, 0.0))
        label = ("BEFORE | no subsurfaces" if not after else
                 f"AFTER | {len(skylights)} roof + {len(wall_openings)} wall; "
                 f"{(report or {}).get('unresolved_source_objects', 0)} unresolved, "
                 f"{(report or {}).get('excluded_source_objects', 0)} excluded")
        page.insert_text((left + 20, 78), label, fontsize=15)
    page.insert_text((35, 880), "Blue = skylight; orange = wall opening; red X = unresolved IFC object; grey circle = excluded by the modeller. "
                     "Geometry read back from building.osm.", fontsize=11)
    page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False).save(path)
    doc.close()
    return path


# ---------------------------------------------------------------- registration and building shading (F2.3)

def registration(project, cfg: dict) -> tuple[np.ndarray, np.ndarray, float, Path, str]:
    """IFC world -> model frame. Explicit `registration` in the config wins; otherwise it is the frame of
    `bim2osm ifcplan` (work/A/ifcplan/ifcplan.json: rotation, frame origin) with z 0 at the base floor."""
    import math

    meta_f = plans_of(project.work) / "ifcplan" / "ifcplan.json"
    meta = json.loads(meta_f.read_text()) if meta_f.exists() else {}
    source = project.root / (cfg.get("source") or meta["ifc"])
    sha = cfg.get("source_sha256") or meta.get("ifc_sha256", "")
    reg = cfg.get("registration")
    if reg:
        return (np.asarray(reg["basis_world_columns"], dtype=float), np.asarray(reg["origin_in_basis_m"], dtype=float),
                float(reg["z_datum_world_m"]), source, sha)
    t = math.radians(float(meta["rotation_deg"]))
    basis = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    base = project.cfg.get("base_floor", project.cfg["levels"][0]["name"])
    return basis, np.asarray(meta["frame_origin_world"], dtype=float), float(meta["levels"][base]["z"]), source, sha


def _external(element) -> bool:
    import ifcopenshell.util.element as ue

    return any(v.get("IsExternal") is True for v in ue.get_psets(element).values())


def shading(project, centre: tuple[float, float] = (0.0, 0.0)) -> list[dict]:
    """Building shading read from the IFC (`ifc_shading` rules), in the model frame:
    kind "horizontal": the plan silhouette of the element (a volume in the IFC: a canopy slab, a blade on its
    brackets) at the height of its top, as one or more convex shading surfaces;
    kind "tree": its crown as one panel that faces `centre` (the base floor outline's, model frame) or the rule's
    `towards_xy`;
    kind "screen": an element made of members (slats, louvres, a curtain wall without glazing) as one rectangle
    in its own plane, with a transmittance = the open share of that rectangle seen square-on (measured from the
    members' projections). Returns records [{name, kind, polygons: [[(x, y, z)...]], transmittance}]."""
    import ifcopenshell
    import ifcopenshell.geom
    import ifcopenshell.util.element
    from shapely.ops import unary_union

    from bim2osm.context import convex_parts
    from bim2osm.prepare import declined, without_declined

    cfg = project.cfg["ifc_shading"]
    basis, origin, datum, source, sha = registration(project, cfg)
    if sha and hashlib.sha256(source.read_bytes()).hexdigest() != sha:
        raise ValueError("IFC shading source hash mismatch")
    models = {None: ifcopenshell.open(source)}
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    dec = declined(project.cfg)  # left out by the modeller: final over every rule, an old config's too
    out = []
    for rule in without_declined(cfg["rules"], dec):
        src = rule.get("ifc")  # another IFC of the project in the same coordinates (e.g. the terrain / site model)
        if src not in models:
            path = project.root / src
            if rule.get("ifc_sha256") and hashlib.sha256(path.read_bytes()).hexdigest() != rule["ifc_sha256"]:
                raise ValueError(f"IFC shading source hash mismatch: {src}")
            models[src] = ifcopenshell.open(path)
        model = models[src]
        items = []  # (element, its meshes in the model frame)
        origin_of: dict[int, dict] = {}  # element id -> what the IFC says it is (bim2osm.ifc_map)
        for el in model.by_type(rule["ifc_class"]):
            t = ifcopenshell.util.element.get_type(el)
            label = f"{el.Name or ''} | {(t.Name if t else '') or ''}"
            if not _matches(label, rule.get("include_regex", [".*"])):
                continue
            if rule.get("exclude_regex") and _matches(label, rule["exclude_regex"]):
                continue
            if "ifc_guid" in rule and rule["ifc_guid"] is not None and \
                    el.GlobalId not in (rule["ifc_guid"] if isinstance(rule["ifc_guid"], list) else [rule["ifc_guid"]]):
                continue  # a rule by GUID (the F2.3 proposal, bim2osm.prepare); an empty list matches nothing
            if el.GlobalId in dec:
                continue  # declined by the modeller (ifc_shading.declined), even inside a rule by type or name
            if rule.get("external_only") and not _external(el):
                continue
            parts = [el] if el.Representation else [o for r in getattr(el, "IsDecomposedBy", []) for o in r.RelatedObjects]
            origin_of[el.id()] = {"ifc_id": el.id(), "ifc_guid": el.GlobalId, "ifc_class": el.is_a(), "ifc_name": el.Name or "",
                                  "ifc_type": (t.Name if t else "") or "", "source_file": (project.root / src).name if src else source.name,
                                  "parts": [p.GlobalId for p in parts if p is not el]}
            if rule.get("without_glazing") and any(p.is_a("IfcPlate") for p in parts):
                continue  # glazed: an opening (ifc_openings), not a screen
            if rule.get("without_glazing") and len(parts) < int(rule.get("min_members", 3)):
                continue  # a couple of loose mullions (a curtain wall left without panels) is not a screen (2026-11-20)
            meshes = []
            for p in parts:
                try:
                    sh = ifcopenshell.geom.create_shape(settings, p)
                except Exception:  # noqa: BLE001, S112  # pragma: no cover - a part without geometry is skipped
                    continue
                v = np.asarray(sh.geometry.verts).reshape(-1, 3)
                xy = v[:, :2] @ basis - origin
                meshes.append((np.column_stack([xy, v[:, 2] - datum]), np.asarray(sh.geometry.faces).reshape(-1, 3)))
            if meshes:
                items.append((el, meshes))
        if rule.get("group"):  # members of one device (slats, pergola beams): one element per cluster
            items = _clusters(items, float(rule.get("group_gap_m", 0.3)))
        for el, meshes in items:
            allv = np.vstack([m[0] for m in meshes])
            source_els = {"elements": [origin_of[e.id()] for e in getattr(el, "els", [el])]}
            if rule["kind"] == "top":  # the upward faces at any slope (a pitched roof, an inclined canopy)
                out.append({**source_els, "name": el.Name, "ifc_id": el.id(), "kind": "top", "transmittance": 0.0,
                            "polygons": top_faces(meshes, float(rule.get("min_area_m2", 0.05)))})
                continue
            if rule["kind"] == "horizontal" and rule.get("panel"):  # a pergola: one plate, τ = open share from above
                from shapely.geometry import MultiPoint

                ztop = float(allv[:, 2].max())
                solid = unary_union([Polygon(m[0][f][:, :2]).buffer(0) for m in meshes for f in m[1]
                                     if Polygon(m[0][f][:, :2]).area > 1e-8])
                rect = MultiPoint([tuple(p) for p in allv[:, :2]]).minimum_rotated_rectangle
                tau = round(max(0.0, 1 - solid.intersection(rect).area / rect.area), 3)
                out.append({**source_els, "name": el.Name, "ifc_id": el.id(), "kind": "horizontal", "transmittance": tau,
                            "polygons": [[(x, y, ztop) for x, y in list(rect.exterior.coords)[:-1]]]})
                continue
            if rule["kind"] == "tree":  # its crown as one vertical panel facing the building, partly transparent
                (x0, y0, z0), (x1, y1, z1) = allv.min(axis=0), allv.max(axis=0)
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                bx, by = rule.get("towards_xy") or centre
                d = np.array([bx - cx, by - cy]); d = d / (np.linalg.norm(d) or 1.0)
                w = max(x1 - x0, y1 - y0) / 2
                zb = z0 + float(rule.get("trunk_share", 0.35)) * (z1 - z0)
                a, b = (cx - d[1] * w, cy + d[0] * w), (cx + d[1] * w, cy - d[0] * w)
                out.append({**source_els, "name": el.Name, "ifc_id": el.id(), "kind": "tree", "transmittance": float(rule.get("transmittance", 0.5)),
                            "polygons": [[(a[0], a[1], z1), (a[0], a[1], zb), (b[0], b[1], zb), (b[0], b[1], z1)]]})
                continue
            if rule["kind"] == "horizontal":
                polys = horizontal_rings(meshes)
                out.append({**source_els, "name": el.Name, "ifc_id": el.id(), "kind": "horizontal", "polygons": polys, "transmittance": 0.0})
            else:
                span = allv.max(axis=0) - allv.min(axis=0)
                ax = 0 if span[0] < span[1] else 1  # the thin plan direction is the screen's normal
                c = float(allv[:, ax].mean())
                u = 1 - ax
                u0, u1, z0, z1 = allv[:, u].min(), allv[:, u].max(), allv[:, 2].min(), allv[:, 2].max()
                solid = unary_union([Polygon(np.column_stack([m[0][f][:, u], m[0][f][:, 2]])).buffer(0)
                                     for m in meshes for f in m[1]
                                     if Polygon(np.column_stack([m[0][f][:, u], m[0][f][:, 2]])).area > 1e-8])
                pt = (lambda a, z, c=c: (c, a, z)) if ax == 0 else (lambda a, z, c=c: (a, c, z))
                mode = rule.get("screen_mode") or cfg.get("screen_mode", "panel")
                if mode == "solid":  # the element as it is, its openings open: opaque convex pieces in its plane
                    from bim2osm.context import convex_parts

                    for g in getattr(solid, "geoms", [solid]):
                        if g.area < float(rule.get("min_area_m2", 0.05)):
                            continue
                        for q in convex_parts(g.simplify(0.02)):
                            ring = _clean_ring(list(q.exterior.coords)[:-1])
                            if len(ring) < 3 or Polygon(ring).area < 0.01:
                                continue
                            out.append({**source_els, "name": el.Name, "ifc_id": el.id(), "kind": "screen", "transmittance": 0.0,
                                        "polygons": [[pt(a, z) for a, z in ring]]})
                    continue
                if mode == "openings":  # dense slat zones as panels, the large bays between them open (2026-11-20)
                    for (r0, q0, r1, q1), tau in screen_openings(
                            solid, (u0, z0, u1, z1), float(rule.get("close_m", cfg.get("close_m", 0.2))),
                            float(rule.get("min_open_m2", cfg.get("min_open_m2", 0.25))), float(cfg.get("open_skip", 0.95))):
                        out.append({**source_els, "name": el.Name, "ifc_id": el.id(), "kind": "screen", "transmittance": tau,
                                    "polygons": [[pt(r0, q1), pt(r0, q0), pt(r1, q0), pt(r1, q1)]]})
                    continue
                if mode == "panel":  # one rectangle, transmittance = open share seen square-on (cheap, default)
                    rect = Polygon([(u0, z0), (u1, z0), (u1, z1), (u0, z1)])
                    tau = round(max(0.0, 1 - solid.intersection(rect).area / rect.area), 3)
                    out.append({**source_els, "name": el.Name, "ifc_id": el.id(), "kind": "screen", "transmittance": tau,
                                "polygons": [[pt(u0, z1), pt(u0, z0), pt(u1, z0), pt(u1, z1)]]})
                    continue
                if mode == "bars":  # the members themselves, opaque (PixelCounting)
                    for r0, r1, q0, q1 in screen_bars(meshes, u, float(cfg.get("bar_merge_m", 0.01))):
                        out.append({**source_els, "name": el.Name, "ifc_id": el.id(), "kind": "bar", "transmittance": 0.0,
                                    "polygons": [[pt(r0, q1), pt(r0, q0), pt(r1, q0), pt(r1, q1)]]})
                    continue
                for b0, b1, tau in screen_bands(solid, u0, u1, z0, z1, float(cfg.get("band_min_m", 0.3)),
                                                float(cfg.get("band_step", 0.15))):
                    if tau >= float(cfg.get("open_skip", 0.95)):
                        continue  # practically open (a few posts): no shade
                    out.append({**source_els, "name": el.Name, "ifc_id": el.id(), "kind": "screen", "transmittance": tau,
                                "polygons": [[pt(u0, b1), pt(u0, b0), pt(u1, b0), pt(u1, b1)]]})
    return out


def screen_openings(solid, bounds, close: float = 0.2, min_open: float = 0.25, open_skip: float = 0.95) -> list:
    """A slatted screen with large bays (posts, beams and slat fields with window-like openings between them) in its
    own plane: the gaps between slats closer than `close` m are closed, the bays of at least `min_open` m² stay open,
    and the dense zones are laid as rectangles, each with transmittance = its measured open share; returns
    [((u0, z0, u1, z1), transmittance)] (2026-11-20, modeller: a continuous panel lost the bays)."""
    from shapely.geometry import box as sbox
    from shapely.ops import unary_union

    from bim2osm.envelope_check import _rectangles

    rect = sbox(*bounds)
    dense = solid.buffer(close / 2, join_style=2).buffer(-close / 2, join_style=2).intersection(rect)
    filled = [Polygon(g.exterior, [h for h in g.interiors if Polygon(h).area >= min_open])
              for g in getattr(dense, "geoms", [dense]) if g.geom_type == "Polygon"]
    out = []
    for r0, q0, r1, q1 in _rectangles(unary_union(filled)) if filled else []:
        if min(r1 - r0, q1 - q0) < 0.04:
            continue
        cell = sbox(r0, q0, r1, q1)
        tau = round(max(0.0, 1 - solid.intersection(cell).area / cell.area), 3)
        if tau < open_skip:
            out.append(((r0, q0, r1, q1), tau))
    return out


def _clean_ring(pts, tol: float = 0.02):
    """Drop vertices closer than ``tol`` to the previous one and collinear ones (EnergyPlus warns below 1 cm)."""
    out = []
    for p in pts:
        if not out or math.dist(p, out[-1]) >= tol:
            out.append(tuple(p))
    if len(out) > 1 and math.dist(out[0], out[-1]) < tol:
        out.pop()
    changed = True
    while changed and len(out) > 3:
        changed = False
        for i in range(len(out)):
            a, b, c = out[i - 1], out[i], out[(i + 1) % len(out)]
            if abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) < tol * math.dist(a, c):
                out.pop(i)
                changed = True
                break
    return out


class _Group:
    """Several IFC elements taken as one shading device (name and id of the first)."""

    def __init__(self, els):
        self.els = els
        self.Name = f"{els[0].Name} (+{len(els) - 1})" if len(els) > 1 else els[0].Name

    def id(self):
        return self.els[0].id()


def _clusters(items, gap: float):
    """Elements whose boxes are within ``gap`` of each other form one group."""
    boxes = [(np.vstack([m[0] for m in ms]).min(axis=0), np.vstack([m[0] for m in ms]).max(axis=0)) for _, ms in items]
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            (a0, a1), (b0, b1) = boxes[i], boxes[j]
            if np.all(a0 - gap <= b1) and np.all(b0 - gap <= a1):
                parent[find(i)] = find(j)
    groups: dict[int, list[int]] = {}
    for i in range(len(items)):
        groups.setdefault(find(i), []).append(i)
    return [(_Group([items[i][0] for i in g]), [m for i in g for m in items[i][1]]) for g in groups.values()]


LAYER_MERGE_M = 0.10  # upward faces of one shading element this close in height are one plate (a blade on its brackets)


def horizontal_layers(meshes, merge_m: float = LAYER_MERGE_M, min_area: float = 1e-4) -> list[tuple[float, object]]:
    """A shading element is a volume in the IFC and a surface in the OSM. Its horizontal shade, as [(z, plan part)]:
    the plan projection of all its faces (what it blocks from above), split by the height of its flat faces that look
    up. Those heights are grouped from the top down, a group taking every height within ``merge_m`` of its highest
    (a blade 4 cm under the tops of its brackets is one plate at the top); each group keeps its own height and only
    the part no higher group covers (a low plate beside a high upstand stays low). What no flat upward face covers
    (inclined or vertical faces only) goes to the top height."""
    from shapely.ops import unary_union

    allv = np.vstack([v for v, _ in meshes])
    ztop = float(allv[:, 2].max())
    proj, flat = [], []
    for v, faces in meshes:
        for f in faces:
            p = v[f]
            t = Polygon(p[:, :2])
            if t.area <= 1e-8:
                continue
            proj.append(t.buffer(1e-4))
            n = np.cross(p[1] - p[0], p[2] - p[0])
            if n[2] / np.linalg.norm(n) > 0.99 and t.area > 1e-6:  # flat, looking up
                flat.append((float(p[:, 2].max()), t.buffer(1e-4)))
    sil = unary_union(proj).buffer(-1e-4)
    groups: list[list] = []
    for z, t in sorted(flat, key=lambda a: -a[0]):
        if groups and groups[-1][0] - z <= merge_m:
            groups[-1][1].append(t)
        else:
            groups.append([z, [t]])
    out, covered = [], None
    for z, ts in groups:
        part = unary_union(ts).buffer(-1e-4)  # faces of the mesh: inside the projection already
        if covered is not None:
            part = part.difference(covered)
        covered = part if covered is None else unary_union([covered, part])
        if part.area > min_area:
            out.append((z, part))
    rest = sil if covered is None else sil.difference(covered)
    if rest.area > min_area and not out:
        out.append((ztop, rest))
    elif rest.area > min_area:  # inclined faces only: with the top group
        out[0] = (out[0][0], unary_union([out[0][1], rest]))
    return out


RING_CLEAN_M = 0.001  # only true duplicates and collinear vertices: a curved edge keeps its discretisation


def horizontal_rings(meshes) -> list[list[tuple[float, float, float]]]:
    """The convex shading rings of a horizontal shade (``horizontal_layers``), without the vertices EnergyPlus reads as
    non-convex: near duplicates left by the union and collinear vertices where the convex split meets a joined piece."""
    from bim2osm.context import convex_parts

    out = []
    for z, part in horizontal_layers(meshes):
        for g in getattr(part, "geoms", [part]):
            for q in convex_parts(g.simplify(0.01)):
                ring = _clean_ring(list(q.exterior.coords)[:-1], tol=RING_CLEAN_M)
                if len(ring) >= 3 and Polygon(ring).area > 1e-4:
                    out.append([(x, y, z) for x, y in ring])
    return out


def top_faces(meshes, min_area: float = 0.05, max_hole: float = 2.0) -> list[list[tuple[float, float, float]]]:
    """The faces that look up (normal z > 0.2), merged per plane, as convex polygons on that plane. Holes smaller
    than ``max_hole`` m² (vent and chimney penetrations of a roof) are filled: they would split a roof plane into
    slivers without changing its shade (modeller's correction, F3.1 r8)."""
    from shapely.ops import unary_union

    from bim2osm.context import convex_parts

    planes: dict[tuple, list] = {}
    for v, faces in meshes:
        for f in faces:
            p = v[f]
            n = np.cross(p[1] - p[0], p[2] - p[0])
            ln = np.linalg.norm(n)
            if ln < 1e-9 or n[2] / ln <= 0.2:
                continue
            n = n / ln
            key = (round(n[0], 2), round(n[1], 2), round(n[2], 2), round(float(n @ p[0]), 2))
            planes.setdefault(key, (n, float(n @ p[0]), []))[2].append(Polygon(p[:, :2]))
    out = []
    for (nx, ny, nz), d, tris in planes.values():  # the exact plane of its first face, not the rounded key
        merged = unary_union([t.buffer(1e-4) for t in tris if t.area > 1e-8]).buffer(-1e-4)
        for g in getattr(merged, "geoms", [merged]):
            if g.area < min_area:
                continue
            g = Polygon(g.exterior, [h for h in g.interiors if Polygon(h).area >= max_hole])
            for q in convex_parts(g.simplify(0.01)):
                out.append([(x, y, (d - nx * x - ny * y) / nz) for x, y in list(q.exterior.coords)[:-1]])
    return out


def screen_bars(meshes, u: int, tol: float = 0.01) -> list[tuple[float, float, float, float]]:
    """The members of a screen seen square-on, as rectangles (u0, u1, z0, z1): each member's extent in the screen
    plane; horizontal pieces on the same rail and vertical pieces on the same post are merged when they touch
    (within `tol`), so a rail cut by every slat becomes one bar."""
    rects = []
    for verts, _faces in meshes:
        rects.append((float(verts[:, u].min()), float(verts[:, u].max()), float(verts[:, 2].min()), float(verts[:, 2].max())))
    out = []
    for horizontal in (True, False):
        mine = [r for r in rects if (r[1] - r[0] >= r[3] - r[2]) == horizontal]
        key = (lambda r: (round(r[2] / tol), round(r[3] / tol))) if horizontal else (lambda r: (round(r[0] / tol), round(r[1] / tol)))
        groups: dict = {}
        for r in mine:
            groups.setdefault(key(r), []).append(r)
        for rs in groups.values():
            rs.sort(key=lambda r: r[0] if horizontal else r[2])
            cur = list(rs[0])
            for r in rs[1:]:
                lo, hi = (r[0], r[1]) if horizontal else (r[2], r[3])
                end = cur[1] if horizontal else cur[3]
                if lo <= end + tol:  # touching: extend
                    if horizontal:
                        cur[1] = max(cur[1], hi)
                    else:
                        cur[3] = max(cur[3], hi)
                else:
                    out.append(tuple(cur))
                    cur = list(r)
            out.append(tuple(cur))
    # a member seen end-on (a few cm square) shades nothing measurable and gives EnergyPlus near-coincident vertices
    return [r for r in out if r[1] - r[0] >= 0.02 and r[3] - r[2] >= 0.02 and (r[1] - r[0]) * (r[3] - r[2]) >= 0.01]


def screen_bands(solid, u0: float, u1: float, z0: float, z1: float, min_band: float = 0.3, jump: float = 0.15,
                 cell: float = 0.05) -> list[tuple[float, float, float]]:
    """A screen seen square-on, split into horizontal bands of even density: the solid share of every 5 cm row
    (smoothed over `min_band`) starts a new band where it changes more than `jump`; bands shorter than `min_band`
    join the previous one. Returns [(z_bottom, z_top, transmittance)] (transmittance = open share of the band)."""
    import shapely

    us = np.arange(u0 + cell / 2, u1, cell)
    zs = np.arange(z0 + cell / 2, z1, cell)
    if not len(us) or not len(zs):
        return []
    gu, gz = np.meshgrid(us, zs)
    dens = shapely.contains_xy(solid, gu, gz).mean(axis=1)  # solid share per row, bottom to top
    k = max(1, round(min_band / cell))
    smooth = np.convolve(dens, np.ones(k) / k, mode="same")
    bands, start = [], 0
    for i in range(1, len(zs) + 1):
        if i == len(zs) or abs(smooth[i] - smooth[start:i].mean()) > jump:
            bands.append([z0 + start * cell, min(z1, z0 + i * cell), float(dens[start:i].mean())])
            start = i
    while len(bands) > 1:  # a band thinner than min_band joins its neighbour (height-weighted density)
        i = min(range(len(bands)), key=lambda j: bands[j][1] - bands[j][0])
        if bands[i][1] - bands[i][0] >= min_band - 1e-9:
            break
        j = i - 1 if i > 0 else i + 1
        a_, b_ = sorted((i, j))
        h1, h2 = bands[a_][1] - bands[a_][0], bands[b_][1] - bands[b_][0]
        bands[a_] = [bands[a_][0], bands[b_][1], (bands[a_][2] * h1 + bands[b_][2] * h2) / (h1 + h2)]
        del bands[b_]
    return [(round(a, 3), round(b, 3), round(1 - d, 3)) for a, b, d in bands]


def _footprint(osm):
    """The building's plan footprint: the union of every floor surface, in plan."""
    from shapely.ops import unary_union

    polys = []
    for s in by_name(osm.getSurfaces()):
        if s.surfaceType() != "Floor" or not s.space().is_initialized():
            continue
        t = s.space().get().transformation()
        pts = [t * v for v in s.vertices()]
        q = Polygon([(p.x(), p.y()) for p in pts])
        if q.is_valid and q.area > 1e-6:
            polys.append(q)
    return unary_union(polys) if polys else None


def keep_mirroring(osm) -> None:
    """Drop `DoNotMirrorDetachedShading` from Output:Diagnostics: one-sided building shades must cast both ways."""
    diag = osm.getOutputDiagnostics()
    current = list(diag.keys())  # an OpenStudio vector, not a dict
    keys = [k for k in current if k != "DoNotMirrorDetachedShading"]
    if len(keys) != len(current):
        diag.setKeys(keys)


def orient_shades(records: list[dict], footprint) -> int:
    """Turn every shade's front out, so the model reads well in SketchUp: a canopy faces up, a screen or bar faces away
    from the building (the side whose point 0.3 m off the plane lies farther from the footprint); a fin perpendicular
    to the facade keeps its side. EnergyPlus mirrors detached shading (its default; `DoNotMirrorDetachedShading` is
    never set while the model has building shades): every shade casts from both faces, so one face per element is
    right and a back face would shade twice (a panel of transmittance 0.5 letting 0.25 through; modeller 2026-12-18).
    Returns how many rings were reversed."""
    flipped = 0
    for r in records:
        for k, pts in enumerate(r["polygons"]):
            a = np.asarray(pts, float)
            n = np.zeros(3)
            for i in range(len(a)):  # Newell normal (counter-clockwise seen from the front)
                p, q = a[i], a[(i + 1) % len(a)]
                n += [(p[1] - q[1]) * (p[2] + q[2]), (p[2] - q[2]) * (p[0] + q[0]), (p[0] - q[0]) * (p[1] + q[1])]
            if r["kind"] in ("horizontal", "top"):
                wrong = n[2] < 0
            else:
                h = n[:2] / (np.linalg.norm(n[:2]) or 1.0)
                c = a[:, :2].mean(axis=0)
                if footprint is None:
                    continue
                front, back = footprint.distance(Point(*(c + 0.3 * h))), footprint.distance(Point(*(c - 0.3 * h)))
                if abs(front - back) < 0.1:  # a fin perpendicular to the facade: no side looks out
                    continue
                wrong = front < back
            if wrong:
                r["polygons"][k] = list(reversed(pts))
                flipped += 1
    return flipped


def _space_prisms(osm) -> list[tuple]:
    """Every space as a prism: (plan footprint, z bottom, z top), in the model frame."""
    from shapely.ops import unary_union

    out = []
    for sp in by_name(osm.getSpaces()):
        t = sp.transformation()
        floors, zs = [], []
        for s in by_name(sp.surfaces()):
            pts = [t * v for v in s.vertices()]
            zs += [p.z() for p in pts]
            if s.surfaceType() == "Floor":
                q = Polygon([(p.x(), p.y()) for p in pts]).buffer(0)
                if q.area > 1e-6:
                    floors.append(q)
        if floors and zs:
            out.append((unary_union(floors), min(zs), max(zs)))
    return out


def sunken_openings(osm, reach: float | None = None) -> list[tuple]:
    """The exterior subsurfaces whose top lies below z 0 (a sunken entrance, a light well: walls exposed below grade),
    each as (its plan grown by ``reach`` m, its sill z). Shades in front of them keep their part down to that sill
    (``ground_cut``); ``reach`` is the distance the F2.3 proposal uses for a retaining wall (``prepare.SUNKEN``)."""
    from bim2osm.prepare import SUNKEN

    reach = SUNKEN if reach is None else reach
    out = []
    for sub in by_name(osm.getSubSurfaces()):
        host = sub.surface()
        if not host.is_initialized() or host.get().outsideBoundaryCondition() != "Outdoors" or \
                not host.get().space().is_initialized():
            continue
        t = host.get().space().get().transformation()
        P = np.array([[p.x(), p.y(), p.z()] for p in (t * sub.vertices())])
        if P[:, 2].max() < -1e-6:
            out.append((MultiPoint([tuple(p) for p in P[:, :2]]).convex_hull.buffer(reach), float(P[:, 2].min())))
    return out


def ground_cut(line, ground: float = 0.0, sunken: list[tuple] | None = None, ax: int = 0):
    """In the (along, z) frame of an upright plane crossing the plan along ``line``: what lies below ``ground``, less,
    in front of each sunken opening (``sunken_openings``), the band from its sill to the ground within its reach."""
    from shapely.geometry import box as sbox

    cut = sbox(-1e6, -1e6, 1e6, ground)
    for zone, sill in sunken or []:
        seg = zone.intersection(line)
        for g in getattr(seg, "geoms", [seg]):
            if g.length > 1e-6:
                us = [p[1 - ax] for p in g.coords]
                cut = cut.difference(sbox(min(us), sill, max(us), ground))
    return cut


def clip_to_spaces(records: list[dict], osm, gap: float = 0.10, ground: float = 0.0) -> tuple[list[dict], dict]:
    """A shade is never inside a space nor glued to its walls, and never under the ground (2026-11-20: slat screens
    inside the car-park volume, site walls 8 cm from its wall and 1.5 m below grade), except in front of a sunken
    opening (modeller, 2026-11-26: the retaining walls of a sunken entrance shade its basement windows): within the
    proposal's reach of an exterior subsurface whose top is below z 0, an upright shade keeps its part down to that
    opening's sill. Every shade ring loses what lies inside a space grown by `gap` (m) and what lies below `ground`
    (``ground_cut``); what is left is split into convex pieces (the
    shading calculation needs convex surfaces). Returns (records, {"removed": n, "trimmed": n})."""
    from shapely.geometry import box as sbox
    from shapely.ops import unary_union

    from bim2osm.context import convex_parts

    prisms = [(fp.buffer(gap, join_style=2), z0 - gap, z1 + gap) for fp, z0, z1 in _space_prisms(osm)]
    sunken = sunken_openings(osm)  # below the ground, only what stands in front of a sunken opening is kept
    stats = {"removed": 0, "trimmed": 0}
    out = []
    for r in records:
        rings = []
        for pts in r["polygons"]:
            a = np.asarray(pts, float)
            zs = a[:, 2]
            if zs.max() - zs.min() < 1e-6:  # horizontal: plan polygon minus the spaces at its height
                z = float(zs[0])
                poly = Polygon(a[:, :2]).buffer(0)
                cut = [fp for fp, z0, z1 in prisms if z0 < z < z1]
                rest = poly.difference(unary_union(cut)) if cut else poly
                to3 = lambda q, z=z: [(x, y, z) for x, y in q]
            else:
                span = a[:, :2].max(axis=0) - a[:, :2].min(axis=0)
                if min(span) > 0.05:  # a sloped or skewed ring (a pitched roof face): left as it is
                    rings.append(pts)
                    continue
                ax = 0 if span[0] < span[1] else 1  # the plane is x = c (ax 0) or y = c (ax 1)
                c, u = float(a[:, ax].mean()), 1 - ax
                poly = Polygon(np.column_stack([a[:, u], zs])).buffer(0)
                line = LineString([(c, -1e6), (c, 1e6)]) if ax == 0 else LineString([(-1e6, c), (1e6, c)])
                cut = []
                for fp, z0, z1 in prisms:
                    seg = fp.intersection(line)
                    for g in getattr(seg, "geoms", [seg]):
                        if g.length > 1e-6:
                            us = [p[u] for p in g.coords]
                            cut.append(sbox(min(us), z0, max(us), z1))
                cut.append(ground_cut(line, ground, sunken, ax))
                rest = poly.difference(unary_union(cut))
                to3 = (lambda q, c=c: [(c, x, z) for x, z in q]) if ax == 0 else (lambda q, c=c: [(x, c, z) for x, z in q])
            if rest.is_empty or rest.area < 1e-4:
                stats["removed"] += 1
                continue
            if abs(rest.area - poly.area) < 1e-4:
                rings.append(pts)
                continue
            stats["trimmed"] += 1
            for g in getattr(rest, "geoms", [rest]):
                if g.geom_type == "Polygon" and g.area > 0.01:
                    for q in convex_parts(g.simplify(0.005)):
                        ring = _clean_ring(list(q.exterior.coords)[:-1])
                        if len(ring) >= 3 and Polygon(ring).area > 0.01:
                            rings.append(to3(ring))
        if rings:
            out.append({**r, "polygons": rings})
        else:  # the whole element inside a space or under the ground: said on the phase 5 page
            stats.setdefault("dropped", []).append({"ifc_id": r.get("ifc_id"), "name": r.get("name", "")})
    return out, stats


def drop_coplanar_overlaps(records: list[dict]) -> int:
    """Two shades in one plane must not overlap (SketchUp merges coplanar faces and cannot draw both; 2026-11-20:
    neighbouring slat-screen panels overlapping a few cm at their joints). In each plane (x = c, y = c or z = c,
    to 1 mm) every ring loses what the rings before it already cover; returns how many rings were trimmed."""
    from shapely.ops import unary_union

    from bim2osm.context import convex_parts

    seen: dict[tuple, list] = {}
    trimmed = 0
    for r in records:
        rings = []
        for pts in r["polygons"]:
            a = np.asarray(pts, float)
            span = a.max(axis=0) - a.min(axis=0)
            ax = int(np.argmin(span))
            if span[ax] > 1e-3:  # sloped: left as it is
                rings.append(pts)
                continue
            keep = [i for i in range(3) if i != ax]
            key, c = (ax, round(float(a[:, ax].mean()), 3)), float(a[:, ax].mean())
            poly = Polygon(a[:, keep]).buffer(0)
            prev = seen.setdefault(key, [])
            rest = poly.difference(unary_union(prev)) if prev else poly
            prev.append(poly)
            if abs(rest.area - poly.area) < 1e-4:
                rings.append(pts)
                continue
            trimmed += 1
            for g in getattr(rest, "geoms", [rest]):
                if g.geom_type == "Polygon" and g.area > 0.01:
                    for q in convex_parts(g.simplify(0.002)):
                        ring = _clean_ring(list(q.exterior.coords)[:-1])
                        if len(ring) >= 3 and Polygon(ring).area > 0.01:
                            out3 = []
                            for u, v in ring:
                                pt3 = [0.0, 0.0, 0.0]
                                pt3[ax], pt3[keep[0]], pt3[keep[1]] = c, u, v
                                out3.append(tuple(pt3))
                            rings.append(out3)
        r["polygons"] = rings
    return trimmed


def add_building_shading(osm, records: list[dict], step: float = 0.05, max_figures: int = 1_000_000) -> dict:
    """Building shading groups from `shading()` records; one constant transmittance schedule per value
    (rounded to `step`), shared. Every shade is first turned to face out (`orient_shades`)."""
    import openstudio

    if not records:
        return {"surfaces": 0}
    sc = osm.getShadowCalculation()  # fins and slat bands in front of every window: many overlapping figures
    if sc.maximumFiguresInShadowOverlapCalculations() < max_figures:
        sc.setMaximumFiguresInShadowOverlapCalculations(max_figures)
    if any(r["kind"] == "bar" for r in records):  # thousands of opaque bars: polygon clipping overflows its
        sc.setShadingCalculationMethod("PixelCounting")  # overlap figures; pixel counting has no such limit
    group = openstudio.model.ShadingSurfaceGroup(osm)
    group.setShadingSurfaceType("Building")
    group.setName("IFC building shading")
    limits = openstudio.model.ScheduleTypeLimits(osm)
    limits.setName("Fraction 0-1")
    limits.setLowerLimitValue(0.0)
    limits.setUpperLimitValue(1.0)
    limits.setNumericType("Continuous")
    for r in records:  # the names its surfaces get: one list, shared with the trimmed copies made below
        r["osm_shades"] = []
    records, clipped = clip_to_spaces(records, osm)
    clipped["coplanar_trimmed"] = drop_coplanar_overlaps(records)
    records = [r for r in records if r["polygons"]]
    flipped = orient_shades(records, _footprint(osm))
    scheds, n = {}, 0
    for r in records:
        tau = round(round(r["transmittance"] / step) * step, 3)
        sched = None
        if tau > 0:
            if tau not in scheds:
                s = openstudio.model.ScheduleConstant(osm)
                s.setName(f"Shading transmittance {tau:.2f}")
                s.setValue(tau)
                s.setScheduleTypeLimits(limits)
                scheds[tau] = s
            sched = scheds[tau]
        for k, pts in enumerate(r["polygons"], 1):  # one face per shade: EnergyPlus mirrors it (orient_shades)
            surf = openstudio.model.ShadingSurface(openstudio.Point3dVector([openstudio.Point3d(*p) for p in pts]), osm)
            surf.setShadingSurfaceGroup(group)
            surf.setName(f"IFC-{r['ifc_id']}-{r['kind']}-{k}")
            r["osm_shades"].append(surf.nameString())  # OpenStudio numbers a repeated name
            if sched is not None:
                surf.setTransmittanceSchedule(sched)
            n += 1
    if n:  # one face per shade needs EnergyPlus's mirrored copies: never DoNotMirrorDetachedShading (orient_shades)
        keep_mirroring(osm)
    return {"surfaces": n, "flipped_to_face_out": flipped, "clipped": clipped,
            "elements": len({r["ifc_id"] for r in records}), "bands": len(records),
            "by_kind": {k: sum(r["kind"] == k for r in records) for k in sorted({r["kind"] for r in records})},
            "transmittance": {f"{t:.2f}": sum(1 for r in records if round(round(r['transmittance'] / step) * step, 3) == t)
                              for t in sorted(scheds)}}
