# Working with an agent

The skill (`skills/bim2osm/`) is the method written for an agent: Claude Code, Codex or OpenCode. It does not
replace the CLI. It orchestrates it, and adds what a command cannot do on its own: talk to you at each gate, keep
the registers of hypotheses and decisions, and refuse to move on without your answer.

## What the agent does and does not do

| The agent… | …and never |
|---|---|
| runs the commands of each phase | moves past a gate without your explicit ok |
| drafts the project card and the programme notes | invents geometry or fills a missing value silently |
| writes at most seven questions per gate, recommendation first | asks you what the IFC already answers |
| echoes your feedback before acting on it | edits the OSM to fix geometry |
| records hypotheses (`H-`), gaps (`G-`), decisions (`D-`) | types a number into a report by hand |
| resumes from the project's files | resumes from the memory of another chat |
| keeps client files in the workspace | sends files to any external service without your approval |

## Talking to it

| You say | It does |
|---|---|
| `/bim2osm new project <name> from <files>` | `ingest`, then drafts the card and stops at the approval of phase 1 |
| `/bim2osm <project>` or "resume `<project>`" | reads `README.md` and `bim2osm status`, says where the project is in ≤ 5 lines, proposes the next step |
| "what is missing in `<project>`?" | the same, without running anything |
| "ok 4", or "ok" at an approval | records the approval and runs `bim2osm approve` |
| corrections by ID ("R-N01-07 merge into R-N01-06") | writes `feedback.yaml`, echoes it, makes a new revision |
| "approve the rest" | the recommended option for every item you did not touch |

## The skill's files

| File | What it holds | When the agent reads it |
|---|---|---|
| `SKILL.md` | the six phases, hard rules, how to start and resume | always |
| `references/concepts.md` | vocabulary (room, space, zone, schema), provenance, ID formats | first time in a session |
| `references/phases.md` | the contract of each phase: inputs, fallbacks, work, package, exit | starting or resuming a phase (only that section) |
| `references/human-agent.md` | review packages, feedback format, the editors | preparing a gate or reading feedback |
| `references/continuity.md`, `simplifications.md` | the continuity rules and the catalogue `S01`…`S20` | proposing or applying a simplification |
| `references/space-assignments.md` | spaces, space types, zones | phase 5 |
| `templates/` | `project-card.yaml`, `registers.yaml`, `state.yaml`, `programme.csv`, `space-types.yaml` | writing those files |

The command guide ([docs/USAGE.md](../USAGE.md)) travels with an installed skill as `references/usage.md`.

## Hard rules, in short

1. Never stop for missing information: use the fallback, record an `H-` or `G-`, show it at the next gate. The only
   blockers are no plans at all or no recoverable scale.
2. Stop at every gate.
3. Every visible item has a stable ID; feedback is keyed by ID.
4. Code places coordinates; the agent places meaning; the human decides.
5. Fix geometry in the schema, never in the OSM.
6. Every simplification cites the continuity rule it serves.
7. Numbers in reports come from generated tables.
8. Every value carries its provenance.
9. Ask every phase 5 question the IFC can answer before the first compile.
10. Client data stays in the workspace.

The full text is in [`skills/bim2osm/SKILL.md`](../../skills/bim2osm/SKILL.md).
