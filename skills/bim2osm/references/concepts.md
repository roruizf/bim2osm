# Concepts

Use these words with exactly these meanings, in files and in conversation with the modeller.

## Project-side (what the architect drew)

| Term | Meaning |
|---|---|
| **Source** | A received document (plan, section, elevation, IFC, area schedule, spec). Copied to `00-inputs/` with sha256; never modified |
| **Plan room** | A room as drawn and named by the architect. May be undefined ("future", "to be defined") |
| **Level** | A finished-floor elevation (z) in the project |
| **Area schedule** | The architect's table of areas. Second source for areas, never the geometry |

## Method-side (what we model)

| Term | Meaning |
|---|---|
| **Room** (`R-`) | The unit of the energy schema: one closed polygon on one storey, with a height. Usually 1 plan room = 1 room; may group or split plan rooms (recorded). Exists from phase 2 (as a programme line, no polygon) and gets its polygon in phases 3–4 |
| **Room programme** | Phase 2 list of rooms: ID, name, storey, candidate space type, approximate area, source, confidence |
| **Plate** | The outline of one storey in the energy schema |
| **Normalised plan** | DXF per storey faithful to the drawing: metres, verified scale, common frame, declared north |
| **Energy schema** | DXF per storey/family ready to compile: zero-thickness walls (envelope on outer face, interior on axis), clean polygons, layers `B2O_*`. The thing the human approves in phases 3–5 |
| **Footprint family** | Storeys with the same outline; their envelopes must align vertically |
| **Plan family** | Same outline **and** same room layout; solved once, repeated |
| **Room stack** | Rooms that must coincide vertically across storeys (lift, stair, shaft, repeated room) even when the storeys differ |
| **Geometry baseline** | The frozen OSM delivered by phase 6. Scenarios fork from it |
| **Generic constructions** | One generic construction per surface type (default construction set) and a ground temperature, so that the delivered OSM runs in EnergyPlus (the audit's G1 runs it with the site weather file, delivered as `06-<p>-weather.epw`). Part of the delivered OSM; real values belong to scenarios (phases.md §4) |

## OpenStudio-side (only from phase 3 on)

| Term | Meaning |
|---|---|
| **Space** | OpenStudio volume with surfaces. Default: 1 room = 1 space |
| **Space type** | Bundle of loads/schedules assigned to spaces (see `space-assignments.md`). In this method: name, standards tags and colour only; values belong to scenarios |
| **Thermal zone** | Air volume with one thermostat/HVAC. **Preliminary proposal only**; real definition belongs to each scenario |
| **Building story** | OpenStudio storey object; one per level (sub-grade: `NS1`…) |
| **Surface / subsurface** | Wall, floor, roof/ceiling / window, door, skylight |
| **Adjacency** | Pair of surfaces in two spaces with outside boundary condition `Surface`, same area, coincident reversed vertices |
| **Shading** | Site (neighbours, terrain), building (overhangs, balconies, fins), space (rare) |
| **Air boundary** | `ConstructionAirBoundary` between spaces of a single air volume (open stairs, atria) |

## Conditioning (ASHRAE 90.1 §3.2)

| Value | Meaning |
|---|---|
| `conditioned` | Heated and/or cooled by design intent (an air terminal or emitter of the HVAC design in it) |
| `indirectly conditioned` | No system of its own, inside the heated area: kept warm by its neighbours (stores, shafts) |
| `unconditioned` | No system, outside the heated area but inside the envelope (an open technical room) |
| `outside envelope` | Outside the thermal envelope (an open parking) |

bim2osm never infers ASHRAE `semiheated` (heated only, to a low capacity): the energy model sets it from the real
capacities.

## Provenance (every value shown or recorded carries one)

| Label | Meaning | Example |
|---|---|---|
| `read` | Read in a source, with its locator (file, page/view, layer) | "Interior 381.9 m²", plan N1 |
| `measured` | Computed by code from a source | Outline area 381.98 m² |
| `declared` | From the project card | Address, purpose, authorised references |
| `inferred` | Filled by the agent; always an `H-` | Basement height 4.5 m |
| `default` | Applied because a question was not answered; always a `D-` | Q-05 → A |
| `public` | From a public dataset found through the declared location | Overture footprints, OpenStreetMap street |

The table is in order of confidence, highest first (`public` sits with `measured`).

Forbidden: any value whose only origin is a file not listed in the card, a later phase, or the agent's
memory of another project.

## The record (registers)

| ID | Kind | Meaning |
|---|---|---|
| `S<nn>@<target>` | **Simplification** (applied) | Deliberate departure from a geometry that **is known**. Cites a catalogue entry and the continuity rule it serves |
| `H-` | **Hypothesis / assumption** | A value filled in because the information **is missing**. Cites the fallback used and what would confirm it |
| `D-` | **Decision** | A choice between valid options. Made by the modeller, or by default if unanswered (recorded as such) |
| `G-` | **Gap** | Missing source or information. Linked to the `H-` that covers it |
| `Q-` | **Question** | Open item for the modeller at a gate. Closed with options and a recommended default |
| `R-` | **Room** | See above |

ID formats are fixed: `R-<storey>-<nn>` with the storey code counted from the ground floor, whatever the
project calls it (`N00` ground, `N01` first above, `NS1` first below; the project's own name goes in the
`storey` column), `G-<nn>`, `H-<nn>`, `D-<nn>`,
`Q-<nn>` (two digits, numbered per project), and `S<nn>@<target>` for an applied catalogue entry `S<nn>`.
The exact fields of every file are in `templates/`; write them as given, do not invent a schema.
