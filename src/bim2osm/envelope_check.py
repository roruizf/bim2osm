"""Envelope check: every opening and every shading element of the IFC against the compiled OSM (2026-11-20).

An agent cannot verify facades by looking at pictures; it can measure. This module measures:

* **Inventory** of the IFC (and of the other IFCs the shading rules use) in the model frame, cached in
  ``~/.cache/bim2osm/ifc-inventory/<key>.pkl`` by IFC hash and frame (an IFC is read once; the geometry with a few
  threads).
* **Openings**: every window, door, glazed panel (glass material) and curtain-wall part that lies within ``tol`` m of
  the plane of an exterior surface of the OSM (wall or roof), or that is sloped glazing just above a flat roof
  (``roof_glazing``: a skylight on a curb), is projected on it; pieces closer than ``merge`` m join
  into one opening (a composite window counts as its whole area); each opening is compared with the OSM subsurfaces
  of that plane: ``ok`` (covered >= 90 %), ``partial``, ``missing``; OSM subsurfaces over no IFC opening are ``extra``.
  ``IsExternal`` is not required: an element on the envelope is an envelope element whatever its flag says.
* **Shading**: opaque exterior elements (slabs, roofs, members, railings, walls, coverings, proxies, curtain walls
  without glass) whose volume lies mostly outside the building and that stick out at least ``min_out`` m are
  candidates; each is ``covered`` when a shading surface of the OSM lies within its box, else ``missing``.
* **Sheets**: one elevation per orientation (IFC openings behind, OSM subsurfaces on top; missing in red, extra in
  orange) and one plan of the shading candidates.

The verdicts are numbers with an element id; the sheets are for the modeller to decide. Nothing is changed in the
model here.
"""

from __future__ import annotations

import csv
import hashlib
import itertools
import json
import math
import pickle
import re
from pathlib import Path

import numpy as np
from shapely.geometry import MultiPoint, Polygon
from shapely.ops import unary_union

from bim2osm.layout import Layout, schema_of
from bim2osm.stable_osm import by_name

GLASS = re.compile(r"(lasi|glass|glas\b|glazing|verre|vidrio|vetro)", re.IGNORECASE)
GLASS_NAME = re.compile(r"(glazed|glazing|glass|glas\b|lasi|verre|vidrio|vetro|\u73bb\u7483)", re.IGNORECASE)


def glass_of(materials: list[str], names: list[str]) -> str | None:
    """Why an element is glass: "material '<name>'" when one of its materials is glass; when no material has a name
    (a Revit export with every panel '<Unnamed>'), "name '<text>'" when its name, type or
    object type says glazed / glass; else None. A named material that is not glass is never overruled by the name."""
    m = next((m for m in materials if GLASS.search(m)), None)
    if m:
        return f"material '{m}'"
    if any(m.strip() and m.strip().lower() not in ("<unnamed>", "unnamed") for m in materials):
        return None
    n = next((n for n in names if n and GLASS_NAME.search(n)), None)
    return f"name '{n}'" if n else None
OPENING_CLASSES = ("IfcWindow", "IfcDoor", "IfcPlate")
SHADE_CLASSES = ("IfcSlab", "IfcRoof", "IfcMember", "IfcRailing", "IfcWall", "IfcCovering",
                 "IfcBuildingElementProxy", "IfcBeam", "IfcCurtainWall", "IfcGeographicElement", "IfcRamp", "IfcStair",
                 "IfcShadingDevice")  # canopies, brise-soleil, louvres declared as such (IFC4)


# ----------------------------------------------------------------------------------------------- inventory

def sources(project, all_ifc: bool = False) -> list[Path]:
    """The IFC files the inventory reads: the main IFC first, then the other IFCs of the shading rules. ``all_ifc``
    (the F2.3 proposal, ``bim2osm.prepare``): also every other IFC of ``inputs/ifc/`` of a format 1 project (e.g. a
    terrain model the rules do not use yet)."""
    from bim2osm.ifc_openings import registration

    cfg = project.cfg.get("ifc_openings") or project.cfg.get("ifc_shading") or {}
    source = registration(project, cfg)[3]
    more = {project.root / r["ifc"] for r in (project.cfg.get("ifc_shading") or {}).get("rules", []) if r.get("ifc")}
    lay = Layout(project.root, project.cfg.get("layout", 0))  # cfg is project.json
    if all_ifc and lay.v1 and (lay.inputs / "ifc").is_dir():
        more |= {p for p in (lay.inputs / "ifc").iterdir()
                 if p.suffix.lower() == ".ifc" and p.resolve() != Path(source).resolve()}  # .ifc or .IFC
    return [source] + sorted(more)


INVENTORY_FIELDS = 2  # 2: "assembly" (the aggregating IFC class, 2026-11-30); a cache of other fields is read again


def inventory(project, refresh: bool = False, cached_only: bool = False, threads: int | None = None,
              all_ifc: bool = False) -> list[dict] | None:
    """Elements of the IFC(s) with their mesh in the model frame (cached). ``cached_only``: what the cache holds, or
    None; the IFC is never read. ``threads``: geometry threads (default half the CPUs, at most 4); 1 = one element at a time.
    ``all_ifc``: the files of ``sources(project, all_ifc=True)``."""
    from bim2osm.ifc_openings import registration

    cfg = project.cfg.get("ifc_openings") or project.cfg.get("ifc_shading") or {}
    basis, origin, datum, _, _ = registration(project, cfg)
    srcs = sources(project, all_ifc)
    digest = hashlib.sha256()
    for p in srcs:
        digest.update(hashlib.sha256(p.read_bytes()).digest())
    digest.update(np.asarray(basis, float).tobytes() + np.asarray(origin, float).tobytes() + str(datum).encode())
    key = digest.hexdigest()[:20]  # same IFCs in the same frame: the project and its compile copy share the cache
    cache = Path.home() / ".cache" / "bim2osm" / "ifc-inventory" / f"{key}.pkl"
    if cache.exists() and not refresh:
        data = pickle.loads(cache.read_bytes())
        if data.get("key") == key and data.get("classes") == _classes() and \
                data.get("fields") == INVENTORY_FIELDS and \
                all("glass_from" in e for e in data["elements"][:1]):  # a cache read with other classes or rules is read again
            return _in_order(data["elements"])
    if cached_only:
        return None
    out = _in_order(read(srcs, basis, origin, datum, threads))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps({"key": key, "classes": _classes(), "fields": INVENTORY_FIELDS, "elements": out}))
    return out


def _in_schema(f, cls: str) -> bool:
    """Whether the IFC schema of ``f`` has the class (IfcShadingDevice is IFC4 only; by_type raises on IFC2X3)."""
    try:
        f.by_type(cls)
    except RuntimeError:
        return False
    return True


def _classes() -> list[str]:
    """The IFC classes an inventory reads: a cache written with another list (e.g. before IfcShadingDevice) is stale."""
    return sorted(set(OPENING_CLASSES + SHADE_CLASSES))


def _shapes(f, settings, wanted: list, threads: int):
    """(element, verts, faces) of every wanted element that has a usable geometry. Several threads go through
    ``ifcopenshell.geom.iterator`` (M15, 4 threads: an 80 MB office IFC from 5 min 43 s to 2 min 25 s, peak memory
    0.8 -> 1.9 GB; a housing IFC from 3 min 29 s to 1 min 26 s, 0.9 -> 2.3 GB); one thread through ``create_shape``
    one element at a time (as before). Both give the same meshes. Every element the iterator did not give (it could not
    start, or stopped early on an internal error) is then read one at a time too: the result is always the serial one."""
    import ifcopenshell.geom

    if threads > 1:
        it = ifcopenshell.geom.iterator(settings, f, threads, include=wanted)
        done = set()
        if it.initialize():
            while True:
                sh = it.get()
                done.add(sh.id)
                yield f.by_id(sh.id), sh.geometry.verts, sh.geometry.faces
                if not it.next():
                    break
        wanted = [el for el in wanted if el.id() not in done]
    for el in wanted:
        try:
            sh = ifcopenshell.geom.create_shape(settings, el)
        except Exception:  # noqa: BLE001, S112  # pragma: no cover - an element without usable geometry
            continue
        yield el, sh.geometry.verts, sh.geometry.faces


def read(srcs: list[Path], basis, origin, datum: float, threads: int | None = None) -> list[dict]:
    """Read the elements of the IFC files (world coordinates) into the model frame (see ``inventory``)."""
    import os

    import ifcopenshell
    import ifcopenshell.geom
    import ifcopenshell.util.element as ue

    threads = threads or max(1, min(4, (os.cpu_count() or 2) // 2))  # half the CPUs, at most 4 (memory)
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    out = []
    for src in srcs:
        f = ifcopenshell.open(src)
        parent = {}
        for cw in f.by_type("IfcCurtainWall"):
            for rel in cw.IsDecomposedBy or []:
                for o in rel.RelatedObjects:
                    parent[o.id()] = cw
        wanted = [e for c in sorted(set(OPENING_CLASSES + SHADE_CLASSES)) if _in_schema(f, c) for e in f.by_type(c)
                  if e.Representation and not e.is_a("IfcOpeningElement")]
        for el, verts, faces in _shapes(f, settings, wanted, threads):
            v = np.asarray(verts, float).reshape(-1, 3)
            if not len(v):
                continue
            xy = v[:, :2] @ basis - origin
            pts = np.column_stack([xy, v[:, 2] - datum])
            faces = np.asarray(faces, int).reshape(-1, 3)
            cw = parent.get(el.id())
            host = cw or el
            try:
                mats = [m.Name or "" for m in (ue.get_materials(el) or [])]
            except Exception:  # noqa: BLE001  # pragma: no cover
                mats = []
            psets = ue.get_psets(host)
            ext = any(p.get("IsExternal") is True for p in psets.values())
            storey = ue.get_container(host)
            t = ue.get_type(host)
            own = ue.get_type(el) if cw else t  # a panel's own type (the host curtain wall's type is not the panel's)
            glass = glass_of(mats, [el.Name or "", getattr(el, "ObjectType", None) or "", (own.Name if own else "") or ""])
            out.append({"id": el.id(), "guid": el.GlobalId, "cls": el.is_a(), "name": el.Name or "",
                        "type": (t.Name if t else "") or "", "parent": cw.Name if cw else "",
                        "parent_id": cw.id() if cw else None, "parent_guid": cw.GlobalId if cw else "", "storey": storey.Name if storey else "",
                        "external": ext, "materials": mats, "glass": glass is not None, "glass_from": glass or "",
                        "assembly": _assembly(el), "source": src.name, "pts": pts.astype(np.float32),
                        "faces": faces.astype(np.int32)})
    return out


def _assembly(el) -> str:
    """The IFC class of the element that aggregates `el` (IfcRelAggregates: a curtain wall, a roof of sloped glazing),
    or ''."""
    for rel in getattr(el, "Decomposes", None) or []:
        return rel.RelatingObject.is_a()
    return ""


def _in_order(elements: list[dict]) -> list[dict]:
    """The inventory file by file (the main IFC first), by element id: a cache keeps the order it was written in."""
    src = list(dict.fromkeys(e["source"] for e in elements))
    return sorted(elements, key=lambda e: (src.index(e["source"]), e["id"]))


# ----------------------------------------------------------------------------------------------- the envelope

def _ring(points) -> np.ndarray:
    return np.asarray(points, float)


def _newell(a: np.ndarray) -> np.ndarray:
    q = np.roll(a, -1, axis=0)
    n = np.array([((a[:, 1] - q[:, 1]) * (a[:, 2] + q[:, 2])).sum(), ((a[:, 2] - q[:, 2]) * (a[:, 0] + q[:, 0])).sum(),
                  ((a[:, 0] - q[:, 0]) * (a[:, 1] + q[:, 1])).sum()])
    return n / (np.linalg.norm(n) or 1.0)


def envelope(osm, north_deg: float, only: set[str] | None = None) -> list[dict]:
    """Exterior surfaces (Outdoors walls and roofs) as planes with a 2-D frame, and their subsurfaces. ``only``: the
    handles of the surfaces to take (default all)."""
    out = []
    for s in by_name(osm.getSurfaces()):
        if s.outsideBoundaryCondition() != "Outdoors" or s.surfaceType() not in ("Wall", "RoofCeiling"):
            continue
        if only is not None and str(s.handle()) not in only:
            continue
        t = s.space().get().transformation()
        a = _ring([(p.x(), p.y(), p.z()) for p in (t * s.vertices())])
        n = _newell(a)
        if abs(n[2]) > 0.9:  # horizontal (a roof)
            u, w = np.array([1.0, 0, 0]), np.array([0, 1.0, 0])
        else:
            u = np.array([-n[1], n[0], 0.0])
            u /= np.linalg.norm(u)
            w = np.array([0, 0, 1.0])
        o = a[0]
        if abs(n[2]) > 0.9:
            to2 = (lambda P, o=o, u=u, w=w: np.column_stack([(P - o) @ u, (P - o) @ w]))
        else:  # walls: along the facade from the first vertex, height absolute (storeys stack in an elevation)
            to2 = (lambda P, o=o, u=u: np.column_stack([(P - o) @ u, P[:, 2]]))
        poly = Polygon(to2(a)).buffer(0)
        subs = []
        for sub in by_name(s.subSurfaces()):
            b = _ring([(p.x(), p.y(), p.z()) for p in (t * sub.vertices())])
            subs.append({"name": sub.nameString(), "type": sub.subSurfaceType(), "poly": Polygon(to2(b)).buffer(0)})
        az = (math.degrees(math.atan2(n[0], n[1])) + north_deg) % 360  # true azimuth of the outward normal
        orient = "roof" if abs(n[2]) > 0.9 else "NESW"[int(((az + 45) % 360) // 90)]
        out.append({"obj": s, "name": s.nameString(), "kind": s.surfaceType(), "space": s.space().get().nameString(),
                    "story": s.space().get().buildingStory().get().nameString() if s.space().get().buildingStory().is_initialized() else "",
                    "n": n, "o": o, "u": u, "w": w, "to2": to2, "poly": poly, "subs": subs, "orient": orient,
                    "d": float(n @ o), "z0": float(a[:, 2].min()), "z1": float(a[:, 2].max()),
                    "lo": a.min(axis=0), "hi": a.max(axis=0)})
    return out


def _on_envelope(el: dict, env: list[dict], tol: float = 0.6) -> bool:
    """Whether the element lies on an exterior surface of the model (the test ``assign`` places openings with)."""
    P = el["pts"].astype(float)
    lo, hi = P.min(axis=0), P.max(axis=0)
    return any(not ((lo > s["hi"] + tol).any() or (hi < s["lo"] - tol).any()) and np.median(np.abs(P @ s["n"] - s["d"])) <= tol
               for s in env)


# Roof glazing above a flat roof: a sloped skylight of curtain-wall panels standing
# 0.21-0.65 m above its flat roof (curb 0.21 m, panels sloped 14 deg) lies on no exterior plane within `tol`.
SKYLIGHT_NZ = 0.5     # |normal z| of a glazed element sloped under 60 deg from the horizontal (a skylight, as in
                      # ASHRAE 90.1; steeper glazing, a lantern's upright sides, is vertical fenestration)
SKYLIGHT_CROSS = 0.01  # m: its lowest point at most this far below the roof (geometric noise; lower = it crosses)
SKYLIGHT_RISE = 0.7   # m: its lowest point at most this far above the roof (the measured curb, 0.21 m, and the whole
                      # measured skylight, top 0.65 m, fit; a glass canopy over a roof terrace, >= 2 m, does not)
PLANAR_DEG = 10.0     # a pane is planar: its faces within 10 deg of its plane carry >= PLANAR_SHARE of the area that
PLANAR_SHARE = 0.9    # is not an edge (faces within 10 deg of perpendicular: the thickness of the pane)
ASSEMBLIES = ("IfcCurtainWall", "IfcRoof")  # a glazed plate is fenestration when one of these aggregates it
ROOF_MIN_AREA = 0.05  # m2: the plan overlap with a roof that counts (``assign``'s `min_area`)


def _normal(el: dict) -> np.ndarray | None:
    """The normal of a planar element (a pane, a window), or None when it is not planar (a bent or curved panel):
    the area-weighted dominant direction of its face normals, which must carry ``PLANAR_SHARE`` of the area of the
    faces that are not edges within ``PLANAR_DEG``, and at least half the whole area."""
    P = el["pts"].astype(float)
    F = np.asarray(el["faces"], int).reshape(-1, 3)
    c = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    a = np.linalg.norm(c, axis=1)
    ok = a > 1e-12
    if not ok.any():
        return None
    n, a = c[ok] / a[ok, None], a[ok]
    d = np.linalg.eigh((n * a[:, None]).T @ n)[1][:, -1]
    cos = np.abs(n @ d)
    tol = math.radians(PLANAR_DEG)
    aligned, edge = a[cos >= math.cos(tol)].sum(), a[cos <= math.sin(tol)].sum()
    if aligned < PLANAR_SHARE * (a.sum() - edge) or aligned < 0.5 * a.sum():
        return None
    return d


def fenestration(el: dict) -> bool:
    """Evidence that a glazed element closes an opening: an IfcWindow, or a glazed IfcPlate a curtain wall or a roof
    aggregates (a curtain-wall panel, a panel of sloped glazing). A loose glass plate (a canopy, a glass floor, a
    balustrade) is not."""
    return el["cls"] == "IfcWindow" or (el["cls"] == "IfcPlate" and el["glass"] and
                                        bool(el.get("parent_guid") or el.get("assembly") in ASSEMBLIES))


def roof_glazing(el: dict, z_roof: float) -> bool:
    """Fenestration (``fenestration``) that is planar and sloped under 60 deg from the horizontal (``SKYLIGHT_NZ``),
    standing on a horizontal roof at `z_roof`: mostly above it (median point) and its lowest point at most
    ``SKYLIGHT_RISE`` m above it. Such glazing is projected vertically (its plan silhouette) on the roof as a Skylight:
    its area there is its own-plane area times cos(slope)."""
    if not fenestration(el):
        return False
    z = el["pts"][:, 2].astype(float)
    if not (float(np.median(z)) > z_roof and -SKYLIGHT_CROSS <= float(z.min()) - z_roof <= SKYLIGHT_RISE):
        return False  # a sloped panel crossing the roof plane (a sloped facade) is not on the roof
    n = _normal(el)
    return n is not None and abs(float(n[2])) >= SKYLIGHT_NZ


def plan_silhouette(el: dict) -> Polygon:
    """The element seen from above (its triangles projected on the horizontal plane)."""
    from bim2osm.prepare import union_of_triangles

    u = union_of_triangles([(el["pts"][:, :2], el["faces"])], 1e-6)
    return u.buffer(0.002).buffer(-0.002) if not u.is_empty else Polygon()


def _flat_roof(s: dict) -> float | None:
    """The elevation of a horizontal exterior roof (normal up within 0.999, flat within 1 cm), else None."""
    if s["kind"] != "RoofCeiling" or float(s["n"][2]) < 0.999 or s["z1"] - s["z0"] > 0.01:
        return None
    return (float(s["z0"]) + float(s["z1"])) / 2  # its own height (d / n_z extrapolates to x = y = 0)


def _roof_host(el: dict, env: list[dict], lo: np.ndarray, hi: np.ndarray, tol: float, min_area: float):
    """Roof glazing (``roof_glazing``) over the horizontal exterior roofs of `env`: (best index, its plan silhouette,
    hits [(index, overlap)]) on the closest qualifying roof below the element (highest elevation; then the largest
    plan overlap, at least `min_area`), hits being the roofs at that elevation; None when it is no roof glazing."""
    got = []
    for k, s in enumerate(env):
        z = _flat_roof(s)
        if z is None or (lo[:2] > s["hi"][:2] + tol).any() or (hi[:2] < s["lo"][:2] - tol).any() or not roof_glazing(el, z):
            continue
        sil = _silhouette(el, s)
        ov = sil.intersection(s["poly"].buffer(0.05)).area
        if ov >= min_area:
            got.append((z, ov, k, sil))
    if not got:
        return None
    top = max(z for z, *_ in got)
    level = [g for g in got if g[0] >= top - 0.01]
    _, _, b, sil = max(level, key=lambda g: g[1])
    return b, sil, [(k, ov) for _, ov, k, _ in level]


def _silhouette(el: dict, surf: dict) -> Polygon:
    from bim2osm.prepare import union_of_triangles

    u = union_of_triangles([(surf["to2"](el["pts"].astype(float)), el["faces"])], 1e-6)
    return u.buffer(0.002).buffer(-0.002) if not u.is_empty else Polygon()


# ----------------------------------------------------------------------------------------------- openings

def _candidate(e: dict) -> bool:
    return e["cls"] in ("IfcWindow", "IfcDoor") or (e["cls"] == "IfcPlate" and e["glass"])


def exclusion(cfg: dict):
    """The modeller's exclusion rule of ``ifc_openings``, for both methods: f(guids, names) -> the why, or None.
    ``exclude_guid`` ([{ifc_guid, why}]) takes any of the GUIDs (an element, its curtain wall, a panel);
    ``exclude_regex`` searches each name (an element, its curtain wall, a panel) on its own."""
    by_guid = {o["ifc_guid"]: o for o in (cfg or {}).get("exclude_guid", [])}
    regex = [re.compile(x, re.IGNORECASE) for x in (cfg or {}).get("exclude_regex", [])]

    def why(guids, names) -> str | None:
        g = next((g for g in guids if g in by_guid), None)
        if g:
            return f"exclude_guid: {by_guid[g].get('why', 'modeller')}"
        x = next((x for x in regex for n in names if n and x.search(n)), None)
        return f"exclude_regex: {x.pattern}" if x else None
    return why


def excluded(cfg: dict, elements: list[dict]) -> tuple[list[dict], list[dict]]:
    """The elements the modeller left out of the openings, by ``ifc_openings.exclude_guid`` ([{ifc_guid, why}]: an
    element, or every panel of a curtain wall by the curtain wall's GUID) and ``exclude_regex`` (on the name and the
    curtain wall's name, each on its own). Returns (the other elements, rows of openings-source with status
    "excluded": one per ``exclude_guid`` entry, one per window, door or glazed panel an ``exclude_regex`` takes).
    Placement and audit G9 use the same rule, so an excluded element is never placed and never counted as missing.
    With ``method: "rules"`` a curtain wall is one opening: excluding one of its panels excludes all of them, as
    ``ifc_openings.apply`` does."""
    from bim2osm.ifc_openings import method

    cfg = cfg or {}
    by_guid = {o["ifc_guid"]: {"why": f"exclude_guid: {o.get('why', 'modeller')}"} for o in cfg.get("exclude_guid", [])}
    rule = exclusion({"exclude_regex": cfg.get("exclude_regex", [])})
    whole = method(cfg) == "rules"
    for e in elements if whole else []:  # rules method: a panel taken by GUID or name takes its whole curtain wall
        pg = e.get("parent_guid")
        if pg and pg not in by_guid and (w := by_guid.get(e["guid"], {}).get("why") or rule([], [e["name"]])):
            by_guid[pg] = {"why": f"{w} (a panel of this curtain wall; the rules method places it whole)", "panel": True}
    kept, hit, rows = [], {}, []
    for e in elements:
        pg = e.get("parent_guid")
        guid = pg if whole and pg in by_guid else e["guid"] if e["guid"] in by_guid else pg if pg in by_guid else None
        if guid:
            hit.setdefault(guid, []).append(e)
            continue
        why = rule([], [e["name"], e["parent"]])
        if why is None:
            kept.append(e)
        elif _candidate(e):
            rows.append({"ifc_id": e["id"], "ifc_guid": e["guid"], "name": e["parent"] or e["name"], "host": "",
                         "subsurface_type": "", "status": "excluded", "why": why})
    for guid, o in by_guid.items():
        els = [e for e in hit.get(guid, []) if _candidate(e)] or hit.get(guid, [])
        if not els and whole and any(e["guid"] == guid for es in hit.values() for e in es):
            continue  # a panel GUID: its curtain wall has the row
        rows.append({"ifc_id": " ".join(str(e["id"]) for e in els), "ifc_guid": guid,
                     "name": (els[0]["parent"] if els[0].get("parent_guid") == guid else els[0]["name"]) if els else "",
                     "host": "", "subsurface_type": "", "status": "excluded",
                     "why": o["why"] + ("" if els else " (GUID not in the IFC inventory)")})
    return kept, rows


def openings(elements: list[dict], env: list[dict], tol: float = 0.6, merge: float = 0.10, min_side: float = 0.25) -> dict:
    """IFC openings on the envelope vs the OSM subsurfaces (see the module docstring)."""
    per_surface, unplaced = assign(elements, env, tol, min_side)
    return _compare(per_surface, unplaced, env, merge)


COPLANAR_COS = math.cos(math.radians(0.1))


def _coplanar(a: dict, b: dict, gap: float = 0.01) -> bool:
    """One plane: normals within 0.1 deg and planes at most `gap` m apart (stacked storey walls share the snapped facade
    line exactly; a parallel wall a few centimetres behind, or a wall turned 1 deg, is another plane). Within 0.1 deg
    the frames of the two surfaces differ by a translation (``_shift``) to under 2 mm over 1 m."""
    return float(a["n"] @ b["n"]) >= COPLANAR_COS and abs(a["d"] - b["d"]) <= gap


def _shift(a: dict, b: dict) -> tuple[float, float]:
    """Offset of the 2-D frame of coplanar surface `a` in the frame of `b` (walls: along the facade; z is absolute)."""
    d = a["o"] - b["o"]
    return (float(d @ b["u"]), 0.0) if a["kind"] == "Wall" else (float(d @ b["u"]), float(d @ b["w"]))


def _ifc_rooms(project) -> list[dict]:
    from bim2osm.layout import plans_of

    if getattr(project, "work", None) is None:
        return []
    f = plans_of(project.work) / "ifcplan" / "spaces.json"
    return [{**x, "poly": Polygon(x["polygon"]).buffer(0)} for x in json.loads(f.read_text())
            if x.get("polygon") and x.get("kind") in ("room", "vertical")] if f.exists() else []


def where_instead(el: dict, rooms: list[dict], datum: float) -> str:
    """For an exterior IFC opening no exterior surface holds: the IFC rooms on its sides, in words for the modeller
    (phase 5 page, 2026-12-18): what the plans call them, so the modeller can tell an interior door from a lost one.
    `rooms`: the IFC rooms of phase 2 (``ifcplan/spaces.json``: plan polygon in the model frame, ``z_min`` in IFC
    height); `datum`: the IFC height of the model's z 0."""
    from shapely.geometry import MultiPoint

    P = el["pts"].astype(float)
    lo, hi = P.min(axis=0), P.max(axis=0)
    flat = hi[2] - lo[2] < 0.35 and min(hi[0] - lo[0], hi[1] - lo[1]) > 0.5
    foot = MultiPoint([tuple(p) for p in P[:, :2]]).convex_hull
    near: dict[str, float] = {}  # a wall's rooms stand on its storey; a floor hatch's are above and below it
    for r in rooms:
        z = float(r.get("z_min") or 0) - datum
        if not (lo[2] - (5.0 if flat else 3.0) <= z <= (hi[2] if flat else lo[2]) + 0.3):
            continue
        d = r["poly"].distance(foot)
        if d <= 1.0:  # a wall or slab thickness away
            label = f"{str(r.get('long_name') or '').lower() or r['name']} {r['name']}".strip()
            near[label] = min(d, near.get(label, d))
    near = sorted(near, key=near.get)
    what = "a hatch in a floor" if flat else "a door or window in a wall"
    if len(near) >= 2:
        return f"{what} between {' and '.join(near[:2])} (IFC rooms): inside the building"
    if near:
        return f"{what} of {near[0]} (IFC room); the other side is no room of the IFC"
    return f"{what}; no IFC room on either side"


def assign(elements: list[dict], env: list[dict], tol: float = 0.6, min_side: float = 0.25,
           min_area: float = 0.05) -> tuple[dict, list]:
    """Every window, door and glazed panel of the main IFC on the exterior surface whose plane it lies on (within
    `tol` m) and that its silhouette overlaps most: {surface index: [(element, silhouette)]}, unplaced. Sloped glazing
    standing just above a horizontal roof (``roof_glazing``: a window or a panel of a curtain wall or a roof, planar,
    under 60 deg, lowest point at most 0.7 m above) goes on the closest such roof below it, by its plan silhouette (a
    skylight on a curb), and is not matched to planes. A window or
    glazed panel whose silhouette also lies on other surfaces of the same plane (``_coplanar``: the walls of two
    storeys) goes on each of them where its part is at least `min_side` m wide and high (a piece that can be laid):
    the silhouette is cut by the surfaces in one frame, each part less what the surfaces before it took, so the
    pieces never overlap and never add up to more than the element; a few centimetres over a neighbouring wall are
    not a piece. A door stays on the surface it overlaps most."""
    from shapely.affinity import translate

    if not elements:
        return {}, []
    cand = [e for e in elements if e["source"] == elements[0]["source"] and
            (e["cls"] in ("IfcWindow", "IfcDoor") or (e["cls"] == "IfcPlate" and e["glass"]))]
    per_surface: dict[int, list] = {}
    unplaced = []
    for el in cand:
        P = el["pts"].astype(float)
        lo, hi = P.min(axis=0), P.max(axis=0)
        best, best_area, hits = None, 0.0, []
        roof = _roof_host(el, env, lo, hi, tol, min_area)  # sloped glazing on a curb: the roof below, no plane test
        for k, s in enumerate(env if roof is None else []):
            if (lo > s["hi"] + tol).any() or (hi < s["lo"] - tol).any():
                continue
            dist = np.abs(P @ s["n"] - s["d"])
            if np.median(dist) > tol:
                continue
            sil = _silhouette(el, s)
            ov = sil.intersection(s["poly"].buffer(0.05)).area
            hits.append((k, ov))
            if ov > best_area:
                best, best_area = (k, sil), ov
        if roof is not None:
            best, hits = roof[:2], roof[2]
            best_area = dict(hits)[roof[0]]
        if best is None or best_area < min_area:
            unplaced.append(el)
            continue
        b, sil = best
        others = [] if el["cls"] == "IfcDoor" else [k for k, _ in hits if k != b and _coplanar(env[k], env[b])]
        taken = sil.intersection(env[b]["poly"]).buffer(0)
        pieces = {b: taken}
        for k in others:  # in the frame of the best surface: what the surface holds, less what is already taken
            dx, dy = _shift(env[k], env[b])
            q = sil.intersection(translate(env[k]["poly"], dx, dy)).difference(taken).buffer(0)
            if q.is_empty or q.area < min_area:
                continue
            x0, y0, x1, y1 = q.bounds
            if min(x1 - x0, y1 - y0) < min_side:
                continue
            taken = taken.union(q)
            pieces[k] = translate(q, -dx, -dy)
        if len(pieces) == 1:
            per_surface.setdefault(b, []).append((el, sil))  # one surface: the whole silhouette, as before
            continue
        for k in sorted(pieces):
            per_surface.setdefault(k, []).append((el, pieces[k]))
    return per_surface, unplaced


def _compare(per_surface: dict, unplaced: list, env: list[dict], merge: float) -> dict:
    rows = []
    for k, items in per_surface.items():
        s = env[k]
        groups = unary_union([g.buffer(merge / 2, join_style=2) for _, g in items]).buffer(-merge / 2, join_style=2)
        model = unary_union([x["poly"] for x in s["subs"]]) if s["subs"] else Polygon()
        for g in getattr(groups, "geoms", [groups]):
            if g.area < 0.05:
                continue
            members = [el for el, sil in items if sil.intersects(g)]
            cov = g.intersection(model).area / g.area if not model.is_empty else 0.0
            kinds = sorted({("glass door" if el["cls"] == "IfcDoor" and el["glass"] else
                             "door" if el["cls"] == "IfcDoor" else "window" if el["cls"] == "IfcWindow" else
                             "curtain wall" if el["parent"] else "glazed panel") for el in members})
            rows.append({"surface": s["name"], "space": s["space"], "story": s["story"], "orient": s["orient"],
                         "kind": "+".join(kinds), "ifc_ids": " ".join(str(el["id"]) for el in members),
                         "ifc_names": "; ".join(sorted({el["parent"] or el["name"].split(":")[0] for el in members}))[:120],
                         "flagged_external": all(el["external"] for el in members),
                         "ifc_area_m2": round(g.area, 3), "model_area_m2": round(g.intersection(model).area, 3),
                         "covered": round(cov, 3), "status": "ok" if cov >= 0.9 else "partial" if cov > 0.1 else "missing",
                         "_poly": g, "_k": k})
    extra = []
    for k, s in enumerate(env):
        ifc = unary_union([r["_poly"] for r in rows if r["_k"] == k]) if any(r["_k"] == k for r in rows) else Polygon()
        for x in s["subs"]:
            share = x["poly"].intersection(ifc).area / x["poly"].area if x["poly"].area else 1.0
            if share < 0.5:
                extra.append({"surface": s["name"], "space": s["space"], "story": s["story"], "orient": s["orient"],
                              "subsurface": x["name"], "type": x["type"], "area_m2": round(x["poly"].area, 3),
                              "over_ifc_share": round(share, 3), "_poly": x["poly"], "_k": k})
    return {"rows": rows, "extra": extra, "unplaced": [{"id": e["id"], "cls": e["cls"], "name": e["name"],
                                                        "storey": e["storey"], "external": e["external"]}
                                                       for e in unplaced if e["external"]]}


# ----------------------------------------------------------------------------------------------- shading

def _shading_boxes(osm) -> list[tuple]:
    out = []
    for g in osm.getShadingSurfaceGroups():
        t = g.transformation()
        for s in g.shadingSurfaces():
            P = np.array([[p.x(), p.y(), p.z()] for p in (t * s.vertices())])
            lo, hi = P.min(axis=0), P.max(axis=0)
            flat = hi[2] - lo[2] < 0.05
            proj = None
            if not flat and min(hi[0] - lo[0], hi[1] - lo[1]) < 0.05:  # upright in x = c or y = c
                proj = (Polygon(P[:, [1, 2]]).buffer(0), Polygon(P[:, [0, 2]]).buffer(0))
            plan = Polygon(P[:, :2]).buffer(0) if proj is None else Polygon()  # flat or sloped (a pitched roof face)
            out.append((lo, hi, g.shadingSurfaceType(), s.nameString(), plan, flat, proj, (lo + hi) / 2))
    return out


def shading(elements: list[dict], osm, min_out: float = 0.3) -> list[dict]:
    """Opaque exterior elements outside the building volume vs the OSM shading surfaces."""
    from bim2osm.ifc_openings import _space_prisms

    prisms = _space_prisms(osm)
    foot = unary_union([fp for fp, _, _ in prisms])
    foot_b = foot.buffer(0.05)

    ztop = max(z1 for _, _, z1 in prisms)
    shades = _shading_boxes(osm)
    by_group: dict = {}
    for el in elements:  # members of one curtain wall (slats) are one candidate
        if el["cls"] not in SHADE_CLASSES and not (el["cls"] == "IfcPlate" and not el["glass"]):
            continue
        if el["cls"] == "IfcPlate" and el["glass"]:
            continue
        key = (el["source"], el["parent_id"] or el["id"])
        by_group.setdefault(key, []).append(el)
    rows = []
    for (src, _), els in by_group.items():
        if any(e["glass"] for e in els) and not any(e["cls"] in ("IfcSlab", "IfcRoof") for e in els):
            continue
        P = np.vstack([e["pts"] for e in els]).astype(float)
        lo, hi = P.min(axis=0), P.max(axis=0)
        if hi[2] < 0.05:  # at or below the ground
            continue
        plan = MultiPoint([tuple(p) for p in P[:, :2]]).convex_hull
        if plan.area < 1e-6:
            plan = plan.buffer(0.02)
        outside = plan.difference(foot_b)
        is_site = src != elements[0]["source"]
        label = " ".join(e["name"] + " " + e["type"] for e in els)
        lo = np.maximum(lo, [-1e9, -1e9, 0.0])  # what lies below the ground is never a shade (clipped on purpose)
        P = P[P[:, 2] >= -0.01] if (P[:, 2] >= -0.01).sum() >= 3 else P
        if is_site and (re.search(r"(toposolid|sub-division|topography|terrain)", label, re.IGNORECASE) or hi[2] < 1.5):
            continue  # the ground itself, or street furniture lower than 1.5 m: no shade on the building
        if not is_site and hi[2] < 1.2 and lo[2] < 0.1:
            continue  # railings, kerbs and upstands at the ground
        above_roof = lo[2] >= ztop - 0.05
        if not is_site and outside.area < 0.05 and not above_roof:
            continue  # inside the building plan (an interior or embedded element)
        hull = MultiPoint([tuple(p) for p in P[:, :2]]).convex_hull
        stick = foot.hausdorff_distance(hull) if hull.area > 0 else 0.0  # how far it reaches out of the plan
        stick = min(stick, max((foot.distance(MultiPoint([tuple(p)])) for p in np.asarray(hull.exterior.coords)
                                if hull.geom_type == "Polygon"), default=stick))
        if not is_site and stick < min_out and not above_roof:
            continue  # flush with the facade (a cladding, the wall itself)
        e0 = els[0]
        share, covered, _ = _coverage(els, plan, lo, hi, is_site, shades, foot, label)
        rows.append({"ifc_id": e0["parent_id"] or e0["id"], "cls": "IfcCurtainWall" if e0["parent_id"] else e0["cls"],
                     "name": (e0["parent"] or e0["name"])[:60], "storey": e0["storey"], "source": src,
                     "site": is_site, "external": any(e["external"] for e in els), "parts": len(els),
                     "size_m": [round(float(x), 2) for x in hi - lo], "z_m": [round(float(lo[2]), 2), round(float(hi[2]), 2)],
                     "sticks_out_m": round(float(stick), 2), "shading_surfaces": len(covered),
                     "covered_share": round(share, 3),
                     "status": "covered" if share >= 0.8 else "partial" if share > 0.1 else "missing",
                     "_plan": plan, "_box": (lo, hi)})
    return rows


def _plane_cut(prisms, ax: int, c: float, ground: float = 0.0, sunken: list[tuple] | None = None):
    """What ``ifc_openings.clip_to_spaces`` removes from an upright shade in the plane x = c (ax 0) or y = c (ax 1), in
    its (along, z) frame: the spaces grown by its gap, crossed by the plane, and what lies below the ground except in
    front of a sunken opening (``ifc_openings.ground_cut``)."""
    from shapely.geometry import LineString
    from shapely.geometry import box as sbox

    from bim2osm.ifc_openings import ground_cut

    line = LineString([(c, -1e6), (c, 1e6)]) if ax == 0 else LineString([(-1e6, c), (1e6, c)])
    cut = [ground_cut(line, ground, sunken, ax)]
    for fp, z0, z1 in prisms:
        seg = fp.intersection(line)
        for g in getattr(seg, "geoms", [seg]):
            if g.length > 1e-6:
                us = [p[1 - ax] for p in g.coords]
                cut.append(sbox(min(us), z0, max(us), z1))
    return unary_union(cut)


def _coverage(els, plan, lo, hi, is_site: bool, shades: list[tuple], foot, label: str,
              prisms: list[tuple] | None = None, sunken: list[tuple] | None = None) -> tuple[float, list[str], bool]:
    """Share of a candidate covered by the OSM shading surfaces near it, their names, and whether anything of it can be a
    shade at all: a tree present or not; a flat element by its plan outside the building against flat or sloped shades
    (a pitched roof face) at its height; an upright one by its silhouette in its own plane (gaps between slats closed,
    large bays open) against shades in that plane. ``prisms`` (the spaces grown by the compiler's gap): the target is
    what ``ifc_openings.clip_to_spaces`` keeps, the part outside the spaces at its height and above the ground."""
    near = [x for x in shades if (x[0] <= hi + 0.3).all() and (x[1] >= lo - 0.3).all()]
    span = hi - lo
    if re.search(r"tree|puu", label, re.IGNORECASE):  # a tree is modelled as one crown panel: present or not
        target, got = Polygon([(0, 0), (1, 0), (1, 1)]), Polygon([(0, 0), (1, 0), (1, 1)]) if near else Polygon()
    elif span[2] < min(span[0], span[1]):  # flat: its plan outside the building against flat shades near its height
        if prisms is not None:  # the spaces at the height of its top face, as the compiler cuts a horizontal shade
            foot = unary_union([fp for fp, z0, z1 in prisms if z0 < hi[2] < z1] or [Polygon()])
            is_site = False
        target = plan.difference(foot) if not is_site else plan
        got = unary_union([x[4] for x in near if not x[4].is_empty and x[0][2] <= hi[2] + 0.6 and x[1][2] >= lo[2] - 0.6]) \
            if near else Polygon()
    else:  # upright: its silhouette in its own plane against shades in that plane
        ax = 0 if span[0] < span[1] else 1
        u = 1 - ax
        faces = [Polygon(np.column_stack([e["pts"][f][:, u], e["pts"][f][:, 2]])) for e in els for f in e["faces"]]
        target = unary_union([q.buffer(0) for q in faces if q.area > 1e-7])  # the real silhouette, the gaps between
        target = target.buffer(0.1, join_style=2).buffer(-0.1, join_style=2)  # slats closed, the large bays open
        if prisms is not None:
            target = target.difference(_plane_cut(prisms, ax, float((lo[ax] + hi[ax]) / 2), sunken=sunken))
        got = unary_union([x[6][ax] for x in near if x[6] is not None and abs(x[7][ax] - (lo[ax] + hi[ax]) / 2) < 0.5]) \
            if near else Polygon()
    share = target.intersection(got).area / target.area if target.area > 1e-6 and not got.is_empty else 0.0
    return share, [x[3] for x in near], target.area > 1e-4


def candidates(elements: list[dict], osm, cfg: dict | None = None) -> list[dict]:
    """G10: every shading candidate the F2.3 proposal sees (``bim2osm.prepare.classify`` on the spaces of the OSM, over
    the same IFCs), one row each: kept by the proposal -> covered / partial / missing against the OSM shades; discarded ->
    "not a shade" with its reason (``why``); declined by the modeller (``ifc_shading.declined``) -> "declined by the
    modeller". Discarded elements are listed when the IFC flags them external or they come from another IFC (a site
    model); interior elements, glazing (openings, G9) and the elements within the spaces' volume (the envelope itself)
    are left out."""
    from bim2osm.ifc_openings import _space_prisms, sunken_openings
    from bim2osm.prepare import _clusters, _measure, _merged, _unit, classify, declined

    prisms = _space_prisms(osm)
    sunken = sunken_openings(osm)
    foot = unary_union([fp for fp, _, _ in prisms])
    grown = [(fp.buffer(0.10, join_style=2), z0 - 0.10, z1 + 0.10) for fp, z0, z1 in prisms]  # clip_to_spaces' gap
    shades = _shading_boxes(osm)
    no = declined(cfg or {})

    def row_of(u):
        els = u["els"]
        P = np.vstack([e["pts"] for e in els]).astype(float)
        lo, hi = P.min(axis=0), P.max(axis=0)
        return {"ifc_id": u["id"], "cls": u["cls"], "name": u["label"][:60], "storey": els[0]["storey"],
                "source": u["source"], "site": u["site"], "external": u["external"], "parts": len(els),
                "size_m": u["size_m"], "z_m": u["z_m"], "sticks_out_m": u["sticks_out_m"], "shading_surfaces": 0,
                "covered_share": 0.0, "status": "", "why": "", "_plan": u["_plan"], "_box": (lo, hi)}, els, lo, hi

    def part(u, els):  # a device rebuilt from some of its members, measured as classify measures it
        v = _unit(els, cluster=len({e["id"] for e in els}) > 1)
        _measure(v, _merged(prisms), elements[0]["source"])
        return {**v, **{k: u[k] for k in ("verdict", "kind", "reason", "screen_mode", "panel", "transmittance",
                                          "species") if k in u}}

    def gap_of(guids) -> float:  # the compiler's gap for a group rule (``group_gap_m``, 0.3 m by default)
        for r in ((cfg or {}).get("ifc_shading") or {}).get("rules", []) or []:
            if isinstance(r, dict) and isinstance(r.get("ifc_guid"), list) and set(r["ifc_guid"]) & set(guids):
                return float(r.get("group_gap_m", 0.3))
        return 0.3

    units = []
    for u in classify(elements, prisms):
        if u.get("verdict") == "discarded" and (not (u["external"] or u["site"]) or
                                                u["reason"].startswith(("glazed", "inside the building volume"))):
            continue  # interior elements, glazing (G9) and the building's own walls and slabs within its spaces
        gone = set(u["guids"]) & no
        if not (gone and u["cluster"] and gone < set(u["guids"])):
            units.append(u)
            continue
        # some members of a device declined: a row of their own; the rest clustered again as the compiler clusters the
        # members of its rule (``ifc_openings._clusters``, same gap): one row per device it builds
        units.append(part(u, [e for e in u["els"] if e["guid"] in gone]))
        by_id: dict = {}
        for e in u["els"]:
            if e["guid"] not in gone:
                by_id.setdefault(e["id"], []).append(e)
        rest = [e["guid"] for g in by_id.values() for e in g]
        units += [part(u, cl) for cl in _clusters(list(by_id.values()), gap_of(rest))]
    rows = []
    for u in units:
        verdict = u.get("verdict")
        row, els, lo, hi = row_of(u)
        if set(u["guids"]) & no:
            row.update(status="declined by the modeller", why=no_why(cfg, u["guids"]))
        elif verdict in ("shade", "ask"):
            label = " ".join(e["name"] + " " + e["type"] for e in els)
            share, near, left = _coverage(els, u["_plan"], lo, hi, u["site"], shades, foot, label, grown, sunken)
            row.update(shading_surfaces=len(near), covered_share=round(share, 3),
                       status="covered" if share >= 0.8 else "partial" if share > 0.1 else "missing",
                       why=f"{u.get('kind', '')}: {u['reason']}")
            if not left:  # kept by the proposal, but the compiler keeps nothing of it (inside a space, under the ground)
                row.update(status="not a shade", why=f"not a shade: removed by the compiler (within the spaces or below "
                                                     f"the ground: clip_to_spaces); proposed as {u.get('kind', '')}: "
                                                     f"{u['reason']}")
        else:
            row.update(status="not a shade", why=f"not a shade: {u['reason']}")
        rows.append(row)
    return rows


def no_why(cfg: dict | None, guids) -> str:
    """The ``why`` of the first ``ifc_shading.declined`` entry that names one of ``guids`` (notes without a GUID
    skipped, as ``bim2osm.prepare.declined`` skips them)."""
    from bim2osm.prepare import declined_entries

    entry = next((d for g, d in declined_entries(cfg) if g & set(guids)), {})
    return f"declined by the modeller: {entry.get('why', '')}"


# ----------------------------------------------------------------------------------------------- sheets

def _elevations(env: list[dict], op: dict, out: Path) -> list[Path]:
    from PIL import Image, ImageDraw

    paths = []
    for orient in "NESW":
        planes = [k for k, s in enumerate(env) if s["orient"] == orient and s["kind"] == "Wall"]
        if not planes:
            continue
        # one axis along the facade: project every plane on the dominant facade direction
        u = env[planes[0]]["u"]
        polys = []
        for k in planes:
            s = env[k]
            shift = float((s["o"] - env[planes[0]]["o"]) @ u)
            sign = 1.0 if s["u"] @ u > 0 else -1.0
            tr = (lambda g, shift=shift, sign=sign: [(shift + sign * x, y) for x, y in g.exterior.coords])
            polys.append(("wall", tr(s["poly"])))
            for x in s["subs"]:
                if not x["poly"].is_empty:
                    polys.append(("model", tr(x["poly"])))
            for r in op["rows"]:
                if r["_k"] == k:
                    polys.append((r["status"], tr(r["_poly"]) if r["_poly"].geom_type == "Polygon" else []))
            for r in op["extra"]:
                if r["_k"] == k:
                    polys.append(("extra", tr(r["_poly"])))
        xs = [x for _, p in polys for x, _ in p]
        ys = [y for _, p in polys for _, y in p]
        if not xs:
            continue
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        sc = min(2400 / max(x1 - x0, 1), 700 / max(y1 - y0, 1))
        W, H = int((x1 - x0) * sc) + 60, int((y1 - y0) * sc) + 90
        img = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(img)
        T = (lambda p, x0=x0, y0=y0, sc=sc, H=H: [(30 + (x - x0) * sc, H - 30 - (y - y0) * sc) for x, y in p])
        style = {"wall": ((235, 233, 228), (150, 150, 150)), "ok": (None, (40, 120, 220)),
                 "partial": ((255, 210, 120), (230, 140, 0)), "missing": ((255, 150, 150), (210, 0, 0)),
                 "model": ((120, 170, 235), (40, 90, 180)), "extra": ((255, 190, 120), (220, 110, 0))}
        for kind in ("wall", "model", "ok", "partial", "missing", "extra"):
            for k2, p in polys:
                if k2 == kind and len(p) >= 3:
                    fill, line = style[kind]
                    d.polygon(T(p), fill=fill, outline=line, width=1 if kind in ("wall", "model") else 3)
        n_miss = sum(1 for r in op["rows"] if env[r["_k"]]["orient"] == orient and r["status"] != "ok")
        n_extra = sum(1 for r in op["extra"] if env[r["_k"]]["orient"] == orient)
        d.text((30, 8), f"Facade {orient}: blue = model openings; IFC openings outlined (blue ok, orange partial, "
                        f"red missing); orange fill = model opening over no IFC opening.  Not ok: {n_miss}; extra: {n_extra}",
               fill="black")
        p = out / f"facade-{orient}.png"
        img.save(p)
        paths.append(p)
    return paths


def _shading_plan(osm, rows: list[dict], out: Path) -> Path:
    from PIL import Image, ImageDraw

    from bim2osm.ifc_openings import _space_prisms

    foot = unary_union([fp for fp, _, _ in _space_prisms(osm)])
    geoms = [foot] + [r["_plan"] for r in rows]
    x0, y0, x1, y1 = unary_union(geoms).bounds
    sc = min(1800 / max(x1 - x0, 1), 1000 / max(y1 - y0, 1))
    W, H = int((x1 - x0) * sc) + 60, int((y1 - y0) * sc) + 90
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    T = lambda p: [(30 + (x - x0) * sc, H - 30 - (y - y0) * sc) for x, y in p]
    for g in getattr(foot, "geoms", [foot]):
        d.polygon(T(g.exterior.coords), fill=(225, 225, 225), outline=(120, 120, 120))
    for r in rows:
        col = {"covered": (40, 160, 60), "partial": (230, 140, 0), "not a shade": (150, 150, 150),
               "declined by the modeller": (150, 150, 150)}.get(r["status"], (210, 0, 0))
        for g in getattr(r["_plan"], "geoms", [r["_plan"]]):
            if g.geom_type == "Polygon":
                d.polygon(T(g.exterior.coords), outline=col, width=3)
    d.text((30, 8), "Shading candidates from the IFC: green = a shading surface of the model is there; red = missing; "
                    "grey = not a shade (shading.csv: why)",
           fill="black")
    p = out / "shading-plan.png"
    img.save(p)
    return p


# ----------------------------------------------------------------------------------------------- run

def run(project, osm_path: Path | None = None, refresh: bool = False) -> dict:
    """Measure the OSM against the IFC; writes <project>/_work/agent/envelope (CSV, sheets, summary.json) and returns the
    summary with the rows of openings.csv and shading.csv (``rows``)."""
    import openstudio

    osm_path = Path(osm_path) if osm_path else schema_of(project.work) / "building.osm"
    osm = openstudio.model.Model.load(openstudio.path(str(osm_path))).get()
    out = project.work / "agent" / "envelope"
    out.mkdir(parents=True, exist_ok=True)
    els = inventory(project, refresh, all_ifc=True)  # the IFCs the F2.3 proposal reads (G10 sees what it sees)
    env = envelope(osm, float(project.cfg.get("north_axis", 0.0)))
    kept, left_out = excluded(project.cfg.get("ifc_openings"), els)  # the modeller's exclusions are not missing
    op = openings(kept, env, min_side=float((project.cfg.get("ifc_openings") or {}).get("minimum_width_m", 0.25)))
    sh = candidates(els, osm, project.cfg)
    strip = lambda rs: [{k: v for k, v in r.items() if not k.startswith("_")} for r in rs]
    for name, rs in (("openings.csv", strip(op["rows"])), ("openings-extra.csv", strip(op["extra"])),
                     ("shading.csv", strip(sh))):
        with (out / name).open("w", newline="", encoding="utf-8-sig") as fh:
            if rs:
                w = csv.DictWriter(fh, fieldnames=list(rs[0]))
                w.writeheader()
                w.writerows(rs)
    images = _elevations(env, op, out) + [_shading_plan(osm, sh, out)]
    # a curtain wall none of whose panels reads as glass: its glazing would be missing without any G9 row
    panels: dict[str, list[dict]] = {}
    for e in kept:  # the modeller's exclusions are respected
        if e["cls"] == "IfcPlate" and e.get("parent_guid") and e["source"] == (kept[0]["source"] if kept else ""):
            panels.setdefault(e["parent_guid"], []).append(e)
    unglazed = [{"ifc_guid": g, "name": ps[0]["parent"], "panels": len(ps)} for g, ps in sorted(panels.items())
                if not any(p["glass"] for p in ps) and any(_on_envelope(p, env) for p in ps)]  # exterior only
    summary = {"osm": str(osm_path), "osm_sha256": hashlib.sha256(Path(osm_path).read_bytes()).hexdigest(), "ifc_elements": len(els),
               "openings": {"ifc_openings": len(op["rows"]),
                            "by_status": {s: sum(1 for r in op["rows"] if r["status"] == s) for s in ("ok", "partial", "missing")},
                            "ifc_area_m2": round(sum(r["ifc_area_m2"] for r in op["rows"]), 1),
                            "model_area_on_ifc_m2": round(sum(r["model_area_m2"] for r in op["rows"]), 1),
                            "extra_model_subsurfaces": len(op["extra"]),
                            "not_on_envelope_external": len(op["unplaced"]),
                            "excluded": len(left_out),
                            "curtain_walls_without_glass": unglazed,
                            "by_orient": {o: {"ifc_m2": round(sum(r["ifc_area_m2"] for r in op["rows"] if r["orient"] == o), 1),
                                              "model_m2": round(sum(r["model_area_m2"] for r in op["rows"] if r["orient"] == o), 1),
                                              "not_ok": sum(1 for r in op["rows"] if r["orient"] == o and r["status"] != "ok")}
                                          for o in ("N", "E", "S", "W", "roof")}},
               "shading": {"candidates": len(sh), **{k: sum(r["status"] == k for r in sh)
                                                      for k in ("covered", "partial", "missing", "not a shade",
                                                                "declined by the modeller")}},
               "images": [str(p) for p in images]}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    return {**summary, "rows": {"openings": strip(op["rows"]), "shading": strip(sh), "excluded": left_out}}  # audit G9/G10


# ----------------------------------------------------------------------------------------------- placement

def _rectangles(poly) -> list[tuple[float, float, float, float]]:
    """Axis-aligned rectangles (x0, y0, x1, y1) that tile a rectilinear polygon (in the plane of a surface):
    vertical strips at every vertex x, then neighbouring strips with the same height range joined."""
    from shapely import set_precision
    from shapely.geometry import box as sbox

    out = []
    poly = set_precision(poly.buffer(0), 0.001)  # silhouettes carry 1e-8 noise: slivers would stretch a strip's box
    for g in getattr(poly, "geoms", [poly]):
        if g.geom_type != "Polygon" or g.area < 1e-4:
            continue
        xs = sorted({round(x, 4) for ring in [g.exterior, *g.interiors] for x, _ in ring.coords})
        y0, y1 = g.bounds[1] - 1, g.bounds[3] + 1
        strips = []
        for a, b in itertools.pairwise(xs):
            part = g.intersection(sbox(a, y0, b, y1))
            for q in getattr(part, "geoms", [part]):
                if q.geom_type == "Polygon" and q.area > 1e-4 and min(q.bounds[2] - q.bounds[0], q.bounds[3] - q.bounds[1]) > 0.002:
                    bx0, by0, bx1, by1 = q.bounds
                    strips.append([bx0, round(by0, 4), bx1, round(by1, 4)])
        strips.sort(key=lambda r: (r[1], r[3], r[0]))
        for r in strips:  # join a strip to the previous one with the same height range that it touches
            if out and abs(out[-1][1] - r[1]) < 1e-4 and abs(out[-1][3] - r[3]) < 1e-4 and abs(out[-1][2] - r[0]) < 1e-4:
                out[-1][2] = r[2]
            else:
                out.append(list(r))
    return [tuple(r) for r in out]


def _wide_enough(r, g, poly, margin: float, min_side: float) -> bool:
    """A rectangle of opening `g` is at least `min_side` wide and high before the edge margin cut it: its part of `g`
    on the surface, the rectangle grown back by `margin`. On a roof only (a skylight across two coplanar roof surfaces
    of one space: ``assign`` gives the neighbour a piece of >= `min_side`, the margin left 0.24 m of a 0.26 m strip); walls keep the test on the laid rectangle."""
    q = r.buffer(margin, join_style=2).intersection(g).intersection(poly)
    if q.is_empty:
        return False
    x0, y0, x1, y1 = q.bounds
    return min(x1 - x0, y1 - y0) >= min_side


def place(project, osm, out: Path, tol: float = 0.6, merge: float = 0.10, margin: float = 0.02,
          min_side: float = 0.25) -> dict:
    """Openings from the IFC inventory (``ifc_openings.method: "inventory"``, 2026-11-20): on every exterior surface,
    each IFC door becomes a Door / GlassDoor (glass from its material), and every window and glazed panel on it is
    joined into openings (pieces closer than `merge` m: a composite window counts whole), the doors cut out, and laid
    as rectangles (EnergyPlus needs four-sided windows) inside the surface less `margin`, doors too: an opening on the edge of its wall may be dropped by EnergyPlus
    (audit G1 counts them). Each subsurface keeps the IFC ids it comes from (openings-source.csv).

    The modeller's keys of ``ifc_openings``: ``overrides`` [{ifc_guid, subsurface_type, why}] sets the type of an
    element (a door, or a panel of a curtain wall by its own GUID or the curtain wall's; a joined opening takes the type
    when its overridden members agree); ``exclude_guid`` / ``exclude_regex`` leave elements out (``excluded``);
    ``exposed_below_grade``: the ground walls below z 0 that host an IFC opening no exterior surface holds become
    exposed (Outdoors) and receive it, every other ground wall stays against the ground (a sunken entrance)."""
    import openstudio
    from shapely.geometry import box as sbox

    from bim2osm.ifc_openings import registration, subsurface_ring

    cfg = project.cfg.get("ifc_openings", {})
    tol, merge, margin = float(cfg.get("wall_plane_tolerance_m", tol)), float(cfg.get("merge_m", merge)), \
        float(cfg.get("edge_margin_m", margin))
    min_side = float(cfg.get("minimum_width_m", min_side))
    over = {o["ifc_guid"]: o for o in cfg.get("overrides", [])}
    els, left_out = excluded(cfg, inventory(project))
    north = float(project.cfg.get("north_axis", 0.0))
    env = envelope(osm, north)
    per_surface, unplaced = assign(els, env, tol, min_side)
    ground = []
    if cfg.get("exposed_below_grade") and unplaced:  # what no exterior surface holds, tried on the ground walls
        ground = [s for s in by_name(osm.getSurfaces()) if s.surfaceType() == "Wall" and s.outsideBoundaryCondition() == "Ground"
                  and max(p.z() for p in s.space().get().transformation() * s.vertices()) <= 0.01]
        for s in ground:
            s.setOutsideBoundaryCondition("Outdoors")
        low = envelope(osm, north, {str(s.handle()) for s in ground})
        more, unplaced = assign(unplaced, low, tol, min_side)
        per_surface.update({len(env) + k: v for k, v in more.items()})
        env = env + low
    rows, counts, n_sub = [], {}, 0
    rooms = _ifc_rooms(project) if any(e["external"] for e in unplaced) else []
    datum = registration(project, cfg)[2] if rooms else 0.0

    def override(el) -> dict | None:  # by the element's GUID, else by its curtain wall's
        return over.get(el["guid"]) or over.get(el.get("parent_guid") or "")

    def element(el) -> dict:
        return {"ifc_id": el["id"], "ifc_guid": el["guid"], "ifc_class": el["cls"], "ifc_name": el["name"],
                "ifc_type": el["type"], "source_file": el["source"], "parent_id": el["parent_id"], "parent": el["parent"]}

    def link(name, rect, pieces) -> list[dict]:  # which elements the subsurface shows, and how much of it each one
        r = sbox(*rect)
        got = [(el, sil.intersection(r).area / r.area) for el, sil in pieces]
        return [{"osm_subsurface": name, "ifc_id": el["id"], "ifc_guid": el["guid"], "share": round(v, 3)}
                for el, v in got if v >= 0.001]

    def lay(s, rect, kind, ids, names):
        nonlocal n_sub
        x0, y0, x1, y1 = rect
        if s["kind"] == "RoofCeiling":
            P = [s["o"] + s["u"] * x + s["w"] * y for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        else:
            P = [np.array([*(s["o"][:2] + s["u"][:2] * x), y]) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        surf = s["obj"]
        sub = openstudio.model.SubSurface(subsurface_ring(surf, P), osm)  # EnergyPlus UpperLeftCorner, counterclockwise
        sub.setSurface(surf)
        sub.setSubSurfaceType(kind)
        sub.setName(f"IFC-{ids[0]}-{n_sub + 1}")
        n_sub += 1
        counts[kind] = counts.get(kind, 0) + 1
        return sub.nameString()

    for k, items in per_surface.items():
        s = env[k]
        inner = s["poly"].buffer(-margin, join_style=2)
        base = s["poly"].buffer(1e-6)
        door_cut = []
        for el, sil in items:
            if el["cls"] != "IfcDoor":
                continue
            kind = "GlassDoor" if el["glass"] else "Door"
            kind = (override(el) or {}).get("subsurface_type", kind)
            if s["kind"] == "RoofCeiling":
                rows.append({"ifc_id": el["id"], "ifc_guid": el["guid"], "name": el["name"], "host": s["name"],
                             "subsurface_type": kind, "status": "unresolved", "why": "a door in a roof (hatch): not modelled",
                             "storey": el["storey"], "detail": f"a roof hatch of {s['space']}; the roof stays closed"})
                continue
            x0, y0, x1, y1 = sil.bounds
            r = sbox(x0, y0, x1, y1).intersection(base)
            r = r.intersection(inner)  # a door too keeps `margin` from every edge, the floor line included (else EnergyPlus may drop it)
            if r.area < 0.98 * sbox(*r.bounds).area if not r.is_empty else False:  # a wall that is not a rectangle
                pieces = _rectangles(r)
                r = sbox(*max(pieces, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))) if pieces else r
            if r.is_empty or min(r.bounds[2] - r.bounds[0], r.bounds[3] - r.bounds[1]) < min_side:
                rows.append({"ifc_id": el["id"], "ifc_guid": el["guid"], "name": el["name"], "host": s["name"],
                             "subsurface_type": kind, "status": "unresolved", "why": "does not fit the wall"})
                continue
            name = lay(s, r.bounds, kind, [el["id"]], el["name"])
            door_cut.append(sbox(*r.bounds).buffer(margin, join_style=2))
            rows.append({"ifc_id": el["id"], "ifc_guid": el["guid"], "name": el["name"], "host": s["name"],
                         "subsurface_type": kind, "status": "compiled", "osm_subsurfaces": name,
                         "ifc_area_m2": round(sil.area, 3), "model_area_m2": round(r.area, 3),
                         "elements": [element(el)], "links": link(name, r.bounds, [(el, sil)]),
                         "why": f"glass door from its IFC {el.get('glass_from') or 'material'}"
                         if kind == "GlassDoor" and el["glass"] else "",
                         **({"override": override(el).get("why", "modeller")} if override(el) else {})})
        glass = [(el, sil) for el, sil in items if el["cls"] != "IfcDoor"]
        if not glass:
            continue
        groups = unary_union([g.buffer(merge / 2, join_style=2) for _, g in glass]).buffer(-merge / 2, join_style=2)
        free = inner.difference(unary_union(door_cut)) if door_cut else inner
        for g in getattr(groups, "geoms", [groups]):
            pieces = [(el, sil) for el, sil in glass if sil.intersects(g)]
            members = [el for el, _ in pieces]
            kind = "Skylight" if s["kind"] == "RoofCeiling" else "FixedWindow"
            kinds = {override(e)["subsurface_type"] for e in members if override(e)}
            kinds_given = set(kinds) if len(kinds) == 1 else set()
            if kinds_given:
                kind = kinds.pop()
            names, placed, links = [], 0.0, []
            for r in _rectangles(g.intersection(free)):
                if (r[2] - r[0] < min_side or r[3] - r[1] < min_side) and not (
                        s["kind"] == "RoofCeiling" and _wide_enough(sbox(*r), g, s["poly"], margin, min_side)):
                    continue
                names.append(lay(s, r, kind, [m["id"] for m in members], ""))
                links += link(names[-1], r, pieces)
                placed += (r[2] - r[0]) * (r[3] - r[1])
            rows.append({"ifc_id": " ".join(str(m["id"]) for m in members),
                         "ifc_guid": " ".join(m["guid"] for m in members),
                         "name": "; ".join(sorted({m["parent"] or m["name"] for m in members}))[:200], "host": s["name"],
                         "subsurface_type": kind, "status": "compiled" if names else "unresolved",
                         "osm_subsurfaces": ";".join(names), "ifc_area_m2": round(g.area, 3),
                         "model_area_m2": round(placed, 3), "elements": [element(m) for m in members], "links": links,
                         "why": "" if names else "smaller than the minimum size inside the surface",
                         **({"override": "; ".join(sorted({override(e).get("why", "modeller") for e in members if override(e)}))}
                            if kind in kinds_given else {})})
    for el in unplaced:
        if el["external"]:
            rows.append({"ifc_id": el["id"], "ifc_guid": el["guid"], "name": el["name"], "host": "",
                         "subsurface_type": "", "status": "unresolved", "why": "not on an exterior surface of the model",
                         "storey": el["storey"], "detail": where_instead(el, rooms, datum)})
    rows += left_out
    exposed = []
    for s in ground:  # a ground wall that received no opening goes back against the ground
        if len(s.subSurfaces()):
            exposed.append(s.nameString())
        else:
            s.setOutsideBoundaryCondition("Ground")
    columns = ["ifc_id", "ifc_guid", "host", "subsurface_type", "status", "osm_subsurfaces", "ifc_area_m2",
               "model_area_m2", "why", "name", "override", "storey", "detail"]
    with (out / "openings-source.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    done = [r for r in rows if r["status"] == "compiled"]
    result = {"method": "inventory", "source_objects": len(rows), "compiled_source_objects": len(done),
              "compiled_subsurfaces": n_sub, "unresolved_source_objects": sum(r["status"] == "unresolved" for r in rows),
              "excluded_source_objects": len(left_out), "exposed_below_grade_walls": exposed, "by_type": counts,
              "ifc_area_m2": round(sum(r.get("ifc_area_m2", 0) for r in rows), 1),
              "model_area_m2": round(sum(r.get("model_area_m2", 0) for r in done), 1), "records": rows}
    (out / "openings-source.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return result
