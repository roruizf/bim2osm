#!/usr/bin/env bash
# Local CI: lint + full test suite (EnergyPlus included). `-m "not energyplus"` for a quick run.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run ruff check src tests scripts
uv run pytest -q "$@"
