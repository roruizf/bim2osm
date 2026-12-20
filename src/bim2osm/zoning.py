"""Thermal zones by attributes (phase 5, zones block; `zones.by: "attributes"`, approved by the modeller 2026-12-18).

One row per space, one column per attribute; contiguous spaces (they share a wall) whose attributes are all equal form one
zone. The attributes and their sources:

| attribute | rule | source |
|---|---|---|
| storey | a zone does not cross storeys (except a vertical volume) | model |
| unit | a zone never crosses a unit (leasable area: units may go to different tenants) | IFC unit areas `zones.units` |
| space type | one space type per zone | phase 2 programme |
| operating area | same operating hours | `zones.operating_areas` (type → area; spaces by code) |
| condition | conditioned / indirectly conditioned / unconditioned / outside envelope never mixed | HVAC IFC, heated area |
| internal loads | typical of the type (to be verified with real loads in the energy model) | `LOADS`, `zones.loads` |
| system | same kind of system | HVAC IFC (`bim2osm.hvac`) |
| glazed orientation | same solar exposure (±45°) | model |

Forced joins: a vertical volume (stair enclosure, lift shaft: `zones.vertical_types`, stacked over storeys) is one zone
over all its storeys, its HVAC read over the whole volume; spaces split by an air wall are one room and one zone (a space
without a programme row takes the type and name of the room it was split from). A space with a missing attribute is never
grouped (a question for the modeller). Neighbours equal in everything but the type are listed as proposals and joined
only with the modeller's OK (`zones.merge`); a pair the modeller keeps apart (`zones.keep_apart`) is not proposed again. Names `TZ-<first code>-<numbers of the others>-<TypeCamelCase>` (a member on
another storey by its full code). Every space and zone carries its attributes as AdditionalProperties
(`bim2osm:*`, with `bim2osm:zoning_basis` = typical values, to verify).

project.json "zones": {"by": "attributes", "hvac": {... bim2osm.hvac},
    "units": {"match": "^(TSTO|LIIK)\\d+", "why": ...},        # excluded IFC spaces that are units (name|long name|type)
    "heated_area": "HEATED NETAREA",                          # excluded IFC spaces that draw the heated area
    "operating_areas": {"Offices": ["Open office", ...]}, "operating_area_default": "Building common",
    "operating_area_spaces": {"Sauna section": ["4.05", ...]},
    "loads": {"Gym": "high"}, "vertical_types": ["Stair", "Lift"],
    "merge": [{"spaces": ["2.07", "2.08"], "why": "..."}],   # joined with the modeller's OK
    "keep_apart": [{"spaces": ["2.07", "2.08"], "why": "..."}]}  # decided apart: no longer proposed
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from shapely.geometry import Polygon

BASIS = "typical values of the space type, to verify with the real loads, schedules and setpoints"
# internal loads typical of a type (the convention; `zones.loads` adds or overrides a type). Low-load services join only
# their own function.
LOADS = {
    **dict.fromkeys(("Stair", "Lift", "Elevator"), "low · vertical circulation"),
    **dict.fromkeys(("Circulation", "Corridor", "Vestibule"), "low · circulation"),
    "Storage": "low · storage and cleaning",
    **dict.fromkeys(("Toilet", "Shower room", "Locker room", "Restroom"), "low · toilets and showers"),
    "Technical": "low · technical",
    **dict.fromkeys(("Open office", "Enclosed office", "Break room", "Reception", "Retail"), "medium"),
    **dict.fromkeys(("Meeting room", "Auditorium", "Dining", "Lobby", "Gym"), "high"),
    "Kitchen": "process",
    "Sauna": "special setpoint (sauna)",
    "Cold store": "special setpoint (cold store)",
    "Parking": "none (parking)",
}
ATTRS = ("storey", "unit", "space_type", "operating_area", "condition", "loads", "system", "orientation")
UNKNOWN = "?"


def camel(s: str) -> str:
    """`Open office` -> `OpenOffice` (words joined, first letter of each up, the rest kept)."""
    return "".join(w[:1].upper() + w[1:] for w in re.split(r"[^0-9A-Za-zÀ-ÿ]+", s or "") if w)


def _footprint(sp) -> Polygon:
    from bim2osm.schema import space_footprint

    return space_footprint(sp)


def _excluded(project, match: str | None) -> list[tuple[str, Polygon, str]]:
    """(level, polygon, label) of the excluded IFC spaces (area objects) whose name | long name | type matches."""
    from bim2osm.layout import plans_of

    f = plans_of(project.work) / "ifcplan" / "spaces.json"
    if not match or not f.exists():
        return []
    m = re.compile(match)
    out = []
    for x in json.loads(f.read_text()):
        if x.get("polygon") and x["kind"] == "excluded":
            text = " | ".join(str(x.get(k) or "") for k in ("name", "long_name", "object_type"))
            if m.search(text):
                lbl = f"{x['name']} ({str(x.get('long_name') or '').lower()})" if x.get("long_name") else str(x["name"])
                out.append((x["level"], Polygon(x["polygon"]).buffer(0), lbl))
    return out


def _ifc_rooms(project) -> list[dict]:
    from bim2osm.layout import plans_of

    f = plans_of(project.work) / "ifcplan" / "spaces.json"
    return [{**x, "poly": Polygon(x["polygon"]).buffer(0)} for x in json.loads(f.read_text())
            if x.get("polygon") and x["kind"] in ("room", "vertical")] if f.exists() else []


def table(project, osm, rows: list[dict]) -> list[dict]:
    """One row per space: identity, description and the attributes of the zoning (ATTRS)."""
    from bim2osm import hvac
    from bim2osm.audit import _normal, _orientation, _world
    from bim2osm.naming import programme_lookup

    zcfg = project.cfg.get("zones") or {}
    by_space = {r["space"]: r for r in rows}
    spaces = {s.nameString(): s for s in osm.getSpaces()}
    north = osm.getBuilding().northAxis()
    rooms = _ifc_rooms(project)
    row_of = programme_lookup(project)
    hv = (hvac.locate(project) or {}).get("rooms", {}) if zcfg.get("hvac") else None
    units = _excluded(project, (zcfg.get("units") or {}).get("match"))
    heated = _excluded(project, zcfg.get("heated_area"))
    loads = {**LOADS, **zcfg.get("loads", {})}
    op = {t: a for a, ts in zcfg.get("operating_areas", {}).items() for t in ts}
    op_codes = {c: a for a, cs in zcfg.get("operating_area_spaces", {}).items() for c in cs}
    out = []
    for n, sp in spaces.items():
        r = by_space.get(n)
        if r is None:
            continue
        fp = _footprint(sp)
        lv = r["level"]
        ifc = [x for x in rooms if x["level"] == lv and x["poly"].area > 0
               and fp.intersection(x["poly"]).area > 0.5 * x["poly"].area]
        prow = next((p for p, _lb in map(row_of, ifc) if p), None)
        glz, ground, roof = Counter(), False, False
        for f in sp.surfaces():
            t, bc = f.surfaceType(), f.outsideBoundaryCondition()
            if t == "Wall" and bc == "Outdoors":
                o = _orientation(_normal(_world(f)), north)
                for ss in f.subSurfaces():
                    if "Window" in ss.subSurfaceType() or ss.subSurfaceType() == "GlassDoor":
                        glz[o] += ss.grossArea()
            ground |= t == "Floor" and bc == "Ground"
            roof |= t == "RoofCeiling" and bc == "Outdoors"
        c = fp.representative_point()  # the heated area holds the space if it holds this point
        unit = next((lb for lv2, q, lb in units if lv2 == lv and q.intersection(fp).area > 0.5 * fp.area), "common area")
        in_heated = any(lv2 == lv and q.contains(c) for lv2, q, _ in heated) if heated else True
        air = {"supply": set(), "extract": set(), "emitters": Counter(), "heats": False, "cools": False}
        for x in ifc:
            h = (hv or {}).get(x["guid"]) or {}
            air["supply"] |= set(h.get("supply", []))
            air["extract"] |= set(h.get("extract", []))
            air["emitters"].update(h.get("emitters", {}))
            air["heats"] |= h.get("heats", False)
            air["cools"] |= h.get("cools", False)
        t = r["space_type"]
        out.append({
            "space": n, "code": r["code"], "storey": r["story"], "level": lv, "room": r["room"], "area": round(sp.floorArea(), 2),
            "space_type": t, "name": r["name"], "ifc": [x["guid"] for x in ifc],
            "identified_as": " + ".join(f"IFC {x['name']} {x.get('long_name') or ''}".strip() for x in ifc) or "no IFC room",
            "description": (prow or {}).get("what") or "", "programme": (prow or {}).get("id", ""), "envelope": (prow or {}).get("thermal_envelope", ""),
            "programme_system": (prow or {}).get("system", ""), "unit": unit, "in_heated": in_heated,
            "operating_area": op_codes.get(r["code"]) or op.get(t) or zcfg.get("operating_area_default", UNKNOWN),
            "loads": loads.get(t, UNKNOWN), "air": air, "glazing": dict(glz), "ground": ground, "roof": roof,
            "orientation": max(glz, key=glz.get) if glz else "no glazing", "volume": "", "fp": fp})
    _air_walls(osm, out)
    _verticals(zcfg, out)
    for a in out:
        a["condition"], a["system"] = _condition(a, hv is not None)
        a.setdefault("description", "")
        if not a["description"]:
            a["description"] = _describe(a)
    return out


def _air_walls(osm, out: list[dict]) -> None:
    """Spaces split by an air wall are one room: the ones without a programme row take type, name and IFC rooms of the
    largest that has one."""
    from bim2osm.naming import openstudio_air

    air = openstudio_air()
    idx = {a["space"]: i for i, a in enumerate(out)}
    parent = list(range(len(out)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for sp in osm.getSpaces():
        for f in sp.surfaces():
            if f.adjacentSurface().is_initialized() and f.construction().is_initialized() \
                    and f.construction().get().iddObjectType() == air:
                i, j = idx.get(sp.nameString()), idx.get(f.adjacentSurface().get().space().get().nameString())
                if i is not None and j is not None:
                    parent[find(i)] = find(j)
    groups = defaultdict(list)
    for i in range(len(out)):
        groups[find(i)].append(i)
    for m in groups.values():
        if len(m) < 2:
            continue
        lead = max((i for i in m if out[i]["programme"]), key=lambda i: (out[i]["area"], out[i]["code"]), default=None)
        # named after its lead room (else the first code): the order of the spaces in the OSM is not stable, and the
        # first of them named the room differently from one compile to the next (2026-12-19)
        rid = f"Room {out[lead]['code'] if lead is not None else min(out[i]['code'] for i in m)} (air wall)"
        for i in m:
            out[i]["volume"] = rid
            if lead is not None and not out[i]["programme"] and i != lead:
                L = out[lead]
                out[i].update({k: L[k] for k in ("space_type", "name", "programme", "envelope", "programme_system",
                                                  "operating_area", "loads", "unit")})
                out[i]["identified_as"] = f"part of {L['identified_as']}, split off by an air wall"
                out[i]["air"] = L["air"]
                out[i]["inherits"] = L["space"]


def _verticals(zcfg: dict, out: list[dict]) -> None:
    """Stacks of the same vertical type over storeys (footprints overlapping by half): one air volume each; its HVAC is
    read over the whole volume (a stair enclosure supplied at the bottom and extracted at the top)."""
    vt = set(zcfg.get("vertical_types", ["Stair", "Lift", "Elevator"]))
    vs = [i for i, a in enumerate(out) if a["space_type"] in vt]
    parent = {i: i for i in vs}

    def find(i):
        while parent[i] != i:
            i = parent[i]
        return i

    for i in vs:
        for j in vs:
            a, b = out[i], out[j]
            if i < j and a["space_type"] == b["space_type"] and a["storey"] != b["storey"]:
                inter = a["fp"].intersection(b["fp"]).area
                if inter > 0.5 * min(a["fp"].area, b["fp"].area):
                    parent[find(i)] = find(j)
    groups = defaultdict(list)
    for i in vs:
        groups[find(i)].append(i)
    k = Counter()
    for m in sorted(groups.values(), key=lambda m: min(out[i]["code"] for i in m)):
        if len(m) < 2:
            continue
        t = out[m[0]]["space_type"]
        k[t] += 1
        vol = f"{'Lift shaft' if t.lower() in ('lift', 'elevator') else t + ' enclosure' if t == 'Stair' else t} {chr(64 + k[t])}"
        air = {"supply": set(), "extract": set(), "emitters": Counter(), "heats": False, "cools": False}
        for i in m:
            a = out[i]["air"]
            air["supply"] |= a["supply"]
            air["extract"] |= a["extract"]
            air["emitters"].update(a["emitters"])
            air["heats"] |= a["heats"]
            air["cools"] |= a["cools"]
        for i in m:
            out[i].update({"volume": vol, "air": air, "unit": "common area", "orientation": "no glazing"
                           if not any(out[j]["glazing"] for j in m) else out[i]["orientation"]})


def _condition(a: dict, with_hvac: bool) -> tuple[str, str]:
    """(condition, system). Without the HVAC design the programme's system column decides; `not_stated` is unknown."""
    if a["envelope"] == "outside":
        return "outside envelope", "none"
    air = a["air"]
    if with_hvac:
        kinds = (["supply air"] if air["supply"] else ["extract only"] if air["extract"] else []) + sorted(air["emitters"])
        system = " + ".join(kinds) or "none"
        if air["heats"] or air["cools"] or air["supply"]:
            return "conditioned", system
        return ("indirectly conditioned" if a["in_heated"] else "unconditioned"), system
    s = a["programme_system"]
    if s in ("heated", "cooled"):
        return "conditioned", s
    if s == "ventilated":
        return ("indirectly conditioned" if a["in_heated"] else "unconditioned"), "ventilated"
    return UNKNOWN, UNKNOWN


def _describe(a: dict) -> str:
    """A short, unique description when phase 2 gave none (its `what` column)."""
    what = a["name"] or a["space_type"]
    tail = f" · {a['volume']}" if a["volume"] else ""
    if a.get("inherits"):
        tail += f" · part of {a['inherits']} (air wall)"
    return f"{what} ({a['identified_as']}){tail}"


def group(project, osm, attrs: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """(zones, proposals, questions). A zone: {"zone", "members" (indexes), "why"}."""
    zcfg = project.cfg.get("zones") or {}
    idx = {a["space"]: i for i, a in enumerate(attrs)}
    adj = defaultdict(set)
    for sp in osm.getSpaces():
        i = idx.get(sp.nameString())
        for f in sp.surfaces():
            if i is not None and f.adjacentSurface().is_initialized():
                j = idx.get(f.adjacentSurface().get().space().get().nameString())
                if j is not None and j != i:
                    adj[i].add(j)
                    adj[j].add(i)
    parent = list(range(len(attrs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def key(a, skip=()):
        return tuple(a[k] for k in ATTRS if k not in skip)

    def unknown(a):
        return [k for k in ATTRS if a[k] == UNKNOWN]

    questions = [{"space": a["space"], "missing": unknown(a)} for a in attrs if unknown(a)]
    for i, js in adj.items():
        for j in js:
            if not unknown(attrs[i]) and key(attrs[i]) == key(attrs[j]):
                parent[find(i)] = find(j)
    for v in {a["volume"] for a in attrs if a["volume"]}:  # a vertical volume or a room split by air walls: one zone
        m = [i for i, a in enumerate(attrs) if a["volume"] == v]
        for i in m[1:]:
            parent[find(i)] = find(m[0])
    by_code = {a["code"]: i for i, a in enumerate(attrs)}
    for mg in zcfg.get("merge", []):  # joined with the modeller's OK only
        m = [by_code[c] for c in mg["spaces"] if c in by_code]
        for i in m[1:]:
            parent[find(i)] = find(m[0])
    groups = defaultdict(list)
    for i in range(len(attrs)):
        groups[find(i)].append(i)
    zones = []
    order = {s: k for k, s in enumerate(sorted({a["storey"] for a in attrs}, key=_storey_rank))}
    for m in groups.values():
        m.sort(key=lambda i: (order[attrs[i]["storey"]], attrs[i]["code"]))
        first = attrs[m[0]]
        rest = [attrs[i]["code"].split(".", 1)[-1] if attrs[i]["storey"] == first["storey"] else attrs[i]["code"] for i in m[1:]]
        name = "-".join(["TZ", first["code"], *rest, camel(first["space_type"]) or "Unknown"])
        why = " · ".join(str(first[k]) for k in ("space_type", "unit", "operating_area", "condition", "system", "orientation"))
        if first["volume"] and len({attrs[i]["storey"] for i in m}) > 1:
            why += f" · {first['volume']}: one air volume over {len({attrs[i]['storey'] for i in m})} storeys"
        elif first["volume"]:
            why += f" · {first['volume']}"
        if unknown(first):
            why += f" · NOT GROUPED: {', '.join(unknown(first))} unknown"
        mg = next((x for x in zcfg.get("merge", []) if first["code"] in x["spaces"]), None)
        if mg:
            why += f" · joined by the modeller: {mg.get('why', '')}"
        zones.append({"zone": name, "members": m, "why": why, "storey": first["storey"],
                      "area": round(sum(attrs[i]["area"] for i in m), 1)})
    zones.sort(key=lambda z: (order[z["storey"]], attrs[z["members"][0]]["code"]))
    root = {find(z["members"][0]): z["zone"] for z in zones}
    apart = [{by_code[c] for c in ka["spaces"] if c in by_code} for ka in zcfg.get("keep_apart", [])]
    apart = [{find(i) for i in s} for s in apart]  # decided apart by the modeller: not proposed again
    props = set()
    for i, js in adj.items():
        for j in js:
            a, b = attrs[i], attrs[j]
            if any(find(i) in s and find(j) in s for s in apart):
                continue
            if find(i) != find(j) and not unknown(a) and not unknown(b) and key(a, ("space_type",)) == key(b, ("space_type",)):
                props.add(tuple(sorted((root[find(i)], root[find(j)]))))
    proposals = [{"zones": list(p), "why": "neighbours equal in every attribute but the space type: joined only with "
                  "the modeller's OK (zones.merge)"} for p in sorted(props)]
    return zones, proposals, questions


def _storey_rank(s: str) -> tuple:
    m = re.match(r"N(S?)(\d+)", s or "")
    return (0, -int(m.group(2))) if m and m.group(1) else (1, int(m.group(2))) if m else (2, 0)


def apply(project, osm, rows: list[dict]) -> dict:
    """Zones by attributes on the compiled OSM; space names and types of air-wall parts; AdditionalProperties."""
    attrs = table(project, osm, rows)
    zones, proposals, questions = group(project, osm, attrs)
    spaces = {s.nameString(): s for s in osm.getSpaces()}
    by_space = {r["space"]: r for r in rows}
    types = {st.nameString(): st for st in osm.getSpaceTypes()}
    for a in attrs:  # a part split off by an air wall takes the type and name of its room
        if a.get("inherits"):
            sp, r = spaces[a["space"]], by_space[a["space"]]
            new = f"{a['code']}-{camel(re.sub(r'[^ ]*[0-9][^ ]*', '', a['name']))}"
            if a["space_type"] in types:
                sp.setSpaceType(types[a["space_type"]])
            sp.setName(new)
            spaces[new] = spaces.pop(a["space"])
            r.update({"space": new, "space_type": a["space_type"], "name": a["name"],
                      "rule": f"part of {a['inherits']}, split off by an air wall"})
            by_space[new] = by_space.pop(a["space"])
            a["space"] = new
    out = {}
    for z in zones:
        members = [attrs[i]["space"] for i in z["members"]]
        zone = spaces[members[0]].thermalZone().get()
        zone.setName(z["zone"])
        zone.resetVolume()  # EnergyPlus computes the volume and ceiling height from the geometry
        zone.resetCeilingHeight()
        for m in members[1:]:
            old = spaces[m].thermalZone().get()
            if old.handle() != zone.handle():
                spaces[m].setThermalZone(zone)
                if not old.spaces():
                    old.remove()
        for m in members:
            by_space[m]["zone"] = z["zone"]
        zp = zone.additionalProperties()
        zp.setFeature("bim2osm:why", z["why"])
        zp.setFeature("bim2osm:spaces", ", ".join(members))
        zp.setFeature("bim2osm:zoning_basis", BASIS)
        out[z["zone"]] = members
    for a in attrs:
        p = spaces[a["space"]].additionalProperties()
        for k in ("description", "identified_as", "unit", "operating_area", "condition", "loads", "system", "orientation"):
            p.setFeature(f"bim2osm:{k}", str(a[k]))
        if a["volume"]:
            p.setFeature("bim2osm:volume", a["volume"])
        p.setFeature("bim2osm:zoning_basis", BASIS)
    return {"zones": out, "table": attrs, "zone_list": zones, "proposals": proposals, "questions": questions}


def write(project, res: dict, out: Path) -> list[Path]:
    """zoning.csv (space → attributes → zone), zones.csv (zone → spaces → why), zoning.xlsx, <storey>-zones.png."""
    attrs, zones = res["table"], res["zone_list"]
    zone_of = {attrs[i]["space"]: z["zone"] for z in zones for i in z["members"]}
    head = ["Space", "Description", "Identified as", "Storey", "Unit", "Space type", "Thermal zone", "Operating area",
            "Condition", "Internal loads (typical of the type)", "System", "Glazed orientation", "Air units (information)"]
    srows = [[a["space"], a["description"], a["identified_as"], a["storey"], a["unit"], a["space_type"], zone_of[a["space"]],
              a["operating_area"], a["condition"], a["loads"], a["system"], a["orientation"],
              " ".join(filter(None, ["supply " + "+".join(sorted(a["air"]["supply"])) if a["air"]["supply"] else "",
                                     "extract " + "+".join(sorted(a["air"]["extract"])) if a["air"]["extract"] else ""])) or "—"]
             for a in sorted(attrs, key=lambda a: (_storey_rank(a["storey"]), a["code"]))]
    zrows = [[z["zone"], z["storey"], ", ".join(attrs[i]["space"] for i in z["members"]), z["area"], z["why"]] for z in zones]
    zhead = ["Thermal zone", "Storey", "Spaces", "Area (m2)", "Why (what its spaces share)"]
    files = [out / "zoning.csv", out / "zones.csv"]
    for f, h, rr in ((files[0], head, srows), (files[1], zhead, zrows)):
        with open(f, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(h)
            w.writerows(rr)
    files.append(_xlsx(out / "zoning.xlsx", head, srows, zhead, zrows, res["proposals"], res["questions"]))
    files += plans(attrs, zones, out)
    files.append(condition_plan(attrs, out / "conditions.png"))
    return files


CONDITION_COLOURS = {"conditioned": (230, 120, 80), "indirectly conditioned": (245, 200, 120), "unconditioned": (150, 190, 225),
                     "outside envelope": (200, 200, 200), UNKNOWN: (230, 60, 160)}


def condition_plan(attrs: list[dict], path: Path) -> Path:
    """Every storey in one image, each space coloured by its condition (phase 5 sheet, decision 3): what the modeller
    checks against the heated area and the systems before the zones."""
    from PIL import Image, ImageDraw, ImageFont
    from shapely.ops import unary_union

    def font(n, bold=False):
        try:
            return ImageFont.truetype(f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if bold else ''}.ttf", n)
        except OSError:
            return ImageFont.load_default()

    storeys = sorted({a["storey"] for a in attrs}, key=_storey_rank)
    x0, y0, x1, y1 = unary_union([a["fp"] for a in attrs]).bounds
    nc = 3 if len(storeys) > 4 else max(1, len(storeys))
    cw = 900
    sc = (cw - 40) / max(x1 - x0, 1e-6)
    ch = int((y1 - y0) * sc) + 70
    rows = -(-len(storeys) // nc)
    W, H = nc * cw + 40, 190 + rows * ch + 20
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    count = {c: sum(1 for a in attrs if a["condition"] == c) for c in CONDITION_COLOURS}
    d.text((40, 25), "Condition of each space", font=font(34, True), fill="black")
    X = 40
    for c, rgb in CONDITION_COLOURS.items():
        if not count[c]:
            continue
        d.rectangle([X, 92, X + 28, 120], fill=rgb, outline=(30, 30, 30))
        label = f"{c} ({count[c]})"
        d.text((X + 38, 93), label, font=font(22), fill="black")
        X += 38 + int(d.textlength(label, font=font(22))) + 40
    d.text((40, 140), "number = space code · stair enclosures and lift shafts count on each storey",
           font=font(19), fill=(90, 90, 90))
    for k, st in enumerate(storeys):
        ox, oy = 40 + (k % nc) * cw, 190 + (k // nc) * ch
        d.text((ox, oy), st, font=font(26, True), fill="black")
        here = sorted((a for a in attrs if a["storey"] == st), key=lambda a: -a["area"])
        for a in here:
            for q in getattr(a["fp"], "geoms", [a["fp"]]):
                d.polygon([(ox + (x - x0) * sc, oy + 45 + (y1 - y) * sc) for x, y in q.exterior.coords],
                          fill=CONDITION_COLOURS.get(a["condition"], CONDITION_COLOURS[UNKNOWN]), outline=(255, 255, 255))
        for a in here:
            p = a["fp"].representative_point()
            d.text((ox + (p.x - x0) * sc, oy + 45 + (y1 - p.y) * sc), a["code"], font=font(11), fill=(30, 30, 30), anchor="mm")
    im.save(path)
    return path


ATTRIBUTE_SHEET = [
    ("Description", "says what the space is (phase 2), so nothing is grouped by a guess", "IFC room name and number, plans"),
    ("Unit", "rule: a zone never crosses a unit (leasable area; units may go to different tenants)", "IFC unit areas"),
    ("Space type", "rule: one type per zone; neighbours that differ only in type are proposals, joined only with the modeller's OK", "phase 2 programme"),
    ("Storey", "rule: a zone does not cross storeys, except a vertical volume (stair enclosure, lift shaft) or a room split by an air wall", "model"),
    ("Operating area", "rule: same operating hours (ASHRAE 90.1 G: same schedules)", "space type and the areas each air unit serves"),
    ("Condition", "rule: conditioned, indirectly conditioned (no emitter or supply, inside the heated area), unconditioned and outside the envelope are never mixed", "HVAC IFC, IFC heated area"),
    ("Internal loads", "rule: similar gains and setpoint; typical of the type, to verify with real loads (ASHRAE: < 32 W/m2 apart)", "space type"),
    ("System", "rule: same kind of system", "HVAC IFC: air terminals and emitters in each room"),
    ("Glazed orientation", "rule: same solar exposure (±45°)", "model: orientation with most glazing"),
    ("Air units", "information only: which spaces each unit serves", "HVAC IFC"),
]


def _xlsx(path: Path, head, srows, zhead, zrows, proposals, questions) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    sheets = [("Spaces", head, srows), ("Thermal zones", zhead, zrows),
              ("Attributes", ["Attribute", "Purpose", "Source"], [list(r) for r in ATTRIBUTE_SHEET]),
              ("Proposed merges", ["Zone", "Could join", "Why it is only a proposal"], [[*p["zones"], p["why"]] for p in proposals]),
              ("Questions", ["Space", "Missing attributes"], [[q["space"], ", ".join(q["missing"])] for q in questions])]
    wb.remove(wb.active)
    for title, h, rr in sheets:
        ws = wb.create_sheet(title)
        ws.append(h)
        for r in rr:
            ws.append(r)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F4E79")
        for row in ws.iter_rows():
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A2"
        for col in ws.columns:
            n = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(12, n + 2), 70)
    wb.save(path)
    return path


PALETTE = [(230, 25, 75), (60, 180, 75), (0, 130, 200), (245, 130, 48), (145, 30, 180), (70, 240, 240), (240, 50, 230),
           (210, 245, 60), (250, 190, 212), (0, 128, 128), (170, 110, 40), (255, 225, 25), (128, 0, 0), (0, 0, 128), (128, 128, 0)]


def colours(attrs: list[dict], zones: list[dict]) -> dict[str, tuple]:
    """One colour per zone; neighbours (on a storey) never share one; the least used allowed colour, so all show."""
    zid = {i: z["zone"] for z in zones for i in z["members"]}
    nb = defaultdict(set)
    for i, a in enumerate(attrs):
        for j, b in enumerate(attrs):
            if i < j and a["storey"] == b["storey"] and zid[i] != zid[j] \
                    and a["fp"].buffer(0.15).intersection(b["fp"].buffer(0.15)).area > 0.09:
                nb[zid[i]].add(zid[j])
                nb[zid[j]].add(zid[i])
    col: dict[str, int] = {}
    for z in sorted(zones, key=lambda z: -len(nb[z["zone"]])):
        used, cnt = {col.get(n) for n in nb[z["zone"]]}, Counter(col.values())
        free = [c for c in range(len(PALETTE)) if c not in used] or list(range(len(PALETTE)))
        col[z["zone"]] = min(free, key=lambda c: (cnt[c], c))
    return {z: tuple(int((v * 140 + 255 * 115) / 255) for v in PALETTE[c]) for z, c in col.items()}


def plans(attrs: list[dict], zones: list[dict], out: Path) -> list[Path]:
    """One schematic plan per storey: a colour per zone, thick outline per zone, space codes; the list zone → spaces
    below the plan in three columns."""
    import textwrap

    from PIL import Image, ImageDraw, ImageFont
    from shapely.ops import unary_union

    def font(n, bold=False):
        try:
            return ImageFont.truetype(f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if bold else ''}.ttf", n)
        except OSError:
            return ImageFont.load_default()

    col = colours(attrs, zones)
    files = []
    for st in sorted({a["storey"] for a in attrs}, key=_storey_rank):
        zs = [{**z, "here": [i for i in z["members"] if attrs[i]["storey"] == st]} for z in zones
              if any(attrs[i]["storey"] == st for i in z["members"])]
        x0, y0, x1, y1 = unary_union([attrs[i]["fp"] for z in zs for i in z["here"]]).bounds
        W = 2300
        sc = (W - 80) / max(x1 - x0, 1e-6)
        ph = int((y1 - y0) * sc)
        nc, cw = 3, (W - 80) // 3
        blocks = [(z, textwrap.wrap(", ".join(attrs[i]["space"] for i in z["members"]), width=int(cw / 9.2))) for z in zs]
        per = -(-len(blocks) // nc)
        cols = [blocks[k * per:(k + 1) * per] for k in range(nc)]
        top = 150 + ph + 40
        H = top + 60 + max(sum(30 + 22 * len(b[1]) + 18 for b in c) for c in cols) + 40
        im = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(im)

        def P(pts, x0=x0, y1=y1, sc=sc):
            return [(40 + (x - x0) * sc, 150 + (y1 - y) * sc) for x, y in pts]

        pieces = sorted(((zz["zone"], i) for zz in zs for i in zz["here"]), key=lambda t: -attrs[t[1]]["area"])
        for zn, i in pieces:  # large first, so a lift inside a stair enclosure stays visible
            g = attrs[i]["fp"]
            for q in getattr(g, "geoms", [g]):
                d.polygon(P(q.exterior.coords), fill=col[zn], outline=(255, 255, 255))
        for z in zs:
            u = unary_union([attrs[i]["fp"].buffer(0.03) for i in z["here"]]).buffer(-0.03)
            for q in getattr(u, "geoms", [u]):
                d.line(P(q.exterior.coords), fill=(30, 30, 30), width=4)
        for z in zs:
            for i in z["here"]:
                p = attrs[i]["fp"].representative_point()
                d.text(P([(p.x, p.y)])[0], attrs[i]["code"], font=font(17), fill=(20, 20, 20), anchor="mm")
        d.text((40, 30), f"{st}: {len(zs)} thermal zones", font=font(36, True), fill="black")
        d.text((40, 85), "colour = thermal zone (neighbours never share a colour) · thick line = zone · white line and number = space",
               font=font(22), fill=(80, 80, 80))
        d.text((40, top), "Zone → spaces", font=font(26, True), fill="black")
        for k, c in enumerate(cols):
            X, y = 40 + k * cw, top + 50
            for z, lines in c:
                d.rectangle([X, y + 3, X + 26, y + 25], fill=col[z["zone"]], outline=(30, 30, 30))
                d.text((X + 36, y), z["zone"], font=font(19, True), fill="black")
                for t in lines:
                    y += 22
                    d.text((X + 36, y + 6), t, font=font(16), fill=(70, 70, 70))
                y += 40
        f = out / f"{st}-zones.png"
        im.save(f)
        files.append(f)
    return files
