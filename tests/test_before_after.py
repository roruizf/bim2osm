"""Before | after image of a geometry change: review.before_after, board --diff, integrate."""

import shutil

import pytest
from fixtures.synthetic_ifc import run_to_rooms
from PIL import Image
from shapely.geometry import box

from bim2osm.review import before_after, changed_rooms


def test_changed_rooms_and_image(tmp_path):
    before = {"L_R01": box(0, 0, 5, 4), "L_R02": box(5, 0, 10, 4), "L_R03": box(0, 4, 10, 8)}
    after = {"L_R01": box(0, 0, 6, 4), "L_R02": box(6, 0, 10, 4), "L_R03": box(0, 4, 10, 8), "L_V1": box(8, 6, 9, 7)}
    ch = changed_rooms(before, after)
    assert ch == [{"name": "L_R01", "before": 20.0, "after": 24.0}, {"name": "L_R02", "before": 20.0, "after": 16.0},
                  {"name": "L_V1", "before": None, "after": 1.0}]
    r = before_after("L", before, after, tmp_path / "x.png", title="L: test")
    im = Image.open(r["image"])
    assert im.width == 2 * 640 + 30
    left, right = im.crop((10, 34, 650, im.height)), im.crop((660, 34, 1300, im.height))
    assert (246, 192, 138) in {c for _, c in left.getcolors(1 << 16)}  # changed rooms filled before (orange)
    assert (156, 195, 234) in {c for _, c in right.getcolors(1 << 16)}  # and after (blue)
    assert before_after("L", before, before, tmp_path / "y.png")["changed"] == []


@pytest.fixture
def at_rooms(synthetic_ifc_project):
    run_to_rooms(synthetic_ifc_project)
    return synthetic_ifc_project


def test_board_diff_and_integrate_images(at_rooms, tmp_path, capsys):
    from bim2osm.board_server import Session, integrate
    from bim2osm.cli import main
    from bim2osm.extract import Project

    s = Session(Project.load(at_rooms))
    board = at_rooms / "work/B/board"
    backup = board / "backups" / "before-merge.json"
    backup.parent.mkdir()
    shutil.copy2(board / "session.json", backup)
    s.step("N00", [{"op": "merge", "rooms": ["N00_R02", "N00_R03"]}], "one room")
    live = (board / "session.json").read_bytes()
    assert main(["board", str(at_rooms), "--diff", str(backup)]) == 0
    out = capsys.readouterr().out
    # the 0.3 m wall strip around the frozen stair already belongs to the meeting room (leftover rule)
    assert out.startswith("N00: N00_R02 80.0→130.9, N00_R03 50.9→— ->") and "N01" not in out
    assert (board / "diff-before-merge-N00.png").exists()
    assert (board / "session.json").read_bytes() == live  # the live session is only read
    s.approve("N00", True)
    s.approve("N01", True)
    r = integrate(s, tmp_path / "copy")
    assert list(r["images"]) == ["N00"]
    assert (tmp_path / "copy/work/B/board-integrate/N00-before-after.png").exists()
    assert not (tmp_path / "copy/work/B/board-integrate/N01-before-after.png").exists()
