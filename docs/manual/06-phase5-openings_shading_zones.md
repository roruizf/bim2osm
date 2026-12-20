# 06 Phase 5 · Define openings, shading and zones

**Question:** which openings, shading and thermal zones does the model carry?
**Result:** rules in `project.json` (`ifc_openings`, `ifc_shading`, `space_types`, `zones`) that the compile (phase 6)
applies. Phases 5 and 6 come out of one run (`run --from 5`): the decisions are judged on the compiled model.

## What the modeller decides

| Decision | Example (BIM4LCA office, concrete) |
|---|---|
| Which IFC openings are modelled and as what | 294 windows, 6 glass doors (two door types with a glass material), 5 doors; the 4 roof hatches over the stairs and lifts left out (1.96 m², 0.1 % of the roof) |
| Below-grade walls with openings | none: no IFC opening lies on the outline below the ground floor, so the whole basement stays against the ground |
| Which elements shade the windows, and how | the slat screens of the ground floor and the Level 05 terrace as panels, each with its measured open share (transmittance 0.35–0.49); three slab overhangs (3.0, 5.7 and 7.0 m) by their top face; terrace walls and a wall rising above a lower roof as solid screens; from the terrain IFC, two site walls and one tree (a crown panel, transmittance 0.5) |
| Thermal zones by attributes (`zones.by: attributes`) | 148 zones: contiguous spaces equal in storey, space type, condition, typical loads, system and glazed orientation share a zone; each stair enclosure and lift shaft is one zone over its storeys; condition and system read from the HVAC IFC |

![Phase 5 review page: the results and the window-to-wall ratio](img/phase5/results.png)

## How shading is modelled

| Element | Rule (`ifc_shading`) | Why |
|---|---|---|
| Slab, canopy | `kind: horizontal` (top face) or `top` (any slope) | its top face casts the shadow |
| Pitched roof | `kind: top` | each roof plane with its eaves; vents are filled |
| Wall with large openings close to the windows | `kind: screen, screen_mode: solid` | the openings let the sun through in strips |
| Slats, louvres, pergola | `screen` panel or `horizontal, panel: true`, `group: true` | fine members: an even shadow, one surface with the open share |
| Tree | `kind: tree` | one crown panel facing the building |

## Commands

```bash
bim2osm run <project> --from 5     # writes the phase 5 and phase 6 packages in one run (5 to 11 min here)
bim2osm approve <project> 5 6      # after reviewing both
```

Before compiling, the run proposes the openings and shading rules from the IFC. What the IFC cannot settle (a tree's
species, neighbours from outside sources, basement walls with openings, a door type without material) becomes a question
on the review page of a new phase 5 revision, and the run stops there: pick an option (none is preselected; the recommended one is marked, and a question you leave unanswered takes it),
**Export feedback**, save `feedback.yaml` in that revision and run again.

In the office of the example the IFC settled everything (door types by their glass material, no opening below grade,
every shading candidate measured), so the run asked no question and compiled at once; its proposal says so
(`verification/proposal.md`, *Questions: none*).

## What to check

- `review.html` of the revision: façades with WWR, open questions and, with zones by attributes, one plan per storey
  with a colour per zone and the list zone → spaces below it (click a plan to see it at full width), the proposed merges
  and the zones table with the why of each (folded); `zoning.xlsx` has the space table with every attribute. The loads
  are typical of each type: the energy model checks each zone with real loads, schedules and setpoints.

![Phase 5 review page: the condition of each space and the thermal zones of each storey, with the list zone → spaces](img/phase5/zones.png)

- **Condition of each space** (`conditions.png`, first image): conditioned, indirectly conditioned, unconditioned or
  outside the envelope, every storey in one image. Compare it with the heated area and the systems before the zones.
- **Shades of the model by IFC type**: how many elements and shading surfaces, the transmittance and why each type is a
  shade.
- **Not taken from the IFC**: only the openings and shades of the IFC the model leaves out (here 11 openings and one
  wall), each with what happened and the IFC rooms on its sides (a roof hatch, a hatch in a floor between two rooms, a door between corridor and parking).
  An opening between two rooms is interior and stays out; one with a room on one side only deserves a look. The full
  list of openings stays in `openings-source.csv`.
- The model in 3D: **Open the 3D model** on that page opens the 3D viewer (`03-<p>-3d_viewer.html`) of the same compile (chapter 07). Colour by
  surface type and by space type or zone; **To check** lists the IFC openings not modelled and the shades covered in part; the
  card of a window says which IFC element it comes from. What is wrong is marked there (07).

![The 3D viewer coloured by thermal zone](img/phase5/viewer-zones.png)

- The façades sheet (`04-<p>-plans.pdf`): every window, glass door and door where the IFC has it.

![Façades drawn from the OSM, with the window-to-wall ratio](img/phase5/facades.png)

## Warning signs

- **A façade element of the IFC that no rule uses** (terrace walls, canopies, slat screens, a pitched roof): look at the
  candidate list and at the model in 3D, not only at the list.
- **Doors that are glazed** but typed as doors: the IFC does not say; check each door family.
- **A window across two storeys**: it gets one piece per storey wall; check it is complete.
- **A screen perpendicular to the façade** (a side fin): check in the OSM which way it faces.
