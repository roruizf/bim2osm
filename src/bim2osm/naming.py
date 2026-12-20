"""Model naming, stories and space types, the last step of the compile.

Follows the base-model workbook and openstudio-toolkit:
- stories N00 (base floor), N01, NS1 (first basement) ... with nominal z and floor-to-floor height;
- spaces `<code>-<Name>` (code `<story>.<nn>`, e.g. 0.02-Room; basements S1.01-Parking), thermal zones `TZ-<space>`, one per space;
- surfaces `<space>_<type>_<adjacent space | boundary>_<n>` (toolkit task rename_surfaces_based_on_space_names) and
  subsurfaces `<surface>_<type>_<n>`, numbered by position on their surface (`number_subsurfaces`);
- space types: a generic PROPOSAL from geometry until the modeller names them (declared assumption), each with
  its own rendering color (same color in the OSM and in the plan images).

project.json "space_types": {"overrides": {"N-1_R04": "Stair"}, "names": {"N1_R02": "Reception"},
                             "colors": {"Room": [120, 230, 199]}}
(in an integrated copy a room of `overrides`/`names` may be given by its room id, its final code `1.07` or its space
name, never by an editor session id; `room_resolver`)
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from shapely.geometry import Polygon

from bim2osm.layout import from_programme, plans_of, schema_of

# generic types, in the order the rules try them; a color each (RGB 0-255)
COLORS = {"Elevator": [110, 110, 110], "Stair": [230, 157, 120], "Parking": [170, 170, 200],
          "Corridor": [169, 31, 31], "Service": [169, 169, 31], "LargeRoom": [41, 120, 200],
          "Room": [120, 230, 199], "ConsultRoom": [95, 190, 240], "TreatmentRoom": [150, 120, 220],
          "GroupRoom": [240, 140, 170], "Reception": [230, 196, 120], "Restroom": [200, 200, 60],
          "Unassigned": [255, 255, 255]}
RULES = {"Elevator": "fixed room of the plan (shaft) < 6 m2",
         "Stair": "fixed room of the plan (stair / void) >= 6 m2",
         "Parking": "largest room of a level below grade",
         "Corridor": "room above grade sharing walls with the most rooms of its level",
         "Service": "room < 5 m2",
         "LargeRoom": "room >= 20 m2",
         "Room": "any other room"}


def story_name(index: int) -> str:
    """Workbook story name for an index relative to the base floor: 0 -> N00, 1 -> N01, -1 -> NS1 (basement)."""
    return f"N{index:02d}" if index >= 0 else f"NS{-index}"


def code(index: int, n: int) -> str:
    """Workbook room code: 0.01 base floor, 1.01 above, S1.01 first basement."""
    return f"{index}.{n:02d}" if index >= 0 else f"S{-index}.{n:02d}"


def level_index(cfg: dict, level: str) -> int:
    """Index of a level relative to the base floor (`project.json` levels and base_floor): 0 base, -1 first basement."""
    order = [lv["name"] for lv in cfg["levels"]]
    return order.index(level) - order.index(cfg.get("base_floor", order[0]))


def drawn_order(room_ids) -> list[str]:
    """The drawn rooms of a level in the order the compile numbers them: by room id (`schema` reads the rooms DXF
    sorted by name; `integrate` names them in reading order, vertical elements first)."""
    return sorted(room_ids)


def space_codes(cfg: dict, level: str, space_ids: list[str]) -> dict[str, str]:
    """Workbook code of each space of one level, numbered in the order given (`schema.level_spaces`: the drawn rooms in
    `drawn_order`, then the separate areas). The one numbering of the compile (`plan`) and of the names shown after
    integration (`board --integrate`)."""
    idx = level_index(cfg, level)
    return {rid: code(idx, n) for n, rid in enumerate(space_ids, 1)}


def room_codes(cfg: dict, level: str, room_ids) -> dict[str, str]:
    """Final code of each drawn room of one level (the separate areas come after them and do not change these)."""
    return space_codes(cfg, level, drawn_order(room_ids))


SPACE_CODE = re.compile(r"^(S?\d+\.\d{2,})(?:-|$)")


def code_of(name: str) -> str | None:
    """The workbook code a name starts with: `1.07` of `1.07` or of the space name `1.07-Office-203`; else None."""
    m = SPACE_CODE.match(str(name))
    return m[1] if m else None


def room_resolver(project):
    """`name -> room id` of the compile for a room named in the configuration by its integrated id, its final code or its
    space name (the map `board --integrate` writes in work/B, `bim2osm.room_names`, namespace "integrated"). Session ids
    of the editor are not names here (internal; one may equal another room's integrated id). Without a map, or for a
    name it does not know, the name itself."""
    from bim2osm.room_names import resolver

    return resolver(schema_of(project.work), namespace="integrated")


def classify(rooms: dict[str, Polygon], fixed: set[str], below_grade: bool) -> dict[str, tuple[str, str]]:
    """Generic space type of each room of one level -> {room: (type, rule)}."""
    def neighbours(r):
        return sum(rooms[r].boundary.intersection(rooms[o].boundary).length > 0.5 for o in rooms if o != r)

    out = {}
    free = [r for r in rooms if r not in fixed]
    parking = max(free, key=lambda r: rooms[r].area) if below_grade and free else None
    corridor = max(free, key=lambda r: (neighbours(r), rooms[r].area)) if not below_grade and len(free) > 2 else None
    for r, p in rooms.items():
        if r in fixed:
            t = "Elevator" if p.area < 6 else "Stair"
        elif r == parking:
            t = "Parking"
        elif r == corridor:
            t = "Corridor"
        elif p.area < 5:
            t = "Service"
        elif p.area >= 20:
            t = "LargeRoom"
        else:
            t = "Room"
        out[r] = (t, RULES[t])
    return out


def _rgb(c: list[int]) -> tuple[float, float, float]:
    return (c[0] / 255, c[1] / 255, c[2] / 255)


def reference_names(project, levels: list[dict], z: dict[str, float]) -> dict[str, dict]:
    """Room id -> name and use from a reference model the owner allowed as a source (space_types.reference):
    per level the reference is aligned onto our rooms (translation), and a room takes the name of the
    reference space it overlaps most, when that overlap is >= `min_own` of the room and >= `min_ref` of the
    reference space (a shaft inside a large hall keeps its own type)."""
    import openstudio
    from shapely import affinity
    from shapely.ops import unary_union

    from bim2osm.schema import align_reference, level_spaces, space_footprint

    rcfg = project.cfg["space_types"]["reference"]
    ref = openstudio.model.Model.load(openstudio.path(str(project.root / rcfg["osm"]))).get()
    by_z: dict[float, list] = {}
    for sp in ref.getSpaces():
        t = sp.transformation()
        zz = round(min((t * v).z() for f in sp.surfaces() for v in f.vertices()), 1)
        name = re.sub(r"^N\d+[_-]", "", sp.nameString())  # story prefix of the reference
        by_z.setdefault(zz, []).append((name, space_footprint(sp)))
    out = {}
    for lv in levels:
        zz = round(z[lv["name"]], 1)
        if zz not in by_z:
            continue
        spaces = level_spaces(lv)
        mine = unary_union([q for _, q in spaces])
        shift = align_reference(mine, unary_union([g for _, g in by_z[zz]]))
        theirs = [(n, affinity.translate(g, *shift)) for n, g in by_z[zz]]
        for rid, q in spaces:
            a, n, g = max(((q.intersection(g).area, n, g) for n, g in theirs), key=lambda x: x[0])
            if a >= float(rcfg.get("min_own", 0.5)) * q.area and a >= float(rcfg.get("min_ref", 0.3)) * g.area:
                stem = re.sub(r"-\d+$", "", n)
                out[rid] = {"name": n, "type": rcfg.get("types", {}).get(stem),
                            "why": f"name from reference {n} ({100 * a / q.area:.0f} % of the room)"}
    return out


def approved_programme_rows(project) -> list[dict]:
    """The rows of the approved programme (F1.1) csv (`layout.programme_csv`); a ValueError when there is none."""
    import csv

    from bim2osm.layout import programme_csv

    prog_path = programme_csv(project)
    if prog_path is None:
        raise ValueError("space_types.from_programme: no approved programme (Phase 2) to read")
    with open(project.root / prog_path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def programme_lookup(project, rows_p: list[dict] | None = None):
    """IfcSpace of spaces.json -> its row of the approved programme (F1.1) and its label: ``row_of(x) -> (row | None,
    label)``. `rows_p`: the approved rows when already read."""
    from bim2osm.programme import _names

    if rows_p is None:
        rows_p = approved_programme_rows(project)
    own = (project.cfg.get("programme") or {}).get("names") or {}  # {programme name: the name in the model}
    rows_p = [{**r, "display_name": own[r["name"]]} if r["name"] in own else r for r in rows_p]
    prog = {r["name"]: r for r in rows_p}
    # IFC names with an id (Revit "ROOM:1717918") are not unique labels once the id is dropped: match them by storey,
    # programme name and area, and the members of a compound room (programme.merge) by their full IFC name
    storey_of = {code: st for code, st in (project.cfg.get("ifcplan", {}).get("levels") or {}).items()}
    by_member = {(r.get("storey"), m): r for r in rows_p for m in (r.get("merged_from") or "").split(" + ") if m}
    by_key = {(r.get("storey"), r.get("name"), round(float(r.get("useful_area_m2") or 0), 1)): r for r in rows_p}

    def row_of(x):
        label = f"{x['name']} {x.get('long_name') or ''}".strip()
        if label in prog:
            return prog[label], label
        st = storey_of.get(x["level"], x["level"])
        return by_member.get((st, x["name"])) or by_key.get((st, _names(x)[0], round(float(x.get("area") or 0), 1))), label

    return row_of


LIFT_TYPE = r"(?i)^(lift|elevator)s?$"  # the programme type name of a lift: Lift, Lifts, Elevator (not "Lift lobby")


def is_lift_type(typ: str, pattern: str = LIFT_TYPE) -> bool:
    """A programme room type that is a lift (`space_types.from_programme.lift_type`, regex on the type name)."""
    return bool(re.search(pattern, str(typ or "").strip()))


def programme_vertical_rows(project, approved: list[dict] | None = None) -> list[dict]:
    """The vertical rows of the F1.1 programme with their storey code and polygon: [{id, candidate_type,
    display_name, name, level, polygon, derived, approved}]. `programme.build` gives the geometry (derived rows
    included); type and names come from the approved programme csv by row id (`approved`), else from the build
    (`approved: False`: a row added after the approval). When the programme cannot be built: a warning and [] (the
    caller types the verticals as before D3: area rule, then the approved programme)."""
    try:
        from bim2osm import programme

        rows = programme.build(project)["rows"]
    except Exception as e:  # noqa: BLE001 (said, not hidden: the caller falls back to the rule before D3)
        print(f"naming: WARNING the phase 2 programme cannot be built ({e}); vertical elements are typed by area "
              "(lift_max_m2) and the approved programme, not by their programme row", flush=True)
        return []
    by_id = {r.get("id"): r for r in approved or []}
    out = []
    for r in rows:
        if r.get("_kind") != "vertical" or not r.get("_poly"):
            continue
        a = by_id.get(r["id"])
        src = a or r
        out.append({"id": r["id"], "candidate_type": src["candidate_type"], "display_name": src.get("display_name"),
                    "name": src.get("name"), "level": r["_level"], "polygon": Polygon(r["_poly"]).buffer(0),
                    "derived": bool(r.get("_derived")), "approved": a is not None})
    return out


def vertical_row(verticals: list[dict], level: str, q: Polygon, min_iou: float = 0.5) -> dict | None:
    """The programme vertical row of `level` that covers room `q` best (intersection over union >= `min_iou`)."""
    best, best_iou = None, min_iou
    for v in verticals:
        if v["level"] != level:
            continue
        inter = q.intersection(v["polygon"]).area
        if inter <= 0:
            continue
        iou = inter / q.union(v["polygon"]).area
        if iou >= best_iou:
            best, best_iou = v, iou
    return best


def programme_types(project, rooms: dict[str, tuple[str, Polygon, bool]]) -> dict[str, tuple[str, str, str]]:
    """Space type and name of each room from the approved programme (F1.1): the room takes the type and the
    display name of the IFC space it covers the largest share of (big spaces' outlines include the holes where
    small rooms sit, so the share decides, not the overlap). A vertical element (fixed room) first takes Lift or
    Stair from the programme's vertical row of its storey it overlaps best (IoU >= 0.5, derived rows included:
    `from` copies and `source: polygon`): a row whose type names a lift (`lift_type`) is a Lift whatever its area;
    any other vertical row goes the programme way (Stair; a derived row with no IfcSpace gives its own type). Only a vertical with no programme row is a lift by
    area (smaller than `lift_max_m2`). `rooms`: {room id: (level, polygon, fixed)} -> {room id: (type, name, why)}.

    project.json "space_types": {"from_programme": {"programme": "method/F1/r5/programme.csv",
                                                     "spaces": "work/A/ifcplan/spaces.json", "lift_max_m2": 8,
                                                     "lift_type": "(?i)^(lift|elevator)s?$"}}"""
    from bim2osm.programme import _names

    pcfg = from_programme(project.cfg) or {}
    approved = approved_programme_rows(project)
    row_of = programme_lookup(project, approved)
    area_types = ((project.cfg.get("programme") or {}).get("merge") or {}).get("area_types", {})
    spaces = [x for x in json.loads((project.root / pcfg["spaces"] if pcfg.get("spaces") else plans_of(project.work) / "ifcplan/spaces.json").read_text())
              if x.get("polygon") and x["kind"] in ("room", "vertical")]
    polys = [(x, Polygon(x["polygon"]).buffer(0)) for x in spaces]
    lift = float(pcfg.get("lift_max_m2", 8.0))
    verticals = programme_vertical_rows(project, approved)
    out, picks = {}, {}

    def note(v):
        return "" if v["approved"] else "; type from the current programme build (row not in the approved programme)"

    for rid, (level, q, fixed) in rooms.items():
        v = vertical_row(verticals, level, q) if fixed else None
        if v is not None and is_lift_type(v["candidate_type"], pcfg.get("lift_type", LIFT_TYPE)):
            out[rid] = ("Lift", "Lift", f"vertical element < {lift:g} m2" if q.area < lift and v["approved"] else
                        f"programme {v['id']} {v['candidate_type']} (vertical element, {q.area:.2f} m2)" + note(v))
            continue
        if fixed and v is None and q.area < lift:
            out[rid] = ("Lift", "Lift", f"vertical element < {lift:g} m2")
            continue
        if v is not None and v["derived"]:  # no IfcSpace of its own on this storey: the row gives the type
            out[rid] = (v["candidate_type"], re.sub(r"\s*/\s*", " ", v.get("display_name") or v["name"]),
                        f"programme {v['id']} (derived vertical)" + note(v))
            continue
        best = max(((q.intersection(P).area / P.area, q.intersection(P).area, x) for x, P in polys
                    if x["level"] == level and P.area > 0 and q.intersection(P).area >= 0.3),
                   key=lambda t: (t[0], t[1]), default=None)
        if best is None:
            continue
        x = best[2]
        p, label = row_of(x)
        if p and x.get("kind") == "vertical" and not fixed:  # a room cut off a stair space (its entrance corridor)
            out[rid] = (pcfg.get("corridor_type", "Corridor"), "Corridor", f"part of IFC {label} outside the vertical stack")
            continue
        if p:
            picks[rid] = (p, x, label)
        elif "SHAFT" in label.upper():
            out[rid] = ("Technical", f"Shaft {x['name']}", f"IFC {label}")
    split = {}  # a compound room split by air walls: how many rooms took it
    for p, _x, _l in picks.values():
        if p.get("merged_from"):
            split[p["id"]] = split.get(p["id"], 0) + 1
    for rid, (p, x, label) in picks.items():
        name = re.sub(r"\s*/\s*", " ", p.get("display_name") or label)  # no slash in OpenStudio names
        typ, why = p["candidate_type"], f"programme {p.get('id', label)} (IFC {label})"
        area_t = area_types.get(str(x.get("long_name") or "").upper())
        if split.get(p.get("id"), 0) > 1 and area_t:  # its functional area (kitchen | living room + hall)
            num = _names(x)[1]
            typ, name, why = area_t, f"{area_t} {num}".strip(), why + f", functional area of compound room {p['id']}"
        out[rid] = (typ, re.sub(r"\s*/\s*", " ", name), why)  # no slash in OpenStudio names
    return out


def space_label(name: str) -> str:
    """The name part of a space name: words in CamelCase, no "-" inside (each "-" separates parts of a name), the words
    with digits (the IFC room number) left out: `Office 3301` -> `Office`, `WC / accessible 2206` -> `WCAccessible`."""
    words = [w for w in re.split(r"[^0-9A-Za-zÀ-ÿ]+", name or "") if w]
    keep = [w for w in words if not re.search(r"\d", w)] or words
    return "".join(w[:1].upper() + w[1:] for w in keep)


def plan(project, levels: list[dict], z: dict[str, float], out: Path) -> list[dict]:
    """Names and types of every room id (`<level>_R01`, extras `<level>_<label>`) before touching the OSM."""
    from bim2osm.schema import level_spaces

    cfg = project.cfg.get("space_types", {})
    which = room_resolver(project)  # a room named by its integrated id, final code or space name
    overrides = {which(k): v for k, v in cfg.get("overrides", {}).items()}
    names = {which(k): v for k, v in cfg.get("names", {}).items()}
    records = {}
    for lv in levels:
        f = out / f"{lv['name']}-rooms.json"
        if f.exists():
            records.update({r["name"]: r for r in json.loads(f.read_text())["rooms"]})

    def is_fixed(rid: str) -> bool:  # a room copied from a shaft is the same shaft on another level
        src = records.get(rid, {}).get("source", "")
        return records.get(rid, {}).get("fixed", False) or (
            src.startswith("stacked from ") and is_fixed(src.removeprefix("stacked from ")))

    named = reference_names(project, levels, z) if cfg.get("reference") else {}
    if from_programme(project.cfg) is not None:  # F2.4: types and names of the approved programme ({} = defaults)
        named.update({rid: {"name": n, "type": t, "why": w} for rid, (t, n, w) in programme_types(
            project, {rid: (lv["name"], q, is_fixed(rid)) for lv in levels for rid, q in level_spaces(lv)}).items()})
    rows = []
    for lv in levels:
        idx = level_index(project.cfg, lv["name"])
        fixed = {rid for rid in records if is_fixed(rid)}
        spaces = level_spaces(lv)
        codes = space_codes(project.cfg, lv["name"], [rid for rid, _ in spaces])
        drawn = dict(spaces[:len(lv.get("rooms", []))])  # extras (separate areas) come after the rooms
        types = classify(drawn, fixed, z[lv["name"]] < 0) if lv.get("rooms") else {}
        for rid, q in spaces:
            t, why = types.get(rid, ("Room", "separate area of the plan"))
            name = None
            if rid not in drawn:  # a separate area keeps the label it has on the plan
                name = rid.split("_", 1)[1].replace("_", "-")
            if rid in named:
                name, t, why = named[rid]["name"], named[rid]["type"] or t, named[rid]["why"]
            if rid in overrides:
                t, why = overrides[rid], "set in project.json"
            name = names.get(rid, name or t)
            c = codes[rid]
            space = f"{c}-{space_label(name)}"  # <code>-<NameCamelCase>, the IFC number left out (modeller 2026-12-18)
            rows.append({"room": rid, "level": lv["name"], "story": story_name(idx), "code": c, "name": name,
                         "space": space, "zone": f"TZ-{space}", "space_type": t, "rule": why,
                         "height": float(lv["height"]), "z": z[lv["name"]], "area": round(q.area, 2)})
    return rows


def apply(project, osm, rows: list[dict]) -> dict:
    """Stories, space types, space / zone / surface / subsurface names on the compiled OSM."""
    import openstudio
    from openstudio_toolkit.osm_objects import building_stories
    from openstudio_toolkit.tasks.model_setup import (
        rename_surfaces_based_on_space_names as rename_surfs,
    )

    colors = {**COLORS, **project.cfg.get("space_types", {}).get("colors", {})}
    spaces = {s.nameString(): s for s in osm.getSpaces()}
    for st in osm.getBuildingStorys():
        st.remove()
    stories = {}
    for r in sorted({(r["story"], r["z"], r["height"]) for r in rows}, key=lambda s: s[1]):
        building_stories.create_new_building_stories_objects(osm, [{
            "Name": r[0], "Nominal Z Coordinate {m}": r[1], "Nominal Floor to Floor Height {m}": r[2]}])
        stories[r[0]] = osm.getBuildingStoryByName(r[0]).get()
    types = {}
    for t in sorted({r["space_type"] for r in rows}):
        st = openstudio.model.SpaceType(osm)
        st.setName(t)
        rc = openstudio.model.RenderingColor(osm)
        rc.setName(t)
        red, green, blue = colors.get(t, COLORS["Unassigned"])
        rc.setRenderingRedValue(red)
        rc.setRenderingGreenValue(green)
        rc.setRenderingBlueValue(blue)
        st.setRenderingColor(rc)
        types[t] = st
    for r in rows:
        sp = spaces[f"{r['room']}_Space"]
        sp.setName(r["space"])
        sp.setBuildingStory(stories[r["story"]])
        sp.setSpaceType(types[r["space_type"]])
        if sp.thermalZone().is_initialized():
            sp.thermalZone().get().setName(r["zone"])
    zoning = None
    if (project.cfg.get("zones") or {}).get("by") == "attributes":  # the approved method (bim2osm.zoning)
        from bim2osm import zoning as zn

        zoning = zn.apply(project, osm, rows)
        zones = zoning["zones"]
    else:
        zones = group_zones(project, osm, rows)
    rename_surfs.run(osm)
    number_subsurfaces(osm)
    return {"stories": len(stories), "space_types": {t: sum(r["space_type"] == t for r in rows) for t in types},
            "zones": zones, "zoning": zoning}


def number_subsurfaces(osm) -> None:
    """Subsurface names `<surface>_<type>_<n>`: on each surface the ones of a type from left to right seen from outside
    (left edge), then bottom to top; on a horizontal surface by x, then y. (The toolkit task numbers them by handle.)"""
    from bim2osm.audit import _normal, _world

    for srf in osm.getSurfaces():
        nx, ny, nz = _normal(_world(srf))
        u, v = ((1, 0, 0), (0, 1, 0)) if abs(nz) > 0.9 else ((-ny, nx, 0), (0, 0, 1))

        def place(sub, u=u, v=v):
            pts = _world(sub)
            return [round(min(sum(a * b for a, b in zip(p, d, strict=True)) for p in pts), 3) for d in (u, v)] + sorted(pts)

        count: dict[str, int] = {}
        for sub in sorted(srf.subSurfaces(), key=place):
            t = sub.subSurfaceType()
            count[t] = count.get(t, 0) + 1
            sub.setName(f"{srf.nameString()}_{t}_{count[t]}")


def openstudio_air():
    import openstudio

    return openstudio.IddObjectType("OS:Construction:AirBoundary")


def apartments_of(project, spaces: dict) -> dict[str, str]:
    """{space name: apartment label} from the apartment zone objects of the IFC (`programme.apartments`): a space
    belongs to the zone object of its storey that contains the centre of its floor."""
    from shapely.geometry import Point, Polygon

    acfg = (project.cfg.get("programme") or {}).get("apartments")
    f = plans_of(project.work) / "ifcplan" / "spaces.json"
    if not acfg or not f.exists():
        return {}
    zm = re.compile(acfg["match"])
    zones = [(z["level"], Polygon(z["polygon"]).buffer(0.1), re.search(acfg.get("label", ".+"), str(z["name"])))
             for z in json.loads(f.read_text()) if z.get("polygon") and z["kind"] == "excluded"
             and zm.search(" | ".join(str(z.get(k) or "") for k in ("name", "long_name", "object_type")))]
    level_of = {lv["name"]: i for i, lv in enumerate(project.cfg.get("levels", []))}
    out = {}
    for n, sp in spaces.items():
        floors = [s for s in sp.surfaces() if s.surfaceType() == "Floor"]
        if not floors or not sp.buildingStory().is_initialized():
            continue
        tr = sp.transformation()
        pts = [p for fl in floors for p in (tr * fl.vertices())]
        c = Point(sum(p.x() for p in pts) / len(pts), sum(p.y() for p in pts) / len(pts))
        story = sp.buildingStory().get().nameString()
        for lv, poly, m in zones:
            if lv == story and poly.contains(c) and lv in level_of:
                out[n] = m.group(0) if m else lv
                break
    return out


def group_zones(project, osm, rows: list[dict]) -> dict[str, list[str]]:
    """Thermal zones: spaces of a groupable use (`zones.group`) on the same story, sharing a wall and
    facing the same way (a common exterior orientation, or none) form one zone
    `TZ-<first code>-<last code>-<use>`; every other space keeps its own zone `TZ-<space>`."""
    from bim2osm.audit import _normal, _orientation, _world

    zcfg = project.cfg.get("zones", {})
    groupable = set(zcfg.get("group", []))
    family = {t: f for f, ts in zcfg.get("families", {}).items() for t in ts}  # uses zoned together (e.g. a locker suite)

    def key(t):
        return family.get(t, t)
    north = osm.getBuilding().northAxis()
    by_space = {r["space"]: r for r in rows}
    spaces = {s.nameString(): s for s in osm.getSpaces()}
    facing = {n: {_orientation(_normal(_world(f)), north) for f in sp.surfaces()
                  if f.surfaceType() == "Wall" and f.outsideBoundaryCondition() == "Outdoors"}
              for n, sp in spaces.items()}
    parent = {n: n for n in spaces}

    def find(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for n, sp in spaces.items():
        r = by_space[n]
        if r["space_type"] not in groupable and key(r["space_type"]) not in groupable:
            continue
        for f in sp.surfaces():
            if not f.adjacentSurface().is_initialized():
                continue
            o = f.adjacentSurface().get().space().get().nameString()
            q = by_space[o]
            if (key(q["space_type"]) == key(r["space_type"]) and q["story"] == r["story"]
                    and (not facing[n] or not facing[o] or facing[n] & facing[o])):
                parent[find(n)] = find(o)
    if zcfg.get("air_walls_same_zone"):  # the functional areas of a compound room share its zone
        air = openstudio_air()
        for n, sp in spaces.items():
            for f in sp.surfaces():
                if f.adjacentSurface().is_initialized() and f.construction().is_initialized() \
                        and f.construction().get().iddObjectType() == air:
                    parent[find(n)] = find(f.adjacentSurface().get().space().get().nameString())
    apt = apartments_of(project, spaces) if zcfg.get("by_apartment") else {}
    for n, a in apt.items():  # every space of an apartment (same storey) in one zone
        for o, b in apt.items():
            if a == b and by_space[o]["story"] == by_space[n]["story"]:
                parent[find(n)] = find(o)
    groups: dict[str, list[str]] = {}
    for n in sorted(spaces, key=lambda n: by_space[n]["code"]):
        groups.setdefault(find(n), []).append(n)
    out = {}
    for members in groups.values():
        if len(members) == 1:
            zone = spaces[members[0]].thermalZone().get()
            zone.resetVolume()  # the translator's value can miss on a space of many floor pieces (2026-11-20: a
            zone.resetCeilingHeight()  # plant room 2268 vs 2382 m3, G1): EnergyPlus computes it from the geometry
            out[by_space[members[0]]["zone"]] = members
            continue
        first, last = by_space[members[0]], by_space[members[-1]]
        kinds = {by_space[m]["space_type"] for m in members}
        use = (key(first["space_type"]) if len(kinds) > 1 else re.sub(r"-\d+$", "", first["name"])).replace(" ", "-")
        if apt.get(members[0]) and all(apt.get(m) == apt[members[0]] for m in members):
            use = f"Apartment-{apt[members[0]]}"
        elif len(kinds) > 1 and not any(key(k) != k for k in kinds):  # joined by air walls: the use of the largest
            big = max(members, key=lambda m: spaces[m].floorArea())
            use = re.sub(r"\s*\(.*\)", "", by_space[big]["space_type"]).strip().replace(" ", "-")
        name = f"TZ-{first['code']}-{last['code']}-{use}"
        zone = spaces[members[0]].thermalZone().get()
        zone.setName(name)
        zone.resetVolume()  # the value set for the first space only: EnergyPlus computes the zone's
        zone.resetCeilingHeight()
        for m in members[1:]:
            old = spaces[m].thermalZone().get()
            spaces[m].setThermalZone(zone)
            old.remove()
        for m in members:
            by_space[m]["zone"] = name
        out[name] = members
    return out


def programme_check(project, rooms: dict[str, tuple[str, Polygon]], tol_pct: float | None = None,
                    net_b: dict[str, float] | None = None) -> dict:
    """Each room against the IFC spaces of the programme. An IFC space (spaces.json, kind room or
    vertical; only the rows of the approved programme when `space_types.from_programme` is on, `{}` included)
    belongs to the room holding most of its area (at least half of it); a room's programme net is the sum of its
    spaces' IFC areas.
    The comparison is net to net: `net_b` (the free area between the drawn walls inside each room, lists'
    `Plan Net`) against the IFC net area; without it, the room area (to wall axes, so 10-30 % above).
    `rooms`: {room id: (level, polygon)} -> {"rooms": {id: {ifc, net, b, b_net, pct}}, "missing": [labels],
    "over": [ids with |Model vs programme| > tol]}. Tolerance: `programme_check.tolerance_pct` (10 %)."""
    import csv

    cfg = project.cfg
    tol = float(tol_pct if tol_pct is not None else cfg.get("programme_check", {}).get("tolerance_pct", 10.0))
    pcfg = from_programme(cfg) or {}
    f = project.root / pcfg["spaces"] if pcfg.get("spaces") else plans_of(project.work) / "ifcplan/spaces.json"
    if not f.exists():
        return {"rooms": {}, "missing": [], "over": [], "tolerance_pct": tol, "available": False}
    listed = None
    from bim2osm.layout import programme_csv

    prog_path = programme_csv(project) if from_programme(cfg) is not None else None
    if prog_path and (project.root / prog_path).exists():
        with open(project.root / prog_path, encoding="utf-8-sig") as fh:
            listed = {r["name"] for r in csv.DictReader(fh)}
    by_room: dict[str, list] = {rid: [] for rid in rooms}
    missing = []
    for x in json.loads(f.read_text()):
        if x.get("kind") not in ("room", "vertical") or not x.get("polygon"):
            continue
        label = f"{x['name']} {x.get('long_name') or ''}".strip()
        if listed is not None and label not in listed:
            continue
        P = Polygon(x["polygon"]).buffer(0)
        if P.area <= 0:
            continue
        best = max(((q.intersection(P).area / P.area, rid) for rid, (lv, q) in rooms.items() if lv == x["level"]),
                   default=(0.0, None))
        if best[0] < 0.5:
            missing.append(f"{x['level']} {label}")
        else:
            by_room[best[1]].append((label, float(x.get("area") or P.area)))
    out, over = {}, []
    for rid, (lv, q) in rooms.items():
        got = by_room[rid]
        net = sum(a for _, a in got)
        b_net = net_b.get(rid) if net_b else None
        mine = q.area if b_net is None else b_net
        pct = round(100 * (mine - net) / net, 1) if net else None
        out[rid] = {"ifc": " + ".join(lbl for lbl, _ in got), "net": round(net, 2) if got else None,
                    "b": round(q.area, 2), "b_net": round(b_net, 2) if b_net is not None else None, "pct": pct}
        if pct is not None and abs(pct) > tol:
            over.append(rid)
    return {"rooms": out, "missing": missing, "over": over, "tolerance_pct": tol, "available": True,
            "basis": "net" if net_b else "B area"}


def programme_summary(check: dict, names: dict[str, str] | None = None) -> str:
    """One log line: programme rooms with no room in the model, rooms beyond the tolerance (listed; by `names` {room id: final
    code} when given, the name the modeller sees after integration)."""
    over = check["over"]
    names = names or {}
    return (f"programme rooms with no room in the model: {len(check['missing'])}"
            + (f" ({', '.join(check['missing'])})" if check["missing"] else "")
            + f" · rooms with |Δ| > {check['tolerance_pct']:g} % ({check.get('basis', 'net')} vs IFC net): {len(over)}"
            + (" (" + ", ".join(f"{names.get(r, r)} {check['rooms'][r]['pct']:+.1f} %" for r in over) + ")" if over else ""))
