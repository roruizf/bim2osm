"""Cut lines drawn by a human in a DXF layer (default SPLIT) -> split operations with their handle.

Coordinates go from the DXF to the draft frame with the plate's review registration (translation).
Each entity becomes one `split` op with `targets: "auto"` limited to the plate's story, in hex
handle order (deterministic; usually, not necessarily, creation order). An entity is identified by
(DXF file name, handle): re-importing skips known cuts, and a known cut whose geometry changed is a
conflict (stop; regenerate operations.json or remove the op). Arcs (bulges) are rejected: no
discretization rule yet, and a chord is not what was drawn.

Two modes. `faces` (default in the CLI): all SPLIT lines + the envelope are polygonized and each
closed cell becomes a face-carving op (order-free; what was drawn is a network, not a sequence).
`lines`: each line/closed polyline is one split op, applied in handle order.

SketchUp exports every edge as a separate LINE: LINEs (and 2-point polylines) that share endpoints
are chained into one polyline per connected path before becoming ops (handle = lowest handle of the
chain). If the DXF carries the reference envelope (layer REF_ENVELOPE, written in the proposal DXF),
the DXF -> draft translation is re-measured from it, so an origin shift on export does not matter.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import ezdxf


class CutConflict(Exception):
    pass


SNAP = 0.005  # m: endpoints closer than this are the same point when chaining LINEs


def _key(p):
    return (round(p[0] / SNAP), round(p[1] / SNAP))


def _chain(segments: list[dict]) -> list[dict]:
    """Join open 2-point pieces sharing endpoints into paths (stops at branch points)."""
    ends: dict = {}
    for i, seg in enumerate(segments):
        for p in (seg["points"][0], seg["points"][-1]):
            ends.setdefault(_key(p), []).append(i)
    used, out = set(), []
    for start in sorted(range(len(segments)), key=lambda i: int(segments[i]["handle"], 16)):
        if start in used:
            continue
        used.add(start)
        path = list(segments[start]["points"])
        handles = [segments[start]["handle"]]
        for forward in (True, False):
            while True:
                tip = path[-1] if forward else path[0]
                nxt = [j for j in ends.get(_key(tip), []) if j not in used]
                if len(nxt) != 1 or len(ends.get(_key(tip), [])) > 2:
                    break
                j = nxt[0]
                used.add(j)
                handles.append(segments[j]["handle"])
                pts = segments[j]["points"]
                if _key(pts[-1]) == _key(tip):
                    pts = pts[::-1]
                if forward:
                    path += pts[1:]
                else:
                    path = list(reversed(pts[1:])) + path
        closed = len(path) > 3 and _key(path[0]) == _key(path[-1])
        out.append({"handle": min(handles, key=lambda h: int(h, 16)), "handles": sorted(handles),
                    "points": path[:-1] if closed else path, "closed": closed})
    return out


def read_cut_lines(dxf: Path, layer: str) -> list[dict]:
    doc = ezdxf.readfile(dxf)
    out = []
    for e in doc.modelspace().query("LINE LWPOLYLINE"):
        if e.dxf.layer != layer:
            continue
        if e.dxftype() == "LINE":
            pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
            closed = False
        else:
            rows = list(e.get_points("xyb"))
            if any(abs(b) > 1e-9 for _, _, b in rows):
                raise CutConflict(f"{dxf.name} handle {e.dxf.handle}: polyline with arcs (bulge); "
                                  "redraw with straight segments")
            pts = [(x, y) for x, y, _ in rows]
            closed = bool(e.closed)
        out.append({"handle": e.dxf.handle, "points": pts, "closed": closed})
    pieces = [c for c in out if not c["closed"]]
    whole = [c for c in out if c["closed"]]
    return sorted(whole + _chain(pieces), key=lambda c: int(c["handle"], 16))


def _translation_from_ref(dxf: Path, draft: dict, plate: str):
    """Re-measure DXF -> draft translation from the REF_ENVELOPE outline, if the DXF has it."""
    from shapely.geometry import Polygon

    from bim2osm.review import register

    try:
        ref = read_cut_lines(dxf, "REF_ENVELOPE")
    except CutConflict:
        return None
    if not ref:
        return None
    room = next(r for b in draft["buildings"] for s in b["unique_stories"] for r in s["room_2ds"]
                if r["identifier"] == plate)
    envelope = Polygon([tuple(p[:2]) for p in room["floor_boundary"]])
    reg = register(envelope, [c["points"] + ([c["points"][0]] if c["closed"] else []) for c in ref],
                   min_anchor_length=0.0)
    if reg.corners_matched != reg.corners_total:
        raise CutConflict(f"REF_ENVELOPE in {dxf.name} does not match the draft envelope "
                          f"({reg.corners_matched}/{reg.corners_total} corners)")
    return float(reg.dx), float(reg.dy)


def _story_of(draft: dict, plate: str) -> str:
    for building in draft["buildings"]:
        for story in building["unique_stories"]:
            if any(r["identifier"] == plate for r in story["room_2ds"]):
                return story["identifier"]
    raise SystemExit(f"plate {plate!r} not found in draft.dfjson")


def faces_to_operations(project, dxf: Path, layer: str = "SPLIT", plate: str = "L0") -> list[dict]:
    """Faces mode: every SPLIT line plus the plate envelope is noded and polygonized; each closed
    cell becomes one face-carving op. Order-free; replaces earlier face ops from the same file."""
    from shapely import snap
    from shapely.geometry import LineString, MultiLineString, Polygon
    from shapely.ops import polygonize, unary_union

    review = json.loads((project.draft_dir / "review" / "review.json").read_text())
    reg = next((p["registration"] for p in review["plates"] if p["plate"] == plate), None)
    if reg is None:
        raise SystemExit(f"plate {plate!r} has no plan registration; run `bim2osm review` first")
    dx, dy = reg["translation_draft_to_dxf"]
    draft_path = project.draft_dir / "draft.dfjson"
    draft = json.loads(draft_path.read_text())
    story = _story_of(draft, plate)
    from_ref = _translation_from_ref(dxf, draft, plate)
    if from_ref is not None:
        dx, dy = from_ref
    room = next(r for b in draft["buildings"] for s in b["unique_stories"] for r in s["room_2ds"]
                if r["identifier"] == plate)
    envelope = Polygon([tuple(p[:2]) for p in room["floor_boundary"]])
    cuts = read_cut_lines(dxf, layer)
    lines = []
    for c in cuts:
        pts = [(x - dx, y - dy) for x, y in c["points"]] + ([] if not c["closed"] else
                                                            [(c["points"][0][0] - dx, c["points"][0][1] - dy)])
        lines.append((c, LineString(pts)))
    base = MultiLineString([ln for _, ln in lines] + [envelope.exterior])
    noded = unary_union(snap(base, base, SNAP * 10))
    cells = [f.intersection(envelope) for f in polygonize(noded)
             if f.representative_point().within(envelope)]
    cells = sorted((f for f in cells if f.geom_type == "Polygon" and f.area > 1e-3),
                   key=lambda f: (-round(f.centroid.y, 2), round(f.centroid.x, 2)))
    dxf_sha = hashlib.sha256(dxf.read_bytes()).hexdigest()
    ops = []
    for i, f in enumerate(cells):
        handles = sorted({h for c, ln in lines if ln.distance(f.exterior) < SNAP * 10
                          and ln.intersection(f.exterior.buffer(SNAP * 10)).length > SNAP * 20
                          for h in c.get("handles", [c["handle"]])}, key=lambda h: int(h, 16))
        ops.append({"id": f"face-{dxf.stem}-{i + 1:03d}", "op": "split", "targets": "auto",
                    "story": story,
                    "polygon": [[round(x, 4), round(y, 4)] for x, y in f.exterior.coords[:-1]],
                    "origin": {"kind": "dxf", "file": str(dxf), "file_name": dxf.name,
                               "sha256": dxf_sha, "layer": layer, "handle": handles[0] if handles
                               else "envelope", "handles": handles, "registration": [dx, dy],
                               "plate": plate, "mode": "faces"}})
    ops_path = project.draft_dir / "operations.json"
    spec = json.loads(ops_path.read_text()) if ops_path.exists() else {
        "base": {"draft": "draft.dfjson", "sha256": hashlib.sha256(draft_path.read_bytes()).hexdigest()},
        "operations": []}
    spec["operations"] = [op for op in spec["operations"]
                          if not (op.get("origin", {}).get("file_name") == dxf.name
                                  and op["origin"].get("mode") == "faces")] + ops
    ops_path.write_text(json.dumps(spec, indent=2, ensure_ascii=False))
    return ops


def cuts_to_operations(project, dxf: Path, layer: str = "SPLIT", plate: str = "L0") -> list[dict]:
    review = json.loads((project.draft_dir / "review" / "review.json").read_text())
    reg = next((p["registration"] for p in review["plates"] if p["plate"] == plate), None)
    if reg is None:
        raise SystemExit(f"plate {plate!r} has no plan registration; run `bim2osm review` first")
    dx, dy = reg["translation_draft_to_dxf"]
    draft_path = project.draft_dir / "draft.dfjson"
    draft = json.loads(draft_path.read_text())
    story = _story_of(draft, plate)
    from_ref = _translation_from_ref(dxf, draft, plate)
    if from_ref is not None:
        dx, dy = from_ref
    ops_path = project.draft_dir / "operations.json"
    spec = json.loads(ops_path.read_text()) if ops_path.exists() else {
        "base": {"draft": "draft.dfjson", "sha256": hashlib.sha256(draft_path.read_bytes()).hexdigest()},
        "operations": []}
    known = {(op["origin"].get("file_name"), op["origin"].get("handle")): op
             for op in spec["operations"] if op.get("origin", {}).get("kind") == "dxf"}
    dxf_sha = hashlib.sha256(dxf.read_bytes()).hexdigest()
    new = []
    for cut in read_cut_lines(dxf, layer):
        pts = [[round(x - dx, 4), round(y - dy, 4)] for x, y in cut["points"]]
        geometry = {"polygon": pts} if cut["closed"] else {"polyline": pts}
        old = known.get((dxf.name, cut["handle"]))
        if old is not None:
            if old.get("polygon", old.get("polyline")) != pts:
                raise CutConflict(f"{dxf.name} handle {cut['handle']} changed geometry since it was "
                                  f"imported as {old['id']}; remove that op or regenerate operations.json")
            continue
        new.append({"id": f"dxf-{cut['handle']}", "op": "split", "targets": "auto", "story": story,
                    **geometry,
                    "origin": {"kind": "dxf", "file": str(dxf), "file_name": dxf.name,
                               "sha256": dxf_sha, "layer": layer, "handle": cut["handle"],
                               "handles": cut.get("handles", [cut["handle"]]),
                               "registration": [dx, dy], "plate": plate}})
    spec["operations"] += new
    ops_path.write_text(json.dumps(spec, indent=2, ensure_ascii=False))
    return new
