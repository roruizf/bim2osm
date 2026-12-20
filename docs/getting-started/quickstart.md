# Quickstart

One project from the first file to the delivered model. With an agent you mostly answer questions; by hand you run
the same commands yourself. Either way, the project folder looks the same.

You need the building's **IFC** model and a weather file for the site (**EPW**, EnergyPlus weather; free files by
location at [climate.onebuilding.org](https://climate.onebuilding.org/)). The audit runs EnergyPlus with it.

The commands below use the example of these docs: the office building of the open
[BIM4LCA BIM files](https://www.nordicsustainableconstruction.com/knowledge/2024/august/bim4lca-files)
(`ARK_NordicLCA_Office_Concrete_BuildingPermit_Revit.ifc`) with the Helsinki-Vantaa TMYx weather file from
climate.onebuilding.org. Put your own files and project name in their place.

## With an agent

Open Claude Code (or Codex, OpenCode) in any folder and say what you have:

> /bim2osm new project `vtt-office-helsinki-pkg` from ~/Downloads/ARK_NordicLCA_Office_Concrete_BuildingPermit_Revit.ifc, weather ~/Downloads/FIN_US_Helsinki-Vantaa.AP.029740_TMYx.2011-2025.epw

The agent:

1. runs `bim2osm ingest vtt-office-helsinki-pkg ~/Downloads/ARK_NordicLCA_Office_Concrete_BuildingPermit_Revit.ifc ~/Downloads/FIN_US_Helsinki-Vantaa.AP.029740_TMYx.2011-2025.epw`, which creates
   `~/bim2osm-workspace/projects/vtt-office-helsinki-pkg/` with the files copied and hashed in `00-inputs/`;
2. drafts the **project card** (use, stage, purpose of the model, what is in scope) and the building dossier;
3. stops at the first gate and gives you a link to `01-open_project/revisions/rev-01/review.html`, plus the same
   questions in five to ten lines of chat.

You answer in the page (**Export feedback** writes `feedback.yaml`) or in the chat ("ok 1", or corrections by
number). The agent echoes what it understood, approves the phase and runs the next one. Two phases open
the editor in your browser instead of a page: **phase 3** in its first tab (outline of every storey, vertical stacks) and
**phase 4** in its second tab (the rooms). There you draw, split and merge on the plan, and press **Close phase 3** or
**Close phase 4** when every storey is approved.

To pick a project up later, in a new chat:

> /bim2osm vtt-office-helsinki-pkg

The agent reads the project's `README.md` and `bim2osm status`, says in five lines where the project is, and
proposes the next command. It never resumes from the memory of another chat.

## By hand

```bash
# new project in the workspace
bim2osm ingest vtt-office-helsinki-pkg ARK_NordicLCA_Office_Concrete_BuildingPermit_Revit.ifc FIN_US_Helsinki-Vantaa.AP.029740_TMYx.2011-2025.epw
bim2osm status vtt-office-helsinki-pkg   # where it is, what is next (rewrites README.md)
```

Phase 1 starts from a **project card** you fill in: what the building is, the use, the stage and what the model is
for. Copy the template from the skill and edit it:

```bash
P=~/bim2osm-workspace/projects/vtt-office-helsinki-pkg
mkdir -p $P/01-open_project/revisions/rev-01
cp ~/.claude/skills/bim2osm/templates/project-card.yaml $P/01-open_project/revisions/rev-01/
```

Each phase is one command, then an approval:

| Phase | Run | Review | Approve |
|---|---|---|---|
| 1 Open the project | edit the card, then `bim2osm run vtt-office-helsinki-pkg --from 1` | `review.html` of the revision | `bim2osm approve vtt-office-helsinki-pkg 1` |
| 2 Read the building | `bim2osm run vtt-office-helsinki-pkg --from 2` | `review.html` | `bim2osm approve vtt-office-helsinki-pkg 2` |
| 3 Outlines and verticals | `bim2osm run vtt-office-helsinki-pkg --from 3` | the editor: `bim2osm board vtt-office-helsinki-pkg`, tab 1 | **Close phase 3** in the editor |
| 4 Rooms | `bim2osm run vtt-office-helsinki-pkg --from 4` | the same editor, tab 2 | **Close phase 4** in the editor |
| 5 Openings, shading and zones + 6 Compile, audit and deliver | `bim2osm run vtt-office-helsinki-pkg --from 5`: if the IFC leaves questions open (which shades, which doors), it stops with them on a `review.html` first; answer there, export the feedback and run it again: it compiles, audits and delivers | two `review.html` and the 3D viewer | `bim2osm approve vtt-office-helsinki-pkg 5 6` |

`run --from <phase>` runs that phase and the next ones until the first approval or editor. Running an earlier
phase again marks the later approved ones **stale** until you approve them again.

## What to read next

- [How it works](../guide/how-it-works.md): the layers behind the phases and what each approval protects.
- [Worked example](../guide/walkthrough.md): an open six-storey office building from IFC to OSM, with the
  time each step took.
- [Modeller manual](../manual/README.md): what to look at in every package, and the warning signs.
