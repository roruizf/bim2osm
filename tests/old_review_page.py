"""The review page as it was before the new look (commit 5670820), loaded from git: the reference of the parity
tests. None when the history is not there (a shallow clone, an installed copy)."""

import subprocess
import types
from functools import lru_cache
from pathlib import Path

COMMIT = "5670820"


@lru_cache
def old_review_page():
    repo = Path(__file__).resolve().parents[1]
    try:
        src = subprocess.run(["git", "-C", str(repo), "show", f"{COMMIT}:src/bim2osm/review_page.py"], check=True,
                             capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    mod = types.ModuleType("old_review_page")
    exec(compile(src, f"review_page.py@{COMMIT}", "exec"), mod.__dict__)  # noqa: S102 (our own history)
    return mod
