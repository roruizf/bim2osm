"""Phase 6 delivery (phases.md): one folder with the compiled OSM and everything generated from it, a model Excel
(rooms, spaces, surfaces, subsurfaces, openings source, mapping, thermal register, audit), mapping.csv (OSM object <->
IFC element, bim2osm.ifc_map), thermal-register.csv/.json (the U and g values the IFC declares,
bim2osm.thermal_register; an input for later tools, nothing in the OSM uses it), viewer.html (the 3D viewer,
bim2osm.viewer) and manifest.json with the sha256 of every file.

    bim2osm deliver <project> [--out <folder>]      default 99-work/delivery/ (format 0: <project>/delivery)
"""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sys
from datetime import date
from pathlib import Path

from bim2osm.layout import schema_of

EXCEL_CELL = 32767  # characters an Excel cell holds (a long GUID list is cut in the sheet; the CSV has it whole)


def _fit(c: str, source: str) -> str:
    """A cell that fits Excel: a longer space-separated list (GUIDs) is cut between two items and says how many more
    are in the source CSV; it is never cut inside an item."""
    if len(c) <= EXCEL_CELL:
        return c
    items = c.split(" ")
    keep, size = [], 0
    while True:
        more = len(items) - len(keep)
        tail = f" … (+{more} more, full list in {source})"
        nxt = items[len(keep)]
        if size + len(nxt) + 1 + len(tail) > EXCEL_CELL:
            return " ".join(keep) + tail
        keep.append(nxt)
        size += len(nxt) + 1


def _num(c: str, numeric: bool = True):
    if not numeric:
        return c
    try:
        return float(c)
    except ValueError:
        return c


def osm_name(project) -> str:
    """The name of the delivered OSM (`<name>.osm`): project.json `name`, else the board session's source folder,
    else the project folder."""
    session = project.cfg.get("board_session") or {}
    return project.cfg.get("name") or (Path(session["source"]).name if session.get("source") else project.root.name)


def build(project, out: Path | None = None) -> dict:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    from bim2osm import ifc_map, thermal_register, viewer

    b = schema_of(project.work)
    mapped = ifc_map.write(project)  # mapping.csv: OSM object <-> IFC element, of the OSM delivered here
    try:  # U and g declared by the IFC; never stops the delivery, never touches the OSM
        thermal = thermal_register.write(project)
    except Exception as e:  # noqa: BLE001
        thermal = {"rows": 0, "note": "", "summary": {}, "error": f"thermal register failed: {type(e).__name__}: {e}"}
    if thermal.get("error"):
        print(f"warning: {thermal['error']} (the delivery goes on without it)", file=sys.stderr)
    v1 = project.layout.v1
    out = out or (project.layout.work / "delivery" if project.layout.v2 else project.root / "delivery")
    out.mkdir(parents=True, exist_ok=True)
    old = out / "manifest.json"  # remove what the previous delivery wrote (never a file it did not write)
    if old.exists():
        try:
            for f in json.loads(old.read_text()).get("files", {}):
                if (out / f).is_file():
                    (out / f).unlink()
        except ValueError:
            pass
    name = osm_name(project)
    files = {f"{name}.osm": b / "building.osm", "audit.md": b / "audit.md", "audit.json": b / "audit.json",
             "sheets.pdf": b / "sheets" / "sheets.pdf", "report.pdf": b / "report.pdf", "report.md": b / "report.md",
             "osm-axonometric.png": b / "osm-axonometric.png", "openings-source.csv": b / "openings-source.csv",
             "shading-source.json": b / "shading-source.json", "mapping.csv": b / "mapping.csv",
             "thermal-register.csv": b / "thermal-register.csv", "thermal-register.json": b / "thermal-register.json",
             "free-floating.xlsx": b / "free-floating" / "free-floating.xlsx",
             "free-floating.png": b / "free-floating" / "free-floating.png",
             "free-floating.md": b / "free-floating" / "summary.md"}
    if v1:  # format 1: the client folder; sources live in 2.3, free-floating in 3.2, the rest in _work
        for k in ("audit.json", "report.md", "osm-axonometric.png", "openings-source.csv", "shading-source.json",
                  "free-floating.xlsx", "free-floating.png", "free-floating.md"):
            files.pop(k)
    if project.cfg.get("epw"):
        files["weather.epw"] = project.path("epw")
    copied = {}
    for dst, src in files.items():
        if src.is_file():
            shutil.copy2(src, out / dst)
            copied[dst] = str(src.relative_to(project.root)) if src.is_relative_to(project.root) else str(src)
    wb = Workbook()
    wb.remove(wb.active)
    sheets = [(t, b / "lists" / f"{t}.csv") for t in ("rooms", "spaces", "surfaces", "subsurfaces")]
    sheets += [("openings source", b / "openings-source.csv"), ("mapping", b / "mapping.csv"),
               ("thermal register", b / "thermal-register.csv")]
    numbers = {"mapping": ifc_map.NUMBERS, "thermal register": thermal_register.NUMBERS}  # the rest of these is text
    for title, path in sheets:
        if not path.is_file():
            continue
        ws = wb.create_sheet(title)
        with open(path, encoding="utf-8-sig") as f:
            head = None
            for row in csv.reader(f):
                head = head or row
                ws.append([_num(_fit(c, path.name), title not in numbers or h in numbers[title])
                           for h, c in zip(head, row, strict=False)])
        for c in ws[1]:
            c.font = Font(bold=True)
        ws.freeze_panes = "B2"
    seen = viewer.write_beside(project, out / f"{name}.osm", b)  # viewer.html of the OSM delivered here
    a = json.loads((b / "audit.json").read_text())
    ws = wb.create_sheet("audit")
    ws.append(["check", "verdict", "items"])
    for c in a["checks"]:
        ws.append([f"{c['id']} {c['name']}", c["verdict"], len(c.get("items", c.get("geometry_warnings", [])))])
    wb.save(out / f"{name}-model.xlsx")
    man = {"project": name, "date": str(date.today()), "osm": f"{name}.osm", "sources": copied,
           "audit": "APPROVED" if a["approved"] else "NOT APPROVED",
           "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.iterdir())
                     if p.is_file() and p.name != "manifest.json"}}
    (out / "manifest.json").write_text(json.dumps(man, indent=1))
    return {"out": out, "files": len(man["files"]), "audit": man["audit"], "mapping": mapped,
            "thermal": {k: v for k, v in thermal.items() if k not in ("csv", "json")}, "viewer": seen}
