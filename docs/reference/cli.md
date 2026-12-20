# CLI reference

Every command of `bim2osm`, generated from the tool itself (`scripts/docs_cli_reference.py`). `<project>` is a bare name in the workspace or a path. Run `bim2osm <command> --help` for the same text.

## Projects and approvals

| Command | What it does |
|---|---|
| [`workspace`](#workspace) | where projects live: `init [path]` creates the workspace and records it in ~/.config/bim2osm/config.yaml; `list` shows its projects; `where` prints its path |
| [`ingest`](#ingest) | copy source files into the project's inputs folder (00-inputs/<type>/) with sha256sums.txt and inventory.md; creates the project when new; IfcSite checks; --reference, --remove |
| [`status`](#status) | gates and the last run/editor times; rewrites the project's README.md |
| [`run`](#run) | run a phase (--from 1-6) and the next ones up to the first approval or editor; phases 5-6: [integrate the rooms editor session] -> schema -> audit -> lists -> sheets -> report -> deliver; stops at the first failure |
| [`approve`](#approve) | close the gate of phase(s): copy the latest revision to the phase folder, hashes in 98-log/state.yaml, README.md |
| [`migrate`](#migrate) | bring a project made by an earlier version of bim2osm (format 1) to the current folder layout (numbered phase folders, rev-01 revisions); --to-workspace also moves it into the workspace. Approved files are not changed |

### workspace

where projects live: `init [path]` creates the workspace and records it in ~/.config/bim2osm/config.yaml; `list` shows its projects; `where` prints its path

```text
bim2osm workspace [-h] {init,list,where} [path]
```

| Argument | Meaning |
|---|---|
| `action` | one of: `init`, `list`, `where` |
| `path` | init: the workspace folder (default ~/bim2osm-workspace) |

### ingest

copy source files into the project's inputs folder (00-inputs/<type>/) with sha256sums.txt and inventory.md; creates the project when new; IfcSite checks; --reference, --remove

```text
bim2osm ingest [-h] [--force] [--reference FILE_OR_DIR [FILE_OR_DIR ...]] [--remove INPUTS_PATH [INPUTS_PATH ...]] project [files ...]
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `files` |  |
| `--force` | replace an input that is already there with another hash |
| `--reference` | copy to <inputs>/reference/ (a directory recursively, under its own name), any extension; never read as the building IFC |
| `--remove` | take an input out (path relative to the inputs folder, a file or a folder): moved to 99-work/removed-inputs/, its sha256sums.txt line dropped, inventory rewritten |

### status

gates and the last run/editor times; rewrites the project's README.md

```text
bim2osm status [-h] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |

### run

run a phase (--from 1-6) and the next ones up to the first approval or editor; phases 5-6: [integrate the rooms editor session] -> schema -> audit -> lists -> sheets -> report -> deliver; stops at the first failure

```text
bim2osm run [-h] [--from PHASE] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--from` | run phase 1-6 (or the phase folder name, e.g. 05-openings_shading_zones) and the next ones up to the first gate or editor; earlier phases must be approved |

### approve

close the gate of phase(s): copy the latest revision to the phase folder, hashes in 98-log/state.yaml, README.md

```text
bim2osm approve [-h] [--with-corrections] project phase [phase ...]
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `phase` | 1-6 (or the phase folder name, e.g. 04-rooms) |
| `--with-corrections` | disposition approved-with-corrections |

### migrate

bring a project made by an earlier version of bim2osm (format 1) to the current folder layout (numbered phase folders, rev-01 revisions); --to-workspace also moves it into the workspace. Approved files are not changed

```text
bim2osm migrate [-h] [--dry-run] [--to-workspace] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--dry-run` | list the moves and rewrites, touch nothing |
| `--to-workspace` | move the project into <workspace>/projects/ first |

## Phase steps

| Command | What it does |
|---|---|
| [`dossier`](#dossier) | phase 1: building and project dossier -> dossier.json (99-work) + review.html and project_summary.pdf in the phase 1 revision |
| [`ifcplan`](#ifcplan) | plan set from an IFC: one section per storey as a vector PDF the PDF chain reads, plus the IfcSpace programme (99-work/02-plans/ifcplan/) |
| [`normalize`](#normalize) | phase 2 step: vector PDF views -> normalized plan per storey (99-work/02-plans/) |
| [`programme`](#programme) | phase 2 programme from the IfcSpace of ifcplan -> the next phase 2 revision (CSV, Excel, registers, exclusions, checks, plans with rooms) |
| [`schema`](#schema) | phases 3-6 step: normalized plan -> energy schema (outlines, rooms, openings, zones) -> compiled OSM |
| [`rooms`](#rooms) | phase 4 step: interior room proposal for one storey -> DXF + image |
| [`board`](#board) | the editor of phases 3 and 4 (local server): outlines and verticals, rooms, 3D preview; Close phase 3 / Close phase 4 |
| [`openings`](#openings) | phase 5 step (projects without IFC openings): exterior windows and doors read from the plan -> JSON + image |
| [`audit`](#audit) | geometry audit of 99-work/03-schema/building.osm (OpenStudio/EnergyPlus, G1-G11; G9/G10 run envelope-check when the project reads openings or shading from an IFC) |
| [`lists`](#lists) | rooms, spaces, surfaces, subsurfaces of 99-work/03-schema/building.osm -> CSV |
| [`sheets`](#sheets) | A3 plans and sections drawn from the compiled OSM -> 99-work/03-schema/sheets/ |
| [`report`](#report) | verification and assumptions report -> 99-work/03-schema/report.md + .pdf |
| [`deliver`](#deliver) | phase 6 delivery: OSM, plans, reports, model Excel, 3D viewer, manifest with hashes |
| [`model-report`](#model-report) | phase 6 model report: how the model was made and what it is -> model-report.pdf in the latest phase 6 revision |
| [`viewer`](#viewer) | phases 5 and 6: the final 3D viewer of a delivered OSM: one self-contained viewer.html (deliver writes it too) |
| [`envelope-check`](#envelope-check) | phases 5 and 6: measured check: every opening and shading element of the IFC against the OSM -> 99-work/agent/envelope/ (CSV, facade elevations, shading plan) |
| [`handedits`](#handedits) | phase 6 visual check: the modeller's hand edits of the delivered OSM -> hand-edits.yaml; --apply keeps them (IFC overrides + a patch replayed after each compile) |

### dossier

phase 1: building and project dossier -> dossier.json (99-work) + review.html and project_summary.pdf in the phase 1 revision

```text
bim2osm dossier [-h] [--out OUT] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--out` | folder for both files (default: work folder + the phase 1 revision) |

### ifcplan

plan set from an IFC: one section per storey as a vector PDF the PDF chain reads, plus the IfcSpace programme (99-work/02-plans/ifcplan/)

```text
bim2osm ifcplan [-h] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |

### normalize

phase 2 step: vector PDF views -> normalized plan per storey (99-work/02-plans/)

```text
bim2osm normalize [-h] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |

### programme

phase 2 programme from the IfcSpace of ifcplan -> the next phase 2 revision (CSV, Excel, registers, exclusions, checks, plans with rooms)

```text
bim2osm programme [-h] [--rev REV] [--out OUT] [--no-images] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--rev` | revision folder name (default: the next free one) |
| `--out` | folder (default: the phase 2 revision folder) |
| `--no-images` | skip the plan images |

### schema

phases 3-6 step: normalized plan -> energy schema (outlines, rooms, openings, zones) -> compiled OSM

```text
bim2osm schema [-h] [--simulate | --draft-only | --massing-draft | --approved-rooms] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--simulate` | also run EnergyPlus (project epw) |
| `--draft-only` | simple outline proposal from the energy_draft config; no OSM |
| `--massing-draft` | compile approved variable-height energy_draft volumes to a coarse OSM |
| `--approved-rooms` | compile approved room sets and explicit vertical stacks to an audited OSM |

### rooms

phase 4 step: interior room proposal for one storey -> DXF + image

```text
bim2osm rooms [-h] --level LEVEL [--force] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--level` |  |
| `--force` | replace an existing <level>-rooms.dxf |

### board

the editor of phases 3 and 4 (local server): outlines and verticals, rooms, 3D preview; Close phase 3 / Close phase 4

```text
bim2osm board [-h] [--port PORT] [--reset] [--host HOST] [--integrate [TARGET]] [--stage {rooms,outline}] [--freeze-outlines] [--sandbox] [--apply STEPS] [--reopen] [--diff BACKUP] [--level LEVEL] [--echo FEEDBACK] [--compare FEEDBACK] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--port` |  |
| `--reset` | start a new session from the automatic proposal |
| `--host` | interface to listen on (default: this machine only) |
| `--integrate` | what Close phase 4 does, without the page: write the approved rooms into the compile copy (99-work/05-compile/) and the phase 4 package |
| `--stage` | one tab only: outline = phase 3 outlines and verticals; rooms = phase 4 rooms. Without it the page has both |
| `--freeze-outlines` | what Close phase 3 does, without the page: write the approved outlines as 99-work/03-schema/<level>-envelope.json |
| `--sandbox` | run the editor on a throwaway copy of the project (temporary folder); the original is never written |
| `--apply` | apply agent steps (YAML: level, ops, why) to the session: backup + before/after image |
| `--reopen` | with --apply: steps may reopen an approved level |
| `--diff` | before (a backup session.json) / after (the live session) image per changed level |
| `--level` | with --diff: only this level |
| `--echo` | restate a feedback file as actions (no change) |
| `--compare` | replay a feedback file and compare it with the approved rooms_ops (closed cases) |

### openings

phase 5 step (projects without IFC openings): exterior windows and doors read from the plan -> JSON + image

```text
bim2osm openings [-h] --level LEVEL project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--level` |  |

### audit

geometry audit of 99-work/03-schema/building.osm (OpenStudio/EnergyPlus, G1-G11; G9/G10 run envelope-check when the project reads openings or shading from an IFC)

```text
bim2osm audit [-h] [--osm OSM] [--explain] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--osm` | another OSM (e.g. one saved from SketchUp) |
| `--explain` | one location image per G1 geometry warning (99-work/03-schema/g1-NN.png) |

### lists

rooms, spaces, surfaces, subsurfaces of 99-work/03-schema/building.osm -> CSV

```text
bim2osm lists [-h] [--osm OSM] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--osm` | another OSM (e.g. one saved from SketchUp) |

### sheets

A3 plans and sections drawn from the compiled OSM -> 99-work/03-schema/sheets/

```text
bim2osm sheets [-h] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |

### report

verification and assumptions report -> 99-work/03-schema/report.md + .pdf

```text
bim2osm report [-h] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |

### deliver

phase 6 delivery: OSM, plans, reports, model Excel, 3D viewer, manifest with hashes

```text
bim2osm deliver [-h] [--out OUT] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--out` | folder (default 99-work/delivery/; run --from 5 and --from 6 write into the phase 6 revision) |

### model-report

phase 6 model report: how the model was made and what it is -> model-report.pdf in the latest phase 6 revision

```text
bim2osm model-report [-h] [--out OUT] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--out` | PDF path (default: the latest phase 6 revision; the report of an approved revision is not rewritten) |

### viewer

phases 5 and 6: the final 3D viewer of a delivered OSM: one self-contained viewer.html (deliver writes it too)

```text
bim2osm viewer [-h] [--osm OSM] [--previous PREVIOUS] [--out OUT] [--lang {en,es}] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--osm` | another OSM (default: the latest phase 6 revision, else the delivery or the compile) |
| `--previous` | OSM to compare with (default: the revision before; none = no comparison) |
| `--out` | default: viewer.html beside the OSM of a revision that is not approved, else 99-work/viewer/viewer.html |
| `--lang` | language of the page (default: ui_language of project.json, else English) |

### envelope-check

phases 5 and 6: measured check: every opening and shading element of the IFC against the OSM -> 99-work/agent/envelope/ (CSV, facade elevations, shading plan)

```text
bim2osm envelope-check [-h] [--osm OSM] [--refresh] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--osm` | OSM to check (default: the compile copy's building.osm) |
| `--refresh` | read the IFC again (the inventory is cached by IFC hash) |

### handedits

phase 6 visual check: the modeller's hand edits of the delivered OSM -> hand-edits.yaml; --apply keeps them (IFC overrides + a patch replayed after each compile)

```text
bim2osm handedits [-h] [--apply] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--apply` | write the overrides into project.json and the patch |

## Outside the workflow

| Command | What it does |
|---|---|
| [`export`](#export) | optional, outside the gates: the delivered OSM (approved phase 6) as IDF, gbXML and/or glTF with OpenStudio's translators -> <project>/export/ (state, README and OSM untouched) |
| [`freefloat`](#freefloat) | annual free-floating EnergyPlus run (no loads, no HVAC) -> 99-work/03-schema/free-floating/ |
| [`baseline`](#baseline) | geometric baseline tables (CSV + baseline.md) of a reference OSM |
| [`verify`](#verify) | compare the draft with a reference OSM (never feeds back) |

### export

optional, outside the gates: the delivered OSM (approved phase 6) as IDF, gbXML and/or glTF with OpenStudio's translators -> <project>/export/ (state, README and OSM untouched)

```text
bim2osm export [-h] [--to TO] [--osm OSM] [--out OUT] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--to` | formats, comma separated: idf, gbxml, gltf (default: all three) |
| `--osm` | another OSM (default: the approved phase 6; if not approved, its latest revision, with a warning) |
| `--out` | folder (default <project>/export) |

### freefloat

annual free-floating EnergyPlus run (no loads, no HVAC) -> 99-work/03-schema/free-floating/

```text
bim2osm freefloat [-h] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |

### baseline

geometric baseline tables (CSV + baseline.md) of a reference OSM

```text
bim2osm baseline [-h] --out OUT osm
```

| Argument | Meaning |
|---|---|
| `osm` |  |
| `--out` | output folder (keep it under data/) |

### verify

compare the draft with a reference OSM (never feeds back)

```text
bim2osm verify [-h] [--against AGAINST] [--rooms] [--floor-areas] [--osm OSM] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--against` | reference OSM (default: project.json reference_osm) |
| `--rooms` | also compare applied rooms with reference spaces (needs applied.dfjson) |
| `--floor-areas` | compare drawn floor polygons of 99-work/03-schema/building.osm with the reference (never Space.floorArea) |
| `--osm` | with --floor-areas: the model OSM (default 99-work/03-schema/building.osm) |

## Earlier route (plan drafts by tree splitting)

| Command | What it does |
|---|---|
| [`extract`](#extract) | draft (Dragonfly) + provenance + unresolved + area hints |
| [`review`](#review) | SVG/PNG per plate over the plan backdrop, review.json |
| [`apply`](#apply) | apply draft/operations.json -> applied.dfjson + applied.json |
| [`cuts`](#cuts) | read cut lines from a DXF layer into operations (with handles) |
| [`split`](#split) | tree step: split a volume into k near-convex children |
| [`cut`](#cut) | manual cut: split the volumes a polyline divides (x,y x,y ...) |
| [`done`](#done) | tree step: close a branch (volume needs no more splits) |
| [`level`](#level) | image + DXF of the current volumes (next review / SketchUp pass) |
| [`propose`](#propose) | agent room proposal for a plate from the plan backdrop |
| [`stack`](#stack) | building shell: floor silhouettes -> families -> stacked OSM |
| [`build`](#build) | draft (or applied, if present) -> OSM (+ EnergyPlus) |

### extract

draft (Dragonfly) + provenance + unresolved + area hints

```text
bim2osm extract [-h] project
```

| Argument | Meaning |
|---|---|
| `project` | project folder with project.json |

### review

SVG/PNG per plate over the plan backdrop, review.json

```text
bim2osm review [-h] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |

### apply

apply draft/operations.json -> applied.dfjson + applied.json

```text
bim2osm apply [-h] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |

### cuts

read cut lines from a DXF layer into operations (with handles)

```text
bim2osm cuts [-h] [--layer LAYER] [--plate PLATE] [--mode {faces,lines}] project dxf
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `dxf` | DXF with the cut lines (same drawing as the backdrop) |
| `--layer` |  |
| `--plate` | plate whose review registration maps DXF -> draft |
| `--mode` | faces: polygonize all SPLIT lines (order-free); lines: one op per line |

### split

tree step: split a volume into k near-convex children

```text
bim2osm split [-h] --k K [--min-fraction MIN_FRACTION] [--min-solidity MIN_SOLIDITY] project room
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `room` | volume id (see the last level image) |
| `--k` |  |
| `--min-fraction` | each child >= this share |
| `--min-solidity` | area / convex hull of each detached child (the remainder is free) |

### cut

manual cut: split the volumes a polyline divides (x,y x,y ...)

```text
bim2osm cut [-h] --by BY [--note NOTE] project points [points ...]
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `points` | vertices as x,y in the draft frame |
| `--by` | who decided the cut |
| `--note` |  |

### done

tree step: close a branch (volume needs no more splits)

```text
bim2osm done [-h] project rooms [rooms ...]
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `rooms` |  |

### level

image + DXF of the current volumes (next review / SketchUp pass)

```text
bim2osm level [-h] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |

### propose

agent room proposal for a plate from the plan backdrop

```text
bim2osm propose [-h] [--plate PLATE] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--plate` |  |

### stack

building shell: floor silhouettes -> families -> stacked OSM

```text
bim2osm stack [-h] [--simulate] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--simulate` | also run EnergyPlus (project epw) |

### build

draft (or applied, if present) -> OSM (+ EnergyPlus)

```text
bim2osm build [-h] [--no-simulate] project
```

| Argument | Meaning |
|---|---|
| `project` | a bare name in the workspace, or a path |
| `--no-simulate` |  |
