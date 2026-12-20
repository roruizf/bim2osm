"""F2.3 preparation before the compile: a proposal from the IFC inventory and the project.

``bim2osm run <p> --from 2.3`` writes it after integrating the rooms and before ``schema``:

* **Shading** (M3): every element of the IFCs that could shade the building (``envelope_check.SHADE_CLASSES``: the
  main IFC and the other IFCs of ``inputs/ifc/``, e.g. a terrain model) as a *unit* (a curtain wall with its members;
  loose members or beams of one type that stand together; any other element alone), classified with a reason:
  ``horizontal`` (a slab over the facade line; pergola beams as one ``panel``), ``top`` (an inclined canopy, a roof over
  the roof slab), ``screen`` (a curtain wall without glazing or a group of members: ``openings`` with large bays, else
  ``panel``; a site, terrace or retaining wall: ``solid``; a tall railing: ``panel``), ``tree``; or **discarded** with
  the reason and its threshold (``DISCARD``). The kept ones are written as ``ifc_shading.rules`` by IFC GUID
  (``ifc_guid``), each with ``why: "proposed from the IFC inventory: <reason>"``.
* **Doors** (M4): the exterior doors (on the outline of their storey) by IFC type with their materials: GlassDoor when
  every door of the type has a glass material, Door when none has; a type without material or with mixed materials is a
  question.
* **Unused**: exterior glazing that no exterior surface will hold (and is not excluded).
* **Site**: the IFCs that hold site elements, whether ``context`` (neighbours from outside sources) is configured.
* **Basement**: storeys below z 0 whose outline hosts IFC openings -> ``ifc_openings.exposed_below_grade``.

What the IFC states goes in as *info* (applied only to a part the project has not decided yet: no ``ifc_shading``, no
``ifc_openings``, no ``exposed_below_grade``); the block it writes carries ``"proposed": "r<k>"`` (the F2.3 revision it
was written for) and, while gate F2.3 is not approved, each run writes it again from the current code and IFC (``merge``:
the entries of the modeller's answers stay); a block without the marker (hand-written, or the marker removed: the
modeller took it over) and any block once F2.3 is approved is never rewritten. What is really open is a *question*
whose options carry the exact ``project.json`` changes. With questions, the run stops before compiling and publishes them on the F2.3 review page
(revision ``r<k>``); the next run reads ``r<k>/feedback.yaml``, applies the answers (``why: "modeller, F2.3 r<k>
Q-<nn>"``), echoes them and compiles once. Audit G10 uses the same classification (``classify``): a candidate
discarded here is "not a shade" there.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path

import numpy as np
from shapely.geometry import MultiPoint, Point, Polygon
from shapely.ops import unary_union

from bim2osm.layout import Layout, config_path, phase_file, schema_of

PREFIX = "proposed from the IFC inventory"
# thresholds of the classification (metres, square metres): stated in every reason that uses them
SITE_LOW = 1.5        # a site element lower than this casts no shade on the building
GROUND_LOW = 1.2      # an element of the building IFC whose top is less than this over the ground or the roof under it
RAILING_LOW = 1.5     # a railing lower than this barely shades at the coarsest level
OUTSIDE_SHARE = 0.5   # a retaining wall shades a sunken opening with at least this share of its plan outside
FLUSH = 0.3           # reaching out of the facade less than this: flush with it (cladding, the wall itself)
ROD = 0.2             # thinner than this in two directions: a rod, pipe, rail or snow guard
SMALL = 2.0           # largest side (bounding box, or silhouette of a solid element) smaller than this: too small
ROOF_MIN = 10.0       # on the roof, only a roof or slab with at least this plan area shades (a pitched roof)
SUNKEN = 5.0          # below the ground, a wall within this distance of a below-grade opening shades it
SUNKEN_HIGH = 1.5     # ... when it is at least this high
BAY = 1.0             # a screen with an open bay of at least this area is laid with screen_mode "openings"
GLAZING_ASK = 1.0     # unused exterior glazing larger than this is a question
OUTLINE_TOL = 0.6     # an opening within this distance of its storey outline lies on the envelope
TREE_TRANSMITTANCE = {"deciduous": 0.5, "conifer": 0.2}  # the values the projects used so far (one value all year)
ASSUMED = "transmittance assumed: deciduous 0.5 / conifer 0.2, no source in the IFC"

TREE = re.compile(r"tree|puu|baum|arbre|[áa]rbol", re.IGNORECASE)
DECIDUOUS = re.compile(r"deciduous|lehti|maple|vaahtera|birch|koivu|oak|tammi|linden|lehmus|saarni|rowan|pihlaja|aspen|"
                       r"haapa|willow|paju|elm|jalava|alder|leppä|cherry|kirsikka|apple|omena", re.IGNORECASE)
CONIFER = re.compile(r"conifer|havu|spruce|kuusi|pine|mänty|\bfir\b|pihta|cedar|cypress|juniper|kataja|yew", re.IGNORECASE)
GROUND = re.compile(r"toposolid|sub-division|topography|terrain", re.IGNORECASE)
STAIR = re.compile(r"stair|porras|tikas|ladder|ramp|luiska", re.IGNORECASE)
NO_MATERIAL = {"", "<unnamed>", "default"}


# ----------------------------------------------------------------------------------------------- the building

def prisms_from_rooms(project) -> list[tuple]:
    """The building as prisms (plan, z bottom, z top) from the integrated rooms (``<level>-rooms.dxf`` of stage B) and
    the plates with their own outline and height (``plates``, ``<level>-<plate>-envelope.json``), before any compile;
    a room of ``room_heights`` with its own height. The format of ``ifc_openings._space_prisms``, one prism per storey
    height."""
    from bim2osm.rooms import read_rooms
    from bim2osm.stack import _elevations

    cfg = project.cfg
    levels = cfg.get("levels") or []
    if not levels:
        return []
    z = _elevations(levels, cfg.get("base_floor", levels[0]["name"]))
    by: dict = {}
    for lv in levels:
        name, h = lv["name"], lv.get("height")
        f = schema_of(project.work) / f"{name}-rooms.dxf"
        if not h:
            continue
        for room in (read_rooms(f).values() if f.exists() else []):
            own = [float(r["height"]) for r in cfg.get("room_heights", [])
                   if r.get("level") == name and room.buffer(0.01).contains(Point(*r["at"]))]
            by.setdefault((z[name], z[name] + (own[0] if own else float(h))), []).append(room.buffer(0))
        for pl in (cfg.get("plates") or {}).get(name, []):
            g = schema_of(project.work) / f"{name}-{pl['name']}-envelope.json"
            if g.exists():
                q = Polygon(json.loads(g.read_text())["polygon"]).buffer(0)
                by.setdefault((z[name], z[name] + float(pl.get("height", h))), []).append(q)
    return [(unary_union(qs), z0, z1) for (z0, z1), qs in sorted(by.items())]


def _foot(prisms, lo: float, hi: float):
    """The plan of the storeys that overlap the height range [lo, hi] (by more than 0.15 m: eaves a little below a
    roof top do not overlap the storey under it)."""
    got = [q for q, z0, z1 in prisms if z0 < hi - 0.15 and z1 > lo + 0.15]
    return unary_union(got) if got else Polygon()


def _boundary_distance(poly, pt: Point) -> float:
    return min((g.exterior.distance(pt) for g in getattr(poly, "geoms", [poly]) if g.geom_type == "Polygon"),
               default=float("inf"))


def on_outline(el: dict, prisms, tol: float = OUTLINE_TOL) -> bool:
    """An opening on the envelope: its centre within ``tol`` m of the outline of the storey at its mid height."""
    P = el["pts"].astype(float)
    lo, hi = P.min(axis=0), P.max(axis=0)
    zm = (lo[2] + hi[2]) / 2
    foot = unary_union([q for q, z0, z1 in prisms if z0 <= zm <= z1] or [Polygon()])
    return not foot.is_empty and _boundary_distance(foot, Point(*((lo[:2] + hi[:2]) / 2))) <= tol


def over_roof(el: dict, prisms) -> bool:
    """Sloped glazing just above the top of a storey, as ``envelope_check.assign`` takes it (``roof_glazing``, its
    plan silhouette over the storey's plan by at least ``ROOF_MIN_AREA``), and not inside a storey (no storey at its
    mid height under half of its plan): a skylight on a curb, which the compile lays on that roof."""
    from bim2osm.envelope_check import ROOF_MIN_AREA, plan_silhouette, roof_glazing

    sil = plan_silhouette(el)
    if sil.is_empty:
        return False
    z = el["pts"][:, 2].astype(float)
    zm = (float(z.min()) + float(z.max())) / 2
    if any(z0 < zm < z1 and sil.intersection(q).area >= 0.5 * sil.area for q, z0, z1 in prisms):
        return False  # inside a storey
    return any(roof_glazing(el, z1) and sil.intersection(q.buffer(0.05)).area >= ROOF_MIN_AREA for q, z0, z1 in prisms)


def _opening(e: dict) -> bool:
    return e["cls"] in ("IfcWindow", "IfcDoor") or (e["cls"] == "IfcPlate" and e["glass"])


def _hatch(e: dict) -> bool:
    """A door lying flat (a roof or floor hatch)."""
    span = e["pts"].max(axis=0) - e["pts"].min(axis=0)
    return float(span[2]) < 0.3 and float(span[2]) < min(float(span[0]), float(span[1]))


def below_grade_openings(elements: list[dict], prisms) -> list[dict]:
    """Windows, doors and glazed panels of the main IFC on the outline of a storey below z 0."""
    if not elements:
        return []
    main = elements[0]["source"]
    out = []
    for e in elements:
        if e["source"] != main or not _opening(e) or _hatch(e):
            continue
        P = e["pts"].astype(float)
        if (P[:, 2].min() + P[:, 2].max()) / 2 < 0 and on_outline(e, prisms):
            out.append(e)
    return out


# ----------------------------------------------------------------------------------------------- units

def _bbox(els):
    P = np.vstack([e["pts"] for e in els]).astype(float)
    return P.min(axis=0), P.max(axis=0)


def _clusters(groups: list[list[dict]], gap: float = 0.3) -> list[list[dict]]:
    """Loose members whose boxes are within ``gap`` m of each other form one device (as ``ifc_openings`` ``group``)."""
    boxes = [_bbox(g) for g in groups]
    parent = list(range(len(groups)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            (a0, a1), (b0, b1) = boxes[i], boxes[j]
            if np.all(a0 - gap <= b1) and np.all(b0 - gap <= a1):
                parent[find(i)] = find(j)
    out: dict[int, list[dict]] = {}
    for i in range(len(groups)):
        out.setdefault(find(i), []).extend(groups[i])
    return list(out.values())


def _shade_class(e: dict) -> bool:
    from bim2osm.envelope_check import SHADE_CLASSES

    return e["cls"] in SHADE_CLASSES or (e["cls"] == "IfcPlate" and not e["glass"])


def _unit(els: list[dict], cluster: bool = False) -> dict:
    e0 = els[0]
    cw = bool(e0.get("parent_id"))
    lo, hi = _bbox(els)
    if cw:
        head = {"id": e0["parent_id"], "guid": e0["parent_guid"], "cls": "IfcCurtainWall", "name": e0["parent"]}
    else:
        head = {"id": e0["id"], "guid": e0["guid"], "cls": e0["cls"], "name": e0["name"]}
    names = sorted({e["name"] for e in els}) if cluster else [head["name"]]
    return {**head, "type": e0["type"], "source": e0["source"], "els": els, "cluster": cluster, "curtain_wall": cw,
            "guids": [e["guid"] for e in els] if cluster else [head["guid"]],
            "ids": sorted({e["id"] for e in els} | ({e0["parent_id"]} if cw else set())),
            "label": names[0] + (f" (+{len(names) - 1})" if len(names) > 1 else ""),
            "external": any(e["external"] for e in els), "lo": lo, "hi": hi}


def units(elements: list[dict]) -> tuple[list[dict], list[list[dict]]]:
    """(units, loose members): a curtain wall with every part (its glazed panels too), any other shading element alone;
    loose IfcMember / IfcBeam elements (not in a curtain wall) are returned apart, grouped by source, class and type,
    to be clustered after the canopies are known."""
    by: dict = {}
    for e in elements:
        if not (e.get("parent_id") or _shade_class(e)):
            continue
        by.setdefault((e["source"], e.get("parent_id") or e["id"]), []).append(e)
    out, loose = [], {}
    for (src, _), els in by.items():
        e0 = els[0]
        if not e0.get("parent_id") and e0["cls"] in ("IfcMember", "IfcBeam"):
            loose.setdefault((src, e0["cls"], e0["type"]), []).append(els)
            continue
        out.append(_unit(els))
    return out, list(loose.values())


# ----------------------------------------------------------------------------------------------- measures

def union_of_triangles(parts, min_area: float):
    """The union of the triangles ``q[faces]`` of every (q: points in 2D, faces) of ``parts``, those of area <= min_area
    left out: built and joined as arrays (one triangle at a time took 3/4 of the audit, 2026-12-19; same result)."""
    import shapely

    arrs = [np.asarray(q, dtype=float)[np.asarray(f, dtype=int)] for q, f in parts if len(f)]
    if not arrs:
        return Polygon()
    t = shapely.polygons(np.concatenate(arrs))
    t = t[shapely.area(t) > min_area]
    return shapely.union_all(shapely.make_valid(t)) if len(t) else Polygon()


def _silhouette(els, a: int, b: int):
    return union_of_triangles([(e["pts"][:, [a, b]], e["faces"]) for e in els], 1e-7)


def _plan(u):
    """Its plan: the projection of its faces (a large L-shaped canopy is not its convex hull)."""
    sil = _silhouette(u["els"], 0, 1)
    if sil.area > 1e-4:
        return sil
    P = np.vstack([e["pts"] for e in u["els"]]).astype(float)
    return MultiPoint([tuple(p) for p in P[:, :2]]).convex_hull.buffer(0.02)


def _tilted_share(els) -> float:
    """Share of the upward-facing area that is inclined more than 3 degrees (an inclined canopy, a pitched roof)."""
    up = tilt = 0.0
    for e in els:
        P = e["pts"].astype(float)
        for f in e["faces"]:
            n = np.cross(P[f[1]] - P[f[0]], P[f[2]] - P[f[0]])
            area = np.linalg.norm(n) / 2
            if area < 1e-6:
                continue
            nz = n[2] / (2 * area)
            if nz > 0.2:
                up += area
                if nz < 0.9986:  # cos 3 deg
                    tilt += area
    return tilt / up if up else 0.0


def _bays(u) -> float:
    """Largest open bay (m2) of a screen in its own plane: the gaps between slats closed (0.2 m), the rest open."""
    span = u["hi"] - u["lo"]
    ax = 0 if span[0] < span[1] else 1
    a = 1 - ax
    solid = _silhouette(u["els"], a, 2).buffer(0.1, join_style=2).buffer(-0.1, join_style=2)
    rect = Polygon([(u["lo"][a], u["lo"][2]), (u["hi"][a], u["lo"][2]), (u["hi"][a], u["hi"][2]), (u["lo"][a], u["hi"][2])])
    hole = rect.difference(solid)
    return max((g.area for g in getattr(hole, "geoms", [hole])), default=0.0)


def _species(text: str) -> str | None:
    d, c = bool(DECIDUOUS.search(text)), bool(CONIFER.search(text))
    return "deciduous" if d and not c else "conifer" if c and not d else None


def _is_tree(u) -> bool:
    if u["cls"] != "IfcGeographicElement":
        return False
    if TREE.search(f"{u['name']} {u['type']}"):
        return True
    span = u["hi"] - u["lo"]
    w, d = sorted([float(span[0]), float(span[1])])
    return w >= 2.0 and d / w <= 1.5 and float(span[2]) >= 3.0  # a crown: round in plan, taller than a person


def _merged(prisms) -> list[tuple]:
    """One prism per height range (the spaces of an OSM come one by one)."""
    by: dict = {}
    for q, z0, z1 in prisms:
        by.setdefault((round(z0, 2), round(z1, 2)), []).append(q)
    return [(unary_union(qs), z0, z1) for (z0, z1), qs in sorted(by.items())]


def _outside(lo: float, hi: float, covering: list[tuple]) -> list[tuple]:
    """The parts of the height range [lo, hi] that no prism over the element's plan holds (longer than 0.15 m)."""
    segs = [(lo, hi)]
    for z0, z1 in covering:
        segs = [p for a, b in segs for p in ((a, min(b, z0)), (max(a, z1), b)) if p[1] - p[0] > 1e-6]
    tol = min(0.15, 0.5 * (hi - lo))  # a thin slab outside is outside
    return [(a, b) for a, b in segs if b - a > tol or (a, b) == (lo, hi)]


def _measure(u, prisms, main: str) -> None:
    lo, hi = u["lo"], u["hi"]
    plan = _plan(u)
    covering = [(z0, z1) for q, z0, z1 in prisms if q.intersection(plan).area >= 0.5 * plan.area]  # mostly over it
    out = _outside(float(lo[2]), float(hi[2]), covering)
    if covering:  # what sinks under the lowest storey over it is a foundation, not outside
        out = [(a, b) for a, b in out if b > min(z0 for z0, _ in covering) + 0.05]
    own = _foot(prisms, float(lo[2]), float(hi[2]))  # the storeys at its own height
    beside = plan.difference(own.buffer(0.05)) if not own.is_empty else plan  # its plan outside them (an overhang)
    u["inside_volume"] = not out and beside.area <= 0.01  # within the spaces' plan and height
    u["above_lower_roof"] = bool(out) and bool(covering)  # a part rises past the roof of the storey under it
    zo = (min(a for a, _ in out), max(b for _, b in out)) if out else (float(lo[2]), float(hi[2]))
    u["outside_z_m"] = [round(zo[0], 2), round(zo[1], 2)]
    foot = _foot(prisms, *zo)  # the storeys beside its part outside the building (above a lower roof, say)
    part = plan if out else beside  # the part outside: what the thresholds measure
    x0, y0, x1, y1 = part.bounds if not part.is_empty else (0, 0, 0, 0)
    h = zo[1] - zo[0]
    u["out_faces_m2"] = round(max((x1 - x0) * h, (y1 - y0) * h, (x1 - x0) * (y1 - y0)), 2)  # its box: a pergola whole
    u["out_plan_m2"] = round(part.area, 2)
    whole = unary_union([q for q, _, _ in prisms]) if prisms else Polygon()
    under = [z1 for _, z1 in covering]
    u["site"] = u["source"] != main
    u["outside_share"] = round(plan.difference(foot.buffer(0.05)).area / plan.area, 3) if not foot.is_empty else 1.0
    u["on_roof"] = foot.is_empty and bool(under) and bool(out)  # its part outside stands over the building, beside nothing
    u["covering_tops"] = under
    below = [z1 for z1 in under if z1 <= lo[2] + 0.15]
    u["base_z"] = max(below, default=0.0)  # what it stands on: the ground, or a roof
    u["above_roof_m"] = round(float(lo[2] - max(under)), 2) if under else None
    ref = foot if not foot.is_empty else whole
    if ref.is_empty:
        u["sticks_out_m"] = 99.0
    else:
        pts = [c for g in getattr(plan, "geoms", [plan]) if g.geom_type == "Polygon" for c in g.exterior.coords]
        u["sticks_out_m"] = round(float(max((ref.distance(Point(*p)) for p in pts), default=0.0)), 2)
    span = hi - lo
    u["size_m"] = [round(float(x), 2) for x in span]
    u["z_m"] = [round(float(lo[2]), 2), round(float(hi[2]), 2)]
    u["plan_m2"] = round(plan.area, 2)
    u["_plan"] = plan


# ----------------------------------------------------------------------------------------------- classification

def _keep(u, kind: str, reason: str, **opts) -> dict:
    u.update(verdict="shade", kind=kind, reason=reason, **opts)
    return u


def _drop(u, reason: str) -> dict:
    u.update(verdict="discarded", reason=reason)
    return u


def _ask(u, kind: str, reason: str, **opts) -> dict:
    u.update(verdict="ask", kind=kind, reason=reason, **opts)
    return u


def _decide(u, sunken: list[dict]) -> dict:
    """The verdict of one measured unit (see the module docstring and the thresholds above)."""
    lo, hi = u["lo"], u["hi"]
    span = hi - lo
    height = float(span[2])
    label = f"{u['name']} {u['type']}"
    if u["curtain_wall"] and any(e["glass"] for e in u["els"]):
        return _drop(u, "glazed curtain wall: an opening, not a shade")
    if u["cls"] == "IfcPlate" and any(e["glass"] for e in u["els"]):
        return _drop(u, "glazed panel: an opening, not a shade")
    if u["site"] and GROUND.search(label):
        return _drop(u, "the ground itself (terrain, sub-division)")
    if u["cls"] in ("IfcStair", "IfcRamp", "IfcStairFlight", "IfcRampFlight") or STAIR.search(label):
        return _drop(u, "a stair, ladder or ramp: not a shading device")
    if hi[2] < 0.05:
        near = [o for o in sunken if u["_plan"].distance(Point(*o["pts"][:, :2].astype(float).mean(axis=0))) <= SUNKEN]
        if near and height >= SUNKEN_HIGH and u["outside_share"] >= OUTSIDE_SHARE and u["cls"] == "IfcWall":
            return _keep(u, "screen", f"retaining wall {height:.1f} m high in front of a below-grade opening "
                                      f"({near[0]['type'] or near[0]['name']}, within {SUNKEN:g} m): a sunken entrance",
                         screen_mode="solid")
        return _drop(u, "at or below the ground (top below z 0.05 m)")
    if u["inside_volume"]:
        return _drop(u, "inside the building volume (within the plan and height of its spaces)")
    if u["cls"] in ("IfcSlab", "IfcRoof") and not _tilted_share(u["els"]) > 0.5 and \
            any(lo[2] - 0.5 <= z1 <= hi[2] + 0.05 for z1 in u["covering_tops"]) and not u["above_lower_roof"] and \
            (u["sticks_out_m"] < FLUSH or u["out_plan_m2"] < SMALL):  # an overhang that passes them is a shade
        return _drop(u, "the roof or floor slab of the storey under it: part of the envelope")
    if u["site"] and hi[2] < SITE_LOW:
        return _drop(u, f"a site element lower than {SITE_LOW:g} m: no shade on the building")
    if u["cls"] == "IfcRailing" and height < RAILING_LOW:
        return _drop(u, f"a railing {height:.2f} m high (< {RAILING_LOW:g} m): barely shades at the coarsest level")
    if not (u["curtain_wall"] or u["cluster"]) and sorted(float(x) for x in span)[1] < ROD:
        return _drop(u, f"a rod, pipe or rail: thinner than {ROD:g} m in two directions")
    if u["on_roof"]:
        tilted = _tilted_share(u["els"]) > 0.5
        if u["cls"] in ("IfcRoof", "IfcSlab") and u["plan_m2"] >= ROOF_MIN and tilted:
            return _keep(u, "top", f"a pitched roof over the roof slab ({u['plan_m2']:.0f} m2, eaves included): its "
                                   "upward faces")
        if u["cls"] in ("IfcRoof", "IfcSlab") and u["plan_m2"] >= ROOF_MIN and u["above_roof_m"] >= 0.5:
            return _keep(u, "horizontal", f"a flat roof {u['above_roof_m']:.1f} m over the roof below: its top face")
        if u["cls"] in ("IfcRoof", "IfcSlab") and u["plan_m2"] >= ROOF_MIN:
            return _drop(u, f"the roof of the storey below ({u['above_roof_m']:.2f} m over it, < 0.5 m): part of the "
                            "envelope")
        return _drop(u, f"on the roof and not a roof or slab of {ROOF_MIN:g} m2 or more: it shades only the roof")
    if not u["site"] and hi[2] - u["base_z"] < GROUND_LOW and (u["base_z"] <= 0 or lo[2] >= u["base_z"] - 0.15):
        # on the ground, or standing on a roof (not a screen that rises past a lower roof)
        return _drop(u, f"top less than {GROUND_LOW:g} m over the ground or the roof under it (kerb, upstand, parapet, "
                        "coping, low wall)")
    if not u["site"] and u["sticks_out_m"] < FLUSH:
        return _drop(u, f"flush with the facade: reaches {u['sticks_out_m']:.2f} m out (< {FLUSH:g} m)")
    if u["curtain_wall"] and len(u["els"]) < 3:
        return _drop(u, "a curtain wall left with fewer than 3 members (loose mullions): not a screen")
    faces = u["out_faces_m2"]  # the size of its part outside the building is what can shade
    solid = not (u["curtain_wall"] or u["cluster"] or _is_tree(u))  # a curtain wall of members is a designed device
    if not u["curtain_wall"] and (faces < SMALL or (solid and max(
            _silhouette(u["els"], a, b).area for a, b in ((0, 2), (1, 2), (0, 1))) < SMALL)):
        return _drop(u, f"too small to shade: its largest side is under {SMALL:g} m2")
    if _is_tree(u):
        sp = _species(label)
        if sp:
            return _keep(u, "tree", f"tree ({sp}, {height:.1f} m): one crown panel facing the building; {ASSUMED}",
                         transmittance=TREE_TRANSMITTANCE[sp], species=sp)
        if DECIDUOUS.search(label) and CONIFER.search(label):  # e.g. a deciduous family with a spruce type
            return _ask(u, "tree", f"tree ({height:.1f} m): its IFC names say both deciduous and conifer",
                        species=_species(u["type"]) or "deciduous")
        return _ask(u, "tree", f"tree ({height:.1f} m): the IFC does not say deciduous or conifer", species="deciduous")
    low_side = min(float(span[0]), float(span[1]))
    flat = height < 0.5 * low_side or (height <= 0.6 and height < low_side)  # lies more than it stands
    if u["curtain_wall"] or (u["cluster"] and not flat):
        bay = _bays(u)
        what = f"curtain wall without glazing ({len(u['els'])} members)" if u["curtain_wall"] else \
            f"group of {len(u['els'])} members ({u['type'] or u['cls']})"
        if bay >= BAY:
            return _keep(u, "screen", f"{what}: a slat screen with open bays up to {bay:.1f} m2 (>= {BAY:g} m2), "
                                      "dense zones as panels", screen_mode="openings")
        return _keep(u, "screen", f"{what}: a slat screen, one panel with its open share", screen_mode="panel")
    if u["cluster"]:
        return _keep(u, "horizontal", f"pergola: {len(u['els'])} beams or members ({u['type'] or u['cls']}) as one plate "
                                      "with their open share seen from above", panel=True)
    if flat:
        if _tilted_share(u["els"]) > 0.5:
            return _keep(u, "top", f"inclined canopy outside the facade (reaches {u['sticks_out_m']:.1f} m out)")
        return _keep(u, "horizontal", f"slab overhanging the facade by {u['sticks_out_m']:.1f} m: its top face")
    if u["cls"] == "IfcRailing":
        return _keep(u, "screen", f"railing {height:.1f} m high: one panel with its open share", screen_mode="panel")
    if u["cls"] == "IfcShadingDevice":  # a fin or vertical louvre declared as a shading device (a flat one is above)
        return _keep(u, "screen", f"vertical shading device {height:.1f} m high (fin or louvre): one opaque panel",
                     screen_mode="solid")
    if u["cls"] in ("IfcWall", "IfcPlate", "IfcCovering", "IfcMember", "IfcBeam", "IfcSlab", "IfcRoof"):
        if u["covering_tops"] and not u["site"]:  # a wall of a lower part (a car park) rising past its roof
            rise = hi[2] - max((z for z in u["covering_tops"] if z <= hi[2]), default=lo[2])
            if u["cls"] == "IfcWall" and rise < GROUND_LOW:
                return _drop(u, f"a parapet: rises {rise:.2f} m above a lower roof of the building (< {GROUND_LOW:g} m)")
            return _keep(u, "screen", f"wall rising {rise:.1f} m above the roof of a lower part of the building: opaque, "
                                      "its openings open", screen_mode="solid")
        where = "site wall" if u["site"] else "terrace or garden wall"
        return _keep(u, "screen", f"{where} {height:.1f} m high outside the building: opaque, its openings open",
                     screen_mode="solid")
    return _ask(u, "screen", f"{u['cls']} {height:.1f} m high outside the building: what it is is not clear from the IFC",
                screen_mode="solid")


def _covered(u, canopies) -> dict | None:
    """A flat unit lying under a kept canopy (most of its plan, at most 1 m below its top)."""
    for c in canopies:
        if c is u or c["hi"][2] < u["hi"][2] - 0.05 or c["lo"][2] > u["hi"][2] + 1.0:
            continue
        if u["_plan"].intersection(c["_plan"]).area >= 0.8 * u["_plan"].area:
            return c
    return None


def classify(elements: list[dict], prisms) -> list[dict]:
    """Every shading unit of the inventory with its verdict ("shade", "discarded", "ask"), kind, options and reason.
    ``prisms``: the building as [(plan, z bottom, z top)] (``prisms_from_rooms``, or ``_space_prisms`` of an OSM)."""
    if not elements:
        return []
    main = elements[0]["source"]
    prisms = _merged(prisms)
    sunken = below_grade_openings(elements, prisms)
    found, loose = units(elements)
    for u in found:
        _measure(u, prisms, main)
        _decide(u, sunken)
    canopies = [u for u in found if u.get("verdict") == "shade" and u["kind"] in ("horizontal", "top")]
    for u in found:  # a flat element under a canopy is covered by it
        flat = u["size_m"][2] <= 0.6
        if u.get("verdict") == "shade" and flat and u["kind"] == "horizontal" and (c := _covered(u, canopies)):
            _drop(u, f"under {c['name']}: covered by it")
    for groups in loose:  # loose members: those under a canopy out, the rest clustered into devices
        rest = []
        for g in groups:
            one = _unit(g)
            _measure(one, prisms, main)
            c = _covered(one, canopies) if one["size_m"][2] <= 0.6 else None
            if c is not None and one["outside_share"] >= OUTSIDE_SHARE:
                found.append(_drop(one, f"under {c['name']}: covered by it"))
            else:
                rest.append(g)
        for cl in _clusters(rest):
            single = len({e["id"] for e in cl}) == 1
            u = _unit(cl, cluster=not single)
            _measure(u, prisms, main)
            found.append(_decide(u, sunken))
    return by_type(found)


def by_type(found: list[dict]) -> list[dict]:
    """Rules by type, as the modeller writes them: the units of one IFC type (source file, IFC class and type name) that
    pass the thresholds on their own measures take the kind most of them were given, then the options most of those of
    that kind have (the first in a tie), so the type has one rule. A discard (too low, too small, too thin, inside, below
    the ground...) is never undone by the type: the coarsest detail that keeps the result. A tree whose names disagree
    stays a question."""
    from collections import Counter

    keys = ("screen_mode", "panel", "transmittance", "species")
    opts_of = lambda u: tuple((k, u[k]) for k in keys if k in u)
    group = lambda u: (u["source"], u["cls"], u["type"])
    kept: dict = {}
    for u in found:
        if u.get("verdict") == "shade" and u["type"]:
            kept.setdefault(group(u), []).append(u)
    for u in found:
        members = kept.get(group(u))
        if not members or u.get("verdict") not in ("shade", "ask") or (u["verdict"] == "ask" and u["kind"] == "tree"):
            continue
        kind = Counter(m["kind"] for m in members).most_common(1)[0][0]
        opts = Counter(opts_of(m) for m in members if m["kind"] == kind).most_common(1)[0][0]
        if u["verdict"] == "shade" and (u["kind"], opts_of(u)) == (kind, opts):
            continue
        for k in keys:
            u.pop(k, None)
        _keep(u, kind, f"{u['reason']}; as most units of its IFC type {u['type']}: rules by type", **dict(opts))
    return found


# ----------------------------------------------------------------------------------------------- the proposal

def _rel(project, source: str, files: dict) -> str | None:
    p = files.get(source)
    return p.relative_to(project.root).as_posix() if p is not None else None


def shading_rules(project, found: list[dict], files: dict, answers: dict | None = None,
                  keep_declined: bool = False) -> list[dict]:
    """``ifc_shading.rules`` for the kept units, one rule per source, class, kind, options and IFC type, by GUID."""
    rules: dict = {}
    main = next(iter(files)) if files else None
    dec = set() if keep_declined else declined(project.cfg)  # left out by the modeller: never proposed again
    for u in found:
        if u.get("verdict") != "shade" or set(u["guids"]) <= dec:
            continue
        opts = {k: u[k] for k in ("screen_mode", "panel", "transmittance") if k in u}
        key = (u["source"], u["cls"] if not u["cluster"] else u["els"][0]["cls"], u["kind"], json.dumps(opts, sort_keys=True),
               u["cluster"], u["type"])
        rules.setdefault(key, []).append(u)
    out = []
    for (src, cls, kind, opts, cluster, typ), us in rules.items():
        rule = {}
        if src != main:
            path = files[src]
            rule.update(ifc=_rel(project, src, files), ifc_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        rule.update(ifc_class=cls, ifc_guid=sorted({g for u in us for g in u["guids"]} - dec), kind=kind, **json.loads(opts))
        if cls == "IfcCurtainWall":
            rule["without_glazing"] = True
        if cluster:
            rule["group"] = True
        names = [u["label"] for u in us]
        more = f" (and {len(us) - 1} more of this kind, each measured in proposal.json)" if len(us) > 1 else ""
        rule["why"] = (f"{PREFIX}: {us[0]['reason']}{more}; {len(us)} element(s): " + ", ".join(names[:6])
                       + (f" (+{len(names) - 6})" if len(names) > 6 else ""))
        out.append(rule)
    return out


def declined_entries(cfg: dict | None) -> list[tuple[set[str], dict]]:
    """The entries of ``ifc_shading.declined`` with their GUIDs, [(guids, entry)]: a hand-written note (not a mapping,
    no ``ifc_guid`` or an empty one) is skipped, never an error."""
    out = []
    for d in ((cfg or {}).get("ifc_shading") or {}).get("declined", []) or []:
        if not isinstance(d, dict) or not d.get("ifc_guid"):  # a hand-written note: no GUID to leave out
            continue
        guids = {g for g in (d["ifc_guid"] if isinstance(d["ifc_guid"], list) else [d["ifc_guid"]]) if g}
        if guids:
            out.append((guids, d))
    return out


def declined(cfg: dict | None) -> set[str]:
    """GUIDs the modeller left out of the shading in a questions round (``ifc_shading.declined``: [{ifc_guid, why}]):
    never proposed or asked again, "declined by the modeller" in G10, and a final exclusion over every shading rule
    (``without_declined``, and the compiler, ``ifc_openings.shading``)."""
    out: set[str] = set()
    for guids, _ in declined_entries(cfg):
        out |= guids
    return out


def _guid_list(g) -> list[str] | None:
    """The GUIDs a rule's ``ifc_guid`` names (a list or one string), None without a GUID filter (no key, null)."""
    return None if g is None else [x for x in (g if isinstance(g, list) else [g]) if x]


def without_declined(rules: list, dec: set[str]) -> list:
    """``rules`` without the declined GUIDs ``dec``: a rule by GUID loses them; a rule whose ``ifc_guid`` is present but
    names no GUID (``[]``, ``""``, or every GUID declined) matches nothing and is dropped, declined or not (never a rule
    that matches everything); a rule by type or name (no ``ifc_guid``) is kept as it is (the compiler leaves the
    declined GUIDs out of it)."""
    out = []
    for r in rules:
        gs = _guid_list(r.get("ifc_guid")) if isinstance(r, dict) else None
        if gs is not None:
            left = [x for x in gs if x not in dec]
            if not left:
                continue
            if left != r["ifc_guid"] and [r["ifc_guid"]] != left:
                r = {**r, "ifc_guid": left if isinstance(r["ifc_guid"], list) else left[0]}
        out.append(r)
    return out


def _decided_door(cfg: dict, d: dict) -> bool:
    over = {o["ifc_guid"] for o in (cfg.get("ifc_openings") or {}).get("overrides", [])}
    excl = {o["ifc_guid"] for o in (cfg.get("ifc_openings") or {}).get("exclude_guid", [])}
    return d["guid"] in over or d["guid"] in excl


def doors(cfg: dict, elements: list[dict], prisms) -> list[dict]:
    """Exterior doors (on the outline of their storey, hatches apart) by IFC type with their materials."""
    from bim2osm.envelope_check import GLASS

    if not elements:
        return []
    main = elements[0]["source"]
    by: dict = {}
    for e in elements:
        if e["source"] == main and e["cls"] == "IfcDoor" and not _hatch(e) and on_outline(e, prisms):
            by.setdefault(e["type"] or e["name"].split(":")[0], []).append(e)
    out = []
    for typ, ds in sorted(by.items()):
        mats = sorted({m for d in ds for m in d["materials"] if m.strip().lower() not in NO_MATERIAL})
        bare = [d for d in ds if not any(m.strip().lower() not in NO_MATERIAL for m in d["materials"])]
        glass = [d for d in ds if d["glass"]]
        if bare:
            proposed, why = None, f"{len(bare)} of {len(ds)} door(s) without a material in the IFC"
        elif glass and len(glass) < len(ds):
            proposed, why = None, f"mixed: {len(glass)} of {len(ds)} with a glass material"
        else:
            g = next((m for m in mats if GLASS.search(m)), None)
            proposed = "GlassDoor" if glass else "Door"
            why = f"glass material '{g}'" if glass else "no glass among its materials"
        out.append({"type": typ, "count": len(ds), "glass": len(glass), "guids": [d["guid"] for d in ds], "names": sorted({d["name"] for d in ds}),
                    "storeys": sorted({d["storey"] for d in ds}), "materials": mats, "proposed": proposed, "why": why,
                    "decided": all(_decided_door(cfg, d) for d in ds)})
    return out


def unused(cfg: dict, elements: list[dict], prisms) -> list[dict]:
    """Exterior glazing of the main IFC that no exterior surface will hold and that is not excluded: by curtain wall
    or element, with its area in its own plane. Sloped glazing just above a roof (``over_roof``) is held: a skylight."""
    from bim2osm.envelope_check import exclusion

    if not elements:
        return []
    main = elements[0]["source"]
    rule = exclusion(cfg.get("ifc_openings"))
    seen = {d["ifc_guid"] for d in (cfg.get("ifc_openings") or {}).get("declined", [])}  # kept listed by the modeller
    by: dict = {}
    for e in elements:
        if e["source"] != main or not _opening(e) or e["cls"] == "IfcDoor" or not e["external"]:
            continue
        if rule([e["guid"], e.get("parent_guid") or ""], [e["name"], e.get("parent") or ""]) or on_outline(e, prisms) \
                or over_roof(e, prisms):
            continue
        if (e.get("parent_guid") or e["guid"]) not in seen:
            by.setdefault(e.get("parent_guid") or e["guid"], []).append(e)
    out = []
    for guid, els in by.items():
        lo, hi = _bbox(els)
        span = hi - lo
        area = round(float(max(span[0], span[1]) * span[2]), 1)
        out.append({"guid": guid, "name": els[0].get("parent") or els[0]["name"], "type": els[0]["type"],
                    "storey": els[0]["storey"], "elements": len(els), "area_m2": area})
    return sorted(out, key=lambda r: -r["area_m2"])


def proposed(cfg: dict, key: str, approved: bool) -> bool:
    """The block ``key`` of ``cfg`` was written by the proposal (``"proposed": "r<k>"``) and gate F2.3 is not
    approved yet: the next run writes it again from the current code and IFC."""
    block = cfg.get(key)
    return not approved and isinstance(block, dict) and "proposed" in block


def _modeller_guids(cfg: dict) -> set[str]:
    """GUIDs of the ``ifc_shading.rules`` the proposal did not write (answers, hand-written); a declined GUID is never
    decided by a rule (``declined`` is final)."""
    out = set()
    for r in (cfg.get("ifc_shading") or {}).get("rules", []):
        if not str(r.get("why", "")).startswith(PREFIX):
            out |= set(r["ifc_guid"] if isinstance(r.get("ifc_guid"), list) else [r.get("ifc_guid")])
    return out - declined(cfg)


def merge(old: dict, new: dict) -> dict:
    """The proposed block ``new`` with what the modeller decided inside the proposed block ``old``: every key the
    proposal does not write (``site``, ``declined``, ``overrides``, ``exclude_guid``, ``exposed_below_grade`` and their
    ``*_why``, hand additions) as it is, and every list entry whose ``why`` is not the proposal's (an answer, "modeller,
    F2.3 r<k> Q-nn"); a rule of the modeller wins over a proposed rule for the same GUIDs (they leave the proposed one)."""
    out = copy.deepcopy(new)
    for k, v in old.items():
        if k not in out:
            out[k] = copy.deepcopy(v)
        elif isinstance(v, list) and isinstance(out[k], list):
            mine = [x for x in v if isinstance(x, dict) and not str(x.get("why", "")).startswith(PREFIX)]
            if not mine:
                continue
            taken = set()
            for x in mine:
                g = x.get("ifc_guid")
                taken |= set(g if isinstance(g, list) else [g])
            kept = []
            for x in out[k]:
                g = x.get("ifc_guid") if isinstance(x, dict) else None
                if isinstance(g, list) and set(g) & taken:
                    x = {**x, "ifc_guid": [y for y in g if y not in taken]}
                    if not x["ifc_guid"]:
                        continue
                elif g is not None and not isinstance(g, list) and g in taken:
                    continue
                kept.append(x)
            out[k] = kept + copy.deepcopy(mine)
    return out


def _files(project) -> dict:
    """Source file name -> path: the IFCs the inventory reads for the proposal (main first)."""
    from bim2osm.envelope_check import sources

    return {p.name: p for p in sources(project, all_ifc=True)}


def _q(n: int) -> str:
    return f"Q-{n:02d}"


def propose(project, revision: str, elements: list[dict] | None = None, prisms=None, approved: bool = False) -> dict:
    """The proposal of F2.3 for ``project`` (the compile copy after integrating the rooms): see the module docstring.
    ``revision``: the F2.3 revision it is written for (the ``why`` of the answers). The texts of the questions are in
    the language of the project's pages (``ui_language``); the option keys and the changes never depend on it.
    ``approved``: gate F2.3 is approved (a block marked ``proposed`` is then decided like any other)."""
    from bim2osm import envelope_check as ec
    from bim2osm.i18n import Texts, language

    t = Texts(language(project.cfg))
    cfg = project.cfg
    files = _files(project)
    elements = ec.inventory(project, all_ifc=True) if elements is None else elements
    prisms = prisms_from_rooms(project) if prisms is None else prisms
    found = classify(elements, prisms)
    questions, info = [], []
    shading_decided = not undecided(cfg, "shading", approved)
    openings_decided = not undecided(cfg, "openings", approved)
    regenerate = proposed(cfg, "ifc_shading", approved)
    ocfg = cfg.get("ifc_openings") or {}

    def ask(part, title, why, context, options, recommended, guids=None):
        questions.append({"id": _q(len(questions) + 1), "part": part, "title": title, "why_we_ask": why,
                          "context": context, "options": [{"key": k, "label": lab, "consequence": c, "changes": ch}
                                                          for k, lab, c, ch in options], "recommended": recommended})
        if guids is not None:  # a family question: every GUID it decides
            questions[-1]["guids"] = guids

    def few(xs, n=4):
        return ", ".join(xs[:n]) + (" …" if len(xs) > n else "")

    # shading (M3)
    rules = shading_rules(project, found, files)
    # an empty proposal leaves the project without ifc_shading (a proposed block is written again, even empty)
    if not shading_decided and (rules or regenerate):
        info.append({"part": "shading", "text": f"{len(rules)} shading rule(s) from the IFC inventory",
                     "changes": [{"op": "set", "path": "ifc_shading",
                                  "value": {"rules": rules, "screen_mode": "panel",
                                            "why": f"{PREFIX} (phase 5 {revision}): every element with its reason in "
                                                   "proposal.json", "proposed": revision}}]})
    answered = set() if shading_decided else declined(cfg) | _modeller_guids(cfg)  # never asked again
    asked = [u for u in found if u.get("verdict") == "ask" and not set(u["guids"]) & answered] \
        if not shading_decided else []
    for fam in families(asked):  # one question per family of equal elements
        if len(fam) > 1:
            ask_family(project, files, fam, t, ask)
            continue
        u = fam[0]
        ev = t("f23p.ev.unit", reason=u["reason"], cls=u["cls"], name=u["label"], source=u["source"],
               guids=few(u["guids"], 3), size=u["size_m"], z=u["z_m"], out=u["sticks_out_m"])
        leave = ("C" if u["kind"] == "tree" else "B", t("f23p.op.leave"), t("f23p.op.leave_c"),
                 [{"op": "append", "path": "ifc_shading.declined", "value": {"ifc_guid": sorted(u["guids"])}}])
        if u["kind"] == "tree":
            opts = [(k, sp, TREE_TRANSMITTANCE[sp]) for k, sp in (("A", "deciduous"), ("B", "conifer"))]
            ask("shading", t("f23p.title.tree", name=u["label"]), t("f23p.why.ifc"), ev,
                [(k, t("f23p.op.tree", species=t(f"f23p.op.{sp}"), t=tr), t("f23p.op.tree_c", t=tr),
                  [_rule_change(project, u, files, {"transmittance": tr})]) for k, sp, tr in opts] + [leave],
                "B" if u.get("species") == "conifer" else "A")
        else:
            ask("shading", t("f23p.title.shade", name=u["label"]), t("f23p.why.ifc"), ev,
                [("A", t("f23p.op.solid"), t("f23p.op.solid_c"),
                  [_rule_change(project, u, files, {"screen_mode": "solid"})]), leave], "A")

    # site
    site_ifcs: dict = {}
    for u in found:
        if u["site"] and u.get("verdict") in ("shade", "ask"):
            site_ifcs.setdefault(u["source"], []).append(u["label"])
    ctx_dir = Layout(project.root).inputs / "context"
    ctx_files = sorted(p.name for p in ctx_dir.glob("*.geojson")) if ctx_dir.is_dir() else []
    site = {"ifcs": {k: len(v) for k, v in site_ifcs.items()}, "context": bool(cfg.get("context")),
            "context_files": ctx_files,
            "decided": shading_decided or bool(cfg.get("context")) or _get(cfg, "ifc_shading.site") is not None}
    if not site["decided"] and (site_ifcs or ctx_files):
        what = "; ".join(f"{k}: {len(v)} ({few(v)})" for k, v in site_ifcs.items()) or t("f23p.ev.nosite")
        ask("site", t("f23p.title.site"), t("f23p.why.site"),
            t("f23p.ev.site", what=what, files=t("f23p.ev.files", files=", ".join(ctx_files)) if ctx_files else ""),
            [("A", t("f23p.op.site_ifc"), t("f23p.op.site_ifc_c"),
              [{"op": "set", "path": "ifc_shading.site", "value": "ifc"}]),
             ("B", t("f23p.op.site_ctx"), t("f23p.op.site_ctx_c"),
              [{"op": "set", "path": "ifc_shading.site", "value": "ifc+context"}])], "A")

    # openings: the inventory method when the project reads none from the IFC yet
    if not openings_decided:
        info.append({"part": "openings", "text": "openings from the IFC inventory (method inventory)",
                     "changes": [{"op": "set", "path": "ifc_openings",
                                  "value": {"method": "inventory", "why": f"{PREFIX} (phase 5 {revision})",
                                            "proposed": revision}}]})

    # doors (M4): a question only for a type without material or with mixed materials, not decided by GUID
    door_types = doors(cfg, elements, prisms)
    for d in [d for d in door_types if not d["proposed"] and not d["decided"]]:
        def ov(kind, d=d):
            return [{"op": "append", "path": "ifc_openings.overrides", "value": {"ifc_guid": g, "subsurface_type": kind}}
                    for g in d["guids"]]
        ask("doors", t("f23p.title.doors", type=d["type"]), t("f23p.why.doors"),
            t("f23p.ev.doors", n=d["count"], type=d["type"], storeys=", ".join(d["storeys"]),
              materials=", ".join(d["materials"]) or "—", why=d["why"], guids=few(d["guids"])),
            [("A", "GlassDoor", t("f23p.op.glass_c"), ov("GlassDoor")), ("B", "Door", t("f23p.op.door_c"), ov("Door"))],
            "A" if 2 * d["glass"] > d["count"] else "B")  # the majority of a mixed type; opaque without a material

    # exterior glazing on no exterior surface: a question while the project has no openings decision
    left = unused(cfg, elements, prisms)
    for r in ([r for r in left if r["area_m2"] > GLAZING_ASK] if not openings_decided else []):
        ask("unused", t("f23p.title.unused", name=r["name"]), t("f23p.why.unused", area=r["area_m2"], limit=GLAZING_ASK),
            t("f23p.ev.unused", name=r["name"], type=r["type"], storey=r["storey"], n=r["elements"], guid=r["guid"],
              tol=OUTLINE_TOL),
            [("A", t("f23p.op.exclude"), t("f23p.op.exclude_c"),
              [{"op": "append", "path": "ifc_openings.exclude_guid", "value": {"ifc_guid": r["guid"]}}]),
             ("B", t("f23p.op.keep"), t("f23p.op.keep_c"),
              [{"op": "append", "path": "ifc_openings.declined", "value": {"ifc_guid": r["guid"]}}])], "A")

    # basement
    low = below_grade_openings(elements, prisms)
    basement = {"openings": [{"guid": e["guid"], "name": e["name"], "type": e["type"]} for e in low],
                "exposed_below_grade": ocfg.get("exposed_below_grade"), "decided": "exposed_below_grade" in ocfg}
    if low and not basement["decided"]:
        ask("basement", t("f23p.title.basement"), t("f23p.why.basement"),
            t("f23p.ev.basement", n=len(low), names=", ".join(sorted({e["type"] or e["name"] for e in low}))),
            [("A", t("f23p.op.exposed"), t("f23p.op.exposed_c"),
              [{"op": "set", "path": "ifc_openings.exposed_below_grade", "value": True}]),
             ("B", t("f23p.op.ground"), t("f23p.op.ground_c"),
              [{"op": "set", "path": "ifc_openings.exposed_below_grade", "value": False}])], "A")

    return {"version": 1, "revision": revision, "status": "questions" if questions else "ready", "lang": t.lang,
            "sources": [{"file": k, "elements": sum(e["source"] == k for e in elements)} for k in files],
            "thresholds": {k: globals()[k] for k in ("SITE_LOW", "GROUND_LOW", "RAILING_LOW", "OUTSIDE_SHARE", "FLUSH",
                                                     "ROD", "SMALL", "ROOF_MIN", "SUNKEN", "SUNKEN_HIGH", "BAY", "GLAZING_ASK",
                                                     "OUTLINE_TOL")},
            "shading": {"decided": shading_decided, "rules": rules,
                        "current_rules": len((cfg.get("ifc_shading") or {}).get("rules", [])),
                        "units": [_public(u) for u in found if u.get("verdict") in ("shade", "ask")],
                        "discarded": [_public(u) for u in found if u.get("verdict") == "discarded" and _listed(u)],
                        "discarded_counts": _counts(found)},
            "doors": door_types, "unused": left, "site": site, "basement": basement,
            "questions": questions, "info": info}


def _rule_change(project, u, files, opts: dict, guids: list[str] | None = None) -> dict:
    """The rule an answer appends for unit ``u`` with ``opts``; ``guids``: every GUID of its family (one rule)."""
    rule = shading_rules(project, [{**u, "verdict": "shade", **opts}], files, keep_declined=True)[0]
    rule.pop("why")  # the answer gives it: "modeller, F2.3 r<k> Q-<nn>"
    if guids is not None:
        rule["ifc_guid"] = sorted(guids)
    if "transmittance" in opts:
        rule["why_note"] = ASSUMED
    return {"op": "append", "path": "ifc_shading.rules", "value": rule}


def family_name(u) -> str:
    """The family of a unit: its name before the first ':' (Revit "Family:Type:Id"); without ':', its IFC type name,
    else its name without a trailing number."""
    name = str(u.get("name") or "")
    if ":" in name:
        return name.split(":")[0].strip() or name
    if u.get("type"):
        return str(u["type"])
    return re.sub(r"[\s_#-]*\d+$", "", name).strip() or name


def type_name(u) -> str:
    """The type of a unit within its family: the middle of a Revit "Family:Type:Id" name, else its IFC type name."""
    parts = str(u.get("name") or "").split(":")
    if len(parts) > 1:
        mid = parts[1:-1] if parts[-1].strip().isdigit() else parts[1:]
        if ":".join(mid).strip():
            return ":".join(mid).strip()
    return str(u.get("type") or u.get("label") or u.get("name"))


def families(asked: list[dict]) -> list[list[dict]]:
    """The units asked about, grouped into families of equal elements (in the order of their first unit): same source
    file, IFC class and family name, and the same question (a tree question with the same proposed species, or a
    "shade?" question). A cluster of members is a device of its own: never grouped."""
    out: dict = {}
    for u in asked:
        key = ((u["source"], u["cls"], family_name(u), u["kind"] == "tree", u.get("species") if u["kind"] == "tree" else None)
               if not u["cluster"] else ("cluster", id(u)))
        out.setdefault(key, []).append(u)
    return list(out.values())


def _span(xs) -> str:
    lo, hi = min(xs), max(xs)
    return f"{lo:g}" if lo == hi else f"{lo:g}–{hi:g}"


def ask_family(project, files, fam: list[dict], t, ask) -> None:
    """ONE question for a family of 2+ units asked alike: today's options, each change on every GUID of the family."""
    from collections import Counter

    u = fam[0]
    guids = sorted({g for x in fam for g in x["guids"]})
    types = Counter(type_name(x) for x in fam)
    n_types = t("f23p.n.type") if len(types) == 1 else t("f23p.n.types", n=len(types))
    head = {"family": family_name(u), "n": len(fam), "types": n_types}
    ev = t("f23p.ev.family", cls=u["cls"], family=family_name(u), source=u["source"], n=len(fam),
           types=", ".join(f"{k} x{v}" for k, v in sorted(types.items(), key=lambda kv: (-kv[1], kv[0]))),
           h=_span([x["size_m"][2] for x in fam]), out=_span([x["sticks_out_m"] for x in fam]),
           guids=", ".join(guids[:2]) + (" …" if len(guids) > 2 else ""), count=len(guids)) + " " + t("f23p.ev.family_all")
    leave = ("C" if u["kind"] == "tree" else "B", t("f23p.op.leave_all"), t("f23p.op.leave_c"),
             [{"op": "append", "path": "ifc_shading.declined", "value": {"ifc_guid": guids}}])
    if u["kind"] == "tree":
        opts = [(k, sp, TREE_TRANSMITTANCE[sp]) for k, sp in (("A", "deciduous"), ("B", "conifer"))]
        ask("shading", t("f23p.title.tree_family", **head), t("f23p.why.ifc"), ev,
            [(k, t("f23p.op.tree", species=t(f"f23p.op.{sp}"), t=tr), t("f23p.op.tree_c", t=tr),
              [_rule_change(project, u, files, {"transmittance": tr}, guids)]) for k, sp, tr in opts] + [leave],
            "B" if u.get("species") == "conifer" else "A", guids)
    else:
        ask("shading", t("f23p.title.shade_family", **head), t("f23p.why.ifc"), ev,
            [("A", t("f23p.op.solid"), t("f23p.op.solid_c"),
              [_rule_change(project, u, files, {"screen_mode": "solid"}, guids)]), leave], "A", guids)


def _listed(u) -> bool:
    """Discarded units listed one by one: the ones the IFC flags external or from a site IFC that stand above the
    ground; the rest (interior elements, the ground itself) only counted."""
    return (u["external"] or u["site"]) and u["hi"][2] >= 0.05 and not u["reason"].startswith(("the ground", "glazed"))


def _counts(found) -> dict:
    out: dict = {}
    for u in found:
        if u.get("verdict") == "discarded":
            k = re.sub(r"(?<![A-Za-z\d.])\d+(\.\d+)?", "x", re.sub(r"\s*\([^)]*%[^)]*\)", "", u["reason"].split(": ")[0]))
            out[k] = out.get(k, 0) + 1
    return out


def _public(u) -> dict:
    keep = ("verdict", "kind", "screen_mode", "panel", "transmittance", "species", "reason", "cls", "label", "type",
            "source", "guids", "size_m", "z_m", "sticks_out_m", "outside_share", "plan_m2", "external", "site")
    out = {k: u[k] for k in keep if k in u}
    out["guids"] = out["guids"][:50] + ([f"(+{len(u['guids']) - 50})"] if len(u["guids"]) > 50 else [])
    out["elements"] = len(u["els"])
    return out


# ----------------------------------------------------------------------------------------------- project.json

def _get(cfg: dict, path: str):
    cur = cfg
    for k in path.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def apply_change(cfg: dict, change: dict, why: str) -> str | None:
    """Apply one change ({op: set | append, path: dotted key, value}) with its ``why``; returns the echo line, or None
    when the project already holds it (applying twice changes nothing)."""
    keys = change["path"].split(".")
    parent = cfg
    for k in keys[:-1]:
        parent = parent.setdefault(k, {})
    last, value = keys[-1], copy.deepcopy(change["value"])
    if isinstance(value, dict) and "why" not in value:
        note = value.pop("why_note", None)
        value["why"] = f"{why}; {note}" if note else why
    if change["op"] == "set":
        if parent.get(last) == value or (isinstance(value, dict) and isinstance(parent.get(last), dict) and
                                         {k: v for k, v in parent[last].items() if k != "why"} ==
                                         {k: v for k, v in value.items() if k != "why"}):
            return None
        parent[last] = value
        if not isinstance(value, dict | list):
            parent[f"{last}_why"] = why
        shown = value if not isinstance(value, dict) else ("{…}" if "rules" in value else value)
        return f"{change['path']} = {json.dumps(shown, ensure_ascii=False)[:160]}"
    items = parent.setdefault(last, [])
    same = lambda a, b: {k: v for k, v in a.items() if k != "why"} == {k: v for k, v in b.items() if k != "why"}
    if any(same(x, value) for x in items if isinstance(x, dict)):
        return None
    if change["path"] == "ifc_openings.overrides":  # one type per GUID: a new answer replaces the earlier one
        items[:] = [x for x in items if x.get("ifc_guid") != value.get("ifc_guid")]
    items.append(value)
    brief = {k: v for k, v in value.items() if k not in ("why", "ifc_sha256")}
    if "ifc_guid" in brief and isinstance(brief["ifc_guid"], list) and len(brief["ifc_guid"]) > 3:
        brief["ifc_guid"] = brief["ifc_guid"][:3] + [f"(+{len(brief['ifc_guid']) - 3})"]
    return f"{change['path']} += {json.dumps(brief, ensure_ascii=False)[:200]}"


BLOCKS = {"shading": "ifc_shading", "openings": "ifc_openings"}


def undecided(cfg: dict, part: str, approved: bool = False) -> bool:
    """Info of a part goes into project.json only when the project has not decided that part yet: no block, or a
    block the proposal wrote (``proposed``) while gate F2.3 is not approved."""
    key = BLOCKS.get(part)
    return key is not None and (key not in cfg or proposed(cfg, key, approved))


def _same(a: dict, b: dict) -> bool:
    """Two proposed blocks alike but for the revision they were written for (``proposed``, the ``why``)."""
    drop = lambda d: {k: v for k, v in d.items() if k not in ("proposed", "why")}
    return drop(a) == drop(b)


def _regenerate(cfg: dict, key: str, value: dict) -> str | None:
    """Write the proposed block ``key`` again (``merge``); None when only its revision would change (not rewritten)."""
    old = cfg[key]
    new = merge(old, value)
    if _same(old, new):
        return None
    cfg[key] = new
    return f"{key} regenerated (proposed {old.get('proposed')} -> {new.get('proposed')})"


class FeedbackError(ValueError):
    """A feedback.yaml that cannot be applied: nothing is written."""


def apply(cfg: dict, proposal: dict, answers: dict[str, str], approve_rest: bool = True,
          approved: bool = False) -> list[str]:
    """Apply to ``cfg`` (in place) the info of the parts it has not decided and the chosen option of every question
    (``answers``: question id -> option key). A question without an answer takes the recommended option when
    ``approve_rest`` (the feedback's ``approve_rest: true``), else FeedbackError names it. A block the proposal wrote
    (``proposed``) is written again while F2.3 is not ``approved`` (``merge``). Returns the echo."""
    rev = proposal["revision"]
    missing = [q["id"] for q in proposal.get("questions", []) if q["id"] not in answers]
    if missing and not approve_rest:
        raise FeedbackError(f"unanswered in feedback.yaml (approve_rest is not true): {', '.join(missing)}")
    echo = []
    for item in proposal.get("info", []):
        if undecided(cfg, item["part"], approved):
            for ch in item["changes"]:
                if ch["op"] == "set" and ch["path"] == BLOCKS.get(item["part"]) and ch["path"] in cfg:
                    line = _regenerate(cfg, ch["path"], ch["value"])
                else:
                    line = apply_change(cfg, ch, f"{PREFIX} (phase 5 {rev})")
                if line:
                    echo.append(f"info {item['part']}: {line}")
    for q in proposal.get("questions", []):
        key = answers.get(q["id"]) or q["recommended"]
        opt = next((o for o in q["options"] if o["key"] == key), None)
        if opt is None:
            raise FeedbackError(f"{q['id']}: no option '{key}' (options {', '.join(o['key'] for o in q['options'])})")
        why = f"modeller, phase 5 {rev} {q['id']}" + ("" if q["id"] in answers else " (recommended, not answered)")
        lines = [apply_change(cfg, ch, why) for ch in opt["changes"]]
        lines = [x for x in lines if x] or ["no change"]
        echo.append(f"{q['id']} {key} ({opt['label']}): " + "; ".join(lines))
    sh = cfg.get("ifc_shading")
    if isinstance(sh, dict) and isinstance(sh.get("rules"), list):  # declined is final: over the rules merge() kept
        dec = declined(cfg)                                          # (answers) and those of a decided block too
        kept = without_declined(sh["rules"], dec)
        if kept != sh["rules"]:
            gone = {x for r in sh["rules"] if isinstance(r, dict) for x in _guid_list(r.get("ifc_guid")) or []} & dec
            empty = sum(1 for r in sh["rules"] if isinstance(r, dict) and _guid_list(r.get("ifc_guid")) == [])
            sh["rules"] = kept
            echo.append("ifc_shading.rules: " + "; ".join(
                ([f"{len(gone)} declined GUID(s) left out (ifc_shading.declined)"] if gone else []) +
                ([f"{empty} rule(s) with an empty ifc_guid dropped (they match nothing)"] if empty else [])))
    return echo


def read_answers(path: Path, revision: str, gate: str = "F2.3") -> tuple[dict[str, str], bool]:
    """(question id -> chosen option, approve_rest) from the ``feedback.yaml`` of a questions round
    (``- id: Q-01  action: answer  choice: B``). Its ``gate`` and ``revision`` must be those of the round, else
    FeedbackError (a feedback of another page saved there by mistake)."""
    import yaml

    from bim2osm.layout import phase_label, subphase_id

    fb = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    said = fb.get("phase", fb.get("gate"))  # phase: 5 (pages since format 2) or gate: F2.3 (before)
    try:
        same = subphase_id(str(said)) == subphase_id(gate)
    except ValueError:
        same = False
    if not same or str(fb.get("revision")) != revision:
        what = phase_label(subphase_id(gate), short=True).lower()
        raise FeedbackError(f"{path}: it answers {'phase ' if 'phase' in fb else ''}{said} {fb.get('revision')}, "
                            f"not {what} {revision}")
    answers = {str(i["id"]): str(i["choice"]) for i in fb.get("items") or []
               if isinstance(i, dict) and i.get("action") == "answer" and i.get("choice") is not None}
    return answers, fb.get("approve_rest") is True


# ----------------------------------------------------------------------------------------------- files

def write(proposal: dict, rev: Path) -> None:
    """``proposal.json`` and a short ``proposal.md`` in the F2.3 revision folder."""
    rev.mkdir(parents=True, exist_ok=True)
    (rev / "proposal.json").write_text(json.dumps(proposal, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    sh = proposal["shading"]
    lines = [f"# Phase 5 proposal from the IFC inventory — {proposal['revision']}", "",
             f"Status: **{'questions before the compile' if proposal['questions'] else 'ready to compile'}**.", "",
             "## Shading" + (" (the project has its rules: comparison only)" if sh["decided"] else ""), ""]
    lines += [f"- `{r['kind']}`{' ' + r['screen_mode'] if r.get('screen_mode') else ''}"
              f"{' panel' if r.get('panel') else ''}{' τ ' + str(r['transmittance']) if 'transmittance' in r else ''}: "
              f"{r['why'][len(PREFIX) + 2:]}" for r in sh["rules"]] or ["- no shading element kept"]
    lines += ["", "Discarded (one by one in proposal.json, exterior and site elements): "
              + "; ".join(f"{k} {v}" for k, v in sorted(sh["discarded_counts"].items(), key=lambda x: -x[1]))]
    lines += ["", "## Doors", ""] + [f"- {d['type']} ×{d['count']}: {d['proposed'] or 'question'} ({d['why']})"
                                     + (" — decided in project.json" if d["decided"] else "") for d in proposal["doors"]]
    glazing = [f"- {r['name']} ({r['storey']}, {r['area_m2']} m2)" for r in proposal["unused"]]
    lines += ["", "## Exterior glazing on no exterior surface", "", *(glazing or ["- none"])]
    s, b = proposal["site"], proposal["basement"]
    ctx = f"; inputs/context: {', '.join(s['context_files'])}" if s["context_files"] else ""
    lines += ["", "## Site", "",
              f"- site elements kept per IFC: {s['ifcs'] or 'none'}; context configured: {'yes' if s['context'] else 'no'}{ctx}"]
    lines += ["", "## Basement", "",
              f"- {len(b['openings'])} IFC opening(s) on the outline below z 0; exposed_below_grade: {b['exposed_below_grade']}"]
    qs = [f"{i}. **{q['id']}** {q['title']} Rec: {q['recommended']} "
          f"{next(o['label'] for o in q['options'] if o['key'] == q['recommended'])}"
          for i, q in enumerate(proposal["questions"], 1)]
    lines += ["", "## Questions", "", *(qs or ["None."])]
    (rev / "proposal.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def last_questions(lay) -> Path | None:
    """The latest F2.3 revision when it holds a proposal with questions (the questions round waiting or answered)."""
    revs = [lay.revision("2.3", n) for n in lay.revision_numbers("2.3")]
    if not revs:
        return None
    f = revs[-1] / "proposal.json"
    if f.exists() and json.loads(f.read_text(encoding="utf-8")).get("status") == "questions":
        return revs[-1]
    return None


def _same_questions(rev: Path, proposal: dict) -> bool:

    old = json.loads(phase_file(rev, "proposal.json").read_text(encoding="utf-8"))
    key = lambda p: [(q["id"], q["title"], [o["changes"] for o in q["options"]]) for q in p.get("questions", [])]
    return key(old) == key(proposal)


def wanted(cfg: dict) -> bool:
    """The proposal runs when the compile places openings and shading (C5, C6) and the block is on."""
    return cfg.get("compile_step") in ("C5", "C6") and (cfg.get("activation") or {}).get("openings_shading", True) is not False


def _save(path: Path, cfg: dict) -> None:
    """Write a project.json whole or not at all (a temporary file renamed over it)."""
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def approved(root: Path) -> bool:
    """Gate F2.3 approved in log/state.yaml (``approved`` or ``approved-with-corrections``; not ``rework-required``)."""
    from bim2osm.status import read_gates

    return (read_gates(root)[0].get("F2.3") or {}).get("disposition") in ("approved", "approved-with-corrections")


def _apply_both(paths: list[Path], proposal: dict, answers: dict, approve_rest: bool = True,
                ok: bool = False) -> list[str]:
    """Apply to the project.json of the project and of its compile copy: both computed first (an invalid answer
    writes nothing), then written atomically, the copy first and the project's last; an unchanged file is not
    rewritten. ``ok``: gate F2.3 approved (``apply``). Returns the echo of the project's."""
    new = []
    for path in paths:
        cfg = json.loads(path.read_text(encoding="utf-8"))
        new.append((path, cfg, apply(cfg, proposal, answers, approve_rest, ok)))
    for path, cfg, echo in reversed(new):
        if any(not x.endswith(": no change") for x in echo):
            _save(path, cfg)
    return new[0][2]


def before_compile(root: Path, target: Path) -> str | None:
    """``run --from 2.3`` of a format 1 project, after integrating the rooms into ``target`` (the compile copy) and
    before ``schema``: apply the answers of the latest questions round (its ``feedback.yaml``) to ``project.json`` of
    the project and of the copy, write the new proposal, and either stop with its questions (the F2.3 review page of a
    new revision; the message to print is returned) or apply its info to the parts not decided yet and return None
    (compile). The proposal of a compile goes into that compile's F2.3 revision (``package.publish_compiled``)."""
    from bim2osm import package
    from bim2osm.extract import Project

    project = Project.load(root)
    lay = project.layout
    keep = lay.work / "agent" / "f23-proposal"
    for f in ("proposal.json", "proposal.md"):
        (keep / f).unlink(missing_ok=True)
    if not wanted(Project.load(target).cfg):  # the copy compiles with integrated_step (C6 by default)
        return None
    paths = [config_path(root), config_path(target)]
    ok = approved(root)
    qrev = last_questions(lay)
    answered = qrev is not None and (qrev / "feedback.yaml").exists()
    if answered:
        old = json.loads(phase_file(qrev, "proposal.json").read_text(encoding="utf-8"))
        answers, rest = read_answers(qrev / "feedback.yaml", qrev.name)
        echo = _apply_both(paths, old, answers, rest, ok)
        print(f"applied from {(qrev / 'feedback.yaml').relative_to(root)}:")
        for line in echo or ["nothing to change"]:
            print(f"   {line}")
        cfg = json.loads(paths[0].read_text(encoding="utf-8"))
        if _get(cfg, "ifc_shading.site") == "ifc+context" and not cfg.get("context"):
            return ("site with neighbours from outside sources: configure context in project.json (USAGE 'Site "
                    f"context'), then bim2osm run {root} --from 2.3")
    rev = lay.next_revision("2.3")
    try:
        proposal = propose(Project.load(target), rev.name, approved=ok)
    except (KeyError, OSError, ValueError) as e:  # no IFC registration, no rooms: compiled as before
        print(f"Phase 5 proposal not made ({type(e).__name__}: {e})")
        return None
    if proposal["questions"]:
        if qrev is not None and not answered and _same_questions(qrev, proposal):
            rev = qrev  # the same questions are still waiting
        else:
            write(proposal, rev)
            package.publish_questions(Project.load(root), rev, proposal)
        rel = rev.relative_to(root).as_posix()
        return (f"{len(proposal['questions'])} question(s) before the compile: {rel}/review.html (or {rel}/proposal.md); "
                f"save the exported feedback.yaml in {rel}/, then bim2osm run {root} --from 2.3")
    echo = _apply_both(paths, proposal, {}, ok=ok)  # an approved project is never rewritten
    if echo:
        print("from the phase 5 proposal (parts not decided in project.json):")
        for line in echo:
            print(f"   {line}")
    write(proposal, keep)
    print(f"Phase 5 proposal: no open question; {len(proposal['shading']['rules'])} shading rule(s) "
          f"({'comparison only, the project keeps its rules' if proposal['shading']['decided'] else 'applied'})")
    return None
