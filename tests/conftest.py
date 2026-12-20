import json
import os
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parents[1] / "data"


def cases_file() -> Path:
    """The local map role -> case: `$BIM2OSM_TEST_CASES`, else data/test-cases.json (never in git)."""
    env = os.environ.get("BIM2OSM_TEST_CASES")
    return Path(env) if env else DATA / "test-cases.json"


def case(role: str) -> Path:
    """The real case that plays `role` in a test, or skip naming the role.

    Real-data tests ask for a case by what it is for, never by its name. The map is a JSON object
    {role: path}; a relative path is taken from data/, and it may name a folder or a file inside one.
    Without the map, the role or the path on this machine, the test skips (the inputs are confidential)."""
    f = cases_file()
    if not f.is_file():
        pytest.skip(f"case '{role}': no {f} (real cases are mapped on each machine, not in git)")
    rel = json.loads(f.read_text()).get(role)
    if not rel:
        pytest.skip(f"case '{role}' not mapped in {f}")
    path = DATA / rel
    if not path.exists():
        pytest.skip(f"case '{role}': {path} not present")
    return path


@pytest.fixture(name="case")
def case_fixture():
    """`case(role)` as a fixture, for tests that prefer it to the import."""
    return case


@pytest.fixture(scope="session")
def synthetic_ifc(tmp_path_factory):
    """The synthetic IFC4 of tests/fixtures/synthetic_ifc.py, written once per session."""
    pytest.importorskip("ifcopenshell.api")
    from fixtures.synthetic_ifc import make_ifc

    return make_ifc(tmp_path_factory.mktemp("synthetic-ifc") / "model.ifc")


@pytest.fixture
def synthetic_ifc_project(synthetic_ifc, tmp_path):
    """A fresh project folder with the synthetic IFC copied to inputs/ifc/ and its project.json."""
    import hashlib
    import json

    from fixtures.synthetic_ifc import project_cfg

    root = tmp_path / "synthetic"
    (root / "inputs" / "ifc").mkdir(parents=True)
    data = synthetic_ifc.read_bytes()
    (root / "inputs" / "ifc" / "model.ifc").write_bytes(data)
    cfg = project_cfg("inputs/ifc/model.ifc", hashlib.sha256(data).hexdigest())
    (root / "project.json").write_text(json.dumps(cfg, indent=2))
    return root
