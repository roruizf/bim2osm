"""bim2osm ingest: copy to inputs/<type>/, SHA256SUMS, inventory, changed-hash warning."""

import json

import pytest

from bim2osm.cli import main
from bim2osm.ingest import changed_inputs, read_sums


def _dxf(path):
    import ezdxf

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    doc.layers.add("WALLS")
    doc.modelspace().add_line((0, 0), (1000, 0), dxfattribs={"layer": "WALLS"})
    doc.saveas(path)
    return path


def _pdf(path):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(10, 10, 100, 100))
    doc.new_page().insert_text((20, 20), "notes only")
    doc.save(str(path))
    return path


def test_ingest_copies_hashes_and_inventories(tmp_path, synthetic_ifc, capsys):
    root = tmp_path / "p"
    root.mkdir()
    (root / "project.json").write_text("{}")
    sources = [synthetic_ifc, _dxf(tmp_path / "plan.dxf"), _pdf(tmp_path / "plans.pdf")]
    before = [s.read_bytes() for s in sources]
    assert main(["ingest", str(root), *map(str, sources)]) == 0
    assert [s.read_bytes() for s in sources] == before  # originals untouched
    assert (root / "inputs/ifc/model.ifc").exists() and (root / "inputs/dxf/plan.dxf").exists()
    sums = read_sums(root / "inputs/ifc/SHA256SUMS")
    assert list(sums) == ["model.ifc"] and len(sums["model.ifc"]) == 64
    md = (root / "inputs/inventory.md").read_text()
    assert "IFC4, IfcOpenShell" in md
    assert "unit mm, 2 storeys (L0, L1), IfcSpace 8, IfcWindow 1, IfcDoor 0" in md
    assert "units mm, " in md and "2 pages, 1 vector" in md
    info = {d["file"]: d for d in json.loads((root / "inputs/inventory.json").read_text())}
    assert info["pdf/plans.pdf"]["kinds"] == ["vector", "text"]
    # F0 dossier v2: storey names and levels in metres, the IfcSite as declared
    assert [s["name"] for s in info["ifc/model.ifc"]["storey_levels"]] == ["L0", "L1"]
    assert all(isinstance(s["elevation_m"], float) for s in info["ifc/model.ifc"]["storey_levels"])
    assert "site" in info["ifc/model.ifc"]
    assert changed_inputs(root) == []
    # the same file again is fine; another file under the same name is refused without --force
    assert main(["ingest", str(root), str(synthetic_ifc)]) == 0
    other = tmp_path / "other" / "plan.dxf"
    other.parent.mkdir()
    other.write_text(sources[1].read_text().replace("WALLS", "WALLZ"))
    assert main(["ingest", str(root), str(other)]) == 1
    assert "another sha256" in capsys.readouterr().err
    assert main(["ingest", str(root), "--force", str(other)]) == 0
    assert changed_inputs(root) == []


def test_changed_input_warns_on_load_and_stops_run(tmp_path, synthetic_ifc, capsys):
    from bim2osm.extract import Project

    root = tmp_path / "p"
    (root / "work").mkdir(parents=True)
    (root / "project.json").write_text("{}")
    main(["ingest", str(root), str(synthetic_ifc)])
    Project.load(root)
    assert "WARNING" not in capsys.readouterr().err
    with (root / "inputs/ifc/model.ifc").open("ab") as f:
        f.write(b"\n/* edited */\n")
    Project.load(root)
    assert "WARNING input changed: inputs/ifc/model.ifc: sha256" in capsys.readouterr().err
    assert main(["run", str(root), "--to", "F3.1"]) == 1
    assert "stopped: source inputs changed" in capsys.readouterr().out
    (root / "inputs/ifc/model.ifc").unlink()
    assert changed_inputs(root) == ["inputs/ifc/model.ifc: missing"]


def test_missing_source_is_an_error(tmp_path):
    assert main(["ingest", str(tmp_path), str(tmp_path / "nope.ifc")]) == 1
    with pytest.raises(FileNotFoundError):
        from bim2osm.ingest import ingest

        ingest(tmp_path, [tmp_path / "nope.ifc"])


def test_hand_written_sums_relative_to_inputs(tmp_path):
    """An inputs/mep/SHA256SUMS that lists files as reference/mep/<name> (relative to inputs/)."""
    from bim2osm.dwg import sha256

    doc = tmp_path / "inputs/reference/mep/spec.pdf"
    doc.parent.mkdir(parents=True)
    doc.write_bytes(b"%PDF-1.4 spec")
    (tmp_path / "inputs/mep").mkdir()
    (tmp_path / "inputs/mep/SHA256SUMS").write_text(f"{sha256(doc)}  reference/mep/spec.pdf\n")
    assert changed_inputs(tmp_path) == []
    doc.write_bytes(b"%PDF-1.4 other")
    assert [c.split(":")[0] for c in changed_inputs(tmp_path)] == ["inputs/reference/mep/spec.pdf"]


def test_weather_inventory_reads_epw_and_stat(tmp_path):
    """The F0 dossier shows the station, degree-days and the climate zone without reading any plan."""
    from bim2osm.ingest import inspect_weather

    head = ["LOCATION,Testville,-,FIN,SRC-TMYx,012345,62.32,27.91,2.0,83.0"] + ["x"] * 7
    rows = [f"2020,{1 + h // (24 * 31) % 12},1,{h % 24 + 1},0,x,{-5.0 if h < 24 * 200 else 20.0},x" for h in range(24 * 365)]
    epw = tmp_path / "t.epw"
    epw.write_text("\n".join(head + rows))
    w = inspect_weather(epw)
    assert (w["station"], w["wmo"], w["lat"], w["elevation_m"]) == ("Testville", "012345", 62.32, 83.0)
    assert w["hdd18"] == 200 * 23 and w["cdd18"] == 165 * 2 and len(w["monthly_mean"]) == 12
    stat = tmp_path / "t.stat"
    stat.write_text(' - Climate type "Dfb" (K\u00f6ppen classification)**\n - Climate Zone "6A" (ASHRAE Standard 169-2021)\n',
                    encoding="latin-1")
    assert inspect_weather(stat) == {"ashrae_zone": "6A", "ashrae_standard": "169-2021", "koppen": "Dfb"}
