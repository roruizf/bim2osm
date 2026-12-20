"""Route `ifc-areas`: envelope from an IFC area boundary (IfcSpace) + heights from IfcBuildingStorey.

Never reads the reference OSM. Writes, under <project>/draft/:
  draft.dfjson      Dragonfly model (one plate per extracted level)
  provenance.json   source hashes, IFC ids, frame (shift, north axis), simplifications
  unresolved.json   what the IFC does not resolve, declared instead of completed
  area_hints.json   other area boundaries brought into the envelope frame (hypothesis, not geometry)
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, mapping

from bim2osm import engine, ifc
from bim2osm.dwg import sha256
from bim2osm.layout import config_path

from .layout import model_name

COLINEAR_TOLERANCE = 0.05  # m, G2


@dataclass
class Project:
    root: Path
    cfg: dict

    @classmethod
    def load(cls, root: Path) -> Project:
        project = cls(root, json.loads(config_path(root).read_text()))
        from bim2osm.ingest import changed_inputs

        for line in changed_inputs(root):  # a source input changed after ingest
            print(f"WARNING input changed: {line}", file=sys.stderr)
        return project

    def path(self, key: str) -> Path:
        return self.root / self.cfg[key]

    @property
    def layout(self):
        from bim2osm.layout import Layout

        return Layout(self.root, int(self.cfg.get("layout", 0)))

    @property
    def work(self) -> Path:
        """Machine intermediates: `work/` (format 0) or `_work/` (format 1, bim2osm.layout)."""
        return self.layout.work

    @property
    def draft_dir(self) -> Path:
        return self.root / "draft"


def _remove_colinear(poly: Polygon, tol: float) -> tuple[Polygon, list[list[float]]]:
    """Drop vertices whose removal moves the outline less than `tol`; return removed vertices."""
    pts = [tuple(p) for p in poly.exterior.coords[:-1]]
    removed = []
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            if LineString([a, c]).distance(Point(b)) < tol:
                removed.append([round(b[0], 4), round(b[1], 4)])
                del pts[i]
                changed = True
                break
    return Polygon(pts), removed


def _shift_into(area: Polygon, envelope: Polygon, grid: tuple[float, float]) -> tuple[float, float, float]:
    """Best grid shift (multiples of `grid`) placing `area` inside `envelope`; returns (dx, dy, inside)."""
    best = (0.0, 0.0, -1.0)
    for i in range(-4, 5):
        for j in range(-8, 9):
            dx, dy = i * grid[0], j * grid[1]
            inside = affinity.translate(area, dx, dy).intersection(envelope).area / area.area
            if inside > best[2]:
                best = (dx, dy, inside)
    return best


def extract_ifc_areas(project: Project) -> dict:
    cfg = project.cfg
    ifc_path = project.path("ifc")
    f = ifc.open_ifc(ifc_path)
    levels = {s.name: s for s in ifc.storeys(f)}
    areas = ifc.area_footprints(f)
    by_name = {a.long_name: a for a in areas}

    env = by_name[cfg["envelope_area"]]
    base, top = levels[cfg["base_storey"]], levels[cfg["top_storey"]]
    if env.polygon.geom_type != "Polygon" or len(env.polygon.interiors):
        raise ValueError(f"envelope {env.long_name!r} is not a simple polygon")

    simplified, removed = _remove_colinear(env.polygon, COLINEAR_TOLERANCE)
    shift = (-simplified.bounds[0], -simplified.bounds[1])  # local origin at min corner
    outline = affinity.translate(simplified, *shift)
    if not outline.exterior.is_ccw:
        outline = Polygon(list(outline.exterior.coords)[::-1])

    plate = engine.Plate(
        name="L0", polygon=[(round(x, 4), round(y, 4)) for x, y in outline.exterior.coords[:-1]],
        floor_z=0.0, floor_to_floor=round(top.elevation - base.elevation, 4),
        ground_contact=True, top_exposed=True,
    )
    model = engine.to_dragonfly([plate], name=model_name(project.root))
    model.user_data = {"north_axis": round(env.north_axis, 4), "route": "ifc-areas"}

    out = project.draft_dir
    out.mkdir(parents=True, exist_ok=True)
    (out / "draft.dfjson").write_text(json.dumps(model.to_dict()))

    provenance = {
        "route": "ifc-areas",
        "inputs": {"ifc": {"path": str(ifc_path.relative_to(project.root)), "sha256": sha256(ifc_path)}},
        "frame": {
            "source": f"local coordinates of IfcSpace {env.guid}",
            "shift_to_local_origin": [round(v, 4) for v in shift],
            "north_axis_deg": round(env.north_axis, 4),
            "north_axis_note": "clockwise from IFC TrueNorth to local +Y; grid convergence not applied",
        },
        "plates": [{
            "name": plate.name,
            "polygon_source": {"ifc_entity": "IfcSpace", "guid": env.guid, "name": env.name,
                               "long_name": env.long_name, "area_m2": round(env.polygon.area, 2)},
            "floor_z": {"value": 0.0, "source": f"IfcBuildingStorey {base.name!r} ({base.guid})",
                        "elevation": base.elevation},
            "floor_to_floor": {"value": plate.floor_to_floor,
                               "source": f"IfcBuildingStorey {top.name!r} ({top.guid}) - base",
                               "elevation": top.elevation},
            "simplification": {"colinear_tolerance_m": COLINEAR_TOLERANCE, "removed_vertices": removed,
                               "area_before": round(env.polygon.area, 4),
                               "area_after": round(outline.area, 4)},
            "engine_notes": plate.notes,
            "confidence": "high: polygon is the IFC area boundary itself",
        }],
    }
    (out / "provenance.json").write_text(json.dumps(provenance, indent=2, ensure_ascii=False))

    grid = tuple(cfg.get("area_grid", (500.0, 250.0)))
    hints = []
    for a in areas:
        if a is env:
            continue
        dx, dy, inside = _shift_into(a.polygon, env.polygon, grid)
        poly = affinity.translate(affinity.translate(a.polygon, dx, dy), *shift)
        hints.append({"long_name": a.long_name, "guid": a.guid, "area_m2": round(a.polygon.area, 2),
                      "grid_shift": [dx, dy], "inside_envelope": round(inside, 4),
                      "polygon": mapping(poly)})
    (out / "area_hints.json").write_text(json.dumps({
        "status": "hypothesis",
        "why": f"area boundaries are laid out on a {grid[0]:g} x {grid[1]:g} m grid away from the "
               "envelope; shifting by grid multiples puts each inside it. Not geometry of the model.",
        "hints": hints}, indent=2, ensure_ascii=False))

    unresolved = []
    for s in levels.values():
        if base.elevation < s.elevation < top.elevation:
            unresolved.append({"what": f"intermediate level {s.name!r} at {s.elevation:.2f} m",
                               "why": "no located area boundary for it; walls/slabs exist in the IFC",
                               "next": "split_vertical / interior floor operations (E4/E5)"})
    walls = ifc.wall_placements(f)
    if len(walls):
        m = env.placement
        env_world = affinity.affine_transform(
            env.polygon, [m[0, 0], m[0, 1], m[1, 0], m[1, 1], m[0, 3], m[1, 3]])
        wc = walls.mean(axis=0)
        offset = [round(float(wc[0] - env_world.centroid.x), 1), round(float(wc[1] - env_world.centroid.y), 1)]
        unresolved.append({"what": "IfcSpace area boundaries are displaced from the physical walls",
                           "measured": {"wall_centroid_minus_envelope_centroid_m": offset},
                           "why": "irrelevant for the envelope shape; matters to place IFC walls/windows",
                           "next": "estimate the translation in E6/E7"})
    unresolved.append({"what": "roof height simplified to one value",
                       "measured": {"floor_to_floor_m": plate.floor_to_floor},
                       "why": f"top taken from storey {top.name!r}; real roof slabs vary in height",
                       "next": "G2 / modeller"})
    (out / "unresolved.json").write_text(json.dumps(unresolved, indent=2, ensure_ascii=False))
    return {"plate": plate, "provenance": provenance, "unresolved": unresolved, "hints": hints}


def extract_polygon(project: Project) -> dict:
    """Route `polygon`: the envelope is given as a polygon file (traced by a person, or from another
    source), in the plan's own frame; heights from project.json. Route C's input."""
    cfg = project.cfg
    env_cfg = cfg["envelope"]
    path = project.root / env_cfg["file"]
    pts = read_envelope(path)
    poly = Polygon(pts)
    if not poly.is_valid:
        raise ValueError(f"{path.name}: envelope polygon is not valid")
    plate = engine.Plate(name=env_cfg.get("plate", "L0"), polygon=pts,
                         floor_z=float(env_cfg.get("floor_z", 0.0)),
                         floor_to_floor=float(env_cfg["floor_to_floor"]),
                         ground_contact=bool(env_cfg.get("ground_contact", True)),
                         top_exposed=bool(env_cfg.get("top_exposed", True)))
    model = engine.to_dragonfly([plate], name=model_name(project.root))
    model.user_data = {"north_axis": float(env_cfg.get("north_axis", 0.0)), "route": "polygon"}
    out = project.draft_dir
    out.mkdir(parents=True, exist_ok=True)
    (out / "draft.dfjson").write_text(json.dumps(model.to_dict()))
    provenance = {"route": "polygon",
                  "inputs": {"envelope": {"path": env_cfg["file"], "sha256": sha256(path)}},
                  "plates": [{"name": plate.name, "area_m2": round(poly.area, 2),
                              "vertices": len(pts), "engine_notes": plate.notes,
                              "floor_to_floor": {"value": plate.floor_to_floor,
                                                 "source": env_cfg.get("floor_to_floor_source",
                                                                       "assumed")}}]}
    (out / "provenance.json").write_text(json.dumps(provenance, indent=2, ensure_ascii=False))
    unresolved = [] if env_cfg.get("floor_to_floor_source") else [
        {"what": "floor_to_floor is an assumption", "measured": {"value": plate.floor_to_floor},
         "next": "measure from sections / modeller"}]
    (out / "unresolved.json").write_text(json.dumps(unresolved, indent=2))
    (out / "area_hints.json").write_text(json.dumps({"status": "none", "hints": []}))
    return {"plate": plate, "provenance": provenance, "unresolved": unresolved, "hints": []}


WALL_LIKE_LAYERS = ("*WALL*", "*GLAZ*", "*CURT*", "*DOOR*", "*WIND*", "*MURO*", "*PARED*", "*PAREDE*")


def silhouette(dxf: Path, line_buffer: float = 0.15) -> tuple[Polygon, dict]:
    """Outer outline of a floor plan: wall-like linework (wall/glazing/door layers when the drawing has
    them, otherwise everything but references/annotation), window and door blocks expanded so openings
    do not break the facade, thickened, merged, holes filled. Setbacks are kept (envelope)."""
    from fnmatch import fnmatch

    import ezdxf
    from ezdxf import path as ezpath
    from shapely.geometry import LineString, MultiPolygon
    from shapely.ops import unary_union

    from bim2osm.review import NON_WALL_LAYERS

    doc = ezdxf.readfile(dxf)
    names = {layer.dxf.name.upper() for layer in doc.layers} | \
        {e.dxf.get("layer", "0").upper() for e in doc.modelspace()}
    has_wall_layers = any(fnmatch(n, p) for n in names for p in WALL_LIKE_LAYERS)

    def wanted(layer: str) -> bool:
        layer = layer.upper()
        if has_wall_layers:
            return any(fnmatch(layer, p) for p in WALL_LIKE_LAYERS)
        return not any(fnmatch(layer, p) for p in NON_WALL_LAYERS)

    segments = []

    def take(e, parent_ok=False):
        if e.dxftype() in ("HATCH", "MTEXT", "TEXT", "SOLID", "POINT", "ATTRIB", "ATTDEF"):
            return
        if e.dxftype() == "INSERT":
            ok = parent_ok or wanted(e.dxf.layer)
            for v in e.virtual_entities():
                take(v, ok)
            return
        if not (parent_ok or wanted(e.dxf.get("layer", "0"))):
            return
        try:
            pts = [(p.x, p.y) for p in ezpath.make_path(e).flattening(0.05)]
        except (TypeError, ValueError, AttributeError):
            return
        if len(pts) >= 2:
            segments.append(LineString(pts))

    for e in doc.modelspace():
        take(e)
    blob = unary_union([s.buffer(line_buffer, cap_style="square") for s in segments])
    parts = list(blob.geoms) if isinstance(blob, MultiPolygon) else [blob]
    outer = max(parts, key=lambda g: Polygon(g.exterior).area)
    sil = Polygon(outer.exterior).buffer(-line_buffer, join_style="mitre").buffer(0)
    if isinstance(sil, MultiPolygon):
        sil = max(sil.geoms, key=lambda g: g.area)
    sil = Polygon(sil.exterior).simplify(0.05)
    return sil, {"wall_layers_used": has_wall_layers, "segments": len(segments),
                 "line_buffer_m": line_buffer, "pieces_ignored": len(parts) - 1}


def write_envelope_dxf(path: Path, poly: Polygon) -> None:
    import ezdxf

    doc = ezdxf.new("R2010", setup=True)
    doc.units = ezdxf.units.M
    doc.layers.add("ENVELOPE", color=1)
    doc.modelspace().add_lwpolyline(list(poly.exterior.coords)[:-1], close=True,
                                    dxfattribs={"layer": "ENVELOPE"})
    doc.saveas(path)


def read_envelope(path: Path) -> list[tuple[float, float]]:
    """Envelope from a JSON point list or a DXF (closed outline on layer ENVELOPE; LINEs exported
    by SketchUp are chained)."""
    if path.suffix.lower() == ".dxf":
        from bim2osm.cuts import read_cut_lines

        loops = [c for c in read_cut_lines(path, "ENVELOPE") if c["closed"]]
        if len(loops) != 1:
            raise ValueError(f"{path.name}: expected one closed outline on layer ENVELOPE, got {len(loops)}")
        return [tuple(p) for p in loops[0]["points"]]
    pts = [tuple(p) for p in json.loads(path.read_text())]
    return pts[:-1] if pts[0] == pts[-1] else pts


def extract_silhouette(project: Project) -> dict:
    """Route `silhouette`: one volume per floor = the outline of the plan (D1/D16 root). Writes the
    envelope also as envelope.dxf (layer ENVELOPE) so a person can correct it and switch the project
    to route `polygon` with that file."""
    env_cfg = project.cfg["envelope"]
    plan = project.root / project.cfg["dwg_backdrop"][env_cfg.get("plate", "L0")]
    poly, info = silhouette(plan, float(env_cfg.get("line_buffer", 0.15)))
    work = project.work / "envelope"
    work.mkdir(parents=True, exist_ok=True)
    (work / "silhouette.json").write_text(json.dumps([list(c) for c in poly.exterior.coords[:-1]]))
    write_envelope_dxf(work / "silhouette.dxf", poly)
    env_cfg = {**env_cfg, "file": str((work / "silhouette.json").relative_to(project.root)), "frame": "backdrop"}
    result = extract_polygon(Project(project.root, {**project.cfg, "envelope": env_cfg}))
    prov = result["provenance"]
    prov["route"] = "silhouette"
    prov["silhouette"] = {**info, "plan": str(plan.relative_to(project.root)), "sha256": sha256(plan),
                          "editable": str((work / "silhouette.dxf").relative_to(project.root))}
    (project.draft_dir / "provenance.json").write_text(json.dumps(prov, indent=2, ensure_ascii=False))
    return result
