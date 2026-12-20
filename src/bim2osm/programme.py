"""F1.1 reading & programme from the IfcSpace of `ifcplan` (phases.md F1.1).

`bim2osm programme <project>` -> `method/F1/r<k>/`: programme.csv/xlsx, room-types.csv, registers.yaml,
excluded.json, checks.json, `<level>-rooms.png` (rooms over plan A, coloured by type, marker, review flag),
manifest.json. No board, guide or brief: the gate is the plans, the Excel and the summary lines printed.

Generic (code): read `work/A/ifcplan/spaces.json`, order and number rooms, derived rooms, net and useful area,
markers, reconciliation per storey, exclusion reasons by rule, register checks, outputs.
Judgement (agent proposes, modeller approves) lives in two places:

project.json "programme": {
  "types": {"OPEN OFFICE": "Open office",                       # IFC LongName -> room type
            "PARKING": {"type": "Parking", "envelope": "outside"},
            "SHELTER": {"type": "Storage", "assumed": true}},  # provenance "read (+H)"
  "rooms": {"1101": "Enclosed office"},                         # by IFC Name, wins over the LongName
  "definitions": {"Open office": "Open-plan workstations ..."},  # one per room type
  "exclude_reasons": [{"match": "^Turning", "reason": "..."}],   # regex on Name | LongName | ObjectType;
                                                                 # reason may use {name} {long_name}
                                                                 # {long_name_lower} {object_type} {area}
  "derived": [{"match": "^LIFT", "from": "NS1", "to": ["N00", ...], "provenance": "derived (H-08 ...)",
               "note": "..."},                                   # rooms copied to storeys with no IfcSpace,
              {"source": "polygon", "polygon": [[x, y], ...], "to": ["N00", ...], "type": "Lift",
               "name": "Lift EL-01", "provenance": "...", "note": "..."}],  # or a vertical with no IfcSpace at all,
                                                                 # drawn at its interior faces (plan frame of
                                                                 # spaces.json); its area leaves the host room
  "merge": {"touching_m": 0.03, "except": "^(STAIRCASE|LIFT)$",  # IfcSpaces of one storey with no wall between
            "types": [{"labels": ["KITCHEN", "ROOM", "VESTIBULE"], "type": "Living room + kitchen + hall"}],
            "why": "..."},                                       # them (closer than touching_m) are ONE room
                                                                 # with all their labels (F1.1 reading rule);
                                                                 # the same groups seed F2.2 (rooms.ifc_seeds)
  "apartments": {"match": "H\\+K", "label": "AS\\d+"},       # zone objects (excluded IfcSpace) whose rooms
                                                                 # get the apartment label (regex on its Name)
  "systems": [{"match": "^SAUNA$", "levels": ["N04"], "system": "heated", "src": "HVAC-01"}],  # first match on Name |
                                                                 # LongName | ObjectType; heated | cooled | ventilated |
                                                                 # none | not_stated. Not the envelope: two facts
  "occupancy_codes": {"0121-11-02": "kitchen of an apartment"}   # meaning of Pset_SpaceOccupancyRequirements
}                                                                # .OccupancyType (written by ifcplan)
method/F1/notes.yaml (prose of the revision):
  review: {by_long_name: {AUDITORIUM: "..."}, by_room: {"0121": "..."}}   # a note -> review: needed
  registers: {gaps, hypotheses, decisions, questions, simplifications, carry}
  phase1: {G-01: {answer: "...", by: default}}   # each point phase 1 left for phase 2, by its own id

Areas (F1-r4 H-04): useful = the IfcSpace area as the IFC gives it (holes subtracted); net = the floor inside
the room's exterior ring minus the other rooms sitting inside it (toilet core in an open office, lift in a stair).
A `source: polygon` derived room is always taken off its hosts (every read room it overlaps on that storey, each its own
part; the rooms must cover >= 99 % of it), even
when the host IfcSpace has no hole for it: the host loses the overlap from its net and its useful area (the storey useful
total stays the IFC's), is exempt from `useful_gt_net` and says so in its description.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path

import yaml
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from bim2osm.layout import package_name, plans_of, work_dir

COLUMNS = ["id", "display_name", "name", "storey", "candidate_type", "type_definition", "net_area_m2",
           "useful_area_m2", "thermal_envelope", "review", "description", "source_file", "page", "x", "y", "unit",
           "provenance", "confidence"]
ENERGY_COLUMNS = ["system", "system_source", "absorbed"]  # when programme.systems is set or a duct was absorbed
CONTEXT_COLUMNS = ["apartment", "use_code", "use", "merged_from"]  # only when programme.apartments/merge/codes
SPACES = "ifcplan/spaces.json"  # relative to the stage A folder (bim2osm.layout.plans_of)
META = "ifcplan/ifcplan.json"
MAX_QUESTIONS = 7
SYSTEMS = ("heated", "cooled", "ventilated", "none", "not_stated")


def _text(s: dict) -> str:
    """The string `ifcplan` matches its regexes on: Name | LongName | ObjectType."""
    return " | ".join(str(s.get(k) or "") for k in ("name", "long_name", "object_type"))


def _type_entry(pcfg: dict, s: dict) -> dict | None:
    e = pcfg.get("rooms", {}).get(str(s.get("name") or ""))
    if e is None:
        e = pcfg.get("types", {}).get(s.get("long_name") or "")
    if e is None:
        return None
    return {"type": e} if isinstance(e, str) else dict(e)


def _names(s: dict) -> tuple[str, str, str]:
    """(name, number, display name). A Revit placeholder name 'LIFT:1423872' has no room number."""
    raw, ln = str(s.get("name") or ""), s.get("long_name") or ""
    num = "" if ":" in raw else raw
    name = f"{raw.split(':')[0]} {ln}".strip()
    use = (ln or raw.split(":")[0]).capitalize().replace("Wc", "WC").replace(" ph ", " PH ")
    return name, num, f"{use} {num}".strip()


def merge_groups(spaces: list[dict], level: str, rule: dict | None) -> list[list[dict]]:
    """Groups of room IfcSpaces of `level` with no wall between them (polygons closer than `touching_m`), the
    F1.1 reading rule "one place, several labels = one room". Spaces matching `except` (stairs, lifts) never
    merge. Only groups of two or more are returned. Shared by `programme` and the F2.2 seeds (`rooms.ifc_seeds`),
    so the merge is decided once."""
    if not rule:
        return []
    tol = float(rule.get("touching_m", 0.03))
    skip = re.compile(rule.get("except") or r"(?!)", re.IGNORECASE)
    cand = [s for s in spaces if s["level"] == level and s.get("kind") == "room" and s.get("polygon")
            and not skip.search(str(s.get("long_name") or s.get("name") or ""))]
    polys = [Polygon(s["polygon"]).buffer(0) for s in cand]
    parent = list(range(len(cand)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(cand)):
        for j in range(i + 1, len(cand)):
            if polys[i].distance(polys[j]) <= tol:
                parent[find(i)] = find(j)
    groups: dict = {}
    for i, s in enumerate(cand):
        groups.setdefault(find(i), []).append(s)
    return [sorted(g, key=lambda s: -float(s.get("area") or 0)) for g in groups.values() if len(g) > 1]


def merged_space(group: list[dict], rule: dict) -> dict:
    """One space from a merge group: union polygon, summed area, the marker of the largest member, all labels."""
    from shapely.ops import unary_union

    lead = group[0]
    u = unary_union([Polygon(s["polygon"]).buffer(0) for s in group]).buffer(0.01, join_style=2).buffer(-0.01, join_style=2)
    if u.geom_type != "Polygon":
        u = max(u.geoms, key=lambda g: g.area)
    labels = sorted({str(s.get("long_name") or s.get("name")) for s in group})
    typ = next((t["type"] for t in rule.get("types", []) if sorted(x.upper() for x in t["labels"]) ==
                [x.upper() for x in labels]), None)
    return {**lead, "long_name": " + ".join(labels), "area": round(sum(float(s["area"]) for s in group), 2),
            "polygon": [list(c) for c in u.exterior.coords], "_members": group, "_merge_type": typ}


def exclusion_reason(pcfg: dict, s: dict) -> str | None:
    for rule in pcfg.get("exclude_reasons", []):
        if re.search(rule["match"], _text(s), re.IGNORECASE):
            ln = s.get("long_name") or ""
            return rule["reason"].format(name=s.get("name") or "", long_name=ln, long_name_lower=ln.lower(),
                                         object_type=s.get("object_type") or "", area=float(s.get("area") or 0))
    if s.get("excluded_by") == "absorbed":  # by ifcplan (S10); the programme adds its area to the host
        return f"small ducts absorbed by the room beside them ({s.get('_host') or s.get('absorbed_by')})"
    if s.get("excluded_by") == "space_boundaries":  # proposed by ifcplan; " (" starts what is particular to the space
        return ("Helper space: the IFC gives it no space boundaries "
                f"({100 * float(s['boundary_overlap']):.0f} % of it lies on rooms that have them)")
    if s.get("excluded_by") == "overlap":  # proposed by ifcplan, IFC without space boundaries
        return ("Helper space: drawn over smaller spaces of its storey "
                f"({100 * float(s['boundary_overlap']):.0f} % of it lies on them; the IFC has no space boundaries)")
    return None


def _polygon_entries(pcfg: dict, levels: list[str], stage_a: dict) -> dict[int, Polygon]:
    """Validate the `source: polygon` entries of `programme.derived` (index -> polygon). A ValueError names the
    entry: not an object, unknown source or storey, no type, a polygon that is not valid, not inside the storey
    outline or overlapping another polygon entry on a storey they share."""
    out = {}
    for i, d in enumerate(pcfg.get("derived", [])):
        if not isinstance(d, dict):
            msg = f"programme.derived[{i}]: {d!r} is not an entry (an object with match/from/to, or source: polygon)"
            raise ValueError(msg)  # noqa: TRY004 (the CLI and F2.1 report ValueError)
        src = d.get("source")
        if src is None:
            continue
        who = f"programme.derived[{i}] ({d.get('name') or d.get('type') or src!r})"
        if src != "polygon":
            raise ValueError(f"{who}: unknown source {src!r} (only 'polygon'; leave it out to copy an IfcSpace "
                             "with match/from)")
        if not d.get("type"):
            raise ValueError(f"{who}: no 'type' (the room type of the derived room, e.g. 'Lift')")
        to = d.get("to")
        if not to or not isinstance(to, list):
            raise ValueError(f"{who}: 'to' must be a non-empty list of storeys")
        bad = [c for c in to if c not in levels]
        if bad:
            raise ValueError(f"{who}: unknown storey {', '.join(map(str, bad))} in 'to' (storeys: {', '.join(levels)})")
        try:
            q = Polygon([(float(x), float(y)) for x, y in d.get("polygon") or []])
        except (TypeError, ValueError):
            q = None
        if q is None or len(q.exterior.coords) < 4 or not q.is_valid or q.area < 0.01:
            raise ValueError(f"{who}: 'polygon' is not a valid polygon ([[x, y], ...] in metres, plan frame of "
                             "spaces.json, at least 3 points, not self-crossing)")
        for c in to:
            ol = (stage_a.get(c) or {}).get("outline")
            if ol and not Polygon(ol).buffer(0.05).contains(q):
                raise ValueError(f"{who}: the polygon is not inside the outline of {c}")
        for j, p in out.items():  # the same floor in two derived rooms would leave the host twice
            both = [c for c in to if c in pcfg["derived"][j]["to"]]
            if both and p.intersection(q).area > 0.01:
                raise ValueError(f"{who}: the polygon overlaps programme.derived[{j}] on {', '.join(both)} "
                                 f"({p.intersection(q).area:.2f} m²)")
        out[i] = q
    return out


def _next_rev(f1: Path, pad: bool = False) -> str:
    """Next revision folder name: rev-01 (format 2, `pad`), r1 before."""
    from bim2osm.layout import rev_number

    ks = [n for p in f1.glob("r*") if p.is_dir() and (n := rev_number(p.name)) is not None]
    n = max(ks, default=0) + 1
    return f"rev-{n:02d}" if pad else f"r{n}"


def check_registers(reg: dict) -> list[str]:
    """Rules of phases.md §0 on the registers; returns the problems (empty = ok)."""
    bad = []
    hs = {h["id"] for h in reg.get("hypotheses", [])}
    for h in reg.get("hypotheses", []):
        if not h.get("retake_at"):
            bad.append(f"{h['id']}: no retake_at (an H without it is a G or a Q)")
    for g in reg.get("gaps", []):
        if g.get("covered_by") not in hs:
            bad.append(f"{g['id']}: covered_by {g.get('covered_by')!r} is not a hypothesis")
    for d in reg.get("decisions", []):
        if not d.get("by"):
            bad.append(f"{d['id']}: no 'by'")
    for kind, field in (("gaps", "missing"), ("hypotheses", "value"), ("decisions", "decision"), ("questions", "title"), ("carry", "note")):
        bad += [f"{x.get('id')}: no text; {kind} write it in `{field}`" for x in reg.get(kind) or [] if not x.get(field)]
    if len(reg.get("questions", [])) > MAX_QUESTIONS:
        bad.append(f"{len(reg['questions'])} questions (max {MAX_QUESTIONS})")
    return bad


def phase1_points(project, notes: dict, reg: dict) -> tuple[list[dict], list[str]]:
    """(points phase 1 left for phase 2, each with its answer or None; ids used twice). A point keeps its id."""
    if not project.layout.v2 or not project.layout.dossier_extra.exists():
        return [], []
    first = (yaml.safe_load(project.layout.dossier_extra.read_text(encoding="utf-8")) or {}).get("register") or []
    answers = notes.get("phase1") or {}
    points = [{"id": r["id"], "text": r.get("text", ""), **{k: (answers.get(r["id"]) or {}).get(k) for k in ("answer", "by")}}
              for r in first if r.get("kind") in ("gap", "assumption") and str(r.get("retake_at")) == "phase 2"]
    used = {r["id"] for r in first}
    twice = [f"{x['id']}: phase 1 already uses this id for another point; take the next free number"
             for rows in reg.values() if isinstance(rows, list) for x in rows if isinstance(x, dict) and x.get("id") in used]
    unknown = [f"phase1.{k}: not a point phase 1 left for phase 2" for k in answers if k not in {p["id"] for p in points}]
    return points, twice + unknown


def system_of(pcfg: dict, s: dict, level: str) -> tuple[str, str]:
    """(system, source) of a room by the first matching rule of `programme.systems`; "not_stated" without one."""
    for i, rule in enumerate(pcfg.get("systems") or []):
        if rule.get("system") not in SYSTEMS:
            raise ValueError(f"programme.systems[{i}]: system is one of {', '.join(SYSTEMS)}")
        if level in (rule.get("levels") or [level]) and re.search(rule["match"], _text(s), re.IGNORECASE):
            return rule["system"], str(rule.get("src") or "")
    return "not_stated", ""


def build(project) -> dict:
    """The programme rows, exclusions, room types, reconciliation and checks (no files written)."""
    root, cfg = project.root, project.cfg
    from bim2osm.layout import check_room_to_space

    check_room_to_space(cfg)
    pcfg = cfg.get("programme", {})
    spaces = json.loads((plans_of(work_dir(root)) / SPACES).read_text())
    meta = json.loads((plans_of(work_dir(root)) / META).read_text())
    levels = list(cfg["ifcplan"]["levels"])
    notes_path = project.layout.programme_notes
    notes = yaml.safe_load(notes_path.read_text()) if notes_path.exists() else {}
    notes = notes or {}
    by_ln = (notes.get("review") or {}).get("by_long_name") or {}
    by_room = (notes.get("review") or {}).get("by_room") or {}
    defs = pcfg.get("definitions", {})
    stage_a = plans_of(work_dir(root)) / "levels.json"
    stage_a = json.loads(stage_a.read_text()) if stage_a.exists() else {}

    dpolys = _polygon_entries(pcfg, levels, stage_a)
    rows, excluded = [], []
    for code in levels:
        view = cfg.get("views", {}).get(code) or {}
        k = 0.0254 / 72 * float(view.get("scale", cfg["ifcplan"].get("scale", 100)))
        hpt = float(view["bbox_pt"][3]) if view.get("bbox_pt") else 0.0
        rs = sorted((s for s in spaces if s["level"] == code and s["kind"] != "excluded"),
                    key=lambda s: (s["kind"] != "vertical", str(s["name"])))
        for g in merge_groups(spaces, code, pcfg.get("merge")):  # one room per group, at the place of its lead
            ids = {m["guid"] for m in g}
            at = min(i for i, x in enumerate(rs) if x["guid"] in ids)
            rs = [x for x in rs if x["guid"] not in ids]
            rs.insert(at, merged_space(g, pcfg["merge"]))
        zones = []
        if pcfg.get("apartments"):
            zm = re.compile(pcfg["apartments"]["match"])
            zones = [(s, Polygon(s["polygon"]).buffer(0.05)) for s in spaces if s["level"] == code and s.get("polygon")
                     and s["kind"] == "excluded" and zm.search(_text(s))]
        # appended at the end so the IDs of the read rooms never move: the copied rooms first, then the polygon ones,
        # each in list order (a polygon entry added anywhere in the list never renumbers a copied room)
        for j, d in enumerate(pcfg.get("derived", [])):
            if code in d["to"] and j not in dpolys:
                rs += [dict(s, level=code, guid=f"{s['guid']}@{code}", _derived=d)
                       for s in spaces if s["level"] == d["from"] and s["kind"] != "excluded"
                       and re.search(d["match"], _text(s), re.IGNORECASE)]
        for j, q in dpolys.items():
            d = pcfg["derived"][j]
            if code in d["to"]:
                c_ = q.centroid if q.contains(q.centroid) else q.representative_point()
                rs.append({"guid": f"derived-{j}@{code}", "name": d.get("name") or d["type"], "long_name": "",
                           "kind": "vertical", "area": q.area, "polygon": [list(p) for p in q.exterior.coords][:-1],
                           "point": [c_.x, c_.y], "level": code, "_derived": d, "_polygon": True, "_entry": j})
        for i, s in enumerate(rs, 1):
            ln = s.get("long_name") or ""
            e = _type_entry(pcfg, s) or {"type": "?"}
            if s.get("_merge_type"):
                e = {"type": s["_merge_type"]}
            name, num, display = _names(s)
            if s.get("_polygon"):
                e, name, num, display = {"type": s["_derived"]["type"]}, s["name"], "", s["name"]
            if s.get("_members"):
                display = " + ".join(_names(m)[2] for m in s["_members"])
            display = (pcfg.get("names") or {}).get(name, display)
            der = s.get("_derived")
            desc = der.get("note", "") if der else (by_room.get(num) or by_ln.get(ln, ""))
            x, y = s["point"]
            rows.append({
                "id": f"R-{code}-{i:02d}", "display_name": display, "name": name,
                "storey": meta["levels"][code]["storey"], "candidate_type": e["type"],
                "type_definition": defs.get(e["type"], ""), "useful_area_m2": round(float(s["area"]), 2),
                "thermal_envelope": e.get("envelope", "inside"), **dict(zip(("system", "system_source"), system_of(pcfg, s, code), strict=True)),
                "review": "needed" if desc or e["type"] == "?" or s.get("_polygon") else "none", "description": desc,
                "source_file": str((plans_of(work_dir(root)) / SPACES).parent.relative_to(root) / "plans.pdf"), "page": levels.index(code),
                "x": round(x / k, 1), "y": round(hpt - y / k, 1), "unit": "pt",
                "provenance": (f"derived (no IfcSpace: {der['provenance']})" if der.get("provenance") else
                               "derived (no IfcSpace)") if s.get("_polygon") else
                der.get("provenance", "derived") if der else ("read (+H)" if e.get("assumed") else "read"),
                "_guid": s["guid"], "_poly": s["polygon"], "_level": code, "_derived": bool(der), "_num": num,
                "_kind": s.get("kind"), "_polygon": bool(s.get("_polygon")), "_entry": s.get("_entry"),
                "_point": (x, y)})
            rows[-1]["confidence"] = "high" if rows[-1]["review"] == "none" else "medium"
            apt = next((z for z, zp in zones if zp.contains(Point(x, y))), None)
            if apt is not None:
                m = re.search(pcfg["apartments"].get("label", ".+"), str(apt.get("name") or ""))
                rows[-1]["apartment"] = m.group(0) if m else apt.get("name")
            members = s.get("_members") or [s]
            codes = [m.get("occupancy_type") for m in members if m.get("occupancy_type")]
            rows[-1]["use_code"] = " + ".join(dict.fromkeys(codes))
            rows[-1]["use"] = " + ".join(dict.fromkeys((pcfg.get("occupancy_codes") or {}).get(c, "?") for c in codes))
            rows[-1]["merged_from"] = " + ".join(m["name"] for m in members) if s.get("_members") else ""
            rows[-1]["_n"] = len(members)
            rows[-1]["_guids"] = [] if der else [m["guid"] for m in members]
        for s in spaces:
            if s["level"] == code and s["kind"] == "excluded":
                excluded.append({"level": code, "name": s["name"], "long_name": s["long_name"],
                                 "object_type": s["object_type"], "area": s.get("area"), "guid": s["guid"],
                                 "reason": exclusion_reason(pcfg, s)})

    polys = {r["id"]: Polygon(r["_poly"]) for r in rows}
    inners, floor = {}, {}  # per row: the rooms inside its ring, and its own floor (the ring without them)
    for r in rows:
        ring = polys[r["id"]]
        inners[r["id"]] = [o for o in rows if o is not r and o["_level"] == r["_level"] and not o["_polygon"]
                           and ring.area - r["useful_area_m2"] > 0.05
                           and ring.contains(polys[o["id"]].representative_point())]
        floor[r["id"]] = ring.buffer(0).difference(unary_union([polys[o["id"]].buffer(0) for o in inners[r["id"]]]))
    hosted: dict = {}  # host row id -> [(source: polygon row, overlap m2)]: every read room the polygon is carved from
    for r in rows:
        if r["_polygon"]:
            q, parts = polys[r["id"]], []
            for o in rows:
                if o["_level"] == r["_level"] and not o["_polygon"]:
                    part = floor[o["id"]].intersection(q)
                    if part.area > 0.01:
                        hosted.setdefault(o["id"], []).append((r, part.area))
                        parts.append(part)
            cover = unary_union(parts).area / q.area if parts else 0.0
            if cover < 0.99:
                raise ValueError(f"programme.derived[{r['_entry']}] ({r['name']}): only {100 * cover:.0f} % of the "
                                 f"polygon lies on rooms of {r['_level']} (a derived room is carved out of rooms: "
                                 "draw it inside them)")
    for r in rows:
        ring = polys[r["id"]]
        inner = inners[r["id"]]
        net = ring.area - sum(polys[o["id"]].area for o in inner)
        mine = hosted.get(r["id"], [])
        r["net_area_m2"] = round(net - sum(a for _, a in mine) if mine else max(net, r["useful_area_m2"]), 2)
        if mine:  # the IFC area keeps the shaft (no hole): net and useful both lose it, so the storey adds up once
            r["useful_area_m2"] = round(r["useful_area_m2"] - sum(a for _, a in mine), 2)
            note = "; ".join(f"net and useful exclude the derived {o['display_name']} {o['id']} ({a:.2f} m², "
                             "no IfcSpace)" for o, a in mine)
            r["description"] = f"{r['description']}; {note}" if r["description"] else note
            r["review"], r["confidence"], r["_hosts"] = "needed", "medium", True

    host_of = {g: r for r in rows for g in (r["_guids"])}
    for s in spaces:  # S10: the area of an absorbed duct goes to its host, so each storey adds up as before
        r = host_of.get(s.get("absorbed_by"))
        if s.get("excluded_by") != "absorbed" or r is None:
            continue
        a, inside = float(s["area"]), polys[r["id"]].contains(Polygon(s["polygon"]).representative_point())
        r["useful_area_m2"] = round(r["useful_area_m2"] + a, 2)
        r["net_area_m2"] = round(max(r["net_area_m2"] + (0 if inside else a), r["useful_area_m2"]), 2)
        r.setdefault("_absorbed", []).append((s["name"], a, s["polygon"]))
        s["_host"] = r["name"]
        next(e for e in excluded if e["guid"] == s["guid"])["reason"] = exclusion_reason(pcfg, s)
    for r in rows:
        r["absorbed"] = ", ".join(f"{n} {a:.2f}" for n, a, _ in r.get("_absorbed", []))

    unassigned = []  # floor inside the outline with no IfcSpace (a corridor the model did not draw): G- for F2.2
    for code in levels:
        out = (stage_a.get(code) or {}).get("outline")
        if not out:
            continue
        cover = [Polygon(r["_poly"]) for r in rows if r["_level"] == code]
        cover += [Polygon(s["polygon"]) for s in spaces if s["level"] == code and s.get("polygon")
                  and s["kind"] == "excluded" and float(s.get("area") or 0) < 20.0]  # small exclusions (chases,
        # risers) are floor already accounted for; area objects and apartment zones cover everything and are skipped
        rest = Polygon(out).buffer(-0.25, join_style=2).difference(unary_union([p.buffer(0.12, join_style=2) for p in cover]))
        rest = rest.buffer(-0.5, join_style=2).buffer(0.5, join_style=2)
        for g in getattr(rest, "geoms", [rest]):
            if g.area >= 1.5:
                c_ = g.representative_point()
                unassigned.append({"level": code, "area_m2": round(g.area, 1), "x": round(c_.x, 2), "y": round(c_.y, 2),
                                   "polygon": [list(p) for p in g.exterior.coords]})
    tot_use = round(sum(r["useful_area_m2"] for r in rows), 1)
    tot_net = round(sum(r["net_area_m2"] for r in rows), 1)
    types = []
    for t in sorted({r["candidate_type"] for r in rows},
                    key=lambda t: -sum(r["useful_area_m2"] for r in rows if r["candidate_type"] == t)):
        rr = [r for r in rows if r["candidate_type"] == t]
        a = round(sum(r["useful_area_m2"] for r in rr), 1)
        types.append({"room_type": t, "definition": defs.get(t, ""), "rooms": len(rr),
                      "net_area_m2": round(sum(r["net_area_m2"] for r in rr), 1), "useful_area_m2": a,
                      "share_pct": round(100 * a / tot_use, 1) if tot_use else 0.0,
                      "storeys": " ".join(c for c in levels if any(r["_level"] == c for r in rr)),
                      "thermal_envelope": "outside" if all(r["thermal_envelope"] == "outside" for r in rr)
                      else "inside"})

    gfa_re = pcfg.get("area_objects", "^GFA$")
    recon = []
    for code in levels:
        gfa = round(sum(e["area"] or 0 for e in excluded if e["level"] == code
                        and re.search(gfa_re, e["long_name"] or "")), 2) or None
        out = (stage_a.get(code) or {}).get("outline_area")
        net = round(sum(r["net_area_m2"] for r in rows if r["_level"] == code), 1)
        recon.append({"level": code, "storey": meta["levels"][code]["storey"],
                      "rooms": sum(r["_level"] == code for r in rows), "rooms_net_m2": net,
                      "rooms_useful_m2": round(sum(r["useful_area_m2"] for r in rows if r["_level"] == code), 1),
                      "gfa_objects_m2": gfa, "outline_m2": out,
                      "outline_vs_gfa": round((out - gfa) / gfa, 4) if out and gfa else None,
                      "net_share_of_outline": round(net / out, 3) if out else None,
                      "height_m": (cfg.get("heights") or {}).get(code),
                      "ifc_elevation_m": meta["levels"][code].get("z")})
    plan = [{"item": "levels", "value": ", ".join(f"{c} = {meta['levels'][c]['storey']}" for c in levels),
             "source": cfg["ifcplan"].get("levels_source", "")},
            {"item": "base floor (z 0)", "value": cfg.get("base_floor", ""), "source": cfg.get("base_floor_source", "")},
            {"item": "north axis (deg)", "value": cfg.get("north_axis", ""), "source": cfg.get("north_axis_source", "")},
            {"item": "plan rotation (deg)", "value": meta.get("rotation_deg", ""), "source": "dominant wall direction"},
            {"item": "storey heights (m)", "value": ", ".join(f"{k} {v}" for k, v in (cfg.get("heights") or {}).items()),
             "source": cfg.get("heights_source", "")}]

    reg = notes.get("registers") or {}
    points, id_problems = phase1_points(project, notes, reg)
    checks = {
        "ifc_spaces_total": len(spaces), "rooms": len(rows), "excluded": len(excluded),
        "coverage_ok": sum(r.get("_n", 1) for r in rows if not r["_derived"]) + len(excluded) == len(spaces),
        "derived_rooms": [r["id"] for r in rows if r["_derived"]],
        "unknown_types": [r["id"] for r in rows if r["candidate_type"] == "?"],
        "exclusions_without_reason": [f"{e['level']} {e['name']}" for e in excluded if not e["reason"]],
        "markers_outside_room": [r["id"] for r in rows
                                 if not Polygon(r["_poly"]).buffer(0.01).contains(Point(*r["_point"]))],
        "types_without_definition": [t["room_type"] for t in types if not t["definition"]],
        "useful_gt_net": [r["id"] for r in rows if r["useful_area_m2"] > r["net_area_m2"] + 1e-6
                          and not r.get("_hosts")],
        "register_problems": check_registers(reg) + id_problems,
        "phase1_open": [p["id"] for p in points if not p["answer"]],
        "absorbed": sum(s.get("excluded_by") == "absorbed" for s in spaces),
        "absorbed_guids": [s["guid"] for s in spaces if s.get("excluded_by") == "absorbed"],
        "room_types": len(types), "questions": len(reg.get("questions", [])), "carry_items": len(reg.get("carry", [])),
        "net_area_total_m2": tot_net, "useful_area_total_m2": tot_use,
        "review_needed": sum(r["review"] == "needed" for r in rows),
        "merged_rooms": [r["id"] for r in rows if r.get("merged_from")],
        "unassigned_areas": unassigned,
    }
    checks["ok"] = (checks["coverage_ok"] and not any(checks[k] for k in (
        "unknown_types", "exclusions_without_reason", "markers_outside_room", "types_without_definition",
        "useful_gt_net", "register_problems")))
    return {"rows": rows, "excluded": excluded, "types": types, "recon": recon, "plan": plan, "checks": checks,
            "registers": reg, "phase1": points, "systems": bool(pcfg.get("systems")), "levels": levels, "context": bool(pcfg.get("apartments") or pcfg.get("merge")
                                                                or pcfg.get("occupancy_codes"))}


PALETTE = [(127, 179, 230), (230, 169, 92), (159, 216, 208), (194, 181, 155), (163, 217, 119), (232, 138, 138), (220, 195, 234),
           (242, 208, 107), (95, 184, 201), (224, 123, 57), (74, 139, 209), (217, 122, 158), (185, 176, 201), (140, 190, 140),
           (181, 163, 230), (217, 140, 58), (124, 199, 184), (166, 150, 120), (201, 160, 220), (158, 196, 232)]
GREYS = {"Circulation": (217, 217, 217), "Stair": (140, 140, 140), "Lift": (92, 92, 92), "Parking": (191, 191, 191)}


def _colors(cfg: dict, types=()) -> dict:
    """Colour of each room type: `space_types.colors`, else one of the palette (the most extensive types first)."""
    own = cfg.get("space_types", {}).get("colors") or {}
    rest = [x for x in types if x not in own and x not in GREYS]
    out = {**GREYS, **{x: PALETTE[i % len(PALETTE)] for i, x in enumerate(rest)}, **own}
    return {x: tuple(c / 255 for c in rgb) for x, rgb in out.items()}


def _plan_images(project, res: dict, out: Path) -> list[Path]:
    """One PNG per storey: plan A page with the rooms filled by type, the marker, the ID and a red ring when
    the room is `review: needed`. Cropped to the rooms of the storey."""
    import pymupdf

    cfg = project.cfg
    colors = _colors(cfg, [x["room_type"] for x in res["types"]])
    doc = pymupdf.open(project.root / cfg["pdf"]) if cfg.get("pdf") else None
    paths = []
    for code in res["levels"]:
        rs = [r for r in res["rows"] if r["_level"] == code]
        if doc is None or not rs:
            continue
        page = doc[rs[0]["page"]]
        view = cfg.get("views", {}).get(code) or {}
        k = 0.0254 / 72 * float(view.get("scale", 100))
        hpt = float(view.get("bbox_pt", [0, 0, 0, page.rect.height])[3])
        pt = [[(x / k, hpt - y / k) for x, y in r["_poly"]] for r in rs]
        for r, pts in sorted(zip(rs, pt), key=lambda z: -Polygon(z[0]["_poly"]).area):
            col = colors.get(r["candidate_type"], (1, 0, 1))
            sh = page.new_shape()
            sh.draw_polyline(pts + [pts[0]])
            for _, _, duct in r.get("_absorbed", []):  # an absorbed duct is drawn as part of its room
                d = [(x / k, hpt - y / k) for x, y in duct]
                sh.draw_polyline(d + [d[0]])
            sh.finish(color=(0.8, 0, 0) if r["review"] == "needed" else col, fill=col, fill_opacity=0.5,
                      width=3 if r["review"] == "needed" else 1, dashes="[8 5] 0" if r["review"] == "needed" else None)
            sh.commit()
        for r in rs:
            p = pymupdf.Point(r["x"], r["y"])
            page.draw_circle(p, 3, color=(0, 0, 0), fill=(0, 0, 0))
            a = r["useful_area_m2"]
            label = f"{r['_num'] or r['display_name']}  {r['candidate_type']}  {a:.0f} m²" if a >= 10 else \
                f"{r['_num'] or r['display_name'][:6]} {a:.1f}"
            page.insert_text(p + (5, -4), label, fontsize=9 if a >= 10 else 6, color=(0, 0, 0))
        xs = [x for ps in pt for x, _ in ps]
        ys = [y for ps in pt for _, y in ps]
        clip = pymupdf.Rect(min(xs) - 40, min(ys) - 40, max(xs) + 40, max(ys) + 40) & page.rect
        page.insert_text((clip.x0 + 10, clip.y0 + 22), f"{code} — phase 2 rooms by type (red dashed = review needed)",
                         fontsize=14, color=(0, 0, 0))
        pix = page.get_pixmap(clip=clip, matrix=pymupdf.Matrix(3000 / clip.width, 3000 / clip.width))
        p = out / f"{code}-rooms.png"
        pix.save(p)
        paths.append(p)
    return paths


def _hex(rgb) -> str:
    return "#" + "".join(f"{round(255 * c):02x}" for c in rgb)


def _brief(project, res: dict, qs: list, regs: list, t) -> dict:
    """Opening summary of the phase 2 page, in building terms: what this phase decides, the reading in a few facts, and
    checks with advice computed from the reading (where to look)."""
    cfg = project.cfg
    try:
        card = yaml.safe_load(project.layout.card.read_text()) or {}
    except (OSError, ValueError, AttributeError):
        card = {}
    rows, recon = res["rows"], res["recon"]
    name = (card.get("identity") or {}).get("name") or cfg.get("name") or project.root.name
    useful = sum(r["useful_area_m2"] for r in rows)
    hs = [z["height_m"] for z in recon if z.get("height_m")]
    types: dict = {}
    for r in rows:
        types.setdefault(r["candidate_type"], []).append(r)

    def count(keys) -> list[tuple]:
        n: dict = {}
        for k in keys:
            n[k] = n.get(k, 0) + 1
        return sorted(n.items(), key=lambda g: -g[1])

    def area(rr) -> str:
        return f"{sum(r['useful_area_m2'] for r in rr):,.0f} m²"

    outside = [r for r in rows if r["thermal_envelope"] == "outside"]
    facts = [[t("f11.b.storeys"), f"{len(recon)}: " + ", ".join(str(z["storey"]).replace("_", " ") for z in recon)
              + (f" · {min(hs):.2f}-{max(hs):.2f} m" if hs else "")],
             [t("f11.b.rooms"), t("f11.b.rooms_v", n=len(rows), types=len(types), area=f"{useful:,.0f}")],
             [t("f11.b.outside"), ", ".join(f"{r['display_name']} ({r['net_area_m2']:.0f} m²)" for r in outside) or t("f11.b.nothing")]]
    if res["systems"]:
        inside = [r for r in rows if r not in outside]
        facts.append([t("f11.b.systems"), "; ".join(f"{t(f'f0.cond.{k}')} {area(rr)}" for k in SYSTEMS
                                                    if (rr := [r for r in inside if r["system"] == k]))])
    ducts = set(res["checks"]["absorbed_guids"])
    if ducts:
        facts.append([t("f11.b.ducts"), t("f11.b.ducts_v", n=len(ducts))])
    left_out = [e for e in res["excluded"] if e["guid"] not in ducts]
    facts.append([t("f11.b.left_out"), f"{len(left_out)}: " + "; ".join(
        f"{n} {k}" for k, n in count((e["reason"] or t("f11.no_reason")).split(" (")[0] for e in left_out))])
    checks = []
    cov = [(z, z["rooms_useful_m2"] / z["gfa_objects_m2"]) for z in recon if z.get("gfa_objects_m2")]
    if cov:
        low = [f"{z['storey']} {100 * c:.0f} %" for z, c in cov if c < 0.80 or c > 0.97]
        rng = f"{100 * min(c for _, c in cov):.0f}-{100 * max(c for _, c in cov):.0f} %"
        checks.append({"level": "warn" if low else "ok", "title": t("f11.b.cover"), "text": t("f11.b.cover_t", range=rng) + " " + (
            t("f11.b.cover_low", where=", ".join(low)) if low else t("f11.b.cover_ok"))})
    small = [r for r in rows if r["net_area_m2"] < 2.0]
    if small:
        checks.append({"level": "warn", "title": t("f11.b.small", n=len(small)), "text": t(
            "f11.b.small_t", what=", ".join(f"{n} {k}" for k, n in count(r["candidate_type"] for r in small)))})
    rare = sorted(k for k, v in types.items() if len(v) == 1)
    checks.append({"level": "ok", "title": t("f11.b.types", n=len(types)),
                   "text": t("f11.b.types_t") + (" " + t("f11.b.types_rare", what=", ".join(rare)) if rare else "")})
    vre = re.compile((cfg.get("ifcplan") or {}).get("vertical") or "STAIR|LIFT", re.IGNORECASE)
    for k, v in types.items():
        if vre.search(k) or any(vre.search(r["display_name"]) for r in v):
            on = {r["_level"] for r in v}
            missing = [str(z["storey"]).replace("_", " ") for z in recon if z["level"] not in on]
            checks.append({"level": "warn" if missing else "ok", "title": t("f11.b.stack_no" if missing else "f11.b.stack_ok", type=k),
                           "text": t("f11.b.stack_no_t", where=", ".join(missing)) if missing else t("f11.b.stack_ok_t")})
    need = [r for r in rows if r["review"] == "needed"]
    if need:
        checks.append({"level": "warn", "title": t("f11.b.need", n=len(need)), "text": t("f11.b.need_t", what=", ".join(
            f"{k} ({n})" if n > 1 else k for k, n in count(r["display_name"] for r in need)[:8]))})
    pts = res["phase1"]
    if pts:
        left = [p["id"] for p in pts if not p["answer"]]
        checks.append({"level": "warn" if left else "ok", "title": t("f11.b.phase1", n=len(pts)),
                       "text": t("f11.b.phase1_open", what=", ".join(left)) if left else t("f11.b.phase1_ok")})
    return {"lead": t("f11.b.lead", name=name, storeys=len(recon), rooms=len(rows), area=f"{useful:,.0f}"),
            "decide_h": t("f11.b.decide"), "decide": [t(f"f11.b.decide.{i}") for i in range(1, 5)],
            "facts_h": t("f11.b.facts"), "facts": facts, "look_h": t("f11.b.look"), "checks": checks,
            "status": t("f11.b.status", ok=sum(c["level"] == "ok" for c in checks), n=len(checks), questions=len(qs)),
            "next": t("f11.b.next")}


def blockers(project, rev: Path, with_corrections: bool = False) -> list[str]:
    """Why phase 2 cannot be closed with this revision (format 2), each with what to do; empty when it can."""
    from bim2osm.layout import phase_file
    from bim2osm.package import feedback_problems

    f = phase_file(rev, "checks.json")
    if not f.exists():
        return [f"{rev.name} has no checks.json: run bim2osm run <project> --from 2"]
    c = json.loads(f.read_text())
    out = [f"{name}: {', '.join(map(str, c[k][:8]))}" for k, name in (
        ("unknown_types", "rooms without a type"), ("exclusions_without_reason", "left out without a reason"),
        ("markers_outside_room", "rooms whose marker is outside them"), ("types_without_definition", "room types without a definition"),
        ("useful_gt_net", "rooms with more useful than net area"), ("register_problems", "registers"),
        ("phase1_open", "points phase 1 left for this phase, with no answer")) if c.get(k)]
    if not c.get("coverage_ok", True):
        out.append("some spaces of the IFC are neither a room nor left out")
    reg = phase_file(rev, "registers.yaml")
    reg = (yaml.safe_load(reg.read_text(encoding="utf-8")) or {}) if reg.exists() else {}
    edits = ("change", "reject", "change_type", "not_a_room", "is_a_room", "same_volume", "missing_room")
    return out + feedback_problems(rev, reg.get("questions") or [], with_corrections, lambda x: x.get("action") in edits,
                                   "apply it and write the next revision (bim2osm run <project> --from 2)")


def _review_page(project, res: dict, out: Path, rev: str) -> Path:
    """review.html of the F1.1 gate (bim2osm.review_page): building context, results, plans with clickable rooms,
    room types, questions, assumptions, export. Context lines and images come from `<agent folder>/context.yaml`
    (`lines`, `source`, `images: [{path, caption}]`, paths relative to the project)."""
    import pymupdf

    from bim2osm import review_page as rp
    from bim2osm.i18n import Texts, language

    cfg, pcfg = project.cfg, project.cfg.get("programme", {})
    t = Texts(language(cfg))
    colors = {t: _hex(c) for t, c in _colors(cfg, [x["room_type"] for x in res["types"]]).items()}
    c = res["checks"]
    spaces = json.loads((plans_of(work_dir(project.root)) / SPACES).read_text())
    zre = re.compile(pcfg["apartments"]["match"]) if pcfg.get("apartments") else None
    zones = [s for s in spaces if zre and s["kind"] == "excluded" and s.get("polygon") and zre.search(_text(s))]

    def unit_label(z):
        m = re.search(pcfg["apartments"].get("label", ".+"), str(z.get("name") or ""))
        return m.group(0) if m else str(z.get("name"))
    poly = {s["guid"]: s.get("polygon") for s in spaces}
    excluded = [{"id": e["guid"], "level": e["level"], "name": " ".join(x for x in (e["long_name"], e["name"]) if x),
                 "reason": e["reason"] or t("f11.no_reason"), "group": (e["reason"] or t("f11.no_reason")).split(" (")[0],
                 "area": f"{float(e['area'] or 0):.1f}"} for e in sorted(res["excluded"], key=lambda e: -float(e["area"] or 0))]
    plans = []
    doc = pymupdf.open(project.root / cfg["pdf"]) if cfg.get("pdf") else None
    for code in res["levels"]:
        rs = [r for r in res["rows"] if r["_level"] == code]
        if doc is None or not rs:
            continue
        page = doc[rs[0]["page"]]
        view = cfg.get("views", {}).get(code) or {}
        north, k = rp.north_and_scale(cfg, view)
        hpt = float(view.get("bbox_pt", [0, 0, 0, page.rect.height])[3])
        def to_pt(pts, k=k, hpt=hpt):
            return [(x / k, hpt - y / k) for x, y in pts]
        rooms = [{"id": r["id"], "points": to_pt(r["_poly"]), "colour": colors.get(r["candidate_type"], "#ff00ff"),
                  "review": r["review"] == "needed", "at": (r["x"], r["y"]), "name": r["display_name"].split(" + ")[0]
                  if r.get("merged_from") else r["display_name"], "type": r["candidate_type"], "area": r["net_area_m2"],
                  "short": r["_num"] or r["candidate_type"].split(" ")[0],
                  "parts": [{"points": to_pt(d), "name": f"{n} · {a:.1f} m²"} for n, a, d in r.get("_absorbed", [])]}
                 for r in sorted(rs, key=lambda r: -Polygon(r["_poly"]).area)]
        units = [{"points": to_pt(z["polygon"]), "label": f"{unit_label(z)} · {z.get('long_name') or ''} · {float(z['area']):.0f} m²"}
                 for z in zones if z["level"] == code]
        gaps = [{"id": f"U-{code}-{i}", "points": to_pt(u["polygon"]), "label": t("f11.gap_label", area=u["area_m2"])}
                for i, u in enumerate(x for x in c.get("unassigned_areas", []) if x["level"] == code)]
        xs = [x for r in rooms for x, _ in r["points"]]
        ys = [y for r in rooms for _, y in r["points"]]
        clip = pymupdf.Rect(min(xs) - 45, min(ys) - 45, max(xs) + 45, max(ys) + 45)
        from bim2osm.ifcplan import W_OUTLINE, W_SPACE

        z = res["recon"][res["levels"].index(code)]
        out_ = [{**x, "points": to_pt(poly[x["id"]])} for x in excluded if x["level"] == code and poly.get(x["id"])]
        plans.append({"code": code, "label": t("f11.storey_label", storey=z["storey"], n=z["rooms"]), "units": bool(units),
                      "gaps": bool(gaps), "frame": {"m_per_pt": k, "y0_pt": hpt},  # inverse of to_pt
                      "svg": rp.plan_svg(page, clip, rooms, units, gaps, north, k, skip_widths=(W_OUTLINE, W_SPACE), excluded=out_),
                      "legend": [[t, colors.get(t, "#ff00ff")] for t in sorted({r["candidate_type"] for r in rs})]})
    items = [{"id": r["id"], "level": r["_level"], "name": r["display_name"], "type": r["candidate_type"],
              "colour": colors.get(r["candidate_type"], "#ff00ff"), "area": f"{r['net_area_m2']:.1f}",
              "review": r["review"] == "needed", "check": r["description"], "unit": r.get("apartment", ""),
              "fields": [[k_, v] for k_, v in ((t("f11.field.definition"), r["type_definition"]),
                                                (t("f11.field.spaces"), "" if r.get("_polygon") else r.get("merged_from") or r["name"]),
                                                (t("f11.field.use_code"), f"{r.get('use_code', '')} {r.get('use', '')}".strip() if pcfg.get("occupancy_codes") else ""),
                                                (t("f11.field.useful"), f"{r['useful_area_m2']:.1f} m²"),
                                                (t("f11.field.envelope"), t(f"f0.cond.{r['thermal_envelope']}") if res["systems"] else r["thermal_envelope"]),
                                                (t("f11.field.system"), (t(f"f0.cond.{r['system']}") + (f" ({r['system_source']})" if r["system_source"] else "")) if res["systems"] else ""),
                                                (t("f11.field.absorbed"), r["absorbed"]),
                                                (t("f11.field.provenance"), r["provenance"])) if v]}
             for r in res["rows"]]
    groups: dict = {}
    for e in res["excluded"]:
        key = (e["reason"] or t("f11.no_reason")).split(" (")[0]
        g = groups.setdefault(key, [0, 0.0])
        g[0] += 1
        g[1] += float(e["area"] or 0)
    agent = project.layout.programme_notes.parent
    ctx_cfg = yaml.safe_load((agent / "context.yaml").read_text()) if (agent / "context.yaml").exists() else {}
    context = {}
    if ctx_cfg or zones:
        context = {"lines": ctx_cfg.get("lines", []), "source": ctx_cfg.get("source", ""),
                   "images": [{"src": rp.data_uri(project.root / im["path"]), "caption": im.get("caption", "")}
                              for im in ctx_cfg.get("images", [])], "tables": []}
        if zones:
            rows_u = []
            for z in sorted(zones, key=lambda z: (res["levels"].index(z["level"]) if z["level"] in res["levels"] else 0, str(z["name"]))):
                lab = unit_label(z)
                rr = [r for r in res["rows"] if r.get("apartment") == lab]
                rows_u.append([lab, z["level"], z.get("long_name") or "", f"{float(z['area']):.1f}", len(rr),
                               f"{sum(r['net_area_m2'] for r in rr):.1f}"])
            context["tables"].append({"title": t("f11.apartments"), "head": [t(f"f11.apartments.{x}") for x in (
                "apartment", "storey", "programme", "zone", "rooms", "net")], "rows": rows_u, "num": [3, 4, 5]})
    qs, regs = rp.from_registers(res["registers"], project.root, t.lang)
    regs = [{"id": p["id"], "kind": t("f11.phase1"), "text": p["text"],
             "detail": t("f11.phase1.answer", answer=p["answer"]) if p["answer"] else t("f11.phase1.open")} for p in res["phase1"]] + regs
    for u in c.get("unassigned_areas", []):
        regs.insert(0, {"id": f"U-{u['level']}", "kind": t("kind.area"), "detail": t("f11.gap_detail"),
                        "text": t("f11.gap_text", area=u["area_m2"], level=u["level"])})
    data = {
        "project": cfg.get("name") or project.root.name, "gate": "F1.1", "revision": rev,
        "phase": t.phase("1.1", short=True), "phase_number": "2", "title": f"{cfg.get('name') or project.root.name} · {t.phase('1.1')} · {rev}",
        "folder": f"{project.layout.subphase_rel('1.1')}/revisions/{rev}/", "context": context,
        "lang": t.lang,
        "kpis": [[len(res["levels"]), t("f11.kpi.storeys")],
                 [c["rooms"], t("f11.kpi.rooms", derived=len(c["derived_rooms"]), merged=len(c.get("merged_rooms", [])))],
                 [c["room_types"], t("f11.kpi.types")], [f"{c['net_area_total_m2']:,.0f} m²", t("f11.kpi.net")],
                 [f"{c['useful_area_total_m2']:,.0f} m²", t("f11.kpi.useful")],
                 [c["excluded"], t("f11.kpi.excluded")], [c["review_needed"], t("f11.kpi.check")]],
        "tables": [
            {"title": t("f11.plan"), "head": [t(f"f11.plan.{x}") for x in ("item", "value", "source")],
             "rows": [[t.same("f11.planrow.", p["item"]), p["value"], t.same("f11.planrow.", p["source"])] for p in res["plan"]]},
            {"title": t("f11.storeys"), "head": [t(f"f11.storeys.{x}") for x in (
                "level", "storey", "elevation", "height", "rooms", "net", "outline", "ratio")],
             "rows": [[z["level"], z["storey"], z["ifc_elevation_m"], z["height_m"], z["rooms"], z["rooms_net_m2"],
                       z["outline_m2"], f"{100 * z['net_share_of_outline']:.0f} %" if z["net_share_of_outline"] else ""]
                      for z in res["recon"]], "num": [2, 3, 4, 5, 6, 7]},
            {"title": t("f11.excluded"), "head": [t(f"f11.excluded.{x}") for x in ("reason", "spaces", "area")],
             "rows": [[k_, v[0], f"{v[1]:.1f}"] for k_, v in sorted(groups.items(), key=lambda g: -g[1][0])], "num": [1, 2]}],
        "plans": plans, "plan_note": t("f11.plan_note"), "items": items, "excluded": excluded,
        "types": [{"type": x["room_type"], "colour": colors.get(x["room_type"], "#ff00ff"), "definition": x["definition"],
                   "rooms": x["rooms"], "net": f"{x['net_area_m2']:.1f}", "share": x["share_pct"]} for x in res["types"]],
        "questions": qs, "registers": regs,
        "notes": [t("f11.note")]}
    data["brief"] = _brief(project, res, qs, regs, t)
    for x in (data["tables"][0], data["tables"][2]):  # how the storeys were read, what was left out: the summary says it
        x["audit"] = True
    return rp.write(out / "review.html", data)


def _columns(res: dict) -> list[str]:
    return COLUMNS + (ENERGY_COLUMNS if res.get("systems") or res["checks"].get("absorbed") else [])


def _xlsx(res: dict, path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "programme"
    ws.append(_columns(res))
    for r in res["rows"]:
        ws.append([r[c] for c in _columns(res)])
    for c in ws[1]:
        c.font = Font(bold=True)
    for row in ws.iter_rows(min_row=2):
        if row[COLUMNS.index("review")].value == "needed":
            for c in row:
                c.fill = PatternFill("solid", fgColor="FFF0EC")
    ws.freeze_panes = "B2"
    for title, data in (("storeys", res["recon"]), ("plan normalisation", res.get("plan", [])),
                        ("room types", res["types"]), ("excluded", res["excluded"])):
        s = wb.create_sheet(title)
        if data:
            s.append(list(data[0]))
            for x in data:
                s.append(list(x.values()))
    wb.save(path)


def write(project, rev: str | None = None, out: Path | None = None, images: bool = True) -> dict:
    """Write the F1.1 package of revision `rev` (default: the next free `r<k>`: method/F1/ in format 0,
    F1-understand/1.1-programme/revisions/ in format 1, which also writes review.md and the README)."""
    lay = project.layout
    f1 = lay.revisions("1.1") if lay.v1 else project.root / "method" / "F1"
    rev = rev or _next_rev(f1, pad=lay.v2)
    out = out or f1 / rev
    out.mkdir(parents=True, exist_ok=True)
    res = build(project)
    with open(out / "programme.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, _columns(res) + (CONTEXT_COLUMNS if res.get("context") else []), extrasaction="ignore")
        w.writeheader()
        w.writerows(res["rows"])
    if res["types"]:
        with open(out / "room-types.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, list(res["types"][0]))
            w.writeheader()
            w.writerows(res["types"])
    (out / "registers.yaml").write_text(yaml.safe_dump(res["registers"], sort_keys=False, allow_unicode=True,
                                                       width=120))
    (out / "excluded.json").write_text(json.dumps(res["excluded"], indent=1, ensure_ascii=False))
    (out / "checks.json").write_text(json.dumps({**res["checks"], "storeys": res["recon"]}, indent=1,
                                                ensure_ascii=False))
    _xlsx(res, out / "programme.xlsx")
    if images:
        _plan_images(project, res, out)
    _review_page(project, res, out, rev)
    man = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.iterdir())
           if p.is_file() and not p.name.startswith("~$") and p.name != "manifest.json"}
    (out / "manifest.json").write_text(json.dumps({"package": f"{package_name('1.1', project.layout.format)}/{rev}", "files": man}, indent=1))
    res = {**res, "out": out, "rev": rev}
    if lay.v1 and out.parent == f1:
        from bim2osm.package import deliver

        plan = [f"{p['item']}: {p['value']} ({p['source']})" for p in res["plan"]]
        deliver(project.root, "1.1", out, summary(res)[:2] + plan,
                ["review.html (open it in a browser: results, plans with every room, questions, Export feedback)",
                 "programme.xlsx (sheets programme, storeys, plan normalisation)"]
                + sorted(p.name for p in out.glob("*-rooms.png")))
    return res


def summary(res: dict) -> list[str]:
    """The lines to paste in the chat at the gate."""
    c = res["checks"]
    per = " · ".join(f"{x['level']} {x['rooms']}" for x in res["recon"])
    nores = len(c["exclusions_without_reason"])
    markers = "ok" if not c["markers_outside_room"] else c["markers_outside_room"]
    lines = [(f"Phase 2 {res['rev']}: {c['rooms']} rooms ({len(c['derived_rooms'])} derived), {c['excluded']} excluded "
              f"({'all with reason' if not nores else f'{nores} WITHOUT reason'}), "
              f"{c['room_types']} room types, {len(c['unknown_types'])} unknown"),
             (f"net {c['net_area_total_m2']} m², useful {c['useful_area_total_m2']} m²; markers inside: {markers}; "
              f"review needed: {c['review_needed']}; questions {c['questions']}, carry {c['carry_items']}"),
             f"{per}   -> {res['out']}"]
    if c.get("absorbed"):
        lines.append(f"{c['absorbed']} small ducts absorbed by the room beside them")
    if c.get("phase1_open"):
        lines.append(f"CHECK points of phase 1 with no answer: {', '.join(c['phase1_open'])} (phase1 in programme-notes.yaml)")
    if not res["systems"]:
        lines.append("CHECK no programme.systems: which system each room has is not stated")
    if not c["ok"]:
        for k in ("unknown_types", "exclusions_without_reason", "markers_outside_room", "types_without_definition",
                  "useful_gt_net", "register_problems"):
            if c[k]:
                lines.append(f"CHECK {k}: {c[k][:12]}{' ...' if len(c[k]) > 12 else ''}")
        if not c["coverage_ok"]:
            lines.append("CHECK coverage: rooms + exclusions != IFC spaces")
    return lines
