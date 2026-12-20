"""F3.2 (free-floating) only after F3.1 is accepted: `run` of a format 1 project stops at gate F3.1 by default,
`--from 3.2` needs F3.1 (and F2.3) approved and not stale. No compile, no EnergyPlus: the steps are recorded."""

import json

import pytest
import yaml

from bim2osm import cli, freefloat, package
from bim2osm.cli import main

APPROVED = ("F0", "F1.1", "F2.1", "F2.2")


@pytest.fixture
def calls(monkeypatch):
    done = []
    monkeypatch.setattr(cli, "_steps", lambda root, steps, d: done.extend(s[0] for s in steps) or 0)
    monkeypatch.setattr(package, "publish_compiled", lambda *a: None)
    monkeypatch.setattr(package, "publish_delivery", lambda *a: None)
    monkeypatch.setattr(package, "publish_free_floating", lambda *a: done.append("publish F3.2"))
    monkeypatch.setattr(freefloat, "run", lambda project: done.append("freefloat") or {
        "status": "Success", "severe": 0})
    return done


def _project(tmp_path, gates=APPROVED, stale=(), **activation):
    root = tmp_path / "p"
    cfg = {"name": "p", "layout": 1, "activation": activation}
    for folder in (root, root / "_work" / "compile"):
        folder.mkdir(parents=True)
        (folder / "project.json").write_text(json.dumps(cfg))
    (root / "log").mkdir()
    (root / "log/state.yaml").write_text(yaml.safe_dump({
        "project": "p", "gates": {g: {"disposition": "approved", "revision": "r1"} for g in gates},
        "stale": list(stale)}))
    return root


def _files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _next(capsys):
    return [x for x in capsys.readouterr().out.splitlines() if x.startswith("next: ")][-1]


F23 = (*APPROVED, "F2.3")
F31 = (*F23, "F3.1")
R23, R31, R32 = (f"{package.SUBPHASES[s]['dir']}/review.md" for s in ("2.3", "3.1", "3.2"))


@pytest.mark.parametrize("args, gates, at", [
    (["--from", "2.3"], APPROVED, "gates of Phase 5 and Phase 6: "),
    ([], APPROVED, "gates of Phase 5 and Phase 6: "),
    (["--from", "2.3", "--to", "F3.1"], APPROVED, "gates of Phase 5 and Phase 6: "),
    (["--from", "3.1"], F23, "gate of Phase 6: "),
])
def test_default_stops_at_f31(tmp_path, calls, capsys, args, gates, at):
    root = _project(tmp_path, gates)
    assert main(["run", str(root), *args]) == 0
    assert calls[-1] == "deliver" and "freefloat" not in calls
    line = _next(capsys)
    assert line.startswith(f"next: {at}") and "3.2-free-floating/review.md" not in line
    assert line.endswith(f"after approving phase 6, the free-floating run: bim2osm run {root} --from 3.2")
    assert json.loads((root / "log/timing.jsonl").read_text())["to"] == "F3.1"


@pytest.mark.parametrize("to", ["F3.2", "F3.3"])
@pytest.mark.parametrize("args, gates, at", [
    (["--from", "2.3"], APPROVED, f"gates of Phase 5, Phase 6 and F3.2: {R23}, {R31}, {R32}"),
    (["--from", "3.1"], F23, f"gates of Phase 6 and F3.2: {R31}, {R32}"),
])
def test_explicit_to_runs_it_in_the_same_command(tmp_path, calls, capsys, to, args, gates, at):
    assert main(["run", str(_project(tmp_path, gates)), *args, "--to", to]) == 0
    assert calls[-3:] == ["deliver", "freefloat", "publish F3.2"]
    assert _next(capsys) == f"next: {at}"


def test_from_32_runs_on_the_approved_compile(tmp_path, calls, capsys):
    assert main(["run", str(_project(tmp_path, F31)), "--from", "3.2"]) == 0
    assert calls == ["freefloat", "publish F3.2"]
    assert _next(capsys) == "next: gate of F3.2: F3-model/3.2-free-floating/review.md"


def test_from_32_again_after_f32_was_approved(tmp_path, calls):
    root = _project(tmp_path, (*F31, "F3.2"), stale=["3.2"])  # F3.2 itself stale: what --from 3.2 is for
    assert main(["run", str(root), "--from", "3.2"]) == 0
    assert "freefloat" in calls


@pytest.mark.parametrize("gates, stale, says", [
    (F31, ["3.1"], "approve again first: bim2osm approve {root} 6 "),
    (F31, ["2.3"], "approve again first: bim2osm approve {root} 5 "),
    ((*F31, "F3.2"), ["2.3", "3.1", "3.2"], "Phase 5, Phase 6 stale"),
    (F23, [], "approve first Phase 6"),
])
def test_from_32_refused_without_an_accepted_compile(tmp_path, calls, capsys, gates, stale, says):
    root = _project(tmp_path, gates, stale)
    before = _files(root)
    assert main(["run", str(root), "--from", "3.2"]) != 0
    assert says.format(root=root) in capsys.readouterr().err
    assert calls == [] and _files(root) == before  # nothing written, state included


def test_recompile_after_approval_closes_32_until_approved_again(tmp_path, calls):
    root = _project(tmp_path, F31)
    assert main(["run", str(root), "--from", "2.3"]) == 0  # marks F2.3 and F3.1 stale
    assert main(["run", str(root), "--from", "3.2"]) == 1 and "freefloat" not in calls
    for sid in ("2.3", "3.1"):
        package.Layout(root).next_revision(sid).mkdir(parents=True)
    assert main(["approve", str(root), "3.1"]) == 0
    assert main(["run", str(root), "--from", "3.2"]) == 1 and "freefloat" not in calls  # F2.3 still stale
    assert main(["approve", str(root), "2.3"]) == 0
    assert main(["run", str(root), "--from", "3.2"]) == 0 and "freefloat" in calls


def test_inactive_f23_does_not_block(tmp_path, calls):
    root = _project(tmp_path, F31, stale=["2.3"], openings_shading=False, zones=False)
    assert main(["run", str(root), "--from", "3.2"]) == 0
    assert "freefloat" in calls


@pytest.mark.parametrize("args, gates", [(["--from", "2.3"], APPROVED), ([], APPROVED), (["--from", "3.1"], F23),
                                         (["--from", "2.3", "--to", "F3.2"], APPROVED)])
def test_free_floating_off(tmp_path, calls, capsys, args, gates):
    assert main(["run", str(_project(tmp_path, gates, free_floating=False)), *args]) == 0
    line = _next(capsys)
    assert "freefloat" not in calls and "3.2" not in line and "free" not in line


def test_from_32_when_off_is_refused(tmp_path, calls, capsys):
    root = _project(tmp_path, F31, free_floating=False)
    before = _files(root)
    assert main(["run", str(root), "--from", "3.2"]) == 1
    captured = capsys.readouterr()
    assert "F3.2 is off" in captured.err and "next:" not in captured.out
    assert calls == [] and _files(root) == before


@pytest.mark.parametrize("to, steps", [
    (None, ["schema", "audit", "lists", "sheets", "report", "freefloat", "deliver"]),
    ("F3.3", ["schema", "audit", "lists", "sheets", "report", "freefloat", "deliver"]),
    ("F3.2", ["schema", "audit", "lists", "sheets", "report", "deliver"]),
    ("F3.1", ["schema", "audit"]),
])
def test_format_0_unchanged(tmp_path, monkeypatch, to, steps):
    (tmp_path / "project.json").write_text(json.dumps({"name": "old"}))
    ran, real = [], cli.main
    monkeypatch.setattr(cli, "main", lambda argv: ran.append(argv[0]) or 0)
    assert real(["run", str(tmp_path)] + (["--to", to] if to else [])) == 0
    assert ran == steps
    assert json.loads((tmp_path / "work/timing.jsonl").read_text())["to"] == (to or "F3.3")


@pytest.mark.parametrize("args, gates, relinked", [(["--from", "3.1"], F23, True), (["--from", "2.3"], APPROVED, False)])
def test_from_31_relinks_the_f23_viewer_button(tmp_path, calls, monkeypatch, capsys, args, gates, relinked):
    """Only --from 3.1 leaves the F2.3 page as it was: its viewer button is pointed at the new F3.1 revision."""
    seen = []
    monkeypatch.setattr(package, "relink_viewer", lambda project, rev: seen.append(rev.name) or "Phase 5 viewer button: x")
    assert main(["run", str(_project(tmp_path, gates)), *args]) == 0
    assert seen == (["r1"] if relinked else [])
    assert ("Phase 5 viewer button: x" in capsys.readouterr().out.splitlines()) == relinked
