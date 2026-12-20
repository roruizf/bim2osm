"""Model check of the third tab of the editor (M20b): what the audit would fail ("fix") and what is legal but a good model
avoids ("better"), and what is only good to know ("info"), read from the sessions and the preview. One entry is one cause (a pair of lines, a jog, a stack that
does not line up), with all the pieces it makes. It informs, it never blocks: Review / Approve stay the gate.

The rules are those of `audit` (G4, G6, G7) and of `Session.precheck`; here they are only grouped. A way to improve an
entry is proposed only after it has been made on a copy through `Session.step` and the pieces are gone (`improve`)."""

from __future__ import annotations

import copy
import itertools
import math
import re
from collections import Counter

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from bim2osm import preview3d
from bim2osm.audit import NEAR_VERTEX, hidden_exteriors, near_vertices
from bim2osm.rooms import _axis_lines, room_polygon

# The limits of "could be better", wider than the audit's (G7: SMALL_AREA 0.5 m2, SMALL_WIDTH 0.10 m). Measured on two real
# buildings (204 and 69 spaces): docs/USAGE.md, "Model check".
WIDE_AREA = 1.0  # m2, any piece
FLOOR_WIDTH = 0.50  # m, a piece of floor or ceiling (the alignment tolerance between storeys, CV4)
EXTERIOR_WIDTH = 0.70  # m, an exterior wall (the jogs S03 removes)
INTERIOR_WIDTH = 0.50  # m, an interior wall
ROOM_WIDTH = 1.2  # m, a room (S10)
FLOOR_CUTS = 1.5  # pieces between two storeys per room of the one with more rooms
SLANT_DEG = 3.0  # an edge this close to an axis, but not on it, is slanted by mistake (S02)
MAX_CHANGE = 0.10  # no way to improve is proposed that changes a room more than this
SAME_LINE = 0.006  # m: the same line before and after the coordinates are made canonical (5 mm)
NEAR_PLACE = 3.0  # m along a pair of lines: farther apart it is another cause
MAX_TRIALS = 6

WIDTH = {"floor": FLOOR_WIDTH, "exterior": EXTERIOR_WIDTH, "interior": INTERIOR_WIDTH}
FIX = ("overlap", "unassigned", "hidden", "partner", "degenerate", "near", "slant")  # worst first
BETTER = ("stack", "lines", "jog", "corner", "step", "narrow", "closing", "note")
INFO = ("cuts",)  # no action belongs to it: not counted with the rest, not marked
OUTLINE_ONLY = ("outline_skew", "outline_g6", "outline_sliver", "outline_area", "near_storeys")  # precheck of F2.1 that F2.2 has not
PAIR = re.compile(r"\b([xy]) = (-?\d+(?:\.\d+)?)\D+?(-?\d+(?:\.\d+)?)")


def piece_class(f: dict) -> str:
    return "floor" if f["type"] != "Wall" else "interior" if f["bc"] == "Surface" else "exterior"


def could_be_better(f: dict) -> bool:
    """A small piece by the wider limits (every small piece of the audit is one)."""
    return f["small"] or f["area"] < WIDE_AREA or f["width"] < WIDTH[piece_class(f)]


# ---------------------------------------------------------------- the two lines that make a piece narrow

def _axis(nx: float, ny: float) -> tuple[str, float, float]:
    """(name, nx, ny) of a direction: x, y, or its angle."""
    if abs(nx) > 0.9999:
        return "x", 1.0, 0.0
    if abs(ny) > 0.9999:
        return "y", 0.0, 1.0
    if nx < 0:
        nx, ny = -nx, -ny
    return f"{math.degrees(math.atan2(ny, nx)):.1f}", nx, ny


def _pair(nx: float, ny: float, pts: list) -> dict:
    name, nx, ny = _axis(nx, ny)
    across = [nx * p[0] + ny * p[1] for p in pts]
    tx, ty = (0.0, 1.0) if name == "x" else (1.0, 0.0) if name == "y" else (-ny, nx)
    along = [tx * p[0] + ty * p[1] for p in pts]
    return {"axis": name, "c": (min(across), max(across)), "along": (min(along), max(along))}


def pairs_of(f: dict) -> list[dict]:
    """The pair of lines (or of heights) between which a piece is narrow; a second one when it is narrow both ways."""
    ring = f["ring"]
    if f["type"] == "Wall":
        a, b = max(((p, q) for p in ring for q in ring), key=lambda t: math.hypot(t[1][0] - t[0][0], t[1][1] - t[0][1]))
        length, z = math.hypot(b[0] - a[0], b[1] - a[1]), [p[2] for p in ring]
        if length > max(z) - min(z):
            return [{"axis": "z", "c": (min(z), max(z)), "along": (0.0, 0.0)}]
        return [_pair((b[0] - a[0]) / length, (b[1] - a[1]) / length, [a, b])]
    r = Polygon([p[:2] for p in ring]).minimum_rotated_rectangle
    if r.geom_type != "Polygon":
        return []
    c = list(r.exterior.coords)
    sides = sorted((math.dist(c[i], c[i + 1]), i) for i in (0, 1))
    out = []
    for length, i in sides:
        if length > 1e-9 and (not out or length < WIDTH["floor"]):
            out.append(_pair((c[i + 1][0] - c[i][0]) / length, (c[i + 1][1] - c[i][1]) / length, [p[:2] for p in ring]))
    return out


def _same_pair(p: dict, q: dict) -> bool:
    return p["axis"] == q["axis"] and all(abs(a - b) <= SAME_LINE for a, b in zip(p["c"], q["c"], strict=True))


def _same_place(p: dict, q: dict) -> bool:
    return max(p["along"][0], q["along"][0]) - min(p["along"][1], q["along"][1]) <= NEAR_PLACE


# ---------------------------------------------------------------- what is accepted

def acknowledged(outline, rooms=None) -> list[dict]:
    """The observations "Approve anyway" accepted and that still hold (their storey is approved): {level, key, pairs}."""
    out = []
    for s in (outline, rooms):
        for lv, notes in ((s.s.get("approved_notes") or {}) if s is not None else {}).items():
            if not s.s["approved"].get(lv):
                continue
            for a in notes:
                key, text = (a["key"], a.get("msg", "")) if isinstance(a, dict) else (a, a)
                pairs = [{"axis": m[1], "c": tuple(sorted((float(m[2]), float(m[3]))))} for m in PAIR.finditer(text)]
                out.append({"level": lv, "key": key, "pairs": pairs})
    return out


# ---------------------------------------------------------------- the entries

def _short(name: str) -> str:
    return name.split("_", 1)[1] if "_" in name else name


class _Union:
    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, i: int) -> int:
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def join(self, i: int, j: int) -> None:
        self.p[self.find(i)] = self.find(j)


def _ring_edges(p: Polygon) -> list[tuple]:
    return [e for r in (p.exterior, *p.interiors) for e in itertools.pairwise(r.coords)]


def _items(outline, rooms) -> list[dict]:
    """The observations of the pre-check of both sessions, with their stage and storey."""
    out = []
    for s in ([outline] if rooms is None else [rooms, outline]):
        only = s is outline and rooms is not None
        for lv in s.levels:
            for it in s.precheck(lv):
                if not only or it["text"] in OUTLINE_ONLY:
                    out.append({**it, "level": lv, "stage": s.stage, "spanish": s._say(_spanish(), it["text"], it["values"])})
    return out


def _spanish():
    from bim2osm.i18n import editor_texts

    return editor_texts({"ui_language": "es"})


class Check:
    """The entries of one state of the sessions."""

    def __init__(self, outline, rooms, data: dict, keep: dict, ack: list[dict] | None = None):
        self.outline, self.rooms, self.s = outline, rooms, rooms or outline
        self.data, self.sp, self.f = data, data["spaces"], data["surfaces"]
        self.poly = [s["poly"] for s in keep["spaces"]]
        self.order = [name for name, _ in data["stories"]]
        self.ack = acknowledged(outline, rooms) if ack is None else ack
        self.groups: list[dict] = []

    # -- helpers
    def sheet(self, i: int) -> str:
        """Where a space is edited: its storey, or its plate."""
        return self.sp[i].get("edit") or self.order[self.sp[i]["level"]]

    def rank(self, lv: str) -> int:
        return self.order.index(self.outline.base.get(lv, lv)) if self.outline.base.get(lv, lv) in self.order else 99

    def add(self, group: str, kind: str, els=(), **kw) -> dict:
        g = {"group": group, "kind": kind, "els": list(els), "items": [], "pairs": [], "st": set(), "rooms": set(), "msg": None, **kw}
        for i in g["els"]:
            for j in (self.f[i]["space"], self.f[i]["other"]):
                if j is not None:
                    g["st"].add(self.sheet(j))
                    g["rooms"].add(self.sp[j]["name"])
        self.groups.append(g)
        return g

    def by_pair(self, level: str, pair: dict, group: str | None = None) -> dict | None:
        """The entry these two lines are already in."""
        return next((g for g in self.groups if (group is None or g["group"] == group) and level in g["st"]
                     and any(_same_pair(pair, q) and _same_place(pair, q) for q in g["pairs"])), None)

    # -- the kinds
    def run(self) -> dict:
        self.broken()
        self.small_pieces()
        self.prechecked()
        self.narrow_rooms()
        self.cut_floors()
        return self.result()

    def broken(self) -> None:
        f, sp = self.f, self.sp
        for (kind, key), members in self._overlaps().items():
            self.add("fix", kind, st=set(key[:1]), rooms=set(key[1:]), m2=members[0], at=members[1])
        hidden = hidden_exteriors([(i, x["space"], x["bc"], x["ring"], *x.get("holes", ())) for i, x in enumerate(f)])
        seen: dict[tuple, list] = {}
        for i, j, _ in hidden:
            seen.setdefault(tuple(sorted((f[i]["space"], f[j]["space"]))), []).append(i)
        for els in seen.values():
            self.add("fix", "hidden", els)
        sides: dict[tuple, list[int]] = {}
        for i, x in enumerate(f):
            if x["bc"] == "Surface":
                sides.setdefault((x["space"], x["other"]), []).append(i)
        alone = [i for (a, b), els in sides.items() for i in els if not self._twin(i, sides.get((b, a), []))]
        for k, els in itertools.groupby(sorted(alone, key=lambda i: sorted((f[i]["space"], f[i]["other"]))), key=lambda i: sorted((f[i]["space"], f[i]["other"]))):
            self.add("fix", "partner", list(els), between=k)
        thin = [i for i, x in enumerate(f) if x["width"] < NEAR_VERTEX or len({tuple(p) for p in x["ring"]}) < 3]
        for i in thin:
            self._join_pair("degenerate", i)
        for k in range(len(sp)):
            mine = [i for i, x in enumerate(f) if x["space"] == k]
            for a, b, d in near_vertices([tuple(p) for i in mine for p in f[i]["ring"]]):
                pair = _pair((b[0] - a[0]) / d, (b[1] - a[1]) / d, [a, b]) if abs(b[2] - a[2]) < d * 0.9 else {"axis": "z", "c": tuple(sorted((a[2], b[2]))), "along": (0, 0)}
                g = self.by_pair(self.sheet(k), pair) or next((g for g in self.groups if g["group"] == "fix" and any(_same_pair(pair, q) and _same_place(pair, q) for q in g["pairs"])), None)
                g = g or self.add("fix", "near", pairs=[pair], at=[a[0], a[1]], z=a[2])
                g["st"].add(self.sheet(k))
                g["rooms"].add(sp[k]["name"])
        self._slanted()

    def _overlaps(self) -> dict:
        out = {}
        for lv in self.s.levels:
            recs = [z for z in self.s.rooms[lv] if not z.get("outdoor")]
            ps = [room_polygon(z) for z in recs]
            tree = STRtree(ps)
            for i, p in enumerate(ps):
                for j in tree.query(p):
                    if j > i:
                        q = p.intersection(ps[int(j)])
                        if q.area > 1e-2:
                            out["overlap", (lv, recs[i]["name"], recs[int(j)]["name"])] = (q.area, list(q.representative_point().coords[0]))
        return out

    def _slanted(self) -> None:
        """Edges of rooms and verticals off their axis by more than 5 mm (the check of the outline, `check_edited_envelope`)."""
        from bim2osm.schema import check_edited_envelope

        for lv in self.s.levels:
            for z in self.s.rooms[lv]:
                if z.get("outdoor") or z.get("void"):
                    continue
                p = room_polygon(z)
                skew = next(c for c in check_edited_envelope(p, p, None) if c["check"] == "orthogonal")["at"]
                bad = [a for a in skew if self._nearly_straight(p, a)]
                for at in bad:
                    g = next((g for g in self.groups if g["kind"] == "slant" and lv in g["st"] and math.dist(g["at"], at) < 0.05), None)
                    g = g or self.add("fix", "slant", st={lv}, at=at)
                    g["rooms"].add(z["name"])
                    g["els"] += [i for i, x in enumerate(self.f) if x["type"] == "Wall" and self.sp[x["space"]]["name"] == z["name"] and x["space"] < (x["other"] if x["other"] is not None else 1e9)
                                 and self._near_wall(x, at) and i not in g["els"]]

    @staticmethod
    def _nearly_straight(p: Polygon, at) -> bool:
        a, b = min(_ring_edges(p), key=lambda e: LineString(e).distance(Point(at)))
        t = math.degrees(math.atan2(abs(b[1] - a[1]), abs(b[0] - a[0])))
        return min(t, 90 - t) <= SLANT_DEG

    @staticmethod
    def _near_wall(x: dict, at) -> bool:
        pts = [p[:2] for p in x["ring"]]
        a, b = max(((p, q) for p in pts for q in pts), key=lambda t: math.dist(*t))
        return math.dist(a, b) > 1e-6 and LineString([a, b]).distance(Point(at)) < 0.02

    def _join_pair(self, kind: str, i: int) -> None:
        ps = pairs_of(self.f[i])[:1]
        g = self.by_pair(self.sheet(self.f[i]["space"]), ps[0], "fix") if ps else None
        if g is None:
            g = self.add("fix", kind, pairs=ps)
        for j in (self.f[i]["space"], self.f[i]["other"]):
            if j is not None:
                g["st"].add(self.sheet(j))
                g["rooms"].add(self.sp[j]["name"])
        if not self._twin(i, g["els"]):
            g["els"].append(i)

    def _twin(self, i: int, els) -> bool:
        x = self.f[i]
        return x["other"] is not None and any(self.f[j]["space"] == x["other"] and self.f[j]["other"] == x["space"] and abs(self.f[j]["area"] - x["area"]) < 1e-3
                                              and (self.f[j]["type"] == "Wall") == (x["type"] == "Wall") and math.dist(_mid(self.f[j]), _mid(x)) < 0.02 for j in els)

    def _vertical_keys(self, i: int, ps: list[dict]) -> tuple | None:
        """("stack", lower, upper): the pair is made by a vertical that does not line up with itself on the next storey;
        ("corner", stack): the piece is a step of the outline of a vertical."""
        x, sp = self.f[i], self.sp
        if x["type"] != "Wall" and x["other"] is not None:
            q = Polygon([p[:2] for p in x["ring"]])
            a, b = sorted((x["space"], x["other"]), key=lambda k: sp[k]["level"])
            fixed = lambda lv: [k for k in range(len(sp)) if sp[k]["fixed"] and sp[k]["level"] == lv and self.poly[k].distance(q) < 0.01]
            for lo, up in itertools.product(fixed(sp[a]["level"]), fixed(sp[b]["level"])):
                A, B = self.poly[lo], self.poly[up]
                iou = A.intersection(B).area / A.union(B).area
                if not 0.5 <= iou < 0.9999:
                    continue
                at = lambda P, axis, c: any(ax == axis and abs(d - c) <= SAME_LINE for ax, d, *_ in _axis_lines({"": P}))
                for p in ps:
                    if p["axis"] in "xy" and (at(A, p["axis"], p["c"][0]) and at(B, p["axis"], p["c"][1]) or at(A, p["axis"], p["c"][1]) and at(B, p["axis"], p["c"][0])):
                        return "stack", lo, up
        elif x["type"] == "Wall" and ps[0]["axis"] != "z":
            for k in (x["space"], x["other"]):
                if k is not None and sp[k]["fixed"] and self._whole_edge(k, x):
                    return "corner", sp[k]["stack"]
        return None

    def _whole_edge(self, k: int, x: dict) -> bool:
        """The wall piece is a whole edge of the space (a jog of it), not a stretch between two others."""
        return _is_edge(x, _ring_edges(self.poly[k]))

    def _jog(self, x: dict) -> bool:
        """The wall piece is a jog: a whole edge of a room or, outside, of the outline."""
        if x["type"] != "Wall":
            return False
        if x["bc"] != "Surface" and _is_edge(x, _ring_edges(Polygon((self.s if self.sheet(x["space"]) in self.s.envs else self.outline).envs[self.sheet(x["space"])]))):
            return True
        return any(k is not None and self._whole_edge(k, x) for k in (x["space"], x["other"]))

    def small_pieces(self) -> None:
        f, done = self.f, {i for g in self.groups for i in g["els"] if g["kind"] == "degenerate"}
        all_ = [i for i, x in enumerate(f) if could_be_better(x)]
        self.twins: dict[int, int] = {}
        once: list[int] = []
        for i in all_:
            j = next((j for j in once if self._twin(i, [j])), None)
            if j is None:
                once.append(i)
            else:
                self.twins[i] = j
        n = len(once)
        ps = [pairs_of(f[i]) for i in once]
        uni, keys = _Union(n), [self._vertical_keys(i, p) if p else None for i, p in zip(once, ps, strict=True)]
        sure = [k for k in range(n) if len(ps[k]) == 1]
        for a, b in itertools.combinations(range(n), 2):
            if keys[a] is not None and keys[a] == keys[b]:
                uni.join(a, b)
        mine: list[dict | None] = [p[0] if p else None for p in ps]
        for k in range(n):  # narrow both ways (a corner): with the pair that more pieces have
            if len(ps[k]) > 1:
                mine[k] = max(ps[k], key=lambda p: sum(_same_pair(p, mine[j]) and _same_place(p, mine[j]) for j in sure))
        for a, b in itertools.combinations(range(n), 2):
            if mine[a] and mine[b] and _same_pair(mine[a], mine[b]) and (mine[a]["axis"] == "z" and self._touch(once[a], once[b]) or mine[a]["axis"] != "z" and _same_place(mine[a], mine[b])):
                uni.join(a, b)
        groups: dict[int, list[int]] = {}
        for k in range(n):
            groups.setdefault(uni.find(k), []).append(k)
        for ks in groups.values():
            ks = [k for k in ks if once[k] not in done]
            if not ks:
                continue
            tags = {keys[k][0] for k in ks if keys[k]}
            jog = any(self._jog(f[once[k]]) for k in ks)
            kind = "stack" if "stack" in tags else "corner" if "corner" in tags else "step" if any(mine[k] and mine[k]["axis"] == "z" for k in ks) else "jog" if jog else "lines"
            g = self.add("better", kind, [once[k] for k in ks])
            for k in sorted(ks, key=lambda k: f[once[k]]["width"]):
                old = mine[k] and next((q for q in g["pairs"] if _same_pair(mine[k], q)), None)
                if old:
                    old["along"] = (min(old["along"][0], mine[k]["along"][0]), max(old["along"][1], mine[k]["along"][1]))
                    old["n"] += 1
                elif mine[k]:
                    g["pairs"].append({**mine[k], "n": 1})
            g["pairs"].sort(key=lambda p: -p["n"])
            for pl in [lv for lv, b in self.outline.base.items() if b != lv and b in g["st"]]:  # a plate that has one of the two lines
                if any(p["axis"] in "xy" and self.owners(pl, p["axis"], c, p["along"]) and not any(self.owners(lv, p["axis"], c, p["along"]) for lv in g["st"]) for p in g["pairs"] for c in p["c"]):
                    g["st"].add(pl)
            if kind in ("stack", "corner"):
                own = {k2 for k in ks if keys[k] for k2 in (keys[k][1:] if keys[k][0] == "stack" else [])}
                g["rooms"] = {self.sp[k]["name"] for k in own} or {self.sp[j]["name"] for k in ks for j in (f[once[k]]["space"], f[once[k]]["other"]) if j is not None and self.sp[j]["fixed"]}

    def _touch(self, i: int, j: int) -> bool:
        return min(math.dist(p, q) for p in self.f[i]["ring"] for q in self.f[j]["ring"]) < 0.5

    def prechecked(self) -> None:
        """The observations of Review join the entry of their cause; the rest are entries of their own."""
        for it in _items(self.outline, self.rooms):
            v, lv, text = it["values"], it["level"], it["text"]
            pair, along = None, 0.0
            if "axis" in v:
                along = it["at"][1] if v["axis"] == "x" else it["at"][0]
                pair = {"axis": v["axis"], "c": tuple(sorted((float(v["c"]), float(v["d"])))), "along": (along, along)}
            g = None
            if text in ("near_lines", "strip_mm"):
                g = self.by_pair(lv, pair, "fix") or self.add("fix", "near", pairs=[pair], at=it["at"])
            elif text == "outline_g6":
                g = next((g for g in self.groups if g["kind"] == "near" and lv in g["st"] and math.dist(g.get("at") or (1e9, 1e9), it["at"]) < 0.5), None)
                g = g or self.add("fix", "near", at=it["at"])
            elif text == "outline_skew":
                env = Polygon(self.outline.envs[lv]) if it["stage"] == "outline" else Polygon(self.s.envs[lv])
                slant = self._nearly_straight(env, it["at"])
                g = next((g for g in self.groups if g["kind"] == "slant" and lv in g["st"] and math.dist(g["at"], it["at"]) < 0.05), None)
                g = g or (self.add("fix", "slant", at=it["at"]) if slant else self.add("better", "note", at=it["at"], msg=it["msg"]))
            elif text == "unassigned":
                g = self.add("fix", "unassigned", at=it["at"], m2=float(v["area"]))
                g["rooms"] |= {z["name"] for z in self.s.rooms[lv] if z.get("void") and room_polygon(z).distance(Point(it["at"])) < 1e-3}
            elif text == "strips_fix":
                g = self.by_pair(lv, pair) or self.add("better", "closing", pairs=[pair], at=it["at"])
                g["st"] |= {v["lo"], v["up"]}
                g["rooms"].add(f"{v['level']}_{v['room']}")
                move = {"level": v["level"], "room": v["room"], "axis": v["axis"], "from": v["c"], "to": v["d"], "along": along, "changes": v["changes"]}
                if move not in g.setdefault("closing", []):
                    g["closing"].append(move)
                if not g["els"]:  # Review lists the strip too: it has no piece in the model
                    g["kind"] = "closing"
            elif text in ("strip_cm", "plate_jog", "near_storeys"):  # plate_jog: a small wall where an own plate meets the storey
                g = self.by_pair(lv, pair) or self.add("better", "note" if text == "near_storeys" else "lines", pairs=[pair], at=it["at"],
                                                       msg=it["msg"] if text == "near_storeys" else None)
                g["st"] |= {v["other"]} if "other" in v else set()
            elif text == "short_edge":
                g = next((g for g in self.groups if g["group"] == "better" and lv in g["st"] and self._near(g, it["at"])), None)
            elif text == "tiny_room":
                g = next((g for g in self.groups if g["kind"] == "narrow" and f"{lv}_{v['room']}" in g["rooms"]), None) or self.add("better", "narrow", rooms={f"{lv}_{v['room']}"})
            elif text == "stack":
                g = next((g for g in self.groups if g["kind"] == "stack" and {f"{lv}_{v['room']}", f"{v['other']}_{v['room2']}"} & g["rooms"]), None)
                g = g or self.add("better", "stack")
                g["st"].add(v["other"])
                g["rooms"] |= {f"{lv}_{v['room']}", f"{v['other']}_{v['room2']}"}
            elif text == "outline_sliver":
                g = next((g for g in self.groups if g["group"] == "better" and {lv, v["below"]} <= g["st"] and self._near(g, it["at"], 0.6)), None)
            if g is None:
                same = next((g for g in self.groups if g["kind"] == "note" and text != "outline_area" and g["msg"] == it["msg"]), None)
                g = same or self.add("better", "note", at=it["at"], msg=it["msg"])
                if text == "outline_sliver":
                    g["st"].add(v["below"])
                if "room" in v:
                    g["rooms"].add(f"{lv}_{v['room']}")
            g["st"].add(lv)
            g["items"].append(it)
            g.setdefault("at", it["at"])

    def _near(self, g: dict, at, d: float = 0.3) -> bool:
        shape = lambda x: (Polygon if x["type"] != "Wall" else LineString)([p[:2] for p in x["ring"]])
        return any(shape(self.f[i]).distance(Point(at)) < d for i in g["els"])

    def narrow_rooms(self) -> None:
        for lv in self.s.levels if self.rooms is not None else []:
            thin = [z for z in self.rooms.rooms[lv] if not (z["fixed"] or z.get("void") or z.get("outdoor")) and room_polygon(z).buffer(-ROOM_WIDTH / 2).is_empty]
            while thin:
                cause = [thin.pop()]
                while True:
                    u = unary_union([room_polygon(z) for z in cause])
                    more = next((z for z in thin if room_polygon(z).boundary.intersection(u.boundary).length > 0.1), None)
                    if more is None:
                        break
                    thin.remove(more)
                    cause.append(more)
                names = {z["name"] for z in cause}
                g = next((g for g in self.groups if g["kind"] == "narrow" and names & g["rooms"]), None) or self.add("better", "narrow")
                g["st"].add(lv)
                g["rooms"] |= names
        for g in self.groups:
            if g["kind"] == "narrow":
                zs = [z for lv in g["st"] for z in self.rooms.rooms[lv] if z["name"] in g["rooms"]]
                q = unary_union([room_polygon(z) for z in zs])
                g["m2"], g["at"] = q.area, list(q.representative_point().coords[0])
                g["d"] = min(_inscribed(room_polygon(z)) for z in zs)
                g["els"] = [i for i, x in enumerate(self.f) if x["type"] == "Floor" and self.sp[x["space"]]["name"] in g["rooms"]]

    def cut_floors(self) -> None:
        for k in range(len(self.order) - 1):
            els = [i for i, x in enumerate(self.f) if x["type"] == "Floor" and x["bc"] == "Surface" and (self.sp[x["space"]]["level"], self.sp[x["other"]]["level"]) == (k + 1, k)]
            rooms = [sum(s["level"] == j for s in self.sp) for j in (k, k + 1)]
            if els and len(els) > FLOOR_CUTS * max(rooms):
                worst = Counter(self.f[i]["space"] for i in els).most_common(1)[0][0]
                g = self.add("info", "cuts", els, count=rooms, at=self.sp[worst]["at"])
                g["rooms"] = {self.sp[worst]["name"]}

    # -- the result
    def result(self) -> dict:
        out = []
        for g in self.groups:
            st = sorted(g["st"], key=lambda lv: (self.rank(lv), lv))
            el = g["els"]
            zs = sorted({round(p[2], 3) for i in el for p in self.f[i]["ring"]}) if el and g["kind"] not in ("cuts", "narrow") else []
            inside = [i for i in el if self.f[i]["type"] != "Wall"]
            worst = min(el, key=lambda i: self.f[i]["width"]) if el else None
            at = g.get("at") if worst is None or g["kind"] in ("cuts", "narrow") else _mid(self.f[worst])[:2]
            if at is None:
                at = next((s["at"] for s in self.sp if s["name"] in g["rooms"]), self.sp[0]["at"])
            own = [i for i in el if self.f[i]["small"]]
            sure = {p for p in own if g["kind"] not in ("cuts", "narrow")}
            g7 = len(sure) + sum(1 for t, j in getattr(self, "twins", {}).items() if j in sure and self.f[t]["small"])
            d = g.get("d", min((p["c"][1] - p["c"][0] for p in g["pairs"]), default=None))
            e = {"group": g["group"], "kind": g["kind"], "st": st, "rooms": sorted(g["rooms"]), "els": sorted(el), "n": len(el) if g["kind"] != "narrow" else 0,
                 "m2": round(g.get("m2", sum(self.f[i]["area"] for i in el)), 3), "g7": g7, "d": None if d is None else round(d, 3),
                 "dmax": round(max((p["c"][1] - p["c"][0] for p in g["pairs"]), default=0.0), 3),
                 "pairs": [{"axis": p["axis"], "c": [round(c, 3) for c in p["c"]], "along": [round(c, 2) for c in p["along"]]} for p in g["pairs"]],
                 "at": [round(float(c), 3) for c in at] if at else None, "box": self._box(g), "z": zs, "msg": g["msg"],
                 "between": bool(inside) and len({self.sp[j]["level"] for i in inside for j in (self.f[i]["space"], self.f[i]["other"]) if j is not None}) > 1,
                 "closing": g.get("closing", []), "count": g.get("count"), "items": sorted({it["key"] for it in g["items"]}), "src": g["items"][0]["stage"] if g["items"] else None, "acc": self._accepted(g)}
            e |= self._who_moves(e)
            e["go"] = self._where(e)
            out.append(e)
        rank = ("fix", "better", "info")
        out.sort(key=lambda e: (rank.index(e["group"]), e["kind"] in ("closing", "note"), -min(e["g7"], 1), FIX.index(e["kind"]) if e["group"] == "fix" else 0,
                                -e["g7"], -e["n"], -e["m2"], e["st"], e["rooms"], str(e["pairs"]), str(e["at"])))
        for i, e in enumerate(out):
            e["id"] = i
        left = [e for e in out if not e["acc"]]
        return {"entries": out, "counts": {"fix": sum(e["group"] == "fix" for e in left), "better": sum(e["group"] == "better" for e in left), "info": sum(e["group"] == "info" for e in left), "accepted": len(out) - len(left)},
                "g7": sum(e["g7"] for e in out), "limits": {"area": WIDE_AREA, "floor": FLOOR_WIDTH, "exterior": EXTERIOR_WIDTH, "interior": INTERIOR_WIDTH, "room": ROOM_WIDTH, "change": MAX_CHANGE}}

    def _box(self, g: dict) -> list | None:
        pts = [p for i in g["els"] for p in self.f[i]["ring"]] if g["kind"] != "cuts" else []
        if not pts:
            return None
        return [round(min(p[0] for p in pts), 2), round(min(p[1] for p in pts), 2), round(max(p[0] for p in pts), 2), round(max(p[1] for p in pts), 2)]

    def _accepted(self, g: dict) -> bool:
        """Every observation of Review in this entry was accepted; or it has none, and its two lines were."""
        if g["items"]:
            return all(any(a["level"] == it["level"] and a["key"] in (it["key"], it["spanish"], it["en"]) for a in self.ack) for it in g["items"])
        return bool(g["pairs"]) and all(any(a["level"] in g["st"] and any(q["axis"] == p["axis"] and all(abs(x - y) <= SAME_LINE for x, y in zip(q["c"], p["c"], strict=True)) for q in a["pairs"])
                                            for a in self.ack) for p in g["pairs"])

    # -- whose lines they are
    def lines(self, level: str) -> list[tuple]:
        """(axis, coordinate, lo, hi, owner, what) of a storey or plate as it is drawn (before integration); what: outline |
        vertical | room."""
        cache = self.__dict__.setdefault("_lines", {})
        if level not in cache:
            s = self.s if level in self.s.levels else self.outline
            recs = {z["name"]: z for z in s.rooms[level] if not z.get("outdoor")} if s is self.rooms or self.rooms is None else {}
            env = _axis_lines({}, Polygon(s.envs[level]))
            out = [(ax, c, lo, hi, None, "outline") for ax, c, lo, hi, _ in env]
            for ax, c, lo, hi, o in _axis_lines({n: room_polygon(z) for n, z in recs.items()}):
                if recs[o]["fixed"]:
                    out.append((ax, c, lo, hi, o, "vertical"))
                elif not any(ax == bx and abs(c - d) < 1e-3 and lo >= a0 - 1e-3 and hi <= a1 + 1e-3 for bx, d, a0, a1, _ in env):
                    out.append((ax, c, lo, hi, o, "room"))
            cache[level] = out
        return cache[level]

    def owners(self, level: str, axis: str, c: float, along) -> list[tuple]:
        lo, hi = along[0] - 0.05, along[1] + 0.05
        return [ln for ln in self.lines(level) if ln[0] == axis and abs(ln[1] - c) <= SAME_LINE and ln[3] >= lo and ln[2] <= hi]

    def _who_moves(self, e: dict) -> dict:
        """f21: no side of it can move without a vertical element or the outline (F2.1)."""
        if e["kind"] in ("stack", "corner", "step"):
            return {"f21": True}
        if e["kind"] in ("jog", "lines", "near", "degenerate") and e["pairs"]:
            free = False
            for p in e["pairs"]:
                for lv, c in itertools.product(e["st"], p["c"]):
                    who = {w for *_, w in self.owners(lv, p["axis"], c, p["along"])} if p["axis"] in "xy" else set()
                    free = free or who == {"room"}
            return {"f21": not free}
        return {"f21": False}

    def _where(self, e: dict) -> dict:
        """The tab, storey and place to look at it in plan."""
        real = [lv for lv in e["st"] if self.rooms is not None and lv in self.rooms.levels]
        plates = [lv for lv in e["st"] if self.outline.base.get(lv, lv) != lv]
        stage = "outline" if self.rooms is None or plates or e["f21"] or (e["kind"] == "note" and (not real or e["src"] == "outline")) else "rooms"
        levels = [lv for lv in (plates or e["st"]) if lv in (self.outline if stage == "outline" else self.rooms).levels] or e["st"]
        level = levels[-1] if e["between"] or len(e["st"]) > 1 else levels[0]
        if e["kind"] in ("jog", "corner") and not e["between"]:
            level = levels[0]
        near = (self.outline if stage == "outline" else self.rooms).neigh.get(level, {"below": None, "above": None})
        b = e["box"]
        return {"stage": stage, "level": level, "at": e["at"], "size": round(max(b[2] - b[0], b[3] - b[1], 0.5), 2) if b else 2.0, "names": [n for n in e["rooms"] if n.startswith(f"{level}_")],
                "show": [side for side in ("below", "above") if near[side] in e["st"] and (e["between"] or e["kind"] in ("closing", "near", "stack", "cuts", "lines"))]}


def _mid(x: dict) -> list[float]:
    return [sum(p[k] for p in x["ring"]) / len(x["ring"]) for k in range(3)]


def _is_edge(x: dict, edges: list[tuple]) -> bool:
    pts = [p[:2] for p in x["ring"]]
    a, b = max(((p, q) for p in pts for q in pts), key=lambda t: math.dist(*t))
    return any(min(math.dist(a, c) + math.dist(b, d), math.dist(a, d) + math.dist(b, c)) < 2 * SAME_LINE for c, d in edges)


def _inscribed(p: Polygon) -> float:
    lo, hi = 0.0, 2 * ROOM_WIDTH
    for _ in range(24):
        m = (lo + hi) / 2
        lo, hi = (lo, m) if p.buffer(-m / 2).is_empty else (m, hi)
    return round(lo, 2)


def find(outline, rooms, data: dict, keep: dict, ack: list[dict] | None = None) -> dict:
    """{entries, counts: {fix, better, info, accepted}, g7, limits} of the sessions as they are in `data` (`preview3d.build`)."""
    return Check(outline, rooms, data, keep, ack).run()


# ---------------------------------------------------------------- the same list from a compiled model (the final 3D viewer)

class _Drawn:
    """What `Check` asks a session for, read from the spaces of a model: no plates, nothing frozen, nothing to approve."""

    def __init__(self, names: list[str], spaces: list[dict]):
        self.stage, self.levels, self.base, self.s, self.envs = "rooms", names, {n: n for n in names}, {}, {}
        self.rooms: dict[str, list[dict]] = {n: [] for n in names}
        for sp in spaces:
            for p in getattr(sp["poly"], "geoms", [sp["poly"]]):
                if p.geom_type == "Polygon" and not p.is_empty:
                    self.rooms[names[sp["level"]]].append({"name": sp["name"], "fixed": sp["fixed"], "polygon": list(p.exterior.coords),
                                                           "holes": [list(h.coords) for h in p.interiors]})
        for n in names:
            u = unary_union([room_polygon(z).buffer(1e-4, join_style="mitre") for z in self.rooms[n]])
            parts = [p for p in getattr(u, "geoms", [u]) if p.geom_type == "Polygon" and not p.is_empty]
            self.envs[n] = list(max(parts, key=lambda p: p.area).buffer(-1e-4, join_style="mitre").simplify(2e-3).exterior.coords) if parts else [(0, 0), (0, 0), (0, 0), (0, 0)]


class _OfModel(Check):
    """The pieces of a compiled model by the same limits and the same grouping: lines, jogs, height steps, steps of a
    vertical and verticals that do not line up, narrow rooms, cut floors. The audit checks the rest (G2 to G6)."""

    def run(self) -> dict:
        self.small_pieces()
        self.narrow_rooms()
        self.cut_floors()
        return self.result()

    def _who_moves(self, e: dict) -> dict:  # the editor sessions know it
        return {"f21": False}

    def _where(self, e: dict) -> dict:
        return {}


def of_model(stories: list[str], spaces: list[dict], surfaces: list[dict]) -> dict:
    """`find` of a compiled model. stories: names, bottom to top; spaces: {name, level, poly (floor outline without points in
    the middle of a side), fixed (a vertical element), at}; surfaces: {space, other, type, bc, ring, area, width, small} (`small`: the audit's G7), interior pieces on both
    sides. `els` of an entry = indexes of `surfaces`."""
    drawn = _Drawn(stories, spaces)
    stack: list[Polygon] = []
    sp = []
    for s in spaces:
        k = None
        if s["fixed"]:
            k = next((i for i, p in enumerate(stack) if p.intersection(s["poly"]).area / p.union(s["poly"]).area >= 0.9), len(stack))
            stack += [s["poly"]] if k == len(stack) else []
        sp.append({**s, "edit": None, "stack": k})
    data = {"spaces": sp, "surfaces": surfaces, "stories": [[n, 0.0] for n in stories]}
    return _OfModel(drawn, drawn, data, {"spaces": sp}, []).run()


# ---------------------------------------------------------------- ways to improve, tried on a copy

def _trial(s):
    """A copy of a session that takes steps and writes nothing."""
    c = copy.copy(s)
    c.rooms, c.envs = copy.deepcopy(s.rooms), copy.deepcopy(s.envs)
    c.s = {**s.s, "steps": copy.deepcopy(s.s["steps"]), "redo": [], "approved": {}}
    c._strips, c.save = None, lambda: None
    return c


def candidates(ck: Check, e: dict) -> list[dict]:
    """The orders that could remove an entry, smallest change first, F2.2 before F2.1: {steps: [(stage, level, op)], moves:
    what the page says}."""
    out = []
    if e["kind"] == "narrow":
        lv, zs = e["st"][0], {z["name"]: room_polygon(z) for z in ck.rooms.rooms[e["st"][0]] if not (z["fixed"] or z.get("void") or z.get("outdoor"))}
        mine = unary_union([zs[n] for n in e["rooms"]])
        ways = [list(e["rooms"])] if len(e["rooms"]) > 1 else []
        near = sorted(((zs[n].boundary.intersection(mine.boundary).length, n) for n in zs if n not in e["rooms"]), reverse=True)
        ways += [[n, *e["rooms"]] for length, n in near if length > 0.5][:2]
        return [{"f21": False, "steps": [("rooms", lv, {"op": "merge", "rooms": w})], "moves": [{"do": "merge", "level": lv, "rooms": w}], "size": i} for i, w in enumerate(ways)]
    if e["closing"]:
        ms, steps = e["closing"], []
        for m in ms:  # the very move the integration makes
            edge = next((ln for ln in ck.lines(m["level"]) if ln[4] == f"{m['level']}_{m['room']}" and ln[0] == m["axis"] and abs(ln[1] - m["from"]) <= 1e-3), None)
            if edge:
                u = (edge[2] + edge[3]) / 2
                steps.append(("rooms", m["level"], {"op": "move_edge", "room": edge[4], "axis": m["axis"], "to": m["to"], "at": [edge[1], u] if m["axis"] == "x" else [u, edge[1]]}))
        out.append({"f21": False, "steps": steps, "size": 0, "moves": [{"do": "line", "level": m["level"], "axis": m["axis"], "from": m["from"], "to": m["to"], "rooms": [f"{m['level']}_{m['room']}"]} for m in ms]})
    if e["kind"] not in ("lines", "jog", "near", "degenerate", "closing", "stack"):
        return out
    for p in e["pairs"][:3] if e["kind"] != "stack" else []:
        if p["axis"] not in "xy":
            continue
        for k in (0, 1):
            for what in ("room", "outline", "vertical"):
                steps, moves, size = [], [], 0.0
                for lv in e["st"]:
                    target = [ln[1] for x in e["st"] for ln in ck.owners(x, p["axis"], p["c"][1 - k], p["along"])]
                    to = min(target, key=lambda v: abs(v - p["c"][1 - k])) if target else p["c"][1 - k]
                    for ln in _spans([ln for ln in ck.owners(lv, p["axis"], p["c"][k], p["along"]) if ln[5] == what], what):
                        if what == "vertical" and _moved_with(ck, lv, ln[4], steps):
                            continue  # its stack moves with it
                        ops = _op(ck, lv, what, p["axis"], ln, to, p["along"])
                        steps += ops
                        name = next((op["room"] for st, _, op in ops if what == "vertical" and st == "outline"), ln[4])  # as F2.1 calls it
                        moves.append({"do": {"room": "line"}.get(what, what), "level": lv, "axis": p["axis"], "from": round(ln[1], 3), "to": round(to, 3), "rooms": [name] if name else []})
                        size += abs(to - ln[1]) * (ln[3] - ln[2])
                if steps:
                    out.append({"f21": what != "room" or ck.rooms is None, "steps": steps, "moves": moves, "size": size})
    return sorted(out, key=lambda c: (c["f21"], c["size"]))[:MAX_TRIALS]


def _moved_with(ck: Check, lv: str, name: str, steps: list[tuple]) -> bool:
    at = lambda level, n: room_polygon(next(z for z in ck.s.rooms[level] if z["name"] == n))
    q = at(lv, name)
    return any(op.get("vertical") and at(x, op["room"]).intersection(q).area / at(x, op["room"]).union(q).area >= 0.9 for st, x, op in steps if x != lv and st == ck.s.stage)


def _spans(lines: list[tuple], what: str) -> list[tuple]:
    """One of each line that moves as a whole (a room's line runs through several rooms; an outline or vertical edge does not)."""
    out: list[tuple] = []
    for ln in sorted(lines, key=lambda t: (round(t[1], 4), t[2])):
        if what != "vertical" and out and abs(out[-1][1] - ln[1]) < 1e-3 and ln[2] <= out[-1][3] + 1e-6:
            out[-1] = (*out[-1][:3], max(out[-1][3], ln[3]), *out[-1][4:])
        else:
            out.append(ln)
    return out


def _op(ck: Check, lv: str, what: str, axis: str, ln: tuple, to: float, along) -> list[tuple]:
    """The order; on the outline or a vertical it is made in both sessions (F2.1, where it belongs, and the rooms on it)."""
    u = min(max((along[0] + along[1]) / 2, ln[2] + 1e-3), ln[3] - 1e-3) if what == "room" else (ln[2] + ln[3]) / 2
    at = [ln[1], u] if axis == "x" else [u, ln[1]]
    if what == "room":
        return [("rooms" if ck.rooms is not None else "outline", lv, {"op": "move_line", "at": at, "axis": axis, "to": to})]
    out = []
    for s in (ck.rooms, ck.outline):
        if s is None or lv not in s.levels:
            continue
        name = ln[4]
        if what == "vertical" and s is not ck.s:  # the same vertical under its name in F2.1
            q = room_polygon(next(z for z in ck.s.rooms[lv] if z["name"] == name))
            name = next((z["name"] for z in s.rooms[lv] if z["fixed"] and room_polygon(z).intersection(q).area / room_polygon(z).union(q).area >= 0.9), None)
            if name is None:
                continue
        out.append((s.stage, lv, {"op": "move_envelope_edge", "at": at, "axis": axis, "to": to} if what == "outline" else
                    {"op": "move_edge", "room": name, "at": at, "axis": axis, "to": to, "vertical": True}))
    return out


def improve(project, outline, rooms, data: dict, keep: dict, check: dict, eid: int, stop=lambda: False) -> dict:
    """{moves, f21, change, tried} of the first way that works on a copy: the pieces of the entry are gone, no piece becomes
    small, nothing new is to fix, no room changes more than MAX_CHANGE. `moves` empty: none does. None when stopped."""
    ck = Check(outline, rooms, data, keep)
    e = check["entries"][eid]
    flagged = lambda d: sum(could_be_better(f) for f in d["surfaces"])
    was = {"n": flagged(data), "small": data["small"], "fix": sum(x["group"] == "fix" for x in check["entries"]), "all": len(check["entries"])}
    real = lambda s: [(lv, z) for lv in s.levels for z in s.rooms[lv] if s.stage == "rooms" or z["fixed"] or s.base[lv] != lv]  # in F2.1 the plate is not a room
    area0 = {(s.stage, z["name"]): z["area"] for s in (rooms, outline) if s is not None for _, z in real(s)}
    tried = 0
    for cand in candidates(ck, e):
        if stop():
            return None
        tried += 1
        o, r = _trial(outline), _trial(rooms) if rooms is not None else None
        try:
            for stage, lv, op in cand["steps"]:
                (o if stage == "outline" else r).step(lv, [dict(op)], "trial")
        except (ValueError, KeyError):
            continue
        change: dict[str, float] = {}
        if e["kind"] != "narrow":
            for s in (r, o) if r is not None else (o,):
                for lv, z in real(s):
                    a = area0.get((s.stage, z["name"]))
                    if a and abs(z["area"] - a) / a > 5e-3 and (s is (r or o) or not z["fixed"]):
                        change[lv if s.stage == "outline" and not z["fixed"] else z["name"]] = round(z["area"] / a - 1, 3)
            if any(abs(v) > MAX_CHANGE for v in change.values()):
                continue
        k2: dict = {}
        d2 = preview3d.build(project, o, r, k2)
        if d2["small"] > was["small"] or flagged(d2) > was["n"] - (1 if e["n"] else 0):
            continue
        c2 = find(o, r, d2, k2, ck.ack)
        if sum(x["group"] == "fix" for x in c2["entries"]) > was["fix"] - (e["group"] == "fix") or len(c2["entries"]) >= was["all"] or _still(e, c2):
            continue
        return {"moves": cand["moves"], "f21": cand["f21"], "change": dict(sorted(change.items(), key=lambda kv: -abs(kv[1]))[:4]), "tried": tried}
    return {"moves": [], "f21": e["f21"], "change": {}, "tried": tried}


def _still(e: dict, check: dict) -> bool:
    """The cause is still in another check: its lines, or its rooms."""
    for x in check["entries"]:
        if not set(x["st"]) & set(e["st"]):
            continue
        for p in e["pairs"]:
            if any(q["axis"] == p["axis"] and all(abs(a - b) <= SAME_LINE for a, b in zip(p["c"], q["c"], strict=True)) and _same_place(p, q) for q in x["pairs"]):
                return True
        if e["kind"] == "narrow" and x["kind"] == "narrow" and set(x["rooms"]) & set(e["rooms"]):
            return True
    return False

