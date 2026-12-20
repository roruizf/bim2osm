"""Thermal zones by attributes (bim2osm.zoning, modeller 2026-12-18): contiguity, one type per zone, units, vertical
volumes, missing data never grouped, proposals only, names; space names without the IFC number."""

from types import SimpleNamespace

from shapely.geometry import box

from bim2osm import zoning
from bim2osm.naming import space_label


def _space(name, neighbours):
    surfs = [SimpleNamespace(adjacentSurface=lambda n=n: _opt(SimpleNamespace(space=lambda n=n: _opt(_named(n)))))
             for n in neighbours]
    return SimpleNamespace(nameString=lambda: name, surfaces=lambda: surfs)


def _opt(x):
    return SimpleNamespace(is_initialized=lambda: x is not None, get=lambda: x)


def _named(n):
    return SimpleNamespace(nameString=lambda: n)


def _attrs(code, storey="N01", t="Open office", unit="U1", volume="", x=0.0, **kw):
    a = {"space": f"{code}-{zoning.camel(t)}", "code": code, "storey": storey, "unit": unit, "space_type": t,
         "operating_area": "Offices", "condition": "conditioned", "loads": zoning.LOADS.get(t, "?"),
         "system": "supply air + radiant panel", "orientation": "S", "volume": volume, "area": 10.0,
         "fp": box(x, 0, x + 1, 1)}
    a.update(kw)
    return a


def _osm(adj):
    return SimpleNamespace(getSpaces=lambda: [_space(n, ns) for n, ns in adj.items()])


def _project(**zones):
    return SimpleNamespace(cfg={"zones": zones})


def _run(attrs, pairs, **zones):
    adj = {a["space"]: [] for a in attrs}
    for i, j in pairs:
        adj[attrs[i]["space"]].append(attrs[j]["space"])
        adj[attrs[j]["space"]].append(attrs[i]["space"])
    return zoning.group(_project(**zones), _osm(adj), attrs)


def test_contiguous_equal_spaces_share_a_zone_named_by_codes_and_type():
    zones, props, qs = _run([_attrs("1.20"), _attrs("1.21", x=1)], [(0, 1)])
    assert [z["zone"] for z in zones] == ["TZ-1.20-21-OpenOffice"]
    assert not props and not qs


def test_not_contiguous_never_joined():
    zones, _, _ = _run([_attrs("1.20"), _attrs("1.21", x=5)], [])
    assert len(zones) == 2


def test_a_zone_never_crosses_a_unit():
    zones, _, _ = _run([_attrs("1.20", unit="TSTO1"), _attrs("1.25", unit="TSTO2", x=1)], [(0, 1)])
    assert sorted(z["zone"] for z in zones) == ["TZ-1.20-OpenOffice", "TZ-1.25-OpenOffice"]


def test_one_type_per_zone_and_the_neighbour_is_only_a_proposal():
    a = [_attrs("2.07", t="Enclosed office"), _attrs("2.08", t="Break room", x=1)]
    zones, props, _ = _run(a, [(0, 1)])
    assert len(zones) == 2
    assert props and set(props[0]["zones"]) == {"TZ-2.07-EnclosedOffice", "TZ-2.08-BreakRoom"}
    zones, _, _ = _run(a, [(0, 1)], merge=[{"spaces": ["2.07", "2.08"], "why": "modeller OK"}])
    assert len(zones) == 1 and "joined by the modeller" in zones[0]["why"]
    zones, props, _ = _run(a, [(0, 1)], keep_apart=[{"spaces": ["2.07", "2.08"], "why": "decided apart"}])
    assert len(zones) == 2 and not props


def test_a_missing_attribute_is_never_a_value():
    a = [_attrs("3.01", condition="?"), _attrs("3.02", condition="?", x=1)]
    zones, _, qs = _run(a, [(0, 1)])
    assert len(zones) == 2
    assert [q["space"] for q in qs] == [a[0]["space"], a[1]["space"]]
    assert all("NOT GROUPED" in z["why"] for z in zones)


def test_a_vertical_volume_is_one_zone_over_its_storeys():
    a = [_attrs(c, storey=s, t="Lift", volume="Lift shaft A", unit="common area") for c, s in
         (("S1.01", "NS1"), ("0.01", "N00"), ("1.01", "N01"))]
    zones, _, _ = _run(a, [])
    assert [z["zone"] for z in zones] == ["TZ-S1.01-0.01-1.01-Lift"]
    assert "one air volume over 3 storeys" in zones[0]["why"]


def test_condition_from_the_hvac_design():
    base = {"envelope": "inside", "in_heated": True, "programme_system": ""}
    air = lambda **k: {"supply": set(), "extract": set(), "emitters": {}, "heats": False, "cools": False, **k}
    assert zoning._condition({**base, "air": air(supply={"301"}, emitters={"radiant panel": 2}, heats=True)}, True) == (
        "conditioned", "supply air + radiant panel")
    assert zoning._condition({**base, "air": air(extract={"310"})}, True) == ("indirectly conditioned", "extract only")
    assert zoning._condition({**base, "in_heated": False, "air": air()}, True) == ("unconditioned", "none")
    assert zoning._condition({**base, "envelope": "outside", "air": air()}, True)[0] == "outside envelope"
    assert zoning._condition({**base, "programme_system": "not_stated", "air": air()}, False) == ("?", "?")


def test_space_names_camel_case_without_the_ifc_number():
    assert space_label("Office 3301") == "Office"
    assert space_label("WC / accessible 2206") == "WCAccessible"
    assert space_label("Open office") == "OpenOffice"
    assert space_label("LargeRoom") == "LargeRoom"
    assert space_label("2206") == "2206"
