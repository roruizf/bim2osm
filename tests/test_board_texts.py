"""Language of the editor of F2.1 and F2.2 (M23): English by default, Spanish with `ui_language: "es"`; what a session or
a feedback file records does not depend on the language of the page."""

import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fixtures.synthetic_ifc import run_to_rooms

from bim2osm import board, i18n
from bim2osm.board_server import page

SRC = Path(i18n.__file__).parent
EN, ES = i18n.editor_table("en"), i18n.editor_table("es")
SPANISH = re.compile(r"[áéíóúñ¿¡«»]")


class _Texts(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.out, self.skip = [], 0
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style")
        self.out += [v for k, v in attrs if k in ("placeholder", "title", "aria-label") and v]

    def handle_endtag(self, tag):
        self.skip -= tag in ("script", "style")

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.out.append(" ".join(data.split()))


def _texts(cfg):
    return i18n.editor_texts(cfg)


def test_tables_have_the_same_keys_and_fields_and_english_is_english():
    assert set(EN) == set(ES) and EN
    for k, v in EN.items():
        assert v and ES[k] and set(re.findall(r"\{(\w+)\}", v)) == set(re.findall(r"\{(\w+)\}", ES[k])), k
    assert not [k for k, v in EN.items() if SPANISH.search(v)]
    assert not [k for k, v in EN.items() if re.search(r"\b(planta|borde|contorno|rooms? de|vértice)\b", v)]
    assert "language" not in EN and sorted(p.stem for p in (i18n.DIR / "editor").glob("*.json")) == ["en", "es"]


def _preview_keys():
    """What the page of the 3D preview asks (`p3.<key>`): its own files, and the part of the shared engine it uses."""
    read = lambda f: (SRC / "viewer3d" / f).read_text(encoding="utf-8")
    own = read("preview_model.js") + read("check.js") + read("preview_ui.js")
    keys = set(re.findall(r"\{\{([\w.]+)\}\}", read("preview.html"))) - {"lang"}
    keys |= {a for x in re.findall(r"tx\(([^)]*)\)", own) for a in re.findall(r"'([\w.]+)'", x)} - {"rooms"}
    keys |= {k for k in ("unassigned", "vertical", "noType", "storeyVolume")}
    engine = set(re.findall(r"tx\('([\w.]+)'", read("core.js") + read("engine.js"))) - {"saved", "downloaded", "compass.", "search.", "search.more"}
    from bim2osm.model_check import BETTER, FIX, INFO

    keys |= {f"mc.{p}.{k}" for k in (*FIX, *BETTER, *INFO) for p in "tw"} | {"mc.t.slant0"} | {f"mc.do.{k}" for k in ("line", "outline", "vertical", "merge")}
    return {f"p3.{k}" for k in keys | engine | {"_locale"} | {f"compass.{c}" for c in ("N", "NE", "E", "SE", "S", "SW", "W", "NW")}
            if not k.endswith(".")} | {"p3.computing", "p3.drawing", "p3.failed", "p3.notready"}


def test_every_text_asked_for_exists_and_none_is_left_over():
    html = (SRC / "board_app.html").read_text(encoding="utf-8")
    js = html + (SRC / "board_stages.js").read_text(encoding="utf-8")
    py = "".join((SRC / f).read_text(encoding="utf-8") for f in ("board_server.py", "board_stages.py", "board.py"))
    used = set(re.findall(r"\{\{([\w.]+)\}\}", html)) - {"lang"}
    used |= set(re.findall(r"""\b(?:tx|en|ring|texts|self\.t|target\.t)\(\s*(?:env, |h\.env, )?["']([\w.]+)["']""", js + py))
    used |= set(re.findall(r"""["']((?:snap|why|hint|err|check|stk|d|job|rooms|close|export|split|st|c|act|how|tip)\.[\w.]+)["']""", js))
    used |= {a for x in re.findall(r"""\b(?:tx|en)\(([^()]*\?[^()]*)""", js) for a in re.findall(r'"([\w.]+)"', x) if a in EN or "." in a}
    used |= {f"chk.{k}" for k in re.findall(r'add\("\w+", "\w+", "(\w+)"', py)} | {f"at.{s}" for s in ("above", "below", "plate")}
    used |= {f"d.{op}" for op in ("add_vertical", "remove_vertical", "copy_envelope", "align_envelope", "envelope_notch", "move_vertex",
                                  "insert_vertex", "delete_vertex", "move_segment")}
    used |= {f"job.{s}" for s in re.findall(r'"key": "(\w+)"', py)} | {f"c.{m}" for m in ("stack", "strips", "split", "align")}
    used |= {"recovered.close", "recovered.close22", "recovered.reopen"} | {"load.axes", "load.plan"} | {f"side.{s}" for s in ("above", "below")} | {f"act.{m}" for m in ("splitlift", "vertlevels", "delvert")}
    used |= set(re.findall(r'"(b\.p\.\w+)"', "".join((SRC / f).read_text(encoding="utf-8") for f in (
        "outline_page.py", "rooms_page.py"))))  # why phase 3 or 4 cannot be closed
    used |= _preview_keys()
    assert not sorted(k for k in used if k not in EN and not k.endswith("."))
    assert not sorted(set(EN) - used)


def test_the_english_page_has_no_spanish_and_the_spanish_page_is_the_one_of_before():
    texts = _Texts(page()).out
    assert not [s for s in texts if SPANISH.search(s)] and "Approve storey" in texts and "Outlines and verticals" in texts
    assert '<html lang="en">' in page() and "{{" not in re.sub(r"<script>.*?</script>", "", page(), flags=re.DOTALL)
    es = page(_texts({"ui_language": "es"}))
    assert '<html lang="es">' in es
    r = subprocess.run(["git", "show", "5670820:src/bim2osm/board_app.html"], cwd=SRC, capture_output=True, text=True, check=False)
    if r.returncode != 0:
        pytest.skip("the old page is not in the git history here")
    now = " ".join(_Texts(es).out + [" ".join(_Texts(v).out) for v in ES.values()])
    # the sub-phase ids of then are the workflow's phase numbers now (F2.1 -> la fase 3)
    phase = {"F2.1": "3", "F2.2": "4", "F2.3": "5", "F1.1": "2"}
    old = [re.sub(r"(en |)(?<!/)F(2\.[123]|1\.1)\b", lambda m: f"{'en la ' if m.group(1) else ''}fase {phase['F' + m.group(2)]}", s)
           for s in _Texts(r.stdout).out]
    missing = [s for s in old if s not in now]
    # moved into a group, or the icon of a button; the export names the file of the current project layout
    assert set(missing) <= {"Acciones", "↶ Deshacer", "↷ Rehacer", "Ctrl+Z", "Ctrl+Y",
                            "deja tu feedback (feedback/F2.1-r<k>.yaml)."}


@pytest.fixture
def sessions(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    p = Project.load(synthetic_ifc_project)
    es = Project(root=p.root, cfg={**p.cfg, "ui_language": "es"})
    return {lang: Session(q, reset=True, board_dir=tmp_path / lang) for lang, q in (("en", p), ("es", es))}


def test_observations_have_the_same_key_in_both_languages(sessions):
    en, es = sessions["en"].precheck("N00"), sessions["es"].precheck("N00")
    assert [i["key"] for i in en] == [i["key"] for i in es] and [i["en"] for i in es] == [i["msg"] for i in en]
    assert "took 3.90 m² with no room" in en[0]["msg"] and "tomó 3.90 m² sin room" in es[0]["msg"]
    with pytest.raises(ValueError, match="approved"):
        sessions["en"].approve("N00", True)
        sessions["en"].step("N00", [])
    with pytest.raises(ValueError, match="aprobada"):
        sessions["es"].approve("N00", True)
        sessions["es"].step("N00", [])


def test_an_accepted_observation_is_recorded_in_english_and_shown_in_the_language_of_the_page(sessions):
    for lang, s in sessions.items():
        items = s.precheck("N00")
        s.approve("N00", True, [{"key": i["key"], "msg": i["en"]} for i in items])
        assert s.accepted()["N00"] == [i["msg"] for i in items]
        assert json.loads(s.path.read_text())["approved_notes"]["N00"][0]["msg"] == sessions["en"].precheck("N00")[0]["msg"], lang
        assert s.accepted_records() == sessions["en"].accepted_records() or lang == "en"


def test_the_acks_of_a_session_from_before_still_work(sessions):
    old = sessions["es"].precheck("N00")[0]["msg"]  # the text the page recorded before the keys: Spanish
    for s in sessions.values():
        s.approve("N00", True, [old, "algo que ya no pasa"])
    assert sessions["es"].accepted()["N00"] == [old, "algo que ya no pasa"]
    assert sessions["en"].accepted()["N00"] == [sessions["en"].precheck("N00")[0]["msg"], "algo que ya no pasa"]
    assert sessions["en"].accepted_records()["N00"] == [old, "algo que ya no pasa"]  # the record is not rewritten


def test_engine_messages_name_the_tool_of_the_page(sessions):
    import threading
    import urllib.error
    import urllib.request
    from http.server import HTTPServer

    from bim2osm.board_server import make_handler

    for lang, name in (("en", "'Edit verticals'"), ("es", "'Editar verticales'")):
        s = sessions[lang]
        srv = HTTPServer(("127.0.0.1", 0), make_handler(s))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        v = next(z["name"] for z in s.rooms["N00"] if z["fixed"])
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/step", method="POST", data=json.dumps(
            {"level": "N00", "ops": [{"op": "delete", "rooms": [v]}]}).encode())
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert name in json.loads(e.value.read())["error"]
        srv.shutdown()
        srv.server_close()


def test_echo_of_a_feedback_file_in_the_language_of_the_project(tmp_path, capsys):
    from bim2osm.cli import main

    fb = {"items": [{"id": "a", "level": "N1", "op": {"op": "merge", "rooms": ["R11", "R15"]}, "why": "x"}, {"id": "b", "level": "N1", "text": "t"}]}
    assert board.echo(fb, "en") == ["a [N1] merge R11, R15 into one room (the name R11 stays) — why: x", "b [N1] comment on the storey: t"]
    (tmp_path / "project.json").write_text("{}")
    (tmp_path / "fb.yaml").write_text(json.dumps(fb))
    assert main(["board", str(tmp_path), "--echo", str(tmp_path / "fb.yaml")]) == 0
    assert "merge R11, R15 into one room" in capsys.readouterr().out
    (tmp_path / "project.json").write_text('{"ui_language": "es"}')
    assert main(["board", str(tmp_path), "--echo", str(tmp_path / "fb.yaml")]) == 0
    assert "fusionar R11, R15 en un room" in capsys.readouterr().out


def test_the_tables_travel_with_the_package():
    from importlib.resources import files

    pkg = files("bim2osm")
    for f in ("ui_strings/editor/en.json", "ui_strings/editor/es.json", "board_app.css", "board_stages.js", "board_app.html"):
        assert pkg.joinpath(f).is_file()
