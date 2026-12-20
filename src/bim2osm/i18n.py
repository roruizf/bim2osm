"""Fixed texts of the review pages, one table per language: ``ui_strings/<lang>.json`` (M23).

English is the official language: the default, and the fallback of a key a table does not have.
``project.json -> "ui_language": "es"`` gives the pages in Spanish. Only the fixed texts of a page are translated;
project data, type names, register texts, ids, YAML keys and action names never are. A text with ``{n}`` is
filled with the keyword arguments; the keys ``js.*`` go to the script of the page as they are.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DIR = Path(__file__).parent / "ui_strings"
DEFAULT = "en"


@lru_cache
def table(lang: str) -> dict:
    """The table of ``lang`` as it is written (empty for a language without table)."""
    f = DIR / f"{lang}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}


def language(cfg: dict) -> str:
    """Language of the pages of a project (``ui_language``); one without table gives English."""
    lang = str(cfg.get("ui_language") or DEFAULT).lower().split("-")[0].split("_")[0]
    return lang if table(lang) else DEFAULT


@lru_cache
def editor_table(lang: str) -> dict:
    """The table of the editor of F2.1 and F2.2 (``ui_strings/editor/<lang>.json``)."""
    f = DIR / "editor" / f"{lang}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}


@lru_cache
def viewer_table(lang: str) -> dict:
    """The table of the final 3D viewer (``ui_strings/viewer/<lang>.json``) with the texts of the model check, which are
    the editor's (``p3.mc.*``)."""
    f = DIR / "viewer" / f"{lang}.json"
    if not f.is_file():
        return {}
    shared = {k[3:]: v for k, v in editor_table(lang).items() if k.startswith("p3.mc.")}
    return {**shared, **json.loads(f.read_text(encoding="utf-8"))}


class Texts:
    """``t("key", n=3)``: the text of a key in one language, English where the table does not have it. ``read``: the
    tables it reads (the review pages by default)."""

    def __init__(self, lang: str = DEFAULT, read=None):
        read = read or table
        self.lang = lang if read(lang) else DEFAULT
        self.strings = {**read(DEFAULT), **read(self.lang)}

    def __call__(self, key: str, **kw) -> str:
        s = self.strings[key]
        return s.format(**kw) if kw else s

    def get(self, key: str, default: str) -> str:
        """The text of a key, or ``default`` when no table has it (a value that may be project data)."""
        return self.strings.get(key, default)

    def same(self, prefix: str, text: str) -> str:
        """A text the code writes in English elsewhere (an Excel sheet, a JSON): its translation when the English
        table has exactly that text under ``prefix``, otherwise the text itself."""
        key = next((k for k, v in table(DEFAULT).items() if k.startswith(prefix) and v == text), None)
        return self.strings[key] if key else text

    def phase(self, sid: str, short: bool = False) -> str:
        """'2.3' -> 'Phase 5 · Define openings, shading and zones' in this language ('Phase 5' when short)."""
        from bim2osm.layout import PHASES, SUBPHASES

        if sid not in PHASES:
            return f"F{sid}" if short else f"F{sid} {self.get(f'gate.{sid}', SUBPHASES[sid]['title'])}"
        head = f"{self.get('phase', 'Phase')} {PHASES[sid][0]}"
        return head if short else f"{head} · {self.get(f'gate.{sid}', PHASES[sid][1])}"

    def script(self) -> dict:
        return {k[3:]: v for k, v in self.strings.items() if k.startswith("js.")}


def editor_texts(cfg: dict) -> Texts:
    """The texts of the editor in the language of a project."""
    return Texts(language(cfg), editor_table)


def viewer_texts(lang: str) -> Texts:
    """The texts of the final 3D viewer in a language."""
    return Texts(lang, viewer_table)
