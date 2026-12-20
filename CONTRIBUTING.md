# Contributing

The most useful contribution is a building: run bim2osm on an IFC you know, and report where it
stopped, what it got wrong and what took you longest.

## Reporting a problem

Open an issue with the command, its full output and `bim2osm --version`. Never attach client documents or models.
If a model is needed, reproduce the problem with an open IFC (the BIM4LCA files, buildingSMART samples) or with
the synthetic IFC the tests build (`tests/fixtures/synthetic_ifc.py`).

## Development setup

```bash
git clone https://github.com/roruizf/bim2osm.git && cd bim2osm
uv venv --python 3.12 && uv sync
./install.sh --link          # the skill and the CLI follow your clone
```

## Tests

| Command | What runs | Time |
|---|---|---|
| `uv run pytest -m "not energyplus and not slow and not realdata"` | the fast set (what CI runs) | ~5 min |
| `uv run pytest -m energyplus` | full EnergyPlus simulations through OpenStudio | slow |
| `uv sync --group e2e && uv run pytest -m slow` | the editors and pages in a real browser (Playwright) | slow |
| `uv run pytest -m realdata` | cases that need private inputs under `data/`; skipped when absent | — |
| `uv run ruff check src tests scripts` | lint | seconds |

`scripts/check.sh` runs lint and the whole suite.

## Rules for changes

- **Reproducibility is the regression test.** A change to the engine must leave the OSM of approved projects byte
  for byte identical, unless the change is meant to alter the model, and then the difference is shown.
- **No client data in git.** Inputs, models and anything derived from them stay in the workspace. Tests that need
  real files are marked `realdata` and skip without them.
- **No invented geometry.** Anything the code cannot resolve is declared, never filled in.
- **English** for code, docs and every page the tool generates; other languages through `ui_strings/` (`--lang`).
- **Every user-visible change** updates the docs in the same change: this site, the skill's references, the CLI
  help (the CLI reference, `docs/reference/cli.md`, is regenerated with `uv run python scripts/docs_cli_reference.py`).
- Stage explicit paths when committing; never `git add` a whole folder.

## Documentation

```bash
uv venv --python 3.12 .venv-docs
uv pip install --python .venv-docs/bin/python -r requirements-docs.txt
.venv-docs/bin/mkdocs serve                 # http://127.0.0.1:8000
python scripts/docs_diagrams.py             # redraw docs/assets/diagrams/*.svg
```
