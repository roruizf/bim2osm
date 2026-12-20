"""Rooms editor (option A): a local server where the modeller edits stage-B rooms in plan and every
edit is computed by the engine itself (`rooms.apply_ops`), so what is seen is what compiles.

A session starts from each level's automatic proposal and records every edit as a step (one or more
`rooms_ops` orders + why + time + clicks) in `work/B/board/session.json`. The current rooms are the
replay of the steps, in the order they were made (a level may copy from or align to another level's
*current* rooms). Undo/redo replay the history. Nothing outside `work/B/board/` and
`method/feedback/` is written; project.json and the approved DXFs are never touched.
"""

from __future__ import annotations

import copy
import itertools
import json
import math
import re
import time
import uuid
from datetime import datetime
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib import resources
from pathlib import Path

from shapely.geometry import LineString, Polygon

from bim2osm import atomic
from bim2osm.i18n import editor_texts
from bim2osm.layout import Layout, feedback_name, from_programme, plans_of, schema_of, work_dir
from bim2osm.rooms import apply_ops, move_envelope_edge, normalize_voids, room_polygon
from bim2osm.ui_style import css

OUTLINE, ABOVE, BELOW, PLATE = "@outline", "above", "below", "plate"  # names in an observation, the same in every language
ENVELOPE_OPS = ("move_envelope_edge", "move_envelope_corner")
PLATE_OP = "move_plate_edge"  # F2.2: an edge of a volume apart (an attached car park) to the line of the rooms
PLATE_MOVE = 0.35  # m from its outline of F2.1 at most: it aligns; a larger change belongs to F2.1
OUTLINE_OPS = ("copy_envelope", "align_envelope", "envelope_notch")  # change the outline, rooms refitted
VERTICAL_OPS = ("add_vertical", "remove_vertical")  # F2.1: the vertical stack itself
RING_OPS = ("move_vertex", "delete_vertex", "insert_vertex", "move_segment")  # F2.1: free edits of the outline
# or of a vertical element (any angle): {target: "envelope" | <vertical room>, at, to | d, only_here}

PORT = 8765


def _round(pts) -> list[list[float]]:
    return [[round(x, 4), round(y, 4)] for x, y in pts]


def _rec(z: dict, level: str) -> dict:
    name = z["name"] if z["name"].startswith(f"{level}_") else f"{level}_{z['name']}"
    out = {"name": name, "polygon": _round(z["polygon"]), "area": round(room_polygon(z).area, 2),
           "fixed": bool(z.get("fixed"))}
    if z.get("holes"):
        out["holes"] = [_round(h) for h in z["holes"]]
    if z.get("source"):
        out["source"] = z["source"]
    if z.get("absorbed"):  # leftover strips the proposal gave this room (shown in the review until moved)
        out["absorbed"] = z["absorbed"]
    if z.get("outdoor"):
        out["outdoor"] = True
    elif z.get("void"):
        out["void"] = True
    return out


def _plan_strokes(project, level: str, base: str | None = None) -> list:
    """The wall strokes of the PDF view of one storey near its outline (model frame); [] when the outline is rotated
    (edges are only axis-parallel in an unrotated frame)."""
    import pymupdf
    from shapely import affinity

    from bim2osm.pdfplan import PT, _segments
    from bim2osm.schema import principal_angle

    cfg = project.cfg
    zcfg = {"widths": [0.51], **{k: v for k, v in cfg.get("rooms", {}).items() if k != "by_level"},
            **cfg.get("rooms", {}).get("by_level", {}).get(base or level, {})}
    A = json.loads((plans_of(project.work) / "levels.json").read_text())[base or level]
    env = Polygon(json.loads((schema_of(project.work) / "levels.json").read_text())["envelopes"][level])
    if abs(principal_angle(env)) > 0.5:
        return []
    view = cfg["views"][base or level]
    k = PT * float(view["scale"])
    dx, dy = A["frame_shift"][:2]
    page = pymupdf.open(project.root / cfg["pdf"])[int(view.get("page", cfg.get("page", 0)))]
    segs = [affinity.translate(affinity.scale(s, k, k, origin=(0, 0)), dx, dy)
            for s in _segments(page, view["bbox_pt"], zcfg["widths"])]
    return [s for s in segs if s.intersects(env.buffer(0.5))]


def wall_axes_of(project, level: str, min_weight: float = 0.5, base: str | None = None) -> dict[str, list[float]]:
    """Axes of the walls drawn in the PDF view (snap targets "snapped to the plan"), model frame."""
    from bim2osm.rooms import wall_axes

    segs = _plan_strokes(project, level, base)
    if not segs:
        return {"x": [], "y": []}
    vx, hy = wall_axes(segs, 0.0)
    return {"x": sorted(round(c, 3) for c, w in vx.items() if w >= min_weight),
            "y": sorted(round(c, 3) for c, w in hy.items() if w >= min_weight)}


def wall_pairs(segments, max_gap: float = 0.5, min_overlap: float = 0.3) -> list[dict]:
    """The walls drawn as two parallel strokes `max_gap` apart at most (the pairing of `rooms.wall_axes`), each with
    its two faces: {"axis": "x" (a wall along y, faces at x = const) | "y", "faces": [low, high], "c": axis (midline),
    "span": [from, to] (the length both strokes overlap)}."""
    hs, vs = [], []
    for seg in segments:
        for (ax, ay), (bx, by) in itertools.pairwise(seg.coords):
            if abs(ay - by) < 1e-3 and abs(bx - ax) > 1e-3:
                hs.append((ay, min(ax, bx), max(ax, bx)))
            elif abs(ax - bx) < 1e-3 and abs(by - ay) > 1e-3:
                vs.append((ax, min(ay, by), max(ay, by)))
    out = []
    for axis, lines in (("x", vs), ("y", hs)):
        for c, a0, a1 in lines:  # each stroke with its nearest overlapping parallel stroke beyond
            best = None
            for d, b0, b1 in lines:
                gap, ov = d - c, min(a1, b1) - max(a0, b0)
                if 0.03 < gap <= max_gap and ov >= min_overlap and (best is None or gap < best[0]):
                    best = (gap, d, max(a0, b0), min(a1, b1))
            if best is not None:
                out.append({"axis": axis, "faces": [round(c, 3), round(best[1], 3)], "c": round(c + best[0] / 2, 3),
                            "span": [round(best[2], 3), round(best[3], 3)]})
    return out


def wall_faces_of(project, level: str, base: str | None = None) -> dict:
    """The walls of the PDF view of one storey with their faces as well as their axes: {"x", "y"} as `wall_axes_of`,
    "walls": `wall_pairs` (model frame); no walls when the outline is rotated."""
    from bim2osm.rooms import wall_axes

    segs = _plan_strokes(project, level, base)
    if not segs:
        return {"x": [], "y": [], "walls": []}
    vx, hy = wall_axes(segs, 0.0)
    return {"x": sorted(round(c, 3) for c, w in vx.items() if w >= 0.5),
            "y": sorted(round(c, 3) for c, w in hy.items() if w >= 0.5), "walls": wall_pairs(segs)}


class StaleCheck(ValueError):
    """An approval with the review of a state that is no longer there."""


def reviewed(session, level: str, tries: int = 3) -> dict:
    """The pre-check of a storey with the token of the state it was computed on: the token before and after the check
    must be the same (a file rewritten meanwhile); tried again, at most `tries` times. If it never holds, the token of
    before: an approval with it is refused and the page reviews again."""
    for _ in range(tries):
        token = session.check_token()
        items = session.check(level)
        if session.check_token() == token:
            break
    return {"items": items, "token": token}


class BrokenSession(RuntimeError):
    """A session file that cannot be read (cut while it was being written). It is never overwritten; `backup`: the latest
    readable copy ({path, steps, saved}), None when there is none."""

    def __init__(self, path: Path, why: str):
        self.path, self.backup = Path(path), latest_backup(Path(path))
        where = (f"the latest readable backup is {self.backup['path']} ({self.backup['steps']} steps, {self.backup['saved']})"
                 if self.backup else "no readable backup was found")
        super().__init__(f"{path} cannot be read ({why}); it is left as it is. {where[0].upper()}{where[1:]}")


def _session_data(path: Path) -> dict:
    s = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(s, dict) or not isinstance(s.get("start"), dict) or not isinstance(s.get("steps"), list):
        raise ValueError("not a session")  # noqa: TRY004 (a file that is not one, not a wrong argument)
    return s


def read_session(path: Path) -> dict:
    try:
        return _session_data(path)
    except (ValueError, OSError) as e:
        raise BrokenSession(path, f"{type(e).__name__}: {e}") from e


def latest_backup(path: Path) -> dict | None:
    """The last saved readable copy of a session: its backups, and the copies made before closing F2.1 or going back."""
    found = [f for f in (path.parent / "backups").glob("*.json") if f.is_file()]
    for snap in (path.parent.parent / "board-outline" / "backups").glob("*/snapshot.json"):
        try:
            found += [snap.parent / name for rel, name in json.loads(snap.read_text())["single"].items()
                      if rel.endswith(f"{path.parent.name}/{path.name}")]
        except (ValueError, OSError, KeyError):
            continue
    for f in sorted((f for f in found if f.exists()), key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            return {"path": str(f), "steps": len(_session_data(f)["steps"]),
                    "saved": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds", sep=" ")}
        except (ValueError, OSError):
            continue
    return None


def set_aside(path: Path) -> Path:
    """The broken file kept as `session.broken-<time>.json`."""
    import os

    out = path.with_name(f"session.broken-{datetime.now():%Y%m%d-%H%M%S}.json")
    os.replace(path, out)
    return out


def stage_levels(project, stage: str) -> tuple[list[str], dict[str, str]]:
    """The storeys (tabs) of a stage, bottom to top, and the storey each one belongs to: in F2.1 a plate with its own
    outline (an attached car park) is a tab after its storey."""
    out = schema_of(project.work)
    need = "{}-rooms.json" if stage == "rooms" else "{}.dxf"
    levels = [lv for lv in project.cfg.get("views", {}) if (out / need.format(lv)).exists()]
    base = {lv: lv for lv in levels}
    if stage == "outline":
        for key, pl in json.loads((out / "levels.json").read_text()).get("plates", {}).items():
            if pl["level"] in levels and (out / f"{key}.dxf").exists():
                levels.insert(levels.index(pl["level"]) + 1, key)
                base[key] = pl["level"]
    return levels, base


class Session:
    def __init__(self, project, reset: bool = False, board_dir: Path | None = None, stage: str = "rooms"):
        """stage "rooms" (F2.2): each storey starts from its automatic room proposal (<level>-rooms.json).
        stage "outline" (F2.1): each storey starts from its automatic outline B and vertical elements
        (<level>.dxf of `bim2osm schema`): the verticals as fixed rooms, the rest of the plate as one room;
        only the outline and the verticals are meant to be edited, the result is the frozen outline."""
        if stage not in ("rooms", "outline"):
            raise ValueError(f"unknown editor stage {stage!r}")
        self.project = project
        self.stage = stage
        self.t, self.en = editor_texts(project.cfg), editor_texts({})  # the language of the project; English
        self.out = schema_of(project.work)
        self.dir = board_dir or self.out / ("board" if stage == "rooms" else "board-outline")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "session.json"
        b_levels = json.loads((self.out / "levels.json").read_text())
        self.envs0 = b_levels["envelopes"]
        self.plates0 = b_levels.get("plates", {})  # {<level>-<plate>: {level, name, height}}: own plates (schema `own`)
        self.levels, self.base = stage_levels(project, stage)
        real = [lv for lv in self.levels if self.base[lv] == lv]
        self.neigh = {lv: {"below": real[i - 1] if i else None, "above": real[i + 1] if i + 1 < len(real) else None}
                      for i, lv in enumerate(real)}
        for key in self.levels:
            if self.base[key] != key:  # a plate
                self.neigh[key] = {"below": None, "above": self.neigh[self.base[key]]["above"]}
        if self.path.exists() and not reset:
            s = read_session(self.path)
        else:
            if self.path.exists():  # --reset over a file that cannot be read: kept apart, never overwritten
                try:
                    read_session(self.path)
                except BrokenSession:
                    set_aside(self.path)
            start = {}
            prog = programme_verticals(project) if stage == "outline" else {}
            snapped, snap_rec = (self._snap(prog) if prog and project.cfg.get("vertical_snap", True) is not False
                                 else ({}, None))
            for lv in self.levels:
                if stage == "outline":
                    start[lv] = outline_start(self.out / f"{lv}.dxf", self.envs0[lv], lv, prog.get(self.base[lv]),
                                              **snapped.get(lv, {}))
                    continue
                r = json.loads((self.out / f"{lv}-rooms.json").read_text())
                start[lv] = [_rec(z, lv) for z in r.get("rooms_auto", r["rooms"])]
            s = {"created": datetime.now().isoformat(timespec="seconds"), "uid": uuid.uuid4().hex, "start": start, "steps": [],
                 "redo": [], "approved": {}, "stage": stage, **({"vertical_snap": snap_rec} if snap_rec else {})}
            from bim2osm import room_names

            (self.dir / room_names.FILE).unlink(missing_ok=True)  # the names of an integration of the session before
        s.setdefault("start_envelopes", {lv: _round(self.envs0[lv]) for lv in self.levels})
        if stage == "rooms" and self.plates0:
            s.setdefault("start_plates", {k: _round(self.envs0[k]) for k in self.plates0 if k in self.envs0})
        self.s = s
        self.frames = {}
        from bim2osm.pdfplan import PT
        for lv in self.levels:
            A = json.loads((plans_of(project.work) / "levels.json").read_text())[self.base[lv]]
            view = project.cfg["views"][self.base[lv]]
            self.frames[lv] = {"k": PT * float(view["scale"]), "dx": A["frame_shift"][0],
                               "dy": A["frame_shift"][1], "bbox": view["bbox_pt"]}
        self._axes: dict[str, dict] = {}
        self.defer = lambda: False  # True while another process prepares axes and backdrops (board_stages.Board)
        self._png: dict[str, bytes] = {}
        self._strips: tuple | None = None
        self._extras: dict[str, tuple] = {}
        self.replay()
        self.save()

    def _snap(self, prog: dict) -> tuple[dict, dict]:
        """Phase D, D2: a new F2.1 session starts with its verticals snapped to the outline and the wall axes of
        plans.pdf (`snap_start`); writes verticals-snap.png (before | after) and says it in one line. Returns
        ({level: outline_start arguments}, the record kept in the session)."""
        raw, walls, unread = {}, {}, []
        for lv in self.levels:
            raw[lv] = outline_verticals(self.out / f"{lv}.dxf", self.envs0[lv], prog.get(self.base[lv]))
            if not raw[lv]:
                continue
            try:
                walls[lv] = wall_faces_of(self.project, lv, base=self.base[lv])["walls"]
            except Exception as e:  # noqa: BLE001 (no readable plan, e.g. a page out of range: only the outline rule)
                walls[lv] = []
                unread.append(f"{lv} ({type(e).__name__})")
                print(f"board: WARNING the walls of {lv} cannot be read from the plan ({type(e).__name__}: {e}); its "
                      "verticals snap to the outline only", flush=True)
        snapped, report = snap_start(self.levels, self.envs0, raw, walls)
        image = snap_image(self.levels, self.envs0, raw, snapped, self.dir / "verticals-snap.png")
        if image is None:
            (self.dir / "verticals-snap.png").unlink(missing_ok=True)
        n_out = sum(r["moved"]["outline"] for rs in report.values() for r in rs)
        n_ax = sum(r["moved"]["axis"] for rs in report.values() for r in rs)
        n_st = sum(r["moved"]["stack"] for rs in report.values() for r in rs)
        moved = [lv for lv, rs in report.items() if any(sum(r["moved"].values()) for r in rs)]
        left = [f"{lv} {r['label'] or 'schema'}" for lv, rs in report.items() for r in rs if r["note"].startswith("not snapped")]
        line = (f"phase 3 start: verticals snapped (vertical_snap): {n_out} edges to the outline, {n_ax} to wall axes"
                + (f", {n_st} to their stack's value" if n_st else "") + f" on {len(moved)} of {len(self.levels)} storeys" + (f"; image {image}" if image else "")
                + (f"; left as they are: {', '.join(left)}" if left else "")
                + (f"; plan not read in {', '.join(unread)}" if unread else ""))
        print(f"board: {line}", flush=True)
        rec = {"line": line, "image": image.name if image else None,
               "levels": {lv: [{"label": r["label"], "note": r["note"]} for r in rs if r["note"]]
                          for lv, rs in report.items() if any(r["note"] for r in rs)}}
        return {lv: v for lv, v in snapped.items() if raw.get(lv)}, rec

    # -- state
    def replay(self) -> None:
        self.rooms = {lv: [dict(z) for z in recs] for lv, recs in self.s["start"].items()}
        self.envs = {lv: [list(p) for p in ring] for lv, ring in self.s["start_envelopes"].items()}
        self.plates = {k: [list(p) for p in ring] for k, ring in (self.s.get("start_plates") or {}).items()}  # volumes apart (F2.2)
        done = self.s.get("done") or {}  # first steps already in the stored rooms (a storey kept when F2.1 was closed again)
        self.rooms |= {lv: [dict(z) for z in recs] for lv, recs in done.get("rooms", {}).items()}
        self.envs |= {lv: [list(p) for p in ring] for lv, ring in done.get("envs", {}).items()}
        for st in self.s["steps"]:  # steps made before the storeys of a vertical edit were recorded: from its log
            for op in st["ops"]:
                if op["op"] in RING_OPS and op.get("target", "envelope") != "envelope" and "_levels" not in op:
                    op["_levels"] = [ln.split(":", 1)[0] for ln in st.get("log", [])
                                     if f": {op['op']} " in ln and "not changed" not in ln]
        for st in self.s["steps"][:done.get("steps", 0)]:  # the stored rooms do not carry the volumes apart: their moves stand alone
            self._apply(st["level"], [op for op in st["ops"] if op["op"] == PLATE_OP])
        for st in self.s["steps"][done.get("steps", 0):]:
            self._apply(st["level"], st["ops"])
            for link in st.get("links", []):  # the same move on the rest of a vertical stack
                self._apply(link["level"], link["ops"])

    def _stack_links(self, level: str, ops: list[dict], before: list[dict]) -> tuple[list[dict], list[str]]:
        """A vertical element (fixed room) whose edge moved: the fixed rooms of the other levels that
        stack with it (IoU >= 0.9 before the move) get the same edge (the parallel edge within 0.3 m)
        moved to the same coordinate, so the stack keeps one polygon. Approved levels are left
        alone and reported."""
        from shapely.geometry import Point

        from bim2osm.rooms import edge_at

        links, notes = [], []
        for op in ops:
            if op["op"] not in ("move_edge", "move_corner") or not op.get("vertical") or op.get("only_here"):
                continue  # only_here: the modeller moves this storey's piece of the stack alone (recorded as such)
            name = op["room"] if op["room"].startswith(f"{level}_") else f"{level}_{op['room']}"
            src = next((z for z in before if z["name"] == name), None)
            if src is None:
                continue
            P = room_polygon(src)
            for lv in self.levels:
                if lv == level:
                    continue
                for z in self.rooms[lv]:
                    if not z["fixed"]:
                        continue
                    Q = room_polygon(z)
                    if P.intersection(Q).area / max(P.union(Q).area, 1e-9) < 0.9:
                        continue
                    if self.s["approved"].get(lv):
                        notes.append(f"{lv} is approved: {z['name'].split('_', 1)[1]} not moved with the stack")
                        continue
                    if op["op"] == "move_edge":
                        c = op["at"][1] if op["axis"] == "y" else op["at"][0]
                        cands = []
                        for ring in [Q.exterior, *Q.interiors]:
                            for a, b in itertools.pairwise(ring.coords):
                                e = edge_at(Q, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), op["axis"])
                                if e and abs(e[0] - c) <= 0.3:
                                    cands.append((abs(e[0] - c), ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)))
                        if not cands:
                            continue
                        at = [round(v, 4) for v in min(cands)[1]]
                        links.append({"level": lv, "ops": [{**op, "room": z["name"], "at": at}]})
                    else:
                        v = min(Q.exterior.coords[:-1], key=lambda q: Point(q).distance(Point(op["at"])))
                        if Point(v).distance(Point(op["at"])) <= 0.3:
                            links.append({"level": lv, "ops": [{**op, "room": z["name"], "at": [round(v[0], 4), round(v[1], 4)]}]})
        return links, notes

    def _others(self, level: str) -> dict[str, dict[str, Polygon]]:
        return {lv: {z["name"]: room_polygon(z) for z in recs} for lv, recs in self.rooms.items() if lv != level}

    def _apply(self, level: str, ops: list[dict]) -> list[str]:
        log = []
        for op in ops:  # envelope orders change the level's outline; the rest go to the engine as they are
            if op["op"] in ENVELOPE_OPS:
                log.append(self._envelope(level, op))
                continue
            if op["op"] == PLATE_OP:
                log.append(self._plate_op(level, op))
                continue
            if op["op"] in OUTLINE_OPS:
                log.append(self._outline_op(level, op))
                continue
            if op["op"] in VERTICAL_OPS:
                log += self._vertical_op(level, op)
                continue
            if op["op"] in RING_OPS:
                log += self._ring_op(level, op)
                continue
            src = self.rooms[level]
            if self.stage == "outline":  # F2.1: the plate is filler, not a room; it may end in pieces
                src = [{**z, "void": True} if not z["fixed"] and not z.get("outdoor") else z for z in src]
            recs, lg = apply_ops(self.project, level, Polygon(self.envs[level]), src, [op],
                                 others=self._others(level), renumber=False)
            if self.stage == "outline":
                recs = [{**z, "void": False, "source": "plate (phase 3)"} if z.get("void") else z for z in recs]
                plates = sorted((z for z in recs if not z["fixed"] and not z.get("outdoor")), key=lambda z: -room_polygon(z).area)
                for k, z in enumerate(plates, 1):  # plate pieces are R01, R02...: never a name that reads like a vertical (V1)
                    z["name"] = f"{level}_R{k:02d}"
            self.rooms[level] = [_rec(z, level) for z in recs]
            log += [line for line in lg if "left as unassigned" not in line]
        return log

    def _plate_op(self, level: str, op: dict) -> str:
        """move_plate_edge {plate, at, axis, to}: one edge of a volume apart of this storey, so its line and the line of the
        rooms are the same one. No room changes. Refused: over the storey, off the wall they share, or more than
        `PLATE_MOVE` from the outline closed in F2.1."""
        from bim2osm.rooms import edge_at

        key, axis, to = op["plate"], op["axis"], round(float(op["to"]), 4)
        if key not in self.plates or self.plates0[key]["level"] != level:
            raise ValueError(self.t("e.noplate", plate=key, level=level))
        old, storey = Polygon(self.plates[key]), Polygon(self.envs[level])
        e = edge_at(old, op["at"], axis)
        if e is None:
            raise ValueError(self.t("e.plateedge", plate=key))
        c, lo, hi = e
        i = 1 if axis == "y" else 0
        ring = [list(p) for p in self.plates[key]]
        for p in ring:
            if abs(p[i] - c) < 1e-6 and lo - 1e-6 <= p[1 - i] <= hi + 1e-6:
                p[i] = to
        new = Polygon(ring)
        wall = LineString([(lo, c), (hi, c)] if axis == "y" else [(c, lo), (c, hi)])
        if not new.is_valid or new.area < 1 or new.intersection(storey).area > 1e-3 or wall.intersection(storey.boundary).length > 1e-3:
            raise ValueError(self.t("e.platewall", plate=key, level=level))
        if new.hausdorff_distance(Polygon(self.s["start_plates"][key])) > PLATE_MOVE * 2 ** 0.5 + 1e-6 or abs(
                to - min((p[i] for p in self.s["start_plates"][key]), key=lambda v: abs(v - to))) > PLATE_MOVE + 1e-6:
            raise ValueError(self.t("e.platefar", plate=key, cm=f"{PLATE_MOVE * 100:.0f}"))
        self.plates[key] = _round(ring)
        return f"{PLATE_OP} {key} -> {op['to']}: {new.area:.2f} m2"

    def _outline_op(self, level: str, op: dict) -> str:
        """copy_envelope {from}: this storey takes another storey's outline (same footprint, D19 family);
        align_envelope {to, tol}: every edge within `tol` (default 0.5 m) of a parallel edge of `to` moves
        onto it; envelope_notch {axis, c, lo, hi, to}: the stretch [lo, hi] of the outline edge at `c`
        moves to `to` (a jog: outwards adds, inwards removes). Rooms are refitted to the new outline."""
        from bim2osm.schema import _clean, snap_edges

        env = Polygon(self.envs[level])
        if op["op"] == "copy_envelope":
            new = Polygon(self.envs[op["from"]])
            what = f"outline copied from {op['from']}"
        elif op["op"] == "align_envelope":
            new, moved = snap_edges(env, Polygon(self.envs[op["to"]]), float(op.get("tol", 0.5)), max_change=1.0)
            if not moved:
                raise ValueError(self.t("e.noalign", level=level, tol=f"{float(op.get('tol', 0.5)):.2f}", to=op["to"]))
            what = f"{moved} outline edge(s) aligned to {op['to']}"
        else:
            from shapely.geometry import box

            c, lo, hi, to = float(op["c"]), min(op["lo"], op["hi"]), max(op["lo"], op["hi"]), float(op["to"])
            band = box(lo, min(c, to), hi, max(c, to)) if op["axis"] == "y" else box(min(c, to), lo, max(c, to), hi)
            probe = band.centroid
            new = env.difference(band) if env.contains(probe) else env.union(band)
            what = f"jog {op['axis']} = {c} -> {to} over {hi - lo:.2f} m"
        new = new.buffer(0)
        if new.geom_type != "Polygon" or new.area < 1:
            raise ValueError(self.t("e.notone"))
        new = _clean(Polygon([(round(x, 4), round(y, 4)) for x, y in new.exterior.coords]))
        self._refit(level, new)
        return f"{op['op']} {level}: {what}; outline {env.area:.2f} -> {new.area:.2f} m2"

    def _refit(self, level: str, env: Polygon) -> None:
        """Rooms after the outline changed: clipped to it; new area inside goes to the plate (F2.1) or stays
        unassigned (F2.2) so the modeller decides."""
        from shapely.ops import unary_union

        recs = []
        for z in self.rooms[level]:
            q = room_polygon(z).intersection(env).buffer(0)
            pieces = [g for g in getattr(q, "geoms", [q]) if g.geom_type == "Polygon" and g.area > 1e-4]
            if not pieces:
                continue
            q = max(pieces, key=lambda g: g.area)
            recs.append({**z, "polygon": list(q.exterior.coords)[:-1], "holes": [list(h.coords)[:-1] for h in q.interiors]})
        gap = env.difference(unary_union([room_polygon(z) for z in recs])) if recs else env
        for g in [g for g in getattr(gap, "geoms", [gap]) if g.geom_type == "Polygon" and g.area > 1e-3]:
            plates = [z for z in recs if not z["fixed"] and not z.get("void") and not z.get("outdoor")]
            host = max(plates, key=lambda z: room_polygon(z).boundary.intersection(g.boundary).length, default=None)
            if self.stage == "outline" and host is not None and room_polygon(host).boundary.intersection(g.boundary).length > 1e-6:
                u = room_polygon(host).union(g).buffer(0)
                host["polygon"], host["holes"] = list(u.exterior.coords)[:-1], [list(h.coords)[:-1] for h in u.interiors]
            else:
                i = 1
                while any(z["name"] == f"{level}_U{i:02d}" for z in recs):
                    i += 1
                recs.append({"name": f"{level}_U{i:02d}", "polygon": list(g.exterior.coords)[:-1], "fixed": False,
                             "void": True, "source": "unassigned (outline change)"})
        self.envs[level] = _round(list(env.exterior.coords)[:-1])
        self.rooms[level] = [_rec(z, level) for z in recs]

    def _ring_op(self, level: str, op: dict) -> list[str]:
        """Free edits of a ring, at any angle (2026-11-19: the outline and the stair of a real IFC had slanted
        edges and wrong shapes the orthogonal drags could not fix):
        move_vertex {at, to}; delete_vertex {at}; insert_vertex {at} (a point on an edge); move_segment {a, b, d}
        (the edge a-b moved by d = [dx, dy]). target "envelope" edits the outline (rooms refitted); a vertical
        element edits its whole stack (IoU >= 0.9, the same vertex) unless only_here; what it frees goes back to
        the plate, what it covers is carved from it."""
        def edit(ring: list) -> list:
            pts = [list(map(float, q)) for q in ring]
            near = lambda q, t=1e-3: next((i for i, p in enumerate(pts) if math.hypot(p[0] - q[0], p[1] - q[1]) <= t), None)
            if op["op"] == "insert_vertex":
                from shapely.geometry import LineString, Point

                q = Point(op["at"])
                best = min(range(len(pts)), key=lambda i: LineString([pts[i], pts[(i + 1) % len(pts)]]).distance(q))
                if LineString([pts[best], pts[(best + 1) % len(pts)]]).distance(q) > 0.05:
                    raise ValueError(self.t("e.offedge"))
                if near(op["at"], 0.01) is not None:
                    raise ValueError(self.t("e.hasvertex"))
                pts.insert(best + 1, [float(op["at"][0]), float(op["at"][1])])
                return pts
            if op["op"] == "move_segment":
                i, j = near(op["a"]), near(op["b"])
                if i is None or j is None:
                    raise ValueError(self.t("e.noedge"))
                dx, dy = map(float, op["d"])
                for k in (i, j):
                    pts[k] = [pts[k][0] + dx, pts[k][1] + dy]
                return pts
            i = near(op["at"])
            if i is None:
                raise ValueError(self.t("e.novertex"))
            if op["op"] == "delete_vertex":
                if len(pts) <= 3:
                    raise ValueError(self.t("e.min3"))
                del pts[i]
            else:
                pts[i] = [float(op["to"][0]), float(op["to"][1])]
            return pts

        def valid(ring: list, what: str) -> Polygon:
            P = Polygon([(round(x, 4), round(y, 4)) for x, y in ring])
            if not P.is_valid:  # a spike (a deleted vertex leaving a back-and-forth edge) is cleaned if the area holds
                Q = P.buffer(0)
                shoelace = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))) / 2
                if Q.geom_type == "Polygon" and abs(Q.area - shoelace) < 1e-3:
                    P = Q
            if P.is_valid and op["op"] != "insert_vertex":  # an inserted vertex is collinear on purpose
                P = P.simplify(0.0005)  # collinear vertices left by the edit
            if not P.is_valid or P.area < 0.25:
                raise ValueError(self.t("e.ring", what=what))
            return P

        if op.get("target", "envelope") == "envelope":
            env = Polygon(self.envs[level])
            new = valid(edit(list(env.exterior.coords)[:-1]), self.t("outline"))
            self._refit(level, new)
            return [f"{op['op']} {level} outline: {env.area:.2f} -> {new.area:.2f} m2"]
        name = op["target"] if op["target"].startswith(f"{level}_") else f"{level}_{op['target']}"
        src = next((z for z in self.rooms[level] if z["name"] == name and z["fixed"]), None)
        if src is None:
            raise ValueError(self.t("e.notvert", room=op["target"], level=level))
        P0 = room_polygon(src)
        recorded = op.get("_levels")  # replay: exactly the storeys the step changed when it was made
        if recorded is not None:
            levels = recorded
        else:
            levels = [level] if op.get("only_here") else [lv for lv in self.levels
                                                         if lv == level or not self.s["approved"].get(lv)]
        snapshot = {lv: (self.rooms[lv], self.envs[lv]) for lv in levels}
        log, changed = [], []
        try:
            for lv in levels:
                z = next((w for w in self.rooms[lv] if w["fixed"] and (w is src or room_polygon(w).intersection(P0).area
                          / max(room_polygon(w).union(P0).area, 1e-9) >= 0.9)), None)
                if z is None:
                    continue
                try:
                    newring = edit(list(room_polygon(z).exterior.coords)[:-1])
                except ValueError:
                    if lv == level:
                        raise
                    log.append(f"{lv}: {z['name'].split('_', 1)[1]} has no such vertex; not changed")
                    continue
                env = Polygon(self.envs[lv])
                Q = valid(newring, z["name"].split("_", 1)[1]).intersection(env).buffer(0)
                if Q.geom_type != "Polygon":
                    raise ValueError(self.t("e.vertsplit", level=lv))
                recs = []
                for w in self.rooms[lv]:
                    if w is z:
                        recs.append({**w, "polygon": list(Q.exterior.coords)[:-1], "holes": [],
                                     "source": "vertical (edited in phase 3)"})
                        continue
                    q = room_polygon(w).difference(Q).buffer(0)
                    for k, g in enumerate(sorted([g for g in getattr(q, "geoms", [q]) if g.area > 1e-3], key=lambda g: -g.area)):
                        recs.append({**w, "name": w["name"] if k == 0 else f"{w['name']}{chr(98 + k - 1)}",
                                     "polygon": list(g.exterior.coords)[:-1], "holes": [list(h.coords)[:-1] for h in g.interiors]})
                self.rooms[lv] = [_rec(w, lv) for w in recs]
                self._refit(lv, env)  # what the vertical freed goes back to the plate
                changed.append(lv)
                log.append(f"{lv}: {op['op']} {z['name'].split('_', 1)[1]} ({room_polygon(z).area:.2f} -> {Q.area:.2f} m2)")
        except Exception:
            for lv, (r, e) in snapshot.items():
                self.rooms[lv], self.envs[lv] = r, e
            raise
        op["_levels"] = changed  # recorded with the step: the replay never depends on later approvals
        return log

    def _vertical_op(self, level: str, op: dict) -> list[str]:
        """add_vertical {rect: [x0, y0, x1, y1] | polygon, levels}: a new vertical element (fixed room) on each listed
        storey, carved out of whatever it covers there (a lift shaft inside its staircase, a shaft in the plate); with
        `inside`, only out of one vertical element that holds it and stays one piece (a lift split from its stair);
        remove_vertical {room, levels}: the vertical element and the ones stacked with it on the listed storeys
        go back to the plate."""
        from shapely.geometry import box
        from shapely.ops import unary_union

        log = []
        levels = op.get("levels") or [level]
        if op["op"] == "add_vertical":
            if op.get("polygon"):
                R = Polygon([(round(x, 4), round(y, 4)) for x, y in op["polygon"]])
                if not R.is_valid:
                    raise ValueError(self.t("e.vertring"))
            else:
                x0, y0, x1, y1 = op["rect"]
                R = box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            if R.area < 0.25:
                raise ValueError(self.t("e.vertsmall"))
            for lv in levels:
                if lv not in self.envs:
                    raise ValueError(self.t("e.nolevel", level=lv))
                env = Polygon(self.envs[lv])
                if not env.buffer(1e-3).contains(R):
                    raise ValueError(self.t("e.outside", level=lv))
                if op.get("inside"):
                    host = next((z for z in self.rooms[lv] if z["fixed"] and R.difference(room_polygon(z)).area < 1e-6), None)
                    rest = room_polygon(host).difference(R).buffer(0) if host else None
                    if rest is None or rest.area < 0.25:
                        raise ValueError(self.t("e.nohost", level=lv))
                    if rest.geom_type != "Polygon":
                        raise ValueError(self.t("e.twostairs", level=lv))
                recs = []
                for z in self.rooms[lv]:
                    q = room_polygon(z).difference(R).buffer(0)
                    for k, g in enumerate(sorted([g for g in getattr(q, "geoms", [q]) if g.area > 1e-3], key=lambda g: -g.area)):
                        recs.append({**z, "name": z["name"] if k == 0 else f"{z['name']}{chr(98 + k - 1)}",
                                     "polygon": list(g.exterior.coords)[:-1], "holes": [list(h.coords)[:-1] for h in g.interiors]})
                i = 1
                while any(z["name"] == f"{lv}_V{i}" for z in recs):
                    i += 1
                recs.append({"name": f"{lv}_V{i}", "polygon": list(R.exterior.coords)[:-1], "fixed": True,
                             "source": "vertical (drawn in phase 3)"})
                self.rooms[lv] = [_rec(z, lv) for z in recs]
                log.append(f"{lv}: vertical V{i} added ({R.area:.2f} m2)")
            return log
        name = op["room"] if op["room"].startswith(f"{level}_") else f"{level}_{op['room']}"
        src = next((z for z in self.rooms[level] if z["name"] == name and z["fixed"]), None)
        if src is None:
            raise ValueError(self.t("e.notvert", room=op["room"], level=level))
        P = room_polygon(src)
        for lv in levels:
            hit = [z for z in self.rooms[lv] if z["fixed"]
                   and room_polygon(z).intersection(P).area / max(room_polygon(z).union(P).area, 1e-9) >= 0.9]
            for z in hit:
                q = room_polygon(z)
                rest = [w for w in self.rooms[lv] if w is not z]
                plates = [w for w in rest if not w["fixed"] and not w.get("void") and not w.get("outdoor")]
                host = max(plates, key=lambda w: room_polygon(w).boundary.intersection(q.boundary).length, default=None)
                touching = host is not None and room_polygon(host).boundary.intersection(q.boundary).length > 1e-6
                if not touching:  # inside another vertical (a lift in its stair): the surrounding one takes it
                    host = max([w for w in rest if w["fixed"]], key=lambda w: room_polygon(w).boundary.intersection(q.boundary).length, default=None)
                if host is None:
                    raise ValueError(self.t("e.nobody", level=lv, room=self.names().get(z["name"], z["name"].split("_", 1)[1])))
                u = unary_union([room_polygon(host), q]).buffer(0)
                host["polygon"], host["holes"] = list(u.exterior.coords)[:-1], [list(h.coords)[:-1] for h in u.interiors]
                self.rooms[lv] = [_rec(w, lv) for w in rest]
                log.append(f"{lv}: vertical {z['name'].split('_', 1)[1]} removed (back to {host['name'].split('_', 1)[1]})")
        if not log:
            raise ValueError(self.t("e.nothing"))
        return log

    def _envelope(self, level: str, op: dict) -> str:
        recs = {z["name"]: z for z in self.rooms[level]}
        rooms = {n: room_polygon(z) for n, z in recs.items()}
        fixed = {n for n, z in recs.items() if z["fixed"]}
        voids = {n for n, z in recs.items() if z.get("void") or z.get("outdoor")}
        outdoor = {n for n, z in recs.items() if z.get("outdoor")}
        env = Polygon(self.envs[level])
        if op["op"] == "move_envelope_edge":
            env, touched = move_envelope_edge(env, rooms, fixed, op["at"], op["axis"], float(op["to"]), voids)
        else:
            (x, y), (x1, y1) = op["at"], op["to"]
            touched = set()
            if abs(x1 - x) > 1e-6:
                env, t = move_envelope_edge(env, rooms, fixed, [x, y], "x", float(x1), voids)
                touched |= t
            if abs(y1 - y) > 1e-6:
                env, t = move_envelope_edge(env, rooms, fixed, [x1, y], "y", float(y1), voids)
                touched |= t
        self.envs[level] = _round(list(env.exterior.coords)[:-1])
        normalize_voids(rooms, voids, None, outdoor)
        new = []
        for n, z in recs.items():
            if n not in rooms:
                continue
            if n in touched:
                src = z.get("source", n.split("_", 1)[1])
                z = {**_rec({"name": n, "polygon": list(rooms[n].exterior.coords)[:-1],
                             "holes": [list(h.coords)[:-1] for h in rooms[n].interiors], "fixed": z["fixed"],
                             "void": n in voids and n not in outdoor, "outdoor": n in outdoor}, level),
                     "source": src if src.endswith("(edited)") else f"{src} (edited)"}
            new.append(z)
        new += [_rec({"name": n, "polygon": list(rooms[n].exterior.coords)[:-1], "fixed": False,
                      "void": n not in outdoor, "outdoor": n in outdoor, "source": "unassigned"}, level)
                for n in sorted(voids) if n not in recs]
        self.rooms[level] = new
        return f"{op['op']} {level} -> {op['to']}: envelope {env.area:.2f} m2; {', '.join(sorted(n.split('_', 1)[1] for n in touched))}"

    def step(self, level: str, ops: list[dict], why: str = "", clicks: int = 0) -> list[str]:
        from shapely.errors import GEOSException

        if self.s["approved"].get(level):
            raise ValueError(self.t("e.approved", level=level))
        clicks = int(clicks)  # the inputs before anything is applied
        ops = copy.deepcopy(ops)  # the orders note what they changed (`_levels`) in the step, never in the caller's objects
        before = self.rooms[level]
        approved = {lv: was for lv, was in self._shapes().items() if lv != level and self.s["approved"].get(lv)}
        kept = copy.deepcopy((self.rooms, self.envs, self.plates))  # an order may change several storeys, and room records in place
        steps, redo = list(self.s["steps"]), self.s["redo"]
        try:
            try:
                log = self._apply(level, ops)
                bad = [z["name"] for z in self.rooms[level] if not room_polygon(z).is_valid]
                if not Polygon(self.envs[level]).is_valid or bad:
                    raise ValueError(self.t("e.invalid", rooms=f": {', '.join(n.split('_', 1)[1] for n in bad)}" if bad else ""))
            except GEOSException as e:
                raise ValueError(self.t("e.compute", error=e)) from e
            links, notes = self._stack_links(level, ops, before)
            applied = []
            for link in links:  # a linked level that refuses the move is reported, the step stands
                keep = copy.deepcopy(self.rooms[link["level"]])
                try:
                    log += [f"{link['level']}: {line}" for line in self._apply(link["level"], link["ops"])]
                    applied.append(link)
                except (ValueError, KeyError) as e:
                    self.rooms[link["level"]] = keep
                    notes.append(f"{link['level']}: the stack did not follow ({e})")
            log += notes
            hit = [lv for lv, was in approved.items() if self._shapes()[lv] != was]
            if hit:  # an approved storey is never changed by an edit of another (a vertical over several storeys): refused
                raise ValueError(self.t("e.approvedother", levels=", ".join(hit)))
            self.s["steps"].append({"seq": len(self.s["steps"]) + 1, "level": level, "ops": ops, "why": why,
                                    "at": datetime.now().isoformat(timespec="seconds"), "t": time.time(),
                                    "clicks": clicks, "log": log, **({"links": applied} if applied else {})})
            self.s["redo"] = []
            self.save()
        except BaseException:  # whatever stops a step (also saving it) leaves every storey and the history as they were
            self.rooms, self.envs, self.plates = kept
            self.s["steps"], self.s["redo"] = steps, redo
            raise
        return log

    def _undoable(self) -> bool:
        return len(self.s["steps"]) > (self.s.get("done") or {}).get("steps", 0)

    def undo_protected(self) -> dict | None:
        """{seq, level, levels}: the step that undo would take back, when it is approved work: made before one of the storeys it
        changed was last approved or opened again, or before the last Back to F2.1. The page asks before undoing it. Of a
        session from before the times were recorded: a storey that is approved now, and the last Back to F2.1 if it is
        still open."""
        if not self._undoable():
            return None
        st, at, back = self.s["steps"][-1], self.s.get("approved_at") or {}, None
        if self.stage == "outline" and (self.dir / "reopened.json").exists():
            back = datetime.fromisoformat(json.loads((self.dir / "reopened.json").read_text())["at"]).timestamp()
        t, touched = st.get("t", 0), [st["level"], *(ln["level"] for ln in st.get("links", []))]
        for op in st["ops"]:
            touched += op.get("_levels") or op.get("levels") or []
        levels = [lv for lv in dict.fromkeys(touched) if lv in self.rooms and (
            t < at[lv] if lv in at else bool(self.s["approved"].get(lv)) or (back is not None and t < back))]
        return {"seq": st["seq"], "level": st["level"], "levels": levels} if levels else None

    def _shapes(self) -> dict[str, tuple]:
        """The geometry of every storey, to tell whether it changed: its outline and the set of its room polygons (rings
        rounded to 1e-6 m, any start and direction, any order) with what each is (unassigned, outdoor, vertical); names, order
        and the other fields of a room (source, areas) do not count."""
        def ring(pts, ccw=True) -> tuple:
            r = [(round(float(x), 6), round(float(y), 6)) for x, y in pts]
            if len(r) > 1 and r[0] == r[-1]:
                r.pop()
            r = [q for i, q in enumerate(r) if q != r[i - 1]] if len(r) > 1 else r
            area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(r, r[1:] + r[:1]))
            if (area < 0) == ccw:
                r.reverse()
            k = r.index(min(r)) if r else 0
            return tuple(r[k:] + r[:k])

        return {lv: (ring(self.envs[lv]), tuple(sorted((ring(z["polygon"]), tuple(sorted(ring(h, False) for h in z.get("holes") or [])),
                                                        bool(z.get("void")), bool(z.get("outdoor")), bool(z.get("fixed")))
                                                       for z in self.rooms[lv]))) for lv in self.levels}

    def _unapprove_changed(self, before: dict[str, tuple]) -> list[str]:
        """Finding 35: an approved storey whose geometry an undo or a redo changed is no longer approved (it has to be
        approved again); its accepted observations stay as records and count again only with a new approval."""
        lost = [lv for lv, was in before.items() if self.s["approved"].get(lv) and self._shapes()[lv] != was]
        at = self.s.setdefault("approved_at", {})
        for lv in lost:
            at.setdefault(lv, time.time())  # as `approve(False)`: the steps before stay approved work
            self.s["approved"][lv] = False
        return lost

    def undo(self) -> list[str]:
        """Takes back the last step; the approved storeys it changed, no longer approved."""
        if self.s["steps"] and not self._undoable():
            raise ValueError(self.t("e.undo"))
        lost = []
        if self.s["steps"]:
            before = self._shapes()
            self.s["redo"].append(self.s["steps"].pop())
            self.replay()
            lost = self._unapprove_changed(before)
            self.save()
        return lost

    def redo(self) -> list[str]:
        """Makes the last undone step again; it never approves (an approved storey it changes is no longer approved)."""
        lost = []
        if self.s["redo"]:
            before = self._shapes()
            self.s["steps"].append(self.s["redo"].pop())
            self.replay()
            lost = self._unapprove_changed(before)
            self.save()
        return lost

    def precheck(self, level: str) -> list[dict]:
        """What the audit would flag, found before approving a level: unassigned area, lines closer
        than 10 mm on this level (G6), strips up to 10 cm against the level below/above (small floor or
        ceiling surfaces, G7, up to 15 cm; under 1 cm also G6), the same against the own plates of the level
        (`plate_lines`), edges shorter than 10 cm, tiny rooms and vertical elements out of line with their stack.
        Each item has a place `at` [x, y] to go and look."""
        recs = [z for z in self.rooms[level] if not z.get("outdoor")]
        items = []
        shown, shown_en = self.names(self.t), self.names(self.en)  # after an integration: rooms by final code

        def add(kind, sev, text, at, **v):
            """`key`: the same in every language (what an accepted observation is compared by, with the session ids);
            `en`: what a session records; `msg`: what the page shows (rooms by the name the editor shows)."""
            at = [round(float(at[0]), 3), round(float(at[1]), 3)]
            key = f"{text}|" + "|".join(f"{n}={v[n]}" for n in sorted(v)) + ("" if v else f"|at={at}")
            items.append({"kind": kind, "severity": sev, "key": key, "msg": self._say(self.t, text, self._shown(v, text, level, shown)),
                          "en": self._say(self.en, text, self._shown(v, text, level, shown_en)), "at": at, "text": text, "values": v})

        def lines(rooms, env=None):  # (axis, coordinate, lo, hi, owner)
            out = []
            rings = [(z["name"].split("_", 1)[1], r) for z in rooms for r in [z["polygon"], *z.get("holes", [])]]
            if env is not None:
                rings.append((OUTLINE, env))
            for owner, ring in rings:
                for a, b in itertools.pairwise([*ring, ring[0]]):
                    if abs(a[1] - b[1]) < 1e-6 and abs(a[0] - b[0]) > 1e-4:
                        out.append(("y", a[1], min(a[0], b[0]), max(a[0], b[0]), owner))
                    elif abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) > 1e-4:
                        out.append(("x", a[0], min(a[1], b[1]), max(a[1], b[1]), owner))
            return out

        def near_pairs(mine, theirs, dmin, dmax, min_overlap):
            seen = {}
            for ax, c, lo, hi, o in mine:
                for bx, d, lo2, hi2, o2 in theirs:
                    gap = abs(c - d)
                    ov = min(hi, hi2) - max(lo, lo2)
                    if ax == bx and dmin < gap <= dmax and ov >= min_overlap:
                        key = (ax, round(min(c, d), 3), round(max(c, d), 3))
                        mid = (max(lo, lo2) + min(hi, hi2)) / 2
                        at = (c, mid) if ax == "x" else (mid, c)
                        if key not in seen or ov > seen[key][0]:
                            seen[key] = (ov, at, o, o2, gap)
            return seen

        def extras(lv):  # volumes outside the rooms (e.g. a gatehouse), drawn in stage B (B2O_EXTRA)
            f = self.out / f"{lv}.dxf"
            if not f.exists():
                return []
            kept, stamp = self._extras, f.stat().st_mtime_ns
            if kept.get(lv, (None,))[0] != stamp:
                import ezdxf

                kept[lv] = (stamp, [{"name": f"{lv}_extra", "polygon": [[float(v[0]), float(v[1])] for v in e.get_points("xy")]}
                                    for e in ezdxf.readfile(f).modelspace().query('LWPOLYLINE[layer=="B2O_EXTRA"]')])
            return kept[lv][1]

        voids = [z for z in recs if z.get("void")]
        for z in voids:
            q = room_polygon(z)
            add("unassigned", "error", "unassigned", q.representative_point().coords[0], area=f"{z['area']:.2f}")
        for z in recs:  # leftover strips the automatic proposal gave a room: visible so the modeller can move them
            q = room_polygon(z)
            for a in z.get("absorbed", []):
                strip = Polygon(a["polygon"])
                if strip.area and q.intersection(strip).area > 0.5 * strip.area:
                    add("absorbed", "warn", "absorbed", strip.representative_point().coords[0], room=z["name"].split("_", 1)[1],
                        area=f"{a['area']:.2f}", shared=f"{a['shared_m']:.2f}")
        real = [z for z in recs if not z.get("void")]
        mine = lines(real, self.envs[level])
        # under 1 mm the compiler merges coordinates (canonical_coordinates): only 1-10 mm reaches the OSM
        for (ax, c, d), (ov, at, o, o2, gap) in near_pairs(mine, mine, 0.001, 0.01, -0.02).items():
            add("near_lines", "error", "near_lines", at, mm=f"{gap * 1000:.0f}", axis=ax, c=c, d=d, o=o, o2=o2)
        for other, side in ((self.neigh[level]["below"], BELOW), (self.neigh[level]["above"], ABOVE)):
            if other is None:
                continue
            theirs = lines([z for z in self.rooms[other] if not z.get("void")] + extras(other), self.envs[other])
            # 1-10 mm: floor and ceiling are cut there, vertices closer than 10 mm (G6), even if the lines only
            # meet end to end; 1-10 cm along 0.3 m or more: a thin floor/ceiling surface (G7)
            for (ax, c, d), (ov, at, o, o2, gap) in near_pairs(mine, theirs, 0.001, 0.01, -0.02).items():
                add("strip", "error", "strip_mm", at, mm=f"{gap * 1000:.0f}", other=other, side=side, axis=ax, c=c, d=d, o=o, o2=o2)
            for (ax, c, d), (ov, at, o, o2, gap) in near_pairs(mine, theirs, 0.01, 0.15, 0.3).items():
                add("strip", "warn", "strip_cm", at, cm=f"{gap * 100:.1f}", other=other, side=side, axis=ax, c=c, d=d, o=o, o2=o2)
        # its own plates (an attached car park: another volume on this storey, M6): the same 1-10 mm and 1-15 cm lines
        for other, theirs in self.plate_lines(level, lines):
            # F2.1 lists 0.1-10 mm between any two tabs already (near_storeys): there only the strips
            for (ax, c, d), (ov, at, o, o2, gap) in (near_pairs(mine, theirs, 0.001, 0.01, -0.02) if self.stage == "rooms" else {}).items():
                add("strip", "error", "strip_mm", at, mm=f"{gap * 1000:.0f}", other=other, side=PLATE, axis=ax, c=c, d=d, o=o, o2=o2)
            # 1-15 cm: along 0.3 m or more a thin floor/roof surface; end to end (a jog where both meet, e.g. on the wall
            # they share) a thin wall surface: the two volumes cut that wall at both lines (G7)
            for (ax, c, d), (ov, at, o, o2, gap) in near_pairs(mine, theirs, 0.01, 0.15, -0.02).items():
                v = {"cm": f"{gap * 100:.1f}", "other": other, "side": PLATE, "axis": ax, "c": c, "d": d, "o": o, "o2": o2}
                if ov >= 0.3:
                    add("strip", "warn", "strip_cm", at, **v)
                else:
                    add("strip", "warn", "plate_jog", at, **v)
        if self.stage == "outline":  # every other storey, and from 0.1 mm: outlines and stacks are drawn once (M6)
            far: dict[tuple, dict] = {}
            for other in self.levels:
                if other == level:
                    continue
                theirs = lines([z for z in self.rooms[other] if z["fixed"]], self.envs[other])
                top = 0.001 + 1e-9 if other in (self.neigh[level]["below"], self.neigh[level]["above"]) else 0.01
                for (ax, c, d), (ov, at, o, o2, gap) in near_pairs(lines([z for z in real if z["fixed"]], self.envs[level]), theirs, 1e-4, top, -0.02).items():
                    far.setdefault((ax, round(c, 3), round(d, 3)), {"gap": gap, "at": at, "o": o, "in": []})["in"].append((other, o2))
            for (ax, c, d), f in far.items():
                add("near_storeys", "warn", "near_storeys", f["at"], mm=f"{f['gap'] * 1000:.1f}", axis=ax, c=c, d=d, o=f["o"],
                    others=", ".join(f"{lv} {o2}" for lv, o2 in f["in"]))
        elif all(not z.get("void") for recs_ in self.rooms.values() for z in recs_):  # F2.2: what integration will close by itself
            for e in self.strips_to_fix():
                if level not in e["between"].split("/"):
                    continue
                m = e["move"]
                ch = ", ".join(f"{n} {v:.1%}" for n, v in sorted(m["changes"].items()))
                q = room_polygon(next(z for z in self.rooms[m["level"]] if z["name"].split("_", 1)[1] == m["room"]))
                mid = q.representative_point()
                lo_lv, up_lv = e["between"].split("/")
                add("strips_fix", "warn", "strips_fix", (m["from"], mid.y) if m["axis"] == "x" else (mid.x, m["from"]), cm=e["gap_cm"],
                    lo=lo_lv, up=up_lv, room=m["room"], level=m["level"], axis=m["axis"], c=m["from"], d=m["to"], changes=ch)
        for z in real:
            ring = z["polygon"]
            for a, b in itertools.pairwise([*ring, ring[0]]):
                length = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
                if 0.001 < length < 0.10:
                    add("short_edge", "warn", "short_edge", ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), cm=f"{length * 100:.1f}",
                        room=z["name"].split("_", 1)[1])
            q = room_polygon(z)
            if q.area < 1.0:
                add("tiny_room", "warn", "tiny_room", q.representative_point().coords[0], room=z["name"].split("_", 1)[1], area=f"{q.area:.2f}")
        for z in real:
            if not z["fixed"]:
                continue
            q = room_polygon(z)
            for other in self.levels:
                if other == level:
                    continue
                for w in self.rooms[other]:
                    if w["fixed"]:
                        r = room_polygon(w)
                        iou = q.intersection(r).area / max(q.union(r).area, 1e-9)
                        if 0.9 <= iou < 0.999:
                            add("stack", "warn", "stack", q.representative_point().coords[0], room=z["name"].split("_", 1)[1],
                                other=other, room2=w["name"].split("_", 1)[1], iou=f"{iou:.3f}")
        if self.stage == "outline":  # F2.1: the outline itself, against the storey below (CV) and plan A
            from bim2osm.schema import check_edited_envelope

            env = Polygon(self.envs[level])
            lb = self.neigh[level]["below"]
            below = Polygon(self.envs[lb]) if lb else None
            a_file = plans_of(self.project.work) / "levels.json"
            a = json.loads(a_file.read_text()).get(level) if a_file.exists() else None  # a plate: no A of its own
            apart = sum(Polygon(self.envs[k]).area for k in self.levels if self.base[k] == level and k != level)
            for c in check_edited_envelope(env, Polygon(a["outline"]) if a else env, below):
                if apart and a and c["check"].startswith("area"):  # plan A draws the storey with its volumes apart
                    total = Polygon(a["outline"]).area
                    c["value"] = round((env.area + apart - total) / total, 4)
                    c["ok"] = abs(c["value"]) <= 0.02
                if c["ok"]:
                    continue
                if c["check"] == "orthogonal":
                    for at in c["at"]:
                        add("outline_skew", "warn", "outline_skew", at)
                elif c["check"].startswith("G6"):
                    for at in c["at"]:
                        add("outline_g6", "error", "outline_g6", at)
                elif c["check"].startswith("CV"):
                    for sl in c["at"]:
                        add("outline_sliver", "warn", "outline_sliver", sl["at"], m=f"{sl['offset_m']:.2f}", below=lb, length=f"{sl['length_m']:.1f}")
                elif c["check"].startswith("area"):
                    add("outline_area", "warn", "outline_area", env.representative_point().coords[0], pct=f"{c['value']:+.1%}")
        order = {"error": 0, "warn": 1}
        return sorted(items, key=lambda it: order[it["severity"]])

    def plate_lines(self, level: str, lines) -> list[tuple[str, list]]:
        """[(name, lines)] of what shares storey `level` with it as another volume, for `precheck`. F2.2: the frozen
        outline of each own plate of the storey (a plate has no rooms of its own: it is one space). F2.1: a storey tab
        against its plate tabs and a plate tab against its storey, each by its outline and vertical elements. The line
        where the plate is cut out of the storey is the same line on both (gap 0): never listed."""
        if self.stage == "rooms":
            return [(key, lines([], ring)) for key, ring in self.plates.items() if self.plates0.get(key, {}).get("level") == level]
        partners = [self.base[level]] if self.base[level] != level else [k for k in self.levels if k != level and self.base[k] == level]
        return [(k, lines([z for z in self.rooms[k] if z["fixed"]], self.envs[k])) for k in partners]

    def names(self, texts=None) -> dict[str, str]:
        """{session id: what the editor shows for the room} once the session has been integrated: the final code, or the
        id marked as new for a room created or reshaped since (`bim2osm.room_names`). Empty before any integration (or
        for a session started again since): the editor shows the session ids, as always."""
        if self.stage != "rooms":
            return {}
        from bim2osm import room_names

        texts = texts or self.t
        return room_names.labels(room_names.read(self.dir), room_names.session_key(self.s), self.rooms, lambda r: texts("room.new", room=r))

    @staticmethod
    def _shown(v: dict, text: str, level: str, shown: dict[str, str]) -> dict:
        """The values of an observation with each room by the name the editor shows (`names`): `room`, `o` on this storey
        (`room` of strips_fix on its `level`), `o2`/`room2` on the `other` storey."""
        if not shown:
            return v
        on = {"room": v.get("level", level) if text == "strips_fix" else level, "o": level,
              "o2": v.get("other", level), "room2": v.get("other")}
        out = dict(v)
        for k, lv in on.items():
            if k in out and lv:
                out[k] = shown.get(f"{lv}_{out[k]}", out[k])
        if text == "strips_fix" and out.get("changes"):  # "R05 3.1%, R07 2.0%" of the storey that moves
            out["changes"] = ", ".join(
                " ".join([shown.get(f"{v['level']}_{p.split(' ', 1)[0]}", p.split(" ", 1)[0]), *p.split(" ", 1)[1:]])
                for p in str(v["changes"]).split(", "))
        return out

    @staticmethod
    def _say(texts, text: str, v: dict) -> str:
        """An observation in one language (`o`, `o2`: a room or the outline; `side`: the storey above or below)."""
        own = lambda x: texts("outline") if x == OUTLINE else x
        v = {n: own(x) if n in ("o", "o2") else texts(f"at.{x}") if n == "side" else x for n, x in v.items()}
        if "others" in v:
            v["others"] = v["others"].replace(OUTLINE, texts("outline"))
        return texts(f"chk.{text}", **v)

    def integrated(self) -> tuple[dict[str, dict[str, Polygon]], list[dict]]:
        """`integrated_rooms` of the rooms as they are now (computed once per state)."""
        key = (len(self.s["steps"]), len(self.s["redo"]), json.dumps(self.rooms, sort_keys=True))
        if self._strips is None or self._strips[0] != key:
            self._strips = (key, integrated_rooms(self))
        return self._strips[1]

    def strips_to_fix(self) -> list[dict]:
        """The strips between storeys `integrate` would close (same thresholds), on a copy of the rooms as they are."""
        return [e for e in self.integrated()[1] if e["fixed"]]

    def check_token(self) -> str:
        """A key of the state a pre-check is computed on: the steps, the redo, every storey's rooms and
        outline (the pre-check also looks at the neighbours) and a stamp (size, time) of the files it reads: the stage-B
        drawings (`<level>.dxf`, B2O_EXTRA) and plan A (`A/levels.json`). An approval with a token of another state is refused."""
        import hashlib

        files = [self.out / f"{lv}.dxf" for lv in dict.fromkeys([*self.levels, *self.base.values()])]
        files.append(plans_of(self.project.work) / "levels.json")
        stamp = [(f.name, st.st_size, st.st_mtime_ns) if (st := f.stat() if f.exists() else None) else (f.name, None) for f in files]
        return hashlib.sha256(json.dumps([len(self.s["steps"]), len(self.s["redo"]), self.rooms, self.envs, self.plates, stamp],
                                         sort_keys=True, default=str).encode()).hexdigest()[:16]

    def approve(self, level: str, flag: bool, ack: list | None = None, token: str | None = None) -> None:
        if flag and token is not None and token != self.check_token():
            raise StaleCheck(self.t("e.stale", level=level))
        left = [z for z in self.rooms[level] if z.get("void")]
        if flag and left:
            raise ValueError(self.t("e.unassigned", level=level, area=f"{sum(z['area'] for z in left):.2f}",
                                    rooms=", ".join(z["name"].split("_", 1)[1] for z in left)))
        at = self.s.setdefault("approved_at", {})  # the steps made before are approved work (undo_protected)
        if flag:
            at[level] = time.time()
        elif self.s["approved"].get(level):  # approved before the time was recorded
            at.setdefault(level, time.time())
        self.s["approved"][level] = bool(flag)
        if flag and ack:  # observations of the pre-check the modeller approved anyway
            self.s.setdefault("approved_notes", {})[level] = ack
        elif flag and ack is not None:  # approved with nothing left to accept: none kept
            (self.s.get("approved_notes") or {}).pop(level, None)
        self.save()

    def check(self, level: str) -> list[dict]:
        """The pre-check of a storey as the page asks it before approving: each observation with `accepted` True when the
        modeller already approved it anyway (same key): asked again only if it changed. The acceptances stay
        while the storey is opened again; a new approval records them again with what is accepted then."""
        notes = (self.s.get("approved_notes") or {}).get(level) or []
        keys = {a["key"] if isinstance(a, dict) else a for a in notes}
        spanish = editor_texts({"ui_language": "es"}) if any(not isinstance(a, dict) for a in notes) else None
        items = self.precheck(level)
        for it in items:  # a session from before the keys recorded the Spanish text
            it["accepted"] = it["key"] in keys or (spanish is not None and self._say(spanish, it["text"], it["values"]) in keys)
        return items

    def stack(self, level: str, room: str) -> list[dict]:
        """Every storey, with whether it has the vertical `room` of `level` (IoU >= 0.9) and whether it is approved."""
        src = next((z for z in self.rooms[level] if z["name"] == room and z["fixed"]), None)
        if src is None:
            raise ValueError(self.t("e.notvert", room=room, level=level))
        P = room_polygon(src)
        return [{"name": lv, "approved": bool(self.s["approved"].get(lv)),
                 "same": any(z["fixed"] and room_polygon(z).intersection(P).area / max(room_polygon(z).union(P).area, 1e-9) >= 0.9
                             for z in self.rooms[lv])} for lv in self.levels]

    def accepted(self) -> dict[str, list[str]]:
        """Observations of the pre-check the modeller approved anyway, per approved storey, in the language of the page.
        An accepted one is compared with the pre-check by its key; a session from before the keys recorded the text in
        Spanish: the same text of today's pre-check, or the text as it was recorded."""
        notes, spanish = self.s.get("approved_notes") or {}, editor_texts({"ui_language": "es"})
        out = {}
        for lv in self.levels:
            if not (self.s["approved"].get(lv) and notes.get(lv)):
                continue
            items = self.precheck(lv)
            now = {i["key"]: i["msg"] for i in items} | {self._say(spanish, i["text"], i["values"]): i["msg"] for i in items}
            out[lv] = [now.get(a["key"], a["msg"]) if isinstance(a, dict) else now.get(a, a) for a in notes[lv]]
        return out

    def accepted_records(self) -> dict[str, list[str]]:
        """The same, as the session recorded them (what goes into a feedback file)."""
        notes = self.s.get("approved_notes") or {}
        return {lv: [a["msg"] if isinstance(a, dict) else a for a in notes[lv]]
                for lv in self.levels if self.s["approved"].get(lv) and notes.get(lv)}

    def save(self) -> None:
        atomic.write_text(self.path, json.dumps(self.s, indent=1, ensure_ascii=False))

    # -- views
    def _caches(self, name: str) -> list[Path]:
        """Where a prepared file may be: this session's folder, then the other stage's (same sheets, same axes)."""
        return [d / name for d in dict.fromkeys((self.dir, self.out / "board-outline", self.out / "board")) if (d / name).exists()]

    def _axes_key(self, level: str) -> str:
        """What the axes of a storey depend on: its outline, its view, its line widths and the sheet."""
        import hashlib

        cfg, base = self.project.cfg, self.base[level]
        pdf = (self.project.root / cfg["pdf"]).stat()
        env = json.loads((self.out / "levels.json").read_text())["envelopes"][level]
        return hashlib.sha256(json.dumps([env, cfg["views"][base], cfg.get("rooms", {}).get("widths"),
                                          cfg.get("rooms", {}).get("by_level", {}).get(base), cfg.get("page"),
                                          pdf.st_mtime_ns, pdf.st_size]).encode()).hexdigest()

    def axes(self, level: str, wait: bool = True) -> dict | None:
        """Wall axes of the plan of one storey, kept in the session folder; with `wait` False, None when they are not
        there yet (another process is preparing them)."""
        if level not in self._axes:
            try:
                key = self._axes_key(level)
                kept = [json.loads(f.read_text()) for f in self._caches(f"axes-{level}.json")]
                found = next((k["axes"] for k in kept if k["key"] == key), None)
                if found is None and not wait:
                    return None
                self._axes[level] = found or wall_axes_of(self.project, level, base=self.base[level])
                if found is None:
                    tmp = self.dir / f"axes-{level}.tmp"
                    tmp.write_text(json.dumps({"key": key, "axes": self._axes[level]}))
                    tmp.replace(self.dir / f"axes-{level}.json")
            except (OSError, KeyError, ValueError, IndexError):  # IndexError: a plan page out of range
                self._axes[level] = {"x": [], "y": []}
        return self._axes[level]

    def backdrop(self, level: str, wait: bool = True) -> bytes | None:
        """The plan of one storey as an image; with `wait` False, None when it is not drawn yet."""
        cache = self.dir / f"backdrop-{self.base[level]}.png"
        sheet = (self.project.root / self.project.cfg["pdf"]).stat().st_mtime
        if level not in self._png:
            kept = next((f for f in self._caches(cache.name) if f.stat().st_mtime >= sheet), None)
            if kept:
                self._png[level] = kept.read_bytes()
            elif not wait:
                return None
        if level not in self._png:
            import pymupdf

            view = self.project.cfg["views"][self.base[level]]
            page = pymupdf.open(self.project.root / self.project.cfg["pdf"])[
                int(view.get("page", self.project.cfg.get("page", 0)))]
            if self.project.cfg.get("ifcplan"):  # a plan generated from the IFC: show it without our own outline
                page = clean_page(page, self.project.cfg.get("outline_widths", []) + self.project.cfg.get("vertical_widths", []))
            pix = page.get_pixmap(clip=pymupdf.Rect(*view["bbox_pt"]), matrix=pymupdf.Matrix(3, 3))
            self._png[level] = pix.tobytes("png")  # a plate shares its storey's sheet
            tmp = cache.with_suffix(".tmp")
            tmp.write_bytes(self._png[level])
            tmp.replace(cache)
        return self._png[level]

    def air_walls(self, level: str) -> list[list]:
        """The cuts drawn as air walls on this storey (split_path with air_wall): the functional areas of a compound
        room, one air volume, separated in the OSM by Construction:AirBoundary (2026-11-19)."""
        return [op["line"] for st in self.s["steps"] if st["level"] == level
                for op in st["ops"] if op["op"] == "split_path" and op.get("air_wall")]

    def state(self) -> dict:
        return {"project": self.project.root.name, "created": self.s["created"], "stage": self.stage,
                "levels": [{"name": lv, **self.frames[lv], "envelope": _round(self.envs[lv]),
                            "envelope_edited": _round(self.envs[lv]) != self.s["start_envelopes"][lv],
                            "rooms": self.rooms[lv], "approved": bool(self.s["approved"].get(lv)),
                            "axes": self.axes(lv, wait=not self.defer()), "base": self.base[lv], "air_walls": self.air_walls(lv),
                            "plates": [{"key": k, "name": self.plates0[k]["name"], "polygon": _round(ring)} for k, ring in self.plates.items()
                                       if self.plates0.get(k, {}).get("level") == lv],
                            **self.neigh[lv]} for lv in self.levels],
                "labels": self.names(),  # {session id: final code} after an integration; the page shows these
                "steps": [{k: st[k] for k in ("seq", "level", "ops", "why", "at", "log")} for st in self.s["steps"]],
                "can_undo": self._undoable(), "undo_protected": self.undo_protected(), "can_redo": bool(self.s["redo"])}

    # -- export
    def export(self, feedback_dir: Path | None = None) -> dict:
        """Feedback file (every step, with its orders) + this session's rooms per level + comparison with
        the approved rooms when the case has them (closed cases: the board test)."""
        fbdir = feedback_dir or self.project.layout.feedback
        fbdir.mkdir(parents=True, exist_ok=True)
        fmt = self.project.layout.format
        k = 1
        while (fbdir / feedback_name(self.stage, k, fmt)).exists():
            k += 1
        name = feedback_name(self.stage, k, fmt)
        steps = self.s["steps"]
        t0 = datetime.fromisoformat(self.s["created"]).timestamp()
        lines = [f"# bim2osm feedback — {'outline' if self.stage == 'outline' else 'rooms'} editor ({self.project.root.name})",
                 f"phase: {('3' if self.stage == 'outline' else '4') if fmt >= 2 else ('F2.1' if self.stage == 'outline' else 'F2')}",
                 f"revision: {k}",
                 f"board: {'outline-editor' if self.stage == 'outline' else 'rooms-editor'}", f'session_created: "{self.s["created"]}"',
                 f"approved_levels: {json.dumps([lv for lv, f in self.s['approved'].items() if f])}",
                 "metrics:", f"  steps: {len(steps)}", f"  clicks_total: {sum(st['clicks'] for st in steps)}",
                 f"  seconds_first_to_last: {round(steps[-1]['t'] - steps[0]['t']) if steps else 0}",
                 f"  seconds_since_session_start: {round(time.time() - t0)}", "items:" if steps else "items: []"]
        prev = steps[0]["t"] if steps else 0
        for st in steps:
            lines += [f'  - id: "{st["level"]}-{st["seq"]:03d}"', f'    level: "{st["level"]}"', "    action: change",
                      f"    ops: {json.dumps(st['ops'], ensure_ascii=False)}", f"    why: {json.dumps(st['why'], ensure_ascii=False)}",
                      f"    seconds: {round(st['t'] - prev)}", f"    clicks: {st['clicks']}"]
            prev = st["t"]
        fb = fbdir / name
        fb.write_text("\n".join(lines) + "\n", encoding="utf-8")
        for lv in self.levels:
            (self.dir / f"{lv}-rooms-board.json").write_text(json.dumps(
                {"level": lv, "envelope": self.envs[lv], "envelope_edited": self.envs[lv] != self.s["start_envelopes"][lv],
                 "rooms": self.rooms[lv], "approved": bool(self.s["approved"].get(lv))},
                indent=1, ensure_ascii=False))
        cmp = compare_with_approved(self) if self.stage == "rooms" else {}  # F2.1 has no approved rooms to compare
        report = self.dir / f"compare-{name.removesuffix('.yaml')}.md"
        report.write_text(compare_report(cmp, steps))
        return {"feedback": str(fb), "report": str(report), "levels": cmp}


def compare_with_approved(session: Session, min_iou: float = 0.98) -> dict:
    """Per level: the session's rooms against the approved `<level>-rooms.json` rooms (best IoU each)."""
    res = {}
    for lv in session.levels:
        approved = json.loads((session.out / f"{lv}-rooms.json").read_text())["rooms"]
        got = [room_polygon(z) for z in session.rooms[lv] if not z.get("void") and not z.get("outdoor")]
        rows = []
        for z in approved:
            p = room_polygon(z)
            iou = max((p.intersection(q).area / p.union(q).area for q in got), default=0.0)
            rows.append({"room": z["name"], "iou": round(iou, 4), "area": round(p.area, 2)})
        res[lv] = {"approved": len(approved), "session": len(got), "rooms": rows,
                   "ok": len(got) == len(approved) and all(r["iou"] >= min_iou for r in rows)}
    return res


def compare_report(cmp: dict, steps: list[dict]) -> str:
    lines = ["# Rooms editor test: session rooms vs approved rooms", "",
             f"Steps: {len(steps)}, clicks: {sum(s['clicks'] for s in steps)}.", "",
             "| Level | Rooms (session / approved) | Worst IoU | Equal to approved |", "|---|---|---|---|"]
    for lv, v in cmp.items():
        worst = min(v["rooms"], key=lambda r: r["iou"]) if v["rooms"] else None
        lines.append(f"| {lv} | {v['session']} / {v['approved']} | "
                     f"{worst['iou'] if worst else '—'} {worst['room'] if worst else ''} | {'yes' if v['ok'] else 'no'} |")
    lines += ["", "## Steps", ""]
    for s in steps:
        lines.append(f"- {s['seq']}. **{s['level']}** {json.dumps(s['ops'], ensure_ascii=False)} — {s['why']}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- HTTP

def code_version() -> str:
    """A key of the files the editor is made of (its Python, its pages, its texts), as they are on disk now."""
    import hashlib

    root, h = Path(__file__).parent, hashlib.sha256()
    for f in sorted(p for p in root.rglob("*") if p.suffix in (".py", ".html", ".js", ".css", ".json") and p.is_file()):
        h.update(f.relative_to(root).as_posix().encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:16]


@lru_cache
def loaded_version() -> str:
    """`code_version` when it was first asked: at the start of the server (`load`)."""
    return code_version()


@lru_cache
def _asset(name: str) -> str:
    return resources.files("bim2osm").joinpath(name).read_text(encoding="utf-8")


def load() -> None:
    """What the server answers with, read at its start (pages, texts, and the Python that is imported when it is first used):
    code that changes under a running server is not mixed with what it loaded."""
    from bim2osm import (  # noqa: F401
        extract,
        i18n,
        ingest,
        model_check,
        naming,
        pdfplan,
        programme,
        review_page,
        stack,
        status,
        viewer3d,
    )

    loaded_version()
    for f in i18n.DIR.glob("*.json"):
        i18n.table(f.stem)
        page(editor_texts({"ui_language": f.stem}))
    viewer3d.preview_page({}, editor_texts({}))
    viewer3d.three_js()


def fail_script(texts) -> str:
    """The first script of a page of the editor: what failed, said in the page (page_fail.js)."""
    f = {"version": loaded_version(), "load": texts("fail.load"), "page": texts("fail.page"), "restart": texts("fail.restart"),
         "gone": texts("fail.gone"), "script": texts("fail.script"), "close": texts("close")}
    return _asset("page_fail.js").replace("/*fail*/null", json.dumps(f, ensure_ascii=False).replace("</", "<\\/"), 1)


def page(texts=None) -> str:
    """The editor page as it is served: board_app.html with its style (board_app.css), its scripts and its texts
    (`ui_strings/editor/<lang>.json`) inside; nothing from outside."""
    import re

    texts = texts or editor_texts({})
    html = _asset("board_app.html").replace("/*board_app.css*/", css("board_app.css"))
    html = html.replace("/*page_fail.js*/", fail_script(texts)).replace("/*board_stages.js*/", _asset("board_stages.js"))
    html = re.sub(r"\{\{([\w.]+)\}\}", lambda m: texts.lang if m[1] == "lang" else texts(m[1]), html)
    table = lambda t: json.dumps(t.strings, ensure_ascii=False).replace("</", "<\\/")
    whys = [{k: v for k, v in editor_texts({"ui_language": x}).strings.items() if k.startswith(("why.", "snap.")) or k == "and"}
            for x in ("en", "es")]  # the languages a session may have its own reasons in
    return html.replace("/*board_texts*/", f"const EN = {table(editor_texts({}))}, T = "
                        + ("EN" if texts.lang == "en" else table(texts)) + f", WHYS = {json.dumps(whys, ensure_ascii=False)};")


def make_handler(target):
    """The HTTP handler of one session, or of a project with its two stages (`board_stages.Board`): then every request
    names its stage (`?stage=` or "stage" in the body)."""
    load()
    board = target if hasattr(target, "close_preview") else None
    pick = board.session if board else lambda stage: target
    state = (lambda stage: board.state(stage)) if board else lambda stage: target.state()
    say = lambda e: str(e).replace("Editar verticales", target.t("vertedit").rstrip(" ↕"))  # the engine names the tool in Spanish

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
            # One request at a time (HTTPServer): while a backdrop renders (~12 s the first time), the browser may
            # drop a waiting request (reload, tab change). Writing to that closed socket is not an error of the
            # editor; nothing was lost, so it is not printed as a traceback.
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", cache)
                self.send_header("X-Version", loaded_version())
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def _failed(self, e: Exception) -> None:
            import traceback

            traceback.print_exc()
            self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        def do_GET(self):
            from urllib.parse import parse_qs, unquote, urlsplit

            url = urlsplit(self.path)
            path, stage = url.path, (parse_qs(url.query).get("stage") or [None])[0]
            try:
                if path in ("/", "/index.html"):
                    return self._send(200, page(target.t).encode(), "text/html; charset=utf-8")
                if path == "/favicon.ico":
                    return self._send(204, b"", "image/x-icon")
                if path == "/api/version":
                    return self._json({"loaded": loaded_version(), "disk": code_version()})
                if path == "/api/state":
                    return self._json(state(stage))
                if path.startswith("/api/check/"):
                    lv = unquote(path.rsplit("/", 1)[1])
                    if lv in pick(stage).levels:
                        return self._json({"level": lv, **reviewed(pick(stage), lv)})
                if path.startswith("/api/stack/"):
                    lv, room = (unquote(x) for x in path.rsplit("/", 2)[1:])
                    if lv in pick(stage).levels:
                        return self._json({"levels": pick(stage).stack(lv, room)})
                if path.startswith("/api/backdrop/"):
                    lv = unquote(path.rsplit("/", 1)[1].removesuffix(".png"))
                    if lv in pick(stage).levels:
                        png = board.backdrop(stage, lv) if board else pick(stage).backdrop(lv)
                        return self._json(board.loading(), 202) if png is None else self._send(200, png, "image/png")
                if board and path == "/api/preview":
                    return self._json(board.preview())
                if board and path == "/api/improve":
                    q = parse_qs(url.query)
                    return self._json(board.improve(int(q["id"][0]), q.get("key", [""])[0]))
                if board and path == "/preview":
                    return self._send(200, board.preview_page().encode(), "text/html; charset=utf-8")
                if board and path == "/static/three.js":
                    from bim2osm.viewer3d import three_js

                    return self._send(200, three_js().encode(), "text/javascript; charset=utf-8", cache="max-age=86400")
                if board and path == "/api/loading":
                    return self._json({"loading": board.loading()})
                if path == "/api/axes":
                    s = pick(stage)
                    if board:
                        board.want((parse_qs(url.query).get("level") or [None])[0])
                    return self._json({"axes": {lv: s.axes(lv, wait=not s.defer()) for lv in s.levels},
                                       "loading": board.loading() if board else None})
                if board and path == "/api/close":
                    return self._json(board.close_preview())
                if board and path == "/api/close22":
                    return self._json(board.close22_preview())
                if board and path == "/api/reopen":
                    return self._json(board.reopen_preview())
                if board and path == "/api/job":
                    return self._json(board.job_state())
            except (ValueError, KeyError, TypeError) as e:
                return self._json({"error": say(e)}, 422)
            except Exception as e:  # noqa: BLE001 (the page says it)
                return self._failed(e)
            return self._send(404, b"not found", "text/plain")

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                return self._json({"error": "bad JSON"}, 400)
            try:
                if board and self.path in ("/api/close", "/api/close22", "/api/reopen", "/api/proposals"):
                    if self.path == "/api/reopen":
                        board.reopen(body.get("levels") or [])
                    else:
                        {"/api/close": board.close, "/api/close22": board.close22, "/api/proposals": board.propose}[self.path]()
                    return self._json(board.job_state())
                stage = body.get("stage")
                session = pick(stage)
                if board and self.path in ("/api/step", "/api/undo", "/api/redo", "/api/approve"):
                    board.check_edit(stage)
                if self.path == "/api/step":
                    log = session.step(body["level"], body.get("ops", []), body.get("why", ""), body.get("clicks", 0))
                    return self._json({**state(stage), "log": log})
                if self.path == "/api/undo":
                    ask = session.undo_protected()
                    if ask and body.get("confirm") != ask["seq"]:
                        raise ValueError(target.t("e.protected", seq=ask["seq"], level=ask["level"]))
                    session.undo()
                elif self.path == "/api/redo":
                    session.redo()
                elif self.path == "/api/approve":
                    session.approve(body["level"], body.get("approved", True), body.get("ack"), body.get("token"))
                elif self.path == "/api/export":
                    return self._json({**state(stage), "export": session.export()})
                else:
                    return self._json({"error": "unknown endpoint"}, 404)
                return self._json(state(stage))
            except StaleCheck as e:  # the page reviews the storey again
                return self._json({"error": say(e), "stale": True}, 409)
            except (ValueError, KeyError, TypeError) as e:
                return self._json({"error": say(e)}, 422)
            except Exception as e:  # noqa: BLE001 (the page says it)
                return self._failed(e)

    return Handler


def prepare(root: str, progress: str) -> None:
    """Wall axes and backdrops of every storey, written to the F2.1 session folder by a process of its own while the
    editor answers (board_stages.Board). `progress`: a JSON file with what is done; the storey named in the file
    `<progress>.want` goes first."""
    from bim2osm.extract import Project

    out = Path(progress)
    s = Session.__new__(Session)
    s.project, s.stage = Project.load(Path(root)), "outline"
    s.out = schema_of(s.project.work)
    s.dir, s._axes, s._png = s.out / "board-outline", {}, {}
    s.levels, s.base = stage_levels(s.project, "outline")
    todo = [("axes", lv) for lv in s.levels] + [("plan", lv) for lv in s.levels if s.base[lv] == lv]
    total = len(todo)
    while todo:
        try:
            want = out.with_suffix(".want").read_text().strip()
        except OSError:
            want = ""
        todo.sort(key=lambda t: (s.base[t[1]] != s.base.get(want, want), t[0] != "axes"))
        kind, lv = todo.pop(0)
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps({"done": total - len(todo) - 1, "total": total, "kind": kind, "level": lv}))
        tmp.replace(out)
        (s.axes if kind == "axes" else s.backdrop)(lv)


def session_rooms(project, session_file: Path, stage: str = "rooms") -> tuple[dict, dict]:
    """Rooms ({level: {name: Polygon}}) and outlines ({level: Polygon}) of a session file (the live
    session.json or a backup), replayed in a temporary folder: neither the file nor the project is written."""
    import shutil
    import tempfile

    with tempfile.TemporaryDirectory(prefix="bim2osm-replay-") as tmp:
        shutil.copy2(session_file, Path(tmp) / "session.json")
        s = Session(project, board_dir=Path(tmp), stage=stage)
        rooms = {lv: {z["name"]: room_polygon(z) for z in s.rooms[lv] if not z.get("outdoor")} for lv in s.levels}
        envs = {lv: Polygon(s.envs[lv]) for lv in s.levels}
    return rooms, envs


def replayed(project, s: dict, stage: str = "rooms") -> tuple[dict, dict]:
    """({level: room records}, {level: outline}) of a session given as its data, replayed in a temporary folder."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="bim2osm-replay-") as tmp:
        (Path(tmp) / "session.json").write_text(json.dumps(s, ensure_ascii=False))
        r = Session(project, board_dir=Path(tmp), stage=stage)
        return r.rooms, r.envs


def diff(project, backup: Path, level: str | None = None, stage: str = "rooms", out_dir: Path | None = None) -> list[dict]:
    """Before (a backup session) | after (the live session) image per level that changed (or `level`):
    work/B/board/diff-<backup>-<level>.png. Nothing else is written."""
    from bim2osm.review import before_after

    live = schema_of(project.work) / ("board" if stage == "rooms" else "board-outline") / "session.json"
    if not live.exists():
        raise FileNotFoundError(f"no live session: {live}")
    b_rooms, b_envs = session_rooms(project, Path(backup), stage)
    a_rooms, a_envs = session_rooms(project, live, stage)
    out_dir = out_dir or live.parent
    done = []
    for lv in [level] if level else a_rooms:
        if lv not in a_rooms or lv not in b_rooms:
            raise ValueError(f"level {lv} is not in both sessions")
        env_changed = b_envs[lv].symmetric_difference(a_envs[lv]).area > 1e-4
        if level is None and not env_changed and b_rooms[lv].keys() == a_rooms[lv].keys() and all(
                b_rooms[lv][n].symmetric_difference(a_rooms[lv][n]).area <= 1e-4 for n in a_rooms[lv]):
            continue
        r = before_after(lv, b_rooms[lv], a_rooms[lv], out_dir / f"diff-{Path(backup).stem}-{lv}.png",
                         title=f"{lv}: {Path(backup).name} | live session", envelope=a_envs[lv])
        done.append({"level": lv, **r, "envelope_changed": env_changed})
    return done


SANDBOX_SKIP = ("sim", "audit-sim", "free-floating", "delivery", "sheets", "backups")


def sandbox_copy(root: Path, dest: Path | None = None) -> Path:
    """A throwaway copy of the project for the editor: `project.json`, `work/` and everything the editor
    writes are copied (simulation folders, sheets, deliveries and backups left out), the rest is linked (`inputs/`, read
    only by the editor). Nothing is ever written to `root`. Returns the copy's root (a new temporary folder unless
    `dest`)."""
    import shutil
    import tempfile


    root = Path(root).resolve()
    dest = Path(dest) if dest else Path(tempfile.mkdtemp(prefix=f"bim2osm-sandbox-{root.name}-")) / root.name
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(f"{dest} is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    work = work_dir(root)
    if work.is_dir():
        shutil.copytree(work, dest / work.name, ignore=shutil.ignore_patterns(*SANDBOX_SKIP, "compile", "05-compile"))
    lay = Layout(root)
    written = {lay.log.relative_to(root), lay.feedback.relative_to(root), Path(lay.subphase_rel("2.1")),
               Path(lay.subphase_rel("2.2"))}

    def shadow(rel: Path) -> None:
        for entry in (root / rel).iterdir():
            r = rel / entry.name
            if (dest / r).exists() or entry == work:
                continue
            if entry.is_dir() and r in written:
                shutil.copytree(entry, dest / r, symlinks=True)
            elif entry.is_dir() and any(r in w.parents for w in written):
                (dest / r).mkdir()
                shadow(r)
            elif entry.is_dir():
                (dest / r).symlink_to(entry, target_is_directory=True)
            elif r in (Path("project.json"), Path("README.md")):
                shutil.copy2(entry, dest / r)
            else:
                (dest / r).symlink_to(entry)

    shadow(Path("."))
    return dest


LOCK = "server.lock"
IDLE_S = 300  # a pause longer than this between two editor steps is not counted as active time


def active_seconds(t0: float, step_times: list[float], idle: float = IDLE_S) -> float:
    """Modeller's active time in one editor serve: the gaps from the start to each step, each capped at `idle`."""
    return sum(min(b - a, idle) for a, b in zip([t0, *step_times], step_times, strict=False))


def running_server(board_dir: Path) -> dict | None:
    """The editor server holding this session (its lock file, written by `serve`), if its process is alive."""
    import os

    lock = Path(board_dir) / LOCK
    try:
        info = json.loads(lock.read_text())
        os.kill(int(info["pid"]), 0)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return info


def serve(project, port: int = PORT, reset: bool = False, host: str = "127.0.0.1", stage: str | None = "rooms") -> None:
    """Serve one stage, or with stage None both stages of a format 1 project in one page (board_stages.Board)."""
    import os
    import signal

    def stop(*_):
        raise KeyboardInterrupt

    load()
    signal.signal(signal.SIGTERM, stop)  # a terminated server also removes its lock
    out = schema_of(project.work)
    dirs = {"outline": out / "board-outline", "rooms": out / "board"}
    if stage is not None:
        dirs = {stage: dirs[stage]}
    now: dict = {"target": None}

    def make(again: bool = False):
        if stage is not None:
            return Session(project, reset=reset and not again, stage=stage)
        from bim2osm.board_stages import Board

        board = Board(project, reset_rooms=reset and not again)
        if reset and not again and board.rooms is None:
            board.stop()
            raise RuntimeError("--reset starts the rooms again, and phase 3 is not closed: use --stage outline --reset for the outlines")
        if board.recovered:
            print(board.recovered_text(editor_texts({})), flush=True)
        return board

    def handler():
        try:
            now["target"] = make(again=now["target"] is None and "broken" in now)
            return make_handler(now["target"])
        except BrokenSession as e:  # the page says it and offers the backup; nothing is written until the modeller chooses
            now["broken"] = e
            print(f"board: {e}", flush=True)
            return broken_handler(e, editor_texts(project.cfg), lambda: setattr(server, "RequestHandlerClass", handler()))

    first = handler()
    server = HTTPServer((host, port), first)
    info = json.dumps({"pid": os.getpid(), "port": port, "host": host, "started": datetime.now().isoformat(timespec="seconds")})
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
        (d / LOCK).write_text(info)
    if stage is None:
        print(f"editor, phase 3 and phase 4: http://localhost:{port}/   (Ctrl+C to stop)", flush=True)
    else:
        print(f"{'outline' if stage == 'outline' else 'rooms'} editor: http://localhost:{port}/   "
              f"(session {dirs[stage] / 'session.json'}; Ctrl+C to stop)", flush=True)
    t0 = time.time()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        target = now["target"]
        if stage is None and target is not None:
            target.stop()
        for d in dirs.values():
            (d / LOCK).unlink(missing_ok=True)
        from bim2osm.status import record

        for st in dirs if target is not None else ():
            s = target if stage is not None else target.outline if st == "outline" else target.rooms
            ts = [x["t"] for x in s.s["steps"] if x.get("t", 0) >= t0] if s else []
            if stage is None and not ts:
                continue
            record(project.root, "board", t0, time.time(), stage=st, steps=len(ts), active_seconds=round(active_seconds(t0, ts)))


def broken_handler(broken: BrokenSession, texts, opened):
    """While a session cannot be read: one page that says so, names the latest readable backup and opens it only when the
    modeller asks (the broken file is kept as `session.broken-<time>.json`)."""
    import html

    def body(msg: str = "") -> bytes:
        b, e = broken.backup, html.escape
        return (f'<!doctype html><html lang="{texts.lang}"><head><meta charset="utf-8"><title>{e(texts("broken.title"))}</title><style>{css("board_app.css")}</style></head>'
                f'<body style="display:block;padding:40px"><div id="dlg" style="position:static;background:none;padding:0;display:block"><div class="box">'
                f'<h2 id="dlgt">{e(texts("broken.title"))}</h2><div id="dlgb"><p>{e(texts("broken.what"))}</p><p><code>{e(str(broken.path))}</code></p>'
                + (f'<p>{e(texts("broken.backup", steps=b["steps"], saved=b["saved"]))}</p><p><code>{e(b["path"])}</code></p><p>{e(texts("broken.keep"))}</p>'
                   if b else f'<p class="warn">{e(texts("broken.none"))}</p>')
                + (f'<pre class="err">{e(msg)}</pre>' if msg else "") + '</div><div id="dlgf">'
                + (f'<form method="post" action="/open-backup"><button class="main" id="open">{e(texts("broken.open"))}</button></form>' if b else "")
                + '</div></div></div></body></html>').encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, data: bytes, ctype: str = "text/html; charset=utf-8", **headers) -> None:
            self.send_response(code)
            for k, v in {"Content-Type": ctype, "Content-Length": str(len(data)), "Cache-Control": "no-store", **headers}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.startswith("/api/"):
                return self._send(409, json.dumps({"error": str(broken)}, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            return self._send(200, body())

        def do_POST(self):
            if self.path != "/open-backup" or not broken.backup:
                return self._send(409, json.dumps({"error": str(broken)}, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            kept = set_aside(broken.path)
            atomic.copy(Path(broken.backup["path"]), broken.path)
            print(f"board: opened {broken.backup['path']}; the broken file is {kept}", flush=True)
            opened()
            return self._send(303, b"", Location="/")

    return Handler


def _expand(session: Session, level: str, op: dict) -> list[dict]:
    """`add_vertical` with `copy_from: <level>` (and `kind: lift | stair | all`, or `rooms: [names]`): one
    `add_vertical` per vertical element of that level, with its rectangle. A vertical is a lift or a stair by its
    F1.1 programme row (source "vertical (F1.1 R-... Lift)": a type matching `space_types.from_programme.lift_type`
    is a lift); a vertical with no programme row is a lift when smaller than `lift_max_m2` (8 m2 by default).
    Other ops pass unchanged."""
    from shapely.geometry import box

    from bim2osm.naming import LIFT_TYPE, is_lift_type

    if op.get("op") != "add_vertical" or "copy_from" not in op:
        return [op]
    src = op["copy_from"]
    if src not in session.rooms:
        raise ValueError(f"copy_from: no level {src} in the session")
    pcfg = from_programme(session.project.cfg) or {}
    lift = float(pcfg.get("lift_max_m2", 8.0))

    def is_lift(z: dict, q) -> bool:
        m = re.fullmatch(r"vertical \((?:F1\.1|phase 2) R-\S+ (.+)\)", z.get("source") or "")
        return is_lift_type(m.group(1), pcfg.get("lift_type", LIFT_TYPE)) if m else q.area < lift
    kind, names = op.get("kind", "all"), op.get("rooms")
    out = []
    for z in session.rooms[src]:
        if not z["fixed"]:
            continue
        short = z["name"].split("_", 1)[-1]
        q = room_polygon(z)
        if names is not None and z["name"] not in names and short not in names:
            continue
        if names is None and kind in ("lift", "stair") and is_lift(z, q) != (kind == "lift"):
            continue
        if q.symmetric_difference(box(*q.bounds)).area > 1e-4:
            raise ValueError(f"copy_from {src}: {short} is not a rectangle; give its rect")
        out.append({"op": "add_vertical", "rect": [round(v, 4) for v in q.bounds],
                    "levels": op.get("levels") or [level], "copied_from": f"{src} {short}"})
    if not out:
        raise ValueError(f"copy_from {src}: no vertical element of kind {kind!r}")
    return out


def apply_steps(project, steps_file: Path, reopen: bool = False, stage: str | None = None) -> dict:
    """Agent steps from a YAML file into the editor session: refused while the editor server
    holds the session; the session is backed up first (work/B/board/backups/<date>-before-steps-<name>.json);
    every step needs a `why`; an approved level is reopened only with `reopen` (and stays open); all steps
    or none (any error restores the backup). Writes the before | after image of each changed level
    (work/B/board/steps-<name>[-<level>].png; a file already named steps-… keeps its name). Returns {backup, steps, images, reopened, log}."""
    import shutil

    import yaml

    from bim2osm.review import before_after

    spec = yaml.safe_load(Path(steps_file).read_text(encoding="utf-8")) or {}
    stage = stage or spec.get("stage", "rooms")
    board_dir = schema_of(project.work) / ("board" if stage == "rooms" else "board-outline")
    held = running_server(board_dir)
    if held:
        raise RuntimeError(f"the editor server is running on this session (pid {held['pid']}, port {held['port']}): "
                           "stop it first; nothing was changed")
    steps = spec.get("steps") or []
    if not steps:
        raise ValueError(f"{steps_file}: no steps")
    for i, st in enumerate(steps, 1):
        if not st.get("level") or not st.get("ops") or not str(st.get("why", "")).strip():
            raise ValueError(f"step {i}: level, ops and why are required")
    session = Session(project, stage=stage)
    name = Path(steps_file).stem
    name = name if name.startswith("steps-") else f"steps-{name}"  # steps-NS1-lifts.yaml -> steps-NS1-lifts.png
    (session.dir / "backups").mkdir(exist_ok=True)
    backup = session.dir / "backups" / f"{datetime.now():%Y%m%d-%H%M%S}-before-{name}.json"
    shutil.copy2(session.path, backup)
    before = {lv: {z["name"]: room_polygon(z) for z in session.rooms[lv]} for lv in session.levels}
    envs_before = {lv: Polygon(session.envs[lv]) for lv in session.levels}
    reopened, log = [], []
    try:
        for st in steps:
            lv = st["level"]
            if lv not in session.rooms:
                raise ValueError(f"no level {lv} in the session")
            if session.s["approved"].get(lv):
                if not reopen:
                    raise ValueError(f"{lv} is approved: use --reopen to change it")
                session.approve(lv, False)
                reopened.append(lv)
            ops = [x for op in st["ops"] for x in _expand(session, lv, op)]
            log += [f"{lv}: {line}" for line in session.step(lv, ops, str(st["why"]).strip())]
    except Exception:
        atomic.copy(backup, session.path)
        raise
    images = {}
    changed = [lv for lv in session.levels if lv in {st["level"] for st in steps} or any(
        lv in op.get("levels", []) for st in steps for op in st["ops"])]
    for lv in changed:
        after = {z["name"]: room_polygon(z) for z in session.rooms[lv]}
        out = session.dir / (f"{name}.png" if len(changed) == 1 else f"{name}-{lv}.png")
        r = before_after(lv, before[lv], after, out, title=f"{lv}: before | after {Path(steps_file).name}",
                         envelope=Polygon(session.envs[lv]) if session.envs[lv] else envs_before[lv])
        images[lv] = {"image": str(r["image"]), "changed": r["changed"]}
    return {"backup": str(backup), "steps": len(steps), "images": images, "reopened": reopened, "log": log}



def clean_page(page, skip_widths: list[float]):
    """A copy of a plan page generated by `bim2osm ifcplan` without the overlays it draws for stage A (the
    storey outline and the vertical elements, recognised by their stroke widths): the editor's backdrop must
    show the building, not a previous answer. Paths and texts are replayed on a new page."""
    import pymupdf

    doc = pymupdf.open()
    new = doc.new_page(width=page.rect.width, height=page.rect.height)
    for g in page.get_drawings():
        if g.get("color") and any(abs((g.get("width") or 0) - w) < 1e-3 for w in skip_widths):
            continue
        sh = new.new_shape()
        for it in g["items"]:
            if it[0] == "l":
                sh.draw_line(it[1], it[2])
            elif it[0] == "re":
                sh.draw_rect(it[1])
            elif it[0] == "qu":
                sh.draw_quad(it[1])
            elif it[0] == "c":
                sh.draw_bezier(it[1], it[2], it[3], it[4])
        sh.finish(color=g.get("color"), fill=g.get("fill"), width=g.get("width") or 0,
                  closePath=bool(g.get("closePath")), even_odd=bool(g.get("even_odd")))
        sh.commit()
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            for sp in ln["spans"]:
                c = sp["color"]
                new.insert_text(sp["origin"], sp["text"], fontsize=sp["size"],
                                color=((c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255))
    return new


def programme_verticals(project) -> dict[str, list[tuple[str, list]]]:
    """The vertical elements the modeller approved in F1.1: every programme room read from a vertical IfcSpace
    (stairs, lifts; derived ones included, e.g. a lift the IFC has only in the basement), per storey, with its
    polygon. Empty when there is no approved programme (PDF and DWG routes): stage B's verticals are used."""
    from bim2osm.layout import programme_csv

    if not programme_csv(project) or not (plans_of(project.work) / "ifcplan" / "spaces.json").exists():
        return {}
    try:
        from bim2osm import programme

        res = programme.build(project)
    except ValueError as e:  # a programme entry the modeller must fix (e.g. programme.derived): said, not hidden
        print(f"board: WARNING the phase 2 programme cannot be read ({e}); phase 3 starts from the verticals of the schema",
              flush=True)
        return {}
    except Exception:  # noqa: BLE001 (no programme for this project: fall back to stage B)
        return {}
    out: dict[str, list] = {}
    for r in res["rows"]:
        if r.get("_kind") == "vertical":
            out.setdefault(r["_level"], []).append((f"{r['id']} {r['candidate_type']}", r["_poly"]))
    return out


def outline_verticals(dxf: Path, envelope: list, programme: list | None = None) -> list[tuple[str, Polygon]]:
    """The vertical elements of one storey as F2.1 starts them, [(label, polygon)] before any overlap is resolved: those
    of the approved F1.1 programme (`programme`: [(label, polygon)]) when there is one, else stage B's (layer
    B2O_VERTICAL, a face found on two storeys; label ""), made rectilinear, rounded to 1 mm and cut by the outline."""
    import ezdxf

    from bim2osm.schema import _clean, rectilinear

    env = Polygon(envelope)
    out = []
    src = ([(lab, Polygon(poly).buffer(0)) for lab, poly in programme] if programme else
           [("", Polygon([(float(x), float(y)) for x, y in e.get_points("xy")]).buffer(0))
            for e in ezdxf.readfile(dxf).modelspace().query("LWPOLYLINE[layer=='B2O_VERTICAL']")])
    for lab, q in src:
        if q.area > 0.01 and env.contains(q.representative_point()):
            q, _ = rectilinear(_clean(q), 0.35)  # same input on every storey -> same clean polygon per stack
            q = Polygon([(round(x, 3), round(y, 3)) for x, y in q.exterior.coords]).buffer(0)
            out.append((lab, q.intersection(env)))
    return out


def outline_start(dxf: Path, envelope: list, level: str, programme: list | None = None,
                  verticals: list | None = None, notes: list[str] | None = None) -> list[dict]:
    """F2.1 starting records of one storey: each vertical element as a fixed room `<level>_V<n>`, the rest of the
    outline as one room `<level>_R01` (with the verticals as holes when they are free-standing). The verticals are
    `verticals` ([(label, polygon)], e.g. snapped by `snap_start`) when given, else `outline_verticals` (the approved
    F1.1 programme when there is one, else stage B's). `notes`: one text per vertical added to its source (what the
    snap moved). Coordinates are rounded to 1 mm (no 0.1 mm noise that makes straight edges slanted)."""
    from shapely.ops import unary_union

    env = Polygon(envelope)
    pairs = verticals if verticals is not None else outline_verticals(dxf, envelope, programme)
    notes = list(notes) if notes else [""] * len(pairs)
    verts, labels = [q for _, q in pairs], [lab for lab, _ in pairs]
    order = sorted(range(len(verts)), key=lambda i: verts[i].area)  # a lift inside its staircase: the stair keeps the rest
    verts, labels, notes = [verts[i] for i in order], [labels[i] for i in order], [notes[i] for i in order]
    for i, q in enumerate(verts):
        for small in verts[:i]:
            if q.intersection(small).area > 0.01:
                q = q.difference(small)
        verts[i] = max(getattr(q, "geoms", [q]), key=lambda g: g.area)
    rest = env.difference(unary_union(verts)) if verts else env
    pieces = sorted(getattr(rest, "geoms", [rest]), key=lambda g: -g.area)
    for g in [g for g in pieces[1:] if g.area < LEFTOVER_M2]:  # closed in between a vertical and the facade: no room fits
        i = max(range(len(verts)), key=lambda i: verts[i].boundary.intersection(g.boundary).length)
        joined = unary_union([verts[i], g])
        if joined.geom_type == "Polygon" and verts[i].boundary.intersection(g.boundary).length > 0.01:
            verts[i] = Polygon([(round(x, 3), round(y, 3)) for x, y in joined.exterior.coords],
                               [h.coords for h in joined.interiors])
            notes[i] = "; ".join(x for x in (notes[i], f"took a leftover corner of {g.area:.1f} m²") if x)
            pieces.remove(g)

    def source(i):
        what = f"phase 2 {labels[i]}" if labels[i] else "energy schema"
        return f"vertical ({what}{'; ' + notes[i] if notes[i] else ''})"

    recs = [_rec({"name": f"V{i + 1}", "polygon": list(q.exterior.coords)[:-1], "fixed": True,
                  "holes": [list(h.coords)[:-1] for h in q.interiors], "source": source(i)}, level)
            for i, q in enumerate(verts)]
    for i, q in enumerate(pieces):
        recs.append(_rec({"name": f"R{i + 1:02d}", "polygon": list(q.exterior.coords)[:-1],
                          "holes": [list(h.coords)[:-1] for h in q.interiors], "source": "plate (phase 3)"}, level))
    return recs


LEFTOVER_M2 = 1.0  # a closed piece between a vertical and the outline smaller than this joins the vertical
SNAP_ON_M = 0.03  # an edge on a face of a drawn wall
SNAP_OUTLINE_M = 0.6  # an outline edge this close outward, with no wall face pair found
SNAP_OVERLAP = 0.5  # share of the vertical's edge an outline edge must run along (rule a, no face pair)
SNAP_WALL_OVERLAP = 0.3  # share of it an interior wall must run along (rule b): a lift or stair door breaks the strokes


def _ring_edges(poly: Polygon) -> list[dict] | None:
    """The edges of a vertical's outer ring (counter-clockwise, collinear points dropped): {"axis": "x" (an edge at
    x = c) | "y" | None (slanted), "c", "span", "n": +1/-1 outward along the axis, "line": (point, direction)}; None
    when the polygon cannot be snapped edge by edge (holes, pieces, too few edges)."""
    from shapely.geometry.polygon import orient

    if not isinstance(poly, Polygon) or poly.is_empty or poly.interiors:
        return None
    pts = list(orient(poly, 1.0).exterior.coords)[:-1]
    keep = []
    for i, b in enumerate(pts):
        a, c = pts[i - 1], pts[(i + 1) % len(pts)]
        if abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) > 1e-9:
            keep.append(b)
    if len(keep) < 4:
        return None
    out = []
    for i, a in enumerate(keep):
        b = keep[(i + 1) % len(keep)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        e = {"axis": None, "line": (a, (dx, dy))}
        if abs(dx) < 1e-6:
            e.update(axis="x", c=a[0], span=(min(a[1], b[1]), max(a[1], b[1])), n=1 if dy > 0 else -1)
        elif abs(dy) < 1e-6:
            e.update(axis="y", c=a[1], span=(min(a[0], b[0]), max(a[0], b[0])), n=-1 if dx > 0 else 1)
        out.append(e)
    return out


def _rebuild(edges: list[dict], coords: list[float | None]) -> Polygon | None:
    """The polygon whose edge i is edge i moved to coordinate `coords[i]` (None: not moved): each vertex is where its
    two edges' lines cross, so a slanted neighbour follows a moved orthogonal edge."""
    lines = []
    for e, c in zip(edges, coords, strict=True):
        (px, py), d = e["line"]
        if c is not None and e["axis"] == "x":
            px = c
        elif c is not None and e["axis"] == "y":
            py = c
        lines.append(((px, py), d))
    pts = []
    for i in range(len(lines)):
        (ax, ay), (adx, ady) = lines[i - 1]
        (bx, by), (bdx, bdy) = lines[i]
        den = adx * bdy - ady * bdx
        if abs(den) < 1e-12:
            return None
        t = ((bx - ax) * bdy - (by - ay) * bdx) / den
        pts.append((round(ax + t * adx, 3), round(ay + t * ady, 3)))
    q = Polygon(pts)
    return q if q.is_valid and q.area > 0.01 else None


def _overlap(span, intervals) -> float:
    """Length of `span` covered by the union of `intervals`."""
    got, end = 0.0, span[0]
    for a, b in sorted(intervals):
        a, b = max(a, end), min(b, span[1])
        if b > a:
            got += b - a
            end = b
    return got


def _outline_edges(env: Polygon) -> list[tuple[str, float, tuple]]:
    out = []
    for ring in [env.exterior, *env.interiors]:
        for a, b in itertools.pairwise(ring.coords):
            if abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) > 1e-6:
                out.append(("x", a[0], (min(a[1], b[1]), max(a[1], b[1]))))
            elif abs(a[1] - b[1]) < 1e-6 and abs(a[0] - b[0]) > 1e-6:
                out.append(("y", a[1], (min(a[0], b[0]), max(a[0], b[0]))))
    return out


def snap_edge(e: dict, outline: list, walls: list[dict]) -> tuple[float | None, str | None]:
    """Where one orthogonal edge of a vertical goes, with its outward normal: (a) to the outline when it lies on
    the inner face of a wall whose outer face is the outline, or, with no such face pair, when a parallel outline
    edge lies outward within `SNAP_OUTLINE_M` along at least `SNAP_OVERLAP` of it; (b) else to the axis of the
    interior wall on whose face it lies (`SNAP_ON_M`) with the wall outward, the wall running along at least
    `SNAP_WALL_OVERLAP` of it; (c) else it stays. Returns (coordinate, "outline" | "axis") or (None, None)."""
    if e["axis"] is None:
        return None, None
    c, n, span = e["c"], e["n"], e["span"]
    length = span[1] - span[0]
    if length <= 1e-6:
        return None, None
    par = [(oc, osp) for ax, oc, osp in outline if ax == e["axis"]]
    if any(abs(oc - c) <= SNAP_ON_M and _overlap(span, [osp]) > 0 for oc, osp in par):
        return None, None  # already on the outline
    mine = [w for w in walls if w["axis"] == e["axis"]]
    for w in mine:  # (a) the inner face of an envelope wall
        lo, hi = w["faces"]
        inner, outer = (lo, hi) if n > 0 else (hi, lo)
        if abs(inner - c) > SNAP_ON_M or _overlap(span, [w["span"]]) <= 0:
            continue
        for oc, osp in par:
            if abs(oc - outer) <= SNAP_ON_M and (oc - c) * n > 0 and _overlap(span, [osp]) > 0:
                return round(oc, 3), "outline"
    near = [(abs(oc - c), oc) for oc, osp in par
            if 0 < (oc - c) * n <= SNAP_OUTLINE_M and _overlap(span, [osp]) >= SNAP_OVERLAP * length]
    if near:
        return round(min(near)[1], 3), "outline"
    axes: dict[float, list] = {}
    for w in mine:  # (b) a face of an interior wall, the wall outward
        lo, hi = w["faces"]
        inner = lo if n > 0 else hi
        if abs(inner - c) <= SNAP_ON_M and (w["c"] - c) * n > 0:
            axes.setdefault(w["c"], []).append(tuple(w["span"]))
    best = max(((_overlap(span, iv), ax) for ax, iv in axes.items()), default=None)
    if best and best[0] >= SNAP_WALL_OVERLAP * length:
        return round(best[1], 3), "axis"
    return None, None


def _snap_one(q: Polygon, outline: list, walls: list[dict]):
    """(edges, [(coordinate, kind)] per edge) of one vertical, or (None, why) when it is left as it is."""
    edges = _ring_edges(q)
    if edges is None:
        return None, "has holes or is not one simple polygon"
    return edges, [snap_edge(e, outline, walls) for e in edges]


def _stacks(levels: list[str], raw: dict[str, list]) -> list[dict[str, int]]:
    """The verticals that stack, one-to-one: storey by storey (bottom up) each vertical joins the group it overlaps best
    (IoU >= 0.9 against any member, before snapping) that has none of that storey yet; two verticals of one storey are
    never in one group. Returns [{level: index}]."""
    groups: list[dict[str, int]] = []
    iou = lambda P, Q: P.intersection(Q).area / max(P.union(Q).area, 1e-9)
    for lv in levels:
        cands = sorted(((max(iou(q, raw[ml][mi][1]) for ml, mi in g.items()), gi, i)
                        for gi, g in enumerate(groups) for i, (_, q) in enumerate(raw[lv])), reverse=True)
        used_g, used_i = set(), set()
        for v, gi, i in cands:
            if v >= 0.9 and gi not in used_g and i not in used_i:
                groups[gi][lv] = i
                used_g.add(gi)
                used_i.add(i)
        groups += [{lv: i} for i in range(len(raw[lv])) if i not in used_i]
    return groups


def _inside(edges: list[dict], coords: list, env: Polygon) -> Polygon | None:
    """The polygon of `edges` moved to `coords` when it is valid and inside the outline, else None."""
    new = _rebuild(edges, coords)
    return new if new is not None and new.buffer(0.01).within(env.buffer(0.02)) else None


def snap_start(levels: list[str], envs: dict, raw: dict[str, list], walls: dict[str, list]) -> tuple[dict, dict]:
    """Phase D, D2: the verticals of a new F2.1 session snapped to the outline and to wall axes (`snap_edge`), then a
    stack vote: the verticals of one stack (`_stacks`) take for each edge the mode of the snapped values (ties: the
    lowest storey's), so a stack keeps one polygon; an edge whose voted value would make the polygon invalid or
    outside the outline on any storey of the stack is not voted (each storey keeps its own value). A snap that makes two
    verticals of a storey overlap more than before (a lift nested in its stair may grow inside it) is undone for the
    smaller one, on its whole stack. `raw` {level: [(label, polygon)]} (`outline_verticals`), `walls` {level:
    `wall_pairs`}. Returns ({level: {"verticals": [(label, polygon)], "notes": [text]}}, {level: [{label, moved:
    {"outline": n, "axis": n, "stack": n}, note}]})."""
    from collections import Counter

    env = {lv: Polygon(envs[lv]) for lv in levels}
    snap = {}
    for lv in levels:
        outline = _outline_edges(env[lv])
        snap[lv] = [_snap_one(q, outline, walls.get(lv, [])) for _, q in raw[lv]]
    members = [(lv, i) for lv in levels for i in range(len(raw[lv]))]
    final = {m: (list(snap[m[0]][m[1]][1]) if snap[m[0]][m[1]][0] is not None else None) for m in members}
    groups = _stacks(levels, raw)
    group_of = {(lv, i): gi for gi, g in enumerate(groups) for lv, i in g.items()}
    skipped: dict = {}  # member -> storeys where a voted edge would not hold
    coords = lambda m: [c for c, _ in final[m]]
    for g in groups:
        ms = [(lv, i) for lv, i in g.items() if final[(lv, i)] is not None]
        if len(ms) < 2:
            continue
        ref = snap[ms[0][0]][ms[0][1]][0]
        match = {}  # member -> its edge index for each edge of the reference
        for m in ms:
            edges = snap[m[0]][m[1]][0]
            if len(edges) != len(ref):
                continue
            idx = []
            for r in ref:
                cand = [j for j, e in enumerate(edges) if e["axis"] == r["axis"] and r["axis"] is not None
                        and e["n"] == r["n"] and abs(e["c"] - r["c"]) <= 0.3]
                idx.append(min(cand, key=lambda j, r=r: abs(edges[j]["c"] - r["c"])) if cand else None)
            if None not in idx and len(set(idx)) == len(idx):
                match[m] = idx
        if len(match) < 2:
            continue
        for k, r in enumerate(ref):
            if r["axis"] is None:
                continue
            vals = []
            for m, idx in match.items():
                e, (c, kind) = snap[m[0]][m[1]][0][idx[k]], final[m][idx[k]]
                vals.append((round(c if c is not None else e["c"], 3), kind))
            count = Counter(v for v, _ in vals)
            top = max(count.values())
            mode = next(v for v, _ in vals if count[v] == top)  # members are in storey order: ties to the lowest
            kind = next((kd for v, kd in vals if v == mode and kd), None)
            trial, bad = {}, []
            for m, idx in match.items():
                e = snap[m[0]][m[1]][0][idx[k]]
                t = list(final[m])
                if t[idx[k]][1] == "outline" and kind != "outline":
                    trial[m] = t  # S20: on this storey the facade is right behind it: it reaches the outline here only
                    continue
                t[idx[k]] = (None, None) if abs(mode - e["c"]) < 1e-6 else (mode, kind)
                trial[m] = t
                edges = snap[m[0]][m[1]][0]
                if (_inside(edges, [c for c, _ in t], env[m[0]]) is None
                        and _inside(edges, coords(m), env[m[0]]) is not None):
                    bad.append(m[0])
            if bad:
                for m in match:
                    skipped.setdefault(m, set()).update(bad)
                continue
            final.update(trial)
    poly, why = {}, {}
    for m in members:
        if final[m] is None:
            why[m] = f"not snapped: {snap[m[0]][m[1]][1]}"
            continue
        poly[m] = _inside(snap[m[0]][m[1]][0], coords(m), env[m[0]])
        if poly[m] is None:
            why[m] = "not snapped: the moved edges do not make a valid polygon inside the outline"
    def clash(Ra, Rb, Na, Nb) -> bool:
        """The snapped pair overlaps more than the raw pair (a lift nested in its stair: it must stay inside)."""
        small, big, ns, nb = (Ra, Rb, Na, Nb) if Ra.area <= Rb.area else (Rb, Ra, Nb, Na)
        if small.buffer(-0.01).within(big):
            return not ns.buffer(-0.01).within(nb)
        return Na.intersection(Nb).area > Ra.intersection(Rb).area + 0.01

    for _ in range(len(members) + 1):  # undo a snap that makes two verticals of a storey overlap more than before
        undo = None
        for lv in levels:
            for i, j in itertools.combinations(range(len(raw[lv])), 2):
                a, b = (lv, i), (lv, j)
                Ra, Rb = raw[lv][i][1], raw[lv][j][1]
                Na, Nb = poly.get(a) or Ra, poly.get(b) or Rb
                if not clash(Ra, Rb, Na, Nb):
                    continue
                first, second = (a, b) if Ra.area <= Rb.area else (b, a)  # the smaller first, if that alone is enough
                if poly.get(first) is None or clash(Ra, Rb, *((Ra, Nb) if first == a else (Na, Rb))):
                    first, second = second, first
                undo, other = first, raw[lv][second[1]][0] or f"V{second[1] + 1}"
                break
            if undo:
                break
        if not undo:
            break
        for ml, mi in groups[group_of[undo]].items():  # the whole stack, so it stays one polygon
            if poly.get((ml, mi)) is not None:
                poly[(ml, mi)] = None
                why[(ml, mi)] = f"not snapped: would overlap {other}" + (f" on {undo[0]}" if ml != undo[0] else "")
    out, report = {}, {}
    for lv in levels:
        verts, notes, rep = [], [], []
        for i, (lab, q) in enumerate(raw[lv]):
            m = (lv, i)
            moved = {"outline": 0, "axis": 0, "stack": 0}
            if poly.get(m) is None:
                note = why[m]
            else:
                for c, kind in final[m]:
                    if c is not None:
                        moved[kind or "stack"] += 1
                note, q = _moved_note(moved), (poly[m] if any(moved.values()) else q)
                if m in skipped:
                    n_note = f"stack vote not applied where it would make an invalid polygon on {', '.join(sorted(skipped[m]))}"
                    note = f"{note}; {n_note}" if note else n_note
            verts.append((lab, q))
            notes.append(note)
            rep.append({"label": lab, "moved": moved, "note": note})
        out[lv] = {"verticals": verts, "notes": notes}
        report[lv] = rep
    return out, report


def _moved_note(moved: dict) -> str:
    """"2 edges to outline, 2 to wall axes": what the snap moved in one vertical ("stack": an edge set by the vote of
    its stack to a value snapped on another storey)."""
    parts = []
    for key, what in (("outline", "to outline"), ("axis", "to wall axes"), ("stack", "to the stack's value")):
        n = moved.get(key, 0)
        if n:
            parts.append(f"{n} {what}" if parts else f"{n} edge{'s' * (n != 1)} {what}")
    return ", ".join(parts)


def snap_image(levels: list[str], envs: dict, raw: dict, snapped: dict, out: Path) -> Path | None:
    """`verticals-snap.png`: before | after the snap, one pair of panels per group of storeys with the same change
    (a stack drawn once), stacked; None when nothing moved."""
    import tempfile

    from PIL import Image

    from bim2osm.review import before_after

    groups: dict = {}
    for lv in levels:
        before = {f"{lv}_{lab or f'V{i + 1}'}": q for i, (lab, q) in enumerate(raw[lv])}
        after = {f"{lv}_{lab or f'V{i + 1}'}": q for i, (lab, q) in enumerate(snapped[lv]["verticals"])}
        if all(before[k].equals(after[k]) for k in before):
            continue
        key = (json.dumps(_round(Polygon(envs[lv]).exterior.coords)),
               tuple((json.dumps(_round(a.exterior.coords)), json.dumps(_round(b.exterior.coords)))  # labels differ per storey
                     for (_, a), (_, b) in zip(raw[lv], snapped[lv]["verticals"], strict=True)))
        groups.setdefault(key, []).append((lv, before, after))
    if not groups:
        return None
    ims = []
    with tempfile.TemporaryDirectory(prefix="bim2osm-snap-") as tmp:
        for j, items in enumerate(groups.values()):
            lv, before, after = items[0]
            names = [x[0] for x in items]
            where = names[0] if len(names) == 1 else f"{names[0]}–{names[-1]} ({len(names)} storeys)" if \
                [levels.index(n) for n in names] == list(range(levels.index(names[0]), levels.index(names[-1]) + 1)) \
                else ", ".join(names)
            r = before_after(lv, before, after, Path(tmp) / f"{j}.png", envelope=Polygon(envs[lv]),
                             title=f"{where}: verticals before | after the snap to outline and wall axes (phase 3 start)")
            ims.append(Image.open(r["image"]).copy())
    w = max(im.width for im in ims)
    canvas = Image.new("RGB", (w, sum(im.height for im in ims)), "white")
    y = 0
    for im in ims:
        canvas.paste(im, (0, y))
        y += im.height
    canvas.save(out)
    return out


def freeze_outlines(session: Session) -> dict:
    """F2.1 result: for every approved storey whose outline the modeller changed (or where patios were
    declared), write work/B/<level>-envelope.json into the project, so `bim2osm schema` and the F2.2
    rooms editor start from it. A previous file is backed up in the session folder first."""
    if session.stage != "outline":
        raise ValueError("freezing outlines is the result of the phase 3 tab of the editor (--stage outline)")
    written, unchanged, pending = {}, [], []
    for lv in session.levels:
        if not session.s["approved"].get(lv):
            pending.append(lv)
            continue
        verts = [{"name": z["name"], "polygon": z["polygon"], **({"holes": z["holes"]} if z.get("holes") else {}),
                  "area": z["area"], "source": z.get("source", "")}
                 for z in session.rooms[lv] if z["fixed"]]  # the stack as approved (added, removed, moved, only_here)
        atomic.write_text(session.out / f"{lv}-verticals.json", json.dumps(
            {"level": lv, "source": "board session (phase 3)", "session_created": session.s["created"],
             "verticals": verts}, indent=1, ensure_ascii=False))
        rec = edited_envelope(session, lv)
        f = session.out / f"{lv}-envelope.json"
        if rec is None:
            unchanged.append(lv)
            continue
        if f.exists():
            (session.dir / "backups").mkdir(exist_ok=True)
            (session.dir / "backups" / f"{lv}-envelope-{datetime.now():%Y%m%d-%H%M%S}.json").write_text(f.read_text())
        atomic.write_text(f, json.dumps(rec, indent=1, ensure_ascii=False))
        written[lv] = {k: rec[k] for k in ("area_A", "area_auto_b", "area_edited", "max_offset_m", "steps")}
    return {"written": written, "unchanged": unchanged, "not_approved": pending}


# ---------------------------------------------------------------- integration (F2 -> F3)

def integrated_rooms(session) -> tuple[dict[str, dict[str, Polygon]], list[dict]]:
    """The rooms of a session as integration takes them: patios out, strips between storeys closed; with the log."""
    from bim2osm.rooms import fix_strips

    polys = {lv: {z["name"]: room_polygon(z) for z in session.rooms[lv] if not z.get("outdoor")} for lv in session.levels}
    sf = session.project.cfg.get("strips_fix", {})
    strips = fix_strips(list(session.levels), polys, {lv: {z["name"] for z in session.rooms[lv] if z["fixed"]} for lv in session.levels},
                        {lv: Polygon(session.envs[lv]) for lv in session.levels},
                        float(sf.get("max_gap", 0.15)), float(sf.get("max_change", 0.05))) if sf.get("enabled", True) else []
    return polys, strips


def air_wall_pairs(session, polys: dict[str, dict[str, Polygon]]) -> list[list[str]]:
    """Air walls: the pairs of rooms whose shared edge lies on a cut drawn as air wall."""
    from shapely.geometry import LineString

    walls = []
    for lv in session.levels:
        for line in session.air_walls(lv):
            band = LineString(line).buffer(0.05)
            names = sorted(polys.get(lv, {}))
            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    shared = polys[lv][a].boundary.intersection(polys[lv][b].boundary)
                    if shared.length > 0.2 and shared.intersection(band).length >= 0.5 * shared.length and [a, b] not in walls:
                        walls.append([a, b])
    return walls


def same_place_labels(before: dict[str, Polygon], after: dict[str, Polygon], after_labels: dict[str, str],
                      min_iou: float = 0.5) -> dict[str, dict[str, str | None]]:
    """Labels of a before | after image by final code: each room after by its own; a room before by the code of the room
    after that occupies the same place (IoU >= `min_iou`), else None (the image shows only its area)."""
    out_before = {}
    for n, p in before.items():
        best, code = 0.0, None
        for m, q in after.items():
            if not p.intersects(q):
                continue
            iou = p.intersection(q).area / max(p.union(q).area, 1e-9)
            if iou > best:
                best, code = iou, after_labels.get(m)
        out_before[n] = code if best >= min_iou else None
    return {"before": out_before, "after": dict(after_labels)}


def integrate(session: Session, target: Path) -> dict:
    """Write an approved editor session into a copy of the project, ready for stage C (`bim2osm schema`):
    each level's rooms as `work/B/<level>-rooms.dxf` (names renumbered like the pipeline: vertical
    elements first, then reading order), the stage-A plan, inputs and openings copied, and project.json
    without `rooms_ops`, with the room ids it names (air boundaries, space type overrides) carried over
    to the room that now occupies the same place (IoU >= 0.5). The source project is never written.
    One visible name: every room gets its final code, numbered as the compile numbers it
    (`naming.room_codes`); the map session id -> integrated id -> code is written as `room-names.json` in the session
    folder and in the copy's work/B (`bim2osm.room_names`), and the before | after images name rooms by that code."""
    import shutil

    import ezdxf
    from shapely.ops import unary_union

    from bim2osm.rooms import reading_order

    src_root = session.project.root
    target = Path(target)
    if target.resolve() == src_root.resolve():
        raise ValueError("the target must be a copy, not the source project")
    for lv in session.levels:
        if not session.s["approved"].get(lv):
            raise ValueError(f"{lv} is not approved in the editor")
        if any(z.get("void") for z in session.rooms[lv]):
            raise ValueError(f"{lv} has unassigned area")
    tw = Layout(target, session.project.layout.format).work  # the copy keeps the source's layout format
    (schema_of(tw)).mkdir(parents=True, exist_ok=True)
    tin = Layout(target, session.project.layout.format).inputs
    shutil.copytree(session.project.layout.inputs, tin, dirs_exist_ok=True)
    shutil.copytree(plans_of(session.project.work), plans_of(tw), dirs_exist_ok=True)
    for lv in session.levels:
        f = session.out / f"{lv}-openings.json"
        if f.exists():
            shutil.copy2(f, schema_of(tw) / f.name)

    renamed: dict[str, dict[str, str]] = {}
    new_polys: dict[str, dict[str, Polygon]] = {}
    edited_envs = {}
    for lv in session.levels:  # an edited outline or a patio -> work/B/<level>-envelope.json, read by stage C
        rec = edited_envelope(session, lv)
        if rec is not None:
            (schema_of(tw) / f"{lv}-envelope.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False))
            edited_envs[lv] = rec
    from bim2osm.layout import programme_csv

    prog = programme_csv(session.project) if from_programme(session.project.cfg) is not None else None
    if prog:  # the approved programme (F1.1) names and types the spaces of the copy
        (target / prog).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_root / prog, target / prog)
    for f in session.out.glob("*-envelope.json"):  # outlines frozen in F2.1 (and own plates): stage C reads them
        if not (schema_of(tw) / f.name).exists():
            shutil.copy2(f, schema_of(tw) / f.name)
    for key, ring in session.plates.items():  # a volume apart whose edge was moved to the line of the rooms
        if ring != session.s["start_plates"][key]:
            f = schema_of(tw) / f"{key}-envelope.json"
            rec = json.loads(f.read_text()) if f.exists() else {"level": key, "holes": [], "patios": []}
            f.write_text(json.dumps({**rec, "polygon": ring, "area_edited": round(Polygon(ring).area, 2), "source": "board session (rooms)",
                                     "why": "edge moved to the line of the rooms in the rooms editor (phase 4)"}, indent=1, ensure_ascii=False))
    for f in session.out.glob("*-verticals.json"):
        shutil.copy2(f, schema_of(tw) / f.name)
    # the previous integration of this session, read before it is overwritten: the configuration names rooms by their
    # integrated id or final code, which mean the rooms of that integration
    from bim2osm import room_names

    prev_map = room_names.read(schema_of(tw))
    if prev_map is None or prev_map.get("session_key") != room_names.session_key(session.s):
        prev_map = None
    prev_rooms: dict[str, dict[str, Polygon]] = {}
    for lv in session.levels:
        f = schema_of(tw) / f"{lv}-rooms.json"
        if prev_map is not None and f.exists():
            try:
                rec = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            same = {e["session"]: e["integrated"] for e in (prev_map.get("levels") or {}).get(lv, [])}
            # rooms and map of one integration: the same integration_id (files written before it: the same renaming)
            one = rec.get("integration_id") == prev_map.get("integration_id") if "integration_id" in rec \
                else "integration_id" not in prev_map and rec.get("renamed") == same
            if rec.get("source") == "board session" and one:
                prev_rooms[lv] = {z["name"]: room_polygon(z) for z in rec.get("rooms", [])}
    known_map = prev_map  # names of this session's last integration: never read as stage-B ids, even if not trusted
    if prev_map is not None and set(prev_rooms) != {lv for lv in session.levels if (prev_map.get("levels") or {}).get(lv)}:
        prev_map, prev_rooms = None, {}  # one storey of another integration: none is trusted
    integration_id = uuid.uuid4().hex
    # strips left between storeys: closed here by the engine's own edge move, every one reported
    polys, strips = integrated_rooms(session)
    (schema_of(tw) / "strips-fixed.json").write_text(json.dumps(strips, indent=1, ensure_ascii=False))
    for lv in session.levels:
        recs = [z for z in session.rooms[lv] if not z.get("outdoor")]  # a patio is a hole of the outline, not a room
        recs = [{**z, "polygon": [list(c) for c in polys[lv][z["name"]].exterior.coords[:-1]],
                 "holes": [[list(c) for c in h.coords[:-1]] for h in polys[lv][z["name"]].interiors]} for z in recs]
        fixed = [z for z in recs if z["fixed"]]
        others = [z for z in recs if not z["fixed"]]
        by_wkt = {room_polygon(z).wkt: z for z in others}
        ordered = fixed + [by_wkt[p.wkt] for p in reading_order([room_polygon(z) for z in others])]
        env = session.envs[lv]
        doc = ezdxf.new("R2010", setup=True)
        doc.units = ezdxf.units.M
        doc.layers.add("B2O_ENVELOPE", color=1)
        doc.layers.add("B2O_ROOMS", color=5)
        msp = doc.modelspace()
        msp.add_lwpolyline(env, close=True, dxfattribs={"layer": "B2O_ENVELOPE"})
        for h in edited_envs.get(lv, {}).get("holes", []):
            msp.add_lwpolyline(h, close=True, dxfattribs={"layer": "B2O_ENVELOPE"})
        renamed[lv], new_polys[lv] = {}, {}
        for i, z in enumerate(ordered):
            name = f"{lv}_R{i + 1:02d}"
            q = room_polygon(z)
            renamed[lv][z["name"]] = name
            new_polys[lv][name] = q
            msp.add_lwpolyline(z["polygon"], close=True, dxfattribs={"layer": "B2O_ROOMS"})
            msp.add_text(name, height=0.3, dxfattribs={"layer": "B2O_ROOMS"}).set_placement(
                q.representative_point().coords[0], align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
        doc.saveas(schema_of(tw) / f"{lv}-rooms.dxf")
        cover = unary_union(list(new_polys[lv].values()))
        outline = Polygon(env, edited_envs.get(lv, {}).get("holes", []))
        (schema_of(tw) / f"{lv}-rooms.json").write_text(json.dumps({
            "level": lv, "source": "board session", "integration_id": integration_id, "renamed": renamed[lv],
            "rooms": [{"name": n, "polygon": [list(c) for c in q.exterior.coords[:-1]],
                       **({"holes": [[list(c) for c in h.coords[:-1]] for h in q.interiors]} if q.interiors else {}),
                       "area": round(q.area, 2), "fixed": any(renamed[lv][z["name"]] == n for z in fixed)}
                      for n, q in new_polys[lv].items()],  # same records as the pipeline's <level>-rooms.json
            "coverage": round(cover.intersection(outline).area / outline.area, 4)}, indent=1, ensure_ascii=False))

    # one visible name: the final code of every room, numbered as the compile numbers it (naming), and the
    # map session id -> integrated id -> code in the session folder and in the copy (bim2osm.room_names)
    from bim2osm.naming import room_codes

    codes = {lv: room_codes(session.project.cfg, lv, new_polys[lv]) for lv in session.levels}
    names_map = room_names.build(session.s, datetime.now().isoformat(timespec="seconds"), renamed, codes,
                                 {lv: session.rooms[lv] for lv in session.levels})
    names_map["integration_id"] = integration_id
    room_names.write(names_map, session.dir, schema_of(tw))
    from bim2osm.review import before_after

    images = {}
    for lv in session.levels:  # automatic proposal | approved session, per storey that changed, by final code
        start = {z["name"]: room_polygon(z) for z in session.s["start"].get(lv, []) if not z.get("outdoor")}
        after = {sid: codes[lv][renamed[lv][sid]] for sid in polys[lv]}
        r = before_after(lv, start, polys[lv], schema_of(tw) / "board-integrate" / f"{lv}-before-after.png",
                         focus="all", title=f"{lv}: automatic proposal | approved in the editor",
                         envelope=Polygon(session.envs[lv]), labels=same_place_labels(start, polys[lv], after))
        if r["changed"]:
            images[lv] = str(r["image"])
        elif not session.project.layout.v1:  # format 1 keeps it: the F2.2 package shows every storey's rooms
            r["image"].unlink()

    # room ids named in the configuration: to the room now in the same place
    def carry(old: str) -> str | None:
        """The room now in the place of `old`: an integrated id or final code of the previous integration of this
        session (its rooms in the copy), else a room id of stage B (`work/B/<level>-rooms.json`, the meaning before the
        editor); unknown -> None (dropped and reported, never an error)."""
        hit = room_names.resolve(old, prev_map, "integrated") if prev_map is not None else None
        p = prev_rooms.get(hit["level"], {}).get(hit["integrated"]) if hit else None
        if p is not None:
            lv = hit["level"]
        elif known_map is not None and room_names.resolve(old, known_map, "integrated"):
            return None  # a name of the last integration whose rooms are not trusted: dropped, not taken as stage B
        else:
            lv = str(old).split("_", 1)[0]
            f = session.out / f"{lv}-rooms.json"
            if lv not in new_polys or not f.exists():
                return None
            z = next((r for r in json.loads(f.read_text())["rooms"] if r["name"] == old), None)
            if z is None:
                return None
            p = room_polygon(z)
        if lv not in new_polys or not new_polys[lv]:
            return None
        best = max(new_polys[lv].items(), key=lambda kv: p.intersection(kv[1]).area / p.union(kv[1]).area)
        return best[0] if p.intersection(best[1]).area / p.union(best[1]).area >= 0.5 else None

    cfg = json.loads(json.dumps(session.project.cfg))
    cfg.pop("rooms_ops", None)
    cfg["compile_step"] = cfg.get("integrated_step", "C6")  # the copy compiles the rooms (+ openings, names, types)
    carried, dropped = {}, []
    if cfg.get("air_boundaries", {}).get("floors_of"):
        new = []
        for old in cfg["air_boundaries"]["floors_of"]:
            n = carry(old)
            (new.append(n), carried.__setitem__(old, n)) if n else dropped.append(old)
        cfg["air_boundaries"]["floors_of"] = new
    if cfg.get("space_types", {}).get("overrides"):
        new, sources = {}, {}
        for old, kind in cfg["space_types"]["overrides"].items():
            n = carry(old)
            if n:
                sources.setdefault(n, []).append((old, kind))
            else:
                dropped.append(old)
        for n, src in sources.items():
            if len({k for _, k in src}) > 1:  # two overrides now on one room with different types: neither wins
                dropped += [f"{o} (type conflict on {n})" for o, _ in src]
            else:
                new[n] = src[0][1]
                carried.update({o: n for o, _ in src})
        cfg["space_types"]["overrides"] = new
    walls = air_wall_pairs(session, new_polys)
    for pair in cfg.get("air_boundaries", {}).get("walls_between") or []:  # configured pairs join the editor's air walls
        both = [carry(r) for r in pair]
        lv = both[0].split("_", 1)[0] if all(both) else None
        shared = new_polys[lv][both[0]].boundary.intersection(new_polys[lv][both[1]].boundary).length \
            if lv and both[0] != both[1] and all(b in new_polys.get(lv, {}) for b in both) else 0.0
        if shared > 0.2:  # the two rooms still share a wall (as air_wall_pairs), else schema.air_walls would fail
            carried.update({o: n for o, n in zip(pair, both)})
            if sorted(both) not in [sorted(w) for w in walls]:
                walls.append(both)
        else:
            dropped.append(" | ".join(map(str, pair)))
    if walls:
        cfg.setdefault("air_boundaries", {})["walls_between"] = walls
    elif cfg.get("air_boundaries", {}).get("walls_between"):
        cfg["air_boundaries"].pop("walls_between")
    cfg["board_session"] = {"source": str(src_root), "steps": len(session.s["steps"]),
                            "session_created": session.s["created"], "integrated": datetime.now().isoformat(timespec="seconds"),
                            "carried_ids": carried, "dropped_ids": dropped,
                            "why": "rooms edited and approved in the rooms editor (phase 4); the compile uses them as they are"}
    Layout(target, session.project.layout.format).config.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
    cfg["board_session"]["edited_outlines"] = sorted(edited_envs)
    Layout(target, session.project.layout.format).config.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
    from bim2osm.lists import plan_free
    from bim2osm.naming import programme_check

    net_b = {}
    for lv in session.levels:  # net to net: free area between the drawn walls inside each room
        try:
            free = plan_free(session.project, lv, unary_union(list(new_polys[lv].values())))
        except (OSError, KeyError, ValueError):
            continue
        net_b.update({rid: free.intersection(q).area for rid, q in new_polys[lv].items()})
    apart = {k: (p["level"], Polygon(session.plates[k])) for k, p in session.plates0.items()}  # a volume apart is one room
    programme = programme_check(session.project, {rid: (lv, q) for lv in session.levels for rid, q in new_polys[lv].items()} | apart,
                                net_b=net_b or None)
    return {"target": str(target), "levels": {lv: len(new_polys[lv]) for lv in session.levels}, "programme": programme,
            "strips": {"fixed": sum(e["fixed"] for e in strips), "kept": [e for e in strips if not e["fixed"]]},
            "carried": carried, "dropped": dropped, "images": images,
            "names": {iid: c for lv in session.levels for iid, c in codes[lv].items()},
            "edited_outlines": {lv: {k: r[k] for k in ("area_auto_b", "area_edited", "max_offset_m", "steps")}
                                for lv, r in edited_envs.items()}}


def programme_line(r: dict) -> str | None:
    """The programme line of an integration (rooms vs the F1.1 programme); None without a programme."""
    if not r.get("programme", {}).get("available"):
        return None
    from bim2osm.naming import programme_summary

    return programme_summary(r["programme"], r.get("names"))


def integrate_lines(r: dict) -> list[str]:
    """What `board --integrate` prints about an integration (also the log of Close F2.2 in the editor)."""
    p = programme_line(r)
    return ([f"   {p}"] if p else []) + [f"   {lv}: automatic proposal | approved -> {img}" for lv, img in r.get("images", {}).items()] + [
        f"integrated -> {r['target']}: rooms per level {r['levels']}; ids carried {r['carried']}"
        + (f"; ids dropped {r['dropped']}" if r["dropped"] else ""),
        f"strips between storeys closed: {r['strips']['fixed']}; kept: {len(r['strips']['kept'])}"
        + "".join(f"\n   kept {k['between']} {k['axis']} {k['lines']} ({k['gap_cm']} cm): {k['why']}" for k in r["strips"]["kept"])]


def edited_envelope(session: Session, level: str, force: bool = False) -> dict | None:
    """The outline of an approved storey when the modeller changed it in the editor (moved edges/corners)
    or declared patios inside it; None when it is still the automatic outline B. Patios become holes;
    a patio touching the outline reshapes it instead. Measured against the automatic B and plan A, so the
    change is recorded as a simplification (S-) and stage C uses it as it is (no re-schematizing)."""
    from shapely.ops import unary_union

    start = session.s["start_envelopes"][level]
    env = _round(session.envs[level])
    patios = [room_polygon(z) for z in session.rooms[level] if z.get("outdoor")]
    if env == start and not patios and not force:
        return None
    outline = Polygon(env)
    if patios:
        outline = outline.difference(unary_union(patios).buffer(0))
        if outline.geom_type != "Polygon":
            raise ValueError(f"{level}: the patios split the outline in pieces")
    steps = [st["seq"] for st in session.s["steps"]
             if (st["level"] == level and any(o["op"] in ENVELOPE_OPS + OUTLINE_OPS + ("mark_outdoor", "unmark_outdoor")
                                              for o in st["ops"]))
             or any(lk["level"] == level and any(o["op"] in ENVELOPE_OPS for o in lk["ops"]) for lk in st.get("links", []))]
    a_file = plans_of(session.project.work) / "levels.json"
    a = json.loads(a_file.read_text()).get(level) if a_file.exists() else None
    auto = Polygon(start)
    return {"level": level, "source": "board session", "session_created": session.s["created"], "steps": steps,
            "polygon": _round(list(outline.exterior.coords)[:-1]),
            "holes": [_round(list(h.coords)[:-1]) for h in outline.interiors],
            "area_A": round(Polygon(a["outline"]).area, 2) if a else None,
            "area_auto_b": round(auto.area, 2), "area_edited": round(outline.area, 2),
            "max_offset_m": round(auto.exterior.hausdorff_distance(outline.exterior), 3),
            "patios": [round(q.area, 2) for q in patios],
            "why": "outline edited or patios declared by the modeller in the editor (phase 3); the compile uses it as it is"}
