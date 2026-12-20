# Command guide

This page explains how each command works, what it writes and which `project.json` keys change its behaviour. The
option list of each command is in the [CLI reference](reference/cli.md) and in `bim2osm <command> --help`.

A project is a folder with a `project.json`. Projects live in a **workspace**, never in the tool's repository:
`~/bim2osm-workspace` by default, `BIM2OSM_WORKSPACE` overrides it, and `bim2osm workspace init [path]` creates one and
records it in `~/.config/bim2osm/config.yaml` (`bim2osm workspace list` shows its projects, `bim2osm workspace where`
prints its path). A bare project name in any command is `<workspace>/projects/<name>`; a path (`./x`, `/abs/x`) also
works. Every `<project>` below is either, e.g. `vtt-office-helsinki-pkg`. Inputs are copied to `<project>/00-inputs/`
with a `sha256sums.txt` per type folder; originals are never modified.

The commands are written as `bim2osm …` (the tool installed as a command). From a clone of the repository, prefix them
with `uv run`.

## Project folders and resuming

A project created with `bim2osm ingest` on a new folder has one numbered folder per phase of the workflow
(`project.json → "layout": 2`), listed in working order by any file browser, so a modeller who does not know the
method finds everything and can resume from any step. The workflow has six phases, each closed by an approval (a
gate): 1 Open the project, 2 Read the building, 3 Fix outlines and verticals, 4 Draw the rooms, 5 Define openings,
shading and zones, 6 Compile, audit and deliver. Inventory of every file: [Project folder](guide/project-folder.md).

```
<project>/
  README.md                  state per phase, what is missing, how to resume (written by bim2osm)
  00-inputs/                 ifc/ dwg/ pdf/ weather/ context/ reference/, each with sha256sums.txt; inventory.md/.json
  01-open_project/           project-card.yaml, project_summary.pdf
  02-read_building/          programme.xlsx/.csv, room-types.csv, <l>-rooms.png; verification/ registers.yaml, checks…
  03-outlines_verticals/     review.html, <l>-outline.png, outlines.csv
  04-rooms/                  <l>-rooms.png (proposal | approved), rooms-vs-programme.csv
  05-openings_shading_zones/ facades.png, site.png, openings-source.csv, shading-source.json, spaces.csv,
                             <l>-spacetypes.png
  06-model/                  01-<p>.osm, 02-<p>-verification_report.pdf, 03-<p>-3d_viewer.html, 04-<p>-plans.pdf,
                             05-<p>-tables.xlsx, 06-<p>-weather.epw, 07-<p>-model_report.pdf (+ g1-NN.png if G1
                             failed); verification/ audit.md, mapping.csv, thermal-register.csv/.json
  98-log/                    state.yaml (gates, hashes), timing.jsonl (CLI, editors), timing.md (agent),
                             editor-feedback/ (exports of the editors)
  99-work/                   for the code and the agent: project.json (configuration, the agent writes it),
                             01-open_project/ (dossier data), 02-plans/ (normalised plans, ifcplan/),
                             03-schema/ (energy schema, compiled building.osm, editor sessions), 05-compile/ (the
                             copy the full compile runs on), 06-model_report/ (cache), agent/ (programme-notes.yaml,
                             dossier.yaml, report.yaml)
```

Folder names are lower case and numbered with the phase number; no one-letter names. File names are lower case
(`<l>` = the storey code in lower case: `n00-rooms.png`). In each phase folder the files a person reviews are on top
and the machine's (manifest, JSON, YAML, Markdown) are in `verification/`. `<p>` = the project's name (`project.json →
name`).

Revisions are zero-padded: `revisions/rev-01`, `rev-02`…

In every phase folder the files on top are the **approved** package plus `review.md`. Each delivered package is in
`revisions/rev-<k>/` with its `verification/manifest.json`, `feedback.yaml` (the agent transcribes the modeller's
answer there) and, for the editor gates, `session.json`.

### Running and approving phases

| Command | What it does |
|---|---|
| `bim2osm ingest <project> <files…>` | creates the project on a new folder, copies the files to `00-inputs/<type>/` (`.epw/.ddy/.stat` → `weather/`, `.osm/.csv/.xlsx` → `reference/`), writes README. A `.rvt` is refused: export an IFC from Revit |
| `bim2osm status <project>` | state of each phase (approved, in review, stale, off, not started); rewrites `README.md` |
| `bim2osm run <project> --from <phase>` | runs that phase and the next ones up to the first gate or editor (below); every earlier active phase must be approved; approved later ones are marked stale (their folder stays until approved again). Takes the phase number `1`–`6` or the folder name (`04-rooms`). `run` without `--from` = `--from 5` |
| `bim2osm approve <project> <phase>…` | copies the latest revision of each phase on top of its folder, records hashes in `98-log/state.yaml` (keys `phase-1` … `phase-6`), rewrites README. `--with-corrections` for that disposition. Phases 5 and 6 come from one compile: `approve <project> 5 6` |

| `--from` | Runs | Stops at |
|---|---|---|
| `1` | `dossier` (reads the card draft in `01-open_project/revisions/rev-<k>/project-card.yaml`) | gate of phase 1 |
| `2` | `ifcplan` (IFC) → `normalize` → `programme`. Needs `ifcplan.ifc` (the IFC of the plan set, `00-inputs/ifc/<file>.ifc`) or, on a PDF route, `pdf` (with its `views`); `ifcplan` runs only when `ifcplan.ifc` is set (a PDF route may keep an `ifcplan` block without it); without either it stops before anything is written: `--from 2: project.json has no ifcplan.ifc … nor pdf: set ifcplan.ifc to 00-inputs/ifc/<file>.ifc …` (exit 1; `normalize` alone says the same) | gate of phase 2 (plan normalisation + programme) |
| `3` | `schema` (the first model: one volume per storey, with the frozen outlines if any), then a revision with only `review.html`: the proposal the editor opens with (an untouched editor session starts again from it; `approve 3` refuses it) | read the page, then the editor, tab 1 (`board`): **Close phase 3** freezes the outlines, compiles the first model, delivers the phase 3 package, approves the gate and proposes the rooms (or `board --stage outline --freeze-outlines` + `approve 3`) |
| `4` | `rooms --level` for every level without a proposal, then the lines aligned between storeys (never while an editor session exists; Close phase 3 does both), then a revision with only `review.html`: the rooms the editor opens with (`approve 4` refuses it) | read the page, then the editor, tab 2 (`board`): **Close phase 4** integrates into `99-work/05-compile/`, delivers the phase 4 package and approves the gate (or `board --integrate` (no target) + `approve 4`) |
| `5` | integrate → **phase 5 proposal** (below; with open questions it stops here, before the compile) → `schema` (the full compile) → `audit` (G9/G10 run `envelope-check`) → `lists` → `sheets` → `report` (the verification report, `02-<p>-verification_report.pdf`; not the model report) → `deliver` | the questions of the proposal (phase 5 `revisions/rev-<k>/review.html`), or the gates of phases 5 and 6 |
| `6` | `audit` → … → `deliver` on the compile already in `99-work/05-compile/` (it does not compile: after any change to phases 3–5, to `project.json` or to a hand-edit patch, use `--from 5`) | gate of phase 6 |

`project.json → activation` (`room_to_space`, `openings_shading`, `zones`) switches the optional blocks.
`room_to_space: true` stops `programme` and `rooms` with "not built yet". The programme the later steps read is the
approved `02-read_building/programme.csv` unless `space_types.from_programme.programme` names another. Spaces are
named and typed by the approved programme by default (`space_types.from_programme` absent = `{}`); `null` switches it
off.

**Any source.** IFC first. A PDF route sets `views` by hand and starts at `normalize`. A DWG is listed by `ingest` but
not read: convert it to DXF (LibreDWG's `dwg2dxf`) and use the `silhouette` / `polygon` routes, or a PDF of its plans.
Only the plan normalisation inside phase 2 changes; folders and deliverables are the same.

The plan normalisation writes `<L>-check.png` per storey. `deliver` names the files from `project.json → name` and
removes what the previous delivery wrote, so two OSMs of one project (e.g. `<name>.osm` and `<name>-editor.osm`) never
lie side by side.

### Review page

Every gate without an editor (phases 1, 2, 5 and 6) also writes `revisions/rev-<k>/review.html` (`bim2osm.review_page`,
one template):

- **Start · results**: building context first (a few lines from the sources, apartments, views of the model), then
  figures and tables.
- **1 Rooms**: plan per storey with the rooms labelled inside over the drawing, opacity of the room fill (0 = only
  outlines and labels), north, 10 m scale, apartment outlines, areas without IFC space hatched; list with approve /
  change / reject + comment per room, filters, card on click. Decisions on rooms: change the type of one or several,
  same volume, not a room, the IFC spaces left out on demand ("Discarded (n): not rooms"), a room is missing here.
- **2 Room types**: definition, rooms, area, share, your call.
- **3 Questions**: no option preselected; the recommended one is marked. The export holds an `answer` only for a
  question you chose an option for; a comment typed on an untouched question exports as `action: comment`; the summary
  of step 5 names the unanswered questions (with `approve_rest: true` the recommended option applies to them).
- **4 Assumptions**: H-, G-, D-, carry, with your call.
- **5 Send**: summary, Export feedback → `feedback.yaml` keyed by IDs, or Copy.

Steps without content are left out. The page is one self-contained file (no network); marks survive a reload (browser
storage). Style and script: `review_page.css`, `review_page.js`; colours and controls of every page are in
`ui_tokens.css`, so the review pages look like the editor. Rooms: Ctrl or Shift click (plan), checkbox or Ctrl click
(list) select several; **Your decisions** lists what was marked, with *remove*. The actions written to `feedback.yaml`
are in `skills/bim2osm/references/human-agent.md`. Numbers in tables and KPIs are shown with 2 decimals (lists of
coordinates too; values below 0.01 keep 3 significant digits, e.g. an infiltration rate); text cells are left as
written.

**Language:** English; `project.json → "ui_language": "es"` gives the pages in Spanish (`src/bim2osm/ui_strings/<lang>.json`,
English for a missing key). Data, ids, keys and actions are never translated.

### Status and timing log

```
bim2osm status <project>   # one line per phase: "Phase 2 · Read the building   approved (rev-05)"; rewrites README.md
```

`bim2osm run` and `bim2osm board` (the editor server) append one JSON line per execution to `98-log/timing.jsonl`:
`command`, `start`, `end`, `seconds`; `run` adds `to`, `target`, the seconds of each step and the exit code; the editor
adds `stage`, the `steps` made in that session and `active_seconds` (gaps from the start to each step, each capped at
5 min: a longer pause is idle). `status` reads the `gates` of `98-log/state.yaml` (`approved` and
`approved-with-corrections` → ok, `rework-required` → rework, `not activated …` → off; revisions in brackets). A
hand-written `state.yaml` that is not valid YAML is not fatal: the `gates` block is read alone and a note says so
(e.g. a stray character on line 5).

## Phase 1: open the project

### Ingest

```
bim2osm ingest <project> ~/Downloads/model.ifc plans.pdf [--force]
bim2osm ingest <project> --reference ~/Downloads/mep-docs HVAC.ifc    # files or folders, any extension
bim2osm ingest <project> --remove weather/old.epw reference/mep-docs  # paths relative to 00-inputs/
```

Each file is copied to `00-inputs/<type>/` (`ifc`, `dwg`, `dxf`, `pdf`, `weather`, `context`, `reference`, `other`). Its
hash goes to `00-inputs/<type>/sha256sums.txt` (`sha256sum -c` format) and `00-inputs/inventory.md` (+ `inventory.json`)
is rewritten with one row per file: type, size, short sha256 and what was measured (IFC: schema, authoring application,
length unit, storeys, IfcSpace, IfcWindow, IfcDoor; DXF: units, layers, entities; PDF: pages and how many are vector;
DWG: listed only). The original is never modified. An input already there with another hash is refused without
`--force`. Files go before the options (`--reference` and `--remove` take every path after them).

- `--reference <file-or-dir>…` copies to `00-inputs/reference/` whatever the extension: a file by its name, a folder
  recursively under its own name keeping its relative paths (`00-inputs/reference/mep-docs/hvac/x.pdf`). Each file gets
  its line in `00-inputs/reference/sha256sums.txt` and its inventory row; nothing there is read as the building IFC (an
  MEP IFC goes here, not to `00-inputs/ifc/`). Symlinks inside a reference folder are not followed: they are listed as
  skipped in a note. Two sources of one call that would land on the same path with different content are refused (as is
  an existing entry with another hash) unless `--force`, then the last one wins.
- `--remove <path>…` takes an input out: the path is relative to `00-inputs/` (a leading `00-inputs/` is accepted; a
  folder = every file under it); a path outside `00-inputs/` is refused. The file is **moved**, not deleted, to
  `99-work/removed-inputs/<same path>` (a second removal of the same path gets a `.1` suffix), its `sha256sums.txt` line
  is dropped (an emptied `sha256sums.txt` and emptied folders go too), and `inventory.md`/`.json` and `README.md` are
  rewritten. Each removal is printed; if `project.json` still names the file, a note says so. A removed input is no
  longer checked for changes, so it is not reported as missing. The path is taken as written: a symlink is moved as a
  link, never its target; a file listed by two `sha256sums.txt` loses every line that names it. One call validates every
  removal and every source first (nothing is touched if one is wrong), then removes, then copies; if a copy fails
  midway, `sha256sums.txt`, inventory and README are still rewritten for what was done, it is printed, and the exit code
  is 1.
- **Site checks** (every `ingest`, never fatal): for the IFCs in `00-inputs/ifc/` that declare an IfcSite reference
  latitude/longitude, a `WARNING` when two points are more than 1 km apart (haversine; both files, both points and the
  distance), and when a point lies outside the area of use of the projected CRS its IFC declares (`IfcProjectedCRS`
  name, then description, in IFC4; `ePSet_ProjectedCRS` on IfcProject/IfcSite in IFC2X3; read with pyproj). A CRS pyproj
  does not know is reported as "not recognised". The warnings are printed, listed under "Site checks" in
  `inventory.md` and stored per file as `site_checks` in `inventory.json`. Two exports of the same building may carry
  different IfcSite points: the project card says which file gives the site.

Every load of a project re-checks all `00-inputs/*/sha256sums.txt` (files whose size and modification time did not
change are not hashed again; cache `99-work/inputs-hash-cache.json`) and prints `WARNING input changed: …`; `bim2osm run`
stops.

### Phase 1 dossier

```
bim2osm dossier <project> [--out DIR]   # dossier.json (data) + review.html + project_summary.pdf (2 A4 pages)
bim2osm run <project> --from 1          # the same, PDF next to the card draft in 01-open_project/revisions/rev-<k>/
```

Phase 1 shows only what exists at that moment of a real project: what was received, what was declared, the location
and the climate. The drawings are shown as received; nothing is measured or interpreted from them (that is phase 2).

**`project_summary.pdf`** is the record, with nothing to answer. Page 1: the building, the five points with their
origin, what stays open. Page 2: the building in detail, what is agreed, documents received, licence.
`bim2osm approve <project> 1` writes it again as *Approved starting point* with the date; until then it says *Proposed*.

**Closing phase 1.** `approve <project> 1` checks first, and stops with the list of reasons and nothing written when:
the IFC, its unit or the coordinates are missing; one of the five points has no value or no provenance; the source is
not in `inventory.json`, or several IFCs were received and neither `sources` nor its `candidates` names one;
`activation.room_to_space` is on (not built); a question without `recommended` has no answer; or `feedback.yaml` of
the revision carries a correction. A correction to one of the five points always needs a new revision; a comment to
another item, or a general one, also passes with `--with-corrections`. Texts like "ok" are not corrections. Then it
writes in `project.json`, from the card: `ifcplan.ifc`, `epw`, `site` (`lat`, `lon`, `address`) and `activation`, and
prints each value that changed.

`run --from 1` writes the last revision again while nobody answered it. Once it is approved or has `feedback.yaml`, it
opens the next one with a copy of its card, to be corrected there. `--out DIR` is a preview: nothing is delivered.

**`review.html` of phase 1** opens with **The building**: a complete first description for a modeller who does not
know the project yet, covering everything that will weigh on the model. Order: what it is, key figures, main façade,
the storeys, the drawings as received (click to enlarge), nine aspects, what is still open. The step **Decisions**
follows, with the five points to confirm (source, location, climate, purpose, extent of the model) and the register.
An empty box confirms; a text goes to `feedback.yaml` with the id `source`, `location`, `weather`, `purpose` or
`boundary`.

The agent writes the block `building` of `99-work/agent/dossier.yaml` from the documents received, only with what they
state:

| Key | Content |
|---|---|
| `lead` | Two to four sentences: what the building is |
| `glance` | `[value, label]` pairs, about six |
| `images` | `file` (under `00-inputs`, with or without that prefix), `page`, `crop` (x0, y0, x1, y1 as fractions of the sheet), `caption`, `wide: true` for the main façade. PDF or image; shown, never measured |
| `storeys` | `name`, `floor` (level, m), `area` (number only: the heading says m²), `uses`, from the top down |
| `conditioning` | one row per part whose answer is not obvious (technical rooms, stairs, storage, shelter, sauna, car park) and one for the ordinary rooms: `part`, `envelope` (`inside`, `outside`, `not_stated`), `system` (`heated`, `cooled`, `ventilated`, `none`, `not_stated`: the strongest the documents state), `note`, `src`. Two different facts: a storage room can be inside the envelope and have no heating. The run warns when it is missing |
| `aspects` | `id`, `facts` (short sentences), `src`, optional `bars` (`title`, `rows: [[label, number]]`) |

The nine aspects are the same in every project: `site`, `form`, `use`, `openings`, `envelope`, `shading`, `systems`,
`electrical`, `operation`. One without an entry is shown as not described by the documents, so nothing is left out in
silence; another `id`, or a drawing that is not in `00-inputs`, stops the command. Why each aspect matters for the
model, and in which phase, is fixed text of the program. Each `gap` or `assumption` of `register` gives one notice
(`retake_at: "phase 2"` = settled in that phase; `scenario` = needed later, by the energy model).

The origin of each point is its `provenance` in the card: `sources[].provenance` for the source, `location`, `purpose`
and `boundary` their own. When a file and a person give the same value, write both (`"read (IFC); same in the brief"`).
The climate takes it from the note at the end of `standards.climate_zone` (`"6A (read: climate table)"`), or says that
it was read from the weather file. The source shown is the first IFC of `sources`; the weather file is the `.epw` listed
there, or the one received.

`ideal` says which documents were received: one entry per key, `status` = `received`, `partial`, `pending`, `unknown`
or `na`, and a short `note`. Without an entry the page can only say what the inventory shows, and calls the rest not
received; the command warns. Keys: `brief`, `plans`, `sections`, `site`, `areas`, `functions`, `openings`, `specs`,
`mep`, `previous`, `weather`.

`register` is the phase 1 register (there is no `registers.yaml` in this phase):

```yaml
register:
  - {id: Q-01, kind: question, text: "Is the car park part of the model?", recommended: A,
     options: [{key: A, label: "Yes, unheated", consequence: "…"}, {key: B, label: "No, only shade", consequence: "…"}]}
  - {id: D-01, kind: decision, text: "…", by: default}        # by: modeller, or client (its brief settles it) → "Already agreed"; default → "Proposed by default"
  - {id: G-01, kind: gap, text: "…", retake_at: "phase 2"}     # or assumption, with an H- id; never both for the same thing
```

Write each question and each `gap` in one line: they go to page 1 of the summary, which has two pages. The command
makes the main drawing smaller to keep them, and warns when it still does not fit. It also prints, as `WARNING to close
the phase: …`, everything that `approve` would refuse. A question answered with another option than the recommended one
changes the card: new revision.

Read from: the card draft (`01-open_project/revisions/rev-<k>/project-card.yaml`, moved to its `verification/` by the
first run: correct it there and run again); `project.json` (weather file); `00-inputs/inventory.json` written by
`bim2osm ingest` (IFC: storeys with their elevation in metres, IfcSite lat/lon, address and CRS; EPW: station,
coordinates, elevation, HDD18/CDD18, monthly means; STAT: ASHRAE climate zone and Köppen). What no file holds the agent
writes in `99-work/agent/dossier.yaml`: `banner`, `rows: {<section>: [{label, value, prov, src}]}`,
`ideal: {brief|plans|sections|site|areas|functions|openings|specs|mep|previous|weather: {status, note}}`, `register`
(above), `gate: {open: [ids], decided: [ids]}` (data only, not shown), `changes: [..]`, `next_steps: [..]`. Drawn with
PyMuPDF (`insert_htmlbox` and vector shapes, `bim2osm.dossier_pdf`), no browser.

## Phase 2: read the building

Phase 2 normalises the plans (one plan per storey in `99-work/02-plans/`) and reads the programme of rooms. From an IFC,
`ifcplan` first draws a vector plan set the PDF chain reads; from a vector PDF, `normalize` reads the PDF directly.

### From an IFC: plan set (`ifcplan`)

```
bim2osm ifcplan <project>    # 99-work/02-plans/ifcplan/plans.pdf (one section per storey, vector),
                             # spaces.json (IfcSpace programme), ifcplan.json; project.json updated
bim2osm normalize <project>  # then the PDF chain below, unchanged
```

`project.json` → `"ifcplan"`:

- `ifc`, `ifc_sha256`;
- `levels`: level code → IfcBuildingStorey, bottom up. Absent: every storey by elevation, `N00` the one nearest z 0,
  `N01`… above, `NS1`… below; storeys with nothing cut at +`cut_m` (parapet, roof or sea-level reference storeys) are
  left out; written back with `levels_source` naming the storeys left out (a proposal to check; repeated storey names
  stop it; levels set by hand with an empty storey stop naming it);
- `ground_storey`: the IfcBuildingStorey that is the ground floor (`N00`, z 0 of the model). Needed when the storeys
  carry absolute elevations (a "Sea level" storey at 0, the basement at +49 m): without it `N00` is the storey nearest
  z 0 and, once the empty storeys are left out, z 0 falls in the basement;
- `top_height`: `"roof_slab"` = the top storey height is the top face of the largest roof element above the top floor
  that covers at least half of its outline, minus the storey elevation (the exterior face of the envelope, like the
  top-of-slab heights below it). Roof elements: IfcSlab with PredefinedType ROOF, an IfcRoof with a body of its own (a
  representation identified `Body`; a `FootPrint` or `Box` alone is not one) and, for an IfcRoof without it, the
  IfcSlab parts it aggregates (a Revit IFC2x3 roof, whatever the slab type; the mullions and panels of a sloped glazing
  are not candidates). `heights_source` names the element and its class (e.g. `top of IfcRoof <name> (+11.802 m,
  1592 m2)`). Without the key, or without such an element (warned), the height of the storey below;
- `cut_m` (1.2), `scale` (100);
- `rotation_deg`: `null` = measured from the walls of every level (dominant direction); the north is kept in
  `north_axis`;
- `room_exclude`: regex on `Name | LongName | ObjectType` (joined with ` | `, so anchor a word with `(^|\| )`), for
  IfcSpace that are not rooms (area objects, tenant zones, whole-apartment zones, turning circles, small risers).
  Absent: nothing excluded by name. Read first, before the space boundaries;
- **helper spaces from the space boundaries**: when the IFC has `IfcRelSpaceBoundary` (or a subclass), a space with
  none whose footprint lies on spaces of the same storey that have them (at least `boundary_overlap`, 0.5) is proposed
  as not a room: `kind: "excluded"`, `excluded_by: "space_boundaries"` and `boundary_overlap` in `spaces.json`, one
  `WARNING` with the counts per storey and the names. It covers area objects, turning circles, volumes, tenant and
  apartment zones; chases, shafts and risers usually do have boundaries, so they still need `room_exclude`, and so does
  a helper drawn on another storey than its rooms. With no boundaries but less overlap the space stays a room, with a
  `WARNING`. `vertical` spaces and spaces without footprint are not touched. The excluded ones do not enter the building
  outline;
- **small ducts** (`absorb`: `{match, max_m2}`, default shafts, chases and electrical risers under 4 m²; `false` = off):
  each one goes to the largest room it touches: `excluded_by: "absorbed"`, `absorbed_by` (guid of that room) and a
  `WARNING` with the counts. The programme adds its area to that room (column `absorbed`), phase 4 gives its floor to
  the neighbours. Never stairs or lifts; one beside no larger room stays a room, with a `WARNING`; `room_keep` rescues;
- **helper spaces from the overlap** (IFC with no `IfcRelSpaceBoundary` at all, e.g. IFC2x3 CoordinationView): a room
  whose footprint lies (at least `boundary_overlap`, 0.5) on the union of the other spaces of its storey (rooms and
  `vertical` ones) that are each smaller than it is proposed the same way, with `excluded_by: "overlap"` and its own
  `WARNING` (department, zone and area objects drawn over the rooms). The helper is the larger object, so a room inside a
  larger space is never excluded by it. Two spaces of the same size (areas within 0.5 %) lying on each other are both
  kept, with a `WARNING` (duplicates). A hall drawn with the rooms inside it as holes does not lie on them and stays; a
  hall drawn over the rooms inside it is proposed only when they cover at least half of it (check the list, `room_keep`
  rescues it);
- `room_keep`: regex on the same text as `room_exclude`; spaces the two rules above never exclude (`room_exclude` still
  does). `boundary_filter: false` turns both off;
- `vertical`: regex on LongName, for stairs and lifts drawn as fixed vertical elements. Absent: none (a space without
  LongName is a room);
- `why`.

How the plan set is built:

- The drawing comes only from the building elements cut at floor + `cut_m`.
- IfcSpace objects are data: the programme and a second source.
- Stroke widths (pt) tell the element classes apart for the PDF chain: outline 3.0 (`outline_widths`), vertical
  elements 2.0 (`vertical_widths`), walls 0.5, curtain walls 0.43, windows 0.35, doors 0.25, columns 0.7, IfcSpace
  outlines 0.15 (every width more than the 0.06 pt read tolerance from the others). `rooms.widths` (the partitions of the
  phase 4 proposal) is `[0.5, 0.43]`: walls and curtain walls, so an interior glazed partition (a storefront between
  cafeteria and lobby) separates rooms. A `rooms.widths` of exactly `[0.5]` is rewritten as `[0.5, 0.43]` on the next
  run; any other value is a decision and is kept (leave curtain walls out with `[0.5]` plus any other width, e.g.
  `[0.5, 0.7]`, or per level in `rooms.by_level`).
- Doorways: each IfcDoor is drawn at 0.25 pt together with the IfcOpeningElement it fills (`IfcRelFillsElement`), which
  spans the doorway even when the leaves are drawn open. `ifcplan` also writes `rooms.door_widths: [0.25]` (when absent;
  a hand value is kept). With it, `rooms` reads the drawn door strokes and bridges a gap between two collinear pieces of
  a partition (wall or curtain wall) when a door lies in it (its strokes within 0.25 m of the gap cover at least half of
  it), whatever its width (a 1.8 m double door in a storefront), up to `rooms.door_max_m` (4.0 m). A gap without a door
  keeps the `rooms.door_m` rule (1.4 m). Walls drawn as closed rings are read face by face, so the result does not
  depend on where a ring starts. Doors are never partitions. PDF-route projects have no `door_widths`: only `door_m`.
- `spaces.json` holds per space `area` (the IFC area, holes subtracted) and `polygon` (exterior ring only; holes are not
  saved).
- `project.json` keys that are decisions (`north_axis`, `levels`, `heights`, `base_floor`) are written only when absent,
  each with its `*_source`, and every proposal is printed as a `WARNING` (also in `ifcplan.json` → `warnings`).
  Proposals: `ifcplan.levels` (above); `base_floor` = `N00`, else the lowest level (z 0 of the model, storeys below go
  under grade); heights from the storey elevations, the **top storey = the height of the one below** (`heights_source`
  says so; check it on the roof slabs; a single level stays null and `schema` stops naming it); `north_axis` from
  TrueNorth and the measured rotation; the helper spaces proposed as not rooms (above; `excluded_by` in `spaces.json`).
  A `north_axis` already in `project.json` is kept; if it differs from the measured one by more than 0.5° `ifcplan`
  warns (delete the key to take the measured one).
- `schema` stops naming the level when a height is null or ≤ 0 (two storeys at one elevation).

### From a vector PDF: normalized plan (`normalize`)

```
bim2osm normalize <project>              # 99-work/02-plans/<level>.dxf, levels.json, <level>-check.png (PDF + extraction)
bim2osm schema <project> --simulate      # 99-work/03-schema/<level>.dxf (B2O_ENVELOPE / B2O_EXTRA / B2O_VERTICAL),
                                         #   <level>-check.png, 99-work/03-schema/building.osm + EnergyPlus,
                                         #   per-level comparison with reference_osm
```

Each `normalize` run also writes `<level>-review.png`: source PDF beside the proposed envelope in red with a white
outline for contrast. The agent inspects this PNG before presenting it; the modeller reviews it before the next
geometry step. A footprint review alone does not complete the plan normalisation.

project.json keys: `pdf`, `views` (per level: `bbox_pt` on the sheet and `scale`), `outline_widths`, `reference_width`
(a reference drawn in every view, e.g. the site boundary), `align_to` (base level), `area_table` (informative second
source), `levels` (bottom-up, with `height`), `base_floor` (z = 0), `include_labels` (separate labelled areas to model
as volumes), `schema` (tolerances), `epw`.

- For interrupted facades that cannot be selected by stroke width, a view can declare
  `outline_trace: {"segments": [{"path": 0, "item": 0}, ...], "why": "..."}`: ordered straight facade fragments from
  `page.get_drawings()` are extended to adjacent-line intersections. This is a human-review draft, not automatic wall
  recognition. Keep `pdf_sha256` in the project configuration to reject changed source files before reusing these
  indices. The trace produces only a footprint; source wall cleanup, vertical elements, scale verification and north
  still need separate evidence before the plan normalisation can be considered complete.
- Optional view `origin_pt: [x, y]` sets the local origin in PDF points (PDF y is downward). Explicit `origin_pt` with
  `align_to: false` on that view keeps the measured registration instead of refining translation to the base footprint.
- Each view can override the zero-based `page` (otherwise the project page is used throughout normalize, rooms,
  openings and PDF review rendering).
- `overlays: ["BASE", "UPPER"]` writes `<level>-overlay.png` with neighbouring contours clipped to the current view, in
  the common model frame. This does not change either contour.
- For straight-edged filled roof drawings, `outline_fill: {"color": [r,g,b], "component": 0, "min_area_m2": 1, "why":
  "..."}` selects a connected component by decreasing area, without closing gaps or simplifying. Fill-rule cutouts are
  kept in `outline_holes` and DXF `A_HOLES`; their physical function requires review. `kind: "roof_projection"` records
  interpretation metadata; such views must not be added to the schema's storey list as occupied floors.

### Phase 2 programme: `bim2osm programme`

```
bim2osm programme <project> [--rev rev-02] [--out DIR] [--no-images]
# Phase 2 rev-02: 203 rooms (10 derived), 114 excluded (all with reason), 23 room types, 0 unknown
# net 6904.3 m², useful 6852.6 m²; markers inside: ok; review needed: 53; questions 6, carry 9
# NS1 35 · N00 41 · N01 35 · N02 39 · N03 39 · N04 14   -> <project>/02-read_building/revisions/rev-02
```

Reads `99-work/02-plans/ifcplan/spaces.json` + `ifcplan.json` (and `99-work/02-plans/levels.json` for the outline
column, if present). Writes `02-read_building/revisions/rev-<k>/` (next free revision): `programme.csv` (the columns of
`skills/bim2osm/templates/programme.csv`), `programme.xlsx` (programme, storeys, room types, excluded), `room-types.csv`,
`registers.yaml`, `excluded.json`, `checks.json` (with the per-storey reconciliation), `<level>-rooms.png` (rooms over
the normalised plan by type, marker, red dashed = review needed), `review.html` (the review page with feedback),
`manifest.json`. The columns `apartment`, `use_code`, `use`, `merged_from` appear only when `apartments`, `merge` or
`occupancy_codes` is set. `checks.json → unassigned_areas`: floor inside the outline with no IfcSpace (≥ 1.5 m², e.g. a
corridor the model did not draw), hatched on the plans and listed for phase 4. Exit 1 when a check fails (unknown
LongName, exclusion without reason, marker outside its room, type without definition, register rules), with the list
printed.

Generic, in code: rooms ordered verticals first then by Name, IDs `R-<level>-NN`, derived rooms appended last; useful
area = IfcSpace area; net = exterior ring minus the rooms inside it (and minus a `source: polygon` derived room drawn
inside it, which also leaves the host's useful area); marker in pt on `plans.pdf`. Phase 3 prints a warning and starts
from the verticals of the energy schema when the programme cannot be read (e.g. an invalid `derived` entry).

Judgement, proposed by the agent and approved at the gate:

| Where | Key | What |
|---|---|---|
| `project.json` `programme` | `types` | IFC LongName → room type, or `{type, envelope: outside, assumed: true}` (`assumed` → provenance `read (+H)`) |
| | `rooms` | IFC Name → type, wins over `types` |
| | `names` | `{"<name in the programme>": "<name in the model>"}`: a room called otherwise than in the IFC (its `name` stays as evidence) |
| | `definitions` | one short definition per room type |
| | `exclude_reasons` | `[{match, reason}]`, regex on `Name \| LongName \| ObjectType` (the `ifcplan.room_exclude` text); `reason` may use `{name} {long_name} {long_name_lower} {object_type} {area:.1f}`; the page groups by the text before ` (`, so put what is particular in parentheses. *Which* spaces are excluded stays in `ifcplan` (`room_exclude` and the space boundaries); one excluded by its space boundaries, or by the overlap in an IFC without them, with no matching entry gets a generic reason with its share |
| | `derived` | `[{match, from, to, provenance, note}]`: rooms copied to storeys where the IFC has none (e.g. lifts that the IFC has only on the lowest storey, copied from NS1) |
| | `derived` (polygon) | `{source: "polygon", polygon: [[x, y], ...], to, type, name, provenance, note}` in the same list: a vertical with **no IfcSpace on any storey** (a lift shaft the model only has as walls), drawn at the interior faces of its walls in the plan frame of `spaces.json` (metres, the frame of the rows' polygons). One row per storey in `to`, appended at the end after the copied `from` rooms, whatever the list order (IDs of the read and copied rooms never move): `_kind` vertical (phase 3 takes it as a vertical), type `type`, provenance `derived (no IfcSpace: <provenance>)`, `review: needed` with `note`, net = useful = polygon area. Its area is taken off its **hosts**, every read room it overlaps on that storey (each loses its own part, the floor of its ring less the rooms inside it), even when the host IfcSpace has no hole for it: off its net **and** its useful area (the storey useful total stays the IFC's); each host is exempt from `useful_gt_net` and its description says so (`review: needed`). Errors naming the entry (`programme.derived[i]`): an entry that is not an object, unknown storey in `to`, no `type`, a polygon not valid, not inside the storey outline (`99-work/02-plans/levels.json`), overlapping another polygon entry on a shared storey, or less than 99 % covered by rooms of the storey (a derived room is carved out of rooms) |
| | `area_objects` | regex on LongName of the excluded area objects summed per storey (default `^GFA$`; only one measure of each storey, or the areas add up twice) |
| | `merge` | `{touching_m, except, types: [{labels, type}], why}`: IfcSpaces of a storey with no wall between them (polygons closer than `touching_m`, default 0.03 m) are **one room with all their labels** (phase 2 reading rule: living room + kitchen + hall of an apartment, a room + its kitchenette); `except` (regex) never merges (stairs, lifts); `types` gives the type of a group by its set of LongNames. The same groups seed the phase 4 room proposal (`rooms.seeds: ifc_spaces`), so the merge is decided once |
| | `systems` | `[{match, levels, system, src}]`, first match on `Name \| LongName \| ObjectType`: `heated`, `cooled`, `ventilated`, `none` or `not_stated` (also when nothing matches); columns `system`, `system_source`. Independent of `envelope` |
| | `apartments` | `{match, label}`: zone objects (excluded IfcSpace, regex on `Name \| LongName \| ObjectType`) whose rooms get the apartment label (regex on the zone Name); column `apartment`, outlines on the plans, apartments table |
| | `occupancy_codes` | meaning of `Pset_SpaceOccupancyRequirements.OccupancyType` (read by `ifcplan` into `spaces.json → occupancy_type`); columns `use_code`, `use` |
| `99-work/agent/context.yaml` | `lines`, `source`, `images: [{path, caption}]` | building context shown first on the review page (a few lines from the sources, views of the model) |
| `99-work/agent/programme-notes.yaml` | `review.by_long_name`, `review.by_room` | note per LongName or room number; a note → `review: needed` |
| | `phase1` | `{G-01: {answer, by}}`: the answer to each point phase 1 left with `retake_at: phase 2`, by its id; an id of phase 1 cannot be used for another point |
| | `registers` | gaps, hypotheses, decisions, questions, simplifications, carry; checked: H has `retake_at`, G `covered_by` an H, D has `by`, ≤ 7 Q |

Example (the minimum; `registers` as in `skills/bim2osm/templates/registers.yaml`, room type names as in
`space-types.yaml`):

```json
"programme": {
  "types": {"OFFICE": "Enclosed office", "STORE": "Storage", "PARKING": {"type": "Parking", "envelope": "outside"}},
  "definitions": {"Enclosed office": "Closed office for one to a few people.", "Storage": "Occasional access.", "Parking": "Car park."},
  "exclude_reasons": [{"match": "Turning", "reason": "turning circles ({name})"}],
  "systems": [{"match": "OFFICE", "system": "heated", "src": "HVAC note"}, {"match": "STORE", "system": "ventilated", "src": "air table"}]
}
```
```yaml
# 99-work/agent/programme-notes.yaml
review: {by_long_name: {}, by_room: {"012": "what to check in this room"}}
phase1:
  G-01: {answer: "the answer", by: default}
registers:
  gaps: []
  hypotheses: []
  decisions: []
  questions: []
  simplifications: []
  carry: [{id: C-01, note: "what phase 4 must do", applies_at: phase 4}]
```

Colours: `project.json → space_types.colors` (`{type: [r, g, b]}`); a type without one gets a colour of the palette.

**Closing phase 2**: `approve <project> 2` refuses, naming each reason, when a room has no type, something is left out
without a reason, a point of phase 1 has no answer, a question has no answer, or `feedback.yaml` asks for a change of a
room that the revision does not show yet (apply it and run the phase again). Plain comments pass with
`--with-corrections`. Method: `skills/bim2osm/references/phases.md`.

## Phase 3: fix outlines and verticals

Phase 3 turns the normalised plans into the energy schema (one outline per storey, its vertical elements, own plates)
in `99-work/03-schema/`, compiles the first model (one volume per storey) and lets the modeller correct the outlines and
verticals in tab 1 of the editor.

### Energy schema and the first model (`schema`)

```
bim2osm schema <project>                 # 99-work/03-schema/<level>.dxf, levels.json, building.osm (compile_step)
bim2osm schema <project> --simulate      # + an EnergyPlus run with the project epw
```

**Outlines.** After aligning to the storey below and schematizing, every outline whose plan is in building axes
becomes **rectilinear**: a slanted or chamfered edge becomes an L corner, parallel edges closer than `schema.merge_tol`
(0.35 m) share one coordinate, 1 mm grid; rejected if the area moves more than 2 %; parallel edges take the coordinate
with most length of facade. Then a recess or bump at most 1.0 m deep and 3.0 m wide in the middle of a straight facade
is closed (S03; `schema.jog_depth`, `schema.jog_width`, `"jogs": false` turns it off) and listed in `levels.json →
jogs_removed`. `levels.json` reports `axis_edges_only` per level.

**Own plates.** A storey can carry plates with their own outline and height (an attached car park):
`"plates": {"N00": [{"name": "PARKING", "box": [x0, y0, x1, y1], "height": 3.4, "why": "..."}]}`. The part of the
outline inside `box` becomes its own space of that height in the storey (with the strip up to `merge_tol` the box leaves
along its edge); the rest is the storey's outline. `levels.json` lists it under `plates` and `envelopes["N00-PARKING"]`.

**Frozen outlines.** An outline frozen in the phase 3 editor (`99-work/03-schema/<level>-envelope.json`,
`<level>-<plate>-envelope.json`) replaces the automatic one as it is and is only checked (`edited_checks`: orthogonal,
G6, area against the normalised plan, alignment with the storey below; with plates, storey + plates against the plan).

**`compile_step`** builds the OSM one validated step at a time: `C1` one space per level (the default; the first model
of phase 3), `C2` + each `include_labels` area as its own space on its level, `C4` each room of the approved
`<level>-rooms.dxf` as its own space (rooms with holes allowed; also draws `<level>-osm-rooms.png`, spaces read back
from the OSM with the rooms dashed on top), `C5` = `C4` + windows and doors of `bim2osm openings` (one per space wall;
`osm-facades.png`), `C6` = `C5` + names, stories, space types, zones and site (phase 5). The compile copy
`99-work/05-compile/` compiles with `integrated_step` (default `C6`). Every step checks each OSM space against the
schema (`check_vs_schema` in `99-work/03-schema/levels.json`) and draws `<level>-from-osm.png` from the OSM.

**Room names.** Before compiling rooms (`compile_step` C4 or later), every room name of the rooms DXF must be a valid
OpenStudio/Honeybee identifier (letters, digits, `.`, `_`, `-`; spaces become `_`; ≤ 100 characters; unique in the
building). A bad name (e.g. `CHASE:31` typed in the editor) stops `schema` with the level and the name.

**Exposed horizontal surfaces** (`schema.compile_envelopes`): an exposed floor or roof whose ring is a figure-eight (two
parts touching at a point) becomes one surface per part, same boundary (`exposed_self_touching_split` in the summary);
a keyhole around a hole is not touched here (the convex split keeps the hole). An exposed floor lying exactly
(IoU ≥ 0.999) on an exposed ceiling of another space at the same height is paired as an adjacency
(`coincident_exposed_paired`; audit G4); partial overlaps are left for the audit.

**Drafts before the rooms.** Simple energetic outlines and flat roof proposals can be reviewed before compiling:

```
bim2osm schema <project> --draft-only      # 99-work/03-schema/outline-draft/{outlines.dxf,outlines.json,*-review.png}
bim2osm schema <project> --massing-draft   # 99-work/03-schema/massing-draft/{building.osm,osm-plan.png,osm-axonometric.png}
bim2osm schema <project> --approved-rooms  # 99-work/03-schema/d23-osm/{building.osm, plans/sections, audit.md}
```

The `energy_draft` project setting contains a `why`, an `elements` list and optional `partition_checks` /
`review_groups`. Each element declares a unique `id`, `role` (`envelope`, `floor`, `terrace`, `roof`), `group`, `z_m`,
`why`, and either `source_views` from the normalised plan or a `source_polygon` with `source_why`. `mode: "rectangle"`
uses declared `bounds` or the source bounds; `mode: "round"` rounds the exterior to `grid_m` (default 0.1 m).
`mode: "polygon"` uses a declared `proposed_polygon` and requires `proposal_why`; use it for source-anchored
non-rectangular energetic forms such as a corridor made from two straight bars. Source coverage must exceed
`min_source_coverage` (default 0.8). Partition checks declare a group and target bounds, rejecting overlaps and missing
area before any files are written. Flat elevations and simplification concessions are assumptions unless separately
measured; record their provenance and `height_status` explicitly. Source-fill area is not a gross energetic footprint:
differences are reported and must be interpreted accordingly. `--draft-only` writes a review-only energy-schema
proposal, leaves the normalised plan intact and does not produce an OSM.

After the volumes and their `top_z_m` values have human approval, an explicitly approved `massing_draft` can compile
variable-height coarse volumes before room refinement. `massing_draft` requires `approved_by`, `why` and
`volume_elements`. The compiler revalidates the proposal, preserves each declared floor/top elevation, intersects
partial-height adjacencies and splits non-convex exterior shading surfaces without changing a volume. Run
`bim2osm audit` before treating the coarse OSM as valid. This does not imply approval of rooms, openings or thermal
uses.

### The editor page (`bim2osm board`)

```
bim2osm board <project>                       # both tabs in one page, http://localhost:8765/
bim2osm board <project> --sandbox             # the same on a throwaway copy (Close phase 3 included)
bim2osm board <project> --stage outline|rooms # one tab only
```

**1 Outlines and verticals (phase 3)** and **2 Rooms (phase 4)** are the two plan tabs below; each keeps its own session
file (`99-work/03-schema/board-outline/session.json`, `99-work/03-schema/board/session.json`), and the tab is only which
one is shown. Tab 2 is locked until phase 3 is closed. Tab 3 is the 3D preview. Code: `bim2osm.board_stages.Board`, page
`board_stages.js`.

**Layout.** Same tools in both tabs, with the look of the 3D viewer: the storeys and Export in the header; over the plan,
what is seen (storey above / below, wall axes, dimensions, measure) and what a drag edits (outline, verticals, only this
storey, free move, whole line, cut = air wall); on the right, what is selected, the orders grouped by what they edit, the
review, the note and the steps; at its foot, always in sight, undo, redo, review and approve. The help of phase 3 opens
on demand. The plan starts (and "⤢" returns) at the outline of the storey, not at the whole sheet. The page follows one
light theme. `board_app.html` (page and script) and `board_app.css` (look) are served as one page; nothing comes from
outside the machine.

**Language.** English by default, Spanish with `project.json → "ui_language": "es"`: the page and the messages of the
editor (`board_server`, `board_stages`, `board --echo`). Texts in `ui_strings/editor/<lang>.json`
(`bim2osm.i18n.editor_texts`; the review pages keep their own tables). What a session or a feedback file records does
not depend on the language: op names, keys, room ids, and the reasons and observations the page writes by itself are in
English. An accepted observation is recorded as `{key, msg}`: the key is the same in every language. A session that
recorded the Spanish text of an observation is compared with the pre-check in Spanish and, when it is no longer there,
shown as it was recorded. The messages of the geometry engine (`rooms.py`) are in English.

**Numbers shown to the centimetre.** Dimensions, the measure tool, cursor coordinates and the vertex / edge tips show
2 decimals (m); the geometry keeps its full precision (snapping, 1 mm alignment, G6). The "Review" items about lines a
few millimetres apart keep 3 decimals on purpose (that is what they report).

**Closing and safety** (both tabs):

- Phase 3 does not close (page and `--freeze-outlines`) with a loose piece < 1 m², a vertical that skips a storey, or a
  plate without `height`; a vertical may end early or change shape.
- **Close phase 3** (active when every outline tab is approved) shows the table of `outlines.csv` and the observations
  accepted when approving; on confirm it runs, with its progress on the page: freeze (`freeze_outlines`), `schema` (the
  first model), phase 3 package (with `feedback.yaml`: accepted observations per storey), gate phase 3 approved
  (`state.yaml` → `via: editor: Close phase 3 confirmed by the modeller, <date>`), one room proposal per storey, rooms
  session. The gates before phase 3 must be approved. `schema` and `rooms` run in their own process. **Closing refuses
  other code**: when the code on disk is not the one the editor started with (`loaded_version() != code_version()`),
  Close phase 3 and the missing room proposals do not start (nothing run or written) and say to restart the editor. It
  is checked again before every step of the job: a change half way fails the job like any failed step (what it wrote is
  put back from the copy).
- **The dialog of Close phase 3 says what closing sets aside**, in words, above the table: the storeys that changed
  since the last freeze, the room steps of each and the total. When every storey changed, or more than half of the room
  steps would go, the confirm button waits for a tick ("I know N room steps will be set aside"). Afterwards the page
  names the files of those steps (the agent re-applies them with `--apply`).
- **A failure leaves everything as it was**: what closing writes is copied first to
  `99-work/03-schema/board-outline/backups/<date>-before-close/` and restored (what the failed close left is moved to
  `failed/` there; `close.log` has the output). A server killed half way restores it at the next start.
- **Nothing is left half written**: the session, `reopened.json`, the frozen outlines and verticals, `state.yaml` and
  `README.md` are written to a temporary file and replaced (`bim2osm.atomic`). Close phase 3 and Back to phase 3 use the
  same copy + marker (`board-outline/closing.json`): an interrupted one is put back at the next start, and the page and
  the terminal say which; the commands `board --apply/--integrate/--diff/--freeze-outlines/--stage` put it back too. The
  commands it runs end with the editor (Linux).
- **A session that cannot be read** is never overwritten: the page and the terminal say it and name the latest readable
  backup; "Open this backup" keeps the broken file as `session.broken-<time>.json`; `--reset` too.
- **Back to phase 3** says how many room steps every storey has, backs up both sessions, marks phase 3 and later gates
  stale and locks tab 2. On closing again, a storey whose frozen outline (and its own plates') and verticals did not
  change (to 0.2 mm) keeps its rooms, approval and steps, checked polygon by polygon; a changed storey gets a new
  proposal, and its steps are written to `99-work/03-schema/board/backups/steps-<level>-<date>-….yaml`, ready for
  `--apply`. A kept step that cannot be replayed alone (it copied from a storey that changed) stays as done: the rooms
  are stored in the session (`done`), undo stops there. Opened and closed without a change, nothing becomes stale.
- Phase 3 closed by the CLI (`--freeze-outlines` + `approve 3`): tab 2 offers the proposals that are missing.
- **One thing at a time**: while an edit is on its way to the server (5-600 ms: the session is flushed to the disk
  before the answer), what the modeller does on the plan, the orders, keys and switches wait, in order, and are done on
  the plan that comes back; while the mouse holds something, undo and the rest wait until it is dropped. What cannot be
  done there (the edge that was pressed is no longer there, another storey was opened, the edit before it was refused)
  is said: "Not applied: the plan changed while the last edit was being saved". An undo in the middle of an order (a
  jog, a cut) ends the order, and a review whose storey changed meanwhile does not approve it.
- **Undo asks before it takes back approved work**: a step made before one of the storeys it changed was last approved
  (or before "Reopen storey" / the last "Back to phase 3") shows which step of which storey and asks, one step at a
  time, with the focus on Cancel (Enter cancels); the server refuses it without that confirmation (`POST /api/undo
  {confirm: <seq>}`). The session keeps the times in `approved_at`. Steps of the present work, redo, replay and
  `--apply` need no confirmation. A key held down (Ctrl+Z, Ctrl+Y) counts once. **An undo takes the approval away**:
  every approved storey whose geometry an undo (or a redo) changes is no longer approved and has to be approved again
  (geometry: the outline and the set of room polygons, rounded to 1e-6 m, each with whether it is unassigned, a patio
  or a vertical; the order, names and other fields of the rooms do not count); the dialog says so ("N01 loses its
  approval with this undo"). Redo never approves; the accepted observations stay in `approved_notes` as records and
  count again (model check, feedback) only with a new approval.
- **A closed tab looks closed**: when the tab or the storey on screen cannot be edited, a strip on top of the plan says
  why and has the button that unlocks it ("Back to phase 3", "Reopen storey"); the orders and the drag switches are off
  with the reason as tooltip, a click or a drag on the plan flashes the strip, and what is only looking (storey
  above/below, axes, dimensions, measure, zoom, review) stays on. A click on tab 2 while it is locked says what is
  missing and takes there. "Back to phase 3" asks in the same dialog which storeys to open at once (`POST /api/reopen
  {levels}`; the one on screen is ticked), so one action leaves the modeller editing.
- **Nothing waits for the plans**: wall axes and backdrops are prepared by a process of its own
  (`board_server.prepare`, the storey on screen first) and kept in the session folder (`axes-<level>.json` with the key
  of what they depend on, `backdrop-<level>.png`), shared by both tabs. The page shows at once, says what is being
  prepared, and editing a storey starts when its axes are there.
- **A server answers with one version**: pages, scripts, styles, texts and Python are read at its start
  (`board_server.load`), so code that changes under it changes nothing until it is started again (the commands that
  Close phase 3 runs in their own process are the ones on disk). **A page that fails says so**: a script error or a
  request that fails while the editor or the frame of the 3D preview loads or draws shows a box with what failed
  (`page_fail.js`), and "Restart the editor: the code changed" when `GET /api/version` (`{loaded, disk}`, a key of the
  files of the package) is not the version of the page; never an endless "Loading" or "Drawing". An unexpected error of
  the server is an answer too (HTTP 500 with its text; the traceback in the terminal).
- `--reset` without `--stage` starts the rooms again (the session is backed up), only with phase 3 closed. `--apply` is
  refused for both sessions while the page is open.

### Outline and verticals editor (phase 3)

Tab 1: each storey (and each own plate, e.g. `N00-PARKING`, as its own tab) starts as its vertical elements (fixed)
plus one plate; rooms are phase 4. Needs the energy schema first (`bim2osm schema`).

```
bim2osm board <project> --stage outline           # http://localhost:8765/ ; 99-work/03-schema/board-outline/session.json
bim2osm board <project> --stage outline --reset   # new session from the automatic outlines
bim2osm board <project> --freeze-outlines         # approved storeys -> 99-work/03-schema/<level>-envelope.json
                                                  #   (changed outlines) and <level>-verticals.json (all)
bim2osm schema <project>                          # the first model with the frozen outlines
```

`--freeze-outlines` freezes exactly as **Close phase 3** does (the same functions, `board_stages.freeze_as_approved` and
`schema_as_approved`): an outline put back as it started replaces an older frozen file, and after the first model is
compiled, every storey whose compiled outline is not the approved one (an outline nobody edited, computed again from
the normalised plan and the storey below) is frozen as approved and the first model is compiled again; still different,
it fails and no package is published. The summary names the storeys frozen that way. Unlike Close phase 3 it does not
approve the gate (run `bim2osm approve <project> 3`) and does not propose rooms (tab 2 of the page offers the missing
proposals).

- **Backdrop**: for plans generated by `ifcplan`, the sheet is shown without the overlays of the plan normalisation
  (outline and vertical strokes, recognised by `outline_widths` / `vertical_widths`); cached per storey in the session
  folder. **Reference rooms**: the rooms of the approved phase 2 programme (its `programme.csv` +
  `99-work/02-plans/ifcplan/spaces.json` polygons), dashed, not editable. Help panel "What is done here (phase 3)".
- **Outline**: "Edit outline" is on; drag edges and corners. **Copy outline from below** (`copy_envelope`, same
  footprint, outline family), **Align outline with below** (`align_envelope`: edges within 0.5 m of a parallel edge
  below move onto it; no area limit, it is the modeller's order), **Jog in an edge** (`envelope_notch`: two clicks on an
  edge, then the depth; outwards adds, inwards removes). Rooms/plates are refitted.
- **Verticals**: "Edit verticals" is on; dragging an edge moves the whole stack (IoU >= 0.9) unless **only this
  storey** is on (`only_here`, e.g. a staircase that reaches the outline on the top storey). A lift inside its staircase
  trades area with it. **Add vertical** (`add_vertical`: a rectangle, on the storeys typed in the prompt; carved from
  what it covers) and **Remove vertical** (`remove_vertical`: the selected one, on the current storey by default; its
  stack is listed).
- **Split lift from stair**: on a vertical that holds both, draw the lift inside it (2 clicks) or copy it from a storey
  that has it, and tick the storeys that split (those with a vertical that contains it; approved ones are off):
  `add_vertical` with `inside: true`, which cuts only that vertical and refuses to leave the stair in two pieces. Two
  stacks with identical polygons.
- **Storeys of this vertical**: tick the storeys the selected stack serves; one step with `add_vertical` (its polygon;
  `polygon` when it is not a rectangle) on the new ones and `remove_vertical` on the ones taken out.
- **Free edits** (outline with "Edit outline", verticals with "Edit verticals"): drag **any vertex** to any point
  (`move_vertex`; snaps to vertices and lines, Shift = free), drag a **slanted edge** to move it whole (`move_segment`),
  **double click** on an edge adds a vertex there (`insert_vertex`), **Del** on the vertex under the cursor deletes it
  (`delete_vertex`; a spike left behind is cleaned when the area holds). On a vertical the edit goes to its whole stack
  (IoU >= 0.9) unless "only this storey"; what it frees goes back to the plate, what it covers is carved from it.
  Orders: `{op, target: "envelope" | <vertical>, at, to | d, only_here}`.
- **Direction lock**: "↗ free move" off (the default) moves a vertex only horizontally or vertically and a slanted edge
  only perpendicular to itself; on, in any direction.
- **Starting verticals**: the vertical elements of the approved phase 2 programme (rooms read from vertical IfcSpace,
  derived ones included: a lift the IFC has only in the basement stacks on every storey), cleaned to rectangles where
  they are near ones and rounded to 1 mm; without a programme (PDF, DWG), the verticals of the energy schema (a face
  found on two storeys).
- **Verticals snapped at the start** (only a **new** session with an approved programme: no `session.json` yet, or
  `--reset`): an IfcSpace gives a stair or lift by its interior faces, so each orthogonal edge of each vertical, with its
  outward normal, goes (a) to the **outline** (exterior face) when it lies on the inner face of a wall whose outer face
  is the outline, or, with no such face pair, when a parallel outline edge lies outward within 0.6 m along at least 50 %
  of it; else (b) to the **axis of the interior wall** on whose face it lies (≤ 0.03 m; the wall outward, running along
  at least 30 % of the edge: a door breaks the strokes); else (c) it stays. The walls are the pairs of parallel strokes
  ≤ 0.5 m apart of `plans.pdf` (`board_server.wall_faces_of`, the strokes the wall axes are read from; a plan that
  cannot be read, e.g. a page out of range, prints a warning and that storey snaps to the outline only). Then a **stack
  vote**: the verticals that stack (one per storey at most, best IoU ≥ 0.9 before snapping) take for each edge the most
  frequent snapped value (ties: the lowest storey), so a stack keeps one polygon; an edge whose voted value would make
  the polygon invalid or outside the outline on any storey of the stack is not voted (each storey keeps its own value;
  the source says so). A snap that makes two verticals of a storey overlap more than before is undone (the smaller one if
  that is enough, else the other; on its whole stack; source "not snapped: would overlap …"); a lift nested in its stair
  may grow while it stays inside it. A polygon with holes, or one whose moved edges would not make a valid polygon
  inside the outline, is left as it is and its source says so; a slanted edge never moves (its neighbours follow the
  moved orthogonal edges). Each vertical's source names its programme row and what moved (e.g. `2 edges to outline,
  2 to wall axes`); the before | after image is `99-work/03-schema/board-outline/verticals-snap.png` (one pair of panels
  per group of storeys with the same change) and the console prints one line `phase 3 start: verticals snapped …` (also
  kept in `session.json → vertical_snap`). A stair whose facade is right behind it on one storey reaches the outline on
  that storey only (S20), and a closed corner under 1 m² between a vertical and the outline joins the vertical; its
  source says so. `"vertical_snap": false` in `project.json` turns it off. An existing session and the frozen files are
  never changed.
- The plate of each storey is labelled **"Outline <level>"** (it is the outline, not a room).
- **Dimensions** (edge lengths of the outline and, grey, of the verticals) and **Measure** (M: point to point, or point
  to a line for the perpendicular distance, also against the storey above/below when shown).
- **Review** adds the outline checks: slanted edges, vertices under 10 mm, slivers against the storey below, area
  against the normalised plan; the lines of outlines and verticals closer than 10 mm (from 0.1 mm) to those of any other
  storey; and the strips of 1-15 cm (along 0.3 m or more, or meeting end to end) between a plate tab and its storey
  (outline and verticals). An edit the engine cannot apply is rolled back with a red message.
- Snapping only in the direction of the drag (never back past the edge's start); Shift = free.
- **Export** writes `98-log/editor-feedback/phase-3-rev-<k>.yaml`. The plate may end in pieces (`R01`, `R02`...): it
  is filler, not a room.
- Test an editor change like a user before handing it over: real drags in a headless browser (Playwright) against a
  throwaway server (`--sandbox`), every edge moved and undone.

### 3D preview: third tab, only to look

The volumes and divisions the two sessions would give **now** (`bim2osm.preview3d`, computed on demand from a copy of
the sessions in a thread; about 1.5 s for 200 rooms): every room of phase 4 as its volume, or, while phase 3 is open,
the storeys and the vertical elements; walls cut where rooms meet, floors and ceilings cut where the rooms of two
storeys overlap; exterior, ground, interior and air walls. Colour by boundary, storey, room type or vertical stack;
storeys, layers and "See inside" (explode, cuts, transparency); north, elevations, isometric, top, fit. A click on a
room: storey, area, height, type and **Show in plan** (the tab and storey where it is edited). Nothing is marked,
approved or exported there; when the sessions change, the tab shows them as they are when it is opened.

The levels are built with the functions of the compile (heights, own plates, `room_heights`, `base_floor`, below grade,
strips closed at integration, canonical coordinates, convex exposed pieces); Honeybee and OpenStudio are not run. It
gives the same number of surfaces in every class of every storey as the compiled model, the same m² (within 0.1 %) and
the same small pieces; the only difference is the basement walls that become exterior because they have openings
(phase 5, `ifc_openings.exposed_below_grade`), which the tab says. No openings, shading or site;
`air_boundaries.floors_of` and hand edits of a delivery are not applied.

The scene (`src/bim2osm/viewer3d/`: three.js r160, MIT, with its licence; `core.js`, `engine.js`, `base.css`) is shared
with the 3D viewer and travels in the package; nothing is loaded from the network.

### Model check: what the third tab points out

The right column of the 3D preview (`bim2osm.model_check`; counts in the label of the tab once it was computed, until
the next edit). It informs, it blocks nothing: Review and Approve stay the gate, and the dialog of Close phase 3 only
says the counts. Two groups, worst first; what "Approve anyway" accepted is folded apart and not counted; a last group,
not counted either, only informs.

- **To fix**: unassigned area, overlapping rooms, a hidden exterior (G4), an interior piece without its partner (G3),
  vertices or lines under 10 mm (G6), a piece without width, an edge within 3 degrees of its axis but off it by more
  than 5 mm. The rules are those of `audit` (`near_vertices`, `hidden_exteriors`, `is_small`) and of
  `Session.precheck`.
- **Could be better**: a vertical that does not line up with itself on the next storey; lines that almost coincide,
  between storeys or on one; jogs; steps of a vertical; height steps; rooms narrower than 1.2 m; strips the integration
  will close; the rest of the observations of Review (a strip or jog against an own plate joins the entry of its lines).
- **For information**: floors cut into more than 1.5 pieces per room. No action belongs to them, so they are last, out
  of the counts and of the label of the tab, and marked in the model only while the entry is open. The same in the final
  viewer.

**One entry is one cause**: all the pieces between the same pair of lines, of the same jog (on every storey that has
it) or around the same vertical, with the observations of Review on those lines. A piece between two rooms counts once;
the audit counts its two sides, and the panel says both numbers (every G7 surface is in exactly one entry).

**Limits.** "Could be better" uses wider limits than G7 (0.5 m², 0.10 m), constants of `model_check`, not read from
`project.json` (as those of the audit are not):

| Pieces | Limit (audit → wider) |
|---|---|
| floors and ceilings | 0.5 → 1.0 m², 0.10 → **0.50 m** (CV4) |
| exterior walls | 0.5 → 1.0 m², 0.10 → **0.70 m** (S03) |
| interior walls | 0.5 → 1.0 m², 0.10 → **0.50 m** |
| rooms | – → **1.2 m** wide (S10) |

**How to improve it.** Opening an entry tries the orders that could remove it on a copy of the sessions, through
`Session.step` (move the line of one storey onto the other; move the edge of the outline or of a vertical, made in both
sessions; merge a narrow room), builds the preview again and proposes the first one after which the cause is gone, no
piece more is small, nothing is to fix and no room changes more than 10 %. If none passes, it says how many were tried.
An entry whose lines are all of the outline or of a vertical says it cannot be avoided in phase 4 (phase 3). Nothing is
applied: "Show in plan" goes to the tab, storey and place, with the lines of the other storey when the cause is between
two. One try takes about 1 s for 200 rooms, in a thread, only while the entry is open.

In the model: every pending entry is marked (red to fix, amber could be better) through the building, with a switch;
opening an entry (or **N** / **P**, next and previous) shows the storeys it needs, cut above the floor if it is one, and
marks it strongly; **Esc** goes back. A room clicked shows its card, with "Back to the list".

## Phase 4: draw the rooms

### Room proposal (`rooms`)

Interior rooms proposal, one level at a time ("rooms": drawn rooms, not OpenStudio spaces or thermal zones):

```
bim2osm rooms <project> --level N2       # 99-work/03-schema/N2-rooms.dxf (B2O_ROOMS + names), N2-rooms.png, N2-rooms.json
```

**Seeds.** With an IFC the proposal starts from the rooms phase 2 found (`rooms.seeds`: `ifc_spaces`, the default when
the storey has any): one room drawn per room of the programme. `"seeds": "walls"` starts from the free pieces between
walls (the only way without an IFC; it joins rooms that an opening connects). With `walls`, rooms come from the
partition strokes (`rooms.widths`; on the IFC route walls and curtain walls, above), doorways bridged (`rooms.door_m`;
on the IFC route also any gap with a drawn door, `rooms.door_widths`, above), split at the wall axes and snapped to
shared X/Y axes (`rooms.axis_tol`); nearly rectangular rooms become rectangles; shafts and voids found in the plan
normalisation are kept as rooms of their own. Correct lines and names in the DXF; an existing `<level>-rooms.dxf` is
only replaced with `--force`.

**Leftover pieces.** What the proposal leaves uncovered inside the envelope (typically the exterior-wall strip around a
frozen vertical element, which keeps its own face) goes to the room that is not fixed and shares the longest edge with
it, when the union stays one polygon (the rule of shafts and of `fix_strips`). `bim2osm rooms` prints `leftover 3.9 m2
-> N00_R03 (shared edge 0.302 m)`, the room record keeps it under `absorbed`, and the editor review lists it as a
warning at the strip while most of it is still in that room, so the modeller can give it to another room or to the
vertical. A piece with no such neighbour stays unassigned (an error in the editor).

**Aligned storeys.** After the last storey, `rooms.align_storeys` closes every difference of up to `strips_fix.max_gap`
(0.15 m) between consecutive storeys, moving the line on all the storeys that share it if needed; a room changes at most
10 %, rooms already worked on in a session never move.

**Phase 4 does not close** with a room of phase 2 that is not drawn, or with two that the proposal brought as one and
nobody separated (a merge made in the editor is a decision and passes).

Orders on the automatic proposal go in project.json and are replayed on every run (names as in
`<level>-rooms-auto.png`; the result is renumbered):

```
"rooms_ops": {"N1": [
  {"op": "merge", "rooms": ["R11", "R15"]},
  {"op": "stack", "from": "N2", "rooms": ["R11", "R12"], "replace": ["R07", "R08"]},
  {"op": "align", "rooms": ["R02"], "to": "N2"}]}
```

With orders, `<level>-rooms-review.png` shows before | after | fit with the reference level (rooms filled by kind: kept,
merged, copied, fixed). `stack` copies rooms of an approved level (read from its `<level>-rooms.dxf`, with corrections)
so they line up vertically (room stacks); `align` snaps a room's edges to that level's room lines (0.3 m). `split` cuts
one room with a straight line (extended across it): `{"op": "split", "room": "R05", "line": [[x0, y0], [x1, y1]]}`.

### Rooms editor

Tab 2. The modeller edits the rooms in plan, before the volumes are generated; every edit is computed by the engine
itself, so what is seen is what compiles:

```
bim2osm board <project>            # http://localhost:8765/ ; resumes 99-work/03-schema/board/session.json
bim2osm board <project> --reset    # new session from each level's automatic proposal
bim2osm board <project> --echo F.yaml | --compare F.yaml   # orders given in chat: restate / replay vs approved
bim2osm board <project> --sandbox [--stage outline] [--port N]   # same editor on a throwaway copy
bim2osm board <project> --diff <backup.json> [--level L]   # before (backup) | after (live session) image
bim2osm board <project> --apply steps.yaml [--reopen]   # agent steps into the session, backup + image
```

`--sandbox` copies `project.json`, `99-work/` and everything else the editor writes (`98-log/` with `editor-feedback/`,
`README.md`, the phase 3 and phase 4 folders) to a new temporary folder (simulation folders, sheets, deliveries and
backups left out; `00-inputs/` and the rest linked, the editor only reads them), prints its path and serves the editor
there: trying the editor, driving it in a test browser or replaying steps never touches the modeller's session.
`--integrate` and `--freeze-outlines` refuse `--sandbox` (they act on the real session). Python:
`bim2osm.board_server.sandbox_copy(root[, dest])`.

`--diff <backup.json>` replays a backup of `session.json` and the live session in a temporary folder (nothing is written
but the image) and draws, for every level that changed (or `--level`), `99-work/03-schema/board/diff-<backup>-<level>.png`:
two panels of the same window (the changed rooms grown by 2 m), changed rooms filled (orange before, blue after) with
name and area, the rest thin with a grey name, and a table `name: area before → after`. `board --integrate` draws the
same image per storey that the modeller changed (automatic proposal | approved),
`99-work/03-schema/board-integrate/<level>-before-after.png` in the copy. Python: `bim2osm.review.before_after(level,
before, after, out, focus=None | polygon | "all", labels=None)` (`labels`: what each room is called instead of its id;
the result's `drawn` has the texts written).

`--apply <steps.yaml>` puts the agent's steps into the editor session, as if clicked:

```yaml
# steps-NS1-lifts.yaml (written by the agent)
stage: rooms
steps:
  - level: NS1
    ops: [{op: add_vertical, copy_from: N00, kind: lift, levels: [NS1]}]
    why: "Q-07 A (modeller, phase 3 rev-02): lift separated from the staircase, same polygon as N00"
```

- refused (exit 1, nothing changed) while `bim2osm board` serves that session: the server writes
  `99-work/03-schema/board/server.lock` (pid, port) and removes it on Ctrl+C or SIGTERM; a lock of a dead process is
  ignored;
- the session is backed up first: `99-work/03-schema/board/backups/<date>-before-steps-<name>.json`;
- every step needs `level`, `ops` (the editor's ops) and `why`; all steps or none (an error restores the backup);
- an approved level is changed only with `--reopen` (it stays open: approve it again in the editor);
- `add_vertical` may take `copy_from: <level>` with `kind: lift | stair | all` (lift = a vertical whose phase 2
  programme row has a lift type (`space_types.from_programme.lift_type`, default `(?i)^(lift|elevator)s?$`, the whole
  type name); a vertical with no programme row is a lift under `lift_max_m2`, 8 m² by default) or `rooms: [V1]`: one
  `add_vertical` per rectangle copied, recorded with its `rect` and `copied_from`;
- the before | after image of each changed level: `99-work/03-schema/board/steps-<name>.png`;
- the steps can be undone in the editor like any other.

Editing:

- **Drag an edge or a corner** of the room under the cursor; it snaps to the nearest line within reach (the overlaid
  level's rooms, the plan's wall axes, the envelope, this level's edges; Shift = free). The strip changes hands:
  growing, the room takes it from what it covers; shrinking, it goes to the rooms across, or to the neighbour beside
  it. Shafts never move.
- **Level above / level below**: each one shown or hidden with its own switch (above dashed red, below dotted teal;
  their *current* rooms and outline in the session). Levels are taken bottom to top in the order of `views` in
  project.json. Copy, align and close strips ask which of the two they refer to.
- **Outline (envelope)**: locked by default; "Edit outline" unlocks it, its edges and corners then drag like a room's
  and the rooms on that edge follow (pushed out they gain the strip, pulled in they lose it; a shaft is never cut). The
  step is recorded (`move_envelope_edge`, `move_envelope_corner`) and the session's envelope is exported with the rooms.
- **Volume apart** (own plate of `plates`, e.g. an attached car park): drawn with the rooms of its storey, dashed, as
  one space. The rooms snap to its lines, and its free edges (not the wall it shares with the storey) drag up to 35 cm
  from the outline closed in phase 3, to meet the line of the rooms (`move_plate_edge {plate, at, axis, to}`); Close
  phase 4 carries it into the model. A larger change reopens phase 3.
- **Whole line** ("Whole line" switch, or Alt while dragging): every room edge on that coordinate, as far as the edges
  run on without a break, moves together; rooms behind the line take the strip, rooms in front lose it (`move_line`). A
  line on the outline is moved with the outline unlocked.
- **Jog in an edge**: two clicks on an edge between rooms, then the depth: that stretch moves (`notch_edge {axis, c,
  lo, hi, to}`), the rooms behind take the strip and the ones in front lose it; the outline and the verticals do not
  move. An air wall drawn on the moved stretch stays where it was drawn.
- **Delete** (button or Del key): the area stays *unassigned* (hatched, `V01`...); drag rooms over it, or select a room
  with it and merge (the room absorbs it). A level with unassigned area cannot be approved, and the pipeline
  (`rooms_ops` with renumbering) refuses it.
- **Everything inside the outline is a room.** Any area in no room (after a delete, or a gap) shows up hatched red as
  *unassigned* and blocks approval. Select it and: "Make it a room" (a new room `N01`...), or "Patio: not a room"
  (hatched green; allowed for approval, exported as outdoor area; the pipeline refuses it until the outline gets that
  hole), or drag rooms over it / merge it.
- **Vertices**: hovering one rings it and shows its coordinates. **L** on a vertex (or the "Draw cut" button and a
  click) starts a cut there: orthogonal segments snapped to vertices and lines; it ends by itself when a segment reaches
  an edge (Enter ends, Backspace removes a point, Esc cancels) and cuts the room or unassigned area it runs through
  (`split_path`).
- **Compound rooms and air walls.** A room closed by walls whose inside has several functions with no wall between them
  (living room | kitchen of an apartment, a rentable space | its kitchenette) is split into functional areas with
  **"cut = air wall"** on: the cut drawn with "Draw cut (L)" divides the room and is recorded as an air wall
  (`split_path` with `air_wall: true`, drawn dashed blue). `board --integrate` writes the pairs of rooms whose shared
  edge lies on such a cut as `project.json → air_boundaries.walls_between: [[room, room], …]`; the full compile gives
  both sides of that interior wall `Construction:AirBoundary` (`schema.air_walls`): separate spaces, one air volume.
  Pairs written by hand in the source `project.json → air_boundaries.walls_between` (integrated ids or final codes) are
  carried like the other room ids and **join** the pairs drawn in the editor. `air_boundaries.floors_of` (voids open to
  the storey below) is set in `project.json` (below).
- **Vertical elements** (fixed rooms: lift, stair, shaft; labelled "↕ vertical") are one room of their own on every
  level and compile to one space per storey, stacked. In the editor they are never merged, cut or deleted. "Edit
  verticals ↕" lets their edges move (orders carry `"vertical": true`); the same move is applied to the fixed rooms of
  the other levels that stack with it (IoU >= 0.9), recorded in the step as `links`; approved levels are left alone and
  reported.
- Merge, comment; undo/redo (Ctrl+Z / Ctrl+Y; a key held down counts once, approved work asks first); approve a level
  (locks it). Shortcuts work after clicking a switch; they are ignored only while typing in a text field.
- Snapping: the nearest line wins; at equal distance the other levels' lines, then the outline (the exterior face),
  then the plan's wall axes, then this level's edges.
- Dimensions and measuring (M) work as in tab 1.
- **Closing is quick after the first time**: the walls of each storey read from the plan (for the net area of every
  room against the programme) are kept in `99-work/03-schema/cache/walls-<level>-<key>.wkb`, one per storey, and read
  again only when the plan strokes, the doors or the door parameters change. The file can be deleted at any time.
- **Export** writes `98-log/editor-feedback/phase-4-rev-<k>.yaml` (every step with its orders, why, seconds, clicks),
  `99-work/03-schema/board/<level>-rooms-board.json` and, when the case has approved rooms, a comparison report.

**Review / Approve storey.** Before approving, the editor lists what the audit would flag: unassigned area, lines
1-10 mm apart on the level (G6), lines 1-10 mm apart against the level below/above, even end to end (G6), strips up to
15 cm against the level below/above or its extras in the energy schema such as a gatehouse (small floor/ceiling
surfaces, G7), the same against the frozen outline of each **own plate** of the level (`plates`, e.g. `N00-PARKING`;
observation "with N00-PARKING (own plate)": lines 1-10 mm apart, error; 1-15 cm along 0.3 m or more, strip; 1-15 cm
meeting end to end or along less than 0.3 m, a jog that cuts the wall the plate and the storey share into a small wall
surface, G7; the line where the plate is cut out of the storey is the same line and never listed), edges under 10 cm,
tiny rooms and vertical elements out of line with their stack; and the strips `--integrate` will close by itself with
the project's `strips_fix` (which room moves and how much it changes). A click goes to the place. "Approve anyway"
records the observations accepted (`approved_notes` in the session). An accepted observation is not asked again when
the storey is opened and approved again while it is the same (same key, `Session.check` → `accepted`); "Review" still
lists it, marked "accepted before"; if it changed (another key) it is asked again.

The review carries a token of the state it was computed on (`GET /api/check/<level>` → `token`, `Session.check_token`:
steps, redo, every storey's rooms and outline, and size and time of the files the review reads:
`99-work/03-schema/<level>.dxf`, `99-work/02-plans/levels.json`); every approval from a review ("Approve anyway" and the
automatic one with nothing new to accept) sends it back and the server refuses (HTTP 409, `stale`) an approval whose
token no longer matches, e.g. after an edit with the list open; the page then says why and shows the review again. An
approval without a token (scripts) is not checked.

**An edit never changes another approved storey**: a step that would change one (e.g. a vertical added to or removed
from several storeys, one of them approved) is refused with "N01 is approved: this edit would change it" and the
session stays as it was (every storey and the history, also when a step fails half way or cannot be saved); the page
already leaves approved storeys out of the stack choices, the prompt of "Remove vertical" does not.

Each step is a list of `rooms_ops` orders (`move_edge`, `move_corner` and the ones above), replayed in order from the
automatic proposal; the session names (`N1_R11`, `N1_N2R11` for a copy, `N1_R05b` for a cut) stay stable across steps.
project.json and the approved DXFs are never written by the editor.

### Close phase 4 and integration

**Close phase 4** sits in tab 2 where Close phase 3 sits in tab 1; it is active when every rooms tab is approved (the
tooltip names the storeys left). The dialog shows per storey the rooms, the steps and ✓ approved, the observations
accepted when approving, the target (`99-work/05-compile`) and the gates that block it (the gates before phase 4; phase 3
must be closed). On confirm it runs, with its progress on the page: `integrate` into `99-work/05-compile/`,
`publish_rooms` (the phase 4 package, plus `feedback.yaml`: accepted observations per storey and the measured lines),
then gate phase 4 approved (`state.yaml` → `via: editor: Close phase 4 confirmed by the modeller, <date>`; the live
session is copied into the revision). **The programme line** (programme rooms with no room in the integrated rooms,
rooms beyond 10 % net to net) is measured by the integration, so the dialog does not show it before confirming: the page
shows it when the job ends, with the package path, and it stays in the revision's `feedback.yaml` (`measured`). The
same guards as Close phase 3: other code on disk refuses it, nothing is edited while it runs, and a failure puts back
what it wrote (copy in `99-work/03-schema/board-outline/backups/<date>-before-close22/`, `close.log` with the output;
`99-work/05-compile/`, derived and written again by every integration, is not copied back, but its `building.osm` is
moved into the backup's `failed/` so an old OSM never passes for the new rooms: compile again from phase 5). Approving
phase 4 again makes the later approved gates (phases 5 and 6) stale; the dialog names them before confirming. The rooms
stay editable after closing; closing again writes a new revision and approves it.

Without the page:

```
bim2osm board <project> --integrate            # what Close phase 4 does: 99-work/05-compile/ + the phase 4 package
bim2osm approve <project> 4
bim2osm board <project> --integrate <folder>   # integrate into another copy only (no package)
```

`--integrate` writes the rooms into the copy (`99-work/03-schema/<level>-rooms.dxf/json`, inputs, the normalised plan,
openings), with `project.json` of the copy without `rooms_ops` and the room ids of the configuration carried by overlap
(below). Its lines come from the same `board_server.integrate_lines` as the dialog. An edited outline or patio areas are
carried: integration writes `99-work/03-schema/<level>-envelope.json` (polygon, patio holes, the session steps, areas of
the normalised plan, the automatic outline and the edited one) and the compile uses it as it is.

**Room ids in the configuration across integration.** `board --integrate` carries every room the source `project.json`
names (`air_boundaries.floors_of` / `walls_between`, `space_types.overrides`) to the room now in the same place
(IoU ≥ 0.5), reading each name in this order: (1) an integrated id or final code of the **previous integration of the
same session** in the copy (its `room-names.json`, same `session_key`, and its `<level>-rooms.json`, used only when their
`renamed` matches the map: an interrupted integration is not trusted); this is how a room created in the editor (a piece
of a split) is named; (2) else a room id of the energy schema (`99-work/03-schema/<level>-rooms.json`, the meaning before
the editor, e.g. `N2_R01`); (3) else it is dropped and listed in `board_session.dropped_ids`, never an error. Two
overrides that land on one room with different types are both dropped (`type conflict`). Carried names are in
`board_session.carried_ids`.

**One visible room name.** A room has three names: its session id in the editor (`N01_R12`), the id integration gives
it in reading order (`N01_R07`, `<level>-rooms.json → renamed`) and the code of the compile (`1.07`, space
`1.07-Office-203`). After integration the modeller sees only the final code: the before | after images of phase 4 (right
panel by code; left panel by the code of the approved room in the same place, IoU ≥ 0.5, else only its area; the table
by code), `rooms-vs-programme.csv` (`room` = code) and the programme line of `review.md`, and the editor opened again on
that session (labels, chips, history, review messages, 3D preview). A room created or reshaped after the last
integration shows its session id marked `(new)` until the next integration. The code is computed with the compile's own
numbering (`naming.room_codes` / `space_codes`: drawn rooms by id, then separate areas), so it is the code the OSM gets.
Integration writes the map `room-names.json` (`session_key` = the session's `uid`; per level: `session`, `integrated`,
`code`, `fp` = the room's polygon in the session) in the session folder (`99-work/03-schema/board/`) and in the copy's
`99-work/03-schema/`; the editor finds a room's code by its polygon (an edit can pass an id to a new piece). Session ids
stay inside: operations, keys, the session file and the reasons the page records (rendered by label). Names are read by
contract, never by priority (`room_names.resolve(name, map, namespace)`): the **configuration of the integrated copy**
(`space_types.overrides` / `names`, `air_boundaries.floors_of` / `walls_between`, `naming.room_resolver`) takes
integrated ids, final codes and space names, **never session ids** (one may equal another room's integrated id); a
session id of the configuration is left as it is (it names no room). Session ids are read only in the editor session
(namespace `session`). A session without a map (never integrated) shows its session ids; a new or reset session gets a
new `uid` and removes the folder's `room-names.json`. Rooms that never got a final code (merged or deleted before an
integration) keep their short session id in the history (`R02` cannot be mistaken for a code like `1.03`), and the
feedback YAML and the editor-test compare report keep session ids: they are internal records.

## Phase 5: openings, shading, zones, names and site

Phase 5 is configured in `project.json` and compiled with `bim2osm run <project> --from 5` (below, in phase 6). This
section lists what the full compile reads.

### Phase 5 proposal before the compile

With `compile_step` C5 or C6 and the openings & shading block on, `run --from 5` writes a proposal from the IFC
inventory (`bim2osm.prepare`: the main IFC and every other IFC of `00-inputs/ifc/`, e.g. a terrain model) after
integrating the rooms and before `schema`. Ask the phase 5 questions the IFC can answer before the first compile
(skill `phases.md`, "Agent pace").

- *Shading*: every element that could shade (slabs, roofs, members, railings, walls, coverings, proxies, beams, curtain
  walls, geographic elements, shading devices; only the classes of the file's schema, IfcShadingDevice being IFC4) as a
  unit (a curtain wall with its members; loose members or beams of one type within 0.3 m of each other as one device)
  with a kind or a reason it is discarded. Kept: a slab over the facade line → `horizontal`; an inclined canopy or a
  pitched roof over the roof slab → `top`; a flat roof at least 0.5 m over a lower roof → `horizontal`; a curtain wall
  without glazing or a group of members → `screen` (`openings` with an open bay of at least 1 m², else `panel`); pergola
  beams → `horizontal` `panel` `group`; a site, terrace or garden wall, or a retaining wall at most 5 m from a
  below-grade opening and at least 1.5 m high → `screen` `solid`; a railing of 1.5 m or more → `screen` `panel`; a
  vertical shading device (fin, louvre) → `screen` `solid`; a tree (an `IfcGeographicElement` named tree/puu, or round
  in plan, ≥ 2 m wide and ≥ 3 m high) → `tree` with transmittance 0.5 (deciduous) or 0.2 (conifer) when its names say
  which, else a question. Discarded, each with its threshold: glazed curtain walls and panels (openings), the ground
  itself, stairs, ladders and ramps, elements below z 0.05 m, site elements under 1.5 m, railings under 1.5 m, rods,
  pipes and rails (thinner than 0.2 m in two directions, not a curtain wall or group), elements on the roof that are not
  a roof or slab of 10 m² or more, the roof of a storey below (< 0.5 m over it), tops less than 1.2 m over the ground or
  the roof under them (standing on it), inside the building **volume** (within the plan and height of the spaces; the
  part of an element outside them, an overhang beside a storey or a screen or wall of a car park rising past its roof, is
  measured first and the thresholds apply to that part; a wall of the building IFC rising less than 1.2 m above a lower
  roof is a parapet), the roof or floor slab of the storey under it when its overhang fails the thresholds, flush with
  the facade (< 0.3 m out), smaller than 2 m² on the largest side of its part outside (not a curtain wall), flat
  elements under a kept canopy. **Rules by type**, as the modeller writes them: the units of one IFC type (source file,
  IFC class and type name) that pass the thresholds on their own take the kind most of them were given, then the
  options most of those have (one rule per type); a discard is never undone by the type (coarsest detail that keeps the
  result). A tree's transmittance is never in the IFC: its rule says "transmittance assumed: deciduous 0.5 / conifer 0.2,
  no source in the IFC" (also after an answer). The kept units become `ifc_shading.rules` by IFC GUID (`ifc_guid:
  [...]`, a rule filter: only those elements), one rule per IFC, class, kind, options and type, each with `why:
  "proposed from the IFC inventory: <reason>; n element(s): <names>"`. **One shading question per family**: the units
  asked about are grouped by source file, IFC class and family name (the element name before the first `:`, the Revit
  "Family:Type:Id"; without `:`, the IFC type name, else the name without a trailing number), and only units asked the
  same question group (a tree question, deciduous/conifer with the same proposed species, never groups with a "shade?"
  question; a cluster of members is never grouped). A family of 2 or more is ONE question, e.g. "M_RPC Tree - Deciduous —
  13 elements (5 types): a shade?", whose evidence gives the class and source, the count per type, the height and
  distance-from-building ranges, the first GUIDs (all of them in `proposal.json`, question key `guids`) and "The answer
  applies to every element of the family."; its options are those of a single element ("leave them out" for B/C) and
  each change covers every GUID of the family: one rule, or one `ifc_shading.declined` entry, with the GUID list. A
  family of one element is asked as a single element.
- *Doors*: the exterior doors (centre within 0.6 m of the outline of their storey, hatches apart) by IFC type with their
  materials: GlassDoor when every door has a glass material, Door when none has; a type without material or with mixed
  materials is a question (answer → `ifc_openings.overrides` per GUID).
- *Unused*: exterior glazing more than 0.6 m from every outline (e.g. balcony glazing) and not excluded; a question
  (`exclude_guid` or listed) for more than 1 m² while the project has no `ifc_openings`. Sloped glazing standing just
  above the top of a storey whose plan it overlaps by at least 0.05 m² and not inside a storey (`prepare.over_roof`: the
  skylight rule of the inventory method, below, with the same overlap) is not unused: the compile lays it on that roof
  as a Skylight.
- *Site*: the IFCs with site elements kept; a question "only the IFC site / plus neighbours from outside sources" when
  neither `ifc_shading` (or only a proposed one without `site`) nor `context` is set and there is a site IFC or a file in
  `00-inputs/context/` (answer → `ifc_shading.site: "ifc"` or `"ifc+context"`; the second stops the run until `context`
  is configured).
- *Basement*: IFC openings on the outline of a storey below z 0 → `ifc_openings.exposed_below_grade`, a question when
  the key is not set.

Info (no question) goes into `project.json` only for a part the project has not decided: no `ifc_shading` → the
proposed rules (`screen_mode` panel); no `ifc_openings` → `{"method": "inventory"}`. The block the proposal writes is
marked `"proposed": "rev-<k>"` (the phase 5 revision it was written for).

**Until gate phase 5 is approved** (`98-log/state.yaml` → `gates.phase-5.disposition` `approved` or
`approved-with-corrections`; `rework-required` is not), a block with the marker is still the proposal's: each `run
--from 5` writes it again from the current code and IFC, in `project.json` of the project and of `99-work/05-compile`,
and prints `ifc_shading regenerated (proposed rev-01 -> rev-02)`; a new proposal equal but for its revision (the marker,
the block's `why`) leaves the file as it is (the marker keeps the revision the content was written for). What the
modeller answered inside a proposed block is carried over: every key the proposal does not write (`site`, `declined`,
`overrides`, `exclude_guid`, `exposed_below_grade`, their `*_why`, a key added by hand) and every list entry whose `why`
is not "proposed from the IFC inventory…" (an answer, "modeller, phase 5 rev-<k> Q-<nn>", or a rule written by hand); a
modeller rule takes its GUIDs out of the proposed rules, and a unit whose GUIDs it covers is not asked again (nor a
declined one, nor the site once `ifc_shading.site` is set). Once phase 5 is approved nothing is rewritten (the marker
stays, harmless). **Removing `"proposed"` by hand** takes the block over: from then on, as for a block written by hand,
the project keeps its `ifc_shading` / `ifc_openings` (the proposal is a comparison) and is never asked about them.

**With questions** the run stops before the compile: phase 5 `revisions/rev-<k>/` gets `proposal.json`, `proposal.md`,
`review.html` (only the questions, none preselected and the recommended option marked, the evidence: measures, names,
GUIDs; the proposal as tables) and `review.md`; run again without an answer and the same round is kept. The modeller
exports `feedback.yaml` into that revision (`- id: Q-01 / action: answer / choice: B`); the next `run --from 5` checks
that its `gate` and `revision` are those of the round (else it refuses, exit 1), applies each option's changes to
`project.json` of `99-work/05-compile` and of the project (both computed first, then each written through a temporary
file, the project's last; an invalid answer writes nothing) with `why: "modeller, phase 5 rev-<k> Q-<nn>"`, prints the
echo and compiles once. A question missing from the feedback (the page exports only the questions the modeller
answered; its summary names the others) takes the recommended option (said in its `why`) only with `approve_rest:
true`; otherwise the run stops naming it. "Leave it out" is a decision too: `ifc_shading.declined: [{ifc_guid: [...],
why}]` (never proposed or asked again; G10 lists it as "declined by the modeller"). It is final over every shading rule:
applying a feedback takes the declined GUIDs out of all `ifc_shading.rules` (an earlier answer of the modeller, a rule of
a decided or approved block too; echo `ifc_shading.rules: N declined GUID(s) left out`), a rule by GUID left without
GUIDs is dropped (never a rule matching everything; an `ifc_guid` present but empty, `[]`, matches nothing, declined or
not), and the compiler never reads a declined GUID, even inside a rule by type or name. An entry without `ifc_guid` (a
note) is skipped; glazing kept listed as not placed: `ifc_openings.declined`. **Without questions** it compiles at once;
the proposal goes into that compile's phase 5 revision (`proposal.json`, `proposal.md`). Applying twice changes nothing.

### Openings, shading and the other keys of phase 5

| Key | What it does |
|---|---|
| `strips_fix` | `{max_gap: 0.20, max_change: 0.10}`: strips between consecutive storeys closed at integration by the editor's own edge move (a room changes at most `max_change`); every strip reported in `99-work/03-schema/strips-fixed.json` |
| `ifc_openings` | the openings of the IFC: by default the inventory method (`method`, below); the registration is the `ifcplan` frame (`ifcplan.json`) unless given. With `"method": "rules"`: rules `{ifc_class, include_regex, host: wall, subsurface_type, external_only}`, one rectangle per element (doors from the box of their related `IfcOpeningElement`, which includes the rebates: a 2.40 m door can come out 2.85 m wide); doors go first and glazing is cut around them; a curtain wall is read from its `IfcPlate` panels |
| `ifc_shading` | rules `{ifc_class, include_regex, kind: horizontal \| screen, external_only, without_glazing}`: a canopy's top face as convex shades. Screens: `screen_mode: "panel"` (default) = one rectangle in the screen plane with transmittance = open share seen square-on; `"bands"` = horizontal bands of even density (`band_min_m` 0.3, `band_step` 0.15, `open_skip` 0.95); `"bars"` = the real members as opaque rectangles and the shading switched to **PixelCounting** (needs OpenGL; no transmittance). Every shade is one face turned out (canopies up, screens away from the building; a fin perpendicular to the facade keeps its side) so the model reads well in SketchUp; EnergyPlus mirrors detached shading, so each shade casts from both faces and a back face would shade twice (a panel of transmittance 0.5 letting 0.25 through): no back faces, and `DoNotMirrorDetachedShading` is removed while building shades exist. Keep panel unless a study needs more: bars can make a full annual run several times longer (shading level-of-detail rule in `skills/bim2osm/references/phases.md`, phase 5) |
| `site`, `context` | `simplify_m` (1 m) and `max_walls` (8: a footprint with more walls becomes its rectangle) keep the overlap figures low. Overture Maps buildings (`uvx --python 3.12 overturemaps download --bbox=... -f geojson --type=building`) around `analysis_polygon`, anchored at `site.lat/lon`; height = measured, else `num_floors` × `floor_height`, else the area rule; `reach: "auto"` = shadow length at winter-solstice noon from the latitude |
| `space_types.from_programme` | `{programme: <path to a programme.csv>}` (leave `programme` out to read the approved phase 2 programme; `{}` = on with every default, absent = on; `null` = off): each room takes the type and name of the phase 2 programme room whose IFC space it covers the largest share of (vertical elements: Lift or Stair from the programme's vertical row of the storey that overlaps them best, IoU ≥ 0.5, derived `from` and `source: polygon` rows included; a row whose type matches `lift_type`, default `(?i)^(lift|elevator)s?$`, the whole type name, is a Lift whatever its area (type and name from the approved programme by row id; from the current build, said in the why, for a row added after the approval); only a vertical with no programme row is a Lift by area, < `lift_max_m2`, 8 m² by default) |
| `zones` | `{group: [types], families: {"Locker suite": ["Locker room", "Shower room"]}, by_apartment: true, air_walls_same_zone: true}`: neighbouring spaces of a groupable use (or of one family) on a storey, facing the same way, share a zone; `by_apartment` puts every space of an apartment (the apartment zone objects of `programme.apartments`, per storey) in one zone `TZ-<first>-<last>-Apartment-<label>`; `air_walls_same_zone` joins the spaces of a compound room (air walls) into one zone named after the largest. Zones by attributes: below |
| `ifc_openings.overrides` | `[{ifc_guid, subsurface_type, why}]`: the modeller's corrections of an opening's type, by IFC GUID (e.g. entrance doors that are glazed), kept across recompiles; both methods. Inventory method: the GUID of a door, a window, a glazed panel or a curtain wall (all its panels); an opening joined from several elements takes the type when its overridden members agree (one overridden member is enough); the `why` goes to the `override` column of `openings-source.csv` |
| `ifc_openings.exclude_guid` | `[{ifc_guid, why}]`: the modeller leaves an element out of the openings (an element, or every panel of a curtain wall by the curtain wall's GUID); both methods. Each entry is a row of `openings-source.csv` with status `excluded` and its `why` (a GUID not found in the IFC says so); audit G9 measures without it and lists it as excluded, never as missing. `exclude_regex` (a list of patterns, each searched on the element's name and on its curtain wall's name on their own) does the same by name; its windows, doors and glazed panels are listed as `excluded` too. Both methods and G9 use one rule; with `"method": "rules"` a curtain wall is one opening, so excluding one of its panels (by GUID or name) excludes the whole curtain wall. Excluded records are counted apart (`excluded_source_objects`), not as unresolved |
| `ifc_openings.declined` | `[{ifc_guid}]`: exterior glazing on no exterior surface that the modeller keeps listed as not placed (answer B of the phase 5 question); the question is not asked again |
| `ifc_openings.exposed_below_grade` | `true`: a storey below grade with openings (a sunken entrance). The ground walls below z ≈ 0 that host an IFC opening no exterior surface holds become exposed (Outdoors) and receive it; every other ground wall stays against the ground. Both methods; `openings-source.json → exposed_below_grade_walls` names the walls made exposed |
| `ifc_shading` `ifc_guid` (per rule), `site` | `ifc_guid: [...]`: the rule takes only those elements (the phase 5 proposal writes its rules so). `site`: `"ifc"` (only the site of the project's IFCs) or `"ifc+context"` (neighbours from `context` too), the modeller's answer, with `site_why` |
| `ifc_shading` kinds and options | `kind: "top"`: the upward faces of the element at any slope, per plane (a pitched roof with its eaves, an inclined canopy). `kind: "horizontal", panel: true`: one plate over the element (minimum rotated rectangle) with transmittance = open share seen from above (a pergola). `group: true` (`group_gap_m` 0.3): the matched elements whose boxes are closer than the gap are one device (slats of a screen, beams of a pergola). `exclude_regex`: elements left out of the rule (e.g. beams under a canopy) |
| `ifc_shading` `screen_mode: "solid"` (per rule) | the element as it is, its openings open: opaque convex pieces in its plane (vertices closer than 2 cm and collinear ones dropped). Use it for walls with large openings close to the windows (a terrace wall 1.4 m from a façade); keep `panel` (transmittance = open share) for fine members (slats, louvres, a pergola) whose shadow is even at the window. Roof planes (`kind: "top"`) fill holes below 2 m² (vents) |
| `ifc_shading` `screen_mode: "openings"` (per rule or global) | a slatted screen with large bays (posts, beams and slat fields with window-like openings): gaps between slats up to `close_m` (0.2) are closed, bays of at least `min_open_m2` (0.25) stay open, and each dense zone is a rectangle with its measured open share as transmittance (`ifc_openings.screen_openings`). Keeps the bays a continuous `panel` loses, without drawing every slat |
| `room_heights` | `[{level, at: [x, y], height, why}]`: the room of that level containing the point gets its own height (a lower ceiling inside a storey: a suite under a lower roof); above it an exterior roof, the taller neighbours an exterior wall above it (`schema.space_height`). By a point so it survives the renumbering of rooms |
| shades against the spaces (always) | every shade loses what lies inside a space grown by 10 cm and what lies below the ground (z 0), except in front of a sunken opening: within 5 m in plan (`prepare.SUNKEN`, the reach the phase 5 proposal uses for a retaining wall) of an exterior subsurface whose top is below z 0 (a wall exposed below grade), an upright shade keeps its part down to that opening's sill (`ifc_openings.sunken_openings`, `ground_cut`); site shades elsewhere below the ground are still cut. The rest is split into convex pieces (`ifc_openings.clip_to_spaces`; `levels.json → building_shading.clipped`). A curtain wall without glazing needs at least `min_members` parts (default 3) to be a screen: two loose mullions are not |
| `ifc_openings` door rules: `glass_from_material` (default true) | a door rule of `subsurface_type: "Door"` turns a door into `GlassDoor` when a material of the door or its type is glass (Lasi, Lasilevyt, glass, glazing, verre, vidrio, vetro); the reason is written in `openings-source.csv` (`why`). Set false to keep every door opaque |
| `ifc_openings.method` (`"inventory"`, the default; or `"rules"`) | inventory: openings from the IFC inventory instead of one rectangle per element (a project without the key uses it; `"rules"` keeps the rules above): every window, door and glazed panel (glass material; when no material of the element has a name, as a Revit IFC2x3 export with every panel `<Unnamed>`, its name, object type or own type saying glazed / glass, e.g. `System Panel:Glazed`) of the IFC that lies within `wall_plane_tolerance_m` of an exterior surface of the OSM is projected on it (no `IsExternal` needed); pieces closer than `merge_m` (0.10) join into one opening, so a composite window or a curtain wall across several rooms counts whole on each wall; a window or glazed panel whose silhouette lies on several surfaces of one plane (normals within 0.1°, planes ≤ 1 cm apart: the walls of two storeys) gets a piece on each one where its part is at least `minimum_width_m` wide and high, clipped to it and less what the other surfaces took (the pieces never overlap and never add up to more than the element; a parallel wall a few centimetres behind, or a wall turned 1°, is another plane) (a door stays on the wall it overlaps most; the rules method also gives a window across a storey a piece on each storey's wall, pieces lower than `minimum_height_m` dropped), and audit G9 measures each piece; doors go first (Door / GlassDoor by material, 1 cm above the sill) and are cut out of the glazing; each opening is laid as rectangles inside the surface less `edge_margin_m`; roof glazing becomes Skylight. **Skylights on a curb**: fenestration (an `IfcWindow`, or a glazed `IfcPlate` that a curtain wall or a roof aggregates: `parent_guid`, or the inventory's `assembly` `IfcCurtainWall` / `IfcRoof`; Revit exports sloped glazing as panels of an `IfcRoof`) that is planar (faces within 10° of its plane carry ≥ 90 % of the area that is not an edge; a bent or curved panel is not) and sloped under 60° from the horizontal (\|normal z\| ≥ 0.5, `envelope_check.SKYLIGHT_NZ`: a skylight as ASHRAE 90.1 defines it; a lantern's upright sides are vertical glazing), whose median point is above a horizontal exterior roof (normal z ≥ 0.999, flat within 1 cm, its plane elevation) and whose lowest point is at most 0.7 m above it (`SKYLIGHT_RISE`), its plan over the roof by at least 0.05 m², goes on the closest such roof below it (highest elevation, then the largest plan overlap) by its plan silhouette (vertical projection), and is not matched to planes. A loose glass plate (a canopy, a glass floor, a balustrade), any other class, a pane 1.5 m above a roof, and all other glazing are placed (or listed) by the general rule. The Skylight and its G9 row measure the plan projection: the pane's own-plane area is larger by 1/cos(slope) (3 % at 14°, twice at 60°). An inventory cache written by an earlier version without `assembly` is read again once. On a roof, a rectangle of an opening is laid when its part of the opening on the surface, before the `edge_margin_m` cut, is at least `minimum_width_m` wide and high (the test used for a piece on a coplanar neighbour), so a skylight across two coplanar roof surfaces keeps its pieces; walls keep the test on the laid rectangle. The rules are not read: door types come from the materials (glass → GlassDoor) and `overrides`; elements are left out with `exclude_guid` / `exclude_regex`. Listed in `openings-source.csv` and not modelled (status `unresolved` with the reason): roof hatches (a door in a roof), an element flagged external that lies on no exterior surface (balcony glazing further out than `wall_plane_tolerance_m`), an opening smaller than the minimum size. Openings without a filling (an empty `IfcOpeningElement` in an exterior wall, e.g. a car-park ventilation opening) are not in the inventory and are not listed: from the IFC alone they cannot be told from a void a curtain wall or a group of doors fills. `openings-source.csv` keeps the IFC ids, the IFC area and the modelled area of each opening |
| G9 and curtain walls | an exterior curtain wall (a panel on an exterior surface, not excluded) none of whose panels reads as glass is listed in `envelope-check` → `openings.curtain_walls_without_glass` and makes G9 WARN: its glazing would otherwise be missing with no G9 row |
| `bim2osm envelope-check <project> [--osm …] [--refresh]` | the measured check of the envelope against the IFC: openings (ok ≥ 90 % covered / partial / missing, model openings over no IFC opening = extra) and shading candidates (opaque exterior elements outside the building: covered / partial / missing; ground, site furniture < 1.5 m and ground-level railings ignored), with one elevation per orientation and a shading plan in `99-work/agent/envelope/`. The IFC inventory is cached by IFC hash in `~/.cache/bim2osm/ifc-inventory/`; the first read takes the geometry with `ifcopenshell.geom.iterator` on half the CPUs, at most 4 threads (the same meshes, byte for byte, as one element at a time; an 80 MB IFC takes about 2.5 min and 2 GB). A file the iterator cannot start on is read element by element. Exit 2 when something is missing. The audit runs the same check as G9/G10 |
| `hand_edits` | `{patch}`: written by `bim2osm handedits --apply`; the patch is replayed at the end of the full compile (`levels.json → hand_edits`: applied / already / stale) |
| `infiltration` | `{per_exterior_area_m3_s_m2, source}`: a `SpaceInfiltrationDesignFlowRate` per space with an Outdoors surface, flow per m² of exterior surface, always on, no wind or temperature terms. An assumption (`H-`) for the baseline: e.g. q50 / 20 |
| `ifc_openings` GlassDoor | inventory method: from the door's glass material, else `overrides`. Rules method: a rule with `subsurface_type: "GlassDoor"` (e.g. `include_regex: ["^TD-"]` for terrace doors) before the general door rule; exclude the same doors from it (`"^(?!TD-)"`) |
| `audit.declared_small` | small surfaces the modeller accepts (`[{surfaces: [names], why}]`): G7 lists them with the reason and passes |
| `audit.g1_days` | run period of the G1 EnergyPlus check (default 2 days: geometry warnings appear at set-up; 0 = annual) |

**`openings-source.csv` and `.json`** (both methods write both) name every subsurface twice: `osm_subsurfaces` is the
name it was placed with (`IFC-<id>-<n>`), `osm_subsurfaces_final` the name it has in the finished OSM, in the same order
(empty where a hand edit removed the piece). A subsurface added by hand has its own row, status `hand edit`, without an
IFC element. The final names number the openings of each surface by position (names, below), so they change only when
the openings of that surface change: compare revisions with the file that goes with each OSM. An exterior IFC opening
that no exterior surface holds (inventory method) gets `storey` (its IFC storey) and `detail`: the IFC rooms on its
sides (phase 2 `ifcplan/spaces.json`; a wall's rooms on its storey within 1 m, a floor hatch's above and below;
`envelope_check.where_instead`), so an interior door the IFC marks external reads as one. A roof hatch says its space.

**The phase 5 page** lists only these rows and the IFC shades G10 finds not covered (**Not taken from the IFC**); a
shade element that lies wholly inside a space or under the ground is said so (`building_shading.clipped.dropped`). The
page also has **Shades of the model by IFC type** (elements, surfaces, transmittance range, the rule's why;
`package._shades_by_type`) and, with zones by attributes, `conditions.png` (every storey, each space coloured by its
condition; `zoning.condition_plan`) before the zone plans; the plans by space type stay in the phase 6 PDF.

### Openings from the plan

For a project without IFC openings:

```
bim2osm openings <project> --level N1    # 99-work/03-schema/N1-openings.json + .png (glazed runs, doors)
```

Glazing = facade runs between posts (`openings.post_width`, at most `openings.max_bay` m apart; envelope corners count
as posts); doors = door swings touching the facade. Heights are assumptions in `openings.window` / `openings.door`.
`compile_step: "C5"` puts them on the OSM.

For a registered architectural IFC, `ifc_openings` can instead declare the source SHA256 and the approved world-to-model
basis/origin/datum; the openings are then read from the IFC inventory (the default method, see `ifc_openings.method`
above). With `"method": "rules"`, regex rules map IFC classes to `FixedWindow`, `Door`, `OverheadDoor`, or `Skylight`,
and `bim2osm.ifc_openings` uses related `IfcOpeningElement` geometry where available, projects it to compatible exterior
OSM hosts, and writes `openings-source.json`/CSV. A source object without a unique compatible host remains `unresolved`;
it is never moved to a different wall or roof to make it fit. Project-specific selectors and registration values belong
only in `<project>/project.json`.

### Names, stories and space types

`compile_step: "C6"` = C5 + workbook naming as the last compile step (`bim2osm.naming`): stories `N00` (base floor),
`N01`, `NS1` with nominal z and floor-to-floor height; spaces `<code>-<Name>` (code `<story>.<nn>`, basements
`S1.<nn>`; the name in CamelCase without the IFC room number, `2.09-Office`), thermal zones `TZ-<space>` (or by
attributes, below); surfaces renamed with the openstudio-toolkit task (`<space>_<type>_<adjacent space | boundary>_<n>`),
subsurfaces `<surface>_<type>_<n>`, numbered on each surface and per type from left to right seen from outside (left
edge), then bottom to top; on a horizontal surface by x, then y. Space types come from the approved programme
(`space_types.from_programme`, above); without a programme they are proposed from geometry (Elevator, Stair, Parking,
Corridor, Service, LargeRoom, Room) until uses are defined, each with its rendering colour, drawn in
`99-work/03-schema/<level>-spacetypes.png`.

```
"space_types": {"overrides": {"N-1_R04": "Stair"}, "names": {"N1_R02": "Reception"}, "colors": {"Room": [120, 230, 199]}}
```

### Names from a reference, thermal zones and air boundaries

```
"space_types": {"reference": {"osm": "00-inputs/reference/<previous model>.osm", "min_own": 0.5, "min_ref": 0.3,
                              "types": {"Consult": "ConsultRoom", "Corridor": "Corridor"}}},
"zones": {"group": ["ConsultRoom", "TreatmentRoom"]},
"air_boundaries": {"floors_of": ["N2_R01"]}
```

Only when the owner allows the reference as a source: it is aligned per level onto the rooms and a room takes the name
of the reference space it overlaps most (>= `min_own` of the room and >= `min_ref` of that space); `types` maps the name
stem to a space type. Zones: contiguous spaces of a `group` use on the same story facing the same way share
`TZ-<first>-<last>-<use>`; the rest keep `TZ-<space>`. `air_boundaries`: floors of those rooms (and the ceilings below)
become Construction:AirBoundary (a void open below; the room then has no floor area). The audit accepts, as declared,
EnergyPlus's "not fully enclosed" for zones of several spaces when the zone volume equals the sum of its spaces,
"Entered Floor Area ... different from the sum of the Space Floor Area(s)" when the zone floor area EnergyPlus uses
equals the sum of its spaces (a zone over several storeys: EnergyPlus shares the area out among its spaces its own way),
and "no floor" for an air-boundary void. Every zone leaves its volume and ceiling height to EnergyPlus (autocalculate):
the value the translator writes can miss on a space of many floor pieces. After the surface intersection, an exposed
floor or ceiling that repeats a paired surface of the same space (a copy left by the intersection or by the convex split
of exposed floors) is removed (`schema.drop_duplicate_exposed`; `levels.json → duplicate_exposed_dropped`).

### Thermal zones by attributes

The rule is in `skills/bim2osm/references/phases.md` (phase 5, thermal zones by attributes). Configuration:

```
"zones": {"by": "attributes",   # project.json "audit": {"g1_days": 1} keeps the G1 run to one day
          "hvac": {"ifc": "00-inputs/ifc/<HVAC>.ifc",
                   "air": {"pattern": "^(?P<unit>\\d{3})(?P<kind>TK|PK|K)\\d", "supply": ["TK", "K"], "extract": ["PK"]},
                   "emitters": [{"class": "IfcCooledBeam", "type": "(?i)atrium", "label": "radiant panel", "heats": true, "cools": true},
                                {"class": "IfcSpaceHeater", "label": "radiator", "heats": true}]},
          "units": {"match": "^(TSTO|LIIK)\\d+"}, "heated_area": "HEATED NETAREA",
          "operating_areas": {"Offices": ["Open office", "Enclosed office"]}, "operating_area_default": "Building common",
          "operating_area_spaces": {"Sauna section": ["4.06"]}, "loads": {}, "vertical_types": ["Stair", "Lift", "Elevator"],
          "merge": [{"spaces": ["2.07", "2.08"], "why": "the modeller's OK"}],
          "keep_apart": [{"spaces": ["3.04", "3.05"], "why": "the modeller decided: separate"}]}
```

`merge` joins zones with the modeller's written OK; `keep_apart` records a proposal the modeller turned down, so it is
not proposed again.

`bim2osm.hvac.locate` places every air terminal (by the air unit and side its system name gives, `air.pattern`) and
every emitter (first rule of `emitters` matching class and type name) in the IfcSpace of `ifcplan.ifc` that holds it
(plan footprint within `near_m` 0.6 m, height within the space; both IFCs in world coordinates, each in its own length
unit). Cached in `99-work/05-zones/hvac-rooms.json` by the SHA256 of both IFCs (about 20 s on a 344 MB HVAC IFC).
Without `zones.hvac` the condition comes from the programme's `system` column and `not_stated` is unknown. `units` and
`heated_area` match the excluded IFC spaces (area objects) by `name | long name | object type`. The compile writes, next
to the model, `zoning.csv` (space → description, identity, attributes, zone), `zones.csv` (zone → spaces → why),
`zoning.xlsx` (those two, the attributes with their purpose, the proposed merges and the questions) and
`<storey>-zones.png`; `levels.json → naming.zoning` keeps the count, the proposals and the questions. Spaces and zones
carry their attributes as AdditionalProperties (`bim2osm:description`, `bim2osm:unit`, `bim2osm:condition`, ...,
`bim2osm:zoning_basis`). Without `zones.by` the grouping by use (`zones.group`, above) applies.

### Site context

```
"site": {"address": "...", "lat": 40.0, "lon": -3.7, "street": "Calle X", "street_line": [[lat, lon], [lat, lon]]}
"context": {"buildings": "00-inputs/context/overture-buildings.geojson", "lot_width": 2.83, "radius": 50,
            "reach": 3.0, "heights": [[200, 3.5], [null, 7.0]]}
```

Footprints: `uvx --python 3.12 --from "overturemaps>=0.15" overturemaps download --bbox=W,S,E,N -f geojson
--type=building -o buildings.geojson` (add it to `00-inputs/context/` with `bim2osm ingest`, so it gets its
`sha256sums.txt` line). With `context`, the full compile places the lot (the `lot_width` strokes of the base floor view)
with its centroid on the address point, keeps footprints near the lot (not inside it, within `reach` x height), and adds
them as Site shading boxes (convex roofs; shadow overlap limit raised, detached shading not mirrored, unless the model has
building shades from the IFC: those are one-sided and need EnergyPlus's mirrored copies). Exposed roofs of the building
are split convex too.

When an IFC supplies both `IfcSite` latitude/longitude and a usable `ObjectPlacement`, context may instead declare
`analysis_polygon` and `anchor_model_xy`. The anchor is mapped to the site coordinate through the approved IFC
registration; no building-centroid fit is applied. The Overture file hash is verified with `buildings_sha256`.

### Clean EnergyPlus baseline

The full compile leaves the delivered OSM so that EnergyPlus reports only what is about the model: no sizing periods (no
HVAC), `Site:GroundTemperature:BuildingSurface` at 18 °C (`site.ground_temperature_c`; EnergyPlus's own recommendation
for the surface under a conditioned building) when the model touches the ground, constructions no surface uses removed.
The harness runs without the reporting preprocess and life-cycle-cost objects (they add monthly tables and meters for
fuels a model without HVAC has not) and translates a zone of several spaces as one zone (EnergyPlus `Space` objects make
it "not fully enclosed"). The warnings left are listed in the G1 check with their meaning (`audit.INFO_WARNINGS`):
basement surfaces below z 0 (zero wind, ground-level air: what a sunken surface sees) and the air-boundary construction
reported as "unused". A warning without a meaning is shown as NOT EXPLAINED in the model report.

## Phase 6: compile, audit and deliver

### Phases 5 and 6 in one go (`run --from 5`)

```bash
bim2osm run <project> --from 5
```

Integrates the approved rooms editor session into the compile copy `99-work/05-compile` (closing strips between
storeys), writes the phase 5 proposal (above), then `schema` (compile step `integrated_step`, default C6) → `audit` →
`lists` → `sheets` → `report` → `deliver`; each step is the same command run by hand and the first failure stops the
chain (a few minutes for 200 spaces). It stops at the gates of phases 5 and 6 (`approve <project> 5 6`). While
iterating, `schema` + `audit` on `99-work/05-compile` alone are enough. Everything comes from `project.json`.

`run --from 6` runs `audit` → … → `deliver` on the compile already in `99-work/05-compile` without compiling.

### Reproducible compile

`bim2osm.stable_osm`: the same project folder (its name is the OpenStudio Building name) and the same code and libraries
write the same `building.osm`, byte for byte, and the same `levels.json`, `openings-source.*` and `shading-source.json`,
in any run and from any path; only the dates and version GUIDs inside the `<level>.dxf` files change. Objects are sorted
by type and name, and a handle is a uuid5 of type + name (of its place among the named objects when it has no name): an
object keeps its handle between compiles while its name stays. A different sha256 means that something did change. The
crown of a tree faces the centre of the base floor outline of the same compile (or the rule's `towards_xy`).

### Geometry audit

```
bim2osm audit <project>                  # 99-work/03-schema/building.osm -> 99-work/03-schema/audit.md + audit.json
bim2osm audit <project> --osm edited.osm # e.g. the model saved back from SketchUp
bim2osm audit <project> --explain        # + 99-work/03-schema/g1-NN.png, one location image per G1 geometry warning
```

G1 (the EnergyPlus run) needs the weather file of `project.json → epw`. Without one, G1 is FAIL with "not run: no
weather file" and the model is **not approved**; the run still writes the phase 5 and phase 6 packages so the geometry
can be reviewed, but `bim2osm approve <p> 6` refuses to close phase 6 until G1 has run. Phase 1 records the weather
file (any site: climate.onebuilding.org), so a project that follows the workflow always runs G1.

Approved when no check FAILs:

- G1 EnergyPlus (DisplayExtraWarnings: 0 severe/fatal/geometry warnings, and every window and door of the OSM in its
  surface table: an opening EnergyPlus drops is named, `openings_lost`);
- G2 enclosure and orientation; G3 adjacency pairs; G4 hidden exterior surfaces; G5 floor/ceiling balance;
- G6 near-coincident vertices (< 10 mm);
- G7 small surfaces (WARN; a surface the modeller accepts goes to `audit.declared_small` `[{surfaces: [names], why}]`:
  listed, not counted);
- G8 openings inside and coplanar with their wall, 10 mm from every edge, doors and the floor line included (the
  openings are laid 2 cm off, `edge_margin_m`), window-to-wall ratio by orientation, and, on a wall, starting at an upper
  corner (below);
- G9, G10, G11 (table below).

**Vertex order of subsurfaces.** EnergyPlus reads subsurfaces with `GlobalGeometryRules` UpperLeftCorner: a window whose
first vertex is not its upper-left corner seen from outside gets its shading computed wrong, with no warning and G1 PASS
(measured: west windows lost 11.7 % to shading instead of 28.8 %). Every subsurface the tool creates (inventory and rules
methods, openings from the plan, `handedits`) is made counterclockwise seen from outside and starts at its upper-left
corner (`ifc_openings.upper_left_first`, applied by `subsurface_ring` in the frame of the host's space, so a rotated space
gets the same corner): the vertex nearest the upper-left corner of the ring's bounding box in its own plane seen from
outside (the corner itself for a rectangle, whose second vertex then goes down). A horizontal one (a skylight) has no up:
only made counterclockwise. G8 FAILs a wall opening whose first vertex is not that corner ("vertex order: EnergyPlus
reads UpperLeftCorner") and one that runs clockwise ("faces the other way than its wall").

| Check | Criterion | Verdict |
|---|---|---|
| G9 Openings coverage | every IFC window, door and glazed panel on the envelope against the OSM subsurfaces (`envelope_check.openings`): ok when covered ≥ 90 %, else partial or missing; and ≥ 90 % of the IFC opening area of each orientation covered. Lists IFC ids, name, orientation, status, covered share; `audit.md` adds the coverage by orientation. Elements the modeller left out (`ifc_openings.exclude_guid` / `exclude_regex`) are not measured: listed under "excluded by the modeller" | WARN / PASS / n/a |
| G10 Shading coverage | every shading candidate of the IFC (`envelope_check.shading`) covered by shading surfaces; lists the partial and missing ones. G10 sees what the phase 5 proposal sees: the IFCs of `00-inputs/ifc/` and its classification (`envelope_check.candidates`, `bim2osm.prepare.classify` on the spaces of the audited OSM). A candidate it keeps is covered, partial or missing; one it discards (exterior or from another IFC) is "not a shade" with its reason (`not_a_shade`: a stair, a low site wall, a railing under 1.5 m, inside the volume, flush with the facade, too small, under a canopy...), never missing; one the modeller left out (`ifc_shading.declined`) is "declined by the modeller" (`declined`); in a device of several members (a pergola, a group of slats) with only some of them declined, those get a declined row and the rest is clustered again as the compiler clusters the members of its rule (same gap, `group_gap_m`, 0.3 m): one row per device, each measured on its own. A kept candidate is measured on what the compiler keeps of it (`clip_to_spaces`: outside the spaces at its height grown by 10 cm, above the ground or in front of a sunken opening down to its sill), against flat or sloped shades (a pitched roof face) at its height or shades in its plane; one the compiler removes whole is "not a shade: removed by the compiler" | WARN / PASS / n/a |
| G11 Coplanar overlaps | no two surfaces in one plane (normals parallel or opposite within 1°, ≤ 1 mm apart) overlapping by more than 0.001 m²: space surfaces, subsurfaces and shading surfaces of every group. SketchUp merges coplanar faces and cannot draw both ("shares the same SketchUp face"), e.g. a back face drawn as a second surface in the same plane, or two screen panels overlapping at a joint. Not compared: a surface and its adjacent partner, a subsurface and its host (and the host's partner). An overlap counts when it is wider than 1 mm (the polygons, each shrunk by 0.5 mm, still overlap) and larger than 0.001 m² (far above float noise, far below any real surface); surfaces that only touch along an edge (within 1 mm) never count | FAIL / PASS |

G9 and G10 measure the model against its IFC. They run when the project reads openings or shading from an IFC
(`ifc_openings` / `ifc_shading`) and its IFC files are there (the compile copy `99-work/05-compile` has them): the audit
then runs `envelope-check` on the OSM it audits (`--osm` included), which writes its CSVs and sheets to
`<project>/99-work/agent/envelope/` as `bim2osm envelope-check` does; so `run --from 5` and `--from 6` measure the
coverage without a step of their own. The verdict is **n/a** only when the project reads nothing from an IFC (no
`ifc_openings` / `ifc_shading`); a project that should be measured but cannot be (IFC file not found, no registration)
gets **WARN** with the reason. **WARN means "look at these"**, not an error: G9 and G10 never block the approval, only a
FAIL does. A WARN item the modeller accepts is declared with its reason (G9 `ifc_openings.exclude_guid`, G10
`ifc_shading.declined`, G7 `audit.declared_small`): it is listed, not counted, and the check passes; the phase 6 page
lists every declared item with its reason. If envelope-check itself fails, G9/G10 warn with the error and the audit goes
on.

G1 explained: `audit.md` lists every geometry warning EnergyPlus gave as one row, `| Code | Surface | Space | What |
Image |`: the routine code (`CHKSBS`, `CheckConvexity`, `GetSurfaceData`…), the surface it names (looked up in the model;
EnergyPlus writes names in capitals) with the subsurface for CHKSBS, its space (or the zone's space), a short description
and, with `--explain`, `g1-NN.png`: the storey in plan with the surface in red, and the surface in its own plane (a wall
in elevation) with its vertices numbered, the vertex the warning names enlarged in red and the subsurface it names in
red. One CheckConvexity problem gives three EnergyPlus lines (vertex, removed, reprocessed), so three rows; a count line
(`GetSurfaceData`) has no surface.

### Model lists

```
bim2osm lists <project>                  # 99-work/03-schema/building.osm -> 99-work/03-schema/lists/{rooms,spaces,surfaces,subsurfaces}.csv
```

Columns follow a base-model workbook layout ("Rooms", geometric part of "Spaces"). `rooms.csv` adds `Plan Net` (free
area between the drawn wall strokes inside the room), the difference to the model area, the room's origin (plan,
merged, copied from another level, aligned) and the space type rule. The internal room id (`N01_R07`) is not a column:
the lists, the model Excel built from them and the report show the room code. Needs a model compiled with `compile_step` C6.

Rooms against the programme (when `99-work/02-plans/ifcplan/spaces.json` exists): each IFC space of the programme (kind
room or vertical; only the ones listed in `space_types.from_programme.programme` when set) belongs to the room holding at
least half of it. `rooms.csv` adds `IFC space` (labels of its spaces), `Programme Net (m²)` (their IFC net areas),
`Model (m²)` (the room, to wall axes and outer faces) and `Model vs programme (%)`, **net to net**: the room's `Plan Net` against
the programme net (the room to the axes would be 10–30 % above any net area). `lists` and `board --integrate` end with
one line: `programme rooms with no room in the model: 0 · rooms with |Δ| > 10 % (net vs IFC net): 46 (…)`; the tolerance is
`programme_check.tolerance_pct` (10). Rooms beyond the tolerance are usually merged small rooms, shafts given to their
neighbours, or open offices around the cores.

### Sheets and report

```
bim2osm sheets <project>                 # 99-work/03-schema/sheets/NN-<name>.png + sheets.pdf (A3, drawn from the compiled OSM)
bim2osm report <project>                 # 99-work/03-schema/report.md + report.pdf (run audit and lists first)
```

Sheets: site (north up, street, address from `site` in project.json), one per story (spaces in their space type colour
with code, type and area; exterior windows and doors; outline of the story below dotted and above dashed; north arrow;
scale; table of spaces), facades with WWR, model summary (axonometric, by story, by space type, envelope areas), and
vertical sections generated from the compiled OSM (occupied/air volumes, elevations and vertical adjacency). Report (the
verification report `02-<p>-verification_report.pdf`): model, audit G1-G11, comparison with the reference, plan
traceability, assumptions (pipeline rules + every `why` / `*_source` note in project.json), not modelled.

### Model report (`model-report`)

`bim2osm model-report <project>`: `06-model/revisions/rev-<k>/07-<p>-model_report.pdf`, the document for a reader who
was not there. 1 summary (IFC and OSM 3D views, key figures, EnergyPlus status, one line per phase), 2 the building at
the start (source, authors, licence, IFC storeys and classes, 3D view with the site IFCs of `ifc_shading`), 3 how it was
made (per phase: decisions, simplifications, time from `98-log/timing.md`, one image), 4 simplifications and areas
(outline against the IFC plan, gross model area against the programme net and useful areas, envelope walls / windows /
glass doors against the IFC), 5 the BEM (storeys, space types with chart, zones, surfaces by type and boundary condition,
constructions, adjacencies, WWR by orientation, IFC openings placed or not, shading, plans, 3D views), 6 verification
(every EnergyPlus warning with its meaning, G1-G11), 7 open items, files, regeneration, attribution. Section 5 also
carries the envelope's thermal properties as EnergyPlus computes them (5.5, EnvelopeSummary of the audit run: U with
films, SHGC, VT, U·A and its share per element, the largest element, mean U, compactness) and the infiltration
assumption.

Numbers are computed from the OSM, the IFC and the project files; what is judgement comes from
`99-work/agent/report.yaml` (`summary`, `zones_note`, `zones_rule`, `envelope_note`, `ifc_envelope_walls` (regexes of
the IFC wall types that form the envelope), `phases.<n>.{question, line, decisions, simplifications, images}` (n = 1 to 6),
`simplifications`, `open_items`), written by the agent and checked by the modeller at the phase 6 gate. Keep it short:
the important decisions only. The IFC meshes are cached in `99-work/06-model_report/` (first run a few minutes and
several GB of memory on a large IFC, then seconds). The report of an approved phase 6 revision is not rewritten. Written
into the revision, it also refreshes the revision's `verification/manifest.json`, so the `07` is in the hashes.

A minimal `report.yaml`. Every key is optional:

```yaml
summary: "One paragraph: what the building is and what the model is."
zones_note: "by attributes (148 zones)"
phases:
  6:
    question: "does the compiled model pass the audit, and is it the model to deliver?"
    line: "204 spaces; EnergyPlus 0 errors; every check PASS (3 exceptions declared)"
    decisions: ["G1 runs EnergyPlus one day"]
simplifications:
  - {where: Openings, what: "Curtain walls as windows over their extent", effect: "glazing slightly overstated"}
open_items:
  - {id: "-", text: "Interior surfaces for daylighting", when: scenario}
```

### Deliver

`bim2osm deliver <project> [--out DIR]`: OSM, audit, sheets, report, model Excel, `mapping.csv`,
`thermal-register.csv/.json`, `viewer.html`, sources, EPW, `manifest.json`. `run --from 5` and `--from 6` deliver into
the phase 6 revision; `deliver` alone writes into `99-work/delivery/` unless `--out` names a folder.

**`mapping.csv`: OSM object ↔ IFC element** (`bim2osm.ifc_map`; also the `mapping` sheet of the model Excel). One row
per pair; an object without an IFC element has one row with an empty `ifc_guid`, `how` = `none` and the reason in
`note`. Nothing in the model depends on it and the OSM is not changed.

| Column | What it is |
|---|---|
| `osm_object`, `osm_name`, `osm_handle` | Space, Surface, SubSurface or ShadingSurface; the handle still finds an object renamed by hand |
| `space`, `storey`, `surface_type`, `boundary` | where it is in the model |
| `osm_area_m2` | floor area (space), net area (surface: its openings have their own rows), gross area (subsurface, shade) |
| `ifc_guid`, `ifc_id`, `ifc_class`, `ifc_name`, `ifc_type`, `source_file` | the IFC element (`ifc_id` is its number in that file) |
| `how` | the rule that made the link |
| `share` | part of `osm_area_m2` the element explains; layers can add up to more than 1. Openings of the one-rectangle method: part of the rectangle inside the source geometry named in `how`, which can be larger than the window or door itself |
| `note` | the programme room, pieces, parts, distance, or the reason without an element |

Rules: a **subsurface** comes from the element it was placed from (each joined element its row; panels of a curtain wall
also a row with the curtain wall); a **shade** from the element of its rule (a group: one row per member; the parts of a
curtain wall are in `shading-source.json`); a **space** from the IfcSpaces with at least half of their area in it, or
that cover at least half of it (compound and split rooms say so); an **exterior or ground surface** from the walls,
curtain walls, slabs or roofs of the IFC whose body lies on it (parallel within 2.5°, the plane inside the body ± 5 cm,
at least 2 % or 0.5 m² of the surface), and, for the part nothing lies on, from an exterior body nearer than its own
thickness (at most 0.5 m; the distance is in `note`). A wall not flagged `IsExternal` is never linked to an exterior or
ground wall when the IFC flags any. **Interior walls**: same rule between the two rooms. Interior floors and ceilings are
not looked up. Surfaces need the cached IFC inventory (`envelope-check`, or `ifc_openings.method: "inventory"`);
`deliver` never builds it: without it those rows say so. It takes a few seconds for a building of 200 rooms.

`ifc_map.load(project[, path])` reads it in both directions: `.osm(name or handle)` → rows with an element,
`.ifc(guid)` → rows of the OSM objects (a part of a screen gives its shades), `.reason(name)`; a delivery without the
file gives an empty map (`available` False).

**`thermal-register.csv` / `.json`: the thermal values the IFC declares** (`bim2osm.thermal_register`; also the
`thermal register` sheet of the model Excel). An input for a later tool (constructions are out of scope here): nothing in
the OSM, the constructions or the geometry uses it. Read from every IfcElement of the building IFC
(`ifc_openings.source` and `ifcplan.ifc`; the site IFCs of the shading rules are not read): its own property and quantity
sets and those of its type (`IfcRelDefinesByType`). Properties: U (`ThermalTransmittance`, its summer/winter variants,
`UValue`, `Heat Transfer Coefficient (U)`) and g (`SolarHeatGainCoefficient`, `SolarHeatGainTransmittance`, `g-value`,
`SolarFactor`, `SHGC`); names compared without case, spaces, hyphens or underscores. Per element and property (that
normalized name): when the element declares it, its type does not count (IFC rule); the same value in two of its sets
counts once (under the first set); two different values are two declarations (the element is in both rows and `note`
says so). The IFC reads in seconds, so nothing is cached. With no IFC or an IFC that declares nothing the files hold the
header and the reason in `note` (one row, `elements` 0); an IFC that cannot be read gets such a row with its
`source_file` and the other IFCs keep their rows; when the files cannot be written, `deliver` prints a warning and goes
on without them. The delivery never stops for the register.

| Column | What it is |
|---|---|
| `source_file`, `ifc_class`, `property`, `quantity` (U or g), `pset`, `source` (`occurrence` or `type`) | where the value is declared |
| `value`, `unit`, `unit_source` | the value as declared (not converted); unit: the property's own, else the IFC unit assignment for THERMALTRANSMITTANCEUNIT (SI shown as `W/(m2K)`), else `W/(m2K)` `assumed`; g is `-` (dimensionless) |
| `elements`, `class_total` | elements of the row; elements of that class in the file |
| `external`, `class_external` | the same, only those flagged `IsExternal` (element, else type): coverage of the envelope |
| `types`, `type_names` | the number of IFC type entities of the row's elements (two types with the same name, or none, are two) and their names |
| `possible_template`, `note` | `yes` when the property has **one value in its class carried by two or more types** (simple rule: a value to check, not a verdict); `note` also says when other classes declare the same value and when elements declare a second value |
| `guids` | the GlobalIds of the row's elements, space-separated. In the Excel sheet a cell longer than 32 767 characters is cut between two GUIDs and ends with `… (+N more, full list in thermal-register.csv)` |

The `.json` has the same rows plus `summary` (per source file, then per class and property: elements, class total of
that file, external, values), the sources, the note and the files that failed.

### viewer.html: the final 3D viewer

`bim2osm.viewer`; gates of phases 5 and 6, only to verify the model already built. One self-contained page (no network,
opens from `file://`; about 1 MB for 200 spaces). `deliver` writes it beside the OSM (a page that fails never stops the
delivery: it says why) and the review pages of phase 5 and phase 6 open it with **Open the 3D model**, from the revision
and from the approved copy on top. The phase 5 button opens the phase 6 revision delivered after it; `run --from 6`
delivers a new phase 6 revision without a new phase 5 one, so it points the button of the latest phase 5 revision at the
new viewer (the two link values in its `review.html`, nothing else, and the page hash in its `manifest.json`) and prints
`Phase 5 viewer button: ...`. An approved phase 5 revision is never touched (its files are hashed in
`98-log/state.yaml`): its button keeps the viewer of the compile it approved; nor is a revision never delivered (no
`manifest.json`). Alone:

```bash
bim2osm viewer <project> [--osm <file>] [--previous <file>|none] [--out <file>] [--lang en|es]
```

| | |
|---|---|
| OSM | `--osm`; default: the latest phase 6 revision, else the compiled OSM |
| Compared with | `--previous`; default: the phase 6 revision before that one; `none`: nothing |
| Written to | `--out`; default: beside the OSM of a revision that is not approved (its hash goes to `manifest.json`), else `99-work/viewer/viewer.html`: an approved package is never written to |
| Language | `--lang`; default: `project.json -> ui_language`, else English. Texts: `ui_strings/viewer/<lang>.json` |

What it shows: colour by boundary, surface type, space type, zone, storey, audit and IFC coverage, source, changes since
the previous revision; legend (click: only that; eye: hide), storeys, layers, cuts, explode, transparency; a card per
element (areas, orientation, WWR, partner, space, programme room, IFC source with GUID, link and share); isolate, search
by name, zone, space or IFC GUID; **To check** and **Marked**. Keys: `F` fit, `Esc` clear, `1`-`9` storey, `0` all.

| Source (optional) | Gives | Missing |
|---|---|---|
| `mapping.csv` | the IFC source of each object, or why it has none | said on the page; shades still show the id in their name |
| `audit.json` | G7 list, checks that fail | G2 to G8 computed from the OSM; G1 not shown |
| `envelope-check` (`99-work/agent/envelope/` of the project, or of the compile copy that holds the OSM, where `audit` writes it) | IFC coverage | not shown, also when it measured another OSM (`summary.json -> osm_sha256`): run `envelope-check` (or `audit`), then `viewer` |
| `openings-source.csv` | exterior IFC openings not modelled | not listed |
| approved programme | programme room of each space | not shown |
| previous revision | changes | no changes mode |

A source counts only when it is of *this* OSM (the folder of the OSM, or the compile whose `building.osm` is the same
file). **To check**: what the audit fails, small surfaces (G7, one row per surface, as many as the audit), partial
coverage, IFC elements not modelled, and **Could be better**: the pieces under the limits of the model check ("Model
check": 1.0 m²; 0.50 m for floors, ceilings and interior walls; 0.70 m for exterior walls; rooms of 1.2 m), and **For
information** (floors cut into many pieces), read from the surfaces of the OSM and grouped by cause with the same code as
the third tab of the editor (`model_check.of_model`); their marks in the scene have a switch and show while that list is
open. A vertical element is known by the frozen `<level>-verticals.json` of the compile; without it a stack out of line
shows as lines. What the editor sessions accepted is not known there.

**Changes** (`bim2osm.osm_changes`) are by geometry, never by name: same plane and orientation and under 1 % (or
0.02 m²) of difference = same; at least 30 % of overlap, or another boundary, type, air wall, construction or
transmittance = modified; the rest new or removed. Two compiles of one project may cut a floor in another place: pieces
of the same space (and of the same space on the other side) that together cover what the old ones covered are *same*,
and the list says how many.

**Marks** (approve, change, exclude, comment) stay in the browser and are exported to `feedback-3d.yaml`, in the same
`revisions/rev-<k>/` as `feedback.yaml`, never instead of it (`skills/bim2osm/references/human-agent.md`). Scene:
`src/bim2osm/viewer3d/` (`core.js`, `engine.js`, `check.js` shared with the third tab of the editor).

### Hand edits (`handedits`)

`bim2osm handedits <project> [--apply]` writes `06-model/revisions/rev-<k>/hand-edits.yaml` in the revision of the
edited file: the modeller's hand edits of the delivered OSM (phase 6 visual check; `skills/bim2osm/references/phases.md`
phase 6). It compares `<name>-edited.osm` (also found as `01-<name>-edited.osm`, saved next to the delivered file; or the
delivered file when it no longer matches the manifest) with the compiled `building.osm`; prints and writes
`hand-edits.yaml` (each edit and how it is kept). `--apply`: opening types of IFC openings → `ifc_openings.overrides`
(the GUID is the element recorded for the subsurface's name in `openings-source.json`, either method; for a joined
opening the element that fills most of that subsurface; a compile without final names falls back to the nearest IFC box
of the csv, rules method), only when every rectangle that override would retype got the same new type; when only some
rectangles of an opening were retyped (e.g. one piece of a window across two storeys) the edit stays a patch and
`hand-edits.yaml` says why; added / removed / reshaped subsurfaces and shades, and types without an IFC source →
`99-work/agent/hand-edits/patch.json` (accumulated over rounds), replayed after the full compile by geometry; an entry
the compile already produces is skipped. Changes the OpenStudio Application makes by itself (rendering colours,
facility) are ignored; any other object change is listed as NOT KEPT. After `--apply`, compile again with
`run --from 5`.

## Outside the workflow

### Export

`bim2osm.export`: the delivered OSM in other formats, optional. It never changes the project's state, gates, README,
hashes or the OSM (its sha256 is checked before and after); it writes only its output folder.

```bash
bim2osm export <project> [--to idf,gbxml,gltf] [--osm <file>] [--out <dir>]
```

| | |
|---|---|
| Source | `--osm`; default: the approved phase 6 model (`06-model/<name>.osm`, disposition approved or approved-with-corrections), whose sha256 must be the one recorded at the approval (`98-log/state.yaml` → `gates.phase-6.hashes`): if the approved OSM was edited after it, the export stops (`ERROR`, exit 1; approve phase 6 again, or `--osm` to export that file anyway). Phase 6 not approved (no gate, rework-required) or stale: its latest revision, with a `WARNING` line |
| Formats | `--to`, comma separated, default all three: `idf` (EnergyPlus), `gbxml`, `gltf`; another name: exit 2 with the list |
| Written to | `--out`; default `<project>/export/` (no gate, package or README reads it): `<osm stem>.idf`, `.gbxml.xml`, `.gltf` (one file, buffers inside), `.gbxml-ids.json` |
| Translators | OpenStudio's own (`energyplus.ForwardTranslator`, `gbxml.GbXMLForwardTranslator`, `gltf.GltfForwardTranslator`); no geometry of ours. The OSM is loaded in memory and never saved |

Two fixes, in the gbXML text only: (a) an `id` that is not a valid `xs:ID` (a name with `+`, e.g.
`1.12-Living-room-+-hall`) gets characters outside `[A-Za-z0-9_.-]` as `_` (`_2`, `_3`... if it collides; same result
every time) and every `*IdRef` follows; the original name stays in `<Name>` and the map old → new in `.gbxml-ids.json`.
(b) OpenStudio writes each shading group as a `<Space>` with no zone or area (`IFC building shading` → an empty
`Space id="IFC_building_shading"`) and points every shade at it with `AdjacentSpaceId`; a gbXML shade has no adjacent
space, so that Space and those references are removed (the shades stay). Then the gbXML is validated with OpenStudio's
schema validator and read back (`GbXMLReverseTranslator`): floor area, total surface area and exterior glazing area must
equal the source within 0.01 m² (unrounded). Exit 1 if a format is not written, a translator reports errors, an id is
left not valid, the schema is not valid, the round trip differs or the source OSM changed (each one an `ERROR` line).
The summary prints each file with size, seconds and the translator's warnings and errors. Each format takes a few
seconds for 200 spaces. Not tested: opening the files in other software.

### Free-floating run (`freefloat`)

`bim2osm freefloat <project>`: an annual EnergyPlus run without loads or HVAC → `99-work/03-schema/free-floating/`.
Optional; it is not a phase and has no folder in the project.

### Verify against a reference (`verify`)

| Command | Output |
|---|---|
| `bim2osm verify <project> [--against x.osm]` | compares a plan draft of the earlier route (below) with a reference OSM (default `project.json → reference_osm`) → `verify.json`; exit 1 if a tolerance fails. Never feeds back into the draft. `--rooms` also compares applied rooms with the reference spaces (needs `applied.dfjson`) |
| `bim2osm verify <project> --floor-areas [--against x.osm] [--osm model.osm]` | `99-work/03-schema/verify-floor-areas.json/.md`: each reference space against the model space it overlaps most at the same floor level, by the union of its drawn Floor surfaces; totals per floor level; Δ beyond 2 % listed. `Space.floorArea` of the reference is shown but never used (it can differ from the floor polygon) |

### Baseline tables (`baseline`)

`bim2osm baseline <osm> --out <dir>`: CSV tables + `baseline.md` of a reference OSM (geometric baseline).

## Earlier route (plan drafts by tree splitting)

An earlier route builds a Dragonfly draft from IFC areas (`route: "ifc-areas"`) or from a plan silhouette or polygon,
refined by splitting volumes into a tree. It is kept for projects that use it; the six-phase workflow above does not
need it. DWG routes are on the [roadmap](reference/roadmap.md).

```json
{
  "name": "example",
  "route": "ifc-areas",
  "ifc": "00-inputs/ifc/model.ifc",
  "envelope_area": "<IfcSpace LongName of the building footprint area>",
  "base_storey": "<IfcBuildingStorey name of the ground floor>",
  "top_storey": "<IfcBuildingStorey name giving the roof height>",
  "area_grid": [500.0, 250.0],
  "dwg_backdrop": {"L0": "99-work/dxf/plan.dxf"},
  "reference_osm": "00-inputs/reference/reference.osm",
  "epw": "00-inputs/weather/weather.epw"
}
```

| Step | Command | Output (under `<project>/draft/`) |
|---|---|---|
| Extract | `bim2osm extract <project>` | `draft.dfjson`, `provenance.json`, `unresolved.json`, `area_hints.json` |
| Review | `bim2osm review <project>` | `review/<plate>.svg/.png`, `review/review.json`: a human looks at these |
| Cuts from DXF | `bim2osm cuts <project> cuts.dxf [--layer SPLIT]` | appends one `split` op per line/closed polyline (by handle) to `operations.json`; idempotent |
| Apply | `bim2osm apply <project>` | `applied.dfjson`, `applied.json` (status per op, model sha256); exit 1 if an op is rejected |
| Propose | `bim2osm propose <project> [--plate P]` | agent room proposal for a plate from the plan backdrop |
| Stack | `bim2osm stack <project> [--simulate]` | building shell: floor silhouettes → families → stacked OSM |
| Build | `bim2osm build <project> [--no-simulate]` | `build/draft.osm` (from `applied.dfjson` if present), `build/sim/` (EnergyPlus) |

### Tree refinement

```
bim2osm split <project> L0 --k 3                        # plate -> 3 volumes (each >= 20 %, near-convex)
bim2osm split <project> L0.2 --k 2 --min-fraction 0.05  # lower the minimum where a small room matters
bim2osm cut   <project> 1.0,2.0 5.0,2.0 --by modeller   # manual cut along a polyline (x,y in the draft frame)
bim2osm done  <project> L0.2.3 L0.3.1                   # close branches
bim2osm level <project>                                 # draft/tree/level-NN.png + .dxf (VOLUMES, SPLIT)
bim2osm cuts  <project> my-lines.dxf --mode lines       # human cuts drawn on SPLIT over level-NN.dxf
```

Each split is a set of face-carving ops (origin `agent`) appended to `operations.json` and applied.

### operations.json

Ordered list applied to `draft.dfjson`. Every op needs an `origin` (who/what produced it). Ops: `split` (`line` |
`polyline` | `polygon`; `targets`: list or `"auto"` = every room the cut crosses by more than 0.30 m),
`split_vertical` (polygon on rooms of several stories), `join` (`targets`, `name`), `set_height` (`target`,
`floor_to_ceiling`), `repeat_story` (`story`, `new_story`, `floor_z`), `rectify` (`target`, `segments`, `tolerance`).
Children are named by `names: [{"name", "at": [x, y]}]` (the child containing the point), else `<target>-<n>`. An op
that fails a check (cut does not cross, areas do not add up, detailed sub-faces crossed, unknown target, duplicate
name…) is rejected, nothing of it is applied, and the following ops are skipped. Same draft + same ops = same model
sha256.

## Projects made by earlier versions

A project made by an earlier version of bim2osm with `"layout": 1` (format 1) is converted to the current layout with
`bim2osm migrate <project> [--dry-run] [--to-workspace]`: approved files are not changed, so no gate goes stale;
`--dry-run` lists the moves and touches nothing; `--to-workspace` also moves it into the workspace. A project without a
`layout` key (format 0) keeps working with its earlier commands and is not migrated; `run --from` and `approve` do not
apply to it. `run` and `approve` also accept the earlier phase ids (`0`, `1.1`, `2.1`, `2.2`, `2.3`, `3.1`, also
written `PH2.2` or `F2.2`).

Tests, checks and contributing: [Contributing](reference/contributing.md).
