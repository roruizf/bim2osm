# Simplification catalogue

The agent chooses from this list in phase 2 (concept: which ones apply to this building) and applies them in
phases 3–5 (geometry: where, with measured before/after). Every applied simplification is a register item
`S<nn>@<target>` with the rule it serves, the measured change and a before/after image.

Defaults are validated on real projects. A project may change a
default in `project.json`, with its `why`.

| ID | Simplification | Serves | Default | Do not apply when |
|---|---|---|---|---|
| S01 | Zero-thickness walls: envelope on outer face, interior on axis | CH4 | always | — |
| S02 | Snap near-orthogonal angles | CH6 | ≤ 3° | The angle is a real design feature affecting orientation of a glazed facade |
| S03 | Remove envelope protrusions/recesses | CH5, CV4 | < 0.7 m, or ≤ 1.0 m deep and ≤ 3.0 m wide in a straight facade; storey area ±2 % | It carries glazing that changes facade WWR noticeably, or it shades |
| S04 | Remove interior steps | CH2, CH5 | ≤ 1.0 m **and** ≤ 3 % of the dominant wall, no room changes > 2 % | Dwellings: keep their real breaks |
| S05 | Strip rule: move a room line onto the neighbouring storey's line | CV5 | ≤ 0.10 m, ≤ 2 % per room (cumulative) | Envelope, fixed rooms, lines from explicit orders |
| S06 | Canonical coordinates | CH7 | < 5 mm | — |
| S07 | Align envelope to the storey below | CV4 | ≤ 0.5 m | Real setback that is part of the design |
| S08 | Footprint families | CV4, CV9 | overlap ≥ 0.92 | — |
| S09 | Cut cantilever noise | CV3 | ≤ 2 % of storey area | Real cantilever (then exposed floor) |
| S10 | Merge small rooms into a neighbour (closets, ducts, small storage) | CH5 | < 4 m² or < 1.2 m wide; declared by name/area | Room has distinct use the scenarios will need (e.g. server room, WC with exhaust) |
| S11 | Discretise curves with chord tolerance; same vertices on every storey | CH6, CV6 | per project | — |
| S12 | Flat roofs | CB5 | when pitch does not change volume meaningfully | Pitched roof with conditioned attic, or large volume change |
| S13 | Coarse volumes for undesigned/future areas | — | fewest volumes the source supports | — |
| S14 | Windows aggregated per room/wall instead of per module | CB3 | when module pitch < wall split | Daylighting scenarios foreseen: keep per window |
| S15 | Neighbours as extruded footprints with height from storey count | CB4 | 3.5 m/storey; include an object when its height exceeds its distance to the building and its facing width exceeds 1/3 of the building width (PNNL PRM reference manual, to verify) | Survey or 3D city model available |
| S16 | Balconies/overhangs/fins/slat screens as planar convex shading | CB4 | always as shading, never as thermal surfaces; a member screen = one panel with transmittance = open share, facing out (phases.md phase 5, shading level of detail) | A study of one screen's angle dependence, agreed first |
| S17 | Stairs as a room stack vs absorbed into corridor | CV6, CV7 | stack if enclosed; absorbed if open and small | — |
| S18 | Double height: one tall space vs per-storey with air boundary | CV7 | per-storey with air boundary when storeys are otherwise aligned | Scenario needs stratification: one tall space |
| S19 | Rectilinear outline: slanted/chamfered edges become L corners, parallel edges closer than the tolerance share one coordinate; the edge of a volume apart takes the line of the facade beside it | CH6, CV4 | merge ≤ 0.35 m, storey area ±2 %, 1 mm grid (plan in building axes) | A real diagonal facade (then keep it and discretise, S11) |
| S20 | A vertical element differs from its stack on one storey (e.g. a staircase reaching the outline on the top storey) | CV6 | automatic where the facade is ≤ 0.6 m behind it on that storey; else modeller's order (`only_here`), recorded | — |

## Recording format (registers.yaml)

```yaml
- id: S03@N01-north
  catalogue: S03
  serves: [CH5, CV4]
  targets: [R-N01-03, R-N01-04]
  measured: {area_change_pct: -0.8, removed_vertices: 6}
  evidence: 03-outlines_verticals/revisions/rev-01/img/S03-N01-north.png
  phase: 3                   # the workflow phase (1-6) that applied it
  status: open
```
