"""Language of the review pages (M23): one table per language, English by default, data never translated; and the
English page says the same as before the new look."""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from old_review_page import old_review_page
from test_review_page import DATA

from bim2osm import i18n, review_page

SRC = Path(i18n.__file__).parent
LANGS = sorted(p.stem for p in i18n.DIR.glob("*.json"))


class _Texts(HTMLParser):
    """Visible texts and placeholders of a page, script and style left out."""

    def __init__(self, page):
        super().__init__()
        self.out, self.skip = [], 0
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style")
        self.out += [v for k, v in attrs if k == "placeholder"]

    def handle_endtag(self, tag):
        self.skip -= tag in ("script", "style")

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.out.append(" ".join(data.split()))


def test_tables_have_the_same_keys_and_the_same_fields():
    assert LANGS == ["en", "es"]
    en = i18n.table("en")
    for lang in LANGS:
        t = i18n.table(lang)
        assert set(t) == set(en), lang
        for k, v in t.items():
            assert v and set(re.findall(r"\{(\w+)\}", v)) == set(re.findall(r"\{(\w+)\}", en[k])), (lang, k)
    assert not [k for k, v in en.items() if re.search(r"[áéíóúñ¿¡]", v)], "Spanish in the English table"


def test_every_text_the_code_asks_for_exists_and_none_is_left_over():
    en = i18n.table("en")
    js = (SRC / "review_page.js").read_text(encoding="utf-8")
    used = {"js." + k for k in re.findall(r"tx\('([\w.]+)'[,)]", js)} | {"js." + k for k in re.findall(r"b\('\w+','([\w.]+)'\)", js)}
    py = "".join((SRC / f).read_text(encoding="utf-8") for f in ("review_page.py", "programme.py", "dossier.py", "dossier_pdf.py", "package.py", "outline_page.py", "rooms_page.py"))
    used |= set(re.findall(r"""\bt\(["']([\w.]+)["']""", py))
    assert not [k for k in used if k not in en]
    groups = re.findall(r't\(f"([\w.]+\.)\{', py) + re.findall(r"""t\.(?:same|get)\(f?["']([\w.]+\.)""", py) + ["js.a.", "gate.", "phase"]  # i18n.Texts.phase
    left = [k for k in en if k not in used and not any(k.startswith(g) for g in groups) and f'"{k}"' not in py
            and f"'{k}'" not in py]
    assert not left


def test_language_of_a_project_and_english_fallback(monkeypatch):
    assert i18n.language({}) == "en" and i18n.language({"ui_language": "es"}) == "es"
    assert i18n.language({"ui_language": "es-CL"}) == "es" and i18n.language({"ui_language": "fr"}) == "en"
    short = {"en": {"a": "one", "b": "two {n}"}, "es": {"a": "uno"}}
    monkeypatch.setattr(i18n, "table", lambda lang: short.get(lang, {}))
    t = i18n.Texts("es")
    assert t("a") == "uno" and t("b", n=3) == "two 3"


def test_spanish_page_translates_the_fixed_texts_and_not_the_data():
    page = review_page.render({**DATA, "lang": "es"})
    texts = _Texts(page).out
    assert '<html lang="es">' in page
    for s in ("Inicio · resultados", "Tipos de room", "Preguntas", "Supuestos", "Enviar", "Exportar feedback", "El edificio"):
        assert s in texts, s
    for s in ("A residential building.", "Apartments", "Office </script>", "R-N00-01 · Office · AS1", "assumed", "H-01"):
        assert s in texts, s  # project data as given
    assert '<option value="change">cambiar</option>' in page  # the value of the YAML stays
    assert "Export feedback" not in texts and "Room types" not in texts


def test_english_texts_are_those_of_before():
    old = old_review_page()
    if old is None:
        pytest.skip("the old page is not in the git history here")
    q = {**DATA["questions"][0], "why": "it matters", "text": "context", "recommended": "B"}
    data = {**DATA, "questions": [q], "notes": ["n"], "images": [{"src": "data:,", "caption": "Facade"}],
            "plans": [{**DATA["plans"][0], "gaps": True}]}
    before, after = _Texts(old.render(data)).out, _Texts(review_page.render(data)).out
    join = " ".join(after)
    # the questions are no longer preselected (finding 13 of Phase C): their intro says so
    was = "The recommended option is already selected. Change it only if you disagree."
    now = i18n.table("en")["questions.intro"]
    missing = [x for x in before if x not in after and x not in join]
    assert missing == [was] and now in after
    added = {x for x in after if x not in before and x not in " ".join(before)}
    new = {"Room fill", "Your decisions (", "Discarded (", ")", "0", "Ctrl or Shift click = several rooms.",
           "Click on the plan where the room is missing · Esc = cancel", now}
    assert {x for x in added if not x.startswith("to see its data")} <= new
    reg = {"gaps": [{"id": "G-01", "missing": "m", "covered_by": "H-01"}], "carry": [{"id": "C-01", "note": "n", "applies_at": "F2.2"}],
           "hypotheses": [{"id": "H-01", "value": "v", "why": "w", "retake_at": "F2.1"}], "simplifications": [{"id": "S-01"}],
           "decisions": [{"id": "D-01", "decision": "d", "by": "modeller", "why": "y"}], "questions": [{"id": "Q-01"}]}
    assert old.from_registers(reg) == review_page.from_registers(reg)
    assert [r["kind"] for r in review_page.from_registers(reg, lang="es")[1]] == [
        "vacío", "supuesto", "decisión", "para después", "simplificación"]


def test_tables_and_assets_travel_with_the_package():
    from importlib.resources import files

    pkg = files("bim2osm")
    assert json.loads((pkg / "ui_strings" / "es.json").read_text(encoding="utf-8"))["step.rooms"]
    assert (pkg / "review_page.css").is_file() and (pkg / "review_page.js").is_file()


def test_programme_dossier_and_gate_pages_in_spanish(synthetic_ifc_project):
    """The texts the sub-phases hand to the page: programme (F1.1), dossier (F0) and the compile gates."""
    from bim2osm import dossier, ifcplan, package, programme
    from bim2osm.extract import Project

    root = synthetic_ifc_project
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(ui_language="es", layout=1)
    cfg["programme"] = {"types": {"OFFICE": "Office"}, "definitions": {"Office": "Closed office."}}
    (root / "project.json").write_text(json.dumps(cfg))
    ifcplan.build(Project.load(root))
    out = programme.write(Project.load(root), images=False)["out"]
    page = (out / "review.html").read_text()
    texts = _Texts(page).out
    for s in ("Plantas", "Normalización del plano (revisar primero)", "niveles", "dirección dominante de los muros",
              "Planta IFC", "IfcSpaces que no son rooms", "Closed office."):
        assert s in texts, s
    assert "storeys" not in texts and "dominant wall direction" not in texts
    assert "rows" not in page or programme.build(Project.load(root))["plan"][0]["item"] == "levels"  # the Excel stays English
    dossier.write(Project.load(root))
    f0 = next(root.glob("F0-project-card/revisions/*/review.html")).read_text()
    assert "Qué confirmas en esta fase" in f0 and "Documentos recibidos" in f0 and "Planos de todas las plantas" in f0 and "Archivo climático" in f0
    p = Project.load(root)
    rev = p.layout.revisions("3.1") / "r1"
    rev.mkdir(parents=True)
    f31 = package.gate_page(p, "3.1", rev, [[1, "x"]], [], []).read_text()
    assert "Fase 6 · Compilar, auditar y entregar" in f31 and 'data-s="s1"' not in f31
