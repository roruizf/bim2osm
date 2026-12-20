# 01 Overview

bim2osm builds the **geometry baseline** of an energy model: an OpenStudio `.osm` whose geometry is fixed and
audited, representing the building built but uninhabited (generic constructions per surface type, no loads, no HVAC).
Simulation scenarios (constructions, loads, HVAC, schedules) are forked from it afterwards; they are not part of
bim2osm.

![The six phases in three groups, what each one produces and where the modeller approves it](../assets/diagrams/phases.svg)

The workflow has six phases. Each phase ends with an **approval**: bim2osm leaves a small package and a `review.md`
in the phase folder, the modeller reads it and answers (approve, or correct by ID), and only then does the next phase
start. The phases are grouped in three groups: Prepare (1, 2), Build the geometry (3, 4, 5) and Deliver (6).

| Group | Phase | Question | Model when it closes |
|---|---|---|---|
| Prepare | 1 Open the project | What may the agent know before reading the drawings? | none (card + dossier) |
| Prepare | 2 Read the building | *What* will be modelled? | normalised plan + room programme |
| Build the geometry | 3 Fix outlines and verticals | Where are the outline of every storey and the vertical stacks? | outlines and verticals frozen |
| Build the geometry | 4 Draw the rooms | What is the exact polygon of every room? | energy schema complete |
| Build the geometry | 5 Define openings, shading and zones | Which openings, shading and thermal zones does the model carry? | rules for openings, shading, space types and zones |
| Deliver | 6 Compile, audit and deliver | Is this OSM accepted as the baseline? | OSM frozen |

## A project folder

`bim2osm ingest` creates it; `bim2osm status <project>` says where it is and rewrites its `README.md`. Projects
live in the workspace (`~/bim2osm-workspace` by default, or the folder given to `bim2osm workspace init`), so a bare
name such as `vtt-office-helsinki-pkg` is enough in every command; a path works too.

```
<project>/
  README.md                  state per phase, what is missing, how to resume
  00-inputs/                 the received files (ifc/, pdf/, dwg/, weather/, …) each with its sha256sums.txt, and inventory.md
  01-open_project/           one folder per phase, numbered with the phase number
  02-read_building/
  03-outlines_verticals/
  04-rooms/
  05-openings_shading_zones/
  06-model/
  98-log/                    state.yaml (approvals, hashes), timing, editor-feedback/
  99-work/                   for the code and the agent: project.json, machine intermediates (never needed to review a phase)
```

In each phase folder: the approved files and `review.md` on top, every delivered revision in `revisions/rev-<k>/`
(`rev-01`, `rev-02`…) with the modeller's `feedback.yaml`, and the machine files of the phase in `verification/`. An older
project (other folder names, `log/`, `_work/`, `project.json` at the root) is converted with `bim2osm migrate <project>`.

## The commands a modeller meets

| Command | When |
|---|---|
| `bim2osm ingest <project> <files…>` | new project, or a new input |
| `bim2osm status <project>` | any time: where is the project |
| `bim2osm run <project> --from <phase>` | run a phase 1–6 (and the next ones up to the first approval) |
| `bim2osm approve <project> <phase>` | after the modeller's "ok" |
| `bim2osm board <project>` | the editor of phases 3 and 4 (one page: tab 1 outlines and verticals, tab 2 rooms, tab 3 3D preview) |

Full reference: [`docs/USAGE.md`](../USAGE.md).
