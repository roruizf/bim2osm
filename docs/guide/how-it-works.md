# How it works

bim2osm separates three things that usually get mixed when an energy model is drawn by hand: **reading** the
documents, **deciding** how the building is simplified, and **writing** the OpenStudio geometry. Reading and writing
are code. Deciding is yours, at fixed points, on packages made for that one decision.

## Three layers under the phases

![From documents to a checked model: project documents are normalised into a plan per storey (phase 2), redrawn as a zero-thickness energy schema (phases 3 to 5) where the modeller corrects through the editor, compiled into an OpenStudio model (phases 5 and 6) and audited; a failed audit goes back to the schema.](../assets/diagrams/architecture.svg)

**Normalised plan (phase 2).** Whatever the source, each storey becomes one plan in metres, in a frame shared by
every storey, with north declared and the scale checked against at least two dimensions. From an IFC this is
`bim2osm ifcplan` (a section per storey) then `normalize`, in `99-work/02-plans/`. The layers are built so that a PDF or a DWG changes
only this one; today the complete workflow needs an IFC (PDF and DWG are on the [roadmap](../reference/roadmap.md)).

**Energy schema (phases 3 to 5).** The plan redrawn the way an energy model needs it: walls of zero thickness (the
envelope on its outer face, interior partitions on their axis), closed polygons without self-crossings,
near-orthogonal angles squared, small steps simplified, one polygon per room, vertical elements (stairs, lifts,
shafts) with the same polygon on every storey they cross. Every simplification has a rule, a tolerance and a
reason (catalogue entries `S01`…`S20`), and is shown before and after. **All human corrections happen here**: outlines and verticals in phase 3, rooms in phase 4 (the two plan tabs of the
editor), openings, shading and zones in phase 5. It lives in `99-work/03-schema/`.

**Compiler (phases 5 and 6).** A deterministic translation of the schema into an OpenStudio model through
[Dragonfly](https://www.ladybug.tools/dragonfly.html): stories, spaces, adjacencies, windows and doors, shading,
generic constructions per surface type. The same schema always gives the same OSM, byte for byte. That is how a
change to the code is checked against approved projects.

## The audit

Every compiled model is audited. Approved means **no FAIL**; a WARN is a list for you to look at, not an error.

| Check | What it verifies |
|---|---|
| G1 EnergyPlus | a two-day run (1–2 January, weather file) with extra diagnostics: 0 severe, 0 fatal, no geometry warning |
| G2 Enclosure | every space is a closed volume with surfaces facing out |
| G3 Adjacency | every interior surface has a reciprocal partner: same area, reversed vertices within 1 mm, opposite normal |
| G4 Hidden exterior | no outdoor or ground surface lies against another space (a missing adjacency) |
| G5 Floor balance | at every height, interior floors equal interior ceilings |
| G6 Near vertices | no two vertices of one space closer than 10 mm (SketchUp and OpenStudio would split them) |
| G7 Small surfaces | surfaces under 0.5 m² or narrower than 0.10 m, listed (WARN) |
| G8 Openings | every window and door coplanar with its wall, inside it, not overlapping another |
| G9 Openings coverage | IFC openings on the envelope covered by the model, per element and per orientation (WARN) |
| G10 Shading coverage | IFC shading candidates covered by shading surfaces (WARN) |
| G11 Coplanar overlaps | no two surfaces in one plane overlapping (SketchUp cannot draw both) |

## One approval, step by step

![One approval: the agent runs the phase, the CLI writes a numbered revision with a review page, the modeller reviews and answers, the agent echoes the feedback, and on ok the CLI approves the phase; corrections loop to a new revision.](../assets/diagrams/gate-loop.svg)

Every revision of a package keeps its folder (`revisions/rev-01`, `rev-02`…) with what you were shown and what you
answered (`feedback.yaml`, or the editor's `session.json`). Approving copies the files of the last revision to the
top of the phase folder and records their sha256 in `98-log/state.yaml`. If an earlier phase changes
afterwards, the later approved ones become **stale** and the README says so until you approve them again.

## Your answers are data

A review page shows each item with a stable ID and asks for a decision on it:

| Prefix | Item | Example |
|---|---|---|
| `R-` | room | `R-N01-07` living room, 23.4 m² |
| `S` | simplification from the catalogue, applied to a target | `S04@N01` interior steps under 1 m removed on N01 |
| `H-` | hypothesis: a value filled in because information is missing | `H-03` the top storey height equals the one below |
| `D-` | decision taken | `D-02` balconies modelled as shading |
| `G-` | gap (missing input, with its fallback) | `G-01` no site plan: neighbours not modelled |
| `Q-` | question for you, recommendation first | `Q-01` model the sunken passage as below grade? |

**Export feedback** in a review page writes a `feedback.yaml` keyed by these IDs. The agent echoes it back before
acting, so a misunderstanding costs one message, not a recompile.

## What the agent never does

- move past a gate without your explicit approval;
- invent geometry: a missing input becomes a `G-` or `H-` item with a declared fallback;
- type numbers into a report: every figure comes from a generated table;
- edit the OSM to fix geometry: the fix goes into the schema and the model is compiled again;
- send project files anywhere.

## Sources

| Source | How it enters | Notes |
|---|---|---|
| **IFC** (preferred) | `ifcplan` cuts a section per storey; storeys, `IfcSpace`, windows, doors, slabs and shading elements are read with their GUIDs | a Revit model enters as an IFC exported from Revit; `.rvt` is refused |
| **PDF** plans (roadmap) | vector views per storey, scale recovered from dimensions | partial today: the room list still needs an IFC |
| **DWG** (roadmap) | converted to DXF with LibreDWG, or exported to PDF | not supported yet |
| **Weather** (`.epw`, `.ddy`, `.stat`) | copied with the project | site, climate zone, the EnergyPlus runs of the audit |
| **Context** (`.geojson`) | neighbouring footprints with heights | site shading |

The engine is a Python library on top of [Ladybug Tools](https://www.ladybug.tools/) (Dragonfly, Honeybee),
[OpenStudio](https://openstudio.net/) 3.11, [IfcOpenShell](https://ifcopenshell.org/), [ezdxf](https://ezdxf.mozman.at/),
[PyMuPDF](https://pymupdf.readthedocs.io/) and [Shapely](https://shapely.readthedocs.io/).
