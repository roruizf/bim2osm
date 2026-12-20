import pytest
from conftest import case

from bim2osm.dwg import find_dwg2dxf, inventory


@pytest.mark.realdata
def test_libredwg_converts_a_real_dwg(tmp_path):
    """A real (small) DWG of a project converts with LibreDWG and reads back clean."""
    dwg2dxf = find_dwg2dxf()
    if dwg2dxf is None:
        pytest.skip("dwg2dxf not available")
    inv = inventory(case("dwg-file"), tmp_path, dwg2dxf)
    assert inv.exit_code == 0
    assert inv.read_ok, inv.error
    assert inv.audit_errors == 0
    assert inv.insunits is not None
    assert inv.n_modelspace > 0
