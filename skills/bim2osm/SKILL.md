---
name: bim2osm
description: >
  Method for turning a building's architectural documentation (plans, sections, elevations, IFC, area
  schedules, specs) into a frozen, EnergyPlus-clean OpenStudio geometry model (.osm) with site/building
  shading, in six human-approved phases (1 open the project, 2 read the building, 3 fix outlines and verticals,
  4 draw the rooms, 5 define openings, shading and zones, 6 compile, audit and deliver). Orchestrates the bim2osm CLI; does
  not replace it. Use when asked to build the geometry of an energy model from drawings, to convert plans/IFC/BIM
  to an OpenStudio model, to create a geometry baseline for OpenStudio, or to start, resume or check a bim2osm
  project ("retoma <proyecto>", "¿qué falta en <proyecto>?", /bim2osm <project>). Out of scope: constructions,
  loads, schedules, HVAC, simulation results.
---

# bim2osm — geometry modelling method

**Status: the method follows the 6-phase workflow: one phase = one moment the modeller decides,
one project folder per phase.**

## What this skill is

A method layer over the `bim2osm` CLI. The engine (extraction, energy schema, compiler, audit,
sheets, report) already exists. This skill adds the human-gated phases, the shared vocabulary, the
simplification catalogue, the review packages and the feedback loop.

The end product is a **geometry baseline**: an `.osm` whose geometry is fixed and from which modelling or
simulation scenarios are forked. It represents the building built but uninhabited: one generic construction
per surface type so that it runs, no loads, no HVAC (phases.md §4); not an energy result.

## The phases

| Group | Phase ([ ] optional) | Question | Folder | Model at the end |
|---|---|---|---|---|
| Prepare | **1** Open the project | What may the agent know before reading the drawings? | `01-open_project/` | none (card + review page) |
| Prepare | **2** Read the building (plan normalisation + programme + [room → space block]) | *What* will be modelled? | `02-read_building/` | normalised plan + room programme |
| Build the geometry | **3** Fix outlines and verticals | Where are the outline and the stacks? | `03-outlines_verticals/` | energy schema outlines |
| Build the geometry | **4** Draw the rooms | *How* are the rooms drawn exactly? | `04-rooms/` | energy schema rooms |
| Build the geometry | **5** Define openings, shading and zones (each block can be switched off) | Which openings, shades, space types and zones? | `05-openings_shading_zones/` | frozen energy schema |
| Deliver | **6** Compile, audit and deliver | Is this OSM accepted as the frozen baseline? | `06-model/` | frozen OSM |

Every phase ends with a preliminary package and the modeller's approval (the gate); a package shows only what its
phase decides. Full contracts (entry inputs, missing-input fallbacks, work, review package, exit, verification):
[references/phases.md](references/phases.md).

## Hard rules

1. **Never stop for missing information.** Use the fallback in `phases.md`, record a hypothesis (`H-`)
   or a gap (`G-`), show it at the next gate. Only blockers: no plans at all, or no recoverable scale.
2. **Stop at every gate.** Leave a review package, wait for feedback. No phase starts without the previous
   one approved (explicitly, or "approve the rest" for items the modeller did not touch).
3. **Every visible item has a stable ID** (`R-`, `S-`, `H-`, `D-`, `G-`, `Q-`). Feedback is keyed by ID.
   See [references/human-agent.md](references/human-agent.md).
4. **Code places coordinates; the agent places meaning; the human decides.** Never trust a geometric
   reading made from an image without a code overlay that confirms it.
5. **Fix geometry in the energy schema, never in the OSM**. The modeller's hand edits of the delivered OSM (phase 6,
   SketchUp) are diffed by `bim2osm handedits`, kept as overrides or a patch, and recompiled: the delivered OSM always
   comes from the compile.
6. **Continuity rules are the reason for every simplification**: each applied simplification cites the
   rule it serves. See [references/continuity.md](references/continuity.md) and
   [references/simplifications.md](references/simplifications.md).
7. **Numbers in reports come from generated tables**, never typed by the agent.
8. **Every value carries its provenance** (`concepts.md`). Nothing outside the project card and its sources.
9. **Phase 5 – 6 pace** (`phases.md` "Agent pace"): ask every phase 5 question the IFC can answer before the first compile; `run --from 5` stops at the phase 6 approval.
10. Client data stays in the project folder, in the workspace (outside git). Nothing is sent to external services without
   explicit approval.

**Room → space vs zones.** The room → space block of phase 2 (Appendix G core/perimeter, tenancy…) *changes geometry*:
phase 2 decides the rule, phase 4 draws it. Thermal zones (phase 5) *group spaces without touching geometry*. The block is
not built yet: the CLI stops with "not built yet" if it is switched on.

**Sources.** Today only an **IFC** project goes through all six phases (a Revit model enters as an IFC exported from
Revit; `ingest` refuses `.rvt`). With only PDF, DWG or images, say so to the modeller before starting: those routes are
on the roadmap (`docs/reference/roadmap.md`, "Later: projects without an IFC") and stop at phase 2.

## Starting, resuming, talking to the modeller

- **Where projects live:** in the workspace (`~/bim2osm-workspace`, `BIM2OSM_WORKSPACE`, or the folder recorded by
  `bim2osm workspace init [path]`); a bare `<project>` name in any command is `<workspace>/projects/<project>`, a path
  still works. `bim2osm workspace list` shows the projects. Commands are written `bim2osm …`; from a clone of the
  repository prefix `uv run`.
- **New project:** `bim2osm ingest <project> <files…>` creates the folder in format 2 (`"layout": 2`),
  `00-inputs/` and `README.md`. Then draft the card in `01-open_project/revisions/rev-01/project-card.yaml`
  and the building in `99-work/agent/dossier.yaml` (format: `references/usage.md`, "Phase 1 dossier").
- **Resume** (`/bim2osm <p>`, "retoma <p>", "¿qué falta?"): read the project's `README.md`, run
  `bim2osm status <project>`, say in ≤ 5 lines where the project is and what is next, and propose the command
  (`bim2osm run <project> --from <n>`, `n` = phase number) or open the editor. Never resume from memory of another chat.
- **Folders** (phases.md §8): one per workflow phase, numbered with the phase number (`00-inputs/`,
  `01-open_project/` … `06-model/`); `project.json` is `99-work/project.json`; each phase folder holds the approved files + `review.md`; packages and feedback
  are in its `revisions/rev-<k>/` (`rev-01`, `rev-02`…); `98-log/` holds state, times and editor feedback; `99-work/` is never
  shown to the modeller. The workflow has phases 1–6: commands, `status`, README and
  pages say `Phase 5 · Define openings, shading and zones`; `--from` and `approve` take the phase number (`5`) or the
  folder name (earlier ids are still accepted: `references/usage.md`). `state.yaml` keys the approvals `phase-1` … `phase-6`;
  an exported `feedback.yaml` says `phase: 5` (older files with another key are still read).
- **At each gate:** the command writes `review.md` with the measured facts; add the questions (≤ 7, recommendation
  first) there and paste the same 5–10 lines in the chat. Transcribe the answer into
  `revisions/rev-<k>/feedback.yaml`; on "ok" run `bim2osm approve <project> <n>` (phases 5 and 6 come from
  one compile and are usually approved together: `approve <project> 5 6`).
- **Older projects.** Format 1 (`"layout": 1`: `inputs/`, unnumbered phase folders, `log/`, `_work/`,
  revisions `r1`…): convert it with `bim2osm migrate <project> [--dry-run] [--to-workspace]` (approved files are not
  changed; no gate goes stale). Format 0 (no `"layout"` key: `work/`, `method/`, `delivery/`) is legacy: it keeps
  working, is never migrated, and `--from` and `approve` do not apply there.

## Files you write

Use the templates in `templates/` (`project-card.yaml`, `registers.yaml`, `state.yaml`, `programme.csv`, `space-types.yaml`).
Same field names, same ID formats. Questions to the modeller: at most 7 per gate.

## Load on demand

| When | Read |
|---|---|
| Always, first time in a session | [references/concepts.md](references/concepts.md) |
| Starting or resuming a phase | [references/phases.md](references/phases.md) (only that phase's section) |
| Preparing a review package or reading feedback | [references/human-agent.md](references/human-agent.md) |
| Proposing or applying simplifications | [references/continuity.md](references/continuity.md), [references/simplifications.md](references/simplifications.md) |
| Phase 4–5 space / space type / zone proposal | [references/space-assignments.md](references/space-assignments.md) |
| Phase 3 outline and verticals with the modeller | [references/phases.md](references/phases.md) "Phase 3: the outline and verticals editor"; `references/usage.md` "Outline and verticals editor" |
| Phase 4 room geometry with the modeller | [references/phases.md](references/phases.md) "Phase 4: the rooms editor"; `references/usage.md` "Rooms editor" |
| Running a CLI step | `references/usage.md` (the command guide; `install.sh` copies it from `docs/USAGE.md` of the repository) and `bim2osm <cmd> --help` |
| Starting from an IFC | `references/usage.md` "From an IFC" (`bim2osm ifcplan`) |
| Phase 2 programme | **`bim2osm programme <p>`** (never a per-case script): you write the `programme` block of `project.json` (types, definitions, exclusion reasons, derived) and the notes file (review notes, registers); the command writes the package in `02-read_building/revisions/rev-<k>/`; agent notes in `99-work/agent/programme-notes.yaml`. `references/usage.md`, the programme |
| Explaining the method to the modeller | `references/phases.md` (the 6-phase workflow) |
| Review page of a phase | Every phase without editor (1, 2, 5, 6): the command writes `revisions/rev-<k>/review.html` (one template, `bim2osm.review_page`: results first, plans with clickable rooms, one card per Q-/H-/D-/carry, Export feedback → `feedback.yaml`). Images alone are not a review package. Never a new, larger board per gate (phases.md §0). Phases 5 and 6 also open the 3D viewer of the compiled model (`03-<p>-3d_viewer.html` of the phase 6 revision, `references/usage.md` "viewer.html"); its marks come in `feedback-3d.yaml` (human-agent.md) |

## Project state

The gate state lives in `98-log/state.yaml` of the project (format 1: `log/state.yaml`; format 0: `method/state.yaml`): gates with revision,
disposition and hashes of the approved files (written by `bim2osm approve`), delivered revisions and stale
phases; `README.md` renders it. Registers are in each package (`registers.yaml`; phase 1: `register` of `99-work/agent/dossier.yaml`), feedback in
`revisions/rev-<k>/feedback.yaml`. Resume from these files; never from memory of a previous chat. Notes raised early that apply later
live in the `carry` list of the last approved `registers.yaml`; show them to the modeller at the start of
the phase that applies them.
