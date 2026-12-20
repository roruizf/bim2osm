import pytest

from bim2osm.cli import PENDING, main

BUILT = ("ingest", "extract", "review", "verify", "build", "baseline", "apply", "cuts")


def test_help_lists_every_command(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for name in (*PENDING, *BUILT):
        assert name in out


@pytest.mark.parametrize("name", sorted(PENDING))
def test_unbuilt_command_exits_2(capsys, name):
    assert main([name, "x"]) == 2
    assert "not built yet" in capsys.readouterr().err


def _f11_project(tmp_path, **keys):
    """A format 1 project with F0 approved, ready for `run --from 1.1`; ``keys`` go into project.json."""
    import json

    import yaml

    root = tmp_path / "p"
    root.mkdir(parents=True)
    (root / "project.json").write_text(json.dumps({"name": "p", "layout": 1, **keys}))
    (root / "log").mkdir()
    (root / "log/state.yaml").write_text(yaml.safe_dump({
        "project": "p", "gates": {"F0": {"disposition": "approved", "revision": "r1"}}}))
    return root


@pytest.fixture
def steps(monkeypatch):
    from bim2osm import cli

    done = []
    monkeypatch.setattr(cli, "_steps", lambda root, st, d: done.extend(s[0] for s in st) or 0)
    return done


@pytest.mark.parametrize("keys, says", [
    ({}, "no ifcplan.ifc (the IFC of the plan set) nor pdf"),
    ({"ifcplan": {"levels": {"N00": "L0"}}}, "nor pdf (a vector PDF plan set) (its ifcplan block has no ifc)"),
])
def test_run_from_11_without_plan_source_says_what_to_set(tmp_path, capsys, steps, keys, says):
    """Second validation #1: no ifcplan.ifc and no pdf is a clear error (exit 1, no KeyError, nothing run)."""
    root = _f11_project(tmp_path, **keys)
    assert main(["run", str(root), "--from", "1.1"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("--from 1.1: project.json ") and says in err
    assert "set ifcplan.ifc to inputs/ifc/<file>.ifc" in err and "Traceback" not in err
    assert steps == []


@pytest.mark.parametrize("keys, run", [
    ({"pdf": "inputs/plans.pdf"}, ["normalize", "programme"]),  # PDF route: unchanged
    ({"ifcplan": {"ifc": "inputs/ifc/m.ifc"}}, ["ifcplan", "normalize", "programme"]),
    # a PDF route with an ifcplan block without ifc (e.g. only levels): the PDF route, ifcplan not run
    ({"pdf": "inputs/plans.pdf", "views": {"N00": {"page": 0}}, "ifcplan": {"levels": {"N00": "L0"}}},
     ["normalize", "programme"]),
])
def test_run_from_11_with_plan_source_runs_stage_a(tmp_path, steps, keys, run):
    root = _f11_project(tmp_path, **keys)
    assert main(["run", str(root), "--from", "1.1"]) == 0
    assert steps == run


def test_normalize_without_pdf_says_what_to_set(tmp_path, capsys):
    root = _f11_project(tmp_path)
    assert main(["normalize", str(root)]) == 1
    assert "normalize: project.json has no ifcplan.ifc" in capsys.readouterr().err
    root = _f11_project(tmp_path / "ifc", ifcplan={"ifc": "inputs/ifc/m.ifc"})
    assert main(["normalize", str(root)]) == 1
    assert "no pdf: run bim2osm ifcplan first" in capsys.readouterr().err
