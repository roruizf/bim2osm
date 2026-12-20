# bim2osm modeller manual

How to turn a building's IFC model into a frozen, EnergyPlus-clean OpenStudio geometry model with bim2osm, one
phase at a time (PDF and DWG projects are on the [roadmap](../reference/roadmap.md)). The workflow has six phases, each ending with an approval.
Each chapter says what the modeller decides, what to open, which command runs, what to look at and the warning signs.

| Chapter | Phase | Question |
|---|---|---|
| [01 Overview](01-overview.md) | — | What bim2osm does and how a project moves |
| [02 Phase 1 · Open the project](02-phase1-open_project.md) | 1 | What may the agent know before reading the drawings? |
| [03 Phase 2 · Read the building](03-phase2-read_building.md) | 2 | What will be modelled? |
| [04 Phase 3 · Fix outlines and verticals](04-phase3-outlines_verticals.md) | 3 | Outline and vertical stacks of every storey |
| [05 Phase 4 · Draw the rooms](05-phase4-rooms.md) | 4 | The polygon of every room, compound rooms with air walls |
| [06 Phase 5 · Define openings, shading and zones](06-phase5-openings_shading_zones.md) | 5 | Openings, shading and thermal zones |
| [07 Phase 6 · Compile, audit and deliver](07-phase6-model.md) | 6 | The model to deliver: audit, visual check, hand edits, model report |

## Example project and licence of the images

Every example and screenshot comes from one project: the office building of the open **BIM4LCA BIM files** (concrete
frame, building permit phase), taken through the six phases with the tool as it is documented here. The
[worked example](../guide/walkthrough.md) follows the same project with its figures and times. The source IFC and therefore the images derived from it are licensed under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/):

> BIM4LCA BIM Files © 2024 Nordic Innovation (Nordic Council of Ministers), CC BY-SA 4.0. Design: Huvila Oy (ARCH),
> Gravicon (STR), Granlund (HVAC/ELE), process led by VTT. Source:
> <https://www.nordicsustainableconstruction.com/knowledge/2024/august/bim4lca-files>. Images derived with bim2osm
> (energy-geometry simplification, dossier layout). No endorsement by the authors implied.

The images in `docs/manual/img/` are shared under the same licence (CC BY-SA 4.0). The licence of the bim2osm code is
not affected.
