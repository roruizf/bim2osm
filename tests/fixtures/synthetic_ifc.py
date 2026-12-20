"""Synthetic IFC4 for tests: no client data, built with ``ifcopenshell.api``.

Two storeys, millimetre units (as a Revit export), the building turned ROTATION_DEG counter-clockwise in the
IFC world and placed at ORIGIN, TrueNorth TRUE_NORTH_DEG. In the building frame (metres, outer wall faces):

    exterior 16 x 10 m, walls 0.3 m (exterior) and 0.2 m (interior), storey height 3.0 m

    storey L0 (z 0): 01 OFFICE 0.3-7.9 | 02 MEETING 8.1-12.5 | 03 STAIRCASE 12.7-15.7   (y 0.3-9.7)
    storey L1 (z 3): 11 OPEN OFFICE 0.3-12.5                 | 13 STAIRCASE 12.7-15.7

    not rooms: GFA-0 / GFA-1 (area objects over the whole outline), TSTO1 (tenant zone on L0)
    one IfcWindow in the south wall of 01 (x 3-5, sill 0.9, 1.2 m high, Pset_WindowCommon.IsExternal)

    thermal values (bim2osm.thermal_register): the window declares Pset_WindowCommon.ThermalTransmittance
    WINDOW_U on the occurrence; the exterior walls have two types (EXT-A south/north, EXT-B east/west) that both
    declare Pset_WallCommon.ThermalTransmittance WALL_U; interior walls declare nothing. No thermal unit is assigned.

``ROOM_EXCLUDE`` and ``VERTICAL`` are the ``ifcplan`` regexes that separate them. ``project_cfg`` gives a
``project.json`` that runs the whole IFC chain (ifcplan -> normalize -> rooms with IFC seeds -> schema C6
with the IFC window).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

ROTATION_DEG = 20.0
TRUE_NORTH_DEG = 40.0  # true north turned 40 deg from IFC +Y toward -X (as the IFC TrueNorth direction)
ORIGIN = (100.0, 200.0)
SIZE = (16.0, 10.0)
STOREYS = (("L0", 0.0), ("L1", 3.0))
LEVELS = {"N00": "L0", "N01": "L1"}
ROOM_EXCLUDE = r"^(GFA|TSTO)"
VERTICAL = "^STAIRCASE$"
# name, long name, storey, (x0, y0, x1, y1) in the building frame
SPACES = (
    ("01", "OFFICE", "L0", (0.3, 0.3, 7.9, 9.7)),
    ("02", "MEETING", "L0", (8.1, 0.3, 12.5, 9.7)),
    ("03", "STAIRCASE", "L0", (12.7, 0.3, 15.7, 9.7)),
    ("11", "OPEN OFFICE", "L1", (0.3, 0.3, 12.5, 9.7)),
    ("13", "STAIRCASE", "L1", (12.7, 0.3, 15.7, 9.7)),
    ("GFA-0", "GFA", "L0", (0.0, 0.0, 16.0, 10.0)),
    ("GFA-1", "GFA", "L1", (0.0, 0.0, 16.0, 10.0)),
    ("TSTO1", "Tenant zone", "L0", (0.3, 0.3, 15.7, 9.7)),
)
ROOMS = {"N00": ["01", "02", "03"], "N01": ["11", "13"]}  # rooms per level (stairs are vertical elements)
WINDOW = {"storey": "L0", "x": (3.0, 5.0), "sill": 0.9, "height": 1.2}
WINDOW_U = 1.1
WALL_U = 0.17
ROOF = {"z": 6.0, "thickness": 0.3}  # the optional roof over L1 (make_ifc roof=...): top face at +6.3 m


def _frame(x: float, y: float, z: float, along_deg: float = 0.0) -> np.ndarray:
    """Placement of a point of the building frame in the IFC world (SI; the API converts to mm)."""
    a = math.radians(ROTATION_DEG)
    ang = a + math.radians(along_deg)
    m = np.eye(4)
    m[:2, 0] = (math.cos(ang), math.sin(ang))
    m[:2, 1] = (-math.sin(ang), math.cos(ang))
    m[:3, 3] = (ORIGIN[0] + x * math.cos(a) - y * math.sin(a), ORIGIN[1] + x * math.sin(a) + y * math.cos(a), z)
    return m


def make_ifc(path: Path, spaces=SPACES, bounded=(), boundary_class: str = "IfcRelSpaceBoundary",
             elements=(), roof: str | None = None) -> Path:
    """Write the synthetic IFC4 to ``path`` and return it. ``bounded``: names of the spaces that get a space boundary
    (of ``boundary_class``, with one wall); none by default, as an export without boundaries. ``elements``:
    ``(ifc_class, storey, x, y, along_deg, length, thickness[, opening])`` of extra interior elements with a box body
    3.0 m high from the storey floor (an IfcCurtainWall as a glazed partition, an IfcWall piece, an IfcDoor in a gap),
    none by default; ``opening`` = ``(x, y, along_deg, length, thickness)`` of the IfcOpeningElement it fills.
    ``roof``: an IfcRoof over the whole outline at ``ROOF`` (none by default): ``"aggregate"`` = the IfcRoof has no
    body and aggregates one IfcSlab of no predefined type (a Revit IFC2x3 roof); ``"body"`` = the IfcRoof has it;
    ``"auxiliary"`` = as ``"aggregate"`` plus a 'Box' representation of the IfcRoof, 3 m higher (not a body)."""
    import ifcopenshell
    from ifcopenshell import api

    f = api.run("project.create_file", version="IFC4")
    project = api.run("root.create_entity", f, ifc_class="IfcProject", name="Synthetic")
    api.run("unit.assign_unit", f)  # millimetres
    model = api.run("context.add_context", f, context_type="Model")
    body = api.run("context.add_context", f, context_type="Model", context_identifier="Body",
                   target_view="MODEL_VIEW", parent=model)
    n = math.radians(TRUE_NORTH_DEG)
    model.TrueNorth = f.createIfcDirection((-math.sin(n), math.cos(n)))
    site = api.run("root.create_entity", f, ifc_class="IfcSite", name="Site")
    building = api.run("root.create_entity", f, ifc_class="IfcBuilding", name="Building")
    api.run("aggregate.assign_object", f, relating_object=project, products=[site])
    api.run("aggregate.assign_object", f, relating_object=site, products=[building])
    w, d = SIZE
    wall_types = {}
    for tname in ("EXT-A", "EXT-B"):
        wt = api.run("root.create_entity", f, ifc_class="IfcWallType", name=tname)
        tpset = api.run("pset.add_pset", f, product=wt, name="Pset_WallCommon")
        api.run("pset.edit_pset", f, pset=tpset, properties={"ThermalTransmittance": WALL_U})
        wall_types[tname] = wt
    storeys = {}
    for name, z in STOREYS:
        st = api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name=name)
        st.Elevation = z * 1000
        api.run("aggregate.assign_object", f, relating_object=building, products=[st])
        api.run("geometry.edit_object_placement", f, product=st, matrix=_frame(0, 0, z))
        storeys[name] = (st, z)
        # thickness grows to the wall's local +y: inward for this counter-clockwise loop
        walls = [(0, 0, 0, w, 0.3), (w, 0, 90, d, 0.3), (w, d, 180, w, 0.3), (0, d, 270, d, 0.3),
                 (12.7, 0.3, 90, d - 0.6, 0.2)]  # x 12.5-12.7
        if name == "L0":
            walls.append((8.1, 0.3, 90, d - 0.6, 0.2))  # x 7.9-8.1
        for x, y, along, length, thickness in walls:
            wall = api.run("root.create_entity", f, ifc_class="IfcWall")
            rep = api.run("geometry.add_wall_representation", f, context=body, length=length, height=3.0,
                          thickness=thickness)
            api.run("geometry.assign_representation", f, product=wall, representation=rep)
            api.run("geometry.edit_object_placement", f, product=wall, matrix=_frame(x, y, z, along))
            api.run("spatial.assign_container", f, relating_structure=st, products=[wall])
            pset = api.run("pset.add_pset", f, product=wall, name="Pset_WallCommon")
            api.run("pset.edit_pset", f, pset=pset, properties={"IsExternal": thickness > 0.25})
            if thickness > 0.25:
                api.run("type.assign_type", f, related_objects=[wall],
                        relating_type=wall_types["EXT-A" if along in (0, 180) else "EXT-B"])
    for ifc_class, storey, x, y, along, length, thickness, *opening in elements:
        st, z = storeys[storey]
        cw = api.run("root.create_entity", f, ifc_class=ifc_class, name=f"Extra {ifc_class}")
        rep = api.run("geometry.add_wall_representation", f, context=body, length=length, height=3.0,
                      thickness=thickness)
        api.run("geometry.assign_representation", f, product=cw, representation=rep)
        api.run("geometry.edit_object_placement", f, product=cw, matrix=_frame(x, y, z, along))
        api.run("spatial.assign_container", f, relating_structure=st, products=[cw])
        if opening:  # the IfcOpeningElement the element fills (IfcRelFillsElement), 2.1 m high
            ox, oy, oalong, olength, othickness = opening[0]
            op = api.run("root.create_entity", f, ifc_class="IfcOpeningElement", name="Door opening")
            rep = api.run("geometry.add_wall_representation", f, context=body, length=olength, height=2.1,
                          thickness=othickness)
            api.run("geometry.assign_representation", f, product=op, representation=rep)
            api.run("geometry.edit_object_placement", f, product=op, matrix=_frame(ox, oy, z, oalong))
            f.create_entity("IfcRelFillsElement", GlobalId=ifcopenshell.guid.new(), RelatingOpeningElement=op,
                            RelatedBuildingElement=cw)
    for sname, lname, storey, (x0, y0, x1, y1) in spaces:
        st, z = storeys[storey]
        sp = api.run("root.create_entity", f, ifc_class="IfcSpace", name=sname)
        sp.LongName = lname
        prof = f.createIfcRectangleProfileDef("AREA", None, None, (x1 - x0) * 1000, (y1 - y0) * 1000)
        rep = api.run("geometry.add_profile_representation", f, context=body, profile=prof, depth=2.8)
        api.run("geometry.assign_representation", f, product=sp, representation=rep)
        api.run("geometry.edit_object_placement", f, product=sp, matrix=_frame((x0 + x1) / 2, (y0 + y1) / 2, z))
        api.run("aggregate.assign_object", f, relating_object=st, products=[sp])
        if sname in bounded:
            f.create_entity(boundary_class, GlobalId=ifcopenshell.guid.new(), RelatingSpace=sp,
                            RelatedBuildingElement=wall, PhysicalOrVirtualBoundary="PHYSICAL",
                            InternalOrExternalBoundary="INTERNAL")
    if roof:
        st, _ = storeys[STOREYS[-1][0]]
        rf = api.run("root.create_entity", f, ifc_class="IfcRoof", name="Roof")
        api.run("spatial.assign_container", f, relating_structure=st, products=[rf])
        body_of = rf
        if roof in ("aggregate", "auxiliary"):
            body_of = api.run("root.create_entity", f, ifc_class="IfcSlab", name="Roof slab")
            api.run("aggregate.assign_object", f, relating_object=rf, products=[body_of])
        if roof == "auxiliary":  # a bounding box of the roof, placed 3 m too high: never the top storey height
            box = api.run("geometry.add_wall_representation", f, context=body, length=w, height=1.0, thickness=d)
            box.RepresentationIdentifier = "Box"
            api.run("geometry.assign_representation", f, product=rf, representation=box)
            api.run("geometry.edit_object_placement", f, product=rf, matrix=_frame(0, 0, ROOF["z"] + 3.0))
        rep = api.run("geometry.add_wall_representation", f, context=body, length=w, height=ROOF["thickness"],
                      thickness=d)  # a box w x d (thickness grows to the local +y), ROOF thickness high
        api.run("geometry.assign_representation", f, product=body_of, representation=rep)
        api.run("geometry.edit_object_placement", f, product=body_of, matrix=_frame(0, 0, ROOF["z"]))
    st, z = storeys[WINDOW["storey"]]
    (x0, x1), sill, height = WINDOW["x"], WINDOW["sill"], WINDOW["height"]
    win = api.run("root.create_entity", f, ifc_class="IfcWindow", name="External window")
    rep = api.run("geometry.add_wall_representation", f, context=body, length=x1 - x0, height=height, thickness=0.3)
    api.run("geometry.assign_representation", f, product=win, representation=rep)
    api.run("geometry.edit_object_placement", f, product=win, matrix=_frame(x0, 0.0, z + sill))
    api.run("spatial.assign_container", f, relating_structure=st, products=[win])
    pset = api.run("pset.add_pset", f, product=win, name="Pset_WindowCommon")
    api.run("pset.edit_pset", f, pset=pset, properties={"IsExternal": True, "ThermalTransmittance": WINDOW_U})
    path.parent.mkdir(parents=True, exist_ok=True)
    f.write(str(path))
    return path


def project_cfg(ifc_rel: str, sha256: str) -> dict:
    """``project.json`` for the whole IFC chain on the synthetic model."""
    return {
        "name": "synthetic-ifc",
        "compile_step": "C6",
        "ifcplan": {"ifc": ifc_rel, "ifc_sha256": sha256, "levels": dict(LEVELS), "cut_m": 1.2, "scale": 100,
                    "rotation_deg": None, "room_exclude": ROOM_EXCLUDE, "vertical": VERTICAL, "threads": 1},
        "rooms": {"widths": [0.5], "seeds": "ifc_spaces"},
        "ifc_openings": {"rules": [{"ifc_class": "IfcWindow", "include_regex": [".*"], "host": "wall",
                                    "subsurface_type": "FixedWindow", "external_only": True}]},
    }


def run_to_rooms(root: Path) -> None:
    """Take a ``project_cfg`` project through ifcplan, normalize, schema C1 and the rooms proposal of every level
    (the state the F2.2 rooms editor starts from). The top storey height is the hand decision of a real case."""
    import json

    from bim2osm import ifcplan, pdfplan, rooms
    from bim2osm.extract import Project
    from bim2osm.schema import build

    ifcplan.build(Project.load(root))
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(levels=[{"name": lv, "height": 3.0} for lv in LEVELS], heights=dict.fromkeys(LEVELS, 3.0),
               compile_step="C1")
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    pdfplan.extract(Project.load(root))
    build(Project.load(root))
    for lv in LEVELS:
        rooms.write(Project.load(root), lv)


def run_to_outlines(root: Path) -> None:
    """A format 1 project with F0 and F1.1 approved and stage B drawn: the state the F2.1 editor starts from."""
    import json

    from bim2osm import ifcplan, package, pdfplan
    from bim2osm.extract import Project
    from bim2osm.layout import Layout
    from bim2osm.schema import build

    cfg = json.loads((root / "project.json").read_text())
    (root / "project.json").write_text(json.dumps({**cfg, "layout": 1}, indent=2))
    ifcplan.build(Project.load(root))
    cfg = json.loads((root / "project.json").read_text())
    cfg.update(levels=[{"name": lv, "height": 3.0} for lv in LEVELS], heights=dict.fromkeys(LEVELS, 3.0), compile_step="C1")
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    pdfplan.extract(Project.load(root))
    build(Project.load(root))
    gate = {"date": "2026-01-01", "disposition": "approved", "revision": "r1", "hashes": {}}
    package.write_state(Layout(root), {"project": root.name, "layout": 1, "gates": {"F0": gate, "F1.1": gate}})
