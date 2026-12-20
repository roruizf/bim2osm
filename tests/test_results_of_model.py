"""A result is shown only for the model it belongs to: free-floating results carry the sha256 of their building.osm,
`run --from 3.2` needs the OSM approved in F3.1, the envelope values come from the audit run and the report of an
approved revision is not rewritten. No EnergyPlus: the simulation writes tiny sqlite files."""

import hashlib
import json
import os
import sqlite3

import pytest
import yaml

openstudio = pytest.importorskip("openstudio")

from bim2osm import freefloat, model_report, package
from bim2osm.cli import main


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


# -- of_model -----------------------------------------------------------------------------------------------------

def _results(B, source=None):
    ff = B / "free-floating"
    (ff / "run" / "run").mkdir(parents=True)
    (B / "building.osm").write_text("model A")
    for f in ("summary.md", "shading-effect.json"):
        (ff / f).write_text("{}")
    if source is not None:
        (ff / "source.json").write_text(source if isinstance(source, str) else json.dumps(source))
    return ff


def test_hash_decides_for_each_result(tmp_path):
    a = hashlib.sha256(b"model A").hexdigest()
    ff = _results(tmp_path, {"annual": a})
    assert freefloat.of_model(tmp_path) and not freefloat.of_model(tmp_path, "shading_effect")  # each has its own
    (ff / "source.json").write_text(json.dumps({"annual": a, "shading_effect": a}))
    assert freefloat.of_model(tmp_path, "shading_effect")
    (tmp_path / "building.osm").write_text("model B")
    os.utime(tmp_path / "building.osm", (1, 1))  # an older date does not make it the same model
    assert not freefloat.of_model(tmp_path) and not freefloat.of_model(tmp_path, "shading_effect")


@pytest.mark.parametrize("source", [{}, "{not json", "[]", {"annual": None}])
def test_source_without_a_valid_hash_is_not_this_model(tmp_path, source):
    _results(tmp_path, source)
    assert not freefloat.of_model(tmp_path)


def test_without_source_the_age_decides(tmp_path):
    _results(tmp_path)
    osm = tmp_path / "building.osm"
    os.utime(osm, (1000, 1000))
    assert freefloat.of_model(tmp_path) and freefloat.of_model(tmp_path, "shading_effect")
    os.utime(tmp_path / "free-floating" / "shading-effect.json", (999, 999))
    assert freefloat.of_model(tmp_path) and not freefloat.of_model(tmp_path, "shading_effect")
    os.utime(tmp_path / "free-floating" / "summary.md", (999, 999))
    assert not freefloat.of_model(tmp_path)


def test_no_results_or_no_model(tmp_path):
    assert not freefloat.of_model(tmp_path)
    ff = _results(tmp_path)
    (ff / "summary.md").unlink()
    assert not freefloat.of_model(tmp_path)


# -- freefloat.run ------------------------------------------------------------------------------------------------

class FakeProject:
    def __init__(self, root):
        self.root, self.work = root, root / "work"
        (self.work / "B").mkdir(parents=True)
        m = openstudio.model.Model()
        pts = openstudio.Point3dVector([openstudio.Point3d(*p) for p in ((0, 0, 0), (0, 4, 0), (4, 4, 0), (4, 0, 0))])
        sp = openstudio.model.Space.fromFloorPrint(pts, 3.0, m).get()
        zone = openstudio.model.ThermalZone(m)
        zone.setName("TZ 1")
        sp.setThermalZone(zone)
        g = openstudio.model.ShadingSurfaceGroup(m)
        openstudio.model.ShadingSurface(pts, m).setShadingSurfaceGroup(g)
        m.save(str(self.work / "B" / "building.osm"), True)
        (root / "site.epw").write_text("x")

    def path(self, key):
        return self.root / "site.epw"


class Simulator:
    """engine.simulate: writes eplusout.sql in each run folder it is not told to fail."""

    def __init__(self, fail=()):
        self.fail, self.n = fail, 0

    def __call__(self, m, epw, run_dir):
        from bim2osm.engine import RunResult

        if run_dir.name in self.fail:
            if self.fail[run_dir.name] == "raises":
                raise TimeoutError("EnergyPlus")
            return RunResult(False, "Success", 0, 0, run_dir)  # nothing written: an old out.osw says Success
        f = run_dir / "run" / "eplusout.sql"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.unlink(missing_ok=True)
        with sqlite3.connect(f) as db:
            db.execute("create table ReportDataDictionary (ReportDataDictionaryIndex, KeyValue, Name)")
            db.execute("create table ReportData (ReportDataDictionaryIndex, Value)")
            for i, (k, name, v) in enumerate([("TZ 1", "Zone Mean Air Temperature", 20.0),
                                              ("ENV", "Site Outdoor Air Drybulb Temperature", 10.0)]):
                db.execute("insert into ReportDataDictionary values (?,?,?)", (i, k, name))
                db.executemany("insert into ReportData values (?,?)", [(i, v)] * 24)
        db.close()
        self.n += 1
        os.utime(f, ns=(self.n, self.n))
        return RunResult(True, "Success", 0, 0, run_dir)


@pytest.fixture
def project(tmp_path):
    return FakeProject(tmp_path / "p")


def test_run_writes_the_hash_of_its_model(project, monkeypatch):
    monkeypatch.setattr(freefloat, "simulate", Simulator())
    freefloat.run(project)
    B = project.work / "B"
    sha = _sha(B / "building.osm")
    assert json.loads((B / "free-floating/source.json").read_text()) == {"annual": sha, "shading_effect": sha}
    assert freefloat.of_model(B) and freefloat.of_model(B, "shading_effect")
    assert not (B / "free-floating/source.json.tmp").exists()


@pytest.mark.parametrize("how", ["raises", "writes nothing"])
@pytest.mark.parametrize("where, annual", [("run", False), ("run-no-shading", True)])
def test_failed_run_leaves_no_valid_hash_next_to_old_outputs(project, monkeypatch, how, where, annual):
    sim = Simulator()
    monkeypatch.setattr(freefloat, "simulate", sim)
    freefloat.run(project)
    B = project.work / "B"
    with (B / "building.osm").open("a") as f:
        f.write("\n")
    assert not freefloat.of_model(B)  # the results are of the model before
    sim.fail = {where: how}
    with pytest.raises((TimeoutError, RuntimeError)):
        freefloat.run(project)
    assert (B / "free-floating/shading-effect.json").exists()  # nothing deleted
    assert freefloat.of_model(B) is annual and not freefloat.of_model(B, "shading_effect")


def test_failed_first_run_of_an_older_project(project, monkeypatch):
    """No source.json, results newer than building.osm: a run that fails afterwards makes them not valid."""
    sim = Simulator()
    monkeypatch.setattr(freefloat, "simulate", sim)
    freefloat.run(project)
    B = project.work / "B"
    (B / "free-floating/source.json").unlink()
    assert freefloat.of_model(B)
    sim.fail = {"run": "raises"}
    with pytest.raises(TimeoutError):
        freefloat.run(project)
    assert not freefloat.of_model(B) and not freefloat.of_model(B, "shading_effect")


def test_model_without_shading_does_not_keep_the_old_effect(project, monkeypatch):
    monkeypatch.setattr(freefloat, "simulate", Simulator())
    freefloat.run(project)
    B = project.work / "B"
    m = openstudio.model.Model.load(openstudio.path(str(B / "building.osm"))).get()
    for g in m.getShadingSurfaceGroups():
        g.remove()
    m.save(str(B / "building.osm"), True)
    freefloat.run(project)
    assert freefloat.of_model(B) and not freefloat.of_model(B, "shading_effect")


# -- model report -------------------------------------------------------------------------------------------------

def _envelope_sql(path, u):
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as db:
        db.execute("create table TabularDataWithStrings (ReportName, TableName, RowName, ColumnName, Value)")
        db.executemany("insert into TabularDataWithStrings values ('EnvelopeSummary','Opaque Exterior',?,?,?)",
                       [("WALL 1", "Net Area", "10.0"), ("WALL 1", "U-Factor with Film", f"  {u}"),
                        ("WALL 1", "Construction", "EXT WALL")])
    db.close()


def test_envelope_values_come_from_the_audit_run(tmp_path):
    m = openstudio.model.Model()
    _envelope_sql(tmp_path / "free-floating/run/run/eplusout.sql", 9.9)
    assert model_report.ep_envelope(tmp_path, m) is None
    _envelope_sql(tmp_path / "audit-sim/run/eplusout.sql", 0.5)
    r = model_report.ep_envelope(tmp_path, m)
    assert r["area"] == 10.0 and r["ua"] == 5.0 and r["rows"][0]["u"] == 0.5


def test_ep_runs_leaves_out_the_free_floating_run_of_another_model(tmp_path):
    ff = _results(tmp_path, {"annual": hashlib.sha256(b"model A").hexdigest()})
    done = "** EnergyPlus Completed Successfully-- 0 Warning; 0 Severe Errors;"
    (ff / "run/run/eplusout.err").write_text(done)
    (tmp_path / "audit-sim/run").mkdir(parents=True)
    (tmp_path / "audit-sim/run/eplusout.err").write_text(done)
    assert [r["run"].split(" (")[0] for r in model_report.ep_runs(tmp_path)] == ["audit run", "annual free-floating run"]
    (tmp_path / "building.osm").write_text("model B")
    assert [r["run"].split(" (")[0] for r in model_report.ep_runs(tmp_path)] == ["audit run"]


def _report_project(tmp_path, approved=None, pdf=True):
    root = tmp_path / "p"
    for d in ("F3-model/3.1-compile-deliver/revisions/r1", "F3-model/3.1-compile-deliver/revisions/r2",
              "F3-model/3.2-free-floating/revisions/r4", "log"):
        (root / d).mkdir(parents=True)
    (root / "project.json").write_text(json.dumps({"name": "p", "layout": 1}))
    if pdf:
        (root / "F3-model/3.1-compile-deliver/revisions/r2/model-report.pdf").write_text("approved report")
    gates = {"F3.1": {"disposition": "approved", "revision": approved}} if approved else {}
    (root / "log/state.yaml").write_text(yaml.safe_dump({"gates": gates}))
    return root


def test_report_of_an_approved_revision_is_not_rewritten(tmp_path, capsys):
    root = _report_project(tmp_path, approved="r2")
    pdf = root / "F3-model/3.1-compile-deliver/revisions/r2/model-report.pdf"
    assert main(["model-report", str(root)]) == 1
    err = capsys.readouterr().err
    assert "approved phase 6 (r2)" in err
    assert f"--out {root}/F3-model/3.2-free-floating/revisions/r4/model-report.pdf" in err
    assert pdf.read_text() == "approved report"


@pytest.mark.parametrize("approved, pdf", [(None, True), ("r1", True), ("r2", False)])
def test_report_of_a_revision_in_review_is_rewritten(tmp_path, approved, pdf):
    from bim2osm.extract import Project

    root = _report_project(tmp_path, approved, pdf)
    want = root / "F3-model/3.1-compile-deliver/revisions/r2/model-report.pdf"
    assert model_report.report_path(Project.load(root)) == want


def test_report_out_is_free(tmp_path):
    from bim2osm.extract import Project

    root = _report_project(tmp_path, approved="r2")
    assert model_report.report_path(Project.load(root), tmp_path / "x.pdf") == tmp_path / "x.pdf"


# -- run --from 3.2 -----------------------------------------------------------------------------------------------

@pytest.fixture
def ready(tmp_path, monkeypatch):
    """A project whose F3.1 (and F2.3) is approved; the approved OSM is the compiled one."""
    root = tmp_path / "p"
    (root / "log").mkdir(parents=True)
    B = root / "_work/compile/_work/B"
    B.mkdir(parents=True)
    for folder in (root, root / "_work/compile"):
        (folder / "project.json").write_text(json.dumps({"name": "p", "layout": 1}))
    (B / "building.osm").write_text("accepted")
    gates = {g: {"disposition": "approved", "revision": "r1"} for g in ("F0", "F1.1", "F2.1", "F2.2", "F2.3")}
    gates["F3.1"] = {"disposition": "approved", "revision": "r3",
                     "hashes": {"audit.md": "0", "p-edited.osm": "1", "p.osm": _sha(B / "building.osm")}}
    (root / "log/state.yaml").write_text(yaml.safe_dump({"gates": gates, "stale": []}))
    calls = []
    monkeypatch.setattr(package, "publish_free_floating", lambda *a: None)
    monkeypatch.setattr(freefloat, "run", lambda p: calls.append("freefloat") or {"status": "Success", "severe": 0})
    return root, calls


def test_from_32_on_the_approved_osm(ready):
    root, calls = ready
    assert main(["run", str(root), "--from", "3.2"]) == 0 and calls == ["freefloat"]


@pytest.mark.parametrize("change", ["recompiled", "missing"])
def test_from_32_refused_on_another_osm(ready, capsys, change):
    root, calls = ready
    osm = root / "_work/compile/_work/B/building.osm"
    osm.write_text("compiled by hand") if change == "recompiled" else osm.unlink()
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert main(["run", str(root), "--from", "3.2"]) == 1 and calls == []
    assert "is not the OSM approved in phase 6 (r3)" in capsys.readouterr().err
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_from_32_without_a_recorded_hash_is_not_checked(ready):
    root, calls = ready
    state = yaml.safe_load((root / "log/state.yaml").read_text())
    del state["gates"]["F3.1"]["hashes"]
    (root / "log/state.yaml").write_text(yaml.safe_dump(state))
    (root / "_work/compile/_work/B/building.osm").write_text("other")
    assert main(["run", str(root), "--from", "3.2"]) == 0 and calls == ["freefloat"]


def test_delivered_osm_is_the_compiled_one(tmp_path):
    """The check above holds because `deliver` copies building.osm byte for byte."""
    from bim2osm.deliver import build
    from bim2osm.extract import Project

    (tmp_path / "project.json").write_text(json.dumps({"name": "p", "layout": 1}))
    B = tmp_path / "_work/B"
    B.mkdir(parents=True)
    (B / "building.osm").write_text("model")
    (B / "audit.json").write_text(json.dumps({"approved": True, "checks": []}))
    build(Project.load(tmp_path), tmp_path / "out")
    assert _sha(tmp_path / "out/p.osm") == _sha(B / "building.osm")

