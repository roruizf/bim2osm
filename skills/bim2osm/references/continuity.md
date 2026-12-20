# Spatial continuity — what an EnergyPlus-clean model needs

Every simplification exists to satisfy one of these rules with fewer surfaces. Read this before proposing
or applying any simplification. Rules map to audit checks G1–G11 where they exist.

## Why surfaces multiply

OpenStudio intersects coincident surfaces so each adjacency is a 1:1 pair. Two networks of lines meet on
every shared plane:
- **horizontally**, the walls of neighbouring rooms on a storey;
- **vertically**, the room lines of storey N (ceilings) and of storey N+1 (floors) on the slab plane.

Each line present on one side and absent on the other splits the surface on the other side. A room line
moved 8 cm between storeys creates two slivers on the slab. **Aligning line networks is the main way to
reduce surfaces and errors.**

## Horizontal rules (within a storey)

| ID | Rule | Audit |
|---|---|---|
| CH1 | **Tiling**: the rooms of a storey cover its plate exactly; no gaps, no overlaps | G2/G4 |
| CH2 | **Shared edges**: every interior edge is shared by exactly two rooms with identical endpoints (T-junctions get a vertex on both sides) | G3 |
| CH3 | **Envelope edges** belong to exactly one room and lie on the plate outline | G4 |
| CH4 | **Wall placement**: zero thickness; envelope on the outer face, interior on the axis | — |
| CH5 | **Minimum features**: no two distinct vertices of a space < 10 mm; no edge < 2 cm; surfaces < 0.5 m² or < 0.10 m wide are declared | G6/G7 |
| CH6 | **Orthogonality**: angles within 3° of the dominant grid are snapped | — |
| CH7 | **Canonical coordinates**: x/y values < 5 mm apart are unified before compiling | G6 |

## Vertical rules (between storeys)

| ID | Rule | Audit |
|---|---|---|
| CV1 | **Complete stack**: every z-interval from lowest floor to roof is assigned to a storey/volume; no gaps, no overlaps | — |
| CV2 | **Slab coincidence**: at each z, interior floors = interior ceilings, pair by pair | G5 |
| CV3 | **Exposure**: ceiling not covered above = roof (Outdoors); floor not over a room = exposed floor (Outdoors) or Ground | G4 |
| CV4 | **Envelope alignment**: facades of consecutive storeys within 0.5 m are aligned to the storey below | G7 |
| CV5 | **Line alignment**: room lines within 0.10 m of a line on the neighbouring storey move onto it if no room changes > 2 % (strip rule) | G7 |
| CV6 | **Stacks**: vertical elements (shafts, stairs, lifts, atria) have the same polygon on every storey they cross | G3/G5 |
| CV7 | **Multi-storey air volumes** (double height, atrium, open stair): either one tall space, or one space per storey joined by air boundaries. A decision `D-`, never implicit | G3 |
| CV8 | **Low ceilings / voids**: the volume above a suspended ceiling continues as a plenum or air volume up to the common upper envelope | CV1 |
| CV9 | **Heights**: one z per level per plan family; floor-to-floor consistent within a family | — |

## Boundary and element rules

| ID | Rule | Audit |
|---|---|---|
| CB1 | Ground-contact floors and below-grade walls → `Ground`; the delivered OSM carries a ground temperature (`site.ground_temperature_c`, default 18 °C) | G1 |
| CB2 | Interior subsurfaces only with a matched pair; default: no interior windows/doors. No subsurfaces on `Ground` surfaces or on air-boundary surfaces | G1 |
| CB3 | Windows lie inside their parent wall with a margin from its edges, 3 or 4 vertices each; no window crosses a split | G1 |
| CB4 | Shading surfaces that cast shadows are planar and convex | G1 |
| CB5 | Spaces closed and outward-facing; surfaces planar | G2 |
| CB6 | **Non-convex spaces** (L shapes) are allowed but listed: EnergyPlus then needs `FullExterior` solar distribution or `PixelCounting`. The report hands this to the scenarios | — |
| CB7 | **No overrides**: never set floor area, volume or ceiling height by hand; EnergyPlus warns when a set area differs > 5 % from the geometry | G1 |
| CB8 | Building shading (overhangs, fins, balconies) in its own `Building` shading group, separate from `Site` shading: an Appendix G baseline removes self-shading and projections but keeps site shading | — |
| CB9 | **No coplanar overlaps**: two surfaces in one plane (shades, subsurfaces, space surfaces; a surface and its adjacent partner excepted) never overlap. SketchUp merges coplanar faces and cannot draw both; a shade has one face (EnergyPlus mirrors it), coplanar screen panels are trimmed at their joints | G11 |
