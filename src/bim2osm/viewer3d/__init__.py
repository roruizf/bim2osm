"""The 3D scene shared by the pages that draw a model (M20, M20b): three.js r160 (MIT, `three-r160/`, as published),
`core.js` (state and texts), `engine.js` (scene, views, storeys, layers, cuts, picking), `check.js` (list and marks of the
model check) and `base.css`, `check.css` (look). Served from the package: no network.

`preview.html` + `preview_model.js` + `preview_ui.js` are the "3D preview" of the editor (`bim2osm.preview3d`);
`viewer.html` + `viewer_model.js` + `viewer_ui.js` the final 3D viewer (`bim2osm.viewer`), one file with everything inside."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).parent


@lru_cache
def read(name: str) -> str:
    """A file of the scene; `base.css` with the colours and controls of every page before it. Read once: a server answers with the files of
    its start."""
    if name == "base.css":
        from bim2osm.ui_style import css

        return css("viewer3d/base.css")
    return (HERE / name).read_text(encoding="utf-8")


@lru_cache
def three_js() -> str:
    """three.js and OrbitControls as one classic script: THREE, OrbitControls."""
    core = read("three-r160/three.module.min.js")
    i = core.rindex("export{")
    names = core[i + 7:core.rindex("}")]
    ret = ",".join(f"{b}:{a}" for a, b in (p.split(" as ") if " as " in p else (p, p) for p in names.split(",")))
    orbit = read("three-r160/OrbitControls.js")
    m = re.search(r"import \{(.*?)\} from 'three';", orbit, re.DOTALL)
    orbit = orbit.replace(m.group(0), f"const {{{m.group(1)}}}=THREE;").replace("export { OrbitControls };", "return OrbitControls;")
    return (f"/*! three.js r160 and OrbitControls\n{read('three-r160/LICENSE')}*/\n"
            f"const THREE=(function(){{{core[:i]}return{{{ret}}}}})();\nconst OrbitControls=(function(){{{orbit}}})();")


def _page(template: str, table: dict, lang: str, parts: tuple[tuple[str, str], ...]) -> str:
    """The template with its texts and, in order, the parts it asks for. ``<`` never closes a script from the data."""
    html = re.sub(r"\{\{([\w.]+)\}\}", lambda m: lang if m[1] == "lang" else
                  table[m[1]].replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;"), read(template))
    for mark, text in (("/*STR*/", _json(table)), *parts):
        html = html.replace(mark, text, 1)
    return html


def _json(o) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/").replace("<!--", "\\u003c!--")


def preview_page(data: dict, texts, fail: str = "") -> str:
    """The page of the 3D preview with its data inside; three.js comes from /static/three.js (the same server). `texts`:
    the editor's (keys `p3.*`); `fail`: the script that says what failed (`board_server.fail_script`)."""
    table = {k[3:]: v for k, v in texts.strings.items() if k.startswith("p3.")}
    return _page("preview.html", table, texts.lang, (
        ("/*FAIL*/", fail), ("/*CSS*/", read("base.css") + read("preview.css") + read("check.css")), ("/*DATA*/", _json(data)),
        ("/*APP*/", "\n".join(read(f) for f in ("core.js", "preview_model.js", "engine.js", "check.js", "preview_ui.js")))))


def viewer_page(data: dict, texts) -> str:
    """The final 3D viewer, self-contained. `texts`: i18n.viewer_texts."""
    return _page("viewer.html", texts.strings, texts.lang, (
        ("/*CSS*/", read("base.css") + read("check.css") + read("viewer.css")), ("/*THREE*/", three_js()), ("/*DATA*/", _json(data)),
        ("/*APP*/", "\n".join(read(f) for f in ("core.js", "viewer_model.js", "engine.js", "check.js", "viewer_ui.js")))))
