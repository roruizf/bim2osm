# 03 Phase 2 · Read the building

**Question:** what will be modelled?
**Result:** the normalised plan of every storey (storeys, base floor, north, heights) and the room programme:
every room of every storey with its type, its net and useful area, the unit it belongs to (when the IFC has units), and every
source object that is *not* a room with its reason. Still no model geometry.

## What the modeller decides

| Decision | Example (BIM4LCA office, concrete) | Where it ends up |
|---|---|---|
| Which storeys are floors and which one is the ground floor | the IFC storeys carry absolute levels ("Sea Level" at 0, the basement at +51.70 m): the ground floor is declared, `Level_01`, so z 0 of the model is +55.50 and the basement goes under grade; *Sea Level*, *Foundation* and the car park's split level are not storeys | `project.json → ifcplan.ground_storey`, `ifcplan.levels` |
| Height of the top storey | 5.97 m on Level 05: from the floor to the top of the roof slab over it (the exterior face of the envelope), not the height of the storey below | `ifcplan.top_height: "roof_slab"` |
| Which source objects are not rooms | 73 `IfcSpace`: 42 turning circles for the accessibility check, 30 floor-area measurements of the architect, 1 model volume | `ifcplan.room_exclude` + `programme.exclude_reasons`, `programme.area_objects` |
| Room types and their definitions | 23 types: open office, enclosed office, meeting room, auditorium, restaurant, kitchen, gym, sauna, stair, lift, toilet, storage, technical, … | `programme.types`, `programme.definitions` |
| Rooms the source draws on one storey only | the two lifts have a space only in the basement: they are copied to Level 01–05 (`D-08`) | `programme.derived` |
| Inside or outside the thermal envelope | the car park (481 m² of room floor; its outline in phase 3 is 499 m²) is outside | `programme.types → envelope` |
| Which system each room has | heated 4,014 m², cooled 139 m², only ventilated 1,808 m², not stated 472 m²; a ventilated room is not necessarily heated | `programme.systems` |

The program absorbs shafts, chases and electrical risers under 4 m² into the largest room beside them: the model is for
energy, and their area stays in the storey. They are drawn in the colour of that room. What stays white on the plan is
walls and small voids: phases 3 and 4 close them, so the model has no gaps. Larger shafts, stairs and lifts stay. Room types are the future space types:
rooms with the same hours, people, lights and equipment share one.

## The building first

Phase 1 already described the building (its review page, first step). The first step of this page, **Start · results**,
says in one line what was read (here: 6 storeys, 203 rooms, 6,914 m² of room floor), what you decide, the reading in
short and where to look.

When the IFC carries more than names (a use code per space, zone objects for the units of a building),
`programme.occupancy_codes` and `programme.apartments` bring them into the programme.

## Compound rooms

A compound room is a room enclosed by walls that holds several functions with no wall between them (a rentable area and
its kitchenette; a living room, kitchen and hall). The IFC may model one `IfcSpace` per function.

- In phase 2 they are **one room** that keeps all its labels (`programme.merge`: IfcSpaces closer than 3 cm, i.e. with no
  wall between them, are grouped; stairs and lifts never are).
- In phase 4 the modeller draws the functional areas inside it in the rooms editor.
- In the OSM the areas are separate spaces separated by **air walls** (`Construction:AirBoundary`): one air volume,
  several spaces.

The same grouping seeds the phase 4 room proposal, so it is decided once. The office of the example has no compound
room: every room is closed by walls.

## What to open

| File | What it is |
|---|---|
| `02-read_building/revisions/rev-<k>/review.html` | **the review page**: open it in a browser |
| `…/revisions/rev-<k>/programme.xlsx` | the programme as a table (sheets programme, storeys, room types, excluded) |
| `…/revisions/rev-<k>/<level>-rooms.png` | the rooms over the plan, one image per storey (for the archive) |
| `02-read_building/review.md` | what was measured, the open questions, how to answer |

## Commands

```bash
bim2osm run <project> --from 2     # ifcplan -> normalize -> programme; stops for the approval
bim2osm programme <project>          # only the programme (after changing project.json); next revision
bim2osm approve <project> 2        # after the modeller's ok (--with-corrections if any)
```

The agent writes the judgement in `project.json → programme` and the notes and registers in
`99-work/agent/programme-notes.yaml`; the building context in `99-work/agent/context.yaml`. Never a per-project script.

## Reading the review page

**Start · results.** What you decide, the reading in short (storeys, rooms, what is outside the envelope, the area by
system, the small ducts absorbed, what is left out) and **Where to look**: each check in green, or in amber when it asks
for a look (here, five toilets under 2 m²). Below, the storeys with their elevation, height, rooms and the ratio of room
floor to the outline; then how the storeys were read (levels, base floor, north, heights, each with its source: check
it before anything else) and the spaces left out, grouped by reason.

![Start · results](img/phase2/start-results.png)

**1 Rooms.** One plan per storey (a tab each): rooms filled by type with their name, type and area inside, unit outlines
when the programme has units, north and a 10 m scale. Rooms with a red dashed border and "!" are the ones to check; a click opens the card (type,
areas, the IFC space or spaces, the use code). On the right, every room has *approve / change / reject* and a comment.
*Room fill* changes the opacity of the rooms over the drawing; at 0 only outlines and labels stay, to compare each room
with the plan.

The card also records decisions for the agent. Nothing is drawn or computed on the page; **Your decisions** lists them
and removes any of them.

| On the plan | What to do | When |
|---|---|---|
| Change type | click a room (Ctrl or Shift click, or the checkboxes of the list, for several), *Change type*, an existing type or a new one with its definition | the room is there, its type is not the right one |
| Same volume | select the rooms, *Same volume* | one air volume, no wall between them (compound room). Rooms separated by walls are not merged here: it is recorded and carried to phase 4 |
| Not a room | *Not a room* and the reason | a chase, a niche, a helper object |
| It is a room | switch on *Discarded (n): not rooms* (the IFC spaces left out; outlines on the plan, list by reason), select the space, type and optional name | the exclusion was wrong |
| A room is missing here | press the button and click on the plan; type and note; drag the marker to move it | the drawing shows a room that no IfcSpace has |

![Level_02 with a room selected: its card has the type, areas, IFC space, envelope, system and the ducts it absorbed](img/phase2/rooms.png)

Floor inside the outline that no IfcSpace covers is hatched ("no IFC space"): usually a corridor the model did not
draw. It is listed with the assumptions and drawn as a room in phase 4. Floor left white is walls and small voids.

**2 Room types.** The catalogue as a whole: one definition per type, rooms, area and share; *your call* to rename,
redefine or merge types.

![Room types](img/phase2/room-types.png)

**4 Assumptions** (and **3 Questions** when there are open questions). Every gap (`G-`), assumption (`H-`, with the
phase where it is retaken), decision (`D-`) and item carried to a later phase, with evidence images when available; *your call* on each.

![Assumptions, decisions and carried items](img/phase2/assumptions.png)

**5 Send.** A summary of the answers, the list of decisions (each with *remove*) and **Export feedback**: a `feedback.yaml` keyed by IDs (save it in
`revisions/rev-<k>/` or paste it in the chat). Anything not touched counts as approved.

![Send](img/phase2/send.png)

## Warning signs

- **The ground floor is the basement** (z 0 at the lowest storey): the storeys carry absolute levels; declare
  `ifcplan.ground_storey`.
- **A top storey with the height of the one below**: check the roof slabs (`top_height: "roof_slab"`).
- **Every IfcSpace counted as a room**: area objects, unit zones and turning circles inflate the programme;
  "net / outline" far above 85 % or areas larger than the storey are the symptom.
- **Several rooms where there is one volume** (kitchen, living room and hall as three rooms): use `programme.merge`.
- **A stair space that includes a corridor, a corridor with no space, a lift only on one storey**: the source model
  is incomplete. Record it (`G-`, carried to phase 3 / phase 4); the editors fix the limits.
- **A use read only from a name** ("BUSINESS SPACE", "GYM"): look for a second source (use codes, the area schedule,
  the project description) before trusting it.
- **No context**: if the modeller cannot tell which rooms form a unit (an apartment, a tenancy), the package is not ready.

## What phase 2 enables

Phase 3 draws the envelope and the vertical stacks (stairs, lifts) on the normalised plan; phase 4 draws every room of the
programme, including the functional areas of compound rooms and the limits the source got wrong.
