"""Stage B3: interior rooms of one level, from the partition strokes of the PDF, inside
the schema envelope (work/B, never changed here). "Room" here is a drawn room of the plan, not an
OpenStudio space or thermal zone (those come later, in C).

1. walls = partition strokes (`widths`) plus doorways bridged (gap <= `door_m` between two collinear
   pieces of the same partition; with `door_widths`, IFC route, also a gap up to `door_max_m` with a drawn
   door in it), thickened;
2. seeds = free pieces inside the envelope >= `min_area` m2 and >= `min_width` m wide, smoothed and made
   rectilinear; small pieces separated only by partitions join (toilet cubicles + lobby); stage-A faces
   (lift shaft, stair void) are fixed rooms and separate seeds;
3. discrete Voronoi of the seeds (5 cm cells) tiles the envelope;
4. coordinates snap to shared X/Y axes: envelope first, then fixed rooms, then the drawn wall axes
   (midline of two parallel strokes), then the line with most edge length (`axis_tol`);
5. nearly rectangular rooms become rectangles (straight against corridors); room-sized leftovers
   become rooms of their own.

The result is a PROPOSAL: work/B/<level>-rooms.dxf (layer B2O_ROOMS, provisional names <level>_R01),
an image over the PDF and a JSON; the modeller corrects lines and names in the DXF.

project.json "rooms": {"widths": [0.51], "door_m": 1.4, "min_area": 4.0, "min_width": 1.2, "axis_tol": 0.45,
                       "door_widths": [0.25], "door_max_m": 4.0,   # IFC route (ifcplan): drawn doors
                       "by_level": {"N-1": {"widths": [0.99, 0.51]}}}   per-level overrides
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

from shapely import affinity
from shapely.geometry import Polygon
from shapely.ops import unary_union

from bim2osm.layout import plans_of, schema_of

MITRE = {"join_style": "mitre", "mitre_limit": 3.0}


def room_polygon(rec: dict) -> Polygon:
    """A room record as a polygon, with its holes (a room around a shaft standing free inside it)."""
    return Polygon(rec["polygon"], rec.get("holes", []))


def _record(name: str, p: Polygon, **extra) -> dict:
    rec = {"name": name, "polygon": [list(c) for c in p.exterior.coords[:-1]], "area": round(p.area, 2)}
    if p.interiors:
        rec["holes"] = [[list(c) for c in h.coords[:-1]] for h in p.interiors]
    return {**rec, **extra}


def _pieces(g) -> list[Polygon]:
    return [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > 1e-6]


DOOR_REACH = 0.25   # m to each side of a gap where a drawn door counts as in it (about half a wall thickness)
DOOR_SHARE = 0.5    # share of the gap length the door strokes must cover (projected on the gap)
DOOR_MAX_M = 4.0    # rooms.door_max_m: a drawn door never bridges a wider gap


def _door_in_gap(a, b, doors, tree) -> bool:
    """True when the door strokes near the gap a-b (within DOOR_REACH of it, alongside it) cover at least
    DOOR_SHARE of its length, projected on it."""
    from shapely.geometry import LineString

    gap = LineString([a, b])
    zone = gap.buffer(DOOR_REACH, cap_style="flat")
    length = gap.length
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    import shapely

    spans = []
    for piece in shapely.intersection(tree.geometries.take(tree.query(zone)), zone):  # one call for every door near it
        for g in getattr(piece, "geoms", [piece]):
            if g.is_empty or g.length < 1e-6:
                continue  # the position of each point along the gap, as LineString.project gives it (clamped to the gap)
            ts = [min(max((x - a[0]) * ux + (y - a[1]) * uy, 0.0), length) for x, y in g.coords]
            spans.append((min(ts), max(ts)))
    covered, end = 0.0, None
    for t0, t1 in sorted(spans):
        if end is None or t0 > end:
            covered += t1 - t0
            end = t1
        elif t1 > end:
            covered += t1 - end
            end = t1
    return covered >= DOOR_SHARE * length


def bridge_doors(segments, door_m: float, tol: float = 0.03, doors=(), door_max_m: float = DOOR_MAX_M) -> list:
    """Doorways are gaps between two collinear pieces of the same partition line: join each free end
    to the nearest collinear end ahead of it within `door_m` (narrow rooms are not filled). With `doors`
    (the drawn door strokes, IFC route), a gap up to `door_max_m` is bridged too when a door lies in it,
    whatever its width (a double door in a storefront); the doors are never partitions themselves.
    The ends are looked up in a grid of cells as large as the reach: only the ends near each one are compared."""
    from shapely import STRtree
    from shapely.geometry import LineString

    doors = [d for d in doors if d.length > 1e-6]
    tree = STRtree(doors) if doors else None
    reach = max(door_m, door_max_m) if doors else door_m
    ends = []  # (point, unit direction pointing out of the segment, end of a drawn stroke)

    def add(a, b, stroke_end):
        d = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
        if d > 1e-6:
            ends.append((a, ((a[0] - b[0]) / d, (a[1] - b[1]) / d), stroke_end))

    for s in segments:
        cs = list(s.coords)
        add(cs[0], cs[1], True)
        add(cs[-1], cs[-2], True)
        if doors:  # a wall drawn as a closed ring: every face of it ends somewhere, wherever the ring starts
            for k in range(1, len(cs) - 1):
                add(cs[k], cs[k - 1], False)
                add(cs[k], cs[k + 1], False)
    cell = lambda p: (int(p[0] // reach), int(p[1] // reach))
    grid: dict[tuple, list[int]] = {}
    for j, (b, _, _) in enumerate(ends):
        grid.setdefault(cell(b), []).append(j)
    out = []
    for i, (a, u, ea) in enumerate(ends):
        cx, cy = cell(a)
        near = sorted(j for gx in (cx - 1, cx, cx + 1) for gy in (cy - 1, cy, cy + 1) for j in grid.get((gx, gy), ()))
        cands = []
        for j in near:  # in the order of `ends`: ties of the sort below keep it
            b, v, eb = ends[j]
            if i == j or u[0] * v[0] + u[1] * v[1] > -0.999:  # must face each other
                continue
            along = (b[0] - a[0]) * u[0] + (b[1] - a[1]) * u[1]
            off = abs(-(b[0] - a[0]) * u[1] + (b[1] - a[1]) * u[0])
            if 0.05 < along <= reach and off <= tol:
                cands.append((along, b, ea and eb))
        # the nearest end that closes: by door_m (stroke ends only, as without doors), or by a door in the gap
        for along, b, by_width in sorted(cands, key=lambda c: c[0]):  # stable: ties keep the old order
            if (by_width and along <= door_m) or (doors and along <= door_max_m and _door_in_gap(a, b, doors, tree)):
                out.append(LineString([a, b]))
                break
    return out


def wall_axes(segments, theta: float = 0.0, max_gap: float = 0.5, min_overlap: float = 0.3):
    """Axes of the drawn walls, in the frame rotated by -`theta`: a wall is two parallel strokes
    `max_gap` apart at most; its axis is their midline, weighted by the length they overlap.
    Returns ({x: weight} of vertical walls, {y: weight} of horizontal walls)."""
    hs, vs = [], []
    for seg in segments:
        cs = list(affinity.rotate(seg, -theta, origin=(0, 0)).coords)
        for (ax, ay), (bx, by) in itertools.pairwise(cs):
            if abs(ay - by) < 1e-3 and abs(bx - ax) > 1e-3:
                hs.append((ay, min(ax, bx), max(ax, bx)))
            elif abs(ax - bx) < 1e-3 and abs(by - ay) > 1e-3:
                vs.append((ax, min(ay, by), max(ay, by)))
    out = []
    for lines in (vs, hs):
        acc: dict[float, float] = {}
        for c, a0, a1 in lines:  # pair each stroke with its nearest overlapping parallel stroke beyond
            best = None
            for d, b0, b1 in lines:
                gap, ov = d - c, min(a1, b1) - max(a0, b0)
                if 0.03 < gap <= max_gap and ov >= min_overlap and (best is None or gap < best[0]):
                    best = (gap, ov)
            if best is not None:
                key = round(c + best[0] / 2, 3)
                acc[key] = acc.get(key, 0.0) + best[1]
        out.append(acc)
    return out[0], out[1]


def door_strokes(page, view: dict, zcfg: dict, k: float, dx: float, dy: float, region) -> list:
    """The drawn door strokes (`rooms.door_widths`, written by ifcplan) in the model frame, near `region`; none
    without the key (PDF route: doorways only by `door_m`)."""
    from bim2osm.pdfplan import _segments

    if not zcfg.get("door_widths"):
        return []
    doors = [affinity.translate(affinity.scale(s, k, k, origin=(0, 0)), dx, dy)
             for s in _segments(page, view["bbox_pt"], zcfg["door_widths"])]
    return [d for d in doors if d.intersects(region)]


def wall_mass(segments, door_m: float, thick: float = 0.04, seal: float = 0.15, doors=(),
              door_max_m: float = DOOR_MAX_M):
    """Strokes plus door bridges (`bridge_doors`; `doors` = drawn door strokes, IFC route), thickened by `thick`;
    small gaps (<= 2 * `seal`) closed."""
    lines = list(segments) + bridge_doors(segments, door_m, doors=doors, door_max_m=door_max_m)
    mass = unary_union([s.buffer(thick, cap_style="flat", **MITRE) for s in lines])
    return mass.buffer(seal, **MITRE).buffer(-seal, **MITRE)


def rectilinear(poly: Polygon, theta: float = 0.0, tol: float = 0.01) -> Polygon:
    """Replace each slanted edge by the L of two axis edges that stays inside (in the frame rotated by
    `theta`): chamfers left by closing become square corners, so Voronoi boundaries stay orthogonal."""
    p = affinity.rotate(poly, -theta, origin=(0, 0))
    pts = list(p.exterior.coords)[:-1]
    out = []
    for i, a in enumerate(pts):
        b = pts[(i + 1) % len(pts)]
        out.append(a)
        if abs(b[0] - a[0]) > tol and abs(b[1] - a[1]) > tol:
            c = (a[0], b[1])  # corner whose triangle is inside the polygon: the L cuts the chamfer off
            if not p.contains(Polygon([a, c, b]).centroid):
                c = (b[0], a[1])
            out.append(c)
    q = Polygon(out).buffer(0)
    q = max(_pieces(q), key=lambda g: g.area) if _pieces(q) else poly
    return affinity.rotate(q, theta, origin=(0, 0))


def seeds(env: Polygon, mass, min_area: float, min_width: float, smooth: float = 0.4,
          join: float = 0.4) -> list[Polygon]:
    """Free pieces, opened by `smooth` (door niches and frame bumps shallower than that disappear,
    so seeds are clean rectangles and grown boundaries stay straight)."""
    free = env.buffer(-0.02, **MITRE).difference(mass)
    free = free.buffer(-smooth, **MITRE).buffer(smooth, **MITRE)
    from bim2osm.schema import principal_angle

    theta = principal_angle(env)
    def ok(p):
        return p.area >= min_area and not p.buffer(-min_width / 2, **MITRE).is_empty

    out, small = [], []
    for p in _pieces(free):
        p = rectilinear(p, theta)
        (out if ok(p) else small).append(p)
    # small pieces separated only by partitions (cubicles of a toilet and its lobby) form one seed
    joined = unary_union([p.buffer(join / 2, **MITRE) for p in small if p.area >= 0.5])
    for g in _pieces(joined):
        g = rectilinear(g.buffer(-join / 2, **MITRE), theta) if not g.buffer(-join / 2, **MITRE).is_empty else g
        if ok(g) and not any(g.intersects(o) for o in out):
            out.append(g)
    return sorted(out, key=lambda p: -p.area)


def grow(env: Polygon, rooms: list[Polygon], cell: float = 0.05, fixed: int = 0) -> list[Polygon]:
    """Tile `env` with `rooms`: every `cell`-sized square of the envelope goes to the nearest seed
    (a discrete Voronoi of the seeds, so boundaries fall halfway between facing seeds = on the wall
    axis). The first `fixed` rooms keep exactly their outline (drawn shafts and voids)."""
    import numpy as np
    import shapely
    from shapely.geometry import box

    from bim2osm.schema import principal_angle

    theta = principal_angle(env)
    e = affinity.rotate(env, -theta, origin=(0, 0))
    rot = [affinity.rotate(r, -theta, origin=(0, 0)) for r in rooms]
    hold = unary_union(rot[:fixed]) if fixed else Polygon()
    x0, y0, x1, y1 = e.bounds
    xs = np.arange(x0 + cell / 2, x1, cell)
    ys = np.arange(y0 + cell / 2, y1, cell)
    xe, ye = x0 + cell * np.arange(xs.size + 1), y0 + cell * np.arange(ys.size + 1)  # cell edges
    gx, gy = np.meshgrid(xs, ys)
    inside = shapely.contains_xy(e, gx, gy) & ~shapely.contains_xy(hold, gx, gy)
    pts = shapely.points(gx[inside], gy[inside])
    free = list(range(fixed, len(rot)))
    dist = np.stack([shapely.distance(pts, rot[i]) for i in free])
    label = np.full(gx.shape, -1)
    label[inside] = np.array(free)[np.argmin(dist, axis=0)]
    out = list(rot[:fixed])
    for i in free:
        boxes = []
        for row in range(label.shape[0]):  # one box per horizontal run of cells
            m = np.flatnonzero(label[row] == i)
            if m.size == 0:
                continue
            breaks = np.flatnonzero(np.diff(m) > 1)
            for a, b in zip(np.r_[0, breaks + 1], np.r_[breaks, m.size - 1], strict=True):
                boxes.append(box(xe[m[a]], ye[row], xe[m[b] + 1], ye[row + 1]))  # shared edges: exact
        out.append(unary_union(boxes).intersection(e).difference(hold) if boxes else Polygon())
    # a seed's cells can be split (around a corner): keep the main piece; snap_axes refills the rest
    out = [max(_pieces(r), key=lambda q: q.area) if _pieces(r) else r for r in out]
    out = out[:fixed] + [r.simplify(cell / 10) for r in out[fixed:]]  # drop the collinear cell vertices
    return [affinity.rotate(r, theta, origin=(0, 0)) for r in out]


def _clusters(values: list[float], anchors: list[float], tol: float,
              weak: list[float] = (), weight: dict[float, float] | None = None,
              axes: dict[float, float] | None = None) -> dict[float, float]:
    """Map each value to an axis: first onto the nearest envelope coordinate (`anchors`) within `tol`;
    the rest onto the nearest `weak` anchor (edge of a drawn shaft) within `tol`; what is left is
    snapped to the heaviest drawn wall axis (`axes`) within 0.3 m; what is left is
    grouped (values within `tol` of the group start) and takes the value with the most edge length
    (`weight`: the main wall line, not a frame or a door niche), else the median."""
    weight = weight or {}
    out: dict[float, float] = {}
    rest = []
    for v in sorted(set(values)):
        for pool in (anchors, weak):
            near = [a for a in pool if abs(a - v) <= tol]
            if near:
                out[v] = min(near, key=lambda a: abs(a - v))
                break
        else:
            walls = [a for a in (axes or {}) if abs(a - v) <= min(tol, 0.3)]
            if walls:  # the drawn wall axis with the most length nearby
                out[v] = max(walls, key=lambda a: axes[a])
            else:
                rest.append(v)
    i = 0
    while i < len(rest):
        j = i
        while j + 1 < len(rest) and rest[j + 1] - rest[i] <= tol:
            j += 1
        group = rest[i:j + 1]
        rep = max(group, key=lambda v: (weight.get(v, 0.0), -abs(v - group[len(group) // 2])))
        out.update({v: rep for v in group})
        i = j + 1
    return out


def snap_axes(env: Polygon, rooms: list[Polygon], tol: float = 0.3, fixed: int = 0,
              walls: tuple[dict, dict] | None = None) -> list[Polygon]:
    """Snap every room vertex to shared X / Y axes (clusters within `tol`, envelope coordinates win):
    jogs and 45-degree chamfers left by growth collapse onto the wall axes, and neighbours keep
    exactly the same edges. Overlaps go to the earlier room; gaps to the longest-sharing neighbour.
    The first `fixed` rooms (drawn shafts, voids) only move onto the envelope or onto each other, and
    win overlaps."""
    from bim2osm.schema import principal_angle
    from bim2osm.stack import _clean

    theta = principal_angle(env)
    rot = [affinity.rotate(r, -theta, origin=(0, 0)) for r in rooms]
    e = affinity.rotate(env, -theta, origin=(0, 0))
    ex, ey = zip(*e.exterior.coords, strict=True)
    near = min(tol, 0.3)  # drawn shafts and voids only close a wall-thickness gap to the envelope
    fmx = _clusters([x for r in rot[:fixed] for x, _ in r.exterior.coords], list(ex), near)
    fmy = _clusters([y for r in rot[:fixed] for _, y in r.exterior.coords], list(ey), near)
    rot[:fixed] = [Polygon([(fmx[x] if abs(fmx[x] - x) <= near else x, fmy[y] if abs(fmy[y] - y) <= near else y)
                            for x, y in r.exterior.coords]).buffer(0) for r in rot[:fixed]]
    fx = [x for r in rot[:fixed] for x, _ in r.exterior.coords]
    fy = [y for r in rot[:fixed] for _, y in r.exterior.coords]
    xs = [x for r in rot[fixed:] for x, _ in r.exterior.coords]
    ys = [y for r in rot[fixed:] for _, y in r.exterior.coords]
    wx: dict[float, float] = {}
    wy: dict[float, float] = {}
    for r in rot[fixed:]:  # edge length along each axis value
        for (ax, ay), (bx, by) in itertools.pairwise(r.exterior.coords):
            if abs(ax - bx) < 1e-9:
                wx[ax] = wx.get(ax, 0.0) + abs(by - ay)
            elif abs(ay - by) < 1e-9:
                wy[ay] = wy.get(ay, 0.0) + abs(bx - ax)
    ax, ay = walls or ({}, {})
    mx, my = _clusters(xs, list(ex), tol, fx, wx, ax), _clusters(ys, list(ey), tol, fy, wy, ay)
    snapped = rot[:fixed] + [Polygon([(mx[x], my[y]) for x, y in r.exterior.coords]).buffer(0) for r in rot[fixed:]]
    out: list = []
    for i, r in enumerate(snapped):
        r = r.intersection(e)
        if out:
            r = r.difference(unary_union(out))
        out.append(unary_union(_pieces(r)) if _pieces(r) else Polygon())  # drop lines/points
    left = e.difference(unary_union(out))
    for piece in sorted(_pieces(left), key=lambda p: -p.area):
        shared = [(r.boundary.intersection(piece.buffer(1e-3)).length, i) for i, r in enumerate(out) if i >= fixed]
        if not shared or max(shared)[0] <= 0:  # only touches a fixed room (strip beside a shaft)
            shared = [(r.boundary.intersection(piece.buffer(1e-3)).length, i) for i, r in enumerate(out)]
        if shared and max(shared)[0] > 0:
            k = max(shared)[1]
            out[k] = unary_union([out[k], piece])
    out = [r.buffer(0) for r in out]  # snapped coordinates are exact copies: shared edges match
    for _ in range(3):  # a room touching a piece only at a corner is split: give the piece away
        moved = False
        for i, r in enumerate(out):
            parts = sorted(_pieces(r), key=lambda q: -q.area)
            for piece in parts[1:]:
                shared = [(o.boundary.intersection(piece.buffer(1e-3)).length, j) for j, o in enumerate(out) if j != i]
                if shared and max(shared)[0] > 1e-3:
                    k = max(shared)[1]
                    out[k] = unary_union([out[k], piece])
                    out[i] = parts[0]
                    moved = True
        if not moved:
            break
    final = [max(_pieces(r), key=lambda q: q.area) if _pieces(r) else Polygon() for r in out]
    for _ in range(3):  # whatever is still uncovered goes to a neighbour sharing an edge (stays one piece)
        left = [q for q in _pieces(e.difference(unary_union(final))) if q.area > 1e-3]
        if not left:
            break
        for piece in left:
            for length, k in sorted(((o.boundary.intersection(piece.buffer(1e-3)).length, j)
                                     for j, o in enumerate(final) if j >= fixed), reverse=True):
                u = unary_union([final[k], piece])
                if length > 1e-2 and u.geom_type == "Polygon":
                    final[k] = u
                    break
    return [affinity.rotate(_clean(Polygon(r.exterior)) if not r.is_empty and not r.interiors else r,
                            theta, origin=(0, 0)) for r in final]  # holes kept: a room around a shaft


def _despike(poly: Polygon, eps: float = 1e-6) -> Polygon:
    """Drop zero-width spikes and collinear vertices (left by unions of touching pieces)."""
    import shapely

    def outline_minus_holes(ext, holes) -> Polygon:
        # holes subtracted as one union: two holes that touch (a lift beside a stair, both standing in a
        # car park) merge into one valid hole instead of making the polygon invalid, which make_valid
        # would then "repair" by dropping a hole (the room would cover the stair)
        q = shapely.make_valid(Polygon(ext))
        if holes:
            q = q.difference(unary_union([shapely.make_valid(Polygon(h)) for h in holes]))
        return max(_pieces(q), key=lambda g: g.area) if _pieces(q) else poly  # spikes come out as lines

    q = outline_minus_holes(poly.exterior.coords, [i.coords for i in poly.interiors])
    q = q.buffer(-eps, join_style="mitre").buffer(eps, join_style="mitre")  # opening: hair-thin spikes go
    q = max(_pieces(q), key=lambda g: g.area) if _pieces(q) else poly
    out = outline_minus_holes(q.exterior.simplify(1e-4), [i.simplify(1e-4) for i in q.interiors])
    return out if out.is_valid else q


def _best_rectangle(room: Polygon, forbidden=None) -> tuple[Polygon, float]:
    """Axis rectangle (corners on the room's own coordinates) with the highest IoU with the room,
    not overlapping `forbidden` (shafts, other rectangles)."""
    from shapely.geometry import box

    xs = sorted({round(x, 6) for x, _ in room.exterior.coords})
    ys = sorted({round(y, 6) for _, y in room.exterior.coords})
    best, score = room, 0.0
    for x0, x1 in itertools.combinations(xs, 2):
        for y0, y1 in itertools.combinations(ys, 2):
            r = box(x0, y0, x1, y1)
            if forbidden is not None and r.intersection(forbidden).area > 1e-4:
                continue
            inter = r.intersection(room).area
            iou = inter / (r.area + room.area - inter)
            if iou > score:
                best, score = r, iou
    return best, score


def rectangles(env: Polygon, rooms: list[Polygon], fixed: int = 0, min_iou: float = 0.75,
               min_piece: float = 2.0, min_width: float = 1.0) -> list[Polygon]:
    """Rooms are rectangles: each nearly rectangular room (IoU >= `min_iou` with its best axis
    rectangle) becomes that rectangle, straight against its neighbours. The rectangle takes from
    non-rectangular neighbours only (corridors), never from shafts or other rectangles; what it
    leaves becomes its own room if it is room-sized (>= `min_piece` m2, >= `min_width` m wide, e.g. a
    lobby behind a lift), else goes to the neighbour sharing the longest edge."""
    from bim2osm.schema import principal_angle

    theta = principal_angle(env)
    rot = [affinity.rotate(r, -theta, origin=(0, 0)) for r in rooms]
    e = affinity.rotate(env, -theta, origin=(0, 0))
    rect = [False] * len(rot)
    for i in sorted(range(fixed, len(rot)), key=lambda k: rot[k].area):
        room = rot[i]
        if room.geom_type != "Polygon" or room.is_empty or room.interiors:
            continue
        room = _despike(room)  # collinear spikes would add fake coordinates
        blockers = [j for j in range(len(rot)) if j != i and (j < fixed or rect[j])]
        r, iou = _best_rectangle(room, unary_union([rot[j] for j in blockers]) if blockers else None)
        if iou < min_iou or iou > 1 - 1e-6:
            rect[i] = iou > 1 - 1e-6
            continue
        r = r.intersection(e)
        for j in range(len(rot)):
            if j != i and j not in blockers:
                rot[j] = unary_union(_pieces(rot[j].difference(r))) if _pieces(rot[j].difference(r)) else Polygon()
        rest = room.difference(r)
        rot[i], rect[i] = r, True
        for piece in sorted(_pieces(rest), key=lambda q: -q.area):
            if piece.area >= min_piece and not piece.buffer(-min_width / 2, join_style="mitre").is_empty:
                rot.append(piece)
                rect.append(False)
                continue
            shared = [(o.boundary.intersection(piece.buffer(1e-3)).length, j) for j, o in enumerate(rot)
                      if j >= fixed and j != i and not o.is_empty]
            if shared and max(shared)[0] > 1e-2:
                k = max(shared)[1]
                rot[k] = unary_union([rot[k], piece])
    out = [_despike(max(_pieces(r), key=lambda q: q.area)) if _pieces(r) else r for r in rot]
    return [affinity.rotate(r, theta, origin=(0, 0)) for r in out if not r.is_empty]


def reading_order(rooms: list[Polygon], row: float = 1.0) -> list[Polygon]:
    """Top to bottom in rows (inner points within `row` m of the row's first one), left to right."""
    pts = sorted(((r.representative_point(), r) for r in rooms), key=lambda t: -t[0].y)
    rows: list[list] = []
    for p, r in pts:
        if rows and rows[-1][0][0].y - p.y <= row:
            rows[-1].append((p, r))
        else:
            rows.append([(p, r)])
    return [r for line in rows for _, r in sorted(line, key=lambda t: t[0].x)]


def frozen_verticals(out: Path, level: str, env: Polygon) -> list[Polygon] | None:
    """The vertical elements frozen in F2.1 (<level>-verticals.json), or None when the level has none frozen.
    A vertical drawn inside another one (a lift inside its staircase) is cut out of the larger one, so the
    fixed rooms never overlap (files written before holes were kept store the outer ring only)."""
    f = out / f"{level}-verticals.json"
    if not f.exists():
        return None
    polys = [Polygon(v["polygon"], v.get("holes", [])).buffer(0) for v in json.loads(f.read_text())["verticals"]]
    polys = sorted((p.intersection(env) for p in polys), key=lambda p: p.area)
    outv = []
    for p in polys:
        for q in outv:
            p = p.difference(q)
        outv.append(max(_pieces(p), key=lambda g: g.area) if _pieces(p) else p)
    return [p for p in outv if not p.is_empty]


def _give_back(rooms, srcs, fixed, free, sources, whole):
    """Rooms without a seed (pieces split off while growing or squaring) join the room grown from the IFC
    space that covers most of them, else the room sharing the longest edge; only when the union stays one
    polygon. Pieces that cannot join stay rooms (shown to the modeller)."""
    rooms, srcs = list(rooms), list(srcs)
    for _ in range(3):
        moved = False
        for i in range(fixed, len(rooms)):
            if srcs[i] or rooms[i].is_empty:
                continue
            r = rooms[i]
            by_space = sorted(((r.intersection(w).area, sources[k]) for k, w in enumerate(whole)), reverse=True)
            targets = [j for a, lab in by_space if a > 0.3 * r.area for j in range(fixed, len(rooms)) if srcs[j] == lab]
            targets += sorted((j for j in range(fixed, len(rooms)) if j != i and srcs[j] and not rooms[j].is_empty),
                              key=lambda j: -rooms[j].boundary.intersection(r.buffer(1e-3)).length)
            for j in targets:
                if rooms[j].boundary.intersection(r.buffer(1e-3)).length < 0.05:
                    continue
                u = unary_union([rooms[j], r]).buffer(0)
                if u.geom_type == "Polygon":
                    rooms[j], rooms[i], moved = u, Polygon(), True
                    break
        if not moved:
            break
    keep = [k for k in range(len(rooms)) if k < fixed or not rooms[k].is_empty]
    return [rooms[k] for k in keep], [srcs[k] for k in keep]


def assign_leftovers(env: Polygon, rooms: list[Polygon], fixed: int, min_area: float = 1e-3,
                     min_shared: float = 0.05) -> tuple[list[Polygon], list[dict]]:
    """Pieces of the envelope no room covers (the exterior-wall strip around a frozen vertical element: the
    vertical keeps its own face) go to the room that is not fixed and shares the longest edge with them, when the
    union stays one polygon (the rule of shafts and of fix_strips). Returns the rooms and one
    record per piece: {area, to (room index), shared_m, polygon}; a piece with no such neighbour gets to=None and
    stays unassigned (the editor shows it)."""
    rooms = list(rooms)
    left = env.difference(unary_union(rooms)).buffer(-1e-6, **MITRE).buffer(1e-6, **MITRE)
    log = []
    for piece in sorted(_pieces(left), key=lambda g: -g.area):
        if piece.area < min_area:
            continue
        near = piece.buffer(1e-3)
        best = sorted(((rooms[j].boundary.intersection(near).length, j) for j in range(fixed, len(rooms))
                       if not rooms[j].is_empty), reverse=True)
        to = None
        for shared, j in best:
            if shared < min_shared:
                break
            u = unary_union([rooms[j], piece]).buffer(0)
            if u.geom_type == "Polygon":
                rooms[j], to = u, j
                break
        log.append({"area": round(piece.area, 2), "to": to, "shared_m": round(best[0][0], 3) if best else 0.0,
                    "polygon": [list(c) for c in piece.exterior.coords[:-1]]})
    return rooms, log


def programme_spaces(project, level: str) -> list[dict]:
    """The rooms and verticals phase 2 found on `level` (`spaces.json`), a compound room (`programme.merge`) as one;
    [] for a project without an IFC."""
    from bim2osm.programme import merge_groups, merged_space

    f = plans_of(project.work) / "ifcplan" / "spaces.json"
    if not f.exists():
        return []
    spaces = json.loads(f.read_text())
    rule = (project.cfg.get("programme") or {}).get("merge")
    for g in merge_groups(spaces, level, rule):  # the F1.1 merge (no wall between) gives one seed, not several
        ids = {m["guid"] for m in g}
        spaces = [x for x in spaces if x["guid"] not in ids] + [merged_space(g, rule)]
    return [s for s in spaces if s["level"] == level and s.get("polygon") and s["kind"] in ("room", "vertical")]


def seeds_of(project, level: str) -> str:
    """What the room proposal of a storey starts from (`rooms.seeds`, also by storey): the rooms phase 2 found
    ("ifc_spaces") whenever there are any, else the free pieces between the walls ("walls")."""
    cfg = project.cfg.get("rooms", {})
    said = cfg.get("by_level", {}).get(level, {}).get("seeds", cfg.get("seeds"))
    return said or ("ifc_spaces" if any(s["kind"] == "room" for s in programme_spaces(project, level)) else "walls")


def ifc_seeds(project, level: str, env: Polygon, taken, exclude: list[str]) -> tuple[list[Polygon], list[str], list[Polygon]]:
    """Seeds from the IFC spaces of `level` (work/A/ifcplan/spaces.json): every room of the programme, and
    every vertical space that is not a frozen vertical (e.g. a stair kept as a room), clipped to the
    envelope and out of the fixed rooms. Spaces whose long name starts with an `exclude` entry (e.g. SHAFT)
    give no seed: their floor goes to the neighbouring rooms. A space drawn inside a larger one (rooms in
    the holes of a big space) is cut out of it. Returns the seeds, a label per seed ("<number> <name>") and
    the whole IFC polygon of each seed (to give leftover pieces back to the space they come from)."""
    ex = tuple(e.upper() for e in exclude)
    cands = []
    for s in programme_spaces(project, level):
        if str(s.get("long_name") or "").upper().startswith(ex) if ex else False:
            continue
        p = Polygon(s["polygon"]).buffer(0).intersection(env)
        if p.is_empty or p.area < 0.5:
            continue
        if s["kind"] == "vertical" and p.intersection(taken).area > 0.5 * p.area:
            continue  # already a frozen vertical (stair, lift)
        cands.append((p, f"{s['name']} {s.get('long_name') or ''}".strip()))
    seeds_, labels, whole, used = [], [], [], Polygon()
    for p, lab in sorted(cands, key=lambda t: t[0].area):
        q = p.difference(unary_union([used, taken.buffer(0.02, **MITRE)]))
        pcs = _pieces(q)
        if not pcs:
            continue
        q = max(pcs, key=lambda g: g.area)
        if q.area < 0.5:
            continue
        seeds_.append(q)
        labels.append(lab)
        whole.append(p)
        used = unary_union([used, q])
    return seeds_, labels, whole


def propose(project, level: str) -> dict:
    """Rooms for `level` from the PDF view, over the stage-B envelope of that level."""
    import pymupdf

    from bim2osm.pdfplan import PT, _segments

    cfg = project.cfg
    zcfg = {"widths": [0.51], "door_m": 1.4, "min_area": 4.0, "min_width": 1.2,
            **{k: v for k, v in cfg.get("rooms", {}).items() if k != "by_level"},
            **cfg.get("rooms", {}).get("by_level", {}).get(level, {})}  # a level may be drawn differently
    A = json.loads((plans_of(project.work) / "levels.json").read_text())[level]
    B = json.loads((schema_of(project.work) / "levels.json").read_text())
    env = Polygon(B["envelopes"][level])
    view = cfg["views"][level]
    k = PT * float(view["scale"])
    dx, dy = A["frame_shift"][:2]
    page = pymupdf.open(project.root / cfg["pdf"])[int(view.get("page", cfg.get("page", 0)))]
    segs = [affinity.translate(affinity.scale(s, k, k, origin=(0, 0)), dx, dy)
            for s in _segments(page, view["bbox_pt"], zcfg["widths"])]
    segs = [s for s in segs if s.intersects(env)]
    mass = wall_mass(segs, float(zcfg["door_m"]), doors=door_strokes(page, view, zcfg, k, dx, dy, env),
                     door_max_m=float(zcfg.get("door_max_m", DOOR_MAX_M)))
    fixed = frozen_verticals(schema_of(project.work), level, env)
    if fixed is None:  # no F2.1 freeze: stage-A faces (lift shaft, stair void)
        fixed = [Polygon(f["polygon"]).simplify(1e-6).intersection(env) for f in A["inside_faces"] + A["separate_faces"]
                 if f.get("role") in ("vertical", "unknown") and env.contains(Polygon(f["polygon"]).representative_point())]
    taken = unary_union(fixed) if fixed else Polygon()
    if seeds_of(project, level) == "ifc_spaces":  # the IFC rooms of the programme (F1.1) seed the tiling
        free, sources, whole = ifc_seeds(project, level, env, taken, zcfg.get("seed_exclude", []))
    else:
        free = seeds(env, unary_union([mass, taken.buffer(0.05, **MITRE)]), float(zcfg["min_area"]),
                     float(zcfg["min_width"]))  # shafts and voids separate seeds like walls do
        sources, whole = [None] * len(free), None
    if not free:  # no seed bigger than rooms.min_area (a roof hatch, sweep F-09): what the fixed ones leave
        free = [p for p in _pieces(env.difference(taken)) if p.area > 0.01]
        sources = [None] * len(free)
    rooms = grow(env, fixed + free, fixed=len(fixed))
    from bim2osm.schema import principal_angle

    walls = wall_axes(segs, principal_angle(env))
    rooms = snap_axes(env, rooms, float(zcfg.get("axis_tol", 0.45)), fixed=len(fixed), walls=walls)
    rooms = rectangles(env, rooms, fixed=len(fixed))
    rooms = rooms[:len(fixed)] + reading_order(rooms[len(fixed):])
    # a room keeps the label of the seed it holds most of (leftover rooms made by `rectangles` hold none)
    srcs = ["vertical (phase 3)"] * len(fixed)
    for r in rooms[len(fixed):]:
        best = max(((r.intersection(s).area, k) for k, s in enumerate(free) if sources[k]), default=(0, None))
        srcs.append(sources[best[1]] if best[1] is not None and best[0] > 0.5 * free[best[1]].area else None)
    if whole is not None:  # IFC seeds: a leftover piece (no seed) goes back to the room of the IFC space it lies in
        rooms, srcs = _give_back(rooms, srcs, len(fixed), free, sources, whole)
    rooms, assigned = assign_leftovers(env, rooms, len(fixed))  # e.g. the wall strip around a frozen stair
    union = unary_union(rooms)
    overlap = sum(r.area for r in rooms) - union.area
    records = [_record(f"{level}_R{i + 1:02d}", r, fixed=i < len(fixed), **({"source": s} if s else {}))
               for i, (r, s) in enumerate(zip(rooms, srcs, strict=True))]
    for a in assigned:
        a["to"] = records[a["to"]]["name"] if a["to"] is not None else None
        if a["to"]:
            next(z for z in records if z["name"] == a["to"]).setdefault("absorbed", []).append(
                {"area": a["area"], "shared_m": a["shared_m"], "polygon": a["polygon"]})
    return {"level": level, "rooms": records, "envelope_area": round(env.area, 2), "assigned_leftovers": assigned,
            "coverage": round(union.intersection(env).area / env.area, 4), "overlap_m2": round(overlap, 3),
            "mass": mass, "segments": segs}


def read_rooms(dxf: Path) -> dict[str, Polygon]:
    """Rooms of a (possibly corrected) <level>-rooms.dxf: closed polylines on B2O_ROOMS, each named by
    the B2O_ROOMS text inside it."""
    import ezdxf
    from shapely.geometry import Point

    msp = ezdxf.readfile(dxf).modelspace()
    polys = [Polygon([(v[0], v[1]) for v in e.get_points("xy")]) for e in msp.query('LWPOLYLINE[layer=="B2O_ROOMS"]')]
    texts = [(Point(t.dxf.align_point if t.dxf.hasattr("align_point") else t.dxf.insert), t.dxf.text)
             for t in msp.query('TEXT[layer=="B2O_ROOMS"]')]
    owner: dict[int, list[str]] = {i: [] for i in range(len(polys))}
    for pt, n in texts:  # a name belongs to the smallest outline around it (a lift inside the parking)
        inside = [i for i, poly in enumerate(polys) if poly.contains(pt)]
        if inside:
            owner[min(inside, key=lambda i: polys[i].area)].append(n)
    out = {}
    for i, poly in enumerate(polys):
        if len(owner[i]) != 1:
            raise ValueError(f"{dxf}: a room needs exactly one name inside it, found {owner[i]}")
        out[owner[i][0]] = poly
    for n, p in list(out.items()):  # a room inside another is a hole of it
        inner = [q for m, q in out.items() if m != n and p.contains(q)]
        if inner:
            out[n] = p.difference(unary_union(inner))
    return out


def _retile(env: Polygon, rooms: dict[str, Polygon], fixed: set[str], prefer_not: set[str],
            target: str | None = None) -> None:
    """Make `rooms` tile `env` again: overlaps were already removed by the caller; split rooms keep
    their main piece; every uncovered piece goes to the neighbour sharing the longest edge (not a fixed
    room, preferably not one in `prefer_not`)."""
    for n, r in list(rooms.items()):
        parts = sorted(_pieces(r), key=lambda q: -q.area)
        rooms[n] = parts[0] if parts else Polygon()
    for _ in range(3):
        left = [q for q in _pieces(env.difference(unary_union(list(rooms.values())))) if q.area > 1e-4]
        if not left:
            break
        for piece in sorted(left, key=lambda q: -q.area):
            cand = sorted(((r.boundary.intersection(piece.buffer(1e-3)).length, n not in prefer_not, n)
                           for n, r in rooms.items() if n not in fixed and not r.is_empty),
                          key=lambda t: (t[2] == target, t[1], t[0]), reverse=True)
            for length, _, n in cand:
                u = unary_union([rooms[n], piece])
                if length > 1e-2 and u.geom_type == "Polygon":
                    rooms[n] = _despike(u)
                    break
    for n in [n for n, r in rooms.items() if r.is_empty]:
        del rooms[n]


def _reference_lines(out: Path, level: str, rooms: dict[str, Polygon] | None = None) -> list[tuple[str, float, float, float]]:
    """Axis-parallel edges (axis, coordinate, from, to) of a level's rooms and of its extras (B DXF).
    `rooms`: that level's rooms when they are not read from its DXF (a board session)."""
    import ezdxf

    polys = list((rooms if rooms is not None else read_rooms(out / f"{level}-rooms.dxf")).values())
    if (out / f"{level}.dxf").exists():
        msp = ezdxf.readfile(out / f"{level}.dxf").modelspace()
        polys += [Polygon([(v[0], v[1]) for v in e.get_points("xy")])
                  for e in msp.query('LWPOLYLINE[layer=="B2O_EXTRA"]')]
    lines = []
    for p in polys:
        for ring in [p.exterior] + list(p.interiors):
            for (ax, ay), (bx, by) in itertools.pairwise(ring.coords):
                if abs(ax - bx) < 1e-6:
                    lines.append(("x", ax, min(ay, by), max(ay, by)))
                elif abs(ay - by) < 1e-6:
                    lines.append(("y", ay, min(ax, bx), max(ax, bx)))
    return lines


STRIP_MAX_DIST = 0.10    # m: lines this close to a line of the next level are a strip
STRIP_MAX_CHANGE = 0.02  # default: a room may change this much (cumulative) to close strips; per op


def close_strips(rooms: dict[str, Polygon], fixed: set[str], ref: list, max_dist: float = STRIP_MAX_DIST,
                 max_change: float = STRIP_MAX_CHANGE) -> list[dict]:
    """D20 strip rule: a wall shared by two rooms of this level that runs within `max_dist` of a
    parallel line of the reference level (rooms or extras below/above) moves onto it, so floors and
    ceilings meet without strips. Applied only if every room keeps its shape (same vertex count) and
    changes its area by <= `max_change` cumulatively (against its area before any move); envelope
    and fixed rooms never move. Moves are tried one by one, all reported (applied or kept and why)."""
    from shapely.geometry import box

    base = {n: p.area for n, p in rooms.items()}
    names = [n for n in rooms if n not in fixed]
    cands = []  # (axis, c, new, a, b, strip)
    for a, b in itertools.combinations(names, 2):
        shared = rooms[a].boundary.intersection(rooms[b].boundary)
        for g in [g for g in getattr(shared, "geoms", [shared]) if g.geom_type == "LineString" and g.length > 0.3]:
            (x0, y0), (x1, y1) = g.coords[0], g.coords[-1]
            axis = "x" if abs(x0 - x1) < 1e-6 else "y" if abs(y0 - y1) < 1e-6 else None
            if axis is None:
                continue
            c = x0 if axis == "x" else y0
            lo, hi = sorted((y0, y1) if axis == "x" else (x0, x1))
            near = [(abs(rc - c), rc) for ax, rc, rlo, rhi in ref
                    if ax == axis and 1e-4 < abs(rc - c) <= max_dist and min(hi, rhi) - max(lo, rlo) >= 0.5 * (hi - lo)]
            if near:
                new = min(near)[1]
                strip = box(min(c, new), lo, max(c, new), hi) if axis == "x" else box(lo, min(c, new), hi, max(c, new))
                cands.append((axis, round(c, 4), round(new, 4), a, b, strip))

    def attempt(group):
        trial = dict(rooms)
        for _, _, _, a, b, strip in group:
            pa, pb = trial[a], trial[b]
            if pa.intersection(strip).area < 1e-6:  # the strip lies in b: a takes it
                trial[a], trial[b] = unary_union([pa, strip.intersection(pb)]), pb.difference(strip)
            else:
                trial[a], trial[b] = pa.difference(strip), unary_union([pb, strip.intersection(pa)])
        touched = {n for g in group for n in g[3:5]}
        for n in touched:
            q = trial[n]
            if q.geom_type != "Polygon" or len(_despike(q).exterior.coords) != len(_despike(rooms[n]).exterior.coords):
                return None, f"{n.split('_')[-1]} would change shape", {n: 1.0}
        changes = {n: abs(trial[n].area - base[n]) / base[n] for n in touched}
        worst = max(changes, key=changes.get)
        if changes[worst] > max_change + 1e-9:
            return None, f"{worst.split('_')[-1]} would change {changes[worst]:.2%} (> {max_change:.0%})", changes
        return {n: _despike(trial[n]) for n in touched}, "", changes

    moves = []
    lines: dict[tuple, list] = {}
    for cand in cands:
        lines.setdefault(cand[:3], []).append(cand)
    for (axis, c, new), group in lines.items():
        # the whole line first (a corridor along it keeps its shape); a room that breaks the rule is
        # dropped with its pieces of the line and the rest is tried again
        pending = list(group)
        while pending:
            done, why, changes = attempt(pending)
            if done:
                rooms.update(done)
                moves.append({"axis": axis, "from": c, "to": new, "applied": True, "why": "",
                              "rooms": sorted({n for g in pending for n in g[3:5]}),
                              "changes": {n.split("_")[-1]: round(v, 4) for n, v in changes.items()}})
                break
            culprit = max(changes, key=changes.get)
            out = [g for g in pending if culprit in g[3:5]]
            moves.append({"axis": axis, "from": c, "to": new, "applied": False, "why": why,
                          "rooms": sorted({n for g in out for n in g[3:5]})})
            pending = [g for g in pending if culprit not in g[3:5]]
    return moves


def _short(n: str) -> str:
    return n.split("_", 1)[1] if "_" in n else n


def _axis_lines(rooms: dict[str, Polygon], env: Polygon | None = None) -> list[tuple[str, float, float, float, str | None]]:
    """(axis, coordinate, lo, hi, owner) of every axis-parallel edge; owner None = the envelope."""
    out = []
    rings = [(n, r) for n, p in rooms.items() for r in [p.exterior, *p.interiors]]
    if env is not None:
        rings.append((None, env.exterior))
    for owner, ring in rings:
        for (ax, ay), (bx, by) in itertools.pairwise(ring.coords):
            if abs(ay - by) < 1e-6 and abs(ax - bx) > 1e-4:
                out.append(("y", ay, min(ax, bx), max(ax, bx), owner))
            elif abs(ax - bx) < 1e-6 and abs(ay - by) > 1e-4:
                out.append(("x", ax, min(ay, by), max(ay, by), owner))
    return out


def fix_strips(order: list[str], rooms: dict[str, dict[str, Polygon]], fixed: dict[str, set[str]],
               envs: dict[str, Polygon], max_gap: float = 0.15, max_change: float = 0.05,
               min_overlap: float = 0.3) -> list[dict]:
    """Close the strips left between consecutive storeys (the same pairs the editor's pre-check lists:
    parallel lines 1 mm-`max_gap` apart overlapping >= `min_overlap` m). Bottom-up, for each strip the room
    edge of the upper storey moves onto the line below (else the lower room edge onto the line above);
    the move is the editor's own `move_edge` (rooms stay tiled, may gain a vertex) and is kept only if no
    touched room changes more than `max_change` of its area (cumulative). Envelopes and vertical elements
    never move. `rooms` is changed in place; every strip is reported (fixed or kept, and why)."""
    base = {lv: {n: p.area for n, p in rs.items()} for lv, rs in rooms.items()}
    log, moved = [], set()

    def n_strips(lv, rs):  # strips of storey `lv` (with rooms `rs`) against both neighbours
        k, total = order.index(lv), 0
        mine = _axis_lines(rs, envs[lv])
        for other in [order[j] for j in (k - 1, k + 1) if 0 <= j < len(order)]:
            theirs = _axis_lines(rooms[other], envs[other])
            for ax, c, a0, a1, _ in mine:
                for bx, d, b0, b1, _ in theirs:
                    if ax == bx and 0.001 < abs(c - d) <= max_gap and min(a1, b1) - max(a0, b0) >= min_overlap:
                        total += 1
        return total
    for lo_lv, up_lv in itertools.pairwise(order):
        tried = set()
        for _ in range(200):
            pairs, lower = [], _axis_lines(rooms[lo_lv], envs[lo_lv])
            for ax, c, a0, a1, o in _axis_lines(rooms[up_lv], envs[up_lv]):
                for bx, d, b0, b1, o2 in lower:
                    gap, ov = abs(c - d), min(a1, b1) - max(a0, b0)
                    if ax == bx and 0.001 < gap <= max_gap and ov >= min_overlap:
                        mid = (max(a0, b0) + min(a1, b1)) / 2
                        pairs.append((gap, ax, round(c, 4), round(d, 4), o, o2, mid))
            pairs = [p for p in sorted(pairs, key=lambda p: p[:4]) if p[1:4] not in tried]
            if not pairs:
                break
            gap, ax, c, d, o, o2, mid = pairs[0]
            tried.add((ax, c, d))
            done, why = None, []
            sides = [(up_lv, o, c, d), (lo_lv, o2, d, c)]

            def anchored(lv, frm, up_lv=up_lv, lo_lv=lo_lv, ax=ax, mid=mid):  # the storey's other neighbour has a
                k = order.index(lv)                                            # line there: moving it opens a new strip
                other = order[k + 1] if lv == up_lv and k + 1 < len(order) else order[k - 1] if lv == lo_lv and k > 0 else None
                return other is not None and any(bx == ax and abs(bc - frm) < 1e-3 and min(b1, mid + 1) - max(b0, mid - 1) > 0
                                                 for bx, bc, b0, b1, _ in _axis_lines(rooms[other], envs[other]))
            sides.sort(key=lambda t: anchored(t[0], t[2]))  # first the side whose line is not shared with its other neighbour
            for lv, owner, frm, to in sides:
                if owner is None or owner in fixed[lv]:
                    why.append(f"{lv}: {'envelope' if owner is None else 'vertical'}")
                    continue
                trial = dict(rooms[lv])
                at = (frm, mid) if ax == "x" else (mid, frm)
                try:
                    touched = move_edge(trial, fixed[lv], envs[lv], owner, at, ax, to)
                except ValueError as e:
                    why.append(f"{lv}: {e}")
                    continue
                if (lv, ax, round(to, 4), round(frm, 4)) in moved or n_strips(lv, trial) > n_strips(lv, rooms[lv]):
                    why.append(f"{lv}: moving {_short(owner)} opens more strips than it closes")
                    continue  # an equal count passes the strip on to the next storey (a stack of rooms follows), never back
                ch = {n: abs(trial[n].area - base[lv][n]) / base[lv][n] for n in touched if base[lv].get(n)}
                worst = max(ch, key=ch.get) if ch else None
                if worst and ch[worst] > max_change + 1e-9:
                    why.append(f"{lv}: {_short(worst)} would change {ch[worst]:.1%}")
                    continue
                rooms[lv].update({n: trial[n] for n in touched})
                moved.add((lv, ax, round(frm, 4), round(to, 4)))
                done = {"level": lv, "room": _short(owner), "axis": ax, "from": frm, "to": to,
                        "changes": {_short(n): round(v, 4) for n, v in ch.items()}}
                break
            log.append({"between": f"{lo_lv}/{up_lv}", "axis": ax, "lines": [c, d], "gap_cm": round(gap * 100, 1),
                        "fixed": done is not None, **({"move": done} if done else {"why": "; ".join(why)})})
    return log


def _settle(rooms: dict[str, Polygon], trial: dict[str, Polygon], touched: set[str], voids) -> None:
    """Commit an edit: every touched room stays one piece and keeps some area; an unassigned area (a
    deleted room, `voids`) may shrink to nothing or break in pieces (normalize_voids sorts them)."""
    for k in touched:
        q = trial[k]
        if k in voids:
            trial[k] = unary_union(_pieces(q)) if _pieces(q) else Polygon()
            continue
        if q.is_empty or q.area < 1e-4:
            raise ValueError(f"{_short(k)} would disappear")
        if len(_pieces(q)) != 1:
            raise ValueError(f"{_short(k)} would be split in two")
        trial[k] = _despike(_pieces(q)[0])
    rooms.update({k: trial[k] for k in touched})


def normalize_voids(rooms: dict[str, Polygon], voids: set[str], source: dict | None = None,
                    outdoor: set[str] | None = None) -> None:
    """Unassigned areas (and patios, `outdoor`, a subset): empty ones go, one broken in pieces becomes
    several (V01, V01b, ...), each keeping its kind."""
    for v in sorted(voids):
        parts = sorted((q for q in _pieces(rooms.get(v, Polygon())) if q.area > 1e-4), key=lambda q: -q.area)
        if not parts:
            rooms.pop(v, None)
            voids.discard(v)
            if outdoor is not None:
                outdoor.discard(v)
            continue
        rooms[v] = _despike(parts[0])
        for i, q in enumerate(parts[1:], start=1):
            name = f"{v}{chr(ord('a') + i)}"
            rooms[name] = _despike(q)
            voids.add(name)
            if outdoor is not None and v in outdoor:
                outdoor.add(name)
            if source is not None:
                source[name] = source.get(v, "unassigned")


def _new_void_name(level: str, rooms) -> str:
    i = 1
    while f"{level}_V{i:02d}" in rooms:
        i += 1
    return f"{level}_V{i:02d}"


def move_line(rooms: dict[str, Polygon], fixed: set[str], env: Polygon, at, axis: str, to: float,
              voids: set[str] = frozenset()) -> set[str]:
    """Move a whole line: every room edge on the coordinate through `at`, as far as those edges run on
    without a break, moves to `to`. The rooms behind the line take the strip in front of them, the rooms
    in front lose it. The outline does not move here (that is move_envelope_edge): a line that would
    leave area outside every room is refused."""
    from shapely.geometry import Point, box

    c, u = (at[1], at[0]) if axis == "y" else (at[0], at[1])
    if abs(to - c) < 1e-6:
        return set()
    ivs = []
    for k, q in rooms.items():
        if k in fixed:
            continue
        for ring in [q.exterior, *q.interiors]:
            for (ax, ay), (bx, by) in itertools.pairwise(ring.coords):
                if axis == "y" and abs(ay - by) < 1e-6 and abs(ay - c) <= 1e-3:
                    ivs.append((min(ax, bx), max(ax, bx), k))
                elif axis == "x" and abs(ax - bx) < 1e-6 and abs(ax - c) <= 1e-3:
                    ivs.append((min(ay, by), max(ay, by), k))
    spans = []
    for lo, hi, _ in sorted(ivs):
        if spans and lo <= spans[-1][1] + 1e-6:
            spans[-1][1] = max(spans[-1][1], hi)
        else:
            spans.append([lo, hi])
    span = next((sp for sp in spans if sp[0] - 1e-3 <= u <= sp[1] + 1e-3), None)
    if span is None:
        raise ValueError(f"no room edge on {axis} = {c} at {at}")

    def band(a: float, b: float) -> Polygon:
        return box(a, min(c, to), b, max(c, to)) if axis == "y" else box(min(c, to), a, max(c, to), b)
    fixed_u = unary_union([rooms[k] for k in fixed]) if fixed else Polygon()
    d = 1e-4 * (1 if to > c else -1)
    gains: dict[str, list] = {}
    for lo, hi, k in ivs:
        if hi < span[0] - 1e-6 or lo > span[1] + 1e-6:
            continue
        mid = (lo + hi) / 2
        probe = Point(mid, c + d) if axis == "y" else Point(c + d, mid)
        if not rooms[k].contains(probe):  # the line moves away from this room: it grows
            piece = band(lo, hi).intersection(env).difference(fixed_u)
            if piece.area > 1e-6:
                gains.setdefault(k, []).append(piece)
    if not gains:
        raise ValueError("that line cannot move that way (outline or shaft in front)")
    trial, touched = dict(rooms), set()
    for g, pieces in gains.items():
        add = unary_union(pieces)
        trial[g] = unary_union([trial[g], add])
        touched.add(g)
        for k in rooms:
            if k != g and k not in fixed and trial[k].intersection(add).area > 1e-6:
                trial[k] = trial[k].difference(add)
                touched.add(k)
    before = unary_union(list(rooms.values())).area
    after = unary_union(list(trial.values())).area
    if abs(before - after) > 1e-3:
        raise ValueError("that line runs on the outline: unlock the outline to move it")
    _settle(rooms, trial, touched, voids)
    return touched


def split_path(rooms: dict[str, Polygon], fixed: set[str], pts) -> tuple[str, list[Polygon]]:
    """Cut the room (or unassigned area) the drawn path runs through, from edge to edge. The path is a
    polyline (orthogonal segments in the editor); its ends are stretched 1 cm so a point snapped onto
    the edge (to the millimetre) still crosses it. Returns the room and its pieces, largest first."""
    from shapely.geometry import LineString, Point
    from shapely.ops import split as shp_split

    pts = [tuple(map(float, p)) for p in pts]
    if len(pts) < 2:
        raise ValueError("a cut needs at least two points")

    def stretch(a, b, d=0.01):
        n = max(1e-9, ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5)
        return (b[0] + (b[0] - a[0]) / n * d, b[1] + (b[1] - a[1]) / n * d)
    path = LineString([stretch(pts[1], pts[0])] + pts[1:-1] + [stretch(pts[-2], pts[-1])])
    probe = Point((pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2)
    name = next((k for k, q in rooms.items() if q.buffer(1e-6).contains(probe)), None)
    if name is None:
        raise ValueError("the cut does not start inside a room")
    if name in fixed:
        raise ValueError(f"{_short(name)} is fixed (shaft / void): it is not cut")
    pieces = sorted((q for q in _pieces(shp_split(rooms[name], path)) if q.area > 1e-4), key=lambda q: -q.area)
    if len(pieces) < 2:
        raise ValueError(f"the line must run from edge to edge of {_short(name)}")
    return name, pieces


def edge_at(poly: Polygon, at, axis: str, tol: float = 1e-3) -> tuple[float, float, float] | None:
    """The axis-parallel edge of `poly` through point `at`: (coordinate, lo, hi). axis "y" = a
    horizontal edge (it moves in y), "x" = a vertical edge."""
    px, py = at
    for ring in [poly.exterior, *poly.interiors]:
        for (ax, ay), (bx, by) in itertools.pairwise(ring.coords):
            if axis == "y" and abs(ay - by) < 1e-6 and abs(ay - py) <= tol and min(ax, bx) - tol <= px <= max(ax, bx) + tol:
                return ay, min(ax, bx), max(ax, bx)
            if axis == "x" and abs(ax - bx) < 1e-6 and abs(ax - px) <= tol and min(ay, by) - tol <= py <= max(ay, by) + tol:
                return ax, min(ay, by), max(ay, by)
    return None


def move_edge(rooms: dict[str, Polygon], fixed: set[str], env: Polygon, name: str, at, axis: str,
              to: float, voids: set[str] = frozenset()) -> set[str]:
    """Move one axis-parallel edge of room `name` to coordinate `to`. The strip between the old and the
    new line changes hands: growing, the room takes it from whatever it covers (never from the
    envelope's outside or a fixed room); shrinking, it goes to the rooms across the old line, by the
    stretch each one shares, and what nobody across takes goes to the neighbour sharing the longest
    boundary with it. Every touched room must stay one piece. Returns the touched names."""
    from shapely.geometry import LineString, Point, box

    r = rooms[name]
    e = edge_at(r, at, axis)
    if e is None:
        raise ValueError(f"{_short(name)} has no {'horizontal' if axis == 'y' else 'vertical'} edge at {at}")
    c, lo, hi = e
    if abs(to - c) < 1e-6:
        return set()

    def band(a: float, b: float, u0: float, u1: float) -> Polygon:  # [a,b] along the edge, [u0,u1] across
        return box(a, min(u0, u1), b, max(u0, u1)) if axis == "y" else box(min(u0, u1), a, max(u0, u1), b)
    strip = band(lo, hi, c, to)
    mid, d = (lo + hi) / 2, 1e-4 * (1 if to > c else -1)
    probe = Point(mid, c + d) if axis == "y" else Point(c + d, mid)
    fixed_u = unary_union([rooms[k] for k in fixed]) if fixed else Polygon()
    trial = dict(rooms)
    touched = {name}
    if not r.contains(probe):  # the edge moves away from the room: it grows
        add = strip.intersection(env).difference(fixed_u)
        if add.area < 1e-6:
            raise ValueError(f"{_short(name)}: that edge cannot move outside the envelope or into a shaft")
        trial[name] = unary_union([r, add])
        for k, q in rooms.items():
            if k != name and k not in fixed and q.intersection(add).area > 1e-6:
                trial[k] = q.difference(add)
                touched.add(k)
    else:  # it shrinks: what it loses goes across the old line
        lost = r.intersection(strip)
        trial[name] = r.difference(strip)
        line = LineString([(lo, c), (hi, c)]) if axis == "y" else LineString([(c, lo), (c, hi)])
        given = []
        for k, q in rooms.items():
            if k == name or k in fixed:
                continue
            shared = q.boundary.intersection(line)
            for g in getattr(shared, "geoms", [shared]):
                if g.geom_type != "LineString" or g.length < 1e-4:
                    continue
                cs = [p[0] for p in g.coords] if axis == "y" else [p[1] for p in g.coords]
                piece = lost.intersection(band(min(cs), max(cs), c, to))
                if piece.area > 1e-6:
                    trial[k] = unary_union([trial[k], piece])
                    given.append(piece)
                    touched.add(k)
        rest = lost.difference(unary_union(given)) if given else lost
        for piece in sorted(_pieces(rest), key=lambda q: -q.area):  # nobody across: the neighbour beside it
            if piece.area <= 1e-4:
                continue
            cand = sorted(((trial[k].boundary.intersection(piece.buffer(1e-3)).length, k) for k in rooms
                           if k != name and k not in fixed and not trial[k].is_empty), reverse=True)
            for length, k in cand:
                u = unary_union([trial[k], piece])
                if length > 1e-2 and u.geom_type == "Polygon":
                    trial[k] = u
                    touched.add(k)
                    break
            else:
                raise ValueError(f"{_short(name)}: no neighbouring room takes the {piece.area:.2f} m2 it gives up "
                                 "(envelope or shaft side)")
    _settle(rooms, trial, touched, voids)
    return touched


def notch_edge(rooms: dict[str, Polygon], fixed: set[str], env: Polygon, axis: str, c: float, lo: float, hi: float,
               to: float, voids: set[str] = frozenset()) -> set[str]:
    """A jog in an edge shared by rooms: the stretch [lo, hi] of the line at `c` moves to `to`. The rooms behind that
    stretch (on the side it moves away from) take the strip, each one its own part; the rooms in front lose it. Nothing
    overlaps and nothing is left over; a vertical element and the outline never move. Returns the touched names."""
    from shapely.geometry import box

    lo, hi, side = min(lo, hi), max(lo, hi), 1 if to > c else -1
    if hi - lo < 0.05 or abs(to - c) < 1e-3:
        raise ValueError("the jog is too small (5 cm of edge, 1 mm of depth at least)")

    def band(a: float, b: float, u0: float, u1: float) -> Polygon:
        return box(a, min(u0, u1), b, max(u0, u1)) if axis == "y" else box(min(u0, u1), a, max(u0, u1), b)

    def stretch(g) -> list[tuple[float, float]]:  # [lo, hi] along the edge of each piece
        out = []
        for q in _pieces(g):
            x0, y0, x1, y1 = q.bounds
            out.append((x0, x1) if axis == "y" else (y0, y1))
        return out
    strip = band(lo, hi, c, to)
    if strip.difference(env.buffer(1e-6)).area > 1e-6:
        raise ValueError("the jog leaves the outline of the storey")
    thin = 2e-3
    behind, ahead = band(lo, hi, c, c - side * thin), band(lo, hi, c, c + side * thin)
    parts, covered = [], 0.0
    for k, q in rooms.items():
        for a, b in stretch(q.intersection(behind)):
            if b - a < 1e-4:
                continue
            if q.intersection(band(a, b, c, c + side * thin)).area > 1e-3 * thin:
                raise ValueError(f"that stretch is not an edge between two rooms (it runs inside {_short(k)})")
            if k in fixed:
                raise ValueError(f"{_short(k)} is a vertical element: its edge is not jogged here")
            if k in voids:
                raise ValueError(f"{_short(k)} is unassigned: make it a room or merge it first")
            parts.append((k, a, b))
            covered += b - a
    if covered < (hi - lo) - 1e-3 or ahead.difference(unary_union(list(rooms.values())).buffer(1e-6)).area > 1e-4 * thin:
        raise ValueError("that stretch is not an edge between two rooms")
    for k in fixed:
        if rooms[k].intersection(strip).area > 1e-6:
            raise ValueError(f"the jog would cut {_short(k)}, a vertical element")
    trial, touched = dict(rooms), set()
    for k, q in rooms.items():
        if k not in fixed and q.intersection(strip).area > 1e-9:
            trial[k] = q.difference(strip)
            touched.add(k)
    parts.sort(key=lambda t: t[1])
    for i, (k, a, b) in enumerate(parts):  # the parts meet exactly: no sliver between two rooms behind
        a, b = lo if i == 0 else parts[i - 1][2], hi if i == len(parts) - 1 else b
        trial[k] = unary_union([trial[k], band(a, b, c, to)])
        touched.add(k)
    _settle(rooms, trial, touched, voids)
    return touched


def move_envelope_edge(env: Polygon, rooms: dict[str, Polygon], fixed: set[str], at, axis: str,
                       to: float, voids: set[str] = frozenset()) -> tuple[Polygon, set[str]]:
    """Move one axis-parallel edge of a level's envelope (the modeller unlocked it). Pushed out, the new
    strip goes to the rooms standing on that edge, by the stretch each one shares (to the neighbour with
    the longest contact where none does); pulled in, the rooms lose the strip. A fixed room (shaft) is
    never cut and every room stays one piece. Returns the new envelope and the touched rooms; `rooms`
    is updated in place."""
    from shapely.geometry import LineString, Point, box

    e = edge_at(env, at, axis)
    if e is None:
        raise ValueError(f"the envelope has no {'horizontal' if axis == 'y' else 'vertical'} edge at {at}")
    c, lo, hi = e
    if abs(to - c) < 1e-6:
        return env, set()

    def band(a: float, b: float, u0: float, u1: float) -> Polygon:
        return box(a, min(u0, u1), b, max(u0, u1)) if axis == "y" else box(min(u0, u1), a, max(u0, u1), b)
    strip = band(lo, hi, c, to)
    mid, d = (lo + hi) / 2, 1e-4 * (1 if to > c else -1)
    probe = Point(mid, c + d) if axis == "y" else Point(c + d, mid)
    trial, touched = dict(rooms), set()
    if not env.contains(probe):  # pushed out
        add = strip.difference(env)
        new_env = unary_union([env, add])
        line = LineString([(lo, c), (hi, c)]) if axis == "y" else LineString([(c, lo), (c, hi)])
        given = []
        for k, q in rooms.items():
            if k in fixed:
                continue
            shared = q.boundary.intersection(line)
            for g in getattr(shared, "geoms", [shared]):
                if g.geom_type != "LineString" or g.length < 1e-4:
                    continue
                cs = [pt[0] for pt in g.coords] if axis == "y" else [pt[1] for pt in g.coords]
                piece = add.intersection(band(min(cs), max(cs), c, to))
                if piece.area > 1e-6:
                    trial[k] = unary_union([trial[k], piece])
                    given.append(piece)
                    touched.add(k)
        rest = add.difference(unary_union(given)) if given else add
        for piece in sorted(_pieces(rest), key=lambda q: -q.area):
            if piece.area <= 1e-4:
                continue
            cand = sorted(((trial[k].boundary.intersection(piece.buffer(1e-3)).length, k) for k in rooms
                           if k not in fixed), reverse=True)
            for length, k in cand:
                u = unary_union([trial[k], piece])
                if length > 1e-2 and u.geom_type == "Polygon":
                    trial[k] = u
                    touched.add(k)
                    break
            else:
                raise ValueError(f"no room takes the {piece.area:.2f} m2 the envelope gains")
    else:  # pulled in
        new_env = env.difference(strip)
        for k, q in rooms.items():
            if q.intersection(strip).area > 1e-6:
                if k in fixed:
                    raise ValueError(f"{_short(k)} is fixed (shaft / void): the envelope cannot cut it")
                trial[k] = q.difference(strip)
                touched.add(k)
    new_env = _pieces(new_env)
    if len(new_env) != 1:
        raise ValueError("the envelope would be split in two")
    _settle(rooms, trial, touched, voids)
    return _despike(new_env[0]), touched


def _nearest(v: float, pool, tol: float) -> float:
    c = min(pool, key=lambda a: abs(a - v))
    return c if abs(c - v) <= tol else v


def apply_ops(project, level: str, env: Polygon, records: list[dict], ops: list[dict],
              others: dict[str, dict[str, Polygon]] | None = None, renumber: bool = True) -> tuple[list[dict], list[str]]:
    """The modeller's orders on the automatic proposal (project.json "rooms_ops": {level: [...]}), names as in
    the automatic proposal (R11 or N1_R11):
      {"op": "merge", "rooms": ["R11", "R15"]}                     one room (first name kept)
      {"op": "stack", "from": "N2", "rooms": ["R11", ...], "replace": ["R07", ...]}
          rooms of an approved level (its <level>-rooms.dxf) copied here, clipped to the envelope, so
          they stack vertically; `replace` rooms are dissolved, their leftovers go to neighbours
          (to "leftover_to" when given and touching)
      {"op": "align", "rooms": ["R02"], "to": "N2", "tol": 0.3}    edges snap to that level's room lines
      {"op": "close_strips", "to": "N1", "max_dist": 0.10, "max_change": 0.02}   D20 strip rule
      {"op": "edge", "y": 26.28, "side": "above", "rooms": ["R02", "R03"], "leftover_to": "R11"}
          rooms end exactly on that line (snapped to an envelope line within 5 cm), taking or giving
          the strip in between; what they lose goes to "leftover_to"
      {"op": "split", "room": "R05", "line": [[x0, y0], [x1, y1]]}   the line (extended) cuts the room
      {"op": "move_edge", "room": "R02", "at": [x, y], "axis": "y", "to": 3.38}
          the room's axis-parallel edge through `at` moves to `to`; the strip goes to / comes from the
          rooms on the other side, so the level stays tiled (move_edge)
      {"op": "move_corner", "room": "R02", "at": [x, y], "to": [x1, y1]}   both edges at that corner
      {"op": "notch_edge", "axis": "x", "c": 4.0, "lo": 1, "hi": 3, "to": 4.5}   a jog: that stretch of a shared edge moves
    `others`: rooms of the other levels by level (full names) for stack/align/close_strips, instead of
    their DXF (a board session edits several levels at once). `renumber=False` keeps the names, so a
    session can refer to the same room across steps.
    Returns the new records (renumbered in reading order, shafts first) and a log."""
    def full(name: str, lv: str = level) -> str:
        return name if name.startswith(f"{lv}_") else f"{lv}_{name}"

    def claim(name: str) -> str:
        """A new piece takes `name`; a room already holding it moves to a free name instead of being
        overwritten (it used to vanish, leaving area in no room). Later orders keep meaning the piece
        the modeller saw under that name."""
        if name in rooms:
            i, free = 2, f"{name}{2}"
            while free in rooms:
                i += 1
                free = f"{name}{i}"
            rooms[free] = rooms.pop(name)
            source[free] = source.pop(name, _short(name))
            for group in (fixed, voids, outdoor):
                if name in group:
                    group.discard(name)
                    group.add(free)
            log.append(f"{_short(name)} renamed {_short(free)} (its name went to a new piece)")
        return name

    def keep_vertical(names, what: str) -> None:
        """In an editor session a vertical element (lift, stair, shaft: a fixed room) stays one room of its
        own on every level, so the stack compiles to one space per storey. The pipeline replays
        older orders as they were (renumber=True)."""
        hit = [_short(n) for n in names if n in fixed]
        if hit and not renumber:
            raise ValueError(f"{', '.join(hit)} is a vertical element (lift / stair / shaft): it is not {what}; "
                             "move its edges with 'Editar verticales' instead")

    rooms = {r["name"]: room_polygon(r) for r in records}
    fixed = {r["name"] for r in records if r["fixed"]}
    voids = {r["name"] for r in records if r.get("void") or r.get("outdoor")}  # unassigned areas (deleted rooms) and patios
    outdoor = {r["name"] for r in records if r.get("outdoor")}  # declared "not a room" (a patio inside the outline)
    source = {r["name"]: r.get("source") or r["name"].split("_", 1)[1] for r in records}  # keeps an IFC label (F2.2 proposal)
    log = []
    out = schema_of(project.work)
    for op in ops:
        kind = op["op"]
        if kind == "merge":
            names = [full(n) for n in op["rooms"]]
            keep_vertical(names, "merged")
            names = [n for n in names if n not in voids] + [n for n in names if n in voids]  # a room absorbs a void
            u = unary_union([rooms.pop(n) for n in names])
            if u.geom_type != "Polygon":
                raise ValueError(f"merge {names}: rooms do not touch")
            rooms[names[0]] = _despike(u)
            source[names[0]] = "+".join(source[n] for n in names if n not in voids) or "unassigned"
            keep_void = all(n in voids for n in names)
            keep_out = all(n in outdoor for n in names)
            voids.difference_update(names)
            outdoor.difference_update(names)
            if keep_void:
                voids.add(names[0])
            if keep_out:
                outdoor.add(names[0])
            log.append(f"merge {' + '.join(names)} -> {round(u.area, 2)} m2")
        elif kind == "stack":
            other = others[op["from"]] if others and op["from"] in others else read_rooms(out / f"{op['from']}-rooms.dxf")
            for n in op.get("replace", []):
                rooms.pop(full(n))
            new = set()
            ax = [x for g in [env] + [rooms[k] for k in fixed] for x, _ in g.exterior.coords]
            ay = [y for g in [env] + [rooms[k] for k in fixed] for _, y in g.exterior.coords]
            for n in op["rooms"]:  # same line as this level's envelope or shafts (<= 5 cm): same coordinate
                src = other[full(n, op["from"])]
                src = Polygon([(_nearest(x, ax, 0.05), _nearest(y, ay, 0.05)) for x, y in src.exterior.coords]).buffer(0)
                q = unary_union(_pieces(src.intersection(env).difference(
                    unary_union([rooms[k] for k in fixed]) if fixed else Polygon())))
                for k in list(rooms):
                    if k not in fixed:
                        rooms[k] = unary_union(_pieces(rooms[k].difference(q))) if _pieces(rooms[k].difference(q)) else Polygon()
                name = claim(f"{level}_{op['from']}{n.split('_')[-1]}")
                rooms[name] = q
                source[name] = f"stacked from {full(n, op['from'])}"
                new.add(name)
                if op.get("vertical"):  # a copy of a vertical element (lift, stair) is one too: same stack
                    fixed.add(name)
            _retile(env, rooms, fixed | voids, new, full(op["leftover_to"]) if op.get("leftover_to") else None)
            log.append(f"stack {op['rooms']} from {op['from']} replacing {op.get('replace', [])}")
        elif kind == "align":
            other = others[op["to"]] if others and op["to"] in others else read_rooms(out / f"{op['to']}-rooms.dxf")
            tol = float(op.get("tol", 0.3))
            oxs = {x for p in other.values() for x, _ in p.exterior.coords}
            oys = {y for p in other.values() for _, y in p.exterior.coords}
            for n in op["rooms"]:
                n = full(n)
                q = Polygon([(_nearest(x, oxs, tol), _nearest(y, oys, tol))
                             for x, y in rooms[n].exterior.coords]).buffer(0)
                q = unary_union(_pieces(q.intersection(env)))
                for k in list(rooms):
                    if k != n and k not in fixed:
                        rooms[k] = unary_union(_pieces(rooms[k].difference(q))) if _pieces(rooms[k].difference(q)) else Polygon()
                if abs(q.area - rooms[n].area) > 1e-3:
                    source[n] = f"{source[n]} (aligned)"
                rooms[n] = q.difference(unary_union([rooms[k] for k in fixed])) if fixed else q
                log.append(f"align {n} to {op['to']}: {round(q.area, 2)} m2")
            _retile(env, rooms, fixed | voids, set())
        elif kind == "edge":  # listed rooms end exactly on one line (e.g. in line with a facade jog)
            from shapely.geometry import box

            axis = "y" if "y" in op else "x"
            v = float(op[axis])
            ex, ey = [c for c, _ in env.exterior.coords], [c for _, c in env.exterior.coords]
            v = _nearest(v, ey if axis == "y" else ex, 0.05)  # an envelope line, when it is one
            big = 1e4
            for n in op["rooms"]:
                n = full(n)
                r = rooms[n]
                x0, y0, x1, y1 = r.bounds
                if axis == "y":
                    keep = box(-big, v, big, big) if op["side"] == "above" else box(-big, -big, big, v)
                    band = box(x0, min(v, y0), x1, max(v, y1))
                else:
                    keep = box(v, -big, big, big) if op["side"] == "right" else box(-big, -big, v, big)
                    band = box(min(v, x0), y0, max(v, x1), y1)
                new = unary_union([r, band.intersection(keep).difference(unary_union([rooms[k] for k in fixed]) if fixed else Polygon())])
                new = unary_union(_pieces(new.intersection(keep).intersection(env)))
                rest = r.difference(new)
                for k in list(rooms):
                    if k != n and k not in fixed:
                        d = rooms[k].difference(new)
                        rooms[k] = unary_union(_pieces(d)) if _pieces(d) else Polygon()
                if abs(new.area - r.area) > 1e-3:
                    source[n] = f"{source[n]} (edge)"
                rooms[n] = new
                if op.get("leftover_to") and not rest.is_empty:
                    t = full(op["leftover_to"])
                    rooms[t] = unary_union([rooms[t]] + _pieces(rest))
                log.append(f"edge {n}: {axis} = {round(v, 3)} ({op['side']}) -> {round(new.area, 2)} m2")
            _retile(env, rooms, fixed | voids, set(), full(op["leftover_to"]) if op.get("leftover_to") else None)
        elif kind == "split":  # one room cut in two (or more) by a straight line crossing it
            keep_vertical([full(op["room"])], "cut")
            from shapely.geometry import LineString
            from shapely.ops import split as shp_split

            n = full(op["room"])
            (ax, ay), (bx, by) = op["line"]
            length = max(1e-9, ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5)
            ux, uy, big = (bx - ax) / length, (by - ay) / length, 1e4
            cut = LineString([(ax - ux * big, ay - uy * big), (bx + ux * big, by + uy * big)])
            pieces = [p for p in _pieces(shp_split(rooms[n], cut)) if p.area > 1e-6]
            if len(pieces) < 2:
                raise ValueError(f"split {n}: the line does not cross the room")
            pieces = reading_order(pieces)
            src = source.pop(n)
            rooms.pop(n)
            for i, p in enumerate(pieces):
                name = n if i == 0 else claim(f"{n}{chr(ord('a') + i)}")
                rooms[name] = _despike(p)
                source[name] = f"{src} (split)"
            log.append(f"split {n} -> {[round(p.area, 2) for p in pieces]} m2")
        elif kind in ("move_edge", "move_corner"):
            n = full(op["room"])
            if n in voids or (n in fixed and not op.get("vertical")):
                raise ValueError(f"{_short(n)} is {'a vertical element: switch on Editar verticales to move it' if n in fixed else 'unassigned'}: it does not move")
            # a vertical element trades area with the vertical it touches (a lift shaft inside its staircase)
            fx = (fixed - {k for k in fixed if k != n and rooms[k].distance(rooms[n]) < 1e-6}) if op.get("vertical") else fixed
            if kind == "move_edge":
                touched = move_edge(rooms, fx, env, n, op["at"], op["axis"], float(op["to"]), voids)
            else:
                (x, y), (x1, y1) = op["at"], op["to"]
                touched = set()
                if abs(x1 - x) > 1e-6:
                    touched |= move_edge(rooms, fx, env, n, [x, y], "x", float(x1), voids)
                if abs(y1 - y) > 1e-6:
                    touched |= move_edge(rooms, fx, env, n, [x1, y], "y", float(y1), voids)
            for k in touched:
                if k not in voids and not source.get(k, "").endswith("(edited)"):
                    source[k] = f"{source.get(k, _short(k))} (edited)"
            log.append(f"{kind} {n} -> {op['to']}: {', '.join(sorted(_short(k) for k in touched))}")
        elif kind == "delete":  # the area stays unassigned until neighbours are dragged over it
            names = [full(n) for n in op["rooms"]]
            keep_vertical(names, "deleted")
            for n in names:
                if n in fixed:
                    raise ValueError(f"{_short(n)} is fixed (shaft / void): it cannot be deleted")
            area = unary_union([rooms.pop(n) for n in names])
            voids.difference_update(names)
            for q in _pieces(area):  # each piece joins the unassigned areas it touches
                near = [v for v in sorted(voids) if v in rooms and rooms[v].boundary.intersection(q.boundary).length > 1e-2]
                g = unary_union([q] + [rooms.pop(v) for v in near])
                voids.difference_update(near)
                for part in _pieces(g):
                    name = _new_void_name(level, rooms)
                    rooms[name] = _despike(part)
                    voids.add(name)
                    source[name] = "unassigned"
            for n in names:
                source.pop(n, None)
            log.append(f"delete {', '.join(_short(n) for n in names)} -> {round(area.area, 2)} m2 unassigned")
        elif kind == "split_path":
            n, pieces = split_path(rooms, fixed, op["line"])
            src = source.pop(n, _short(n))
            rooms.pop(n)
            was_void, was_out = n in voids, n in outdoor
            for i, q in enumerate(pieces):
                name = n if i == 0 else (_new_void_name(level, rooms) if was_void else claim(f"{n}{chr(ord('a') + i)}"))
                rooms[name] = _despike(q)
                source[name] = src if was_void else f"{src} (split)"
                if was_void:
                    voids.add(name)
                if was_out:
                    outdoor.add(name)
            log.append(f"split_path {_short(n)} -> {[round(q.area, 2) for q in pieces]} m2")
        elif kind in ("assign", "mark_outdoor", "unmark_outdoor"):
            for n in [full(x) for x in op["rooms"]]:
                if n not in voids:
                    raise ValueError(f"{_short(n)} is a room already: only an unassigned area or a patio can be "
                                     f"{'assigned' if kind == 'assign' else 'marked'}")
                if kind == "assign":  # an unassigned area becomes a new room
                    i = 1
                    while f"{level}_N{i:02d}" in rooms:
                        i += 1
                    new = f"{level}_N{i:02d}"
                    rooms[new] = rooms.pop(n)
                    voids.discard(n)
                    outdoor.discard(n)
                    source[new] = "drawn"
                    log.append(f"assign {_short(n)} -> room {_short(new)} ({rooms[new].area:.2f} m2)")
                elif kind == "mark_outdoor":
                    outdoor.add(n)
                    source[n] = "patio (not a room)"
                    log.append(f"{_short(n)} marked as patio, not a room ({rooms[n].area:.2f} m2)")
                else:
                    outdoor.discard(n)
                    source[n] = "unassigned"
                    log.append(f"{_short(n)} unassigned again")
        elif kind == "notch_edge":
            touched = notch_edge(rooms, fixed, env, op["axis"], float(op["c"]), float(op["lo"]), float(op["hi"]), float(op["to"]), voids)
            for k in touched:
                if k not in voids and not source.get(k, "").endswith("(edited)"):
                    source[k] = f"{source.get(k, _short(k))} (edited)"
            log.append(f"notch_edge {op['axis']} = {op['c']} -> {op['to']} over {abs(op['hi'] - op['lo']):.2f} m: "
                       f"{', '.join(sorted(_short(k) for k in touched))}")
        elif kind == "move_line":
            touched = move_line(rooms, fixed, env, op["at"], op["axis"], float(op["to"]), voids)
            for k in touched:
                if k not in voids and not source.get(k, "").endswith("(edited)"):
                    source[k] = f"{source.get(k, _short(k))} (edited)"
            log.append(f"move_line {op['axis']} -> {op['to']}: {', '.join(sorted(_short(k) for k in touched))}")
        elif kind == "close_strips":
            moves = close_strips(rooms, fixed | voids, _reference_lines(out, op["to"], (others or {}).get(op["to"])),
                                 float(op.get("max_dist", STRIP_MAX_DIST)), float(op.get("max_change", STRIP_MAX_CHANGE)))
            for m in moves:
                if m["applied"]:
                    for n in m["rooms"]:
                        source[n] = f"{source[n]} (aligned)" if not source[n].endswith("(aligned)") else source[n]
            log += [f"strip {m['axis']} {m['from']} -> {m['to']} ({', '.join(m['rooms'])}): "
                    f"{'applied' if m['applied'] else 'kept: ' + m['why']}" for m in moves]
        else:
            raise ValueError(f"unknown rooms op {kind!r}")
        normalize_voids(rooms, voids, source, outdoor)
    if not renumber:  # a session: whatever lies inside the outline and in no room shows up as unassigned
        gaps = env.difference(unary_union(list(rooms.values())))
        for q in sorted(_pieces(gaps), key=lambda g: -g.area):
            if q.area > 0.01 and q.minimum_rotated_rectangle.length > 0:
                name = _new_void_name(level, rooms)
                rooms[name] = _despike(q)
                voids.add(name)
                source[name] = "unassigned (gap)"
                log.append(f"gap inside the outline, {q.area:.2f} m2, left as unassigned ({_short(name)})")
        recs = [_record(n, p if n in fixed else _despike(p), fixed=n in fixed, source=source.get(n, n),
                        **({"outdoor": True} if n in outdoor else {"void": True} if n in voids else {}))
                for n, p in rooms.items()]
        return recs, log
    if outdoor:
        raise ValueError(f"patio areas ({', '.join(_short(v) for v in sorted(outdoor))}) are not compiled yet: "
                         "the outline needs that hole")
    voids -= outdoor
    if voids:
        raise ValueError(f"unassigned area left ({', '.join(_short(v) for v in sorted(voids))}): "
                         "drag rooms over it or merge it into a room")
    fixed_names = [n for n in rooms if n in fixed]
    others = reading_order([rooms[n] for n in rooms if n not in fixed])
    by_poly = {id(rooms[n]): n for n in rooms}
    ordered = [(n, rooms[n]) for n in fixed_names] + [(by_poly[id(p)], p) for p in others]
    ordered = [(n, p if n in fixed else _despike(p)) for n, p in ordered]  # no collinear vertices
    recs = [_record(f"{level}_R{i + 1:02d}", p, fixed=n in fixed, source=source.get(n, n))
            for i, (n, p) in enumerate(ordered)]
    holes = [r["name"] for r in recs if r.get("holes")]
    if holes:  # kept as holes; the DXF draws the outline, the inner room is subtracted on reading
        log.append(f"rooms with holes (a room standing free inside them): {holes}")
    return recs, log


def _save_drawing(project, level: str, env: list, records: list[dict]) -> None:
    """<level>-rooms.dxf and <level>-rooms.png of these rooms."""
    import ezdxf

    out = schema_of(project.work)
    dxf = out / f"{level}-rooms.dxf"
    doc = ezdxf.new("R2010", setup=True)
    doc.units = ezdxf.units.M
    doc.layers.add("B2O_ENVELOPE", color=1)
    doc.layers.add("B2O_ROOMS", color=5)
    msp = doc.modelspace()
    msp.add_lwpolyline(env, close=True, dxfattribs={"layer": "B2O_ENVELOPE"})
    for z in records:
        poly = room_polygon(z)
        msp.add_lwpolyline(z["polygon"], close=True, dxfattribs={"layer": "B2O_ROOMS"})
        msp.add_text(z["name"], height=0.3, dxfattribs={"layer": "B2O_ROOMS"}).set_placement(
            poly.representative_point().coords[0], align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
    doc.saveas(dxf)
    faces = [{"polygon": z["polygon"], "role": "labelled", "name": z["name"].split("_")[-1]} for z in records]
    _draw(project, level, env, faces, out / f"{level}-rooms.png")


def _move_stack(order: list[str], rooms: dict, fixed: dict, envs: dict, kept: list[dict], gap: float, most: float) -> bool:
    """A strip `fix_strips` left because moving one storey opens another: the same line moves on all the storeys that share
    it, up or down, when that leaves fewer strips in the building. `rooms` is changed in place; True if one moved."""
    env = {lv: Polygon(envs[lv]) for lv in order}

    def strips(rs) -> int:
        n = 0
        for lo, up in itertools.pairwise(order):
            low = _axis_lines(rs[lo], env[lo])
            n += sum(ax == bx and 0.001 < abs(c - d) <= gap and min(a1, b1) - max(a0, b0) >= 0.3
                     for ax, c, a0, a1, _ in _axis_lines(rs[up], env[up]) for bx, d, b0, b1, _ in low)
        return n

    now = strips(rooms)
    for e in (e for e in kept if not e["fixed"]):
        lo, up = e["between"].split("/")
        c, d = e["lines"]  # on the upper storey, on the lower one
        for side, frm, to in ((order[order.index(up):], c, d), (order[:order.index(lo) + 1][::-1], d, c)):
            trial, reach = {lv: dict(rs) for lv, rs in rooms.items()}, None
            for lv in side:
                on = [(a0, a1, o) for ax, x, a0, a1, o in _axis_lines(trial[lv], env[lv])
                      if ax == e["axis"] and abs(x - frm) < 1e-3 and o and o not in fixed[lv]
                      and (reach is None or min(a1, reach[1]) - max(a0, reach[0]) > 0.3)]
                if not on:
                    break
                for a0, a1, o in on:
                    mid = (a0 + a1) / 2
                    try:
                        move_edge(trial[lv], fixed[lv], env[lv], o, (frm, mid) if e["axis"] == "x" else (mid, frm), e["axis"], to)
                    except ValueError:
                        continue  # the piece next to it already took it along, or it cannot move
                reach = (min(x[0] for x in on), max(x[1] for x in on))
                big = all(abs(q.area - rooms[lv][n].area) <= most * rooms[lv][n].area for n, q in trial[lv].items())
                if not big:
                    break
                if strips(trial) < now:
                    rooms.update(trial)
                    return True
    return False


PROPOSAL_CHANGE = 0.10  # a small room (a toilet, a store) may change this much in the proposal; the modeller sees it


def align_storeys(project, kept: dict[str, dict[str, Polygon]] | None = None) -> list[dict]:
    """The lines of the room proposals that differ a few centimetres between storeys brought together (`fix_strips`, the
    rule integration uses) before the editor opens, so the modeller is never asked for centimetres. `kept`: rooms already
    worked on ({level: {name: polygon}}), which stay as they are; a storey with `rooms_ops` stays too. Rewrites the
    proposals that move; returns the log."""
    sf = project.cfg.get("strips_fix", {})
    if not sf.get("enabled", True):
        return []
    out = schema_of(project.work)
    data = {lv["name"]: json.loads(f.read_text()) for lv in project.cfg.get("levels", [])
            if (f := out / f"{lv['name']}-rooms.json").exists()}
    envs = json.loads((out / "levels.json").read_text())["envelopes"]
    polys = {lv: (kept or {}).get(lv) or {z["name"]: room_polygon(z) for z in r["rooms"]} for lv, r in data.items()}
    still = {lv: set(polys[lv]) if lv in (kept or {}) or r.get("rooms_auto") else {z["name"] for z in r["rooms"] if z["fixed"]}
             for lv, r in data.items()}
    before = {lv: dict(p) for lv, p in polys.items()}
    log, gap, most = [], float(sf.get("max_gap", 0.15)), max(float(sf.get("max_change", 0.05)), PROPOSAL_CHANGE)
    for _ in range(6):  # a line moved on an upper storey may leave the one below it behind: again until all meet
        step = fix_strips(list(data), polys, still, {lv: Polygon(envs[lv]) for lv in data}, gap, most)
        log += step
        if not any(e["fixed"] for e in step) and not _move_stack(list(data), polys, still, envs, step, gap, most):
            break
    for lv, r in data.items():
        if lv in (kept or {}) or all(polys[lv][n].equals(q) for n, q in before[lv].items()):
            continue
        extra = ("source", "absorbed")
        r["rooms"] = [_record(z["name"], polys[lv][z["name"]], fixed=z["fixed"], **{k: z[k] for k in extra if k in z})
                      for z in r["rooms"]]
        _save_drawing(project, lv, envs[lv], r["rooms"])
        (out / f"{lv}-rooms.json").write_text(json.dumps(r, indent=2, ensure_ascii=False))
    return log


def write(project, level: str, force: bool = False) -> dict:
    """Proposal -> work/B/<level>-rooms.dxf (B2O_ENVELOPE as reference, B2O_ROOMS polylines + names),
    <level>-rooms.png over the PDF, <level>-rooms.json. An existing DXF is never overwritten without
    `force`: it may hold the modeller's corrections."""
    from bim2osm.layout import check_room_to_space

    check_room_to_space(project.cfg)
    out = schema_of(project.work)
    dxf = out / f"{level}-rooms.dxf"
    if dxf.exists() and not force:
        raise FileExistsError(f"{dxf} exists (may hold corrections); use --force to replace it")
    r = propose(project, level)
    env = json.loads((out / "levels.json").read_text())["envelopes"][level]
    ops = project.cfg.get("rooms_ops", {}).get(level, [])
    if ops:  # the automatic proposal stays visible: the orders refer to its names
        auto = [{"polygon": z["polygon"], "role": "unknown", "name": z["name"].split("_")[-1]} for z in r["rooms"]]
        _draw(project, level, env, auto, out / f"{level}-rooms-auto.png")
        r["rooms_auto"] = r["rooms"]
        r["rooms"], r["ops_log"] = apply_ops(project, level, Polygon(env), r["rooms"], ops)
        u = unary_union([room_polygon(z) for z in r["rooms"]])
        r["coverage"] = round(u.intersection(Polygon(env)).area / Polygon(env).area, 4)
        r["overlap_m2"] = round(sum(room_polygon(z).area for z in r["rooms"]) - u.area, 3)
    _save_drawing(project, level, env, r["rooms"])
    if ops:  # before | after | vertical fit with the reference level: the change must be visible
        refs = sorted({op.get("from") or op.get("to") for op in ops if op["op"] in ("stack", "align", "close_strips")})
        panels = [{"title": f"{level} before: automatic proposal", "subtitle": "names used in your orders",
                   "rooms": r["rooms_auto"]},
                  {"title": f"{level} after: with your orders", "subtitle": f"{len(r['rooms'])} rooms, new names",
                   "rooms": r["rooms"]}]
        for ref in refs:
            panels.append({"title": f"{level} vs {ref}", "subtitle": f"red line = rooms of {ref}",
                           "rooms": r["rooms"], "overlay": list(read_rooms(out / f"{ref}-rooms.dxf").values())})
        r["review_image"] = str(review_image(project, level, panels, out / f"{level}-rooms-review.png"))
    report = {k: v for k, v in r.items() if k not in ("mass", "segments")}
    (out / f"{level}-rooms.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    return {**report, "dxf": dxf, "image": out / f"{level}-rooms.png"}


def _draw(project, level: str, env, faces: list[dict], path: Path) -> None:
    import pymupdf

    from bim2osm.pdfplan import render_check

    A = json.loads((plans_of(project.work) / "levels.json").read_text())[level]
    page = pymupdf.open(project.root / project.cfg["pdf"])[int(project.cfg["views"][level].get("page", project.cfg.get("page", 0)))]
    render_check(page, project.cfg["views"][level], {"outline": env, "inside_faces": faces, "separate_faces": []},
                 *A["frame_shift"][:2], path)


KIND_COLORS = {"auto": (0.25, 0.5, 1.0), "kept": (0.25, 0.5, 1.0), "merged": (1.0, 0.55, 0.0),
               "edited": (0.6, 0.3, 0.8),
               "stacked": (0.1, 0.7, 0.2), "fixed": (0.5, 0.5, 0.5)}
KIND_LABELS = {"kept": "unchanged", "edited": "fitted to a line / aligned", "merged": "merged", "stacked": "copied from another level",
               "fixed": "fixed (lift / void)"}


def _kind(room: dict) -> str:
    if room.get("fixed"):
        return "fixed"
    src = room.get("source", "")
    if src.startswith("stacked"):
        return "stacked"
    if src.endswith(("(edge)", "(aligned)", "(split)", "(edited)")):
        return "edited"
    if "+" in src:
        return "merged"
    return "kept" if src else "auto"


def review_image(project, level: str, panels: list[dict], path: Path) -> Path:
    """Side-by-side panels over the faded PDF view, rooms filled by kind with name and area, so a change
    is visible at a glance. panel = {"title", "rooms": [records], "overlay": [polygons] (dashed red)}."""
    import pymupdf

    from bim2osm.pdfplan import PT

    view = project.cfg["views"][level]
    A = json.loads((plans_of(project.work) / "levels.json").read_text())[level]
    dx, dy = A["frame_shift"][:2]
    k = PT * float(view["scale"])
    x0, y0, x1, y1 = view["bbox_pt"]
    zoom, head, gap = 2.0, 70, 20
    page = pymupdf.open(project.root / project.cfg["pdf"])[int(project.cfg["views"][level].get("page", project.cfg.get("page", 0)))]
    pix = page.get_pixmap(clip=pymupdf.Rect(x0, y0, x1, y1), matrix=pymupdf.Matrix(zoom, zoom))
    w, h = pix.width, pix.height
    doc = pymupdf.open()
    pg = doc.new_page(width=len(panels) * (w + gap) - gap, height=h + head + 40)
    pg.draw_rect(pg.rect, color=None, fill=(1, 1, 1))
    for i, panel in enumerate(panels):
        ox = i * (w + gap)
        rect = pymupdf.Rect(ox, head, ox + w, head + h)
        pg.insert_image(rect, pixmap=pix)
        pg.draw_rect(rect, color=None, fill=(1, 1, 1), fill_opacity=0.55)  # fade the plan

        def to_px(pts, ox=ox):
            return [pymupdf.Point(ox + ((x - dx) / k - x0) * zoom, head + (-(y - dy) / k - y0) * zoom) for x, y in pts]
        for room in sorted(panel["rooms"], key=lambda z: -Polygon(z["polygon"]).area):
            q = to_px(room["polygon"])
            col = room.get("color") or KIND_COLORS[_kind(room)]
            pg.draw_polyline(q + [q[0]], color=(0, 0, 0), fill=col, fill_opacity=0.35, width=1.2)
        for poly in panel.get("overlay", []):
            q = to_px(list(poly.exterior.coords))
            pg.draw_polyline(q, color=(0.85, 0, 0), width=1.6, dashes="[6 4] 0")
        for room in panel["rooms"]:
            c = to_px([room_polygon(room).representative_point().coords[0]])[0]
            name = room.get("label") or room["name"].split("_")[-1]
            pg.insert_text((c.x - 18, c.y - 2), name, fontsize=15, color=(0, 0, 0))
            if room.get("sublabel"):  # type and area on lines of their own, centred (narrow rooms)
                for j, text in enumerate([room["sublabel"]] + ([f"{room['area']:.1f} m2"] if room["area"] >= 6 else [])):
                    tw = pymupdf.get_text_length(text, fontsize=10)
                    pg.insert_text((c.x - tw / 2, c.y + 13 + 12 * j), text, fontsize=10, color=(0.2, 0.2, 0.2))
            elif room["area"] >= 6:
                pg.insert_text((c.x - 22, c.y + 14), f"{room['area']:.1f} m2", fontsize=11, color=(0.2, 0.2, 0.2))
        pg.insert_text((ox + 6, 24), panel["title"], fontsize=16, color=(0, 0, 0))
        if panel.get("subtitle"):
            pg.insert_text((ox + 6, 46), panel["subtitle"], fontsize=11, color=(0.3, 0.3, 0.3))
    lx = 6
    legend = next((p["legend"] for p in panels if p.get("legend")), None)
    if legend is None:
        legend = [(KIND_LABELS[k], KIND_COLORS[k]) for k in sorted({_kind(r) for p in panels for r in p["rooms"]} - {"auto"})]
    for label, col in legend:
        pg.draw_rect(pymupdf.Rect(lx, h + head + 14, lx + 16, h + head + 28), color=(0, 0, 0),
                     fill=col, fill_opacity=0.35)
        pg.insert_text((lx + 22, h + head + 26), label, fontsize=11)
        lx += 40 + 7 * len(label)
    if any(p.get("overlay") for p in panels):
        pg.draw_line((lx, h + head + 21), (lx + 24, h + head + 21), color=(0.85, 0, 0), width=1.6, dashes="[6 4] 0")
        label = next((p["overlay_label"] for p in panels if p.get("overlay_label")), "rooms of the reference level")
        pg.insert_text((lx + 30, h + head + 26), label, fontsize=11)
    pg.get_pixmap().save(path)
    return path


def report_plan_image(project, level: str, rooms: list[dict], path: Path, width_pt: float = 523.0) -> Path:
    """A storey for the model report: the plan cut to
    the rooms, faded, without the red building outline an IFC plan carries; each room filled with its colour and
    labelled with its code (and its type where it fits) at a size that reads on a page ``width_pt`` wide. No title
    nor legend in the image: the report writes them as text (the legend is saved next to the image, ``.json``)."""
    import pymupdf

    from bim2osm.pdfplan import PT

    view = project.cfg["views"][level]
    A = json.loads((plans_of(project.work) / "levels.json").read_text())[level]
    dx, dy = A["frame_shift"][:2]
    k = PT * float(view["scale"])
    x0, y0, x1, y1 = view["bbox_pt"]
    pts = [((x - dx) / k, -(y - dy) / k) for r in rooms for x, y in r["polygon"]]
    if pts:
        m = 2.0 / k  # 2 m around the rooms
        x0, y0 = max(x0, min(p[0] for p in pts) - m), max(y0, min(p[1] for p in pts) - m)
        x1, y1 = min(x1, max(p[0] for p in pts) + m), min(y1, max(p[1] for p in pts) + m)
    u = 4.2  # pixels per point of the printed page: 300 dpi
    zoom = width_pt * u / (x1 - x0)
    src = pymupdf.open(project.root / project.cfg["pdf"])
    one = pymupdf.open()
    n = int(view.get("page", project.cfg.get("page", 0)))
    one.insert_pdf(src, from_page=n, to_page=n)
    page = one[0]
    for xref in page.get_contents():  # the outline ifcplan strokes in red: ended without a stroke
        one.update_stream(xref, one.xref_stream(xref).replace(b".8 0 0 RG S", b".8 0 0 RG n"))
    pix = page.get_pixmap(clip=pymupdf.Rect(x0, y0, x1, y1), matrix=pymupdf.Matrix(zoom, zoom))
    w, h = pix.width, pix.height
    doc = pymupdf.open()
    pg = doc.new_page(width=w, height=h)
    pg.insert_image(pg.rect, pixmap=pix)
    pg.draw_rect(pg.rect, color=None, fill=(1, 1, 1), fill_opacity=0.6)  # fade the plan

    def to_px(pts_):
        return [pymupdf.Point(((x - dx) / k - x0) * zoom, (-(y - dy) / k - y0) * zoom) for x, y in pts_]

    for room in sorted(rooms, key=lambda z: -Polygon(z["polygon"]).area):
        q = to_px(room["polygon"])
        pg.draw_polyline(q + [q[0]], color=(0.2, 0.2, 0.2), fill=room["color"], fill_opacity=0.45, width=0.5 * u)
    from shapely.ops import polylabel

    for room in rooms:
        poly = room_polygon(room)
        others = [room_polygon(o) for o in rooms if o is not room]
        free = poly.difference(unary_union([o for o in others if o.within(poly.buffer(0.05))])) if others else poly
        free = max(getattr(free, "geoms", [free]), key=lambda g: g.area) if not free.is_empty else poly
        # the point farthest from the room's edges (and from rooms inside it, a lift in a stair): an L-shaped open
        # office labelled at its representative point sat between two toilets
        c = to_px([polylabel(free, tolerance=0.05).coords[0]])[0]
        b = to_px([(free.bounds[0], free.bounds[1]), (free.bounds[2], free.bounds[3])])
        rw, rh = abs(b[1].x - b[0].x), abs(b[1].y - b[0].y)
        code = room.get("label") or room["name"]
        fs = 6.5 * u
        while fs > 4.5 * u and pymupdf.get_text_length(code, "hebo", fs) > 0.92 * rw:
            fs -= 0.25 * u
        tw = pymupdf.get_text_length(code, "hebo", fs)
        sub = room.get("sublabel") or ""
        ss = 5.0 * u
        two = bool(sub) and pymupdf.get_text_length(sub, "helv", ss) < 0.92 * rw and rh > 2.6 * fs
        yc = c.y - 0.45 * ss if two else c.y + 0.35 * fs
        pg.insert_text((c.x - tw / 2, yc), code, fontsize=fs, fontname="hebo", color=(0, 0, 0))
        if two:
            sw = pymupdf.get_text_length(sub, "helv", ss)
            pg.insert_text((c.x - sw / 2, yc + 1.15 * ss), sub, fontsize=ss, color=(0.2, 0.2, 0.2))
    pg.get_pixmap().save(path)
    legend = sorted({r["sublabel"]: list(r["color"]) for r in rooms if r.get("sublabel")}.items())
    Path(path).with_suffix(".json").write_text(json.dumps({"legend": legend, "size": [w, h]}))
    return path
