"""Verification and assumptions report of the compiled model: <schema>/report.md + report.pdf (phase 6 delivers it).

1. model summary; 2. geometry audit (G1-G11); 3. comparison with the reference model per story;
4. plan traceability (net plan area vs model area); 5. assumptions with their source (project.json
`why` / `*_source` fields and the fixed rules of the pipeline); 6. not modelled yet; 7. deliverables.
Reads only work/B (levels.json, audit.json, lists/*.csv): run `schema`, `audit`, `lists`, `sheets` first.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from bim2osm.layout import model_files, schema_of

RULES = [
    ("Geometry", ("Envelope of each level from the plan's outer wall line, orthogonalized; edges within 0.5 m of "
                 "the level below aligned to it (phase 3).")),
    ("Geometry", ("Rooms to partition axes and outer facade face; 5-10 cm strips between levels closed to the "
                 "reference line when no room changes more than the set limit.")),
    ("Geometry", "Coordinates canonical per axis and vertices snapped (sub-millimetre noise removed)."),
    ("Openings", ("Glazing between mullions read from the plan; envelope corners count as mullions; a run "
                 "without mullions stays opaque; one window per space wall; no openings below grade or on "
                 "separate areas.")),
    ("Naming", ("Workbook codes <story>.<nn> (base floor 0, basements S1); spaces <code>-<Name>; zones "
               "TZ-<space>; surfaces and subsurfaces by the openstudio-toolkit rename tasks.")),
    ("Space types", ("Generic proposal from geometry: Elevator (fixed < 6 m2 or copied from one), Stair (fixed "
                    ">= 6 m2), Parking (largest room below grade), Corridor (shares walls with most rooms), "
                    "Service (< 5 m2), LargeRoom (>= 20 m2), Room.")),
    ("Thermal zones", ("Contiguous spaces of a groupable use (project.json zones.group) on the same story and "
                       "facing the same way share a zone TZ-<first>-<last>-<use>; every other space has its own.")),
    ("Names", ("When the owner allows a reference model as source (space_types.reference), a room takes the "
               "name and use of the reference space it overlaps most (>= 50 % of the room and >= 30 % of that "
               "space, after aligning the reference); the other rooms keep the geometric type.")),
    ("Air boundaries", ("Floors of the rooms listed in air_boundaries (voids open to the level below) and the "
                       "ceilings under them are Construction:AirBoundary.")),
    ("Context", ("Lot = boundary strokes of the plan, its centroid on the address point; neighbours = map "
                 "footprints near the lot as Site shading boxes on flat terrain; footprints inside the lot removed "
                 "(existing state). Position uncertain by a few metres (machine-learnt footprints vs street "
                 "centreline).")),
]
NOT_MODELLED = ["Terrain slope; real heights of the neighbours (assumed by footprint area); trees",
                "Constructions, loads, schedules and HVAC (out of scope: geometry only)"]


def _declared(cfg, path: str = "") -> list[tuple[str, str]]:
    """Every `why` / `*_source` / `how` note of project.json with where it sits."""
    out = []
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            if k == "why" or k.endswith("_source") or k == "how":
                out.append((path.rstrip(".") or k, str(v)))
            else:
                out += _declared(v, f"{path}{k}.")
    elif isinstance(cfg, list):
        for i, v in enumerate(cfg):
            out += _declared(v, f"{path}{i}.")
    return out


def _csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def build(project) -> str:
    out = schema_of(project.work)
    b = json.loads((out / "levels.json").read_text())
    a = json.loads((out / "audit.json").read_text())
    rooms = _csv(out / "lists" / "rooms.csv")
    spaces = _csv(out / "lists" / "spaces.csv")
    story_of = {lv: r["story"] for r in b["names"] for lv in [r["level"]]}
    z_story = {f"{v}": story_of[k] for k, v in b["z"].items()}
    L = [(f"# {project.cfg.get('title', project.cfg.get('name', project.root.name))}: geometry verification and "
         "assumptions"), "",
         (f"Model `{model_files(project.cfg.get('name', project.root.name))[project.cfg.get('name', project.root.name).lower() + '.osm']}`. Geometry audit: "
         f"**{'APPROVED' if a['approved'] else 'NOT APPROVED'}**."), "", "## 1. Model", "",
         "| Story | z (m) | Height (m) | Spaces | Floor area (m²) | Volume (m³) |", "|---|---|---|---|---|---|"]
    for st in sorted({s["Story"] for s in spaces}, key=lambda s: -next(
            float(z) for z, n in z_story.items() if n == s)):
        sp = [s for s in spaces if s["Story"] == st]
        z = next(float(z) for z, n in z_story.items() if n == st)
        L.append(f"| {st} | {z:+.2f} | {sp[0]['Ceiling Height {m}']} | {len(sp)} | "
                 f"{sum(float(s['Floor Area {m2}']) for s in sp):.1f} | {sum(float(s['Volume {m3}']) for s in sp):.0f} |")
    L.append(f"| Total | | | {len(spaces)} | {sum(float(s['Floor Area {m2}']) for s in spaces):.1f} | "
             f"{sum(float(s['Volume {m3}']) for s in spaces):.0f} |")
    L += ["", f"{a['surfaces']} surfaces, {b['openings']['windows']} windows, {b['openings']['doors']} exterior doors.",
          *([f"Context: lot {ctx['lot_m2']} m², {ctx['neighbours']} neighbours as Site shading (heights "
             + ", ".join(f"{n} x {h} m" for h, n in ctx["heights"].items()) + f", all assumed); {ctx['removed_in_lot']} "
             "map footprints inside the lot removed."] if (ctx := b.get("context")) else []),
          "", "## 2. Geometry audit", "", "| Check | Criterion | Verdict |", "|---|---|---|"]
    for c in a["checks"]:
        L.append(f"| {c['id']} {c['name']} | {c['criterion']} | **{c['verdict']}** |")
    g1 = next((c for c in a["checks"] if c["id"] == "G1"), None)
    if g1 and g1.get("declared_warnings"):
        L += ["", (f"G1 declared EnergyPlus warnings ({len(g1['declared_warnings'])}, expected and verified): zones of "
              "several spaces are 'not fully enclosed' for EnergyPlus (walls between their spaces), accepted when "
              "the zone volume equals the sum of its spaces; a void whose floor is an air boundary has 'no floor'.")]
    g7 = next((c for c in a["checks"] if c["id"] == "G7"), None)
    if g7 and g7.get("items"):
        L += ["", "G7 small surfaces (declared, not errors): " + ", ".join(
            f"`{i['surface']}` {i['area_m2']} m²" for i in g7["items"]) + "."]
    wwr = next((c["wwr_by_orientation"] for c in a["checks"] if c["id"] == "G8"), {})
    if wwr:
        L += ["", "Window-to-wall ratio: " + ", ".join(f"{o} {100 * v['wwr']:.0f} %" for o, v in wwr.items()) + "."]
    L += ["", "## 3. Comparison with the reference model", "",
          f"Reference `{project.cfg.get('reference_osm', '-')}` (verification only, never fed back).", "",
          "| Story | Model (m²) | Reference (m²) | Difference | Overlap (IoU) |", "|---|---|---|---|---|"]
    for z, v in sorted(b.get("vs_reference", {}).items(), key=lambda kv: -float(kv[0])):
        st = z_story.get(str(float(z)), z)
        if v.get("reference_area") is None:
            L.append(f"| {st} | {v['area']:.1f} | not in reference | | |")
        else:
            L.append(f"| {st} | {v['area']:.1f} | {v['reference_area']:.1f} | {100 * v['delta_rel']:+.1f} % | "
                     f"{v['iou_after_alignment']:.3f} |")
    L += ["", "## 4. Plan traceability", "",
          ("Plan net = free area between the drawn wall strokes inside the room; model = to partition axes and "
          "outer facade face (what EnergyPlus simulates)."), "",
          "| Story | Rooms | Plan net (m²) | Model (m²) | Difference |", "|---|---|---|---|---|"]
    for st in dict.fromkeys(r["Story"] for r in rooms):
        rr = [r for r in rooms if r["Story"] == st]
        net = sum(float(r["Plan Net (m²)"]) for r in rr)
        mod = sum(float(r["Surface (m²)"]) for r in rr)
        L.append(f"| {st} | {len(rr)} | {net:.1f} | {mod:.1f} | {100 * (mod - net) / net:+.1f} % |")
    big = [r for r in rooms if r["Diff (%)"] and float(r["Diff (%)"]) > 25]
    if big:
        L += ["", "Rooms more than 25 % above their plan net area (thick walls on small rooms): " + ", ".join(
            f"{r['Space']} {float(r['Diff (%)']):+.0f} %" for r in big) + "."]
    L += ["", "## 5. Assumptions", "", "| Topic | Assumption / decision | Source |", "|---|---|---|"]
    cfg = project.cfg
    rules = list(RULES)
    if cfg.get("ifc_openings"):  # this project reads its openings from the IFC, not from plan symbols
        rules = [(t, cfg["ifc_openings"].get("why", "Openings read from the IFC.")) if t == "Openings" else (t, x) for t, x in rules]
    if cfg.get("space_types", {}).get("why"):
        rules = [(t, cfg["space_types"]["why"]) if t == "Space types" else (t, x) for t, x in rules]
    if cfg.get("zones", {}).get("why"):
        rules = [(t, cfg["zones"]["why"]) if t == "Thermal zones" else (t, x) for t, x in rules]
    L += [f"| {t} | {txt} | pipeline rule |" for t, txt in rules]
    L += [f"| {where} | {txt} | project.json |" for where, txt in _declared(project.cfg)]
    L += ["", "## 6. Not modelled yet", ""] + [f"- {x}" for x in NOT_MODELLED]
    f = model_files(project.cfg.get("name", project.root.name))
    p = project.cfg.get("name", project.root.name).lower()
    L += ["", "## 7. Deliverables", "",
          f"- `{f[p + '.osm']}`: OpenStudio model",
          f"- `{f['report.pdf']}`: this report",
          f"- `{f['viewer.html']}`: the model in 3D in a browser",
          f"- `{f['sheets.pdf']}`: site, one sheet per story, facades, summary",
          f"- `{f[p + '-model.xlsx']}`: rooms, spaces, surfaces and subsurfaces as tables",
          f"- `{f['model-report.pdf']}`: how the model was made and its simplifications",
          "- `verification/`: geometry audit (`audit.md`), manifest with hashes, IFC mapping", ""]
    return "\n".join(L)


def _html(md: str) -> str:
    """Tiny Markdown -> HTML for this report (headings, tables, bullets, bold, code)."""
    import html
    import re

    def inline(t):
        t = html.escape(t)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        return re.sub(r"`(.+?)`", r"<code>\1</code>", t)

    out, table, items = [], [], []
    for line in md.splitlines() + [""]:
        if line.startswith("|"):
            if not set(line) <= set("|-: "):
                table.append([c.strip() for c in line.strip("|").split("|")])
            continue
        if table:
            out.append("<table>" + "".join(
                "<tr>" + "".join(f"<{'th' if i == 0 else 'td'}>{inline(c)}</{'th' if i == 0 else 'td'}>" for c in row)
                + "</tr>" for i, row in enumerate(table)) + "</table>")
            table = []
        if line.startswith("- "):
            items.append(f"<li>{inline(line[2:])}</li>")
            continue
        if items:
            out.append("<ul>" + "".join(items) + "</ul>")
            items = []
        if line.startswith("# "):
            out.append(f"<h1>{inline(line[2:])}</h1>")
        elif line.startswith("## "):
            out.append(f"<h2>{inline(line[3:])}</h2>")
        elif line.strip():
            out.append(f"<p>{inline(line)}</p>")
    return "".join(out)


CSS = """body {font-family: sans-serif; font-size: 9pt;} h1 {font-size: 15pt;} h2 {font-size: 12pt; margin-top: 10pt;}
table {border-collapse: collapse; margin: 4pt 0;} th, td {border: 0.5pt solid #999; padding: 2pt 4pt; font-size: 8pt;}
th {background-color: #eee;} code {font-family: monospace; font-size: 8pt;}"""


def write(project) -> dict[str, Path]:
    import pymupdf

    out = schema_of(project.work)
    md = build(project)
    (out / "report.md").write_text(md, encoding="utf-8")
    story = pymupdf.Story(html=_html(md), user_css=CSS)
    pdf = out / "report.pdf"
    writer = pymupdf.DocumentWriter(str(pdf))
    page, frame = pymupdf.paper_rect("a4"), pymupdf.paper_rect("a4") + (50, 50, -50, -50)
    more = True
    while more:
        dev = writer.begin_page(page)
        more, _ = story.place(frame)
        story.draw(dev)
        writer.end_page()
    writer.close()
    return {"md": out / "report.md", "pdf": pdf}
