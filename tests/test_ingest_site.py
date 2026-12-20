"""bim2osm ingest: IfcSite checks between
the project's IFCs and against the declared CRS, --reference and --remove."""

import json

import pytest

from bim2osm.cli import main
from bim2osm.ingest import changed_inputs, read_sums, site_warnings

pytest.importorskip("ifcopenshell.api")

JARVENPAA = (60.4747, 25.0949)  # inside EPSG:3879 (ETRS-GK25FIN, lon 24.5..25.5)
NORTH_50_KM = (60.9243, 25.0949)  # 50 km due north of Järvenpää
LAHTI = (60.9827, 25.6612)  # east of the GK25 zone


def _dms(x: float) -> tuple[int, int, int, int]:
    d = int(x)
    m = int((x - d) * 60)
    s = (x - d - m / 60) * 3600
    return d, m, int(s), round((s - int(s)) * 1e6)


def _site_ifc(path, latlon, crs: str | None = None):
    """A tiny IFC4: project, units and one IfcSite at ``latlon``; ``crs`` = IfcProjectedCRS name."""
    import ifcopenshell
    from ifcopenshell import api

    f = ifcopenshell.file(schema="IFC4")
    api.run("root.create_entity", f, ifc_class="IfcProject", name="P")
    api.run("unit.assign_unit", f)
    site = api.run("root.create_entity", f, ifc_class="IfcSite", name="Site")
    site.RefLatitude, site.RefLongitude = _dms(latlon[0]), _dms(latlon[1])
    if crs:
        f.createIfcProjectedCRS(Name=crs)
    path.parent.mkdir(parents=True, exist_ok=True)
    f.write(str(path))
    return path


def _project(tmp_path):
    root = tmp_path / "p"
    assert main(["ingest", str(root), str(_site_ifc(tmp_path / "src" / "arch.ifc", JARVENPAA, "EPSG:3879"))]) == 0
    return root


def test_two_sites_50_km_apart_warn(tmp_path, capsys):
    root = _project(tmp_path)
    capsys.readouterr()
    assert main(["ingest", str(root), str(_site_ifc(tmp_path / "src" / "terrain.ifc", NORTH_50_KM))]) == 0
    out = capsys.readouterr().out
    assert "WARNING IfcSite differs by 50.0 km: ifc/arch.ifc (60.4747 N, 25.0949 E)" in out
    assert "vs ifc/terrain.ifc (60.9243 N, 25.0949 E)" in out
    md = (root / "00-inputs/inventory.md").read_text()
    assert "## Site checks" in md and "- WARNING IfcSite differs by" in md
    info = {d["file"]: d for d in json.loads((root / "00-inputs/inventory.json").read_text())}
    assert any("differs by" in m for m in info["ifc/terrain.ifc"]["site_checks"])
    assert any("differs by" in m for m in info["ifc/arch.ifc"]["site_checks"])
    assert len(site_warnings(root)) == 1  # inside the GK25 zone: no CRS warning


def test_same_site_no_warning(tmp_path, capsys):
    root = _project(tmp_path)
    assert main(["ingest", str(root), str(_site_ifc(tmp_path / "src" / "terrain.ifc", JARVENPAA, "EPSG:3879"))]) == 0
    assert "WARNING" not in capsys.readouterr().out
    assert site_warnings(root) == []
    assert "- no warning (2 IFC with a site)" in (root / "00-inputs/inventory.md").read_text()


def test_site_outside_crs_area_and_unknown_crs(tmp_path, capsys):
    pytest.importorskip("pyproj")
    root = tmp_path / "p"
    assert main(["ingest", str(root), str(_site_ifc(tmp_path / "src" / "a.ifc", LAHTI, "EPSG:3879"))]) == 0
    out = capsys.readouterr().out
    assert "WARNING ifc/a.ifc: IfcSite (60.9827 N, 25.6612 E) is outside the area of use of its CRS EPSG:3879" in out
    # an unknown CRS name is said, never fatal (the other IFC, 50 km away, also warns)
    assert main(["ingest", str(root), str(_site_ifc(tmp_path / "src" / "b.ifc", JARVENPAA, "Local grid 7"))]) == 0
    assert "ifc/b.ifc: CRS 'Local grid 7' not recognised" in capsys.readouterr().out


def test_reference_directory_and_file(tmp_path, capsys):
    root = _project(tmp_path)
    docs = tmp_path / "src" / "mep-docs"
    (docs / "hvac").mkdir(parents=True)
    (docs / "spec.pdf").write_bytes(b"%PDF-1.4 spec")
    (docs / "hvac" / "schedule.xlsx").write_bytes(b"xlsx")
    mep = _site_ifc(tmp_path / "src" / "HVAC.ifc", LAHTI)  # a MEP IFC elsewhere: never compared as the building
    assert main(["ingest", str(root), "--reference", str(docs), str(mep)]) == 0
    out = capsys.readouterr().out
    assert "00-inputs/reference/mep-docs/hvac/schedule.xlsx (reference)" in out and "WARNING" not in out
    assert (root / "00-inputs/reference/mep-docs/spec.pdf").read_bytes() == b"%PDF-1.4 spec"
    assert (root / "00-inputs/reference/HVAC.ifc").exists() and not (root / "00-inputs/ifc/HVAC.ifc").exists()
    assert sorted(read_sums(root / "00-inputs/reference/sha256sums.txt")) == [
        "HVAC.ifc", "mep-docs/hvac/schedule.xlsx", "mep-docs/spec.pdf"]
    md = (root / "00-inputs/inventory.md").read_text()
    assert "`reference/mep-docs/hvac/schedule.xlsx` | reference" in md and "`reference/HVAC.ifc`" in md
    assert changed_inputs(root) == []


def test_remove_moves_input_and_keeps_changed_inputs_clean(tmp_path, capsys):
    root = _project(tmp_path)
    docs = tmp_path / "src" / "docs"
    docs.mkdir()
    (docs / "a.pdf").write_bytes(b"%PDF-1.4 a")
    (docs / "b.pdf").write_bytes(b"%PDF-1.4 b")
    assert main(["ingest", str(root), str(_site_ifc(tmp_path / "src" / "terrain.ifc", LAHTI)),
                 "--reference", str(docs)]) == 0
    assert site_warnings(root)
    capsys.readouterr()
    # outside 00-inputs/ is refused, nothing touched
    assert main(["ingest", str(root), "--remove", "../project.json"]) == 1
    assert "only inputs can be removed" in capsys.readouterr().err
    assert main(["ingest", str(root), "--remove", "ifc/terrain.ifc", "00-inputs/reference/docs/a.pdf"]) == 0
    out = capsys.readouterr().out
    assert "removed 00-inputs/ifc/terrain.ifc (moved to 99-work/removed-inputs/ifc/terrain.ifc, line dropped from " \
           "00-inputs/ifc/sha256sums.txt)" in out
    assert "removed 00-inputs/reference/docs/a.pdf" in out and "WARNING" not in out
    assert not (root / "00-inputs/ifc/terrain.ifc").exists()
    assert (root / "99-work/removed-inputs/ifc/terrain.ifc").exists()
    assert (root / "99-work/removed-inputs/reference/docs/a.pdf").read_bytes() == b"%PDF-1.4 a"
    assert list(read_sums(root / "00-inputs/ifc/sha256sums.txt")) == ["arch.ifc"]
    assert list(read_sums(root / "00-inputs/reference/sha256sums.txt")) == ["docs/b.pdf"]
    md = (root / "00-inputs/inventory.md").read_text()
    assert "terrain.ifc" not in md and "docs/a.pdf" not in md and "docs/b.pdf" in md
    assert "terrain.ifc" not in (root / "README.md").read_text()
    assert site_warnings(root) == []
    assert changed_inputs(root) == []  # a removed input is not "missing"
    # a whole folder; the last file of a SHA256SUMS takes the file with it
    assert main(["ingest", str(root), "--remove", "reference/docs"]) == 0
    assert not (root / "00-inputs/reference").exists()
    assert (root / "99-work/removed-inputs/reference/docs/b.pdf").exists()
    assert changed_inputs(root) == []
    assert main(["ingest", str(root), "--remove", "ifc/nope.ifc"]) == 1


# Codex review of 5.8: duplicate destinations, symlinks, validate-then-act, inputs listed twice


def test_two_sources_same_destination_refused(tmp_path, capsys):
    root = _project(tmp_path)
    a, b = tmp_path / "a" / "spec.pdf", tmp_path / "b" / "spec.pdf"
    for f, text in ((a, b"%PDF a"), (b, b"%PDF b")):
        f.parent.mkdir()
        f.write_bytes(text)
    assert main(["ingest", str(root), "--reference", str(a), str(b)]) == 1
    assert "would both become" in capsys.readouterr().err
    assert not (root / "00-inputs/reference").exists()
    c = tmp_path / "c" / "spec.pdf"  # same content twice is fine
    c.parent.mkdir()
    c.write_bytes(b"%PDF a")
    assert main(["ingest", str(root), "--reference", str(a), str(c)]) == 0
    assert main(["ingest", str(root), "--reference", str(b)]) == 1  # against the existing entry
    assert main(["ingest", str(root), "--force", "--reference", str(a), str(b)]) == 0
    assert (root / "00-inputs/reference/spec.pdf").read_bytes() == b"%PDF b"


def test_remove_symlink_moves_the_link_not_its_target(tmp_path):
    from bim2osm.dwg import sha256

    root = _project(tmp_path)
    alias = root / "00-inputs/reference/alias.ifc"
    alias.parent.mkdir(parents=True)
    alias.symlink_to("../ifc/arch.ifc")
    (root / "00-inputs/reference/sha256sums.txt").write_text(f"{sha256(alias)}  alias.ifc\n")
    assert main(["ingest", str(root), "--remove", "reference/alias.ifc"]) == 0
    assert (root / "00-inputs/ifc/arch.ifc").is_file() and "arch.ifc" in read_sums(root / "00-inputs/ifc/sha256sums.txt")
    moved = root / "99-work/removed-inputs/reference/alias.ifc"
    assert moved.is_symlink() and not alias.exists()
    assert changed_inputs(root) == []


def test_everything_validated_before_acting_and_partial_failure_reported(tmp_path, capsys, monkeypatch):
    import bim2osm.ingest as ing

    root = _project(tmp_path)
    assert main(["ingest", str(root), "--remove", "ifc/arch.ifc", "--reference", str(tmp_path / "missing")]) == 1
    assert (root / "00-inputs/ifc/arch.ifc").exists() and "arch.ifc" in read_sums(root / "00-inputs/ifc/sha256sums.txt")
    capsys.readouterr()
    docs = tmp_path / "docs"
    docs.mkdir()
    for n in ("a.pdf", "b.pdf"):
        (docs / n).write_bytes(n.encode())
    real = ing.shutil.copy2

    def copy2(src, dest):
        if str(src).endswith("b.pdf"):
            raise OSError("disk full")
        return real(src, dest)

    monkeypatch.setattr(ing.shutil, "copy2", copy2)
    assert main(["ingest", str(root), "--reference", str(docs)]) == 1
    cap = capsys.readouterr()
    assert "00-inputs/reference/docs/a.pdf (reference)" in cap.out and "disk full" in cap.err
    assert list(read_sums(root / "00-inputs/reference/sha256sums.txt")) == ["docs/a.pdf"]
    assert "docs/a.pdf" in (root / "00-inputs/inventory.md").read_text()
    assert changed_inputs(root) == []


def test_symlinks_in_reference_folder_not_followed(tmp_path, capsys):
    root = _project(tmp_path)
    outside = tmp_path / "secret.txt"
    outside.write_text("outside the tree")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.pdf").write_bytes(b"a")
    (docs / "link.txt").symlink_to(outside)
    (docs / "broken.txt").symlink_to(tmp_path / "nowhere")
    (docs / "dirlink").symlink_to(tmp_path, target_is_directory=True)
    assert main(["ingest", str(root), "--reference", str(docs)]) == 0
    out = capsys.readouterr().out
    assert "symlinks in reference folders not followed" in out
    assert all(n in out for n in ("link.txt", "broken.txt", "dirlink"))
    assert list(read_sums(root / "00-inputs/reference/sha256sums.txt")) == ["docs/a.pdf"]
    assert not (root / "00-inputs/reference/docs/link.txt").exists()


def test_remove_input_listed_by_two_sums(tmp_path):
    from bim2osm.dwg import sha256

    root = _project(tmp_path)
    doc = tmp_path / "spec.pdf"
    doc.write_bytes(b"%PDF spec")
    assert main(["ingest", str(root), "--reference", str(doc)]) == 0
    (root / "00-inputs/mep").mkdir()
    (root / "00-inputs/mep/SHA256SUMS").write_text(f"{sha256(doc)}  reference/spec.pdf\n")
    assert main(["ingest", str(root), "--remove", "reference/spec.pdf"]) == 0
    assert not (root / "00-inputs/reference/sha256sums.txt").exists() and not (root / "00-inputs/mep/SHA256SUMS").exists()
    assert changed_inputs(root) == []
