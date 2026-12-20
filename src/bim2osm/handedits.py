"""Hand edits of the delivered OSM (F3.1 visual check, 2026-11-19).

The modeller opens the delivered OSM (OpenStudio Application, SketchUp) and corrects what is faster to fix by hand
than to describe: an opening type, a missing piece of window, a shade. `bim2osm handedits <project>` compares the
edited file with the compiled model it came from and keeps every edit through later recompiles:

- an opening whose type changed and that comes from an IFC opening -> `ifc_openings.overrides` (by IFC GUID: the element
  recorded for its name in ``openings-source.json``, either method; else the nearest box of the csv), when every
  rectangle of that opening got the same new type (an override retypes the whole opening on recompile);
- anything else (subsurfaces or shades added, removed, reshaped; opening types without an IFC source, or only some
  rectangles of an opening retyped) -> a patch
  (`_work/agent/hand-edits/patch.json`) keyed by geometry, replayed at the end of C6. A patch entry whose result the
  compile already produces (because the tool was fixed meanwhile) is skipped and reported as "already in the model".

The edited file is `<name>-edited.osm` in the latest F3.1 revision, or the delivered `<name>.osm` itself when its hash
no longer matches the manifest. Changes the OpenStudio Application makes on its own (rendering colours, facility) are
ignored. Every edit and what became of it goes to `hand-edits.yaml` in that revision."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import yaml

from bim2osm.layout import Layout, config_path, phase_file, schema_of

APP_NOISE = {"OS:Rendering:Color", "OS:Facility", "OS:Version", "OS:WeatherFile", "OS:YearDescription"}


def _key(points) -> tuple:
    return tuple(sorted((round(p[0], 2), round(p[1], 2), round(p[2], 2)) for p in points))


def _normal(points) -> tuple[float, float, float]:
    """Newell normal, rounded: tells which way a polygon faces (a reversed face flips it)."""
    n = [0.0, 0.0, 0.0]
    for i, p in enumerate(points):
        q = points[(i + 1) % len(points)]
        n[0] += (p[1] - q[1]) * (p[2] + q[2])
        n[1] += (p[2] - q[2]) * (p[0] + q[0])
        n[2] += (p[0] - q[0]) * (p[1] + q[1])
    ln = sum(c * c for c in n) ** 0.5 or 1.0
    return tuple(round(c / ln, 2) for c in n)


def _world(obj, tr) -> list[tuple[float, float, float]]:
    return [(p.x(), p.y(), p.z()) for p in (tr * obj.vertices())]


def subsurfaces(osm) -> dict[tuple, dict]:
    out = {}
    for s in osm.getSubSurfaces():
        if not s.space().is_initialized() or not s.surface().is_initialized():
            continue
        pts = _world(s, s.space().get().transformation())
        out[_key(pts)] = {"name": s.nameString(), "type": s.subSurfaceType(), "parent": s.surface().get().nameString(),
                          "vertices": [list(p) for p in pts], "area": round(s.grossArea(), 3)}
    return out


def shades(osm) -> dict[tuple, dict]:
    out = {}
    for g in osm.getShadingSurfaceGroups():
        tr = g.transformation()
        for s in g.shadingSurfaces():
            pts = _world(s, tr)
            tau = None
            if s.transmittanceSchedule().is_initialized():
                sc = s.transmittanceSchedule().get().to_ScheduleConstant()
                tau = sc.get().value() if sc.is_initialized() else None
            out[_key(pts)] = {"name": s.nameString(), "group": g.nameString(), "group_type": g.shadingSurfaceType(),
                              "vertices": [list(p) for p in pts], "transmittance": tau}
    return out


def diff(base, edited) -> dict:
    """Edits from ``base`` (compiled) to ``edited``: subsurface type changes, subsurfaces and shades added/removed."""
    import collections

    sa, sb = subsurfaces(base), subsurfaces(edited)
    ha, hb = shades(base), shades(edited)
    oa = collections.Counter(o.iddObject().name() for o in base.objects())
    ob = collections.Counter(o.iddObject().name() for o in edited.objects())
    known = {"OS:SubSurface", "OS:ShadingSurface"} | APP_NOISE
    return {
        "type_changes": [{**sb[k], "from": sa[k]["type"]} for k in sa.keys() & sb.keys() if sa[k]["type"] != sb[k]["type"]],
        "subsurfaces_added": [sb[k] for k in sb.keys() - sa.keys()],
        "subsurfaces_removed": [sa[k] for k in sa.keys() - sb.keys()],
        "shades_added": [hb[k] for k in hb.keys() - ha.keys()],
        "shades_removed": [ha[k] for k in ha.keys() - hb.keys()],
        "shades_reversed": [hb[k] for k in ha.keys() & hb.keys()
                            if _normal(ha[k]["vertices"]) != _normal(hb[k]["vertices"])],
        "other": {k: [oa[k], ob[k]] for k in (oa.keys() | ob.keys()) - known if oa[k] != ob[k]},
    }


def _ifc_source(vertices, records: list[dict], tol: float = 0.6) -> dict | None:
    """The IFC opening whose box centre is nearest to this subsurface (within ``tol`` m)."""
    xs, ys, zs = zip(*vertices)
    c = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2)
    best = None
    for r in records:
        b = json.loads(r.get("bounds_xy_m") or "null")
        if not b or not r.get("z_min_m"):
            continue
        z0, z1 = float(r["z_min_m"]), float(r["z_max_m"])
        if not (z0 - 0.05 <= c[2] <= z1 + 0.05):
            continue
        d = max(abs((b[0] + b[2]) / 2 - c[0]) - (b[2] - b[0]) / 2, abs((b[1] + b[3]) / 2 - c[1]) - (b[3] - b[1]) / 2, 0)
        if d <= tol and (best is None or d < best[0]):
            best = (d, r)
    return best[1] if best else None


def _by_final_name(folder: Path) -> dict[str, tuple[str, str, list[str]]]:
    """{name in the compiled OSM: (IFC GUID, IFC name, names of every subsurface an override of that GUID retypes)}
    from ``openings-source.json`` (the final names M18 writes, both methods). A subsurface of a joined opening
    (inventory method) gets the element that fills most of it; an override of a GUID retypes every opening that holds
    the element (a window across two storeys is two records)."""
    from bim2osm.ifc_map import FINAL

    try:
        records = json.loads((folder / "openings-source.json").read_text(encoding="utf-8")).get("records", [])
    except (OSError, ValueError):
        return {}
    first, of_guid = {}, {}
    for r in records:
        guids = str(r.get("ifc_guid") or "").split()
        mine = [n for n in r.get(FINAL) or [] if n]
        for g in guids:
            of_guid.setdefault(g, []).extend(mine)
        for name in mine:
            links = [ln for ln in r.get("links", []) if ln.get("osm_name") == name and ln.get("ifc_guid")]
            guid = max(links, key=lambda ln: ln.get("share", 0))["ifc_guid"] if links else (guids[0] if guids else "")
            if guid:
                first[name] = (guid, str(r.get("name") or ""))
    return {n: (g, label, sorted(set(of_guid.get(g, [n])))) for n, (g, label) in first.items()}


def find_files(project) -> tuple[Path, Path, Path]:
    """(revision folder, edited OSM, compiled OSM it came from)."""
    lay = Layout(project.root)
    rev = lay.latest_revision("3.1")
    if rev is None:
        raise FileNotFoundError(f"{lay.revisions('3.1')}: no phase 6 revision")
    name = project.cfg.get("name", project.root.name)
    compiled = next(p for p in (lay.compile_osm,
                                schema_of(project.work) / "building.osm") if p.exists())
    edited = phase_file(rev, f"{name}-edited.osm")
    if not edited.exists():  # saved next to the delivered file, keeping its number: 01-<name>-edited.osm
        edited = next(iter(sorted(rev.glob(f"[0-9][0-9]-{name}-edited.osm"))), edited)
    if not edited.exists():
        edited = phase_file(rev, f"{name}.osm")
        mf = phase_file(rev, "manifest.json")
        man = json.loads(mf.read_text()) if mf.exists() else {}
        files = man.get("files", man)
        want = next((v.get("sha256") if isinstance(v, dict) else v for k, v in files.items()
                     if str(k).endswith(edited.name)), None) if isinstance(files, dict) else None
        if want and hashlib.sha256(edited.read_bytes()).hexdigest() == want:
            raise FileNotFoundError(f"no hand edits: {edited.name} matches the manifest and no {name}-edited.osm")
    return rev, edited, compiled


def run(project, apply: bool = False) -> dict:
    import openstudio

    rev, edited, compiled = find_files(project)
    load = lambda p: openstudio.model.Model.load(openstudio.path(str(p))).get()
    d = diff(load(compiled), load(edited))
    src = compiled.parent / "openings-source.csv"
    records = list(csv.DictReader(src.read_text(encoding="utf-8-sig").splitlines())) if src.exists() else []
    final = _by_final_name(compiled.parent)
    retyped = {t["name"]: t["type"] for t in d["type_changes"]}
    overrides, patch_types, log = [], [], []
    for t in sorted(d["type_changes"], key=lambda t: t["name"]):
        r = final.get(t["name"])  # by the name of the compiled OSM; else by place (a csv with bounds, rules method)
        if r is None and (b := _ifc_source(t["vertices"], records)) and b.get("ifc_guid"):
            r = (b["ifc_guid"], b["name"], [t["name"]])
        same = [n for n in (r[2] if r else []) if retyped.get(n) == t["type"]]
        if r and len(same) < len(r[2]):  # an override retypes the whole opening on recompile: only some pieces were
            patch_types.append({"vertices": t["vertices"], "type": t["type"]})
            log.append({"edit": f"{t['name']}: {t['from']} -> {t['type']}",
                        "kept_as": f"patch ({len(same)} of the {len(r[2])} rectangles of IFC opening {r[0]} retyped; an "
                                   "override would retype all of them)"})
        elif r:
            if r[0] not in {o["ifc_guid"] for o in overrides}:
                overrides.append({"ifc_guid": r[0], "subsurface_type": t["type"],
                                  "why": f"modeller, hand edit phase 6 {rev.name} ({r[1].split(':')[0]}, {t['name']})"})
            log.append({"edit": f"{t['name']}: {t['from']} -> {t['type']}", "kept_as": f"override of IFC {r[0]}"})
        else:
            patch_types.append({"vertices": t["vertices"], "type": t["type"]})
            log.append({"edit": f"{t['name']}: {t['from']} -> {t['type']}", "kept_as": "patch (no IFC source)"})
    patch = {"source": str(edited.relative_to(project.root)), "revision": rev.name, "subsurface_types": patch_types,
             "subsurfaces_add": [{"parent": s["parent"], "type": s["type"], "vertices": s["vertices"]}
                                 for s in d["subsurfaces_added"]],
             "subsurfaces_remove": [s["vertices"] for s in d["subsurfaces_removed"]],
             "shades_add": [{"group_type": s["group_type"], "vertices": s["vertices"], "transmittance": s["transmittance"]}
                            for s in d["shades_added"]],
             "shades_remove": [s["vertices"] for s in d["shades_removed"]],
             "shades_face": [s["vertices"] for s in d["shades_reversed"]],
             "shades_removed_names": [s["name"] for s in d["shades_removed"]]}  # the page says why a shade is gone
    for s in d["subsurfaces_added"]:
        log.append({"edit": f"{s['type']} added on {s['parent']} ({s['area']} m²)", "kept_as": "patch"})
    for s in d["subsurfaces_removed"]:
        log.append({"edit": f"{s['name']} removed", "kept_as": "patch"})
    for s in d["shades_added"]:
        log.append({"edit": f"shade {s['name']} added or reshaped", "kept_as": "patch"})
    for s in d["shades_removed"]:
        log.append({"edit": f"shade {s['name']} removed or reshaped", "kept_as": "patch"})
    for s in d["shades_reversed"]:
        log.append({"edit": f"shade {s['name']} reversed (faces the other way)", "kept_as": "patch"})
    for k, (a, b) in d["other"].items():
        log.append({"edit": f"{k}: {a} -> {b} objects", "kept_as": "NOT KEPT (tell the agent)"})
    out = {"edited": edited.name, "compiled": str(compiled.relative_to(project.root)), "edits": log,
           "overrides": overrides}
    (rev / "hand-edits.yaml").write_text(yaml.safe_dump(out, sort_keys=False, allow_unicode=True))
    if apply:
        pdir = project.work / "agent" / "hand-edits"
        pdir.mkdir(parents=True, exist_ok=True)
        pf = pdir / "patch.json"
        old = json.loads(pf.read_text()) if pf.exists() else {}
        for k in ("subsurface_types", "subsurfaces_add", "subsurfaces_remove", "shades_add", "shades_remove",
                  "shades_face", "shades_removed_names"):
            patch[k] = (old.get(k) or []) + patch[k]  # edits accumulate over the rounds
        pf.write_text(json.dumps(patch, indent=1))
        cfg_path = config_path(project.root)
        cfg = json.loads(cfg_path.read_text())
        have = {o["ifc_guid"] for o in cfg.setdefault("ifc_openings", {}).setdefault("overrides", [])}
        cfg["ifc_openings"]["overrides"] += [o for o in overrides if o["ifc_guid"] not in have]
        cfg["hand_edits"] = {"patch": str(pf.relative_to(project.root)),
                             "why": "modeller's hand edits of the delivered OSM, replayed after each compile (bim2osm handedits)"}
        cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return out


def replay(osm, patch: dict) -> dict:
    """Apply a hand-edit patch to a freshly compiled OSM. Matching is by geometry (vertices to 1 cm); an entry the
    model already satisfies is counted as already there, one whose target is missing as stale."""
    import openstudio

    from bim2osm.ifc_openings import (
        subsurface_ring,  # counterclockwise, UpperLeftCorner, in the host's frame
    )

    res = {"applied": 0, "already": 0, "stale": 0}
    subs = {}
    for s in osm.getSubSurfaces():
        if s.space().is_initialized():
            subs[_key(_world(s, s.space().get().transformation()))] = s
    for e in patch.get("subsurface_types", []):
        s = subs.get(_key(e["vertices"]))
        if s is None:
            res["stale"] += 1
        elif s.subSurfaceType() == e["type"]:
            res["already"] += 1
        else:
            s.setSubSurfaceType(e["type"])
            res["applied"] += 1
    for v in patch.get("subsurfaces_remove", []):
        s = subs.pop(_key(v), None)
        if s is None:
            res["already"] += 1
        else:
            s.remove()
            res["applied"] += 1
    surfaces = {f.nameString(): f for f in osm.getSurfaces()}
    for e in patch.get("subsurfaces_add", []):
        if _key(e["vertices"]) in subs:
            res["already"] += 1
            continue
        host = surfaces.get(e["parent"])
        if host is None or not host.space().is_initialized():
            res["stale"] += 1
            continue
        s = openstudio.model.SubSurface(subsurface_ring(host, e["vertices"]), osm)
        s.setSurface(host)
        s.setSubSurfaceType(e["type"])
        s.setName(f"{host.nameString()}_hand_{res['applied'] + 1}")
        res["applied"] += 1
    sh = {}
    for g in osm.getShadingSurfaceGroups():
        for s in g.shadingSurfaces():
            sh[_key(_world(s, g.transformation()))] = s
    for v in patch.get("shades_remove", []):
        s = sh.pop(_key(v), None)
        if s is None:
            res["already"] += 1
        else:
            s.remove()
            res["applied"] += 1
    for v in patch.get("shades_face", []):  # the ring as the modeller left it: the face it must look out of
        s = sh.get(_key(v))
        if s is None:
            res["stale"] += 1
            continue
        cur = _world(s, s.shadingSurfaceGroup().get().transformation())
        if _normal(cur) == _normal(v):
            res["already"] += 1
        else:
            s.setVertices(openstudio.Point3dVector(list(reversed(list(s.vertices())))))
            res["applied"] += 1
    group = None
    for e in patch.get("shades_add", []):
        if _key(e["vertices"]) in sh:
            res["already"] += 1
            continue
        if group is None:
            group = openstudio.model.ShadingSurfaceGroup(osm)
            group.setShadingSurfaceType(e.get("group_type") or "Building")
            group.setName("Hand-edited shading")
        s = openstudio.model.ShadingSurface(openstudio.Point3dVector([openstudio.Point3d(*p) for p in e["vertices"]]), osm)
        s.setShadingSurfaceGroup(group)
        s.setName(f"Hand shade {res['applied'] + 1}")
        if e.get("transmittance"):
            sc = openstudio.model.ScheduleConstant(osm)
            sc.setValue(float(e["transmittance"]))
            s.setTransmittanceSchedule(sc)
        res["applied"] += 1
    return res
