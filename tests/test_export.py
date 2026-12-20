"""`bim2osm export` (bim2osm.export): the delivered OSM as IDF, gbXML and glTF, outside the gates."""

import hashlib
import json
from pathlib import Path

import pytest
from fixtures import viewer_case

openstudio = pytest.importorskip("openstudio")

from bim2osm import export
from bim2osm.cli import main

NAME = viewer_case.NAME
F31 = "F3-model/3.1-compile-deliver"


def _model():
    """The viewer's small model with what the real ones have: a '+' in a space name, a name that sanitizes to an
    existing one, and the building shading group named like the compile names it."""
    m = viewer_case.model()
    sp = {s.nameString(): s for s in m.getSpaces()}
    sp["0.01-Office"].setName("0.01-Living-room-+-hall")
    sp["0.02-Store"].setName("0.02-Store+")
    sp["1.02-Store"].setName("0.02-Store_")  # "0.02-Store+" sanitizes to this one's id: it must not collide
    m.getShadingSurfaceGroups()[0].setName("IFC building shading")
    # constructions, as the delivered models have them (else the IDF translator reports errors: exit 1)
    opaque, glass = openstudio.model.Construction(m), openstudio.model.Construction(m)
    opaque.setLayers(openstudio.model.MaterialVector([openstudio.model.StandardOpaqueMaterial(m)]))
    glass.setLayers(openstudio.model.MaterialVector([openstudio.model.SimpleGlazing(m, 1.4, 0.4)]))
    for x in m.getSurfaces():
        x.setConstruction(opaque)
    for x in m.getSubSurfaces():
        x.setConstruction(glass if x.subSurfaceType() == "FixedWindow" else opaque)
    return m


def _project(tmp_path: Path, approved: bool = True, disposition: str = "approved") -> Path:
    root = tmp_path / NAME
    (root / "log").mkdir(parents=True)
    (root / "project.json").write_text(json.dumps({"name": NAME, "layout": 1}))
    (root / "README.md").write_text("# demo\n")
    rev = root / F31 / "revisions" / "r1"
    viewer_case.save(_model(), rev / f"{NAME}.osm")
    state = {"project": NAME, "layout": 1, "stale": [], "delivered": {"F3.1/r1": {"date": "2026-11-27"}}}
    if approved:
        viewer_case.save(_model(), root / F31 / f"{NAME}.osm")
        (root / F31 / "review.md").write_text("# F3.1: approved (r1)\n")
        osm = root / F31 / f"{NAME}.osm"
        state["gates"] = {"F3.1": {"date": "2026-11-27", "disposition": disposition, "revision": "r1",
                                   "hashes": {osm.name: hashlib.sha256(osm.read_bytes()).hexdigest()}}}
    import yaml

    (root / "log" / "state.yaml").write_text(yaml.safe_dump(state, sort_keys=False))
    return root


def _hashes(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and "export" not in p.relative_to(root).parts}


def test_three_formats_written_and_nothing_of_the_project_changes(tmp_path, capsys):
    root = _project(tmp_path)
    before = _hashes(root)
    assert main(["export", str(root)]) == 0
    out = capsys.readouterr().out
    assert _hashes(root) == before  # OSM, state, gates, README, review.md: byte for byte
    ex = root / "export"
    for suffix in (".idf", ".gbxml.xml", ".gltf"):
        f = ex / f"{NAME}{suffix}"
        assert f.is_file() and f.stat().st_size > 1000, suffix
        assert str(Path("export") / f.name) in out or f.name in out
    assert "WARNING" not in out and "round trip OK" in out and "sha256 unchanged" in out
    assert "Zone," in (ex / f"{NAME}.idf").read_text() and '"asset"' in (ex / f"{NAME}.gltf").read_text()


def test_gbxml_ids_are_valid_unique_and_keep_the_name(tmp_path):
    root = _project(tmp_path)
    r = export.export(_project_obj(root), ["gbxml"])
    f = r["files"][0]
    xml = f["path"].read_text(encoding="utf-8")
    assert f["renamed_ids"] > 0 and f["bad_ids"] == 0 and export.bad_ids(f["path"]) == []
    assert 'id="id_0.01-Living-room-_-hall"' in xml and "<Name>0.01-Living-room-+-hall</Name>" in xml
    assert 'id="id_0.02-Store_"' in xml and 'id="id_0.02-Store__2"' in xml  # the collision got its own id
    renamed = json.loads((root / "export" / f"{NAME}.gbxml-ids.json").read_text())
    assert renamed["id_0.01-Living-room-+-hall"] == "id_0.01-Living-room-_-hall"
    assert len(set(renamed.values())) == len(renamed)
    v = f["validation"]
    assert "error" in v or v["xsid_errors"] == 0


def test_the_shading_group_is_not_an_empty_space(tmp_path):
    root = _project(tmp_path)
    f = export.export(_project_obj(root), ["gbxml"])["files"][0]
    xml = f["path"].read_text(encoding="utf-8")
    assert f["shade_spaces_removed"] == ["IFC_building_shading"] and 'IFC_building_shading' not in xml
    assert xml.count('surfaceType="Shade"') == 2 and f["round_trip"]["back"]["shades"] == 2
    assert xml.count("<Space ") == 4


def test_gbxml_round_trip_keeps_the_areas(tmp_path):
    root = _project(tmp_path)
    rt = export.export(_project_obj(root), ["gbxml"])["files"][0]["round_trip"]
    a, b = rt["source"], rt["back"]
    assert rt["ok"] and a["glazing_m2"] > 0
    for k in ("floor_m2", "surfaces_m2", "glazing_m2"):
        assert abs(a[k] - b[k]) <= export.TOL, k
    assert a["floor_m2"] == pytest.approx(440.0, abs=0.01)


def test_unknown_format_exits_2_with_the_list(tmp_path, capsys):
    root = _project(tmp_path)
    assert main(["export", str(root), "--to", "idf,pdf"]) == 2
    err = capsys.readouterr().err
    assert "pdf" in err and "idf, gbxml, gltf" in err
    assert not (root / "export").exists()


def test_not_approved_exports_the_latest_revision_with_a_warning_and_out_and_osm(tmp_path, capsys):
    root = _project(tmp_path, approved=False)
    before = _hashes(root)
    assert main(["export", str(root), "--to", "idf", "--out", str(tmp_path / "x")]) == 0
    out = capsys.readouterr().out
    assert "WARNING phase 6 is not approved" in out and "r1" in out
    assert (tmp_path / "x" / f"{NAME}.idf").is_file() and not (root / "export").exists()
    other = viewer_case.save(viewer_case.model(), tmp_path / "other.osm")
    assert main(["export", str(root), "--to", "gltf", "--osm", str(other), "--out", str(tmp_path / "y")]) == 0
    assert (tmp_path / "y" / "other.gltf").is_file()
    assert _hashes(root) == before


def _project_obj(root: Path):
    from bim2osm.extract import Project

    return Project(root, json.loads((root / "project.json").read_text()))


def test_an_approved_osm_edited_after_the_approval_stops_unless_passed_with_osm(tmp_path, capsys):
    root = _project(tmp_path)
    osm = root / F31 / f"{NAME}.osm"
    osm.write_text(osm.read_text() + "\n")  # a hand edit after the approval
    assert main(["export", str(root), "--to", "idf"]) == 1
    err = capsys.readouterr().err
    assert "ERROR the approved OSM was changed after its approval" in err and "--osm" in err
    assert not (root / "export").exists()
    assert main(["export", str(root), "--to", "idf", "--osm", str(osm)]) == 0  # explicit: the modeller's call


def test_rework_required_is_not_approved(tmp_path, capsys):
    root = _project(tmp_path, disposition="rework-required")
    assert main(["export", str(root), "--to", "idf"]) == 0
    out = capsys.readouterr().out
    assert "WARNING phase 6 is rework-required (r1), not approved: exporting the latest revision r1" in out
    assert f"revisions/r1/{NAME}.osm" in out


def test_a_gbxml_that_is_not_valid_or_a_translator_error_exits_1(tmp_path, monkeypatch, capsys):
    root = _project(tmp_path)
    monkeypatch.setattr(export, "validate_gbxml", lambda p: {"valid": False, "errors": 3, "xsid_errors": 0})
    assert main(["export", str(root), "--to", "gbxml"]) == 1
    assert "ERROR gbxml: not valid against the schema (3 errors)" in capsys.readouterr().out
    ok = {"format": "idf", "ok": True, "errors": 0}
    base = {"sha256_before": "a", "sha256_after": "a"}
    assert export.problems({**base, "files": [ok]}) == []
    assert export.problems({**base, "files": [{**ok, "errors": 2}]}) == ["idf: 2 translator errors"]
    g = {"format": "gbxml", "ok": True, "errors": 0, "bad_ids": 1, "validation": {"error": "no schema"}, "round_trip": {"ok": True}}
    assert export.problems({**base, "files": [g]}) == ["gbxml: 1 ids are not valid xs:ID"]


def test_only_the_space_shades_point_at_is_removed():
    ns = export.GBXML_NS
    text = (f'<gbXML xmlns="{ns}"><Campus id="c"><Building id="b">'
            '<Space id="room" zoneIdRef="z"><Name>room</Name><Area>10</Area></Space>'
            '<Space id="empty_no_zone"><Name>kept</Name></Space>'
            '<Space id="IFC_building_shading"><Name>IFC building shading</Name></Space></Building>'
            '<Surface id="w" surfaceType="ExteriorWall"><AdjacentSpaceId spaceIdRef="room" /></Surface>'
            '<Surface id="s" surfaceType="Shade"><AdjacentSpaceId spaceIdRef="IFC_building_shading" /></Surface>'
            '</Campus><Zone id="z" /></gbXML>')
    data, info = export.fix_gbxml(text)
    xml = data.decode()
    assert info["shade_spaces_removed"] == ["IFC_building_shading"] and info["shade_refs_removed"] == 1
    assert 'id="empty_no_zone"' in xml and 'id="room"' in xml and "IFC_building_shading" not in xml


def test_the_tolerance_is_on_unrounded_areas():
    a = {"floor_m2": 10.0004, "surfaces_m2": 1.0, "glazing_m2": 1.0, "spaces": 1}
    b = {**a, "floor_m2": 10.01049}  # 0.01009 apart; rounded to 3 decimals (10.0 / 10.01) they would pass
    assert not export.same_areas(a, b)
    assert export.same_areas(a, {**a, "floor_m2": 10.0094})
