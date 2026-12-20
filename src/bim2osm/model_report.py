"""Model report (`bim2osm model-report <project>`): one PDF that tells a reader who was not there how the energy model was
made and what it is. Written into the latest F3.1 revision as `model-report.pdf`.

1 Summary — what the model is, the source building next to the model (3D), key figures, EnergyPlus status, one line
  per phase.
2 The building at the start (BIM) — source file, authors, licence, storeys, elements, 3D view of the IFC.
3 How it was made — per phase: the important decisions and simplifications, one image.
4 Simplifications and areas — outline vs the IFC plan, gross / net / useful areas, envelope areas against the IFC.
5 The energy model (BEM) — storeys, space types, zones, envelope by surface type and boundary condition,
  constructions, adjacencies, openings and window-to-wall ratio, shading, plans, 3D views.
6 Verification — EnergyPlus (every warning with its meaning), audit G1-G11 (the free-floating run only in format 1).
7 Open items, files, how to regenerate, attribution.

Everything measurable is computed from the delivered OSM, the source IFC and the project files. What is a judgement
(which decisions matter, what was simplified, open items) comes from `_work/agent/report.yaml`, written by the agent
and checked by the modeller at the F3.1 gate."""

from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

import yaml

from bim2osm.dossier_pdf import e
from bim2osm.layout import (
    PHASES,
    SUBPHASES,
    Layout,
    name_of,
    order,
    phase_file,
    state_from_disk,
    v2_file,
)

MIN_PT = 6.0  # smallest text of a deliverable on the printed page
LINE = (0.80, 0.81, 0.83)
M = 36
CSS = """* {font-family: sans-serif; color:#1d232b} p{margin:0} .s{font-size:7pt;color:#5f656e} .k{color:#5f656e}
.chip{font-size:6.3pt} .c-read{color:#1b6b3a;background-color:#e3f3e8} .c-declared{color:#1b4f8f;background-color:#e2ecf8}
.c-default{color:#555;background-color:#ececec} .c-web{color:#6b3fa0;background-color:#efe6f8}
.c-Pending{color:#a33a1f;background-color:#fcefeb} .c-na{color:#555;background-color:#f4f4f4}
td,th{vertical-align:top;padding:1px 3px;text-align:left} th{background-color:#f3f4f6;font-size:7pt}
table{border-collapse:collapse;width:100%} tr{border-bottom:1px solid #e6e7ea}"""


class Doc:
    """A4 pages with a cursor: fixed boxes on page 1, flowing sections after it. The model report's own (the
    project summary of phase 1 has a simpler one since 2026-12-15, bim2osm.dossier_pdf)."""

    def __init__(self, title: str, date: str, foot: str, kind: str = "dossier"):
        import pymupdf

        self.pymupdf = pymupdf
        self.doc = pymupdf.open()
        self.W, self.H = pymupdf.paper_rect("a4").br
        self.title, self.date, self.foot, self.kind = title, date, foot, kind
        self.page = None
        self.y = 0.0

    def rect(self, x0, y0, x1, y1):
        return self.pymupdf.Rect(x0, y0, x1, y1)

    def new_page(self, cont: bool = True):
        self.page = self.doc.new_page(width=self.W, height=self.H)
        if cont:
            self.box(self.rect(M, M - 6, self.W - M, M + 10),
                     f'<p class="s">{e(self.title)} — {e(self.kind)} (continued) · bim2osm · {e(self.date)}</p>')
            self.y = M + 14
        return self.page

    def box(self, r, body: str, size: float = 8) -> float:
        """Write HTML in ``r``; returns the height used (or -1 if it does not fit)."""
        spare, _ = self.page.insert_htmlbox(r, f'<div style="font-size:{size}pt">{body}</div>', css=CSS, scale_low=1)
        return -1 if spare < 0 else r.height - spare

    def flow(self, body: str, size: float = 8, gap: float = 6):
        """Flowing block from the cursor; a new page when it does not fit."""
        bottom = self.H - M - 14
        used = self.box(self.rect(M, self.y, self.W - M, bottom), body, size)
        if used < 0:
            self.new_page()
            used = self.box(self.rect(M, self.y, self.W - M, bottom), body, size)
            if used < 0:  # longer than a page: shrink rather than lose it
                self.page.insert_htmlbox(self.rect(M, self.y, self.W - M, bottom), body, css=CSS)
                used = bottom - self.y
        self.y += used + gap

    def flow_rows(self, head: list[str], rows: list[list], widths=None, right=frozenset(), size: float = 7,
                  intro: str = ""):
        """A long table over as many pages as it needs, its head repeated, never shrunk below ``size`` (a 148-zone
        table squeezed onto one page came out at 2 to 4 pt: unreadable)."""
        bottom = self.H - M - 14
        i, first = 0, True
        while i < len(rows):
            pre = intro if first else ""

            def fits(n, pre=pre, i=i):
                tmp = self.pymupdf.open()
                page = tmp.new_page(width=self.W, height=self.H)
                spare, _ = page.insert_htmlbox(self.rect(M, 0, self.W - M, bottom - self.y),
                                               f'<div style="font-size:{size}pt">{pre}{_table(head, rows[i:i + n], widths, right)}</div>',
                                               css=CSS, scale_low=1)
                return spare >= 0

            lo, hi = 0, len(rows) - i
            while lo < hi:
                mid = (lo + hi + 1) // 2
                lo, hi = (mid, hi) if fits(mid) else (lo, mid - 1)
            if lo == 0 and self.y > M + 20:
                self.new_page()
                continue
            n = max(lo, 1)
            self.flow(pre + _table(head, rows[i:i + n], widths, right), size)
            i, first = i + n, False
            if i < len(rows):
                self.new_page()

    def measure(self, body: str, size: float = 8) -> float:
        """Height a flowing block would take on an empty page (-1 when it is longer than a page)."""
        tmp = self.pymupdf.open()
        page = tmp.new_page(width=self.W, height=self.H)
        spare, _ = page.insert_htmlbox(self.rect(M, M + 14, self.W - M, self.H - M - 14),
                                       f'<div style="font-size:{size}pt">{body}</div>', css=CSS, scale_low=1)
        return -1 if spare < 0 else (self.H - 2 * M - 28) - spare

    def section(self, n: int, text: str, body: str, size: float = 8):
        """A heading and its block, kept together on one page when the block fits on a page."""
        h = self.measure(body, size)
        self.heading(n, text, need=20 + (h if h > 0 else 60))
        self.flow(body, size)

    def heading(self, n: int, text: str, need: float = 60):
        if self.y + need > self.H - M - 14:
            self.new_page()
        self.box(self.rect(M, self.y, self.W - M, self.y + 16), f'<b style="font-size:10pt">{n}&nbsp; {e(text)}</b>')
        self.page.draw_line((M, self.y + 15), (self.W - M, self.y + 15), color=LINE, width=0.6)
        self.y += 20

    def footers(self):
        n = len(self.doc)
        for i, pg in enumerate(self.doc):
            pg.draw_line((M, self.H - M + 4), (self.W - M, self.H - M + 4), color=LINE, width=0.5)
            pg.insert_htmlbox(self.rect(M, self.H - M + 6, self.W - M, self.H - M + 20),
                              f'<div style="font-size:6.6pt" class="s">{e(self.foot)} · page {i + 1} of {n}</div>', css=CSS)


BAR = (0.27, 0.45, 0.70)
ORIENT = ["N", "E", "S", "W"]


# ---------------------------------------------------------------- data
def _compiled_dir(root: Path) -> Path:
    lay = Layout(root)
    for p in (lay.compile_osm.parent, lay.schema):
        if (p / "audit.json").exists():
            return p
    raise FileNotFoundError("no compiled model (run --from 5 first)")


def _latest_rev(root: Path, sid: str) -> Path | None:
    return Layout(root).latest_revision(sid)


def _orientation(n, north_deg: float) -> str:
    az = (math.degrees(math.atan2(n.x(), n.y())) + north_deg) % 360
    return ORIENT[int(((az + 45) % 360) // 90)]


def osm_data(osm) -> dict:
    """Every table of the BEM section, from the model itself."""
    north = osm.getBuilding().northAxis()
    d: dict = {"storeys": [], "types": defaultdict(lambda: [0, 0.0, 0.0]), "zones": [], "envelope": Counter(),
               "envelope_n": Counter(), "constructions": Counter(), "adjacency": Counter(),
               "subsurfaces": Counter(), "wall_or": Counter(), "glass_or": Counter(), "shading": Counter()}
    by_story = defaultdict(lambda: [0, 0.0, 0.0])
    for sp in osm.getSpaces():
        st = sp.buildingStory().get().nameString() if sp.buildingStory().is_initialized() else "-"
        t = sp.spaceType().get().nameString() if sp.spaceType().is_initialized() else "Unassigned"
        a, v = sp.floorArea(), sp.volume()
        for k, row in ((st, by_story[st]), (t, d["types"][t])):
            row[0] += 1
            row[1] += a
            row[2] += v
        for f in sp.surfaces():
            bc, ft = f.outsideBoundaryCondition(), f.surfaceType()
            con = f.construction().get() if f.construction().is_initialized() else None
            air = con is not None and con.iddObjectType().valueName() == "OS_Construction_AirBoundary"
            kind = "Air wall" if air else {"Surface": "Interior"}.get(bc, bc)
            d["envelope"][(ft, kind)] += f.grossArea()
            d["envelope_n"][(ft, kind)] += 1
            d["constructions"][(ft, kind, con.nameString() if con else "(default set)")] += f.grossArea()
            if bc == "Surface" and f.adjacentSurface().is_initialized():
                o = f.adjacentSurface().get().space().get()
                same = sp.thermalZone().is_initialized() and o.thermalZone().is_initialized() and \
                    sp.thermalZone().get().handle() == o.thermalZone().get().handle()
                d["adjacency"][(ft, "Air wall" if air else "Interior", "same zone" if same else "other zone")] \
                    += f.grossArea() / 2
            elif ft == "Wall" and bc == "Outdoors":
                o = _orientation(f.outwardNormal(), north)
                d["wall_or"][o] += f.grossArea()
            for s in f.subSurfaces():
                st_ = s.subSurfaceType()
                d["subsurfaces"][st_] += 1
                if ft == "Wall" and st_ in ("FixedWindow", "OperableWindow", "GlassDoor"):
                    d["glass_or"][_orientation(f.outwardNormal(), north)] += s.grossArea()
    stories = sorted(osm.getBuildingStorys(), key=lambda s: s.nominalZCoordinate().get()
                     if s.nominalZCoordinate().is_initialized() else 0)
    for s in stories:
        n = s.nameString()
        row = by_story.get(n, [0, 0.0, 0.0])
        d["storeys"].append({"name": n, "z": s.nominalZCoordinate().get() if s.nominalZCoordinate().is_initialized()
                             else 0.0, "height": s.nominalFloortoFloorHeight().get()
                             if s.nominalFloortoFloorHeight().is_initialized() else 0.0,
                             "spaces": row[0], "area": row[1], "volume": row[2]})
    for z in osm.getThermalZones():
        sps = list(z.spaces())
        d["zones"].append({"name": z.nameString(), "spaces": len(sps), "area": sum(s.floorArea() for s in sps),
                           "types": sorted({s.spaceType().get().nameString() for s in sps
                                            if s.spaceType().is_initialized()})})
    d["zones"].sort(key=lambda z: z["name"])
    for g in osm.getShadingSurfaceGroups():
        for s in g.shadingSurfaces():
            nm = s.nameString().lower()
            k = "tree crown" if "tree" in nm else g.shadingSurfaceType().lower() + " shade"
            d["shading"][k] += 1
    d["area"] = sum(sp.floorArea() for sp in osm.getSpaces())
    d["volume"] = sum(sp.volume() for sp in osm.getSpaces())
    d["spaces"] = len(osm.getSpaces())
    d["surfaces"] = len(osm.getSurfaces())
    return d


def ifc_data(path: Path) -> dict:
    """Element counts, storeys and the envelope quantities the IFC declares (Qto base quantities)."""
    import ifcopenshell
    import ifcopenshell.util.element as ue

    f = ifcopenshell.open(str(path))
    out = {"schema": f.schema, "counts": {}, "storeys": [], "walls_ext": defaultdict(lambda: [0, 0.0]),
           "windows_m2": 0.0, "windows": 0, "doors_ext": 0}
    for c in ("IfcSpace", "IfcWall", "IfcSlab", "IfcRoof", "IfcWindow", "IfcDoor", "IfcCurtainWall", "IfcStair",
              "IfcColumn", "IfcBeam", "IfcRailing"):
        out["counts"][c] = len(f.by_type(c))
    import ifcopenshell.util.unit as uu

    scale = uu.calculate_unit_scale(f)
    for s in sorted(f.by_type("IfcBuildingStorey"), key=lambda s: s.Elevation or 0):
        out["storeys"].append({"name": s.Name, "elevation": round((s.Elevation or 0) * scale, 3),
                               "spaces": sum(1 for r in s.IsDecomposedBy or [] for o in r.RelatedObjects
                                             if o.is_a("IfcSpace"))})
    for w in f.by_type("IfcWall"):
        ps = ue.get_psets(w)
        if not ps.get("Pset_WallCommon", {}).get("IsExternal"):
            continue
        q = ps.get("Qto_WallBaseQuantities", {})
        t = (w.ObjectType or w.Name or "").split(":")[-1]
        L, H = q.get("Length"), q.get("Height")
        a = (L * H * scale * scale) if L and H else (q.get("GrossSideArea") or 0.0)
        if L and H and L > 100:  # lengths in mm with a metre scale declared elsewhere (a wall without Height: area above)
            a = L * H / 1e6
        out["walls_ext"][t][0] += 1
        out["walls_ext"][t][1] += a
    for w in f.by_type("IfcWindow"):
        if w.OverallWidth and w.OverallHeight:
            out["windows"] += 1
            out["windows_m2"] += w.OverallWidth * w.OverallHeight * scale * scale
    out["doors"] = [(f"{d.Name or ''} | {d.ObjectType or ''}", d.OverallWidth * d.OverallHeight * scale * scale)
                    for d in f.by_type("IfcDoor") if d.OverallWidth and d.OverallHeight]
    return out


def zone_table(osm) -> list[dict]:
    """Per thermal zone: floor area, volume, exterior wall / roof / ground-contact area, glazing, the orientations
    its exterior walls face, and the infiltration flow."""
    north = osm.getBuilding().northAxis()
    out = []
    for z in sorted(osm.getThermalZones(), key=lambda z: z.nameString()):
        r = {"name": z.nameString(), "area": 0.0, "volume": 0.0, "wall": 0.0, "roof": 0.0, "ground": 0.0, "glass": 0.0,
             "inf": 0.0, "facing": set()}
        for sp in z.spaces():
            r["area"] += sp.floorArea()
            r["volume"] += sp.volume()
            for f in sp.surfaces():
                bc, t = f.outsideBoundaryCondition(), f.surfaceType()
                if bc == "Ground":
                    r["ground"] += f.grossArea()
                elif bc == "Outdoors" and t == "Wall":
                    r["wall"] += f.grossArea()
                    r["facing"].add(_orientation(f.outwardNormal(), north))
                elif bc == "Outdoors":
                    r["roof"] += f.grossArea()
                if bc == "Outdoors":
                    r["glass"] += sum(s.grossArea() for s in f.subSurfaces()
                                      if s.subSurfaceType() in ("FixedWindow", "OperableWindow", "GlassDoor", "Skylight"))
            ext = sum(f.grossArea() for f in sp.surfaces() if f.outsideBoundaryCondition() == "Outdoors")
            for i in sp.spaceInfiltrationDesignFlowRates():
                if i.flowperExteriorSurfaceArea().is_initialized():
                    r["inf"] += i.flowperExteriorSurfaceArea().get() * ext * 3600
        r["facing"] = "".join(o for o in ORIENT if o in r["facing"]) or "-"
        out.append(r)
    return out


def ep_envelope(B: Path, osm) -> dict | None:
    """U-values with films, SHGC and VT as EnergyPlus computed them (EnvelopeSummary of the audit run, F3.1),
    summed per element (surface type · boundary · construction) with its U·A."""
    import sqlite3

    sql = B / "audit-sim" / "run" / "eplusout.sql"
    if not sql.exists():
        return None
    con = sqlite3.connect(sql)

    def table(name):
        rows: dict[str, dict] = defaultdict(dict)
        for r, c, v in con.execute("select RowName, ColumnName, Value from TabularDataWithStrings where "
                                   "ReportName='EnvelopeSummary' and TableName=?", (name,)):
            if "total" not in r.lower():  # EnergyPlus adds "Total or Average" rows
                rows[r][c] = v.strip()
        return rows
    kind = {}
    for f in osm.getSurfaces():
        kind[f.nameString().upper()] = (f.surfaceType(), f.outsideBoundaryCondition())
    for x in osm.getSubSurfaces():
        kind[x.nameString().upper()] = (x.subSurfaceType(), "Outdoors")

    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return 0.0
    opaque = defaultdict(lambda: [0.0, 0.0, 0])
    for name, r in table("Opaque Exterior").items():
        st, bc = kind.get(name, ("?", "?"))
        a, u = num(r.get("Net Area")), num(r.get("U-Factor with Film"))
        k = (st, bc, r.get("Construction", "").title())
        opaque[k][0] += a
        opaque[k][1] += a * u
        opaque[k][2] += 1
    glazing = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0])
    for name, r in table("Exterior Fenestration").items():
        st = kind.get(name, ("Window", ""))[0]
        a = num(r.get("Area of Multiplied Openings")) or num(r.get("Glass Area"))
        u = num(r.get("Assembly U-Factor")) or num(r.get("Glass U-Factor"))
        g = num(r.get("Assembly SHGC")) or num(r.get("Glass SHGC"))
        vt = num(r.get("Assembly Visible Transmittance")) or num(r.get("Glass Visible Transmittance"))
        k = (st, r.get("Construction", "").title())
        for i, v in enumerate((a, a * u, a * g, a * vt)):
            glazing[k][i] += v
        glazing[k][4] += 1
    doors = defaultdict(lambda: [0.0, 0.0, 0])
    for r in table("Exterior Door").values():
        a, u = num(r.get("Gross Area")), num(r.get("U-Factor with Film"))
        k = r.get("Construction", "").title()
        doors[k][0] += a
        doors[k][1] += a * u
        doors[k][2] += 1
    rows = []
    for (st, bc, c), (a, ua, n) in opaque.items():
        rows.append({"element": f"{st} · {bc}", "construction": c, "n": n, "area": a, "u": ua / a if a else 0, "ua": ua,
                     "shgc": None, "vt": None})
    for (st, c), (a, ua, ga, va, n) in glazing.items():
        rows.append({"element": st, "construction": c, "n": n, "area": a, "u": ua / a if a else 0, "ua": ua,
                     "shgc": ga / a if a else 0, "vt": va / a if a else 0})
    for c, (a, ua, n) in doors.items():
        rows.append({"element": "Door", "construction": c, "n": n, "area": a, "u": ua / a if a else 0, "ua": ua,
                     "shgc": None, "vt": None})
    rows.sort(key=lambda r: -r["ua"])
    return {"rows": rows, "ua": sum(r["ua"] for r in rows), "area": sum(r["area"] for r in rows)}


def _phase(sid: str) -> str:
    """'Phase 5 · Define openings, shading and zones' (the free-floating run of format 1 keeps 'F3.2 Free-floating')."""
    sp = SUBPHASES[sid]
    return f"Phase {PHASES[sid][0]} · {PHASES[sid][1]}" if sid in PHASES else f"{sp['gate']} {sp['title']}"


def ep_runs(B: Path, g1_days: int = 2) -> list[dict]:
    """The EnergyPlus runs of the compile (audit run; free-floating run of this model): status line, every warning."""
    from bim2osm.audit import explain_warning
    from bim2osm.freefloat import of_model

    out = []
    for label, err, mine in (
            (f"audit run ({g1_days or 'annual'}{' day' if g1_days == 1 else ' days' if g1_days else ''}, DisplayExtraWarnings)",
             B / "audit-sim" / "run" / "eplusout.err", True),
            ("annual free-floating run", B / "free-floating" / "run" / "run" / "eplusout.err", of_model(B))):
        if not (mine and err.exists()):
            continue
        text = err.read_text(errors="replace")
        m = re.search(r"Completed Successfully-- (\d+) Warning; (\d+) Severe", text)
        warns = [ln.split("** Warning **", 1)[1].strip() for ln in text.splitlines() if "** Warning **" in ln]
        out.append({"run": label, "completed": bool(m), "warnings": int(m.group(1)) if m else None,
                    "severe": int(m.group(2)) if m else None, "fatal": text.count("**  Fatal  **"),
                    "lines": [{"text": w, "meaning": explain_warning(w)} for w in warns]})
    return out


def timing(root: Path) -> dict[str, dict[str, int]]:
    """Minutes per sub-phase and who (agent / modeller) from log/timing.md (project table only)."""
    f = Layout(root).timing_md
    out: dict[str, dict[str, int]] = defaultdict(lambda: {"agent": 0, "modeller": 0})
    if not f.exists():
        return out
    proj = f.read_text().split("## Tool development")[0]
    for ln in proj.splitlines():
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) < 5 or not re.match(r"F\d", cells[0]):
            continue
        sids = re.findall(r"F(\d(?:\.\d)?)", cells[0])
        who = "modeller" if re.search(r"modeller", cells[1]) and "agent" not in cells[1] else "agent"
        try:
            mins = int(cells[4])
        except ValueError:
            continue
        for sid in sids[:1]:
            out[f"F{sid}"][who] += mins
    return out


# ---------------------------------------------------------------- drawing helpers
def _table(head: list[str], rows: list[list], widths: list[int] | None = None, right: set[int] = frozenset()) -> str:
    def cell(i, x, tag="td"):
        al = ' style="text-align:right"' if i in right else ""
        return f"<{tag}{al}>{x}</{tag}>"
    return ("<table><tr>" + "".join(cell(i, e(h), "th") for i, h in enumerate(head)) + "</tr>"
            + "".join("<tr>" + "".join(cell(i, x if isinstance(x, str) and x.startswith("<") else e(x))
                                       for i, x in enumerate(r)) + "</tr>" for r in rows) + "</table>")


def _bars(D: Doc, items: list[tuple[str, float]], unit: str, title: str, color=BAR, label_w: float = 150):
    """Horizontal bar chart at the cursor (one row per item)."""
    rowh = 11.5
    need = 18 + rowh * len(items)
    if D.y + need > D.H - M - 14:
        D.new_page()
    D.box(D.rect(M, D.y, D.W - M, D.y + 12), f'<b style="font-size:7.6pt">{e(title)}</b>')
    y = D.y + 14
    top = max((v for _, v in items), default=1) or 1
    x0, x1 = M + label_w, D.W - M - 60
    for lab, v in items:
        D.box(D.rect(M, y, x0 - 4, y + rowh), f'<p style="text-align:right;font-size:7pt">{e(lab)}</p>')
        w = (x1 - x0) * v / top
        D.page.draw_rect(D.rect(x0, y + 2, x0 + max(w, 0.5), y + rowh - 2), color=None, fill=color)
        D.box(D.rect(x0 + w + 3, y, D.W - M, y + rowh), f'<span style="font-size:6.8pt">{v:,.0f} {e(unit)}</span>')
        y += rowh
    D.y = y + 6


def _image(D: Doc, path: Path, h: float, caption: str = "", w: float | None = None, x: float | None = None):
    if not path or not Path(path).exists():
        return
    if D.y + h + 14 > D.H - M - 14:
        D.new_page()
    r = D.rect(x if x is not None else M, D.y, (x if x is not None else M) + (w or D.W - 2 * M), D.y + h)
    D.page.insert_image(r, filename=str(path), keep_proportion=True)
    D.y += h + 2
    if caption:
        D.box(D.rect(r.x0, D.y, r.x1, D.y + 22), f'<span class="s">{e(caption)}</span>', 6.8)
        D.y += 14


def _plan(D: Doc, path: Path, caption: str):
    """A storey plan across the page, as high as its proportion asks, and its legend written as text (readable)."""
    import json

    side = Path(path).with_suffix(".json")
    meta = json.loads(side.read_text()) if side.exists() else {}
    w, h = meta.get("size") or (4, 3)
    iw = D.W - 2 * M
    ih = min(iw * h / w, D.H - 2 * M - 120)
    legend = meta.get("legend") or []
    cols = 4
    lh = 11 * -(-len(legend) // cols)
    if D.y + ih + 18 + lh > D.H - M - 14:
        D.new_page()
    r = D.rect(M, D.y, M + iw, D.y + ih)
    D.page.insert_image(r, filename=str(path), keep_proportion=True)
    D.y += ih + 3
    D.box(D.rect(M, D.y, M + iw, D.y + 14), f'<span class="s">{e(caption)}</span>', 7)
    D.y += 13
    cw = iw / cols
    for i, (label, col) in enumerate(legend):
        x, y = M + (i % cols) * cw, D.y + 11 * (i // cols)
        D.page.draw_rect(D.rect(x, y + 1.5, x + 9, y + 8.5), color=(0.2, 0.2, 0.2), fill=tuple(col), width=0.4,
                         fill_opacity=0.45)
        D.box(D.rect(x + 13, y, x + cw - 4, y + 11), f'<span style="font-size:7pt">{e(label)}</span>', 7)
    D.y += lh + 12


def _status_box(D: Doc, runs: list[dict], y: float, h: float = 46, note: str = ""):
    ok = runs and all(r["completed"] and r["severe"] == 0 and r["fatal"] == 0 for r in runs)
    unexplained = sum(1 for r in runs for x in r["lines"] if not x["meaning"])
    fill = (0.89, 0.95, 0.91) if ok and not unexplained else (0.99, 0.93, 0.90)
    D.page.draw_rect(D.rect(M, y, D.W - M, y + h), color=None, fill=fill, radius=0.08)
    lines = "<br>".join(f"<b>{e(r['run'])}</b>: {'completed' if r['completed'] else 'NOT completed'} · "
                        f"{r['severe']} severe errors · {r['fatal']} fatal · {r['warnings']} warnings"
                        f"{' (all explained: information about a correct model)' if r['lines'] and all(x['meaning'] for x in r['lines']) else ''}"
                        for r in runs) + (f"<br>{note}" if note else "")
    D.box(D.rect(M + 8, y + 5, D.W - M - 8, y + h), f'<b>OpenStudio / EnergyPlus</b> (EnergyPlus run of the delivered '
          f'OSM): {"no errors; no geometry warnings" if ok else "see section 6"}<br><span style="font-size:7.2pt">{lines}</span>',
          7.8)


# ---------------------------------------------------------------- report
def report_path(project, out: Path | None = None) -> Path:
    """Where the report goes: `out`, else the latest F3.1 revision; the report of an approved revision is kept."""
    if out:
        return out
    root = project.root
    rev = _latest_rev(root, "3.1")
    if rev is None:
        raise FileNotFoundError("no phase 6 revision (run --from 5 first)")
    pdf = phase_file(rev, "model-report.pdf")
    if Layout(root).v2:  # format 2: 07-<project>-model_report.pdf, beside the other files of phase 6
        pdf = rev / v2_file("3.1", "model-report.pdf", name_of(root))
    f = Layout(root).state
    gate = ((state_from_disk(yaml.safe_load(f.read_text()) or {}) if f.exists() else {}).get("gates") or {}).get("F3.1") or {}
    if pdf.exists() and gate.get("revision") == rev.name:
        if Layout(root).v2:
            raise FileExistsError(f"{pdf.relative_to(root)} belongs to the approved phase 6 ({rev.name}) and is not rewritten")
        last = _latest_rev(root, "3.2")
        raise FileExistsError(
            f"{pdf.relative_to(root)} belongs to the approved phase 6 ({rev.name}) and is not rewritten. The report with "
            "the free-floating run of F3.2 goes to its revision (bim2osm run <p> --from 3.2 makes it): "
            f"--out {(last or Layout(root).revision('3.2', 1)) / 'model-report.pdf'}")
    return pdf



def _said(extra: dict, sid: str, whole: bool = False):
    """What report.yaml says of a phase: under ``phases`` by its number (``phases: {6: {...}}`` or ``phase-6``), or
    under ``subphases`` by the earlier gate name (``F3.1``)."""
    from bim2osm.layout import PHASES

    n = PHASES[sid][0] if sid in PHASES else None
    by_n = extra.get("phases") or {}
    info = (by_n.get(n) or by_n.get(str(n)) or by_n.get(f"phase-{n}")) if n else None
    info = info or (extra.get("subphases") or {}).get(SUBPHASES[sid]["gate"]) or {}
    return info if whole else info.get("line", "")

def build(project, out: Path | None = None) -> Path:
    import openstudio

    from bim2osm import views3d
    from bim2osm.freefloat import of_model

    pdf = report_path(project, out)  # refuses before the work
    root = project.root
    B = _compiled_dir(root)
    rev = _latest_rev(root, "3.1")
    osm_path = next(rev.glob("*.osm")) if rev else B / "building.osm"
    osm = openstudio.model.Model.load(openstudio.path(str(osm_path))).get()
    extra = yaml.safe_load((project.work / "agent" / "report.yaml").read_text()) \
        if (project.work / "agent" / "report.yaml").exists() else {}
    card_rev = _latest_rev(root, "0")
    card = yaml.safe_load(phase_file(card_rev, "project-card.yaml").read_text()) if card_rev else {}
    state = state_from_disk(yaml.safe_load(project.layout.state.read_text()) or {})
    gates = state.get("gates") or {}
    audit = json.loads((B / "audit.json").read_text())
    levels = json.loads((B / "levels.json").read_text())
    od = osm_data(osm)
    runs = ep_runs(B, int((project.cfg.get("audit") or {}).get("g1_days", 2)))
    not_made = ("The free-floating run of this model has not been made (F3.2: <i>bim2osm run "
                f"{e(root.name)} --from 3.2</i>).") if (project.cfg.get("activation") or {}).get("free_floating", True) \
        and not project.layout.v2 else ""  # format 2 has no free-floating run (2026-12-11)
    annual = of_model(B)
    times = timing(root)
    ifc_rel = (project.cfg.get("ifcplan") or {}).get("ifc") or project.cfg.get("ifc")
    ifc_src = root / ifc_rel if ifc_rel else None
    ifc = ifc_data(ifc_src) if ifc_src and ifc_src.exists() else None
    cache = project.layout.report_cache
    cache.mkdir(parents=True, exist_ok=True)
    osm_img = views3d.osm_views(osm, cache / "osm-4-corners.png")
    ifcs = [ifc_src] + sorted(p for p in (project.layout.inputs / "ifc").glob("*.ifc") if p != ifc_src
                              and any(str(r.get("ifc", "")).endswith(p.name)
                                      for r in (project.cfg.get("ifc_shading") or {}).get("rules", []))) \
        if ifc_src else []
    ifc_img = None
    if ifcs:
        ifc_img = cache / "ifc-view.png"
        if not ifc_img.exists():
            views3d.ifc_view(ifcs, ifc_img, float(extra.get("ifc_view_azimuth", 210)), cache=cache / "ifc-mesh.npz")

    ident = (card.get("identity") or {}).get("name") or root.name
    deriv = card.get("derivation") or {}
    lic = deriv.get("licence") or ""
    date = max((g.get("date", "") for g in gates.values()), default="")
    D = Doc(ident, date, f"{('Source licence: ' + lic.split(' (')[0] + ' · ') if lic else ''}derived by bim2osm",
            kind="model report")
    W = D.W

    # ---- 1 summary
    D.new_page(cont=False)
    D.box(D.rect(M, M, W - M - 150, M + 44), f'<b style="font-size:15pt">{e(ident)}</b><br>'
          '<span class="s">Model report · OpenStudio geometry baseline · bim2osm, six phases</span>')
    g31 = gates.get("F3.1", {})
    D.box(D.rect(W - M - 150, M + 2, W - M, M + 40), f'<p style="text-align:right" class="s">model {e(osm_path.name)}'
          f'<br>phase 6 {e(rev.name if rev else "")} · audit {"PASS" if audit.get("approved") else "FAIL"}'
          f'<br>{"approved " + e(g31.get("date")) if g31.get("revision") == (rev.name if rev else None) else "in review"}</p>')
    y = M + 50
    if extra.get("summary"):  # as high as its text (a fixed box dropped a long summary: nothing was written)
        h = D.box(D.rect(M + 6, y + 4, W - M - 6, y + 120), e(extra["summary"]), 7.8) + 8
        D.page.draw_rect(D.rect(M, y, W - M, y + h), color=None, fill=(0.95, 0.94, 0.91), overlay=False)
        y += h + 6
    D.y = y
    D.heading("1.1", "From BIM to BEM")
    iw = (W - 2 * M - 10) / 2
    for i, (img, cap) in enumerate([(ifc_img, f"Start: the source IFC ({(ifc or {}).get('counts', {}).get('IfcSpace', 0)}"
                                     " IfcSpace)" + (" with its site" if len(ifcs) > 1 else "")),
                                    (osm_img, f"Result: the OpenStudio model ({od['spaces']} spaces) from four corners")]):
        if img:
            r = D.rect(M + i * (iw + 10), D.y, M + i * (iw + 10) + iw, D.y + 165)
            D.page.insert_image(r, filename=str(img), keep_proportion=True)
            D.box(D.rect(r.x0, r.y1 + 2, r.x1, r.y1 + 14), f'<span class="s">{e(cap)}</span>', 6.8)
    D.y += 184
    D.heading("1.2", "The model in figures")
    win = sum(v for k, v in od["subsurfaces"].items() if "Window" in k)
    glass = sum(od["glass_or"].values())
    wall = sum(od["wall_or"].values())
    tiles = [(f"{od['spaces']}", "spaces", f"{len(od['storeys'])} storeys"),
             (f"{od['area']:,.0f} m²", "floor area (gross)", f"{od['volume']:,.0f} m³"),
             (f"{len(od['zones'])}", "thermal zones", extra.get("zones_note", "")),
             (f"{win}", "windows", (f"{od['subsurfaces'].get('GlassDoor', 0)} glass doors · "
                                    f"{od['subsurfaces'].get('Door', 0)} doors")),
             (f"{glass / wall:.0%}" if wall else "-", "window-to-wall", "glazing / exterior walls"),
             (f"{sum(od['shading'].values())}", "shading surfaces", ", ".join(sorted(od["shading"])))]
    tw = (W - 2 * M - 5 * 6) / 6
    for i, (n, lab, sub) in enumerate(tiles):
        r = D.rect(M + i * (tw + 6), D.y, M + i * (tw + 6) + tw, D.y + 54)
        D.page.draw_rect(r, color=LINE, fill=(0.98, 0.98, 0.99), width=0.6, radius=0.06)
        D.box(r + (6, 4, -4, -2), f'<b style="font-size:14pt">{e(n)}</b><br><b style="font-size:7pt">{e(lab)}</b>'
              f'<br><span class="s" style="font-size:6.3pt">{e(sub)}</span>')
    D.y += 62
    _status_box(D, runs, D.y, note="" if annual else not_made)
    D.y += 54
    D.heading("1.3", "How it was made: one question per phase, each approved by the modeller")
    rows = []
    for s in order(project.layout.format):
        sp = SUBPHASES[s]
        g = gates.get(sp["gate"], {})
        rows.append([f"<b>{e(_phase(s))}</b>", _said(extra, s)
                     .get("line", ""), f"<span>{e(g['date'])} ({e(g['revision'])})</span>" if g else "in review"])
    D.flow(_table(["Phase", "Main decision", "Approved"], rows), 7.2)

    # ---- 2 the building at the start
    D.new_page()
    D.heading(2, "The building at the start (BIM)")
    src_rows = [["Source model", deriv.get("source_model") or (ifc_src.name if ifc_src else "")],
                ["Design stage", deriv.get("stage", "")], ["Authors", ", ".join(deriv.get("authors") or [])],
                ["Year", deriv.get("year", "")], ["Licence", lic],
                ["Use", (card.get("use") or {}).get("value", "")],
                ["Site", (card.get("location") or {}).get("description", "")]]
    for s in card.get("sources") or []:
        if s.get("path"):
            src_rows.append(["File", f"<span>{e(Path(s['path']).name)}</span><br><span class='s'>{e(s.get('kind', ''))}</span>"])
    D.flow(_table(["", ""], src_rows, [18, 82]), 7.4)
    if ifc_img:
        _image(D, ifc_img, 230, "The source IFC as received: architecture"
               + (" and the terrain model of the same phase" if len(ifcs) > 1 else ""))
    if ifc:
        D.heading("2.1", "What the IFC contains", 120)
        half = (W - 2 * M - 12) / 2
        y0 = D.y
        h1 = D.box(D.rect(M, y0, M + half, D.H - M - 20), _table(
            ["Storey", "Elevation m"], [[s["name"], f"{s['elevation']:+.2f}"] for s in reversed(ifc["storeys"])]), 7.2)
        h2 = D.box(D.rect(M + half + 12, y0, W - M, D.H - M - 20), _table(
            ["IFC class", "Objects"], [[k, v] for k, v in ifc["counts"].items() if v], None, {1}), 7.2)
        D.y = y0 + max(h1, h2) + 8
        for img in extra.get("start_images") or []:
            _image(D, root / img["path"], img.get("height", 220), img.get("caption", ""))

    # ---- 3 how it was made
    D.new_page()
    D.heading(3, "How it was made")
    D.flow('<p>The method splits the work into phases that each answer one question; the agent prepares a proposal '
           'with the CLI, the modeller reviews it and approves it (a gate) or sends corrections. Only the important '
           'decisions are listed here; every decision is in the registers of each phase folder.</p>', 7.6)
    for s in order(project.layout.format):
        sp = SUBPHASES[s]
        info = _said(extra, s, whole=True)
        if not info:
            continue
        g = gates.get(sp["gate"], {})
        t = times.get(sp["gate"], {})
        D.heading("3", f"{_phase(s)} — {info.get('question', '')}", 90)
        spent = f" · time: agent {t.get('agent', 0)} min, modeller {t.get('modeller', 0)} min" \
            if t.get("agent") or t.get("modeller") else ""  # only when the project logs its time
        meta = f"approved {g.get('date', '-')} ({g.get('revision', '-')}){spent}" if g else "in review"
        body = f'<p class="s">{e(meta)}</p>'
        if info.get("decisions"):
            body += "<p><b>Decisions</b></p><ul>" + "".join(f"<li>{e(x)}</li>" for x in info["decisions"]) + "</ul>"
        if info.get("simplifications"):
            body += "<p><b>Simplifications</b></p><ul>" + "".join(f"<li>{e(x)}</li>" for x in info["simplifications"]) \
                + "</ul>"
        D.flow(body, 7.5)
        for img in info.get("images") or []:
            _image(D, root / img["path"], img.get("height", 230), img.get("caption", ""))

    # ---- 4 simplifications and areas
    D.new_page()
    D.heading(4, "Simplifications and areas")
    D.flow("<p><b>Area definitions.</b> <b>Gross</b>: to the outer face of the exterior walls, interior walls included. "
           "<b>Net</b>: the floor of a room inside its walls. <b>Useful</b>: net minus areas below a usable height "
           "or occupied by fixed elements. Model spaces have no wall thickness: the rooms tile the outline, so "
           "an OpenStudio space floor area is a share of the <b>gross</b> area (its net area plus half of the walls "
           "around it), and the model volume is gross area times floor-to-floor height.</p>", 7.5)
    out_rows = []
    oc = _latest_rev(root, "2.1")
    if oc and (oc / "outlines.csv").exists():
        for r in csv.DictReader((oc / "outlines.csv").read_text(encoding="utf-8-sig").splitlines()):
            out_rows.append([r["level"], f"{float(r['area_A_m2']):.1f}", f"{float(r['area_B_m2']):.1f}",
                             f"{float(r['change']):+.1%}", r.get("vertices", "")])
    if out_rows:
        D.heading("4.1", "Exterior outline: IFC plan against the model", 80)
        D.flow(_table(["Storey", "IFC plan outline m²", "Model outline m²", "Change", "Vertices"], out_rows,
                      None, {1, 2, 3, 4}), 7.3)
    prog = _latest_rev(root, "1.1")
    by_st_net = defaultdict(lambda: [0.0, 0.0])
    if prog and (prog / "programme.csv").exists():
        for r in csv.DictReader((prog / "programme.csv").read_text(encoding="utf-8-sig").splitlines()):
            by_st_net[r.get("storey", "")][0] += float(r.get("net_area_m2") or 0)
            by_st_net[r.get("storey", "")][1] += float(r.get("useful_area_m2") or 0)
    if by_st_net:
        D.heading("4.2", "Gross (model) against net and useful (IFC spaces)", 80)
        rows = []
        tot = [0.0, 0.0, 0.0]
        ifc_names = [s["name"] for s in (ifc or {}).get("storeys", [])]
        for s, (ifcname) in zip(od["storeys"], [n for n in ifc_names if n in by_st_net] or [None] * 99):
            net, use = by_st_net.get(ifcname, [0, 0]) if ifcname else (0, 0)
            rows.append([s["name"] + (f" ({ifcname})" if ifcname else ""), f"{s['area']:.1f}", f"{net:.1f}",
                         f"{use:.1f}", f"{s['area'] / net:.2f}" if net else "-"])
            tot = [tot[0] + s["area"], tot[1] + net, tot[2] + use]
        rows.append(["<b>Building</b>", f"<b>{tot[0]:.1f}</b>", f"<b>{tot[1]:.1f}</b>", f"<b>{tot[2]:.1f}</b>",
                     f"<b>{tot[0] / tot[1]:.2f}</b>" if tot[1] else "-"])
        D.flow(_table(["Storey", "Model floor area (gross) m²", "Programme net m²", "Programme useful m²",
                       "Gross / net"], rows, None, {1, 2, 3, 4}), 7.3)
        D.flow('<p class="s">Programme: the IfcSpace areas of the rooms that are modelled (Phase 2). The gross / net ratio '
               'is the wall share; it differs room by room (a small room gets more wall per m²) but the building '
               'total is the one that matters for the envelope.</p>', 7)
    if ifc and ifc["walls_ext"]:
        D.heading("4.3", "Envelope against the IFC", 80)
        env_re = [re.compile(x) for x in extra.get("ifc_envelope_walls") or [".*"]]
        in_env = {k: any(r.search(k) for r in env_re) for k in ifc["walls_ext"]}
        mw = od["envelope"].get(("Wall", "Outdoors"), 0) + od["envelope"].get(("Wall", "Ground"), 0)
        iw_ = sum(v[1] for k, v in ifc["walls_ext"].items() if in_env[k])
        glass_re = [re.compile(x) for r in (project.cfg.get("ifc_openings") or {}).get("rules", [])
                    if r.get("subsurface_type") == "GlassDoor" for x in r.get("include_regex") or []]
        gd = [a for n, a in ifc["doors"] if any(r.search(n.split(" | ")[1] or n) or r.search(n) for r in glass_re)]
        sub_a = defaultdict(float)
        for sp in osm.getSpaces():
            for f in sp.surfaces():
                if f.outsideBoundaryCondition() == "Outdoors":
                    for x in f.subSurfaces():
                        sub_a[x.subSurfaceType()] += x.grossArea()

        def diff(a, b):
            return f"{(b - a) / a:+.1%}" if a else "-"
        rows = [["Exterior walls of the envelope (gross, openings included)", f"{iw_:,.1f}", f"{mw:,.1f}", diff(iw_, mw)],
                [f"Windows ({ifc['windows']} IFC / {od['subsurfaces'].get('FixedWindow', 0)} model)",
                 f"{ifc['windows_m2']:,.1f}", f"{sub_a['FixedWindow']:,.1f}", diff(ifc["windows_m2"], sub_a["FixedWindow"])]]
        if gd:
            rows.append([f"Glass doors ({len(gd)} IFC / {od['subsurfaces'].get('GlassDoor', 0)} model)",
                         f"{sum(gd):,.1f}", f"{sub_a['GlassDoor']:,.1f}", diff(sum(gd), sub_a["GlassDoor"])])
        D.flow(_table(["Element", "IFC m²", "Model m²", "Difference"], rows, None, {1, 2, 3}), 7.3)
        D.flow(_table(["IFC exterior wall type (IsExternal)", "Objects", "Length × height m²", "Envelope"],
                      [[k, v[0], f"{v[1]:,.1f}", "yes" if in_env[k] else "no (outside the envelope)"]
                       for k, v in sorted(ifc["walls_ext"].items())], None, {1, 2}), 7)
        if extra.get("envelope_note"):
            D.flow(f'<p>{e(extra["envelope_note"])}</p>', 7.4)
    if extra.get("simplifications"):
        D.heading("4.4", "Simplifications made", 60)
        D.flow(_table(["Where", "Simplification", "Effect"],
                      [[x.get("where", ""), x.get("what", ""), x.get("effect", "")] for x in extra["simplifications"]],
                      [16, 50, 34]), 7.3)

    # ---- 5 the energy model
    D.new_page()
    D.heading(5, "The energy model obtained (BEM)")
    D.flow(_table(["Storey", "z m", "Floor to floor m", "Spaces", "Floor area m²", "Volume m³"],
                  [[s["name"], f"{s['z']:+.2f}", f"{s['height']:.2f}", s["spaces"], f"{s['area']:.1f}",
                    f"{s['volume']:.0f}"] for s in reversed(od["storeys"])]
                  + [["<b>Building</b>", "", "", f"<b>{od['spaces']}</b>", f"<b>{od['area']:.1f}</b>",
                      f"<b>{od['volume']:.0f}</b>"]], None, {1, 2, 3, 4, 5}), 7.3)
    D.heading("5.1", "Space types", 120)
    types = sorted(od["types"].items(), key=lambda kv: -kv[1][1])
    D.flow(_table(["Space type", "Spaces", "Floor area m²", "Share", "Volume m³"],
                  [[k, v[0], f"{v[1]:.1f}", f"{v[1] / od['area']:.0%}", f"{v[2]:.0f}"] for k, v in types],
                  None, {1, 2, 3, 4}), 7.2)
    _bars(D, [(k, v[1]) for k, v in types], "m²", "Floor area by space type")
    D.heading("5.2", "Thermal zones", 80)
    if extra.get("zones_rule"):
        D.flow(f'<p>{e(extra["zones_rule"])}</p>', 7.4)
    D.flow_rows(["Zone", "Spaces", "Floor area m²", "Space types"],
                [[z["name"], z["spaces"], f"{z['area']:.1f}", ", ".join(z["types"])] for z in od["zones"]],
                None, {1, 2}, 7)
    zt = zone_table(osm)
    D.flow_rows(
        ["Zone", "Floor m²", "Volume m³", "Ext. wall m²", "Roof m²", "Ground m²", "Glazing m²", "WWR", "Facing",
         "Infiltration m³/h"],
        [[z["name"], f"{z['area']:.1f}", f"{z['volume']:.0f}", f"{z['wall']:.1f}", f"{z['roof']:.1f}",
          f"{z['ground']:.1f}", f"{z['glass']:.1f}", f"{z['glass'] / z['wall']:.0%}" if z["wall"] else "-",
          z["facing"], f"{z['inf']:.1f}" if z["inf"] else "-"] for z in zt], None, {1, 2, 3, 4, 5, 6, 7, 9}, 6.8,
        intro="<p><b>Per zone</b>: exterior envelope, glazing and infiltration (the inputs a zone's heating and "
              "cooling depend on).</p>")
    D.heading("5.3", "Envelope and interior surfaces by type and boundary condition", 120)
    env = sorted(od["envelope"].items(), key=lambda kv: (kv[0][0], kv[0][1]))
    D.flow(_table(["Surface type", "Boundary / role", "Surfaces", "Area m²"],
                  [[k[0], k[1], od["envelope_n"][k], f"{v:,.1f}"] for k, v in env], None, {2, 3}), 7.2)
    _bars(D, [(f"{k[0]} · {k[1]}", v) for k, v in env if k[1] not in ("Interior", "Air wall")], "m²",
          "Thermal envelope area (exterior and ground)", (0.72, 0.42, 0.30))
    D.heading("5.4", "Constructions", 80)
    D.flow(_table(["Surface type", "Boundary / role", "Construction", "Area m²"],
                  [[k[0], k[1], k[2], f"{v:,.1f}"] for k, v in sorted(od["constructions"].items())], None, {3}), 7)
    D.flow('<p class="s">Generic OpenStudio constructions from the default construction set (geometry baseline): they '
           'are replaced by the real build-ups when the energy model is built on this geometry.</p>', 7)
    env_ep = ep_envelope(B, osm)
    if env_ep:
        D.heading("5.5", "Thermal properties of the envelope (as EnergyPlus computes them, audit run)", 160)
        ua_ext = sum(r["ua"] for r in env_ep["rows"] if "Ground" not in r["element"])
        D.flow(_table(["Element", "Construction", "Surfaces", "Area m²", "U W/m²K", "SHGC", "VT", "U·A W/K", "Share of U·A"],
                      [[r["element"], r["construction"], r["n"], f"{r['area']:,.1f}", f"{r['u']:.2f}",
                        f"{r['shgc']:.2f}" if r["shgc"] is not None else "-", f"{r['vt']:.2f}" if r["vt"] is not None else "-",
                        f"{r['ua']:,.0f}", f"{r['ua'] / env_ep['ua']:.0%}"] for r in env_ep["rows"]]
                      + [["<b>Envelope</b>", "", "", f"<b>{env_ep['area']:,.1f}</b>", f"<b>{env_ep['ua'] / env_ep['area']:.2f}</b>",
                          "", "", f"<b>{env_ep['ua']:,.0f}</b>", "100%"]], None, {2, 3, 4, 5, 6, 7, 8}), 6.8)
        big = max(env_ep["rows"], key=lambda r: r["area"])
        top = env_ep["rows"][0]
        D.flow(f'<p>Largest element: <b>{e(big["element"])}</b> ({big["area"]:,.0f} m², U {big["u"]:.2f}). Largest heat-loss '
               f'share: <b>{e(top["element"])}</b> ({top["ua"] / env_ep["ua"]:.0%} of U·A). Mean U of the envelope '
               f'{env_ep["ua"] / env_ep["area"]:.2f} W/m²K; U·A without ground contact {ua_ext:,.0f} W/K. Compactness: '
               f'envelope area / volume = {env_ep["area"] / od["volume"]:.2f} m⁻¹. U with surface films, window values for '
               'the whole assembly; ground-contact U·A is indicative (ground heat transfer is not U·ΔT to outdoor air).</p>'
               '<p class="s">Generic OpenStudio constructions: these values describe the placeholder build-ups, not the '
               'design; they are the reference to compare against once the real constructions are assigned.</p>', 7.2)
    inf = levels.get("infiltration")
    if inf:
        D.flow(f'<p><b>Infiltration</b> (assumption): {inf["rate_m3_s_m2"] * 3600:.2f} m³/(h·m²) of exterior surface in the '
               f'{inf["spaces"]} spaces with an exterior wall, roof or window ({inf["exterior_area_m2"]:,.0f} m²): '
               f'{inf["flow_m3_h"]:,.0f} m³/h for the building, {inf["ach"]:.2f} air changes per hour. {e(inf.get("source", ""))}</p>',
               7.2)
    D.heading("5.6", "Adjacencies between spaces", 70)
    D.flow(_table(["Surface", "Separation", "Between", "Area m² (each pair once)"],
                  [[k[0], k[1], k[2], f"{v:,.1f}"] for k, v in sorted(od["adjacency"].items())], None, {3}), 7.2)
    D.heading("5.7", "Openings and window-to-wall ratio", 120)
    D.flow(_table(["Orientation", "Exterior wall m²", "Glazing m²", "WWR"],
                  [[o, f"{od['wall_or'][o]:.1f}", f"{od['glass_or'][o]:.1f}",
                    f"{od['glass_or'][o] / od['wall_or'][o]:.1%}" if od["wall_or"][o] else "-"] for o in ORIENT]
                  + [["<b>All</b>", f"<b>{wall:.1f}</b>", f"<b>{glass:.1f}</b>",
                      f"<b>{glass / wall:.1%}</b>" if wall else "-"]], None, {1, 2, 3}), 7.2)
    _bars(D, [(o, 100 * od["glass_or"][o] / od["wall_or"][o] if od["wall_or"][o] else 0) for o in ORIENT], "%",
          "Window-to-wall ratio by orientation", (0.36, 0.58, 0.85), 60)
    src = B / "openings-source.csv"
    if src.exists():
        rs = list(csv.DictReader(src.read_text(encoding="utf-8-sig").splitlines()))
        cnt = Counter((r["status"], r["subsurface_type"] or "-", r.get("why") or "") for r in rs)
        D.flow(_table(["IFC openings", "Type", "Objects", "Note"],
                      [[k[0], k[1], v, k[2]] for k, v in sorted(cnt.items())], [14, 14, 10, 62], {2}), 7)
    D.heading("5.8", "Shading", 60)
    bs = levels.get("building_shading") or {}
    D.flow(_table(["Shading", "Surfaces"], [[k, v] for k, v in sorted(od["shading"].items())], [80, 20], {1})
           + (f'<p class="s">Transmittance of the shading surfaces: '
              f'{", ".join(f"{k} ({v})" for k, v in sorted((bs.get("transmittance") or {}).items()))}; the rest '
              'opaque.</p>' if bs.get("transmittance") else ""), 7.2)
    se_f = B / "free-floating" / "shading-effect.json"
    if of_model(B, "shading_effect"):
        se = json.loads(se_f.read_text())["facades"]
        w_tot = sum(v["with_kwh"] for v in se.values())
        wo_tot = sum(v["without_kwh"] for v in se.values())
        D.flow(_table(["Façade", "Solar through windows without shading kWh/a", "With shading kWh/a", "Reduction"],
                      [[o, f"{v['without_kwh']:,}", f"{v['with_kwh']:,}",
                        f"{v['reduction']:.0%}" if v["reduction"] is not None else "-"] for o, v in se.items()]
                      + [["<b>All</b>", f"<b>{wo_tot:,}</b>", f"<b>{w_tot:,}</b>",
                          f"<b>{1 - w_tot / wo_tot:.0%}</b>" if wo_tot else "-"]], None, {1, 2, 3}), 7.2)
        _bars(D, [(f"{o} without", v["without_kwh"]) for o, v in se.items()]
              + [(f"{o} with", v["with_kwh"]) for o, v in se.items()], "kWh/a",
              "What the shading is worth: solar transmitted through the windows (annual free-floating run)", (0.85, 0.65, 0.2), 90)
        D.flow('<p class="s">Same annual run without any shading surface (balconies, canopies, roof, terrace walls, '
               'trees, site): the difference is the solar gain the shading takes away, a summer benefit and a winter '
               'cost in this climate.</p>', 7)
    elif not_made and od["shading"]:
        D.flow(f'<p class="s">What the shading is worth: {not_made[0].lower()}{not_made[1:]}</p>', 7)
    D.heading("5.9", "Plans: spaces by type", 300)
    plans = sorted(B.glob("*-spacetypes.png"), key=lambda p: [s["name"] for s in od["storeys"]].index(p.name[:-15])
                   if p.name[:-15] in [s["name"] for s in od["storeys"]] else 99)
    for p in plans:
        _plan(D, p, f"{p.name[:-15]}: spaces coloured by space type (from the OSM), labelled with their code")
    D.heading("5.10", "3D views of the model", 300)
    _image(D, osm_img, 330, "Exterior surfaces (walls, roof; ground-contact in brown), windows (blue), glass doors "
           "(light blue), doors (orange), shading (grey; trees green)")

    # ---- 6 verification
    D.new_page()
    D.heading(6, "Verification")
    _status_box(D, runs, D.y, note="" if annual else not_made)
    D.y += 54
    for r in runs:
        if r["lines"]:
            D.flow(f"<p><b>{e(r['run'])}</b>: every warning</p>" + _table(
                ["Warning", "Meaning"], [[x["text"][:160], x["meaning"] or "NOT EXPLAINED"] for x in r["lines"]],
                [50, 50]), 7)
    D.heading("6.1", "Geometry audit G1-G11", 100)
    D.flow(_table(["", "Check", "Criterion", "Result"],
                  [[c["id"], c["name"], c.get("criterion", ""), c["verdict"]] for c in audit["checks"]],
                  [6, 18, 62, 14]), 7.2)
    ff = B / "free-floating"
    if annual:
        D.heading("6.2", "Free-floating annual run (no loads, no HVAC)", 200)
        lines = [ln[2:] for ln in (ff / "summary.md").read_text().splitlines() if ln.startswith("- ")]
        D.flow("<ul>" + "".join(f"<li>{e(x)}</li>" for x in lines) + "</ul>", 7.4)
        _image(D, ff / "free-floating.png", 280, "Zone air temperatures over the year with the site weather; says how "
               "the shell behaves with generic constructions, not its energy use")
    elif not_made:
        D.heading("6.2", "Free-floating annual run (no loads, no HVAC)", 40)
        D.flow(f"<p>{not_made}</p>", 7.4)

    # ---- 7 open items, files
    D.new_page()
    D.heading(7, "Open items for the energy model")
    if extra.get("open_items"):
        D.flow(_table(["ID", "Item", "When"], [[x.get("id", ""), x.get("text", ""), x.get("when", "")]
                                               for x in extra["open_items"]], [8, 72, 20]), 7.3)
    D.heading("7.1", "Files delivered and how to regenerate them", 120)
    files = [[p.name, f"{p.stat().st_size / 1e6:.1f} MB"] for p in sorted(rev.iterdir()) if p.is_file()] if rev else []
    D.flow(_table(["File (phase 6 " + (rev.name if rev else "") + ")", "Size"], files, [80, 20], {1}), 7.2)
    D.flow("<p>Regenerate from the approved phases (the editors' sessions and project.json are the source):</p>"
           f"<pre style='font-size:7pt'>uv run bim2osm run data/{e(root.name)} --from 5\n"
           f"uv run bim2osm model-report data/{e(root.name)}</pre>", 7.4)
    if deriv.get("attribution"):
        D.heading("7.2", "Attribution", 50)
        D.flow(f'<p>{e(deriv["attribution"])}</p>', 7.4)
    D.footers()
    small = sorted({i + 1 for i, p in enumerate(D.doc) for b in p.get_text("dict")["blocks"]
                    for line in b.get("lines", []) for s in line["spans"] if s["text"].strip() and s["size"] < MIN_PT})
    if small:  # a deliverable is read by a person: no text under MIN_PT on the printed page
        print(f"WARNING: text under {MIN_PT} pt on page(s) {small} of the model report")
    pdf.parent.mkdir(parents=True, exist_ok=True)
    D.doc.save(str(pdf), garbage=3, deflate=True)
    return pdf
