"""Tree refinement workflow on a project: split a volume into k, mark it done, render
the current level for review and for the next SketchUp pass.

State lives in <project>/draft/: operations.json (every split, as face-carving ops with origin),
applied.dfjson (current volumes), tree/state.json (closed branches, level counter),
tree/atomic.json (cached atomic cells and wall lines from the plan).
"""

from __future__ import annotations

import json
from datetime import date

from shapely.geometry import LineString, Polygon, mapping, shape

from bim2osm import operations
from bim2osm.hierarchy import (
    DEFAULT_MIN_FRACTION,
    DEFAULT_MIN_SOLIDITY,
    carve,
    cell_edges,
    solidity,
    union,
)
from bim2osm.partition import partition
from bim2osm.propose import plate_envelope, registration, write_dxf
from bim2osm.review import _svg, dxf_polylines, render_png


def _dir(project):
    d = project.draft_dir / "tree"
    d.mkdir(exist_ok=True)
    return d


def _state(project) -> dict:
    p = _dir(project) / "state.json"
    return json.loads(p.read_text()) if p.exists() else {"done": [], "level": 0}


def _save_state(project, state: dict) -> None:
    (_dir(project) / "state.json").write_text(json.dumps(state, indent=2, ensure_ascii=False))


def atomic(project, plate: str = "L0") -> tuple[list[Polygon], list[LineString]]:
    cache = _dir(project) / "atomic.json"
    if cache.exists():
        data = json.loads(cache.read_text())
        return [shape(c) for c in data["cells"]], [shape(w) for w in data["walls"]]
    envelope, _ = plate_envelope(project, plate)
    dx, dy = registration(project, plate)
    plan = [[(x - dx, y - dy) for x, y in pl]
            for pl in dxf_polylines(project.root / project.cfg["dwg_backdrop"][plate])]
    cells, walls = partition(plan, envelope)
    cache.write_text(json.dumps({"plate": plate, "cells": [mapping(c) for c in cells],
                                 "walls": [mapping(w) for w in walls]}))
    return cells, walls


def current_rooms(project) -> dict[str, tuple[str, Polygon]]:
    """room id -> (story id, footprint) of the current state (applied, else draft)."""
    applied = project.draft_dir / "applied.dfjson"
    data = json.loads((applied if applied.exists() else project.draft_dir / "draft.dfjson").read_text())
    return {r["identifier"]: (s["identifier"], Polygon([tuple(v[:2]) for v in r["floor_boundary"]]))
            for b in data["buildings"] for s in b["unique_stories"] for r in s["room_2ds"]}


MAX_JOG = 1.0  # m: interior jogs below this are removed after every split/cut
MAX_JOG_RATIO = 0.03  # ... and only if <= 3 % of the dominant adjacent wall (keeps steps in dwellings)


def _append_ops(project, ops: list[dict]) -> dict:
    path = project.draft_dir / "operations.json"
    spec = json.loads(path.read_text()) if path.exists() else {
        "base": {"draft": "draft.dfjson"}, "operations": []}
    ops = ops + [{"id": f"regularize-after-{ops[-1]['id']}", "op": "regularize", "max_jog": MAX_JOG,
                  "max_jog_ratio": MAX_JOG_RATIO,
                  "origin": {"kind": "agent", "ref": "interior jogs <= max_jog simplified; envelope fixed",
                             "accepted_by": "modeller (policy)",
                             "at": date.today().isoformat()}}]
    spec["operations"] += ops
    path.write_text(json.dumps(spec, indent=2, ensure_ascii=False))
    return operations.run(project)


def _absorb_slivers(cells: list[Polygon], min_width: float = 1.2, min_area: float = 4.0) -> list[Polygon]:
    """Cells clipped to a regularized volume can leave strips (a wall moved by <= MAX_JOG): merge
    them into the neighbour they share most boundary with (same rule as partition faces)."""
    from shapely.ops import unary_union as uu

    from bim2osm.partition import _min_width

    cells = list(cells)
    changed = True
    while changed:
        changed = False
        for f in sorted(cells, key=lambda c: c.area):
            if f.area >= min_area and _min_width(f) >= min_width:
                continue
            shared = [(f.boundary.intersection(g.boundary).length, g) for g in cells if g is not f]
            shared = [x for x in shared if x[0] > 1e-6]
            if not shared:
                continue
            g = max(shared, key=lambda x: x[0])[1]
            merged = uu([f, g]).buffer(0)
            if merged.geom_type != "Polygon":
                continue
            cells = [c for c in cells if c is not f and c is not g] + [merged]
            changed = True
            break
    return cells


def split_room(project, room: str, k: int, min_fraction: float = DEFAULT_MIN_FRACTION,
               min_solidity: float = DEFAULT_MIN_SOLIDITY, plate: str = "L0") -> dict:
    rooms = current_rooms(project)
    if room not in rooms:
        raise SystemExit(f"volume {room!r} does not exist; current: {', '.join(sorted(rooms))}")
    if room in _state(project)["done"]:
        raise SystemExit(f"volume {room!r} is marked done")
    story, poly = rooms[room]
    cells, walls = atomic(project, plate)
    clipped = [c.intersection(poly) for c in cells]
    clipped = [c for c in clipped if c.geom_type == "Polygon" and c.area > 0.01]
    clipped = _absorb_slivers(clipped)
    if not clipped:
        raise SystemExit(f"no atomic cells inside {room!r}")
    edges = cell_edges(clipped, walls)
    groups = carve(clipped, edges, list(range(len(clipped))), k, min_fraction, min_solidity)
    if len(groups) < 2:
        return {"room": room, "children": [], "note": "no split satisfies the constraints"}
    parts = [union(clipped, g) for g in groups]  # remainder first, then detached pieces
    names = [f"{room}.{i + 1}" for i in range(len(parts))]
    origin = {"kind": "agent", "ref": f"tree split of {room}: k={k}, min_fraction={min_fraction}, "
              f"min_solidity={min_solidity}", "accepted_by": "pending", "at": date.today().isoformat()}
    ops = []
    order = list(range(1, len(parts))) + [0]  # carve the detached pieces, then the remainder
    for i in order:
        part = parts[i] if parts[i].geom_type == "Polygon" else max(parts[i].geoms, key=lambda g: g.area)
        ops.append({"id": f"tree-{names[i]}", "op": "split", "targets": "auto", "story": story,
                    "polygon": [[round(x, 4), round(y, 4)] for x, y in part.exterior.coords[:-1]],
                    "names": [{"name": names[i], "at": list(part.representative_point().coords[0])}],
                    "origin": origin})
    report = _append_ops(project, ops)
    total = poly.area
    children = [{"name": n, "area": round(p.area, 2), "fraction": round(p.area / total, 3),
                 "solidity": round(solidity(p), 3), "remainder": i == 0,
                 "below_min_fraction": p.area < min_fraction * total}
                for i, (n, p) in enumerate(zip(names, parts, strict=True))]
    return {"room": room, "children": children, "all_applied": report["all_applied"]}


def cut(project, line: list[list[float]], by: str, note: str = "") -> dict:
    """Manual cut: a polyline drawn (or dictated) by a person; splits every volume it divides."""
    op = {"id": f"manual-{len(_ops(project)) + 1:03d}", "op": "split", "targets": "auto",
          "polyline": line, "origin": {"kind": "manual", "by": by, "note": note,
                                       "at": date.today().isoformat()}}
    report = _append_ops(project, [op])
    return next(o for o in report["operations"] if o["id"] == op["id"])


def _ops(project) -> list:
    path = project.draft_dir / "operations.json"
    return json.loads(path.read_text())["operations"] if path.exists() else []


def mark_done(project, room: str) -> None:
    state = _state(project)
    if room not in current_rooms(project):
        raise SystemExit(f"volume {room!r} does not exist")
    if room not in state["done"]:
        state["done"].append(room)
    _save_state(project, state)


def render_level(project, plate: str = "L0") -> dict:
    """Image + DXF of the current volumes (done ones marked) for review and the next pass."""
    state = _state(project)
    state["level"] += 1
    n = state["level"]
    rooms = current_rooms(project)
    envelope, _ = plate_envelope(project, plate)
    dx, dy = registration(project, plate)
    plan = [[(x - dx, y - dy) for x, y in pl]
            for pl in dxf_polylines(project.root / project.cfg["dwg_backdrop"][plate])]
    out = _dir(project)
    labelled = [(p, f"{rid} {p.area:.0f} m2" + (" [done]" if rid in state["done"] else ""))
                for rid, (_, p) in sorted(rooms.items())]
    title = (f"{project.root.name} {plate} - level {n}: {len(rooms)} volumes "
             f"({len(state['done'])} closed)")
    svg = out / f"level-{n:02d}.svg"
    palette = ["rgb(230,25,75)", "rgb(60,180,75)", "rgb(0,130,200)", "rgb(245,130,48)",
               "rgb(145,30,180)", "rgb(70,240,240)", "rgb(240,50,230)", "rgb(210,245,60)",
               "rgb(170,110,40)", "rgb(0,128,128)"]
    svg.write_text(_svg(plan, [], labelled, title, envelope.buffer(8).bounds, colors=palette))
    render_png(svg)
    dxf = out / f"level-{n:02d}.dxf"
    write_dxf(dxf, [], envelope, dx, dy)  # REF_ENVELOPE + empty SPLIT layer
    import ezdxf

    doc = ezdxf.readfile(dxf)
    doc.layers.add("VOLUMES", color=3)
    msp = doc.modelspace()
    for rid, (_, p) in rooms.items():
        msp.add_lwpolyline([(x + dx, y + dy) for x, y in p.exterior.coords[:-1]], close=True,
                           dxfattribs={"layer": "VOLUMES"})
        pt = p.representative_point()
        msp.add_text(rid, height=2.0, dxfattribs={"layer": "VOLUMES"}).set_placement((pt.x + dx, pt.y + dy))
    doc.saveas(dxf)
    from dragonfly.model import Model

    from bim2osm import engine

    src = project.draft_dir / ("applied.dfjson" if (project.draft_dir / "applied.dfjson").exists()
                               else "draft.dfjson")
    data = json.loads(src.read_text())
    osm = engine.to_openstudio(Model.from_dict(data),
                               north_axis=(data.get("user_data") or {}).get("north_axis", 0.0))
    osm_path = out / f"level-{n:02d}.osm"
    osm.save(str(osm_path), True)
    _save_state(project, state)
    return {"level": n, "volumes": {rid: round(p.area, 2) for rid, (_, p) in rooms.items()},
            "done": state["done"], "png": str(svg.with_suffix(".png").relative_to(project.root)),
            "dxf": str(dxf.relative_to(project.root)),
            "osm": str(osm_path.relative_to(project.root)), "osm_spaces": len(osm.getSpaces())}
