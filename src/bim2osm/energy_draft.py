"""Review-only simple energetic outlines, before compiling any spaces.

Project-specific sources, rectangular regions, flat elevations and reasons live in project.json.
Source A remains unchanged. The output DXF and report are a B proposal, not a compiled model.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

import ezdxf
from shapely import set_precision
from shapely.geometry import Polygon, box, mapping, shape
from shapely.ops import unary_union

from .layout import model_name, plans_of, schema_of


def _source(item: dict, levels: dict) -> Polygon:
    if item.get("source_views"):
        polygons = [Polygon(levels[n]["outline"], levels[n].get("outline_holes", []))
                    for n in item["source_views"]]
        geom = unary_union(polygons)
    elif item.get("source_polygon") and item.get("source_why"):
        geom = Polygon(item["source_polygon"])
    else:
        raise ValueError("draft element needs source_views or source_polygon with source_why")
    if geom.is_empty or not geom.is_valid:
        raise ValueError("invalid source polygon")
    return geom


def build(project) -> dict:
    cfg = project.cfg["energy_draft"]
    if not cfg.get("why"):
        raise ValueError("energy_draft requires why")
    levels = json.loads((plans_of(project.work) / "levels.json").read_text())
    elements = []
    seen = set()
    for item in cfg["elements"]:
        if item["id"] in seen or not item.get("why"):
            raise ValueError("draft element ids must be unique and every element needs why")
        seen.add(item["id"])
        if item["role"] not in ("envelope", "floor", "terrace", "roof"):
            raise ValueError("unknown energetic draft role")
        source = _source(item, levels)
        mode = item.get("mode", "rectangle")
        if mode == "rectangle":
            bounds = item.get("bounds", source.bounds)
            if len(bounds) != 4 or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
                raise ValueError("rectangle bounds must have positive width and height")
            poly = box(*bounds)
        elif mode == "polygon":
            if not item.get("proposed_polygon") or not item.get("proposal_why"):
                raise ValueError("polygon mode needs proposed_polygon and proposal_why")
            poly = Polygon(item["proposed_polygon"])
        elif mode == "round":
            if source.geom_type != "Polygon":
                raise ValueError("round mode needs one source polygon")
            grid = float(item.get("grid_m", 0.1))
            if grid <= 0:
                raise ValueError("grid_m must be positive")
            poly = Polygon([(round(x / grid) * grid, round(y / grid) * grid)
                            for x, y in source.exterior.coords[:-1]])
        else:
            raise ValueError(f"unknown draft mode: {mode}")
        poly = set_precision(poly, float(cfg.get("precision_m", 0.001)))
        if not poly.is_valid or poly.area <= 0 or source.intersection(poly).area <= 1e-6:
            raise ValueError(f"draft {item['id']} is invalid or has no source overlap")
        coverage = source.intersection(poly).area / poly.area
        if coverage < float(cfg.get("min_source_coverage", 0.8)):
            raise ValueError(f"draft {item['id']} has insufficient source coverage")
        z = float(item["z_m"])
        if not math.isfinite(z):
            raise ValueError("draft elevation must be finite")
        reference = source.intersection(poly) if "bounds" in item else source
        elements.append({**item, "polygon": mapping(poly), "source_geometry": mapping(source),
                         "area_m2": poly.area, "source_overlap_m2": source.intersection(poly).area,
                         "source_coverage": coverage,
                         "source_comparison_m2": reference.area,
                         "area_delta_rel": (poly.area - reference.area) / reference.area,
                         "vertices": len(poly.exterior.coords) - 1, "holes": 0, "z_m": z,
                         "height_status": item.get("height_status", "declared assumption")})
    for group in cfg.get("partition_checks", []):
        polys = [shape(e["polygon"]) for e in elements if e["group"] == group["group"]]
        total = unary_union(polys)
        if sum(p.area for p in polys) - total.area > 1e-6:
            raise ValueError(f"overlapping draft elements in {group['group']}")
        if group.get("source_views"):
            target = unary_union([Polygon(levels[n]["outline"], levels[n].get("outline_holes", []))
                                  for n in group["source_views"]])
        elif group.get("polygon"):
            target = Polygon(group["polygon"])
        else:
            target = box(*group["bounds"])
        if total.symmetric_difference(target).area > 1e-5:
            raise ValueError(f"draft partition does not cover declared bounds: {group['group']}")
    # Validate the entire proposal before writing anything.
    out = schema_of(project.work) / "outline-draft"
    out.mkdir(parents=True, exist_ok=True)
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.M
    colors = {"envelope": 1, "floor": 5, "terrace": 30, "roof": 3}
    for role, color in colors.items():
        doc.layers.add("B2O_" + role.upper(), color=color)
    doc.layers.add("B2O_LABELS", color=7)
    for e in elements:
        p = shape(e["polygon"])
        doc.modelspace().add_lwpolyline(list(p.exterior.coords)[:-1], close=True,
                                       dxfattribs={"layer": "B2O_" + e["role"].upper(), "elevation": e["z_m"]})
        c = p.representative_point()
        doc.modelspace().add_text(e["id"], height=0.5, dxfattribs={"layer": "B2O_LABELS"}).set_placement(
            (c.x, c.y, e["z_m"]))
    doc.saveas(out / "outlines.dxf")
    result = {"status": "draft pending human review", "why": cfg["why"], "elements": elements,
              "partition_checks": "PASS", "compiled_osm": False}
    (out / "outlines.json").write_text(json.dumps(result, indent=2) + "\n")
    for group in cfg.get("review_groups", []):
        render(project, result, group, out / f"{group['name']}-review.png")
    return {"out": out, "report": result}


def massing_plates(project, report: dict):
    """Validated variable-height plates for an explicitly approved coarse massing."""
    from bim2osm.engine import Plate

    cfg = project.cfg.get("massing_draft", {})
    if not cfg.get("approved_by") or not cfg.get("why"):
        raise ValueError("massing_draft requires approved_by and why")
    by_id = {e["id"]: e for e in report["elements"]}
    plates = []
    for identifier in cfg.get("volume_elements", []):
        if identifier not in by_id:
            raise ValueError(f"unknown massing volume element: {identifier}")
        element = by_id[identifier]
        floor = float(element["z_m"])
        top = float(element.get("top_z_m", math.nan))
        if not math.isfinite(top) or top <= floor:
            raise ValueError(f"{identifier}: top_z_m must be above z_m")
        polygon = shape(element["polygon"])
        if polygon.geom_type != "Polygon" or polygon.interiors:
            raise ValueError(f"{identifier}: massing volume must be one polygon without holes")
        plates.append(Plate(name=identifier, polygon=list(polygon.exterior.coords)[:-1],
                            floor_z=floor, floor_to_floor=top - floor,
                            ground_contact=abs(floor) < 1e-9, top_exposed=True,
                            notes=[element["height_status"], element["why"]]))
    if not plates:
        raise ValueError("massing_draft has no volume elements")
    return plates


def compile_massing(project) -> dict:
    """Compile an approved B massing proposal to a first coarse OSM; no room refinement."""
    from bim2osm import engine
    from bim2osm.schema import convex_exposed_floors, convex_outdoor_walls, render_osm

    draft = build(project)
    plates = massing_plates(project, draft["report"])
    cfg = project.cfg["massing_draft"]
    model = engine.to_dragonfly(plates, name=model_name(project.root))
    model.user_data = {"north_axis": float(project.cfg.get("north_axis", 0.0)),
                       "route": "D18-energy-draft-massing", "approved_by": cfg["approved_by"]}
    from honeybee.room import Room
    from honeybee_openstudio.writer import model_to_openstudio

    north = float(project.cfg.get("north_axis", 0.0))
    hb = model.to_honeybee("District", use_multiplier=False, solve_ceiling_adjacencies=True,
                           tolerance=engine.TOLERANCE, north_angle=north)[0]
    # Variable-height neighbours need face intersection after extrusion; Room2D adjacency alone
    # cannot pair the exposed upper part of the taller wall.
    Room.intersect_adjacency(hb.rooms, engine.TOLERANCE, engine.ANGLE_TOLERANCE)
    Room.solve_adjacency(hb.rooms, engine.TOLERANCE)
    osm = model_to_openstudio(hb)
    osm.getBuilding().setNorthAxis(north)
    split_surfaces = convex_exposed_floors(osm)
    split_walls = convex_outdoor_walls(osm)
    out = schema_of(project.work) / "massing-draft"
    out.mkdir(parents=True, exist_ok=True)
    (out / "building.dfjson").write_text(json.dumps(model.to_dict()) + "\n")
    osm.save(str(out / "building.osm"), True)
    checks = []
    expected = {p.name: p for p in plates}
    for space in osm.getSpaces():
        raw_name = space.nameString()
        name = raw_name.removesuffix("_Space")
        plate = expected.get(name)
        if plate is None:
            checks.append({"space": raw_name, "ok": False, "why": "unexpected space"})
            continue
        transform = space.transformation()
        floors = [Polygon([(v.x(), v.y()) for v in transform * s.vertices()])
                  for s in space.surfaces() if s.surfaceType() == "Floor"]
        footprint = unary_union(floors)
        zs = [v.z() for s in space.surfaces() for v in transform * s.vertices()]
        source = Polygon(plate.polygon)
        checks.append({"space": name, "ok": footprint.symmetric_difference(source).area < 1e-4 and
                       abs(min(zs) - plate.floor_z) < 1e-4 and
                       abs(max(zs) - plate.floor_z - plate.floor_to_floor) < 1e-4,
                       "area_m2": footprint.area, "z_m": min(zs), "top_z_m": max(zs)})
    missing = sorted(set(expected) - {c["space"] for c in checks})
    if missing or not all(c["ok"] for c in checks):
        failed = [c for c in checks if not c["ok"]]
        raise ValueError(f"compiled massing mismatch; missing={missing}, failed={failed}")
    render_massing_plan(osm, out / "osm-plan.png")
    render_osm(osm, out / "osm-axonometric.png",
               cfg.get("axonometric_title", "Coarse massing — from compiled OSM"))
    summary = {"status": "compiled, pending human review", "approved_source": cfg["approved_by"],
               "why": cfg["why"], "spaces": len(osm.getSpaces()),
               "surfaces": len(osm.getSurfaces()), "checks": checks,
               "nonconvex_exposed_surfaces_split": split_surfaces,
               "nonconvex_outdoor_walls_split": split_walls,
               "intentional_omissions": cfg.get("intentional_omissions", []),
               "simulated": False, "audited": False}
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return {"out": out, "osm": osm, "model": model, "summary": summary}


def _safe_name(prefix: str, code: str) -> str:
    return prefix + re.sub(r"[^A-Za-z0-9_.-]+", "-", code)


def _geometry_hash(records: list[dict]) -> str:
    payload = [{"code": record["code"], "geometry": record["geometry"]} for record in records]
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def approved_room_plates(project, draft_report: dict):
    """Build plates from approved room records and configuration-only vertical rules."""
    from bim2osm.engine import Plate

    approved = project.cfg["approved_room_sets"]
    cfg = project.cfg["approved_room_compile"]
    review_path = approved["geometry"].split("#", 1)[0]
    review = json.loads((project.root / review_path).read_text())
    sets = approved["sets"]
    records = {}
    for name, set_cfg in sets.items():
        rows = review["rooms"][set_cfg["records"]]
        actual = _geometry_hash(rows)
        if actual != set_cfg["geometry_sha256"]:
            raise ValueError(f"{name}: approved room geometry hash mismatch")
        if len(rows) != int(set_cfg["count"]):
            raise ValueError(f"{name}: approved room count mismatch")
        records[name] = rows

    plates = []
    rules = cfg.get("room_stack_rules")
    if not rules:
        raise ValueError("approved_room_compile.room_stack_rules is required")
    for rule in rules:
        set_name = rule["set"]
        if set_name not in records:
            raise ValueError(f"unknown approved room set in room_stack_rules: {set_name}")
        set_cfg = sets[set_name]
        floor = float(set_cfg["z_m"])
        top_by_code = cfg.get(rule["top_by_code"], {}) if rule.get("top_by_code") else {}
        air = rule.get("air")
        air_top_by_code = cfg.get(air["top_by_code"], {}) if air and air.get("top_by_code") else {}
        room_polygons = []
        room_tops = []
        for row in records[set_name]:
            code = row["code"]
            polygon = shape(row["geometry"])
            room_polygons.append(polygon)
            if rule.get("top_by_code") and code not in top_by_code:
                raise ValueError(f"{code}: missing top in {rule['top_by_code']}")
            top = float(top_by_code.get(code, set_cfg.get("top_z_m")))
            room_tops.append(top)
            has_air = bool(air and (air.get("mode", "per_room") == "union" or
                           not air.get("top_by_code") or code in air_top_by_code))
            plates.append(Plate(
                _safe_name(rule.get("name_prefix", ""), code),
                list(polygon.exterior.coords)[:-1], floor, top - floor,
                ground_contact=bool(rule.get("ground_contact", abs(floor) < 1e-9)),
                top_exposed=bool(rule.get("top_exposed", not has_air)),
                notes=[rule.get("why", "approved room"), code],
            ))
            if air and air.get("mode", "per_room") == "per_room" and has_air:
                air_top = float(air_top_by_code.get(code, air.get("top_z_m")))
                if air_top <= top:
                    raise ValueError(f"{code}: air top must be above occupied top")
                plates.append(Plate(
                    _safe_name(air.get("name_prefix", "AIR_"), code),
                    list(polygon.exterior.coords)[:-1], top, air_top - top,
                    top_exposed=True, notes=[air.get("why", "air above occupied room"), code],
                ))
        if air and air.get("mode", "per_room") == "union":
            polygon = unary_union(room_polygons)
            if polygon.geom_type != "Polygon" or polygon.interiors:
                raise ValueError(f"{set_name}: union air volume must be one polygon without holes")
            unique_tops = {round(value, 9) for value in room_tops}
            if len(unique_tops) != 1:
                raise ValueError(f"{set_name}: union air volume requires one occupied top elevation")
            air_floor = room_tops[0]
            air_top = float(air["top_z_m"])
            if air_top <= air_floor:
                raise ValueError(f"{set_name}: union air top must be above occupied top")
            plates.append(Plate(
                air["id"], list(polygon.exterior.coords)[:-1], air_floor,
                air_top - air_floor, top_exposed=True,
                notes=[air.get("why", "air above approved room union")],
            ))
        elif air and air.get("mode", "per_room") != "per_room":
            raise ValueError("air mode must be per_room or union")

    for item in cfg.get("unresolved_volumes", []):
        polygon = Polygon(item["polygon"]) if "polygon" in item else box(*item["bounds"])
        floor, top = float(item["z_m"]), float(item["top_z_m"])
        plates.append(Plate(item["id"], list(polygon.exterior.coords)[:-1], floor, top - floor,
                            top_exposed=True, notes=["unresolved volume", item["why"]]))

    retained = set(cfg.get("retain_massing", []))
    if retained:
        coarse = {plate.name: plate for plate in massing_plates(project, draft_report)}
        missing = retained - set(coarse)
        if missing:
            raise ValueError(f"unknown retained massing elements: {sorted(missing)}")
        for item in cfg.get("coarse_subvolume_splits", []):
            parent_name = item["parent"]
            if parent_name not in retained:
                raise ValueError(f"coarse split parent is not retained: {parent_name}")
            parent = coarse[parent_name]
            parent_polygon = Polygon(parent.polygon)
            child_polygon = Polygon(item["polygon"])
            if not parent_polygon.buffer(1e-7).covers(child_polygon):
                raise ValueError(f"{item['id']}: child is not inside {parent_name}")
            remainder = parent_polygon.difference(child_polygon)
            if remainder.geom_type != "Polygon" or remainder.interiors or remainder.area <= 0:
                raise ValueError(f"{item['id']}: split must leave one polygon without holes")
            floor = float(item.get("z_m", parent.floor_z))
            top = float(item["top_z_m"])
            parent_top = parent.floor_z + parent.floor_to_floor
            if abs(floor - parent.floor_z) > 1e-6 or abs(top - parent_top) > 1e-6:
                raise ValueError(f"{item['id']}: coarse split must preserve the parent vertical extent")
            coarse[parent_name] = Plate(parent.name, list(remainder.exterior.coords)[:-1],
                                        parent.floor_z, parent.floor_to_floor,
                                        ground_contact=parent.ground_contact,
                                        top_exposed=parent.top_exposed, notes=parent.notes)
            plates.append(Plate(item["id"], list(child_polygon.exterior.coords)[:-1], floor, top - floor,
                                ground_contact=abs(floor) < 1e-9, top_exposed=True,
                                notes=["source-backed coarse administrative volume", item["why"]]))
        plates.extend(coarse[name] for name in cfg.get("retain_massing", []))
    if len({plate.name for plate in plates}) != len(plates):
        raise ValueError("approved-room compilation produced duplicate space names")
    maximum = cfg.get("maximum_top_z_m")
    if maximum is not None:
        too_high = [plate.name for plate in plates
                    if plate.floor_z + plate.floor_to_floor > float(maximum) + 1e-6]
        if too_high:
            raise ValueError(f"spaces above maximum_top_z_m: {too_high}")
    return plates


def compile_approved_rooms(project) -> dict:
    """Compile approved D23 rooms, air stacks and retained coarse volumes to an audited OSM."""
    from honeybee.room import Room
    from honeybee_openstudio.writer import model_to_openstudio

    from bim2osm import audit, engine
    from bim2osm.schema import (
        convex_exposed_floors,
        convex_outdoor_walls,
        render_facades,
        render_osm,
    )

    draft = build(project)
    plates = approved_room_plates(project, draft["report"])
    cfg = project.cfg["approved_room_compile"]
    model = engine.to_dragonfly(plates, name=model_name(project.root))
    model.user_data = {"north_axis": float(project.cfg.get("north_axis", 0.0)),
                       "route": "D18-approved-room-stacks", "approved_by": cfg["approved_by"]}
    north = float(project.cfg.get("north_axis", 0.0))
    hb = model.to_honeybee("District", use_multiplier=False, solve_ceiling_adjacencies=True,
                           tolerance=engine.TOLERANCE, north_angle=north)[0]
    Room.intersect_adjacency(hb.rooms, engine.TOLERANCE, engine.ANGLE_TOLERANCE)
    Room.solve_adjacency(hb.rooms, engine.TOLERANCE)
    osm = model_to_openstudio(hb)
    osm.getBuilding().setNorthAxis(north)
    split_surfaces = convex_exposed_floors(osm)
    split_walls = convex_outdoor_walls(osm)
    metadata_report = None
    if project.cfg.get("approved_room_closeout"):
        from bim2osm.closeout import apply_metadata
        metadata_report = apply_metadata(project, osm)
    out = schema_of(project.work) / "d23-osm"
    out.mkdir(parents=True, exist_ok=True)
    context_report = None
    if project.cfg.get("context"):
        from bim2osm.context import add_shading, neighbours
        from bim2osm.context import render as render_context
        from bim2osm.context import summary as context_summary
        context = neighbours(project, north)
        added = add_shading(osm, context)
        context_report = {**context_summary(context), "shading_buildings": added}
        render_context(context, out / "osm-context.png")
    (out / "building.dfjson").write_text(json.dumps(model.to_dict()) + "\n")
    expected = {plate.name: plate for plate in plates}
    checks = []
    for space in osm.getSpaces():
        name = space.nameString().removesuffix("_Space")
        plate = expected.get(name)
        if plate is None:
            checks.append({"space": space.nameString(), "ok": False, "why": "unexpected space"})
            continue
        transform = space.transformation()
        floors = [Polygon([(v.x(), v.y()) for v in transform * surface.vertices()])
                  for surface in space.surfaces() if surface.surfaceType() == "Floor"]
        footprint = unary_union(floors)
        zs = [v.z() for surface in space.surfaces() for v in transform * surface.vertices()]
        source = Polygon(plate.polygon)
        checks.append({"space": name,
                       "ok": footprint.symmetric_difference(source).area < 1e-4
                       and abs(min(zs) - plate.floor_z) < 1e-4
                       and abs(max(zs) - plate.floor_z - plate.floor_to_floor) < 1e-4,
                       "area_m2": footprint.area, "z_m": min(zs), "top_z_m": max(zs)})
    missing = sorted(set(expected) - {check["space"] for check in checks})
    if missing or not all(check["ok"] for check in checks):
        raise ValueError(f"compiled approved rooms mismatch; missing={missing}")

    opening_report = None
    if project.cfg.get("ifc_openings"):
        from bim2osm.ifc_openings import place_openings
        from bim2osm.ifc_openings import render_plan as render_openings_plan
        opening_report = place_openings(project, osm, out)  # method "inventory" (default) or "rules"
        render_facades(osm, out / "osm-facades.png",
                       cfg.get("facade_title", "IFC exterior wall openings"))
        render_openings_plan(osm, out / "osm-openings-before-after.png", opening_report)
    osm.save(str(out / "building.osm"), True)
    render_d23_plans(osm, out, cfg.get("review_plans"))
    render_osm(osm, out / "osm-axonometric.png",
               cfg.get("axonometric_title", "Approved rooms and air stacks — from compiled OSM"))
    render_d23_sections(osm, out / "osm-sections.png", cfg.get("review_section_cuts"))
    epw = project.path("epw") if project.cfg.get("epw") else None
    audit_report = audit.audit(osm, epw, out / "audit-sim", require_g1=False)  # earlier route: geometry gate only
    audit.write(audit_report, out)
    summary = {"status": "compiled; geometry audit approved" if audit_report["approved"] else "compiled; audit failed",
               "approved_source": cfg["approved_by"], "why": cfg["why"],
               "spaces": len(osm.getSpaces()), "surfaces": len(osm.getSurfaces()),
               "subsurfaces": len(osm.getSubSurfaces()), "openings": opening_report,
               "metadata": metadata_report,
               "context": context_report,
               "checks": checks, "audit_approved": audit_report["approved"],
               "nonconvex_exposed_surfaces_split": split_surfaces,
               "nonconvex_outdoor_walls_split": split_walls}
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    if not audit_report["approved"]:
        raise ValueError(f"OSM geometry audit failed; see {out / 'audit.md'}")
    if project.cfg.get("approved_room_closeout"):
        from bim2osm.closeout import write as write_closeout
        summary["closeout"] = write_closeout(project, osm, out, summary, audit_report)
        (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return {"out": out, "osm": osm, "model": model, "summary": summary}


def render_massing_plan(osm, path: Path, title: str = "COMPILED OSM | COARSE VOLUMES") -> Path:
    """Plan drawn from OSM floor surfaces, with top elevation per compiled space."""
    import pymupdf

    items = []
    for space in osm.getSpaces():
        transform = space.transformation()
        floors = [Polygon([(v.x(), v.y()) for v in transform * s.vertices()])
                  for s in space.surfaces() if s.surfaceType() == "Floor"]
        polygon = unary_union(floors)
        zs = [v.z() for s in space.surfaces() for v in transform * s.vertices()]
        items.append((space.nameString(), polygon, min(zs), max(zs)))
    bounds = unary_union([p for _, p, _, _ in items]).bounds
    x0, y0, x1, y1 = bounds
    page = pymupdf.open()
    sheet = page.new_page(width=1800, height=1400)
    sheet.draw_rect(sheet.rect, color=None, fill=(1, 1, 1))
    sheet.insert_text((35, 45), title, fontsize=28)
    k = min(1650 / (x1 - x0), 1120 / (y1 - y0))
    ox, oy = 80 - x0 * k, 1220 + y0 * k
    colours = [(0.72,0.84,0.96),(0.76,0.91,0.76),(0.96,0.82,0.62),(0.88,0.76,0.94),
               (0.65,0.9,0.9),(0.95,0.72,0.72),(0.85,0.85,0.62),(0.7,0.8,0.7),(0.9,0.8,0.65)]
    for i, (name, polygon, floor, top) in enumerate(items):
        q = [pymupdf.Point(ox + x * k, oy - y * k) for x, y in polygon.exterior.coords]
        sheet.draw_polyline(q, color=(0.1,0.2,0.35), fill=colours[i % len(colours)],
                            fill_opacity=0.55, width=1.5)
        c = polygon.representative_point()
        label = name.replace("P0_", "") + f"\n{floor:.2f}–{top:.2f} m"
        at = pymupdf.Point(ox + c.x * k, oy - c.y * k)
        for j, line in enumerate(label.splitlines()):
            sheet.insert_text((at.x + 4, at.y + j * 16), line, fontsize=12)
    sheet.insert_text((35, 1360), "Geometry read back from building.osm; labels show local floor–top elevations.", fontsize=16)
    sheet.get_pixmap().save(path)
    page.close()
    return path


def render_d23_sections(osm, path: Path, configured_cuts: list[dict] | None = None) -> Path:
    """Vertical cuts drawn only from compiled OSM floor footprints and elevations."""
    import pymupdf
    from shapely.geometry import LineString

    spaces = []
    for space in osm.getSpaces():
        transform = space.transformation()
        floors = [Polygon([(v.x(), v.y()) for v in transform * surface.vertices()])
                  for surface in space.surfaces() if surface.surfaceType() == "Floor"]
        polygon = unary_union(floors)
        zs = [v.z() for surface in space.surfaces() for v in transform * surface.vertices()]
        spaces.append((space.nameString().removesuffix("_Space"), polygon, min(zs), max(zs)))

    doc = pymupdf.open(); page = doc.new_page(width=1800, height=1975)
    page.insert_text((35, 45), "COMPILED OSM | VERTICAL SECTIONS", fontsize=28)
    page.insert_text((35, 72), "All rectangles are intersections with spaces read back from building.osm.", fontsize=12)
    if configured_cuts:
        cuts = [(float(item["x_m"]), item.get("title", f"Section x={item['x_m']} m"))
                for item in configured_cuts]
    else:
        xmin = min(polygon.bounds[0] for _, polygon, _, _ in spaces)
        xmax = max(polygon.bounds[2] for _, polygon, _, _ in spaces)
        cuts = [(xmin + fraction * (xmax - xmin), f"S{index} | x={xmin + fraction * (xmax - xmin):.2f} m")
                for index, fraction in enumerate((.1, .3, .5, .7, .9), start=1)]
    if len(cuts) > 5:
        raise ValueError("review_section_cuts supports at most five cuts per sheet")
    colours = {"AIR": (.86, .90, .94), "OCC": (.55, .80, .92),
               "UNRESOLVED": (.96, .72, .48), "P0": (.65, .82, .62)}
    for index, (x, heading) in enumerate(cuts):
        top = 115 + index * 365
        rect = pymupdf.Rect(55, top, 1745, top + 315)
        page.draw_rect(rect, color=(.65, .65, .65), width=.8)
        page.insert_text((rect.x0 + 12, rect.y0 + 24), heading, fontsize=16)
        hits = []
        line = LineString([(x, -1000), (x, 2000)])
        for name, polygon, z0, z1 in spaces:
            intersection = polygon.intersection(line)
            for segment in getattr(intersection, "geoms", [intersection]):
                if segment.geom_type == "LineString" and segment.length > 1e-6:
                    ys = [point[1] for point in segment.coords]
                    hits.append((name, min(ys), max(ys), z0, z1))
        if not hits:
            continue
        ymin = min(hit[1] for hit in hits); ymax = max(hit[2] for hit in hits)
        zmax = max(hit[4] for hit in hits)
        sx = (rect.width - 70) / (ymax - ymin); sz = (rect.height - 70) / zmax
        for name, y0, y1, z0, z1 in hits:
            box_rect = pymupdf.Rect(rect.x0 + 45 + (y0 - ymin) * sx,
                                    rect.y1 - 25 - z1 * sz,
                                    rect.x0 + 45 + (y1 - ymin) * sx,
                                    rect.y1 - 25 - z0 * sz)
            kind = next((key for key in colours if name.startswith(key)), "P0")
            page.draw_rect(box_rect, color=(.1, .2, .3), fill=colours[kind], fill_opacity=.65, width=.7)
            if box_rect.width > 65 and box_rect.height > 22:
                label = name.replace("OCC_", "").replace("AIR_", "AIR ")
                page.insert_textbox(box_rect, label, fontsize=6.5, align=pymupdf.TEXT_ALIGN_CENTER)
        page.insert_text((rect.x0 + 12, rect.y1 - 8), f"section y range {ymin:.1f}–{ymax:.1f} m | top {zmax:.2f} m", fontsize=8)
    page.get_pixmap(matrix=pymupdf.Matrix(1.3, 1.3), alpha=False).save(path)
    doc.close()
    return path


def _osm_plan_items(osm):
    items = []
    for space in osm.getSpaces():
        transform = space.transformation()
        floors = [Polygon([(v.x(), v.y()) for v in transform * surface.vertices()])
                  for surface in space.surfaces() if surface.surfaceType() == "Floor"]
        polygon = unary_union(floors)
        zs = [v.z() for surface in space.surfaces() for v in transform * surface.vertices()]
        items.append((space.nameString().removesuffix("_Space"), polygon, min(zs), max(zs)))
    return items


def _plan_sheet(items, bounds, title: str, subtitle: str, path: Path, *, summary: dict | None = None) -> None:
    import pymupdf

    x0, y0, x1, y1 = bounds
    doc = pymupdf.open(); page = doc.new_page(width=1800, height=1250)
    page.insert_text((35, 45), title, fontsize=27)
    page.insert_text((35, 72), subtitle, fontsize=11)
    area = pymupdf.Rect(70, 105, 1730, 1190)
    scale = min(area.width / (x1 - x0), area.height / (y1 - y0))
    left = area.x0 + (area.width - (x1 - x0) * scale) / 2
    bottom = area.y1 - (area.height - (y1 - y0) * scale) / 2
    point = lambda x, y: pymupdf.Point(left + (x - x0) * scale, bottom - (y - y0) * scale)
    palette = [(0.72, .84, .96), (.76, .91, .76), (.96, .82, .62), (.88, .76, .94),
               (.65, .90, .90), (.95, .72, .72), (.85, .85, .62), (.70, .80, .70)]
    for index, (name, polygon, floor, top) in enumerate(items):
        clipped = polygon.intersection(box(*bounds))
        for part in getattr(clipped, "geoms", [clipped]):
            if part.geom_type != "Polygon" or part.area <= 1e-8:
                continue
            points = [point(x, y) for x, y in part.exterior.coords]
            page.draw_polyline(points, color=(.08, .18, .32), fill=palette[index % len(palette)],
                               fill_opacity=.58, width=1.0, closePath=True)
            centre = part.representative_point(); at = point(centre.x, centre.y)
            display = name.replace("OCC_", "").replace("AIR_", "AIR ").replace("P0_", "")
            if summary and re.search(summary["regex"], name):
                continue
            if part.area * scale * scale > 1500:
                page.insert_textbox((at.x - 65, at.y - 11, at.x + 65, at.y + 25),
                                    f"{display}\n{floor:.2f}-{top:.2f} m", fontsize=7.5,
                                    align=pymupdf.TEXT_ALIGN_CENTER)
    if summary:
        summary_polygon = box(*summary["bounds"]).intersection(box(*bounds))
        if not summary_polygon.is_empty:
            at = point(summary_polygon.centroid.x, summary_polygon.centroid.y)
            page.insert_textbox((at.x - 75, at.y - 18, at.x + 75, at.y + 22),
                                summary["label"], fontsize=8,
                                align=pymupdf.TEXT_ALIGN_CENTER)
    page.insert_text((35, 1225), "Geometry and elevations read back from building.osm.", fontsize=10)
    page.get_pixmap(matrix=pymupdf.Matrix(1.25, 1.25), alpha=False).save(path)
    doc.close()


def _plan_panel_sheet(items, spec: dict, path: Path) -> None:
    """Render multiple configured plan panels without embedding project coordinates in code."""
    import pymupdf

    panels = spec["panels"]
    doc = pymupdf.open(); page = doc.new_page(width=1800, height=1300)
    page.insert_text((35, 45), spec.get("title", "COMPILED OSM | PLAN DETAILS"), fontsize=27)
    page.insert_text((35, 72), spec.get("subtitle", "Geometry read back from building.osm."), fontsize=11)
    gap = 50; outer = 45; width = (1800 - 2 * outer - gap * (len(panels) - 1)) / len(panels)
    palette = [(0.72, .84, .96), (.76, .91, .76), (.96, .82, .62), (.88, .76, .94),
               (.65, .90, .90), (.95, .72, .72), (.85, .85, .62), (.70, .80, .70)]
    for panel_index, panel in enumerate(panels):
        rect = pymupdf.Rect(outer + panel_index * (width + gap), 105,
                            outer + panel_index * (width + gap) + width, 1260)
        page.draw_rect(rect, color=(.7, .7, .7), width=.8)
        page.insert_text((rect.x0 + 12, rect.y0 + 25), panel.get("title", "Plan"), fontsize=16)
        floor = float(panel["floor_z_m"])
        selected = [item for item in items if abs(item[2] - floor) < 1e-6
                    and (not panel.get("regex") or re.search(panel["regex"], item[0]))]
        if not selected:
            raise ValueError(f"review panel {panel.get('title', panel_index)} selects no spaces")
        bounds = tuple(panel.get("bounds", unary_union([item[1] for item in selected]).bounds))
        x0, y0, x1, y1 = bounds
        area = pymupdf.Rect(rect.x0 + 25, rect.y0 + 45, rect.x1 - 25, rect.y1 - 25)
        scale = min(area.width / (x1 - x0), area.height / (y1 - y0))
        left = area.x0 + (area.width - (x1 - x0) * scale) / 2
        bottom = area.y1 - (area.height - (y1 - y0) * scale) / 2
        point = lambda x, y, left=left, x0=x0, scale=scale, bottom=bottom, y0=y0: pymupdf.Point(
            left + (x - x0) * scale, bottom - (y - y0) * scale)
        for index, (name, polygon, z0, z1) in enumerate(selected):
            page.draw_polyline([point(x, y) for x, y in polygon.exterior.coords],
                               color=(.08, .18, .32), fill=palette[index % len(palette)],
                               fill_opacity=.6, width=1, closePath=True)
            centre = polygon.representative_point(); at = point(centre.x, centre.y)
            label = name.replace("OCC_", "").replace("AIR_", "AIR ")
            page.insert_textbox((at.x - 60, at.y - 12, at.x + 60, at.y + 24),
                                f"{label}\n{z0:.2f}-{z1:.2f} m", fontsize=7,
                                align=pymupdf.TEXT_ALIGN_CENTER)
    page.get_pixmap(matrix=pymupdf.Matrix(1.25, 1.25), alpha=False).save(path)
    doc.close()


def render_d23_plans(osm, out: Path, configured_plans: list[dict] | None = None) -> None:
    """Render configured review plans, or generic plans grouped by floor elevation."""
    items = _osm_plan_items(osm)
    if configured_plans is None:
        floors = sorted({round(item[2], 6) for item in items})
        configured_plans = [{
            "file": "osm-plan.png" if index == 0 else f"osm-plan-{index + 1:02d}.png",
            "title": f"COMPILED OSM | FLOOR Z={floor:.2f} m",
            "floor_z_m": floor,
        } for index, floor in enumerate(floors)]
    for spec in configured_plans:
        if spec.get("panels"):
            _plan_panel_sheet(items, spec, out / spec["file"])
            continue
        floors = spec.get("floor_z_m")
        floors = [float(value) for value in (floors if isinstance(floors, list) else [floors])]
        selected = [item for item in items
                    if any(abs(item[2] - floor) < 1e-6 for floor in floors)
                    and (not spec.get("regex") or re.search(spec["regex"], item[0]))]
        if not selected:
            raise ValueError(f"review plan {spec['file']} selects no spaces")
        bounds = tuple(spec.get("bounds", unary_union([item[1] for item in selected]).bounds))
        _plan_sheet(selected, bounds, spec.get("title", "COMPILED OSM | PLAN"),
                    spec.get("subtitle", "Geometry and elevations read back from building.osm."),
                    out / spec["file"], summary=spec.get("summary"))


def render_d23_before_after(before_osm, after_osm, path: Path) -> Path:
    """Make a vertical-stack correction visible without project-specific coordinates."""
    import pymupdf

    old, new = _osm_plan_items(before_osm), _osm_plan_items(after_osm)
    doc = pymupdf.open(); page = doc.new_page(width=1800, height=1200)
    page.insert_text((35, 45), "VERTICAL STACKS | BEFORE / AFTER", fontsize=27)
    page.insert_text((35, 72), "Geometry and elevations read from the two compiled OSM files.", fontsize=11)

    def plan_panel(rect, heading, items):
        page.draw_rect(rect, color=(.7, .7, .7), width=.8); page.insert_text((rect.x0+12, rect.y0+25), heading, fontsize=15)
        bounds=unary_union([item[1] for item in items]).bounds;x0,y0,x1,y1=bounds;area=pymupdf.Rect(rect.x0+25,rect.y0+45,rect.x1-25,rect.y1-20)
        scale=min(area.width/(x1-x0),area.height/(y1-y0));left=area.x0+(area.width-(x1-x0)*scale)/2;bottom=area.y1-(area.height-(y1-y0)*scale)/2
        point=lambda x,y,left=left,x0=x0,scale=scale,bottom=bottom,y0=y0:pymupdf.Point(left+(x-x0)*scale,bottom-(y-y0)*scale)
        for index,(name,polygon,z0,z1) in enumerate(items):
            page.draw_polyline([point(x,y) for x,y in polygon.exterior.coords],color=(.08,.18,.32),
                               fill=((.72,.84,.96),(.76,.91,.76),(.96,.82,.62),(.88,.76,.94))[index%4],
                               fill_opacity=.6,width=1,closePath=True)
            c=polygon.representative_point();at=point(c.x,c.y)
            if polygon.area*scale*scale>1000: page.insert_textbox((at.x-55,at.y-8,at.x+55,at.y+18),name.replace("AIR_",""),fontsize=6.5,align=1)

    old_air=[item for item in old if item[0].startswith("AIR_")]
    new_air=[item for item in new if item[0].startswith("AIR_")]
    plan_panel(pymupdf.Rect(35,105,850,770),f"BEFORE | {len(old_air)} air spaces",old_air)
    plan_panel(pymupdf.Rect(950,105,1765,770),f"AFTER | {len(new_air)} air spaces",new_air)

    def height_panel(rect, heading, items):
        page.draw_rect(rect,color=(.7,.7,.7),width=.8);page.insert_text((rect.x0+12,rect.y0+25),heading,fontsize=15)
        selected=[item for item in items if item[0].startswith("AIR_")]
        width=(rect.width-70)/len(selected)
        for i,(name,polygon,z0,z1) in enumerate(selected):
            bar=pymupdf.Rect(rect.x0+35+i*width,rect.y1-25-z1*22,rect.x0+35+(i+1)*width,rect.y1-25-z0*22)
            page.draw_rect(bar,color=(.08,.18,.32),fill=(.72,.84,.96),fill_opacity=.65,width=.8)
            page.insert_textbox(bar,name.replace("AIR_",""),fontsize=6.5,align=1)
        page.insert_text((rect.x0+12,rect.y1-8),f"maximum top = {max(item[3] for item in selected):.2f} m",fontsize=9)

    height_panel(pymupdf.Rect(35,820,850,1160),"BEFORE | air-space elevations",old)
    height_panel(pymupdf.Rect(950,820,1765,1160),"AFTER | air-space elevations",new)
    page.get_pixmap(matrix=pymupdf.Matrix(1.25,1.25),alpha=False).save(path);doc.close()
    return path


def render_admin_be_before_after(before_osm, after_osm, path: Path) -> Path:
    """Show source-backed coarse subvolume splits added between two OSM revisions."""
    import pymupdf

    before_items = _osm_plan_items(before_osm); after_items = _osm_plan_items(after_osm)
    added_names = {item[0] for item in after_items} - {item[0] for item in before_items}
    panels = [("BEFORE | coarse parent volumes", before_items),
              (f"AFTER | {len(added_names)} source-backed subvolumes", after_items)]
    doc = pymupdf.open(); page = doc.new_page(width=1800, height=1050)
    page.insert_text((35, 45), "COARSE SUBVOLUMES | BEFORE / AFTER", fontsize=27)
    page.insert_text((35, 72), "Footprints and elevations read back from the two compiled OSM files.", fontsize=11)
    bounds = unary_union([item[1] for item in after_items]).bounds; x0, y0, x1, y1 = bounds
    for index, (heading, items) in enumerate(panels):
        rect = pymupdf.Rect(35 + index * 885, 105, 860 + index * 885, 995)
        page.draw_rect(rect, color=(.7, .7, .7), width=.8)
        page.insert_text((rect.x0 + 12, rect.y0 + 25), heading, fontsize=15)
        area = pymupdf.Rect(rect.x0 + 20, rect.y0 + 45, rect.x1 - 20, rect.y1 - 30)
        scale = min(area.width / (x1 - x0), area.height / (y1 - y0))
        left = area.x0 + (area.width - (x1 - x0) * scale) / 2
        bottom = area.y1 - (area.height - (y1 - y0) * scale) / 2
        point = lambda x, y, left=left, bottom=bottom, scale=scale: pymupdf.Point(
            left + (x - x0) * scale, bottom - (y - y0) * scale)
        selected = [item for item in items if abs(item[2]) < 1e-6]
        for name, polygon, z0, z1 in selected:
            added = name in added_names
            fill = (.35, .70, .95) if added else (.88, .88, .88)
            page.draw_polyline([point(x, y) for x, y in polygon.exterior.coords],
                               color=(.12, .20, .28), fill=fill, fill_opacity=.72, width=.8,
                               closePath=True)
            if added:
                centre = polygon.representative_point(); at = point(centre.x, centre.y)
                label = name.removeprefix("P0_").replace("_", " ") + f"\n{polygon.area:.1f} m2\n{z0:.1f}-{z1:.1f} m"
                page.insert_textbox((at.x - 55, at.y - 22, at.x + 55, at.y + 28), label,
                                    fontsize=6.5, align=pymupdf.TEXT_ALIGN_CENTER)
    page.insert_text((35, 1030), "Grey = existing spaces; blue = added source-backed subvolumes.", fontsize=10)
    page.get_pixmap(matrix=pymupdf.Matrix(1.25, 1.25), alpha=False).save(path)
    doc.close()
    return path


def render(project, result: dict, group: dict, path: Path) -> None:
    """Original contours beside simple rectangles on the same PDF view, plus a planar elevation key."""
    import pymupdf as pdf

    from bim2osm.pdfplan import PT

    cfg = project.cfg
    view = {**cfg["views"][group["view"]], **group.get("view_override", {})}
    source = pdf.open(project.root / cfg["pdf"])
    page = source[int(view.get("page", cfg.get("page", 0)))]
    clip = pdf.Rect(view["bbox_pt"])
    pix = page.get_pixmap(clip=clip, matrix=pdf.Matrix(0.7, 0.7))
    doc = pdf.open()
    sheet = doc.new_page(width=2800, height=1300)
    sheet.insert_text((25, 35), group["title"], fontsize=26)
    sheet.insert_text((25, 70), "BEFORE: source contours | AFTER: simple energetic outlines, straight edges and flat roofs", fontsize=18)
    k = PT * float(view["scale"])
    ox, oy = view["origin_pt"]
    elements = [e for e in result["elements"] if e["id"] in group["elements"]]
    palette = [(0, 0.35, 0.9), (0, 0.6, 0.25), (0.95, 0.5, 0), (0.6, 0.2, 0.8), (0, 0.6, 0.7), (0.7, 0.3, 0.1)]
    for panel in range(2):
        area = pdf.Rect(25 + panel * 1400, 120, 1370 + panel * 1400, 1080)
        ratio = min(area.width / pix.width, area.height / pix.height)
        iw, ih = pix.width * ratio, pix.height * ratio
        left, top = area.x0 + (area.width - iw) / 2, area.y0 + (area.height - ih) / 2
        image_rect = pdf.Rect(left, top, left + iw, top + ih)
        sheet.insert_image(image_rect, pixmap=pix)
        sheet.draw_rect(image_rect, fill=(1, 1, 1), color=None, fill_opacity=0.65)
        def point(x, y, left=left, top=top, iw=iw, ih=ih):
            return pdf.Point(left + (x / k + ox - clip.x0) * iw / clip.width,
                             top + (oy - y / k - clip.y0) * ih / clip.height)
        for i, e in enumerate(elements):
            color = palette[i % len(palette)]
            g = shape(e["source_geometry"] if panel == 0 else e["polygon"])
            if panel == 0 and "bounds" in e:
                g = g.intersection(box(*e["bounds"]))
            for p in ([g] if g.geom_type == "Polygon" else getattr(g, "geoms", [])):
                if p.geom_type != "Polygon":
                    continue
                drawing = sheet.new_shape()
                for ring in [p.exterior, *p.interiors]:
                    drawing.draw_polyline([point(x, y) for x, y in ring.coords])
                drawing.finish(color=color, fill=color if panel else None, width=2 if panel else 0.8,
                               fill_opacity=0.15, even_odd=True)
                drawing.commit()
            if panel:
                c = shape(e["polygon"]).representative_point()
                q = point(c.x, c.y)
                sheet.insert_text((q.x + 4, q.y), e["id"], fontsize=12, color=color)
    for i, e in enumerate(elements):
        sheet.insert_text((30 + (i % 3) * 925, 1130 + (i // 3) * 45),
                          f"{e['id']}: {e['vertices']} corners | {e['area_m2']:.1f} m2 | z={e['z_m']:.2f} m", fontsize=17)
    sheet.insert_text((25, 1260), "Draft only. Flat roof elevations are declared assumptions; no source A or OSM changed.", fontsize=17)
    sheet.get_pixmap().save(path)
    doc.close()
