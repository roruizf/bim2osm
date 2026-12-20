"""Map between the IFC and the delivered OSM: from any OSM object to its IFC element(s) and back.

``write(project)`` makes ``mapping.csv``: one row per (OSM object, IFC element). Nothing in the model depends on it:
it reads the OSM and what the compile recorded, and changes no geometry and no name. Where each link comes from:

- **SubSurface**: ``openings-source.json``, written when the opening was placed; ``final_names`` adds the names the
  naming step gave. Panels of a curtain wall also get a row with the curtain wall itself.
- **ShadingSurface**: ``shading-source.json``, written when the shade was placed (a group of members: one row per
  element). The parts of a curtain wall are listed there, not as rows.
- **Space**: ``spaces.json`` (``ifcplan``) by plan overlap on its storey: an IfcSpace with at least half of its area in
  the space, or that covers at least half of the space.
- **Surface** (exterior, ground, interior walls): the bodies of the cached IFC inventory (``envelope_check``) that lie
  on it: parallel, within the wall thickness, overlapping in area. The inventory is never built here: without the
  cache those rows say so.

An object without an IFC origin has one row with an empty GUID and the reason in ``note`` (texts of ``REASONS``): a
link is never guessed. ``load(project)`` gives both directions.
"""

from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union

from bim2osm.layout import plans_of, schema_of

COLUMNS = ["osm_object", "osm_name", "osm_handle", "space", "storey", "surface_type", "boundary", "osm_area_m2",
           "ifc_guid", "ifc_id", "ifc_class", "ifc_name", "ifc_type", "source_file", "how", "share", "note"]
NUMBERS = {"osm_area_m2", "ifc_id", "share"}  # every other column is text (a GUID may read as a number)
FINAL = "osm_subsurfaces_final"  # the column of openings-source.csv with the names of the delivered OSM

REASONS = {
    "no_ifc": "no IFC in this project",
    "no_inventory": "IFC inventory not cached: run bim2osm envelope-check once, then deliver again",
    "no_spaces": "no spaces.json (ifcplan): rooms not read from an IFC",
    "space": "no IfcSpace of the programme holds this space: drawn by the modeller, or a shaft continued from another storey",
    "opening_old": "compiled before the origin of the openings was recorded: compile again",
    "opening": "opening not placed from the IFC (plan symbols or a window ratio)",
    "opening_hand": "opening added by the modeller (hand edit of the delivered OSM)",
    "shade_old": "compiled before the origin of the shades was recorded: compile again",
    "shade_hand": "shade added by the modeller (hand edit of the delivered OSM)",
    "shade_site": "site context (neighbour building), not from the project's IFC",
    "shade": "shade without a recorded IFC element",
    "air": "air wall between the functional areas of one room",
    "interior_wall": "no IfcWall at this place: boundary between rooms drawn in the editor (zero thickness)",
    "interior_slab": "interior floor or ceiling: from the storey outline and the rooms (slabs between storeys are not looked up)",
    "floor": "no IfcSlab or footing on this floor: from the storey outline",
    "roof": "no IfcSlab or IfcRoof on this roof: from the storey outline",
    "wall": "no exterior IfcWall or curtain wall on this wall: from the storey outline",
}

ON = 0.05          # m: the plane of the surface lies inside the body grown by this
NEAR = 0.5         # m: farthest body taken for the part no body lies on (never farther than its own thickness)
THICK_WALL, THICK_SLAB = 0.8, 1.2  # m: a body thicker than this across the surface is not its wall / its slab
PARALLEL = math.cos(math.radians(2.5))
MIN_SHARE, MIN_AREA = 0.02, 0.5  # a link explains at least 2 % of the surface or 0.5 m2 (a corner touch is none)


# ----------------------------------------------------------------------------------------------- final opening names

def final_names(osm, out: Path, placed: dict[str, str]) -> None:
    """Write into openings-source.json/.csv the names the subsurfaces have in the finished OSM (column ``FINAL``).
    ``placed``: {handle: name} when the openings were placed. Subsurfaces no record placed (hand edits) get a row."""
    jf, cf = out / "openings-source.json", out / "openings-source.csv"
    if not jf.exists() or not cf.exists():
        return
    now = {str(s.handle()): s for s in osm.getSubSurfaces()}
    final = {old: now[h].nameString() for h, old in placed.items() if h in now}
    data = json.loads(jf.read_text())
    with cf.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    columns = [c for c in rows[0] if c != FINAL] if rows else []
    recorded: set[str] = set()
    for rec, row in zip(data["records"], rows, strict=True):
        names = rec.get("osm_subsurfaces") or []
        names = names if isinstance(names, list) else [n for n in names.split(";") if n]
        mine = [final.get(n, "") for n in names]  # "" = removed by a hand edit
        recorded |= set(mine)
        rec[FINAL], row[FINAL] = mine, ";".join(mine)
        for ln in rec.get("links", []):
            ln["osm_name"] = final.get(ln["osm_subsurface"], "")
    for s in sorted(now.values(), key=lambda s: s.nameString()):
        if s.nameString() in recorded:
            continue
        rec = {"ifc_id": "", "ifc_guid": "", "name": "", "host": s.surface().get().nameString() if s.surface().is_initialized() else "",
               "subsurface_type": s.subSurfaceType(), "status": "hand edit", "osm_subsurfaces": [], FINAL: [s.nameString()],
               "why": REASONS["opening_hand"]}
        data["records"].append(rec)
        rows.append({**{c: rec.get(c, "") for c in columns}, "osm_subsurfaces": "", FINAL: s.nameString()})
    jf.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    with cf.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[*columns, FINAL], extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


# ----------------------------------------------------------------------------------------------- the IFC side

def _meta(el: dict) -> dict:
    return {"ifc_guid": el["guid"], "ifc_id": el["id"], "ifc_class": el["cls"], "ifc_name": el["name"],
            "ifc_type": el["type"], "source_file": el["source"]}


def step_guids(path: Path, ids: set[int]) -> dict[int, tuple[str, str]]:
    """{id: (GUID, class)} of some instances of a STEP file, from its text (no IFC kernel: about a second)."""
    out: dict[int, tuple[str, str]] = {}
    if not ids or not path.exists():
        return out
    line = re.compile(rb"^#(\d+)\s*=\s*(IFC\w+)\s*\(\s*'([^']{22})'")
    with path.open("rb") as fh:
        for raw in fh:
            m = line.match(raw)
            if m and int(m.group(1)) in ids:
                out[int(m.group(1))] = (m.group(3).decode(), m.group(2).decode())
    return out


class _Parents:
    """The curtain walls the panels belong to. The inventory holds their id and name; a cache written before it also
    held their GUID is completed from the text of the IFC."""

    def __init__(self, project, elements: list[dict]):
        self.by_id: dict[tuple[str, int], dict] = {}
        missing: dict[str, set[int]] = {}
        for e in elements:
            if not e.get("parent_id"):
                continue
            k = (e["source"], e["parent_id"])
            if k not in self.by_id:
                self.by_id[k] = {"ifc_guid": e.get("parent_guid") or "", "ifc_id": e["parent_id"], "ifc_class": "IfcCurtainWall",
                                 "ifc_name": e["parent"], "ifc_type": e["type"], "source_file": e["source"]}
                if not e.get("parent_guid"):
                    missing.setdefault(e["source"], set()).add(e["parent_id"])
        for src, ids in missing.items():
            for path in _source_paths(project):
                if path.name == src:
                    for i, (guid, _) in step_guids(path, ids).items():
                        self.by_id[(src, i)]["ifc_guid"] = guid


def _source_paths(project) -> list[Path]:
    cfg = project.cfg
    rel = [(cfg.get("ifc_openings") or {}).get("source"), (cfg.get("ifcplan") or {}).get("ifc"),
           *(r.get("ifc") for r in (cfg.get("ifc_shading") or {}).get("rules", []))]
    return [p for p in dict.fromkeys(project.root / r for r in rel if r) if p.exists()]


def cached_inventory(project) -> list[dict] | None:
    """The elements of the IFC inventory when the cache has them; None otherwise (it is never built here)."""
    from bim2osm.envelope_check import inventory

    try:
        return inventory(project, cached_only=True)
    except (OSError, KeyError, TypeError, ValueError):  # no IFC registered, or its file is not there
        return None


# ----------------------------------------------------------------------------------------------- surfaces

class _Bodies:
    """The walls (or slabs) of the inventory as boxes, plus their outlines seen square-on (cached per direction)."""

    def __init__(self, elements: list[dict]):
        self.els = elements
        self.pts = [e["pts"].astype(float) for e in elements]
        self.lo = np.array([p.min(axis=0) for p in self.pts]).reshape(-1, 3)
        self.hi = np.array([p.max(axis=0) for p in self.pts]).reshape(-1, 3)
        self._sil: dict = {}

    def near(self, lo, hi, tol: float) -> list[int]:
        return np.flatnonzero((self.lo <= hi + tol).all(axis=1) & (self.hi >= lo - tol).all(axis=1)).tolist()

    def outline(self, i: int, u: np.ndarray | None) -> tuple[Polygon, bool]:
        """(silhouette, parallel): along the plan direction ``u`` and z, or in plan (None). Parallel: at least half of
        the silhouette comes from faces parallel to that view (both sides of a plate give it twice)."""
        key = (i, None if u is None else (round(float(u[0]), 3), round(float(u[1]), 3)))
        if key not in self._sil:
            p, f = self.pts[i], self.els[i]["faces"]
            q = p[:, :2] if u is None else np.column_stack([p[:, :2] @ u, p[:, 2]])
            tris = [t.buffer(0) for t in (Polygon(q[x]) for x in f) if t.area > 1e-6]
            sil = unary_union(tris).buffer(0.002).buffer(-0.002) if tris else Polygon()
            n = np.cross(p[f[:, 1]] - p[f[:, 0]], p[f[:, 2]] - p[f[:, 0]])
            ln = np.linalg.norm(n, axis=1)
            axis = np.array([0.0, 0.0, 1.0]) if u is None else np.array([-u[1], u[0], 0.0])
            flat = np.abs(n @ axis) >= PARALLEL * ln
            self._sil[key] = (sil, bool(ln[flat].sum() / 2 >= sil.area))
        return self._sil[key]


def _frame(a: np.ndarray, n: np.ndarray):
    """(u, project) of a surface: u = None for a horizontal one; opposite faces of a wall share the direction."""
    if abs(n[2]) > 0.9:
        return None, (lambda p: p[:, :2])
    u = np.array([-n[1], n[0]]) / (np.linalg.norm(n[:2]) or 1.0)
    if u[0] < -1e-9 or (abs(u[0]) < 1e-9 and u[1] < 0):
        u = -u
    return u, (lambda p: np.column_stack([p[:, :2] @ u, p[:, 2]]))


def _on_surface(bodies: _Bodies, a, n, u, poly, thick: float, reach: float) -> list[tuple[int, float, float, Polygon]]:
    """(body, distance to the plane, thickness across it, what it shows of the surface) of the parallel bodies."""
    d, lo, hi = float(n @ a[0]), a.min(axis=0), a.max(axis=0)
    out = []
    for i in bodies.near(lo, hi, reach):
        r = bodies.pts[i] @ n - d
        low, high = float(r.min()), float(r.max())
        dist = max(low, -high, 0.0)
        if high - low > thick or dist > reach:
            continue
        sil, parallel = bodies.outline(i, u)
        if not parallel:
            continue
        piece = sil.intersection(poly)
        if piece.area > 1e-4:
            out.append((i, dist, high - low, piece))
    return out


def _keep(area: float, total: float) -> bool:
    return area >= MIN_SHARE * total or area >= MIN_AREA


def surface_links(osm, elements: list[dict], parents: dict, shades: set[str], interior: bool = True) -> dict[str, list[dict]]:
    """{surface name: [{meta, how, share, note}]} for exterior, ground and (``interior``) interior wall surfaces."""
    from bim2osm.envelope_check import _newell

    main = elements[0]["source"] if elements else ""

    def is_shade(e):
        return e["guid"] in shades or (e["parent_id"] and parents[(e["source"], e["parent_id"])]["ifc_guid"] in shades)

    mine = [e for e in elements if e["source"] == main and not is_shade(e)]
    walls = _Bodies([e for e in mine if e["cls"].startswith("IfcWall") or e["cls"] == "IfcCurtainWall"
                     or (e["parent_id"] and e["cls"] in ("IfcPlate", "IfcMember", "IfcWindow"))])
    slabs = _Bodies([e for e in mine if e["cls"] in ("IfcSlab", "IfcRoof", "IfcFooting")])
    flagged = any(e["external"] for e in walls.els)  # the IFC says which walls are exterior
    out: dict[str, list[dict]] = {}
    for s in osm.getSurfaces():
        wall, inside = s.surfaceType() == "Wall", s.outsideBoundaryCondition() == "Surface"
        if not s.space().is_initialized() or (inside and (not wall or not interior or s.isAirWall())):
            continue
        tr = s.space().get().transformation()
        a = np.array([(p.x(), p.y(), p.z()) for p in (tr * s.vertices())])
        n = _newell(a)
        u, to2 = _frame(a, n)
        poly = Polygon(to2(a)).buffer(0)
        holes = [Polygon(to2(np.array([(p.x(), p.y(), p.z()) for p in (tr * x.vertices())]))).buffer(0) for x in s.subSurfaces()]
        poly = poly.difference(unary_union(holes)) if holes else poly  # the openings have their own rows
        if poly.area < 1e-6:
            continue
        bodies, thick = (walls, THICK_WALL) if wall else (slabs, THICK_SLAB)
        found = _on_surface(bodies, a, n, u, poly, thick, 0.2 if inside else NEAR)  # panes beside their mullions
        by: dict = {}  # a curtain wall is one element, whatever its parts
        for i, dist, t, piece in found:
            e = bodies.els[i]
            if wall and not inside and flagged and not e["external"]:
                continue  # an interior wall is never the origin of an exterior or ground wall
            k = ("cw", e["source"], e["parent_id"]) if e["parent_id"] else ("el", e["source"], e["id"])
            by.setdefault(k, []).append((e, dist, t, piece))
        groups = []
        for k, got in by.items():
            groups.append((parents[k[1:]] if k[0] == "cw" else _meta(got[0][0]), min(g[1] for g in got), max(g[2] for g in got),
                           unary_union([g[3] for g in got]), len(got) if k[0] == "cw" else 0, got[0][0]["external"]))
        on = [g for g in groups if g[1] <= ON and _keep(g[3].area, poly.area)]
        rest = poly.difference(unary_union([g[3] for g in on])) if on else poly
        links = []
        for meta, dist, _t, piece, parts, ext in on:
            notes = [f"{parts} parts" if parts else "", "" if not flagged or ext != inside else
                     "flagged IsExternal in the IFC" if inside else "not flagged IsExternal in the IFC"]
            links.append((meta, "body on the surface" if not inside else "wall between the two rooms", piece, notes))
        if not inside:
            for meta, dist, t, piece, parts, ext in sorted(groups, key=lambda g: g[1]):
                left = piece.intersection(rest)
                if dist <= ON or dist > min(t, NEAR) or not ext or not _keep(left.area, poly.area):
                    continue
                rest = rest.difference(piece)
                links.append((meta, "parallel body within its thickness", left, [f"{parts} parts" if parts else "", f"{dist:.2f} m from the surface"]))
        out[s.nameString()] = [{"meta": m, "how": how, "share": round(piece.area / poly.area, 3), "_poly": piece, "_of": poly,
                                "note": "; ".join(x for x in notes if x)} for m, how, piece, notes in links]
    return out


# ----------------------------------------------------------------------------------------------- spaces

def space_links(project, osm) -> dict[str, list[dict]] | None:
    """{space name: [{meta, how, share, note}]}; None without spaces.json."""
    from bim2osm.layout import from_programme

    f = project.root / p if (p := (from_programme(project.cfg) or {}).get("spaces")) else \
        plans_of(project.work) / "ifcplan" / "spaces.json"
    names_f = schema_of(project.work) / "levels.json"
    if not f.exists():
        return None
    level_of = {r["space"]: r["level"] for r in (json.loads(names_f.read_text()).get("names") or [])} if names_f.exists() else {}
    meta_f = plans_of(project.work) / "ifcplan" / "ifcplan.json"
    source = Path((project.cfg.get("ifcplan") or {}).get("ifc") or (json.loads(meta_f.read_text()).get("ifc", "") if meta_f.exists() else "")).name
    ifc: dict[str, list] = {}
    for x in json.loads(f.read_text()):
        if x.get("polygon") and x.get("kind") in ("room", "vertical"):
            ifc.setdefault(x["level"], []).append((x, Polygon(x["polygon"]).buffer(0)))
    for level, items in ifc.items():  # spaces.json has outlines without holes: a room inside a larger one is cut out
        ifc[level] = [(x, q.difference(unary_union([o for y, o in items if y is not x and o.area < q.area
                                                    and o.intersection(q).area >= 0.9 * o.area]))) for x, q in items]
    row_of = None
    try:
        from bim2osm.naming import programme_lookup

        row_of = programme_lookup(project)
    except (OSError, KeyError, ValueError):
        pass
    spaces = {}
    for sp in osm.getSpaces():
        t = sp.transformation()
        spaces[sp.nameString()] = unary_union([Polygon([(v.x(), v.y()) for v in t * s.vertices()]).buffer(0)
                                               for s in sp.surfaces() if s.surfaceType() == "Floor"])
    holders: dict[str, list[str]] = {}
    out: dict[str, list[dict]] = {}
    for name, fp in spaces.items():
        got = []
        for x, q in ifc.get(level_of.get(name, ""), []):
            both = fp.intersection(q).area
            if not both or not q.area or not fp.area:
                continue
            within, covers = both / q.area, both / fp.area
            if within >= 0.5 or covers >= 0.5:
                got.append((x, within, covers))
                holders.setdefault(x["guid"], []).append(name)
        out[name] = [{"meta": {"ifc_guid": x["guid"], "ifc_id": "", "ifc_class": "IfcSpace",
                               "ifc_name": f"{x['name']} {x.get('long_name') or ''}".strip(), "ifc_type": x.get("object_type") or "",
                               "source_file": source},
                      "how": "IfcSpace in the space" if within >= 0.5 else "the space is a part of the IfcSpace",
                      "share": round(covers, 3), "note": "", "_x": x} for x, within, covers in got]
    for name, links in out.items():
        for ln in links:
            x = ln.pop("_x")
            notes = []
            row = row_of(x)[0] if row_of else None
            if row:
                notes.append(f"programme {row.get('id', '')} {row.get('display_name', '')}".strip())
            elif row_of:
                notes.append("not a room of the approved programme")
            if len(links) > 1:
                notes.append(f"compound: {len(links)} IfcSpaces")
            others = [h for h in holders[x["guid"]] if h != name]
            if others:
                notes.append("IfcSpace split by the modeller, also in " + ", ".join(sorted(others)))
            ln["note"] = "; ".join(notes)
    return out


# ----------------------------------------------------------------------------------------------- openings and shades

def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def opening_links(osm, b: Path, parents: dict) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """({subsurface name: links}, {subsurface name: reason}) from openings-source.json."""
    data = _read_json(b / "openings-source.json", None)
    links: dict[str, list[dict]] = {}
    why: dict[str, str] = {}
    if data is None or any(r.get("status") == "compiled" and FINAL not in r for r in data.get("records", [])):
        key = "opening" if data is None and not (b / "openings-source.csv").exists() else "opening_old"
        return links, {s.nameString(): REASONS[key] for s in osm.getSubSurfaces()}
    boxes = {}
    for s in osm.getSubSurfaces():
        if s.space().is_initialized():
            z = [p.z() for p in (s.space().get().transformation() * s.vertices())]
            boxes[s.nameString()] = (min(z), max(z))
    for r in data.get("records", []):
        names = [n for n in r.get(FINAL) or [] if n]
        if not r.get("ifc_guid"):
            why.update({n: r.get("why") or REASONS["opening_hand"] for n in names})
            continue
        if r.get("elements"):  # inventory: each subsurface with the elements it shows
            el = {e["ifc_id"]: e for e in r["elements"]}
            for n in names:
                got = [(el[ln["ifc_id"]], ln["share"]) for ln in r.get("links", []) if ln.get("osm_name") == n]
                how = "placed from the IFC element" if len(r["elements"]) == 1 else f"placed from {len(r['elements'])} joined IFC elements"
                whole: dict = {}
                for e, share in got:
                    note = [r.get("why") or ""]
                    if e.get("parent_id"):
                        whole.setdefault((e["source_file"], e["parent_id"]), []).append(share)
                        note.append(f"part of curtain wall {e.get('parent') or ''}".strip())
                    if len(names) > 1:
                        note.append(f"one of {len(names)} pieces")
                    links.setdefault(n, []).append({"meta": e, "how": how, "share": share, "note": "; ".join(x for x in note if x)})
                for k, shares in whole.items():
                    if k in parents:
                        links[n].append({"meta": parents[k], "how": "curtain wall of the panels placed here",
                                         "share": round(min(1.0, sum(shares)), 3), "note": f"{len(shares)} parts"})
        else:  # one rectangle per element
            meta = {"ifc_guid": r["ifc_guid"], "ifc_id": r["ifc_id"], "ifc_class": r.get("ifc_class", ""), "ifc_name": r.get("name", ""),
                    "ifc_type": r.get("ifc_type", ""), "source_file": r.get("source_file", "")}
            for n in names:
                note = [r.get("why") or "", f"one of {len(names)} pieces" if len(names) > 1 else "",
                        f"{len(r['ifc_parts'])} panels" if r.get("ifc_parts") else ""]
                share = 1.0
                if r["host"] == "wall" and n in boxes:
                    z0, z1 = boxes[n]
                    share = max(0.0, min(z1, r["z_max_m"]) - max(z0, r["z_min_m"])) / ((z1 - z0) or 1.0)
                links.setdefault(n, []).append({"meta": meta, "how": f"placed from the IFC element ({r.get('source_geometry', '')})",
                                                "share": round(share, 3), "note": "; ".join(x for x in note if x)})
    for s in osm.getSubSurfaces():
        if s.nameString() not in links:
            why.setdefault(s.nameString(), REASONS["opening_hand"])
    return links, why


def shade_links(osm, b: Path) -> tuple[dict[str, list[dict]], dict[str, str]]:
    """({shading surface name: links}, {name: reason}) from shading-source.json."""
    data = _read_json(b / "shading-source.json", [])
    old = any("osm_shades" not in r for r in data)
    parts = {e["ifc_guid"]: len(e["parts"]) for r in data for e in r.get("elements") or [] if e.get("parts")}
    links: dict[str, list[dict]] = {}
    for r in data:
        els = r.get("elements") or []
        for n in r.get("osm_shades") or []:
            for e in els:
                note = [f"one of {len(els)} members of the device" if len(els) > 1 else "",
                        f"{parts[e['ifc_guid']]} parts (shading-source.json)" if e["ifc_guid"] in parts else ""]
                links.setdefault(n, []).append({"meta": e, "how": f"shade of the IFC element ({r['kind']})",
                                                "share": 1.0 if len(els) == 1 else "", "note": "; ".join(x for x in note if x)})
    why = {}
    for g in osm.getShadingSurfaceGroups():
        for s in g.shadingSurfaces():
            n = s.nameString()
            if n in links:
                continue
            key = ("shade_hand" if n.startswith("Hand shade") or g.nameString() == "Hand-edited shading" else
                   "shade_site" if g.shadingSurfaceType() == "Site" else "shade_old" if old and n.startswith("IFC-") else "shade")
            why[n] = REASONS[key]
    return links, why


# ----------------------------------------------------------------------------------------------- the table

def rows(project, osm) -> tuple[list[dict], dict]:
    """The rows of mapping.csv for an OSM, and a summary."""
    b = schema_of(project.work)
    elements = cached_inventory(project)
    has_ifc = bool(_source_paths(project))
    parents = _Parents(project, elements).by_id if elements else {}
    op, op_why = opening_links(osm, b, parents)
    sh, sh_why = shade_links(osm, b)
    sp = space_links(project, osm)
    shade_guids = {e["meta"]["ifc_guid"] for links in sh.values() for e in links}
    su = surface_links(osm, elements, parents, shade_guids) if elements else {}
    out: list[dict] = []

    def add(base: dict, links: list[dict], why: str) -> None:
        for ln in links or [{"meta": {}, "how": "none", "share": "", "note": why}]:
            out.append({**base, **{k: ln["meta"].get(k, "") for k in COLUMNS if k.startswith("ifc_") or k == "source_file"},
                        "how": ln["how"], "share": ln["share"], "note": ln["note"]})

    def place(space) -> dict:
        if space is None:
            return {"space": "", "storey": ""}
        st = space.buildingStory()
        return {"space": space.nameString(), "storey": st.get().nameString() if st.is_initialized() else ""}

    for s in sorted(osm.getSpaces(), key=lambda s: s.nameString()):
        base = {"osm_object": "Space", "osm_name": s.nameString(), "osm_handle": str(s.handle()), **place(s),
                "surface_type": "", "boundary": "", "osm_area_m2": round(s.floorArea(), 3)}
        add(base, (sp or {}).get(s.nameString(), []), REASONS["space" if sp is not None else "no_spaces" if has_ifc else "no_ifc"])
    explained: dict[str, list] = {}
    for s in sorted(osm.getSurfaces(), key=lambda s: s.nameString()):
        n, kind, bc = s.nameString(), s.surfaceType(), s.outsideBoundaryCondition()
        base = {"osm_object": "Surface", "osm_name": n, "osm_handle": str(s.handle()),
                **place(s.space().get() if s.space().is_initialized() else None),
                "surface_type": kind, "boundary": bc, "osm_area_m2": round(s.netArea(), 3)}
        links = su.get(n, [])
        if bc == "Surface":
            key = "air" if s.isAirWall() else "interior_slab" if kind != "Wall" else "interior_wall"
        else:
            key = {"Wall": "wall", "Floor": "floor"}.get(kind, "roof")
        if not elements and key not in ("air", "interior_slab"):
            key = "no_inventory" if has_ifc else "no_ifc"
        add(base, links, REASONS[key])
        area = unary_union([ln["_poly"] for ln in links]).area if links else 0.0
        c = explained.setdefault(f"{kind} {bc}", [0, 0, 0.0, 0.0])
        c[0] += 1
        c[1] += bool(links)
        c[2] += s.netArea()
        c[3] += area
    for s in sorted(osm.getSubSurfaces(), key=lambda s: s.nameString()):
        n, host = s.nameString(), s.surface().get() if s.surface().is_initialized() else None
        base = {"osm_object": "SubSurface", "osm_name": n, "osm_handle": str(s.handle()),
                **place(s.space().get() if s.space().is_initialized() else None), "surface_type": s.subSurfaceType(),
                "boundary": host.outsideBoundaryCondition() if host else "", "osm_area_m2": round(s.grossArea(), 3)}
        add(base, op.get(n, []), op_why.get(n, REASONS["opening"]))
    for g in osm.getShadingSurfaceGroups():
        for s in sorted(g.shadingSurfaces(), key=lambda s: s.nameString()):
            base = {"osm_object": "ShadingSurface", "osm_name": s.nameString(), "osm_handle": str(s.handle()),
                    **place(g.space().get() if g.space().is_initialized() else None), "surface_type": g.shadingSurfaceType(),
                    "boundary": "", "osm_area_m2": round(s.grossArea(), 3)}
            add(base, sh.get(s.nameString(), []), sh_why.get(s.nameString(), REASONS["shade"]))
    objects: dict[str, dict] = {}
    none: dict[str, int] = {}
    for kind in ("Space", "Surface", "SubSurface", "ShadingSurface"):
        mine = [r for r in out if r["osm_object"] == kind]
        objects[kind] = {"objects": len({r["osm_handle"] for r in mine}), "with_guid": len({r["osm_handle"] for r in mine if r["ifc_guid"]})}
    for r in out:
        if not r["ifc_guid"]:
            none[r["note"]] = none.get(r["note"], 0) + 1
    return out, {"rows": len(out), "objects": objects, "without_origin": none,
                 "surfaces": {k: {"surfaces": c[0], "with_guid": c[1], "net_m2": round(c[2], 1), "explained_m2": round(c[3], 1)}
                              for k, c in sorted(explained.items())}}


def write(project, osm_path: Path | None = None) -> dict:
    """``work/B/mapping.csv`` of the compiled OSM (called by ``deliver``)."""
    import openstudio

    path = Path(osm_path) if osm_path else schema_of(project.work) / "building.osm"
    loaded = openstudio.model.Model.load(openstudio.path(str(path)))
    table, summary = rows(project, loaded.get()) if loaded.is_initialized() else ([], {"rows": 0, "objects": {}, "without_origin": {}, "surfaces": {}})
    out = schema_of(project.work) / "mapping.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as fh:  # BOM: Excel opens UTF-8 correctly
        w = csv.DictWriter(fh, COLUMNS)
        w.writeheader()
        w.writerows(table)
    return {"path": out, **summary}


# ----------------------------------------------------------------------------------------------- reading it

class IfcMap:
    """Both directions of mapping.csv. ``osm(name or handle)`` -> rows with an IFC element; ``ifc(guid)`` -> rows of the
    OSM objects (a part of a curtain-wall screen gives the shades of its curtain wall); ``reason(name or handle)`` ->
    why an object has none. Empty (``available`` False) for a project delivered before the file existed."""

    def __init__(self, table: list[dict], parts: dict[str, str] | None = None, path: Path | None = None):
        self.rows, self.path, self.available = table, path, path is not None
        self._parts = parts or {}  # GUID of a part -> GUID of its curtain wall
        self._osm: dict[str, list[dict]] = {}
        self._why: dict[str, str] = {}
        self._ifc: dict[str, list[dict]] = {}
        for r in table:
            for key in (r["osm_name"], r["osm_handle"]):
                if r["ifc_guid"]:
                    self._osm.setdefault(key, []).append(r)
                else:
                    self._why[key] = r["note"]
            if r["ifc_guid"]:
                self._ifc.setdefault(r["ifc_guid"], []).append(r)

    def osm(self, name: str, handle: str | None = None) -> list[dict]:
        """By name or handle; with both, the handle wins (an object renamed by hand keeps its handle)."""
        return self._osm.get(handle or "") or self._osm.get(name, [])

    def ifc(self, guid: str) -> list[dict]:
        return self._ifc.get(guid) or self._ifc.get(self._parts.get(guid, ""), [])

    def reason(self, name: str, handle: str | None = None) -> str:
        return self._why.get(handle or "") or self._why.get(name, "")


def load(project, path: Path | None = None) -> IfcMap:
    """The map of a project: ``path`` (a mapping.csv), else the compile's, else the latest F3.1 revision, else the
    delivery folder. Use the one that goes with the OSM you read: the names are of that compile."""
    lay = project.layout
    rev = lay.latest_revision("3.1") if lay.v1 else None
    folders = [schema_of(project.work), schema_of(lay.compile_copy / lay.work.name), rev, project.root / "delivery"]
    f = Path(path) if path else next((d / "mapping.csv" for d in folders if d and (d / "mapping.csv").exists()), None)
    if f is None or not f.exists():
        return IfcMap([])
    with f.open(newline="", encoding="utf-8-sig") as fh:
        table = list(csv.DictReader(fh))
    r23 = lay.latest_revision("2.3") if lay.v1 else None
    parts = {}
    for d in [f.parent, *folders, r23]:
        if d and (d / "shading-source.json").exists():
            for r in _read_json(d / "shading-source.json", []):
                for e in r.get("elements") or []:
                    parts.update(dict.fromkeys(e.get("parts") or [], e["ifc_guid"]))
            break
    return IfcMap(table, parts, f)
