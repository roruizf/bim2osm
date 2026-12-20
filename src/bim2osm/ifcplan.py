"""Plan set from an IFC: one horizontal section per storey, drawn as a vector PDF that
the PDF chain already reads (`normalize` -> `rooms` -> `board` -> stage C), plus the IfcSpace programme.

The geometry of the drawing comes only from the IFC building elements cut at floor + `cut_m`. IfcSpace
objects are data (programme, second source), except the ones matched by `vertical` (stairs, lifts,
shafts), drawn as closed thick faces so that stage A keeps them as fixed vertical elements.

project.json:
  "ifcplan": {
    "ifc": "inputs/ifc/model.ifc", "ifc_sha256": "...",
    "levels": {"NS1": "Basement", "N00": "Level_01", ...},   # level code -> IfcBuildingStorey, bottom up
    "cut_m": 1.2, "scale": 100,
    "rotation_deg": null,              # CCW rotation removed from the IFC plan; null = measured from walls
    "ground_storey": "Level_01",       # optional: the IfcBuildingStorey that is the ground floor (N00, z 0 of the
                                       # model); without it N00 = the storey nearest z 0 (wrong with absolute levels)
    "top_height": "roof_slab",         # optional: top storey height = top face of the largest roof slab above it
                                       # (IfcSlab ROOF, IfcRoof with a Body, else the slabs it aggregates);
                                       # without it (or without a roof slab) = the height of the storey below
    "room_exclude": "^(Turning|TSTO)", # regex on Name | LongName | ObjectType: IfcSpace that are not rooms
    "vertical": "STAIR|LIFT|ELEVATOR", # regex on LongName: vertical elements (fixed rooms)
    "boundary_filter": true,           # false: no helper space proposed (space boundaries or overlap, below)
    "boundary_overlap": 0.5,           # share of the footprint on spaces with boundaries (or, with none in the IFC,
                                       # on smaller spaces) that makes a space a helper
    "room_keep": "^Atrium",            # regex on the room_exclude text: never proposed as a helper space
    "absorb": {"match": "...", "max_m2": 4.0},  # small ducts and risers go to the largest room beside them (below);
                                       # false = keep every one as a room
    "why": "..."
  }

Helper spaces (turning circles, area objects, volumes, apartment zones, department areas): when the IFC has
IfcRelSpaceBoundary, a space with none whose footprint lies on spaces of its storey that have them (at least
`boundary_overlap`) is proposed `kind: "excluded"`, with `excluded_by: "space_boundaries"` and `boundary_overlap` in
spaces.json and a warning to check. A space with no boundaries and less overlap stays a room, with a warning.
When the IFC has no IfcRelSpaceBoundary at all, a room whose footprint lies (at least `boundary_overlap`) on the union
of the other spaces of its storey (rooms and vertical elements) that are each smaller than it is proposed the same way,
with `excluded_by: "overlap"`: the helper is the larger object drawn over the rooms, so a room inside a larger space
is never excluded by it. Two spaces of the same size (within `EQUAL_AREA`) lying on each other are both kept, with a
warning. A hall drawn with the rooms inside it as holes does not lie on them (its footprint keeps the holes); a hall
drawn over the rooms inside it is proposed only when they cover at least `boundary_overlap` of it.
Small ducts (2026-12-15, S10): the model is for energy, so a shaft, chase or electrical riser under `absorb.max_m2` that
touches a larger room is not a room: `kind: "excluded"`, `excluded_by: "absorbed"`, `absorbed_by` (guid of the largest room
it touches) and the programme adds its area to that room. Stairs and lifts are never absorbed.
`room_exclude` and `vertical` are read first; `room_keep` rescues; `boundary_filter: false` switches off both rules.

Writes work/A/ifcplan/{plans.pdf, spaces.json, ifcplan.json} and sets in project.json the keys the PDF
chain reads (pdf, pdf_sha256, views, outline_widths, gap_m); `north_axis`, `levels`, `heights` and
`base_floor` only when they are absent (they are decisions; the values written carry a `*_source`).
`rooms.widths` absent, or exactly the old default [0.5] of an earlier ifcplan, becomes
[0.5, 0.43] (walls and curtain walls are partitions); any other value is kept (`rooms_widths`).
`rooms.door_widths` absent becomes [0.25]: `rooms` bridges a doorway with a drawn door in it, up to `door_max_m`.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from itertools import pairwise
from pathlib import Path

import numpy as np
from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.ops import polygonize, unary_union

from bim2osm.layout import config_path, plans_of
from bim2osm.pdfplan import PT

# Stroke widths (pt) of the generated drawing. The PDF chain selects lines by width.
W_OUTLINE = 3.0      # building outline (one closed face) -> outline_widths
W_VERTICAL = 2.0     # vertical elements (closed faces, apart from the outline) -> vertical_widths
W_WALL = 0.5         # cut walls (both faces) -> rooms.widths (partitions; axes from parallel faces)
W_DOOR = 0.25        # cut doors and the openings they fill: not walls; rooms.door_widths, so `rooms` bridges the doorway
W_WINDOW = 0.35      # cut windows
W_CURTAIN = 0.43     # cut curtain walls: own width, a partition by default (rooms.widths), unlike windows
W_COLUMN = 0.7       # cut columns: never partitions
W_SPACE = 0.15       # IfcSpace outlines (reference only, light)

ROOMS_WIDTHS = [W_WALL, W_CURTAIN]  # default rooms.widths: walls and curtain walls separate rooms
ROOMS_WIDTHS_OLD = [W_WALL]         # the default written by earlier versions of ifcplan

BOUNDARY_OVERLAP = 0.5  # ifcplan.boundary_overlap: share of a helper space that lies on spaces with boundaries
EQUAL_AREA = 0.005      # IFC without space boundaries: spaces within 0.5 % of each other's area are the same size
                        # (a copy of one footprint; measured: an area object drawn around one room is 1.2 % larger)

# every width stays more than 0.06 pt (pdfplan._segments tolerance) away from the others
ELEMENT_WIDTHS = {"IfcWall": W_WALL, "IfcCurtainWall": W_CURTAIN, "IfcWindow": W_WINDOW,
                  "IfcDoor": W_DOOR, "IfcColumn": W_COLUMN}
DRAWN_WIDTHS = {**ELEMENT_WIDTHS, "IfcOpeningElement": W_DOOR}  # + the voids the doors fill (read with the doors)


def rooms_widths(current: list[float] | None) -> list[float]:
    """The `rooms.widths` ifcplan leaves in project.json. Absent: the default (walls and curtain walls). Exactly the
    old default [W_WALL] written by an earlier ifcplan: upgraded to the new one, since that value was never a
    decision and the PDF it applied to is redrawn now with curtain walls at their own width (left at [W_WALL], an
    interior glazed partition would join two rooms). Any other value was set by hand and is kept."""
    if current is None or [float(w) for w in current] == ROOMS_WIDTHS_OLD:
        return list(ROOMS_WIDTHS)
    return current


# ----------------------------------------------------------------------------------------------- geometry

def slice_mesh(verts: np.ndarray, faces: np.ndarray, z: float) -> list[Polygon]:
    """Closed sections of a triangle mesh by the plane at height z (world XY polygons)."""
    tri = verts[faces]                      # (n, 3, 3)
    d = tri[:, :, 2] - z
    crossing = (d.min(axis=1) < 0) & (d.max(axis=1) > 0)
    segs = []
    for t, dd in zip(tri[crossing], d[crossing]):
        pts = []
        for i in range(3):
            a, b, da, db = t[i], t[(i + 1) % 3], dd[i], dd[(i + 1) % 3]
            if (da < 0) != (db < 0) and da != db:
                if da > db:  # same edge, same direction in both triangles: identical float result
                    a, b, da, db = b, a, db, da
                k = da / (da - db)
                pts.append(tuple(np.round(a[:2] + k * (b[:2] - a[:2]), 6)))
        if len(pts) == 2 and math.dist(pts[0], pts[1]) > 1e-6:
            segs.append(LineString(pts))
    if not segs:
        return []
    faces_ = [p.buffer(0) for p in polygonize(unary_union(segs)) if p.area > 1e-5]
    # a ring inside a ring is returned twice (outer-with-hole and the hole): keep the solid parts
    solid = unary_union(faces_)
    return [g for g in getattr(solid, "geoms", [solid]) if g.area > 1e-5]


def footprint(verts: np.ndarray, faces: np.ndarray) -> Polygon | None:
    """Plan projection of a mesh (union of its triangles)."""
    tris = [Polygon(t[:, :2]) for t in verts[faces]]
    tris = [t for t in tris if t.is_valid and t.area > 1e-7]
    if not tris:
        return None
    fp = unary_union(tris).buffer(0)
    if isinstance(fp, MultiPolygon):
        fp = max(fp.geoms, key=lambda g: g.area)
    return fp


def dominant_angle(polys: list[Polygon]) -> float:
    """CCW angle (degrees, in [0, 90)) of the dominant edge direction, weighted by edge length."""
    hist = np.zeros(900)
    edges = []
    for p in polys:
        c = np.asarray(p.exterior.coords)
        for (x0, y0), (x1, y1) in pairwise(c):
            L = math.hypot(x1 - x0, y1 - y0)
            if L < 0.2:
                continue
            a = math.degrees(math.atan2(y1 - y0, x1 - x0)) % 90.0
            edges.append((a, L))
            hist[int(a * 10) % 900] += L
    if not edges:
        return 0.0
    smooth = sum(np.roll(hist, s) for s in range(-5, 6))
    peak = int(np.argmax(smooth)) / 10.0
    num = den = 0.0
    for a, L in edges:  # length-weighted mean around the peak, circular in 90 deg
        da = (a - peak + 45.0) % 90.0 - 45.0
        if abs(da) <= 1.0:
            num += da * L
            den += L
    return round((peak + (num / den if den else 0.0)) % 90.0, 3)


def north_axis(true_north: tuple[float, float], rotation_deg: float) -> float:
    """OpenStudio north axis (clockwise from true north to the model +y) when the IFC plan is rotated by
    -rotation_deg to become the model frame."""
    a = math.radians(rotation_deg)
    u = (-math.sin(a), math.cos(a))  # model +y expressed in IFC plan coordinates
    ang = lambda v: math.degrees(math.atan2(v[1], v[0]))
    return round((ang(true_north) - ang(u)) % 360.0, 3)


# ------------------------------------------------------------------------------------------------ IFC read

def _meshes(f, entities, threads: int = 8):
    import ifcopenshell.geom

    s = ifcopenshell.geom.settings()
    s.set("use-world-coords", True)
    out = {}
    if not entities:
        return out
    it = ifcopenshell.geom.iterator(s, f, threads, include=entities)
    if it.initialize():
        while True:
            sh = it.get()
            g = sh.geometry
            out[sh.id] = (np.asarray(g.verts, dtype=float).reshape(-1, 3),
                          np.asarray(g.faces, dtype=int).reshape(-1, 3))
            if not it.next():
                break
    return out


def default_levels(storeys, unit: float, ground: str | None = None) -> tuple[dict, str]:
    """Level codes when project.json has no ``ifcplan.levels``: every IfcBuildingStorey bottom up, ``N00`` the one
    nearest z = 0 (or the declared ``ground`` storey, ``ifcplan.ground_storey``), ``N01``... above it and ``NS1``...
    below it (a proposal for the human to correct)."""
    named = [s for s in storeys if s.Name]
    names = [s.Name for s in named]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        raise ValueError(f"IfcBuildingStorey names repeat ({', '.join(dup)}): set ifcplan.levels by hand")
    order = sorted(named, key=lambda s: float(s.Elevation or 0.0))
    if not order:
        raise ValueError("the IFC has no named IfcBuildingStorey: set ifcplan.levels by hand")
    if ground:
        if ground not in [s.Name for s in order]:
            raise ValueError(f"ifcplan.ground_storey {ground!r} is not an IfcBuildingStorey of the IFC")
        g = [s.Name for s in order].index(ground)
        why = f"ifcplan.ground_storey, declared, {float(order[g].Elevation or 0.0) * unit:+.2f} m"
    else:
        g = min(range(len(order)), key=lambda i: abs(float(order[i].Elevation or 0.0)))
        why = f"nearest z 0, {float(order[g].Elevation or 0.0) * unit:+.2f} m"
    codes = {(f"N{i - g:02d}" if i >= g else f"NS{g - i}"): s.Name for i, s in enumerate(order)}
    src = (f"every IfcBuildingStorey by elevation, N00 = {order[g].Name!r} ({why}); bim2osm ifcplan default, "
           "check by hand")
    return codes, src


def mark_helper_spaces(spaces: list[dict], bounded: set[str], overlap: float, keep: re.Pattern) -> list[dict]:
    """Propose as not rooms the rooms of one storey with no space boundaries (guid not in ``bounded``) that lie on
    spaces that have them by at least ``overlap`` of their footprint: `kind` excluded, `excluded_by`,
    `boundary_overlap`. Returns the rooms without boundaries that stay rooms. ``keep`` (regex) is not touched."""
    cover = unary_union([s["polygon"] for s in spaces if s["guid"] in bounded and s["polygon"] is not None])
    kept = []
    for s in spaces:
        fp = s["polygon"]
        if s["kind"] != "room" or s["guid"] in bounded or fp is None or not fp.area or keep.search(space_text(s)):
            continue
        share = fp.intersection(cover).area / fp.area
        if share >= overlap - 1e-9:
            s.update(kind="excluded", excluded_by="space_boundaries", boundary_overlap=round(share, 2))
        else:
            kept.append(s)
    return kept


def mark_overlapping_spaces(spaces: list[dict], overlap: float, keep: re.Pattern) -> list[tuple[dict, dict]]:
    """IFC with no space boundaries at all: propose as not rooms the rooms of one storey whose footprint lies, by at
    least ``overlap``, on the union of the other spaces of the storey (rooms and vertical elements) that are each
    smaller than it (by more than EQUAL_AREA): `kind` excluded, `excluded_by` "overlap", `boundary_overlap`. All are
    measured before any is marked. Returns the pairs of spaces of the same size that lie on each other by at least
    ``overlap`` (duplicates, both kept). ``keep`` (regex) is not touched."""
    cands = [s for s in spaces if s["kind"] in ("room", "vertical") and s["polygon"] is not None and s["polygon"].area]
    found = []
    for s in cands:
        if s["kind"] != "room" or keep.search(space_text(s)):
            continue
        fp = s["polygon"]
        smaller = [o["polygon"] for o in cands if o is not s and o["polygon"].area < fp.area * (1 - EQUAL_AREA)
                   and o["polygon"].intersects(fp)]
        share = fp.intersection(unary_union(smaller)).area / fp.area if smaller else 0.0
        if share >= overlap - 1e-9:
            found.append((s, share))
    dup = []
    for i, a in enumerate(cands):
        for b in cands[i + 1:]:
            pa, pb = a["polygon"], b["polygon"]
            if (abs(pa.area - pb.area) <= EQUAL_AREA * max(pa.area, pb.area) and pa.intersects(pb)
                    and pa.intersection(pb).area >= (overlap - 1e-9) * max(pa.area, pb.area)
                    and "room" in (a["kind"], b["kind"])):
                dup.append((a, b))
    for s, share in found:
        s.update(kind="excluded", excluded_by="overlap", boundary_overlap=round(share, 2))
    return [(a, b) for a, b in dup if a["kind"] != "excluded" and b["kind"] != "excluded"]


ABSORB = {"match": r"\b(SHAFT|CHASE|RISER|DUCT|ELEC|HORMI)", "max_m2": 4.0}
NEVER_ABSORBED = re.compile(r"STAIR|LIFT|ELEVATOR", re.IGNORECASE)
WALL = 0.35  # m: two rooms with a partition between them touch


def mark_absorbed(spaces: list[dict], rule: dict | bool | None, keep: re.Pattern) -> list[dict]:
    """Small ducts and risers of one storey go to the largest room they touch (S10): `kind` excluded, `excluded_by`
    "absorbed", `absorbed_by`. Returns those that touch no larger room (they stay rooms). ``rule``: `ifcplan.absorb`."""
    if rule is False:
        return []
    r = {**ABSORB, **(rule if isinstance(rule, dict) else {})}
    match, top = re.compile(r["match"], re.IGNORECASE), float(r["max_m2"])
    rooms = [s for s in spaces if s["kind"] == "room" and s["polygon"] is not None]
    small = [s for s in rooms if s["polygon"].area < top and match.search(space_text(s))
             and not NEVER_ABSORBED.search(space_text(s)) and not keep.search(space_text(s))]
    ids, alone = {s["guid"] for s in small}, []
    for s in small:
        near = s["polygon"].buffer(WALL)
        hosts = [o for o in rooms if o["guid"] not in ids and o["polygon"].area > s["polygon"].area
                 and not NEVER_ABSORBED.search(space_text(o)) and near.intersection(o["polygon"]).area / WALL > 0.3]
        if hosts:
            s.update(kind="excluded", excluded_by="absorbed", absorbed_by=max(hosts, key=lambda o: o["polygon"].area)["guid"])
        else:
            alone.append(s)
    return alone


def space_text(s: dict) -> str:
    """The text room_exclude and room_keep read."""
    return " | ".join(s.get(k) or "" for k in ("name", "long_name", "object_type"))


def _grouped(spaces: list[dict]) -> str:
    """'GFA x4, Turning circle x12': name (without its numbers) and long name, most frequent first."""
    def label(s):
        name = re.sub(r"[\s.\-]*\d+$", "", (s["name"] or "").split(":")[0]).strip()
        return " ".join(dict.fromkeys(x for x in (name, s["long_name"]) if x)) or "(no name)"
    return ", ".join(k + (f" x{v}" if v > 1 else "") for k, v in Counter(label(s) for s in spaces).most_common())


def boundary_warnings(levels: dict) -> list[str]:
    """What the space boundaries proposed, for the modeller to check (one line per result)."""
    out = []
    for what, of in ((("space(s) proposed as not rooms (no space boundaries, on rooms that have them; check them, "
                       "ifcplan.room_keep rescues)"),
                      lambda lv: [s for s in lv["spaces"] if s.get("excluded_by") == "space_boundaries"]),
                     ("small duct(s) absorbed by the largest room beside them (ifcplan.absorb; ifcplan.room_keep rescues)",
                      lambda lv: [s for s in lv["spaces"] if s.get("excluded_by") == "absorbed"]),
                     ("small duct(s) beside no larger room, kept as rooms: check", lambda lv: lv.get("ducts_alone") or []),
                     ("space(s) with no space boundaries, kept: check (not a room: ifcplan.room_exclude)", lambda lv: lv.get("no_boundaries") or []),
                     (("space(s) proposed as not rooms (the IFC has no space boundaries; they lie on smaller spaces "
                       "of their storey; check them, ifcplan.room_keep rescues)"),
                      lambda lv: [s for s in lv["spaces"] if s.get("excluded_by") == "overlap"]),
                     ("space(s) on another of the same size (duplicates), both kept: check",
                      lambda lv: list({s["guid"]: s for pair in lv.get("duplicates") or [] for s in pair}.values()))):
        per = {code: of(lv) for code, lv in levels.items()}
        found = [s for ss in per.values() for s in ss]
        if found:
            out.append(f"{len(found)} {what}: " + ", ".join(f"{c} {len(ss)}" for c, ss in per.items() if ss)
                       + f": {_grouped(found)}")
    return out


def read_ifc(path: Path, cfg: dict) -> dict:
    """Cut every configured storey; return world-XY polygons per level and the IfcSpace programme."""
    import ifcopenshell
    import ifcopenshell.util.element as ue
    import ifcopenshell.util.unit as uu

    f = ifcopenshell.open(str(path))
    unit = uu.calculate_unit_scale(f)
    storeys = {s.Name: s for s in f.by_type("IfcBuildingStorey")}
    cut = float(cfg.get("cut_m", 1.2))
    never = r"(?!)"  # not "$^": that matches an empty LongName (sweep F-08: area objects became verticals)
    excl = re.compile(cfg.get("room_exclude") or never, re.IGNORECASE)
    vert = re.compile(cfg.get("vertical") or never, re.IGNORECASE)
    keep = re.compile(cfg.get("room_keep") or never, re.IGNORECASE)
    helpers = cfg.get("boundary_filter", True)
    bounded = {r.RelatingSpace.GlobalId for r in f.by_type("IfcRelSpaceBoundary")
               if r.RelatingSpace is not None and r.RelatingSpace.is_a("IfcSpace")} if helpers else set()
    overlap = float(cfg.get("boundary_overlap", BOUNDARY_OVERLAP)) if helpers else None  # read only when used
    if not cfg.get("levels"):
        cfg["levels"], cfg["levels_source"] = default_levels(f.by_type("IfcBuildingStorey"), unit,
                                                             cfg.get("ground_storey"))
    levels = {}
    for code, sname in cfg["levels"].items():
        if sname not in storeys:
            raise ValueError(f"IfcBuildingStorey {sname!r} not in the IFC (level {code})")
        st = storeys[sname]
        levels[code] = {"storey": sname, "z": round(float(st.Elevation or 0.0) * unit, 4),
                        "elements": {}, "spaces": []}
    # category of each element with geometry; a curtain wall's body is in its parts (plates, members)
    cat = {}
    for t in ELEMENT_WIDTHS:
        for e in f.by_type(t):
            if e.Representation is not None:
                cat[e.id()] = t
            if t == "IfcCurtainWall":
                for part in ue.get_decomposition(e):
                    if part.Representation is not None:
                        cat[part.id()] = t
            if t == "IfcDoor":  # also the void it fills: spans the doorway whatever the leaves (open, double) look like
                for rel in getattr(e, "FillsVoids", None) or ():
                    op = rel.RelatingOpeningElement
                    if op is not None and op.Representation is not None:
                        cat[op.id()] = "IfcOpeningElement"  # drawn as a door, never part of the outline
    meshes = _meshes(f, [f.by_id(i) for i in cat], int(cfg.get("threads", 8)))
    for eid, typ in cat.items():
        m = meshes.get(eid)
        if m is None:
            continue
        v, t = m
        zmin, zmax = v[:, 2].min(), v[:, 2].max()
        for lv in levels.values():
            zc = lv["z"] + cut
            if zmin < zc < zmax:
                polys = slice_mesh(v, t, zc)
                if polys:
                    lv["elements"].setdefault(typ, []).extend(polys)
    spaces = {code: [e for e in ue.get_decomposition(storeys[lv["storey"]]) if e.is_a("IfcSpace")]
              for code, lv in levels.items()}
    smeshes = _meshes(f, [s for ss in spaces.values() for s in ss], int(cfg.get("threads", 8)))
    for code, ss in spaces.items():
        for sp in ss:
            m = smeshes.get(sp.id())
            fp = footprint(*m) if m is not None else None
            text = space_text({"name": sp.Name, "long_name": sp.LongName, "object_type": sp.ObjectType})
            qto = ue.get_psets(sp).get("Qto_SpaceBaseQuantities", {})
            kind = "excluded" if excl.search(text) else ("vertical" if vert.search(sp.LongName or "") else "room")
            occ = ue.get_psets(sp).get("Pset_SpaceOccupancyRequirements", {}).get("OccupancyType")
            levels[code]["spaces"].append({
                "guid": sp.GlobalId, "name": sp.Name, "long_name": sp.LongName, "object_type": sp.ObjectType,
                "kind": kind, "qto_net_floor_area": qto.get("NetFloorArea"), "occupancy_type": occ,
                "z_min": round(float(m[0][:, 2].min()), 3) if m is not None else None,
                "polygon": fp})
        if bounded:  # before the outline, which is drawn around the rooms
            levels[code]["no_boundaries"] = mark_helper_spaces(levels[code]["spaces"], bounded, overlap, keep)
        elif helpers:  # the IFC has no space boundaries at all: the helper is the larger space over smaller ones
            levels[code]["duplicates"] = mark_overlapping_spaces(levels[code]["spaces"], overlap, keep)
        levels[code]["ducts_alone"] = mark_absorbed(levels[code]["spaces"], cfg.get("absorb"), keep)
    roof_slabs = []  # candidates for the top storey height (ifcplan.top_height = "roof_slab")
    if cfg.get("top_height") == "roof_slab":
        cands = roof_candidates(f)
        rmeshes = _meshes(f, [e for e, _ in cands], int(cfg.get("threads", 8)))
        for e, source in cands:
            m = rmeshes.get(e.id())
            if m is None:
                continue
            fp = footprint(*m)
            t = ue.get_type(e)
            roof_slabs.append({"name": (t.Name if t else None) or e.Name or e.GlobalId, "guid": e.GlobalId,
                               "z_bottom": round(float(m[0][:, 2].min()), 3), "z_top": round(float(m[0][:, 2].max()), 3),
                               "area": round(fp.area, 2) if fp is not None else 0.0, "source": source})
    tn = (0.0, 1.0)
    for c in f.by_type("IfcGeometricRepresentationContext"):
        if getattr(c, "TrueNorth", None) is not None:
            tn = tuple(float(x) for x in c.TrueNorth.DirectionRatios[:2])
            break
    return {"levels": levels, "true_north": tn, "unit_scale": unit, "schema": f.schema, "roof_slabs": roof_slabs}


def roof_candidates(f) -> list[tuple]:
    """Elements that may give the top storey height, each with its source: IfcSlab with PredefinedType ROOF;
    IfcRoof with a body of its own (a representation with RepresentationIdentifier 'Body'; a FootPrint or Box alone
    is not one); and, for an IfcRoof without it, the IfcSlab parts it aggregates (IfcRelAggregates; a Revit roof
    exported as IFC2x3 can be an IfcRoof made of slabs of any type) that are not ROOF slabs already. Other parts
    (the mullions and panels of a sloped glazing) are not candidates. Only elements with a representation."""
    import ifcopenshell.util.element as ue

    out, seen = [], set()

    def body(e) -> bool:
        reps = e.Representation.Representations if getattr(e, "Representation", None) is not None else ()
        return any(r.RepresentationIdentifier == "Body" for r in reps)

    def add(e, source):
        if e.id() not in seen and getattr(e, "Representation", None) is not None:
            seen.add(e.id())
            out.append((e, source))

    for e in f.by_type("IfcSlab"):
        if (e.PredefinedType or "") == "ROOF":
            add(e, "IfcSlab ROOF")
    for r in f.by_type("IfcRoof"):
        if body(r):
            add(r, "IfcRoof")
            continue
        for part in ue.get_decomposition(r):
            if part.is_a("IfcSlab"):
                add(part, f"slab of IfcRoof {r.Name or r.GlobalId}")
    return out


def top_from_roof_slab(slabs: list[dict], top: dict, min_share: float = 0.5) -> dict | None:
    """The roof slab that gives the top storey height: above the top floor (bottom > floor + 1 m), the
    largest by plan area, and covering at least ``min_share`` of the top storey outline; None if there is none."""
    floor = float(top["z"])
    outline = top.get("outline")
    need = min_share * outline.area if outline is not None and not outline.is_empty else 0.0
    over = [s for s in slabs if s["z_bottom"] > floor + 1.0 and s["area"] >= need]
    return max(over, key=lambda s: s["area"]) if over else None


# --------------------------------------------------------------------------------------------- the drawing

def building_outline(lv: dict, close_m: float = 0.25, open_m: float = 0.2) -> Polygon:
    """Exterior face at the cut: union of every cut element and room footprint, small gaps closed,
    holes filled (courtyards are not supported downstream yet)."""
    parts = [p for t, ps in lv["elements"].items() if t != "IfcOpeningElement" for p in ps]  # a void is no element
    parts += [s["polygon"] for s in lv["spaces"] if s["polygon"] is not None and s["kind"] != "excluded"]
    parts = [p.buffer(0) for p in parts if p is not None and not p.is_empty]
    u = unary_union(parts).buffer(close_m, join_style="mitre").buffer(-close_m, join_style="mitre")
    # opening: stubs thinner than 2 * open_m (free wall ends, fins) are not part of the exterior face
    u = u.buffer(-open_m, join_style="mitre").buffer(open_m, join_style="mitre")
    if u.is_empty:  # nothing cut at this storey (a parapet or roof reference level)
        return Polygon()
    if isinstance(u, MultiPolygon):
        u = max(u.geoms, key=lambda g: g.area)
    return Polygon(u.exterior).simplify(0.005)


def build(project) -> dict:
    """Read the IFC, write the plan set and the programme, set the PDF-chain keys in project.json."""
    import pymupdf

    from bim2osm.dwg import sha256

    root = Path(project.root)
    cfg = project.cfg["ifcplan"]
    ifc = root / cfg["ifc"]
    digest = sha256(ifc)
    if cfg.get("ifc_sha256") and cfg["ifc_sha256"] != digest:
        raise ValueError("IFC hash differs from ifcplan.ifc_sha256")
    defaulted = not cfg.get("levels")
    data = read_ifc(ifc, cfg)
    levels = data["levels"]
    rot = cfg.get("rotation_deg")
    # walls of every level: the first storey may be an empty reference level (s06 'Sea Level', sweep F-10)
    measured = dominant_angle([p for lv in levels.values() for p in lv["elements"].get("IfcWall", [])])
    rot = measured if rot is None else float(rot)
    if rot > 45.0:
        rot -= 90.0  # smallest turn that makes the walls orthogonal
    rotate = lambda g: affinity.rotate(g, -rot, origin=(0, 0))
    for lv in levels.values():
        lv["elements"] = {k: [rotate(p) for p in v] for k, v in lv["elements"].items()}
        for s in lv["spaces"]:
            s["polygon"] = rotate(s["polygon"]) if s["polygon"] is not None else None
        lv["outline"] = building_outline(lv)
    empty = [c for c, lv in levels.items() if lv["outline"].is_empty]
    if empty and not defaulted:
        raise ValueError(f"nothing cut at +{cfg.get('cut_m', 1.2)} m on level(s) {', '.join(empty)}: "
                         "remove them from ifcplan.levels or change cut_m")
    if empty:  # default levels (sweep F-06): a storey with nothing at the cut is not a floor plan
        cfg["levels_source"] += "; left out, nothing cut: " + ", ".join(f"{c} {levels[c]['storey']!r}" for c in empty)
        for c in empty:
            del levels[c], cfg["levels"][c]
    if not levels:
        raise ValueError("nothing cut on any storey")
    margin = 3.0
    xs = [lv["outline"].bounds for lv in levels.values()]
    ox, oy = min(b[0] for b in xs) - margin, min(b[1] for b in xs) - margin
    W = max(b[2] for b in xs) - ox + margin
    H = max(b[3] for b in xs) - oy + margin
    shift = lambda g: affinity.translate(g, -ox, -oy)
    scale = float(cfg.get("scale", 100))
    k = PT * scale
    wpt, hpt = W / k, H / k
    from bim2osm.layout import work_dir

    out = plans_of(work_dir(root)) / "ifcplan"
    out.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    views, programme, report = {}, [], {}

    def to_pt(poly):
        return [pymupdf.Point(x / k, hpt - y / k) for x, y in poly.exterior.coords]

    def draw(page, poly, width, color, fill=None):
        sh = page.new_shape()
        sh.draw_polyline(to_pt(poly))
        sh.finish(width=width, color=color, fill=fill, closePath=True)
        sh.commit()
        for ring in poly.interiors:
            sh = page.new_shape()
            sh.draw_polyline(to_pt(Polygon(ring)))
            sh.finish(width=width, color=color, closePath=True)
            sh.commit()

    for i, (code, lv) in enumerate(levels.items()):
        page = doc.new_page(width=wpt, height=hpt)
        for s in lv["spaces"]:
            if s["polygon"] is not None:
                draw(page, shift(s["polygon"]), W_SPACE, (0.55, 0.75, 0.55))
        for typ, polys in lv["elements"].items():
            col = {"IfcWall": (0, 0, 0), "IfcColumn": (0.35, 0.35, 0.35), "IfcDoor": (0.75, 0.45, 0),
                   "IfcWindow": (0.1, 0.55, 0.85), "IfcCurtainWall": (0.1, 0.4, 0.75),
                   "IfcOpeningElement": (0.75, 0.45, 0)}[typ]
            fill = (0.8, 0.8, 0.8) if typ == "IfcWall" else None
            for p in polys:
                draw(page, shift(p), DRAWN_WIDTHS[typ], col, fill)
        draw(page, shift(lv["outline"]), W_OUTLINE, (0.8, 0, 0))
        nvert = 0
        for s in lv["spaces"]:
            poly = s.pop("polygon")
            row = {k_: v for k_, v in s.items()}
            row["level"] = code
            if poly is not None:
                poly = shift(poly)
                c = poly.representative_point()
                row.update(area=round(poly.area, 2), point=[round(c.x, 3), round(c.y, 3)],
                           polygon=[[round(x, 4), round(y, 4)] for x, y in poly.exterior.coords[:-1]])
                if s["kind"] == "vertical":
                    draw(page, poly, W_VERTICAL, (0.85, 0.3, 0))
                    nvert += 1
                if s["kind"] != "excluded":
                    page.insert_text(pymupdf.Point(c.x / k - 6, hpt - c.y / k), f"{s['name']} {s['long_name'] or ''}",
                                     fontsize=4, color=(0, 0.4, 0))
            programme.append(row)
        page.insert_text(pymupdf.Point(20, 20), f"{code} = {lv['storey']} (z {lv['z']} m), section at +{cfg.get('cut_m', 1.2)} m, "
                         f"1:{scale:g}, rotated {-rot:+.3f} deg; generated from the IFC by bim2osm ifcplan", fontsize=8)
        views[code] = {"bbox_pt": [0, 0, round(wpt, 3), round(hpt, 3)], "scale": scale, "page": i,
                       "origin_pt": [0, round(hpt, 3)], "align_to": False}
        report[code] = {"storey": lv["storey"], "z": lv["z"], "outline_area": round(lv["outline"].area, 2),
                        "cut_elements": {t: len(v) for t, v in lv["elements"].items()},
                        "spaces": {kk: sum(1 for s in lv["spaces"] if s["kind"] == kk)
                                   for kk in ("room", "vertical", "excluded")},
                        "vertical_drawn": nvert,
                        "space_z_min_median": float(np.median([s["z_min"] for s in lv["spaces"] if s["z_min"] is not None]))
                        if lv["spaces"] else None}
    pdf = out / "plans.pdf"
    doc.save(pdf)
    na = north_axis(data["true_north"], rot)
    meta = {"ifc": cfg["ifc"], "ifc_sha256": digest, "schema": data["schema"], "true_north": data["true_north"],
            "rotation_deg": rot, "rotation_measured_deg": measured, "north_axis": na,
            "frame_origin_world": [round(ox, 4), round(oy, 4)], "frame": "IFC world XY rotated by -rotation_deg "
            "about (0, 0), then translated by -frame_origin_world", "levels": report}
    warnings = meta["warnings"] = boundary_warnings(levels)
    if not cfg.get("vertical") and (n := sum(bool(NEVER_ABSORBED.search(r.get("long_name") or "")) for r in programme)):
        warnings.append(f"{n} space(s) look like stairs or lifts and ifcplan.vertical is not set: set it (e.g. \"STAIR|LIFT\"), "
                        "phase 3 stacks them")
    if defaulted:
        warnings.append(f"levels proposed from the IfcBuildingStorey ({', '.join(levels)}): check ifcplan.levels "
                        "and levels_source in project.json")
    (out / "spaces.json").write_text(json.dumps(programme, indent=1, ensure_ascii=False))
    pc = project.cfg
    rel = str(pdf.relative_to(root))
    pc.update({"pdf": rel, "pdf_sha256": sha256(pdf), "page": 0, "views": views,
               "outline_widths": [W_OUTLINE], "vertical_widths": [W_VERTICAL], "gap_m": float(pc.get("gap_m", 0.3))})
    rcfg = pc.setdefault("rooms", {})
    rcfg["widths"] = rooms_widths(rcfg.get("widths"))
    rcfg.setdefault("door_widths", [W_DOOR])  # a drawn door bridges its doorway whatever its width (rooms)
    if "north_axis" not in pc:
        pc["north_axis"] = na
        pc["north_axis_source"] = (f"IFC TrueNorth {data['true_north']}; plan rotated {-rot:+.3f} deg to the "
                                   "dominant wall direction (bim2osm ifcplan)")
    elif abs((float(pc["north_axis"]) - na + 180.0) % 360.0 - 180.0) > 0.5:  # kept, never overwritten (s05 2026-11-18)
        warnings.append(f"north_axis in project.json is {pc['north_axis']} deg but this IFC and rotation "
                        f"{rot:+.3f} deg give {na} deg: delete north_axis to take the measured one, or keep yours")
    codes = list(levels)
    if "base_floor" not in pc:  # z = 0 of the model: ground floor, so storeys below it go under grade (sweep F-04)
        pc["base_floor"] = "N00" if "N00" in codes else codes[0]
        pc["base_floor_source"] = (("ifcplan.ground_storey (declared)" if cfg.get("ground_storey") else
                                    "IfcBuildingStorey nearest z 0 (bim2osm ifcplan)") if "N00" in codes
                                   else "lowest level (bim2osm ifcplan)")
    if "levels" not in pc:
        zs = [levels[c]["z"] for c in codes]
        pc["levels"] = [{"name": c, "height": round(zs[i + 1] - zs[i], 3) if i + 1 < len(zs) else None}
                        for i, c in enumerate(codes)]
        src = "IfcBuildingStorey elevation differences (bim2osm ifcplan)"
        top = pc["levels"][-1]
        roof = top_from_roof_slab(data.get("roof_slabs") or [], levels[codes[-1]]) \
            if cfg.get("top_height") == "roof_slab" else None
        if roof:  # top face of the largest roof slab over the top storey (exterior face of the envelope)
            top["height"] = round(roof["z_top"] - levels[codes[-1]]["z"], 3)
            what = "roof slab" if roof.get("source", "IfcSlab ROOF") == "IfcSlab ROOF" else roof["source"]
            src += (f"; top level {top['name']} = top of {what} {roof['name']} (+{roof['z_top']:.3f} m, "
                    f"{roof['area']:.0f} m2) minus the storey (ifcplan.top_height roof_slab)")
        elif len(codes) > 1:  # default rule (2026-11-18): the top storey takes the height of the one below
            top["height"] = pc["levels"][-2]["height"]
            src += f"; top level {top['name']} = height of {pc['levels'][-2]['name']} (default, check: roof slabs)"
            warnings.append(f"top level {top['name']} height {top['height']} m = the level below (default"
                            + ("; no roof slab over it" if cfg.get("top_height") == "roof_slab" else "")
                            + "); check it against the roof slabs")
        else:
            src += "; single level: height set by hand"
            warnings.append(f"single level {top['name']}: no height, set it by hand in project.json levels/heights")
        pc["heights"] = {lv_["name"]: lv_["height"] for lv_ in pc["levels"]}
        pc["heights_source"] = src
    (out / "ifcplan.json").write_text(json.dumps(meta, indent=2))
    pj = config_path(root)
    if pj.exists():
        pj.write_text(json.dumps(pc, indent=2, ensure_ascii=False))
    return meta
