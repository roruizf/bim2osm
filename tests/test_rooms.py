"""Stage B3: interior room proposal from partition strokes."""

import pytest
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union

from bim2osm.rooms import bridge_doors, grow, rectangles, seeds, snap_axes, wall_axes, wall_mass


def _partitions():
    """10 x 6 m plate: corridor y 0..2, two rooms above split at x = 5; 0.1 m partitions drawn as
    double lines, each room with a 0.9 m door gap in its corridor wall."""
    lines = []
    for y in (2.0, 2.1):  # corridor wall, doors at x 1..1.9 and 6..6.9
        lines += [LineString([(0, y), (1, y)]), LineString([(1.9, y), (6, y)]), LineString([(6.9, y), (10, y)])]
    for x in (4.95, 5.05):  # wall between the rooms
        lines.append(LineString([(x, 2.1), (x, 6)]))
    return lines


def test_bridge_doors_joins_collinear_gaps_only():
    bridges = bridge_doors(_partitions(), door_m=1.4)
    assert len(bridges) == 8  # 2 doors x 2 lines, one bridge per facing end
    assert all(b.length == pytest.approx(0.9) for b in bridges)
    assert bridge_doors(_partitions(), door_m=0.5) == []


def test_bridge_doors_with_drawn_door():
    """IFC route: a gap wider than door_m is bridged when a drawn door covers it (up to door_max_m); without a door,
    with a door off the line or too short, or over door_max_m, it is not. The door is never a partition."""
    walls = [LineString([(0, 0), (2, 0)]), LineString([(4.3, 0), (6, 0)])]  # 2.3 m gap
    door = [LineString([(2.2, 0.1), (4.1, 0.1)])]  # a door leaf in the wall thickness
    assert bridge_doors(walls, 1.4) == []
    assert [b.length for b in bridge_doors(walls, 1.4, doors=door)] == [pytest.approx(2.3)] * 2
    assert bridge_doors(walls, 1.4, doors=[LineString([(2.2, 1.0), (4.1, 1.0)])]) == []  # 1 m away
    assert bridge_doors(walls, 1.4, doors=[LineString([(2.2, 0.1), (2.6, 0.1)])]) == []  # covers 0.4 of 2.3 m
    assert bridge_doors(walls, 1.4, doors=door, door_max_m=2.0) == []
    rings = [_ring(0, -0.1, 2, 0.1), _ring(3.2, -0.1, 5, 0.1)]  # 1.2 m gap; door_m 0.5: only a door can bridge it
    opening = [LineString([(2.0, 0.0), (3.2, 0.0)])]
    assert bridge_doors(rings, 0.5, doors=opening, door_max_m=1.0) == []  # door_max_m < gap: never by a door
    assert bridge_doors(rings, 0.5, doors=opening, door_max_m=2.0) != []
    mass = wall_mass(walls, 1.4, doors=door)
    assert mass.covers(LineString([(2.0, 0), (4.3, 0)])) and not mass.intersects(LineString([(3, 0.3), (3, 1)]))


def _ring(x0, y0, x1, y1, start=0, reverse=False):
    """A rectangle as one closed stroke (as pdfplan reads a drawn 're'/'qu'), from corner ``start``."""
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    pts = pts[start:] + pts[:start]
    if reverse:
        pts = pts[::-1]
    return LineString(pts + pts[:1])


def test_bridge_doors_on_wall_rings_any_start():
    """Walls drawn as closed rings: the doorway is bridged whatever vertex each ring starts at (Codex 6.1)."""
    opening = [_ring(2.0, 0.0, 4.3, 0.2)]  # the IfcOpeningElement section spans the gap
    for start in range(4):
        for reverse in (False, True):
            walls = [_ring(0, 0, 2.0, 0.2, start, reverse), _ring(4.3, 0, 6.0, 0.2, (start + 2) % 4, reverse)]
            bridges = bridge_doors(walls, 1.4, doors=opening)
            assert bridges and all(b.length == pytest.approx(2.3) for b in bridges), (start, reverse)
            assert bridge_doors(walls, 1.4) == []  # no door: the 2.3 m gap stays open (door_m 1.4)


def test_bridge_doors_open_leaves_need_the_opening():
    """Two leaves drawn open (perpendicular to the wall) do not cover the gap; the opening they fill does."""
    walls = [_ring(0, 0, 2.0, 0.2), _ring(3.8, 0, 6.0, 0.2)]  # 1.8 m double doorway
    leaves = [_ring(2.0, 0.2, 2.05, 1.1), _ring(3.75, 0.2, 3.8, 1.1)]
    assert bridge_doors(walls, 1.4, doors=leaves) == []
    assert bridge_doors(walls, 1.4, doors=leaves + [_ring(2.0, 0, 3.8, 0.2)])


def test_bridge_doors_no_spurious_bridge():
    """A door of another wall 1 m away, or a door at a wall end that covers little of a long gap, or a door in a
    wall at a corner, bridges nothing."""
    walls = [_ring(0, 0, 2.0, 0.2), _ring(4.3, 0, 6.0, 0.2)]  # 2.3 m gap, no door of its own
    other = [_ring(2.0, 1.2, 4.3, 1.4)]  # the opening of a door in a parallel wall 1 m away
    both = bridge_doors(walls + [_ring(0, 1.2, 2.0, 1.4), _ring(4.3, 1.2, 6.0, 1.4)], 1.4, doors=other)
    assert both and all(b.distance(LineString([(0, 1.3), (6, 1.3)])) < 0.2 for b in both)  # only its own wall
    assert bridge_doors(walls, 1.4, doors=other) == []
    long_gap = [_ring(0, 0, 2.0, 0.2), _ring(5.5, 0, 7.0, 0.2)]  # 3.5 m gap, a 0.9 m door at its end
    assert bridge_doors(long_gap, 1.4, doors=[_ring(2.0, 0, 2.9, 0.2)]) == []
    corner = [_ring(0, 0, 2.2, 0.2), _ring(2.0, 0.2, 2.2, 4.0)]  # L corner, a door in the vertical wall
    assert bridge_doors(corner, 1.4, doors=[_ring(2.0, 1.0, 2.2, 2.0)]) == []


def test_rooms_tile_envelope_on_wall_axes():
    env = box(0, 0, 10, 6)
    sd = seeds(env, wall_mass(_partitions(), 1.4), 4.0, 1.2)
    assert len(sd) == 3  # corridor + 2 rooms (doors closed)
    rooms = snap_axes(env, grow(env, sd), 0.45)
    assert sum(z.area for z in rooms) == pytest.approx(60, abs=1e-6)
    assert unary_union(rooms).area == pytest.approx(60, abs=1e-6)  # no overlap, no gap
    rooms = sorted((z for z in rooms if z.bounds[1] > 1), key=lambda z: z.bounds[0])
    assert rooms[0].bounds == pytest.approx((0, 2.05, 5.0, 6), abs=0.1)  # on the wall axes (+- 2 cells)
    assert all(len(z.exterior.coords) == 5 for z in rooms)  # rectangles


def test_fixed_room_kept_and_closes_gap_to_envelope():
    env = box(0, 0, 10, 6)
    shaft = Polygon([(0.2, 4), (2, 4), (2, 6), (0.2, 6)])  # drawn 0.2 m inside the facade
    sd = seeds(env, unary_union([wall_mass(_partitions(), 1.4), shaft.buffer(0.05)]), 4.0, 1.2)
    rooms = snap_axes(env, grow(env, [shaft] + sd, fixed=1), 0.45, fixed=1)
    assert rooms[0].bounds == pytest.approx((0, 4, 2, 6))
    assert unary_union(rooms).area == pytest.approx(60, abs=1e-6)


def test_wall_axes_pair_double_strokes():
    _, ys = wall_axes(_partitions())
    assert max(ys, key=ys.get) == pytest.approx(2.05)  # corridor wall drawn at y 2.0 and 2.1


def test_rectangles_straighten_rooms_and_split_l_shapes():
    env = box(0, 0, 10, 6)
    corridor = Polygon([(0, 0), (10, 0), (10, 2), (6, 2), (6, 1.7), (5, 1.7), (5, 2), (0, 2)])
    room_bump = Polygon([(0, 2), (5, 2), (5, 1.7), (6, 1.7), (6, 2), (6, 6), (0, 6)])  # niche into corridor
    shaft = box(8, 2, 10, 3.5)
    room_l = Polygon([(6, 2), (8, 2), (8, 3.5), (10, 3.5), (10, 6), (6, 6)])  # office + lobby by the shaft
    out = rectangles(env, [shaft, corridor, room_bump, room_l], fixed=1)
    assert sum(z.area for z in out) == pytest.approx(60)
    assert unary_union(out).area == pytest.approx(60)
    assert all(len(z.exterior.coords) == 5 for z in out)  # every room a rectangle
    assert out[2].bounds == pytest.approx((0, 2, 6, 6))  # niche back to the corridor
    assert len(out) == 5  # L split: office 6..10 x 3.5..6 and lobby 6..8 x 2..3.5
    assert sorted(round(z.area, 2) for z in out[3:]) == [3.0, 10.0]


def test_ops_merge_stack_align(tmp_path):
    import ezdxf

    from bim2osm.rooms import apply_ops, read_rooms

    # approved level above: two rooms 0..5 x 2.0..6 split at y 4, written as a rooms DXF
    out = tmp_path / "work" / "B"
    out.mkdir(parents=True)
    doc = ezdxf.new()
    msp = doc.modelspace()
    for name, b in (("UP_R01", box(0, 4, 5, 6)), ("UP_R02", box(0, 2.0, 5, 4)), ("UP_R03", box(5, 2.0, 10, 6))):
        msp.add_lwpolyline(list(b.exterior.coords)[:-1], close=True, dxfattribs={"layer": "B2O_ROOMS"})
        msp.add_text(name, dxfattribs={"layer": "B2O_ROOMS"}).set_placement(b.centroid.coords[0])
    doc.saveas(out / "UP-rooms.dxf")
    assert set(read_rooms(out / "UP-rooms.dxf")) == {"UP_R01", "UP_R02", "UP_R03"}

    env = box(0, 0, 10, 6)
    auto = [box(0, 0, 10, 2.1), box(0, 2.1, 2, 6), box(2, 2.1, 5, 6), box(5, 2.1, 10, 6)]  # corridor, 2 odd rooms, big
    records = [{"name": f"LO_R0{i + 1}", "polygon": [list(c) for c in b.exterior.coords[:-1]], "fixed": False}
               for i, b in enumerate(auto)]
    ops = [{"op": "stack", "from": "UP", "rooms": ["R01", "R02"], "replace": ["R02", "R03"]},
           {"op": "align", "rooms": ["R04"], "to": "UP"}]
    project = type("P", (), {"root": tmp_path, "work": tmp_path / "work"})()
    recs, _ = apply_ops(project, "LO", env, records, ops)
    polys = [Polygon(r["polygon"]) for r in recs]
    assert unary_union(polys).area == pytest.approx(60) and sum(p.area for p in polys) == pytest.approx(60)
    stacked = [r for r in recs if r["source"].startswith("stacked")]
    assert sorted(round(Polygon(r["polygon"]).area, 6) for r in stacked) == [10.0, 10.0]  # exactly the rooms above
    big = next(r for r in recs if r["source"] == "R04 (aligned)")
    assert Polygon(big["polygon"]).bounds == pytest.approx((5, 2.0, 10, 6))  # aligned to the line above
    recs2, _ = apply_ops(project, "LO", env, records, [{"op": "merge", "rooms": ["R02", "R03"]}])
    assert len(recs2) == 3


def test_op_edge_puts_rooms_on_one_line(tmp_path):
    from bim2osm.rooms import apply_ops

    env = box(0, 0, 10, 6)
    auto = [box(0, 0, 10, 3.5), box(0, 4.0, 5, 6), box(5, 3.5, 10, 6)]  # corridor, two rooms ending at 4.0 / 3.5
    records = [{"name": f"LO_R0{i + 1}", "polygon": [list(c) for c in b.exterior.coords[:-1]], "fixed": False}
               for i, b in enumerate(auto)]
    records[0]["polygon"] = [list(c) for c in Polygon([(0, 0), (10, 0), (10, 3.5), (5, 3.5), (5, 4), (0, 4)]).exterior.coords[:-1]]
    project = type("P", (), {"root": tmp_path, "work": tmp_path / "work"})()
    recs, _ = apply_ops(project, "LO", env, records,
                        [{"op": "edge", "y": 3.8, "side": "above", "rooms": ["R02", "R03"], "leftover_to": "R01"}])
    polys = {r["source"]: Polygon(r["polygon"]) for r in recs}
    assert polys["R02 (edge)"].bounds[1] == pytest.approx(3.8) and polys["R03 (edge)"].bounds[1] == pytest.approx(3.8)
    assert unary_union(list(polys.values())).area == pytest.approx(60)
    assert sum(p.area for p in polys.values()) == pytest.approx(60)


def test_close_strips_moves_whole_line_within_two_percent():
    from bim2osm.rooms import close_strips

    # corridor below a row of two rooms; the level below has its line 0.08 m lower
    rooms = {"U_R01": box(0, 0, 10, 4.5), "U_R02": box(0, 4.5, 5, 9.5), "U_R03": box(5, 4.5, 10, 9.5)}
    ref = [("y", 4.42, 0, 10), ("x", 5.3, 0, 9.5)]  # x line 0.3 away: not a strip
    moves = close_strips(rooms, set(), ref, 0.10, 0.02)  # corridor -1.8 %, rooms +1.6 %
    assert [m["applied"] for m in moves] == [True]
    assert rooms["U_R01"].bounds[3] == pytest.approx(4.42)
    assert rooms["U_R02"].bounds[1] == pytest.approx(4.42) and rooms["U_R03"].bounds[1] == pytest.approx(4.42)
    small = {"U_R01": box(0, 0, 10, 2.0), "U_R02": box(0, 2.0, 10, 3.0)}  # 0.08 of 1.0 m = 8 %: kept
    moves = close_strips(small, set(), [("y", 1.92, 0, 10)], 0.10, 0.02)
    assert [m["applied"] for m in moves] == [False] and small["U_R02"].bounds[1] == pytest.approx(2.0)
