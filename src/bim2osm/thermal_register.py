"""Register of the thermal values the building IFC declares, an input for a later tool: it changes no
geometry, construction or OSM. Written by ``deliver`` as ``work/B/thermal-register.csv`` + ``.json``.

What is read: every IfcElement (any class) of the building IFC(s) of the project (``ifc_openings.source`` and
``ifcplan.ifc``; the site IFCs of the shading rules are not read), its own property and quantity sets and those of
its type (IfcRelDefinesByType). Properties: the U value (``U_NAMES``) and the solar heat gain coefficient g
(``G_NAMES``), names compared without case, spaces, hyphens or underscores. Per element and property (normalized
name): when the occurrence declares it, its type does not count (IFC rule); within the winning source the same value
in two sets counts once (under the first set), different values in different sets are each a declaration (the element
is in both rows and ``note`` says so).

One row per (source file, IFC class, property, property set, occurrence/type, value, unit) with the number of
elements, the class total, how many of each are flagged IsExternal (occurrence, else type), the type names and the
element GUIDs.

Units: the property's own unit if it has one, else the unit assignment of the IFC project for
THERMALTRANSMITTANCEUNIT, else W/(m2K) "assumed". g is dimensionless.

``possible_template`` (simple rule): yes when the property has a single value in its class (every element of the
class that declares it gives the same value) and that value is carried by two or more different types (IFC type
entities: two types with the same name or none count as two); ``note``
also says when the same value is declared by other classes. It is a flag to check, not a verdict.

The IFC reads in seconds (an 80 MB Revit export: about 2 s, 0.35 GB), so nothing is cached.
"""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from pathlib import Path

from bim2osm.layout import schema_of

COLUMNS = ["source_file", "ifc_class", "property", "quantity", "pset", "source", "value", "unit", "unit_source",
           "elements", "class_total", "external", "class_external", "types", "type_names", "possible_template", "note", "guids"]
NUMBERS = {"value", "elements", "class_total", "external", "class_external", "types"}  # every other column is text (a GUID may read as a number)
U_NAMES = {"thermaltransmittance", "thermaltransmittancesummer", "thermaltransmittancewinter", "uvalue",
           "heattransfercoefficient(u)", "heattransfercoefficient"}
G_NAMES = {"solarheatgaincoefficient", "solarheatgaintransmittance", "gvalue", "solarfactor", "shgc", "gfactor"}
DEFAULT_U = "W/(m2K)"
NOTE_EMPTY = "the IFC declares no thermal value (U or g) on any element"
NOTE_NO_IFC = "no building IFC registered in project.json (ifc_openings.source / ifcplan.ifc) or its file is missing"


def _key(name: str) -> str:
    return re.sub(r"[\s_\-]", "", name or "").lower()


def quantity(name: str) -> str | None:
    k = _key(name)
    return "U" if k in U_NAMES else "g" if k in G_NAMES else None


def sources(project) -> list[Path]:
    cfg = project.cfg
    rel = [(cfg.get("ifc_openings") or {}).get("source"), (cfg.get("ifcplan") or {}).get("ifc")]
    return [p for p in dict.fromkeys(project.root / r for r in rel if r) if p.exists()]


def _unit_text(unit) -> str | None:
    """A readable text for an IFC unit; W/(m2K) for the SI one (kg s-3 K-1, or with degree Celsius)."""
    if unit is None:
        return None
    if unit.is_a("IfcDerivedUnit"):
        dims = {}
        for e in unit.Elements:
            u = e.Unit
            name = getattr(u, "Name", None)
            prefix = getattr(u, "Prefix", None)
            label = f"{prefix or ''}{name}".upper() if name else str(u)
            dims[label] = dims.get(label, 0) + e.Exponent
        if {k: v for k, v in dims.items() if v} in ({"KILOGRAM": 1, "SECOND": -3, "KELVIN": -1},
                                                    {"KILOGRAM": 1, "SECOND": -3, "DEGREE_CELSIUS": -1}):
            return DEFAULT_U
        return " ".join(f"{k.lower()}^{v}" for k, v in dims.items() if v)
    if unit.is_a("IfcNamedUnit") and hasattr(unit, "Name") and unit.Name:
        return str(unit.Name)
    return getattr(unit, "Name", None) or str(unit)


def _project_unit(f) -> str | None:
    for project in f.by_type("IfcProject"):
        for u in getattr(project.UnitsInContext, "Units", None) or []:
            if getattr(u, "UnitType", None) == "THERMALTRANSMITTANCEUNIT":
                return _unit_text(u)
    return None


def _props(definitions) -> list[tuple[str, str, object, object]]:
    """(set name, property name, value, own unit) of the thermal properties of property/quantity sets."""
    out = []
    for d in definitions or []:
        if d.is_a("IfcPropertySet"):
            for p in d.HasProperties or []:
                if p.is_a("IfcPropertySingleValue") and quantity(p.Name) and p.NominalValue is not None:
                    out.append((d.Name, p.Name, p.NominalValue.wrappedValue, p.Unit))
        elif d.is_a("IfcElementQuantity"):
            for q in d.Quantities or []:
                if quantity(q.Name):
                    v = next((x for a, x in q.get_info(recursive=False).items() if a.endswith("Value")), None)
                    if v is not None:
                        out.append((d.Name, q.Name, v, getattr(q, "Unit", None)))
    return out


def _external(definitions) -> bool | None:
    """IsExternal of the property sets, None when they do not say."""
    for d in definitions or []:
        if d.is_a("IfcPropertySet"):
            for p in d.HasProperties or []:
                if p.Name == "IsExternal" and p.is_a("IfcPropertySingleValue") and p.NominalValue is not None:
                    return bool(p.NominalValue.wrappedValue)
    return None


def _unit(q, punit, project_unit) -> tuple[str, str]:
    if q == "g":
        return "-", "dimensionless"
    if punit is not None:
        return _unit_text(punit), "property"
    if project_unit:
        return project_unit, "IFC unit assignment"
    return DEFAULT_U, "assumed"


def _declarations(occ: list, tps: list) -> dict[str, list[tuple[str, str, str, object, object]]]:
    """Per property (normalized name): what the element declares, the element's own sets over its type's; within
    the winning source one declaration per distinct value (the same value in two sets counts once, under the first)."""
    out: dict[str, list] = {}
    for src, props in (("occurrence", occ), ("type", tps)):
        mine: dict[str, list] = {}
        for pset, name, value, punit in props:
            value = round(float(value), 6) if isinstance(value, (int, float)) else value
            got = mine.setdefault(_key(name), [])
            if all(v != value for _, _, _, v, _ in got):
                got.append((src, pset, name, value, punit))
        for k, decl in mine.items():
            out.setdefault(k, decl)  # the occurrence came first: its type does not count for that property
    return out


def read(path: Path) -> list[dict]:
    """The register rows of one IFC file (see the module text)."""
    import ifcopenshell
    import ifcopenshell.util.element as ue

    path = Path(path)
    f = ifcopenshell.open(str(path))
    project_unit = _project_unit(f)
    groups: dict[tuple, dict] = {}
    totals: dict[str, int] = defaultdict(int)
    external: dict[str, int] = defaultdict(int)
    for el in f.by_type("IfcElement"):
        cls = el.is_a()
        totals[cls] += 1
        own = [r.RelatingPropertyDefinition for r in el.IsDefinedBy or [] if r.is_a("IfcRelDefinesByProperties")]
        typ = ue.get_type(el)
        typ_sets = getattr(typ, "HasPropertySets", None) if typ else None
        ext = _external(own)
        ext = _external(typ_sets) if ext is None else ext
        external[cls] += bool(ext)
        for decl in _declarations(_props(own), _props(typ_sets)).values():
            for src, pset, name, value, punit in decl:
                q = quantity(name)
                unit, how = _unit(q, punit, project_unit)
                k = (path.name, cls, name, pset, src, value, unit)
                g = groups.setdefault(k, {"quantity": q, "unit_source": how, "types": {}, "guids": [], "ext": 0,
                                          "conflicting": 0})
                g["guids"].append(el.GlobalId)
                g["ext"] += bool(ext)
                g["conflicting"] += len(decl) > 1
                if typ is not None:
                    g["types"][typ.id()] = typ.Name or f"<unnamed {typ.is_a()} #{typ.id()}>"
    rows = []
    for (src_file, cls, name, pset, src, value, unit), g in groups.items():
        rows.append({"source_file": src_file, "ifc_class": cls, "property": name, "quantity": g["quantity"],
                     "pset": pset, "source": src, "value": value, "unit": unit, "unit_source": g["unit_source"],
                     "elements": len(g["guids"]), "class_total": totals[cls],
                     "external": g["ext"], "class_external": external[cls], "types": len(g["types"]),
                     "type_names": "; ".join(sorted(set(g["types"].values()))), "guids": " ".join(g["guids"]),
                     "_type_ids": set(g["types"]), "_conflicting": g["conflicting"]})
    _flag(rows)
    for r in rows:
        del r["_type_ids"], r["_conflicting"]
    return sorted(rows, key=lambda r: (r["source_file"], r["ifc_class"], r["property"], -r["elements"], str(r["value"])))


def _flag(rows: list[dict]) -> None:
    """Types are counted by IFC entity (two unnamed or same-named types stay two); properties by normalized name."""
    by_class = defaultdict(set)  # (file, class, property) -> values
    types = defaultdict(set)  # (file, class, property, value) -> type entity ids
    classes = defaultdict(set)  # (file, property, value) -> classes
    for r in rows:
        prop = _key(r["property"])
        by_class[(r["source_file"], r["ifc_class"], prop)].add(r["value"])
        types[(r["source_file"], r["ifc_class"], prop, r["value"])] |= r["_type_ids"]
        classes[(r["source_file"], prop, r["value"])].add(r["ifc_class"])
    for r in rows:
        prop = _key(r["property"])
        single = len(by_class[(r["source_file"], r["ifc_class"], prop)]) == 1
        n = len(types[(r["source_file"], r["ifc_class"], prop, r["value"])])
        r["possible_template"] = "yes" if single and n >= 2 else ""
        notes = []
        if r["possible_template"]:
            notes.append(f"one value for all {n} types of the class that declare it")
        others = sorted(classes[(r["source_file"], prop, r["value"])] - {r["ifc_class"]})
        if others:
            notes.append("same value in " + ", ".join(others))
        if r["_conflicting"]:
            notes.append(f"{r['_conflicting']} of these elements also declare another value in another set")
        r["note"] = "; ".join(notes)


def summary(rows: list[dict]) -> dict:
    """Per source file, per (class, property): elements that declare it (an element with two values counts in
    both), the class total of that file, and the distinct values."""
    out: dict[str, dict] = {}
    for r in rows:
        if not r.get("ifc_class"):
            continue
        k = f"{r['ifc_class']} {r['property']}"
        s = out.setdefault(r["source_file"], {}).setdefault(k, {"elements": 0, "class_total": r["class_total"],
                                                                "external": 0, "class_external": r["class_external"],
                                                                "values": []})
        s["elements"] += r["elements"]
        s["external"] += r["external"]
        if r["value"] not in s["values"]:
            s["values"].append(r["value"])
    return out


def write(project) -> dict:
    """``work/B/thermal-register.csv`` + ``.json``. Never raises: with no IFC, an empty IFC or a read error the files
    hold the header and a note (one note row per IFC that failed; the other IFCs keep their rows). When the files
    cannot be written, ``error`` says why."""
    rows, notes, srcs = [], [], []
    try:
        srcs = sources(project)
    except Exception as e:  # noqa: BLE001 - the register never stops a delivery
        notes.append(f"the IFC sources could not be resolved: {type(e).__name__}: {e}")
    failed = []
    for p in srcs:
        try:
            rows += read(p)
        except Exception as e:  # noqa: BLE001
            failed.append({"source_file": p.name, "elements": 0,
                           "note": f"{p.name} could not be read: {type(e).__name__}: {e}"})
    notes += [x["note"] for x in failed]
    if not rows and not notes:
        notes.append(NOTE_EMPTY if srcs else NOTE_NO_IFC)
    note = "; ".join(notes)
    s = summary(rows)
    got = {"rows": len(rows), "note": note, "summary": s}
    try:
        out = schema_of(project.work)
        out.mkdir(parents=True, exist_ok=True)
        csv_path, json_path = out / "thermal-register.csv", out / "thermal-register.json"
        with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:  # BOM: Excel opens UTF-8 correctly
            w = csv.DictWriter(fh, COLUMNS)
            w.writeheader()
            w.writerows(rows + failed if rows or failed else [{"note": note, "elements": 0}])
        json_path.write_text(json.dumps({"sources": [p.name for p in srcs], "note": note,
                                         "template_rule": "possible_template = one value of the property in its "
                                                          "class, carried by two or more types (IFC entities)",
                                         "summary": s, "rows": rows, "failed": failed}, indent=1))
        return {"csv": csv_path, "json": json_path, **got}
    except Exception as e:  # noqa: BLE001
        return {**got, "error": f"thermal register not written: {type(e).__name__}: {e}"}
