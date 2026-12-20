# Roadmap

bim2osm's method is mature: six phases, tested on several open and real buildings, with byte-identical
recompiles as the regression check. What follows **complements** it; none of it changes how a project is modelled.
Effort: S (a day or less), M (a few days), L (a week or more).

## Done in 0.5

- **Project format 2**: numbered folders in working order (`00-inputs` … `06-model` … `99-work`),
  zero-padded revisions, and `bim2osm migrate` for older projects. A migrated project compiles to the same OSM.
- **Workspace**: projects live outside the repository (`~/bim2osm-workspace`), bare project names resolve there.
- **Installer** for the CLI, the skill (Claude Code, Codex, OpenCode) and the workspace.
- **This site**, with diagrams and a CLI reference generated from the tool.

## Done in 0.6

- **Public release**: licence (code AGPL-3.0-or-later, documentation CC BY 4.0), examples in the docs only from open
  buildings, deliverables in English without hard-coded branding.

## Next: make the repository easier to contribute to

| Item | Effort | Why |
|---|---|---|
| A nightly EnergyPlus job next to the CI on every push (`.github/workflows/ci.yml`: ruff, the fast test set, the CLI reference, a strict docs build) | S | the slow simulations also checked before a release |
| Tests that do not depend on one machine (OpenStudio paths, full git history) | S | CI and other contributors |
| A decisions summary in English (`docs/design/decisions.md`) | M | the reasons behind each default, readable without the code |

## Next: features that complement the method

| Item | Effort | Value |
|---|---|---|
| **Versioned handoff contract**: `manifest.json` with `schema_version`, tool and method versions, the audit verdict as JSON and the coordinate frame; a published JSON Schema | S | downstream tools (constructions, loads, HVAC) read a contract instead of parsing Markdown |
| **`bim2osm doctor`**: Python, OpenStudio and EnergyPlus versions, `dwg2dxf`, browser, disk | S | first-run problems found in one command |
| **Demo project** built from the synthetic test IFC: `bim2osm demo` runs phases 1 to 6 with automatic approvals and opens the viewer | M | try the whole method in five minutes, no client data |
| **Golden regression** in CI: OSM hash and audit summary of the demo | S | the byte-identical check made automatic |
| **`--format json`** for `status`, `audit` and `envelope-check` | S | agents and tools read results without parsing text |
| **`bim2osm validate`**: a JSON Schema for `project.json` and the project card, checked before each compile | S | an agent's typo is caught in a second, not after a compile |
| **`bim2osm diff <revA> <revB>`**: spaces, surfaces, openings and areas added, removed or changed between two revisions | M | review e-mails and change logs |
| **Timing as a first-class log**: gates opened and closed recorded by the tool, `status --timing` | S | the human time per phase, measured without effort |
| **An IDS file** (buildingSMART Information Delivery Specification) of what an IFC needs for bim2osm, checked at `ingest` | M | a BIM author can check a model before sending it |
| **Skill split per phase** (one reference file per phase) | S | an agent loads only the phase it works on |
| **Room proposal: a room edge keeps the wall axis unless it touches the shaft** (phase 4). Today a room edge near a frozen shaft takes the shaft's edge line even when the room does not touch the shaft; the modeller moves it back onto the wall axis by hand. A per-coordinate fix was tried and dropped (it helped typical floors and broke others); the fix has to decide edge by edge | M | fewer hand corrections in phase 4 |

## Later: projects without an IFC

The method accepts any readable plan, but the six-phase workflow is complete only with an IFC. Nothing here is built
until the six phases are closed with an IFC project. Read from the code, not from a run; to be confirmed when this is built.

| Phase | Vector PDF | DWG | Scan or image |
|---|---|---|---|
| **1** Open the project | The start check looks only at the IFC: it shows plans and scale as missing (and does not stop) | Same; the file is listed but not read | Same |
| **2** Read the building | Outlines are read once the view and scale of each storey are set by hand. **Stops at the room list**, which is read only from the rooms of the IFC. Storey heights and north are declared by hand | Needs a conversion to DXF, or a PDF export that follows the PDF route | Not possible: lines are not read from pixels |
| **3** Fix outlines and verticals | The editor can work on the PDF; verticals come from the drawing, without the room list | As PDF, once exported | Not reached |
| **4** Draw the rooms | Rooms are proposed from the drawn walls, without names or a list to compare with | As PDF, once exported | Not reached |
| **5** Define openings, shading and zones | Windows and doors can be read from the plan; sills and heads are assumed. The automatic proposal and its questions need the IFC; building shading is declared by hand | As PDF, once exported | Not reached |
| **6** Compile, audit and deliver | Compiles. The checks that compare openings and shading with the IFC (G9, G10) do not apply, and there is no model-to-IFC mapping | As PDF, once exported | Not reached |

To build, in this order:

1. Phase 1 says which kind of source was received and how far the method goes with it.
2. Phase 2 accepts a room list read from the plans by the agent and reviewed on the same page (effort M).
3. Phase 5 asks its questions from the plan when there is no IFC (effort M).
4. One vector PDF project from phase 1 to 6 as the test; then DWG through a PDF export. Scans stay out of scope.

## Already in the method backlog

Parallel IFC inventory for large models; weather file selection by distance with validation; the room → space
block (core and perimeter zoning per ASHRAE 90.1 Appendix G); the U and g register of the IFC as an input for the
next modelling step.

## Code health (when the code is next touched)

One module for the geometry helpers now repeated in several places (Newell normal, world coordinates, file
hashes); the CLI's commands registered per module; the earlier tree-splitting route grouped under one command.
None of these change behaviour; each is verified by the byte-identical recompile.
