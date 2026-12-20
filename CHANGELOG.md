# Changelog

Notable changes, newest first. Versions follow the tool; the method version is the one in the skill
(`skills/bim2osm/SKILL.md`).

## 0.6.0 — 2026-12-20

First public release.

**Method and pages**

- Phases 1 to 6 closed one by one on an open office building: each phase has its review page or editor, its
  deliverables and its approval.
- Phase 5: thermal zones proposed from room attributes; the page lists only what the model leaves out of the IFC,
  with where it lies; shades by type; a zone merge the modeller turned down (`zones.keep_apart`) is not proposed again.
- Phase 6: each audit warning listed with why it is accepted; audit exceptions declared by the modeller (small
  surfaces, an IFC element that is not a shade, a hand removal) shown with their reason; the modeller's own check
  of the model in SketchUp as the last step, with hand edits read from `01-<name>-edited.osm`.
- Phase 6 needs G1: with no weather file the audit marks G1 FAIL (not run), the model is not approved and
  `approve 6` refuses to close the phase; the run still writes the packages for review.

**Deliverables**

- Readable on paper: no text under 6 pt, long tables run over pages, report plans drawn for the page with codes and
  a legend, façades in English.
- Neutral and in English: no Spanish legends, brand, project or person names in drawn text (a test guards the
  string literals).
- One face per building shade (EnergyPlus mirrors it); sharper report images.
- The verification report names the delivered files by their names in `06-model/` and no longer shows internal
  folder names or compile step ids.

**Words a person reads**

- Every text a person reads says the phase (1 to 6): the help of every command, the editor's dialogs and help, the
  phase 5 proposal, the README's last runs, the reasons the code writes into `project.json` (`modeller, phase 5 rev-02
  Q-01`), the sources of the editor's rooms. Earlier names written into existing projects are still read.
- Phase 6 page: the table of delivered files lists them by their final names, and the page has the **Open the 3D
  model** button.

**Performance**

- The audit takes 112 s instead of 264 s on the office building, with the same results.

**Project**

- Licence: code AGPL-3.0-or-later, documentation and skill CC BY 4.0, third-party licences in `NOTICE`.
- `CHANGELOG.md` and `CONTRIBUTING.md` at the root of the repository.

## 0.5.0 — 2026-12-11

**Projects and installation**

- Project format 2: one folder per workflow phase, numbered with the phase number (`00-inputs`, `01-open_project`,
  `02-read_building`, `03-outlines_verticals`, `04-rooms`, `05-openings_shading_zones`, `06-model`, `98-log`,
  `99-work`); lower case, `-` between name parts and `_` for spaces, no one-letter names (`99-work/02-plans`,
  `99-work/03-schema` for stages A and B); revisions `rev-01`, `rev-02`…; `project.json` in `99-work/`, out of the
  modeller's way. The free-floating run (PH3.2) is not part of the workflow of format 2 projects.
  New projects start in format 2.
- Phases 1–6 in commands and pages: `bim2osm run <p> --from 5`, `bim2osm approve <p> 5 6`; `status`, README,
  `review.md`, review pages and editors say `Phase 5 · Define openings, shading and zones`. The earlier ids (`2.3`,
  `F2.3`, `PH2.3`) are still accepted. Files a person may open say the phase too: `98-log/state.yaml` keys the gates
  `phase-1` … `phase-6`, an exported `feedback.yaml` writes `phase: 5`, the editors write
  `98-log/editor-feedback/phase-3-rev-01.yaml`; `migrate` converts them, and older feedback (`gate: F2.3`) is still read.
- File names: lower case (`n00-rooms.png`, `sha256sums.txt`); the machine's files of a phase in its
  `verification/`; phase 6 numbered in reading order with the project's name (`01-<p>.osm`,
  `02-<p>-verification_report.pdf`, `03-<p>-3d_viewer.html`, `04-<p>-plans.pdf`, `05-<p>-tables.xlsx`,
  `06-<p>-weather.epw`, `07-<p>-model_report.pdf`). The OSM's building is named after the project (an approved
  phase 6 is stale after its next compile). `migrate` renames approved files; their hashes still hold.
- `bim2osm migrate <project> [--dry-run] [--to-workspace]` converts a format 1 project. Approved files are not
  changed, every gate stays approved, and a migrated project compiles to the same OSM byte for byte.
- Workspace: projects live in `~/bim2osm-workspace/projects/` (or `BIM2OSM_WORKSPACE`), never in the repository;
  `bim2osm workspace init|list|where`. A bare project name in any command resolves there.
- `install.sh`: the CLI (`uv tool install`), the skill for Claude Code, Codex and OpenCode, and the workspace.
- Phase codes written `PH0` … `PH3.2` in folders, docs and help (the tool's pages and `state.yaml` still say
  `F0` … `F3.2`; commands accept both).
- A command on a project folder that does not exist says so (and where projects are) instead of failing later.

**Documentation**

- Documentation site (MkDocs Material): installation, quickstart, how it works, a worked example from IFC to OSM,
  the project folder, working with an agent, glossary, troubleshooting, roadmap; diagrams drawn by
  `scripts/docs_diagrams.py`; the CLI reference generated from the tool (`scripts/docs_cli_reference.py`).

## 0.4 (method v0.4) — 2026-11

- Sub-phases with one human gate each; one generic review page (`review.html`) for every gate without an editor,
  with **Export feedback**; outline and rooms editors in the browser; 3D viewer of the delivered model.
- Audit G1–G11, including coverage of IFC openings and shading (G9, G10) and coplanar overlaps (G11).
- IFC route end to end: storeys, programme from `IfcSpace`, openings and shading from the IFC with their GUIDs,
  terrain and site shading, curtain walls, skylights, hand edits of the delivered OSM replayed on recompile.
- Free-floating annual run (PH3.2) and the model report.

## 0.1 – 0.3 — 2026-10 / 2026-11

- First pipeline from plans to OSM: ingest with hashes, normalised plan (A), energy schema (B), deterministic
  compiler (C), geometry audit, sheets, lists, report.
