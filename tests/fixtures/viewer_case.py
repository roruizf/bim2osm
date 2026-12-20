"""A small project with two delivered revisions, for the final 3D viewer: two storeys of two rooms (the line between the
rooms is at x = 11.0 below and 11.05 above: a strip of 0.05 m of the floor between them, G7), a window, a door, shades; what the
compile and the checks record beside it (mapping.csv, audit.json, openings-source.csv, coverage of envelope-check)."""

import csv
import hashlib
import json
import math
from pathlib import Path

NAME = "demo"
GUID = {"window": "0guid-of-the-window-00", "door": "0guid-of-the-door-0000", "shade": "0guid-of-the-screen-00", "wall": "0guid-of-a-wall-000000",
        "space": "0guid-of-an-IfcSpace-0", "hatch": "0guid-of-the-hatch-000"}


def points(*ps):
    import openstudio

    return openstudio.Point3dVector([openstudio.Point3d(*p) for p in ps])


def model(split_above=11.05, window=(3.0, 5.0), screens=(6.0, 14.0), tau=0.4, swap=False):
    """The OSM. `swap`: the same model drawn in another order (other names and handles of openings and spaces)."""
    import openstudio

    m = openstudio.model.Model()
    m.getBuilding().setNorthAxis(20.0)
    rooms = [("N00", "0.01-Office", 0, 11.0, 0.0), ("N00", "0.02-Store", 11.0, 22, 0.0),
             ("N01", "1.01-Office", 0, split_above, 3.0), ("N01", "1.02-Store", split_above, 22, 3.0)]
    stories, types = {}, {}
    for n, z in (("N00", 0.0), ("N01", 3.0)):
        stories[n] = openstudio.model.BuildingStory(m)
        stories[n].setName(n)
        stories[n].setNominalZCoordinate(z)
        stories[n].setNominalFloortoFloorHeight(3.0)
    for n, rgb in (("Office", (127, 179, 230)), ("Storage", (180, 160, 120))):
        types[n] = openstudio.model.SpaceType(m)
        types[n].setName(n)
        c = openstudio.model.RenderingColor(m)
        for setter, v in zip((c.setRenderingRedValue, c.setRenderingGreenValue, c.setRenderingBlueValue), rgb, strict=True):
            setter(v)
        types[n].setRenderingColor(c)
    for lv, name, x0, x1, z in (reversed(rooms) if swap else rooms):
        sp = openstudio.model.Space.fromFloorPrint(points((x0, 0, 0), (x0, 10, 0), (x1, 10, 0), (x1, 0, 0)), 3.0, m).get()
        sp.setZOrigin(z)
        sp.setName(name)
        sp.setBuildingStory(stories[lv])
        sp.setSpaceType(types["Office" if "Office" in name else "Storage"])
        zone = openstudio.model.ThermalZone(m)
        zone.setName("TZ-" + name)
        sp.setThermalZone(zone)
    spaces = openstudio.model.SpaceVector(sorted(m.getSpaces(), key=lambda s: s.nameString()))
    openstudio.model.intersectSurfaces(spaces)
    openstudio.model.matchSurfaces(spaces)
    for s in m.getSurfaces():  # the names the naming step gives
        z = [v.z() for v in s.space().get().transformation() * s.vertices()]
        if s.outsideBoundaryCondition() != "Surface":
            s.setOutsideBoundaryCondition("Ground" if s.surfaceType() == "Floor" and max(z) < 1e-6 else "Outdoors")
    for sp in m.getSpaces():
        for k, s in enumerate(sorted(sp.surfaces(), key=lambda s: (s.surfaceType(), round(s.grossArea(), 3), round(s.azimuth(), 3), [round(v.x(), 3) for v in s.vertices()]))):
            s.setName(f"{sp.nameString()}_{s.surfaceType()}_{s.outsideBoundaryCondition()}_{k + 1}")
    south = wall(m, "0.01-Office", 180)
    a, b = window
    boxes = [((a, 1.0, b, 2.0), "FixedWindow"), ((6.0, 0.02, 7.0, 2.1), "Door")]  # a door 2 cm off the floor line (G8)
    for n, ((x0, z0, x1, z1), kind) in enumerate(reversed(boxes) if swap else boxes):
        w = openstudio.model.SubSurface(points((x0, 0, z1), (x0, 0, z0), (x1, 0, z0), (x1, 0, z1)), m)
        w.setSubSurfaceType(kind)
        w.setSurface(south)
        w.setName(f"{south.nameString()}_{kind}_{n + 1}")
    sch = openstudio.model.ScheduleConstant(m)
    sch.setValue(tau)
    g = openstudio.model.ShadingSurfaceGroup(m)
    g.setShadingSurfaceType("Building")
    for n, x in enumerate(screens):
        s = openstudio.model.ShadingSurface(points((x, -1, 3), (x, -1, 0.5), (x + 2, -1, 0.5), (x + 2, -1, 3)), m)
        s.setName(f"IFC-{700 + n}-screen-1a")
        s.setTransmittanceSchedule(sch)
        s.setShadingSurfaceGroup(g)
    return m


def wall(m, space, azimuth):
    return max((s for s in m.getSurfaces() if s.surfaceType() == "Wall" and s.space().get().nameString() == space and s.outsideBoundaryCondition() == "Outdoors"
                and abs(math.degrees(s.azimuth()) - azimuth) < 1), key=lambda s: s.grossArea())


def save(m, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    m.save(str(path), True)
    return path


def _table(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def records(m, osm: Path, root: Path) -> None:
    """What the compile and the checks write beside the OSM."""
    from bim2osm import audit, ifc_map

    folder = osm.parent
    checks = [audit.check_near_vertices(m), audit.check_small(m), audit.check_openings(m)]
    (folder / "audit.json").write_text(json.dumps({"approved": True, "checks": checks}))
    empty = dict.fromkeys(ifc_map.COLUMNS, "")
    sub = {s.subSurfaceType(): s for s in m.getSubSurfaces()}
    rows = [{**empty, "osm_object": "SubSurface", "osm_name": sub["FixedWindow"].nameString(), "ifc_guid": GUID["window"], "ifc_id": "41", "ifc_class": "IfcWindow",
             "ifc_name": "Window A", "ifc_type": "W1", "how": "placed from the IFC element", "share": "1.0", "source_file": "a.ifc"},
            {**empty, "osm_object": "SubSurface", "osm_name": sub["Door"].nameString(), "ifc_guid": GUID["door"], "ifc_id": "42", "ifc_class": "IfcDoor",
             "ifc_name": "Door B", "how": "placed from the IFC element", "share": "0.98", "source_file": "a.ifc"},
            {**empty, "osm_object": "Surface", "osm_name": wall(m, "0.01-Office", 180).nameString(), "ifc_guid": GUID["wall"], "ifc_id": "44", "ifc_class": "IfcWall",
             "ifc_name": "Wall C", "how": "body on the surface", "share": "0.97", "source_file": "a.ifc"},
            {**empty, "osm_object": "Space", "osm_name": "0.01-Office", "ifc_guid": GUID["space"], "ifc_class": "IfcSpace", "ifc_name": "01 OFFICE",
             "how": "IfcSpace in the space", "share": "1.0", "note": "programme R-N00-01 Office 01"}]
    mapped = {r["osm_name"] for r in rows}
    rows += [{**empty, "osm_object": "ShadingSurface", "osm_name": s.nameString(), "ifc_guid": GUID["shade"], "ifc_id": "43", "ifc_class": "IfcCurtainWall",
              "ifc_name": "Screen D", "how": "shade of the IFC element (screen)", "share": "1.0", "source_file": "a.ifc"} for s in m.getShadingSurfaces()]
    rows += [{**empty, "osm_object": "Surface", "osm_name": s.nameString(), "how": "none",
              "note": ifc_map.REASONS["interior_slab" if s.surfaceType() != "Wall" else "interior_wall"]} for s in m.getSurfaces() if s.nameString() not in mapped]
    for r in rows:
        hit = next((x for x in [*m.getSubSurfaces(), *m.getSurfaces(), *m.getSpaces(), *m.getShadingSurfaces()] if x.nameString() == r["osm_name"]), None)
        r["osm_handle"] = str(hit.handle())
    _table(folder / "mapping.csv", rows)
    row = {"ifc_id": "41", "ifc_guid": GUID["window"], "status": "compiled", "ifc_area_m2": "2.05", "model_area_m2": "2.0", "why": "", "name": "Window A",
           ifc_map.FINAL: sub["FixedWindow"].nameString()}
    _table(folder / "openings-source.csv", [row, {**dict.fromkeys(row, ""), "ifc_id": "99", "ifc_guid": GUID["hatch"], "status": "unresolved",
                                                  "why": "a door in a roof (hatch): not modelled", "name": "Hatch E"}])
    env = root / "_work" / "agent" / "envelope"
    host = wall(m, "0.01-Office", 180).nameString()
    _table(env / "openings.csv", [{"surface": host, "space": "0.01-Office", "story": "N00", "ifc_ids": "41", "ifc_names": "Window A", "ifc_area_m2": "2.05",
                                   "model_area_m2": "2.0", "covered": "0.976", "status": "ok"}])
    _table(env / "shading.csv", [{"ifc_id": "43", "cls": "IfcCurtainWall", "name": "Screen D", "storey": "N00", "covered_share": "0.6", "status": "partial"}])
    (env / "summary.json").write_text(json.dumps({"osm": str(osm), "osm_sha256": hashlib.sha256(osm.read_bytes()).hexdigest()}))
    programme = root / "F1-understand" / "1.1-programme" / "programme.csv"
    _table(programme, [{"id": "R-N00-01", "display_name": "Office 01", "storey": "N00", "candidate_type": "Office", "net_area_m2": "104.5"}])


def project(root: Path, lang: str | None = None, recorded: bool = True):
    """Format 1 project with F3.1 r1 and r2 (r2: window wider, one screen moved, other transmittance)."""
    from bim2osm.extract import Project

    root.mkdir(parents=True, exist_ok=True)
    (root / "project.json").write_text(json.dumps({"name": NAME, "layout": 1, "north_axis": 20.0, "levels": [], **({"ui_language": lang} if lang else {})}))
    (root / "_work" / "B").mkdir(parents=True, exist_ok=True)
    p = Project.load(root)
    revs = p.layout.revisions("3.1")
    save(model(), revs / "r1" / f"{NAME}.osm")
    m = model(window=(3.0, 5.6), screens=(6.0, 17.0))
    osm = save(m, revs / "r2" / f"{NAME}.osm")
    if recorded:
        records(m, osm, root)
    return p
