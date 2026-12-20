# Phase contracts

Status: the method follows the 6-phase workflow. The whole process is
the **workflow**; its parts are **phases 1–6**; what happens inside a phase are **steps**. Every phase ends with an
**approval** by the modeller (the gate). The phases are grouped in three groups: **Prepare** (1, 2) · **Build the
geometry** (3, 4, 5) · **Deliver** (6). This file fixes, for every phase, what it decides, when it is active, its
minimum entry requirements, its inputs, its deliverables, how it is validated and what it enables. Form and content of
deliverables may evolve; the substance (what each phase decides) does not.

| N | Phase | Folder |
|---|---|---|
| 1 | Open the project | `01-open_project/` |
| 2 | Read the building | `02-read_building/` |
| 3 | Fix outlines and verticals | `03-outlines_verticals/` |
| 4 | Draw the rooms | `04-rooms/` |
| 5 | Define openings, shading and zones | `05-openings_shading_zones/` |
| 6 | Compile, audit and deliver | `06-model/` |

## 0. Rules common to every phase

- **One phase = one question = one approval.** The agent runs it, delivers a preliminary package that
  shows what it understood and what it assumed, and stops. The modeller confirms or corrects; corrections
  produce `rev-<k+1>` with a diff. Approval records the hashes of **every** delivered file in `98-log/state.yaml`.
- **Technical checkpoints inside a phase are not gates** (closure, coverage, audit): the agent fixes
  them itself and reports them.
- **A phase does not re-decide what an earlier phase closed.** A problem of programme found while drawing
  goes back to phase 2 as a `Q-` or change request; phase 6 never fixes geometry (back to phases 3–5).
- **Scope discipline:** a package **and an editor** show only what their phase decides. Useful material that
  belongs to another phase is not drawn, not even as a dashed reference; it is kept as a file for the phase that uses it. The
  only exception is what is needed to decide here (e.g. the plan drawing and the storey above/below in phase 3).
- **Feedback** always ends up in `revisions/rev-<k>/feedback.yaml`, keyed by IDs, even when it arrives by chat
  (the agent transcribes it and echoes it back before executing).
- **Review page.** Every phase without an editor (1, 2, 5, 6) delivers `revisions/rev-<k>/review.html`,
  written by the command with one template (`bim2osm.review_page`; phase 1 has its own steps: the building, questions if any,
  decisions, send; the others): **Start · results**
  (building context first, then figures and tables), **1 Rooms** (plans with rooms labelled inside, north, scale, unit
  outlines; list with approve / change / reject + comment per room; the phase 2 decisions on rooms), **2 Room types** (your call per type),
  **3 Questions**, **4 Assumptions** (H-, G-, D-, carry), **5 Send** (Export feedback → `feedback.yaml` keyed by IDs). Images alone are not a
  review package: they show, they do not collect corrections. Never a new, large board per gate, nor guides
  or briefs; the review page is the same small page every time. The editor phases (3, 4) collect feedback in the editor.
  Fixed texts in English, or in the language of `project.json → ui_language` (the editor of phases 3 and 4 too); data, type names, register
  texts, ids, YAML keys and actions are never translated, so `feedback.yaml` does not depend on the language.
- **Registers:** every `H-` states what is assumed, why it is the minimum assumption, what it affects and
  `retake_at` (a phase, `scenario` or `never`). An `H-` without `retake_at` is a `G-` or a `Q-`.
  Every default the agent applies is a `D-` "default accepted"; nothing silent. Every `S-` cites its rule
  (CH/CV), its limit and its measured value.
- **Merge/split is applied where it belongs.** A merge or split raised before phase 4 (in phase 2 feedback, a
  `Q-` or an `S-`) is only recorded: it goes to the **carry list** of `registers.yaml` with the phase
  that applies it, and the agent reminds it to the modeller at the start of that phase (phase 4 for rooms).
- **Vertical continuity.** A room that repeats on consecutive storeys with a similar outline and similar
  boundaries (stair, lift, shaft, a stacked core room) is drawn as one stack from bottom to top: same
  footprint on every storey, checked by CV rules in phase 3.
- **Stacking and plan families never simplify a storey beyond what is drawn.** A storey is copied from
  another, or a room aligned to the one below, only when the difference is minimal and negligible (the
  `S-` measures it). The purpose is to avoid tiny adjacencies and sliver surfaces, not to make storeys
  equal; when the difference is not negligible each storey keeps its own geometry.
- **Activation:** optional blocks are switched on in phase 1 from the purpose (table in §6), written as
  `activation` in the card, copied to `project.json` on approval (`room_to_space`, `openings_shading`, `zones`),
  and can be switched on later by the modeller at any approval. A block that is off leaves no file and no section.
- **State and time:** `bim2osm status <p>` prints the state of every phase (and rewrites `README.md`);
  `run` and the editors log every execution in `98-log/timing.jsonl`. The agent logs
  its own wall-clock work per phase in `98-log/timing.md`.
- **Where files live:** §8 (project folders). The package of a phase is `<phase folder>/revisions/rev-<k>/`; its
  `review.md` is the gate; `bim2osm approve <p> <n>` copies the approved revision on top.

```
Prepare:   1 Open the project ─► 2 Read the building [+ room→space block]
Build:     ─► 3 Fix outlines and verticals ─► 4 Draw the rooms ─► 5 Define openings, shading and zones
Deliver:   ─► 6 Compile, audit and deliver
                                                                    [ ] = optional
State of the model at the end:  1 none · 2 normalised plan + programme · 3–5 frozen energy schema · 6 frozen OSM
```

---

## Phase 1 · Open the project. *What may the agent know before reading the drawings?*

| | |
|---|---|
| Active | Always |
| Minimum to start the whole process (absolute) | (1) **plans of every storey inside the boundary** in some readable form (PDF, DWG, IFC or image); (2) **a recoverable scale** (dimensions, scale bar, IFC units, or a known module); (3) **the location**, at least city and country (needed for north, site context, climate and the weather file). Without any of the three the process does not start. |
| Inputs that may default | Purpose (→ generic geometry baseline, no standard-specific criteria), boundary (→ whole building), use (→ read from drawings, `H-`), report language (→ English), references (→ none) |
| Work | `bim2osm ingest <p> <file…>` copies sources to `00-inputs/<type>/` (originals untouched), hashes them (`sha256sums.txt`) and writes `00-inputs/inventory.md` (IFC schema, author, unit, storeys, spaces, windows, doors; DXF units and layers; PDF pages, vector or not); draft the card from it, ask closed questions only for missing fields. A later hash change is warned on every load and stops `bim2osm run`. Documents and models that are not the building source (specs, MEP IFCs, and the PDF or DXF drawings that come with an IFC) enter with `ingest <p> --reference <file-or-dir>` (`00-inputs/reference/`, never read as the building IFC); an input no longer used leaves with `ingest <p> --remove <inputs-relative-path>` (moved to `99-work/removed-inputs/`, its hash line dropped). `ingest` prints and writes under "Site checks" (`inventory.md`) a `WARNING` when the IfcSite of two IFCs in `00-inputs/ifc/` differ by more than 1 km or an IfcSite lies outside the area of use of the projected CRS its IFC declares: the card then says which file gives the site (`D-`, decided by the modeller), never the first one read. For an IFC, note in the card the storeys of the inventory that look like reference levels (sea level, foundation, finished floor at the same elevation as another storey, roof): `ifcplan` in phase 2 proposes every storey with something cut as a level |
| Card fields | `identity`, `location`, `use`, `purpose`, `boundary`, `sources`, `authorised_references`, `report_language`, `standards` (assessment method, Appendix G yes/no, floor-area definition, conditioning rule, climate zone if known), `activation` (which optional blocks are on), `notes`; and `derivation` **only for public or derived projects** (source model, authors, year, stage, built or not, licence and attribution, what is real and what is invented, site transfer) |
| Only what exists now | Phase 1 holds only what exists at this moment of a real project: what was received, what was declared, the location and the climate. The documents are quoted and the drawings shown as received, so the modeller understands the building; nothing is measured or interpreted from the drawings (north, rooms, areas: phase 2); saying what anyone sees in them is fine (a terrace on the south-east side, when the drawing names that side). Inventory counts are shown as *received* (144 IfcSpace ≠ rooms); storeys only with their names and levels |
| Building description | The modeller is seeing the project for the first time, and many later decisions depend on understanding it. `review.html` opens with a complete description of the building: the agent reads every document received and fills `building` in `99-work/agent/dossier.yaml` (nine fixed aspects, drawings, storeys, and `conditioning`: for each part, whether it is **inside the thermal envelope** and, separately, **which system it has**; read it from the envelope constructions, the HVAC schedules and the air flows by room, and never infer one from the other; phase 2 starts from it; format in `references/usage.md`, the project dossier). Contradictions between documents that touch the geometry go to the register as `G-`, and what only the modeller can decide as `Q-` with a recommended option |
| Source choice | When several files could be the source (design stages, authoring tools, variants), the card lists them all in `candidates` of the source entry (`file`, `used`, `why`) and the dossier shows the table. Prefer the responsible discipline's own model (the architect's, not a re-model) and the design stage for which the other disciplines' models exist (e.g. HVAC, electrical and structural models that exist only for the building permit stage). The choice is a `D-` decided by the modeller |
| States | Every value is `declared`, `read` (`read (web, <date>)` for a web page), `default`, *Pending* (someone can resolve it), *Unknown*, or **N/A** (does not apply to this project: e.g. client or assessment method in a generic public baseline). N/A is never shown as Pending |
| Validation (approval) | The modeller reads `review.html` and confirms or corrects the five points. One short exchange, no board |
| Closing | `bim2osm approve <p> 1` refuses to close without the minimum, with a point lacking value or origin, with a source not received or not chosen, or over a correction not applied, and says why (`references/usage.md`, closing phase 1). Never go round it: correct in the next revision (`run --from 1` opens it) and show it. On approval it writes source, weather file, location and `activation` in `project.json`: do not copy them by hand |
| Deliverables | `01-open_project/verification/project-card.yaml` (the agent writes the draft as `revisions/rev-<k>/project-card.yaml`; the delivery moves it into that revision's `verification/`), `review.html` (to decide), `project_summary.pdf` (the record), `00-inputs/**/sha256sums.txt`, `98-log/state.yaml` (`phase-1` approved + hashes). |
| Enables | Phase 2 reads the drawings knowing which sources count and what the model is for |

**Ideal information** (what the agent asks for or looks for; each missing item has a fallback and is
shown as *Pending* or *Unknown* in the dossier, never left blank):

| Information | What it enables | If missing |
|---|---|---|
| Client request, quotation or brief: purpose, standard, scope | Purpose, boundary, activation of optional blocks | Generic geometry baseline (`D-`) |
| Architectural plans of every storey (DWG or IFC preferred; PDF accepted) | Everything | **Blocker** (minimum) |
| Sections and elevations | Storey heights, double heights, roof shape, openings | Heights from IFC or typology (`H-`) |
| Site plan with north; address or coordinates | North, context shading, climate | Location is **minimum**; north from plan arrow or IFC |
| Area schedule (net areas per room) | Second source for the programme | Measured areas only, lower confidence |
| Room/function description, design stage | Room types, conditioning, future areas | Read from labels (`H-`) |
| Window and door schedules, facade drawings | Openings (phase 5) | Plan symbols + default sill/head |
| Specifications / construction details | Constructions in scenarios (not the baseline) | Generic constructions (§4) |
| MEP design (HVAC, electrical) | Reference for space types, zones, conditioning (phase 5) | Not used |
| Previous models of the same building | Comparison only | — |
| Weather file | The EnergyPlus run of the audit (G1) in phase 6, required: without it G1 is FAIL (not run) and phase 6 cannot be closed; delivered as `06-<p>-weather.epw` | Nearest EPW to the site (`H-`) |

**Review page and summary.** `review.html` is where the modeller decides: the building, five points to confirm (source,
location, climate, purpose, extent of the model), send. `project_summary.pdf` is the two-page record of the same data, sealed
with the date on approval; nothing is answered in it. Each value carries its origin (declared, read, default). Technical systems
(HVAC, electrical, plumbing) are described in general terms here; HVAC weighs again when thermal zones are defined (phase 5).
Generated by `bim2osm dossier <p>` in `01-open_project/revisions/rev-<k>/`; what no file holds goes in
`99-work/agent/dossier.yaml` (format: `references/usage.md`, the project dossier).

Later facts from the modeller enter the registers as `D-`; a change to the card is an amendment recorded
in `state.yaml` with the new hash.

---

## Phase 2 · Read the building. *What will be modelled?*

Conceptual only: no model geometry. A room's limits are those of the plan, approximately. Mandatory; one approval.

Three parts, one approval: **plan normalisation** (any source: storeys, base floor, north, heights, the common frame),
the **programme**, and — only if active — the **room → space block** (below).

| | |
|---|---|
| Minimum to start | Phase 1 approved |
| Inputs | Sources listed in the card; authorised references only for what the card allows |
| Work | Normalised plan per storey (scale, common frame, north, storey heights). Give the modeller the **context of the building** (what it is, for whom, units such as apartments, views of the model) before the rooms. Read every room of every storey: storey, approximate limits, two areas per room: **net area** (the floor inside its walls; other rooms inside it, e.g. a toilet core inside an open office, are not part of it) and **useful area** (net minus the holes that are not rooms: columns, small risers, lift shaft walls; the floor area the source gives), candidate room type. Build the **room-type catalogue**: one short definition per type. Mark each room inside or outside the thermal envelope, and its system (§7, reading rules). Declare exclusions with a reason. Questions (≤ 7) and assumptions |
| Not here | Model geometry, merges/splits, space types or templates, loads, zones, HVAC design per room, conditioning categories of a standard (all phase 5, zones block); only whether a room has heating, cooling or ventilation is read here |
| Validation (approval) | Automatic: every source object is a room or an exclusion with reason; room areas vs source; each marker inside its room; storey totals count every floor once (useful areas add up; a room inside another is never counted in both). Second-agent review of omissions. Modeller reviews every room on the review page, by exception (rooms marked `review: needed`) |
| How (IFC route) | **`bim2osm programme <p>`** writes the package from `99-work/02-plans/ifcplan/spaces.json`. The agent's judgement goes in the `programme` block of `project.json` (LongName → room type, definitions, exclusion reasons, derived rooms: an IfcSpace copied to storeys that have none, or a vertical with no IfcSpace at all drawn as a polygon at the interior faces of its walls, `source: polygon`, which leaves its host room's net area and reaches phase 3 as a vertical) and in `99-work/agent/programme-notes.yaml` (review notes, registers); never a per-case script (`references/usage.md`, the programme) |
| Normalised plan proposals (IFC route, check first) | `bim2osm ifcplan <p>` proposes, and prints a `WARNING` for each, what was a hand decision; the modeller checks them before `normalize`. **Levels**: every IfcBuildingStorey by elevation, `N00` nearest z 0, `NS1`… below; storeys with nothing cut at +`cut_m` left out → `ifcplan.levels` + `ifcplan.levels_source` (with the storeys left out). **Base floor** (z 0 of the model): `N00`, else the lowest level → `base_floor` + `base_floor_source`. **Rotation**: dominant wall direction over every level → `99-work/02-plans/ifcplan/ifcplan.json` (`rotation_deg`, `rotation_measured_deg`); north from TrueNorth and that rotation → `north_axis` + `north_axis_source`; a `north_axis` already in `project.json` is never overwritten, a difference > 0.5° is warned. **Top storey height**: the height of the storey below → `levels`/`heights` + `heights_source`; with `ifcplan.top_height: "roof_slab"` the top face of the roof over the top storey: an IfcSlab ROOF, an IfcRoof with its own `Body` representation, else the slabs that IfcRoof aggregates (Revit IFC2x3); `heights_source` names the element. **Absolute elevations** (a sea-level storey at 0, the basement far above it): the modeller declares the ground floor in `ifcplan.ground_storey` before the first run, otherwise z 0 falls in the basement. **Not rooms**: in an IFC with space boundaries, the spaces without any that lie on rooms that have them (area objects, turning circles, zones) are proposed as excluded, with their count per storey and their names; check the list, `ifcplan.room_keep` rescues a real room, `room_exclude` adds what the rule cannot see (chases, shafts, risers; a helper drawn on another storey). A space without boundaries that stays a room is listed too. In an IFC with no space boundaries at all, a room lying at least half on smaller spaces of its storey (department or zone objects drawn over the rooms) is proposed the same way (`excluded_by: overlap`); two spaces of the same size on each other are both kept and listed; a hall drawn over the small rooms inside it is proposed only if they cover half of it: check it. **Partitions of the phase 4 proposal**: `rooms.widths` = walls (0.5 pt) and curtain walls (0.43 pt), so an interior glazed partition separates rooms; an old `[0.5]` is upgraded, any other value kept. Not windows (0.35). Doorways: `rooms.door_widths` = doors and the openings they fill (0.25 pt), so a gap with a drawn door in it is bridged whatever its width, up to `rooms.door_max_m` (4.0 m); a gap without a door only up to `rooms.door_m` (1.4 m), a wider one is cut in phase 4; `normalize` and `schema` then work on what was confirmed |
| Deliverables (preliminary) | In `02-read_building/revisions/rev-<k>/`: `programme.csv/xlsx` (sheets programme, storeys with IFC elevation and height, **plan normalisation** with each value and its source, room types, excluded), `room-types.csv`, `<l>-rooms.png` (rooms over the normalised plan by type, review flag); in its `verification/`: `registers.yaml`, `excluded.json` (with reasons), `checks.json` (with the storey reconciliation), `manifest.json` (hashes); `[room-to-space.csv]` only with the block on; `review.md` of the phase lists the plan normalisation to check; **`review.html`**, the review page with feedback (§0). No guide, no brief |
| Plan normalisation per source | IFC (priority; a Revit model enters as an IFC exported from Revit): `ifcplan` → `normalize`. Vector PDF: `views` set by hand in project.json → `normalize`. DWG: LibreDWG → DXF, routes `silhouette`/`polygon` or a PDF of the plans (both used on real DWG-only projects). Everything after phase 2 is the same for every source. `run --from 2` needs `ifcplan.ifc` (IFC) or `pdf` (PDF route) in project.json; without either it stops and says which key to set |
| Results summary (printed by the command, pasted in the chat; Excel sheets `storeys`, `room types`, `excluded`) | Storeys (count, name, height); rooms per storey and total; room types with definition, rooms, aggregated net and useful area and share of the building; exclusions per reason; open questions and assumptions |
| Enables | Phases 3–5 know what to draw and on which plan |

### Room → space block of phase 2 (optional)

| | |
|---|---|
| Active when | Set in phase 1 from the purpose: ASHRAE 90.1 Appendix G → core/perimeter, 4.5 m perimeter by default; HVAC zoning, tenancy or daylight zones → per case; otherwise off (1 room = 1 space) |
| Work | A rule per room type in `project.json → programme.room_to_space` (split or group rooms into OpenStudio spaces); no polygons |
| Validation | Approved with the programme in phase 2: `room-to-space.csv` (room → space with the rule of each case) in the phase 2 package |
| Applied | Phase 4 draws the rule in the room proposal (perimeter strips, groupings) and the modeller reviews it in the rooms editor before approving phase 4 |
| Default when off | 1 room = 1 space; no file, no section. Small-room merges seen on the geometry in phase 4 are recorded as `D-` |
| Not the same as zones | Room → space **changes geometry** (cuts or joins polygons: phase 2 decides, phase 4 draws). Thermal zones **group spaces without touching geometry** (phase 5) |
| Status | Not built yet: the CLI stops with "not built yet" if `activation.room_to_space` is on |

---

Phases 3, 4 and 5 (group **Build the geometry**) turn the phase 2 decisions into exact, closed, compilable geometry
(energy schema: plan polygons + heights).

## Phase 3 · Fix outlines and verticals (mandatory)

| | |
|---|---|
| Minimum to start | Phase 2 approved (with the room → space block if active) |
| Inputs | Normalised plan, approved programme, storey heights |
| Work | Outline per storey, simplified by the catalogue rules (`simplifications.md`), each `S-` measured; storey families; stacks (stairs, lifts, shafts); multi-storey volumes, plenums; schematic section. **Every vertical continuity is closed here, never carried to phase 4**: a lift split from its stair on a storey where the source draws them as one space, a stair that serves only some storeys (one footprint on each storey it serves, aligned to the neighbouring stacks so no strip is left) |
| Validation (approval) | Continuity checks CV1–CV7; before/after image of every simplification; the modeller edits outlines and verticals in the **outline and verticals editor** (`bim2osm board <p>` tab 1, or `--stage outline`) and reviews the board (results first, carry list, `S-`/`D-` cards, stack diagram, section; feedback `98-log/editor-feedback/phase-3-rev-<k>.yaml`). Images alone are not a review package |
| Deliverables (preliminary) | `03-outlines_verticals/revisions/rev-<k>/`: `review.html` (section with the stacks, one plan per outline shape, `S-` list with measures), `<l>-outline.png`, `outlines.csv`; energy schema outlines per storey frozen from the editor (`--freeze-outlines` → `99-work/03-schema/<level>-envelope.json`, `<level>-verticals.json`) |
| Enables | Rooms are tiled inside an envelope that no longer moves |

**Order of work.** (1) Before running, declare in `project.json → plates` every volume with its own height or outside the
thermal envelope that shares a storey (a car park): box, height and the document the height comes from; if the IFC marks such a volume (an object outside the programme of about its size, e.g. a garage volume), the page checks that the volume apart has its footprint (90 % overlap or a warning). (2)
`bim2osm run <p> --from 3` writes the revision with `review.html`. (3) Read it as the modeller will: the checks with a
warning and every simplification must have a true reason. What the program cannot know (a part left out of the outline, a
lower roof to apply in phase 4) goes in `99-work/agent/review-2.1.yaml` (format of `registers.yaml`); run again. (4) The
modeller reads the page and works in the editor. Never ask for differences under 15 cm: the program aligns them.

## Phase 4 · Draw the rooms (mandatory)

| | |
|---|---|
| Minimum to start | Phase 3 approved |
| Work | Starts with the **carry list**: every merge/split and modelling note recorded in phase 2, shown to the modeller before the first storey. Automatic room proposal per storey (with the room → space rule drawn, if active); modeller edits in the rooms editor; agent pre-reviews the session |
| Validation (approval) | "Approve storey" with the pre-audit (near lines, strips, unassigned area, misaligned stacks); closure, tiling, shared edges, room area vs phase 2 net area (budget) |
| Deliverables (preliminary) | **Close phase 4** in the editor (or `board --integrate`) writes `04-rooms/revisions/rev-<k>/`: `<l>-rooms.png` (automatic proposal \| approved), `rooms-vs-programme.csv` (phase 2 net vs energy schema net per room); the editor session is copied there at approval; `D-` for merges/splits |
| Enables | Complete energy schema, ready to compile |

**Order of work in phase 4.** (1) Apply the carry list before the editor: names (`programme.names`), merges and splits (steps
with `board --apply`, each with its why), **lower roofs**. A lower roof is a roof slab of the IFC over part of a storey, under
its main roof: the rooms under it get their own height, measured as on every other storey (top face of that slab minus the floor of
the storey), in `room_heights`; a room only partly under it is cut along the edge of that roof with an air wall, and each part
gets its height. Take the height from the IFC, never from an earlier model. (2) `bim2osm run <p> --from 4` writes the revision with
`review.html`. Its three checks must be fine, or have a true reason written in `99-work/agent/review-2.2.yaml`. (3) The modeller reads the
page and works in the editor. The proposal starts from the rooms of phase 2 and is aligned between storeys by the program: never
ask for centimetres. A duct lies in the room around it, also when phase 2 counted it in a larger neighbour: no odd shapes.

## Phase 5 · Define openings, shading and zones (optional; two blocks, one approval)

Block **openings & shading** (on by default for energy purposes) and block **space types & zones** (on when the
standard needs it); either can be off. In practice phases 5 and 6 are approved in one message.

| | |
|---|---|
| Minimum to start | Phase 4 approved |
| Work | Openings: window/door strategy (plan symbols, IFC, schedules; default sill/head), building and site shading. Zones: room types → OpenStudio space types; preliminary thermal zones (grouping spaces, no geometry change); conditioning category per the standard; reference material (e.g. the HVAC design per room) |
| Validation (approval) | Facades with openings and WWR, site; table space → space type → zone (→ category); **candidate list**: every exterior IFC element the rules do not use (terrace walls, canopies, pitched roofs, pergolas, screens), with an image, and every door family with its proposed type (Door / GlassDoor), so the modeller decides before the compile instead of finding them in the OSM |
| One batch of questions before the compile | `run --from 5` first writes a **proposal from the IFC inventory** (`bim2osm.prepare`; `references/usage.md`, the phase 5 proposal before the compile): every shading candidate with its kind or the reason it is discarded (as `ifc_shading.rules` by GUID), exterior doors by type and material, exterior glazing on no exterior surface, the site IFCs and `context`, basement walls with openings. What the IFC states goes in with its why; only what is really open is asked. With open questions the run **stops before compiling** and delivers them as a new phase 5 revision `rev-<k>` (`review.html` with only the questions, the recommended option marked but not preselected, the evidence; `proposal.md`); the modeller exports `feedback.yaml` there and the next `run --from 5` applies the answers (each with a `why` naming the modeller, the revision and the question), echoes them and compiles once. No open question: it compiles at once. What `project.json` already decides (`ifc_shading`, `ifc_openings`, `exposed_below_grade`, `context`, overrides by GUID) is never asked again; the proposal is then a comparison. A block the proposal wrote carries `"proposed": "rev-<k>"`: until phase 5 is approved each run writes it again from the current code and IFC (echo `ifc_shading regenerated (proposed rev-01 -> rev-02)`; nothing written when only the revision would change), keeping the modeller's answers in it; removing the marker by hand takes the block over. No new approval, no new page type |
| Deliverables | `05-openings_shading_zones/revisions/rev-<k>/`: `facades.png`, `site.png`, `openings-source.csv`, `spaces.csv` (space → type → zone), `<l>-zones.png`, `zones.csv`, `zoning.csv`, `zoning.xlsx` (zones by attributes), `<l>-spacetypes.png`; in `verification/`: `shading-source.json`, `proposal.json`/`proposal.md` (the proposal this compile comes from). Comes from the same compile as phase 6 (`run --from 5` delivers both; they can be approved together): its `review.html` opens the 3D viewer of that compile (the 3D viewer of the phase 6 revision) with **Open the 3D model**; `run --from 6` points the button of a phase 5 revision not approved at the new phase 6 revision (an approved one is never touched) |

**Thermal zones by attributes (`zones.by: "attributes"`, `bim2osm.zoning`).** One row per
space, one column per attribute; contiguous spaces (sharing a wall) whose attributes are all equal form one zone.
Attributes: **storey**; **unit** (leasable area from the IFC unit areas, `zones.units`: a zone never crosses a unit, units
may go to different tenants; stairs and lifts are common area); **space type** (one type per zone); **operating area**
(same hours, `zones.operating_areas`); **condition** (conditioned / indirectly conditioned = no emitter or supply but inside
the heated area / unconditioned / outside the envelope, never mixed); **internal loads** typical of the type (`zoning.LOADS`;
low-load services join only their own function: vertical circulation, circulation, storage and cleaning, toilets and
showers, technical); **system** (same kind: supply air, extract only, radiant panel, radiator, comfort module, fan coil);
**glazed orientation** (±45°). Condition and system come from the HVAC IFC of the package (`bim2osm.hvac`: air terminals
by air unit and emitters located in each IfcSpace; `zones.hvac`). Rules: (1) every space has a **short unique description**
of what it is (phase 2, programme column `what`; until then a description from its IFC room); (2) a **lift shaft and a
stair enclosure** are one zone over all their storeys (one air volume; their HVAC read over the whole volume), the lift
never with the stair; (3) a **missing attribute is never a value**: that space stays alone and is a question; (4) **one
space type per zone**: neighbours that differ only in type are listed as proposals and joined only with the modeller's
written OK (`zones.merge`); a proposal turned down goes to `zones.keep_apart` and is not shown again; (5) a zone **never crosses a unit**; (6) spaces split by an **air wall** are one room and one
zone (a part without a programme row takes the room's type and name). Names: parts separated by `-`, CamelCase inside:
space `<code>-<RoomName>` without the IFC number (`2.09-Office`), zone `TZ-<first code>-<numbers of the others>-<Type>`
(`TZ-2.21-26-OpenOffice`; a member on another storey by its full code). Every space and zone carries its attributes as
AdditionalProperties `bim2osm:*` and `bim2osm:zoning_basis` = typical values, to verify: **for the energy model**, bemstudio
checks each zone with the real loads, schedules and setpoints (ASHRAE 90.1 G: loads within 32 W/m², schedules within
40 EFLH/week; ISO 13790: setpoints within 4 K). The phase 5 page shows one schematic plan per storey (a colour per zone,
the list zone → spaces below) and the zones table with the why of each.

**Shading level of detail.** Model shading at the coarsest level that still
blocks the sun in the right places; detail costs simulation time far beyond what it changes in the result.
- A slat screen, louvre band or mesh = **one planar panel** in its own plane with transmittance = its open share
  seen square-on (`ifc_shading.screen_mode: "panel"`, the default). A canopy or balcony slab = its top face, convex.
- **One face per shade; EnergyPlus mirrors it**, so it shades both ways (a window screen must; a shade over a roof is
  harmless). The compiler removes `DoNotMirrorDetachedShading` when the model has building shading
  (`bim2osm.ifc_openings.keep_mirroring`): a shade facing the wrong way changes nothing, and never double a shade.
  `orient_shades` still turns canopies up and screens away from the building, for the drawings. Two IFC elements on the
  same spot (a real double): leave one out with `ifc_shading.declined`.
- A shading element is a volume in the IFC and a surface in the OSM. A `horizontal` shade is the plan projection of the
  whole element, split by the height of its flat upward faces: heights within 0.10 m of a higher one join it (a blade on
  brackets that rise 4 cm above it is one plate at the top), farther ones keep their own height and only the part no
  higher face covers (a low plate beside a high upstand stays low); inclined faces go with the top
  (`ifc_openings.horizontal_layers`).
- Do not model the members (bars, slats, mullions) one by one. Thousands of opaque bars force PixelCounting (polygon
  clipping overflows "too many figures"; pixel counting forbids transmittance and needs OpenGL, else EnergyPlus silently
  falls back) and multiply the run time several times, for a screen whose panel version already blocks the same share. `screen_mode: "bands"` / `"bars"` stay only for a study that needs
  the angle dependence of a specific screen, agreed with the modeller first.
- Warning signs of over-representation: "Too many figures" or "shadow overlaps" warnings in G1, shading surfaces in
  the thousands, a G1 run that grows by minutes, site neighbours with many walls (use `context.simplify_m` and
  `max_walls`). Report the shading surface count and the run time at the phase 5 approval.

**After phase 5:** energy schema frozen (hash). Later changes = change request (`CR-`).

---

## Phase 6 · Compile, audit and deliver (mandatory; one approval: accept the OSM)

*Is this OSM accepted as the frozen baseline?* (group **Deliver**)

| | |
|---|---|
| Minimum to start | Phases 3–4 approved, phase 5 decided (energy schema hash frozen; phase 5 is approved before or with phase 6); weather file for the audit run (nearest EPW, `H-`) |
| Work | Compile, names, openings, shading; audit G1–G11 (G1 runs EnergyPlus `audit.g1_days` days, default 2, one is enough: only for EnergyPlus to build the model, never a year; G9 openings and G10 shading coverage against the IFC: WARN = look at the listed items, never blocks the approval; G11 coplanar overlapping surfaces: FAIL); on a G1 FAIL run `bim2osm audit <p> --explain` first (each geometry warning with its surface, space and location image in `audit.md`), then fix in the energy schema (ask if it changes an approved item) |
| Work (deliver) | Model Excel, verification report, model report, manifest (hash of every file); optional: another model reads the model report (`07-…`) and `verification/audit.md` without context and lists its doubts before the approval |
| Validation (approval) | Audit PASS; modeller looks at storey sheets, vertical sections and the model in 3D (the 3D viewer, **Open the 3D model** in `review.html`: what asks for a check, what could be better, what changed since the previous revision; marks go to `feedback-3d.yaml`, human-agent.md); Excel ↔ OSM consistency; every report number from a generated table; every register item in the report |
| Visual check and hand edits | The modeller opens the delivered OSM (OpenStudio Application, SketchUp) and fixes by hand what is faster than describing it (an opening type, a missing piece of window, a shade). Save as `<name>-edited.osm` (or `01-<name>-edited.osm`) in the revision (or edit the delivered file: its hash no longer matches the manifest). `bim2osm handedits <p>` lists every edit (`hand-edits.yaml`); `--apply` keeps them: an opening type from the IFC → `ifc_openings.overrides` (GUID), the rest → a patch replayed after the full compile, matched by geometry. The agent then looks for the cause: a tool bug or a missing rule is fixed in the code or in project.json (the patch entry then shows as "already in the model"). Recompile, audit, new revision |
| Audit exceptions | A WARN the modeller accepts is declared, never left as WARN: G7 `audit.declared_small`, G9 `ifc_openings.exclude_guid`, G10 `ifc_shading.declined`, each with its why. G10 counts on its own as not a shade an element the compile drops as lying within the spaces, and as declined a shade the modeller removed by hand (`handedits`). The page lists every exception with its reason |
| Readable deliverables | Every text of a deliverable reads on the printed page: none under 6 pt (`model-report` warns). Plans in the report are drawn for the page width, rooms labelled with their code where they fit, the legend written as text; long tables run over pages instead of shrinking; figures in English |
| Model report | `bim2osm model-report <p>` after the compile: `07-<name>-model_report.pdf` (how it was made and what the model is; `references/usage.md`, model-report). The agent writes `99-work/agent/report.yaml` (the important decisions and simplifications only) before the approval; EnergyPlus must end with 0 severe and every warning explained. Complete at this approval, envelope U-values included (audit run). The report of an approved revision is not rewritten |
| Deliverables | `06-model/revisions/rev-<k>/` = the client folder, numbered in reading order: `01-<name>.osm` (name from `project.json → name`, lower case; the OSM's building is named after it), `02-<name>-verification_report.pdf`, `03-<name>-3d_viewer.html` (final 3D viewer, one file, no network; `references/usage.md`, the 3D viewer), `04-<name>-plans.pdf` (storey sheets with sections), `05-<name>-tables.xlsx`, `06-<name>-weather.epw`, `07-<name>-model_report.pdf`; in `verification/`: `mapping.csv` (OSM object ↔ IFC element, both ways: spaces, exterior, ground and interior wall surfaces, openings, shades; the reason when there is none; `references/usage.md`, mapping.csv), `thermal-register.csv/.json` (U and g values the IFC declares per class, property, value and source, with GUIDs, IsExternal coverage and a possible-template flag; input for later tools, not used by the OSM; also a sheet of the model Excel; `references/usage.md`, thermal-register.csv), `audit.md`, `manifest.json`, `g1-NN.png` if G1 failed |
| Other formats (optional, outside the phases) | `bim2osm export <p> [--to idf,gbxml,gltf]`: the approved OSM as IDF, gbXML, glTF with OpenStudio's translators → `<p>/export/`; not a deliverable, never changes state, approvals, README or the OSM (`references/usage.md`, export outside the phases) |
| Enables | Simulation scenarios fork from this OSM |

No free-floating run follows phase 6: the audit already runs EnergyPlus (G1) and the geometric checks, and a
free-floating run's numbers are not representative with generic constructions and no loads.

### Change after freeze

New source revision or `CR-` → affected rooms re-enter phases 3–5 → phase 6 recompiles. Not a phase: a return path.

---

## 4. The delivered OSM: objects, level of detail and defaults

Represents the building **built but uninhabited**, not a project energy result. It runs in EnergyPlus (generic
constructions, ground temperature), with no loads and no HVAC.

| Object | Content | Level of detail | When the information is missing |
|---|---|---|---|
| Site, location | lat/lon/elevation/time zone from the card; weather file reference | exact | — (phase 1 minimum) |
| Building | name, north axis | exact | north from plan arrow; else 0° + `Q-` |
| Building storeys | one per storey, nominal z, height | exact | heights from typology (`H-`) |
| Spaces | one per room (or per the room → space rule of phase 2); floor area = schema area | exact geometry within simplification limits | — |
| Surfaces | floors, walls, roofs/ceilings with boundary conditions and matched adjacencies; air boundaries where volumes are open (voids between storeys; the functional areas of a compound room) | exact within limits | — |
| Subsurfaces | windows and doors (phase 5); **every one at least 2 cm (`ifc_openings.edge_margin_m`) from every edge of its wall, doors too, the floor line included** (an opening on the edge is drawn by OpenStudio and dropped by EnergyPlus; audit G8 fails under 10 mm, G1 fails when EnergyPlus simulates fewer openings than the OSM has) | strategy declared | none if the openings block is off (declared) |
| Shading | site context and building shading groups | simplified boxes | none if no context source (`G-`) |
| Space types | one per room type, name and colour only; no loads | conceptual | — |
| Thermal zones | one per space, or the phase 5 zones proposal; no thermostat, no HVAC | preliminary | one per space |
| Constructions | **one generic construction per surface type** (exterior wall, roof, ground floor, exposed floor, interior wall/floor/ceiling, window, door) through a default construction set, with standard values, so that the model runs | generic, declared | always generic in the baseline; values per the standard of the card (e.g. Appendix G baseline for the climate zone) or a typical set, declared as `D-` |
| People, lights, equipment, schedules, infiltration, HVAC, setpoints | none | — | added in scenarios |

---

## 5. Rules for proposals and missing information (bim2osm keeps authority)

- **Proposal first** before asking the modeller or client for missing information: check it is not already
  in the sources, derive it, reuse an authorised reference, propose a defensible assumption; ask only when
  the information is genuinely mandatory.
- **Treatment class** of every `G-`/`H-`: `A` internal assumption, `B` proposal to be validated by the
  modeller/assessor, `C` temporary bypass until `retake_at`, `D` information mandatory (blocks the output
  it affects).
- **Source conflicts**: never pick the convenient value. Priority: current primary design source of the
  responsible discipline > approved project record > traceable derived table > previous report or model
  > proposed assumption. The conflict is registered.
- **Approval dispositions**: `approved`, `approved-with-corrections`, `rework-required`.
- **Non 1:1 room → space mappings** always carry a rationale (room → space block of phase 2 / phase 4 `D-`).
- **Audit findings severity** (phase 6): `blocker`, `major`, `minor`, `observation`, each with a disposition.

## 6. Activation of optional blocks (proposal, decided in phase 1)

`activation` keys in the card and project.json: `room_to_space` (phase 2 block), `openings_shading` and `zones`
(phase 5 blocks).

| Purpose | room_to_space (phase 2) | openings_shading (phase 5) | zones (phase 5) |
|---|---|---|---|
| Generic geometry baseline | off | on | off |
| BREEAM Ene 01 / CEV | off | on | on |
| LEED EAp2 / ASHRAE 90.1 Appendix G | off (core/perimeter is not built yet) | on | on |
| Design study (massing, daylight) | as needed | on | as needed |

---

## 7. Working rules per phase

### Phase 2 reading rules

The model is for energy: expected simplifications are made here, declared, and not asked again.

- **Order of work (IFC).** (1) `bim2osm ifcplan <p>` alone, after setting `ifcplan.vertical` (stairs and lifts only; large shafts
  are rooms) and what phase 1 decided on storeys; check its warnings. (2) Write the `programme` block and
  `programme-notes.yaml` (example in `references/usage.md`, the programme). (3) `bim2osm run <p> --from 2`. Later, when only the
  block or the notes change, `bim2osm programme <p>`: the IFC is not read again. A revision the modeller has not seen can
  be written again with `--rev rev-<k>`; one they have seen never.
- **Small ducts go to the room beside them** (S10). A shaft, chase or electrical riser under 4 m² inside or beside a
  larger room is absorbed by the largest room it touches, which takes its area. `ifcplan` does it and the programme
  names which room took which duct, and draws it in the colour of that room. Phase 4 must give its floor to that same
  room. Stairs and lifts are never absorbed; larger shafts stay rooms.
- **Gaps between rooms are not closed here.** Phase 2 identifies rooms; walls and small voids with no space stay white on
  the plan and the page says so. Phase 3 fixes the outline and phase 4 makes the rooms touch, with no gaps. Floor of room
  size with no space is reported (hatched) and drawn as a room in phase 4.
- **A room type is a future space type.** Rooms that will share occupancy, activity, lights, equipment, infiltration and
  their schedules have the same type, whatever their names (stores, cleaning and utility rooms: one type). Split a type
  only when one of those differs. Names come from `templates/space-types.yaml`.
- **Envelope and system are two facts.** `types.<LongName>.envelope` says inside or outside the thermal envelope;
  `programme.systems` says heated, cooled, ventilated, none or not stated, starting from the table `conditioning` of
  phase 1, each rule with its document in `src` (shown on the page). A room with air but no stated heater is
  `ventilated`. What no document states is `not_stated`, never guessed. An airflow table that does not add up still says
  which rooms have air: use it only for that. A refrigerated room follows the same rule; its refrigeration is a process
  load, not its system. The category (conditioned, semi-heated, unconditioned) is set in phase 5.
- **Stairs and lifts are on every storey they cross.** If the source has them on one storey only, copy them
  (`programme.derived`): phase 3 stacks them.
- **Points of phase 1 keep their id.** Each gap or assumption phase 1 left with `retake_at: phase 2` gets its answer in
  `programme-notes.yaml → phase1`; new ones take the next number never used, closed ones included. The phase does not close without those answers.
- **Rooms are shaped by walls.** Each place the walls shape as distinct (a bedroom, a hall, a
  corridor, a lobby) is its own room, even when it opens to another one without a door. Several labels
  inside one place with no walls between them (e.g. kitchen + dining + living) are **one** room that
  keeps all its labels.
- **Open places with different uses** (a lobby open to a restaurant) stay two rooms when the source draws two spaces that
  need different types: phase 4 draws the line between them and the model has an air wall. Compound rooms, below, are for
  the parts of one unit.
- **Compound rooms** (typical of housing: living + kitchen + hall of an apartment; a rentable space +
  its kitchenette). One room = one air volume closed by walls. The functional areas inside it (the labels, often one
  IfcSpace each with no wall between them) are recorded in phase 2 (`programme.merge`: one room, `merged_from` lists the
  areas), **drawn in phase 4** by the modeller (one line per boundary between areas) and **separated in OpenStudio by
  air walls** (`Construction:AirBoundary`), so each area can be its own space (loads, schedules) while the air
  volume stays one. A compound room is never split by a real wall in the model. Merging walled rooms or splitting an open place is a later choice, proposed as
  a `Q-` (or S10 for small rooms), never done silently in the programme.
- **Locators come from code, never typed from an image**: text positions extracted from a vector PDF/DWG,
  or a point measured on a raster with a script. The agent renders the markers over the source and looks
  at that overlay before delivery; a marker outside its room is a defect.

### Phase 2 feedback: what the agent does with each action

The question of phase 2 is only whether every room is identified and has a tentative type. The review page records the
decision (`human-agent.md`, feedback channel); nothing is drawn or computed there. The agent restates each item, applies
it where the table says, runs `bim2osm programme` again (and `ifcplan` first when an `ifcplan` key changed) and shows
the difference in the next revision. An item it cannot apply becomes a `Q-`; it is never dropped.

| Action | What the agent does |
|---|---|
| `change` / `reject` / `comment` (room), `comment` (type), `answer` (Q-), `comment` (H-, G-, D-, C-) | As always: reads the text, proposes or applies the correction, closes the question in the register |
| `change_type` | `programme.rooms` (by IFC Name), or `programme.types` when every room of that LongName is meant; a merged room: the `type` of its labels in `programme.merge.types`. With `definition` (a new type): `programme.definitions` too |
| `same_volume` | First measures the gap between the rooms. **No wall** (the group is what `programme.merge` gives with its `touching_m` and `except`, and no other room of the programme changes): the rule in `programme.merge`, `types` included. **A wall between them, or a rule that would also join other rooms**: not decided in phase 2; a `C-` in the carry list, `applies_at: phase 4`, with the rooms |
| `not_a_room` | `ifcplan.room_exclude` (regex on `Name \| LongName \| ObjectType`, narrow enough to take only that space) and the given reason in `programme.exclude_reasons`; a derived room: out of `programme.derived` |
| `is_a_room` | Proposed as excluded by the space boundaries, by the overlap or as a small duct (`excluded_by: space_boundaries`, `overlap` or `absorbed`): `ifcplan.room_keep`. Excluded by `ifcplan.room_exclude`: the regex is narrowed until it no longer takes it. Then `type` as in `change_type`; `name` (no key for it): a `C-` for phase 4, where rooms are named |
| `missing_room` | No IfcSpace there: a `G-` covered by an `H-` (type, approximate place `at`, m in the model frame, storey `level`), and a `C-` `applies_at: phase 4` (`phase 3` if it is a stack: stair, lift, shaft): drawn in the editor. If an excluded IfcSpace lies at that place, it is a candidate of `is_a_room`: ask |

### Phases 3 and 4 in one page

`bim2osm board <project>` opens one page with three tabs, **1 Outlines and verticals (phase 3)**, **2 Rooms (phase 4)** and **3 3D preview**: the
two plan tabs described below, each with its own session file, and a preview. Tab 2 is locked until the modeller presses **Close phase 3**
(every outline tab approved): the page shows the table of `outlines.csv` and the accepted observations, and on confirm
freezes, compiles the first model (one volume per storey), delivers the phase 3 package, records the approval (`via: editor: Close …` in `state.yaml`: the
confirmation in the editor is the modeller's approval; the agent does not run `approve <p> 3` again) and proposes the
rooms. A failure leaves everything as it was. **Back to phase 3** first says what may be lost (rooms steps per storey); on
closing again only the storeys whose outline or verticals changed get a new proposal, the others keep rooms and steps,
and the steps of the changed ones wait in `99-work/03-schema/board/backups/steps-<level>-….yaml` for `--apply` (the agent checks
them and asks); the dialog says before which storeys changed and how many room steps go, and asks for a second yes when they
are many. Undo asks, step by step, before it takes back approved work. What is done while an edit is being saved waits and is applied
to the plan that comes back, or is refused with a message; it is never made on what was there before. "Back to phase 3" also asks which storeys to open at once; a tab or a storey that cannot be edited says so on top of the
plan, with the button that unlocks it. Later approvals become stale, unless nothing changed. **Close phase 4** is in tab 2
(every rooms tab approved, phase 3 closed): on confirm it does what `--integrate` does (into `99-work/05-compile/`, the phase 4
package) and records the phase 4 approval (`via: editor: Close …`; the agent does not run `approve <p> 4` again).
`--integrate` stays for the agent and for format 0. `--stage outline|rooms` opens one tab only; format 0 is unchanged. The server keeps the code of its
start: after a change of the editor the agent stops it and starts it again (a page that fails says so, and asks for it).

The third tab, **3 · 3D preview**, is only to look: the volumes and divisions the sessions would give now,
without openings, shading or site. Its **model check** lists what the audit would fail ("To fix") and what is legal but a good
model avoids ("Could be better": small pieces of floor between storeys, small walls, narrow rooms, strips), one entry per
cause, with a way to improve it only when it was tried on a copy and worked; what the modeller accepted in "Approve anyway" is
apart, and so are the floors cut into many pieces ("For information": not counted, nothing to do). It informs and never blocks: Review / Approve stay the gate, and the agent does not turn its list into orders (it
proposes, the modeller edits). Nothing is decided there (the scope
discipline of §0 holds: 2D is where phases 3 and 4 are drawn and approved); a change is made in tab 1 or 2 ("Show in plan"
goes there). It is not evidence of the compile: phase 6 and its audit are.

### Phase 3: the outline and verticals editor

`bim2osm board <project>` tab 1, or `--stage outline` (after `bim2osm schema`): every storey and every own plate
(`project.json → plates`, e.g. an attached car park with its own height) is a tab, starting as its vertical
elements plus one plate; rooms are not shown (they are phase 4). The modeller moves outline edges/corners,
copies or aligns the outline to the storey below (outline family), adds jogs, adds/removes verticals on one
or several storeys (the storeys a stack serves are ticked), splits a lift from the stair that holds it and can move a vertical on one storey only (recorded as `only_here`). Free edits of the outline and
of every vertical: move any vertex, move a slanted edge, add a vertex (double click), delete a vertex (Del):
any shape the source got wrong (a stair with a slanted side, an outline with a diagonal) is fixed here, not in phase 4. Approving every
tab and **Close phase 3** (or `--freeze-outlines`) writes the frozen outlines and verticals; the energy schema then uses them as they are.
A **new** session with an approved programme starts with its verticals already snapped: each orthogonal edge
goes to the outline (exterior face) when it lies on the inner face of an envelope wall or a parallel outline edge is ≤ 0.6 m
outward, else to the axis of the interior wall on whose face it lies (walls of `plans.pdf`), then a stack vote keeps one
polygon per stack; the source of each vertical says what moved and `99-work/03-schema/board-outline/verticals-snap.png` shows before |
after. The agent checks that image before handing the editor over instead of moving stairs with `--apply`; `"vertical_snap":
false` in `project.json` turns it off; existing sessions are never changed (`references/usage.md` "Verticals snapped at the start").
Both freeze with the same code: an outline put back as it started replaces an older frozen file, and a storey whose compiled
outline is not the approved one is frozen as approved and the first model is compiled again. `--freeze-outlines` publishes the phase 3 package but
does not approve it (`approve <p> 3`) nor propose rooms (the page offers the missing proposals).
Same agent rules as phase 4 (never edit a running session; back up; orders through the editor API; never
approve on the modeller's behalf), and the agent tests any editor change like a user (real browser drags)
before handing it over.

### Phase 4: the rooms editor

`bim2osm board <project>` (tab 2) serves the editor on `http://localhost:8765/` (local, nothing leaves the machine).
It starts from each storey's automatic room proposal and every edit is computed by the engine itself:
drag edges/corners/whole lines with snapping (level above/below, plan wall axes, outline), merge, cut from a
vertex (L), copy from another storey, align, close strips, delete (area stays *unassigned* until covered,
made a new room or declared a patio), split a compound room into functional areas with "cut = air wall" (the cut is
an air wall in the OSM: `air_boundaries.walls_between`, `Construction:AirBoundary`), edit the outline or the vertical elements (lift, stair: one room per
storey, never merged or cut; their moves follow the stack), jog a stretch of an edge shared by rooms behind explicit switches; undo/redo.
"Approve storey" first lists what the audit would flag (G6 near lines, G7 strips and short edges, unassigned
area, misaligned stacks; strips and jogs against the own plates of the storey, e.g. an attached car park (drawn dashed; drag its free edge, up to 35 cm, to the line of the rooms: phase 3 stays closed); phase 3: outline
and vertical lines under 10 mm from another storey's; phase 4: the strips integration will close by itself) with a click to the place; "Approve anyway" records what the modeller accepted.
The session (`99-work/03-schema/board/session.json`) is the record: each step = orders + why + time + clicks.
Agent rules: never edit a session while its server runs (stop it, back up to `99-work/03-schema/board/backups/`, edit,
restart); orders the agent adds go through the editor API so they are steps like any other.

A change to the editor page or server is checked with `uv run --group e2e pytest tests/e2e` (a user's drag, merge, undo and review in a real browser) and the edge-move test of the editor (`tests/test_editor_*.py`) before it is handed over. Agent tests of the editor (driving it in a browser, replaying steps) run on `bim2osm board <project> --sandbox`: a throwaway copy, the modeller's session is never written.
Every geometry change the agent makes or proposes ships with its before | after image: `bim2osm board <project> --diff <backup.json>` (or `bim2osm.review.before_after`); `--integrate` writes one per changed storey.
Leftover strips (the exterior-wall strip around a frozen vertical) go automatically to the neighbouring room with the longest shared edge; the editor review shows each one so the modeller can move it.
At the phase 4 approval the agent reads the programme line (programme rooms with no room in the schema, rooms beyond 10 % net to net) and explains each one or asks about it: printed by `board --integrate`; after the modeller's **Close phase 4**, in the job's dialog and in `measured` of `04-rooms/revisions/rev-<k>/feedback.yaml` (the phase is already approved: an item to explain reopens the work in the editor and closes phase 4 again); the per-room columns are in `lists` (`IFC space`, `Programme Net`, `B vs programme`).
Changes the agent makes to the modeller's session go through `bim2osm board <project> --apply steps-<what>.yaml` (each step with its `why`; refused while the editor runs; backup and before | after image written), never by editing `session.json` by hand.

Hand-over to phase 5: **Close phase 4** in the editor, or `bim2osm board <project> --integrate` (into `99-work/05-compile/`, and delivers the phase 4 package; format 0: a TARGET such as `<project>-editor`) writes the session into a copy of the project (rooms as `99-work/03-schema/<level>-rooms.dxf/json`; room ids carried by overlap; the source untouched). An outline edited in the editor, or patios declared in it, is written as `99-work/03-schema/<level>-envelope.json` (polygon, patio holes, the session steps that made it, areas of the normalised plan, of the automatic outline and edited); the compile uses it as it is and only checks it (orthogonal, G6, area vs the normalised plan ±2 %, alignment with the storey below, every room inside); storeys without it are still computed from the normalised plan.

### Phase 5: measured envelope check

Before the phase 5 approval (and again on the delivered OSM), `bim2osm envelope-check <p>` measures every opening and every
shading element of the IFC against the model (`bim2osm audit` runs it on the OSM it audits when the project reads
openings or shading from an IFC, so `run --from 5` measures it as audit checks G9 and G10, WARN; n/a without an IFC): an agent verifies by numbers with element ids, not by looking at
pictures; the facade elevations and the shading plan it writes are for the modeller to decide. The openings are
generated from the same inventory (`ifc_openings.method: "inventory"`, the default; `"rules"` uses
rules instead: composite windows whole, curtain walls across rooms, doors cut out, door widths from the door and not from the
void with its rebates), so the check and the generation agree. The modeller's decisions go by IFC GUID: `overrides`
(type), `exclude_guid` (left out, listed as `excluded` in `openings-source.csv` and in G9, never as missing) and
`exposed_below_grade` (basement walls that host an opening). Listed in `openings-source.csv`, not modelled: roof
hatches (doors in a roof), external elements on no exterior surface (balcony glazing further out than the wall).
Sloped fenestration (a window, or a glazed panel of a curtain wall or roof; planar, under 60° from the horizontal)
standing up to 0.7 m above a horizontal roof is a Skylight on the closest roof below by its plan silhouette (a skylight
on a curb), never a "lies on no exterior surface" question; a lantern's upright sides and loose glass plates are not.
Openings without a filling (car-park ventilation openings as empty voids) are not listed: the IFC does not tell them
from voids a curtain wall fills; natural ventilation by open area belongs to the energy model.

### Agent pace in phases 5 and 6

A `run --from 5` costs about 4 min on a 200-space building; avoid repeated full compiles. Rules:

1. **Ask before the first compile, never after.** Everything a modeller decides in phase 5 that the IFC already shows is
   asked in one batch before compiling: door types (glass or opaque, read from the type's materials), the site
   (neighbours from outside sources or only the project's own site/terrain IFC), shading elements (every exterior
   element of the IFC with its proposed kind or the reason it is left out), basement walls exposed or against the ground.
   `run --from 5` does it: the proposal answers what the IFC states, its open questions stop the run
   before the compile (phase 5 `revisions/rev-<k>/review.html`), the answers in `feedback.yaml` are applied by the next run,
   which compiles once. The agent does not add questions the proposal already answered; it reads `proposal.md`, echoes the
   answers the run printed, and runs once.
2. **`run --from 5` and `run --from 6` stop at the phase 6 approval.**
3. **Check one step instead of the whole chain**: after a change to openings or shading only, `bim2osm schema
   <copy>` + `bim2osm audit <copy>` on `99-work/05-compile` (2–3 min) before a full run.
   A compile is reproducible: an unchanged `building.osm` sha256 means an unchanged model, and a different one means
   a real change (`references/usage.md`, reproducible compile).
4. **Open each IFC once** per question round and keep what was read in `99-work/agent/` (an 80 MB IFC takes 1–2 min
   to open).
5. **Before handing over phase 6, look at the model like the modeller will**: the 3D views of the model report (shades
   inside or touching a space, glazing hidden, shades far from the building).
6. A compiler defect found by the audit is fixed in the code (with a test) and the fix is checked on the compile copy
   with `schema` + `audit`, not with a new full run.
7. **Wait for a long command by its own completion, never with `pgrep -f "<its command line>"`**: the waiting loop
   carries the same text in its own command line and never ends. Run the command in the background and let its completion notify, or wait on its PID.

### Phases 5 and 6 on the IFC route

After "Approve storey" on every storey of the rooms editor and the phase 4 approval, `bim2osm run <project> --from 5`
(format 0: `bim2osm run <project> --integrate <project>-editor`) does phase 5 (openings and building shading from the IFC,
site neighbours from Overture Maps; space types and names from the approved programme, zones by attributes, see
above) and phase 6 (compile, audit, lists, sheets, report, delivery with manifest), and stops at the phase 6
approval. All rules live in project.json (`references/usage.md`); nothing is a per-project script. The approvals stay: the modeller
approves phase 5 (facades, WWR, shading, table space → type → zone) and phase 6 (sheets, report), usually in one message
(`bim2osm approve <p> 5 6`); a correction changes project.json or the editor session and the same command
regenerates everything.

---

## 8. Project folders (format 2)

Written by the CLI for a project created with `bim2osm ingest` (`project.json → "layout": 2`), in the workspace
(`<workspace>/projects/<name>`: `~/bim2osm-workspace` by default, `BIM2OSM_WORKSPACE`, or `bim2osm workspace init
[path]`; a bare name in any command resolves there). Folders are numbered with the phase number; revisions are `rev-01`, `rev-02`….
Detail and file-by-file inventory: `docs/guide/project-folder.md`.

```
README.md                  state per phase, what is missing, how to resume (bim2osm writes it)
00-inputs/                 ifc/ dwg/ pdf/ weather/ context/ reference/ + sha256sums.txt + inventory.md
01-open_project/           review.html, project_summary.pdf; verification/project-card.yaml
02-read_building/          programme.xlsx/.csv, room-types.csv, <l>-rooms.png; verification/registers.yaml, …
03-outlines_verticals/     <l>-outline.png, outlines.csv
04-rooms/                  <l>-rooms.png, rooms-vs-programme.csv
05-openings_shading_zones/ facades.png, site.png, openings-source.csv, spaces.csv, <l>-spacetypes.png
06-model/                  01-<name>.osm … 07-<name>-model_report.pdf; verification/ audit.md, mapping.csv, manifest.json
98-log/                    state.yaml (approvals + hashes), timing.jsonl (CLI, editors), timing.md (agent), editor-feedback/
99-work/                   for the code and the agent: project.json (the agent writes it), 01-open_project/, 02-plans/ and
                           03-schema/ (normalised plan, energy schema), 05-compile/, 06-model_report/, agent/; DXF, editor sessions, E+ runs
```

File names: lower case (`<l>` = storey code in lower case, e.g. `n00-rooms.png`); the files a person reviews on
top of a phase folder, the machine's (JSON, YAML, Markdown, manifest) in its `verification/`; phase 6 numbered in
reading order. `98-log/state.yaml` keys the approvals `phase-1` … `phase-6`.

**Older projects.** Format 1 (`"layout": 1`: unnumbered folders, `inputs/`, `log/`, `_work/`, revisions `r1`…) is
converted with `bim2osm migrate <p> [--dry-run] [--to-workspace]`; approved files keep their hashes, so no approval
goes stale. Format 0 (no `"layout"` key: `work/`, `method/`, `delivery/`) is legacy: it keeps working and is never
migrated.

In every phase folder: the approved current files and `review.md` on top; `revisions/rev-<k>/` below with the
package as delivered, `feedback.yaml` (the agent transcribes chat feedback there) and, for editor phases,
`session.json`. Resume: `bim2osm status <p>`, then `bim2osm run <p> --from <n>` (runs it and the next ones
up to the first approval or editor; earlier phases must be approved; approved later ones become stale).
