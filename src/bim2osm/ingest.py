"""Copy source files into a project, hash them and write an inventory.

``bim2osm ingest <project> <file…>`` copies each file to ``inputs/<type>/`` (never modifying the
original), records its SHA256 in ``inputs/<type>/SHA256SUMS`` (``sha256sum -c`` format) and rewrites
``inputs/inventory.md`` with one row per ingested file and a measured summary per type:

- IFC: schema, authoring application, length unit, storeys, IfcSpace, IfcWindow, IfcDoor;
- DXF: $INSUNITS, layers, modelspace entities; DWG: listed only (convert with ``scripts/dwg_inventory.py``);
- PDF: pages, and per page whether it holds vector drawings or only images.

``--reference <file-or-dir>`` copies documents or other models (MEP IFCs, specs) to ``inputs/reference/``
(a directory keeps its name and relative paths), hashed and listed, never read as the building IFC.
``--remove <inputs-relative-path>`` moves an input to ``<work>/removed-inputs/`` (nothing is deleted) and drops
its SHA256SUMS line. Site checks: the IfcSite of every IFC in ``inputs/ifc/``
is compared with the others (warning beyond 1 km) and with the area of use of the projected CRS it declares;
the warnings go to stdout, ``inventory.md`` ("Site checks") and ``inventory.json``; they never stop ``ingest``.

``changed_inputs`` re-checks every ``inputs/*/SHA256SUMS`` (hashing only files whose size or mtime moved,
cache in ``work/inputs-hash-cache.json``); ``Project.load`` warns and ``bim2osm run`` stops on a change.
"""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

from bim2osm.dwg import INSUNITS, sha256
from bim2osm.layout import config_path, is_project, new_config_path

TYPES = {".ifc": "ifc", ".dwg": "dwg", ".dxf": "dxf", ".pdf": "pdf", ".osm": "osm", ".epw": "epw",
         ".geojson": "context", ".json": "context", ".csv": "tables", ".xlsx": "tables"}


SUMS_V2 = "sha256sums.txt"  # format 2 (lower case); SHA256SUMS before, same `sha256sum -c` content


def _sums(root: Path, fmt: int | None = None) -> str:
    """Name of the hash list of an inputs folder: ``sha256sums.txt`` (format 2), ``SHA256SUMS`` before."""
    from bim2osm.layout import format_of

    return SUMS_V2 if (format_of(root) if fmt is None else fmt) >= 2 else "SHA256SUMS"


def _sums_files(root: Path) -> list[Path]:
    """Every hash list of the inputs: ``<type>/sha256sums.txt``, and one written by hand as ``SHA256SUMS``."""
    found = {p for n in {_sums(root), "SHA256SUMS"} for p in _in(root).glob(f"*/{n}")}
    return sorted(found)


def _in(root: Path, fmt: int | None = None) -> Path:
    """The inputs folder of a project (``inputs/``, ``00-inputs/`` in format 2)."""
    from bim2osm.layout import Layout

    return Layout(Path(root), fmt).inputs


def file_type(path: Path, fmt: int = 0) -> str:
    kind = TYPES.get(path.suffix.lower(), "other")
    if fmt >= 1:  # format 1 (bim2osm.layout): folders by kind of data, in English
        kind = {"epw": "weather", "osm": "reference", "tables": "reference"}.get(kind, kind)
        if path.suffix.lower() in (".ddy", ".stat"):
            kind = "weather"
    return kind


def read_sums(path: Path) -> dict[str, str]:
    """name -> sha256 from a SHA256SUMS file (``<hash>  <name>`` or ``<hash> *<name>``)."""
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                digest, name = line.split(None, 1)
                name = name.lstrip("*")
                out[name.removeprefix("./")] = digest
    return out


def _resolve(root: Path, sums_path: Path, name: str) -> Path:
    """An entry is relative to its SHA256SUMS folder; hand-written files may be relative to ``inputs/`` or to
    the project (e.g. ``inputs/mep/SHA256SUMS`` listing ``reference/mep/…``)."""
    for base in (sums_path.parent, _in(root), root):
        if (base / name).exists():
            return base / name
    return sums_path.parent / name


def _write_sums(path: Path, sums: dict[str, str]) -> None:
    path.write_text("".join(f"{h}  {n}\n" for n, h in sorted(sums.items())), encoding="utf-8")


def inspect_ifc(path: Path) -> dict:
    import ifcopenshell
    import ifcopenshell.util.unit

    f = ifcopenshell.open(str(path))
    apps = [a.ApplicationFullName + (f" {a.Version}" if a.Version else "") for a in f.by_type("IfcApplication")]
    storeys = sorted(f.by_type("IfcBuildingStorey"), key=lambda s: s.Elevation or 0.0)
    scale = ifcopenshell.util.unit.calculate_unit_scale(f)
    unit = {1.0: "m", 0.001: "mm", 0.01: "cm"}.get(round(scale, 6), f"{scale:g} m")
    if not apps:  # no IfcOwnerHistory: the header's originating system
        apps = [f.header.file_name.originating_system or "?"]
    return {"schema": f.schema, "application": "; ".join(dict.fromkeys(apps)), "unit": unit,
            "storeys": [s.Name for s in storeys], "IfcSpace": len(f.by_type("IfcSpace")),
            "IfcWindow": len(f.by_type("IfcWindow")), "IfcDoor": len(f.by_type("IfcDoor")),
            # names and levels as written in the file (F0 shows them; which ones are floors is decided in F1.1)
            "storey_levels": [{"name": s.Name, "elevation_m": round((s.Elevation or 0.0) * scale, 3)} for s in storeys],
            "site": _ifc_site(f)}


def _dms(v) -> float | None:
    """IfcCompoundPlaneAngleMeasure (deg, min, s, millionths) -> decimal degrees."""
    if not v:
        return None
    parts = list(v) + [0] * (4 - len(v))
    sign = -1 if any(x < 0 for x in parts) else 1
    d, m, s_, u = (abs(x) for x in parts[:4])
    return round(sign * (d + m / 60 + (s_ + u / 1e6) / 3600), 6)


def _ifc_site(f) -> dict:
    """Site as declared in the IFC: the first IfcSite with a reference latitude, its address and the CRS."""
    out: dict = {}
    for site in f.by_type("IfcSite"):
        lat, lon = _dms(site.RefLatitude), _dms(site.RefLongitude)
        if lat is None:
            continue
        out = {"name": site.Name, "lat": lat, "lon": lon, "elevation_m": site.RefElevation}
        addr = site.SiteAddress
        break
    else:
        addr = None
    if addr is None:
        for b in f.by_type("IfcBuilding"):
            addr = b.BuildingAddress or addr
    if addr is not None:
        lines = [*(addr.AddressLines or []), addr.PostalCode, addr.Town, addr.Region, addr.Country]  # as written (Revit swaps them)
        out["address"] = ", ".join(x for x in lines if x)
    crs = f.by_type("IfcProjectedCRS") if f.schema != "IFC2X3" else []
    if crs:
        out["crs"] = " · ".join(x for x in (crs[0].Name, crs[0].Description) if x)
        out["crs_name"], out["crs_description"] = crs[0].Name, crs[0].Description
    else:  # IFC2X3: the CRS may travel in the ePSet_ProjectedCRS property set (IfcProject or IfcSite)
        import ifcopenshell.util.element

        for ent in [*f.by_type("IfcProject"), *f.by_type("IfcSite")]:
            pset = ifcopenshell.util.element.get_psets(ent).get("ePSet_ProjectedCRS") or {}
            if pset.get("Name"):
                out["crs"] = " · ".join(str(x) for x in (pset.get("Name"), pset.get("Description")) if x)
                out["crs_name"], out["crs_description"] = pset.get("Name"), pset.get("Description")
                break
    return out


def _haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    (la1, lo1), (la2, lo2) = (tuple(map(math.radians, p)) for p in (a, b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def _point(site: dict) -> str:
    lat, lon = site["lat"], site["lon"]
    return f"{abs(lat):.4f} {'N' if lat >= 0 else 'S'}, {abs(lon):.4f} {'E' if lon >= 0 else 'W'}"


def _crs_area_check(file: str, site: dict) -> str | None:
    """A warning when the IfcSite point is outside the area of use of the CRS the IFC declares; an unknown
    CRS is said, never fatal."""
    name, desc = site.get("crs_name"), site.get("crs_description")
    try:
        from pyproj import CRS
    except ImportError:
        return f"{file}: CRS {name!r} not checked (pyproj is not installed)"
    crs = None
    for cand in (name, desc):
        if cand:
            try:
                crs = CRS.from_user_input(str(cand))
                break
            except Exception:  # noqa: BLE001, S112 (any name pyproj cannot read is "not recognised")
                continue
    if crs is None:
        return f"{file}: CRS {name or desc!r} not recognised; IfcSite ({_point(site)}) not checked against it"
    area = crs.area_of_use
    if area is None:
        return f"{file}: CRS {name!r} ({crs.name}) has no area of use; IfcSite not checked against it"
    w, s_, e, n = area.bounds
    lat, lon = site["lat"], site["lon"]
    inside_lon = (w <= lon <= e) if w <= e else (lon >= w or lon <= e)
    if s_ <= lat <= n and inside_lon:
        return None
    return (f"{file}: IfcSite ({_point(site)}) is outside the area of use of its CRS {name or desc} ({crs.name}: "
            f"lat {s_:g}..{n:g}, lon {w:g}..{e:g})")


def site_checks(details: list[dict]) -> dict[str, list[str]]:
    """file -> warnings, for the IFCs in ``inputs/ifc/`` that declare a site: every pair whose IfcSite points
    are more than 1 km apart, and every point outside the area of use of its declared projected CRS."""
    sites = [(d["file"], d["site"]) for d in details
             if d["file"].startswith("ifc/") and (d.get("site") or {}).get("lat") is not None
             and d["site"].get("lon") is not None]
    out: dict[str, list[str]] = {f: [] for f, _ in sites}
    for i, (fa, sa) in enumerate(sites):
        for fb, sb in sites[i + 1:]:
            km = _haversine_km((sa["lat"], sa["lon"]), (sb["lat"], sb["lon"]))
            if km > 1.0:
                msg = (f"IfcSite differs by {km:.1f} km: {fa} ({_point(sa)}) vs {fb} ({_point(sb)}); "
                       "say in the project card which one is the site")
                out[fa].append(msg)
                out[fb].append(msg)
    for f, site in sites:
        if site.get("crs_name") or site.get("crs_description"):
            msg = _crs_area_check(f, site)
            if msg:
                out[f].append(msg)
    return out


def site_warnings(root: Path) -> list[str]:
    """The site checks stored in ``inputs/inventory.json`` (each message once, in file order)."""
    try:
        details = json.loads((_in(Path(root)) / "inventory.json").read_text())
    except (OSError, ValueError):
        return []
    return list(dict.fromkeys(m for d in details for m in d.get("site_checks", [])))


def inspect_weather(path: Path) -> dict:
    """EPW: station, coordinates, elevation, HDD18/CDD18 from daily means and monthly mean temperature.
    STAT: ASHRAE climate zone and Köppen class. Other weather files (.ddy): nothing measured."""
    import re

    suffix = path.suffix.lower()
    if suffix == ".epw":
        lines = path.read_text(encoding="latin-1").splitlines()
        h = lines[0].split(",")
        temps = [float(x.split(",")[6]) for x in lines[8:] if x.count(",") > 6]
        days = [sum(temps[i:i + 24]) / 24 for i in range(0, len(temps) - 23, 24)]
        months = [int(x.split(",")[1]) for x in lines[8:] if x.count(",") > 6]
        monthly = [round(sum(t for t, m in zip(temps, months) if m == k) / max(1, months.count(k)), 1)
                   for k in range(1, 13)]
        return {"station": h[1], "country": h[3], "source": h[4], "wmo": h[5], "lat": float(h[6]), "lon": float(h[7]),
                "elevation_m": float(h[9]), "hdd18": round(sum(max(0.0, 18 - d) for d in days)),
                "cdd18": round(sum(max(0.0, d - 18) for d in days)), "t_min": min(temps), "t_max": max(temps),
                "t_mean": round(sum(temps) / len(temps), 1), "monthly_mean": monthly}
    if suffix == ".stat":
        text = path.read_text(encoding="latin-1")
        zone = re.search(r'Climate Zone "(\w+)" \(ASHRAE Standard ([\w.-]+)\)', text)
        koppen = re.search(r'Climate type "(\w+)" \(K', text)
        return {"ashrae_zone": zone.group(1) if zone else None, "ashrae_standard": zone.group(2) if zone else None,
                "koppen": koppen.group(1) if koppen else None}
    return {}


def inspect_dxf(path: Path) -> dict:
    import ezdxf
    from ezdxf import recover

    try:
        doc = ezdxf.readfile(str(path))
    except ezdxf.DXFStructureError:
        doc, _ = recover.readfile(str(path))
    code = doc.header.get("$INSUNITS", 0)
    return {"version": doc.dxfversion, "units": INSUNITS.get(code, f"code {code}"), "layers": len(doc.layers),
            "entities": len(doc.modelspace())}


def inspect_pdf(path: Path) -> dict:
    import pymupdf

    pages = []
    with pymupdf.open(str(path)) as doc:
        for page in doc:
            pages.append("vector" if page.get_drawings() else ("images" if page.get_images() else "text"))
    return {"pages": len(pages), "vector_pages": pages.count("vector"), "kinds": pages}


INSPECT = {"ifc": inspect_ifc, "dxf": inspect_dxf, "pdf": inspect_pdf, "weather": inspect_weather, "epw": inspect_weather}


def _describe(kind: str, info: dict) -> str:
    if "error" in info:
        return f"not read: {info['error']}"
    if kind == "ifc":
        st = info["storeys"]
        return (f"{info['schema']}, {info['application']}, unit {info['unit']}, {len(st)} storeys "
                f"({', '.join(st)}), IfcSpace {info['IfcSpace']}, IfcWindow {info['IfcWindow']}, "
                f"IfcDoor {info['IfcDoor']}")
    if kind == "dxf":
        return f"DXF {info['version']}, units {info['units']}, {info['layers']} layers, {info['entities']} entities"
    if kind == "pdf":
        return f"{info['pages']} pages, {info['vector_pages']} vector"
    if kind in ("weather", "epw") and info.get("station"):
        return (f"{info['station']} ({info['country']}, WMO {info['wmo']}), {info['lat']:.3f} N {info['lon']:.3f} E, "
                f"{info['elevation_m']:g} m, HDD18 {info['hdd18']}, CDD18 {info['cdd18']}")
    if kind in ("weather", "epw") and info.get("ashrae_zone"):
        return f"ASHRAE climate zone {info['ashrae_zone']} ({info['ashrae_standard']}), Köppen {info['koppen']}"
    if kind == "dwg":
        return "not read: convert it to DXF (LibreDWG dwg2dxf)"
    return ""


def _reference_items(paths: list[Path]) -> tuple[list[tuple[Path, str]], list[Path]]:
    """(source, name relative to ``inputs/reference/``) for each reference: a file by its name, a directory
    recursively under its own name with its relative paths. Symlinks inside a directory are never followed (they
    could reach outside the tree, or be broken): they are returned apart, to be reported as skipped."""
    import os

    items, links = [], []
    for src in map(Path, paths):
        if src.is_dir():
            top = src.resolve().name
            for d, dirs, names in os.walk(src, followlinks=False):
                for n in sorted(dirs):
                    if (Path(d) / n).is_symlink():
                        links.append(Path(d) / n)
                dirs[:] = sorted(n for n in dirs if not (Path(d) / n).is_symlink())
                for n in sorted(names):
                    f = Path(d) / n
                    if f.is_symlink():
                        links.append(f)
                    elif f.is_file():
                        items.append((f, f"{top}/{f.relative_to(src).as_posix()}"))
        elif src.is_file():
            items.append((src, src.name))
        else:
            raise FileNotFoundError(src)
    return items, links


def _lexical(path: Path) -> Path:
    """Absolute and normalised without resolving symlinks (``..`` folded lexically)."""
    import os

    return Path(os.path.normpath(os.path.abspath(path)))


def _listed(root: Path) -> dict[Path, list[tuple[Path, str]]]:
    """Lexical path of each input -> every (SHA256SUMS, name) that lists it (one file may be listed twice)."""
    out: dict[Path, list[tuple[Path, str]]] = {}
    for sums_path in _sums_files(root):
        for name in read_sums(sums_path):
            out.setdefault(_lexical(_resolve(root, sums_path, name)), []).append((sums_path, name))
    return out


def _plan_remove(root: Path, paths: list[str]) -> list[Path]:
    """Validate ``--remove`` paths and return the lexical paths to take out (files or symlinks, never a symlink's
    target). Raises before anything is touched."""
    import os

    inputs = _lexical(_in(root))
    listed = _listed(root)
    targets: list[Path] = []
    for raw in paths:
        rel = Path(raw)
        if rel.parts[:1] == (_in(root).name,):
            rel = Path(*rel.parts[1:])
        target = _lexical(inputs / rel)
        if rel.is_absolute() or target == inputs or not target.is_relative_to(inputs):
            raise ValueError(f"{raw}: not a path inside {root / 'inputs'}; only inputs can be removed")
        if target.name in ("SHA256SUMS", SUMS_V2, "inventory.md", "inventory.json"):
            raise ValueError(f"{raw}: written by ingest, not an input")
        below = {p for p in listed if p == target or p.is_relative_to(target)}
        if target.is_dir() and not target.is_symlink():
            for d, dirs, names in os.walk(target, followlinks=False):
                below |= {_lexical(Path(d) / n) for n in names if n not in ("SHA256SUMS", SUMS_V2)}
                below |= {_lexical(Path(d) / n) for n in dirs if (Path(d) / n).is_symlink()}
        elif os.path.lexists(target):
            below.add(target)
        if not below:
            raise FileNotFoundError(f"{raw}: no input there (not on disk, not in any sha256sums.txt)")
        targets += [p for p in sorted(below) if p not in targets]
    return targets


def _plan_ingest(root: Path, fmt: int, files: list[Path], reference: list[Path], force: bool,
                 removing: set[Path] = frozenset()) -> tuple[list[tuple], list[Path]]:
    """Validate the sources and return the copies to make, plus the symlinks skipped in reference folders.
    A destination already listed (or on disk) with another sha256, or two sources of this call with the same
    destination and different content, is refused unless ``force`` (then the last one wins)."""
    for src in map(Path, files):
        if src.suffix.lower() == ".rvt":
            raise ValueError(f"{src.name}: a Revit model enters as an IFC exported from Revit (File > Export > IFC); "
                             "bim2osm does not read .rvt")
        if not src.is_file():
            raise FileNotFoundError(src)
    for src in map(Path, reference):
        if not src.exists():
            raise FileNotFoundError(src)
    items = [(src, file_type(src, fmt), src.name) for src in map(Path, files)]
    refs, links = _reference_items(list(reference))
    items += [(src, "reference", name) for src, name in refs]
    plan: dict[Path, tuple] = {}
    for src, kind, name in items:
        folder = _in(root, fmt) / kind
        dest = folder / name
        digest = sha256(src)
        key = _lexical(dest)
        if key in plan:
            first = plan[key]
            if first[5] != digest and not force:
                raise ValueError(f"{first[0]} and {src} would both become {dest} with different content; "
                                 "rename one, or use --force to keep the last")
            plan[key] = (src, kind, name, folder, dest, digest, first[6])
            continue
        old = None
        if key not in removing:
            old = read_sums(folder / _sums(root, fmt)).get(name) or (sha256(dest) if dest.is_file() else None)
        if old and old != digest and not force:
            raise ValueError(f"{dest} exists with another sha256 ({old[:12]}… vs {digest[:12]}…); "
                             "use --force to replace a source input")
        plan[key] = (src, kind, name, folder, dest, digest, old)
    return list(plan.values()), links


def update(root: Path, files: list[Path] = (), force: bool = False, reference: list[Path] = (),
           remove: list[str] = ()) -> dict:
    """One ``ingest`` call: validate every removal and every source first (nothing is touched if any is wrong),
    then remove, then copy. If an action fails midway, SHA256SUMS, the inventory and the README are still
    rewritten for what was done, and the error is returned with it.

    Returns ``{"removed": [...], "done": [...], "skipped_links": [...], "error": str | None}``."""
    root = Path(root)
    if not is_project(root):
        for src in [*map(Path, files), *map(Path, reference)]:  # a typo must not leave a new empty project
            if not src.exists():
                raise FileNotFoundError(src)
    fmt_new = not is_project(root)
    from bim2osm.layout import LATEST, format_of

    fmt = LATEST if fmt_new else format_of(root)
    targets = _plan_remove(root, list(remove)) if remove else []
    plan, links = _plan_ingest(root, fmt, list(files), list(reference), force, set(targets))
    if fmt_new:  # a new project starts in the latest format (bim2osm.layout)
        root.mkdir(parents=True, exist_ok=True)
        new_config_path(root, fmt).parent.mkdir(parents=True, exist_ok=True)
        new_config_path(root, fmt).write_text(json.dumps({"name": root.name, "layout": fmt}, indent=2) + "\n")
    out = {"removed": [], "done": [], "skipped_links": [str(p) for p in links], "error": None}
    try:
        out["removed"] = removed = []
        _apply_remove(root, targets, removed)
        for src, kind, name, folder, dest, digest, old in plan:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if src.resolve() != dest.resolve():
                shutil.copy2(src, dest)
            sums = read_sums(folder / _sums(root, fmt))
            sums[name] = digest
            _write_sums(folder / _sums(root, fmt), sums)
            out["done"].append({"file": str(dest.relative_to(root)), "type": kind, "sha256": digest,
                                "replaced": bool(old and old != digest)})
    except OSError as e:
        out["error"] = f"{type(e).__name__}: {e} (stopped there; what is listed above was done)"
    finally:
        _refresh(root, format_of(root))
    return out


def ingest(root: Path, files: list[Path], force: bool = False, reference: list[Path] = ()) -> list[dict]:
    """Copy, hash and inventory ``files`` into ``root/inputs/<type>/`` and ``reference`` (files or directories,
    any extension) into ``root/inputs/reference/``. An input already there with another hash is refused unless
    ``force`` (it would change a source the project was built from)."""
    res = update(root, files, force, reference)
    if res["error"]:
        raise OSError(res["error"])
    return res["done"]


def _refresh(root: Path, fmt: int) -> None:
    write_inventory(root)
    if fmt >= 1:
        from bim2osm.package import write_readme

        write_readme(root)


def _apply_remove(root: Path, targets: list[Path], done: list[dict]) -> None:
    import os

    from bim2osm.layout import work_dir

    inputs = _lexical(_in(root))
    listed = _listed(root)
    bin_ = work_dir(root) / "removed-inputs"
    cfg_text = config_path(root).read_text() if config_path(root).exists() else ""
    for path in targets:
        rel = path.relative_to(inputs)
        entries = listed.get(path, [])
        moved = None
        if os.path.lexists(path):  # the path itself: a symlink is moved as a link, its target stays
            dest = bin_ / rel
            k = 1
            while os.path.lexists(dest):  # an earlier removal of the same path stays
                dest = bin_ / rel.parent / f"{rel.name}.{k}"
                k += 1
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), dest)
            moved = str(dest.relative_to(root))
        for sums_path, name in entries:  # every SHA256SUMS that lists it
            sums = read_sums(sums_path)
            sums.pop(name, None)
            if sums:
                _write_sums(sums_path, sums)
            elif sums_path.exists():
                sums_path.unlink()
        file = f"{_in(root).name}/{rel.as_posix()}"
        done.append({"file": file, "sums": [str(s.relative_to(root)) for s, _ in entries], "moved_to": moved,
                     "still_named_in_project_json": file in cfg_text})
    for d in sorted({p.parent for p in targets}, key=lambda p: -len(p.parts)):  # empty folders left behind
        while d != inputs and d.is_relative_to(inputs) and d.is_dir() and not d.is_symlink() and not any(d.iterdir()):
            d.rmdir()
            d = d.parent


def remove(root: Path, paths: list[str]) -> list[dict]:
    """Take inputs out of the project: each path is relative to ``inputs/`` (a file, or a directory = every file
    under it), taken lexically (a symlink is moved as a link, never its target). The file is moved to
    ``<work>/removed-inputs/<same path>`` (nothing is deleted), every SHA256SUMS line naming it is dropped, and the
    inventory (and the format-1 README) is rewritten. A path outside ``inputs/`` is refused."""
    res = update(root, remove=paths)
    if res["error"]:
        raise OSError(res["error"])
    return res["removed"]


def write_inventory(root: Path) -> Path:
    """``inputs/inventory.md``: every file listed in an ``inputs/*/SHA256SUMS``, measured from the copy."""
    rows, details = [], []
    for sums_path in _sums_files(root):
        kind = sums_path.parent.name
        for name, digest in sorted(read_sums(sums_path).items()):
            path = _resolve(root, sums_path, name)
            if not path.exists():
                rows.append(f"| `{kind}/{name}` | {kind} | missing | `{digest[:12]}` | |")
                continue
            info = {}
            if kind in INSPECT:
                try:
                    info = INSPECT[kind](path)
                except Exception as e:  # noqa: BLE001 (an unreadable input is listed, not fatal)
                    info = {"error": f"{type(e).__name__}: {e}"}
            size = path.stat().st_size / 1e6
            rows.append(f"| `{kind}/{name}` | {kind} | {size:.2f} MB | `{digest[:12]}` | {_describe(kind, info)} |")
            if info:
                details.append({"file": f"{kind}/{name}", **info})
    checks = site_checks(details)
    for d in details:
        if d["file"] in checks:
            d["site_checks"] = checks[d["file"]]
    warnings = list(dict.fromkeys(m for ms in checks.values() for m in ms))
    site_md = ""
    if checks:
        site_md = ("\n## Site checks\n\nIfcSite of the IFCs in `inputs/ifc/` compared with each other (> 1 km) and with "
                   "the area of use of the projected CRS each declares.\n\n"
                   + ("".join(f"- WARNING {m}\n" for m in warnings) if warnings else
                      f"- no warning ({len(checks)} IFC with a site)\n"))
    out = _in(root) / "inventory.md"
    out.write_text("# Inputs inventory\n\nWritten by `bim2osm ingest`; hashes in `"
                   f"{_in(root).name}/<type>/{_sums(root)}`.\n\n"
                   "| File | Type | Size | sha256 | Measured |\n|---|---|---|---|---|\n" + "\n".join(rows) + "\n"
                   + site_md, encoding="utf-8")
    (_in(root) / "inventory.json").write_text(json.dumps(details, indent=2, ensure_ascii=False))
    return out


def changed_inputs(root: Path) -> list[str]:
    """Inputs whose sha256 no longer matches their ``SHA256SUMS`` (or that are missing)."""
    root = Path(root)
    from bim2osm.layout import work_dir

    work = work_dir(root)
    cache_path = work / "inputs-hash-cache.json"
    try:
        cache = json.loads(cache_path.read_text())
    except (OSError, ValueError):
        cache = {}
    changed, new_cache = [], {}
    for sums_path in _sums_files(root):
        for name, digest in read_sums(sums_path).items():
            path = _resolve(root, sums_path, name)
            rel = str(path.relative_to(root))
            if not path.exists():
                changed.append(f"{rel}: missing")
                continue
            st = path.stat()
            key = [st.st_size, st.st_mtime_ns]
            hit = cache.get(rel)
            current = hit["sha256"] if hit and hit["key"] == key else sha256(path)
            new_cache[rel] = {"key": key, "sha256": current}
            if current != digest:
                changed.append(f"{rel}: sha256 {current[:12]}… does not match sha256sums.txt {digest[:12]}…")
    if new_cache and work.is_dir() and new_cache != cache:
        try:
            cache_path.write_text(json.dumps(new_cache, indent=1))
        except OSError:
            pass
    return changed
