"""The same project and code give the same building.osm, byte for byte, in separate processes: handles,
order of the objects, pieces of split floors, opening numbers and tree crowns depend on the building only."""

import json
import os
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from shapely.geometry import box

import bim2osm

openstudio = pytest.importorskip("openstudio")

SRC = Path(bim2osm.__file__).resolve().parents[1]  # the code under test, also when PYTHONPATH points to another one
TEXTS = ("building.osm", "levels.json", "openings-source.csv", "openings-source.json", "shading-source.json")
HANDLE = re.compile(r"\{[0-9a-f-]{36}\}")


def _compile(root: Path, seed: int) -> dict[str, bytes]:
    """`bim2osm schema` in its own process, with its own hash seed and its own (empty) IFC inventory cache."""
    env = {**os.environ, "PYTHONHASHSEED": str(seed), "PYTHONPATH": str(SRC), "HOME": str(root.parent / f"home-{seed}")}
    r = subprocess.run([sys.executable, "-m", "bim2osm.cli", "schema", str(root)], check=False, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    b = root / "work" / "B"
    return {n: (b / n).read_bytes() for n in TEXTS if (b / n).exists()}


def _twice(root: Path, tmp_path: Path) -> list[dict[str, bytes]]:
    """Two copies of a project (other folders, same name), each compiled from scratch."""
    got = []
    for seed in (1, 2):
        copy = tmp_path / f"run-{seed}" / root.name
        shutil.copytree(root, copy)
        got.append(_compile(copy, seed))
    return got


def _plan_project(root: Path) -> Path:
    """Two storeys without an IFC: a hall round a lift, a U-shaped hall over it, six windows and a door on one side."""
    import ezdxf

    ring = lambda p: [list(c) for c in p.exterior.coords[:-1]]
    out = root / "work" / "B"
    out.mkdir(parents=True)
    (root / "work" / "A").mkdir()
    level = {"outline": ring(box(0, 0, 20, 10)), "inside_faces": [], "separate_faces": []}
    (root / "work" / "A" / "levels.json").write_text(json.dumps({"N00": level, "N01": level}))
    rooms = {"N00": [box(0, 0, 20, 10), box(8, 4, 10, 6)],  # the lift cuts a hole into the hall
             "N01": [box(0, 0, 20, 10).difference(box(6, 4, 12, 10)), box(6, 4, 12, 10)]}
    for lv, polys in rooms.items():
        doc = ezdxf.new()
        for k, p in enumerate(polys, 1):
            x, y = p.representative_point().coords[0]
            if lv == "N00" and k == 1:
                x, y = 1, 1
            doc.modelspace().add_lwpolyline(ring(p), close=True, dxfattribs={"layer": "B2O_ROOMS"})
            doc.modelspace().add_text(f"{lv}_R{k:02d}", dxfattribs={"layer": "B2O_ROOMS"}).set_placement((x, y))
        doc.saveas(out / f"{lv}-rooms.dxf")
        (out / f"{lv}-openings.json").write_text(json.dumps({
            "glazed_runs": [[k * 3.0 + 10, k * 3.0 + 12] for k in range(6)], "doors": [[0.5, 1.5]],
            "window": {"sill": 1.0, "head": 2.4}, "door": {"head": 2.1}}))
    (root / "project.json").write_text(json.dumps({
        "levels": [{"name": "N00", "height": 3.0}, {"name": "N01", "height": 3.0}], "base_floor": "N00",
        "compile_step": "C6", "infiltration": {"per_exterior_area_m3_s_m2": 5e-5}}))
    return root


def test_two_compiles_give_the_same_bytes(tmp_path):
    a, b = _twice(_plan_project(tmp_path / "plan"), tmp_path)
    assert a == b
    osm = openstudio.model.Model.load(openstudio.path(str(tmp_path / "run-1" / "plan" / "work" / "B" / "building.osm"))).get()
    assert len(osm.getSpaces()) == 4 and len(osm.getSubSurfaces()) == 16
    assert str(tmp_path).encode() not in a["building.osm"]


def test_two_compiles_of_an_ifc_give_the_same_bytes(synthetic_ifc_project, tmp_path):
    """IFC openings (inventory) and shades, one of them a tree; the second compile finds the levels.json of another
    building in its folder, which must not turn the tree."""
    from fixtures.synthetic_ifc import run_to_rooms

    root = synthetic_ifc_project
    run_to_rooms(root)
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(compile_step="C6", base_floor="N00")
    cfg["ifc_openings"]["method"] = "inventory"
    cfg["ifc_shading"] = {"rules": [{"ifc_class": "IfcWindow", "kind": "tree", "transmittance": 0.5},
                                    {"ifc_class": "IfcWall", "kind": "screen", "external_only": True}]}
    (root / "project.json").write_text(json.dumps(cfg))
    copies = [tmp_path / f"run-{k}" / root.name for k in (1, 2, 3)]
    for c in copies:
        shutil.copytree(root, c)
    old = json.loads((copies[1] / "work" / "B" / "levels.json").read_text())
    old["envelopes"] = {k: [[x - 80, y + 90] for x, y in ring] for k, ring in old["envelopes"].items()}
    (copies[1] / "work" / "B" / "levels.json").write_text(json.dumps(old))
    (copies[2] / "work" / "B" / "levels.json").unlink()
    a, b, c = (_compile(p, seed) for seed, p in enumerate(copies, 1))
    assert a == b == c and set(a) == set(TEXTS)
    assert b"-tree-1," in a["building.osm"]  # one face per shade: EnergyPlus mirrors it and b"_FixedWindow_1," in a["building.osm"]


def test_the_crown_of_a_tree_faces_the_centre_it_is_given(synthetic_ifc_project):
    from fixtures.synthetic_ifc import run_to_rooms

    from bim2osm.extract import Project
    from bim2osm.ifc_openings import shading

    run_to_rooms(synthetic_ifc_project)  # leaves a levels.json: an earlier compile, not read
    cfg = json.loads((synthetic_ifc_project / "project.json").read_text())
    cfg["ifc_shading"] = {"rules": [{"ifc_class": "IfcWindow", "kind": "tree"}]}  # any element does as the tree
    (synthetic_ifc_project / "project.json").write_text(json.dumps(cfg))
    for centre in ((50.0, 0.0), (0.0, -70.0)):
        (rec,) = shading(Project.load(synthetic_ifc_project), centre)
        (x0, y0, _), _, (x1, y1, _), _ = rec["polygons"][0]
        to = (centre[0] - (x0 + x1) / 2, centre[1] - (y0 + y1) / 2)
        assert abs((x1 - x0) * to[0] + (y1 - y0) * to[1]) < 1e-6  # the panel stands across the line to the centre


# ------------------------------------------------------------------------------------------- numbers of the openings

def _p(*pts):
    return openstudio.Point3dVector([openstudio.Point3d(*p) for p in pts])


def _box_with_openings(order: list[int]):
    """A 10 x 8 x 4 m space; per facade two stacked windows on the left, one on the right and a door, three skylights;
    created in the given order."""
    m = openstudio.model.Model()
    sp = openstudio.model.Space.fromFloorPrint(_p((0, 0, 0), (0, 8, 0), (10, 8, 0), (10, 0, 0)), 4.0, m).get()
    sp.setName("S")
    face = {}
    for s in sp.surfaces():
        n = s.outwardNormal()
        key = "roof" if n.z() > 0.9 else "floor" if n.z() < -0.9 else "south" if n.y() < -0.9 else "north" if n.y() > 0.9 else \
            "east" if n.x() > 0.9 else "west"
        s.setName(f"S_{key}")
        face[key] = s
    wall = lambda f: lambda a, b, z0, z1: _p(f(a, z1), f(a, z0), f(b, z0), f(b, z1))
    south, north = wall(lambda u, z: (u, 0, z)), wall(lambda u, z: (10 - u, 8, z))  # u: left to right from outside
    east, west = wall(lambda u, z: (10, u, z)), wall(lambda u, z: (0, 8 - u, z))
    made = []  # (surface, type, vertices, its number)
    for key, q in (("south", south), ("north", north), ("east", east), ("west", west)):
        made += [(key, "FixedWindow", q(1, 2, 0.5, 1.5), 1), (key, "FixedWindow", q(1, 2, 2, 3), 2),
                 (key, "FixedWindow", q(5, 6, 0.5, 1.5), 3), (key, "Door", q(3, 4, 0.1, 2.1), 1)]
    made += [("roof", "Skylight", _p((x, y, 4), (x + 1, y, 4), (x + 1, y + 1, 4), (x, y + 1, 4)), n)
             for n, (x, y) in enumerate(((1, 2), (1, 5), (6, 1)), 1)]
    want = {}
    for i in order:
        key, kind, pts, n = made[i]
        sub = openstudio.model.SubSurface(pts, m)
        sub.setSurface(face[key])
        sub.setSubSurfaceType(kind)
        want[str(sub.handle())] = f"S_{key}_{kind}_{n}"
    return m, want


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_openings_are_numbered_left_to_right_then_up(seed):
    from bim2osm.naming import number_subsurfaces

    order = list(range(19))
    random.Random(seed).shuffle(order)
    m, want = _box_with_openings(order)
    number_subsurfaces(m)
    assert {str(s.handle()): s.nameString() for s in m.getSubSurfaces()} == want


# ------------------------------------------------------------------------------------------- pieces of a split floor

def test_a_split_floor_has_the_same_pieces_whatever_comes_first():
    """A room round a hole, with a slit: the floor and the ceiling under it start their rings elsewhere, and cutting
    from one or the other gives other pieces. They are always cut from the floor."""
    from bim2osm.schema import split_slit_surfaces

    ring = [(0, 15), (0, 13), (12, 13), (18, 13), (21, 13), (21, 7), (18, 7), (18, 13), (12, 13), (12, 7), (0, 7), (0, 0),
            (24, 0), (24, 19), (12.3, 19), (12.3, 15)]
    got = []
    for names in (("Floor", "RoofCeiling"), ("RoofCeiling", "Floor")):  # the model lists the last one made first
        m = openstudio.model.Model()
        made = {}
        for kind in names:
            sp = openstudio.model.Space(m)
            sp.setName(f"space of {kind}")
            s = openstudio.model.Surface(_p(*((x, y, 3.0) for x, y in (ring if kind == "RoofCeiling" else ring[::-1]))), m)
            s.setName(kind)
            s.setSpace(sp)
            s.setSurfaceType(kind)
            made[kind] = s
        made["Floor"].setAdjacentSurface(made["RoofCeiling"])
        assert split_slit_surfaces(m) == 1
        got.append(sorted((s.nameString(), [(v.x(), v.y()) for v in s.vertices()]) for s in m.getSurfaces()))
    assert got[0] == got[1]


# ------------------------------------------------------------------------------------------- the file

def _model():
    """Named objects, objects without a name, and several of these on one object (the port lists of a zone)."""
    m = openstudio.model.Model()
    m.getBuilding()
    m.getSimulationControl()
    for k in range(3):
        sp = openstudio.model.Space.fromFloorPrint(_p((9 * k, 0, 0), (9 * k, 5, 0), (9 * k + 8, 5, 0), (9 * k + 8, 0, 0)), 3.0, m).get()
        sp.setName(f"Space {k}")
        for s in sp.surfaces():
            s.setName(f"{k} {s.surfaceType()} {round(s.azimuth(), 2)}")
            s.additionalProperties().setFeature("facade", k)
        z = openstudio.model.ThermalZone(m)
        z.setName(f"Zone {k}")
        z.sizingZone()
        sp.setThermalZone(z)
    return m


def test_the_file_does_not_depend_on_handles_or_order(tmp_path):
    from bim2osm import stable_osm

    texts = []
    for k in range(3):
        m = _model()
        stable_osm.save(m, tmp_path / f"{k}.osm")
        texts.append((tmp_path / f"{k}.osm").read_text())
        blocks = str(m).strip().split("\n\n")
        random.Random(k).shuffle(blocks)
        assert stable_osm.stable_text("\n\n".join(blocks)) == texts[0]
    assert texts[0] == texts[1] == texts[2]
    assert stable_osm.stable_text(texts[0]) == texts[0]  # writing it again changes nothing


def test_the_file_is_the_same_model(tmp_path):
    from bim2osm import stable_osm

    m = _model()
    stable_osm.save(m, tmp_path / "a.osm")
    text = (tmp_path / "a.osm").read_text()
    blocks = text.strip().split("\n\n")
    handles = [HANDLE.search(b).group() for b in blocks]
    assert len(blocks) == m.numObjects() + 1 and len(set(handles)) == len(handles)  # + OS:Version
    assert set(HANDLE.findall(text)) == set(handles)  # this model holds no uuid as data: each one is a handle
    back = openstudio.model.Model.load(openstudio.path(str(tmp_path / "a.osm"))).get()
    for sp in back.getSpaces():
        k = sp.nameString().split()[-1]
        assert sp.thermalZone().get().nameString() == f"Zone {k}" and len(sp.surfaces()) == 6
        assert all(s.nameString().startswith(k) and s.additionalProperties().getFeatureAsInteger("facade").get() == int(k)
                   for s in sp.surfaces())
        ports = sp.thermalZone().get().to_ThermalZone().get()
        assert ports.sizingZone().thermalZone().nameString() == f"Zone {k}"


def test_a_random_name_becomes_stable(tmp_path):
    """With fast naming (the Honeybee translator) OpenStudio names an object with a random uuid."""
    from bim2osm import stable_osm

    texts = []
    for k in range(2):
        m = openstudio.model.Model()
        m.setFastNaming(True)
        c = openstudio.model.Construction(m)
        c.setName("Roof")
        c.setLayers(openstudio.model.MaterialVector([openstudio.model.StandardOpaqueMaterial(m) for _ in range(2)]))
        stable_osm.save(m, tmp_path / "a.osm")
        texts.append((tmp_path / "a.osm").read_text())
        back = openstudio.model.Model.load(openstudio.path(str(tmp_path / "a.osm"))).get()
        names = [x.nameString() for x in back.getConstructionByName("Roof").get().layers()]
        assert len(set(names)) == 2
    assert texts[0] == texts[1]


def test_the_inventory_keeps_one_order_whatever_the_cache_holds():
    from bim2osm.envelope_check import _in_order

    els = [{"source": s, "id": i} for s, i in (("main.ifc", 3), ("main.ifc", 1), ("site.ifc", 2), ("site.ifc", 1))]
    want = [("main.ifc", 1), ("main.ifc", 3), ("site.ifc", 1), ("site.ifc", 2)]
    assert [(e["source"], e["id"]) for e in _in_order(els)] == want


def test_a_uuid_that_is_data_stays(tmp_path):
    """Only handles and random names are rewritten: a uuid stored as a value is data."""
    from bim2osm import stable_osm

    data = "{12345678-1234-1234-1234-123456789abc}"
    m = _model()
    s = m.getSpaces()[0].surfaces()[0]
    s.additionalProperties().setFeature("source id", data)
    stable_osm.save(m, tmp_path / "a.osm")
    assert stable_osm.stable_text((tmp_path / "a.osm").read_text()) == (tmp_path / "a.osm").read_text()
    back = openstudio.model.Model.load(openstudio.path(str(tmp_path / "a.osm"))).get()
    got = back.getSurfaceByName(s.nameString()).get().additionalProperties().getFeatureAsString("source id")
    assert got.get() == data
