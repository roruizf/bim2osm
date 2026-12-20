"""bim2osm.thermal_register: the U and g values the IFC declares, on the synthetic IFC4
(tests/fixtures/synthetic_ifc.py: window U on the occurrence, exterior wall U on two wall types)."""

import csv
import json

import pytest
from fixtures.synthetic_ifc import WALL_U, WINDOW_U

from bim2osm import thermal_register as tr


def _rows(path):
    return {(r["ifc_class"], r["source"], r["value"]): r for r in tr.read(path)}


def _edit(src, dst, change):
    import ifcopenshell

    f = ifcopenshell.open(str(src))
    change(f)
    f.write(str(dst))
    return dst


def test_values_from_the_occurrence_and_from_the_type(synthetic_ifc):
    import ifcopenshell

    rows = _rows(synthetic_ifc)
    assert set(rows) == {("IfcWindow", "occurrence", WINDOW_U), ("IfcWall", "type", WALL_U)}
    win, wall = rows[("IfcWindow", "occurrence", WINDOW_U)], rows[("IfcWall", "type", WALL_U)]
    f = ifcopenshell.open(str(synthetic_ifc))
    assert win["guids"] == f.by_type("IfcWindow")[0].GlobalId and (win["elements"], win["class_total"]) == (1, 1)
    assert win["pset"] == "Pset_WindowCommon" and win["property"] == "ThermalTransmittance" and win["quantity"] == "U"
    walls = f.by_type("IfcWall")
    external = {w.GlobalId for w in walls if w.IsTypedBy}
    assert set(wall["guids"].split()) == external and wall["elements"] == len(external) == wall["external"]
    assert wall["class_total"] == len(walls) and wall["type_names"] == "EXT-A; EXT-B" and wall["types"] == 2
    # no unit assignment for thermal transmittance in the synthetic IFC: W/(m2K), said assumed
    assert {r["unit"] for r in rows.values()} == {"W/(m2K)"} and {r["unit_source"] for r in rows.values()} == {"assumed"}


def test_repeated_flag(synthetic_ifc, tmp_path):
    """One value for every type of a class that declares it (two or more types) -> possible template; a second value in
    the class, or a single carrier, does not flag it."""
    rows = _rows(synthetic_ifc)
    assert rows[("IfcWall", "type", WALL_U)]["possible_template"] == "yes"
    assert "all 2 types" in rows[("IfcWall", "type", WALL_U)]["note"]
    assert rows[("IfcWindow", "occurrence", WINDOW_U)]["possible_template"] == ""

    def one_wall_own_value(f):  # the occurrence wins over its type: the class now has two values
        from ifcopenshell import api

        wall = next(w for w in f.by_type("IfcWall") if w.IsTypedBy)
        pset = api.run("pset.add_pset", f, product=wall, name="Pset_WallCommon")
        api.run("pset.edit_pset", f, pset=pset, properties={"ThermalTransmittance": 0.25})

    rows = _rows(_edit(synthetic_ifc, tmp_path / "own.ifc", one_wall_own_value))
    own, typed = rows[("IfcWall", "occurrence", 0.25)], rows[("IfcWall", "type", WALL_U)]
    assert own["elements"] == 1 and typed["elements"] == 7  # counted once, under the occurrence
    assert own["possible_template"] == typed["possible_template"] == ""


def test_unit_from_the_ifc_and_g_dimensionless(synthetic_ifc, tmp_path):
    def thermal_unit_and_g(f):
        from ifcopenshell import api

        dims = [f.createIfcDerivedUnitElement(f.createIfcSIUnit(None, "MASSUNIT", "KILO", "GRAM"), 1),
                f.createIfcDerivedUnitElement(f.createIfcSIUnit(None, "TIMEUNIT", None, "SECOND"), -3),
                f.createIfcDerivedUnitElement(f.createIfcSIUnit(None, "THERMODYNAMICTEMPERATUREUNIT", None, "KELVIN"), -1)]
        ua = f.by_type("IfcUnitAssignment")[0]
        ua.Units = (*ua.Units, f.createIfcDerivedUnit(dims, "THERMALTRANSMITTANCEUNIT", None))
        win = f.by_type("IfcWindow")[0]
        pset = api.run("pset.add_pset", f, product=win, name="Pset_DoorWindowGlazingType")
        api.run("pset.edit_pset", f, pset=pset, properties={"SolarHeatGainTransmittance": 0.5})

    rows = tr.read(_edit(synthetic_ifc, tmp_path / "units.ifc", thermal_unit_and_g))
    u = [r for r in rows if r["quantity"] == "U"]
    g = [r for r in rows if r["quantity"] == "g"]
    assert u and all((r["unit"], r["unit_source"]) == ("W/(m2K)", "IFC unit assignment") for r in u)
    assert [(r["ifc_class"], r["value"], r["unit"], r["unit_source"]) for r in g] == [
        ("IfcWindow", 0.5, "-", "dimensionless")]


def _project(root, ifc=None):
    from bim2osm.extract import Project

    root.mkdir(parents=True, exist_ok=True)
    cfg = {"name": "t"}
    if ifc is not None:
        (root / "inputs" / "ifc").mkdir(parents=True, exist_ok=True)
        (root / "inputs" / "ifc" / "model.ifc").write_bytes(ifc.read_bytes())
        cfg["ifcplan"] = {"ifc": "inputs/ifc/model.ifc"}
    (root / "project.json").write_text(json.dumps(cfg))
    return Project.load(root)


def _csv(path):
    with path.open(encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


@pytest.mark.parametrize("case", ["empty", "no_ifc", "unreadable"])
def test_nothing_declared_writes_header_and_note(synthetic_ifc, tmp_path, case):
    def strip(f):
        for p in f.by_type("IfcPropertySingleValue"):
            if p.Name == "ThermalTransmittance":
                p.Name = "Other"

    if case == "empty":
        ifc = _edit(synthetic_ifc, tmp_path / "empty.ifc", strip)
    elif case == "unreadable":
        ifc = tmp_path / "bad.ifc"
        ifc.write_text("not an IFC")
    else:
        ifc = None
    got = tr.write(_project(tmp_path / "p", ifc))
    note = {"empty": tr.NOTE_EMPTY, "no_ifc": tr.NOTE_NO_IFC}.get(case, "model.ifc could not be read")
    assert got["rows"] == 0 and got["note"].startswith(note)
    (row,) = _csv(got["csv"])
    assert list(row) == tr.COLUMNS and row["note"] == got["note"] and row["ifc_class"] == "" and row["elements"] == "0"
    assert row["source_file"] == ("model.ifc" if case == "unreadable" else "")
    js = json.loads(got["json"].read_text())
    assert js["rows"] == [] and js["note"] == got["note"]


def test_write_reads_the_project_ifc(synthetic_ifc, tmp_path):
    got = tr.write(_project(tmp_path / "p", synthetic_ifc))
    assert got["rows"] == 2 and got["note"] == ""
    assert got["summary"]["model.ifc"]["IfcWindow ThermalTransmittance"] == {"elements": 1, "class_total": 1, "external": 1,
                                                                             "class_external": 1,
                                                                             "values": [WINDOW_U]}
    rows = _csv(got["csv"])
    assert [r["ifc_class"] for r in rows] == ["IfcWall", "IfcWindow"] and all(r["guids"] for r in rows)
    assert json.loads(got["json"].read_text())["sources"] == ["model.ifc"]


def _add(f, product, pset_name, props):
    from ifcopenshell import api

    pset = api.run("pset.add_pset", f, product=product, name=pset_name)
    api.run("pset.edit_pset", f, pset=pset, properties=props)


def test_one_declaration_per_element_and_normalized_property(synthetic_ifc, tmp_path):
    """Element over type by normalized name; the same value in two sets once; two values in two sets: both, said."""
    def edit(f):
        walls = [w for w in f.by_type("IfcWall") if w.IsTypedBy]
        _add(f, walls[0], "Custom", {"thermal_transmittance": 0.3})  # another spelling: its type does not count
        _add(f, walls[1], "Pset_WallCommon_2", {"ThermalTransmittance": 0.4})
        _add(f, walls[1], "Other", {"ThermalTransmittance": 0.4})  # same value in a second set: once
        win = f.by_type("IfcWindow")[0]
        _add(f, win, "Other", {"ThermalTransmittance": 1.5})  # a second value: two declarations

    rows = tr.read(_edit(synthetic_ifc, tmp_path / "dedup.ifc", edit))
    walls = {(r["source"], r["value"]): r for r in rows if r["ifc_class"] == "IfcWall"}
    assert {k: r["elements"] for k, r in walls.items()} == {("type", WALL_U): 6, ("occurrence", 0.3): 1,
                                                          ("occurrence", 0.4): 1}
    assert walls[("occurrence", 0.4)]["pset"] == "Pset_WallCommon_2"
    wins = [r for r in rows if r["ifc_class"] == "IfcWindow"]
    assert sorted(r["value"] for r in wins) == [WINDOW_U, 1.5] and all(r["elements"] == 1 for r in wins)
    assert all("also declare another value" in r["note"] for r in wins)
    assert not any("another value" in r["note"] for r in walls.values())


def test_types_counted_by_entity(synthetic_ifc, tmp_path):
    """Two types without a name (or with the same name) are two types: the flag still fires."""
    def unnamed(f):
        for t in f.by_type("IfcWallType"):
            t.Name = None

    def same_name(f):
        for t in f.by_type("IfcWallType"):
            t.Name = "EXT"

    for change, names in ((unnamed, "<unnamed IfcWallType #"), (same_name, "EXT")):
        (wall,) = [r for r in tr.read(_edit(synthetic_ifc, tmp_path / "t.ifc", change)) if r["ifc_class"] == "IfcWall"]
        assert wall["types"] == 2 and wall["possible_template"] == "yes" and wall["type_names"].startswith(names)


def test_two_ifcs_and_one_unreadable(synthetic_ifc, tmp_path):
    """The summary is per file (no mixed totals); a file that cannot be read gets its note row, the others stay."""
    project = _project(tmp_path / "p", synthetic_ifc)
    second = project.root / "inputs" / "ifc" / "second.ifc"
    second.write_bytes(synthetic_ifc.read_bytes())
    cfg = {**project.cfg, "ifc_openings": {"source": "inputs/ifc/second.ifc"}}
    (project.root / "project.json").write_text(json.dumps(cfg))
    from bim2osm.extract import Project

    got = tr.write(Project.load(project.root))
    assert set(got["summary"]) == {"model.ifc", "second.ifc"} and got["rows"] == 4
    for by in got["summary"].values():
        assert by["IfcWindow ThermalTransmittance"]["elements"] == by["IfcWindow ThermalTransmittance"]["class_total"] == 1
    second.write_text("not an IFC")
    got = tr.write(Project.load(project.root))
    assert set(got["summary"]) == {"model.ifc"} and got["rows"] == 2 and got["note"].startswith("second.ifc could not")
    rows = _csv(got["csv"])
    assert len(rows) == 3 and rows[-1]["source_file"] == "second.ifc" and rows[-1]["elements"] == "0"


def test_a_file_that_cannot_be_written_never_raises(synthetic_ifc, tmp_path):
    project = _project(tmp_path / "p", synthetic_ifc)
    (project.work / "B" / "thermal-register.csv").mkdir(parents=True)
    got = tr.write(project)
    assert "not written" in got["error"] and got["rows"] == 2 and "csv" not in got


def test_excel_cell_cut_between_guids():
    from bim2osm.deliver import EXCEL_CELL, _fit

    guids = [f"{i:022d}" for i in range(2000)]
    cell = _fit(" ".join(guids), "thermal-register.csv")
    assert len(cell) <= EXCEL_CELL
    head, tail = cell.split(" … ")
    kept = head.split(" ")
    assert kept == guids[:len(kept)] and tail == f"(+{2000 - len(kept)} more, full list in thermal-register.csv)"
    assert _fit("short", "x.csv") == "short"
