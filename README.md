# bim2osm

**Turn a building's IFC model into an OpenStudio geometry model that runs in EnergyPlus without errors, with every
human decision on record.**

[![Licence: AGPL-3.0-or-later](https://img.shields.io/badge/code-AGPL--3.0--or--later-3F6B4D)](LICENSE)
[![Docs: CC BY 4.0](https://img.shields.io/badge/docs-CC%20BY%204.0-5F8F6B)](LICENSE-CONTENT)
![Python 3.12](https://img.shields.io/badge/python-3.12-2A2A2D)
![Status: beta](https://img.shields.io/badge/status-beta-2A2A2D)

Drawing the geometry of an energy model is the slowest part of the job: tracing plans, splitting rooms, closing
spaces and fixing adjacencies until EnergyPlus stops complaining. bim2osm does that work from the architect's IFC,
storey by storey and room by room, and stops at six approvals where the modeller decides. The result is a frozen
OpenStudio model (`.osm`), ready for constructions, loads and HVAC.

*IFC* is the open BIM exchange format every authoring tool exports (Revit, ArchiCAD, Allplan…); *OSM* here is the
OpenStudio Model file, the input of [EnergyPlus](https://energyplus.net/) simulations.

![The six phases: Prepare (1 Open the project, 2 Read the building), Build the geometry (3 Fix outlines and verticals, 4 Draw the rooms, 5 Define openings, shading and zones), Deliver (6 Compile, audit and deliver), each closed by the modeller's approval.](docs/assets/diagrams/phases.svg)

## What it does

- **Reads the IFC**: storeys, spaces, walls, windows, doors, roofs, shading devices and the site.
- **Proposes, you approve**: outlines, vertical shafts, rooms, openings, shading and thermal zones are proposals.
  You correct them in one browser editor (outlines and verticals, then rooms) and on review pages; nothing moves on without your approval.
- **Compiles a clean model**: closed spaces, matched adjacencies, openings and shading in place, through
  [Dragonfly](https://www.ladybug.tools/dragonfly.html) and OpenStudio.
- **Audits it**: eleven checks, from the EnergyPlus run itself to coplanar overlaps and openings measured against
  the IFC. A model with a failing check is not delivered.
- **Delivers a package**: the `.osm`, a verification report, plan sheets, a workbook (rooms, surfaces, the
  OSM ↔ IFC mapping) and a 3D viewer that opens offline.
- **Works with an agent or by hand**: a command line tool, plus a skill that lets Claude Code, Codex or OpenCode
  run the method with you.

## Status

bim2osm is beta software used on real projects.

| Input | Status |
|---|---|
| **IFC** (IFC2x3, IFC4) | **Supported**: phases 1 to 6, tested on open and real buildings |
| Vector PDF plans | On the [roadmap](docs/reference/roadmap.md): outlines and openings are already read from a vector PDF, but the room list still needs an IFC |
| DWG drawings | On the [roadmap](docs/reference/roadmap.md), through a PDF export |

bim2osm builds **geometry only**: one generic construction per surface type, no loads, schedules or HVAC.

## Installation

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/), Linux, macOS or Windows (WSL2) and a
Chromium-based browser. OpenStudio and EnergyPlus come with the Python package.

```bash
git clone https://github.com/roruizf/bim2osm.git
cd bim2osm
./install.sh
```

This installs the `bim2osm` command, the agent skill, and a workspace at `~/bim2osm-workspace` where your projects
live (outside the repository). Options and details: [Installation](docs/getting-started/installation.md).

## Quick start

You need the IFC and a weather file for the site (EPW; free files at
[climate.onebuilding.org](https://climate.onebuilding.org/)). With an agent (Claude Code, Codex or OpenCode):

```text
/bim2osm new project vtt-office-helsinki-pkg from ~/Downloads/ARK_NordicLCA_Office_Concrete_BuildingPermit_Revit.ifc, weather ~/Downloads/FIN_US_Helsinki-Vantaa.AP.029740_TMYx.2011-2025.epw
```

The agent runs each phase and stops with a review page or an editor for you.

By hand:

```bash
# new project in the workspace
bim2osm ingest vtt-office-helsinki-pkg ARK_NordicLCA_Office_Concrete_BuildingPermit_Revit.ifc FIN_US_Helsinki-Vantaa.AP.029740_TMYx.2011-2025.epw
bim2osm status vtt-office-helsinki-pkg   # where it is and what is next
bim2osm run vtt-office-helsinki-pkg --from 1   # phase 1, after filling in the project card
bim2osm approve vtt-office-helsinki-pkg 1   # approve it, then go on with --from 2
```

Phase 1 needs a project card (a short YAML template); the Quickstart shows where it goes.

The [Quickstart](docs/getting-started/quickstart.md) follows one project from the first command to the delivered
model, and the [worked example](docs/guide/walkthrough.md) shows an open office building going through all six phases.

## Documentation

The documentation site: **https://roruizf.github.io/bim2osm/**. The same pages are in `docs/`:

| | |
|---|---|
| [Installation](docs/getting-started/installation.md) · [Quickstart](docs/getting-started/quickstart.md) | get a first project running |
| [How it works](docs/guide/how-it-works.md) · [Worked example](docs/guide/walkthrough.md) | the pipeline and the six phases |
| [Modeller manual](docs/manual/README.md) | what to check and decide in each phase |
| [CLI reference](docs/reference/cli.md) · [Command guide](docs/USAGE.md) | every command and option |
| [Roadmap](docs/reference/roadmap.md) · [Changelog](CHANGELOG.md) | what is next, what changed |

The site is built with MkDocs and deployed from `main` by the CI (see [Contributing](CONTRIBUTING.md)).

## Contributing

The most useful contribution is a building: run bim2osm on an IFC you know and report where it stopped, what it got
wrong and what took you longest. See [CONTRIBUTING.md](CONTRIBUTING.md). Never attach client documents or models
to an issue.

## Licence

- Code: [GNU AGPL-3.0-or-later](LICENSE). The geometry engine depends on Ladybug Tools and PyMuPDF, both AGPL.
- Documentation, manual and skill: [CC BY 4.0](LICENSE-CONTENT).
- Example images derived from the open BIM4LCA files: CC BY-SA 4.0, see the [manual](docs/manual/README.md).
- Third-party licences: [NOTICE](NOTICE).

Copyright © 2026 Roberto Ruiz Flores.
