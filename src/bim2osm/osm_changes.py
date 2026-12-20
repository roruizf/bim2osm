"""What changed between two OSM of the same project, by geometry: the names of openings and surfaces are numbered by the
compile and move between revisions, and two compiles of the same code may cut a floor in another place.

A piece is *same* (same plane and orientation, symmetric difference under 1 % or 0.02 m2, same attributes), *mod* (it
overlaps one of before, or has another attribute), *new* or *gone*. Pieces that differ only in where the cut is are *same*
too (reason ``recut``), when that is certain: same plane, same space and same space on the other side (matched by
geometry as well), same attributes, and all of them together cover what the pieces of before covered."""

from __future__ import annotations

import numpy as np
import openstudio
from shapely.geometry import Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

IOU_MIN = 0.3  # overlap of a modified piece with the one of before
SAME_SHARE, SAME_AREA = 0.01, 0.02  # symmetric difference of the same piece: 1 % or 0.02 m2
PLANE = 0.02  # m between the planes of the same piece
PARALLEL = 0.999


def load(path) -> openstudio.model.Model:
    m = openstudio.model.Model.load(openstudio.path(str(path)))
    if not m.is_initialized():  # an OSM of an earlier OpenStudio
        m = openstudio.osversion.VersionTranslator().loadModel(openstudio.path(str(path)))
    if not m.is_initialized():
        raise ValueError(f"not an OpenStudio model: {path}")
    return m.get()


def newell(p: np.ndarray) -> np.ndarray:
    q = np.roll(p, -1, axis=0)
    n = np.array([((p[:, 1] - q[:, 1]) * (p[:, 2] + q[:, 2])).sum(), ((p[:, 2] - q[:, 2]) * (p[:, 0] + q[:, 0])).sum(),
                  ((p[:, 0] - q[:, 0]) * (p[:, 1] + q[:, 1])).sum()])
    return n / (np.linalg.norm(n) or 1.0)


def world(obj, group) -> np.ndarray:
    """The vertices of a planar object in the frame of the model."""
    return np.array([(v.x(), v.y(), v.z()) for v in (group.transformation() * obj.vertices())])


def transmittance(shade) -> float | None:
    """The constant transmittance of a shading surface; None: no schedule, or not a constant one."""
    t = shade.transmittanceSchedule()
    if t.is_initialized() and t.get().to_ScheduleConstant().is_initialized():
        return round(t.get().to_ScheduleConstant().get().value(), 3)
    return None


def _name(o) -> str:
    return o.get().nameString() if o.is_initialized() else ""


def elements(osm) -> dict[str, list[dict]]:
    """Surfaces (S), subsurfaces (O) and shading surfaces (H) in the frame of the model, with the attributes compared.
    A surface also knows its space and the one on the other side (indexes into ``SP``, the spaces)."""
    def rec(x, p, **attrs):
        n = newell(p)
        k = int(np.argmax(abs(n)))
        keep = [i for i in range(3) if i != k]
        return {"name": x.nameString(), "p": p, "n": n, "d": float(n @ p[0]), "area": x.grossArea(),
                "poly": Polygon(p[:, keep]).buffer(0), "k": k, "cos": abs(n[k]), "attrs": attrs}

    out: dict[str, list[dict]] = {"S": [], "O": [], "H": [], "SP": []}
    index = {}
    for s in osm.getSpaces():
        index[str(s.handle())] = len(out["SP"])
        floors = [world(f, s) for f in s.surfaces() if f.surfaceType() == "Floor"]
        zs = [v[2] for f in s.surfaces() for v in world(f, s)]
        out["SP"].append({"poly": unary_union([Polygon(f[:, :2]).buffer(0) for f in floors]),
                          "z": (min(zs, default=0.0), max(zs, default=0.0))})
    for s in osm.getSurfaces():
        if not s.space().is_initialized():
            continue
        sp = s.space().get()
        e = rec(s, world(s, sp), bc=s.outsideBoundaryCondition(), type=s.surfaceType(), air=s.isAirWall(), constr=_name(s.construction()))
        other = s.adjacentSurface().get().space() if s.adjacentSurface().is_initialized() else None
        e["sp"] = index[str(sp.handle())]
        e["other"] = index[str(other.get().handle())] if other is not None and other.is_initialized() else -1
        out["S"].append(e)
        for x in s.subSurfaces():
            out["O"].append(rec(x, world(x, sp), type=x.subSurfaceType(), constr=_name(x.construction())))
    for g in osm.getShadingSurfaceGroups():
        for s in g.shadingSurfaces():
            out["H"].append(rec(s, world(s, g), trans=transmittance(s)))
    return out


def _tolerance(area: float) -> float:
    return max(SAME_AREA, SAME_SHARE * area)


def _coplanar(a: dict, b: dict) -> bool:
    return a["k"] == b["k"] and float(a["n"] @ b["n"]) >= PARALLEL and abs(a["d"] - b["d"]) <= PLANE


def _overlaps(new: list[dict], old: list[dict]):
    """(i, j, shared area) of the coplanar pieces that overlap."""
    trees: dict[tuple, tuple] = {}
    for j, b in enumerate(old):
        trees.setdefault((b["k"], b["n"][b["k"]] > 0), []).append(j)
    trees = {key: (js, STRtree([old[j]["poly"] for j in js])) for key, js in trees.items()}
    for i, a in enumerate(new):
        js, tree = trees.get((a["k"], a["n"][a["k"]] > 0), ((), None))
        for t in (tree.query(a["poly"]) if tree is not None else ()):
            j = js[int(t)]
            if _coplanar(a, old[j]):
                x = a["poly"].intersection(old[j]["poly"]).area
                if x > 1e-6:
                    yield i, j, x


def compare(new: list[dict], old: list[dict], iou_min: float = IOU_MIN) -> tuple[list[tuple], list[int]]:
    """([(status, reason, index of the old one)] per new element, indexes of the old ones that are gone). One to one,
    best overlap first."""
    cand = []
    for i, j, x in _overlaps(new, old):
        u = new[i]["poly"].area + old[j]["poly"].area - x
        cand.append((x / u, u - x, i, j))
    cand.sort(key=lambda t: -t[0])
    res: list = [None] * len(new)
    used: set[int] = set()
    for iou, sym, i, j in cand:
        if res[i] is not None or j in used:
            continue
        same = sym / new[i]["cos"] <= _tolerance(new[i]["area"])
        if not same and iou < iou_min:
            continue
        used.add(j)
        diff = [k for k, v in new[i]["attrs"].items() if old[j]["attrs"].get(k) != v]
        res[i] = ("same" if same and not diff else "mod", ",".join(([] if same else ["geometry"]) + diff), j)
    return [r or ("new", "", -1) for r in res], [j for j in range(len(old)) if j not in used]


def _spaces(new: list[dict], old: list[dict]) -> dict[int, int]:
    """{space: the same one of before}, by floor outline and heights."""
    out: dict[int, int] = {}
    tree = STRtree([s["poly"] for s in old]) if old else None
    for i, a in enumerate(new):
        for j in (tree.query(a["poly"]) if tree is not None else ()):
            b = old[int(j)]
            if max(abs(a["z"][0] - b["z"][0]), abs(a["z"][1] - b["z"][1])) <= PLANE \
                    and a["poly"].symmetric_difference(b["poly"]).area <= _tolerance(a["poly"].area):
                out[i] = int(j)
                break
    return out


def recut(new: dict, old: dict, res: list[tuple], gone: list[int]) -> tuple[list[tuple], list[int], int]:
    """Surfaces that only differ in where the cut is become ("same", "recut"): (res, gone, pieces of before they cover)."""
    space = _spaces(new["SP"], old["SP"])
    open_new = [i for i, r in enumerate(res) if r[0] == "new" or (r[0] == "mod" and r[1] == "geometry")]
    open_old = sorted({*gone, *(res[i][2] for i in open_new if res[i][2] >= 0)})
    key_new = {i: (space.get(e["sp"], -2), space.get(e["other"], -2) if e["other"] >= 0 else -1, tuple(e["attrs"].values()))
               for i in open_new for e in [new["S"][i]]}
    key_old = {j: (e["sp"], e["other"], tuple(e["attrs"].values())) for j in open_old for e in [old["S"][j]]}
    parent: dict = {("n", i): ("n", i) for i in open_new} | {("o", j): ("o", j) for j in open_old}

    def find(x):
        while parent[x] != x:
            x = parent[x]
        return x

    for a, b, _ in _overlaps([new["S"][i] for i in open_new], [old["S"][j] for j in open_old]):
        i, j = open_new[a], open_old[b]
        if key_new[i] == key_old[j]:
            parent[find(("n", i))] = find(("o", j))
    groups: dict = {}
    for x in parent:
        groups.setdefault(find(x), []).append(x)
    owner = {r[2]: i for i, r in enumerate(res) if r[2] >= 0}
    res, lost, covered = list(res), set(gone), 0
    for members in groups.values():
        mine, before = [i for t, i in members if t == "n"], [j for t, j in members if t == "o"]
        if not mine or not before:
            continue
        A = unary_union([new["S"][i]["poly"] for i in mine])
        B = unary_union([old["S"][j]["poly"] for j in before])
        if A.symmetric_difference(B).area / new["S"][mine[0]]["cos"] > _tolerance(A.area):
            continue
        if any(res[i][2] >= 0 and res[i][2] not in before for i in mine) or any(owner.get(j, mine[0]) not in mine for j in before):
            continue  # a modified piece and the one it comes from are not in the same group
        for i in mine:
            res[i] = ("same", "recut", -1)
        lost -= set(before)
        covered += len(before)
    return res, sorted(lost), covered


def between(new_osm, old_osm) -> dict:
    """{"S" | "O" | "H": {"res": per new element, "gone": [old elements], "names": [new names], "count": {...}}}."""
    new, old = elements(new_osm), elements(old_osm)
    out = {}
    for k in "SOH":
        res, gone = compare(new[k], old[k])
        covered = 0
        if k == "S":
            res, gone, covered = recut(new, old, res, gone)
        status = [r[0] for r in res]
        out[k] = {"names": [e["name"] for e in new[k]], "res": res, "gone": [old[k][j] for j in gone],
                  "count": {"same": status.count("same"), "mod": status.count("mod"), "new": status.count("new"), "gone": len(gone),
                            "old": len(old[k]), "recut": sum(r[1] == "recut" for r in res), "recut_old": covered}}
    return out
