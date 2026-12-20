"""One visible room name after integration and accepted observations not asked again.

Rule: after `board --integrate` the modeller sees only the final code of a room (the code the compile gives it); the
editor session id and the integrated id stay internal, in a map that takes any of the three names to the room."""

import csv
import json
from types import SimpleNamespace

import pytest
from fixtures.synthetic_ifc import run_to_rooms
from shapely.geometry import box

from bim2osm import room_names
from bim2osm.naming import code_of, level_index, plan, room_codes, space_codes

CFG = {"levels": [{"name": "NS1"}, {"name": "N00"}, {"name": "N01"}], "base_floor": "N00"}


# ---------------------------------------------------------------- the code: one numbering for the compile and the names

def test_codes_follow_the_compile_numbering():
    assert level_index(CFG, "NS1") == -1 and level_index(CFG, "N01") == 1
    assert room_codes(CFG, "N01", ["N01_R02", "N01_R01"]) == {"N01_R01": "1.01", "N01_R02": "1.02"}
    assert room_codes(CFG, "NS1", ["NS1_R01"]) == {"NS1_R01": "S1.01"}
    many = [f"N00_R{i:02d}" for i in range(1, 100)] + ["N00_R100"]  # past 99 the compile's order is by id text
    codes = room_codes(CFG, "N00", many)
    assert codes["N00_R10"] == "0.10" and codes["N00_R100"] == "0.11" and codes["N00_R11"] == "0.12"
    assert space_codes(CFG, "N00", ["N00_R01", "N00_GATE"]) == {"N00_R01": "0.01", "N00_GATE": "0.02"}
    assert code_of("1.07-Office-203") == "1.07" and code_of("S1.02") == "S1.02" and code_of("N01_R07") is None


def test_plan_names_spaces_with_the_same_codes(tmp_path):
    """naming.plan (the compile) and room_codes (the names shown after integration) give every room the same code;
    separate areas come after the drawn rooms."""
    drawn = {"N01_R02": box(5, 0, 10, 4), "N01_R01": box(0, 0, 5, 4), "N01_R03": box(0, 4, 10, 8)}
    lv = {"name": "N01", "height": 3.0, "rooms": [(n, drawn[n]) for n in sorted(drawn)], "extras": [("GATE", box(20, 0, 22, 2))]}
    project = SimpleNamespace(cfg=CFG, work=tmp_path)
    rows = plan(project, [lv], {"N01": 3.0}, tmp_path)
    assert {r["room"]: r["code"] for r in rows} == {**room_codes(CFG, "N01", drawn), "N01_GATE": "1.04"}


# ---------------------------------------------------------------- the resolver

def _map():
    rooms = {"N01": [{"name": "N01_R07", "polygon": [[0, 0], [1, 0], [1, 1]]}, {"name": "N01_R12", "polygon": [[2, 0], [3, 0], [3, 1]]}]}
    # the session's N01_R07 became N01_R03 and the session's N01_R12 became N01_R07: the same text, two rooms
    return room_names.build({"uid": "u1", "created": "t0"}, "t1", {"N01": {"N01_R07": "N01_R03", "N01_R12": "N01_R07"}},
                            {"N01": {"N01_R03": "1.03", "N01_R07": "1.07"}}, rooms)


def test_resolver_reads_a_name_in_the_namespace_the_caller_names():
    m = _map()
    room = {"level": "N01", "session": "N01_R12", "integrated": "N01_R07", "code": "1.07"}
    for ns in ("integrated", "session"):  # final codes and space names in both: they never collide with ids
        assert room_names.resolve("1.07", m, ns) == room
        assert room_names.resolve("1.07-Office-203", m, ns) == room
    # the integrated copy: N01_R07 is only the integrated room, a session-only id names no room
    assert room_names.resolve("N01_R07", m, "integrated") == room
    assert room_names.resolve("N01_R12", m, "integrated") is None
    # the editor session: N01_R07 is the session's room (now 1.03)
    assert room_names.resolve("N01_R07", m, "session")["code"] == "1.03"
    assert room_names.resolve("N01_R12", m, "session") == room
    assert room_names.resolve("N01_R99", m, "integrated") is None and room_names.resolve("2.01", m, "session") is None
    with pytest.raises(ValueError):
        room_names.resolve("1.07", m, "any")


def test_configuration_resolver_never_takes_session_ids(tmp_path):
    which = room_names.resolver(tmp_path)
    assert which("N01_R07") == "N01_R07"  # no map: as it is
    room_names.write(_map(), tmp_path)
    which = room_names.resolver(tmp_path)
    assert [which(n) for n in ("1.03", "1.07-Office", "N01_R07", "N00_GATE")] == ["N01_R03", "N01_R07", "N01_R07", "N00_GATE"]
    assert which("N01_R12") == "N01_R12"  # a session id comes back unchanged: it names no room of the copy


# ---------------------------------------------------------------- integration on the synthetic project

@pytest.fixture
def integrated(synthetic_ifc_project, tmp_path):
    """N01 split in the editor: the new piece (left) comes first in reading order, so the session's N01_R02 becomes
    N01_R03 and the new N01_R02b becomes N01_R02."""
    from bim2osm.board_server import Session, integrate
    from bim2osm.extract import Project

    run_to_rooms(synthetic_ifc_project)
    s = Session(Project.load(synthetic_ifc_project))
    s.step("N01", [{"op": "split_path", "line": [[7.0, 3.0], [7.0, 13.0]]}], "cut")
    for lv in s.levels:
        s.approve(lv, True)
    r = integrate(s, tmp_path / "copy")
    return SimpleNamespace(root=synthetic_ifc_project, session=s, result=r, copy=tmp_path / "copy")


def test_integration_writes_the_map_in_the_session_and_the_copy(integrated):
    s, copy = integrated.session, integrated.copy
    m = json.loads((s.dir / "room-names.json").read_text())
    assert m == json.loads((copy / "work/B/room-names.json").read_text())
    assert m["session_key"] == s.s["uid"] and m["session_created"] == s.s["created"]
    for lv in s.levels:
        renamed = json.loads((copy / f"work/B/{lv}-rooms.json").read_text())["renamed"]
        codes = room_codes(s.project.cfg, lv, renamed.values())
        assert {e["session"]: (e["integrated"], e["code"]) for e in m["levels"][lv]} == {k: (v, codes[v]) for k, v in renamed.items()}
    n01 = {e["session"]: e for e in m["levels"]["N01"]}
    assert n01["N01_R02"]["integrated"] == "N01_R03" and n01["N01_R02"]["code"] == "1.03"
    assert n01["N01_R02b"]["code"] == "1.02"
    assert integrated.result["names"]["N01_R03"] == "1.03"


def test_before_after_image_labels_rooms_by_final_code(integrated):
    from bim2osm.board_server import same_place_labels
    from bim2osm.review import before_after
    from bim2osm.rooms import room_polygon

    s = integrated.session
    start = {z["name"]: box(*room_polygon(z).bounds) for z in s.s["start"]["N01"]}
    after = {"N01_R01": start["N01_R01"], "N01_R02": box(7, 3, 19, 13), "N01_R02b": box(3, 3, 7, 13)}
    labels = same_place_labels(start, after, {"N01_R01": "1.01", "N01_R02": "1.03", "N01_R02b": "1.02"})
    assert labels["before"] == {"N01_R01": "1.01", "N01_R02": "1.03"}  # 120 of 160 m2 in the same place: IoU 0.75
    r = before_after("N01", start, after, integrated.copy / "x.png", focus="all", labels=labels)
    assert r["drawn"]["after"]["N01_R02b"].startswith("1.02 ") and r["drawn"]["after"]["N01_R01"] == "1.01"
    assert r["drawn"]["before"]["N01_R02"].startswith("1.03 ")
    assert r["drawn"]["table"] == ["1.02: — → 40.00", "1.03: 160.00 → 120.00"]
    alone = same_place_labels({"P": box(0, 0, 10, 10)}, {"A": box(0, 0, 4, 10)}, {"A": "1.01"})  # IoU 0.4
    r = before_after("N01", {"P": box(0, 0, 10, 10)}, {"A": box(0, 0, 4, 10)}, integrated.copy / "y.png", labels=alone)
    assert r["drawn"]["before"]["P"] == "100.00 m²"  # no room in its place: only its area
    assert "R0" not in json.dumps(r["drawn"]) and "N01_" not in "".join(r["drawn"]["table"])


def test_integration_images_use_codes(integrated):
    from PIL import Image

    img = integrated.copy / "work/B/board-integrate/N01-before-after.png"
    assert Image.open(img).width > 0
    assert integrated.result["images"] == {"N01": str(img)}


def test_rooms_vs_programme_csv_names_rooms_by_code(tmp_path, monkeypatch):
    from bim2osm import package
    from bim2osm.layout import Layout

    said = []
    monkeypatch.setattr(package, "deliver", lambda root, sid, rev, measured, look: said.extend(measured))
    project = SimpleNamespace(root=tmp_path, layout=Layout(tmp_path, 1))
    result = {"levels": {"N01": 2}, "names": {"N01_R01": "1.01", "N01_R02": "1.02"},
              "programme": {"available": True, "tolerance_pct": 10, "missing": [], "over": ["N01_R02"], "basis": "net",
                            "rooms": {"N01_R01": {"ifc": "A", "net": 10, "b": 11, "b_net": 10, "pct": 0.0},
                                      "N01_R02": {"ifc": "B", "net": 10, "b": 13, "b_net": 12, "pct": 20.0}}}}
    rev = package.publish_rooms(project, result, tmp_path / "copy")
    with open(rev / "rooms-vs-programme.csv", encoding="utf-8-sig") as f:
        assert [r["room"] for r in csv.DictReader(f)] == ["1.01", "1.02"]
    assert any("1.02 +20.0 %" in m for m in said) and not any("N01_R" in m for m in said)


# ---------------------------------------------------------------- the editor reopened after an integration

def test_editor_reopened_shows_final_codes_and_new_rooms(integrated):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    s = Session(Project.load(integrated.root))  # the editor opened again on the integrated session
    assert s.state()["labels"] == {"N00_R01": "0.01", "N00_R02": "0.02", "N00_R03": "0.03",
                                   "N01_R01": "1.01", "N01_R02": "1.03", "N01_R02b": "1.02"}
    items = s.check("N00")  # messages by final code; the key keeps the session id
    assert items and items[0]["en"].startswith("0.03 took") and "room=R03" in items[0]["key"]
    s.approve("N01", False)
    s.step("N01", [{"op": "split_path", "line": [[12.0, 3.0], [12.0, 13.0]]}], "another cut")
    labels = s.state()["labels"]  # the split passed the id R02b to the new piece and renamed the untouched room R02b2
    assert labels["N01_R02b2"] == "1.02"  # untouched: its code, found by its polygon
    assert labels["N01_R02"] == "R02 (new)"  # reshaped after the integration: no final code yet
    assert labels["N01_R02b"] == "R02b (new)"  # created after it
    assert sum(v.endswith("(new)") for v in labels.values()) == 2
    s.project.cfg["ui_language"] = "es"
    from bim2osm.i18n import editor_texts

    assert s.names(editor_texts({"ui_language": "es"}))["N01_R02"] == "R02 (nuevo)"


def test_a_session_never_integrated_or_started_again_shows_its_ids(synthetic_ifc_project, integrated):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    old = integrated.session.s
    s = Session(Project.load(integrated.root), reset=True)  # started again, within the same second
    assert s.s["uid"] != old["uid"] and not (s.dir / "room-names.json").exists()
    assert s.state()["labels"] == {} and "R03 took" in s.check("N00")[0]["en"]
    room_names.write(json.loads((integrated.copy / "work/B/room-names.json").read_text()), s.dir)  # a map left behind
    assert room_names.labels(room_names.read(s.dir), room_names.session_key(s.s), s.rooms, str) == {}  # another session
    legacy = {k: v for k, v in old.items() if k != "uid"}  # a session from before the uid: known by `created`
    m = {**room_names.read(s.dir), "session_key": None}
    assert room_names.labels(m, room_names.session_key(legacy), {"N00": s.rooms["N00"]}, str)["N00_R03"] == "0.03"


# ---------------------------------------------------------------- finding 13: accepted observations

def test_accepted_observation_not_asked_again_unless_it_changed(synthetic_ifc_project):
    from bim2osm.board_server import Session
    from bim2osm.extract import Project
    from bim2osm.model_check import acknowledged
    from bim2osm.rooms import room_polygon

    run_to_rooms(synthetic_ifc_project)
    s = Session(Project.load(synthetic_ifc_project))
    s.step("N01", [{"op": "split_path", "line": [[3.08, 3.0], [3.08, 13.0]]}], "a sliver")
    items = s.check("N01")
    assert any(i["text"] == "tiny_room" for i in items) and not any(i["accepted"] for i in items)
    s.approve("N01", True, [{"key": i["key"], "msg": i["en"]} for i in items])  # Approve anyway
    s.approve("N01", False)  # opened again
    again = s.check("N01")
    assert again and all(i["accepted"] for i in again)  # the same observations: not asked again
    s.approve("N01", True, [{"key": i["key"], "msg": i["en"]} for i in again])
    assert {a["key"] for a in acknowledged(None, s)} == {i["key"] for i in again}  # the model check counts them accepted
    s.approve("N01", False)
    tiny = min((z for z in s.rooms["N01"] if not z["fixed"]), key=lambda z: z["area"])
    x1 = max(x for x, _ in tiny["polygon"])
    s.step("N01", [{"op": "move_edge", "room": tiny["name"], "at": [x1, 8.0], "axis": "x", "to": 3.09}], "a bit wider")
    assert room_polygon(min((z for z in s.rooms["N01"] if not z["fixed"]), key=lambda z: z["area"])).area == pytest.approx(0.9)
    changed = s.check("N01")
    assert any(i["text"] == "tiny_room" and not i["accepted"] for i in changed)  # it changed: asked again
    s.approve("N01", True, [])  # approved with nothing left to accept
    assert "N01" not in (s.s.get("approved_notes") or {})


def test_configuration_names_a_room_by_any_of_its_names(tmp_path):
    """space_types.overrides / names keyed by a code or a space name reach the room of the compile; a session id does not."""
    drawn = {"N01_R03": box(0, 0, 5, 4), "N01_R07": box(5, 0, 10, 4)}
    lv = {"name": "N01", "height": 3.0, "rooms": [(n, drawn[n]) for n in sorted(drawn)]}
    room_names.write(_map(), tmp_path / "B")
    cfg = {**CFG, "space_types": {"overrides": {"1.03-Old-Name": "Office"}, "names": {"1.07": "Archive", "N01_R12": "Wrong"}}}
    rows = {r["room"]: r for r in plan(SimpleNamespace(cfg=cfg, work=tmp_path), [lv], {"N01": 3.0}, tmp_path)}
    assert rows["N01_R03"]["space_type"] == "Office" and rows["N01_R07"]["space"] == "1.02-Archive"
    assert "Wrong" not in json.dumps(rows)  # a session id in the configuration names no room


def test_editor_3d_preview_gets_the_labels(integrated):
    """The 3D preview of the editor names spaces, the model check and its change list (`lvN` of check.js) with `labels`."""
    from bim2osm import preview3d
    from bim2osm.board_server import Session
    from bim2osm.extract import Project

    p = Project.load(integrated.root)
    rooms, outline = Session(p), Session(p, stage="outline")
    data = preview3d.build(p, outline, rooms)
    assert data["labels"] == rooms.names() and data["labels"]["N01_R02"] == "1.03"
    assert {s["name"]: s.get("label") for s in data["spaces"] if s["name"] in ("N01_R02", "N01_R02b")} == {"N01_R02": "1.03", "N01_R02b": "1.02"}
