"""The look shared by the pages: `ui_tokens.css` (colours and controls) before the style of each page."""

from __future__ import annotations

from functools import lru_cache
from importlib import resources


@lru_cache
def css(name: str) -> str:
    """The style of a page (a file of this package) with the shared tokens before it; read once, as everything a page is made of."""
    pkg = resources.files("bim2osm")
    return "".join(pkg.joinpath(f).read_text(encoding="utf-8") for f in ("ui_tokens.css", name))
