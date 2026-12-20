"""IFC reading for the `ifc-areas` route: building storeys and area-boundary footprints (IfcSpace).

Footprints are returned in the IfcSpace's own local XY (no georeferenced offsets), together with
the placement needed to go back to world coordinates and the north axis implied by that placement.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union


@dataclass
class Storey:
    guid: str
    name: str
    elevation: float  # m, as stored in IfcBuildingStorey.Elevation (scaled to metres)


@dataclass
class AreaFootprint:
    guid: str
    name: str
    long_name: str
    polygon: Polygon  # local XY of the IfcSpace placement, metres
    placement: np.ndarray  # 4x4 local -> world
    z_min: float  # world
    z_max: float
    north_axis: float  # deg, clockwise from true north to the local +Y axis (EnergyPlus convention)


def open_ifc(path) -> ifcopenshell.file:
    return ifcopenshell.open(str(path))


def unit_scale(f: ifcopenshell.file) -> float:
    return ifcopenshell.util.unit.calculate_unit_scale(f)


def storeys(f: ifcopenshell.file) -> list[Storey]:
    scale = unit_scale(f)
    out = [Storey(s.GlobalId, s.Name or "", (s.Elevation or 0.0) * scale)
           for s in f.by_type("IfcBuildingStorey")]
    return sorted(out, key=lambda s: s.elevation)


def true_north(f: ifcopenshell.file) -> tuple[float, float]:
    """World XY direction of true north (IfcGeometricRepresentationContext.TrueNorth; default +Y)."""
    for ctx in f.by_type("IfcGeometricRepresentationContext"):
        if ctx.is_a("IfcGeometricRepresentationSubContext"):
            continue
        if ctx.TrueNorth:
            x, y = ctx.TrueNorth.DirectionRatios[:2]
            n = math.hypot(x, y)
            return x / n, y / n
    return 0.0, 1.0


def north_axis_of(placement: np.ndarray, north: tuple[float, float]) -> float:
    """Clockwise angle (deg) from true north to the placement's local +Y axis, in [0, 360)."""
    y_axis = placement[:2, 1]
    north_az = math.degrees(math.atan2(north[0], north[1]))
    y_az = math.degrees(math.atan2(y_axis[0], y_axis[1]))
    return (y_az - north_az) % 360.0


def _footprint(shape) -> tuple[Polygon, float, float]:
    verts = np.array(shape.geometry.verts).reshape(-1, 3)
    faces = np.array(shape.geometry.faces).reshape(-1, 3)
    tris = [Polygon(verts[t][:, :2]) for t in faces]
    poly = unary_union([t for t in tris if t.area > 1e-9]).buffer(0)
    return poly, float(verts[:, 2].min()), float(verts[:, 2].max())


def area_footprints(f: ifcopenshell.file) -> list[AreaFootprint]:
    """Plan footprint of every IfcSpace, in its local coordinates (projection of its body)."""
    local = ifcopenshell.geom.settings()  # object coordinates
    world = ifcopenshell.geom.settings()
    world.set("use-world-coords", True)
    north = true_north(f)
    out = []
    for sp in f.by_type("IfcSpace"):
        poly, _, _ = _footprint(ifcopenshell.geom.create_shape(local, sp))
        _, z0, z1 = _footprint(ifcopenshell.geom.create_shape(world, sp))
        placement = ifcopenshell.util.placement.get_local_placement(sp.ObjectPlacement)
        out.append(AreaFootprint(
            guid=sp.GlobalId, name=sp.Name or "", long_name=sp.LongName or "",
            polygon=poly, placement=placement, z_min=z0, z_max=z1,
            north_axis=north_axis_of(placement, north),
        ))
    return out


def wall_placements(f: ifcopenshell.file) -> np.ndarray:
    """World XY origins of every IfcWall placement (used to locate the physical building)."""
    pts = [ifcopenshell.util.placement.get_local_placement(w.ObjectPlacement)[:2, 3]
           for w in f.by_type("IfcWall")]
    return np.array(pts) if pts else np.zeros((0, 2))
