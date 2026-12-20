"""The final 3D viewer driven as a user (M20): what it draws is measured against an independent reading of the OSM; every mode,
list, search, mark and the export; both languages and both screen sizes; no network and no console error. On a synthetic
project, and on the real office when it is there."""

import csv
import json
import math
import re

import numpy as np
import pytest
import yaml
from fixtures import viewer_case
from fixtures.osm_truth import truth
from test_editor_browser import _chromium

from bim2osm import i18n, ifc_map, viewer

pytestmark = pytest.mark.slow
sync_api = pytest.importorskip("playwright.sync_api")
TABLES = {lang: i18n.viewer_table(lang) for lang in ("en", "es")}
SIZES = {"en": (1366, 768), "es": (1920, 1080)}
# words only a Spanish interface has
SPANISH = re.compile(r"\b(el|la|los|las|del|una|con|sin|para|por|que|cuenta|planta|plantas|muro|muros|abertura|aberturas|sombra|sombras|superficie|superficies|"
                     r"revisar|aprobar|cambiar|excluir|buscar|encajar|volver|capas|norte|zona|zonas|ficha|marcados|terreno|pareja|área|más|según|tipo|tipos)\b|[¿¡ñáíóú«»]", re.IGNORECASE)
JS_TEXT = """()=>{const out=[];const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);let n;while(n=w.nextNode()){const p=n.parentElement;if(p.closest('script,style'))continue;const t=n.textContent.trim();if(t)out.push(t)}
 document.querySelectorAll('[title],[placeholder],[aria-label]').forEach(e=>{for(const a of ['title','placeholder','aria-label'])if(e.getAttribute(a))out.push(e.getAttribute(a))});return out}"""
DRAWN = """()=>{const o={};for(const g in VIEWER.G){const G=VIEWER.G[g],P=G.geo.attributes.position.array,ix=G.geo.index.array;
  for(let i=0;i<ix.length;i+=3){const e=VIEWER.E[G.own[ix[i]]],p=k=>[P[3*ix[i+k]],P[3*ix[i+k]+1],P[3*ix[i+k]+2]],a=p(0),b=p(1),c=p(2),u=b.map((x,k)=>x-a[k]),v=c.map((x,k)=>x-a[k]);
   o[e.i]=(o[e.i]||0)+Math.hypot(u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0])/2}}
  return VIEWER.E.slice(0,VIEWER.nG).map((e,i)=>[e.k,e.k=='S'?(e.air?'Air':e.bc):e.k,o[i]||0,e.k=='S'?e.net:e.area,e.name])}"""
LAYOUT = """()=>({sw:document.documentElement.scrollWidth,sh:document.documentElement.scrollHeight,left:[left.scrollHeight<=left.clientHeight,left.scrollWidth<=left.clientWidth],
  clip:[...document.querySelectorAll('header>*,#left *,.tabs button,#views button')].filter(e=>e.offsetParent&&!e.closest('#leg')&&!e.closest('svg')).filter(e=>{const b=e.getBoundingClientRect();return b.right>innerWidth+1||b.bottom>innerHeight+1||(e.closest('#left')&&b.right>left.getBoundingClientRect().right+1)||(e.scrollWidth>e.clientWidth+1&&e.clientWidth>0&&getComputedStyle(e).display!='inline'&&!e.matches('.s,select,input'))}).map(e=>e.tagName+':'+e.textContent.slice(0,20))})"""
FOCUS = """step=>{const o={};VIEWER.E.slice(0,VIEWER.nG).forEach((e,i)=>{if(i%step&&!(e.k=='S'&&e.notes.length))return;VIEWER.focus(i,false);const q=VIEWER.proj(...VIEWER.inside(e)),W=document.querySelector('#stage');
  const k=e.k=='S'?['wall','floor','roof'][e.t]+(e.bc=='Surface'?'-int':'-'+e.bc):e.k;o[k]=o[k]||[0,0,0];o[k][0]++;o[k][1]+=e.vis&&q[0]>0&&q[1]>0&&q[0]<W.clientWidth&&q[1]<W.clientHeight;o[k][2]+=VIEWER.pick(...q)===e});return o}"""


def near(a, b, tol=0.001):
    return abs(a - b) <= tol * max(abs(b), 1e-9)


class Page:
    def __init__(self, browser, path, lang, size, reduced=False):
        self.lang, self.STR = lang, TABLES[lang]
        self.ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, accept_downloads=True, locale=self.STR["_locale"],
                                       **({"reduced_motion": "reduce"} if reduced else {}))
        self.ctx.add_init_script("Object.defineProperty(window,'showSaveFilePicker',{value:undefined})")
        self.pg = pg = self.ctx.new_page()
        self.log, self.req = [], []
        pg.on("console", lambda m: self.log.append(m.text) if m.type in ("error", "warning") and "ReadPixels" not in m.text else None)
        pg.on("pageerror", lambda e: self.log.append(str(e)))
        pg.on("request", lambda r: self.req.append(r.url) if not r.url.startswith(("file:", "blob:", "data:")) else None)
        pg.goto(path.as_uri())
        pg.wait_for_function("window.VIEWER")
        self.J = pg.evaluate
        b = self.J("(()=>{const r=document.querySelector('#stage canvas').getBoundingClientRect();return [r.left,r.top]})()")
        self.box = b

    def t(self, key, **kw):
        return re.sub(r"\{(\w+)\}", lambda m: str(kw.get(m[1], m[0])), self.STR[key])

    def num(self, x, d=2):
        return f"{x:.{d}f}".replace(".", "." if self.lang == "en" else ",")

    def wait(self, ms=700):
        self.pg.wait_for_timeout(ms)
        last, now = None, self._drawn()  # a loaded machine draws few frames: wait until the camera and the compass stand still
        for _ in range(40):
            if now == last:
                return
            self.pg.wait_for_timeout(150)
            last, now = now, self._drawn()

    def _drawn(self):
        return self.J("JSON.stringify(VIEWER.getView())+document.querySelector('#rose').innerHTML")

    def h3(self):
        return self.J("document.querySelector('#card h3')?.textContent||''")

    def card(self):
        return self.J("document.querySelector('#card').innerText")

    def vis(self, f):
        return self.J(f"VIEWER.E.filter(e=>e.vis&&({f})).length")

    def view(self, n):
        self.pg.click(f'#views button:text-is("{n}")')
        self.wait()

    def slide(self, i, v):
        self.J("([i,v])=>{const e=document.querySelector(i);e.value=v;e.dispatchEvent(new Event('input'));e.dispatchEvent(new Event('change'))}", [i, v])

    def click3d(self, c):
        q = self.J("c=>VIEWER.proj(...c)", c)
        self.pg.mouse.click(self.box[0] + q[0], self.box[1] + q[1])
        self.wait(150)

    def index(self, name):
        return self.J("n=>VIEWER.E.find(e=>e.name==n).i", name)

    def close(self):
        assert self.log == [] and self.req == []
        self.ctx.close()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        exe = _chromium()
        try:
            b = pw.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"], **({"executable_path": exe} if exe else {}))
        except sync_api.Error as e:
            pytest.skip(f"no Playwright Chromium: {str(e).splitlines()[0]}")
        yield b
        b.close()


def model_and_modes(p, T):
    """What is drawn = the OSM (triangles in the GPU buffers), and every legend adds up to it."""
    total = sum(T["n"])
    drawn = p.J(DRAWN)
    for k, n in zip("SOH", T["n"], strict=True):
        assert sum(1 for d in drawn if d[0] == k and d[2] > 0) == n, k
    for k, (_, a) in T["bc"].items():
        got = sum(d[2] for d in drawn if d[0] == "S" and d[1] == k) + (T["sub"] if k == "Outdoors" else 0)
        assert near(got, a), (k, got, a)
    assert near(sum(d[2] for d in drawn if d[0] == "O"), T["sub"]) and near(sum(d[2] for d in drawn if d[0] == "H"), T["sh"])
    assert max(abs(d[2] - d[3]) for d in drawn) < 0.02  # each polygon = its net area
    cats = {c["key"]: c for c in p.J("VIEWER.cats")}
    assert all(cats[k]["n"] == n and near(cats[k]["a"], a) for k, (n, a) in T["bc"].items())
    for mode in ("ty", "st", "zo", "fl", "au", "or"):
        p.pg.select_option("#mode", mode)
        c = p.J("VIEWER.cats.map(c=>[c.key,c.n,c.a])")
        assert sum(x[1] for x in c) == (total if mode in ("ty", "au", "or") else T["nspaces"] + T["n"][2]), mode
        if mode in ("st", "zo", "fl"):
            assert near(sum(x[2] for x in c if x[0] != "H"), T["floor"]), mode
    p.pg.select_option("#mode", "bc")
    assert p.J("document.querySelector('#mode').value") == "bc"


def changes(p, T):
    pg, total = p.pg, sum(T["n"])
    pg.select_option("#mode", "ch")
    p.wait(200)
    ch = {c["key"]: c["n"] for c in p.J("VIEWER.cats")}
    recut, recut_old = p.J("[VIEWER.E.filter(e=>e.chg&&e.chg[1]=='recut').length,VIEWER.D.chg.count.S.recut_old]")
    assert ch["same"] + ch["mod"] + ch["new"] == total
    assert ch["same"] - recut + recut_old + ch["mod"] + ch["gone"] == sum(T["prev"])
    assert p.J("n=>VIEWER.E.filter(e=>n.includes(e.name)&&e.k!='X'&&!['same','mod'].includes(e.chg[0])).length", T["identical"]) == 0
    assert p.J("n=>VIEWER.E.filter(e=>e.k=='X'&&n.includes(e.name)).length", T["identical_old"]) == 0
    assert p.vis("e.k=='X'") == ch["gone"]  # removed ones are ghosts
    pg.click("[data-t=todo]")
    assert p.J("document.querySelectorAll('#todo .ci').length") > 0
    pg.click("#todo .ci >> nth=0")
    p.wait()
    assert p.J("VIEWER.sel!=null||VIEWER.hot.size>0")
    pg.keyboard.press("Escape")
    pg.keyboard.press("0")
    p.wait()
    pg.select_option("#mode", "bc")
    p.wait(100)
    assert p.vis("e.k=='X'") == 0 and p.J("VIEWER.shown") == total
    return ch


def looking(p, T):
    """Views, click, card, orientation, WWR, north."""
    pg = p.pg
    k = "N" if "N" in T["walls"] else next(iter(T["walls"]))
    w = T["walls"][k]
    p.view(p.STR[f"compass.{k}"])
    p.click3d(w["c"])
    assert p.h3() == w["name"]
    assert f"\n{p.STR[f'compass.{k}']} · {p.STR['azimuth']} {p.num(w['az'])}" in p.card()
    q = p.J("c=>VIEWER.proj(...c)", w["c"])
    assert p.J(f"VIEWER.pick({q[0]},{q[1]})?.i") == p.index(w["name"])  # the first thing seen
    cam = (p.J("VIEWER.getView()")["az"] + T["north"]) % 360
    assert "NESW"[int(((cam + 45) % 360) // 90)] == k
    p.view(p.STR[f"compass.{T['win']['sector']}"])
    p.click3d(T["win"]["c"])
    assert p.h3() == T["win"]["name"] and p.num(100 * T["win"]["wwr"], 1) + " %" in p.card()
    p.view(p.STR["view.plan"])
    tip = p.J("(()=>{const d=[...document.querySelectorAll('#rose path')].find(x=>x.getAttribute('fill')=='#1d282e').getAttribute('d');return d.slice(1).split('L')[0].split(',').map(Number)})()")
    ang = math.degrees(math.atan2(tip[0], -tip[1])) % 360
    assert abs((ang - (360 - T["north"]) + 180) % 360 - 180) < 0.5
    pg.keyboard.press("Escape")
    p.view(p.STR["view.iso"])


def storeys_and_layers(p, T):
    pg, total = p.pg, sum(T["n"])
    order = sorted(T["story"], key=lambda n: T["story"][n]["z"])
    i = order.index(T["iw"]["story"])
    s = T["story"][order[i]]
    other = i - 1 if i else 1
    pg.click(f'.st[data-s="{i}"] b')
    p.wait()
    assert p.vis(f"e.st!={i}") == 0 and p.J("[...VIEWER.stories].join()") == str(i)
    assert p.vis("e.k=='S'&&e.t==0&&e.bc=='Surface'") == s["intwall"]
    assert p.vis("e.k=='S'") == s["noroof"] and p.vis("e.k=='O'") == s["subs"]
    iw = p.J("""()=>{const w=VIEWER.E.find(e=>e.vis&&e.k=='S'&&e.t==0&&e.bc=='Surface'&&e.area>15&&VIEWER.pick(...VIEWER.proj(...e.c))==e);return [w.name,VIEWER.E[w.partner].name,w.c]}""")
    p.click3d(iw[2])
    assert p.h3() == iw[0]
    pg.click("#card dl .lk >> nth=0")  # the partner
    p.wait()
    assert p.h3() == iw[1]
    pg.click("#card [data-x=back]")
    p.wait()
    assert p.h3() == iw[0]
    pg.keyboard.press(str(other + 1))
    p.wait()
    assert p.J("[...VIEWER.stories].join()") == str(other)
    if len(order) > 2:
        pg.click(f'.st[data-s="{i}"] input')
        p.wait()
        assert p.J("[...VIEWER.stories].sort().join()") == ",".join(sorted((str(i), str(other))))
    pg.keyboard.press("0")
    p.wait()
    pg.keyboard.press("Escape")
    p.wait(100)
    assert p.J("VIEWER.shown") == total
    for lay, want in (("shd", T["n"][2]), ("opn", T["n"][1]), ("int", p.J("VIEWER.E.filter(e=>e.k=='S'&&e.bc=='Surface'&&e.t!=2).length"))):
        pg.click(f"#lay [data-l={lay}]")
        p.wait(60)
        assert total - p.J("VIEWER.shown") == want, lay
        pg.click(f"#lay [data-l={lay}]")


def inside(p, T):
    """Isolate, legend, cuts, explode, transparency."""
    pg, total = p.pg, sum(T["n"])
    p.J(f"VIEWER.focus({p.index(T['iw']['name'])})")
    p.wait()
    pg.click("#card [data-iso=sp]")
    p.wait()
    assert p.J("VIEWER.shown") == T["iw"]["n"]
    pg.click("#card [data-iso=z]")
    p.wait()
    assert p.J("VIEWER.shown") == T["zones"][T["iw"]["zone"]]
    pg.click("#card [data-x=back]")
    p.wait()
    assert p.J("VIEWER.shown") == T["iw"]["n"]
    pg.click("#banner [data-b=all]")
    p.wait()
    assert p.J("VIEWER.shown") == total
    pg.click('.lr[data-c="Ground"] .n')
    p.wait(60)
    assert p.J("VIEWER.shown") == T["bc"]["Ground"][0]
    pg.click('.lr[data-c="Ground"] .n')
    pg.click('.lr[data-c="H"] .eye')
    p.wait(60)
    assert p.J("VIEWER.shown") == total - T["n"][2]
    pg.click("#legall")
    pg.keyboard.press("Escape")
    p.view(p.STR["view.plan"])
    roof = p.J("VIEWER.E.filter(e=>e.k=='S'&&e.t==2&&e.st==VIEWER.D.stories.length-1&&e.bc=='Outdoors').sort((a,b)=>b.area-a.area)[0].c")
    seen = "c=>{const e=VIEWER.pick(...VIEWER.proj(...c));return [Math.min(...e.ring.map(p=>p[2])),e.st]}"
    top = len(T["story"]) - 1
    assert p.J(seen, roof)[1] == top
    z = max(v["z"] for v in T["story"].values()) - 0.3  # under the floor of the top storey
    p.slide("#cz", p.J("z=>Math.ceil(Math.max(...VIEWER.E.filter(e=>e.grp2).flatMap(e=>e.ring.map(p=>p[2])))*10)/10+.1-z", z))
    p.wait()
    low = p.J(seen, roof)
    o = p.J("document.querySelector('#czo').textContent")
    cut = float(o.replace("≤", "").replace("m", "").replace(",", ".").strip())
    assert abs(cut - z) < 0.11 and low[0] <= cut and low[1] < top
    pg.click("#cutreset")
    p.wait()
    p.view(p.STR["view.iso"])
    p.slide("#cy", p.J("+document.querySelector('#cy').max") * 0.5)
    p.wait(200)
    assert p.J("document.querySelector('#cyo').textContent").startswith("≥")  # the side of the viewer goes
    pg.click("#cyf")
    assert p.J("document.querySelector('#cyo').textContent").startswith("≤")
    p.slide("#cx", 3)
    assert "m" in p.J("document.querySelector('#cxo').textContent")
    pg.click("#cutreset")
    p.wait()
    p.slide("#ex", 10)
    p.wait()
    assert p.J("VIEWER.U.uExp.value") == 10 and p.J("getComputedStyle(document.querySelector('.lab')).display") == "block"
    pg.click("#cutreset")
    p.wait()
    p.slide("#op", 80)
    p.wait(100)
    assert p.J("i=>{const e=VIEWER.pick(...VIEWER.proj(...VIEWER.E[i].c));return e.bc=='Surface'||e.k=='H'}", p.index(T["iw"]["name"]))  # through the envelope
    pg.click("#cutreset")
    p.wait()


def keyboard_and_mouse(p, T):
    pg = p.pg
    pg.keyboard.press("Escape")
    p.J("VIEWER.select(3)")
    W = p.J("[innerWidth,innerHeight]")
    x, y = p.box[0] + 40, W[1] - 120
    pg.mouse.move(x, y)
    pg.keyboard.press("f")
    p.wait()
    pg.keyboard.press("Escape")
    p.wait(60)
    assert p.J("VIEWER.sel") is None
    a = p.J("VIEWER.getView()")
    pg.mouse.down()
    pg.mouse.move(x + 150, y - 60, steps=5)
    pg.mouse.up()
    b = p.J("VIEWER.getView()")
    assert abs(a["az"] - b["az"]) > 5 and p.J("VIEWER.sel") is None  # dragging orbits, it does not select
    pg.mouse.wheel(0, -600)
    p.wait(200)
    assert p.J("VIEWER.getView().zoom") > b["zoom"]
    t = p.J("VIEWER.getView().t")
    pg.mouse.down(button="right")
    pg.mouse.move(x + 250, y - 20, steps=4)
    pg.mouse.up(button="right")
    assert p.J("VIEWER.getView().t") != t


def sizes_and_language(p, T, names):
    pg = p.pg
    for size in SIZES.values():
        pg.set_viewport_size({"width": size[0], "height": size[1]})
        p.wait(300)
        for mode in ("bc", "zo"):
            pg.select_option("#mode", mode)
            p.J("VIEWER.select(0)")
            for tab in ("todo", "card"):
                pg.click(f"[data-t={tab}]")
                r = p.J(LAYOUT)
                assert r["sw"] <= size[0] and r["sh"] <= size[1] and all(r["left"]) and not r["clip"], (size, mode, r)
                assert p.J("t=>{const e=document.getElementById(t);return e.scrollWidth<=e.clientWidth}", tab), (size, tab)
    assert p.J("document.documentElement.lang") == p.lang
    texts = set()
    for m in p.J("[...document.querySelectorAll('#mode option')].map(o=>o.value)"):
        pg.select_option("#mode", m)
        for n in names:
            p.J("n=>VIEWER.select(VIEWER.E.findIndex(e=>e.name==n))", n)
            for tab in ("card", "todo", "marks"):
                pg.click(f"[data-t={tab}]")
                texts |= set(p.J(JS_TEXT))
    p.J("VIEWER.select(null)")
    pg.click("[data-t=card]")
    texts |= set(p.J(JS_TEXT))
    assert not [t for t in texts if t in p.STR and "." in t], "a key shown as it is"
    if p.lang == "en":
        data = set(p.J("VIEWER.E.map(e=>e.name).concat(VIEWER.D.src.flatMap(s=>[s[3],s[8]]),VIEWER.D.U.map(u=>u[3]),VIEWER.D.zones)"))
        assert not [t for t in texts - data if SPANISH.search(t)]
    pg.select_option("#mode", "bc")


def in_sight(browser, path, lang, step, least):
    """Focus on a sample of every kind: it is on, inside the view, and nothing is in front of it."""
    p = Page(browser, path, lang, (1920, 1080), reduced=True)
    r = p.J(FOCUS, step)
    assert sum(v[0] for v in r.values()) == sum(v[1] for v in r.values()), r
    share = [sum(v[i] for k, v in r.items() if k != "roof-int") for i in (0, 2)]
    assert share[1] / share[0] >= least, r
    p.close()


def export(p, f):
    with p.pg.expect_download() as d:
        p.pg.click("#export")
    d.value.save_as(f)
    assert d.value.suggested_filename == "feedback-3d.yaml"
    return yaml.safe_load(f.read_text(encoding="utf-8"))


@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_viewer_as_a_user(browser, tmp_path, lang, monkeypatch):
    hatch = {"id": 99, "guid": viewer_case.GUID["hatch"], "cls": "IfcDoor", "name": "Hatch E", "type": "", "storey": "L1", "pts": np.array([(2, 2, 6), (3, 3, 6.2)])}
    monkeypatch.setattr(ifc_map, "cached_inventory", lambda project: [hatch])
    project = viewer_case.project(tmp_path / "p", lang)
    r = viewer.write(project)
    revs = project.layout.revisions("3.1")
    assert r["out"] == revs / "r2" / "viewer.html" and r["missing"] == [] and r["lang"] == lang
    T = truth(revs / "r2" / "demo.osm", revs / "r1" / "demo.osm")
    p = Page(browser, r["out"], lang, SIZES[lang])
    pg = p.pg
    assert pg.title() in (f"Phase 6 · r2 · {p.STR['model3d']} · demo", f"Fase 6 · r2 · {p.STR['model3d']} · demo") and p.STR["sub"].split("·")[2].split("}")[1].strip().split()[0] in p.J("document.querySelector('#sub').textContent")
    assert p.J("document.querySelector('#kN').textContent") == "2"
    model_and_modes(p, T)
    ch = changes(p, T)
    assert (ch["mod"], ch["new"], ch["gone"]) == (1, 1, 1)  # the window, the screen here and the one there
    looking(p, T)
    storeys_and_layers(p, T)
    inside(p, T)

    # where each thing comes from (mapping.csv), and the reason when from nothing
    win = p.index(T["win"]["name"])
    p.J(f"VIEWER.focus({win})")
    p.wait()
    card = p.card()
    assert viewer_case.GUID["window"] in card and "Window A" in card and "IfcWindow" in card and p.STR["how.placed"] in card and "100 %" in card
    assert p.num(97.6, 1) + " %" in card and p.num(2.05) in card and viewer_case.GUID["space"] in card and "Office 01" in card
    p.J("n=>VIEWER.focus(VIEWER.E.find(e=>e.name==n).i)", T["win"]["host"])
    assert viewer_case.GUID["wall"] in p.card() and p.STR["how.body"] in p.card()
    p.J(f"VIEWER.focus({p.index(T['iw']['name'])})")
    assert p.STR["src.interior_wall"] in p.card() and p.STR["noSource"] in p.card()
    pg.select_option("#mode", "or")
    assert {c["key"]: c["n"] for c in p.J("VIEWER.cats")} == {"O": 2, "H": 2, "S": 1, "x": T["n"][0] - 1}
    pg.select_option("#mode", "au")
    assert {c["key"]: c["n"] for c in p.J("VIEWER.cats")} == {"g7": 2, "cob": 2, "ok": T["n"][0] - 2, "okc": 1, "none": 1}
    pg.select_option("#mode", "bc")

    # to check: audit, coverage, what is not modelled
    pg.click("[data-t=todo]")
    assert p.J("document.querySelectorAll('#todo .it').length") == 2 + 1 + 1 and f"({4})" in pg.inner_text("[data-t=todo]")
    text = pg.inner_text("#todo")
    assert p.STR["todo.G7"] in text and p.STR["todo.COB"] in text and "Hatch E" in text and "G6 ok" in text and not pg.locator("#missing").count()
    pg.click('#todo .it:has-text("Hatch E")')
    p.wait()
    assert p.STR["why.hatch"] in p.card() and p.J("VIEWER.E[VIEWER.sel].box.length") == 2

    # what could be better, its marks in the scene and the switch
    pg.keyboard.press("Escape")
    assert p.J("VIEWER.marked") == 0  # only while the list is open
    pg.click("[data-t=todo]")
    assert p.J("VIEWER.SEQ.map(x=>[x.group,x.kind,x.g7].join()).join(' ')") == "better,lines,2" and p.J("VIEWER.marked") > 0
    pg.uncheck("[data-mk]")
    assert p.J("VIEWER.marked") == 0
    pg.check("[data-mk]")
    assert p.J("VIEWER.marked") > 0
    pg.click("[data-better]")
    v = p.J("VIEWER.getView()")
    pg.click("#better .en")
    p.wait()
    on = pg.inner_text("#better .en.on")
    assert p.num(0.05) + " m" in on and "x = " + p.num(11, 3) in on and p.STR["mc.w.lines"] in on and "G7" in on
    assert p.J("VIEWER.hot.size") == 1 and p.J("VIEWER.cur") == 0 and p.J("VIEWER.sel") is None
    pg.keyboard.press("Escape")
    p.wait()
    w = p.J("VIEWER.getView()")
    assert p.J("VIEWER.cur") is None and w["zoom"] == pytest.approx(v["zoom"], rel=0.01) and w["az"] == pytest.approx(v["az"], abs=0.5)
    pg.click("#better .en")
    pg.click("#better .en .ex .lk")  # one of its pieces: its card, to mark it
    p.wait()
    assert p.J("VIEWER.E[VIEWER.sel].notes.length") == 1 and p.STR["auditG7"] in p.card()
    small = p.h3()

    # marks, search, export, reload
    pg.click("[data-act=exclude]")
    pg.fill("#txt", 'Absorb into the neighbour: "0,13 m²" — check')
    pg.fill("#q", viewer_case.GUID["window"])
    p.wait(60)
    assert p.J("document.querySelectorAll('#res a').length") == 1
    pg.keyboard.press("Enter")
    p.wait()
    assert p.h3() == T["win"]["name"]
    pg.click("[data-act=change]")
    pg.fill("#txt", "Sill 0.90")
    pg.fill("#q", T["iw"]["zone"])
    pg.keyboard.press("Enter")
    p.wait()
    assert p.J("VIEWER.shown") == T["zones"][T["iw"]["zone"]]
    pg.click("#banner [data-b=all]")
    pg.fill("#q", T["iw"]["space"])
    p.wait(60)
    pg.keyboard.press("Enter")
    p.wait()
    assert p.J("VIEWER.shown") == T["iw"]["n"]
    pg.click("#banner [data-b=all]")
    pg.fill("#q", "")
    p.J("VIEWER.select(VIEWER.E.findIndex(e=>e.k=='U'))")
    pg.fill("#txt", "Confirm it is not modelled")
    p.J("VIEWER.select(VIEWER.E.findIndex(e=>e.k=='X'))")
    pg.click("[data-act=approve]")
    pg.click("[data-t=marks]")
    pg.fill("#general", "General comment: ok")
    assert "revisions/r2/" in pg.inner_text("#marks .send") and "feedback-3d.yaml" in pg.inner_text("#marks .send")
    pg.reload()
    pg.wait_for_function("window.VIEWER")
    assert pg.inner_text("[data-t=marks]") == p.STR["tab.marks"] + " (4)"
    y = export(p, tmp_path / "feedback-3d.yaml")
    assert (y["phase"], y["revision"], y["approve_rest"], y["general"]) == (6, "r2", True, "General comment: ok")
    ids = {i["id"]: i for i in y["items"]}
    assert ids[small] == {"id": small, "action": "exclude", "text": 'Absorb into the neighbour: "0,13 m²" — check', "kind": "surface"}
    assert ids[T["win"]["name"]] == {"id": T["win"]["name"], "action": "change", "text": "Sill 0.90", "kind": "opening", "ifc_guid": [viewer_case.GUID["window"]]}
    assert ids[viewer_case.GUID["hatch"]]["action"] == "comment" and ids[viewer_case.GUID["hatch"]]["kind"] == "ifc" and ids[viewer_case.GUID["hatch"]]["ifc_guid"] == [viewer_case.GUID["hatch"]]
    assert [i["kind"] for i in y["items"] if i["id"].startswith("r1:")] == ["removed"] and len(ids) == 4
    pg.click("[data-t=marks]")
    pg.click("#marks .x >> nth=0")
    p.wait(60)
    assert pg.inner_text("[data-t=marks]") == p.STR["tab.marks"] + " (3)"
    keyboard_and_mouse(p, T)
    sizes_and_language(p, T, [T["win"]["name"], T["iw"]["name"], "IFC-700-screen-1a", "Hatch E", small])
    p.close()
    in_sight(browser, r["out"], lang, 1, 0.9)


def test_a_bare_osm_still_opens_and_says_what_is_missing(browser, tmp_path):
    """No mapping, audit, coverage, programme nor previous revision."""
    project = viewer_case.project(tmp_path / "p", recorded=False)
    r = viewer.write(project, previous="none")
    assert sorted(r["missing"]) == ["audit", "coverage", "mapping", "openings", "previous", "programme"]
    p = Page(browser, r["out"], "en", (1366, 768))
    T = truth(project.layout.revisions("3.1") / "r2" / "demo.osm")
    model_and_modes(p, T)
    looking(p, T)
    assert p.J("[...document.querySelectorAll('#mode option')].map(o=>o.value).join()") == "bc,ty,st,zo,fl,au,or"
    p.J(f"VIEWER.focus({p.index(T['win']['name'])})")
    assert p.STR["src.no_mapping"] in p.card()
    p.pg.click("[data-t=todo]")
    text = p.pg.inner_text("#missing")
    for k in ("mapping", "coverage", "openings", "audit", "programme", "previous"):
        assert p.STR[f"missing.{k}"] in text
    assert p.J("document.querySelectorAll('#todo .it').length") == 2 and "G3 ok" in p.pg.inner_text("#todo")  # computed from the OSM
    p.close()


def test_the_button_of_the_review_pages_opens_it(browser, tmp_path, monkeypatch):
    """F2.3 and F3.1, from the revision and from the approved copy on top."""
    from bim2osm import package

    project = viewer_case.project(tmp_path / "p")
    lay = project.layout
    for sid in ("1.1", "2.1", "2.2"):
        (lay.revisions(sid) / "r1").mkdir(parents=True)
    (lay.revisions("3.1") / "r2").rename(tmp_path / "later")
    rev23 = lay.next_revision("2.3")
    rev23.mkdir(parents=True)
    links = package._viewer_links(lay, rev23)  # written before F3.1 is delivered
    (tmp_path / "later").rename(lay.revisions("3.1") / "r2")
    rev31 = lay.revisions("3.1") / "r2"
    viewer.write(project)
    package.gate_page(project, "2.3", rev23, [], [], [], viewer=links)
    package.gate_page(project, "3.1", rev31, [], [], [], viewer=("viewer.html", "viewer.html"))
    for sid, rev in (("2.3", rev23), ("3.1", rev31)):
        package.deliver(project.root, sid, rev, [], [])
    package.approve(project.root, ["2.3", "3.1"])
    ctx = browser.new_context(viewport={"width": 1366, "height": 768})
    for page in (rev23 / "review.html", rev31 / "review.html", lay.subphase("2.3") / "review.html", lay.subphase("3.1") / "review.html"):
        pg = ctx.new_page()
        pg.goto(page.as_uri())
        assert pg.inner_text(".v3d") == "Open the 3D model" and pg.evaluate("document.documentElement.scrollWidth") == 1366
        with ctx.expect_page() as other:
            pg.click(".v3d")
        other.value.wait_for_function("window.VIEWER")
        assert other.value.evaluate("VIEWER.D.revision") == "r2", page
        other.value.close()
        pg.close()
    ctx.close()


def test_the_f23_button_follows_a_new_f31_delivery(browser, tmp_path):
    """run --from 3.1: the F2.3 page in review opens the viewer of the F3.1 revision just delivered (the page points at
    r3, it is relinked to r2, the viewer that exists)."""
    from bim2osm import package

    project = viewer_case.project(tmp_path / "p")
    lay = project.layout
    rev23 = lay.next_revision("2.3")
    rev23.mkdir(parents=True)
    old = package._viewer_links(lay, rev23)
    viewer.write(project)
    package.gate_page(project, "2.3", rev23, [], [], [], viewer=old)
    package.deliver(project.root, "2.3", rev23, [], [])
    assert old[0].endswith("revisions/r3/viewer.html")
    package.relink_viewer(project, lay.revisions("3.1") / "r2")
    pg = browser.new_page()
    pg.goto((rev23 / "review.html").as_uri())
    with pg.context.expect_page() as other:
        pg.click(".v3d")
    other.value.wait_for_function("window.VIEWER")
    assert other.value.evaluate("VIEWER.D.revision") == "r2"
    other.value.close()
    pg.close()


@pytest.mark.realdata
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_real_office(browser, case, tmp_path, lang):
    """Areas and counts of a real model against an independent reading of its OSM; the same numbers as the approved prototype."""
    from bim2osm.deliver import osm_name
    from bim2osm.extract import Project

    root = case("ifc-office")
    name = osm_name(Project.load(root))
    revs = root / "F3-model" / "3.1-compile-deliver" / "revisions"
    osm, before = revs / "r8" / f"{name}.osm", revs / "r7" / f"{name}.osm"
    if not (osm.exists() and before.exists()):
        pytest.skip(f"case 'ifc-office': {name} r8 and r7 not present")
    if viewer._sha(osm) != viewer._sha(root / "_work/compile/_work/B/building.osm"):
        pytest.skip(f"case 'ifc-office': {name} was compiled again after r8")
    r = viewer.write(Project.load(root), osm, tmp_path / "viewer.html", before, lang)
    assert r["seconds"] < 20 and r["changes"]["S"] == {"same": 1889, "mod": 34, "new": 9, "gone": 7, "old": 1930, "recut": 0, "recut_old": 0}
    assert {k: r["changes"]["H"][k] for k in ("same", "mod", "new", "gone")} == {"same": 266, "mod": 5, "new": 187, "gone": 17}
    assert r["g7"] == r["better_g7"] == 12 and r["missing"] == ["mapping"]
    T = truth(osm, before, window=("N02", "N"))
    p = Page(browser, r["out"], lang, SIZES[lang])
    model_and_modes(p, T)
    changes(p, T)
    looking(p, T)
    storeys_and_layers(p, T)
    inside(p, T)
    p.pg.click("[data-t=todo]")
    rows = lambda f: list(csv.DictReader(f.open(encoding="utf-8-sig")))
    g7 = json.loads((root / "_work/compile/_work/B/audit.json").read_text())["checks"][6]["items"]
    want = len(g7) + sum(x["status"] != "compiled" for x in rows(root / "F2-schema/2.3-openings-zones/openings-source.csv"))
    want += sum(x["status"] != "covered" for x in rows(root / "_work/agent/envelope/shading.csv"))
    assert p.J("document.querySelectorAll('#todo .it').length") == want
    p.pg.click("#todo .it >> nth=3")
    p.wait()
    assert p.h3() in [g["surface"] for g in g7]
    keyboard_and_mouse(p, T)
    sizes_and_language(p, T, [T["win"]["name"], T["iw"]["name"], "IFC-1216-screen-1a", "0.28-Toilet-1203_Wall_Outdoors_1"])
    ms = p.J("""()=>{const v=VIEWER.getView(),gl=document.querySelector('#stage canvas').getContext('webgl2'),px=new Uint8Array(4),t=[];for(let i=0;i<40;i++){const a=performance.now();VIEWER.setView({...v,az:v.az+i*3});VIEWER.render();gl.readPixels(0,0,1,1,gl.RGBA,gl.UNSIGNED_BYTE,px);t.push(performance.now()-a)}return t.sort((a,b)=>a-b)[20]}""")
    assert ms < 200  # software rendering; measured under 100 ms on an idle machine
    p.close()
    if lang == "en":
        in_sight(browser, r["out"], lang, 5, 0.95)
