# Glossary

The words bim2osm uses, with one meaning each. The skill holds the full list the agent follows
([`references/concepts.md`](../../skills/bim2osm/references/concepts.md)).

## Method

| Term | Meaning |
|---|---|
| **Workflow** | The whole process, from the received files to the delivered model: six phases in three groups |
| **Phase** | 1 Open the project · 2 Read the building · 3 Fix outlines and verticals · 4 Draw the rooms · 5 Define openings, shading and zones · 6 Compile, audit and deliver. Commands take the number (`bim2osm run <p> --from 5`); each has its folder (`01-open_project/` … `06-model/`) |
| **Group** | Phases grouped by purpose: Prepare (1, 2) · Build the geometry (3, 4, 5) · Deliver (6) |
| **Step** | What happens inside a phase |
| **Approval (gate)** | The point at the end of a phase where the modeller approves, corrects or asks. Nothing later runs before it. Recorded in `98-log/state.yaml` under `phase-1` … `phase-6` |
| **Package** | What a phase delivers for its approval: a revision folder with a review page (or an editor session), images, tables and `manifest.json` |
| **Revision** | One delivery of a package, `revisions/rev-01`, `rev-02`…, kept with the feedback it got |
| **Stale** | An approved phase whose inputs changed after approval; it must be approved again |
| **Geometry baseline** | The frozen OSM of phase 6, from which simulation scenarios are forked |

## Geometry

| Term | Meaning |
|---|---|
| **Normalised plan** | One plan per storey, faithful to the drawing: metres, verified scale, a frame shared by every storey, north declared. Made in phase 2 |
| **Energy schema** | The plan redrawn for an energy model: zero-thickness walls (envelope on the outer face, partitions on the axis), clean polygons, one per room. Corrected in phases 3 to 5 |
| **Compiler** | The deterministic translation of the schema into an OSM (phases 5 and 6) |
| **Plate / outline** | The outline of one storey in the schema |
| **Room** (`R-`) | One closed polygon on one storey with a height: the unit of the schema. Becomes one OpenStudio space by default |
| **Room programme** | The phase 2 list of rooms: ID, name, storey, type, area, source, what is merged or excluded and why |
| **Vertical stack** | A room that must keep the same polygon on every storey it crosses: stair, lift, shaft |
| **Footprint / plan family** | Storeys with the same outline / the same outline and the same rooms, solved once |
| **Air wall** | A boundary between two rooms of one air volume (`ConstructionAirBoundary` in the OSM) |
| **Space, space type, thermal zone** | OpenStudio objects, used only from phase 5 on. Space types carry a name, tags and a colour; zones are a preliminary proposal |
| **Storey codes** | `NS1`, `NS2`… below ground, `N00` ground floor, `N01`… above |

## Records

| ID | Item |
|---|---|
| `R-<storey>-<nn>` | room, e.g. `R-N01-07` |
| `S<nn>@<target>` | a simplification of the catalogue applied to a target, e.g. `S04@N01` |
| `H-<nn>` | hypothesis: a value filled in because information is missing, with its fallback and what would confirm it |
| `G-<nn>` | gap: a missing source, linked to the hypothesis that covers it |
| `D-<nn>` | decision between valid options, by the modeller or by default when a question went unanswered |
| `Q-<nn>` | question at a gate, with options and the recommended one first |

**Provenance.** Every value shown carries where it came from, in order of confidence: `read` (in a source, with
its locator), `measured` (computed by code from a source), `public` (a public dataset found through the declared
location, e.g. building footprints), `declared` (from the project card), `inferred` (filled by the agent, always an
`H-`), `default` (a question not answered, always a `D-`).
