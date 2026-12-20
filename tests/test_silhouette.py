"""Floor outline from the drawing (route silhouette) and the editable envelope DXF round trip."""

import ezdxf
import pytest
from shapely.geometry import Polygon

from bim2osm.extract import read_envelope, silhouette, write_envelope_dxf


def _plan(tmp_path, layered=True):
    doc = ezdxf.new()
    blk = doc.blocks.new("WIN")
    blk.add_line((0, 0), (2, 0))  # window drawn inside a block: must close the facade opening
    msp = doc.modelspace()
    wall = "A-WALL-____-MCUT" if layered else "0"
    glaz = "A-GLAZ-____-OTLN" if layered else "0"
    outline = [(0, 0), (20, 0), (20, 10), (12, 10), (12, 12), (8, 12), (8, 10), (0, 10)]
    for a, b in zip(outline, outline[1:] + outline[:1], strict=True):
        if a == (0, 0) and b == (20, 0):  # bottom facade has a 2 m window at x 9..11
            msp.add_line((0, 0), (9, 0), dxfattribs={"layer": wall})
            msp.add_line((11, 0), (20, 0), dxfattribs={"layer": wall})
            msp.add_blockref("WIN", (9, 0), dxfattribs={"layer": glaz})
        else:
            msp.add_line(a, b, dxfattribs={"layer": wall})
    msp.add_line((10, -6), (10, 18), dxfattribs={"layer": "S-GRID-____-OTLN"})  # grid: ignored
    doc.saveas(tmp_path / "plan.dxf")
    return tmp_path / "plan.dxf"


@pytest.mark.parametrize("layered", [True, False])
def test_silhouette_keeps_setbacks_and_closes_window_openings(tmp_path, layered):
    poly, info = silhouette(_plan(tmp_path, layered))
    assert poly.area == pytest.approx(208.0, abs=1.0)  # 20x10 + the 4x2 bay (a setback, kept)
    assert info["wall_layers_used"] is layered


def test_envelope_dxf_round_trip(tmp_path):
    poly = Polygon([(0, 0), (20, 0), (20, 10), (12, 10), (12, 12), (8, 12), (8, 10), (0, 10)])
    write_envelope_dxf(tmp_path / "env.dxf", poly)
    assert Polygon(read_envelope(tmp_path / "env.dxf")).area == pytest.approx(208.0)
