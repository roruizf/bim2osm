"""Feedback files of room orders: read, echo back, compare with a closed case.

Orders given in chat or exported by a tool are `rooms_ops` entries (`op`, or `ops` for a step of several).
`compare` replays them on the automatic proposal and checks them against the approved orders and rooms
(regression test of an interface, not of the engine). The in-plan editor lives in `board_server`.
"""

from __future__ import annotations

import json
from pathlib import Path

from shapely.geometry import Polygon

from bim2osm.layout import schema_of
from bim2osm.rooms import apply_ops, room_polygon

ROOM_OPS = ("merge", "stack", "align", "edge", "close_strips", "split", "move_edge", "move_corner")
LINE_TOL = 0.05  # m, same tolerance `edge` uses to snap to an envelope line


# ---------------------------------------------------------------- feedback

def read_feedback(path: Path) -> dict:
    import yaml

    fb = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(fb, dict) or "items" not in fb:
        raise ValueError(f"{path}: not a feedback file (no items)")
    return fb


def feedback_ops(fb: dict) -> dict[str, list[dict]]:
    """Executable orders per level, in the order they were given (comments are not orders)."""
    ops: dict[str, list[dict]] = {}
    for it in fb["items"]:
        for op in it.get("ops") or ([it["op"]] if it.get("op") else []):
            if op.get("op") not in ROOM_OPS:
                raise ValueError(f"{it.get('id')}: unknown op {op.get('op')!r}")
            ops.setdefault(it["level"], []).append({**op, "why": it.get("why", "")})
    return ops


def _short(n: str) -> str:
    return n.split("_", 1)[1] if "_" in n else n


def echo(fb: dict, lang: str = "es") -> list[str]:
    """Each feedback item restated as an action (the echo-back before executing), in the language of the project (the
    command passes it)."""
    from bim2osm.i18n import Texts, editor_table

    tx = Texts(lang, editor_table)
    lines = []
    for it in fb["items"]:
        op, lv = it.get("op") or {}, it["level"]
        k = op.get("op")
        r = ", ".join(op.get("rooms", it.get("rooms", [])))
        if k == "merge":
            s = tx("echo.merge", rooms=r, name=op["rooms"][0])
        elif k == "stack":
            s = tx("echo.stack", level=op["from"], rooms=r)
            s += tx("echo.replace", rooms=", ".join(op["replace"])) if op.get("replace") else ""
        elif k == "align":
            s = tx("echo.align", rooms=r, level=op["to"], tol=op.get("tol", 0.3))
        elif k == "edge":
            axis = "y" if "y" in op else "x"
            s = tx("echo.edge", rooms=r, axis=axis, value=op[axis], side=op["side"])
        elif k == "close_strips":
            s = tx("echo.strips", level=op["to"], dist=op.get("max_dist", 0.1), change=f"{op.get('max_change', 0.02):.0%}")
        elif k == "split":
            (x0, y0), (x1, y1) = op["line"]
            s = tx("echo.split", room=op["room"], a=f"({x0}, {y0})", b=f"({x1}, {y1})")
        else:
            s = tx("echo.comment", on=r or tx("echo.storey"), text=it.get("text", ""))
        if k:
            for key in ("leftover_to",):
                if op.get(key):
                    s += tx("echo.leftover", room=op[key])
        why = tx("echo.why", why=it["why"]) if it.get("why") else ""
        lines.append(f"{it['id']} [{lv}] {s}{why}")
    return lines


# ---------------------------------------------------------------- regression check

def _signature(op: dict) -> tuple:
    k = op["op"]
    rooms = frozenset(_short(n) for n in op.get("rooms", []))
    if k == "merge":
        return (k, rooms)
    if k == "stack":
        return (k, op["from"], rooms, frozenset(_short(n) for n in op.get("replace", [])))
    if k == "align":
        return (k, op["to"], rooms)
    if k == "edge":
        axis = "y" if "y" in op else "x"
        return (k, axis, op["side"], rooms)
    if k == "close_strips":
        return (k, op["to"])
    if k == "split":
        return (k, _short(op["room"]))
    return (k,)


def _param_diffs(a: dict, b: dict) -> list[str]:
    """Numeric and optional parameters that differ between two orders with the same signature."""
    diffs = []
    k = a["op"]
    if k == "edge":
        axis = "y" if "y" in a else "x"
        if abs(float(a[axis]) - float(b[axis])) > LINE_TOL:
            diffs.append(f"{axis} {b[axis]} vs {a[axis]}")
    if k == "close_strips":
        for p, d in (("max_dist", 0.10), ("max_change", 0.02)):
            if abs(float(a.get(p, d)) - float(b.get(p, d))) > 1e-9:
                diffs.append(f"{p} {b.get(p, d)} vs {a.get(p, d)}")
    if k == "align" and abs(float(a.get("tol", 0.3)) - float(b.get("tol", 0.3))) > 1e-9:
        diffs.append(f"tol {b.get('tol', 0.3)} vs {a.get('tol', 0.3)}")
    if (a.get("leftover_to") or None) != (b.get("leftover_to") or None):
        diffs.append(f"leftover_to {b.get('leftover_to')} vs {a.get('leftover_to')}")
    if k == "merge" and _short(a["rooms"][0]) != _short(b["rooms"][0]):
        diffs.append(f"name kept {b['rooms'][0]} vs {a['rooms'][0]}")
    return diffs


def compare_ops(expected: dict[str, list[dict]], given: dict[str, list[dict]]) -> dict:
    """Order-by-order match per level: same kind, rooms and references; parameters compared apart."""
    rows = []
    for lv in sorted(set(expected) | set(given)):
        exp, got = list(expected.get(lv, [])), list(given.get(lv, []))
        used = set()
        for i, e in enumerate(exp):
            j = next((j for j, g in enumerate(got) if j not in used and _signature(g) == _signature(e)), None)
            if j is None:
                rows.append({"level": lv, "status": "missing", "expected": e, "given": None, "diffs": []})
                continue
            used.add(j)
            d = _param_diffs(e, got[j])
            rows.append({"level": lv, "status": "match" if not d else "params", "expected": e,
                         "given": got[j], "diffs": d, "order": (i, j)})
        rows += [{"level": lv, "status": "extra", "expected": None, "given": g, "diffs": []}
                 for j, g in enumerate(got) if j not in used]
    return {"rows": rows, "match": sum(r["status"] == "match" for r in rows),
            "expected": sum(len(v) for v in expected.values())}


def compare_geometry(project, given: dict[str, list[dict]], min_iou: float = 0.98) -> dict:
    """Replay the given orders on each level's automatic proposal and compare the resulting rooms with
    the approved ones (best IoU per approved room). Different orders with the same result pass."""
    out = schema_of(project.work)
    envs = json.loads((out / "levels.json").read_text())["envelopes"]
    levels = {}
    for lv in sorted(given):
        r = json.loads((out / f"{lv}-rooms.json").read_text())
        auto = r.get("rooms_auto", r["rooms"])
        try:
            recs, log = apply_ops(project, lv, Polygon(envs[lv]), auto, given[lv])
        except (ValueError, KeyError, TypeError, FileNotFoundError) as e:  # an order the engine rejects is a result, not a crash
            levels[lv] = {"error": f"{type(e).__name__}: {e}"}
            continue
        got = [room_polygon(z) for z in recs]
        rows = []
        for z in r["rooms"]:
            p = room_polygon(z)
            iou = max((p.intersection(q).area / p.union(q).area for q in got), default=0.0)
            rows.append({"room": z["name"], "area": round(z["area"], 2), "iou": round(iou, 4)})
        levels[lv] = {"approved": len(r["rooms"]), "result": len(recs), "rooms": rows, "log": log,
                      "ok": len(recs) == len(r["rooms"]) and all(x["iou"] >= min_iou for x in rows)}
    return levels


def compare(project, fb: dict) -> dict:
    given = feedback_ops(fb)
    expected = {lv: [{k: v for k, v in op.items() if k != "why"} for op in ops]
                for lv, ops in project.cfg.get("rooms_ops", {}).items()}
    return {"ops": compare_ops(expected, given), "geometry": compare_geometry(project, given),
            "metrics": fb.get("metrics", {}), "items": len(fb["items"])}


def compare_report(res: dict) -> str:
    o, g, m = res["ops"], res["geometry"], res["metrics"]
    lines = ["# Board test: given orders vs approved orders", "",
             (f"Orders matching exactly: **{o['match']} of {o['expected']}**. "
              f"Levels whose replayed result equals the approved rooms: "
              f"**{sum(1 for v in g.values() if v.get('ok'))} of {len(g)}**."), ""]
    if m:
        lines += [(f"Time on the board: {m.get('seconds_total', '?')} s, clicks: {m.get('clicks_total', '?')}, "
                   f"items: {res['items']}."), ""]
    lines += ["## Orders", "", "| Level | Status | Approved order | Given order | Differences |", "|---|---|---|---|---|"]

    def fmt(op):
        return "—" if op is None else "`" + json.dumps({k: v for k, v in op.items() if k != "why"},
                                                         ensure_ascii=False) + "`"
    for r in o["rows"]:
        lines.append(f"| {r['level']} | {r['status']} | {fmt(r['expected'])} | {fmt(r['given'])} | "
                     f"{'; '.join(r['diffs'])} |")
    lines += ["", "## Replayed geometry", ""]
    for lv, v in g.items():
        if "error" in v:
            lines += [f"**{lv}: rejected by the engine** — {v['error']}", ""]
            continue
        worst = min(v["rooms"], key=lambda x: x["iou"]) if v["rooms"] else None
        lines += [(f"**{lv}**: {v['result']} rooms (approved {v['approved']}), "
                   f"worst IoU {worst['iou'] if worst else '—'} ({worst['room'] if worst else ''}) → "
                   f"{'OK' if v['ok'] else 'DIFFERENT'}"), ""]
    return "\n".join(lines) + "\n"
