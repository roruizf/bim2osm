# Troubleshooting

Messages you may meet, what they mean and what to do. Every refusal below happens **before** anything is written.

| Message (or symptom) | Meaning | Do |
|---|---|---|
| `bim2osm: command not found` | uv's tool folder is not on your `PATH` | `uv tool update-shell`, open a new terminal |
| `<path>: no bim2osm project here` | the name was resolved in the workspace and is not there | `bim2osm workspace list`; check `bim2osm workspace where` or `BIM2OSM_WORKSPACE` |
| `stopped: source inputs changed since ingest` | a file under `00-inputs/` no longer matches the `sha256sums.txt` of its folder | put the original back, or ingest the new version with `ingest --force` |
| `--from 5: approve first Phase 4` | an earlier phase is not approved | open that phase's `review.md` and answer it |
| `stale until approved again: Phase 5, Phase 6` | you ran an earlier phase again; later approvals no longer hold | review and approve them again (`bim2osm approve <p> 5 6`) |
| The editor says its code changed on disk | bim2osm was updated while the editor was open | restart it: `bim2osm board <p>` (nothing was run or written) |
| `a Revit model enters as an IFC exported from Revit` | `.rvt` files are not read | in Revit: File › Export › IFC, then ingest the IFC |
| `activation.room_to_space: … not built yet` | the room → space block (core/perimeter splitting) is method only | switch it off in `project.json` (1 room = 1 space) |
| A DWG is refused or reads as empty | LibreDWG's `dwg2dxf` is missing, or the DWG is a flattened PDF import | install LibreDWG or set `BIM2OSM_DWG2DXF`; treat a PDF import as a PDF |
| G1 FAIL with geometry warnings | EnergyPlus found a surface problem | the audit lists the surfaces: fix the rooms in the editor, never the OSM |
| G7 / G9 / G10 WARN | small surfaces, openings or shading not fully covered | read the list; declare the exception at the gate or fix the source |
| The first run is slow | the OpenStudio and EnergyPlus wheels are downloaded once | wait; later runs reuse them |
| A review page does not open from WSL | the Linux path is not visible to the Windows browser | open `\\wsl$\<distro>\home\<you>\bim2osm-workspace\…` or run `explorer.exe .` in the folder |

## Projects from an older version

A project with `F0-project-card/`, `F2-schema/`… folders is an older project (format 1). It still works, but new commands and the docs
use format 2. Convert it with `bim2osm migrate <project> --dry-run`, then without `--dry-run`
([Project folder](../guide/project-folder.md#older-projects)).

## Reporting a problem

Open an issue with the command, its full output and `bim2osm --version`. Never attach client files. If the problem
needs a model, try to reproduce it with an open IFC (the BIM4LCA files, buildingSMART samples).
