"""Review drawings: extracted polygons over the plan (DXF, stroke-only), plus an area table.

The DXF is placed under the draft by a translation-only registration (the draft frame and the plan
share orientation): the translation that puts the most envelope perimeter on DXF linework.
The registration is reported with its score; it never changes the draft.
"""

from __future__ import annotations

import html
import itertools
import json
from dataclasses import dataclass
from pathlib import Path

import ezdxf
import pymupdf
from ezdxf import path as ezpath
from shapely import affinity
from shapely.geometry import LineString, Polygon, shape
from shapely.ops import unary_union

SKIP_TYPES = ("SOLID", "HATCH", "MTEXT", "TEXT", "INSERT", "POINT")
MATCH_DISTANCE = 0.10  # m: an envelope edge "lies on" DXF linework within this distance
LONG_SEGMENT = 20.0  # m: candidate anchors for registration


# Layers that carry references or annotation, never walls (CAD conventions: AIA/BS1192 and
# Portuguese/Spanish names). PDF imports have generic layers and are unaffected.
NON_WALL_LAYERS = ("*GRID*", "*AXIS*", "*EIXO*", "*EJE*", "*ANNO*", "*TEXT*", "*DIM*", "*IDEN*",
                   "*SYMB*", "*KEYN*", "*COTA*", "DEFPOINTS")


def dxf_polylines(dxf: Path, exclude_layers=NON_WALL_LAYERS) -> list[list[tuple[float, float]]]:
    from fnmatch import fnmatch

    doc = ezdxf.readfile(dxf)
    out = []
    for e in doc.modelspace():
        if e.dxftype() in SKIP_TYPES:
            continue
        layer = e.dxf.get("layer", "0").upper()
        if any(fnmatch(layer, pat) for pat in exclude_layers):
            continue
        try:
            pts = [(v.x, v.y) for v in ezpath.make_path(e).flattening(0.05)]
        except (TypeError, ValueError, AttributeError):
            continue
        if len(pts) >= 2:
            out.append(pts)
    return out


@dataclass
class Registration:
    dx: float
    dy: float
    corners_matched: int  # envelope vertices that land on a DXF segment endpoint
    corners_total: int
    matched_perimeter: float  # fraction of the envelope perimeter on DXF linework

    def to_dict(self) -> dict:
        return {"translation_draft_to_dxf": [round(self.dx, 3), round(self.dy, 3)],
                "corners_matched": f"{self.corners_matched}/{self.corners_total}",
                "matched_perimeter": round(self.matched_perimeter, 4),
                "match_distance_m": MATCH_DISTANCE}


def _endpoint_index(segments) -> set[tuple[int, int]]:
    cell = MATCH_DISTANCE
    return {(round(x / cell), round(y / cell)) for s in segments for x, y in s}


def _on_endpoint(index, x, y) -> bool:
    cx, cy = round(x / MATCH_DISTANCE), round(y / MATCH_DISTANCE)
    return any((cx + i, cy + j) in index for i in (-1, 0, 1) for j in (-1, 0, 1))


def register(envelope: Polygon, polylines: list, min_anchor_length: float = LONG_SEGMENT) -> Registration:
    """Translation placing the most envelope corners on DXF segment endpoints (wall corners);
    ties broken by perimeter lying on DXF linework. Corners first: a long parallel line (eave,
    roof edge) must not pull the outline off the wall faces."""
    segments = [(a, b) for pl in polylines for a, b in itertools.pairwise(pl) if a != b]
    index = _endpoint_index(segments)
    long = [s for s in segments if LineString(s).length >= min_anchor_length]
    anchors = {p for s in long for p in s}
    corners = envelope.exterior.coords[:-1]

    scored: dict[tuple[float, float], int] = {}
    for vx, vy in corners:
        for ax, ay in anchors:
            t = (round(ax - vx, 3), round(ay - vy, 3))
            if t not in scored:
                scored[t] = sum(_on_endpoint(index, x + t[0], y + t[1]) for x, y in corners)
    if not scored:
        return Registration(0.0, 0.0, 0, len(corners), 0.0)
    top = max(scored.values())
    target = unary_union([LineString(s) for s in long]).buffer(MATCH_DISTANCE)
    best = Registration(0.0, 0.0, 0, len(corners), -1.0)
    for (dx, dy), n in scored.items():
        if n != top:
            continue
        moved = affinity.translate(envelope.exterior, dx, dy)
        perim = moved.intersection(target).length / envelope.exterior.length
        if perim > best.matched_perimeter:
            best = Registration(dx, dy, n, len(corners), perim)
    return best


def score_translation(envelope: Polygon, polylines: list, dx: float, dy: float) -> Registration:
    """Corners and perimeter matched for a known translation (no search)."""
    segments = [(a, b) for pl in polylines for a, b in itertools.pairwise(pl) if a != b]
    index = _endpoint_index(segments)
    corners = envelope.exterior.coords[:-1]
    n = sum(_on_endpoint(index, x + dx, y + dy) for x, y in corners)
    target = unary_union([LineString(s) for s in segments]).buffer(MATCH_DISTANCE)
    perim = affinity.translate(envelope.exterior, dx, dy).intersection(target).length / envelope.exterior.length
    return Registration(dx, dy, n, len(corners), perim)


def _svg(polylines, polygons, hints, title, bounds, width=3000, colors=None) -> str:
    x0, y0, x1, y1 = bounds
    s = width / (x1 - x0)
    h = (y1 - y0) * s

    def pts(coords):
        return " ".join(f"{(x - x0) * s:.1f},{(y1 - y) * s:.1f}" for x, y in coords)

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{h + 60:.0f}">',
           '<rect width="100%" height="100%" fill="white"/>',
           f'<text x="20" y="36" font-size="26" font-family="sans-serif">{html.escape(title)}</text>',
           '<g transform="translate(0,60)">',
           '<g fill="none" stroke="rgb(120,120,120)" stroke-width="0.6">']
    out += [f'<polyline points="{pts(pl)}"/>' for pl in polylines]
    out.append("</g>")
    for i, (poly, label) in enumerate(hints):
        fill, opacity = (colors[i % len(colors)], "0.35") if colors else ("rgb(0,140,60)", "0.06")
        out.append(f'<polygon points="{pts(poly.exterior.coords)}" fill="{fill}" '
                   f'fill-opacity="{opacity}" stroke="rgb(0,100,40)" stroke-width="3"/>')
        c = poly.representative_point()
        out.append(f'<text x="{(c.x - x0) * s:.0f}" y="{(y1 - c.y) * s:.0f}" font-size="18" '
                   f'fill="rgb(0,110,50)" font-family="sans-serif">{html.escape(label)}</text>')
    for poly, label in polygons:
        out.append(f'<polygon points="{pts(poly.exterior.coords)}" fill="rgb(220,0,0)" '
                   f'fill-opacity="0.05" stroke="rgb(220,0,0)" stroke-width="3"/>')
        for i, (x, y) in enumerate(poly.exterior.coords[:-1]):
            out.append(f'<circle cx="{(x - x0) * s:.1f}" cy="{(y1 - y) * s:.1f}" r="6" fill="red"/>'
                       f'<text x="{(x - x0) * s + 8:.0f}" y="{(y1 - y) * s - 8:.0f}" font-size="20" '
                       f'fill="red" font-family="sans-serif">v{i}</text>')
    out.append("</g></svg>")
    return "\n".join(out)


def render_png(svg_path: Path) -> Path:
    png = svg_path.with_suffix(".png")
    pymupdf.open(svg_path)[0].get_pixmap().save(png)
    return png


def review(project) -> dict:
    """Write <project>/draft/review/<plate>.svg/.png and review.json (registration + area table)."""
    draft = project.draft_dir
    model = json.loads((draft / "draft.dfjson").read_text())
    hints_doc = json.loads((draft / "area_hints.json").read_text())
    out = draft / "review"
    out.mkdir(exist_ok=True)
    result = {"plates": []}
    for building in model["buildings"]:
        for story in building["unique_stories"]:
            for room in story["room_2ds"]:
                name = room["identifier"]
                envelope = Polygon([tuple(p[:2]) for p in room["floor_boundary"]])
                dxf_rel = project.cfg.get("dwg_backdrop", {}).get(name)
                polylines, reg = [], None
                if dxf_rel:
                    raw = dxf_polylines(project.root / dxf_rel)
                    if project.cfg.get("envelope", {}).get("frame") == "backdrop" or \
                            project.cfg.get("route") == "silhouette":
                        reg = score_translation(envelope, raw, 0.0, 0.0)  # drawn on the plan: known
                    else:
                        reg = register(envelope, raw)
                    polylines = [[(x - reg.dx, y - reg.dy) for x, y in pl] for pl in raw]
                hints = [(shape(h["polygon"]), f'{h["long_name"]} ({h["area_m2"]:.0f} m2, hint)')
                         for h in hints_doc["hints"]]
                title = (f"{project.root.name} {name}: red = extracted envelope "
                         f"{envelope.area:.2f} m2 ({len(envelope.exterior.coords) - 1} vertices); "
                         f"green dashed = area hints (hypothesis); grey = plan")
                if reg:
                    title += (f"; plan registration: {reg.corners_matched}/{reg.corners_total} corners, "
                              f"{reg.matched_perimeter:.0%} of perimeter on plan lines")
                bounds = unary_union([envelope] + [p for p, _ in hints]).buffer(10).bounds
                svg = out / f"{name}.svg"
                svg.write_text(_svg(polylines, [(envelope, name)], hints, title, bounds))
                render_png(svg)
                result["plates"].append({
                    "plate": name, "area_m2": round(envelope.area, 2),
                    "vertices": len(envelope.exterior.coords) - 1,
                    "edges_m": [round(LineString([a, b]).length, 3) for a, b in
                                zip(envelope.exterior.coords, envelope.exterior.coords[1:])],
                    "backdrop": dxf_rel, "registration": reg.to_dict() if reg else None,
                    "svg": str(svg.relative_to(project.root)),
                })
    (out / "review.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    return result


# ---------------------------------------------------------------- before | after of a geometry change

def changed_rooms(before: dict[str, Polygon], after: dict[str, Polygon], tol: float = 1e-4) -> list[dict]:
    """Rooms added, removed or whose polygon moved (symmetric difference > `tol` m2), with both areas."""
    out = []
    for name in sorted(set(before) | set(after)):
        a, b = before.get(name), after.get(name)
        if a is not None and b is not None and a.symmetric_difference(b).area <= tol:
            continue
        out.append({"name": name, "before": round(a.area, 2) if a is not None else None,
                    "after": round(b.area, 2) if b is not None else None})
    return out


def before_after(level: str, before: dict[str, Polygon], after: dict[str, Polygon], out: Path,
                 focus: Polygon | str | None = None, title: str = "", envelope: Polygon | None = None,
                 margin: float = 2.0, size: int = 640, labels: dict[str, dict[str, str | None]] | None = None) -> dict:
    """One PNG, two panels (before | after) of the same window, for a geometry change that must be visible at a
    glance (memory rule "visible change images"). Changed rooms are filled (orange before, blue after) with
    name and area; the rest is drawn thin. The window is `focus` (a polygon, or "all" for the whole level);
    by default the changed rooms grown by `margin` m. A table under the panels lists every changed room:
    name, area before -> after. `labels` {"before": {room: label | None}, "after": {room: label}}: what each room is
    called on the image instead of its id (after integration, the final code; a room before with no label shows only its
    area), and in the table (the label after, else before, else —). Returns {"image", "changed", "drawn"}: `drawn`, the
    text written on each panel {"before": {room: text}, "after": {...}} and the table lines."""
    from PIL import Image, ImageDraw, ImageFont
    from shapely.geometry import box as shapely_box

    changed = changed_rooms(before, after)
    names = {c["name"] for c in changed}
    everything = unary_union([*before.values(), *after.values(), *([envelope] if envelope is not None else [])])
    if isinstance(focus, Polygon):
        window = focus
    elif focus == "all" or not names:
        window = everything
    else:
        window = unary_union([p for d in (before, after) for n, p in d.items() if n in names]).buffer(margin)
    x0, y0, x1, y1 = window.bounds
    k = (size - 20) / max(x1 - x0, y1 - y0, 1e-6)
    ph = int((y1 - y0) * k) + 20  # panel height follows the window's aspect
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    try:
        font, bold = ImageFont.truetype(font_path, 13), ImageFont.truetype(font_path.replace("Sans", "Sans-Bold"), 15)
    except OSError:
        font = bold = ImageFont.load_default()
    rows = max(len(changed), 1)
    width, top, gap = 2 * size + 30, 34, 30
    im = Image.new("RGB", (width, top + ph + gap + 18 * (rows + 1) + 10), "white")
    d = ImageDraw.Draw(im)
    d.text((10, 8), title or f"{level}: before | after", fill="black", font=bold)

    def pt(x, y, ox):
        return ox + 10 + (x - x0) * k, top + ph - 10 - (y - y0) * k

    def draw(rooms, ox, fill, label, mine=None):
        d.rectangle([ox, top, ox + size, top + ph], outline="#999")
        d.text((ox + 6, top + 4), label, fill="#333", font=font)
        frame = shapely_box(x0, y0, x1, y1)  # what lies outside the window is not drawn over the other panel
        if envelope is not None:
            edge = envelope.exterior.intersection(frame)
            for ln in getattr(edge, "geoms", [edge]):
                if ln.geom_type == "LineString" and not ln.is_empty:
                    d.line([pt(x, y, ox) for x, y in ln.coords], fill="#222", width=2)
        for name, poly in sorted(rooms.items(), key=lambda kv: kv[0] in names):
            hit = name in names
            seen = poly if frame.contains(poly) else poly.intersection(frame)
            for g in getattr(seen, "geoms", [seen]):
                if g.geom_type != "Polygon" or g.is_empty:
                    continue
                d.polygon([pt(x, y, ox) for x, y in g.exterior.coords], fill=fill if hit else "#f4f4f4",
                          outline="#000" if hit else "#aaa")
                for h in g.interiors:
                    d.polygon([pt(x, y, ox) for x, y in h.coords], fill="white", outline="#000" if hit else "#aaa")
        texts = {}
        for name, poly in rooms.items():
            if poly.intersects(window):  # changed: name and area; the rest: grey name for orientation
                c = poly.intersection(window).representative_point()
                short = name.split("_", 1)[-1] if mine is None else mine.get(name)
                area = f"{poly.area:.2f} m²"
                text = (f"{short} {area}" if short else area) if name in names else (short or area)
                texts[name] = text
                d.text(pt(c.x, c.y, ox), text, fill="black" if name in names else "#999", font=font, anchor="mm")
        return texts

    lab = labels or {}
    drawn = {"before": draw(before, 10, "#f6c08a", "before", lab.get("before", {}) if labels is not None else None),
             "after": draw(after, size + 20, "#9cc3ea", "after", lab.get("after", {}) if labels is not None else None)}
    if labels is not None:
        for c in changed:
            c["label"] = lab.get("after", {}).get(c["name"]) or lab.get("before", {}).get(c["name"]) or "—"
        changed.sort(key=lambda c: (c["label"] == "—", c["label"], c["name"]))
    y = top + ph + gap
    d.text((10, y - 22), "changed rooms: name, area before → after (m²)", fill="black", font=font)
    drawn["table"] = []
    for c in changed:
        b = "—" if c["before"] is None else f"{c['before']:.2f}"
        a = "—" if c["after"] is None else f"{c['after']:.2f}"
        line = f"{c.get('label', c['name'])}: {b} → {a}"
        drawn["table"].append(line)
        d.text((10, y), line, fill="black", font=font)
        y += 18
    if not changed:
        d.text((10, y), "no room changed", fill="black", font=font)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out)
    return {"image": out, "changed": changed, "drawn": drawn}
