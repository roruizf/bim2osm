# 05 Phase 4 · Draw the rooms

**Question:** what is the exact polygon of every room?
**Result:** energy schema complete: every storey tiled by rooms (no gaps, no overlaps) inside the frozen outline and
around the frozen vertical stacks, ready to compile.

## What the modeller decides

| Decision | Example (BIM4LCA office, concrete) |
|---|---|
| The limits the proposal got wrong | four rooms of the basement locker suite (S1.20, S1.23, S1.25, S1.26): their edges moved onto the wall axes of the plan, 0.7 to 1.7 m² each |
| The functional areas of a room | on Level 05, the north strip of a recreation room lies under the lower roof of the sauna suite: an **air wall** separates it, so the part under the lower roof can take that height; the two parts are two spaces of one air volume |
| Vertical continuity | for example, ground-floor edges and the car park's edge moved onto the lines of Level 02, so that floors and ceilings meet without strips |

## What the editor starts from

The automatic room proposal of every storey: each room of the approved phase 2 programme seeds
a room that grows to the middle of its walls; the compound rooms of phase 2 (`programme.merge`) are **one** seed each, so functional areas with no wall
between them (a rentable area and its kitchenette) start as one room. Lines a few centimetres apart between storeys are already aligned.

![Phase 4 review page: what you decide, the three checks and the basement with every room by its number](img/phase4/review.png)

Read `04-rooms/revisions/rev-<k>/review.html` first. It is short: one plan per storey with every room by its number and
type, the few rooms worth a look (numbered circles), and three checks: all the rooms are there, no gaps, storeys aligned.
The page is to read; the limits are moved in the editor.

Phase 4 does not close while a room of phase 2 is missing, or while two of them came as one room and nobody separated them.

## Commands

```bash
bim2osm run <project> --from 4        # the page again (Close phase 3 already wrote the first one)
bim2osm board <project>               # the editor, tab 2 (open since Close phase 3, which proposed the rooms)
bim2osm board <project> --integrate   # integrate and write the phase 4 package without the page; then approve <project> 4
```

**Close phase 4** (top right of tab 2, active once every storey is approved) closes the phase: the dialog shows the rooms,
steps and approval of every storey and the accepted observations; on confirm the rooms are integrated, the phase 4 package
is written and phase 4 is approved. The page then shows the package folder and the programme check (programme rooms
without a drawn room, rooms more than 10 % off). If a step fails, everything stays as before closing. The rooms stay editable: closing again
writes a new revision.

Changes the agent makes to the modeller's session go through `bim2osm board <project> --apply steps.yaml` (each step
with its reason; refused while the editor runs; a backup and a before | after image are written). Example: a lift
line of two storeys moved 3.5 cm onto the line of the storeys above.

## Using the editor

A volume apart (here the car park attached to the ground floor) is drawn dashed beside the rooms of its storey. It is one space. Drag its free edge to the line
of the rooms when the two almost meet: up to 35 cm, without reopening phase 3.

![The rooms editor on Level_02 after integration: every room by its code (1.25 = storey 1, room 25), its area and its programme name](img/phase4/editor.png)

**One name per room.** Once `--integrate` has run, the editor, the package images and `rooms-vs-programme.csv` show each
room by its final code, the one its space gets in the model (1.07 = storey 1, room 07); a room drawn or reshaped after the
last integration shows its editor id marked "(new)" until the next one.

- **Drag an edge or a corner** of a room; Alt = the whole line; Shift = no snap.
- The plan opens with the rooms only. The wall axes show while dragging; the lines snap to the axes and to the storeys above and below,
  also when those are not shown (tick them under **See**).
- **Draw cut (L)**: from a vertex or an edge, point by point, to another edge; the room is split there.
- **cut = air wall**: with it on, the cut separates two functional areas of one air volume (a kitchen and a living room with no wall between them; here, the part of a room under a lower roof).
  It is drawn dashed blue and becomes an air wall in the model (`Construction:AirBoundary`), not a wall.
- **Jog in an edge**: two clicks on an edge between two rooms and the depth; only that stretch moves.
- **Merge**, **Delete** (the area stays unassigned), **Make it a room**, **Patio**.
- **Copy from the overlaid storey / Align with the overlaid one / Close strips**: keep repeated storeys identical.
- **Undo / redo** (Ctrl+Z / Ctrl+Y): one step per press; a step made before its storey was approved asks first, and an
  undo that changes an approved storey takes its approval away.
- **Review** lists what the audit would flag (strips, near lines, unassigned area, misaligned stacks) and the strips that
  the integration will close by itself, with the rooms that change; **Approve
  storey** closes and locks the storey (**Reopen storey** opens it). What was accepted with "Approve anyway" is not asked
  again when the storey is reopened and approved unchanged; a storey that changed after its review is not approved.

## 3D preview (third tab)

![The 3D preview of the whole building: coloured by boundary, the model check on the right (0 to fix, 16 that could be better)](img/phase4/preview-3d.png)

Only to look: every room as the volume it would be in the model, the walls and the pieces of floor and ceiling that would
result, coloured by boundary, storey, room type or vertical stack. Explode the storeys, cut, or show one storey; click a room
for its area, height and type, and **Show in plan** to go where it is edited. Openings, shading and site come later (phase 5).

The right column is the **model check**: *To fix* (the audit would fail: unassigned area, overlapping rooms, vertices under
10 mm, a missing adjacency, an edge not quite straight) and *Could be better* (legal, but a good model avoids it: strips of
floor where two storeys do not line up, small walls and jogs, narrow rooms). One line of the list is one cause, with all its
pieces; everything in the list is marked in the model (red and amber; there is a switch). Click one, or use **N** and **P**: the
model shows it, says why it matters and, when a change was tried on a copy and worked, which line to move where. **Show in
plan** takes you there, with the lines of both storeys. What you accepted with "Approve anyway" is folded after them, and *For
information* closes the list: floors cut into many pieces by the rooms of two storeys; nothing to do, they are not counted. Not
everything can be avoided: an entry that needs another outline or another vertical says so (phase 3). The list informs; nothing
in it stops you from approving.

## What to check in the package

`04-rooms/revisions/rev-<k>/`: one image per storey (automatic proposal | approved, rooms by their code) and
`rooms-vs-programme.csv` (net area of every room against the phase 2 programme). Close phase 4 (or the command) also says the
rooms that changed more than 10 %; the command prints every air wall pair it wrote (`air_boundaries.walls_between`).

![Phase 4 package, basement: the automatic proposal and the approved rooms, with the four rooms that changed and their areas](img/phase4/package-ns1.png)

## Warning signs

- **A room more than 10 % away from the programme**: explain it (a corridor split off, a small room that absorbed a
  riser) or fix it. On storeys with the same plan, a difference that appears on one storey only usually comes from the
  plan walls used to measure the net area, not from the polygon; compare the polygons (they must be identical).
- **An air wall that does not lie on the edge between the two areas** (drawn off the line): the integration finds no
  pair and the area stays a single space.
- **Air walls or room edges that differ by millimetres between storeys**: small floor and ceiling surfaces in the
  model. The compile unifies coordinates closer than 5 mm, but align them in the editor when you see them.
- **Unassigned area or strips** left in "Review": approve only what is intentional.

## What phase 4 enables

The compile (phase 6) turns every room into a space, the air walls into air boundaries, and adds openings, shading,
space types and zones (phase 5).
