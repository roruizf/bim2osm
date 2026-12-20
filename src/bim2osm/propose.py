"""`bim2osm propose`: agent proposal of rooms for one plate, from the plan backdrop (generic).

Writes <project>/draft/proposal/:
  proposal.dxf      SPLIT = the proposed wall network (edit it in SketchUp/QCAD), REF_ENVELOPE,
                    in the plan's own coordinates (same frame as the backdrop DXF)
  operations.json   one face-carving op per proposed room (origin kind "agent", not yet accepted)
  proposal.json     parameters, counts, room areas
  proposal.svg/png  rooms over the plan, numbered
The draft is not changed: accepting means importing a DXF with `bim2osm cuts` (as is, or edited).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import ezdxf
from shapely.geometry import LineString, Polygon
from shapely.ops import linemerge, unary_union

from bim2osm.partition import Params, partition
from bim2osm.review import _svg, dxf_polylines, render_png


def plate_envelope(project, plate: str) -> tuple[Polygon, str]:
    draft = json.loads((project.draft_dir / "draft.dfjson").read_text())
    for building in draft["buildings"]:
        for story in building["unique_stories"]:
            for room in story["room_2ds"]:
                if room["identifier"] == plate:
                    return Polygon([tuple(p[:2]) for p in room["floor_boundary"]]), story["identifier"]
    raise SystemExit(f"plate {plate!r} not found in draft.dfjson")


def registration(project, plate: str) -> tuple[float, float]:
    review = json.loads((project.draft_dir / "review" / "review.json").read_text())
    reg = next((p["registration"] for p in review["plates"] if p["plate"] == plate), None)
    if reg is None:
        raise SystemExit(f"plate {plate!r} has no plan registration; run `bim2osm review` first")
    return tuple(reg["translation_draft_to_dxf"])


def network(faces: list[Polygon], envelope: Polygon) -> list[LineString]:
    """Interior edges of a tiling (what a person would draw), merged into maximal paths."""
    edges = unary_union([f.exterior for f in faces]).difference(envelope.exterior.buffer(1e-6))
    merged = linemerge(edges) if not edges.is_empty else edges
    parts = [merged] if merged.geom_type == "LineString" else list(getattr(merged, "geoms", []))
    return [p for p in parts if p.geom_type == "LineString" and p.length > 1e-6]


def write_dxf(path: Path, lines: list[LineString], envelope: Polygon, dx: float, dy: float,
              labels: list[tuple[str, Polygon]] = ()) -> None:
    doc = ezdxf.new("R2010", setup=True)
    doc.units = ezdxf.units.M
    for layer, color in (("SPLIT", 1), ("SPLIT_LABEL", 1), ("REF_ENVELOPE", 5)):
        doc.layers.add(layer, color=color)
    msp = doc.modelspace()
    msp.add_lwpolyline([(x + dx, y + dy) for x, y in envelope.exterior.coords[:-1]], close=True,
                       dxfattribs={"layer": "REF_ENVELOPE"})
    for ln in lines:
        msp.add_lwpolyline([(x + dx, y + dy) for x, y in ln.coords], dxfattribs={"layer": "SPLIT"})
    for text, poly in labels:
        pt = poly.representative_point()
        msp.add_text(text, height=1.5, dxfattribs={"layer": "SPLIT_LABEL"}).set_placement(
            (pt.x + dx, pt.y + dy))
    doc.saveas(path)


def propose(project, plate: str = "L0", params: Params | None = None) -> dict:
    params = params or Params()
    envelope, story = plate_envelope(project, plate)
    dx, dy = registration(project, plate)
    backdrop = project.root / project.cfg["dwg_backdrop"][plate]
    plan = [[(x - dx, y - dy) for x, y in pl] for pl in dxf_polylines(backdrop)]
    faces, _ = partition(plan, envelope, params)
    out = project.draft_dir / "proposal"
    out.mkdir(parents=True, exist_ok=True)
    labels = [(f"P{i + 1:03d}", f) for i, f in enumerate(faces)]
    write_dxf(out / "proposal.dxf", network(faces, envelope), envelope, dx, dy, labels)
    ops = [{"id": f"agent-{name}", "op": "split", "targets": "auto", "story": story,
            "polygon": [[round(x, 4), round(y, 4)] for x, y in f.exterior.coords[:-1]],
            "names": [{"name": f"{plate}-{name}", "at": [round(c, 4) for c in
                                                        f.representative_point().coords[0]]}],
            "origin": {"kind": "agent", "ref": f"partition of {backdrop.name}",
                       "accepted_by": "pending", "at": date.today().isoformat()}}
           for name, f in labels]
    (out / "operations.json").write_text(json.dumps(
        {"base": {"draft": "draft.dfjson"}, "operations": ops}, indent=2, ensure_ascii=False))
    summary = {"plate": plate, "backdrop": str(backdrop.relative_to(project.root)),
               "params": params.to_dict(), "rooms": len(faces),
               "areas": {name: round(f.area, 2) for name, f in labels},
               "total_area": round(sum(f.area for f in faces), 2),
               "envelope_area": round(envelope.area, 2)}
    (out / "proposal.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    title = (f"{project.root.name} {plate}: {len(faces)} proposed rooms (green, P###) from "
             f"{backdrop.name}; grey = plan")
    svg = out / "proposal.svg"
    svg.write_text(_svg(plan, [], [(f, n) for n, f in labels], title, envelope.buffer(8).bounds))
    render_png(svg)
    return summary
