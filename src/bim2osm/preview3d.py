"""The volumes and divisions the two editor sessions would give (M20b, third tab of the editor; read only): every room of
F2.2 as its volume, or, while there are no rooms, the storeys and the vertical elements of F2.1; walls cut where rooms
meet, floors and ceilings cut where the rooms of two storeys overlap, each piece exterior, ground, interior or air wall.

An approximation of stage C without Honeybee and OpenStudio (seconds instead of minutes): the levels are built like
`schema.build` builds them (heights, own plates, `room_heights`, `base_floor`, strips closed at integration, canonical
coordinates) with the same functions, and exposed pieces are cut convex like stage C cuts them. No openings, no shading."""

from __future__ import annotations

import itertools
import json
import math

from shapely.geometry import Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
from shapely.strtree import STRtree

from bim2osm.audit import is_small
from bim2osm.board_server import air_wall_pairs, edited_envelope
from bim2osm.layout import plans_of
from bim2osm.rooms import room_polygon
from bim2osm.schema import (
    _clean,
    canonical_coordinates,
    convex_pieces,
    level_spaces,
    schematize,
    simple_pieces,
    space_height,
)


def _pieces(g, min_area: float = 1e-4) -> list[Polygon]:
    return [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > min_area]


def levels_of(project, outline, rooms=None) -> tuple[list[dict], list[str], dict]:
    """The levels of `schema.compile_envelopes` from the sessions, bottom to top; the air wall pairs; and, per space id,
    where it is edited: {stage, level, name, fixed, void}."""
    cfg, where, out, airs = project.cfg, {}, [], []
    s = rooms or outline
    voids = any(z.get("void") for lv in s.levels for z in s.rooms[lv])
    if rooms is not None and not voids:
        polys = rooms.integrated()[0]
        airs = air_wall_pairs(rooms, polys)
    else:  # F2.1, or unassigned area left (integration refuses it): as they are
        polys = {lv: {z["name"]: room_polygon(z) for z in s.rooms[lv] if not z.get("outdoor")} for lv in s.levels}
        airs = air_wall_pairs(rooms, polys) if rooms is not None else []
    A = json.loads((plans_of(project.work) / "levels.json").read_text())
    include, scfg = {x.lower() for x in cfg.get("include_labels", [])}, cfg.get("schema", {})
    for lv in cfg["levels"]:
        name = lv["name"]
        if name not in s.levels:
            continue
        recs = {z["name"]: z for z in s.rooms[name]}
        own = [k for k in outline.levels if outline.base[k] == name and k != name]  # plates with their own outline
        heights = {f"{name}-{p['name']}": float(p.get("height", lv["height"])) for p in cfg.get("plates", {}).get(name, [])}
        rec = edited_envelope(s, name, force=True)
        extras = [(k[len(name) + 1:], _clean(Polygon(rooms.plates.get(k, outline.envs[k]) if rooms is not None else outline.envs[k]))) for k in own]
        extras += [(f["label"], schematize(Polygon(f["polygon"]), scfg)[0]) for f in A[name]["inside_faces"] + A[name]["separate_faces"]
                   if f.get("role") == "labelled" and f.get("label", "").lower() in include]
        level = {"name": name, "height": float(lv["height"]), "polygon": Polygon(rec["polygon"], rec["holes"]), "extras": extras,
                 "extra_heights": {k[len(name) + 1:]: h for k, h in heights.items()},
                 "room_heights": [(tuple(r["at"]), float(r["height"])) for r in cfg.get("room_heights", []) if r.get("level") == name],
                 "rooms": sorted(polys[name].items())}
        out.append(level)
        for n, _ in level["rooms"]:
            where[n.replace(" ", "_")] = {"stage": s.stage, "level": name, "name": n, "fixed": bool(recs[n]["fixed"]),
                                          "void": bool(recs[n].get("void")), "source": recs[n].get("source", "")}
        for k in own:
            where[f"{name}_{k[len(name) + 1:]}".replace(" ", "_")] = {"stage": "outline", "level": k, "name": k, "fixed": False, "void": False, "source": ""}
        for label, _ in extras[len(own):]:
            where[f"{name}_{label}".replace(" ", "_")] = {"stage": "outline", "level": name, "name": label, "fixed": False, "void": False, "source": ""}
    return out, airs, where


def spaces_of(levels: list[dict], base: str) -> tuple[list[dict], dict[str, float]]:
    from bim2osm.stack import _elevations

    canonical_coordinates(levels)
    z = _elevations(levels, base)
    out = []
    for i, lv in enumerate(levels):
        for rid, q in level_spaces(lv):
            if q.is_empty:
                continue
            z0 = z[lv["name"]]
            out.append({"id": rid, "level": i, "poly": orient(q), "z0": z0, "z1": z0 + space_height(lv, rid, q)})
    return out, z


def surfaces(spaces: list[dict], air: list[list[str]] = ()) -> list[dict]:
    """Every surface piece: {space, type: Wall | Floor | RoofCeiling, bc: Outdoors | Ground | Surface, air, ring (seen from
    outside), area, other}."""
    out = []
    lowest = min((s["z0"] for s in spaces), default=0.0)
    airs = {frozenset(p) for p in air}

    def add(i, kind, bc, ring, area, other=None, air=False, holes=()):
        out.append({"space": i, "type": kind, "bc": bc, "ring": ring, "area": area, "other": other, "air": air,
                    **({"holes": holes} if holes else {})})

    # floors and ceilings: on each plane, cut where the spaces above and below overlap
    planes: dict[float, tuple[list, list]] = {}
    for i, s in enumerate(spaces):
        planes.setdefault(round(s["z0"], 3), ([], []))[0].append(i)
        planes.setdefault(round(s["z1"], 3), ([], []))[1].append(i)
    flat = lambda p, z, up: [[x, y, z] for x, y in (orient(_clean(p.buffer(0)), 1.0 if up else -1.0)).exterior.coords[:-1]]
    whole = lambda p: [p] if not p.interiors else simple_pieces(p)
    for z, (floors, ceilings) in planes.items():
        hit: dict[int, list] = {}
        tree = STRtree([spaces[j]["poly"] for j in ceilings]) if ceilings else None
        for i in floors:
            for k in (tree.query(spaces[i]["poly"]) if tree is not None else []):
                j = ceilings[int(k)]
                got = _pieces(spaces[i]["poly"].intersection(spaces[j]["poly"]))
                for p in got:
                    hit.setdefault(("f", i), []).append(p)
                    hit.setdefault(("c", j), []).append(p)
                    for q in whole(p):
                        add(i, "Floor", "Surface", flat(q, z, False), q.area, j)
                        add(j, "RoofCeiling", "Surface", flat(q, z, True), q.area, i)
        for key, kind, ids, up in (("f", "Floor", floors, False), ("c", "RoofCeiling", ceilings, True)):
            for i in ids:
                rest = spaces[i]["poly"].difference(unary_union(hit[key, i])) if (key, i) in hit else spaces[i]["poly"]
                ground = z <= 1e-6 or (kind == "Floor" and z <= lowest + 1e-6)
                for p in _pieces(rest.buffer(-1e-5, join_style="mitre").buffer(1e-5, join_style="mitre")):
                    p = _clean(p) if not p.interiors else p
                    # stage C cuts convex what is exposed; a piece on the ground stays whole, with its holes
                    cut = [p] if ground or p.convex_hull.area - p.area < 1e-4 else convex_pieces(p)
                    for q in cut:
                        add(i, kind, "Ground" if ground else "Outdoors", flat(Polygon(q.exterior), z, up), q.area,
                            holes=[[[x, y, z] for x, y in h.coords[:-1]] for h in q.interiors])

    # walls: the edges of all spaces on the same vertical plane; opposite sides that overlap are the two faces of a wall
    lines: dict[tuple, list] = {}
    for i, s in enumerate(spaces):
        p0 = orient(s["poly"])
        for ring in [p0.exterior, *p0.interiors]:  # the space is on the left of every edge
            for (ax, ay), (bx, by) in itertools.pairwise(ring.coords):
                length = math.hypot(bx - ax, by - ay)
                if length < 1e-6:
                    continue
                ux, uy = (bx - ax) / length, (by - ay) / length
                side = 1 if (ux > 1e-9 or (abs(ux) <= 1e-9 and uy > 0)) else -1
                dx, dy = ux * side, uy * side  # one direction per plane
                off = -dy * ax + dx * ay
                u0, u1 = sorted((dx * ax + dy * ay, dx * bx + dy * by))
                lines.setdefault((round(dx, 4), round(dy, 4), round(off / 2e-3)), []).append((i, side, u0, u1, dx, dy, off))
    for (dx, dy, o), es in list(lines.items()):  # the same plane on the two sides of a rounding step
        near = lines.get((dx, dy, o + 1))
        if near and es and abs(near[0][6] - es[0][6]) < 1e-3:
            near += es
            es.clear()
    for es in lines.values():
        for i, side, u0, u1, dx, dy, off in es:
            s = spaces[i]
            R = box(u0, s["z0"], u1, s["z1"])

            def ring3(p, side=side, dx=dx, dy=dy, off=off):  # seen from outside: counter-clockwise
                pts = list(orient(_clean(p.buffer(0)), 1.0).exterior.coords[:-1])
                out3 = [[round(dx * u - dy * off, 6), round(dy * u + dx * off, 6), v] for u, v in pts]
                return out3 if side == 1 else out3[::-1]
            met = []
            for j, side2, v0, v1, *_ in es:
                if side2 == side or j == i:
                    continue
                t = spaces[j]
                a0, a1, b0, b1 = max(u0, v0), min(u1, v1), max(s["z0"], t["z0"]), min(s["z1"], t["z1"])
                if a1 - a0 > 1e-3 and b1 - b0 > 1e-3:
                    p = box(a0, b0, a1, b1)
                    met.append(p)
                    add(i, "Wall", "Surface", ring3(p), p.area, j, frozenset((s["id"], t["id"])) in airs)
            rest = R.difference(unary_union(met)) if met else R
            bc = "Ground" if s["z1"] <= 1e-6 else "Outdoors"
            for p in _pieces(rest):
                for q in ([p] if p.convex_hull.area - p.area < 1e-4 else convex_pieces(p)):
                    add(i, "Wall", bc, ring3(q), q.area)
    return out


def width(ring: list) -> float:
    """The narrow side of a piece (its minimum rectangle)."""
    n = len(ring)
    if max(p[2] for p in ring) - min(p[2] for p in ring) < 1e-6:
        flat = [(p[0], p[1]) for p in ring]
    else:
        far = max(ring, key=lambda p: math.hypot(p[0] - ring[0][0], p[1] - ring[0][1]))
        length = math.hypot(far[0] - ring[0][0], far[1] - ring[0][1]) or 1.0
        flat = [(((p[0] - ring[0][0]) * (far[0] - ring[0][0]) + (p[1] - ring[0][1]) * (far[1] - ring[0][1])) / length, p[2]) for p in ring]
    r = Polygon(flat).minimum_rotated_rectangle if n > 2 else None
    if r is None or r.geom_type != "Polygon":
        return 0.0
    c = list(r.exterior.coords)
    return min(math.dist(c[0], c[1]), math.dist(c[1], c[2]))


def stacks(spaces: list[dict], where: dict) -> list[int | None]:
    """The vertical stack (0, 1, …) of each space that is a vertical element: the same polygon (IoU >= 0.9) on other storeys."""
    reps: list[Polygon] = []
    out: list[int | None] = []
    for s in spaces:
        if not where.get(s["id"], {}).get("fixed"):
            out.append(None)
            continue
        k = next((n for n, p in enumerate(reps) if p.intersection(s["poly"]).area / p.union(s["poly"]).area >= 0.9), None)
        if k is None:
            reps.append(s["poly"])
            k = len(reps) - 1
        out.append(k)
    return out


def room_types(project, spaces: list[dict], levels: list[dict], where: dict) -> dict[str, str]:
    """The room type of the approved programme per space (F1.1; the rule of the compile), {} without a programme."""
    from bim2osm.layout import from_programme
    from bim2osm.naming import programme_types

    if from_programme(project.cfg) is None:  # {} is on, with the defaults
        return {}
    rooms = {s["id"]: (levels[s["level"]]["name"], s["poly"], where[s["id"]]["fixed"]) for s in spaces
             if s["id"] in where and not where[s["id"]]["void"]}
    try:
        return {k: v[0] for k, v in programme_types(project, rooms).items()}
    except (ValueError, OSError, KeyError, TypeError):
        return {}


def build(project, outline, rooms=None, keep: dict | None = None) -> dict:
    """What the page draws: {north, stories, spaces, surfaces, kind: rooms | outlines, small, unassigned}. `keep`: a dict
    that receives the polygons it was built from ({levels, spaces}, for the model check)."""
    levels, air, where = levels_of(project, outline, rooms)
    base = project.cfg.get("base_floor", project.cfg["levels"][0]["name"])
    spaces, z = spaces_of(levels, base)
    surf = surfaces(spaces, air)
    if keep is not None:
        keep.update(levels=levels, spaces=spaces)
    north = float(project.cfg.get("north_axis", 0.0))
    stack, types = stacks(spaces, where), room_types(project, spaces, levels, where) if rooms is not None else {}
    rnd = lambda ring: [[round(c, 4) for c in p] for p in ring]
    shown = rooms.names() if rooms is not None else {}  # after an integration: rooms by final code
    S = []
    for f in surf:
        w = width(f["ring"])
        az = None
        if f["type"] == "Wall":  # true azimuth of the outward normal
            (ax, ay, _), (bx, by, _) = _base_edge(f["ring"])
            az = round((math.degrees(math.atan2(by - ay, -(bx - ax))) + north) % 360, 2)
        S.append({**f, "ring": rnd(f["ring"]), **({"holes": [rnd(h) for h in f["holes"]]} if f.get("holes") else {}), "area": round(f["area"], 4), "az": az,
                  "small": is_small(f["area"], w), "width": round(w, 3)})
    return {"kind": "rooms" if rooms is not None else "outlines", "north": north,
            "stories": [[lv["name"], round(z[lv["name"]], 3)] for lv in levels],
            "labels": shown,
            "spaces": [{"id": s["id"], "name": where.get(s["id"], {}).get("name", s["id"]),
                        **({"label": shown[where[s["id"]]["name"]]} if where.get(s["id"], {}).get("name") in shown else {}), "level": s["level"],
                        "area": round(s["poly"].area, 2), "height": round(s["z1"] - s["z0"], 3), "type": types.get(s["id"]),
                        "stack": stack[i], "at": [round(c, 3) for c in s["poly"].representative_point().coords[0]],
                        **{k: where.get(s["id"], {}).get(k) for k in ("stage", "void", "fixed")}, "edit": where.get(s["id"], {}).get("level")}
                       for i, s in enumerate(spaces)],
            "colors": project.cfg.get("space_types", {}).get("colors", {}),
            "surfaces": S, "small": sum(f["small"] for f in S), "unassigned": sum(bool(w["void"]) for w in where.values())}


def _base_edge(ring: list) -> tuple:
    """The lowest horizontal edge of a wall, in the order of its ring."""
    best = None
    for a, b in itertools.pairwise([*ring, ring[0]]):
        if abs(a[2] - b[2]) < 1e-6 and (best is None or a[2] < best[0][2] - 1e-6):
            best = (a, b)
    return best or (ring[0], ring[1])
