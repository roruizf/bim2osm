"""Tree refinement: split a node (a set of atomic cells) into k children, each at least
`min_fraction` of the node, keeping the strongest boundaries.

Atomic cells come from `partition` (the finest tiling the drawing supports). Boundary strength
between two cells = share of the shared boundary that lies on drawn wall lines (not on inferred
extensions or bridged doors) x length of the longest drawn wall supporting it: long continuous walls
are strong; fixtures, symbols, door headers and corridor mouths are weak.

Greedy region merging: regions below min_fraction are absorbed first, each across its weakest
boundary; then the weakest boundary is removed until k regions remain. Detached children must be
convex (solidity = area / convex hull area >= min_solidity); only the remainder (the largest region)
may take any shape: a merge that makes a non-convex region is allowed only into
the current largest region, so a corridor strip is never glued onto a hall that gets detached. A small region that cannot be absorbed without breaking that stays apart and
is reported, for the human to join or keep. Prototype: no optimality claim; the human checks each
level.
"""

from __future__ import annotations

from dataclasses import dataclass

from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

DEFAULT_MIN_FRACTION = 0.20  # D16 default, adjustable per node
DEFAULT_MIN_SOLIDITY = 0.99  # detached children must be convex (drawing noise tolerated)
EVIDENCE_BAND = 0.15  # m: a boundary within this of a drawn wall line is "drawn"


@dataclass
class Edge:
    length: float
    weighted: float  # sum(length * strength) over the atomic pieces

    @property
    def strength(self) -> float:
        return self.weighted / self.length if self.length else 0.0


def cell_edges(cells: list[Polygon], walls: list[LineString]) -> dict[tuple[int, int], Edge]:
    """Shared boundaries between adjacent cells with their wall evidence."""
    bands = [(w, w.buffer(EVIDENCE_BAND, cap_style="flat")) for w in walls]
    edges = {}
    for i in range(len(cells)):
        for j in range(i + 1, len(cells)):
            if not cells[i].intersects(cells[j]):
                continue
            shared = cells[i].boundary.intersection(cells[j].boundary)
            if shared.length < 0.05:
                continue
            drawn, support = 0.0, 0.0
            for w, band in bands:
                on = shared.intersection(band).length
                if on > 0.05:
                    drawn += on
                    support = max(support, w.length)
            drawn = min(drawn, shared.length)
            edges[(i, j)] = Edge(shared.length, shared.length * (drawn / shared.length) * support)
    return edges


def solidity(poly) -> float:
    hull = poly.convex_hull.area
    return poly.area / hull if hull else 0.0


def split(cells: list[Polygon], edges: dict[tuple[int, int], Edge], members: list[int], k: int,
          min_fraction: float = DEFAULT_MIN_FRACTION,
          min_solidity: float = DEFAULT_MIN_SOLIDITY) -> list[list[int]]:
    """Partition `members` (cell indices) into k connected, near-convex groups, each >=
    min_fraction of their total area where possible; small groups that cannot be absorbed keep
    their own entry (more than k groups can come back). Sorted by area, largest first."""
    total = sum(cells[i].area for i in members)
    shape = {i: cells[i] for i in members}
    region = {i: i for i in members}  # cell -> region id
    groups = {i: [i] for i in members}
    area = {i: cells[i].area for i in members}
    rel: dict[tuple[int, int], Edge] = {}
    for (a, b), e in edges.items():
        if a in region and b in region:
            rel[(a, b)] = Edge(e.length, e.weighted)

    def merged_shape(a: int, b: int):
        return unary_union([shape[a], shape[b]]).buffer(0)

    def allowed(a: int, b: int) -> bool:
        largest = max(area, key=lambda r: area[r])
        return largest in (a, b) or solidity(merged_shape(a, b)) >= min_solidity

    def merge(a: int, b: int) -> None:
        shape[a] = merged_shape(a, b)
        shape.pop(b)
        groups[a] += groups.pop(b)
        area[a] += area.pop(b)
        for c in groups[a]:
            region[c] = a
        for (x, y) in [key for key in rel if b in key]:
            e = rel.pop((x, y))
            other = y if x == b else x
            if other == a:
                continue
            key = (min(a, other), max(a, other))
            cur = rel.get(key, Edge(0.0, 0.0))
            rel[key] = Edge(cur.length + e.length, cur.weighted + e.weighted)

    stuck: set[int] = set()
    while len(groups) > 1:
        small = {r for r in groups if area[r] < min_fraction * total} - stuck
        large = [r for r in groups if r not in small and r not in stuck]
        if len(large) <= k and not small:
            break
        pool = [(e.strength, -e.length, key) for key, e in rel.items()
                if (not small or key[0] in small or key[1] in small)
                and not (key[0] in stuck or key[1] in stuck)]
        pool = [c for c in sorted(pool) if allowed(*c[2])]
        if not pool:
            if small:  # these cannot be absorbed without breaking convexity: keep them apart
                stuck |= small
                continue
            break
        _, _, (a, b) = pool[0]
        keep, drop = (a, b) if area[a] >= area[b] else (b, a)
        merge(keep, drop)
    return sorted(groups.values(), key=lambda g: -sum(cells[i].area for i in g))


def union(cells: list[Polygon], group: list[int]) -> Polygon:
    return unary_union([cells[i] for i in group]).buffer(0)


def carve(cells: list[Polygon], edges: dict[tuple[int, int], Edge], members: list[int], k: int,
          min_fraction: float = DEFAULT_MIN_FRACTION,
          min_solidity: float = DEFAULT_MIN_SOLIDITY) -> list[list[int]]:
    """Detach k-1 convex pieces from a node; the remainder takes any shape.

    1. Candidates: agglomerate cells across the weakest boundaries, allowing a merge only if the result
       is convex (solidity >= min_solidity) or more convex than both parts (a hall absorbing the
       notches left by dock cells). Every convex region reached is a candidate.
    2. Keep candidates with min_fraction <= share <= 1 - min_fraction; rank by drawn-wall strength of
       the candidate's boundary with the rest of the node x its area (large, well-walled pieces first).
    3. Pick the k-1 best disjoint candidates; the rest is the remainder (must be >= min_fraction).
    Returns [remainder, *detached], or [members] if nothing qualifies."""
    total = sum(cells[i].area for i in members)
    member_set = set(members)
    shape = {i: cells[i] for i in members}
    groups = {i: frozenset([i]) for i in members}
    rel = {key: Edge(e.length, e.weighted) for key, e in edges.items()
           if key[0] in member_set and key[1] in member_set}
    candidates: set[frozenset] = {groups[i] for i in members if solidity(cells[i]) >= min_solidity}

    def try_merge():
        best = None
        for (a, b), e in rel.items():
            merged = unary_union([shape[a], shape[b]]).buffer(0)
            sa, sb, sm = solidity(shape[a]), solidity(shape[b]), solidity(merged)
            if sm >= min_solidity or sm > max(sa, sb) + 1e-6:
                key = (e.strength, -e.length)
                if best is None or key < best[0]:
                    best = (key, a, b, merged)
        return best

    while True:
        best = try_merge()
        if best is None:
            break
        _, a, b, merged = best
        keep, drop = (a, b) if cells[a].area >= cells[b].area else (b, a)
        shape[keep] = merged
        shape.pop(drop)
        groups[keep] = groups[keep] | groups.pop(drop)
        for (x, y) in [key for key in rel if drop in key]:
            e = rel.pop((x, y))
            other = y if x == drop else x
            if other == keep:
                continue
            key = (min(keep, other), max(keep, other))
            cur = rel.get(key, Edge(0.0, 0.0))
            rel[key] = Edge(cur.length + e.length, cur.weighted + e.weighted)
        if solidity(merged) >= min_solidity:
            candidates.add(groups[keep])

    def score(group: frozenset) -> float:
        length = weighted = 0.0
        for (a, b), e in edges.items():
            if (a in group) != (b in group) and a in member_set and b in member_set:
                length += e.length
                weighted += e.weighted
        return weighted / length if length else 0.0

    lo, hi = min_fraction * total, (1 - min_fraction) * total
    # representative first: strong boundary AND large share; strength x area
    ranked = sorted((c for c in candidates if lo <= sum(cells[i].area for i in c) <= hi),
                    key=lambda c: -score(c) * sum(cells[i].area for i in c))
    chosen: list[frozenset] = []
    for c in ranked:
        if len(chosen) == k - 1:
            break
        if any(c & d for d in chosen):
            continue
        rest = member_set - set().union(*chosen, c)
        if sum(cells[i].area for i in rest) < lo:
            continue
        chosen.append(c)
    if not chosen:
        return [list(members)]
    remainder = sorted(member_set - set().union(*chosen))
    return [remainder] + [sorted(c) for c in sorted(chosen, key=lambda c: -sum(cells[i].area for i in c))]
