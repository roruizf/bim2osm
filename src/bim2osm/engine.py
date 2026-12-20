"""Minimal engine: story plates (envelope polygon + heights) -> Dragonfly -> OSM -> EnergyPlus.

One Room2D per plate. Polygons are forced counter-clockwise (the flip is recorded on the plate).
Every geometric input comes from the caller; nothing is completed here.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import openstudio
from dragonfly.building import Building
from dragonfly.model import Model
from dragonfly.room2d import Room2D
from dragonfly.story import Story
from honeybee_openstudio.writer import model_to_openstudio
from ladybug.epw import EPW
from ladybug_geometry.geometry2d import Point2D, Polygon2D

TOLERANCE = 0.01
ANGLE_TOLERANCE = 1.0


@dataclass
class Plate:
    """The envelope of one story. `floor_to_floor` includes `plenum_depth` (ceiling plenum)."""

    name: str
    polygon: list[tuple[float, float]]
    floor_z: float
    floor_to_floor: float
    ground_contact: bool = False
    top_exposed: bool = False
    plenum_depth: float = 0.0
    notes: list[str] = field(default_factory=list)

    def polygon2d(self) -> Polygon2D:
        pts = [tuple(p) for p in self.polygon]
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
            self.notes.append("closing vertex dropped (first == last)")
        poly = Polygon2D([Point2D(x, y) for x, y in pts])
        if poly.is_clockwise:
            poly = poly.reverse()
            self.notes.append("polygon was clockwise; reversed to counter-clockwise")
        return poly


def to_dragonfly(plates: list[Plate], name: str = "bim2osm") -> Model:
    """Plates at the same floor elevation share one Story (named after its first plate), so the
    rooms of a floor are neighbours: their adjacency is intersected and solved together."""
    groups: dict[float, list[Plate]] = {}
    for plate in plates:
        if plate.plenum_depth < 0 or plate.plenum_depth >= plate.floor_to_floor:
            raise ValueError(f"{plate.name}: plenum_depth must be in [0, floor_to_floor)")
        groups.setdefault(round(plate.floor_z, 3), []).append(plate)
    stories = []
    for zz in sorted(groups):
        rooms = []
        for plate in groups[zz]:
            room = Room2D.from_polygon(
                plate.name, plate.polygon2d(), plate.floor_z, plate.floor_to_floor,
                is_ground_contact=plate.ground_contact, is_top_exposed=plate.top_exposed,
            )
            room.ceiling_plenum_depth = plate.plenum_depth
            rooms.append(room)
        first = groups[zz][0]
        story = Story(f"{first.name}_Story", rooms,
                      floor_to_floor_height=max(p.floor_to_floor for p in groups[zz]))
        if len(rooms) > 1:
            story.intersect_room_2d_adjacency(TOLERANCE)
            story.solve_room_2d_adjacency(TOLERANCE)
        stories.append(story)
    return Model(name, [Building(f"{name}_Building", stories)],
                 tolerance=TOLERANCE, angle_tolerance=ANGLE_TOLERANCE)


def to_openstudio(model: Model, north_axis: float = 0.0) -> openstudio.model.Model:
    """`north_axis`: deg clockwise from true north to the model +Y axis (Building North Axis)."""
    hb_model = model.to_honeybee(
        "District", use_multiplier=False, solve_ceiling_adjacencies=True, tolerance=TOLERANCE,
        north_angle=north_axis,
    )[0]
    osm = model_to_openstudio(hb_model)
    osm.getBuilding().setNorthAxis(north_axis)
    return osm


def has_ground_surfaces(osm: openstudio.model.Model) -> bool:
    return any(s.outsideBoundaryCondition() == "Ground" for s in osm.getSurfaces())


def set_ground_temperatures(osm: openstudio.model.Model, epw: Path) -> tuple[float, list[float]] | None:
    """Site:GroundTemperature:BuildingSurface from the shallowest depth in the EPW header.

    Assumption, not a measurement of the building: undisturbed soil stands in for the temperature
    under the slab. Returns (depth, values), or None when the EPW has no ground temperatures
    (EnergyPlus then uses its 18 °C default and warns).
    """
    by_depth = EPW(str(epw)).monthly_ground_temperature
    if not by_depth:
        return None
    depth = min(by_depth)
    values = [round(v, 2) for v in by_depth[depth].values]
    ground = osm.getSiteGroundTemperatureBuildingSurface()
    for month, value in enumerate(values, start=1):
        ground.setTemperatureByMonth(month, value)
    return depth, values


@dataclass
class RunResult:
    ok: bool
    completed_status: str
    severe: int | None
    warnings: int | None
    run_dir: Path
    notes: list[str] = field(default_factory=list)


def simulate(osm: openstudio.model.Model, epw: Path, run_dir: Path, timeout: int = 1800) -> RunResult:
    """Save the model, run `openstudio run -w` with the EPW, read the EnergyPlus summary line."""
    run_dir.mkdir(parents=True, exist_ok=True)
    notes = []
    if has_ground_surfaces(osm) and osm.getOptionalSiteGroundTemperatureBuildingSurface().empty():
        ground = set_ground_temperatures(osm, epw)
        notes.append(f"ground temperatures from EPW at {ground[0]} m (assumption)" if ground
                     else "EPW has no ground temperatures; EnergyPlus default 18 C (assumption)")
    osm.save(str(run_dir / "model.osm"), True)
    shutil.copy(epw, run_dir / epw.name)
    osw = run_dir / "model.osw"
    # no reporting preprocess (monthly tables and meters for fuels a model without HVAC has not), no life-cycle cost
    # objects, zones of several spaces translated as one zone (EnergyPlus Space objects make a zone of several spaces
    # "not fully enclosed"): the warnings left are the model's own (2026-11-19)
    osw.write_text(json.dumps({"seed_file": "model.osm", "weather_file": epw.name,
                               "run_options": {"skip_energyplus_preprocess": True,
                                               "ft_options": {"no_lifecyclecosts": True, "no_space_translation": True}}}))
    subprocess.run(["openstudio", "run", "-w", str(osw)],
                   check=False, capture_output=True, text=True, timeout=timeout)
    out = run_dir / "out.osw"
    status = json.loads(out.read_text()).get("completed_status", "") if out.exists() else "no out.osw"
    err = run_dir / "run" / "eplusout.err"
    severe = warnings = None
    if err.exists():
        m = re.search(r"Completed Successfully-- (\d+) Warning; (\d+) Severe", err.read_text(errors="replace"))
        if m:
            warnings, severe = int(m.group(1)), int(m.group(2))
    return RunResult(ok=status == "Success" and severe == 0, completed_status=status,
                     severe=severe, warnings=warnings, run_dir=run_dir, notes=notes)
