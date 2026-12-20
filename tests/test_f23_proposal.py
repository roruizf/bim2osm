"""F2.3 proposal before the compile: shading candidates of the IFC inventory classified with a reason (kept
as rules by GUID, or discarded with the threshold), doors by type and material, unused glazing, site and basement;
questions only where a decision is open; answers into project.json; ``run --from 2.3`` stops before the compile with
open questions and compiles once after the answers; G10 lists a discarded candidate as "not a shade"."""

import json
import math

import numpy as np
import pytest
import yaml
from shapely.geometry import Polygon, box

from bim2osm import envelope_check as ec
from bim2osm import prepare

BUILDING = [(box(0, 0, 10, 8), 0.0, 3.0), (box(0, 0, 10, 8), 3.0, 6.0)]  # two storeys, 10 x 8 m, z 0-6
MAIN, SITE = "model.ifc", "site.ifc"
_n = iter(range(1000, 100000))


def _box(x0, y0, z0, x1, y1, z1, tilt_deg=0.0):
    """Vertices and triangles of a box; ``tilt_deg`` turns it about the x axis through its first corner (a sloping
    canopy)."""
    v = np.array([[x, y, z] for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)], float)
    if tilt_deg:
        a = math.radians(tilt_deg)
        y, z = v[:, 1] - y0, v[:, 2] - z0
        v[:, 1], v[:, 2] = y0 + y * math.cos(a) - z * math.sin(a), z0 + y * math.sin(a) + z * math.cos(a)
    f = [[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4], [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6],
         [1, 3, 5], [3, 7, 5]]
    return v.astype(np.float32), np.array(f, np.int32)


def el(cls, corners, name="", typ="", source=MAIN, parent=None, glass=False, materials=None, external=True, tilt=0.0):
    i = next(_n)
    pts, faces = _box(*corners, tilt_deg=tilt)
    pid, pname, pguid = parent if parent else (None, "", "")
    return {"id": i, "guid": f"G{i}", "cls": cls, "name": name or f"{cls}:{i}", "type": typ, "parent": pname,
            "parent_id": pid, "parent_guid": pguid, "storey": "L0", "external": external,
            "materials": materials if materials is not None else (["Glass clear"] if glass else ["Concrete"]),
            "glass": glass, "glass_from": "material 'Glass clear'" if glass else "", "source": source, "pts": pts,
            "faces": faces}


def screen(x0, x1, y, z0, z1, step=0.1, name="Curtain Wall:SCR-1:1", gap=None, source=MAIN):
    """A curtain wall made of slats 2 cm thick every ``step`` m (none in the ``gap`` (x0, x1) range: a bay)."""
    parent = (next(_n), name, f"CW{next(_n)}")
    out, x, typ = [], x0, name.split(":")[1]
    while x < x1:
        if gap is None or not gap[0] <= x <= gap[1]:
            out.append(el("IfcMember", (x, y, z0, x + 0.02, y + 0.05, z1), name="Rectangular Mullion:Slat 22 x 50",
                          typ=typ, parent=parent, source=source))
        x += step
    out.append(el("IfcMember", (x0, y, z1 - 0.05, x1, y + 0.05, z1), name="Rectangular Mullion:Rail", typ=typ,
                  parent=parent, source=source))
    return out


def verdicts(elements, prisms=BUILDING):
    return {u["name"]: u for u in prepare.classify(elements, prisms)}


# ----------------------------------------------------------------------------------------------- classification

def test_each_candidate_gets_a_kind_or_a_reason_with_its_threshold():
    els = [el("IfcSlab", (2, -2, 2.8, 6, 0.1, 3.0), name="Floor:CANOPY-1:1"),          # 2 m out of the south facade
           el("IfcSlab", (2, 8, 2.8, 6, 10, 3.0), name="Floor:CANOPY-2:1", tilt=12),  # sloping, north facade
           el("IfcStair", (-3, 2, 0, -1, 4, 3), name="Stair:ST-1:1"),
           el("IfcRailing", (2, -1.5, 3, 6, -1.45, 4.0), name="Railing:KAI-1:1"),     # 1.0 m high
           el("IfcWall", (10, 2, 0, 10.1, 6, 6), name="Basic Wall:CLAD-1:1"),         # cladding 10 cm out
           el("IfcWall", (4, 2, 0, 4.2, 6, 3), name="Basic Wall:INT-1:1"),            # an interior wall
           el("IfcCovering", (12, 2, 0, 12.6, 2.6, 0.9), name="Box:VENT-1:1"),         # 0.9 m high, out on the ground
           el("IfcCovering", (12, 5, 0, 12.4, 5.3, 2.5), name="Pipe:P-1:1"),           # small, tall
           el("IfcCovering", (3, 3, 6.0, 4, 4, 7.0), name="Box:ROOF-1:1"),             # on the roof
           el("IfcWall", (-4, -4, 0, 4, -3.8, 2.5), name="Basic Wall:MS-1:1"),         # a terrace wall
           el("IfcGeographicElement", (20, 20, 0, 24, 24, 9), name="RPC Tree - Deciduous:Maple:1", source=SITE),
           el("IfcGeographicElement", (-20, 20, 0, -16, 24, 12), name="RPC Tree:Kuusi spruce:2", source=SITE),
           el("IfcGeographicElement", (-20, -20, 0, -17, -17, 8), name="RPC Tree:Unknown:3", source=SITE),
           el("IfcWall", (-30, 0, 0, -29.8, 6, 1.0), name="Basic Wall:MS-2:1", source=SITE)]  # 1 m garden wall
    v = verdicts(els)
    assert v["Floor:CANOPY-1:1"]["kind"] == "horizontal" and "overhanging the facade by 2.0 m" in v["Floor:CANOPY-1:1"]["reason"]
    assert v["Floor:CANOPY-2:1"]["kind"] == "top" and "inclined canopy" in v["Floor:CANOPY-2:1"]["reason"]
    reasons = {k: u["reason"] for k, u in v.items() if u["verdict"] == "discarded"}
    assert reasons["Stair:ST-1:1"].startswith("a stair")
    assert "railing 1.00 m high (< 1.5 m)" in reasons["Railing:KAI-1:1"]
    assert reasons["Basic Wall:CLAD-1:1"].startswith("flush with the facade: reaches 0.10 m out (< 0.3 m)")
    assert reasons["Basic Wall:INT-1:1"].startswith("inside the building volume")
    assert reasons["Box:VENT-1:1"].startswith("top less than 1.2 m over the ground")
    assert reasons["Pipe:P-1:1"].startswith("too small to shade") and "2 m2" in reasons["Pipe:P-1:1"]
    assert reasons["Box:ROOF-1:1"].startswith("on the roof")
    assert reasons["Basic Wall:MS-2:1"].startswith("a site element lower than 1.5 m")
    assert v["Basic Wall:MS-1:1"]["kind"] == "screen" and v["Basic Wall:MS-1:1"]["screen_mode"] == "solid"
    assert (v["RPC Tree - Deciduous:Maple:1"]["kind"], v["RPC Tree - Deciduous:Maple:1"]["transmittance"]) == ("tree", 0.5)
    assert (v["RPC Tree:Kuusi spruce:2"]["kind"], v["RPC Tree:Kuusi spruce:2"]["transmittance"]) == ("tree", 0.2)
    assert v["RPC Tree:Unknown:3"]["verdict"] == "ask"  # deciduous or conifer: the IFC does not say


def test_slat_screens_pergolas_and_glazed_curtain_walls():
    slats = screen(1, 5, -1.5, 0, 2.5)                                                 # dense: one panel
    bay = screen(-6, -1, -2.5, 0, 2.5, name="Curtain Wall:SCR-2:1", gap=(-4.5, -2.5))  # with a 2 m wide bay
    glazed_parent = (next(_n), "Curtain Wall:LAS-1:1", "CWLAS")
    glazed = [el("IfcMember", (1 + i, 9.5, 3, 1.05 + i, 9.55, 6), parent=glazed_parent) for i in range(4)] + \
             [el("IfcPlate", (1, 9.5, 3, 4, 9.52, 6), parent=glazed_parent, glass=True)]
    pergola = [el("IfcBeam", (11, 1 + 0.3 * i, 2.6, 14, 1.05 + 0.3 * i, 2.8), name=f"PA-2:PA-2.50x200:{i}",
                  typ="PA-2.50x200") for i in range(6)]
    canopy = el("IfcSlab", (2, -3, 2.9, 7, 0.1, 3.0), name="Floor:KA-1:1")
    under = el("IfcBeam", (3, -2.0, 2.6, 6, -1.95, 2.8), name="PA-2:PA-2.50x200:under", typ="PA-2.50x200")
    v = verdicts(slats + bay + glazed + pergola + [canopy, under])
    assert v["Curtain Wall:SCR-1:1"]["kind"] == "screen" and v["Curtain Wall:SCR-1:1"]["screen_mode"] == "panel"
    assert v["Curtain Wall:SCR-2:1"]["screen_mode"] == "openings" and "open bays" in v["Curtain Wall:SCR-2:1"]["reason"]
    assert v["Curtain Wall:LAS-1:1"]["reason"].startswith("glazed curtain wall")
    group = next(u for u in v.values() if u.get("cluster"))
    assert group["kind"] == "horizontal" and group.get("panel") and len(group["els"]) == 6  # the pergola, one plate
    assert v["PA-2:PA-2.50x200:under"]["reason"] == "under Floor:KA-1:1: covered by it"


def test_a_retaining_wall_in_front_of_a_basement_window_shades_it():
    prisms = [(box(0, 0, 10, 8), -3.0, 0.0), *BUILDING]
    window = el("IfcWindow", (3, -0.15, -2.0, 5, 0.15, -0.8), glass=True)  # on the south outline below z 0
    wall = el("IfcWall", (1, -2.0, -3.0, 7, -1.8, -0.1), name="Basic Wall:PE-2:1")
    far = el("IfcWall", (1, -12.0, -3.0, 7, -11.8, -0.1), name="Basic Wall:PE-1:1")
    v = verdicts([window, wall, far], prisms)
    assert v["Basic Wall:PE-2:1"]["kind"] == "screen" and "below-grade opening" in v["Basic Wall:PE-2:1"]["reason"]
    assert v["Basic Wall:PE-1:1"]["reason"].startswith("at or below the ground")


# ----------------------------------------------------------------------------------------------- the proposal

def _project(tmp_path, **cfg):
    (tmp_path / "inputs" / "ifc").mkdir(parents=True, exist_ok=True)
    for f in (MAIN, SITE):
        (tmp_path / "inputs" / "ifc" / f).write_text(f"ISO-10303-21; {f}")
    cfg = {"layout": 1, "name": "p", **cfg}
    return type("P", (), {"cfg": cfg, "root": tmp_path, "work": tmp_path / "_work"})()


@pytest.fixture
def files(monkeypatch, tmp_path):
    monkeypatch.setattr(prepare, "_files", lambda project: {MAIN: tmp_path / "inputs/ifc" / MAIN,
                                                            SITE: tmp_path / "inputs/ifc" / SITE})


def _doors():
    return [el("IfcDoor", (2, -0.1, 0, 3, 0.1, 2.1), typ="UO-1", materials=["Steel", "Glass clear"], glass=True),
            el("IfcDoor", (5, -0.1, 0, 6, 0.1, 2.1), typ="UO-2", materials=["<Unnamed>"]),   # no material
            el("IfcDoor", (10 - 0.1, 3, 0, 10.1, 4, 2.1), typ="UO-3", materials=["Oak"]),
            el("IfcDoor", (4, 3, 0, 5, 3.1, 2.1), typ="O-1", materials=[])]                   # interior: not listed


def test_questions_only_where_a_decision_is_open(tmp_path, files):
    els = [el("IfcSlab", (2, -2, 2.8, 6, 0.1, 3.0), name="Floor:CANOPY-1:1"),
           el("IfcGeographicElement", (-20, -20, 0, -17, -17, 8), name="RPC Tree:Unknown:3", source=SITE),
           *_doors()]
    p = _project(tmp_path, ifc_openings={"method": "inventory"})
    prop = prepare.propose(p, "r1", els, BUILDING)
    assert [q["part"] for q in prop["questions"]] == ["shading", "site", "doors"]
    doors = {d["type"]: d for d in prop["doors"]}
    assert set(doors) == {"UO-1", "UO-2", "UO-3"} and doors["UO-1"]["proposed"] == "GlassDoor"
    assert doors["UO-3"]["proposed"] == "Door" and doors["UO-2"]["proposed"] is None
    rule = prop["info"][0]["changes"][0]["value"]["rules"][0]
    assert rule["ifc_guid"] == [els[0]["guid"]] and rule["kind"] == "horizontal"
    assert rule["why"].startswith("proposed from the IFC inventory: slab overhanging the facade by 2.0 m")
    tree_q = prop["questions"][0]
    assert tree_q["recommended"] == "A" and [o["key"] for o in tree_q["options"]] == ["A", "B", "C"]
    assert tree_q["options"][1]["changes"][0]["value"]["transmittance"] == 0.2
    assert tree_q["options"][1]["changes"][0]["value"]["ifc"] == "inputs/ifc/site.ifc"

    # decided in project.json: never asked again; the proposal is a comparison
    decided = _project(tmp_path, ifc_shading={"rules": [], "why": "approved"}, ifc_openings={
        "overrides": [{"ifc_guid": els[3]["guid"], "subsurface_type": "Door"}]})
    prop = prepare.propose(decided, "r2", els, BUILDING)
    assert prop["questions"] == [] and prop["status"] == "ready" and prop["shading"]["decided"]
    assert prepare.apply(decided.cfg, prop, {}) == []  # nothing changes in an approved project


def test_spanish_questions_keep_the_keys(tmp_path, files):
    els = [el("IfcGeographicElement", (-20, -20, 0, -17, -17, 8), name="RPC Tree:Unknown:3", source=SITE)]
    prop = prepare.propose(_project(tmp_path, ui_language="es", ifc_openings={}), "r1", els, BUILDING)
    q = prop["questions"][0]
    assert "caducifolio" in q["title"] and [o["key"] for o in q["options"]] == ["A", "B", "C"]
    assert q["options"][0]["changes"][0]["path"] == "ifc_shading.rules"


def test_answers_go_into_project_json_with_the_question_id(tmp_path, files):
    els = [el("IfcSlab", (2, -2, 2.8, 6, 0.1, 3.0), name="Floor:CANOPY-1:1"),
           el("IfcGeographicElement", (-20, -20, 0, -17, -17, 8), name="RPC Tree:Unknown:3", source=SITE), *_doors()]
    p = _project(tmp_path, ifc_openings={"method": "inventory"})
    prop = prepare.propose(p, "r3", els, BUILDING)
    cfg = json.loads(json.dumps(p.cfg))
    echo = prepare.apply(cfg, prop, {"Q-01": "B", "Q-03": "A"})  # Q-02 (site) not answered: the recommended one
    rules = cfg["ifc_shading"]["rules"]
    assert [r["kind"] for r in rules] == ["horizontal", "tree"] and rules[1]["transmittance"] == 0.2
    assert rules[0]["why"].startswith("proposed from the IFC inventory") and rules[1]["why"] == "modeller, phase 5 r3 Q-01; transmittance assumed: deciduous 0.5 / conifer 0.2, no source in the IFC"
    assert cfg["ifc_shading"]["site"] == "ifc" and "not answered" in cfg["ifc_shading"]["site_why"]
    door = els[3]  # UO-2, no material -> GlassDoor by the answer
    assert cfg["ifc_openings"]["overrides"] == [{"ifc_guid": door["guid"], "subsurface_type": "GlassDoor",
                                                 "why": "modeller, phase 5 r3 Q-03"}]
    assert any(x.startswith("Q-01 B") for x in echo) and any(x.startswith("info shading") for x in echo)
    assert prepare.apply(cfg, prop, {"Q-01": "B", "Q-03": "A"}) == [
        "Q-01 B (" + prop["questions"][0]["options"][1]["label"] + "): no change",
        "Q-02 A (" + prop["questions"][1]["options"][0]["label"] + "): no change",
        "Q-03 A (GlassDoor): no change"]  # applying twice changes nothing
    with pytest.raises(ValueError, match="no option 'Z'"):
        prepare.apply(cfg, prop, {"Q-01": "Z"})


def test_feedback_yaml_of_the_review_page_is_read(tmp_path):
    f = tmp_path / "feedback.yaml"
    f.write_text("gate: F2.3\nrevision: r1\napprove_rest: true\nitems:\n  - id: Q-01\n    action: answer\n    choice: B\n"
                 "  - id: Q-02\n    action: answer\n    choice: A  # recommended\n  - id: R-1\n    action: change\n")
    assert prepare.read_answers(f, "r1") == ({"Q-01": "B", "Q-02": "A"}, True)
    with pytest.raises(prepare.FeedbackError, match="not phase 5 r2"):
        prepare.read_answers(f, "r2")  # a feedback of another round
    f.write_text("gate: F3.1\nrevision: r1\nitems: []\n")
    with pytest.raises(prepare.FeedbackError, match="answers F3.1 r1"):
        prepare.read_answers(f, "r1")


# ----------------------------------------------------------------------------------------------- G10

def test_g10_lists_every_candidate_of_the_proposal():
    openstudio = pytest.importorskip("openstudio")
    from bim2osm import audit

    m = openstudio.model.Model()
    pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, 0), openstudio.Point3d(0, 8, 0),
                                    openstudio.Point3d(10, 8, 0), openstudio.Point3d(10, 0, 0)])
    openstudio.model.Space.fromFloorPrint(pts, 3.0, m).get()
    stair = el("IfcStair", (-3, 2, 0, -1, 4, 3), name="Stair:ST-1:1")
    canopy = el("IfcSlab", (2, -2, 2.8, 6, 0.1, 3.0), name="Floor:CANOPY-1:1")
    kerb = el("IfcWall", (-6, -6, 0, 6, -5.8, 0.4), name="Basic Wall:KERB-1:1")     # the old prefilter dropped it unseen
    tree = el("IfcGeographicElement", (20, 20, 0, 24, 24, 9), name="RPC Tree - Deciduous:Maple:1", source=SITE)
    cfg = {"ifc_shading": {"declined": [{"ifc_guid": [tree["guid"]], "why": "modeller, F2.3 r1 Q-01"}]}}
    by = {r["name"]: r for r in ec.candidates([stair, canopy, kerb, tree], m, cfg)}
    assert by["Stair:ST-1:1"]["status"] == "not a shade" and by["Stair:ST-1:1"]["why"].startswith("not a shade: a stair")
    assert by["Basic Wall:KERB-1:1"]["why"].startswith("not a shade: top less than 1.2 m")
    assert by["Floor:CANOPY-1:1"]["status"] == "missing"  # kept by the proposal, absent from the model
    assert by["RPC Tree - Deciduous:Maple:1"]["status"] == "declined by the modeller"
    g10 = audit.check_shading_coverage({"rows": {"shading": list(by.values())}})
    assert g10["verdict"] == "WARN" and g10["n_bad"] == 1 and len(g10["not_a_shade"]) == 2 and len(g10["declined"]) == 1
    assert audit.detail(g10) == "1 of 4 not covered; 2 not a shade (with the reason); 1 declined by the modeller"


# ----------------------------------------------------------------------------------------------- run --from 2.3

def _format1_at_f22(root, synthetic_ifc):
    """The synthetic IFC as a format 1 project with F0 to F2.2 approved (as tests/test_layout.py), compile step C5."""
    from fixtures.synthetic_ifc import project_cfg

    from bim2osm.board_server import Session
    from bim2osm.cli import main
    from bim2osm.extract import Project

    root.mkdir(parents=True)  # a format 1 project (new ones start in format 2)
    (root / "project.json").write_text(json.dumps({"name": "synthetic-ifc", "layout": 1}) + "\n")
    assert main(["ingest", str(root), str(synthetic_ifc)]) == 0
    cfg = project_cfg("inputs/ifc/model.ifc", (root / "inputs/ifc/SHA256SUMS").read_text().split()[0])
    cfg.update(compile_step="C1", activation={"free_floating": False}, layout=1, name="synthetic-ifc")
    cfg["programme"] = {"types": {"OFFICE": "Office", "MEETING": "Meeting", "OPEN OFFICE": "Office", "STAIRCASE": "Stair"},
                        "definitions": {"Office": "o", "Meeting": "m", "Stair": "s"},
                        "exclude_reasons": [{"match": ".", "reason": "area object"}]}
    cfg["space_types"] = {"from_programme": {"lift_max_m2": 8}}

    def save(**changes):
        c = json.loads((root / "project.json").read_text())
        c.update(changes)
        (root / "project.json").write_text(json.dumps(c, indent=2))

    save(**cfg)
    state = {"project": root.name, "layout": 1, "gates": {}}
    gate = {"date": "2026-01-01", "disposition": "approved", "revision": "r1", "hashes": {}}
    from bim2osm import package
    from bim2osm.layout import Layout

    package.write_state(Layout(root), {**state, "gates": {"F0": gate}})
    assert main(["run", str(root), "--from", "1.1"]) == 0
    save(levels=[{"name": "N00", "height": 3.0}, {"name": "N01", "height": 3.0}], heights={"N00": 3.0, "N01": 3.0})
    assert main(["approve", str(root), "1.1"]) == 0
    assert main(["run", str(root), "--from", "2.1"]) == 0
    s = Session(Project.load(root), stage="outline")
    for lv in s.levels:
        s.approve(lv, True)
    assert main(["board", str(root), "--stage", "outline", "--freeze-outlines"]) == 0
    assert main(["approve", str(root), "2.1"]) == 0
    assert main(["run", str(root), "--from", "2.2"]) == 0
    s = Session(Project.load(root), stage="rooms")
    for lv in s.levels:
        s.approve(lv, True)
    assert main(["board", str(root), "--integrate"]) == 0
    assert main(["approve", str(root), "2.2"]) == 0
    save(compile_step="C5")


def test_run_stops_before_the_compile_with_questions_and_compiles_once_after_the_answers(
        tmp_path, synthetic_ifc, monkeypatch, capsys):
    from bim2osm.cli import main
    from bim2osm.layout import Layout

    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # the inventory cache of this test only
    root = tmp_path / "synthetic"
    _format1_at_f22(root, synthetic_ifc)
    real = ec.inventory

    made = []

    def inventory(project, *a, **k):
        """The IFC's elements plus an exterior door without material 6 m along the wall from the IFC window and a tree the
        IFC does not name, 15 m away (model frame)."""
        els = real(project, *a, **k)
        if made:
            return els + made
        win = next(e for e in els if e["cls"] == "IfcWindow")
        lo, hi = win["pts"].min(axis=0), win["pts"].max(axis=0)
        along = 0 if hi[0] - lo[0] > hi[1] - lo[1] else 1
        shift = np.zeros(3)
        shift[along] = 6.0
        door = {**el("IfcDoor", (0, 0, 0, 1, 1, 1), typ="UO-9", materials=[]), "source": win["source"]}
        door["pts"] = (win["pts"] + shift - np.array([0, 0, lo[2]])).astype(np.float32)
        door["faces"] = win["faces"]
        tree = el("IfcGeographicElement", (lo[0] - 19, lo[1] - 19, 0, lo[0] - 15, lo[1] - 15, 9), name="RPC Tree:T-1:1")
        made.extend([door, {**tree, "source": win["source"]}])
        return els + made
    monkeypatch.setattr(ec, "inventory", inventory)
    lay = Layout(root)
    capsys.readouterr()

    assert main(["run", str(root), "--from", "2.3"]) == 0
    out = capsys.readouterr().out
    r1 = lay.revisions("2.3") / "r1"
    assert "== bim2osm schema" not in out and "question(s) before the compile" in out
    assert (r1 / "review.html").exists() and (r1 / "proposal.md").exists()
    assert not lay.revisions("3.1").exists() or not list(lay.revisions("3.1").iterdir())
    prop = json.loads((r1 / "proposal.json").read_text())
    assert [q["part"] for q in prop["questions"]] == ["shading", "doors"]
    page = (r1 / "review.html").read_text()
    assert "Q-01" in page and "Q-02" in page and "(recommended)" in page
    assert "feedback.yaml" in (lay.subphase("2.3") / "review.md").read_text()

    # the same questions again: no new revision
    assert main(["run", str(root), "--from", "2.3"]) == 0
    assert not (lay.revisions("2.3") / "r2").exists()

    (r1 / "feedback.yaml").write_text(yaml.safe_dump({"gate": "F2.3", "revision": "r1", "items": [
        {"id": "Q-01", "action": "answer", "choice": "B"}, {"id": "Q-02", "action": "answer", "choice": "A"}]}))
    capsys.readouterr()
    assert main(["run", str(root), "--from", "2.3"]) == 0
    out = capsys.readouterr().out
    assert out.count("== bim2osm schema") == 1 and "applied from" in out and "Q-02 A (GlassDoor)" in out
    cfg = json.loads((root / "project.json").read_text())
    tree = next(r for r in cfg["ifc_shading"]["rules"] if r["kind"] == "tree")
    assert tree["transmittance"] == 0.2 and tree["why"].startswith("modeller, phase 5 r1 Q-01; transmittance assumed")
    assert cfg["ifc_openings"]["overrides"][0]["subsurface_type"] == "GlassDoor"
    assert json.loads((root / "_work/compile/project.json").read_text())["ifc_shading"] == cfg["ifc_shading"]
    r2 = lay.revisions("2.3") / "r2"
    assert json.loads((r2 / "proposal.json").read_text())["status"] == "ready"
    assert (lay.revisions("3.1") / "r1" / "synthetic-ifc.osm").exists()
    assert "GlassDoor" in (r2 / "openings-source.csv").read_text()

    # decided now: the next run compiles at once
    capsys.readouterr()
    assert main(["run", str(root), "--from", "2.3"]) == 0
    out = capsys.readouterr().out
    assert out.count("== bim2osm schema") == 1 and "no open question" in out


@pytest.mark.parametrize("lang, kpi", [(None, "questions before the compile"), ("es", "preguntas antes de compilar")])
def test_the_questions_page_in_the_project_language(tmp_path, files, lang, kpi):
    from bim2osm import package
    from bim2osm.extract import Project

    root = _project(tmp_path).root  # with its two IFC files
    cfg = {"name": "p", "layout": 1, "ifc_openings": {}, **({"ui_language": lang} if lang else {})}
    (root / "project.json").write_text(json.dumps(cfg))
    els = [*_doors(), el("IfcGeographicElement", (-20, -20, 0, -17, -17, 8), name="RPC Tree:Unknown:3", source=SITE)]
    project = Project.load(root)
    prop = prepare.propose(project, "r1", els, BUILDING)
    rev = project.layout.next_revision("2.3")
    prepare.write(prop, rev)
    package.publish_questions(project, rev, prop)
    page = (rev / "review.html").read_text(encoding="utf-8")
    assert f'lang="{lang or "en"}"' in page and kpi in page and 'data-k="qa:Q-02"' in page
    assert '"Q-01"' in page and "Q-01" in (project.layout.subphase("2.3") / "review.md").read_text()


def test_inside_means_inside_the_volume_and_rules_go_by_type():
    plate = (box(10, 0, 16, 8), 0.0, 3.4)  # a lower plate (a car park, 3.4 m) beside the 6 m building
    prisms = [*BUILDING, plate]
    over = screen(11, 15, 7.9, 0.8, 4.4, name="Curtain Wall:JSV-2:1")    # on the plate's edge, 1 m above its roof
    inner = screen(11, 15, 4.0, 0.5, 3.0, name="Curtain Wall:JSV-2:2")   # within the plate
    walls = [el("IfcWall", (-4, -4, 0, 4, -3.8, 2.5), name="Basic Wall:MS-1:1", typ="MS-1"),
             el("IfcWall", (-6, -6, 0, -5.7, 0, 0.6), name="Basic Wall:MS-1:2", typ="MS-1"),          # 0.6 m: low
             el("IfcWall", (-8, -6, -3, -7.7, 0, -0.5), name="Basic Wall:MS-1:3", typ="MS-1")]        # below ground
    v = verdicts(over + inner + walls, prisms)
    assert v["Curtain Wall:JSV-2:1"]["verdict"] == "shade"  # the part above the lower roof is outside
    assert v["Curtain Wall:JSV-2:2"]["reason"].startswith("inside the building volume")
    assert v["Basic Wall:MS-1:2"]["reason"].startswith("top less than 1.2 m")  # the type never undoes a discard
    assert v["Basic Wall:MS-1:3"]["reason"].startswith("at or below the ground")
    dense = screen(1, 5, -1.5, 0, 2.5, name="Curtain Wall:SCR-9:1")
    bay = screen(-6, -1, -2.5, 0, 2.5, name="Curtain Wall:SCR-9:2", gap=(-4.5, -2.5))
    v = verdicts(dense + bay)  # one type, one rule: the second takes the kind and options of the first
    assert v["Curtain Wall:SCR-9:2"]["screen_mode"] == "panel" and "rules by type" in v["Curtain Wall:SCR-9:2"]["reason"]


def test_a_slab_partly_over_the_building_shades_with_its_overhang():
    slab = el("IfcSlab", (2, -2, 2.8, 7, 3, 3.0), name="Floor:BAL-1:1")  # 40 % of its plan 2 m out of the south facade
    u = verdicts([slab])["Floor:BAL-1:1"]
    assert u["kind"] == "horizontal" and "overhanging the facade by 2.0 m" in u["reason"]


def test_leave_it_out_is_recorded_and_never_asked_again(tmp_path, files):
    els = [el("IfcSlab", (2, -2, 2.8, 6, 0.1, 3.0)),
           el("IfcGeographicElement", (-20, -20, 0, -17, -17, 8), name="RPC Tree:Unknown:3", source=SITE)]
    p = _project(tmp_path, ifc_openings={})
    prop = prepare.propose(p, "r1", els, BUILDING)
    cfg = json.loads(json.dumps(p.cfg))
    prepare.apply(cfg, prop, {"Q-01": "C", "Q-02": "A"})
    assert cfg["ifc_shading"]["declined"] == [{"ifc_guid": [els[1]["guid"]], "why": "modeller, phase 5 r1 Q-01"}]
    assert prepare.declined(cfg) == {els[1]["guid"]}
    cfg.pop("ifc_shading")["declined"]  # even without the rest of ifc_shading the answer stays a decision
    cfg["ifc_shading"] = {"declined": [{"ifc_guid": [els[1]["guid"]], "why": "x"}]}
    assert not prepare.propose(_project(tmp_path, **cfg), "r2", els, BUILDING)["questions"]


def test_an_unanswered_question_stops_without_approve_rest_and_nothing_is_written(tmp_path, files):
    els = [el("IfcSlab", (2, -2, 2.8, 6, 0.1, 3.0)),
           el("IfcGeographicElement", (-20, -20, 0, -17, -17, 8), name="RPC Tree:Unknown:3", source=SITE)]
    p = _project(tmp_path, ifc_openings={})
    prop = prepare.propose(p, "r1", els, BUILDING)
    paths = []
    for name in ("copy", "root"):
        (tmp_path / name).mkdir()
        paths.append(tmp_path / name / "project.json")
        paths[-1].write_text(json.dumps(p.cfg))
    before = [x.read_bytes() for x in paths]
    with pytest.raises(prepare.FeedbackError, match="unanswered .*Q-02"):
        prepare._apply_both(paths, prop, {"Q-01": "B"}, approve_rest=False)
    with pytest.raises(prepare.FeedbackError, match="no option 'Z'"):
        prepare._apply_both(paths, prop, {"Q-01": "Z", "Q-02": "A"})
    assert [x.read_bytes() for x in paths] == before and not list(tmp_path.glob("*/.project.json.tmp"))
    prepare._apply_both(paths, prop, {"Q-01": "B"}, approve_rest=True)
    assert all(json.loads(x.read_text())["ifc_shading"]["site"] == "ifc" for x in paths)


def test_a_tree_transmittance_without_an_ifc_value_is_an_assumption(tmp_path, files):
    els = [el("IfcSlab", (2, -2, 2.8, 6, 0.1, 3.0)),
           el("IfcGeographicElement", (20, 20, 0, 24, 24, 9), name="RPC Tree - Deciduous:Maple:1", source=SITE)]
    prop = prepare.propose(_project(tmp_path, ifc_openings={}), "r1", els, BUILDING)
    tree = next(r for r in prop["info"][0]["changes"][0]["value"]["rules"] if r["kind"] == "tree")
    assert "transmittance assumed: deciduous 0.5 / conifer 0.2, no source in the IFC" in tree["why"]


def test_a_wall_rising_less_than_1_2_m_above_a_lower_roof_is_a_parapet():
    plate = (box(10, 0, 16, 8), 0.0, 3.4)
    walls = [el("IfcWall", (11, 7.6, 0, 15, 7.9, 4.4), name="Basic Wall:US-3:1", typ="US-3"),   # 1.0 m above the plate
             el("IfcWall", (11, 0.1, 0, 15, 0.4, 5.0), name="Basic Wall:US-2:1", typ="US-2")]   # 1.6 m above it
    v = verdicts(walls, [*BUILDING, plate])
    assert v["Basic Wall:US-3:1"]["reason"] == "a parapet: rises 1.00 m above a lower roof of the building (< 1.2 m)"
    assert v["Basic Wall:US-2:1"]["verdict"] == "shade" and "rising 1.6 m" in v["Basic Wall:US-2:1"]["reason"]


def _site_ifc(path):
    """A second IFC (a site model, same world coordinates as the synthetic building): one garden wall 1.0 m high, 6 m
    south of the building."""
    from fixtures.synthetic_ifc import _frame
    from ifcopenshell import api

    f = api.run("project.create_file", version="IFC4")
    project = api.run("root.create_entity", f, ifc_class="IfcProject", name="Site")
    api.run("unit.assign_unit", f)
    model = api.run("context.add_context", f, context_type="Model")
    body = api.run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW",
                   parent=model)
    site = api.run("root.create_entity", f, ifc_class="IfcSite", name="Site")
    api.run("aggregate.assign_object", f, relating_object=project, products=[site])
    wall = api.run("root.create_entity", f, ifc_class="IfcWall", name="Basic Wall:MS-9:1")
    rep = api.run("geometry.add_wall_representation", f, context=body, length=8.0, height=1.0, thickness=0.3)
    api.run("geometry.assign_representation", f, product=wall, representation=rep)
    api.run("geometry.edit_object_placement", f, product=wall, matrix=_frame(4.0, -6.0, 0.0))
    api.run("spatial.assign_container", f, relating_structure=site, products=[wall])
    f.write(str(path))


def test_decided_project_compiles_as_schema_alone_and_g10_sees_the_site_ifc(tmp_path, synthetic_ifc, monkeypatch):
    """A project whose decisions are in project.json: run --from 2.3 asks nothing, leaves project.json byte-identical
    and gives the building.osm of schema alone; its audit G10 lists the low wall of a second IFC (not referenced by any
    rule) as not a shade, with the proposal's reason."""
    import shutil

    from bim2osm.cli import main

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "synthetic"
    _format1_at_f22(root, synthetic_ifc)
    _site_ifc(root / "inputs" / "ifc" / "site.ifc")
    cfg = json.loads((root / "project.json").read_text())
    cfg["ifc_shading"] = {"rules": [], "site": "ifc", "why": "modeller"}
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    before = (root / "project.json").read_bytes()
    assert main(["run", str(root), "--from", "2.3"]) == 0
    assert (root / "project.json").read_bytes() == before
    work = root / "_work" / "compile"
    audit = json.loads((work / "_work" / "B" / "audit.json").read_text())
    g10 = next(c for c in audit["checks"] if c["id"] == "G10")
    wall = next(r for r in g10["not_a_shade"] if r["name"] == "Basic Wall:MS-9:1")
    assert wall["why"].startswith("not a shade: a site element lower than 1.5 m")
    again = tmp_path / "again" / "compile"  # schema alone on the same copy (same folder name: same building name)
    shutil.copytree(work, again)
    (again / "_work" / "B" / "building.osm").unlink()
    assert main(["schema", str(again)]) == 0
    assert (again / "_work" / "B" / "building.osm").read_bytes() == (work / "_work" / "B" / "building.osm").read_bytes()


def test_rules_by_type_vote_the_kind_first_within_one_ifc_class():
    """One type name on two classes (a wall and a slab): the wall never takes the slab's kind; within a class the kind
    of most units wins, then the options of most units of that kind."""
    slabs = [el("IfcSlab", (2 + 2 * i, -2, 2.8, 3.5 + 2 * i, 0.1, 3.0), name=f"Floor:X-1:{i}", typ="X-1") for i in range(2)]
    wall = el("IfcWall", (-4, -4, 0, 4, -3.8, 2.5), name="Basic Wall:X-1:9", typ="X-1")
    tilted = [el("IfcSlab", (2 + 2 * i, 8, 2.8, 3.5 + 2 * i, 10, 3.0), name=f"Floor:X-1:t{i}", typ="X-1", tilt=12)
              for i in range(3)]
    v = verdicts(slabs + [wall] + tilted)
    assert v["Basic Wall:X-1:9"]["kind"] == "screen"  # its own class
    assert {v[k]["kind"] for k in v if k.startswith("Floor:X-1")} == {"top"}  # 3 top against 2 horizontal
    assert "rules by type" in v["Floor:X-1:0"]["reason"]


def test_ifc_files_are_found_whatever_the_case_of_their_extension(tmp_path):
    from bim2osm import ifc_openings

    (tmp_path / "inputs" / "ifc").mkdir(parents=True)
    for name in ("model.ifc", "SITE.IFC", "notes.txt"):
        (tmp_path / "inputs" / "ifc" / name).write_text("x")
    p = type("P", (), {"cfg": {"layout": 1, "ifc_openings": {}}, "root": tmp_path})()
    orig = ifc_openings.registration
    try:
        ifc_openings.registration = lambda project, cfg: (None, None, 0.0, tmp_path / "inputs/ifc/model.ifc", "")
        assert [x.name for x in ec.sources(p, all_ifc=True)] == ["model.ifc", "SITE.IFC"]
        assert [x.name for x in ec.sources(p)] == ["model.ifc"]
    finally:
        ifc_openings.registration = orig


def test_g10_keeps_a_retaining_wall_in_front_of_a_sunken_window():
    """The compiler keeps the below-grade part of a shade in front of a sunken opening: G10 measures it (missing here,
    no shade in the model), never 'removed by the compiler'."""
    openstudio = pytest.importorskip("openstudio")

    m = openstudio.model.Model()
    pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, -3), openstudio.Point3d(0, 8, -3),
                                    openstudio.Point3d(10, 8, -3), openstudio.Point3d(10, 0, -3)])
    space = openstudio.model.Space.fromFloorPrint(pts, 3.0, m).get()
    openstudio.model.Space.fromFloorPrint(openstudio.Point3dVector([openstudio.Point3d(p.x(), p.y(), 0) for p in pts]),
                                          3.0, m)
    south = next(s for s in space.surfaces() if s.surfaceType() == "Wall" and abs(s.outwardNormal().y() + 1) < 1e-6)
    south.setOutsideBoundaryCondition("Outdoors")
    win = openstudio.model.SubSurface(openstudio.Point3dVector([openstudio.Point3d(x, 0, z) for x, z in
                                                                ((3, -0.8), (3, -2.0), (5, -2.0), (5, -0.8))]), m)
    if win.outwardNormal().y() > 0:
        win.setVertices(openstudio.reverse(win.vertices()))
    win.setSurface(south)
    window = el("IfcWindow", (3, -0.15, -2.0, 5, 0.15, -0.8), glass=True)
    wall = el("IfcWall", (1, -1.6, -3.0, 7, -1.4, -0.2), name="Basic Wall:PE-2:1")
    row = next(r for r in ec.candidates([window, wall], m) if r["name"] == "Basic Wall:PE-2:1")
    assert row["status"] == "missing" and "retaining wall" in row["why"]


def test_shading_devices_of_the_ifc_are_candidates_and_g10_sees_them():
    """IfcShadingDevice (an entry canopy, a brise-soleil over a window) is a shading candidate like a slab or a member:
    kept as a horizontal shade by the proposal and measured by G10 (it was never read before, so G10 passed blind)."""
    openstudio = pytest.importorskip("openstudio")

    canopy = el("IfcShadingDevice", (2, -2.8, 3.0, 8, 0.0, 3.3), name="Entry canopy")     # 2.8 m out, 6 m wide
    blade = el("IfcShadingDevice", (2, 8.0, 2.3, 5.2, 8.78, 2.5), name="Brise-soleil 1")  # north, 0.78 m deep, 3.2 m
    v = verdicts([canopy, blade])
    assert v["Entry canopy"]["kind"] == "horizontal" and "overhanging the facade by 2.8 m" in v["Entry canopy"]["reason"]
    assert v["Brise-soleil 1"]["kind"] == "horizontal"
    fin = el("IfcShadingDevice", (10.0, 3.0, 0.5, 10.8, 3.2, 3.0), name="East fin")        # vertical, 0.8 m out
    f = verdicts([fin])["East fin"]
    assert (f["verdict"], f["kind"], f["screen_mode"]) == ("shade", "screen", "solid") and "vertical shading" in f["reason"]
    m = openstudio.model.Model()
    pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, 0), openstudio.Point3d(0, 8, 0),
                                    openstudio.Point3d(10, 8, 0), openstudio.Point3d(10, 0, 0)])
    openstudio.model.Space.fromFloorPrint(pts, 3.0, m).get()
    by = {r["name"]: r for r in ec.candidates([canopy, blade], m, {})}
    assert by["Entry canopy"]["status"] == "missing" and by["Brise-soleil 1"]["status"] == "missing"


def test_an_inventory_cache_read_with_other_classes_is_read_again(tmp_path, monkeypatch):
    import pickle

    from bim2osm import ifc_openings

    ifc = tmp_path / "model.ifc"
    ifc.write_text("ISO-10303-21;")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(ifc_openings, "registration", lambda project, cfg: (np.eye(2), np.zeros(2), 0.0, None, None))
    monkeypatch.setattr(ec, "sources", lambda project, all_ifc=False: [ifc])
    reads = []
    monkeypatch.setattr(ec, "read", lambda srcs, *a, **k: reads.append(1) or [el("IfcShadingDevice", (0, 0, 0, 1, 1, 1))])
    project = type("P", (), {"cfg": {}})()
    assert ec.inventory(project)[0]["cls"] == "IfcShadingDevice" and len(reads) == 1
    assert ec.inventory(project) and len(reads) == 1  # same classes: from the cache
    cache = next((tmp_path / ".cache" / "bim2osm" / "ifc-inventory").glob("*.pkl"))
    data = pickle.loads(cache.read_bytes())
    data["classes"] = [c for c in data["classes"] if c != "IfcShadingDevice"]  # a cache written before the class
    cache.write_bytes(pickle.dumps(data))
    assert ec.inventory(project) and len(reads) == 2


def test_an_ifc2x3_file_without_the_ifc4_shading_device_class_is_read():
    import ifcopenshell

    f = ifcopenshell.file(schema="IFC2X3")
    assert not ec._in_schema(f, "IfcShadingDevice") and ec._in_schema(f, "IfcWall")
    assert ec._in_schema(ifcopenshell.file(schema="IFC4"), "IfcShadingDevice")


def test_a_horizontal_shade_is_the_plan_of_the_volume_by_height_layers():
    """A shading element is a volume in the IFC and a surface in the OSM. A blade 3.2 x 0.7 m on two brackets that rise
    4 cm above it gives one plate of the whole blade at the brackets' top (not only the bracket tops); a canopy plate
    with an upstand 0.5 m higher keeps the plate at its own height; a plain slab gives its top face; a steep plate
    (80 degrees) still gives its plan projection."""
    from bim2osm.ifc_openings import horizontal_layers

    blade = _box(0.0, 0.0, 7.43, 3.2, 0.7, 7.50)
    brackets = [_box(x, 0.0, 7.32, x + 0.09, 0.78, 7.54) for x in (0.4, 2.7)]
    (z, part), = horizontal_layers([blade, *brackets])
    assert z == pytest.approx(7.54) and part.area == pytest.approx(3.2 * 0.7 + 2 * 0.09 * 0.08, abs=1e-3)
    plate, upstand = _box(0, 0, 3.0, 4, 2, 3.2), _box(0, 1.8, 3.0, 4, 2, 3.7)
    layers = horizontal_layers([plate, upstand])
    assert [round(z, 2) for z, _ in layers] == [3.7, 3.2]
    assert layers[0][1].area == pytest.approx(0.8, abs=1e-3) and layers[1][1].area == pytest.approx(7.2, abs=1e-3)
    (z, part), = horizontal_layers([_box(0, 0, 2.8, 4, 2, 3.0)])
    assert (round(z, 2), round(part.area, 3)) == (3.0, 8.0)
    steep = horizontal_layers([_box(0, 0, 0, 2, 0.2, 3, tilt_deg=80)])
    assert len(steep) == 1 and steep[0][1].area > 0.4


def test_horizontal_rings_are_convex_without_collinear_or_duplicate_vertices():
    """EnergyPlus reads a collinear vertex as non-convex (severe for a casting surface): the blade with its two brackets
    gives convex rings with no vertex on a straight edge and none closer than 2 cm to another."""
    from bim2osm.ifc_openings import horizontal_rings

    blade = _box(0.0, 0.0, 7.43, 3.2, 0.7, 7.50)
    brackets = [_box(x, 0.0, 7.32, x + 0.09, 0.78, 7.54) for x in (0.4, 2.7)]
    rings = horizontal_rings([blade, *brackets])
    assert sum(Polygon([p[:2] for p in r]).area for r in rings) == pytest.approx(3.2 * 0.7 + 2 * 0.09 * 0.08, abs=1e-3)
    for r in rings:
        n, turns = len(r), []
        for i in range(n):
            a, b, c = (np.array(r[(i + k) % n][:2]) for k in (-1, 0, 1))
            assert np.linalg.norm(b - a) >= 0.02
            u, w = b - a, c - b
            turns.append(u[0] * w[1] - u[1] * w[0])
        assert all(t > 1e-6 for t in turns) or all(t < -1e-6 for t in turns)  # strictly convex: never straight, one sense


# ----------------------------------------------------------------------------------------------- proposed blocks

def _canopy(x0):
    return el("IfcSlab", (x0, -2, 2.8, x0 + 3, 0.1, 3.0), name=f"Floor:CANOPY-{x0}:1", typ=f"CANOPY-{x0}")  # a rule each


def test_a_proposed_block_is_written_again_until_f23_is_approved(tmp_path, files):
    one = [_canopy(1)]
    p = _project(tmp_path)
    prop = prepare.propose(p, "r1", one, BUILDING)
    assert prop["status"] == "ready"
    cfg = json.loads(json.dumps(p.cfg))
    prepare.apply(cfg, prop, {})
    assert cfg["ifc_shading"]["proposed"] == "r1" and cfg["ifc_openings"]["proposed"] == "r1"
    # the code (here: what it finds in the IFC) changes before F2.3 is approved: the proposed block follows it
    two = one + [_canopy(6)]
    prop = prepare.propose(_project(tmp_path, **cfg), "r2", two, BUILDING)
    assert not prop["shading"]["decided"] and prop["questions"] == []
    assert prepare.apply(cfg, prop, {}) == ["info shading: ifc_shading regenerated (proposed r1 -> r2)"]
    assert cfg["ifc_shading"]["proposed"] == "r2" and len(cfg["ifc_shading"]["rules"]) == 2
    assert "(phase 5 r2)" in cfg["ifc_shading"]["why"]
    assert cfg["ifc_openings"]["proposed"] == "r1"  # the same content: not rewritten for the marker alone
    before = json.dumps(cfg)
    prop = prepare.propose(_project(tmp_path, **cfg), "r3", two, BUILDING)
    assert prepare.apply(cfg, prop, {}) == [] and json.dumps(cfg) == before  # silent, unchanged


def test_the_answers_stay_in_a_proposed_block_written_again(tmp_path, files):
    tree = el("IfcGeographicElement", (-20, -20, 0, -17, -17, 8), name="RPC Tree:Unknown:3", source=SITE)
    glazing = el("IfcWindow", (20, 0, 0, 23, 0.1, 2), glass=True)  # exterior glazing on no exterior surface
    p = _project(tmp_path)
    prop = prepare.propose(p, "r1", [_canopy(1), tree, glazing], BUILDING)
    assert [q["part"] for q in prop["questions"]] == ["shading", "site", "unused"]
    cfg = json.loads(json.dumps(p.cfg))
    prepare.apply(cfg, prop, {"Q-01": "B", "Q-02": "A", "Q-03": "A"})
    mine = {k: cfg["ifc_shading"][k] for k in ("site", "site_why")}
    excluded = cfg["ifc_openings"]["exclude_guid"]
    assert excluded[0]["why"] == "modeller, phase 5 r1 Q-03"
    prop = prepare.propose(_project(tmp_path, **cfg), "r2", [_canopy(1), _canopy(6), tree, glazing], BUILDING)
    assert prop["questions"] == []  # answered once: not asked again
    assert prepare.apply(cfg, prop, {}) == ["info shading: ifc_shading regenerated (proposed r1 -> r2)"]
    rules = cfg["ifc_shading"]["rules"]
    assert [r["kind"] for r in rules] == ["horizontal", "horizontal", "tree"]
    assert rules[2]["why"].startswith("modeller, phase 5 r1 Q-01") and rules[2]["ifc_guid"] == [tree["guid"]]
    assert {k: cfg["ifc_shading"][k] for k in mine} == mine and cfg["ifc_openings"]["exclude_guid"] == excluded

    # a rule of the modeller wins over a proposed rule for the same GUIDs; declined and other answers are kept
    old = {"rules": [{"ifc_guid": ["A"], "kind": "screen", "why": "modeller, F2.3 r1 Q-01"},
                     {"ifc_guid": ["B"], "kind": "top", "why": "proposed from the IFC inventory: x"}],
           "declined": [{"ifc_guid": ["C"], "why": "modeller, F2.3 r1 Q-02"}], "proposed": "r1"}
    new = {"rules": [{"ifc_guid": ["A", "D"], "kind": "horizontal", "why": "proposed from the IFC inventory: y"}],
           "proposed": "r2"}
    assert prepare.merge(old, new) == {
        "rules": [{"ifc_guid": ["D"], "kind": "horizontal", "why": "proposed from the IFC inventory: y"}, old["rules"][0]],
        "declined": old["declined"], "proposed": "r2"}


@pytest.mark.parametrize("disposition, kept", [("approved", True), ("approved-with-corrections", True),
                                               ("rework-required", False)])
def test_once_f23_is_approved_a_proposed_block_is_not_rewritten(tmp_path, files, disposition, kept):
    p = _project(tmp_path)
    cfg = json.loads(json.dumps(p.cfg))
    prepare.apply(cfg, prepare.propose(p, "r1", [_canopy(1)], BUILDING), {})
    (tmp_path / "project.json").write_text(json.dumps(cfg))
    (tmp_path / "log").mkdir()
    (tmp_path / "log" / "state.yaml").write_text(yaml.safe_dump({"gates": {"F2.3": {"disposition": disposition}}}))
    ok = prepare.approved(tmp_path)
    assert ok is kept
    before = json.dumps(cfg)
    prop = prepare.propose(_project(tmp_path, **cfg), "r2", [_canopy(1), _canopy(6)], BUILDING, approved=ok)
    echo = prepare.apply(cfg, prop, {}, approved=ok)
    assert (echo == [] and json.dumps(cfg) == before) if kept else cfg["ifc_shading"]["proposed"] == "r2"


def test_a_block_without_the_proposed_marker_is_the_modellers(tmp_path, files):
    p = _project(tmp_path)
    cfg = json.loads(json.dumps(p.cfg))
    prepare.apply(cfg, prepare.propose(p, "r1", [_canopy(1)], BUILDING), {})
    for key in ("ifc_shading", "ifc_openings"):
        cfg[key].pop("proposed")  # removed by hand: the modeller takes the block over (as every older project)
    before = json.dumps(cfg)
    prop = prepare.propose(_project(tmp_path, **cfg), "r2", [_canopy(1), _canopy(6)], BUILDING)
    assert prop["shading"]["decided"] and prop["info"] == []
    assert prepare.apply(cfg, prop, {}) == [] and json.dumps(cfg) == before


def test_a_hand_written_block_of_any_shape_is_only_compared(tmp_path, files):
    """A block without the marker is read as before: entries without ifc_guid or not dicts do not break the proposal."""
    cfg = {"ifc_shading": {"rules": ["note"], "declined": [{"why": "by hand"}]}}
    prop = prepare.propose(_project(tmp_path, **cfg), "r1", [_canopy(1)], BUILDING)
    assert prop["shading"]["decided"] and not [q for q in prop["questions"] if q["part"] == "shading"]


def test_a_declined_element_is_never_proposed_again_as_a_rule(tmp_path, files):
    """Second validation (s03), finding 2: a shade the proposal keeps by itself (no question) and the modeller leaves out
    (``ifc_shading.declined``) stays out of the regenerated rules; before, only the question was skipped and the element
    was compiled (a curved beam gave 15 severe errors). An element of a rule with several GUIDs leaves only that rule."""
    a, b = _canopy(1), _canopy(6)
    p = _project(tmp_path)
    cfg = json.loads(json.dumps(p.cfg))
    prepare.apply(cfg, prepare.propose(p, "r1", [a, b], BUILDING), {})
    assert len(cfg["ifc_shading"]["rules"]) == 2
    cfg["ifc_shading"]["declined"] = [{"ifc_guid": [a["guid"]], "why": "modeller"}]
    prop = prepare.propose(_project(tmp_path, **cfg), "r2", [a, b], BUILDING)
    prepare.apply(cfg, prop, {})
    guids = [g for r in cfg["ifc_shading"]["rules"] for g in r["ifc_guid"]]
    assert guids == [b["guid"]] and cfg["ifc_shading"]["declined"][0]["ifc_guid"] == [a["guid"]]


# ----------------------------------------------------------------------------------------------- families (step 6.3)

def _proxy(x, name, typ="", h=8.0):
    """A tall proxy 3 x 3 m standing 10+ m south of the building: asked "a shade?"."""
    return el("IfcBuildingElementProxy", (x, -16, 0, x + 3, -13, h), name=name, typ=typ)


def _family_project(tmp_path):
    oaks = [_proxy(0, "M_RPC Tree - Deciduous:Scarlet Oak - 12.5 Meters:1", h=12.5),
            _proxy(4, "M_RPC Tree - Deciduous:Scarlet Oak - 12.5 Meters:2", h=12.5),
            _proxy(8, "M_RPC Tree - Deciduous:Red Maple - 9 Meters:3", h=9.0)]
    other = _proxy(12, "M_Billboard:Large:4")
    single = _proxy(-6, "Kiosk 5", typ="")
    return oaks, other, single, _project(tmp_path, ifc_openings={"method": "inventory"})


def test_one_question_per_family_of_equal_elements(tmp_path, files):
    oaks, other, single, p = _family_project(tmp_path)
    prop = prepare.propose(p, "r1", [*oaks, other, single], BUILDING)
    qs = [q for q in prop["questions"] if q["part"] == "shading"]
    assert len(qs) == 3  # the family of 3 as one question, the billboard and the kiosk as today
    fam = next(q for q in qs if "guids" in q)
    guids = sorted(e["guid"] for e in oaks)
    assert fam["guids"] == guids
    assert fam["title"] == "M_RPC Tree - Deciduous — 3 elements (2 types): a shade?"
    assert "Scarlet Oak - 12.5 Meters x2, Red Maple - 9 Meters x1" in fam["context"]
    assert "height 9–12.5 m" in fam["context"] and "IfcBuildingElementProxy 'M_RPC Tree - Deciduous' (model.ifc)" \
        in fam["context"]
    assert fam["context"].endswith("The answer applies to every element of the family.")
    assert [o["key"] for o in fam["options"]] == ["A", "B"] and fam["recommended"] == "A"
    assert fam["options"][1]["label"] == "leave them out"
    rule = fam["options"][0]["changes"]
    assert len(rule) == 1 and rule[0]["value"]["ifc_guid"] == guids and rule[0]["value"]["screen_mode"] == "solid"
    assert fam["options"][1]["changes"] == [{"op": "append", "path": "ifc_shading.declined", "value": {"ifc_guid": guids}}]

    # answering A: one rule with the 3 GUIDs, never asked again
    cfg = json.loads(json.dumps(p.cfg))
    prepare.apply(cfg, prop, {fam["id"]: "A"}, approve_rest=True)
    mine = [r for r in cfg["ifc_shading"]["rules"] if r["why"].startswith(f"modeller, phase 5 r1 {fam['id']}")]
    assert [r["ifc_guid"] for r in mine] == [guids]
    again = prepare.propose(_project(tmp_path, **cfg), "r2", [*oaks, other, single], BUILDING)
    assert not [q for q in again["questions"] if q["part"] == "shading"]

    # answering B: declined with the 3 GUIDs; the next proposal asks nothing about them
    cfg = json.loads(json.dumps(p.cfg))
    answers = {q["id"]: "B" for q in qs}
    prepare.apply(cfg, prop, answers, approve_rest=True)
    assert {"ifc_guid": guids, "why": f"modeller, phase 5 r1 {fam['id']}"} in cfg["ifc_shading"]["declined"]
    assert prepare.declined(cfg) >= set(guids)
    again = prepare.propose(_project(tmp_path, **cfg), "r2", [*oaks, other, single], BUILDING)
    assert not [q for q in again["questions"] if q["part"] == "shading"]


def test_a_single_unit_is_asked_as_before(tmp_path, files):
    _, _, single, p = _family_project(tmp_path)
    q = prepare.propose(p, "r1", [single], BUILDING)["questions"][0]
    u = next(u for u in prepare.classify([single], BUILDING) if u["verdict"] == "ask")
    assert "guids" not in q and q["title"] == "Kiosk 5: a shade?"
    assert q["context"] == (f"{u['reason']}. IfcBuildingElementProxy 'Kiosk 5' (model.ifc), GUID {single['guid']}; "
                            f"size {u['size_m']} m, z {u['z_m']} m, {u['sticks_out_m']} m from the building")
    assert [(o["key"], o["label"]) for o in q["options"]] == [("A", "an opaque screen in its own plane"),
                                                              ("B", "leave it out")]
    assert q["options"][0]["changes"][0]["value"] == {"ifc_class": "IfcBuildingElementProxy", "ifc_guid": [single["guid"]],
                                                      "kind": "screen", "screen_mode": "solid"}


def test_tree_and_shade_questions_never_group_and_families_by_name(tmp_path, files):
    # one family (source, class, name before ':'): two crowns (a tree question) and a board (a "shade?" question)
    t1 = el("IfcGeographicElement", (-20, -20, 0, -17, -17, 8), name="Site Object:Unknown:1", source=SITE)
    t2 = el("IfcGeographicElement", (-25, -20, 0, -22, -17, 8), name="Site Object:Other:2", source=SITE)
    s = el("IfcGeographicElement", (-30, -20, 0, -29.8, -17, 8), name="Site Object:Board:3", source=SITE)  # not a crown
    prop = prepare.propose(_project(tmp_path, ifc_openings={"method": "inventory"}), "r1", [t1, t2, s], BUILDING)
    shading = [q for q in prop["questions"] if q["part"] == "shading"]
    trees = [q for q in shading if "deciduous or conifer" in q["title"]]
    assert len(shading) == 2 and len(trees) == 1 and trees[0]["guids"] == sorted([t1["guid"], t2["guid"]])
    assert trees[0]["title"] == "Site Object — 2 elements (2 types): deciduous or conifer?"
    board = next(q for q in shading if q is not trees[0])
    assert "guids" not in board and board["title"] == "Site Object:Board:3: a shade?"
    assert [o["key"] for o in trees[0]["options"]] == ["A", "B", "C"]
    assert trees[0]["options"][0]["changes"][0]["value"]["ifc"] == "inputs/ifc/site.ifc"
    assert prepare.family_name({"name": "Lamp post 12", "type": ""}) == "Lamp post"
    assert prepare.family_name({"name": "Lamp post 12", "type": "LP-1"}) == "LP-1"
    assert prepare.type_name({"name": "A:B:123", "type": "x"}) == "B"


# ----------------------------------------------------------------------------------------------- declined is final (6.6)

def test_a_modellers_rule_loses_a_guid_declined_later(tmp_path, files):
    """Step 6.6: a GUID kept by an answer (``why: modeller…``) and declined later is left
    out of the rules merge() keeps, and is not counted as decided by a rule."""
    a, b = _canopy(1), _canopy(6)
    p = _project(tmp_path)
    cfg = json.loads(json.dumps(p.cfg))
    prepare.apply(cfg, prepare.propose(p, "r1", [a, b], BUILDING), {})
    cfg["ifc_shading"]["rules"].append({"ifc_class": "IfcSlab", "ifc_guid": [a["guid"]], "kind": "top",
                                        "why": "modeller, F2.3 r1 Q-01"})
    cfg["ifc_shading"]["declined"] = [{"ifc_guid": [a["guid"]], "why": "modeller, F2.3 r2 Q-01"}]
    assert a["guid"] not in prepare._modeller_guids(cfg)
    echo = prepare.apply(cfg, prepare.propose(_project(tmp_path, **cfg), "r2", [a, b], BUILDING), {})
    guids = [g for r in cfg["ifc_shading"]["rules"] for g in r["ifc_guid"]]
    assert guids == [b["guid"]] and not any(r["why"].startswith("modeller") for r in cfg["ifc_shading"]["rules"])
    assert "ifc_shading.rules: 1 declined GUID(s) left out (ifc_shading.declined)" in echo


def test_a_decided_block_loses_its_declined_guids_and_never_matches_everything(tmp_path, files):
    """A block without the ``proposed`` marker (decided) is not regenerated, but declined is final over it too: a rule by
    GUID left empty is dropped (never a rule matching everything), a rule by type or name stays as it is."""
    by_type = {"ifc_class": "IfcSlab", "include_regex": ["CANOPY"], "kind": "horizontal", "why": "modeller"}
    cfg = {"layout": 1, "name": "p",
           "ifc_shading": {"rules": [{"ifc_class": "IfcSlab", "ifc_guid": ["A"], "kind": "top", "why": "modeller"},
                                     {"ifc_class": "IfcSlab", "ifc_guid": ["A", "B"], "kind": "top", "why": "modeller"},
                                     by_type],
                           "declined": [{"why": "a note"}, {"ifc_guid": ["A"], "why": "modeller, F2.3 r2 Q-01"}]}}
    prop = prepare.propose(_project(tmp_path, **cfg), "r2", [_canopy(1)], BUILDING)
    assert prop["shading"]["decided"]
    prepare.apply(cfg, prop, {})
    assert cfg["ifc_shading"]["rules"] == [{"ifc_class": "IfcSlab", "ifc_guid": ["B"], "kind": "top", "why": "modeller"},
                                           by_type]
    # a present but empty ifc_guid matches nothing: dropped, declined or not (Codex review of 6.6)
    assert prepare.without_declined([{"ifc_guid": "A"}, {"ifc_guid": []}, {"ifc_guid": ""}, "note", {"kind": "top"}],
                                    {"A"}) == ["note", {"kind": "top"}]
    assert prepare.without_declined([{"ifc_guid": []}, {"ifc_guid": ["B"]}], set()) == [{"ifc_guid": ["B"]}]


def _one_space_osm():
    openstudio = pytest.importorskip("openstudio")
    m = openstudio.model.Model()
    pts = openstudio.Point3dVector([openstudio.Point3d(0, 0, 0), openstudio.Point3d(0, 8, 0),
                                    openstudio.Point3d(10, 8, 0), openstudio.Point3d(10, 0, 0)])
    openstudio.model.Space.fromFloorPrint(pts, 3.0, m).get()
    return m


def test_g10_a_cluster_with_one_member_declined_measures_the_rest():
    """Step 6.6: a pergola of 6 beams with 1 declined is not reported wholly as declined: the declined beam has a row of
    its own and the others are clustered again as the compiler clusters the members of its rule (0.3 m gap): beam 2
    out splits the pergola into beams 0-1 and 3-5, one row each, each measured against the shades near it (here a
    plate over 3-5 only)."""
    openstudio = pytest.importorskip("openstudio")
    m = _one_space_osm()
    group = openstudio.model.ShadingSurfaceGroup(m)
    group.setShadingSurfaceType("Building")
    plate = openstudio.model.ShadingSurface(openstudio.Point3dVector([openstudio.Point3d(*p) for p in (
        (11, 1.9, 2.8), (14, 1.9, 2.8), (14, 2.55, 2.8), (11, 2.55, 2.8))]), m)
    plate.setShadingSurfaceGroup(group)
    pergola = [el("IfcBeam", (11, 1 + 0.3 * i, 2.6, 14, 1.05 + 0.3 * i, 2.8), name=f"PA-2:PA-2.50x200:{i}",
                  typ="PA-2.50x200") for i in range(6)]
    cfg = {"ifc_shading": {"declined": [{"ifc_guid": [pergola[2]["guid"]], "why": "modeller, F2.3 r1 Q-01"}]}}
    rows = [r for r in ec.candidates(pergola, m, cfg) if r["name"].startswith("PA-2")]
    got = sorted((r["status"], r["parts"]) for r in rows)
    assert got == [("covered", 3), ("declined by the modeller", 1), ("missing", 2)]
    assert next(r for r in rows if r["parts"] == 3)["ifc_id"] in {e["id"] for e in pergola[3:]}
    assert next(r for r in rows if r["parts"] == 2)["ifc_id"] in {e["id"] for e in pergola[:2]}
    assert next(r for r in rows if r["parts"] == 1)["ifc_id"] == pergola[2]["id"]
    assert next(r for r in rows if r["parts"] == 1)["why"] == "declined by the modeller: modeller, F2.3 r1 Q-01"
    assert next(r for r in rows if r["parts"] == 2)["z_m"] == [2.6, 2.8]
    whole = {"ifc_shading": {"declined": [{"ifc_guid": [e["guid"] for e in pergola], "why": "all"}]}}
    rows = [r for r in ec.candidates(pergola, m, whole) if r["name"].startswith("PA-2")]
    assert [(r["status"], r["parts"]) for r in rows] == [("declined by the modeller", 6)]  # wholly declined: one row


def test_no_why_skips_notes_without_a_guid():
    """Step 6.6: a hand-written note in ``declined`` (not a mapping, no or empty ``ifc_guid``) before a valid entry."""
    cfg = {"ifc_shading": {"declined": ["note", {"why": "a note"}, {"ifc_guid": [], "why": "empty"},
                                        {"ifc_guid": "", "why": "blank"}, {"ifc_guid": ["X"], "why": "the tree"}]}}
    assert ec.no_why(cfg, ["X"]) == "declined by the modeller: the tree"
    assert ec.no_why(cfg, ["Y"]) == "declined by the modeller: "
    assert prepare.declined(cfg) == {"X"}
