"""Stage B: from the normalized plan (stage A, work/A/levels.json) to the energy-model
schema (work/B/: one DXF per level with layers B2O_ENVELOPE, B2O_EXTRA, B2O_VERTICAL, plus
levels.json), then stage C: compile to OSM and compare with a reference.

project.json:
  "levels": [{"name": "N-1", "height": 4.5}, {"name": "N1", "height": 3.2}, ...]   bottom to top
  "base_floor": "N1"
  "include_labels": ["Interior porteria"]     separate areas (stage A `labelled`) to model as volumes
  "schema": {"ortho_deg": 3, "simplify_width": 0.7, "vw_min_area": 0.5, "align_tol": 0.5}
"""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

from shapely import affinity
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from bim2osm import stable_osm
from bim2osm.layout import model_name, plans_of, schema_of
from bim2osm.stable_osm import by_name
from bim2osm.stack import (
    MAX_AREA_CHANGE,
    _clean,
    align_to,
    compile_floors,
    iou,
    simplify_outline,
    visvalingam,
)


def principal_angle(poly: Polygon) -> float:
    """Dominant direction (deg, mod 90) weighted by edge length."""
    acc: dict[int, float] = {}
    cs = list(poly.exterior.coords)
    for a, b in itertools.pairwise(cs):
        length = math.dist(a, b)
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 90.0
        acc[round(ang)] = acc.get(round(ang), 0.0) + length
    return float(max(acc, key=acc.get)) if acc else 0.0


def orthogonalize(poly: Polygon, max_dev: float = 3.0) -> tuple[Polygon, int]:
    """Edges within `max_dev` degrees of the principal directions become exactly parallel to them
    (each vertex takes x from its near-vertical edge and y from its near-horizontal edge)."""
    theta = principal_angle(poly)
    p = affinity.rotate(poly, -theta, origin=(0, 0))
    pts = list(p.exterior.coords)[:-1]
    n = len(pts)
    xs, ys = [list(c) for c in zip(*pts, strict=True)]
    fixed = 0
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0
        dev_h = min(ang, 180.0 - ang)
        dev_v = abs(ang - 90.0)
        j = (i + 1) % n
        if 0 < dev_h <= max_dev:
            y = (a[1] + b[1]) / 2
            ys[i], ys[j] = y, y
            fixed += 1
        elif 0 < dev_v <= max_dev:
            x = (a[0] + b[0]) / 2
            xs[i], xs[j] = x, x
            fixed += 1
    q = Polygon(list(zip(xs, ys, strict=True))).buffer(0)
    if q.geom_type != "Polygon" or abs(q.area - poly.area) / poly.area > MAX_AREA_CHANGE:
        return poly, 0
    return affinity.rotate(q, theta, origin=(0, 0)), fixed


def schematize(poly: Polygon, cfg: dict) -> tuple[Polygon, dict]:
    original = poly.area
    poly = _clean(poly)
    poly, fixed = orthogonalize(poly, float(cfg.get("ortho_deg", 3.0)))
    poly, simp = simplify_outline(poly, float(cfg.get("simplify_width", 0.7)))
    used = abs(poly.area - original) / original
    poly, dropped = visvalingam(poly, float(cfg.get("vw_min_area", 0.5)), max(MAX_AREA_CHANGE - used, 0.0))
    poly = _clean(poly)
    return poly, {"orthogonalized_edges": fixed, "opening_closing": simp.get("applied", False),
                  "vw_removed": dropped, "vertices": len(poly.exterior.coords) - 1,
                  "area_a": round(original, 2), "area_b": round(poly.area, 2),
                  "area_change": round((poly.area - original) / original, 4)}


def rectilinear(poly: Polygon, merge_tol: float = 0.35) -> tuple[Polygon, dict]:
    """Every edge exactly horizontal or vertical (the plan is already rotated to the building axes, D-02):
    an edge off the axes (a chamfer or a skew left by vertex snapping) becomes an L, the corner on the side
    that changes the area least; then parallel edges closer than `merge_tol` take the coordinate with the
    most length of facade (no steps of a few cm). The editor drags only axis edges, and every slanted or
    stepped edge would leave sliver surfaces (D20 G7). Rejected (input kept) if the area moves > 2 %."""
    pts = [(round(x, 3), round(y, 3)) for x, y in poly.exterior.coords[:-1]]  # 1 mm grid: no 0.01 mm steps
    out, ls = [], 0
    for i, a in enumerate(pts):
        b = pts[(i + 1) % len(pts)]
        out.append(a)
        if abs(a[0] - b[0]) > 1e-6 and abs(a[1] - b[1]) > 1e-6:
            c1, c2 = (b[0], a[1]), (a[0], b[1])
            def change(c, i=i):
                q = Polygon(out + [c] + pts[i + 1:] if i + 1 < len(pts) else out + [c]).buffer(0)
                return abs(q.area - poly.area) if q.geom_type == "Polygon" else math.inf
            out.append(min((c1, c2), key=change))
            ls += 1
    q = Polygon(out).buffer(0)
    if q.geom_type != "Polygon":
        return poly, {"l_corners": 0, "merged": 0}
    pts = [list(c) for c in _clean(Polygon(q.exterior)).exterior.coords[:-1]]
    merged = 0
    for axis in (0, 1):  # axis 0: vertical edges share x; axis 1: horizontal edges share y
        edges = []
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            if abs(a[axis] - b[axis]) < 1e-6:
                edges.append((a[axis], abs(a[1 - axis] - b[1 - axis]), i))
        for c in sorted({e[0] for e in edges}, key=lambda c: -sum(e[1] for e in edges if abs(e[0] - c) <= 0.01)):
            if not any(abs(e[0] - c) <= 1e-6 for e in edges):
                continue  # already merged into a longer one: its old coordinate must not pull that one back
            moved = {i for v, _, i in edges if 1e-6 < abs(v - c) <= merge_tol}
            trials = [moved] + ([{i} for i in sorted(moved)] if len(moved) > 1 else [])  # together, else one by one
            for group in trials:
                keep = [list(p) for p in pts]
                for i in group:
                    for k in (i, (i + 1) % len(pts)):
                        pts[k][axis] = c
                trial = Polygon(pts).buffer(0)
                if trial.geom_type != "Polygon" or abs(trial.area - poly.area) / poly.area > MAX_AREA_CHANGE:
                    pts = keep
                    continue
                merged += len(group)
                if group is moved:
                    break
            edges = [(pts[i][axis], ln, i) for _, ln, i in edges]
    res = _clean(Polygon(Polygon(pts).buffer(0).exterior))
    if abs(res.area - poly.area) / poly.area > MAX_AREA_CHANGE:
        return poly, {"l_corners": 0, "merged": 0}
    return res, {"l_corners": ls, "merged": merged}


JOG_DEPTH, JOG_WIDTH = 1.0, 3.0  # S03: a recess or bump this shallow and this narrow is not part of the form


def remove_jogs(poly: Polygon, depth: float = JOG_DEPTH, width: float = JOG_WIDTH) -> tuple[Polygon, list[dict]]:
    """S03: a small recess or bump in the middle of a straight facade (the facade goes on along the same line on both
    sides) is closed when it is at most `depth` deep and `width` wide and the area moves <= 2 % in total. Returns the
    outline and what was removed: [{"kind": "recess" | "bump", "width", "depth", "area", "at"}]."""
    pts, gone, start = [tuple(c) for c in _clean(poly).exterior.coords[:-1]], [], poly.area
    i = 0
    while len(pts) > 4 and i < len(pts):
        n = len(pts)
        a, b, c, d, e, f = (pts[(i + k) % n] for k in range(6))
        for ax in (0, 1):  # the facade runs at constant pts[ax]: a-b, jog b-c-d-e, e-f
            o = 1 - ax
            same = lambda p, q, k: abs(p[k] - q[k]) <= 1e-3
            if not (same(a, b, ax) and same(b, e, ax) and same(e, f, ax) and same(b, c, o) and same(c, d, ax)
                    and same(d, e, o) and (e[o] - b[o]) * (b[o] - a[o]) > 0 and (f[o] - e[o]) * (b[o] - a[o]) > 0):
                continue
            w, h = abs(e[o] - b[o]), abs(c[ax] - b[ax])
            drop = {(i + k) % n for k in (1, 2, 3, 4)}
            q = Polygon([p for k, p in enumerate(pts) if k not in drop])
            if 1e-6 < h <= depth and w <= width and q.is_valid and abs(q.area - start) / start <= MAX_AREA_CHANGE:
                gone.append({"kind": "recess" if q.area > Polygon(pts).area else "bump", "width": round(w, 2),
                             "depth": round(h, 2), "area": round(w * h, 2),
                             "at": [round((b[k] + d[k]) / 2, 3) for k in (0, 1)]})
                pts, i = [tuple(x) for x in q.exterior.coords[:-1]], -1
                break
        i += 1
    return (Polygon(pts), gone) if gone else (poly, [])


def take_edge_strips(env: Polygon, part: Polygon, rest: Polygon, tol: float) -> tuple[Polygon, Polygon]:
    """An own plate cut out with a box leaves a strip when the box stops short of the plate's real edge: strips of `rest`
    up to `tol` wide that touch the plate join it. Returns (plate, rest of the storey)."""
    r = tol / 2 + 0.01
    core = rest.buffer(-r, join_style="mitre").buffer(r, join_style="mitre")
    off = rest.difference(core)
    strips = [g for g in getattr(off, "geoms", [off]) if g.area > 0.01 and g.distance(part) < 1e-3]
    grown = unary_union([part.buffer(1e-4, join_style="mitre"), *strips]).buffer(-1e-4, join_style="mitre")
    if not strips or grown.geom_type != "Polygon" or core.geom_type != "Polygon":
        return part, rest
    part = _clean(Polygon([(round(x, 3), round(y, 3)) for x, y in grown.exterior.coords]))
    rest = env.difference(part)
    return part, max(getattr(rest, "geoms", [rest]), key=lambda g: g.area)


def align_to_facade(part: Polygon, rest: Polygon, tol: float, reach: float = 1.0) -> Polygon:
    """An edge of an own plate that runs on beside the facade of the building, up to `tol` off its line and at most
    `reach` m from its end, takes that line: otherwise a wall as wide as the offset is left (S19)."""
    edges = lambda q: [(int(abs(a[1] - b[1]) < 1e-6), a, b) for a, b in itertools.pairwise(q.exterior.coords)
                       if (abs(a[0] - b[0]) < 1e-6) != (abs(a[1] - b[1]) < 1e-6)]  # axis of the coordinate it holds
    move: dict = {}
    for k, a, b in edges(part):
        lo, hi = sorted((a[1 - k], b[1 - k]))
        near = []
        for m, c, d in edges(rest):
            c0, c1 = sorted((c[1 - k], d[1 - k]))
            if m == k and c1 - c0 > 3.0 and 1e-6 < abs(c[k] - a[k]) <= tol + 1e-3 and max(lo, c0) - min(hi, c1) <= reach:
                near.append((abs(c[k] - a[k]), c[k]))
        if near:
            move[(k, round(a[k], 6))] = min(near)[1]
    out = _clean(Polygon([tuple(move.get((k, round(c[k], 6)), c[k]) for k in (0, 1)) for c in part.exterior.coords[:-1]]))
    ok = out.is_valid and out.geom_type == "Polygon" and out.intersection(rest).area < 1e-3
    return out if ok and abs(out.area - part.area) <= 0.05 * part.area else part


def axis_edges_only(poly: Polygon, tol: float = 1e-6) -> bool:
    return all(abs(a[0] - b[0]) < tol or abs(a[1] - b[1]) < tol
               for r in [poly.exterior, *poly.interiors] for a, b in itertools.pairwise(r.coords))


def snap_edges(poly: Polygon, below: Polygon, tol: float, max_change: float | None = None) -> tuple[Polygon, int]:
    """Move whole edges of `poly` onto parallel, overlapping edges of `below` closer than `tol`
    (vertex snapping misses a facade whose corners fall outside the edge below; moving the full edge
    along its normal keeps the outline orthogonal). Returns (polygon, edges moved)."""
    pts = [list(c) for c in poly.exterior.coords[:-1]]
    lows = list(itertools.pairwise(below.exterior.coords))
    n, moved = len(pts), 0
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        length = math.dist(a, b)
        if length < 1e-6:
            continue
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        best = None
        for c, d in lows:
            lc = math.dist(c, d)
            if lc < 1e-6 or abs(ux * (d[1] - c[1]) / lc - uy * (d[0] - c[0]) / lc) > math.sin(math.radians(1)):
                continue  # not parallel
            off = -uy * (c[0] - a[0]) + ux * (c[1] - a[1])  # signed distance along the normal (-uy, ux)
            t0, t1 = sorted(((c[0] - a[0]) * ux + (c[1] - a[1]) * uy, (d[0] - a[0]) * ux + (d[1] - a[1]) * uy))
            if 1e-6 < abs(off) <= tol and min(t1, length) - max(t0, 0.0) > 1e-3 and (best is None or abs(off) < abs(best)):
                best = off
        if best is not None:
            for p in (a, b):
                p[0] += -uy * best
                p[1] += ux * best
            moved += 1
    out = Polygon(pts).buffer(0)
    limit = MAX_AREA_CHANGE if max_change is None else max_change  # the modeller's order (editor) has no limit
    if out.geom_type != "Polygon" or abs(out.area - poly.area) / poly.area > limit:
        return poly, 0
    return _clean(Polygon(out.exterior)), moved


def build(project) -> dict:
    cfg = project.cfg
    scfg = cfg.get("schema", {})
    A = json.loads((plans_of(project.work) / "levels.json").read_text())
    out = schema_of(project.work)
    out.mkdir(parents=True, exist_ok=True)
    include = {s.lower() for s in cfg.get("include_labels", [])}
    floors, report, previous = [], {}, None
    vertical_ref: list[Polygon] = []
    for lv in cfg["levels"]:  # bottom-up
        name = lv["name"]
        a = A[name]
        env = _clean(Polygon(a["outline"]))
        moved = 0
        if previous is not None:  # align first, then orthogonalize: snapping single vertices can skew edges
            env, moved = align_to(env, previous, float(scfg.get("align_tol", 0.5)))
        env, info = schematize(env, scfg)
        if previous is not None:
            env, info["snapped_edges"] = snap_edges(env, previous, float(scfg.get("align_tol", 0.5)))
        if abs(principal_angle(env)) < 0.5:  # plan in building axes: no slanted or stepped edges left
            env, info["rectilinear"] = rectilinear(env, float(scfg.get("merge_tol", 0.35)))
            if previous is not None:
                env, _ = snap_edges(env, previous, float(scfg.get("align_tol", 0.5)))
            if scfg.get("jogs", True):
                env, info["jogs_removed"] = remove_jogs(env, float(scfg.get("jog_depth", JOG_DEPTH)),
                                                        float(scfg.get("jog_width", JOG_WIDTH)))
            env = _clean(Polygon([(round(x, 3), round(y, 3)) for x, y in env.exterior.coords]))  # 1 mm grid
            info["vertices"] = len(env.exterior.coords) - 1
        info["area_b"] = round(env.area, 2)
        info["axis_edges_only"] = axis_edges_only(env)
        info["area_a"] = round(Polygon(a["outline"]).area, 2)
        edited = out / f"{name}-envelope.json"
        if edited.exists():  # approved in the editor (F2.1): used as it is, only checked
            rec = json.loads(edited.read_text())
            info["area_auto_b"] = round(env.area, 2)
            env = Polygon(rec["polygon"], rec.get("holes", []))
            info["area_b"] = round(env.area, 2)
            info["envelope_source"] = f"editor ({len(rec.get('steps', []))} steps)"
            info["edited_checks"] = check_edited_envelope(env, Polygon(a["outline"]), previous)
        own = []  # plates of this storey with their own outline and height (e.g. an attached car park, Q-01)
        for pl in cfg.get("plates", {}).get(name, []):
            ed = out / f"{name}-{pl['name']}-envelope.json"
            if ed.exists():  # frozen in the F2.1 editor: used as it is
                part = Polygon(json.loads(ed.read_text())["polygon"])
            else:
                part = env.intersection(box(*pl["box"]))
                part = max(getattr(part, "geoms", [part]), key=lambda g: g.area)
                part, _ = rectilinear(_clean(Polygon(part.exterior)), 0.0)
            rest = env.difference(part)
            rest = max(getattr(rest, "geoms", [rest]), key=lambda g: g.area)
            if not ed.exists():
                part, rest = take_edge_strips(env, part, rest, float(scfg.get("merge_tol", 0.35)))
                part = align_to_facade(part, rest, float(scfg.get("merge_tol", 0.35)))
            if rest.area < env.area - 1e-6:  # the plate cut out of this storey's outline (not frozen apart)
                env = _clean(Polygon(rest.exterior))
            own.append((pl["name"], _clean(part), float(pl.get("height", lv["height"]))))
            info.setdefault("plates", {})[pl["name"]] = {"area": round(part.area, 2), "height": pl.get("height"),
                                                          "edited": ed.exists()}
        if own:
            info["area_b"] = round(env.area, 2)
            for c in info.get("edited_checks", []):  # plan A draws the storey with its plates: compare the sum
                if c["check"].startswith("area"):
                    total = env.area + sum(q.area for _, q, _ in own)
                    c["value"] = round((total - info["area_a"]) / info["area_a"], 4)
                    c["ok"] = abs(c["value"]) <= 0.02
                    c["note"] = "storey outline + its own plates vs the normalised plan"
        drawn = env.area + sum(q.area for _, q, _ in own)  # plan A draws the storey with its own plates
        info["area_change"] = round((drawn - info["area_a"]) / info["area_a"], 4)
        previous = env
        extras = []
        for f in a["inside_faces"] + a["separate_faces"]:
            if f.get("role") == "labelled" and f.get("label", "").lower() in include:
                poly, _ = schematize(Polygon(f["polygon"]), scfg)
                extras.append((f["label"], poly))
        verticals = []
        frozen_v = out / f"{name}-verticals.json"  # F2.1 frozen in the editor: the verticals are those, as they are
        if frozen_v.exists():
            verticals = [(f"{name} {v['name'].split('_', 1)[-1]}", Polygon(v["polygon"]))
                         for v in json.loads(frozen_v.read_text())["verticals"]]
        for f in ([] if frozen_v.exists() else a["inside_faces"] + a["separate_faces"]):
            if f.get("role") != "vertical":
                continue
            poly = Polygon(f["polygon"])
            same = next((v for v in vertical_ref if iou(v, poly) > 0.8), None)
            if same is None:  # first level where it appears fixes its polygon for all others
                same = _clean(poly)
                vertical_ref.append(same)
            if env.contains(same.representative_point()):
                verticals.append((f"{name} vertical {vertical_ref.index(same) + 1}", same))
        floors.append({"name": name, "height": lv["height"],
                       "plates": [(name, env)] + extras, "vertical": verticals,
                       "own": own})
        report[name] = {**info, "aligned_vertices": moved, "extras": [e[0] for e in extras],
                        "vertical": [v[0] for v in verticals]}
        _write_dxf(out / f"{name}.dxf", env, extras, verticals)
        for pname, part, _h in own:
            _write_dxf(out / f"{name}-{pname}.dxf", part, [], [])
    _check_images(project, A, floors, out)
    step = cfg.get("compile_step", "C1")
    base = cfg.get("base_floor", cfg["levels"][0]["name"])
    naming_rows = placed = None
    if step in ("C1", "C2", "C4", "C5", "C6"):  # C1 one space per level; C2 + extras; C4 + rooms; C5 + openings
        # C6 + workbook names, stories and space types
        levels = [{"name": f["name"], "height": f["height"], "polygon": f["plates"][0][1],
                   "extras": [(lbl, q) for lbl, q, _ in f["own"]] + (f["plates"][1:] if step != "C1" else []),
                   "extra_heights": {lbl: h for lbl, _, h in f["own"]},
                   "room_heights": [(tuple(r["at"]), float(r["height"])) for r in cfg.get("room_heights", [])
                                    if r.get("level") == f["name"]]} for f in floors]
        if step in ("C4", "C5", "C6"):  # rooms from the approved B3 DXFs (with the modeller's corrections), never re-proposed
            from bim2osm.naming import drawn_order
            from bim2osm.rooms import read_rooms

            for lv in levels:
                drawn = read_rooms(out / f"{lv['name']}-rooms.dxf")
                lv["rooms"] = [(n, drawn[n]) for n in drawn_order(drawn)]  # the numbering of the codes
                if (out / f"{lv['name']}-envelope.json").exists():  # rooms must stay inside an edited outline
                    grown = lv["polygon"].buffer(0.01)
                    outside = [n for n, q in lv["rooms"] if not grown.contains(q)]
                    if outside:
                        raise ValueError(f"{lv['name']}: rooms outside the edited outline: {', '.join(outside)}")
        unset = [lv["name"] for lv in levels if lv["height"] is None]
        if unset:  # ifcplan leaves the top storey height to the human (robustness sweep F-02)
            raise ValueError(f"no height for level(s) {', '.join(unset)}: set it in project.json levels[] and "
                             "heights (the top storey of an IFC is set by hand)")
        flat = [f"{lv['name']} ({lv['height']})" for lv in levels if float(lv["height"]) <= 0]
        if flat:  # two IFC storeys at one elevation (sweep F-07): a reference level, not a floor
            raise ValueError(f"height <= 0 for level(s) {', '.join(flat)}: two storeys at the same elevation? "
                             "remove the reference storey from ifcplan.levels and levels")
        check_room_names(levels)
        xs, ys = canonical_coordinates(levels)  # sub-millimetre noise between levels/rooms -> one coordinate each
        compiled = compile_envelopes(levels, base, model_name(project.root), float(cfg.get("north_axis", 0.0)))
        zs = sorted({compiled["z"][lv["name"]] for lv in levels} |
                    {compiled["z"][lv["name"]] + float(lv["height"]) for lv in levels})
        compiled["snapped_vertices"] = snap_vertices(compiled["osm"], xs, ys, zs)
        compiled["split_slit_surfaces"] = split_slit_surfaces(compiled["osm"])
        compiled["convex_outdoor_walls"] = convex_outdoor_walls(compiled["osm"])  # an L-shaped wall beside a lower plate
        if step in ("C5", "C6") and cfg.get("ifc_openings"):  # windows/doors read from the IFC (F2.3)
            from bim2osm.ifc_openings import place_openings

            rep = place_openings(project, compiled["osm"], out)  # method "inventory" (default) or "rules"
            placed = {str(s.handle()): s.nameString() for s in compiled["osm"].getSubSurfaces()}  # names before naming
            compiled["openings"] = {k: rep[k] for k in ("source_objects", "compiled_source_objects", "compiled_subsurfaces",
                                                        "unresolved_source_objects", "by_type")}
            compiled["openings"]["windows"] = sum(v for k, v in rep["by_type"].items() if "Window" in k)
            compiled["openings"]["doors"] = sum(v for k, v in rep["by_type"].items() if "Door" in k)
        elif step in ("C5", "C6"):
            compiled["openings"] = add_openings(compiled["osm"], levels, compiled["z"], out)
            for f in ("openings-source.json", "openings-source.csv"):  # of an earlier compile with IFC openings
                (out / f).unlink(missing_ok=True)
        if step in ("C5", "C6") and cfg.get("ifc_shading"):  # canopies, slat screens (F2.3)
            from bim2osm.ifc_openings import add_building_shading, shading

            centre = Polygon(next(f["plates"][0][1] for f in floors if f["name"] == base).exterior).centroid
            recs = shading(project, (centre.x, centre.y))  # trees turn to this outline, never to an earlier compile's
            compiled["building_shading"] = add_building_shading(
                compiled["osm"], recs, max_figures=int(cfg["ifc_shading"].get("max_figures", 1_000_000)))
            seen: set[str] = set()
            for r in recs:  # the parts of a curtain wall once (one screen, many bands)
                r["elements"] = [{**e, "parts": [] if e["ifc_guid"] in seen else e["parts"]} for e in r["elements"]]
                seen |= {e["ifc_guid"] for e in r["elements"]}
            (out / "shading-source.json").write_text(json.dumps(
                [{k: r[k] for k in ("name", "ifc_id", "kind", "transmittance", "elements", "osm_shades")} for r in recs],
                indent=1, ensure_ascii=False))
        compiled["unresolved"] = []
        stable_osm.save(compiled["osm"], out / "building.osm")
        report_rows = verify_envelopes(compiled["osm"], levels, compiled["z"])
        if step == "C6" and cfg.get("air_boundaries"):  # voids open to the level below (by room id)
            from bim2osm.naming import room_resolver

            which = room_resolver(project)  # a room named by its integrated id, final code or space name
            compiled["air_boundaries"] = air_boundaries(compiled["osm"], [which(r) for r in cfg["air_boundaries"].get("floors_of", [])])
            if cfg["air_boundaries"].get("walls_between"):  # functional areas of a compound room (one air volume)
                compiled["air_walls"] = air_walls(compiled["osm"], [[which(r) for r in pair] for pair in cfg["air_boundaries"]["walls_between"]])
        if step == "C6":
            from bim2osm import naming

            naming_rows = naming.plan(project, levels, compiled["z"], out)
    else:  # legacy: extras and vertical elements carved as volumes (stack.compile_floors)
        compiled = compile_floors(floors, base, out, model_name(project.root), float(cfg.get("north_axis", 0.0)))
        report_rows = []
    osm = compiled["osm"]
    _osm_images(project, A, osm, out, step)
    if naming_rows is not None:  # after the images keyed by room id: names change every space and surface
        compiled["naming"] = naming.apply(project, osm, naming_rows)
        zres = compiled["naming"].pop("zoning", None)
        if zres:  # zones by attributes: the table, the zones and their plans next to the model (bim2osm.zoning)
            from bim2osm import zoning

            zoning.write(project, zres, out)
            compiled["naming"]["zoning"] = {"zones": len(zres["zone_list"]), "proposals": zres["proposals"],
                                            "questions": zres["questions"]}
        if project.cfg.get("context") and project.cfg.get("pdf"):  # neighbours as Site shading
            from bim2osm import context

            ctx = context.neighbours(project, osm.getBuilding().northAxis())
            context.add_shading(osm, ctx)
            compiled["context"] = context.summary(ctx)
        if project.cfg.get("epw"):  # Site time zone and elevation from the weather file (no file link:
            import openstudio  # a local path in the OSM breaks on another machine)

            epw = openstudio.EpwFile(openstudio.path(str(project.path("epw"))))
            site = osm.getSite()
            if not compiled.get("context"):
                site.setLatitude(epw.latitude())
                site.setLongitude(epw.longitude())
            site.setTimeZone(epw.timeZone())
            site.setElevation(epw.elevation())
        if (cfg.get("hand_edits") or {}).get("patch"):  # the modeller's hand edits of an earlier delivery
            import json as _json

            from bim2osm.handedits import replay

            pf = next((r / cfg["hand_edits"]["patch"] for r in (project.root, *project.root.parents[:3])
                       if (r / cfg["hand_edits"]["patch"]).exists()), project.root / cfg["hand_edits"]["patch"])
            compiled["hand_edits"] = replay(osm, _json.loads(pf.read_text())) if pf.exists() else {"missing": str(pf)}
            if isinstance(compiled.get("building_shading"), dict):  # the pages count the shades of the model delivered
                n = sum(len(g.shadingSurfaces()) for g in osm.getShadingSurfaceGroups() if g.shadingSurfaceType() == "Building")
                compiled["building_shading"] = {**compiled["building_shading"], "compiled_surfaces":
                                                compiled["building_shading"].get("surfaces"), "surfaces": n}
        if cfg.get("infiltration"):
            compiled["infiltration"] = add_infiltration(osm, cfg["infiltration"])
        compiled["baseline_clean"] = baseline_clean(osm, cfg)
        stable_osm.save(osm, out / "building.osm")
        if project.cfg.get("pdf"):
            spacetype_images(project, osm, naming_rows, out)
    if placed is not None:  # the names of the delivered OSM next to the ones the openings were placed with
        from bim2osm.ifc_map import final_names

        final_names(osm, out, placed)
    summary = {"step": step, "check_vs_schema": report_rows, "levels": report, "z": compiled["z"],
               "envelopes": {**{f["name"]: [list(c) for c in f["plates"][0][1].exterior.coords[:-1]] for f in floors},
                             **{f"{f['name']}-{lbl}": [list(c) for c in q.exterior.coords[:-1]]
                                for f in floors for lbl, q, _ in f["own"]}},
               "plates": {f"{f['name']}-{lbl}": {"level": f["name"], "name": lbl, "height": h}
                          for f in floors for lbl, _, h in f["own"]},
               "envelope_holes": {f["name"]: [[list(c) for c in h.coords[:-1]] for h in f["plates"][0][1].interiors]
                                  for f in floors if f["plates"][0][1].interiors},
               "spaces": len(osm.getSpaces()),
               "surfaces": len(osm.getSurfaces()),
               "tiny_surfaces_lt_1m2": sum(s.grossArea() < 1 for s in osm.getSurfaces()),
               "buried_roofs_set_to_ground": compiled["buried"],
               "exposed_floors_split_convex": compiled.get("split_floors", 0),
               "exposed_self_touching_split": compiled.get("split_self_touching", 0),
               "coincident_exposed_paired": compiled.get("paired_coincident_exposed", 0),
               "duplicate_exposed_dropped": compiled.get("dropped_duplicate_exposed", []),
               "vertices_snapped_to_schema_lines": compiled.get("snapped_vertices", 0),
               "openings": compiled.get("openings"), "naming": compiled.get("naming"),
               "names": naming_rows, "context": compiled.get("context"), "building_shading": compiled.get("building_shading"),
               "baseline_clean": compiled.get("baseline_clean"), "infiltration": compiled.get("infiltration"),
               "hand_edits": compiled.get("hand_edits"),
               "air_boundaries": compiled.get("air_boundaries"), "air_walls": compiled.get("air_walls"),
               "unresolved": compiled["unresolved"]}
    if cfg.get("reference_osm"):
        summary["vs_reference"] = compare(osm, project.root / cfg["reference_osm"])
    (out / "levels.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    return {"summary": summary, "osm": osm, "out": out, "floors": floors}


def check_edited_envelope(env: Polygon, a_outline: Polygon, below: Polygon | None,
                          max_area_change: float = 0.02, min_vertex: float = 0.01, min_offset: float = 0.005,
                          align_tol: float = 0.5) -> list[dict]:
    """Checks on an outline the modeller edited (never changes it): valid; edges axis-parallel in the
    rotated frame (an edge off its axis by more than 5 mm end to end is a skew); no two vertices closer than G6; area within D18's +-2 % of plan A; edges of the storey
    below that run parallel within the alignment tolerance but do not coincide (a sliver, CV)."""
    items = []
    if not env.is_valid:
        items.append({"check": "valid", "ok": False, "why": "self-intersecting outline"})
    rings = [env.exterior, *env.interiors]
    skew = []
    for r in rings:
        for (x0, y0), (x1, y1) in itertools.pairwise(r.coords):
            if min(abs(x1 - x0), abs(y1 - y0)) > min_offset:  # off the axes by more than a few mm along it
                skew.append([round((x0 + x1) / 2, 3), round((y0 + y1) / 2, 3)])
    items.append({"check": "orthogonal", "ok": not skew, "at": skew})
    pts = [p for r in rings for p in r.coords[:-1]]
    near = [[round(p[0], 3), round(p[1], 3)] for i, p in enumerate(pts) for q in pts[i + 1:]
            if 0 < math.dist(p, q) < min_vertex]
    items.append({"check": "G6 vertices >= 10 mm", "ok": not near, "at": near})
    change = (env.area - a_outline.area) / a_outline.area
    items.append({"check": "area vs normalised plan (+-2 %)", "ok": abs(change) <= max_area_change, "value": round(change, 4)})
    if below is not None:
        slivers = []
        for (x0, y0), (x1, y1) in itertools.pairwise(env.exterior.coords):
            vertical = abs(x1 - x0) < 1e-6
            for (u0, v0), (u1, v1) in itertools.pairwise(below.exterior.coords):
                if vertical and abs(u1 - u0) < 1e-6:
                    d, lo, hi = abs(x0 - u0), max(min(y0, y1), min(v0, v1)), min(max(y0, y1), max(v0, v1))
                elif not vertical and abs(y1 - y0) < 1e-6 and abs(v1 - v0) < 1e-6:
                    d, lo, hi = abs(y0 - v0), max(min(x0, x1), min(u0, u1)), min(max(x0, x1), max(u0, u1))
                else:
                    continue
                if 1e-3 < d <= align_tol and hi - lo > 0.5:
                    mid = (lo + hi) / 2
                    slivers.append({"offset_m": round(d, 3), "length_m": round(hi - lo, 2),
                                    "at": [round(x0, 3), round(mid, 3)] if vertical else [round(mid, 3), round(y0, 3)]})
        items.append({"check": "CV aligned with the storey below", "ok": not slivers, "at": slivers})
    return items


def _footprints_by_level(osm) -> dict[float, Polygon]:
    by: dict[float, list] = {}
    for sp in osm.getSpaces():
        t = sp.transformation()
        for s in sp.surfaces():
            if s.surfaceType() != "Floor":
                continue
            pts = [(v.x(), v.y(), v.z()) for v in t * s.vertices()]
            by.setdefault(round(min(p[2] for p in pts), 1), []).append(Polygon([(x, y) for x, y, _ in pts]))
    return {zz: unary_union(ps) for zz, ps in by.items()}


def align_reference(mine, other) -> tuple[float, float]:
    """Translation putting the reference footprint `other` onto ours: best corner pairing (largest
    overlap), then corner refinement."""
    from bim2osm.pdfplan import refine_translation

    a = max(getattr(other, "geoms", [other]), key=lambda g: g.area)
    b = max(getattr(mine, "geoms", [mine]), key=lambda g: g.area)
    best, shift = -1.0, (0.0, 0.0)
    for (ox, oy), (mx, my) in ((p, q) for p in a.exterior.coords[:-1] for q in b.exterior.coords[:-1]):
        cand = affinity.translate(other, mx - ox, my - oy)  # try every corner pairing
        score = mine.intersection(cand).area
        if score > best:
            best, shift = score, (mx - ox, my - oy)
    moved = affinity.translate(other, *shift)
    dx, dy, _ = refine_translation(Polygon(max(getattr(moved, "geoms", [moved]), key=lambda g: g.area).exterior),
                                   Polygon(b.exterior), search=0.5)
    return shift[0] + dx, shift[1] + dy


def compare(osm, reference: Path) -> dict:
    """Per level (by floor z): area of our footprint vs the reference's, and overlap after aligning
    the reference onto ours (translation by min corner, then corner refinement)."""
    import openstudio

    ref = openstudio.model.Model.load(openstudio.path(str(reference))).get()
    ours, theirs = _footprints_by_level(osm), _footprints_by_level(ref)
    out = {}
    for zz, mine in sorted(ours.items()):
        if zz not in theirs:
            out[str(zz)] = {"area": round(mine.area, 2), "reference": None}
            continue
        other = theirs[zz]
        moved = affinity.translate(other, *align_reference(mine, other))
        out[str(zz)] = {"area": round(mine.area, 2), "reference_area": round(other.area, 2),
                        "delta_rel": round((mine.area - other.area) / other.area, 4),
                        "iou_after_alignment": round(mine.intersection(moved).area / mine.union(moved).area, 4)}
    return out


def _check_images(project, A: dict, floors: list[dict], out: Path) -> None:
    """Schema drawn over the PDF view (same check as stage A), when the source is a PDF."""
    if not project.cfg.get("pdf"):
        return
    import pymupdf

    from bim2osm.pdfplan import render_check

    doc = pymupdf.open(project.root / project.cfg["pdf"])
    for f in floors:
        a = A[f["name"]]
        if "frame_shift" not in a:
            continue
        env = f["plates"][0][1]
        faces = [{"polygon": [list(c) for c in p.exterior.coords[:-1]], "role": "labelled"} for _, p in f["plates"][1:]]
        faces += [{"polygon": [list(c) for c in p.exterior.coords[:-1]], "role": "vertical"} for _, p in f["vertical"]]
        lv = {"outline": [list(c) for c in env.exterior.coords[:-1]], "inside_faces": faces, "separate_faces": []}
        render_check(doc[int(project.cfg["views"][f["name"]].get("page", project.cfg.get("page", 0)))],
                     project.cfg["views"][f["name"]], lv, *a["frame_shift"], out / f"{f['name']}-check.png")


def add_infiltration(osm, icfg: dict) -> dict:
    """A representative infiltration in every space with an exterior (Outdoors) surface: flow per m² of exterior
    surface (walls, roofs, windows), always on, no wind or temperature terms (`infiltration`:
    {per_exterior_area_m3_s_m2, source}). An assumption for the baseline, replaced when the airtightness is known."""
    import openstudio

    rate = float(icfg["per_exterior_area_m3_s_m2"])
    always = openstudio.model.ScheduleConstant(osm)
    always.setName("Infiltration always on")
    always.setValue(1.0)
    n, area = 0, 0.0
    for sp in osm.getSpaces():
        ext = sum(f.grossArea() for f in sp.surfaces() if f.outsideBoundaryCondition() == "Outdoors")
        if ext <= 0:
            continue
        inf = openstudio.model.SpaceInfiltrationDesignFlowRate(osm)
        inf.setName(f"{sp.nameString()} infiltration")
        inf.setFlowperExteriorSurfaceArea(rate)
        inf.setSchedule(always)
        inf.setSpace(sp)
        n += 1
        area += ext
    vol = sum(sp.volume() for sp in osm.getSpaces())
    return {"spaces": n, "rate_m3_s_m2": rate, "exterior_area_m2": round(area, 1),
            "flow_m3_h": round(rate * area * 3600, 1), "ach": round(rate * area * 3600 / vol, 3) if vol else None,
            "source": icfg.get("source", "")}


def baseline_clean(osm, cfg: dict) -> dict:
    """The delivered baseline runs in EnergyPlus without avoidable warnings (2026-11-19): no sizing periods (no HVAC),
    ground surface temperature set (`site.ground_temperature_c`, default 18 C, the EnergyPlus recommendation for a
    conditioned building and its own default) when the model touches the ground and none is set, and constructions
    no surface uses removed (EnergyPlus lists them as unused)."""

    out = {}
    osm.getSimulationControl().setRunSimulationforSizingPeriods(False)
    if any(s.outsideBoundaryCondition() == "Ground" for s in osm.getSurfaces()) \
            and osm.getOptionalSiteGroundTemperatureBuildingSurface().empty():
        t = float((cfg.get("site") or {}).get("ground_temperature_c", 18.0))
        g = osm.getSiteGroundTemperatureBuildingSurface()
        for month in range(1, 13):
            g.setTemperatureByMonth(month, t)
        out["ground_temperature_c"] = t
    used = set()
    for s in list(osm.getSurfaces()) + list(osm.getSubSurfaces()):
        if s.construction().is_initialized():
            used.add(s.construction().get().handle())
    for sm in osm.getInternalMasss():
        d = sm.internalMassDefinition()
        if d.construction().is_initialized():
            used.add(d.construction().get().handle())
    removed = []
    for c in by_name(osm.getConstructionBases()):
        if c.handle() not in used:  # also in the default construction set: not a use EnergyPlus counts
            removed.append(c.nameString())
            c.remove()
    out["unused_constructions_removed"] = removed
    return out


def air_walls(osm, pairs: list[list[str]]) -> int:
    """The interior walls between the spaces of each pair become air boundaries (both sides): the functional areas
    of a compound room (living room | kitchen) are separate spaces in one air volume (Construction:AirBoundary)."""
    import openstudio

    air = next((c for c in osm.getConstructionAirBoundarys() if c.nameString() == "Air Boundary"), None)
    if air is None:
        air = openstudio.model.ConstructionAirBoundary(osm)
        air.setName("Air Boundary")
    n = 0
    for a, b in pairs:
        sa, sb = osm.getSpaceByName(f"{a}_Space"), osm.getSpaceByName(f"{b}_Space")
        if not sa.is_initialized() or not sb.is_initialized():
            raise ValueError(f"air walls: no space for {a if not sa.is_initialized() else b}")
        hit = 0
        for f in sa.get().surfaces():
            adj = f.adjacentSurface()
            if f.surfaceType() == "Wall" and adj.is_initialized() and adj.get().space().is_initialized() \
                    and adj.get().space().get().handle() == sb.get().handle():
                f.setConstruction(air)
                adj.get().setConstruction(air)
                hit += 2
        if not hit:
            raise ValueError(f"air walls: {a} and {b} share no wall")
        n += hit
    return n


def air_boundaries(osm, rooms: list[str]) -> int:
    """The floors of `rooms` towards the space below (and their ceilings below) become air boundaries:
    a stair void is one volume with the level under it (EnergyPlus Construction:AirBoundary)."""
    import openstudio

    air = openstudio.model.ConstructionAirBoundary(osm)
    air.setName("Air Boundary")
    n = 0
    for rid in rooms:
        sp = osm.getSpaceByName(f"{rid}_Space")
        if not sp.is_initialized():
            raise ValueError(f"air_boundaries: no space for room {rid}")
        for f in sp.get().surfaces():
            if f.surfaceType() == "Floor" and f.adjacentSurface().is_initialized():
                f.setConstruction(air)
                f.adjacentSurface().get().setConstruction(air)
                n += 2
    return n


def space_footprint(sp) -> Polygon:
    """Floor of an OSM space in model coordinates (pieces of one floor joined, largest part)."""
    t = sp.transformation()
    fp = unary_union([Polygon([(v.x(), v.y()) for v in t * f.vertices()]).buffer(0)
                      for f in by_name(sp.surfaces()) if f.surfaceType() == "Floor"])
    fp = fp.buffer(1e-3, join_style="mitre").buffer(-1e-3, join_style="mitre")
    return max(getattr(fp, "geoms", [fp]), key=lambda g: g.area)


def spacetype_images(project, osm, rows: list[dict], out: Path) -> None:
    """<level>-spacetypes.png (and .json, its legend): each space of the OSM filled with its space type colour,
    labelled with its code, for the model report (``rooms.report_plan_image``)."""
    from bim2osm.rooms import report_plan_image

    spaces = {s.nameString(): s for s in osm.getSpaces()}
    for lv in project.cfg["levels"]:
        mine = [r for r in rows if r["level"] == lv["name"]]
        if not mine:
            continue
        recs = []
        for r in mine:
            sp = spaces[r["space"]]
            c = sp.spaceType().get().renderingColor().get()
            fp = space_footprint(sp)
            recs.append({"name": r["code"], "label": r["code"], "sublabel": r["space_type"],
                         "color": (c.renderingRedValue() / 255, c.renderingGreenValue() / 255,
                                   c.renderingBlueValue() / 255),
                         "polygon": [list(q) for q in fp.exterior.coords[:-1]], "area": round(fp.area, 2)})
        report_plan_image(project, lv["name"], recs, out / f"{lv['name']}-spacetypes.png")


def _osm_images(project, A: dict, osm, out: Path, step: str) -> None:
    """Images drawn FROM the OSM: axonometric by boundary condition, and each space's floor over the
    PDF view of its level (what you see is what is in the model)."""
    render_osm(osm, out / "osm-axonometric.png", f"{project.root.name} {step}: {len(osm.getSpaces())} spaces")
    if not project.cfg.get("pdf"):
        return
    if step in ("C5", "C6"):
        render_facades(osm, out / "osm-facades.png", "Facades drawn from the OSM")
    if step in ("C4", "C5", "C6"):  # review format: spaces filled from the OSM, rooms of B3 dashed red on top
        from bim2osm.rooms import read_rooms, review_image

        for lv in project.cfg["levels"]:
            name = lv["name"]
            if not (out / f"{name}-rooms.dxf").exists():
                continue
            recs = []
            for sp in by_name(osm.getSpaces()):
                sid = sp.nameString().removesuffix("_Space")
                if not sid.startswith(f"{name.replace(' ', '_')}_"):  # rooms and extras of this level
                    continue
                fp = space_footprint(sp)
                recs.append({"name": sid, "polygon": [list(c) for c in fp.exterior.coords[:-1]],
                             "area": round(fp.area, 2), "fixed": False, "source": "kept"})
            overlay = list(read_rooms(out / f"{name}-rooms.dxf").values())
            review_image(project, name, [{"title": f"{name}: OSM spaces ({len(recs)})",
                                          "subtitle": "fill = floor of each space read from the OSM; red line = rooms",
                                          "rooms": recs, "overlay": overlay, "overlay_label": "rooms (schema)"}],
                         out / f"{name}-osm-rooms.png")
        return
    import pymupdf

    from bim2osm.pdfplan import render_check

    doc = pymupdf.open(project.root / project.cfg["pdf"])
    by_level: dict[str, list] = {}
    for sp in osm.getSpaces():
        level = next((lv["name"] for lv in project.cfg["levels"]
                      if sp.nameString().startswith(lv["name"].replace(" ", "_"))), None)
        if level is None or "frame_shift" not in A.get(level, {}):
            continue
        t = sp.transformation()
        fp = unary_union([Polygon([(v.x(), v.y()) for v in t * f.vertices()]) for f in sp.surfaces()
                          if f.surfaceType() == "Floor"]).buffer(1e-3, join_style="mitre").buffer(-1e-3, join_style="mitre")
        by_level.setdefault(level, []).extend(getattr(fp, "geoms", [fp]))
    for level, polys in by_level.items():
        main = max(polys, key=lambda g: g.area)
        others = [{"polygon": [list(c) for c in g.exterior.coords[:-1]], "role": "labelled"} for g in polys if g is not main]
        lv = {"outline": [list(c) for c in main.exterior.coords[:-1]], "inside_faces": others, "separate_faces": []}
        render_check(doc[int(project.cfg["views"][level].get("page", project.cfg.get("page", 0)))],
                     project.cfg["views"][level], lv, *A[level]["frame_shift"], out / f"{level}-from-osm.png")


def _write_dxf(path: Path, env: Polygon, extras, verticals) -> None:
    import ezdxf

    doc = ezdxf.new("R2010", setup=True)
    doc.units = ezdxf.units.M
    for layer, color in (("B2O_ENVELOPE", 1), ("B2O_EXTRA", 5), ("B2O_VERTICAL", 3), ("B2O_ROOMS", 2)):
        doc.layers.add(layer, color=color)
    msp = doc.modelspace()
    msp.add_lwpolyline(list(env.exterior.coords)[:-1], close=True, dxfattribs={"layer": "B2O_ENVELOPE"})
    for h in env.interiors:  # patio
        msp.add_lwpolyline(list(h.coords)[:-1], close=True, dxfattribs={"layer": "B2O_ENVELOPE"})
    for label, p in extras:
        msp.add_lwpolyline(list(p.exterior.coords)[:-1], close=True, dxfattribs={"layer": "B2O_EXTRA"})
        msp.add_text(label, height=0.4, dxfattribs={"layer": "B2O_EXTRA"}).set_placement(
            p.representative_point().coords[0])
    for label, p in verticals:
        msp.add_lwpolyline(list(p.exterior.coords)[:-1], close=True, dxfattribs={"layer": "B2O_VERTICAL"})
    doc.saveas(path)


def compile_envelopes(levels: list[dict], base_floor: str, name: str, north: float = 0.0) -> dict:
    """Steps C1/C2/C4: C1 = ONE space per level, its schema envelope extruded.
    C2: each level's `extras` [(label, polygon)] (separate volumes, e.g. a gatehouse) become their own
    space in that level's story, with the level height. C4: each level's `rooms` [(name, polygon)]
    (stage B3, may have holes) replace the envelope, one space each.

    Adjacency is solved on surfaces, not spaces: roofs and floors start Outdoors (lowest floor:
    Ground), then Honeybee intersects coplanar faces between levels and matches the touching parts
    (-> Surface); what stays exposed below grade is set to Ground."""
    from dragonfly.building import Building
    from dragonfly.model import Model as DFModel
    from dragonfly.room2d import Room2D
    from dragonfly.story import Story
    from honeybee.boundarycondition import boundary_conditions as bcs
    from honeybee.room import Room
    from honeybee_openstudio.writer import model_to_openstudio
    from ladybug_geometry.geometry2d import Point2D, Polygon2D
    from ladybug_geometry.geometry3d import Face3D, Point3D

    from bim2osm.engine import ANGLE_TOLERANCE, TOLERANCE
    from bim2osm.stack import _elevations

    z = _elevations(levels, base_floor)
    stories = []
    for i, lv in enumerate(levels):
        rooms = []
        for rid, poly in level_spaces(lv):
            zz = z[lv["name"]]
            height = space_height(lv, rid, poly)
            ring = Polygon2D([Point2D(x, y) for x, y in poly.exterior.coords[:-1]])
            ring = ring.reverse() if ring.is_clockwise else ring
            holes = []
            for h in poly.interiors:  # a room around a free-standing one (parking around the lift)
                hp = Polygon2D([Point2D(x, y) for x, y in h.coords[:-1]])
                holes.append([Point3D(q.x, q.y, zz) for q in (hp if hp.is_clockwise else hp.reverse())])
            face = Face3D([Point3D(q.x, q.y, zz) for q in ring], holes=holes or None)
            rooms.append(Room2D(rid, face, height, is_ground_contact=(i == 0), is_top_exposed=True))
        stories.append(Story(f"{lv['name'].replace(' ', '_')}_Story", rooms,
                             floor_to_floor_height=float(lv["height"])))
    df = DFModel(name, [Building(f"{name}_Building", stories)], tolerance=TOLERANCE,
                 angle_tolerance=ANGLE_TOLERANCE)
    hb = df.to_honeybee("District", use_multiplier=False, solve_ceiling_adjacencies=False,
                        tolerance=TOLERANCE)[0]
    lowest = min(z.values())
    for room in hb.rooms:
        for face in room.faces:
            kind = type(face.type).__name__
            if kind == "Floor" and room.min.z > lowest + 1e-6 or kind == "RoofCeiling":
                face.boundary_condition = bcs.outdoors
    Room.intersect_adjacency(hb.rooms, TOLERANCE, ANGLE_TOLERANCE)
    Room.solve_adjacency(hb.rooms, TOLERANCE)
    buried = 0
    for room in hb.rooms:  # exposed parts below grade rest on / under the ground
        for face in room.faces:
            kind = type(face.type).__name__
            if kind in ("RoofCeiling", "Floor") and isinstance(face.boundary_condition, type(bcs.outdoors)) \
                    and face.max.z <= 1e-6:
                face.boundary_condition = bcs.ground
                buried += 1
    osm = model_to_openstudio(hb)
    osm.getBuilding().setNorthAxis(north)
    self_touching = split_self_touching(osm)
    paired = pair_coincident_exposed(osm)
    duplicates = drop_duplicate_exposed(osm)
    split = convex_exposed_floors(osm)
    duplicates += drop_duplicate_exposed(osm)  # the convex split can also leave copies of paired pieces
    return {"osm": osm, "z": z, "buried": buried, "hb": hb, "split_floors": split,
            "split_self_touching": self_touching, "paired_coincident_exposed": paired,
            "dropped_duplicate_exposed": duplicates}


def split_self_touching(osm) -> int:
    """Exposed horizontal surfaces whose ring touches itself (a figure-eight left by surface
    intersection) cannot be drawn in SketchUp: each becomes one surface per part, same boundary.
    Interior ones are handled by `split_slit_surfaces`; keyholes (a part with a hole) are left to
    `convex_exposed_floors`. Ported from feat/ifc-rooms 1a839ae, which dropped the hole."""
    import openstudio
    from shapely.geometry.polygon import orient

    count = 0
    for srf in list(osm.getSurfaces()):
        if srf.outsideBoundaryCondition() not in ("Outdoors", "Ground") or srf.surfaceType() == "Wall":
            continue
        pts = [(v.x(), v.y(), v.z()) for v in srf.vertices()]
        if max(p[2] for p in pts) - min(p[2] for p in pts) > 1e-6:
            continue
        ring = Polygon([(x, y) for x, y, _ in pts])
        if ring.is_valid:
            continue
        ccw = sum((b[0] - a[0]) * (b[1] + a[1]) for a, b in itertools.pairwise(pts + pts[:1])) < 0
        parts = [g for g in getattr(ring.buffer(0), "geoms", [ring.buffer(0)]) if g.area > 1e-6]
        if len(parts) < 2 or any(g.interiors for g in parts) or abs(sum(g.area for g in parts) - abs(ring.area)) > 1e-3:
            continue  # a keyhole around a hole (stair roofs, 2026-11-18) is not a figure-eight:
            #           convex_exposed_floors splits it without losing the hole
        for k, q in enumerate(parts):
            q = orient(Polygon(q.exterior), 1.0 if ccw else -1.0)
            new = openstudio.model.Surface(openstudio.Point3dVector(
                [openstudio.Point3d(x, y, pts[0][2]) for x, y in q.exterior.coords[:-1]]), osm)
            new.setName(f"{srf.nameString()}_{k}")
            new.setSpace(srf.space().get())
            new.setSurfaceType(srf.surfaceType())
            new.setOutsideBoundaryCondition(srf.outsideBoundaryCondition())
        srf.remove()
        count += 1
    return count


def pair_coincident_exposed(osm, min_iou: float = 0.999) -> int:
    """An exposed (Outdoors/Ground) floor lying exactly on an exposed ceiling of another space at the same
    height is an adjacency the surface intersection missed (audit G4): pair them. Only exact
    coincidences (IoU >= `min_iou`) are paired; anything else is left for the audit to report.
    Ported from feat/ifc-rooms 1a839ae."""
    def footprint(srf):
        t = srf.space().get().transformation()
        pts = [t * v for v in srf.vertices()]
        return Polygon([(p.x(), p.y()) for p in pts]).buffer(0), round(min(p.z() for p in pts), 4), \
            max(p.z() for p in pts) - min(p.z() for p in pts)

    exposed = [s for s in by_name(osm.getSurfaces()) if s.outsideBoundaryCondition() in ("Outdoors", "Ground")
               and s.surfaceType() in ("Floor", "RoofCeiling")]
    ceilings: dict[float, list] = {}
    for c in exposed:
        if c.surfaceType() == "RoofCeiling":
            poly, z, dz = footprint(c)
            if dz < 1e-6:
                ceilings.setdefault(z, []).append((c, poly))
    paired = 0
    for f in exposed:
        if f.surfaceType() != "Floor" or f.adjacentSurface().is_initialized():
            continue
        poly, z, dz = footprint(f)
        if dz > 1e-6:
            continue
        for c, cp in ceilings.get(z, []):
            if c.adjacentSurface().is_initialized() or c.space().get() == f.space().get():
                continue
            union = poly.union(cp).area
            if union and poly.intersection(cp).area / union >= min_iou:
                f.setAdjacentSurface(c)  # sets both boundary conditions to Surface
                paired += 1
                break
    return paired


def drop_duplicate_exposed(osm, min_iou: float = 0.999) -> list[str]:
    """An exposed (Outdoors/Ground) floor or ceiling that lies exactly on another surface of the same space at the
    same height, already paired with the space next to it, is a copy left by the surface intersection (2026-11-20:
    a plant-room floor over two rooms whose shared line does not continue, inside a U-shaped room below; the copy
    made the space open, G2, and hid the adjacency, G4). It is removed; the paired surface stays."""
    def footprint(srf):
        t = srf.space().get().transformation()
        pts = [t * v for v in srf.vertices()]
        return Polygon([(p.x(), p.y()) for p in pts]).buffer(0), round(min(p.z() for p in pts), 4), \
            max(p.z() for p in pts) - min(p.z() for p in pts)

    paired: dict[tuple, list] = {}
    for s in osm.getSurfaces():
        if s.surfaceType() in ("Floor", "RoofCeiling") and s.adjacentSurface().is_initialized() and s.space().is_initialized():
            poly, z, dz = footprint(s)
            if dz < 1e-6:
                paired.setdefault((s.space().get().nameString(), s.surfaceType(), z), []).append(poly)
    dropped = []
    for s in by_name(osm.getSurfaces()):
        if s.surfaceType() not in ("Floor", "RoofCeiling") or s.outsideBoundaryCondition() not in ("Outdoors", "Ground") \
                or not s.space().is_initialized():
            continue
        poly, z, dz = footprint(s)
        if dz > 1e-6 or poly.area < 1e-6:
            continue
        for q in paired.get((s.space().get().nameString(), s.surfaceType(), z), []):
            union = poly.union(q).area
            if union and poly.intersection(q).area / union >= min_iou:
                dropped.append(s.nameString())
                s.remove()
                break
    return dropped


def slabs(poly: Polygon) -> list[Polygon]:
    """Vertical slabs of a polygon, one cut at every vertex x (holes cut too)."""
    from shapely.geometry import box

    xs = sorted({x for ring in [poly.exterior, *poly.interiors] for x, _ in ring.coords})
    y0, y1 = poly.bounds[1] - 1, poly.bounds[3] + 1
    out = []
    for a, b in itertools.pairwise(xs):
        part = poly.intersection(box(a, y0, b, y1))
        out += [g for g in getattr(part, "geoms", [part]) if g.geom_type == "Polygon" and g.area > 1e-6]
    return out


def convex_pieces(poly: Polygon) -> list[Polygon]:
    """Its slabs, greedily merged with a touching piece while the union stays convex."""
    pieces: list[Polygon] = []
    for g in slabs(poly):
        for k, q in enumerate(pieces):
            u = unary_union([q, g])
            if u.geom_type == "Polygon" and u.convex_hull.area - u.area < 1e-4:
                pieces[k] = u
                break
        else:
            pieces.append(g)
    return pieces


def simple_pieces(poly: Polygon) -> list[Polygon]:
    """Its slabs, greedily merged with a touching piece while the union stays simple (no hole, no slit)."""
    pieces: list[Polygon] = []
    for g in slabs(poly):
        for k, q in enumerate(pieces):
            u = unary_union([q, g])
            if u.geom_type == "Polygon" and not u.interiors and u.is_valid:
                pieces[k] = u
                break
        else:
            pieces.append(g)
    return pieces


def convex_exposed_floors(osm) -> int:
    """Exposed (Outdoors) floors and roofs take part in EnergyPlus shading and must be convex (a floor
    casts, a roof receives shade from the site context): split each non-convex one into vertical slabs
    (one cut at every vertex x), merging neighbours while still convex."""
    import openstudio
    from shapely import set_precision
    from shapely.geometry.polygon import orient

    count = 0
    for srf in list(osm.getSurfaces()):
        if srf.surfaceType() not in ("Floor", "RoofCeiling") or srf.outsideBoundaryCondition() != "Outdoors":
            continue
        pts = [(v.x(), v.y(), v.z()) for v in srf.vertices()]
        if max(p[2] for p in pts) - min(p[2] for p in pts) > 1e-6:
            continue  # only horizontal floors
        ccw = Polygon([(x, y) for x, y, _ in pts]).exterior.is_ccw  # facing up (roof) or down (floor)
        poly = set_precision(Polygon([(x, y) for x, y, _ in pts]), 1e-4)  # exact cuts, no spikes; reorients
        if poly.convex_hull.area - poly.area < 1e-4:
            continue
        pieces = convex_pieces(poly)
        zz = pts[0][2]
        for k, q in enumerate(pieces):
            q = orient(_clean(q.buffer(0)), 1.0 if ccw else -1.0)
            new = openstudio.model.Surface(
                openstudio.Point3dVector([openstudio.Point3d(x, y, zz) for x, y in q.exterior.coords[:-1]]), osm)
            new.setName(f"{srf.nameString()}_{k}")
            new.setSpace(srf.space().get())
            new.setSurfaceType(srf.surfaceType())
            new.setOutsideBoundaryCondition("Outdoors")
            if srf.construction().is_initialized() and not srf.isConstructionDefaulted():
                new.setConstruction(srf.construction().get())
        srf.remove()
        count += 1
    return count


def convex_outdoor_walls(osm) -> int:
    """Split orthogonal non-convex Outdoors walls into convex shading surfaces.

    Surface intersection around partial-height neighbours can leave an L-shaped residual wall.
    EnergyPlus rejects such a casting surface even though the space is enclosed.
    """
    import openstudio
    from shapely import set_precision
    from shapely.geometry import box
    from shapely.geometry.polygon import orient

    count = 0
    for srf in list(osm.getSurfaces()):
        if srf.surfaceType() != "Wall" or srf.outsideBoundaryCondition() != "Outdoors":
            continue
        pts = [(v.x(), v.y(), v.z()) for v in srf.vertices()]
        xspan = max(p[0] for p in pts) - min(p[0] for p in pts)
        yspan = max(p[1] for p in pts) - min(p[1] for p in pts)
        if min(xspan, yspan) > 1e-4:  # D18 B is orthogonal; do not guess a plane basis here.
            continue
        use_x = xspan >= yspan
        uv = [(x if use_x else y, z) for x, y, z in pts]
        ccw = Polygon(uv).exterior.is_ccw
        poly = set_precision(Polygon(uv), 1e-4)
        if not poly.is_valid or poly.convex_hull.area - poly.area < 1e-4:
            continue
        us = sorted({u for u, _ in poly.exterior.coords})
        v0, v1 = poly.bounds[1] - 1, poly.bounds[3] + 1
        pieces = []
        for a, b in itertools.pairwise(us):
            part = poly.intersection(box(a, v0, b, v1))
            pieces += [g for g in getattr(part, "geoms", [part])
                       if g.geom_type == "Polygon" and g.area > 1e-6]
        fixed = sum(p[1] if use_x else p[0] for p in pts) / len(pts)
        for k, piece in enumerate(pieces):
            piece = orient(_clean(piece.buffer(0)), 1.0 if ccw else -1.0)
            ring = list(piece.exterior.coords[:-1])
            top = max(z for _, z in ring)  # start at the upper corner followed by a lower one (EnergyPlus
            i0 = next((i for i, (_, z) in enumerate(ring)  # 'UpperLeftCorner' rule; else CHKSBS misses openings)
                       if abs(z - top) < 1e-6 and ring[(i + 1) % len(ring)][1] < top - 1e-6), 0)
            ring = ring[i0:] + ring[:i0]
            vertices = [openstudio.Point3d(u, fixed, z) if use_x else openstudio.Point3d(fixed, u, z) for u, z in ring]
            new = openstudio.model.Surface(openstudio.Point3dVector(vertices), osm)
            new.setName(f"{srf.nameString()}_{k}")
            new.setSpace(srf.space().get())
            new.setSurfaceType("Wall")
            new.setOutsideBoundaryCondition("Outdoors")
            if srf.construction().is_initialized() and not srf.isConstructionDefaulted():
                new.setConstruction(srf.construction().get())
        srf.remove()
        count += 1
    return count


def check_room_names(levels: list[dict]) -> None:
    """Room names become Honeybee/EnergyPlus identifiers: letters, digits, '.', '_', '-' (spaces become '_'),
    at most 100 characters, one per building. A bad name is reported with its level instead of failing deep in
    dragonfly."""
    import re

    bad, seen = [], {}
    for lv in levels:
        for name, _ in lv.get("rooms") or []:
            rid = name.replace(" ", "_")
            if re.search(r"[^.A-Za-z0-9_-]", rid) or not rid or len(rid) > 100:
                bad.append(f"{lv['name']}: {name!r} (letters, digits, '.', '_', '-' only, at most 100)")
            elif rid in seen:
                bad.append(f"{lv['name']}: {name!r} repeats a room of {seen[rid]}")
            seen.setdefault(rid, lv["name"])
    if bad:
        raise ValueError("room names that cannot be OpenStudio identifiers:\n  " + "\n  ".join(bad))


def room_id(level: str, label: str | None = None) -> str:
    return "_".join(x.replace(" ", "_") for x in (level, label) if x)


def canonical_coordinates(levels: list[dict], tol: float = 0.005) -> None:
    """One value per line: x (and y) coordinates of envelopes, rooms and extras of all levels closer
    than `tol` become the same number (envelope values win). Copies between levels, snaps and unions
    leave 0.01-0.1 mm differences that SketchUp and OpenStudio treat as distinct vertices
    ("surface subdivided because of connected geometry"). Polygons are edited in place."""
    def coords(p):
        return list(p.exterior.coords) + [c for h in p.interiors for c in h.coords]

    polys = [lv["polygon"] for lv in levels] + [q for lv in levels for _, q in lv.get("extras", [])] + \
        [q for lv in levels for _, q in lv.get("rooms", [])]
    env = [c for lv in levels for c in coords(lv["polygon"])]
    maps = []
    for k in (0, 1):
        vals = sorted({c[k] for p in polys for c in coords(p)})
        anchors = {c[k] for c in env}
        m, i = {}, 0
        while i < len(vals):
            j = i
            while j + 1 < len(vals) and vals[j + 1] - vals[i] <= tol:
                j += 1
            group = vals[i:j + 1]
            rep = next((v for v in group if v in anchors), group[len(group) // 2])
            m.update({v: rep for v in group})
            i = j + 1
        maps.append(m)

    def fix(p: Polygon) -> Polygon:
        def ring(cs):
            return [(maps[0][x], maps[1][y]) for x, y in cs]
        q = Polygon(ring(p.exterior.coords), [ring(h.coords) for h in p.interiors]).buffer(0)
        return max(getattr(q, "geoms", [q]), key=lambda g: g.area)

    for lv in levels:
        lv["polygon"] = fix(lv["polygon"])
        lv["extras"] = [(n, fix(q)) for n, q in lv.get("extras", [])]
        if lv.get("rooms"):
            lv["rooms"] = [(n, fix(q)) for n, q in lv["rooms"]]
    return sorted(set(maps[0].values())), sorted(set(maps[1].values()))


def snap_vertices(osm, xs: list[float], ys: list[float], zs: list[float], tol: float = 0.005) -> int:
    """Every surface vertex onto the canonical lines (x, y of the schema; z of the levels) when within
    `tol`: surface intersection leaves 0.01-0.1 mm noise. Returns the number of vertices moved."""
    import bisect

    import openstudio

    def near(v, vals):
        i = bisect.bisect_left(vals, v)
        cands = [vals[j] for j in (i - 1, i) if 0 <= j < len(vals)]
        c = min(cands, key=lambda a: abs(a - v)) if cands else v
        return c if abs(c - v) <= tol else v

    moved = 0
    for srf in list(osm.getSurfaces()) + list(osm.getSubSurfaces()):
        sp = srf.space()
        t = sp.get().transformation() if sp.is_initialized() else openstudio.Transformation()
        new = []
        for v in t * srf.vertices():
            p = (near(v.x(), xs), near(v.y(), ys), near(v.z(), zs))
            moved += (p[0], p[1], p[2]) != (v.x(), v.y(), v.z())
            new.append(openstudio.Point3d(*p))
        srf.setVertices(t.inverse() * openstudio.Point3dVector(new))
    return moved


def split_slit_surfaces(osm) -> int:
    """Interior floors/ceilings whose ring touches itself (a room wrapped around another one leaves a zero-width
    slit, or a keyhole around a hole) make EnergyPlus drop 'collinear' vertices (geometry warnings, G1). Each
    such surface and its partner are replaced by the same simple pieces (vertical slabs cut at every vertex x,
    merged while still simple), paired again. Returns the number of pairs split. The pieces are cut from the floor of the
    pair: its ring and the ceiling's start elsewhere and can give other (equally valid) pieces."""
    import openstudio
    from shapely import set_precision
    from shapely.geometry.polygon import orient

    done, count = set(), 0
    for srf in sorted(by_name(osm.getSurfaces()), key=lambda s: s.surfaceType() != "Floor"):
        h = srf.handle()
        if h in done or srf.surfaceType() not in ("Floor", "RoofCeiling") or srf.outsideBoundaryCondition() != "Surface":
            continue
        adj = srf.adjacentSurface()
        if not adj.is_initialized() or not srf.space().is_initialized():
            continue
        other = adj.get()
        t = srf.space().get().transformation()
        pts = [(v.x(), v.y(), v.z()) for v in t * srf.vertices()]
        if max(p[2] for p in pts) - min(p[2] for p in pts) > 1e-6:
            continue
        raw = Polygon([(x, y) for x, y, _ in pts])
        xy = [(round(x, 6), round(y, 6)) for x, y, _ in pts]
        if raw.is_valid and len(set(xy)) == len(xy):
            continue
        done |= {h, other.handle()}
        poly = set_precision(raw.buffer(0), 1e-4)
        if poly.geom_type != "Polygon" or abs(poly.area - abs(raw.area)) > 1e-3:
            continue  # not a slit: leave it as it is (the audit will show it)
        pieces = simple_pieces(poly)
        up = raw.exterior.is_ccw if raw.is_valid else Polygon(xy).exterior.is_ccw
        zz = pts[0][2]
        to = other.space().get().transformation()
        for k, q in enumerate(pieces):
            q = _clean(q.buffer(0))
            a = orient(q, 1.0 if up else -1.0)
            b = orient(q, -1.0 if up else 1.0)
            s1 = openstudio.model.Surface(t.inverse() * openstudio.Point3dVector(
                [openstudio.Point3d(x, y, zz) for x, y in a.exterior.coords[:-1]]), osm)
            s2 = openstudio.model.Surface(to.inverse() * openstudio.Point3dVector(
                [openstudio.Point3d(x, y, zz) for x, y in b.exterior.coords[:-1]]), osm)
            for new, old in ((s1, srf), (s2, other)):
                new.setName(f"{old.nameString()}_s{k}")
                new.setSpace(old.space().get())
                new.setSurfaceType(old.surfaceType())
            s1.setAdjacentSurface(s2)
        srf.remove()
        other.remove()
        count += 1
    return count


def add_openings(osm, levels: list[dict], z: dict, out: Path, margin: float = 0.05, min_len: float = 0.3) -> dict:
    """Step C5: windows and doors of stage B4 (work/B/<level>-openings.json) on the exterior walls.
    One window per exterior wall of a space and glazed interval,
    from sill to head, `margin` from the wall ends; doors from 2 cm above the floor to their head, replacing
    glazing where they are. Walls not on the envelope ring (extras such as a gatehouse) and levels
    below grade get none."""
    import openstudio
    from shapely.geometry import Point

    from bim2osm.ifc_openings import subsurface_ring

    def cut(spans, holes):
        res = []
        for a, b in spans:
            pieces = [(a, b)]
            for c, d in holes:
                pieces = [q for x, y in pieces for q in ((x, min(y, c)), (max(x, d), y)) if q[1] - q[0] > 1e-6]
            res += pieces
        return res

    stats = {"windows": 0, "doors": 0, "by_level": {}}
    for lv in levels:
        name = lv["name"]
        f = out / f"{name}-openings.json"
        if not f.exists() or z[name] < -1e-6:
            continue
        op = json.loads(f.read_text())
        ring = lv["polygon"].exterior
        z0, h = z[name], float(lv["height"])
        sill, head = float(op["window"]["sill"]), min(float(op["window"]["head"]), h - margin)
        dhead = min(float(op["door"]["head"]), h - margin)
        nw = nd = 0
        for srf in osm.getSurfaces():
            if srf.surfaceType() != "Wall" or srf.outsideBoundaryCondition() != "Outdoors":
                continue
            t = srf.space().get().transformation()
            pts = [(v.x(), v.y(), v.z()) for v in t * srf.vertices()]
            if abs(min(p[2] for p in pts) - z0) > 1e-3:
                continue
            base = sorted({(round(p[0], 6), round(p[1], 6)) for p in pts if abs(p[2] - z0) < 1e-3})
            if len(base) != 2 or any(ring.distance(Point(q)) > 0.02 for q in base):
                continue  # not a wall on this level's envelope (gatehouse, other level)
            s0, s1 = sorted(ring.project(Point(q)) for q in base)
            if s1 - s0 > ring.length / 2:  # a wall ending on the ring start: that end is 0 or ring.length
                if s0 < 1e-6:
                    s0, s1 = s1, ring.length
                elif s1 > ring.length - 1e-6:
                    s0, s1 = 0.0, s0
                else:
                    continue
            doors = [(max(a, s0), min(b, s1)) for a, b in op["doors"] if min(b, s1) - max(a, s0) > min_len]
            glass = cut([(max(a, s0), min(b, s1)) for a, b in op["glazed_runs"] if min(b, s1) - max(a, s0) > 0], doors)
            items = [("FixedWindow", a + margin, b - margin, sill, head) for a, b in glass if b - a - 2 * margin >= min_len]
            items += [("Door", a + 0.02, b - 0.02, 0.02, dhead) for a, b in doors]  # 2 cm off every edge, the floor line too (G1 counts)
            for i, (kind, a, b, lo, hi) in enumerate(items):
                pa, pb = ring.interpolate(a), ring.interpolate(b)
                quad = [(pa.x, pa.y, z0 + hi), (pa.x, pa.y, z0 + lo), (pb.x, pb.y, z0 + lo), (pb.x, pb.y, z0 + hi)]
                sub = openstudio.model.SubSurface(subsurface_ring(srf, quad), osm)  # UpperLeftCorner, counterclockwise
                sub.setName(f"{srf.nameString()}_{'Win' if kind == 'FixedWindow' else 'Door'}{i}")
                sub.setSurface(srf)
                sub.setSubSurfaceType(kind)
                nw, nd = nw + (kind == "FixedWindow"), nd + (kind == "Door")
        stats["by_level"][name] = {"windows": nw, "doors": nd}
        stats["windows"] += nw
        stats["doors"] += nd
    return stats


def level_spaces(lv: dict) -> list[tuple[str, Polygon]]:
    """(identifier, polygon) of the spaces of one level: its rooms (C4) or its envelope (C1/C2), plus extras."""
    main = [(n.replace(" ", "_"), q) for n, q in lv["rooms"]] if lv.get("rooms") else [(room_id(lv["name"]), lv["polygon"])]
    return main + [(room_id(lv["name"], label), q) for label, q in lv.get("extras", [])]


def space_height(lv: dict, rid: str, poly) -> float:
    """Height of one space of a level: an extra volume's own height, else a room containing a point of
    `project.json → room_heights` [{level, at: [x, y], height, why}] (a lower ceiling inside the storey, e.g. a sauna
    suite under a lower roof; 2026-11-20; by a point so it survives the renumbering of rooms), else the level height.
    Above a lower room there is an exterior roof; the taller neighbours get an exterior wall above it."""
    from shapely.geometry import Point

    for lbl, h in lv.get("extra_heights", {}).items():
        if rid == room_id(lv["name"], lbl):
            return float(h)
    for at, h in lv.get("room_heights", []):
        if poly.buffer(1e-6).contains(Point(at)):
            return h
    return float(lv["height"])


def verify_envelopes(osm, levels: list[dict], z: dict) -> list[dict]:
    """Each OSM space's floor footprint vs its schema polygon (must be ~identical), z and height."""
    rows = []
    spaces = {s.nameString(): s for s in osm.getSpaces()}
    targets = [(lv, rid, q) for lv in levels for rid, q in level_spaces(lv)]
    for lv, rid, target in targets:
        hexp = space_height(lv, rid, target)
        sp = spaces.get(f"{rid}_Space")
        if sp is None:
            rows.append({"level": lv["name"], "room": rid, "ok": False, "why": "no space"})
            continue
        t = sp.transformation()
        floors = [Polygon([(v.x(), v.y()) for v in t * f.vertices()]).buffer(0) for f in sp.surfaces()
                  if f.surfaceType() == "Floor"]  # buffer(0): a floor around a hole is drawn with a seam
        zs = [v.z() for f in sp.surfaces() for v in t * f.vertices()]
        fp = unary_union(floors)
        i = fp.intersection(target).area / fp.union(target).area
        rows.append({"level": lv["name"], "room": rid, "space": sp.nameString(), "iou": round(i, 5),
                     "area_osm": round(fp.area, 2), "area_schema": round(target.area, 2),
                     "z": round(min(zs), 3), "z_expected": z[lv["name"]],
                     "height": round(max(zs) - min(zs), 3), "height_expected": hexp,
                     "ok": i > 0.999 and abs(min(zs) - z[lv["name"]]) < 1e-3
                     and abs(max(zs) - min(zs) - hexp) < 1e-3})
    return rows


def render_facades(osm, path: Path, title: str = "") -> Path:
    """The four elevations drawn FROM the OSM (walls grey, windows blue, doors orange), one per plan
    direction, labelled with the compass orientation (north axis) and the window-to-wall ratio.
    Recessed facades (a courtyard) are drawn first and lighter."""
    import pymupdf

    from bim2osm.audit import _normal, _orientation, _world

    north = osm.getBuilding().northAxis()
    dirs = {(0, 1): "top of the plan", (0, -1): "bottom of the plan", (1, 0): "right of the plan",
            (-1, 0): "left of the plan"}
    groups: dict[tuple, list] = {d: [] for d in dirs}
    for srf in by_name(osm.getSurfaces()):
        if srf.surfaceType() != "Wall" or srf.outsideBoundaryCondition() != "Outdoors":
            continue
        n = _normal(_world(srf))
        d = max(dirs, key=lambda v: v[0] * n[0] + v[1] * n[1])
        groups[d].append(srf)
    panels = []
    for d, walls in groups.items():
        if not walls:
            continue
        def uv(p, d=d):
            return (-d[1] * p[0] + d[0] * p[1], p[2])
        items = []
        area_w = area_g = 0.0
        for w in walls:
            pts = _world(w)
            depth = d[0] * pts[0][0] + d[1] * pts[0][1]
            items.append((depth, "wall", [uv(q) for q in pts]))
            area_w += w.grossArea()
            for sub in by_name(w.subSurfaces()):
                t = sub.subSurfaceType()
                kind = "glassdoor" if t == "GlassDoor" else "door" if "Door" in t else "window"
                items.append((depth + 1e-3, kind, [uv(q) for q in _world(sub)]))
                area_g += sub.grossArea() if kind != "door" else 0.0
        o = _orientation((d[0], d[1], 0.0), north)
        panels.append((f"Facade {o} ({dirs[d]}): window-to-wall {area_g / area_w:.0%}", items))
    allpts = [q for _, items in panels for _, _, pts in items for q in pts]
    # common scale; each panel uses its own horizontal origin
    spans = [(min(q[0] for _, _, pts in it for q in pts), max(q[0] for _, _, pts in it for q in pts)) for _, it in panels]
    zmin, zmax = min(q[1] for q in allpts), max(q[1] for q in allpts)
    k = 1400 / max(b - a for a, b in spans)
    ph = (zmax - zmin) * k + 80
    doc = pymupdf.open()
    pg = doc.new_page(width=1480, height=len(panels) * (ph + 20) + 90)
    pg.draw_rect(pg.rect, color=None, fill=(1, 1, 1))
    pg.insert_text((20, 34), title, fontsize=26)  # the image is printed at about half size: text twice as large
    colours = {"wall": (0.85, 0.85, 0.85), "window": (0.25, 0.55, 1.0), "door": (1.0, 0.55, 0.1),
               "glassdoor": (0.55, 0.78, 1.0)}
    for i, ((label, items), (a, _)) in enumerate(zip(panels, spans, strict=True)):
        top = 60 + i * (ph + 20)
        pg.insert_text((20, top + 24), label, fontsize=22)
        by_depth: dict[float, float] = {}  # facade plane = the depth with most wall area (not a jog in front)
        for depth, kind, pts in items:
            if kind == "wall":
                key = round(depth, 2)
                by_depth[key] = by_depth.get(key, 0.0) + Polygon(pts).area
        front = max(by_depth, key=by_depth.get) if by_depth else 0
        for depth, kind, pts in sorted(items, key=lambda t: (t[0], t[1] != "wall")):
            q = [pymupdf.Point(40 + (x - a) * k, top + 40 + (zmax - z) * k) for x, z in pts]
            faded = depth < front - 0.5
            col = tuple(1 - (1 - c) * (0.45 if faded else 1) for c in colours[kind])
            pg.draw_polyline(q + [q[0]], color=(0.3, 0.3, 0.3) if not faded else (0.6, 0.6, 0.6),
                             fill=col, width=0.6)
        zline = top + 40 + (zmax - 0.0) * k
        pg.draw_line((30, zline), (1460, zline), color=(0.5, 0.3, 0.1), width=1.2, dashes="[5 3] 0")
    pg.insert_text((20, pg.rect.height - 16), "grey = wall, blue = window, light blue = glass door, orange = door; lighter = "
                   "recessed facade (courtyard); brown line = level 0.00", fontsize=20, color=(0.3, 0.3, 0.3))
    pg.get_pixmap().save(path)
    return path


def render_osm(osm, path: Path, title: str = "") -> Path:
    """Axonometric view of the OSM surfaces, coloured by boundary condition (drawn from the OSM itself)."""
    import pymupdf

    colours = {"Outdoors": "rgb(240,170,60)", "Ground": "rgb(140,100,60)", "Surface": "rgb(120,160,230)",
               "Adiabatic": "rgb(200,200,200)"}
    polys = []
    for sp in by_name(osm.getSpaces()):
        t = sp.transformation()
        for s in by_name(sp.surfaces()):
            pts = [(v.x(), v.y(), v.z()) for v in t * s.vertices()]
            polys.append((s.outsideBoundaryCondition(), s.surfaceType(), pts))
    c, si = math.cos(math.radians(30)), math.sin(math.radians(30))

    def proj(p):
        x, y, zz = p
        return ((x - y) * c, (x + y) * si - zz * 1.2)

    flat = [proj(p) for _, _, pts in polys for p in pts]
    x0, x1 = min(q[0] for q in flat), max(q[0] for q in flat)
    y0, y1 = min(q[1] for q in flat), max(q[1] for q in flat)
    w = 1600
    k = (w - 80) / (x1 - x0)
    h = (y1 - y0) * k + 140
    order = sorted(polys, key=lambda t: (min(p[2] for p in t[2]), -sum(p[0] + p[1] for p in t[2]) / len(t[2])))
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h:.0f}"><rect width="100%" height="100%" fill="white"/>',
           f'<text x="20" y="30" font-size="22" font-family="sans-serif">{title}</text>']
    ly = 55
    for bc, col in colours.items():
        out.append(f'<rect x="20" y="{ly - 14}" width="18" height="14" fill="{col}"/>'
                   f'<text x="45" y="{ly}" font-size="16" font-family="sans-serif">{bc}</text>')
        ly += 22
    for bc, kind, pts in order:
        q = " ".join(f"{(proj(p)[0] - x0) * k + 40:.1f},{(proj(p)[1] - y0) * k + 120:.1f}" for p in pts)
        out.append(f'<polygon points="{q}" fill="{colours.get(bc, "white")}" fill-opacity="0.55" '
                   f'stroke="black" stroke-width="0.8"/>')
    out.append("</svg>")
    svg = path.with_suffix(".svg")
    svg.write_text("\n".join(out))
    pymupdf.open(svg)[0].get_pixmap().save(path)
    svg.unlink()  # only the PNG is used (sheets, deliver); the SVG was never read
    return path
