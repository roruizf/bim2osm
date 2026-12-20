"""Geometry audit of an OSM from the OpenStudio / EnergyPlus point of view.

Every check has an id, a criterion and a verdict (PASS / FAIL / WARN); the model is approved only
with no FAIL. WARN items are listed for the modeller (declared exceptions).

  G1 EnergyPlus      run with Output:Diagnostics DisplayExtraWarnings: 0 severe, 0 fatal, and no
                     geometry warning (surfaces, vertices, convexity, enclosure, volume)
  G2 Enclosure       every space is a closed volume with outward-facing surfaces (OpenStudio)
  G3 Adjacency       every "Surface" boundary has a reciprocal partner in another space with the same
                     area, coincident reversed vertices (<= 1 mm) and opposite normal
  G4 Hidden exterior no Outdoors/Ground surface lies against another space (a missing adjacency), and
                     no adjacency joins surfaces that do not touch
  G5 Floor balance   per storey, floor area of spaces = sum of their footprints; interior ceilings of
                     each level = interior floors of the level above
  G6 Near vertices   no two distinct vertices of one space closer than 10 mm (SketchUp and OpenStudio
                     merge or subdivide them: "surface subdivided because of connected geometry")
  G7 Small surfaces  surfaces < 0.5 m2 or narrower than 0.10 m (WARN, listed)
  G8 Openings        every window/door coplanar with its wall, inside it (windows >= 10 mm from its
                     edges, doors may stand on its base)
                     and not overlapping another opening; window-to-wall ratio by orientation (info)
  G9 Openings        every IFC window, door and glazed panel on the envelope against the OSM subsurfaces
     coverage        (envelope_check.openings): ok when covered >= 90 %, else partial or missing; and the IFC opening
                     area of each orientation covered >= 90 %. WARN when an opening is not ok or an orientation is
                     below 90 %, listed (IFC ids, name, orientation, status, covered share); elements the modeller
                     left out (ifc_openings.exclude_guid / exclude_regex) are not measured, listed as excluded
  G10 Shading        the shading candidates of the IFC (envelope_check.shading): WARN when one is not covered
     coverage
  G11 Coplanar       no two planar surfaces (space surfaces, subsurfaces, shading surfaces of every group) in one
     overlaps        plane (normals parallel or opposite within 1 deg, <= 1 mm apart) overlapping by more than
                     0.001 m2 and wider than 1 mm: SketchUp merges coplanar faces and cannot draw both ("shares the
                     same SketchUp face").
                     A surface and its adjacent partner, and a subsurface and its host (and the host's partner), are
                     not compared; surfaces that only touch along an edge do not overlap

G9 and G10 measure the model against its IFC: they run when the project reads openings or shading from an IFC
(``ifc_openings`` / ``ifc_shading``); the audit then runs ``envelope_check`` on the audited OSM (sheets and CSVs in
<project>/_work/agent/envelope). They are "n/a" only when the project reads nothing from an IFC (or the audit ran
without its project); an IFC file not found, a missing registration or a failing check gives WARN with the reason. G9 and G10
only warn: they never change the approval. A check with verdict WARN lists what the modeller has to look at; it is not
an error of the model.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon

GEOMETRY_WORDS = ("vertex", "vertices", "collinear", "colinear", "convex", "enclos", "volume", "degenerate",
                  "tilt", "azimuth", "upside", "planar", "surface area", "surface=", 'surface="', "zone floor area",
                  "shading", "subsurface", "overlap", "intersect")
NOT_GEOMETRY = ("groundtemperature", "checkusedconstructions", "unused construction", "lifecyclecost", "output:meter",
                "design day", "tabular", "utility:tariff")
NEAR_VERTEX = 0.010
SMALL_AREA = 0.5
SMALL_WIDTH = 0.10
COVERED = 0.90  # G9: an IFC opening, and the IFC opening area of an orientation, is covered from 90 %
COPLANAR_ANGLE = 1.0  # G11: degrees between the normals of two surfaces in one plane
COPLANAR_DIST = 0.001  # G11: m between their planes (the adjacency tolerance of G3)
# G11: m2 of overlap. Far above float noise and far below any real surface (G7 lists those under 0.5 m2); an overlap
# must also be wider than COPLANAR_DIST, so slivers along a shared edge within the plane tolerance never count
COPLANAR_AREA = 0.001


def _world(s):
    t = s.space().get().transformation() if s.space().is_initialized() else None
    vs = (t * s.vertices()) if t is not None else s.vertices()
    return [(v.x(), v.y(), v.z()) for v in vs]


def _normal(pts):
    nx = ny = nz = 0.0
    for (x0, y0, z0), (x1, y1, z1) in zip(pts, pts[1:] + pts[:1], strict=True):
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    n = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    return nx / n, ny / n, nz / n


def _plane_poly(pts):
    """Polygon of a planar surface in its own 2D frame (drop the axis closest to the normal)."""
    n = _normal(pts)
    k = max(range(3), key=lambda i: abs(n[i]))
    keep = [i for i in range(3) if i != k]
    return Polygon([(p[keep[0]], p[keep[1]]) for p in pts]).buffer(0), k, sum(p[k] for p in pts) / len(pts)


def _width(poly: Polygon) -> float:
    r = poly.minimum_rotated_rectangle
    if r.geom_type != "Polygon":
        return 0.0
    cs = list(r.exterior.coords)
    return min(math.dist(cs[0], cs[1]), math.dist(cs[1], cs[2]))


def shade_on_shade(block: str) -> bool:
    """A shadow-overlap overflow where the overlapped figure is itself a shading surface: it changes no shadow on a
    heat-balance surface (and nothing at all while solar reflections are off)."""
    return "too many figures" in block.lower() and bool(
        re.search(r"Figure being Overlapped=.*Surface Class=\[[^\]]*Shading", block))


WHAT = (  # (pattern in the warning, short description) for the G1 table
    ("chksbs", "subsurface outside its wall"),
    ("colinear with previous and next", "collinear vertex (removed by EnergyPlus)"),
    ("collinear points that have been removed", "collinear vertices removed"),
    ("reprocessed as sides", "vertices reprocessed"),
    ("coincident/collinear vertices", "coincident/collinear vertices (count)"),
    ("degenerate", "degenerate surface (< 3 sides)"),
    ("non-convex", "non-convex surface in a shading calculation"),
    ("not fully enclosed", "zone not enclosed"),
    ("too many figures", "shadow overlap limit"),
    ("upside down", "surface upside down"),
)


def explain_block(block: str, osm) -> dict:
    """One EnergyPlus warning block -> {code, surface, subsurface, space, what, text}: the routine code (CHKSBS,
    CheckConvexity…), the surface it names (looked up in the model, EnergyPlus upper-cases names) and its space."""
    text = " ".join(x.strip().lstrip("*~ ").strip() for x in block.strip().splitlines())
    head = block.strip().splitlines()[0]
    m = re.search(r"\(([A-Z]{4,})\)", head) or re.search(r"\*\*\s+(\w+):", head)
    code = m.group(1) if m else "?"
    surf = re.search(r'Surface\s*=?\s*"([^"]+)"', text)
    sub = re.search(r'SubSurface\s*=?\s*"([^"]+)"', text)
    zone = re.search(r'Zone\s*=\s*"([^"]+)"', text)
    by_name = {x.nameString().upper(): x for x in osm.getSurfaces()}
    srf = by_name.get(surf.group(1).upper()) if surf else None
    space = srf.space().get().nameString() if srf is not None and srf.space().is_initialized() else ""
    if not space and zone:
        space = next((sp.nameString() for sp in osm.getSpaces() if sp.thermalZone().is_initialized()
                      and sp.thermalZone().get().nameString().upper() == zone.group(1).upper()), zone.group(1))
    low = text.lower()
    what = next((w for key, w in WHAT if key in low), head.split("**")[-1].strip()[:80])
    vertex = re.search(r"vertex (\d+)", text)
    return {"code": code, "surface": srf.nameString() if srf is not None else (surf.group(1) if surf else ""),
            "subsurface": sub.group(1) if sub else "", "space": space, "what": what,
            "vertex": int(vertex.group(1)) if vertex else None, "text": text[:300]}


# EnergyPlus warnings that are information about a correct model, with what they mean (2026-11-19)
INFO_WARNINGS = {
    "z coordinate < 0": "surfaces below the site's ground level (sunken entrance walls and windows, the foot of "
                        "terrace walls used as shades): EnergyPlus gives them zero wind and ground-level air "
                        "temperature, which is what a sunken surface sees",
    "nominally unused constructions": "Construction:AirBoundary is not a heat-transfer construction: EnergyPlus "
                                      "lists it as unused although the air walls use it",
}


def explain_warning(line: str) -> str | None:
    low = line.lower()
    return next((w for k, w in INFO_WARNINGS.items() if k in low), None)


def lost_openings(osm, sql: Path) -> list[str]:
    """The windows and doors of the OSM that EnergyPlus did not simulate (absent from its surface table): OpenStudio draws
    them, the energy model has fewer. Empty when the run wrote no SQL output."""
    import sqlite3

    if not sql.exists():
        return []
    with sqlite3.connect(sql) as c:
        try:
            got = {r[0].upper() for r in c.execute("select SurfaceName from Surfaces where ClassName in "
                                                   "('Window', 'Door', 'GlassDoor', 'TubularDaylightDome', 'TubularDaylightDiffuser')")}
        except sqlite3.Error:
            return []
    return sorted(s.nameString() for s in osm.getSubSurfaces() if s.nameString().upper() not in got)


def check_energyplus(osm, epw: Path, run_dir: Path, days: int = 2) -> dict:
    """G1. Geometry warnings come out while EnergyPlus sets the model up (surfaces, shading combinations), so
    `days` of run period are enough (default 2: about 30 s instead of 90 s for an annual run); days=0 = annual."""
    import openstudio

    from bim2osm.engine import simulate

    m = openstudio.model.Model(osm.clone(True).to_Model())
    diag = m.getOutputDiagnostics()
    diag.addKey("DisplayExtraWarnings")
    if days:
        rp = m.getRunPeriod()
        rp.setBeginMonth(1)
        rp.setBeginDayOfMonth(1)
        rp.setEndMonth(1)
        rp.setEndDayOfMonth(min(int(days), 31))
    res = simulate(m, epw, run_dir)
    err = run_dir / "run" / "eplusout.err"
    text = err.read_text(errors="replace") if err.exists() else ""
    geo, other, declared, fatal, details = [], [], [], 0, []
    explained = _explained_zone_warnings(osm, run_dir / "run" / "eplusout.eio")
    reflections = "reflection" in str(m.getSimulationControl().solarDistribution()).lower()
    for block in re.split(r"\n(?=\s*\*\* (?:Warning|Severe|  Fatal) \*\*)", text):
        head = block.strip().splitlines()[0] if block.strip() else ""
        if "** Fatal" in head:
            fatal += 1
        if "** Warning **" in head or "** Severe  **" in head:
            line = " ".join(x.strip() for x in block.strip().splitlines()[:2])
            low = line.lower()
            is_geo = any(w in low for w in GEOMETRY_WORDS) and not any(w in low for w in NOT_GEOMETRY)
            why = next((w for key, w in explained.items() if key in low), None) if is_geo else None
            if is_geo and not why and not reflections and shade_on_shade(block):
                why = "shade on shade only: no heat-balance surface involved (reflections off)"
            if why:
                declared.append(f"{line[:160]} -> {why}")
            else:
                (geo if is_geo else other).append(line[:220])
                if is_geo:
                    details.append(explain_block(block, osm))
    lost = lost_openings(osm, run_dir / "run" / "eplusout.sql")
    ok = res.completed_status == "Success" and (res.severe or 0) == 0 and fatal == 0 and not geo and not lost
    return {"id": "G1", "name": "EnergyPlus", "verdict": "PASS" if ok else "FAIL",
            "criterion": "0 severe, 0 fatal, 0 geometry warnings (DisplayExtraWarnings); every opening of the OSM simulated",
            "openings_lost": lost,
            "status": res.completed_status, "severe": res.severe, "warnings": res.warnings, "fatal": fatal,
            "geometry_warnings": geo, "geometry_details": details, "declared_warnings": declared,
            "other_warnings": len(other),
            "other_warning_lines": [{"text": x, "meaning": explain_warning(x)} for x in other[:20]]}


def _explained_zone_warnings(osm, eio: Path) -> dict[str, str]:
    """Zone warnings that are expected and verified, by lower-case key found in the warning:
    - a zone of several spaces is "not fully enclosed" for EnergyPlus (the walls between its spaces put
      each edge on three surfaces) -> accepted when its volume equals the sum of its spaces' volumes;
    - a zone whose only floor is an air boundary (a void open to the level below) has "no floor";
    - a zone over several storeys (a stair enclosure, a lift shaft: bim2osm.zoning) has an "entered floor area" that
      differs from the sum of its spaces' floor areas as EnergyPlus shares them -> accepted when the zone floor area
      EnergyPlus uses equals the sum of the OSM spaces' floor areas (2026-12-18)."""
    vols, areas, col, acol = {}, {}, None, None
    if eio.exists():
        for line in eio.read_text(errors="replace").splitlines():
            f = [x.strip() for x in line.split(",")]
            if line.startswith("! <Zone Information>") and "Volume {m3}" in f:
                col = f.index("Volume {m3}")
                acol = f.index("Floor Area {m2}") if "Floor Area {m2}" in f else None
            elif line.startswith(" Zone Information,") and col is not None:
                try:
                    vols[f[1].lower()] = float(f[col])
                    if acol is not None:
                        areas[f[1].lower()] = float(f[acol])
                except (IndexError, ValueError):
                    continue
    out = {}
    for z in osm.getThermalZones():
        sps = list(z.spaces())
        key = z.nameString().lower()
        if len(sps) > 1:
            total = sum(sp.volume() for sp in sps)
            v = vols.get(key)
            if v is not None and abs(v - total) <= 0.01 * total:
                out[f'zone="{key}" is not fully enclosed'] = (f"zone of {len(sps)} spaces; EnergyPlus volume "
                                                             f"{v:.1f} = sum of spaces {total:.1f} m3")
            fa, area = areas.get(key), sum(sp.floorArea() for sp in sps)
            if fa is not None and abs(fa - area) <= 0.01 * max(area, 1e-6):
                out[f'entered floor area for zone="{key}"'] = (f"zone of {len(sps)} spaces; EnergyPlus zone floor area "
                                                               f"{fa:.1f} = sum of spaces {area:.1f} m2")
        floors = [f for sp in sps for f in sp.surfaces() if f.surfaceType() == "Floor"]
        if floors and all(f.construction().is_initialized() and f.construction().get().iddObjectType()
                          == openstudio_air_boundary() for f in floors):
            out[f'no floor exists in zone="{key}"'] = "its floor is an air boundary (void open to the level below)"
    return out


def openstudio_air_boundary():
    import openstudio

    return openstudio.IddObjectType("OS:Construction:AirBoundary")


def check_enclosure(osm) -> dict:
    bad = []
    for sp in osm.getSpaces():
        closed = sp.isEnclosedVolume()
        wrong = [s.nameString() for s in sp.findSurfacesWithIncorrectOrientation()]
        if not closed or wrong:
            bad.append({"space": sp.nameString(), "closed": closed, "wrong_orientation": wrong})
    return {"id": "G2", "name": "Enclosure", "verdict": "FAIL" if bad else "PASS",
            "criterion": "every space closed, all surfaces facing out", "items": bad}


def check_adjacency(osm, tol: float = 0.001) -> dict:
    bad = []
    pairs = 0
    for s in osm.getSurfaces():
        if s.outsideBoundaryCondition() != "Surface":
            continue
        o = s.adjacentSurface()
        name = s.nameString()
        if not o.is_initialized():
            bad.append({"surface": name, "why": "no partner"})
            continue
        o = o.get()
        pairs += 1
        if not o.adjacentSurface().is_initialized() or o.adjacentSurface().get().handle() != s.handle():
            bad.append({"surface": name, "why": "partner not reciprocal"})
            continue
        if s.space().get().handle() == o.space().get().handle():
            bad.append({"surface": name, "why": "partner in the same space"})
        a, b = _world(s), _world(o)
        if abs(s.grossArea() - o.grossArea()) > max(0.001 * s.grossArea(), 1e-4):
            bad.append({"surface": name, "why": f"area {s.grossArea():.4f} vs {o.grossArea():.4f}"})
        far = max(min(math.dist(p, q) for q in b) for p in a)
        if far > tol or len(a) != len(b):
            bad.append({"surface": name, "why": f"vertices do not coincide (max {far * 1000:.1f} mm)"})
        na, nb = _normal(a), _normal(b)
        if sum(x * y for x, y in zip(na, nb, strict=True)) > -0.999:
            bad.append({"surface": name, "why": "normals not opposite"})
    return {"id": "G3", "name": "Adjacency", "verdict": "FAIL" if bad else "PASS",
            "criterion": "reciprocal partner, other space, same area, same vertices reversed",
            "pairs": pairs // 2, "items": bad[:50], "n_bad": len(bad)}


def hidden_exteriors(surfs: list[tuple]) -> list[tuple]:
    """The rule of G4 on plain surfaces [(key, space, boundary condition, points, *holes)]: (key, key of the surface it
    lies against, overlap in m2) of every exterior one lying on a surface of another space."""
    by_plane: dict[tuple, list] = {}
    for key, space, bc, pts, *holes in surfs:
        poly, k, c = _plane_poly(pts)
        for h in holes:
            poly = poly.difference(_plane_poly(h)[0])
        by_plane.setdefault((k, round(c, 3)), []).append((key, space, bc, poly, poly.bounds if not poly.is_empty else None))
    bad = []
    for group in by_plane.values():
        for i, (key, space, bc, p, a) in enumerate(group):
            if bc not in ("Outdoors", "Ground") or a is None:
                continue
            for key2, space2, _, q, b in group[i + 1:] + group[:i]:
                if space2 == space or b is None or b[0] >= a[2] or a[0] >= b[2] or b[1] >= a[3] or a[1] >= b[3]:
                    continue
                ov = p.intersection(q).area
                if ov > 0.01:
                    bad.append((key, key2, ov))
    return bad


def check_hidden_exterior(osm) -> dict:
    """An exterior surface lying on a surface of another space = missing adjacency."""
    surfs = [(s.nameString(), s.space().get().nameString(), s.outsideBoundaryCondition(), _world(s)) for s in osm.getSurfaces()]
    bad = [{"surface": a, "against": b, "overlap_m2": round(ov, 3)} for a, b, ov in hidden_exteriors(surfs)]
    return {"id": "G4", "name": "Hidden exterior", "verdict": "FAIL" if bad else "PASS",
            "criterion": "no Outdoors/Ground surface against another space", "items": bad[:50], "n_bad": len(bad)}


def check_floor_balance(osm) -> dict:
    floors: dict[float, float] = {}
    inner_floor: dict[float, float] = {}
    inner_ceiling: dict[float, float] = {}
    for s in osm.getSurfaces():
        pts = _world(s)
        z = round(sum(p[2] for p in pts) / len(pts), 2)
        if s.surfaceType() == "Floor":
            floors[z] = floors.get(z, 0.0) + s.grossArea()
            if s.outsideBoundaryCondition() == "Surface":
                inner_floor[z] = inner_floor.get(z, 0.0) + s.grossArea()
        elif s.surfaceType() == "RoofCeiling" and s.outsideBoundaryCondition() == "Surface":
            inner_ceiling[z] = inner_ceiling.get(z, 0.0) + s.grossArea()
    bad = []
    for z in sorted(set(inner_floor) | set(inner_ceiling)):
        a, b = inner_floor.get(z, 0.0), inner_ceiling.get(z, 0.0)
        if abs(a - b) > 0.01:
            bad.append({"z": z, "interior_floors": round(a, 3), "interior_ceilings": round(b, 3)})
    return {"id": "G5", "name": "Floor balance", "verdict": "FAIL" if bad else "PASS",
            "criterion": "at every height, interior floors = interior ceilings",
            "floor_area_by_z": {str(z): round(a, 2) for z, a in sorted(floors.items())}, "items": bad}


def near_vertices(points, tol: float = NEAR_VERTEX) -> list[tuple]:
    """The rule of G6 on the vertices of one space: (a, b, distance) of the pairs closer than `tol`."""
    pts = sorted({tuple(round(c, 6) for c in p) for p in points})
    bad = []
    for i, p in enumerate(pts):
        for q in pts[i + 1:]:
            if q[0] - p[0] > tol:
                break
            d = math.dist(p, q)
            if 0 < d < tol:
                bad.append((p, q, d))
    return bad


def is_small(area: float, width: float) -> bool:
    """The rule of G7."""
    return area < SMALL_AREA or width < SMALL_WIDTH


def check_near_vertices(osm, tol: float = NEAR_VERTEX) -> dict:
    bad = [{"space": sp.nameString(), "a": [round(c, 4) for c in p], "b": [round(c, 4) for c in q], "mm": round(d * 1000, 2)}
           for sp in osm.getSpaces() for p, q, d in near_vertices([p for s in sp.surfaces() for p in _world(s)], tol)]
    return {"id": "G6", "name": "Near vertices", "verdict": "FAIL" if bad else "PASS",
            "criterion": f"no two distinct vertices of a space closer than {tol * 1000:.0f} mm",
            "items": bad[:50], "n_bad": len(bad)}


def check_small(osm, declared: list | None = None) -> dict:
    """G7. ``declared`` (``audit.declared_small``: [{surfaces: [names], why}]): small surfaces the modeller accepts with
    a reason; listed, not counted."""
    why = {n: d.get("why", "modeller") for d in declared or [] for n in d.get("surfaces", [])}
    items, ok = [], []
    for s in osm.getSurfaces():
        poly = _plane_poly(_world(s))[0]
        w = _width(poly)
        if is_small(s.grossArea(), w):
            it = {"surface": s.nameString(), "type": s.surfaceType(), "bc": s.outsideBoundaryCondition(),
                  "area_m2": round(s.grossArea(), 3), "width_m": round(w, 3)}
            (ok if it["surface"] in why else items).append({**it, **({"why": why[it["surface"]]} if it["surface"] in why else {})})
    return {"id": "G7", "name": "Small surfaces", "verdict": "WARN" if items else "PASS",
            "criterion": f"none < {SMALL_AREA} m2 or narrower than {SMALL_WIDTH} m (listed, declared)",
            "items": items, **({"declared": ok} if ok else {})}


def _orientation(normal, north: float) -> str:
    """Compass sector of an outward normal; the model's y axis points `north` degrees clockwise of north."""
    az = (math.degrees(math.atan2(normal[0], normal[1])) + north) % 360
    return ["N", "E", "S", "W"][int(((az + 45) % 360) // 90)]


def check_openings(osm) -> dict:
    from bim2osm.ifc_openings import upper_left_first

    bad = []
    north = osm.getBuilding().northAxis()
    walls: dict[str, list[float]] = {}
    for s in osm.getSurfaces():
        if s.surfaceType() == "Wall" and s.outsideBoundaryCondition() == "Outdoors":
            o = _orientation(_normal(_world(s)), north)
            w = walls.setdefault(o, [0.0, 0.0])
            w[0] += s.grossArea()
    for sub in osm.getSubSurfaces():
        parent = sub.surface()
        if not parent.is_initialized():
            bad.append({"opening": sub.nameString(), "why": "no parent wall"})
            continue
        parent = parent.get()
        pp, sp = _world(parent), _world(sub)
        n = _normal(pp)
        d0 = sum(a * b for a, b in zip(n, pp[0], strict=True))
        if max(abs(sum(a * b for a, b in zip(n, q, strict=True)) - d0) for q in sp) > 1e-3:
            bad.append({"opening": sub.nameString(), "why": "not coplanar with its wall"})
            continue
        if sum(a * b for a, b in zip(n, _normal(sp), strict=True)) < 0.999:
            bad.append({"opening": sub.nameString(), "why": "faces the other way than its wall"})
        if abs(n[2]) < 0.1 and sum(a * b for a, b in zip(n, _normal(sp), strict=True)) > 0 and \
                max(abs(a - b) for a, b in zip(sp[0], upper_left_first(sp, n)[0], strict=True)) > 1e-4:
            bad.append({"opening": sub.nameString(), "why": "vertex order: EnergyPlus reads UpperLeftCorner; shading of "
                                                            "this window is computed wrong (first vertex not the "
                                                            "upper-left corner seen from outside)"})
        poly_p, k, _ = _plane_poly(pp)
        keep = [i for i in range(3) if i != k]
        poly_s = Polygon([(q[keep[0]], q[keep[1]]) for q in sp])
        if not poly_p.buffer(-0.01).contains(poly_s):  # doors too: on the edge of its wall EnergyPlus may drop it
            bad.append({"opening": sub.nameString(), "why": "not inside its wall (10 mm from every edge, the floor line included)"})
        if sub.subSurfaceType() in ("FixedWindow", "OperableWindow", "GlassDoor"):  # glazing, glass doors included
            walls[_orientation(n, north)][1] += sub.grossArea()
        for other in parent.subSurfaces():
            if other.handle() != sub.handle() and other.nameString() > sub.nameString():
                q = Polygon([(v[keep[0]], v[keep[1]]) for v in _world(other)])
                if poly_s.intersection(q).area > 1e-4:
                    bad.append({"opening": sub.nameString(), "why": f"overlaps {other.nameString()}"})
    wwr = {o: {"wall_m2": round(a, 1), "window_m2": round(g, 1), "wwr": round(g / a, 3) if a else None}
           for o, (a, g) in sorted(walls.items())}
    return {"id": "G8", "name": "Openings", "verdict": "FAIL" if bad else "PASS",
            "criterion": "coplanar, inside the wall, facing out, no overlap, a wall opening counterclockwise from its upper-left corner",
            "openings": len(osm.getSubSurfaces()),
            "wwr_by_orientation": wwr, "items": bad[:50], "n_bad": len(bad)}


NOT_MEASURED = "not measured: the audit ran without its project"


def measure_coverage(project, osm_path: Path) -> dict | str:
    """G9/G10 input: ``envelope_check.run`` on the audited OSM when the project reads openings or shading from an IFC;
    the reason for "n/a" (a string) when it reads nothing from an IFC. A project that should be measured but cannot be
    (IFC file not found, no registration, the check fails) gives {"error": reason}: G9 and G10 then warn, the audit
    goes on."""
    from bim2osm import envelope_check

    if not (project.cfg.get("ifc_openings") or project.cfg.get("ifc_shading")):
        return "the project reads no openings or shading from an IFC (no ifc_openings / ifc_shading)"
    try:
        files = envelope_check.sources(project)
    except (KeyError, OSError, ValueError) as e:
        return {"error": f"no IFC registration for the project ({type(e).__name__}: {e})"}
    missing = [p.name for p in files if not p.is_file()]
    if missing:
        return {"error": f"IFC file not found: {', '.join(missing)}"}
    try:
        return envelope_check.run(project, osm_path)
    except Exception as e:  # noqa: BLE001 - a coverage check that fails never stops the audit
        return {"error": f"envelope-check failed: {type(e).__name__}: {e}"}


def _not_measured(base: dict, cov) -> dict | None:
    if isinstance(cov, str):
        return {**base, "verdict": "n/a", "reason": cov, "items": []}
    if "error" in cov:
        return {**base, "verdict": "WARN", "reason": cov["error"], "items": []}
    return None


def check_opening_coverage(cov) -> dict:
    """G9 from the result of ``envelope_check.run`` (its ``rows``), or n/a with the reason."""
    base = {"id": "G9", "name": "Openings coverage",
            "criterion": f"every IFC opening on the envelope covered >= {COVERED:.0%} by subsurfaces, and >= "
                         f"{COVERED:.0%} of the IFC opening area of each orientation (WARN)"}
    if (out := _not_measured(base, cov)) is not None:
        return out
    rows = cov["rows"]["openings"]
    by_orient: dict[str, list[float]] = {}
    for r in rows:
        a = by_orient.setdefault(r["orient"], [0.0, 0.0])
        a[0] += r["ifc_area_m2"]
        a[1] += r["model_area_m2"]
    orient = {o: {"ifc_m2": round(i, 2), "model_m2": round(m, 2), "covered": round(m / i, 3) if i else 1.0}
              for o, (i, m) in sorted(by_orient.items())}
    below = [o for o, v in orient.items() if v["covered"] < COVERED]
    bad = [{"ifc_ids": r["ifc_ids"], "name": r["ifc_names"], "orientation": r["orient"], "status": r["status"],
            "covered": r["covered"]} for r in rows if r["status"] != "ok"]
    excluded = [{"ifc_ids": r["ifc_id"], "ifc_guid": r["ifc_guid"], "name": r["name"], "why": r["why"]}
                for r in cov["rows"].get("excluded", [])]  # left out by the modeller (ifc_openings.exclude_*): not a problem
    unglazed = cov.get("openings", {}).get("curtain_walls_without_glass") or []  # glazing the inventory cannot see
    return {**base, "verdict": "WARN" if bad or below or unglazed else "PASS", "openings": len(rows),
            "curtain_walls_without_glass": unglazed,
            "by_status": {k: sum(r["status"] == k for r in rows) for k in ("ok", "partial", "missing")},
            "coverage_by_orientation": orient, "orientations_below": below, "items": bad, "n_bad": len(bad),
            "excluded": excluded}


def check_shading_coverage(cov, inside: set | None = None, by_hand: set | None = None) -> dict:
    """G10 from the result of ``envelope_check.run`` (its ``rows``), or n/a with the reason. ``inside``: IFC ids the
    compile dropped whole because they lie within the spaces or under the ground (``building_shading.clipped``):
    not a shade (2026-12-19). ``by_hand``: IFC ids whose shades the modeller removed in the delivered OSM
    (``bim2osm handedits``): uncovered for that reason, declined by the modeller."""
    base = {"id": "G10", "name": "Shading coverage",
            "criterion": "every shading candidate of the IFC covered by shading surfaces (WARN)"}
    if (out := _not_measured(base, cov)) is not None:
        return out
    rows = [{**r, "status": "not a shade", "why": "not a shade: the whole element lies within the spaces of the model "
                                                  "or under the ground (dropped by the compile)"}
            if str(r.get("ifc_id")) in {str(i) for i in inside or ()} and r["status"] in ("missing", "partial") else r
            for r in cov["rows"]["shading"]]
    rows = [{**r, "status": "declined by the modeller", "why": "removed by the modeller by hand (bim2osm handedits)"}
            if str(r.get("ifc_id")) in {str(i) for i in by_hand or ()} and r["status"] in ("missing", "partial") else r
            for r in rows]
    bad = [{"ifc_id": r["ifc_id"], "name": r["name"], "class": r["cls"], "status": r["status"],
            "covered": r["covered_share"]} for r in rows
           if r["status"] not in ("covered", "not a shade", "declined by the modeller")]
    out = {**base, "verdict": "WARN" if bad else "PASS", "candidates": len(rows),
           "by_status": {k: sum(r["status"] == k for r in rows) for k in ("covered", "partial", "missing")},
           "items": bad, "n_bad": len(bad)}
    skip = [{"ifc_id": r["ifc_id"], "name": r["name"], "class": r["cls"], "why": r.get("why", "")}
            for r in rows if r["status"] == "not a shade"]  # discarded by the F2.3 proposal with a reason
    no = [{"ifc_id": r["ifc_id"], "name": r["name"], "class": r["cls"], "why": r.get("why", "")}
          for r in rows if r["status"] == "declined by the modeller"]  # left out by the modeller's answer
    return {**out, **({"not_a_shade": skip} if skip else {}), **({"declined": no} if no else {})}


def coplanar_overlaps(items: list[tuple], angle: float = COPLANAR_ANGLE, dist: float = COPLANAR_DIST,
                      min_area: float = COPLANAR_AREA) -> list[tuple]:
    """The rule of G11 on plain planar items [(key, points, keys it is not compared with)]: (key, key, overlap m2) of
    every pair in one plane whose polygons overlap by more than `min_area` (see below). Planes are
    bucketed by their main axis and offset (0.5 m cells and their neighbours), so only neighbours are compared; the
    distance itself is checked on the points. An overlap counts when it is wider than `dist` (the polygons, each
    shrunk by `dist`/2, still overlap) and larger than `min_area`; surfaces touching along an edge within `dist` never
    count."""
    cos = math.cos(math.radians(angle))
    cell = 0.5  # coarse: far from the origin a tilt within `angle` moves the offset of nearly equal planes a lot
    planes, buckets = [], {}
    for key, pts, skip in items:
        a = np.asarray(pts, float)
        if len(a) < 3:
            continue
        n = np.asarray(_normal([tuple(p) for p in a]))
        d = float(n @ a.mean(axis=0))
        planes.append((key, a, set(skip), n, d, a.min(axis=0) - dist, a.max(axis=0) + dist))
        for k in range(3):  # under its main axis, and under a second one as large (a wall at 45 deg)
            if abs(n[k]) >= np.abs(n).max() - 0.05:
                buckets.setdefault((k, round(d * math.copysign(1.0, n[k]) / cell)), []).append(len(planes) - 1)
    found, seen = [], set()
    for i, (key, a, skip, n, d, lo, hi) in enumerate(planes):
        k = int(np.argmax(np.abs(n)))
        keep = [x for x in range(3) if x != k]
        poly = None
        for b in (-1, 0, 1):
            for j in buckets.get((k, round(d * math.copysign(1.0, n[k]) / cell) + b), []):
                key2, a2, skip2, n2, d2, lo2, hi2 = planes[j]
                if j == i or (min(i, j), max(i, j)) in seen or key2 in skip or key in skip2:
                    continue
                seen.add((min(i, j), max(i, j)))
                if (lo > hi2).any() or (lo2 > hi).any() or abs(n @ n2) < cos:
                    continue
                if np.abs(a2 @ n - d).max() > dist or np.abs(a @ n2 - d2).max() > dist:
                    continue
                if poly is None:
                    poly = Polygon(a[:, keep]).buffer(0)
                    thin = poly.buffer(-dist / 2)
                q = Polygon(a2[:, keep]).buffer(0)
                if thin.intersection(q.buffer(-dist / 2)).area <= 0:  # nothing wider than `dist`: an edge contact
                    continue
                ov = poly.intersection(q).area / abs(n[k])  # the true area of what overlaps, not its projection
                if ov > min_area:
                    found.append((key, key2, ov))
    return found


def _site(obj, t) -> list[tuple]:
    return [(v.x(), v.y(), v.z()) for v in (t * obj.vertices())]


def check_coplanar(osm) -> dict:
    """G11: surfaces in one plane that overlap (what SketchUp cannot draw)."""
    items, label = [], {}

    def add(obj, kind, t, skip):
        key = str(obj.handle())
        label[key] = (obj.nameString(), kind)
        items.append((key, _site(obj, t), {str(x.handle()) for x in skip}))

    for s in osm.getSurfaces():
        t = s.space().get().siteTransformation() if s.space().is_initialized() else None
        if t is not None:
            add(s, "Surface", t, [s.adjacentSurface().get()] if s.adjacentSurface().is_initialized() else [])
    for x in osm.getSubSurfaces():
        if not x.surface().is_initialized() or not x.surface().get().space().is_initialized():
            continue
        host = x.surface().get()
        skip = [host] + ([host.adjacentSurface().get()] if host.adjacentSurface().is_initialized() else []) + \
            ([x.adjacentSubSurface().get()] if x.adjacentSubSurface().is_initialized() else [])
        add(x, "SubSurface", host.space().get().siteTransformation(), skip)
    for g in osm.getShadingSurfaceGroups():
        t = g.siteTransformation()
        for s in g.shadingSurfaces():
            add(s, f"{g.shadingSurfaceType()}Shading", t, [])
    bad = [{"a": label[a][0], "a_kind": label[a][1], "b": label[b][0], "b_kind": label[b][1], "overlap_m2": round(ov, 4)}
           for a, b, ov in coplanar_overlaps(items)]
    bad.sort(key=lambda r: (r["a"], r["b"]))
    return {"id": "G11", "name": "Coplanar overlaps", "verdict": "FAIL" if bad else "PASS",
            "criterion": f"no two surfaces in one plane (<= {COPLANAR_DIST * 1000:.0f} mm, {COPLANAR_ANGLE:.0f} deg) "
                         f"overlapping by more than {COPLANAR_AREA} m2 (SketchUp cannot draw both)",
            "surfaces_compared": len(items), "items": bad[:50], "n_bad": len(bad)}


G1_NOT_RUN = "not run: no weather file (project.json -> epw)"


def g1_not_run(required: bool = True) -> dict:
    """The G1 row of an audit with no weather file: FAIL when the run is required (a model is approved only with
    G1 to G11), NOT RUN when a caller checks the geometry alone (``require_g1=False``)."""
    return {"id": "G1", "name": "EnergyPlus", "verdict": "FAIL" if required else "NOT RUN",
            "criterion": "0 severe, 0 fatal, 0 geometry warnings (DisplayExtraWarnings); every opening of the OSM simulated",
            "status": G1_NOT_RUN, "severe": 0, "warnings": 0, "fatal": 0, "geometry_warnings": [], "openings_lost": []}


def audit(osm, epw: Path | None, run_dir: Path, g1_days: int = 2, coverage: dict | str = NOT_MEASURED,
          declared_small: list | None = None, inside: set | None = None, by_hand: set | None = None,
          require_g1: bool = True) -> dict:
    """G1 to G11. `coverage`: what ``measure_coverage`` returned (G9, G10), or the reason they are n/a. With no
    weather file G1 cannot run: the audit is then not approved, unless `require_g1` is False (geometry only)."""
    checks = [check_energyplus(osm, epw, run_dir, g1_days) if epw is not None else g1_not_run(require_g1)]
    checks += [check_enclosure(osm), check_adjacency(osm), check_hidden_exterior(osm),
               check_floor_balance(osm), check_near_vertices(osm), check_small(osm, declared_small), check_openings(osm),
               check_opening_coverage(coverage), check_shading_coverage(coverage, inside, by_hand), check_coplanar(osm)]
    approved = all(c["verdict"] != "FAIL" for c in checks)
    return {"approved": approved, "spaces": len(osm.getSpaces()), "surfaces": len(osm.getSurfaces()),
            "checks": checks}


def explain_images(osm, details: list[dict], out: Path) -> None:
    """`audit --explain`: one location image per G1 row (work/B/g1-NN.png), set as `image` in each detail. Left: the
    storey in plan (floors in grey) with the surface in red; right: the surface in its own plane (a wall in
    elevation) with its vertices numbered and its subsurfaces, the named one in red."""
    from PIL import Image, ImageDraw, ImageFont

    by_name = {x.nameString(): x for x in osm.getSurfaces()}
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 13)
    except OSError:
        font = ImageFont.load_default()
    for k, d in enumerate(details, 1):
        srf = by_name.get(d["surface"])
        if srf is None:
            continue
        pts = _world(srf)
        zmin, zmax = min(p[2] for p in pts), max(p[2] for p in pts)
        floors = [Polygon([(x, y) for x, y, _ in _world(f)]) for f in osm.getSurfaces()
                  if f.surfaceType() == "Floor" and abs(min(p[2] for p in _world(f)) - zmin) < 0.6]
        if not floors:
            floors = [Polygon([(x, y) for x, y, _ in _world(f)]) for f in osm.getSurfaces() if f.surfaceType() == "Floor"]
        im = Image.new("RGB", (1220, 640), "white")
        dr = ImageDraw.Draw(im)
        dr.text((10, 8), f"G1-{k:02d} {d['code']} | {d['surface']} | {d['space']} | {d['what']}"[:150], fill="black", font=font)
        # plan
        xs = [c[0] for f in floors for c in f.exterior.coords] + [p[0] for p in pts]
        ys = [c[1] for f in floors for c in f.exterior.coords] + [p[1] for p in pts]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        s1 = 560 / max(x1 - x0, y1 - y0, 1e-6)

        def P(x, y, x0=x0, y0=y0, s1=s1):
            return 20 + (x - x0) * s1, 610 - (y - y0) * s1

        for f in floors:
            if f.is_valid and f.area > 0:
                dr.polygon([P(*c) for c in f.exterior.coords], fill="#eeeeee", outline="#aaaaaa")
        dr.line([P(p[0], p[1]) for p in pts + pts[:1]], fill="red", width=4)
        # own plane: u along the first edge (horizontal for a wall), v = normal x u
        import numpy as np

        o = np.array(pts[0])
        n = np.array(_normal(pts))
        u = np.array(pts[1]) - o
        if abs(n[2]) < 0.9:  # a wall: u horizontal, v up
            u = np.array([-n[1], n[0], 0.0])
        u = u / (np.linalg.norm(u) or 1)
        v = np.cross(n, u)
        loc = lambda p, o=o, u=u, v=v: (float(np.dot(np.array(p) - o, u)), float(np.dot(np.array(p) - o, v)))
        ring = [loc(p) for p in pts]
        subs = [(x.nameString(), [loc(p) for p in _world(x)]) for x in srf.subSurfaces()]
        us = [a for a, _ in ring] + [a for _, r in subs for a, _ in r]
        vs = [b for _, b in ring] + [b for _, r in subs for _, b in r]
        u0, v0 = min(us), min(vs)
        s2 = 540 / max(max(us) - u0, max(vs) - v0, 1e-6)

        def Q(a, b, u0=u0, v0=v0, s2=s2):
            return 640 + (a - u0) * s2, 600 - (b - v0) * s2

        dr.polygon([Q(*c) for c in ring], fill="#dde8f5", outline="black")
        for name, r in subs:
            hit = name.upper() == d.get("subsurface", "").upper()
            dr.polygon([Q(*c) for c in r], fill="#ff9a9a" if hit else "#ffffff", outline="red" if hit else "#555555")
        for i, c in enumerate(ring, 1):
            x, y = Q(*c)
            hit = d.get("vertex") == i
            r = 7 if hit else 4
            dr.ellipse([x - r, y - r, x + r, y + r], fill="red" if hit else "black")
            dr.text((x + 6, y - 14), str(i), fill="black", font=font)
        dr.text((640, 34), "the surface in its own plane" + (" (elevation)" if abs(n[2]) < 0.9 else " (plan)"),
                fill="#333333", font=font)
        dr.text((20, 34), f"storey at z {zmin:.2f}-{zmax:.2f} m, plan", fill="#333333", font=font)
        path = out / f"g1-{k:02d}.png"
        im.save(path)
        d["image"] = path.name


def detail(c: dict) -> str:
    """What the table of the audit shows beside a verdict: the count of items, the G1 run, or why a check is n/a."""
    if c["id"] == "G1" and c.get("status") == G1_NOT_RUN:
        return G1_NOT_RUN
    if c["id"] == "G1":
        lost = c.get("openings_lost") or []
        return f"{c['status']}, severe {c['severe']}, geometry warnings {len(c['geometry_warnings'])}" + (
            f", {len(lost)} opening(s) of the OSM not simulated by EnergyPlus: {', '.join(lost[:5])}" if lost else "")
    if c.get("reason"):
        return c["reason"]
    n = c.get("n_bad", len(c.get("items", [])))
    if c["id"] == "G7" and c.get("declared"):
        return f"{n}; {len(c['declared'])} declared by the modeller"
    if c["id"] == "G9":
        return f"{n} of {c['openings']} not ok" + (f"; below {COVERED:.0%}: {', '.join(c['orientations_below'])}"
                                                    if c["orientations_below"] else "") + \
            (f"; {len(c['excluded'])} excluded by the modeller" if c.get("excluded") else "") + \
            (f"; {len(c['curtain_walls_without_glass'])} curtain wall(s) with no panel read as glass"
             if c.get("curtain_walls_without_glass") else "")
    if c["id"] == "G10":
        return f"{n} of {c['candidates']} not covered" + \
            (f"; {len(c['not_a_shade'])} not a shade (with the reason)" if c.get("not_a_shade") else "") + \
            (f"; {len(c['declined'])} declined by the modeller" if c.get("declined") else "")
    return str(n)


def write(report: dict, out: Path) -> Path:
    (out / "audit.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    lines = [f"# Geometry audit: {'APPROVED' if report['approved'] else 'NOT APPROVED'}", "",
             f"{report['spaces']} spaces, {report['surfaces']} surfaces", "",
             "| Check | Criterion | Verdict | Detail |", "|---|---|---|---|"]
    for c in report["checks"]:
        lines.append(f"| {c['id']} {c['name']} | {c['criterion']} | **{c['verdict']}** | {detail(c)} |")
    wwr = next((c["wwr_by_orientation"] for c in report["checks"] if c["id"] == "G8"), None)
    if wwr:
        lines += ["", "## Window-to-wall ratio (exterior walls)", "", "| Orientation | Walls m2 | Windows m2 | WWR |",
                  "|---|---|---|---|"] + [f"| {o} | {v['wall_m2']} | {v['window_m2']} | {v['wwr']} |" for o, v in wwr.items()]
    cov = next((c["coverage_by_orientation"] for c in report["checks"] if c.get("coverage_by_orientation")), None)
    if cov:
        lines += ["", "## G9 IFC opening area covered by the model, by orientation", "",
                  "| Orientation | IFC openings m2 | Covered by subsurfaces m2 | Covered |", "|---|---|---|---|"] + [
            f"| {o} | {v['ifc_m2']} | {v['model_m2']} | {v['covered']:.1%} |" for o, v in cov.items()]
    for c in report["checks"]:
        if c.get("geometry_details"):  # G1 explained: one row per geometry warning
            lines += ["", "## G1 geometry warnings, one per row", "", "| Code | Surface | Space | What | Image |",
                      "|---|---|---|---|---|"] + [
                f"| {d['code']} | {d['surface']}{' / ' + d['subsurface'] if d['subsurface'] else ''} | {d['space']} | "
                f"{d['what']} | {d.get('image', '')} |" for d in c["geometry_details"]]
        items = c.get("items") or c.get("geometry_warnings") or []
        if items:
            lines += ["", f"## {c['id']} {c['name']}", ""] + [f"- {json.dumps(i, ensure_ascii=False)}" for i in items[:30]]
        if c.get("declared_warnings"):
            lines += ["", f"## {c['id']} declared warnings (expected, verified)", ""] + [
                f"- {w}" for w in c["declared_warnings"][:30]]
        if c.get("excluded"):
            lines += ["", f"## {c['id']} excluded by the modeller (not counted)", ""] + [
                f"- {json.dumps(i, ensure_ascii=False)}" for i in c["excluded"]]
        if c.get("declared"):
            lines += ["", f"## {c['id']} declared by the modeller (not counted)", ""] + [
                f"- {json.dumps(i, ensure_ascii=False)}" for i in c["declared"]]
    path = out / "audit.md"
    path.write_text("\n".join(lines) + "\n")
    return path
