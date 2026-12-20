"""Model report and the clean EnergyPlus baseline (2026-11-19): unused constructions removed, no sizing periods,
ground temperature set; every EnergyPlus warning left is explained; the BEM tables come from the OSM."""

import pytest

openstudio = pytest.importorskip("openstudio")


def _two_rooms(m, z=0.0):
    pts = lambda x0: openstudio.Point3dVector([openstudio.Point3d(x0, 0, z), openstudio.Point3d(x0, 4, z),
                                               openstudio.Point3d(x0 + 4, 4, z), openstudio.Point3d(x0 + 4, 0, z)])
    a = openstudio.model.Space.fromFloorPrint(pts(0), 3.0, m).get()
    b = openstudio.model.Space.fromFloorPrint(pts(4), 3.0, m).get()
    a.matchSurfaces(b)
    for sp in (a, b):
        sp.setThermalZone(openstudio.model.ThermalZone(m))
    return a, b


def test_baseline_clean_removes_unused_constructions_and_sets_ground():
    from bim2osm.schema import baseline_clean

    m = openstudio.model.Model()
    a, _ = _two_rooms(m)
    used = openstudio.model.Construction(m)
    used.setName("used")
    unused = openstudio.model.Construction(m)
    unused.setName("unused")
    for f in a.surfaces():
        f.setConstruction(used)
        if f.surfaceType() == "Floor":
            f.setOutsideBoundaryCondition("Ground")
    r = baseline_clean(m, {})
    names = {c.nameString() for c in m.getConstructionBases()}
    assert "unused" in r["unused_constructions_removed"] and "used" in names
    assert r["ground_temperature_c"] == 18.0
    assert not m.getSimulationControl().runSimulationforSizingPeriods()


def test_known_energyplus_warnings_are_explained():
    from bim2osm.audit import explain_warning

    assert "ground level" in explain_warning("CalcSurfaceCentroid: 15 Surfaces have the Z coordinate < 0.")
    assert "AirBoundary" in explain_warning("CheckUsedConstructions: There are 2 nominally unused constructions")
    assert explain_warning("Something new happened") is None


def test_osm_tables_by_type_boundary_and_orientation():
    from bim2osm.model_report import osm_data

    m = openstudio.model.Model()
    a, b = _two_rooms(m)
    air = openstudio.model.ConstructionAirBoundary(m)
    for f in a.surfaces():
        if f.adjacentSurface().is_initialized():
            f.setConstruction(air)
            f.adjacentSurface().get().setConstruction(air)
    b.setThermalZone(a.thermalZone().get())
    d = osm_data(m)
    assert d["spaces"] == 2 and round(d["area"]) == 32
    assert d["envelope_n"][("Wall", "Air wall")] == 2
    assert round(d["adjacency"][("Wall", "Air wall", "same zone")]) == 12  # each pair once
    assert set(d["wall_or"]) == {"N", "E", "S", "W"} and round(sum(d["wall_or"].values())) == 24 * 3


def test_report_command_is_registered():
    from bim2osm.cli import build_parser

    args = build_parser().parse_args(["model-report", "data/x"])
    assert args.command == "model-report"


def test_top_faces_of_a_pitched_roof_keep_their_slope():
    import numpy as np

    from bim2osm.ifc_openings import top_faces

    # a gable: two slopes 4 x 2 m rising from z 0 at y 0 / y 4 to z 1 at y 2, plus its underside
    v = np.array([[0, 0, 0], [4, 0, 0], [4, 2, 1], [0, 2, 1], [0, 4, 0], [4, 4, 0]], float)
    up = np.array([[0, 1, 2], [0, 2, 3], [3, 2, 5], [3, 5, 4]])
    down = np.array([[0, 2, 1], [0, 4, 1]])
    polys = top_faces([(v, np.vstack([up, down]))])
    zs = sorted({round(p[2], 2) for q in polys for p in q})
    assert len(polys) == 2 and zs == [0.0, 1.0]


def test_members_of_one_device_are_grouped():
    import numpy as np

    from bim2osm.ifc_openings import _clusters

    class El:
        def __init__(self, i):
            self.i, self.Name = i, f"slat {i}"

        def id(self):
            return self.i

    def box(x):
        return [(np.array([[x, 0, 0], [x + 0.05, 0.03, 2]], float), np.zeros((0, 3), int))]
    items = [(El(i), box(0.2 * i)) for i in range(5)] + [(El(9), box(10.0))]
    groups = _clusters(items, 0.3)
    assert sorted(len(g[1]) for g in groups) == [1, 5]


def test_infiltration_only_in_spaces_with_an_exterior_surface():
    from bim2osm.schema import add_infiltration

    m = openstudio.model.Model()
    a, b = _two_rooms(m)
    for f in b.surfaces():
        if f.outsideBoundaryCondition() == "Outdoors":
            f.setOutsideBoundaryCondition("Adiabatic")
    r = add_infiltration(m, {"per_exterior_area_m3_s_m2": 5.6e-5})
    assert r["spaces"] == 1 and len(a.spaceInfiltrationDesignFlowRates()) == 1
    assert not b.spaceInfiltrationDesignFlowRates()


def test_the_report_page_class_draws_headings_flows_and_footers(tmp_path):
    """The report has its own page class: the phase 1 summary's simpler one broke it once (2026-12-15)."""
    from bim2osm.model_report import Doc

    D = Doc("Building", "2026-12-19", "derived by bim2osm", kind="model report")
    D.new_page(cont=False)
    D.y = 60
    D.heading("1", "Summary")
    D.flow("<p>" + "text " * 8000 + "</p>", 7.5)  # longer than a page
    D.footers()
    D.doc.save(str(tmp_path / "r.pdf"))
    assert len(D.doc) >= 2


def test_a_long_table_goes_over_pages_and_is_never_shrunk(tmp_path):
    """A 148-zone table squeezed onto one page printed at 2 to 4 pt: it now runs over pages."""
    from bim2osm.model_report import Doc

    D = Doc("Building", "2026-12-19", "derived by bim2osm", kind="model report")
    D.new_page(cont=False)
    D.y = 60
    D.flow_rows(["Zone", "Spaces"], [[f"TZ-{i}", 1] for i in range(300)], None, {1}, 7)
    D.footers()
    sizes = {round(s["size"], 1) for p in D.doc for b in p.get_text("dict")["blocks"] for line in b.get("lines", [])
             for s in line["spans"] if s["text"].startswith("TZ-")}
    text = "".join(p.get_text() for p in D.doc)
    assert len(D.doc) >= 3 and min(sizes) >= 6.9 and "TZ-0\n" in text and "TZ-299" in text
