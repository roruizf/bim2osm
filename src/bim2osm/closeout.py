"""Reviewable closeout artefacts for an approved-room OSM.

The module adds only semantics declared in project configuration, then writes model lists, a bundled
review-sheet PDF and a concise report.  Loads, schedules, constructions and HVAC are intentionally
outside this geometry closeout.
"""

from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path


def apply_metadata(project, osm) -> dict:
    """Apply configured stories, space types, one-zone-per-space and OS:Site metadata."""
    import openstudio

    cfg = project.cfg["approved_room_closeout"]
    # Honeybee/OpenStudio conversion may create provisional containers. Replace them rather than
    # leaving orphan stories, types or zones beside the configured closeout metadata.
    for item in list(osm.getThermalZones()) + list(osm.getBuildingStorys()) + list(osm.getSpaceTypes()):
        item.remove()
    stories = {}
    for item in cfg["stories"]:
        story = openstudio.model.BuildingStory(osm)
        story.setName(item["name"]); story.setNominalZCoordinate(float(item["z_m"]))
        stories[float(item["z_m"])] = story
    types = {}
    for rule in cfg["space_type_rules"]:
        space_type = openstudio.model.SpaceType(osm); space_type.setName(rule["name"])
        types[rule["name"]] = space_type
    unmatched = []
    for space in osm.getSpaces():
        raw = space.nameString().removesuffix("_Space")
        transform = space.transformation()
        z0 = min(v.z() for surface in space.surfaces() for v in transform * surface.vertices())
        story_z = min(stories, key=lambda z: abs(z - z0))
        if abs(story_z - z0) > 1e-4:
            raise ValueError(f"{raw}: no configured story at z={z0}")
        space.setBuildingStory(stories[story_z])
        match = next((rule for rule in cfg["space_type_rules"] if re.search(rule["regex"], raw)), None)
        if match is None:
            unmatched.append(raw)
        else:
            space.setSpaceType(types[match["name"]])
        zone = openstudio.model.ThermalZone(osm); zone.setName(f"TZ-{raw}"); space.setThermalZone(zone)
    if unmatched:
        raise ValueError(f"spaces without a configured space type: {unmatched}")
    site_cfg = project.cfg.get("site", {})
    site = osm.getSite()
    if "lat" in site_cfg: site.setLatitude(float(site_cfg["lat"]))
    if "lon" in site_cfg: site.setLongitude(float(site_cfg["lon"]))
    if "elevation_m" in site_cfg: site.setElevation(float(site_cfg["elevation_m"]))
    return {"stories": len(stories), "space_types": len(types),
            "thermal_zones": len(osm.getThermalZones()), "site_from_ifc": bool(site_cfg)}


def _world(surface):
    space = surface.space() if hasattr(surface, "space") else surface.surface().get().space()
    transform = space.get().transformation()
    return [(v.x(), v.y(), v.z()) for v in transform * surface.vertices()]


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else ["empty"])
        writer.writeheader(); writer.writerows(rows)


def write_lists(osm, out: Path) -> dict:
    """Write model-native lists without requiring the plan-workbook C6 naming route."""
    from bim2osm.audit import _normal, _orientation

    folder = out / "lists"; folder.mkdir(exist_ok=True)
    north = osm.getBuilding().northAxis()
    spaces = []
    for space in sorted(osm.getSpaces(), key=lambda item: item.nameString()):
        transform = space.transformation()
        zs = [v.z() for surface in space.surfaces() for v in transform * surface.vertices()]
        spaces.append({
            "Space": space.nameString(),
            "Story": space.buildingStory().get().nameString(),
            "Space Type": space.spaceType().get().nameString(),
            "Thermal Zone": space.thermalZone().get().nameString(),
            "Floor Area (m2)": round(space.floorArea(), 2), "Volume (m3)": round(space.volume(), 2),
            "Floor Z (m)": round(min(zs), 2), "Top Z (m)": round(max(zs), 2),
        })
    surfaces = []; subsurfaces = []
    for surface in sorted(osm.getSurfaces(), key=lambda item: item.nameString()):
        points = _world(surface); normal = _normal(points)
        wall = surface.surfaceType() == "Wall"
        orientation = _orientation(normal, north) if wall else ""
        azimuth = round((math.degrees(math.atan2(normal[0], normal[1])) + north) % 360, 1) if wall else ""
        surfaces.append({
            "Surface": surface.nameString(), "Space": surface.space().get().nameString(),
            "Type": surface.surfaceType(), "Boundary": surface.outsideBoundaryCondition(),
            "Orientation": orientation, "Azimuth (deg)": azimuth,
            "Gross Area (m2)": round(surface.grossArea(), 2), "Net Area (m2)": round(surface.netArea(), 2),
            "Subsurfaces": len(surface.subSurfaces()),
        })
        for sub in sorted(surface.subSurfaces(), key=lambda item: item.nameString()):
            subsurfaces.append({
                "Subsurface": sub.nameString(), "Host Surface": surface.nameString(),
                "Space": surface.space().get().nameString(), "Type": sub.subSurfaceType(),
                "Orientation": orientation, "Area (m2)": round(sub.grossArea(), 2),
            })
    zones = [{"Thermal Zone": zone.nameString(), "Spaces": ";".join(
        sorted(space.nameString() for space in zone.spaces()))} for zone in sorted(
            osm.getThermalZones(), key=lambda item: item.nameString())]
    for name, rows in (("spaces", spaces), ("surfaces", surfaces),
                       ("subsurfaces", subsurfaces), ("thermal-zones", zones)):
        _write_csv(folder / f"{name}.csv", rows)
    return {"spaces": len(spaces), "surfaces": len(surfaces),
            "subsurfaces": len(subsurfaces), "thermal_zones": len(zones)}


def bundle_sheets(project, out: Path) -> Path:
    """Bundle every configured PNG review sheet, including vertical sections, into one PDF."""
    import pymupdf

    configured = project.cfg["approved_room_closeout"]["required_review_sheets"]
    missing = [name for name in configured if not (out / name).exists()]
    if missing:
        raise ValueError(f"missing required review sheets: {missing}")
    document = pymupdf.open()
    for name in configured:
        image = pymupdf.open(out / name)
        source = image[0].rect
        page = document.new_page(width=source.width, height=source.height)
        page.insert_image(page.rect, filename=str(out / name))
        image.close()
    path = out / "review-sheets.pdf"; document.save(path); document.close()
    return path


def write_report(project, osm, out: Path, summary: dict, audit_report: dict, lists: dict) -> Path:
    """Write a concise source/assumption/result report in Markdown and PDF."""
    import pymupdf

    opening = summary.get("openings") or {}
    context = summary.get("context") or {}
    cfg = project.cfg["approved_room_closeout"]
    top_z = max(v.z() for space in osm.getSpaces() for surface in space.surfaces()
                for v in space.transformation() * surface.vertices())
    opening_cfg = project.cfg.get("ifc_openings", {})
    clearance_mm = float(opening_cfg.get("roof_edge_margin_m", 0.0)) * 1000
    assumptions = cfg.get("report_assumptions", [
        "Geometry comes from the configured source files and recorded transformations.",
        "Any reference model is comparison-only unless the private project configuration says otherwise.",
        "Future or unresolved areas retain only source-backed coarse volumes; no room layout is invented.",
        f"Roofs use energy-model surfaces. Roof openings use a configured host-edge clearance of {clearance_mm:g} mm.",
    ])
    lines = [
        f"# {cfg.get('report_title', 'Geometry closeout report')}", "", "## Result", "",
        f"- {len(osm.getSpaces())} spaces, {len(osm.getSurfaces())} surfaces and {len(osm.getSubSurfaces())} subsurfaces.",
        f"- {lists['thermal_zones']} reversible one-space thermal zones; no loads, schedules or HVAC inferred.",
        f"- Geometry audit: {'APPROVED' if audit_report['approved'] else 'FAILED'}.",
        f"- IFC opening objects: {opening.get('source_objects', 0)}; compiled: {opening.get('compiled_source_objects', 0)}; unresolved: {opening.get('unresolved_source_objects', 0)}.",
        f"- Maximum model elevation: {top_z:.2f} m.", "", "## Sources and assumptions", "",
        *[f"- {item}" for item in assumptions],
        f"- Site/context: configured site registration; {context.get('neighbours', 0)} Overture neighbours retained as OS:Site shading buildings.",
        f"- Context heights: {context.get('height_assumed', 0)} neighbour heights assumed from the configured footprint-area rules.",
        "", "## Deliverables", "",
        "- building.osm", "- audit.md / audit.json", "- lists/*.csv", "- review-sheets.pdf",
        "- osm-sections.png (mandatory vertical-section sheet)", "- openings-source.csv / openings-source.json",
        "- osm-context.png",
    ]
    markdown = out / "FINAL-REPORT.md"; markdown.write_text("\n".join(lines) + "\n")
    doc = pymupdf.open(); page = doc.new_page(width=595, height=842)
    y = 45
    for line in lines:
        if line.startswith("# "):
            page.insert_text((40, y), line[2:], fontsize=18); y += 30
        elif line.startswith("## "):
            y += 8; page.insert_text((40, y), line[3:], fontsize=13); y += 23
        elif line:
            text = line.removeprefix("- ")
            prefix = "- " if line.startswith("- ") else ""
            rect = pymupdf.Rect(48, y - 11, 555, y + 32)
            used = page.insert_textbox(rect, prefix + text, fontsize=9, lineheight=1.25)
            y += max(18, 43 - max(used, 0))
        else:
            y += 5
        if y > 790:
            page = doc.new_page(width=595, height=842); y = 45
    doc.save(out / "FINAL-REPORT.pdf"); doc.close()
    return markdown


def write(project, osm, out: Path, summary: dict, audit_report: dict) -> dict:
    lists = write_lists(osm, out)
    sheets = bundle_sheets(project, out)
    report = write_report(project, osm, out, summary, audit_report, lists)
    result = {"lists": lists, "sheets": str(sheets), "report": str(report)}
    (out / "closeout.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
