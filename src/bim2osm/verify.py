"""Compare a draft with a reference OSM (verification only: nothing flows back into the draft).

Footprint: rigid fit (rotation + translation, no scale or mirror) of each draft plate against the
union of the reference's Ground floors, trying every cyclic vertex correspondence; residuals, IoU,
area. Also: north axis, plate height vs reference space heights.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from bim2osm import baseline
from bim2osm.layout import schema_of

FIT_RESIDUAL_MAX = 0.05  # m (G2 proposal accepted 2026-10-29)
AREA_TOLERANCE = 0.005  # relative, per level (G2)


def reference_footprint(osm_model) -> Polygon:
    floors = []
    for s in osm_model.getSurfaces():
        if s.surfaceType() == "Floor" and s.outsideBoundaryCondition() == "Ground":
            t = s.space().get().transformation()
            floors.append(Polygon([(v.x(), v.y()) for v in t * s.vertices()]))
    fp = unary_union(floors).buffer(0.01, join_style="mitre").buffer(-0.01, join_style="mitre")
    if fp.geom_type != "Polygon":
        fp = max(fp.geoms, key=lambda g: g.area)
    return fp.simplify(0.01)


def rigid_fit(source: Polygon, target: Polygon) -> dict:
    """Best rotation+translation mapping `source` vertices onto `target` vertices (cyclic order)."""
    p = np.array(orient(source).exterior.coords[:-1])
    q = np.array(orient(target).exterior.coords[:-1])
    if len(p) != len(q):
        return {"ok": False, "why": f"vertex count differs: draft {len(p)}, reference {len(q)}"}
    best = None
    for k in range(len(q)):
        qk = np.roll(q, -k, axis=0)
        a, b = p - p.mean(0), qk - qk.mean(0)
        u, _, vt = np.linalg.svd(a.T @ b)
        r = (u @ vt).T
        if np.linalg.det(r) < 0:
            continue
        res = np.linalg.norm(a @ r.T - b, axis=1)
        if best is None or res.max() < best[0]:
            best = (res.max(), r, p.mean(0), qk.mean(0), res)
    if best is None:
        return {"ok": False, "why": "no proper rotation found (mirrored?)"}
    mx, r, pc, qc, res = best
    moved = Polygon((p - pc) @ r.T + qc)
    target = orient(target)
    return {
        "ok": True,
        "rotation_deg": round(math.degrees(math.atan2(r[1, 0], r[0, 0])), 4),
        "translation": [round(float(v), 3) for v in (qc - pc @ r.T)],
        "residual_max_m": round(float(mx), 4),
        "residual_mean_m": round(float(res.mean()), 4),
        "iou": round(moved.intersection(target).area / moved.union(target).area, 6),
    }


def verify(project, reference: Path) -> dict:
    draft = json.loads((project.draft_dir / "draft.dfjson").read_text())
    north_draft = draft.get("user_data", {}).get("north_axis", 0.0)
    ref = baseline.load(reference)
    ref_north = ref.getBuilding().northAxis()
    ref_fp = reference_footprint(ref)
    spaces = baseline.space_rows(ref)

    plates = []
    for building in draft["buildings"]:
        for story in building["unique_stories"]:
            for room in story["room_2ds"]:
                poly = Polygon([tuple(v[:2]) for v in room["floor_boundary"]])
                height = room["floor_to_ceiling_height"]
                fit = rigid_fit(poly, ref_fp)
                ground = [s for s in spaces if abs(s.floor_z - room["floor_height"]) < 0.05]
                heights = sorted({round(s.height, 2) for s in ground})
                area_delta = (poly.area - ref_fp.area) / ref_fp.area
                checks = {
                    "fit_residual": fit.get("ok") and fit["residual_max_m"] <= FIT_RESIDUAL_MAX,
                    "footprint_area": abs(area_delta) <= AREA_TOLERANCE,
                }
                plates.append({
                    "plate": room["identifier"],
                    "draft_area_m2": round(poly.area, 2),
                    "reference_ground_footprint_m2": round(ref_fp.area, 2),
                    "reference_spaces_at_level_floor_area_m2": round(sum(s.floor_area for s in ground), 2),
                    "area_delta_rel": round(area_delta, 6),
                    "fit": fit,
                    "draft_height_m": height,
                    "reference_space_heights_at_level_m": heights,
                    "checks": checks,
                })
    result = {
        "reference": str(reference),
        "tolerances": {"fit_residual_max_m": FIT_RESIDUAL_MAX, "area_rel": AREA_TOLERANCE},
        "north_axis": {"draft": north_draft, "reference": ref_north,
                       "difference_deg": round((north_draft - ref_north) % 360.0, 3)},
        "plates": plates,
        "all_checks_pass": all(all(p["checks"].values()) for p in plates),
    }
    (project.draft_dir / "verify.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    return result


def verify_rooms(project, reference: Path, model_file: str = "applied.dfjson", level_tol: float = 0.05) -> dict:
    """Room-by-room: each reference space (same floor level) vs its best-overlapping model room.

    The reference is brought into the draft frame with the envelope fit of `verify` (rotation must
    be ~0). Reports IoU per space and the count at IoU >= 0.9 / 0.75. Verification only."""
    from shapely.geometry import Polygon as SPolygon
    from shapely.ops import unary_union as union

    fit_doc = json.loads((project.draft_dir / "verify.json").read_text())
    fit = fit_doc["plates"][0]["fit"]
    if not fit.get("ok") or abs(fit["rotation_deg"]) > 0.01:
        raise SystemExit("run `bim2osm verify` first (envelope fit with ~0 rotation needed)")
    tx, ty = fit["translation"]
    data = json.loads((project.draft_dir / model_file).read_text())
    rooms = [(r["identifier"], r["floor_height"], SPolygon([tuple(v[:2]) for v in r["floor_boundary"]]))
             for b in data["buildings"] for s in b["unique_stories"] for r in s["room_2ds"]]
    levels = sorted({round(z, 2) for _, z, _ in rooms})
    ref = baseline.load(reference)
    rows = []
    for sp in ref.getSpaces():
        t = sp.transformation()
        floors = [s for s in sp.surfaces() if s.surfaceType() == "Floor"]
        if not floors:
            continue
        z = min(v.z() for f in floors for v in t * f.vertices())
        if not any(abs(z - lv) <= level_tol for lv in levels):
            continue
        poly = union([SPolygon([(v.x() - tx, v.y() - ty) for v in t * f.vertices()]) for f in floors])
        cands = [(poly.intersection(rp).area / poly.union(rp).area, rid, rp) for rid, rz, rp in rooms
                 if abs(rz - z) <= level_tol]
        iou, rid, rp = max(cands, key=lambda c: c[0])
        rows.append({"space": sp.nameString(),
                     "story": sp.buildingStory().get().nameString() if sp.buildingStory().is_initialized() else "",
                     "level": round(z, 2), "space_area": round(poly.area, 2), "room": rid,
                     "room_area": round(rp.area, 2), "iou": round(iou, 4)})
    rows.sort(key=lambda r: r["iou"])
    result = {"reference": str(reference), "model": model_file, "spaces": len(rows),
              "iou_ge_0.9": sum(r["iou"] >= 0.9 for r in rows),
              "iou_ge_0.75": sum(r["iou"] >= 0.75 for r in rows),
              "mean_iou": round(sum(r["iou"] for r in rows) / max(len(rows), 1), 4),
              "rooms_in_model": len(rooms), "rows": rows}
    (project.draft_dir / "verify_rooms.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    lines = [f"# Rooms vs {Path(reference).name} ({model_file})", "",
             (f"{result['iou_ge_0.9']}/{len(rows)} reference spaces matched with IoU >= 0.9 "
             f"({result['iou_ge_0.75']} with >= 0.75); mean IoU {result['mean_iou']}; "
             f"{len(rooms)} rooms in the model."), "",
             "| reference space | story | level | m² | best room | m² | IoU |", "|---|---|---|---|---|---|---|"]
    lines += [f"| {r['space']} | {r['story']} | {r['level']} | {r['space_area']} | {r['room']} | "
              f"{r['room_area']} | {r['iou']:.3f} |" for r in rows]
    (project.draft_dir / "verify_rooms.md").write_text("\n".join(lines) + "\n")
    return result


# ---------------------------------------------------------------- floor areas against a reference OSM

def floor_polygons(osm) -> dict[str, dict]:
    """Per space: the union of its drawn Floor surfaces in world coordinates, its floor level and, for information
    only, `Space.floorArea()` (it counts every floor surface, overlaps and duplicates included, and reference models
    may carry a value nobody checked: never the measure here)."""
    out = {}
    for sp in osm.getSpaces():
        t = sp.transformation()
        polys, zs = [], []
        for s in sp.surfaces():
            if s.surfaceType() != "Floor":
                continue
            pts = [t * v for v in s.vertices()]
            p = Polygon([(v.x(), v.y()) for v in pts]).buffer(0)
            if p.area > 1e-6:
                polys.append(p)
                zs.append(min(v.z() for v in pts))
        if polys:
            out[sp.nameString()] = {"poly": unary_union(polys), "z": round(min(zs), 3),
                                    "story": sp.buildingStory().get().nameString() if sp.buildingStory().is_initialized() else "",
                                    "floor_area_field": round(sp.floorArea(), 2)}
    return out


def floor_areas(project, reference: Path, model: Path | None = None, z_tol: float = 0.05, tol_pct: float = 2.0) -> dict:
    """Each reference space against the model space it overlaps most at the same floor level, by drawn floor
    polygons. Writes work/B/verify-floor-areas.json and .md. Comparison only."""
    model = model or schema_of(project.work) / "building.osm"
    ours, ref = floor_polygons(baseline.load(model)), floor_polygons(baseline.load(reference))
    rows = []
    for name, r in sorted(ref.items(), key=lambda kv: (kv[1]["z"], kv[0])):
        cands = [(r["poly"].intersection(m["poly"]).area / r["poly"].union(m["poly"]).area, mn, m)
                 for mn, m in ours.items() if abs(m["z"] - r["z"]) <= z_tol and r["poly"].intersects(m["poly"])]
        iou, mn, m = max(cands, key=lambda c: c[0], default=(0.0, "", None))
        ra = r["poly"].area
        ma = m["poly"].area if m else None
        rows.append({"reference_space": name, "story": r["story"], "z": r["z"], "reference_floor_m2": round(ra, 2),
                     "reference_floorArea_field_m2": r["floor_area_field"],
                     "field_vs_polygon_pct": round(100 * (r["floor_area_field"] - ra) / ra, 1) if ra else None,
                     "model_space": mn, "model_floor_m2": round(ma, 2) if ma is not None else None,
                     "iou": round(iou, 3), "delta_pct": round(100 * (ma - ra) / ra, 1) if ma is not None and ra else None})
    zs: list[float] = []
    for z in sorted({r["z"] for r in ref.values()} | {m["z"] for m in ours.values()}):
        if not zs or z - zs[-1] > z_tol:  # one row per floor level
            zs.append(z)
    levels = {}
    for z in zs:
        ra = sum(r["poly"].area for r in ref.values() if abs(r["z"] - z) <= z_tol)
        ma = sum(m["poly"].area for m in ours.values() if abs(m["z"] - z) <= z_tol)
        levels[f"{z:.2f}"] = {"reference_m2": round(ra, 2), "model_m2": round(ma, 2),
                              "delta_pct": round(100 * (ma - ra) / ra, 2) if ra else None}
    result = {"reference": str(reference), "model": str(model), "basis": "drawn Floor polygons (Space.floorArea not used)",
              "tolerance_pct": tol_pct, "levels": levels, "spaces": rows,
              "unmatched": [r["reference_space"] for r in rows if not r["model_space"]],
              "beyond_tolerance": [r["reference_space"] for r in rows if r["delta_pct"] is not None and abs(r["delta_pct"]) > tol_pct],
              "field_differs": [r["reference_space"] for r in rows if r["field_vs_polygon_pct"] and abs(r["field_vs_polygon_pct"]) > 0.5]}
    out = schema_of(project.work)
    out.mkdir(parents=True, exist_ok=True)
    (out / "verify-floor-areas.json").write_text(json.dumps(result, indent=1, ensure_ascii=False))
    lines = [f"# Floor areas against {Path(reference).name}", "", f"Basis: {result['basis']}. Comparison only.", "",
             "| Floor z | Reference m² | Model m² | Δ % |", "|---|---|---|---|"]
    lines += [f"| {z} | {v['reference_m2']} | {v['model_m2']} | {v['delta_pct']} |" for z, v in levels.items()]
    lines += ["", "| Reference space | Story | Floor polygon m² | floorArea field m² | Model space | Model m² | IoU | Δ % |",
              "|---|---|---|---|---|---|---|---|"]
    lines += [f"| {r['reference_space']} | {r['story']} | {r['reference_floor_m2']} | {r['reference_floorArea_field_m2']} | "
              f"{r['model_space'] or '—'} | {r['model_floor_m2'] if r['model_floor_m2'] is not None else '—'} | {r['iou']} | "
              f"{r['delta_pct'] if r['delta_pct'] is not None else '—'} |" for r in rows]
    (out / "verify-floor-areas.md").write_text("\n".join(lines) + "\n")
    return result
