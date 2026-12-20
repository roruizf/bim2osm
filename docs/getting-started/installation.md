# Installation

bim2osm installs three things: the `bim2osm` command, the skill your agent loads, and a **workspace**, the
folder where your projects live. Projects never live inside the tool's repository, so updating the tool never
touches your work, and client files never end up in git.

## Requirements

| What | Version | Why |
|---|---|---|
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | any recent | installs bim2osm with its own Python 3.12 |
| Linux; macOS and Windows (WSL2) expected to work | — | tested on Ubuntu under WSL2 only |
| An agent (optional) | Claude Code, Codex or OpenCode | runs the method with you; the CLI also works by hand |
| A Chromium-based browser | — | the review pages, the plan editor and the 3D viewer |
| Disk | ~2 GB | OpenStudio and EnergyPlus come as Python wheels; a project is 0.3–2 GB |

OpenStudio 3.11 and EnergyPlus come with the `openstudio` Python package; you do not install them separately.
An IFC project needs nothing else. DWG drawings (on the roadmap) will need LibreDWG's `dwg2dxf` on the `PATH`
(or `BIM2OSM_DWG2DXF=/path/to/dwg2dxf`).

## Install

```bash
git clone https://github.com/roruizf/bim2osm.git
cd bim2osm
./install.sh
```

The script:

1. installs the CLI with `uv tool install` (Python 3.12, its own environment), so `bim2osm` is on your `PATH`;
2. copies the skill to `~/.claude/skills/bim2osm` (Claude Code, also read by OpenCode) and
   `~/.agents/skills/bim2osm` (Codex, also read by OpenCode);
3. creates the workspace `~/bim2osm-workspace` and records it in `~/.config/bim2osm/config.yaml`.

| Option | Effect |
|---|---|
| `--workspace <path>` | put the workspace somewhere else, e.g. a synced folder |
| `--link` | link the skill to the clone and install the CLI in editable mode (for development: follows `git pull`) |
| `--skill-only` | only the skill |
| `--uninstall` | remove the skill and the CLI; the workspace and its projects are never touched |

Check it:

```bash
bim2osm --version
bim2osm workspace where      # ~/bim2osm-workspace
```

Restart your agent so it loads the skill.

## The workspace

```text
~/bim2osm-workspace/
  workspace.yaml
  README.md
  projects/
    vtt-office-helsinki-pkg/   one folder per project
```

Any command takes a project as a **bare name** (`bim2osm status vtt-office-helsinki-pkg`), which means
`<workspace>/projects/vtt-office-helsinki-pkg`, or as a **path** (`bim2osm status ./somewhere/vtt-office-helsinki-pkg`). The workspace
is found in this order:

1. the environment variable `BIM2OSM_WORKSPACE`;
2. `workspace:` in `~/.config/bim2osm/config.yaml` (written by `bim2osm workspace init <path>`);
3. `~/bim2osm-workspace`.

> [!TIP]
> Back up the workspace like any project folder. It holds client documents and everything derived from them.
> The bim2osm repository holds none of it.

## Update

```bash
cd bim2osm && git pull && ./install.sh
```

Projects keep working across updates. A project made by an older version (folders `F0-project-card/`,
`F1-understand/`…) is converted with `bim2osm migrate <project>` (see
[Project folder](../guide/project-folder.md#older-projects)).

## Development install

```bash
uv venv --python 3.12 && uv sync          # the repo's own environment
uv run pytest -m "not energyplus and not slow and not realdata"
./install.sh --link                        # skill and CLI follow the clone
```

The documentation site builds with MkDocs in its own environment:

```bash
uv venv --python 3.12 .venv-docs
uv pip install --python .venv-docs/bin/python -r requirements-docs.txt
.venv-docs/bin/mkdocs serve
```
