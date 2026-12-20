"""Room partition proposals from plan linework (generic: works on any drawing, not one project).

Plan lines (draft frame) -> wall lines -> faces that tile a room/envelope:

0. lines on reference/annotation layers are dropped when reading the plan (review.NON_WALL_LAYERS),
   and lines that stick out of the envelope by more than REFERENCE_OVERHANG at both ends are grids or
   axes, not walls (works without layers too);
1. straight segments, grouped by direction (angle tolerance) and by offset along the normal;
   touching collinear pieces are joined; by default only directions of the envelope's edges are
   kept (hatching and symbols drawn as lines, e.g. 45° hatch from a PDF import, are not walls);
2. arrays are dropped: >= ARRAY_MIN parallel pieces with the same extent and close spacing
   (racks, parking bays, column grids) are furniture or structure, not walls;
3. the two faces of a wall collapse to one line at their mean offset (D3: zero-thickness walls);
4. stretches of lines running along a parallel envelope edge within FACADE_MAX are facade faces:
   removed (the rest of the line stays);
5. collinear gaps up to DOOR_GAP are bridged (doors), except passages: a gap whose two ends meet long
   perpendicular walls is a corridor mouth; free ends extend up to END_GAP to the next line or the
   envelope;
6. the network plus the envelope is noded and polygonized; faces narrower than MIN_WIDTH or smaller
   than MIN_AREA, and narrow strips lying mostly on the facade (docks, canopies), are merged into the
   neighbour they share most boundary with.

Every threshold is a parameter, recorded with the proposal. Nothing here decides what a room is:
the result is a proposal for a human.
"""

from __future__ import annotations

import itertools
import math
from collections import defaultdict
from dataclasses import asdict, dataclass

from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import polygonize, unary_union


@dataclass(frozen=True)
class Params:
    angle_tol_deg: float = 0.5
    join_gap: float = 0.05  # m, pieces of one drawn line
    offset_tol: float = 0.03  # m, same line
    array_min: int = 4  # parallel copies with equal extent = array
    array_extent_tol: float = 0.3  # m
    array_spacing_max: float = 4.0  # m
    wall_max: float = 0.45  # m, faces of one wall closer than this collapse to an axis
    facade_max: float = 0.9  # m, lines this close and parallel to the envelope are facade faces
    door_gap: float = 4.0  # m, collinear gaps bridged
    end_gap: float = 4.0  # m, free ends extended to the next line
    min_segment: float = 0.2  # m
    connect_tol: float = 0.1  # m: an end this close to another line is already connected
    min_wall: float = 1.0  # m, shorter wall lines are ignored
    min_width: float = 1.2  # m, narrower faces are merged
    min_area: float = 4.0  # m² (energy-model spaces; smaller cells are fixtures or wall noise)
    envelope_directions_only: bool = True  # walls only along the envelope's edge directions
    reference_overhang: float = 2.0  # m: a line sticking out this far at both ends is a grid/axis
    junction_wall_min: float = 5.0  # m: a gap whose both ends meet perpendicular walls this long
    #                                 is a passage (corridor mouth), not a door: never bridged
    bridge_coverage: float = 0.6  # bridged line must be at least this share drawn (not dotted)
    facade_strip_width: float = 3.0  # m: narrower faces lying mostly on the facade are merged
    facade_strip_share: float = 0.35  # share of the face perimeter on the envelope

    def to_dict(self) -> dict:
        return asdict(self)


DEFAULT = Params()


@dataclass
class Line:
    theta: float  # direction in [0, 180) degrees
    c: float  # offset along the unit normal
    t0: float
    t1: float

    def geom(self) -> LineString:
        ux, uy = math.cos(math.radians(self.theta)), math.sin(math.radians(self.theta))
        nx, ny = -uy, ux
        return LineString([(self.c * nx + self.t0 * ux, self.c * ny + self.t0 * uy),
                           (self.c * nx + self.t1 * ux, self.c * ny + self.t1 * uy)])


def _segments(polylines, p: Params) -> list[Line]:
    out = []
    for pl in polylines:
        for (x1, y1), (x2, y2) in itertools.pairwise(pl):
            length = math.hypot(x2 - x1, y2 - y1)
            if length < p.min_segment:
                continue
            theta = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180.0
            if theta > 180.0 - p.angle_tol_deg:
                theta = 0.0
            ux, uy = math.cos(math.radians(theta)), math.sin(math.radians(theta))
            a, b = x1 * ux + y1 * uy, x2 * ux + y2 * uy
            out.append(Line(theta, -x1 * uy + y1 * ux, min(a, b), max(a, b)))
    return out


def _group_angles(lines: list[Line], tol: float) -> dict[float, list[Line]]:
    groups: dict[float, list[Line]] = {}
    for ln in sorted(lines, key=lambda x: x.theta):
        key = next((k for k in groups if abs(k - ln.theta) <= tol), None)
        if key is None:
            key = ln.theta
            groups[key] = []
        groups[key].append(ln)
    for key, members in groups.items():  # re-express all members on the group's direction
        for ln in members:
            if ln.theta != key:
                g = ln.geom()
                (x1, y1), (x2, y2) = g.coords
                ux, uy = math.cos(math.radians(key)), math.sin(math.radians(key))
                a, b = x1 * ux + y1 * uy, x2 * ux + y2 * uy
                ln.theta, ln.c, ln.t0, ln.t1 = key, -x1 * uy + y1 * ux, min(a, b), max(a, b)
    return groups


def _merge_collinear(lines: list[Line], offset_tol: float, gap: float) -> list[Line]:
    out = []
    lines = sorted(lines, key=lambda x: x.c)
    clusters: list[list[Line]] = []
    for ln in lines:
        if clusters and abs(ln.c - clusters[-1][-1].c) <= offset_tol:
            clusters[-1].append(ln)
        else:
            clusters.append([ln])
    for cl in clusters:
        c = sum(x.c * (x.t1 - x.t0) for x in cl) / max(sum(x.t1 - x.t0 for x in cl), 1e-9)
        spans = sorted((x.t0, x.t1) for x in cl)
        cur = list(spans[0])
        for t0, t1 in spans[1:]:
            if t0 <= cur[1] + gap:
                cur[1] = max(cur[1], t1)
            else:
                out.append(Line(cl[0].theta, c, *cur))
                cur = [t0, t1]
        out.append(Line(cl[0].theta, c, *cur))
    return out


def _drop_arrays(lines: list[Line], p: Params) -> list[Line]:
    by_extent: dict[tuple, list[Line]] = defaultdict(list)
    for ln in lines:
        by_extent[(round(ln.t0 / p.array_extent_tol), round(ln.t1 / p.array_extent_tol))].append(ln)
    drop = set()
    for members in by_extent.values():
        if len(members) < p.array_min:
            continue
        members = sorted(members, key=lambda x: x.c)
        run = [members[0]]
        for ln in members[1:]:
            if ln.c - run[-1].c <= p.array_spacing_max:
                run.append(ln)
            else:
                if len(run) >= p.array_min:
                    drop.update(id(x) for x in run)
                run = [ln]
        if len(run) >= p.array_min:
            drop.update(id(x) for x in run)
    return [ln for ln in lines if id(ln) not in drop]


def _collapse_faces(lines: list[Line], wall_max: float) -> list[Line]:
    """Parallel lines closer than wall_max whose extents overlap become one axis line."""
    lines = sorted(lines, key=lambda x: x.c)
    used = [False] * len(lines)
    out = []
    for i, ln in enumerate(lines):
        if used[i]:
            continue
        group = [ln]
        used[i] = True
        for j in range(i + 1, len(lines)):
            other = lines[j]
            if other.c - group[0].c > wall_max:
                break
            if used[j]:
                continue
            overlap = min(other.t1, max(g.t1 for g in group)) - max(other.t0, min(g.t0 for g in group))
            if overlap > 0.5 * min(other.t1 - other.t0, max(g.t1 - g.t0 for g in group)):
                group.append(other)
                used[j] = True
        w = [g.t1 - g.t0 for g in group]
        c = sum(g.c * wi for g, wi in zip(group, w, strict=True)) / sum(w)
        out.append(Line(ln.theta, c, min(g.t0 for g in group), max(g.t1 for g in group)))
    return out


def _off_facade(ln: Line, envelope: Polygon, p: Params) -> list[Line]:
    """Remove the stretches of `ln` that run along a parallel envelope edge within facade_max
    (facade faces); keep the rest (a wall can continue a facade line, e.g. at a re-entrant corner)."""
    g = ln.geom()
    cs = list(envelope.exterior.coords)
    edges = [LineString([a, b]) for a, b in itertools.pairwise(cs)
             if _angle_close(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0, ln.theta,
                             p.angle_tol_deg)]
    zone = unary_union([e.buffer(p.facade_max, cap_style="flat") for e in edges]) if edges else None
    if zone is None or not g.intersects(zone):
        return [ln]
    rest = g.difference(zone)
    parts = [rest] if rest.geom_type == "LineString" else list(getattr(rest, "geoms", []))
    ux, uy = math.cos(math.radians(ln.theta)), math.sin(math.radians(ln.theta))
    out = []
    for q in parts:
        if q.is_empty or q.length < p.min_wall:
            continue
        (x0, y0), (x1, y1) = q.coords[0], q.coords[-1]
        a, b = x0 * ux + y0 * uy, x1 * ux + y1 * uy
        out.append(Line(ln.theta, ln.c, min(a, b), max(a, b)))
    return out


def _envelope_directions(envelope: Polygon) -> list[float]:
    cs = list(envelope.exterior.coords)
    return [math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0 for a, b in itertools.pairwise(cs)]


def _angle_close(a: float, b: float, tol: float) -> bool:
    d = abs(a - b) % 180.0
    return min(d, 180.0 - d) <= tol


def _bridge(lines: list[Line], others: list[LineString], p: Params) -> list[Line]:
    """Merge collinear lines across gaps <= door_gap unless the gap is a passage."""
    out: list[Line] = []
    lines = sorted(lines, key=lambda x: x.c)
    clusters: list[list[Line]] = []
    tol = p.offset_tol + p.wall_max / 2
    for ln in lines:
        if clusters and abs(ln.c - clusters[-1][-1].c) <= tol:
            clusters[-1].append(ln)
        else:
            clusters.append([ln])
    long_perp = [o for o in others if o.length >= p.junction_wall_min]
    for cl in clusters:
        theta = cl[0].theta
        c = sum(x.c * (x.t1 - x.t0) for x in cl) / sum(x.t1 - x.t0 for x in cl)
        spans = sorted((x.t0, x.t1) for x in cl)
        cur = list(spans[0])
        drawn = cur[1] - cur[0]
        for t0, t1 in spans[1:]:
            gap = t0 - cur[1]
            passage = False
            if 0 < gap <= p.door_gap:
                a, b = Line(theta, c, cur[1], cur[1]).geom(), Line(theta, c, t0, t0).geom()
                pa, pb = Point(a.coords[0]), Point(b.coords[0])
                passage = any(o.distance(pa) <= p.wall_max for o in long_perp) and \
                    any(o.distance(pb) <= p.wall_max for o in long_perp)
            new_drawn = drawn + max(0.0, t1 - max(t0, cur[1]))
            dotted = new_drawn / (max(cur[1], t1) - cur[0]) < p.bridge_coverage
            if gap <= 0 or (gap <= p.door_gap and not passage and not dotted):
                cur[1] = max(cur[1], t1)
                drawn = new_drawn
            else:
                out.append(Line(theta, c, *cur))
                cur, drawn = [t0, t1], t1 - t0
        out.append(Line(theta, c, *cur))
    return out


def wall_lines(polylines, envelope: Polygon, p: Params | None = None) -> list[LineString]:
    p = p or DEFAULT
    groups = _group_angles(_segments(polylines, p), p.angle_tol_deg)
    if p.envelope_directions_only:
        dirs = _envelope_directions(envelope)
        groups = {k: v for k, v in groups.items() if any(_angle_close(k, d, p.angle_tol_deg) for d in dirs)}
    axes_by_group: dict[float, list[Line]] = {}
    outside = envelope.exterior

    def is_reference(ln: Line) -> bool:  # grid / axis / site line: crosses the building and goes on
        g = ln.geom()
        ends = [Point(c) for c in (g.coords[0], g.coords[-1])]
        return all(not envelope.contains(e) and outside.distance(e) > p.reference_overhang for e in ends)

    for key, members in groups.items():
        members = [m for m in _merge_collinear(members, p.offset_tol, p.join_gap) if not is_reference(m)]
        pieces = _merge_collinear(members, p.offset_tol, p.join_gap)
        pieces = _drop_arrays(pieces, p)
        axes = _collapse_faces(pieces, p.wall_max)
        axes_by_group[key] = [q for a in axes for q in _off_facade(a, envelope, p)]
    result: list[LineString] = []
    for key, axes in axes_by_group.items():
        others = [a.geom() for k, v in axes_by_group.items() if not _angle_close(k, key, p.angle_tol_deg)
                  for a in v] + [envelope.exterior]
        result += [a.geom() for a in _bridge(axes, others, p) if a.t1 - a.t0 >= p.min_wall]
    out = []
    for r in result:  # clipped to the envelope: a wall reaching the facade ends on it (connected)
        g = r.intersection(envelope)
        parts = [g] if g.geom_type == "LineString" else list(getattr(g, "geoms", []))
        out += [q for q in parts if q.geom_type == "LineString" and q.length >= p.min_wall]
    return out


def _grow(lines: list[LineString], envelope: Polygon, end_gap: float, connect_tol: float,
          anchor: list[bool], corner_snap: float = 0.9) -> list[LineString]:
    targets = [*lines, envelope.exterior]
    anchor = [*anchor, True]
    corners = [Point(c) for c in envelope.exterior.coords[:-1]]
    out, connectors = [], []
    for i, ln in enumerate(lines):
        (x0, y0), (x1, y1) = ln.coords[0], ln.coords[-1]
        ux, uy = (x1 - x0) / ln.length, (y1 - y0) / ln.length
        ends = []
        for (px, py), sx, sy in (((x0, y0), -ux, -uy), ((x1, y1), ux, uy)):
            here = Point(px, py)
            corner = min(corners, key=here.distance)
            if 1e-9 < here.distance(corner) <= corner_snap and not envelope.exterior.distance(here) < 1e-6:
                # walls meet re-entrant envelope corners: keep the wall straight, join with a short
                # connector (a jog within the zero-thickness simplification, D3)
                ends.append((px, py))
                connectors.append(LineString([(px, py), (corner.x, corner.y)]))
                continue
            near = [(t.distance(here), t) for j, t in enumerate(targets)
                    if j != i and anchor[j] and t.distance(here) <= connect_tol]
            if near:  # touching (within tolerance): snap onto that line so the network is noded
                _, t = min(near, key=lambda x: x[0])
                q = t.interpolate(t.project(here))
                ends.append((q.x, q.y))
                continue
            ray = LineString([(px, py), (px + sx * end_gap, py + sy * end_gap)])
            best = None
            for j, t in enumerate(targets):
                if j == i or not anchor[j]:
                    continue
                hit = ray.intersection(t)
                if hit.is_empty:
                    continue
                d = here.distance(hit)
                if d > connect_tol and (best is None or d < best):
                    best = d
            ends.append((px + sx * best, py + sy * best) if best else (px, py))
        out.append(LineString(ends))
    return out + connectors


def _dangling(lines: list[LineString], envelope: Polygon, tol: float) -> list[bool]:
    targets = [*lines, envelope.exterior]
    out = []
    for i, ln in enumerate(lines):
        free = all(all(j == i or t.distance(Point(e)) > tol for j, t in enumerate(targets))
                   for e in (ln.coords[0], ln.coords[-1]))  # both ends free: a loose piece
        out.append(free)
    return out


def _extend(lines: list[LineString], envelope: Polygon, end_gap: float,
            connect_tol: float = 0.1, target_min: float = 5.0,
            corner_snap: float = 0.9) -> list[LineString]:
    """Free ends grow until they meet a long line (>= target_min) or the envelope; ends within
    connect_tol of a line are snapped onto it. Two passes: lines left with both ends free after the
    first pass (door headers, symbols) do not anchor anything in the second."""
    long_enough = [t.length >= target_min for t in lines]
    first = _grow(lines, envelope, end_gap, connect_tol, long_enough, corner_snap)[:len(lines)]
    loose = _dangling(first, envelope, connect_tol)
    anchor = [ok and not lo for ok, lo in zip(long_enough, loose, strict=True)]
    return _grow(lines, envelope, end_gap, connect_tol, anchor, corner_snap)


def _min_width(poly: Polygon) -> float:
    rect = poly.minimum_rotated_rectangle
    if rect.geom_type != "Polygon":
        return 0.0
    xs = list(rect.exterior.coords)
    return min(math.dist(xs[0], xs[1]), math.dist(xs[1], xs[2]))


def faces(envelope: Polygon, walls: list[LineString], p: Params | None = None) -> list[Polygon]:
    """Faces tiling `envelope` from `walls` (already cleaned). Slivers are merged into neighbours."""
    p = p or DEFAULT
    walls = _extend(walls, envelope, p.end_gap, p.connect_tol, p.junction_wall_min, p.facade_max)
    noded = unary_union(MultiLineString([*walls, envelope.exterior]))
    cells = [f for f in polygonize(noded) if f.representative_point().within(envelope)]
    cells = [f.intersection(envelope) for f in cells]
    cells = [f for f in cells if f.geom_type == "Polygon" and f.area > 1e-6]
    changed = True
    while changed:
        changed = False
        for f in sorted(cells, key=lambda x: x.area):
            width = _min_width(f)
            on_facade = f.boundary.intersection(envelope.exterior).length / f.length
            strip = width < p.facade_strip_width and on_facade >= p.facade_strip_share
            if f.area >= p.min_area and width >= p.min_width and not strip:
                continue
            neighbours = [(f.boundary.intersection(g.boundary).length, g) for g in cells if g is not f]
            neighbours = [(shared, g) for shared, g in neighbours if shared > 1e-6]
            if not neighbours:
                continue
            _, g = max(neighbours, key=lambda x: x[0])
            merged = unary_union([f, g]).buffer(0)
            if merged.geom_type != "Polygon":
                continue
            cells = [c for c in cells if c is not f and c is not g] + [merged]
            changed = True
            break
    return sorted(cells, key=lambda f: (-round(f.centroid.y, 2), round(f.centroid.x, 2)))


def partition(polylines, envelope: Polygon, p: Params | None = None) -> tuple[list[Polygon], list[LineString]]:
    p = p or DEFAULT
    walls = wall_lines(polylines, envelope, p)
    return faces(envelope, walls, p), walls
