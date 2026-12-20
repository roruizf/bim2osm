# Worked example: an office building from IFC to OSM

This page follows one real building through the six phases: what went in, what each phase showed, what the modeller
decided and how long the machine took. The building is the office building (concrete frame, building permit stage) of
the open **BIM4LCA BIM files**: a basement, a public ground floor with a restaurant and an auditorium, three office
floors, a smaller top storey with the ventilation plant and a sauna, and a car park attached at one end. The same
project is the example of every chapter of the [Modeller manual](../manual/README.md).

> [!NOTE]
> Source: BIM4LCA BIM Files © 2024 Nordic Innovation (Nordic Council of Ministers), CC BY-SA 4.0. Design: Huvila
> Oy (ARCH), Gravicon (STR), Granlund (HVAC/ELE), process led by VTT.
> <https://www.nordicsustainableconstruction.com/knowledge/2024/august/bim4lca-files>. The images on this page are
> derived from it with bim2osm and shared under the same licence. No endorsement by the authors implied.

## The result first

| Item | Value |
|---|---|
| Storeys | 6 (`NS1` basement, `N00`–`N04`), and the car park as a volume apart on `N00` |
| Rooms read from the IFC | 203 rooms in 23 room types, read from the 308 `IfcSpace` of the IFC: 73 are not rooms (turning circles, area measurements, a model volume) and 41 small ducts join the room beside them |
| Spaces and surfaces | 204 spaces, 1,929 surfaces, 2 air-wall surfaces (one air wall); 7,689 m² gross floor area (the IFC's own figure: 7,705 m²) |
| Thermal zones | 148, by attributes (storey, use, condition, system, glazed orientation); each stair and lift is one zone over its storeys |
| Openings | 294 windows, 6 glass doors, 5 doors; 4 roof hatches left out by the modeller (0.1 % of the roof) |
| Shading | 245 surfaces: the slat screens as panels with their open share, slab overhangs, terrace and site walls |
| Audit | **approved**: G1–G11 pass; 2 small surfaces, 4 roof hatches and 1 shade declared by the modeller, each with its reason |
| EnergyPlus | 0 severe, 0 fatal, 0 geometry warnings |
| Window-to-wall ratio | E 0.37 · N 0.30 · S 0.41 · W 0.27 (0.35 overall) |
| Calendar | 2026-12-14 to 2026-12-20, 25 revisions over the six phases |

| Phase | Revisions | Machine time per run (measured) | Where the modeller worked |
|---|---:|---|---|
| 1 Open the project | 4 | 1–2 s (review page and summary) | review page |
| 2 Read the building | 8 | about 3.5 min (IFC sections 3.1 min, plan, programme) | review page |
| 3 Outlines and verticals | 2 | 53 s for the proposal; Close phase 3 3.6 min | outline editor: 2 steps, 5.5 min of editing |
| 4 Rooms | 4 | Close phase 4 2.5–3.3 min | rooms editor: 17 steps in 3 sessions, 20.5 min of editing |
| 5 and 6 Openings, shading, zones; compile, audit, deliver | 3 and 4 | 4.8–11.1 min for one run of both | review pages, 3D viewer, SketchUp |

*Measured from the project's own timing log (`98-log/timing.jsonl`): wall clock of each command, and the active editing
time the editor records. The time the modeller spent reading the review pages is not logged. The six phases were
refined on this very building, so its revision counts include rounds that improved the tool, and the few editor
steps of phases 3 and 4 reflect rules tuned on it: a building the tool has not seen will need more corrections by
hand.*

## Phase 1 · Open the project: what may the agent know?

```bash
bim2osm ingest vtt-office-helsinki-pkg \
    ARK_NordicLCA_Office_Concrete_BuildingPermit_Revit.ifc \
    ARK_NordicLCA_Office_Terrain_Concrete_BuildingPermit_Revit.ifc \
    HVAC_NordicLCA_Office_Concrete_BuildingPermit.ifc \
    FIN_US_Helsinki-Vantaa.AP.029740_TMYx.2011-2025.epw \
    --reference ARC/ FAC/ HVAC/ STR/ brief/ …        # drawings and documents, never read as geometry
bim2osm run vtt-office-helsinki-pkg --from 1
```

`ingest` copies and hashes the files into `00-inputs/` and measures them: three IFCs (architecture, terrain, HVAC),
the drawings and documents of the package, and the weather file. The agent drafts the **project card** (source, location,
climate, purpose, extent of the model) and describes the building from the documents received. The review page shows the
building first, then the five points to confirm.

![Review page of phase 1, first step: the building, its key figures and its main façade.](../manual/img/phase1/review-building.png)

The modeller chose the architect's Revit IFC as the source, declared that *Sea Level* and *Foundation* are reference
levels and *Level_02a_Parking* the car park's split level, and reopened the phase once to switch the thermal zones on.
Four revisions; approved on 2026-12-15.

## Phase 2 · Read the building: what will be modelled?

```bash
bim2osm run vtt-office-helsinki-pkg --from 2
```

The IFC is cut into one section per storey and every `IfcSpace` becomes a line of the **room programme**: name, type,
storey, area, what it merges with, what is left out and why. The page shows each storey with clickable rooms, the room
types and every assumption with the phase where it is settled.

![Phase 2 review page, Level_02: rooms over the IFC section, coloured by type, each with approve / change / reject.](../manual/img/phase2/rooms.png)

The ground storey is declared (`Level_01`, so the basement goes below grade), the top height is taken to the roof slab,
shafts under 4 m² join the room beside them, and the car park stays outside the thermal envelope. Approved at rev-08.

## Phase 3 · Fix outlines and verticals

```bash
bim2osm run vtt-office-helsinki-pkg --from 3
bim2osm board vtt-office-helsinki-pkg
```

The review page proposes two outline shapes (the basement to Level 04 share one; Level 05 is smaller), the car park as a
volume apart 3.40 m high, and five stacks (two lifts, three stairs). The **outline editor** opens with that proposal:
the modeller made two edits (a stair edge on its wall axis, the car park edge on the line of the storey above),
approved every storey and pressed **Close phase 3**.

![Outline editor on Level_02 after Close phase 3: the outline, two stairs and two lifts, the strip that says the tab is only to look.](../manual/img/phase3/editor.png)

## Phase 4 · Draw the rooms

The same editor, tab 2. Rooms grow from the phase 2 programme to the middle of their walls; the modeller moved a few
edges of the basement and the ground floor (onto the wall axes of the plan or the lines of the storey above) and drew
one air wall on Level 05 (the sauna suite under a lower roof). **Close phase 4** integrated the rooms and wrote the
package.

![Rooms editor on Level_02: every room by its final code (1.25 = storey 1, room 25), its area and its programme name.](../manual/img/phase4/editor.png)

## Phases 5 and 6: openings, shading, zones, and the model

```bash
bim2osm run vtt-office-helsinki-pkg --from 5      # compile, audit, sheets, report, delivery
```

One command proposes the openings and shading rules from the IFC, compiles the model, audits it, draws the sheets and
delivers the package; both approvals open together. In this building the IFC settled everything, so the run asked no
question. The modeller decided the slat screens (panels with their measured open share), the site walls and the tree of
the terrain IFC, and the zones by attributes.

![Phase 5 in the 3D viewer, coloured by thermal zone.](../manual/img/phase5/viewer-zones.png)

Phase 6 is the model itself: the audit at the top of its review page, the 3D viewer, the sheets and the report.

![Phase 6 review page: the geometry audit, every check with its verdict.](../manual/img/phase6/review-audit.png)

The modeller then opened the OSM in SketchUp and fixed the shades by hand: 24 slat panels reshaped, 71 removed (the tree
among them), 23 turned. `bim2osm handedits` measured the difference against the compiled model and replays it after every
later compile, so the edits stay in the model and on record. Phase 5 was approved at rev-03 and phase 6 at rev-04.

![The 3D viewer: an exterior wall selected, with its space, zone, openings and the IFC wall it comes from.](../manual/img/phase6/viewer.png)

## The project folder at the end

```text
vtt-office-helsinki-pkg/
  README.md                     state of every phase, what is missing, how to resume
  00-inputs/                    ifc/ (architecture, terrain, HVAC), reference/, weather/ (each with sha256sums.txt); inventory.md
  01-open_project/              project_summary.pdf, review.html, revisions/rev-01 … rev-04
  02-read_building/             programme.csv/.xlsx, room-types.csv, <storey>-rooms.png, revisions/rev-01 … rev-08
  03-outlines_verticals/        <storey>-outline.png, outlines.csv, revisions/rev-01 rev-02
  04-rooms/                     <storey>-rooms.png, rooms-vs-programme.csv, revisions/rev-01 … rev-04
  05-openings_shading_zones/    facades.png, site.png, conditions.png, <storey>-zones.png, zones.csv, zoning.xlsx, revisions/rev-01 … rev-03
  06-model/                     01-vtt-office-helsinki-pkg.osm … 07-vtt-office-helsinki-pkg-model_report.pdf, revisions/rev-01 … rev-04
  98-log/                       state.yaml (approvals, hashes), timing.jsonl, editor-feedback/
  99-work/                      for the code and the agent: project.json, 02-plans/, 03-schema/, 05-compile/, …
```

Each part is described in [Project folder](project-folder.md). Each phase, from the modeller's side, is in
the [Modeller manual](../manual/README.md).
