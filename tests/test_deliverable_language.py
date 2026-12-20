"""Deliverables are in English and neutral: no Spanish words, brand or project names in string literals.

Translations live in src/bim2osm/ui_strings/<lang>.json (selected with --lang); code that draws images, PDFs or
tables writes English. Comments and docstrings are not checked.
"""

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "bim2osm"
SPANISH = re.compile(
    r"\b(aberturas?|fachadas?|montantes?|puertas?|ventanas?|plantas?|nivel|vol[uú]menes|recintos?|espacios|"
    r"relleno|le[ií]dos?|listo|cerrados|etapa|antes|despu[eé]s|propuesta|ordenes|[oó]rdenes|fusionado|"
    r"copiado|ajustado|sin cambios|l[ií]nea roja|superficies?)\b",
    re.IGNORECASE)
# Project and person names that must not reach a deliverable: one regex per line in a local, untracked file
# (data/private-names.txt); without it only the generic brand check runs.
_NAMES = Path(__file__).resolve().parents[1] / "data" / "private-names.txt"
_EXTRA = [ln.strip() for ln in _NAMES.read_text(encoding="utf-8").splitlines()
          if ln.strip() and not ln.startswith("#")] if _NAMES.exists() else []
BRAND = re.compile("|".join([r"\bR2F\b", r"r2f-", *_EXTRA]), re.IGNORECASE)


def _literals(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            yield node.lineno, node.value


def test_no_spanish_or_brand_in_string_literals():
    hits = []
    for path in sorted(SRC.rglob("*.py")):
        for line, text in _literals(path):
            for rx in (SPANISH, BRAND):
                m = rx.search(text)
                if m:
                    hits.append(f"{path.relative_to(SRC)}:{line}: {m.group(0)!r} in {text[:70]!r}")
    assert not hits, "\n".join(hits)
