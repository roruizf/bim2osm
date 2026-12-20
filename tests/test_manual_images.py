"""The modeller manual and its images agree: every image a chapter references exists, and every image in
``docs/manual/img/`` is referenced by a chapter (no stale screenshot left behind)."""

import re
from pathlib import Path

MANUAL = Path(__file__).resolve().parents[1] / "docs" / "manual"
IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)\)")


def mismatches(manual: Path) -> tuple[list[str], list[str]]:
    """(references to missing images, images no chapter references), as paths relative to ``manual``."""
    refs = set()
    missing = []
    for md in sorted(manual.glob("*.md")):
        for target in IMAGE.findall(md.read_text(encoding="utf-8")):
            if "://" in target:
                continue
            path = (md.parent / target).resolve()
            refs.add(path)
            if not path.is_file():
                missing.append(f"{md.name}: {target}")
    images = sorted(p.resolve() for p in (manual / "img").rglob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".svg", ".gif"))
    unused = [p.relative_to(manual.resolve()).as_posix() for p in images if p not in refs]
    return missing, unused


def test_synthetic_manual(tmp_path):
    (tmp_path / "img" / "a").mkdir(parents=True)
    (tmp_path / "img" / "a" / "used.png").write_bytes(b"x")
    (tmp_path / "img" / "a" / "stale.png").write_bytes(b"x")
    (tmp_path / "01-x.md").write_text("![ok](img/a/used.png)\n![gone](img/a/gone.png)\n![web](https://e.org/i.png)\n",
                                      encoding="utf-8")
    missing, unused = mismatches(tmp_path)
    assert missing == ["01-x.md: img/a/gone.png"]
    assert unused == ["img/a/stale.png"]


def test_manual_images_match():
    missing, unused = mismatches(MANUAL)
    assert not missing, f"referenced but missing: {missing}"
    assert not unused, f"in docs/manual/img but referenced by no chapter: {unused}"
