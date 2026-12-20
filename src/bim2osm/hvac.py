"""What the HVAC design puts in each room: air terminals by air unit (supply / extract) and emitters (phase 5, zones).

Reads the HVAC IFC of the package (`zones.hvac.ifc`, ingested into 00-inputs/ifc) and the architectural IFC of the plans
(`ifcplan.ifc`); places every air terminal and emitter in the IfcSpace of the architectural IFC that holds it (plan
footprint within `near_m`, height within the space). Both IFCs are read in world coordinates, each in its own length
unit. The result is cached in `99-work/05-zones/hvac-rooms.json` and rebuilt only when either IFC changes.

project.json "zones": {"hvac": {
    "ifc": "00-inputs/ifc/<HVAC>.ifc",
    "air": {"pattern": "^(?P<unit>\\d{3})(?P<kind>TK|PK|K)", "supply": ["TK", "K"], "extract": ["PK"]},
    "emitters": [{"class": "IfcCooledBeam", "type": "(?i)atrium", "label": "radiant panel", "heats": true, "cools": true},
                 {"class": "IfcSpaceHeater", "label": "radiator", "heats": true}],
    "near_m": 0.6, "why": "..."}}
`air.pattern` reads the system name an air terminal is assigned to (IfcRelAssignsToGroup → IfcSystem): group `unit` is
the air unit, group `kind` says supply or extract. Each emitter rule matches an IFC class and, optionally, the type name
(regex); the first rule that matches gives the label. Terminals of other systems and elements no rule matches are counted
and left out.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

AIR_CLASSES = ("IfcAirTerminal",)
EMITTER_CLASSES = ("IfcCooledBeam", "IfcSpaceHeater", "IfcCoil", "IfcUnitaryEquipment", "IfcFan")


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _rooms(ark) -> list[dict]:
    """IfcSpace footprints and height range of the architectural IFC, in world coordinates (m)."""
    import numpy as np
    from ifcopenshell import geom
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    st = geom.settings()
    st.set(st.USE_WORLD_COORDS, True)
    rooms = []
    for sp in ark.by_type("IfcSpace"):
        try:
            sh = geom.create_shape(st, sp)
        except RuntimeError:  # a space without a body: nothing can sit in it
            continue
        v = np.array(sh.geometry.verts).reshape(-1, 3)
        f = np.array(sh.geometry.faces).reshape(-1, 3)
        tris = [Polygon(v[t][:, :2]) for t in f]
        fp = unary_union([t for t in tris if t.area > 1e-6]).buffer(0)
        if fp.is_empty:
            continue
        rooms.append({"guid": sp.GlobalId, "fp": fp, "z0": float(v[:, 2].min()), "z1": float(v[:, 2].max())})
    return rooms


def locate(project, force: bool = False) -> dict:
    """{"rooms": {IfcSpace guid: {"supply": [unit], "extract": [unit], "emitters": {label: n}, "heats": bool,
    "cools": bool}}, ...}; cached by the two IFCs' SHA256."""
    import ifcopenshell
    import ifcopenshell.util.element as uel
    import ifcopenshell.util.placement as upl
    import ifcopenshell.util.unit as uunit
    from shapely.geometry import Point

    hcfg = (project.cfg.get("zones") or {}).get("hvac") or {}
    if not hcfg.get("ifc"):
        return {}
    hp, ap = project.root / hcfg["ifc"], project.root / project.cfg["ifcplan"]["ifc"]
    out = project.work / "05-zones" / "hvac-rooms.json"
    key = {"hvac_sha256": _sha(hp), "ifc_sha256": _sha(ap), "rules": {k: hcfg.get(k) for k in ("air", "emitters", "near_m")}}
    if out.exists() and not force:
        old = json.loads(out.read_text())
        if old.get("key") == key:
            return old
    ark, hv = ifcopenshell.open(str(ap)), ifcopenshell.open(str(hp))
    rooms = _rooms(ark)
    scale = uunit.calculate_unit_scale(hv)  # placements in the HVAC IFC's own length unit (often mm)
    near = float(hcfg.get("near_m", 0.6))
    systems = defaultdict(list)
    for rel in hv.by_type("IfcRelAssignsToGroup"):
        if rel.RelatingGroup and rel.RelatingGroup.is_a("IfcSystem"):
            for o in rel.RelatedObjects or ():
                systems[o.id()].append(rel.RelatingGroup.Name or "")
    acfg = hcfg.get("air") or {}
    apat = re.compile(acfg["pattern"]) if acfg.get("pattern") else None
    rules = [(r["class"], re.compile(r["type"]) if r.get("type") else None, r) for r in hcfg.get("emitters", [])]
    res: dict[str, dict] = {}
    left = Counter()

    def room_of(x, y, z):
        p, best = Point(x, y), None
        for r in rooms:
            if r["z0"] - 0.3 <= z <= r["z1"] + 0.6:
                d = r["fp"].distance(p)
                if d < near and (best is None or d < best[0]):
                    best = (d, r["guid"])
        return best[1] if best else None

    def slot(g):
        return res.setdefault(g, {"supply": set(), "extract": set(), "emitters": Counter(), "heats": False, "cools": False})

    for cls in AIR_CLASSES + EMITTER_CLASSES:
        for e in hv.by_type(cls):
            try:
                m = upl.get_local_placement(e.ObjectPlacement)
            except (AttributeError, TypeError):  # no placement of its own
                left["no placement"] += 1
                continue
            x, y, z = (float(c) * scale for c in m[:3, 3])
            t = uel.get_type(e)
            tname = (t.Name if t else "") or e.Name or ""
            if cls in AIR_CLASSES:
                hits = [mm for s in systems.get(e.id(), []) if apat and (mm := apat.search(s))]
                if not hits:
                    left["air terminal of another system"] += 1
                    continue
                g = room_of(x, y, z)
                if g is None:
                    left["air terminal in no room"] += 1
                    continue
                for mm in hits:
                    side = "supply" if mm.group("kind") in acfg.get("supply", []) else \
                        "extract" if mm.group("kind") in acfg.get("extract", []) else None
                    if side:
                        slot(g)[side].add(mm.group("unit"))
                continue
            rule = next((r for c, tp, r in rules if c == cls and (tp is None or tp.search(tname))), None)
            if rule is None:
                left[f"{cls} no rule"] += 1
                continue
            g = room_of(x, y, z)
            if g is None:
                left[f"{rule['label']} in no room"] += 1
                continue
            s = slot(g)
            s["emitters"][rule["label"]] += 1
            s["heats"] |= bool(rule.get("heats"))
            s["cools"] |= bool(rule.get("cools"))
    data = {"key": key, "rooms": {g: {"supply": sorted(s["supply"]), "extract": sorted(s["extract"]),
                                      "emitters": dict(s["emitters"]), "heats": s["heats"], "cools": s["cools"]}
                                  for g, s in res.items()},
            "left_out": dict(left), "rooms_read": len(rooms)}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1))
    return data
