"""D16 prototype: split a node into k children >= min_fraction, keeping the strongest boundaries."""

from shapely.geometry import LineString, box

from bim2osm.hierarchy import cell_edges, split


def test_keeps_long_wall_and_absorbs_small_cells():
    # two 10x10 halves divided by a long drawn wall at x=10; a 2x2 closet in the left half
    cells = [box(0, 0, 8, 10).difference(box(0, 0, 2, 2)), box(0, 0, 2, 2), box(8, 0, 10, 10),
             box(10, 0, 20, 10)]
    walls = [LineString([(10, 0), (10, 10)]), LineString([(2, 0), (2, 2)]),
             LineString([(8, 0), (8, 3)])]  # closet walls and a short stub: weak evidence
    edges = cell_edges(cells, walls)
    groups = split(cells, edges, list(range(4)), k=2, min_fraction=0.2)
    assert sorted(sorted(g) for g in groups) == [[0, 1, 2], [3]]


def test_min_fraction_blocks_small_children():
    cells = [box(0, 0, 19, 10), box(19, 0, 20, 10)]  # 5 % strip behind a strong wall
    edges = cell_edges(cells, [LineString([(19, 0), (19, 10)])])
    assert len(split(cells, edges, [0, 1], k=2, min_fraction=0.2)) == 1
    assert len(split(cells, edges, [0, 1], k=2, min_fraction=0.04)) == 2
