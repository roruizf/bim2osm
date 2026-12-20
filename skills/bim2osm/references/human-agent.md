# Human ↔ agent interface

The human and the agent read the same project differently. The method only works if the edge between them
is explicit.

| | Human (modeller) | Agent |
|---|---|---|
| Reads well | Images, spatial intent, design logic, what "looks wrong" | Files, coordinates, tables, consistency across hundreds of items |
| Reads badly | JSON, long tables, coordinates | Exact geometry from images, design intent, what matters to a client |
| Does | Decides, corrects, approves | Proposes, executes, measures, records |
| Never asked to | Read coordinates or JSON; check counts | Approve, decide design intent, place geometry from vision alone |

## Rules

1. **Stable IDs everywhere.** Every room, simplification, hypothesis, decision, gap and question shown to
   the human carries its ID on the image and in the table. The human points with an ID (or a click that
   yields an ID), never with "the room on the north side".
2. **Visual first, table second, text third.** Each board section opens with the image that supports the
   decision, then the table, then the explanation.
3. **Each deliverable states the decision it enables** in its first line.
4. **Questions are closed**: options, consequences, a recommended default. At most ~7 per gate, ordered by
   impact. Unanswered → default applied, recorded as `D-` "default accepted".
5. **Echo-back before executing.** The agent restates each feedback item as an action
   (`R-N01-07: merge into R-N01-06 → S10`) and executes only after the modeller confirms or, for
   unambiguous items, states it and proceeds.
6. **Revisions show their diff**: what changed since `rev-<k-1>` and which feedback ID caused it.
7. **Vision is a hypothesis.** Any geometric claim the agent makes from an image is confirmed with a code
   overlay (polygon over plan, measured distance) before it enters a register.

## Feedback channel

The contract is a file, so it works in Claude Code, Codex and OpenCode alike:
`<phase folder>/revisions/rev-<k>/feedback.yaml` of the project (phases.md §8; e.g.
`02-read_building/revisions/rev-02/feedback.yaml`).

```yaml
phase: 2                    # the workflow phase (1-6)
revision: rev-01
approve_rest: true          # items not listed are approved
items:
  - id: R-N01-07
    action: change           # approve | change | reject | question
    text: "It is a storeroom, not an office; merge with R-N01-06"
  - id: Q-03
    action: answer
    choice: B
```

On a review page no option of a question is preselected (the recommended one is only marked): the export writes
`action: answer` / `choice` only for a question the modeller chose an option for; a comment typed on an untouched
question is `action: comment` with its `text`; an untouched question writes nothing, and the summary step names it
("Not answered: Q-02 (the recommended option applies)"). With `approve_rest: true` it takes the recommended option.

The review page of phase 2 (`review.html`) also records decisions on rooms, after the items above and only when the
modeller uses them. The keys are stable and the same in every page language; a room may have a plain item
(`change`, `reject`, `comment`) and a decision. What the agent does with each: phases.md, "Phase 2 feedback".

```yaml
  - id: R-N01-07             # room of the programme
    action: change_type
    type: "Storage"          # an existing room type, or a new one:
    definition: "..."        # only with a new type (optional)
  - action: same_volume      # one air volume, no walls between them (merging walled rooms is carried to phase 4)
    level: N01               # rooms of one storey
    rooms: [R-N01-07, R-N01-08]
    text: "..."              # optional
  - id: R-N01-09
    action: not_a_room
    reason: "..."
  - id: "2O2Fr$t4X7Zf8NOew3FLOH"   # GUID of an excluded IfcSpace
    action: is_a_room
    level: N01
    type: "Storage"
    definition: "..."        # only with a new type (optional)
    name: "..."              # optional
  - id: NEW-N01-1            # marker on the plan, numbered per storey
    action: missing_room
    level: N01
    at: [12.35, 8.10]        # m, model frame: the frame of the polygons of spaces.json
    type: "Storage"          # optional, as definition (new type) and text
    text: "..."
```

The 3D viewer of phases 5 and 6 (`03-<p>-3d_viewer.html`) exports `feedback-3d.yaml`, saved in the same `revisions/rev-<k>/` of phase 6 (or
pasted in the chat). It never replaces `feedback.yaml`: read both, and answer both in one echo-back. Keys are stable and the
same in every page language.

```yaml
phase: 6
revision: rev-08
approve_rest: true           # elements not listed are approved
general: "..."               # optional
items:
  - id: "2.05-Meeting_Wall_Outdoors_1_FixedWindow_2"   # name in the OSM of that revision
    action: change           # approve | change | exclude | comment
    text: "Sill 0.90"        # optional
    kind: opening            # surface | opening | shade | ifc (an IFC element that is not in the model) | removed (gone since the previous revision)
    ifc_guid: ["3jzuKaCoj7duM8YUpx6RV$"]               # its IFC elements; absent when there is none
```

`id` is a name of *that* OSM (an opening changes its number when another one is added to its surface): resolve it with the `mapping.csv` of the same
revision (`ifc_map.load(project, <revision>/mapping.csv)`), or by `ifc_guid`, before touching anything. An item of kind `ifc`
has its GUID as `id`; one of kind `removed` is `<previous revision>:<name>`.

| Action | What the agent does |
|---|---|
| `approve` | nothing: it is a record (an element the modeller looked at on purpose) |
| `comment` | a question or an observation: answered in the chat; a register item when it stays |
| `change` | the correction goes where the model comes from, by `kind` (below), and the compile is run again; nothing is edited in the delivered OSM |
| `exclude` | the element should not be in the model: its rule stops taking it (below). On `kind: ifc`: confirmed, it stays out (declared in the registers) |

| Element | GUID → key of `project.json` |
|---|---|
| opening, its type (`change`) | `ifc_openings.overrides`: `{ifc_guid, subsurface_type, why}`, one entry per GUID of the item (or only the GUID of the element the modeller means: one overridden member types a joined opening) |
| opening, left out (`exclude`) | `ifc_openings.exclude_guid`: `{ifc_guid, why}` per GUID of the item (a curtain wall's GUID leaves all its panels out); it is listed as `excluded` in `openings-source.csv` and in G9. By name for a whole family: `ifc_openings.exclude_regex` (inventory method) or the `exclude_regex` of its rule (rules method) |
| opening, size or place | it is the IFC's: the method options (`merge_m`, `wall_plane_tolerance_m`, `edge_margin_m`), or `handedits` when only this one differs; sloped fenestration (a window, a panel of a curtain wall or roof) up to 0.7 m above a horizontal roof is already a Skylight on it (USAGE, inventory method), not a question |
| opening in a basement wall (sunken entrance) | `ifc_openings.exposed_below_grade: true` (the walls that host an opening become exposed, the rest stays against the ground) |
| shade | the rule of `ifc_shading.rules` whose `include_regex` takes the element (`ifc_class`, `ifc_name` by GUID): its `kind`, options or regex; a missing shade (`kind: ifc`) is a new rule |
| IFC opening not modelled, wanted | a rule that takes its class and name, or the reason in the register when no exterior surface holds it |
| surface (wall, floor, strip) | geometry of phases 3 and 4: the lines, in the editor; room heights: `room_heights`; air walls: `air_boundaries.walls_between`. Its `ifc_guid` is evidence, not a key |
| a piece of "Could be better" | the editor (its third tab proposes ways to improve it); only if the modeller asks, it reopens phases 3–4 |

Every change is echoed back with its id, its GUID and the key it becomes, before the compile.

**The questions of phase 5 before the compile.** `bim2osm run <project> --from 5` asks them itself: it writes the
proposal from the IFC inventory and, when something is open (a tree the IFC does not call deciduous or conifer, a door
type without material or with mixed materials, the site without a decision, basement walls with openings without
`exposed_below_grade`, exterior glazing on no exterior surface in a project without `ifc_openings`), stops before
compiling with a new phase 5 revision whose `review.html` holds only those questions (each with its options, none
preselected and the recommended one marked, and its evidence: measures, element names, GUIDs, counts; the shading
elements of one family asked alike, e.g. 13 RPC trees of a Revit family, are ONE question whose answer applies to every
GUID of the family; `references/usage.md`, the phase 5 proposal before the compile). The modeller exports
`feedback.yaml` into that revision (the same keys as every page: `- id: Q-01`, `action: answer`, `choice: B`; never
translated). Each option carries the exact `project.json` change (`set` or `append` on a key: a rule by `ifc_guid`,
`ifc_openings.overrides`, `exclude_guid`, `exposed_below_grade`, `ifc_shading.site`); the next run applies the chosen
one with a `why` naming the modeller, the revision and the question, prints the echo and compiles once. The feedback must name that phase and
revision; an unanswered question takes the recommended option only with `approve_rest: true` (else the run stops and
names it); "leave it out" is recorded (`ifc_shading.declined`), never asked again, and is final: no rule (an earlier answer, a decided block) and no compile keeps a declined GUID. The agent relays that echo to the modeller; answers given in the chat are written into the
same `feedback.yaml` first. What `project.json` already decides is never asked again.

Ways to produce it (adapters, not contracts):
- **One page for phases 3 and 4**: `bim2osm board <project>`. The modeller closes phase 3 in the page
  (**Close phase 3**: table, accepted observations, confirm); that confirmation is the approval of the phase, recorded in
  `98-log/state.yaml` (`via`) and in `feedback.yaml` of the revision. The agent never presses it. Going back to phase 3 is the
  modeller's too; the steps it leaves out are in a file the agent offers to re-apply (`--apply`).
- **Outline and verticals editor** (phase 3): tab 1 of that page (or `--stage outline`);
  feedback `98-log/editor-feedback/phase-3-rev-<k>.yaml`; the frozen result is `99-work/03-schema/<level>-envelope.json` /
  `-verticals.json`. A review package always lets the modeller answer (board + editor); images alone do not.
- **Rooms editor** (phase 4, preferred): the modeller edits the rooms
  in plan and sees the engine's result at once; the feedback is the session itself (every step with its
  orders, why, seconds and clicks), exported as `98-log/editor-feedback/phase-4-rev-<k>.yaml`. Words are not needed
  for geometry: pointing produces data (principle 1).
- **Board export**: `board.html` is a local, offline file; each item has approve/change/
  comment controls and an "export feedback" button that downloads the YAML.
- **Chat**: the modeller writes free text; the agent converts it into the YAML and shows it back
  (echo-back).
- **Artifact comments** (Claude Code only): the board can be published as a private claude.ai artifact
  and commented per item; the agent turns comments into the YAML. Client data leaves the machine: only
  with the modeller's explicit approval per project.
- **PDF annotations**: possible on the archival PDFs, but read as free text (lower precision).

## Iteration loop

```
agent: package revisions/rev-<k> + review.md → modeller: chat or editor → agent: feedback.yaml + echo-back →
executes → revisions/rev-<k+1> (with diff) → … → modeller: "ok" → bim2osm approve <project> <n>
(approved files on top of the phase folder, 98-log/state.yaml with hashes, README.md)
```
