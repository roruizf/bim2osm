"""Operations on a draft: an ordered, reproducible list, each with its origin.

operations.json:
  {"base": {"draft": "draft.dfjson", "sha256": "..."},
   "operations": [{"id": "op-001", "op": "split", "targets": ["L0"], "polyline": [[x, y], ...],
                   "names": [{"name": "A", "at": [x, y], "target": "L0"}], "origin": {...}}, ...]}

Ops: split (line / polyline / polygon), split_vertical (= split with a polygon on rooms of several
stories), join, set_height, repeat_story, rectify. Every op runs on a copy of the model that replaces
it only if the op passes all checks; the first rejection stops the run (later ops: skipped).
After each op, adjacency is re-intersected and re-solved per story.

Naming: each `names` entry must name exactly one child (the one whose interior contains `at`;
`target` disambiguates between targets). Unnamed children get `<target>-<n>` in centroid order.
`targets: "auto"` with a polygon = the one room that holds that face (a face equal to its room is a
no-op, so a full tiling can be carved in any order). With a line/polyline: (optionally limited by
`story`) the rooms the cut actually divides; rooms it only
enters by <= AUTO_MAX_OVERSHOOT without dividing are ignored and reported; deeper partial crossings
reject the op (a cut that ends inside a room is a mistake, not an overshoot).
"""

from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import dataclass, field
from pathlib import Path

from dragonfly.model import Model
from dragonfly.room2d import Room2D
from dragonfly.story import Story
from honeybee.typing import valid_string
from ladybug_geometry.geometry2d import LineSegment2D, Point2D, Polygon2D, Polyline2D
from ladybug_geometry.geometry3d import Vector3D
from shapely.geometry import LineString
from shapely.geometry import Point as SPoint
from shapely.geometry import Polygon as SPolygon
from shapely.ops import unary_union

TOLERANCE = 0.01
AREA_TOLERANCE = 0.01  # m², children must add up to the parent
AUTO_MAX_OVERSHOOT = 0.30  # m (G2): a cut may enter a room it does not divide by at most this
RECTIFY_MAX = 0.30  # m (G2): largest pull distance a rectify op may use
ORIGIN_KINDS = {
    "dxf": ("file", "handle"),
    "area_hint": ("ref", "accepted_by"),
    "agent": ("accepted_by",),
    "manual": ("by",),
    "test": (),
}


class Rejected(Exception):
    """An operation that cannot be applied as written. Nothing of it is committed."""


@dataclass
class OpResult:
    id: str
    op: str
    status: str  # applied | rejected | skipped
    detail: str = ""
    created: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    areas: dict[str, float] = field(default_factory=dict)


def _canonical(obj):
    """Sort lists of identified objects: Dragonfly emits some resource lists from sets, whose
    order changes between processes (hash randomization) without changing the model."""
    if isinstance(obj, dict):
        return {k: _canonical(v) for k, v in obj.items()}
    if isinstance(obj, list):
        items = [_canonical(v) for v in obj]
        if items and all(isinstance(v, dict) and "identifier" in v for v in items):
            return sorted(items, key=lambda v: v["identifier"])
        return items  # other lists (vertices, construction layers) keep their order
    return obj


def model_hash(model: Model) -> str:
    """sha256 of the canonical model dict: equal models give equal hashes across processes."""
    return hashlib.sha256(json.dumps(_canonical(model.to_dict()), sort_keys=True).encode()).hexdigest()


def _shapely(room: Room2D) -> SPolygon:
    geo = room.floor_geometry  # Face3D
    holes = [[(p.x, p.y) for p in h] for h in (geo.holes or [])]
    return SPolygon([(p.x, p.y) for p in geo.boundary], holes)


def _stories(model: Model):
    for building in model.buildings:
        yield from ((building, s) for s in building.unique_stories)


def _find(model: Model, rid: str) -> tuple[Story, Room2D]:
    for _, story in _stories(model):
        for room in story.room_2ds:
            if room.identifier == rid:
                return story, room
    raise Rejected(f"target {rid!r} does not exist")


def _all_ids(model: Model) -> set[str]:
    return {r.identifier for _, s in _stories(model) for r in s.room_2ds}


def _valid_id(name: str) -> str:
    """Same rule Dragonfly/Honeybee enforce on identifiers (letters, digits, _ - . ...)."""
    try:
        if not isinstance(name, str) or valid_string(name) != name:
            raise ValueError
    except (AssertionError, ValueError):
        raise Rejected(f"invalid identifier {name!r}") from None
    return name


def _check_origin(origin) -> None:
    if not isinstance(origin, dict) or origin.get("kind") not in ORIGIN_KINDS:
        raise Rejected(f"origin must be an object with kind in {sorted(ORIGIN_KINDS)}")
    missing = [k for k in ORIGIN_KINDS[origin["kind"]] if not origin.get(k)]
    if missing:
        raise Rejected(f"origin of kind {origin['kind']!r} needs {missing}")


def _check_story_geometry(story: Story, changed: list[Room2D]) -> None:
    """No degenerate or self-intersecting room; changed rooms do not overlap any other room."""
    shapes = {id(r): _shapely(r) for r in story.room_2ds}
    for room in changed:
        poly = shapes[id(room)]
        if not poly.is_valid or poly.area <= AREA_TOLERANCE:
            raise Rejected(f"{room.identifier!r} would be degenerate or self-intersecting")
        for other in story.room_2ds:
            if other is room:
                continue
            overlap = poly.intersection(shapes[id(other)]).area
            if overlap > AREA_TOLERANCE:
                raise Rejected(f"{room.identifier!r} would overlap {other.identifier!r} "
                               f"by {overlap:.3f} m²")


def _check_subfaces(room: Room2D, cutter) -> None:
    """Detailed windows/doors on a crossed segment have no split rule yet: reject."""
    if not room.window_parameters:
        return
    for seg, wp in zip(room.floor_segments_2d, room.window_parameters, strict=False):
        if wp is None or type(wp).__name__ in ("SimpleWindowRatio", "SingleWindow"):
            continue  # ratio-based windows are re-derived per child segment by Dragonfly
        segment = LineString([(seg.p1.x, seg.p1.y), (seg.p2.x, seg.p2.y)])
        if segment.intersects(cutter):
            raise Rejected(f"cut crosses detailed sub-faces ({type(wp).__name__}) on {room.identifier}")


def _cutter(op: dict):
    if "line" in op:
        (x1, y1), (x2, y2) = op["line"]
        return LineSegment2D.from_end_points(Point2D(x1, y1), Point2D(x2, y2)), \
            LineString(op["line"]), "split_with_line"
    if "polyline" in op:
        pts = [Point2D(*p) for p in op["polyline"]]
        geo = LineSegment2D.from_end_points(*pts) if len(pts) == 2 else Polyline2D(pts)
        method = "split_with_line" if len(pts) == 2 else "split_with_polyline"
        return geo, LineString(op["polyline"]), method
    if "polygon" in op:
        return Polygon2D([Point2D(*p) for p in op["polygon"]]), SPolygon(op["polygon"]).exterior, \
            "split_with_polygon"
    raise Rejected("split needs one of: line, polyline, polygon")


def _interior_crossing(cutter, room: Room2D) -> float:
    """Length of the cutter strictly inside the room (edges shared with walls do not count)."""
    poly = _shapely(room)
    return cutter.intersection(poly).difference(poly.boundary.buffer(TOLERANCE / 10)).length


def _divide(room: Room2D, geo, method: str) -> list[Room2D]:
    children = getattr(room, method)(geo, TOLERANCE)
    return children if len(children) >= 2 else []


def _name_children(op: dict, plans: list) -> None:
    """plans: [(target_id, children)]. Every names entry must hit exactly one child."""
    existing = set(op["_existing"])
    named: dict[int, str] = {}
    for item in op.get("names", []):
        pt = SPoint(item["at"])
        hits = [c for rid, children in plans if item.get("target") in (None, rid)
                for c in children if _shapely(c).contains(pt)]
        if len(hits) != 1:
            raise Rejected(f"name {item.get('name')!r} at {item['at']} matches {len(hits)} children "
                           "(must be exactly 1; add 'target' or move the point inside one child)")
        if id(hits[0]) in named:
            raise Rejected(f"two names for one child near {item['at']}")
        named[id(hits[0])] = _valid_id(item["name"])
    for rid, children in plans:
        ordered = sorted(children, key=lambda c: (round(_shapely(c).centroid.y, 3),
                                                  round(_shapely(c).centroid.x, 3)))
        if op.get("_face"):  # the largest unnamed piece is what remains of the room: keep its id
            rest = [c for c in children if id(c) not in named]
            if rest:
                named[id(max(rest, key=lambda c: c.floor_area))] = rid
        n = 1
        for child in ordered:
            name = named.get(id(child))
            if name is None:
                while f"{rid}-{n}" in existing:
                    n += 1
                name = _valid_id(f"{rid}-{n}")
                n += 1
            if name in existing:
                raise Rejected(f"name {name!r} already exists")
            existing.add(name)
            child.identifier = name
            child.display_name = name


def _split(model: Model, op: dict, res: OpResult) -> None:
    geo, shp, method = _cutter(op)
    targets = op.get("targets") or [op["target"]]
    ignored = []
    if targets == "auto" and "polygon" in op:  # a face: carve it from the one room that holds it
        face = SPolygon(op["polygon"])
        holders = []
        for _, story in _stories(model):
            if op.get("story") not in (None, story.identifier):
                continue
            for room in story.room_2ds:
                shared = face.intersection(_shapely(room)).area
                if shared > AREA_TOLERANCE:
                    holders.append((shared, room))
        if len(holders) != 1 or holders[0][0] < face.area - max(AREA_TOLERANCE, 1e-4 * face.area):
            raise Rejected(f"face of {face.area:.2f} m² is not inside exactly one room "
                           f"({len(holders)} rooms overlap it)")
        shared, room = holders[0]
        if shared >= room.floor_area - max(AREA_TOLERANCE, 1e-4 * room.floor_area):
            res.detail = f"face equals room {room.identifier!r}: nothing to split"
            if op.get("names"):
                op["_existing"] = _all_ids(model) - {room.identifier}
                _name_children(op, [(room.identifier, [room])])
                res.created, res.removed = [room.identifier], []
            return
        targets = [room.identifier]
        op["_face"] = True
        if not op.get("names"):  # the carved face is named after the op; the rest keeps the name
            op["names"] = [{"name": op["id"], "at": list(face.representative_point().coords[0])}]
    elif targets == "auto":
        targets = []
        for _, story in _stories(model):
            if op.get("story") not in (None, story.identifier):
                continue
            for room in story.room_2ds:
                inside = _interior_crossing(shp, room)
                if inside <= TOLERANCE:
                    continue
                if _divide(room, geo, method):
                    targets.append(room.identifier)
                elif inside <= AUTO_MAX_OVERSHOOT:
                    ignored.append(f"{room.identifier} ({inside:.2f} m overshoot)")
                else:
                    raise Rejected(f"cut enters {room.identifier!r} by {inside:.2f} m without "
                                   "dividing it (ends inside the room?)")
        if not targets:
            raise Rejected("cut divides no room")
    if len(set(targets)) != len(targets):
        raise Rejected(f"repeated targets {targets}")
    removed_ids = set(targets)
    op["_existing"] = _all_ids(model) - removed_ids
    plans, committed = [], []
    for rid in targets:
        story, room = _find(model, rid)
        _check_subfaces(room, shp)
        children = _divide(room, geo, method)
        if not children:
            raise Rejected(f"cut does not divide {rid!r} (line does not cross it)")
        for c in children:  # Dragonfly's line splits do not carry these flags over
            c.is_ground_contact = room.is_ground_contact
            c.is_top_exposed = room.is_top_exposed
        child_area = sum(c.floor_area for c in children)
        if abs(child_area - room.floor_area) > AREA_TOLERANCE:
            raise Rejected(f"children of {rid!r} add up to {child_area:.3f} m², "
                           f"parent {room.floor_area:.3f}")
        plans.append((rid, children))
        committed.append((story, room, children))
    _name_children(op, plans)
    for story, room, children in committed:
        story.room_2ds = [r for r in story.room_2ds if r is not room] + children
        res.removed.append(room.identifier)
        res.created += [c.identifier for c in children]
        res.areas.update({c.identifier: round(c.floor_area, 3) for c in children})
    if ignored:
        res.detail = "ignored overshoot into: " + ", ".join(ignored)


def _join(model: Model, op: dict, res: OpResult) -> None:
    if len(set(op["targets"])) != len(op["targets"]) or len(op["targets"]) < 2:
        raise Rejected("join needs at least two distinct targets")
    found = [_find(model, rid) for rid in op["targets"]]
    if len({id(s) for s, _ in found}) != 1:
        raise Rejected("join targets must be in the same story")
    story = found[0][0]
    rooms = [r for _, r in found]
    for attr in ("floor_height", "floor_to_ceiling_height"):
        values = {round(getattr(r, attr), 3) for r in rooms}
        if len(values) > 1:
            raise Rejected(f"join targets differ in {attr} {sorted(values)}; set_height first")
    union = unary_union([_shapely(r) for r in rooms])
    if union.geom_type != "Polygon":
        raise Rejected("join targets are not contiguous (gaps must be closed by an explicit rectify)")
    total = sum(r.floor_area for r in rooms)
    if abs(union.area - total) > AREA_TOLERANCE:
        raise Rejected(f"join targets overlap or leave slivers ({union.area:.3f} vs {total:.3f} m²)")
    name = _valid_id(op["name"])
    if name in _all_ids(model) - set(op["targets"]):
        raise Rejected(f"name {name!r} already exists")
    boundary = Polygon2D([Point2D(x, y) for x, y in union.exterior.coords[:-1]])
    holes = [Polygon2D([Point2D(x, y) for x, y in h.coords[:-1]]) for h in union.interiors] or None
    joined = Room2D.join_by_boundary(rooms, boundary, holes, identifier=name, tolerance=TOLERANCE)
    if abs(joined.floor_area - total) > AREA_TOLERANCE:
        raise Rejected(f"joined area {joined.floor_area:.3f} m² differs from parts {total:.3f}")
    story.room_2ds = [r for r in story.room_2ds if r not in rooms] + [joined]
    res.removed += list(op["targets"])
    res.created.append(name)
    res.areas[name] = round(joined.floor_area, 3)


def _set_height(model: Model, op: dict, res: OpResult) -> None:
    _, room = _find(model, op["target"])
    h = float(op["floor_to_ceiling"])
    if h <= 0:
        raise Rejected("floor_to_ceiling must be > 0")
    room.floor_to_ceiling_height = h
    res.areas[room.identifier] = round(room.floor_area, 3)


def _repeat_story(model: Model, op: dict, res: OpResult) -> None:
    """v1: stack a copy directly on top of the highest story (typical floors). Anything else is
    rejected until there is a rule for ground contact / exposure in other positions."""
    found = [(b, s) for b, s in _stories(model) if s.identifier == op["story"]]
    if not found:
        raise Rejected(f"story {op['story']!r} does not exist")
    owner, source = found[0]
    new_id = _valid_id(op["new_story"])
    if any(s.identifier == new_id for _, s in _stories(model)):
        raise Rejected(f"story {new_id!r} already exists")
    highest = max(owner.unique_stories, key=lambda s: s.floor_height)
    top = highest.floor_height + highest.floor_to_floor_height
    floor_z = float(op["floor_z"])
    if abs(floor_z - top) > TOLERANCE:
        raise Rejected(f"repeat_story v1 only stacks on top of the highest story (floor_z {top:.3f})")
    new = source.duplicate()
    new.identifier = new_id
    new.move(Vector3D(0, 0, floor_z - source.floor_height))
    existing = _all_ids(model)
    suffix = op.get("suffix", f"-{new_id}")
    for room in new.room_2ds:
        room.identifier = _valid_id(room.identifier + suffix)
        if room.identifier in existing:
            raise Rejected(f"name {room.identifier!r} already exists")
        room.is_ground_contact = False
        room.is_top_exposed = True
    for room in highest.room_2ds:
        room.is_top_exposed = False
    owner.add_stories([new])
    res.created += [r.identifier for r in new.room_2ds]


def _rectify(model: Model, op: dict, res: OpResult) -> None:
    story, room = _find(model, op["target"])
    tol = float(op["tolerance"])
    if not 0 < tol <= RECTIFY_MAX:
        raise Rejected(f"rectify tolerance must be in (0, {RECTIFY_MAX}] m (G2)")
    segs = [LineSegment2D.from_end_points(Point2D(*a), Point2D(*b)) for a, b in op["segments"]]
    before = room.floor_area
    room.pull_to_segments(segs, tol, snap_vertices=True, tolerance=TOLERANCE)
    _check_story_geometry(story, [room])
    res.detail = f"area {before:.3f} -> {room.floor_area:.3f} m² (Δ {room.floor_area - before:+.3f})"
    res.areas[room.identifier] = round(room.floor_area, 3)


def _jogs_removed(polys: dict[str, SPolygon], envelope: SPolygon, max_jog: float,
                  max_jog_ratio: float = 0.03):
    """Collapse interior jogs: a short edge between two parallel edges; the non-facade parallel line
    (the whole collinear wall it belongs to, across all rooms) moves onto the other. Axis-free:
    works on any direction. Returns new polygons and the list of moves."""
    import math

    from shapely.geometry import LineString as SLine

    env_ring = envelope.exterior
    moves = []
    for _ in range(200):  # each pass removes one jog; bounded
        found = None
        for rid, poly in polys.items():
            cs = list(poly.exterior.coords)[:-1]
            n = len(cs)
            for i in range(n):
                a, b = cs[i], cs[(i + 1) % n]
                if math.dist(a, b) >= max_jog or math.dist(a, b) < 1e-6:
                    continue
                prev, nxt = (cs[i - 1], a), (b, cs[(i + 2) % n])
                d1 = (prev[1][0] - prev[0][0], prev[1][1] - prev[0][1])
                d2 = (nxt[1][0] - nxt[0][0], nxt[1][1] - nxt[0][1])
                cross = d1[0] * d2[1] - d1[1] * d2[0]
                if abs(cross) > 1e-6 * math.hypot(*d1) * math.hypot(*d2):
                    continue  # not a step between parallel edges
                on_env = [env_ring.distance(SLine(e)) < 1e-6 and
                          env_ring.buffer(1e-6).contains(SLine(e)) for e in (prev, nxt)]
                if all(on_env):
                    continue  # both sides are facade: a real envelope setback, never moved
                lens = [math.dist(*prev), math.dist(*nxt)]
                if math.dist(a, b) > max_jog_ratio * max(lens):
                    continue  # the step is not negligible next to the dominant wall (small rooms)
                mover = 0 if on_env[1] or (not on_env[0] and lens[0] <= lens[1]) else 1
                if on_env[mover]:
                    continue
                edge, other = (prev, nxt) if mover == 0 else (nxt, prev)
                found = (edge, other)
                break
            if found:
                break
        if not found:
            return polys, moves
        edge, other = found
        ux, uy = edge[1][0] - edge[0][0], edge[1][1] - edge[0][1]
        norm = math.hypot(ux, uy)
        ux, uy = ux / norm, uy / norm
        nx, ny = -uy, ux
        c_from = -edge[0][0] * uy + edge[0][1] * ux
        c_to = -other[0][0] * uy + other[0][1] * ux
        delta = c_to - c_from
        # the collinear wall: every edge of every room on the same line, connected to this edge
        line_pts = set()
        span = [min(p[0] * ux + p[1] * uy for p in edge), max(p[0] * ux + p[1] * uy for p in edge)]
        grew = True
        while grew:
            grew = False
            for poly in polys.values():
                cs = list(poly.exterior.coords)
                for p, q in itertools.pairwise(cs):
                    if all(abs(-v[0] * uy + v[1] * ux - c_from) < 1e-4 for v in (p, q)):
                        t0, t1 = sorted((p[0] * ux + p[1] * uy, q[0] * ux + q[1] * uy))
                        if t1 >= span[0] - 1e-4 and t0 <= span[1] + 1e-4:
                            if t0 < span[0] - 1e-9 or t1 > span[1] + 1e-9:
                                span = [min(span[0], t0), max(span[1], t1)]
                                grew = True
                            line_pts.update({p, q})
        if any(env_ring.buffer(1e-6).contains(SLine([p, q])) for p in line_pts for q in line_pts
               if p != q and abs((p[0] - q[0]) * uy - (p[1] - q[1]) * ux) < 1e-9):
            return polys, moves  # the wall to move runs along the facade somewhere: stop, declare
        new = {}
        for rid, poly in polys.items():
            # the wall moves perpendicular to itself: its ends on a perpendicular facade slide along it
            cs = [(x + nx * delta, y + ny * delta) if (x, y) in line_pts else (x, y)
                  for x, y in poly.exterior.coords]
            q = SPolygon(cs).buffer(0)
            if q.geom_type != "Polygon":
                raise Rejected(f"regularize would split {rid!r}")
            new[rid] = q.simplify(1e-6)
        moves.append({"line_offset_from": round(c_from, 4), "to": round(c_to, 4),
                      "direction": [round(ux, 4), round(uy, 4)], "delta": round(delta, 4)})
        polys = new
    raise Rejected("regularize did not converge")


MAX_AREA_CHANGE = 0.02  # a regularize may not change any room's area by more than this share


def _regularize(model: Model, op: dict, res: OpResult) -> None:
    """Remove interior jogs in a story (all rooms, consistently); the envelope never moves.
    A jog goes only if <= max_jog (m) AND <= max_jog_ratio x the dominant adjacent wall, and no room
    changes area by more than MAX_AREA_CHANGE (2026-10-29: simplify the interior layout;
    thresholds relative so a dwelling keeps its real steps)."""
    max_jog = float(op.get("max_jog", 1.0))
    ratio = float(op.get("max_jog_ratio", 0.03))
    for _, story in _stories(model):
        if op.get("story") not in (None, story.identifier):
            continue
        rooms = list(story.room_2ds)
        polys = {r.identifier: _shapely(r) for r in rooms}
        envelope = unary_union(list(polys.values()))
        if envelope.geom_type != "Polygon":
            raise Rejected("story footprint is not one polygon")
        new, moves = _jogs_removed(polys, envelope, max_jog, ratio)
        if not moves:
            continue
        before = {k: v.area for k, v in polys.items()}
        if abs(sum(p.area for p in new.values()) - sum(before.values())) > AREA_TOLERANCE:
            raise Rejected("regularize changed the total area")
        worst = max((abs(new[k].area - before[k]) / before[k], k) for k in new)
        if worst[0] > MAX_AREA_CHANGE:
            raise Rejected(f"regularize would change {worst[1]!r} by {worst[0]:.1%} (> {MAX_AREA_CHANGE:.0%})")
        if unary_union(list(new.values())).symmetric_difference(envelope).area > AREA_TOLERANCE:
            raise Rejected("regularize changed the story footprint")
        flags = {r.identifier: (r.is_ground_contact, r.is_top_exposed) for r in rooms}
        story.reset_room_2d_boundaries(
            [Polygon2D([Point2D(x, y) for x, y in new[r.identifier].exterior.coords[:-1]]) for r in rooms],
            identifiers=[r.identifier for r in rooms],
            display_names=[r.display_name for r in rooms],
            floor_to_ceiling_heights=[r.floor_to_ceiling_height for r in rooms], tolerance=TOLERANCE)
        for r in story.room_2ds:
            r.is_ground_contact, r.is_top_exposed = flags[r.identifier]
        res.areas.update({k: round(new[k].area - before[k], 3) for k in new
                          if abs(new[k].area - before[k]) > 1e-3})
        res.detail = f"{len(moves)} jog(s) removed in {story.identifier}: " + "; ".join(
            f"wall {m['line_offset_from']} -> {m['to']}" for m in moves)


OPS = {"split": _split, "regularize": _regularize, "split_vertical": _split, "join": _join, "set_height": _set_height,
       "repeat_story": _repeat_story, "rectify": _rectify}


def _solve_adjacency(model: Model) -> None:
    for _, story in _stories(model):
        if len(story.room_2ds) > 1:
            story.intersect_room_2d_adjacency(TOLERANCE)
            story.solve_room_2d_adjacency(TOLERANCE)


def apply(model: Model, operations: list[dict]) -> tuple[Model, list[OpResult]]:
    """Apply in order on copies; stop at the first rejection (later ops are reported as skipped).
    Returns the model after the last applied op and one result per op."""
    results = []
    stopped = False
    for raw in operations:
        op = dict(raw)
        res = OpResult(str(op.get("id", "?")), str(op.get("op", "?")), "skipped")
        results.append(res)
        if stopped:
            continue
        work = model.duplicate()
        try:
            _check_origin(op.get("origin"))
            fn = OPS.get(op.get("op"))
            if fn is None:
                raise Rejected(f"unknown op {op.get('op')!r}")
            if op["op"] == "split_vertical" and "polygon" not in op:
                raise Rejected("split_vertical needs a polygon")
            fn(work, op, res)
            _solve_adjacency(work)
        except Rejected as exc:
            res.status, res.detail = "rejected", str(exc)
        except (KeyError, TypeError, ValueError, AssertionError) as exc:
            res.status, res.detail = "rejected", f"malformed operation: {type(exc).__name__}: {exc}"
        else:
            model = work
            res.status = "applied"
            continue
        res.created, res.removed, res.areas = [], [], {}
        stopped = True
    return model, results


def load_draft(path: Path) -> Model:
    return Model.from_dict(json.loads(path.read_text()))


def run(project) -> dict:
    """Apply <project>/draft/operations.json to draft.dfjson -> applied.dfjson + applied.json."""
    draft_dir = project.draft_dir
    draft_path = draft_dir / "draft.dfjson"
    spec = json.loads((draft_dir / "operations.json").read_text())
    base_sha = hashlib.sha256(draft_path.read_bytes()).hexdigest()
    expected = spec.get("base", {}).get("sha256")
    if expected and expected != base_sha:
        raise SystemExit(f"operations.json was written for another draft (sha256 {expected[:12]}…)")
    model = load_draft(draft_path)
    model, results = apply(model, spec["operations"])
    (draft_dir / "applied.dfjson").write_text(json.dumps(model.to_dict()))
    report = {
        "base": {"draft": "draft.dfjson", "sha256": base_sha},
        "model_sha256": model_hash(model),
        "all_applied": all(r.status == "applied" for r in results),
        "operations": [r.__dict__ for r in results],
        "rooms": {r.identifier: round(r.floor_area, 3) for _, s in _stories(model) for r in s.room_2ds},
    }
    (draft_dir / "applied.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    return report
