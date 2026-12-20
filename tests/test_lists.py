"""D19 C6 + lists: workbook stories/codes (base floor = 0), space types, toolkit surface names, CSV lists."""

import csv
import json

import ezdxf
from shapely.geometry import box

from bim2osm import lists
from bim2osm.extract import Project
from bim2osm.schema import build


def _ring(poly):
    return [list(c) for c in poly.exterior.coords[:-1]]


def _project(tmp_path):
    levels = {n: {"outline": _ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []}
              for n in ("B1", "L1", "L2")}
    (tmp_path / "work" / "A").mkdir(parents=True)
    (tmp_path / "work" / "A" / "levels.json").write_text(json.dumps(levels))
    out = tmp_path / "work" / "B"
    out.mkdir(parents=True)
    rooms = {"B1": {"B1_R01": box(0, 0, 20, 10)},
             "L1": {"L1_R01": box(0, 0, 3, 4), "L1_R02": box(0, 4, 3, 10), "L1_R03": box(3, 0, 20, 10)},
             "L2": {"L2_R01": box(0, 0, 20, 10)}}
    for lv, rs in rooms.items():
        doc = ezdxf.new()
        msp = doc.modelspace()
        for name, b in rs.items():
            msp.add_lwpolyline(list(b.exterior.coords)[:-1], close=True, dxfattribs={"layer": "B2O_ROOMS"})
            msp.add_text(name, dxfattribs={"layer": "B2O_ROOMS"}).set_placement((b.bounds[0] + 0.5, b.bounds[1] + 0.5))
        doc.saveas(out / f"{lv}-rooms.dxf")
    return Project(root=tmp_path, cfg={
        "levels": [{"name": "B1", "height": 4.0}, {"name": "L1", "height": 3.0}, {"name": "L2", "height": 3.0}],
        "base_floor": "L1", "compile_step": "C6", "space_types": {"names": {"L1_R03": "Open Office"}}})


def test_c6_names_stories_and_space_types(tmp_path):
    osm = build(_project(tmp_path))["osm"]
    assert sorted(s.nameString() for s in osm.getBuildingStorys()) == ["N00", "N01", "NS1"]
    names = sorted(s.nameString() for s in osm.getSpaces())
    assert names == ["0.01-Room", "0.02-Room", "0.03-OpenOffice", "1.01-LargeRoom", "S1.01-Parking"]
    sp = osm.getSpaceByName("0.02-Room").get()
    assert sp.buildingStory().get().nameString() == "N00" and sp.spaceType().get().nameString() == "Room"
    assert sp.thermalZone().get().nameString() == "TZ-0.02-Room"
    assert osm.getSpaceByName("0.03-OpenOffice").get().spaceType().get().nameString() == "Corridor"
    assert sp.spaceType().get().renderingColor().is_initialized()
    surfaces = {s.nameString() for s in sp.surfaces()}
    assert "0.02-Room_Wall_0.01-Room_1" in surfaces and "0.02-Room_Floor_S1.01-Parking_1" in surfaces


def test_lists_from_c6(tmp_path, monkeypatch):
    project = _project(tmp_path)
    build(project)
    monkeypatch.setattr(lists, "plan_free", lambda project, level, region: region.buffer(-0.1))  # no PDF here
    r = lists.write(project)
    t = r["tables"]
    assert [row["Code"] for row in t["rooms"]] == ["S1.01", "0.01", "0.02", "0.03", "1.01"]
    assert t["rooms"][3]["Name"] == "Open Office" and t["rooms"][3]["Space"] == "0.03-OpenOffice"
    assert [row["Story"] for row in t["spaces"]] == ["NS1", "N00", "N00", "N00", "N01"]
    assert t["spaces"][0]["Thermal Zone"] == "TZ-S1.01-Parking" and t["spaces"][0]["Volume {m3}"] == 800.0
    assert t["rooms"][1]["Plan Net (m²)"] < t["rooms"][1]["Surface (m²)"] == 12.0
    walls = [s for s in t["surfaces"] if s["Type"] == "Wall" and s["Boundary"] == "Outdoors"]
    assert {s["Orientation"] for s in walls} == {"N", "E", "S", "W"}
    floors = [s for s in t["surfaces"] if s["Type"] == "Floor"]
    assert round(sum(s["Gross Area {m2}"] for s in floors), 2) == 600.0
    inner = [s for s in floors if s["Boundary"] == "Surface"]
    assert inner and all(s["Adjacent Space"] for s in inner)
    with r["paths"]["rooms"].open(encoding="utf-8-sig") as f:
        head = next(csv.reader(f))
        assert head[:7] == lists.ROOM_COLS[:7]
    # the integrated room id is used inside (programme check, CLI summary), never delivered (2026-11-26)
    assert head == lists.ROOM_COLS and "Plan Room" not in head and lists.ROOM_KEY not in head
    assert all(row[lists.ROOM_KEY] for row in t["rooms"]) and not any(row[lists.ROOM_KEY] in r["paths"]["rooms"].read_text()
                                                                        for row in t["rooms"] if "_" in row[lists.ROOM_KEY])


def test_sheets_and_report_from_c6(tmp_path, monkeypatch):
    import pymupdf

    from bim2osm import audit, report, sheets

    project = _project(tmp_path)
    osm = build(project)["osm"]
    monkeypatch.setattr(lists, "plan_free", lambda project, level, region: region.buffer(-0.1))
    lists.write(project)
    audit.write(audit.audit(osm, None, tmp_path / "sim", require_g1=False), tmp_path / "work" / "B")
    r = sheets.write(project)
    assert [p.name for p in r["pngs"]] == ["01-site.png", "02-N01.png", "03-N00.png", "04-NS1.png",
                                           "05-facades.png", "06-summary.png"]
    assert len(pymupdf.open(r["pdf"])) == 6
    md = report.write(project)["md"].read_text()
    assert "Geometry audit: **APPROVED**" in md and "| NS1 | -4.00 |" in md and "## 5. Assumptions" in md


def test_c6_groups_zones_by_use_and_orientation(tmp_path):
    project = _project(tmp_path)
    project.cfg["zones"] = {"group": ["Room"]}
    osm = build(project)["osm"]
    zones = {z.nameString(): sorted(s.nameString() for s in z.spaces()) for z in osm.getThermalZones()}
    # 0.01 and 0.02 are both Room, share a wall and both face west: one zone, its volume left to EnergyPlus
    assert zones["TZ-0.01-0.02-Room"] == ["0.01-Room", "0.02-Room"]
    assert not osm.getThermalZoneByName("TZ-0.01-0.02-Room").get().volume().is_initialized()
    assert len(zones) == 4
