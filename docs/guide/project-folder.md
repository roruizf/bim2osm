# Project folder

A project is one folder in the workspace (`~/bim2osm-workspace/projects/<project>/`). There is one folder per
phase of the workflow, numbered with the phase number, so any file browser lists them in the order you meet them:
inputs first, the model last, the machine's files at the end.

```text
<project>/
  README.md                    written by bim2osm: state of each gate, what is missing, how to resume
  00-inputs/                   what you were given, copied and hashed (never the originals)
    ifc/  pdf/  dwg/  weather/  context/  reference/
    <type>/sha256sums.txt      one line per file, `sha256sum -c` format
    inventory.md               what each file holds, measured
  01-open_project/             phase 1: project card and building dossier
  02-read_building/            phase 2: plan normalisation and room programme
  03-outlines_verticals/       phase 3: outline per storey and vertical stacks
  04-rooms/                    phase 4: one polygon per room
  05-openings_shading_zones/   phase 5: openings, shading, thermal zones
  06-model/                    phase 6: the delivered model (below)
  98-log/                      state.yaml (gates, revisions, hashes), timing, editor-feedback/
  99-work/                     for the code and the agent; never shown at a gate
    project.json               the configuration every command reads
    01-open_project/           phase 1: data of the dossier
    02-plans/                  phase 2: the normalised plan of each storey
    03-schema/                 phases 3-6: the energy schema, the editors' sessions, the compiled model
    05-compile/                phase 5: the copy of the project that is compiled
    06-model_report/           phase 6: images and tables of the model report
    agent/                     the agent's notes, every phase
```

Names are lower case, with `-` between their parts and `_` where a space would be (`05-openings_shading_zones`);
no folder has a one-letter name, and the machine folders inside `99-work/` carry the number of the phase that creates them. `project.json` is in `99-work/` because it is for the code and the agent: kept out
of the way, it is not edited or deleted by mistake. File names written by the tool are lower case too; the files you
were given keep their names in `00-inputs/`.

## Inside a phase folder

```text
04-rooms/
  review.md                    what to look at, what was measured, the questions; then "approved (rev-02, date)"
  n00-rooms.png  …             the approved package: the files of the approved revision, copied up
  rooms-vs-programme.csv
  verification/                the machine's files: manifest.json (sha256 of every file), checks, registers
  revisions/
    rev-01/                    what you were shown the first time, and your answer
      feedback.yaml            (or session.json for an editor gate)
    rev-02/
```

On top of a phase folder are only the files a person reviews (images, PDF, CSV, Excel, `review.html`); the JSON, YAML
and Markdown the code and the agent read are in `verification/`. Storey codes are lower case in file names
(`n00-rooms.png` for storey N00).

## The model: phase 6

```text
06-model/
  01-<project>.osm                       the model: OpenStudio Application, SketchUp + OpenStudio
  02-<project>-verification_report.pdf   verification and assumptions
  03-<project>-3d_viewer.html            the model in 3D, in any browser, without network
  04-<project>-plans.pdf                 one sheet per storey with its spaces
  05-<project>-tables.xlsx               rooms, spaces, surfaces, openings, mapping, thermal register, audit
  06-<project>-weather.epw               the weather used
  07-<project>-model_report.pdf          the model report (`bim2osm model-report`), when made
  review.html, review.md
  verification/                          audit.md, mapping.csv, thermal-register.csv/.json, manifest.json
```

The files are numbered in reading order and carry the project's name, so a copy of the folder still says what each
file is. In the OSM the building is named after the project.

- The **top** of a phase folder is always the approved state. That is what later phases read.
- **`revisions/rev-NN/`** keeps every package exactly as delivered, with the feedback it got. Revisions are
  zero-padded (`rev-01` … `rev-99`) so they sort correctly.
- **`98-log/state.yaml`** records each gate, under `phase-1` … `phase-6`: revision, disposition (`approved`, `approved-with-corrections`),
  date, and the sha256 of every approved file. A phase approved before an earlier one changed is listed as
  `stale`.

## The files you might edit

| File | Who writes it | When you touch it |
|---|---|---|
| `99-work/project.json` | the agent (or you) | per-project settings: levels, IFC options, programme rules, activation of optional blocks |
| `01-open_project/revisions/rev-NN/project-card.yaml` | the agent, from the skill's template | before the first gate (once delivered, the card is in that revision's `verification/`) |
| `revisions/rev-NN/feedback.yaml` | the review page (**Export feedback**) or the agent | your answer at a gate |
| `00-inputs/` | `bim2osm ingest` only | add or remove inputs with `ingest` / `ingest --remove`, never by hand |

Everything else is written by commands and rewritten when they run again. Do not edit the approved files: their
hashes are what makes a gate trustworthy. To correct geometry, go back to the editor (`bim2osm board <project>`).

## Older projects

Projects made before format 2 use other names. `bim2osm migrate` converts them:

```bash
bim2osm migrate ./old-project --dry-run          # list the moves, touch nothing
bim2osm migrate ./old-project                    # convert in place
bim2osm migrate ./old-project --to-workspace     # convert and move into the workspace
```

| Format 1 | Format 2 |
|---|---|
| `inputs/` | `00-inputs/` |
| `F0-project-card/` | `01-open_project/` |
| `F1-understand/1.1-programme/` | `02-read_building/` |
| `F2-schema/2.1-envelope/` | `03-outlines_verticals/` |
| `F2-schema/2.2-rooms/` | `04-rooms/` |
| `F2-schema/2.3-openings-zones/` | `05-openings_shading_zones/` |
| `F3-model/3.1-compile-deliver/` | `06-model/` |
| `F3-model/3.2-free-floating/` | `99-work/free_floating/` (kept as it was; it is not part of the workflow) |
| `log/`, `method/feedback/` | `98-log/`, `98-log/editor-feedback/` |
| `_work/`, `_work/F0/`, `_work/A/`, `_work/B/`, `_work/compile/`, `_work/report/` | `99-work/`, `99-work/01-open_project/`, `99-work/02-plans/`, `99-work/03-schema/`, `99-work/05-compile/`, `99-work/06-model_report/` |
| `project.json` | `99-work/project.json` |
| `revisions/r5` | `revisions/rev-05` |
| `N00-rooms.png`, `manifest.json`, `<project>.osm`, `SHA256SUMS` | `n00-rooms.png`, `verification/manifest.json`, `01-<project>.osm`, `sha256sums.txt` |

Migration renames folders and files and rewrites the paths stored in `project.json`, `state.yaml` and the machine's
files. The content of an approved file does not change, with two exceptions: each manifest lists the new names, and
the links of a review page (its 3D viewer button) point to the new places; their new hashes are recorded, so every
gate stays approved. The next compile names the building after the project, so phases 5 and 6 then need approving
again. It refuses to merge into a folder that already exists. Format 0 projects (`work/`, `method/`,
`delivery/`, from the first versions) keep working as they are and are not migrated.
