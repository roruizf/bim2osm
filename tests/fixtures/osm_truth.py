"""Reference values of an OSM read straight from OpenStudio, for the tests of the 3D viewer: no code shared with it."""

import math


def _centre(vs, t):
    return [sum(getattr(t * v, c)() for v in vs) / len(vs) for c in "xyz"]


def _polygons(m):
    """{name: vertices (1 mm) in the model frame, from the smallest one} of surfaces, subsurfaces and shades."""
    out = {}
    for s in m.getSurfaces():
        out[s.nameString()] = (s.space().get().transformation(), s)
    for s in m.getSubSurfaces():
        out[s.nameString()] = (s.surface().get().space().get().transformation(), s)
    for g in m.getShadingSurfaceGroups():
        for s in g.shadingSurfaces():
            out[s.nameString()] = (g.transformation(), s)
    r = {}
    for n, (t, s) in out.items():
        p = [tuple(round(c, 3) for c in (v.x(), v.y(), v.z())) for v in t * s.vertices()]
        i = p.index(min(p))
        r[n] = tuple(p[i:] + p[:i])
    return r


def truth(osm, previous=None, window=None):
    """osm, previous: paths; window: (storey, sector) of the window to click (default: any)."""
    import openstudio

    read = lambda p: openstudio.model.Model.load(openstudio.path(str(p))).get()
    m = read(osm)
    na = m.getBuilding().northAxis()
    bc, types, story = {}, {}, {}
    of = lambda s: s.space().get().buildingStory().get().nameString()
    for s in m.getSurfaces():
        a = bc.setdefault("Air" if s.isAirWall() else s.outsideBoundaryCondition(), [0, 0.0])
        a[0] += 1
        a[1] += s.grossArea()
        t = types.setdefault(s.surfaceType(), [0, 0.0])
        t[0] += 1
        t[1] += s.grossArea()
        d = story.setdefault(of(s), {"noroof": 0, "intwall": 0, "subs": 0, "z": s.space().get().buildingStory().get().nominalZCoordinate().get()})
        d["noroof"] += s.surfaceType() != "RoofCeiling"
        d["intwall"] += s.surfaceType() == "Wall" and s.outsideBoundaryCondition() == "Surface"
        d["subs"] += len(s.subSurfaces()) if s.surfaceType() != "RoofCeiling" else 0
    az = lambda s: (math.degrees(s.azimuth()) + na) % 360
    sector = lambda s: "NESW"[int(((az(s) + 45) % 360) // 90)]
    walls = [s for s in m.getSurfaces() if s.surfaceType() == "Wall" and s.outsideBoundaryCondition() == "Outdoors"]
    info = lambda s: {"name": s.nameString(), "az": az(s), "sector": sector(s), "c": _centre(s.vertices(), s.space().get().transformation())}
    top = max(story, key=lambda k: story[k]["z"])
    plain = {k: info(max(v, key=lambda s: s.grossArea())) for k in "NESW" if (v := [s for s in walls if sector(s) == k and of(s) == top and not s.subSurfaces()])}
    subs = [x for x in m.getSubSurfaces() if window is None or (of(x.surface().get()), sector(x.surface().get())) == window]
    win = max(subs, key=lambda x: (x.subSurfaceType() == "FixedWindow", x.grossArea()))
    host = win.surface().get()
    iw = max((s for s in m.getSurfaces() if s.surfaceType() == "Wall" and s.adjacentSurface().is_initialized()), key=lambda s: s.grossArea())
    count = lambda sp: len(sp.surfaces()) + sum(len(q.subSurfaces()) for q in sp.surfaces())
    out = {"north": na, "n": [len(m.getSurfaces()), len(m.getSubSurfaces()), len(m.getShadingSurfaces())], "bc": bc, "types": types,
           "sub": sum(x.grossArea() for x in m.getSubSurfaces()), "sh": sum(x.grossArea() for x in m.getShadingSurfaces()), "walls": plain,
           "win": {"name": win.nameString(), "c": _centre(win.vertices(), host.space().get().transformation()), "host": host.nameString(), "sector": sector(host),
                   "wwr": sum(q.grossArea() for q in host.subSurfaces()) / host.grossArea(), "az": az(host)},
           "iw": {"name": iw.nameString(), "partner": iw.adjacentSurface().get().nameString(), "space": iw.space().get().nameString(),
                  "zone": iw.space().get().thermalZone().get().nameString(), "n": count(iw.space().get()), "story": of(iw)},
           "zones": {z.nameString(): sum(count(sp) for sp in z.spaces()) for z in m.getThermalZones()}, "story": story,
           "floor": sum(s.floorArea() for s in m.getSpaces()), "nspaces": len(m.getSpaces())}
    if previous:
        old = read(previous)
        a, b = _polygons(m), _polygons(old)
        sa, sb = set(a.values()), set(b.values())
        out |= {"prev": [len(old.getSurfaces()), len(old.getSubSurfaces()), len(old.getShadingSurfaces())],
                "identical": [n for n, v in a.items() if v in sb], "identical_old": [n for n, v in b.items() if v in sa]}
    return out
