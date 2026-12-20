# 02 Phase 1 · Open the project

**Question:** what may the agent know before reading the drawings?
**Result:** an approved project card and a description of the building. There is no model yet.

Phase 1 holds only what exists at the first moment of a real project: the files received, what the client or the modeller
declares, the location and the climate. Nothing in phase 1 is read or interpreted from the drawings. North, areas, rooms
and plan thumbnails belong to phase 2.

## What the modeller decides

| Decision | Example (BIM4LCA office, concrete) | Where it ends up |
|---|---|---|
| Which file is the source, when there are several | three IFCs received (architecture, terrain, HVAC); the architect's Revit IFC is the source of the geometry, the terrain IFC is kept for the site shading of phase 5, the HVAC IFC for the conditions of phase 5 | card `sources`, `D-01` |
| What the model is for | geometry baseline for an ASHRAE 90.1-2022 Appendix G model (declared in the brief) | card `purpose` |
| Which optional blocks are on | openings & shading on, zones on (switched on in a second revision), room → space off | card `activation` (copied to `project.json`) |
| Where the building is | the IfcSite of the source: Uusimaa, Finland, about 34 km north of Helsinki; the same as the site plan and the brief | card `location` |
| Which weather file | Helsinki-Vantaa airport (TMYx 2011–2025), 19 km from the site, climate zone 6A | `00-inputs/weather/`, `project.json → epw` |
| What the storeys of the IFC are | *Sea Level* and *Foundation* are reference levels, *Level_02a_Parking* the split level of the car park: none of them is a storey | `D-02`, then `project.json → ifcplan` in phase 2 |

Every value carries its provenance: `declared` (someone said it), `read` (from a file), `read (web, <date>)` (from a web
page), `default` (the method's default), *Pending* (someone can still resolve it), *Unknown*, or **N/A** (does not apply,
e.g. the client of a public example). A default is never silent: it is a `D-` "default accepted".

## What to open

| File | What it is |
|---|---|
| `01-open_project/revisions/rev-<k>/review.html` | open this first: the building, then the five points to confirm |
| `01-open_project/revisions/rev-<k>/project_summary.pdf` | the record (2 pages); nothing to answer in it |
| `01-open_project/revisions/rev-<k>/project-card.yaml` | the card itself (machine-readable); once delivered, in that revision's `verification/` |
| `01-open_project/review.md` | what was measured and the questions of this approval |
| `00-inputs/inventory.md` | what `ingest` measured in every received file |

## Commands

```bash
# 1. create the project (a bare name is created in the workspace) and copy the inputs
#    (originals are never modified; each file is hashed)
bim2osm ingest <project> path/to/model.ifc path/to/weather.epw path/to/weather.stat

# 2. the agent (or the modeller) writes the card draft in 01-open_project/revisions/rev-01/project-card.yaml
#    and what no file holds in 99-work/agent/dossier.yaml (the building, registers, documents received)

# 3. build the review page and the summary
bim2osm run <project> --from 1

# 4. after the modeller's "ok"
bim2osm approve <project> 1            # add --with-corrections if a comment changes nothing on the page
```

`ingest` measures, without interpreting: IFC schema, authoring tool, length unit, storeys with their elevation, counts
of IfcSpace, IfcWindow and IfcDoor, the IfcSite (latitude, longitude, address, coordinate system); for the weather file
the station, its coordinates, heating and cooling degree-days and monthly means; from the `.stat` the ASHRAE climate
zone and the Köppen class.

## Reading the package

**`review.html` is the page to work with.** Three steps, and one more, *Questions*, when the agent has any:

1. **The building.** A complete first description for someone who does not know the project: what it is, the storeys, the
   drawings as received, and nine aspects (site, shape, uses, windows, walls, shading, heating and ventilation, lighting,
   operation), each with why it matters for the model. A table says which parts are inside the thermal envelope
   and, separately, which system they have: the clue phase 2 works from. Technical systems are described in general terms; details come when
   a phase needs them. It ends with what is still open and when each point is settled.

   ![First step, the building: an office building with a basement and five storeys](img/phase1/review-building.png)

2. **Decisions.** Five points: source, location, climate, purpose and extent of the model. An empty box confirms the point;
   anything written corrects it. Below, what is already agreed, what the
   agent proposes by default and what stays open, with room for a comment.

   ![Second step, decisions](img/phase1/review-decisions.png)

3. **Send.** It says what you corrected, or that all is confirmed, and saves `feedback.yaml`.

   ![Third step, send](img/phase1/review-send.png)

**`project_summary.pdf` is the record.** Two pages with the same data: page 1 has the building, the five points with their
origin and what is open; page 2 has the building in detail, what is agreed and the documents received. Its heading says
*Proposed* until the approval, and *Approved starting point* with the date after it.

![Project summary, page 1](img/phase1/project-summary.png)

## When the program does not close the phase

`bim2osm approve <project> 1` stops, changes nothing and lists every reason when: no building model, scale or coordinates were
received; one of the five points has no value or no origin; the source is not among the files received, or several building
models were received and none is chosen; a question without a recommended option has no answer; or the modeller corrected
something that the revision does not show yet. For a correction, `bim2osm run <project> --from 1` opens the next revision
with the same card: the agent corrects it there, runs the command again and shows it. The answered revision stays as it was.

On approval the source, the weather file, the location and the optional blocks go from the card to `project.json`; nobody
copies them by hand.

## Warning signs

- **The source is a re-model, not the responsible discipline's model.** An IFC rebuilt in another tool by another
  office can differ from the architect's model (another site, other storeys). Prefer the architect's own export, and
  record the others in its `candidates` with the reason.
- **Two coordinates disagree** (IfcSite, address, coordinate system). Record it as an `H-` with the phase that uses
  the site (phase 5: terrain and site shading) instead of guessing.
- **The weather station is far or in another climate** (coast vs inland, an airport tens of km away). Compare distance,
  degree-days and climate zone before choosing; the page shows the chosen one.
- **"Pending" where nothing can be resolved.** A field that does not apply must be N/A, not Pending.
- **Anything measured or interpreted from the drawings in phase 1** (north, areas, room counts as rooms): it belongs to phase 2. The drawings are only shown.
- **An input changes after approval.** Every run re-checks the hashes and stops; re-ingest with `--force` only if the
  change is intended, and amend the card.

## What phase 1 enables

Phase 2 reads the drawings knowing which sources count and what the model is for; the activation decides which optional
blocks are on; site and climate feed phase 5 (site shading) and phase 6 (the audit run); the input hashes freeze the
sources.
