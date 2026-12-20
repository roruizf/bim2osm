"""Export the delivered OSM to other formats, optional and outside the gates.

    bim2osm export <project> [--to idf,gbxml,gltf] [--osm <file>] [--out <dir>]

Source: the OSM of the approved F3.1 (format 1: `F3-model/3.1-compile-deliver/<name>.osm`; disposition approved or
approved-with-corrections); its sha256 must be the one recorded at the approval (log/state.yaml gates.F3.1.hashes),
else the export stops with exit 1 (the approved OSM was edited by hand; `--osm` exports a file explicitly). If F3.1 is
not approved (no gate, rework-required) or is stale, the latest F3.1 revision, with a warning. Format 0: `delivery/<name>.osm`. `--osm` exports another one.
Output: `<project>/export/` (a root folder no gate, package, manifest or README reads), `--out` overrides; the files
are `<osm stem>.idf`, `<osm stem>.gbxml.xml`, `<osm stem>.gltf`.

The translators are OpenStudio's own (EnergyPlus ForwardTranslator, GbXMLForwardTranslator, GltfForwardTranslator):
no geometry of our own. The OSM is loaded into memory and never saved; the project's state, gates, README and the OSM
itself are not touched. Two fixes are applied to the gbXML text only (the model is not changed):

- every `id` that is not a valid `xs:ID` (a space name with '+', e.g. `1.12-Living-room-+-hall`) gets a sanitized id
  (characters outside `[A-Za-z0-9_.-]` -> `_`, `id_` in front of one that does not start with a letter or `_`, `_2`,
  `_3`... if it collides), deterministic in document order; every `*IdRef` follows. The original name stays in the
  element's `<Name>`, which the translator writes with the OSM name.
- OpenStudio writes every ShadingSurfaceGroup as a `<Space>` with no zone, area or volume (the group
  `IFC building shading` -> an empty `Space id="IFC_building_shading"`) and points every `Shade` surface at it with
  `AdjacentSpaceId`. A shade has no adjacent space in gbXML: that empty Space and those references are removed. The
  shades stay (the reverse translator puts them back in one building shading group).

The gbXML is then validated with OpenStudio's gbXML schema validator and read back (GbXMLReverseTranslator): floor
area, total surface area and exterior glazing area must equal the source within 0.01 m2.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

FORMATS = {"idf": ".idf", "gbxml": ".gbxml.xml", "gltf": ".gltf"}
TOL = 0.01  # m2, round trip
GBXML_NS = "http://www.gbxml.org/schema"
_NS = {"": GBXML_NS, "xsi": "http://www.w3.org/2001/XMLSchema-instance", "xsd": "http://www.w3.org/2001/XMLSchema",
       "xhtml": "http://www.w3.org/1999/xhtml"}
_XSID = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]*\Z")
APPROVED = ("approved", "approved-with-corrections")  # dispositions that approve a gate (status.SHORT "ok")
GLAZING = ("FixedWindow", "OperableWindow", "GlassDoor", "Skylight", "TubularDaylightDome")


def parse_formats(text: str) -> tuple[list[str], list[str]]:
    """'idf, gbxml' -> (known formats in the given order, unknown ones)."""
    asked = [x.strip().lower() for x in str(text).split(",") if x.strip()]
    known = list(dict.fromkeys(x for x in asked if x in FORMATS))
    return known, [x for x in asked if x not in FORMATS]


def source_osm(project) -> tuple[Path, str | None]:
    """(the OSM to export, a warning or None). Format 1: the approved F3.1, else its latest revision with a warning;
    format 0: delivery/<name>.osm. FileNotFoundError when there is none (then --osm)."""
    from bim2osm.deliver import osm_name
    from bim2osm.layout import SUBPHASES
    from bim2osm.package import read_state
    from bim2osm.viewer import osm_in

    lay, name = project.layout, osm_name(project)
    if not lay.v1:
        p = osm_in(project.root / "delivery", name) if (project.root / "delivery").is_dir() else None
        if p is None:
            raise FileNotFoundError(f"format 0 project: no delivery/{name}.osm (run `bim2osm deliver` or pass --osm)")
        return p, None
    state = read_state(lay)
    gate = (state.get("gates") or {}).get(SUBPHASES["3.1"]["gate"])
    approved = bool(gate) and gate.get("disposition") in APPROVED
    stale = "3.1" in (state.get("stale") or [])
    top = osm_in(lay.subphase("3.1"), name) if lay.subphase("3.1").is_dir() else None
    last = lay.latest_revision("3.1")
    if approved and not stale and top is not None:
        notes = []
        want = (gate.get("hashes") or {}).get(top.name)
        if want and sha256(top) != want:
            raise ValueError(f"the approved OSM was changed after its approval: {top.relative_to(project.root).as_posix()} "
                             f"sha256 {sha256(top)[:12]}... is not the {want[:12]}... recorded in log/state.yaml "
                             f"(gates.phase 6, {gate.get('revision')}). Approve phase 6 again, or pass --osm <file> to export "
                             f"that file anyway")
        if not want:
            notes.append(f"no hash of {top.name} recorded at the approval of phase 6: not checked")
        if last is not None and last.name != gate.get("revision"):
            notes.append(f"Phase 6 {last.name} is in review; exporting the approved {gate.get('revision')} "
                         f"(--osm {last.relative_to(project.root).as_posix()}/{name}.osm for that one)")
        return top, "; ".join(notes) or None
    osm = osm_in(last, name) if last is not None else None
    if osm is None:
        raise FileNotFoundError(f"no phase 6 OSM in {lay.subphase('3.1')} (run the phase first or pass --osm)")
    why = (f"approved {gate.get('revision')} is stale" if approved and stale
           else f"{gate.get('disposition')} ({gate.get('revision')}), not approved" if gate else "not approved")
    return osm, f"phase 6 is {why}: exporting the latest revision {last.name}, not an approved model"


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@contextlib.contextmanager
def _quiet():
    """OpenStudio's XML validator logs every message to the terminal; keep the summary readable."""
    saved = [os.dup(1), os.dup(2)]
    null = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(null, 1)
        os.dup2(null, 2)
        yield
    finally:
        os.dup2(saved[0], 1)
        os.dup2(saved[1], 2)
        for fd in (*saved, null):
            os.close(fd)


def fix_gbxml(text: str) -> tuple[bytes, dict]:
    """The two fixes of the module docstring on the translator's gbXML text -> (bytes, what was changed)."""
    for k, v in _NS.items():
        ET.register_namespace(k, v)
    root = ET.fromstring(text)
    q = lambda t: f"{{{GBXML_NS}}}{t}"
    surfaces = {s.get("id"): s.get("surfaceType") for s in root.iter(q("Surface"))}
    refs_from_shades, refs_from_others = set(), set()
    for s in root.iter(q("Surface")):
        (refs_from_shades if s.get("surfaceType") == "Shade" else refs_from_others).update(
            r.get("spaceIdRef") for r in s.iter(q("AdjacentSpaceId")))
    # only the Space a shading group became: empty, and referenced by Shade surfaces only (another empty Space stays)
    shade_spaces = {sp.get("id") for sp in root.iter(q("Space"))
                    if sp.get("id") in refs_from_shades and sp.get("id") not in refs_from_others
                    and sp.get("zoneIdRef") is None and sp.find(q("Area")) is None and sp.find(q("ShellGeometry")) is None
                    and sp.find(q("SpaceBoundary")) is None}
    removed_refs = 0
    for parent in root.iter():
        for ch in list(parent):
            if ch.tag == q("Space") and ch.get("id") in shade_spaces:
                parent.remove(ch)
            elif ch.tag == q("AdjacentSpaceId") and ch.get("spaceIdRef") in shade_spaces:
                parent.remove(ch)
                removed_refs += 1
    ids = {e.get("id") for e in root.iter() if e.get("id") is not None}
    renamed: dict[str, str] = {}
    for e in root.iter():
        old = e.get("id")
        if old is None or _XSID.match(old):
            continue
        new = re.sub(r"[^A-Za-z0-9_.\-]", "_", old)
        new = new if _XSID.match(new) else f"id_{new}"
        base, k = new, 2
        while new in ids:
            new, k = f"{base}_{k}", k + 1
        ids.add(new)
        renamed[old] = new
        e.set("id", new)
    for e in root.iter():
        for a, v in list(e.attrib.items()):
            if a.endswith("IdRef") and v in renamed:
                e.set(a, renamed[v])
    data = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    return data, {"renamed_ids": len(renamed), "renamed": renamed, "shade_spaces_removed": sorted(shade_spaces),
                  "shade_refs_removed": removed_refs, "shades": sum(1 for t in surfaces.values() if t == "Shade")}


def bad_ids(path: Path) -> list[str]:
    """Every id / *IdRef value of a gbXML file that is not a valid xs:ID (NCName, ASCII subset)."""
    out = []
    for e in ET.parse(path).getroot().iter():
        for a, v in e.attrib.items():
            if (a == "id" or a.endswith("IdRef")) and not _XSID.match(v):
                out.append(v)
    return out


def validate_gbxml(path: Path) -> dict:
    """OpenStudio's gbXML schema validator: {'valid', 'errors', 'xsid_errors'}; {'error': ...} if it cannot run."""
    import openstudio

    try:
        with _quiet():
            v = openstudio.XMLValidator.gbxmlValidator()
            ok = bool(v.validate(openstudio.toPath(str(path))))
            msgs = [m.logMessage() for m in v.errors()]
    except Exception as e:  # noqa: BLE001 - a validator that cannot run is reported, not fatal
        return {"error": str(e)}
    return {"valid": ok, "errors": len(msgs), "xsid_errors": sum(1 for m in msgs if "xs:ID" in m)}


def areas(model) -> dict:
    """Floor area (Building), total gross surface area and exterior glazing area (net, x multiplier), m2, unrounded."""
    glz = sum(s.netArea() * s.multiplier() for s in model.getSubSurfaces()
              if s.subSurfaceType() in GLAZING and s.outsideBoundaryCondition() == "Outdoors")
    return {"floor_m2": model.getBuilding().floorArea(), "surfaces_m2": sum(s.grossArea() for s in model.getSurfaces()),
            "glazing_m2": glz, "spaces": len(model.getSpaces()), "shades": len(model.getShadingSurfaces())}


def same_areas(a: dict, b: dict) -> bool:
    """Equal within TOL on the unrounded areas (rounded only for printing), and the same number of spaces."""
    return all(abs(a[k] - b[k]) <= TOL for k in ("floor_m2", "surfaces_m2", "glazing_m2")) and a["spaces"] == b["spaces"]


def problems(r: dict) -> list[str]:
    """What makes the export fail (exit 1): a format not written, translator errors, gbXML ids left invalid, a schema
    that is not valid, a round trip that differs, the source OSM changed. A validator that cannot run is reported only."""
    out = []
    for f in r["files"]:
        if not f["ok"]:
            out.append(f"{f['format']}: not written")
        if f["errors"]:
            out.append(f"{f['format']}: {f['errors']} translator errors")
        if f["format"] == "gbxml" and f["ok"]:
            if f["bad_ids"]:
                out.append(f"gbxml: {f['bad_ids']} ids are not valid xs:ID")
            if "error" not in f["validation"] and not f["validation"]["valid"]:
                out.append(f"gbxml: not valid against the schema ({f['validation']['errors']} errors)")
            if not f["round_trip"]["ok"]:
                out.append("gbxml: the round trip differs from the source")
    if r["sha256_before"] != r["sha256_after"]:
        out.append("the source OSM changed")
    return out


def round_trip(model, gbxml: Path) -> dict:
    """Read the written gbXML back and compare its areas with the source model."""
    import openstudio

    r = openstudio.gbxml.GbXMLReverseTranslator()
    with _quiet():
        back = r.loadModel(openstudio.toPath(str(gbxml)))
    if not back.is_initialized():
        return {"ok": False, "error": "GbXMLReverseTranslator could not read it", "errors": len(r.errors())}
    a, b = areas(model), areas(back.get())
    ok = same_areas(a, b)
    return {"ok": ok, "source": a, "back": b, "warnings": len(r.warnings()), "errors": len(r.errors())}


def export(project, formats: list[str], out: Path | None = None, osm: Path | None = None) -> dict:
    """Write the OSM in `formats` -> {'osm', 'warning', 'out', 'files': [...], 'sha256_before', 'sha256_after'}."""
    import openstudio

    warning = None
    if osm is None:
        osm, warning = source_osm(project)
    osm = Path(osm)
    if not osm.is_file():
        raise FileNotFoundError(f"no OSM {osm}")
    before = sha256(osm)
    out = Path(out) if out else project.root / "export"
    out.mkdir(parents=True, exist_ok=True)
    loaded = openstudio.model.Model.load(openstudio.toPath(str(osm)))
    if not loaded.is_initialized():
        raise ValueError(f"OpenStudio could not load {osm}")
    model = loaded.get()  # in memory; never saved
    stem = re.sub(r"^\d\d-", "", osm.stem)  # 01-<project>.osm (format 2) -> <project>.idf
    files = []
    for fmt in formats:
        dest = out / f"{stem}{FORMATS[fmt]}"
        t = time.perf_counter()
        extra: dict = {}
        if fmt == "idf":
            ft = openstudio.energyplus.ForwardTranslator()
            ws = ft.translateModel(model)
            ok = ws.save(openstudio.toPath(str(dest)), True)
        elif fmt == "gbxml":
            ft = openstudio.gbxml.GbXMLForwardTranslator()
            text = ft.modelToGbXMLString(model)
            ok = bool(text)
            if ok:
                data, extra = fix_gbxml(text)
                dest.write_bytes(data)
        else:
            ft = openstudio.gltf.GltfForwardTranslator()
            ok = ft.modelToGLTF(model, openstudio.toPath(str(dest)))
        row = {"format": fmt, "path": dest, "ok": bool(ok) and dest.is_file(), "seconds": round(time.perf_counter() - t, 2),
               "warnings": len(ft.warnings()), "errors": len(ft.errors()),
               "size_kb": round(dest.stat().st_size / 1024) if dest.is_file() else 0}
        if fmt == "gbxml" and row["ok"]:
            row.update({k: v for k, v in extra.items() if k != "renamed"})
            (out / f"{stem}.gbxml-ids.json").write_text(json.dumps(extra["renamed"], indent=1, ensure_ascii=False))
            row["bad_ids"] = len(bad_ids(dest))
            row["validation"] = validate_gbxml(dest)
            row["round_trip"] = round_trip(model, dest)
        files.append(row)
    after = sha256(osm)
    return {"osm": osm, "warning": warning, "out": out, "files": files, "sha256_before": before, "sha256_after": after}


def summary(r: dict) -> list[str]:
    def rel(p):
        try:
            return Path(p).resolve().relative_to(Path.cwd()).as_posix()
        except ValueError:
            return str(p)

    L = [f"export of {rel(r['osm'])} (outside the gates: project state, README and the OSM are not touched)"]
    if r["warning"]:
        L.append(f"WARNING {r['warning']}")
    for f in r["files"]:
        if not f["ok"]:
            L.append(f"  {f['format']}: FAILED ({f['errors']} translator errors) -> {rel(f['path'])}")
            continue
        L.append(f"  {f['format']}: {rel(f['path'])}  {f['size_kb']} KB, {f['seconds']} s, "
                 f"translator {f['warnings']} warnings / {f['errors']} errors")
        if f["format"] == "gbxml":
            L.append(f"     ids renamed to valid xs:ID: {f['renamed_ids']} (originals in <Name> and "
                     f"{Path(f['path']).name.replace('.gbxml.xml', '.gbxml-ids.json')}); invalid ids left: {f['bad_ids']}")
            if f["shade_spaces_removed"]:
                L.append(f"     empty shading Space(s) removed: {', '.join(f['shade_spaces_removed'])} "
                         f"({f['shade_refs_removed']} shade references; {f['shades']} shades kept)")
            v = f["validation"]
            L.append("     schema: " + (f"validator not available ({v['error']})" if "error" in v else
                                        f"{'valid' if v['valid'] else 'NOT valid'}, {v['errors']} errors, {v['xsid_errors']} xs:ID"))
            rt = f["round_trip"]
            if "error" in rt:
                L.append(f"     round trip: FAILED ({rt['error']})")
            else:
                a, b = ({k: round(v, 3) if k.endswith("_m2") else v for k, v in x.items()} for x in (rt["source"], rt["back"]))
                L.append(f"     round trip {'OK' if rt['ok'] else 'DIFFERS'}: floor {a['floor_m2']} / {b['floor_m2']} m2, "
                         f"surfaces {a['surfaces_m2']} / {b['surfaces_m2']} m2, exterior glazing {a['glazing_m2']} / "
                         f"{b['glazing_m2']} m2, spaces {a['spaces']} / {b['spaces']}, shades {a['shades']} / {b['shades']}")
    same = r["sha256_before"] == r["sha256_after"]
    L.append(f"  source OSM sha256 {'unchanged' if same else 'CHANGED'} ({r['sha256_after'][:12]})")
    L += [f"ERROR {x}" for x in problems(r)]
    return L
