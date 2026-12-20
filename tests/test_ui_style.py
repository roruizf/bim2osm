"""One look for every page (M20): the colours and the controls are in `ui_tokens.css` only, before the style of each page."""

import re
from pathlib import Path

from bim2osm import review_page, ui_style, viewer3d
from bim2osm.board_server import page

SRC = Path(ui_style.__file__).parent
PAGES = {"board_app.css": page(), "review_page.css": review_page.CSS, "viewer3d/base.css": viewer3d.read("base.css")}


def _tokens(text):
    return dict(re.findall(r"(--[\w-]+):([^;}]+)", "".join(re.findall(r":root\{[^}]*\}", text))))


def test_every_page_has_the_tokens_and_none_redefines_them():
    tokens = (SRC / "ui_tokens.css").read_text(encoding="utf-8")
    names = _tokens(tokens)
    assert {"--ink", "--acc", "--acc-soft", "--line", "--sel", "--warn", "--bad", "--ok"} <= set(names)
    for f, served in PAGES.items():
        own = (SRC / f).read_text(encoding="utf-8")
        assert tokens in served and not set(_tokens(own)) & set(names), f
        used = set(re.findall(r"var\((--[\w-]+)\)", own))
        assert used <= set(names) | set(_tokens(own)), f  # nothing left undefined
        assert not re.search(r"^button\{", own, re.MULTILINE), f  # the controls too
