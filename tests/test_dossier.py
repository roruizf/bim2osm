"""F0 dossier on the synthetic IFC project: dossier.json + a two-page PDF with the eight sections."""

import json

import yaml

from bim2osm.extract import Project

CARD = {"identity": {"name": "Synthetic", "client": "Test client", "reference_code": "syn", "provenance": "declared"},
        "location": {"description": "Test city", "lat": 50.8, "lon": 4.3, "provenance": "declared"},
        "use": {"value": "Office", "provenance": "declared"},
        "purpose": {"value": "Geometry baseline", "provenance": "declared"},
        "boundary": {"value": "Whole building", "provenance": "declared"},
        "sources": [{"path": "inputs/ifc/model.ifc", "sha256": "0" * 64}],
        "report_language": {"value": "English", "provenance": "declared"}}


def test_dossier_v2_summary_and_sections(synthetic_ifc_project, capsys):
    """Dossier v2: page 1 summary, then storeys as received, candidates, climate, ideal list, licence,
    registers. F0 shows nothing read from the drawings: no plan thumbnails, no IFC rooms."""
    import pymupdf

    from bim2osm.cli import main
    from bim2osm.ingest import write_inventory

    root = synthetic_ifc_project
    write_inventory(root) if (root / "inputs").exists() else None
    (root / "method/F0").mkdir(parents=True)
    card = {**CARD, "activation": {"room_to_space": False, "openings_shading": True, "zones": False, "free_floating": True},
            "sources": [*CARD["sources"], {"candidates": [{"file": "model.ifc", "used": True, "why": "the only one"},
                                                          {"file": "old.ifc", "used": False, "why": "superseded"}]}],
            "derivation": {"licence": "CC BY-SA 4.0", "attribution": "Test © 2024"}}
    (root / "method/project-card.yaml").write_text(yaml.safe_dump(card))
    (root / "method/F0/dossier.yaml").write_text(yaml.safe_dump(
        {"ideal": {"areas": {"status": "na", "note": "not needed"}},
         "register": [{"id": "D-01", "kind": "decision", "text": "Use model.ifc", "by": "modeller"},
                      {"id": "Q-01", "kind": "question", "text": "Which site?"}],
         "gate": {"open": ["Q-01"], "decided": ["D-01"]}, "changes": ["first revision"]}))
    assert main(["dossier", str(root)]) == 0
    assert "page(s)" in capsys.readouterr().out
    d = json.loads((root / "method/F0/dossier.json").read_text())
    assert d["v2"]["candidates"][1]["used"] is False
    with pymupdf.open(root / "method/F0/project_summary.pdf") as pdf:
        assert pdf.page_count == 2
        text = " ".join("\n".join(p.get_text() for p in pdf).replace("\ufb01", "fi").replace("\ufb02", "fl").split())
    for x in ("Proposed, not approved yet", "What the model starts from", "The building in detail", "Already agreed", "Use model.ifc",
              "Documents received", "N/A", "Test © 2024"):
        assert x in text, x
    assert "IfcSpace" not in text and "{" not in text  # the building, not the objects of the file; no raw JSON


def test_dossier_needs_only_the_card(tmp_path):

    from bim2osm.dossier import write

    (tmp_path / "method").mkdir()
    (tmp_path / "method/project-card.yaml").write_text(yaml.safe_dump({"identity": {"name": "Bare"}}))
    r = write(Project(root=tmp_path, cfg={}))
    assert r["pages"] == 2
    assert any(o["item"] == "Purpose" for o in r["dossier"]["open"])
    assert r["dossier"]["storeys"] == [] and r["dossier"]["plans"] == []




def test_dossier_rows_accept_quoted_section_keys_and_name_v04(tmp_path):
    """`rows: {"4": …}` (quoted key) used to be ignored; the method label said v0.3."""
    from bim2osm.dossier import write

    (tmp_path / "method/F0").mkdir(parents=True)
    (tmp_path / "method/project-card.yaml").write_text(yaml.safe_dump({"identity": {"name": "Bare"}}))
    (tmp_path / "method/F0/dossier.yaml").write_text('rows:\n  "4":\n    - {label: Stage, value: as-built, prov: read}\n')
    d = write(Project(root=tmp_path, cfg={}))["dossier"]
    assert {r["label"]: r["value"] for r in d["sections"]["4"]}["Stage"] == "as-built"
    assert "six-phase" in {r["label"]: r["value"] for r in d["sections"]["1"]}["Modeller · method"]


def test_phase_1_page_describes_the_building(tmp_path):
    """The first step of review.html is the building as the documents describe it: an aspect nobody describes is named,
    the drawings are shown as received, and each open gap says when it is settled. The five points come after it."""
    import pymupdf
    import pytest

    from bim2osm.dossier import ASPECTS, _building, _decisions, build
    from bim2osm.extract import Project
    from bim2osm.i18n import Texts

    (tmp_path / "method/F0").mkdir(parents=True)
    (tmp_path / "inputs").mkdir()
    with pymupdf.open() as pdf:
        pdf.new_page(width=400, height=200).draw_line((10, 10), (390, 190))
        pdf.save(tmp_path / "inputs/a.pdf")
    card = {**CARD, "location": {"description": "Town", "lat": 60.0, "lon": 25.0, "provenance": "read"},
            "standards": {"climate_zone": "6A (read: table (annex) 1)"}}
    (tmp_path / "method/project-card.yaml").write_text(yaml.safe_dump(card))
    extra = {"building": {"lead": "A long block.", "storeys": [{"name": "Ground", "floor": "+0.00", "area": "90", "uses": "Shop"}],
                          "images": [{"file": "a.pdf", "crop": [0, 0, 0.5, 1], "caption": "Section"}],
                          "aspects": [{"id": "use", "facts": ["Offices <open>"], "src": "Brief",
                                       "bars": {"title": "Areas", "rows": [["Offices", 80.0], ["Shop", 20.0]]}}]},
             "register": [{"id": "G-01", "kind": "gap", "text": "Heights <unknown>", "retake_at": "phase 2"},
                          {"id": "G-02", "kind": "gap", "text": "No g-value", "retake_at": "scenario"}]}
    f = tmp_path / "method/F0/dossier.yaml"
    f.write_text(yaml.safe_dump(extra))
    d, t = build(Project(root=tmp_path, cfg={})), Texts("en")
    h = _building(d, t, tmp_path / "inputs")
    for s in ("A long block.", "Offices &lt;open&gt;", "Source: Brief", "width:25%", "data:image/png;base64,", "Heights &lt;unknown&gt;",
              "Settled in phase 2.", "Does not affect the geometry", "The project cannot start yet"):
        assert s in h, s
    assert h.count("The documents received do not describe it.") == len(ASPECTS) - 1 and "Ifc" not in h
    regs = [{"id": "D-01", "kind": "decision", "text": "Use a.ifc"}, {"id": "G-01", "kind": "gap", "text": "Heights"}]
    h = _decisions(d, t, regs)
    assert "climate zone 6A<" in h and "60.0000, 25.0000" in h and "Origin: read: table (annex) 1" in h
    for k in ("source", "location", "weather", "purpose", "boundary", "D-01", "G-01"):
        assert f'data-h="{k}"' in h, k
    assert h.index("Already agreed") < h.index("D-01") < h.index("Still open") < h.index("G-01")
    for bad in ({"aspects": [{"id": "roofing"}]}, {"images": [{"file": "none.pdf", "caption": "x"}]}):
        f.write_text(yaml.safe_dump({"building": bad}))
        with pytest.raises(SystemExit):
            _building(build(Project(root=tmp_path, cfg={})), t, tmp_path / "inputs")


def _format2(root):
    """A format 2 project with everything phase 1 needs: an IFC and a weather file received, and the card draft."""
    import json

    (root / "99-work").mkdir()
    (root / "99-work/project.json").write_text('{"name": "p", "layout": 2}')
    (root / "00-inputs").mkdir()
    (root / "00-inputs/inventory.json").write_text(json.dumps([
        {"file": "ifc/a.ifc", "unit": "mm", "schema": "IFC4", "storeys": ["L1"], "storey_levels": [{"name": "L1", "elevation_m": 0.0}],
         "site": {"lat": 60.0, "lon": 25.0}},
        {"file": "weather/w.epw", "station": "Town.AP", "lat": 60.1, "lon": 25.0, "hdd18": 1, "cdd18": 1, "elevation_m": 1}]))
    card = {**CARD, "location": {"description": "Town", "lat": 60.0, "lon": 25.0, "provenance": "read"},
            "purpose": {"value": "geometry baseline", "provenance": "default"}, "boundary": {"value": "whole building", "provenance": "default"},
            "sources": [{"path": "00-inputs/ifc/a.ifc", "kind": "architectural model", "provenance": "declared"}, {"path": "00-inputs/weather/w.epw", "kind": "weather"}],
            "activation": {"room_to_space": False, "openings_shading": True, "zones": True}}
    rev = root / "01-open_project/revisions/rev-01"
    rev.mkdir(parents=True)
    (rev / "project-card.yaml").write_text(yaml.safe_dump(card))
    return card


def _page1(root, f):
    import pymupdf

    with pymupdf.open(root / "01-open_project" / f) as pdf:
        return pdf[0].get_text()


def test_phase_1_from_proposal_to_approval_and_back(tmp_path):
    """Proposed, approved (the summary is sealed and the decisions reach project.json), and opened again: the new
    revision starts from the approved card, is written again while nobody answered it, and says its own number."""
    import json

    from bim2osm.cli import main

    _format2(tmp_path)
    one = tmp_path / "01-open_project/revisions"
    assert main(["run", str(tmp_path), "--from", "1"]) == 0
    assert "Proposed, not approved yet" in _page1(tmp_path, "revisions/rev-01/project_summary.pdf")
    assert main(["approve", str(tmp_path), "1"]) == 0
    top = _page1(tmp_path, "project_summary.pdf")
    assert "Approved starting point" in top and "not approved" not in top
    cfg = json.loads((tmp_path / "99-work/project.json").read_text())
    assert cfg["ifcplan"] == {"ifc": "00-inputs/ifc/a.ifc"} and cfg["epw"] == "00-inputs/weather/w.epw"
    assert cfg["activation"] == {"room_to_space": False, "openings_shading": True, "zones": True} and cfg["site"]["lat"] == 60.0

    assert main(["run", str(tmp_path), "--from", "1"]) == 0
    draft = one / "rev-02/verification/project-card.yaml"
    card = yaml.safe_load(draft.read_text())
    card["boundary"]["value"] = "without the annex"
    draft.write_text(yaml.safe_dump(card))
    assert main(["run", str(tmp_path), "--from", "1"]) == 0  # nobody answered rev-02: the same revision, with the new card
    page = (one / "rev-02/review.html").read_text()
    assert "Without the annex" in page and '"revision": "rev-02"' in page and "rev-01" not in page and not (one / "rev-03").exists()


def test_phase_1_does_not_close_over_a_correction(tmp_path, capsys):
    """A correction to one of the five points needs a new revision; a comment elsewhere needs --with-corrections."""
    from bim2osm.cli import main

    _format2(tmp_path)
    rev = tmp_path / "01-open_project/revisions/rev-01"
    assert main(["run", str(tmp_path), "--from", "1"]) == 0

    def answer(*items):
        (rev / "feedback.yaml").write_text(yaml.safe_dump({"phase": 1, "items": [
            {"id": k, "action": "comment", "text": x} for k, x in items]}))

    answer(("boundary", "leave the car park out"))
    for flags in ([], ["--with-corrections"]):
        assert main(["approve", str(tmp_path), "1", *flags]) == 1
        assert "leave the car park out" in capsys.readouterr().err
    assert not (tmp_path / "01-open_project/project_summary.pdf").exists()  # refused before anything is written
    assert main(["run", str(tmp_path), "--from", "1"]) == 0  # the answered revision is history: rev-02 opens
    assert (rev.parent / "rev-02/review.html").exists() and (rev / "feedback.yaml").exists()
    (rev.parent / "rev-02/feedback.yaml").write_text(yaml.safe_dump({"items": [
        {"id": "boundary", "action": "comment", "text": "ok"}, {"id": "G-01", "action": "comment", "text": "ask the architect"}],
        "general": "Use another name"}))
    assert main(["approve", str(tmp_path), "1"]) == 1
    err = capsys.readouterr().err
    assert "G-01" in err and "Use another name" in err
    assert main(["approve", str(tmp_path), "1", "--with-corrections"]) == 0


def test_phase_1_does_not_close_without_the_minimum(tmp_path, capsys):
    from bim2osm.cli import main

    card = _format2(tmp_path)
    rev = tmp_path / "01-open_project/revisions/rev-01"
    (tmp_path / "99-work/agent").mkdir()
    (tmp_path / "99-work/agent/dossier.yaml").write_text(yaml.safe_dump({"register": [
        {"id": "Q-01", "kind": "question", "text": "Which site?"}]}))
    card.update(location={"description": "Town"}, purpose={"value": "baseline", "provenance": None}, boundary=None,
                sources=[{"path": "00-inputs/ifc/other.ifc", "kind": "model"}], activation={"room_to_space": True})
    (rev / "project-card.yaml").write_text(yaml.safe_dump(card))
    assert main(["run", str(tmp_path), "--from", "1"]) == 0  # the page is written: it shows what is missing
    assert main(["approve", str(tmp_path), "1"]) == 1
    err = capsys.readouterr().err
    for x in ("latitude and longitude", "Purpose: the card does not say where", "Extent of the model: no value", "other.ifc is not among",
              "room_to_space is on", "Q-01 has no answer"):
        assert x in err, x


def test_what_a_first_reader_gets_wrong_is_said(tmp_path, capsys):
    """What an agent that only had the skill stumbled on: own parentheses kept, documents as sources, proposals not shown
    as agreed, and the run itself says what is missing for the approval."""
    import pytest

    from bim2osm.cli import main

    card = _format2(tmp_path)
    (tmp_path / "00-inputs/reference").mkdir()
    (tmp_path / "00-inputs/reference/brief.md").write_text("x")
    card["purpose"]["value"] = "energy model (Performance Rating Method)"
    card["sources"][0].pop("provenance")
    card["sources"] = [{"path": "00-inputs/reference/brief.md", "kind": "brief"}, *card["sources"]]
    rev = tmp_path / "01-open_project/revisions/rev-01"
    (rev / "project-card.yaml").write_text(yaml.safe_dump(card))
    extra = tmp_path / "99-work/agent/dossier.yaml"
    extra.parent.mkdir()
    reg = {"register": [{"id": "D-01", "kind": "decision", "text": "English", "by": "default"},
                        {"id": "Q-01", "kind": "question", "text": "Is the annex in?", "recommended": "A",
                         "options": [{"key": "A", "label": "Yes"}, {"key": "B", "label": "No"}]}]}
    extra.write_text(yaml.safe_dump({**reg, "ideal": {"brief": {"status": "here"}}}))
    with pytest.raises(SystemExit, match="ideal.brief"):
        main(["dossier", str(tmp_path)])
    extra.write_text("register: [\n")
    with pytest.raises(SystemExit, match="dossier.yaml: not valid YAML, line"):
        main(["dossier", str(tmp_path)])
    extra.write_text(yaml.safe_dump(reg))
    capsys.readouterr()
    assert main(["dossier", str(tmp_path)]) == 0
    err = capsys.readouterr().err
    assert "no status in ideal for brief" in err and "Source: the card does not say where" in err and "brief.md" not in err
    page = (rev / "review.html").read_text()
    assert "Energy model (Performance Rating Method)" in page and "Proposed by default" in page and "Already agreed" not in page
    card["sources"][1]["provenance"] = "declared"
    (rev / "verification/project-card.yaml").write_text(yaml.safe_dump(card))
    assert main(["dossier", str(tmp_path)]) == 0 and "to close the phase" not in capsys.readouterr().err
    assert "Recommended: Yes" in _page1(tmp_path, "revisions/rev-01/project_summary.pdf")
    (rev / "feedback.yaml").write_text(yaml.safe_dump({"items": [{"id": "Q-01", "action": "answer", "choice": "B"}]}))
    assert main(["approve", str(tmp_path), "1"]) == 1 and "Q-01 was answered B" in capsys.readouterr().err
    (rev / "feedback.yaml").write_text(yaml.safe_dump({"items": [{"id": "Q-01", "action": "answer", "choice": "A"}]}))
    assert main(["approve", str(tmp_path), "1"]) == 0
    assert "Answer: Yes" in _page1(tmp_path, "project_summary.pdf")


def test_envelope_and_system_are_two_facts(tmp_path, capsys):
    import pytest

    from bim2osm.cli import main

    _format2(tmp_path)
    extra = tmp_path / "99-work/agent/dossier.yaml"
    extra.parent.mkdir()
    assert main(["dossier", str(tmp_path)]) == 0 and "no building.conditioning" in capsys.readouterr().err
    row = {"part": "Store", "envelope": "inside", "system": "none", "note": "insulated wall"}
    extra.write_text(yaml.safe_dump({"building": {"conditioning": [row]}}))
    assert main(["dossier", str(tmp_path)]) == 0 and "no building.conditioning" not in capsys.readouterr().err
    page = (tmp_path / "01-open_project/revisions/rev-01/review.html").read_text()
    assert "<b>Store</b></td><td>Inside</td><td>No system</td>" in page
    extra.write_text(yaml.safe_dump({"building": {"conditioning": [{**row, "system": "warm"}]}}))
    with pytest.raises(SystemExit, match="Store"):
        main(["dossier", str(tmp_path)])
