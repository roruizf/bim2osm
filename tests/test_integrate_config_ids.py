"""Rooms named in the configuration across `board --integrate`.

Rule: `air_boundaries.floors_of`, `air_boundaries.walls_between` and `space_types.overrides` name a room by its integrated id
or final code, which mean the rooms of the previous integration of the same session; integrate carries them
to the room now in the same place. A room id of stage B (the meaning before the editor) still works; an
unknown name is dropped and reported, never an error. Pairs in `walls_between` join the air walls drawn in the editor."""

import json

from fixtures.synthetic_ifc import run_to_rooms


def _session(root):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    return Session(Project.load(root))


def _write_cfg(root, **keys):
    p = root / "project.json"
    cfg = json.loads(p.read_text())
    cfg.update(keys)
    p.write_text(json.dumps(cfg, indent=2))


def test_configuration_names_rooms_created_in_the_editor(synthetic_ifc_project, tmp_path):
    from bim2osm import room_names
    from bim2osm.board_server import integrate

    run_to_rooms(synthetic_ifc_project)
    s = _session(synthetic_ifc_project)
    s.step("N01", [{"op": "split_path", "line": [[7.0, 3.0], [7.0, 13.0]]}], "cut")  # a room that stage B never had
    for lv in s.levels:
        s.approve(lv, True)
    copy = tmp_path / "copy"
    integrate(s, copy)
    m = room_names.read(copy / "work" / "B") or room_names.read(copy / "_work" / "B")
    n01 = {e["integrated"]: e["code"] for e in room_names.entries(m) if e["level"] == "N01"}
    new_piece = next(e for e in room_names.entries(m) if e["level"] == "N01" and e["session"].endswith("b"))
    from shapely.geometry import Polygon
    b = next(d for d in (copy / "_work" / "B", copy / "work" / "B") if (d / room_names.FILE).exists())
    polys = {z["name"]: Polygon(z["polygon"]) for z in json.loads((b / "N01-rooms.json").read_text())["rooms"]}
    piece_poly = polys[new_piece["integrated"]]
    other = max((i for i in n01 if i != new_piece["integrated"]),
                key=lambda i: polys[i].boundary.intersection(piece_poly.boundary).length)  # the other half of the cut

    # the configuration names the new piece by its code and by its integrated id, and the pair by codes
    _write_cfg(synthetic_ifc_project,
               air_boundaries={"floors_of": [new_piece["code"], "9.99"], "walls_between": [[new_piece["code"], n01[other]]]},
               space_types={"overrides": {new_piece["integrated"]: "Lobby"}})
    s = _session(synthetic_ifc_project)
    r = integrate(s, copy)  # the same session again: the same rooms, the same ids
    cfg = json.loads((copy / "project.json").read_text())
    assert cfg["air_boundaries"]["floors_of"] == [new_piece["integrated"]]
    assert cfg["space_types"]["overrides"] == {new_piece["integrated"]: "Lobby"}
    assert sorted(cfg["air_boundaries"]["walls_between"][0]) == sorted([new_piece["integrated"], other])
    assert "9.99" in r["dropped"] and r["carried"][new_piece["code"]] == new_piece["integrated"]


def test_stage_b_ids_still_carried_without_a_previous_integration(synthetic_ifc_project, tmp_path):
    """No previous integration in the copy (a new target): a room id of stage B keeps its meaning."""
    from bim2osm.board_server import integrate

    run_to_rooms(synthetic_ifc_project)
    b = json.loads((synthetic_ifc_project / "work" / "B" / "N00-rooms.json").read_text())["rooms"] \
        if (synthetic_ifc_project / "work" / "B" / "N00-rooms.json").exists() else \
        json.loads((synthetic_ifc_project / "_work" / "B" / "N00-rooms.json").read_text())["rooms"]
    rid = next(z["name"] for z in b if not z.get("fixed"))
    _write_cfg(synthetic_ifc_project, air_boundaries={"floors_of": [rid, "N09_R01"]})
    s = _session(synthetic_ifc_project)
    for lv in s.levels:
        s.approve(lv, True)
    r = integrate(s, tmp_path / "fresh")
    cfg = json.loads((tmp_path / "fresh" / "project.json").read_text())
    assert len(cfg["air_boundaries"]["floors_of"]) == 1 and cfg["air_boundaries"]["floors_of"][0].startswith("N00_")
    assert "N09_R01" in r["dropped"]  # an unknown storey: dropped, not FileNotFoundError


def _integrated_once(root, tmp_path):
    from bim2osm import room_names
    from bim2osm.board_server import integrate

    run_to_rooms(root)
    s = _session(root)
    s.step("N01", [{"op": "split_path", "line": [[7.0, 3.0], [7.0, 13.0]]}], "cut")
    for lv in s.levels:
        s.approve(lv, True)
    copy = tmp_path / "copy"
    integrate(s, copy)
    b = next(d for d in (copy / "_work" / "B", copy / "work" / "B") if (d / room_names.FILE).exists())
    piece = next(e for e in room_names.entries(room_names.read(b)) if e["level"] == "N01" and e["session"].endswith("b"))
    return copy, b, piece


def test_a_map_that_does_not_match_its_rooms_is_not_used(synthetic_ifc_project, tmp_path):
    """An integration stopped between the rooms files and the map: the previous map no longer describes the rooms of the
    copy, so its codes are not trusted (Codex)."""
    from bim2osm.board_server import integrate

    copy, b, piece = _integrated_once(synthetic_ifc_project, tmp_path)
    rec = json.loads((b / "N01-rooms.json").read_text())
    rec["integration_id"] = "another"  # the same ids and order, rooms of another integration (Codex round 2)
    (b / "N01-rooms.json").write_text(json.dumps(rec))
    _write_cfg(synthetic_ifc_project, air_boundaries={"floors_of": [piece["code"], piece["integrated"]]})
    r = integrate(_session(synthetic_ifc_project), copy)
    assert piece["code"] in r["dropped"]
    assert piece["integrated"] in r["dropped"]  # an integrated id of that map is never read as a stage-B id (Codex round 3)


def test_two_overrides_on_one_room_with_different_types_are_both_dropped(synthetic_ifc_project, tmp_path):
    from bim2osm.board_server import integrate

    copy, _b, piece = _integrated_once(synthetic_ifc_project, tmp_path)
    _write_cfg(synthetic_ifc_project, space_types={"overrides": {piece["code"]: "Lobby", piece["integrated"]: "Office"}})
    r = integrate(_session(synthetic_ifc_project), copy)
    cfg = json.loads((copy / "project.json").read_text())
    assert cfg["space_types"]["overrides"] == {}
    assert sorted(r["dropped"]) == sorted(f"{o} (type conflict on {piece['integrated']})" for o in (piece["code"], piece["integrated"]))
    assert piece["code"] not in r["carried"] and piece["integrated"] not in r["carried"]
    _write_cfg(synthetic_ifc_project, space_types={"overrides": {piece["code"]: "Lobby", piece["integrated"]: "Lobby"}})
    integrate(_session(synthetic_ifc_project), copy)
    assert json.loads((copy / "project.json").read_text())["space_types"]["overrides"] == {piece["integrated"]: "Lobby"}


def test_a_configured_pair_that_no_longer_shares_a_wall_is_dropped(synthetic_ifc_project, tmp_path):
    """walls_between names two rooms that are not neighbours: dropped and reported, so C6 never fails on it (Codex)."""
    from bim2osm.board_server import integrate

    copy, b, _piece = _integrated_once(synthetic_ifc_project, tmp_path)
    from itertools import combinations

    from shapely.geometry import Polygon
    pairs = [(a, z) for f in sorted(b.glob("N*-rooms.json")) for a, z in combinations(json.loads(f.read_text())["rooms"], 2)
             if Polygon(a["polygon"]).boundary.intersection(Polygon(z["polygon"]).boundary).length < 0.2]
    assert pairs
    a, far = pairs[0]
    _write_cfg(synthetic_ifc_project, air_boundaries={"walls_between": [[a["name"], far["name"]]]})
    r = integrate(_session(synthetic_ifc_project), copy)
    assert f"{a['name']} | {far['name']}" in r["dropped"]
    assert not json.loads((copy / "project.json").read_text()).get("air_boundaries", {}).get("walls_between")
