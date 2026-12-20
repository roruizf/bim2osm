"""The final 3D viewer (bim2osm.viewer): its data, what changed (bim2osm.osm_changes), what is missing, where it is written and
linked. How it is used in a browser: tests/e2e/test_viewer_browser.py."""

import json
import re
import shutil
from importlib import resources
from pathlib import Path

import pytest
from conftest import case
from fixtures import viewer_case

openstudio = pytest.importorskip("openstudio")

from bim2osm import deliver, i18n, model_check, osm_changes, package, viewer, viewer3d
from bim2osm.cli import main
from bim2osm.extract import Project

HERE = Path(viewer3d.__file__).parent


def _data(page: Path) -> dict:
    text = page.read_text(encoding="utf-8")
    return json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', text, re.DOTALL)[1])


def _revs(p):
    return p.layout.revisions("3.1")


# ---------------------------------------------------------------- texts and files

def test_tables_have_the_same_keys_and_fields_and_english_is_english():
    en, es = (json.loads((i18n.DIR / "viewer" / f"{k}.json").read_text(encoding="utf-8")) for k in ("en", "es"))
    assert set(en) == set(es)
    fields = lambda s: sorted(re.findall(r"\{(\w+)\}", s))
    assert not [k for k in en if not en[k] or not es[k] or fields(en[k]) != fields(es[k])]
    assert not [k for k, v in en.items() if re.search(r"[áéíóúñ¿¡«»]", v)]


def test_every_text_asked_for_exists_and_none_is_left_over():
    read = lambda f: (HERE / f).read_text(encoding="utf-8")
    table = i18n.viewer_table("en")
    js = "".join(read(f) for f in ("core.js", "engine.js", "check.js", "viewer_model.js", "viewer_ui.js"))
    used = set(re.findall(r"\{\{([\w.]+)\}\}", read("viewer.html"))) - {"lang"}
    used |= {a for x in re.findall(r"tx\(([^()]*)\)", js) for a in re.findall(r"'([\w.]+)'", x)}
    py = Path(viewer.__file__).read_text(encoding="utf-8")
    used |= {f"missing.{k}" for k in re.findall(r"""miss\("([\w.]+)\"""", py)} | {f"how.{k}" for k, _ in viewer.HOW} | {f"why.{k}" for k in (*viewer.WHY.values(), "other", "missing", "shade")}
    from bim2osm.ifc_map import REASONS

    used |= {f"src.{k}" for k in (*REASONS, "unknown", "no_mapping")}
    kinds = [*model_check.BETTER, "audit"]
    used |= {f"mc.{a}.{k}" for a in "tw" for k in kinds if k not in ("note", "closing")}
    groups = ("sub.", "cov.", "compass.", "was.", "grp.", "act.", "do.", "ch.", "chr.", "search.", "todo.", "bc.", "view.", "k.", "note.")
    assert not sorted(k for k in used if k not in table and not k.endswith(".") and k not in (".s", "In", "G7", "fix"))
    own = json.loads((i18n.DIR / "viewer" / "en.json").read_text(encoding="utf-8"))
    assert not sorted(k for k in own if k not in used and not k.startswith(groups) and f"'{k}'" not in js and k != "_locale")


def test_the_page_travels_with_the_package_and_asks_for_nothing():
    pkg = resources.files("bim2osm")
    for f in ("viewer3d/viewer.html", "viewer3d/viewer.css", "viewer3d/viewer_model.js", "viewer3d/viewer_ui.js", "viewer3d/check.js", "viewer3d/check.css",
              "viewer3d/engine.js", "viewer3d/core.js", "ui_strings/viewer/en.json", "ui_strings/viewer/es.json"):
        assert pkg.joinpath(f).is_file(), f
    page = viewer3d.viewer_page({"project": "a <!-- b </script> c"}, i18n.viewer_texts("en"))
    assert not re.search(r"""(src|href)=["']?(https?:)?//|@import|url\(""", page.replace("http://www.w3.org", "")) and "{{" not in page.split("<script>")[0]
    assert "</script> c" not in page and "<!-- b" not in page


# ---------------------------------------------------------------- changes by geometry

def _between(a, b):
    r = osm_changes.between(a, b)
    return {k: {x: v for x, v in r[k]["count"].items() if x in ("mod", "new", "gone", "recut", "recut_old") and v} for k in "SOH"}


def test_the_same_model_compiled_twice_has_no_changes():
    a, b = viewer_case.model(), viewer_case.model(swap=True)
    names = lambda m: sorted(s.nameString() for s in m.getSubSurfaces())
    assert names(a) != names(b)  # numbered in another order: by name, they would have changed
    assert _between(a, b) == {"S": {}, "O": {}, "H": {}}


def _cut_roof(m, x):
    """The roof of 1.02-Store in two pieces that meet at x."""
    roof = next(s for s in m.getSurfaces() if s.surfaceType() == "RoofCeiling" and s.space().get().nameString() == "1.02-Store")
    sp = roof.space().get()
    ox = sp.xOrigin()
    pts = [(v.x() + ox, v.y(), v.z()) for v in roof.vertices()]
    x0, x1, y0, y1, z = min(p[0] for p in pts), max(p[0] for p in pts), min(p[1] for p in pts), max(p[1] for p in pts), pts[0][2]
    roof.remove()
    for a, b in ((x0, x), (x, x1)):
        s = openstudio.model.Surface(viewer_case.points((a - ox, y0, z), (b - ox, y0, z), (b - ox, y1, z), (a - ox, y1, z)), m)
        s.setSpace(sp)
        s.setSurfaceType("RoofCeiling")
        s.setOutsideBoundaryCondition("Outdoors")
    return m


def test_the_same_area_cut_in_another_place_is_not_a_change():
    a, b = _cut_roof(viewer_case.model(), 15.0), _cut_roof(viewer_case.model(), 19.0)
    assert _between(a, b) == {"S": {"recut": 2, "recut_old": 2}, "O": {}, "H": {}}
    r = osm_changes.between(a, b)["S"]["count"]
    assert r["same"] == len(a.getSurfaces())
    assert _between(a, viewer_case.model()) == {"S": {"recut": 2, "recut_old": 1}, "O": {}, "H": {}}  # whole before


def test_a_wall_that_moves_is_a_change_and_so_is_an_attribute():
    got = _between(viewer_case.model(split_above=13.0), viewer_case.model())
    assert "recut" not in got["S"] and got["S"]["mod"] >= 6 and not got["O"]  # the same plane, but other rooms on it
    m = viewer_case.model()
    floor = next(s for s in m.getSurfaces() if s.outsideBoundaryCondition() == "Ground")
    floor.setOutsideBoundaryCondition("Adiabatic")
    r = osm_changes.between(m, viewer_case.model())["S"]
    assert [x[:2] for x in r["res"] if x[0] != "same"] == [("mod", "bc")]
    got = osm_changes.between(viewer_case.model(tau=0.7), viewer_case.model())["H"]
    assert {x[:2] for x in got["res"]} == {("mod", "trans")}


# ---------------------------------------------------------------- the data

def test_sources_of_another_osm_are_not_shown(tmp_path):
    p = viewer_case.project(tmp_path / "p")
    r2 = _revs(p) / "r2" / "demo.osm"
    d = _data(viewer.write(p, out=tmp_path / "v.html")["out"])
    assert d["missing"] == [["inventory", {}]] and d["mapped"] and [len(n) for n in (d["S"], d["O"], d["H"], d["U"])] == [26, 2, 2, 1]
    old = _data(viewer.write(p, osm=_revs(p) / "r1" / "demo.osm", out=tmp_path / "v1.html")["out"])
    keys = [m[0] for m in old["missing"]]
    assert {"mapping", "audit", "coverage.other", "openings", "previous"} == set(keys) and not old["U"] and old["revision"] == "r1"
    assert all(h[5] >= 0 and d_["src"][h[5]][1] for d_ in (d,) for h in d["H"])
    # coverage written before its hash: the file it names decides
    env = p.work / "agent" / "envelope" / "summary.json"
    for named, shown in ((f"data/p/{r2.relative_to(p.root)}", True), (f"data/p/{(_revs(p) / 'r1' / 'demo.osm').relative_to(p.root)}", False)):
        env.write_text(json.dumps({"osm": named}))
        missing = [m[0] for m in _data(viewer.write(p, out=tmp_path / "v.html")["out"])["missing"]]
        assert ("coverage.other" not in missing) == shown, named


def test_the_small_surfaces_of_the_audit_are_all_in_the_entries(tmp_path):
    p = viewer_case.project(tmp_path / "p")
    d = _data(viewer.write(p, out=tmp_path / "v.html")["out"])
    assert [(e["group"], e["kind"], e["g7"]) for e in d["check"]["entries"]] == [("better", "lines", 2)] and d["check"]["g7"] == 2
    assert d["check"]["limits"]["floor"] == model_check.FLOOR_WIDTH
    # a check that fails: one entry per element, before the rest
    f = _revs(p) / "r2" / "audit.json"
    a = json.loads(f.read_text())
    floor = next(s[0] for s in d["S"] if s[1] == 1)
    a["checks"].append({"id": "G4", "name": "Hidden exterior", "verdict": "FAIL", "items": [{"surface": floor, "against": d["S"][5][0], "overlap_m2": 0.4}]})
    f.write_text(json.dumps(a))
    e = _data(viewer.write(p, out=tmp_path / "v.html")["out"])["check"]["entries"][0]
    assert e["group"] == "fix" and e["kind"] == "audit" and len(e["els"]) == 2 and "overlap_m2 0.4" in e["msg"]


def test_the_check_of_a_model_is_the_one_of_the_editor():
    """Verticals that do not line up, a jog and a narrow room are told apart as in the third tab."""
    from shapely.geometry import box

    sp = [("A", 0, box(0, 0, 3, 3), True), ("B", 1, box(0, 0, 3.3, 3), True), ("C", 1, box(4, 0, 5, 9), False)]
    spaces = [{"name": n, "level": k, "poly": q, "fixed": f, "at": [0, 0]} for n, k, q, f in sp]
    piece = {"space": 1, "other": 0, "type": "Floor", "bc": "Surface", "ring": [(3, 0, 3), (3, 3, 3), (3.3, 3, 3), (3.3, 0, 3)], "area": 0.9, "width": 0.3, "small": False}
    got = model_check.of_model(["N00", "N01"], spaces, [piece])
    assert [e["kind"] for e in got["entries"]] == ["narrow", "stack"] or [e["kind"] for e in got["entries"]] == ["stack", "narrow"]
    loose = model_check.of_model(["N00", "N01"], [{**s, "fixed": False} for s in spaces], [piece])
    assert {e["kind"] for e in loose["entries"]} == {"lines", "narrow"} and loose["counts"]["fix"] == 0


@pytest.mark.realdata
@pytest.mark.parametrize(("role", "n"), [("ifc-office", 12), ("ifc-housing", 3)])
def test_real_projects_add_up_to_the_audit(tmp_path, role, n):
    root = case(role)
    if not (root / "F3-model/3.1-compile-deliver/revisions").is_dir():
        pytest.skip(f"case '{role}': no delivered revisions under {root}")
    r = viewer.write(Project.load(root), out=tmp_path / "v.html")
    g7 = next(c for c in json.loads((root / "_work/compile/_work/B/audit.json").read_text())["checks"] if c["id"] == "G7")["items"]
    assert r["g7"] == r["better_g7"] == len(g7) == n and 0 < r["better"] < 30 and r["seconds"] < 20


# ---------------------------------------------------------------- where it is written and linked

def test_an_approved_package_is_never_written_to(tmp_path):
    p = viewer_case.project(tmp_path / "p")
    rev = _revs(p) / "r2"
    package.deliver(p.root, "3.1", rev, [], [])
    assert main(["viewer", str(p.root)]) == 0 and (rev / "viewer.html").exists()  # in review: beside the OSM, its hash in the manifest
    man = json.loads((rev / "manifest.json").read_text())
    assert man["files"]["viewer.html"] == viewer._sha(rev / "viewer.html")
    (rev / "feedback-3d.yaml").write_text("gate: F3.1\n")
    package.approve(p.root, ["3.1"])
    top = p.layout.subphase("3.1")
    assert (top / "viewer.html").read_bytes() == (rev / "viewer.html").read_bytes() and not (top / "feedback-3d.yaml").exists()
    gate = package.read_state(p.layout)["gates"]["F3.1"]
    assert gate["hashes"]["viewer.html"] == man["files"]["viewer.html"] and gate["feedback_3d"].endswith("revisions/r2/feedback-3d.yaml")
    before = viewer._sha(rev / "viewer.html")
    assert main(["viewer", str(p.root), "--lang", "es"]) == 0
    assert viewer._sha(rev / "viewer.html") == before and '<html lang="es">' in (p.work / "viewer" / "viewer.html").read_text(encoding="utf-8")


def test_commands_and_an_old_project(tmp_path, capsys):
    """Format 0, no IFC, no records: from the delivery folder, and from the compile when there is no delivery."""
    root = tmp_path / "old"
    (root / "work" / "B").mkdir(parents=True)
    (root / "project.json").write_text(json.dumps({"name": "old", "levels": []}))
    assert main(["viewer", str(root)]) == 1 and "no delivered or compiled OSM" in capsys.readouterr().err
    osm = viewer_case.save(viewer_case.model(), root / "work" / "B" / "building.osm")
    assert main(["viewer", str(root)]) == 0
    out = capsys.readouterr().out
    assert "26 surfaces, 2 openings, 2 shades" in out and "mapping" in out and "previous" in out
    d = _data(root / "work" / "viewer" / "viewer.html")
    assert (d["revision"], d["folder"], d["project"]) == ("delivery", "method/feedback/", "old") and not d["check"]["verticals"]
    other = viewer_case.save(viewer_case.model(screens=(6.0,)), tmp_path / "before.osm")
    assert main(["viewer", str(root), "--osm", str(osm), "--previous", str(other), "--out", str(tmp_path / "x.html"), "--lang", "es"]) == 0
    assert _data(tmp_path / "x.html")["chg"]["rev"] == "before" and _data(tmp_path / "x.html")["chg"]["count"]["H"]["new"] == 1
    assert main(["viewer", str(root), "--osm", str(tmp_path / "none.osm")]) == 1
    # a model with no storey, type nor zone
    m = openstudio.model.Model()
    openstudio.model.Space.fromFloorPrint(viewer_case.points((0, 0, 0), (0, 5, 0), (5, 5, 0), (5, 0, 0)), 3.0, m)
    assert main(["viewer", str(root), "--osm", str(viewer_case.save(m, tmp_path / "bare.osm")), "--out", str(tmp_path / "b.html")]) == 0
    assert [s[0] for s in _data(tmp_path / "b.html")["stories"]] == ["-"]


def _compiled(tmp_path):
    root = tmp_path / "p"
    p = viewer_case.project(root)
    shutil.rmtree(_revs(p) / "r2")
    b = p.layout.compile_copy / "_work" / "B"
    m = viewer_case.model(window=(3.0, 5.6))
    viewer_case.save(m, b / "building.osm")
    shutil.copy2(root / "project.json", p.layout.compile_copy / "project.json")
    (b / "audit.json").write_text(json.dumps({"approved": True, "checks": [{"id": "G7", "name": "Small surfaces", "verdict": "PASS", "items": []}]}))
    (b / "levels.json").write_text("{}")
    return p, Project.load(p.layout.compile_copy)


def test_the_delivery_writes_it_and_the_pages_link_to_it(tmp_path):
    p, copy = _compiled(tmp_path)
    r23 = package.publish_compiled(p, copy.root)  # F2.3 goes first: the F3.1 revision does not exist yet
    rev = p.layout.next_revision("3.1")
    r = deliver.build(copy, rev)
    man = json.loads((rev / "manifest.json").read_text())
    assert rev.name == "r2" and man["files"]["viewer.html"] == viewer._sha(rev / "viewer.html") and r["viewer"]["seconds"] < 10
    d = _data(rev / "viewer.html")
    assert (d["gate"], d["revision"], d["folder"]) == ("F3.1", "r2", "F3-model/3.1-compile-deliver/revisions/r2/")
    assert d["chg"]["rev"] == "r1" and d["chg"]["count"]["O"]["mod"] == 1
    package.publish_delivery(p, rev, copy.root)
    assert json.loads((rev / "manifest.json").read_text())["files"]["viewer.html"] == man["files"]["viewer.html"]
    assert 'href="viewer.html"' in (rev / "review.html").read_text() and "viewer.html" in (p.layout.subphase("3.1") / "review.md").read_text()
    href, top = re.search(r'class="v3d" href="([^"]+)" data-top="([^"]+)"', (r23 / "review.html").read_text()).groups()
    assert (r23 / href).resolve() == (p.layout.subphase("2.3") / top).resolve() == (rev / "viewer.html").resolve()
    # a page of another gate has no button
    f = package.gate_page(p, "3.2", r23, [], [], [])
    assert "v3d" not in f.read_text().split("<script")[0].split("</style>")[1]


def test_from_31_points_the_f23_page_in_review_at_the_new_viewer(tmp_path):
    """run --from 3.1 delivers a new F3.1 revision without a new F2.3 one: the F2.3 page in review opens the new viewer
    (two link values rewritten, nothing else); an approved F2.3 is never touched. Also the Items column of the F3.1
    audit table shows the count."""
    p, copy = _compiled(tmp_path)
    lay = p.layout
    r23 = package.publish_compiled(p, copy.root)  # written for F3.1 r2, the delivery of the same compile
    b = copy.layout.work / "B"
    link = r'class="v3d" href="([^"]+)" data-top="([^"]+)"'

    def deliver_31():
        rev = lay.next_revision("3.1")
        deliver.build(copy, rev)
        package.publish_delivery(p, rev, copy.root)
        return rev

    deliver_31()
    (b / "audit.json").write_text(json.dumps({"approved": True, "checks": [
        {"id": "G7", "name": "Small surfaces", "verdict": "PASS", "items": ["a", "b"]}]}))
    old = (r23 / "review.html").read_text()
    rev = deliver_31()  # run --from 3.1
    mf = (r23 / "manifest.json").read_bytes()
    (r23 / "manifest.json").unlink()  # a revision never delivered (interrupted): left as it is
    assert package.relink_viewer(p, rev).endswith("not changed (not delivered: no manifest.json)")
    assert (r23 / "review.html").read_text() == old and not (r23 / "manifest.json").exists()
    (r23 / "manifest.json").write_bytes(mf)
    assert re.search(r"<td[^>]*>G7</td><td[^>]*>Small surfaces</td><td[^>]*>PASS</td><td[^>]*>2</td>",
                     (rev / "review.html").read_text())
    assert package.relink_viewer(p, rev) == (f"Phase 5 viewer button: {r23.relative_to(p.root).as_posix()}/review.html "
                                             f"opens {(rev / 'viewer.html').relative_to(p.root).as_posix()}")
    new = (r23 / "review.html").read_text()
    href, top = re.search(link, new).groups()
    assert rev.name == "r3" and (r23 / href).resolve() == (lay.subphase("2.3") / top).resolve() == (rev / "viewer.html").resolve()
    oh, ot = re.search(link, old).groups()
    assert new == old.replace(f'href="{oh}" data-top="{ot}"', f'href="{href}" data-top="{top}"') and new.count('class="v3d"') == 1
    man = json.loads((r23 / "manifest.json").read_text())
    assert man["files"]["review.html"] == viewer._sha(r23 / "review.html") and man["package"] == f"F2.3/{r23.name}"
    # approved: neither the revision nor the copy on top changes
    package.approve(p.root, ["2.3"])
    files = {f: f.read_bytes() for d in (r23, lay.subphase("2.3")) for f in d.glob("*") if f.is_file()}
    rev = deliver_31()
    assert package.relink_viewer(p, rev).endswith(f"not changed (approved {r23.name})")
    assert {f: f.read_bytes() for f in files} == files


def test_a_viewer_that_fails_does_not_stop_the_delivery(tmp_path, monkeypatch):
    _, copy = _compiled(tmp_path)
    monkeypatch.setattr(viewer, "write", lambda *a, **k: 1 / 0)
    r = deliver.build(copy, tmp_path / "out")
    assert "ZeroDivisionError" in r["viewer"]["error"] and (tmp_path / "out" / "demo.osm").exists()
    page = (tmp_path / "out" / "viewer.html").read_text()
    assert "could not be written" in page and "bim2osm viewer" in page
    assert "viewer.html" in json.loads((tmp_path / "out" / "manifest.json").read_text())["files"]
