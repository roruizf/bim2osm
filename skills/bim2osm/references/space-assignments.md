# What hangs on a space — and why the room → space decision matters

The geometry baseline must carry the **granularity** later scenarios need. Values are not set here; the
partition is. A scenario can merge spaces later (zoning); splitting a space later means editing geometry,
which breaks the baseline. Hence the default **1 room = 1 space**.

## OpenStudio objects and where they attach

| Object | Attaches to | Project equivalent (detailed design) |
|---|---|---|
| People | Space type or space | Occupancy per room |
| Lights, Luminaire | Space type or space | Lighting design per room |
| Electric / gas / hot water / steam / other equipment | Space type or space | Equipment schedules per room |
| Internal mass | Space type or space | Furniture/partitions |
| Infiltration (design flow rate, ELA) | Space type or space | Envelope airtightness by zone |
| Design specification outdoor air | Space type or space | Ventilation rates per room |
| Default schedule / construction set | Space type, space, story, building | — |
| WaterUseEquipment (domestic hot water) | Optional space (not via space type) | DHW fixtures per room |
| Daylighting control, illuminance map, glare sensor | Space (control referenced by its zone) | Lighting controls per room |
| Interior partition surfaces | Space | Light shelves, internal mass geometry |
| Thermal zone | Groups spaces; carries HVAC, thermostat, sizing, multiplier, zone mixing | HVAC zoning |

Since OpenStudio 3.5, the translator can write spaces as EnergyPlus `Space` objects inside a zone, so
per-space loads survive when several spaces share a zone. **Check on the installed version (3.11) before
relying on it.**

## Room → space and zones are different decisions

| | Room → space (block of phase 2) | Thermal zones (block of phase 5) |
|---|---|---|
| What | Split or group rooms into OpenStudio spaces | Group spaces into zones |
| Geometry | **Changes** (cuts or joins polygons) | **Unchanged** |
| Decided | Phase 2 (rule per room type, `room-to-space.csv`) | Phase 5 (table space → type → zone) |
| Drawn / applied | Phase 4 rooms proposal + editor | Compile (phase 5), no editing |
| Default | Off: 1 room = 1 space | One zone per space, or use + storey + orientation |
| When | Appendix G core/perimeter (4.5 m), HVAC zoning, tenancy, daylight | Whenever the zones block of phase 5 is on |

## Proposal content (phase 2 block, phases 4 and 5)

1. **Room → space**: 1:1 by default. Every merge or split is a `D-` with why (e.g. S10 small rooms).
2. **Space types**: names from the project's use categories, standards tags if a standard is foreseen
   (ASHRAE 90.1 / BREEAM / LEED), a colour each. No load values.
3. **Space heights**: floor-to-floor, floor-to-ceiling, plenum (CV8); `part_of_total_floor_area = false`
   for plenums and voids.
4. **Gross vs net**: model areas are gross (axis/outer face); net areas from the schedule are reconciled
   as a budget, never forced.
5. **Thermal zones by attributes** (`zones.by: "attributes"`): contiguous spaces of one storey equal in type, unit, operating
   area, condition, system, load and orientation share a zone; the forced joins, the proposals (`zones.merge`,
   `zones.keep_apart`) and the names are in `phases.md` (phase 5). Typical values, to verify by the energy model.
6. **Conditioning category per space**: conditioned, indirectly conditioned, unconditioned or outside envelope (`concepts.md`),
   set in phase 5 from the envelope and the HVAC design of each room (`zones.hvac`), or phase 2's system column.
7. **Without the attributes** (no `zones.by`), the proposal follows Appendix G G3.1-8: perimeter ≤ 4.6 m from
   exterior walls, one perimeter group per orientation (< 45° may combine), spaces with ground or roof exposure kept
   apart from those without.
8. **No multipliers in the baseline.** Identical storeys may use multipliers in a scenario; the baseline
   keeps every storey explicit so scenarios can diverge.
