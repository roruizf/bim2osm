"""DWG -> DXF conversion (LibreDWG 0.14) and a measured inventory of the resulting DXF."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import ezdxf
from ezdxf import recover

INSUNITS = {0: "unitless", 1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}
REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLED_DWG2DXF = REPO_ROOT / "data" / "tools" / "libredwg-0.14" / "dwg2dxf"


def find_dwg2dxf() -> Path | None:
    """`BIM2OSM_DWG2DXF`, then the copy preserved under data/tools, then PATH."""
    env = os.environ.get("BIM2OSM_DWG2DXF")
    if env:
        return Path(env)
    if BUNDLED_DWG2DXF.exists():
        return BUNDLED_DWG2DXF
    found = shutil.which("dwg2dxf")
    return Path(found) if found else None


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class DxfInventory:
    dwg: Path
    dxf: Path
    dwg_sha256: str
    exit_code: int
    stderr_tail: str = ""
    read_ok: bool = False
    audit_errors: int = 0
    audit_fixes: int = 0
    dxfversion: str = ""
    insunits: int | None = None
    n_layers: int = 0
    n_blocks: int = 0
    n_modelspace: int = 0
    entity_types: Counter = field(default_factory=Counter)
    entities_per_layer: Counter = field(default_factory=Counter)
    error: str = ""

    @property
    def units(self) -> str:
        return INSUNITS.get(self.insunits, f"code {self.insunits}") if self.insunits is not None else ""


def convert(dwg: Path, out_dir: Path, dwg2dxf: Path, timeout: int = 600) -> tuple[Path, int, str]:
    """Convert one DWG; never touches the source. Returns (dxf path, exit code, stderr tail)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dxf = out_dir / (dwg.stem + ".dxf")
    if dxf.exists():
        dxf.unlink()
    proc = subprocess.run(
        [str(dwg2dxf), "-y", "-o", str(dxf), str(dwg)],
        check=False, capture_output=True, text=True, errors="replace", timeout=timeout,
    )
    return dxf, proc.returncode, proc.stderr[-500:]


def inventory(dwg: Path, out_dir: Path, dwg2dxf: Path) -> DxfInventory:
    dxf, code, err = convert(dwg, out_dir, dwg2dxf)
    inv = DxfInventory(dwg=dwg, dxf=dxf, dwg_sha256=sha256(dwg), exit_code=code, stderr_tail=err)
    if not dxf.exists():
        inv.error = "no DXF written"
        return inv
    try:
        doc = ezdxf.readfile(dxf)
    except ezdxf.DXFStructureError as exc:
        inv.error = f"readfile: {exc}; recovered with ezdxf.recover"
        try:
            doc, _ = recover.readfile(dxf)
        except Exception as exc2:  # noqa: BLE001 - record any failure as data
            inv.error += f"; recover failed: {exc2}"
            return inv
    except Exception as exc:  # noqa: BLE001
        inv.error = f"readfile: {exc}"
        return inv
    inv.read_ok = not inv.error
    auditor = doc.audit()
    inv.audit_errors = len(auditor.errors)
    inv.audit_fixes = len(auditor.fixes)
    inv.dxfversion = doc.dxfversion
    inv.insunits = doc.header.get("$INSUNITS")
    inv.n_layers = len(doc.layers)
    inv.n_blocks = len(doc.blocks)
    msp = doc.modelspace()
    for e in msp:
        inv.n_modelspace += 1
        inv.entity_types[e.dxftype()] += 1
        inv.entities_per_layer[e.dxf.get("layer", "0")] += 1
    return inv
