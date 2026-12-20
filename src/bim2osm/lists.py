"""Model lists: rooms, spaces, surfaces and subsurfaces of work/B/building.osm as CSV.

- rooms.csv: one row per drawn room, columns of the base-model workbook ("Rooms" sheet) plus
  traceability to the plan: net area between the drawn wall faces (`Plan Net`) next to the model area
  (to wall axes / outer facade face) and how the room came out of the plan (`Origin`);
- spaces.csv: geometric columns of the workbook "Spaces" sheet (loads are out of scope);
- surfaces.csv / subsurfaces.csv: every surface and opening with boundary, orientation and areas.

Names, stories and space types come from the C6 compile (bim2osm.naming): codes <story>.<nn> with the base
floor as story 0, spaces <code>-<Name>; space types are a generic proposal until the modeller defines uses.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path

import shapely
from shapely import affinity
from shapely.geometry import Polygon
from shapely.ops import unary_union

from bim2osm import atomic
from bim2osm.layout import plans_of, schema_of

ROOM_COLS = ["Code", "Name", "Surface (m²)", "Story", "Full Name", "Space", "Space Type",
             "Plan Net (m²)", "Diff (%)", "Origin", "Space Type Rule",
             "IFC space", "Programme Net (m²)", "Model (m²)", "Model vs programme (%)"]  # last four: IFC route
# "Model vs programme (%)" compares net to net: the room's Plan Net against the IFC net area of its spaces
ROOM_KEY = "_room"  # the integrated room id (N01_R07) of a row: used inside, never written (2026-11-26)
SPACE_COLS = ["Space", "Story", "SpaceType", "Thermal Zone", "Floor Area {m2}", "Ceiling Height {m}", "Volume {m3}"]
SURFACE_COLS = ["Surface", "Space", "Story", "Type", "Boundary", "Adjacent Surface", "Adjacent Space",
                "Orientation", "Azimuth {deg}", "Tilt {deg}", "Gross Area {m2}", "Window Area {m2}",
                "Door Area {m2}", "Net Area {m2}"]
SUBSURFACE_COLS = ["SubSurface", "Surface", "Space", "Story", "Type", "Orientation", "Azimuth {deg}",
                   "Width {m}", "Height {m}", "Sill {m}", "Head {m}", "Area {m2}"]


def _origin(source: str, fixed: bool) -> str:
    if fixed:
        return "plan (fixed: shaft or void)"
    if source.startswith("stacked from "):
        lv, r = source.removeprefix("stacked from ").rsplit("_", 1)
        return f"copied from {lv} ({r})"
    tags = [t for t in ("aligned", "edge") if f"({t})" in source]
    base = source.split(" (")[0]
    what = f"merged {base}" if "+" in base else "plan"
    return what + "".join({"aligned": ", aligned to lower/upper level", "edge": ", ended on a line"}[t] for t in tags)


def plan_free(project, level: str, region: Polygon):
    """Free area between the drawn wall strokes of `level` inside `region` (same frame as the model)."""
    import pymupdf

    from bim2osm.pdfplan import PT, _segments
    from bim2osm.rooms import DOOR_MAX_M, door_strokes, wall_mass

    cfg = project.cfg
    zcfg = {"widths": [0.51], "door_m": 1.4, **{k: v for k, v in cfg.get("rooms", {}).items() if k != "by_level"},
            **cfg.get("rooms", {}).get("by_level", {}).get(level, {})}
    A = json.loads((plans_of(project.work) / "levels.json").read_text())[level]
    view = cfg["views"][level]
    k = PT * float(view["scale"])
    dx, dy = A["frame_shift"][:2]
    page = pymupdf.open(project.root / cfg["pdf"])[int(view.get("page", cfg.get("page", 0)))]  # each storey on its own sheet
    segs = [affinity.translate(affinity.scale(s, k, k, origin=(0, 0)), dx, dy)
            for s in _segments(page, view["bbox_pt"], zcfg["widths"])]
    segs = [s for s in segs if s.intersects(region)]
    doors = door_strokes(page, view, zcfg, k, dx, dy, region)
    door_max = float(zcfg.get("door_max_m", DOOR_MAX_M))
    # the walls of a plan do not change between closes: kept by what they are made of (strokes, doors, parameters)
    key = hashlib.sha256(json.dumps([[s.wkb_hex for s in segs], [d.wkb_hex for d in doors], zcfg["door_m"], door_max]).encode()).hexdigest()[:16]
    cache = schema_of(project.work) / "cache" / f"walls-{level}-{key}.wkb"
    if cache.exists():
        mass = shapely.from_wkb(cache.read_bytes())
    else:
        mass = wall_mass(segs, float(zcfg["door_m"]), doors=doors, door_max_m=door_max)  # doorways as in `rooms`
        cache.parent.mkdir(exist_ok=True)
        for old in cache.parent.glob(f"walls-{level}-*.wkb"):  # one per storey: the last
            old.unlink()
        atomic.write_bytes(cache, shapely.to_wkb(mass))
    return region.difference(mass)


def tables(project, osm) -> dict[str, list[dict]]:
    from bim2osm.audit import _normal, _orientation, _world
    from bim2osm.rooms import room_polygon
    from bim2osm.schema import space_footprint

    out = schema_of(project.work)
    names = json.loads((out / "levels.json").read_text()).get("names")
    if not names:
        raise ValueError("the compiled building.osm has no workbook names: compile the full model (bim2osm run <project> --from 5)")
    north = osm.getBuilding().northAxis()
    spaces = {sp.nameString(): sp for sp in osm.getSpaces()}
    story_of = {sp.nameString(): sp.buildingStory().get().nameString() for sp in spaces.values()}
    records = {}
    for lv in project.cfg["levels"]:
        f = out / f"{lv['name']}-rooms.json"
        if f.exists():
            records.update({z["name"]: z for z in json.loads(f.read_text())["rooms"]})
    rooms, space_rows = [], []
    polys_all: dict[str, tuple[str, Polygon]] = {}
    for lv in project.cfg["levels"]:
        mine = [r for r in names if r["level"] == lv["name"]]
        if not mine:
            continue
        polys = {r["room"]: room_polygon(records[r["room"]]) if r["room"] in records
                 else space_footprint(spaces[r["space"]]) for r in mine}
        polys_all.update({r["room"]: (lv["name"], polys[r["room"]]) for r in mine})
        env = Polygon(json.loads((out / "levels.json").read_text())["envelopes"][lv["name"]])
        free = plan_free(project, lv["name"], unary_union([env] + [polys[r["room"]] for r in mine
                                                                    if r["room"] not in records]))
        for r in mine:
            sp, rid = spaces[r["space"]], r["room"]
            area = sp.floorArea()
            net = free.intersection(polys[rid]).area
            rec = records.get(rid)
            if rec:
                origin = _origin(rec.get("source", ""), rec.get("fixed", False))
            elif "_" in rid:
                origin = "separate area of the plan (" + rid.split("_", 1)[1].replace("_", " ").lower() + ")"
            else:
                origin = "level envelope (one space per level)"
            st = sp.spaceType().get().nameString() if sp.spaceType().is_initialized() else ""
            rooms.append({"Code": r["code"], "Name": r["name"], "Surface (m²)": round(area, 2), "Story": r["story"],
                          "Full Name": r["space"], "Space": r["space"], "Space Type": st,
                          "Plan Net (m²)": round(net, 2), "Diff (%)": round(100 * (area - net) / net, 1) if net else "",
                          "Origin": origin, "Space Type Rule": r["rule"], ROOM_KEY: rid})
            zone = sp.thermalZone().get().nameString() if sp.thermalZone().is_initialized() else ""
            space_rows.append({"Space": r["space"], "Story": r["story"], "SpaceType": st, "Thermal Zone": zone,
                               "Floor Area {m2}": round(area, 2), "Ceiling Height {m}": r["height"],
                               "Volume {m3}": round(sp.volume(), 2)})
    from bim2osm.naming import programme_check

    check = programme_check(project, polys_all, net_b={r[ROOM_KEY]: r["Plan Net (m²)"] for r in rooms})
    for row in rooms:  # each room against the IFC spaces of the programme (empty without spaces.json)
        c = check["rooms"].get(row[ROOM_KEY], {})
        row.update({"IFC space": c.get("ifc", ""), "Programme Net (m²)": c.get("net") if c.get("net") is not None else "",
                    "Model (m²)": c.get("b", ""), "Model vs programme (%)": c.get("pct") if c.get("pct") is not None else ""})
    surfaces, subs = [], []
    for s in sorted(osm.getSurfaces(), key=lambda s: s.nameString()):
        sp = s.space().get()
        story = story_of[sp.nameString()]
        pts = _world(s)
        n = _normal(pts)
        wall = s.surfaceType() == "Wall"
        orient = _orientation(n, north) if wall else ""
        az = round((math.degrees(math.atan2(n[0], n[1])) + north) % 360, 1) if wall else ""
        adj = s.adjacentSurface().get() if s.adjacentSurface().is_initialized() else None
        win = sum(x.grossArea() for x in s.subSurfaces() if "Window" in x.subSurfaceType())
        door = sum(x.grossArea() for x in s.subSurfaces() if "Door" in x.subSurfaceType())
        surfaces.append({"Surface": s.nameString(), "Space": sp.nameString(), "Story": story,
                         "Type": s.surfaceType(), "Boundary": s.outsideBoundaryCondition(),
                         "Adjacent Surface": adj.nameString() if adj else "",
                         "Adjacent Space": adj.space().get().nameString() if adj else "",
                         "Orientation": orient, "Azimuth {deg}": az, "Tilt {deg}": round(math.degrees(s.tilt()), 1),
                         "Gross Area {m2}": round(s.grossArea(), 2), "Window Area {m2}": round(win, 2),
                         "Door Area {m2}": round(door, 2), "Net Area {m2}": round(s.netArea(), 2)})
        if not s.subSurfaces():
            continue
        z0 = min(p[2] for p in pts)
        for x in sorted(s.subSurfaces(), key=lambda x: x.nameString()):
            q = _world(x)
            zs = [p[2] for p in q]
            h = max(zs) - min(zs)
            subs.append({"SubSurface": x.nameString(), "Surface": s.nameString(), "Space": sp.nameString(),
                         "Story": story, "Type": x.subSurfaceType(), "Orientation": orient, "Azimuth {deg}": az,
                         "Width {m}": round(x.grossArea() / h, 2) if h else "", "Height {m}": round(h, 2),
                         "Sill {m}": round(min(zs) - z0, 2), "Head {m}": round(max(zs) - z0, 2),
                         "Area {m2}": round(x.grossArea(), 2)})
    return {"rooms": rooms, "spaces": space_rows, "surfaces": surfaces, "subsurfaces": subs, "programme": check}


def write(project, osm_path: Path | None = None) -> dict[str, Path]:
    import openstudio

    out = schema_of(project.work)
    path = osm_path or out / "building.osm"
    osm = openstudio.model.Model.load(openstudio.path(str(path))).get()
    t = tables(project, osm)
    folder = out / "lists"
    folder.mkdir(exist_ok=True)
    paths = {}
    for name, cols in (("rooms", ROOM_COLS), ("spaces", SPACE_COLS), ("surfaces", SURFACE_COLS),
                       ("subsurfaces", SUBSURFACE_COLS)):
        p = folder / f"{name}.csv"
        with p.open("w", newline="", encoding="utf-8-sig") as f:  # BOM: Excel opens UTF-8 (m², ñ) correctly
            w = csv.DictWriter(f, cols, extrasaction="ignore")  # internal keys (ROOM_KEY) are not columns
            w.writeheader()
            w.writerows(t[name])
        paths[name] = p
    return {"tables": t, "paths": paths}
