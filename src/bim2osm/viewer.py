"""The final 3D viewer (M20): one self-contained ``viewer.html`` of a delivered OSM, to verify the model already built
(gates F2.3 and F3.1). No network, opens from ``file://``.

    bim2osm viewer <project> [--osm file] [--previous file] [--out file] [--lang en|es]

It reads the OSM and, when they are there and are *of this OSM*, what the compile and the checks recorded:
``mapping.csv`` (``ifc_map``: where each object comes from), ``audit.json``, the coverage of ``envelope-check``,
``openings-source.csv`` (IFC openings not modelled), the approved programme, the previous revision (``osm_changes``). A
source that is missing is said on the page, never replaced by one of another compile. Nothing is written in the model.

``deliver`` writes it beside the OSM; the modeller's marks go to ``feedback-3d.yaml`` (human-agent.md)."""

from __future__ import annotations

import csv
import hashlib
import html
import json
import math
import re
import time
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union

from bim2osm import audit as audit_
from bim2osm import ifc_map, model_check, osm_changes, preview3d
from bim2osm.layout import is_project, name_of, phase_file, rev_number, schema_of, v2_file
from bim2osm.osm_changes import newell, world

NAME = "viewer.html"
FEEDBACK = "feedback-3d.yaml"
TYPES = ["Wall", "Floor", "RoofCeiling"]
HOW = (("body", r"body on the surface"), ("inner", r"wall between the two rooms"), ("parallel", r"parallel body within its thickness"),
       ("joined", r"placed from (?P<n>\d+) joined IFC elements"), ("placedBy", r"placed from the IFC element \((?P<x>.*)\)"), ("placed", r"placed from the IFC element"),
       ("shade", r"shade of the IFC element \((?P<x>.*)\)"), ("part", r"the space is a part of the IfcSpace"), ("space", r"IfcSpace in the space"))
WHY = {"a door in a roof (hatch): not modelled": "hatch", "not on an exterior surface of the model": "off"}


# ----------------------------------------------------------------------------------------------- which model it is

def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def home_of(path: Path, project):
    """The project whose F3.1 revision `path` is in (`deliver` on the compile copy writes into the project), else `project`."""
    from bim2osm.extract import Project
    from bim2osm.layout import subphase_dir

    p = Path(path).resolve()
    tails = {tuple(subphase_dir("3.1", f).split("/")) for f in (1, 2)}
    for d in p.parents:
        if is_project(d) and any(p.relative_to(d).parts[:len(t)] == t for t in tails):
            return Project.load(d)
    return project


def osm_in(folder: Path, name: str) -> Path | None:
    """The delivered OSM of a folder: `<name>.osm`, else the only one that is not a hand edit."""
    if (phase_file(folder, f"{name}.osm")).exists():
        return phase_file(folder, f"{name}.osm")
    found = [p for p in sorted(folder.glob("*.osm")) if not p.stem.endswith(("-edit", "-edited"))]
    return found[0] if len(found) == 1 else None


def delivered_osm(project) -> Path:
    """The OSM the viewer opens by default: the latest F3.1 revision, else the delivery folder, else the compiled one."""
    lay, name = project.layout, project.cfg.get("name") or project.root.name
    folders = [lay.revision("3.1", k) for k in reversed(lay.revision_numbers("3.1"))] if lay.v1 else [project.root / "delivery"]
    for d in folders:
        if d.is_dir() and (p := osm_in(d, name)):
            return p
    for p in (lay.compile_osm, schema_of(project.work) / "building.osm"):
        if p.exists():
            return p
    raise FileNotFoundError(f"no delivered or compiled OSM in {project.root}")


def _revision(project, osm: Path) -> tuple[str, str]:
    """(revision, folder the marks go to)."""
    lay = project.layout
    if lay.v1 and osm.resolve().parent.parent == lay.revisions("3.1").resolve():
        return osm.parent.name, osm.resolve().parent.relative_to(project.root.resolve()).as_posix() + "/"
    if not lay.v1:
        return "delivery", "method/feedback/"
    last = lay.latest_revision("3.1")
    return osm.stem, f"{last.relative_to(project.root).as_posix()}/" if last else f"{lay.revision('3.1', 1).relative_to(project.root).as_posix()}/"


def previous_osm(project, osm: Path) -> Path | None:
    """The OSM of the revision before this one."""
    lay, rev = project.layout, osm.resolve().parent
    if not (lay.v1 and rev.parent == lay.revisions("3.1").resolve()):
        return None
    name = project.cfg.get("name") or project.root.name
    for k in reversed([k for k in lay.revision_numbers("3.1") if k < rev_number(rev.name)]):
        if p := osm_in(lay.revision("3.1", k), name):
            return p
    return None


class Sources:
    """The files that go with one OSM, and what is missing: `missing` = [[key of the text, values]]."""

    def __init__(self, project, osm: Path, work_b: Path | None = None):
        self.project, self.osm, self.missing = project, osm, []
        lay, sha = project.layout, _sha(osm)
        compiled = [d for d in (work_b, schema_of(project.work), schema_of(lay.compile_copy / lay.work.name)) if d is not None]
        self.b = next((d for d in compiled if (d / "building.osm").exists() and _sha(d / "building.osm") == sha), None)
        self.folders = [d for d in (osm.parent, self.b) if d is not None]
        self.sha = sha

    def miss(self, key: str, **values) -> None:
        self.missing.append([key, values])

    def find(self, name: str) -> Path | None:
        return next((d / name for d in self.folders if (d / name).is_file()), None)

    def audit(self, model) -> dict:
        f = self.find("audit.json")
        if f is not None:
            return json.loads(f.read_text(encoding="utf-8"))
        self.miss("audit")
        return {"checks": [check(model) for check in (audit_.check_enclosure, audit_.check_adjacency, audit_.check_hidden_exterior, audit_.check_floor_balance,
                                                      audit_.check_near_vertices, audit_.check_small, audit_.check_openings)]}

    def mapping(self) -> ifc_map.IfcMap:
        f = self.find("mapping.csv")
        if f is None:
            self.miss("mapping")
            return ifc_map.IfcMap([])
        return ifc_map.load(self.project, f)

    def openings(self) -> list[dict]:
        """openings-source.csv of this compile; the one of the latest F2.3 package when the OSM is the latest F3.1 one."""
        f, lay = self.find("openings-source.csv"), self.project.layout
        if f is None and lay.v1:
            last, r23 = lay.latest_revision("3.1"), lay.latest_revision("2.3")
            if last is not None and r23 is not None and self.osm.resolve().parent == last.resolve() and (r23 / "openings-source.csv").exists():
                f = r23 / "openings-source.csv"
        if f is None:
            self.miss("openings")
            return []
        return _rows(f)

    def coverage(self) -> tuple[list[dict], list[dict]] | None:
        """(openings, shading) of envelope-check, only when it measured this OSM: the project's own run, or the one the
        audit made on the compile copy that holds this OSM."""
        dirs = [self.project.work / "agent" / "envelope"] + ([self.b.parent / "agent" / "envelope"] if self.b else [])
        other = None
        for d in dict.fromkeys(dirs):
            try:
                summary = json.loads((d / "summary.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            of = summary.get("osm_sha256")
            if of is None:  # written before the hash was: the file it names
                parts = Path(summary.get("osm", "")).parts
                rel = parts[parts.index(self.project.root.name) + 1:] if self.project.root.name in parts else ()
                f = self.project.root.joinpath(*rel)
                of = _sha(f) if rel and f.is_file() else ""
            if of == self.sha:
                return _rows(d / "openings.csv"), _rows(d / "shading.csv")
            other = other or summary.get("osm", "?")
        if other is None:
            self.miss("coverage")
        else:
            self.miss("coverage.other", osm=other)
        return None


def _rows(path: Path) -> list[dict]:
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))
    except OSError:
        return []


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _name(o) -> str:
    return o.get().nameString() if o.is_initialized() else ""


def _how(text: str) -> list:
    """The rule of a link as the key of its text and its values (mapping.csv is in English)."""
    for key, pattern in HOW:
        if m := re.fullmatch(pattern, text):
            return [f"how.{key}", m.groupdict()]
    return [text]


def _some(values: list[str], n: int = 2) -> str:
    u = list(dict.fromkeys(v for v in values if v))
    return ", ".join(u[:n]) + (f" +{len(u) - n}" if len(u) > n else "")


# ----------------------------------------------------------------------------------------------- the data of the page

class _Build:
    def __init__(self, project, osm_path: Path, previous: Path | None, work_b: Path | None):
        self.project, self.cfg = project, project.cfg
        self.src = Sources(project, osm_path, work_b)
        self.osm = osm_changes.load(osm_path)
        self.north = self.osm.getBuilding().northAxis()
        self.pool: dict[tuple, int] = {}
        self.SRC: list[list] = []
        self.src_ix: dict = {}
        self.reasons: dict[str, int] = {}
        self.report: dict = {"osm": str(osm_path)}
        self.osm_path, self.previous = osm_path, previous

    def ring(self, p) -> list[int]:
        """The points of a ring in the pool of vertices (mm)."""
        return [self.pool.setdefault(tuple(round(float(c) * 1000) for c in q), len(self.pool)) for q in p]

    def azimuth(self, n) -> float | None:
        return None if abs(n[2]) > 0.9 else round((math.degrees(math.atan2(n[0], n[1])) + self.north) % 360, 2)

    def why(self, text: str) -> int:
        """A reason of mapping.csv: the key of its text (translated), or the text itself."""
        key = next((f"src.{k}" for k, v in ifc_map.REASONS.items() if v == text), text)
        return self.reasons.setdefault(key, len(self.reasons))

    def data(self) -> dict:
        self.map = self.src.mapping()
        self.coverage = self.src.coverage()
        self.cov_rows, self.shd_rows = self.coverage or ([], [])
        self.op_rows = self.src.openings()
        self._inventory()
        self._names()
        audit = self.src.audit(self.osm)
        self._notes(audit)
        S = self._surfaces()
        O = self._openings()
        H = self._shades()
        U = self._not_modelled()
        rev, folder = _revision(self.project, self.osm_path)
        data = {"project": self.cfg.get("name") or self.project.root.name, "gate": "F3.1", "revision": rev, "folder": folder, "osm": self.osm_path.name,
                "north": self.north, "stories": self.stories, "types": self.types, "zones": self.zones, "spaces": self.spaces,
                "constr": list(self.constr), "S": S, "O": O, "H": H, "src": self.SRC, "why": list(self.reasons), "U": U,
                "mapped": self.map.available, "checks": [[c["id"], c["name"], c["verdict"]] for c in audit["checks"]],
                "check": self._check(audit, S)}
        if self.previous is not None:
            data["chg"] = self._changes(S, O, H)
        else:
            self.src.miss("previous")
        data["missing"] = self.src.missing
        data["v"] = [c for v in self.pool for c in v]
        self.report |= {"counts": {"S": len(S), "O": len(O), "H": len(H), "U": len(U), "src": len(self.SRC), "vertices": len(self.pool)},
                        "openings_without_source": sum(x[7] < 0 for x in O), "shades_without_guid": sum(h[5] < 0 or not self.SRC[h[5]][1] for h in H),
                        "shade_coverage_unchecked": sum(h[5] < 0 or not self.SRC[h[5]][7] for h in H),
                        "surfaces_with_source": sum(s[14] >= 0 for s in S), "g7": len(self.g7), "missing": [m[0] for m in self.src.missing],
                        "better": len([e for e in data["check"]["entries"] if e["group"] == "better"]),
                        "better_g7": data["check"]["g7"]}
        return data

    # -- what the model has
    def _names(self) -> None:
        osm = self.osm
        low = {}
        for s in osm.getSpaces():
            st = _name(s.buildingStory()) or "-"
            zs = [v[2] for f in s.surfaces() for v in world(f, s)]
            low[st] = min(low.get(st, 1e9), min(zs, default=0.0))
        heights = {s.nameString(): s for s in osm.getBuildingStorys()}
        for n, s in heights.items():
            if s.nominalZCoordinate().is_initialized():
                low[n] = s.nominalZCoordinate().get()
        order = sorted((n for n in low if n == "-" or n in heights), key=lambda n: low[n])
        used = {_name(s.buildingStory()) or "-" for s in osm.getSpaces()}
        order = [n for n in order if n in used or n in heights]
        self.stories = [[n, low[n], heights[n].nominalFloortoFloorHeight().get() if n in heights and heights[n].nominalFloortoFloorHeight().is_initialized() else 0] for n in order]
        col = {"-": [200] * 3}
        for t in osm.getSpaceTypes():
            c = t.renderingColor()
            col[t.nameString()] = [c.get().renderingRedValue(), c.get().renderingGreenValue(), c.get().renderingBlueValue()] if c.is_initialized() else [200] * 3
        spaces = sorted(osm.getSpaces(), key=lambda s: s.nameString())
        names = [_name(s.spaceType()) or "-" for s in spaces]
        types = sorted({n for n in names} | {t.nameString() for t in osm.getSpaceTypes() if t.nameString() in names})
        self.types = [[t, col[t]] for t in types]
        self.zones = sorted({_name(s.thermalZone()) or "-" for s in spaces})
        prog = self._programme(spaces)
        self.sp_ix = {s.nameString(): i for i, s in enumerate(spaces)}
        self.spaces = [[s.nameString(), order.index(_name(s.buildingStory()) or "-"), types.index(n), self.zones.index(_name(s.thermalZone()) or "-"),
                        round(s.floorArea(), 3), round(s.volume(), 2), prog.get(s.nameString()), self._mapped(s.nameString(), str(s.handle()))]
                       for s, n in zip(spaces, names, strict=True)]
        self.osm_spaces = spaces
        self.constr: dict[str, int] = {}
        self.z0s = [s[1] for s in self.stories] or [0.0]

    def _con(self, o) -> int:
        return self.constr.setdefault(_name(o.construction()), len(self.constr))

    def _level_at(self, p) -> int:
        """The storey at the mid height of something the OSM gives no storey."""
        z = (float(p[:, 2].min()) + float(p[:, 2].max())) / 2
        return max([j for j, z0 in enumerate(self.z0s) if z0 <= z + 0.01] or [0])

    def _programme(self, spaces) -> dict[str, list]:
        """Space -> [room ids, names, types, net m2] of the approved programme: by mapping.csv, else by storey and name when
        they match one room only."""
        from bim2osm.layout import programme_csv

        rel = programme_csv(self.project)
        table = _rows(self.project.root / rel) if rel else []
        if not table:
            self.src.miss("programme")
            return {}
        out: dict[str, list] = {}
        if self.map.available:
            by_id = {r["id"]: r for r in table}
            for s in spaces:
                ids = [m[1] for r in self.map.osm(s.nameString(), str(s.handle())) if r["osm_object"] == "Space" and (m := re.search(r"\bprogramme (\S+)", r["note"]))]
                got = [by_id[i] for i in dict.fromkeys(ids) if i in by_id]
                if got:
                    nets = [_num(r.get("net_area_m2")) for r in got]
                    out[s.nameString()] = [_some([r["id"] for r in got], 4), _some([r.get("display_name", "") for r in got], 4),
                                           _some([r.get("candidate_type", "") for r in got], 3), round(sum(nets), 2) if None not in nets else None]
        else:
            codes = {v: k for k, v in ((self.cfg.get("ifcplan") or {}).get("levels") or {}).items()}
            norm = lambda t: re.sub(r"[^a-z0-9]", "", (t or "").lower())
            by: dict = {}
            for r in table:
                by.setdefault((codes.get(r.get("storey"), r.get("storey")), norm(r.get("display_name"))), []).append(r)
            own: dict = {}
            for s in spaces:
                m = re.match(r"^[S\d]+\.\d+-(.+)$", s.nameString())
                if m:
                    own.setdefault((_name(s.buildingStory()), norm(m[1])), []).append(s.nameString())
            for k, names in own.items():
                if len(names) == 1 and len(by.get(k, [])) == 1:
                    r = by[k][0]
                    out[names[0]] = [r["id"], r.get("display_name", ""), r.get("candidate_type", ""), _num(r.get("net_area_m2"))]
        self.report["spaces_with_programme_room"] = f"{len(out)} of {len(spaces)}"
        return out

    # -- where it comes from
    def _inventory(self) -> None:
        """The IFC elements the page has to place or name that no table does: read from the cached inventory, when there is one."""
        need = {r["ifc_id"] for r in self.op_rows if r.get("status") not in ("compiled", "hand edit")}
        need |= {r["ifc_ids"] for r in self.cov_rows if r["status"] != "ok"} | {r["ifc_id"] for r in self.shd_rows if r["status"] != "covered"}
        self.by_id: dict[str, dict] = {}
        if need or not self.map.available:
            for e in ifc_map.cached_inventory(self.project) or []:
                self.by_id.setdefault(str(e["id"]), e)

    def _record(self, key, ids, guids, cls, name, typ, how="", share="", note="", ifc=None, model=None, cov=None, status="") -> int:
        if key not in self.src_ix:
            self.src_ix[key] = len(self.SRC)
            self.SRC.append([ids, guids, cls, name, ifc, model, cov, status, note, typ, how, share])
        return self.src_ix[key]

    def _mapped(self, name: str, handle: str, cov=None, status="", ifc=None, model=None, label=None) -> int:
        """The record of the IFC elements mapping.csv gives an object; -1 without one."""
        got = self.map.osm(name, handle)
        if not got:
            return -1
        whole = [r for r in got if r["how"].startswith("curtain wall of")]  # last: the panels, then their curtain wall
        got = [r for r in got if r not in whole] + whole
        parts = [r for r in got if r not in whole] or got
        share = [r["share"] for r in parts if r["share"] != ""]
        pct = " + ".join(f"{100 * float(x):.0f}" for x in share[:4]) + (" + …" if len(share) > 4 else "")
        key = ("map", tuple(r["ifc_guid"] for r in got), got[0]["how"], pct, status, cov, label, got[0]["note"])
        return self._record(key, [r["ifc_id"] for r in got if r["ifc_id"]], [r["ifc_guid"] for r in got], _some([r["ifc_class"] for r in got], 3),
                            label or _some([r["ifc_name"] for r in got]), _some([r["ifc_type"] for r in got]), _how(got[0]["how"]), pct,
                            got[0]["note"], ifc, model, cov, status)

    def _why_not(self, name: str, handle: str) -> int:
        return self.why(self.map.reason(name, handle) or "src.unknown") if self.map.available else self.why("src.no_mapping")

    # -- surfaces
    def _notes(self, audit: dict) -> None:
        """What the audit and the coverage say about each surface."""
        self.notes: dict[str, list] = {}
        g7 = next((c for c in audit["checks"] if c["id"] == "G7"), {})
        self.g7 = {i["surface"] for i in g7.get("items", [])}
        for i in g7.get("items", []):
            self.notes.setdefault(i["surface"], []).append(["G7", i["area_m2"], i["width_m"]])
        self.on: dict[str, str] = {}  # IFC id -> the surface its opening should be on
        for r in self.cov_rows:
            if r["status"] != "ok":
                self.on[r["ifc_ids"]] = r["surface"]
                el = self.by_id.get(r["ifc_ids"], {})
                self.notes.setdefault(r["surface"], []).append(["COB", r["ifc_ids"], el.get("name", r["ifc_names"]), _num(r["ifc_area_m2"]) or 0.0, r["status"]])

    def _surfaces(self) -> list[list]:
        self.surfaces = [s for s in sorted(self.osm.getSurfaces(), key=lambda s: s.nameString()) if s.space().is_initialized()]
        self.s_ix = {s.nameString(): i for i, s in enumerate(self.surfaces)}
        self.rings = []
        out = []
        for s in self.surfaces:
            sp, n_ = s.space().get(), s.nameString()
            w = world(s, sp)
            n = newell(w)
            self.rings.append(w)
            holes = _net(w, n, [world(x, sp) for x in s.subSurfaces()], self.ring) if s.subSurfaces() else 0
            src = self._mapped(n_, str(s.handle()))
            out.append([n_, TYPES.index(s.surfaceType()), s.outsideBoundaryCondition(), self.sp_ix[sp.nameString()], self._con(s),
                        self.s_ix.get(_name(s.adjacentSurface()), -1), round(s.grossArea(), 3), round(s.netArea(), 3), self.azimuth(n), self.ring(w), holes,
                        1 if s.isAirWall() else 0, self.notes.get(n_, 0), round(math.degrees(math.acos(max(-1.0, min(1.0, float(n[2]))))), 1), src,
                        self._why_not(n_, str(s.handle())) if src < 0 else -1])
        return out

    # -- openings
    def _openings(self) -> list[list]:
        final: dict[str, dict] = {}
        for r in self.op_rows:
            for x in (r.get(ifc_map.FINAL) or "").split(";"):
                if x:
                    final[x] = r
        cov: dict[tuple[str, str], dict] = {}
        for r in self.cov_rows:
            for x in r["ifc_ids"].split():
                cov[r["surface"], x] = r
        out = []
        for x in sorted(self.osm.getSubSurfaces(), key=lambda s: s.nameString()):
            if not x.surface().is_initialized() or x.surface().get().nameString() not in self.s_ix:
                continue
            host, n_ = x.surface().get(), x.nameString()
            w = world(x, host.space().get())
            row = final.get(n_) if self.map.available else None
            ids = [r["ifc_id"] for r in self.map.osm(n_, str(x.handle()))]
            c = next((cov[host.nameString(), i] for i in ids if (host.nameString(), i) in cov), None)
            src = self._mapped(n_, str(x.handle()), _num(c["covered"]) if c else None, c["status"] if c else "",
                               _num(row["ifc_area_m2"]) if row else None, _num(row["model_area_m2"]) if row else None, row["name"] if row else None)
            out.append([n_, x.subSurfaceType(), self.s_ix[host.nameString()], self._con(x), round(x.grossArea(), 3), self.azimuth(newell(w)),
                        self.ring(w), src, self._why_not(n_, str(x.handle())) if src < 0 else -1])
        return out

    # -- shades (the OSM records no storey: the one at mid height)
    def _shades(self) -> list[list]:
        cov = {r["ifc_id"]: r for r in self.shd_rows}
        old: dict[str, tuple[str, str]] = {}
        names: dict[str, str] = {}
        if not self.map.available:  # delivered before mapping.csv: the name carries the id of the element
            ids = {int(m[1]) for x in self.osm.getShadingSurfaces() if (m := re.match(r"IFC-(\d+)-", x.nameString()))}
            for path in ifc_map._source_paths(self.project):
                for i, found in ifc_map.step_guids(path, ids - set(map(int, old))).items():
                    old[str(i)] = found
            f = self.src.find("shading-source.json")
            names = {str(r.get("ifc_id")): r.get("name", "") for r in (json.loads(f.read_text(encoding="utf-8")) if f else [])}
        out = []
        for g in self.osm.getShadingSurfaceGroups():
            for x in g.shadingSurfaces():
                n_, w = x.nameString(), world(x, g)
                m = re.match(r"IFC-(\d+)-", n_)
                got = self.map.osm(n_, str(x.handle()))
                c = next((cov[r["ifc_id"]] for r in got if r["ifc_id"] in cov), None) or (cov.get(m[1]) if m else None)
                done, status = (_num(c["covered_share"]), c["status"]) if c else (None, "")
                src = self._mapped(n_, str(x.handle()), done, status)
                if src < 0 and m and not self.map.available:
                    k, el = m[1], self.by_id.get(m[1], {})
                    guid, cls = old.get(k, (el.get("guid", ""), el.get("cls", "")))
                    cls = el.get("cls") or (c["cls"] if c else "") or ("IfcCurtainWall" if cls.upper() == "IFCCURTAINWALL" else cls)
                    src = self._record(("id", k), [k], [guid] if guid else [], cls, el.get("name") or names.get(k) or (c["name"] if c else ""), el.get("type", ""), cov=done, status=status)
                out.append([n_, self._level_at(w), round(x.grossArea(), 3), self.azimuth(newell(w)), self.ring(w), src, osm_changes.transmittance(x),
                            g.shadingSurfaceType(), self._why_not(n_, str(x.handle())) if src < 0 else -1])
        return sorted(out, key=lambda h: h[0])

    # -- IFC elements that are not in the model
    def _not_modelled(self) -> list[list]:
        out, seen = [], set()
        f = self.src.find("openings-source.json")  # one rectangle per element: it records where each one is
        placed = {str(r.get("ifc_id")): (r["bounds_xy_m"], r["z_min_m"], r["z_max_m"]) for r in (json.loads(f.read_text(encoding="utf-8")).get("records", []) if f else [])
                  if r.get("bounds_xy_m") and r.get("z_max_m") is not None}

        def add(i: str, guid: str, cls: str, name: str, why: str, storey: str) -> None:
            if i in seen:
                return
            seen.add(i)
            el, rec = self.by_id.get(i), placed.get(i)
            corners = (el["pts"].min(axis=0), el["pts"].max(axis=0)) if el else ((*rec[0][:2], rec[1]), (*rec[0][2:], rec[2])) if rec else None
            box = [self.ring([c])[0] for c in corners] if corners else 0
            out.append([i, guid or (el["guid"] if el else ""), cls or (el["cls"] if el else ""), name or (el["name"] if el else ""), why,
                        self.s_ix.get(self.on.get(i, ""), -1), box, storey or (el["storey"] if el else "")])

        for r in self.op_rows:
            if r.get("status") not in ("compiled", "hand edit"):
                add(r["ifc_id"], r["ifc_guid"], "", r["name"], WHY.get(r.get("why", ""), r.get("why") or "other"), "")
        for r in self.cov_rows:
            if r["status"] == "missing":
                add(r["ifc_ids"], "", "", r["ifc_names"], "missing", r["story"])
        for r in self.shd_rows:
            if r["status"] == "missing":
                add(r["ifc_id"], "", r["cls"], r["name"], "shade", r["storey"])
        if out and not any(u[6] for u in out):
            self.src.miss("inventory")
        return out

    # -- what could be better, and what the audit fails
    def _check(self, audit: dict, S: list) -> dict:
        level = {i: s[1] for i, s in enumerate(self.spaces)}
        fixed = self._verticals()
        spaces = []
        for i, s in enumerate(self.osm_spaces):
            floors = [Polygon(world(f, s)[:, :2]).buffer(1e-3, join_style="mitre") for f in s.surfaces() if f.surfaceType() == "Floor"]
            u = unary_union(floors).buffer(-1e-3, join_style="mitre").simplify(2e-3) if floors else Polygon()
            parts = [p for p in getattr(u, "geoms", [u]) if p.geom_type == "Polygon"]
            p = max(parts, key=lambda q: q.area) if parts else Polygon()
            v = fixed.get(self.stories[level[i]][0], [])
            at = list(p.representative_point().coords[0]) if not p.is_empty else [0.0, 0.0]
            spaces.append({"name": self.spaces[i][0], "level": level[i], "poly": p, "at": at,
                           "fixed": any(p.intersection(q).area >= 0.9 * max(p.union(q).area, 1e-9) for q in v)})
        pieces = []
        for i, w in enumerate(self.rings):
            r = [tuple(map(float, q)) for q in w]
            other = S[i][5]
            pieces.append({"space": S[i][3], "other": S[other][3] if other >= 0 else None, "type": TYPES[S[i][1]], "bc": S[i][2], "ring": r, "area": S[i][6],
                           "width": round(preview3d.width(r), 3), "small": S[i][0] in self.g7})
        out = model_check.of_model([s[0] for s in self.stories], spaces, pieces)
        out["verticals"] = any(s["fixed"] for s in spaces)
        out["entries"] = self._failures(audit) + out["entries"]
        for k, e in enumerate(out["entries"]):
            e["id"] = k
        for e in out["entries"]:
            for drop in ("items", "src", "closing", "f21", "go"):
                e.pop(drop, None)
        return out

    def _verticals(self) -> dict[str, list[Polygon]]:
        """The vertical elements frozen in F2.1, per storey ({} when the compile is not there)."""
        out: dict[str, list[Polygon]] = {}
        for f in sorted(self.src.b.glob("*-verticals.json")) if self.src.b else []:
            rec = json.loads(f.read_text(encoding="utf-8"))
            out[rec.get("level", f.name[:-len("-verticals.json")])] = [Polygon(v["polygon"], v.get("holes", [])).buffer(0) for v in rec.get("verticals", [])]
        return out

    def _failures(self, audit: dict) -> list[dict]:
        """One entry per element a check of the audit fails on (G7 only warns: it has its own list)."""
        by_upper = {n.upper(): i for n, i in self.s_ix.items()}
        sub = {x.nameString().upper(): self.s_ix.get(_name(x.surface()), None) for x in self.osm.getSubSurfaces()}
        floors: dict[str, list[int]] = {}
        for i, s in enumerate(self.surfaces):
            if s.surfaceType() == "Floor":
                floors.setdefault(s.space().get().nameString().upper(), []).append(i)
        groups: dict[tuple, dict] = {}
        for c in audit["checks"]:
            if c["verdict"] != "FAIL" or c["id"] == "G7":
                continue
            rows = c.get("items") or c.get("geometry_details") or [{}]
            for it in rows:
                it = it if isinstance(it, dict) else {"": it}
                names = [str(v).upper() for k, v in it.items() if k in ("surface", "against", "partner", "opening", "subsurface", "space", "a", "b") and isinstance(v, str)]
                els = sorted({i for n in names for i in ([by_upper[n]] if n in by_upper else [sub[n]] if sub.get(n) is not None else floors.get(n, []))})
                msg = f"{c['id']} {c['name']}" + "".join(f" · {k} {v}".replace("  ", " ") for k, v in it.items() if k not in ("text", "image") and v not in ("", None))
                g = groups.setdefault((c["id"], tuple(els) or msg), {"msg": msg, "els": els})
                g["n"] = g.get("n", 0) + 1
        out = []
        for g in groups.values():
            els = g["els"]
            st = sorted({self.spaces[self.sp_ix[self.surfaces[i].space().get().nameString()]][1] for i in els})
            pts = np.vstack([self.rings[i] for i in els]) if els else None
            out.append({"group": "fix", "kind": "audit", "st": [self.stories[k][0] for k in st], "rooms": [], "els": els, "n": len(els),
                        "m2": round(sum(self.surfaces[i].grossArea() for i in els), 3), "g7": 0, "d": None, "dmax": 0, "pairs": [], "msg": g["msg"],
                        "at": [round(float(c), 3) for c in pts[:, :2].mean(axis=0)] if els else None, "box": None, "between": False, "count": None,
                        "z": sorted({round(float(z), 3) for z in pts[:, 2]}) if els else [], "acc": False})
        return out

    # -- changes
    def _changes(self, S, O, H) -> dict:
        got = osm_changes.between(self.osm, osm_changes.load(self.previous))
        rev = self.previous.resolve().parent.name if rev_number(self.previous.resolve().parent.name) is not None else self.previous.stem
        out = {"rev": rev, "ghost": [], "count": {}}
        for k, rows in (("S", S), ("O", O), ("H", H)):
            by = dict(zip(got[k]["names"], got[k]["res"], strict=True))
            out[k] = [[*by[r[0]][:2]] if by[r[0]][:2] != ("same", "") else 0 for r in rows]
            for e in got[k]["gone"]:
                out["ghost"].append([k, e["name"], round(e["area"], 3), self._level_at(e["p"]), self.ring(e["p"])])
            out["count"][k] = got[k]["count"]
        self.report["changes"] = out["count"]
        return out


def _net(w, n, subs, ring) -> list:
    """Polygons (rings of vertex indices) of a surface less its openings, so that a window is never behind its wall."""
    ref = np.array([0.0, 0.0, 1.0]) if abs(n[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = np.cross(ref, n)
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    to2 = lambda p: [((q - w[0]) @ u, (q - w[0]) @ v) for q in p]
    back = lambda c: [w[0] + u * a + v * b for a, b in c]
    g = Polygon(to2(w)).buffer(0).difference(unary_union([Polygon(to2(s)).buffer(0) for s in subs]))
    return [[ring(back(list(r.coords)[:-1])) for r in (p.exterior, *p.interiors)]
            for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > 1e-5]


# ----------------------------------------------------------------------------------------------- the page

def write(project, osm: Path | None = None, out: Path | None = None, previous: Path | str | None = None, lang: str | None = None,
          work_b: Path | None = None) -> dict:
    """Write the page; `previous`: an OSM, None = the revision before, "none" = no comparison. Returns {out, size_kb, seconds, ...}."""
    from bim2osm import i18n
    from bim2osm.viewer3d import viewer_page

    t0 = time.time()
    osm = Path(osm) if osm else delivered_osm(project)
    project = home_of(osm, project)
    before = None if previous == "none" else Path(previous) if previous else previous_osm(project, osm)
    b = _Build(project, osm, before, work_b)
    data = b.data()
    texts = i18n.viewer_texts(lang or i18n.language(project.cfg))
    data |= {"phase": i18n.Texts(texts.lang).phase("3.1", short=True), "phase_number": "6"}
    out = Path(out) if out else default_out(project, osm)
    out.parent.mkdir(parents=True, exist_ok=True)
    page = viewer_page(data, texts)
    out.write_text(page, encoding="utf-8")
    _in_manifest(out)
    return {"out": out, "previous": str(before) if before else None, "lang": texts.lang, "size_kb": round(len(page.encode()) / 1024),
            "seconds": round(time.time() - t0, 1), **b.report}


def default_out(project, osm: Path) -> Path:
    """Beside the OSM of a revision that is not approved; an approved package and a format 0 delivery are never written to."""
    from bim2osm.package import read_state

    lay, rev = project.layout, Path(osm).resolve().parent
    if lay.v1 and rev.parent == lay.revisions("3.1").resolve():
        gate = (read_state(lay).get("gates") or {}).get("F3.1") or {}
        if gate.get("revision") != rev.name:
            return rev / (v2_file("3.1", NAME, name_of(lay.root)) if lay.v2 else NAME)
    return project.work / "viewer" / NAME


def _in_manifest(out: Path) -> None:
    """The hash of the page in the manifest of the revision it was written into."""
    f = phase_file(out.parent, "manifest.json")
    if out.name not in (NAME, v2_file("3.1", NAME, name_of(out.parent.parent.parent))) or not f.exists():
        return
    data = json.loads(f.read_text(encoding="utf-8"))
    if isinstance(data.get("files"), dict):
        data["files"][out.name] = _sha(out)
        f.write_text(json.dumps(data, indent=1))


def write_beside(project, osm: Path, work_b: Path) -> dict:
    """The viewer of a delivery (`deliver`): a page that fails never stops the delivery of the OSM; it says so instead."""
    out = osm.parent / NAME
    try:
        return write(project, osm, out, work_b=work_b)
    except Exception as e:  # noqa: BLE001
        text = f"The 3D model could not be written ({type(e).__name__}: {e}). Run: bim2osm viewer {home_of(osm, project).root}"
        out.write_text(f"<!doctype html><meta charset=utf-8><title>3D model</title><p>{html.escape(text)}</p>", encoding="utf-8")
        return {"out": out, "error": text}
