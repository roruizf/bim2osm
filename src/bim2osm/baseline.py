"""Geometric baseline of a reference OSM: tables of spaces, stories, surfaces, sub-surfaces, facades.

Geometry (areas, heights, orientation) comes from the OpenStudio API in absolute coordinates.
Orientation is the true azimuth of the outward normal (building north axis applied), binned to
N/E/S/W for walls; roofs and floors are "roof" / "floor", whatever their azimuth.
"""

from __future__ import annotations

import csv
import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

import openstudio

FACADES = ("N", "E", "S", "W")


@dataclass
class SpaceRow:
    name: str
    story: str
    thermal_zone: str
    space_type: str
    floor_z: float
    height: float
    floor_area: float
    volume: float
    multiplier: int
    part_of_total_floor_area: bool


@dataclass
class SurfaceRow:
    name: str
    space: str
    surface_type: str
    boundary: str
    gross_area: float
    net_area: float
    azimuth: float
    tilt: float
    orientation: str


@dataclass
class SubSurfaceRow:
    name: str
    sub_surface_type: str
    surface: str
    space: str
    host_type: str
    host_boundary: str
    area: float
    orientation: str


def load(osm: Path) -> openstudio.model.Model:
    loaded = openstudio.model.Model.load(openstudio.path(str(osm)))
    if not loaded.is_initialized():
        raise ValueError(f"cannot load {osm}")
    return loaded.get()


def _absolute_vertices(surface) -> list:
    space = surface.space()
    t = space.get().transformation() if space.is_initialized() else openstudio.Transformation()
    return list(t * surface.vertices())


def _azimuth_tilt(vertices, north_axis: float) -> tuple[float, float]:
    normal = openstudio.getOutwardNormal(vertices)
    if not normal.is_initialized():
        return float("nan"), float("nan")
    n = normal.get()
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, n.z()))))
    # Compass azimuth (clockwise from +Y), then rotate by the building north axis.
    azimuth = (math.degrees(math.atan2(n.x(), n.y())) + north_axis) % 360.0
    return azimuth, tilt


def orientation(surface_type: str, azimuth: float) -> str:
    if surface_type == "RoofCeiling":
        return "roof"
    if surface_type == "Floor":
        return "floor"
    if math.isnan(azimuth):
        return "unknown"
    return FACADES[int(((azimuth + 45.0) % 360.0) // 90.0)]


def _name(optional) -> str:
    return optional.get().nameString() if optional.is_initialized() else ""


def space_rows(model) -> list[SpaceRow]:
    rows = []
    for space in model.getSpaces():
        zs = [v.z() for s in space.surfaces() for v in _absolute_vertices(s)]
        rows.append(SpaceRow(
            name=space.nameString(),
            story=_name(space.buildingStory()),
            thermal_zone=_name(space.thermalZone()),
            space_type=_name(space.spaceType()),
            floor_z=round(min(zs), 3) + 0.0 if zs else float("nan"),
            height=round(max(zs) - min(zs), 3) if zs else float("nan"),
            floor_area=space.floorArea(),
            volume=space.volume(),
            multiplier=space.multiplier(),
            part_of_total_floor_area=space.partofTotalFloorArea(),
        ))
    return sorted(rows, key=lambda r: (r.story, r.floor_z, r.name))


def surface_rows(model) -> list[SurfaceRow]:
    north = model.getBuilding().northAxis()
    rows = []
    for s in model.getSurfaces():
        azimuth, tilt = _azimuth_tilt(_absolute_vertices(s), north)
        rows.append(SurfaceRow(
            name=s.nameString(),
            space=_name(s.space()),
            surface_type=s.surfaceType(),
            boundary=s.outsideBoundaryCondition(),
            gross_area=s.grossArea(),
            net_area=s.netArea(),
            azimuth=round(azimuth, 2),
            tilt=round(tilt, 2),
            orientation=orientation(s.surfaceType(), azimuth),
        ))
    return sorted(rows, key=lambda r: (r.space, r.name))


def sub_surface_rows(model, surfaces: list[SurfaceRow]) -> list[SubSurfaceRow]:
    by_name = {r.name: r for r in surfaces}
    rows = []
    for ss in model.getSubSurfaces():
        host = by_name.get(_name(ss.surface()))
        rows.append(SubSurfaceRow(
            name=ss.nameString(),
            sub_surface_type=ss.subSurfaceType(),
            surface=host.name if host else "",
            space=host.space if host else "",
            host_type=host.surface_type if host else "",
            host_boundary=host.boundary if host else "",
            area=ss.grossArea() * ss.multiplier(),
            orientation=host.orientation if host else "unknown",
        ))
    return sorted(rows, key=lambda r: (r.space, r.name))


def story_rows(spaces: list[SpaceRow]) -> list[dict]:
    """One row per (story, floor level): the reference model's stories may be blocks, not levels."""
    acc: dict[tuple[str, float], dict] = defaultdict(
        lambda: {"spaces": 0, "floor_area": 0.0, "floor_area_counted": 0.0, "volume": 0.0}
    )
    for s in spaces:
        a = acc[(s.story, s.floor_z)]
        a["spaces"] += 1
        a["floor_area"] += s.floor_area * s.multiplier
        a["floor_area_counted"] += s.floor_area * s.multiplier if s.part_of_total_floor_area else 0.0
        a["volume"] += s.volume * s.multiplier
    return [{"story": k[0], "floor_z": k[1], **{f: (round(v, 2) if isinstance(v, float) else v)
                                                for f, v in a.items()}}
            for k, a in sorted(acc.items())]


def facade_rows(surfaces: list[SurfaceRow], subs: list[SubSurfaceRow]) -> list[dict]:
    """Exterior envelope by orientation: wall/roof area and each opening type (count, area)."""
    acc: dict[tuple[str, str], list] = defaultdict(lambda: [0, 0.0])
    for s in surfaces:
        if s.boundary == "Outdoors":
            a = acc[(s.orientation, f"{s.surface_type} (gross)")]
            a[0] += 1
            a[1] += s.gross_area
    for ss in subs:
        if ss.host_boundary == "Outdoors":
            a = acc[(ss.orientation, ss.sub_surface_type)]
            a[0] += 1
            a[1] += ss.area
    order = {o: i for i, o in enumerate((*FACADES, "roof", "floor", "unknown"))}
    return [{"orientation": o, "type": t, "count": c, "area": round(area, 2)}
            for (o, t), (c, area) in sorted(acc.items(), key=lambda kv: (order[kv[0][0]], kv[0][1]))]


def openstudio_totals(model) -> dict:
    """Totals as OpenStudio reports them: the reference the CSV tables are checked against."""
    b = model.getBuilding()
    return {
        "building_floor_area": b.floorArea(),
        "building_conditioned_floor_area": b.conditionedFloorArea().get()
        if b.conditionedFloorArea().is_initialized() else float("nan"),
        "building_exterior_wall_area": b.exteriorWallArea(),
        "building_exterior_surface_area": b.exteriorSurfaceArea(),
        "n_spaces": len(model.getSpaces()),
        "n_surfaces": len(model.getSurfaces()),
        "n_sub_surfaces": len(model.getSubSurfaces()),
        "n_stories": len(model.getBuildingStorys()),
    }


def _write_csv(path: Path, rows: list) -> None:
    dicts = [asdict(r) if not isinstance(r, dict) else r for r in rows]
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(dicts[0]))
        w.writeheader()
        w.writerows(dicts)


def build(osm: Path, out_dir: Path) -> dict:
    model = load(osm)
    spaces = space_rows(model)
    surfaces = surface_rows(model)
    subs = sub_surface_rows(model, surfaces)
    tables = {
        "spaces": spaces,
        "stories": story_rows(spaces),
        "surfaces": surfaces,
        "subsurfaces": subs,
        "facades": facade_rows(surfaces, subs),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        _write_csv(out_dir / f"{name}.csv", rows)
    return {"model": model, "totals": openstudio_totals(model), **tables}


def _table(rows: list[dict], cols: list[str]) -> str:
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]
    return "\n".join(lines)


def report(osm: Path, out_dir: Path, sha256: str) -> Path:
    """Write out_dir/baseline.md (summary) next to the CSV tables."""
    r = build(osm, out_dir)
    t = r["totals"]
    spaces = r["spaces"]
    excluded = [s for s in spaces if not s.part_of_total_floor_area]
    sum_all = sum(s.floor_area * s.multiplier for s in spaces)
    kinds = Counter((s.surface_type, s.boundary) for s in r["surfaces"])
    sub_kinds = Counter(s.sub_surface_type for s in r["subsurfaces"])
    md = [
        f"# Baseline — {osm.name}",
        "",
        f"- sha256: `{sha256}`",
        "- Generated by `bim2osm baseline`. Tables: spaces, stories, surfaces, subsurfaces, facades (CSV).",
        (f"- North axis: {r['model'].getBuilding().northAxis()} deg. Orientation = true azimuth of the outward"
        " normal binned N/E/S/W (±45°); roofs and floors are `roof` / `floor`."),
        "",
        "## Totals",
        "",
        (f"- Spaces: {t['n_spaces']} · stories: {t['n_stories']} · surfaces: {t['n_surfaces']}"
        f" · sub-surfaces: {t['n_sub_surfaces']}"),
        f"- Floor area, all spaces: {sum_all:.2f} m²",
        f"- Floor area counted by OpenStudio (`Building.floorArea`): {t['building_floor_area']:.2f} m²",
        f"- Difference {sum_all - t['building_floor_area']:.2f} m² = spaces with"
        f" `part_of_total_floor_area = False`: "
        + ", ".join(f"{s.name} ({s.floor_area:.2f})" for s in excluded),
        f"- Exterior wall area (gross): {t['building_exterior_wall_area']:.2f} m²",
        "",
        "## Stories × floor level",
        "",
        ("`BuildingStory` objects in this model may be building blocks rather than levels, hence one row per"
        " (story, floor_z)."),
        "",
        _table(r["stories"], ["story", "floor_z", "spaces", "floor_area", "floor_area_counted", "volume"]),
        "",
        "## Exterior envelope by orientation",
        "",
        _table(r["facades"], ["orientation", "type", "count", "area"]),
        "",
        "## Surfaces by type and boundary condition",
        "",
        _table([{"type": k[0], "boundary": k[1], "count": v} for k, v in sorted(kinds.items())],
               ["type", "boundary", "count"]),
        "",
        "## Sub-surfaces by type",
        "",
        _table([{"type": k, "count": v} for k, v in sorted(sub_kinds.items())], ["type", "count"]),
        "",
    ]
    path = out_dir / "baseline.md"
    path.write_text("\n".join(md))
    return path
