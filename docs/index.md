<p class="b2o-eyebrow">Energy-model geometry from BIM</p>

# bim2osm

<p class="b2o-lead"><strong>From a building's IFC model to an EnergyPlus-clean OpenStudio geometry model, with every
human decision on record.</strong></p>

bim2osm reads the architect's IFC, proposes the energy-model geometry storey by storey and room by room, and stops
at six approvals where you decide. The result is a frozen `.osm` geometry baseline: every space closed, every
adjacency matched, openings and shading in place. It passes an EnergyPlus audit and is ready for constructions,
loads and HVAC.

[Get started](getting-started/installation.md){ .md-button .md-button--primary }
[See a worked example](guide/walkthrough.md){ .md-button }

It ships as two parts that work together:

- **a command line tool** (`bim2osm`, Python) that does the geometry: reading the IFC, the energy schema, the
  compiler, the audit, the sheets and reports, and a browser editor for the plan (outlines and verticals, rooms);
- **an agent skill** (`skills/bim2osm`) that runs the method with you in Claude Code, Codex or OpenCode: it
  runs the commands, prepares each review package, records your answers and never moves past a gate without
  your ok.

## Start here

<div class="grid cards" markdown>

-   [Installation](getting-started/installation.md)

    Install the command, the agent skill and the workspace with one script.

-   [Quickstart](getting-started/quickstart.md)

    One project from the first command to the delivered model.

-   [How it works](guide/how-it-works.md)

    The pipeline, the six phases and where you decide.

-   [Worked example](guide/walkthrough.md)

    An open office building from IFC to OSM, with the times measured in each phase.

</div>

## Status

| Input | Status |
|---|---|
| **IFC** (IFC2x3, IFC4) | **Supported**: phases 1 to 6, tested on open and real buildings |
| Vector PDF plans | On the [roadmap](reference/roadmap.md): outlines and openings are already read from a vector PDF, but the room list still needs an IFC |
| DWG drawings | On the [roadmap](reference/roadmap.md), through a PDF export |

> [!NOTE]
> bim2osm builds **geometry only**. Constructions are generic per surface type; there are no loads, schedules or
> HVAC. It exists to remove the slowest part of energy modelling (tracing plans, splitting rooms, fixing
> adjacencies by hand), not to replace the energy modeller.

## The method in one picture

Six phases in three groups. Each phase ends with a package for you to review: a review page, or one of the two
plan editors. Nothing moves on until you approve it.

![The bim2osm workflow: Prepare (1 Open the project, 2 Read the building), Build the geometry (3 Fix outlines and verticals, 4 Draw the rooms, 5 Define openings, shading and zones), Deliver (6 Compile, audit and deliver); the modeller approves after each phase.](assets/diagrams/phases.svg)

| Group | Phase | Question it answers | You decide in |
|---|---|---|---|
| Prepare | **1** Open the project | What may the agent know before reading the drawings? | a review page with the building dossier |
| | **2** Read the building | *What* will be modelled: which rooms, which simplifications? | a review page with the room programme |
| Build the geometry | **3** Fix outlines and verticals | Is the outline of every storey right, and do stairs and lifts line up? | the outline editor |
| | **4** Draw the rooms | Is there one correct polygon per room? | the rooms editor |
| | **5** Define openings, shading and zones | Which windows, doors, shading and zones go into the model? | a review page |
| Deliver | **6** Compile, audit and deliver | Is this OSM accepted as the frozen baseline? | a review page with the audit and a 3D viewer |

## What you get

For each project, in the folder `06-model/`:

- **`01-<project>.osm`**: the geometry baseline: storeys, spaces, surfaces with their boundary conditions, openings,
  shading, space types and a proposal of thermal zones, with one generic construction per surface type so that it runs.
- **An audit** (`verification/audit.md`) with eleven checks from EnergyPlus (`G1`) to coplanar overlaps (`G11`). The model is
  approved only with no FAIL.
- **Sheets** (`04-<project>-plans.pdf`): plans per storey, sections and façades drawn from the OSM itself.
- **A model workbook** (`05-<project>-tables.xlsx`): rooms, spaces, surfaces, subsurfaces, where each opening came
  from, and the OSM ↔ IFC mapping.
- **A report** (`02-<project>-verification_report.pdf`) that says how the model was made: sources, simplifications, assumptions, open items.
- **A 3D viewer** (`03-<project>-3d_viewer.html`), a single file that opens offline.

## Principles

1. **No invented geometry.** Every polygon comes from a source or from an operation you approved. What
   cannot be resolved is declared, not filled in.
2. **Code places coordinates, the agent places meaning, you decide.** The agent reads "this is a 4.2 m² bathroom"
   well and a vertex to the centimetre badly, so coordinates always come from code.
3. **Checks are not approval.** A clean EnergyPlus run is necessary, not sufficient. You approve the model.
4. **Fix geometry in the schema, never in the OSM.** Corrections happen in the plan editors; the OSM is always
   regenerated from them. Hand edits to a delivered OSM are detected and recorded.
5. **Every value carries its provenance**, and every item you see has a stable ID (`R-`, `H-`, `D-`, `G-`, `Q-`,
   `S<nn>`), so your feedback is data, not a sentence to interpret.

## Install

```bash
git clone https://github.com/roruizf/bim2osm.git
cd bim2osm
./install.sh
```

This installs the `bim2osm` command, the skill for your agents and a workspace at `~/bim2osm-workspace` where
your projects live. Details and options in [Installation](getting-started/installation.md).

Then, in your agent: *"/bim2osm new project vtt-office-helsinki-pkg from ~/Downloads/ARK_NordicLCA_Office_Concrete_BuildingPermit_Revit.ifc"*. The
[Quickstart](getting-started/quickstart.md) follows one project from the first command to the delivered model.

## Where to go next

<div class="grid cards" markdown>

-   [Project folder](guide/project-folder.md)

    What each folder of a project holds, and which files are yours to open.

-   [Working with an agent](guide/agent-skill.md)

    How the skill runs the method in Claude Code, Codex or OpenCode.

-   [Modeller manual](manual/README.md)

    What to check and decide in each of the six phases.

-   [CLI reference](reference/cli.md)

    Every command and option, generated from the tool.

-   [Troubleshooting](reference/troubleshooting.md)

    First-run problems and how to read an audit failure.

-   [Roadmap](reference/roadmap.md)

    What is next: PDF and DWG projects, a demo project, a versioned handoff.

</div>
