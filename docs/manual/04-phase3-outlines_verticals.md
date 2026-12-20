# 04 Phase 3 · Fix outlines and verticals

**Question:** what is the exact outline of every storey, and where are the vertical elements (stairs, lifts, shafts)?
**Result:** the outline of every storey and the vertical stacks, frozen. Rooms are drawn inside this frame in phase 4;
it does not move afterwards.

## What the modeller decides

| Decision | Example (BIM4LCA office, concrete) |
|---|---|
| The outline of each storey (exterior face of the envelope) | 1,292 m² from the basement to Level 04, 730 m² on Level 05; every storey within 1.0 % of the plan |
| Which storeys share an outline | the basement and Level 01 to Level 04: one outline shape (the car park beside Level 01 is a volume apart) |
| The vertical stacks and their exact shape | two lifts (5.85 m²) from the basement to Level 05, Stair 1 from the basement to Level 01, Stairs 2 and 3 from the basement to Level 05 |
| Where a stack changes shape, and why | Stair 1 is 26.5 m² on Level 01 (22.1 m² below), as the plan draws it; Stairs 2 and 3 reach the façade on Level 05 (34.3 m² instead of 30.1 m²) so that no strip is left between them |
| Volumes apart | the car park: 499 m² of outline, 3.40 m high, outside the thermal envelope |
| What the model draws differently from the plan | a 2.35 × 0.81 m recess of the Level 05 façade is closed (1.92 m²); the two emergency-exit tunnels of the shelter are left out |

## Read first: review.html

`run --from 3` writes `03-outlines_verticals/revisions/rev-<k>/review.html`: what you decide, the building cut lengthwise
(storeys, volumes apart, stairs and lifts), one plan per outline shape, and every simplification with its measure. The editor
opens with that same geometry. Differences under 15 cm are aligned by the program and not listed. When the IFC marks a volume apart (an object outside
the room list of about its size, such as a garage volume), the page says whether the volume apart has its footprint.

![The building cut lengthwise on the review page: storeys, the car park as a volume apart, and the stairs and lifts that go through](img/phase3/review-section.png)

The second step, **Simplifications**, lists what the model draws differently from the plan, each with why and room for
your call.

![Simplifications of phase 3](img/phase3/simplifications.png)

The page is to read; **outlines and stairs are moved in the editor** (`bim2osm board <project>`), as many times as needed until
phase 3 is closed. In a new project the proposal is only a start: it knows the general rules, not this building, so expect to
correct it there. Wall axes show while you drag (tick the box to see them always) and the lengths of a vertical when it is selected.

Phase 3 does not close while a loose piece under 1 m² is left, a vertical skips a storey between its first and its last, or a
volume apart has no height; the dialog names each one.

## What the editor starts from

- The outline of the energy schema (computed from the normalised plan of phase 2, simplified by the catalogue rules).
- The **vertical elements of the approved phase 2 programme**: every room read from a stair or lift space, derived ones
  included (a lift the source has on one storey only is already a stack on every storey), cleaned to rectangles where
  they are close to one and rounded to 1 mm.
- Rooms are not shown: they are phase 4.

## Commands

```bash
bim2osm run <project> --from 3                       # the proposal and its review.html
bim2osm board <project>                                # the editor on http://localhost:8765/, tab 1
```

When every storey is approved, **Close phase 3** (top right) shows the areas and verticals of every storey and the
observations accepted, and on confirm freezes them, writes the package, approves phase 3 and proposes the rooms; the page
then opens tab 2 (phase 4). If a step fails, everything stays as before closing. **Back to phase 3** opens it again: it says
which rooms steps may be lost and asks which storeys to open for editing (a strip on top of the plan always says when
a storey or the tab is locked, with the button that unlocks it); only the storeys whose outline or verticals change get a new room proposal.
Closing again says first which storeys changed and how many room steps are set aside; when that is every storey, or more than
half of the steps, tick "I know N room steps will be set aside" to confirm. The steps are kept in files that the page names:
ask the agent to apply them again.

**Undo** (Ctrl+Z, ↶) takes back one step per press, also when the key is held down. A step made before its storey was
approved asks first, each one: "Undo approved work?" names the step and the storey; Enter or Esc leaves everything as it is.
An undo that changes an approved storey takes its approval away (the dialog says so): approve it again.

The third tab, **3D preview**, shows the volumes of the storeys and the vertical stacks as they are drawn now, only to check
them; changes are made in tab 1. Its **model check** (right column) already points out here jogs of the outline and
verticals that do not line up: the cheapest moment to change them (see chapter 05). Close phase 3 repeats its counts, if it was
opened; it informs, it does not block.

If a page of the editor fails, a red box says what failed. "Restart the editor: the code changed" means what it says: stop it
(Ctrl+C in its terminal, or ask the agent), start it again and load the page; every step is already recorded.

The steps can also be run one by one, as before: `board --stage outline`, `board --stage outline --freeze-outlines`
(after every storey is approved) and `approve <project> 3`.

The agent tests any change of the editor on a throwaway copy first (`--sandbox`), never on the modeller's session.

## Using the editor

(The page is in English by default, in Spanish with `project.json → "ui_language": "es"`.)

![The outline and vertical editor on Level_02, after Close phase 3: the strip says the tab is only to look and offers Back to phase 3](img/phase3/editor.png)

- **Edit outline** unlocks the outline (purple): drag an edge or a corner; it snaps to the wall axes of the plan, to
  the storey above/below and to the outline (Shift = no snap).
- **Edit verticals**: drag an edge or a corner of a stair or lift; the change goes to the whole stack unless
  **only this storey** is on.
- **Free edits**: drag any vertex, drag a slanted edge, **double click** on an edge adds a vertex, **Del** on a vertex
  deletes it. **↗ free move** off (the default) keeps moves horizontal or vertical (a slanted edge moves only
  perpendicular to itself); on, any direction.
- **Add vertical / Remove vertical**: a rectangle on the storeys you choose, or remove one with its stack.
- **Split lift from stair**: select the stair that holds both, draw the lift inside it or copy it from a storey that
  has it, tick the storeys. **Storeys of this vertical**: tick the storeys a stack serves; the same polygon on each.
- **Copy outline from below / Align outline with below**: storeys with the same footprint. **Jog in an edge**: two
  clicks on the outline and the depth; only that stretch moves.
- A volume apart has its own tab beside the storeys (here `N00-PARKING`), with its own outline and approval.
- **Dimensions** and **Measure (M)**: lengths and distances in metres.
- **Review** lists what the audit would flag (slanted edges, vertices closer than 10 mm, slivers, and lines closer than
  10 mm to those of another storey); **Approve storey** closes the storey and locks it ("N01 is approved: it is locked";
  **Reopen storey** opens it again). An approval is refused if the storey changed after its review (the page shows the
  review again), and an edit that would change another approved storey (a stack shared with it) is refused.

## What to check in the package

`03-outlines_verticals/revisions/rev-<k>/`: one image per storey with the source plan, the frozen outline (red) and the
frozen vertical elements (orange), and `outlines.csv` (height, area of the normalised plan and of the outline, change, vertices,
whether it was edited in the editor, and the verticals with their area).

![Phase 3 package: Level_02, the outline in red and the two stairs and lifts in orange](img/phase3/package-n01.png)

## Warning signs

- **A vertical element that differs between storeys** of the same stack (area or position): the stack will not line up
  and the audit finds small surfaces. The verticals line of `outlines.csv` must repeat.
- **A stair that includes a corridor** or **a lift on one storey only**: the source; fix it here.
- **Slanted edges left by mistake** (free move on): Review lists them.
- **Outline area far from the normalised plan** (more than 2 %): a jog or a balcony was taken in or out.
- **The package image still shows the old shape**: the schema was not rebuilt after the freeze (**Close phase 3**
  and `--freeze-outlines` do it).
- Boundary conditions (a basement against the ground or partly exposed) are not decided here: they are decided with the
  openings and the site in phase 5.

## What phase 3 enables

Phase 4 tiles rooms inside an outline and around vertical stacks that no longer move.
